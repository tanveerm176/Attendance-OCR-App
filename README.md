# Attendance OCR App

The Attendance OCR App processes scanned attendance-sheet PDFs, extracts student names and sign-in status, compares extracted names with a roster, and exports results to Excel. Rows that need human attention can be reviewed in a Tkinter window that displays the name crop and lets the operator select a roster name.

The application's high-level workflow is shown below. The OCR-specific steps are documented in [OCR Data Flow](docs/architecture/OCR_DATA_FLOW.md).

![SONYC Audit Application Flowchart v3](docs/workflows/SONYC_Audit_Flowchart_v5_postgresql.jpeg)

## What the app does

- Streams PDF pages lazily one at a time, deskews scans up to `±10°`, immediately rejects pages skewed beyond `±10°` (`SkewTooLargeError`) for rescanning, and isolates per-page / per-PDF failures so one bad page does not abort the run.
- Detects and crops the attendance table and sheet date.
- Uses Tesseract OCR (parallelized per row via `ThreadPoolExecutor`) to read student names.
- Classifies sign-in cells as `Present`, `Absent`, or `EMPTY CELL`, flagging empty or ambiguous/neutral-ink cells for confirmation.
- Fuzzy-matches OCR names to active students (`is_active`) in the configured roster and flags uncertain results.
- Guides desktop operators through a 4-stage progress wizard (`Setup` → `OCR` → `Manual Review` → `Export & Summary`), supporting roster selection, free-text off-roster entry, multi-name handwritten entry, and attendance status confirmation.
- Exports dual Excel workbooks (a date-grouped data-entry workbook and a single-sheet auditing workbook, plus an `Errors` tab when any items were skipped).

The app assists with transcription; review the output before using it as an authoritative attendance record.

## Requirements

- Windows
- Python 3.10 or newer
- Tesseract OCR installed separately from Python packages
- A local SQLite roster database at `data/student_roster.sqlite` by default;
  PostgreSQL can be selected with `DATABASE_URL`
- Scanned attendance sheets in PDF format, separated into group folders such
  as `data/attendance_scans/SONYC1` and `data/attendance_scans/SONYC2`

The database contains DYCD IDs and names alongside internal sign-in-sheet
names. OCR matching and manual review use only the internal names.

## Setup

From the repository root, create and activate a virtual environment, then install the project and its test dependency:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Install Tesseract OCR for Windows and make sure `tesseract.exe` is available on `PATH`. If it is not on `PATH`, copy [`.env.example`](.env.example) to `.env` and set `TESSERACT_CMD` to the full path to `tesseract.exe`, for example:

```text
TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe
```

The application loads `.env` at startup. Do not commit machine-specific `.env` settings.

Set `CROSSWALK_PATH` in `.env` to the complete, authoritative crosswalk workbook
before starting a database-backed desktop or batch run. Relative paths resolve
from the application root. The app checks the workbook once per run and imports
it when its hash differs from the SQLite or configured PostgreSQL metadata.
Students missing from the workbook are marked inactive, so do not point this
setting at a partial roster. A missing or invalid workbook or a failed sync
stops the run before the roster is loaded. Changes made after startup are picked
up on the next run. Explicit text-roster runs bypass this check.

To initialize the local student database, place the authorized crosswalk
workbook at `data/DYCD_OCR_Crosswalk.xlsx`, then run these commands from the
repository root:

```powershell
python scripts/init_student_db.py
python scripts/import_student_crosswalk.py
```

SQLite is used unless `DATABASE_URL` is set. To use local PostgreSQL instead,
create an empty database (for example, `attendance_roster`) in pgAdmin, copy
`.env.example` to `.env`, and set a connection URL for that database:

```text
DATABASE_URL=postgresql://postgres:YOUR_PASSWORD@localhost:5432/attendance_roster
```

Replace `YOUR_PASSWORD` with the password you set during PostgreSQL
installation. URL-encode special characters in the password. Keep `.env`
private; it is ignored by Git. With the URL configured, run the same
initialization and crosswalk import commands above. The crosswalk is imported into SQLite first, which remains the source of student UUIDs, and then those rows are synchronized to PostgreSQL. Students removed from subsequent crosswalk imports are marked inactive (`is_active = 0` / `FALSE`) without deleting their UUIDs, and `build_roster()` queries only active students. If PostgreSQL is unavailable during synchronization, fix the connection and rerun the import; it safely retries without changing UUIDs. Roster reads use PostgreSQL while `DATABASE_URL` is configured, or SQLite (`ROSTER_DB_PATH` if set in `.env`, otherwise `data/student_roster.sqlite`) when `DATABASE_URL` is unset. Connection errors are reported rather than silently switching backends.

The database, crosswalk workbook, and attendance scans are local data and are
excluded from Git.

## Run the app

From the repository root:

```powershell
python main.py
```

Optional desktop flags:
- `--no-export` — Run the full desktop wizard (folder selection, OCR, and manual review) without writing Excel workbooks.
- `--workers N` — Set the number of `ThreadPoolExecutor` worker threads for row OCR (`1` = sequential; defaults to `min(4, cpu_count)`).
- `-v` / `--verbose` — Enable `DEBUG`-level console logging.

`main.py` opens the **4-stage Desktop Progress Wizard** (`1. Setup` → `2. OCR Processing` → `3. Manual Review` → `4. Export & Summary`), waiting for you to click **Next  ▶** between stages:

1. **Setup:** Click **Select Folder...** to choose one group's folder containing PDFs (such as `data/attendance_scans/SONYC1`). The folder name selects the matching database roster, and empty/PDF-less folders prompt you to retry or cancel.
2. **OCR Processing:** Processes PDFs in case-insensitive filename order on a background thread with an animated spinner, progress bar, and live pipeline-stage Activity Log.
3. **Manual Review:** Opens modal review windows for any sheets with flagged names, handwritten sections, or unclear attendance cells.
4. **Export & Summary:** Writes both Excel workbooks (unless `--no-export` is set), logs the run summary, appends metrics to `logs/run_history.jsonl`, and displays any skipped-page warnings.

### Headless batch processing

For Docker or other headless environments, run the batch entry point instead of `main.py`. It processes PDFs without opening Tkinter and leaves uncertain names flagged for correction in Excel:

```powershell
attendance-ocr-batch `
  --input-dir .\data\attendance_scans\SONYC1
```

Optional flags:
- `--roster <path>` — Use a plain text roster file instead of the database.
- `--source-path-root <prefix>` — Rewrite `Source PDF Path` hyperlinks to a host-side path (useful in Docker).
- `--no-export` — Run OCR and log the run summary without writing Excel workbooks.
- `--workers N` — Set the number of row-OCR worker threads (`1` = sequential).
- `-v` / `--verbose` — Enable `DEBUG`-level console logging.

Each date worksheet ends with a `Source PDF Path` column containing a clickable PDF filename; the hyperlink cell is merged across rows from the same source PDF.

**Note: The headless CLI is temporary and to be replaced by a local web application in a future planned update**

### Build and run with Docker

GitHub Actions builds and smoke-tests the Docker image on pushes to `main`, pull requests targeting `main`, and manual workflow runs. The workflow does not publish the image.

To run it locally on a machine with Docker installed, build the image from the repository root:

```sh
docker build -t attendance-ocr:local .
```

Mount the PDFs, text-roster override, and project output directory when
starting the container. Roster and attendance files are intentionally excluded
from the image:

```sh
docker run --rm \
  --mount type=bind,source=/path/to/pdfs,target=/data/input,readonly \
  --mount type=bind,source=/path/to/roster.txt,target=/data/roster.txt,readonly \
  --mount type=bind,source=/path/to/excel_output,target=/app/excel_output \
  attendance-ocr:local \
  --input-dir /data/input \
  --roster /data/roster.txt \
  --source-path-root /path/to/pdfs
```

In the review window:

- Inspect the displayed name crop, OCR text, current flag, and match score.
- Choose a name from the roster dropdown, or check **Name not in list — enter manually (LastName FirstName)** to type an off-roster name (placeholder `"ENTER THE NAME EXACTLY AS SEEN"` is rejected on submit).
- For handwritten-name sections, first select how many names appear (`0`–`20`, where `0` dismisses stray-mark false positives) and click **Next**, then enter each name while keeping the crop visible.
- For empty or ambiguous/non-red-or-blue ink attendance cells, inspect the RGB attendance crop and select **Present** or **Absent**.
- Select **Skip** to leave the record's existing values and unresolved flag unchanged, or close the window to leave remaining records unresolved.

Confirmed choices receive the flag `Resolved - Manual Review`.

## Output, Logging & Reporting

The app creates an `excel_output` directory at the repository root and writes two timestamped workbooks per run:

- **Data Entry workbook** (`excel_output/data_entry/<folder>_YYYY-MM-DD_HH-MMAM/PM.xlsx`): One worksheet per detected attendance date (`MM-DD-YYYY`, or `Unknown Date` if date detection failed on a sheet).
- **Data Auditing workbook** (`excel_output/data_auditing/<folder>_YYYY-MM-DD_HH-MMAM/PM_audit.xlsx`): All dates concatenated and sorted into a single `All Dates` worksheet.

If any pages or PDFs were skipped due to errors, both workbooks also include an `Errors` worksheet listing the source PDF, page number (or `Entire PDF`), and error message.

The exported attendance columns are:

| Column            | Meaning                                                 |
| ----------------- | ------------------------------------------------------- |
| Date              | Attendance-sheet date                                   |
| OCR Raw           | Name text returned by OCR, or a handwritten-name marker |
| Attendance Status | `Present`, `Absent`, or `EMPTY CELL`              |
| OCR Cleaned       | OCR name after punctuation/digit cleanup                |
| Matched Name      | Best roster match or operator-confirmed selection       |
| Matched Score     | Fuzzy-match score                                       |
| Flag              | Match/review status                                     |

Image crops are temporary in-memory data used by the review interface. They are removed before results are combined and exported.

Logs and run metrics are written under `logs/`:
- `logs/attendance_ocr.log` — Rotating log file capturing `DEBUG`+ diagnostics and full exception tracebacks.
- `logs/debug/` — Failed-page RGB crops saved when `-v` / `--verbose` (`DEBUG`) logging is active.
- `logs/run_history.jsonl` — Append-only JSONL history of `RunReport` metrics (row counts, auto-match rate, timing, errors, and `completed`/`cancelled` status).

## Configuration

| Setting                   | Default                         | Description                                                    |
| ------------------------- | ------------------------------- | -------------------------------------------------------------- |
| `DPI`                     | `300`                           | PDF render resolution, read from the environment               |
| `TESSERACT_CMD`           | unset                           | Optional full path to the Tesseract executable                 |
| `DATABASE_URL`            | unset                           | PostgreSQL connection URL (selects PostgreSQL over SQLite)     |
| `ROSTER_DB_PATH`          | `data/student_roster.sqlite`    | Optional SQLite roster DB path override (`.env` / env var)     |
| `CROSSWALK_PATH`          | unset                           | Required complete workbook path for database-backed startup sync |
| `ocr_workers`             | `1` (`min(4, cpu_count)` in CLI/desktop) | Row-OCR `ThreadPoolExecutor` worker count             |
| `fuzzy_match_threshold`   | `80`                            | Scores below this are marked `Low Match - Needs Review`        |
| `low_match_floor`         | `30`                            | Scores below this are treated as no match                      |
| `max_skew_angle`          | `10.0`                          | Maximum scan skew (degrees) before a page is immediately rejected |

The matching thresholds are defined on [`PipelineConfig`](src/attendance_ocr_app/ocr_core/config.py).

## OCR data flow

The extraction and per-record handoff are described in [OCR Data Flow](docs/architecture/OCR_DATA_FLOW.md). This covers PDF rendering, page/table processing, name OCR, attendance classification, roster reconciliation, crop-based manual review, and export handoff.

## Tests

Run the suite from the repository root:

```powershell
python -m pytest
```

Tests are organized under `tests/unit/` and `tests/integration/`, with shared
assets in `tests/fixtures/sample_data/`. `tests/e2e/` is reserved for future
end-to-end tests. Pytest discovers the suite via `pyproject.toml`.

Some older tests rely on sample image/PDF assets and fixtures; check the test output for environment-specific missing-resource failures.

## Project layout

| Path                        | Purpose                                                                                       |
| --------------------------- | --------------------------------------------------------------------------------------------- |
| `main.py`                 | Compatibility launcher for the desktop application                                            |
| `src/attendance_ocr_app/` | Desktop and batch entry points, OCR pipeline, data models, I/O, logging/reporting, and UI     |
| `scripts/`                | Database init/crosswalk import scripts and UI demo scripts (`demo_manual_review.py`, `demo_progress_window.py`) |
| `data/`                   | Local SQLite roster database(s), crosswalk workbook, and attendance scans                     |
| `excel_output/`           | Generated `data_entry/` and `data_auditing/` Excel workbooks                                  |
| `logs/`                   | Rotating application logs (`attendance_ocr.log`), debug crops, and `run_history.jsonl`        |
| `docs/`                   | [Documentation index](docs/INDEX.md), workflows, architecture, and `UPDATES.md`               |
| `tests/`                  | Automated unit and integration tests                                                          |
| `AGENTS.md` / `CONTEXT.md`| Repository conventions, commands, and architecture context                                    |

The former `ocr_pipeline` and `io_utils` import paths and
`python -m ocr_pipeline.batch_cli` are no longer supported. Use `attendance_ocr_app` imports and the
`attendance-ocr-batch` command instead.
