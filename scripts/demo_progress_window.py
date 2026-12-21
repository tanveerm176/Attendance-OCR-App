"""Launch the 4-stage Desktop Progress Window with fast mock OCR for UI testing.

Run this script to step through Setup -> OCR -> Manual Review -> Summary
without waiting for Tesseract OCR or writing Excel workbooks:

    .\\.venv\\Scripts\\python.exe scripts\\demo_progress_window.py
"""

from __future__ import annotations

from datetime import datetime
import logging
from pathlib import Path
import time

from attendance_ocr_app.data_models.attendance_schema import (
    AttendanceBatch,
    AttendanceRecord,
    DailyAttendance,
)
from attendance_ocr_app.desktop import _format_error_summary
from attendance_ocr_app.user_interface.gui.manual_review import review_flagged_records
from attendance_ocr_app.user_interface.gui.progress_window import ProgressWindow
from attendance_ocr_app.utilities.logging_config import configure_logging
from scripts.demo_manual_review import _make_text_crop


def main() -> None:
    """Launch the 4-stage progress wizard using mock PDFs and synthetic crops."""
    configure_logging(level=logging.INFO)
    demo_folder = Path("demo_SONYC1")
    demo_pdfs = [demo_folder / "sheet_1.pdf", demo_folder / "sheet_2.pdf"]
    demo_roster = ["Cintron Tyler", "Doe Jane", "Garcia Maria", "Smith John"]

    def fake_folder_processor(_folder, _pipeline, review_callback=None, progress_callback=None):
        """Simulate processing two PDFs with short delays so the progress bar animates."""
        sheets: list[DailyAttendance] = []
        demo_logger = logging.getLogger("attendance_ocr_app.demo")
        for idx, pdf_path in enumerate(demo_pdfs, start=1):
            if progress_callback is not None:
                progress_callback(idx, len(demo_pdfs), pdf_path.name)
            page_tag = f"[{pdf_path.name} | page 1]"
            for stage_msg in (
                "Stage 0: Rendering PDF page",
                "Stage 1: Converting to grayscale & deskewing",
                "Stage 2: Detecting table boundaries & date",
                "Stage 3: Extracting student rows (OCR + attendance)",
                "Stage 4: Checking handwritten-name section",
            ):
                demo_logger.info("%s %s", page_tag, stage_msg)
                time.sleep(0.12)

            if idx == 1:
                records = [
                    AttendanceRecord(
                        page_index=0,
                        record_index=1,
                        ocr_name="Cintron Tyler",
                        cleaned_name="Cintron Tyler",
                        matched_name="Cintron Tyler",
                        match_score=100.0,
                        match_flag="Strong Match",
                        attendance_status="Present",
                    ),
                    AttendanceRecord(
                        page_index=0,
                        record_index=2,
                        ocr_name="Ciutron Tyler",
                        cleaned_name="Ciutron Tyler",
                        matched_name="Cintron Tyler",
                        match_score=84.0,
                        match_flag="Low Match - Needs Review",
                        attendance_status="Present",
                        review_crop=_make_text_crop(["Ciutron Tyler"], height=75),
                    ),
                ]
            else:
                records = [
                    AttendanceRecord(
                        page_index=0,
                        record_index=1,
                        ocr_name="Doe Jane",
                        cleaned_name="Doe Jane",
                        matched_name="Doe Jane",
                        match_score=100.0,
                        match_flag="Strong Match",
                        attendance_status="EMPTY CELL",
                        attendance_needs_review=True,
                        attendance_review_crop=_make_text_crop(
                            ["(black/faint ink)"], width=360, height=75
                        ),
                    ),
                ]

            sheets.append(
                DailyAttendance(
                    source_pdf=pdf_path,
                    sheet_date=datetime(2026, 10, 20 + idx),
                    records=records,
                )
            )

        return AttendanceBatch(
            source_folder=demo_folder,
            attendance_group="SONYC1",
            attendance_sheets=sheets,
        )

    wizard = ProgressWindow(
        no_export=True,
        folder_selector=lambda **_kwargs: demo_folder,
        pdf_finder=lambda _folder: demo_pdfs,
        roster_loader=lambda **_kwargs: demo_roster,
        pipeline_factory=lambda _roster: object(),
        folder_processor=fake_folder_processor,
        review_runner=review_flagged_records,
        output_path_builder=lambda folder: folder / "unused.xlsx",
        audit_path_builder=lambda path: path,
        exporter=lambda *_args: None,
        audit_exporter=lambda *_args: None,
        error_formatter=_format_error_summary,
        history_writer=lambda _report: Path("logs/demo_run_history.jsonl"),
    )
    wizard.run()


if __name__ == "__main__":
    main()
