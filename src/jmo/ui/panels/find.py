import threading

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel, QLineEdit, QListWidget, QListWidgetItem

from jmo.services.computer import App
from jmo.ui.panels import ID, Page


class FindPage(Page):
    """Type a name, click a result to open it."""

    def __init__(self, computer, worker):
        super().__init__()
        self.computer, self.worker = computer, worker
        self.cancel = threading.Event()
        self.query = QLineEdit(placeholderText="App or folder name", clearButtonEnabled=True)
        self.query.textChanged.connect(self._typed)
        self.query.returnPressed.connect(self._open_first)
        self.items = QListWidget(wordWrap=True)
        self.items.itemClicked.connect(self._open)
        self.items.itemActivated.connect(self._open)
        self.hint = QLabel(objectName="hint", wordWrap=True)
        self.wait = QTimer(self, singleShot=True, interval=300)
        self.wait.timeout.connect(self.search)
        self.box.addWidget(QLabel("Open an app or folder", objectName="heading"))
        for w in (self.query, self.hint, self.error):
            self.box.addWidget(w)
        self.box.addWidget(self.items, 1)
        self._typed("")

    def refresh(self) -> None:
        self.query.setFocus()

    def leave(self) -> None:
        self.cancel.set()

    def look_for(self, text: str) -> None:
        self.query.setText(text)
        self.search()

    def _typed(self, text: str) -> None:
        self.cancel.set()  # the running search is out of date
        self.items.clear()
        self.error.hide()
        if len(text.strip()) >= 2:
            self.hint.setText("Searching...")
            self.wait.start()
        else:
            self.wait.stop()
            self.hint.setText("Searches installed apps, your user folder and this PC's drives.")

    def search(self) -> None:
        self.wait.stop()
        query, cancel = self.query.text().strip(), threading.Event()
        self.cancel.set()
        self.cancel = cancel
        self.worker.run(lambda: [] if cancel.is_set() else self.computer.find_apps(query, 5),
                        lambda found: self._show(cancel, found, False),
                        lambda e: self._failed(cancel, e))
        self.worker.run(lambda: self.computer.find_folders(query, cancel=cancel),
                        lambda found: self._show(cancel, found, True),
                        lambda e: self._failed(cancel, e))

    def _show(self, cancel, found, last: bool) -> None:
        if cancel.is_set():
            return
        for thing in found:
            detail = "App" if isinstance(thing, App) else thing.path
            item = QListWidgetItem(f"{thing.name}\n{detail}")
            item.setData(ID, thing)
            self.items.addItem(item)
        if last:
            self.hint.setText("Click one to open it." if self.items.count()
                              else "Nothing found with that name.")

    def _failed(self, cancel, error: Exception) -> None:
        if not cancel.is_set():
            expected = isinstance(error, LookupError | ValueError)
            self.hint.setText("")
            self.error.setText(str(error.args[0]) if expected else "The search didn't work.")
            self.error.show()

    def _open_first(self) -> None:
        if self.items.count():
            self._open(self.items.item(0))
        else:
            self.search()

    def _open(self, item) -> None:
        thing, cancel = item.data(ID), self.cancel
        job = ((lambda: self.computer.start(thing)) if isinstance(thing, App)
               else (lambda: self.computer.open_folder(thing.path)))
        self.worker.run(job, lambda _: self.reacted.emit("happy", f"Opening {thing.name}!"),
                        lambda e: self._failed(cancel, e))
