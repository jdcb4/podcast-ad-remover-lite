import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Never
from unittest.mock import Mock

import pytest

from app.core.ai_services import AdDetector, Message
from app.core.config import settings
from app.core.processing_contracts import validated_transcript
from app.infra.database import get_db_connection, init_db
from app.infra.repository import EpisodeRepository, JobRepository
from tests.processor_probe import ProcessorProbe, TimelineProbe

SUMMARY = "This episode includes a musical demonstration. It closes with substantive analysis."


@pytest.mark.asyncio
async def test_retry_classifies_cached_nested_transcript_without_changing_source(
    local_audio_backend: None,
    isolated_data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core import timeline

    init_db()
    worker = TimelineProbe(tmp_path)
    monkeypatch.setattr(
        "app.core.episode_pipeline.AudioProcessor.get_duration", Mock(return_value=20.0)
    )
    path = worker.transcript_path
    path.write_text(
        json.dumps(
            {
                "segments": [
                    {"start": 5, "end": 15, "text": "Whole sentence."},
                    {"start": 7, "end": 8, "text": "Short alternative."},
                ]
            }
        ),
        encoding="utf-8",
    )
    before = path.read_bytes()
    calls: list[dict[str, object]] = []

    def generate(messages: list[Message], schema: dict[str, object], mode: str) -> str:
        data = json.loads(messages[1]["content"])
        calls.append(data)
        assert data["timeline"][1]["text"] == "Whole sentence.\nShort alternative."
        assert (data["timeline"][1]["start"], data["timeline"][1]["end"]) == (5, 15)
        return json.dumps(
            {
                "segments": [
                    {"first_id": 1, "last_id": 3, "label": "Content", "reason": "Discussion"}
                ],
                "summary": SUMMARY,
            }
        )

    fake = SimpleNamespace(
        generate_structured=generate, last_model="fixture", last_output_mode="json_schema"
    )
    monkeypatch.setattr(AdDetector, "_get_provider", Mock(return_value=fake))
    args = (
        validated_transcript(json.loads(path.read_text(encoding="utf-8"))),
        "source",
        "fingerprint",
        timeline.make_snapshot({}, {}),
    )
    analysis = await worker.classify(*args)
    assert analysis["segments"][0]["end"] == 20
    assert "normalization_notes" in analysis
    assert "all text retained" in str(analysis["normalization_notes"][0]["reason"])
    assert path.read_bytes() == before
    assert len(calls) == 1
    await worker.classify(*args)
    assert len(calls) == 1  # the corrected classification cache is reusable


@pytest.mark.asyncio
async def test_cached_classification_can_repair_a_previously_failed_summary(
    isolated_data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import timeline

    init_db()
    worker = TimelineProbe(tmp_path)
    monkeypatch.setattr(
        "app.core.episode_pipeline.AudioProcessor.get_duration", Mock(return_value=5.0)
    )
    calls: list[dict[str, object]] = []

    def generate(messages: list[Message], schema: dict[str, object], mode: str) -> str:
        calls.append(schema)
        if len(calls) == 1:
            return json.dumps(
                {
                    "segments": [
                        {"first_id": 1, "last_id": 1, "label": "Content", "reason": "Discussion"}
                    ],
                    "summary": "Bad format",
                }
            )
        if len(calls) == 2:
            raise RuntimeError("Temporary summary failure")
        return json.dumps({"summary": SUMMARY})

    monkeypatch.setattr(
        AdDetector,
        "_get_provider",
        Mock(return_value=SimpleNamespace(generate_structured=generate)),
    )
    snapshot = timeline.make_snapshot({"processing_workflow": "complete_timeline"}, {})
    args = (
        validated_transcript(
            {"segments": [{"start": 0, "end": 5, "text": "Substantive discussion"}]}
        ),
        "synthetic-source",
        "same-fingerprint",
        snapshot,
    )
    first = await worker.classify(*args)
    assert first["summary"] is None
    assert first["summary_error"] == "Temporary summary failure"
    second = await worker.classify(*args)
    assert second["summary"] == SUMMARY
    assert second["summary_error"] is None
    assert calls == [timeline.SCHEMA, timeline.SUMMARY_SCHEMA, timeline.SUMMARY_SCHEMA]
    assert first["segments"] == second["segments"]


@pytest.mark.asyncio
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg required")
@pytest.mark.parametrize("rewrite,spoken", [(False, False), (True, False), (False, True)])
async def test_complete_pipeline_preserves_editorial_audio_and_summary_preferences(
    local_audio_backend: None,
    isolated_data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rewrite: bool,
    spoken: bool,
) -> None:
    init_db()
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE app_settings SET cut_tone_enabled=0 WHERE id=1"
        )  # isolate cut durations from optional tones
        conn.execute(
            "INSERT INTO subscriptions(id,feed_url,title,slug,processing_workflow,minimum_retained_seconds,remove_ads,remove_intros,remove_outros,ai_rewrite_description,ai_audio_summary) VALUES(1,'https://example.com/feed','Show','show','complete_timeline',0,1,1,1,?,?)",
            (rewrite, spoken),
        )
        conn.execute(
            "INSERT INTO episodes(id,subscription_id,guid,title,original_url,status,duration,description) VALUES(1,1,'guid','Episode','https://example.com/source','pending',60,'Original description')"
        )
        conn.commit()
    # Retained spans meet the fixed ten-second policy; editorial audio stays intact.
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
            "sine=frequency=440:duration=60",
            str(source),
        ],
        check=True,
        timeout=30,
    )

    async def download(url: str, directory: str, **kwargs: object) -> str:
        destination = Path(directory) / "original.mp3"
        shutil.copyfile(source, destination)
        return str(destination)

    async def notify(*args: object, **kwargs: object) -> None:
        pass

    monkeypatch.setattr(
        "app.core.episode_pipeline.get_source_adapter",
        Mock(return_value=SimpleNamespace(download=download)),
    )
    monkeypatch.setattr("app.core.episode_pipeline.send_notification_async", notify)
    calls: list[list[Message]] = []

    def generate(messages: list[Message], schema: dict[str, object], mode: str) -> str:
        calls.append(messages)
        data = json.loads(messages[1]["content"])
        # A synthetic reference classification; the prompt itself receives no cut flags.
        assert "remove_ads" not in data
        categories = {
            0: "Intro",
            10: "Content",
            20: "EditorialNonSpeech",
            30: "Ad",
            40: "Content",
            50: "Outro",
        }
        return json.dumps(
            {
                "segments": [
                    {
                        "first_id": u["id"],
                        "last_id": u["id"],
                        "label": categories.get(u["start"], "Content"),
                        "reason": "Synthetic reference",
                    }
                    for u in data["timeline"]
                ],
                "summary": SUMMARY,
            }
        )

    fake = SimpleNamespace(
        generate_structured=generate, last_model="fixture-model", last_output_mode="json_schema"
    )
    monkeypatch.setattr(AdDetector, "_get_provider", Mock(return_value=fake))
    spoken_texts: list[str] = []

    async def speech(self: AdDetector, text: str, output_path: str) -> None:
        spoken_texts.append(text)
        shutil.copyfile(source, output_path)

    monkeypatch.setattr(AdDetector, "validate_tts", notify)
    monkeypatch.setattr(AdDetector, "generate_audio", speech)

    def unexpected_legacy_call(*args: object, **kwargs: object) -> Never:
        raise AssertionError(
            "Complete Timeline must not invoke legacy classification or summary generation"
        )

    monkeypatch.setattr(AdDetector, "detect_ads", unexpected_legacy_call, raising=False)
    monkeypatch.setattr(AdDetector, "generate_summary", unexpected_legacy_call, raising=False)
    jobs, repo = JobRepository(), EpisodeRepository()
    jobs.enqueue(1)
    claim = jobs.claim_due(1)[0]
    worker = ProcessorProbe()
    worker.ep_repo = EpisodeRepository(attempt=(claim["job_id"], claim["claim_token"]))
    monkeypatch.setattr(
        worker.transcriber,
        "transcribe",
        Mock(
            return_value={
                "segments": [
                    {"start": 0, "end": 10, "text": "Welcome to the show."},
                    {
                        "start": 10,
                        "end": 20,
                        "text": "Listen to this sample to understand the rhythm.",
                    },
                    {"start": 30, "end": 40, "text": "Buy a pillow at example.com."},
                    {
                        "start": 40,
                        "end": 50,
                        "text": "In conclusion, the rhythm explains the genre.",
                    },
                    {
                        "start": 50,
                        "end": 60,
                        "text": "Like and subscribe. Next week we have another episode.",
                    },
                ]
            }
        ),
    )
    completed = await worker.run_claim(claim)
    assert completed.status == "completed", completed.error_message
    assert len(calls) == 1
    assert completed.ai_summary == (SUMMARY if rewrite else None)
    assert spoken_texts == ([SUMMARY] if spoken else [])
    assert completed.output_duration is not None
    assert completed.ad_report_path is not None
    assert completed.report_path is not None
    assert completed.local_filename is not None
    expected_duration = 90 if spoken else 30
    assert abs(completed.output_duration - expected_duration) < 0.25
    report = json.loads(
        await asyncio.to_thread(Path(completed.ad_report_path).read_text, encoding="utf-8")
    )
    assert [(r["start"], r["end"]) for r in report["segments"]] == [(0, 10), (30, 40), (50, 60)]
    assert report["analysis"]["summary"] == SUMMARY
    assert report["analysis"]["timeline"][-1]["end"] == report["analysis"]["duration"]
    assert any(
        u["kind"] == "GAP" and u["start"] == 20 and u["end"] == 30
        for u in report["analysis"]["timeline"]
    )
    assert report["edit_policy"]["island_seconds"] == 0
    html = await asyncio.to_thread(Path(completed.report_path).read_text, encoding="utf-8")
    assert "Editorial non-speech" in html
    assert "Complete timeline classification" in html
    rss = (Path(settings.FEEDS_DIR) / "show.xml").read_text(encoding="utf-8")
    assert (SUMMARY in rss) is rewrite
    assert ("Original description" in rss) is (not rewrite)

    # Reprocessing with the same source can change cuts without a second LLM call.
    with get_db_connection() as conn:
        conn.execute("UPDATE subscriptions SET remove_intros=0 WHERE id=1")
        conn.commit()
    repo.reset_status(1)
    repo.update_status(1, "pending")
    next_claim = jobs.claim_due(1)[0]
    worker.ep_repo = EpisodeRepository(attempt=(next_claim["job_id"], next_claim["claim_token"]))
    replacement = await worker.run_claim(next_claim)
    assert replacement.status == "completed", replacement.error_message
    assert len(calls) == 1
    assert await asyncio.to_thread(Path(completed.local_filename).is_file)
    assert replacement.ad_report_path is not None
    new_report = json.loads(
        await asyncio.to_thread(Path(replacement.ad_report_path).read_text, encoding="utf-8")
    )
    assert [(r["start"], r["end"]) for r in new_report["segments"]] == [(30, 40), (50, 60)]
