from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Never
from unittest.mock import Mock

import httpx
import pytest

from app.core.ai_services import PermanentProviderError
from app.core.audio import AudioProcessor
from app.core.provider_budget import ProviderBudgetExceeded
from app.core.time_utils import now_utc
from app.infra.database import get_db_connection
from app.infra.repository import EpisodeRepository, JobRepository
from tests.processor_probe import ProcessorProbe


@pytest.mark.asyncio
@pytest.mark.parametrize("previous_retries,delay", list(enumerate((5, 10, 20, 40, 80, 180, None))))
async def test_analysis_timeout_schedules_durable_retries_then_notifies(
    local_audio_backend: None,
    episodes: tuple[EpisodeRepository, JobRepository],
    monkeypatch: pytest.MonkeyPatch,
    previous_retries: int,
    delay: int | None,
) -> None:
    _, jobs = episodes
    with get_db_connection() as conn:
        conn.execute("UPDATE episodes SET retry_count=? WHERE id=90", (previous_retries,))
        conn.commit()
    claim = jobs.claim_due(1)[0]
    assert claim["id"] == 90
    clock = now_utc()
    monkeypatch.setattr("app.core.episode_pipeline.now_utc", lambda: clock)

    async def download(url: str, directory: str, **kwargs: object) -> str:
        source = Path(directory) / "original.mp3"
        source.write_bytes(b"fixture-source")
        return str(source)

    notifications: list[tuple[tuple[str, ...], dict[str, object]]] = []

    async def notify(*args: str, **kwargs: object) -> None:
        notifications.append((args, kwargs))

    def timeout(*args: object, **kwargs: object) -> Never:
        raise httpx.ReadTimeout("analysis request timed out")

    monkeypatch.setattr(
        "app.core.episode_pipeline.get_source_adapter",
        Mock(return_value=SimpleNamespace(download=download)),
    )
    monkeypatch.setattr("app.core.episode_pipeline.send_notification_async", notify)
    monkeypatch.setattr(AudioProcessor, "get_duration", Mock(return_value=4))
    worker = ProcessorProbe()
    worker.ep_repo = EpisodeRepository(attempt=(claim["job_id"], claim["claim_token"]))
    monkeypatch.setattr(
        worker.transcriber,
        "transcribe",
        Mock(return_value={"segments": [{"start": 0, "end": 4, "text": "Text"}]}),
    )
    monkeypatch.setattr(worker.ad_detector, "classify_timeline", timeout)
    episode = await worker.run_claim(claim)
    assert episode.status == "failed"
    assert episode.local_filename is None
    with get_db_connection() as conn:
        job = dict(conn.execute("SELECT * FROM jobs WHERE id=?", (claim["job_id"],)).fetchone())
    if delay is None:
        assert episode.next_retry_at is None
        assert job["status"] == "failed"
        assert len(notifications) == 1
        args, kwargs = notifications[0]
        assert args[0:2] == ("breaking_error", "Episode processing failed")
        assert "failed after all retry attempts: analysis request timed out" in args[2]
        assert kwargs["severity"] == "error"
    else:
        assert episode.retry_count == previous_retries + 1
        assert episode.next_retry_at == clock + timedelta(minutes=delay)
        assert job["status"] == "retry_scheduled"
        assert notifications == []
        assert all(c["id"] != 90 for c in jobs.claim_due(10))
        # A fresh repository can claim the durable retry once its due time arrives.
        with get_db_connection() as conn:
            conn.execute(
                "UPDATE jobs SET next_run_at=datetime('now','-1 second') WHERE id=?",
                (claim["job_id"],),
            )
            conn.commit()
        replacement = type(jobs)().claim_due(1)[0]
        assert replacement["id"] == 90
        assert replacement["retry_count"] == previous_retries + 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        PermanentProviderError("authentication failed"),
        ProviderBudgetExceeded("request budget exhausted"),
    ],
)
async def test_long_retry_does_not_override_terminal_guards(
    episodes: tuple[EpisodeRepository, JobRepository],
    monkeypatch: pytest.MonkeyPatch,
    error: PermanentProviderError | ProviderBudgetExceeded,
) -> None:
    _, jobs = episodes
    claim = jobs.claim_due(1)[0]

    async def fail_download(*args: object, **kwargs: object) -> Never:
        raise error

    async def notify(*args: str, **kwargs: object) -> None:
        pytest.fail("Terminal provider guards unexpectedly notified")

    monkeypatch.setattr(
        "app.core.episode_pipeline.get_source_adapter",
        Mock(return_value=SimpleNamespace(download=fail_download)),
    )
    monkeypatch.setattr("app.core.episode_pipeline.send_notification_async", notify)
    worker = ProcessorProbe()
    worker.ep_repo = EpisodeRepository(attempt=(claim["job_id"], claim["claim_token"]))
    episode = await worker.run_claim(claim)
    assert episode.status == "failed"
    assert episode.next_retry_at is None
    assert all(c["id"] != claim["id"] for c in jobs.claim_due(10))


def test_timeout_default_and_explicit_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.core.config import Settings

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PROVIDER_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("ANALYSIS_TIMEOUT_SECONDS", raising=False)
    assert Settings().PROVIDER_TIMEOUT_SECONDS == 300
    assert Settings().analysis_timeout_seconds == 1800
    monkeypatch.setenv("PROVIDER_TIMEOUT_SECONDS", "480")
    assert Settings().PROVIDER_TIMEOUT_SECONDS == 480
    assert Settings().analysis_timeout_seconds == 480
    monkeypatch.setenv("ANALYSIS_TIMEOUT_SECONDS", "1200")
    assert Settings().analysis_timeout_seconds == 1200
    assert Settings().PROVIDER_TIMEOUT_SECONDS == 480
    from pydantic import ValidationError

    monkeypatch.setenv("ANALYSIS_TIMEOUT_SECONDS", "3601")
    with pytest.raises(ValidationError, match="ANALYSIS_TIMEOUT_SECONDS"):
        Settings()
