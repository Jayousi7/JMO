"""One global shortcut. The system reports only this key combination; nothing else is read."""

import ctypes
import ctypes.wintypes
import os
import re
import sys
from collections.abc import Callable
from ctypes import POINTER, byref, c_char_p, c_int, c_long, c_uint, c_ulong, c_void_p

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QSocketNotifier, QTimer

KEY = re.compile(r"[A-Z0-9]|F([1-9]|1\d|2[0-4])|Space")
MODS = ("Ctrl", "Alt", "Shift", "Meta")


class HotkeyError(ValueError):
    """The shortcut can't be used; the message is meant for the user."""


def parse(text: str) -> tuple[frozenset[str], str]:
    """'Ctrl+Alt+J' -> its modifiers and its key."""
    *mods, key = text.split("+")
    if not KEY.fullmatch(key) or not set(mods) <= set(MODS):
        raise HotkeyError("Use a letter, a digit, Space or an F key, with Ctrl or Alt.")
    if not set(mods) - {"Shift"}:
        raise HotkeyError("Add Ctrl or Alt, so the key still works for typing.")
    return frozenset(mods), key


def _taken(text: str) -> HotkeyError:
    return HotkeyError(f"Another program already uses {text}. Pick a different shortcut.")


# Windows
WM_HOTKEY, NO_REPEAT, ID = 0x0312, 0x4000, 0x4A4D
WIN_MODS = {"Alt": 1, "Ctrl": 2, "Shift": 4, "Meta": 8}


def virtual_key(key: str) -> int:
    if key == "Space":
        return 0x20
    return ord(key) if len(key) == 1 else 0x6F + int(key[1:])


def types_character(mods: frozenset[str], key: str) -> str:
    """What this combination types on one of the user's layouts, where AltGr is Ctrl+Alt."""
    if not {"Ctrl", "Alt"} <= mods or "Meta" in mods:
        return ""
    user32 = ctypes.WinDLL("user32")
    user32.GetKeyboardLayoutList.argtypes = [c_int, c_void_p]
    user32.ToUnicodeEx.argtypes = [c_uint, c_uint, c_void_p, c_void_p, c_int, c_uint, c_void_p]
    layouts = (c_void_p * 16)()
    held = (ctypes.c_ubyte * 256)()
    for name, code in (("Ctrl", 0x11), ("Alt", 0x12), ("Shift", 0x10)):
        held[code] = 0x80 if name in mods else 0
    for layout in layouts[:user32.GetKeyboardLayoutList(16, layouts)]:
        out = ctypes.create_unicode_buffer(8)
        # 4: leave the keyboard state alone
        count = user32.ToUnicodeEx(virtual_key(key), 0, held, out, 8, 4, layout)
        if count and out.value and out.value.isprintable():
            return out.value
    return ""


class WindowsHotkey(QAbstractNativeEventFilter):
    def __init__(self, pressed: Callable[[], None]):
        super().__init__()
        self.pressed, self.active = pressed, False
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.RegisterHotKey.argtypes = [c_void_p, c_int, c_uint, c_uint]
        self.user32.UnregisterHotKey.argtypes = [c_void_p, c_int]

    def grab(self, text: str) -> None:
        mods, key = parse(text)
        if typed := types_character(mods, key):
            raise HotkeyError(f"{text} types {typed} on your keyboard. Pick a different shortcut.")
        flags = sum(WIN_MODS[m] for m in mods) | NO_REPEAT
        if not self.user32.RegisterHotKey(None, ID, flags, virtual_key(key)):
            raise _taken(text)
        QCoreApplication.instance().installNativeEventFilter(self)
        self.active = True

    def release(self) -> None:
        if self.active:
            self.active = False
            self.user32.UnregisterHotKey(None, ID)
            if app := QCoreApplication.instance():
                app.removeNativeEventFilter(self)

    def nativeEventFilter(self, kind, message):
        if kind == b"windows_generic_MSG" or kind == b"windows_dispatcher_MSG":
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == ID:
                QTimer.singleShot(0, self.pressed)  # not from inside the system's message
                return True, 0
        return False, 0


# Linux with X11
X_MODS = {"Shift": 1, "Ctrl": 4, "Alt": 8, "Meta": 64}
X_LOCKS = (0, 2, 16, 18)  # Caps Lock and Num Lock must not matter
KEY_PRESS, KEY_RELEASE = 2, 3


class XErrorEvent(ctypes.Structure):
    _fields_ = [("type", c_int), ("display", c_void_p), ("resource", c_ulong),
                ("serial", c_ulong), ("error", ctypes.c_ubyte), ("request", ctypes.c_ubyte),
                ("minor", ctypes.c_ubyte)]


XErrorHandler = ctypes.CFUNCTYPE(c_int, c_void_p, POINTER(XErrorEvent))


def _load_x11():
    x = ctypes.CDLL("libX11.so.6")
    x.XOpenDisplay.argtypes, x.XOpenDisplay.restype = [c_char_p], c_void_p
    x.XDefaultRootWindow.argtypes, x.XDefaultRootWindow.restype = [c_void_p], c_ulong
    x.XStringToKeysym.argtypes, x.XStringToKeysym.restype = [c_char_p], c_ulong
    x.XKeysymToKeycode.argtypes = [c_void_p, c_ulong]
    x.XKeysymToKeycode.restype = ctypes.c_ubyte
    x.XGrabKey.argtypes = [c_void_p, c_int, c_uint, c_ulong, c_int, c_int, c_int]
    x.XUngrabKey.argtypes = [c_void_p, c_int, c_uint, c_ulong]
    x.XSetErrorHandler.argtypes, x.XSetErrorHandler.restype = [c_void_p], c_void_p
    x.XSync.argtypes = [c_void_p, c_int]
    x.XkbSetDetectableAutoRepeat.argtypes = [c_void_p, c_int, c_void_p]
    x.XConnectionNumber.argtypes = x.XPending.argtypes = x.XCloseDisplay.argtypes = [c_void_p]
    x.XNextEvent.argtypes = [c_void_p, c_void_p]
    return x


class X11Hotkey:
    def __init__(self, pressed: Callable[[], None], x=None):
        self.pressed, self.x = pressed, x or _load_x11()
        self.display = self.notifier = None
        self.down = False

    def grab(self, text: str) -> None:
        mods, key = parse(text)
        x, d = self.x, self.x.XOpenDisplay(None)
        if not d:
            raise HotkeyError("The shortcut needs an X11 desktop.")
        name = {"Space": "space"}.get(key, key.lower() if len(key) == 1 else key)
        code = x.XKeysymToKeycode(d, x.XStringToKeysym(name.encode()))
        errors = []
        # Only for the grab itself: by default Xlib ends the whole program on an error.
        handler = XErrorHandler(lambda _d, e: errors.append(e.contents.error) or 0)
        before = x.XSetErrorHandler(ctypes.cast(handler, c_void_p))
        flags, root = sum(X_MODS[m] for m in mods), x.XDefaultRootWindow(d)
        if code:
            for lock in X_LOCKS:
                x.XGrabKey(d, code, flags | lock, root, 0, 1, 1)
        x.XkbSetDetectableAutoRepeat(d, 1, None)  # a held key counts once
        x.XSync(d, 0)
        x.XSetErrorHandler(before)
        if errors or not code:
            x.XCloseDisplay(d)  # also drops the grabs that did work
            raise _taken(text) if errors else HotkeyError(f"Your keyboard has no {key} key.")
        self.display = d
        self.notifier = QSocketNotifier(x.XConnectionNumber(d), QSocketNotifier.Type.Read)
        self.notifier.activated.connect(self.read)

    def read(self, *_) -> None:
        event = (c_long * 24)()  # the size of an XEvent
        while self.display and self.x.XPending(self.display):
            self.x.XNextEvent(self.display, byref(event))
            kind = c_int.from_buffer(event).value
            if kind == KEY_PRESS and not self.down:
                QTimer.singleShot(0, self.pressed)
            if kind in (KEY_PRESS, KEY_RELEASE):
                self.down = kind == KEY_PRESS

    def release(self) -> None:
        if self.display:
            self.notifier.setEnabled(False)
            self.x.XCloseDisplay(self.display)
            self.display = self.notifier = None
            self.down = False


def supported() -> bool:
    """Wayland gives apps no reliable way to do this, not even through XWayland."""
    if sys.platform == "win32":
        return True
    wayland = os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland"
    return sys.platform.startswith("linux") and bool(os.environ.get("DISPLAY")) and not wayland


def create(pressed: Callable[[], None]):
    """An object with grab(text) and release(), or None where that is impossible."""
    if not supported():
        return None
    try:
        return WindowsHotkey(pressed) if sys.platform == "win32" else X11Hotkey(pressed)
    except (OSError, AttributeError):  # no usable libX11
        return None
