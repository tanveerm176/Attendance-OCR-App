from pathlib import Path

from attendance_ocr_app import desktop
from attendance_ocr_app.data_models.attendance_schema import AttendanceBatch


def test_desktop_loads_roster_for_selected_folder(tmp_path, monkeypatch):
    selected_folder = tmp_path / "SONYC2"
    selected_folder.mkdir()
    roster_calls = []
    batch = AttendanceBatch(
        source_folder=selected_folder,
        attendance_group=None,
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
        lambda batch, path: export_calls.append(("audit", path)),
    )

    desktop.main()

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

    desktop.main()

    captured = capsys.readouterr()
    assert "No folder selected" in captured.out
