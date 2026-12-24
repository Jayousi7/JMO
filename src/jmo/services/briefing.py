"""The morning briefing: what today holds, built only from what is saved. No AI involved."""

import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timedelta

from jmo.services import Clock, local_zone, to_local

LATEST_HOUR = 21  # after this the day is nearly gone, so wait for tomorrow
AT_PC = 60  # seconds since the last key press or mouse move that still count as being there
SETTLE = 5  # checks in a row with someone there, so one bump of the desk is not enough
KEY = "briefing_shown"


def _short(text: str, most: int = 20) -> str:
    text = " ".join(text.split())
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def _some(items: list[str], most: int) -> str:
    more = len(items) - most
    return ", ".join(items[:most]) + (f" and {more} more" if more > 0 else "")


def _count(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _hello(now: datetime) -> str:
    if now.hour < 5:
        return "Hello, night owl!"
    if now.hour < 12:
        return "Beep! Good morning!"
    return "Beep! Good afternoon!" if now.hour < 18 else "Beep! Good evening!"


class BriefingService:
    """`idle` tells how many seconds ago the user last touched the PC."""

    def __init__(self, conn: sqlite3.Connection, settings, tasks, alarms, focus, now: Clock,
                 idle: Callable[[], float]):
        self._conn, self.settings, self.now, self.idle = conn, settings, now, idle
        self.tasks, self.alarms, self.focus = tasks, alarms, focus
        self.there = 0

    def check(self, free: bool = True) -> bool:
        """Call every second. True when it is time to show today's briefing."""
        self.there = self.there + 1 if self.idle() < AT_PC else 0
        return (free and self.settings.briefing and self.there >= SETTLE
                and self._good_hour() and not self._shown())

    def mark_shown(self) -> None:
        if self._good_hour():  # a look at 2 at night is not the morning's briefing
            with self._conn:
                self._conn.execute("REPLACE INTO meta VALUES (?, ?)",
                                   (KEY, self.now().date().isoformat()))

    def text(self) -> str:
        """At most five lines, kept short because each may wrap in the speech bubble."""
        late, today, alarms = self._plans()
        lines = [_hello(self.now())]
        if late:
            lines.append("Overdue: " + _some([_short(t.title) for t in late], 2))
        if today:
            # 23:59 means "some time that day"
            named = [_short(t.title) + ("" if f"{t.due:%H:%M}" == "23:59" else f" {t.due:%H:%M}")
                     for t in today]
            lines.append("Today: " + _some(named, 2))
        if alarms:
            named = [f"{when:%H:%M} {_short(label)}".rstrip() for when, label in alarms]
            lines.append("Alarms: " + _some(named, 2))
        if len(lines) == 1:
            lines.append("Nothing due and no alarms ahead today. Enjoy it!")
        if proud := self._yesterday():
            lines.append(proud)
        return "\n".join(lines)

    def summary(self) -> str:
        """One line, for the bar."""
        late, today, alarms = self._plans()
        parts = [f"{len(late)} overdue"] * bool(late)
        parts += [f"{len(today)} due today"] * bool(today)
        parts += [_count(len(alarms), "alarm")] * bool(alarms)
        return f"{', '.join(parts) or 'Nothing due today'}.  /today shows more"

    def _plans(self) -> tuple[list, list, list[tuple[datetime, str]]]:
        """Overdue tasks, tasks due today and the alarms still to ring today."""
        now = self.now()
        day, zone = now.date(), local_zone(now)
        dated = [t for t in self.tasks.list() if t.due]
        rings = [(to_local(when, zone), a.label) for a in self.alarms.list() if a.enabled
                 for when in {a.next_at, a.snooze_until} if when and when > now]
        return ([t for t in dated if t.due.date() < day],
                [t for t in dated if t.due.date() == day],
                sorted(r for r in rings if r[0].date() == day))

    def _yesterday(self) -> str:
        day = self.now().date() - timedelta(days=1)
        done = sum(1 for t in self.tasks.list(include_done=True)
                   if t.completed_at and t.completed_at.date() == day)
        minutes = self.focus.day(1).minutes
        did = [f"{_count(done, 'task')} done"] * bool(done)
        did += [_count(minutes, "focus minute")] * bool(minutes)
        return f"Yesterday: {', '.join(did)}. Yay!" if did else ""

    def _good_hour(self) -> bool:
        now = self.now()
        return f"{now:%H:%M}" >= self.settings.briefing_from and now.hour < LATEST_HOUR

    def _shown(self) -> bool:
        row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (KEY,)).fetchone()
        try:
            ahead = (date.fromisoformat(row[0]) - self.now().date()).days if row else -1
        except ValueError:
            return False
        # "Tomorrow" was shown after flying west. Further ahead means the clock was wrong.
        return ahead in (0, 1)
