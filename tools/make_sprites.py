"""Draw the robot's sprite sheet and skin.json. One row per state, 48x48 px per frame."""

import json
import math
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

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
    turn: int = 0  # degrees around its own axis; 0 faces the user
    struts: bool = False  # stands up on its suspension


MIDDLE, RADIUS = 21.5, 19  # the chassis seen from above, for turning


def around(x, turn):
    """Where a point on the front goes after a turn, and how much it still faces us (-1 to 1)."""
    angle = math.asin((x - MIDDLE) / RADIUS) + math.radians(turn)
    return round(MIDDLE + RADIUS * math.sin(angle)), math.cos(angle)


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
    elif p.fx == "juggle":
        for i in range(3):
            a = 2 * math.pi * (s / 8 + i / 3)
            x, y = round(22 + 16 * math.cos(a)), round(9 + 7 * math.sin(a))
            d.rectangle((x - 3, y - 2, x + 3, y + 2 + i % 2), fill=PAPER, outline=INK)
            d.line((x - 1, y, x + 1, y), fill=PAPER_LO)


def draw_paper(d, p):
    if p.paper:
        end = min(34 + p.bob + p.paper, 47)
        d.rectangle((17, 34 + p.bob, 26, end), fill=PAPER, outline=INK)
        for y in range(end - 2, 35 + p.bob, -2):
            d.line((19, y, 24 if y % 4 else 22, y), fill=PAPER_LO)


def chassis(b):
    t, u = 18 + b, 39 + b
    return (7, t), (36, t), (40, t + 4), (40, u - 3), (37, u), (6, u), (3, u - 3), (3, t + 4)


def draw_turned(im, p):
    """Eyes, mouth, side button and back vents while the robot turns."""
    b, layer = p.bob, Image.new("RGBA", (SIZE, SIZE))
    d = ImageDraw.Draw(layer)
    for x in (13, 30):
        at, facing = around(x, p.turn)
        if facing > 0.25:
            draw_eye(d, at, 27 + b, p.eyes, p.look)
    at, facing = around(MIDDLE, p.turn)
    half = round(6 * abs(facing))
    if facing > 0.25:
        d.rectangle((at - half, 33 + b, at + half - 1, 35 + b), fill=INK)
    elif facing < -0.25:
        at = round(2 * MIDDLE) - at
        for y in range(25 + b, 35 + b, 3):
            d.line((at - half, y, at + half - 1, y), fill=GOLD_LO, width=2)
    at, facing = around(MIDDLE + RADIUS, p.turn)
    if facing > 0.25:
        d.rounded_rectangle((at - 3, 23 + b, at + 2, 33 + b), 2, fill=INK)
        d.rectangle((at - 2, 24 + b, at + 1, 32 + b), fill=CORAL)
    inside = Image.new("L", (SIZE, SIZE))
    ImageDraw.Draw(inside).polygon(chassis(b), fill=255, outline=0)
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), inside))
    im.alpha_composite(layer)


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
    if p.struts:
        for x in (11, 30):
            d.rectangle((x, 36 + b, x + 4, 40), fill=PLUM_LO, outline=INK)

    # Joystick mood antenna
    kx, ky = 23 + p.stick[0], 8 + b + p.stick[1]
    d.line((23, 17 + b, kx, ky), fill=INK, width=4)
    d.line((23, 17 + b, kx, ky), fill=PLUM_HI, width=2)
    draw_topper(d, style, kx, ky, 0 if p.fx == "zzz" else index)
    d.rounded_rectangle((16, 15 + b, 30, 19 + b), 2, fill=PLUM_LO, outline=INK)

    # Big side button
    if p.turn == 0:
        d.rounded_rectangle((39, 23 + b, 45, 33 + b), 2, fill=INK)
        d.rectangle((40, 24 + b, 43, 32 + b), fill=CORAL_LIT if p.lit else CORAL)
        d.line((43, 25 + b, 43, 28 + b), fill=WHITE if p.lit else CORAL_HI)
    elif p.turn == 180:
        d.rectangle((0, 24 + b, 3, 32 + b), fill=CORAL, outline=INK)

    # Chunky bevelled chassis
    t, u = 18 + b, 39 + b
    d.polygon(chassis(b), fill=GOLD, outline=INK)
    d.line((8, t + 1, 35, t + 1), fill=GOLD_HI)
    d.line((8, t + 2, 35, t + 2), fill=GOLD_HI)
    d.line((4, t + 5, 4, u - 4), fill=GOLD_HI)
    d.rectangle((6, u - 2, 37, u - 1), fill=GOLD_LO)
    d.line((39, t + 5, 39, u - 4), fill=GOLD_LO)
    for x in (6, 36):
        d.point((x, u - 4), fill=GOLD_LO)

    if p.turn:
        draw_turned(im, p)
        draw_fx(d, p)
        return im
    draw_eye(d, 13, 27 + b, p.eyes, p.look)
    draw_eye(d, 30, 27 + b, p.eyes, p.look_right or p.look)
    if p.blush:
        d.rectangle((6, 32 + b, 9, 33 + b), fill=BLUSH)
        d.rectangle((33, 32 + b, 36, 33 + b), fill=BLUSH)

    # Printer-slot mouth
    d.rectangle((16, 33 + b, 27, 35 + b), fill=INK)
    d.line((17, 34 + b, 26, 34 + b), fill=PLUM_LO)
    draw_paper(d, p)
    draw_fx(d, p)
    return im


# Outfits: drawn on their own see-through sheets that lie on top of any style. Their colors are
# not in PALETTE, so they keep them whatever color the robot has.
RED, RED_HI, RED_LO = "#d8434e", "#f47c78", "#9c2b45"
TEAL, TEAL_HI, TEAL_LO = "#2fa39a", "#74d6c4", "#1f6f74"
BLUE, BLUE_HI, BLUE_LO = "#4f6fd0", "#8fa9f2", "#35478f"
CREAM, YELLOW, LEAF, LEAF_LO = "#fff1dc", "#ffd34f", "#6cb35a", "#3f7f4a"
STEEL, STEEL_HI = "#4a4f66", "#8b93ad"


def scarf(d, p):
    y = 36 + p.bob
    at, facing = around(31, p.turn)
    if facing > 0.25:  # the hanging end, swaying a little
        end, sway = min(y + 10, 46), p.bob % 2
        d.polygon(((at - 3, y + 2), (at + 3, y + 2), (at + 3 + sway, end), (at - 3 + sway, end)),
                  fill=RED, outline=INK)
        d.line((at - 2 + sway, end - 3, at + 2 + sway, end - 3), fill=CREAM)
    d.rounded_rectangle((2, y, 41, y + 5), 2, fill=RED, outline=INK)
    d.line((4, y + 1, 39, y + 1), fill=RED_HI)
    d.line((4, y + 4, 39, y + 4), fill=RED_LO)
    for x in range(4, 40):
        if (math.degrees(math.asin((x - MIDDLE) / RADIUS)) - p.turn) % 45 < 9:
            d.line((x, y + 1, x, y + 4), fill=CREAM)
    if facing > 0.25:
        d.rounded_rectangle((at - 4, y - 1, at + 3, y + 5), 2, fill=RED, outline=INK)
        d.line((at - 2, y, at + 1, y), fill=RED_HI)


def bow_tie(d, p):
    at, facing = around(22, p.turn)
    if facing < 0.25:
        return
    y, w = 39 + p.bob, round(8 * facing)
    for side in (-1, 1):
        d.polygon(((at, y), (at + side * w, y - 4), (at + side * w, y + 4)), fill=TEAL, outline=INK)
        d.line((at + side * (w - 1), y - 2, at + side * (w - 1), y + 2), fill=TEAL_HI)
    d.rectangle((at - 2, y - 2, at + 2, y + 2), fill=TEAL_LO, outline=INK)


def headphones(d, p):
    b, spread = p.bob, abs(math.cos(math.radians(p.turn)))
    half = round(20 * spread)
    box = (22 - half, 13 + b, 21 + half, 45 + b)
    if half > 3:
        d.arc((box[0] - 1, box[1] - 1, box[2] + 1, box[3] + 1), 180, 360, fill=INK, width=5)
        d.arc(box, 180, 360, fill=STEEL, width=3)
        d.arc((box[0] + 1, box[1], box[2] - 1, box[3]), 215, 325, fill=STEEL_HI, width=1)
    else:
        d.rectangle((19, 12 + b, 24, 24 + b), fill=STEEL, outline=INK)
    for x in (-1, 1):
        at, facing = around(MIDDLE + x * RADIUS, p.turn)
        if facing < -0.25 and half > 3:  # this end goes down behind the chassis
            d.rectangle((at - 7, 18 + b, at + 7, 45 + b), fill=(0, 0, 0, 0))
        if facing > 0.25:
            w = round(6 * facing)
            d.ellipse((at - w, 21 + b, at + w, 33 + b), fill=TEAL, outline=INK)
            d.ellipse((at - w + 2, 24 + b, at + w - 2, 30 + b), fill=TEAL_HI)
        elif abs(facing) < 0.1:  # at the side, seen from its edge
            left = 0 if at < MIDDLE else 38
            d.rounded_rectangle((left, 21 + b, left + 5, 33 + b), 2, fill=TEAL, outline=INK)
            d.line((left + 2, 23 + b, left + 2, 29 + b), fill=TEAL_HI)


def flower_crown(d, p):
    y = 18 + p.bob
    d.rounded_rectangle((4, y - 1, 39, y + 2), 1, fill=LEAF, outline=INK)
    for x in range(6, 38, 4):
        d.point((x, y + 1), fill=LEAF_LO)
    for i in range(10):
        angle = math.radians(i * 36 + p.turn)
        if math.cos(angle) < 0.2:
            continue
        x, up = round(MIDDLE + 17 * math.sin(angle)), y - i % 2
        petal, heart = ((RED_HI, YELLOW), (CREAM, YELLOW), (BLUE_HI, CREAM))[min(i, 10 - i) % 3]
        d.ellipse((x - 3, up - 3, x + 3, up + 3), fill=petal, outline=INK)
        d.rectangle((x - 1, up - 1, x + 1, up + 1), fill=heart)


def party_hat(d, p):
    """On the left corner of the head, so it leaves room for every kind of antenna."""
    angle = math.radians(p.turn - 62)
    x, facing = round(MIDDLE + 13 * math.sin(angle)), math.cos(angle)
    y = 20 + p.bob
    tip = x + round(3.4 * math.sin(angle)) + round(p.stick[0] / 3)
    d.polygon(((tip, y - 13), (x - 7, y), (x + 6, y)), fill=BLUE, outline=INK)
    d.line((tip, y - 10, x - 4, y - 2), fill=BLUE_HI, width=2)
    d.line((tip + 1, y - 8, x + 1, y - 5), fill=YELLOW)
    d.line((tip - 1, y - 5, x + 3, y - 2), fill=YELLOW)
    d.ellipse((tip - 2, y - 15, tip + 2, y - 11), fill=RED_HI, outline=INK)
    if facing < 0:  # standing behind the front edge
        d.rectangle((0, y - 2, SIZE, SIZE), fill=(0, 0, 0, 0))


def cape(d, p):
    b, sway = p.bob, p.step % 2
    hem = min(44 + b // 2, 45)
    # The sides stick out from behind the robot; dress() cuts away what it hides.
    d.polygon(((5, 20 + b), (0, hem - sway), (6, hem), (37, hem), (46, hem - sway), (39, 20 + b)),
              fill=BLUE_LO, outline=INK)


def cape_front(d, p):
    b = p.bob
    for x in range(3, 41):  # the cloth covers everything but the front
        angle = math.degrees(math.asin((x - MIDDLE) / RADIUS))
        away = (angle - p.turn + 180) % 360 - 180
        if abs(away) < 62:
            continue
        cut = max(0, 7 - x, x - 36)
        color = INK if abs(away) < 67 else (BLUE, BLUE, BLUE_HI, BLUE_LO)[int(away % 360 // 12) % 4]
        d.line((x, 18 + b + cut, x, 40 + b), fill=color)
        d.point(((x, 18 + b + cut), (x, 40 + b)), fill=INK)
    for x in (3, 40):
        d.line((x, 22 + b, x, 40 + b), fill=INK)
    at, facing = around(MIDDLE, p.turn)
    d.rectangle((6, 17 + b, 37, 20 + b), fill=BLUE, outline=INK)
    d.line((7, 18 + b, 36, 18 + b), fill=BLUE_HI)
    if facing > 0.25:
        d.ellipse((at - 3, 16 + b, at + 3, 22 + b), fill=YELLOW, outline=INK)
        d.point((at - 1, 18 + b), fill=WHITE)


OUTFITS = {"Scarf": scarf, "Bow tie": bow_tie, "Headphones": headphones,
           "Flower crown": flower_crown, "Party hat": party_hat, "Tiny cape": cape_front}


def dress(p: Pose, name: str) -> Image.Image:
    """One outfit for one pose, without the robot."""
    im = Image.new("RGBA", (SIZE, SIZE))
    d = ImageDraw.Draw(im)
    if name == "Tiny cape":
        cape(d, p)
        shape = draw(p).getchannel("A").point(lambda a: 255 if a else 0)
        im.paste((0, 0, 0, 0), mask=shape)
    OUTFITS[name](d, p)
    front = Image.new("RGBA", (SIZE, SIZE))  # printed paper and effects stay in front
    if not p.turn:
        draw_paper(ImageDraw.Draw(front), p)
    draw_fx(ImageDraw.Draw(front), p)
    im.paste((0, 0, 0, 0), mask=front.getchannel("A"))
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
    # Learned as the friendship grows
    "stretch": (200, True, [
        Pose(bob=b, stick=stick, eyes=eyes, struts=True, blush=eyes == "happy")
        for b, stick, eyes in (
            (1, (0, 0), "open"), (2, (0, 1), "closed"), (2, (0, 1), "closed"),
            (-2, (0, 0), "closed"), (-5, (-3, 3), "closed"), (-5, (3, 3), "closed"),
            (-5, (-3, 3), "closed"), (-1, (0, 0), "happy"))
    ]),
    "juggle": (130, True, [
        Pose(bob=i % 2, stick=((-2, 2), (2, 2))[i // 4], blush=True, fx="juggle", step=i,
             look=((1, -2), (0, -2), (-1, -2), (-2, -1), (-1, -2), (0, -2), (1, -2), (2, -1))[i])
        for i in range(8)
    ]),
    "spin": (110, True, [
        Pose(bob=-(i % 2), eyes="happy", turn=i * 45, tread=i, step=i) for i in range(8)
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
            "styles": {s: f"{s.lower()}.png" for s in STYLES}, "palette": PALETTE,
            "outfits": {o: f"{o.lower().replace(' ', '_')}.png" for o in OUTFITS}, "states": {}}
    for row, (name, (ms, loop, poses)) in enumerate(STATES.items()):
        meta["states"][name] = {"row": row, "frames": len(poses), "ms": ms, "loop": loop}
    for name, file in meta["outfits"].items():
        sheet = Image.new("RGBA", (cols * SIZE, len(STATES) * SIZE))
        for row, (_, _, poses) in enumerate(STATES.values()):
            for col, pose in enumerate(poses):
                sheet.paste(dress(pose, name), (col * SIZE, row * SIZE))
        sheet.save(OUT / file)
    for style in STYLES:
        sheet = Image.new("RGBA", (cols * SIZE, len(STATES) * SIZE))
        for row, (_, _, poses) in enumerate(STATES.values()):
            for col, pose in enumerate(poses):
                sheet.paste(draw(pose, style, col), (col * SIZE, row * SIZE))
        sheet.save(OUT / f"{style.lower()}.png")
    (OUT / "skin.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
