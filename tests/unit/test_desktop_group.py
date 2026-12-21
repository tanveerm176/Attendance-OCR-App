from pathlib import Path

from attendance_ocr_app import desktop
from attendance_ocr_app.data_models.attendance_schema import (
    AttendanceBatch,
    AttendanceRecord,
    DailyAttendance,
    ProcessingError,
)


def test_desktop_loads_roster_for_selected_folder(tmp_path, monkeypatch):
    selected_folder = tmp_path / "SONYC2"
    selected_folder.mkdir()
    roster_calls = []
    batch = AttendanceBatch(
        source_folder=selected_folder,
        attendance_group=None,
        attendance_sheets=[
            DailyAttendance(
                source_pdf=selected_folder / "sheet.pdf",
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

    monkeypatch.setattr(
        desktop,
        "prompt_for_pdf_folder",
        lambda: selected_folder,
    )
    monkeypatch.setattr(
        desktop,
        "build_roster",
        lambda **kwargs: roster_calls.append(kwargs) or ["Student"],
    )
    monkeypatch.setattr(desktop, "OCRPipeline", lambda config: object())
    monkeypatch.setattr(
        desktop,
        "process_pdf_folder",
        lambda folder, pipeline, review_callback: batch,
    )
    export_calls = []
    monkeypatch.setattr(
        desktop,
        "build_excel_output",
        lambda folder: tmp_path / "output.xlsx",
    )
    monkeypatch.setattr(
        desktop,
        "build_audit_excel_output",
        lambda path: tmp_path / "data_auditing" / f"{path.stem}_audit{path.suffix}",
    )
    monkeypatch.setattr(
        desktop,
        "export_attendance",
        lambda batch, path: export_calls.append(("data_entry", path)),
    )
    monkeypatch.setattr(
        desktop,
        "export_audit_attendance",
        lambda batch, path, **_kwargs: export_calls.append(("audit", path)),
    )

    desktop.main([])

    assert roster_calls == [{"group_name": "SONYC2"}]
    assert export_calls == [
        ("data_entry", tmp_path / "output.xlsx"),
        ("audit", tmp_path / "data_auditing" / "output_audit.xlsx"),
    ]


def test_prompt_for_pdf_folder_opens_in_repo_data_dir(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    chosen_dir = data_dir / "SONYC1"
    chosen_dir.mkdir()
    (chosen_dir / "sheet.pdf").touch()
    dialog_calls = []

    class FakeRoot:
        def withdraw(self):
            pass

        def destroy(self):
            pass

    assert desktop.DEFAULT_INPUT_DIR == Path(__file__).resolve().parents[2] / "data"

    monkeypatch.setattr(desktop, "DEFAULT_INPUT_DIR", data_dir)
    monkeypatch.setattr(desktop.tk, "Tk", FakeRoot)
    monkeypatch.setattr(
        desktop.filedialog,
        "askdirectory",
        lambda **kwargs: dialog_calls.append(kwargs) or str(chosen_dir),
    )

    result = desktop.prompt_for_pdf_folder()

    assert result == chosen_dir
    assert dialog_calls == [
        {
            "title": "Select a group folder of scanned sign-in sheets",
            "initialdir": str(data_dir),
        }
    ]


def test_prompt_for_pdf_folder_returns_none_when_cancelled(monkeypatch):
    popup_calls = []

    class FakeRoot:
        def withdraw(self):
            pass

        def destroy(self):
            pass

    monkeypatch.setattr(desktop.tk, "Tk", FakeRoot)
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **kwargs: "")
    monkeypatch.setattr(
        desktop.messagebox,
        "askretrycancel",
        lambda **kwargs: popup_calls.append(kwargs) or False,
    )

    assert desktop.prompt_for_pdf_folder() is None
    assert len(popup_calls) == 1
    assert popup_calls[0]["title"] == "No Folder Selected"


def test_prompt_for_pdf_folder_retries_when_user_clicks_try_again(tmp_path, monkeypatch):
    chosen_dir = tmp_path / "SONYC1"
    chosen_dir.mkdir()
    (chosen_dir / "sheet.pdf").touch()
    selections = iter(["", str(chosen_dir)])
    popup_calls = []

    class FakeRoot:
        def withdraw(self):
            pass

        def destroy(self):
            pass

    monkeypatch.setattr(desktop.tk, "Tk", FakeRoot)
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **kwargs: next(selections))
    monkeypatch.setattr(
        desktop.messagebox,
        "askretrycancel",
        lambda **kwargs: popup_calls.append(kwargs) or True,
    )

    assert desktop.prompt_for_pdf_folder() == chosen_dir
    assert len(popup_calls) == 1


def test_desktop_main_exits_gracefully_when_no_folder_selected(monkeypatch, capsys):
    monkeypatch.setattr(desktop, "prompt_for_pdf_folder", lambda: None)
    monkeypatch.setattr(
        desktop,
        "build_roster",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("build_roster should not be called")),
    )

    desktop.main([])

    captured = capsys.readouterr()
    assert "No folder selected" in captured.out


def test_desktop_continues_when_one_pdf_fails(tmp_path):
    (tmp_path / "a_bad.pdf").touch()
    (tmp_path / "b_empty.pdf").touch()
    (tmp_path / "c_good.pdf").touch()
    reviewed = []

    class MixedPipeline:
        def run(self, pdf_path: Path) -> DailyAttendance:
            if pdf_path.name == "a_bad.pdf":
                raise RuntimeError("Corrupt PDF")
            if pdf_path.name == "b_empty.pdf":
                return DailyAttendance(
                    source_pdf=pdf_path,
                    errors=[ProcessingError(source_pdf=pdf_path, page_index=0, error="Bad page")],
                )
            return DailyAttendance(
                source_pdf=pdf_path,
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

    batch = desktop.process_pdf_folder(
        tmp_path,
        MixedPipeline(),
        review_callback=lambda sheet: reviewed.append(sheet.source_pdf.name),
    )

    assert [sheet.source_pdf.name for sheet in batch.attendance_sheets] == ["c_good.pdf"]
    assert reviewed == ["c_good.pdf"]
    assert len(batch.errors) == 2


def test_desktop_main_shows_warning_when_batch_has_errors(tmp_path, monkeypatch, capsys):
    selected_folder = tmp_path / "SONYC2"
    selected_folder.mkdir()
    warning_calls = []

    class FakeRoot:
        def withdraw(self):
            pass

        def destroy(self):
            pass

    batch = AttendanceBatch(
        source_folder=selected_folder,
        attendance_group=None,
        errors=[
            ProcessingError(
                source_pdf=selected_folder / "bad.pdf",
                page_index=0,
                error="TableDetectionError",
            )
        ],
    )

    monkeypatch.setattr(desktop, "prompt_for_pdf_folder", lambda: selected_folder)
    monkeypatch.setattr(desktop, "build_roster", lambda **kwargs: ["Student"])
    monkeypatch.setattr(desktop, "OCRPipeline", lambda config: object())
    monkeypatch.setattr(desktop, "process_pdf_folder", lambda *_args, **_kwargs: batch)
    monkeypatch.setattr(desktop.tk, "Tk", FakeRoot)
    monkeypatch.setattr(
        desktop.messagebox,
        "showwarning",
        lambda **kwargs: warning_calls.append(kwargs),
    )

    desktop.main([])

    captured = capsys.readouterr()
    assert "bad.pdf (page 1): TableDetectionError" in captured.out
    assert len(warning_calls) == 1
    assert warning_calls[0]["title"] == "Completed with Errors"
    assert "bad.pdf (page 1): TableDetectionError" in warning_calls[0]["message"]


def test_prompt_for_pdf_folder_retries_when_folder_has_no_pdfs(tmp_path, monkeypatch):
    """Verify the user is prompted to retry when choosing a folder with no PDFs."""
    empty_dir = tmp_path / "empty_group"
    empty_dir.mkdir()
    valid_dir = tmp_path / "SONYC1"
    valid_dir.mkdir()
    (valid_dir / "sheet.pdf").touch()

    selections = iter([str(empty_dir), str(valid_dir)])
    popup_calls = []

    class FakeRoot:
        def withdraw(self):
            pass

        def destroy(self):
            pass

    monkeypatch.setattr(desktop.tk, "Tk", FakeRoot)
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **kwargs: next(selections))
    monkeypatch.setattr(
        desktop.messagebox,
        "askretrycancel",
        lambda **kwargs: popup_calls.append(kwargs) or True,
    )

    assert desktop.prompt_for_pdf_folder() == valid_dir
    assert len(popup_calls) == 1
    assert popup_calls[0]["title"] == "No PDFs Found"
    assert "empty_group" in popup_calls[0]["message"]


def test_prompt_for_pdf_folder_returns_none_when_no_pdfs_and_cancelled(tmp_path, monkeypatch):
    """Verify cancelling the 'No PDFs Found' popup returns None so main() can exit."""
    empty_dir = tmp_path / "empty_group"
    empty_dir.mkdir()
    popup_calls = []

    class FakeRoot:
        def withdraw(self):
            pass

        def destroy(self):
            pass

    monkeypatch.setattr(desktop.tk, "Tk", FakeRoot)
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **kwargs: str(empty_dir))
    monkeypatch.setattr(
        desktop.messagebox,
        "askretrycancel",
        lambda **kwargs: popup_calls.append(kwargs) or False,
    )

    assert desktop.prompt_for_pdf_folder() is None
    assert len(popup_calls) == 1
    assert popup_calls[0]["title"] == "No PDFs Found"


def test_desktop_main_no_export_skips_excel_export(tmp_path, monkeypatch, capsys):
    """Verify --no-export runs desktop OCR/review without writing Excel files."""
    selected_folder = tmp_path / "SONYC2"
    selected_folder.mkdir()
    batch = AttendanceBatch(
        source_folder=selected_folder,
        attendance_group=None,
        attendance_sheets=[
            DailyAttendance(
                source_pdf=selected_folder / "sheet.pdf",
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

    monkeypatch.setattr(desktop, "prompt_for_pdf_folder", lambda: selected_folder)
    monkeypatch.setattr(desktop, "build_roster", lambda **kwargs: ["Student"])
    monkeypatch.setattr(desktop, "OCRPipeline", lambda config: object())
    monkeypatch.setattr(desktop, "process_pdf_folder", lambda *_args, **_kwargs: batch)
    monkeypatch.setattr(
        desktop,
        "export_attendance",
        lambda *_args: (_ for _ in ()).throw(AssertionError("export_attendance should not be called")),
    )
    monkeypatch.setattr(
        desktop,
        "export_audit_attendance",
        lambda *_args: (_ for _ in ()).throw(AssertionError("export_audit_attendance should not be called")),
    )

    desktop.main(["--no-export"])

    captured = capsys.readouterr()
    assert "Dry run (--no-export): 1 rows processed" in captured.out
