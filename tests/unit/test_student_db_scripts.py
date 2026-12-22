from contextlib import contextmanager
import sqlite3
import uuid

import pytest
from openpyxl import Workbook

from attendance_ocr_app import database
from attendance_ocr_app.input_output.loaders import crosswalk_importer
from scripts import import_student_crosswalk, init_student_db


class FakeResult:
    def __init__(self, rows=()):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class FakePostgresConnection:
    def __init__(self):
        self.statements = []
        self.executemany_calls = []
        self.student_rows = {}
        self.fail_next_student_sync = False
        self.metadata = {}

    def execute(self, query, parameters=()):
        self.statements.append((query, parameters))
        if "SELECT roster_name FROM rosters" in query:
            return FakeResult([("SONYC1",), ("SONYC2",)])
        if "SELECT roster_name, roster_id FROM rosters" in query:
            return FakeResult([("SONYC1", 1), ("SONYC2", 2)])
        if "SELECT value FROM sync_metadata" in query:
            value = self.metadata.get(parameters[0])
            return FakeResult([(value,)] if value is not None else [])
        if "INSERT INTO sync_metadata" in query:
            self.metadata[parameters[0]] = parameters[1]
        return FakeResult()

    def cursor(self):
        return self

    def executemany(self, query, parameters):
        rows = list(parameters)
        self.executemany_calls.append((query, rows))
        if "INSERT INTO students" in query:
            if self.fail_next_student_sync:
                self.fail_next_student_sync = False
                raise RuntimeError("Simulated PostgreSQL sync failure.")
            for row in rows:
                self.student_rows[(row[4], row[3])] = row


def write_crosswalk(path, dycd_name, enrollment_status="Enrolled"):
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = import_student_crosswalk.SHEET_NAME
    worksheet.append(import_student_crosswalk.COLUMNS)
    worksheet.append(
        ("REG-0000000001", dycd_name, "Jordan A", "SONYC1", enrollment_status)
    )
    workbook.save(path)


def route_connections(postgres_connection):
    @contextmanager
    def connect(*, backend=None, sqlite_path=None):
        if backend == "sqlite":
            with database.database_connection(
                backend="sqlite",
                sqlite_path=sqlite_path,
            ) as connection:
                yield connection
        else:
            yield postgres_connection

    return connect


def test_sqlite_initializer_and_reimport_preserve_student_uuid(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "students.sqlite"
    workbook_path = tmp_path / "crosswalk.xlsx"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(init_student_db, "DB_PATH", database_path)
    monkeypatch.setattr(import_student_crosswalk, "DB_PATH", database_path)
    monkeypatch.setattr(
        import_student_crosswalk,
        "WORKBOOK_PATH",
        workbook_path,
    )

    init_student_db.initialize_database()
    init_student_db.initialize_database()
    write_crosswalk(workbook_path, "Official One")
    import_student_crosswalk.import_crosswalk()

    with sqlite3.connect(database_path) as connection:
        first_uuid = connection.execute(
            "SELECT student_uuid FROM students WHERE internal_roster_name = ?",
            ("Jordan A",),
        ).fetchone()[0]

    write_crosswalk(workbook_path, "Updated Official One")
    import_student_crosswalk.import_crosswalk()

    with sqlite3.connect(database_path) as connection:
        student_uuid, dycd_name = connection.execute(
            """
            SELECT student_uuid, dycd_name
            FROM students
            WHERE internal_roster_name = ?
            """,
            ("Jordan A",),
        ).fetchone()
        roster_count = connection.execute(
            "SELECT COUNT(*) FROM rosters"
        ).fetchone()[0]

    assert student_uuid == first_uuid
    assert dycd_name == "Updated Official One"
    assert roster_count == 2


def test_initializer_prepares_sqlite_master_and_postgresql(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "students.sqlite"
    postgres_connection = FakePostgresConnection()
    monkeypatch.setattr(init_student_db, "DB_PATH", database_path)
    monkeypatch.setattr(init_student_db, "is_postgresql_configured", lambda: True)
    monkeypatch.setattr(
        init_student_db,
        "database_connection",
        route_connections(postgres_connection),
    )

    init_student_db.initialize_database()

    with sqlite3.connect(database_path) as connection:
        sqlite_tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }

    postgres_schema = "\n".join(
        query for query, _ in postgres_connection.statements
    )
    postgres_seed_query, postgres_seed_rows = (
        postgres_connection.executemany_calls[0]
    )
    assert {"rosters", "students"} <= sqlite_tables
    assert "GENERATED BY DEFAULT AS IDENTITY" in postgres_schema
    assert "student_uuid UUID PRIMARY KEY" in postgres_schema
    assert "VALUES (%s)" in postgres_seed_query
    assert postgres_seed_rows == [("SONYC1",), ("SONYC2",)]


def test_postgres_sync_uses_sqlite_uuids_and_can_retry(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "students.sqlite"
    workbook_path = tmp_path / "crosswalk.xlsx"
    postgres_connection = FakePostgresConnection()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(init_student_db, "DB_PATH", database_path)
    monkeypatch.setattr(import_student_crosswalk, "DB_PATH", database_path)
    monkeypatch.setattr(
        import_student_crosswalk,
        "WORKBOOK_PATH",
        workbook_path,
    )
    init_student_db.initialize_database()
    existing_uuid = uuid.uuid4()
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            INSERT INTO students (
                student_uuid,
                dycd_id,
                dycd_name,
                internal_roster_name,
                roster_id
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                str(existing_uuid),
                "REG-0000000001",
                "Old Official Name",
                "Jordan A",
                1,
            ),
        )

    monkeypatch.setattr(
        import_student_crosswalk,
        "is_postgresql_configured",
        lambda: True,
    )
    monkeypatch.setattr(
        import_student_crosswalk,
        "database_connection",
        route_connections(postgres_connection),
    )
    write_crosswalk(workbook_path, "Official One")
    postgres_connection.fail_next_student_sync = True

    try:
        import_student_crosswalk.import_crosswalk()
    except RuntimeError as error:
        assert "Simulated PostgreSQL sync failure" in str(error)
    else:
        raise AssertionError("Expected the simulated PostgreSQL sync to fail.")

    with sqlite3.connect(database_path) as connection:
        sqlite_uuid = connection.execute(
            "SELECT student_uuid FROM students WHERE internal_roster_name = ?",
            ("Jordan A",),
        ).fetchone()[0]

    assert sqlite_uuid == str(existing_uuid)

    import_student_crosswalk.import_crosswalk()
    postgres_student = postgres_connection.student_rows[(1, "Jordan A")]
    assert postgres_student[0] == uuid.UUID(sqlite_uuid)

    write_crosswalk(workbook_path, "Updated Official One")
    import_student_crosswalk.import_crosswalk()
    updated_postgres_student = postgres_connection.student_rows[(1, "Jordan A")]

    assert updated_postgres_student[0] == uuid.UUID(sqlite_uuid)
    assert updated_postgres_student[2] == "Updated Official One"


def test_import_marks_removed_students_inactive_and_reactivates(tmp_path, monkeypatch):
    """Verify removed students are marked inactive without losing their UUIDs."""
    database_path = tmp_path / "students.sqlite"
    workbook_path = tmp_path / "crosswalk.xlsx"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(init_student_db, "DB_PATH", database_path)
    monkeypatch.setattr(import_student_crosswalk, "DB_PATH", database_path)
    monkeypatch.setattr(import_student_crosswalk, "WORKBOOK_PATH", workbook_path)

    init_student_db.initialize_database()

    # Initial import with two students.
    wb = Workbook()
    ws = wb.active
    ws.title = import_student_crosswalk.SHEET_NAME
    ws.append(import_student_crosswalk.COLUMNS)
    ws.append(("REG-0000000001", "Official One", "Jordan A", "SONYC1", "Enrolled"))
    ws.append(("REG-0000000002", "Official Two", "Casey B", "SONYC1", "Enrolled"))
    wb.save(workbook_path)
    import_student_crosswalk.import_crosswalk()

    with sqlite3.connect(database_path) as conn:
        casey_uuid = conn.execute(
            "SELECT student_uuid FROM students WHERE internal_roster_name = ?",
            ("Casey B",),
        ).fetchone()[0]

    # Second import removes Casey B.
    write_crosswalk(workbook_path, "Official One")
    import_student_crosswalk.import_crosswalk()

    with sqlite3.connect(database_path) as conn:
        rows = dict(
            conn.execute(
                "SELECT internal_roster_name, is_active FROM students"
            ).fetchall()
        )
        preserved_uuid = conn.execute(
            "SELECT student_uuid FROM students WHERE internal_roster_name = ?",
            ("Casey B",),
        ).fetchone()[0]

    assert rows == {"Jordan A": 1, "Casey B": 0}
    assert preserved_uuid == casey_uuid


def test_sync_crosswalk_if_changed_skips_unchanged_workbook(tmp_path, monkeypatch):
    """Verify hash-based sync skips re-import when the Excel file is unchanged."""
    database_path = tmp_path / "students.sqlite"
    workbook_path = tmp_path / "crosswalk.xlsx"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(init_student_db, "DB_PATH", database_path)
    init_student_db.initialize_database()

    write_crosswalk(workbook_path, "Official One")

    # First sync runs import (True); second sync with same file skips (False).
    assert import_student_crosswalk.sync_crosswalk_if_changed(
        workbook_path, db_path=database_path
    ) is True
    assert import_student_crosswalk.sync_crosswalk_if_changed(
        workbook_path, db_path=database_path
    ) is False

    # Modifying the workbook triggers a fresh sync (True).
    write_crosswalk(workbook_path, "Official Two")
    assert import_student_crosswalk.sync_crosswalk_if_changed(
        workbook_path, db_path=database_path
    ) is True


def test_bundled_sync_updates_changed_roster_and_skips_unchanged(tmp_path, monkeypatch):
    """A changed workbook is applied before the next database roster read."""
    database_path = tmp_path / "students.sqlite"
    workbook_path = tmp_path / "crosswalk.xlsx"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    crosswalk_importer.initialize_roster_database(db_path=database_path)
    write_crosswalk(workbook_path, "Official One")

    assert crosswalk_importer.sync_crosswalk_if_changed(workbook_path, db_path=database_path)
    assert not crosswalk_importer.sync_crosswalk_if_changed(workbook_path, db_path=database_path)
    write_crosswalk(workbook_path, "Official One", "Withdrawn")
    assert crosswalk_importer.sync_crosswalk_if_changed(workbook_path, db_path=database_path)

    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT is_active FROM students").fetchone() == (0,)


def test_bundled_sync_retries_failed_postgres_and_tracks_its_hash(tmp_path, monkeypatch):
    """A failed or newly configured PostgreSQL sync must not be skipped."""
    database_path = tmp_path / "students.sqlite"
    workbook_path = tmp_path / "crosswalk.xlsx"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    crosswalk_importer.initialize_roster_database(db_path=database_path)
    write_crosswalk(workbook_path, "Official One")
    assert crosswalk_importer.sync_crosswalk_if_changed(workbook_path, db_path=database_path)

    postgres = FakePostgresConnection()
    postgres.fail_next_student_sync = True
    monkeypatch.setattr(crosswalk_importer, "is_postgresql_configured", lambda: True)
    monkeypatch.setattr(crosswalk_importer, "database_connection", route_connections(postgres))

    with pytest.raises(RuntimeError, match="PostgreSQL sync failure"):
        crosswalk_importer.sync_crosswalk_if_changed(workbook_path, db_path=database_path)
    assert not postgres.metadata
    assert crosswalk_importer.sync_crosswalk_if_changed(workbook_path, db_path=database_path)
    assert not crosswalk_importer.sync_crosswalk_if_changed(workbook_path, db_path=database_path)
    assert postgres.student_rows[(1, "Jordan A")][5] is True


def test_bundled_sync_does_not_record_changed_hash_when_postgres_fails(tmp_path, monkeypatch):
    """Keep the last successful hash so a failed update is retried."""
    database_path = tmp_path / "students.sqlite"
    workbook_path = tmp_path / "crosswalk.xlsx"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    crosswalk_importer.initialize_roster_database(db_path=database_path)
    postgres = FakePostgresConnection()
    monkeypatch.setattr(crosswalk_importer, "is_postgresql_configured", lambda: True)
    monkeypatch.setattr(crosswalk_importer, "database_connection", route_connections(postgres))
    write_crosswalk(workbook_path, "Official One")
    assert crosswalk_importer.sync_crosswalk_if_changed(workbook_path, db_path=database_path)
    old_hash = postgres.metadata["crosswalk_sha256"]

    write_crosswalk(workbook_path, "Official One", "Withdrawn")
    postgres.fail_next_student_sync = True
    with pytest.raises(RuntimeError, match="PostgreSQL sync failure"):
        crosswalk_importer.sync_crosswalk_if_changed(workbook_path, db_path=database_path)
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT value FROM sync_metadata").fetchone() == (old_hash,)
    assert postgres.metadata["crosswalk_sha256"] == old_hash
    assert crosswalk_importer.sync_crosswalk_if_changed(workbook_path, db_path=database_path)
    assert postgres.student_rows[(1, "Jordan A")][5] is False


def test_import_uses_enrollment_status_for_sqlite_and_postgresql(
    tmp_path,
    monkeypatch,
):
    """Verify Enrollment Status sets is_active in SQLite and PostgreSQL and preserves UUIDs."""
    database_path = tmp_path / "students.sqlite"
    workbook_path = tmp_path / "crosswalk.xlsx"
    postgres_connection = FakePostgresConnection()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(init_student_db, "DB_PATH", database_path)
    monkeypatch.setattr(import_student_crosswalk, "DB_PATH", database_path)
    monkeypatch.setattr(import_student_crosswalk, "WORKBOOK_PATH", workbook_path)
    monkeypatch.setattr(import_student_crosswalk, "is_postgresql_configured", lambda: True)
    monkeypatch.setattr(
        import_student_crosswalk,
        "database_connection",
        route_connections(postgres_connection),
    )

    init_student_db.initialize_database()

    wb = Workbook()
    ws = wb.active
    ws.title = import_student_crosswalk.SHEET_NAME
    ws.append(import_student_crosswalk.COLUMNS)
    ws.append(("REG-0000000001", "Official One", "Jordan A", "SONYC1", " enrolled "))
    ws.append(("REG-0000000002", "Official Two", "Casey B", "SONYC1", "Withdrawn"))
    wb.save(workbook_path)

    import_student_crosswalk.import_crosswalk()

    with sqlite3.connect(database_path) as conn:
        sqlite_rows = dict(
            conn.execute(
                "SELECT internal_roster_name, is_active FROM students"
            ).fetchall()
        )
        casey_uuid = conn.execute(
            "SELECT student_uuid FROM students WHERE internal_roster_name = ?",
            ("Casey B",),
        ).fetchone()[0]

    assert sqlite_rows == {"Jordan A": 1, "Casey B": 0}
    assert postgres_connection.student_rows[(1, "Jordan A")][5] is True
    assert postgres_connection.student_rows[(1, "Casey B")][5] is False

    # Re-enroll Casey B and verify the existing UUID is preserved in both DBs.
    wb = Workbook()
    ws = wb.active
    ws.title = import_student_crosswalk.SHEET_NAME
    ws.append(import_student_crosswalk.COLUMNS)
    ws.append(("REG-0000000001", "Official One", "Jordan A", "SONYC1", "Withdrawn"))
    ws.append(("REG-0000000002", "Official Two", "Casey B", "SONYC1", "Enrolled"))
    wb.save(workbook_path)

    import_student_crosswalk.import_crosswalk()

    with sqlite3.connect(database_path) as conn:
        sqlite_rows = dict(
            conn.execute(
                "SELECT internal_roster_name, is_active FROM students"
            ).fetchall()
        )
        preserved_casey_uuid = conn.execute(
            "SELECT student_uuid FROM students WHERE internal_roster_name = ?",
            ("Casey B",),
        ).fetchone()[0]

    assert sqlite_rows == {"Jordan A": 0, "Casey B": 1}
    assert preserved_casey_uuid == casey_uuid
    assert postgres_connection.student_rows[(1, "Jordan A")][5] is False
    assert postgres_connection.student_rows[(1, "Casey B")][5] is True
    assert postgres_connection.student_rows[(1, "Casey B")][0] == uuid.UUID(casey_uuid)


def test_import_rejects_missing_enrollment_status_column(tmp_path, monkeypatch):
    """Verify both importers reject workbooks missing the Enrollment Status header."""
    database_path = tmp_path / "students.sqlite"
    workbook_path = tmp_path / "crosswalk.xlsx"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(init_student_db, "DB_PATH", database_path)
    monkeypatch.setattr(import_student_crosswalk, "DB_PATH", database_path)
    monkeypatch.setattr(import_student_crosswalk, "WORKBOOK_PATH", workbook_path)

    init_student_db.initialize_database()

    wb = Workbook()
    ws = wb.active
    ws.title = import_student_crosswalk.SHEET_NAME
    ws.append(["DYCD ID", "DYCD Name", "Internal Roster Name", "Group"])
    ws.append(["REG-0000000001", "Official One", "Jordan A", "SONYC1"])
    wb.save(workbook_path)

    with pytest.raises(ValueError, match="Enrollment Status"):
        import_student_crosswalk.import_crosswalk()

    with pytest.raises(ValueError, match="Enrollment Status"):
        crosswalk_importer.import_crosswalk_file(workbook_path, db_path=database_path)


def test_crosswalk_importer_respects_enrollment_status_and_syncs_postgres(
    tmp_path,
    monkeypatch,
):
    """Verify bundled crosswalk_importer updates is_active in SQLite and PostgreSQL."""
    database_path = tmp_path / "students.sqlite"
    workbook_path = tmp_path / "crosswalk.xlsx"
    postgres_connection = FakePostgresConnection()
    monkeypatch.delenv("DATABASE_URL", raising=False)

    crosswalk_importer.initialize_roster_database(db_path=database_path)
    monkeypatch.setattr(crosswalk_importer, "is_postgresql_configured", lambda: True)
    monkeypatch.setattr(
        crosswalk_importer,
        "database_connection",
        route_connections(postgres_connection),
    )

    wb = Workbook()
    ws = wb.active
    ws.title = "Student DB"
    ws.append(crosswalk_importer.REQUIRED_COLUMNS)
    ws.append(("REG-0000000001", "Official One", "Jordan A", "SONYC1", "Enrolled"))
    ws.append(("REG-0000000002", "Official Two", "Casey B", "SONYC1", "Dropped"))
    wb.save(workbook_path)

    imported_count = crosswalk_importer.import_crosswalk_file(
        workbook_path, db_path=database_path
    )
    assert imported_count == 2

    with sqlite3.connect(database_path) as conn:
        sqlite_rows = dict(
            conn.execute(
                "SELECT internal_roster_name, is_active FROM students"
            ).fetchall()
        )

    assert sqlite_rows == {"Jordan A": 1, "Casey B": 0}
    assert postgres_connection.student_rows[(1, "Jordan A")][5] is True
    assert postgres_connection.student_rows[(1, "Casey B")][5] is False

