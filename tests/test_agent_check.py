"""The user's own words decide whether an alarm repeats and what it is called."""

from datetime import date, datetime

import pytest

from jmo.agent.check import Checker, SentBack

NOW = datetime(2026, 1, 30, 9, 15)  # a Friday
MON, TUE, WED, THU, FRI, SAT, SUN = range(7)


def alarm(say, earlier=(), now=NOW, **arguments):
    return Checker(say, earlier).review("alarm_add", arguments, now)


@pytest.mark.parametrize(("say", "time", "day", "expected"), [
    ("alarm at 9:30pm on Monday, call mum", "21:30", MON, date(2026, 2, 2)),
    ("alarm Tuesday 7am, dentist", "07:00", TUE, date(2026, 2, 3)),
    ("Set a reminder for 6pm Wednesday to water the garden", "18:00", WED, date(2026, 2, 4)),
    ("wake me up at 8 on sat", "08:00", SAT, date(2026, 1, 31)),
    ("wake me tomorrow at 8", "08:00", SAT, date(2026, 1, 31)),
    ("remind me on Friday at 17:00 to pay everyone", "17:00", FRI, date(2026, 1, 30)),
    ("remind me on Friday at 8:00 to pay rent", "08:00", FRI, date(2026, 2, 6)),
    ("remind me next Friday at 17:00 to pay rent", "17:00", FRI, date(2026, 2, 6)),
    ("remind me this Thursday at 5pm that we call each other", "17:00", THU, date(2026, 2, 5)),
])
def test_one_named_day_becomes_one_date(say, time, day, expected):
    arguments, note = alarm(say, time=time, days=[day], label="x")
    assert arguments == {"time": time, "label": "x", "date": expected}
    assert expected.isoformat() in note and "does not repeat" in note


def test_several_named_days_become_one_alarm_each():
    arguments, note = alarm("alarm on Monday and Wednesday at 7, gym", time="07:00",
                            days=[MON, WED], label="gym")
    assert arguments == {"time": "07:00", "label": "gym",
                         "dates": [date(2026, 2, 2), date(2026, 2, 4)]}
    assert "2026-02-02" in note and "2026-02-04" in note and "also named" not in note
    # The model may make one call for each day, or forget one.
    arguments, note = alarm("alarm on Monday and Wednesday at 7, gym", time="07:00", days=[MON],
                            label="gym")
    assert arguments["dates"] == [date(2026, 2, 2)] and "also named Wednesday" in note


def test_a_date_next_to_the_repeat_is_kept():
    arguments, _ = alarm("alarm on Monday at 7, gym", time="07:00", days=[MON], label="gym",
                         date=date(2026, 2, 2))
    assert arguments == {"time": "07:00", "label": "gym", "date": date(2026, 2, 2)}


@pytest.mark.parametrize(("say", "days"), [
    ("alarm every Monday at 9:30pm, call mum", [MON]),
    ("alarm evry monday at 7", [MON]),
    ("wake me ever monday at 7", [MON]),
    ("alarm on Mondays at 7", [MON]),
    ("alarm on Monday's at 7", [MON]),
    ("alarm on Monday’s at 7", [MON]),
    ("wake me at 7 each Tuesday", [TUE]),
    ("weekly alarm, Monday at 7", [MON]),
    ("alarm Monday at 7, repeat it", [MON]),
    ("alarm at 7 Monday to Friday", [0, 1, 2, 3, 4]),
    ("alarm at 7 mon-fri", [0, 1, 2, 3, 4]),
    ("wake me at 7 on weekdays", [0, 1, 2, 3, 4]),
    ("I want to sleep in on weekends, so ring at 10 then", [SAT, SUN]),
    ("wake me at 10 on the weekend", [SAT, SUN]),
    ("wake me at 7 on Monday mornings", [MON]),
    ("daily alarm at 7", list(range(7))),
    ("wake me at 7 from now on", list(range(7))),
    ("wake me at 7 starting Monday", [0, 1, 2, 3, 4]),
    ("wake me at 7 until Friday", [0, 1, 2, 3, 4]),
    ("remind me once a week on Monday at 7 to call mum", [MON]),
    # Another language: no evidence.
    ("weck mich jeden Montag um 7", [MON]),
    ("Alarm montags um 7", [MON]),
    ("rappelle-moi d'appeler mon père le lundi à 7h", [MON]),
    ("ponme una alarma los lunes a las 7", [MON]),
    ("alarm cada monday at 7", [MON]),
    ("毎週月曜日の7時にアラーム", [MON]),
    # About something said or saved before.
    ("yes, do that", [MON]),
    ("same but on Friday", [FRI]),
    ("set the same alarm on Friday", [FRI]),
    ("move my swim alarm to Friday", [FRI]),
    ("make the alarm Friday instead", [FRI]),
    # Several days that may be a routine, or not all meant.
    ("alarm every Monday and Wednesday at 7", [MON, WED]),
    ("alarm on Mondays and Wednesdays at 7", [MON, WED]),
    ("alarm Monday, Tuesday, Thursday and Friday at 7", [MON, TUE, THU, FRI]),
    ("alarm Monday to Friday at 7", [MON, TUE, WED, THU, FRI]),
    ("alarm on Monday or Wednesday at 7", [MON, WED]),
    ("Monday and Wednesday at 7", [MON, WED]),
    # The proposed day is not the one in the message.
    ("wake me at 7 the day after Monday", [TUE]),
])
def test_these_repeats_are_left_alone(say, days):
    arguments = {"time": "07:00", "days": days, "label": "x"}
    assert alarm(say, **arguments) == (arguments, "")


@pytest.mark.parametrize(("say", "days"), [
    ("wake me at 7", list(range(7))),
    ("wake me at 10 this weekend", [SAT, SUN]),
    ("remind me at 7 on Monday the 16th to call mum", [MON]),
    ("remind me at 7 in two weeks on Monday to call mum", [MON]),
    ("Monday at 7", [MON]),
])
def test_unclear_repeats_go_back_only_once(say, days):
    checker, arguments = Checker(say), {"time": "07:00", "days": days, "label": "x"}
    with pytest.raises(SentBack, match="same call again"):
        checker.review("alarm_add", arguments, NOW)
    assert checker.review("alarm_add", arguments, NOW) == (arguments, "")


def test_an_answer_uses_what_was_said_before():
    arguments = {"time": "07:00", "days": [MON], "label": "x"}
    weekly = ["I want a weekly alarm", "Sure! Which day and time?"]
    assert alarm("Monday at 7", weekly, **arguments) == (arguments, "")
    with pytest.raises(SentBack):  # restated in full, so the model decides
        alarm("set the alarm for Monday at 7", weekly, **arguments)
    old = ["every Monday I swim", "Nice!", "hi", "Hello."]
    assert alarm("alarm on Monday at 7", old, **arguments)[0]["date"] == date(2026, 2, 2)


@pytest.mark.parametrize(("say", "label"), [
    ("remind me tomorrow at 5pm to call mom", "call mom"),
    ("Remind me to call mom tomorrow at 5pm, please!", "call mom"),
    ("can you remind me on Thursday at 14:00 to pick up the parcel?", "pick up the parcel"),
    ("remind me in 20 minutes to check the oven", "check the oven"),
    ("remind me in an hour and a half to stretch", "stretch"),
    ("remind me at quarter to six to feed the cat", "feed the cat"),
    ("remind me about the dentist tomorrow at 9", "the dentist"),
    ("set an alarm for 6 to go running", "go running"),
    ("set an alarm at 5pm to remind me to call mom", "call mom"),
    ("remind me to take my pills every day at 8", "take my pills"),
    ("remind me to set the oven to 200 in 10 minutes", "set the oven to 200"),
    ("wake me up at 7 to catch the train", "catch the train"),
])
def test_a_clear_label_is_filled_in(say, label):
    day = next((d for word, d in (("tomorrow", 31), ("Thursday", 36)) if word in say), 30)
    when = {"time": "17:00", "date": date.fromordinal(date(2026, 1, 1).toordinal() + day - 1)}
    arguments, note = alarm(say, **when)
    assert arguments == when | {"label": label}
    assert label in note
    assert alarm(say, **when, label="Alarm")[0]["label"] == label
    kept = when | {"label": "Mom"}
    assert alarm(say, **kept) == (kept, "")


@pytest.mark.parametrize("say", [
    "set an alarm for 6",
    "set an alarm",
    "set an alarm for 6 please",
    "alarm at 7, thanks",
    "alarm at 7, buddy",
    "alarm at 7, and start a focus session",
    "wake me at 7 on weekdays",
    "Set an alarm for quarter to six tomorrow morning",
    "set an alarm for five to six",
    "ping me in an hour and a half",
    "buzz me in 45 minutes",
    "set an alarm for tomorrow at noon",
    "set an alarm for Monday at 6:30 am",
    "set an alarm for the morning",
    "set an alarm for me at 7",
    "set an alarm for my usual time",
    "remind me to do that at 5",
    "remind me about it at 5",
    "remind me at 5 what to buy",
    "remind me at 5",
    "yes, do that",
    "same but on Friday",
    "at 5 then",
    "set an alarm for 7, and remind me at 8 to call mom",
    "erinnere mich morgen um 17 Uhr, Mama anzurufen",
    "rappelle-moi d'appeler maman demain à 17h",
])
def test_no_label_is_invented(say):
    when = {"time": "17:00", "date": NOW.date()}
    assert "label" not in alarm(say, **when)[0]


@pytest.mark.parametrize("say", [
    "alarm at 9:30pm on Monday, call mum",
    "alarm Tuesday 7am, dentist",
    "set an alarm at 6 for yoga",
    "set an alarm for yoga at 6",
    "remind me at 5 to call mom and at 6 to feed the cat",
    "remind me to buy a gift for Monday at 5pm",
    "remind me to be there by 5pm",
    "remind me tomorrow to join the meeting at 3pm",
])
def test_a_likely_label_goes_back_only_once(say):
    checker, when = Checker(say), {"time": "17:00", "date": NOW.date()}
    with pytest.raises(SentBack, match="label"):
        checker.review("alarm_add", when, NOW)
    assert "label" not in checker.review("alarm_add", when, NOW)[0]


def test_refusals_run_out():
    checker, refused = Checker("alarm at 6 for yoga"), 0
    for hour in range(10, 20):
        try:
            checker.review("alarm_add", {"time": f"{hour}:00"}, NOW)
        except SentBack:
            refused += 1
    assert refused == 4


def test_the_same_moment_given_twice_is_fine():
    twice = {"in_minutes": 120, "time": "11:15", "date": NOW.date(), "label": "car"}
    assert alarm("in 2 hours, car", **twice)[0] == {"in_minutes": 120, "label": "car"}
    other = twice | {"time": "12:15"}
    assert alarm("in 2 hours, car", **other)[0] == other


def test_repeating_tasks():
    def task(say, earlier=(), **arguments):
        return Checker(say, earlier).review("task_add", {"title": "x"} | arguments, NOW)

    due = datetime(2026, 2, 4, 23, 59)
    fixed, note = task("I need to hand in the tax form by next Wednesday", due=due, repeat="weekly")
    assert fixed == {"title": "x", "due": due} and "without a repeat" in note
    with pytest.raises(SentBack):
        task("hand in the tax form on Wednesday", repeat="weekly")
    for say in ("todo: stretch, daily", "bins every Wednesday", "bins on Wednesdays", "bins",
                "yes, do that", "same for Wednesday", "bins Monday and Wednesday",
                "Müll am Mittwoch", "stretch daily, starting today", "pay rent on the 1st"):
        kept = {"title": "x", "due": due, "repeat": "weekly"}
        assert task(say, **kept) == (kept, ""), say
    kept = {"title": "x", "due": due, "repeat": "weekly"}
    assert task("Wednesday", ["bins every week", "Which day?"], **kept) == (kept, "")


def test_other_tools_pass():
    assert Checker("alarm on Monday").review("note_add", {"text": "x"}, NOW) == ({"text": "x"}, "")


def test_pasted_text_is_not_judged():
    say = "alarm on Monday at 7 " + "remind me at 5 to call mom " * 50
    assert alarm(say, time="07:00", days=[MON]) == ({"time": "07:00", "days": [MON]}, "")


@pytest.mark.parametrize(("say", "wrong", "right"), [
    ("remind me tomorrow at 5pm to call mom", "2026-02-01", "2026-01-31"),
    ("remind me tomorrow at 5pm to call mom", "2026-01-30", "2026-01-31"),
    ("remind me to call mom tomorrow at 5pm", "2026-02-01", "2026-01-31"),
    ("9pm Sunday alarm, put the bins out", "2026-01-31", "2026-02-01"),
    ("alarm at 5pm on Monday, call mum", "2026-02-01", "2026-02-02"),
    ("remind me on Monday at 17:00 to call mom", None, "2026-02-02"),
    ("remind me next Friday at 5pm to call mom", "2026-02-05", "2026-02-06"),
])
def test_a_date_that_is_not_the_named_day_is_fixed(say, wrong, right):
    call = {"time": "17:00", "label": "call mom"}
    if wrong:
        call["date"] = date.fromisoformat(wrong)
    arguments, note = alarm(say, **call)
    assert arguments == call | {"date": date.fromisoformat(right)} and right in note


@pytest.mark.parametrize(("say", "day"), [
    ("remind me tomorrow at 5pm to call mom", "2026-01-31"),
    ("remind me on Monday at 5pm to call mom", "2026-02-02"),
    ("remind me on Monday at 5pm to call mom", "2026-02-09"),
    ("remind me at 5pm about the exam tomorrow", "2026-01-30"),
    ("remind me at 5pm about the exam tomorrow", "2026-02-01"),
    ("remind me at 5pm about the exam tomorrow at 8am", "2026-01-30"),
    ("remind me to prepare for Monday", "2026-02-01"),
    ("remind me to buy a gift for Monday at 5pm", "2026-01-30"),
    ("remind me the day after tomorrow at 5pm to call mom", "2026-02-01"),
    ("remind me the evening before Monday to pack", "2026-02-01"),
    ("remind me on Sunday at 5pm about the exam on Monday", "2026-02-01"),
    ("remind me on the 5th to call mom", "2026-02-05"),
    ("same but on Friday", "2026-02-01"),
    ("erinnere mich morgen um 17 Uhr", "2026-02-01"),
    ("yes please", "2026-02-01"),
])
def test_these_dates_are_left_alone(say, day):
    call = {"time": "17:00", "label": "x", "date": date.fromisoformat(day)}
    assert alarm(say, **call) == (call, "")


def test_a_task_due_on_the_wrong_day_is_fixed():
    call = {"title": "tax form", "due": datetime(2026, 2, 5, 23, 59)}
    say = "I need to hand in the tax form by next Wednesday"
    arguments, note = Checker(say).review("task_add", call, NOW)
    assert arguments == call | {"due": datetime(2026, 2, 4, 23, 59)} and "2026-02-04" in note
    say = "write up Wednesday's meeting"
    assert Checker(say).review("task_add", call, NOW) == (call, "")


def test_moving_a_task_gets_the_right_day_too():
    call = {"id": 2, "due": datetime(2026, 2, 1, 12, 0)}
    fixed, note = Checker("push Marta's invoice to tomorrow noon").review("task_update", call, NOW)
    assert fixed == {"id": 2, "due": datetime(2026, 1, 31, 12, 0)} and "2026-01-31" in note
    for say in ("push it to noon", "rename the one about the exam tomorrow"):
        assert Checker(say).review("task_update", call, NOW) == (call, "")
    renamed = {"id": 2, "title": "x"}
    assert Checker("call it x tomorrow at 5").review("task_update", renamed, NOW) == (renamed, "")
