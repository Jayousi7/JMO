"""LMStudioClient against a local HTTP server that plays LM Studio."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jmo.agent import lmstudio_client as lm
from jmo.agent import ollama_client as oc


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self._send(200, json.dumps(
            {"data": [{"id": "tiny-chat"}, {"id": "text-embed-1"}]}).encode())

    def do_POST(self):
        s = self.server
        s.seen = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if s.status != 200:
            self._send(s.status, s.body)
            return
        self.send_response(200)
        self.end_headers()
        for event in s.events:
            data = event if isinstance(event, str) else json.dumps(event)
            self.wfile.write(f"data: {data}\n\n".encode())
            self.wfile.flush()
        s.hold.wait(5 if s.stall else 0)

    def _send(self, status, body):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def server():
    s = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    s.status, s.body, s.events, s.stall, s.hold = 200, b"", [], False, threading.Event()
    thread = threading.Thread(target=lambda: s.serve_forever(poll_interval=0.02), daemon=True)
    thread.start()
    yield s
    s.hold.set()
    s.shutdown()
    s.server_close()


def client(s, **kw):
    return lm.LMStudioClient(f"127.0.0.1:{s.server_port}/v1", "tiny-chat", **kw)


def delta(finish=None, **d):
    return {"choices": [{"delta": d, "finish_reason": finish}]}


def part(index, name=None, arguments=""):
    return {"index": index, "function": {"name": name, "arguments": arguments}}


def test_lists_only_chat_models(server):
    assert client(server).list_models() == ["tiny-chat"]


def test_text_and_split_think_block(server):
    server.events = [delta(content="<thi"), delta(content="nk>hmm</think>\n\nHel"),
                     delta(content="lo"), delta("stop"), "[DONE]"]
    chunks = list(client(server).chat([{"role": "user", "content": "hi"}]))
    assert "".join(c.text for c in chunks) == "Hello"
    assert "".join(c.thinking for c in chunks) == "hmm" and chunks[-1].done


def test_tool_calls_are_joined_from_pieces(server):
    server.events = [
        delta(tool_calls=[part(0, "note_add", '{"te')]), delta(tool_calls=[part(0, "", 'xt":"a"}')]),
        delta(tool_calls=[part(1, "task_list")]), delta(tool_calls=[part(2, "bad", "{oops")]),
        delta("tool_calls"), "[DONE]"]
    last = list(client(server).chat([{"role": "user", "content": "x"}], [{"type": "function"}]))[-1]
    assert last.tool_calls == (oc.ToolCall("note_add", {"text": "a"}), oc.ToolCall("task_list", {}),
                               oc.ToolCall("bad", "{oops"))
    assert server.seen["tools"] and server.seen["stream"] is True


def test_history_gets_matching_ids():
    calls = [{"function": {"name": n, "arguments": {"q": n}}} for n in "ab"]
    out = lm.to_openai([
        {"role": "system", "content": "s"}, {"role": "user", "content": "u"},
        {"role": "assistant", "content": "", "tool_calls": calls, "thinking": "secret"},
        {"role": "tool", "tool_name": "a", "content": "1"},
        {"role": "tool", "tool_name": "b", "content": "2"}, {"role": "system", "content": "end"}])
    ids = [c["id"] for c in out[2]["tool_calls"]]
    assert ids == [out[3]["tool_call_id"], out[4]["tool_call_id"]] and len(set(ids)) == 2
    assert json.loads(out[2]["tool_calls"][0]["function"]["arguments"]) == {"q": "a"}
    assert out[5]["role"] == "user" and "secret" not in json.dumps(out)


@pytest.mark.parametrize("status, body, kind", [
    (404, b'{"error": {"message": "Model tiny not found"}}', oc.ModelMissing),
    (400, b'{"error": "context overflow"}', oc.OllamaResponseError),
    (500, b"boom", oc.OllamaResponseError)])
def test_http_errors(server, status, body, kind):
    server.status, server.body = status, body
    with pytest.raises(kind):
        list(client(server).chat([]))


@pytest.mark.parametrize("events", [
    [delta(content="half")], ["{nope"], [{"error": {"message": "crashed"}}], ["[]"]])
def test_broken_streams(server, events):
    server.events = events
    with pytest.raises(oc.OllamaResponseError):
        list(client(server).chat([]))


def test_cancel_and_timeout(server):
    server.events, server.stall = [delta(content="a")], True
    cancel = threading.Event()
    threading.Timer(0.2, cancel.set).start()
    start = time.monotonic()
    with pytest.raises(oc.OllamaCancelled):
        list(client(server).chat([], cancel=cancel))
    assert time.monotonic() - start < 1.5
    with pytest.raises(oc.OllamaTimeout):
        list(client(server, read_timeout=0.2).chat([]))


def test_not_running_and_bad_address():
    with pytest.raises(oc.OllamaNotRunning):
        lm.LMStudioClient("127.0.0.1:9", connect_timeout=0.3).list_models()
    for bad in ("ftp://x", "", "http://x:notaport"):
        with pytest.raises(ValueError):
            lm.LMStudioClient(bad)
