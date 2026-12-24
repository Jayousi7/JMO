import random

import pytest
from PySide6.QtCore import QPoint, Qt

from jmo.settings import Settings
from jmo.ui.behavior import SLEEP_AFTER, Behavior
from jmo.ui.pet_window import PetWindow
from jmo.ui.sprites import Skin, SkinError


def test_behavior_rolls_then_rests_then_sleeps():
    b = Behavior(0, random.Random(1))
    b.tick(40, wander=True)
    assert b.state == "roll"
    b.tick(50, wander=True)
    assert b.state == "idle"
    b.tick(SLEEP_AFTER + 1, wander=False)
    assert b.state == "sleep"
    b.touch(SLEEP_AFTER + 2)
    assert b.state == "idle"


def test_many_pets_fluster():
    b = Behavior(0)
    assert [b.pet(t / 2) for t in range(4)] == ["happy"] * 3 + ["flustered"]
    assert b.pet(60) == "happy"


def test_settings_round_trip_and_damage(tmp_path):
    path = tmp_path / "s.json"
    Settings(5, 6, 4, False).save(path)
    assert Settings.load(path) == Settings(5, 6, 4, False)
    for bad in ("{oops", "[]", '{"scale": 99, "x": "a"}'):
        path.write_text(bad)
        assert Settings.load(path) == Settings()


def test_skin_frames_and_errors(qapp, tmp_path):
    skin = Skin()
    assert {"idle", "roll", "sleep", "alarm", "print", "proud"} <= set(skin.states)
    assert skin.pixmap("idle", 0, 3).width() == 144
    assert skin.animation("unknown") is skin.animation("idle")
    with pytest.raises(SkinError):
        Skin(tmp_path)


def test_click_pets_and_drag_moves(qtbot):
    pet = PetWindow(Skin(), Settings(x=100, y=100, wander=False))
    qtbot.addWidget(pet)
    qtbot.addWidget(pet.bubble)
    pet.show()
    qtbot.mouseClick(pet, Qt.MouseButton.LeftButton, pos=QPoint(60, 80))
    assert pet.behavior.state == "happy" and pet.bubble.isVisible()
    start = pet.pos()
    with qtbot.waitSignal(pet.changed):
        qtbot.mousePress(pet, Qt.MouseButton.LeftButton, pos=QPoint(60, 80))
        qtbot.mouseMove(pet, QPoint(100, 110))
        qtbot.mouseRelease(pet, Qt.MouseButton.LeftButton, pos=QPoint(60, 80))
    assert pet.pos() != start


def test_offscreen_position_is_recovered(qtbot):
    pet = PetWindow(Skin(), Settings(x=99999, y=99999))
    qtbot.addWidget(pet)
    assert pet.screen_area().contains(pet.geometry())
