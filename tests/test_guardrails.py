"""Exercise transactional writes and unavailable settings on real temporary SQLite."""

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.infra.database import get_db_connection, init_db
from app.infra.repository import EpisodeRepository
from app.main import app


def test_manual_queue_is_atomic_and_idempotent(isolated_data_dir: Path) -> None:
    init_db()
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO subscriptions(id,feed_url,title,slug) VALUES(1,'https://example.org/fixture','Show','show')"
        )
        conn.execute(
            "INSERT INTO episodes(id,subscription_id,guid,title,original_url,status) VALUES(1,1,'guid','title','https://example.org/audio','ignored')"
        )
        conn.execute(
            "CREATE TRIGGER fixture_failure BEFORE INSERT ON jobs BEGIN SELECT RAISE(ABORT, 'job failed'); END"
        )
        conn.commit()
    repo = EpisodeRepository()
    with pytest.raises(sqlite3.IntegrityError, match="job failed"):
        repo.queue_manual(1)
    with get_db_connection() as conn:
        assert tuple(conn.execute("SELECT is_manual_download,status FROM episodes").fetchone()) == (
            0,
            "ignored",
        )
        conn.execute("DROP TRIGGER fixture_failure")
        conn.commit()
    assert repo.queue_manual(1)
    assert repo.queue_manual(1)
    with get_db_connection() as conn:
        assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
        assert tuple(conn.execute("SELECT is_manual_download,status FROM episodes").fetchone()) == (
            1,
            "pending",
        )
        conn.execute("UPDATE episodes SET status='rate_limited'")
        conn.execute("UPDATE jobs SET status='rate_limited',next_run_at='2099-01-01 00:00:00'")
        conn.commit()
    assert repo.queue_manual(1)
    with get_db_connection() as conn:
        assert tuple(conn.execute("SELECT status,next_run_at FROM jobs").fetchone()) == (
            "rate_limited",
            "2099-01-01 00:00:00",
        )
        conn.execute("UPDATE episodes SET status='processing'")
        conn.commit()
    assert not repo.queue_manual(1)


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM app_settings",
        "UPDATE app_settings SET auth_enabled=2",
        "ALTER TABLE app_settings RENAME TO offline",
    ],
)
def test_settings_failure_blocks_requests(isolated_data_dir: Path, statement: str) -> None:
    init_db()
    with get_db_connection() as conn:
        conn.execute(statement)
        conn.commit()
    client = TestClient(app, raise_server_exceptions=False)
    for path in ["/", "/health", "/feeds/show.xml", "/audio/old.mp3", "/api/v2/health"]:
        assert client.get(path).status_code == 503


@pytest.mark.parametrize("precreated", [False, True])
def test_signup_requires_explicit_permission(isolated_data_dir: Path, precreated: bool) -> None:
    from app.core.config import settings

    if precreated:
        Path(settings.DB_PATH).touch()
    init_db()
    client = TestClient(app)
    url = "/submit-access-request"
    body = {
        "username": "tester",
        "password": "a-test-password",
        "confirm_password": "a-test-password",
    }
    assert client.get("/request-access").status_code == 404
    assert client.post(url, data=body).status_code == 404
    with get_db_connection() as conn:
        assert not conn.execute("SELECT * FROM access_requests").fetchall()
    assert (
        client.post(
            "/admin/access-requests/policy", data={"enabled": "on"}, follow_redirects=False
        ).status_code
        == 303
    )
    assert client.get("/request-access").status_code == 200
    assert client.post(url, data=body).status_code == 200
    assert client.post("/admin/access-requests/policy", follow_redirects=False).status_code == 303
    assert client.get("/request-access").status_code == 404
    with get_db_connection() as conn:
        assert conn.execute("SELECT status FROM access_requests").fetchone()[0] == "pending"


def test_network_permissions_follow_actor_and_subscription(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import settings
    from app.core.http_downloads import request_target
    from app.core.network_policy import private_access, subscription_access

    monkeypatch.setattr(settings, "ALLOW_PRIVATE_FEEDS", True)
    private_url = "http://127.0.0.1/feed"
    with (
        private_access(False),
        subscription_access(True),
        pytest.raises(ValueError, match="non-public"),
    ):
        request_target(private_url)
    with private_access(True):
        assert request_target(private_url)[0] == private_url
        with subscription_access(False), pytest.raises(ValueError, match="non-public"):
            request_target(private_url)
    with subscription_access(True):
        assert request_target(private_url)[0] == private_url
    with pytest.raises(ValueError, match="non-public"):
        request_target(private_url)
    monkeypatch.setattr(settings, "ALLOW_PRIVATE_FEEDS", False)
    with (
        private_access(True),
        subscription_access(True),
        pytest.raises(ValueError, match="non-public"),
    ):
        request_target(private_url)


def test_network_grant_requires_admin(
    isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import settings
    from app.infra.repository import SubscriptionRepository

    monkeypatch.setattr(settings, "ALLOW_PRIVATE_FEEDS", True)
    init_db()
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO subscriptions(id,feed_url,title,slug) VALUES(1,'https://example.org/fixture','Show','show')"
        )
        conn.commit()
    client = TestClient(app)
    url = "/subscriptions/1/network"
    repo = SubscriptionRepository()
    sub = repo.get_by_id(1)
    assert sub is not None
    assert not sub.network_trusted
    assert client.post(url, data={"trusted": "on"}, follow_redirects=False).status_code == 303
    sub = repo.get_by_id(1)
    assert sub is not None
    assert sub.network_trusted
    with get_db_connection() as conn:
        conn.execute("UPDATE app_settings SET auth_enabled=1")
        conn.commit()
    assert client.post(url, follow_redirects=False).status_code == 302
    sub = repo.get_by_id(1)
    assert sub is not None
    assert sub.network_trusted
