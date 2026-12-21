# OCR Data Flow

The pipeline passes attendance dataclasses between stages. A pandas DataFrame
is constructed inside the Excel exporter, not passed through the OCR or
review stages.

## Processing

1. **Setup & Roster Loading:** The desktop wizard (or headless batch CLI)
   selects a group folder, derives its roster group from the folder name, and
   loads active (`is_active`) internal student names from PostgreSQL
   (`DATABASE_URL`) or SQLite (`ROSTER_DB_PATH` override or
   `data/student_roster.sqlite`). The headless CLI also accepts `--roster`
   (text file override) and `--source-path-root` (host-visible hyperlink
   prefix), and both runners accept `--workers` and `--no-export`.
2. **Per-PDF & Per-Page Error Isolation:** Each workflow discovers PDFs in
   case-insensitive filename order and calls `OCRPipeline.run` for each one.
   Per-page exceptions are caught in `OCRPipeline.run` (recording a
   `ProcessingError` in `DailyAttendance.errors` without committing partial
   rows from the failed page), and PDF-level failures are caught in
   `process_pdf_folder` (recorded in `AttendanceBatch.errors`).
3. **Lazy PDF Rendering & Segmentation:** `pdf_to_image` yields one rendered
   page at a time as an RGB `Iterator[np.ndarray]`. Each page is deskewed,
   vertical/horizontal table boundaries are detected, the sheet date is parsed
   on main pages, and student rows plus the handwritten region are located.
4. **Parallel Row OCR, Attendance Classification & Reconciliation:** All student
   row crops on the page are extracted first, then `tesseract_ocr` runs across
   them in parallel via `ThreadPoolExecutor` (`ocr_workers`, preserving exact
   row order). `classify_attendance_with_review` classifies each attendance cell
   (`Present`, `Absent`, or `EMPTY CELL`) and flags empty or
   low-saturation/neutral-ink fallback cells. `match_name` cleans and
   fuzzy-matches each name against the roster. A grayscale `review_crop` is
   copied when `match_flag` needs review, and an RGB `attendance_review_crop`
   is copied for populated rows (`match_flag != "EMPTY CELL"`) where
   attendance status needs confirmation.
5. **Handwritten Region Detection:** A detected handwritten region produces a
   separate `NEED-MANUAL-ENTRY` record (`is_handwritten=True`) with a copied
   RGB `review_crop`. Detection indicates handwriting is present, not the
   student's identity or count.
6. **Manual Review:**
   - **Desktop (`ProgressWindow`):** OCR runs across all PDFs in Stage 2 on a
     background thread, then Stage 3 opens modal `Toplevel` review windows
     (`review_flagged_records`) for each sheet with `needs_review` records.
     Operators can pick from the roster dropdown, enter an off-roster name
     manually (`"ENTER THE NAME EXACTLY AS SEEN"`), step through `0`–`20` names
     for handwritten sections (inserting extra `AttendanceRecord`s or dismissing
     false positives), and confirm `Present` / `Absent` for flagged attendance
     cells. Confirmed items clear their crops; skipped items remain unresolved.
   - **Headless CLI (`batch.py`):** Discards `review_crop` and
     `attendance_review_crop` and retains unresolved flags for Excel.
7. **Dual Excel Export & Run Reporting:** Sheets and errors are collected in an
   `AttendanceBatch`. When records exist (and `--no-export` is not set),
   `export_attendance` writes the date-grouped workbook to
   `excel_output/data_entry/<folder>_YYYY-MM-DD_HH-MMAM/PM.xlsx` (using an
   `"Unknown Date"` tab when `sheet_date is None`) and
   `export_audit_attendance` writes all records sorted by date into an
   `"All Dates"` tab at
   `excel_output/data_auditing/<folder>_YYYY-MM-DD_HH-MMAM/PM_audit.xlsx`. Both
   workbooks include an `"Errors"` tab whenever `AttendanceBatch.errors` is
   non-empty, and `RunReport` metrics are logged and appended to
   `logs/run_history.jsonl`.

## Memory and date notes

- `pdf_to_image` streams pages lazily one at a time via a generator so peak
  rasterization memory stays bounded to a single page.
- Flagged name crops (`review_crop`), handwritten crops, and flagged
  attendance crops (`attendance_review_crop`) are `.copy()`-ed so they do not
  retain their larger source page image.
- A sheet date belongs to each `DailyAttendance`. An undetected date
  (`sheet_date=None`, e.g. if page 1 failed) is exported cleanly under
  `"Unknown Date"` (and sorted last in `"All Dates"`) rather than failing
  export for valid pages or PDFs.
