# SQLite and PostgreSQL roster synchronization plan

## Problem and approach

The application currently stores student roster data in SQLite. Add local
PostgreSQL support while retaining SQLite, and keep each student's UUID
identical in both databases. SQLite remains the UUID authority. The Excel
crosswalk is applied to SQLite first; its rows and UUIDs are then synchronized
to PostgreSQL. OCR continues to use group-filtered internal roster names only.

## Decisions and constraints

- Support both backends. SQLite remains the default; setting `DATABASE_URL`
  selects PostgreSQL for roster reads and enables synchronization to it.
- SQLite is the master for UUID assignment. Do not generate IDs independently
  in PostgreSQL or add a UUID column to the crosswalk.
- During crosswalk import, apply the workbook to SQLite first so existing UUIDs
  are retained and new UUIDs are generated only there. Then upsert the
  authoritative SQLite student rows into PostgreSQL with the same UUIDs.
- When PostgreSQL is configured, initialization must prepare both the local
  SQLite master and PostgreSQL schema. The one-time sync transfers current
  SQLite UUIDs; subsequent imports keep both databases aligned.
- Treat the synchronization as retryable, not as one distributed atomic
  transaction: SQLite may commit before a PostgreSQL failure, and rerunning
  the import must safely finish the sync without changing UUIDs.
- PostgreSQL is intended to run locally. Use the existing environment-file
  conventions for connection configuration and never place credentials in
  tracked files.
- Preserve the current schema semantics: roster groups, UUID student primary
  keys, and uniqueness by group plus internal roster name. Re-imports update
  mutable DYCD fields without changing existing UUIDs.
- Keep the text-file roster override and existing OCR/manual-review behavior.
- If PostgreSQL is explicitly configured but unavailable or misconfigured,
  surface the connection error; do not silently fall back to SQLite.

## Todos

1. Extend database helpers to open SQLite explicitly as the UUID master even
   when `DATABASE_URL` selects PostgreSQL for application reads.
2. Update initialization and crosswalk import to initialize both databases and
   synchronize SQLite-authoritative UUIDs to PostgreSQL idempotently.
3. Keep roster lookup on the selected backend and preserve the text-roster
   override and existing OCR behavior.
4. Add tests for UUID parity, repeated synchronization, failure-and-retry
   behavior, and backend selection; document the SQLite-master workflow and
   verify the full test suite.

## Notes

- Existing setup and import scripts are `scripts/init_student_db.py` and
  `scripts/import_student_crosswalk.py`; prefer extending them over adding
  parallel setup commands.
- The crosswalk supplies student attributes; SQLite supplies canonical UUIDs.
- Use synthetic student data and isolated databases in tests.
