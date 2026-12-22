from pathlib import Path
import sys

from openpyxl import Workbook
import pytest

from attendance_ocr_app import desktop
from attendance_ocr_app.utilities import app_paths
from attendance_ocr_app.data_models.attendance_schema import (
    AttendanceBatch,
    AttendanceRecord,
    DailyAttendance,
    ProcessingError,
)


def test_desktop_main_invokes_wizard_with_no_export_flag(monkeypatch):
    """Verify desktop.main() forwards --no-export and --workers to run_desktop_wizard."""
    calls = []
    monkeypatch.setattr(desktop, "check_for_update", lambda: False)
    monkeypatch.setattr(
        desktop,
        "run_desktop_wizard",
        lambda *, no_export=False, ocr_workers=None: calls.append((no_export, ocr_workers)),
    )

    desktop.main([])
    desktop.main(["--no-export", "--workers", "1"])

    assert calls == [(False, None), (True, 1)]


def test_desktop_syncs_before_opening_wizard_and_stops_on_failure(monkeypatch):
    """Startup checks the crosswalk once and does not open the wizard on failure."""
    events = []
    monkeypatch.setattr(desktop.roster_loader, "SYNTHETIC_ROSTER_PATH", None)
    monkeypatch.setattr(desktop, "ensure_roster_database_ready", lambda: True)
    monkeypatch.setattr(desktop, "resolve_crosswalk_path", lambda: Path("crosswalk.xlsx"))
    monkeypatch.setattr(desktop, "sync_crosswalk_if_changed", lambda path: events.append(("sync", path)))

    class FakeWizard:
        def __init__(self, **kwargs):
            events.append(("wizard", kwargs["roster_initializer"]))

        def run(self):
            return None

    monkeypatch.setattr(desktop, "ProgressWindow", FakeWizard)
    desktop.run_desktop_wizard()
    assert events == [("sync", Path("crosswalk.xlsx")), ("wizard", None)]

    def fail_sync(_path):
        raise ValueError("Invalid crosswalk")

    monkeypatch.setattr(desktop, "sync_crosswalk_if_changed", fail_sync)
    events.clear()
    with pytest.raises(ValueError, match="Invalid crosswalk"):
        desktop.run_desktop_wizard()
    assert events == []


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
    assert len(dialog_calls) == 1
    assert dialog_calls[0]["title"] == "Select a group folder of scanned sign-in sheets"
    assert dialog_calls[0]["initialdir"] == str(data_dir)
    assert dialog_calls[0]["parent"] is not None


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


def test_desktop_process_pdf_folder_emits_progress(tmp_path):
    """Verify process_pdf_folder invokes progress_callback for each PDF."""
    (tmp_path / "a.pdf").touch()
    (tmp_path / "b.pdf").touch()
    progress_events = []

    class FakePipeline:
        def run(self, pdf_path: Path) -> DailyAttendance:
            return DailyAttendance(source_pdf=pdf_path)

    desktop.process_pdf_folder(
        tmp_path,
        FakePipeline(),
        progress_callback=lambda idx, total, name: progress_events.append((idx, total, name)),
    )

    assert progress_events == [(1, 2, "a.pdf"), (2, 2, "b.pdf")]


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


def test_get_app_root_uses_executable_dir_when_frozen(tmp_path, monkeypatch):
    """Verify get_app_root resolves next to sys.executable in PyInstaller builds."""
    fake_exe = tmp_path / "dist" / "main.exe"
    monkeypatch.setattr(app_paths.sys, "frozen", True, raising=False)
    monkeypatch.setattr(app_paths.sys, "executable", str(fake_exe))

    assert app_paths.get_app_root() == fake_exe.resolve().parent


def test_ensure_roster_database_ready_initializes_and_imports_crosswalk(tmp_path, monkeypatch):
    """Verify missing SQLite DB prompts user, initializes DB, and imports crosswalk."""
    db_path = tmp_path / "data" / "student_roster.sqlite"
    xlsx_path = tmp_path / "crosswalk.xlsx"

    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["DYCD ID", "DYCD Name", "Internal Roster Name", "Group", "Enrollment Status"])
    ws.append(["REG-001", "Official One", "Jordan A", "SONYC1", "Enrolled"])
    wb.save(xlsx_path)

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(desktop.roster_loader, "SYNTHETIC_ROSTER_PATH", None)
    monkeypatch.setattr(desktop, "resolve_roster_db_path", lambda: db_path)
    monkeypatch.setenv("CROSSWALK_PATH", str(xlsx_path))
    monkeypatch.setattr(desktop.messagebox, "askyesno", lambda **_kwargs: True)
    monkeypatch.setattr(desktop.filedialog, "askopenfilename", lambda **_kwargs: str(xlsx_path))
    info_calls = []
    monkeypatch.setattr(desktop.messagebox, "showinfo", lambda **kwargs: info_calls.append(kwargs))

    assert desktop.ensure_roster_database_ready() is True
    assert db_path.is_file()
    assert len(info_calls) == 1

    # Confirm build_roster can immediately read the newly imported student.
    monkeypatch.setenv("ROSTER_DB_PATH", str(db_path))
    assert desktop.build_roster(group_name="SONYC1") == ["Jordan A"]


def test_ensure_roster_database_ready_returns_false_when_declined(tmp_path, monkeypatch):
    """Verify declining the first-run DB initialization returns False without creating DB."""
    db_path = tmp_path / "missing.sqlite"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(desktop.roster_loader, "SYNTHETIC_ROSTER_PATH", None)
    monkeypatch.setattr(desktop, "resolve_roster_db_path", lambda: db_path)
    monkeypatch.setattr(desktop.messagebox, "askyesno", lambda **_kwargs: False)

    assert desktop.ensure_roster_database_ready() is False
    assert not db_path.exists()


def test_first_run_rejects_crosswalk_other_than_configured_path(tmp_path, monkeypatch):
    """Do not initialize a database with a workbook that startup would replace."""
    db_path = tmp_path / "students.sqlite"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("CROSSWALK_PATH", str(tmp_path / "configured.xlsx"))
    monkeypatch.setattr(desktop.roster_loader, "SYNTHETIC_ROSTER_PATH", None)
    monkeypatch.setattr(desktop, "resolve_roster_db_path", lambda: db_path)
    monkeypatch.setattr(desktop.messagebox, "askyesno", lambda **_kwargs: True)
    monkeypatch.setattr(
        desktop.filedialog, "askopenfilename", lambda **_kwargs: str(tmp_path / "other.xlsx")
    )

    with pytest.raises(ValueError, match="CROSSWALK_PATH"):
        desktop.ensure_roster_database_ready()
    assert not db_path.exists()
