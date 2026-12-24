"""Finds and opens installed apps and folders. Nothing else: no commands, files or arguments.

Every call can block, so run them on a worker thread.
"""

import configparser
import difflib
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from jmo.platform import foreground

SKIP = {"appdata", "node_modules", "__pycache__", "windows", "program files", "programdata",
        "program files (x86)", "site-packages", "venv", "system volume information", "recovery",
        "proc", "sys", "dev", "snap"}
SEARCH_SECONDS = 6.0
APPS_FRESH = 300.0  # seconds before the app list is read again


@dataclass(frozen=True)
class App:
    name: str
    target: str  # Windows: AppUserModelID; Linux: the Exec line


@dataclass(frozen=True)
class Folder:
    name: str
    path: str


def _key(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def rank(query: str, name: str) -> int | None:
    """Lower is better; None means no match."""
    q, n = _key(query), _key(name)
    if not q or not n:
        return None
    if q == n:
        return 0
    if n.startswith(q + " "):
        return 1
    words = n.split()
    if all(any(w.startswith(part) for w in words) for part in q.split()):
        return 2
    return 3 if q.replace(" ", "") in n.replace(" ", "") else None


class Computer:
    def __init__(self):
        self._apps: list[App] = []
        self._read_at = float("-inf")
        self._found: set[str] = set()  # only folders this object found may be opened
        self._lock = threading.Lock()

    # Apps
    def apps(self) -> list[App]:
        with self._lock:
            if time.monotonic() - self._read_at > APPS_FRESH:
                found = _windows_apps() if sys.platform == "win32" else _linux_apps()
                self._apps = [a for a in found if "uninstall" not in a.name.casefold()]
                self._read_at = time.monotonic()
            return self._apps

    def find_apps(self, query: str, limit: int = 8) -> list[App]:
        scored = [(r, len(a.name), a) for a in self.apps()
                  if (r := rank(query, a.name)) is not None]
        return [a for _, _, a in sorted(scored, key=lambda s: s[:2])[:limit]]

    def open_app(self, name: str) -> App:
        """Start the app with this name, or raise LookupError with the close matches."""
        matches = self.find_apps(name)
        if not matches:
            names = {a.name.casefold(): a.name for a in self.apps()}
            close = difflib.get_close_matches(name.casefold(), names, 3, 0.7)
            hint = f" Did you mean {', '.join(names[c] for c in close)}?" if close else ""
            raise LookupError(f"I can't find an app called {name!r}.{hint}")
        best = rank(name, matches[0].name)
        same = [a for a in matches if rank(name, a.name) == best]
        if best and len(same) > 1:
            raise LookupError(f"Which one: {', '.join(a.name for a in same[:5])}?")
        self.start(matches[0])
        return matches[0]

    def start(self, app: App) -> None:
        if app not in self.apps():
            raise LookupError("That app is not installed.")
        if sys.platform == "win32":
            _launch([str(_windir() / "explorer.exe"), f"shell:AppsFolder\\{app.target}"])
        else:
            parts = [re.sub(r"%[a-zA-Z]", "", p) for p in shlex.split(app.target)]
            _launch([p for p in parts if p])

    # Folders
    def find_folders(self, query: str, limit: int = 12, cancel: threading.Event | None = None,
                     seconds: float = SEARCH_SECONDS) -> list[Folder]:
        """Best matches by name, nearest the top first. Searches for a few seconds at most."""
        if not _key(query):
            raise ValueError("What is the folder called?")
        found, seen, deadline = [], set(), time.monotonic() + seconds
        for root in _roots():
            queue = deque([(root, 0)])
            while queue and time.monotonic() < deadline:
                if cancel and cancel.is_set():
                    return []
                folder, depth = queue.popleft()
                if folder in seen:
                    continue
                seen.add(folder)
                for path, name in _children(folder):
                    r = rank(query, name)
                    if r is not None:
                        found.append((r, depth, len(name), Folder(name, path)))
                    queue.append((path, depth + 1))
        best = [f for *_, f in sorted(found, key=lambda x: x[:3])]
        unique = list(dict.fromkeys(best))[:limit]
        with self._lock:
            self._found.update(f.path for f in unique)
        return unique

    def open_folder(self, path: str) -> Folder:
        with self._lock:
            known = path in self._found
        if not known:
            raise LookupError("Search for the folder first, then open one of the results.")
        if not os.path.isdir(path):
            raise LookupError("That folder isn't there any more.")
        if sys.platform == "win32":
            _launch([str(_windir() / "explorer.exe"), path])
        else:
            _launch(["xdg-open", path])
        return Folder(Path(path).name, path)


def _children(folder: str) -> list[tuple[str, str]]:
    out = []
    try:
        with os.scandir(folder) as entries:
            for e in entries:
                if e.name[0] in ".$" or e.name.casefold() in SKIP:
                    continue
                try:
                    if e.is_dir(follow_symlinks=False) and not e.is_junction():
                        out.append((e.path, e.name))
                except OSError:
                    continue
    except OSError:
        pass  # no permission, or it vanished
    return out


def _roots() -> list[str]:
    home = str(Path.home())
    if sys.platform != "win32":
        return [home, *(p for p in ("/media", "/run/media", "/mnt") if os.path.isdir(p))]
    import ctypes

    fixed = 3  # DRIVE_FIXED: skip network and removable drives, which can hang
    drives = [d for d in os.listdrives() if ctypes.windll.kernel32.GetDriveTypeW(d) == fixed]
    return [home, *drives]


def _windir() -> Path:
    return Path(os.environ.get("SystemRoot", r"C:\Windows"))


def _launch(command: list[str]) -> None:
    env = dict(os.environ)
    if getattr(sys, "frozen", False) and sys.platform != "win32":
        # The packaged app's own libraries would break other programs.
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        env.pop("LD_LIBRARY_PATH", None)
        if original:
            env["LD_LIBRARY_PATH"] = original
    before = foreground.allow()
    try:
        subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        raise LookupError(f"It wouldn't open: {e.strerror or e}") from e
    foreground.follow(before)


def _windows_apps() -> list[App]:
    shell = _windir() / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
              "ConvertTo-Json -Compress @(Get-StartApps | Select-Object Name,AppID)")
    try:
        out = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, check=False, timeout=20,
                             stdin=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        rows = json.loads(out.decode("utf-8-sig"))
        # Start also lists web links and documents; only real apps are kept.
        return [App(r["Name"], r["AppID"]) for r in rows
                if not re.search(r"^https?:|\.(url|txt|html?|pdf|chm|rtf)$", r["AppID"], re.IGNORECASE)]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as e:
        raise LookupError("Windows didn't share its list of apps.") from e


def _linux_apps() -> list[App]:
    home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    shared = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    places = [home, *shared.split(":"), str(Path.home() / ".local/share/flatpak/exports/share"),
              "/var/lib/flatpak/exports/share", "/var/lib/snapd/desktop"]
    apps: dict[str, App | None] = {}
    for place in dict.fromkeys(places):
        for file in sorted(Path(place, "applications").glob("**/*.desktop")):
            if file.name in apps:
                continue  # an earlier place wins
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                parser.read(file, encoding="utf-8")
                entry = parser["Desktop Entry"]
                hidden = "true" in (entry.get("NoDisplay", "").lower(),
                                    entry.get("Hidden", "").lower(),
                                    entry.get("Terminal", "").lower())
                ok = entry.get("Type") == "Application" and entry.get("Exec") and not hidden
                apps[file.name] = App(entry["Name"], entry["Exec"]) if ok else None
            except (OSError, UnicodeDecodeError, configparser.Error, KeyError):
                continue
    return [a for a in apps.values() if a]
