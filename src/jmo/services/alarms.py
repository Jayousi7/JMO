"""One-off and repeating alarms, polled with check().

The next occurrence is stored as a wall time and turned into an instant only when compared, so
alarms follow DST and system time zone changes. It advances in the same transaction that reports
it, which is what makes every occurrence fire once, even across restarts.
"""

import json
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from zoneinfo import ZoneInfo

from jmo.db import clean_text, fetch
from jmo.services import Clock, dump, from_wall, load, local_zone, to_local

MISSED_AFTER = timedelta(minutes=2)
MAX_SNOOZE = 24 * 60


@dataclass(frozen=True)
class Alarm:
    id: int
    time: str
    label: str
    date: str | None
    days: list[int]
    enabled: bool
    tz: str  # IANA name, or '' for system local time
    next_at: datetime | None  # next regular occurrence, ignoring any snooze
    snooze_until: datetime | None


@dataclass(frozen=True)
class DueAlarm:
    alarm: Alarm  # as it is after firing: a finished one-off is already disabled
    scheduled_for: datetime
    missed: bool


def _clean_time(value: str) -> str:
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", value.strip(), re.ASCII) if value else None
    if not match or int(match[1]) > 23 or int(match[2]) > 59:
        raise ValueError(f"The time must look like 07:30 (24-hour), not {value!r}.")
    return f"{int(match[1]):02}:{match[2]}"


def _clean_date(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        raise ValueError(f"The date must look like 2026-01-31, not {value!r}.") from None


def _clean_days(days: Iterable[int] | None) -> list[int]:
    days = list(days or ())
    if any(type(day) is not int or not 0 <= day <= 6 for day in days):
        raise ValueError("Days must be numbers from 0 (Monday) to 6 (Sunday).")
    return sorted(set(days))


class AlarmsService:
    def __init__(self, conn: sqlite3.Connection, now: Clock, tz: ZoneInfo | None = None):
        self._conn, self._now, self._tz = conn, now, tz

    def add(
        self, time: str, label: str = "", date: str | None = None, days: Iterable[int] = ()
    ) -> Alarm:
        time, date, days = _clean_time(time), _clean_date(date), _clean_days(days)
        next_wall = self._first(time, date, days, self._own_zone())
        with self._conn:
            cursor = self._conn.execute(
                "INSERT INTO alarms (time, label, date, days, tz, enabled, next_wall)"
                " VALUES (?, ?, ?, ?, ?, 1, ?)",
                (time, self._label(label), date, json.dumps(days), self._own_key(), next_wall),
            )
        return self.get(cursor.lastrowid)

    def update(self, id: int, **fields) -> Alarm:
        """Change time, label, date, days or enabled.

        Setting a date clears the days and the other way round. Rescheduling drops a pending
        snooze and turns the alarm on, unless `enabled` says otherwise.
        """
        row = fetch(self._conn, "alarms", id)
        if unknown := fields.keys() - {"time", "label", "date", "days", "enabled"}:
            raise ValueError(f"Alarms have no field called {', '.join(sorted(unknown))}.")
        label = self._label(fields["label"]) if "label" in fields else row["label"]
        clock = _clean_time(fields["time"]) if "time" in fields else row["time"]
        day = _clean_date(fields["date"]) if "date" in fields else row["date"]
        days = _clean_days(fields["days"]) if "days" in fields else json.loads(row["days"])
        if fields.get("date") and "days" not in fields:
            days = []
        if fields.get("days") and "date" not in fields:
            day = None

        rescheduled = (clock, day, days) != (row["time"], row["date"], json.loads(row["days"]))
        enabled = bool(fields.get("enabled", rescheduled or row["enabled"]))
        next_wall, snooze, tz = row["next_wall"], row["snooze_until"], row["tz"]
        if rescheduled or enabled != bool(row["enabled"]):
            snooze, tz = None, self._own_key()
            if day and days:
                raise ValueError("Choose either a date or repeating days, not both.")
            next_wall = self._first(clock, day, days, self._own_zone()) if enabled else None
        with self._conn:
            self._conn.execute(
                "UPDATE alarms SET time = ?, label = ?, date = ?, days = ?, tz = ?, enabled = ?,"
                " next_wall = ?, snooze_until = ? WHERE id = ?",
                (clock, label, day, json.dumps(days), tz, enabled, next_wall, snooze, id),
            )
        return self.get(id)

    def set_enabled(self, id: int, enabled: bool) -> Alarm:
        return self.update(id, enabled=enabled)

    def delete(self, id: int) -> None:
        fetch(self._conn, "alarms", id)
        with self._conn:
            self._conn.execute("DELETE FROM alarms WHERE id = ?", (id,))

    def get(self, id: int) -> Alarm:
        return self._alarm(fetch(self._conn, "alarms", id))

    def list(self) -> list[Alarm]:
        return [self._alarm(r) for r in self._conn.execute("SELECT * FROM alarms ORDER BY time, id")]

    def snooze(self, id: int, minutes: int = 5) -> Alarm:
        """Ring again `minutes` from now, on top of the regular schedule."""
        fetch(self._conn, "alarms", id)
        if not isinstance(minutes, int | float) or not 0 < minutes <= MAX_SNOOZE:
            raise ValueError(f"Snooze must be between 1 and {MAX_SNOOZE} minutes.")
        until = self._now().astimezone(UTC) + timedelta(minutes=minutes)
        with self._conn:
            self._conn.execute(
                "UPDATE alarms SET snooze_until = ?, enabled = 1 WHERE id = ?", (dump(until), id)
            )
        return self.get(id)

    def dismiss(self, id: int) -> Alarm:
        """Cancel a pending snooze; the regular schedule stays."""
        fetch(self._conn, "alarms", id)
        with self._conn:
            self._conn.execute(
                "UPDATE alarms SET snooze_until = NULL, enabled = next_wall IS NOT NULL"
                " WHERE id = ?",
                (id,),
            )
        return self.get(id)

    def check(self) -> "list[DueAlarm]":
        """Alarms that became due since the last call, each occurrence exactly once."""
        now = self._now().astimezone(UTC)
        fired: list[tuple[int, datetime]] = []
        with self._conn:
            for row in self._conn.execute("SELECT * FROM alarms WHERE enabled").fetchall():
                zone, next_wall, due = self._zone(row["tz"]), row["next_wall"], []
                if next_wall:
                    wall, days = datetime.fromisoformat(next_wall), json.loads(row["days"])
                    if from_wall(wall, zone) <= now:
                        latest, next_wall = self._advance(wall, days, zone, now)
                        due.append(from_wall(latest, zone))
                if row["snooze_until"] and (until := load(row["snooze_until"], UTC)) <= now:
                    due.append(until)
                if due:
                    self._conn.execute(
                        "UPDATE alarms SET next_wall = ?, snooze_until = NULL, enabled = ?"
                        " WHERE id = ?",
                        (next_wall, next_wall is not None, row["id"]),
                    )
                    fired.append((row["id"], max(due)))
        return [
            DueAlarm(alarm, to_local(at, self._zone(alarm.tz)), now - at > MISSED_AFTER)
            for alarm, at in ((self.get(id), at) for id, at in sorted(fired, key=lambda f: f[1]))
        ]

    def _advance(
        self, wall: datetime, days: "list[int]", zone: tzinfo | None, now: datetime
    ) -> tuple[datetime, str | None]:
        """Latest occurrence up to now (at least `wall`), and the first one after now."""
        if not days:
            return wall, None
        today = to_local(now, zone).date()
        latest = wall
        for back in range(8):
            candidate = datetime.combine(today - timedelta(days=back), wall.time())
            if candidate <= wall:
                break
            if candidate.weekday() in days and from_wall(candidate, zone) <= now:
                latest = candidate
                break
        start = max(today, latest.date() + timedelta(days=1))
        return latest, self._next_wall(wall.time(), days, zone, now, start)

    def _first(self, clock: str, day: str | None, days: "list[int]", zone: tzinfo | None) -> str:
        """First occurrence after now for a new or changed schedule."""
        if day and days:
            raise ValueError("Choose either a date or repeating days, not both.")
        now, at = self._now().astimezone(UTC), time.fromisoformat(clock)
        if day:
            wall = datetime.combine(date.fromisoformat(day), at)
            instant = from_wall(wall, zone)
            if instant <= now:
                raise ValueError(f"{day} {clock} has already passed.")
            return wall.isoformat()
        return self._next_wall(at, days, zone, now, to_local(now, zone).date())

    @staticmethod
    def _next_wall(
        at: time, days: "list[int]", zone: tzinfo | None, now: datetime, start: date
    ) -> str:
        for ahead in range(9):
            wall = datetime.combine(start + timedelta(days=ahead), at)
            if (not days or wall.weekday() in days) and from_wall(wall, zone) > now:
                return wall.isoformat()
        raise AssertionError("every weekday occurs within nine days")

    @staticmethod
    def _label(label: str) -> str:
        return clean_text(label, "The label") if label and label.strip() else ""

    def _own_key(self) -> str:
        return (self._tz.key or "") if self._tz else ""

    def _own_zone(self) -> tzinfo | None:
        return self._tz or local_zone(self._now())

    def _zone(self, key: str) -> tzinfo | None:
        """The zone an alarm was saved in, or local time if this PC lacks its tzdata."""
        if key and key != self._own_key():
            try:
                return ZoneInfo(key)
            except (LookupError, ValueError, OSError):
                pass
        return self._own_zone()

    def _alarm(self, row: sqlite3.Row) -> Alarm:
        zone, wall = self._zone(row["tz"]), row["next_wall"]
        return Alarm(
            row["id"],
            row["time"],
            row["label"],
            row["date"],
            json.loads(row["days"]),
            bool(row["enabled"]),
            row["tz"],
            to_local(from_wall(datetime.fromisoformat(wall), zone), zone) if wall else None,
            load(row["snooze_until"], zone),
        )
