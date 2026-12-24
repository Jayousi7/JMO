"""Small JSON settings file. Damaged or unknown values fall back to defaults."""

import json
import os
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

CLOCK = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


@dataclass
class Settings:
    x: int | None = None
    y: int | None = None
    scale: int = 3
    wander: bool = True
    top_bar: bool = True  # slide down when the mouse touches the top edge
    name: str = ""  # chosen by the user; the robot has none by default
    style: str = ""
    colors: dict[str, str] = field(default_factory=dict)  # part -> #rrggbb
    outfit: str = ""  # one of the skin's outfits, or none
    setup_done: bool = False
    theme: str = "system"  # system, light or dark
    ai_url: str = "http://127.0.0.1:1234/v1"
    ai_model: str = ""
    start_ai: bool = True  # only matters when ai_url is this PC and LM Studio is installed
    water_minutes: int = 60  # 0 turns a reminder off
    stretch_minutes: int = 90
    bedtime_on: bool = False
    bedtime: str = "23:00"
    quiet_from: str = "22:00"
    quiet_to: str = "08:00"
    briefing: bool = True  # what today holds, once a day
    briefing_from: str = "06:00"  # not earlier than this

    @classmethod
    def load(cls, path: Path) -> "Settings":
        out = cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return out
        if not isinstance(raw, dict):
            return out
        for f in fields(cls):
            value, default = raw.get(f.name), getattr(out, f.name)
            if type(value) is (int if f.name in ("x", "y") else type(default)):
                setattr(out, f.name, value)
        if out.x is None or out.y is None:
            out.x = out.y = None
        if out.scale not in (2, 3, 4, 5):
            out.scale = 3
        out.name = out.name[:24]
        if out.theme not in ("system", "light", "dark"):
            out.theme = "system"
        out.colors = {k: v for k, v in out.colors.items()
                      if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v)}
        for name in ("water_minutes", "stretch_minutes"):
            setattr(out, name, max(0, min(480, getattr(out, name))))
        for name in ("bedtime", "quiet_from", "quiet_to", "briefing_from"):
            if not CLOCK.fullmatch(getattr(out, name)):
                setattr(out, name, getattr(cls, name))
        return out

    def save(self, path: Path) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        os.replace(tmp, path)
