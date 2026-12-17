import json
import logging
import sqlite3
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

from app.core.ai_services import AdDetector, normalize_openai_base_url
from app.core.config import settings as runtime_settings
from app.core.model_defaults import MODEL_DEFAULTS
from app.core.provider_settings import credential as provider_credential
from app.core.provider_settings import model_selection
from app.core.utils import get_global_settings
from app.infra.database import get_db_connection
from app.web.auth import (
    get_current_user,
    require_admin,
)
from app.web.views import get_csp_nonce, get_pending_requests_count, safe_local_redirect, templates

logger = logging.getLogger(__name__)


router = APIRouter()


def normalized_models(value, current, default):
    from app.core.provider_settings import first_value

    if value is None:
        return first_value(current, first_value(default))
    try:
        parsed = json.loads(value)
    except ValueError:
        parsed = value
    if isinstance(parsed, list) and len(parsed) > 1:
        raise HTTPException(400, "Choose one model; cascades are no longer supported.")
    return first_value(parsed)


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
    conn: sqlite3.Connection, current: dict, form: Transcription, request: Request
):
    from app.core.transcription_settings import supported_compute_types
    from app.web.auth_utils import is_same_origin_request

    if not is_same_origin_request(request, current.get("app_external_url")):
        raise HTTPException(
            status_code=403, detail="Cross-origin transcription changes are not allowed"
        )
    if runtime_settings.CLOUD_AUDIO:
        from app.core.cloud_stt import identity

        try:
            meta = identity(
                dict(
                    stt_provider=form.stt_provider,
                    stt_model=(form.stt_model or "").strip(),
                    stt_route=(form.stt_route or "").strip().lower(),
                )
            )
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        if form.stt_credential and form.stt_credential.strip():
            field = meta["stt_provider"] + "_api_key"
            conn.execute(
                f"UPDATE app_settings SET {field}=? WHERE id=1", (form.stt_credential.strip(),)
            )
            if form.stt_provider == "gemini":
                conn.execute("UPDATE app_settings SET gemini_api_keys=NULL WHERE id=1")
        conn.execute(
            """UPDATE app_settings SET stt_provider=?, stt_model=?, stt_route=?,
                        updated_at=CURRENT_TIMESTAMP WHERE id=1""",
            (form.stt_provider, meta["stt_model"], meta["stt_route"]),
        )
        conn.commit()
        return RedirectResponse("/admin/ai/transcription", status_code=303)
    precision = (
        form.whisper_compute_type
        if form.whisper_compute_type is not None
        else current.get("whisper_compute_type", "float32")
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
        else current.get("whisper_device", "cpu")
    )
    if device not in {"cpu", "cuda"}:
        raise HTTPException(status_code=400, detail="Unsupported transcription device")
    gpu_precision = form.whisper_cuda_compute_type or current.get(
        "whisper_cuda_compute_type", "float16"
    )
    if device == "cuda":
        from app.core import cuda_runtime

        if gpu_precision not in cuda_runtime.state().get("supported", []):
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
    conn.execute(
        """UPDATE app_settings SET whisper_model = ?, whisper_compute_type = ?, whisper_device='cpu',
           whisper_choice_version=whisper_choice_version+1, cuda_bootstrap_done=1,
           updated_at = CURRENT_TIMESTAMP WHERE id = 1""",
        (selected_whisper, precision),
    )


@dataclass(frozen=True, kw_only=True, repr=False)
class Voice:
    speech_credential: Annotated[str | None, Form()] = None
    tts_model: Annotated[str | None, Form()] = None
    tts_voice: Annotated[str | None, Form()] = None
    tts_api_key: Annotated[str | None, Form()] = None
    tts_base_url: Annotated[str | None, Form()] = None
    tts_provider: Annotated[str | None, Form()] = None
    gemini_tts_voice: Annotated[str | None, Form()] = None


def _save_voice(conn: sqlite3.Connection, current: dict, form: Voice):
    from app.core.speech import PROVIDERS, speech_configuration

    if form.tts_provider not in (*PROVIDERS, "unconfigured"):
        raise HTTPException(400, "Choose an API speech provider.")
    if form.speech_credential and form.tts_provider in PROVIDERS:
        field = "tts_api_key" if form.tts_provider == "custom" else form.tts_provider + "_api_key"
        current[field] = form.speech_credential.strip()
        conn.execute(f"UPDATE app_settings SET {field}=? WHERE id=1", (current[field],))
        if form.tts_provider == "gemini":
            current["gemini_api_keys"] = None
            conn.execute("UPDATE app_settings SET gemini_api_keys=NULL WHERE id=1")
    proposed = {
        **current,
        "tts_provider": form.tts_provider,
        "tts_model": form.tts_model or current.get("tts_model"),
        "tts_voice": form.tts_voice or current.get("tts_voice"),
        "tts_base_url": form.tts_base_url or current.get("tts_base_url"),
        "tts_api_key": updated_secret(form.tts_api_key, False, current.get("tts_api_key")),
    }
    if form.tts_provider != "unconfigured":
        try:
            speech_configuration(proposed)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
    conn.execute(
        "UPDATE app_settings SET tts_provider=?,tts_model=?,tts_voice=?,tts_base_url=?,tts_api_key=? WHERE id=1",
        tuple(
            proposed[k]
            for k in ("tts_provider", "tts_model", "tts_voice", "tts_base_url", "tts_api_key")
        ),
    )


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


def _save_analysis(conn: sqlite3.Connection, current: dict, form: Analysis):
    selected_provider = form.active_ai_provider or current.get("active_ai_provider") or "gemini"
    if selected_provider not in {"gemini", "openai", "anthropic", "openrouter", "custom"}:
        raise HTTPException(status_code=400, detail="Unsupported text-analysis provider.")

    selected_gemini_models = normalized_models(
        form.ai_model_cascade,
        current.get("ai_model_cascade"),
        AdDetector.DEFAULT_GEMINI_MODELS,
    )
    selected_openai_models = normalized_models(
        form.openai_model, current.get("openai_model"), MODEL_DEFAULTS["openai"]
    )
    selected_anthropic_models = normalized_models(
        form.anthropic_model,
        current.get("anthropic_model"),
        MODEL_DEFAULTS["anthropic"],
    )
    selected_openrouter_models = normalized_models(
        form.openrouter_model,
        current.get("openrouter_model"),
        AdDetector.DEFAULT_OPENROUTER_MODELS,
    )
    selected_custom_models = normalized_models(
        form.custom_llm_model, current.get("custom_llm_model"), []
    )

    selected_gemini_keys = current.get("gemini_api_keys") or json.dumps(
        [current["gemini_api_key"]] if current.get("gemini_api_key") else []
    )
    if form.clear_gemini_api_keys or form.gemini_api_keys:
        conn.execute("UPDATE app_settings SET gemini_api_key=NULL WHERE id=1")
    if form.clear_gemini_api_keys:
        selected_gemini_keys = "[]"
    elif form.gemini_api_keys:
        try:
            parsed_keys = json.loads(form.gemini_api_keys)
        except json.JSONDecodeError:
            parsed_keys = [form.gemini_api_keys]
        parsed_keys = [
            str(key).strip() for key in parsed_keys if isinstance(key, str) and key.strip()
        ]
        if len(parsed_keys) > 1:
            raise HTTPException(400, "Configure one Gemini credential.")
        if parsed_keys:
            selected_gemini_keys = json.dumps(parsed_keys)

    try:
        selected_base_url = (
            normalize_openai_base_url(form.custom_llm_base_url)
            if form.custom_llm_base_url and form.custom_llm_base_url.strip()
            else current.get("custom_llm_base_url")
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

    conn.execute(
        """
        UPDATE app_settings
        SET active_ai_provider = ?,
            ai_model_cascade = ?,
            openai_api_key = ?,
            anthropic_api_key = ?,
            openrouter_api_key = ?,
            gemini_api_keys = ?,
            gemini_free_tier_enabled = ?,
            openai_model = ?,
            anthropic_model = ?,
            openrouter_model = ?,
            custom_llm_base_url = ?,
            custom_llm_api_key = ?,
            custom_llm_model = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = 1
        """,
        (
            selected_provider,
            selected_gemini_models,
            updated_secret(
                form.openai_api_key, form.clear_openai_api_key, current.get("openai_api_key")
            ),
            updated_secret(
                form.anthropic_api_key,
                form.clear_anthropic_api_key,
                current.get("anthropic_api_key"),
            ),
            updated_secret(
                form.openrouter_api_key,
                form.clear_openrouter_api_key,
                current.get("openrouter_api_key"),
            ),
            selected_gemini_keys,
            int(form.gemini_free_tier_enabled)
            if form.gemini_free_tier_present
            else current.get("gemini_free_tier_enabled", 0),
            selected_openai_models,
            selected_anthropic_models,
            selected_openrouter_models,
            selected_base_url,
            updated_secret(
                form.custom_llm_api_key,
                form.clear_custom_llm_api_key,
                current.get("custom_llm_api_key"),
            ),
            selected_custom_models,
        ),
    )


def _render_admin_ai(request: Request, ai_section: str):
    from app.core.ai_services import AdDetector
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
async def admin_ai_redirect():
    return RedirectResponse(url="/admin/ai/text-analysis")


@router.get("/admin/ai/transcription", response_class=HTMLResponse)
async def admin_ai_transcription(request: Request):
    return _render_admin_ai(request, "ai_transcription")


@router.get("/admin/ai/voice", response_class=HTMLResponse)
async def admin_ai_voice(request: Request):
    return _render_admin_ai(request, "ai_voice")


@router.get("/admin/ai/text-analysis", response_class=HTMLResponse)
async def admin_ai_text_analysis(request: Request):
    return _render_admin_ai(request, "ai_text")


@router.get("/admin/ai/cuda/status")
async def cuda_status(admin_user=Depends(require_admin)):
    if runtime_settings.CLOUD_AUDIO:
        raise HTTPException(404, "GPU status is unavailable in Lite")
    from app.core.cuda_runtime import state

    return state()


@router.post("/admin/ai/cuda/setup")
async def cuda_setup(request: Request, admin_user=Depends(require_admin)):
    if runtime_settings.CLOUD_AUDIO:
        raise HTTPException(404, "GPU setup is unavailable in cloud audio mode")
    from app.core.cuda_setup import preferences, start_setup
    from app.web.auth_utils import is_same_origin_request

    if not is_same_origin_request(request, preferences().get("app_external_url")):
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
    section: str = Form("ai_text"),
    redirect_to: str = Form("/admin/ai/text-analysis"),
    admin_user=Depends(require_admin),
):
    with get_db_connection() as conn:
        current_row = conn.execute("SELECT * FROM app_settings WHERE id = 1").fetchone()
        current = dict(current_row) if current_row else {}

        if section == "ai_transcription":
            response = _save_transcription(conn, current, transcription, request)
            if response:
                return response
        elif section == "ai_voice":
            _save_voice(conn, current, voice)
        elif section == "ai_text":
            _save_analysis(conn, current, analysis)
        else:
            raise HTTPException(status_code=400, detail="Unsupported AI settings section.")
        conn.commit()
    return RedirectResponse(
        url=safe_local_redirect(redirect_to, "/admin/ai/text-analysis"), status_code=303
    )


@router.post("/admin/ai/voice/catalog")
async def speech_catalog(
    request: Request,
    provider: str = Form(...),
    model: str = Form(""),
    api_key: str = Form(""),
    base_url: str = Form(""),
    admin=Depends(require_admin),
):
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
async def preview_voice(request: Request, admin=Depends(require_admin)):
    import tempfile

    from app.core.speech import generate_speech
    from app.web.auth_utils import is_same_origin_request

    values = get_global_settings()
    if not is_same_origin_request(request, values.get("app_external_url")):
        raise HTTPException(403, "Cross-origin preview is not allowed")
    form = await request.form()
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
    provider: str = Form(...),
    api_key: str = Form(None),
    model: str = Form(None),
    base_url: str = Form(None),
    admin_user=Depends(require_admin),
):
    try:
        from app.core.ai_services import AdDetector

        detector = AdDetector()

        prov_instance = detector.create_provider(
            provider, api_key=api_key, model=model, base_url=base_url
        )
        result = prov_instance.test_connection()

        # Return the dictionary returned by test_connection() directly!
        # It is already formatted as {"status": "ok", "response": "Hello!"}
        # or {"status": "error", "error": "message"}
        return result
    except Exception as e:
        return {"status": "error", "error": str(e)}


@router.get("/admin/ai/refresh/{provider}")
async def refresh_models(provider: str, admin_user=Depends(require_admin)):
    try:
        from app.core.ai_services import AdDetector

        if provider == "gemini_tts":
            return {"models": AdDetector.DEFAULT_GEMINI_TTS_MODELS}
        detector = AdDetector()
        # Create provider using saved settings (implies user must save key first usually,
        # but we could allow passing key in query param if we wanted to be fancy.
        # For now, rely on saved settings for Auth to keep it simple).
        prov_instance = detector.create_provider(provider)
        models = prov_instance.list_models()
        return {"models": models}
    except Exception as e:
        return {"error": str(e)}


@router.post("/admin/ai/refresh")
async def refresh_models_from_form(
    provider: str = Form(...),
    api_key: str = Form(None),
    base_url: str = Form(None),
    admin_user=Depends(require_admin),
):
    try:
        from app.core.ai_services import AdDetector

        if provider == "gemini_tts":
            return {"models": AdDetector.DEFAULT_GEMINI_TTS_MODELS}
        detector = AdDetector()
        instance = detector.create_provider(
            provider,
            api_key=api_key,
            base_url=base_url,
        )
        return {"models": instance.list_models()}
    except Exception as e:
        return {"error": str(e)}


# --- Admin: Prompts ---
@router.delete("/admin/ai/credentials/{provider}")
async def remove_saved_credential(provider: str, request: Request, admin=Depends(require_admin)):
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
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE app_settings SET "
            + ",".join(field + "=NULL" for field in fields[provider])
            + " WHERE id=1"
        )
        conn.commit()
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
