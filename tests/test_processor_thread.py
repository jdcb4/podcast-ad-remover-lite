"""Run the real scheduler loop without downloading media or contacting a provider."""

import asyncio
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.models import Episode
from app.core.processor import Processor
from app.core.scheduler import ProcessorThread
from app.core.worker_health import worker_status
from app.infra.database import get_db_connection, init_db
from app.infra.repository import JobRepository


def wait_for(predicate: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 8
    while not predicate():
        if time.monotonic() > deadline:
            pytest.fail("Worker did not reach expected state")
        time.sleep(0.025)


@pytest.fixture
def cloud_worker(isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "PROCESSOR_ENABLED", True)
    monkeypatch.setattr(settings, "PROCESSOR_IN_PROCESS", True)
    monkeypatch.setattr(settings, "CLOUD_AUDIO", True)
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "offline-fixture")
    init_db()


def test_thread_lifecycle_and_restart(cloud_worker: None) -> None:
    from app.main import app

    prior: str | None = None
    for _ in range(2):
        with TestClient(app) as client:
            child = app.state.processor_process
            assert isinstance(child, ProcessorThread)
            wait_for(
                lambda previous=prior: worker_status().get("worker_id") not in (None, previous)
            )
            prior = worker_status().get("worker_id")
            assert prior is not None
            assert child.is_alive()
            assert client.get("/health").status_code == 200
        assert not child.is_alive()
        assert not hasattr(app.state, "processor_process")
        assert not hasattr(app.state, "processor_supervisor")


def test_shutdown_releases_claim_and_does_not_refill(
    cloud_worker: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    with get_db_connection() as db:
        db.execute(
            "INSERT INTO subscriptions(id,feed_url,title,slug) VALUES(10,'https://example.com/rss','Test','test')"
        )
        for i in (1, 2):
            db.execute(
                "INSERT INTO episodes(id,subscription_id,guid,title,original_url,status) VALUES(?,10,?,'Test','https://example.com/audio','pending')",
                (i, str(i)),
            )
        db.commit()
    jobs = JobRepository()
    for i in (1, 2):
        jobs.enqueue(i)
    started = threading.Event()
    ended = threading.Event()
    launches: list[int | None] = []

    async def no_fetch(_self: Processor) -> None:
        return

    async def hold(_self: Processor, ep: Episode, _sub: object, _claim: object) -> None:
        launches.append(ep.id)
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            ended.set()

    monkeypatch.setattr(Processor, "check_feeds", no_fetch)
    monkeypatch.setattr(Processor, "_process_episode_inner", hold)
    worker = ProcessorThread()
    worker.start()
    try:
        assert started.wait(8)
        assert jobs.count_running() == 1
        # A web handler must never become a second scheduler in this interpreter.
        web = Processor()
        monkeypatch.setattr(web.job_repo, "count_running", lambda: pytest.fail("web polled queue"))
        asyncio.run(web.process_queue())
    finally:
        worker.request_stop()
        worker.join(8)
    assert not worker.is_alive()
    assert ended.is_set()
    assert len(launches) == 1
    assert jobs.count_running() == 0
    assert len(jobs.claim_due(2)) == 2


def test_stop_before_thread_initializes(
    cloud_worker: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()

    async def observe_start(_self: Processor) -> None:
        started.set()

    monkeypatch.setattr(Processor, "run_loop", observe_start)
    worker = ProcessorThread()
    worker.request_stop()
    worker.start()
    worker.join(8)
    assert not worker.is_alive()
    assert not started.is_set()
