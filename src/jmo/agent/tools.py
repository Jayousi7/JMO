"""The tools the model may use, with strict checking of everything it sends."""

from __future__ import annotations

import dataclasses
import enum
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from jmo.services import local_zone

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_DAY_GROUPS = {
    "weekdays": [0, 1, 2, 3, 4],
    "weekends": [5, 6],
    "daily": list(range(7)),
    "everyday": list(range(7)),
    "every day": list(range(7)),
}
_MAX_ITEMS = 25
_MAX_ITEM_TEXT = 600
_DUE = re.compile(
    r"([0-9]{4}-[0-9]{1,2}-[0-9]{1,2}|today|tomorrow)(?:(?:T|\s+at\s+|\s+)(.+))?", re.IGNORECASE
)


class ToolError(Exception):
    """The call was refused. The message is written for the model to read and act on."""


def error_text(error: BaseException) -> str:
    """KeyError puts quotes around its message; undo that."""
    return str(error.args[0]) if error.args else type(error).__name__


# --- argument checking ---------------------------------------------------------------------


@dataclass(frozen=True)
class Param:
    kind: str  # string | integer | boolean | array (of strings)
    description: str
    required: bool = False
    minimum: int | None = None
    maximum: int | None = None
    max_length: int = 2000
    choices: tuple[str, ...] | None = None
    parse: Callable[[Any, datetime], Any] | None = None  # runs after the type check

    def schema(self) -> dict[str, Any]:
        result: dict[str, Any] = {"type": self.kind, "description": self.description}
        if self.minimum is not None:
            result["minimum"] = self.minimum
        if self.maximum is not None:
            result["maximum"] = self.maximum
        if self.kind == "array":
            result["items"] = {"type": "string"}
            if self.choices:
                result["items"]["enum"] = list(self.choices)
        elif self.choices:
            result["enum"] = list(self.choices)
        return result

    def check(self, value: Any, now: datetime) -> Any:
        value = getattr(self, f"_check_{self.kind}")(value)
        return self.parse(value, now) if self.parse else value

    def _check_string(self, value: Any) -> str:
        if isinstance(value, int | float) and not isinstance(value, bool):
            value = str(value)
        if not isinstance(value, str):
            raise ToolError("must be text")
        value = value.strip()
        if not value:
            raise ToolError("must not be empty")
        if len(value) > self.max_length:
            raise ToolError(f"must be at most {self.max_length} characters")
        if self.choices:
            value = value.lower()
            if value not in self.choices:
                raise ToolError(f"must be one of: {', '.join(self.choices)}")
        return value

    def _check_integer(self, value: Any) -> int:
        if isinstance(value, str) and re.fullmatch(r"#?-?[0-9]{1,18}", value.strip()):
            value = int(value.strip().lstrip("#"))
        elif isinstance(value, float) and value.is_integer():
            value = int(value)
        if not isinstance(value, int) or isinstance(value, bool):
            raise ToolError("must be a whole number")
        if self.minimum is not None and value < self.minimum:
            raise ToolError(f"must be at least {self.minimum}")
        if self.maximum is not None and value > self.maximum:
            raise ToolError(f"must be at most {self.maximum}")
        return value

    def _check_boolean(self, value: Any) -> bool:
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            value = value.strip().lower() == "true"
        if not isinstance(value, bool):
            raise ToolError("must be true or false")
        return value

    def _check_array(self, value: Any) -> list[str]:
        if isinstance(value, str):
            value = [part for part in value.split(",") if part.strip()]
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ToolError("must be a list of text values")
        value = [item.strip() for item in value if item.strip()]
        if len(value) > 20 or any(len(item) > 50 for item in value):
            raise ToolError("must be at most 20 values of 50 characters")
        return value


def _parse_time(value: str, _now: datetime) -> str:
    match = re.fullmatch(
        r"([0-9]{1,2})(?::([0-9]{2}))?(?::00)?\s*([ap])?\.?(?:m\.?)?", value.lower()
    )
    if match:
        hour, minute, half = int(match[1]), int(match[2] or 0), match[3]
        if half and 1 <= hour <= 12:
            hour = hour % 12 + (12 if half == "p" else 0)
            half = None
        # A bare "7" is ambiguous, so a time needs either minutes or am/pm.
        if half is None and hour <= 23 and minute <= 59 and (match[2] or match[3]):
            return f"{hour:02d}:{minute:02d}"
    raise ToolError("must be a 24-hour time such as 07:30 or 19:00")


def _parse_date(value: str, now: datetime) -> date:
    word = value.lower()
    if word == "today":
        return now.date()
    if word == "tomorrow":
        return now.date() + timedelta(days=1)
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise ToolError("must be a date such as 2026-01-31") from None


def _parse_due(value: str, now: datetime) -> datetime:
    match = _DUE.fullmatch(value)
    if not match:
        raise ToolError("must look like 2026-01-31 or 2026-01-31 18:00")
    day = _parse_date(match[1], now)
    # A date alone means some time that day, so it is due when the day ends.
    time = _parse_time(match[2], now) if match[2] else "23:59"
    due = datetime.combine(day, datetime.strptime(time, "%H:%M").time())
    if due <= now:
        raise ToolError(f"is in the past; it is now {now:%Y-%m-%d %H:%M}")
    return due


def _parse_new_due(value: str, now: datetime) -> datetime | None:
    return None if value.lower() in ("none", "null") else _parse_due(value, now)


def _parse_changed_due(value: str, now: datetime) -> datetime | str:
    """ "none" survives as text, because None already means "keep the current one"."""
    return _parse_new_due(value, now) or "none"


def _parse_days(value: list[str], _now: datetime) -> list[int]:
    days: set[int] = set()
    for name in value:
        name = name.lower()
        matches = [i for i, day in enumerate(WEEKDAYS) if len(name) >= 3 and day.startswith(name)]
        if name in _DAY_GROUPS:
            days.update(_DAY_GROUPS[name])
        elif matches:
            days.update(matches)
        else:
            raise ToolError("must be weekday names such as monday, or weekdays, weekends, daily")
    return sorted(days)


# --- tools ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    handler: Callable[..., Any]
    params: dict[str, Param] = field(default_factory=dict)
    # Destructive tools say what they are about to destroy; that text goes to the user.
    describe: Callable[..., str] | None = None
    main_thread: bool = True
    once: bool = False  # an identical repeat within one turn is a model loop, not a request

    @property
    def destructive(self) -> bool:
        return self.describe is not None

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": {name: p.schema() for name, p in self.params.items()},
                    "required": [name for name, p in self.params.items() if p.required],
                },
            },
        }


@dataclass(frozen=True)
class PreparedCall:
    """A call whose arguments passed every check."""

    tool: Tool
    arguments: dict[str, Any]

    def describe(self) -> str:
        assert self.tool.describe is not None
        return self.tool.describe(**self.arguments)

    def run(self) -> Any:
        """Do it and return JSON-ready data. Errors from the service pass through."""
        return to_data(self.tool.handler(**self.arguments))


def to_data(value: Any) -> Any:
    """Turn service records into plain data, shortened so a result cannot flood the context."""
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, enum.Enum):
        return to_data(value.value)
    if isinstance(value, str):
        return value if len(value) <= _MAX_ITEM_TEXT else value[:_MAX_ITEM_TEXT] + "… (shortened)"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.isoformat()
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_data(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(key): to_data(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        items = list(value)
        data = [to_data(item) for item in items[:_MAX_ITEMS]]
        if len(items) > _MAX_ITEMS:
            data.append(f"… and {len(items) - _MAX_ITEMS} more not shown")
        return data
    return str(value)


def as_data_block(tag: str, value: Any) -> str:
    """JSON inside a tag. '<' is escaped so stored text cannot close the tag early."""
    body = json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")
    return f"<{tag}>{body}</{tag}>"


def _short(text: str) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= 80 else text[:79] + "…"


def _id(what: str) -> Param:
    return Param("integer", f"id of the {what}, from a list or search", required=True, minimum=1)


class ToolRegistry:
    def __init__(
        self,
        notes: Any,
        tasks: Any,
        alarms: Any,
        focus: Any,
        memory: Any,
        now: Callable[[], datetime] = datetime.now,
        computer: Any | None = None,
    ) -> None:
        self._computer = computer
        self._notes = notes
        self._tasks = tasks
        self._alarms = alarms
        self._focus = focus
        self._memory = memory
        self._now = now
        self._tools = {tool.name: tool for tool in self._build()}

    @property
    def names(self) -> list[str]:
        return list(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self._tools.values()]

    def prepare(self, name: str, arguments: Any) -> PreparedCall:
        """Check a call from the model. Raises ToolError and touches no service."""
        tool = self._tools.get(name)
        if tool is None:
            raise ToolError(f"There is no tool named {name!r}. Use one of: {', '.join(self.names)}")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments or "{}")
            except ValueError:
                arguments = False
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise ToolError(f"{name}: arguments must be a JSON object")

        problems = [
            f"unknown argument {str(key)[:40]!r} (allowed: {', '.join(tool.params) or 'none'})"
            for key in arguments
            if key not in tool.params
        ]
        clean: dict[str, Any] = {}
        now = self._local_now()
        for key, param in tool.params.items():
            value = arguments.get(key)
            # Small models often fill unused optional arguments with null or "".
            if value is None or (value == "" and not param.required):
                if param.required:
                    problems.append(f"{key} is required")
                continue
            try:
                clean[key] = param.check(value, now)
            except ToolError as error:
                problems.append(f"{key} {error}")
        if problems:
            raise ToolError(f"{name}: " + "; ".join(problems))
        return PreparedCall(tool, clean)

    def _local_now(self) -> datetime:
        return self._now().replace(tzinfo=None)

    def _build(self) -> list[Tool]:
        due = Param(
            "string",
            "local due date, YYYY-MM-DD or YYYY-MM-DD HH:MM",
            max_length=40,
            parse=_parse_due,
        )
        tags = Param("array", "short tags")
        tools = [
            Tool(
                "note_add",
                "Save a new note.",
                lambda text, tags=(): self._notes.add(text, list(tags)),
                {
                    "text": Param("string", "the note", required=True, max_length=10000),
                    "tags": tags,
                },
                once=True,
            ),
            Tool(
                "note_find",
                "Search the user's notes, or list the latest ones if no query is given.",
                self._note_find,
                {"query": Param("string", "words to look for", max_length=200)},
            ),
            Tool(
                "note_update",
                "Replace the text or tags of an existing note. Find its id first.",
                self._note_update,
                {
                    "id": _id("note"),
                    "text": Param("string", "the full new text", max_length=10000),
                    "tags": tags,
                },
            ),
            Tool(
                "note_delete",
                "Delete a note. The user is asked to confirm.",
                lambda id: self._notes.delete(id),
                {"id": _id("note")},
                describe=lambda id: f"Delete the note “{_short(self._notes.get(id).text)}”?",
            ),
            Tool(
                "task_add",
                "Add a to-do to the checklist, optionally with a due date or repeat.",
                self._task_add,
                {
                    "title": Param("string", "what to do", required=True, max_length=300),
                    "due": dataclasses.replace(due, parse=_parse_new_due),
                    "repeat": Param(
                        "string", "how often", choices=("daily", "weekdays", "weekly", "none")
                    ),
                },
                once=True,
            ),
            Tool(
                "task_list",
                "List the user's to-dos with their ids.",
                lambda include_done=False: self._tasks.list(include_done),
                {"include_done": Param("boolean", "also show finished ones")},
            ),
            Tool(
                "task_update",
                "Change the title or due date of a to-do. Find its id first.",
                self._task_update,
                {
                    "id": _id("task"),
                    "title": Param("string", "the new title", max_length=300),
                    "due": dataclasses.replace(
                        due,
                        description=f"{due.description}, or none to remove it",
                        parse=_parse_changed_due,
                    ),
                },
            ),
            Tool(
                "task_complete",
                "Tick off a to-do as done. Find its id first.",
                lambda id: self._tasks.complete(id),
                {"id": _id("task")},
                once=True,
            ),
            Tool(
                "task_delete",
                "Delete a to-do without doing it. The user is asked to confirm.",
                lambda id: self._tasks.delete(id),
                {"id": _id("task")},
                describe=lambda id: f"Delete the task “{_short(self._tasks.get(id).title)}”?",
            ),
            Tool(
                "alarm_add",
                "Set an alarm or timed reminder. Give either time or in_minutes. "
                "For one day ('on Monday') add date. Add days only to repeat ('every Monday').",
                self._alarm_add,
                {
                    "time": Param("string", "24-hour HH:MM", max_length=20, parse=_parse_time),
                    "in_minutes": Param(
                        "integer", "ring this many minutes from now", minimum=1, maximum=10080
                    ),
                    "label": Param(
                        "string", "what it is for, like 'call mom'; always give it if they said", max_length=200
                    ),
                    "date": Param("string", "YYYY-MM-DD", max_length=20, parse=_parse_date),
                    "days": Param(
                        "array",
                        "repeats every week on these",
                        choices=(*WEEKDAYS, "weekdays", "weekends", "daily"),
                        parse=_parse_days,
                    ),
                },
                once=True,
            ),
            Tool("alarm_list", "List alarms with their ids.", lambda: self._alarms.list()),
            Tool(
                "alarm_delete",
                "Delete an alarm. The user is asked to confirm.",
                lambda id: self._alarms.delete(id),
                {"id": _id("alarm")},
                describe=self._describe_alarm,
            ),
            Tool(
                "focus_start",
                "Start a focus session with work and break periods.",
                lambda work_minutes=25, break_minutes=5: self._focus.start(
                    work_minutes, break_minutes
                ),
                {
                    "work_minutes": Param("integer", "default 25", minimum=1, maximum=240),
                    "break_minutes": Param(
                        "integer", "default 5, 0 for no break", minimum=0, maximum=120
                    ),
                },
                once=True,
            ),
            Tool(
                "focus_control",
                "Pause, resume, stop or check the current focus session.",
                self._focus_control,
                {
                    "action": Param(
                        "string",
                        "what to do",
                        required=True,
                        choices=("pause", "resume", "stop", "status"),
                    )
                },
            ),
            Tool(
                "remember",
                "Remember a lasting fact about the user, such as a preference or a birthday.",
                lambda text: self._memory.remember(text),
                {"text": Param("string", "one short fact", required=True, max_length=500)},
                once=True,
            ),
            Tool(
                "recall",
                "Search remembered facts about the user, or list them if no query is given.",
                lambda query=None: self._memory.recall(query, 10) if query else self._memory.list(),
                {"query": Param("string", "words to look for", max_length=200)},
            ),
            Tool(
                "forget",
                "Forget a remembered fact. Find its id with recall. The user is asked to confirm.",
                lambda id: self._memory.forget(id),
                {"id": _id("fact")},
                describe=lambda id: f"Forget “{_short(self._memory.get(id).text)}”?",
            ),
        ]
        if self._computer is not None:
            tools += self._computer_tools()
        return tools

    def _computer_tools(self) -> list[Tool]:
        # Searching can take seconds, so these stay on the worker thread.
        return [
            Tool(
                "app_open",
                "Open an installed app by name. Only when the user asks for it.",
                lambda name: {"opened": self._computer.open_app(name).name},
                {"name": Param("string", "app name", required=True, max_length=80)},
                main_thread=False,
                once=True,
            ),
            Tool(
                "folder_find",
                "Search this PC for folders by name. Returns their paths.",
                lambda query: self._computer.find_folders(query, 8),
                {"query": Param("string", "folder name", required=True, max_length=80)},
                main_thread=False,
            ),
            Tool(
                "folder_open",
                "Show a folder in the file manager. Use an exact path from folder_find.",
                lambda path: self._computer.open_folder(path),
                {"path": Param("string", "path from folder_find", required=True)},
                main_thread=False,
                once=True,
            ),
        ]

    def _note_find(self, query: str | None = None) -> Any:
        return self._notes.search(query, _MAX_ITEMS) if query else self._notes.list(_MAX_ITEMS)

    def _note_update(self, id: int, text: str | None = None, tags: list | None = None) -> Any:
        if text is None and tags is None:
            raise ToolError("note_update: give the new text or tags")
        return self._notes.update(id, text=text, tags=tags)

    def _task_add(self, title: str, due: datetime | None = None, repeat: str | None = None) -> Any:
        return self._tasks.add(title, due=due, repeat=None if repeat == "none" else repeat)

    def _task_update(self, id: int, title: str | None = None, due: Any = None) -> Any:
        if title is None and due is None:
            raise ToolError("task_update: give the new title or due date")
        if due == "none":
            return self._tasks.update(id, title=title, clear_due=True)
        return self._tasks.update(id, title=title, due=due)

    def _alarm_add(
        self,
        time: str | None = None,
        in_minutes: int | None = None,
        label: str = "",
        date: date | None = None,
        days: list[int] | None = None,
        dates: list[date] | None = None,
    ) -> Any:
        """dates is not offered to the model: Checker uses it for one alarm on each day."""
        if dates:
            return [self._alarm_add(time, label=label, date=day) for day in dates]
        if (time is None) == (in_minutes is None):
            raise ToolError("alarm_add: give exactly one of time or in_minutes")
        if date and days:
            raise ToolError("alarm_add: give date for a one-off or days to repeat, not both")
        now = self._now()
        if in_minutes is not None:
            if date or days:
                raise ToolError("alarm_add: in_minutes cannot be combined with date or days")
            # Through UTC, so a daylight-saving change in between does not shift the wait.
            # Alarms have whole minutes; round up rather than ring early.
            target = datetime.fromtimestamp(now.timestamp() + in_minutes * 60 + 59, local_zone(now))
            time, date = target.strftime("%H:%M"), target.date()
        elif date and f"{date.isoformat()} {time}" <= now.strftime("%Y-%m-%d %H:%M"):
            raise ToolError(f"alarm_add: that is in the past; it is now {now:%Y-%m-%d %H:%M}")
        return self._alarms.add(
            time, label=label, date=date.isoformat() if date else None, days=days or []
        )

    def _describe_alarm(self, id: int) -> str:
        alarm = self._alarms.get(id)
        label = f" “{_short(alarm.label)}”" if alarm.label else ""
        return f"Delete the {alarm.time} alarm{label}?"

    def _focus_control(self, action: str) -> Any:
        if action != "status":
            getattr(self._focus, action)()
        return self._focus.state()
