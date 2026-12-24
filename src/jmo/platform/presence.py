"""How long ago the user last touched the PC."""

import ctypes
import math
import sys
import time
from collections.abc import Callable


class _LastInput(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("time", ctypes.c_uint32)]


def _windows_idle() -> float | None:
    state, last = ctypes.c_int(), _LastInput(ctypes.sizeof(_LastInput))
    if (not ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
            and state.value == 1):  # locked or showing a screen saver
        return math.inf
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(last)):
        return None
    # Both count milliseconds in 32 bits, sleep included, and start over after 49 days.
    return ((ctypes.windll.kernel32.GetTickCount() - last.time) & 0xFFFFFFFF) / 1000


def _seconds() -> float:
    """A clock that also runs during sleep where the system has one."""
    boot = getattr(time, "CLOCK_BOOTTIME", None)
    return time.monotonic() if boot is None else time.clock_gettime(boot)


class Presence:
    """Asks Windows. Elsewhere it watches the mouse pointer, so it must be asked regularly.

    Starting JMO counts as being there.
    """

    def __init__(self, pointer: Callable[[], object], clock: Callable[[], float] = _seconds):
        self.pointer, self.clock = pointer, clock
        self.at, self.moved = pointer(), clock()

    def idle(self) -> float:
        if sys.platform == "win32" and (seconds := _windows_idle()) is not None:
            return seconds
        if (at := self.pointer()) != self.at:
            self.at, self.moved = at, self.clock()
        return self.clock() - self.moved
