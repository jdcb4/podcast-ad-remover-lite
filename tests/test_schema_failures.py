import sqlite3
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.infra import database


def test_legacy_ddl_propagates_io_failures(
    isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    initialize_tables = database.initialize_tables

    def simulate_disk_failure(cursor: sqlite3.Cursor) -> None:
        def execute(sql: str, parameters: tuple[object, ...] = ()) -> sqlite3.Cursor:
            if sql.startswith("ALTER TABLE subscriptions ADD COLUMN ai_audio_summary"):
                raise sqlite3.OperationalError("disk I/O error")
            return cursor.execute(sql, parameters)

        failing = Mock(wraps=cursor)
        failing.execute.side_effect = execute
        initialize_tables(failing)

    monkeypatch.setattr(database, "initialize_tables", simulate_disk_failure)
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    monkeypatch.setattr(database, "_connect_db", lambda: connection)
    with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
        database.init_db()
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")
