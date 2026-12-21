import runpy
from pathlib import Path

def test_package_entry_point_runs_desktop(monkeypatch):
    from attendance_ocr_app import desktop

    calls = []
    monkeypatch.setattr(desktop, "main", lambda: calls.append("started"))

    runpy.run_module("attendance_ocr_app", run_name="__main__")

    assert calls == ["started"]


def test_default_roster_database_stays_at_project_root():
    from attendance_ocr_app.input_output.loaders.roster_loader import ROSTER_DB_PATH

    assert ROSTER_DB_PATH == Path(__file__).resolve().parents[2] / "data" / "student_roster.sqlite"


def test_excel_output_stays_in_project_root():
    from attendance_ocr_app.input_output.exporters.output_paths import (
        AUDIT_OUTPUT_DIR,
        DATA_ENTRY_OUTPUT_DIR,
        OUTPUT_DIR,
    )

    project_root = Path(__file__).resolve().parents[2]
    assert OUTPUT_DIR == project_root / "excel_output"
    assert DATA_ENTRY_OUTPUT_DIR == project_root / "excel_output" / "data_entry"
    assert AUDIT_OUTPUT_DIR == project_root / "excel_output" / "data_auditing"


def test_updater_compatibility_and_version_file():
    import updater
    from scripts import update_check

    assert updater is update_check
    assert update_check.VERSION_FILE == Path(__file__).resolve().parents[2] / "VERSION"
    assert update_check.get_local_version()
