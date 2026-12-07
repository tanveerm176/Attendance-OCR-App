import sys
from attendance_ocr_app.core.ingestion import ingestion
sys.modules[__name__] = ingestion
