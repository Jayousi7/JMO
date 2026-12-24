"""Data paths and per-platform window setup."""

import ctypes
import os
import sys
from pathlib import Path

from platformdirs import user_data_path


def data_dir(chosen: Path | None = None) -> Path:
    if chosen:
        chosen.mkdir(parents=True, exist_ok=True)
        return chosen.resolve()
    return user_data_path("jmo", appauthor=False, ensure_exists=True)


def prepare_environment() -> None:
    """Call before creating the QApplication."""
    if sys.platform == "win32":
        # Its own taskbar identity; otherwise Windows shows Python's icon.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("JMO.Desktop")
    # Prefer XWayland: Wayland apps can't place themselves or stay on top.
    if sys.platform.startswith("linux") and os.environ.get("WAYLAND_DISPLAY"):
        if os.environ.get("DISPLAY"):
            os.environ.setdefault("QT_QPA_PLATFORM", "xcb")


def fullscreen_app() -> bool:
    """Whether a full-screen game, video or presentation is in front (Windows only)."""
    if sys.platform != "win32":
        return False
    state = ctypes.c_int()
    failed = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    return not failed and state.value in (2, 3, 4)
