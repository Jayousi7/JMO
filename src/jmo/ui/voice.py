"""Hold Space in the empty box, talk, let go. Also the line in Settings that turns this on."""

import threading

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from jmo.services import voice
from jmo.services.voice import MEGABYTES, Cancelled, VoiceError
from jmo.ui.microphone import LONGEST, Microphone
from jmo.ui.panels import button

SEND_AFTER = 3  # seconds in which misheard words can be stopped


class Voice(QObject):
    changed = Signal()  # for the line in Settings
    progress = Signal(int)  # megabytes, sent from the worker

    def __init__(self, desk, settings, save, worker, transcriber, microphone=None,
                 missing=voice.missing):
        super().__init__()
        self.desk, self.window, self.box = desk, desk.window, desk.window.quick
        self.settings, self.save, self.worker = settings, save, worker
        self.transcriber, self.missing = transcriber, missing
        self.mic = microphone or Microphone()
        self.state = ""  # listening, thinking or sending
        self.held = False  # Space is down
        self.job = 0  # results of an older job are ignored
        self.stop_download: threading.Event | None = None
        self.megabytes, self.error = 0, ""
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self._second)
        self.left = 0
        self.mic.heard.connect(self._heard)
        self.mic.full.connect(self.finish)
        self.mic.failed.connect(self._failed)
        self.progress.connect(self._progress)
        self.plain_hint = self.box.placeholderText()
        hold = self.window.hold
        self.window.hold = lambda: self.state != "" or hold()
        self.window.slid_shut.connect(self.cancel)
        self.box.installEventFilter(self)
        self._show_hint()

    @property
    def on(self) -> bool:
        return self.settings.voice and not self.missing() and self.transcriber.installed()

    def _show_hint(self) -> None:
        self.box.setPlaceholderText("Ask me, or hold Space to talk" if self.on
                                    else self.plain_hint)

    # Keys in the text box
    def eventFilter(self, _box, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.KeyPress:
            return self._pressed(event)
        if kind == QEvent.Type.KeyRelease and event.key() == Qt.Key.Key_Space and self.held:
            if not event.isAutoRepeat():
                self.held = False
                if self.state == "listening":
                    self.finish()
            return True
        if kind == QEvent.Type.ShortcutOverride and self.state:
            if event.key() == Qt.Key.Key_Escape:  # otherwise it would close the bar
                event.accept()
                return True
        elif kind == QEvent.Type.FocusOut:
            self.held = False
            if self.state in ("listening", "sending"):
                self.cancel()
        elif kind == QEvent.Type.MouseButtonPress and self.state == "sending":
            self._keep()
        return False

    def _pressed(self, event) -> bool:
        key = event.key()
        if self.held and key == Qt.Key.Key_Space:
            return True  # the key repeating itself
        if self.state and key == Qt.Key.Key_Escape:
            self._keep() if self.state == "sending" else self.cancel()
            return True
        if self.state == "listening":
            return True
        if self.state == "sending":
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._rest()  # and the box sends it
            else:
                self._keep()
        elif (not self.state and key == Qt.Key.Key_Space and not event.isAutoRepeat()
              and not event.modifiers() and not self.box.text() and self.on):
            self.held = True
            self.begin()
            return True
        return False

    # Listening
    def begin(self) -> None:
        self.state, self.left = "listening", LONGEST
        self.desk._say("Starting the microphone...")
        self._mood("listening")
        self.worker.run(self.transcriber.warm_up, lambda _: None, lambda _: None)
        self.mic.start()

    def _heard(self) -> None:
        if self.state == "listening":
            self.desk._say("Listening... let go when you're done")
            self.timer.start()

    def finish(self) -> None:
        if self.state != "listening":
            return
        self._rest()
        recording = self.mic.stop()
        self.state = "thinking"
        self.desk._say("Writing down what you said...")
        self._mood("thinking")
        job = self.job
        self.worker.run(lambda: self.transcriber.transcribe(recording),
                        lambda text: self._written(job, text),
                        lambda e: job == self.job and self._failed(
                            str(e) if isinstance(e, VoiceError) else "Voice didn't work."))

    def _written(self, job: int, text: str) -> None:
        if job != self.job:
            return
        typed = self.box.text().strip()
        self.box.setText(f"{typed} {text}".strip())
        self._rest()
        self._mood("idle")
        if typed or not self.box.hasFocus():
            self.desk._say("Press Enter to send it")
            return
        self.state, self.left = "sending", SEND_AFTER
        self._say_sending()
        self.timer.start()

    def _say_sending(self) -> None:
        self.desk._say(f"Sending in {self.left}...  Type to change it, Esc to wait")

    def _second(self) -> None:
        self.left -= 1
        if self.state == "listening":
            self.desk._say(f"Listening... {self.left} seconds left" if self.left <= 10
                           else "Listening... let go when you're done")
        elif self.left > 0:
            self._say_sending()
        else:
            self._rest()
            self.window.submitted.emit(self.box.text())

    def _failed(self, message: str) -> None:
        self.cancel()
        self.desk._say(message)

    def _keep(self) -> None:
        self._rest()
        self.desk._say("Press Enter to send it")

    def _rest(self) -> None:
        self.state = ""
        self.job += 1
        self.timer.stop()

    def cancel(self) -> None:
        """Forget the recording. Words already in the box stay there."""
        if self.state in ("listening", "thinking"):
            self._mood("idle")
            self.desk.show_status()
        elif self.state == "sending":
            self.desk._say("Press Enter to send it")
        self.mic.cancel()
        self._rest()

    def _mood(self, mood: str) -> None:
        if not self.desk.ringing:
            self.desk.pet.play(mood, None)

    def close(self) -> None:
        self.cancel()
        self.cancel_download()

    # Settings
    def turn_on(self) -> None:
        self.error = ""
        if self.transcriber.installed():
            self._set(True)
        elif self.stop_download is None:
            stop = self.stop_download = threading.Event()
            self.megabytes = 0
            self.worker.run(
                lambda: self.transcriber.download(self.progress.emit, stop.is_set),
                lambda _: self._downloaded(stop, None), lambda e: self._downloaded(stop, e))
            self.changed.emit()

    def _progress(self, megabytes: int) -> None:
        if megabytes != self.megabytes:
            self.megabytes = megabytes
            self.changed.emit()

    def _downloaded(self, stop: threading.Event, error: Exception | None) -> None:
        self.stop_download = None
        if error is None and not stop.is_set():
            self._set(True)
            return
        if error and not isinstance(error, Cancelled):
            self.error = str(error) if isinstance(error, VoiceError) else "The download failed."
        self.changed.emit()

    def cancel_download(self) -> None:
        if self.stop_download:
            self.stop_download.set()

    def turn_off(self) -> None:
        self.cancel()
        self._set(False)

    def remove(self) -> None:
        try:
            self.transcriber.remove()
        except OSError:
            self.error = "The file is in use. Try again later."
        self.changed.emit()

    def _set(self, on: bool) -> None:
        self.settings.voice = on
        self.save()
        self._show_hint()
        self.changed.emit()


class VoiceRow(QWidget):
    title = "Voice"

    def __init__(self, voice: Voice):
        super().__init__()
        self.voice = voice
        self.hint = QLabel(objectName="hint", wordWrap=True)
        self.switch = button("", self._switch)
        self.delete = button("Delete the download", voice.remove, "link")
        row = QHBoxLayout()
        row.addWidget(self.switch)
        row.addWidget(self.delete)
        row.addStretch()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(row)
        box.addWidget(self.hint)
        voice.changed.connect(self.refresh)
        self.refresh()

    def _switch(self) -> None:
        v = self.voice
        if v.stop_download:
            v.cancel_download()
        elif v.on:
            v.turn_off()
        else:
            v.turn_on()

    def refresh(self) -> None:
        v = self.voice
        reason, busy, have = v.missing(), v.stop_download, v.transcriber.installed()
        self.switch.setVisible(not reason)
        self.delete.setVisible(have and not v.on and not busy)
        if busy:
            self.switch.setText("Cancel")
            text = f"Downloading... {v.megabytes} of {MEGABYTES} MB"
        elif v.on:
            self.switch.setText("Turn off")
            text = "Hold Space in the empty box and talk. Your voice never leaves this PC."
        else:
            self.switch.setText("Turn on")
            need = "" if have else (f" This downloads {MEGABYTES} MB once from huggingface.co.")
            text = ("Talk instead of typing. Your voice never leaves this PC and is never saved."
                    + need)
            if not v.mic.present():
                text = "I can't find a microphone yet. " + text
        self.hint.setText(reason or v.error or text)

    def apply(self) -> None:
        """Nothing to do: the button works at once."""
