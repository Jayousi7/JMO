"""Record docs/jmo.gif for the README.

It drives the real windows with a real chat model, on made-up data and a drawn desktop. Nothing
shows on the screen and nothing of the user's is recorded. Needs LM Studio with a loaded model.
    python tools/make_gif.py [output file]
"""

import io
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QEventLoop, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from jmo.agent.providers import ADDRESSES, AIClient
from jmo.db import connect
from jmo.services.alarms import AlarmsService
from jmo.services.focus import FocusService
from jmo.services.memory import MemoryService
from jmo.services.notes import NotesService
from jmo.services.tasks import TasksService
from jmo.settings import Settings
from jmo.ui.brain import Brain
from jmo.ui.desk import Desk
from jmo.ui.panels.chat import ChatPage
from jmo.ui.pet_window import PetWindow
from jmo.ui.sprites import Skin
from jmo.ui.theme import set_mode
from jmo.ui.worker import Worker

SIZE = QRect(0, 0, 640, 440)
STEP, COLORS = 100, 128  # ms per frame, colors in the picture
OUT = Path(__file__).resolve().parents[1] / "docs" / "jmo.gif"


class Recorder:
    def __init__(self):
        self.app = QApplication(sys.argv[:1])
        now = lambda: datetime.now().astimezone()
        conn = connect(":memory:")
        core = [S(conn, now) for S in (NotesService, TasksService, AlarmsService, FocusService)]
        memory = MemoryService(conn, now)
        core[1].add("Water the plants", now() + timedelta(hours=1))
        core[1].add("Read chapter two")
        settings = Settings(name="Pip", wander=False, x=490, y=296, ai_app="lmstudio")
        self.client = AIClient("lmstudio", ADDRESSES["lmstudio"])
        self.brain = Brain(self.client, *core, memory, now, lambda: "Pip")
        self.worker = Worker()
        self.chat = ChatPage(self.brain, self.worker, settings, lambda: None)
        self.pet = PetWindow(Skin(), settings)
        self.pet.screen_area = lambda: SIZE
        self.pet.move(490, 296)
        self.desk = Desk(self.pet, *core, now, Path(tempfile.mkdtemp()),
                         extra={"Chat": self.chat}, hover=False)
        self.bar = self.desk.window
        self.bar._area = lambda: SIZE
        self.bar.hold = lambda: True  # the mouse is elsewhere, and that must not close it
        for w in (self.pet, self.pet.bubble, self.bar, self.desk.ring_window):
            w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.frames: list[tuple[Image.Image, int]] = []

    def pause(self, ms: int) -> None:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def frame(self) -> Image.Image:
        image = QImage(SIZE.size(), QImage.Format.Format_RGB32)
        p = QPainter(image)
        for i, color in enumerate(("#8ec5d6", "#a5d3da", "#bfe0dc", "#d9ebdc", "#f1ecd2")):
            p.fillRect(0, i * 80, SIZE.width(), 80, QColor(color))
        for x, top, wide in ((0, 340, 190), (150, 366, 230), (350, 350, 290)):
            p.fillRect(x, top, wide, 100, QColor("#7fb08a"))
        p.fillRect(0, 398, SIZE.width(), 42, QColor("#5f9270"))
        for w in (self.pet, self.pet.bubble, self.bar):
            if w.isVisible():
                p.drawPixmap(w.pos(), w.grab())
        p.end()
        buffer = QBuffer()
        buffer.open(QBuffer.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        return Image.open(io.BytesIO(bytes(buffer.data()))).convert("RGB")

    def record(self, ms: int) -> None:
        for _ in range(ms // STEP):
            began = time.monotonic()
            self.frames.append((self.frame(), STEP))
            self.pause(max(1, STEP - int((time.monotonic() - began) * 1000)))

    def ask(self, text: str) -> None:
        for i in range(0, len(text), 2):
            self.bar.quick.setText(text[: i + 2])
            self.record(STEP)
        self.record(300)
        self.bar.quick.returnPressed.emit()
        end = time.monotonic() + 60
        while self.brain.busy and time.monotonic() < end:
            self.record(STEP)
        if self.brain.busy:
            sys.exit("The model took too long.")
        self.record(2200)

    def wear(self, outfit: str) -> None:
        self.pet.set_skin(self.pet.skin.variant(self.pet.skin.style, self.pet.skin.colors, outfit))

    def run(self) -> None:
        set_mode("light")
        self.desk.apply_theme()
        self.pet.show()
        self.chat.connect_model()
        while self.chat.checking:
            self.pause(50)
        if not self.chat.ready:
            sys.exit(self.chat.connection.text())
        self.pet.say("Pip, reporting for duty!", 2200)
        self.record(2400)
        self.desk.toggle()
        self.record(900)
        self.ask("remind me at 5pm to call mom")
        self.ask("I watered the plants!")
        self.desk.open("Tasks")
        self.record(2200)
        self.desk.toggle()
        self.record(700)
        for outfit, mood in (("Scarf", "happy"), ("Party hat", "juggle"), ("Tiny cape", "dance")):
            self.wear(outfit)
            self.pet.play(mood, None)
            self.record(1700)

    def save(self, path: Path) -> None:
        joined: list[tuple[Image.Image, int]] = []
        for image, ms in self.frames:
            if joined and joined[-1][0].tobytes() == image.tobytes():
                joined[-1] = (joined[-1][0], joined[-1][1] + ms)
            else:
                joined.append((image, ms))
        sample = Image.new("RGB", (SIZE.width(), SIZE.height() * 8))
        for i in range(8):
            sample.paste(joined[i * (len(joined) - 1) // 7][0], (0, i * SIZE.height()))
        palette = sample.quantize(COLORS)
        images = [im.quantize(palette=palette, dither=Image.Dither.NONE) for im, _ in joined]
        path.parent.mkdir(exist_ok=True)
        images[0].save(path, save_all=True, append_images=images[1:], loop=0, optimize=True,
                       duration=[ms for _, ms in joined])
        print(f"{path}: {len(images)} pictures, {sum(ms for _, ms in joined) / 1000:.0f} s, "
              f"{path.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    recorder = Recorder()
    recorder.run()
    recorder.save(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT)
    recorder.brain.close()
    recorder.worker.close()
