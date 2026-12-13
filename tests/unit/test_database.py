import sqlite3

import psycopg
import pytest

from attendance_ocr_app import database


def test_database_connection_uses_sqlite_by_default(tmp_path, monkeypatch):
    database_path = tmp_path / "students.sqlite"
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with database.database_connection(sqlite_path=database_path) as connection:
        assert isinstance(connection, sqlite3.Connection)
        assert connection.execute("PRAGMA foreign_keys").fetchone() == (1,)

    assert database_path.is_file()


def test_database_connection_uses_configured_postgresql(monkeypatch, tmp_path):
    calls = []

    class FakePostgresConnection:
        def commit(self):
            calls.append("commit")

        def rollback(self):
            calls.append("rollback")

        def close(self):
            calls.append("close")

    fake_connection = FakePostgresConnection()
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://test:test@localhost:5432/roster_test",
    )
    monkeypatch.setattr(
        database.psycopg,
        "connect",
        lambda url: calls.append(url) or fake_connection,
    )
    sqlite_path = tmp_path / "must-not-be-created.sqlite"

    with database.database_connection(sqlite_path=sqlite_path) as connection:
        assert connection is fake_connection

    assert calls == [
        "postgresql://test:test@localhost:5432/roster_test",
        "commit",
        "close",
    ]
    assert not sqlite_path.exists()


def test_explicit_sqlite_connection_remains_available_when_postgres_is_configured(
    monkeypatch,
    tmp_path,
):
    database_path = tmp_path / "canonical-students.sqlite"

    def fail_connect(_url):
        raise AssertionError("SQLite master selection must not connect to PostgreSQL.")

    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://test:test@localhost:5432/roster_test",
    )
    monkeypatch.setattr(database.psycopg, "connect", fail_connect)

    with database.database_connection(
        backend="sqlite",
        sqlite_path=database_path,
    ) as connection:
        assert isinstance(connection, sqlite3.Connection)

    assert database_path.is_file()


def test_configured_postgresql_failure_does_not_fall_back_to_sqlite(
    monkeypatch,
    tmp_path,
):
    sqlite_path = tmp_path / "must-not-be-created.sqlite"

    def fail_connect(_url):
        raise psycopg.OperationalError("server unavailable")

    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://test:test@localhost:5432/roster_test",
    )
    monkeypatch.setattr(database.psycopg, "connect", fail_connect)

    with pytest.raises(psycopg.OperationalError, match="server unavailable"):
        with database.database_connection(sqlite_path=sqlite_path):
            pass

    assert not sqlite_path.exists()


def test_database_connection_rolls_back_postgresql_transaction_on_failure(
    monkeypatch,
):
    calls = []

    class FakePostgresConnection:
        def commit(self):
            calls.append("commit")

        def rollback(self):
            calls.append("rollback")

        def close(self):
            calls.append("close")

    fake_connection = FakePostgresConnection()
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://test:test@localhost:5432/roster_test",
    )
    monkeypatch.setattr(
        database.psycopg,
        "connect",
        lambda _url: fake_connection,
    )

    with pytest.raises(RuntimeError, match="write failed"):
        with database.database_connection(backend="postgresql"):
            raise RuntimeError("write failed")

    assert calls == ["rollback", "close"]
