from datetime import timedelta

from PySide6.QtCore import QDateTime
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QCheckBox, QComboBox, QDateTimeEdit, QHBoxLayout, QLineEdit

from jmo.ui.panels import ListPage, add_row, friendly
from jmo.ui.theme import shade

REPEATS = {"Doesn't repeat": None, "Daily": "daily", "Weekdays": "weekdays", "Weekly": "weekly"}


class TasksPage(ListPage):
    title, new_text = "Tasks", "+ New task"
    empty = "Nothing to do. Enjoy it!"

    def __init__(self, tasks, now):
        self.tasks, self.now = tasks, now
        self.show_done = QCheckBox("Show finished")
        super().__init__()
        self.show_done.toggled.connect(self.refresh)
        self.top.insertWidget(1, self.show_done)

    def build(self) -> None:
        self.name = QLineEdit(placeholderText="What needs doing?")
        self.name.returnPressed.connect(self.save)
        self.has_due = QCheckBox("Due")
        self.due = QDateTimeEdit(calendarPopup=True, displayFormat="ddd d MMM yyyy  HH:mm")
        self.has_due.toggled.connect(self.due.setEnabled)
        self.repeat = QComboBox()
        self.repeat.addItems(REPEATS)
        when = QHBoxLayout()
        when.addWidget(self.has_due)
        when.addWidget(self.due, 1)
        when.addWidget(self.repeat)
        self.form.addWidget(self.name)
        self.form.addLayout(when)

    def rows(self) -> None:
        now = self.now()
        for t in self.tasks.list(self.show_done.isChecked()):
            if not self.shows(t.id):
                continue
            late = t.due and not t.done and t.due < now
            details = [f"{'late, was due' if late else 'due'} {friendly(t.due, now)}"] if t.due else []
            details += [t.repeat] if t.repeat else []
            item = add_row(self.items, t.id, "\n".join([t.title, *[", ".join(details)] * bool(
                details)]), t.done)
            if late:
                item.setForeground(QColor(shade("#b3261e")))
            if t.done:
                font = item.font()
                font.setStrikeOut(True)
                item.setFont(font)

    def toggle(self, id, on) -> None:
        if not on:
            self.tasks.reopen(id)
            return
        self.tasks.complete(id)
        if id == self.editing:
            self.close_editor()
        left = len(self.tasks.list())
        self.reacted.emit("proud", f"Done! {left} to go." if left
                          else "Done! Everything is finished!")

    def load(self, id) -> None:
        task = self.tasks.get(id) if id is not None else None
        due = task.due if task else None
        self.name.setText(task.title if task else "")
        self.has_due.setChecked(due is not None)
        self.due.setEnabled(due is not None)
        when = due or (self.now() + timedelta(hours=1)).replace(minute=0)
        self.due.setDateTime(QDateTime(when.year, when.month, when.day, when.hour, when.minute, 0))
        self.repeat.setCurrentIndex(list(REPEATS.values()).index(task.repeat if task else None))
        self.repeat.setEnabled(task is None)  # fixed once a task exists

    def store(self, id) -> str:
        title = self.name.text()
        due = self.due.dateTime().toPython() if self.has_due.isChecked() else None
        if id is None:
            self.tasks.add(title, due, REPEATS[self.repeat.currentText()])
            return "Added to the list!"
        self.tasks.update(id, title, due, clear_due=due is None)
        return "Task updated!"

    def remove(self, id) -> None:
        self.tasks.delete(id)
