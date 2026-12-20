from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Never

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from filelock import FileLock
from starlette.middleware.sessions import SessionMiddleware

from app.core import cuda_runtime as cuda
from app.core import cuda_setup as setup
from app.core.config import settings
from app.infra.database import get_db_connection, init_db

Tasks = list[Callable[[], None]]


@pytest.fixture
def configured(isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Tasks:
    init_db()
    tasks: Tasks = []

    class Thread:
        def __init__(
            self,
            target: Callable[[FileLock, dict[str, object], int], None],
            args: tuple[FileLock, dict[str, object], int],
            *,
            daemon: bool,
        ) -> None:
            self.target, self.args = target, args

        def start(self) -> None:
            tasks.append(lambda: self.target(*self.args))

    monkeypatch.setattr(setup.threading, "Thread", Thread)
    monkeypatch.setattr(cuda, "install_bundle", lambda: None)
    monkeypatch.setattr(cuda, "installed", lambda: True)
    from app.core import cuda_client

    def probe(runtime: Mapping[str, object]) -> cuda_client.ProbeResult:
        precision = runtime.get("whisper_cuda_compute_type") or "float16"
        assert isinstance(precision, str)
        return {"supported": ["float32", "float16"], "precision": precision}

    monkeypatch.setattr(cuda_client, "probe", probe)
    return tasks


def test_cpu_startup_never_downloads(configured: Tasks, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CUDA_SETUP", False)
    setup.startup()
    assert not configured
    assert setup.preferences()["whisper_device"] == "cpu"


def test_bootstrap_success_and_manual_cpu_precedence(
    configured: Tasks, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "CUDA_SETUP", True)
    setup.startup()
    configured.pop()()
    assert setup.preferences()["whisper_device"] == "cuda"
    assert setup.ready(setup.preferences())
    with get_db_connection() as conn:
        conn.execute("UPDATE app_settings SET whisper_device='cpu', whisper_choice_version=1")
        conn.commit()
    setup.startup()
    assert not configured
    assert setup.preferences()["whisper_device"] == "cpu"


def test_newer_manual_choice_wins_setup_race(configured: Tasks) -> None:
    assert setup.start_setup()
    assert not setup.start_setup()  # Serialized across requests/processes.
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE app_settings SET whisper_choice_version=whisper_choice_version+1, whisper_model='small'"
        )
        conn.commit()
    configured.pop()()
    assert setup.preferences()["whisper_device"] == "cpu"
    assert setup.preferences()["whisper_model"] == "small"


def test_failed_setup_preserves_preferences_and_retry_unlocks(
    configured: Tasks, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> Never:
        raise RuntimeError("No NVIDIA device exposed")

    monkeypatch.setattr(cuda, "install_bundle", fail)
    assert setup.start_setup()
    configured.pop()()
    assert setup.preferences()["whisper_device"] == "cpu"
    assert cuda.state()["phase"] == "failed"
    assert not cuda.state()["probe_requested"]
    assert setup.start_setup()
    configured.pop()()


def test_requested_gpu_revalidated_with_flag_off(
    configured: Tasks, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert setup.start_setup()
    configured.pop()()
    monkeypatch.setattr(settings, "CUDA_SETUP", False)
    setup.startup()
    assert not setup.ready(setup.preferences())
    configured.pop()()
    assert setup.ready(setup.preferences())


def test_admin_settings_validation_and_other_page_preservation(
    local_audio_backend: None, configured: Tasks
) -> None:
    from app.web import router as web

    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test-only")
    app.include_router(web.router)
    with TestClient(app) as client:
        assert (
            client.post(
                "/admin/ai/update", data={"section": "ai_transcription", "whisper_device": "cuda"}
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/admin/ai/update",
                data={"section": "ai_transcription", "whisper_compute_type": "made-up"},
            ).status_code
            == 400
        )
        response = client.post(
            "/admin/ai/cuda/setup", headers={"Origin": "https://evil.test"}, follow_redirects=False
        )
        assert response.status_code == 403
        response = client.post("/admin/ai/cuda/setup", follow_redirects=False)
        assert response.status_code == 303
        configured.pop()()
        before = setup.preferences()
        client.post("/admin/ai/update", data={"section": "ai_voice"})
        after = setup.preferences()
        assert all(
            before[key] == after[key]
            for key in ("whisper_device", "whisper_compute_type", "whisper_cuda_compute_type")
        )
        response = client.get("/admin/ai/transcription")
        assert response.status_code == 200
        assert "Set up / test GPU" in response.text
        assert "cuda-setup.js" in response.text
        with get_db_connection() as conn:
            conn.execute("UPDATE app_settings SET auth_enabled=1")
            conn.commit()
        assert client.post("/admin/ai/cuda/setup").status_code == 401


def test_gpu_failure_retries_cpu_once_and_quarantines(
    local_audio_backend: None, configured: Tasks, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import cuda_client
    from app.core.ai_services import Transcriber

    assert setup.start_setup()
    configured.pop()()
    calls: list[object] = []

    class Worker:
        def request(self, *args: object) -> Never:
            calls.append("gpu")
            raise cuda_client.GpuFailure("out of GPU memory")

        def dispose(self) -> None:
            pass

    monkeypatch.setattr(cuda_client, "GpuWorker", Worker)
    t = Transcriber()

    def cpu(_audio: str, _callback: object, runtime: dict[str, object]) -> dict[str, object]:
        calls.append(runtime["whisper_compute_type"])
        return {"segments": [], "text": ""}

    monkeypatch.setattr(t, "transcribe_local", cpu)
    first = t.transcribe("fixture")
    assert "_execution" in first
    assert first["_execution"]["device"] == "cpu"
    t.transcribe("fixture")
    assert calls == ["gpu", "float32", "float32"]
    assert cuda.state()["disabled"]


def test_cancellation_does_not_trigger_cpu_retry(
    configured: Tasks, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import cuda_client
    from app.core.ai_services import Transcriber

    assert setup.start_setup()
    configured.pop()()

    class Worker:
        def request(self, *args: object) -> Never:
            raise RuntimeError("CancelledByUser")

        def dispose(self) -> None:
            pass

    monkeypatch.setattr(cuda_client, "GpuWorker", Worker)
    t = Transcriber()

    def fail_retry(*_args: object) -> None:
        pytest.fail("CPU retry after cancellation")

    monkeypatch.setattr(t, "transcribe_local", fail_retry)
    with pytest.raises(RuntimeError, match="CancelledByUser"):
        t.transcribe("fixture")
