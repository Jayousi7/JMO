"""Start JMO at login: a per-user registry value on Windows, a .desktop file on Linux."""

import os
import subprocess
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "JMO"


def command() -> list[str]:
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        # An AppImage unpacks itself somewhere else on every start, so point to the file itself.
        return [os.environ.get("APPIMAGE") or str(exe)]
    windowless = exe.with_name("pythonw.exe")  # no console window on Windows
    return [str(windowless if windowless.exists() else exe), "-m", "jmo"]


def desktop_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "autostart" / "jmo.desktop"


def _quote(arg: str) -> str:
    for char in ('\\', '"', '`', '$'):
        arg = arg.replace(char, "\\" + char)
    return '"' + arg.replace("%", "%%") + '"'


def is_enabled() -> bool:
    if sys.platform != "win32":
        return desktop_file().exists()
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, VALUE)
        return True
    except OSError:
        return False


def set_enabled(on: bool) -> None:
    """Raises OSError if the system refuses."""
    if sys.platform != "win32":
        path = desktop_file()
        if on:
            path.parent.mkdir(parents=True, exist_ok=True)
            line = " ".join(_quote(a) for a in command())
            path.write_text(f"[Desktop Entry]\nType=Application\nName=JMO\nExec={line}\n",
                            encoding="utf-8")
        else:
            path.unlink(missing_ok=True)
        return
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if on:
            winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, subprocess.list2cmdline(command()))
        else:
            try:
                winreg.DeleteValue(key, VALUE)
            except FileNotFoundError:
                pass
