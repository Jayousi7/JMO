"""Brings a newly opened app to the front. Windows otherwise leaves it behind other windows."""

import sys
import threading
import time

WAIT = 10.0  # seconds an app may take to show its window


def allow() -> set[int]:
    """Call just before opening something. Returns the windows that are already there."""
    if sys.platform != "win32":
        return set()
    import ctypes

    ctypes.windll.user32.AllowSetForegroundWindow(-1)  # any process may come to the front
    return _windows()


def follow(before: set[int]) -> None:
    """Wait in the background for a new window and put it in front."""
    if sys.platform == "win32":
        threading.Thread(target=_raise_new, args=(before,), daemon=True).start()


def _windows() -> set[int]:
    import ctypes
    import os
    from ctypes import wintypes

    user, dwm, found = ctypes.windll.user32, ctypes.windll.dwmapi, set()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(window, _):
        owner, hidden = wintypes.DWORD(), wintypes.DWORD()
        user.GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(owner))
        dwm.DwmGetWindowAttribute(wintypes.HWND(window), 14, ctypes.byref(hidden), 4)  # cloaked
        if (user.IsWindowVisible(wintypes.HWND(window)) and not hidden.value
                and owner.value != os.getpid()
                and user.GetWindowTextLengthW(wintypes.HWND(window))):
            found.add(window)
        return True

    user.EnumWindows(look, 0)
    return found


def _raise_new(before: set[int]) -> None:
    import ctypes
    from ctypes import wintypes

    user, end = ctypes.windll.user32, time.monotonic() + WAIT
    user.GetForegroundWindow.restype = wintypes.HWND
    while time.monotonic() < end:
        time.sleep(0.1)
        for window in _windows() - before:
            handle = wintypes.HWND(window)
            if user.GetForegroundWindow() != window and not user.SetForegroundWindow(handle):
                # Refused because another program is in front: act as that program's input.
                front = user.GetWindowThreadProcessId(
                    wintypes.HWND(user.GetForegroundWindow()), None)
                mine = ctypes.windll.kernel32.GetCurrentThreadId()
                user.AttachThreadInput(mine, front, True)
                user.BringWindowToTop(handle)
                user.SetForegroundWindow(handle)
                user.AttachThreadInput(mine, front, False)
            return
