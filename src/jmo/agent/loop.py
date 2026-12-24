"""One conversation turn: model, tools, model again, until there is an answer."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from jmo.agent import prompt
from jmo.agent.check import Checker, SentBack
from jmo.agent.ollama_client import CancelFlag, OllamaCancelled, OllamaError, ToolCall
from jmo.agent.tools import ToolError, ToolRegistry, as_data_block, error_text

log = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 6
MAX_CALLS_PER_ROUND = 10
HISTORY_MESSAGES = 16
MAX_HISTORY_TEXT = 2000
MAX_SUMMARY_TEXT = 1500
RECALL_LIMIT = 5

LOOKUPS = ("note_find", "task_list", "alarm_list", "recall", "folder_find")
LOOKED_ONLY = (
    "\nThis was only a lookup: nothing has been changed, finished, opened or deleted. If the user "
    "wants that, call the tool for it now, before you answer."
)
CALL_AGAIN = (
    "\nThis is a normal check, not a problem. Make the call again now, before you write anything. "
    "Do not apologise or ask the user about it."
)


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ToolStarted:
    name: str
    arguments: Any  # exactly what the model sent, unchecked


@dataclass(frozen=True)
class ToolFinished:
    name: str
    ok: bool
    data: Any = None  # plain data from the service when ok
    error: str = ""  # empty when the call only went back to the model for a correction
    arguments: dict[str, Any] | None = None  # what was really used, when ok


@dataclass(frozen=True)
class Done:
    text: str
    cancelled: bool = False


@dataclass(frozen=True)
class Failed:
    message: str
    error: Exception


Event = TextDelta | ToolStarted | ToolFinished | Done | Failed


@dataclass
class _Turn:
    cancel: CancelFlag
    checker: Checker = field(default_factory=lambda: Checker(""))
    text: str = ""
    succeeded: list[str] = field(default_factory=list)
    finished_once: set[str] = field(default_factory=set)


class AgentLoop:
    def __init__(
        self,
        client: Any,
        registry: ToolRegistry,
        memory: Any,
        run_on_main: Callable[[Callable[[], Any]], Any],
        confirm: Callable[[str], bool],
        on_event: Callable[[Event], None],
        now: Callable[[], datetime] = datetime.now,
        robot_name: Callable[[], str] = str,
    ) -> None:
        """confirm and on_event are called on the thread that calls run().

        robot_name is asked on the main thread for every message, so renaming works at once.
        """
        self._robot_name = robot_name
        self._client = client
        self._registry = registry
        self._memory = memory
        self._run_on_main = run_on_main
        self._confirm = confirm
        self._on_event = on_event
        self._now = now
        self._lock = threading.Lock()
        self._summary_cancel = threading.Event()
        # Unknown after a restart, so assume a summary is due; overlap is harmless.
        self._unsummarised = HISTORY_MESSAGES

    def run(self, user_text: str, cancel: threading.Event) -> str:
        """Handle one message. Ends with exactly one Done or Failed event, and never raises.

        May go on briefly after that event to update the summary. A new run() cuts that short.
        """
        self._summary_cancel.set()
        with self._lock:
            self._summary_cancel = threading.Event()
            turn = _Turn(cancel)
            try:
                self._converse(user_text, turn)
                if cancel.is_set():
                    raise OllamaCancelled("Cancelled.")
                self._save(user_text, turn.text)
            except OllamaCancelled:
                self._save_interrupted(user_text, turn)
                self._on_event(Done(turn.text, cancelled=True))
                return turn.text
            except Exception as error:
                self._save_interrupted(user_text, turn)
                if isinstance(error, OllamaError):
                    message = str(error)
                else:
                    log.exception("Agent turn failed")
                    message = "Something went wrong while answering."
                self._on_event(Failed(message, error))
                return turn.text
            self._on_event(Done(turn.text))
            if not cancel.is_set():
                self._update_summary()
            return turn.text

    # --- the turn --------------------------------------------------------------------------

    def _converse(self, user_text: str, turn: _Turn) -> None:
        messages = self._main(lambda: self._opening_messages(user_text))
        turn.checker = Checker(user_text, [m["content"] for m in messages[1:-1]])
        schemas = self._registry.schemas()
        for _ in range(MAX_TOOL_ROUNDS):
            reply, calls = self._ask(messages, schemas, turn)
            if not calls:
                if not turn.text:
                    self._say("Hm, I lost my slip of paper. Could you say that again?", turn)
                return
            messages.append(reply)
            for position, call in enumerate(calls):
                if turn.cancel.is_set():
                    raise OllamaCancelled("Cancelled.")
                content = (
                    self._use_tool(call, turn)
                    if position < MAX_CALLS_PER_ROUND
                    else _failure("Too many calls at once. This one was not run.")
                )
                messages.append({"role": "tool", "tool_name": call.name, "content": content})
        messages.append({"role": "system", "content": prompt.FINAL_ANSWER})
        before = turn.text
        self._ask(messages, None, turn)
        if turn.text == before:
            done = ", ".join(turn.succeeded) or "nothing"
            self._say(f"I ran out of steps. Finished so far: {done}.", turn)

    def _ask(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, turn: _Turn
    ) -> tuple[dict[str, Any], list[ToolCall]]:
        text = thinking = ""
        calls: list[ToolCall] = []
        for chunk in self._client.chat(messages, tools, turn.cancel):
            if turn.cancel.is_set():
                raise OllamaCancelled("Cancelled.")
            thinking += chunk.thinking
            calls += chunk.tool_calls
            if chunk.text:
                if not text and turn.text:
                    self._say("\n\n", turn)
                text += chunk.text
                self._say(chunk.text, turn)
        reply: dict[str, Any] = {"role": "assistant", "content": text}
        if thinking:
            reply["thinking"] = thinking
        if calls:
            reply["tool_calls"] = [
                {
                    "type": "function",
                    "function": {
                        "index": index,
                        "name": call.name,
                        "arguments": call.arguments if isinstance(call.arguments, dict) else {},
                    },
                }
                for index, call in enumerate(calls)
            ]
        return reply, calls

    def _say(self, text: str, turn: _Turn) -> None:
        turn.text += text
        self._on_event(TextDelta(text))

    def _use_tool(self, call: ToolCall, turn: _Turn) -> str:
        """Run one call and return the message for the model. Emits a started/finished pair."""
        self._on_event(ToolStarted(call.name, call.arguments))
        try:
            data, arguments, changed = self._execute(call, turn)
        except OllamaCancelled:
            self._on_event(ToolFinished(call.name, False, error="Cancelled."))
            raise
        except SentBack as error:
            self._on_event(ToolFinished(call.name, False))
            return _failure(error_text(error)) + CALL_AGAIN
        except Exception as error:  # noqa: BLE001 - _readable logs the unexpected ones
            message = _readable(error)
            self._on_event(ToolFinished(call.name, False, error=message))
            return _failure(message)
        turn.succeeded.append(call.name)
        self._on_event(ToolFinished(call.name, True, data=data, arguments=arguments))
        outcome = {"ok": True, "data": data}
        if changed:
            outcome["corrected"] = f"{changed} Tell the user what was really saved."
        result = as_data_block("tool_result", outcome)
        # Small models look something up and then claim to have changed it.
        return result + LOOKED_ONLY if call.name in LOOKUPS else result

    def _execute(self, call: ToolCall, turn: _Turn) -> tuple[Any, dict[str, Any], str]:
        """Return the result, the arguments that were used and what was corrected in them."""
        prepared = self._registry.prepare(call.name, call.arguments)
        arguments, changed = turn.checker.review(
            call.name, prepared.arguments, self._now().replace(tzinfo=None)
        )
        prepared = replace(prepared, arguments=arguments)
        tool = prepared.tool
        fingerprint = f"{tool.name} {sorted(prepared.arguments.items())}"
        if tool.once and fingerprint in turn.finished_once:
            raise ToolError("This already succeeded earlier in this turn, so it was not repeated.")
        if tool.destructive:
            question = self._main(prepared.describe)
            if self._confirm(question) is not True:
                raise ToolError("The user said no. Nothing was removed. Do not try again.")
            if turn.cancel.is_set():
                raise OllamaCancelled("Cancelled.")
        data = self._main(prepared.run) if tool.main_thread else prepared.run()
        turn.finished_once.add(fingerprint)
        return data, arguments, changed

    def _main[T](self, function: Callable[[], T]) -> T:
        """Run on the main thread, carrying exceptions back here instead of raising there."""
        outcome: list[tuple[bool, Any]] = []

        def guarded() -> None:
            try:
                outcome.append((True, function()))
            except Exception as error:  # noqa: BLE001 - raised again below
                outcome.append((False, error))

        self._run_on_main(guarded)
        if not outcome:
            raise RuntimeError("The main thread did not run the request")
        ok, value = outcome[0]
        if not ok:
            raise value
        return value

    # --- memory ----------------------------------------------------------------------------

    def _opening_messages(self, user_text: str) -> list[dict[str, Any]]:
        """Runs on the main thread. Missing context is a nuisance, not a reason to fail."""
        summary = _tolerate(self._memory.get_summary, "") or ""
        facts = _tolerate(lambda: self._memory.recall(user_text, RECALL_LIMIT), [])
        history = _tolerate(lambda: self._memory.recent_messages(HISTORY_MESSAGES), [])
        system = prompt.build_system_prompt(
            self._now(),
            _tolerate(self._robot_name, ""),
            summary,
            [f.text for f in facts],
            "app_open" in self._registry.names,
        )
        return [
            {"role": "system", "content": system},
            *(
                {"role": m.role, "content": m.content[:MAX_HISTORY_TEXT]}
                for m in history
                if m.role in ("user", "assistant")
            ),
            {"role": "user", "content": user_text},
        ]

    def switched(self) -> None:
        """Another chat was opened."""
        self._summary_cancel.set()
        self._unsummarised = HISTORY_MESSAGES

    def _save(self, user_text: str, reply: str) -> None:
        def save() -> None:
            self._memory.add_message("user", user_text)
            self._memory.add_message("assistant", reply)

        self._main(save)
        self._unsummarised += 2

    def _save_interrupted(self, user_text: str, turn: _Turn) -> None:
        # Both sides are always stored, so the next turn does not see an unanswered request
        # and quietly carry it out again.
        done = ", ".join(turn.succeeded) or "nothing"
        note = f"[Interrupted before finishing. Tools that succeeded: {done}.]"
        try:
            self._save(user_text, f"{turn.text}\n\n{note}".strip())
        except Exception:
            log.exception("Could not save the interrupted turn")

    def _update_summary(self) -> None:
        """Fold messages that have left the history window into the rolling summary."""
        if self._unsummarised < HISTORY_MESSAGES:
            return
        window = HISTORY_MESSAGES + min(self._unsummarised, 2 * HISTORY_MESSAGES)
        try:
            old, recent, chat = self._main(
                lambda: (self._memory.get_summary() or "", self._memory.recent_messages(window),
                         self._memory.chat)
            )
            leaving = recent[:-HISTORY_MESSAGES]
            if not leaving:
                return
            request = prompt.build_summary_messages(
                old, [(m.role, m.content[:MAX_HISTORY_TEXT]) for m in leaving]
            )
            chunks = self._client.chat(request, None, self._summary_cancel)
            text = "".join(chunk.text for chunk in chunks).strip()
            if text:
                self._main(lambda: self._memory.set_summary(text[:MAX_SUMMARY_TEXT], chat))
                self._unsummarised = 0
        except OllamaCancelled:
            pass  # a new message arrived; try again after it
        except Exception:
            log.warning("Could not update the conversation summary", exc_info=True)


def _failure(message: str) -> str:
    return as_data_block("tool_result", {"ok": False, "error": message})


def _readable(error: Exception) -> str:
    if isinstance(error, ToolError | LookupError | ValueError):
        return error_text(error)
    log.error("Tool failed unexpectedly", exc_info=error)
    return "It failed because of an internal problem."


def _tolerate[T](function: Callable[[], T], fallback: T) -> T:
    try:
        return function()
    except Exception:
        log.warning("Could not load conversation context", exc_info=True)
        return fallback
