"""Visualize the computer-vision preprocessing stages of a sign-in sheet PDF.

Displays (and optionally saves) a 2x3 figure showing:
1. Original rendered RGB page
2. Grayscale conversion
3. Deskewed page (with detected skew angle)
4. Vertical line detection overlay
5. Vertically cropped table region
6. Horizontal line detection overlay

Usage:
    .\\.venv\\Scripts\\python.exe scripts\\demo_pipeline_stages.py
    .\\.venv\\Scripts\\python.exe scripts\\demo_pipeline_stages.py --pdf path\\to\\sheet.pdf --page 1
    .\\.venv\\Scripts\\python.exe scripts\\demo_pipeline_stages.py --save-dir logs\\stage_demo --no-show
"""

from __future__ import annotations

import argparse
import base64
from collections.abc import Sequence
import itertools
from pathlib import Path
import tkinter as tk
from tkinter import ttk

import cv2
import numpy as np

from attendance_ocr_app.input_output.loaders.roster_loader import build_roster
from attendance_ocr_app.ocr_core.config import PipelineConfig
from attendance_ocr_app.ocr_core.ocr import attendance_classification, text_extraction
from attendance_ocr_app.ocr_core.pdf_ingestion import deskew, render
from attendance_ocr_app.ocr_core.reconciliation import name_matching
from attendance_ocr_app.ocr_core.segmentation import (
    cropping,
    date_detection,
    table_detection,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SYNTHETIC_DIR = PROJECT_ROOT / "data" / "attendance_scans_synthetic" / "SONYC1"


def _find_default_pdf() -> Path:
    """Return the first PDF found in the synthetic SONYC1 folder."""
    if DEFAULT_SYNTHETIC_DIR.is_dir():
        pdfs = sorted(
            (
                p
                for p in DEFAULT_SYNTHETIC_DIR.iterdir()
                if p.is_file() and p.suffix.casefold() == ".pdf"
            ),
            key=lambda p: p.name.casefold(),
        )
        if pdfs:
            return pdfs[0]
    raise FileNotFoundError(
        f"No default PDF found in {DEFAULT_SYNTHETIC_DIR}. Pass --pdf explicitly."
    )


def _draw_skew_hough_lines(gray_img: np.ndarray, rgb_img: np.ndarray) -> tuple[np.ndarray, int]:
    """Reproduce deskew.get_skew_angle's HoughLines filter and draw them on RGB."""
    _, binary = cv2.threshold(gray_img, 150, 255, cv2.THRESH_BINARY_INV)
    edges = cv2.Canny(binary, 50, 150, apertureSize=3)
    lines = cv2.HoughLines(edges, 1, np.pi / 1800, threshold=650)

    overlay = rgb_img.copy()
    line_count = 0
    if lines is not None:
        for line in lines:
            rho, theta = line[0]
            angle = np.degrees(theta) - 90
            if -10 < angle < 10:
                line_count += 1
                a, b = np.cos(theta), np.sin(theta)
                x0, y0 = a * rho, b * rho
                x1 = int(x0 + 4000 * (-b))
                y1 = int(y0 + 4000 * a)
                x2 = int(x0 - 4000 * (-b))
                y2 = int(y0 - 4000 * a)
                cv2.line(overlay, (x1, y1), (x2, y2), (0, 120, 255), 2)
    return overlay, line_count


def build_stage_visualizations(
    pdf_path: Path,
    *,
    page: int = 1,
    config: PipelineConfig | None = None,
) -> list[tuple[str, np.ndarray]]:
    """Run ingestion, deskew, line detection, and cropping on one PDF page.

    Args:
        pdf_path: Path to the PDF file to inspect.
        page: One-based page number to render.
        config: Optional ``PipelineConfig`` for crop column indices.

    Returns:
        A list of ``(title, image_array)`` pairs for each visual stage.
    """
    if page < 1:
        raise ValueError(f"Page number must be >= 1, got {page}.")

    cfg = config or PipelineConfig(roster=[])

    # render.pdf_to_image yields pages lazily; islice stops after the requested page.
    page_iter = render.pdf_to_image(pdf_path)
    try:
        img_rgb = next(itertools.islice(page_iter, page - 1, None))
    except StopIteration as exc:
        raise ValueError(f"PDF '{pdf_path.name}' does not have page {page}.") from exc

    # Stage 1: Grayscale conversion
    img_gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY)

    # Stage 2: Hough line detection for skew estimation + Deskew correction
    hough_overlay, hough_count = _draw_skew_hough_lines(img_gray, img_rgb)
    skew_angle = deskew.get_skew_angle(img_gray)
    if skew_angle != 0.0:
        deskewed_gray = deskew.correct_skew(img_gray, skew_angle)
        deskewed_rgb = deskew.correct_skew(img_rgb, skew_angle)
    else:
        deskewed_gray = img_gray
        deskewed_rgb = img_rgb

    # Stage 3: Vertical line detection overlay (drawn in red on RGB copy)
    vertical_lines = table_detection.get_vertical_line_positions(deskewed_gray)
    vertical_overlay = deskewed_rgb.copy()
    height = vertical_overlay.shape[0]
    for x_pos in vertical_lines:
        cv2.line(vertical_overlay, (x_pos, 0), (x_pos, height), (255, 0, 0), 4)

    # Stage 4: Crop horizontally to the table region using vertical boundaries
    v_lines = list(vertical_lines)
    if v_lines and v_lines[0] < 50:
        v_lines = v_lines[1:]
    if len(v_lines) <= cfg.img_crop_end:
        raise RuntimeError(
            f"Expected at least {cfg.img_crop_end + 1} vertical lines, found {len(v_lines)}."
        )
    table_x_start = v_lines[cfg.img_crop_start]
    table_x_end = v_lines[cfg.img_crop_end]
    table_rgb = cropping.vertical_img_crop(deskewed_rgb, table_x_start, table_x_end)
    table_gray = cv2.cvtColor(table_rgb, cv2.COLOR_RGB2GRAY)

    # Stage 5: Horizontal line detection overlay (drawn in green on cropped table)
    horizontal_lines = table_detection.get_horizontal_line_positions(table_gray)
    horizontal_overlay = table_rgb.copy()
    table_width = horizontal_overlay.shape[1]
    for y_pos in horizontal_lines:
        cv2.line(horizontal_overlay, (0, y_pos), (table_width, y_pos), (0, 180, 0), 4)

    # Skip the page header if on the main page (same rule as OCRPipeline._process_page)
    h_lines = list(horizontal_lines)
    if h_lines and h_lines[0] < 5:
        h_lines = h_lines[1:]
    page_header = cropping.horizontal_img_crop(table_gray, 0, h_lines[0])
    sheet_date_str = "Unknown Date"
    if page_header.shape[0] >= 400:
        detected_date = date_detection.detect_sheet_date(table_gray, h_lines, v_lines)
        if detected_date is not None:
            sheet_date_str = detected_date.strftime("%m/%d/%Y")
        h_lines = h_lines[cfg.skip_header_start_row:]

    student_rows, _handwritten_bounds = (
        table_detection.split_student_rows_and_handwritten_region(
            h_lines, table_rgb.shape[0]
        )
    )
    if not student_rows:
        raise RuntimeError("No student rows detected on this page.")

    # Stage 6: Crop first student's name cell
    first_top, first_bottom = student_rows[0]
    first_row_rgb = cropping.horizontal_img_crop(table_rgb, first_top, first_bottom)
    name_x_start = v_lines[cfg.name_col_start] - table_x_start
    name_x_end = v_lines[cfg.name_col_end] - table_x_start
    name_crop_rgb = cropping.vertical_img_crop(first_row_rgb, name_x_start + 1, name_x_end - 10)
    name_crop_rgb = text_extraction.remove_red_strikethrough(name_crop_rgb)
    name_crop_gray = cv2.cvtColor(name_crop_rgb, cv2.COLOR_RGB2GRAY)

    # Stage 7: OCR text extraction & roster fuzzy matching
    ocr_raw = text_extraction.tesseract_ocr(name_crop_gray)
    try:
        roster = build_roster(group_name=pdf_path.parent.name)
    except Exception:
        roster = []

    # Stage 8: Crop first student's attendance cell (RGB)
    att_x_start = v_lines[cfg.attendance_col_start] - table_x_start
    att_x_end = v_lines[cfg.attendance_col_end] - table_x_start
    attendance_crop_rgb = cropping.vertical_img_crop(first_row_rgb, att_x_start, att_x_end)

    # Stage 9: Classify attendance status
    att_status, att_needs_review = (
        attendance_classification.classify_attendance_with_review(attendance_crop_rgb)
    )
    cleaned_name, matched_name, match_score, match_flag = name_matching.match_name(
        ocr_raw, att_status, roster, cfg.fuzzy_match_threshold, cfg.low_match_floor
    )

    ocr_card = _render_info_card(
        name_crop_rgb,
        [
            f"OCR Raw:      {ocr_raw or '(empty)'}",
            f"OCR Cleaned:  {cleaned_name or '(empty)'}",
            f"Matched Name: {matched_name or '(none)'}",
            f"Match Score:  {match_score:.1f}   |   Flag: {match_flag}",
        ],
    )
    attendance_card = _render_info_card(
        attendance_crop_rgb,
        [
            f"Classified Status: {att_status}",
            f"Needs Manual Review: {'Yes' if att_needs_review else 'No'}",
        ],
    )

    # Stage 10: Simulated formatted Excel row matching excel_formatting.py colors
    excel_preview = _render_excel_row_preview(
        date_str=sheet_date_str,
        ocr_raw=ocr_raw,
        attendance_status=att_status,
        cleaned_name=cleaned_name,
        matched_name=matched_name or "",
        match_score=f"{match_score:.1f}",
        match_flag=match_flag,
    )

    return [
        ("1. Rendered PDF (RGB)", img_rgb),
        ("2. Grayscale", img_gray),
        (f"3. Hough Lines for Skew ({hough_count} lines, angle={skew_angle:.2f} deg)", hough_overlay),
        (f"4. Deskewed (angle={skew_angle:.2f} deg)", deskewed_rgb),
        (f"5. Vertical Lines ({len(vertical_lines)} detected)", vertical_overlay),
        ("6. Cropped Table Region", table_rgb),
        (f"7. Horizontal Lines ({len(horizontal_lines)} detected)", horizontal_overlay),
        ("8. First Student Name Crop", name_crop_rgb),
        ("9. OCR Text Extraction & Roster Match", ocr_card),
        ("10. First Student Attendance Cell Crop", attendance_crop_rgb),
        ("11. Attendance Status Classification", attendance_card),
        ("12. Simulated Formatted Excel Row", excel_preview),
    ]


def _render_info_card(crop_rgb: np.ndarray, lines: list[str]) -> np.ndarray:
    """Render a cropped cell above an annotation card with extracted text."""
    width = 820
    crop_h, crop_w = crop_rgb.shape[:2]
    scale = min(3.0, (width - 60) / max(1, crop_w), 160 / max(1, crop_h))
    resized = cv2.resize(
        crop_rgb,
        (max(1, round(crop_w * scale)), max(1, round(crop_h * scale))),
        interpolation=cv2.INTER_CUBIC,
    )

    card_h = resized.shape[0] + 50 + len(lines) * 38
    canvas = np.full((card_h, width, 3), 248, dtype=np.uint8)
    x_offset = (width - resized.shape[1]) // 2
    canvas[20 : 20 + resized.shape[0], x_offset : x_offset + resized.shape[1]] = resized
    cv2.rectangle(
        canvas,
        (x_offset - 2, 18),
        (x_offset + resized.shape[1] + 2, 22 + resized.shape[0]),
        (160, 160, 160),
        2,
    )

    y_pos = resized.shape[0] + 62
    for line in lines:
        cv2.putText(
            canvas,
            line,
            (32, y_pos),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.75,
            (30, 30, 30),
            2,
            cv2.LINE_AA,
        )
        y_pos += 38
    return canvas


def _render_excel_row_preview(
    *,
    date_str: str,
    ocr_raw: str,
    attendance_status: str,
    cleaned_name: str,
    matched_name: str,
    match_score: str,
    match_flag: str,
) -> np.ndarray:
    """Render a simulated Excel header + formatted row matching excel_formatting.py."""
    headers = [
        ("Date", 130),
        ("OCR Raw", 180),
        ("Attendance Status", 180),
        ("OCR Cleaned", 180),
        ("Matched Name", 190),
        ("Matched Score", 135),
        ("Flag", 220),
    ]
    values = [
        date_str,
        ocr_raw or "(empty)",
        attendance_status,
        cleaned_name or "(empty)",
        matched_name or "(none)",
        match_score,
        match_flag,
    ]

    total_w = sum(w for _, w in headers) + 40
    total_h = 180
    canvas = np.full((total_h, total_w, 3), 255, dtype=np.uint8)

    # Match excel_formatting.py colors: header #1F4E78, Present #8DB4E2,
    # Absent #DA9694, flagged #FFC000.
    header_fill = (31, 78, 120)
    if match_flag != "Strong Match":
        row_fill = (255, 192, 0)
    elif attendance_status == "Absent":
        row_fill = (218, 150, 148)
    elif attendance_status == "Present":
        row_fill = (141, 180, 226)
    else:
        row_fill = (255, 192, 0)

    x_pos = 20
    header_y = 40
    row_y = 90
    row_h = 50
    for (col_name, col_w), cell_val in zip(headers, values):
        # Header cell
        cv2.rectangle(canvas, (x_pos, header_y), (x_pos + col_w, header_y + row_h), header_fill, -1)
        cv2.rectangle(canvas, (x_pos, header_y), (x_pos + col_w, header_y + row_h), (200, 200, 200), 1)
        cv2.putText(
            canvas,
            col_name,
            (x_pos + 8, header_y + 31),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.52,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )

        # Data cell
        cv2.rectangle(canvas, (x_pos, row_y), (x_pos + col_w, row_y + row_h), row_fill, -1)
        cv2.rectangle(canvas, (x_pos, row_y), (x_pos + col_w, row_y + row_h), (60, 60, 60), 1)
        cv2.putText(
            canvas,
            cell_val[:22],
            (x_pos + 8, row_y + 31),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (20, 20, 20),
            1,
            cv2.LINE_AA,
        )
        x_pos += col_w

    return canvas


def _encode_stage_png(
    image: np.ndarray,
    *,
    max_width: int = 860,
    max_height: int = 680,
) -> str:
    """Resize an RGB or grayscale stage image to fit the viewer and encode as PNG."""
    rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB) if image.ndim == 2 else image
    height, width = rgb.shape[:2]
    scale = min(1.0, max_width / width, max_height / height)
    if scale < 1.0:
        rgb = cv2.resize(
            rgb,
            (max(1, round(width * scale)), max(1, round(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    ok, buf = cv2.imencode(".png", bgr)
    if not ok:
        raise ValueError("Failed to encode stage preview as PNG")
    return base64.b64encode(buf).decode("ascii")


def show_stage_viewer(
    pdf_name: str,
    page: int,
    stages: list[tuple[str, np.ndarray]],
) -> None:
    """Open an interactive Tkinter window with Back and Next buttons for each stage."""
    root = tk.Tk()
    root.title(f"Pipeline Stage Demo — {pdf_name} (Page {page})")
    root.geometry("940x820")
    root.minsize(720, 620)

    header_label = ttk.Label(root, text="", font=("TkDefaultFont", 12, "bold"))
    header_label.pack(pady=(12, 2))

    counter_label = ttk.Label(root, text="")
    counter_label.pack(pady=(0, 8))

    button_frame = ttk.Frame(root)
    button_frame.pack(side="bottom", fill="x", padx=16, pady=(6, 14))

    close_button = ttk.Button(button_frame, text="Close", command=root.destroy)
    close_button.pack(side="right")

    next_button = ttk.Button(button_frame, text="Next  ▶")
    next_button.pack(side="right", padx=(0, 8))

    back_button = ttk.Button(button_frame, text="◀  Back")
    back_button.pack(side="right", padx=(0, 8))

    image_label = ttk.Label(root)
    image_label.pack(expand=True, padx=16, pady=8)

    current_index = 0
    current_photo: tk.PhotoImage | None = None

    def render_stage() -> None:
        """Display the current stage image and update Back/Next button states."""
        nonlocal current_photo
        title, img = stages[current_index]
        header_label.configure(text=title)
        counter_label.configure(text=f"Stage {current_index + 1} of {len(stages)}")

        # Keep a Python reference to PhotoImage so Tkinter does not GC it.
        current_photo = tk.PhotoImage(
            data=_encode_stage_png(img), format="png", master=root
        )
        image_label.configure(image=current_photo)

        back_button.configure(state="normal" if current_index > 0 else "disabled")
        next_button.configure(
            state="normal" if current_index < len(stages) - 1 else "disabled"
        )

    def go_back(_event: object = None) -> None:
        nonlocal current_index
        if current_index > 0:
            current_index -= 1
            render_stage()

    def go_next(_event: object = None) -> None:
        nonlocal current_index
        if current_index < len(stages) - 1:
            current_index += 1
            render_stage()

    back_button.configure(command=go_back)
    next_button.configure(command=go_next)
    root.bind("<Left>", go_back)
    root.bind("<Right>", go_next)

    render_stage()
    root.mainloop()


def main(argv: Sequence[str] | None = None) -> int:
    """Parse CLI arguments, build stage visuals, and display or save them."""
    parser = argparse.ArgumentParser(
        description="Demo PDF RGB, grayscale, deskew, line detection, and cropping stages."
    )
    parser.add_argument(
        "--pdf",
        type=Path,
        default=None,
        help="Path to a scanned sign-in-sheet PDF (defaults to first synthetic SONYC1 PDF)",
    )
    parser.add_argument(
        "--page",
        type=int,
        default=1,
        help="1-based page number to visualize (default: 1)",
    )
    parser.add_argument(
        "--save-dir",
        type=Path,
        default=None,
        help="Optional directory to save each stage image as a PNG",
    )
    parser.add_argument(
        "--no-show",
        action="store_true",
        help="Skip opening the interactive matplotlib window (useful with --save-dir)",
    )
    args = parser.parse_args(argv)

    pdf_path = args.pdf or _find_default_pdf()
    stages = build_stage_visualizations(pdf_path, page=args.page)

    if args.save_dir is not None:
        args.save_dir.mkdir(parents=True, exist_ok=True)
        for idx, (title, img) in enumerate(stages, start=1):
            out_path = args.save_dir / f"{pdf_path.stem}_p{args.page}_stage{idx}.png"
            if img.ndim == 2:
                cv2.imwrite(str(out_path), img)
            else:
                cv2.imwrite(str(out_path), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
            print(f"Saved {title} -> {out_path}")

    if not args.no_show:
        show_stage_viewer(pdf_path.name, args.page, stages)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
