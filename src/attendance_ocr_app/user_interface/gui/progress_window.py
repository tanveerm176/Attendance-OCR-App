"""Stage-based desktop progress wizard for Attendance OCR.

Guides the operator through four explicit stages:
1. Setup (folder selection & roster loading)
2. OCR Processing (background thread with live progress bar)
3. Manual Review (modal review of flagged names and attendance cells)
4. Export & Summary (Excel export, run report, and error summary)

Between stages, the window waits for the operator to click **Next** so they
always know which stage the application is on and control when it advances.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
import inspect
import logging
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from attendance_ocr_app.data_models.attendance_schema import (
    AttendanceBatch,
    DailyAttendance,
)
from attendance_ocr_app.utilities.logging_config import PACKAGE_LOGGER_NAME
from attendance_ocr_app.utilities.reporting import (
    RunReport,
    append_run_history,
    format_run_report,
    generate_run_report,
)

logger = logging.getLogger(__name__)

STAGES = (
    "1. Setup",
    "2. OCR Processing",
    "3. Manual Review",
    "4. Export & Summary",
)
_SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


class _TkTextLogHandler(logging.Handler):
    """Forward package log records into a thread-safe queue for the UI log box."""

    def __init__(self, log_queue: queue.Queue[tuple[str, object]]) -> None:
        super().__init__(level=logging.INFO)
        self._queue = log_queue
        self.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)-8s | %(message)s", "%H:%M:%S")
        )

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._queue.put(("log", self.format(record)))
        except Exception:
            self.handleError(record)


def _call_with_optional_progress(
    folder_processor: Callable[..., AttendanceBatch],
    folder_path: Path,
    pipeline: object,
    progress_callback: Callable[[int, int, str], None],
) -> AttendanceBatch:
    """Invoke ``folder_processor`` passing ``progress_callback`` if supported."""
    params = inspect.signature(folder_processor).parameters
    if "progress_callback" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    ):
        return folder_processor(
            folder_path,
            pipeline,
            review_callback=None,
            progress_callback=progress_callback,
        )
    return folder_processor(folder_path, pipeline, review_callback=None)


class ProgressWindow:
    """Interactive 4-stage Tkinter wizard with user-gated Next transitions."""

    def __init__(
        self,
        *,
        no_export: bool = False,
        folder_selector: Callable[..., Path | None],
        pdf_finder: Callable[[Path], list[Path]],
        roster_loader: Callable[..., Sequence[str]],
        roster_initializer: Callable[..., bool] | None = None,
        pipeline_factory: Callable[[Sequence[str]], object],
        folder_processor: Callable[..., AttendanceBatch],
        review_runner: Callable[..., None],
        output_path_builder: Callable[[Path], Path],
        audit_path_builder: Callable[[Path], Path],
        exporter: Callable[[AttendanceBatch, Path], None],
        audit_exporter: Callable[[AttendanceBatch, Path], None],
        error_formatter: Callable[[list], str],
        history_writer: Callable[[RunReport], Path] = append_run_history,
    ) -> None:
        self.no_export = no_export
        self.folder_selector = folder_selector
        self.pdf_finder = pdf_finder
        self.roster_initializer = roster_initializer
        self.roster_loader = roster_loader
        self.pipeline_factory = pipeline_factory
        self.folder_processor = folder_processor
        self.review_runner = review_runner
        self.output_path_builder = output_path_builder
        self.audit_path_builder = audit_path_builder
        self.exporter = exporter
        self.audit_exporter = audit_exporter
        self.error_formatter = error_formatter
        self.history_writer = history_writer

        self.root = tk.Tk()
        self.root.title("Attendance OCR")
        self.root.geometry("760x580")
        self.root.minsize(700, 520)

        # Configure a prominent button style so Next / Finish stands out clearly
        # when a stage finishes and waits for user confirmation.
        style = ttk.Style(self.root)
        style.configure("NextReady.TButton", font=("TkDefaultFont", 10, "bold"))

        self._queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._log_handler = _TkTextLogHandler(self._queue)

        self.current_stage = 0
        self.folder_path: Path | None = None
        self.roster: list[str] = []
        self.attendance_batch: AttendanceBatch | None = None
        self.report: RunReport | None = None
        self._start_time: float = 0.0
        self._cancelled = False
        self._finished = False
        self._ocr_running = False
        self._spinner_index = 0
        self._ocr_status_text = ""

        self._build_ui()

    def _build_ui(self) -> None:
        """Construct the stepper bar, progress area, live log box, and buttons."""
        stepper_frame = ttk.Frame(self.root)
        stepper_frame.pack(fill="x", padx=16, pady=(14, 10))

        self._stage_labels: list[ttk.Label] = []
        for idx, title in enumerate(STAGES):
            lbl = ttk.Label(stepper_frame, text=title)
            lbl.pack(side="left", expand=True)
            self._stage_labels.append(lbl)

        ttk.Separator(self.root, orient="horizontal").pack(fill="x", padx=16)

        # Pack the bottom button bar BEFORE the expanding body_frame so Next /
        # Finish / Cancel stay pinned at the bottom and never get cut off when
        # the status text grows in Stage 4.
        button_frame = ttk.Frame(self.root)
        button_frame.pack(side="bottom", fill="x", padx=16, pady=(6, 14))

        self._cancel_button = ttk.Button(
            button_frame, text="Cancel", command=self._on_cancel
        )
        self._cancel_button.pack(side="right")

        self._next_button = ttk.Button(
            button_frame,
            text="Next  ▶",
            command=self._on_next,
            state="disabled",
            style="NextReady.TButton",
        )
        self._next_button.pack(side="right", padx=(0, 8))

        self._select_folder_button = ttk.Button(
            button_frame,
            text="Select Folder...",
            command=self._select_folder,
        )

        body_frame = ttk.Frame(self.root)
        body_frame.pack(fill="both", expand=True, padx=16, pady=12)

        self._stage_heading = ttk.Label(
            body_frame,
            text="",
            font=("TkDefaultFont", 11, "bold"),
        )
        self._stage_heading.pack(anchor="w", pady=(0, 4))

        self._status_label = ttk.Label(
            body_frame,
            text="",
            wraplength=710,
            justify="left",
        )
        self._status_label.pack(anchor="w", pady=(0, 8))

        self._progress_var = tk.DoubleVar(value=0.0)
        self._progress_bar = ttk.Progressbar(
            body_frame,
            variable=self._progress_var,
            maximum=100.0,
            mode="determinate",
        )
        self._progress_bar.pack(fill="x", pady=(0, 10))

        log_frame = ttk.LabelFrame(body_frame, text="Activity Log")
        log_frame.pack(fill="both", expand=True)

        self._log_text = tk.Text(log_frame, height=10, state="disabled", wrap="word")
        scrollbar = ttk.Scrollbar(log_frame, command=self._log_text.yview)
        self._log_text.configure(yscrollcommand=scrollbar.set)
        self._log_text.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
        scrollbar.pack(side="right", fill="y", padx=(0, 6), pady=6)

        self.root.protocol("WM_DELETE_WINDOW", self._on_cancel)

    def _update_stepper(self, active_index: int) -> None:
        """Highlight the active stage and mark prior stages with a checkmark."""
        for idx, (lbl, title) in enumerate(zip(self._stage_labels, STAGES)):
            if idx < active_index or (idx == active_index and self._finished):
                lbl.configure(text=f"✓ {title}", font=("TkDefaultFont", 9, "normal"))
            elif idx == active_index:
                lbl.configure(text=f"▶ {title}", font=("TkDefaultFont", 9, "bold"))
            else:
                lbl.configure(text=title, font=("TkDefaultFont", 9, "normal"))

    def _append_log(self, line: str) -> None:
        """Append a single formatted log line to the read-only activity log."""
        self._log_text.configure(state="normal")
        self._log_text.insert("end", line + "\n")
        self._log_text.see("end")
        self._log_text.configure(state="disabled")

    def _poll_queue(self) -> None:
        """Drain worker-thread log and progress events on the Tk main thread."""
        if self._cancelled:
            return

        while True:
            try:
                event, payload = self._queue.get_nowait()
            except queue.Empty:
                break

            if event == "log":
                self._append_log(str(payload))
            elif event == "ocr_progress":
                idx, total, name = payload  # type: ignore[misc]
                percent = ((idx - 1) / max(1, total)) * 100.0
                self._progress_var.set(percent)
                self._ocr_status_text = f"Processing PDF {idx} of {total}: {name}..."
            elif event == "ocr_done":
                self._ocr_running = False
                self._on_ocr_complete(payload)  # type: ignore[arg-type]
            elif event == "ocr_error":
                self._ocr_running = False
                self._status_label.configure(text=f"OCR failed: {payload}")
                messagebox.showerror("OCR Error", str(payload), parent=self.root)
                self._next_button.configure(state="disabled")

        if self._ocr_running:
            # Animate the spinner on each poll tick while OCR is running on a PDF.
            frame = _SPINNER_FRAMES[self._spinner_index]
            self._spinner_index = (self._spinner_index + 1) % len(_SPINNER_FRAMES)
            self._status_label.configure(text=f"{frame} {self._ocr_status_text}")

        self.root.after(80, self._poll_queue)

    def _enable_next(self, label: str = "Next  ▶") -> None:
        """Enable and focus the Next/Finish button so it is immediately apparent."""
        self._next_button.configure(state="normal", text=label)
        self._next_button.focus_set()

    def _run_stage_1_setup(self) -> None:
        """Stage 1: Display the welcome prompt and let the user choose a folder."""
        self.current_stage = 0
        self._update_stepper(0)
        self._stage_heading.configure(text="Welcome to Attendance OCR")
        self._status_label.configure(
            text=(
                "Select a group folder of scanned PDF sign-in sheets (for example, "
                "SONYC1 or SONYC2) to load its roster and begin."
            )
        )
        self._progress_var.set(0.0)
        self._next_button.configure(state="disabled", text="Next  ▶")
        self._select_folder_button.pack(side="left")
        self._select_folder_button.focus_set()

    def _select_folder(self) -> None:
        """Open the folder picker, count PDFs, load the roster, and enable Next."""
        selected = (
            self.folder_selector(parent=self.root)
            if _accepts_parent(self.folder_selector)
            else self.folder_selector()
        )
        if selected is None:
            logger.info("No folder selected — waiting on Setup screen.")
            return

        try:
            pdf_count = len(self.pdf_finder(selected))
            if self.roster_initializer is not None:
                ready = (
                    self.roster_initializer(parent=self.root)
                    if _accepts_parent(self.roster_initializer)
                    else self.roster_initializer()
                )
                if not ready:
                    self._status_label.configure(
                        text="Roster database setup was cancelled. Select a folder or configure .env to continue."
                    )
                    return
            self.roster = list(self.roster_loader(group_name=selected.name))
        except Exception as exc:
            logger.exception("Setup failed: %s", exc)
            self._status_label.configure(text=f"Setup failed: {exc}")
            messagebox.showerror("Setup Error", str(exc), parent=self.root)
            return

        self.folder_path = selected
        self._progress_var.set(100.0)
        self._status_label.configure(
            text=(
                f"Folder: {selected.name} ({pdf_count} PDF(s)) | "
                f"Roster: {len(self.roster)} student(s).\n\n"
                "✓ Ready — click 'Next  ▶' below to start OCR processing."
            )
        )
        self._enable_next("Next  ▶")

    def _run_stage_2_ocr(self) -> None:
        """Stage 2: Run OCR on a background thread and wait for Next."""
        assert self.folder_path is not None
        self._select_folder_button.pack_forget()
        self.current_stage = 1
        self._update_stepper(1)
        self._stage_heading.configure(text="Stage 2: Running OCR & Attendance Detection")
        self._ocr_running = True
        self._spinner_index = 0
        self._ocr_status_text = "Starting OCR pipeline..."
        self._status_label.configure(text=f"{_SPINNER_FRAMES[0]} {self._ocr_status_text}")
        self._progress_var.set(0.0)
        self._next_button.configure(state="disabled", text="Next  ▶")
        self._start_time = time.perf_counter()

        folder_path = self.folder_path
        pipeline = self.pipeline_factory(self.roster)

        def worker() -> None:
            try:
                batch = _call_with_optional_progress(
                    self.folder_processor,
                    folder_path,
                    pipeline,
                    lambda idx, total, name: self._queue.put(
                        ("ocr_progress", (idx, total, name))
                    ),
                )
                self._queue.put(("ocr_done", batch))
            except Exception as exc:
                logger.exception("OCR worker failed: %s", exc)
                self._queue.put(("ocr_error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_ocr_complete(self, batch: AttendanceBatch) -> None:
        """Handle OCR completion on the main thread and enable Next."""
        self.attendance_batch = batch
        self._progress_var.set(100.0)
        total_rows = sum(len(s.records) for s in batch.attendance_sheets)
        review_count = sum(
            1 for s in batch.attendance_sheets for r in s.records if r.needs_review
        )
        self._status_label.configure(
            text=(
                f"OCR complete: {total_rows} row(s) extracted across "
                f"{len(batch.attendance_sheets)} PDF(s); "
                f"{review_count} row(s) need manual review; "
                f"{len(batch.errors)} error(s).\n\n"
                "✓ Ready — click 'Next  ▶' below to continue."
            )
        )
        self._enable_next("Next  ▶")

    def _run_stage_3_review(self) -> None:
        """Stage 3: Step through any sheets that need manual review."""
        assert self.attendance_batch is not None
        self.current_stage = 2
        self._update_stepper(2)
        self._stage_heading.configure(text="Stage 3: Manual Review")
        self._next_button.configure(state="disabled", text="Next")

        sheets_to_review = [
            sheet
            for sheet in self.attendance_batch.attendance_sheets
            if any(record.needs_review for record in sheet.records)
        ]
        if not sheets_to_review:
            self._progress_var.set(100.0)
            self._status_label.configure(
                text=(
                    "No records require manual review.\n\n"
                    "✓ Ready — click 'Next  ▶' below to proceed to Export & Summary."
                )
            )
            self._enable_next("Next  ▶")
            return

        total = len(sheets_to_review)
        for idx, sheet in enumerate(sheets_to_review, start=1):
            self._progress_var.set(((idx - 1) / total) * 100.0)
            self._status_label.configure(
                text=f"Reviewing {sheet.source_pdf.name} ({idx} of {total})..."
            )
            self.root.update_idletasks()
            self.review_runner(sheet, self.roster, parent=self.root)

        self._progress_var.set(100.0)
        self._status_label.configure(
            text=(
                f"Manual review complete ({total} PDF(s) reviewed).\n\n"
                "✓ Ready — click 'Next  ▶' below to proceed to Export & Summary."
            )
        )
        self._enable_next("Next  ▶")

    def _run_stage_4_export(self) -> None:
        """Stage 4: Export Excel workbooks (unless --no-export) and show summary."""
        assert self.attendance_batch is not None
        self.current_stage = 3
        self._update_stepper(3)
        self._stage_heading.configure(text="Stage 4: Export & Run Summary")
        self._next_button.configure(state="disabled")

        elapsed_seconds = time.perf_counter() - self._start_time
        report = generate_run_report(self.attendance_batch, elapsed_seconds=elapsed_seconds)
        self.report = report

        record_count = report.record_count
        export_msg = ""
        if self.no_export:
            logger.info(
                "Dry run (--no-export): %d rows processed across %d sheet(s); skipping Excel export.",
                record_count,
                len(self.attendance_batch.attendance_sheets),
            )
            export_msg = f"Dry run (--no-export): skipped Excel export ({record_count} rows)."
        elif record_count > 0:
            output_path = self.output_path_builder(self.attendance_batch.source_folder)
            audit_output_path = self.audit_path_builder(output_path)
            self.exporter(self.attendance_batch, output_path)
            self.audit_exporter(self.attendance_batch, audit_output_path)
            logger.info(
                "Done - %d rows written to %s and %s",
                record_count,
                output_path,
                audit_output_path,
            )
            export_msg = f"Exported to:\n  • {output_path}\n  • {audit_output_path}"
        else:
            logger.warning("No attendance records were extracted; skipping Excel export.")
            export_msg = "No attendance records were extracted; skipped Excel export."

        summary_text = format_run_report(report)
        logger.info("%s", summary_text)
        self.history_writer(report)

        if self.attendance_batch.errors:
            err_summary = self.error_formatter(self.attendance_batch.errors)
            logger.warning("%s", err_summary)
            messagebox.showwarning(
                title="Completed with Errors",
                message=err_summary,
                parent=self.root,
            )

        self._finished = True
        self._update_stepper(3)
        self._progress_var.set(100.0)
        self._status_label.configure(text=f"{export_msg}\n\n{summary_text}")
        self._enable_next("Finish  ✓")
        self._cancel_button.configure(state="disabled")

    def _on_next(self) -> None:
        """Advance to the next stage when the operator clicks Next / Finish."""
        if self._finished:
            self.root.destroy()
            return
        if self.current_stage == 0:
            self._run_stage_2_ocr()
        elif self.current_stage == 1:
            self._run_stage_3_review()
        elif self.current_stage == 2:
            self._run_stage_4_export()

    def _on_cancel(self) -> None:
        """Record a cancelled run in history and close the wizard window."""
        self._cancelled = True
        if not self._finished:
            elapsed = (
                time.perf_counter() - self._start_time
                if self._start_time > 0.0
                else 0.0
            )
            batch = self.attendance_batch or AttendanceBatch(
                source_folder=self.folder_path or Path("."),
                attendance_group=None,
            )
            cancelled_report = generate_run_report(
                batch,
                elapsed_seconds=elapsed,
                status="cancelled",
            )
            logger.info("Run cancelled by user at stage %d.", self.current_stage + 1)
            self.history_writer(cancelled_report)
        self.root.destroy()

    def run(self) -> AttendanceBatch | None:
        """Attach the live log handler, start Stage 1, and run the Tk event loop."""
        pkg_logger = logging.getLogger(PACKAGE_LOGGER_NAME)
        pkg_logger.addHandler(self._log_handler)
        try:
            self.root.after(50, self._poll_queue)
            self.root.after(100, self._run_stage_1_setup)
            self.root.mainloop()
        finally:
            pkg_logger.removeHandler(self._log_handler)

        return None if self._cancelled else self.attendance_batch


def _accepts_parent(func: Callable[..., object]) -> bool:
    """Return True if ``func`` accepts a ``parent`` keyword argument."""
    params = inspect.signature(func).parameters
    return "parent" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
