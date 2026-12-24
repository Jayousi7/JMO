"""Loads a skin folder: skin.json plus a sheet with one row per state.

Optional skin.json keys: "styles" (label -> alternative sheet) and "palette"
(part -> [base, light, dark] colors in the sheet that the user may change), "outfits"
(label -> see-through sheet of the same layout, drawn on top of every style).
"""

import json
from array import array
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap, QTransform

DEFAULT_SKIN = Path(__file__).resolve().parents[1] / "skins" / "robot"


class SkinError(Exception):
    pass


@dataclass(frozen=True)
class Animation:
    frames: list[QImage]
    ms: int
    loop: bool


class Skin:
    def __init__(self, folder: Path = DEFAULT_SKIN, style: str = "",
                 colors: dict[str, str] | None = None, outfit: str = ""):
        self.folder, self.colors = folder, dict(colors or {})
        try:
            meta = json.loads((folder / "skin.json").read_text(encoding="utf-8"))
            self.size = int(meta["frame_size"])
            self.styles = meta.get("styles") or {"Default": meta["sheet"]}
            self.style = style if style in self.styles else next(iter(self.styles))
            self.palette = meta.get("palette", {})
            sheet = QImage(str(folder / self.styles[self.style]))
            if sheet.isNull() or self.size <= 0:
                raise SkinError(f"Can't read the sprite sheet in {folder}")
            sheet = self._recolor(sheet, colors or {})
            self.outfits = dict(meta.get("outfits") or {})
            self.outfit = outfit if outfit in self.outfits else ""
            if self.outfit:
                sheet = self._dress(sheet, folder / self.outfits[self.outfit])
            self.states = {k: self._cut(sheet, k, v) for k, v in meta["states"].items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            raise SkinError(f"Can't load the skin in {folder}: {e}") from e
        if "idle" not in self.states:
            raise SkinError("A skin needs at least an 'idle' state")
        self._cache: dict[tuple, QPixmap] = {}

    def variant(self, style: str, colors: dict[str, str], outfit: str | None = None) -> "Skin":
        return Skin(self.folder, style, colors, self.outfit if outfit is None else outfit)

    def _dress(self, sheet: QImage, file: Path) -> QImage:
        """Put the outfit on every frame; a missing picture just means no outfit."""
        clothes = QImage(str(file))
        if clothes.isNull():
            return sheet
        sheet = sheet.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        painter = QPainter(sheet)
        painter.drawImage(0, 0, clothes)
        painter.end()
        return sheet

    def _recolor(self, sheet: QImage, colors: dict[str, str]) -> QImage:
        swap = {}
        for part, new in colors.items():
            base = QColor(new)
            if part in self.palette and base.isValid():
                shades = (base, base.lighter(135), base.darker(140))
                swap |= {QColor(old).rgba(): c.rgba()
                         for old, c in zip(self.palette[part], shades)}
        if not swap:
            return sheet
        sheet = sheet.convertToFormat(QImage.Format.Format_ARGB32)
        pixels = array("I", bytes(sheet.constBits()))
        pixels = array("I", [swap.get(p, p) for p in pixels])
        return QImage(pixels.tobytes(), sheet.width(), sheet.height(),
                      sheet.bytesPerLine(), sheet.format()).copy()

    def _cut(self, sheet: QImage, name: str, spec: dict) -> Animation:
        n = self.size
        rects = [QRect(i * n, spec["row"] * n, n, n) for i in range(spec["frames"])]
        if not rects or not all(sheet.rect().contains(r) for r in rects):
            raise SkinError(f"State '{name}' lies outside the sprite sheet")
        return Animation([sheet.copy(r) for r in rects], max(30, int(spec["ms"])),
                         bool(spec.get("loop", True)))

    def animation(self, state: str) -> Animation:
        return self.states.get(state, self.states["idle"])

    def icon(self) -> QIcon:
        """The robot in every size the taskbar and tray ask for."""
        image, out = self.animation("idle").frames[0], QIcon()
        for side in (16, 20, 24, 32, 40):
            out.addPixmap(QPixmap.fromImage(image.scaled(
                side, side, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation)))
        for scale in (1, 2, 4):
            out.addPixmap(self.pixmap("idle", 0, scale))
        return out

    def pixmap(self, state: str, frame: int, scale: int, flip: bool = False) -> QPixmap:
        key = (state, frame, scale, flip)
        if key not in self._cache:
            image = self.animation(state).frames[frame]
            if flip:
                image = image.transformed(QTransform().scale(-1, 1))
            side = self.size * scale
            self._cache[key] = QPixmap.fromImage(image.scaled(
                side, side, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation))
        return self._cache[key]
