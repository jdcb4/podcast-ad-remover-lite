"""API-only speech, one provider/model/voice with no implicit paid fallback."""

import asyncio
import base64
import os
import re
import tempfile
import wave
from collections.abc import Mapping
from datetime import UTC
from pathlib import Path

import httpx
from pydantic import BaseModel, ConfigDict

from app.core.config import settings
from app.core.provider_budget import provider_request
from app.core.provider_settings import credential

PROVIDERS = ("gemini", "openai", "openrouter", "custom")
VOICES = {
    "gemini": (
        "Zephyr",
        "Puck",
        "Charon",
        "Kore",
        "Fenrir",
        "Leda",
        "Orus",
        "Aoede",
        "Callirrhoe",
        "Autonoe",
        "Enceladus",
        "Iapetus",
        "Umbriel",
        "Algieba",
        "Despina",
        "Erinome",
        "Algenib",
        "Rasalgethi",
        "Laomedeia",
        "Achernar",
        "Alnilam",
        "Schedar",
        "Gacrux",
        "Pulcherrima",
        "Achird",
        "Zubenelgenubi",
        "Vindemiatrix",
        "Sadachbia",
        "Sadaltager",
        "Sulafat",
    ),
    "openai": (
        "alloy",
        "ash",
        "ballad",
        "coral",
        "echo",
        "fable",
        "nova",
        "onyx",
        "sage",
        "shimmer",
        "verse",
        "marin",
        "cedar",
    ),
}


class _Projection(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore", hide_input_in_errors=True)


class _Audio(_Projection):
    mimeType: str
    data: str


class _Part(_Projection):
    inlineData: _Audio | None = None


class _Content(_Projection):
    parts: list[_Part]


class _Candidate(_Projection):
    content: _Content | None = None


class _SpeechResponse(_Projection):
    candidates: list[_Candidate]


def _gemini_pcm(body: bytes) -> bytes:
    try:
        response = _SpeechResponse.model_validate_json(body)
        inline = next(
            (
                part.inlineData
                for candidate in response.candidates
                if candidate.content
                for part in candidate.content.parts
                if part.inlineData is not None
            ),
            None,
        )
        if inline is None or not re.fullmatch(
            r"audio/(L16|pcm)(?:;\s*(?:rate=24000|codec=pcm|channels=1))*", inline.mimeType, re.I
        ):
            raise ValueError
        data = base64.b64decode(inline.data, validate=True)
        if not data or len(data) % 2:
            raise ValueError
    except ValueError:
        raise ValueError("Invalid Gemini speech response, expected 24 kHz mono PCM") from None
    return data


def _setting(values: Mapping[str, object], name: str) -> str:
    value = values.get(name)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("Invalid speech setting")
    return value.strip()


def speech_endpoint(provider: str, values: Mapping[str, object]) -> tuple[str | None, str]:
    from app.core.provider_settings import normalize_openai_base_url

    if provider not in PROVIDERS:
        raise ValueError(
            "Speech needs configuration in Settings > Voice. Local speech is no longer supported."
        )
    if provider == "custom":
        return _setting(values, "tts_api_key") or None, normalize_openai_base_url(
            _setting(values, "tts_base_url")
        )
    return credential(provider, values), {
        "gemini": "https://generativelanguage.googleapis.com/v1beta",
        "openai": "https://api.openai.com/v1",
        "openrouter": "https://openrouter.ai/api/v1",
    }[provider]


def speech_configuration(values: Mapping[str, object]) -> tuple[str, str, str, str | None, str]:
    provider = _setting(values, "tts_provider")
    key, url = speech_endpoint(provider, values)
    model = _setting(values, "tts_model")
    voice = _setting(values, "tts_voice")
    if not model or not voice:
        raise ValueError("Choose a speech model and voice.")
    if provider == "gemini" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", model):
        raise ValueError("Use a Gemini model ID without a URL or path.")
    if not key and provider != "custom":
        raise ValueError(f"Configure a {provider} API key to enable speech.")
    return provider, model, voice, key, url


def speech_ready(values: Mapping[str, object]) -> bool:
    try:
        speech_configuration(dict(values))
        return True
    except ValueError:
        return False


async def _read_audio(
    url: str, headers: dict[str, str], payload: dict[str, object], *, gemini: bool
) -> bytes:
    async with (
        httpx.AsyncClient(
            timeout=settings.PROVIDER_TIMEOUT_SECONDS, follow_redirects=False
        ) as client,
        client.stream("POST", url, headers=headers, json=payload) as response,
    ):
        data = bytearray()
        async for chunk in response.aiter_bytes():
            if len(data) + len(chunk) > 32 * 1024 * 1024:
                raise ValueError("Speech response exceeds 32 MiB")
            data.extend(chunk)
        if not response.is_success:
            bounded = httpx.Response(
                response.status_code,
                headers=response.headers,
                content=bytes(data),
                request=response.request,
            )
            raise httpx.HTTPStatusError(
                f"Speech HTTP {response.status_code}", request=response.request, response=bounded
            )
        if gemini:
            return _gemini_pcm(bytes(data))
        if not response.headers.get("content-type", "").lower().startswith("audio/"):
            raise ValueError("Speech endpoint returned a non-audio response")
        if not data:
            raise ValueError("Speech endpoint returned empty audio")
        return bytes(data)


def _save_audio(output_path: str | Path, data: bytes, *, gemini: bool) -> None:
    from app.core.audio import AudioProcessor

    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=destination.parent, suffix=".speech")
    os.close(fd)
    try:
        if gemini:
            with wave.open(temporary, "wb") as output:
                output.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                output.writeframes(data)
        else:
            Path(temporary).write_bytes(data)
        if AudioProcessor.get_duration(temporary) <= 0:
            raise ValueError("Speech endpoint returned invalid audio")
        os.replace(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)


async def generate_speech(
    text: object, output_path: str | Path, values: Mapping[str, object]
) -> None:
    from app.core.provider_errors import raise_permanent_provider_error, rate_limit_error

    provider, model, voice, key, base = speech_configuration(values)
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Speech text is empty")
    if provider == "gemini":
        url = f"{base}/models/{model}:generateContent"
        payload: dict[str, object] = {
            "contents": [{"parts": [{"text": text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
            },
        }
        headers = {"x-goog-api-key": key or ""}
    else:
        url = base.rstrip("/") + "/audio/speech"
        payload = {"model": model, "voice": voice, "input": text, "response_format": "mp3"}
        headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        from app.core.gemini_quota import estimate_input_tokens

        quota = provider == "gemini" and bool(values.get("gemini_free_tier_enabled"))
        with provider_request(
            provider + "_tts",
            model,
            gemini_free_tier=quota,
            input_tokens=estimate_input_tokens(payload) if quota else 0,
        ):
            data = await _read_audio(url, headers, payload, gemini=provider == "gemini")
        await asyncio.to_thread(_save_audio, output_path, data, gemini=provider == "gemini")
    except (httpx.HTTPError, RuntimeError, ValueError) as error:
        raise_permanent_provider_error(error)
        if provider == "gemini" and bool(values.get("gemini_free_tier_enabled")):
            from app.core.gemini_quota import GeminiCooldown, record_error

            cooldown = error if isinstance(error, GeminiCooldown) else record_error(model, error)
            if cooldown:
                from datetime import datetime

                from app.core.provider_errors import RateLimitError

                raise RateLimitError(
                    str(cooldown),
                    provider="gemini",
                    retry_at=datetime.fromtimestamp(cooldown.until, UTC).replace(tzinfo=None),
                ) from error
        if getattr(getattr(error, "response", None), "status_code", None) == 429:
            raise rate_limit_error(error, provider) from error
        raise
