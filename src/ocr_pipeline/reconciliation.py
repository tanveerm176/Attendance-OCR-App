import sys
from attendance_ocr_app.core.reconciliation import reconciliation
sys.modules[__name__] = reconciliation
