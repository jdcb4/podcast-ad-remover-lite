import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.core import timeline
from app.core.processing_contracts import Cut
from app.infra.database import get_db_connection, init_db
from app.infra.repository import JobRepository, SubscriptionRepository


def test_rules_page_preview_and_save_are_separate_from_opt_in(timeline_client: TestClient) -> None:
    page = timeline_client.get("/admin/prompts")
    assert page.status_code == 200
    assert "Saved legacy {targets} {custom_instr}" not in page.text
    assert "test-secret-must-not-render" not in page.text
    for label in timeline.DEFINITIONS:
        assert f'name="definition_{label}"' in page.text
    data = {
        "definition_Outro": "Only generic closing housekeeping.",
        "timeline_output_mode": "strict",
        "preview_subscription_id": "1",
    }
    preview = timeline_client.post("/admin/prompts/timeline/preview", data=data)
    assert preview.status_code == 200
    assert "Preserve musical demonstrations" in preview.json()["system_prompt"]
    assert "Only generic closing housekeeping." in preview.json()["system_prompt"]
    assert "test-secret-must-not-render" not in preview.text
    with get_db_connection() as conn:
        assert conn.execute("SELECT timeline_definitions FROM app_settings").fetchone()[0] is None
    result = timeline_client.post("/admin/prompts/timeline", data=data)
    assert result.status_code == 200
    with get_db_connection() as conn:
        saved = dict(conn.execute("SELECT * FROM app_settings").fetchone())
        assert saved["default_processing_workflow"] == "complete_timeline"
        assert saved["whitelist_mode"] == 1
        assert saved["ad_prompt_base"] == "Saved legacy {targets} {custom_instr}"
        assert json.loads(saved["timeline_definitions"]) == {
            "Outro": "Only generic closing housekeeping."
        }
        assert saved["timeline_output_mode"] == "strict"
    saved_sub = SubscriptionRepository().get_by_id(1)
    assert saved_sub is not None
    assert saved_sub.processing_workflow == "complete_timeline"


def test_default_reset_is_scoped_and_invalid_output_mode_does_not_write(
    timeline_client: TestClient,
) -> None:
    timeline_client.post(
        "/admin/prompts/timeline",
        data={"definition_Intro": "Opening housekeeping only.", "definition_Ad": "Paid messages."},
    )
    assert (
        timeline_client.post(
            "/admin/prompts/timeline", data={"definition_Intro": "", "definition_Ad": "x" * 10001}
        ).status_code
        == 400
    )
    timeline_client.post("/admin/prompts/timeline", data={"definition_Intro": ""})
    with get_db_connection() as conn:
        assert json.loads(
            conn.execute("SELECT timeline_definitions FROM app_settings").fetchone()[0]
        ) == {"Ad": "Paid messages."}


def test_podcast_opt_in_zero_threshold_and_existing_queued_job_are_preserved(
    timeline_client: TestClient,
) -> None:
    jobs = JobRepository()
    jobs.enqueue(1)
    data = {
        "timeline_settings_present": "true",
        "processing_workflow": "complete_timeline",
        "remove_ads": "true",
        "remove_intros": "true",
        "remove_outros": "true",
        "minimum_retained_seconds": "10",
        "custom_instructions": "Preserve musical demonstrations",
    }
    result = timeline_client.post("/subscriptions/1/settings", data=data, follow_redirects=False)
    assert result.status_code == 303
    sub = SubscriptionRepository().get_by_id(1)
    assert sub is not None
    assert sub.processing_workflow == "complete_timeline"
    assert not sub.inherit_processing_workflow
    assert sub.minimum_retained_seconds == 10
    assert not sub.remove_non_editorial_non_speech
    with get_db_connection() as conn:
        assert (
            json.loads(conn.execute("SELECT processing_snapshot FROM jobs").fetchone()[0])[
                "workflow"
            ]
            == "complete_timeline"
        )
    assert timeline_client.get("/subscriptions/1").status_code == 200
    # An older form omits new fields and must not reset them.
    assert (
        timeline_client.post(
            "/subscriptions/1/settings",
            data={"remove_ads": "true", "custom_instructions": "Preserve musical demonstrations"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    after = SubscriptionRepository().get_by_id(1)
    assert after is not None
    assert after.processing_workflow == "complete_timeline"
    assert after.minimum_retained_seconds == 10


def test_global_default_does_not_convert_existing_podcasts_and_old_form_preserves_it(
    timeline_client: TestClient,
) -> None:
    result = timeline_client.post(
        "/admin/global-subscription-settings/update",
        data={
            "default_processing_workflow": "complete_timeline",
            "timeline_settings_present": "true",
            "default_minimum_retained_seconds": "10",
            "whitelist_mode": "true",
        },
        follow_redirects=False,
    )
    assert result.status_code == 303
    saved_sub = SubscriptionRepository().get_by_id(1)
    assert saved_sub is not None
    assert saved_sub.processing_workflow == "complete_timeline"
    assert timeline_client.get("/admin/global-subscription-settings").status_code == 200
    result = timeline_client.post(
        "/admin/global-subscription-settings/update",
        data={"default_remove_ads": "true", "whitelist_mode": "true"},
        follow_redirects=False,
    )
    assert result.status_code == 303
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT default_processing_workflow,default_minimum_retained_seconds,whitelist_mode FROM app_settings"
        ).fetchone()
        assert tuple(row) == ("complete_timeline", 10, 0)


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "601"])
def test_invalid_thresholds_are_rejected_without_changes(
    timeline_client: TestClient, value: str
) -> None:
    result = timeline_client.post(
        "/admin/global-subscription-settings/update",
        data={"default_minimum_retained_seconds": value},
    )
    assert result.status_code == 400
    with get_db_connection() as conn:
        assert (
            conn.execute("SELECT default_minimum_retained_seconds FROM app_settings").fetchone()[0]
            == 10
        )


def test_prompt_endpoints_require_admin(
    timeline_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    with get_db_connection() as conn:
        conn.execute("UPDATE app_settings SET auth_enabled=1")
        conn.commit()
    monkeypatch.setattr(
        "app.web.auth.get_current_user", Mock(return_value=SimpleNamespace(id=99, is_admin=False))
    )
    for path in ("/admin/prompts/timeline", "/admin/prompts/timeline/preview"):
        assert timeline_client.post(path, data={}).status_code == 403


def test_report_escapes_model_text_and_keeps_extra_cuts_distinct() -> None:
    from app.core.models import Episode
    from app.core.reports import render_ad_report

    rows: list[Cut] = [
        {
            "first_id": 1,
            "last_id": 1,
            "start": 0,
            "end": 5,
            "label": "Ad",
            "reason": "<script>bad()</script>",
        },
        {
            "first_id": 2,
            "last_id": 2,
            "start": 5,
            "end": 8,
            "label": "Content",
            "reason": "Substantive",
        },
        {
            "first_id": 3,
            "last_id": 3,
            "start": 8,
            "end": 12,
            "label": "Ad",
            "reason": "Advertisement",
        },
    ]
    policy = timeline.apply_preferences(rows, {"remove_ads": True})
    analysis = {
        "segments": rows,
        "timeline": [{"text": '<img onerror="bad()">'}] * 3,
        "summary": "<script>summary()</script>",
        "provider": "custom",
        "model": "fixture",
    }
    page = render_ad_report(
        Episode(
            id=1,
            title="<unsafe>",
            guid="guid",
            subscription_id=1,
            original_url="https://example.org/a",
            status="completed",
        ),
        policy["segments"],
        analysis=analysis,
        edit_policy=policy,
    )
    assert "<script>" not in page
    assert "<img onerror=" not in page
    assert "&lt;script&gt;" in page
    assert "Extra cuts from the short-island rule: 3s" in page
    assert "5–8s" in page
    assert "Content" in page
    assert "short_island" in page


def test_saved_report_rounds_display_only(
    timeline_client: TestClient, isolated_data_dir: Path
) -> None:
    end = 103.69999999761582
    segments: list[Cut] = [
        {
            "start": 0,
            "end": end,
            "label": "Ad",
            "reason": "Ad",
            "first_id": 1,
            "last_id": 1,
            "text": "Keep 1.234 intact",
        }
    ]
    archive = isolated_data_dir / "report.html"
    archive.write_text(f"<strong>0.0s - {end}s</strong>", encoding="utf8")
    data = isolated_data_dir / "report.json"
    saved = json.dumps(
        {
            "episode_id": 1,
            "workflow": "complete_timeline",
            "segments": segments,
            "analysis": {
                "segments": segments,
                "timeline": [{"text": "Keep 1.234 intact"}],
                "normalization_notes": [{"boundary": 12.367, "reason": "<note>"}],
            },
            "edit_policy": timeline.apply_preferences(segments, {"remove_ads": True}),
        }
    )
    data.write_text(saved, encoding="utf8")
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE episodes SET report_path=?,ad_report_path=? WHERE id=1",
            (str(archive), str(data)),
        )
        conn.commit()
    page = timeline_client.get("/artifacts/report/1")
    assert page.status_code == 200
    assert "0s – 103.7s" in page.text
    assert "0–103.7s" in page.text
    assert "boundary: 12.4s" in page.text
    assert "&lt;note&gt;" in page.text
    assert "Keep 1.234 intact" in page.text
    assert str(end) not in page.text
    assert data.read_text(encoding="utf8") == saved
    assert str(end) in archive.read_text(encoding="utf8")
    data.write_text("{}", encoding="utf8")
    assert timeline_client.get("/artifacts/report/1").content == archive.read_bytes()


@pytest.mark.asyncio
async def test_api_new_fields_preserve_omitted_or_null_options_and_accept_zero(
    isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import BackgroundTasks

    from app.api.v2 import router as api
    from app.api.v2.schemas import ActionResponse, ApiPrincipal, SubscriptionSettingsUpdate
    from app.core.models import SubscriptionCreate

    init_db()
    repo = SubscriptionRepository()
    sub = repo.create(SubscriptionCreate(feed_url="https://example.com/feed"), "Show", "show")
    monkeypatch.setattr(api, "_processor", lambda: SimpleNamespace())

    async def update(**fields: object) -> ActionResponse:
        return await api.update_subscription_settings(
            sub.id,
            SubscriptionSettingsUpdate.model_validate(fields),
            BackgroundTasks(),
            ApiPrincipal(
                token_id=1,
                name="test",
                token_prefix="test",
                scopes={"write"},
                is_admin=True,
                user_id=1,
            ),
        )

    await update(minimum_retained_seconds=None, processing_workflow=None)
    same = repo.get_by_id(sub.id)
    assert same is not None
    assert same.inherit_content_removal
    assert same.inherit_processing_workflow
    await update(
        processing_workflow="complete_timeline",
        minimum_retained_seconds=10,
        remove_editorial_non_speech=False,
    )
    changed = repo.get_by_id(sub.id)
    assert changed is not None
    assert changed.processing_workflow == "complete_timeline"
    assert not changed.inherit_processing_workflow
    assert changed.minimum_retained_seconds == 10
    assert not changed.inherit_content_removal
    await update(remove_ads=False)
    updated = repo.get_by_id(sub.id)
    assert updated is not None
    assert updated.minimum_retained_seconds == 10
