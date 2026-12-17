# Attendance OCR App

The Attendance OCR App processes scanned attendance-sheet PDFs, extracts student names and sign-in status, compares extracted names with a roster, and exports results to Excel. Rows that need human attention can be reviewed in a Tkinter window that displays the name crop and lets the operator select a roster name.

The application's high-level workflow is shown below. The OCR-specific steps are documented in [OCR Data Flow](docs/architecture/OCR_DATA_FLOW.md).

![SONYC Audit Application Flowchart v3](docs/workflows/SONYC_Audit_Flowchart_v5_postgresql.jpeg)

## What the app does

- Renders every page in each selected PDF to an image.
- Detects and crops the attendance table.
- Uses Tesseract OCR to read names.
- Classifies sign-in cells as `Present`, `Absent`, or `EMPTY CELL`.
- Fuzzy-matches OCR names to the configured roster and flags uncertain results.
- Opens a manual review window for flagged names. The operator can select a roster name or skip a row.
- Exports the resulting records to a date-grouped Excel workbook.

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
initialization and crosswalk import commands above. Initialization prepares
both SQLite and PostgreSQL. The crosswalk is imported into SQLite first, which
remains the source of student UUIDs, and then those rows are synchronized to
PostgreSQL. If PostgreSQL is unavailable during synchronization, fix the
connection and rerun the import; it safely retries without changing UUIDs.
Roster reads use PostgreSQL while `DATABASE_URL` is configured. Connection
errors are reported rather than silently switching backends.

The database, crosswalk workbook, and attendance scans are local data and are
excluded from Git.

## Run the app

From the repository root:

```powershell
python main.py
```

When prompted, choose one group's folder containing PDFs, such as
`data/attendance_scans/SONYC1`. The folder name selects the matching database
roster, so choose the `SONYC1` or `SONYC2` folder rather than their parent.
The app processes PDF files in case-insensitive filename order. For each PDF,
it runs OCR and reconciliation, then opens the visual review window if records
need review. Review is per PDF, before the app moves on to the next PDF.
Generated workbooks from both desktop and batch runs are placed in the
repository-root `excel_output/` folder. Filenames include the group, date, and
time so repeated runs do not overwrite earlier workbooks.

### Headless batch processing

For Docker or other headless environments, run the batch entry point instead of `main.py`. It processes PDFs without opening Tkinter and leaves uncertain names flagged for correction in Excel:

```powershell
attendance-ocr-batch `
  --input-dir .\data\attendance_scans\SONYC1
```

The folder name selects the roster group. Pass `--roster` to use a text roster
file instead of the database. The generated workbook is saved to
`excel_output/` with a group, date, and time in its filename.
Each date worksheet ends with a `Source PDF Path` column containing a clickable
PDF filename; the hyperlink cell is merged across rows from the same source
PDF. When running in Docker, `--source-path-root` can point the hyperlink at the
corresponding host-side input directory, for example
`--source-path-root "C:\Attendance\Input"`.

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
- Choose a name from the roster and select **Use selected name** to resolve the record.
- Select **Skip** to leave the record's existing name and unresolved flag unchanged.
- Closing the window leaves any not-yet-reviewed records unresolved.

Confirmed choices receive the flag `Resolved - Manual Review`.

## Output

The app creates an `output` directory relative to the current working directory and writes a workbook named after the selected folder and run date, for example:

```text
output/Attendance Batch_10-20-2026.xlsx
```

The workbook has one worksheet per detected attendance date, named `MM-DD-YYYY`. The exported columns are:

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

## Configuration

| Setting                   | Default | Description                                               |
| ------------------------- | ------- | --------------------------------------------------------- |
| `DPI`                   | `300` | PDF render resolution, read from the environment          |
| `TESSERACT_CMD`         | unset   | Optional full path to the Tesseract executable            |
| `fuzzy_match_threshold` | `80`  | Scores below this are marked `Low Match - Needs Review` |
| `low_match_floor`       | `30`  | Scores below this are treated as no match                 |

The matching thresholds are defined on [`PipelineConfig`](src/attendance_ocr_app/core/config.py).

## OCR data flow

The extraction and per-record handoff are described in [OCR Data Flow](docs/architecture/OCR_DATA_FLOW.md). This covers PDF rendering, page/table processing, name OCR, attendance classification, roster reconciliation, crop-based manual review, and export handoff.

## Tests

Run the suite from the repository root:

```powershell
python -m pytest
```

Tests are organized under `tests/unit/` and `tests/integration/`, with shared
assets in `tests/fixtures/sample_data/`. `tests/e2e/` is reserved for future
end-to-end tests. Pytest discovers the suite via `pyproject.toml`; the
alternative configuration can be selected with `python -m pytest -c config/pytest.ini`.

Some older tests rely on sample image/PDF assets and fixtures; check the test output for environment-specific missing-resource failures.

## Project layout

| Path                        | Purpose                                                                                       |
| --------------------------- | --------------------------------------------------------------------------------------------- |
| `main.py`                 | Compatibility launcher for the desktop application                                            |
| `src/attendance_ocr_app/` | Desktop and batch entry points, OCR pipeline, data models, I/O, and review UI                 |
| `data/`                   | Local SQLite roster database, crosswalk workbook, and attendance scans                        |
| `docs/`                   | [Documentation index](docs/INDEX.md), workflows, architecture, and planning notes (Historical) |
| `tests/`                  | Automated tests                                                                               |

The former `ocr_pipeline` and `io_utils` import paths and
`python -m ocr_pipeline.batch_cli` are no longer supported. Use `attendance_ocr_app` imports and the
`attendance-ocr-batch` command instead.
