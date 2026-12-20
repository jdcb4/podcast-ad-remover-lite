"""Private JSON-lines worker, launched only with the selected CUDA library paths."""

import ctypes
import json
import os
import signal
import sys
import tempfile
import wave
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict

from app.core.processing_contracts import Transcript

if TYPE_CHECKING:
    from app.core.ai_services import Runtime, Transcriber
    from app.core.cuda_client import ProbeResult


class _Command(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True, extra="forbid")
    action: str
    runtime: dict[str, str | int | None]
    audio: str | None = None


def emit(value: object) -> None:
    print(json.dumps(value, allow_nan=False), flush=True)


def _probe(transcriber: "Transcriber", runtime: "Runtime") -> None:
    transcriber.load_model(runtime)
    if transcriber.model is None:
        raise RuntimeError("Transcription model did not load")
    with tempfile.TemporaryDirectory(prefix="cuda-probe-") as tmp:
        audio = str(Path(tmp) / "silence.wav")
        with wave.open(audio, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(b"\0" * 32000)
        segments, _ = transcriber.model.transcribe(audio, beam_size=1)
        list(segments)  # Inference is lazy: loading alone is not a GPU test.


def _execute(command: _Command, transcriber: "Transcriber") -> "ProbeResult | Transcript":
    from app.core.transcription_settings import supported_compute_types

    if command.action not in ("probe", "transcribe"):
        raise ValueError("Unknown GPU worker action")
    runtime = command.runtime
    supported = supported_compute_types("cuda")
    precision = runtime.get("whisper_cuda_compute_type")
    if command.action == "probe" and not precision:
        precision = "float16" if "float16" in supported else "float32"
    if not isinstance(precision, str) or precision not in supported:
        raise ValueError("Selected GPU precision is unsupported on this GPU")
    runtime.update(_execution_device="cuda", _execution_precision=precision)
    if command.action == "probe":
        _probe(transcriber, runtime)
        return {"supported": supported, "precision": precision}
    if not command.audio:
        raise ValueError("Missing GPU input file")
    return transcriber.transcribe_local(
        command.audio, lambda current, total: emit({"progress": [current, total]}), runtime
    )


def main() -> None:
    # Linux containers include Docker Desktop/WSL2. Do not leave orphan GPU allocations.
    parent = os.getppid()
    if sys.platform == "linux":
        if ctypes.CDLL(None).prctl(1, signal.SIGKILL) != 0:
            raise RuntimeError("Cannot establish GPU worker parent-death protection")
        # The web server may legitimately be PID 1 in Docker.
        if os.getppid() != parent:
            return
    from app.core.ai_services import Transcriber

    transcriber = Transcriber()
    for line in sys.stdin:
        try:
            command = _Command.model_validate_json(line)
            emit({"result": _execute(command, transcriber)})
        except (ValueError, OSError, RuntimeError, ImportError, wave.Error) as exc:
            # A model error may contain a signed URL or a local audio path.
            message = (
                str(exc)
                if str(exc)
                in {
                    "Unknown GPU worker action",
                    "Selected GPU precision is unsupported on this GPU",
                    "Missing GPU input file",
                }
                else "GPU worker operation failed"
            )
            emit({"error": message})


if __name__ == "__main__":
    main()
