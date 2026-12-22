from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from openpyxl import load_workbook

from attendance_ocr_app.input_output.exporters.excel_exporter import export_attendance
from attendance_ocr_app import batch as batch_cli
from attendance_ocr_app.batch import process_pdf_folder
from attendance_ocr_app.data_models.attendance_schema import (
    AttendanceBatch,
    AttendanceRecord,
    DailyAttendance,
    ProcessingError,
)


def make_record(name, attendance="Present"):
    return AttendanceRecord(
        page_index=0,
        record_index=1,
        ocr_name=name,
        cleaned_name=name,
        matched_name=name,
        match_score=100.0,
        match_flag="Strong Match",
        attendance_status=attendance,
        review_crop=np.ones((2, 2), dtype=np.uint8),
    )


class FakePipeline:
    def run(self, pdf_path: Path) -> DailyAttendance:
        return DailyAttendance(
            source_pdf=pdf_path,
            sheet_date=datetime(2026, 10, 21),
            records=[
                make_record(pdf_path.stem),
                make_record(f"{pdf_path.stem} Student", "Absent"),
            ],
        )


def test_batch_processes_pdfs_and_records_source_paths_without_review_crops(tmp_path):
    (tmp_path / "b.pdf").touch()
    (tmp_path / "A.PDF").touch()

    result = process_pdf_folder(
        tmp_path, FakePipeline(), source_path_root=r"C:\Attendance\Input"
    )

    assert isinstance(result, AttendanceBatch)
    assert result.source_folder == tmp_path
    assert [record.ocr_name for sheet in result.attendance_sheets for record in sheet.records] == [
        "A", "A Student", "b", "b Student"
    ]
    assert [sheet.source_pdf_display_path for sheet in result.attendance_sheets] == [
        r"C:\Attendance\Input\A.PDF", r"C:\Attendance\Input\b.pdf"
    ]
    assert all(
        record.review_crop is None
        for sheet in result.attendance_sheets
        for record in sheet.records
    )


def test_batch_rejects_empty_or_missing_directory(tmp_path):
    with pytest.raises(ValueError, match="No PDF files found"):
        process_pdf_folder(tmp_path, FakePipeline())
    with pytest.raises(ValueError, match="does not exist"):
        process_pdf_folder(tmp_path / "missing", FakePipeline())


def test_batch_uses_local_resolved_path_without_override(tmp_path):
    pdf_path = tmp_path / "sheet.pdf"
    pdf_path.touch()

    batch = process_pdf_folder(tmp_path, FakePipeline())

    assert batch.attendance_sheets[0].source_pdf_display_path == str(pdf_path.resolve())


def test_export_attendance_merges_source_path_by_pdf_group(tmp_path):
    output_path = tmp_path / "attendance.xlsx"
    one_path = r"C:\Attendance\Input\one class.pdf"
    two_path = r"C:\Attendance\Input\two.pdf"
    batch = AttendanceBatch(
        source_folder=tmp_path,
        attendance_group=None,
        attendance_sheets=[
            DailyAttendance(
                source_pdf=tmp_path / "one.pdf",
                sheet_date=datetime(2026, 10, 21),
                source_pdf_display_path=one_path,
                records=[make_record("A"), make_record("B", "Absent")],
            ),
            DailyAttendance(
                source_pdf=tmp_path / "two.pdf",
                sheet_date=datetime(2026, 10, 21),
                source_pdf_display_path=two_path,
                records=[make_record("C"), make_record("D", "Absent")],
            ),
            DailyAttendance(
                source_pdf=tmp_path / "two.pdf",
                sheet_date=datetime(2026, 10, 22),
                source_pdf_display_path=two_path,
                records=[make_record("E")],
            ),
        ],
    )

    export_attendance(batch, output_path)

    workbook = load_workbook(output_path)
    worksheet = workbook["10-21-2026"]
    assert worksheet["H1"].value == "Source PDF Path"
    assert worksheet["H2"].value == "one class.pdf"
    assert worksheet["H2"].hyperlink.target == "file:///C:/Attendance/Input/one%20class.pdf"
    assert worksheet["H4"].value == "two.pdf"
    assert worksheet["H4"].hyperlink.target == "file:///C:/Attendance/Input/two.pdf"
    assert {str(merged) for merged in worksheet.merged_cells.ranges} >= {"H2:H3", "H4:H5"}
    next_date_sheet = workbook["10-22-2026"]
    assert next_date_sheet["H1"].value == "Source PDF Path"
    assert next_date_sheet["H2"].value == "two.pdf"
    assert next_date_sheet["H2"].hyperlink.target == "file:///C:/Attendance/Input/two.pdf"


def test_export_uses_local_path_when_other_sheet_has_display_path(tmp_path):
    local_pdf = tmp_path / "local.pdf"
    batch = AttendanceBatch(
        source_folder=tmp_path,
        attendance_group=None,
        attendance_sheets=[
            DailyAttendance(
                source_pdf=local_pdf,
                sheet_date=datetime(2026, 10, 21),
                records=[make_record("A")],
            ),
            DailyAttendance(
                source_pdf=tmp_path / "other.pdf",
                sheet_date=datetime(2026, 10, 21),
                source_pdf_display_path=r"C:\Attendance\Input\other.pdf",
                records=[make_record("B")],
            ),
        ],
    )
    output_path = tmp_path / "mixed.xlsx"

    export_attendance(batch, output_path)

    worksheet = load_workbook(output_path)["10-21-2026"]
    assert worksheet["H2"].value == "local.pdf"
    assert worksheet["H2"].hyperlink.target == local_pdf.resolve().as_uri()
    assert worksheet["H3"].value == "other.pdf"


def test_run_batch_creates_workbook_with_host_source_paths(tmp_path, monkeypatch):
    input_dir = tmp_path / "SONYC1"
    input_dir.mkdir()
    (input_dir / "sheet.pdf").touch()
    output_path = tmp_path / "output" / "attendance.xlsx"
    output_path.parent.mkdir()
    roster_calls = []
    events = []

    def fake_build_roster(*, roster_path=None, group_name=None):
        events.append("roster")
        roster_calls.append((roster_path, group_name))
        return ["Student"]

    monkeypatch.setattr(batch_cli, "build_roster", fake_build_roster)
    monkeypatch.setenv("CROSSWALK_PATH", str(tmp_path / "crosswalk.xlsx"))
    monkeypatch.setattr(batch_cli, "sync_crosswalk_if_changed", lambda path: events.append("sync"))
    monkeypatch.setattr(batch_cli, "OCRPipeline", lambda config: FakePipeline())
    monkeypatch.setattr(batch_cli, "build_excel_output", lambda folder: output_path)
    audit_dir = tmp_path / "data_auditing"
    monkeypatch.setattr(
        "attendance_ocr_app.input_output.exporters.output_paths.AUDIT_OUTPUT_DIR",
        audit_dir,
    )

    result = batch_cli.run_batch(
        input_dir, source_path_root=r"C:\Attendance\Input"
    )

    assert result == output_path
    assert events == ["sync", "roster"]
    assert roster_calls == [(None, "SONYC1")]
    worksheet = load_workbook(output_path)["10-21-2026"]
    assert worksheet["B2"].value == "sheet"
    assert worksheet["H2"].value == "sheet.pdf"
    assert worksheet["H2"].hyperlink.target == "file:///C:/Attendance/Input/sheet.pdf"

    audit_path = audit_dir / "attendance_audit.xlsx"
    assert audit_path.is_file()
    audit_sheet = load_workbook(audit_path)["All Dates"]
    assert audit_sheet["B2"].value == "sheet"
    assert audit_sheet["H2"].value == "sheet.pdf"
    assert audit_sheet["H2"].hyperlink.target == "file:///C:/Attendance/Input/sheet.pdf"


def test_batch_stops_before_loading_roster_when_startup_sync_fails(tmp_path, monkeypatch):
    """A failed startup sync must not allow OCR to use a stale roster."""
    monkeypatch.setenv("CROSSWALK_PATH", str(tmp_path / "missing.xlsx"))
    monkeypatch.setattr(
        batch_cli, "sync_crosswalk_if_changed",
        lambda path: (_ for _ in ()).throw(FileNotFoundError(str(path))),
    )
    monkeypatch.setattr(
        batch_cli, "build_roster", lambda **kwargs: pytest.fail("Roster loaded after sync failure"),
    )
    with pytest.raises(FileNotFoundError, match="missing.xlsx"):
        batch_cli.run_batch(tmp_path)


def test_run_batch_uses_explicit_text_roster_without_folder_group(tmp_path, monkeypatch):
    input_dir = tmp_path / "custom-input-name"
    input_dir.mkdir()
    (input_dir / "sheet.pdf").touch()
    roster_path = tmp_path / "custom-roster.txt"
    output_path = tmp_path / "output" / "attendance.xlsx"
    output_path.parent.mkdir()
    roster_calls = []

    def fake_build_roster(*, roster_path=None, group_name=None):
        roster_calls.append((roster_path, group_name))
        return ["Student"]

    monkeypatch.setattr(batch_cli, "build_roster", fake_build_roster)
    monkeypatch.setattr(
        batch_cli, "sync_crosswalk_if_changed",
        lambda path: pytest.fail("Text rosters must not sync the crosswalk"),
    )
    monkeypatch.setattr(batch_cli, "OCRPipeline", lambda config: FakePipeline())
    monkeypatch.setattr(batch_cli, "build_excel_output", lambda folder: output_path)
    monkeypatch.setattr(
        "attendance_ocr_app.input_output.exporters.output_paths.AUDIT_OUTPUT_DIR",
        tmp_path / "data_auditing",
    )

    batch_cli.run_batch(input_dir, roster_path=roster_path)

    assert roster_calls == [(roster_path, None)]


def test_batch_cli_rejects_output_path_override(tmp_path, monkeypatch):
    monkeypatch.setattr(batch_cli, "run_batch", lambda *args, **kwargs: None)

    with pytest.raises(SystemExit) as error:
        batch_cli.main(
            [
                "--input-dir",
                str(tmp_path),
                "--output",
                str(tmp_path / "attendance.xlsx"),
            ]
        )

    assert error.value.code == 2


def test_batch_continues_when_one_pdf_fails(tmp_path):
    (tmp_path / "a_bad.pdf").touch()
    (tmp_path / "b_good.pdf").touch()
    (tmp_path / "c_partial.pdf").touch()

    class MixedPipeline:
        def run(self, pdf_path: Path) -> DailyAttendance:
            if pdf_path.name == "a_bad.pdf":
                raise RuntimeError("Corrupt PDF")
            if pdf_path.name == "c_partial.pdf":
                return DailyAttendance(
                    source_pdf=pdf_path,
                    sheet_date=datetime(2026, 10, 21),
                    records=[make_record("Partial Student")],
                    errors=[ProcessingError(source_pdf=pdf_path, page_index=0, error="Bad page 1")],
                )
            return FakePipeline().run(pdf_path)

    batch = process_pdf_folder(tmp_path, MixedPipeline())

    assert [sheet.source_pdf.name for sheet in batch.attendance_sheets] == [
        "b_good.pdf",
        "c_partial.pdf",
    ]
    assert len(batch.errors) == 2
    assert batch.errors[0] == ProcessingError(
        source_pdf=tmp_path / "a_bad.pdf",
        page_index=None,
        error="Corrupt PDF",
    )
    assert batch.errors[1] == ProcessingError(
        source_pdf=tmp_path / "c_partial.pdf",
        page_index=0,
        error="Bad page 1",
    )


def test_run_batch_skips_export_when_all_pdfs_fail(tmp_path, monkeypatch, capsys):
    input_dir = tmp_path / "SONYC1"
    input_dir.mkdir()
    (input_dir / "bad.pdf").touch()

    class FailingPipeline:
        def run(self, pdf_path: Path) -> DailyAttendance:
            raise RuntimeError("Corrupt PDF")

    monkeypatch.setattr(batch_cli, "build_roster", lambda **kwargs: ["Student"])
    monkeypatch.setenv("CROSSWALK_PATH", str(tmp_path / "crosswalk.xlsx"))
    monkeypatch.setattr(batch_cli, "sync_crosswalk_if_changed", lambda path: None)
    monkeypatch.setattr(batch_cli, "OCRPipeline", lambda config: FailingPipeline())
    monkeypatch.setattr(
        batch_cli,
        "export_attendance",
        lambda *_args: (_ for _ in ()).throw(AssertionError("export_attendance should not be called")),
    )

    result = batch_cli.run_batch(input_dir)

    assert result is None
    captured = capsys.readouterr()
    assert "No attendance records were extracted" in captured.out
    assert "bad.pdf (entire PDF): Corrupt PDF" in captured.out


def test_batch_cli_no_export_skips_excel_export(tmp_path, monkeypatch, capsys):
    """Verify --no-export runs batch OCR without writing Excel workbooks."""
    input_dir = tmp_path / "SONYC1"
    input_dir.mkdir()
    (input_dir / "sheet.pdf").touch()

    monkeypatch.setattr(batch_cli, "build_roster", lambda **kwargs: ["Student"])
    monkeypatch.setenv("CROSSWALK_PATH", str(tmp_path / "crosswalk.xlsx"))
    monkeypatch.setattr(batch_cli, "sync_crosswalk_if_changed", lambda path: None)
    monkeypatch.setattr(batch_cli, "OCRPipeline", lambda config: FakePipeline())
    monkeypatch.setattr(
        batch_cli,
        "export_attendance",
        lambda *_args: (_ for _ in ()).throw(AssertionError("export_attendance should not be called")),
    )
    monkeypatch.setattr(
        batch_cli,
        "export_audit_attendance",
        lambda *_args: (_ for _ in ()).throw(AssertionError("export_audit_attendance should not be called")),
    )

    exit_code = batch_cli.main(["--input-dir", str(input_dir), "--no-export"])

    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Dry run (--no-export): 2 rows processed" in captured.out
