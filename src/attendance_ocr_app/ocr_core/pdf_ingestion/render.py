import fitz
import numpy as np
from attendance_ocr_app.ocr_core.config import DPI
from pathlib import Path

def pdf_to_image(pdf_path: Path) -> list[np.ndarray]:
    """
    Render every scanned PDF page at the configured DPI as an RGB array.

    Args:
        pdf_path: path to the scanned PDF file

    Returns:
        A list of H x W x 3 uint8 NumPy arrays in RGB color space,
        with one array per PDF page.
    """
    img_rgb_list = []
    pdf_document = fitz.open(pdf_path)
    
    for page in pdf_document:

        # Render to pixel map - zoom = OCR resolution 300dpi
        zoom = DPI/72 # PDF points to pixels (1 inch = 72 pts)
        mat = fitz.Matrix(zoom, zoom)
        pixmap = page.get_pixmap(matrix=mat)

        """
        Convert to numpy array so OpenCV & MatPlotLib can work with it
        pdf_img.samples = 1D stream of bytes of image
        reshaped to 2D matrix of height x width & 3 color channels
        """
        img_rgb = np.frombuffer(pixmap.samples, dtype=np.uint8,).reshape(
            pixmap.height, pixmap.width, pixmap.n
            )
        img_rgb_list.append(img_rgb)

    # img_gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY)

    pdf_document.close()
    
    return img_rgb_list