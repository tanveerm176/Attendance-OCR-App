"""Compatibility import for the application updater."""

import sys

from scripts import update_check

sys.modules[__name__] = update_check
