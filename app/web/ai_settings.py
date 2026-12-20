import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    Form,
    HTTPException,
    Request,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import TypeAdapter, ValidationError

from app.core.ai_services import AdDetector, normalize_openai_base_url
from app.core.config import settings as runtime_settings
from app.core.model_defaults import MODEL_DEFAULTS
from app.core.provider_settings import credential as provider_credential
from app.core.provider_settings import model_selection
from app.core.speech_catalog import Catalog
from app.core.utils import get_global_settings
from app.infra import admin_settings
from app.infra.settings_store import SettingsUnavailable
from app.web.auth import (
    get_current_user,
    require_admin,
)
from app.web.forms import text_form
from app.web.views import get_csp_nonce, get_pending_requests_count, safe_local_redirect, templates

logger = logging.getLogger(__name__)


router = APIRouter(dependencies=[Depends(require_admin)])


def _one_value(value: str, error: str) -> str:
    """Accept a plain value or a legacy single-element JSON array, never a cascade."""
    value = value.strip()
    if not value.startswith(("[", "{", '"')):
        return value
    try:
        parsed = TypeAdapter[str | list[str]](str | list[str]).validate_json(value, strict=True)
    except ValidationError as exc:
        raise HTTPException(400, error) from exc
    if isinstance(parsed, str):
        return parsed.strip()
    if len(parsed) > 1:
        raise HTTPException(400, error)
    return parsed[0].strip() if parsed else ""


def normalized_models(value: str | None, current: object, default: object) -> str:
    from app.core.provider_settings import first_value

    if value is None:
        return first_value(current, first_value(default))
    return _one_value(value, "Choose one model; cascades are no longer supported.")


def _text(value: object) -> str | None:
    if value is not None and not isinstance(value, str):
        raise SettingsUnavailable("Invalid provider setting")
    return value


def updated_secret(submitted: str | None, clear: bool, current: str | None) -> str | None:
    if clear:
        return None
    if submitted and submitted.strip():
        return submitted.strip()
    return current


@dataclass(frozen=True, kw_only=True, repr=False)
class Transcription:
    stt_provider: Annotated[str | None, Form()] = None
    stt_model: Annotated[str | None, Form()] = None
    stt_route: Annotated[str, Form()] = ""
    stt_credential: Annotated[str, Form()] = ""
    whisper_model: Annotated[str | None, Form()] = None
    whisper_compute_type: Annotated[str | None, Form()] = None
    whisper_device: Annotated[str | None, Form()] = None
    whisper_cuda_compute_type: Annotated[str | None, Form()] = None


def _save_transcription(
    current: dict[str, object], form: Transcription, request: Request
) -> RedirectResponse | None:
    from app.core.transcription_settings import supported_compute_types
    from app.web.auth_utils import is_same_origin_request

    if not is_same_origin_request(request, _text(current.get("app_external_url"))):
        raise HTTPException(
            status_code=403, detail="Cross-origin transcription changes are not allowed"
        )
    if runtime_settings.CLOUD_AUDIO:
        from app.core.cloud_stt import identity

        try:
            meta = identity(
                {
                    "stt_provider": form.stt_provider,
                    "stt_model": (form.stt_model or "").strip(),
                    "stt_route": (form.stt_route or "").strip().lower(),
                }
            )
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        updates: dict[str, object] = {
            "stt_provider": meta["stt_provider"],
            "stt_model": meta["stt_model"],
            "stt_route": meta["stt_route"],
        }
        if form.stt_credential and form.stt_credential.strip():
            updates[f"{meta['stt_provider']}_api_key"] = form.stt_credential.strip()
            if form.stt_provider == "gemini":
                updates["gemini_api_keys"] = None
        admin_settings.save(admin_settings.Providers.model_validate(updates))
        return RedirectResponse("/admin/ai/transcription", status_code=303)
    precision = (
        form.whisper_compute_type
        if form.whisper_compute_type is not None
        else _text(current.get("whisper_compute_type")) or "float32"
    )
    if precision not in supported_compute_types():
        raise HTTPException(status_code=400, detail="Unsupported CPU precision for this hardware")
    selected_whisper = (
        form.whisper_model
        if form.whisper_model in {"tiny", "base", "small", "medium", "large"}
        else "base"
    )
    from app.core.cuda_setup import start_setup

    device = (
        form.whisper_device
        if form.whisper_device is not None
        else _text(current.get("whisper_device")) or "cpu"
    )
    if device not in {"cpu", "cuda"}:
        raise HTTPException(status_code=400, detail="Unsupported transcription device")
    gpu_precision = (
        form.whisper_cuda_compute_type
        or _text(current.get("whisper_cuda_compute_type"))
        or "float16"
    )
    if device == "cuda":
        from app.core import cuda_runtime

        supported = TypeAdapter(list[str]).validate_python(
            cuda_runtime.state().get("supported", []), strict=True
        )
        if gpu_precision not in supported:
            raise HTTPException(
                status_code=400, detail="Run GPU setup first and select a supported GPU precision"
            )
        if not start_setup(
            proposed={
                "whisper_model": selected_whisper,
                "whisper_compute_type": precision,
                "whisper_cuda_compute_type": gpu_precision,
            }
        ):
            raise HTTPException(status_code=409, detail="GPU setup is already running")
        return RedirectResponse(url="/admin/ai/transcription", status_code=303)
    admin_settings.save(
        admin_settings.Providers(
            whisper_model=selected_whisper, whisper_compute_type=precision, whisper_device="cpu"
        ),
        local_transcription=True,
    )
    return None


@dataclass(frozen=True, kw_only=True, repr=False)
class Voice:
    speech_credential: Annotated[str | None, Form()] = None
    tts_model: Annotated[str | None, Form()] = None
    tts_voice: Annotated[str | None, Form()] = None
    tts_api_key: Annotated[str | None, Form()] = None
    tts_base_url: Annotated[str | None, Form()] = None
    tts_provider: Annotated[str | None, Form()] = None
    gemini_tts_voice: Annotated[str | None, Form()] = None


def _save_voice(current: dict[str, object], form: Voice) -> None:
    from app.core.speech import PROVIDERS, speech_configuration

    if form.tts_provider not in (*PROVIDERS, "unconfigured"):
        raise HTTPException(400, "Choose an API speech provider.")
    updates: dict[str, object] = {
        "tts_provider": form.tts_provider,
        "tts_model": form.tts_model or _text(current.get("tts_model")),
        "tts_voice": form.tts_voice or _text(current.get("tts_voice")),
        "tts_base_url": form.tts_base_url or _text(current.get("tts_base_url")),
        "tts_api_key": updated_secret(form.tts_api_key, False, _text(current.get("tts_api_key"))),
    }
    if form.speech_credential and form.speech_credential.strip() and form.tts_provider in PROVIDERS:
        field = "tts_api_key" if form.tts_provider == "custom" else form.tts_provider + "_api_key"
        updates[field] = form.speech_credential.strip()
        if form.tts_provider == "gemini":
            updates["gemini_api_keys"] = None
    proposed = {**current, **updates}
    if form.tts_provider != "unconfigured":
        try:
            speech_configuration(proposed)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
    admin_settings.save(admin_settings.Providers.model_validate(updates))


@dataclass(frozen=True, kw_only=True, repr=False)
class Analysis:
    ai_model_cascade: Annotated[str | None, Form()] = None
    active_ai_provider: Annotated[str | None, Form()] = None
    openai_api_key: Annotated[str | None, Form()] = None
    anthropic_api_key: Annotated[str | None, Form()] = None
    openrouter_api_key: Annotated[str | None, Form()] = None
    gemini_api_keys: Annotated[str | None, Form()] = None
    gemini_free_tier_enabled: Annotated[bool, Form()] = False
    gemini_free_tier_present: Annotated[bool, Form()] = False
    openai_model: Annotated[str | None, Form()] = None
    anthropic_model: Annotated[str | None, Form()] = None
    openrouter_model: Annotated[str | None, Form()] = None
    custom_llm_base_url: Annotated[str | None, Form()] = None
    custom_llm_api_key: Annotated[str | None, Form()] = None
    custom_llm_model: Annotated[str | None, Form()] = None
    clear_openai_api_key: Annotated[bool, Form()] = False
    clear_anthropic_api_key: Annotated[bool, Form()] = False
    clear_openrouter_api_key: Annotated[bool, Form()] = False
    clear_custom_llm_api_key: Annotated[bool, Form()] = False
    clear_gemini_api_keys: Annotated[bool, Form()] = False


def _save_analysis(current: dict[str, object], form: Analysis) -> None:
    selected_provider = (
        form.active_ai_provider or _text(current.get("active_ai_provider")) or "gemini"
    )
    if selected_provider not in {"gemini", "openai", "anthropic", "openrouter", "custom"}:
        raise HTTPException(status_code=400, detail="Unsupported text-analysis provider.")

    selected_gemini_models = normalized_models(
        form.ai_model_cascade,
        _text(current.get("ai_model_cascade")),
        AdDetector.DEFAULT_GEMINI_MODELS,
    )
    selected_openai_models = normalized_models(
        form.openai_model, _text(current.get("openai_model")), MODEL_DEFAULTS["openai"]
    )
    selected_anthropic_models = normalized_models(
        form.anthropic_model,
        _text(current.get("anthropic_model")),
        MODEL_DEFAULTS["anthropic"],
    )
    selected_openrouter_models = normalized_models(
        form.openrouter_model,
        _text(current.get("openrouter_model")),
        AdDetector.DEFAULT_OPENROUTER_MODELS,
    )
    selected_custom_models = normalized_models(
        form.custom_llm_model, _text(current.get("custom_llm_model")), []
    )

    selected_gemini_keys = _text(current.get("gemini_api_keys")) or json.dumps(
        [current["gemini_api_key"]] if _text(current.get("gemini_api_key")) else []
    )
    changes: dict[str, object] = {}
    if form.clear_gemini_api_keys:
        selected_gemini_keys = "[]"
        changes["gemini_api_key"] = None
    elif form.gemini_api_keys:
        key = _one_value(form.gemini_api_keys, "Configure one Gemini credential.")
        if key:
            selected_gemini_keys = json.dumps([key])
            changes["gemini_api_key"] = None
    try:
        selected_base_url = (
            normalize_openai_base_url(form.custom_llm_base_url)
            if form.custom_llm_base_url and form.custom_llm_base_url.strip()
            else _text(current.get("custom_llm_base_url"))
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if selected_provider == "custom":
        if not selected_base_url:
            raise HTTPException(status_code=400, detail="Custom API base URL is required.")
        if not selected_custom_models:
            raise HTTPException(
                status_code=400, detail="At least one custom model slug is required."
            )

    changes.update(
        active_ai_provider=selected_provider,
        ai_model_cascade=selected_gemini_models,
        openai_model=selected_openai_models,
        anthropic_model=selected_anthropic_models,
        openrouter_model=selected_openrouter_models,
        custom_llm_model=selected_custom_models,
        custom_llm_base_url=selected_base_url,
        gemini_api_keys=selected_gemini_keys,
    )
    if form.gemini_free_tier_present:
        changes["gemini_free_tier_enabled"] = int(form.gemini_free_tier_enabled)
    for field, submitted, clear in (
        ("openai_api_key", form.openai_api_key, form.clear_openai_api_key),
        ("openrouter_api_key", form.openrouter_api_key, form.clear_openrouter_api_key),
        ("anthropic_api_key", form.anthropic_api_key, form.clear_anthropic_api_key),
        ("custom_llm_api_key", form.custom_llm_api_key, form.clear_custom_llm_api_key),
    ):
        if clear or submitted:
            changes[field] = updated_secret(submitted, clear, _text(current.get(field)))
    admin_settings.save(admin_settings.Providers.model_validate(changes))


def _render_admin_ai(request: Request, ai_section: str) -> HTMLResponse:
    from app.core.config import settings
    from app.core.cuda_runtime import state as cuda_state
    from app.core.gemini_quota import usage
    from app.core.transcription_settings import supported_compute_types

    saved_settings = get_global_settings()
    quota_models = model_selection(saved_settings.get("ai_model_cascade"), MODEL_DEFAULTS["gemini"])
    quota_models += model_selection(
        saved_settings.get("gemini_tts_model_cascade"), MODEL_DEFAULTS["gemini_tts"]
    )

    # helper to check which env vars are set
    env_keys = {
        "GEMINI_API_KEY": bool(settings.GEMINI_API_KEY),
        "OPENAI_API_KEY": bool(settings.OPENAI_API_KEY),
        "ANTHROPIC_API_KEY": bool(settings.ANTHROPIC_API_KEY),
        "OPENROUTER_API_KEY": bool(settings.OPENROUTER_API_KEY),
    }

    user = get_current_user(request)

    return templates.TemplateResponse(
        request=request,
        name="admin/ai.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "user": user,
            "settings": saved_settings,
            "gemini_usage": usage(quota_models),
            "pending_requests_count": get_pending_requests_count(),
            "active_tab": ai_section,
            "ai_section": ai_section,
            "cloud_audio": settings.CLOUD_AUDIO,
            "cuda_status": cuda_state()
            if ai_section == "ai_transcription" and not settings.CLOUD_AUDIO
            else {},
            "cpu_compute_types": supported_compute_types()
            if ai_section == "ai_transcription" and not settings.CLOUD_AUDIO
            else [],
            "model_defaults": MODEL_DEFAULTS,
            "speech_voices": __import__("app.core.speech", fromlist=["VOICES"]).VOICES,
            "env_keys": env_keys,
            "speech_credentials": {
                p: bool(provider_credential(p, saved_settings))
                for p in ("gemini", "openai", "openrouter")
            },
        },
    )


# --- Admin: AI ---
@router.get("/admin/ai", response_class=RedirectResponse)
async def admin_ai_redirect() -> RedirectResponse:
    return RedirectResponse(url="/admin/ai/text-analysis")


@router.get("/admin/ai/transcription", response_class=HTMLResponse)
async def admin_ai_transcription(request: Request) -> HTMLResponse:
    return _render_admin_ai(request, "ai_transcription")


@router.get("/admin/ai/voice", response_class=HTMLResponse)
async def admin_ai_voice(request: Request) -> HTMLResponse:
    return _render_admin_ai(request, "ai_voice")


@router.get("/admin/ai/text-analysis", response_class=HTMLResponse)
async def admin_ai_text_analysis(request: Request) -> HTMLResponse:
    return _render_admin_ai(request, "ai_text")


@router.get("/admin/ai/cuda/status")
async def cuda_status() -> dict[str, object]:
    if runtime_settings.CLOUD_AUDIO:
        raise HTTPException(404, "GPU status is unavailable in Lite")
    from app.core.cuda_runtime import state

    return state()


@router.post("/admin/ai/cuda/setup")
async def cuda_setup(request: Request) -> RedirectResponse:
    if runtime_settings.CLOUD_AUDIO:
        raise HTTPException(404, "GPU setup is unavailable in cloud audio mode")
    from app.core.cuda_setup import preferences, start_setup
    from app.web.auth_utils import is_same_origin_request

    if not is_same_origin_request(request, _text(preferences().get("app_external_url"))):
        raise HTTPException(status_code=403, detail="Cross-origin setup is not allowed")
    if not start_setup():
        raise HTTPException(status_code=409, detail="GPU setup is already running")
    return RedirectResponse(url="/admin/ai/transcription", status_code=303)


@router.post("/admin/ai/update")
async def update_ai_settings(
    request: Request,
    transcription: Annotated[Transcription, Depends()],
    *,
    voice: Annotated[Voice, Depends()],
    analysis: Annotated[Analysis, Depends()],
    section: Annotated[str, Form()] = "ai_text",
    redirect_to: Annotated[str, Form()] = "/admin/ai/text-analysis",
) -> RedirectResponse:
    current = get_global_settings()
    if section == "ai_transcription":
        response = _save_transcription(current, transcription, request)
        if response:
            return response
    elif section == "ai_voice":
        _save_voice(current, voice)
    elif section == "ai_text":
        _save_analysis(current, analysis)
    else:
        raise HTTPException(status_code=400, detail="Unsupported AI settings section.")
    return RedirectResponse(
        url=safe_local_redirect(redirect_to, "/admin/ai/text-analysis"), status_code=303
    )


@router.post("/admin/ai/voice/catalog", response_model=None)
async def speech_catalog(
    request: Request,
    provider: Annotated[str, Form()],
    model: Annotated[str, Form()] = "",
    api_key: Annotated[str, Form()] = "",
    base_url: Annotated[str, Form()] = "",
) -> Catalog:
    from app.core.speech_catalog import refresh_catalog
    from app.web.auth_utils import is_same_origin_request

    values = dict(get_global_settings())
    if not is_same_origin_request(request, values.get("app_external_url")):
        raise HTTPException(403, "Cross-origin catalog refresh is not allowed")
    if api_key.strip():
        values["tts_api_key" if provider == "custom" else provider + "_api_key"] = api_key.strip()
        if provider == "gemini":
            values["gemini_api_keys"] = None
    if provider == "custom" and base_url.strip():
        values["tts_base_url"] = base_url.strip()
    try:
        return await refresh_catalog(provider, model, values)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except Exception as error:
        logger.warning("Speech catalog refresh failed (%s)", type(error).__name__)
        raise HTTPException(
            502,
            "Catalog refresh failed. Check the endpoint and API key, then try again. Your selections have not changed.",
        ) from error


@router.post("/admin/ai/voice/preview")
async def preview_voice(request: Request) -> Response:
    import tempfile

    from app.core.speech import generate_speech
    from app.web.auth_utils import is_same_origin_request

    values = get_global_settings()
    if not is_same_origin_request(request, values.get("app_external_url")):
        raise HTTPException(403, "Cross-origin preview is not allowed")
    form = await text_form(request)
    if form:
        for field in ("tts_provider", "tts_model", "tts_voice", "tts_base_url"):
            value = str(form.get(field, ""))
            if len(value) > 4096:
                raise HTTPException(400, "Voice setting is too long")
            values[field] = value
        provider = values.get("tts_provider")
        if provider not in ("gemini", "openai", "openrouter", "custom"):
            raise HTTPException(400, "Choose a supported voice provider")
        key = str(form.get("speech_credential", "")).strip()
        if len(key) > 4096:
            raise HTTPException(400, "Voice credential is too long")
        if key:
            field = (
                "tts_api_key"
                if provider == "custom"
                else "gemini_api_key"
                if provider == "gemini"
                else provider + "_api_key"
            )
            values[field] = key
            if provider == "gemini":
                values["gemini_api_keys"] = None
    try:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "preview.audio"
            await generate_speech("This is your podcast voice preview.", str(path), values)
            data = path.read_bytes()
            return Response(
                data, media_type="audio/wav" if data.startswith(b"RIFF") else "audio/mpeg"
            )
    except (ValueError, RuntimeError) as error:
        raise HTTPException(400, str(error)) from error
    except Exception as error:
        logger.warning("Speech preview request failed (%s)", type(error).__name__)
        raise HTTPException(
            502,
            "Speech provider request failed. Check the endpoint and credential, then try again.",
        ) from error


@router.post("/admin/ai/test")
async def test_ai_connection(
    provider: Annotated[str, Form()],
    api_key: Annotated[str | None, Form()] = None,
    model: Annotated[str | None, Form()] = None,
    base_url: Annotated[str | None, Form()] = None,
) -> dict[str, str]:
    try:
        detector = AdDetector()

        prov_instance = detector.create_provider(
            provider, api_key=api_key, model=model, base_url=base_url
        )
        result = prov_instance.test_connection()
        if result.get("status") != "ok":
            return {
                "status": "error",
                "error": "Connection failed. Check the provider and credentials.",
            }
        return {"status": "ok", "response": _text(result.get("response")) or ""}
    except Exception as exc:
        logger.warning("AI provider connection failed (%s)", type(exc).__name__)
        raise HTTPException(502, "Connection failed. Check the provider and credentials.") from exc


@router.get("/admin/ai/refresh/{provider}")
async def refresh_models(provider: str) -> dict[str, list[str]]:
    return await refresh_models_from_form(provider)


@router.post("/admin/ai/refresh")
async def refresh_models_from_form(
    provider: Annotated[str, Form()],
    api_key: Annotated[str | None, Form()] = None,
    base_url: Annotated[str | None, Form()] = None,
) -> dict[str, list[str]]:
    try:
        if provider == "gemini_tts":
            return {"models": AdDetector.DEFAULT_GEMINI_TTS_MODELS}
        instance = AdDetector().create_provider(provider, api_key=api_key, base_url=base_url)
        return {"models": instance.list_models()}
    except Exception as exc:
        logger.warning("AI provider refresh failed (%s)", type(exc).__name__)
        raise HTTPException(
            502, "Could not refresh models. Check the provider and credentials."
        ) from exc


# --- Admin: Prompts ---
@router.delete("/admin/ai/credentials/{provider}")
async def remove_saved_credential(provider: str, request: Request) -> dict[str, str]:
    from app.core.provider_settings import credential
    from app.web.podcast_import import require_import_origin

    require_import_origin(request)
    fields = {
        "gemini": ["gemini_api_key", "gemini_api_keys"],
        "openai": ["openai_api_key"],
        "anthropic": ["anthropic_api_key"],
        "openrouter": ["openrouter_api_key"],
        "custom": ["custom_llm_api_key"],
    }
    if provider not in fields:
        raise HTTPException(400, "Unknown provider")
    admin_settings.save(admin_settings.Providers.model_validate(dict.fromkeys(fields[provider])))
    active = credential(provider, get_global_settings())
    return {
        "message": "Saved key removed."
        + (" An environment credential remains active." if active else "")
        + (
            " This shared provider credential also applies to Voice."
            if provider in ("gemini", "openai", "openrouter")
            else ""
        )
    }
