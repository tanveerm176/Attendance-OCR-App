from datetime import datetime
from pathlib import Path

import numpy as np

from attendance_ocr_app.ocr_core import pipeline as pipeline_module
from attendance_ocr_app.ocr_core.config import PipelineConfig
from attendance_ocr_app.data_models.attendance_schema import AttendanceRecord
from attendance_ocr_app.ocr_core.pipeline import OCRPipeline


def test_pipeline_populates_model_records_and_isolates_dates_and_crops(monkeypatch):
    image = np.full((600, 300, 3), 255, dtype=np.uint8)
    monkeypatch.setattr(pipeline_module.render, "pdf_to_image", lambda _path: [image])
    monkeypatch.setattr(pipeline_module.deskew, "get_skew_angle", lambda _image: 0.0)
    monkeypatch.setattr(
        pipeline_module.table_detection, "get_vertical_line_positions",
        lambda _image: [60, 90, 140, 170, 200, 250],
    )
    monkeypatch.setattr(
        pipeline_module.table_detection, "get_horizontal_line_positions",
        lambda _image: [410, 440, 470, 500, 530, 570],
    )
    monkeypatch.setattr(
        pipeline_module.table_detection, "split_student_rows_and_handwritten_region",
        lambda _lines, _height: ([(470, 500), (500, 530)], (530, 570)),
    )
    dates = iter([datetime(2026, 10, 21), None])
    monkeypatch.setattr(
        pipeline_module.date_detection, "detect_sheet_date", lambda *_args: next(dates)
    )
    monkeypatch.setattr(pipeline_module.text_extraction, "remove_red_strikethrough", lambda crop: crop)
    names = iter(["Student A", "", "Student A", ""])
    monkeypatch.setattr(pipeline_module.text_extraction, "tesseract_ocr", lambda _crop: next(names))
    monkeypatch.setattr(
        pipeline_module.attendance_classification,
        "classify_attendance_with_review",
        lambda _crop: ("Present", False),
    )
    monkeypatch.setattr(pipeline_module.text_extraction, "detect_handwritten_names", lambda _crop: True)
    pipeline = OCRPipeline(PipelineConfig(roster=["Student A"]))

    first = pipeline.run(Path("first.pdf"))
    second = pipeline.run(Path("second.pdf"))

    assert first.sheet_date == datetime(2026, 10, 21)
    assert second.sheet_date is None
    assert [record.record_index for record in first.records] == [1, 2, 3]
    strong, flagged, handwritten = first.records
    assert strong.matched_name == "Student A"
    assert strong.match_score == 100.0
    assert strong.review_crop is None
    assert flagged.needs_review and flagged.review_crop is not None
    assert not np.shares_memory(flagged.review_crop, image)
    assert handwritten.is_handwritten and handwritten.needs_review
    assert handwritten.review_crop is not None
    assert not np.shares_memory(handwritten.review_crop, image)


def test_record_equality_does_not_compare_numpy_crops():
    fields = dict(
        page_index=0,
        record_index=1,
        ocr_name="A",
        cleaned_name="A",
        matched_name=None,
        match_score=0.0,
        match_flag="OCRExtractionError",
        attendance_status="Present",
    )
    left = AttendanceRecord(**fields, review_crop=np.ones((2, 2)))
    right = AttendanceRecord(**fields, review_crop=np.zeros((2, 2)))

    assert left == right


def test_pipeline_continues_when_one_page_fails(monkeypatch):
    bad_page = np.full((600, 300, 3), 255, dtype=np.uint8)
    good_page = np.full((600, 300, 3), 255, dtype=np.uint8)
    monkeypatch.setattr(
        pipeline_module.render, "pdf_to_image", lambda _path: iter([bad_page, good_page])
    )
    monkeypatch.setattr(pipeline_module.deskew, "get_skew_angle", lambda _image: 0.0)

    vertical_calls = iter([
        [60],  # too few lines -> TableDetectionError on page 0
        [60, 90, 140, 170, 200, 250],
    ])
    monkeypatch.setattr(
        pipeline_module.table_detection,
        "get_vertical_line_positions",
        lambda _image: next(vertical_calls),
    )
    monkeypatch.setattr(
        pipeline_module.table_detection,
        "get_horizontal_line_positions",
        lambda _image: [410, 440, 470, 500, 530, 570],
    )
    monkeypatch.setattr(
        pipeline_module.table_detection,
        "split_student_rows_and_handwritten_region",
        lambda _lines, _height: ([(470, 500)], (530, 570)),
    )
    monkeypatch.setattr(
        pipeline_module.date_detection,
        "detect_sheet_date",
        lambda *_args: datetime(2026, 10, 21),
    )
    monkeypatch.setattr(
        pipeline_module.text_extraction, "remove_red_strikethrough", lambda crop: crop
    )
    monkeypatch.setattr(
        pipeline_module.text_extraction, "tesseract_ocr", lambda _crop: "Student A"
    )
    monkeypatch.setattr(
        pipeline_module.attendance_classification,
        "classify_attendance_with_review",
        lambda _crop: ("Present", False),
    )
    monkeypatch.setattr(
        pipeline_module.text_extraction, "detect_handwritten_names", lambda _crop: False
    )

    pipeline = OCRPipeline(PipelineConfig(roster=["Student A"]))
    result = pipeline.run(Path("mixed.pdf"))

    assert result.sheet_date == datetime(2026, 10, 21)
    assert len(result.records) == 1
    assert result.records[0].page_index == 1
    assert result.records[0].matched_name == "Student A"
    assert len(result.errors) == 1
    assert result.errors[0].source_pdf == Path("mixed.pdf")
    assert result.errors[0].page_index == 0
    assert "vertical lines" in result.errors[0].error


def test_pipeline_flags_empty_and_ambiguous_attendance_cells_with_rgb_crop(monkeypatch):
    """Verify populated rows with empty/ambiguous attendance capture RGB crops, while blank rows do not."""
    image = np.full((600, 300, 3), 255, dtype=np.uint8)
    monkeypatch.setattr(pipeline_module.render, "pdf_to_image", lambda _path: iter([image]))
    monkeypatch.setattr(pipeline_module.deskew, "get_skew_angle", lambda _image: 0.0)
    monkeypatch.setattr(
        pipeline_module.table_detection, "get_vertical_line_positions",
        lambda _image: [60, 90, 140, 170, 200, 250],
    )
    monkeypatch.setattr(
        pipeline_module.table_detection, "get_horizontal_line_positions",
        lambda _image: [410, 440, 470, 500, 530, 570],
    )
    monkeypatch.setattr(
        pipeline_module.table_detection, "split_student_rows_and_handwritten_region",
        lambda _lines, _height: ([(470, 500), (500, 530)], (530, 570)),
    )
    monkeypatch.setattr(
        pipeline_module.date_detection, "detect_sheet_date",
        lambda *_args: datetime(2026, 10, 21),
    )
    monkeypatch.setattr(
        pipeline_module.text_extraction, "remove_red_strikethrough", lambda crop: crop
    )
    # Row 1 has a student name; Row 2 is a genuinely blank trailing row.
    names = iter(["Student A", ""])
    monkeypatch.setattr(pipeline_module.text_extraction, "tesseract_ocr", lambda _crop: next(names))
    monkeypatch.setattr(
        pipeline_module.attendance_classification,
        "classify_attendance_with_review",
        lambda _crop: ("EMPTY CELL", True),
    )
    monkeypatch.setattr(
        pipeline_module.text_extraction, "detect_handwritten_names", lambda _crop: False
    )

    pipeline = OCRPipeline(PipelineConfig(roster=["Student A"]))
    result = pipeline.run(Path("attendance_check.pdf"))

    populated_row, blank_row = result.records
    assert populated_row.attendance_needs_review is True
    assert populated_row.needs_review is True
    assert populated_row.attendance_review_crop is not None
    assert populated_row.attendance_review_crop.ndim == 3
    assert not np.shares_memory(populated_row.attendance_review_crop, image)

    assert blank_row.match_flag == "EMPTY CELL"
    assert blank_row.attendance_needs_review is False
    assert blank_row.attendance_review_crop is None


def test_pipeline_parallel_row_ocr_preserves_row_order(monkeypatch):
    """Verify ocr_workers > 1 via ThreadPoolExecutor preserves exact row ordering."""
    image = np.full((600, 300, 3), 255, dtype=np.uint8)
    # Paint distinct grayscale markers into rows 1, 2, 3 so a thread-safe
    # OCR mock can identify each row regardless of worker completion order.
    image[475:495, 95:125] = 10
    image[505:525, 95:125] = 20
    image[535:555, 95:125] = 30

    monkeypatch.setattr(pipeline_module.render, "pdf_to_image", lambda _path: iter([image]))
    monkeypatch.setattr(pipeline_module.deskew, "get_skew_angle", lambda _image: 0.0)
    monkeypatch.setattr(
        pipeline_module.table_detection, "get_vertical_line_positions",
        lambda _image: [60, 90, 140, 170, 200, 250],
    )
    monkeypatch.setattr(
        pipeline_module.table_detection, "get_horizontal_line_positions",
        lambda _image: [410, 440, 470, 500, 530, 560, 590],
    )
    monkeypatch.setattr(
        pipeline_module.table_detection, "split_student_rows_and_handwritten_region",
        lambda _lines, _height: ([(470, 500), (500, 530), (530, 560)], (560, 590)),
    )
    monkeypatch.setattr(
        pipeline_module.date_detection, "detect_sheet_date",
        lambda *_args: datetime(2026, 10, 21),
    )
    monkeypatch.setattr(
        pipeline_module.text_extraction, "remove_red_strikethrough", lambda crop: crop
    )
    marker_map = {10: "Student One", 20: "Student Two", 30: "Student Three"}
    monkeypatch.setattr(
        pipeline_module.text_extraction,
        "tesseract_ocr",
        lambda crop: marker_map[int(crop[10, 10])],
    )
    monkeypatch.setattr(
        pipeline_module.attendance_classification,
        "classify_attendance_with_review",
        lambda _crop: ("Present", False),
    )
    monkeypatch.setattr(
        pipeline_module.text_extraction, "detect_handwritten_names", lambda _crop: False
    )

    pipeline = OCRPipeline(
        PipelineConfig(
            roster=["Student One", "Student Two", "Student Three"],
            ocr_workers=3,
        )
    )
    result = pipeline.run(Path("parallel.pdf"))

    assert [r.matched_name for r in result.records] == [
        "Student One",
        "Student Two",
        "Student Three",
    ]
    assert [r.record_index for r in result.records] == [1, 2, 3]


def test_pipeline_immediately_rejects_page_exceeding_max_skew(monkeypatch):
    """Pages skewed past max_skew_angle must fail fast before deskew or table detection."""
    bad_page = np.full((600, 300, 3), 255, dtype=np.uint8)
    good_page = np.full((600, 300, 3), 255, dtype=np.uint8)

    monkeypatch.setattr(
        pipeline_module.render, "pdf_to_image", lambda _path: iter([bad_page, good_page])
    )
    skew_angles = iter([-12.5, 0.0])
    monkeypatch.setattr(
        pipeline_module.deskew, "get_skew_angle", lambda _image: next(skew_angles)
    )

    correct_skew_calls = []
    monkeypatch.setattr(
        pipeline_module.deskew,
        "correct_skew",
        lambda img, angle: correct_skew_calls.append(angle) or img,
    )

    vertical_calls = []

    def fake_vertical_lines(_image):
        vertical_calls.append(True)
        return [60, 90, 140, 170, 200, 250]

    monkeypatch.setattr(
        pipeline_module.table_detection,
        "get_vertical_line_positions",
        fake_vertical_lines,
    )
    monkeypatch.setattr(
        pipeline_module.table_detection,
        "get_horizontal_line_positions",
        lambda _image: [410, 460, 500, 540],
    )
    monkeypatch.setattr(
        pipeline_module.date_detection,
        "detect_sheet_date",
        lambda _img, _h, _v: datetime(2026, 3, 25),
    )
    monkeypatch.setattr(
        pipeline_module.text_extraction, "tesseract_ocr", lambda _crop: "Jane Doe"
    )
    monkeypatch.setattr(
        pipeline_module.attendance_classification,
        "classify_attendance_with_review",
        lambda _crop: ("Present", False),
    )
    monkeypatch.setattr(
        pipeline_module.text_extraction, "detect_handwritten_names", lambda _crop: False
    )

    pipeline = OCRPipeline(
        PipelineConfig(roster=["Jane Doe"], ocr_workers=1, max_skew_angle=10.0)
    )
    result = pipeline.run(Path("skewed.pdf"))

    # Page 0 is rejected immediately without calling correct_skew or table detection;
    # Page 1 proceeds normally.
    assert correct_skew_calls == []
    assert len(vertical_calls) == 1
    assert len(result.errors) == 1
    assert result.errors[0].page_index == 0
    assert "12.50 degrees" in result.errors[0].error
    assert len(result.records) == 1
    assert result.records[0].matched_name == "Jane Doe"


def test_get_skew_angle_measures_angles_beyond_10_degrees():
    """get_skew_angle must measure >10 degree skews so the pipeline can reject them."""
    import cv2
    from attendance_ocr_app.ocr_core.pdf_ingestion.deskew import get_skew_angle

    # Draw a bright white canvas with several dark horizontal lines, then rotate by 12 degrees.
    canvas = np.full((1200, 1200), 255, dtype=np.uint8)
    for y in range(250, 950, 100):
        cv2.line(canvas, (150, y), (1050, y), 0, 3)

    matrix = cv2.getRotationMatrix2D((600, 600), 12.0, 1.0)
    tilted = cv2.warpAffine(
        canvas, matrix, (1200, 1200), flags=cv2.INTER_LINEAR, borderValue=255
    )

    measured = get_skew_angle(tilted)
    assert abs(measured) > 10.0
    assert abs(abs(measured) - 12.0) < 1.0

