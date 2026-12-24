import json
import random
from datetime import datetime, timedelta, timezone
from itertools import pairwise

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage, QTransform
from test_desk import Clock, FakeChime

from jmo import db
from jmo.agent.tools import ToolRegistry
from jmo.services.alarms import AlarmsService
from jmo.services.focus import FocusService
from jmo.services.friendship import (
    DAILY_LIMIT,
    LEVELS,
    OUTFITS,
    PET,
    TASK,
    TRICKS,
    FriendshipService,
)
from jmo.services.memory import MemoryService
from jmo.services.notes import NotesService
from jmo.services.tasks import TasksService
from jmo.settings import Settings
from jmo.ui.behavior import Behavior
from jmo.ui.customize import CustomizeDialog
from jmo.ui.desk import Desk
from jmo.ui.friend import Friend
from jmo.ui.pet_window import PetWindow
from jmo.ui.sprites import DEFAULT_SKIN, Skin

TZ = timezone(timedelta(hours=5, minutes=17))


class World:
    def __init__(self, conn=None):
        self.at = datetime(2026, 5, 4, 9, tzinfo=TZ)
        self.conn = conn or db.connect(":memory:")
        parts = (TasksService, FocusService, FriendshipService)
        self.tasks, self.focus, self.friendship = (p(self.conn, lambda: self.at) for p in parts)

    def points(self):
        self.friendship.count()
        return self.friendship.state().points

    def finish(self, count=1):
        for i in range(count):
            self.tasks.complete(self.tasks.add(f"Task {i}").id)

    def work(self, minutes):
        self.focus.start(minutes, 0)
        self.at += timedelta(minutes=minutes)
        assert self.focus.tick() == "work_done"


@pytest.fixture
def world():
    return World()


def test_a_task_counts_once(world):
    task = world.tasks.add("Sweep")
    for _ in range(3):
        world.tasks.complete(task.id)
        assert world.points() == TASK
        world.tasks.reopen(task.id)
        assert world.points() == TASK  # and it is never taken away
    world.tasks.complete(task.id)
    world.tasks.delete(task.id)
    world.at += timedelta(seconds=1)
    again = world.tasks.add("Mop")
    assert again.id == task.id  # SQLite uses the id again, but it is another task
    world.tasks.complete(again.id)
    assert world.points() == 2 * TASK


def test_repeating_tasks_count_every_time(world):
    task = world.tasks.add("Water plants", world.at, "daily")
    world.tasks.complete(task.id)
    world.tasks.reopen(task.id)
    world.tasks.complete(task.id)
    assert world.points() == TASK
    for n in (2, 3):
        world.at += timedelta(days=1)
        world.tasks.complete(world.tasks.list()[0].id)
        assert world.points() == n * TASK


def test_daily_limit_follows_the_local_day(world):
    world.finish(20)
    assert world.points() == DAILY_LIMIT
    world.at = world.at.replace(hour=23, minute=59)
    world.finish()
    assert world.points() == DAILY_LIMIT
    world.at += timedelta(minutes=2)
    world.finish()
    assert world.points() == DAILY_LIMIT + TASK


def test_focus_counts_by_length(world):
    world.work(25)
    assert world.points() == 12
    world.work(2)
    assert world.points() == 12  # too short
    world.focus.start(25)
    world.at += timedelta(minutes=20)
    world.focus.stop()
    assert world.points() == 12  # not finished
    world.at += timedelta(days=1)
    world.work(300)
    assert world.points() == 12 + 25


def test_petting_counts_once_a_day(world):
    for _ in range(5):
        world.friendship.pet()
    assert world.points() == PET
    world.at += timedelta(days=1)
    world.friendship.pet()
    assert world.points() == 2 * PET


def test_levels_rise_slower_and_never_fall(world):
    steps = [b - a for a, b in pairwise(LEVELS)]
    assert steps == sorted(steps) and 8 <= len(LEVELS) <= 10
    unlocks = [*OUTFITS.values(), *TRICKS.values()]
    assert sorted(unlocks) == list(range(2, len(LEVELS) + 1))
    assert world.friendship.state().level == 1 and world.friendship.state().to_next == 20
    world.finish(2)
    assert world.points() == 20 and list(world.friendship.new_levels()) == [2]
    world.friendship.celebrated()
    assert not world.friendship.new_levels()
    world.at += timedelta(days=400)
    assert world.points() == 20 and world.friendship.state().level == 2
    with world.conn:
        world.conn.execute("UPDATE friendship SET points = 5000")
    assert world.friendship.state().to_next is None
    assert world.friendship.state().level == len(LEVELS)


@pytest.mark.parametrize(("done", "points", "level"), [(0, 0, 1), (6, 30, 2), (500, 150, 4)])
def test_existing_users_start_with_credit(tmp_path, monkeypatch, done, points, level):
    every = db.MIGRATIONS
    monkeypatch.setattr(db, "MIGRATIONS", every[:2])
    old = World(db.connect(tmp_path / "a.db"))
    old.finish(done)
    old.tasks.add("Open")
    old.conn.close()
    monkeypatch.setattr(db, "MIGRATIONS", every)
    new = World(db.connect(tmp_path / "a.db"))
    assert new.points() == points and new.friendship.state().level == level
    if done:  # no second reward for what the credit already covers
        finished = next(t for t in new.tasks.list(include_done=True) if t.done)
        new.tasks.reopen(finished.id)
        new.tasks.complete(finished.id)
        assert new.points() == points
    new.tasks.complete(new.tasks.list()[0].id)
    assert new.points() == points + TASK
    new.conn.close()


# On the desktop
@pytest.fixture
def friend(qtbot, tmp_path):
    clock, conn = Clock(), db.connect(":memory:")
    pet = PetWindow(Skin(), Settings(x=100, y=300, wander=False))
    core = [s(conn, clock) for s in (NotesService, TasksService, AlarmsService, FocusService)]
    desk = Desk(pet, *core, clock, tmp_path, FakeChime())
    for w in (pet, pet.bubble, desk.window, desk.ring_window):
        qtbot.addWidget(w)
    pet.show()
    f = Friend(desk, FriendshipService(conn, clock))
    f.clock, f.conn = clock, conn
    yield f
    desk.close()


def earn(friend, points):
    with friend.conn:
        friend.conn.execute("UPDATE friendship SET points = points + ?", (points,))


def test_ticking_the_page_or_asking_the_chat_levels_up(friend, qtbot):
    desk = friend.desk
    page = desk.pages["Tasks"]
    first, second = desk.tasks.add("One"), desk.tasks.add("Two")
    page.refresh()
    page.items.item(0).setCheckState(Qt.CheckState.Checked)
    qtbot.waitUntil(lambda: page.items.count() == 1)
    registry = ToolRegistry(desk.notes, desk.tasks, desk.alarms, desk.focus,
                            MemoryService(friend.conn, friend.clock), now=friend.clock)
    left = second if desk.tasks.get(first.id).done else first
    registry.prepare("task_complete", {"id": left.id}).run()
    friend.tick()
    assert friend.friendship.state().level == 2
    assert "Friendship" not in friend.pet.bubble.text  # "Done!" is still being said
    friend.pet.bubble.hide()
    friend.pet.play("idle", None)
    friend.tick()
    assert friend.pet.behavior.state == "happy"
    assert friend.pet.bubble.text == "Friendship level 2! New outfit: scarf (in Settings)."
    friend.pet.bubble.hide()
    friend.pet.play("idle", None)
    friend.tick()
    assert friend.pet.behavior.state == "idle"  # said once


def test_many_levels_are_one_message(friend):
    earn(friend, 150)
    friend.tick()
    text = friend.pet.bubble.text
    assert "level 4" in text and "scarf, bow tie" in text and "stretch" in text
    assert not friend.friendship.new_levels() and set(friend.pet.behavior.tricks) == {"stretch"}


def test_a_level_waits_for_focus_and_alarms(friend):
    desk = friend.desk
    earn(friend, 20)
    desk.focus.start(25)
    desk.tick()
    friend.tick()
    assert friend.friendship.new_levels()
    desk.focus.stop()
    desk.tick()
    desk.alarms.add("09:30", "Tea")
    friend.clock.forward(minutes=30)
    desk.tick()
    friend.tick()
    assert desk.ringing and friend.friendship.new_levels()
    desk.dismiss()
    friend.pet.bubble.hide()
    friend.tick()
    assert not friend.friendship.new_levels() and "level 2" in friend.pet.bubble.text


def test_a_level_is_told_in_the_open_bar_but_waits_for_a_hidden_robot(friend):
    earn(friend, 20)
    friend.pet.hide()
    friend.tick()
    assert friend.friendship.new_levels()
    friend.pet.show()
    friend.desk.toggle()
    friend.tick()
    assert "level 2" in friend.desk.window.status.text() and not friend.friendship.new_levels()


def test_petting_reaches_the_friendship(friend, qtbot):
    qtbot.mouseClick(friend.pet, Qt.MouseButton.LeftButton, pos=QPoint(60, 80))
    friend.tick()
    assert friend.friendship.state().points == PET


def test_a_broken_database_does_not_stop_the_robot(friend):
    friend.conn.close()
    friend.tick()
    friend.pet.pet()
    assert friend.pet.behavior.state == "happy"


def test_tricks_play_when_idle_but_not_during_focus():
    b = Behavior(0, random.Random(1))
    b.tick(120, wander=False)
    assert b.state == "idle"  # nothing learned yet
    b.tricks = {"spin": 2.0}
    b.tick(121, wander=False, quiet=True)
    b.tick(122, wander=False)
    assert b.state == "idle"
    b.tick(235, wander=False)
    assert b.state == "spin"
    b.tick(237.1, wander=False)
    assert b.state == "idle"


# Pictures
def test_every_outfit_shows_everywhere_and_stays_inside(qapp):
    plain = Skin()
    assert set(plain.outfits) == set(OUTFITS) and set(TRICKS) <= set(plain.states)
    for style in plain.styles:
        bare = plain.variant(style, {})
        for name in plain.outfits:
            worn = plain.variant(style, {"body": "#4a5296"}, name)
            assert worn.variant(style, {}).outfit == name  # kept unless told otherwise
            assert worn.icon().pixmap(48, 48).toImage() != plain.variant(
                style, {"body": "#4a5296"}).icon().pixmap(48, 48).toImage()
            for state, anim in plain.variant(style, {}, name).states.items():
                changed = sum(a != b for a, b in zip(anim.frames, bare.states[state].frames))
                if state != "spin":  # a turned back can hide the bow tie
                    assert changed == len(anim.frames), (name, state)
    sheet = QImage(str(DEFAULT_SKIN / "joystick.png"))
    for file in plain.outfits.values():
        assert QImage(str(DEFAULT_SKIN / file)).size() == sheet.size()


def test_flipped_robot_wears_it_too(qapp):
    skin = Skin(outfit="Scarf")
    right = skin.pixmap("roll", 0, 1).toImage()
    assert skin.pixmap("roll", 0, 1, True).toImage() == right.transformed(
        QTransform().scale(-1, 1))


def test_custom_skin_without_outfits(qtbot, tmp_path, world):
    sheet = QImage(32, 32, QImage.Format.Format_ARGB32)
    sheet.fill(Qt.GlobalColor.red)
    sheet.save(str(tmp_path / "s.png"))
    meta = {"frame_size": 32, "sheet": "s.png",
            "states": {"idle": {"row": 0, "frames": 1, "ms": 100}}}
    (tmp_path / "skin.json").write_text(json.dumps(meta))
    skin = Skin(tmp_path, outfit="Scarf")
    assert skin.outfits == {} and skin.outfit == ""
    settings = Settings(outfit="Scarf")
    dialog = CustomizeDialog(skin, settings, False, world.friendship)
    qtbot.addWidget(dialog)
    dialog.accept()
    assert settings.outfit == "Scarf"  # kept for the normal robot
    pet = PetWindow(skin, settings)
    qtbot.addWidget(pet)
    pet.set_tricks(list(TRICKS))
    assert pet.behavior.tricks == {}
    meta["outfits"] = {"Gone": "gone.png"}
    (tmp_path / "skin.json").write_text(json.dumps(meta))
    assert Skin(tmp_path, outfit="Gone").animation("idle").frames[0] == sheet


def test_dialog_locks_outfits_by_level(qtbot, world, tmp_path):
    world.finish(2)
    world.points()
    settings = Settings()
    dialog = CustomizeDialog(Skin(), settings, False, world.friendship)
    qtbot.addWidget(dialog)
    box = dialog.outfit_box
    free = [box.itemText(i) for i in range(box.count()) if box.model().item(i).isEnabled()]
    assert free == ["None", "Scarf"] and "Tiny cape (level 10)" in [
        box.itemText(i) for i in range(box.count())]
    assert dialog.level.text() == "Level 2, 40 points to the next"
    box.setCurrentIndex(1)
    assert dialog.skin.outfit == "Scarf"
    dialog.accept()
    settings.save(tmp_path / "s.json")
    assert Settings.load(tmp_path / "s.json").outfit == "Scarf"
    again = CustomizeDialog(dialog.skin, settings, False, world.friendship)
    qtbot.addWidget(again)
    assert again.outfit_box.currentText() == "Scarf"
    again.outfit_box.setCurrentIndex(0)
    again.accept()
    assert settings.outfit == ""
