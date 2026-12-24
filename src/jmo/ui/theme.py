"""Shared look for every window. Accents and icons follow the robot's body color."""

import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QImage, QPixmap

ICONS = (Path(__file__).parent / "icons").as_posix()
# Colors in the icon files, swapped for the accent, the text and the background color.
MARK, LINE, FILL = (QColor(c).rgba() for c in ("#f5b32e", "#38203f", "#ffffff"))
MODES = ("system", "light", "dark")
_DARK = {
    "#fffaf0": "#241a2b", "#38203f": "#f3e9f2", "white": "#33263b", "#f6ecdf": "#2f2338",
    "#cdbcc9": "#5f4c69", "#efe3d6": "#43334c", "#9b8c9e": "#8d7c95", "#f4ece4": "#2f2338",
    "#eadfd8": "#4a3954", "#d9c9bd": "#5f4c69", "#e6dbd2": "#4f3e5a", "#bda9b8": "#5f4c69",
    "#7a6580": "#bba8c1", "#b3261e": "#ff8f85", "up.png": "up_dark.png",
    "down.png": "down_dark.png", "knob_off.png": "knob_off_dark.png",
}
_mode = "system"


def set_mode(mode: str) -> None:
    """Also asks Qt to draw menus and system dialogs to match."""
    global _mode
    _mode = mode if mode in MODES else "system"
    scheme = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}
    QGuiApplication.styleHints().setColorScheme(scheme.get(_mode, Qt.ColorScheme.Unknown))


def is_dark() -> bool:
    if _mode != "system":
        return _mode == "dark"
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def shade(color: str) -> str:
    """A light-theme color, or its dark counterpart when that is in use."""
    return _DARK.get(color, color) if is_dark() else color


_SHEET = """
QDialog, QWidget#card { background: #fffaf0; }
QWidget#card { border: 2px solid #38203f; border-top: none; border-bottom-left-radius: 14px;
  border-bottom-right-radius: 14px; }
QWidget#handle { background: ACCENT; border: 2px solid #38203f; border-top: none;
  border-bottom-left-radius: 5px; border-bottom-right-radius: 5px; }
QWidget#editor, QWidget#undo { background: #f6ecdf; border-radius: 10px; }
QLabel, QCheckBox { color: #38203f; font-size: 13px; }
QLabel#clock { font-size: 60px; font-weight: bold; font-family: Consolas, monospace; }
QLabel#heading { font-size: 17px; font-weight: bold; }
QLabel#hint { color: #7a6580; font-size: 12px; }
QLabel#error { color: #b3261e; }
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QTimeEdit, QDateTimeEdit, QDateEdit {
  color: #38203f; background: white; border: 1px solid #cdbcc9; border-radius: 8px;
  padding: 7px; font-size: 13px; }
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus,
QDateTimeEdit:focus, QDateEdit:focus { border: 2px solid ACCENT; padding: 6px; }
QLineEdit#quick { font-size: 15px; padding: 9px 12px; }
QPushButton { color: #38203f; background: #efe3d6; border: 2px solid transparent;
  border-radius: 8px; padding: 7px 13px; font-size: 13px; }
QPushButton:hover { background: GLOW; }
QPushButton:focus { border-color: ACCENT; }
QPushButton:checked, QPushButton:default, QPushButton#main { background: ACCENT;
  color: ONACCENT; }
QPushButton#nav { background: transparent; padding: 5px; }
QPushButton#nav:hover { background: GLOW; }
QPushButton#nav:checked { background: GLOW; border-color: ACCENT; color: #38203f; }
QWidget#chatlog, QScrollArea { background: transparent; }
QLabel#mine, QLabel#theirs { font-size: 14px; border-radius: 11px; }
QLabel#mine { background: GLOW; }
QLabel#theirs { background: white; }
QListWidget#commands::item { padding: 3px 9px; margin: 0; border: none; background: transparent; }
QListWidget#commands::item:selected { background: GLOW; }
QPushButton:disabled, QComboBox:disabled, QDateTimeEdit:disabled, QDateEdit:disabled,
QTimeEdit:disabled { color: #9b8c9e; background: #f4ece4; }
QListWidget { color: #38203f; background: transparent; border: none; font-size: 13px;
  outline: none; }
QListWidget::item { background: white; border: 1px solid #eadfd8; border-radius: 9px;
  padding: 9px; margin: 3px 1px; }
QListWidget::item:hover { border-color: ACCENT; }
QListWidget::item:selected { background: GLOW; color: #38203f; }
QCalendarWidget QWidget { background: #fffaf0; color: #38203f; }
QCalendarWidget QAbstractItemView { selection-background-color: ACCENT;
  selection-color: ONACCENT; }
QToolTip { color: #38203f; background: #fffaf0; border: 1px solid #cdbcc9; }
QPushButton#link { background: transparent; color: #7a6580; font-size: 12px; padding: 4px; }
QPushButton#link:hover { color: #38203f; }
QComboBox QAbstractItemView { color: #38203f; background: white; }
QScrollBar:vertical { background: transparent; width: 10px; }
QScrollBar::handle:vertical { background: #d9c9bd; border-radius: 5px; min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QCheckBox::indicator, QListWidget::indicator { width: 16px; height: 16px; background: white;
  border: 2px solid #38203f; border-radius: 5px; }
QCheckBox::indicator:checked, QListWidget::indicator:checked { background: ACCENT;
  image: url("ICONS/tick.png"); }
QListWidget#switches::indicator { width: 34px; height: 16px; border-radius: 10px;
  background: #e6dbd2; image: url("ICONS/knob_off.png"); }
QListWidget#switches::indicator:checked { background: ACCENT; image: url("ICONS/knob_on.png"); }
QCheckBox::indicator:disabled { border-color: #bda9b8; }
QAbstractSpinBox { padding-right: 22px; }
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button { width: 20px; border: none;
  background: transparent; subcontrol-origin: padding; }
QAbstractSpinBox::up-button { subcontrol-position: top right; }
QAbstractSpinBox::down-button { subcontrol-position: bottom right; }
QAbstractSpinBox::up-arrow { image: url("ICONS/up.png"); width: 9px; height: 5px; }
QAbstractSpinBox::down-arrow, QComboBox::down-arrow, QDateTimeEdit::down-arrow,
QDateEdit::down-arrow { image: url("ICONS/down.png"); width: 9px; height: 5px; }
QComboBox::drop-down, QDateTimeEdit::drop-down, QDateEdit::drop-down { width: 20px; border: none;
  background: transparent; subcontrol-origin: padding; subcontrol-position: center right; }
"""


def _mix(color: QColor, white: float) -> QColor:
    return QColor(*(round(c + (255 - c) * white) for c in color.getRgb()[:3]))


def _brightness(color: QColor) -> float:
    """Relative luminance as the eye sees it, 0 to 1."""
    r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
               for v in color.getRgbF()[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def accent(skin) -> QColor:
    """The body color, kept light enough for dark text and ticks."""
    color = QColor(skin.colors.get("body") or skin.palette.get("body", ["#f5b32e"])[0])
    while _brightness(color) < 0.24:  # dark text on it then has a contrast of at least 5
        color = _mix(color, 0.1)
    return color


def style_sheet(skin) -> str:
    color = accent(skin)
    glow = _blend(color, QColor("#241a2b"), 0.68) if is_dark() else _mix(color, 0.6)
    sheet = _SHEET
    if is_dark():
        pattern = "|".join(re.escape(k) for k in sorted(_DARK, key=len, reverse=True))
        sheet = re.sub(pattern, lambda m: _DARK[m[0]], sheet)
    return (sheet.replace("ICONS", ICONS).replace("ONACCENT", "#2a1830")
            .replace("ACCENT", color.name()).replace("GLOW", glow.name()))


def _blend(color: QColor, other: QColor, amount: float) -> QColor:
    pairs = zip(color.getRgb()[:3], other.getRgb()[:3])
    return QColor(*(round(a + (b - a) * amount) for a, b in pairs))


def icon(name: str, skin) -> QIcon:
    """A 16x16 pixel icon at double size, tinted like the robot and readable in both themes."""
    image = QImage(f"{ICONS}/{name}.png").convertToFormat(QImage.Format.Format_ARGB32)
    swap = {MARK: accent(skin), LINE: QColor(shade("#38203f")), FILL: QColor(shade("white"))}
    for y in range(image.height()):
        for x in range(image.width()):
            if (new := swap.get(image.pixel(x, y))) is not None:
                image.setPixelColor(x, y, new)
    return QIcon(QPixmap.fromImage(image.scaled(
        image.width() * 2, image.height() * 2, Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.FastTransformation)))
