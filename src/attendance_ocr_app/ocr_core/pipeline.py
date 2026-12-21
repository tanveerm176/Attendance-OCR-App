from concurrent.futures import ThreadPoolExecutor
import logging
import cv2
import pandas as pd

from pathlib import Path
from attendance_ocr_app.ocr_core.pdf_ingestion import render, rotate, deskew
from attendance_ocr_app.ocr_core.segmentation import table_detection, cropping, date_detection
from attendance_ocr_app.ocr_core.ocr import text_extraction, attendance_classification
from attendance_ocr_app.ocr_core.reconciliation import name_matching

from attendance_ocr_app.ocr_core.config import PipelineConfig
from attendance_ocr_app.ocr_core.constants import (
    EMPTY_ROW_LABEL,
    NEED_MANUAL_ENTRY_FLAG,
    WRITTEN_NAME_MARKER,
)
from attendance_ocr_app.ocr_core.exceptions import (
    OCRPipelineError,
    SkewTooLargeError,
    TableDetectionError,
)
import numpy as np
from attendance_ocr_app.data_models.attendance_schema import (
    AttendanceRecord,
    DailyAttendance,
    ProcessingError,
)
from attendance_ocr_app.ocr_core.constants import REVIEW_FLAGS
from attendance_ocr_app.utilities.logging_config import save_debug_image

logger = logging.getLogger(__name__)


class OCRPipeline:
    """Run the configured OCR and attendance-recognition steps on a PDF."""

    def __init__(self, config: PipelineConfig):
        """Store the roster and processing settings used for each PDF."""
        self.config = config

    def run(self, pdf_path: Path) -> DailyAttendance:
        """Extract attendance records from every page of a sign-in-sheet PDF.

        Each page is deskewed, its table boundaries are detected, and student
        names and attendance marks are read and matched against the configured
        roster. Flagged names retain an image crop for manual review. A detected
        handwritten-name section is represented by a separate review record.

        Args:
            pdf_path: Path to the PDF to process.

        Returns:
            A ``DailyAttendance`` instance containing the extracted records,
            any detected sheet date, the source PDF, and any per-page errors
            that were caught and skipped.
        """
        cfg = self.config
        daily_attendance = DailyAttendance(source_pdf=pdf_path)

        # --- Stage 0: PDF Ingestion -> Iterator[RGB Images] ---
        # pdf_to_image yields one page at a time so we don't hold the entire
        # PDF in memory at once. If opening the PDF itself fails, the error
        # propagates to the caller (process_pdf_folder) as a PDF-level failure.
        image_list = render.pdf_to_image(pdf_path)

        for img_index, img_rgb in enumerate(image_list):
            try:
                logger.info(
                    "[%s | page %d] Stage 0: Rendering PDF page",
                    pdf_path.name,
                    img_index + 1,
                )
                # Process each page into temporary lists first so that if an
                # exception happens midway through a page, partial/incomplete
                # rows from that broken page are not added to daily_attendance.
                page_records, page_date = self._process_page(
                    img_index, img_rgb, pdf_name=pdf_path.name
                )
            except Exception as exc:
                # Expected pipeline rejections (e.g., excessive skew or missing
                # table lines) are logged cleanly without a noisy traceback;
                # unexpected bugs still log the full stack trace.
                if isinstance(exc, OCRPipelineError):
                    logger.error(
                        "Skipping page %d of %s: %s",
                        img_index + 1,
                        pdf_path.name,
                        exc,
                    )
                else:
                    logger.exception(
                        "Skipping page %d of %s: %s",
                        img_index + 1,
                        pdf_path.name,
                        exc,
                    )
                save_debug_image(
                    img_rgb,
                    pdf_name=pdf_path.name,
                    page_index=img_index,
                    label="failed_page",
                )
                daily_attendance.errors.append(
                    ProcessingError(
                        source_pdf=pdf_path,
                        page_index=img_index,
                        error=str(exc),
                    )
                )
                continue

            # Only update the sheet date and commit records after the entire
            # page succeeds cleanly.
            if page_date is not None:
                daily_attendance.sheet_date = page_date
            daily_attendance.records.extend(page_records)
                
        return daily_attendance

    def _process_page(
        self,
        img_index: int,
        img_rgb: np.ndarray,
        *,
        pdf_name: str = "",
    ) -> tuple[list[AttendanceRecord], object]:
        """Run deskew, table detection, OCR, and matching on a single page.

        Args:
            img_index: Zero-based page number within the PDF.
            img_rgb: Rendered RGB image array for this page.
            pdf_name: Optional source PDF filename for stage logging.

        Returns:
            A ``(page_records, page_date)`` tuple where ``page_records`` is the
            list of extracted ``AttendanceRecord`` objects for this page and
            ``page_date`` is the detected ``datetime`` if this is a main page
            with a date header, or ``None`` otherwise.

        Raises:
            SkewTooLargeError: If the detected page skew exceeds
                ``cfg.max_skew_angle`` degrees.
            TableDetectionError: If the table does not have enough detected
                vertical or horizontal lines to locate columns or rows.
            ValueError: If date parsing fails or attendance classification
                returns an unsupported status.
        """
        cfg = self.config
        page_records: list[AttendanceRecord] = []
        page_date = None
        page_tag = f"[{pdf_name or 'PDF'} | page {img_index + 1}]"

        # --- Stage 1: Convert to Grayscale & Deskew ---
        logger.info("%s Stage 1: Converting to grayscale & deskewing", page_tag)
        img_gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY)

        # --- Stage 1.25: Correct PDF Orientation ---
        # img_gray = rotate.correct_orientation(img_gray)
        # img_rgb = rotate.correct_orientation(img_rgb)

        # --- Stage 1.5: PDF Deskew ---
        img_skew_angle = deskew.get_skew_angle(img_gray)

        # Fail fast on heavily skewed scans so they are recorded as page errors
        # for rescanning instead of clipping corners or misaligning table crops.
        if abs(img_skew_angle) > cfg.max_skew_angle:
            raise SkewTooLargeError(
                f"Detected skew angle of {img_skew_angle:.2f} degrees exceeds "
                f"the maximum allowed threshold of +/-{cfg.max_skew_angle:.1f} "
                "degrees. Please rescan the page."
            )

        if img_skew_angle != 0.0:
            img_gray = deskew.correct_skew(img_gray, img_skew_angle)
            img_rgb = deskew.correct_skew(img_rgb, img_skew_angle)

        # --- Stage 2: Vertical & Horizontal Line Detection ---
        logger.info("%s Stage 2: Detecting table boundaries & date", page_tag)
        vertical_lines = table_detection.get_vertical_line_positions(img_gray)

        if len(vertical_lines) <= cfg.img_crop_end:
            raise TableDetectionError(
                f"Expected at least {cfg.img_crop_end + 1} vertical lines,"
                f"found {len(vertical_lines)}"
            )
        
        # --- Stage 3: Crop Image Vertically to Table Region ---
        if vertical_lines[0] < 50:
            vertical_lines = vertical_lines[1:]

        table_x_start = vertical_lines[cfg.img_crop_start]
        table_x_end = vertical_lines[cfg.img_crop_end]

        table_img_rgb = cropping.vertical_img_crop(img_rgb, table_x_start, table_x_end)
        table_img_gray = cv2.cvtColor(table_img_rgb, cv2.COLOR_RGB2GRAY)

        # --- Stage 4: Horizontal Line Detection ---
        horizontal_lines = table_detection.get_horizontal_line_positions(table_img_gray)
        logger.debug("Original Horizontal Lines: %s", horizontal_lines)
        if len(horizontal_lines) < 2:
            raise TableDetectionError(
                f"Expected at least 2 horizontal lines to establish one table row,"
                f"found {len(horizontal_lines)}"
            )

        # ---- Skip Header if not Main Page, splice horizontal_lines[] ---
        
        if horizontal_lines[0] < 5:
            logger.debug("horizontal_lines[0] < 5")
            horizontal_lines = horizontal_lines[1:]
            logger.debug("After Change Horizontal Lines: %s", horizontal_lines)

        page_header = cropping.horizontal_img_crop(table_img_gray, 0, horizontal_lines[0])
        logger.debug("Page Header Height: %d", page_header.shape[0])

        if page_header.shape[0] >= 400:
            page_date = date_detection.detect_sheet_date(table_img_gray, horizontal_lines, vertical_lines)
            logger.debug("Detected sheet date: %s", page_date)
            logger.debug("On Main Page, Header Skipped by %d lines", cfg.skip_header_start_row)
            horizontal_lines = horizontal_lines[cfg.skip_header_start_row:]   
            logger.debug("After Header Skipped %s", horizontal_lines)

        else:
            logger.debug("Not on Main Page")

        # --- Stage 5: Iterate over Table Rows, Extract Name, Classify Attendance
        # x-coordinates rebased against table_img_rgb's shifted origin
        # (table_x_start subtracted, since vertical_lines was detected on
        # the *original* full-page image, not the cropped table).
        name_x_start = vertical_lines[cfg.name_col_start] - table_x_start
        name_x_end = vertical_lines[cfg.name_col_end] - table_x_start

        attendance_x_start = vertical_lines[cfg.attendance_col_start] - table_x_start
        attendance_x_end = vertical_lines[cfg.attendance_col_end] - table_x_start

        student_rows, handwritten_bounds = (
            table_detection.split_student_rows_and_handwritten_region(
                horizontal_lines, table_img_rgb.shape[0]
            )
        )

        logger.info(
            "%s Stage 3: Extracting %d student rows (OCR + attendance, workers=%d)",
            page_tag,
            len(student_rows),
            max(1, cfg.ocr_workers),
        )

        # Prepare all row crops first so Tesseract OCR can be dispatched in
        # parallel across rows while preserving exact row ordering.
        row_crops: list[tuple[np.ndarray, np.ndarray]] = []
        for row_top_line, row_bottom_line in student_rows:
            table_row_rgb = cropping.horizontal_img_crop(table_img_rgb, row_top_line, row_bottom_line)

            # Name sub-crop -> grayscale (tesseract_ocr requires Grayscale Img input)
            name_crop_rgb = cropping.vertical_img_crop(table_row_rgb, name_x_start+1, name_x_end-10)
            name_crop_rgb = text_extraction.remove_red_strikethrough(name_crop_rgb)
            name_crop_gray = cv2.cvtColor(name_crop_rgb, cv2.COLOR_RGB2GRAY)

            # Attendance sub-crop -> stays RGB for color classification
            attendance_crop_rgb = cropping.vertical_img_crop(table_row_rgb, attendance_x_start, attendance_x_end)
            row_crops.append((name_crop_gray, attendance_crop_rgb))

        name_crops = [name_crop_gray for name_crop_gray, _ in row_crops]
        if cfg.ocr_workers > 1 and len(name_crops) > 1:
            # pytesseract spawns external tesseract.exe processes, so Python's
            # GIL is released while waiting and ThreadPoolExecutor scales across cores.
            with ThreadPoolExecutor(max_workers=cfg.ocr_workers) as executor:
                ocr_names = list(executor.map(text_extraction.tesseract_ocr, name_crops))
        else:
            ocr_names = [text_extraction.tesseract_ocr(crop) for crop in name_crops]

        student_index = 1
        # Process attendance classification and fuzzy matching in row order.
        for (name_crop_gray, attendance_crop_rgb), ocr_name in zip(row_crops, ocr_names):
            attendance_status, raw_attendance_needs_review = (
                attendance_classification.classify_attendance_with_review(attendance_crop_rgb)
            )

            # Pass each OCR Name for Fuzzy-Matching and Flagging 
            clean_name, match_name, match_score, match_flag = name_matching.match_name(ocr_name, attendance_status, 
                                      cfg.roster, cfg.fuzzy_match_threshold, cfg.low_match_floor)

            # Verify attendance_status is one of the Lieterals
            if attendance_status not in ('Present', 'Absent', 'EMPTY CELL'):
                raise ValueError(f'Invalid attendance status:{attendance_status}')

            # Do not queue genuinely unused blank rows (where both name and
            # attendance cell are empty) for manual attendance review.
            attendance_needs_review = (
                raw_attendance_needs_review and match_flag != EMPTY_ROW_LABEL
            )

            # Init an AttendanceRecord instance for each name, store crops only when flagged
            attendance_record = AttendanceRecord(
                record_index = student_index,
                page_index = img_index,
                ocr_name = ocr_name,
                cleaned_name = clean_name,
                matched_name = match_name,
                match_score = match_score,
                match_flag = match_flag,
                attendance_status = attendance_status,
                attendance_needs_review = attendance_needs_review,
                review_crop = name_crop_gray.copy() if match_flag in REVIEW_FLAGS else None,
                attendance_review_crop = (
                    attendance_crop_rgb.copy() if attendance_needs_review else None
                ),
            )

            page_records.append(attendance_record)
            student_index += 1

        # ---- Detect Handwritten Names at Bottom of Sheet if any ----
        logger.info("%s Stage 4: Checking handwritten-name section", page_tag)
        written_start, written_end = handwritten_bounds
        written_section = cropping.horizontal_img_crop(
            table_img_rgb, written_start, written_end
        )

        written_review_crop = None
        if written_section.size:
            written_names = cropping.vertical_img_crop(
                written_section, name_x_start, name_x_end
            )
            written_review_crop = written_names.copy()
            written_names_gray = cv2.cvtColor(
                written_names, cv2.COLOR_RGB2GRAY
            )
            written_flag = text_extraction.detect_handwritten_names(written_names_gray)
        else:
            written_flag = False

        if written_flag:
            written_attendance_record = AttendanceRecord(
             page_index = img_index,
             record_index = student_index,
             ocr_name = WRITTEN_NAME_MARKER,
             cleaned_name = WRITTEN_NAME_MARKER,
             matched_name = None,
             match_score = 0.0,
             match_flag = NEED_MANUAL_ENTRY_FLAG,
             attendance_status = 'Present',
             review_crop = written_review_crop,
             is_handwritten = True)
            
            page_records.append(written_attendance_record)

        logger.debug("Processed page %d", img_index + 1)
        return page_records, page_date
