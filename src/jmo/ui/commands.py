"""The / commands and the list of them that unfolds while typing one."""

from dataclasses import dataclass

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QListWidget, QListWidgetItem

from jmo.ui.panels import ID, Page


@dataclass(frozen=True)
class Command:
    name: str
    does: str
    takes: str = ""  # shown after the name
    needs: bool = False  # does nothing without it


COMMANDS = [
    Command("new", "Start a new chat"),
    Command("chats", "Go back to an earlier chat", "words"),
    Command("open", "Open an app", "app", True),
    Command("find", "Find a folder or app", "name", True),
    Command("task", "Add a task", "call mom tomorrow 5pm", True),
    Command("note", "Save a note", "text", True),
    Command("alarm", "Set an alarm", "7:30 weekdays swim", True),
    Command("focus", "Start a focus session, or stop it", "25 | stop"),
    Command("today", "What today holds"),
    Command("tasks", "Show your tasks"),
    Command("notes", "Show your notes"),
    Command("alarms", "Show your alarms"),
    Command("memory", "What I remember about you"),
    Command("settings", "Change how JMO looks and works"),
    Command("stop", "Stop the answer I'm writing"),
]
BY_NAME = {c.name: c for c in COMMANDS}


def split(line: str) -> tuple[str, str]:
    name, _, rest = line.strip().removeprefix("/").partition(" ")
    return name.lower(), rest.strip()


class CommandsPage(Page):
    picked = Signal(str)

    def __init__(self):
        super().__init__()
        self.items = QListWidget(objectName="commands")
        self.items.itemClicked.connect(lambda item: self.picked.emit(item.data(ID)))
        self.box.addWidget(self.items)

    def refresh(self) -> None: ...

    def wanted_height(self) -> int:
        row = max(24, self.items.sizeHintForRow(0))
        return 20 + row * max(1, min(10, self.items.count()))

    def show_matches(self, line: str) -> None:
        name, _ = split(line)
        self.items.clear()
        typing_name = " " not in line.strip("/ ") and not line.endswith(" ")
        for c in COMMANDS:
            if c.name.startswith(name) if typing_name else c.name == name:
                takes = f" <{c.takes}>" if c.takes else ""
                item = QListWidgetItem(f"/{c.name}{takes}   -   {c.does}")
                item.setData(ID, c.name)
                self.items.addItem(item)
        self.items.setCurrentRow(0)

    def move(self, step: int) -> None:
        if count := self.items.count():
            self.items.setCurrentRow((self.items.currentRow() + step) % count)

    def current(self) -> str:
        item = self.items.currentItem()
        return item.data(ID) if item else ""
