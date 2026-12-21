"""Demonstrate immediate page rejection when scan skew exceeds the 10-degree limit.

This self-contained script synthesizes two scanned table pages in memory—one
within the allowed ``±10°`` skew range (``5°``) and one beyond it (``12.5°``
by default)—and runs them through ``OCRPipeline`` without requiring Tesseract
OCR or Excel export:

    .\\.venv\\Scripts\\python.exe scripts\\demo_skew_rejection.py
    .\\.venv\\Scripts\\python.exe scripts\\demo_skew_rejection.py --bad-angle -14.0
"""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from attendance_ocr_app.ocr_core import pipeline as pipeline_module
from attendance_ocr_app.ocr_core.config import PipelineConfig
from attendance_ocr_app.ocr_core.pdf_ingestion.deskew import get_skew_angle
from attendance_ocr_app.ocr_core.pipeline import OCRPipeline
from attendance_ocr_app.utilities.logging_config import configure_logging


def _build_synthetic_table_page(angle_degrees: float) -> np.ndarray:
    """Create a synthetic RGB sign-in-sheet image tilted by ``angle_degrees``.

    Draws a simple grid of dark horizontal and vertical lines on a white page,
    then rotates the page around its center so ``get_skew_angle`` can measure
    a realistic skew angle from actual pixel geometry.
    """
    height, width = 1600, 1600
    page = np.full((height, width, 3), 255, dtype=np.uint8)

    # Draw 6 vertical column dividers (header starts below y=450 so page 1
    # triggers the main-page header check in OCRPipeline._process_page).
    x_positions = [150, 260, 620, 820, 1120, 1450]
    for x in x_positions:
        cv2.line(page, (x, 450), (x, 1400), (0, 0, 0), 3)

    # Draw horizontal row dividers across the full table width.
    for y in range(450, 1401, 125):
        cv2.line(page, (150, y), (1450, y), (0, 0, 0), 3)

    # Rotate the synthetic page around its center to simulate scanner skew.
    center = (width // 2, height // 2)
    rotation_matrix = cv2.getRotationMatrix2D(center, angle_degrees, 1.0)
    return cv2.warpAffine(
        page,
        rotation_matrix,
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderValue=(255, 255, 255),
    )


def run_demo(*, good_angle: float, bad_angle: float, max_skew_angle: float) -> None:
    """Run ``OCRPipeline`` on one acceptable page and one overly skewed page."""
    good_page = _build_synthetic_table_page(good_angle)
    bad_page = _build_synthetic_table_page(bad_angle)

    # Show raw measured angles from get_skew_angle before running the pipeline.
    good_measured = get_skew_angle(cv2.cvtColor(good_page, cv2.COLOR_RGB2GRAY))
    bad_measured = get_skew_angle(cv2.cvtColor(bad_page, cv2.COLOR_RGB2GRAY))
    print(f"Page 1 (tilted {good_angle:+.1f}°): measured skew = {good_measured:+.2f}°")
    print(f"Page 2 (tilted {bad_angle:+.1f}°): measured skew = {bad_measured:+.2f}°")
    print(f"Configured max_skew_angle = ±{max_skew_angle:.1f}°\n")

    # Stub out PDF rendering, date OCR, and name OCR so the demo runs without
    # external PDFs or a local Tesseract installation.
    original_pdf_to_image = pipeline_module.render.pdf_to_image
    original_detect_date = pipeline_module.date_detection.detect_sheet_date
    original_tesseract = pipeline_module.text_extraction.tesseract_ocr
    original_handwritten = pipeline_module.text_extraction.detect_handwritten_names
    original_classify = pipeline_module.attendance_classification.classify_attendance_with_review

    try:
        pipeline_module.render.pdf_to_image = lambda _path: iter([good_page, bad_page])
        pipeline_module.date_detection.detect_sheet_date = (
            lambda _img, _h, _v: datetime(2026, 12, 21)
        )
        pipeline_module.text_extraction.tesseract_ocr = lambda _crop: "Jane Doe"
        pipeline_module.text_extraction.detect_handwritten_names = lambda _crop: False
        pipeline_module.attendance_classification.classify_attendance_with_review = (
            lambda _crop: ("Present", False)
        )

        config = PipelineConfig(
            roster=["Jane Doe"],
            max_skew_angle=max_skew_angle,
            ocr_workers=1,
        )
        result = OCRPipeline(config).run(Path("synthetic_skew_demo.pdf"))
    finally:
        # Restore original functions so this module remains safe to import.
        pipeline_module.render.pdf_to_image = original_pdf_to_image
        pipeline_module.date_detection.detect_sheet_date = original_detect_date
        pipeline_module.text_extraction.tesseract_ocr = original_tesseract
        pipeline_module.text_extraction.detect_handwritten_names = original_handwritten
        pipeline_module.attendance_classification.classify_attendance_with_review = original_classify

    print("--- Pipeline Result Summary ---")
    print(f"Extracted records : {len(result.records)}")
    print(f"Rejected pages    : {len(result.errors)}")
    for err in result.errors:
        print(f"  - Page {err.page_index + 1}: {err.error}")


def main() -> None:
    """Parse CLI options and execute the skew-rejection demo."""
    parser = argparse.ArgumentParser(
        description="Demonstrate immediate rejection of scans exceeding max_skew_angle."
    )
    parser.add_argument(
        "--good-angle",
        type=float,
        default=5.0,
        help="Tilt angle (degrees) for the accepted page (default: 5.0).",
    )
    parser.add_argument(
        "--bad-angle",
        type=float,
        default=12.5,
        help="Tilt angle (degrees) for the rejected page (default: 12.5).",
    )
    parser.add_argument(
        "--max-skew",
        type=float,
        default=10.0,
        help="Maximum allowed skew angle in degrees (default: 10.0).",
    )
    args = parser.parse_args()

    configure_logging()
    run_demo(
        good_angle=args.good_angle,
        bad_angle=args.bad_angle,
        max_skew_angle=args.max_skew,
    )


if __name__ == "__main__":
    main()
