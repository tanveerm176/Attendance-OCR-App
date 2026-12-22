"""Run attendance OCR for a selected folder and export the combined results."""

from dotenv import load_dotenv

from attendance_ocr_app.utilities.app_paths import get_app_root

_package_root = get_app_root()
load_dotenv(_package_root / ".env")  # populates os.environ from .env, before anything else runs

import argparse
import logging
import os
import time
import itertools
import tkinter as tk
import pandas as pd
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

from attendance_ocr_app.database import is_postgresql_configured
from attendance_ocr_app.ocr_core.config import PipelineConfig
from attendance_ocr_app.ocr_core.pipeline import OCRPipeline
from attendance_ocr_app.input_output.loaders import roster_loader
from attendance_ocr_app.input_output.loaders.crosswalk_importer import (
    import_crosswalk_file,
    initialize_roster_database,
    resolve_crosswalk_path,
    sync_crosswalk_if_changed,
)
from attendance_ocr_app.input_output.loaders.roster_loader import (
    build_roster,
    resolve_roster_db_path,
)
from attendance_ocr_app.input_output.exporters.excel_exporter import (
    export_attendance,
    export_audit_attendance,
)
from attendance_ocr_app.input_output.exporters.output_paths import (
    build_audit_excel_output,
    build_excel_output,
)
from attendance_ocr_app.user_interface.gui.manual_review import review_flagged_records
from attendance_ocr_app.user_interface.gui.progress_window import ProgressWindow
from attendance_ocr_app.data_models.attendance_schema import (
    AttendanceBatch,
    DailyAttendance,
    ProcessingError,
)
from attendance_ocr_app.utilities.logging_config import configure_logging
from attendance_ocr_app.utilities.updater import check_for_update
from attendance_ocr_app.utilities.reporting import (
    append_run_history,
    format_run_report,
    generate_run_report,
)

logger = logging.getLogger(__name__)

DEFAULT_INPUT_DIR = _package_root / "data"


def ensure_roster_database_ready(parent: tk.Misc | None = None) -> bool:
    """Ensure a roster database exists, guiding first-time users through setup.

    If PostgreSQL is configured, a text-file override is active, or the SQLite
    database already exists, returns ``True`` immediately. Otherwise, prompts
    the user to initialize the local SQLite database and select a crosswalk
    ``.xlsx`` workbook to populate it.
    """
    if roster_loader.SYNTHETIC_ROSTER_PATH is not None or is_postgresql_configured():
        return True

    db_path = resolve_roster_db_path()
    if db_path.is_file():
        return True

    should_init = messagebox.askyesno(
        title="Student Roster Database Not Found",
        message=(
            f"No student roster database was found at:\n{db_path}\n\n"
            "Would you like to initialize the SQLite database and select your "
            "DYCD Crosswalk Excel file (.xlsx) now?"
        ),
        parent=parent,
    )
    if not should_init:
        return False

    crosswalk_file = filedialog.askopenfilename(
        title="Select Student Crosswalk Excel Workbook",
        filetypes=[("Excel Workbooks", "*.xlsx"), ("All files", "*.*")],
        parent=parent,
    )
    if not crosswalk_file:
        return False

    if Path(crosswalk_file).resolve() != resolve_crosswalk_path().resolve():
        raise ValueError("Selected crosswalk must match CROSSWALK_PATH.")

    initialize_roster_database(db_path=db_path)
    imported_count = import_crosswalk_file(Path(crosswalk_file), db_path=db_path)
    logger.info(
        "Initialized roster database at %s and imported %d student(s).",
        db_path,
        imported_count,
    )
    messagebox.showinfo(
        title="Roster Database Ready",
        message=(
            f"Initialized student database and imported {imported_count} student(s).\n"
            f"Database location: {db_path}"
        ),
        parent=parent,
    )
    return True


def _find_pdf_paths(folder_path: Path) -> list[Path]:
    """Return all PDF files in ``folder_path`` sorted case-insensitively by name.

    Args:
        folder_path: Directory to scan for ``.pdf`` files (non-recursive).

    Returns:
        A sorted list of ``Path`` objects for each PDF file found.
    """
    return sorted(
        (
            path
            for path in folder_path.iterdir()
            # Ignore subdirectories and match both lowercase (.pdf) and uppercase (.PDF).
            if path.is_file() and path.suffix.casefold() == ".pdf"
        ),
        key=lambda path: path.name.casefold(),
    )


def prompt_for_pdf_folder(parent: tk.Misc | None = None) -> Path | None:
    """Ask the user to select a group folder containing scanned PDF sign-in sheets.

    If the user cancels the dialog or chooses a folder with no PDF files, a
    Retry/Cancel popup lets them try again or exit cleanly by returning ``None``.
    When ``parent`` is supplied, dialogs are parented to that existing Tk window
    instead of creating a temporary hidden root window.
    """
    owns_root = parent is None
    dialog_parent = tk.Tk() if owns_root else parent
    if owns_root:
        dialog_parent.withdraw()  # hide the empty root window, only show the dialog

    try:
        dialog_kwargs: dict[str, object] = {
            "title": "Select a group folder of scanned sign-in sheets",
            "parent": dialog_parent,
        }
        if DEFAULT_INPUT_DIR.is_dir():
            dialog_kwargs["initialdir"] = str(DEFAULT_INPUT_DIR)

        while True:
            selected = filedialog.askdirectory(**dialog_kwargs)
            if not selected:
                # The user closed or cancelled the folder picker without choosing a path.
                retry = messagebox.askretrycancel(
                    title="No Folder Selected",
                    message="No folder was selected. Would you like to try again, or cancel to exit?",
                    parent=dialog_parent,
                )
                if not retry:
                    return None
                continue

            folder_path = Path(selected)
            # Verify the selected folder actually contains PDFs before starting OCR,
            # giving the user a chance to pick another folder if it is empty.
            if _find_pdf_paths(folder_path):
                return folder_path

            retry = messagebox.askretrycancel(
                title="No PDFs Found",
                message=(
                    f"No PDF files were found in '{folder_path.name}'. "
                    "Would you like to try again, or cancel to exit?"
                ),
                parent=dialog_parent,
            )
            if not retry:
                return None
    finally:
        if owns_root:
            dialog_parent.destroy()


def prompt_for_date() -> str:
    """Prompt until the user enters a date in MM/DD/YYYY format."""
    while True:
        raw = input("Enter the sign-in sheet date (MM/DD/YYYY): ").strip()
        try:
            # validate the format, but keep the original string for the output
            datetime.strptime(raw, "%m/%d/%Y")
            return raw
        except ValueError:
            print(f"'{raw}' isn't a valid MM/DD/YYYY date — try again.")


def process_pdf_folder(
    folder_path: Path,
    pipeline: OCRPipeline,
    review_callback: Callable[[DailyAttendance], None] | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> AttendanceBatch:
    """Process PDFs in name order and combine their attendance rows.

    The optional review callback runs on each PDF's results before the next PDF
    starts. The optional progress callback receives ``(index, total, filename)``
    before each PDF begins so callers can update a UI without importing Tkinter.
    """
    # Keep only files with a .pdf extension and process them in a stable,
    # case-insensitive filename order.
    pdf_paths = _find_pdf_paths(folder_path)

    if not pdf_paths:
        raise ValueError(f"No PDF files found in selected folder: {folder_path}")

    attendance_batch = AttendanceBatch(
                source_folder=folder_path,
                attendance_group=None)
    
    total_pdfs = len(pdf_paths)
    for index, pdf_path in enumerate(pdf_paths, start=1):
        if progress_callback is not None:
            progress_callback(index, total_pdfs, pdf_path.name)
        logger.debug("Processing %s...", pdf_path.name)
        try:
            daily_attendance = pipeline.run(pdf_path)
        except Exception as exc:
            # Record PDF-level failures (e.g., corrupt file) so remaining PDFs
            # in the folder still get processed and exported.
            logger.exception("Error processing %s: %s", pdf_path.name, exc)
            attendance_batch.errors.append(
                ProcessingError(
                    source_pdf=pdf_path,
                    page_index=None,
                    error=str(exc),
                )
            )
            continue

        # Aggregate any per-page errors from this PDF into the batch summary.
        attendance_batch.errors.extend(daily_attendance.errors)

        # Don't open the manual review UI or add an empty sheet if all pages failed.
        if not daily_attendance.records:
            continue

        # Review this PDF before moving on: the pipeline attaches each name crop
        # to its row, and the callback displays flagged rows for roster selection.

        if review_callback is not None:
            review_callback(daily_attendance)

        attendance_batch.attendance_sheets.append(daily_attendance)

    return attendance_batch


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


def _show_error_warning(summary: str) -> None:
    """Display a Tkinter warning dialog summarizing skipped pages or PDFs."""
    # Create a temporary hidden root window because the folder-picker root was
    # already destroyed before OCR started.
    root = tk.Tk()
    root.withdraw()
    try:
        messagebox.showwarning(
            title="Completed with Errors",
            message=summary,
            parent=root,
        )
    finally:
        root.destroy()


def run_desktop_wizard(
    *,
    no_export: bool = False,
    ocr_workers: int | None = None,
) -> AttendanceBatch | None:
    """Synchronize the roster at startup and launch the desktop wizard."""
    workers = max(1, ocr_workers if ocr_workers is not None else min(4, os.cpu_count() or 1))
    if not ensure_roster_database_ready():
        return None
    if roster_loader.SYNTHETIC_ROSTER_PATH is None:
        sync_crosswalk_if_changed(resolve_crosswalk_path())
    wizard = ProgressWindow(
        no_export=no_export,
        folder_selector=prompt_for_pdf_folder,
        pdf_finder=_find_pdf_paths,
        roster_initializer=None,
        roster_loader=build_roster,
        pipeline_factory=lambda roster: OCRPipeline(
            config=PipelineConfig(roster=list(roster), ocr_workers=workers)
        ),
        folder_processor=process_pdf_folder,
        review_runner=review_flagged_records,
        output_path_builder=build_excel_output,
        audit_path_builder=build_audit_excel_output,
        exporter=export_attendance,
        audit_exporter=export_audit_attendance,
        error_formatter=_format_error_summary,
    )
    return wizard.run()


def main(argv: Sequence[str] | None = None) -> None:
    """Coordinate folder selection, OCR, flagged-name review, and Excel export.

    Args:
        argv: Optional command-line argument sequence. When omitted, arguments
            are read from ``sys.argv``. Supports ``--no-export`` to run the
            full desktop workflow (including manual review) without writing
            Excel workbooks.
    """
    parser = argparse.ArgumentParser(
        description="Run attendance OCR with the desktop folder picker and review GUI."
    )
    parser.add_argument(
        "--no-export",
        action="store_true",
        help="Run OCR and manual review without writing Excel workbooks",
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
    args = parser.parse_args(argv)
    configure_logging(level=logging.DEBUG if args.verbose else logging.INFO)
    check_for_update()

    try:
        run_desktop_wizard(no_export=args.no_export, ocr_workers=args.workers)
    except Exception as exc:
        logger.exception("Desktop startup or processing failed: %s", exc)
        messagebox.showerror("Attendance OCR Error", str(exc))

if __name__ == "__main__":
    main()