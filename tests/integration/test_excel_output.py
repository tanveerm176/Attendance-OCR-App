from datetime import datetime
from pathlib import Path

import pytest
from openpyxl import load_workbook

from attendance_ocr_app.input_output.exporters.excel_exporter import (
    export_attendance,
    export_audit_attendance,
)
from attendance_ocr_app.data_models.attendance_schema import (
    AttendanceBatch,
    AttendanceRecord,
    DailyAttendance,
    ProcessingError,
)


def make_record(name, attendance="Present", cleaned=None, matched=None,
                score=100.0, flag="Strong Match"):
    return AttendanceRecord(
        page_index=0,
        record_index=1,
        ocr_name=name,
        cleaned_name=cleaned if cleaned is not None else name,
        matched_name=matched,
        match_score=score,
        match_flag=flag,
        attendance_status=attendance,
    )


def test_export_attendance_creates_date_sheets_and_formats_date_column(tmp_path):
    output_path = tmp_path / "attendance.xlsx"
    batch = AttendanceBatch(
        source_folder=tmp_path,
        attendance_group=None,
        attendance_sheets=[
            DailyAttendance(tmp_path / "a.pdf", datetime(2026, 10, 2), records=[
                make_record("A", matched="Student A"),
            ]),
            DailyAttendance(tmp_path / "b.pdf", datetime(2026, 9, 15), records=[
                make_record("B", attendance="Absent", matched="Student B"),
            ]),
            DailyAttendance(tmp_path / "c.pdf", datetime(2026, 10, 2, 15, 30), records=[
                make_record("An exceptionally long OCR name",
                            cleaned="An exceptionally long cleaned name",
                            matched="Student C", score=82.5,
                            flag="Low Match - Needs Review"),
            ]),
            DailyAttendance(tmp_path / "d.pdf", datetime(2026, 10, 2), records=[
                make_record("Write-in\nname", cleaned="Write-in name",
                            matched="Student D", score=0.0, flag="NEED-MANUAL-ENTRY"),
            ]),
        ],
    )

    export_attendance(batch, output_path)

    workbook = load_workbook(output_path, data_only=False)
    assert workbook.sheetnames == ["09-15-2026", "10-02-2026"]
    assert list(workbook["09-15-2026"].values) == [
        (
            "Date",
            "OCR Raw",
            "Attendance Status",
            "OCR Cleaned",
            "Matched Name",
            "Matched Score",
            "Flag",
        ),
        (
            datetime(2026, 9, 15),
            "B",
            "Absent",
            "B",
            "Student B",
            100.0,
            "Strong Match",
        ),
    ]
    assert workbook["09-15-2026"]["A2"].number_format == "MM/DD/YYYY"
    assert workbook["10-02-2026"]["A2"].number_format == "MM/DD/YYYY"
    assert workbook["10-02-2026"]["A3"].number_format == "MM/DD/YYYY"
    worksheet = workbook["10-02-2026"]
    assert [worksheet.cell(row=row, column=6).value for row in (2, 3, 4)] == [
        100.0, 82.5, 0.0
    ]
    assert worksheet["A1"].alignment.horizontal == "center"
    assert worksheet["A2"].alignment.horizontal == "center"
    assert worksheet["A1"].font.bold is True
    assert worksheet["A1"].fill.fgColor.rgb == "001F4E78"
    assert worksheet["A2"].border.left.style == "thin"
    assert worksheet["B2"].border.bottom.style == "thin"
    assert worksheet["A2"].fill.fgColor.rgb == "008DB4E2"
    assert worksheet["C2"].fill.fgColor.rgb == "008DB4E2"
    assert workbook["10-02-2026"]["A3"].fill.fgColor.rgb == "00FFC000"
    assert workbook["10-02-2026"]["A4"].fill.fgColor.rgb == "00FFC000"
    assert workbook["09-15-2026"]["A2"].fill.fgColor.rgb == "00DA9694"
    assert worksheet.column_dimensions["B"].width >= len("OCR Raw") + 2
    assert worksheet.column_dimensions["B"].width == workbook[
        "09-15-2026"
    ].column_dimensions["B"].width
    assert worksheet.column_dimensions["B"].width >= len(
        "An exceptionally long OCR name"
    ) + 2
    assert worksheet["B4"].alignment.wrap_text is not True
    assert worksheet.row_dimensions[4].height is None


def test_export_attendance_rejects_empty_batch(tmp_path):
    batch = AttendanceBatch(source_folder=tmp_path, attendance_group=None)
    with pytest.raises(ValueError, match="empty"):
        export_attendance(batch, tmp_path / "attendance.xlsx")


def test_export_attendance_writes_unknown_date_sheet_when_sheet_date_is_none(tmp_path):
    output_path = tmp_path / "attendance.xlsx"
    audit_path = tmp_path / "attendance_audit.xlsx"
    batch = AttendanceBatch(
        source_folder=tmp_path,
        attendance_group=None,
        attendance_sheets=[
            DailyAttendance(tmp_path / "sheet.pdf", records=[make_record("A")]),
            DailyAttendance(tmp_path / "dated.pdf", datetime(2026, 10, 2), records=[make_record("B")]),
        ],
    )

    export_attendance(batch, output_path)
    export_audit_attendance(batch, audit_path)

    workbook = load_workbook(output_path, data_only=False)
    assert workbook.sheetnames == ["10-02-2026", "Unknown Date"]
    assert workbook["Unknown Date"]["B2"].value == "A"

    audit_workbook = load_workbook(audit_path, data_only=False)
    assert audit_workbook.sheetnames == ["All Dates"]
    assert audit_workbook["All Dates"]["B2"].value == "B"
    assert audit_workbook["All Dates"]["B3"].value == "A"


def test_export_writes_errors_sheet_when_batch_has_errors(tmp_path):
    output_path = tmp_path / "attendance.xlsx"
    audit_path = tmp_path / "attendance_audit.xlsx"
    batch = AttendanceBatch(
        source_folder=tmp_path,
        attendance_group=None,
        attendance_sheets=[
            DailyAttendance(tmp_path / "good.pdf", datetime(2026, 10, 2), records=[make_record("A")]),
        ],
        errors=[
            ProcessingError(source_pdf=tmp_path / "bad.pdf", page_index=0, error="No table found"),
            ProcessingError(source_pdf=tmp_path / "corrupt.pdf", page_index=None, error="Cannot open PDF"),
        ],
    )

    export_attendance(batch, output_path)
    export_audit_attendance(batch, audit_path)

    for path in (output_path, audit_path):
        workbook = load_workbook(path)
        assert "Errors" in workbook.sheetnames
        assert list(workbook["Errors"].values) == [
            ("Source PDF", "Page", "Error"),
            ("bad.pdf", "Page 1", "No table found"),
            ("corrupt.pdf", "Entire PDF", "Cannot open PDF"),
        ]


def test_export_audit_attendance_concatenates_all_dates_into_single_sheet(tmp_path):
    audit_path = tmp_path / "attendance_audit.xlsx"
    batch = AttendanceBatch(
        source_folder=tmp_path,
        attendance_group=None,
        attendance_sheets=[
            DailyAttendance(tmp_path / "a.pdf", datetime(2026, 10, 2), records=[
                make_record("A", matched="Student A"),
            ]),
            DailyAttendance(tmp_path / "b.pdf", datetime(2026, 9, 15), records=[
                make_record("B", attendance="Absent", matched="Student B"),
            ]),
            DailyAttendance(tmp_path / "c.pdf", datetime(2026, 10, 2, 15, 30), records=[
                make_record("C", matched="Student C", score=70.0, flag="Low Match - Needs Review"),
            ]),
        ],
    )

    export_audit_attendance(batch, audit_path)

    workbook = load_workbook(audit_path, data_only=False)
    assert workbook.sheetnames == ["All Dates"]
    worksheet = workbook["All Dates"]
    assert list(worksheet.values) == [
        (
            "Date",
            "OCR Raw",
            "Attendance Status",
            "OCR Cleaned",
            "Matched Name",
            "Matched Score",
            "Flag",
        ),
        (datetime(2026, 9, 15), "B", "Absent", "B", "Student B", 100.0, "Strong Match"),
        (datetime(2026, 10, 2), "A", "Present", "A", "Student A", 100.0, "Strong Match"),
        (datetime(2026, 10, 2), "C", "Present", "C", "Student C", 70.0, "Low Match - Needs Review"),
    ]
    assert worksheet["A2"].number_format == "MM/DD/YYYY"
    assert worksheet["A3"].number_format == "MM/DD/YYYY"
    assert worksheet["A2"].fill.fgColor.rgb == "00DA9694"
    assert worksheet["A3"].fill.fgColor.rgb == "008DB4E2"
    assert worksheet["A4"].fill.fgColor.rgb == "00FFC000"
