"""Headless batch entry point for processing attendance PDFs."""

from __future__ import annotations

import argparse
import logging
import os
import time
from pathlib import Path, PurePosixPath, PureWindowsPath
from collections.abc import Sequence

from dotenv import load_dotenv

from attendance_ocr_app.input_output.exporters.excel_exporter import (
    export_attendance,
    export_audit_attendance,
)
from attendance_ocr_app.input_output.exporters.output_paths import (
    build_audit_excel_output,
    build_excel_output,
)
from attendance_ocr_app.input_output.loaders import roster_loader
from attendance_ocr_app.input_output.loaders.crosswalk_importer import (
    resolve_crosswalk_path,
    sync_crosswalk_if_changed,
)
from attendance_ocr_app.input_output.loaders.roster_loader import build_roster
from attendance_ocr_app.ocr_core.config import PipelineConfig
from attendance_ocr_app.utilities.app_paths import get_app_root

load_dotenv(get_app_root() / ".env")

from attendance_ocr_app.ocr_core.pipeline import OCRPipeline
from attendance_ocr_app.data_models.attendance_schema import (
    AttendanceBatch,
    ProcessingError,
)
from attendance_ocr_app.utilities.logging_config import configure_logging
from attendance_ocr_app.utilities.reporting import (
    append_run_history,
    format_run_report,
    generate_run_report,
)

logger = logging.getLogger(__name__)


def _format_error_summary(errors: list[ProcessingError]) -> str:
    """Format skipped PDFs and pages into a readable multi-line summary."""
    lines = [f"Skipped {len(errors)} item(s) due to errors:"]
    for err in errors:
        # Convert 0-based page_index to 1-based for end-user readability.
        location = (
            f"page {err.page_index + 1}"
            if err.page_index is not None
            else "entire PDF"
        )
        lines.append(f"  - {err.source_pdf.name} ({location}): {err.error}")
    return "\n".join(lines)


def _source_pdf_path(
    pdf_path: Path,
    input_dir: Path,
    source_path_root: str | None,
) -> str:
    """Build the source path value to store for a processed PDF.

    Without an override, return the PDF's resolved local path. With an
    override, preserve the path style of the supplied root (Windows or
    POSIX) while appending the PDF's path relative to the input directory.
    """
    if source_path_root is None:
        return str(pdf_path.resolve())

    # Store a path that users can access from their host, even if OCR runs
    # inside a container with a different view of the filesystem.
    relative_path = pdf_path.relative_to(input_dir)
    # Pure paths join components without interpreting them on this host OS.
    windows_root = PureWindowsPath(source_path_root)
    if windows_root.drive or "\\" in source_path_root:
        return str(windows_root.joinpath(*relative_path.parts))

    return str(PurePosixPath(source_path_root).joinpath(*relative_path.parts))


def process_pdf_folder(
    folder_path: Path,
    pipeline: OCRPipeline,
    *,
    source_path_root: str | None = None,
) -> AttendanceBatch:
    """Run OCR on each PDF in a folder and collect the resulting sheets.

    PDFs are processed in case-insensitive filename order. Review crops are
    discarded and the selected source path is attached to each sheet.

    Args:
        folder_path: Directory containing the PDF attendance sheets.
        pipeline: Configured OCR pipeline used to process each PDF.
        source_path_root: Optional path prefix for workbook source links. When
            omitted, each PDF's resolved local path is used.

    Returns:
        A batch containing all processed sheets.

    Raises:
        ValueError: If the input directory does not exist or contains no PDFs.
    """
    input_dir = folder_path.resolve()
    if not input_dir.is_dir():
        raise ValueError(f"PDF input directory does not exist: {input_dir}")

    pdf_paths = sorted(
        (
            path
            for path in input_dir.iterdir()
            # Ignore directories and accept extensions like .PDF as well.
            if path.is_file() and path.suffix.casefold() == ".pdf"
        ),
        # Consistent ordering makes batch output predictable across runs.
        key=lambda path: path.name.casefold(),
    )
    if not pdf_paths:
        raise ValueError(f"No PDF files found in input directory: {input_dir}")

    attendance_batch = AttendanceBatch(
        source_folder = folder_path,
        attendance_group = None)
    
    for pdf_path in pdf_paths:
        logger.info("Processing %s...", pdf_path.name)

        try:
            daily_attendance = pipeline.run(pdf_path)
        except Exception as exc:
            # If the PDF itself cannot be opened or raises outside per-page
            # handling, record it as a PDF-level error and continue the batch.
            logger.exception("Error processing %s: %s", pdf_path.name, exc)
            attendance_batch.errors.append(
                ProcessingError(
                    source_pdf=pdf_path,
                    page_index=None,
                    error=str(exc),
                )
            )
            continue

        # Collect any per-page errors recorded inside pipeline.run().
        attendance_batch.errors.extend(daily_attendance.errors)

        # Skip adding an empty DailyAttendance sheet if every page failed.
        if not daily_attendance.records:
            continue

        # Image crops are only for interactive review, not for the workbook.
        # Replace any pipeline-provided path with the path chosen for this run.
        for record in daily_attendance.records:
            record.review_crop = None
            record.attendance_review_crop = None

        daily_attendance.source_pdf_display_path = _source_pdf_path(
            pdf_path,
            input_dir,
            source_path_root,
        )

        attendance_batch.attendance_sheets.append(daily_attendance)

    return attendance_batch


def run_batch(
    input_dir: Path,
    *,
    roster_path: Path | None = None,
    source_path_root: str | None = None,
    no_export: bool = False,
    log_level: int = logging.INFO,
    ocr_workers: int | None = None,
) -> Path | None:
    """Configure the OCR pipeline, process the input folder, and export Excel.

    Args:
        input_dir: Group folder containing the PDF attendance sheets. When
            using the database roster, the folder name must match a roster
            group, such as ``SONYC1`` or ``SONYC2``.
        roster_path: Optional text file to use instead of the database roster.
        source_path_root: Optional path prefix to record in source links,
            useful when the process runs in Docker but users need host paths.
        no_export: When ``True``, skip writing Excel workbooks and return
            ``None`` (useful for test runs).
        log_level: Console logging threshold (e.g., ``logging.INFO`` or ``logging.DEBUG``).

    Returns:
        The generated workbook path in the package's output directory, or
        ``None`` when ``no_export`` is enabled or no records were extracted.
    """
    configure_logging(level=log_level)
    start_time = time.perf_counter()

    if roster_path is not None:
        roster = build_roster(roster_path=roster_path)
    else:
        if roster_loader.SYNTHETIC_ROSTER_PATH is None:
            sync_crosswalk_if_changed(resolve_crosswalk_path())
        roster = build_roster(group_name=input_dir.name)

    workers = max(1, ocr_workers if ocr_workers is not None else min(4, os.cpu_count() or 1))
    pipeline = OCRPipeline(config=PipelineConfig(roster=roster, ocr_workers=workers))
    attendance_batch = process_pdf_folder(
        input_dir,
        pipeline,
        source_path_root=source_path_root,
    )

    elapsed_seconds = time.perf_counter() - start_time
    report = generate_run_report(attendance_batch, elapsed_seconds=elapsed_seconds)

    record_count = sum(len(sheet.records) for sheet in attendance_batch.attendance_sheets)
    output_path: Path | None = None
    if no_export:
        # Skip workbook creation when the user only wants to test OCR/errors.
        logger.info(
            "Dry run (--no-export): %d rows processed across %d sheet(s); skipping Excel export.",
            record_count,
            len(attendance_batch.attendance_sheets),
        )
    elif record_count > 0:
        output_path = build_excel_output(input_dir)
        audit_output_path = build_audit_excel_output(output_path)
        export_attendance(attendance_batch, output_path)
        export_audit_attendance(attendance_batch, audit_output_path)
        logger.info("Done - %d rows written to %s and %s", record_count, output_path, audit_output_path)
    else:
        logger.warning("No attendance records were extracted; skipping Excel export.")

    logger.info("%s", format_run_report(report))
    append_run_history(report)

    if attendance_batch.errors:
        logger.warning("%s", _format_error_summary(attendance_batch.errors))

    return output_path


def main(argv: Sequence[str] | None = None) -> int:
    """Parse command-line options and run a headless attendance batch.

    Flagged names are not opened in a GUI during this run; they remain marked
    for review in the exported workbook.

    Args:
        argv: Optional command-line argument sequence. If omitted, arguments
            are read from the process command line.

    Returns:
        Zero after the batch completes successfully.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Process attendance PDFs without opening the desktop review GUI. "
            "Review flagged rows in the exported workbook."
        )
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        required=True,
        help=(
            "Group folder containing PDF attendance sheets; the folder name "
            "must match a database roster group unless --roster is provided"
        ),
    )
    parser.add_argument(
        "--roster",
        type=Path,
        help=(
            "Optional text roster file; when provided, the database roster "
            "and folder-name group lookup are bypassed"
        ),
    )
    parser.add_argument(
        "--source-path-root",
        help=(
            "Path prefix to write in Excel instead of the input path visible to "
            "the process; useful for recording a host path when running in Docker"
        ),
    )
    parser.add_argument(
        "--no-export",
        action="store_true",
        help="Run OCR without writing Excel workbooks (useful for test runs)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Number of worker threads for row OCR (1 = sequential, >1 = parallel)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable verbose DEBUG logging on the console",
    )
    # Accept an argv parameter so the CLI can also be exercised directly in tests.
    args = parser.parse_args(argv)

    run_batch(
        args.input_dir,
        roster_path=args.roster,
        source_path_root=args.source_path_root,
        no_export=args.no_export,
        log_level=logging.DEBUG if args.verbose else logging.INFO,
        ocr_workers=args.workers,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
