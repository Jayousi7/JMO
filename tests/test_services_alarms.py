import io
import struct
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from jmo import db
from jmo.services import alarms as module
from jmo.services import local_zone
from jmo.services.alarms import AlarmsService
from jmo.services.tasks import TasksService


def make_zone(key, rule):
    """A real ZoneInfo from a POSIX rule, so these tests do not need tzdata."""
    header = b"TZif2" + bytes(15) + struct.pack(">6l", 0, 0, 0, 0, 1, 4)
    body = struct.pack(">lbB", 0, 0, 0) + b"UTC\0"
    return ZoneInfo.from_file(io.BytesIO((header + body) * 2 + f"\n{rule}\n".encode()), key)


NY = make_zone("America/New_York", "EST5EDT,M3.2.0,M11.1.0")


def ny(month, day, hour=0, minute=0, second=0, fold=0):
    return datetime(2026, month, day, hour, minute, second, tzinfo=NY, fold=fold)


class World:
    def __init__(self, path):
        self.path, self.now = path, ny(5, 4, 9)  # a Monday
        self.restart()

    def restart(self, tz=NY):
        if hasattr(self, "conn"):
            self.conn.close()
        self.conn = db.connect(self.path)
        self.alarms = AlarmsService(self.conn, lambda: self.now, tz)

    def check(self, now):
        self.now = now
        return [(d.alarm.id, d.scheduled_for, d.missed) for d in self.alarms.check()]


@pytest.fixture
def world(tmp_path):
    world = World(tmp_path / "jmo.db")
    yield world
    world.conn.close()


def test_one_off_fires_once_then_turns_off(world):
    later = world.alarms.add("9:30", " Tea ")
    earlier = world.alarms.add("08:00")
    assert (later.time, later.label, later.next_at) == ("09:30", "Tea", ny(5, 4, 9, 30))
    assert earlier.next_at == ny(5, 5, 8)
    assert world.check(ny(5, 4, 9, 29, 59)) == []
    assert world.check(ny(5, 4, 9, 30)) == [(later.id, ny(5, 4, 9, 30), False)]
    assert world.check(ny(5, 4, 9, 30, 1)) == []
    assert not world.alarms.get(later.id).enabled
    assert world.alarms.set_enabled(later.id, True).next_at == ny(5, 5, 9, 30)


def test_dated_alarm(world):
    alarm = world.alarms.add("07:00", date="2026-06-01")
    assert alarm.next_at == ny(6, 1, 7)
    assert world.check(ny(6, 1, 7, 0, 5)) == [(alarm.id, ny(6, 1, 7), False)]
    with pytest.raises(ValueError, match="already passed"):
        world.alarms.set_enabled(alarm.id, True)


def test_weekday_recurrence(world):
    alarm = world.alarms.add("07:00", days=[4, 0, 0])
    assert alarm.days == [0, 4] and alarm.next_at == ny(5, 8, 7)
    for day in (8, 11, 15):
        assert world.check(ny(5, day, 7)) == [(alarm.id, ny(5, day, 7), False)]
    assert world.alarms.get(alarm.id).enabled


def test_missed_threshold(world):
    alarm = world.alarms.add("10:00", days=range(7))
    assert world.check(ny(5, 4, 10, 2)) == [(alarm.id, ny(5, 4, 10), False)]
    assert world.check(ny(5, 5, 10, 2, 1)) == [(alarm.id, ny(5, 5, 10), True)]


def test_missed_occurrences_collapse_across_restart(world):
    daily = world.alarms.add("10:00", days=range(7))
    monday = world.alarms.add("11:00", days=[0])
    once = world.alarms.add("12:00")
    world.restart()
    assert world.check(ny(5, 14, 8)) == [
        (once.id, ny(5, 4, 12), True),
        (monday.id, ny(5, 11, 11), True),
        (daily.id, ny(5, 13, 10), True),
    ]
    world.restart()
    assert world.check(ny(5, 14, 8, 1)) == []
    assert world.check(ny(5, 14, 10)) == [(daily.id, ny(5, 14, 10), False)]


def test_waking_exactly_on_time_is_not_missed(world):
    daily = world.alarms.add("10:00", days=range(7))
    assert world.check(ny(5, 9, 10, 0, 30)) == [(daily.id, ny(5, 9, 10), False)]


def test_clock_set_back_does_not_repeat(world):
    alarm = world.alarms.add("10:00", days=range(7))
    assert len(world.check(ny(5, 4, 10))) == 1
    assert world.check(ny(5, 4, 9, 50)) == world.check(ny(5, 4, 10)) == []
    assert world.alarms.get(alarm.id).next_at == ny(5, 5, 10)


def test_wall_time_is_kept_across_dst(world):
    world.now = ny(3, 6, 12)
    alarm = world.alarms.add("07:00", days=range(7))
    instants = []
    for day in (7, 8, 9):
        [(_, scheduled, _)] = world.check(ny(3, day, 7))
        instants.append(scheduled.astimezone(UTC).hour)
    assert instants == [12, 11, 11]
    assert world.alarms.get(alarm.id).next_at == ny(3, 10, 7)


def test_dst_gap_rings_after_the_jump(world):
    world.now = ny(3, 7, 12)
    alarm = world.alarms.add("02:30", days=range(7))
    assert world.check(ny(3, 8, 1, 59)) == []
    assert world.check(ny(3, 8, 3, 30)) == [(alarm.id, ny(3, 8, 3, 30), False)]
    assert world.alarms.get(alarm.id).next_at == ny(3, 9, 2, 30)


def test_dst_fold_rings_only_the_first_time(world):
    world.now = ny(10, 31, 12)
    alarm = world.alarms.add("01:30", days=range(7))
    assert world.check(ny(11, 1, 1, 30)) == [(alarm.id, ny(11, 1, 1, 30), False)]
    assert world.check(ny(11, 1, 1, 30, fold=1)) == []
    assert world.alarms.get(alarm.id).next_at == ny(11, 2, 1, 30)


def test_snooze_survives_restart_and_dismiss_cancels(world):
    once = world.alarms.add("10:00")
    world.check(ny(5, 4, 10))
    snoozed = world.alarms.snooze(once.id, 5)
    assert snoozed.enabled and snoozed.snooze_until == ny(5, 4, 10, 5)
    world.restart()
    assert world.check(ny(5, 4, 10, 4)) == []
    assert world.check(ny(5, 4, 10, 5)) == [(once.id, ny(5, 4, 10, 5), False)]
    assert not world.alarms.get(once.id).enabled
    world.alarms.snooze(once.id)
    assert not world.alarms.dismiss(once.id).enabled
    assert world.check(ny(5, 4, 11)) == []


def test_snooze_keeps_the_regular_schedule(world):
    daily = world.alarms.add("10:00", days=range(7))
    world.check(ny(5, 4, 10))
    world.alarms.snooze(daily.id, 10)
    assert world.check(ny(5, 4, 10, 10)) == [(daily.id, ny(5, 4, 10, 10), False)]
    world.alarms.snooze(daily.id, 10)
    assert world.alarms.dismiss(daily.id).next_at == ny(5, 5, 10)
    # a missed snooze and a missed regular ring are one notice
    world.alarms.snooze(daily.id, 10)
    assert world.check(ny(5, 5, 12)) == [(daily.id, ny(5, 5, 10), True)]
    assert world.check(ny(5, 5, 12, 1)) == []


def test_update(world):
    alarm = world.alarms.add("10:00", "Old", date="2026-05-06")
    assert world.alarms.update(alarm.id, label="New").next_at == alarm.next_at
    weekly = world.alarms.update(alarm.id, days=[2], time="08:15")
    assert (weekly.date, weekly.next_at, weekly.label) == (None, ny(5, 6, 8, 15), "New")
    assert world.alarms.update(alarm.id, date="2026-05-07").days == []
    off = world.alarms.set_enabled(alarm.id, False)
    assert not off.enabled and off.next_at is None
    assert not world.alarms.update(alarm.id, label="Still off").enabled
    assert world.alarms.update(alarm.id, time="09:00").enabled
    with pytest.raises(ValueError, match="colour"):
        world.alarms.update(alarm.id, colour="red")


def test_invalid(world):
    bad = [
        {"time": "25:00"}, {"time": "7"}, {"time": "07:60"}, {"time": ""}, {"time": "07:00\nx"},
        {"time": "10:00", "date": "tomorrow"}, {"time": "10:00", "date": "2026-02-30"},
        {"time": "08:00", "date": "2026-05-04"}, {"time": "10:00", "days": [7]},
        {"time": "10:00", "days": ["mon"]}, {"time": "10:00", "date": "2026-06-01", "days": [1]},
        {"time": "23:00", "date": "9999-12-31"},
    ]  # fmt: skip
    for kwargs in bad:
        with pytest.raises(ValueError):
            world.alarms.add(**kwargs)
    alarm = world.alarms.add("10:00")
    for minutes in (0, -1, 1e9, float("nan"), "5"):
        with pytest.raises(ValueError):
            world.alarms.snooze(alarm.id, minutes)
    world.alarms.delete(alarm.id)
    assert world.alarms.list() == []
    for call in ("get", "delete", "snooze", "dismiss", "update"):
        with pytest.raises(LookupError):
            getattr(world.alarms, call)(alarm.id)


def test_missing_tzdata_falls_back_to_local(world, monkeypatch):
    alarm = world.alarms.add("10:00")
    assert alarm.tz == "America/New_York"

    def no_tzdata(key):
        raise module_error(key)

    from zoneinfo import ZoneInfoNotFoundError as module_error

    monkeypatch.setattr(module, "ZoneInfo", no_tzdata)
    world.restart(tz=None)
    system = datetime(2026, 5, 4, 10).astimezone()  # the real OS zone
    world.now = system - timedelta(minutes=1)
    assert world.alarms.get(alarm.id).next_at == system
    assert world.check(system) == [(alarm.id, system, False)]


def test_local_alarm_follows_a_system_zone_change(world):
    east, west = (timezone(timedelta(hours=h, minutes=17)) for h in (5, 2))
    world.restart(tz=None)
    world.now = datetime(2026, 5, 4, 9, tzinfo=east)
    alarm = world.alarms.add("10:00")
    assert alarm.tz == ""
    assert world.check(datetime(2026, 5, 4, 9, 30, tzinfo=west)) == []
    ten = datetime(2026, 5, 4, 10, tzinfo=west)
    assert world.check(ten) == [(alarm.id, ten, False)]


def test_system_clock_reading_means_system_zone():
    assert local_zone(datetime.now().astimezone()) is None
    assert local_zone(ny(5, 4)) is NY


def test_repeating_task_keeps_wall_time_across_dst():
    tasks = TasksService(db.connect(":memory:"), lambda: ny(3, 7, 12))
    task = tasks.add("Daily", ny(3, 7, 9), "daily")
    tasks.complete(task.id)
    assert tasks.list()[0].due.astimezone(UTC) == datetime(2026, 3, 8, 13, tzinfo=UTC)
