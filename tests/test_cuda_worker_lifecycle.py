import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Literal, Never

import pytest

from app.core import cuda_client as client
from app.infra.database import init_db


@pytest.fixture
def worker(isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[client.GpuWorker]:
    init_db()
    # Exercise real pipe/process/lock cleanup without requiring an NVIDIA device.
    real_popen = subprocess.Popen
    code = """import sys,json,time,os
for line in sys.stdin:
 request=json.loads(line)
 if request['action']=='crash': os._exit(2)
 if request['action']=='hang': time.sleep(60)
 if request['action']=='invalid': print(json.dumps({'progress': ['bad', 2]}),flush=True)
 print(json.dumps({'result': {'pid': os.getpid()}}),flush=True)
"""

    def start(
        args: list[str],
        *,
        stdin: int,
        stdout: int,
        stderr: int,
        text: Literal[True],
        encoding: str,
        env: dict[str, str],
        bufsize: int,
        start_new_session: bool,
    ) -> subprocess.Popen[str]:
        assert args == [sys.executable, "-m", "app.core.cuda_worker"]
        return real_popen(
            [sys.executable, "-u", "-c", code],
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            text=text,
            encoding=encoding,
            env=env,
            bufsize=bufsize,
            start_new_session=start_new_session,
        )

    def no_idle_watch(worker: client.GpuWorker) -> None:
        pass

    monkeypatch.setattr(client.subprocess, "Popen", start)
    monkeypatch.setattr(client.GpuWorker, "_idle_watch", no_idle_watch)
    obj = client.GpuWorker()
    try:
        yield obj
    finally:
        obj.dispose()


def test_worker_reused_then_crash_releases_gpu(worker: client.GpuWorker) -> None:
    a = worker.request({"action": "ok"})
    assert worker.request({"action": "ok"}) == a
    with pytest.raises(client.GpuFailure, match="exited"):
        worker.request({"action": "crash"})
    assert worker.process is None
    assert worker.gpu_lock is None
    assert worker.request({"action": "ok"}) != a


@pytest.mark.parametrize("action", ["invalid", "transcribe"])
def test_invalid_worker_message_releases_worker(worker: client.GpuWorker, action: str) -> None:
    with pytest.raises(client.GpuFailure, match="Invalid"):
        worker.request({"action": action})
    assert worker.process is None
    assert worker.gpu_lock is None


def test_native_hang_can_be_cancelled(worker: client.GpuWorker) -> None:
    def cancel(current: float, total: float) -> Never:
        raise RuntimeError("CancelledByUser")

    with pytest.raises(RuntimeError, match="CancelledByUser"):
        worker.request({"action": "hang"}, cancel)
    assert worker.process is None
    assert worker.gpu_lock is None


def test_worker_timeout_is_bounded(
    worker: client.GpuWorker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client, "OPERATION_TIMEOUT", 0.1)
    with pytest.raises(client.GpuFailure, match="limit"):
        worker.request({"action": "hang"})
    assert worker.process is None


def test_container_pid_one_is_a_valid_worker_parent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import io
    import json
    from types import SimpleNamespace

    from app.core import cuda_worker, transcription_settings

    monkeypatch.setattr(
        cuda_worker,
        "sys",
        SimpleNamespace(
            platform="linux",
            stdin=io.StringIO(
                json.dumps(
                    {"action": "invalid", "runtime": {"whisper_cuda_compute_type": "float16"}}
                )
                + "\n"
            ),
        ),
    )
    monkeypatch.setattr(cuda_worker, "signal", SimpleNamespace(SIGKILL=9))
    monkeypatch.setattr(cuda_worker.os, "getppid", lambda: 1)

    def prctl(*args: int) -> int:
        return 0

    def fake_libc(name: str | None) -> SimpleNamespace:
        return SimpleNamespace(prctl=prctl)

    def supported(device: str) -> list[str]:
        return ["float16"]

    monkeypatch.setattr(cuda_worker.ctypes, "CDLL", fake_libc)
    monkeypatch.setattr(transcription_settings, "supported_compute_types", supported)
    cuda_worker.main()
    assert json.loads(capsys.readouterr().out)["error"] == "Unknown GPU worker action"
