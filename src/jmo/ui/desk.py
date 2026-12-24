"""Connects the top bar, the robot and the once-a-second check for alarms and focus."""

import re
import sqlite3
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer

from jmo.platform.desktop import fullscreen_app
from jmo.services.care import LINES
from jmo.services.quick import Quick, parse
from jmo.ui.briefer import Briefer
from jmo.ui.commands import BY_NAME, CommandsPage, split
from jmo.ui.panels import friendly
from jmo.ui.panels.alarms import AlarmsPage
from jmo.ui.panels.notes import NotesPage
from jmo.ui.panels.tasks import TasksPage
from jmo.ui.ringer import RING_SECONDS, Chime, RingWindow
from jmo.ui.theme import style_sheet
from jmo.ui.topbar import TopBar

PAGES = ("Notes", "Tasks", "Alarms")
# Clear enough to do at once, without waiting for the AI.
INSTANT = re.compile(r"\s*(?:(?:note|task|todo)\s*:|focus(?: \d+)?(?: ?min(?:utes)?)?\s*$)", re.IGNORECASE)


class Desk(QObject):
    def __init__(self, pet, notes, tasks, alarms, focus, now, folder: Path, chime=None,
                 extra=None, care=None, hover=True,
                 computer=None, worker=None, briefing=None):
        super().__init__()
        self.pet, self.alarms, self.focus, self.now = pet, alarms, focus, now
        self.chime = chime or Chime(folder)
        self.care, self.computer, self.worker = care, computer, worker
        self.briefer = Briefer(self, briefing) if briefing else None
        self.status_hold = 0  # seconds to leave a message in the bar
        self.notify = lambda title, text: None
        self.ringing: dict[int, str] = {}
        self.notes, self.tasks = notes, tasks
        core = dict(zip(PAGES, (NotesPage(notes, now), TasksPage(tasks, now),
                                AlarmsPage(alarms, now))))
        self.pages = {**core, "Commands": CommandsPage(), **(extra or {})}
        self.window = TopBar(self.pages, hover)
        for page in self.pages.values():
            page.reacted.connect(self.react)
        self.window.submitted.connect(self.submit)
        self.window.typed.connect(self.preview)
        pet.open_requested.connect(self.toggle)
        pet.drawn.connect(lambda: self.window.face.setPixmap(pet.picture(1)))
        self.chat = self.pages.get("Chat")
        if self.chat:
            self.chat.asked.connect(lambda: self.open("Chat"))
            self.window.hold = lambda: self.chat.request is not None
            self.window.slid_open.connect(lambda: self.chat.connect_model())
            self.window.resume = lambda: "Chat" if self.chat.recent() else ""
            self.chat.grew.connect(self.window.fit_page)
            self.chat.launched.connect(self.window.close_bar)
            self.chat.want_chats.connect(lambda: self.open("Chats"))
        if chats := self.pages.get("Chats"):
            chats.chosen.connect(lambda id: self.chat.open_chat(id) and self.open("Chat"))
            chats.removed.connect(self.chat.delete_chat)
        self.commands, self.before_commands = self.pages["Commands"], ""
        self.commands.picked.connect(self._pick)
        self.window.quick.installEventFilter(self)
        self.tucked = False  # the robot left the desktop because it is in the open bar
        self.window.slid_open.connect(self._robot_in)
        self.window.slid_shut.connect(self._robot_out)
        self.ring_window = RingWindow()
        self.apply_theme()
        self.ring_window.snoozed.connect(self.snooze)
        self.ring_window.dismissed.connect(self.dismiss)
        pet.snooze_requested.connect(self.snooze)
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.tick)

    def apply_theme(self) -> None:
        """Match every window and its icon to the robot's current look."""
        self.window.apply_theme(self.pet.skin)
        for page in self.pages.values():
            page.apply_theme(self.pet.skin)
        self.pages["Tasks"].refresh()
        self.pet.bubble.update()
        self.ring_window.setStyleSheet(style_sheet(self.pet.skin))
        self.ring_window.setWindowIcon(self.pet.skin.icon())

    def start(self, notify) -> None:
        self.notify = notify
        self.window.start()
        if self.chat:
            self.chat.wake()
        self.show_status()
        self.timer.start()

    def close(self) -> None:
        self.timer.stop()
        for page in self.pages.values():
            page.leave()
        self.chime.stop()
        self.ring_window.hide()
        self.window.hide()

    def open(self, name: str) -> None:
        self.window.open_bar(name)

    def _robot_in(self) -> None:
        if self.pet.isVisible():  # it may be hidden by the user, and then it stays so
            self.tucked = True
            self.pet.hide()

    def _robot_out(self) -> None:
        if self.tucked:
            self.tucked = False
            self.pet.show()
            if self.ringing:
                self._ring_bubble()

    def toggle(self) -> None:
        if self.window.opened:
            self.window.close_bar()
        else:
            self.window.open_bar(self.window.resume())

    # The one-line box
    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.KeyPress and self.window.page == "Commands":
            key = event.key()
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                self.commands.move(1 if key == Qt.Key.Key_Down else -1)
                return True
            if key == Qt.Key.Key_Tab and self.commands.current():
                self.window.quick.setText(f"/{self.commands.current()} ")
                return True
        return super().eventFilter(watched, event)

    def _show_commands(self, text: str) -> None:
        page = self.window.page
        if text.startswith("/"):
            if page != "Commands":
                self.before_commands = page
            self.commands.show_matches(text)
            if page != "Commands":
                self.window.show_page("Commands")
            self.window.fit_page()
        elif page == "Commands":
            self.window.show_page(self.before_commands)

    def _pick(self, name: str) -> None:
        """A command chosen from the list: run it, or wait for what it needs."""
        if BY_NAME[name].needs:
            self.window.quick.setText(f"/{name} ")
            self.window.quick.setFocus()
        else:
            self.command(f"/{name}")

    def command(self, line: str) -> None:
        name, rest = split(line)
        if name not in BY_NAME:
            if name and " " not in line.strip() and self.commands.current():
                self._pick(self.commands.current())
            else:
                self._say(f"I don't know /{name}. Type / to see what I do know.")
            return
        c = BY_NAME[name]
        if c.needs and not rest:
            self.window.quick.setText(f"/{name} ")
            self._say(f"Like this: /{name} {c.takes}")
            return
        self.window.quick.clear()  # also puts back the page from before the list
        if name in ("task", "note", "alarm"):
            self.quick_add(f"{name}{' ' if name == 'alarm' else ': '}{rest}")
        elif name in ("open", "find"):
            self._open_or_find(Quick(name, rest))
        elif name == "focus":
            self._focus_command(rest)
        elif name == "today" and self.briefer:
            self.briefer.show_now()
        elif name in ("tasks", "notes", "alarms", "memory", "settings"):
            self.open(name.capitalize())
        elif self.chat and name == "new":
            self.chat.new()
            self.open("Chat")
        elif self.chat and name == "chats":
            self.pages["Chats"].search.setText(rest)
            self.open("Chats")
        elif self.chat and name == "stop":
            self.chat.stop()

    def _focus_command(self, rest: str) -> None:
        if rest.lower() == "stop":
            self.focus.stop()
            self._say("Focus stopped.")
        elif not rest or rest.isdecimal():
            self.quick_add(f"focus {rest}".strip())
        else:
            self._say("Like this: /focus 25, or /focus stop")

    def _say(self, text: str) -> None:
        self.window.status.setText(text)
        self.status_hold = 6

    def preview(self, text: str) -> None:
        self._show_commands(text)
        if text and not self.ringing and self.pet.behavior.state in ("idle", "roll", "sleep"):
            self.pet.play("listening", 3)
        if text.startswith("/"):
            self.window.status.setText("Up and Down to choose, Enter to run")
        elif text.strip() and self._for_chat(text):
            self.window.status.setText("Enter to ask")
        elif text.strip():
            self.window.status.setText("Enter to add  " + parse(text, self.now()).describe(
                self.now()))
        else:
            self.show_status()

    def _ai_name(self) -> str:
        return getattr(self.chat, "app_name", "LM Studio or Ollama")

    def _for_chat(self, line: str) -> bool:
        return bool(self.chat and self.chat.ready and not INSTANT.match(line))

    def submit(self, line: str) -> None:
        """Everything goes to the chat, except what is clear without it or when AI is off."""
        line = line.strip()
        if line.startswith("/"):
            self.command(line)
        elif line and self._for_chat(line):
            self.window.show_page("Chat")
            if self.chat.send(line):
                self.window.quick.clear()
        elif line.endswith("?"):
            self.window.status.setText(f"I need {self._ai_name()} running to answer questions.")
            self.status_hold = 6
            if self.chat:
                self.chat.wake()
        else:
            self.quick_add(line)

    def quick_add(self, line: str) -> None:
        if not line.strip():
            return
        q = parse(line, self.now())
        if q.kind in ("open", "find") and self.computer:
            self._open_or_find(q)
            return
        try:
            if q.kind == "note":
                self.notes.add(q.text)
                page, said = "Notes", "Noted and filed!"
            elif q.kind == "focus":
                self.focus.start(q.minutes)
                page, said = "", "Focus time! I'll sit still."
            elif q.kind == "alarm":
                if q.when is None:
                    raise ValueError("What time should it ring? For example: alarm 7:30 swim")
                day = None if q.days else f"{q.when:%Y-%m-%d}"
                alarm = self.alarms.add(f"{q.when:%H:%M}", q.text[:80], day, q.days)
                page, said = "Alarms", f"I'll ring {friendly(alarm.next_at, self.now())}!"
            else:
                self.tasks.add(q.text, q.when, q.repeat)
                page, said = "Tasks", "Added to the list!"
        except ValueError as e:
            self.window.status.setText(str(e))
            return
        self.window.quick.clear()
        if page and self.window.page == page:
            self.pages[page].refresh()
        self.react("print", said)
        self.window.status.setText(q.describe(self.now()) + "  - added")
        self.status_hold = 4

    def _open_or_find(self, q) -> None:
        self.window.quick.clear()
        if q.kind == "find":
            self.window.show_page("Find")
            self.pages["Find"].look_for(q.text)
            return

        def opened(app) -> None:
            self.window.close_bar()
            self.react("happy", f"Opening {app.name}!")

        def failed(error: Exception) -> None:
            known = isinstance(error, LookupError)
            self.window.status.setText(str(error.args[0]) if known else "That didn't open.")
            self.status_hold = 10
            self.react("oops", "")

        self.window.status.setText(f"Looking for {q.text}...")
        self.status_hold = 10
        self.worker.run(lambda: self.computer.open_app(q.text), opened, failed)

    def toggle_focus(self) -> None:
        if self.focus.state().phase == "idle":
            self.focus.start()
            self.react("proud", "Focus time! I'll sit still.")
        else:
            self.focus.stop()
        self.show_status()

    def show_status(self) -> None:
        now, state, parts = self.now(), self.focus.state(), []
        if state.phase != "idle":
            minutes, seconds = divmod(state.remaining_seconds, 60)
            word = "Paused" if state.paused else state.phase.capitalize()
            parts.append(f"{word} {minutes:02}:{seconds:02}")
        if self.chat and getattr(self.chat, "waking", False):
            parts.append("Waking up the chat model...")
        rings = [(a.snooze_until or a.next_at, a.label) for a in self.alarms.list()
                 if a.enabled and (a.snooze_until or a.next_at)]
        if rings:
            when, label = min(rings, key=lambda r: r[0])
            label = label if len(label) <= 22 else label[:21] + "…"
            parts.append(f"Next alarm {friendly(when, now)} {label}".rstrip())
        today = sum(1 for t in self.tasks.list() if t.due and t.due.date() <= now.date())
        if today:
            parts.append(f"{today} due today")
        self.window.status.setText("   |   ".join(parts) or f"{now:%A %d %B, %H:%M}")

    def react(self, mood: str, line: str) -> None:
        if not self.ringing:
            self.pet.play(mood, None if mood == "thinking" else 4)
            if line:
                self.pet.say(line)

    def tick(self) -> None:
        try:
            due = self.alarms.check()
            event = self.focus.tick()
            phase = self.focus.state()
        except sqlite3.Error as e:  # e.g. a briefly locked file: try again next second
            print(f"Could not check alarms: {e}", file=sys.stderr)
            return
        self.pet.quiet = phase.phase == "work" and not phase.paused
        if event:
            self._focus_event(event)
        missed = [d for d in due if d.missed]
        if missed:
            lines = [f"{d.alarm.label or 'Alarm'} ({friendly(d.scheduled_for, self.now())})"
                     for d in missed]
            self._tell("oops", "Missed while I was away: " + ", ".join(lines), 15000)
        for d in due:
            if not d.missed:
                self.ringing[d.alarm.id] = d.alarm.label or f"Alarm {d.scheduled_for:%H:%M}"
        if any(not d.missed for d in due):
            self._ring()
        if due:
            self.pages["Alarms"].refresh()
        if self.care:
            reading = bool(self.briefer and self.briefer.hold)
            kind = self.care.check(busy=bool(self.ringing) or self.pet.quiet or reading)
            if kind:
                self._tell("sleep" if kind == "bedtime" else "happy", LINES[kind], 10000)
        self.window.set_blocked(fullscreen_app())
        if self.briefer:
            self.briefer.tick()
        if self.window.opened:
            if self.status_hold:
                self.status_hold -= 1
            elif not self.window.quick.text().strip():
                self.show_status()

    def _tell(self, mood: str, text: str, ms: int = 8000) -> None:
        if not self.ringing:
            self.pet.play(mood)
            self.pet.say(text, ms)
            if self.window.opened:  # no speech bubble while the robot is in the bar
                self._say(text)
        self.notify("JMO", text)

    def _focus_event(self, event: str) -> None:
        if event == "work_done":
            resting = self.focus.state().phase == "break"
            text = "Focus done! Take a break." if resting else "Focus done! Nice work."
        else:
            text = "Break's over. Ready for another round?"
        if not self.ringing:
            self.chime.play(1)
        self._tell("proud", text)

    def _ring(self) -> None:
        text = "\n".join(self.ringing.values())
        self.pet.set_ringing(True)
        self._ring_bubble()
        self.chime.play(RING_SECONDS)
        self.ring_window.text.setText(text)
        self.ring_window.show()
        self.ring_window.raise_()
        self.notify("JMO alarm", text)

    def _ring_bubble(self) -> None:
        text = "\n".join(self.ringing.values())
        self.pet.say(f"{text}\n(click me to snooze)", RING_SECONDS * 1000)

    def snooze(self) -> None:
        self._finish(self.alarms.snooze, "Five more minutes!")

    def dismiss(self) -> None:
        self._finish(self.alarms.dismiss, "Alarm off!")

    def _finish(self, action, line: str) -> None:
        if not self.ringing:
            return
        ids = list(self.ringing)
        self.ringing.clear()
        self.chime.stop()
        self.ring_window.hide()
        self.pet.set_ringing(False)
        for id in ids:
            try:
                action(id)
            except LookupError:
                pass  # deleted while it was ringing
        self.pet.say(line)
        self.pages["Alarms"].refresh()
