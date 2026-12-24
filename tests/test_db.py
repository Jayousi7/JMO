import sqlite3
from datetime import datetime

import pytest

from jmo import db
from jmo.services.memory import MemoryService


def test_file_database_is_configured_and_reopens(tmp_path):
    path = tmp_path / "new" / "jmo.db"
    conn = db.connect(path)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    with conn:
        conn.execute("INSERT INTO meta VALUES ('k', 'v')")
    conn.close()
    assert db.connect(str(path)).execute("SELECT value FROM meta").fetchone()["value"] == "v"


def test_upgrade_keeps_data_and_failed_step_rolls_back(tmp_path, monkeypatch):
    path = tmp_path / "jmo.db"
    base = list(db.MIGRATIONS)
    conn = db.connect(path)
    with conn:
        conn.execute("INSERT INTO meta VALUES ('k', 'v')")
    conn.close()

    good = ("CREATE TABLE extra (id INTEGER)",)
    bad = ("CREATE TABLE half (id INTEGER)", "DELETE FROM meta", "NOT SQL")
    monkeypatch.setattr(db, "MIGRATIONS", [*base, good, bad])
    with pytest.raises(sqlite3.OperationalError):
        db.connect(path)

    monkeypatch.setattr(db, "MIGRATIONS", [*base, good])
    conn = db.connect(path)
    tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master")}
    assert "extra" in tables and "half" not in tables
    assert conn.execute("SELECT value FROM meta").fetchone()["value"] == "v"
    conn.close()


def test_newer_database_is_refused(tmp_path):
    path = tmp_path / "jmo.db"
    conn = db.connect(path)
    conn.execute("PRAGMA user_version = 999")
    conn.close()
    with pytest.raises(RuntimeError, match="update JMO"):
        db.connect(path)


@pytest.mark.parametrize("id", [0, 99, 2**80, "1", None])
def test_fetch_missing(id):
    with pytest.raises(LookupError):
        db.fetch(db.connect(":memory:"), "notes", id)


def test_old_messages_become_a_chat(tmp_path, monkeypatch):
    every = db.MIGRATIONS
    monkeypatch.setattr(db, "MIGRATIONS", every[:1])
    conn = db.connect(tmp_path / "a.db")
    with conn:
        conn.execute("INSERT INTO messages VALUES (1, 'user', 'hi', '2026-01-01T00:00:00+00:00')")
        conn.execute("INSERT INTO meta VALUES ('chat_summary', 'We said hi.')")
    conn.close()
    monkeypatch.setattr(db, "MIGRATIONS", every)
    conn = db.connect(tmp_path / "a.db")
    memory = MemoryService(conn, lambda: datetime.now().astimezone())
    (chat,) = memory.chats()
    memory.open_chat(chat.id)
    assert memory.recent_messages()[0].content == "hi" and memory.get_summary() == "We said hi."
    conn.close()
    assert not MemoryService(db.connect(":memory:"), memory._now).chats()
