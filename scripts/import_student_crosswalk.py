"""Import the Excel crosswalk into SQLite and synchronize PostgreSQL when set.

The workbook is expected at ``data/DYCD_OCR_Crosswalk.xlsx`` with a worksheet
named ``Student DB``. Each populated row must provide a DYCD ID, DYCD name,
internal roster name, group, and enrollment status.

The group and internal roster name together identify a student for repeat
imports. Existing records are updated in place so their generated UUIDs remain
stable if a DYCD ID, DYCD name, or enrollment status changes. Student details
are never printed; validation errors identify only the worksheet row and field
that need attention.
"""

import hashlib
from pathlib import Path
import uuid

from openpyxl import load_workbook

from attendance_ocr_app.database import (
    database_connection,
    is_postgresql_configured,
    sql_placeholder,
)


# Resolve paths from this script so it works regardless of the terminal's
# current directory, as long as it is run from the project environment.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
# DB_PATH = PROJECT_ROOT / "data" / "student_roster.sqlite"
DB_PATH = PROJECT_ROOT / "data" / "synthetic_roster.sqlite"
WORKBOOK_PATH = PROJECT_ROOT / "data" /"attendance_scans_synthetic"/"Crosswalk_Files"/"DYCD_SignIn_Crosswalk.xlsx"
SHEET_NAME = "Student DB"
# Keep the expected workbook fields centralized for both header checks and row
# extraction. Additional workbook columns are allowed and ignored.
COLUMNS = (
    "DYCD ID",
    "DYCD Name",
    "Internal Roster Name",
    "Group",
    "Enrollment Status",
)

ACTIVE_ENROLLMENT_STATUS = "enrolled"


def parse_enrollment_status(status: str) -> int:
    """Convert an Excel ``Enrollment Status`` cell into a SQLite ``is_active`` flag.

    Args:
        status: Non-empty enrollment status string from the crosswalk workbook.

    Returns:
        ``1`` when the status is ``"Enrolled"`` (case-insensitive, ignoring
        surrounding whitespace), or ``0`` for any other status such as
        ``"Withdrawn"`` or ``"Inactive"``.
    """
    return 1 if status.strip().casefold() == ACTIVE_ENROLLMENT_STATUS else 0


def required_text(value: object, row_number: int, column: str) -> str:
    """Validate and normalize one required workbook cell as text.

    DYCD IDs must already be text in Excel. Requiring that representation
    avoids silently changing an identifier that Excel may otherwise interpret
    as a number (and potentially strip leading zeroes from).

    Args:
        value: Raw cell value returned by openpyxl.
        row_number: One-based worksheet row number, used in validation errors.
        column: Required column name, used in validation errors.

    Returns:
        The cell's non-empty, whitespace-trimmed string value.

    Raises:
        ValueError: If the cell is empty or a DYCD ID is not stored as text.
    """
    if value is None:
        raise ValueError(f"Missing {column} at worksheet row {row_number}.")

    if column == "DYCD ID" and not isinstance(value, str):
        raise ValueError(
            f"DYCD ID at worksheet row {row_number} must be stored as text."
        )

    text = str(value).strip()
    if not text:
        raise ValueError(f"Missing {column} at worksheet row {row_number}.")
    return text


def _import_records_to_sqlite(
    records: list[tuple[int, str, str, str, str, str]],
) -> None:
    """Apply validated workbook rows to SQLite without changing existing UUIDs."""
    with database_connection(backend="sqlite", sqlite_path=DB_PATH) as connection:
        roster_ids = dict(
            connection.execute(
                "SELECT roster_name, roster_id FROM rosters"
            ).fetchall()
        )
        if not roster_ids:
            raise RuntimeError("No rosters found; initialize the database first.")

        for row_number, _, _, _, group_name, _ in records:
            if group_name not in roster_ids:
                raise ValueError(f"Unknown Group at worksheet row {row_number}.")

        connection.cursor().executemany(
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
            ON CONFLICT (roster_id, internal_roster_name) DO UPDATE SET
                dycd_id = excluded.dycd_id,
                dycd_name = excluded.dycd_name,
                is_active = excluded.is_active
            """,
            [
                (
                    str(uuid.uuid4()),
                    dycd_id,
                    dycd_name,
                    internal_name,
                    roster_ids[group_name],
                    parse_enrollment_status(enrollment_status),
                )
                for (
                    _,
                    dycd_id,
                    dycd_name,
                    internal_name,
                    group_name,
                    enrollment_status,
                ) in records
            ],
        )

        # Mark students who are no longer present in the crosswalk workbook as
        # inactive instead of deleting them, preserving their canonical UUIDs.
        present_keys = {
            (roster_ids[group_name], internal_name)
            for _, _, _, internal_name, group_name, _ in records
        }
        existing_active = connection.execute(
            "SELECT student_uuid, roster_id, internal_roster_name FROM students WHERE is_active = 1"
        ).fetchall()
        inactive_uuids = [
            (student_uuid,)
            for student_uuid, roster_id, internal_name in existing_active
            if (roster_id, internal_name) not in present_keys
        ]
        if inactive_uuids:
            connection.cursor().executemany(
                "UPDATE students SET is_active = 0 WHERE student_uuid = ?",
                inactive_uuids,
            )


def _sync_sqlite_to_postgresql() -> int:
    """Upsert all SQLite students into PostgreSQL with their canonical UUIDs."""
    with database_connection(backend="sqlite", sqlite_path=DB_PATH) as connection:
        students = connection.execute(
            """
            SELECT
                students.student_uuid,
                students.dycd_id,
                students.dycd_name,
                students.internal_roster_name,
                rosters.roster_name,
                students.is_active
            FROM students
            JOIN rosters USING (roster_id)
            """
        ).fetchall()

    if not students:
        return 0

    with database_connection(backend="postgresql") as connection:
        roster_ids = dict(
            connection.execute(
                "SELECT roster_name, roster_id FROM rosters"
            ).fetchall()
        )
        if not roster_ids:
            raise RuntimeError(
                "No PostgreSQL rosters found; initialize the database first."
            )

        missing_groups = sorted(
            {student[4] for student in students} - roster_ids.keys()
        )
        if missing_groups:
            raise RuntimeError(
                "PostgreSQL is missing roster groups: "
                + ", ".join(missing_groups)
            )

        placeholder = sql_placeholder(connection)
        connection.cursor().executemany(
            f"""
            INSERT INTO students (
                student_uuid,
                dycd_id,
                dycd_name,
                internal_roster_name,
                roster_id,
                is_active
            )
            VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder})
            ON CONFLICT (roster_id, internal_roster_name) DO UPDATE SET
                student_uuid = excluded.student_uuid,
                dycd_id = excluded.dycd_id,
                dycd_name = excluded.dycd_name,
                is_active = excluded.is_active
            """,
            [
                (
                    uuid.UUID(student_uuid),
                    dycd_id,
                    dycd_name,
                    internal_name,
                    roster_ids[group_name],
                    bool(is_active),
                )
                for (
                    student_uuid,
                    dycd_id,
                    dycd_name,
                    internal_name,
                    group_name,
                    is_active,
                ) in students
            ],
        )

    return len(students)


def compute_file_hash(file_path: Path) -> str:
    """Return the hexadecimal SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with open(file_path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sync_crosswalk_if_changed(
    workbook_path: Path | None = None,
    *,
    sheet_name: str | None = None,
    db_path: Path | None = None,
) -> bool:
    """Import the crosswalk workbook only when its SHA-256 hash has changed.

    This allows startup or scheduled syncs to skip redundant Excel parsing and
    database writes when the workbook has not been modified since the last run.

    Args:
        workbook_path: Optional override for ``WORKBOOK_PATH``.
        sheet_name: Optional override for ``SHEET_NAME``.
        db_path: Optional override for ``DB_PATH``.

    Returns:
        ``True`` if an import ran because the workbook was new or modified, or
        ``False`` if the stored hash already matched.
    """
    global DB_PATH, WORKBOOK_PATH, SHEET_NAME

    target_db = db_path or DB_PATH
    target_workbook = workbook_path or WORKBOOK_PATH
    target_sheet = sheet_name or SHEET_NAME

    if not target_db.is_file():
        raise FileNotFoundError(
            "Initialize the SQLite database before importing the workbook."
        )
    if not target_workbook.is_file():
        raise FileNotFoundError(f"Workbook not found: {target_workbook}")

    current_hash = compute_file_hash(target_workbook)

    with database_connection(backend="sqlite", sqlite_path=target_db) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS sync_metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        row = connection.execute(
            "SELECT value FROM sync_metadata WHERE key = 'crosswalk_sha256'"
        ).fetchone()
        if row is not None and row[0] == current_hash:
            return False

    previous_db, previous_workbook, previous_sheet = DB_PATH, WORKBOOK_PATH, SHEET_NAME
    try:
        DB_PATH = target_db
        WORKBOOK_PATH = target_workbook
        SHEET_NAME = target_sheet
        import_crosswalk()
    finally:
        DB_PATH, WORKBOOK_PATH, SHEET_NAME = previous_db, previous_workbook, previous_sheet

    with database_connection(backend="sqlite", sqlite_path=target_db) as connection:
        connection.execute(
            """
            INSERT INTO sync_metadata (key, value)
            VALUES ('crosswalk_sha256', ?)
            ON CONFLICT (key) DO UPDATE SET value = excluded.value
            """,
            (current_hash,),
        )

    return True


def import_crosswalk() -> None:
    """Validate the workbook, update SQLite, and synchronize PostgreSQL if configured.

    The workbook is checked before student rows are written. Each group name
    must already exist in the ``rosters`` table, and duplicate group/name keys
    in the workbook are rejected. SQLite is the UUID authority: its import
    generates UUIDs only for new students, then PostgreSQL is synchronized from
    the committed SQLite rows. If PostgreSQL sync fails, rerunning this
    operation safely retries without changing those UUIDs.

    Raises:
        FileNotFoundError: If the database or crosswalk workbook is missing.
        ValueError: If the worksheet, headers, or row values are invalid.
        RuntimeError: If either database has not been seeded with roster groups.
        Database driver errors: If the configured database cannot be read or updated.
    """
    # SQLite remains the source of UUIDs even when PostgreSQL is selected.
    if not DB_PATH.is_file():
        raise FileNotFoundError(
            "Initialize the SQLite database before importing the workbook."
        )
    if not WORKBOOK_PATH.is_file():
        raise FileNotFoundError(f"Workbook not found: {WORKBOOK_PATH}")

    # Read-only mode avoids loading the entire workbook into memory. data_only
    # reads cached formula results rather than formula expressions.
    workbook = load_workbook(WORKBOOK_PATH, read_only=True, data_only=True)
    try:
        if SHEET_NAME not in workbook.sheetnames:
            raise ValueError(f"Worksheet not found: {SHEET_NAME}")

        sheet = workbook[SHEET_NAME]
        header_row = next(
            sheet.iter_rows(min_row=1, max_row=1, values_only=True),
            None,
        )
        if header_row is None:
            raise ValueError("The worksheet is empty.")

        # Normalize header whitespace, ignore empty trailing columns, and
        # reject duplicate non-empty names to avoid ambiguous column mapping.
        headers = [
            str(value).strip() if value is not None else ""
            for value in header_row
        ]
        nonempty_headers = [header for header in headers if header]
        if len(nonempty_headers) != len(set(nonempty_headers)):
            raise ValueError("The worksheet has duplicate column headers.")

        # Map names to positions rather than relying on a fixed column order.
        column_indexes = {
            header: index
            for index, header in enumerate(headers)
            if header
        }
        # A workbook may contain extra columns, but every required field must
        # be present so records cannot be imported with missing identity data.
        missing_columns = [column for column in COLUMNS if column not in column_indexes]
        if missing_columns:
            raise ValueError(
                "Missing required column headers: " + ", ".join(missing_columns)
            )

        records = []
        seen_keys = set()

        # Begin after the header row. Blank spacer rows are harmless and skipped;
        # partially populated rows are validated and rejected below.
        for row_number, row in enumerate(
            sheet.iter_rows(min_row=2, values_only=True),
            start=2,
        ):
            values = {
                column: row[column_indexes[column]]
                if column_indexes[column] < len(row)
                else None
                for column in COLUMNS
            }

            # Ignore fully empty rows while treating a row with even one field
            # filled in as a student record that must pass full validation.
            if all(
                value is None or (isinstance(value, str) and not value.strip())
                for value in values.values()
            ):
                continue

            record = tuple(
                required_text(values[column], row_number, column)
                for column in COLUMNS
            )
            internal_name = record[2]
            group_name = record[3]
            # Case-fold the pair to detect duplicates that differ only by
            # letter casing before the database's case-sensitive unique check.
            key = (group_name.casefold(), internal_name.casefold())

            if key in seen_keys:
                raise ValueError(
                    "Duplicate Group and Internal Roster Name at "
                    f"worksheet row {row_number}."
                )

            seen_keys.add(key)
            records.append((row_number, *record))
    finally:
        # Close the workbook even when header or row validation raises.
        workbook.close()

    if not records:
        raise ValueError("No student rows were found in the worksheet.")

    _import_records_to_sqlite(records)
    if is_postgresql_configured():
        synchronized_count = _sync_sqlite_to_postgresql()
        print(f"Synchronized {synchronized_count} student records to PostgreSQL.")

    # Report the number of source records processed without exposing their
    # names or IDs in terminal output.
    print(f"Imported or updated {len(records)} student records.")


if __name__ == "__main__":
    # Allow this file to be run directly with:
    #     py -3 scripts/import_student_crosswalk.py
    import_crosswalk()