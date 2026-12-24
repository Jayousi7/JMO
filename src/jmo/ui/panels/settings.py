from PySide6.QtCore import QTime
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QScrollArea,
    QSpinBox,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from jmo.platform import autostart
from jmo.services.friendship import TRICKS
from jmo.ui.panels import Page, button

LOOKS = {"Match my system": "system", "Light": "light", "Dark": "dark"}
SIZES = {"Small": 2, "Medium": 3, "Large": 4, "Huge": 5}


class SettingsPage(Page):
    def __init__(self, settings, save, client, startup=autostart, pet=None,
                 customize=None, on_bar=None, on_look=None, chat=None, on_memory=None,
                 backups=None, shortcuts=None):
        super().__init__()
        self.settings, self.save_file, self.client = settings, save, client
        self.on_look = on_look or (lambda: None)
        self.startup, self.pet, self.on_bar = startup, pet, on_bar or (lambda on: None)
        self.autostart = QCheckBox("Start JMO when I log in")
        self.ai_url = QLineEdit()
        self.chat, self.shortcuts = chat, shortcuts
        self.start_ai = QCheckBox("Start LM Studio with JMO")
        self.ai_url.textChanged.connect(self._address_changed)
        self.water, self.stretch = (
            QSpinBox(maximum=480, singleStep=15, suffix=" min", specialValueText="Off")
            for _ in range(2))
        self.bedtime_on = QCheckBox("Remind me at")
        self.bedtime, self.quiet_from, self.quiet_to = (
            QTimeEdit(displayFormat="HH:mm") for _ in range(3))
        self.bedtime_on.toggled.connect(self.bedtime.setEnabled)
        bed, quiet = QHBoxLayout(), QHBoxLayout()
        bed.addWidget(self.bedtime_on)
        bed.addWidget(self.bedtime, 1)
        quiet.addWidget(self.quiet_from, 1)
        quiet.addWidget(QLabel("to"))
        quiet.addWidget(self.quiet_to, 1)
        form = QFormLayout()
        form.addRow("Water every", self.water)
        form.addRow("Stretch every", self.stretch)
        form.addRow("No reminders from", quiet)
        form.addRow("Bedtime", bed)
        if chat:
            model = QHBoxLayout()
            model.addWidget(chat.models, 1)
            model.addWidget(button("Check again", chat.wake))
            form.addRow("Chat model", model)
            form.addRow("", chat.connection)
        form.addRow("LM Studio address", self.ai_url)
        if chat:
            form.addRow("", self.start_ai)
        self.backups = backups
        if backups:
            form.addRow("Backups", backups)
        self.wander = QCheckBox("Let the robot roll around")
        self.top_bar = QCheckBox("Slide this bar down when I touch the top of the screen")
        self.briefing = QCheckBox("Tell me what today holds, once a day")
        self.size_box, self.mood_box = QComboBox(), QComboBox()
        self.size_box.addItems(SIZES)
        self.theme_box = QComboBox()
        self.theme_box.addItems(LOOKS)
        form.insertRow(0, "Theme", self.theme_box)
        inner = QWidget()
        lines = QVBoxLayout(inner)
        lines.setContentsMargins(0, 0, 8, 0)
        if pet:
            look = QHBoxLayout()
            look.addWidget(button("Change name, colors and style...", customize), 1)
            self.mood_box.addItem("Show a mood")
            self.mood_box.addItems([s.capitalize() for s in pet.skin.states
                                    if s not in TRICKS])
            self.mood_box.activated.connect(self._show_mood)
            look.addWidget(self.mood_box)
            lines.addLayout(look)
            form.insertRow(0, "Robot size", self.size_box)
        if on_memory:
            lines.addWidget(button("What I remember about you...", on_memory))
        if shortcuts and pet:
            lines.addWidget(self._shortcut_button())
        for box in (self.wander, self.top_bar, self.briefing, self.autostart):
            lines.addWidget(box)
        lines.addLayout(form)
        lines.addStretch()
        area = QScrollArea(widgetResizable=True, frameShape=QScrollArea.Shape.NoFrame)
        area.setWidget(inner)
        area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget"
                           " { background: transparent; }")
        self.box.addWidget(QLabel("Settings", objectName="heading"))
        self.box.addWidget(area, 1)
        self.box.addWidget(self.error)
        self.box.addWidget(button("Save settings", self.save, "main"))
        self.refresh()

    def refresh(self) -> None:
        s = self.settings
        self.error.hide()
        if self.backups:
            self.backups.refresh()
        self.autostart.setChecked(self.startup.is_enabled())
        self.ai_url.setText(s.ai_url)
        self._show_start_ai()
        self.wander.setChecked(s.wander)
        self.theme_box.setCurrentText(next(k for k, v in LOOKS.items() if v == s.theme))
        self.top_bar.setChecked(s.top_bar)
        self.briefing.setChecked(s.briefing)
        self.size_box.setCurrentText(next(k for k, v in SIZES.items() if v == s.scale))
        self.water.setValue(s.water_minutes)
        self.stretch.setValue(s.stretch_minutes)
        self.bedtime_on.setChecked(s.bedtime_on)
        self.bedtime.setEnabled(s.bedtime_on)
        for box, value in ((self.bedtime, s.bedtime), (self.quiet_from, s.quiet_from),
                           (self.quiet_to, s.quiet_to)):
            box.setTime(QTime.fromString(value, "HH:mm"))

    def _can_start_ai(self) -> bool:
        starter = self.chat and self.chat.starter
        return bool(starter and starter.can_start(self.ai_url.text()))

    def _address_changed(self) -> None:
        if self._can_start_ai() != self.start_ai.isEnabled():
            self._show_start_ai()

    def _show_start_ai(self) -> None:
        """Only offered for a server on this PC with LM Studio installed."""
        can = self._can_start_ai()
        self.start_ai.setEnabled(can)
        self.start_ai.setChecked(can and self.settings.start_ai)

    def _shortcut_button(self):
        out = button("Shortcuts to JMO...", lambda: None)
        menu = QMenu(out)
        for place in self.shortcuts.places:
            action = menu.addAction(place)
            action.setCheckable(True)
            action.triggered.connect(lambda on, p=place: self._set_shortcut(p, on))
        menu.aboutToShow.connect(lambda: [a.setChecked(self.shortcuts.made(a.text()))
                                          for a in menu.actions()])
        out.setMenu(menu)
        self.shortcut_menu = menu
        return out

    def _set_shortcut(self, place: str, on: bool) -> None:
        def change() -> None:
            try:
                if on:
                    self.shortcuts.add(place, self.pet.skin)
                else:
                    self.shortcuts.remove(place)
            except OSError as e:
                raise ValueError(f"The shortcut didn't work: {e.strerror or e}") from e

        if self.attempt(change):
            self.reacted.emit("print", "Shortcut added!" if on else "Shortcut removed.")

    def _show_mood(self, index: int) -> None:
        if index:
            self.pet.play(self.mood_box.currentText().lower())
        self.mood_box.setCurrentIndex(0)

    def _apply(self) -> None:
        s, url = self.settings, self.ai_url.text().strip()
        self.client.configure(url)  # ValueError for a bad address
        try:
            if self.autostart.isChecked() != self.startup.is_enabled():
                self.startup.set_enabled(self.autostart.isChecked())
        except OSError as e:
            raise ValueError(f"Your system refused the login setting: {e}") from e
        s.ai_url = url
        wake = False
        if self._can_start_ai():  # otherwise the box is off without the user's say
            wake = self.start_ai.isChecked() and not s.start_ai
            s.start_ai = self.start_ai.isChecked()
        if s.theme != LOOKS[self.theme_box.currentText()]:
            s.theme = LOOKS[self.theme_box.currentText()]
            self.on_look()
        s.wander, s.top_bar = self.wander.isChecked(), self.top_bar.isChecked()
        s.briefing = self.briefing.isChecked()
        self.on_bar(s.top_bar)
        if self.pet and s.scale != SIZES[self.size_box.currentText()]:
            self.pet.set_scale(SIZES[self.size_box.currentText()])
        s.water_minutes, s.stretch_minutes = self.water.value(), self.stretch.value()
        s.bedtime_on = self.bedtime_on.isChecked()
        s.bedtime = self.bedtime.time().toString("HH:mm")
        s.quiet_from = self.quiet_from.time().toString("HH:mm")
        s.quiet_to = self.quiet_to.time().toString("HH:mm")
        self.save_file()
        if wake:
            self.chat.wake()

    def save(self) -> None:
        if self.attempt(self._apply):
            self.reacted.emit("print", "Settings filed!")
