import sys
from attendance_ocr_app.core.ocr import classification
sys.modules[__name__] = classification
