"""Isolate native GPU failures from the scheduler and HTTP server."""

import atexit
import json
import os
import queue
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from contextlib import suppress

from filelock import FileLock, Timeout
from pydantic import BaseModel, ConfigDict, TypeAdapter
from typing_extensions import TypedDict

from app.core import cuda_runtime as cuda
from app.core.processing_contracts import Progress, validated_transcript
from app.infra.settings_store import SettingsUnavailable, load_settings

OPERATION_TIMEOUT = 7200


class _Response(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", allow_inf_nan=False, hide_input_in_errors=True
    )


class _Progress(_Response):
    progress: tuple[float, float]


class _Failure(_Response):
    error: str


class _Result(_Response):
    result: dict[str, object]


class ProbeResult(TypedDict):
    precision: str
    supported: list[str]


_Message = _Progress | _Failure | _Result
_MESSAGE: TypeAdapter[_Message] = TypeAdapter(_Message)
_PROBE = TypeAdapter(ProbeResult)


class GpuFailure(RuntimeError):
    pass


class GpuWorker:
    def __init__(self) -> None:
        self.process: subprocess.Popen[str] | None = None
        self.messages: queue.Queue[_Message] = queue.Queue()
        self.guard = threading.RLock()
        self.gpu_lock: FileLock | None = None
        self.last_progress: tuple[float, float] = (0, 0)
        self.busy = False
        self.stopped = threading.Event()
        self.watcher = threading.Thread(target=self._idle_watch, daemon=True)
        self.watcher.start()
        atexit.register(self.close)

    def _idle_watch(self) -> None:
        while not self.stopped.wait(1):
            try:
                if (
                    self.process
                    and not self.busy
                    and (
                        cuda.state().get("probe_requested")
                        or load_settings().get("whisper_device") != "cuda"
                    )
                ):
                    self.close()
            except (SettingsUnavailable, sqlite3.Error, OSError, subprocess.SubprocessError):
                pass  # Database may be closing during application shutdown.

    @staticmethod
    def _stop(process: subprocess.Popen[str]) -> None:
        if sys.platform == "linux":
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
        process.wait(timeout=10)
        for stream in (process.stdin, process.stdout):
            if stream is not None:
                with suppress(OSError):
                    stream.close()

    def close(self) -> None:
        with self.guard:
            if self.process:
                self._stop(self.process)
                self.process = None
            if self.gpu_lock:
                self.gpu_lock.release()
                self.gpu_lock = None

    def dispose(self) -> None:
        self.close()
        self.stopped.set()
        atexit.unregister(self.close)

    def _start(self, callback: Progress | None) -> None:
        self.gpu_lock = cuda.lock("gpu")
        deadline = time.monotonic() + OPERATION_TIMEOUT
        while True:
            try:
                self.gpu_lock.acquire()
                break
            except Timeout:
                if time.monotonic() > deadline:
                    raise GpuFailure("Timed out waiting for the GPU worker") from None
                if callback:
                    callback(0, 0)
                time.sleep(1)
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-m", "app.core.cuda_worker"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                env=cuda.worker_environment(),
                bufsize=1,
                start_new_session=sys.platform == "linux",
            )
        except OSError as exc:
            raise GpuFailure("Could not start GPU worker") from exc
        self.messages = queue.Queue()
        process, messages = self.process, self.messages

        def read() -> None:
            try:
                if process.stdout is None:
                    return
                for line in process.stdout:
                    try:
                        messages.put(_MESSAGE.validate_json(line))
                    except ValueError:
                        messages.put(_Failure(error="Invalid response from GPU worker"))
            finally:
                messages.put(_Failure(error="GPU worker exited unexpectedly"))

        threading.Thread(target=read, daemon=True).start()

    def _receive(
        self, command: Mapping[str, object], callback: Progress | None
    ) -> Mapping[str, object]:
        deadline = time.monotonic() + OPERATION_TIMEOUT
        while time.monotonic() < deadline:
            try:
                response = self.messages.get(timeout=1)
            except queue.Empty:
                response = None
            if isinstance(response, _Failure):
                raise GpuFailure(response.error)
            if isinstance(response, _Result):
                if command.get("action") == "transcribe":
                    try:
                        return validated_transcript(response.result)
                    except ValueError:
                        raise GpuFailure("Invalid GPU transcript") from None
                return response.result
            if isinstance(response, _Progress):
                self.last_progress = response.progress
            if callback:
                callback(
                    *self.last_progress
                )  # Cancellation remains responsive during native inference.
        raise GpuFailure("GPU operation exceeded the two-hour limit")

    def request(
        self, command: Mapping[str, object], callback: Progress | None = None
    ) -> Mapping[str, object]:
        with self.guard:
            self.busy = True
            self.last_progress = (0, 0)
            try:
                if not self.process:
                    self._start(callback)
                if self.process is None or self.process.stdin is None:
                    raise GpuFailure("GPU worker not connected")
                try:
                    self.process.stdin.write(json.dumps(command) + "\n")
                    self.process.stdin.flush()
                except (OSError, ValueError) as exc:
                    raise GpuFailure("GPU worker connection failed") from exc
                return self._receive(command, callback)
            except BaseException:
                self.close()
                raise
            finally:
                self.busy = False


def probe(runtime: Mapping[str, object]) -> ProbeResult:
    worker = GpuWorker()
    try:
        data = worker.request({"action": "probe", "runtime": dict(runtime)})
        try:
            result = _PROBE.validate_python(data, strict=True)
        except ValueError:
            raise GpuFailure("Invalid GPU probe response") from None
        if result["precision"] not in result["supported"]:
            raise GpuFailure("GPU probe returned unsupported precision")
        return result
    finally:
        worker.dispose()
