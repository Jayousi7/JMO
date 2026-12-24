"""First-run setup, also opened later from the menu: name, colors and style."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from jmo.settings import Settings
from jmo.ui.sprites import Skin
from jmo.ui.theme import style_sheet

THEMES = {
    "Marigold": {},
    "Berry": {"body": "#c94f7c", "trim": "#3d3a6b", "button": "#f2c14e", "eyes": "#5b4a9e"},
    "Moss": {"body": "#7f9f45", "trim": "#6b4a33", "button": "#e8804f", "eyes": "#8a5a2b"},
    "Midnight": {"body": "#4a5296", "trim": "#2c2f4f", "button": "#f0a63c", "eyes": "#b8433f"},
    "Rust": {"body": "#c4623a", "trim": "#4d5563", "button": "#f3d05a", "eyes": "#3f6fa8"},
    "Snow": {"body": "#dfe3ea", "trim": "#66708a", "button": "#e2574c", "eyes": "#4b6cb7"},
}


class CustomizeDialog(QDialog):
    def __init__(self, skin: Skin, settings: Settings, first_run: bool):
        super().__init__()
        self.skin, self.settings = skin, settings
        self.colors = dict(settings.colors)
        self.setWindowTitle("JMO: meet your robot" if first_run else "JMO: customize your robot")
        self.preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedHeight(skin.size * 4)
        self.name = QLineEdit(settings.name, maxLength=24, placeholderText="Give it a name")

        form = QFormLayout()
        form.addRow("Name", self.name)
        self.style_box, self.theme_box = QComboBox(), QComboBox()
        self.swatches: dict[str, QPushButton] = {}
        if len(skin.styles) > 1:
            self.style_box.addItems(skin.styles)
            self.style_box.setCurrentText(skin.style)
            self.style_box.currentTextChanged.connect(self.refresh)
            form.addRow("Style", self.style_box)
        if skin.palette:
            self.theme_box.addItems([*THEMES, "Custom"])
            self.theme_box.activated.connect(self._pick_theme)
            form.addRow("Color theme", self.theme_box)
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            for part in skin.palette:
                button = QPushButton(part.capitalize())
                button.clicked.connect(lambda _=False, p=part: self._pick_color(p))
                self.swatches[part] = button
                line.addWidget(button)
            form.addRow("Colors", row)

        buttons = QDialogButtonBox()
        ok = buttons.addButton("Start" if first_run else "Save",
                               QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setDefault(True)
        buttons.addButton("Later" if first_run else "Cancel",
                          QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.preview)
        layout.addLayout(form)
        layout.addWidget(buttons)

        self.frame = 0
        self.timer = QTimer(self, interval=skin.animation("idle").ms)
        self.timer.timeout.connect(self._animate)
        self.timer.start()
        self.refresh()

    def _pick_theme(self) -> None:
        name = self.theme_box.currentText()
        if name in THEMES:
            self.colors = dict(THEMES[name])
            self.refresh()

    def _pick_color(self, part: str) -> None:
        color = QColorDialog.getColor(QColor(self._color(part)), self, f"{part.capitalize()} color")
        if color.isValid():
            self.colors[part] = color.name()
            self.refresh()

    def _color(self, part: str) -> str:
        return self.colors.get(part, self.skin.palette[part][0])

    def refresh(self) -> None:
        self.skin = self.skin.variant(self.style_box.currentText(), self.colors)
        self.setStyleSheet(style_sheet(self.skin))
        self.setWindowIcon(self.skin.icon())
        theme = next((n for n, c in THEMES.items() if c == self.colors), "Custom")
        self.theme_box.setCurrentText(theme)
        for part, button in self.swatches.items():
            color = QColor(self._color(part))
            ink = "#38203f" if color.lightness() > 120 else "white"
            button.setStyleSheet(f"background: {color.name()}; color: {ink};")
        self._draw()

    def _animate(self) -> None:
        self.frame += 1
        self._draw()

    def _draw(self) -> None:
        count = len(self.skin.animation("idle").frames)
        self.preview.setPixmap(self.skin.pixmap("idle", self.frame % count, 4))

    def accept(self) -> None:
        s = self.settings
        s.name = " ".join(self.name.text().split())
        s.style, s.colors, s.setup_done = self.skin.style, dict(self.colors), True
        super().accept()
