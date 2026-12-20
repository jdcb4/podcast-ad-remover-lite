"""Offline migration and restore rehearsal. Only synthetic data in a private temporary directory."""

import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "c90a97c26feb06bd6bd4afdfbd39db4f0ac59886"
SETUP = """
from app.infra.database import init_db, get_db_connection
init_db()
with get_db_connection() as db:
    db.execute("UPDATE app_settings SET active_ai_provider='custom', custom_llm_model='existing', app_external_url='https://feeds.example.org'")
    db.execute("INSERT INTO subscriptions(id,feed_url,title,slug) VALUES(90,'https://example.org/feed','Show','show')")
    db.execute("INSERT INTO episodes(id,subscription_id,guid,title,original_url,status) VALUES(90,90,'stable-guid','Episode','https://example.org/source','completed')")
    db.execute("INSERT INTO feed_tokens(user_id,token_hash) VALUES(NULL,'global-fixture')")
    db.execute("INSERT INTO users(id,username,password_hash) VALUES(98,'old-account','fixture')")
    db.execute("INSERT INTO feed_tokens(user_id,token_hash) VALUES(98,'old-fixture')")
    db.execute("INSERT INTO api_tokens(user_id,token_hash,token_prefix,name,scopes) VALUES(98,'api-fixture','api','api','read')")
    db.execute("UPDATE subscriptions SET owner_user_id=98 WHERE id=90")
    db.commit()
    db.execute("PRAGMA foreign_keys=OFF")
    db.execute("DELETE FROM users WHERE id=98")
    db.commit()
"""
CHECK = """
from app.infra.database import init_db, get_db_connection
init_db()
with get_db_connection() as db:
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert tuple(db.execute("SELECT active_ai_provider,custom_llm_model,app_external_url FROM app_settings").fetchone()) == ('custom','existing','https://feeds.example.org')
    assert tuple(db.execute("SELECT slug,guid,status FROM subscriptions s JOIN episodes e ON e.subscription_id=s.id WHERE e.id=90").fetchone()) == ('show','stable-guid','completed')
"""
UPGRADE = """
    assert db.execute("SELECT allow_access_requests FROM app_settings").fetchone()[0] == 1
    assert tuple(db.execute("SELECT owner_user_id,network_trusted FROM subscriptions WHERE id=90").fetchone()) == (None,0)
    assert db.execute("SELECT revoked_at FROM feed_tokens WHERE token_hash='old-fixture'").fetchone()[0]
    assert db.execute("SELECT revoked_at FROM api_tokens WHERE token_hash='api-fixture'").fetchone()[0]
    assert db.execute("SELECT revoked_at FROM feed_tokens WHERE token_hash='global-fixture'").fetchone()[0] is None
    assert tuple(db.execute("SELECT stt_provider,stt_model,stt_route FROM app_settings").fetchone()) == ('openrouter','openai/whisper-large-v3-turbo','deepinfra')
"""
RESTORE = """
    assert 'allow_access_requests' not in [r[1] for r in db.execute('pragma table_info(app_settings)')]
    assert db.execute("SELECT owner_user_id FROM subscriptions WHERE id=90").fetchone()[0] == 98
    assert db.execute("SELECT revoked_at FROM feed_tokens WHERE token_hash='old-fixture'").fetchone()[0] is None
    assert 'stt_route' not in [r[1] for r in db.execute('pragma table_info(app_settings)')]
"""


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="lite-rehearsal-") as tmp:
        workspace = Path(tmp)
        archive = workspace / "original.zip"
        subprocess.run(
            ["git", "archive", "--format=zip", "-o", str(archive), BASELINE, "app"],
            cwd=ROOT,
            check=True,
        )
        original = workspace / "original"
        with zipfile.ZipFile(archive) as source:
            source.extractall(original)
        data = workspace / "fixture"
        restored = workspace / "restored"

        def run(code: str, checkout: Path, directory: Path) -> None:
            env = dict(
                os.environ,
                DATA_DIR=str(directory),
                PROCESSOR_ENABLED="false",
                MEDIA_DIR=str(workspace / "media"),
                PYTHONPATH=str(checkout),
            )
            subprocess.run([sys.executable, "-c", code], cwd=checkout, env=env, check=True)

        run(SETUP, original, data)
        run(CHECK + UPGRADE, ROOT, data)
        run(CHECK + UPGRADE, ROOT, data)
        (snapshot,) = (data / "backups").glob("podcasts-before-migration-*.db")
        (restored / "db").mkdir(parents=True)
        (restored / "db" / "podcasts.db").write_bytes(snapshot.read_bytes())
        run(CHECK + RESTORE, original, restored)
        print("PASS: 2.1.1 to Lite, repeat startup and 2.1.1 snapshot restore")


if __name__ == "__main__":
    main()
