"""End-to-end test running the real OCR pipeline on synthetic attendance PDFs.

Exercises the full workflow with no mocked OCR, CV, or database layers:
1. Initialize a temporary SQLite roster database and import
   ``DYCD-SignIn-Crosswalk.xlsx``.
2. Run ``batch.run_batch`` across all PDFs in
   ``data/attendance_scans_synthetic/SONYC1``.
3. Verify the generated Data Entry and Data Auditing Excel workbooks,
   detected sheet dates, handwritten-name markers, hyperlinks, and run history.

Because ``data/`` is gitignored and absent in CI, this test skips cleanly when
the synthetic scans, crosswalk file, or Tesseract executable are unavailable.
"""

from __future__ import annotations

import json
from pathlib import Path

from openpyxl import load_workbook
import pytest

from attendance_ocr_app import batch as batch_cli
from attendance_ocr_app.input_output.exporters import output_paths
from attendance_ocr_app.input_output.loaders.crosswalk_importer import (
    import_crosswalk_file,
    initialize_roster_database,
)
from attendance_ocr_app.ocr_core.constants import (
    NEED_MANUAL_ENTRY_FLAG,
    WRITTEN_NAME_MARKER,
)
from attendance_ocr_app.ocr_core.ocr.text_extraction import _resolve_tesseract_cmd
from attendance_ocr_app.utilities import logging_config, reporting

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SYNTHETIC_DIR = PROJECT_ROOT / "data" / "attendance_scans_synthetic"
SYNTHETIC_PDF_DIR = SYNTHETIC_DIR / "SONYC1"
SYNTHETIC_CROSSWALK = SYNTHETIC_DIR / "Crosswalk_Files" / "DYCD-SignIn-Crosswalk.xlsx"

_MISSING_PREREQS = (
    not SYNTHETIC_PDF_DIR.is_dir()
    or not SYNTHETIC_CROSSWALK.is_file()
    or _resolve_tesseract_cmd() is None
)


@pytest.mark.skipif(
    _MISSING_PREREQS,
    reason="Requires local synthetic scans, crosswalk workbook, and Tesseract OCR.",
)
def test_end_to_end_synthetic_batch_creates_dual_excel_outputs(tmp_path, monkeypatch):
    """Run the full real pipeline on synthetic PDFs and verify Excel + history outputs."""
    # Isolate database, Excel outputs, and logs inside tmp_path so the test
    # never modifies real data/, excel_output/, or logs/ directories.
    db_path = tmp_path / "synthetic_e2e.sqlite"
    data_entry_dir = tmp_path / "excel_output" / "data_entry"
    audit_dir = tmp_path / "excel_output" / "data_auditing"
    log_file = tmp_path / "logs" / "e2e.log"
    history_file = tmp_path / "logs" / "run_history.jsonl"

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ROSTER_DB_PATH", str(db_path))
    monkeypatch.setenv("CROSSWALK_PATH", str(SYNTHETIC_CROSSWALK))

    monkeypatch.setattr(output_paths, "OUTPUT_DIR", tmp_path / "excel_output")
    monkeypatch.setattr(output_paths, "DATA_ENTRY_OUTPUT_DIR", data_entry_dir)
    monkeypatch.setattr(output_paths, "AUDIT_OUTPUT_DIR", audit_dir)
    monkeypatch.setattr(logging_config, "DEFAULT_LOG_FILE", log_file)
    monkeypatch.setattr(reporting, "DEFAULT_RUN_HISTORY_PATH", history_file)

    # Stage 1: Initialize SQLite DB and import the synthetic crosswalk.
    initialize_roster_database(db_path=db_path)
    imported_count = import_crosswalk_file(SYNTHETIC_CROSSWALK, db_path=db_path)
    assert imported_count == 54

    # Stage 2: Run the full headless batch pipeline with parallel row OCR.
    output_path = batch_cli.run_batch(SYNTHETIC_PDF_DIR, ocr_workers=4)

    assert output_path is not None
    assert output_path.is_file()
    assert output_path.parent == data_entry_dir

    audit_path = output_paths.build_audit_excel_output(output_path)
    assert audit_path.is_file()
    assert audit_path.parent == audit_dir

    # Stage 3: Verify Data Entry workbook sheets and structure.
    data_wb = load_workbook(output_path, data_only=True)
    assert data_wb.sheetnames == ["10-21-2026", "10-22-2026", "10-23-2026"]
    assert "Errors" not in data_wb.sheetnames

    # Verify handwritten sections were detected on the two handwritten sheets.
    handwritten_sheets = ("10-21-2026", "10-23-2026")
    for sheet_name in handwritten_sheets:
        ws = data_wb[sheet_name]
        rows = list(ws.iter_rows(min_row=2, values_only=True))
        assert len(rows) > 0
        assert any(
            row[1] == WRITTEN_NAME_MARKER and row[6] == NEED_MANUAL_ENTRY_FLAG
            for row in rows
        ), f"Expected handwritten detection on {sheet_name}"

    # Stage 4: Verify Audit workbook combines all dates with valid hyperlinks.
    audit_wb = load_workbook(audit_path, data_only=False)
    assert audit_wb.sheetnames == ["All Dates"]
    audit_ws = audit_wb["All Dates"]
    audit_rows = list(audit_ws.iter_rows(min_row=2, values_only=True))
    assert len(audit_rows) > 0
    assert audit_ws["H1"].value == "Source PDF Path"
    assert audit_ws["H2"].hyperlink is not None

    # Stage 5: Verify run history JSONL entry was recorded.
    assert history_file.is_file()
    history_entries = [
        json.loads(line)
        for line in history_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(history_entries) == 1
    assert history_entries[0]["pdf_count"] == 3
    assert history_entries[0]["status"] == "completed"
    assert history_entries[0]["error_count"] == 0
