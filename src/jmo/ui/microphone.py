"""Records from the default microphone into memory, and only between start() and stop()."""

from PySide6.QtCore import QObject, Signal

from jmo.services.voice import LAYOUTS, RATE, Recording

LONGEST = 60  # seconds
BLOCKED = ("The microphone didn't start. It may be in use, or blocked in your system's privacy "
           "settings.")


class Microphone(QObject):
    heard = Signal()  # the first sound arrived, so it really records now
    full = Signal()
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.source = self.stream = None
        self.data = bytearray()
        self.format = (RATE, 1, "i16")

    def present(self) -> bool:
        try:
            from PySide6.QtMultimedia import QMediaDevices
        except ImportError:
            return False
        return not QMediaDevices.defaultAudioInput().isNull()

    def start(self) -> None:
        self.cancel()
        try:
            from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
        except ImportError:  # some Linux systems lack the audio libraries
            self.failed.emit("This system lacks the audio libraries for recording.")
            return
        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            self.failed.emit("I can't find a microphone.")
            return
        sample = QAudioFormat.SampleFormat
        kinds = {sample.UInt8: "u8", sample.Int16: "i16", sample.Int32: "i32",
                 sample.Float: "f32"}
        wanted = QAudioFormat()
        wanted.setSampleRate(RATE)
        wanted.setChannelCount(1)
        wanted.setSampleFormat(sample.Int16)
        if not device.isFormatSupported(wanted):
            wanted = device.preferredFormat()
        if wanted.sampleFormat() not in kinds:
            self.failed.emit("I can't use this microphone's sound format.")
            return
        self.open(QAudioSource(device, wanted), wanted.sampleRate(), wanted.channelCount(),
                  kinds[wanted.sampleFormat()])

    def open(self, source, rate: int, channels: int, kind: str) -> None:
        self.source, self.format = source, (rate, channels, kind)
        self.stream = source.start()
        if self.stream is None or source.error().value:
            self.cancel()
            self.failed.emit(BLOCKED)
            return
        self.stream.readyRead.connect(self._read)

    def _limit(self) -> int:
        rate, channels, kind = self.format
        return LONGEST * rate * channels * LAYOUTS[kind]

    def _read(self) -> None:
        if self.stream is None:
            return
        first = not self.data
        self.data += self.stream.readAll().data()
        if first and self.data:
            self.heard.emit()
        if len(self.data) >= self._limit():
            del self.data[self._limit():]
            self.full.emit()

    def stop(self) -> Recording:
        """Whatever was recorded; empty if the microphone never sent anything."""
        if self.stream is not None:
            self.data += self.stream.readAll().data()
            del self.data[self._limit():]
        out = Recording(bytes(self.data), *self.format)
        self.cancel()
        return out

    def cancel(self) -> None:
        source, self.source, self.stream = self.source, None, None
        self.data = bytearray()
        if source is not None:
            source.stop()
            source.deleteLater()
