import hashlib
import io
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QFocusEvent, QKeyEvent
from PySide6.QtWidgets import QApplication
from test_desk import desk  # noqa: F401 - a fixture

from jmo.services import voice as service
from jmo.services.voice import Recording, Transcriber, VoiceError, tidy
from jmo.settings import Settings
from jmo.ui import microphone
from jmo.ui.voice import Voice, VoiceRow
from jmo.ui.worker import Worker

TALK = Recording(b"\1\0" * 16000, 16000, 1, "i16")


class FakeMic(QObject):
    heard, full, failed = Signal(), Signal(), Signal(str)
    problem, on, there = "", False, True

    def present(self):
        return self.there

    def start(self):
        if self.problem:
            self.failed.emit(self.problem)
        else:
            self.on = True
            self.heard.emit()

    def stop(self):
        self.on = False
        return TALK

    def cancel(self):
        self.on = False


class FakeTranscriber:
    def __init__(self):
        self.have, self.says, self.broken = True, "remind me at 7:30 to swim", False

    def installed(self):
        return self.have

    def remove(self):
        self.have = False

    def warm_up(self): ...

    def transcribe(self, recording):
        if isinstance(self.says, Exception):
            raise self.says
        return self.says

    def download(self, progress, cancelled):
        progress(12)
        while self.broken == "slow" and not cancelled():
            pass
        if cancelled():
            raise service.Cancelled
        if self.broken:
            raise VoiceError("The download failed: no network")
        self.have = True


@pytest.fixture
def talk(desk, qtbot):  # noqa: F811
    worker, saves, sent = Worker(), [], []
    v = Voice(desk, Settings(voice=True), lambda: saves.append(1), worker, FakeTranscriber(),
              FakeMic(), missing=lambda: "")
    v.saves, v.sent, v.bar = saves, sent, desk.window
    desk.window.submitted.disconnect(desk.submit)
    desk.window.submitted.connect(sent.append)
    desk.window._pointer_inside = lambda: False
    desk.window.call()
    qtbot.waitUntil(v.box.hasFocus)
    yield v
    v.close()
    worker.close()


def key(v, down, code=Qt.Key.Key_Space, repeat=False):
    kind = QEvent.Type.KeyPress if down else QEvent.Type.KeyRelease
    text = " " if code == Qt.Key.Key_Space else ""
    QApplication.sendEvent(v.box, QKeyEvent(kind, code, Qt.KeyboardModifier.NoModifier, text,
                                            repeat))


def say(v, qtbot):
    key(v, True)
    key(v, False)
    qtbot.waitUntil(lambda: v.state != "thinking")


def test_hold_space_talk_let_go(talk, qtbot):
    key(talk, True)
    key(talk, True, repeat=True)
    key(talk, False, repeat=True)  # X11 repeats releases too
    assert talk.mic.on and talk.state == "listening" and talk.box.text() == ""
    assert talk.desk.pet.behavior.state == "listening"
    assert "Listening" in talk.bar.status.text() and talk.bar.in_use()
    key(talk, False)
    assert not talk.mic.on
    qtbot.waitUntil(lambda: talk.state == "sending")
    assert talk.box.text() == "remind me at 7:30 to swim" and not talk.sent
    assert "Sending in 3" in talk.bar.status.text()
    for _ in range(3):
        talk._second()
    assert talk.sent == ["remind me at 7:30 to swim"] and talk.state == ""


def test_misheard_words_can_be_stopped_or_changed(talk, qtbot):
    say(talk, qtbot)
    qtbot.keyClick(talk.box, Qt.Key.Key_Escape)
    assert talk.state == "" and talk.bar.opened and talk.box.text() and not talk.timer.isActive()
    talk.box.clear()
    say(talk, qtbot)
    qtbot.keyClick(talk.box, Qt.Key.Key_Backspace)
    assert talk.state == "" and talk.box.text().endswith("swi")
    talk.box.clear()
    say(talk, qtbot)
    qtbot.keyClick(talk.box, Qt.Key.Key_Return)
    assert talk.sent == ["remind me at 7:30 to swim"] and not talk.timer.isActive()


def test_leaving_the_box_drops_the_recording(talk, qtbot):
    key(talk, True)
    QApplication.sendEvent(talk.box, QFocusEvent(QEvent.Type.FocusOut))
    assert not talk.mic.on and talk.state == ""
    key(talk, True)
    qtbot.keyClick(talk.box, Qt.Key.Key_Escape)
    assert not talk.mic.on and talk.state == "" and talk.bar.opened
    key(talk, True, repeat=True)
    key(talk, False)
    key(talk, True)
    key(talk, False)
    talk.cancel()  # while it is being written down
    qtbot.wait(100)
    assert talk.box.text() == "" and talk.state == ""


def test_space_types_a_space_when_voice_is_off_or_the_box_has_text(talk, qtbot):
    talk.box.setText("a")
    qtbot.keyClicks(talk.box, " b")
    assert talk.box.text() == "a b" and not talk.mic.on
    talk.turn_off()
    talk.box.clear()
    qtbot.keyClicks(talk.box, " ")
    assert talk.box.text() == " " and "Space" not in talk.box.placeholderText()


def test_problems_are_explained(talk, qtbot):
    talk.mic.problem = "I can't find a microphone."
    key(talk, True)
    key(talk, False)
    assert talk.state == "" and "microphone" in talk.bar.status.text()
    talk.mic.problem = ""
    for error, words in ((VoiceError("That was too short."), "too short"),
                         (RuntimeError("secret words"), "Voice didn't work")):
        talk.transcriber.says = error
        say(talk, qtbot)
        assert words in talk.bar.status.text() and talk.box.text() == "" and not talk.sent


def test_a_minute_is_the_limit(talk, qtbot):
    key(talk, True)
    talk.mic.full.emit()
    assert not talk.mic.on
    key(talk, True, repeat=True)  # still holding the key
    qtbot.waitUntil(lambda: talk.state == "sending")
    key(talk, True, repeat=True)
    key(talk, False)
    assert talk.state == "sending" and talk.box.text() == talk.transcriber.says


def test_turning_voice_on_downloads_first(talk, qtbot):
    row = VoiceRow(talk)
    qtbot.addWidget(row)
    row.switch.click()
    row.delete.click()
    assert not talk.on and not talk.transcriber.have
    talk.mic.there = False
    row.refresh()
    assert "find a microphone" in row.hint.text() and row.switch.isVisibleTo(row)
    assert "60 MB" in row.hint.text() and "never leaves" in row.hint.text()
    talk.transcriber.broken = "slow"
    row.switch.click()
    qtbot.waitUntil(lambda: "12 of 60" in row.hint.text())
    row.switch.click()
    qtbot.waitUntil(lambda: talk.stop_download is None)
    assert not talk.on and row.switch.text() == "Turn on"
    talk.transcriber.broken = True
    row.switch.click()
    qtbot.waitUntil(lambda: "no network" in row.hint.text())
    talk.transcriber.broken = False
    row.switch.click()
    qtbot.waitUntil(lambda: talk.on)
    assert talk.settings.voice and row.switch.text() == "Turn off" and talk.saves


def test_without_the_extra_the_row_only_explains(talk, qtbot):
    talk.missing = lambda: "Voice is an optional extra."
    row = VoiceRow(talk)
    qtbot.addWidget(row)
    assert row.switch.isHidden() and "optional" in row.hint.text() and not talk.on


# The download
@pytest.fixture
def model(tmp_path, monkeypatch):
    good = b"model" * 1000
    monkeypatch.setattr(service, "SIZE", len(good))
    monkeypatch.setattr(service, "SHA256", hashlib.sha256(good).hexdigest())
    return SimpleNamespace(good=good, t=Transcriber(tmp_path, lambda url: io.BytesIO(good)))


def test_download_is_checked(model):
    t, seen = model.t, []
    t.download(seen.append, lambda: False)
    assert t.installed() and seen and t.path.read_bytes() == model.good
    t.remove()
    t.remove()
    for bad in (model.good[:-1], model.good + b"x", b"y" * len(model.good)):
        t.fetch = lambda url, bad=bad: io.BytesIO(bad)
        with pytest.raises(VoiceError, match="damaged"):
            t.download(seen.append, lambda: False)
    with pytest.raises(service.Cancelled):
        t.download(seen.append, lambda: True)

    def offline(url):
        raise OSError("no network")

    t.fetch = offline
    with pytest.raises(VoiceError, match="no network"):
        t.download(seen.append, lambda: False)
    assert not t.installed() and not list(t.path.parent.iterdir())


def test_download_address_is_pinned_and_stays_https():
    assert service.URL.startswith("https://huggingface.co/") and service.REVISION in service.URL
    with pytest.raises(VoiceError, match="unsafe"):
        service._HttpsOnly().redirect_request(None, None, 302, "", {}, "http://example.com/x")


# The words
def test_tidy():
    for heard, wanted in {
        "Set an alarm for 730 tomorrow morning.": "Set an alarm for 7:30 tomorrow morning",
        "Set an alarm for 6.15 on weekdays.": "Set an alarm for 6:15 on weekdays",
        "What's left today?": "What's left today?",
        "Wake me up at 5 p.m.": "Wake me up at 5 pm",
        "Focus for 125 minutes": "Focus for 125 minutes",
        "Set an alarm for 100 minutes.": "Set an alarm for 100 minutes",
        "Meet Ana at 990 Main": "Meet Ana at 990 Main",
        " [BLANK_AUDIO] (music) ": "", "/settings": "settings", "Stop!": "Stop",
    }.items():
        assert tidy(heard) == wanted


def test_too_short_is_refused_before_loading_anything(tmp_path):
    with pytest.raises(VoiceError, match="too short"):
        Transcriber(tmp_path).transcribe(Recording(b"\0" * 400, 16000, 1, "i16"))


def test_sound_is_converted_and_silence_noticed(tmp_path):
    np = pytest.importorskip("numpy")
    t = np.arange(48000) / 48000
    tone = np.sin(2 * np.pi * 440 * t) * 0.5
    stereo = np.repeat((tone * 2**31).astype(np.int32), 2).tobytes()
    out = service.to_mono(Recording(stereo + b"\1", 48000, 2, "i32"))
    assert out.size == 16000 and abs(service.loudest(out) - 0.354) < 0.01
    bytes8 = ((tone + 1) * 127).astype(np.uint8).tobytes()
    assert service.loudest(service.to_mono(Recording(bytes8, 48000, 1, "u8"))) > 0.3
    with pytest.raises(VoiceError, match="didn't hear"):
        Transcriber(tmp_path).transcribe(Recording(bytes(32000), 16000, 1, "i16"))
    long = np.tile(out, 60)
    long[24 * 16000:24 * 16000 + 4000] = 0
    parts = service.pieces(long)
    assert sum(p.size for p in parts) == long.size and max(p.size for p in parts) <= 29 * 16000
    assert 24 * 16000 <= parts[0].size <= 24 * 16000 + 4000


def test_real_model_if_present():
    """Runs only where the extra and .venv-voice/ (made by hand) exist."""
    pytest.importorskip("pywhispercpp")
    root = Path(__file__).resolve().parents[1] / ".venv-voice"
    sound = root / "audio/v0_04.wav"
    if not sound.exists():
        pytest.skip("no test audio")
    t = Transcriber(root)
    t.path = root / "model" / service.FILE
    with wave.open(str(sound)) as w:
        recording = Recording(w.readframes(w.getnframes()), 16000, 1, "i16")
    assert t.transcribe(recording) == "Set an alarm for 7:30 tomorrow morning"


# The microphone, with a fake sound source: tests never record
class FakeStream(QObject):
    readyRead = Signal()
    waiting = b""

    def readAll(self):
        out, self.waiting = self.waiting, b""
        return SimpleNamespace(data=lambda: out)


class FakeSource(QObject):
    def __init__(self, stream, error=0):
        super().__init__()
        self.stream, self.code, self.stopped = stream, error, False

    def start(self):
        return self.stream

    def error(self):
        return SimpleNamespace(value=self.code)

    def stop(self):
        self.stopped = True


def test_microphone_keeps_sound_in_memory_up_to_the_limit(qtbot, monkeypatch):
    monkeypatch.setattr(microphone, "LONGEST", 1)
    mic, stream, events = microphone.Microphone(), FakeStream(), []
    mic.heard.connect(lambda: events.append("heard"))
    mic.full.connect(lambda: events.append("full"))
    source = FakeSource(stream)
    mic.open(source, 1000, 1, "i16")
    stream.waiting = b"ab" * 600
    stream.readyRead.emit()
    stream.waiting = b"cd" * 600
    stream.readyRead.emit()
    assert events == ["heard", "full"]
    out = mic.stop()
    assert out.seconds == 1 and source.stopped and not mic.data and mic.source is None


def test_a_blocked_microphone_is_reported(qtbot):
    mic, said = microphone.Microphone(), []
    mic.failed.connect(said.append)
    mic.open(FakeSource(None, 1), 16000, 1, "i16")
    assert "blocked" in said[0] and mic.source is None
