"""Load the internal student names used by attendance OCR reconciliation.

The normal source is the configured SQLite or PostgreSQL database. The
selected attendance folder's name identifies the roster group, and only that
group's internal sign-in-sheet names are returned to the OCR pipeline. DYCD
IDs and official DYCD names remain in the database and are not exposed through
these loaders.

An explicit text-file path is also supported for legacy workflows and
one-off roster overrides.
"""

import os
import re
from pathlib import Path

from attendance_ocr_app.database import (
    database_connection,
    is_postgresql_connection,
    is_postgresql_configured,
    sql_placeholder,
)

# Resolve the repository root in both a source checkout (where the package is
# under ``src``) and an editable installation of the package.
_package_root = Path(__file__).resolve().parents[3]
if _package_root.name == "src":
    _package_root = _package_root.parent

# The database is local application data and is intentionally not bundled with
# the source package or committed to the repository.
ROSTER_DB_PATH = _package_root / "data" / "student_roster.sqlite"

"SECTION FOR USING SYNTHETIC ROSTER TXT FILE"
# Optional text-file override for synthetic/local testing. Uncomment the second
# line to pull from Synthetic_Roster.txt instead of the database.
SYNTHETIC_ROSTER_PATH: Path | None = None
# SYNTHETIC_ROSTER_PATH = _package_root / "data" / "attendance_scans_synthetic" / "SONYC1" / "Synthetic_Roster.txt"


def _resolve_roster_db_path() -> Path:
    """Return the SQLite roster database path, honoring ``ROSTER_DB_PATH`` if set.

    When the ``ROSTER_DB_PATH`` environment variable (or ``.env`` entry) is
    non-empty, relative paths are resolved against the repository root so
    settings like ``ROSTER_DB_PATH=data/synthetic_student_roster.sqlite`` work
    from any working directory. Otherwise, the module-level ``ROSTER_DB_PATH``
    default is returned.
    """
    env_db_path = os.environ.get("ROSTER_DB_PATH", "").strip()
    if env_db_path:
        configured = Path(env_db_path)
        if not configured.is_absolute():
            return _package_root / configured
        return configured
    return ROSTER_DB_PATH


def build_roster(
    roster_path: Path | None = None,
    *,
    group_name: str | None = None,
) -> list[str]:
    """Load the roster names used to match OCR output and review uncertain rows.

    Database mode is the normal mode: callers supply the roster group, usually
    taken from the name of the selected attendance folder. SQLite is the
    default database; setting ``DATABASE_URL`` selects PostgreSQL. The text-file
    path is a compatibility override for callers that already have a plain
    roster file. Exactly one source must be selected.

    Only internal sign-in-sheet names are returned. The database query does not
    retrieve DYCD IDs or official DYCD names, keeping those fields out of OCR
    matching and manual-review interfaces.

    Args:
        roster_path: Optional path to a legacy/custom text roster. If supplied,
            the file is loaded instead of querying the database.
        group_name: Name of the roster group to load from the database, such as
            ``SONYC1``. Required when ``roster_path`` is not supplied.

    Returns:
        A list of internal sign-in-sheet names. Database-backed results are
        ordered alphabetically without regard to letter case; text-file results
        retain their original line order.

    Raises:
        ValueError: If both sources are supplied, neither source is selected,
            the requested database group does not exist, or it has no students.
        FileNotFoundError: If the specified text file or default SQLite
            database does not exist.
        Database driver errors: If the configured database cannot be queried.
    """
    if SYNTHETIC_ROSTER_PATH is not None:
        return _build_text_roster(SYNTHETIC_ROSTER_PATH)

    # Reject ambiguous calls instead of silently choosing one source.
    if roster_path is not None and group_name is not None:
        raise ValueError("Provide either a text roster path or a group name, not both.")

    # The explicit text-file mode remains available for legacy batch usage.
    if roster_path is not None:
        return _build_text_roster(roster_path)

    # A missing or whitespace-only folder name cannot identify a database
    # roster, so report it before attempting to open the database.
    if group_name is None or not group_name.strip():
        raise ValueError("A roster group is required when loading from the database.")

    return _build_database_roster(group_name.strip())


def _build_text_roster(roster_path: Path) -> list[str]:
    """Read one internal roster name per line from a text file.

    Commas and line-ending characters are removed to preserve the established
    text-roster format; surrounding whitespace is then stripped. Line order is
    retained for callers that rely on the file's presentation order.

    Args:
        roster_path: Text file containing one roster entry per line.

    Returns:
        The cleaned names in the same order as the source file.

    Raises:
        FileNotFoundError: If the requested text roster file does not exist.
        UnicodeError: If the file cannot be decoded as UTF-8.
    """
    student_roster: list[str] = []

    with open(roster_path, "r", encoding="utf-8") as file:
        for line in file:
            # Preserve the existing cleanup behavior for legacy roster files.
            cleaned_name = re.sub(r"[\n\r,]", "", line)
            student_roster.append(cleaned_name.strip())

    return student_roster


def _build_database_roster(group_name: str) -> list[str]:
    """Return internal sign-in-sheet names for one group from the configured database.

    The group label is resolved through ``rosters`` and its generated
    ``roster_id`` is used to select students. The query intentionally selects
    only ``internal_roster_name``; DYCD identifiers and official names are not
    needed for OCR reconciliation.

    Args:
        group_name: Exact group label stored in the ``rosters`` table.

    Returns:
        The group's internal names, sorted case-insensitively for stable
        ordering in matching and review interfaces.

    Raises:
        FileNotFoundError: If the default SQLite database has not been initialized.
        ValueError: If the group is unknown or has no student rows.
        Database driver errors: If the configured database cannot be queried.
    """
    db_path = _resolve_roster_db_path()

    # Avoid sqlite3.connect creating an empty database when setup/import has
    # not been run; give the operator the required setup commands instead.
    if not is_postgresql_configured() and not db_path.is_file():
        raise FileNotFoundError(
            "Student roster database not found. Run "
            "scripts/init_student_db.py and scripts/import_student_crosswalk.py "
            f"before processing attendance sheets: {db_path}"
        )

    with database_connection(sqlite_path=db_path) as connection:
        placeholder = sql_placeholder(connection)
        # Bind the folder-derived group label as a query parameter rather than
        # interpolating it into SQL.
        roster_row = connection.execute(
            f"SELECT roster_id FROM rosters WHERE roster_name = {placeholder}",
            (group_name,),
        ).fetchone()
        if roster_row is None:
            raise ValueError(f"No roster group named {group_name!r} in the database.")

        # Return only active internal names and define deterministic order for
        # the roster presented to fuzzy matching and the manual-review GUI.
        order_expression = (
            "internal_roster_name COLLATE NOCASE"
            if placeholder == "?"
            else "LOWER(internal_roster_name)"
        )
        active_literal = "TRUE" if is_postgresql_connection(connection) else "1"
        students = connection.execute(
            f"""
            SELECT internal_roster_name
            FROM students
            WHERE roster_id = {placeholder} AND is_active = {active_literal}
            ORDER BY {order_expression}
            """,
            (roster_row[0],),
        ).fetchall()

    # An empty group is usually a setup or import problem; fail clearly instead
    # of passing an empty candidate list into OCR reconciliation.
    if not students:
        raise ValueError(f"No students found in roster group {group_name!r}.")

    return [student[0] for student in students]
