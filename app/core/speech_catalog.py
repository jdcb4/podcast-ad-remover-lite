"""Read-only speech discovery. No synthesis, redirects, or credential-bearing errors."""

import asyncio
from collections.abc import Mapping
from typing import TypedDict, TypeVar

import httpx
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.core.speech import VOICES, speech_endpoint

LEGACY_OPENAI_VOICES = ["alloy", "ash", "coral", "echo", "fable", "onyx", "nova", "sage", "shimmer"]


class Catalog(TypedDict):
    models: list[str]
    voices: list[str]
    note: str


class _Projection(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True, extra="ignore")


class _SpeechModel(_Projection):
    id: str = Field(min_length=1)


class _GeminiModel(_Projection):
    name: str = Field(min_length=1)


class _Models(_Projection):
    data: list[_SpeechModel]


class _GeminiModels(_Projection):
    models: list[_GeminiModel] = []
    nextPageToken: str | None = None


class _Voice(_Projection):
    id: str = Field(validation_alias=AliasChoices("id", "voice_id"), min_length=1)
    type: str | None = None


class _Voices(_Projection):
    voices: list[_Voice]
    next_page_token: str | None = None


class _CustomVoices(_Projection):
    voices: list[_Voice | str] = Field(validation_alias=AliasChoices("voices", "data"))


Page = TypeVar("Page", bound=_Projection)


def known_voices(provider: str, model: str) -> list[str]:
    if provider == "gemini" or (provider == "openrouter" and model.startswith("google/gemini-")):
        return list(VOICES["gemini"])
    if provider == "openai" or (provider == "openrouter" and model.startswith("openai/")):
        return (
            LEGACY_OPENAI_VOICES
            if model.removeprefix("openai/").startswith("tts-1")
            else list(VOICES["openai"])
        )
    return []


async def _page(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    params: dict[str, str | int],
    schema: type[Page],
) -> Page:
    async with client.stream("GET", url, headers=headers, params=params) as response:
        response.raise_for_status()
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > 4 * 1024 * 1024:
                raise ValueError("Catalog response is too large")
    try:
        return schema.model_validate_json(data)
    except ValueError:
        raise ValueError("Unexpected speech catalog response") from None


async def _models(
    client: httpx.AsyncClient, provider: str, base: str, headers: dict[str, str]
) -> list[str]:
    url = base + "/models"
    if provider != "gemini":
        data = await _page(
            client,
            url,
            headers,
            {"output_modalities": "speech"} if provider == "openrouter" else {},
            _Models,
        )
        return [
            entry.id
            for entry in data.data
            if provider in {"custom", "openrouter"} or "tts" in entry.id.lower()
        ]
    names: list[str] = []
    params: dict[str, str | int] = {"pageSize": 1000}
    for _ in range(20):
        page = await _page(client, url, headers, params, _GeminiModels)
        names.extend(
            model.name.removeprefix("models/")
            for model in page.models
            if "tts" in model.name.lower()
        )
        if not page.nextPageToken:
            return names
        params["pageToken"] = page.nextPageToken
    raise ValueError("Model catalog pagination limit reached; narrow the endpoint catalog.")


async def _gemini_voices(
    client: httpx.AsyncClient, base: str, headers: dict[str, str]
) -> list[str]:
    params: dict[str, str | int] = {"type": "prebuilt", "page_size": 1000}
    voices: list[str] = []
    for _ in range(20):
        page = await _page(client, base + "/voices", headers, params, _Voices)
        voices.extend(v.id for v in page.voices if v.type == "prebuilt")
        if not page.next_page_token:
            return voices
        params["page_token"] = page.next_page_token
    raise ValueError("Voice catalog pagination limit reached.")


async def refresh_catalog(provider: str, model: str, values: Mapping[str, object]) -> Catalog:
    key, base = speech_endpoint(provider, values)
    if not key and provider in ("gemini", "openai"):
        raise ValueError("Enter or save an API key to refresh this provider.")
    headers = (
        {"x-goog-api-key": key or ""}
        if provider == "gemini"
        else ({"Authorization": f"Bearer {key}"} if key else {})
    )
    voices = known_voices(provider, model)
    notes: list[str] = []
    async with asyncio.timeout(30), httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        models = await _models(client, provider, base, headers)
        if provider == "gemini":
            try:
                discovered = await _gemini_voices(client, base, headers)
                if discovered:
                    voices = discovered
                else:
                    notes.append(
                        "No live prebuilt voices returned; showing the 30 documented studio voices."
                    )
            except (httpx.HTTPError, ValueError):
                notes.append("Voice catalog unavailable; showing the 30 documented studio voices.")
        elif provider == "custom":
            try:
                page = await _page(
                    client, base + "/audio/voices", headers, {"model": model}, _CustomVoices
                )
                voices = [entry if isinstance(entry, str) else entry.id for entry in page.voices]
            except (httpx.HTTPError, ValueError):
                notes.append(
                    "This endpoint does not expose a voice catalog. Enter a voice ID from its documentation."
                )
        elif provider == "openrouter":
            notes.append(
                "Voices depend on the selected model. Documented OpenAI/Gemini voices are listed; enter a provider voice ID for other models."
            )
        else:
            notes.append(
                "Voices are the documented built-in options for this model; OpenAI does not expose a built-in voice-list endpoint."
            )
    if not models:
        notes.append("No speech models returned. You can still enter a supported model ID.")
    return {
        "models": sorted(set(models)),
        "voices": sorted({v for v in voices if v}),
        "note": " ".join(notes),
    }
