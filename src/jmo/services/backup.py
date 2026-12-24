"""Daily backups of the database and settings, and restoring one at the next start.

A backup is one zip file. It is written under a temporary name, checked, and only then renamed.
"""

import errno
import os
import re
import shutil
import sqlite3
import zipfile
import zlib
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from jmo import db

DB, SETTINGS = "jmo.db", "settings.json"
STAMP = "%Y-%m-%d-%H%M%S"
# daily: the usual one. upgrade, restore: made just before those. damaged: raw files that could
# not be read, kept in case somebody can still rescue them, and never offered for restoring.
NAME = re.compile(r"jmo-([0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{6})-(daily|upgrade|restore|damaged)\.zip")
DAYS, WEEKS, OTHERS = 7, 4, 3
SIDE_FILES = ("-wal", "-shm", "-journal")


class BackupError(Exception):
    """The message is ready to show to the user."""


class DamagedData(Exception):
    """The database in use failed its check."""


@dataclass(frozen=True)
class Backup:
    path: Path
    made: datetime  # local wall time
    kind: str


@dataclass
class Snapshot:
    data: sqlite3.Connection  # a private copy in memory, free to use on another thread
    settings: bytes | None
    made: datetime


def is_damage(error: BaseException) -> bool:
    code = getattr(error, "sqlite_errorcode", 0) & 0xFF
    return isinstance(error, DamagedData) or code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)


def reason(error: BaseException) -> str:
    code = getattr(error, "sqlite_errorcode", 0) & 0xFF
    if getattr(error, "errno", None) == errno.ENOSPC or code == sqlite3.SQLITE_FULL:
        return "the disk is full"
    if isinstance(error, PermissionError) or code in (sqlite3.SQLITE_READONLY,
                                                      sqlite3.SQLITE_CANTOPEN):
        return "I'm not allowed to use that folder"
    return "something went wrong while writing it"


def expired(backups: list[Backup], now: datetime) -> list[Backup]:
    """Which of these (newest first) may go. Ones dated in the future are left alone."""
    past = [b for b in backups if b.made <= now]
    days: dict = {}
    for b in past:
        if b.kind == "daily":
            days.setdefault(b.made.date(), b)
    daily, weeks = list(days.values()), {}
    for b in daily[DAYS:]:
        weeks.setdefault(b.made.isocalendar()[:2], b)
    keep = daily[:DAYS] + list(weeks.values())[:WEEKS]
    for kind in ("upgrade", "restore", "damaged"):
        keep += [b for b in past if b.kind == kind][:OTHERS]
    return [b for b in past if b not in keep]


def _sync(path: Path) -> None:
    with open(path, "r+b") as f:
        os.fsync(f.fileno())


def _remove(*paths: Path) -> None:
    for path in paths:
        with suppress(OSError):
            path.unlink(missing_ok=True)


def _with_side_files(path: Path) -> list[Path]:
    return [path, *(Path(f"{path}{end}") for end in SIDE_FILES)]


def _check(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise DamagedData


def _not_stuck(status: int, _left: int, _total: int) -> None:
    if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):  # or it would wait for ever
        raise sqlite3.OperationalError("The database is in use by another program.")


class BackupService:
    def __init__(self, folder: Path,
                 now: Callable[[], datetime] = lambda: datetime.now().astimezone()):
        self.data, self.folder, self._now = folder, folder / "backups", now
        self.marker = self.folder / "restore-next.txt"
        self.problem: Exception | None = None  # the backup before an upgrade failed
        self.restored: Backup | None = None  # put back during this start

    def now(self) -> datetime:
        return self._now().replace(tzinfo=None, microsecond=0)

    # Making backups
    def list(self) -> list[Backup]:
        """Every backup that can be restored, newest first."""
        return [b for b in self._all() if b.kind != "damaged"]

    def _all(self) -> "list[Backup]":
        try:
            found = [self._named(p.name) for p in self.folder.iterdir() if p.is_file()]
        except OSError:
            return []
        return sorted((b for b in found if b), key=lambda b: b.made, reverse=True)

    def _named(self, name: str) -> Backup | None:
        match = NAME.fullmatch(name)
        if not match:
            return None
        try:
            return Backup(self.folder / name, datetime.strptime(match[1], STAMP), match[2])
        except ValueError:
            return None

    def due(self) -> bool:
        today = self.now().date()
        return not any(b.kind == "daily" and b.made.date() == today for b in self._all())

    def snapshot(self, conn: sqlite3.Connection) -> Snapshot:
        """Copy the open database into memory: the only step that needs the main thread."""
        if conn.in_transaction:
            raise sqlite3.OperationalError("A change is still being saved.")
        try:
            settings = (self.data / SETTINGS).read_bytes()
        except FileNotFoundError:
            settings = None
        copy = sqlite3.connect(":memory:", check_same_thread=False)
        try:
            size = conn.execute("PRAGMA page_size").fetchone()[0]
            copy.execute(f"PRAGMA page_size = {size}")
            conn.backup(copy, progress=_not_stuck)
        except BaseException:
            copy.close()
            raise
        return Snapshot(copy, settings, self.now())

    def write(self, snap: Snapshot, kind: str = "daily") -> Backup:
        """Turn a snapshot into a checked file. Any thread, but one call at a time."""
        copy = self.folder / "partial.db"
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            _remove(*_with_side_files(copy))
            out = sqlite3.connect(copy)
            try:
                out.execute("PRAGMA synchronous = OFF")  # only the finished zip has to last
                snap.data.backup(out, progress=_not_stuck)
                out.execute("PRAGMA journal_mode = DELETE")  # one plain file, without -wal
                _check(out)
            finally:
                out.close()
            return self._pack({DB: copy}, snap.settings, snap.made, kind)
        finally:
            snap.data.close()
            _remove(*_with_side_files(copy))

    def _pack(self, files: dict[str, Path], settings: bytes | None, made: datetime,
              kind: str) -> Backup:
        partial = self.folder / "partial.zip"
        try:
            with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as pack:
                for name, path in files.items():
                    pack.write(path, name)
                if settings is not None:
                    pack.writestr(SETTINGS, settings)
            _sync(partial)
            with zipfile.ZipFile(partial) as pack:
                if pack.testzip():
                    raise OSError("The backup could not be read back.")
            backup = self._named(f"jmo-{made.strftime(STAMP)}-{kind}.zip")
            os.replace(partial, backup.path)
            return backup
        finally:
            _remove(partial)

    def daily(self, snap: Snapshot) -> Backup:
        """Write today's backup; only once that has worked may old ones go."""
        made = self.write(snap)
        _remove(*(b.path for b in expired(self._all(), self.now()) if b != made))
        return made

    def connect(self) -> sqlite3.Connection:
        """Open the database, with a backup first when this JMO has to upgrade it."""
        return db.connect(self.data / DB, self._before_upgrade)

    def _before_upgrade(self, conn: sqlite3.Connection) -> None:
        try:
            self.write(self.snapshot(conn), "upgrade")
        except Exception as e:  # noqa: BLE001 - told later; it must not stop the start
            self.problem = e

    # Restoring
    def pending(self) -> Backup | None:
        try:
            return self._named(self.marker.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return None

    def schedule(self, backup: Backup) -> None:
        try:
            self.marker.write_text(backup.path.name, encoding="utf-8")
        except OSError as e:
            raise BackupError(f"I can't prepare the restore: {reason(e)}.") from e

    def cancel(self) -> None:
        try:
            self.marker.unlink(missing_ok=True)
        except OSError as e:
            raise BackupError(f"I can't cancel the restore: {reason(e)}.") from e

    def check(self, backup: Backup) -> None:
        """BackupError when this backup could not be restored. Any thread; changes nothing."""
        try:
            self._stage(backup)
        finally:
            self._unstage()

    def _stage(self, backup: Backup) -> None:
        """Unpack next to the real files, check, and bring to this JMO's version."""
        new_db, new_settings = self.data / "restoring.db", self.data / "restoring.json"
        self._unstage()
        try:
            with zipfile.ZipFile(backup.path) as pack:
                with pack.open(DB) as source, open(new_db, "wb") as out:
                    shutil.copyfileobj(source, out, 1 << 20)
                if SETTINGS in pack.namelist():
                    new_settings.write_bytes(pack.read(SETTINGS))
            conn = sqlite3.connect(new_db)
            try:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                if version > len(db.MIGRATIONS):
                    raise BackupError("That backup was made by a newer JMO. Update JMO first.")
                _check(conn)
                if version < 1:
                    raise DamagedData
            finally:
                conn.close()
            db.connect(new_db).close()  # upgrades it, and closing folds the -wal file back in
            _sync(new_db)
            if new_settings.exists():
                _sync(new_settings)
        except BackupError:
            raise
        except FileNotFoundError as e:
            raise BackupError("That backup is no longer there.") from e
        except (zipfile.BadZipFile, zlib.error, KeyError, EOFError, RuntimeError, DamagedData) as e:
            raise BackupError("That backup is damaged.") from e
        except (OSError, sqlite3.Error) as e:
            if is_damage(e):
                raise BackupError("That backup is damaged.") from e
            raise BackupError(f"I can't unpack that backup: {reason(e)}.") from e

    def _unstage(self) -> None:
        _remove(*_with_side_files(self.data / "restoring.db"), self.data / "restoring.json")

    def apply_restore(self) -> None:
        """Do the scheduled restore, if any. Only while the database is not open anywhere.

        BackupError means that the current data is still in place.
        """
        if not self.marker.exists():
            return
        backup = self.pending()
        self.cancel()  # first, so that a restore can never repeat itself at every start
        if backup is None:
            raise BackupError("That backup is no longer there.")
        try:
            self._stage(backup)
            self._keep_current()
            for path in _with_side_files(self.data / DB)[1:]:
                path.unlink(missing_ok=True)  # an old -wal would be replayed into the new file
            os.replace(self.data / "restoring.db", self.data / DB)
        except (OSError, sqlite3.Error, zipfile.BadZipFile) as e:
            raise BackupError(f"I can't restore that backup: {reason(e)}.") from e
        else:
            self.restored = backup
            with suppress(OSError):  # the notes matter most and are already back
                os.replace(self.data / "restoring.json", self.data / SETTINGS)
        finally:
            self._unstage()

    def _keep_current(self) -> None:
        current = self.data / DB
        if not current.exists():
            return
        try:
            conn = sqlite3.connect(current)
            try:
                self.write(self.snapshot(conn), "restore")
            finally:
                conn.close()  # the last one to close folds the -wal file back in
            wal = Path(f"{current}-wal")
            if wal.exists() and wal.stat().st_size:
                raise BackupError("Your notes are in use by another program.")
        except (DamagedData, sqlite3.DatabaseError) as e:
            if not is_damage(e):
                raise
            files = {p.name: p for p in _with_side_files(current) if p.exists()}
            settings = self.data / SETTINGS
            self._pack(files, settings.read_bytes() if settings.exists() else None,
                       self.now(), "damaged")
