"""Starts LM Studio's server and loads a chat model through its own command line tool, `lms`.

Only ever used for a server on this PC. Every call can block, so run them on a worker thread.
Nothing here stops the server, and a
model is only unloaded when the user asks to switch.
"""

import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

CONTEXT = 8192  # LM Studio's own default is too small for JMO's tools
QUICK, START, LOAD = 30.0, 60.0, 300.0  # seconds
NOT_LOADED = "No chat model is loaded. Press Check again and I'll load one."


class LMStudioError(Exception):
    pass


@dataclass(frozen=True)
class Model:
    name: str  # what the server and `lms load` call it
    kind: str = "llm"
    also: tuple[str, ...] = ()  # other names for the same model
    context: int = CONTEXT  # the most it can take

    def is_called(self, name: str) -> bool:
        return name == self.name or name in self.also


@dataclass(frozen=True)
class Found:
    names: list[str]
    model: str = ""  # ready to chat with; empty means none
    note: str = ""
    ask: bool = False  # several models, and the user has to choose
    blocked: str = ""  # the chosen model, kept out by another one that is loaded


def local_address(url: str, usual_port: int = 1234) -> tuple[str, int] | None:
    """Host and port if this address is on this PC, else None."""
    text = url.strip()
    try:
        parts = urlsplit(text if "://" in text else f"http://{text}")
        host, port = parts.hostname or "", parts.port or usual_port
        if parts.scheme == "http" and (host == "localhost"
                                       or ipaddress.ip_address(host).is_loopback):
            return host, port
    except ValueError:
        pass
    return None


def plain(names: list[str], chosen: str) -> Found:
    return Found(names, chosen if chosen in names else next(iter(names), ""))


class LMStudio:
    def __init__(self, cli: Path | None = None, run=None, answers=None, patience: float = 20.0):
        name = "lms.exe" if sys.platform == "win32" else "lms"
        self.cli = cli or Path.home() / ".lmstudio" / "bin" / name
        self._run, self._answers = run or run_quietly, answers or _answers
        self.patience = patience

    def can_start(self, url: str) -> bool:
        return local_address(url) is not None and self.cli.is_file()

    def look(self, client, url: str, chosen: str, wake: bool, swap: bool = False) -> Found:
        """See which model can chat. With wake, first start the server and load one if needed.

        With swap, a loaded chat model makes room for the chosen one.
        """
        address = local_address(url)
        if address is None:
            return plain(client.list_models(), chosen)
        if wake:
            self.start(url)
        names = client.list_models()  # may include models that are not loaded
        try:
            if self._server_port() != address[1]:
                return plain(names, chosen)  # some other program's server
            loaded = self._models("ps")
        except LMStudioError:
            return plain(names, chosen)
        chats = [m for m in loaded if m.kind == "llm"]
        if swap and chosen in names and chats and not any(m.is_called(chosen) for m in chats):
            try:
                for m in chats:
                    self._call("unload", m.name, seconds=START)
                loaded = self._models("ps")
            except LMStudioError as e:
                return Found(names, note=f"I couldn't unload the other model. {e}")
        if any(m.kind != "embedding" for m in loaded):
            return self._use(loaded, names, chosen)
        try:
            installed = [m for m in self._models("ls") if m.kind == "llm"]
        except LMStudioError:
            installed = [Model(n) for n in names]
        names = [m.name for m in installed]
        if not names:
            return Found([])
        if not wake:
            return Found(names, note=NOT_LOADED)
        pick = next((m for m in installed if m.is_called(chosen)), None)
        if pick is None and len(installed) > 1:
            return Found(names, note="Which chat model should I use? Choose one above.", ask=True)
        pick = pick or installed[0]
        try:
            self._load(pick)
            return self._use(self._models("ps"), names, pick.name)
        except LMStudioError as e:
            return Found(names, note=str(e))

    @staticmethod
    def _use(loaded: list[Model], names: list[str], chosen: str) -> Found:
        """Talk to what is loaded: asking for another model would load it on top."""
        chats = [m for m in loaded if m.kind == "llm"]
        if not chats:
            return Found(names, note="LM Studio is busy with a model that can't chat.")
        model = next((m for m in chats if m.is_called(chosen)), chats[0])
        names = names if model.name in names else [model.name, *names]
        if chosen and not model.is_called(chosen):
            note = f"Using {model.name}, because it is already loaded in LM Studio."
            return Found(names, model.name, note, blocked=chosen if chosen in names else "")
        return Found(names, model.name)

    def start(self, url: str) -> None:
        """Make sure the server runs. Does nothing if something already answers there."""
        address = local_address(url)
        if address and not self._answers(address):
            self._start_server(address)

    def _start_server(self, address: tuple[str, int]) -> None:
        try:
            port = self._server_port()
        except LMStudioError:
            port = None  # starting it will tell
        if port not in (None, address[1]):
            raise LMStudioError(f"LM Studio's server uses port {port}, but the address in "
                                f"Settings says {address[1]}.")
        failure = None
        try:
            self._call("server", "start", "--port", str(address[1]), seconds=START)
        except LMStudioError as e:
            failure = e
        deadline = time.monotonic() + self.patience
        while not self._answers(address):
            if failure or time.monotonic() >= deadline:
                raise LMStudioError("LM Studio's server didn't start.") from failure
            time.sleep(0.5)

    def _load(self, model: Model) -> None:
        try:
            self._call("load", model.name, "--context-length", str(min(CONTEXT, model.context)),
                       "--gpu", "max", "-y", seconds=LOAD)
        except LMStudioError as e:
            raise LMStudioError(f"{model.name} didn't load. {e}") from e

    def _server_port(self) -> int | None:
        data = self._json("server", "status", "--json")
        if not isinstance(data, dict) or not isinstance(data.get("running"), bool):
            raise LMStudioError("LM Studio gave an unreadable answer.")
        return data.get("port") if data["running"] else None

    def _models(self, command: str) -> list[Model]:
        """`ps` lists what is loaded, `ls` what is installed."""
        out = []
        try:
            for m in self._json(command, "--json"):
                key, limit = m["modelKey"], m.get("maxContextLength")
                name = m.get("identifier") or key
                out.append(Model(name, m["type"], (key, *(m.get("variants") or ())),
                                 limit if isinstance(limit, int) and limit > 0 else CONTEXT))
        except (KeyError, TypeError, AttributeError) as e:
            raise LMStudioError("LM Studio gave an unreadable answer.") from e
        return out

    def _json(self, *args: str):
        try:
            return json.loads(self._call(*args, seconds=QUICK, check=False))
        except ValueError as e:
            raise LMStudioError("LM Studio gave an unreadable answer.") from e

    def _call(self, *args: str, seconds: float, check: bool = True) -> str:
        try:
            code, out, err = self._run([str(self.cli), *args], seconds)
        except subprocess.TimeoutExpired as e:
            raise LMStudioError("LM Studio took too long.") from e
        except OSError as e:
            raise LMStudioError("LM Studio's lms tool didn't run.") from e
        if check and code:
            lines = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", err or out).split("\n")
            said = next((s.strip() for s in lines if s.strip()), "It gave no reason.")
            raise LMStudioError(said[:200])
        return out


def _answers(address: tuple[str, int]) -> bool:
    try:
        socket.create_connection(address, timeout=1).close()
        return True
    except OSError:
        return False


def clean_environment() -> dict[str, str]:
    env = dict(os.environ)
    if getattr(sys, "frozen", False) and sys.platform != "win32":
        # The packaged app's own libraries would break other programs.
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        env.pop("LD_LIBRARY_PATH", None)
        if original:
            env["LD_LIBRARY_PATH"] = original
    return env


def run_quietly(command: list[str], seconds: float) -> tuple[int, str, str]:
    """Run without a console window. Output goes to files, not pipes: LM Studio may be started
    by this command and keep a pipe open, and then reading it would never end."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                   env=clean_environment(), start_new_session=True,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            code = process.wait(seconds)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(5)
            raise
        out.seek(0)
        err.seek(0)
        return code, out.read().decode("utf-8", "replace"), err.read().decode("utf-8", "replace")
