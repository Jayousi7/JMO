"""Gentle water, stretch and bedtime reminders. Timers restart with the app."""

from collections.abc import Callable
from datetime import datetime, timedelta

LINES = {
    "water": "Fluid check! Time for some water.",
    "stretch": "Your joints need oiling. Stand up and stretch!",
    "bedtime": "It's bedtime. The paperwork can wait until tomorrow.",
}


def _between(clock: str, start: str, end: str) -> bool:
    if start <= end:
        return start <= clock < end
    return clock >= start or clock < end  # past midnight


class CareService:
    def __init__(self, settings, now: Callable[[], datetime]):
        self.settings, self.now = settings, now
        self.last = {"water": now(), "stretch": now()}
        self.bedtime_done = None

    def check(self, busy: bool = False) -> str | None:
        """The next reminder to show, or None. Busy (focus or a ringing alarm) postpones it."""
        if busy:
            return None
        s, now = self.settings, self.now()
        clock = f"{now:%H:%M}"
        minutes = int(s.bedtime[:2]) * 60 + int(s.bedtime[3:])
        since = (now.hour * 60 + now.minute - minutes) % 1440
        evening = (now - timedelta(minutes=since)).date()
        if s.bedtime_on and since < 60 and self.bedtime_done != evening:
            self.bedtime_done = evening
            return "bedtime"
        if _between(clock, s.quiet_from, s.quiet_to):
            self.last = dict.fromkeys(self.last, now)
            return None
        for kind, every in (("stretch", s.stretch_minutes), ("water", s.water_minutes)):
            if every and now - self.last[kind] >= timedelta(minutes=every):
                self.last[kind] = now
                return kind
        return None
