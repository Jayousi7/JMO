import errno
import os
import sqlite3
import zipfile
from datetime import datetime, timedelta

import pytest
from PySide6.QtWidgets import QMessageBox

from jmo import db
from jmo.services import backup as module
from jmo.services.backup import Backup, BackupError, BackupService, DamagedData, expired
from jmo.ui.backups import BackupKeeper, BackupRow, open_data


class Clock:
    def __init__(self):
        self.at = datetime(2026, 12, 25, 9, 0).astimezone()

    def __call__(self):
        return self.at


class Now:
    """A worker that finishes at once."""

    def run(self, job, done, failed):
        try:
            value = job()
        except Exception as e:  # noqa: BLE001
            failed(e)
        else:
            done(value)


@pytest.fixture
def service(tmp_path):
    return BackupService(tmp_path, Clock())


def add(conn, text):
    with conn:
        conn.execute("INSERT INTO notes (text, tags, created_at, updated_at)"
                     " VALUES (?, '', 'x', 'x')", (text,))


def notes(path):
    conn = sqlite3.connect(path)
    try:
        return [row[0] for row in conn.execute("SELECT text FROM notes ORDER BY id")]
    finally:
        conn.close()


def inside(backup, folder):
    out = folder / "unpacked"
    with zipfile.ZipFile(backup.path) as pack:
        pack.extractall(out)
    return notes(out / "jmo.db")


def seed(service, *texts):
    """A closed database with these notes, and settings."""
    conn = service.connect()
    for text in texts:
        add(conn, text)
    conn.close()
    (service.data / "settings.json").write_text('{"name": "Bolt"}', encoding="utf-8")


def make(service, kind="daily"):
    conn = sqlite3.connect(service.data / "jmo.db")
    try:
        return service.write(service.snapshot(conn), kind)
    finally:
        conn.close()


def later(service, **kw):
    service._now.at += timedelta(**kw)


def leftovers(folder):
    return [p.name for p in folder.rglob("*") if p.name.startswith(("partial", "restoring"))]


# Making them
def test_backup_has_what_is_only_in_the_wal_but_no_unfinished_change(service, tmp_path):
    conn = service.connect()
    conn.execute("PRAGMA wal_autocheckpoint = 0")
    add(conn, "saved")
    assert (tmp_path / "jmo.db-wal").stat().st_size > 0
    other = sqlite3.connect(tmp_path / "jmo.db")
    other.execute("INSERT INTO notes (text, tags, created_at, updated_at)"
                  " VALUES ('half', '', 'x', 'x')")
    made = service.daily(service.snapshot(conn))
    assert inside(made, tmp_path) == ["saved"]
    with pytest.raises(sqlite3.OperationalError):
        service.snapshot(other)  # its own unfinished change would get in
    other.close()
    conn.close()
    assert made.path.name == "jmo-2026-12-25-090000-daily.zip"
    assert not service.due() and not leftovers(tmp_path)


@pytest.mark.parametrize("where", ["_sync", "_check"])
def test_interrupted_write_leaves_nothing_that_looks_good(service, tmp_path, monkeypatch, where):
    seed(service, "one")

    def crash(*_):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(module, where, crash)
        m.setattr(module, "_remove", lambda *_: None)  # a real crash cleans nothing up
        with pytest.raises(KeyboardInterrupt):
            make(service)
    assert leftovers(tmp_path) and not service.list() and service.due()
    assert inside(make(service), tmp_path) == ["one"] and not leftovers(tmp_path)


def test_damaged_database_is_not_backed_up_and_old_backups_stay(service, tmp_path):
    seed(service, *("text " * 200 for _ in range(200)))
    good = make(service)
    path = tmp_path / "jmo.db"
    data = bytearray(path.read_bytes())
    data[len(data) // 2:len(data) // 2 + 20000] = b"\xff" * 20000
    path.write_bytes(data)
    later(service, days=60)
    conn = sqlite3.connect(path)
    with pytest.raises((DamagedData, sqlite3.DatabaseError)) as e:
        service.daily(service.snapshot(conn))
    conn.close()
    assert module.is_damage(e.value) and service.list() == [good] and not leftovers(tmp_path)


def test_retention_over_months():
    now, kept, seen = datetime(2026, 10, 1, 9), [], 0
    for day in range(150):
        at = now + timedelta(days=day)
        kept.insert(0, Backup(f"{day}", at, "daily"))
        gone = expired(kept, at)
        assert kept[0] not in gone
        kept = [b for b in kept if b not in gone]
        seen = max(seen, len(kept))
    ages = [(at - b.made).days for b in kept]
    assert ages[:7] == list(range(7)) and len(kept) == seen == 11
    assert 25 <= ages[-1] <= 35 and len({b.made.isocalendar()[:2] for b in kept[7:]}) == 4


def test_retention_keeps_other_kinds_and_ignores_the_future():
    now = datetime(2026, 12, 25)
    others = [Backup(f"u{i}", now - timedelta(days=i), "upgrade") for i in range(5)]
    future = [Backup(f"f{i}", now + timedelta(days=9 + i), "daily") for i in range(9)]
    only = Backup("d", now - timedelta(days=900), "daily")
    assert expired([*future, *others, only], now) == others[3:]


def test_only_own_files_are_deleted(service, tmp_path):
    seed(service, "one")
    service.folder.mkdir()
    foreign = ["jmo-2020-01-01-090000-daily.zip.bak", "my-jmo-2020-01-01-090000-daily.zip",
               "jmo-2020-01-01-daily.zip", "jmo-2020-99-01-090000-daily.zip", "holiday.zip"]
    for name in foreign:
        (service.folder / name).write_text("mine")
    for _ in range(60):
        later(service, days=1)
        conn = sqlite3.connect(tmp_path / "jmo.db")
        service.daily(service.snapshot(conn))
        conn.close()
    assert all((service.folder / name).exists() for name in foreign)
    assert len(service.list()) == 11 and len(list(service.folder.iterdir())) == 16


# Upgrades
def old_database(service, monkeypatch):
    every = db.MIGRATIONS
    monkeypatch.setattr(db, "MIGRATIONS", every[:1])
    seed(service, "old")
    monkeypatch.setattr(db, "MIGRATIONS", every)


def test_backup_before_an_upgrade(service, tmp_path, monkeypatch):
    service.connect().close()
    assert not service.list()  # a new database is not an upgrade
    for path in tmp_path.glob("jmo.db*"):
        path.unlink()
    old_database(service, monkeypatch)
    service.connect().close()
    (made,) = service.list()
    assert made.kind == "upgrade" and inside(made, tmp_path) == ["old"]
    conn = sqlite3.connect(tmp_path / "unpacked" / "jmo.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    conn.close()
    service.connect().close()
    assert len(service.list()) == 1


def test_upgrade_goes_on_when_its_backup_fails(service, tmp_path, monkeypatch):
    old_database(service, monkeypatch)
    service.folder.write_text("a file is in the way")
    conn = service.connect()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    conn.close()
    assert service.problem and notes(tmp_path / "jmo.db") == ["old"]


# Restoring
def test_restore_round_trip(service, tmp_path):
    seed(service, "one")
    made = make(service)
    later(service, hours=1)
    conn = service.connect()
    conn.execute("PRAGMA wal_autocheckpoint = 0")
    add(conn, "two")
    (tmp_path / "settings.json").write_text('{"name": "New"}', encoding="utf-8")
    service.schedule(made)
    assert service.pending() == made and notes(tmp_path / "jmo.db") == ["one", "two"]
    conn.close()
    service.apply_restore()
    assert service.restored == made and service.pending() is None
    assert notes(tmp_path / "jmo.db") == ["one"]
    assert "Bolt" in (tmp_path / "settings.json").read_text(encoding="utf-8")
    kept = service.list()[0]
    assert kept.kind == "restore" and inside(kept, tmp_path) == ["one", "two"]
    service.apply_restore()  # nothing is waiting any more
    assert len(service.list()) == 2 and not leftovers(tmp_path)
    service.schedule(kept)  # and back again
    later(service, hours=1)
    service.apply_restore()
    assert notes(tmp_path / "jmo.db") == ["one", "two"]
    assert "New" in (tmp_path / "settings.json").read_text(encoding="utf-8")


def test_restore_after_a_crash_uses_the_wal_only_for_the_kept_copy(service, tmp_path):
    seed(service, "one")
    made = make(service)
    later(service, hours=1)
    conn = service.connect()
    conn.execute("PRAGMA wal_autocheckpoint = 0")
    add(conn, "only in the wal")
    files = {p.name: p.read_bytes() for p in tmp_path.glob("jmo.db*") if "shm" not in p.name}
    conn.close()
    for name, data in files.items():  # as a crash leaves them
        (tmp_path / name).write_bytes(data)
    assert files["jmo.db-wal"]
    service.schedule(made)
    service.apply_restore()
    assert notes(tmp_path / "jmo.db") == ["one"]
    assert inside(service.list()[0], tmp_path) == ["one", "only in the wal"]


def test_restore_of_an_older_version_is_upgraded(service, tmp_path, monkeypatch):
    old_database(service, monkeypatch)
    made = make(service)
    later(service, hours=1)
    conn = service.connect()
    add(conn, "new")
    conn.close()
    service.schedule(made)
    service.apply_restore()
    conn = service.connect()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    assert conn.execute("SELECT COUNT(*) FROM chats").fetchone()[0] == 0
    conn.close()
    assert notes(tmp_path / "jmo.db") == ["old"]


def spoil(kind, service, made):
    if kind == "gone":
        made.path.unlink()
    elif kind == "cut":
        made.path.write_bytes(made.path.read_bytes()[:-200])
    elif kind == "flipped":
        data = bytearray(made.path.read_bytes())
        data[len(data) // 3] ^= 0xFF
        made.path.write_bytes(data)
    elif kind == "not a database":
        with zipfile.ZipFile(made.path, "w") as pack:
            pack.writestr("jmo.db", "hello " * 1000)
    elif kind == "no database":
        with zipfile.ZipFile(made.path, "w") as pack:
            pack.writestr("settings.json", "{}")
    elif kind == "newer":
        path = service.data / "newer.db"
        conn = db.connect(path)
        conn.execute("PRAGMA user_version = 999")
        conn.close()
        with zipfile.ZipFile(made.path, "w") as pack:
            pack.write(path, "jmo.db")


@pytest.mark.parametrize(("kind", "says"), [
    ("gone", "no longer"), ("cut", "damaged"), ("flipped", "damaged"),
    ("not a database", "damaged"), ("no database", "damaged"), ("newer", "newer JMO")])
def test_bad_backup_is_refused(service, tmp_path, kind, says):
    seed(service, "one")
    made = make(service)
    conn = service.connect()
    add(conn, "two")
    conn.close()
    spoil(kind, service, made)
    with pytest.raises(BackupError, match=says):
        service.check(made)
    service.schedule(made)
    with pytest.raises(BackupError, match=says):
        service.apply_restore()
    assert notes(tmp_path / "jmo.db") == ["one", "two"]
    assert service.pending() is None and not leftovers(tmp_path)


def test_restore_needs_a_copy_of_the_current_data_first(service, tmp_path, monkeypatch):
    seed(service, "one")
    made = make(service)
    conn = service.connect()
    add(conn, "two")
    conn.close()
    service.schedule(made)

    def full(*_):
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(service, "_pack", full)
    with pytest.raises(BackupError, match="disk is full"):
        service.apply_restore()
    assert notes(tmp_path / "jmo.db") == ["one", "two"] and not leftovers(tmp_path)


def test_marker_with_a_strange_name_is_refused(service, tmp_path):
    seed(service, "one")
    service.folder.mkdir()
    service.marker.write_text("../../secret.zip")
    with pytest.raises(BackupError):
        service.apply_restore()
    assert not service.marker.exists() and notes(tmp_path / "jmo.db") == ["one"]


# At the start and in Settings
def test_damaged_database_offers_the_newest_good_backup(service, tmp_path, monkeypatch, qapp):
    seed(service, "one")
    make(service)
    later(service, days=1)
    make(service).path.write_bytes(b"spoiled")
    (tmp_path / "jmo.db").write_bytes(b"garbage " * 2000)
    asked, answer = [], QMessageBox.StandardButton.No
    monkeypatch.setattr(QMessageBox, "question", lambda *a: asked.append(a[2]) or answer)
    with pytest.raises(sqlite3.DatabaseError):
        open_data(service)
    assert (tmp_path / "jmo.db").read_bytes().startswith(b"garbage")
    answer = QMessageBox.StandardButton.Yes
    open_data(service).close()
    assert "yesterday 09:00" in asked[1] and notes(tmp_path / "jmo.db") == ["one"]
    (raw,) = service.folder.glob("*-damaged.zip")
    with zipfile.ZipFile(raw) as pack:
        assert pack.read("jmo.db").startswith(b"garbage")
    assert all(b.path != raw for b in service.list())


def test_keeper_makes_one_a_day_and_tells_of_trouble_once(service, qapp):
    conn, said = service.connect(), []
    keeper = BackupKeeper(service, conn, Now())
    keeper.start(lambda mood, text: said.append(text))
    keeper.timer.stop()
    keeper.tick()
    assert len(service.list()) == 1
    later(service, hours=15)
    keeper.tick()
    assert len(service.list()) == 2 and not said

    later(service, days=1)
    for path in service.folder.iterdir():
        path.unlink()
    os.rmdir(service.folder)
    service.folder.write_text("in the way")
    for _ in range(200):
        keeper.tick()
    assert len(said) == 1 and "try again" in said[0]
    service.folder.unlink()
    for _ in range(60):
        keeper.tick()
    assert len(service.list()) == 1
    conn.close()


def test_settings_row(service, qtbot):
    conn, quits, opened = service.connect(), [], []
    keeper = BackupKeeper(service, conn, Now())
    row = BackupRow(keeper, lambda: quits.append(1), lambda: opened.append(1))
    qtbot.addWidget(row)
    assert row.text.text() == "None yet"
    keeper.tick()
    assert row.text.text() == "Last: today 09:00"
    row.fill_menu()
    first, _line, folder = row.menu.actions()
    assert first.text() == "today 09:00"
    folder.trigger()
    assert opened
    first.trigger()
    assert "Go back to today 09:00?" in row.text.text() and service.pending() is None
    row.no.click()
    assert row.text.text().startswith("Last") and row.no.isHidden()
    first.trigger()
    row.yes.click()
    assert service.pending() and row.yes.text() == "Quit now" and not quits
    row.yes.click()
    assert quits
    row.no.click()
    assert service.pending() is None and row.pick.isEnabled()
    service.list()[0].path.write_bytes(b"spoiled")
    first.trigger()
    assert "damaged. Nothing was changed." in row.text.text() and row.pick.isEnabled()
    conn.close()


def test_a_database_locked_by_another_program_does_not_hang(service, tmp_path):
    seed(service, "one")
    made = make(service)
    other = sqlite3.connect(tmp_path / "jmo.db")
    other.execute("PRAGMA locking_mode = EXCLUSIVE")
    add(other, "two")
    service.schedule(made)
    with pytest.raises(BackupError):
        service.apply_restore()
    other.close()
    assert notes(tmp_path / "jmo.db") == ["one", "two"] and not leftovers(tmp_path)
