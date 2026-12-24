from datetime import UTC, datetime, timedelta, timezone

import pytest

from jmo import db
from jmo.services.tasks import TasksService

TZ = timezone(timedelta(hours=5, minutes=17))  # differs from any real system zone


def at(day, hour=9, minute=0):
    return datetime(2026, 5, day, hour, minute, tzinfo=TZ)  # 2026-05-04 is a Monday


@pytest.fixture
def clock():
    return [at(4)]


@pytest.fixture
def tasks(clock):
    return TasksService(db.connect(":memory:"), lambda: clock[0])


def test_lifecycle_and_order(tasks, clock):
    undated = tasks.add(" Undated ")
    late = tasks.add("Late", at(9))
    soon = tasks.add("Soon", datetime(2026, 5, 5, 8))  # naive means local
    assert soon.due == at(5, 8) and undated.title == "Undated"
    assert [t.id for t in tasks.list()] == [soon.id, late.id, undated.id]
    done = tasks.complete(soon.id)
    assert done.done and done.completed_at == clock[0]
    assert len(tasks.list()) == 2
    assert [t.id for t in tasks.list(include_done=True)] == [late.id, undated.id, soon.id]
    assert not tasks.reopen(soon.id).done
    assert tasks.update(late.id, title="Later").due == at(9)
    assert tasks.update(late.id, due=at(4, 10).astimezone(UTC)).due == at(4, 10)
    tasks.delete(late.id)
    for call in (tasks.get, tasks.complete, tasks.reopen, tasks.delete, tasks.update):
        with pytest.raises(LookupError):
            call(late.id)


def test_invalid(tasks):
    bad = [("",), ("x", None, "hourly"), ("x", "tomorrow"), ("x", datetime.min)]
    for args in bad:
        with pytest.raises(ValueError):
            tasks.add(*args)
    assert tasks.list() == []


@pytest.mark.parametrize(
    ("repeat", "due", "now", "expected"),
    [
        ("daily", at(4), at(4, 20), at(5)),
        ("daily", at(5), at(4), at(6)),  # done early
        ("daily", at(1, 18), at(4, 10), at(4, 18)),  # overdue, later today is still ahead
        ("daily", at(1, 8), at(4, 10), at(5, 8)),
        ("weekdays", at(8), at(8, 20), at(11)),  # Friday to Monday
        ("weekly", at(4), at(4, 20), at(11)),
        ("weekly", at(4), at(20), at(25)),  # overdue keeps its weekday
        ("daily", None, at(4), at(5, 23, 59)),
        ("weekdays", None, at(9), at(11, 23, 59)),
    ],
)
def test_next_occurrence(tasks, clock, repeat, due, now, expected):
    task = tasks.add("Water plants", due, repeat)
    clock[0] = now
    assert tasks.complete(task.id).done
    [following] = tasks.list()
    assert (following.title, following.repeat, following.due) == ("Water plants", repeat, expected)


def test_long_overdue_is_quick_and_correct(tasks, clock):
    task = tasks.add("Old", datetime(1990, 1, 1, 8), "daily")
    tasks.complete(task.id)
    assert tasks.list()[0].due == at(5, 8)


def test_completing_or_undoing_never_duplicates(tasks):
    task = tasks.add("Daily", at(4), "daily")
    tasks.complete(task.id)
    tasks.complete(task.id)
    assert len(tasks.list()) == 1
    tasks.reopen(task.id)
    assert [t.id for t in tasks.list()] == [task.id]

    tasks.complete(task.id)
    [following] = tasks.list()
    tasks.complete(following.id)
    tasks.reopen(task.id)
    tasks.complete(task.id)
    assert len(tasks.list()) == 1


def test_reopen_keeps_an_edited_next_occurrence(tasks):
    task = tasks.add("Daily", at(4), "daily")
    tasks.complete(task.id)
    [following] = tasks.list()
    tasks.update(following.id, title="Changed")
    tasks.reopen(task.id)
    assert {t.title for t in tasks.list()} == {"Daily", "Changed"}
