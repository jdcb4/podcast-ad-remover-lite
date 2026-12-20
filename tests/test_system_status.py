from pathlib import Path

from pydantic import TypeAdapter

from app.core.config import settings
from app.core.system_status import get_operation_status
from app.infra.database import init_db


def write_bytes(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def test_storage_breakdown_reports_data_categories(isolated_data_dir: Path) -> None:
    write_bytes(isolated_data_dir / "podcasts" / "show" / "episode" / "audio.mp3", 10)
    write_bytes(isolated_data_dir / "models" / "whisper.bin", 20)
    write_bytes(isolated_data_dir / "feeds" / "show.xml", 30)
    init_db()
    database_size = Path(settings.DB_PATH).stat().st_size
    write_bytes(isolated_data_dir / "db" / "extra.db", 40)
    write_bytes(isolated_data_dir / "backups" / "backup.db", 50)
    write_bytes(isolated_data_dir / "app.log", 60)

    items = TypeAdapter(list[dict[str, object]]).validate_python(
        get_operation_status()["disk"]["breakdown"], strict=True
    )
    breakdown = {item["key"]: item for item in items}

    assert breakdown["podcasts"]["bytes"] == 10
    assert breakdown["models"]["bytes"] == 20
    assert breakdown["feeds"]["bytes"] == 30
    assert breakdown["database"]["bytes"] == database_size + 40
    assert breakdown["backups"]["bytes"] == 50
    assert breakdown["logs"]["bytes"] == 60
    assert breakdown["podcasts"]["display"] == "10 B"
    assert str(isolated_data_dir) == settings.DATA_DIR


def test_queue_template_renders_and_refreshes_storage_breakdown() -> None:
    source = Path("app/web/templates/admin/queue.html").read_text(encoding="utf-8")

    assert "data-storage-breakdown" in source
    assert "operation_status.disk.breakdown" in source
    assert "/static/js/queue.js" in source
