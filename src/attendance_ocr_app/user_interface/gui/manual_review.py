"""Visual review of OCR records that need an operator's name selection."""

from __future__ import annotations

import base64
from collections.abc import Callable, Sequence
import logging

import cv2
import numpy as np
import pandas as pd
import tkinter as tk
from tkinter import ttk
from attendance_ocr_app.data_models.attendance_schema import DailyAttendance, AttendanceRecord

from attendance_ocr_app.ocr_core.constants import (
    RESOLVED_MANUALLY_FLAG,
    REVIEW_FLAGS,
)

logger = logging.getLogger(__name__)

# Placeholder text shown in the free-text manual entry box until the operator
# focuses it and types a real student name.
MANUAL_ENTRY_PLACEHOLDER = "ENTER THE NAME EXACTLY AS SEEN"

# Signature of a pluggable review UI, used instead of the Tk window (e.g. in tests).
# Arguments: name crop, flag, OCR text, match score, roster, suggested name.
# Returns the chosen roster name, or None to skip the record.
NameSelectionDialog = Callable[
    [np.ndarray, str, str, float, Sequence[str], str | None],
    str | None,
]


def _encode_preview(image_rgb: np.ndarray, max_width: int = 800, max_height: int = 300) -> str:
    """Convert an RGB image into a base64 PNG string that Tk can display.

    The image is shrunk, keeping its aspect ratio, to fit within max_width and
    max_height. Smaller images are never enlarged.

    Raises:
        ValueError: If the image cannot be encoded as a PNG.
    """
    # if image_rgb.ndim != 3 or image_rgb.shape[2] != 3 or image_rgb.size == 0:
    #     raise ValueError("Review crop must be a non-empty RGB image")

    height, width = image_rgb.shape[:2]
    # A scale of 1.0 is the cap so small crops are not upscaled.
    scale = min(1.0, max_width / width, max_height / height)
    if scale < 1.0:
        image_rgb = cv2.resize(
            image_rgb,
            (max(1, round(width * scale)), max(1, round(height * scale))),
            interpolation=cv2.INTER_AREA,
        )

    # OpenCV's encoder expects BGR channel order, so convert before encoding.
    image_bgr = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)
    encoded, buffer = cv2.imencode(".png", image_bgr)
    if not encoded:
        raise ValueError("Could not encode the OCR review crop as a PNG")

    return base64.b64encode(buffer).decode("ascii")


def _renumber_page_records(daily_attendance: DailyAttendance, page_index: int) -> None:
    """Reassign sequential 1-based ``record_index`` values for one PDF page.

    Called after inserting extra handwritten records or removing a false-positive
    handwritten record so ``record_index`` stays ordered and gap-free.
    """
    next_index = 1
    for rec in daily_attendance.records:
        if rec.page_index == page_index:
            rec.record_index = next_index
            next_index += 1


def _apply_handwritten_names(
    daily_attendance: DailyAttendance,
    record: AttendanceRecord,
    names: Sequence[str],
) -> None:
    """Apply zero, one, or multiple resolved names to a handwritten record.

    Args:
        daily_attendance: The sheet whose ``records`` list will be updated.
        record: The original ``is_handwritten=True`` record produced by the pipeline.
        names: Resolved student names entered by the operator. An empty sequence
            means the handwritten section was a false positive (0 valid names)
            and should be removed from ``daily_attendance.records``.
    """
    if not names:
        # Remove the stray-mark false positive so it is not exported to Excel.
        if record in daily_attendance.records:
            daily_attendance.records.remove(record)
        record.reviewed = True
        record.review_crop = None
        _renumber_page_records(daily_attendance, record.page_index)
        return

    # First name updates the original pipeline record in place.
    record.matched_name = names[0]
    record.match_flag = RESOLVED_MANUALLY_FLAG
    record.reviewed = True
    record.review_crop = None

    if len(names) > 1:
        insert_pos = daily_attendance.records.index(record) + 1
        for offset, extra_name in enumerate(names[1:]):
            # Create a separate AttendanceRecord for each additional handwritten
            # student, inheriting the page index and "Present" status.
            extra_record = AttendanceRecord(
                page_index=record.page_index,
                record_index=record.record_index + offset + 1,
                ocr_name=record.ocr_name,
                cleaned_name=record.cleaned_name,
                matched_name=extra_name,
                match_score=0.0,
                match_flag=RESOLVED_MANUALLY_FLAG,
                attendance_status="Present",
                is_handwritten=True,
                reviewed=True,
                review_crop=None,
            )
            daily_attendance.records.insert(insert_pos + offset, extra_record)

    _renumber_page_records(daily_attendance, record.page_index)


def _show_review_queue(daily_attendance: DailyAttendance, 
                       review_records: list[AttendanceRecord], 
                       roster: Sequence[str], 
                       *, 
                       parent: tk.Tk) -> None:
    
    """Show a single window that steps through each record needing review.

    For every record the operator sees the name crop, the OCR text, the flag and
    the match score, and either picks a roster name (or enters one manually) or
    skips the record. Handwritten-name sections (``record.is_handwritten``) also
    let the operator specify how many names appear in the crop (including ``0``
    to dismiss a false positive) and step through each name while keeping the
    crop visible.

    Args:
        daily_attendance: The sheet the records belong to.
        review_records: The records to show, in order. Each needs a review crop.
        roster: Valid student names offered in the dropdown.
        parent: The Tk root window to build the UI in.
    """
    parent.title("Review OCR names")
    parent.resizable(True, True)
    is_toplevel = isinstance(parent, tk.Toplevel)

    progress_label = ttk.Label(parent)
    progress_label.pack(padx=12, pady=(12, 4))
    flag_label = ttk.Label(parent)
    flag_label.pack(padx=12, pady=4)
    ocr_label = ttk.Label(parent)
    ocr_label.pack(padx=12, pady=4)
    score_label = ttk.Label(parent)
    score_label.pack(padx=12, pady=4)

    image_label = ttk.Label(parent)
    image_label.pack(padx=12, pady=8)

    # Controls shown only when reviewing a handwritten-name section.
    handwritten_frame = ttk.Frame(parent)
    handwritten_count_var = tk.StringVar(value="1")
    handwritten_step_label = ttk.Label(handwritten_frame)
    ttk.Label(
        handwritten_frame,
        text="Number of names in handwritten section (0 = none):",
    ).pack(side="left", padx=(0, 6))
    handwritten_spinbox = ttk.Spinbox(
        handwritten_frame,
        from_=0,
        to=20,
        width=5,
        textvariable=handwritten_count_var,
    )
    handwritten_spinbox.pack(side="left", padx=(0, 10))
    handwritten_step_label.pack(side="left")

    select_name_label = ttk.Label(parent, text="Select the student's name:")
    select_name_label.pack(padx=12, pady=(4, 2))
    selected_name = tk.StringVar()
    name_picker = ttk.Combobox(
        parent,
        textvariable=selected_name,
        values=list(roster),
        state="readonly",
        width=45,
    )
    name_picker.pack(padx=12, pady=(0, 8))

    # Optional manual text entry toggle so off-roster names can be typed.
    # Include the expected "LastName FirstName" format in both the toggle label
    # and the hint label above the entry box so operators enter consistent names.
    manual_mode_var = tk.BooleanVar(value=False)
    manual_name_var = tk.StringVar(value=MANUAL_ENTRY_PLACEHOLDER)
    manual_toggle = ttk.Checkbutton(
        parent,
        text="Name not in list — enter manually (LastName FirstName)",
        variable=manual_mode_var,
    )
    manual_toggle.pack(padx=12, pady=(0, 4))
    manual_frame = ttk.Frame(parent)
    ttk.Label(
        manual_frame,
        text="Enter name as: LastName FirstName",
    ).pack(anchor="w")
    manual_entry = ttk.Entry(manual_frame, textvariable=manual_name_var, width=48)
    manual_entry.pack(pady=(2, 0))

    def _clear_placeholder(_event: object = None) -> None:
        """Clear the placeholder prompt when the operator clicks into the entry."""
        if manual_name_var.get() == MANUAL_ENTRY_PLACEHOLDER:
            manual_name_var.set("")

    def _restore_placeholder(_event: object = None) -> None:
        """Restore the placeholder prompt if the operator leaves the entry blank."""
        if not manual_name_var.get().strip():
            manual_name_var.set(MANUAL_ENTRY_PLACEHOLDER)

    manual_entry.bind("<FocusIn>", _clear_placeholder)
    manual_entry.bind("<FocusOut>", _restore_placeholder)

    # Attendance-status review controls (shown only when attendance_needs_review is True).
    attendance_frame = ttk.Frame(parent)
    attendance_choice_var = tk.StringVar()
    ttk.Label(
        attendance_frame,
        text="Attendance status unclear (empty or non-red/blue ink) — select Present or Absent:",
    ).pack(pady=(0, 4))
    attendance_image_label = ttk.Label(attendance_frame)
    attendance_image_label.pack(pady=(0, 6))
    attendance_radio_frame = ttk.Frame(attendance_frame)
    attendance_radio_frame.pack()
    ttk.Radiobutton(
        attendance_radio_frame,
        text="Present",
        value="Present",
        variable=attendance_choice_var,
    ).pack(side="left", padx=(0, 12))
    ttk.Radiobutton(
        attendance_radio_frame,
        text="Absent",
        value="Absent",
        variable=attendance_choice_var,
    ).pack(side="left")

    # State shared by the nested callbacks below (they rebind it with nonlocal).
    current_review = 0  # index into review_records of the record on screen
    handwritten_names: list[str] = []  # names collected so far for the current handwritten crop
    handwritten_count_confirmed = False  # True after operator clicks Next on the count step
    confirm_button: ttk.Button  # created after the callbacks that reference it
    current_photo: tk.PhotoImage | None = None
    current_attendance_photo: tk.PhotoImage | None = None

    def _record_needs_name_review(record: AttendanceRecord) -> bool:
        """Return True if this record still requires a name selection."""
        return record.match_flag in REVIEW_FLAGS and not record.reviewed

    def _has_valid_attendance_choice(record: AttendanceRecord) -> bool:
        """Return True when attendance review is not needed or Present/Absent is chosen."""
        if not record.attendance_needs_review:
            return True
        return attendance_choice_var.get() in ("Present", "Absent")

    def _get_handwritten_count() -> int:
        """Parse the spinbox count, clamping invalid or negative text to 1."""
        try:
            return max(0, int(handwritten_count_var.get()))
        except ValueError:
            return 1

    def _active_name() -> str:
        """Return the currently chosen roster name or stripped manual entry.

        Returns an empty string when manual mode is active and the entry still
        contains only whitespace or the placeholder prompt, so placeholder text
        is never accepted as a student name.
        """
        if manual_mode_var.get():
            entered = manual_name_var.get().strip()
            if entered == MANUAL_ENTRY_PLACEHOLDER:
                return ""
            return entered
        return selected_name.get()

    def _show_name_controls() -> None:
        """Show the student name dropdown and manual-entry toggle above buttons."""
        select_name_label.pack(before=buttons, padx=12, pady=(4, 2))
        name_picker.pack(before=buttons, padx=12, pady=(0, 8))
        manual_toggle.pack(before=buttons, padx=12, pady=(0, 4))

    def _hide_name_controls() -> None:
        """Hide all student name selection widgets during the count-selection step."""
        select_name_label.pack_forget()
        name_picker.pack_forget()
        manual_toggle.pack_forget()
        manual_frame.pack_forget()

    def update_confirm_state(_event: object = None) -> None:
        """Enable/disable inputs and the confirm button for the current state."""
        record = review_records[current_review]
        name_needed = _record_needs_name_review(record)
        attendance_ready = _has_valid_attendance_choice(record)

        # Phase 1 for handwritten sections: operator only chooses the count and
        # clicks Next (or Dismiss if 0) while viewing the review crop.
        if name_needed and record.is_handwritten and not handwritten_count_confirmed:
            _hide_name_controls()
            total = _get_handwritten_count()
            if total == 0:
                handwritten_step_label.configure(text="(No valid names)")
                confirm_button.configure(state="normal", text="Dismiss (0 names)")
            else:
                handwritten_step_label.configure(text="")
                confirm_button.configure(state="normal", text="Next")
            return

        if name_needed:
            # Phase 2 (or non-handwritten records): show name-selection controls.
            _show_name_controls()
            if manual_mode_var.get():
                manual_frame.pack(before=buttons, padx=12, pady=(0, 8))
                name_picker.configure(state="disabled")
            else:
                manual_frame.pack_forget()
                name_picker.configure(state="readonly")

            manual_toggle.configure(state="normal")
            name_ready = bool(_active_name())
            if record.is_handwritten and _get_handwritten_count() > len(handwritten_names) + 1:
                confirm_button.configure(
                    state="normal" if name_ready else "disabled",
                    text="Next name",
                )
            else:
                confirm_button.configure(
                    state="normal" if (name_ready and attendance_ready) else "disabled",
                    text="Use selected name",
                )

            if record.is_handwritten:
                total = _get_handwritten_count()
                handwritten_step_label.configure(
                    text=f"(Name {len(handwritten_names) + 1} of {total})"
                )
        else:
            # Attendance-only review: hide name controls and confirm Present/Absent.
            _hide_name_controls()
            confirm_button.configure(
                state="normal" if attendance_ready else "disabled",
                text="Confirm attendance",
            )

    def show_current_record() -> None:
        """Fill the window's labels, image and dropdown for the current record."""
        nonlocal current_photo, current_attendance_photo, handwritten_count_confirmed
        record = review_records[current_review]
        name_needed = _record_needs_name_review(record)
        flag = record.match_flag
        ocr_name = record.ocr_name
        match_score = record.match_score

        progress_label.configure(
            text=f"Review record {current_review + 1} of {len(review_records)}"
        )
        flag_label.configure(
            text=(
                f"Review required: {flag}"
                if name_needed
                else f"Attendance review required ({record.attendance_status})"
            )
        )
        ocr_label.configure(
            text=(
                f"OCR text: {ocr_name or '(empty)'}"
                if name_needed
                else f"Student: {record.matched_name or ocr_name or '(unknown)'}"
            )
        )
        score_label.configure(text=f"Match score: {match_score:g}")

        if name_needed:
            crop = record.review_crop
            if not isinstance(crop, np.ndarray):
                raise ValueError(f"Missing image crop for OCR review row {record.record_index}")
            # Tkinter doesn't hold a Python reference to the image, so keep one in the
            # enclosing scope or it is garbage-collected and the label goes blank.
            current_photo = tk.PhotoImage(
                data=_encode_preview(crop), format="png", master=parent
            )
            image_label.configure(image=current_photo)
            image_label.pack(before=buttons, padx=12, pady=8)
        else:
            current_photo = None
            image_label.pack_forget()

        # For handwritten sections, start on Phase 1 (count selection) with the
        # review crop visible and name controls hidden until the user clicks Next.
        handwritten_names.clear()
        handwritten_count_confirmed = False
        if name_needed and record.is_handwritten:
            handwritten_count_var.set("1")
            handwritten_spinbox.configure(state="normal")
            handwritten_frame.pack(before=buttons, padx=12, pady=(0, 8))
        else:
            handwritten_frame.pack_forget()

        # Show the RGB attendance cell crop when attendance status is unclear.
        if record.attendance_needs_review:
            att_crop = record.attendance_review_crop
            if not isinstance(att_crop, np.ndarray):
                raise ValueError(
                    f"Missing attendance image crop for review row {record.record_index}"
                )
            current_attendance_photo = tk.PhotoImage(
                data=_encode_preview(att_crop), format="png", master=parent
            )
            attendance_image_label.configure(image=current_attendance_photo)
            # Pre-select suggested Present/Absent for ambiguous ink; leave blank
            # for EMPTY CELL so the operator explicitly chooses.
            attendance_choice_var.set(
                record.attendance_status
                if record.attendance_status in ("Present", "Absent")
                else ""
            )
            attendance_frame.pack(before=buttons, padx=12, pady=(0, 8))
        else:
            current_attendance_photo = None
            attendance_choice_var.set("")
            attendance_frame.pack_forget()

        # Pre-select the fuzzy-match suggestion so the operator can just confirm it.
        suggested_name = record.matched_name
        selected_name.set(suggested_name if isinstance(suggested_name, str) else "")
        manual_mode_var.set(False)
        manual_name_var.set(MANUAL_ENTRY_PLACEHOLDER)
        update_confirm_state()

    def _finish_queue() -> None:
        """Close the review window (destroying Toplevel modals or exiting Tk mainloop)."""
        if is_toplevel:
            parent.destroy()
        else:
            parent.quit()

    def advance(selection: str | None = None) -> None:
        """Apply the operator's choice to the current record and move to the next.

        A selection of None means the record was skipped and is left unchanged.
        Closes the window after the last record.
        """
        nonlocal current_review
        record = review_records[current_review]

        if selection is not None:
            record.matched_name = selection
            record.match_flag = RESOLVED_MANUALLY_FLAG
            record.reviewed = True
            record.review_crop = None

        current_review += 1

        if current_review == len(review_records):
            _finish_queue()
            return
        
        show_current_record()

    def confirm() -> None:
        """Handle Next (count confirmation), name confirmation, or attendance confirmation."""
        nonlocal handwritten_count_confirmed
        record = review_records[current_review]
        name_needed = _record_needs_name_review(record)

        if name_needed and record.is_handwritten:
            total_names = _get_handwritten_count()
            if not handwritten_count_confirmed:
                if total_names == 0:
                    # Operator confirmed there are no valid names in this crop.
                    _apply_handwritten_names(daily_attendance, record, [])
                    advance(None)
                    return

                # Transition from Phase 1 (count selection) to Phase 2 (name entry)
                # while keeping the handwritten crop image visible.
                handwritten_count_confirmed = True
                handwritten_spinbox.configure(state="disabled")
                update_confirm_state()
                return

            chosen = _active_name()
            if not chosen:
                return
            if not manual_mode_var.get() and chosen not in roster:
                return

            handwritten_names.append(chosen)
            if len(handwritten_names) < total_names:
                selected_name.set("")
                manual_mode_var.set(False)
                manual_name_var.set(MANUAL_ENTRY_PLACEHOLDER)
                update_confirm_state()
                return

            _apply_handwritten_names(daily_attendance, record, handwritten_names)
            advance(None)
            return

        if not _has_valid_attendance_choice(record):
            return

        if name_needed:
            chosen = _active_name()
            if not chosen or (not manual_mode_var.get() and chosen not in roster):
                return
        else:
            chosen = None

        if record.attendance_needs_review:
            record.attendance_status = attendance_choice_var.get()  # type: ignore[assignment]
            record.attendance_needs_review = False
            record.attendance_review_crop = None

        advance(chosen)

    buttons = ttk.Frame(parent)
    buttons.pack(fill="x", padx=12, pady=(0, 12))

    ttk.Button(buttons, text="Skip", command=lambda: advance()).pack(side="right")
    confirm_button = ttk.Button(buttons, text="Use selected name", command=confirm)

    confirm_button.pack(side="right", padx=(0, 8))
    name_picker.bind("<<ComboboxSelected>>", update_confirm_state)
    manual_toggle.configure(command=update_confirm_state)
    manual_name_var.trace_add("write", lambda *_args: update_confirm_state())
    handwritten_count_var.trace_add("write", lambda *_args: update_confirm_state())
    attendance_choice_var.trace_add("write", lambda *_args: update_confirm_state())

    # Closing the window with the X ends the review; remaining records are left unchanged.
    parent.protocol("WM_DELETE_WINDOW", _finish_queue)
    name_picker.focus_set()
    show_current_record()

    # Bring the window to the front so it isn't hidden behind other apps.
    parent.update_idletasks()
    parent.deiconify()
    parent.lift()
    parent.focus_force()
    if is_toplevel:
        # Modal Toplevel waits inside the caller's existing Tk event loop.
        parent.wait_window(parent)
    else:
        parent.mainloop()


def review_flagged_records(daily_attendance: DailyAttendance, 
                           roster: Sequence[str], 
                           *, 
                           dialog: NameSelectionDialog | None = None,
                           parent: tk.Misc | None = None) -> None:
    """Let an operator resolve the records on a sheet that were flagged for review.

    Records are updated in place: a confirmed choice sets matched_name and
    sets match_flag to RESOLVED_MANUALLY_FLAG. Skipped records are unchanged.

    Args:
        daily_attendance: The sheet whose records are reviewed.
        roster: Valid student names the operator may choose from.
        dialog: Optional replacement for the Tk window. It is called once per
            record and returns the chosen name or None to skip.

    Raises:
        ValueError: If the roster is empty, a flagged record has no image crop,
            or a dialog returns a blank string or the placeholder prompt.
    """
    # Create list of records that are flagged for review
    # needs_review is True for flagged records that haven't been resolved yet
    review_records = [student_record
                        for student_record in daily_attendance.records 
                        if student_record.needs_review]

    if not review_records:
        logger.info("Name reconciliation complete: no records need manual review.")
        return None

    logger.info("Name reconciliation complete: %d records need review.", len(review_records))

    if dialog is None:
        if not roster:
            raise ValueError("Cannot review flagged OCR names with an empty roster")
        
        # Fail up front rather than partway through the review session.
        for record in review_records:
            if record.match_flag in REVIEW_FLAGS and not record.reviewed:
                if not isinstance(record.review_crop, np.ndarray):
                    raise ValueError(f"Missing image crop for OCR review row {record.record_index}")
            if record.attendance_needs_review:
                if not isinstance(record.attendance_review_crop, np.ndarray):
                    raise ValueError(
                        f"Missing attendance image crop for review row {record.record_index}"
                    )
            
        if parent is not None:
            modal = tk.Toplevel(parent)
            modal.transient(parent)
            modal.grab_set()
            _show_review_queue(daily_attendance, review_records, roster, parent=modal)
            return None

        root = tk.Tk()

        try:
            _show_review_queue(daily_attendance, review_records, roster, parent=root)
            return None
        
        finally:
            # Always release the Tk window, even if the review raises.
            root.destroy()

    # Custom dialog path (not yet migrated to DailyAttendance records).
    for record in review_records:
        flag = record.match_flag
        crop = record.review_crop

        if not isinstance(crop, np.ndarray):
            raise ValueError(f"Missing image crop for OCR review row {record.record_index}")

        score = record.match_score
        logger.debug("Reviewing record %d of %d (%s).", record.record_index, len(review_records), flag)

        selection = dialog(
            crop,
            str(flag),
            record.ocr_name,
            float(score),
            roster,
            record.matched_name,
        )

        if selection is None:
            continue

        cleaned_selection = selection.strip()
        if not cleaned_selection or cleaned_selection == MANUAL_ENTRY_PLACEHOLDER:
            raise ValueError("Selected name cannot be blank or placeholder text")

        record.matched_name = cleaned_selection
        record.match_flag = RESOLVED_MANUALLY_FLAG

        # drop crop after review and set reviewed to True
        record.review_crop = None
        record.reviewed = True

    return None
