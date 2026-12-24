"""Where the chat model runs, which one to use, and getting more of them."""

import threading

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from jmo.agent.ollama_client import OllamaCancelled
from jmo.agent.providers import APPS, OFFERS, WEBSITES
from jmo.ui.panels import Page, button


class ModelsPage(Page):
    progress = Signal(object, object)  # bytes done and in total, from the download's thread

    def __init__(self, chat, settings, save, worker):
        super().__init__()
        self.chat, self.settings, self.save_file, self.worker = chat, settings, save, worker
        self.installing, self.cancel = "", threading.Event()
        self.app_box = QComboBox()
        for app, label in APPS.items():
            self.app_box.addItem(label, app)
        self.app_box.activated.connect(self._pick_app)
        top = QHBoxLayout()
        top.addWidget(QLabel("Chat model", objectName="heading"), 1)
        top.addWidget(QLabel("Runs in"))
        top.addWidget(self.app_box)
        self.swap_button = button("", lambda: chat.choose(chat.blocked, swap=True), "main")
        state = QHBoxLayout()
        state.addWidget(chat.connection, 1)
        state.addWidget(self.swap_button)
        state.addWidget(button("Check again", chat.wake, "link"))

        inner = QWidget()
        self.rows = QVBoxLayout(inner)
        self.rows.setContentsMargins(0, 0, 8, 0)
        area = QScrollArea(widgetResizable=True, frameShape=QScrollArea.Shape.NoFrame)
        area.setWidget(inner)
        area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget"
                           " { background: transparent; }")

        self.other = QLineEdit(maxLength=300)
        self.other.returnPressed.connect(self._install_other)
        more = QHBoxLayout()
        more.addWidget(self.other, 1)
        more.addWidget(button("Install", self._install_other))
        more.addWidget(button("Browse all", self._browse, "link"))
        self.download = QLabel(objectName="hint", wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        self.stop_button = button("Stop", self.cancel_install, "link")
        loading = QHBoxLayout()
        loading.addWidget(self.download, 1)
        loading.addWidget(self.stop_button)
        self.address = QLineEdit()
        self.address.editingFinished.connect(self._set_address)
        self.start_ai = QCheckBox()
        self.start_ai.clicked.connect(self._set_start)
        where = QHBoxLayout()
        where.addWidget(QLabel("Address"))
        where.addWidget(self.address, 1)
        where.addWidget(self.start_ai)

        self.box.addLayout(top)
        self.box.addLayout(state)
        self.box.addWidget(area, 1)
        self.box.addLayout(loading)
        self.box.addLayout(more)
        self.box.addLayout(where)
        self.box.addWidget(self.error)
        self.download.hide()
        self.stop_button.hide()
        self.progress.connect(self._show_progress)
        chat.models_changed.connect(self.redraw)
        self.redraw()

    def refresh(self) -> None:
        self.error.hide()
        self.redraw()
        self.chat.connect_model()

    # The list
    def redraw(self) -> None:
        app, chat = self.settings.ai_app, self.chat
        self.app_box.setCurrentIndex(self.app_box.findData(app))
        self.address.setText(self.settings.chat_url)
        can = bool(chat.starter and chat.starter.can_start(self.settings.chat_url))
        self.start_ai.setText(f"Start {APPS[app]} with JMO")
        self.start_ai.setEnabled(can)
        self.start_ai.setChecked(can and self.settings.start_ai)
        example = "owner/model" if app == "lmstudio" else "model:tag"
        self.other.setPlaceholderText(f"Another {APPS[app]} model, such as {example}")
        self.swap_button.setVisible(bool(chat.blocked))
        self.swap_button.setText(f"Switch to {chat.blocked}")

        while item := self.rows.takeAt(0):
            if widget := item.widget():
                widget.hide()
                widget.deleteLater()
        self.buttons = {}
        self.rows.addWidget(QLabel("On this PC", objectName="hint"))
        for name in chat.names:
            in_use = name == chat.brain.client.model
            self._row(name, name, "In use" if in_use else "Use", lambda n=name: chat.choose(n),
                      not in_use)
        if not chat.names:
            self.rows.addWidget(QLabel("None that I can chat with yet.", wordWrap=True))
        self.rows.addWidget(QLabel("More to install. Choose one smaller than your graphics "
                                   "card's memory.", objectName="hint", wordWrap=True))
        for offer in OFFERS:
            name = offer.names[app]
            if name not in chat.names:
                self._row(name, offer.label, f"Install, {offer.gigabytes[app]:g} GB",
                          lambda n=name: self.install(n), not self.installing)
        self.rows.addStretch()

    def _row(self, name: str, label: str, text: str, action, enabled: bool) -> None:
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(QLabel(label, textFormat=Qt.TextFormat.PlainText), 1)
        press = self.buttons[name] = button(text, action)
        press.setEnabled(enabled)
        line.addWidget(press)
        self.rows.addWidget(row)

    # Where it runs
    def _pick_app(self) -> None:
        if not self.attempt(lambda: self.chat.use_app(self.app_box.currentData())):
            self.app_box.setCurrentIndex(self.app_box.findData(self.settings.ai_app))

    def _set_address(self) -> None:
        url = self.address.text().strip()
        if url != self.settings.chat_url:
            self.attempt(lambda: self.chat.use_app(self.settings.ai_app, url))

    def _set_start(self, on: bool) -> None:
        self.settings.start_ai = on
        self.save_file()
        if on:
            self.chat.wake()

    def _browse(self) -> None:
        QDesktopServices.openUrl(QUrl(WEBSITES[self.settings.ai_app]))

    # Downloads
    def _install_other(self) -> None:
        if name := self.other.text().strip():
            self.install(name)

    def install(self, name: str) -> None:
        if self.installing:
            self.attempt(lambda: self._refuse(f"I'm still installing {self.installing}."))
            return
        self.error.hide()
        self.installing, self.cancel = name, threading.Event()
        cancel, client, starter = self.cancel, self.chat.brain.client.now, self.chat.starter
        app, url = self.settings.ai_app, self.settings.chat_url
        self.download.setText(f"Installing {name}...")
        self.download.show()
        self.stop_button.setText("Stop" if app == "ollama" else "Stop watching")
        self.stop_button.show()

        def job() -> None:
            if starter and starter.can_start(url):
                starter.start(url)
            client.install(name, self.progress.emit, cancel)

        self.worker.run(job, lambda _: self._installed(name, app),
                        lambda error: self._failed(error, app))
        self.redraw()

    @staticmethod
    def _refuse(text: str) -> None:
        raise ValueError(text)

    def cancel_install(self) -> None:
        self.cancel.set()

    def _show_progress(self, done: int, total: int) -> None:
        if self.installing and total:
            self.download.setText(f"Installing {self.installing}: {done * 100 // total}% of "
                                  f"{total / 1e9:.1f} GB")

    def _over(self, text: str) -> None:
        self.installing = ""
        self.download.setText(text)
        self.stop_button.hide()
        self.redraw()

    def _installed(self, name: str, app: str) -> None:
        self.other.clear()
        self._over(f"{name} is installed.")
        self.reacted.emit("proud", f"{name} is installed!")
        if app != self.settings.ai_app:
            return
        if self.chat.ready:
            self.chat.connect_model(fresh=True)  # show it, but keep the one in use
        else:
            self.chat.choose(name)

    def _failed(self, error: Exception, app: str) -> None:
        if isinstance(error, OllamaCancelled):
            if app == "ollama":
                self._over("Stopped. Install it again to go on from here.")
            else:
                self._over("LM Studio may still be downloading it. You can stop it there.")
        else:
            self._over(f"That didn't work. {error}")
