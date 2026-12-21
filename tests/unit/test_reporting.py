from datetime import datetime
import json
from pathlib import Path

from attendance_ocr_app.data_models.attendance_schema import (
    AttendanceBatch,
    AttendanceRecord,
    DailyAttendance,
    ProcessingError,
)
from attendance_ocr_app.ocr_core.constants import RESOLVED_MANUALLY_FLAG
from attendance_ocr_app.utilities.reporting import (
    append_run_history,
    format_run_report,
    generate_run_report,
)


def test_generate_run_report_computes_metrics_and_formats_summary(tmp_path):
    """Verify RunReport computes attendance, matching, timing, and error counts."""
    batch = AttendanceBatch(
        source_folder=tmp_path / "SONYC1",
        attendance_group="SONYC1",
        attendance_sheets=[
            DailyAttendance(
                source_pdf=tmp_path / "a.pdf",
                sheet_date=datetime(2026, 10, 21),
                records=[
                    AttendanceRecord(
                        page_index=0,
                        record_index=1,
                        ocr_name="Student A",
                        cleaned_name="Student A",
                        matched_name="Student A",
                        match_score=100.0,
                        match_flag="Strong Match",
                        attendance_status="Present",
                    ),
                    AttendanceRecord(
                        page_index=0,
                        record_index=2,
                        ocr_name="Studnt B",
                        cleaned_name="Studnt B",
                        matched_name="Student B",
                        match_score=80.0,
                        match_flag=RESOLVED_MANUALLY_FLAG,
                        attendance_status="Absent",
                        reviewed=True,
                    ),
                ],
            ),
            DailyAttendance(
                source_pdf=tmp_path / "b.pdf",
                sheet_date=datetime(2026, 10, 22),
                records=[
                    AttendanceRecord(
                        page_index=0,
                        record_index=1,
                        ocr_name="",
                        cleaned_name="",
                        matched_name=None,
                        match_score=0.0,
                        match_flag="OCRExtractionError",
                        attendance_status="EMPTY CELL",
                    ),
                ],
            ),
        ],
        errors=[
            ProcessingError(source_pdf=tmp_path / "b.pdf", page_index=1, error="Bad page"),
        ],
    )

    report = generate_run_report(batch, elapsed_seconds=10.0)

    assert report.pdf_count == 2
    assert report.page_count == 2
    assert report.record_count == 3
    assert report.present_count == 1
    assert report.absent_count == 1
    assert report.empty_cell_count == 1
    assert report.auto_match_count == 1
    assert report.auto_match_rate == 33.3
    assert report.resolved_manually_count == 1
    assert report.flagged_unreviewed_count == 1
    assert report.average_match_score == 60.0
    assert report.error_count == 1
    assert report.elapsed_seconds == 10.0
    assert report.avg_seconds_per_pdf == 5.0

    summary = format_run_report(report)
    assert "2 PDF(s), 2 page(s)" in summary
    assert "33.3%" in summary
    assert "1 Skipped/Unreviewed" in summary
    assert "1 page/PDF error(s)" in summary


def test_generate_run_report_handles_empty_batch(tmp_path):
    """Verify empty batches return zeroed metrics without division-by-zero."""
    batch = AttendanceBatch(source_folder=tmp_path, attendance_group=None)
    report = generate_run_report(batch, elapsed_seconds=1.5)

    assert report.pdf_count == 0
    assert report.record_count == 0
    assert report.auto_match_rate == 0.0
    assert report.average_match_score == 0.0
    assert report.avg_seconds_per_pdf == 0.0


def test_append_run_history_writes_jsonl_entry(tmp_path):
    """Verify append_run_history appends valid JSONL records."""
    batch = AttendanceBatch(source_folder=tmp_path, attendance_group=None)
    report = generate_run_report(batch, elapsed_seconds=2.0)
    history_path = tmp_path / "logs" / "run_history.jsonl"

    written_path = append_run_history(report, history_path=history_path)

    assert written_path == history_path
    lines = history_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    assert parsed["elapsed_seconds"] == 2.0
    assert "timestamp" in parsed
