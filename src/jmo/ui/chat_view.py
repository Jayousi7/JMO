"""Message bubbles that follow the newest text unless the user scrolls up."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

WIDEST = 430


class ChatView(QScrollArea):
    grew = Signal()

    def __init__(self):
        super().__init__(widgetResizable=True, frameShape=QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inner = QWidget(objectName="chatlog")
        self.box = QVBoxLayout(self.inner)
        self.box.setContentsMargins(0, 0, 6, 0)
        self.box.setSpacing(8)
        self.box.addStretch()
        self.setWidget(self.inner)
        self.lines: list[QLabel] = []
        self.follow = True
        bar = self.verticalScrollBar()
        # Growing text and an unfolding window change the range, not the value. So only the
        # user moving the bar can switch following off.
        bar.rangeChanged.connect(lambda _, end: bar.setValue(end) if self.follow else None)
        bar.valueChanged.connect(self._moved)

    def _moved(self, value: int) -> None:
        self.follow = value >= self.verticalScrollBar().maximum() - 8

    def to_end(self) -> None:
        self.follow = True
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())

    def add(self, kind: str, text: str) -> None:
        """kind: mine, theirs or hint."""
        label = QLabel(text, objectName=kind, wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setContentsMargins(*((11, 8, 11, 8) if kind != "hint" else (4, 0, 4, 0)))
        row = QHBoxLayout()
        if kind == "mine":
            row.addStretch()
        row.addWidget(label)
        if kind != "mine":
            row.addStretch()
        self.box.insertLayout(self.box.count() - 1, row)
        self.lines.append(label)
        self._fit(label)
        self.grew.emit()

    def extend(self, text: str) -> None:
        label = self.lines[-1]
        label.setText((label.text() + text).lstrip())
        self._fit(label)
        self.grew.emit()

    def clear(self) -> None:
        for label in self.lines:
            label.hide()
            label.deleteLater()
        self.lines = []
        while self.box.count() > 1:
            self.box.takeAt(0)
        self.to_end()
        self.grew.emit()

    def _fit(self, label: QLabel) -> None:
        label.ensurePolished()
        metrics = label.fontMetrics()
        longest = max(metrics.horizontalAdvance(line) for line in label.text().split("\n"))
        margins = label.contentsMargins()
        width = min(WIDEST, longest + margins.left() + margins.right() + 6)
        label.setFixedSize(width, label.heightForWidth(width))

    def refit(self) -> None:
        """Fonts are only final once the window's style is in place."""
        for label in self.lines:
            self._fit(label)

    def content_height(self) -> int:
        return sum(label.height() + self.box.spacing() for label in self.lines)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refit()
        self.to_end()

    def toPlainText(self) -> str:
        return "\n".join(label.text() for label in self.lines)
