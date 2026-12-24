from datetime import datetime
from types import SimpleNamespace

import pytest

from jmo.agent.loop import ToolFinished
from jmo.agent.ollama_client import ChatChunk, OllamaNotRunning, ToolCall
from jmo.db import connect
from jmo.services.alarms import AlarmsService
from jmo.services.focus import FocusService
from jmo.services.memory import MemoryService
from jmo.services.notes import NotesService
from jmo.services.tasks import TasksService
from jmo.settings import Settings
from jmo.ui.brain import Brain
from jmo.ui.panels import ID
from jmo.ui.panels.chat import ChatPage
from jmo.ui.panels.chats import ChatsPage
from jmo.ui.panels.memory import MemoryPage
from jmo.ui.panels.settings import SettingsPage
from jmo.ui.worker import Worker


class FakeClient:
    model = ""

    def __init__(self):
        self.script, self.down, self.url = [], False, ""

    def list_models(self):
        if self.down:
            raise OllamaNotRunning("LM Studio's server isn't answering.")
        return ["alpha", "beta"]

    def configure(self, url):
        if "bad" in url:
            raise ValueError("That is not a valid address")
        self.url = url

    def chat(self, messages, tools=None, cancel=None):
        reply = self.script.pop(0) if self.script else "ok"
        if reply == "wait":
            cancel.wait(5)
        elif isinstance(reply, str):
            yield ChatChunk(text=reply)
        else:
            yield ChatChunk(tool_calls=(reply,))
        yield ChatChunk(done=True)


@pytest.fixture
def world(qtbot):
    conn = connect(":memory:")
    now = lambda: datetime.now().astimezone()
    core = [S(conn, now) for S in (NotesService, TasksService, AlarmsService, FocusService,
                                   MemoryService)]
    client, worker, settings, saves = FakeClient(), Worker(), Settings(name="Pip"), []
    brain = Brain(client, *core, now, lambda: settings.name)
    yield SimpleNamespace(notes=core[0], memory=core[4], client=client, worker=worker,
                          settings=settings, saves=saves, brain=brain,
                          save=lambda: saves.append(1))
    brain.close()
    worker.close()


@pytest.fixture
def chat(world, qtbot):
    page = ChatPage(world.brain, world.worker, world.settings, world.save)
    qtbot.addWidget(page)
    page.refresh()
    qtbot.waitUntil(lambda: world.client.model == "alpha")
    return page


def say(page, text):
    return page.send(text)


def test_chat_uses_tools_and_saves_history(world, chat, qtbot):
    world.client.script = [ToolCall("note_add", {"text": "buy tape"}), "Filed it!"]
    say(chat, "note: buy tape")
    qtbot.waitUntil(lambda: not world.brain.busy)
    assert world.notes.list()[0].text == "buy tape"
    log = chat.log.toPlainText()
    assert "note: buy tape" in log and "✓ note added" in log and "Filed it!" in log
    assert [m.role for m in world.memory.recent_messages()] == ["user", "assistant"]


@pytest.mark.parametrize("yes", [True, False])
def test_delete_asks_first(world, chat, qtbot, yes):
    note = world.notes.add("keep me?")
    world.client.script = [ToolCall("note_delete", {"id": note.id}), "Okay."]
    say(chat, "delete that note")
    qtbot.waitUntil(lambda: chat.request is not None)
    assert not chat.question.isHidden() and len(world.notes.list()) == 1
    chat._answer(yes)
    qtbot.waitUntil(lambda: not world.brain.busy)
    assert len(world.notes.list()) == (0 if yes else 1) and chat.question.isHidden()


def test_stop_and_server_down(world, chat, qtbot):
    world.client.script = ["wait"]
    say(chat, "hello")
    assert not say(chat, "again") and "still working" in chat.status.text()
    chat.stop()
    qtbot.waitUntil(lambda: not world.brain.busy)
    assert chat.status.text() == "Stopped." and chat.stop_button.isHidden()
    world.client.down = True
    chat.refresh()
    qtbot.waitUntil(lambda: "LM Studio" in chat.connection.text() and not chat.checking)
    assert chat.models.count() == 0


def test_model_choice_is_saved(world, chat):
    chat._choose("beta")
    assert world.settings.ai_model == world.client.model == "beta" and world.saves


def test_memory_page(world, qtbot):
    page = MemoryPage(world.memory)
    qtbot.addWidget(page)
    page.text.setText("Likes green tea")
    page.save()
    page.edit(world.memory.list()[0].id)
    page.text.setText("Likes black tea")
    page.save()
    assert [f.text for f in world.memory.list()] == ["Likes black tea"]
    page.edit(world.memory.list()[0].id)
    page.delete()
    page.leave()
    assert page.items.count() == 0 and world.memory.list() == []


def test_settings_page(world, qtbot):
    state = SimpleNamespace(on=False)
    startup = SimpleNamespace(is_enabled=lambda: state.on,
                              set_enabled=lambda on: setattr(state, "on", on))
    page = SettingsPage(world.settings, world.save, world.client, startup)
    qtbot.addWidget(page)
    page.water.setValue(0)
    page.briefing.setChecked(False)
    page.autostart.setChecked(True)
    page.ai_url.setText("bad")
    page.save()
    assert page.error.text() and not state.on and world.settings.water_minutes == 60
    page.ai_url.setText("127.0.0.1:5555")
    page.save()
    assert state.on and world.settings.water_minutes == 0 and not world.settings.briefing
    assert world.client.url == world.settings.ai_url == "127.0.0.1:5555"



def test_chat_follows_new_text_until_the_user_scrolls_up(world, chat, qtbot):
    chat.resize(500, 200)
    chat.show()
    bar = chat.log.verticalScrollBar()
    for i in range(12):
        chat.log.add("theirs", f"line {i} " * 20)
    qtbot.waitUntil(lambda: bar.maximum() > 0 and bar.value() == bar.maximum())
    chat.resize(500, 120)  # the window unfolding must not stop it either
    chat.log.extend("more words " * 60)
    qtbot.waitUntil(lambda: bar.value() == bar.maximum())
    bar.setValue(0)
    chat.log.add("theirs", "new")
    qtbot.wait(50)
    assert bar.value() == 0
    chat.send("hello")
    qtbot.waitUntil(lambda: bar.value() == bar.maximum())


def test_earlier_chats_can_be_reopened(world, chat, qtbot):
    say(chat, "tell me about tea")
    qtbot.waitUntil(lambda: not world.brain.busy)
    assert chat.new() and chat.log.lines == [] and world.memory.recent_messages() == []
    say(chat, "and coffee")
    assert not chat.new() and "finish" in chat.status.text()  # not while answering
    qtbot.waitUntil(lambda: not world.brain.busy)
    page = ChatsPage(world.memory, lambda: datetime.now().astimezone())
    qtbot.addWidget(page)
    page.refresh()
    assert page.items.count() == 2 and "this chat" in page.items.item(0).text()
    page.search.setText("tea")
    assert page.items.count() == 1
    assert chat.open_chat(page.items.item(0).data(ID))
    assert "tell me about tea" in chat.log.toPlainText() and "coffee" not in chat.log.toPlainText()
    assert chat.delete_chat(world.memory.chat) and chat.log.lines == []
    assert [c.title for c in world.memory.chats()] == ["and coffee"]


def test_bar_leaves_when_an_app_opens(world, chat, qtbot):
    with qtbot.waitSignal(chat.launched):
        chat._on_event(ToolFinished("app_open", True, data={}))
