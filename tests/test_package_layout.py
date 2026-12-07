import importlib
import runpy
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    ("legacy", "current"),
    [
        ("ocr_pipeline.pipeline", "attendance_ocr_app.core.pipeline"),
        ("ocr_pipeline.ingestion", "attendance_ocr_app.core.ingestion.ingestion"),
        ("ocr_pipeline.img_cropping", "attendance_ocr_app.core.processing.img_cropping"),
        ("ocr_pipeline.table_detection", "attendance_ocr_app.core.detection.table_detection"),
        ("ocr_pipeline.ocr", "attendance_ocr_app.core.ocr.ocr"),
        ("ocr_pipeline.reconciliation", "attendance_ocr_app.core.reconciliation.reconciliation"),
        ("ocr_pipeline.models", "attendance_ocr_app.models.attendance"),
        ("ocr_pipeline.batch_cli", "attendance_ocr_app.batch"),
        ("ocr_pipeline.manual_review", "attendance_ocr_app.ui.gui.manual_review"),
        ("io_utils.roster_input", "attendance_ocr_app.io.input.roster"),
        ("io_utils.excel_output", "attendance_ocr_app.io.output.excel"),
    ],
)
def test_legacy_modules_share_the_current_module(legacy, current):
    assert importlib.import_module(legacy) is importlib.import_module(current)


def test_package_entry_point_runs_desktop(monkeypatch):
    from attendance_ocr_app import desktop

    calls = []
    monkeypatch.setattr(desktop, "main", lambda: calls.append("started"))

    runpy.run_module("attendance_ocr_app", run_name="__main__")

    assert calls == ["started"]


def test_default_roster_stays_at_project_root():
    from attendance_ocr_app.io.input.roster import ROSTER_PATH

    assert ROSTER_PATH == Path(__file__).resolve().parents[1] / "data" / "student_roster_26.txt"


def test_updater_compatibility_and_version_file():
    import updater
    from scripts import update_check

    assert updater is update_check
    assert update_check.VERSION_FILE == Path(__file__).resolve().parents[1] / "VERSION"
    assert update_check.get_local_version()
