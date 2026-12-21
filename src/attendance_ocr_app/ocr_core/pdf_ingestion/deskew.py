import numpy as np
import cv2


def get_skew_angle(
    gray_img: np.ndarray,
    *,
    max_detection_angle: float = 20.0,
) -> float:
    """Estimate the page skew angle in degrees using Hough line detection.

    The detection window (``max_detection_angle``, default ``±20°``) is
    intentionally wider than the pipeline's rejection threshold (``±10°``) so
    that overly skewed scans can still be measured and explicitly rejected
    rather than silently returning ``0``.

    Args:
        gray_img: 2D grayscale image of the full page.
        max_detection_angle: Maximum absolute angle (in degrees) from
            horizontal for a detected Hough line to be included in the median.

    Returns:
        Median skew angle in degrees, or ``0`` if no qualifying lines are found.
    """
    # Binarize and invert
    _, binary = cv2.threshold(gray_img, 150, 255, cv2.THRESH_BINARY_INV)
    
    # Edge detection first — Hough works on edges not filled regions
    edges = cv2.Canny(binary, 50, 150, apertureSize=3)
    
    # Detect lines using Hough transform
    # rho=1, theta=pi/1800 → 1 pixel and 0.1 degree resolution
    # threshold=650 → minimum votes to be considered a line
    lines = cv2.HoughLines(edges, 1, np.pi/1800, threshold=650)
    
    if lines is None:
        return 0
    
    # Extract angles from all detected lines within the detection window.
    angles = []
    for line in lines:
        rho, theta = line[0]
        # Convert to degrees, center around 0
        angle = np.degrees(theta) - 90
        # Keep near-horizontal lines (table rows) within the detection window
        if -max_detection_angle < angle < max_detection_angle:
            angles.append(angle)
    
    if not angles:
        return 0
    
    # Median is more robust than mean — ignores outliers
    skew_angle = float(np.median(angles))
    return skew_angle

def correct_skew(img: np.ndarray, skew_angle: float) -> np.ndarray:

    (h, w) = img.shape[:2]
    center = (w // 2, h // 2)
    M = cv2.getRotationMatrix2D(center, skew_angle, 1.0)
    deskewed_img = cv2.warpAffine(img, M, (w, h),
                               flags=cv2.INTER_CUBIC,
                               borderMode=cv2.BORDER_REPLICATE)
    return deskewed_img