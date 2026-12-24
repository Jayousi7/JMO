"""SQLite connection, migrations and small query helpers shared by the services."""

import re
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable
from pathlib import Path


def _fts(table: str, *columns: str) -> tuple[str, ...]:
    """An external-content FTS5 index named `<table>_fts`, kept in sync by triggers."""
    cols = ", ".join(columns)
    old = ", ".join(f"old.{c}" for c in columns)
    new = ", ".join(f"new.{c}" for c in columns)
    index = f"{table}_fts"
    remove = f"INSERT INTO {index}({index}, rowid, {cols}) VALUES ('delete', old.id, {old});"
    insert = f"INSERT INTO {index}(rowid, {cols}) VALUES (new.id, {new});"
    return (
        (
            f"CREATE VIRTUAL TABLE {index} USING fts5({cols}, content='{table}',"
            " content_rowid='id', tokenize='unicode61 remove_diacritics 2')"
        ),
        f"CREATE TRIGGER {table}_ai AFTER INSERT ON {table} BEGIN {insert} END",
        f"CREATE TRIGGER {table}_ad AFTER DELETE ON {table} BEGIN {remove} END",
        f"CREATE TRIGGER {table}_au AFTER UPDATE ON {table} BEGIN {remove} {insert} END",
    )


# Append only: entry N upgrades user_version N to N + 1. Instants are stored as UTC ISO text.
MIGRATIONS: list[tuple[str, ...]] = [
    (
        """CREATE TABLE notes (
            id INTEGER PRIMARY KEY, text TEXT NOT NULL, tags TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""",
        *_fts("notes", "text", "tags"),
        """CREATE TABLE tasks (
            id INTEGER PRIMARY KEY, title TEXT NOT NULL, due TEXT, repeat TEXT,
            created_at TEXT NOT NULL, completed_at TEXT,
            next_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL)""",
        "CREATE INDEX tasks_next ON tasks(next_id)",
        # next_wall is a naive wall time in `tz` ('' = whatever the local zone is now).
        """CREATE TABLE alarms (
            id INTEGER PRIMARY KEY, time TEXT NOT NULL, label TEXT NOT NULL, date TEXT,
            days TEXT NOT NULL, tz TEXT NOT NULL, enabled INTEGER NOT NULL,
            next_wall TEXT, snooze_until TEXT)""",
        """CREATE TABLE focus_timer (
            id INTEGER PRIMARY KEY CHECK (id = 1), phase TEXT NOT NULL, ends_at TEXT NOT NULL,
            paused_seconds REAL, work_seconds REAL NOT NULL, break_seconds REAL NOT NULL)""",
        """CREATE TABLE focus_sessions (
            id INTEGER PRIMARY KEY, ended_at TEXT NOT NULL, seconds REAL NOT NULL)""",
        "CREATE INDEX focus_sessions_ended ON focus_sessions(ended_at)",
        """CREATE TABLE facts (
            id INTEGER PRIMARY KEY, text TEXT NOT NULL, key TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL)""",
        *_fts("facts", "text"),
        """CREATE TABLE messages (
            id INTEGER PRIMARY KEY, role TEXT NOT NULL, content TEXT NOT NULL,
            created_at TEXT NOT NULL)""",
        "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    ),
    (  # separate chats; everything said so far becomes one of them
        """CREATE TABLE chats (
            id INTEGER PRIMARY KEY, title TEXT NOT NULL, summary TEXT NOT NULL,
            updated_at TEXT NOT NULL)""",
        """INSERT INTO chats SELECT 1, 'Earlier messages',
            COALESCE((SELECT value FROM meta WHERE key = 'chat_summary'), ''), MAX(created_at)
            FROM messages GROUP BY NULL""",  # one row, or none without messages
        "ALTER TABLE messages ADD COLUMN chat_id INTEGER REFERENCES chats(id) ON DELETE CASCADE",
        "UPDATE messages SET chat_id = 1",
        "CREATE INDEX messages_chat ON messages(chat_id)",
        "DELETE FROM meta WHERE key = 'chat_summary'",
    ),
    (  # friendship: every finished task and focus session is written down once, by triggers
        """CREATE TABLE friendship (
            id INTEGER PRIMARY KEY CHECK (id = 1), points INTEGER NOT NULL,
            level INTEGER NOT NULL)""",  # the last level that was celebrated
        # points is NULL until counted. ref has the creation time because ids are used again.
        """CREATE TABLE friendship_log (
            id INTEGER PRIMARY KEY, what TEXT NOT NULL, ref TEXT NOT NULL, at TEXT NOT NULL,
            seconds REAL, points INTEGER, UNIQUE (what, ref))""",
        "CREATE INDEX friendship_log_at ON friendship_log(at)",
        "CREATE INDEX friendship_log_new ON friendship_log(id) WHERE points IS NULL",
        """INSERT INTO friendship_log (what, ref, at, points)
            SELECT 'task', id || ' ' || created_at, completed_at, 0 FROM tasks
            WHERE completed_at IS NOT NULL""",
        """INSERT INTO friendship SELECT 1, min(150, 5 * (
            (SELECT count(*) FROM friendship_log)
            + (SELECT count(*) FROM focus_sessions WHERE seconds >= 300))), 1""",
        """CREATE TRIGGER friendship_task AFTER UPDATE OF completed_at ON tasks
            WHEN NEW.completed_at IS NOT NULL AND OLD.completed_at IS NULL BEGIN
            INSERT OR IGNORE INTO friendship_log (what, ref, at)
            VALUES ('task', NEW.id || ' ' || NEW.created_at, NEW.completed_at); END""",
        """CREATE TRIGGER friendship_focus AFTER INSERT ON focus_sessions BEGIN
            INSERT OR IGNORE INTO friendship_log (what, ref, at, seconds)
            VALUES ('focus', NEW.id || ' ' || NEW.ended_at, NEW.ended_at, NEW.seconds); END""",
    ),
]


def connect(path: str | Path,
            before_upgrade: Callable[[sqlite3.Connection], None] | None = None,
            ) -> sqlite3.Connection:
    """Open (creating if needed) the database at `path` and bring its schema up to date.

    before_upgrade is called when an existing database is about to be changed for this version.
    """
    in_memory = str(path) == ":memory:"
    if not in_memory:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if not in_memory:
            conn.execute("PRAGMA journal_mode = WAL")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if before_upgrade and 0 < version < len(MIGRATIONS):
            before_upgrade(conn)
        _migrate(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    while True:
        conn.execute("BEGIN IMMEDIATE")
        with conn:  # commits, or rolls back this whole step on error
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise RuntimeError(
                    f"This database is version {version}, but this JMO only knows version"
                    f" {len(MIGRATIONS)}. Please update JMO."
                )
            if version == len(MIGRATIONS):
                return
            for statement in MIGRATIONS[version]:
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {version + 1}")


def fetch(conn: sqlite3.Connection, table: str, id: int) -> sqlite3.Row:
    """The row with this id; LookupError if there is none."""
    row = None
    if isinstance(id, int) and abs(id) < 2**63:
        row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (id,)).fetchone()
    if row is None:
        raise LookupError(f"There is no {table.rstrip('s')} with id {id}.")
    return row


def clean_text(text: str, what: str) -> str:
    """Stripped, storable text; ValueError when it is empty."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"{what} cannot be empty.")
    return text.strip().encode("utf-8", "replace").decode()


def words(query: str) -> list[str]:
    """Distinct lowercase words of arbitrary text, split the way the FTS tokenizer splits."""
    found = re.findall(r"[^\W_]+", unicodedata.normalize("NFC", query).lower())
    return list(dict.fromkeys(found))[:64]


def fts_query(terms: Iterable[str], operator: str) -> str:
    """Prefix-match expression from words(); quoting keeps AND/OR/NEAR literal."""
    return f" {operator} ".join(f'"{term}"*' for term in terms)
