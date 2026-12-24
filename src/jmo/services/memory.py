"""What JMO remembers: durable facts, recent chat messages and a rolling summary."""

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from jmo.db import clean_text, fetch, fts_query, words
from jmo.services import Clock, dump, load, local_zone

ROLES = ("system", "user", "assistant", "tool")

# Skipped in recall() so that "what is my ..." does not match every fact.
STOPWORDS = frozenset(
    (  # noqa: SIM905
        "a an and are as at be but by can did do does for from had has have how i in is it its me my"
        " of on or our s so t that the their them they this to was we were what when where which who"
        " why will with you your"
    ).split()
)


@dataclass(frozen=True)
class Fact:
    id: int
    text: str
    created_at: datetime


@dataclass(frozen=True)
class Message:
    id: int
    role: str
    content: str
    created_at: datetime


@dataclass(frozen=True)
class Chat:
    id: int
    title: str
    updated_at: datetime


def _key(text: str) -> str:
    return " ".join(text.split()).casefold()


class MemoryService:
    def __init__(self, conn: sqlite3.Connection, now: Clock):
        self._conn, self._now = conn, now
        self.chat: int | None = None  # the open chat; None until something is said in a new one

    def remember(self, text: str) -> Fact:
        """Save a fact, or return the existing one that says the same."""
        text = clean_text(text, "A memory")
        with self._conn:
            self._conn.execute(
                "INSERT INTO facts (text, key, created_at) VALUES (?, ?, ?)"
                " ON CONFLICT (key) DO NOTHING",
                (text, _key(text), dump(self._now())),
            )
        return self._fact(
            self._conn.execute("SELECT * FROM facts WHERE key = ?", (_key(text),)).fetchone()
        )

    def update(self, id: int, text: str) -> Fact:
        fetch(self._conn, "facts", id)
        text = clean_text(text, "A memory")
        try:
            with self._conn:
                self._conn.execute(
                    "UPDATE facts SET text = ?, key = ? WHERE id = ?", (text, _key(text), id)
                )
        except sqlite3.IntegrityError:
            raise ValueError("Another memory already says that.") from None
        return self.get(id)

    def forget(self, id: int) -> None:
        fetch(self._conn, "facts", id)
        with self._conn:
            self._conn.execute("DELETE FROM facts WHERE id = ?", (id,))

    def get(self, id: int) -> Fact:
        return self._fact(fetch(self._conn, "facts", id))

    def list(self) -> list[Fact]:
        """Newest first."""
        return [self._fact(r) for r in self._conn.execute("SELECT * FROM facts ORDER BY id DESC")]

    def recall(self, query: str, limit: int = 6) -> "list[Fact]":
        """Facts sharing any meaningful word (or word start) with the query, best first."""
        terms = words(query)
        terms = [t for t in terms if t not in STOPWORDS] or terms
        # Prefixes find "cats" from "cat"; this also finds "cat" from "cats".
        terms += [t[:-1] for t in terms if len(t) > 3 and t.endswith("s")]
        if not terms:
            return []
        rows = self._conn.execute(
            "SELECT facts.* FROM facts_fts JOIN facts ON facts.id = facts_fts.rowid"
            " WHERE facts_fts MATCH ? ORDER BY bm25(facts_fts), facts.id DESC LIMIT ?",
            (fts_query(terms, "OR"), max(0, limit)),
        )
        return [self._fact(row) for row in rows]

    def add_message(self, role: str, content: str) -> Message:
        if role not in ROLES:
            raise ValueError(f"The role must be one of: {', '.join(ROLES)}.")
        content = content.encode("utf-8", "replace").decode()
        with self._conn:
            at = dump(self._now())
            if self.chat is None:
                title = " ".join(content.split())
                title = title if len(title) <= 60 else title[:59] + "…"
                self.chat = self._conn.execute(
                    "INSERT INTO chats (title, summary, updated_at) VALUES (?, '', ?)", (title, at)
                ).lastrowid
            self._conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (at, self.chat))
            cursor = self._conn.execute(
                "INSERT INTO messages (role, content, created_at, chat_id) VALUES (?, ?, ?, ?)",
                (role, content, at, self.chat),
            )
        return self._message(fetch(self._conn, "messages", cursor.lastrowid))

    def recent_messages(self, limit: int = 20) -> "list[Message]":
        """The last `limit` messages of the open chat, oldest first."""
        rows = self._conn.execute(
            "SELECT * FROM messages WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
            (self.chat, max(0, limit)),
        ).fetchall()
        return [self._message(row) for row in reversed(rows)]

    def get_summary(self) -> str:
        row = self._conn.execute("SELECT summary FROM chats WHERE id = ?", (self.chat,)).fetchone()
        return row["summary"] if row else ""

    def set_summary(self, text: str, chat: int | None = None) -> None:
        """Save it for `chat`, or the open one. The user may have moved on while it was written."""
        text = text.strip().encode("utf-8", "replace").decode()
        with self._conn:
            self._conn.execute(
                "UPDATE chats SET summary = ? WHERE id = ?", (text, chat or self.chat)
            )

    # Chats
    def chats(self, query: str = "", limit: int = 100) -> "list[Chat]":
        """Newest first. Every word of the query must appear somewhere in the chat."""
        sql, values = "SELECT * FROM chats", []
        for i, word in enumerate(query.split()):
            like = "%" + re.sub(r"([\\%_])", r"\\\1", word) + "%"
            sql += (" AND" if i else " WHERE") + (
                " (title LIKE ? ESCAPE '\\' OR id IN"
                " (SELECT chat_id FROM messages WHERE content LIKE ? ESCAPE '\\'))"
            )
            values += [like, like]
        rows = self._conn.execute(f"{sql} ORDER BY updated_at DESC, id DESC LIMIT ?",
                                  (*values, limit))
        zone = local_zone(self._now())
        return [Chat(r["id"], r["title"], load(r["updated_at"], zone)) for r in rows]

    def new_chat(self) -> None:
        self.chat = None

    def open_chat(self, id: int) -> None:
        self.chat = fetch(self._conn, "chats", id)["id"]

    def delete_chat(self, id: int) -> None:
        fetch(self._conn, "chats", id)
        with self._conn:
            self._conn.execute("DELETE FROM chats WHERE id = ?", (id,))
        if self.chat == id:
            self.chat = None

    def _fact(self, row: sqlite3.Row) -> Fact:
        return Fact(row["id"], row["text"], load(row["created_at"], local_zone(self._now())))

    def _message(self, row: sqlite3.Row) -> Message:
        created_at = load(row["created_at"], local_zone(self._now()))
        return Message(row["id"], row["role"], row["content"], created_at)
