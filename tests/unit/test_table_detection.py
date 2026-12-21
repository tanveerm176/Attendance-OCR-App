import pytest
import cv2
import numpy as np
from attendance_ocr_app.ocr_core.segmentation.table_detection import (
    get_vertical_line_positions,
    get_horizontal_line_positions,
    split_student_rows_and_handwritten_region,
)


@pytest.fixture
def sample_image():
    image = np.full((1200, 1000), 255, dtype=np.uint8)
    for x_position in range(100, 901, 100):
        cv2.line(image, (x_position, 100), (x_position, 1100), 0, 2)
    for y_position in range(100, 1101, 100):
        cv2.line(image, (100, y_position), (900, y_position), 0, 2)
    return image

"""TEST get_vertical_line_positions()"""
def test_vertical_returns_list(sample_image):
    img_gray = sample_image
    result = get_vertical_line_positions(img_gray)
    assert isinstance(result, list)

def test_vertical_list_returns_correct_count(sample_image):
    img_gray = sample_image
    result = get_vertical_line_positions(img_gray)
    assert len(result) == 9

def test_vertical_positions_are_sorted(sample_image):
    img_gray = sample_image
    result = get_vertical_line_positions(img_gray)
    assert result == sorted(result)

def test_vertical_positions_within_image_bounds(sample_image):
    img_gray = sample_image
    result = get_vertical_line_positions(img_gray)
    width = img_gray.shape[1]
    assert all(0 <= x < width for x in result)

"""TEST get_horizontal_line_positions()"""
def test_horizontal_returns_list(sample_image):
    img_gray = sample_image
    result = get_horizontal_line_positions(img_gray)
    assert isinstance(result, list)

def test_horizontal_list_returns_correct_count(sample_image):
    img_gray = sample_image
    result = get_horizontal_line_positions(img_gray)
    assert len(result) > 10

def test_horizontal_positions_are_sorted(sample_image):
    img_gray = sample_image
    result = get_horizontal_line_positions(img_gray)
    assert result == sorted(result)

def test_horizontal_positions_within_image_bounds(sample_image):
    img_gray = sample_image
    result = get_horizontal_line_positions(img_gray)
    height = img_gray.shape[0]
    assert all(0 <= y < height for y in result)


def test_split_student_rows_uses_terminal_large_gap_for_handwriting():
    horizontal_lines = [2000, 2073, 2146, 2366, 2386]

    rows, handwritten_region = split_student_rows_and_handwritten_region(
        horizontal_lines, image_height=2550
    )

    assert rows == [(2000, 2073), (2073, 2146)]
    assert handwritten_region == (2146, 2365)


def test_split_student_rows_caps_handwriting_region_in_very_large_gap():
    horizontal_lines = [2000, 2073, 2146, 2700]

    rows, handwritten_region = split_student_rows_and_handwritten_region(
        horizontal_lines, image_height=2800
    )

    assert rows == [(2000, 2073), (2073, 2146)]
    assert handwritten_region == (2146, 2365)


def test_split_student_rows_bounds_handwriting_below_table():
    horizontal_lines = [2000, 2073, 2146]

    rows, handwritten_region = split_student_rows_and_handwritten_region(
        horizontal_lines, image_height=2250
    )

    assert rows == [(2000, 2073), (2073, 2146)]
    assert handwritten_region == (2146, 2250)
