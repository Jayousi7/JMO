"""The robot itself: a frameless, transparent, always-on-top window."""

import random
import time

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from jmo.settings import Settings
from jmo.ui.behavior import Behavior
from jmo.ui.bubble import Bubble
from jmo.ui.sprites import Skin

LINES = {
    "happy": ["Beep! Hello!", "Filed under: good moments.", "Ready when you are!"],
    "flustered": ["W-wait, my paperwork!", "Too many pats! Buffer full!"],
}


class PetWindow(QWidget):
    menu_requested = Signal(QPoint)
    snooze_requested = Signal()  # clicked while an alarm rings
    open_requested = Signal()  # double-clicked
    petted = Signal()
    drawn = Signal()  # a new animation frame, also while hidden
    changed = Signal()  # position or size is worth saving

    def __init__(self, skin: Skin, settings: Settings, clock=time.monotonic):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("JMO")
        self.skin, self.settings, self.clock = skin, settings, clock
        self.behavior = Behavior(clock())
        self.bubble = Bubble()
        self.frame, self.frame_at, self.shown = 0, clock(), "idle"
        self.press: QPoint | None = None
        self.grab_offset = QPoint()
        self.dragging = False
        self.ringing = False
        self.quiet = False  # no wandering during focus time
        self._resize()
        self._place()
        self.timer = QTimer(self, interval=33)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    # Geometry
    def screen_area(self) -> QRect:
        center = self.frameGeometry().center()
        screen = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
        return screen.availableGeometry()

    def _resize(self) -> None:
        side = self.skin.size * self.settings.scale
        self.setFixedSize(side, side)

    def _place(self) -> None:
        s = self.settings
        if s.x is not None and s.y is not None:
            self.move(s.x, s.y)
        else:
            area = QGuiApplication.primaryScreen().availableGeometry()
            self.move(area.right() - self.width() - 60, area.bottom() - self.height() + 1)
        self.keep_on_screen()

    def keep_on_screen(self) -> None:
        a = self.screen_area()
        x = max(a.left(), min(self.x(), a.right() - self.width() + 1))
        y = max(a.top(), min(self.y(), a.bottom() - self.height() + 1))
        self.move(x, y)

    def set_scale(self, scale: int) -> None:
        feet = self.geometry().bottomLeft()
        self.settings.scale = scale
        self._resize()
        self.move(feet.x(), feet.y() - self.height() + 1)
        self.keep_on_screen()
        self.remember_place()

    def set_skin(self, skin: Skin) -> None:
        self.skin, self.frame = skin, 0
        self._redraw()

    def remember_place(self) -> None:
        self.settings.x, self.settings.y = self.x(), self.y()
        self.changed.emit()

    # Actions
    def say(self, text: str, ms: int | None = None) -> None:
        if self.isVisible():
            self.bubble.say(text, self.geometry(), self.screen_area(), ms)

    def play(self, state: str, seconds: float | None = 4) -> None:
        self.behavior.touch(self.clock())
        self.behavior.play(state, self.clock(), seconds)

    def set_tricks(self, names: list[str]) -> None:
        """Animations to play now and then when idle, two rounds each."""
        known = {n: self.skin.states[n] for n in names if n in self.skin.states}
        self.behavior.tricks = {n: 2 * len(a.frames) * a.ms / 1000 for n, a in known.items()}

    def set_ringing(self, on: bool) -> None:
        self.ringing = on
        self.play("alarm" if on else "idle", None)

    def pet(self) -> None:
        if self.ringing:
            self.snooze_requested.emit()
            return
        self.petted.emit()
        mood = self.behavior.pet(self.clock())
        self.say(random.choice(LINES[mood]))

    # Animation
    def tick(self) -> None:
        now, b = self.clock(), self.behavior
        if not self.dragging:
            was = b.state
            b.tick(now, self.settings.wander and not self.quiet, self.quiet)
            if b.state == "roll":
                if self.isVisible():  # in the bar it rolls on the spot
                    self._roll()
            elif was == "roll":
                self.remember_place()
        if b.state != self.shown:
            self.shown, self.frame, self.frame_at = b.state, 0, now
            self._redraw()
            return
        anim = self.skin.animation(self.shown)
        if now - self.frame_at >= anim.ms / 1000:
            self.frame_at = now
            following = self.frame + 1
            if following >= len(anim.frames):
                following = 0 if anim.loop else self.frame
            if following != self.frame:
                self.frame = following
                self._redraw()

    def _roll(self) -> None:
        a = self.screen_area()
        x = self.x() + self.behavior.direction * max(1, self.settings.scale // 2)
        if x < a.left() or x + self.width() > a.right() + 1:
            self.behavior.turn()
            return
        self.move(x, self.y())
        if self.bubble.isVisible():
            self.bubble.follow(self.geometry(), a)

    def _redraw(self) -> None:
        self.update()
        self.drawn.emit()

    def picture(self, scale: int) -> QPixmap:
        """The robot as it looks right now."""
        flip = self.shown == "roll" and self.behavior.direction < 0
        return self.skin.pixmap(self.shown, self.frame, scale, flip)

    def paintEvent(self, _event):
        QPainter(self).drawPixmap(0, 0, self.picture(self.settings.scale))

    # Mouse
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.press = event.globalPosition().toPoint()
            self.grab_offset = self.press - self.pos()
            self.behavior.touch(self.clock())

    def mouseMoveEvent(self, event):
        if self.press is None:
            return
        at = event.globalPosition().toPoint()
        if not self.dragging:
            if (at - self.press).manhattanLength() < QApplication.startDragDistance():
                return
            self.dragging = True
            self.bubble.hide()
            self.behavior.play("flustered", self.clock(), None)
        self.move(at - self.grab_offset)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.press is None:
            return
        dragged, self.dragging, self.press = self.dragging, False, None
        if dragged:
            self.keep_on_screen()
            if self.ringing:
                self.behavior.play("alarm", self.clock(), None)
            else:
                self.behavior.play("happy", self.clock(), 1.2)
            self.remember_place()
        else:
            self.pet()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self.ringing:
            self.open_requested.emit()

    def contextMenuEvent(self, event):
        self.menu_requested.emit(event.globalPos())

    def hideEvent(self, event):
        self.bubble.hide()
        super().hideEvent(event)
