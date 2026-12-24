"""OllamaClient against a real local HTTP server that plays Ollama."""

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jmo.agent import ollama_client as oc

MESSAGES = [{"role": "user", "content": "hi"}]


def ndjson(*events):
    return b"".join(json.dumps(event).encode() + b"\n" for event in events)


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            self.reply()

        def do_POST(self):
            length = int(self.headers["Content-Length"])
            self.server.requests.append(json.loads(self.rfile.read(length)))
            self.reply()

        def reply(self):
            self.server.paths.append(self.path)
            if self.server.stall_headers:
                self.server.reached.set()
                self.server.release.wait(10)
                return
            self.send_response(self.server.status)
            self.send_header("Transfer-Encoding", "chunked")
            if self.server.close_header:
                self.send_header("Connection", "close")
            self.end_headers()
            for part in self.server.parts:
                self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
                self.wfile.flush()
            if self.server.stall_body:
                self.server.reached.set()
                self.server.release.wait(10)
                self.close_connection = True
                return
            self.wfile.write(b"0\r\n\r\n")

        def log_message(self, *args):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads = True
    http.handle_error = lambda *args: None  # cancelled clients hang up; that is the point
    http.status, http.parts, http.paths, http.requests = 200, [], [], []
    http.stall_headers = http.stall_body = http.close_header = False
    http.reached, http.release = threading.Event(), threading.Event()
    http.url = f"http://127.0.0.1:{http.server_port}"
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield http
    http.release.set()
    http.shutdown()
    http.server_close()


def client(server, **options):
    return oc.OllamaClient(server.url, "tiny", **options)


def test_streams_text_thinking_and_tool_calls(server):
    call = {"function": {"index": 0, "name": "task_add", "arguments": {"title": "Tea ☕"}}}
    body = ndjson(
        {"message": {"role": "assistant", "content": "", "thinking": "hmm"}, "done": False},
        {"message": {"content": "Héllo "}, "done": False},
        {"message": {"content": "there", "tool_calls": [call]}, "done": False},
        {"message": {"content": ""}, "done": True, "done_reason": "stop"},
    )
    server.parts = [body[:50], body[50:130], body[130:]]  # network splits ignore line ends
    chunks = list(client(server).chat(MESSAGES, [{"type": "function"}]))
    assert "".join(c.text for c in chunks) == "Héllo there"
    assert "".join(c.thinking for c in chunks) == "hmm"
    assert [t for c in chunks for t in c.tool_calls] == [
        oc.ToolCall("task_add", {"title": "Tea ☕"})
    ]
    assert chunks[-1].done and chunks[-1].done_reason == "stop"
    (sent,) = server.requests
    assert sent["model"] == "tiny" and sent["stream"] is True and sent["messages"] == MESSAGES
    assert sent["tools"] == [{"type": "function"}] and sent["options"]["num_ctx"] == 8192
    assert "think" not in sent


def test_text_arrives_before_the_reply_is_complete(server):
    server.parts, server.stall_body = [ndjson({"message": {"content": "early"}})], True
    stream = client(server).chat(MESSAGES)
    assert next(stream).text == "early"
    stream.close()


def test_lists_models(server):
    server.parts = [b'{"models": [{"name": "a:8b"}, {"model": "b:4b"}]}']
    assert client(server).is_available()
    assert client(server).list_models() == ["a:8b", "b:4b"]
    assert server.paths == ["/api/tags"] * 2 + ["/api/show"] * 2


def test_not_running():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    down = oc.OllamaClient(f"127.0.0.1:{port}", "tiny", connect_timeout=0.5)
    assert not down.is_available()
    with pytest.raises(oc.OllamaNotRunning):
        down.list_models()
    with pytest.raises(oc.OllamaNotRunning):
        list(down.chat(MESSAGES))


@pytest.mark.parametrize(
    ("status", "message", "expected"),
    [
        (404, "model 'tiny' not found", oc.ModelMissing),
        (404, "404 page not found", oc.OllamaResponseError),
        (400, "tiny does not support tools", oc.ToolsUnsupported),
        (500, "out of memory", oc.OllamaResponseError),
    ],
)
def test_http_errors(server, status, message, expected):
    server.status, server.parts = status, [json.dumps({"error": message}).encode()]
    with pytest.raises(expected):
        list(client(server).chat(MESSAGES))


@pytest.mark.parametrize(
    "body",
    [
        ndjson({"message": {"content": "par"}}),  # ends without done
        ndjson({"message": {"content": "par"}}, {"error": "model crashed"}),
        b"not json\n",
        b"[]\n",
        ndjson({"message": {"tool_calls": ["junk"]}}),
    ],
)
def test_broken_streams_are_errors(server, body):
    server.parts = [body]
    with pytest.raises(oc.OllamaResponseError):
        list(client(server).chat(MESSAGES))


def test_silence_times_out(server):
    server.stall_headers = True
    with pytest.raises(oc.OllamaTimeout):
        list(client(server, read_timeout=0.2).chat(MESSAGES))


@pytest.mark.parametrize("stall", ["stall_headers", "stall_body"])
def test_cancel_interrupts_a_blocked_read(server, stall):
    setattr(server, stall, True)
    server.parts = [ndjson({"message": {"content": "a"}})]
    cancel, cancelled_at = threading.Event(), []

    def cancel_once_blocked():
        server.reached.wait(5)
        time.sleep(0.1)
        cancelled_at.append(time.monotonic())
        cancel.set()

    threading.Thread(target=cancel_once_blocked).start()
    with pytest.raises(oc.OllamaCancelled):
        list(client(server).chat(MESSAGES, cancel=cancel))
    assert time.monotonic() - cancelled_at[0] < 1


def test_reads_a_reply_from_a_server_that_closes_the_connection(server):
    server.close_header = True
    server.parts = [ndjson({"message": {"content": "bye"}, "done": True})]
    assert [c.text for c in client(server).chat(MESSAGES)] == ["bye"]


def test_cancelled_beforehand_sends_nothing(server):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(oc.OllamaCancelled):
        list(client(server).chat(MESSAGES, cancel=cancel))
    assert server.requests == []


def test_no_model_chosen_and_bad_address():
    with pytest.raises(oc.ModelMissing):
        list(oc.OllamaClient().chat(MESSAGES))
    with pytest.raises(ValueError):
        oc.OllamaClient("ftp://nope")
