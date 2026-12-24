"""Choosing between LM Studio and Ollama, and installing models, against a fake server for each."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from jmo.agent.lmstudio_cli import LMStudioError
from jmo.agent.lmstudio_client import LMStudioClient
from jmo.agent.ollama_app import Ollama
from jmo.agent.ollama_client import OllamaCancelled, OllamaClient, OllamaError
from jmo.agent.providers import OFFERS, AIClient
from jmo.settings import Settings
from jmo.ui.panels.chat import ChatPage
from jmo.ui.panels.models import ModelsPage
from jmo.ui.worker import Worker


class Handler(BaseHTTPRequestHandler):
    """Both apps at once: they use different paths."""

    def log_message(self, *_):
        pass

    def send(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        s = self.server
        if self.path == "/v1/models":
            self.send({"data": [{"id": n} for n in s.lmstudio]})
        elif self.path == "/api/tags":
            self.send({"models": [{"name": n} for n in s.ollama]
                       + [{"name": "far", "remote_host": "https://ollama.com"}]})
        elif self.path == "/api/v1/models/download/status/job1":
            step = s.steps.pop(0)
            if step == "broken":
                self.send({"error": "busy"}, 500)
                return
            if step["status"] == "completed":
                s.lmstudio.append(s.wanted)
            self.send({"job_id": "job1", **step})
        else:
            self.send({"error": "nothing here"}, 404)

    def do_POST(self):
        s = self.server
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        s.wanted = asked["model"]
        if self.path == "/api/show":
            self.send({"capabilities": s.able.get(asked["model"], ["completion", "tools"])})
        elif self.path == "/api/v1/models/download":
            self.send(s.first, s.status)
        elif self.path == "/api/pull":
            self.send_response(200)
            self.end_headers()
            for step in s.steps:
                if step == "wait":
                    s.release.wait(5)
                    return
                if step.get("status") == "success":
                    s.ollama.append(s.wanted)
                self.wfile.write(json.dumps(step).encode() + b"\n")
                self.wfile.flush()


@pytest.fixture
def server():
    s = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    s.daemon_threads = True
    s.handle_error = lambda *_: None
    s.lmstudio, s.ollama, s.able, s.steps = [], [], {}, []
    s.first, s.status, s.release = {"status": "downloading", "job_id": "job1"}, 200, threading.Event()
    s.url = f"http://127.0.0.1:{s.server_port}"
    threading.Thread(target=lambda: s.serve_forever(poll_interval=0.02), daemon=True).start()
    yield s
    s.release.set()
    s.shutdown()
    s.server_close()


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(LMStudioClient, "poll_seconds", 0.01)


def get(client, name="m", cancel=None):
    seen = []
    client.install(name, lambda done, total: seen.append((done, total)),
                   cancel or threading.Event())
    return seen


PULL = [{"status": "pulling manifest"},
        {"status": "pulling a", "digest": "a", "total": 90},
        {"status": "pulling a", "digest": "a", "total": 90, "completed": 90},
        {"status": "pulling b", "digest": "b", "total": 10, "completed": 5},
        {"status": "success"}]


def test_ollama_lists_only_local_models_that_can_use_tools(server):
    server.ollama = ["good:1b", "plain:1b", "big:cloud", "big:120b-cloud", "old-embed"]
    server.able = {"plain:1b": ["completion"], "old-embed": None}
    assert OllamaClient(server.url).list_models() == ["good:1b"]


def test_ollama_install(server):
    server.steps = PULL
    assert get(OllamaClient(server.url)) == [(0, 90), (90, 90), (95, 100)]
    server.steps = [{"error": "pull model manifest: file does not exist"}]
    with pytest.raises(OllamaError, match="does not exist"):
        get(OllamaClient(server.url))
    server.steps = PULL[:-1]
    with pytest.raises(OllamaError, match="before the model was complete"):
        get(OllamaClient(server.url))
    with pytest.raises(OllamaError, match="not on your computer"):
        get(OllamaClient(server.url), "big:cloud")


def test_ollama_install_can_be_stopped(server):
    server.steps, cancel = [*PULL[:2], "wait"], threading.Event()
    threading.Timer(0.2, cancel.set).start()
    with pytest.raises(OllamaCancelled):
        get(OllamaClient(server.url), cancel=cancel)


@pytest.mark.parametrize("path", ["", "/v1", "/v1/"])
def test_lm_studio_install(server, path):
    server.steps = [{"status": "downloading", "downloaded_bytes": 5, "total_size_bytes": 10},
                    "broken", {"status": "completed"}]
    assert get(LMStudioClient(server.url + path)) == [(0, 0), (5, 10), (5, 10)]  # one failed look
    server.first = {"status": "already_downloaded"}
    assert get(LMStudioClient(server.url)) == []


def test_lm_studio_install_troubles(server):
    client = LMStudioClient(server.url)
    server.steps = [{"status": "failed"}]
    with pytest.raises(OllamaError, match="couldn't download"):
        get(client)
    server.steps = ["broken"] * 10
    with pytest.raises(OllamaError, match="busy"):
        get(client)
    server.first, server.status = {"error": "Unexpected endpoint"}, 404
    with pytest.raises(OllamaError, match="Update it"):
        get(client)
    server.first = {"error": {"message": "Model not found"}}
    with pytest.raises(OllamaError, match="not found"):
        get(client)


def test_offers_are_complete():
    for app in ("lmstudio", "ollama"):
        names = [o.names[app] for o in OFFERS]
        assert len(set(names)) == len(names) and all(o.gigabytes[app] > 0 for o in OFFERS)


def test_starting_ollama():
    up, ran = [], []

    def run(program, address):
        ran.append(address)
        up.append(address)

    app = Ollama(lambda: Path("ollama"), run, lambda a: a in up, patience=0)
    client = SimpleNamespace(list_models=lambda: ["a", "b"])
    assert not app.can_start("http://10.0.0.5:11434") and app.can_start("localhost")
    assert app.look(client, "localhost", "b", wake=False).model == "b" and not ran
    found = app.look(client, "localhost", "", wake=True)
    assert ran == [("localhost", 11434)] and found.ask and not found.model
    app.start("localhost")
    assert len(ran) == 1
    never = Ollama(lambda: Path("ollama"), lambda *_: None, lambda a: False, patience=0)
    with pytest.raises(LMStudioError, match="didn't start"):
        never.start("localhost")
    assert not Ollama(lambda: None).can_start("localhost")


def test_settings_keep_each_apps_choice(tmp_path):
    s = Settings(ai_app="ollama")
    s.chat_model = "x"
    s.ai_app = "lmstudio"
    s.chat_model, s.chat_url = "y", "http://pc:1"
    s.save(tmp_path / "s.json")
    s = Settings.load(tmp_path / "s.json")
    assert (s.ollama_model, s.ai_model, s.ai_url, s.chat_model) == ("x", "y", "http://pc:1", "y")
    (tmp_path / "s.json").write_text('{"ai_app": "other", "ai_model": "kept"}')
    s = Settings.load(tmp_path / "s.json")
    assert s.ai_app == "" and s.ai_model == "kept"


class FakeBrain(QObject):
    event, question = Signal(object), Signal(object)

    def __init__(self, client):
        super().__init__()
        self.client, self.busy = client, False
        self.memory = SimpleNamespace(recent_messages=lambda n: [])


@pytest.fixture
def page(server, qtbot):
    workers = [Worker(), Worker()]
    s = Settings(ai_app="lmstudio", ai_url=server.url + "/v1", ollama_url=server.url)
    chat = ChatPage(FakeBrain(AIClient("lmstudio", s.ai_url)), workers[0], s, lambda: None)
    out = ModelsPage(chat, s, lambda: None, workers[1])
    qtbot.addWidget(chat)
    qtbot.addWidget(out)
    out.wait = lambda: qtbot.waitUntil(lambda: not chat.checking and not out.installing)
    yield out
    for w in workers:
        w.close()


def pick(page, app):
    page.app_box.setCurrentIndex(page.app_box.findData(app))
    page.app_box.activated.emit(page.app_box.currentIndex())


def test_switching_between_the_apps(page, server):
    server.lmstudio, server.ollama = ["lm/a", "lm/b"], ["ol:1", "ol:2"]
    page.refresh()
    page.wait()
    assert page.buttons["lm/a"].text() == "In use" and "ol:1" not in page.buttons
    page.buttons["lm/b"].click()
    page.wait()
    assert page.chat.brain.client.model == "lm/b" and page.buttons["lm/b"].text() == "In use"
    pick(page, "ollama")
    page.wait()
    assert isinstance(page.chat.brain.client.now, OllamaClient)
    assert page.chat.names == ["ol:1", "ol:2"] and "Ollama" in page.chat.connection.text()
    pick(page, "lmstudio")
    page.wait()
    assert page.chat.brain.client.model == "lm/b"  # remembered


def test_an_old_answer_does_not_show_up_after_switching(page, server):
    server.lmstudio, server.ollama = ["lm/a"], ["ol:1"]
    page.refresh()
    pick(page, "ollama")  # before the first answer
    page.wait()
    assert page.chat.names == ["ol:1"] and page.chat.brain.client.model == "ol:1"


def test_no_switching_during_an_answer_and_bad_addresses(page):
    page.chat.brain.busy = True
    pick(page, "ollama")
    assert "finish" in page.error.text() and page.app_box.currentData() == "lmstudio"
    page.chat.brain.busy, before = False, page.settings.ai_url
    page.address.setText("ftp://nope")
    page._set_address()
    assert "valid" in page.error.text() and page.settings.ai_url == before


@pytest.mark.parametrize("app", ["lmstudio", "ollama"])
def test_installing_from_the_list(page, server, app):
    pick(page, app)
    page.wait()
    assert "no chat model yet" in page.chat.connection.text()
    server.steps = PULL if app == "ollama" else [{"status": "completed"}]
    name = OFFERS[1].names[app]
    page.buttons[name].click()
    assert not page.buttons[OFFERS[2].names[app]].isEnabled()  # one at a time
    page.wait()
    assert page.chat.brain.client.model == name and page.buttons[name].text() == "In use"
    assert "is installed" in page.download.text()


def test_an_install_leaves_the_model_in_use_alone(page, server):
    server.lmstudio, server.steps = ["lm/a"], [{"status": "completed"}]
    page.refresh()
    page.wait()
    page.other.setText(" lm/new ")
    page._install_other()
    page.wait()
    assert page.chat.brain.client.model == "lm/a" and page.buttons["lm/new"].text() == "Use"


def test_stopping_and_failing(page, server, qtbot):
    pick(page, "ollama")
    page.wait()
    server.steps = [*PULL[:2], "wait"]
    page.install("m")
    qtbot.waitUntil(lambda: "0% of" in page.download.text())
    page.cancel_install()
    page.wait()
    assert "Stopped" in page.download.text()
    server.steps = [{"error": "no such model"}]
    page.install("m")
    page.wait()
    assert "no such model" in page.download.text() and not page.chat.ready
