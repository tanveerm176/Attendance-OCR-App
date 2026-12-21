import inspect
from pathlib import Path

import fitz
import numpy as np
import pytest

from attendance_ocr_app.ocr_core.pdf_ingestion.render import pdf_to_image


def test_load_pdf_yields_rgb_numpy_arrays_lazily_for_each_page(tmp_path):
    pdf_path = tmp_path / "two-pages.pdf"
    document = fitz.open()
    for _ in range(2):
        page = document.new_page(width=72, height=72)
        page.draw_rect(fitz.Rect(10, 10, 62, 62), color=(0, 0, 0), width=1)
    document.save(pdf_path)
    document.close()

    page_iter = pdf_to_image(pdf_path)

    assert inspect.isgenerator(page_iter)
    images = list(page_iter)
    assert len(images) == 2
    assert all(isinstance(image, np.ndarray) for image in images)
    assert all(image.ndim == 3 and image.shape[2] == 3 for image in images)
    assert all(image.dtype == np.uint8 for image in images)
    assert all(image.shape[0] > 0 and image.shape[1] > 0 for image in images)


def test_load_pdf_invalid_path_raises():
    with pytest.raises(Exception):
        next(pdf_to_image(Path(__file__).parent / "nonexistent.pdf"))
