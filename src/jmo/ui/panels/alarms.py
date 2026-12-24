from datetime import timedelta

from PySide6.QtCore import QDate, QTime
from PySide6.QtWidgets import (
    QCheckBox,
    QDateEdit,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QTimeEdit,
)

from jmo.ui.panels import ListPage, add_row, friendly

DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def describe(alarm, now) -> str:
    named = {(0, 1, 2, 3, 4): "weekdays", (5, 6): "weekends", tuple(range(7)): "every day"}
    repeat = named.get(tuple(alarm.days)) or ", ".join(DAYS[d] for d in alarm.days)
    if alarm.snooze_until:
        status = f"snoozed until {alarm.snooze_until:%H:%M}"
    elif alarm.enabled and alarm.next_at:
        status = f"next: {friendly(alarm.next_at, now)}"
    else:
        status = "off"
    title = f"{alarm.time}   {alarm.label}".rstrip()
    return f"{title}\n{repeat + ', ' if repeat else ''}{status}"


class AlarmsPage(ListPage):
    title, new_text = "Alarms", "+ New alarm"
    empty = "No alarms set."

    def __init__(self, alarms, now):
        self.alarms, self.now = alarms, now
        super().__init__()
        self.items.setObjectName("switches")

    def build(self) -> None:
        self.time = QTimeEdit(displayFormat="HH:mm")
        self.label = QLineEdit(placeholderText="Label (optional)", maxLength=80)
        self.label.returnPressed.connect(self.save)
        top, days, dated = QHBoxLayout(), QHBoxLayout(), QHBoxLayout()
        top.addWidget(self.time)
        top.addWidget(self.label, 1)
        self.days = []
        for name in DAYS:
            day = QPushButton(name, checkable=True, autoDefault=False)
            day.toggled.connect(self._sync)
            self.days.append(day)
            days.addWidget(day)
        self.on_date = QCheckBox("Only on")
        self.on_date.toggled.connect(self._sync)
        self.date = QDateEdit(calendarPopup=True, displayFormat="ddd d MMM yyyy")
        dated.addWidget(self.on_date)
        dated.addWidget(self.date, 1)
        for line in (top, days, dated):
            self.form.addLayout(line)

    def _sync(self) -> None:
        """An alarm has either repeating days or one date."""
        repeating = any(d.isChecked() for d in self.days)
        self.on_date.setEnabled(not repeating)
        self.date.setEnabled(self.on_date.isChecked() and not repeating)
        for d in self.days:
            d.setEnabled(not self.on_date.isChecked())

    def rows(self) -> None:
        for a in self.alarms.list():
            if self.shows(a.id):
                add_row(self.items, a.id, describe(a, self.now()), a.enabled)

    def toggle(self, id, on) -> None:
        self.alarms.set_enabled(id, on)

    def load(self, id) -> None:
        a = self.alarms.get(id) if id is not None else None
        for d in self.days:
            d.setChecked(False)
        self.on_date.setChecked(bool(a and a.date))
        soon, today = self.now() + timedelta(hours=1), self.now().date()
        self.time.setTime(QTime.fromString(a.time, "HH:mm") if a else QTime(soon.hour, 0))
        self.label.setText(a.label if a else "")
        for d in a.days if a else ():
            self.days[d].setChecked(True)
        self.date.setDate(QDate.fromString(a.date, "yyyy-MM-dd") if a and a.date
                          else QDate(today.year, today.month, today.day))
        self._sync()

    def store(self, id) -> str:
        fields = {
            "time": self.time.time().toString("HH:mm"),
            "label": self.label.text().strip(),
            "date": self.date.date().toString("yyyy-MM-dd") if self.on_date.isChecked() else None,
            "days": [i for i, d in enumerate(self.days) if d.isChecked()],
        }
        saved = self.alarms.add(**fields) if id is None else self.alarms.update(id, **fields)
        if not saved.next_at:
            return "Saved. That alarm is off."
        return f"I'll ring {friendly(saved.next_at, self.now())}!"

    def remove(self, id) -> None:
        self.alarms.delete(id)
