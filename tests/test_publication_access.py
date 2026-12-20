"""Exercise publication policy via the same routers used by clients, without startup jobs."""

import os
from collections.abc import Iterator
from pathlib import Path
from xml.etree.ElementTree import fromstring

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from app.api.audio_routes import router as audio
from app.core.config import settings
from app.core.feed_privacy import public_guid
from app.core.models import User
from app.infra.database import get_db_connection, init_db
from app.infra.published_audio import valid_audio_key
from app.infra.tokens import ApiTokenRepository, FeedTokenRepository
from app.web.auth_utils import hash_password
from app.web.feeds import router as feeds
from app.web.middleware import feed_auth_middleware
from app.web.users import router as users
from app.web.views import get_or_create_feed_token

CURRENT = "show/episode-19/attempt-current/processed.mp3"
ORIGINAL = "https://upstream.example/private/media"
SOURCE = "https://upstream.example/source?private=123"
PERSONAL = "/feed/users/10/unified.xml"
PUBLIC = "/feeds/show.xml"
GLOBAL = "/feed/unified.xml"


def write_audio(key: str, data: bytes = b"hello") -> Path:
    path = Path(settings.PODCASTS_DIR) / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def client(isolated_data_dir: Path) -> Iterator[TestClient]:
    init_db()
    with get_db_connection() as conn:
        conn.execute("UPDATE app_settings SET app_external_url='https://public.example' WHERE id=1")
        conn.execute(
            "INSERT INTO users(id,username,password_hash) VALUES(10,'a','stub'),(20,'b','stub')"
        )
        conn.execute(
            """INSERT INTO subscriptions(id,title,slug,feed_url,description,image_url,owner_user_id)
               VALUES(1,'My Show','show',?,?,?,10)""",
            (SOURCE, SOURCE, SOURCE),
        )
        conn.execute("INSERT INTO user_subscriptions(user_id,subscription_id) VALUES(10,1),(20,1)")
        conn.execute(
            """INSERT INTO episodes(id,subscription_id,guid,published_guid,title,description,
                   original_url,status,local_filename)
               VALUES(19,1,'archive id','urn:public:episode:19','Episode 19',?,?,'completed',?)""",
            (f'Notes <enclosure url="{SOURCE}"/> {ORIGINAL}', ORIGINAL, str(write_audio(CURRENT))),
        )
        conn.commit()
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test")
    app.middleware("http")(feed_auth_middleware)
    for router in (audio, feeds, users):
        app.include_router(router)
    with TestClient(app, raise_server_exceptions=False) as test:
        yield test


def protect() -> None:
    with get_db_connection() as conn:
        conn.execute("UPDATE app_settings SET enable_feed_auth=1 WHERE id=1")
        conn.commit()


@pytest.mark.parametrize(
    ("url", "cache"),
    [(PUBLIC, "show.xml"), (GLOBAL, "unified.xml"), (PERSONAL, "unified-user-10.xml")],
)
def test_historical_snapshots_are_rebuilt_before_serving(
    client: TestClient, url: str, cache: str
) -> None:
    disk = Path(settings.FEEDS_DIR) / cache
    disk.write_text(SOURCE)
    response = client.get(url)
    assert response.status_code == 200, response.text
    root = fromstring(response.content)
    assert root.findtext("channel/link") == "https://public.example"
    assert root.findtext("channel/item/guid") == "urn:public:episode:19"
    assert "upstream" not in response.text
    assert disk.read_text(encoding="utf-8") == response.text
    protect()
    token = FeedTokenRepository().create(10)
    assert client.get(url).status_code == 401
    protected = client.get(url, params={"token": token})
    assert protected.status_code == 200
    assert protected.text.count(token) == 1
    assert "upstream" not in protected.text
    assert token not in disk.read_text(encoding="utf-8")
    enclosure = fromstring(protected.content).find("channel/item/enclosure")
    assert enclosure is not None
    assert enclosure.get("url") == f"https://public.example/audio/{CURRENT}?token={token}"


@pytest.mark.parametrize(
    "identifier", [SOURCE, ORIGINAL, "https://user:private@upstream.example/link"]
)
def test_unsafe_published_identity_fails_closed_without_rewriting(
    client: TestClient, identifier: str, caplog: pytest.LogCaptureFixture
) -> None:
    assert (
        public_guid(identifier, 19, source_urls=(SOURCE, ORIGINAL))
        == "urn:podcast-ad-remover-lite:episode:19"
    )
    with get_db_connection() as conn:
        conn.execute("UPDATE episodes SET published_guid=? WHERE id=19", (identifier,))
        conn.commit()
    (Path(settings.FEEDS_DIR) / "show.xml").write_text(SOURCE)
    for url in (PUBLIC, GLOBAL, PERSONAL):
        response = client.get(url)
        assert response.status_code == 503
        assert "upstream" not in response.text
    assert "Episode 19" in caplog.text
    assert "upstream" not in caplog.text
    with get_db_connection() as conn:
        assert (
            conn.execute("SELECT published_guid FROM episodes WHERE id=19").fetchone()[0]
            == identifier
        )


@pytest.mark.parametrize(
    "guid",
    [
        "https://blog.example/releases/19",
        "gid://art19-episode-locator/V0/" + "a_B-123" * 6 + "Z",
        "http://www.podquiz.com/quiz.php?q=pq/1234",
        "https://lexfridman.com/?p=1234",
    ],
)
def test_public_permalink_keeps_its_identity(client: TestClient, guid: str) -> None:
    with get_db_connection() as conn:
        conn.execute("UPDATE episodes SET published_guid=? WHERE id=19", (guid,))
        conn.commit()
    assert public_guid(guid, 19) == guid
    assert public_guid(guid, 19, source_urls=(guid,)) == "urn:podcast-ad-remover-lite:episode:19"
    for path in (PUBLIC, GLOBAL, PERSONAL):
        assert fromstring(client.get(path).content).findtext("channel/item/guid") == guid


@pytest.mark.parametrize(
    "guid",
    [
        "https://lexfridman.com/?p=1234&token=private",
        "https://lexfridman.com/?p=1234%26token=private",
        "https://other.example/?p=1234",
        "http://www.podquiz.com/quiz.php?q=pq/1234#private",
        "http://www.podquiz.com/quiz.php?q=secret",
        "gid://art19-episode-locator/V0/" + "a" * 43 + "?token=secret",
        "gid://art19-episode-locator/V0/" + "a" * 42,
    ],
)
def test_similar_identifiers_remain_private(guid: str) -> None:
    assert public_guid(guid, 19) == "urn:podcast-ad-remover-lite:episode:19"


def test_libsyn_key_is_bound_to_the_public_identifier() -> None:
    guid = "https://traffic.libsyn.com/a/b/ep-2.mp3"
    key = f"show/{guid.replace('/', '_')}/processed.mp3"
    assert valid_audio_key(key, published_guid=guid)
    assert not valid_audio_key(key)
    assert not valid_audio_key(key, published_guid=guid + "?secret")
    assert not valid_audio_key(key, published_guid=guid.replace("ep-2", "ep-3"))


@pytest.mark.skipif(os.name == "nt", reason="Legacy colon filenames require a POSIX filesystem")
@pytest.mark.parametrize(
    "guid",
    ["http://traffic.libsyn.com/example/show_1.mp3", "https://traffic.libsyn.com/a/b/ep-2.mp3"],
)
def test_legacy_libsyn_path_requires_matching_public_guid(client: TestClient, guid: str) -> None:
    key = f"show/{guid.replace('/', '_')}/processed.mp3"
    path = write_audio(key)
    with get_db_connection() as conn:
        conn.execute("UPDATE episodes SET local_filename=? WHERE id=19", (str(path),))
        conn.commit()
    assert client.get(f"/audio/{key}").status_code == 404
    with get_db_connection() as conn:
        conn.execute("UPDATE episodes SET published_guid=? WHERE id=19", (guid,))
        conn.commit()
    item = fromstring(client.get(GLOBAL).content).find("channel/item")
    assert item is not None
    assert item.findtext("guid") == guid
    assert client.get(f"/audio/{key}", headers={"Range": "bytes=1-3"}).content == b"ell"
    with get_db_connection() as conn:
        conn.execute("UPDATE episodes SET original_url=? WHERE id=19", (guid,))
        conn.commit()
    assert client.get(GLOBAL).status_code == 503
    assert client.get(f"/audio/{key}").status_code == 404


def test_legacy_enclosure_keys_preserve_urns_but_omit_embedded_source_urls() -> None:
    assert valid_audio_key("show/urn:bbc:episode:19/processed.mp3")
    assert valid_audio_key("show/tag:soundcloud,2010:tracks_19/processed.mp3")
    assert not valid_audio_key("show/https:__upstream.example_private/processed.mp3")
    assert not valid_audio_key("show/https%3A%2F%2Fupstream.example_private/processed.mp3")
    assert not valid_audio_key("show/archive_id/original.mp3")


def test_ineligible_stored_path_is_neither_linked_nor_served(client: TestClient) -> None:
    key = "show/archive_id/source.mp3"
    with get_db_connection() as conn:
        conn.execute("UPDATE episodes SET local_filename=? WHERE id=19", (str(write_audio(key)),))
        conn.commit()
    assert client.get(PUBLIC).status_code == 503
    assert client.get("/audio/" + key).status_code == 404


def test_only_published_audio_revisions_are_served(client: TestClient) -> None:
    for key in [
        "untracked.mp3",
        "show/source.wav",
        "show/unknown/processed.mp3",
        "show/episode-19/attempt-new/processed.mp3",
        "show/episode-19/attempt-current/transcript.json",
        "show/episode-19/attempt-current/report.html",
        "show/episode-19/attempt-current/original.mp3",
        "show/episode-19/attempt-current/working.mp3",
    ]:
        write_audio(key)
        assert client.get("/audio/" + key).status_code == 404, key
    previous = "show/episode-19/attempt-old/processed.mp3"
    marker = write_audio(previous, b"old").with_name("published.json")
    for broken in ('{"episode_id":20}', "invalid", '{"episode_id":"19"}'):
        marker.write_text(broken)
        assert client.get("/audio/" + previous).status_code == 404
    marker.write_text('{"episode_id":19}')
    assert client.get("/audio/" + previous).content == b"old"
    legacy = "show/archive_id/processed.mp3"
    write_audio(legacy, b"legacy")
    assert client.get("/audio/" + legacy).content == b"legacy"
    response = client.get("/audio/" + CURRENT, headers={"Range": "bytes=1-3"})
    assert response.status_code == 206
    assert response.content == b"ell"
    with get_db_connection() as conn:
        conn.execute("UPDATE episodes SET status='ignored' WHERE id=19")
        conn.commit()
    for key in (previous, legacy, CURRENT):
        assert client.get("/audio/" + key).status_code == 404


@pytest.mark.parametrize(
    ("method", "url"), [("DELETE", "/admin/users/10"), ("POST", "/admin/users/10/delete")]
)
def test_delete_revokes_all_owned_credentials_and_releases_library(
    client: TestClient, method: str, url: str
) -> None:
    protect()
    tokens = FeedTokenRepository()
    api = ApiTokenRepository()
    owner, other, shared = tokens.create(10), tokens.create(20), tokens.create()
    account = api.create("owner", user_id=10)
    service = api.create("shared")
    for token in (other, shared):
        assert client.get(PERSONAL, params={"token": token}).status_code == 401
    assert client.get(PERSONAL, params={"token": owner}).status_code == 200
    disk = Path(settings.FEEDS_DIR) / "unified-user-10.xml"
    assert disk.is_file()
    result = client.request(method, url, follow_redirects=False)
    assert result.status_code == 303
    assert not disk.exists()
    assert not tokens.validate(owner)
    assert not api.validate(account)
    assert api.validate(service)
    assert client.get(PERSONAL, params={"token": owner}).status_code == 404
    for path in (GLOBAL, PUBLIC, "/audio/" + CURRENT):
        assert client.get(path, params={"token": owner}).status_code == 401
        for token in (other, shared):
            assert client.get(path, params={"token": token}).status_code == 200
    with get_db_connection() as conn:
        assert (
            conn.execute("SELECT owner_user_id FROM subscriptions WHERE id=1").fetchone()[0] is None
        )
        assert conn.execute("SELECT count(*) FROM episodes WHERE id=19").fetchone()[0] == 1
        assert [r[0] for r in conn.execute("SELECT user_id FROM user_subscriptions")] == [20]
        for table in ("feed_tokens", "api_tokens"):
            assert conn.execute(f"SELECT revoked_at FROM {table} WHERE user_id=10").fetchone()[0]


def test_deletion_rolls_back_atomically(client: TestClient) -> None:
    tokens = FeedTokenRepository()
    owner = tokens.create(10)
    with get_db_connection() as conn:
        conn.execute("""CREATE TRIGGER refuse_delete BEFORE DELETE ON users
                       BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
        conn.commit()
    assert client.delete("/admin/users/10").status_code == 500
    assert tokens.validate(owner)
    with get_db_connection() as conn:
        assert (
            conn.execute("SELECT owner_user_id FROM subscriptions WHERE id=1").fetchone()[0] == 10
        )
        assert (
            conn.execute("SELECT count(*) FROM user_subscriptions WHERE user_id=10").fetchone()[0]
            == 1
        )


def test_orphan_cannot_authenticate_or_create_new_credentials(client: TestClient) -> None:
    tokens = FeedTokenRepository()
    token = tokens.create(10)
    with get_db_connection() as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("DELETE FROM users WHERE id=10")
        conn.commit()
    assert not tokens.validate(token)
    assert not tokens.list_active()
    with pytest.raises(ValueError, match="owner"):
        tokens.create(10)
    with pytest.raises(ValueError, match="owner"):
        ApiTokenRepository().create("owner", user_id=10)


def test_generated_links_never_reuse_another_accounts_session_token(client: TestClient) -> None:
    tokens = FeedTokenRepository()
    old = tokens.create(10)
    request = Request({"type": "http", "session": {"feed_token": old}})
    account = User(id=20, username="b", password_hash="")
    new = get_or_create_feed_token(request, account)
    assert new != old
    assert tokens.authenticate(new) == tokens.authenticate(tokens.create(20))
    assert get_or_create_feed_token(request, account) == new
    tokens.revoke(new)
    assert get_or_create_feed_token(request, account) != new


def test_protected_personal_basic_credentials_become_playable_only_for_owner(
    client: TestClient,
) -> None:
    protect()
    with get_db_connection() as conn:
        conn.execute("UPDATE users SET password_hash=? WHERE id=10", (hash_password("fixture"),))
        conn.execute("UPDATE app_settings SET auth_enabled=1 WHERE id=1")
        conn.commit()
    response = client.get(PERSONAL, auth=("a", "fixture"))
    assert response.status_code == 200
    enclosure = fromstring(response.content).find("channel/item/enclosure")
    assert enclosure is not None
    link = enclosure.attrib["url"]
    assert "?auth=" in link
    assert client.get(link).content == b"hello"
    assert client.get("/feed/users/20/unified.xml", auth=("a", "fixture")).status_code == 401
    assert client.get(PERSONAL, params={"auth": "invalid!"}).status_code == 401
