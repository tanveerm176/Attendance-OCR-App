from datetime import datetime
from pathlib import Path
import time

from attendance_ocr_app.data_models.attendance_schema import (
    AttendanceBatch,
    AttendanceRecord,
    DailyAttendance,
)
from attendance_ocr_app.user_interface.gui import progress_window


class _FakeVar:
    def __init__(self, value=0.0):
        self.value = value

    def set(self, value):
        self.value = value

    def get(self):
        return self.value


class _FakeWidget:
    def __init__(self, *args, **kwargs):
        self.text = kwargs.get("text", "")
        self.state = kwargs.get("state", "normal")
        self.command = kwargs.get("command")

    def pack(self, *args, **kwargs):
        pass

    def pack_forget(self):
        pass

    def focus_set(self):
        pass

    def configure(self, **kwargs):
        if "text" in kwargs:
            self.text = kwargs["text"]
        if "state" in kwargs:
            self.state = kwargs["state"]

    def yview(self, *args):
        pass

    def insert(self, *args):
        pass

    def see(self, *args):
        pass

    def set(self, *args):
        pass


class _FakeRoot:
    def __init__(self):
        self.after_callbacks = []
        self.destroyed = False

    def title(self, *args):
        pass

    def geometry(self, *args):
        pass

    def minsize(self, *args):
        pass

    def protocol(self, *args):
        pass

    def update_idletasks(self):
        pass

    def after(self, _delay, callback):
        self.after_callbacks.append(callback)

    def destroy(self):
        self.destroyed = True

    def mainloop(self):
        pass


def _patch_tk(monkeypatch):
    class _FakeStyle:
        def __init__(self, *args):
            pass

        def configure(self, *args, **kwargs):
            pass

    monkeypatch.setattr(progress_window.tk, "Tk", _FakeRoot)
    monkeypatch.setattr(progress_window.tk, "DoubleVar", _FakeVar)
    monkeypatch.setattr(progress_window.tk, "Text", _FakeWidget)
    monkeypatch.setattr(progress_window.ttk, "Style", _FakeStyle)
    for widget in ("Frame", "Label", "Separator", "Progressbar", "LabelFrame", "Scrollbar", "Button"):
        monkeypatch.setattr(progress_window.ttk, widget, _FakeWidget)


def test_progress_window_steps_through_all_four_stages(tmp_path, monkeypatch):
    """Verify Setup -> Next -> OCR -> Next -> Review -> Next -> Export -> Finish."""
    _patch_tk(monkeypatch)
    selected_folder = tmp_path / "SONYC1"
    selected_folder.mkdir()
    pdf_path = selected_folder / "sheet.pdf"
    pdf_path.touch()

    record = AttendanceRecord(
        page_index=0,
        record_index=1,
        ocr_name="Student",
        cleaned_name="Student",
        matched_name=None,
        match_score=0.0,
        match_flag="NoMatchFoundError",
        attendance_status="Present",
    )
    batch = AttendanceBatch(
        source_folder=selected_folder,
        attendance_group=None,
        attendance_sheets=[
            DailyAttendance(
                source_pdf=pdf_path,
                sheet_date=datetime(2026, 10, 21),
                records=[record],
            )
        ],
    )

    reviewed = []
    exported = []

    def fake_review(sheet, roster, *, parent=None):
        reviewed.append((sheet.source_pdf.name, list(roster), parent))
        record.matched_name = "Student"
        record.reviewed = True

    wizard = progress_window.ProgressWindow(
        no_export=False,
        folder_selector=lambda **_kwargs: selected_folder,
        pdf_finder=lambda _folder: [pdf_path],
        roster_loader=lambda **_kwargs: ["Student"],
        pipeline_factory=lambda _roster: object(),
        folder_processor=lambda _folder, _pipe, review_callback=None, progress_callback=None: (
            progress_callback(1, 1, "sheet.pdf") if progress_callback else None,
            batch,
        )[1],
        review_runner=fake_review,
        output_path_builder=lambda _folder: tmp_path / "out.xlsx",
        audit_path_builder=lambda p: tmp_path / f"{p.stem}_audit.xlsx",
        exporter=lambda _b, path: exported.append(("data", path)),
        audit_exporter=lambda _b, path: exported.append(("audit", path)),
        error_formatter=lambda _errs: "",
        history_writer=lambda _rep: tmp_path / "history.jsonl",
    )

    # Stage 1: Welcome & Setup -> Select Folder
    wizard._run_stage_1_setup()
    assert wizard.current_stage == 0
    assert wizard._next_button.state == "disabled"
    wizard._select_folder()
    assert wizard._next_button.state == "normal"

    # Click Next -> Stage 2: OCR (runs on worker thread)
    wizard._on_next()
    assert wizard.current_stage == 1
    deadline = time.monotonic() + 2.0
    while wizard._next_button.state != "normal" and time.monotonic() < deadline:
        wizard._poll_queue()
        time.sleep(0.01)
    assert wizard._next_button.state == "normal"

    # Click Next -> Stage 3: Manual Review
    wizard._on_next()
    assert wizard.current_stage == 2
    assert reviewed == [("sheet.pdf", ["Student"], wizard.root)]
    assert wizard._next_button.state == "normal"

    # Click Next -> Stage 4: Export & Summary
    wizard._on_next()
    assert wizard.current_stage == 3
    assert exported == [
        ("data", tmp_path / "out.xlsx"),
        ("audit", tmp_path / "out_audit.xlsx"),
    ]
    assert wizard._next_button.text == "Finish  ✓"
    assert wizard._finished is True

    # Click Finish -> closes window
    wizard._on_next()
    assert wizard.root.destroyed is True


def test_progress_window_no_export_skips_excel_writers(tmp_path, monkeypatch):
    """Verify no_export=True skips exporter and audit_exporter in Stage 4."""
    _patch_tk(monkeypatch)
    selected_folder = tmp_path / "SONYC1"
    selected_folder.mkdir()
    pdf_path = selected_folder / "sheet.pdf"
    pdf_path.touch()

    batch = AttendanceBatch(
        source_folder=selected_folder,
        attendance_group=None,
        attendance_sheets=[
            DailyAttendance(
                source_pdf=pdf_path,
                sheet_date=datetime(2026, 10, 21),
                records=[
                    AttendanceRecord(
                        page_index=0,
                        record_index=1,
                        ocr_name="Student",
                        cleaned_name="Student",
                        matched_name="Student",
                        match_score=100.0,
                        match_flag="Strong Match",
                        attendance_status="Present",
                    )
                ],
            )
        ],
    )

    wizard = progress_window.ProgressWindow(
        no_export=True,
        folder_selector=lambda **_kwargs: selected_folder,
        pdf_finder=lambda _folder: [pdf_path],
        roster_loader=lambda **_kwargs: ["Student"],
        pipeline_factory=lambda _roster: object(),
        folder_processor=lambda *_args, **_kwargs: batch,
        review_runner=lambda *_args, **_kwargs: None,
        output_path_builder=lambda _folder: tmp_path / "out.xlsx",
        audit_path_builder=lambda p: tmp_path / f"{p.stem}_audit.xlsx",
        exporter=lambda *_args: (_ for _ in ()).throw(AssertionError("exporter should not be called")),
        audit_exporter=lambda *_args: (_ for _ in ()).throw(AssertionError("audit_exporter should not be called")),
        error_formatter=lambda _errs: "",
        history_writer=lambda _rep: tmp_path / "history.jsonl",
    )

    wizard._run_stage_1_setup()
    wizard._select_folder()
    wizard._on_next()
    deadline = time.monotonic() + 2.0
    while wizard._next_button.state != "normal" and time.monotonic() < deadline:
        wizard._poll_queue()
        time.sleep(0.01)
    wizard._on_next()
    wizard._on_next()

    assert wizard._finished is True
    assert "Dry run (--no-export)" in wizard._status_label.text


def test_progress_window_cancel_records_cancelled_run_history(tmp_path, monkeypatch):
    """Verify cancelling before completion writes a cancelled RunReport to history."""
    _patch_tk(monkeypatch)
    recorded = []

    wizard = progress_window.ProgressWindow(
        no_export=True,
        folder_selector=lambda **_kwargs: None,
        pdf_finder=lambda _folder: [],
        roster_loader=lambda **_kwargs: [],
        pipeline_factory=lambda _roster: object(),
        folder_processor=lambda *_args, **_kwargs: None,
        review_runner=lambda *_args, **_kwargs: None,
        output_path_builder=lambda folder: folder / "out.xlsx",
        audit_path_builder=lambda p: p,
        exporter=lambda *_args: None,
        audit_exporter=lambda *_args: None,
        error_formatter=lambda _errs: "",
        history_writer=lambda rep: recorded.append(rep) or (tmp_path / "history.jsonl"),
    )

    wizard._run_stage_1_setup()
    wizard._on_cancel()

    assert wizard.root.destroyed is True
    assert len(recorded) == 1
    assert recorded[0].status == "cancelled"
