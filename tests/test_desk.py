from datetime import datetime, timedelta

import pytest
from PySide6.QtCore import QPoint, Qt, Signal

from jmo.db import connect
from jmo.services.alarms import AlarmsService
from jmo.services.focus import FocusService
from jmo.services.notes import NotesService
from jmo.services.tasks import TasksService
from jmo.settings import Settings
from jmo.ui.commands import COMMANDS
from jmo.ui.desk import PAGES, Desk
from jmo.ui.panels import ID, Page
from jmo.ui.pet_window import PetWindow
from jmo.ui.ringer import write_chime
from jmo.ui.sprites import Skin


class FakeChime:
    playing = 0

    def play(self, loops):
        self.playing = loops

    def stop(self):
        self.playing = 0


class Clock:
    def __init__(self):
        self.at = datetime(2027, 3, 3, 9, 0).astimezone()  # a Wednesday

    def __call__(self):
        return self.at

    def forward(self, **kw):
        self.at += timedelta(**kw)


def edit(page, row=0):
    page.edit(page.items.item(row).data(ID))


@pytest.fixture
def desk(qtbot, tmp_path):
    clock, conn = Clock(), connect(":memory:")
    pet = PetWindow(Skin(), Settings(x=100, y=300, wander=False))
    d = Desk(pet, NotesService(conn, clock), TasksService(conn, clock),
             AlarmsService(conn, clock), FocusService(conn, clock), clock, tmp_path, FakeChime())
    for w in (pet, pet.bubble, d.window, d.ring_window):
        qtbot.addWidget(w)
    pet.show()
    d.clock, d.told = clock, []
    d.notify = lambda title, text: d.told.append(text)
    yield d
    d.close()


def test_notes_add_search_edit_delete(desk):
    page = desk.pages["Notes"]
    page.start_new()
    page.save()
    assert page.error.text() and page.items.count() == 0
    for text in ("buy oat milk", "call the bank"):
        page.text.setPlainText(text)
        page.tags.setText("home, errands")
        page.save()
    assert page.items.count() == 2 and page.editor.isHidden()
    page.search.setText("milk")
    assert page.items.count() == 1
    edit(page)
    page.text.setPlainText("buy soy milk")
    page.save()
    assert page.notes.search("soy")[0].tags == ["home", "errands"]
    page.search.clear()
    edit(page)
    page.delete()
    assert page.items.count() == 1 and not page.undo_strip.isHidden()
    page.undo()
    assert page.items.count() == 2
    edit(page)
    page.delete()
    assert len(page.notes.list()) == 2  # not gone until the undo time is over
    page.undo_timer.timeout.emit()
    assert len(page.notes.list()) == 1 and page.undo_strip.isHidden()


def test_task_due_date_can_be_removed_and_task_completed(desk, qtbot):
    page = desk.pages["Tasks"]
    page.name.setText("Water plants")
    page.has_due.setChecked(True)
    page.save()
    assert page.tasks.list()[0].due.hour == 10
    edit(page)
    page.has_due.setChecked(False)
    page.save()
    assert page.tasks.list()[0].due is None
    page.items.item(0).setCheckState(Qt.CheckState.Checked)
    qtbot.waitUntil(lambda: page.items.count() == 0)
    assert page.tasks.list() == [] and desk.pet.behavior.state == "proud"
    page.show_done.setChecked(True)
    page.items.item(0).setCheckState(Qt.CheckState.Unchecked)
    qtbot.waitUntil(lambda: len(page.tasks.list()) == 1)


def test_alarm_rings_and_clicking_the_robot_snoozes(desk, qtbot):
    page = desk.pages["Alarms"]
    page.time.setTime(page.time.time().fromString("09:30", "HH:mm"))
    page.label.setText("Tea")
    page.save()
    desk.tick()
    assert not desk.ringing
    desk.clock.forward(minutes=30)
    desk.tick()
    assert desk.pet.behavior.state == "alarm" and desk.ring_window.isVisible()
    assert desk.chime.playing and "Tea" in desk.told[-1]
    qtbot.mouseClick(desk.pet, Qt.MouseButton.LeftButton, pos=QPoint(60, 80))
    assert not desk.ringing and not desk.chime.playing and desk.ring_window.isHidden()
    desk.clock.forward(minutes=5)
    desk.tick()
    assert desk.ringing
    desk.ring_window.reject()
    assert not desk.ringing and not page.alarms.list()[0].enabled


def test_missed_alarm_is_reported_without_ringing(desk):
    desk.alarms.add("09:10", "Standup")
    desk.clock.forward(hours=3)
    desk.tick()
    assert not desk.ringing and not desk.chime.playing and "Standup" in desk.told[0]


def test_alarm_days_and_date_exclude_each_other(desk):
    page = desk.pages["Alarms"]
    for d in page.days[:5]:
        d.setChecked(True)
    assert not page.on_date.isEnabled()
    page.save()
    assert "weekdays" in page.items.item(0).text()
    edit(page)
    assert [d.isChecked() for d in page.days] == [True] * 5 + [False] * 2


def test_focus_session_runs_through(desk):
    desk.toggle_focus()
    desk.tick()
    assert desk.pet.quiet and "Work 25:00" in desk.window.status.text()
    desk.clock.forward(minutes=25)
    desk.tick()
    assert not desk.pet.quiet and "break" in desk.told[-1]
    desk.toggle_focus()
    assert desk.focus.state().phase == "idle" and desk.focus.today().sessions == 1


def test_every_page_opens_and_chime_is_written(desk, tmp_path):
    for name in PAGES:
        desk.open(name)
        assert desk.window.page == name and desk.window.opened
    write_chime(tmp_path / "c.wav")
    assert (tmp_path / "c.wav").stat().st_size > 40000


def test_changing_the_look_updates_open_windows(desk):
    before = desk.window.styleSheet()
    desk.pet.set_skin(desk.pet.skin.variant("Sprout", {"body": "#4a5296"}))
    desk.apply_theme()
    for window in (desk.window, desk.ring_window):
        icon = window.windowIcon().pixmap(48, 48).toImage()
        assert icon.pixelColor(20, 25).name() == "#4a5296" and window.styleSheet() != before


def test_quick_box_adds_everything(desk):
    bar = desk.window
    for line in ("call mom tomorrow 5pm", "alarm 7:30 swim", "note: blue door", "focus 40"):
        bar.quick.setText(line)
        assert bar.status.text().startswith("Enter to add")
        bar.quick.returnPressed.emit()
        assert bar.quick.text() == "" and "added" in bar.status.text()
    task = desk.tasks.list()[0]
    assert task.title == "call mom" and (task.due.day, task.due.hour) == (4, 17)
    assert [(a.time, a.label) for a in desk.alarms.list()] == [("07:30", "swim")]
    assert desk.notes.list()[0].text == "blue door" and desk.focus.state().phase == "work"
    bar.quick.setText("alarm tomorrow")
    bar.quick.returnPressed.emit()
    assert "What time" in bar.status.text() and bar.quick.text()


def test_bar_opens_on_hover_and_hides_again(desk, qtbot):
    bar, inside = desk.window, [True]
    bar._pointer_inside = lambda: inside[0]
    bar.start()
    assert bar.isVisible() and bar.height() < 10 and not bar.opened
    bar._decide()
    assert bar.opened
    qtbot.waitUntil(lambda: bar.height() == bar.full_height())
    inside[0] = False
    bar.hold = lambda: True  # for example a yes or no is waiting
    bar._decide()
    assert bar.opened
    bar.hold = lambda: False
    bar.in_use = lambda: False
    bar._decide()
    qtbot.waitUntil(lambda: bar.height() < 10)
    assert bar.isVisible() and not bar.opened
    bar.set_blocked(True)
    inside[0] = True
    bar._decide()
    assert not bar.isVisible() and not bar.opened


def test_the_robot_is_either_on_the_desktop_or_in_the_bar(desk, qtbot):
    qtbot.mouseDClick(desk.pet, Qt.MouseButton.LeftButton, pos=QPoint(60, 80))
    assert desk.window.opened and not desk.pet.isVisible()
    x, desk.pet.settings.wander = desk.pet.x(), True
    desk.pet.play("roll", None)
    desk.pet.tick()
    assert desk.pet.x() == x and desk.pet.behavior.state == "roll"  # on the spot
    desk.toggle()
    qtbot.waitUntil(desk.pet.isVisible)
    assert not desk.window.opened
    desk.pet.hide()  # hidden by the user: closing the bar must not bring it back
    desk.toggle()
    desk.toggle()
    qtbot.waitUntil(lambda: desk.window.height() < 10)
    assert not desk.pet.isVisible()


def test_an_alarm_still_rings_while_the_robot_is_in_the_bar(desk, qtbot):
    desk.alarms.add("09:30", "Tea")
    desk.toggle()
    desk.clock.forward(minutes=30)
    desk.tick()
    assert desk.ring_window.isVisible() and desk.chime.playing and not desk.pet.isVisible()
    desk.toggle()
    qtbot.waitUntil(lambda: desk.pet.isVisible() and desk.pet.bubble.isVisible())


def test_menu_is_short(desk):
    from jmo.app import build_menu

    menu = build_menu(desk.pet, desk, lambda: None)
    assert len([a for a in menu.actions() if not a.isSeparator()]) <= 5
    next(a for a in menu.actions() if a.text() == "Start focus").trigger()
    menu.aboutToShow.emit()
    assert any(a.text() == "Stop focus" for a in menu.actions())


class FakeChat(Page):
    asked, launched, want_chats, grew = Signal(), Signal(), Signal(), Signal()

    def __init__(self):
        super().__init__()
        self.ready, self.request, self.sent, self.looked = True, None, [], 0

    def refresh(self):
        pass

    def recent(self):
        return bool(self.sent)

    def new(self):
        self.sent.append("NEW")

    def connect_model(self):
        self.looked += 1

    wake = connect_model

    def send(self, text):
        self.sent.append(text)
        return True


@pytest.fixture
def chatty(desk, qtbot, tmp_path):
    chat = FakeChat()
    d = Desk(desk.pet, desk.notes, desk.tasks, desk.alarms, desk.focus, desk.clock, tmp_path,
             FakeChime(), extra={"Chat": chat, "Settings": FakeChat()})
    qtbot.addWidget(d.window)
    qtbot.addWidget(d.ring_window)
    yield d
    d.close()


def enter(desk, line):
    desk.window.quick.setText(line)
    desk.window.quick.returnPressed.emit()


def test_the_box_talks_to_the_chat(chatty):
    enter(chatty, "find out why the sky is blue")
    assert chatty.chat.sent == ["find out why the sky is blue"]
    assert chatty.window.page == "Chat" and chatty.window.quick.text() == ""
    for line in ("note: blue door", "task: open a bank account", "focus 40"):
        enter(chatty, line)
    assert len(chatty.chat.sent) == 1 and chatty.focus.state().phase == "work"
    assert chatty.notes.list()[0].text == "blue door"
    assert chatty.tasks.list()[0].title == "open a bank account"


def test_without_ai_the_box_still_works_but_admits_it_cannot_answer(chatty):
    chatty.chat.ready = False
    enter(chatty, "call mom tomorrow 5pm")
    assert chatty.tasks.list()[0].title == "call mom" and not chatty.chat.sent
    enter(chatty, "what is on my list?")
    assert "LM Studio" in chatty.window.status.text() and len(chatty.tasks.list()) == 1
    assert chatty.chat.looked == 1


def test_a_waiting_question_opens_the_bar_and_keeps_it_open(chatty):
    chatty.chat.request = object()
    chatty.chat.asked.emit()
    bar = chatty.window
    assert bar.opened and bar.page == "Chat" and bar.in_use()


def test_the_bar_is_minimal_until_asked(chatty):
    bar = chatty.window
    bar.open_bar("")
    assert bar.tabs.isHidden() and bar.stack.isHidden()
    bar.more.click()
    assert bar.page == "Tasks" and not bar.tabs.isHidden()
    bar.navs["Notes"].click()
    bar.more.click()
    assert bar.page == "" and bar.tabs.isHidden()
    bar.more.click()
    assert bar.page == "Notes"  # it remembers the last list


def test_slash_commands(chatty, qtbot):
    bar, page = chatty.window, chatty.pages["Commands"]
    bar.open_bar("")
    bar.quick.setText("/")
    assert bar.page == "Commands" and page.items.count() == len(COMMANDS)
    qtbot.keyClick(bar.quick, Qt.Key.Key_Down)
    assert page.current() == COMMANDS[1].name
    bar.quick.setText("/al")
    assert page.current() == "alarm" and page.items.count() == 2
    qtbot.keyClick(bar.quick, Qt.Key.Key_Tab)
    assert bar.quick.text() == "/alarm "
    bar.quick.clear()
    assert bar.page == ""  # back to how it was
    for line in ("/note blue door", "/task call mom tomorrow 5pm", "/alarm 7:30 swim", "/focus 40"):
        enter(chatty, line)
    assert chatty.notes.list()[0].text == "blue door" and chatty.tasks.list()[0].due.hour == 17
    assert chatty.alarms.list()[0].label == "swim" and chatty.focus.state().phase == "work"
    enter(chatty, "/focus stop")
    assert chatty.focus.state().phase == "idle"
    enter(chatty, "/sett")
    assert bar.page == "Settings" and not chatty.chat.sent  # never sent to the model
    enter(chatty, "/task")
    assert bar.quick.text() == "/task " and "Like this" in bar.status.text()
    enter(chatty, "/dance now")
    assert "don't know" in bar.status.text()
    enter(chatty, "/new")
    assert chatty.chat.sent == ["NEW"] and bar.page == "Chat"


def test_a_recent_chat_comes_back_when_the_bar_opens(chatty):
    enter(chatty, "hello")
    chatty.window.close_bar()
    chatty.window._settled()
    chatty.toggle()
    assert chatty.window.page == "Chat"


def test_the_robot_in_the_bar_copies_the_desktop_one(desk):
    def same():
        shown = desk.window.face.pixmap().toImage()
        return shown == desk.pet.picture(1).toImage()

    looks = set()
    desk.pet.clock = lambda: clock[0]
    clock = [desk.pet.frame_at]
    desk.pet.play("dance", None)
    for _ in range(6):
        clock[0] += 1
        desk.pet.tick()
        assert same()
        looks.add(desk.pet.frame)
    assert len(looks) > 3 and desk.pet.shown == "dance"
