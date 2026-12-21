import os
from dataclasses import dataclass

DPI = int(os.getenv("DPI", 300))
BUCKET_NAME = os.getenv("S3_BUCKET", None)   # None = local mode

@dataclass
class PipelineConfig:
    roster: list[str]

    # Used for initial image cropping from column 0 to column 5
    # Results in table columns: Number, Name, Grade, Well Check, Sign In
    img_crop_start: int = 0
    img_crop_end: int = 5

    # Skip Header if scanned pdf is not 1st page of sign in sheet
    skip_header_start_row = 2

    # Used to isolate Name column for OCR pass
    name_col_start: int = 1
    name_col_end: int = 2

    # Used to isolate Sign In column for attendance status classification
    attendance_col_start: int = 3
    attendance_col_end: int = 5

    fuzzy_match_threshold: int = 80
    low_match_floor: int = 30

    # Maximum absolute skew angle (in degrees) allowed before a page is
    # immediately rejected instead of attempting deskewing and table detection.
    max_skew_angle: float = 10.0

    # Number of worker threads for per-row Tesseract OCR.
    # 1 = sequential (deterministic for tests); >1 = ThreadPoolExecutor parallelism.
    ocr_workers: int = 4