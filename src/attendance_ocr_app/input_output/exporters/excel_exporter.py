import pandas as pd
from pathlib import Path
from pathlib import PurePosixPath, PureWindowsPath
from openpyxl.worksheet.worksheet import Worksheet
from urllib.parse import quote

from attendance_ocr_app.input_output.exporters.excel_formatting import format_attendance_worksheet
from openpyxl.styles import Alignment
from attendance_ocr_app.data_models.attendance_schema import AttendanceBatch


OUTPUT_COLUMNS = {
    "Date": "Date",
    "ocr_raw": "OCR Raw",
    "attendance": "Attendance Status",
    "cleaned_name": "OCR Cleaned",
    "matched_name": "Matched Name",
    "matched_score": "Matched Score",
    "flag": "Flag",
}
SOURCE_PDF_PATH_COLUMN = "source_pdf_path"
SOURCE_PDF_PATH_HEADER = "Source PDF Path"


def _build_attendance_dataframe(attendance_batch: AttendanceBatch) -> pd.DataFrame:
    columns = {
        "Date": [],
        "ocr_raw": [],
        "cleaned_name": [],
        "matched_name": [],
        "matched_score": [],
        "flag": [],
        "attendance": [],
    }
    include_source_paths = any(
        sheet.source_pdf_display_path is not None
        for sheet in attendance_batch.attendance_sheets
    )
    if include_source_paths:
        columns[SOURCE_PDF_PATH_COLUMN] = []

    for sheet in attendance_batch.attendance_sheets:
        for record in sheet.records:
            columns["Date"].append(sheet.sheet_date)
            columns["ocr_raw"].append(record.ocr_name)
            columns["cleaned_name"].append(record.cleaned_name)
            columns["matched_name"].append(record.matched_name)
            columns["matched_score"].append(record.match_score)
            columns["flag"].append(record.match_flag)
            columns["attendance"].append(record.attendance_status)
            if include_source_paths:
                columns[SOURCE_PDF_PATH_COLUMN].append(
                    sheet.source_pdf_display_path or str(sheet.source_pdf.resolve())
                )

    df = pd.DataFrame(columns)

    if "Date" not in df.columns:
        raise ValueError("Attendance data must contain a 'Date' column")
    if df.empty:
        raise ValueError("Cannot export an empty attendance DataFrame")

    missing_columns = set(OUTPUT_COLUMNS).difference(df.columns)
    if missing_columns:
        raise ValueError(
            f"Attendance data is missing required columns: {sorted(missing_columns)}"
        )

    output_columns = dict(OUTPUT_COLUMNS)
    if SOURCE_PDF_PATH_COLUMN in df.columns:
        output_columns[SOURCE_PDF_PATH_COLUMN] = SOURCE_PDF_PATH_HEADER

    attendance = df[list(output_columns)].rename(columns=output_columns).copy()
    # Use errors="coerce" so sheets whose date could not be detected (e.g., page 1
    # failed) become NaT instead of raising and aborting export for valid sheets.
    attendance["Date"] = pd.to_datetime(attendance["Date"], errors="coerce").dt.normalize()

    return attendance


def _write_errors_worksheet(
    writer: pd.ExcelWriter,
    attendance_batch: AttendanceBatch,
) -> None:
    """Append an 'Errors' worksheet when any pages or PDFs were skipped.

    If ``attendance_batch.errors`` is empty, no worksheet is added so normal
    runs keep the exact same workbook structure.
    """
    if not attendance_batch.errors:
        return

    errors_df = pd.DataFrame(
        [
            {
                "Source PDF": error.source_pdf.name,
                # Display 1-based page numbers for human readers; None means the
                # entire PDF failed before individual pages could be processed.
                "Page": (
                    f"Page {error.page_index + 1}"
                    if error.page_index is not None
                    else "Entire PDF"
                ),
                "Error": error.error,
            }
            for error in attendance_batch.errors
        ]
    )
    errors_df.to_excel(writer, sheet_name="Errors", index=False)


def _write_attendance_worksheet(
    writer: pd.ExcelWriter,
    sheet_name: str,
    sheet_df: pd.DataFrame,
) -> Worksheet:
    sheet_df.to_excel(writer, sheet_name=sheet_name, index=False)

    date_column = sheet_df.columns.get_loc("Date") + 1
    worksheet = writer.sheets[sheet_name]
    for row in worksheet.iter_rows(
        min_row=2,
        min_col=date_column,
        max_col=date_column,
        max_row=worksheet.max_row,
    ):
        row[0].number_format = "MM/DD/YYYY"
    format_attendance_worksheet(worksheet)
    if SOURCE_PDF_PATH_HEADER in sheet_df.columns:
        _merge_source_pdf_paths(worksheet)
    return worksheet


def export_attendance(attendance_batch: AttendanceBatch, output_path: Path) -> None:
    """Export attendance records grouped into one worksheet per date."""
    attendance = _build_attendance_dataframe(attendance_batch)

    with pd.ExcelWriter(
        output_path,
        engine="openpyxl",
        date_format="MM/DD/YYYY",
        datetime_format="MM/DD/YYYY",
    ) as writer:
        # dropna=False ensures rows with a missing date (NaT) are grouped
        # together into an "Unknown Date" tab rather than being silently dropped.
        for sheet_date, date_df in attendance.groupby("Date", sort=True, dropna=False):
            # Excel worksheet names cannot contain "/", so use hyphens here.
            sheet_name = (
                "Unknown Date"
                if pd.isna(sheet_date)
                else sheet_date.strftime("%m-%d-%Y")
            )
            _write_attendance_worksheet(writer, sheet_name, date_df)

        worksheets = list(writer.sheets.values())
        column_count = max(worksheet.max_column for worksheet in worksheets)
        for column_index in range(1, column_count + 1):
            column_letter = worksheets[0].cell(
                row=1, column=column_index
            ).column_letter
            shared_width = max(
                worksheet.column_dimensions[column_letter].width
                for worksheet in worksheets
            )
            for worksheet in worksheets:
                worksheet.column_dimensions[column_letter].width = shared_width

        _write_errors_worksheet(writer, attendance_batch)


def export_audit_attendance(attendance_batch: AttendanceBatch, output_path: Path) -> None:
    """Export all attendance records concatenated into a single audit worksheet."""
    attendance = _build_attendance_dataframe(attendance_batch)
    sorted_attendance = attendance.sort_values("Date", kind="mergesort", na_position="last")

    with pd.ExcelWriter(
        output_path,
        engine="openpyxl",
        date_format="MM/DD/YYYY",
        datetime_format="MM/DD/YYYY",
    ) as writer:
        _write_attendance_worksheet(writer, "All Dates", sorted_attendance)
        _write_errors_worksheet(writer, attendance_batch)


def _merge_source_pdf_paths(worksheet: Worksheet) -> None:
    source_column = next(
        cell.column
        for cell in worksheet[1]
        if cell.value == SOURCE_PDF_PATH_HEADER
    )
    source_column_letter = worksheet.cell(row=1, column=source_column).column_letter
    worksheet.column_dimensions[source_column_letter].width = min(
        worksheet.column_dimensions[source_column_letter].width, 60
    )

    row = 2
    while row <= worksheet.max_row:
        source_path = worksheet.cell(row=row, column=source_column).value
        if not source_path:
            row += 1
            continue

        end_row = row
        while (
            end_row < worksheet.max_row
            and worksheet.cell(row=end_row + 1, column=source_column).value
            == source_path
        ):
            end_row += 1

        if source_path is None or source_path == "":
            row += 1
            continue

        if not isinstance(source_path, str):
            raise TypeError(
                f"Expected a source PDF path string, got {type(source_path).__name__}"
            )

        source_name = _source_pdf_name(source_path)
        source_uri = _source_pdf_uri(source_path)
        if end_row > row:
            worksheet.merge_cells(
                start_row=row,
                start_column=source_column,
                end_row=end_row,
                end_column=source_column,
            )
        source_cell = worksheet.cell(row=row, column=source_column)

        source_cell.value = source_name
        source_cell.hyperlink = source_uri
        source_cell.style = "Hyperlink"
        source_cell.alignment = Alignment(
            horizontal="left",
            vertical="center",
            wrap_text=True,
        )
        row = end_row + 1


def _source_pdf_name(source_path: str) -> str:
    if PureWindowsPath(source_path).drive or "\\" in source_path:
        return PureWindowsPath(source_path).name
    return PurePosixPath(source_path).name


def _source_pdf_uri(source_path: str) -> str:
    windows_path = PureWindowsPath(source_path)
    if windows_path.drive or "\\" in source_path:
        normalized_path = str(windows_path).replace("\\", "/")
        if normalized_path.startswith("//"):
            return f"file:{quote(normalized_path, safe='/:')}"
        return f"file:///{quote(normalized_path, safe='/:')}"

    resolved_path = Path(source_path).resolve().as_posix()
    return f"file://{quote(resolved_path, safe='/')}"
