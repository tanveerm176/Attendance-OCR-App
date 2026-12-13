import runpy
from pathlib import Path

def test_package_entry_point_runs_desktop(monkeypatch):
    from attendance_ocr_app import desktop

    calls = []
    monkeypatch.setattr(desktop, "main", lambda: calls.append("started"))

    runpy.run_module("attendance_ocr_app", run_name="__main__")

    assert calls == ["started"]


def test_default_roster_stays_at_project_root():
    from attendance_ocr_app.io.input.roster import ROSTER_PATH

    assert ROSTER_PATH == Path(__file__).resolve().parents[2] /  "data" / "attendance_scans" / "SONYC1"/ "SONYC1_Roster.txt"


def test_updater_compatibility_and_version_file():
    import updater
    from scripts import update_check

    assert updater is update_check
    assert update_check.VERSION_FILE == Path(__file__).resolve().parents[2] / "VERSION"
    assert update_check.get_local_version()
