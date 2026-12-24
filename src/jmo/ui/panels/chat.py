from time import monotonic

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from jmo.agent.loop import Done, Failed, TextDelta, ToolFinished, ToolStarted
from jmo.ui.chat_view import ChatView
from jmo.ui.panels import Page, button

HELP = "To chat, open LM Studio, download a model that supports tools and start its server."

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

    def __init__(self, brain, worker, settings, save):
        super().__init__()
        self.brain, self.worker, self.settings, self.save = brain, worker, settings, save
        self.request, self.answering, self.checking = None, False, False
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
        # Shown in Settings, which borrows these two.
        self.models = QComboBox()
        self.models.textActivated.connect(self._choose)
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

    def connect_model(self) -> None:
        if self.checking or self.brain.busy:
            return
        self.checking = True
        self.connection.setText("Looking for LM Studio...")
        self.worker.run(self.brain.client.list_models, self._found, self._not_found)

    def _found(self, names: list[str]) -> None:
        self.checking = False
        if not names:
            self._not_found(None)
            return
        chosen = self.settings.ai_model if self.settings.ai_model in names else names[0]
        self.models.clear()
        self.models.addItems(names)
        self.models.setCurrentText(chosen)
        self.brain.client.model = chosen
        self.connection.setText("Connected to LM Studio.")

    def _not_found(self, error: Exception | None) -> None:
        self.checking = False
        self.models.clear()
        self.brain.client.model = ""
        self.connection.setText(f"{error or 'LM Studio has no chat model yet.'} {HELP}")

    def _choose(self, name: str) -> None:
        self.settings.ai_model = self.brain.client.model = name
        self.save()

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
                self.status.setText(event.message)
                self.brain.client.model = ""  # look for LM Studio again before the next message
                self.connect_model()
                self.reacted.emit("oops", "Something jammed. Details are in the chat.")
            else:
                self.status.setText("Stopped." if event.cancelled else "")
                short = " ".join(event.text.split())
                short = short if len(short) <= 160 else short[:159] + "…"
                self.reacted.emit("idle" if event.cancelled else "happy",
                                  "" if event.cancelled or self.isVisible() else short)
