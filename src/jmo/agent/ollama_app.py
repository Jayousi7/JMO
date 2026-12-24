"""Starts Ollama on this PC when it isn't running. Ollama itself loads a model when asked."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from jmo.agent.lmstudio_cli import Found, LMStudioError, _answers, clean_environment, local_address

PORT = 11434


def find_ollama() -> Path | None:
    if found := shutil.which("ollama"):
        return Path(found)
    if sys.platform == "win32":
        usual = Path(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")
    else:
        usual = Path("/usr/local/bin/ollama")
    return usual if usual.is_file() else None


def serve(program: Path, address: tuple[str, int]) -> None:
    """Start the server without a window. It keeps running after JMO, as Ollama usually does."""
    host = f"[{address[0]}]" if ":" in address[0] else address[0]
    env = clean_environment() | {"OLLAMA_HOST": f"{host}:{address[1]}"}
    subprocess.Popen([str(program), "serve"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, env=env, start_new_session=True,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


class Ollama:
    def __init__(self, find=find_ollama, run=serve, answers=_answers, patience: float = 20.0):
        self._find, self._run, self._answers = find, run, answers
        self.patience = patience

    def can_start(self, url: str) -> bool:
        return local_address(url, PORT) is not None and self._find() is not None

    def start(self, url: str) -> None:
        """Make sure the server runs. Does nothing if something already answers there."""
        address, program = local_address(url, PORT), self._find()
        if address is None or program is None or self._answers(address):
            return
        try:
            self._run(program, address)
        except OSError as e:
            raise LMStudioError("Ollama didn't start.") from e
        deadline = time.monotonic() + self.patience
        while not self._answers(address):
            if time.monotonic() >= deadline:
                raise LMStudioError("Ollama didn't start.")
            time.sleep(0.3)

    def look(self, client, url: str, chosen: str, wake: bool, swap: bool = False) -> Found:
        if wake:
            self.start(url)
        return pick(client.list_models(), chosen)


def pick(names: list[str], chosen: str) -> Found:
    if chosen in names or len(names) == 1:
        return Found(names, chosen if chosen in names else names[0])
    return Found(names, ask=bool(names),
                 note="Which chat model should I use? Choose one above." if names else "")
