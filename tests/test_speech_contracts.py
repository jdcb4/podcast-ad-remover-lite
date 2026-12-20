"""Malformed provider output must fail without replacing published speech."""

import asyncio
from pathlib import Path

import httpx
import pytest

from app.core.config import settings
from app.core.speech import generate_speech, speech_ready
from app.core.speech_catalog import refresh_catalog


def mock_response(monkeypatch: pytest.MonkeyPatch, payload: object) -> None:
    original = httpx.AsyncClient

    def reply(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    def client(*, timeout: float, follow_redirects: bool) -> httpx.AsyncClient:
        return original(
            timeout=timeout, follow_redirects=follow_redirects, transport=httpx.MockTransport(reply)
        )

    monkeypatch.setattr(httpx, "AsyncClient", client)


@pytest.mark.parametrize(
    "inline",
    [
        {"mimeType": "audio/L16;rate=24000", "data": "not-base64-fixture"},
        {"mimeType": "audio/L16;rate=24000", "data": "AA=="},
        {"mimeType": "audio/L16;rate=8000", "data": "AAA="},
        {"mimeType": "audio/mpeg", "data": "AAA="},
        {"data": "AAA="},
        "private-fixture",
    ],
)
def test_gemini_speech_checks_structure_pcm_and_encoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, inline: object
) -> None:
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "fixture")
    mock_response(monkeypatch, {"candidates": [{"content": {"parts": [{"inlineData": inline}]}}]})
    output = tmp_path / "speech.wav"
    output.write_bytes(b"existing")
    with pytest.raises(ValueError, match="Invalid Gemini speech response") as failure:
        asyncio.run(
            generate_speech(
                "intro",
                output,
                {"tts_provider": "gemini", "tts_model": "model", "tts_voice": "Kore"},
            )
        )
    assert "fixture" not in str(failure.value)
    assert output.read_bytes() == b"existing"
    assert list(tmp_path.iterdir()) == [output]


@pytest.mark.asyncio
async def test_invalid_model_catalog_fails_without_echoing_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_response(monkeypatch, {"data": [{"id": ["private-fixture"]}]})
    with pytest.raises(ValueError, match="Unexpected speech catalog response") as failure:
        await refresh_catalog("openrouter", "model", {})
    assert "private-fixture" not in str(failure.value)


@pytest.mark.parametrize("model", [3, "../voice", "x?model", "vendor/model", "   "])
def test_invalid_voice_settings_are_unavailable(
    monkeypatch: pytest.MonkeyPatch, model: object
) -> None:
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "fixture")
    assert not speech_ready({"tts_provider": "gemini", "tts_model": model, "tts_voice": "Kore"})
