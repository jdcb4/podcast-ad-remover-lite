from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from app.core.models import User
from app.infra.database import get_db_connection, init_db
from app.web.auth_utils import hash_password, verify_password
from app.web.router import router
from app.web.users import approve_access_request


def test_access_request_submission_hashes_requested_password(isolated_data_dir: Path) -> None:
    init_db()
    server = FastAPI()
    server.add_middleware(SessionMiddleware, secret_key="fixture")
    server.include_router(router)
    with get_db_connection() as conn:
        conn.execute("UPDATE app_settings SET allow_access_requests=1 WHERE id=1")
        conn.commit()
    with TestClient(server) as client:
        form = client.get("/request-access")
        assert 'name="password"' in form.text
        assert 'name="confirm_password"' in form.text
        payload = {
            "username": "newuser",
            "password": "fixture-password",
            "confirm_password": "fixture-password",
        }
        result = client.post("/submit-access-request", data=payload)
        assert result.status_code == 200
        assert payload["password"] not in result.text
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT id,password_hash FROM access_requests WHERE username='newuser'"
            ).fetchone()
        assert row is not None
        assert verify_password(payload["password"], row["password_hash"])
        page = client.get("/admin/users")
        assert page.status_code == 200
        assert "newuser" in page.text
        assert row["password_hash"] not in page.text
        assert "Temporary Password" not in page.text
        path = f"/admin/access-requests/{row['id']}"
        client.post(path + "/deny", follow_redirects=False)
        client.post(path + "/username", data={"username": "changed"}, follow_redirects=False)
        client.post(path + "/approve", follow_redirects=False)
        with get_db_connection() as conn:
            reviewed = conn.execute(
                "SELECT username,status FROM access_requests WHERE id=?", (row["id"],)
            ).fetchone()
            assert tuple(reviewed) == ("newuser", "denied")
            assert (
                conn.execute(
                    "SELECT COUNT(*) FROM users WHERE username IN ('newuser','changed')"
                ).fetchone()[0]
                == 0
            )


@pytest.mark.asyncio
async def test_approving_access_request_uses_stored_password_hash(isolated_data_dir: Path) -> None:
    init_db()
    chosen_hash = hash_password("chosen-password")

    with get_db_connection() as conn:
        request_id = conn.execute(
            """
            INSERT INTO access_requests (username, email, reason, password_hash, ip_address)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("newuser", "newuser@example.com", "testing", chosen_hash, "127.0.0.1"),
        ).lastrowid
        conn.commit()

    assert request_id is not None
    response = await approve_access_request(
        request_id=request_id,
        admin_user=User(id=1, username="admin", password_hash="", is_admin=True),
    )

    with get_db_connection() as conn:
        user = conn.execute(
            "SELECT username, password_hash FROM users WHERE username = ?", ("newuser",)
        ).fetchone()
        access_request = conn.execute(
            "SELECT status FROM access_requests WHERE id = ?", (request_id,)
        ).fetchone()

    assert response.status_code == 303
    assert "approved=newuser" in response.headers["location"]
    assert user["username"] == "newuser"
    assert user["password_hash"] == chosen_hash
    assert verify_password("chosen-password", user["password_hash"]) is True
    assert access_request["status"] == "approved"


@pytest.mark.asyncio
async def test_legacy_access_request_without_password_hash_is_not_approved(
    isolated_data_dir: Path,
) -> None:
    init_db()

    with get_db_connection() as conn:
        request_id = conn.execute(
            """
            INSERT INTO access_requests (username, email, reason, ip_address)
            VALUES (?, ?, ?, ?)
            """,
            ("legacyuser", "legacy@example.com", "old request", "127.0.0.1"),
        ).lastrowid
        conn.commit()

    assert request_id is not None
    response = await approve_access_request(
        request_id=request_id,
        admin_user=User(id=1, username="admin", password_hash="", is_admin=True),
    )

    with get_db_connection() as conn:
        user = conn.execute("SELECT id FROM users WHERE username = ?", ("legacyuser",)).fetchone()
        access_request = conn.execute(
            "SELECT status FROM access_requests WHERE id = ?", (request_id,)
        ).fetchone()

    assert response.status_code == 303
    assert "password+capture" in response.headers["location"]
    assert user is None
    assert access_request["status"] == "pending"
