"""Helpers for building Excel workbook paths in the repository output folder."""

from datetime import datetime
from pathlib import Path

from attendance_ocr_app.utilities.app_paths import get_app_root


OUTPUT_DIR = get_app_root() / "excel_output"
DATA_ENTRY_OUTPUT_DIR = OUTPUT_DIR / "data_entry"
AUDIT_OUTPUT_DIR = OUTPUT_DIR / "data_auditing"


def build_excel_output(folder_path: Path, run_time: datetime | None = None) -> Path:
    """Create and return a timestamped workbook path in the data-entry output folder."""
    if run_time is None:
        run_time = datetime.now()

    DATA_ENTRY_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    date_part = run_time.strftime("%Y-%m-%d")
    time_part = run_time.strftime("%I-%M%p")
    stem = f"{folder_path.name}_{date_part}_{time_part}"
    candidate = DATA_ENTRY_OUTPUT_DIR / f"{stem}.xlsx"
    counter = 2
    while candidate.exists():
        candidate = DATA_ENTRY_OUTPUT_DIR / f"{stem}_{counter}.xlsx"
        counter += 1
    return candidate


def build_audit_excel_output(output_path: Path) -> Path:
    """Return the paired audit workbook path in the auditing output folder."""
    AUDIT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return AUDIT_OUTPUT_DIR / f"{output_path.stem}_audit{output_path.suffix}"
