"""Quick notes with tags and full-text search."""

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from jmo.db import clean_text, fetch, fts_query, words
from jmo.services import Clock, dump, load, local_zone


@dataclass(frozen=True)
class Note:
    id: int
    text: str
    tags: list[str]
    created_at: datetime
    updated_at: datetime


def _clean_tags(tags: Iterable[str]) -> str:
    if isinstance(tags, str):
        raise ValueError("Tags must be a list of words.")  # noqa: TRY004
    unique: dict[str, str] = {}
    for tag in tags:
        tag = clean_text(tag, "A tag").lstrip("#").strip()
        unique.setdefault(clean_text(tag, "A tag").casefold(), tag)
    return json.dumps(list(unique.values()), ensure_ascii=False)


class NotesService:
    def __init__(self, conn: sqlite3.Connection, now: Clock):
        self._conn, self._now = conn, now

    def add(self, text: str, tags: Iterable[str] = ()) -> Note:
        text, stamp = clean_text(text, "A note"), dump(self._now())
        with self._conn:
            cursor = self._conn.execute(
                "INSERT INTO notes (text, tags, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (text, _clean_tags(tags), stamp, stamp),
            )
        return self.get(cursor.lastrowid)

    def update(self, id: int, text: str | None = None, tags: Iterable[str] | None = None) -> Note:
        row = fetch(self._conn, "notes", id)
        new_text = row["text"] if text is None else clean_text(text, "A note")
        new_tags = row["tags"] if tags is None else _clean_tags(tags)
        if (new_text, new_tags) != (row["text"], row["tags"]):
            with self._conn:
                self._conn.execute(
                    "UPDATE notes SET text = ?, tags = ?, updated_at = ? WHERE id = ?",
                    (new_text, new_tags, dump(self._now()), id),
                )
        return self.get(id)

    def delete(self, id: int) -> None:
        fetch(self._conn, "notes", id)
        with self._conn:
            self._conn.execute("DELETE FROM notes WHERE id = ?", (id,))

    def get(self, id: int) -> Note:
        return self._note(fetch(self._conn, "notes", id))

    def list(self, limit: int = 50) -> list[Note]:
        """Most recently changed first."""
        rows = self._conn.execute(
            "SELECT * FROM notes ORDER BY updated_at DESC, id DESC LIMIT ?", (max(0, limit),)
        )
        return [self._note(row) for row in rows]

    def search(self, query: str, limit: int = 20) -> "list[Note]":
        """Notes whose text or tags contain every word (or word start) of the query."""
        if not (terms := words(query)):
            return []
        rows = self._conn.execute(
            "SELECT notes.* FROM notes_fts JOIN notes ON notes.id = notes_fts.rowid"
            " WHERE notes_fts MATCH ? ORDER BY bm25(notes_fts), notes.id DESC LIMIT ?",
            (fts_query(terms, "AND"), max(0, limit)),
        )
        return [self._note(row) for row in rows]

    def _note(self, row: sqlite3.Row) -> Note:
        zone = local_zone(self._now())
        return Note(
            row["id"],
            row["text"],
            json.loads(row["tags"]),
            load(row["created_at"], zone),
            load(row["updated_at"], zone),
        )
