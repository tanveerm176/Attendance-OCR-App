# Student Roster Database Implementation Plan

## Problem and approach

The OCR workflow currently loads a text roster, while student reconciliation
needs to associate the internal sign-in-sheet name with DYCD Connect identity
fields and a group. Implement a local SQLite database as the student roster
source and preserve the existing OCR matching and review behavior apart from
selecting the appropriate group. The implementation now supports both SQLite and PostgreSQL.

## Decisions and constraints

- Use SQLite at `data/student_roster.sqlite` by default. When `DATABASE_URL` is
  configured, use PostgreSQL instead. The repository already ignores `data/`
  and `.env`, so local database files and connection credentials are not
  committed.
- Use Python's built-in `sqlite3` module for SQLite and psycopg for PostgreSQL;
  use the existing Excel support to import a workbook with one student per row
  and columns for DYCD ID, DYCD Name, Internal Roster Name, and Group.
- Store roster groups in a `rosters` table and reference them from `students`
  using a foreign key. Seed the known groups, SONYC1 and SONYC2, during
  initialization.
- Give each student a generated UUID primary key stored as text. Store DYCD ID
  as text in a separate, mutable column, not as the primary key. Preserve the
  student's UUID when an import updates the row, and do not retain DYCD ID
  history in this first version.
- Use `(roster_id, internal_roster_name)` to identify a student during import
  and group-filtered roster lookup. Validate duplicate/blank key values and
  import atomically so an invalid workbook does not partially update the
  database.
- Infer the group from the selected input folder name in both the CLI and
  desktop workflow. Keep the existing explicit text-roster CLI override
  available.
- Write desktop and batch Excel workbooks to one repository-root output
  directory at `excel_output/`, using timestamped filenames.
  The batch CLI does not accept a separate output-path override.
- The OCR and manual-review roster contains only internal sign-in-sheet names;
  DYCD fields stay out of those UI and export paths.

## Todos

1. Implement the SQLite schema, local database path, and validated/idempotent
   Excel crosswalk importer.
2. Add group-filtered database roster lookup and keep the explicit text-roster
   override working.
3. Infer the roster group from the selected input folder in both the CLI and
   desktop workflow, then pass it to the roster lookup.
4. Add focused tests and update directly related documentation; verify both
   import behavior and the unchanged OCR/manual-review name flow.

## Notes

- Map the workbook's Group column to a row in `rosters`; the student table
  stores the roster foreign key rather than repeating the group name.
- The scan folders are already separated and named `SONYC1` and `SONYC2`, so
  processing the group folder removes the need for a separate group prompt.
- Tests should use temporary databases and synthetic workbooks, not real
  student records.
- `data/` is already ignored by Git. Confirm this remains true for the new
  default database path.
