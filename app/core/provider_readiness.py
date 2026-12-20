"""Configuration readiness for the active provider; no API calls."""

from collections.abc import Mapping

from app.core.model_defaults import MODEL_DEFAULTS
from app.core.provider_settings import MODEL_FIELDS, credential, first_value


def provider_configuration_error(runtime: Mapping[str, object]) -> str | None:
    provider = runtime.get("active_ai_provider") or "gemini"
    if not isinstance(provider, str) or provider not in MODEL_FIELDS:
        return "Choose a supported AI provider."
    if provider == "custom":
        from app.core.provider_settings import normalize_openai_base_url

        try:
            normalize_openai_base_url(first_value(runtime.get("custom_llm_base_url")))
        except ValueError as error:
            return str(error)
    elif not credential(provider, runtime):
        return f"Configure an API key for the selected {provider} provider."
    models = MODEL_DEFAULTS.get(provider, [])
    value = runtime.get(MODEL_FIELDS[provider], models[0] if models else "")
    if not first_value(value):
        return f"Choose a model for the {provider} endpoint."
    return None
