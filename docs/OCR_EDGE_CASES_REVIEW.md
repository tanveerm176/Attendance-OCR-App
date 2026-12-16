# OCR Document Digitization Edge Cases Review

This document summarizes how the OCR pipeline currently handles edge cases when digitizing physical attendance sheets, along with remaining gaps and brittle assumptions.

## Positive Edge Cases Handled

### Ingestion & Geometry
- **Low-resolution PDFs:** [`pdf_to_image`](../src/attendance_ocr_app/core/ingestion/ingestion.py) renders every page at a configurable `DPI` (default `300`, via [`config.py`](../src/attendance_ocr_app/core/config.py)) rather than relying on native PDF point dimensions.
- **Skewed scans (`-10°` to `+10°`):** [`get_skew_angle`](../src/attendance_ocr_app/core/processing/deskew.py) filters Hough lines to near-horizontal angles (`-10 < angle < 10`) and takes the **median** angle to ignore outlier lines and text strokes.
- **Deskew corner artifacts:** [`correct_skew`](../src/attendance_ocr_app/core/processing/deskew.py) uses `cv2.BORDER_REPLICATE` during affine warping so rotated corners do not create black triangles that would trigger false line detections.

### Table & Region Detection
- **Scanner edge shadows / border lines:** [`OCRPipeline.run`](../src/attendance_ocr_app/core/pipeline.py) strips a leading vertical line if `< 50px` and a leading horizontal line if `< 5px`, preventing page-edge shadows from shifting column or row indices.
- **Thick or anti-aliased grid lines:** [`get_vertical_line_positions`](../src/attendance_ocr_app/core/detection/table_detection.py) (`< 5px`) and [`get_horizontal_line_positions`](../src/attendance_ocr_app/core/detection/table_detection.py) (`< 10px`) cluster adjacent detected pixel lines and average them into a single coordinate.
- **Multi-page sheets (continuation pages):** [`OCRPipeline.run`](../src/attendance_ocr_app/core/pipeline.py) checks `page_header.shape[0] >= 400` to distinguish the first page (which has a title/date header to skip via `skip_header_start_row`) from continuation pages.
- **Double-line artifacts, merged rows, and footer gaps:** [`split_student_rows_and_handwritten_region`](../src/attendance_ocr_app/core/detection/table_detection.py) uses the median row interval height and keeps only intervals within `[0.5x, 1.5x]` of the median.
- **Distant footers/logos below the table:** [`split_student_rows_and_handwritten_region`](../src/attendance_ocr_app/core/detection/table_detection.py) caps the trailing handwritten write-in crop at `3x` typical row height (or `1.5x` when no footer boundary is found) so bottom-of-page logos or notes are excluded.

### OCR & Ink/Color Handling
- **Red ink strikethroughs over printed names:** [`remove_red_strikethrough`](../src/attendance_ocr_app/core/ocr/ocr.py) detects red across both sides of the HSV hue wraparound (`0–10` and `170–180`) and uses `cv2.INPAINT_TELEA` instead of whiteout, preserving crossed-out character strokes.
- **Thin or stylized fonts:** [`preprocess_for_ocr`](../src/attendance_ocr_app/core/ocr/ocr.py) applies a `2x2` morphological dilation to thicken thin font strokes before running Tesseract.
- **Empty OCR fallback:** When preprocessed/dilated OCR returns an empty string, [`tesseract_ocr`](../src/attendance_ocr_app/core/ocr/ocr.py) automatically retries on the un-preprocessed grayscale cell.
- **Strikethrough punctuation artifacts:** [`remove_strikethrough_artifacts`](../src/attendance_ocr_app/core/ocr/ocr.py) strips `™`, `~`, `-`, `—`, and `.` from raw OCR output.
- **Faded ink, paper glare, and dust specks:** [`classify_attendance`](../src/attendance_ocr_app/core/ocr/classification.py) ignores bright paper (`value >= 245` or `saturation <= 10`), requires at least `30` non-background pixels before classifying a cell as marked (`EMPTY CELL` otherwise), and falls back to mean `R - B` channel comparison when ink saturation is too low for hue classification.

### Reconciliation, Review & Batching
- **OCR noise and word-order swaps:** [`clean_ocr_name`](../src/attendance_ocr_app/core/reconciliation/reconciliation.py) strips non-name characters and collapses whitespace; [`match_name`](../src/attendance_ocr_app/core/reconciliation/reconciliation.py) uses `rapidfuzz.fuzz.token_sort_ratio` with `default_process` to tolerate case, punctuation, and `"Last First"` vs `"First Last"` differences.
- **Empty rows vs. unreadable rows:** [`match_name`](../src/attendance_ocr_app/core/reconciliation/reconciliation.py) distinguishes blank rows (`EMPTY CELL`) from garbled/1-character OCR failures (`OCRExtractionError`).
- **Low-confidence / no-match preservation:** [`match_name`](../src/attendance_ocr_app/core/reconciliation/reconciliation.py) still returns the best candidate name and score below `low_match_floor` (`30`) and retains the `review_crop` in [`OCRPipeline.run`](../src/attendance_ocr_app/core/pipeline.py) for human verification in [`manual_review.py`](../src/attendance_ocr_app/ui/gui/manual_review.py).
- **Handwritten write-in rows:** [`OCRPipeline.run`](../src/attendance_ocr_app/core/pipeline.py) creates a dedicated `AttendanceRecord` with `NEED_MANUAL_ENTRY_FLAG` and `is_handwritten=True` when text is detected below the printed table.
- **Case-insensitive `.pdf` / `.PDF` discovery:** Both [`batch.py`](../src/attendance_ocr_app/batch.py) and [`desktop.py`](../src/attendance_ocr_app/desktop.py) match `.pdf` case-insensitively and sort files deterministically.

---

## Gaps & Vulnerabilities

### Ingestion & Geometry
- **90° / 180° / 270° rotated scans:** [`rotate.correct_orientation`](../src/attendance_ocr_app/core/processing/rotate.py) is commented out in [`OCRPipeline.run`](../src/attendance_ocr_app/core/pipeline.py), so sideways or upside-down scans fail table detection.
- **Non-3-channel PDF renders:** [`pdf_to_image`](../src/attendance_ocr_app/core/ingestion/ingestion.py) reshapes with `pixmap.n`, which crashes downstream `cv2.cvtColor(..., cv2.COLOR_RGB2GRAY)` and 3-channel RGB assertions if a PDF page renders as RGBA (`n=4`) or grayscale (`n=1`).
- **Skew > `±10°` or low-contrast scans:** [`get_skew_angle`](../src/attendance_ocr_app/core/processing/deskew.py) silently returns `0` if skew exceeds `±10°` or if faint lines fail the fixed binary threshold (`150`) and Hough vote threshold (`650`).

### Table, Header & Date Detection
- **Hardcoded binarization & morphological kernels:** [`get_vertical_line_positions`](../src/attendance_ocr_app/core/detection/table_detection.py) and [`get_horizontal_line_positions`](../src/attendance_ocr_app/core/detection/table_detection.py) use fixed threshold `150`, fixed kernels `(1, 100)` / `(105, 1)`, and fixed clustering gaps (`5px` / `10px`). Shadows, uneven lighting, faint photocopies, or non-300 DPI scans can break line detection or split lines.
- **Rigid column-index assumptions:** [`OCRPipeline.run`](../src/attendance_ocr_app/core/pipeline.py) requires `len(vertical_lines) > cfg.img_crop_end` (`5`) and indexes columns positionally (`1..2` for name, `3..5` for attendance). A single missed vertical divider shifts all subsequent columns or raises `TableDetectionError`.
- **Fragile date parsing (no fallback):** [`detect_sheet_date`](../src/attendance_ocr_app/core/processing/detect_date.py) uses a hardcoded pixel slice (`row_positions[0]-150 : row_positions[0]-10`) and calls `datetime.strptime(date_str, '%m/%d/%Y')` with no error handling. Any OCR typo, smudge, or alternate date format (`M/D/YYYY`, `-`) crashes the run.
- **Missing date crashes Excel export:** If page 1's header is `< 400px` (or a PDF only contains continuation pages), `daily_attendance.sheet_date` remains `None`, causing [`export_attendance`](../src/attendance_ocr_app/io/output/excel.py) to raise `ValueError("Attendance data contains rows without a date")`.
- **Multi-date PDFs overwrite `sheet_date`:** Because `DailyAttendance.sheet_date` is a single scalar per PDF, encountering a second main page in the same PDF overwrites `sheet_date` for all earlier pages' records.

### OCR & Ink/Color Handling
- **Black, gray, or pencil marks misclassified as `Absent`:** In [`classify_attendance`](../src/attendance_ocr_app/core/ocr/classification.py), non-red/non-blue marks fall into Stage 3 where `red_mean - blue_mean` is near `0` (`> -10`), so black/gray pen signatures are classified as `Absent`.
- **Cell-border bleed in attendance crops:** `attendance_crop_rgb` slices `[attendance_x_start : attendance_x_end]` with no inset margin; dark grid border pixels or pre-printed box text can exceed the `30`-pixel threshold or bias the `R - B` fallback.
- **Fixed name-crop margins:** [`OCRPipeline.run`](../src/attendance_ocr_app/core/pipeline.py) crops `name_x_start+1` to `name_x_end-10`, which can clip long names on the right or include left-border pixels on slightly skewed rows.
- **Non-red strikethroughs:** [`remove_red_strikethrough`](../src/attendance_ocr_app/core/ocr/ocr.py) only removes red ink; black or blue pen strikethroughs still interfere with Tesseract.
- **Unreliable handwritten write-in detection:** [`detect_handwritten_names`](../src/attendance_ocr_app/core/ocr/ocr.py) checks `tesseract_ocr(written_names_gray) != ''`. Cursive/faint handwriting can return `''` (false negative), while smudges or footer artifacts can return noise characters (false positive).
- **Inconsistent `review_crop` color space:** Printed-name crops are stored as 2D grayscale while handwritten crops are stored as 3D RGB in [`OCRPipeline.run`](../src/attendance_ocr_app/core/pipeline.py), relying on OpenCV tolerating 2D input in `cv2.cvtColor(..., cv2.COLOR_RGB2BGR)` inside [`_encode_preview`](../src/attendance_ocr_app/ui/gui/manual_review.py).

### Batch Processing Resilience
- **No per-PDF error isolation:** Neither [`batch.py`](../src/attendance_ocr_app/batch.py) nor [`desktop.py`](../src/attendance_ocr_app/desktop.py) catches `OCRPipelineError` or `ValueError` around `pipeline.run(pdf_path)`. A single corrupted or unreadable PDF aborts the entire folder batch and discards all previously processed sheets.
