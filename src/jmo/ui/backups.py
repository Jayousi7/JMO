"""When backups are made, and the row in Settings that shows and restores them."""

import sqlite3

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QMessageBox, QWidget

from jmo.services.backup import Backup, BackupError, BackupService, is_damage, reason
from jmo.ui.panels import button, friendly

RETRY_MINUTES = 60
NOTES = {"upgrade": "  (before an update)", "restore": "  (before a restore)"}


def open_data(service: BackupService) -> sqlite3.Connection:
    """Do a scheduled restore, then open the database; offer a backup if it is damaged."""
    try:
        service.apply_restore()
    except BackupError as e:
        QMessageBox.warning(None, "JMO", f"{e}\n\nYour notes and settings were not changed.")
    try:
        return service.connect()
    except sqlite3.DatabaseError as e:
        backup = _newest_good(service) if is_damage(e) else None
        if not backup:
            raise
        answer = QMessageBox.question(
            None, "JMO", "The file with your notes and alarms is damaged.\n\nGo back to the"
            f" backup from {friendly(backup.made, service.now())}? The damaged file is kept too.")
        if answer != QMessageBox.StandardButton.Yes:
            raise
        try:
            service.schedule(backup)
            service.apply_restore()
        except BackupError as problem:
            raise OSError(str(problem)) from e
        return service.connect()


def _newest_good(service: BackupService) -> Backup | None:
    for backup in service.list():
        try:
            service.check(backup)
        except BackupError:
            continue
        return backup
    return None


class BackupKeeper(QObject):
    """Makes today's backup at the start and whenever the date changes."""

    changed = Signal()

    def __init__(self, service: BackupService, conn: sqlite3.Connection, worker):
        super().__init__()
        self.service, self.conn, self.worker = service, conn, worker
        self.tell = lambda mood, text: None
        self.busy = self.told = False
        self.wait = 0  # minutes before trying again after a failure
        self.timer = QTimer(self, interval=60_000)
        self.timer.timeout.connect(self.tick)

    def start(self, tell) -> None:
        self.tell = tell
        if self.service.restored:
            when = friendly(self.service.restored.made, self.service.now())
            self.tell("happy", f"Your backup from {when} is back.")
        if self.service.problem:
            self._failed(self.service.problem)
            self.wait = 0
        self.timer.start()
        self.tick()

    def tick(self) -> None:
        self.wait = max(0, self.wait - 1)
        if self.busy or self.wait or self.conn.in_transaction or not self.service.due():
            return
        try:
            snap = self.service.snapshot(self.conn)
        except Exception as e:  # noqa: BLE001 - a backup never stops the app
            self._failed(e)
            return
        self.busy = True
        self.worker.run(lambda: self.service.daily(snap), self._made, self._failed)

    def _made(self, _backup: Backup) -> None:
        self.busy = False
        self.changed.emit()

    def _failed(self, error: Exception) -> None:
        self.busy, self.wait = False, RETRY_MINUTES
        if self.told:
            return
        self.told = True
        if is_damage(error):
            self.tell("oops", "Some of your saved data looks damaged. I kept the older backups;"
                              " you can restore one in Settings.")
        else:
            self.tell("oops", f"I couldn't make a backup: {reason(error)}. Your notes are fine"
                              " and I'll try again later.")


class BackupRow(QWidget):
    """One line: the last backup, then the question and the answer when restoring."""

    def __init__(self, keeper: BackupKeeper, quit_app, open_folder=None):
        super().__init__()
        self.keeper, self.service, self.quit_app = keeper, keeper.service, quit_app
        self.open_folder = open_folder or self._open_folder
        self.chosen: Backup | None = None
        self.checking = False
        self.text = QLabel(wordWrap=True)
        self.menu = QMenu(self)
        self.menu.aboutToShow.connect(self.fill_menu)
        self.pick = button("Restore...", self._show_menu)
        self.no = button("Cancel", self.cancel)
        self.yes = button("Restore", self.confirm)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.text, 1)
        for b in (self.pick, self.no, self.yes):
            row.addWidget(b)
        keeper.changed.connect(lambda: None if self.chosen else self.refresh())
        self.refresh()

    def _when(self, backup: Backup) -> str:
        return friendly(backup.made, self.service.now())

    def _show(self, text: str, choice: str = "") -> None:
        self.text.setText(text)
        self.pick.setVisible(not choice)
        self.no.setVisible(bool(choice))
        self.yes.setVisible(bool(choice))
        self.yes.setText(choice)

    def refresh(self) -> None:
        if self.checking:
            return
        self.chosen = None
        self.pick.setEnabled(True)
        if waiting := self.service.pending():
            self._show(f"Backup from {self._when(waiting)} returns when JMO next starts",
                       "Quit now")
            return
        made = self.service.list()
        self._show(f"Last: {self._when(made[0])}" if made else "None yet")

    def _show_menu(self) -> None:
        self.menu.popup(self.pick.mapToGlobal(self.pick.rect().bottomLeft()))

    def fill_menu(self) -> None:
        self.menu.clear()
        for b in self.service.list():
            self.menu.addAction(self._when(b) + NOTES.get(b.kind, ""), lambda b=b: self.choose(b))
        self.menu.addSeparator()
        self.menu.addAction("Open the backups folder", self.open_folder)

    def choose(self, backup: Backup) -> None:
        self.checking = True
        self.pick.setEnabled(False)
        self._show("Checking that backup...")

        def good(_) -> None:
            self.checking = False
            self.chosen = backup
            self._show(f"Go back to {self._when(backup)}? What you have now is kept as a backup.",
                       "Restore")

        def bad(error: Exception) -> None:
            self.checking = False
            self.pick.setEnabled(True)
            text = str(error) if isinstance(error, BackupError) else "I can't read that backup."
            self._show(f"{text} Nothing was changed.")

        self.keeper.worker.run(lambda: self.service.check(backup), good, bad)

    def confirm(self) -> None:
        if self.chosen is None:
            self.quit_app()
            return
        try:
            self.service.schedule(self.chosen)
        except BackupError as e:
            self.chosen = None
            self._show(str(e))
            self.pick.setEnabled(True)
            return
        self.refresh()

    def cancel(self) -> None:
        if self.chosen is None:
            try:
                self.service.cancel()
            except BackupError as e:
                self.text.setText(str(e))
                return
        self.refresh()

    def _open_folder(self) -> None:
        folder = self.service.folder
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder if folder.is_dir()
                                                        else self.service.data)))
