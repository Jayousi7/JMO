"""Alarm sound and the small Snooze/Dismiss window."""

import math
import struct
import wave
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QVBoxLayout

from jmo.ui.panels import button

RATE = 22050
RING_SECONDS = 180  # then the sound stops; the window stays


def write_chime(path: Path) -> None:
    """One second of soft square-wave beeps."""
    samples = []
    for i in range(RATE):
        t = i / RATE
        slot, level = int(t / 0.125), 0.0
        if slot in (0, 1, 2, 4):
            into = t - slot * 0.125
            freq = (660, 880, 1100, 1320, 990)[slot]
            fade = min(1, into / 0.005, (0.125 - into) / 0.03)
            level = 0.22 * fade * math.copysign(1, math.sin(2 * math.pi * freq * t))
        samples.append(int(level * 32767))
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(struct.pack(f"<{len(samples)}h", *samples))


class Chime:
    def __init__(self, folder: Path):
        self.effect = None
        try:
            from PySide6.QtMultimedia import QSoundEffect

            path = folder / "chime.wav"
            write_chime(path)
            self.effect = QSoundEffect()
            self.effect.setSource(QUrl.fromLocalFile(str(path)))
        except (ImportError, OSError):
            pass  # some Linux systems lack the audio libraries: fall back to the system beep

    def play(self, loops: int) -> None:
        if self.effect is None:
            QApplication.beep()
            return
        self.effect.setLoopCount(loops)
        self.effect.play()

    def stop(self) -> None:
        if self.effect is not None:
            self.effect.stop()


class RingWindow(QDialog):
    snoozed = Signal()
    dismissed = Signal()

    def __init__(self):
        super().__init__(None, Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("JMO alarm")
        self.text = QLabel(objectName="heading", alignment=Qt.AlignmentFlag.AlignCenter,
                           wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        self.text.setMinimumWidth(280)
        row = QHBoxLayout()
        row.addWidget(button("Snooze 5 min", self.snoozed.emit))
        row.addWidget(button("Dismiss", self.dismissed.emit))
        box = QVBoxLayout(self)
        box.addWidget(self.text)
        box.addLayout(row)

    def reject(self) -> None:  # Escape or the close button
        self.dismissed.emit()
