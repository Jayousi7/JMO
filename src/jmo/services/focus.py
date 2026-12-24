"""Work/break timer. The running phase is stored as its end time, so it survives restarts."""

import math
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Literal

from jmo.services import Clock, dump, from_wall, load, local_zone

MAX_MINUTES = 24 * 60


@dataclass(frozen=True)
class FocusState:
    phase: Literal["idle", "work", "break"]
    paused: bool
    remaining_seconds: int


@dataclass(frozen=True)
class FocusStats:
    sessions: int
    minutes: int


class FocusService:
    def __init__(self, conn: sqlite3.Connection, now: Clock):
        self._conn, self._now = conn, now

    def start(self, work_minutes: float = 25, break_minutes: float = 5) -> FocusState:
        """Start working, replacing any running session. A break of 0 minutes means no break."""
        numbers = all(isinstance(m, int | float) for m in (work_minutes, break_minutes))
        if not numbers or not 0 < work_minutes <= MAX_MINUTES:
            raise ValueError(f"Focus time must be between 1 and {MAX_MINUTES} minutes.")
        if not 0 <= break_minutes <= MAX_MINUTES:
            raise ValueError(f"The break must be between 0 and {MAX_MINUTES} minutes.")
        ends_at = self._utc() + timedelta(minutes=work_minutes)
        with self._conn:
            self._conn.execute(
                "REPLACE INTO focus_timer VALUES (1, 'work', ?, NULL, ?, ?)",
                (dump(ends_at), work_minutes * 60, break_minutes * 60),
            )
        return self.state()

    def pause(self) -> FocusState:
        row = self._running()
        if row["paused_seconds"] is None:
            with self._conn:
                self._conn.execute("UPDATE focus_timer SET paused_seconds = ?", (self._left(row),))
        return self.state()

    def resume(self) -> FocusState:
        row = self._running()
        if row["paused_seconds"] is not None:
            ends_at = self._utc() + timedelta(seconds=row["paused_seconds"])
            with self._conn:
                self._conn.execute(
                    "UPDATE focus_timer SET ends_at = ?, paused_seconds = NULL", (dump(ends_at),)
                )
        return self.state()

    def stop(self) -> FocusState:
        """Go idle. Unfinished work is not counted."""
        with self._conn:
            self._conn.execute("DELETE FROM focus_timer")
        return self.state()

    def tick(self) -> Literal["work_done", "break_done"] | None:
        """Advance at most one phase. A break starts when work ended, not when that was noticed."""
        row = self._row()
        if row is None or row["paused_seconds"] is not None or self._left(row) > 0:
            return None
        with self._conn:
            if row["phase"] == "break":
                self._conn.execute("DELETE FROM focus_timer")
                return "break_done"
            self._conn.execute(
                "INSERT INTO focus_sessions (ended_at, seconds) VALUES (?, ?)",
                (row["ends_at"], row["work_seconds"]),
            )
            if row["break_seconds"]:
                ends_at = load(row["ends_at"], UTC) + timedelta(seconds=row["break_seconds"])
                self._conn.execute(
                    "UPDATE focus_timer SET phase = 'break', ends_at = ?", (dump(ends_at),)
                )
            else:
                self._conn.execute("DELETE FROM focus_timer")
            return "work_done"

    def state(self) -> FocusState:
        row = self._row()
        if row is None:
            return FocusState("idle", False, 0)
        paused = row["paused_seconds"]
        left = self._left(row) if paused is None else paused
        return FocusState(row["phase"], paused is not None, math.ceil(left))

    def today(self) -> FocusStats:
        """Work sessions that finished during the current local day."""
        return self.day()

    def day(self, ago: int = 0) -> FocusStats:
        """The same for the local day that many days back."""
        now = self._now()
        zone, midnight = local_zone(now), datetime.combine(now, time()) - timedelta(days=ago)
        day = [dump(from_wall(midnight + timedelta(days=n), zone)) for n in (0, 1)]
        sessions, seconds = self._conn.execute(
            "SELECT count(*), total(seconds) FROM focus_sessions"
            " WHERE ended_at >= ? AND ended_at < ?",
            day,
        ).fetchone()
        return FocusStats(sessions, round(seconds / 60))

    def _utc(self) -> datetime:
        return self._now().astimezone(UTC)

    def _row(self) -> sqlite3.Row | None:
        return self._conn.execute("SELECT * FROM focus_timer").fetchone()

    def _running(self) -> sqlite3.Row:
        if (row := self._row()) is None:
            raise ValueError("No focus session is running.")
        return row

    def _left(self, row: sqlite3.Row) -> float:
        return max(0.0, (load(row["ends_at"], UTC) - self._utc()).total_seconds())
