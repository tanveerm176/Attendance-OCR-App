import sys
from attendance_ocr_app.core.detection import table_detection
sys.modules[__name__] = table_detection
