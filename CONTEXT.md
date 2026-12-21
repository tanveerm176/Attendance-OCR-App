# Project Context: Attendance-OCR-App

## Overview
Attendance-OCR-App digitizes scanned PDF student sign-in sheets into structured Excel workbooks. It supports both an interactive **Desktop Progress Wizard** (`main.py` / `desktop.py`) with human-in-the-loop manual review and a **headless Batch CLI** (`attendance_ocr_app.batch` / `attendance-ocr-batch`) suitable for Docker or scheduled runs.

## Package Structure (`src/attendance_ocr_app/`)
- `desktop.py` — Desktop entry point (`--no-export`, `--workers`, `-v`/`--verbose`), folder picker, and `run_desktop_wizard()`.
- `batch.py` — Headless CLI entry point (`--input-dir`, `--roster`, `--source-path-root`, `--no-export`, `--workers`, `-v`/`--verbose`).
- `database.py` — Unified `database_connection()` context manager supporting SQLite (default) and PostgreSQL (`DATABASE_URL` in `.env`).
- `data_models/attendance_schema.py` — Dataclasses: `AttendanceRecord`, `DailyAttendance`, `AttendanceBatch`, `ProcessingError`.
- `ocr_core/`:
  - `config.py` — `PipelineConfig` settings including `max_skew_angle` (`10.0` degrees) and `ocr_workers` (`1` = sequential, `>1` = `ThreadPoolExecutor` parallelism; `desktop.py`/`batch.py` default to `min(4, os.cpu_count() or 1)`).
  - `pipeline.py` — `OCRPipeline` with lazy page iteration, immediate `SkewTooLargeError` rejection for scans exceeding `±max_skew_angle`, per-page error isolation (`_process_page`), and `ThreadPoolExecutor` parallel row OCR preserving exact row order.
  - `pdf_ingestion/` — `render.py` (lazy `Iterator[np.ndarray]` via PyMuPDF), `deskew.py` (Hough line skew measurement within `±20°` and affine deskewing), `rotate.py`.
  - `segmentation/` — `table_detection.py`, `cropping.py`, `date_detection.py`.
  - `ocr/` — `text_extraction.py` (Tesseract + red strikethrough removal + handwritten detection) and `attendance_classification.py` (`classify_attendance_with_review` flagging empty/neutral-ink cells).
  - `reconciliation/name_matching.py` — `rapidfuzz` token-sort matching and flagging (`Strong Match`, `Low Match - Needs Review`, `NoMatchFoundError`, `OCRExtractionError`, `NEED-MANUAL-ENTRY`, `EMPTY CELL`).
- `input_output/`:
  - `loaders/roster_loader.py` — Loads active `internal_roster_name`s from PostgreSQL (`DATABASE_URL`), SQLite (`ROSTER_DB_PATH` override or `data/student_roster.sqlite`), or a legacy `.txt` roster.
  - `exporters/excel_exporter.py` & `output_paths.py` — Writes dual workbooks under `excel_output/data_entry/` (one tab per date + `Unknown Date`) and `excel_output/data_auditing/` (`All Dates` tab), plus an `Errors` tab when any pages/PDFs failed.
- `user_interface/gui/`:
  - `progress_window.py` — 4-stage wizard (`1. Setup` → `2. OCR Processing` → `3. Manual Review` → `4. Export & Summary`) with background OCR thread, spinner, live Activity Log, and user-gated **Next** transitions.
  - `manual_review.py` — Modal/standalone review UI supporting roster dropdown, free-text entry (`"ENTER THE NAME EXACTLY AS SEEN"`), two-step multi-name handwritten entry (`0`–`20`), and RGB attendance cell review (`Present` / `Absent`).
- `utilities/`:
  - `logging_config.py` — Console + rotating file logger (`logs/attendance_ocr.log`) and conditional failed-page debug crops (`logs/debug/`).
  - `reporting.py` — `RunReport` metrics (`generate_run_report`, `format_run_report`, `append_run_history` → `logs/run_history.jsonl`, including `status="cancelled"` runs).

## Database & Crosswalk Scripts (`scripts/`)
- `init_student_db.py` — Initializes `rosters`, `students` (with `is_active`), and `sync_metadata` in SQLite and (when `DATABASE_URL` is set) PostgreSQL.
- `import_student_crosswalk.py` — Validates Excel crosswalks, preserves canonical `student_uuid`s in SQLite, marks removed students `is_active = 0`, syncs to PostgreSQL, and supports SHA-256 hash skipping via `sync_crosswalk_if_changed()`.
- `demo_manual_review.py` & `demo_progress_window.py` — Instant UI demo scripts using synthetic crops and mock OCR.
- `demo_skew_rejection.py` — Self-contained CLI demo showing a `5°` scan deskewed and a `>10°` scan immediately rejected with `SkewTooLargeError`.
- `demo_pipeline_stages.py` — Interactive **Back / Next** Tkinter stage viewer walking through all 12 stages (PDF RGB, grayscale, skew Hough lines, deskew, vertical/horizontal line detection, table crop, first name crop, OCR/match card, attendance cell crop, classification card, and simulated formatted Excel row; supports `--pdf`, `--page`, `--save-dir`, `--no-show`).

## Roadmap
See `docs/UPDATES.md` for completed and remaining planned improvements (such as RapidOCR migration, moving processed PDFs, and dynamic roster selection UI).
