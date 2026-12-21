from pathlib import Path

from attendance_ocr_app.utilities import updater


def test_resolve_version_file_uses_meipass_when_frozen(tmp_path, monkeypatch):
    """Verify _resolve_version_file reads VERSION from sys._MEIPASS in frozen builds."""
    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)
    monkeypatch.setattr(updater.sys, "_MEIPASS", str(tmp_path), raising=False)

    assert updater._resolve_version_file() == tmp_path / "VERSION"


def test_check_for_update_downloads_and_replaces_when_frozen_and_confirmed(
    tmp_path, monkeypatch
):
    """Verify check_for_update calls download_and_replace when newer & confirmed."""
    downloaded = []
    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)
    monkeypatch.setattr(updater.sys, "executable", str(tmp_path / "main.exe"))
    monkeypatch.setattr(updater, "get_local_version", lambda: "1.1.2")
    monkeypatch.setattr(
        updater,
        "get_latest_release",
        lambda: ("1.2.0", "https://example.com/main.exe"),
    )
    monkeypatch.setattr(
        updater,
        "download_and_replace",
        lambda url: downloaded.append(url),
    )

    result = updater.check_for_update(confirm_callback=lambda _loc, _lat: True)

    assert result is True
    assert downloaded == ["https://example.com/main.exe"]


def test_check_for_update_skips_when_up_to_date_or_declined(monkeypatch):
    """Verify check_for_update returns False when up to date or user declines."""
    monkeypatch.setattr(updater, "get_local_version", lambda: "1.1.2")
    monkeypatch.setattr(
        updater,
        "get_latest_release",
        lambda: ("1.1.2", "https://example.com/main.exe"),
    )
    assert updater.check_for_update(
        confirm_callback=lambda *_args: (_ for _ in ()).throw(AssertionError("Should not prompt"))
    ) is False

    monkeypatch.setattr(
        updater,
        "get_latest_release",
        lambda: ("1.2.0", "https://example.com/main.exe"),
    )
    assert updater.check_for_update(confirm_callback=lambda _loc, _lat: False) is False
