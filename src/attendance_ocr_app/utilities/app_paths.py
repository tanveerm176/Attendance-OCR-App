"""Application root path resolution for source checkouts and PyInstaller builds."""

from __future__ import annotations

from pathlib import Path
import sys


def get_app_root() -> Path:
    """Return the persistent application root directory.

    When packaged as a frozen executable with PyInstaller (``sys.frozen`` is
    True), ``__file__`` points inside a temporary ``_MEI*`` extraction folder
    that is deleted on exit. In that mode, return the directory containing the
    executable so ``data/``, ``excel_output/``, ``logs/``, and ``.env`` live
    permanently alongside the ``.exe``.

    In normal source/editable runs, return the repository root.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[3]
