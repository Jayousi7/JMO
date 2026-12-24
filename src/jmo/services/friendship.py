"""How well the user and the robot know each other.

Finished tasks and focus sessions are written to `friendship_log` by triggers in the database,
once each, so it does not matter which part of JMO finished them. This service turns them into
points. Points and level never go down.
"""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from jmo.services import Clock, dump, from_wall, load, local_zone

LEVELS = (0, 20, 60, 120, 200, 320, 480, 700, 1000, 1400)  # points needed for level 1, 2, ...
DAILY_LIMIT = 60
TASK, PET = 10, 2
FOCUS_MAX, FOCUS_SHORTEST = 25, 5 * 60  # one point for every two minutes of focus

OUTFITS = {"Scarf": 2, "Bow tie": 4, "Headphones": 5, "Flower crown": 7, "Party hat": 8,
           "Tiny cape": 10}
TRICKS = {"stretch": 3, "juggle": 6, "spin": 9}  # animations for idle moments


@dataclass(frozen=True)
class Friendship:
    level: int
    points: int
    to_next: int | None  # None at the highest level


def level_of(points: int) -> int:
    return sum(points >= needed for needed in LEVELS)


class FriendshipService:
    def __init__(self, conn: sqlite3.Connection, now: Clock):
        self._conn, self._now = conn, now

    def state(self) -> Friendship:
        points, celebrated = self._row()
        level = max(level_of(points), celebrated)
        return Friendship(level, points,
                          LEVELS[level] - points if level < len(LEVELS) else None)

    def pet(self) -> None:
        """A pat is worth a little, once a day."""
        now = self._now()
        with self._conn:
            self._conn.execute(
                "INSERT OR IGNORE INTO friendship_log (what, ref, at) VALUES ('pet', ?, ?)",
                (f"{now:%Y-%m-%d}", dump(now)))

    def count(self) -> None:
        """Give points for everything that was finished since the last time."""
        rows = self._conn.execute(
            "SELECT * FROM friendship_log WHERE points IS NULL ORDER BY id").fetchall()
        if not rows:
            return
        with self._conn:
            for row in rows:
                points = min(self._worth(row), max(0, DAILY_LIMIT - self._earned(row["at"])))
                self._conn.execute("UPDATE friendship_log SET points = ? WHERE id = ?",
                                   (points, row["id"]))
                self._conn.execute("UPDATE friendship SET points = points + ?", (points,))

    def new_levels(self) -> range:
        """The levels reached but not celebrated yet."""
        return range(self._row()[1] + 1, self.state().level + 1)

    def celebrated(self) -> None:
        with self._conn:
            self._conn.execute("UPDATE friendship SET level = ?", (self.state().level,))

    def _row(self) -> tuple[int, int]:
        return tuple(self._conn.execute("SELECT points, level FROM friendship").fetchone())

    def _worth(self, row: sqlite3.Row) -> int:
        if row["what"] == "focus":
            seconds = row["seconds"]
            return min(FOCUS_MAX, int(seconds // 120)) if seconds >= FOCUS_SHORTEST else 0
        return TASK if row["what"] == "task" else PET

    def _earned(self, at: str) -> int:
        """Points already given for the local day around this moment."""
        zone = local_zone(self._now())
        midnight = datetime.combine(load(at, UTC).astimezone(zone), time())
        day = [dump(from_wall(midnight + timedelta(days=n), zone)) for n in (0, 1)]
        return self._conn.execute(
            "SELECT coalesce(sum(points), 0) FROM friendship_log WHERE at >= ? AND at < ?",
            day).fetchone()[0]
