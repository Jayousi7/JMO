"""Lets `jmo --toggle` reach the copy that is already running, for the same user only."""

import ctypes
import hashlib
import sys
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

TOGGLE = b"toggle\n"


def address(folder: Path) -> str:
    if sys.platform != "win32":
        return str(folder / "jmo.sock")  # the user's own folder
    return "jmo-" + hashlib.sha256(str(folder).lower().encode()).hexdigest()[:16]


class Remote(QObject):
    """Call listen() only after taking the lock, so no other copy is using the address."""

    toggled = Signal()

    def __init__(self, folder: Path):
        super().__init__()
        self.name = address(folder)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._accept)

    def listen(self) -> bool:
        QLocalServer.removeServer(self.name)  # left behind by a crash
        return self.server.listen(self.name)

    def close(self) -> None:
        self.server.close()

    def _accept(self) -> None:
        while socket := self.server.nextPendingConnection():
            socket.disconnected.connect(socket.deleteLater)
            socket.readyRead.connect(lambda s=socket: self._read(s))
            self._read(socket)

    def _read(self, socket: QLocalSocket) -> None:
        if socket.bytesAvailable() >= len(TOGGLE):
            if bytes(socket.read(len(TOGGLE)).data()) == TOGGLE:
                self.toggled.emit()
            socket.disconnectFromServer()


def send_toggle(folder: Path, ms: int = 2000) -> bool:
    """False if no copy of JMO is running."""
    if sys.platform == "win32":
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # so the bar may take the keyboard
    socket = QLocalSocket()
    socket.connectToServer(address(folder))
    if not socket.waitForConnected(ms):
        return False
    socket.write(TOGGLE)
    socket.flush()
    if socket.bytesToWrite():
        socket.waitForBytesWritten(ms)
    socket.waitForDisconnected(2 * ms)  # leaving earlier could lose the message
    return True
