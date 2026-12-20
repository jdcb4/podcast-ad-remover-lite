import calendar
import ipaddress
import os
import socket
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import DEFAULT, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v2.router import router as ai_api_router
from app.core.config import settings
from app.infra.database import get_db_connection, init_db
from app.infra.repository import EpisodeRepository, JobRepository


def make_client() -> TestClient:
    """A bare FastAPI app mounting only the v2 API router, for v2 endpoint tests."""
    from app.web.error_handlers import configure_error_handlers

    app = FastAPI()
    configure_error_handlers(app)
    app.include_router(ai_api_router, prefix="/api/v2")
    return TestClient(app)


def enable_ai_api(
    *, per_minute: int = 60, per_day: int = 1000, unauth_per_minute: int = 10
) -> None:
    with get_db_connection() as conn:
        conn.execute(
            """
            UPDATE app_settings
            SET ai_api_enabled = 1,
                ai_api_default_requests_per_minute = ?,
                ai_api_default_requests_per_day = ?,
                ai_api_unauth_requests_per_minute = ?
            WHERE id = 1
            """,
            (per_minute, per_day, unauth_per_minute),
        )
        conn.commit()


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path))
    os.makedirs(os.path.dirname(settings.DB_PATH), exist_ok=True)
    os.makedirs(settings.PODCASTS_DIR, exist_ok=True)
    os.makedirs(settings.FEEDS_DIR, exist_ok=True)
    os.makedirs(settings.MODELS_DIR, exist_ok=True)
    return tmp_path


def assert_local_clock_skewed() -> None:
    """Guard that the ambient timezone really is far from UTC.

    Without this, a test that relies on a local/UTC divergence passes
    vacuously on a UTC host or if the timezone fixture silently no-ops.
    """
    offset = datetime.now(UTC).astimezone().utcoffset()
    assert offset is not None
    skew = abs(offset.total_seconds())
    assert skew > 3600, (
        f"local clock is only {skew:.0f}s from UTC; the non_utc_timezone fixture is not in effect"
    )


# The UTC instant exercised by the DST regression test in
# tests/test_feed_pub_date_utc.py. Defined once here and imported by that
# test module, so the RSS pubDate string, the expected parsed datetime, and
# the DST-active check in assert_dst_active() below can never drift apart.
DST_TEST_INSTANT = datetime(2026, 8, 27, 5, 5, 0, tzinfo=UTC)


def assert_dst_active() -> None:
    """Guard that DST is genuinely in effect for DST_TEST_INSTANT.

    Without this, a test that relies on the mktime()/fromtimestamp() DST
    offset mismatch passes vacuously if the tz database, or DST_TEST_INSTANT
    itself, ever changes so DST no longer applies on that date.
    """
    epoch = calendar.timegm(DST_TEST_INSTANT.utctimetuple())
    assert time.localtime(epoch).tm_isdst == 1, (
        "DST is not in effect for DST_TEST_INSTANT in this timezone; "
        "the dst_timezone fixture is not exercising a DST period"
    )


def _tz_fixture(tz_name: str, guard: Callable[[], None]) -> Iterator[None]:
    """Shared machinery behind non_utc_timezone and dst_timezone below.

    Skips on non-POSIX platforms, switches to tz_name via a private
    MonkeyPatch (undoing the shared, function-scoped `monkeypatch` here
    would also revert patches made by the test itself), runs `guard()` to
    prove the change actually took effect, then restores the original zone.
    """
    if not hasattr(time, "tzset"):
        pytest.skip("TZ manipulation requires a POSIX platform")
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("TZ", tz_name)
            time.tzset()
            guard()
            yield
    finally:
        # Apply the original TZ even when the timezone guard itself fails.
        time.tzset()


@pytest.fixture()
def non_utc_timezone() -> Iterator[None]:
    """Run the test at UTC+14 so any local-clock write diverges from UTC by hours."""
    yield from _tz_fixture("Pacific/Kiritimati", assert_local_clock_skewed)


@pytest.fixture()
def dst_timezone() -> Iterator[None]:
    """Run the test in America/New_York while DST is active.

    feedparser always sets tm_isdst=0 on published_parsed, so mktime()
    encodes it using the zone's standard offset while fromtimestamp()
    decodes using the zone's actual (DST) offset for that date — a
    mismatch that only shows up in a DST-observing zone during its DST
    period.
    """
    yield from _tz_fixture("America/New_York", assert_dst_active)


@pytest.fixture
def local_audio_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise inherited local adapters and their synthetic Whisper/FFmpeg doubles."""
    import sys
    from types import ModuleType

    def supported_types(device: str, index: int) -> set[str]:
        return {"float32", "int8"}

    backend = ModuleType("ctranslate2")
    monkeypatch.setattr(backend, "get_supported_compute_types", supported_types, raising=False)
    monkeypatch.setitem(sys.modules, "ctranslate2", backend)
    monkeypatch.setattr(settings, "CLOUD_AUDIO", False)


@pytest.fixture
def episodes(isolated_data_dir: Path) -> tuple[EpisodeRepository, JobRepository]:
    init_db()
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE app_settings SET cut_tone_enabled=0 WHERE id=1"
        )  # isolate cut durations from optional tones
        conn.execute(
            "INSERT INTO subscriptions(id,feed_url,title,slug) VALUES(90,'https://example.com/feed','Show','show')"
        )
        for i, guid in [(90, ".."), (91, "a/b"), (92, "a_b")]:
            conn.execute(
                "INSERT INTO episodes(id,subscription_id,guid,title,original_url,status,duration) VALUES(?,90,?,'Episode','https://example.com/source','pending',4)",
                (i, guid),
            )
        conn.commit()
    for i in (90, 91, 92):
        JobRepository().enqueue(i)
    return EpisodeRepository(), JobRepository()


@pytest.fixture
def timeline_client(
    isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    from starlette.middleware.sessions import SessionMiddleware

    from app.core.processor import Processor
    from app.web import router as web

    init_db()
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO subscriptions(id,feed_url,title,slug,custom_instructions) VALUES(1,'https://example.com/feed','Show','show','Preserve musical demonstrations')"
        )
        conn.execute(
            "INSERT INTO episodes(id,subscription_id,guid,title,original_url,status) VALUES(1,1,'guid','Episode','https://example.com/source','pending')"
        )
        conn.execute(
            "UPDATE app_settings SET ad_prompt_base='Saved legacy {targets} {custom_instr}', openai_api_key='test-secret-must-not-render', whitelist_mode=1"
        )
        conn.commit()

    async def noop(*args: object, **kwargs: object) -> None:
        pass

    for name in ("cleanup_old_episodes", "check_feeds", "process_queue"):
        monkeypatch.setattr(Processor, name, noop)

    def skip_refresh(*args: object, **kwargs: object) -> None:
        pass

    for module in (web.episode_views, web.feed_settings, web.library):
        monkeypatch.setattr(module, "reconcile_artwork_and_feeds", skip_refresh)
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test-only")
    app.include_router(web.router)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def populated_client(isolated_data_dir: Path) -> Iterator[TestClient]:
    from starlette.middleware.sessions import SessionMiddleware

    from app.api import audio_routes, subscriptions
    from app.core.models import User
    from app.web import router as web
    from app.web.auth import require_auth

    init_db()
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO users (id,username,password_hash) VALUES (91,'owner','unused'), (92,'reader','unused')"
        )
        conn.execute(
            "INSERT INTO subscriptions (id,feed_url,title,slug,owner_user_id) VALUES (90,'https://example.com/feed','Show','show',91)"
        )
        conn.execute(
            "INSERT INTO episodes (id,subscription_id,guid,title,original_url,status) VALUES (90,90,'one','One','https://example.com/one','completed'), (91,90,'two','Two','https://example.com/two','completed')"
        )
        conn.commit()
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test-only")
    app.include_router(web.router)
    app.include_router(subscriptions.router, prefix="/api")
    app.include_router(audio_routes.router)
    app.dependency_overrides[require_auth] = lambda: User(
        id=92, username="reader", password_hash="unused"
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def create_user(username: str, *, is_admin: bool = False) -> int:
    with get_db_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO users (username, password_hash, is_admin) VALUES (?, ?, ?)",
            (username, "hash", 1 if is_admin else 0),
        )
        conn.commit()
        assert cursor.lastrowid is not None
        return cursor.lastrowid


@pytest.fixture
def settings_feed_checks(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Capture background feed checks triggered by web and API settings updates."""
    checked: list[int] = []

    class SettingsProcessor:
        async def cleanup_old_episodes(self) -> None:
            pass

        async def check_feeds(self, subscription_id: int) -> None:
            checked.append(subscription_id)

        async def process_queue(self) -> None:
            pass

    monkeypatch.setattr("app.api.v2.router._processor", SettingsProcessor)
    monkeypatch.setattr("app.web.episode_views.Processor", SettingsProcessor)
    return checked


@pytest.fixture(autouse=True)
def isolated_dns(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fail even if a background feed check catches a failed external lookup."""
    attempted = False

    def local_only(host: str | bytes | None, *args: object, **kwargs: object) -> object:
        nonlocal attempted
        if host is None or host in ("localhost", b"localhost"):
            return DEFAULT
        try:
            ipaddress.ip_address(host.decode("ascii") if isinstance(host, bytes) else host)
        except ValueError:
            attempted = True
            raise AssertionError("Use an explicit DNS fixture for external names") from None
        return DEFAULT

    monkeypatch.setattr(
        socket, "getaddrinfo", Mock(wraps=socket.getaddrinfo, side_effect=local_only)
    )
    yield
    assert not attempted, "A test attempted to resolve an external hostname"


@pytest.fixture
def public_download_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep URL policy enabled for mocked downloads without relying on a DNS server."""

    def resolve(
        host: str, port: int, **options: int
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        assert host in {"example.com", "public.test", "93.184.216.34"}
        assert options["type"] == socket.SOCK_STREAM
        return [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", port))
        ]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


@pytest.fixture
def audio_client(isolated_data_dir: Path) -> Iterator[TestClient]:
    """Only the audio router, with the same isolated publication database as its fixtures."""
    from app.api.audio_routes import router

    init_db()
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        yield client
