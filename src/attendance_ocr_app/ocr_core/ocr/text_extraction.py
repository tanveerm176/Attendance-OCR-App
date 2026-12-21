import os
from pathlib import Path
import shutil
import cv2
import numpy as np
import pytesseract
from attendance_ocr_app.ocr_core.reconciliation.name_matching import clean_ocr_name


def _resolve_tesseract_cmd() -> str | None:
    """Resolve the path to ``tesseract.exe`` for ``pytesseract``.

    Checks ``TESSERACT_CMD`` first (supporting either an executable path or a
    containing directory), then ``PATH`` via ``shutil.which``, and finally
    common Windows installation directories so packaged ``.exe`` builds work
    even when Tesseract is not on ``PATH``.
    """
    env_cmd = os.getenv("TESSERACT_CMD", "").strip()
    if env_cmd:
        env_path = Path(env_cmd)
        if env_path.is_dir():
            candidate = env_path / "tesseract.exe"
            if candidate.is_file():
                return str(candidate)
        return env_cmd

    on_path = shutil.which("tesseract")
    if on_path:
        return on_path

    common_windows_paths = [
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
        Path.home() / "AppData" / "Local" / "Programs" / "Tesseract-OCR" / "tesseract.exe",
    ]
    local_app_data = os.getenv("LOCALAPPDATA", "").strip()
    if local_app_data:
        common_windows_paths.append(
            Path(local_app_data) / "Programs" / "Tesseract-OCR" / "tesseract.exe"
        )

    for candidate in common_windows_paths:
        if candidate.is_file():
            return str(candidate)

    return None


tesseract_cmd = _resolve_tesseract_cmd()
if tesseract_cmd:
    pytesseract.pytesseract.tesseract_cmd = tesseract_cmd


def preprocess_for_ocr(gray_img: np.ndarray) -> np.ndarray:
    # 2. Threshold (Invert: White text/line on Black background)
    _, binary = cv2.threshold(gray_img, 180, 255, cv2.THRESH_BINARY_INV)

    # 4. Slightly thicken (dilate) the 'Ink Free' font strokes 
    # This fills in thin gaps in stylized fonts that make '2' look like '7'
    kernel_dilate = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
    thickened = cv2.dilate(binary, kernel_dilate, iterations=1)

    # 5. Invert back for Tesseract (Black text on White)
    processed = cv2.bitwise_not(thickened)
    
    return processed


def remove_red_strikethrough(image_rgb: np.ndarray) -> np.ndarray:
    """Remove red marks from an RGB crop before it is converted to grayscale.

    The image is converted to HSV so red can be identified across the hue
    range's wraparound at zero. Pixels matching either red hue range are
    combined into a mask, then OpenCV inpaints those pixels from nearby
    content so the mark is less likely to interfere with name OCR.

    If no red pixels are found, return an unchanged copy of the input.
    """
    if image_rgb.ndim != 3 or image_rgb.shape[2] != 3:
        raise ValueError(
            f"Expected an RGB image with 3 channels, received {image_rgb.shape}"
        )

    # HSV separates hue from brightness and saturation, making red ink easier
    # to detect than with fixed RGB channel comparisons.
    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)

    # Red straddles the beginning/end of OpenCV's hue range, so cover both.
    lower_red = cv2.inRange(hsv, np.array([0, 45, 50]), np.array([10, 255, 255]))
    upper_red = cv2.inRange(hsv, np.array([170, 45, 50]), np.array([180, 255, 255]))
    red_mask = cv2.bitwise_or(lower_red, upper_red)

    if not np.any(red_mask):
        return image_rgb.copy()

    # Replace masked pixels using nearby image content rather than white, which
    # could erase parts of letters where the strike crosses the printed name.
    return cv2.inpaint(image_rgb, red_mask, 3, cv2.INPAINT_TELEA)


def remove_strikethrough_artifacts(ocr_result: str) -> str:
    """Remove common OCR artifacts caused by strikethrough marks."""
    return ocr_result.translate(str.maketrans("", "", "™~-—.")).strip()


def tesseract_ocr(image_cell_gray: np.ndarray) -> str:
    assert image_cell_gray.ndim == 2, f'Expected Grayscale Image with 2 channels, received {image_cell_gray.shape}'
    processed = preprocess_for_ocr(image_cell_gray)
    ocr_result = pytesseract.image_to_string(processed).strip()

    # print(f'OCR RESULT---->:{ocr_result}')

    # if tesseract ocr fails on processed, try on just tesseract
    if ocr_result == '':
        only_tesseract = pytesseract.image_to_string(image_cell_gray).strip()

        # cv2.imwrite(f"reporting/OCR_failed_{clean_ocr_name(only_tesseract)}.png", 
        #             processed)

        # print(f'OCR RETRY----->:{only_tesseract}')

        return remove_strikethrough_artifacts(only_tesseract)

    return remove_strikethrough_artifacts(ocr_result)


def detect_handwritten_names(image_cell_gray: np.ndarray) -> bool:
    handwritten_flag = False

    written_ocr = tesseract_ocr(image_cell_gray)
    # print(written_ocr)
    
    if written_ocr != '':
        handwritten_flag = True

    return handwritten_flag 