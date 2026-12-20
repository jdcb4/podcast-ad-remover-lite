import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from xml.etree import ElementTree

import pytest

from app.core import gemini_quota as quota
from app.core.audio import AudioProcessor, EmptyAudioResult
from app.core.config import settings
from app.core.rss_gen import RSSGenerator
from app.infra.database import get_db_connection, init_db
from app.infra.repository import (
    EpisodeRepository,
    JobRepository,
    StaleAttempt,
)
from tests.gemini_fakes import MODEL, error, provider
from tests.processor_probe import ProcessorProbe


def test_no_retained_segments_never_invokes_ffmpeg(
    local_audio_backend: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AudioProcessor, "get_duration", Mock(return_value=10))
    monkeypatch.setattr(
        AudioProcessor,
        "_run_ffmpeg",
        Mock(side_effect=AssertionError("FFmpeg called with no retained audio")),
    )
    with pytest.raises(EmptyAudioResult, match="Skipped/non-episode"):
        AudioProcessor.remove_segments(
            "source",
            "output",
            [{"start": 0, "end": 5}, {"start": 4, "end": 12}],
            warning_tones={"start": True, "middle": True, "end": True},
        )


def test_failed_source_probe_is_not_a_non_episode(
    local_audio_backend: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AudioProcessor, "get_duration", Mock(return_value=0))
    with pytest.raises(ValueError, match="Source audio") as caught:
        AudioProcessor.remove_segments("source", "output", [{"start": 0, "end": 10}])
    assert not isinstance(caught.value, EmptyAudioResult)


@pytest.mark.asyncio
@pytest.mark.parametrize("workflow", ["complete_timeline"])
@pytest.mark.parametrize("previous_publication", [False, True])
async def test_empty_removal_is_terminal_and_excluded_from_both_feeds(
    local_audio_backend: None,
    isolated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    workflow: str,
    previous_publication: bool,
) -> None:
    init_db()
    old_audio = Path(settings.PODCASTS_DIR) / "show" / "prior.mp3"
    old_audio.parent.mkdir()
    if previous_publication:
        old_audio.write_bytes(b"previous-publication")
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO subscriptions(id,feed_url,title,slug,processing_workflow) VALUES(1,'https://example.com/feed','Show','show',?)",
            (workflow,),
        )
        conn.execute(
            "INSERT INTO episodes(id,subscription_id,guid,title,original_url,status,duration,local_filename) VALUES(1,1,'guid','Promo','https://example.com/audio','pending',10,?)",
            (str(old_audio) if previous_publication else None,),
        )
        conn.commit()
    rss = RSSGenerator()
    rss.generate_feed(1)
    rss.generate_unified_feed()
    if previous_publication:
        assert (
            len(ElementTree.parse(Path(settings.FEEDS_DIR) / "unified.xml").findall(".//item")) == 1
        )

    async def download(url: str, directory: str, **kwargs: object) -> str:
        source = Path(directory) / "original.mp3"
        source.write_bytes(b"fixture-source")
        return str(source)

    monkeypatch.setattr(
        "app.core.episode_pipeline.get_source_adapter",
        Mock(return_value=SimpleNamespace(download=download)),
    )
    monkeypatch.setattr(AudioProcessor, "get_duration", Mock(return_value=10))
    monkeypatch.setattr(
        AudioProcessor,
        "_run_ffmpeg",
        Mock(side_effect=AssertionError("FFmpeg invoked for empty audio")),
    )
    worker = ProcessorProbe()
    monkeypatch.setattr(
        worker.transcriber,
        "transcribe",
        Mock(return_value={"segments": [{"start": 0, "end": 10, "text": "Advertising only."}]}),
    )
    monkeypatch.setattr(
        worker.ad_detector,
        "_get_provider",
        lambda: SimpleNamespace(
            generate_structured=Mock(
                return_value=json.dumps(
                    {
                        "segments": [
                            {"first_id": 1, "last_id": 1, "label": "Ad", "reason": "Promotion"}
                        ],
                        "summary": "This episode includes a promotion. It contains no editorial audio.",
                    }
                )
            )
        ),
    )
    jobs = JobRepository()
    jobs.enqueue(1)
    claim = jobs.claim_due(1)[0]
    worker.ep_repo = EpisodeRepository(attempt=(claim["job_id"], claim["claim_token"]))
    await worker.run_claim(claim)
    # The outer task's deletion finalizer must not change the skip reason or delete old media.
    worker.finalize_episode_deletion(1)
    result = worker.episode(1)
    assert result.status == "ignored"
    assert result.processing_step == "skipped/non-episode"
    assert result.error_message is not None
    assert "no retained audio" in result.error_message
    assert result.next_retry_at is None
    with get_db_connection() as conn:
        assert (
            conn.execute("SELECT status FROM jobs WHERE id=?", (claim["job_id"],)).fetchone()[0]
            == "completed"
        )
    assert jobs.claim_due(1) == []
    for filename in ("show.xml", "unified.xml"):
        assert ElementTree.parse(Path(settings.FEEDS_DIR) / filename).findall(".//item") == []
    if previous_publication:
        assert old_audio.read_bytes() == b"previous-publication"


def test_stale_worker_cannot_skip_replacement_job(
    episodes: tuple[EpisodeRepository, JobRepository],
) -> None:
    repo, jobs = episodes
    claim = jobs.claim_due(1)[0]
    worker = EpisodeRepository(attempt=(claim["job_id"], claim["claim_token"]))
    repo.reset_status(claim["id"])
    with pytest.raises(StaleAttempt):
        worker.mark_non_episode(claim["id"], "stale")


@pytest.mark.asyncio
async def test_exhausted_cascade_schedules_job_without_permanent_failure(
    local_audio_backend: None,
    episodes: tuple[EpisodeRepository, JobRepository],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, jobs = episodes
    claim = jobs.claim_due(1)[0]
    quota.record_error(MODEL, error(message="daily quota exceeded"))
    instance, calls = provider(monkeypatch, [], models=[MODEL])

    async def download(url: str, directory: str, **kwargs: object) -> str:
        source = Path(directory) / "original.mp3"
        source.write_bytes(b"fixture-source")
        return str(source)

    monkeypatch.setattr(
        "app.core.episode_pipeline.get_source_adapter",
        Mock(return_value=SimpleNamespace(download=download)),
    )
    worker = ProcessorProbe()
    monkeypatch.setattr(
        worker.transcriber,
        "transcribe",
        Mock(return_value={"segments": [{"start": 0, "end": 4, "text": "Text"}]}),
    )

    def classify(*args: object, **kwargs: object) -> str:
        return instance.generate("test")

    monkeypatch.setattr(worker.ad_detector, "classify_timeline", classify)
    monkeypatch.setattr(AudioProcessor, "get_duration", Mock(return_value=4))
    worker.ep_repo = EpisodeRepository(attempt=(claim["job_id"], claim["claim_token"]))
    result = await worker.run_claim(claim)
    assert result.status == "rate_limited"
    assert result.next_retry_at is not None
    assert result.retry_count == 0
    with get_db_connection() as conn:
        job = conn.execute("SELECT * FROM jobs WHERE id=?", (claim["job_id"],)).fetchone()
    assert job["status"] == "rate_limited"
    assert job["provider_call_count"] == 0
    assert not calls
