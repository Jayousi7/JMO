from datetime import datetime

import pytest

from jmo.services.quick import parse

NOW = datetime(2027, 3, 3, 9, 0, 20).astimezone()  # a Wednesday


@pytest.mark.parametrize("line, kind, text, when", [
    ("call mom tomorrow 5pm", "task", "call mom", "2027-03-04 17:00"),
    ("buy oat milk", "task", "buy oat milk", None),
    ("send report by friday", "task", "send report", "2027-03-05 23:59"),
    ("dentist on monday at 3", "task", "dentist", "2027-03-08 15:00"),
    ("review notes tonight", "task", "review notes", "2027-03-03 20:00"),
    ("lunch at noon", "task", "lunch", "2027-03-03 12:00"),
    ("stand up 8:15", "task", "stand up", "2027-03-04 08:15"),
    ("wake me at 7", "alarm", "", "2027-03-04 07:00"),
    ("alarm 18:30 dinner", "alarm", "dinner", "2027-03-03 18:30"),
    ("alarm in 10 minutes tea", "alarm", "tea", "2027-03-03 09:11"),
    ("remind me to stretch at 4", "alarm", "stretch", "2027-03-03 16:00"),
    ("remind me to buy tape", "task", "buy tape", None),
    ("alarm tomorrow", "alarm", "", None),
    ("note: meet at 5pm tomorrow", "note", "meet at 5pm tomorrow", None),
    ("buy 3 apples", "task", "buy 3 apples", None),
    ("read chapter 12", "task", "read chapter 12", None),
    ("sunscreen and monitor shopping", "task", "sunscreen and monitor shopping", None),
])
def test_lines(line, kind, text, when):
    q = parse(line, NOW)
    assert (q.kind, q.text) == (kind, text)
    assert (f"{q.when:%Y-%m-%d %H:%M}" if q.when else None) == when
    assert q.describe(NOW)


@pytest.mark.parametrize("line, kind, text", [
    ("open blender", "open", "blender"), ("launch the calculator app", "open", "calculator"),
    ("find invoices", "find", "invoices"), ("open the holiday folder", "find", "holiday"),
    ("open folder taxes", "find", "taxes"), ("task: open a bank account", "task",
                                             "open a bank account")])
def test_open_and_find(line, kind, text):
    q = parse(line, NOW)
    assert (q.kind, q.text) == (kind, text) and q.describe(NOW)


def test_repeats_and_focus():
    q = parse("alarm 7:30 weekdays swim", NOW)
    assert (q.days, q.text, f"{q.when:%H:%M}") == ([0, 1, 2, 3, 4], "swim", "07:30")
    assert parse("water plants every sunday", NOW).repeat == "weekly"
    assert parse("water plants every sunday", NOW).when.weekday() == 6
    assert parse("vitamins daily at 8am", NOW).repeat == "daily"
    assert parse("focus 50", NOW).minutes == 50 and parse("focus", NOW).minutes == 25
    assert parse("focus on the report", NOW).kind == "task"
