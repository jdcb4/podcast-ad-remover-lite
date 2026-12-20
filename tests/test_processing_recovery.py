from __future__ import annotations

import asyncio
import multiprocessing
import shutil
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from multiprocessing.queues import Queue
from multiprocessing.synchronize import Barrier as ProcessBarrier
from pathlib import Path
from threading import Barrier, BrokenBarrierError
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.core.artifacts import episode_directory, legacy_directory
from app.core.config import settings
from app.core.processing_contracts import Analysis, TimedText, Transcript
from app.core.publication import atomic_write
from app.infra.jobs import Claim
from app.infra.repository import (
    EpisodeRepository,
    JobRepository,
    StaleAttempt,
)
from tests.processor_probe import ProcessorProbe, fixture_analysis, install_ad_fixture

EpisodeStores = tuple[EpisodeRepository, JobRepository]


def test_claim_capacity_is_transactional_between_independent_connections(
    episodes: EpisodeStores,
) -> None:
    barrier = Barrier(2)

    def claim() -> list[Claim]:
        barrier.wait()
        return JobRepository().claim_due(2, max_running=2)

    with ThreadPoolExecutor(2) as workers:
        futures = [workers.submit(claim) for _ in range(2)]
        results = [future.result(timeout=30) for future in futures]
    assert sum(map(len, results)) == 2
    assert JobRepository().count_running() == 2


def _claim_in_process(barrier: ProcessBarrier, results: Queue[tuple[str, int | str]]) -> None:
    try:
        barrier.wait(timeout=15)
        results.put(("ok", len(JobRepository().claim_due(2, max_running=2))))
    except (BrokenBarrierError, sqlite3.Error, OSError, RuntimeError) as error:
        results.put(("error", repr(error)))


def test_global_capacity_between_separately_spawned_processes(
    episodes: EpisodeStores, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATA_DIR", settings.DATA_DIR)
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    results: Queue[tuple[str, int | str]] = context.Queue()
    workers = [context.Process(target=_claim_in_process, args=(barrier, results)) for _ in range(2)]
    try:
        for worker in workers:
            worker.start()
        claims = [results.get(timeout=30) for _ in workers]
        for worker in workers:
            worker.join(timeout=10)
            assert worker.exitcode == 0
        assert all(status == "ok" for status, _count in claims), claims
        assert sum(int(count) for _, count in claims) == 2
        assert JobRepository().count_running() == 2
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join(timeout=5)
        results.close()


def test_cancel_retry_retains_lease_and_fences_late_updates(episodes: EpisodeStores) -> None:
    repo, jobs = episodes
    claim = jobs.claim_due(1)[0]
    worker = EpisodeRepository(attempt=(claim["job_id"], claim["claim_token"]))
    repo.reset_status(claim["id"])
    repo.update_status(claim["id"], "pending")
    assert jobs.is_running_for_episode(claim["id"])
    assert all(c["id"] != claim["id"] for c in jobs.claim_due(10))
    with pytest.raises(StaleAttempt):
        worker.update_progress(claim["id"], "late transcription", 70)
    jobs.acknowledge(claim["job_id"], claim["claim_token"])
    replacement = jobs.claim_due(1)[0]
    assert replacement["id"] == claim["id"]
    with pytest.raises(StaleAttempt):
        worker.update_status(claim["id"], "completed", filename="wrong.mp3")
    jobs.acknowledge(claim["job_id"], claim["claim_token"])
    assert jobs.is_running_for_episode(claim["id"])


def test_atomic_feed_failure_retains_previous_complete_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "feed.xml"
    output.write_text("<rss>previous</rss>")

    def fail(*args: object) -> None:
        raise OSError("injected replacement failure")

    monkeypatch.setattr("app.core.publication.os.replace", fail)
    with pytest.raises(OSError, match="injected replacement failure"):
        atomic_write(str(output), "<rss>replacement</rss>")
    assert output.read_text() == "<rss>previous</rss>"
    assert list(tmp_path.iterdir()) == [output]


def test_storage_identity_does_not_depend_on_feed_guid(episodes: EpisodeStores) -> None:
    assert legacy_directory("show", "..") is None
    assert episode_directory("show", 91) != episode_directory("show", 92)
    with pytest.raises(ValueError, match="Invalid episode storage component"):
        settings.get_episode_dir("..", "episode")


@pytest.mark.asyncio
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg required")
async def test_pipeline_preserves_publication_on_feed_failure_and_failed_reprocess(
    local_audio_backend: None,
    episodes: EpisodeStores,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, jobs = episodes
    source = tmp_path / "fixture.mp3"
    await asyncio.to_thread(
        subprocess.run,
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=4",
            str(source),
        ],
        check=True,
        timeout=30,
    )

    async def download(url: str, directory: str, **kwargs: object) -> str:
        target = Path(directory) / "original.mp3"
        shutil.copyfile(source, target)
        return str(target)

    async def notify(*args: object, **kwargs: object) -> None:
        pass

    monkeypatch.setattr(
        "app.core.episode_pipeline.get_source_adapter",
        Mock(return_value=SimpleNamespace(download=download)),
    )
    monkeypatch.setattr("app.core.episode_pipeline.send_notification_async", notify)
    claim = jobs.claim_due(1)[0]
    processor = ProcessorProbe()
    processor.ep_repo = EpisodeRepository(attempt=(claim["job_id"], claim["claim_token"]))
    install_ad_fixture(processor, monkeypatch)

    def fail_feed(*args: object) -> None:
        raise OSError("injected feed write failure")

    with monkeypatch.context() as patch:
        patch.setattr(processor.rss_gen, "generate_feed", fail_feed)
        first = await processor.run_claim(claim)
    assert first.status == "completed"
    assert first.publication_pending
    assert first.local_filename is not None
    assert await asyncio.to_thread(Path(first.local_filename).is_file)
    assert first.output_duration is not None
    assert 1.8 < first.output_duration < 2.2
    old_audio, old_guid = first.local_filename, first.guid
    await ProcessorProbe().publish_pending_feeds()
    assert not processor.episode(first.id).publication_pending
    assert "2</itunes:duration>" in (Path(settings.FEEDS_DIR) / "show.xml").read_text()
    await ProcessorProbe().version_episode(first.id)
    # Changed source forces fresh analysis rather than the valid classification cache.
    await asyncio.to_thread(
        subprocess.run,
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:duration=4",
            str(source),
        ],
        check=True,
        timeout=30,
    )
    repo.reset_status(first.id)
    repo.update_status(first.id, "pending")
    assert processor.episode(first.id).local_filename == old_audio
    assert processor.episode(first.id).guid == old_guid
    assert any(ep["id"] == first.id for ep in repo.get_completed_by_subscription(90))
    replacement = next(c for c in jobs.claim_due(10) if c["id"] == first.id)
    worker = ProcessorProbe()
    worker.ep_repo = EpisodeRepository(attempt=(replacement["job_id"], replacement["claim_token"]))
    worker.transcriber = processor.transcriber

    def fail_analysis(*args: object, **kwargs: object) -> None:
        raise RuntimeError("injected provider failure")

    monkeypatch.setattr(worker.ad_detector, "classify_timeline", fail_analysis)
    monkeypatch.setattr(
        "app.core.episode_pipeline.get_source_adapter",
        Mock(return_value=SimpleNamespace(download=download)),
    )
    monkeypatch.setattr("app.core.episode_pipeline.send_notification_async", notify)
    failed = await worker.run_claim(replacement)
    assert failed.status == "failed"
    assert failed.local_filename == old_audio
    assert await asyncio.to_thread(Path(old_audio).exists)
    assert failed.guid == old_guid
    assert any(ep["id"] == first.id for ep in repo.get_completed_by_subscription(90))


@pytest.mark.asyncio
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg required")
async def test_retry_reuses_verified_transcription_and_analysis(
    local_audio_backend: None,
    episodes: EpisodeStores,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, jobs = episodes
    from app.core.audio import AudioProcessor

    source = tmp_path / "source.mp3"
    await asyncio.to_thread(
        subprocess.run,
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=4",
            str(source),
        ],
        check=True,
        timeout=30,
    )
    calls = {"transcribe": 0, "detect": 0, "download": 0}

    async def download(url: str, directory: str, **kwargs: object) -> str:
        calls["download"] += 1
        path = Path(directory) / "original.mp3"
        shutil.copyfile(source, path)
        return str(path)

    def transcribe(*args: object, **kwargs: object) -> Transcript:
        calls["transcribe"] += 1
        return {"segments": [{"start": 0, "end": 4, "text": "hello"}]}

    def detect(units: list[TimedText], *args: object, **kwargs: object) -> Analysis:
        calls["detect"] += 1
        return fixture_analysis(units)

    async def notify(*args: object, **kwargs: object) -> None:
        pass

    monkeypatch.setattr(
        "app.core.episode_pipeline.get_source_adapter",
        Mock(return_value=SimpleNamespace(download=download)),
    )
    monkeypatch.setattr("app.core.episode_pipeline.send_notification_async", notify)
    original_cut = AudioProcessor.remove_segments

    def fail_cut(*args: object, **kwargs: object) -> None:
        raise OSError("injected FFmpeg failure")

    monkeypatch.setattr(AudioProcessor, "remove_segments", fail_cut)
    first = jobs.claim_due(1)[0]
    worker = ProcessorProbe()
    worker.ep_repo = EpisodeRepository(attempt=(first["job_id"], first["claim_token"]))
    monkeypatch.setattr(worker.transcriber, "transcribe", transcribe)
    monkeypatch.setattr(worker.ad_detector, "classify_timeline", detect)
    assert (await worker.run_claim(first)).status == "failed"
    repo.update_status(first["id"], "pending")
    second = next(c for c in jobs.claim_due(10) if c["id"] == first["id"])
    monkeypatch.setattr(AudioProcessor, "remove_segments", original_cut)
    worker.ep_repo = EpisodeRepository(attempt=(second["job_id"], second["claim_token"]))
    assert (await worker.run_claim(second)).status == "completed"
    assert calls == {"transcribe": 1, "detect": 1, "download": 1}
