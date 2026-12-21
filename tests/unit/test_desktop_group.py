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
    monkeypatch.setattr(
        desktop,
        "build_excel_output",
        lambda folder: Path("output.xlsx"),
    )
    monkeypatch.setattr(desktop, "export_attendance", lambda batch, path: None)

    desktop.main()

    assert roster_calls == [{"group_name": "SONYC2"}]
