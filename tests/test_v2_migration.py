import json
import sqlite3
from pathlib import Path

import pytest

from app.infra import database
from app.infra.database import get_db_connection, init_db


def old_database(monkeypatch: pytest.MonkeyPatch) -> None:
    migrations = database.FORMAL_MIGRATIONS
    with monkeypatch.context() as patch:
        patch.setattr(
            database, "FORMAL_MIGRATIONS", [m for m in migrations if m[0] != database.V2_MIGRATION]
        )
        init_db()


def test_v2_upgrade_preserves_owners_media_and_selects_single_settings(
    isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_database(monkeypatch)
    with get_db_connection() as conn:
        conn.execute("""UPDATE app_settings SET ai_model_cascade='["first", "second"]',
            gemini_api_keys='["secret-first", "secret-second"]', warning_tone_middle=1,
            unified_feed_artwork_url='https://example.com/cover.jpg' """)
        conn.execute(
            "INSERT INTO subscriptions(id,feed_url,slug,owner_user_id) VALUES(1,'https://example.com/feed','show',NULL)"
        )
        conn.execute(
            "INSERT INTO episodes(id,subscription_id,guid,title,original_url,status) VALUES(1,1,'guid','Queued','https://example.com/audio','pending')"
        )
        conn.execute("INSERT INTO jobs(episode_id,status) VALUES(1,'queued')")
        conn.commit()
    sentinel = isolated_data_dir / "published.mp3"
    sentinel.write_bytes(b"preserved")
    init_db()
    with get_db_connection() as conn:
        values = dict(conn.execute("SELECT * FROM app_settings").fetchone())
        assert values["ai_model_cascade"] == "first"
        assert values["gemini_api_key"] == "secret-first"
        assert values["gemini_api_keys"] is None
        assert values["tts_provider"] == "unconfigured"
        assert values["cut_tone_enabled"] == 1
        assert values["onboarding_status"] == "dismissed"
        assert values["unified_feed_artwork_source"] == "url"
        assert "secret" not in values["v2_migration_report"]
        assert conn.execute("SELECT owner_user_id FROM subscriptions").fetchone()[0] is None
        snapshot = conn.execute("SELECT processing_snapshot FROM jobs").fetchone()[0]
        assert json.loads(snapshot)["workflow"] == "complete_timeline"
        assert "secret" not in snapshot
    backups = list((isolated_data_dir / "backups").glob("*.db"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert json.loads(
            conn.execute("SELECT ai_model_cascade FROM app_settings").fetchone()[0]
        ) == ["first", "second"]
    init_db()
    assert len(list((isolated_data_dir / "backups").glob("*.db"))) == 1
    assert sentinel.read_bytes() == b"preserved"


def test_fresh_database_offers_setup(isolated_data_dir: Path) -> None:
    init_db()
    with get_db_connection() as conn:
        assert (
            conn.execute("SELECT onboarding_status FROM app_settings").fetchone()[0]
            == "not_started"
        )


def test_v2_refuses_to_rewrite_leased_job(
    isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_database(monkeypatch)
    with get_db_connection() as conn:
        conn.execute("INSERT INTO jobs(episode_id,status) VALUES(123,'running')")
        conn.commit()
    with pytest.raises(RuntimeError, match="drain running jobs"):
        init_db()


@pytest.mark.parametrize("state", ["queued", "running", "retry_scheduled", "rate_limited"])
def test_access_migration_updates_only_compatible_frozen_jobs(
    isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    from app.core.processing_contracts import validate_snapshot
    from app.core.timeline import make_snapshot

    with monkeypatch.context() as patch:
        patch.setattr(
            database,
            "FORMAL_MIGRATIONS",
            [m for m in database.FORMAL_MIGRATIONS if m[0] != database.ACCESS_MIGRATION],
        )
        init_db()
    frozen = make_snapshot(
        {"remove_ads": False}, {"active_ai_provider": "openai", "openai_model": "chosen"}
    )
    frozen["prompt"] = "already frozen"
    old = {
        **frozen,
        "options": {**frozen["options"], "remove_editorial_non_speech": False},
        "migration": "v2",
    }
    changed = json.dumps(old)
    unknown = json.dumps({**old, "schema_version": 123})
    with get_db_connection() as conn:
        conn.executemany(
            "INSERT INTO jobs(episode_id,status,processing_snapshot) VALUES(?,?,?)",
            [
                (1, state, changed),
                (2, state, unknown),
                (3, state, "[invalid"),
                (4, "completed", changed),
            ],
        )
        conn.commit()
    init_db()
    with get_db_connection() as conn:
        snapshots = [
            r[0] for r in conn.execute("SELECT processing_snapshot FROM jobs ORDER BY episode_id")
        ]
    assert validate_snapshot(json.loads(snapshots[0])) == frozen
    assert snapshots[1:] == [unknown, "[invalid", changed]
