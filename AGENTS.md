# Repository Agent Instructions

## Environment & Commands
- **Python virtual environment:** Always use `.\.venv\Scripts\python.exe` (Python 3.12+) rather than global `python` on `PATH` when running the app, scripts, or `pytest`.
- **Run tests:**
  ```powershell
  .\.venv\Scripts\python.exe -m pytest
  ```
  *(Note: `tests/unit/test_roster.py` has 2 tests that query `DATABASE_URL` when `.env` defines PostgreSQL; unset `DATABASE_URL` or run targeted suites when validating SQLite-only behavior.)*
- **Run desktop app (dry-run without Excel export):**
  ```powershell
  .\.venv\Scripts\python.exe main.py --no-export
  ```
- **Run headless batch CLI:**
  ```powershell
  .\.venv\Scripts\python.exe -m attendance_ocr_app.batch --input-dir data\SONYC1 --no-export
  ```
- **Quick GUI demos (no Tesseract OCR or Excel export required):**
  - Manual review popup: `.\.venv\Scripts\python.exe scripts\demo_manual_review.py`
  - 4-stage desktop progress wizard: `.\.venv\Scripts\python.exe scripts\demo_progress_window.py`

## Coding & Architecture Rules
- **Package layout:** All application code lives under `src/attendance_ocr_app/`. Root `main.py` and `updater.py` are intentional compatibility shims—keep them intact.
- **UI decoupling:** Keep `tkinter` imports strictly inside `src/attendance_ocr_app/user_interface/gui/` and `desktop.py`. Never import `tkinter` in `ocr_core/`, `batch.py`, `input_output/`, or `utilities/`.
- **Logging over `print()`:** Use `logging.getLogger(__name__)` configured via `attendance_ocr_app.utilities.logging_config.configure_logging()`. Console defaults to `INFO` (`-v` / `--verbose` for `DEBUG`), while `logs/attendance_ocr.log` records `DEBUG`+ and full tracebacks.
- **PII / Database isolation:** `students.dycd_id` and `students.dycd_name` must stay in the database. `roster_loader.build_roster()` must only return active (`is_active = 1` / `TRUE`) `internal_roster_name` values.
- **Comments & docstrings:** Write clear, verbose docstrings and inline comments explaining non-obvious invariants so engineers can easily follow the code.
- **Temporary / ignored artifacts:** Never commit `.env`, `data/`, `logs/`, `excel_output/`, or `src/attendance_ocr_app.egg-info/`.
