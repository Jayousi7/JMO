"""AgentLoop with a scripted model. Services are the real ones on an in-memory database."""

import json
import threading
from datetime import datetime
from unittest.mock import MagicMock

import pytest

from jmo.agent import loop as agent_loop
from jmo.agent.loop import AgentLoop, Done, Failed, TextDelta, ToolFinished, ToolStarted
from jmo.agent.ollama_client import ChatChunk, OllamaCancelled, OllamaNotRunning, ToolCall
from jmo.agent.tools import ToolRegistry
from jmo.db import connect
from jmo.services.alarms import AlarmsService
from jmo.services.focus import FocusService
from jmo.services.memory import MemoryService
from jmo.services.notes import NotesService
from jmo.services.tasks import TasksService

NOW = datetime(2026, 1, 30, 9, 15).astimezone()


class FakeClient:
    """Each script entry is one reply: text, a list of calls, an exception or a function."""

    def __init__(self, *script):
        self.script = list(script)
        self.requests = []

    def chat(self, messages, tools=None, cancel=None):
        self.requests.append((json.loads(json.dumps(messages)), tools))
        reply = self.script.pop(0)
        if callable(reply):
            reply = reply(cancel)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            for word in reply.split():
                yield ChatChunk(text=word + " ")
        else:
            yield ChatChunk(thinking="hm", tool_calls=tuple(ToolCall(*call) for call in reply))
        yield ChatChunk(done=True)


class Bench:
    def __init__(self):
        conn = connect(":memory:")
        services = NotesService, TasksService, AlarmsService, FocusService, MemoryService
        built = [service(conn, lambda: NOW) for service in services]
        self.notes, self.tasks, self.alarms, self.focus, self.memory = built
        self.computer = MagicMock()
        self.on_main = False
        self.confirm = MagicMock(return_value=True)
        self.cancel = threading.Event()
        self.events = []
        self.name = ""
        self.loop = AgentLoop(
            None,
            ToolRegistry(*built, now=lambda: NOW, computer=self.computer),
            self.memory,
            self.run_on_main,
            self.confirm,
            self.events.append,
            now=lambda: NOW,
            robot_name=lambda: self.name,
        )

    def run_on_main(self, function):
        assert not self.on_main
        self.on_main = True
        try:
            return function()
        finally:
            self.on_main = False

    def say(self, text, *script):
        self.client = self.loop._client = FakeClient(*script)
        self.events.clear()
        return self.loop.run(text, self.cancel)

    def fill_history(self):
        for n in range(agent_loop.HISTORY_MESSAGES // 2):
            self.say(f"q{n}", "a")

    def finished(self):
        return [e for e in self.events if isinstance(e, ToolFinished)]

    def stored(self):
        return [(m.role, m.content) for m in self.memory.recent_messages(100)]


@pytest.fixture
def bench():
    return Bench()


def test_streams_and_stores_a_plain_answer(bench):
    assert bench.say("hello", "Hi there!") == "Hi there! "
    assert bench.events == [TextDelta("Hi "), TextDelta("there! "), Done("Hi there! ")]
    assert bench.stored() == [("user", "hello"), ("assistant", "Hi there! ")]
    messages, _ = bench.client.requests[0]
    assert [m["role"] for m in messages] == ["system", "user"]


def test_several_tools_over_several_rounds(bench):
    bench.say(
        "tea and an alarm",
        [("task_add", {"title": "Buy tea"}), ("alarm_add", {"time": "10:00"})],
        [("task_list", {})],
        "Both filed.",
    )
    assert [t.title for t in bench.tasks.list()] == ["Buy tea"]
    assert [a.time for a in bench.alarms.list()] == ["10:00"]
    assert [type(e) for e in bench.events[:6]] == [ToolStarted, ToolFinished] * 3
    assert all(e.ok for e in bench.finished())
    messages, _ = bench.client.requests[-1]
    roles = " ".join(m["role"] for m in messages)
    assert roles == "system user assistant tool tool assistant tool"
    assert messages[2]["thinking"] == "hm" and len(messages[2]["tool_calls"]) == 2
    assert messages[3]["tool_name"] == "task_add" and '"ok": true' in messages[3]["content"]


def test_mistakes_go_back_to_the_model(bench):
    bench.say(
        "x",
        [("task_add", {"name": "Tea"}), ("rm_rf", {}), ("task_complete", {"id": 9})],
        [("task_add", {"title": "Tea"})],
        "Done.",
    )
    assert [e.ok for e in bench.finished()] == [False, False, False, True]
    results = [m["content"] for m in bench.client.requests[1][0] if m["role"] == "tool"]
    assert "title is required" in results[0]
    assert "no tool named" in results[1]
    assert "no task with id 9" in results[2]


def test_round_limit_ends_with_an_answer_without_tools(bench):
    bench.say("x", *[[("task_list", {})]] * agent_loop.MAX_TOOL_ROUNDS, "Phew.")
    assert len(bench.finished()) == agent_loop.MAX_TOOL_ROUNDS
    messages, tools = bench.client.requests[-1]
    assert tools is None and messages[-1]["role"] == "system"
    assert bench.events[-1] == Done("Phew. ")


def test_calls_are_ignored_after_the_round_limit(bench):
    script = [[("task_list", {})]] * agent_loop.MAX_TOOL_ROUNDS
    text = bench.say("x", *script, [("task_add", {"title": "Sneaky"})])
    assert bench.tasks.list() == [] and "ran out of steps" in text


def test_too_many_calls_in_one_reply(bench):
    calls = [("task_add", {"title": f"t{n}"}) for n in range(agent_loop.MAX_CALLS_PER_ROUND + 3)]
    bench.say("x", calls, "Ok.")
    assert len(bench.tasks.list()) == agent_loop.MAX_CALLS_PER_ROUND
    results = [m for m in bench.client.requests[1][0] if m["role"] == "tool"]
    assert len(results) == len(calls) and "not run" in results[-1]["content"]


def test_a_repeated_add_is_not_done_twice(bench):
    call = [("task_add", {"title": "Tea"})]
    bench.say("x", call, call, "Ok.")
    assert len(bench.tasks.list()) == 1
    bench.say("again please", call, "Ok.")
    assert len(bench.tasks.list()) == 2


@pytest.mark.parametrize("answer", [True, False, None])
def test_deleting_needs_a_yes(bench, answer):
    note = bench.notes.add("Wifi code", [])
    bench.confirm.return_value = answer
    bench.say("bin it", [("note_delete", {"id": note.id})], "Ok.")
    bench.confirm.assert_called_once_with("Delete the note “Wifi code”?")
    assert len(bench.notes.list(5)) == (0 if answer else 1)
    assert bench.finished()[0].ok is bool(answer)


def test_no_question_about_something_that_does_not_exist(bench):
    bench.say("bin it", [("forget", {"id": 4})], "Ok.")
    bench.confirm.assert_not_called()


def test_cancel_while_the_question_is_open(bench):
    note = bench.notes.add("Keep me", [])
    bench.confirm.side_effect = lambda _: bench.cancel.set() or True
    bench.say("bin it", [("note_delete", {"id": note.id})])
    assert len(bench.notes.list(5)) == 1
    assert bench.events[-1] == Done("", cancelled=True)
    assert len(bench.finished()) == 1


def test_cancel_between_tools_keeps_a_truthful_record(bench):
    bench.computer.find_folders.side_effect = lambda *_: bench.cancel.set()
    bench.say("x", [("folder_find", {"query": "x"}), ("task_add", {"title": "Never"})])
    assert bench.tasks.list() == []
    assert bench.events[-1].cancelled
    assert "succeeded: folder_find" in bench.stored()[-1][1]


def test_cancel_while_streaming(bench):
    def reply(cancel):
        cancel.set()
        return "too late"

    bench.say("x", reply)
    assert bench.events == [Done("", cancelled=True)]


def test_searching_runs_off_the_main_thread_and_its_errors_are_readable(bench):
    def search(query, limit):
        assert not bench.on_main
        raise LookupError("No such folder.")

    bench.computer.find_folders.side_effect = search
    bench.say("find jazz", [("folder_find", {"query": "jazz"})], "No luck.")
    assert bench.finished()[0].error == "No such folder."


def test_unexpected_tool_failure_hides_the_details(bench):
    bench.computer.find_folders.side_effect = RuntimeError("token=abc")
    bench.say("x", [("folder_find", {"query": "x"})], "Hm.")
    assert "internal problem" in bench.finished()[0].error
    assert "token=abc" not in json.dumps(bench.client.requests[1][0])


def test_server_down(bench):
    error = OllamaNotRunning("Ollama is not running.")
    assert bench.say("add tea", error) == ""
    assert bench.events == [Failed("Ollama is not running.", error)]
    assert bench.stored()[-1][1].startswith("[Interrupted")


def test_empty_reply_still_says_something(bench):
    assert bench.say("x", "") != ""


def test_broken_memory_does_not_stop_the_answer(bench):
    bench.memory.recall = MagicMock(side_effect=RuntimeError("fts"))
    bench.say("x", "Hi.")
    assert isinstance(bench.events[-1], Done)


def test_facts_and_history_reach_the_model(bench):
    bench.memory.remember("Allergic to walnuts")
    bench.say("hi", "Hi.")
    bench.memory.set_summary("They like tea.")
    bench.say("can I eat walnuts?", "No!")
    messages, _ = bench.client.requests[0]
    assert "Allergic to walnuts" in messages[0]["content"]
    assert "They like tea." in messages[0]["content"]
    assert [m["content"] for m in messages[1:]] == ["hi", "Hi. ", "can I eat walnuts?"]


def test_renaming_works_without_a_restart(bench):
    bench.say("who are you?", "Nobody yet.")
    assert "You have no name yet" in bench.client.requests[0][0][0]["content"]
    bench.name = "Bolt"
    bench.say("and now?", "Bolt!")
    assert 'named you "Bolt"' in bench.client.requests[0][0][0]["content"]


def test_history_is_bounded_and_older_messages_are_summarised(bench):
    bench.fill_history()
    bench.say("one more", "a", "They asked q0.")
    assert len(bench.client.requests[0][0]) == agent_loop.HISTORY_MESSAGES + 2
    summary_request, tools = bench.client.requests[1]
    assert tools is None
    assert "q0" in summary_request[1]["content"] and "one more" not in summary_request[1]["content"]
    assert bench.memory.get_summary() == "They asked q0."
    assert isinstance(bench.events[-1], Done)
    bench.say("next", "a")
    assert len(bench.client.requests) == 1  # not summarised again so soon


@pytest.mark.parametrize("problem", [OllamaNotRunning("down"), OllamaCancelled("x"), ""])
def test_failed_summary_is_harmless_and_retried(bench, problem):
    bench.fill_history()
    bench.say("one more", "a", problem)
    assert bench.events[-1] == Done("a ") and bench.memory.get_summary() == ""
    bench.say("again", "a", "Fine now.")
    assert bench.memory.get_summary() == "Fine now."


def test_a_new_message_interrupts_the_summary(bench):
    # SQLite connections belong to one thread, so memory is a stand-in here.
    memory = bench.loop._memory = MagicMock()
    memory.recent_messages.side_effect = lambda n: [MagicMock(role="user", content="q")] * n
    memory.recall.return_value = []
    memory.get_summary.return_value = ""
    summarising = threading.Event()

    def slow_summary(cancel):
        summarising.set()
        assert cancel.wait(5)
        return OllamaCancelled("Cancelled.")

    first = threading.Thread(target=bench.say, args=("one", "a", slow_summary))
    first.start()
    assert summarising.wait(5)
    bench.loop._client = FakeClient("Hello.", "Sum.")
    assert bench.loop.run("two", threading.Event()) == "Hello. "
    first.join(5)
    assert not first.is_alive()
    memory.set_summary.assert_called_once_with("Sum.", memory.chat)


def test_the_model_is_told_that_a_lookup_changed_nothing(bench):
    task = bench.tasks.add("Water the plants")
    bench.say("done with the plants", [("task_list", {})], [("task_complete", {"id": task.id})], "Ok")
    looked, completed = (bench.client.requests[i][0][-1]["content"] for i in (1, 2))
    assert "nothing has been changed" in looked and "nothing has been changed" not in completed


def test_a_wrong_repeat_is_fixed_and_the_model_is_told(bench):
    bench.say(
        "alarm at 9:30pm on Monday, call mum",
        [("alarm_add", {"time": "21:30", "days": ["monday"], "label": "call mum"})],
        "Set for Monday.",
    )
    [alarm] = bench.alarms.list()
    assert (alarm.date, alarm.days, alarm.label) == ("2026-02-02", [], "call mum")
    result = bench.client.requests[1][0][-1]["content"]
    assert '"corrected"' in result and "Monday 2026-02-02 only" in result
    assert bench.finished()[0].arguments["date"].isoformat() == "2026-02-02"


def test_a_call_sent_back_is_silent_and_may_be_insisted_on(bench):
    call = [("alarm_add", {"time": "07:00", "days": ["daily"]})]
    bench.say("wake me at 7", call, call, "Done.")
    assert [(e.ok, e.error) for e in bench.finished()] == [(False, ""), (True, "")]
    assert "not saved yet" in bench.client.requests[1][0][-1]["content"]
    assert [a.days for a in bench.alarms.list()] == [list(range(7))]


def test_the_check_sees_the_messages_before(bench):
    bench.say("I want a weekly alarm for the bins", "Which day and time?")
    call = [("alarm_add", {"time": "19:00", "days": ["monday"], "label": "bins"})]
    bench.say("Monday at 7pm", call, "Done.")
    assert [a.days for a in bench.alarms.list()] == [[0]]


def test_two_named_days_give_two_alarms_that_do_not_repeat(bench):
    bench.say(
        "alarm on Monday and Wednesday at 7, gym",
        [("alarm_add", {"time": "07:00", "days": ["monday", "wednesday"], "label": "gym"})],
        "Set for both days.",
    )
    assert [(a.date, a.days, a.label) for a in bench.alarms.list()] == [
        ("2026-02-02", [], "gym"), ("2026-02-04", [], "gym")]
