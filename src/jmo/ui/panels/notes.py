from PySide6.QtWidgets import QLineEdit, QPlainTextEdit

from jmo.ui.panels import ListPage, add_row, friendly


class NotesPage(ListPage):
    title, new_text = "Notes", "+ New note"
    empty = "No notes here yet."

    def __init__(self, notes, now):
        self.notes, self.now = notes, now
        self.search = QLineEdit(placeholderText="Search", clearButtonEnabled=True)
        super().__init__()
        self.search.textChanged.connect(self.refresh)
        self.top.insertWidget(1, self.search)

    def build(self) -> None:
        self.text = QPlainTextEdit(placeholderText="Write a note...", tabChangesFocus=True)
        self.text.setMaximumHeight(120)
        self.tags = QLineEdit(placeholderText="Tags, separated by commas (optional)")
        self.form.addWidget(self.text)
        self.form.addWidget(self.tags)

    def rows(self) -> None:
        query = self.search.text().strip()
        for n in self.notes.search(query, 100) if query else self.notes.list(500):
            if self.shows(n.id):
                first = n.text.strip().splitlines()[0]
                first = first if len(first) <= 90 else first[:89] + "…"
                tags = "".join(f"   #{t}" for t in n.tags)
                add_row(self.items, n.id, f"{first}\n{friendly(n.updated_at, self.now())}{tags}")

    def load(self, id) -> None:
        note = self.notes.get(id) if id is not None else None
        self.text.setPlainText(note.text if note else "")
        self.tags.setText(", ".join(note.tags) if note else "")

    def store(self, id) -> str:
        text, tags = self.text.toPlainText(), [t for t in self.tags.text().split(",") if t.strip()]
        if id is None:
            self.notes.add(text, tags)
            return "Noted and filed!"
        self.notes.update(id, text, tags)
        return "Paperwork updated!"

    def remove(self, id) -> None:
        self.notes.delete(id)
