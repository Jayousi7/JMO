from datetime import UTC, datetime

import pytest

from jmo import db
from jmo.services.memory import MemoryService

NOW = datetime(2026, 5, 4, 9, tzinfo=UTC)


@pytest.fixture
def memory():
    return MemoryService(db.connect(":memory:"), lambda: NOW)


def test_remember_dedupes(memory):
    fact = memory.remember(" My cat is  Miso ")
    assert (fact.text, fact.created_at) == ("My cat is  Miso", NOW)
    assert memory.remember("my CAT is miso") == fact
    assert memory.list() == [fact]
    memory.forget(fact.id)
    assert memory.list() == memory.recall("miso") == []


def test_update(memory):
    first, second = memory.remember("Likes tea"), memory.remember("Likes jazz")
    assert memory.update(first.id, "LIKES TEA").text == "LIKES TEA"
    with pytest.raises(ValueError, match="already"):
        memory.update(first.id, "likes  jazz")
    memory.update(first.id, "Likes coffee")
    assert memory.recall("tea") == []
    assert [f.id for f in memory.recall("coffee")] == [first.id]
    assert memory.get(second.id) == second


def test_recall_ranks_and_ignores_filler_words(memory):
    memory.remember("My favourite colour is green")
    cat = memory.remember("My cat Miso eats salmon")
    sister = memory.remember("My sister Ana has a cat")
    assert memory.recall("What is my cat Miso eating?") == [cat, sister]
    assert memory.recall("does my SIST have cats?")[0] == sister
    assert len(memory.recall("cat", limit=1)) == 1
    assert memory.recall("what is the weather") == []


def test_recall_odd_input(memory):
    memory.remember("plain")
    for query in ["", '"', "NOT", "NEAR(", "*", "a AND", "text:x", "\x00", "\ud800", "z " * 9999]:
        assert memory.recall(query) == []
    assert len(memory.recall('"plain" (OR')) == 1


def test_messages_and_summary(memory):
    for n in range(5):
        memory.add_message("user" if n % 2 == 0 else "assistant", f"m{n}")
    recent = memory.recent_messages(limit=3)
    assert [(m.role, m.content) for m in recent] == [
        ("user", "m2"), ("assistant", "m3"), ("user", "m4"),
    ]  # fmt: skip
    memory.set_summary("for the first chat")
    first = memory.chat
    memory.new_chat()
    assert memory.recent_messages() == [] and memory.get_summary() == ""
    memory.add_message("user", "100% new")
    memory.set_summary("late", first)  # finished after the user moved on
    assert memory.get_summary() == "" and [c.title for c in memory.chats("0% NEW")] == ["100% new"]
    memory.open_chat(first)
    assert memory.get_summary() == "late"
    memory.set_summary("one")
    memory.set_summary("two")
    assert memory.get_summary() == "two"


def test_errors(memory):
    with pytest.raises(ValueError):
        memory.remember("  ")
    with pytest.raises(ValueError):
        memory.add_message("robot", "hi")
    for call in (memory.get, memory.forget, lambda id: memory.update(id, "x")):
        with pytest.raises(LookupError):
            call(9)
