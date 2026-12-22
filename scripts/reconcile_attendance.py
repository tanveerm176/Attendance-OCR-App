"""Reconcile DYCD daily attendance against OCR data-auditing Excel output.

This script implements the Stage 2 reconciliation workflow modeled after
``Activity-Daily-Audit-App/demo-data/attendance_audit``:

1. Read the funder/DYCD daily attendance workbook (by default from
   ``data/synthetic_daily_attendance/``).
2. Read the OCR data-auditing workbook (by default the newest ``.xlsx`` in
   ``excel_output/data_auditing/``).
3. Load the ``DYCD ID <-> Internal Roster Name`` crosswalk from the configured
   SQLite/PostgreSQL database (or an explicit ``--crosswalk`` Excel file).
4. Join OCR rows to DYCD IDs via ``Matched Name`` and outer-join against DYCD
   attendance on ``(DYCD ID, Date)``.
5. Write a formatted 3-tab Excel report (``All Results``, ``Issues``,
   ``Summary``) highlighting matches, attendance mismatches, missing records,
   and unmatched roster names.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Sequence

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.worksheet import Worksheet
import pandas as pd

from attendance_ocr_app.database import (
    database_connection,
    is_postgresql_configured,
    sql_placeholder,
)
from attendance_ocr_app.input_output.loaders.roster_loader import resolve_roster_db_path
from attendance_ocr_app.utilities.logging_config import configure_logging

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DYCD_DIR = PROJECT_ROOT / "data" / "synthetic_daily_attendance"
DEFAULT_AUDIT_DIR = PROJECT_ROOT / "excel_output" / "data_auditing"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "excel_output" / "reconciliation"

REPORT_COLUMNS = [
    "Date",
    "DYCD ID",
    "DYCD Name",
    "Internal Roster Name",
    "OCR Matched Name",
    "OCR Raw",
    "DYCD Attendance",
    "OCR Attendance",
    "Result",
    "Roster Merge Status",
    "Attendance Merge Status",
    "Matched Score",
    "OCR Flag",
]

OCR_REQUIRED_COLUMNS = [
    "Date",
    "OCR Raw",
    "Attendance Status",
    "Matched Name",
    "Matched Score",
    "Flag",
]

HEADER_FILL = PatternFill(fill_type="solid", fgColor="1F4E78")
HEADER_FONT = Font(bold=True, color="FFFFFF")
MATCH_FILL = PatternFill(fill_type="solid", fgColor="E2F0D9")
MISMATCH_FILL = PatternFill(fill_type="solid", fgColor="F4CCCC")
REVIEW_FILL = PatternFill(fill_type="solid", fgColor="FCE4D6")
MISSING_FILL = PatternFill(fill_type="solid", fgColor="FFF2CC")
THIN_GRAY_SIDE = Side(style="thin", color="D9E1F2")
CELL_BORDER = Border(
    left=THIN_GRAY_SIDE,
    right=THIN_GRAY_SIDE,
    top=THIN_GRAY_SIDE,
    bottom=THIN_GRAY_SIDE,
)

RESULT_FILLS = {
    "Match": MATCH_FILL,
    "Attendance Mismatch": MISMATCH_FILL,
    "Missing from OCR": MISSING_FILL,
    "Missing from DYCD": MISSING_FILL,
    "Unmatched Roster Name": REVIEW_FILL,
}


def _normalize_id(values: pd.Series) -> pd.Series:
    """Keep student IDs as text and strip spreadsheet-added trailing ``.0``."""
    text_values = values.astype("string").str.strip()
    return text_values.str.replace(r"\.0$", "", regex=True)


def _normalize_name(values: pd.Series) -> pd.Series:
    """Normalize case and internal whitespace for exact crosswalk lookups."""
    text_values = values.astype("string").str.strip()
    single_spaced = text_values.str.replace(r"\s+", " ", regex=True)
    return single_spaced.str.casefold()


def _validate_columns(
    dataframe: pd.DataFrame,
    required_columns: Sequence[str],
    source_name: str,
    sheet_name: str,
) -> None:
    """Raise a descriptive ValueError if any expected column is missing."""
    missing = [col for col in required_columns if col not in dataframe.columns]
    if missing:
        raise ValueError(
            f"{source_name}, worksheet {sheet_name!r}, is missing required "
            f"columns: {', '.join(missing)}."
        )


def read_dycd_attendance(workbook_path: Path) -> pd.DataFrame:
    """Load DYCD daily attendance from Excel and standardize column names.

    Supports both the synthetic DYCD export schema
    (``Date``, ``DYCD ID``, ``DYCD Name``, ``Attendance Status``) and the
    demo-audit schema (``Date``, ``ID``, ``Name``, ``Attendance``).
    """
    if not workbook_path.is_file():
        raise FileNotFoundError(f"DYCD attendance file not found: {workbook_path}")

    frames: list[pd.DataFrame] = []
    with pd.ExcelFile(workbook_path) as workbook:
        if not workbook.sheet_names:
            raise ValueError(f"{workbook_path.name} does not contain any worksheets.")

        for sheet_name in workbook.sheet_names:
            df = pd.read_excel(workbook, sheet_name=sheet_name)
            if df.empty and len(df.columns) == 0:
                continue

            # Map alternate column names to a single canonical schema.
            rename_map = {}
            if "ID" in df.columns and "DYCD ID" not in df.columns:
                rename_map["ID"] = "DYCD ID"
            if "Name" in df.columns and "DYCD Name" not in df.columns:
                rename_map["Name"] = "DYCD Name"
            if "Attendance" in df.columns and "Attendance Status" not in df.columns:
                rename_map["Attendance"] = "Attendance Status"
            if rename_map:
                df = df.rename(columns=rename_map)

            required = ["Date", "DYCD ID", "DYCD Name", "Attendance Status"]
            _validate_columns(df, required, workbook_path.name, sheet_name)

            df = df[required].copy()
            df["Date"] = pd.to_datetime(df["Date"]).dt.normalize()
            df["DYCD ID"] = _normalize_id(df["DYCD ID"])
            df = df.rename(columns={"Attendance Status": "DYCD Attendance"})
            frames.append(df)

    if not frames:
        return pd.DataFrame(columns=["Date", "DYCD ID", "DYCD Name", "DYCD Attendance"])

    combined = pd.concat(frames, ignore_index=True)
    # Drop completely blank spacer rows if any exist.
    combined = combined.dropna(how="all")
    return combined


def read_ocr_audit(workbook_path: Path) -> pd.DataFrame:
    """Load OCR data-auditing rows from ``excel_output/data_auditing/``.

    Reads the ``All Dates`` worksheet when present, or falls back to reading
    all worksheets in the workbook.
    """
    if not workbook_path.is_file():
        raise FileNotFoundError(f"OCR audit file not found: {workbook_path}")

    frames: list[pd.DataFrame] = []
    with pd.ExcelFile(workbook_path) as workbook:
        if not workbook.sheet_names:
            raise ValueError(f"{workbook_path.name} does not contain any worksheets.")

        target_sheets = (
            ["All Dates"]
            if "All Dates" in workbook.sheet_names
            else workbook.sheet_names
        )
        for sheet_name in target_sheets:
            df = pd.read_excel(workbook, sheet_name=sheet_name)
            _validate_columns(df, OCR_REQUIRED_COLUMNS, workbook_path.name, sheet_name)
            df = df[OCR_REQUIRED_COLUMNS].copy()
            df["Date"] = pd.to_datetime(df["Date"]).dt.normalize()
            frames.append(df)

    if not frames:
        return pd.DataFrame(columns=OCR_REQUIRED_COLUMNS)

    combined = pd.concat(frames, ignore_index=True)
    return combined.dropna(how="all")


def load_crosswalk_from_database(group_name: str | None = None) -> pd.DataFrame:
    """Load ``DYCD ID`` and ``Internal Roster Name`` from SQLite or PostgreSQL.

    Args:
        group_name: Optional roster group (e.g. ``SONYC1``) to scope the
            crosswalk lookup when multiple groups exist.
    """
    db_path = resolve_roster_db_path()
    if not is_postgresql_configured() and not db_path.is_file():
        raise FileNotFoundError(
            f"Roster database not found: {db_path}. Initialize/import it first "
            "or pass --crosswalk <path-to-xlsx>."
        )

    with database_connection(sqlite_path=db_path) as connection:
        placeholder = sql_placeholder(connection)
        if group_name:
            rows = connection.execute(
                f"""
                SELECT students.dycd_id, students.internal_roster_name
                FROM students
                JOIN rosters USING (roster_id)
                WHERE rosters.roster_name = {placeholder}
                """,
                (group_name,),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT students.dycd_id, students.internal_roster_name
                FROM students
                """
            ).fetchall()

    if not rows:
        scope_msg = f" for group {group_name!r}" if group_name else ""
        raise ValueError(f"No students found in the roster database{scope_msg}.")

    return pd.DataFrame(rows, columns=["DYCD ID", "Internal Roster Name"])


def load_crosswalk_from_excel(
    crosswalk_path: Path,
    group_name: str | None = None,
) -> pd.DataFrame:
    """Load ``DYCD ID`` and ``Internal Roster Name`` from a crosswalk workbook."""
    if not crosswalk_path.is_file():
        raise FileNotFoundError(f"Crosswalk workbook not found: {crosswalk_path}")

    with pd.ExcelFile(crosswalk_path) as workbook:
        sheet_name = (
            "Student DB"
            if "Student DB" in workbook.sheet_names
            else workbook.sheet_names[0]
        )
        df = pd.read_excel(workbook, sheet_name=sheet_name, dtype={"DYCD ID": str})

    _validate_columns(
        df,
        ["DYCD ID", "Internal Roster Name"],
        crosswalk_path.name,
        sheet_name,
    )
    if group_name and "Group" in df.columns:
        df = df.loc[
            df["Group"].astype("string").str.strip().str.casefold()
            == group_name.strip().casefold()
        ]

    return df[["DYCD ID", "Internal Roster Name"]].copy()


def _prepare_roster(roster: pd.DataFrame) -> pd.DataFrame:
    """Validate and normalize crosswalk rows for exact name-to-ID joins."""
    prepared = roster[["DYCD ID", "Internal Roster Name"]].copy()
    prepared["DYCD ID"] = _normalize_id(prepared["DYCD ID"])
    prepared["_name_key"] = _normalize_name(prepared["Internal Roster Name"])

    blank_ids = prepared["DYCD ID"].isna() | prepared["DYCD ID"].eq("")
    blank_names = prepared["_name_key"].isna() | prepared["_name_key"].eq("")
    if blank_ids.any() or blank_names.any():
        raise ValueError("The crosswalk contains a blank DYCD ID or Internal Roster Name.")

    # Drop exact duplicates in case the same student appears across groups with
    # the same ID, while rejecting conflicting IDs for the same name.
    prepared = prepared.drop_duplicates(subset=["_name_key", "DYCD ID"])
    duplicate_names = prepared["_name_key"].duplicated(keep=False)
    if duplicate_names.any():
        raise ValueError(
            "The crosswalk has duplicate Internal Roster Names with conflicting "
            "DYCD IDs. Pass --group to scope the lookup to one roster group."
        )

    return prepared


def compare_attendance(
    dycd_attendance: pd.DataFrame,
    ocr_attendance: pd.DataFrame,
    roster: pd.DataFrame,
) -> pd.DataFrame:
    """Reconcile DYCD daily attendance against OCR audit records by DYCD ID and Date."""
    prepared_roster = _prepare_roster(roster)

    prepared_ocr = ocr_attendance.copy()
    prepared_ocr["_name_key"] = _normalize_name(prepared_ocr["Matched Name"])

    ocr_with_roster = prepared_ocr.merge(
        prepared_roster,
        on="_name_key",
        how="left",
        validate="many_to_one",
        indicator="Roster Merge Status",
    )
    ocr_with_roster["DYCD ID"] = _normalize_id(ocr_with_roster["DYCD ID"])
    ocr_with_roster = ocr_with_roster.rename(
        columns={
            "DYCD ID": "OCR DYCD ID",
            "Matched Name": "OCR Matched Name",
            "Attendance Status": "OCR Attendance",
            "Flag": "OCR Flag",
        }
    )

    mapped_ocr = ocr_with_roster.loc[
        ocr_with_roster["Roster Merge Status"].eq("both")
    ].copy()

    # Outer join on (DYCD ID, Date) so records missing from either side are
    # preserved and flagged for review.
    compared = dycd_attendance.merge(
        mapped_ocr,
        left_on=["DYCD ID", "Date"],
        right_on=["OCR DYCD ID", "Date"],
        how="outer",
        indicator="Attendance Merge Status",
    )
    compared["DYCD ID"] = compared["DYCD ID"].fillna(compared["OCR DYCD ID"])

    dycd_status = compared["DYCD Attendance"].astype("string").str.strip().str.casefold()
    ocr_status = compared["OCR Attendance"].astype("string").str.strip().str.casefold()
    statuses_match = (dycd_status == ocr_status).fillna(False)

    compared["Result"] = "Attendance Mismatch"
    both_sources = compared["Attendance Merge Status"].eq("both")
    compared.loc[both_sources & statuses_match, "Result"] = "Match"
    compared.loc[
        compared["Attendance Merge Status"].eq("left_only"), "Result"
    ] = "Missing from OCR"
    compared.loc[
        compared["Attendance Merge Status"].eq("right_only"), "Result"
    ] = "Missing from DYCD"

    # Retain OCR rows whose Matched Name could not be mapped to a DYCD ID.
    unmatched_ocr = ocr_with_roster.loc[
        ocr_with_roster["Roster Merge Status"].eq("left_only")
    ].copy()
    if not unmatched_ocr.empty:
        unmatched_ocr["DYCD ID"] = pd.NA
        unmatched_ocr["DYCD Name"] = pd.NA
        unmatched_ocr["DYCD Attendance"] = pd.NA
        unmatched_ocr["Attendance Merge Status"] = "not_compared"
        unmatched_ocr["Result"] = "Unmatched Roster Name"
        compared = pd.concat([compared, unmatched_ocr], ignore_index=True, sort=False)

    compared["Roster Merge Status"] = (
        compared["Roster Merge Status"].astype("string").fillna("not_applicable")
    )
    compared = compared.sort_values(
        by=["Date", "Result", "DYCD Name", "OCR Matched Name"],
        na_position="last",
    )
    return compared.reindex(columns=REPORT_COLUMNS).reset_index(drop=True)


def _find_header_column(worksheet: Worksheet, header_name: str) -> int | None:
    """Return the 1-based column index for ``header_name``, or None."""
    for cell in worksheet[1]:
        if cell.value == header_name:
            return cell.column
    return None


def _format_report_worksheet(worksheet: Worksheet) -> None:
    """Apply header styling, borders, date formatting, and result row fills."""
    for cell in worksheet[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(
            horizontal="center",
            vertical="center",
            wrap_text=True,
        )
        cell.border = CELL_BORDER

    worksheet.row_dimensions[1].height = 30
    worksheet.freeze_panes = "A2"

    for row in worksheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if cell.value is not None:
                cell.border = CELL_BORDER

    result_col = _find_header_column(worksheet, "Result")
    if result_col is not None:
        for row_num in range(2, worksheet.max_row + 1):
            result = worksheet.cell(row=row_num, column=result_col).value
            row_fill = RESULT_FILLS.get(result)
            if row_fill is None:
                continue
            for col_num in range(1, worksheet.max_column + 1):
                worksheet.cell(row=row_num, column=col_num).fill = row_fill

    date_col = _find_header_column(worksheet, "Date")
    if date_col is not None:
        for row_num in range(2, worksheet.max_row + 1):
            worksheet.cell(row=row_num, column=date_col).number_format = "MM/DD/YYYY"

    for col_cells in worksheet.columns:
        col_letter = col_cells[0].column_letter
        longest = max(
            (len(str(c.value)) for c in col_cells if c.value is not None),
            default=0,
        )
        worksheet.column_dimensions[col_letter].width = min(max(longest + 2, 12), 40)

    worksheet.auto_filter.ref = worksheet.dimensions


def write_reconciliation_report(results: pd.DataFrame, output_path: Path) -> Path:
    """Write ``All Results``, ``Issues``, and ``Summary`` tabs to ``output_path``."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    issues = results.loc[results["Result"].ne("Match")].copy()
    summary = (
        results.groupby(["Date", "Result"], dropna=False)
        .size()
        .rename("Records")
        .reset_index()
    )

    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        results.to_excel(writer, sheet_name="All Results", index=False)
        issues.to_excel(writer, sheet_name="Issues", index=False)
        summary.to_excel(writer, sheet_name="Summary", index=False)
        for worksheet in writer.sheets.values():
            _format_report_worksheet(worksheet)

    return output_path


def _resolve_default_file(directory: Path, description: str) -> Path:
    """Pick the most recently modified ``.xlsx`` file in ``directory``."""
    if not directory.is_dir():
        raise FileNotFoundError(f"{description} directory not found: {directory}")
    candidates = sorted(
        (p for p in directory.glob("*.xlsx") if not p.name.startswith("~$")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(f"No .xlsx files found in {directory}")
    return candidates[0]


def _infer_group_from_audit_filename(audit_path: Path) -> str | None:
    """Extract a leading group token (e.g. ``SONYC1``) from an audit filename."""
    stem_parts = audit_path.stem.split("_", 1)
    return stem_parts[0] if stem_parts and stem_parts[0] else None


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for attendance reconciliation."""
    parser = argparse.ArgumentParser(
        description="Reconcile DYCD daily attendance against OCR data-auditing Excel output."
    )
    parser.add_argument(
        "--dycd-file",
        type=Path,
        default=None,
        help="Path to DYCD daily attendance Excel file (defaults to newest in data/synthetic_daily_attendance/).",
    )
    parser.add_argument(
        "--ocr-audit-file",
        type=Path,
        default=None,
        help="Path to OCR data-auditing Excel file (defaults to newest in excel_output/data_auditing/).",
    )
    parser.add_argument(
        "--crosswalk",
        type=Path,
        default=None,
        help="Optional crosswalk Excel workbook; defaults to querying the configured SQLite/PostgreSQL database.",
    )
    parser.add_argument(
        "--group",
        type=str,
        default=None,
        help="Optional roster group name (e.g. SONYC1) to scope the crosswalk lookup.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output Excel report path (defaults to excel_output/reconciliation/<audit_stem>_reconciliation.xlsx).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> Path:
    """Run end-to-end attendance reconciliation and write the Excel report."""
    configure_logging()
    args = parse_args(argv)

    dycd_path = args.dycd_file or _resolve_default_file(
        DEFAULT_DYCD_DIR, "Synthetic daily attendance"
    )
    ocr_audit_path = args.ocr_audit_file or _resolve_default_file(
        DEFAULT_AUDIT_DIR, "OCR data-auditing"
    )
    group_name = args.group or _infer_group_from_audit_filename(ocr_audit_path)
    output_path = args.output or (
        DEFAULT_OUTPUT_DIR / f"{ocr_audit_path.stem}_reconciliation.xlsx"
    )

    logger.info("Reading DYCD daily attendance from %s", dycd_path)
    dycd_df = read_dycd_attendance(dycd_path)

    logger.info("Reading OCR audit workbook from %s", ocr_audit_path)
    ocr_df = read_ocr_audit(ocr_audit_path)

    if args.crosswalk is not None:
        logger.info("Loading crosswalk from workbook %s", args.crosswalk)
        roster_df = load_crosswalk_from_excel(args.crosswalk, group_name=group_name)
    else:
        logger.info("Loading crosswalk from configured database (group=%s)", group_name)
        roster_df = load_crosswalk_from_database(group_name=group_name)

    results = compare_attendance(dycd_df, ocr_df, roster_df)
    report_path = write_reconciliation_report(results, output_path)

    counts = results["Result"].value_counts().to_dict()
    logger.info("Reconciliation complete (%d total rows): %s", len(results), counts)
    logger.info("Saved reconciliation report to %s", report_path)
    return report_path


if __name__ == "__main__":
    main()
