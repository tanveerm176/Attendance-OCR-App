import sys
from attendance_ocr_app import batch

if __name__ == "__main__":
    raise SystemExit(batch.main())
sys.modules[__name__] = batch
