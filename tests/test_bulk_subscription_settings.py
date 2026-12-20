import hashlib
import sqlite3
import subprocess
from pathlib import Path

import pytest
from fastapi import BackgroundTasks, HTTPException
from fastapi.responses import RedirectResponse

from app.core.models import SubscriptionCreate, User
from app.infra.database import get_db_connection, init_db
from app.infra.repository import SubscriptionRepository
from app.web.library import (
    bulk_delete_subscriptions,
    bulk_update_subscription_settings,
)
from app.web.static_assets import static_asset_version


async def _bulk(
    user: User,
    ids: list[int],
    *,
    content_mode: str = "unchanged",
    remove_ads: bool = False,
    retention_mode: str = "unchanged",
    features_mode: str = "unchanged",
    watermark_artwork: bool = False,
    instructions_mode: str = "unchanged",
    custom_instructions: str = "",
    owner_mode: str = "unchanged",
    owner_user_id: str = "",
) -> RedirectResponse:
    return await bulk_update_subscription_settings(
        background_tasks=BackgroundTasks(),
        subscription_ids=ids,
        content_mode=content_mode,
        remove_ads=remove_ads,
        remove_promos=False,
        remove_intros=False,
        remove_outros=False,
        retention_mode=retention_mode,
        retention_limit=1,
        retention_days=30,
        manual_retention_days=14,
        features_mode=features_mode,
        ai_rewrite_description=False,
        ai_audio_summary=False,
        append_title_intro=False,
        watermark_artwork=watermark_artwork,
        instructions_mode=instructions_mode,
        custom_instructions=custom_instructions,
        owner_mode=owner_mode,
        owner_user_id=owner_user_id,
        user=user,
    )


def _create_user(conn: sqlite3.Connection, username: str, is_admin: bool = False) -> int:
    user_id = conn.execute(
        "INSERT INTO users (username, password_hash, is_admin) VALUES (?, 'hash', ?)",
        (username, int(is_admin)),
    ).lastrowid
    assert user_id is not None
    return user_id


@pytest.mark.asyncio
async def test_bulk_update_applies_group_modes_atomically(isolated_data_dir: Path) -> None:
    init_db()
    repo = SubscriptionRepository()
    with get_db_connection() as conn:
        owner_id = _create_user(conn, "owner")
        conn.commit()
    first = repo.create(
        SubscriptionCreate(feed_url="https://example.com/one.xml"),
        "One",
        "one",
        owner_user_id=owner_id,
    )
    second = repo.create(
        SubscriptionCreate(feed_url="https://example.com/two.xml"),
        "Two",
        "two",
        owner_user_id=owner_id,
    )

    response = await _bulk(
        User(username="test", password_hash="unused", id=owner_id, is_admin=False),
        [first.id, second.id],
        content_mode="override",
        remove_ads=True,
        retention_mode="inherit",
        features_mode="override",
        watermark_artwork=True,
        instructions_mode="override",
        custom_instructions="Remove local sponsor reads",
    )

    assert response.status_code == 303
    for subscription_id in (first.id, second.id):
        sub = repo.get_by_id(subscription_id)
        assert sub is not None
        assert sub.inherit_content_removal is False
        assert sub.remove_ads is True
        assert sub.remove_promos is False
        assert sub.inherit_retention is True
        assert sub.inherit_default_features is False
        assert sub.watermark_artwork is True
        assert sub.inherit_custom_instructions is False
        assert sub.custom_instructions == "Remove local sponsor reads"


@pytest.mark.asyncio
async def test_bulk_update_rejects_mixed_unauthorized_selection_without_changes(
    isolated_data_dir: Path,
) -> None:
    init_db()
    repo = SubscriptionRepository()
    with get_db_connection() as conn:
        first_owner = _create_user(conn, "first")
        second_owner = _create_user(conn, "second")
        conn.commit()
    first = repo.create(
        SubscriptionCreate(feed_url="https://example.com/first.xml"),
        "First",
        "first",
        owner_user_id=first_owner,
    )
    second = repo.create(
        SubscriptionCreate(feed_url="https://example.com/second.xml"),
        "Second",
        "second",
        owner_user_id=second_owner,
    )

    with pytest.raises(HTTPException) as exc:
        await _bulk(
            User(username="test", password_hash="unused", id=first_owner, is_admin=False),
            [first.id, second.id],
            content_mode="override",
            remove_ads=False,
        )

    assert exc.value.status_code == 403
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT id, inherit_content_removal FROM subscriptions ORDER BY id"
        ).fetchall()
    assert [(row["id"], row["inherit_content_removal"]) for row in rows] == [
        (first.id, 1),
        (second.id, 1),
    ]


@pytest.mark.asyncio
async def test_bulk_owner_assignment_is_admin_only_and_adds_membership(
    isolated_data_dir: Path,
) -> None:
    init_db()
    repo = SubscriptionRepository()
    with get_db_connection() as conn:
        admin_id = _create_user(conn, "admin", is_admin=True)
        owner_id = _create_user(conn, "new-owner")
        conn.commit()
    sub = repo.create(
        SubscriptionCreate(feed_url="https://example.com/admin.xml"),
        "Admin",
        "admin",
    )

    await _bulk(
        User(username="test", password_hash="unused", id=admin_id, is_admin=True),
        [sub.id],
        owner_mode="set",
        owner_user_id=str(owner_id),
    )

    updated = repo.get_by_id(sub.id)
    assert updated is not None
    assert updated.owner_user_id == owner_id
    assert repo.is_in_user_library(owner_id, sub.id) is True


def test_dashboard_contains_compact_table_and_bulk_editor() -> None:
    template = Path("app/web/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/web/static/js/bulk-subscriptions.js").read_text(encoding="utf-8")

    assert 'id="podcast-table-container"' in template
    assert 'id="bulk-settings-form"' in template
    assert 'name="subscription_ids"' in template
    assert "appConfirm" in script


@pytest.mark.asyncio
async def test_bulk_delete_requires_explicit_confirmation_before_scheduling(
    isolated_data_dir: Path,
) -> None:
    init_db()
    repo = SubscriptionRepository()
    sub = repo.create(
        SubscriptionCreate(feed_url="https://example.com/delete.xml"),
        "Delete Me",
        "delete-me",
    )
    tasks = BackgroundTasks()

    with pytest.raises(HTTPException) as exc:
        await bulk_delete_subscriptions(
            background_tasks=tasks,
            subscription_ids=[sub.id],
            delete_confirmation="",
            _admin_user=User(id=1, username="test", password_hash="unused", is_admin=True),
        )

    assert exc.value.status_code == 400
    assert repo.get_by_id(sub.id) is not None
    assert len(tasks.tasks) == 0


@pytest.mark.asyncio
async def test_bulk_delete_uses_durable_subscription_cleanup(isolated_data_dir: Path) -> None:
    init_db()
    repo = SubscriptionRepository()
    first = repo.create(
        SubscriptionCreate(feed_url="https://example.com/delete-one.xml"),
        "Delete One",
        "delete-one",
    )
    second = repo.create(
        SubscriptionCreate(feed_url="https://example.com/delete-two.xml"),
        "Delete Two",
        "delete-two",
    )
    tasks = BackgroundTasks()

    response = await bulk_delete_subscriptions(
        background_tasks=tasks,
        subscription_ids=[first.id, second.id, first.id],
        delete_confirmation="delete",
        _admin_user=User(id=1, username="test", password_hash="unused", is_admin=True),
    )

    assert response.status_code == 303
    assert len(tasks.tasks) == 1
    pending_first = repo.get_by_id(first.id)
    assert pending_first is not None
    assert pending_first.deletion_status == "pending"
    pending_second = repo.get_by_id(second.id)
    assert pending_second is not None
    assert pending_second.deletion_status == "pending"

    await tasks()

    assert repo.get_by_id(first.id) is None
    assert repo.get_by_id(second.id) is None


def test_bulk_delete_control_is_admin_only_and_warns_about_file_removal() -> None:
    template = Path("app/web/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/web/static/js/bulk-subscriptions.js").read_text(encoding="utf-8")

    assert "{% if user.is_admin %}" in template
    assert 'formaction="/subscriptions/bulk-delete"' in template
    assert 'data-bulk-action="delete"' in template
    assert "downloaded audio, processed files, transcripts, reports" in script
    assert "form.requestSubmit" not in script


def test_dashboard_scripts_use_content_derived_cache_busting() -> None:
    template = Path("app/web/templates/index.html").read_text(encoding="utf-8")
    script_path = Path("app/web/static/js/bulk-subscriptions.js")
    expected = hashlib.sha256(script_path.read_bytes()).hexdigest()[:12]

    assert static_asset_version("js/bulk-subscriptions.js") == expected
    assert (
        "/static/js/bulk-subscriptions.js?v={{ static_asset_version('js/bulk-subscriptions.js') }}"
    ) in template

    from app.web.error_handlers import templates as error_templates

    assert error_templates.env.globals["static_asset_version"] is static_asset_version


def test_bulk_delete_requires_browser_confirmation() -> None:
    script = r"""
const {JSDOM}=require('jsdom'),fs=require('node:fs'),assert=require('node:assert/strict');
const dom=new JSDOM('<form id="bulk-settings-form"><input data-delete-confirmation><button data-bulk-action="delete"></button></form><input class="podcast-bulk-checkbox" type="checkbox" value="1" checked>',{runScripts:'outside-only'});
const w=dom.window,d=w.document;
const submitted=[];
const confirmation=d.querySelector('[data-delete-confirmation]');
w.HTMLFormElement.prototype.submit=function(){submitted.push([this.getAttribute('action'),confirmation.value]);};
w.eval(fs.readFileSync('app/web/static/js/bulk-subscriptions.js','utf8'));
(async()=>{
 for (const confirmed of [false,true]){
   let asked=false;
   w.appConfirm=async (warning,options)=>{
     assert.equal(options.danger,true);
     assert.match(warning,/downloaded audio, processed files, transcripts, reports/);
     asked=true;
     return confirmed;
   };
   d.querySelector('button').click();
   await new Promise(resolve=>setImmediate(resolve));
   assert.ok(asked);
   assert.deepEqual(submitted,confirmed?[['/subscriptions/bulk-delete','delete']]:[]);
 }
 dom.window.close();
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run(["node", "-e", script], check=True, timeout=20)
