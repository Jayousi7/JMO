from PySide6.QtWidgets import QLineEdit

from jmo.ui.panels import ListPage, add_row


class MemoryPage(ListPage):
    title, new_text = "What I remember about you", "+ Add"
    empty = "Nothing yet. What you add here stays on this PC and helps me answer in the chat."

    def __init__(self, memory):
        self.memory = memory
        super().__init__()

    def build(self) -> None:
        self.text = QLineEdit(placeholderText="Something I should remember")
        self.text.returnPressed.connect(self.save)
        self.form.addWidget(self.text)

    def rows(self) -> None:
        for fact in self.memory.list():
            if self.shows(fact.id):
                add_row(self.items, fact.id, fact.text)

    def load(self, id) -> None:
        self.text.setText(self.memory.get(id).text if id is not None else "")

    def store(self, id) -> str:
        if id is None:
            self.memory.remember(self.text.text())
        else:
            self.memory.update(id, self.text.text())
        return "I'll remember that!"

    def remove(self, id) -> None:
        self.memory.forget(id)
