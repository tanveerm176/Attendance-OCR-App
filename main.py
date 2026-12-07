"""Compatibility entry point for the desktop application."""

import sys

from attendance_ocr_app import desktop

if __name__ == "__main__":
    desktop.main()
else:
    sys.modules[__name__] = desktop
