"""Application logging configuration with console and rotating file handlers.

Provides a centralized logger hierarchy under ``attendance_ocr_app`` so:
- Normal console output stays clean (``INFO`` by default, ``DEBUG`` with ``--verbose``).
- Detailed diagnostics and full exception tracebacks are always written to
  ``logs/attendance_ocr.log`` with automatic file rotation.
- Failed-page debug images can be saved conditionally when ``DEBUG`` is enabled.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys

import cv2
import numpy as np

PACKAGE_LOGGER_NAME = "attendance_ocr_app"

_package_root = Path(__file__).resolve().parents[2]
if _package_root.name == "src":
    _package_root = _package_root.parent

DEFAULT_LOG_DIR = _package_root / "logs"
DEFAULT_LOG_FILE = DEFAULT_LOG_DIR / "attendance_ocr.log"
DEFAULT_DEBUG_DIR = DEFAULT_LOG_DIR / "debug"


def configure_logging(
    *,
    level: int = logging.INFO,
    log_file: Path | None = None,
) -> logging.Logger:
    """Configure console and rotating-file logging for ``attendance_ocr_app``.

    Calling this function multiple times replaces existing handlers cleanly so
    tests and repeated CLI invocations never duplicate log lines.

    Args:
        level: Minimum log level for the console handler (e.g., ``logging.INFO``
            or ``logging.DEBUG``). The rotating file handler always records
            ``logging.DEBUG`` and above.
        log_file: Optional path for the rotating log file. Defaults to
            ``<repo_root>/logs/attendance_ocr.log``.

    Returns:
        The configured package root logger.
    """
    logger = logging.getLogger(PACKAGE_LOGGER_NAME)
    # Allow DEBUG records through the logger so the file handler captures full
    # diagnostics even when the console handler is set to INFO.
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    # Close and remove any previously attached handlers to avoid duplicate output
    # or leaked file descriptors across reconfigurations.
    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        existing.close()

    # Bind the console handler to the current sys.stdout so CLI output and
    # pytest's capsys fixture both capture INFO/WARNING messages cleanly.
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)-8s | %(message)s", "%H:%M:%S")
    )
    logger.addHandler(console_handler)

    target_log_file = log_file or DEFAULT_LOG_FILE
    target_log_file.parent.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        target_log_file,
        maxBytes=2_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            "%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(file_handler)

    return logger


def save_debug_image(
    image_rgb: np.ndarray,
    *,
    pdf_name: str,
    page_index: int,
    label: str,
    debug_dir: Path | None = None,
) -> Path | None:
    """Save an RGB image to ``logs/debug/`` when debug logging is active.

    Args:
        image_rgb: RGB image array to write to disk.
        pdf_name: Source PDF filename (used to build a readable output name).
        page_index: Zero-based page index within the PDF.
        label: Short tag describing the stage or failure (e.g., ``failed_page``).
        debug_dir: Optional directory override; defaults to ``logs/debug``.

    Returns:
        The written PNG path if saved, or ``None`` if debug logging is disabled.
    """
    package_logger = logging.getLogger(PACKAGE_LOGGER_NAME)
    if debug_dir is None and not package_logger.isEnabledFor(logging.DEBUG):
        return None

    target_dir = debug_dir or DEFAULT_DEBUG_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = Path(pdf_name).stem
    output_path = target_dir / f"{safe_stem}_page{page_index + 1}_{label}.png"
    image_bgr = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)
    cv2.imwrite(str(output_path), image_bgr)
    package_logger.debug("Saved debug image to %s", output_path)
    return output_path
