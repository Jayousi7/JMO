"""JMO in the Start menu (or a Linux app menu) and on the desktop, with the user's own robot.

A shortcut carries JMO's mark, and one without it is never changed or removed. Icon files stay
in the data folder afterwards, because a copy pinned to the taskbar may still use one.
"""

import hashlib
import re
import struct
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QStandardPaths, Qt
from PySide6.QtGui import QImage, QPainter

import jmo
from jmo.platform import autostart, winlink
from jmo.platform.winlink import Link

MARK = "JMO, your desktop robot"
APP_ID = "JMO.Desktop"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
WINDOWS = sys.platform == "win32"


def usual_places() -> dict[str, Path]:
    """Name to show -> file. Qt knows about moved and translated folders."""
    where = QStandardPaths.StandardLocation
    menu = QStandardPaths.writableLocation(where.ApplicationsLocation)
    desktop = QStandardPaths.writableLocation(where.DesktopLocation)
    file = "JMO.lnk" if WINDOWS else "jmo.desktop"
    return {("Start menu" if WINDOWS else "App menu"): Path(menu, file),
            "Desktop": Path(desktop, file)}


def picture(skin, side: int) -> QImage:
    """The robot, smooth when small and in whole pixels when large."""
    image, times = skin.animation("idle").frames[0], side // skin.size
    size = skin.size * times or side
    how = Qt.TransformationMode
    image = image.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                         how.FastTransformation if times else how.SmoothTransformation)
    out = QImage(side, side, QImage.Format.Format_ARGB32)
    out.fill(0)
    painter = QPainter(out)
    painter.drawImage((side - image.width()) // 2, (side - image.height()) // 2, image)
    painter.end()
    return out


def png(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def ico(skin) -> bytes:
    """Windows wants plain bitmaps for the small sizes and takes a PNG for the largest."""
    head, body = struct.pack("<3H", 0, 1, len(SIZES)), b""
    start = len(head) + 16 * len(SIZES)
    for side in SIZES:
        image = picture(skin, side)
        if side == 256:
            data = png(image)
        else:
            pixels, row = bytes(image.constBits()), side * 4
            mask = bytes((side + 31) // 32 * 4 * side)
            data = struct.pack("<IiiHHIIiiII", 40, side, side * 2, 1, 32, 0, 0, 0, 0, 0, 0)
            data += b"".join(pixels[y * row:(y + 1) * row] for y in reversed(range(side))) + mask
        head += struct.pack("<4B2H2I", side % 256, side % 256, 0, 0, 1, 32, len(data),
                            start + len(body))
        body += data
    return head + body


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\n", "\\n")


def write_entry(path: Path, link: Link, command: list[str]) -> None:
    line = _escape(" ".join(autostart._quote(a) for a in command))
    path.write_text(f"[Desktop Entry]\nType=Application\nName=JMO\nComment={MARK}\n"
                    f"Exec={line}\nPath={_escape(link.folder)}\nIcon={_escape(link.icon)}\n"
                    f"X-JMO-Target={_escape(link.target)}\n", encoding="utf-8")
    path.chmod(0o755)  # desktops only start a file that may be run


def read_entry(path: Path) -> Link:
    lines = (s.partition("=") for s in path.read_text(encoding="utf-8").splitlines())
    values = {k: re.sub(r"\\(.)", lambda m: "\n" if m[1] == "n" else m[1], v) for k, _, v in lines}
    return Link(values.get("X-JMO-Target", ""), "", values.get("Path", ""),
                values.get("Icon", ""), values.get("Comment", ""))


class Shortcuts:
    """Every method that changes something raises OSError if the system refuses."""

    def __init__(self, data: Path, places: dict[str, Path] | None = None, command=None):
        self.icons = data / "icons"
        self.places = places or usual_places()
        self.command = command or autostart.command

    def _read(self, place: str) -> Link | None:
        """The shortcut there, if JMO made it."""
        path = self.places[place]
        try:
            if not path.is_file():
                return None
            link = winlink.read(path) if WINDOWS else read_entry(path)
        except (OSError, UnicodeDecodeError):
            return None
        return link if link.comment == MARK else None

    def made(self, place: str) -> bool:
        return self._read(place) is not None

    def add(self, place: str, skin) -> None:
        if self.places[place].exists() and not self.made(place):
            raise FileExistsError("There is already something called JMO there that I didn't make.")
        self._write(place, self._icon(skin))

    def remove(self, place: str) -> None:
        if self.made(place):
            self.places[place].unlink()

    def refresh(self, skin) -> None:
        """Give existing shortcuts the current look, and mend those to a moved app folder."""
        for place in self.places:
            if link := self._read(place):
                gone = not Path(link.target).exists() or not Path(link.folder).exists()
                icon = self._icon(skin)
                if gone:
                    self._write(place, icon)
                elif link.icon != icon:
                    self._write(place, icon, link)

    def _icon(self, skin) -> str:
        """A new file name for every look, because Windows remembers icons by name."""
        data = ico(skin) if WINDOWS else png(picture(skin, 256))
        name = f"jmo-{hashlib.sha256(data).hexdigest()[:12]}{'.ico' if WINDOWS else '.png'}"
        path = self.icons / name
        if not path.exists():
            self.icons.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return str(path)

    def _write(self, place: str, icon: str, old: Link | None = None) -> None:
        path, command = self.places[place], self.command()
        path.parent.mkdir(parents=True, exist_ok=True)
        if not WINDOWS and old:  # only the picture changes; Exec stays as it is
            lines = path.read_text(encoding="utf-8").splitlines()
            path.write_text("\n".join(f"Icon={_escape(icon)}" if s.startswith("Icon=") else s
                                      for s in lines) + "\n", encoding="utf-8")
            return
        if old:
            link = Link(old.target, old.arguments, old.folder, icon, MARK)
        else:
            frozen = getattr(sys, "frozen", False)
            # From source, start in the folder that holds the jmo package so -m finds it.
            folder = Path(command[0]).parent if frozen else Path(jmo.__file__).parents[1]
            link = Link(command[0], subprocess.list2cmdline(command[1:]), str(folder), icon, MARK)
        if WINDOWS:
            winlink.write(path, link, APP_ID)
        else:
            write_entry(path, link, command)
