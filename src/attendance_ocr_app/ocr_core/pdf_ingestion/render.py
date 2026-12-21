from collections.abc import Iterator
from pathlib import Path

import fitz
import numpy as np

from attendance_ocr_app.ocr_core.config import DPI


def pdf_to_image(pdf_path: Path) -> Iterator[np.ndarray]:
    """
    Lazily render each scanned PDF page at the configured DPI as an RGB array.

    Args:
        pdf_path: path to the scanned PDF file

    Yields:
        H x W x 3 uint8 NumPy arrays in RGB color space, one page at a time.
    """
    zoom = DPI / 72  # PDF points to pixels (1 inch = 72 pts)
    mat = fitz.Matrix(zoom, zoom)

    with fitz.open(pdf_path) as pdf_document:
        for page in pdf_document:
            pixmap = page.get_pixmap(matrix=mat)
            img_rgb = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
                pixmap.height, pixmap.width, pixmap.n
            ).copy()
            yield img_rgb