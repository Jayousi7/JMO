"""Decides what the robot does. No Qt, so it is easy to test."""

import random

SLEEP_AFTER = 240.0
PET_WINDOW = 3.0


class Behavior:
    def __init__(self, now: float, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.state = "idle"
        self.direction = 1
        self.until: float | None = None
        self.last_touch = now
        self.pets: list[float] = []
        self.tricks: dict[str, float] = {}  # what it can do when idle -> seconds
        self._plan_roll(now)
        self._plan_trick(now)

    def _plan_roll(self, now: float) -> None:
        self.next_roll = now + self.rng.uniform(12, 35)

    def _plan_trick(self, now: float) -> None:
        self.next_trick = now + self.rng.uniform(45, 110)

    def play(self, state: str, now: float, seconds: float | None = 2.5) -> None:
        """Show a state; seconds=None keeps it until something else happens."""
        self.state = state
        self.until = None if seconds is None else now + seconds

    def touch(self, now: float) -> None:
        self.last_touch = now
        if self.state in ("sleep", "roll", *self.tricks):
            self.play("idle", now, None)
        self._plan_roll(now)

    def pet(self, now: float) -> str:
        self.touch(now)
        self.pets = [t for t in self.pets if now - t < PET_WINDOW] + [now]
        self.play("flustered" if len(self.pets) >= 4 else "happy", now)
        return self.state

    def turn(self) -> None:
        self.direction *= -1

    def tick(self, now: float, wander: bool, quiet: bool = False) -> None:
        if self.until is not None and now >= self.until:
            self.play("idle", now, None)
            self._plan_roll(now)
        if self.state == "roll" and not wander:
            self.play("idle", now, None)
        if quiet:
            self._plan_trick(now)
        if self.state != "idle":
            return
        if now - self.last_touch >= SLEEP_AFTER:
            self.play("sleep", now, None)
        elif self.tricks and now >= self.next_trick:
            trick = self.rng.choice(list(self.tricks))
            self.play(trick, now, self.tricks[trick])
            self._plan_trick(now)
        elif wander and now >= self.next_roll:
            self.direction = self.rng.choice((-1, 1))
            self.play("roll", now, self.rng.uniform(2, 5))
