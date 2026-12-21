from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

import numpy as np
from attendance_ocr_app.ocr_core.constants import REVIEW_FLAGS

@dataclass
class AttendanceRecord:
    page_index: int
    record_index: int
    ocr_name: str
    cleaned_name: str
    matched_name: str | None
    match_score: float
    match_flag: str
    attendance_status: Literal["Present", "Absent", "EMPTY CELL"] 
    is_handwritten: bool = False
    reviewed: bool = False
    attendance_needs_review: bool = False
    # Review crops only populated for records that need manual review; crops are cleared afterwards
    review_crop: np.ndarray | None = field(default=None, repr=False, compare=False)
    # RGB crop of the attendance cell when empty or when ink color is ambiguous
    attendance_review_crop: np.ndarray | None = field(default=None, repr=False, compare=False)

    @property
    def needs_review(self) -> bool:
        """Return True if either the student's name or attendance status needs review."""
        name_needs_review = self.match_flag in REVIEW_FLAGS and not self.reviewed
        return name_needs_review or self.attendance_needs_review

@dataclass
class ProcessingError:
    """Record a non-fatal failure encountered while processing a PDF or page.

    Attributes:
        source_pdf: Path to the PDF file where the error occurred.
        page_index: Zero-based page index if a single page failed, or ``None``
            if the entire PDF failed to open or run.
        error: Human-readable description of the exception that was caught.
    """

    source_pdf: Path
    page_index: int | None
    error: str

@dataclass
class DailyAttendance:
    """All extracted attendance records and metadata for a single PDF."""

    source_pdf: Path
    sheet_date: datetime | None = None
    # Path written to Excel hyperlinks (e.g. a host path when running Docker)
    source_pdf_display_path: str | None = None
    records: list[AttendanceRecord] = field(default_factory=list)
    # Per-page errors caught while processing this PDF so partial results are kept.
    errors: list[ProcessingError] = field(default_factory=list)

@dataclass
class AttendanceBatch:
    """Combined attendance results and errors for an entire folder of PDFs."""

    source_folder: Path
    attendance_group: str | None 
    attendance_sheets: list[DailyAttendance] = field(default_factory=list)
    # Aggregated per-page and per-PDF errors across all PDFs in the folder.
    errors: list[ProcessingError] = field(default_factory=list)
