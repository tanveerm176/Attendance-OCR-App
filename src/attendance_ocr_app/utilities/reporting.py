"""Run reporting metrics, formatting, and history persistence."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path

from attendance_ocr_app.data_models.attendance_schema import AttendanceBatch
from attendance_ocr_app.ocr_core.constants import (
    RESOLVED_MANUALLY_FLAG,
    STRONG_MATCH_LABEL,
)

_package_root = Path(__file__).resolve().parents[2]
if _package_root.name == "src":
    _package_root = _package_root.parent

DEFAULT_RUN_HISTORY_PATH = _package_root / "logs" / "run_history.jsonl"


@dataclass(frozen=True)
class RunReport:
    """Summary metrics computed from a completed ``AttendanceBatch`` run."""

    source_folder: str
    pdf_count: int
    page_count: int
    record_count: int
    present_count: int
    absent_count: int
    empty_cell_count: int
    auto_match_count: int
    auto_match_rate: float
    resolved_manually_count: int
    flagged_unreviewed_count: int
    average_match_score: float
    flag_counts: dict[str, int]
    error_count: int
    elapsed_seconds: float
    avg_seconds_per_pdf: float
    status: str = "completed"


def generate_run_report(
    attendance_batch: AttendanceBatch,
    elapsed_seconds: float = 0.0,
    *,
    status: str = "completed",
) -> RunReport:
    """Compute OCR quality, attendance, and throughput metrics for a batch.

    Args:
        attendance_batch: Completed batch containing processed sheets and errors.
        elapsed_seconds: Total wall-clock runtime for the run.

    Returns:
        A populated ``RunReport`` instance.
    """
    all_records = [
        record
        for sheet in attendance_batch.attendance_sheets
        for record in sheet.records
    ]
    pdf_count = len({sheet.source_pdf for sheet in attendance_batch.attendance_sheets})
    page_count = len(
        {
            (sheet.source_pdf, record.page_index)
            for sheet in attendance_batch.attendance_sheets
            for record in sheet.records
        }
    )
    record_count = len(all_records)

    present_count = sum(1 for r in all_records if r.attendance_status == "Present")
    absent_count = sum(1 for r in all_records if r.attendance_status == "Absent")
    empty_cell_count = sum(1 for r in all_records if r.attendance_status == "EMPTY CELL")

    flag_counter = Counter(r.match_flag for r in all_records)
    auto_match_count = flag_counter.get(STRONG_MATCH_LABEL, 0)
    resolved_manually_count = flag_counter.get(RESOLVED_MANUALLY_FLAG, 0)
    flagged_unreviewed_count = sum(1 for r in all_records if r.needs_review)

    # Guard against division by zero when no records or PDFs were produced.
    auto_match_rate = (
        round((auto_match_count / record_count) * 100.0, 1)
        if record_count > 0
        else 0.0
    )
    average_match_score = (
        round(sum(r.match_score for r in all_records) / record_count, 1)
        if record_count > 0
        else 0.0
    )
    avg_seconds_per_pdf = (
        round(elapsed_seconds / pdf_count, 2)
        if pdf_count > 0
        else 0.0
    )

    return RunReport(
        source_folder=str(attendance_batch.source_folder),
        pdf_count=pdf_count,
        page_count=page_count,
        record_count=record_count,
        present_count=present_count,
        absent_count=absent_count,
        empty_cell_count=empty_cell_count,
        auto_match_count=auto_match_count,
        auto_match_rate=auto_match_rate,
        resolved_manually_count=resolved_manually_count,
        flagged_unreviewed_count=flagged_unreviewed_count,
        average_match_score=average_match_score,
        flag_counts=dict(sorted(flag_counter.items())),
        error_count=len(attendance_batch.errors),
        elapsed_seconds=round(elapsed_seconds, 2),
        avg_seconds_per_pdf=avg_seconds_per_pdf,
        status=status,
    )


def format_run_report(report: RunReport) -> str:
    """Format a ``RunReport`` into a concise multi-line summary for logging."""
    header = (
        "Run Summary:"
        if report.status == "completed"
        else f"Run Summary ({report.status}):"
    )
    lines = [
        header,
        f"  PDFs / Pages : {report.pdf_count} PDF(s), {report.page_count} page(s)",
        (
            f"  Rows         : {report.record_count} total "
            f"(Present={report.present_count}, Absent={report.absent_count}, "
            f"Empty={report.empty_cell_count})"
        ),
        (
            f"  Matching     : {report.auto_match_count} Strong Match "
            f"({report.auto_match_rate:.1f}%), {report.resolved_manually_count} Resolved Manually, "
            f"{report.flagged_unreviewed_count} Skipped/Unreviewed, "
            f"Avg Score={report.average_match_score:.1f}"
        ),
        (
            f"  Timing/Errors: {report.elapsed_seconds:.2f}s total "
            f"({report.avg_seconds_per_pdf:.2f}s/PDF), "
            f"{report.error_count} page/PDF error(s)"
        ),
    ]
    return "\n".join(lines)


def append_run_history(
    report: RunReport,
    history_path: Path | None = None,
) -> Path:
    """Append a ``RunReport`` as a JSON line to ``logs/run_history.jsonl``."""
    target_path = history_path or DEFAULT_RUN_HISTORY_PATH
    target_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **asdict(report),
    }
    with open(target_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload) + "\n")
    return target_path
