"""Shared base for the pages inside the top bar."""

from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

ID = Qt.ItemDataRole.UserRole
UNDO_MS = 6000


def friendly(when: datetime, now: datetime) -> str:
    days = (when.date() - now.date()).days
    named = {-1: "yesterday", 0: "today", 1: "tomorrow"}
    day = named.get(days) or (f"{when:%A}" if 1 < days < 7 else f"{when:%d %b %Y}")
    return f"{day} {when:%H:%M}"


def button(text: str, action: Callable, name: str = "") -> QPushButton:
    out = QPushButton(text, objectName=name)
    out.setAutoDefault(False)
    out.clicked.connect(lambda _=False: action())
    return out


def add_row(items: QListWidget, id: int, text: str, checked: bool | None = None):
    item = QListWidgetItem(text)
    item.setData(ID, id)
    if checked is not None:
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
    items.addItem(item)
    return item


class Page(QWidget):
    reacted = Signal(str, str)  # mood, line for the robot to say

    def __init__(self):
        super().__init__(objectName="page")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(4, 4, 4, 4)
        self.error = QLabel(objectName="error", wordWrap=True)
        self.error.hide()

    def attempt(self, action: Callable) -> bool:
        """Run a service call and show its message if it refuses."""
        try:
            action()
        except (ValueError, LookupError) as e:
            self.error.setText(str(e.args[0]) if e.args else "That didn't work.")
            self.error.show()
            return False
        self.error.hide()
        return True

    def refresh(self) -> None:
        raise NotImplementedError

    def apply_theme(self, skin) -> None:
        """Colors changed: redraw anything the style sheet doesn't cover."""

    def leave(self) -> None:
        """The page is no longer shown."""


class ListPage(Page):
    """A list of cards. Clicking one opens its editor; deleting can be undone for a moment."""

    title = empty = new_text = ""

    def __init__(self):
        super().__init__()
        self.editing: int | None = None
        self.deleting: int | None = None
        self.toggled = False
        top = QHBoxLayout()
        top.addWidget(QLabel(self.title, objectName="heading"), 1)
        self.top = top
        top.addWidget(button(self.new_text, self.start_new, "main"))
        self.items = QListWidget(wordWrap=True)
        self.items.itemClicked.connect(self._clicked)
        self.items.itemActivated.connect(lambda item: self.edit(item.data(ID)))
        self.items.itemChanged.connect(self._changed)
        delete_key = QShortcut(QKeySequence.StandardKey.Delete, self.items)
        delete_key.setContext(Qt.ShortcutContext.WidgetShortcut)
        delete_key.activated.connect(self._delete_current)
        self.nothing = QLabel(self.empty, objectName="hint", wordWrap=True,
                              alignment=Qt.AlignmentFlag.AlignCenter)
        self.editor = QWidget(objectName="editor")
        self.form = QVBoxLayout(self.editor)
        self.build()
        self.delete_button = button("Delete", self.delete)
        row = QHBoxLayout()
        row.addWidget(self.delete_button)
        row.addStretch()
        row.addWidget(button("Cancel", self.close_editor))
        row.addWidget(button("Save", self.save, "main"))
        self.form.addWidget(self.error)
        self.form.addLayout(row)
        self.undo_strip = QWidget(objectName="undo")
        undo = QHBoxLayout(self.undo_strip)
        undo.addWidget(QLabel("Deleted."), 1)
        undo.addWidget(button("Undo", self.undo, "main"))
        self.undo_timer = QTimer(self, interval=UNDO_MS, singleShot=True)
        self.undo_timer.timeout.connect(self.commit)
        self.box.addLayout(top)
        self.box.addWidget(self.nothing)
        self.box.addWidget(self.items, 1)
        self.box.addWidget(self.undo_strip)
        self.box.addWidget(self.editor)
        self.undo_strip.hide()
        self.close_editor()
        self.refresh()

    # What each page provides
    def build(self) -> None: ...  # add widgets to self.form
    def rows(self) -> None: ...  # add_row for every record self.shows()
    def load(self, id: int | None) -> None: ...  # fill the editor; None means blank
    def store(self, id: int | None) -> str: ...  # save it; returns the robot's line
    def remove(self, id: int) -> None: ...
    def toggle(self, id: int, on: bool) -> None: ...

    def shows(self, id: int) -> bool:
        return id != self.deleting

    def refresh(self) -> None:
        self.items.blockSignals(True)
        self.items.clear()
        self.rows()
        for i in range(self.items.count()):
            if self.items.item(i).data(ID) == self.editing:
                self.items.setCurrentRow(i)
        self.items.blockSignals(False)
        self.nothing.setVisible(self.items.count() == 0)
        self.items.setVisible(self.items.count() > 0)

    def _clicked(self, item) -> None:
        if not self.toggled:  # a click on the tick box is not a request to edit
            self.edit(item.data(ID))

    def _changed(self, item) -> None:
        id, on = item.data(ID), item.checkState() == Qt.CheckState.Checked
        self.toggled = True
        self.attempt(lambda: self.toggle(id, on))
        QTimer.singleShot(0, self, self._after_toggle)  # not while the list handles the click

    def _after_toggle(self) -> None:
        self.toggled = False
        self.refresh()

    def edit(self, id: int) -> None:
        if self.attempt(lambda: self.load(id)):
            self.editing = id
            self.delete_button.show()
            self.editor.show()

    def start_new(self) -> None:
        self.close_editor()
        self.editor.show()
        self.editor.nextInFocusChain().setFocus()

    def close_editor(self) -> None:
        self.editing = None
        self.items.setCurrentRow(-1)
        self.load(None)
        self.error.hide()
        self.delete_button.hide()
        self.editor.hide()

    def save(self) -> None:
        said = []
        if self.attempt(lambda: said.append(self.store(self.editing))):
            self.close_editor()
            self.refresh()
            self.reacted.emit("print", said[0])

    def _delete_current(self) -> None:
        if item := self.items.currentItem():
            self.editing = item.data(ID)
            self.delete()

    def delete(self) -> None:
        if self.editing is None:
            return
        self.commit()
        self.deleting = self.editing
        self.close_editor()
        self.undo_strip.show()
        self.undo_timer.start()
        self.refresh()

    def undo(self) -> None:
        self.deleting = None
        self.undo_timer.stop()
        self.undo_strip.hide()
        self.refresh()

    def commit(self) -> None:
        """Really delete what was waiting for a possible undo."""
        id, self.deleting = self.deleting, None
        self.undo_timer.stop()
        self.undo_strip.hide()
        if id is not None:
            try:
                self.remove(id)
            except LookupError:
                pass  # already gone, for example deleted in the chat

    leave = commit
