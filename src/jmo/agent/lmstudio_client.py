"""Streaming client for LM Studio's OpenAI-compatible server, standard library only.

It takes the same neutral messages as OllamaClient, so the agent loop works with either.
"""

from __future__ import annotations

import http.client
import json
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import quote, urlsplit

from jmo.agent.ollama_client import (
    CancelFlag,
    ChatChunk,
    ModelMissing,
    OllamaCancelled,
    OllamaError,
    OllamaNotRunning,
    OllamaResponseError,
    OllamaTimeout,
    ToolCall,
    _ReplySocket,
)

DEFAULT_URL = "http://127.0.0.1:1234/v1"
OPEN, CLOSE = "<think>", "</think>"


def to_openai(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add the call ids OpenAI's format wants; tool results follow their calls in order."""
    out, waiting, count = [], [], 0
    for m in messages:
        if m["role"] == "assistant":
            item = {"role": "assistant", "content": m.get("content") or ""}
            waiting = []
            for call in m.get("tool_calls", ()):
                count += 1
                waiting.append(f"call_{count}")
                f = call["function"]
                item.setdefault("tool_calls", []).append({
                    "id": waiting[-1], "type": "function",
                    "function": {"name": f["name"], "arguments": json.dumps(f["arguments"])},
                })
            out.append(item)
        elif m["role"] == "tool":
            id = waiting.pop(0) if waiting else "call_0"
            out.append({"role": "tool", "tool_call_id": id, "content": m["content"]})
        elif m["role"] == "system" and out:
            # Many chat templates only accept a system message at the very start.
            out.append({"role": "user", "content": m["content"]})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


class ThinkFilter:
    """Splits a leading <think>...</think> block from the answer, across chunk borders."""

    def __init__(self):
        self.mode, self.held = "start", ""

    def feed(self, text: str) -> tuple[str, str]:
        """Return (answer, thinking)."""
        if self.mode == "text":
            return text, ""
        self.held += text
        if self.mode == "start":
            lead = self.held.lstrip()
            if len(lead) < len(OPEN) and OPEN.startswith(lead):
                return "", ""
            if not lead.startswith(OPEN):
                self.mode = "text"
                return self.flush(), ""
            self.mode, self.held = "think", lead[len(OPEN):]
        if CLOSE not in self.held:
            return "", ""
        thinking, _, answer = self.held.partition(CLOSE)
        self.mode, self.held = "text", ""
        return answer.lstrip(), thinking

    def flush(self) -> str:
        text, self.held = self.held, ""
        return "" if self.mode == "think" else text


class LMStudioClient:
    start_timeout = 60.0  # it looks the model up online first
    poll_seconds = 1.0

    def __init__(self, base_url: str = DEFAULT_URL, model: str = "", *,
                 connect_timeout: float = 3.0, read_timeout: float = 300.0):
        """read_timeout is the longest silence allowed; loading a model counts as silence."""
        self.model = model
        self.connect_timeout, self.read_timeout = connect_timeout, read_timeout
        self.configure(base_url)

    def configure(self, base_url: str) -> None:
        text = base_url.strip()
        try:
            parts = urlsplit(text if "://" in text else f"http://{text}")
            port = parts.port
        except ValueError as e:
            raise ValueError(f"That is not a valid address: {base_url!r}") from e
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(f"That is not a valid address: {base_url!r}")
        self._secure = parts.scheme == "https"
        self._host = parts.hostname
        self._port = port or (443 if self._secure else 1234)
        self._prefix = quote(parts.path.rstrip("/"), safe="/%") or "/v1"

    def list_models(self) -> list[str]:
        """Models that can chat. Blocks for up to a few seconds."""
        try:
            names = [m["id"] for m in self._ask("GET", f"{self._prefix}/models")["data"]]
        except (KeyError, TypeError) as e:
            raise OllamaResponseError("LM Studio returned an unreadable model list.") from e
        return [n for n in names if isinstance(n, str) and "embed" not in n.lower()]

    def install(self, name: str, report: Callable[[int, int], None], cancel: CancelFlag) -> None:
        """Let LM Studio download a model. report gets the bytes done and in total.

        LM Studio has no way to stop a download from here: cancel only stops watching it.
        """
        base = f"{self._prefix.removesuffix('/v1')}/api/v1/models/download"
        try:
            job = self._ask("POST", base, {"model": name}, self.start_timeout)
        except OllamaResponseError as e:
            if "error 404" in str(e) and "model" not in str(e).lower():
                raise OllamaResponseError("This LM Studio can't download for me. Update it, or "
                                          "download the model in LM Studio itself.") from e
            raise
        id, misses = str(job.get("job_id") or ""), 0
        while job.get("status") not in ("completed", "already_downloaded"):
            if job.get("status") not in ("downloading", "paused"):
                raise OllamaResponseError(f"LM Studio couldn't download {name}.")
            report(_number(job.get("downloaded_bytes")), _number(job.get("total_size_bytes")))
            for _ in range(10):
                if cancel.is_set():
                    raise OllamaCancelled("Cancelled.")
                time.sleep(self.poll_seconds / 10)
            try:
                job, misses = self._ask("GET", f"{base}/status/{quote(id, safe='')}"), 0
            except OllamaError:
                misses += 1  # a busy moment is no reason to give up on a long download
                if misses == 10:
                    raise

    def _ask(self, method: str, path: str, body: dict | None = None,
             timeout: float | None = None) -> dict:
        connection = self._connect(timeout or self.connect_timeout)
        try:
            connection.request(method, path, body=json.dumps(body).encode() if body else None,
                               headers={"Content-Type": "application/json"} if body else {})
            response = connection.getresponse()
            data = response.read()
            if response.status not in (200, 201, 202):
                raise self._http_error(response.status, data)
            out = json.loads(data)
        except (OSError, http.client.HTTPException) as e:
            raise self._translate(e) from e
        except ValueError as e:
            raise OllamaResponseError("LM Studio gave an unreadable answer.") from e
        finally:
            connection.close()
        if not isinstance(out, dict):
            raise OllamaResponseError("LM Studio gave an unreadable answer.")
        return out

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
             cancel: CancelFlag | None = None) -> Iterator[ChatChunk]:
        if not self.model:
            raise ModelMissing("No model has been chosen yet.")
        cancel = cancel or threading.Event()
        if cancel.is_set():
            raise OllamaCancelled("Cancelled.")
        body: dict[str, Any] = {"model": self.model, "messages": to_openai(messages),
                                "stream": True}
        if tools:
            body["tools"] = tools
        connection = self._connect(self.read_timeout)
        connection.response_class = lambda sock, *a, **kw: http.client.HTTPResponse(
            _ReplySocket(sock, cancel, self.read_timeout), *a, **kw)
        try:
            connection.request("POST", f"{self._prefix}/chat/completions",
                               body=json.dumps(body).encode(),
                               headers={"Content-Type": "application/json"})
            with connection.getresponse() as response:
                if response.status != 200:
                    raise self._http_error(response.status, response.read(64 * 1024))
                yield from self._read(response, cancel)
        except (OSError, http.client.HTTPException, OllamaError) as e:
            if cancel.is_set():
                raise OllamaCancelled("Cancelled.") from e
            raise self._translate(e) from e
        finally:
            connection.close()

    def _read(self, response, cancel: CancelFlag) -> Iterator[ChatChunk]:
        calls: dict[int, dict[str, str]] = {}
        think, reason = ThinkFilter(), None
        while line := response.readline():
            if cancel.is_set():
                raise OllamaCancelled("Cancelled.")
            if not line.startswith(b"data:"):
                continue  # blank separators, comments and event names
            payload = line[5:].strip()
            if payload == b"[DONE]":
                break
            try:
                data = json.loads(payload)
                if data.get("error"):
                    raise OllamaResponseError(f"LM Studio error: {_detail(data)}")
                choice = (data.get("choices") or [{}])[0]
                delta = choice.get("delta") or {}
                for part in delta.get("tool_calls") or ():
                    call = calls.setdefault(part.get("index", 0), {"name": "", "arguments": ""})
                    f = part.get("function") or {}
                    call["name"] = call["name"] or f.get("name") or ""
                    call["arguments"] += f.get("arguments") or ""
                text, thinking = think.feed(delta.get("content") or "")
                thinking += delta.get("reasoning_content") or delta.get("reasoning") or ""
            except (ValueError, AttributeError, TypeError, IndexError) as e:
                raise OllamaResponseError("LM Studio sent an unreadable reply.") from e
            reason = choice.get("finish_reason") or reason
            if text or thinking:
                yield ChatChunk(text=text, thinking=thinking)
        if reason is None:
            raise OllamaResponseError("LM Studio stopped before finishing its reply.")
        yield ChatChunk(text=think.flush(), done=True, done_reason=reason, tool_calls=tuple(
            ToolCall(c["name"], _arguments(c["arguments"])) for _, c in sorted(calls.items())))

    def _connect(self, read_timeout: float) -> http.client.HTTPConnection:
        kind = http.client.HTTPSConnection if self._secure else http.client.HTTPConnection
        connection = kind(self._host, self._port, timeout=self.connect_timeout)
        try:
            connection.connect()
        except OSError as e:
            connection.close()
            raise OllamaNotRunning(
                f"LM Studio's server isn't answering at {self._host}:{self._port}.") from e
        connection.sock.settimeout(read_timeout)
        return connection

    @staticmethod
    def _translate(error: Exception) -> OllamaError:
        if isinstance(error, OllamaError):
            return error
        if isinstance(error, TimeoutError):
            return OllamaTimeout("LM Studio took too long to answer.")
        return OllamaResponseError(f"The connection to LM Studio broke ({type(error).__name__}).")

    def _http_error(self, status: int, body: bytes) -> OllamaError:
        try:
            detail = _detail(json.loads(body))
        except (ValueError, TypeError, AttributeError):
            detail = body.decode("utf-8", "replace").strip()[:200] or "no details"
        low = detail.lower()
        if "model" in low and any(w in low for w in ("not found", "no models", "not loaded")):
            return ModelMissing(f"LM Studio can't use that model: {detail}")
        return OllamaResponseError(f"LM Studio error {status}: {detail}")


def _detail(data: dict) -> str:
    error = data.get("error")
    return str(error.get("message") if isinstance(error, dict) else error or "no details")[:300]


def _number(value: Any) -> int:
    return int(value) if isinstance(value, int | float) else 0


def _arguments(text: str) -> Any:
    """Broken JSON is passed on as text; the tool registry then tells the model about it."""
    try:
        return json.loads(text) if text.strip() else {}
    except ValueError:
        return text
