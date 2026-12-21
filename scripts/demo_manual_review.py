"""Launch the manual review GUI with synthetic records for quick UI testing.

Run this script whenever you want to visually test layout, placeholder, or
multi-name handwritten review changes in ``manual_review.py`` without waiting
for Tesseract OCR or producing Excel workbooks:

    .\\.venv\\Scripts\\python.exe scripts\\demo_manual_review.py
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from attendance_ocr_app.data_models.attendance_schema import (
    AttendanceRecord,
    DailyAttendance,
)
from attendance_ocr_app.user_interface.gui.manual_review import review_flagged_records


def _make_text_crop(lines: list[str], *, width: int = 520, height: int = 110) -> np.ndarray:
    """Create a simple RGB image crop with sample text drawn onto it.

    Using a rendered text crop makes manual UI testing easier because you can
    see realistic content in the Tkinter preview instead of a blank rectangle.
    """
    crop = np.full((height, width, 3), 245, dtype=np.uint8)
    # Draw a subtle border around the sample crop.
    cv2.rectangle(crop, (2, 2), (width - 3, height - 3), (180, 180, 180), 1)

    y_offset = 38
    for line in lines:
        cv2.putText(
            crop,
            line,
            (18, y_offset),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.85,
            (25, 25, 25),
            2,
            cv2.LINE_AA,
        )
        y_offset += 38

    return crop


def build_demo_attendance() -> tuple[DailyAttendance, list[str]]:
    """Build a sample DailyAttendance sheet and roster covering all review modes."""
    roster = [
        "Cintron Tyler",
        "Doe Jane",
        "Garcia Maria",
        "Smith John",
    ]

    records = [
        # 1. Low-match row: tests pre-filled fuzzy-match suggestion.
        AttendanceRecord(
            page_index=0,
            record_index=1,
            ocr_name="Ciutron Tyler",
            cleaned_name="Ciutron Tyler",
            matched_name="Cintron Tyler",
            match_score=84.0,
            match_flag="Low Match - Needs Review",
            attendance_status="Present",
            review_crop=_make_text_crop(["Ciutron Tyler"], height=75),
        ),
        # 2. Unmatched row: tests free-text manual entry ("ENTER THE NAME EXACTLY AS SEEN").
        AttendanceRecord(
            page_index=0,
            record_index=2,
            ocr_name="Wlkln Stdnt",
            cleaned_name="Wlkln Stdnt",
            matched_name=None,
            match_score=22.0,
            match_flag="NoMatchFoundError",
            attendance_status="Present",
            review_crop=_make_text_crop(["Walkin Student"], height=75),
        ),
        # 3. Handwritten section: tests two-step count selection + multi-name entry.
        AttendanceRecord(
            page_index=0,
            record_index=3,
            ocr_name="WRITTEN NAME DETECTED",
            cleaned_name="WRITTEN NAME DETECTED",
            matched_name=None,
            match_score=0.0,
            match_flag="NEED-MANUAL-ENTRY",
            attendance_status="Present",
            is_handwritten=True,
            review_crop=_make_text_crop(["1. Smith John", "2. Garcia Maria"]),
        ),
        # 4. Attendance-only review: Strong Match name, but empty/ambiguous ink cell.
        AttendanceRecord(
            page_index=0,
            record_index=4,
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

    sheet = DailyAttendance(
        source_pdf=Path("demo_attendance_sheet.pdf"),
        sheet_date=datetime(2026, 10, 21),
        records=records,
    )
    return sheet, roster


def main() -> None:
    """Open the manual review window and print the resulting records to stdout."""
    sheet, roster = build_demo_attendance()
    review_flagged_records(sheet, roster)

    print("\nUpdated records after manual review:")
    for record in sheet.records:
        print(
            f"  #{record.record_index}: matched={record.matched_name!r}, "
            f"attendance={record.attendance_status!r}, "
            f"flag={record.match_flag!r}, reviewed={record.reviewed}, "
            f"handwritten={record.is_handwritten}"
        )


if __name__ == "__main__":
    main()
