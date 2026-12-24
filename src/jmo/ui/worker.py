"""Runs blocking calls on one background thread and reports back on the main thread."""

import queue
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal


class Worker(QObject):
    _finished = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.closed = False
        self.jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._finished.connect(self._report, Qt.ConnectionType.QueuedConnection)
        threading.Thread(target=self._work, daemon=True).start()

    def run(self, job: Callable[[], Any], done: Callable[[Any], None],
            failed: Callable[[Exception], None]) -> None:
        self.jobs.put((job, done, failed))

    def close(self) -> None:
        self.closed = True
        self.jobs.put(None)

    def _work(self) -> None:
        while (item := self.jobs.get()) and not self.closed:
            job, done, failed = item
            try:
                report, value = done, job()
            except Exception as e:  # noqa: BLE001 - handed to the caller
                report, value = failed, e
            if not self.closed:
                self._finished.emit(report, value)

    def _report(self, callback: Callable, value: Any) -> None:
        if not self.closed:
            callback(value)
