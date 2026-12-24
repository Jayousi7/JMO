import sys
from datetime import datetime, timedelta

from jmo.platform import autostart
from jmo.services.care import CareService
from jmo.settings import Settings


def make(hour, **kw):
    clock = [datetime(2027, 3, 3, hour, 0)]
    return CareService(Settings(**kw), lambda: clock[0]), clock


def test_water_and_stretch_wait_for_focus():
    care, clock = make(10)
    assert care.check() is None
    clock[0] += timedelta(minutes=61)
    assert care.check(busy=True) is None
    assert care.check() == "water" and care.check() is None
    clock[0] += timedelta(minutes=30)
    assert care.check() == "stretch"


def test_quiet_hours_and_off():
    care, clock = make(23)
    clock[0] += timedelta(hours=8)
    assert care.check() is None
    clock[0] += timedelta(hours=1, minutes=5)
    assert care.check() == "water"  # an hour after the last quiet check, not a pile-up
    off, clock = make(10, water_minutes=0, stretch_minutes=0)
    clock[0] += timedelta(hours=5)
    assert off.check() is None


def test_bedtime_once_a_night_even_past_midnight():
    care, clock = make(23, bedtime_on=True, bedtime="23:30")
    assert care.check() is None
    clock[0] += timedelta(minutes=45)
    assert care.check() == "bedtime"
    clock[0] += timedelta(minutes=30)
    assert care.check() is None
    clock[0] += timedelta(hours=23, minutes=30)
    assert care.check() == "bedtime"


def test_linux_autostart_file(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert not autostart.is_enabled()
    autostart.set_enabled(True)
    assert autostart.is_enabled() and '"jmo"' in autostart.desktop_file().read_text()
    autostart.set_enabled(False)
    autostart.set_enabled(False)
    assert not autostart.is_enabled()


def test_a_packaged_app_starts_the_file_the_user_has(monkeypatch):
    monkeypatch.setattr(autostart.sys, "frozen", True, raising=False)
    monkeypatch.delenv("APPIMAGE", raising=False)
    assert autostart.command() == [autostart.sys.executable]
    monkeypatch.setenv("APPIMAGE", "/home/me/JMO.AppImage")
    assert autostart.command() == ["/home/me/JMO.AppImage"]
