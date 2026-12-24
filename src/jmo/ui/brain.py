"""Runs the agent on a background thread and keeps the database on the main one."""

import threading

from PySide6.QtCore import QObject, Qt, Signal

from jmo.agent.loop import AgentLoop, Done, Failed
from jmo.agent.tools import ToolRegistry


class _Request:
    def __init__(self, payload):
        self.payload, self.answer, self.ready = payload, False, threading.Event()

    def reply(self, answer: bool) -> None:
        self.answer = answer
        self.ready.set()


class Brain(QObject):
    event = Signal(object)  # agent events, on the main thread
    question = Signal(object)  # a _Request: call reply(True or False)
    _call = Signal(object)

    def __init__(self, client, notes, tasks, alarms, focus, memory, now, robot_name, computer=None):
        super().__init__()
        self.client, self.memory = client, memory
        self._services = (notes, tasks, alarms, focus, memory)
        self._computer = computer
        self._now, self._robot_name = now, robot_name
        self._loop = None
        self.busy, self.closed = False, False
        self.cancel = threading.Event()
        self._call.connect(self._run_call, Qt.ConnectionType.QueuedConnection)
        self.event.connect(self._watch)

    def ask(self, text: str) -> None:
        if self.busy:
            raise ValueError("I'm still working on the last one.")
        if self._loop is None:
            registry = ToolRegistry(*self._services, now=self._now, computer=self._computer)
            self._loop = AgentLoop(self.client, registry, self.memory, self._on_main,
                                   self._confirm, self._emit, self._now, self._robot_name)
        self.busy, self.cancel = True, threading.Event()
        threading.Thread(target=self._loop.run, args=(text, self.cancel), daemon=True).start()

    def switch(self, change) -> None:
        """Open, start or delete a chat."""
        if self.busy:
            raise ValueError("Let me finish this answer first, or press Stop.")
        change()
        if self._loop:
            self._loop.switched()

    def stop(self) -> None:
        self.cancel.set()

    def close(self) -> None:
        self.closed = True
        self.cancel.set()

    def _watch(self, event) -> None:
        if isinstance(event, Done | Failed):
            self.busy = False

    # Called on the worker thread
    def _emit(self, event) -> None:
        if not self.closed:
            self.event.emit(event)

    def _on_main(self, function) -> None:
        request = _Request(function)
        if not self.closed:
            self._call.emit(request)
        while not request.ready.wait(0.1):
            if self.closed:
                return  # the loop treats a missing result as a failure

    def _confirm(self, description: str) -> bool:
        request, cancel = _Request(description), self.cancel
        if not self.closed:
            self.question.emit(request)
        while not request.ready.wait(0.1):
            if self.closed or cancel.is_set():
                return False
        return request.answer is True

    # Main thread
    def _run_call(self, request: _Request) -> None:
        if not self.closed:
            request.payload()
            request.reply(True)
