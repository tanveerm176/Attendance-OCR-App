import sqlite3
from pathlib import Path

import pytest

from attendance_ocr_app.io.input import roster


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
                roster_id
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                ("uuid-1", "REG-0000000001", "Official One", "Jordan A", 1),
                ("uuid-2", "REG-0000000002", "Official Two", "Casey B", 1),
                ("uuid-3", "REG-0000000003", "Official Three", "Morgan C", 2),
            ],
        )


def test_build_roster_returns_only_names_for_requested_group(tmp_path, monkeypatch):
    database_path = tmp_path / "students.sqlite"
    create_database(database_path)
    monkeypatch.setattr(roster, "ROSTER_DB_PATH", database_path)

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
