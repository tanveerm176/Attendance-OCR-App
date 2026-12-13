"""Load the DYCD-to-internal-name crosswalk from Excel into the local SQLite DB.

The workbook is expected at ``data/DYCD_OCR_Crosswalk.xlsx`` with a worksheet
named ``Student DB``. Each populated row must provide a DYCD ID, DYCD name,
internal roster name, and group.

The group and internal roster name together identify a student for repeat
imports. Existing records are updated in place so their generated UUIDs remain
stable if a DYCD ID or DYCD name changes. Student details are never printed;
validation errors identify only the worksheet row and field that need attention.
"""

from pathlib import Path
import sqlite3
import uuid

from openpyxl import load_workbook


# Resolve paths from this script so it works regardless of the terminal's
# current directory, as long as it is run from the project environment.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DB_PATH = PROJECT_ROOT / "data" / "student_roster.sqlite"
WORKBOOK_PATH = PROJECT_ROOT / "data" / "DYCD_OCR_Crosswalk.xlsx"
SHEET_NAME = "Student DB"
# Keep the expected workbook fields centralized for both header checks and row
# extraction. Additional workbook columns are allowed and ignored.
COLUMNS = ("DYCD ID", "DYCD Name", "Internal Roster Name", "Group")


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


def import_crosswalk() -> None:
    """Validate and import all workbook records in a single database transaction.

    The workbook is checked before student rows are written. Each group name
    must already exist in the ``rosters`` table, and duplicate group/name keys
    in the workbook are rejected. The database's unique constraint then makes
    repeated imports idempotent: matching records have their DYCD ID and name
    updated while their existing UUID remains unchanged.

    Raises:
        FileNotFoundError: If the database or crosswalk workbook is missing.
        ValueError: If the worksheet, headers, or row values are invalid.
        RuntimeError: If the database has not been seeded with roster groups.
        sqlite3.Error: If SQLite cannot read or update the database.
    """
    # The initializer creates both tables and seeds the supported groups.
    if not DB_PATH.is_file():
        raise FileNotFoundError("Initialize the database before importing the workbook.")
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
            # letter casing before SQLite's case-sensitive unique check.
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

    with sqlite3.connect(DB_PATH) as connection:
        # SQLite foreign-key enforcement is configured for each new connection.
        connection.execute("PRAGMA foreign_keys = ON")
        # Translate workbook group labels into database roster IDs for the
        # students' foreign-key column.
        roster_ids = dict(
            connection.execute(
                "SELECT roster_name, roster_id FROM rosters"
            ).fetchall()
        )
        if not roster_ids:
            raise RuntimeError("No rosters found; initialize the database first.")

        # Validate all group references before attempting any writes. If a
        # later database operation fails, the connection context rolls back
        # the transaction instead of leaving a partially imported workbook.
        for row_number, _, _, _, group_name in records:
            if group_name not in roster_ids:
                raise ValueError(
                    f"Unknown Group at worksheet row {row_number}."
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
            ON CONFLICT (roster_id, internal_roster_name) DO UPDATE SET
                dycd_id = excluded.dycd_id,
                dycd_name = excluded.dycd_name
            """,
            # A UUID is supplied for every candidate insert. On conflict, the
            # UPDATE intentionally does not assign student_uuid, preserving the
            # UUID already stored for that roster/name pair.
            [
                (
                    str(uuid.uuid4()),
                    dycd_id,
                    dycd_name,
                    internal_name,
                    roster_ids[group_name],
                )
                for _, dycd_id, dycd_name, internal_name, group_name in records
            ],
        )

    # Report the number of source records processed without exposing their
    # names or IDs in terminal output.
    print(f"Imported or updated {len(records)} student records.")


if __name__ == "__main__":
    # Allow this file to be run directly with:
    #     py -3 scripts/import_student_crosswalk.py
    import_crosswalk()