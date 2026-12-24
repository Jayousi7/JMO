from time import monotonic

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from jmo.agent.lmstudio_cli import Found, plain
from jmo.agent.loop import Done, Failed, TextDelta, ToolFinished, ToolStarted
from jmo.agent.providers import APPS
from jmo.ui.chat_view import ChatView
from jmo.ui.panels import Page, button

WAKING = "Waking up the chat model..."

DID = {"note_add": "note added", "note_update": "note changed", "note_delete": "note deleted",
       "task_add": "task added", "task_update": "task changed", "task_complete": "task done",
       "task_delete": "task deleted", "alarm_add": "alarm set", "alarm_delete": "alarm deleted",
       "remember": "remembered", "forget": "forgotten", "app_open": "app opened",
       "folder_open": "folder opened", "focus_start": "focus started"}


class ChatPage(Page):
    """The conversation. What the user types comes from the bar's own text box."""

    asked = Signal()  # a yes or no is needed
    launched = Signal()  # an app or folder opened, so get out of its way
    want_chats = Signal()
    grew = Signal()
    models_changed = Signal()  # or the connection to them

    def __init__(self, brain, worker, settings, save, starters=None):
        super().__init__()
        self.brain, self.worker, self.settings, self.save = brain, worker, settings, save
        self.request, self.answering, self.checking = None, False, False
        # app -> what starts it and loads a model, when the user allows it
        self.starters = starters or {}
        self.names: list[str] = []  # installed models
        self.blocked = ""  # a chosen model that another loaded one keeps out
        settings.ai_app = settings.ai_app or "lmstudio"
        self.waking, self.again, self.looked_at = False, False, float("-inf")
        self.used_at = float("-inf")
        self.log = ChatView()
        self.log.grew.connect(self.grew)
        self.status = QLabel(objectName="hint", wordWrap=True)
        self.stop_button = button("Stop", self.stop, "link")
        self.stop_button.hide()
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.stop_button)
        foot.addWidget(button("New chat", self.new, "link"))
        foot.addWidget(button("Past chats", self.want_chats.emit, "link"))
        self.question = QWidget(objectName="editor")
        ask = QVBoxLayout(self.question)
        self.question_text = QLabel(objectName="heading", wordWrap=True,
                                    textFormat=Qt.TextFormat.PlainText)
        answers = QHBoxLayout()
        answers.addStretch()
        answers.addWidget(button("No", lambda: self._answer(False)))
        answers.addWidget(button("Yes, do it", lambda: self._answer(True), "main"))
        ask.addWidget(self.question_text)
        ask.addLayout(answers)
        self.question.hide()
        self.box.addWidget(self.log, 1)
        self.box.addWidget(self.question)
        self.box.addLayout(foot)
        # Shown on the page for models, which borrows it.
        self.connection = QLabel(objectName="hint", wordWrap=True)
        brain.event.connect(self._on_event)
        brain.question.connect(self._on_question)
        self.load()

    def load(self) -> None:
        """Show the open chat."""
        self.log.clear()
        for m in self.brain.memory.recent_messages(60):
            if m.role in ("user", "assistant"):
                self.log.add("mine" if m.role == "user" else "theirs", m.content)
        self.status.setText("" if self.log.lines else "A fresh chat. What's up?")
        self.log.to_end()

    def _switch(self, change) -> bool:
        ok = self.attempt(lambda: self.brain.switch(change))
        if ok:
            self.used_at = monotonic()
            self.load()
        else:
            self.status.setText(self.error.text())
        return ok

    def new(self) -> bool:
        return self._switch(self.brain.memory.new_chat)

    def open_chat(self, id: int) -> bool:
        return self._switch(lambda: self.brain.memory.open_chat(id))

    def delete_chat(self, id: int) -> bool:
        return self._switch(lambda: self.brain.memory.delete_chat(id))

    def recent(self) -> bool:
        """Used in the last ten minutes, so opening the bar should show it again."""
        return bool(self.log.lines) and monotonic() - self.used_at < 600

    def wanted_height(self) -> int:
        question = self.question.sizeHint().height() + 8 if self.request else 0
        return min(460, max(90, self.log.content_height() + 62) + question)

    def apply_theme(self, skin) -> None:
        self.log.refit()

    # Connection
    @property
    def ready(self) -> bool:
        return bool(self.brain.client.model)

    def refresh(self) -> None:
        self.log.to_end()
        self.connect_model()

    @property
    def app_name(self) -> str:
        return APPS[self.settings.ai_app]

    @property
    def starter(self):
        return self.starters.get(self.settings.ai_app)

    def use_app(self, app: str, url: str | None = None) -> None:
        """Move to LM Studio or Ollama, or to another address. Raises ValueError if it can't."""
        if self.brain.busy:
            raise ValueError("Let me finish this answer first, or press Stop.")
        s, before = self.settings, self.settings.ai_app
        s.ai_app = app
        try:
            self.brain.client.use(app, s.chat_url if url is None else url)
        except ValueError:
            s.ai_app = before
            raise
        if url is not None:
            s.chat_url = url
        self.save()
        self.names, self.blocked = [], ""
        self.wake()

    def wake(self, swap: bool = False) -> None:
        """Connect, and first start the app or load a model if that is needed.

        Only for JMO's own start and things the user does: a failure is not tried again.
        """
        self.connect_model(wake=True, swap=swap)

    def connect_model(self, wake: bool = False, swap: bool = False, fresh: bool = False) -> None:
        if self.checking:
            self.again = self.again or wake
            return
        if self.brain.busy:
            return
        s = self.settings
        client, app, url, chosen = self.brain.client, s.ai_app, s.chat_url, s.chat_model
        starter = self.starter if s.start_ai or swap else None
        if starter and starter.can_start(url):
            if not (wake or fresh) and self.ready and monotonic() - self.looked_at < 60:
                return
            job = lambda: starter.look(client, url, chosen, wake, swap)
        else:
            wake = False
            job = lambda: plain(client.list_models(), chosen)
        self.checking, self.waking = True, wake
        self.connection.setText(WAKING if wake else f"Looking for {self.app_name}...")
        if wake:
            self.status.setText(WAKING)
        self.models_changed.emit()
        place = (app, url)
        self.worker.run(job, lambda found: self._looked(found, place),
                        lambda error: self._not_found(error, place))

    def _moved(self, place: tuple[str, str]) -> bool:
        """The user picked another app or address meanwhile, so this answer is about the old one."""
        if place == (self.settings.ai_app, self.settings.chat_url):
            return False
        self.again = True
        self._woken()
        return True

    def _looked(self, found: Found, place: tuple[str, str]) -> None:
        if self._moved(place):
            return
        if self.brain.busy:  # an answer is on its way, so leave its model alone
            self.connection.setText(f"Connected to {self.app_name}.")
            self._woken()
            return
        if not found.names:
            self._not_found(None, place)
            return
        self.looked_at = monotonic()
        self.names, self.blocked = found.names, found.blocked
        self.brain.client.model = found.model
        self.connection.setText(found.note or f"Connected to {self.app_name}.")
        self._woken("" if found.model else found.note)
        if found.ask:
            self.status.setText("Choose a chat model in Settings.")
            self.reacted.emit("listening", "Which chat model should I use? Choose one in Settings.")

    def _woken(self, trouble: str = "") -> None:
        self.checking = self.waking = False
        if self.status.text() == WAKING:
            self.status.setText(trouble)
        self.models_changed.emit()
        if self.again:
            self.again = False
            self.wake()

    def _not_found(self, error: Exception | None, place: tuple[str, str]) -> None:
        if self._moved(place):
            return
        self.names, self.blocked = [], ""
        self.brain.client.model = ""
        if error:
            text = f"{error} Is {self.app_name} installed and running?"
        else:
            text = f"{self.app_name} has no chat model yet. Install one below."
        self.connection.setText(text)
        self._woken(str(error or f"{self.app_name} has no chat model yet. Get one in Settings."))

    def choose(self, name: str, swap: bool = False) -> None:
        """Use this model. With swap, LM Studio first unloads the one that is loaded."""
        self.settings.chat_model = name
        self.save()
        self.wake(swap)

    # Conversation
    def send(self, text: str) -> bool:
        if not self.attempt(lambda: self.brain.ask(text)):
            self.status.setText(self.error.text())
            return False
        self.log.add("mine", text)
        self.log.to_end()
        self.used_at = monotonic()
        self.answering = False
        self.stop_button.show()
        self.status.setText("Thinking...")
        self.reacted.emit("thinking", "")
        return True

    def note(self, text: str) -> bool:
        """Show something from the robot itself. It is not saved, so the model never sees it."""
        if self.brain.busy:
            return False  # it would end up in the middle of the answer
        self.log.add("theirs", text)
        return True

    def stop(self) -> None:
        self._answer(False)
        self.brain.stop()

    def _on_question(self, request) -> None:
        self.request = request
        self.question_text.setText(request.payload)
        self.question.show()
        self.grew.emit()
        self.asked.emit()
        self.reacted.emit("listening", "I need a yes or no up here.")

    def _answer(self, yes: bool) -> None:
        self.question.hide()
        self.grew.emit()
        if self.request:
            self.request.reply(yes)
            self.request = None

    def _on_event(self, event) -> None:
        if isinstance(event, TextDelta):
            if not self.answering:
                self.answering = True
                self.log.add("theirs", event.text.lstrip())
            else:
                self.log.extend(event.text)
        elif isinstance(event, ToolStarted):
            self.status.setText(f"Working: {event.name.replace('_', ' ')}...")
        elif isinstance(event, ToolFinished):
            # Looking things up is not worth a line; changes and failures are.
            name = event.name.replace("_", " ")
            if not event.ok:
                if event.error:
                    self.log.add("hint", f"✗ {name}: {event.error}")
            elif not name.endswith(("list", "find", "recall")):
                self.log.add("hint", f"✓ {DID.get(event.name, name)}")
            self.answering = False
            if event.ok and event.name in ("app_open", "folder_open"):
                self.launched.emit()
        elif isinstance(event, Done | Failed):
            self._answer(False)
            self.stop_button.hide()
            self.used_at = monotonic()
            if isinstance(event, Failed):
                self.brain.client.model = ""  # look for the app again before the next message
                self.wake()
                self.status.setText(event.message)
                self.reacted.emit("oops", "Something jammed. Details are in the chat.")
            else:
                self.status.setText("Stopped." if event.cancelled else "")
                short = " ".join(event.text.split())
                short = short if len(short) <= 160 else short[:159] + "…"
                self.reacted.emit("idle" if event.cancelled else "happy",
                                  "" if event.cancelled or self.isVisible() else short)
