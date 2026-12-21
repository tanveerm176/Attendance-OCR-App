"""Self-update helper for packaged Windows executables via GitHub Releases."""

from __future__ import annotations

from collections.abc import Callable
import logging
import os
from pathlib import Path
import sys
import tkinter as tk
from tkinter import messagebox

import requests

from attendance_ocr_app.utilities.app_paths import get_app_root

logger = logging.getLogger(__name__)

GITHUB_API_URL = (
    "https://api.github.com/repos/tanveerm176/Attendance-OCR-App/releases/latest"
)


def _resolve_version_file() -> Path:
    """Return the bundled VERSION file path in frozen builds or repo root in dev."""
    meipass = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and meipass:
        return Path(meipass) / "VERSION"
    return get_app_root() / "VERSION"


VERSION_FILE = _resolve_version_file()


def get_local_version() -> str:
    """Read the local semantic version string from ``VERSION``."""
    return VERSION_FILE.read_text(encoding="utf-8").strip()


def get_latest_release() -> tuple[str, str]:
    """Return ``(version_tag, exe_download_url)`` for the latest GitHub release."""
    response = requests.get(GITHUB_API_URL, timeout=5)
    response.raise_for_status()
    data = response.json()

    tag = data["tag_name"].lstrip("v")  # "v1.2.0" -> "1.2.0"
    assets = data.get("assets", [])
    exe_asset = next((a for a in assets if a["name"].endswith(".exe")), None)
    if not exe_asset:
        raise ValueError("No .exe asset found in latest release")

    return tag, exe_asset["browser_download_url"]


def is_newer(latest: str, current: str) -> bool:
    """Compare semantic version strings (for example ``'1.2.0' > '1.0.0'``)."""
    return tuple(int(x) for x in latest.split(".")) > tuple(
        int(x) for x in current.split(".")
    )


def cleanup_old_executable() -> None:
    """Remove leftover ``.old.exe`` backup left by a previous self-update."""
    if not getattr(sys, "frozen", False):
        return
    old_exe = Path(sys.executable).with_suffix(".old.exe")
    if old_exe.is_file():
        try:
            old_exe.unlink()
        except OSError:
            pass


def download_and_replace(download_url: str) -> None:
    """Download the new ``.exe``, swap it with the running binary, and relaunch."""
    current_exe = Path(sys.executable)
    tmp_path = current_exe.with_suffix(".tmp.exe")

    logger.info("Downloading update from %s...", download_url)
    response = requests.get(download_url, stream=True, timeout=60)
    response.raise_for_status()

    with open(tmp_path, "wb") as handle:
        for chunk in response.iter_content(chunk_size=8192):
            handle.write(chunk)

    # On Windows, rename the running executable before moving the new one into place.
    backup = current_exe.with_suffix(".old.exe")
    if backup.exists():
        backup.unlink()
    current_exe.rename(backup)
    tmp_path.rename(current_exe)

    logger.info("Update complete. Relaunching %s...", current_exe)
    os.execv(str(current_exe), sys.argv)


def _prompt_gui_update(local: str, latest: str) -> bool:
    """Ask the desktop user via Tkinter whether to install the available update."""
    root = tk.Tk()
    root.withdraw()
    try:
        return bool(
            messagebox.askyesno(
                title="Update Available",
                message=(
                    f"A new version of Attendance OCR is available:\n\n"
                    f"Current version: v{local}\n"
                    f"Latest version:  v{latest}\n\n"
                    "Would you like to download and install it now?"
                ),
                parent=root,
            )
        )
    finally:
        root.destroy()


def check_for_update(
    *,
    confirm_callback: Callable[[str, str], bool] | None = _prompt_gui_update,
) -> bool:
    """Check GitHub Releases for a newer version and update if confirmed.

    Silently continues if offline, up to date, or running in development mode.

    Returns:
        ``True`` if an update was accepted (and applied when frozen), ``False``
        otherwise.
    """
    cleanup_old_executable()
    try:
        local = get_local_version()
        latest, download_url = get_latest_release()

        if not is_newer(latest, local):
            return False

        logger.info("Update available: v%s -> v%s", local, latest)
        accepted = confirm_callback(local, latest) if confirm_callback else False
        if not accepted:
            logger.info("Skipping update; continuing with v%s.", local)
            return False

        if not getattr(sys, "frozen", False):
            logger.info("Running in dev mode — skipping .exe replacement.")
            return True

        download_and_replace(download_url)
        return True
    except Exception as exc:
        logger.warning("Update check failed (%s); continuing.", exc)
        return False
