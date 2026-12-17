import sqlite3

import pytest

from app.infra import database


class ReadOnlyChanges(sqlite3.Cursor):
    def execute(self, sql: str, parameters=()):
        if sql.startswith("ALTER TABLE subscriptions ADD COLUMN ai_audio_summary"):
            raise sqlite3.OperationalError("disk I/O error")
        return super().execute(sql, parameters)


class UnreliableConnection(sqlite3.Connection):
    def cursor(self, factory=ReadOnlyChanges):
        return super().cursor(factory)


def test_legacy_ddl_propagates_io_failures(
    isolated_data_dir, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = sqlite3.connect(":memory:", factory=UnreliableConnection)
    connection.row_factory = sqlite3.Row
    monkeypatch.setattr(database, "_connect_db", lambda: connection)
    with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
        database.init_db()
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")
