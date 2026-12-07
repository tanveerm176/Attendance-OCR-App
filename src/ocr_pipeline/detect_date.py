import sys
from attendance_ocr_app.core.processing import detect_date
sys.modules[__name__] = detect_date
