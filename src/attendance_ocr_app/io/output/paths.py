"""Helpers for building Excel workbook paths in the repository output folder."""

from datetime import datetime
from pathlib import Path


OUTPUT_DIR = Path(__file__).resolve().parents[4] / "excel_output"


def build_excel_output(folder_path: Path, run_time: datetime | None = None) -> Path:
    """Create and return a timestamped workbook path in the project output folder."""
    if run_time is None:
        run_time = datetime.now()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    filename = (
        f"{folder_path.name}_{run_time.strftime('%m-%d-%Y_%H-%M-%S-%f')}.xlsx"
    )
    return OUTPUT_DIR / filename
