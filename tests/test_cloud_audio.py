import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError
from starlette.middleware.sessions import SessionMiddleware

from app.core import cloud_stt as stt
from app.core.config import settings
from app.core.mp3_frames import MP3, render
from app.core.provider_budget import (
    ProviderBudgetExceeded,
    current_claim,
    provider_request,
)
from app.infra.database import get_db_connection, init_db


def fixture(path: Path, count: int = 2400) -> MP3:
    frame = b"\xff\xfb\x90\x64" + bytes(413)
    path.write_bytes(b"ID3\x04" + bytes(6) + frame * count + b"TAG" + bytes(125))
    return MP3(path)


def test_frame_ranges_and_limits(tmp_path: Path) -> None:
    audio = fixture(tmp_path / "x")
    windows = list(audio.windows(40, 450000, 5))
    assert len(windows) > 2
    assert windows[-1][1] == audio.count
    for i, (a, b) in enumerate(windows):
        out = tmp_path / f"{i}.mp3"
        assert not render(out, [(audio, a, b)])
        assert out.stat().st_size <= 450000
        assert MP3(out).count == b - a
    audio.path.write_bytes(b"not an audio file")
    with pytest.raises(ValueError, match="Unsupported MP3 frame at byte 0"):
        MP3(audio.path)


def test_resume_and_split(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    audio = fixture(tmp_path / "a.mp3", 6000)
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "test")
    calls: list[float] = []

    def send(client: httpx.Client, clip: Path, key: str, meta: stt.Identity) -> dict[str, object]:
        duration = MP3(clip).duration
        calls.append(duration)
        if duration > 120:
            raise stt.ShortenWindow()
        return {
            "segments": [
                {"start": 0, "end": 3, "text": "hello"},
                {"start": duration - 4, "end": duration, "text": "bye"},
            ]
        }

    monkeypatch.setattr(stt, "request", send)
    out = stt.transcribe(audio.path, {}, fingerprint="a")
    assert len(calls) == 3
    assert out["segments"][-1]["end"] == pytest.approx(audio.duration)
    stt.transcribe(audio.path, {}, fingerprint="b")
    assert len(calls) == 6


@pytest.mark.parametrize(
    "provider,model",
    [
        ("openrouter", stt.TURBO),
        ("openai", "whisper-1"),
        ("openai", "gpt-4o-transcribe-diarize"),
        ("gemini", "gemini-3.8-flash"),
    ],
)
def test_provider_contract(tmp_path: Path, provider: str, model: str) -> None:
    clip = fixture(tmp_path / "sample", 2).path
    rows = [{"start": 0, "end": 1, "text": "Hello"}]

    def check(req: httpx.Request) -> httpx.Response:
        if provider == "gemini":
            assert req.headers["x-goog-api-key"] == "test"
            assert req.url.host == "generativelanguage.googleapis.com"
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {"parts": [{"text": json.dumps(rows)}]},
                        }
                    ]
                },
            )
        assert req.headers["authorization"] == "Bearer test"
        assert req.url.host == httpx.URL(stt.ENDPOINTS[provider]).host
        assert (b"deepinfra" in req.content) == (provider == "openrouter")
        assert (b"diarized_json" in req.content) == model.endswith("diarize")
        return httpx.Response(200, json={"segments": rows})

    with httpx.Client(transport=httpx.MockTransport(check)) as c:
        result = stt.request(
            c, clip, "test", stt.identity({"stt_provider": provider, "stt_model": model})
        )
    assert stt.normalize(result, 1) == rows


def test_bad_responses() -> None:
    with pytest.raises(stt.ShortenWindow):
        stt.normalize({"usage": {"seconds": 30}}, 75)
    with pytest.raises(stt.ShortenWindow):
        stt.normalize({"text": "untimed"}, 75)
    with pytest.raises(ValidationError, match="finite number"):
        stt.normalize({"segments": [{"start": 0, "end": float("nan"), "text": "oops"}]}, 75)
    with pytest.raises(stt.RateLimitError):
        stt.checked(httpx.Response(429), "openrouter")
    with pytest.raises(stt.PermanentProviderError):
        stt.checked(httpx.Response(401), "openai")


def test_cloud_settings_preserve_analysis_and_voice(
    isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.web import router as web

    monkeypatch.setattr(settings, "CLOUD_AUDIO", True)
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test-only")
    app.include_router(web.router)
    init_db()
    with get_db_connection() as db:
        db.execute(
            "UPDATE app_settings SET active_ai_provider='custom', custom_llm_model='existing',tts_provider='gemini'"
        )
        db.commit()
    with TestClient(app) as client:
        assert client.get("/admin/ai/cuda/status").status_code == 404
        assert client.post("/admin/ai/cuda/setup").status_code == 404
        page = client.get("/admin/ai/transcription")
        assert page.status_code == 200
        assert "stt_provider" in page.text
        assert "GPU acceleration" not in page.text
        form = {
            "section": "ai_transcription",
            "stt_provider": "openai",
            "stt_model": "whisper-1",
            "stt_credential": "test-placeholder",
        }
        assert client.post("/admin/ai/update", data=form, follow_redirects=False).status_code == 303
        assert client.post("/admin/ai/update", data={**form, "stt_model": "bad"}).status_code == 400
        assert "test-placeholder" not in client.get("/admin/ai/transcription").text
    init_db()
    with get_db_connection() as db:
        assert tuple(
            db.execute(
                "SELECT stt_provider,stt_model,stt_route,active_ai_provider,custom_llm_model,tts_provider FROM app_settings"
            ).fetchone()
        ) == ("openai", "whisper-1", "", "custom", "existing", "gemini")


def test_stt_separate_claim_limit(isolated_data_dir: Path) -> None:
    from app.infra.repository import JobRepository

    init_db()
    with get_db_connection() as db:
        db.execute(
            "INSERT INTO subscriptions(id,feed_url,title,slug) VALUES(90,'https://example.org/feed','Show','show')"
        )
        db.execute(
            "INSERT INTO episodes(id,subscription_id,guid,title,original_url,status) VALUES(90,90,'a','Episode','https://example.org/source','pending')"
        )
        db.commit()
    jobs = JobRepository()
    jobs.enqueue(90)
    item = jobs.claim_due(1)[0]
    token = current_claim.set((item["job_id"], item["claim_token"]))
    try:
        with provider_request("openrouter_stt", stt.TURBO):
            pass
        with get_db_connection() as db:
            assert tuple(
                db.execute("SELECT stt_call_count,provider_call_count FROM jobs").fetchone()
            ) == (1, 0)
            db.execute("UPDATE jobs SET stt_call_count=48")
            db.commit()
        with (
            pytest.raises(ProviderBudgetExceeded),
            provider_request("openrouter_stt", stt.TURBO),
        ):
            pass
    finally:
        current_claim.reset(token)


def test_upgrade_from_previous_schema_keeps_data_and_backup(
    isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    from app.infra import database

    with monkeypatch.context() as prior:
        prior.setattr(
            database,
            "FORMAL_MIGRATIONS",
            [m for m in database.FORMAL_MIGRATIONS if m[0] != "20261217_0028_cloud_transcription"],
        )
        init_db()
        with get_db_connection() as db:
            db.execute(
                "UPDATE app_settings SET active_ai_provider='custom',custom_llm_model='existing'"
            )
            db.execute(
                "INSERT INTO subscriptions(id,feed_url,title,slug) VALUES(90,'https://example.org/feed','Show','show')"
            )
            db.execute(
                "INSERT INTO episodes(id,subscription_id,guid,title,original_url,status) VALUES(90,90,'test','Episode','https://example.org/source','completed')"
            )
            db.commit()
    init_db()
    init_db()
    with get_db_connection() as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert tuple(
            db.execute(
                "SELECT stt_provider,stt_model,stt_route,custom_llm_model FROM app_settings"
            ).fetchone()
        ) == ("openrouter", stt.TURBO, "deepinfra", "existing")
        assert db.execute("SELECT status FROM episodes WHERE id=90").fetchone()[0] == "completed"
    backups = list((isolated_data_dir / "backups").glob("podcasts-before-migration-*.db"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as old:
        assert "stt_route" not in [r[1] for r in old.execute("pragma table_info(app_settings)")]
        assert old.execute("SELECT guid FROM episodes WHERE id=90").fetchone()[0] == "test"


def test_deepinfra_recovers_gap_and_reuses_paid_slices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audio = fixture(tmp_path / "audio.mp3")
    calls: list[str] = []

    def send(client: httpx.Client, clip: Path, key: str, meta: stt.Identity) -> dict[str, object]:
        calls.append(meta["stt_route"])
        if len(calls) == 1:
            return {
                "segments": [
                    {"start": 0, "end": 10, "text": "before"},
                    {"start": 26, "end": audio.duration, "text": "after"},
                ]
            }
        return {
            "words": [{"start": i, "end": i + 0.5, "word": str(i)} for i in (0, 4, 5, 6, 7, 20)]
        }

    monkeypatch.setattr(stt, "request", send)
    for _ in range(2):
        result = stt.transcribe(
            audio.path, {"openrouter_api_key": "placeholder"}, fingerprint="test"
        )
        assert result.get("text") == "before 4 5 6 7 after"
        assert "_execution" in result

        uploads = TypeAdapter(list[dict[str, object]]).validate_python(
            result["_execution"]["uploads"], strict=True
        )
        assert uploads[1]["gap_repair"] is True
    assert calls == ["deepinfra", "deepinfra"]


def test_zero_duration_word_kept_with_phrase() -> None:
    rows = stt.normalize(
        {
            "words": [
                {"start": 0, "end": 1, "word": "Hello"},
                {"start": 1, "end": 1, "word": "there"},
            ]
        },
        2,
    )
    assert rows == [{"start": 0, "end": 1, "text": "Hello there"}]


def test_leading_instant_words_use_first_timed_words_bounds() -> None:
    words = [
        {"start": 8.48, "end": 8.48, "word": "Well"},
        {"start": 8.48, "end": 8.48, "word": "I"},
        {"start": 8.5, "end": 9, "word": "agree."},
        {"start": 10, "end": 11, "word": "Next."},
    ]
    assert stt.normalize({"words": words}, 12) == [
        {"start": 8.5, "end": 9, "text": "Well I agree."},
        {"start": 10, "end": 11, "text": "Next."},
    ]


@pytest.mark.parametrize("next_start", [7, 12])
def test_leading_instant_word_requires_adjacent_ordered_speech(next_start: float) -> None:
    words = [
        {"start": 8.48, "end": 8.48, "word": "I"},
        {"start": next_start, "end": next_start + 1, "word": "agree."},
    ]
    with pytest.raises(stt.ShortenWindow, match="nonpositive"):
        stt.normalize({"words": words}, 15)


def test_zero_duration_context_obeys_overlap_ownership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    audio = fixture(tmp_path / "source.mp3", 6000)
    overlap = round(20 / audio.frame_time)
    calls: list[float] = []

    def windows(self: MP3) -> Iterator[tuple[int, int]]:
        yield 0, 3000 + overlap
        yield 3000, self.count

    def send(client: httpx.Client, clip: Path, key: str, meta: stt.Identity) -> dict[str, object]:
        duration = MP3(clip).duration
        calls.append(duration)
        if duration > audio.frame_time * 3000:
            return {
                "segments": [
                    {"start": 0, "end": 3, "text": "opening"},
                    {"start": duration - 13, "end": duration - 11, "text": "context"},
                ]
            }
        return {
            "words": [
                {"start": 8.48, "end": 8.48, "word": "private-context"},
                {"start": 15, "end": 16, "word": "speech"},
                {"start": duration - 2, "end": duration, "word": "closing"},
            ]
        }

    monkeypatch.setattr(stt, "request", send)
    monkeypatch.setattr(MP3, "windows", windows)
    for _ in range(2):
        out = stt.transcribe(audio.path, {"openrouter_api_key": "test"}, fingerprint="test")
        assert out.get("text") == "opening context speech closing"
        assert out["segments"][-1]["end"] == pytest.approx(audio.duration)
    assert len(calls) == 2
    assert "private-context" not in caplog.text
    assert "private-context" not in (tmp_path / "stt-cache.json").read_text()

    # The cached result cannot be reused if the same window owns more of the overlap.
    overlap = round(12 / audio.frame_time)
    with pytest.raises(stt.PermanentProviderError, match="Invalid transcription timestamps"):
        stt.transcribe(audio.path, {"openrouter_api_key": "test"}, fingerprint="test")
    assert len(calls) > 3


@pytest.mark.parametrize(
    ("start", "end", "rule"),
    [(4, 3, "nonpositive"), (3, 12, "outside"), (10, 10.5, "outside"), (1, 3, "backwards")],
)
def test_invalid_timings_request_shorter_slice(start: float, end: float, rule: str) -> None:
    rows = [{"start": 2, "end": 3, "text": "ok"}, {"start": start, "end": end, "text": "bad"}]
    with pytest.raises(stt.ShortenWindow, match=rule):
        stt.normalize({"segments": rows}, 10)


def test_bad_word_retries_only_affected_slice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    audio = fixture(tmp_path / "source.mp3", 6000)
    calls: list[float] = []

    def send(client: httpx.Client, clip: Path, key: str, meta: stt.Identity) -> dict[str, object]:
        duration = MP3(clip).duration
        calls.append(duration)
        if len(calls) == 2:
            return {"words": [{"word": "private-content", "start": 3.25, "end": 2}]}
        return {
            "segments": [
                {"start": 0, "end": 2, "text": "first"},
                {"start": duration - 2, "end": duration, "text": "last"},
            ]
        }

    def windows(self: MP3) -> Iterator[tuple[int, int]]:
        yield 0, 3000
        yield 2400, self.count

    monkeypatch.setattr(stt, "request", send)
    monkeypatch.setattr(MP3, "windows", windows)
    out = stt.transcribe(audio.path, {"openrouter_api_key": "fake-secret"}, fingerprint="test")
    assert len(calls) == 4
    assert max(calls[2:]) < calls[1] < 120
    assert out["segments"][0]["start"] == 0
    assert out["segments"][-1]["end"] == pytest.approx(audio.duration)
    cache = json.loads((tmp_path / "stt-cache.json").read_text())
    assert len(cache["slices"]) == 3
    assert "private-content" not in str(cache) + caplog.text
    assert "fake-secret" not in caplog.text
    assert "nonpositive" in caplog.text
    assert "start=3.25" in caplog.text
    assert "end=2" in caplog.text
    assert "word[0]" in caplog.text
    assert "frames=2400..6000" in caplog.text


def test_persistently_invalid_timing_stops_at_minimum_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audio = fixture(tmp_path / "source.mp3")
    calls: list[float] = []

    def send(client: httpx.Client, clip: Path, key: str, meta: stt.Identity) -> dict[str, object]:
        calls.append(MP3(clip).duration)
        return {"words": [{"word": "bad", "start": 0, "end": 0}]}

    monkeypatch.setattr(stt, "request", send)
    with pytest.raises(stt.PermanentProviderError, match="Invalid transcription timestamps"):
        stt.transcribe(audio.path, {"openrouter_api_key": "placeholder"}, fingerprint="test")
    assert len(calls) == 2
    assert calls[-1] < 40
    assert not (tmp_path / "stt-cache.json").exists()
