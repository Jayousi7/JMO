"""Shows the briefing: as a speech bubble, or in the bar while that is open."""

import sqlite3
import sys

READING = 90  # ms per character


class Briefer:
    def __init__(self, desk, service):
        self.desk, self.service = desk, service
        self.hold = 0  # seconds the bubble stays, so other reminders wait

    def tick(self) -> None:
        self.hold = max(0, self.hold - 1)
        try:
            if self.service.check(self._free()):
                self._show()
        except (sqlite3.Error, ValueError, OSError) as e:
            print(f"Could not show the briefing: {type(e).__name__}", file=sys.stderr)

    def _free(self) -> bool:
        """Nothing else needs the user, and there is a place to show it."""
        d = self.desk
        if d.ringing or d.window.blocked or d.focus.state().phase == "work":
            return False
        if d.window.opened:
            return not (d.status_hold or d.window.quick.text().strip() or self._answering())
        return d.pet.isVisible() and not d.pet.dragging and not d.pet.bubble.isVisible()

    def _answering(self) -> bool:
        return self.desk.window.page == "Chat" and self.desk.chat.brain.busy

    def _show(self) -> None:
        d, text = self.desk, self.service.text()
        ms = max(15000, READING * len(text))
        self.service.mark_shown()
        d.pet.play("happy")
        if not d.window.opened:
            d.pet.say(text, ms)
            self.hold = ms // 1000
        elif d.window.page != "Chat" or not d.chat.note(text):
            self._line()

    def _line(self) -> None:
        self.desk.window.status.setText(self.service.summary())
        self.desk.status_hold = 15

    def show_now(self) -> None:
        """/today: the bar is open, so it goes to the chat. It is never sent to the model."""
        try:
            text = self.service.text()
            self.service.mark_shown()
            if self.desk.chat:
                self.desk.open("Chat")
                if self.desk.chat.note(text):
                    return
            self._line()
        except (sqlite3.Error, ValueError, OSError):
            self.desk._say("I can't read my papers right now. Try again in a moment.")
