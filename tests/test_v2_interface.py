import asyncio
from io import BytesIO
from pathlib import Path
from typing import Never

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from starlette.middleware.sessions import SessionMiddleware

from app.infra.database import get_db_connection, init_db
from app.web import router as web


@pytest.fixture
def client(isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    init_db()

    def skip_reconcile(subscription_ids: list[int] | None = None) -> None:
        pass

    for module in (web.episode_views, web.feed_settings, web.library):
        monkeypatch.setattr(module, "reconcile_artwork_and_feeds", skip_reconcile)
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="fixture-only-secret")
    app.include_router(web.router)
    return TestClient(app)


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/?view=library",
        "/admin/ai/transcription",
        "/admin/ai/voice",
        "/admin/ai/text-analysis",
        "/admin/global-subscription-settings",
        "/admin/unified-feed",
        "/admin/prompts",
        "/admin/system",
        "/admin/users",
        "/admin/notifications",
        "/admin/setup",
    ],
)
def test_pages_render(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 200, response.text
    assert "app-sidebar" in response.text
    assert 'name="whitelist_mode"' not in response.text
    assert ">Legacy (existing behaviour)<" not in response.text


def test_scoped_system_save_preserves_access_and_api(client: TestClient) -> None:
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE app_settings SET ai_api_enabled=1,ai_api_default_requests_per_day=1234,ip_allowlist=?",
            ("127.0.0.1",),
        )
        conn.commit()
    response = client.post(
        "/admin/system/update",
        data={"section": "system", "concurrent_downloads": "3"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    values = web.get_global_settings()
    assert values["ai_api_enabled"] == 1
    assert values["ai_api_default_requests_per_day"] == 1234
    assert values["ip_allowlist"] == "127.0.0.1"


def test_setup_dismiss_resume_and_finish(client: TestClient) -> None:
    assert web.get_global_settings()["onboarding_status"] == "not_started"
    client.post("/admin/setup", data={"action": "dismiss"})
    assert web.get_global_settings()["onboarding_status"] == "dismissed"
    assert client.get("/admin/setup").status_code == 200
    client.post("/admin/setup", data={"step": "1", "app_external_url": "http://podcast.local:8000"})
    assert web.get_global_settings()["app_external_url"] != "http://podcast.local:8000"
    client.post("/admin/setup", data={"step": "4", "remove_ads": "true"})
    assert "Review changes" in client.get("/admin/setup?step=5").text
    client.post("/admin/setup", data={"action": "finish"})
    assert web.get_global_settings()["onboarding_status"] == "completed"
    assert web.get_global_settings()["app_external_url"] == "http://podcast.local:8000"
    assert web.get_global_settings()["default_remove_intros"] == 0


def test_upload_artwork_validates_and_serves_encoded_raster(client: TestClient) -> None:
    image = BytesIO()
    Image.new("RGB", (128, 128), "red").save(image, "PNG")
    response = client.post(
        "/admin/unified-feed/update",
        data={"unified_feed_title": "Mine", "artwork_source": "upload"},
        files={"artwork_upload": ("image.png", image.getvalue(), "image/png")},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "error=" not in response.headers["location"]
    values = web.get_global_settings()
    filename = values["unified_feed_artwork_upload"]
    assert values["unified_feed_artwork_source"] == "upload"
    assert client.get("/artwork/unified/" + filename).headers["content-type"] == "image/jpeg"
    response = client.post(
        "/admin/unified-feed/update",
        data={"unified_feed_title": "Wrong", "artwork_source": "upload"},
        files={"artwork_upload": ("image.svg", b"<svg/>", "image/svg+xml")},
        follow_redirects=False,
    )
    assert "error=" in response.headers["location"]
    assert web.get_global_settings()["unified_feed_title"] == "Mine"


def test_users_and_legacy_links_converge(client: TestClient) -> None:
    assert (
        client.get("/admin/feed-access", follow_redirects=False).headers["location"]
        == "/admin/users#feed-tokens"
    )
    assert (
        client.get("/admin/access-requests", follow_redirects=False).headers["location"]
        == "/admin/users#access-requests"
    )
    page = client.get("/admin/users").text
    assert 'name="confirm_password"' in page
    assert 'action="/admin/api-tokens"' in page
    assert 'action="/admin/api-tokens"' not in client.get("/admin/system").text


def test_optional_podcast_guidance_can_be_cleared(
    client: TestClient, settings_feed_checks: list[int]
) -> None:
    from app.core.models import SubscriptionCreate

    sub = web.sub_repo.create(
        SubscriptionCreate(feed_url="https://example.com/optional.xml"), "Optional", "optional"
    )
    response = client.post(
        f"/subscriptions/{sub.id}/settings",
        data={"remove_ads": "true", "custom_instructions": ""},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "error=" not in response.headers["location"]
    updated = web.sub_repo.get_by_id(sub.id)
    assert updated is not None
    assert updated.custom_instructions is None
    response = client.post(
        f"/subscriptions/{sub.id}/settings", data={"append_summary": "true"}, follow_redirects=False
    )
    assert response.status_code == 422
    assert settings_feed_checks == [sub.id]


def test_preview_provider_transport_failure_is_actionable(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    import app.core.speech as speech

    async def unavailable(*args: object, **kwargs: object) -> Never:
        raise httpx.ConnectError("private endpoint details")

    monkeypatch.setattr(speech, "generate_speech", unavailable)
    response = client.post("/admin/ai/voice/preview", headers={"Origin": "http://testserver"})
    assert response.status_code == 502
    assert "Check the endpoint" in response.text
    assert "private endpoint" not in response.text


def test_setup_cancel_discards_and_apply_detects_concurrent_edits(client: TestClient) -> None:
    original = web.get_global_settings()["app_external_url"]
    client.post("/admin/setup", data={"step": "1", "app_external_url": "http://draft.local"})
    client.post("/admin/setup", data={"action": "dismiss"})
    assert web.get_global_settings()["app_external_url"] == original
    client.post("/admin/setup", data={"step": "1", "app_external_url": "http://draft.local"})
    with get_db_connection() as conn:
        conn.execute("UPDATE app_settings SET app_external_url='http://changed.local' WHERE id=1")
        conn.commit()
    result = client.post("/admin/setup", data={"action": "finish"})
    assert result.status_code == 400
    assert "changed elsewhere" in result.text
    assert web.get_global_settings()["app_external_url"] == "http://changed.local"


def test_setup_error_retains_values_and_ai_can_be_skipped(client: TestClient) -> None:
    result = client.post(
        "/admin/setup",
        data={"step": "2", "provider": "custom", "model": "my-model", "base_url": "invalid"},
    )
    assert result.status_code == 400
    assert 'value="my-model"' in result.text
    result = client.post(
        "/admin/setup", data={"step": "2", "action": "skip"}, follow_redirects=False
    )
    assert result.headers["location"].endswith("step=3")
    assert "Transcription" in client.get("/admin/setup?step=3").text
    client.post("/admin/setup", data={"step": "3"})
    client.post("/admin/setup", data={"step": "4", "retention": "standard"})
    client.post("/admin/setup", data={"action": "finish"})
    assert web.get_global_settings()["stt_model"] == "openai/whisper-large-v3-turbo"
    assert web.get_global_settings()["default_retention_limit"] == 1


def test_speech_defaults_disabled_controls_preserve_intent(client: TestClient) -> None:
    import re

    values = web.get_global_settings()
    assert values["default_watermark_artwork"] == 1
    assert values["cut_tone_enabled"] == 1
    assert (
        values["default_ai_rewrite_description"]
        == values["default_ai_audio_summary"]
        == values["default_append_title_intro"]
        == 0
    )
    with get_db_connection() as conn:
        conn.execute("UPDATE app_settings SET default_ai_audio_summary=1 WHERE id=1")
        conn.commit()
    page = client.get("/admin/global-subscription-settings").text
    summary = re.search(r'<input[^>]*name="default_ai_audio_summary"[^>]*>', page)
    assert summary is not None
    assert "disabled" in summary.group()
    client.post("/admin/global-subscription-settings/update", data={"cut_tone_enabled": "true"})
    assert web.get_global_settings()["default_ai_audio_summary"] == 1
    init_db()
    assert (
        web.get_global_settings()["default_watermark_artwork"] == 0
    )  # saved preference survives restart


def test_speech_catalog_failure_does_not_expose_endpoint_details(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import speech_catalog

    async def fail(*args: object) -> Never:
        raise RuntimeError("secret-token-in-url")

    monkeypatch.setattr(speech_catalog, "refresh_catalog", fail)
    response = client.post(
        "/admin/ai/voice/catalog",
        data={"provider": "openai"},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 502
    assert "secret-token" not in response.text


def test_unsaved_voice_preview_uses_draft_without_saving(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:

    from app.core import speech
    from app.core.config import settings
    from app.core.provider_settings import credential

    before = web.get_global_settings()
    seen: dict[str, object] = {}
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "environment-fixture")

    async def generate(text: str, path: str, values: dict[str, object]) -> None:
        seen.update(values)
        seen["resolved_key"] = credential("openai", values)
        seen["path"] = path
        await asyncio.to_thread(Path(path).write_bytes, b"RIFFsynthetic-preview")

    monkeypatch.setattr(speech, "generate_speech", generate)
    response = client.post(
        "/admin/ai/voice/preview",
        data={
            "tts_provider": "openai",
            "tts_model": "draft-model",
            "tts_voice": "draft-voice",
            "speech_credential": "draft-fixture",
            "tts_base_url": "",
        },
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 200
    assert seen["tts_model"] == "draft-model"
    assert seen["tts_voice"] == "draft-voice"
    assert seen["resolved_key"] == "environment-fixture"
    assert web.get_global_settings() == before
    assert isinstance(seen["path"], str)
    assert not Path(seen["path"]).exists()
    assert b"fixture" not in response.content
    assert (
        client.post(
            "/admin/ai/voice/preview", headers={"Origin": "https://evil.invalid"}
        ).status_code
        == 403
    )


def test_remove_only_selected_credential_with_environment_precedence(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "environment-fixture")
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE app_settings SET openai_api_key='saved-fixture',gemini_api_key='keep-fixture',tts_provider='openai' WHERE id=1"
        )
        conn.commit()
    response = client.delete(
        "/admin/ai/credentials/openai", headers={"Origin": "http://testserver"}
    )
    assert response.status_code == 200
    assert "environment credential remains active" in response.text
    assert "Voice" in response.text
    assert "fixture" not in response.text
    values = web.get_global_settings()
    assert values["openai_api_key"] is None
    assert values["gemini_api_key"] == "keep-fixture"
    assert (
        client.delete(
            "/admin/ai/credentials/gemini", headers={"Origin": "https://evil.invalid"}
        ).status_code
        == 403
    )
    assert web.get_global_settings()["gemini_api_key"] == "keep-fixture"


def test_voice_actions_require_admin(client: TestClient) -> None:
    from fastapi import HTTPException

    from app.web.auth import require_admin

    def denied() -> Never:
        raise HTTPException(403, "Administrator required")

    assert isinstance(client.app, FastAPI)
    client.app.dependency_overrides[require_admin] = denied
    assert client.post("/admin/ai/voice/preview").status_code == 403
    assert client.delete("/admin/ai/credentials/openai").status_code == 403


def test_voice_catalog_refresh_preserves_manual_selection_in_browser(client: TestClient) -> None:
    import json
    import subprocess

    with get_db_connection() as conn:
        conn.execute(
            "UPDATE app_settings SET tts_provider='openai',tts_model='manual-model',tts_voice='manual-voice',openai_api_key='fixture' WHERE id=1"
        )
        conn.commit()
    html = client.get("/admin/ai/voice").text
    script = r"""
const {JSDOM}=require('jsdom'),fs=require('node:fs'),assert=require('node:assert/strict');
const html=JSON.parse(fs.readFileSync(0,'utf8'));
const dom=new JSDOM(html,{url:'http://testserver/admin/ai/voice',runScripts:'outside-only'}),w=dom.window;
w.matchMedia=()=>({addEventListener(){}});
w.fetch=async()=>Response.json({models:['discovered-model'],voices:['discovered-voice'],note:'Fixture'});
w.eval(fs.readFileSync('app/web/static/js/v2.js','utf8'));
(async()=>{
 for(const type of ['models','voices']){
  w.document.querySelector(`[data-refresh-speech=${type}]`).click();
  await new Promise(resolve=>setImmediate(resolve));
 }
 assert.equal(w.document.getElementById('speech-model').value,'manual-model');
 assert.equal(w.document.getElementById('speech-voice').value,'manual-voice');
 assert.equal(w.document.getElementById('speech-model-picker').value,'__manual__');
 assert.equal(w.document.getElementById('preview-speech').disabled,false);
 w.fetch=async()=>Response.json({detail:'Discovery unavailable'},{status:503});
 w.document.querySelector('[data-refresh-speech=models]').click();
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(w.document.getElementById('speech-catalog-status').textContent,'Discovery unavailable');
 assert.equal(w.document.getElementById('speech-model').value,'manual-model');
 dom.window.close();
})().catch(error=>{console.error(error);process.exitCode=1;dom.window.close();});
"""
    result = subprocess.run(
        ["node", "--input-type=commonjs", "-e", script],
        input=json.dumps(html),
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr


def test_podcast_tabs_preserve_drafts_inheritance_and_form_membership(client: TestClient) -> None:
    import json
    import subprocess

    with get_db_connection() as conn:
        sid = conn.execute(
            "INSERT INTO subscriptions(feed_url,title,slug) VALUES('https://example.test/feed','Tabs fixture','tabs-fixture')"
        ).lastrowid
        conn.commit()
    response = client.get(f"/subscriptions/{sid}")
    assert response.status_code == 200
    script = r"""
const {JSDOM}=require('jsdom'),fs=require('node:fs'),assert=require('node:assert/strict');
const html=JSON.parse(fs.readFileSync(0,'utf8'));
const dom=new JSDOM(html,{runScripts:'outside-only',url:'http://localhost/'}),w=dom.window,d=w.document;
const media={matches:false,addEventListener:(name,fn)=>media.change=fn};w.matchMedia=()=>media;
w.eval(fs.readFileSync('app/web/static/js/settings-inheritance.js','utf8'));
w.eval(fs.readFileSync('app/web/static/js/podcast-settings.js','utf8'));
const form=d.getElementById('podcast-settings-form'),bar=d.querySelector('.podcast-save-bar');
assert.equal(bar.hidden,false);assert.equal(bar.querySelector('button').disabled,true);
const guidance=form.elements.namedItem('custom_instructions'),initialGuidance=guidance.value;
guidance.value='Identify sponsorship reads';guidance.dispatchEvent(new w.Event('input',{bubbles:true}));
assert.equal(bar.hidden,false);assert.equal(bar.querySelector('button').disabled,false);
guidance.value=initialGuidance;guidance.dispatchEvent(new w.Event('input',{bubbles:true}));
assert.equal(bar.hidden,false);assert.equal(bar.querySelector('button').disabled,true);
assert.equal(d.querySelectorAll('.podcast-setting-group:not([open])').length,0);
d.querySelector('[data-group="3"] > summary').click();assert.equal(d.querySelector('[data-group="3"]').open,true);
assert.equal(d.querySelector('[data-preview-operation="archive"]').closest('[data-panel]').dataset.panel,'manage');
assert.equal(d.querySelectorAll('.podcast-setting-group details').length,0);
const ads=form.elements.namedItem('remove_ads'),inherit=form.elements.namedItem('inherit_content_removal');
inherit.checked=true;inherit.dispatchEvent(new w.Event('change',{bubbles:true}));
assert.equal(ads.disabled,true);
assert.equal(form.elements.namedItem('minimum_retained_seconds'),null);
inherit.checked=false;inherit.dispatchEvent(new w.Event('change',{bubbles:true}));
assert.equal(ads.disabled,false);assert.equal(d.querySelector('[data-group="0"] [data-override-fields]').hidden,false);
ads.checked=!ads.checked;ads.dispatchEvent(new w.Event('change',{bubbles:true}));const draft=ads.checked;
assert.equal(bar.hidden,false);
d.querySelector('[data-tab="downloads"]').click();assert.equal(d.getElementById('settings-panel-processing').hidden,true);
d.querySelector('[data-tab="processing"]').click();assert.equal(ads.checked,draft);
assert.equal(form.elements.namedItem('custom_instructions').form,form);
assert.equal(form.elements.namedItem('keep_whole_show').form,form);
assert.equal(form.elements.namedItem('owner_user_id'),null);
assert.equal(new w.FormData(form).get('timeline_settings_present'),'true');
media.matches=true;media.change();
assert.equal(d.getElementById('settings-panel-downloads').hidden,false);
assert.equal(d.querySelectorAll('.podcast-setting-group[open]').length,0);
const groups=d.querySelectorAll('.podcast-setting-group');groups[0].open=true;groups[0].dispatchEvent(new w.Event('toggle'));groups[1].open=true;groups[1].dispatchEvent(new w.Event('toggle'));assert.equal(groups[0].open,false);
assert.equal(ads.checked,draft);
media.matches=false;media.change();
d.querySelector('[data-tab="processing"]').dispatchEvent(new w.KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}));
assert.equal(d.querySelector('[data-tab="downloads"]').getAttribute('aria-selected'),'true');
w.close();
"""
    result = subprocess.run(
        ["node", "--input-type=commonjs", "-e", script],
        input=json.dumps(response.text),
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
