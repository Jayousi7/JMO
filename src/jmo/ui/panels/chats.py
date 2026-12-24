from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu

from jmo.ui.panels import ID, Page, friendly


class ChatsPage(Page):
    """Earlier chats, newest first."""

    chosen = Signal(int)
    removed = Signal(int)

    def __init__(self, memory, now):
        super().__init__()
        self.memory, self.now = memory, now
        self.search = QLineEdit(placeholderText="Search your chats", clearButtonEnabled=True)
        self.search.textChanged.connect(self.refresh)
        self.items = QListWidget(wordWrap=True)
        self.items.itemClicked.connect(lambda item: self.chosen.emit(item.data(ID)))
        self.items.itemActivated.connect(lambda item: self.chosen.emit(item.data(ID)))
        self.items.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.items.customContextMenuRequested.connect(self._menu)
        self.hint = QLabel(objectName="hint")
        for w in (self.search, self.items, self.hint):
            self.box.addWidget(w)

    def refresh(self) -> None:
        self.items.clear()
        for chat in self.memory.chats(self.search.text()):
            here = "  (this chat)" if chat.id == self.memory.chat else ""
            item = QListWidgetItem(f"{chat.title}{here}\n{friendly(chat.updated_at, self.now())}")
            item.setData(ID, chat.id)
            self.items.addItem(item)
        self.hint.setText("Click a chat to continue it, right-click to delete it."
                          if self.items.count() else "No chats found.")

    def _menu(self, at: QPoint) -> None:
        if item := self.items.itemAt(at):
            id, menu = item.data(ID), QMenu(self)
            menu.addAction("Delete this chat for good", lambda: self.remove(id))
            menu.exec(self.items.viewport().mapToGlobal(at))

    def remove(self, id: int) -> None:
        self.removed.emit(id)
        self.refresh()
