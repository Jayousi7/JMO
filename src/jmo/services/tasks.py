"""Checklist with due dates and repeating tasks."""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from jmo.db import clean_text, fetch
from jmo.services import Clock, dump, from_wall, load, local_zone, to_local

REPEATS = ("daily", "weekdays", "weekly")


@dataclass(frozen=True)
class Task:
    id: int
    title: str
    due: datetime | None
    repeat: str | None
    done: bool
    created_at: datetime
    completed_at: datetime | None


class TasksService:
    def __init__(self, conn: sqlite3.Connection, now: Clock):
        self._conn, self._now = conn, now

    def add(self, title: str, due: datetime | None = None, repeat: str | None = None) -> Task:
        """Add a task. A naive `due` is taken as local time."""
        if repeat is not None and repeat not in REPEATS:
            raise ValueError(f"Repeat must be one of: {', '.join(REPEATS)}.")
        title, due_text = clean_text(title, "A task title"), self._due_text(due)
        with self._conn:
            return self.get(self._insert(title, due_text, repeat))

    def update(self, id: int, title: str | None = None, due: datetime | None = None,
               clear_due: bool = False) -> Task:
        """Change what is given; `clear_due` removes the due date."""
        row = fetch(self._conn, "tasks", id)
        title = row["title"] if title is None else clean_text(title, "A task title")
        due_text = row["due"] if due is None else self._due_text(due)
        if clear_due:
            due_text = None
        with self._conn:
            self._conn.execute(
                "UPDATE tasks SET title = ?, due = ? WHERE id = ?", (title, due_text, id)
            )
            # Once edited it is the user's own, so reopening its predecessor must not remove it.
            self._conn.execute("UPDATE tasks SET next_id = NULL WHERE next_id = ?", (id,))
        return self.get(id)

    def complete(self, id: int) -> Task:
        """Mark done and return it; a repeating task also gets its next occurrence."""
        row = fetch(self._conn, "tasks", id)
        if row["completed_at"] is None:
            next_id, now = row["next_id"], self._now()
            next_due = self._next_due(row, now) if row["repeat"] and next_id is None else None
            with self._conn:
                if next_due:
                    next_id = self._insert(row["title"], dump(next_due), row["repeat"])
                self._conn.execute(
                    "UPDATE tasks SET completed_at = ?, next_id = ? WHERE id = ?",
                    (dump(now), next_id, id),
                )
        return self.get(id)

    def reopen(self, id: int) -> Task:
        """Undo complete(), including the next occurrence if that is still untouched."""
        row = fetch(self._conn, "tasks", id)
        if row["completed_at"] is not None:
            with self._conn:
                self._conn.execute("UPDATE tasks SET completed_at = NULL WHERE id = ?", (id,))
                self._conn.execute(
                    "DELETE FROM tasks WHERE id = ? AND completed_at IS NULL", (row["next_id"],)
                )
        return self.get(id)

    def delete(self, id: int) -> None:
        fetch(self._conn, "tasks", id)
        with self._conn:
            self._conn.execute("DELETE FROM tasks WHERE id = ?", (id,))

    def get(self, id: int) -> Task:
        return self._task(fetch(self._conn, "tasks", id))

    def list(self, include_done: bool = False) -> list[Task]:
        """Open tasks by due date (undated last), then done ones, latest first."""
        where = "" if include_done else "WHERE completed_at IS NULL"
        rows = self._conn.execute(
            f"SELECT * FROM tasks {where} ORDER BY completed_at IS NOT NULL,"
            " completed_at DESC, due IS NULL, due, id"
        )
        return [self._task(row) for row in rows]

    def _insert(self, title: str, due: str | None, repeat: str | None) -> int:
        return self._conn.execute(
            "INSERT INTO tasks (title, due, repeat, created_at) VALUES (?, ?, ?, ?)",
            (title, due, repeat, dump(self._now())),
        ).lastrowid

    def _due_text(self, due: datetime | None) -> str | None:
        if due is None:
            return None
        if not isinstance(due, datetime):
            raise ValueError("The due date must be a date and time.")  # noqa: TRY004
        zone = local_zone(self._now())
        try:
            instant = due.astimezone(UTC) if due.tzinfo else from_wall(due, zone)
            to_local(instant, zone)  # must be readable again later
        except (OverflowError, OSError):
            raise ValueError("The due date is out of range.") from None
        return dump(instant)

    def _next_due(self, row: sqlite3.Row, now: datetime) -> datetime:
        """First occurrence after both the old due time and now, at the same wall time.

        Without a due time, the next occurrence is due at the end of its day.
        """
        zone, today = local_zone(now), now.replace(tzinfo=None)
        due = load(row["due"], zone)
        wall = due.replace(tzinfo=None) if due else datetime.combine(today, time(23, 59))
        step = timedelta(days=7 if row["repeat"] == "weekly" else 1)
        if due and wall < today:
            wall += step * max(0, (today - wall) // step - 1)  # skip long overdue stretches
        while True:
            wall += step
            if row["repeat"] == "weekdays" and wall.weekday() > 4:
                continue
            if (instant := from_wall(wall, zone)) > now:
                return instant

    def _task(self, row: sqlite3.Row) -> Task:
        zone = local_zone(self._now())
        return Task(
            row["id"],
            row["title"],
            load(row["due"], zone),
            row["repeat"],
            row["completed_at"] is not None,
            load(row["created_at"], zone),
            load(row["completed_at"], zone),
        )
