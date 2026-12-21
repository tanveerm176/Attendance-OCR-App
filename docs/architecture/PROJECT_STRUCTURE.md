# Project Structure

The OCR application is packaged under `src/attendance_ocr_app/`. It digitizes
physical attendance sheets; the other audit stages remain separate.

| Path | Purpose |
| --- | --- |
| `main.py` | Compatibility launcher for the desktop application |
| `src/attendance_ocr_app/desktop.py` | Folder selection, review, and desktop export |
| `src/attendance_ocr_app/__main__.py` | Package entry point for the desktop application |
| `src/attendance_ocr_app/batch.py` | Headless batch entry point |
| `src/attendance_ocr_app/ocr_core/` | OCR pipeline, configuration, constants, and exceptions |
| `src/attendance_ocr_app/ocr_core/pdf_ingestion/` | PDF rendering, orientation correction, and deskewing |
| `src/attendance_ocr_app/ocr_core/segmentation/` | Table and row detection, cropping, and date detection |
| `src/attendance_ocr_app/ocr_core/ocr/` | Text extraction and attendance classification |
| `src/attendance_ocr_app/ocr_core/reconciliation/` | OCR name matching |
| `src/attendance_ocr_app/data_models/` | Attendance data models |
| `src/attendance_ocr_app/input_output/` | Roster input and Excel output |
| `excel_output/` | Shared destination for generated Excel workbooks |
| `src/attendance_ocr_app/user_interface/gui/` | Manual review interface |
| `tests/unit/` | Focused tests for individual OCR components |
| `tests/integration/` | Pipeline, batch, export, and package integration tests |
| `tests/e2e/` | Reserved for end-to-end tests |
| `tests/fixtures/sample_data/` | Shared sample images, CSVs, roster, and PDF |
| `docs/` | Application workflow and design documentation |
| `scripts/update_check.py`, `VERSION` | Existing update support and version |
| `updater.py` | Compatibility import for the updater |

Install the project with `python -m pip install -e ".[dev]"` before running
`python main.py`, `python -m attendance_ocr_app`, or `attendance-ocr-batch`.
SQLite at `data/student_roster.sqlite` remains the student UUID authority.
Setting `DATABASE_URL` selects PostgreSQL for roster reads and causes
`scripts/init_student_db.py` to initialize both backends. The crosswalk importer
updates SQLite first, then synchronizes its UUIDs and student rows to
PostgreSQL. The selected attendance folder name identifies which roster group
the OCR workflow loads. Desktop and batch runs write timestamped workbooks to
the repository-root `excel_output/` directory.
Placeholder GUI, web, and reporting modules are under the application package.
