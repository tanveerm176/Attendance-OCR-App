import sys
from attendance_ocr_app.core.processing import deskew
sys.modules[__name__] = deskew
