"""Real v2 transport through the application middleware, using isolated SQLite fixtures."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.v2.transport import MAX_BODY
from app.core import podcast_operations
from app.core.config import settings
from app.core.network_policy import private_allowed
from app.infra.database import get_db_connection, init_db
from app.infra.repository import ApiTokenRepository, SubscriptionRepository
from app.main import app
from tests.conftest import auth_header, enable_ai_api


@pytest.fixture
def client(isolated_data_dir: Path) -> TestClient:
    init_db()
    enable_ai_api()
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO subscriptions(id,title,slug,feed_url,network_trusted) VALUES(1,'Show','show','https://example.org/private_credential',1)"
        )
        conn.execute(
            "INSERT INTO episodes(id,subscription_id,title,guid,original_url,status) VALUES(1,1,'Episode','private_credential','https://example.org/audio/private_credential','unprocessed')"
        )
        conn.commit()
    token = ApiTokenRepository().create("Test", scopes=["read", "write", "process"])
    return TestClient(app, headers=auth_header(token))


def test_v2_only_and_rate_limit(client: TestClient) -> None:
    assert client.get("/api/v1/health").status_code == 404
    assert client.get("/api/v2/health").json() == {"enabled": True, "status": "healthy"}
    enable_ai_api(per_minute=1)
    assert client.get("/api/v2/subscriptions").status_code == 200
    denied = client.get("/api/v2/subscriptions")
    assert denied.status_code == 429
    assert denied.json()["error"]["code"] == "rate_limited"
    assert int(denied.headers["retry-after"]) > 0


def test_invalid_requests_have_no_writes_or_echoes(client: TestClient) -> None:
    url = "/api/v2/subscriptions"
    for payload in [
        {"feed_url": "https://example.org/private_credential", "initial_count": True},
        {"feed_url": "https://example.org/private_credential", "initial_count": "2"},
        {"feed_url": "https://example.org", "private_credential": "value"},
    ]:
        response = client.post(url, json=payload)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_request"
        assert "private_credential" not in response.text
    response = client.post(
        url + "/import", json={"content": "https://example.org", "dry_run": "false"}
    )
    assert response.status_code == 422
    for key, value in [
        ("append_summary", 0),
        ("retention_limit", False),
        ("minimum_retained_seconds", 10.0),
    ]:
        assert client.patch(url + "/1/settings", json={key: value}).status_code == 422
    assert len(SubscriptionRepository().get_all()) == 1


def test_reject_duplicate_oversized_and_unexpected_fields(client: TestClient) -> None:
    headers = {"Content-Type": "application/json"}
    url = "/api/v2/search"
    for raw in (b'{"query":"A","query":"B"}', b'{"query":NaN}', b"{"):
        assert client.post(url, content=raw, headers=headers).status_code == 422
    assert client.post(url, content=b"x" * (MAX_BODY + 1), headers=headers).status_code == 413
    assert client.post(url, content="query").status_code == 415
    assert client.get("/api/v2/episodes/9223372036854775808").status_code == 422
    path = "/api/v2/subscriptions/1/episodes"
    for query in ["limit=1&limit=2", "random=value", "offset=-1", "limit=101"]:
        assert client.get(path + "?" + query).status_code == 422
    assert client.post("/api/v2/episodes/1/download", json={}).status_code == 422
    assert client.post("/api/v2/episodes/1/reprocess?skip_transcription=1").status_code == 422
    with get_db_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0


def test_episode_projection_and_safe_artifact_errors(
    client: TestClient, isolated_data_dir: Path
) -> None:
    path = isolated_data_dir / "timeline.json"
    path.write_text(
        '{"segments":[{"start":4,"end":2,"text":"private_credential"}]}', encoding="utf-8"
    )
    with get_db_connection() as conn:
        conn.execute("UPDATE episodes SET transcript_path=? WHERE id=1", (str(path),))
        conn.commit()
    for resource in [
        "subscriptions",
        "subscriptions/1",
        "subscriptions/1/episodes?limit=1",
        "episodes/1",
    ]:
        result = client.get("/api/v2/" + resource)
        assert result.status_code == 200
        assert "private_credential" not in result.text
        assert "timeline.json" not in result.text
    result = client.get("/api/v2/episodes/1/transcript")
    assert result.status_code == 503
    assert "private_credential" not in result.text
    path.write_text(
        '{"segments":[{"start":0,"end":1,"text":"test","private_credential":1}]}', encoding="utf-8"
    )
    result = client.get("/api/v2/episodes/1/transcript")
    assert result.status_code == 200
    assert result.json()["transcript"]["segments"] == [{"start": 0, "end": 1, "text": "test"}]


def test_feed_choices_use_preview_references_and_revoke_network_grant(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ALLOW_PRIVATE_FEEDS", True)

    def history(url: str) -> list[podcast_operations.HistoryEntry]:
        assert not private_allowed()
        return [
            {
                "guid": "upstream_credential",
                "original_url": "https://example.org/upstream_credential",
                "title": "New",
                "description": "",
                "duration": 60,
                "pub_date": None,
                "file_size": 100,
            }
        ]

    monkeypatch.setattr(podcast_operations, "discover_history", history)
    path = "/api/v2/subscriptions/1/operations"
    preview = client.post(
        path + "/preview", json={"kind": "feed", "url": "https://example.org/new"}
    )
    assert preview.status_code == 200
    assert "upstream_credential" not in preview.text
    ref = preview.json()["items"][0]["reference"]
    token = preview.json()["preview_id"]
    assert (
        client.post(
            path + "/confirm", json={"preview_id": token, "choices": {"unused": None}}
        ).status_code
        == 409
    )
    assert (
        client.post(path + "/confirm", json={"preview_id": token, "choices": {ref: 1}}).status_code
        == 200
    )
    with get_db_connection() as conn:
        assert conn.execute("SELECT network_trusted FROM subscriptions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0] == 1


def test_changed_grant_invalidates_archive_preview(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ALLOW_PRIVATE_FEEDS", True)

    def history(url: str) -> list[podcast_operations.HistoryEntry]:
        assert not private_allowed()
        return [
            {
                "guid": "new",
                "original_url": "https://example.org/new",
                "title": "New",
                "description": "",
                "duration": 60,
                "pub_date": None,
                "file_size": 100,
            }
        ]

    monkeypatch.setattr(podcast_operations, "discover_history", history)
    path = "/api/v2/subscriptions/1/operations"
    preview = client.post(path + "/preview", json={"kind": "archive"})
    assert preview.status_code == 200
    assert SubscriptionRepository().set_network_trust(1, False)
    assert (
        client.post(
            path + "/confirm", json={"preview_id": preview.json()["preview_id"]}
        ).status_code
        == 409
    )
    with get_db_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0


@pytest.mark.parametrize(
    "field,invalid",
    [
        ("status", "invented"),
        ("status", None),
        ("progress", 150),
        ("progress", "10"),
        ("id", True),
        ("id", -1),
    ],
)
def test_invalid_queue_state_is_unavailable_in_dashboard_and_api(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, field: str, invalid: object
) -> None:
    from app.infra.repository import EpisodeRepository

    with get_db_connection() as conn:
        conn.execute("UPDATE episodes SET status='pending' WHERE id=1")
        conn.commit()
    paths = ["/api/v2/queue", "/api/dashboard/queue", "/api/queue/status"]
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200
        assert "private_credential" not in response.text
        assert "processing_snapshot" not in response.text
    row = EpisodeRepository().get_queue()[0]
    row[field] = invalid

    def bad_queue(self: EpisodeRepository) -> list[dict[str, object]]:
        return [row]

    monkeypatch.setattr(EpisodeRepository, "get_queue", bad_queue)
    for path in paths:
        response = client.get(path)
        assert response.status_code == 503
        assert "private_credential" not in response.text
        if path.startswith("/api/v2"):
            assert response.json()["error"]["code"] == "unavailable"


def test_reports_project_json_and_never_relay_legacy_html(
    client: TestClient, isolated_data_dir: Path
) -> None:
    page = isolated_data_dir / "report.html"
    page.write_text("<p>GUID: private_credential</p>", encoding="utf-8")
    report = isolated_data_dir / "report.json"
    report.write_text(
        '{"guid":"private_credential","transcript_path":"internal_path",'
        '"segments":[{"start":2,"end":4,"label":"Ad","internal_path":"private_credential"}],'
        '"analysis":{"segments":[],"summary":"Reviewed","response":{"private":"private_credential"}}}',
        encoding="utf-8",
    )
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE episodes SET report_path=?,ad_report_path=? WHERE id=1",
            (str(page), str(report)),
        )
        conn.commit()
    path = "/api/v2/episodes/1/report"
    result = client.get(path)
    assert result.status_code == 200
    assert "private_credential" not in result.text
    assert "internal_path" not in result.text
    assert result.json()["report"]["kind"] == "removals"
    assert result.json()["report"]["segments"] == [{"start": 2, "end": 4, "label": "Ad"}]
    assert result.json()["report"]["analysis"]["summary"] == "Reviewed"
    report.write_text('{"segments":[{"start":"invalid"}]}', encoding="utf-8")
    assert client.get(path).status_code == 503
    report.unlink()
    result = client.get(path)
    assert result.status_code == 200
    assert result.json()["report"]["kind"] == "legacy_summary"
    assert result.json()["report"]["title"] == "Episode"
    assert "private_credential" not in result.text
    page.unlink()
    assert client.get(path).status_code == 404
