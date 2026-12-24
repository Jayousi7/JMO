import subprocess
import sys
import threading
from ctypes import c_int, cast

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from test_desk import desk  # noqa: F401 - a fixture

from jmo.platform import hotkey, remote
from jmo.platform.hotkey import HotkeyError, X11Hotkey, XErrorEvent, XErrorHandler, parse
from jmo.settings import Settings
from jmo.ui.shortcut import Shortcut, ShortcutRow


class FakeKey:
    def __init__(self, pressed, taken=()):
        self.pressed, self.taken, self.now = pressed, taken, ""

    def grab(self, text):
        parse(text)
        if text in self.taken:
            raise HotkeyError(f"Another program already uses {text}.")
        self.now = text

    def release(self):
        self.now = ""


def make(taken=(), **settings):
    calls = []
    s = Shortcut(Settings(**settings), lambda: calls.append(1), lambda p: FakeKey(p, taken))
    s.start()
    return s, calls


def test_parse():
    assert parse("Ctrl+Alt+J") == ({"Ctrl", "Alt"}, "J") and parse("Meta+F12")[1] == "F12"
    for bad in ("", "J", "Shift+J", "Ctrl+Alt+J, K", "Ctrl+é", "Ctrl+F25", "Hyper+J", "Ctrl++"):
        with pytest.raises(HotkeyError):
            parse(bad)


def test_changing_the_shortcut_keeps_the_old_one_if_the_new_is_taken(qtbot):
    s, _ = make(taken=("Ctrl+Alt+K",))
    row = ShortcutRow(s)
    qtbot.addWidget(row)
    assert s.key.now == "Ctrl+Alt+J" and row.hint.isHidden()
    row.edit.setKeySequence("Ctrl+Alt+K")
    with pytest.raises(HotkeyError, match="already uses"):
        row.apply()
    assert s.key.now == s.settings.shortcut == "Ctrl+Alt+J"
    row.edit.setKeySequence("Ctrl+Shift+J")
    row.apply()
    assert s.key.now == s.settings.shortcut == "Ctrl+Shift+J"
    row.edit.clear()
    row.apply()
    assert s.key.now == s.settings.shortcut == ""
    s.use("Ctrl+Alt+M")
    s.release()
    assert s.key.now == ""


def test_a_taken_shortcut_is_explained_and_doesnt_stop_the_app(qtbot):
    s, _ = make(taken=("Ctrl+Alt+J",))
    row = ShortcutRow(s)
    qtbot.addWidget(row)
    row.apply()  # saving other settings still works
    assert not s.held and "already uses Ctrl+Alt+J" in row.hint.text()
    s.key.taken = ()
    row.apply()
    assert s.held and row.hint.isHidden()


def test_without_support_settings_offers_a_command(qtbot, monkeypatch):
    monkeypatch.setattr(hotkey.sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert hotkey.create(lambda: None) is None
    monkeypatch.undo()
    s = Shortcut(Settings(), None, lambda pressed: None)
    s.start()
    row = ShortcutRow(s)
    qtbot.addWidget(row)
    assert "--toggle" in row.hint.text() and row.edit.isHidden()
    row.apply()
    assert s.settings.shortcut == "Ctrl+Alt+J"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_reports_the_shortcut_and_a_conflict(qtbot):
    calls, odd = [], "Ctrl+Alt+Shift+F22"  # on no real keyboard
    key, other = hotkey.WindowsHotkey(lambda: calls.append(1)), hotkey.WindowsHotkey(None)
    key.grab(odd)
    try:
        with pytest.raises(HotkeyError, match="already uses"):
            other.grab(odd)
        # What Windows does when the keys are pressed; nothing is typed.
        key.user32.PostThreadMessageW(threading.get_native_id(), hotkey.WM_HOTKEY, hotkey.ID, 0)
        qtbot.waitUntil(lambda: calls == [1])
    finally:
        key.release()
    other.grab(odd)  # free again
    other.release()


class FakeX11:
    """Just enough of libX11."""

    def __init__(self, taken=False):
        self.taken, self.grabs, self.events, self.closed = taken, [], [], 0
        self.handler = None

    def XOpenDisplay(self, name):
        return 1

    def XDefaultRootWindow(self, d):
        return 7

    def XStringToKeysym(self, name):
        self.name = name
        return 5

    def XKeysymToKeycode(self, d, sym):
        return 44

    def XSetErrorHandler(self, handler):
        old, self.handler = self.handler, handler
        return old

    def XGrabKey(self, d, code, mods, *rest):
        self.grabs.append(mods)
        if self.taken:
            error = XErrorEvent(error=10)
            cast(self.handler, XErrorHandler)(None, error)

    def XkbSetDetectableAutoRepeat(self, *a): ...
    def XSync(self, *a): ...

    def XConnectionNumber(self, d):
        return self.fd

    def XPending(self, d):
        return len(self.events)

    def XNextEvent(self, d, event):
        c_int.from_buffer(event._obj).value = self.events.pop(0)

    def XCloseDisplay(self, d):
        self.closed += 1


def test_x11_grabs_with_any_lock_key_and_counts_a_held_key_once(qtbot):
    import socket

    x, calls = FakeX11(), []
    with socket.socket() as s:
        x.fd = s.fileno()
        key = X11Hotkey(lambda: calls.append(1), x)
        key.grab("Ctrl+Alt+J")
        assert x.name == b"j" and x.grabs == [12, 14, 28, 30] and x.handler is None
        x.events = [2, 2, 2, 3, 2]
        key.read()
        qtbot.waitUntil(lambda: len(calls) == 2)
        key.release()
    assert x.closed == 1
    with pytest.raises(HotkeyError, match="already uses"):
        X11Hotkey(None, FakeX11(taken=True)).grab("Ctrl+Alt+J")


def test_the_shortcut_opens_the_bar_ready_to_type_and_closes_it(desk, qtbot):  # noqa: F811
    bar = desk.window
    bar._pointer_inside = lambda: False
    bar.call()
    qtbot.waitUntil(bar.isActiveWindow)
    assert bar.opened and QApplication.focusWidget() is bar.quick
    bar._decide()
    assert bar.opened  # the mouse is elsewhere, but the user is about to type
    qtbot.keyClicks(bar.quick, "hi")
    bar.call()
    assert not bar.opened and not bar.called
    qtbot.waitUntil(lambda: bar.height() < 10)
    bar.open_bar("Tasks", focus=False)  # opened with the mouse: the shortcut takes the keyboard
    bar.isActiveWindow = lambda: False
    bar.call()
    assert bar.opened and bar.page == "Tasks"
    bar.call()  # still no keyboard, so the system refused: close anyway
    assert not bar.opened


def test_toggle_reaches_the_running_copy(qtbot, tmp_path):
    assert not remote.send_toggle(tmp_path, 200)
    r, calls = remote.Remote(tmp_path), []
    r.toggled.connect(lambda: calls.append(1))
    assert r.listen()
    try:
        code = ("import sys; from pathlib import Path; from jmo.platform.remote import send_toggle;"
                " sys.exit(0 if send_toggle(Path(sys.argv[1])) else 1)")
        p = subprocess.Popen([sys.executable, "-c", code, str(tmp_path)])
        qtbot.waitUntil(lambda: calls == [1] and p.poll() == 0, timeout=15000)
        s = remote.QLocalSocket()
        s.connectToServer(remote.address(tmp_path))
        s.write(b"rubbish")
        qtbot.waitUntil(lambda: s.state() == s.LocalSocketState.UnconnectedState)
        assert calls == [1]
    finally:
        r.close()


def test_the_edit_field_gives_text_that_can_be_parsed(qtbot):
    s, _ = make()
    row = ShortcutRow(s)
    qtbot.addWidget(row)
    qtbot.keyClick(row.edit, Qt.Key.Key_F9, Qt.KeyboardModifier.ControlModifier)
    row.apply()
    assert s.key.now == "Ctrl+F9"
