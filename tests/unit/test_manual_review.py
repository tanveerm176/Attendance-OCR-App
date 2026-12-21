import base64
from pathlib import Path

import cv2
import numpy as np
import pytest

from attendance_ocr_app.user_interface.gui import manual_review
from attendance_ocr_app.ocr_core.constants import RESOLVED_MANUALLY_FLAG, REVIEW_FLAGS
from attendance_ocr_app.user_interface.gui.manual_review import (
    _apply_handwritten_names,
    _encode_preview,
    review_flagged_records,
)
from attendance_ocr_app.data_models.attendance_schema import AttendanceRecord, DailyAttendance


def _review_attendance() -> DailyAttendance:
    names = ["", "Tyler Ciutron", "Unknown", "WRITTEN NAME DETECTED", "Student Four"]
    matches = [None, "Tyler Cituon", None, None, "Student Four"]
    scores = [0.0, 72.0, 12.0, 0.0, 100.0]
    flags = [
        "OCRExtractionError",
        "Low Match - Needs Review",
        "NoMatchFoundError",
        "NEED-MANUAL-ENTRY",
        "Strong Match",
    ]
    records = [
        AttendanceRecord(
            page_index=0,
            record_index=index + 1,
            ocr_name=name,
            cleaned_name=name,
            matched_name=match,
            match_score=score,
            match_flag=flag,
            attendance_status="Present",
            is_handwritten=flag == "NEED-MANUAL-ENTRY",
            review_crop=(
                np.full((12, 20, 3), 255, dtype=np.uint8)
                if flag in REVIEW_FLAGS else None
            ),
        )
        for index, (name, match, score, flag) in enumerate(
            zip(names, matches, scores, flags)
        )
    ]
    return DailyAttendance(source_pdf=Path("sheet.pdf"), records=records)


def test_review_flagged_records_updates_in_place_and_preserves_skips():
    attendance = _review_attendance()
    original_records = list(attendance.records)
    skipped_crop = attendance.records[1].review_crop
    selections = iter(["Tyler Ciutron", None, "Student Two", "Student Three"])
    seen = []

    def choose_name(image, flag, text, score, roster, suggestion):
        assert isinstance(image, np.ndarray)
        seen.append((flag, text, score, suggestion))
        assert roster == ["Tyler Ciutron", "Student Two", "Student Three"]
        return next(selections)

    result = review_flagged_records(
        attendance,
        ["Tyler Ciutron", "Student Two", "Student Three"],
        dialog=choose_name,
    )

    assert result is None
    assert all(a is b for a, b in zip(attendance.records, original_records))
    assert seen == [
        ("OCRExtractionError", "", 0.0, None),
        ("Low Match - Needs Review", "Tyler Ciutron", 72.0, "Tyler Cituon"),
        ("NoMatchFoundError", "Unknown", 12.0, None),
        ("NEED-MANUAL-ENTRY", "WRITTEN NAME DETECTED", 0.0, None),
    ]
    assert [r.matched_name for r in attendance.records] == [
        "Tyler Ciutron", "Tyler Cituon", "Student Two", "Student Three", "Student Four"
    ]
    assert [r.match_flag for r in attendance.records] == [
        RESOLVED_MANUALLY_FLAG, "Low Match - Needs Review",
        RESOLVED_MANUALLY_FLAG, RESOLVED_MANUALLY_FLAG, "Strong Match",
    ]
    assert [r.reviewed for r in attendance.records] == [True, False, True, True, False]
    assert [r.needs_review for r in attendance.records] == [False, True, False, False, False]
    assert all(attendance.records[i].review_crop is None for i in (0, 2, 3, 4))
    assert attendance.records[1].review_crop is skipped_crop
    assert attendance.records[3].is_handwritten is True


def test_review_flagged_records_skips_gui_when_no_rows_need_review(monkeypatch):
    monkeypatch.setattr(
        manual_review.tk, "Tk",
        lambda: pytest.fail("Tk should not be created when there are no reviews"),
    )
    attendance = _review_attendance()
    already_reviewed = attendance.records[0]
    already_reviewed.reviewed = True
    attendance.records = [already_reviewed, attendance.records[4]]

    assert review_flagged_records(attendance, []) is None
    assert [record.match_flag for record in attendance.records] == [
        "OCRExtractionError", "Strong Match"
    ]


def test_review_flagged_records_uses_visible_root_and_original_records(monkeypatch):
    class FakeRoot:
        destroyed = False

        def withdraw(self):
            pytest.fail("The review root must not be withdrawn")

        def destroy(self):
            self.destroyed = True

    root = FakeRoot()
    shown = []
    attendance = _review_attendance()
    monkeypatch.setattr(manual_review.tk, "Tk", lambda: root)
    monkeypatch.setattr(
        manual_review, "_show_review_queue",
        lambda sheet, records, roster, *, parent: shown.append((sheet, records, roster, parent)),
    )

    assert review_flagged_records(attendance, ["Student A"]) is None
    sheet, records, roster, parent = shown[0]
    assert sheet is attendance
    assert len(records) == 4
    assert all(record is attendance.records[i] for i, record in enumerate(records))
    assert roster == ["Student A"]
    assert parent is root
    assert root.destroyed


def test_review_window_is_destroyed_when_queue_raises(monkeypatch):
    class FakeRoot:
        destroyed = False

        def destroy(self):
            self.destroyed = True

    root = FakeRoot()
    monkeypatch.setattr(manual_review.tk, "Tk", lambda: root)

    def fail(*args, **kwargs):
        raise RuntimeError("queue failed")

    monkeypatch.setattr(manual_review, "_show_review_queue", fail)
    with pytest.raises(RuntimeError, match="queue failed"):
        review_flagged_records(_review_attendance(), ["Student A"])
    assert root.destroyed


def test_review_queue_confirms_skips_and_preserves_unvisited_records(monkeypatch):
    attendance = _review_attendance()
    skipped_crop = attendance.records[1].review_crop
    buttons = {}

    class FakeVariable:
        def __init__(self, value=""):
            self.value = value
            self._traces = []

        def set(self, value):
            self.value = value
            for callback in self._traces:
                callback()

        def get(self):
            return self.value

        def trace_add(self, _mode, callback):
            self._traces.append(callback)

    selected = FakeVariable()
    string_vars = [
        selected,
        FakeVariable("1"),
        FakeVariable(""),
    ]
    # Note: _show_review_queue creates handwritten_count_var, selected_name, manual_name_var.
    # Map them by order: handwritten_count_var ("1"), selected_name (""), manual_name_var ("").
    created_vars = []

    def make_string_var(value=""):
        var = FakeVariable(value)
        created_vars.append(var)
        return var

    class FakeWidget:
        def __init__(self, parent, **kwargs):
            if "command" in kwargs and "text" in kwargs:
                buttons[kwargs["text"]] = kwargs["command"]

        def pack(self, **kwargs):
            pass

        def pack_forget(self):
            pass

        def configure(self, **kwargs):
            pass

        def bind(self, *args):
            pass

        def focus_set(self):
            pass

    class FakeRoot:
        quit_called = False
        destroyed = False

        def title(self, *args):
            pass

        def resizable(self, *args):
            pass

        def protocol(self, name, callback):
            self.close = callback

        def update_idletasks(self):
            pass

        def deiconify(self):
            pass

        def lift(self):
            pass

        def focus_force(self):
            pass

        def mainloop(self):
            # created_vars[1] is selected_name (index 0 is handwritten_count_var)
            created_vars[1].set("Student A")
            buttons["Use selected name"]()
            buttons["Skip"]()
            self.close()

        def quit(self):
            self.quit_called = True

        def destroy(self):
            self.destroyed = True

    root = FakeRoot()
    monkeypatch.setattr(manual_review.tk, "Tk", lambda: root)
    monkeypatch.setattr(manual_review.tk, "StringVar", make_string_var)
    monkeypatch.setattr(manual_review.tk, "BooleanVar", lambda value=False: FakeVariable(value))
    monkeypatch.setattr(manual_review.tk, "PhotoImage", lambda **kwargs: object())
    for widget in ("Label", "Combobox", "Frame", "Button", "Spinbox", "Checkbutton", "Entry", "Radiobutton"):
        monkeypatch.setattr(manual_review.ttk, widget, FakeWidget)

    assert review_flagged_records(attendance, ["Student A"]) is None
    confirmed, skipped, unvisited = attendance.records[:3]
    assert confirmed.matched_name == "Student A"
    assert confirmed.match_flag == RESOLVED_MANUALLY_FLAG
    assert confirmed.reviewed is True
    assert confirmed.review_crop is None
    assert skipped.match_flag == "Low Match - Needs Review"
    assert skipped.reviewed is False
    assert skipped.review_crop is skipped_crop
    assert unvisited.needs_review is True
    assert root.quit_called and root.destroyed


def test_empty_attendance_rows_are_not_queued_for_review():
    attendance = _review_attendance()
    record = attendance.records[0]
    record.attendance_status = "EMPTY CELL"
    record.match_flag = "EMPTY CELL"
    record.review_crop = None
    attendance.records = [record]

    assert review_flagged_records(
        attendance, [],
        dialog=lambda *_args: pytest.fail("Empty table row should not be reviewed"),
    ) is None
    assert record.match_flag == "EMPTY CELL"


def test_review_flagged_records_accepts_manual_off_roster_selection():
    """Verify off-roster manual names are stripped and saved cleanly."""
    attendance = _review_attendance()
    record = attendance.records[0]
    attendance.records = [record]

    review_flagged_records(
        attendance,
        ["Student A"],
        dialog=lambda *_args: "  Off Roster Student  ",
    )

    assert record.matched_name == "Off Roster Student"
    assert record.match_flag == RESOLVED_MANUALLY_FLAG
    assert record.reviewed is True
    assert record.review_crop is None


@pytest.mark.parametrize(
    "invalid_selection",
    ["", "   ", manual_review.MANUAL_ENTRY_PLACEHOLDER],
)
def test_review_flagged_records_rejects_blank_or_placeholder_selection(invalid_selection):
    """Verify blank strings and the placeholder prompt are rejected."""
    attendance = _review_attendance()
    record = attendance.records[0]
    original_crop = record.review_crop

    with pytest.raises(ValueError, match="blank or placeholder"):
        review_flagged_records(
            attendance,
            ["Student A"],
            dialog=lambda *_args: invalid_selection,
        )

    assert record.match_flag == "OCRExtractionError"
    assert record.matched_name is None
    assert record.reviewed is False
    assert record.review_crop is original_crop


@pytest.mark.parametrize("use_dialog", [False, True])
def test_review_flagged_records_rejects_missing_crop(use_dialog):
    attendance = _review_attendance()
    attendance.records[0].review_crop = None
    dialog = (lambda *_args: None) if use_dialog else None
    with pytest.raises(ValueError, match="Missing image crop for OCR review row 1"):
        review_flagged_records(attendance, ["Student A"], dialog=dialog)


def test_review_flagged_records_rejects_empty_roster_for_gui():
    with pytest.raises(ValueError, match="empty roster"):
        review_flagged_records(_review_attendance(), [])


def test_all_manual_review_triggers_are_supported():
    assert REVIEW_FLAGS == {
        "OCRExtractionError", "NoMatchFoundError",
        "Low Match - Needs Review", "NEED-MANUAL-ENTRY",
    }


@pytest.mark.parametrize("shape", [(20, 40), (20, 40, 3)])
def test_encode_preview_returns_decodable_png(shape):
    image = np.full(shape, 255, dtype=np.uint8)
    encoded = _encode_preview(image)
    png = np.frombuffer(base64.b64decode(encoded), dtype=np.uint8)
    decoded = cv2.imdecode(png, cv2.IMREAD_COLOR)
    assert decoded.shape == (20, 40, 3)


def test_apply_handwritten_names_inserts_multiple_records_in_order():
    """Verify multi-name handwritten entry updates the first record and inserts extras."""
    attendance = _review_attendance()
    handwritten = attendance.records[3]
    assert handwritten.is_handwritten is True

    _apply_handwritten_names(attendance, handwritten, ["Student A", "Walk In Student"])

    assert [r.matched_name for r in attendance.records] == [
        None,
        "Tyler Cituon",
        None,
        "Student A",
        "Walk In Student",
        "Student Four",
    ]
    assert [r.record_index for r in attendance.records] == [1, 2, 3, 4, 5, 6]
    first, second = attendance.records[3], attendance.records[4]
    assert first.is_handwritten is True and second.is_handwritten is True
    assert first.attendance_status == "Present" and second.attendance_status == "Present"
    assert first.match_flag == RESOLVED_MANUALLY_FLAG
    assert second.match_flag == RESOLVED_MANUALLY_FLAG
    assert first.reviewed is True and second.reviewed is True
    assert first.review_crop is None and second.review_crop is None


def test_apply_handwritten_names_dismisses_false_positive_when_zero():
    """Verify 0 handwritten names removes the stray-mark record and renumbers."""
    attendance = _review_attendance()
    handwritten = attendance.records[3]

    _apply_handwritten_names(attendance, handwritten, [])

    assert handwritten not in attendance.records
    assert [r.record_index for r in attendance.records] == [1, 2, 3, 4]
    assert [r.matched_name for r in attendance.records] == [
        None,
        "Tyler Cituon",
        None,
        "Student Four",
    ]


def test_review_queue_handles_multi_name_handwritten_with_manual_entry(monkeypatch):
    """Verify _show_review_queue steps through multiple handwritten names (roster + manual)."""
    attendance = _review_attendance()
    # Keep only the handwritten record so the queue finishes after it.
    attendance.records = [attendance.records[3]]
    buttons = {}
    created_string_vars = []
    created_bool_vars = []

    class FakeVariable:
        def __init__(self, value=""):
            self.value = value
            self._traces = []

        def set(self, value):
            self.value = value
            for callback in self._traces:
                callback()

        def get(self):
            return self.value

        def trace_add(self, _mode, callback):
            self._traces.append(callback)

    def make_string_var(value=""):
        var = FakeVariable(value)
        created_string_vars.append(var)
        return var

    def make_bool_var(value=False):
        var = FakeVariable(value)
        created_bool_vars.append(var)
        return var

    class FakeWidget:
        def __init__(self, parent, **kwargs):
            if "command" in kwargs and "text" in kwargs:
                buttons[kwargs["text"]] = kwargs["command"]

        def pack(self, **kwargs):
            pass

        def pack_forget(self):
            pass

        def configure(self, **kwargs):
            pass

        def bind(self, *args):
            pass

        def focus_set(self):
            pass

    class FakeRoot:
        quit_called = False
        destroyed = False

        def title(self, *args):
            pass

        def resizable(self, *args):
            pass

        def protocol(self, name, callback):
            self.close = callback

        def update_idletasks(self):
            pass

        def deiconify(self):
            pass

        def lift(self):
            pass

        def focus_force(self):
            pass

        def mainloop(self):
            # created_string_vars: [handwritten_count_var, selected_name, manual_name_var, attendance_choice_var]
            count_var, selected_var, manual_var, _att_var = created_string_vars
            manual_toggle_var = created_bool_vars[0]

            # Phase 1: Choose 2 handwritten names and click Next to confirm the count.
            count_var.set("2")
            buttons["Use selected name"]()

            # Phase 2: Enter first name from roster, second via manual entry.
            selected_var.set("Student A")
            buttons["Use selected name"]()

            manual_toggle_var.set(True)
            manual_var.set("  New Enrollee  ")
            buttons["Use selected name"]()

        def quit(self):
            self.quit_called = True

        def destroy(self):
            self.destroyed = True

    root = FakeRoot()
    monkeypatch.setattr(manual_review.tk, "Tk", lambda: root)
    monkeypatch.setattr(manual_review.tk, "StringVar", make_string_var)
    monkeypatch.setattr(manual_review.tk, "BooleanVar", make_bool_var)
    monkeypatch.setattr(manual_review.tk, "PhotoImage", lambda **kwargs: object())
    for widget in ("Label", "Combobox", "Frame", "Button", "Spinbox", "Checkbutton", "Entry", "Radiobutton"):
        monkeypatch.setattr(manual_review.ttk, widget, FakeWidget)

    review_flagged_records(attendance, ["Student A"])

    assert [r.matched_name for r in attendance.records] == ["Student A", "New Enrollee"]
    assert all(r.is_handwritten and r.reviewed for r in attendance.records)
    assert root.quit_called and root.destroyed


def test_review_queue_manual_entry_rejects_placeholder_and_accepts_typed_name(monkeypatch):
    """Verify GUI manual entry ignores the placeholder prompt and accepts off-roster text."""
    attendance = _review_attendance()
    attendance.records = [attendance.records[0]]  # non-handwritten flagged row
    buttons = {}
    created_string_vars = []
    created_bool_vars = []

    class FakeVariable:
        def __init__(self, value=""):
            self.value = value
            self._traces = []

        def set(self, value):
            self.value = value
            for callback in self._traces:
                callback()

        def get(self):
            return self.value

        def trace_add(self, _mode, callback):
            self._traces.append(callback)

    def make_string_var(value=""):
        var = FakeVariable(value)
        created_string_vars.append(var)
        return var

    def make_bool_var(value=False):
        var = FakeVariable(value)
        created_bool_vars.append(var)
        return var

    class FakeWidget:
        def __init__(self, parent, **kwargs):
            if "command" in kwargs and "text" in kwargs:
                buttons[kwargs["text"]] = kwargs["command"]

        def pack(self, **kwargs):
            pass

        def pack_forget(self):
            pass

        def configure(self, **kwargs):
            pass

        def bind(self, *args):
            pass

        def focus_set(self):
            pass

    class FakeRoot:
        quit_called = False
        destroyed = False

        def title(self, *args):
            pass

        def resizable(self, *args):
            pass

        def protocol(self, name, callback):
            self.close = callback

        def update_idletasks(self):
            pass

        def deiconify(self):
            pass

        def lift(self):
            pass

        def focus_force(self):
            pass

        def mainloop(self):
            # created_string_vars: [handwritten_count_var, selected_name, manual_name_var, attendance_choice_var]
            _count_var, _selected_var, manual_var, _att_var = created_string_vars
            manual_toggle_var = created_bool_vars[0]

            manual_toggle_var.set(True)
            # Attempting to submit while placeholder is still present must do nothing.
            assert manual_var.get() == manual_review.MANUAL_ENTRY_PLACEHOLDER
            buttons["Use selected name"]()
            assert attendance.records[0].reviewed is False

            # Entering a real off-roster name succeeds and strips whitespace.
            manual_var.set("  Doe Jane  ")
            buttons["Use selected name"]()

        def quit(self):
            self.quit_called = True

        def destroy(self):
            self.destroyed = True

    root = FakeRoot()
    monkeypatch.setattr(manual_review.tk, "Tk", lambda: root)
    monkeypatch.setattr(manual_review.tk, "StringVar", make_string_var)
    monkeypatch.setattr(manual_review.tk, "BooleanVar", make_bool_var)
    monkeypatch.setattr(manual_review.tk, "PhotoImage", lambda **kwargs: object())
    for widget in ("Label", "Combobox", "Frame", "Button", "Spinbox", "Checkbutton", "Entry", "Radiobutton"):
        monkeypatch.setattr(manual_review.ttk, widget, FakeWidget)

    review_flagged_records(attendance, ["Student A"])

    assert attendance.records[0].matched_name == "Doe Jane"
    assert attendance.records[0].match_flag == RESOLVED_MANUALLY_FLAG
    assert attendance.records[0].reviewed is True
    assert root.quit_called and root.destroyed


def test_review_queue_resolves_attendance_only_review(monkeypatch):
    """Verify records with Strong Match name but unclear attendance are reviewed."""
    record = AttendanceRecord(
        page_index=0,
        record_index=1,
        ocr_name="Student A",
        cleaned_name="Student A",
        matched_name="Student A",
        match_score=100.0,
        match_flag="Strong Match",
        attendance_status="EMPTY CELL",
        attendance_needs_review=True,
        attendance_review_crop=np.full((12, 20, 3), 255, dtype=np.uint8),
    )
    attendance = DailyAttendance(source_pdf=Path("sheet.pdf"), records=[record])
    buttons = {}
    created_string_vars = []

    class FakeVariable:
        def __init__(self, value=""):
            self.value = value
            self._traces = []

        def set(self, value):
            self.value = value
            for callback in self._traces:
                callback()

        def get(self):
            return self.value

        def trace_add(self, _mode, callback):
            self._traces.append(callback)

    def make_string_var(value=""):
        var = FakeVariable(value)
        created_string_vars.append(var)
        return var

    class FakeWidget:
        def __init__(self, parent, **kwargs):
            if "command" in kwargs and "text" in kwargs:
                buttons[kwargs["text"]] = kwargs["command"]

        def pack(self, **kwargs):
            pass

        def pack_forget(self):
            pass

        def configure(self, **kwargs):
            pass

        def bind(self, *args):
            pass

        def focus_set(self):
            pass

    class FakeRoot:
        quit_called = False
        destroyed = False

        def title(self, *args):
            pass

        def resizable(self, *args):
            pass

        def protocol(self, name, callback):
            self.close = callback

        def update_idletasks(self):
            pass

        def deiconify(self):
            pass

        def lift(self):
            pass

        def focus_force(self):
            pass

        def mainloop(self):
            # created_string_vars[3] is attendance_choice_var
            attendance_var = created_string_vars[3]
            attendance_var.set("Present")
            buttons["Use selected name"]()

        def quit(self):
            self.quit_called = True

        def destroy(self):
            self.destroyed = True

    root = FakeRoot()
    monkeypatch.setattr(manual_review.tk, "Tk", lambda: root)
    monkeypatch.setattr(manual_review.tk, "StringVar", make_string_var)
    monkeypatch.setattr(manual_review.tk, "BooleanVar", lambda value=False: FakeVariable(value))
    monkeypatch.setattr(manual_review.tk, "PhotoImage", lambda **kwargs: object())
    for widget in ("Label", "Combobox", "Frame", "Button", "Spinbox", "Checkbutton", "Entry", "Radiobutton"):
        monkeypatch.setattr(manual_review.ttk, widget, FakeWidget)

    review_flagged_records(attendance, ["Student A"])

    assert record.attendance_status == "Present"
    assert record.attendance_needs_review is False
    assert record.attendance_review_crop is None
    assert record.needs_review is False
    assert record.match_flag == "Strong Match"
    assert root.quit_called and root.destroyed
