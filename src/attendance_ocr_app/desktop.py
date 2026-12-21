"""Run attendance OCR for a selected folder and export the combined results."""

from dotenv import load_dotenv
load_dotenv()  # populates os.environ from .env, before anything else runs

import time
import itertools
import tkinter as tk
import pandas as pd
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

from attendance_ocr_app.ocr_core.config import PipelineConfig
from attendance_ocr_app.ocr_core.pipeline import OCRPipeline
from attendance_ocr_app.input_output.loaders.roster_loader import build_roster
from attendance_ocr_app.input_output.exporters.excel_exporter import (
    export_attendance,
    export_audit_attendance,
)
from attendance_ocr_app.input_output.exporters.output_paths import (
    build_audit_excel_output,
    build_excel_output,
)
from attendance_ocr_app.user_interface.gui.manual_review import review_flagged_records
from attendance_ocr_app.data_models.attendance_schema import AttendanceBatch, DailyAttendance

_package_root = Path(__file__).resolve().parents[1]
if _package_root.name == "src":
    _package_root = _package_root.parent
DEFAULT_INPUT_DIR = _package_root / "data"


def prompt_for_pdf_folder() -> Path | None:
    """Ask the user to select one group's folder of scanned sign-in sheets."""
    root = tk.Tk()
    root.withdraw()  # hide the empty root window, only show the dialog

    try:
        dialog_kwargs = {
            "title": "Select a group folder of scanned sign-in sheets",
        }
        if DEFAULT_INPUT_DIR.is_dir():
            dialog_kwargs["initialdir"] = str(DEFAULT_INPUT_DIR)

        while True:
            selected = filedialog.askdirectory(**dialog_kwargs)
            if selected:
                return Path(selected)

            retry = messagebox.askretrycancel(
                title="No Folder Selected",
                message="No folder was selected. Would you like to try again, or cancel to exit?",
                parent=root,
            )
            if not retry:
                return None
    finally:
        root.destroy()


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


def process_pdf_folder(folder_path: Path, pipeline: OCRPipeline,
    review_callback: Callable[[DailyAttendance], None] | None = None) -> AttendanceBatch:
    """Process PDFs in name order and combine their attendance rows.

    The optional review callback runs on each PDF's results before the next PDF
    starts. Review decisions update the sheets in place.
    """
    # Keep only files with a .pdf extension and process them in a stable,
    # case-insensitive filename order.
    pdf_paths = sorted((path 
                        for path in folder_path.iterdir() 
                        if path.is_file() and path.suffix.casefold() == ".pdf"), 
                        key=lambda path: path.name.casefold())

    if not pdf_paths:
        raise ValueError(f"No PDF files found in selected folder: {folder_path}")

    attendance_batch = AttendanceBatch(
                source_folder=folder_path,
                attendance_group=None)
    
    for pdf_path in pdf_paths:
        print(f"Processing {pdf_path.name}...")
        daily_attendance = pipeline.run(pdf_path)
        

        # Review this PDF before moving on: the pipeline attaches each name crop
        # to its row, and the callback displays flagged rows for roster selection.

        if review_callback is not None:
            review_callback(daily_attendance)

        attendance_batch.attendance_sheets.append(daily_attendance)

    return attendance_batch


def main():
    """Coordinate folder selection, OCR, flagged-name review, and Excel export."""
    folder_path = prompt_for_pdf_folder()
    if folder_path is None:
        print("No folder selected — exiting.")
        return

    # Start the timer
    start_time = time.perf_counter()  
    
    roster = build_roster(group_name=folder_path.name)
    config = PipelineConfig(roster=roster)
    pipeline = OCRPipeline(config=config)

    attendance_batch = process_pdf_folder(
        folder_path,
        pipeline,
        # Reconcile flagged names against the roster in the visual review UI.
        review_callback=lambda attendance: review_flagged_records(attendance, roster)
    )

    output_path = build_excel_output(attendance_batch.source_folder)
    audit_output_path = build_audit_excel_output(output_path)
    export_attendance(attendance_batch, output_path)
    export_audit_attendance(attendance_batch, audit_output_path)


    # print(f"Done - {len(df)} rows written to {output_path}")
    # End the timer
    end_time = time.perf_counter()

    # Calculate total execution time
    execution_time = end_time - start_time
    print(f"Execution time: {execution_time:.6f} seconds")

    return

if __name__ == "__main__":
    main()