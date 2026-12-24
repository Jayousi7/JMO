"""Pixel-style speech bubble that floats above the robot."""

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QWidget

from jmo.ui.theme import shade

PX, PAD, TAIL, MAX_TEXT = 3, 12, 9, 240


class Bubble(QWidget):
    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        font = QFont("Consolas")
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPixelSize(14)
        self.setFont(font)
        self.text, self.above, self.tail_x = "", True, 0
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.hide)

    def say(self, text: str, anchor: QRect, screen: QRect, ms: int | None = None) -> None:
        self.text = text
        box = QFontMetrics(self.font()).boundingRect(
            QRect(0, 0, MAX_TEXT, 1000), Qt.TextFlag.TextWordWrap, text)
        self.resize(box.width() + 2 * PAD + 2, box.height() + 2 * PAD + TAIL)
        self.follow(anchor, screen)
        self.show()
        self.timer.start(ms or max(2500, 60 * len(text)))

    def follow(self, anchor: QRect, screen: QRect) -> None:
        self.above = anchor.top() - self.height() >= screen.top()
        y = anchor.top() - self.height() if self.above else anchor.bottom()
        x = anchor.center().x() - self.width() // 2
        x = max(screen.left(), min(x, screen.right() - self.width()))
        self.tail_x = max(PAD, min(anchor.center().x() - x, self.width() - PAD))
        self.move(QPoint(x, y))
        self.update()

    def mousePressEvent(self, _event):
        self.hide()

    def paintEvent(self, _event):
        p = QPainter(self)
        body = QRect(0, 0 if self.above else TAIL, self.width(), self.height() - TAIL)
        ink, paper = QColor(shade("#38203f")), QColor(shade("#fffaf0"))
        for color, inset in ((ink, 0), (paper, PX)):
            r = body.adjusted(inset, inset, -inset, -inset)
            p.fillRect(r.adjusted(PX, 0, -PX, 0), color)
            p.fillRect(r.adjusted(0, PX, 0, -PX), color)
        for i in range(3):
            half = (3 - i) * PX
            y = body.bottom() + 1 + i * PX if self.above else body.top() - (i + 1) * PX
            p.fillRect(QRect(self.tail_x - half, y, half * 2, PX), ink)
        p.setPen(ink)
        p.drawText(body.adjusted(PAD, PAD, -PAD, -PAD), Qt.TextFlag.TextWordWrap, self.text)
