"""Validated, versioned inputs to a processing attempt. No credentials cross this boundary."""

from collections.abc import Callable
from typing import Annotated, Literal, NotRequired

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, with_config
from typing_extensions import TypedDict

from app.core.provider_settings import normalize_openai_base_url

Progress = Callable[[float, float], None]
ProviderName = Literal["gemini", "openai", "openrouter", "anthropic", "custom"]
CONTRACT = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True, allow_inf_nan=False)


@with_config(CONTRACT)
class ModelSettings(TypedDict):
    active_ai_provider: ProviderName
    timeline_output_mode: Literal["strict"]
    ai_model_cascade: NotRequired[str | None]
    openai_model: NotRequired[str | None]
    openrouter_model: NotRequired[str | None]
    anthropic_model: NotRequired[str | None]
    custom_llm_model: NotRequired[str | None]
    custom_llm_base_url: NotRequired[str | None]


@with_config(CONTRACT)
class Preferences(TypedDict):
    remove_ads: bool
    remove_promos: bool
    remove_intros: bool
    remove_outros: bool
    remove_non_editorial_non_speech: bool
    minimum_retained_seconds: Annotated[float, Field(ge=0, le=600)]


@with_config(CONTRACT)
class Snapshot(TypedDict):
    version: Annotated[int, Field(ge=1, le=1)]
    workflow: Literal["complete_timeline"]
    prompt_version: Annotated[str, Field(min_length=1)]
    schema_version: Annotated[int, Field(ge=1, le=1)]
    prompt: Annotated[str, Field(min_length=1)]
    summary_instructions: str
    settings: ModelSettings
    options: Preferences


class ProcessingFlags(BaseModel):
    model_config = CONTRACT
    skip_transcription: bool = False


SNAPSHOT = TypeAdapter(Snapshot)


def validate_snapshot(value: object) -> Snapshot:
    snapshot = SNAPSHOT.validate_python(value, strict=True)
    provider = snapshot["settings"]
    if provider["active_ai_provider"] == "custom":
        normalize_openai_base_url(provider.get("custom_llm_base_url") or "")
    return snapshot


@with_config(ConfigDict(strict=True, extra="allow", hide_input_in_errors=True, allow_inf_nan=False))
class TimedText(TypedDict):
    start: int | float
    end: int | float
    text: str
    seek: NotRequired[int]
    tokens: NotRequired[list[int]]
    temperature: NotRequired[float]
    avg_logprob: NotRequired[float]
    compression_ratio: NotRequired[float]
    no_speech_prob: NotRequired[float]
    id: NotRequired[int]
    chunk_index: NotRequired[int]
    source_index: NotRequired[int]
    source_indices: NotRequired[list[int]]
    source_segments: NotRequired[list["TimedText"]]
    kind: NotRequired[str]


@with_config(ConfigDict(strict=True, extra="allow", hide_input_in_errors=True, allow_inf_nan=False))
class Transcript(TypedDict):
    segments: list[TimedText]
    language: NotRequired[str]
    text: NotRequired[str]
    duration: NotRequired[int | float]
    _source: NotRequired[dict[str, object]]
    _execution: NotRequired[dict[str, object]]


_TRANSCRIPT = TypeAdapter(Transcript)


def validated_transcript(value: object) -> Transcript:
    checked = _TRANSCRIPT.validate_python(value, strict=True)
    last = 0.0
    for row in checked["segments"]:
        if row["start"] < last or row["end"] <= row["start"]:
            raise ValueError("Transcript times are invalid or out of order")
        last = row["start"]
    if checked.get("duration", 0) < 0:
        raise ValueError("Invalid transcript duration")
    return checked


class Cut(TypedDict):
    start: float
    end: float
    label: NotRequired[str]
    reason: NotRequired[str]
    first_id: NotRequired[int]
    last_id: NotRequired[int]
    source: NotRequired[str]
    sources: NotRequired[list[str]]
    text: NotRequired[str]
    evidence: NotRequired[list["Cut"]]


class EditPolicy(TypedDict):
    segments: list[Cut]
    remove_categories: list[str]
    minimum_retained_seconds: float
    category_cuts: list[Cut]
    external_cuts: list[Cut]
    island_cuts: list[Cut]
    island_seconds: float


@with_config(CONTRACT)
class Classification(TypedDict):
    first_id: int
    last_id: int
    label: str
    reason: str


@with_config(CONTRACT)
class Analysis(TypedDict):
    segments: list[Cut]
    summary: str | None
    summary_error: str | None
    summary_retry_at: str | None
    provider: ProviderName
    model: str | None
    output_mode: str | None
    prompt_version: str
    schema_version: int
    response: dict[str, object]
    timeline: NotRequired[list[TimedText]]
    normalization_notes: NotRequired[list[dict[str, object]]]
    duration: NotRequired[int | float]
    source_fingerprint: NotRequired[str]
    cache_key: NotRequired[str]
