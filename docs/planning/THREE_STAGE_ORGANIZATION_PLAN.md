# Organizing the Three-Stage Audit Application

## Problem and proposed approach

Organize the three audit stages so each has its own directory and an outer
launcher can call them, while Git tracks only Stage 2. Keep the existing Stage
2 Git repository and history intact as a nested repository; place Stage 1,
Stage 3, and the outer launcher outside its Git root.

Proposed layout, preserving all three existing stage-directory names:

```text
Activity & Daily Attendance Audit/       # workspace container; not a Git repo
  main.py                                 # outer launcher; not tracked by Git
  activity_audit_app/                     # Stage 1 app; not tracked by Git
  attendance_ocr_app/                     # Stage 2 app; only Git repo
    .git/
  daily_attendance_audit/                 # Stage 3 app; not tracked by Git
```

No stage directory will be renamed to `stage1/`, `stage2/`, or `stage3/`.
The Stage 2 repository remains named `attendance_ocr_app` and is moved intact,
including its `.git` history, under the new outer workspace. The Stage 1
directory remains named `activity_audit_app`; the Stage 3 directory remains
named `daily_attendance_audit` and is moved out of the Stage 2 Git root. The
outer launcher invokes stages through explicit entry points and passes outputs
between them; it does not merge their Python environments or code.

## Todos

1. Inventory the current Git root, uncommitted and staged changes, ignored
   files, entry points, dependencies, and stage-to-stage input/output formats.
2. Create the outer workspace and relocate the existing
   `activity_audit_app`, `attendance_ocr_app`, and `daily_attendance_audit`
   directories without renaming them; keep the Stage 2 repository intact and
   move Stage 1 and Stage 3 outside its Git root while preserving data and
   existing local changes.
3. Add an outer launcher that calls each stage through its documented entry
   point and passes files using explicit paths.
4. Verify that only Stage 2 files are visible to Git, the original Stage 2
   changes remain intact, and each stage can still be invoked from the new
   layout. Run Stage 2 tests and its Docker build/smoke test from the Stage 2
   repository root.

## CI/CD and Docker impact review

The proposed relocation should not break the existing Stage 2 CI/CD workflows
or Docker build, provided the Stage 2 repository is moved intact and its
internal layout is unchanged:

- GitHub Actions checks out the Stage 2 repository root. CI installs from
  `pyproject.toml` and runs `pytest tests/`; the release workflow builds
  `main.py` and bundles `VERSION`. Their paths remain at the repository root
  after a local parent-folder rename or relocation.
- The Docker workflow runs `docker build .` from the checked-out repository
  root. The Dockerfile copies `pyproject.toml`, `README.md`, `ocr_pipeline/`,
  and `io_utils/` relative to that root. These paths also remain unchanged.
- For a local Docker build from the outer workspace, use Stage 2 as the build
  context: `docker build -f .\attendance_ocr_app\Dockerfile
  .\attendance_ocr_app`. Do not use the outer workspace as the context; the
  current Dockerfile intentionally packages Stage 2 only.
- CI, GitHub releases/updater, and the current Docker image will continue to
  cover Stage 2 only. The outer launcher and Stages 1 and 3 will not be tested,
  packaged, or included in the Docker image by these workflows. Integrating
  those parts into a distributable EXE/container later would require a
  separate distribution approach or changing the "Git tracks Stage 2 only"
  boundary.

## Notes and considerations

- The Stage 2 repository currently has staged and unstaged changes. Inspect
  and preserve them; do not reset, discard, or overwrite them during
  relocation.
- Stage 3 currently resides inside the Stage 2 Git root, with some newly
  added/staged files. Its move must retain the local Stage 3 files while
  removing them from Stage 2's tracked scope.
- GitHub CI, releases, and updates for the existing repository will cover
  Stage 2 only. The outer launcher and Stages 1 and 3 will not be versioned or
  distributed through that repository unless the Git boundary changes later.
- Keep Stage 2's root-relative workflow, PyInstaller, and Docker paths intact;
  no CI/CD or Docker workflow edits are expected for the folder relocation
  alone.
- Confirm generated/input Excel files and virtual environments stay out of
  Git.
- Preserve the current source data and output files during any move; do not
  move secrets or private attendance data into a public repository.
