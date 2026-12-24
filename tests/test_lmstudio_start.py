import json
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from jmo.agent.lmstudio_cli import LMStudio, LMStudioError, local_address, run_quietly
from jmo.agent.loop import Failed
from jmo.agent.ollama_client import OllamaNotRunning
from jmo.platform.shortcut import Shortcuts
from jmo.settings import Settings
from jmo.ui.panels.chat import ChatPage
from jmo.ui.panels.settings import SettingsPage
from jmo.ui.pet_window import PetWindow
from jmo.ui.sprites import Skin
from jmo.ui.worker import Worker

URL = "http://127.0.0.1:1234/v1"


class FakePC:
    """LM Studio as its lms tool and its server show it."""

    def __init__(self, path, installed=("gemma",), loaded=(), running=False):
        self.installed, self.loaded, self.running = list(installed), list(loaded), running
        self.port, self.calls, self.broken, self.slow = 1234, [], set(), set()
        self.load_fails, self.base_url, self.model = False, "", ""
        path.write_text("")
        self.lms = LMStudio(path, self.run, lambda address: self.running and address[1] == self.port,
                            patience=0)

    def run(self, command, seconds):
        assert seconds > 0
        args = command[1:]
        self.calls.append(args)
        if args[0] in self.slow or args[:2] == ["server", "start"] and "start" in self.slow:
            raise subprocess.TimeoutExpired(command, seconds)
        if args[0] in self.broken:
            return 0, "{oops", ""
        if args[:2] == ["server", "status"]:
            return 0, json.dumps({"running": self.running, "port": self.port}), ""
        if args[:2] == ["server", "start"]:
            self.running, self.port = True, int(args[3])
        elif args[0] == "ps":
            return 0, json.dumps([self.row(n) | {"identifier": n} for n in self.loaded]), ""
        elif args[0] == "ls":
            return 0, json.dumps([self.row(n) for n in self.installed]), ""
        elif args[0] == "load":
            if self.load_fails:
                return 1, "", "\x1b[31mNot enough memory\x1b[0m\nmore"
            self.loaded.append(args[1])
        elif args[0] == "unload":
            self.loaded.remove(args[1])
        return 0, "", ""

    @staticmethod
    def row(name):
        return {"type": "embedding" if "embed" in name else "llm", "modelKey": name,
                "maxContextLength": 262144}

    def list_models(self):
        if not self.running:
            raise OllamaNotRunning("LM Studio's server isn't answering.")
        return [n for n in self.installed if "embed" not in n]

    def did(self, word):
        return [c for c in self.calls if word in c]

    def look(self, chosen="", wake=True, url=URL, swap=False):
        return self.lms.look(self, url, chosen, wake, swap)


@pytest.fixture
def pc(tmp_path):
    return lambda **kw: FakePC(tmp_path / "lms", **kw)


def test_only_this_pc_counts():
    for url in (URL, "localhost", "127.0.0.1:99", "http://[::1]:1234/v1", " http://LOCALHOST "):
        assert local_address(url), url
    for url in ("http://192.168.1.5:1234/v1", "https://ai.example.com", "0.0.0.0:1234", "",
                "http://127.0.0.1@example.com/v1", "http://localhost.example.com", "http://[bad",
                "http://localhost:99999"):
        assert local_address(url) is None, url


def test_missing_tool_or_remote_address(pc, tmp_path):
    p = pc(running=True)
    assert p.lms.can_start(URL) and not p.lms.can_start("http://192.168.1.5:1234/v1")
    assert not LMStudio(tmp_path / "gone").can_start(URL)
    assert p.look(url="http://192.168.1.5:1234/v1").model == "gemma" and not p.calls


def test_starts_the_server_and_loads_the_only_model(pc):
    p = pc(installed=("text-embedding-nomic", "gemma"))
    found = p.look()
    assert found.model == "gemma" and found.names == ["gemma"]
    assert p.did("start") == [["server", "start", "--port", "1234"]]
    assert p.did("load") == [["load", "gemma", "--context-length", "8192", "--gpu", "max", "-y"]]


def test_loads_the_chosen_model_and_never_guesses(pc):
    p = pc(installed=("a", "b"))
    found = p.look()
    assert found.ask and not found.model and found.names == ["a", "b"] and not p.did("load")
    assert p.look(chosen="deleted").ask and not p.did("load")
    assert p.look(chosen="b").model == "b" and p.loaded == ["b"]


def test_never_loads_on_top_of_another_model(pc):
    p = pc(installed=("a", "b"), loaded=("a",), running=True)
    found = p.look(chosen="b")
    assert found.model == "a" and found.blocked == "b" and not p.did("load")
    assert p.look(wake=False).model == "a" and not p.did("start")
    assert not p.look(chosen="deleted").blocked


def test_switching_unloads_the_other_model_only_when_asked(pc):
    p = pc(installed=("a", "b"), loaded=("a", "embed"), running=True)
    assert p.look(chosen="deleted", swap=True).model == "a" and not p.did("unload")
    found = p.look(chosen="b", swap=True)
    assert p.did("unload") == [["unload", "a"]] and "embed" in p.loaded
    p.loaded.remove("embed")
    found = p.look(chosen="b", swap=True)
    assert found.model == "b" and not found.blocked and len(p.did("unload")) == 1


def test_an_embedding_model_is_neither_loaded_nor_in_the_way(pc):
    p = pc(installed=("embed",))
    assert p.look().names == [] and not p.did("load")
    p = pc(loaded=("embed",), running=True)
    assert p.look().model == "gemma"


def test_a_look_without_waking_changes_nothing(pc):
    p = pc()
    with pytest.raises(OllamaNotRunning):
        p.look(wake=False)
    assert p.calls == []  # the tool itself could start LM Studio
    p.running = True
    found = p.look(wake=False)
    assert not found.model and "Check again" in found.note and not p.did("load")


def test_server_that_will_not_start(pc):
    p = pc()
    p.slow = {"start"}
    with pytest.raises(LMStudioError, match="didn't start"):
        p.look()
    assert len(p.did("start")) == 1 and not p.did("load")


def test_other_ports_and_other_servers(pc):
    p = pc(running=True)
    p.port = 4321
    with pytest.raises(LMStudioError, match="4321"):
        p.look()
    p.lms._answers = lambda address: True  # another program answers at that address
    assert p.look().model == "gemma" and not p.did("start") and not p.did("load")


@pytest.mark.parametrize("trouble", ["broken", "slow"])
@pytest.mark.parametrize("command", ["server", "ps"])
def test_unreadable_answers_fall_back_to_the_server(pc, trouble, command):
    p = pc(installed=("a", "b"), running=True)
    setattr(p, trouble, {command})
    assert p.look(chosen="b").model == "b" and not p.did("load")


def test_broken_model_list(pc):
    p = pc(installed=("a", "b"), running=True)
    p.broken = {"ls"}
    assert p.look().ask and p.look(chosen="b").model == "b"


@pytest.mark.parametrize("slow", [True, False])
def test_failed_load_is_told_calmly(pc, slow):
    p = pc()
    p.load_fails, p.slow = True, {"load"} if slow else set()
    found = p.look()
    assert not found.model and len(p.did("load")) == 1
    assert ("too long" if slow else "Not enough memory") in found.note and "\x1b" not in found.note


def test_run_quietly():
    code, out, err = run_quietly([sys.executable, "-c", "print('hé'.encode('utf-8'))"], 20)
    assert code == 0 and "xc3" in out and err == ""
    with pytest.raises(OSError):
        run_quietly(["no-such-tool-here"], 5)


def test_run_quietly_does_not_wait_for_what_the_command_started():
    child = "import time; time.sleep(6)"
    code = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {child!r}])"
    before = time.monotonic()
    assert run_quietly([sys.executable, "-c", code], 20)[0] == 0
    assert time.monotonic() - before < 5
    with pytest.raises(subprocess.TimeoutExpired):
        run_quietly([sys.executable, "-c", child], 0.3)


class FakeBrain(QObject):
    event, question = Signal(object), Signal(object)

    def __init__(self, client):
        super().__init__()
        self.client, self.busy = client, False
        self.memory = SimpleNamespace(recent_messages=lambda n: [])


@pytest.fixture
def chat_for(qtbot):
    workers = []

    def make(p, **kw):
        workers.append(Worker())
        page = ChatPage(FakeBrain(p), workers[-1], Settings(**kw), lambda: None,
                        {"lmstudio": p.lms})
        qtbot.addWidget(page)
        page.wait = lambda: qtbot.waitUntil(lambda: not page.checking)
        return page

    yield make
    for w in workers:
        w.close()


def test_the_chat_wakes_the_model_once(pc, chat_for):
    p = pc()
    page = chat_for(p)
    page.wake()
    assert page.waking and "Waking up" in page.status.text() and not page.ready
    page.wait()
    assert page.ready and "Waking" not in page.status.text() and not page.waking
    calls = len(p.calls)
    page.refresh()
    page.wait()
    assert len(p.calls) == calls  # not asked again with every message


def test_the_user_picks_when_there_are_several(pc, chat_for):
    p = pc(installed=("a", "b"))
    page, said = chat_for(p), []
    page.reacted.connect(lambda mood, line: said.append(line))
    page.wake()
    page.wait()
    assert not page.ready and page.names == ["a", "b"]
    assert "Which chat model" in said[0]
    page.choose("b")
    page.wait()
    assert page.ready and p.loaded == ["b"] and page.settings.ai_model == "b"
    page.choose("a")
    page.wait()
    assert p.loaded == ["b"] and p.model == "b" and page.blocked == "a"
    page.choose("a", swap=True)
    page.wait()
    assert p.loaded == ["a"] and p.model == "a" and not page.blocked


def test_failure_does_not_repeat_itself(pc, chat_for, qtbot):
    p = pc()
    p.slow = {"start"}
    page = chat_for(p)
    page.wake()
    page.wait()
    assert not page.ready and "didn't start" in page.status.text()
    for _ in range(3):
        page.refresh()  # the bar opens
        page.wait()
    qtbot.wait(50)
    assert len(p.did("start")) == 1
    page._on_event(Failed("The connection broke.", None))  # a message the user sent
    page.wait()
    assert len(p.did("start")) == 2 and page.status.text() == "The connection broke."


@pytest.mark.parametrize("off", [{"start_ai": False}, {"ai_url": "http://10.0.0.5:1234/v1"}])
def test_switched_off_or_remote_never_uses_the_tool(pc, chat_for, off):
    p = pc(running=True)
    page = chat_for(p, **off)
    page.wake()
    page.wait()
    assert page.ready and not p.calls


def test_shortcuts_in_the_settings(qtbot, tmp_path):
    s = Settings()
    pet = PetWindow(Skin(), s)
    links = Shortcuts(tmp_path, {"Desktop": tmp_path / "JMO.lnk"}, lambda: [sys.executable])
    startup = SimpleNamespace(is_enabled=lambda: False)
    page = SettingsPage(s, lambda: None, startup, pet=pet, shortcuts=links)
    for w in (page, pet, pet.bubble):
        qtbot.addWidget(w)
    action = page.shortcut_menu.actions()[0]
    for on in (True, False):
        action.trigger()
        assert links.made("Desktop") is on
    links.places["Desktop"].write_text("mine")
    page.shortcut_menu.aboutToShow.emit()
    assert not action.isChecked()
    action.trigger()
    assert "didn't make" in page.error.text()
    assert links.places["Desktop"].read_text() == "mine"
