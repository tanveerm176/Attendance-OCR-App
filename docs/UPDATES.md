# Planned Updates & Performance Notes

## OCR Pipeline Performance Optimization

### Current Baseline & Bottleneck
Processing a single 2-page PDF currently takes ~14 seconds. Most of that time is spent in per-row subprocess overhead rather than PDF rasterization or fuzzy matching:

- **Per-row `tesseract.exe` subprocesses** ([`ocr.py`](../src/attendance_ocr_app/core/ocr/ocr.py), [`pipeline.py`](../src/attendance_ocr_app/core/pipeline.py)): Every call to `pytesseract.image_to_string(...)` spawns a new `tesseract.exe` OS process on Windows, writes a temporary image, initializes Tesseract, and reads stdout (~0.15–0.30s per call). Across a 2-page sheet (~25–30 rows per page, plus date detection and handwritten-section detection), this results in ~55–65 sequential subprocess launches (~11–13 seconds).
- **Empty-result retry**: When a crop returns an empty string (such as blank rows or an empty handwritten section), `tesseract_ocr` runs a second `pytesseract.image_to_string` fallback call on the unpreprocessed grayscale crop, doubling the subprocess cost for blank cells.
- **Sequential execution**: Pages and rows are processed one at a time in a single loop.

### Suggested Improvements (100% Local / Offline)
None of these options require an external or network API call; all OCR processing remains completely local on the machine.

1. **Parallelize row OCR with `ThreadPoolExecutor` (Recommended first step)**
   - **How it works**: Keep `pytesseract`, but dispatch the per-row `tesseract_ocr` calls for a page across a `concurrent.futures.ThreadPoolExecutor`. Because `pytesseract` shells out to separate `tesseract.exe` OS processes, Python's GIL does not block parallel execution across CPU cores.
   - **Reasoning**: Requires no new third-party dependencies, avoids Windows build/wheel issues, and preserves exact 1-to-1 mapping between each row crop and its `AttendanceRecord`.

2. **Use a persistent local Tesseract API (`tesserocr`)**
   - **How it works**: Replace per-row `pytesseract` CLI calls with `tesserocr` (`PyTessBaseAPI`), which binds directly to Tesseract's local C++ library (`libtesseract`). The engine is initialized once in memory and reused across all row crops with no subprocess spawns or temporary files.
   - **Reasoning**: Eliminates OS process-creation overhead entirely, offering the largest per-call speedup.
   - **Trade-off**: On Windows (especially newer Python versions such as 3.14), `tesserocr` may require a matching prebuilt wheel or C++ build tools to install.

3. **Batch row crops per page**
   - **How it works**: Concatenate/stack multiple name crops vertically with clear spacing into a single image and run `pytesseract.image_to_string` once per page instead of once per row.
   - **Reasoning**: Reduces `tesseract.exe` launches to ~1 per page without adding new dependencies.
   - **Trade-off**: Requires careful line-to-row alignment/delimiter handling so blank or multi-line OCR results do not shift subsequent students' names.

---

## Manual Review GUI Updates

### 1. Free-Text Manual Name Entry (`"Enter Name as LastName FirstName"`)
- **Proposed change**: Allow operators to manually type a student's name in [`manual_review.py`](../src/attendance_ocr_app/ui/gui/manual_review.py) for any flagged record when the student is not present in the roster dropdown, with an input field displaying the prompt `"ENTER THE NAME EXACTLY AS SEEN"`.
- **Current limitation**: `_show_review_queue` uses a `readonly` `ttk.Combobox` and `confirm()` / `review_flagged_records()` reject any selection not found in `roster`. If a student is missing from the roster (e.g., new enrollee or outdated roster), the operator can only skip the row or pick an incorrect name.
- **Implementation notes & reasoning**:
  - Prefer a dedicated `ttk.Entry` (e.g., toggled by a *"Name not in list — enter manually"* option) rather than making the `Combobox` directly editable (`state="normal"`), so typos while searching the dropdown are not accidentally accepted as off-roster names.
  - Treat `"Enter Name as LastName FirstName"` as placeholder text (cleared on focus and rejected on submit) and strip whitespace before saving.
  - Update existing unit tests that assert `ValueError` for off-roster selections.

### 2. Multi-Name Entry for Handwritten Name Sections
- **Proposed change**: When reviewing a handwritten-name crop (`record.is_handwritten == True`), allow the operator to choose how many names appear in the crop and step through that many name selections (each supporting either the roster dropdown or manual entry).
- **Current limitation**: [`pipeline.py`](../src/attendance_ocr_app/core/pipeline.py) emits a single `AttendanceRecord` (`is_handwritten=True`, `attendance_status="Present"`) for the entire handwritten region at the bottom of a page, so the GUI currently only captures one student name per handwritten section.
- **Implementation notes & reasoning**:
  - Add a count selector (e.g., `ttk.Spinbox` starting at `1`, with `0` / *"No valid names"* supported to dismiss stray-mark false positives) while keeping the handwritten crop image visible throughout the sub-steps.
  - Update the original `AttendanceRecord` for the first name and insert `count - 1` additional `AttendanceRecord` instances into `daily_attendance.records` (inheriting `page_index`, `attendance_status="Present"`, `is_handwritten=True`, `match_flag=RESOLVED_MANUALLY_FLAG`, and `reviewed=True`).
  - Handle `record_index` ordering cleanly for newly inserted handwritten records so Excel export preserves sheet order.

### 3. Attendance Status Review Crop & Popup (Empty / Ambiguous Ink)
- **Proposed change**: Capture an RGB image crop (`attendance_review_crop`) of the attendance cell whenever [`classify_attendance`](../src/attendance_ocr_app/ocr_core/ocr/attendance_classification.py) sees an `'EMPTY CELL'` or falls back to low-saturation RGB comparison (neither red nor blue ink clearly detected), and prompt the operator in [`manual_review.py`](../src/attendance_ocr_app/user_interface/gui/manual_review.py) to confirm `Present` or `Absent`.
- **Current limitation**: When `red_count < 20 and blue_count < 20`, [`classify_attendance`](../src/attendance_ocr_app/ocr_core/ocr/attendance_classification.py) silently defaults to `'Absent'` whenever `(red_mean - blue_mean) > -10` (such as black/dark-gray ink), and `'EMPTY CELL'` rows are never surfaced for visual confirmation even though no student row should be blank.
- **Implementation notes & reasoning**:
  - **Signal ambiguity from classification**: Update [`classify_attendance`](../src/attendance_ocr_app/ocr_core/ocr/attendance_classification.py) to return `(status, needs_attendance_review: bool)` (or an explicit `'AMBIGUOUS'` status) so Stage 1 (`'EMPTY CELL'`) and Stage 3 (neutral/ambiguous ink) trigger manual review instead of silently defaulting to `'Absent'`.
    - Instead, return either:
  A tuple (status, needs_attendance_review: bool)—for example, ("EMPTY CELL", True) in Stage 1 and (suggested_status, True) in Stage 3 whenever neither red nor blue ink is clearly present, or
  A new status literal like 'AMBIGUOUS' / 'NEEDS_REVIEW' (and update the Literal[...] on AttendanceRecord and the validation check in pipeline.py).
  - **Store RGB attendance crop on `AttendanceRecord`**: Add `attendance_review_crop: np.ndarray | None` and `attendance_needs_review: bool = False` to [`AttendanceRecord`](../src/attendance_ocr_app/data_models/attendance_schema.py), include `self.attendance_needs_review` in `needs_review`, and clear `attendance_review_crop = None` in [`batch.py`](../src/attendance_ocr_app/batch.py) and after review.
  - **Capture in `pipeline.py`**: In [`OCRPipeline._process_page`](../src/attendance_ocr_app/ocr_core/pipeline.py), save `attendance_crop_rgb.copy()` in RGB (so ink color remains visible; optionally paired with `name_crop_rgb` for context) whenever `attendance_needs_review` is `True`, and ensure `'EMPTY CELL'` does not short-circuit name matching for flagged attendance rows.
  - **Review UI**: In [`manual_review.py`](../src/attendance_ocr_app/user_interface/gui/manual_review.py), display `attendance_review_crop` via `_encode_preview` alongside **Present** / **Absent** selection controls, updating `record.attendance_status`, clearing `attendance_needs_review`, and dropping `attendance_review_crop`.

---

## Pipeline, Reliability & Output Updates

### 1. Lazy-Render PDF Images
- **Proposed change**: Convert `pdf_to_image` in [`ingestion.py`](../src/attendance_ocr_app/core/ingestion/ingestion.py) from returning a full `list[np.ndarray]` to yielding one rendered page at a time as a generator (`Iterator[np.ndarray]`).
- **Current limitation**: Every page of a PDF is rasterized at 300 DPI upfront (~24 MB per RGB page at 2550×3300), holding all pages in memory simultaneously before page 1 is even processed.
- **Implementation notes & reasoning**:
  - Use `with fitz.open(pdf_path) as pdf_document:` and yield each page's RGB array inside the loop so peak memory stays bounded to one page at a time.
  - Pairs naturally with per-page error handling so remaining pages are not wasted if an earlier failure aborts a PDF, and requires only iterating over the result (as [`pipeline.py`](../src/attendance_ocr_app/core/pipeline.py) already does with `enumerate(image_list)`).

### 2. Prevent One Bad Page From Crashing the App
- **Proposed change**: Catch per-page and per-PDF failures in [`pipeline.py`](../src/attendance_ocr_app/core/pipeline.py), [`batch.py`](../src/attendance_ocr_app/batch.py), and [`desktop.py`](../src/attendance_ocr_app/desktop.py) so one bad page or corrupt PDF does not abort the entire run.
- **Current limitation**: Any `TableDetectionError`, `ValueError` (such as a failed date parse in `detect_sheet_date`), or OpenCV/PyMuPDF error aborts the entire PDF and folder batch, losing already-processed pages and skipping Excel export.
- **Implementation notes & reasoning**:
  - Wrap per-page processing in `OCRPipeline.run` and per-PDF calls in `process_pdf_folder` with `try ... except Exception`, recording `(pdf_path, page_index, error)` in a `failed_pages` / `errors` list rather than failing silently.
  - Surface skipped pages/PDFs clearly at the end of the run (console summary, optional `"Errors"` sheet, or a warning dialog in `desktop.py`).
  - Handle `sheet_date is None` (e.g., if page 1 fails) cleanly in [`excel.py`](../src/attendance_ocr_app/io/output/excel.py) so `attendance["Date"].isna().any()` does not crash export for otherwise valid pages/PDFs.

### 3. Move PDFs After Processing
- **Proposed change**: Move processed PDFs out of the input folder (e.g., into a `processed/` subfolder) once a run finishes, preventing duplicate reprocessing on subsequent runs.
- **Current limitation**: Processed PDFs remain in the input folder alongside new scans.
- **Implementation notes & reasoning**:
  - Move PDFs **only after** `export_attendance(...)` succeeds so a cancelled manual review or failed export never removes unexported PDFs from the input queue.
  - Only move PDFs that completed without page errors (or route failed/partial PDFs to a separate `failed/` folder) and handle filename collisions in the destination folder (e.g., appending a timestamp).
  - Compute `source_pdf_display_path` from the **destination** path (or update it when moving) so `"Source PDF Path"` hyperlinks in the exported Excel workbook remain valid.

### 4. Dual Excel Outputs (Data Entry + Auditing)
- **Proposed change**: Produce two Excel workbooks per run: the existing per-date-sheet workbook for data entry, plus a second workbook containing all dates concatenated into a single worksheet for auditing.
- **Current limitation**: [`export_attendance`](../src/attendance_ocr_app/io/output/excel.py) only writes one workbook grouped into separate `MM-DD-YYYY` sheets.
- **Implementation notes & reasoning**:
  - Extract the DataFrame assembly, column renaming, and date normalization into a shared helper (e.g., `_build_attendance_dataframe`) so both workbooks stay 100% consistent.
  - Keep `export_attendance` writing the per-date workbook and add a second audit export (e.g., `*_audit.xlsx` via [`paths.py`](../src/attendance_ocr_app/io/output/paths.py)) that writes the full DataFrame sorted by `Date` into a single worksheet (e.g., `"All Dates"`), reusing `MM/DD/YYYY` number formatting, `format_attendance_worksheet`, and `_merge_source_pdf_paths`.

---

## Packaging & OCR Engine Migration

### Swap Tesseract (`pytesseract`) for RapidOCR for Single-EXE Deployment
- **Proposed change**: Replace `pytesseract` + `tesseract.exe` with `rapidocr-onnxruntime` (or `rapidocr` + `onnxruntime`) so the application can be packaged with PyInstaller into a single standalone `.exe` without requiring a separate Tesseract installation on workstations.
- **Current limitation**: [`ocr.py`](../src/attendance_ocr_app/core/ocr/ocr.py) and [`rotate.py`](../src/attendance_ocr_app/core/processing/rotate.py) require `tesseract.exe` and `tessdata/` to be installed on each workstation and discoverable via `PATH` or `TESSERACT_CMD`.
- **Benefits & reasoning**:
  - **Self-contained single-EXE**: RapidOCR is pure Python + ONNX Runtime with `.onnx` models packaged inside the library, which PyInstaller can bundle directly (e.g., `--collect-data rapidocr_onnxruntime`) with zero external installs and 100% offline execution.
  - **Eliminates subprocess overhead**: Keeping a single `RapidOCR()` instance loaded in memory removes the ~55–65 `tesseract.exe` subprocess launches per 2-page PDF, addressing both deployment and the ~14s runtime bottleneck.
  - **Small integration surface**: Active OCR calls route through `tesseract_ocr` in [`ocr.py`](../src/attendance_ocr_app/core/ocr/ocr.py) (used by [`pipeline.py`](../src/attendance_ocr_app/core/pipeline.py), [`detect_date.py`](../src/attendance_ocr_app/core/processing/detect_date.py), and `detect_handwritten_names`); [`rotate.py`](../src/attendance_ocr_app/core/processing/rotate.py) (`image_to_osd`) would also need to be removed or migrated to drop `pytesseract` completely.
- **Trade-offs & validation checklist**:
  - **Preprocessing**: `preprocess_for_ocr` (hard binary threshold + 2×2 dilation) was tuned for Tesseract on `'Ink Free'`; RapidOCR typically performs better on raw grayscale/RGB crops, so both should be benchmarked on real and synthetic scans.
  - **Date & handwritten crops**: Verify `/` and `:` accuracy in `detect_sheet_date`, sort/join RapidOCR's `(box, text, confidence)` detections into a single name string, and check that empty handwritten sections do not trigger false positives.
  - **EXE size & Python version**: `onnxruntime` + RapidOCR models add ~50–80 MB to a `--onefile` EXE; verify `onnxruntime` Windows wheel availability for the target Python version (the current `venv` uses Python 3.14.5).

---

## Dynamic Roster Selection

### Replace Hardcoded Roster Paths & Folder-Name-Only Lookup
- **Proposed change**: Replace the hardcoded `SYNTHETIC_ROSTER_PATH` / `ROSTER_DB_PATH` assumptions and strict folder-name-only lookup with dynamic roster discovery and selection across [`roster.py`](../src/attendance_ocr_app/io/input/roster.py) and [`desktop.py`](../src/attendance_ocr_app/desktop.py).
- **Current limitations**:
  - `SYNTHETIC_ROSTER_PATH` in [`roster.py`](../src/attendance_ocr_app/io/input/roster.py) requires editing source code to switch between the database and a `.txt` roster.
  - [`desktop.py`](../src/attendance_ocr_app/desktop.py) calls `build_roster(group_name=folder_path.name)` with no UI to select a different database group or browse for a `.txt` file (unlike [`batch.py`](../src/attendance_ocr_app/batch.py), which already accepts `--roster`).
  - `ROSTER_DB_PATH` is hardcoded relative to `_package_root`, which resolves inside PyInstaller's temporary `_MEIPASS` directory in a `--onefile` `.exe` instead of next to the executable.
- **Implementation notes & reasoning**:
  - **Live group discovery**: Add `list_roster_groups()` in [`roster.py`](../src/attendance_ocr_app/io/input/roster.py) (`SELECT roster_name FROM rosters ORDER BY roster_name`) so the UI never hardcodes group names.
  - **Desktop fast-path + fallback dialog**: Keep auto-matching `folder_path.name` when it matches a known database group; when it does not (e.g., `SONYC1-Synthetic` or a custom folder), prompt with a Tkinter dialog to either pick a database group from the live dropdown or browse for a `.txt` roster file (pre-filling `*roster*.txt` if present in `folder_path`).
  - **Env overrides & PyInstaller-safe DB path**: Support `ROSTER_PATH` / `ROSTER_DB_PATH` via `.env` or environment variables for dev/testing, and resolve the default SQLite path relative to `Path(sys.executable).parent` when `getattr(sys, "frozen", False)` is true.

---

## Reporting & Logging

### 1. Application Logging (`logging_config.py`)
- **Proposed change**: Configure structured Python `logging` in [`logging_config.py`](../src/attendance_ocr_app/utilities/logging_config.py) and replace raw `print(...)` calls across [`pipeline.py`](../src/attendance_ocr_app/ocr_core/pipeline.py), [`batch.py`](../src/attendance_ocr_app/batch.py), and [`desktop.py`](../src/attendance_ocr_app/desktop.py).
- **Current limitation**: [`logging_config.py`](../src/attendance_ocr_app/utilities/logging_config.py) is an empty placeholder, normal runs emit noisy geometry debug `print()`s (`Original Horizontal Lines`, `Page Header Height`), and exceptions have no persistent log file or stack trace on operator workstations.
- **Implementation notes & reasoning**:
  - **Dual handlers**: Use a console handler (`INFO` by default, `DEBUG` with `--verbose`) for clean progress output and a `RotatingFileHandler` (`logs/attendance_ocr.log`) capturing `DEBUG`/`INFO` messages and full `logger.exception(...)` tracebacks.
  - **Structured context**: Format log lines with `%(asctime)s | %(levelname)-8s | %(name)s | %(message)s` and consistent `[pdf_name | page N]` context for tracing per-page errors and DB/roster fallbacks.
  - **Conditional debug crops**: Replace commented-out `cv2.imwrite(...)` statements in [`pipeline.py`](../src/attendance_ocr_app/ocr_core/pipeline.py) with `logs/debug/` image dumps gated behind `--debug` / `DEBUG` logging when a page raises `TableDetectionError` or `ValueError`.

### 2. Run Reporting (`reporting.py`)
- **Proposed change**: Implement `generate_run_report(attendance_batch, elapsed_seconds)` in [`reporting.py`](../src/attendance_ocr_app/utilities/reporting.py) to compute and surface per-run OCR quality, attendance, and reliability metrics.
- **Current limitation**: [`reporting.py`](../src/attendance_ocr_app/utilities/reporting.py) is an empty placeholder; runs only print total row count and execution time with no visibility into auto-match rates or flagged/error breakdowns.
- **Implementation notes & reasoning**:
  - **Metrics**: Total PDFs/pages processed, total runtime and average seconds per PDF, `Present` / `Absent` / `EMPTY CELL` counts, `match_flag` breakdown (`Strong Match`, `Low Match - Needs Review`, `NoMatchFoundError`, `OCRExtractionError`, `NEED-MANUAL-ENTRY`, `RESOLVED-MANUALLY`), average `match_score`, and skipped page/PDF count from `attendance_batch.errors`.
  - **Surfaces**: Print the summary at the end of [`desktop.py`](../src/attendance_ocr_app/desktop.py) and [`batch.py`](../src/attendance_ocr_app/batch.py), optionally write a `"Summary"` sheet in the auditing workbook ([`excel_exporter.py`](../src/attendance_ocr_app/input_output/exporters/excel_exporter.py)), and optionally append to `logs/run_history.jsonl` to track OCR accuracy over time.

---

## Database Sync & Enrollment Status

### 1. Enrollment Status (`is_active`) & Hash-Based Crosswalk Sync
- **Proposed change**: Track active vs. inactive enrollment on `students` (`is_active`) and store a SHA-256 hash of the last imported crosswalk workbook in `sync_metadata` so startup/scheduled syncs only re-import when the Excel file actually changes.
- **Current status**: Imports mark removed students inactive, and desktop and database-backed batch startup check the configured crosswalk hash before loading a roster.
- **Implementation notes & reasoning**:
  - **Preserve historical UUIDs**: Add `is_active` (`INTEGER` in SQLite, `BOOLEAN` in PostgreSQL, defaulting to active) instead of `DELETE`-ing removed students, so historical `student_uuid` references stay intact.
  - **Filter in `build_roster`**: Query only `is_active` students in [`roster_loader.py`](../src/attendance_ocr_app/input_output/loaders/roster_loader.py) so dropped students no longer appear in OCR matching or manual review dropdowns.
  - **Hash-based sync (`sync_metadata`)**: Compute the SHA-256 hash of the crosswalk `.xlsx` and skip importing when it matches `sync_metadata['crosswalk_sha256']`. Best run on startup for single-user SQLite setups, or by an admin/scheduled task/folder watcher for shared multi-user PostgreSQL deployments.

### 2. Check for Crosswalk Changes Before Loading a Roster
- **Implemented**: Desktop startup and database-backed batch runs check the workbook configured by `CROSSWALK_PATH` once before loading a roster. Changes made after startup are picked up on the next run; direct SQL queries and text rosters do not trigger a check.
- **Safety**: Missing or invalid workbooks and failed syncs stop the run. The workbook must be a complete roster because absent students are marked inactive. PostgreSQL records its own hash only after its student sync succeeds, allowing failed or newly configured PostgreSQL syncs to be retried.

---

## Desktop Progress Interface

### Stage-Based Progress Window (`progress_window.py`)
- **Proposed change**: Replace the disconnected `tk.Tk()` popups in [`desktop.py`](../src/attendance_ocr_app/desktop.py) with a single persistent stage-based progress wizard (`src/attendance_ocr_app/user_interface/gui/progress_window.py`) that shows the current stage (`1. Setup` → `2. OCR Processing` → `3. Manual Review` → `4. Export & Summary`) and waits for the operator to click **Next** before advancing to the next stage.
- **Current limitation**: [`desktop.py`](../src/attendance_ocr_app/desktop.py) creates and destroys separate `tk.Tk()` windows for folder picking, manual review, and error warnings, while OCR runs synchronously on the main thread with no GUI progress bar or explicit stage transitions.
- **Implementation notes & reasoning**:
  - **Single persistent window**: Show a top stage stepper (`✓` completed, highlighted current, muted pending), a middle stage body (`ttk.Progressbar`, current PDF/page status, and optional live log viewer connected to [`logging_config.py`](../src/attendance_ocr_app/utilities/logging_config.py)), and bottom **Next** / **Cancel** buttons.
  - **Non-blocking OCR via `threading` + `queue.Queue`**: Run [`OCRPipeline.run`](../src/attendance_ocr_app/ocr_core/pipeline.py) on a daemon worker thread and push progress events via an optional `progress_callback` into a `queue.Queue`, polled on the Tk main thread with `root.after(100, ...)`.
  - **User-gated transitions**: Keep **Next** disabled while an automated stage (OCR or Excel export) is running; once complete, display a `"Ready — click Next to continue"` status and enable **Next** so the operator controls when the next stage begins.
  - **Headless decoupling**: Keep `tkinter` out of [`pipeline.py`](../src/attendance_ocr_app/ocr_core/pipeline.py) and [`batch.py`](../src/attendance_ocr_app/batch.py) by having `process_pdf_folder` accept an optional `progress_callback`, allowing [`batch.py`](../src/attendance_ocr_app/batch.py) to remain headless while [`desktop.py`](../src/attendance_ocr_app/desktop.py) drives the progress UI.




