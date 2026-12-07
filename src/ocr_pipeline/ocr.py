import sys
from attendance_ocr_app.core.ocr import ocr
sys.modules[__name__] = ocr
