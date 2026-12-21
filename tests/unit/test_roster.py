from contextlib import contextmanager
import sqlite3
from pathlib import Path

import pytest

from attendance_ocr_app.input_output.loaders import roster_loader as roster


@pytest.fixture(autouse=True)
def _disable_synthetic_roster_override(monkeypatch):
    """Isolate roster unit tests from local .env overrides."""
    monkeypatch.setattr(roster, "SYNTHETIC_ROSTER_PATH", None)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ROSTER_DB_PATH", raising=False)


class FakeResult:
    def __init__(self, rows=()):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class FakePostgresConnection:
    def __init__(self):
        self.queries = []

    def execute(self, query, parameters=()):
        self.queries.append((query, parameters))
        if "SELECT roster_id" in query:
            return FakeResult([(7,)])
        return FakeResult([("Casey B",), ("Jordan A",)])


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE rosters (
                roster_id INTEGER PRIMARY KEY,
                roster_name TEXT NOT NULL UNIQUE
            );
            CREATE TABLE students (
                student_uuid TEXT PRIMARY KEY NOT NULL,
                dycd_id TEXT NOT NULL,
                dycd_name TEXT NOT NULL,
                internal_roster_name TEXT NOT NULL,
                roster_id INTEGER NOT NULL REFERENCES rosters(roster_id),
                is_active INTEGER NOT NULL DEFAULT 1,
                UNIQUE (roster_id, internal_roster_name)
            );
        """)
        connection.executemany(
            "INSERT INTO rosters (roster_id, roster_name) VALUES (?, ?)",
            [(1, "SONYC1"), (2, "SONYC2")],
        )
        connection.executemany(
            """
            INSERT INTO students (
                student_uuid,
                dycd_id,
                dycd_name,
                internal_roster_name,
                roster_id,
                is_active
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                ("uuid-1", "REG-0000000001", "Official One", "Jordan A", 1, 1),
                ("uuid-2", "REG-0000000002", "Official Two", "Casey B", 1, 1),
                ("uuid-3", "REG-0000000003", "Official Three", "Morgan C", 2, 1),
                ("uuid-4", "REG-0000000004", "Dropped Student", "Inactive D", 1, 0),
            ],
        )


def test_build_roster_returns_only_names_for_requested_group(tmp_path, monkeypatch):
    database_path = tmp_path / "students.sqlite"
    create_database(database_path)
    monkeypatch.setattr(roster, "ROSTER_DB_PATH", database_path)

    names = roster.build_roster(group_name="SONYC1")

    assert names == ["Casey B", "Jordan A"]


def test_build_roster_uses_roster_db_path_env_override(tmp_path, monkeypatch):
    """Verify ROSTER_DB_PATH env var overrides the default SQLite path."""
    default_db = tmp_path / "default.sqlite"
    override_db = tmp_path / "synthetic_student_roster.sqlite"
    create_database(override_db)

    monkeypatch.setattr(roster, "ROSTER_DB_PATH", default_db)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ROSTER_DB_PATH", str(override_db))

    names = roster.build_roster(group_name="SONYC1")

    assert names == ["Casey B", "Jordan A"]


def test_build_roster_rejects_unknown_database_group(tmp_path, monkeypatch):
    database_path = tmp_path / "students.sqlite"
    create_database(database_path)
    monkeypatch.setattr(roster, "ROSTER_DB_PATH", database_path)

    with pytest.raises(ValueError, match="No roster group named"):
        roster.build_roster(group_name="UNKNOWN")


def test_build_roster_rejects_group_without_students(tmp_path, monkeypatch):
    database_path = tmp_path / "students.sqlite"
    create_database(database_path)
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "INSERT INTO rosters (roster_id, roster_name) VALUES (?, ?)",
            (3, "SONYC3"),
        )
    monkeypatch.setattr(roster, "ROSTER_DB_PATH", database_path)

    with pytest.raises(ValueError, match="No students found"):
        roster.build_roster(group_name="SONYC3")


def test_build_roster_keeps_explicit_text_file_override(tmp_path):
    text_roster = tmp_path / "custom_roster.txt"
    text_roster.write_text("Student One\nStudent Two\n", encoding="utf-8")

    assert roster.build_roster(roster_path=text_roster) == [
        "Student One",
        "Student Two",
    ]


def test_build_roster_requires_a_group_when_no_text_file_is_given():
    with pytest.raises(ValueError, match="A roster group is required"):
        roster.build_roster()


def test_build_roster_uses_postgresql_parameters_and_case_insensitive_order(
    monkeypatch,
):
    connection = FakePostgresConnection()

    @contextmanager
    def fake_database_connection(**_kwargs):
        yield connection

    monkeypatch.setattr(roster, "is_postgresql_configured", lambda: True)
    monkeypatch.setattr(
        roster,
        "database_connection",
        fake_database_connection,
    )

    assert roster.build_roster(group_name="SONYC1") == ["Casey B", "Jordan A"]

    roster_query, roster_parameters = connection.queries[0]
    students_query, student_parameters = connection.queries[1]
    assert "roster_name = %s" in roster_query
    assert roster_parameters == ("SONYC1",)
    assert "roster_id = %s" in students_query
    assert "ORDER BY LOWER(internal_roster_name)" in students_query
    assert student_parameters == (7,)


def test_build_roster_uses_synthetic_roster_path_override(tmp_path, monkeypatch):
    synthetic_roster = tmp_path / "Synthetic_Roster.txt"
    synthetic_roster.write_text("Adams, Victoria\nBailey, Samantha\n", encoding="utf-8")
    monkeypatch.setattr(roster, "SYNTHETIC_ROSTER_PATH", synthetic_roster)

    assert roster.build_roster(group_name="SONYC1") == [
        "Adams Victoria",
        "Bailey Samantha",
    ]

