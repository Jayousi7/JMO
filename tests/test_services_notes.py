from datetime import UTC, datetime, timedelta

import pytest

from jmo import db
from jmo.services.notes import NotesService

ODD = ['"', "'", '"unclosed', "AND", "a OR", "NOT x", "NEAR(a b)", "*", "text:milk", "(", "-", "^a",
       "", "   ", "\x00", "a\x00b", "\ud800", "😀", "%_", "'; DROP TABLE notes;--", "x " * 5000]


@pytest.fixture
def clock():
    return [datetime(2026, 5, 4, 9, tzinfo=UTC)]


@pytest.fixture
def notes(clock):
    return NotesService(db.connect(":memory:"), lambda: clock[0])


def test_crud(notes, clock):
    note = notes.add("  Buy milk ", ["#Home", "home", "shop"])
    assert (note.text, note.tags, note.created_at) == ("Buy milk", ["Home", "shop"], clock[0])
    other = notes.add("Other")
    clock[0] += timedelta(hours=1)
    changed = notes.update(note.id, text="Buy oat milk")
    assert changed.tags == note.tags
    assert (changed.created_at, changed.updated_at) == (note.created_at, clock[0])
    assert notes.update(note.id, tags=[]).tags == []
    assert [n.id for n in notes.list()] == [note.id, other.id]
    assert len(notes.list(limit=1)) == 1
    notes.delete(note.id)
    for call in (notes.get, notes.delete, notes.update):
        with pytest.raises(LookupError):
            call(note.id)


def test_invalid(notes):
    for args in [("",), ("  ",), ("ok", [""]), ("ok", ["#"]), ("ok", "tag")]:
        with pytest.raises(ValueError):
            notes.add(*args)
    assert notes.list() == []


def test_search_prefix_tags_and_accents(notes):
    cafe = notes.add("Meet at the Café, don't be late", ["friends"])
    notes.add("Buy milk")
    for query in ["caf", "CAFE", "cafe\u0301", "late meet", "#friends", "don't"]:
        assert [n.id for n in notes.search(query)] == [cafe.id], query
    assert notes.search("cafe milk") == []


def test_index_follows_edits_and_deletes(notes):
    note = notes.add("apple", ["red"])
    notes.update(note.id, text="banana", tags=["yellow"])
    assert notes.search("apple") == notes.search("red") == []
    assert len(notes.search("banana yellow")) == 1
    notes.delete(note.id)
    assert notes.search("banana") == []


@pytest.mark.parametrize("query", ODD)
def test_search_survives_odd_input(notes, query):
    notes.add("plain text")
    assert notes.search(query) == []
