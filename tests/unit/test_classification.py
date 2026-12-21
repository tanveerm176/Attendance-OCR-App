from pathlib import Path
import cv2
import numpy as np
from attendance_ocr_app.ocr_core.ocr.attendance_classification import (
    classify_attendance,
    classify_attendance_with_review,
)

SAMPLE_DATA = Path(__file__).resolve().parents[1] / "fixtures" / "sample_data"
PRESENT_CELL = SAMPLE_DATA / "present_cell.png"
ABSENT_CELL = SAMPLE_DATA / "absent_cell.png"

present_img = cv2.imread(PRESENT_CELL)
assert present_img is not None
present_img_rgb = cv2.cvtColor(present_img, cv2.COLOR_BGR2RGB)

absent_img = cv2.imread(ABSENT_CELL)
assert absent_img is not None
absent_img_rgb = cv2.cvtColor(absent_img, cv2.COLOR_BGR2RGB)

def test_present_classification():
    assert present_img_rgb is not None
    assert classify_attendance(present_img_rgb) == 'Present'
    assert classify_attendance_with_review(present_img_rgb) == ('Present', False)

def test_absent_classification():
    assert absent_img_rgb is not None
    assert classify_attendance(absent_img_rgb) == 'Absent'
    assert classify_attendance_with_review(absent_img_rgb) == ('Absent', False)


def test_empty_and_neutral_ink_cells_are_flagged_for_review():
    """Verify empty cells and neutral/black-ink cells trigger attendance review."""
    empty_cell = np.full((30, 80, 3), 255, dtype=np.uint8)
    assert classify_attendance_with_review(empty_cell) == ('EMPTY CELL', True)

    # Dark gray/black ink (R=G=B=40, saturation=0) with slight variation so
    # not_background catches >= 30 pixels without triggering red/blue hue.
    black_ink_cell = np.full((30, 80, 3), 255, dtype=np.uint8)
    black_ink_cell[10:20, 20:50] = (40, 42, 38)
    status, needs_review = classify_attendance_with_review(black_ink_cell)
    assert status == 'Absent'
    assert needs_review is True

