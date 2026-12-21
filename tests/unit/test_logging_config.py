import logging
import numpy as np

from attendance_ocr_app.utilities import logging_config


def test_configure_logging_writes_debug_to_file_and_info_to_console(tmp_path, capsys):
    """Verify console filters INFO while the rotating log file captures DEBUG."""
    log_file = tmp_path / "logs" / "attendance_ocr.log"
    root_logger = logging_config.configure_logging(level=logging.INFO, log_file=log_file)
    child_logger = logging.getLogger("attendance_ocr_app.test_child")

    try:
        child_logger.debug("debug geometry detail")
        child_logger.info("visible progress message")
    finally:
        for handler in list(root_logger.handlers):
            root_logger.removeHandler(handler)
            handler.close()

    captured = capsys.readouterr()
    assert "visible progress message" in captured.out
    assert "debug geometry detail" not in captured.out

    file_contents = log_file.read_text(encoding="utf-8")
    assert "debug geometry detail" in file_contents
    assert "visible progress message" in file_contents


def test_configure_logging_replaces_handlers_without_duplicates(tmp_path, capsys):
    """Verify repeated configure_logging calls do not duplicate log lines."""
    log_file = tmp_path / "attendance_ocr.log"
    logging_config.configure_logging(level=logging.INFO, log_file=log_file)
    root_logger = logging_config.configure_logging(level=logging.INFO, log_file=log_file)

    try:
        root_logger.info("single line")
    finally:
        for handler in list(root_logger.handlers):
            root_logger.removeHandler(handler)
            handler.close()

    captured = capsys.readouterr()
    assert captured.out.count("single line") == 1


def test_save_debug_image_only_writes_when_debug_enabled(tmp_path):
    """Verify save_debug_image skips disk writes unless DEBUG is enabled."""
    log_file = tmp_path / "attendance_ocr.log"
    image = np.full((20, 30, 3), 200, dtype=np.uint8)
    debug_dir = tmp_path / "debug"

    # With console at INFO, package logger is still DEBUG because of file handler;
    # test explicit disabled logger behavior by setting package logger to INFO.
    root_logger = logging_config.configure_logging(level=logging.INFO, log_file=log_file)
    try:
        root_logger.setLevel(logging.INFO)
        assert logging_config.save_debug_image(
            image, pdf_name="sheet.pdf", page_index=0, label="failed_page"
        ) is None

        root_logger.setLevel(logging.DEBUG)
        written = logging_config.save_debug_image(
            image,
            pdf_name="sheet.pdf",
            page_index=0,
            label="failed_page",
            debug_dir=debug_dir,
        )
        assert written is not None
        assert written.is_file()
        assert written.name == "sheet_page1_failed_page.png"
    finally:
        for handler in list(root_logger.handlers):
            root_logger.removeHandler(handler)
            handler.close()
