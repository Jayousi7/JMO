"""Small streaming client for Ollama's native HTTP API, standard library only."""

from __future__ import annotations

import http.client
import io
import json
import select
import socket
import ssl
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import quote, urlsplit

DEFAULT_BASE_URL = "http://127.0.0.1:11434"
_CANCEL_POLL_SECONDS = 0.05


class OllamaError(Exception):
    """Base class. Messages are readable enough to show to the user."""


class OllamaNotRunning(OllamaError):
    """Nothing is answering at the configured address."""


class ModelMissing(OllamaError):
    """The configured model is not installed."""


class ToolsUnsupported(OllamaError):
    """The configured model cannot call tools."""


class OllamaTimeout(OllamaError):
    """Ollama accepted the connection but stopped answering."""


class OllamaResponseError(OllamaError):
    """An HTTP error, an error inside the stream, or an unreadable response."""


class OllamaCancelled(OllamaError):
    """The caller's cancel flag was set."""


class CancelFlag(Protocol):
    """threading.Event satisfies this."""

    def is_set(self) -> bool: ...


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: Any  # normally a dict, but models can send anything


@dataclass(frozen=True)
class ChatChunk:
    text: str = ""
    thinking: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    done: bool = False
    done_reason: str | None = None


class _CancellableReader(io.RawIOBase):
    """Reads a socket in short waits, so a set cancel flag is noticed while nothing arrives.

    Shutting the socket down from another thread would be simpler, but on Windows that does not
    wake a read that has a timeout.
    """

    def __init__(self, sock: socket.socket, cancel: CancelFlag, timeout: float) -> None:
        self._sock = sock
        self._raw = sock.makefile("rb", buffering=0)
        self._cancel = cancel
        self._timeout = timeout

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int | None:
        deadline = time.monotonic() + self._timeout
        while not self._has_data():
            if self._cancel.is_set():
                raise OllamaCancelled("Cancelled.")
            if time.monotonic() > deadline:
                raise TimeoutError
        return self._raw.readinto(buffer)

    def _has_data(self) -> bool:
        if isinstance(self._sock, ssl.SSLSocket) and self._sock.pending():
            return True
        return bool(select.select([self._sock], [], [], _CANCEL_POLL_SECONDS)[0])

    def close(self) -> None:
        self._raw.close()
        super().close()


class _ReplySocket:
    """The one socket method HTTPResponse needs, handing out a cancellable reader."""

    def __init__(self, sock: socket.socket, cancel: CancelFlag, timeout: float) -> None:
        self._reader = _CancellableReader(sock, cancel, timeout)

    def makefile(self, _mode: str) -> io.BufferedReader:
        return io.BufferedReader(self._reader)


class OllamaClient:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        model: str = "",
        *,
        connect_timeout: float = 3.0,
        read_timeout: float = 180.0,
        num_ctx: int = 8192,
        think: bool | None = None,
    ) -> None:
        """read_timeout is the longest silence allowed; loading a model counts as silence."""
        parts = urlsplit(base_url if "://" in base_url else f"http://{base_url}")
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(f"Not a valid Ollama address: {base_url!r}")
        self.base_url = base_url
        self.model = model
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.num_ctx = num_ctx
        self.think = think
        self._secure = parts.scheme == "https"
        self._host = parts.hostname
        self._port = parts.port or (443 if self._secure else 11434)
        self._prefix = quote(parts.path.rstrip("/"), safe="/%")

    def is_available(self) -> bool:
        """True if Ollama answers. Blocks for up to about connect_timeout, so avoid the UI thread."""
        try:
            self._get_tags()
        except OllamaError:
            return False
        return True

    def list_models(self) -> list[str]:
        models = self._get_tags().get("models") or []
        if not isinstance(models, list):
            raise OllamaResponseError("Ollama returned an unreadable model list.")
        names = [m.get("name") or m.get("model") for m in models if isinstance(m, dict)]
        return [name for name in names if isinstance(name, str)]

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        cancel: CancelFlag | None = None,
    ) -> Iterator[ChatChunk]:
        """Stream one reply. The last chunk has done=True; anything less raises an OllamaError."""
        if not self.model:
            raise ModelMissing("No Ollama model has been chosen yet.")
        cancel = cancel or threading.Event()
        if cancel.is_set():
            raise OllamaCancelled("Cancelled.")
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "options": {"num_ctx": self.num_ctx},
        }
        if tools:
            body["tools"] = tools
        if self.think is not None:
            body["think"] = self.think

        connection = self._connect(self.read_timeout)
        connection.response_class = lambda sock, *args, **kwargs: http.client.HTTPResponse(
            _ReplySocket(sock, cancel, self.read_timeout), *args, **kwargs
        )
        try:
            connection.request(
                "POST",
                f"{self._prefix}/api/chat",
                body=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with connection.getresponse() as response:
                if response.status != 200:
                    raise self._http_error(response.status, response.read(64 * 1024))
                while line := response.readline():
                    if cancel.is_set():
                        raise OllamaCancelled("Cancelled.")
                    if not line.strip():
                        continue
                    chunk = self._parse_chunk(line)
                    yield chunk
                    if chunk.done:
                        return
            raise OllamaResponseError("Ollama stopped before finishing its reply.")
        except (OSError, http.client.HTTPException, OllamaError) as error:
            if cancel.is_set():
                raise OllamaCancelled("Cancelled.") from error
            raise self._translate(error) from error
        finally:
            connection.close()

    def _connect(self, read_timeout: float) -> http.client.HTTPConnection:
        kind = http.client.HTTPSConnection if self._secure else http.client.HTTPConnection
        connection = kind(self._host, self._port, timeout=self.connect_timeout)
        try:
            connection.connect()
        except OSError as error:
            connection.close()
            raise OllamaNotRunning(
                f"Ollama is not running at {self._host}:{self._port}."
            ) from error
        connection.sock.settimeout(read_timeout)
        return connection

    def _get_tags(self) -> dict[str, Any]:
        connection = self._connect(self.connect_timeout)
        try:
            connection.request("GET", f"{self._prefix}/api/tags")
            response = connection.getresponse()
            body = response.read()
            if response.status != 200:
                raise self._http_error(response.status, body)
            data = json.loads(body)
        except (OSError, http.client.HTTPException) as error:
            raise self._translate(error) from error
        except ValueError as error:
            raise OllamaResponseError("Ollama returned an unreadable model list.") from error
        finally:
            connection.close()
        if not isinstance(data, dict):
            raise OllamaResponseError("Ollama returned an unreadable model list.")
        return data

    @staticmethod
    def _translate(error: Exception) -> OllamaError:
        if isinstance(error, OllamaError):
            return error
        if isinstance(error, TimeoutError):
            return OllamaTimeout("Ollama took too long to answer.")
        return OllamaResponseError(f"The connection to Ollama broke ({type(error).__name__}).")

    def _http_error(self, status: int, body: bytes) -> OllamaError:
        try:
            detail = str(json.loads(body)["error"])
        except (ValueError, KeyError, TypeError):
            detail = body.decode("utf-8", "replace").strip()[:200] or "no details"
        if status == 404 and "model" in detail.lower():
            return ModelMissing(f"The model {self.model!r} is not installed in Ollama.")
        if status == 400 and "does not support tools" in detail:
            return ToolsUnsupported(f"The model {self.model!r} cannot use tools.")
        return OllamaResponseError(f"Ollama error {status}: {detail}")

    @staticmethod
    def _parse_chunk(line: bytes) -> ChatChunk:
        try:
            data = json.loads(line)
        except ValueError as error:
            raise OllamaResponseError("Ollama sent an unreadable reply.") from error
        if not isinstance(data, dict):
            raise OllamaResponseError("Ollama sent an unreadable reply.")
        if data.get("error"):
            raise OllamaResponseError(f"Ollama error: {data['error']}")
        message = data.get("message")
        if not isinstance(message, dict):
            message = {}
        calls = []
        for call in message.get("tool_calls") or []:
            function = call.get("function") if isinstance(call, dict) else None
            if not isinstance(function, dict):
                raise OllamaResponseError("Ollama sent an unreadable tool call.")
            calls.append(ToolCall(str(function.get("name", "")), function.get("arguments")))
        return ChatChunk(
            text=message.get("content") or "",
            thinking=message.get("thinking") or "",
            tool_calls=tuple(calls),
            done=data.get("done") is True,
            done_reason=data.get("done_reason"),
        )
