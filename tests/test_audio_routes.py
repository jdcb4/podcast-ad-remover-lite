from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from app.core import media_storage
from app.core.config import settings
from app.infra.database import get_db_connection


@pytest.fixture
def published_path(isolated_data_dir: Path, audio_client: TestClient) -> Path:
    audio_path = isolated_data_dir / "podcasts" / "show" / "episode" / "audio.mp3"
    audio_path.parent.mkdir(parents=True)
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO subscriptions(id,slug,feed_url) VALUES(1,'show','https://example.com/rss')"
        )
        conn.execute(
            "INSERT INTO episodes(subscription_id,guid,title,original_url,status,local_filename) VALUES(1,'episode','Fixture','https://example.com/file','completed',?)",
            (str(audio_path),),
        )
        conn.commit()
    return audio_path


def test_resolve_audio_file_path_allows_files_inside_podcast_root(
    published_path: Path, audio_client: TestClient
) -> None:
    published_path.write_text("fake audio", encoding="utf-8")
    response = audio_client.get("/audio/show/episode/audio.mp3")
    assert response.status_code == 200
    assert response.content == published_path.read_bytes()
    resolved = media_storage.resolve("show/episode/audio.mp3")

    assert resolved == published_path.resolve()


def test_resolve_audio_file_path_rejects_absolute_paths_outside_podcast_root(
    isolated_data_dir: Path, audio_client: TestClient
) -> None:
    outside_path = isolated_data_dir / "secret.mp3"
    outside_path.write_text("not podcast audio", encoding="utf-8")

    assert audio_client.get("/audio/" + quote(str(outside_path), safe="")).status_code == 403


def test_resolve_audio_file_path_rejects_parent_traversal(
    isolated_data_dir: Path, audio_client: TestClient
) -> None:
    outside_path = isolated_data_dir / "db" / "podcasts.db"
    assert outside_path.is_file()

    assert audio_client.get("/audio/%2E%2E/db/podcasts.db").status_code == 403


def test_resolve_audio_file_path_rejects_directories(
    isolated_data_dir: Path, audio_client: TestClient, published_path: Path
) -> None:
    assert audio_client.get("/audio/show").status_code == 404
    # Exercise file resolution even after the publication check succeeds.
    published_path.mkdir()
    response = audio_client.get("/audio/show/episode/audio.mp3")
    assert response.status_code == 404
    assert response.json()["detail"] == "Not a file"
    assert str(isolated_data_dir / "podcasts") == settings.PODCASTS_DIR
