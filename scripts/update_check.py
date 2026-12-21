"""Compatibility re-export for the bundled application updater."""

import sys

from attendance_ocr_app.utilities import updater as _app_updater

sys.modules[__name__] = _app_updater
    