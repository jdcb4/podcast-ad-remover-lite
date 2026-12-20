"""Single-model configuration and credential resolution shared by UI and workers."""

import json
from collections.abc import Mapping
from urllib.parse import urlsplit, urlunsplit

from pydantic import TypeAdapter

from app.core.config import settings

MODEL_FIELDS = {
    "gemini": "ai_model_cascade",
    "openai": "openai_model",
    "anthropic": "anthropic_model",
    "openrouter": "openrouter_model",
    "custom": "custom_llm_model",
}


def first_value(value: object, default: str = "") -> str:
    """Read an old ordered setting once without maintaining fallback behavior."""
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError:
            decoded = value
    else:
        decoded = value
    values = (
        TypeAdapter(list[object]).validate_python(decoded)
        if isinstance(decoded, list)
        else [decoded]
    )
    return next((v.strip() for v in values if isinstance(v, str) and v.strip()), default)


def credential(provider: str, values: Mapping[str, object]) -> str:
    """Environment wins; a custom endpoint never inherits a cloud credential."""
    if provider == "custom":
        return first_value(values.get("custom_llm_api_key"))
    env = getattr(settings, provider.upper() + "_API_KEY", None)
    if env and env.strip():
        return next((key.strip() for key in env.split(",") if key.strip()), "")
    if provider == "gemini":
        return first_value(values.get("gemini_api_keys")) or first_value(
            values.get("gemini_api_key")
        )
    return first_value(values.get(provider + "_api_key"))


def model_selection(value: object, default: object) -> list[str]:
    model = first_value(value, first_value(default))
    return [model] if model else []


def normalize_openai_base_url(value: str) -> str:
    """Validate and normalize an operator-supplied OpenAI-compatible API base URL."""
    candidate = (value or "").strip()
    if not candidate:
        raise ValueError("Custom API base URL is required.")

    parsed = urlsplit(candidate)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Custom API base URL must use http:// or https://.")
    if not parsed.hostname:
        raise ValueError("Custom API base URL must include a hostname.")
    if parsed.username or parsed.password:
        raise ValueError("Custom API base URL must not contain credentials.")
    if parsed.query or parsed.fragment:
        raise ValueError("Custom API base URL must not contain a query string or fragment.")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("Custom API base URL contains an invalid port.") from exc

    normalized_path = parsed.path.rstrip("/")
    return urlunsplit((parsed.scheme, parsed.netloc, normalized_path, "", ""))
