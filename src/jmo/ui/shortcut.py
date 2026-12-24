"""The global shortcut that opens the bar, and its line in Settings."""

import subprocess
import sys

from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QKeySequenceEdit, QLabel, QVBoxLayout, QWidget

from jmo.platform import hotkey
from jmo.platform.autostart import command
from jmo.platform.hotkey import HotkeyError


class Shortcut:
    def __init__(self, settings, pressed, create=hotkey.create):
        self.settings = settings
        self.key = create(pressed)  # None where the system doesn't allow it
        self.held = self.error = ""

    def start(self) -> None:
        try:
            self.use(self.settings.shortcut)
        except HotkeyError as e:
            self.error = str(e)

    def use(self, text: str) -> None:
        """Switch to another shortcut, or to none. A refused one leaves the old one working."""
        if self.key is None or text == self.held:
            return
        before = self.held
        self.release()
        try:
            if text:
                self.key.grab(text)
        except HotkeyError:
            if before:
                try:
                    self.key.grab(before)
                    self.held = before
                except HotkeyError:
                    pass
            raise
        self.held, self.error = text, ""

    def release(self) -> None:
        if self.key and self.held:
            self.key.release()
        self.held = ""


def toggle_command() -> str:
    frozen = getattr(sys, "frozen", False)
    return subprocess.list2cmdline([*command(), "--toggle"]) if frozen else "jmo --toggle"


class ShortcutRow(QWidget):
    title = "Open with"

    def __init__(self, shortcut: Shortcut):
        super().__init__()
        self.shortcut = shortcut
        self.edit = QKeySequenceEdit(clearButtonEnabled=True)
        self.edit.setMaximumSequenceLength(1)
        self.hint = QLabel(objectName="hint", wordWrap=True)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.edit)
        box.addWidget(self.hint)
        if shortcut.key is None:
            self.edit.hide()
            self.hint.setText("JMO can't set a shortcut on this desktop. In your system's keyboard "
                              f"settings, bind a key to this command: {toggle_command()}")
        self.refresh()

    def refresh(self) -> None:
        self.edit.setKeySequence(QKeySequence(self.shortcut.settings.shortcut))
        if self.shortcut.key:
            self.hint.setText(self.shortcut.error)
            self.hint.setVisible(bool(self.shortcut.error))

    def apply(self) -> None:
        """Raises HotkeyError, with a message for the user."""
        if self.shortcut.key:
            text = self.edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
            if text == self.shortcut.settings.shortcut:
                self.shortcut.start()  # still taken? That must not block the other settings
            else:
                self.shortcut.use(text)
                self.shortcut.settings.shortcut = text
            self.refresh()
