"""Turns one typed line into a note, task, alarm or focus session. Works without AI."""

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
DAY = "|".join(f"{d}|{d[:3]}" for d in DAYS)
KINDS = (
    ("note", r"(?:note|jot down|jot)\b(?: that\b)?\s*:?\s*"),
    ("task", r"(?:task|todo|to-do)\b\s*:?\s*"),
    ("alarm", r"(?:set an alarm|alarm|wake me up|wake me)\b(?: for\b)?\s*:?\s*"),
    ("remind", r"remind me\b(?: to\b)?\s*:?\s*"),
)


@dataclass
class Quick:
    kind: str  # note, task, alarm, focus, open or find
    text: str = ""
    when: datetime | None = None
    repeat: str | None = None  # tasks: daily, weekdays or weekly
    days: list[int] = field(default_factory=list)  # alarms
    minutes: int = 25  # focus

    def describe(self, now: datetime) -> str:
        if self.kind == "focus":
            return f"Focus for {self.minutes} minutes"
        if self.kind == "open":
            return f"Open the app {self.text}"
        if self.kind == "find":
            return f"Look for {self.text}"
        if self.kind == "note":
            return f"Note: {self.text}"
        out = f"{self.kind.capitalize()}: {self.text}".rstrip(": ")
        if self.days or self.repeat:
            named = {7: "every day", 5: "weekdays"}
            out += ", " + (self.repeat or named.get(len(self.days)) or
                           ", ".join(DAYS[d].capitalize() for d in self.days))
            return out + (f" at {self.when:%H:%M}" if self.when else "")
        if self.when:
            gap = (self.when.date() - now.date()).days
            day = {0: "today", 1: "tomorrow"}.get(gap, f"{self.when:%a %d %b}")
            out += f", {day} {self.when:%H:%M}"
        return out


def parse(line: str, now: datetime) -> Quick:
    text = " ".join(line.split())
    if m := re.fullmatch(r"(?:start )?(?:a )?focus(?: session)?(?: for)?(?: (\d{1,3}))?"
                         r"(?: ?m(?:in(?:ute)?s?)?)?", text, re.IGNORECASE):
        return Quick("focus", minutes=int(m[1] or 25))
    if m := re.fullmatch(r"(open|launch|find|search for|search)(?: the)?(?: (app|folder))? (.+)",
                         text, re.IGNORECASE):
        name, folder = re.subn(r" folder$", "", m[3], flags=re.IGNORECASE)
        opens = m[1].lower() in ("open", "launch") and not folder
        opens = opens and (m[2] or "").lower() != "folder"
        return Quick("open" if opens else "find", re.sub(r" app$", "", name, flags=re.IGNORECASE))
    kind = "task"
    for name, pattern in KINDS:
        if m := re.match(pattern, text, re.IGNORECASE):
            kind, text = name, text[m.end():]
            break
    if kind == "note":
        return Quick("note", text)

    found: dict[str, re.Match] = {}

    def take(name: str, pattern: str) -> re.Match | None:
        nonlocal text
        if m := re.search(rf"(?:^|(?<=\s))(?:{pattern})(?=$|[\s,.!])", text, re.IGNORECASE):
            found[name] = m
            text = f"{text[:m.start()]} {text[m.end():]}"
        return m

    repeat, days, day, clock = None, [], None, None
    if m := take("repeat", rf"every ?day|daily|(?:every |on )?weekdays?|weekly|every (?P<d>{DAY})"):
        word = m[0].lower()
        if m["d"]:
            repeat, days = "weekly", [_day(m["d"])]
        elif "weekday" in word:
            repeat, days = "weekdays", [0, 1, 2, 3, 4]
        elif word == "weekly":
            repeat, days = "weekly", [now.weekday()]
        else:
            repeat, days = "daily", list(range(7))
    if m := take("in", r"in (?P<n>\d{1,3}|an?) ?(?P<u>m(?:in(?:ute)?s?)?|h(?:ours?|rs?)?|days?)"):
        n = int(m["n"]) if m["n"].isdigit() else 1
        unit = m["u"][0].lower()
        step = timedelta(**{{"m": "minutes", "h": "hours", "d": "days"}[unit]: n})
        exact = now + step
        if unit != "d":
            if exact.second or exact.microsecond:
                exact = exact.replace(second=0, microsecond=0) + timedelta(minutes=1)
            return _finish(kind, text, exact, None, [])
        day = exact.date()
    elif m := take("day", rf"(?:(?:on|by|next) )*(?P<w>today|tonight|tomorrow|{DAY})"):
        word = m["w"].lower()
        if word == "tonight":
            day, clock = now.date(), (20, 0)
        elif word in ("today", "tomorrow"):
            day = now.date() + timedelta(days=word == "tomorrow")
        else:
            ahead = (_day(word) - now.weekday()) % 7 or 7
            day = now.date() + timedelta(days=ahead)
    if m := take("time", r"(?:(?:at|by) )?(?:(?P<h>\d{1,2})(?::(?P<m>[0-5]\d))? ?(?P<x>am|pm)"
                         r"|(?P<h2>[01]?\d|2[0-3]):(?P<m2>[0-5]\d)|(?P<noon>noon))"
                         r"|(?:at|by) (?P<bare>[01]?\d|2[0-3])"):
        if m["noon"]:
            clock = (12, 0)
        elif m["h"] and 1 <= int(m["h"]) <= 12:
            clock = (int(m["h"]) % 12 + 12 * (m["x"].lower() == "pm"), int(m["m"] or 0))
        elif m["h2"]:
            clock = (int(m["h2"]), int(m["m2"]))
        elif m["bare"]:
            hour = int(m["bare"])
            clock = (hour + 12 if 1 <= hour <= 6 and kind != "alarm" else hour, 0)
    if kind == "alarm" and clock is None and (m := take("time", r"(?P<h>[01]?\d|2[0-3])")):
        clock = (int(m["h"]), 0)

    when = None
    if clock:
        base = day or now.date()
        when = datetime(base.year, base.month, base.day, *clock, tzinfo=now.tzinfo)
        if when <= now and day is None:
            when += timedelta(days=1)
        if repeat == "weekly":
            when += timedelta(days=(days[0] - when.weekday()) % 7)
    elif day or days:
        if day is None:
            day = now.date()
            while day.weekday() not in days:
                day += timedelta(days=1)
        when = datetime(day.year, day.month, day.day, 23, 59, tzinfo=now.tzinfo)
        if kind == "alarm":
            when = None  # a day alone is not enough to ring
        elif kind == "remind":
            kind = "task"
    return _finish(kind, text, when, repeat, days)


def _day(word: str) -> int:
    return next(i for i, d in enumerate(DAYS) if d.startswith(word.lower()[:3]))


def _finish(kind, text, when, repeat, days) -> Quick:
    if kind == "remind":  # tasks don't ring, so a reminder with a time becomes an alarm
        kind = "alarm" if when else "task"
    text = re.sub(r"\s+([,.!?])", r"\1", " ".join(text.split())).strip(" ,")
    text = re.sub(r"\s+(?:at|on|by|for)$|^(?:to|at|for)\s+", "", text, flags=re.IGNORECASE)
    if kind == "alarm":
        return Quick("alarm", text, when, None, days)
    return Quick("task", text, when, repeat)
