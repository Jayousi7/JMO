"""Speech to text on this PC: a small Whisper model that runs on the processor, not the GPU."""

import ctypes
import hashlib
import os
import re
import sys
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path

REVISION = "5359861c739e955e79d9a303bcbc70fb988958b1"
FILE = "ggml-base-q5_1.bin"
URL = f"https://huggingface.co/ggerganov/whisper.cpp/resolve/{REVISION}/{FILE}"
SHA256 = "422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898"
SIZE = 59_707_625
MEGABYTES = round(SIZE / 1e6)

RATE = 16000  # what the model expects
PIECE = 29  # seconds; the model hears at most 30 at a time
SHORTEST = 0.4  # seconds
QUIET = 0.004  # loudness below which nobody spoke into the microphone
LAYOUTS = {"u8": 1, "i16": 2, "i32": 4, "f32": 4}  # sample kind -> bytes


class VoiceError(Exception):
    """The message is meant for the user."""


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Recording:
    data: bytes
    rate: int
    channels: int
    kind: str  # one of LAYOUTS

    @property
    def seconds(self) -> float:
        return len(self.data) / (LAYOUTS[self.kind] * self.channels * self.rate)


def _fast_enough_cpu() -> bool:
    """The library stops the whole program on processors without AVX2 (before about 2013)."""
    if sys.platform == "win32":
        return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40))
    try:
        info = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    return "avx2" in info or "flags" not in info  # ARM lists other names


def missing() -> str:
    """Why voice can't work here, or nothing."""
    if find_spec("pywhispercpp") is None:
        if getattr(sys, "frozen", False):
            return "This copy of JMO was built without voice."
        return 'Voice is an optional extra. Install it with: pip install "jmo[voice]"'
    if not _fast_enough_cpu():
        return "This PC's processor is too old for voice."
    return ""


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise VoiceError("The download was sent to an unsafe address, so I stopped it.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str):
    return urllib.request.build_opener(_HttpsOnly).open(url, timeout=20)


class Transcriber:
    """Everything here except installed() and remove() is slow: call it from a Worker."""

    def __init__(self, folder: Path, fetch=_open):
        self.path, self.fetch = folder / "voice" / FILE, fetch

    def installed(self) -> bool:
        try:
            return self.path.stat().st_size == SIZE
        except OSError:
            return False

    def remove(self) -> None:
        self.path.unlink(missing_ok=True)

    def download(self, progress: Callable[[int], None], cancelled: Callable[[], bool]) -> None:
        """Reports whole megabytes. The file appears only when it is complete and correct."""
        part, digest, size = self.path.with_suffix(".part"), hashlib.sha256(), 0
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.fetch(URL) as source, part.open("wb") as out:
                while block := source.read(1 << 18):
                    if cancelled():
                        raise Cancelled
                    size += len(block)
                    if size > SIZE:
                        break
                    digest.update(block)
                    out.write(block)
                    progress(int(size / 1e6))
            if digest.hexdigest() != SHA256:
                raise VoiceError("The download was damaged. Please try again.")
            os.replace(part, self.path)
        except OSError as e:  # includes network errors
            raise VoiceError(f"The download failed: {getattr(e, 'reason', None) or e}") from e
        finally:
            part.unlink(missing_ok=True)

    def warm_up(self) -> None:
        """The first import takes a moment; do it while the user is still talking."""
        import pywhispercpp.model  # noqa: F401

    def transcribe(self, recording: Recording) -> str:
        if recording.seconds < SHORTEST:
            raise VoiceError("That was too short. Hold Space while you talk.")
        audio = to_mono(recording)
        if loudest(audio) < QUIET:
            raise VoiceError("I didn't hear anything. Is the microphone muted or blocked?")
        if not self.installed():
            raise VoiceError("The voice download is gone. Turn voice on again in Settings.")
        from pywhispercpp.model import Model

        # Loading takes about 0.1 s, so the memory is given back after every use.
        model = Model(str(self.path), redirect_whispercpp_logs_to=False, print_progress=False,
                      context_params={"use_gpu": False}, language="auto", no_timestamps=True,
                      n_threads=max(1, min(6, (os.cpu_count() or 2) // 2)))
        text = tidy(" ".join(s.text for piece in pieces(audio) for s in model.transcribe(piece)))
        if not text:
            raise VoiceError("I couldn't make out any words. Please try again.")
        return text


def to_mono(recording: Recording):
    """Any microphone format as 16 kHz mono floats."""
    import numpy as np

    kind = {"u8": np.uint8, "i16": np.int16, "i32": np.int32, "f32": np.float32}[recording.kind]
    whole = LAYOUTS[recording.kind] * recording.channels
    data = recording.data[:len(recording.data) // whole * whole]
    audio = np.frombuffer(data, kind).astype(np.float32)
    if recording.kind == "u8":
        audio = audio / 128 - 1
    elif recording.kind != "f32":
        audio = audio / float(-np.iinfo(kind).min)
    audio = np.nan_to_num(audio.reshape(-1, recording.channels).mean(axis=1))
    if recording.rate != RATE and audio.size:
        size = round(audio.size * RATE / recording.rate)
        spectrum = np.fft.rfft(audio)[:size // 2 + 1]
        audio = np.fft.irfft(spectrum, size) * (size / audio.size)
    return audio.astype(np.float32)


def _loudness(audio):
    import numpy as np

    step = RATE * 30 // 1000
    frames = audio[:audio.size // step * step].reshape(-1, step)
    return np.sqrt((frames ** 2).mean(axis=1)), step


def loudest(audio) -> float:
    levels, _ = _loudness(audio - audio.mean()) if audio.size else ([], 0)
    return float(max(levels, default=0))


def pieces(audio) -> list:
    """Cut long recordings at the quietest moment, so no word is split."""
    out, longest = [], PIECE * RATE
    while audio.size > longest:
        levels, step = _loudness(audio[:longest])
        first = levels.size * 2 // 3
        cut = (first + int(levels[first:].argmin())) * step + step // 2
        out.append(audio[:cut])
        audio = audio[cut:]
    return [*out, audio]


NOISE = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|♪")  # such as [BLANK_AUDIO] or (music)
HALF_DAY = re.compile(r"\b([ap])\.\s?m\b\.?", re.IGNORECASE)
CLOCK = re.compile(r"\b(at|(?:alarm|me|me up) for)( )(\d{1,2})[.:]?([0-5]\d)\b"
                   r"(?!\s*(?:%|\d|sec|min|hour|day))", re.IGNORECASE)


def tidy(text: str) -> str:
    """'Set an alarm for 730.' -> 'Set an alarm for 7:30'"""
    text = " ".join(NOISE.sub(" ", text).split())
    text = HALF_DAY.sub(r"\1m", text)
    text = CLOCK.sub(lambda m: f"{m[1]} {m[3]}:{m[4]}" if int(m[3]) < 24 else m[0], text)
    return text.rstrip(".!, ").lstrip("/.,- ")
