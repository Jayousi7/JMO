from datetime import datetime, timedelta, timezone

import pytest

from jmo import db
from jmo.services.focus import FocusService, FocusState, FocusStats

TZ = timezone(timedelta(hours=5, minutes=17))


class World:
    def __init__(self):
        self.now = datetime(2026, 5, 4, 9, tzinfo=TZ)
        self.conn = db.connect(":memory:")
        self.focus = FocusService(self.conn, lambda: self.now)

    def wait(self, **delta):
        self.now += timedelta(**delta)
        return self.focus.tick()


@pytest.fixture
def world():
    return World()


def test_full_cycle(world):
    assert world.focus.state() == FocusState("idle", False, 0)
    assert world.focus.tick() is None
    assert world.focus.start() == FocusState("work", False, 1500)
    assert world.wait(minutes=24, seconds=59.5) is None
    assert world.focus.state().remaining_seconds == 1
    assert world.wait(seconds=0.5) == "work_done"
    assert world.focus.state() == FocusState("break", False, 300)
    assert world.wait(minutes=5) == "break_done"
    assert world.focus.state().phase == "idle"
    assert world.focus.today() == FocusStats(1, 25)


def test_late_ticks_use_real_times(world):
    world.focus.start(25, 5)
    assert world.wait(minutes=27) == "work_done"
    assert world.focus.state().remaining_seconds == 180
    world.focus.start(25, 5)
    assert world.wait(hours=2) == "work_done"
    assert world.focus.tick() == "break_done"
    assert world.focus.tick() is None


def test_pause_and_resume(world):
    world.focus.start(10, 0)
    world.wait(minutes=4)
    assert world.focus.pause() == FocusState("work", True, 360)
    assert world.wait(hours=3) is None
    assert world.focus.pause() == FocusState("work", True, 360)
    assert world.focus.resume() == world.focus.resume() == FocusState("work", False, 360)
    assert world.wait(minutes=6) == "work_done"
    assert world.focus.state().phase == "idle"  # no break wanted


def test_session_survives_restart(world):
    world.focus.start(25, 5)
    world.wait(minutes=10)
    world.focus = FocusService(world.conn, lambda: world.now)
    assert world.focus.state() == FocusState("work", False, 900)


def test_stop_discards_and_today_is_the_local_day(world):
    world.focus.start(25, 5)
    world.wait(minutes=10)
    assert world.focus.stop().phase == "idle"
    assert world.focus.stop().phase == "idle"
    assert world.focus.today() == FocusStats(0, 0)

    world.now = world.now.replace(hour=23, minute=30)
    world.focus.start(20, 0)
    assert world.wait(minutes=40) == "work_done"  # noticed after midnight, ended before it
    assert world.focus.today() == FocusStats(0, 0)
    world.focus.start(20, 0)
    world.wait(minutes=20)
    assert world.focus.today() == FocusStats(1, 20)


def test_invalid(world):
    for args in [(0,), (-5,), (25, -1), (1e9,), (float("nan"),), ("25",)]:
        with pytest.raises(ValueError):
            world.focus.start(*args)
    for call in (world.focus.pause, world.focus.resume):
        with pytest.raises(ValueError, match="No focus session"):
            call()
