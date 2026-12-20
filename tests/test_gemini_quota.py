from __future__ import annotations

import json
import multiprocessing
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Never
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import gemini_quota as quota
from app.core.ai_services import (
    AdDetector,
    Message,
    OpenAIProvider,
    PermanentProviderError,
    RateLimitError,
)
from app.core.config import settings
from app.core.model_defaults import MODEL_DEFAULTS
from app.core.processing_contracts import validated_transcript
from app.core.provider_budget import ProviderBudgetExceeded, current_claim, provider_request
from app.infra.database import get_db_connection, init_db
from app.infra.repository import EpisodeRepository, JobRepository
from tests.gemini_fakes import LITE, MODEL, error, provider
from tests.processor_probe import TimelineProbe

if TYPE_CHECKING:
    from multiprocessing.queues import Queue
    from multiprocessing.synchronize import Barrier


@pytest.fixture
def clock(isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> list[float]:
    init_db()
    now = [datetime(2026, 9, 16, 12, tzinfo=UTC).timestamp()]
    monkeypatch.setattr(quota.time, "time", lambda: now[0])
    return now


def call(model: str = MODEL, tokens: int = 100, actual: int | None = None) -> None:
    with provider_request("gemini", model, gemini_free_tier=True, input_tokens=tokens) as metrics:
        metrics["input_tokens"] = actual


def test_rolling_minute_daily_and_restart(clock: list[float]) -> None:
    for minute in range(4):
        for _ in range(5):
            call()
        with pytest.raises(quota.GeminiCooldown) as caught:
            call()
        if minute < 3:
            assert caught.value.until == clock[0] + 60
        clock[0] += 60
    midnight = quota.day_window(clock[0])[1]
    init_db()  # Restart/migration must preserve usage.
    with pytest.raises(quota.GeminiCooldown) as caught:
        call()
    assert caught.value.until == midnight
    assert quota.usage([MODEL])[0]["day_requests"] == 20
    clock[0] = midnight
    call()
    assert quota.usage([MODEL])[0]["day_requests"] == 1


def test_tokens_reserve_reconcile_and_failed_calls_count(clock: list[float]) -> None:
    call(tokens=249_999, actual=10)
    call(tokens=249_990)
    with pytest.raises(quota.GeminiCooldown, match="token"):
        call(tokens=1)
    assert quota.usage([MODEL])[0]["minute_tokens"] == 250_000
    clock[0] += 60
    with (
        pytest.raises(RuntimeError, match="transport"),
        provider_request("gemini", MODEL, gemini_free_tier=True, input_tokens=42),
    ):
        raise RuntimeError("transport")
    assert quota.usage([MODEL])[0]["day_requests"] == 3
    assert quota.usage([MODEL])[0]["minute_tokens"] == 42
    with pytest.raises(ValueError, match="exceeds"):
        call(tokens=250_001)


def test_cross_worker_atomic_reservations(clock: list[float]) -> None:
    def attempt(_: int) -> bool:
        try:
            call(tokens=100_000)
            return True
        except quota.GeminiCooldown:
            return False

    with ThreadPoolExecutor(8) as workers:
        assert sum(workers.map(attempt, range(8))) == 2
    assert quota.usage([MODEL])[0]["day_requests"] == 2


def test_reservations_survive_an_unfinished_request_and_restart(clock: list[float]) -> None:
    with get_db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        quota.reserve(conn, MODEL, 250_000)
        conn.commit()  # Simulate a worker stopping before usage reconciliation.
    init_db()
    with pytest.raises(quota.GeminiCooldown, match="token"):
        call(tokens=1)
    clock[0] += 60
    call()
    assert quota.usage([MODEL])[0]["day_requests"] == 2


def _process_calls(data_dir: str, barrier: Barrier, results: Queue[int]) -> None:
    settings.DATA_DIR = data_dir
    barrier.wait(timeout=20)
    accepted = 0
    for _ in range(5):
        try:
            call()
            accepted += 1
        except quota.GeminiCooldown:
            pass
    results.put(accepted)


def test_separate_processes_share_model_allowance(isolated_data_dir: Path) -> None:
    init_db()
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    results: Queue[int] = context.Queue()
    workers = [
        context.Process(target=_process_calls, args=(settings.DATA_DIR, barrier, results))
        for _ in range(2)
    ]
    try:
        for worker in workers:
            worker.start()
        assert sum(results.get(timeout=40) for _ in workers) == 5
        for worker in workers:
            worker.join(timeout=10)
            assert worker.exitcode == 0
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join(timeout=5)
        results.close()


@pytest.mark.parametrize(
    "when,hours", [("2026-03-08T08:00:00+00:00", 23), ("2026-11-01T07:00:00+00:00", 25)]
)
def test_pacific_reset_observes_dst(when: str, hours: int) -> None:
    now = datetime.fromisoformat(when).timestamp()
    assert quota.day_window(now)[1] - now == hours * 3600


def test_provider_daily_beats_short_retry_and_persists(clock: list[float]) -> None:
    body = {
        "error": {
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                    "violations": [
                        {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}
                    ],
                },
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "2s"},
            ]
        }
    }
    blocked = quota.record_error(MODEL, error(body=body, headers={"retry-after": "3"}))
    assert blocked is not None
    assert blocked.until == quota.day_window(clock[0])[1]
    init_db()
    with pytest.raises(quota.GeminiCooldown, match="daily"):
        call()
    # A concurrent shorter minute error cannot shorten a daily suspension.
    shorter = quota.record_error(MODEL, error())
    assert shorter is not None
    assert shorter.until == blocked.until
    clock[0] = blocked.until
    call()


@pytest.mark.parametrize(
    "status,message,body,seconds,reason",
    [
        (429, "quota exceeded", {"details": [{"retryDelay": "90.5s"}]}, 90.5, "minute"),
        (
            429,
            "quota exceeded",
            {"details": [{"retryDelay": {"seconds": "70", "nanos": 500000000}}]},
            70.5,
            "minute",
        ),
        (503, "model overloaded", None, 30, "overloaded"),
        (503, "RESOURCE_EXHAUSTED", None, 30, "overloaded"),
        (429, "temporary capacity unavailable", None, 30, "overloaded"),
        (429, "GenerateRequestsPerMinutePerProject quota exceeded", None, 60, "minute"),
    ],
)
def test_error_classification(
    clock: list[float], status: int, message: str, body: object, seconds: float, reason: str
) -> None:
    delay = quota.error_cooldown(error(status, message, body))
    assert delay is not None
    until, why = delay
    assert until == clock[0] + seconds
    assert reason in why


def test_retry_after_http_date_and_long_daily_delay(clock: list[float]) -> None:
    from email.utils import format_datetime

    future = datetime.fromtimestamp(clock[0] + 180, UTC)
    result = quota.error_cooldown(error(headers={"retry-after": format_datetime(future)}))
    assert result is not None
    assert result[0] == clock[0] + 180
    daily = quota.error_cooldown(
        error(message="daily quota exceeded", headers={"retry-after": "172800"})
    )
    assert daily is not None
    assert daily[0] == clock[0] + 172800
    assert quota.error_cooldown(error(404, "not found")) is None


def test_single_model_cooldown_prevents_further_requests(
    clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    instance, calls = provider(monkeypatch, [error(message="daily quota exceeded")])
    for _ in range(2):
        with pytest.raises(RateLimitError):
            instance.generate("test")
    assert calls == [MODEL]
    assert instance.models == [MODEL]
    assert instance.current_key_idx == 0


def test_single_model_schedules_its_daily_reset(
    clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    instance, calls = provider(
        monkeypatch, [error(message="daily quota exceeded")], models=[MODEL, LITE]
    )
    with pytest.raises(RateLimitError) as caught:
        instance.generate("test")
    assert caught.value.get_next_retry_time() == datetime.fromtimestamp(
        quota.day_window(clock[0])[1], UTC
    ).replace(tzinfo=None)
    assert calls == [MODEL]


def test_all_excluded_make_no_requests_or_job_budget_charges(
    episodes: tuple[EpisodeRepository, JobRepository], monkeypatch: pytest.MonkeyPatch
) -> None:
    quota.record_error(MODEL, error(message="daily quota exceeded"))
    quota.record_error(LITE, error())
    instance, calls = provider(monkeypatch, [])
    claim = episodes[1].claim_due(1)[0]
    token = current_claim.set((claim["job_id"], claim["claim_token"]))
    try:
        with pytest.raises(RateLimitError):
            instance.generate("test")
    finally:
        current_claim.reset(token)
    with get_db_connection() as conn:
        assert (
            conn.execute(
                "SELECT provider_call_count FROM jobs WHERE id=?", (claim["job_id"],)
            ).fetchone()[0]
            == 0
        )
    assert not calls


def test_job_budget_rejection_rolls_back_quota_reservation(
    episodes: tuple[EpisodeRepository, JobRepository], monkeypatch: pytest.MonkeyPatch
) -> None:
    claim = episodes[1].claim_due(1)[0]
    token = current_claim.set((claim["job_id"], claim["claim_token"]))
    monkeypatch.setattr(settings, "MAX_PROVIDER_CALLS_PER_JOB", 0)
    try:
        with pytest.raises(ProviderBudgetExceeded):
            call()
    finally:
        current_claim.reset(token)
    assert quota.usage([MODEL])[0]["day_requests"] == 0


@pytest.mark.parametrize(
    "enabled,name", [(False, "gemini"), (True, "openai"), (True, "openrouter"), (True, "custom")]
)
def test_other_providers_never_rotate_credentials(
    clock: list[float], monkeypatch: pytest.MonkeyPatch, enabled: bool, name: str
) -> None:
    instance, calls = provider(
        monkeypatch, [error(message="429 rate limit")], models=[MODEL], enabled=enabled, name=name
    )
    with pytest.raises(RateLimitError):
        instance.generate("test")
    assert len(calls) == 1
    assert instance.current_key_idx == 0
    assert quota.usage([MODEL])[0]["day_requests"] == 0


def test_authentication_stays_actionable(
    clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    instance, _ = provider(monkeypatch, [error(401, "unauthorized")])
    with pytest.raises(PermanentProviderError):
        instance.generate("test")


def test_checkbox_save_reload_scoping_and_usage(timeline_client: TestClient) -> None:
    page = timeline_client.get("/admin/ai/text-analysis")
    assert page.status_code == 200
    assert "Gemini free-tier limits" in page.text

    def checkbox(html: str) -> str:
        match = re.search(r'<input\b[^>]*name="gemini_free_tier_enabled"[^>]*>', html)
        assert match is not None
        return match.group()

    assert "checked" not in checkbox(page.text)
    data = {
        "section": "ai_text",
        "gemini_free_tier_present": "true",
        "gemini_free_tier_enabled": "true",
    }
    assert (
        timeline_client.post("/admin/ai/update", data=data, follow_redirects=False).status_code
        == 303
    )
    call()
    quota.record_error(MODEL, error(message="daily quota exceeded"))
    quota.record_error("gemini-3.8-flash", error(message="daily quota exceeded"))
    # Other AI pages and older forms must not unset this checkbox.
    timeline_client.post(
        "/admin/ai/update", data={"section": "ai_transcription", "whisper_model": "base"}
    )
    timeline_client.post("/admin/ai/update", data={"section": "ai_text"})
    page = timeline_client.get("/admin/ai/text-analysis")
    assert "checked" in checkbox(page.text)
    assert "Requests/day (Pacific)" in page.text
    assert "provider daily quota exhausted; resets at midnight Pacific" in page.text
    with get_db_connection() as conn:
        saved = dict(conn.execute("SELECT * FROM app_settings").fetchone())
    assert saved["gemini_free_tier_enabled"] == 1
    detector = AdDetector()
    detector.settings = saved
    gemini = detector.create_provider("gemini", api_key="test")
    assert isinstance(gemini, OpenAIProvider)
    assert gemini.gemini_free_tier
    assert "gemini-3-flash" not in saved["ai_model_cascade"]
    assert "gemini-3-flash" not in MODEL_DEFAULTS["gemini"]
    timeline_client.post(
        "/admin/ai/update", data={"section": "ai_text", "gemini_free_tier_present": "true"}
    )
    with get_db_connection() as conn:
        assert conn.execute("SELECT gemini_free_tier_enabled FROM app_settings").fetchone()[0] == 0


def test_upgrade_is_additive_backed_up_and_idempotent(
    isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3
    from pathlib import Path

    from app.infra import database

    with monkeypatch.context() as patch:
        patch.setattr(
            database,
            "FORMAL_MIGRATIONS",
            [
                migration
                for migration in database.FORMAL_MIGRATIONS
                if migration[0] != "20260916_0020_gemini_free_tier"
            ],
        )
        init_db()
        with get_db_connection() as conn:
            conn.execute("UPDATE app_settings SET ai_model_cascade='[\"custom-gemini-model\"]'")
            conn.commit()
    backups_before = set(Path(settings.DATA_DIR).glob("backups/*.db"))
    init_db()
    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM app_settings").fetchone()
        assert row["gemini_free_tier_enabled"] == 0
        assert json.loads(row["ai_model_cascade"]) == ["custom-gemini-model"]
    backups = set(Path(settings.DATA_DIR).glob("backups/*.db")) - backups_before
    assert len(backups) == 1
    with sqlite3.connect(str(backups.pop())) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert "gemini_free_tier_enabled" not in {
            row[1] for row in conn.execute("PRAGMA table_info(app_settings)")
        }
    call()
    init_db()
    assert quota.usage([MODEL])[0]["day_requests"] == 1


@pytest.mark.asyncio
async def test_speech_quota_does_not_rotate_keys(
    clock: list[float], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import httpx

    from app.core.speech import generate_speech

    calls: list[httpx.Request] = []
    original = httpx.AsyncClient

    async def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            429, json={"error": {"message": "daily quota exceeded"}}, request=request
        )

    monkeypatch.setattr(
        "app.core.speech.httpx.AsyncClient",
        partial(original, transport=httpx.MockTransport(handle)),
    )
    values = {
        "tts_provider": "gemini",
        "tts_model": "speech-model",
        "tts_voice": "Orus",
        "gemini_free_tier_enabled": 1,
        "gemini_api_key": "one",
    }
    for _ in range(2):
        with pytest.raises(RateLimitError):
            await generate_speech("speech", tmp_path / "audio.wav", values)
    assert len(calls) == 1
    assert quota.usage(["speech-model"])[0]["day_requests"] == 1


@pytest.mark.parametrize(
    "model,rpm,rpd",
    [
        ("gemini-3.5-flash", 5, 20),
        ("gemini-3.5-flash-lite", 15, 500),
        ("gemini-3.6-flash", 5, 20),
        ("gemini-3.8-flash", 5, 20),
        ("gemini-2.5-flash", 5, 20),
        ("gemini-3.1-flash-lite", 15, 500),
        ("gemini-3.7-flash", 5, 20),
    ],
)
def test_requested_model_limits(clock: list[float], model: str, rpm: int, rpd: int) -> None:
    for _ in range(rpm):
        call(model)
    with pytest.raises(quota.GeminiCooldown, match="minute request"):
        call(model)
    clock[0] += 60
    with get_db_connection() as conn:
        conn.execute("UPDATE gemini_quota_state SET requests=? WHERE model=?", (rpd - 1, model))
        conn.commit()
    call(model)
    with pytest.raises(quota.GeminiCooldown, match="daily"):
        call(model)


def test_combined_analysis_propagates_quota(
    clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import timeline

    detector = AdDetector()

    def fail(*args: object, **kwargs: object) -> Never:
        raise RateLimitError("wait")

    monkeypatch.setattr(
        detector, "_get_provider", lambda: SimpleNamespace(generate_structured=fail)
    )
    units, _ = timeline.prepare_timeline({"segments": [{"start": 0, "end": 5, "text": "Text"}]}, 5)
    with pytest.raises(RateLimitError):
        detector.classify_timeline(
            units, 5, {"podcast_name": "Show"}, timeline.make_snapshot({}, {})
        )


@pytest.mark.asyncio
async def test_timeline_summary_wait_preserves_classification_cache(
    clock: list[float], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.core import timeline

    worker = TimelineProbe(tmp_path)
    monkeypatch.setattr(
        "app.core.episode_pipeline.AudioProcessor.get_duration", Mock(return_value=5.0)
    )
    calls: list[dict[str, object]] = []
    retry = datetime.fromtimestamp(clock[0] + 60, UTC).replace(tzinfo=None)

    def generate(messages: list[Message], schema: dict[str, object], mode: str) -> str:
        calls.append(schema)
        if len(calls) == 1:
            return json.dumps(
                {
                    "segments": [
                        {"first_id": 1, "last_id": 1, "label": "Content", "reason": "Discussion"}
                    ],
                    "summary": "Invalid",
                }
            )
        if len(calls) in (2, 3):
            raise RateLimitError("quota wait", retry_at=retry)
        return json.dumps({"summary": "This episode includes discussion. It reviews a topic."})

    monkeypatch.setattr(
        AdDetector,
        "_get_provider",
        Mock(return_value=SimpleNamespace(generate_structured=generate)),
    )
    snapshot = timeline.make_snapshot({"processing_workflow": "complete_timeline"}, {})
    args = (
        validated_transcript({"segments": [{"start": 0, "end": 5, "text": "Discussion"}]}),
        "source",
        "fingerprint",
        snapshot,
    )
    first = await worker.classify(*args)
    assert first["summary_retry_at"] == retry.isoformat()
    with pytest.raises(RateLimitError):
        await worker.classify(*args)
    result = await worker.classify(*args)
    assert result["summary_retry_at"] is None
    assert result["summary"]
    assert calls == [timeline.SCHEMA] + [timeline.SUMMARY_SCHEMA] * 3
