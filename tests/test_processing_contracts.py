"""Offline provider, retry and settings boundary regressions."""

import json
import logging
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from pydantic import TypeAdapter, ValidationError

from app.core import cloud_stt, timeline
from app.core.ai_services import OpenAIProvider
from app.core.attempt_cache import read_transcript
from app.core.http_downloads import max_download_redirects
from app.core.log_privacy import SafeFormatter
from app.core.processing_contracts import ProcessingFlags, validate_snapshot
from app.core.provider_errors import PermanentProviderError
from app.infra.database import get_db_connection, init_db
from app.infra.settings_store import SettingsUnavailable


@pytest.mark.parametrize("value", [True, "1", 2])
def test_snapshot_version_requires_an_exact_integer(value: object) -> None:
    snapshot = timeline.make_snapshot({}, {})
    with pytest.raises(ValidationError):
        validate_snapshot({**snapshot, "version": value})


def test_snapshot_contains_only_frozen_configuration() -> None:
    snapshot = timeline.make_snapshot({}, {"gemini_api_keys": "example-secret"})
    assert "example-secret" not in json.dumps(snapshot)
    with pytest.raises(ValidationError):
        validate_snapshot(
            {**snapshot, "settings": {**snapshot["settings"], "gemini_api_keys": "example-secret"}}
        )
    with pytest.raises(ValidationError):
        validate_snapshot({**snapshot, "options": {**snapshot["options"], "remove_ads": "false"}})
    with pytest.raises(ValueError, match="credentials"):
        validate_snapshot(
            {
                **snapshot,
                "settings": {
                    **snapshot["settings"],
                    "active_ai_provider": "custom",
                    "custom_llm_base_url": "https://username:example@example.test/v1",
                },
            }
        )


@pytest.mark.parametrize(
    "raw",
    ['{"skip_transcription":"false"}', '{"skip_transcription":0}', '{"unknown":true}', "null"],
)
def test_malformed_reuse_cannot_initiate_transcription(raw: str) -> None:
    with pytest.raises(ValidationError):
        ProcessingFlags.model_validate_json(raw)


@pytest.mark.parametrize(
    "value",
    [
        {"start": 0, "end": "1", "text": "a"},
        {"start": 2, "end": 1, "text": "b"},
        {"start": 0, "end": 1, "text": 42},
        {"start": 0, "end": float("nan"), "text": "a"},
    ],
)
def test_corrupt_transcript_is_not_a_cache_miss(tmp_path: Path, value: object) -> None:
    path = tmp_path / "transcript.json"
    original = json.dumps({"segments": [value]})
    path.write_text(original)
    with pytest.raises(PermanentProviderError, match="unreadable"):
        read_transcript(path)
    assert path.read_text() == original


def test_legacy_transcript_preserves_metadata(tmp_path: Path) -> None:
    path = tmp_path / "transcript.txt"
    data = {"segments": [{"start": 0, "end": 1, "text": "a", "legacy_key": "preserved"}]}
    path.write_text(repr(data))
    assert read_transcript(path) == data


def test_paid_slice_cache_legacy_read_and_corruption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "sample.mp3"
    path.write_bytes((bytes.fromhex("fffb9064") + bytes(413)) * 200)
    transport = Mock(return_value={"segments": [{"start": 0, "end": 3, "text": "discussion"}]})
    monkeypatch.setattr(cloud_stt, "request", transport)
    values = {"openrouter_api_key": "test-only"}
    original = cloud_stt.transcribe(path, values, fingerprint="fixture")
    cache = path.with_name("stt-cache.json")
    data = TypeAdapter(dict[str, object]).validate_json(cache.read_bytes())
    assert data["version"] == 1
    cache.write_text(json.dumps(data["slices"]))
    assert cloud_stt.transcribe(path, values, fingerprint="fixture") == original
    broken = json.dumps({"version": 1, "slices": {"a" * 64: {"delay": -2, "rows": []}}})
    cache.write_text(broken)
    with pytest.raises(PermanentProviderError, match="cache unreadable"):
        cloud_stt.transcribe(path, values, fingerprint="fixture")
    assert cache.read_text() == broken
    transport.assert_called_once()


@pytest.mark.parametrize("invalid", [False, "1", None])
def test_mixed_bad_provider_rows_do_not_disappear(invalid: object) -> None:
    with pytest.raises(ValueError, match="validation"):
        cloud_stt.normalize(
            {
                "segments": [
                    {"start": 0, "end": 1, "text": "ok"},
                    {"start": invalid, "end": 2, "text": "invalid"},
                ]
            },
            3,
        )


def test_provider_rejects_unexpected_envelopes(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="Unexpected transcription"):
        cloud_stt.checked(httpx.Response(200, text="maintenance"), "openai")
    provider = OpenAIProvider("fixture", ["fake"])
    create = Mock(return_value={"choices": []})
    monkeypatch.setattr(provider.client.chat.completions, "create", create)
    try:
        with pytest.raises(ValidationError):
            provider.generate("fixture")
        create.assert_called_once()
    finally:
        provider.client.close()


def test_unavailable_redirect_policy_blocks_network(isolated_data_dir: Path) -> None:
    init_db()
    with get_db_connection() as db:
        db.execute("DELETE FROM app_settings")
        db.commit()
    with pytest.raises(SettingsUnavailable):
        max_download_redirects()


def test_access_and_request_logs_remove_credentials() -> None:
    formatter = SafeFormatter("%(message)s")
    for value in (
        "GET /feeds/show.xml?token=demo-secret HTTP/1.1",
        "GET https://example.test/demo-secret/show.mp3",
        "Bearer demo-secret",
        "api_key=demo-secret",
    ):
        record = logging.LogRecord("test", logging.INFO, "", 1, "%s", (value,), None)
        assert "demo-secret" not in formatter.format(record)
