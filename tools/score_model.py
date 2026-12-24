"""Score a model in LM Studio or Ollama on tests/agent_phrases.json.

    python tools/score_model.py                 # first chat model found
    python tools/score_model.py --model NAME --limit 10

Uses a throwaway in-memory database, never your own notes or alarms.
"""

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from jmo.agent.loop import AgentLoop, Failed, ToolFinished, ToolStarted
from jmo.agent.ollama_client import OllamaError
from jmo.agent.providers import ADDRESSES, APPS, make_client
from jmo.agent.tools import ToolRegistry
from jmo.db import connect
from jmo.services.alarms import AlarmsService
from jmo.services.computer import App, Computer, Folder, rank
from jmo.services.focus import FocusService
from jmo.services.memory import MemoryService
from jmo.services.notes import NotesService
from jmo.services.tasks import TasksService

PHRASES = Path(__file__).resolve().parents[1] / "tests/agent_phrases.json"
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class FakeComputer(Computer):
    """The pretend PC from the phrase file. Opens nothing."""

    def __init__(self, setup):
        super().__init__()
        self._list = [App(name, name) for name in setup["apps"]]
        self._folders = [Folder(Path(p).name, p) for p in setup["folders"]]

    def apps(self):
        return self._list

    def start(self, app):
        pass

    def find_folders(self, query, limit=12, cancel=None, seconds=0):
        return [f for f in self._folders if rank(query, f.name) is not None]

    def open_folder(self, path):
        return next(f for f in self._folders if f.path == path)


READ_ONLY = ("list", "find", "recall", "now_playing", "status")


def fresh(setup, now):
    conn = connect(":memory:")
    notes, tasks, alarms, focus, memory = (
        S(conn, now) for S in (NotesService, TasksService, AlarmsService, FocusService,
                               MemoryService))
    for n in setup["notes"]:
        notes.add(n["text"], n.get("tags", ()))
    for t in setup["tasks"]:
        tasks.add(t["title"], datetime.fromisoformat(t["due"]) if "due" in t else None)
    for a in setup["alarms"]:
        alarms.add(a["time"], a["label"], days=[DAYS.index(d) for d in a["days"]])
    for f in setup["facts"]:
        memory.remember(f["text"])
    return notes, tasks, alarms, focus, memory


def matches(want, got):
    if isinstance(want, str) and isinstance(got, str):
        return all(word in got.lower() for word in want.lower().split())
    return want == got


def in_minutes(arguments, at):
    clock, day = arguments.get("time"), arguments.get("date")
    if not clock or arguments.get("days"):
        return arguments
    when = datetime.combine(day or at.date(), datetime.strptime(str(clock)[:5], "%H:%M").time(),
                            at.tzinfo)
    return {"in_minutes": round((when - at).total_seconds() / 60), **arguments}


def changes(calls):
    return [c for c in calls if not any(word in c[0] for word in READ_ONLY)]


def run_case(client, data, case):
    at = datetime.fromisoformat(data["now"]).astimezone()
    services = fresh(data["setup"], lambda: at)
    actions = [step["args"].get("action") for step in case["expect"]
               if step["tool"] == "focus_control"]
    if actions:  # pausing, resuming or stopping needs a running timer
        services[3].start()
        if actions[0] == "resume":
            services[3].pause()
    registry = ToolRegistry(*services, now=lambda: at,
                            computer=FakeComputer(data["setup"]))
    pending, calls, failures = [], [], []

    def on_event(event):
        if isinstance(event, ToolStarted):
            pending.append(event.arguments)
        elif isinstance(event, ToolFinished):
            arguments = pending.pop()
            if event.ok:
                calls.append((event.name, registry.prepare(event.name, arguments).arguments))
        elif isinstance(event, Failed):
            failures.append(event.message)

    loop = AgentLoop(client, registry, services[4], lambda f: f(), lambda _: True, on_event,
                     lambda: at)
    loop._update_summary = lambda: None  # not part of the score
    reply = loop.run(case["say"], threading.Event())
    if failures:
        return False, failures[0]
    want = [(s["tool"], registry.prepare(s["tool"], s["args"]).arguments) for s in case["expect"]]
    if not want:
        extra = changes(calls)
        return not extra, f"should change nothing, did {extra}" if extra else ""
    # "In 90 minutes" may also be given as the clock time it works out to.
    calls = [(name, in_minutes(a, at)) if name == "alarm_add" else (name, a) for name, a in calls]
    rest = list(calls)
    for tool, arguments in want:
        hit = next((c for c in rest if c[0] == tool and all(
            matches(v, c[1].get(k)) for k, v in arguments.items())), None)
        if hit is None:
            return False, f"wanted {tool} {arguments}, got {calls}; it said: {reply}"
        rest.remove(hit)
    extra = changes(rest)
    return not extra, f"also did {extra}" if extra else ""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", choices=APPS, default="lmstudio")
    parser.add_argument("--url")
    parser.add_argument("--model")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--at-once", type=int, default=2, help="phrases to ask at the same time")
    args = parser.parse_args()
    url = args.url or ADDRESSES[args.app]
    client = make_client(args.app, url)
    try:
        models = client.list_models()
    except OllamaError as e:
        sys.exit(str(e))
    if not models and not args.model:
        sys.exit(f"{APPS[args.app]} has no chat model yet.")
    client.model = args.model or models[0]
    data = json.loads(PHRASES.read_text(encoding="utf-8"))
    cases, passed, start = data["cases"][: args.limit], 0, time.monotonic()
    print(f"Scoring {client.model} on {len(cases)} phrases")

    def ask(case):
        began = time.monotonic()
        own = make_client(args.app, url, client.model)
        return case, *run_case(own, data, case), time.monotonic() - began

    with ThreadPoolExecutor(max(1, args.at_once)) as pool:
        for case, ok, why, took in pool.map(ask, cases):
            passed += ok
            print(f"{'ok  ' if ok else 'FAIL'} {took:5.1f}s  {case['say']}"
                  + (f"\n       {why}" if why else ""), flush=True)
    print(f"\n{passed}/{len(cases)} right in {time.monotonic() - start:.0f}s")


if __name__ == "__main__":
    main()
