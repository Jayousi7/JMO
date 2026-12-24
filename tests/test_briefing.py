import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from jmo.db import connect
from jmo.platform import presence
from jmo.platform.presence import Presence
from jmo.services.alarms import AlarmsService
from jmo.services.briefing import SETTLE, BriefingService
from jmo.services.care import CareService
from jmo.services.focus import FocusService
from jmo.services.memory import MemoryService
from jmo.services.notes import NotesService
from jmo.services.tasks import TasksService
from jmo.settings import Settings
from jmo.ui.brain import Brain
from jmo.ui.desk import Desk
from jmo.ui.panels.chat import ChatPage
from jmo.ui.pet_window import PetWindow
from jmo.ui.sprites import Skin

BERLIN, TOKYO, NEW_YORK = (timezone(timedelta(hours=h)) for h in (1, 9, -5))


class World:
    """A Wednesday at 9:00 with someone at the PC."""

    def __init__(self, path=":memory:"):
        self.at, self.idle_for = datetime(2027, 3, 3, 9, 0, tzinfo=BERLIN), 0
        self.path, self.settings = path, Settings(x=100, y=600, wander=False)
        self.start()

    def now(self):
        return self.at

    def start(self):
        self.conn = connect(self.path)
        self.tasks, self.alarms, self.focus = (
            S(self.conn, self.now) for S in (TasksService, AlarmsService, FocusService))
        self.briefing = BriefingService(self.conn, self.settings, self.tasks, self.alarms,
                                        self.focus, self.now, lambda: self.idle_for)

    def day(self, days, hour, minute=0):
        return (self.at + timedelta(days=days)).replace(hour=hour, minute=minute)

    def due(self, free=True):
        """Sit there for a moment; True if the briefing came, once."""
        came = 0
        for _ in range(SETTLE + 2):
            if self.briefing.check(free):
                self.briefing.mark_shown()
                came += 1
        assert came < 2
        return came == 1


@pytest.fixture
def world():
    return World()


def lines(world):
    return world.briefing.text().split("\n")


def test_empty_day(world):
    assert lines(world) == ["Beep! Good morning!",
                            "Nothing due and no alarms ahead today. Enjoy it!"]
    world.tasks.add("someday")
    world.tasks.add("later", world.day(1, 0))
    assert len(lines(world)) == 2 and "someday" not in world.briefing.text()
    assert world.briefing.summary().startswith("Nothing due today.")


def test_many_and_overdue_tasks(world):
    for i in range(6):
        world.tasks.add(f"today {i}", world.day(0, 10 + i))
    world.tasks.add("whole day", world.day(0, 8, 0))
    for i in range(3):
        world.tasks.add(f"late {i}", world.day(-3 + i, 23, 59))
    assert lines(world)[1:] == [
        "Overdue: late 0, late 1 and 1 more",
        "Today: whole day 08:00, today 0 10:00 and 5 more"]
    assert world.briefing.summary() == "3 overdue, 7 due today.  /today shows more"


def test_a_day_without_a_time_and_long_titles(world):
    world.tasks.add("a very long title\nwith more " * 5, world.day(0, 23, 59))
    last = lines(world)[-1]
    assert last.endswith("…") and len(last) < 40 and "23:59" not in last


def test_alarms_that_ring_today_or_not(world):
    a = world.alarms
    a.add("12:00", "Lunch", days=[0, 1, 2, 3, 4])
    a.add("13:00", "Thursdays", days=[3])
    a.add("08:00", "Already rang", days=range(7))
    a.add("14:00", "Other day", date="2027-03-09")
    a.add("15:00", "Dentist", date="2027-03-03")
    a.set_enabled(a.add("16:00", "Off").id, False)
    assert lines(world)[1:] == ["Alarms: 12:00 Lunch, 15:00 Dentist"]


def test_snoozed_alarm_shows_its_new_time(world):
    world.alarms.add("09:01", "Tea")
    world.at += timedelta(minutes=1)
    fired = world.alarms.check()[0].alarm
    assert "Tea" not in world.briefing.text()
    world.alarms.snooze(fired.id, 10)
    assert lines(world)[1:] == ["Alarms: 09:11 Tea"]
    world.alarms.dismiss(fired.id)
    assert "Tea" not in world.briefing.text()


def test_alarm_from_another_zone_uses_local_time(world):
    rings = [SimpleNamespace(label=label, enabled=True, snooze_until=None,
                             next_at=datetime(2027, 3, 3, hour, 0, tzinfo=NEW_YORK))
             for hour, label in ((6, "Boston"), (20, "Late call"))]
    world.briefing.alarms = SimpleNamespace(list=lambda: rings)
    assert lines(world)[1:] == ["Alarms: 12:00 Boston"]  # the other one is after midnight here


def test_yesterday(world):
    today, world.at = world.at, world.day(-2, 12)
    world.tasks.complete(world.tasks.add("too old").id)
    world.at = world.day(1, 20)
    for name in "ab":
        world.tasks.complete(world.tasks.add(name).id)
    world.focus.start(50, 0)
    world.at += timedelta(minutes=50)
    world.focus.tick()
    world.at = today
    world.tasks.complete(world.tasks.add("this morning").id)
    assert lines(world)[-1] == "Yesterday: 2 tasks done, 50 focus minutes. Yay!"
    assert world.focus.today().sessions == 0


def test_never_more_than_five_lines(world):
    test_yesterday(world)
    world.tasks.add("late", world.day(-1, 9))
    world.tasks.add("today", world.day(0, 12))
    world.alarms.add("12:00")
    assert len(lines(world)) == 5 and "no alarms" not in world.briefing.text()


def test_once_a_day_and_again_after_midnight(world):
    assert world.due() and not world.due()
    world.at = world.day(1, 0, 5)  # still up: not in the middle of the night
    assert not world.due()
    world.at = world.day(0, 5, 59)
    assert not world.due()
    world.at = world.day(0, 6)
    assert world.due() and not world.due()


def test_needs_someone_at_the_pc(world):
    world.idle_for = 9 * 3600  # on all night, or woken up by itself
    assert not world.due()
    world.idle_for = 1
    assert not any(world.briefing.check() for _ in range(SETTLE - 1))
    world.idle_for = 100
    assert not world.briefing.check()  # only a bump
    world.idle_for = 0
    assert world.due()


def test_asleep_for_days_gives_one_briefing(world):
    assert world.due()
    world.at = world.day(3, 8)
    assert world.due() and not world.due()


def test_waits_until_free_but_not_into_the_evening(world):
    assert not world.due(free=False)
    world.at = world.day(0, 11)
    assert world.due()
    world.at = world.day(1, 21)
    assert not world.due()


def test_start_hour_and_off_switch(world):
    world.settings.briefing_from = "09:30"
    assert not world.due()
    world.settings.briefing_from, world.settings.briefing = "06:00", False
    assert not world.due()
    world.settings.briefing = True
    assert world.due()


def test_restart_on_the_same_day(tmp_path):
    world = World(tmp_path / "jmo.db")
    assert world.due()
    world.conn.close()
    world.start()
    assert not world.due()
    world.at = world.day(1, 9)
    assert world.due()
    world.conn.close()


def test_travel_and_a_wrong_clock(world):
    world.at = datetime(2027, 3, 3, 7, 0, tzinfo=TOKYO)
    assert world.due()
    world.at = world.at.astimezone(NEW_YORK)  # yesterday 17:00
    assert not world.due()
    world.at = datetime(2031, 1, 1, 9, 0, tzinfo=BERLIN)
    assert world.due()
    world.at = datetime(2027, 3, 5, 9, 0, tzinfo=BERLIN)  # the clock is right again
    assert world.due()


def test_looking_at_night_does_not_use_up_the_morning(world):
    world.at = world.day(0, 2)
    world.briefing.mark_shown()
    world.at = world.day(0, 7)
    assert world.due()


def test_pointer_presence(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    state = SimpleNamespace(at=(1, 1), t=100.0)
    p = Presence(lambda: state.at, lambda: state.t)
    assert p.idle() == 0
    state.t += 500
    assert p.idle() == 500
    state.at = (2, 1)
    assert p.idle() == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_presence_answers():
    seconds = presence._windows_idle()
    assert seconds is not None and seconds >= 0


# On screen
class Silent:
    def play(self, loops): ...
    def stop(self): ...


@pytest.fixture
def desk(world, qtbot, tmp_path):
    notes, memory = NotesService(world.conn, world.now), MemoryService(world.conn, world.now)
    core = (notes, world.tasks, world.alarms, world.focus)
    client = SimpleNamespace(model="", list_models=list)
    brain = Brain(client, *core, memory, world.now, lambda: "")
    worker = SimpleNamespace(run=lambda *a: None)
    pet = PetWindow(Skin(), world.settings)
    d = Desk(pet, *core, world.now, tmp_path, Silent(), briefing=world.briefing,
             care=CareService(world.settings, world.now),
             extra={"Chat": ChatPage(brain, worker, world.settings, lambda: None)})
    for w in (pet, pet.bubble, d.window, d.ring_window):
        qtbot.addWidget(w)
    pet.show()
    d.told, d.memory = [], memory
    d.notify = lambda title, text: d.told.append(text)
    yield d
    d.close()
    brain.close()


def wait(desk, seconds=SETTLE + 1):
    for _ in range(seconds):
        desk.tick()


def test_bubble_on_the_desktop(world, desk):
    world.tasks.add("Pay rent", world.day(0, 12))
    wait(desk)
    bubble = desk.pet.bubble
    assert bubble.isVisible() and "Pay rent 12:00" in bubble.text
    assert bubble.timer.interval() >= 15000
    assert not desk.window.opened and not desk.told  # no bar, no pop-up from the system
    world.at += timedelta(hours=3)
    desk.tick()
    assert "Pay rent" in bubble.text  # the water reminder lets the user finish reading
    wait(desk, 40)
    assert "Pay rent" not in bubble.text


@pytest.mark.parametrize("why", ["focus", "paused", "alarm", "full screen", "greeting", "hidden",
                                 "typing"])
def test_waits_for_a_quiet_moment(world, desk, monkeypatch, why):
    full = [why == "full screen"]
    monkeypatch.setattr("jmo.ui.desk.fullscreen_app", lambda: full[0])
    if why in ("focus", "paused"):
        world.focus.start()
        if why == "paused":
            world.focus.pause()
    elif why == "alarm":
        world.alarms.add("09:01", "Tea")
        world.at += timedelta(minutes=1)
    elif why == "greeting":
        desk.pet.say("Reporting for duty!")
    elif why == "hidden":
        desk.pet.hide()
    elif why == "typing":
        desk.window.open_bar("")
        desk.window.quick.setText("buy mi")
    wait(desk)
    assert not world.briefing._shown()
    full[0] = False
    world.focus.stop()
    desk.dismiss()
    desk.window.quick.clear()
    desk.pet.show()
    desk.pet.bubble.hide()
    wait(desk)
    assert world.briefing._shown()


def test_in_the_open_bar(world, desk):
    world.tasks.add("Pay rent", world.day(0, 12))
    desk.window.open_bar("")
    wait(desk)
    assert "1 due today" in desk.window.status.text() and desk.window.page == ""
    assert not desk.pet.bubble.isVisible()
    world.at = world.day(1, 9)
    desk.status_hold = 0
    desk.open("Chat")
    desk.chat.brain.busy = True
    wait(desk)
    assert not world.briefing._shown()  # not in the middle of an answer
    desk.chat.brain.busy = False
    wait(desk)
    assert "Overdue: Pay rent" in desk.chat.log.toPlainText()


def test_today_command_is_not_part_of_the_chat_history(world, desk):
    world.tasks.add("Pay rent", world.day(0, 12))
    desk.window.open_bar("")
    for _ in range(2):
        desk.submit("/today")
    assert desk.window.page == "Chat"
    assert desk.chat.log.toPlainText().count("Pay rent") == 2
    assert desk.memory.recent_messages(60) == []
    wait(desk)
    assert desk.chat.log.toPlainText().count("Pay rent") == 2  # it has been seen today
    desk.chat.brain.busy = True
    desk.submit("/today")
    assert "1 due today" in desk.window.status.text()
    desk.chat.brain.busy = False


def test_a_failing_briefing_does_not_stop_the_clock(world, desk, monkeypatch):
    def broken():
        raise ValueError("no")

    monkeypatch.setattr(world.briefing, "text", broken)
    world.alarms.add("09:01", "Tea")
    wait(desk)
    desk.submit("/today")
    world.at += timedelta(minutes=1)
    desk.tick()
    assert desk.ringing
