"""Draw the robot's sprite sheet and skin.json. One row per state, 48x48 px per frame."""

import json
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 48
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src/jmo/skins/robot"
ICONS = ROOT / "src/jmo/ui/icons"

INK = "#38203f"
PALE = "#f3e9f2"  # stands in for INK in the dark theme
GOLD, GOLD_HI, GOLD_LO = "#f5b32e", "#ffdc6e", "#cf7f22"
PLUM, PLUM_HI, PLUM_LO = "#74407a", "#a566a3", "#512b5b"
CORAL, CORAL_HI, CORAL_LIT = "#e8574f", "#ff9a85", "#ffe9a8"
LENS, LENS_RIM, WHITE = "#2f7f86", "#fff3d6", "#ffffff"
PAPER, PAPER_LO = "#fffaf0", "#bda9b8"
BLUSH, SWEAT = "#f58a5b", "#79cfe0"


@dataclass
class Pose:
    bob: int = 0  # body drop in px; the treads stay on the ground
    stick: tuple[int, int] = (0, 0)  # joystick knob offset
    eyes: str = "open"  # open, closed, happy, wide
    look: tuple[int, int] = (0, 0)
    look_right: tuple[int, int] | None = None  # the lenses can swivel separately
    tread: int = 0
    paper: int = 0
    lit: bool = False
    blush: bool = False
    fx: str = ""
    step: int = 0


def draw_eye(d, cx, cy, kind, look):
    if kind == "closed":
        d.line((cx - 3, cy + 1, cx + 3, cy + 1), fill=INK)
        return
    if kind == "happy":
        d.line((cx - 3, cy + 1, cx, cy - 2), fill=INK)
        d.line((cx, cy - 2, cx + 3, cy + 1), fill=INK)
        return
    r = 5 if kind == "wide" else 4
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=LENS_RIM, outline=INK)
    x, y = cx + look[0], cy + look[1]
    p = 1 if kind == "wide" else 2
    d.ellipse((x - p, y - p, x + p, y + p), fill=LENS)
    d.point((x, y), fill=INK)
    d.point((x - 1, y - 1), fill=WHITE)


def draw_tread(d, x0, x1, phase):
    d.rounded_rectangle((x0, 38, x1, 46), 3, fill=PLUM, outline=INK)
    d.line((x0 + 3, 39, x1 - 3, 39), fill=PLUM_HI)
    for x in range(x0 + 2, x1 - 1):
        if (x - phase) % 4 == 0:
            d.line((x, 44, x, 45), fill=PLUM_LO)
    for cx in (x0 + 4, x1 - 4):
        d.rectangle((cx - 1, 41, cx, 42), fill=GOLD)


def draw_fx(d, p):
    s = p.step
    if p.fx == "zzz":
        for i in range(2):
            x, y = 34 + i * 6, 12 - i * 6 - s % 2
            n = 3 + i
            d.line((x, y, x + n, y), fill=PLUM_HI)
            d.line((x + n, y, x, y + n), fill=PLUM_HI)
            d.line((x, y + n, x + n, y + n), fill=PLUM_HI)
    elif p.fx == "sparkle":
        for i, (x, y) in enumerate(((6, 12), (41, 9), (11, 5), (37, 15))):
            r = 2 if (i + s) % 2 else 1
            d.line((x - r, y, x + r, y), fill=GOLD_HI)
            d.line((x, y - r, x, y + r), fill=GOLD_HI)
            d.point((x, y), fill=WHITE)
    elif p.fx == "sweat":
        y = 11 + s % 3
        d.point((38, y), fill=SWEAT)
        d.rectangle((37, y + 1, 39, y + 3), fill=SWEAT)
    elif p.fx == "dots":
        for i in range(s // 2 % 4):
            d.rectangle((34 + i * 4, 9, 35 + i * 4, 10), fill=PLUM_HI)
    elif p.fx == "ring":
        r = s % 2
        for side in (-1, 1):
            x = 24 + side * (14 + r * 2)
            d.line((x, 6, x + side * 3, 4), fill=CORAL)
            d.line((x, 10, x + side * 4, 10), fill=CORAL)


PALETTE = {
    "body": [GOLD, GOLD_HI, GOLD_LO],
    "trim": [PLUM, PLUM_HI, PLUM_LO],
    "button": [CORAL, CORAL_HI],
    "eyes": [LENS],
}
STYLES = ("Joystick", "Propeller", "Sprout")


def draw_topper(d, style, x, y, step):
    if style == "Propeller":
        w = (8, 5, 2, 5)[step % 4]
        d.rectangle((x - w - 1, y - 2, x + w + 1, y + 1), fill=INK)
        d.rectangle((x - w, y - 1, x + w, y), fill=CORAL)
        d.rectangle((x - 1, y - 3, x + 1, y + 2), fill=PLUM_HI, outline=INK)
    elif style == "Sprout":
        d.ellipse((x - 8, y - 4, x, y + 1), fill=PLUM_HI, outline=INK)
        d.ellipse((x, y - 6, x + 8, y - 1), fill=PLUM_HI, outline=INK)
        d.line((x - 5, y - 1, x - 2, y - 1), fill=PLUM)
        d.line((x + 3, y - 3, x + 6, y - 3), fill=PLUM)
    else:
        d.ellipse((x - 4, y - 4, x + 4, y + 4), fill=PLUM, outline=INK)
        d.rectangle((x - 2, y - 2, x - 1, y - 1), fill=PLUM_HI)


def draw(p: Pose, style: str = "Joystick", index: int = 0) -> Image.Image:
    im = Image.new("RGBA", (SIZE, SIZE))
    d = ImageDraw.Draw(im)
    b = p.bob
    draw_tread(d, 5, 21, p.tread)
    draw_tread(d, 25, 41, p.tread)

    # Joystick mood antenna
    kx, ky = 23 + p.stick[0], 8 + b + p.stick[1]
    d.line((23, 17 + b, kx, ky), fill=INK, width=4)
    d.line((23, 17 + b, kx, ky), fill=PLUM_HI, width=2)
    draw_topper(d, style, kx, ky, 0 if p.fx == "zzz" else index)
    d.rounded_rectangle((16, 15 + b, 30, 19 + b), 2, fill=PLUM_LO, outline=INK)

    # Big side button
    d.rounded_rectangle((39, 23 + b, 45, 33 + b), 2, fill=INK)
    d.rectangle((40, 24 + b, 43, 32 + b), fill=CORAL_LIT if p.lit else CORAL)
    d.line((43, 25 + b, 43, 28 + b), fill=WHITE if p.lit else CORAL_HI)

    # Chunky bevelled chassis
    t, u = 18 + b, 39 + b
    d.polygon(((7, t), (36, t), (40, t + 4), (40, u - 3), (37, u), (6, u), (3, u - 3), (3, t + 4)),
              fill=GOLD, outline=INK)
    d.line((8, t + 1, 35, t + 1), fill=GOLD_HI)
    d.line((8, t + 2, 35, t + 2), fill=GOLD_HI)
    d.line((4, t + 5, 4, u - 4), fill=GOLD_HI)
    d.rectangle((6, u - 2, 37, u - 1), fill=GOLD_LO)
    d.line((39, t + 5, 39, u - 4), fill=GOLD_LO)
    for x in (6, 36):
        d.point((x, u - 4), fill=GOLD_LO)

    draw_eye(d, 13, 27 + b, p.eyes, p.look)
    draw_eye(d, 30, 27 + b, p.eyes, p.look_right or p.look)
    if p.blush:
        d.rectangle((6, 32 + b, 9, 33 + b), fill=BLUSH)
        d.rectangle((33, 32 + b, 36, 33 + b), fill=BLUSH)

    # Printer-slot mouth
    d.rectangle((16, 33 + b, 27, 35 + b), fill=INK)
    d.line((17, 34 + b, 26, 34 + b), fill=PLUM_LO)
    if p.paper:
        end = min(34 + b + p.paper, 47)
        d.rectangle((17, 34 + b, 26, end), fill=PAPER, outline=INK)
        for y in range(end - 2, 35 + b, -2):
            d.line((19, y, 24 if y % 4 else 22, y), fill=PAPER_LO)
    draw_fx(d, p)
    return im


CIRCLE = [(-5, 1), (-4, -1), (0, -3), (4, -1), (5, 1), (4, 3), (0, 4), (-4, 3)]
STATES = {
    "idle": (260, True, [
        Pose(), Pose(bob=1), Pose(look=(1, 0)), Pose(bob=1, look=(1, 0), look_right=(-1, 0)),
        Pose(), Pose(bob=1, eyes="closed"), Pose(look=(-1, 0)), Pose(bob=1),
    ]),
    "roll": (110, True, [
        Pose(bob=i % 2, stick=(-3 - i % 2, 1), look=(2, 0), tread=i) for i in range(4)
    ]),
    "sleep": (620, True, [
        Pose(bob=1 + i // 2, stick=(-9, 5 + i // 2), eyes="closed", fx="zzz", step=i)
        for i in range(4)
    ]),
    "happy": (120, True, [
        Pose(bob=(0, -2, -3, -1)[i], stick=((-5, 1), (0, 0), (5, 1), (0, 0))[i],
             eyes="happy", blush=True, fx="sparkle", step=i) for i in range(4)
    ]),
    "flustered": (130, True, [
        Pose(bob=i % 2, stick=((-3, 1), (3, 1))[i % 2], eyes="wide", blush=True,
             look=(-1, 1), look_right=(1, -1), fx="sweat", step=i) for i in range(4)
    ]),
    "thinking": (150, True, [
        Pose(stick=CIRCLE[i], look=(0, -2), look_right=(1, -1), fx="dots", step=i)
        for i in range(8)
    ]),
    "print": (170, False, [
        Pose(bob=i % 2, stick=(0, i % 2), look=(1, 1), look_right=(-1, 1), paper=n)
        for i, n in enumerate((0, 3, 5, 7, 9, 11, 12, 12))
    ]),
    "alarm": (120, True, [
        Pose(bob=-(i % 2), stick=((-6, 1), (6, 1))[i % 2], eyes="wide", lit=i % 2 == 0,
             fx="ring", step=i) for i in range(4)
    ]),
    "listening": (240, True, [
        Pose(stick=(4 + i % 2, 1), look=(1, 0), look_right=(1, (0, -1)[i % 2])) for i in range(4)
    ]),
    "proud": (200, True, [
        Pose(bob=-(i % 2), eyes="happy", paper=8, fx="sparkle", step=i) for i in range(4)
    ]),
    "dance": (150, True, [
        Pose(bob=(0, -2, 0, -2)[i % 4], stick=((-6, 1), (0, -1), (6, 1), (0, -1))[i % 4],
             eyes="happy", tread=i, blush=True) for i in range(8)
    ]),
    "oops": (220, True, [
        Pose(bob=1, stick=(-7, 4), look=((-2, 1), (2, 1))[i // 2], blush=True, fx="sweat", step=i)
        for i in range(4)
    ]),
}


# 16x16 icons for the bar. GOLD is swapped for the user's color when shown.
def tasks_icon(d):
    for y in (2, 9):
        d.rectangle((1, y, 5, y + 4), fill=GOLD, outline=INK)
        d.line((8, y + 1, 14, y + 1), fill=INK)
        d.line((8, y + 3, 11, y + 3), fill=INK)


def settings_icon(d):
    for y, x in ((3, 9), (8, 4), (13, 10)):
        d.line((1, y, 14, y), fill=INK)
        d.rectangle((x, y - 2, x + 3, y + 2), fill=GOLD, outline=INK)


GLYPHS = {"tasks": tasks_icon, "settings": settings_icon}


def draw_icons():
    """Tiny arrows and a tick for the form controls."""
    ICONS.mkdir(parents=True, exist_ok=True)
    for name in ("up", "down", "up_dark", "down_dark"):
        ink = PALE if name.endswith("_dark") else INK
        im = Image.new("RGBA", (9, 5))
        d = ImageDraw.Draw(im)
        for y in range(5):
            half = y if name.startswith("up") else 4 - y
            d.line((4 - half, y, 4 + half, y), fill=ink)
        im.save(ICONS / f"{name}.png")
    for name, x in (("knob_off", 1), ("knob_off_dark", 1), ("knob_on", 21)):
        im = Image.new("RGBA", (34, 16))
        ImageDraw.Draw(im).ellipse((x, 2, x + 11, 13), fill=PALE if "dark" in name else INK)
        im.save(ICONS / f"{name}.png")
    for name, paint in GLYPHS.items():
        im = Image.new("RGBA", (16, 16))
        paint(ImageDraw.Draw(im))
        im.save(ICONS / f"{name}.png")
    im = Image.new("RGBA", (12, 12))
    ImageDraw.Draw(im).line((2, 6, 5, 9, 10, 3), fill=INK, width=2)
    im.save(ICONS / "tick.png")


def main():
    draw_icons()
    OUT.mkdir(parents=True, exist_ok=True)
    cols = max(len(frames) for _, _, frames in STATES.values())
    meta = {"name": "Robot", "sheet": "joystick.png", "frame_size": SIZE,
            "styles": {s: f"{s.lower()}.png" for s in STYLES}, "palette": PALETTE, "states": {}}
    for row, (name, (ms, loop, poses)) in enumerate(STATES.items()):
        meta["states"][name] = {"row": row, "frames": len(poses), "ms": ms, "loop": loop}
    for style in STYLES:
        sheet = Image.new("RGBA", (cols * SIZE, len(STATES) * SIZE))
        for row, (_, _, poses) in enumerate(STATES.values()):
            for col, pose in enumerate(poses):
                sheet.paste(draw(pose, style, col), (col * SIZE, row * SIZE))
        sheet.save(OUT / f"{style.lower()}.png")
    (OUT / "skin.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
