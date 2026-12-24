"""The scorer must pass a perfect model and fail a useless one."""

import importlib.util
import json
from pathlib import Path

from jmo.agent.ollama_client import ChatChunk, ToolCall

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("score_model", ROOT / "tools/score_model.py")
score = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score)
DATA = json.loads(score.PHRASES.read_text(encoding="utf-8"))


class Scripted:
    def __init__(self, calls):
        self.calls = calls

    def chat(self, messages, tools=None, cancel=None):
        calls, self.calls = self.calls, ()
        yield ChatChunk(text="" if calls else "Done.", tool_calls=tuple(calls), done=True)


def test_perfect_model_passes_every_phrase():
    for case in DATA["cases"]:
        calls = [ToolCall(s["tool"], s["args"]) for s in case["expect"]]
        assert score.run_case(Scripted(calls), DATA, case) == (True, ""), case["say"]


def test_wrong_models_fail():
    needs = next(c for c in DATA["cases"] if c["expect"])
    idle = next(c for c in DATA["cases"] if not c["expect"])
    assert not score.run_case(Scripted([]), DATA, needs)[0]
    assert not score.run_case(Scripted([ToolCall("note_add", {"text": "x"})]), DATA, idle)[0]
