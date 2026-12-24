"""Shows the friendship: celebrates a new level at a calm moment and plays learned tricks."""

import sqlite3
import sys

from PySide6.QtCore import QObject, QTimer

from jmo.services.friendship import OUTFITS, TRICKS

CALM = ("idle", "roll", "sleep", *TRICKS)
LEARNED = {"stretch": "I learned to stretch!", "juggle": "I learned to juggle papers!",
           "spin": "I learned to spin!"}


class Friend(QObject):
    def __init__(self, desk, friendship):
        super().__init__(desk)
        self.desk, self.pet, self.friendship = desk, desk.pet, friendship
        self.pet.petted.connect(lambda: self._safely(friendship.pet))
        self._safely(self._practise)
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.tick)

    def start(self) -> None:
        self.timer.start()

    def tick(self) -> None:
        self._safely(self._check)

    def _safely(self, action) -> None:
        try:
            action()
        except sqlite3.Error as e:  # e.g. a briefly locked file: try again next second
            print(f"Could not update the friendship: {e}", file=sys.stderr)

    def _check(self) -> None:
        self.friendship.count()
        levels = self.friendship.new_levels()
        if levels and self._calm():
            self.friendship.celebrated()
            self._practise()
            self._celebrate(levels)

    def _practise(self) -> None:
        level = self.friendship.state().level
        self.pet.set_tricks([t for t, needed in TRICKS.items() if needed <= level])

    def _calm(self) -> bool:
        desk, bar = self.desk, self.desk.window
        if desk.ringing or desk.focus.state().phase == "work" or bar.blocked:
            return False
        if self.pet.behavior.state not in CALM or self.pet.dragging:
            return False
        if self.pet.isVisible():
            return not self.pet.bubble.isVisible()
        return bar.opened and not desk.status_hold and not bar.quick.text()

    def _celebrate(self, levels: range) -> None:
        skin = self.pet.skin
        outfits = [o for o, level in OUTFITS.items() if level in levels and o in skin.outfits]
        tricks = [t for t, level in TRICKS.items() if level in levels and t in skin.states]
        parts = [f"Friendship level {levels[-1]}!"]
        if outfits:
            word = "outfit" if len(outfits) == 1 else "outfits"
            parts.append(f"New {word}: {', '.join(outfits).lower()} (in Settings).")
        parts += [LEARNED[t] for t in tricks]
        if not outfits and not tricks:
            parts.append("I like it here.")
        text = " ".join(parts)
        self.pet.play(tricks[-1] if tricks else "happy", 6)
        if self.pet.isVisible():
            self.pet.say(text, 10000)
        else:  # the robot is in the bar
            self.desk._say(text)
