"""Compares a proposed alarm or task with the user's own words, before it is saved.

Small models make one-off alarms weekly, miss the day and forget labels. Only clear English evidence in the
message counts. Clear cases are fixed; likely ones are sent back once, and the model may insist.
Anything else passes unchanged, because a wrong correction is worse than none.
"""

import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Any

from jmo.agent.tools import ToolError

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_FULL = "|".join(DAYS)
_SHORT = "mon|tues?|weds?|thu(?:rs?)?|fri|sat|sun"
_DAY = rf"(?:{_FULL}|{_SHORT})"
_PART = r"(?:morning|afternoon|evening|night|lunchtime)"
_NUMBER = (r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty"
           r"|thirty|forty|half|quarter)")
_CLOCK = (r"(?:\d{1,2}(?:[:.]\d\d)?\s?(?:[ap]m\b|[ap]\.m\.|o'?clock\b)|\d{1,2}:\d\d\b"
          r"|(?:noon|midday|midnight)\b)")
_AMOUNT = rf"(?:an?\s+half|half\s+an?|an?|(?:a\s+)?(?:couple|few)(?:\s+of)?|{_NUMBER})"

# One piece of "when". Used to skip over the time and see what is left.
_TIMES = rf"""(?:(?:at|around|@)\s+)?{_CLOCK}
    |(?:at|around|@)\s+(?:{_NUMBER}\s+(?:past|to)\s+)?{_NUMBER}\b(?:\s+(?:thirty|fifteen))?"""
_WHEN = rf"""(?:{_TIMES}
    |in\s+{_AMOUNT}\s*(?:m|h|mins?|minutes?|hrs?|hours?|days?|weeks?)\b(?:\s+and\s+a\s+half\b)?
    |(?:(?:on|this|next|coming)\s+)*(?:{_FULL})\b(?:\s+{_PART}\b)?
    |(?:(?:on|this|next|coming)\s+)+(?:{_SHORT})\b(?:\s+{_PART}\b)?
    |(?:today|tonight|tomorrow)\b(?:\s+{_PART}\b)?
    |(?:in\s+the|this|every)\s+{_PART}\b|at\s+night\b
    |every\s+(?:single\s+)?(?:day|week|weekday|weekend|{_DAY})\b|everyday\b|daily\b|weekly\b
    |(?:on\s+)?(?:weekdays|weekends|(?:{_FULL})s)\b)"""
# In front of the purpose a bare "mon" or "for 6" is a time as well.
_LEAD = rf"""(?:{_WHEN}|(?:for|by|about)\s+(?:{_CLOCK}|{_NUMBER}\b(?:\s+(?:past|to)\s+{_NUMBER}\b)?
    |(?:{_FULL}|today|tonight|tomorrow)\b(?:\s+{_PART}\b)?)|{_SHORT}\b)"""

_FLAGS = re.IGNORECASE | re.VERBOSE
_ASK = (r"(?:remind\s+me|reminder|alarm(?:\s+clock)?"
        r"|(?:wake|buzz|ping|ring|alert|nudge|notify)\s+me(?:\s+up)?)\b")
_REQUEST = re.compile(_ASK, _FLAGS)
_ENGLISH = re.compile(r"\b(?:(?:remind|wake|buzz|ping|ring|alert|nudge|notify)\s+me"
                      r"|(?:an|my|the)\s+(?:alarm|reminder)|alarm\s+(?:at|for|on))\b", _FLAGS)

_REPEATS = re.compile(
    rf"""\bev\w{{0,3}}y(?!one|body|thing|where)  # and "evry", "everyday"
    |\bever\s+{_DAY}\b|\beach\b(?!\s+other)|\b(?:dai|week|night|month|year)ly\b
    |\brepeat|\brecur|\balways\b|\bregular|\busual|\broutine|\bhabit|\bfrom\s+now\s+on\b
    |\bweekdays?\b|(?<!this\s)(?<!next\s)\bweekends?\b|\bworkdays?\b|\bper\s+(?:day|week)\b
    |\b(?:once|twice|times|days)\s+a\s+week\b|\ball\s+week\b|\bon\s+days\b|\bschool\s+days\b
    |\b(?:{_FULL})['’]?s\b|\b(?:mornings|afternoons|evenings|nights)\b
    |\b{_DAY}\s*(?:-|–|to|thru|through|till|until)\s*{_DAY}\b|\b(?:until|till)\b
    |\b(?:from|starting|starts?|beginning)\s+(?:on\s+|this\s+|next\s+)*
        (?:{_DAY}|today|tonight|tomorrow)\b
    # The commonest words for it elsewhere, for mixed-language messages.
    |\b(?:jede[nrsm]?|täglich|chaque|tous|toutes|cada|todos|todas|ogni|elke|varje|hver)\b""",
    _FLAGS,
)
# The message leans on something said or saved before, which this module cannot judge.
_REFERS = re.compile(r"\b(?:same|instead|again|move|change|switch|reschedule|another|like\s+last)\b",
                     _FLAGS)
_OTHER_DATE = re.compile(
    r"""\bweeks?\b|\bmonths?\b|\bafter\b|\bbefore\b|\bfollowing\b|\d(?:st|nd|rd|th)\b|\d/\d
    |\b(?:first|second|third|last)\b|\b(?:january|february|march|april|june|july|august|september
    |october|november|december|jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)\b
    |\d{4}-\d|\b\d{1,2}\.\d{1,2}\.""",
    _FLAGS,
)
_POLITE = re.compile(r"[\s,.!?]*\b(?:please|pls|thanks|thank\s+you|thx|ok(?:ay)?)\b[\s,.!?]*$",
                     _FLAGS)
_PURPOSE = re.compile(rf"{_ASK}(?P<when>(?:[\s,]+{_LEAD})*)[\s,]+(?:to|about)\s+(?P<what>\S.*)",
                      _FLAGS | re.DOTALL)
_MAYBE = re.compile(rf"""{_ASK}(?:(?:[\s,]+{_LEAD})*\s+for\s+(?!{_LEAD})
    |(?:[\s,]+{_LEAD})+\s*[,:–-]\s*)(?P<what>\S.*)""", _FLAGS | re.DOTALL)
_ONE_DAY = re.compile(rf"\b(?:{_DAY}|today|tonight|tomorrow)\b", _FLAGS)
_AFTER_ASK = re.compile(rf"{_ASK}(?:[\s,]+{_LEAD})+", _FLAGS)
_DAY_AND_TIME = re.compile(
    rf"""(?<!\bfor\s)(?<!\babout\s)\b(?:{_FULL}|tonight|tomorrow)(?:\s+{_PART})?,?\s+(?:{_TIMES})
    |(?<!\w)(?:{_TIMES}),?\s+(?:(?:on|this|next)\s+)*(?:{_FULL}|tonight|tomorrow)\b
    |\b(?:by|due)\s+(?:(?:on|this|next)\s+)*(?:{_FULL}|today|tonight|tomorrow)\b""",
    _FLAGS,
)
_POINTS = re.compile(r"(?:(?:do|about)\s+)?(?:that|this|it|so|them|those|these|what|you|me)\b",
                     _FLAGS)
_NO_PURPOSE = re.compile(
    rf"""(?:{_LEAD}|{_NUMBER}\b|(?:and|or|then|also|plus|but|not|no|yes|make|if|so|that|this|it|i|you
    |me|us|my\s+usual|now|later|early|late|dawn|sunrise|sunset|dusk|breakfast|lunch|dinner|bedtime
    |buddy|mate|pal|bro|dude|robot|the\s+(?:morning|afternoon|evening|night|day|same|usual|next)
    |an?\s+(?:minute|hour|day|week)|set|remind|wake)\b)""",
    _FLAGS,
)
_LEFTOVER = re.compile(rf"\b(?:and|then|also|but)\b|[.,;:!?\n]|(?<!\w){_LEAD}", _FLAGS)
_DANGLING = re.compile(r"\b(?:for|to|the|of|with|about|on|in|at|an?|by|from|until|before|after|than"
                       r"|my|this|next|and|or)$", _FLAGS)
_NOT_ALL = re.compile(r"\b(?:or|not|except|but|without)\b", _FLAGS)
MAX_LABEL = 80
MAX_DAYS = 3
MAX_MESSAGE = 1000  # a longer one is pasted text, not a plain request


class Checker:
    """Checks the calls made for one message. Each complaint is made only once."""

    def __init__(self, message: str, earlier: Sequence[str] = ()) -> None:
        """earlier: what was said before by both sides, oldest first."""
        self._text = _flat(message)
        self._context = [_flat(text) for text in earlier]
        self._refused: set[tuple[str, Any]] = set()

    def review(
        self, name: str, arguments: dict[str, Any], now: datetime
    ) -> tuple[dict[str, Any], str]:
        """Return the arguments to use, and what was changed in words for the model.

        Takes arguments that passed ToolRegistry.prepare. Raises ToolError to send a call back.
        """
        if len(self._text) > MAX_MESSAGE:
            return arguments, ""
        if name == "alarm_add":
            arguments = _one_time(arguments, now)
            arguments, repeat = self._alarm_repeat(arguments, now)
            day = None
            if "time" in arguments and not arguments.keys() & {"days", "dates"}:
                day = self._right_day(arguments.get("date"), arguments["time"], now)
            if day:
                arguments = arguments | {"date": day}
                repeat = f"The user said {_say(day)}, so it was saved for that date."
            arguments, label = self._label(arguments)
            return arguments, " ".join(filter(None, (repeat, label)))
        if name in ("task_add", "task_update"):
            repeat = ""
            if name == "task_add":
                arguments, repeat = self._task_repeat(arguments)
            due = arguments.get("due")
            if due and (day := self._right_day(due.date(), f"{due:%H:%M}", now)):
                arguments = arguments | {"due": datetime.combine(day, due.time())}
                repeat = f"{repeat} The user said {_say(day)}, so it is due on that date.".strip()
            return arguments, repeat
        return arguments, ""

    # --- repeats ---------------------------------------------------------------------------

    def _alarm_repeat(
        self, arguments: dict[str, Any], now: datetime
    ) -> tuple[dict[str, Any], str]:
        days = arguments.get("days")
        if not days or not arguments.get("time") or self._may_repeat():
            return arguments, ""
        named = _named_days(self._text, now)
        # "Monday at 7" may answer a question, and an earlier message may have said "weekly".
        clear = bool(_REQUEST.search(self._text)) and not _says_repeat(self._context[-2:])
        if not named and not _ENGLISH.search(self._text):
            return arguments, ""
        if len(named) > 1:
            return self._each_day_once(arguments, named, now) if clear else (arguments, "")
        if named and set(days) != named:
            return arguments, ""
        if clear and named and not _OTHER_DATE.search(self._text):
            day = arguments.get("date") or _next(days[0], arguments["time"], self._text, now)
            fixed = {key: value for key, value in arguments.items() if key != "days"} | {"date": day}
            return fixed, (
                f"The user named one day and no repeat, so this was saved for "
                f"{_say(day)} only. It does not repeat."
            )
        self._refuse(
            "repeat", arguments["time"],
            "alarm_add: not saved yet. The user did not say that it repeats. For one time only, "
            "leave out days and give date. If they do want it every week, make "
            "the same call again.",
        )
        return arguments, ""

    def _each_day_once(
        self, arguments: dict[str, Any], named: set[int], now: datetime
    ) -> tuple[dict[str, Any], str]:
        """'Monday and Wednesday at 7' is one alarm for each day. More days sound like a routine."""
        days = arguments["days"]
        unsure = _OTHER_DATE.search(self._text) or _NOT_ALL.search(self._text)
        if len(named) > MAX_DAYS or not set(days) <= named or unsure:
            return arguments, ""
        dates = sorted(_next(day, arguments["time"], self._text, now) for day in days)
        note = (f"The user did not say that it repeats, so this was saved once for each of: "
                f"{', '.join(map(_say, dates))}.")
        if missed := named - set(days):
            names = " and ".join(DAYS[day].capitalize() for day in sorted(missed))
            note += f" They also named {names}: add that alarm too, unless you already did."
        kept = {key: value for key, value in arguments.items() if key not in ("days", "date")}
        return kept | {"dates": dates}, note

    def _task_repeat(self, arguments: dict[str, Any]) -> tuple[dict[str, Any], str]:
        if arguments.get("repeat") in (None, "none") or self._may_repeat():
            return arguments, ""
        one_day = re.findall(rf"\b(?:{_FULL}|today|tonight|tomorrow)\b", self._text, _FLAGS)
        if len({word.lower() for word in one_day}) != 1 or _says_repeat(self._context[-2:]):
            return arguments, ""
        if not arguments.get("due"):
            self._refuse(
                "repeat", arguments["title"],
                "task_add: not saved yet. The user named one day and no repeat. Leave out repeat "
                "and give due. If they do want it to repeat, make the same call again.",
            )
            return arguments, ""
        fixed = {key: value for key, value in arguments.items() if key != "repeat"}
        return fixed, "The user named one day and no repeat, so this was saved without a repeat."

    def _right_day(self, given: date | None, clock: str, now: datetime) -> date | None:
        """The one day the user named for this, if the model gave another one."""
        named = _named_days(self._text, now)
        if len(named) != 1 or self._may_repeat() or _OTHER_DATE.search(self._text):
            return None
        day = given or now.date() + timedelta(days=clock <= f"{now:%H:%M}")
        if day.weekday() in named or not self._day_is_when():
            return None
        return _next(*named, clock, self._text, now)

    def _day_is_when(self) -> bool:
        """Whether the day belongs to the time, not to the subject as in "the exam tomorrow"."""
        if len(re.findall(rf"(?<!\w)(?:{_TIMES})", self._text, _FLAGS)) > 1:
            return False
        lead = _AFTER_ASK.search(self._text)
        return bool(lead and _ONE_DAY.search(lead[0]) or _DAY_AND_TIME.search(self._text))

    def _may_repeat(self) -> bool:
        if _says_repeat([self._text]) or _REFERS.search(self._text):
            return True
        return not _REQUEST.search(self._text) and _says_repeat(self._context[-4:])

    # --- labels ----------------------------------------------------------------------------

    def _label(self, arguments: dict[str, Any]) -> tuple[dict[str, Any], str]:
        if arguments.get("label", "").lower() not in ("", "alarm", "reminder"):
            return arguments, ""
        # "an alarm at 5 to remind me to call" is one request, not two.
        text = re.sub(r"\bto\s+remind\s+me\s+(?=(?:to|about)\b)", "", self._text, flags=_FLAGS)
        text = _strip_polite(text)
        if len(_REQUEST.findall(text)) != 1:
            return arguments, ""  # several alarms: which one is this?
        if match := _PURPOSE.search(text):
            what, sure = _purpose(match["what"], bool(match["when"].strip(" ,")))
        elif match := _MAYBE.search(text):
            what, sure = match["what"], False
            if _NO_PURPOSE.match(what):
                return arguments, ""
        else:
            return arguments, ""
        if not what:
            return arguments, ""
        if sure:
            return arguments | {"label": what}, f"The label {what!r} was added from their message."
        self._refuse(
            "label", arguments.get("time") or arguments.get("in_minutes"),
            "alarm_add: not saved yet. The label is missing, and the user seems to say what it is "
            f"for: {what[:MAX_LABEL]!r}. Call again with a short label. If that is not what it is "
            "for, make the same call again.",
        )
        return arguments, ""

    def _refuse(self, kind: str, about: Any, message: str) -> None:
        """Send the call back, unless that was done before: then the model has made up its mind."""
        if (kind, about) not in self._refused and len(self._refused) < 4:
            self._refused.add((kind, about))
            raise SentBack(message)


class SentBack(ToolError):
    """Between JMO and the model only; the user need not see it."""


def _one_time(arguments: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Drop the clock time and date if they only repeat what in_minutes says."""
    if "in_minutes" not in arguments or "time" not in arguments or arguments.get("days"):
        return arguments
    at = now + timedelta(minutes=arguments["in_minutes"])
    same_day = arguments.get("date", at.date()) == at.date()
    if not same_day or arguments["time"] != f"{at:%H:%M}":
        return arguments
    return {key: value for key, value in arguments.items() if key not in ("time", "date")}


def _flat(text: str) -> str:
    return " ".join(text.replace("’", "'").split())


def _says_repeat(texts: Sequence[str]) -> bool:
    return any(_REPEATS.search(text) for text in texts)


def _named_days(text: str, now: datetime) -> set[int]:
    # Short names are words in other languages ("mon père"), so they need English around them.
    pattern = _DAY if _ENGLISH.search(text) else f"(?:{_FULL})"
    found = {_index(word) for word in re.findall(rf"\b{pattern}\b", text, _FLAGS)}
    if re.search(r"\b(?:today|tonight)\b", text, _FLAGS):
        found.add(now.weekday())
    if re.search(r"\btomorrow\b", text, _FLAGS):
        found.add((now.weekday() + 1) % 7)
    return found


def _say(day: date) -> str:
    return f"{DAYS[day.weekday()].capitalize()} {day.isoformat()}"


def _index(word: str) -> int:
    return next(i for i, day in enumerate(DAYS) if day.startswith(word.lower()[:3]))


def _next(weekday: int, clock: str, text: str, now: datetime) -> date:
    ahead = (weekday - now.weekday()) % 7
    today = re.search(r"\b(?:today|tonight|this)\b", text, _FLAGS)
    passed = clock <= f"{now:%H:%M}"
    if ahead == 0 and not today and (passed or re.search(r"\bnext\b", text, _FLAGS)):
        ahead = 7
    return now.date() + timedelta(days=ahead)


def _strip_polite(text: str) -> str:
    while (shorter := _POLITE.sub("", text)) != text:
        text = shorter
    return text.strip().rstrip(".!? ")


def _purpose(what: str, when_known: bool) -> tuple[str, bool]:
    """The purpose in the user's words, and whether it is clean enough to save as it is."""
    what = " ".join(what.split())
    if _POINTS.match(what) or re.match(rf"{_NUMBER}\b", what, _FLAGS):
        return "", False
    label = what
    while not when_known and (
        shorter := re.sub(rf"(?:^|[\s,]+){_WHEN}$", "", label, count=1, flags=_FLAGS)
    ) != label:
        label = shorter
    if not label:
        return "", False
    clean = len(label) <= MAX_LABEL and not _LEFTOVER.search(label) and not _DANGLING.search(label)
    return (label, True) if clean else (what, False)
