"""Startup, single instance, tray and menu."""

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from jmo.agent.lmstudio_client import DEFAULT_URL, LMStudioClient
from jmo.db import connect
from jmo.platform.desktop import data_dir, prepare_environment
from jmo.platform.remote import Remote, send_toggle
from jmo.services.alarms import AlarmsService
from jmo.services.care import CareService
from jmo.services.computer import Computer
from jmo.services.focus import FocusService
from jmo.services.memory import MemoryService
from jmo.services.notes import NotesService
from jmo.services.tasks import TasksService
from jmo.services.voice import Transcriber
from jmo.settings import Settings
from jmo.ui.brain import Brain
from jmo.ui.customize import CustomizeDialog
from jmo.ui.desk import Desk
from jmo.ui.panels.chat import ChatPage
from jmo.ui.panels.chats import ChatsPage
from jmo.ui.panels.find import FindPage
from jmo.ui.panels.memory import MemoryPage
from jmo.ui.panels.settings import SettingsPage
from jmo.ui.pet_window import PetWindow
from jmo.ui.shortcut import Shortcut, ShortcutRow
from jmo.ui.sprites import DEFAULT_SKIN, Skin, SkinError
from jmo.ui.theme import set_mode
from jmo.ui.voice import Voice, VoiceRow
from jmo.ui.worker import Worker


def build_menu(pet: PetWindow, desk: Desk, quit_app) -> QMenu:
    """Only the daily things; everything else lives in the bar."""
    menu = QMenu()
    menu.addAction("Open JMO", lambda: desk.window.open_bar(desk.window.resume()))
    focus = menu.addAction("Start focus", desk.toggle_focus)
    menu.addAction("Settings", lambda: desk.open("Settings"))
    menu.addSeparator()
    toggle = None
    if QSystemTrayIcon.isSystemTrayAvailable():  # otherwise there is no way back
        toggle = menu.addAction("Hide robot", lambda: pet.setVisible(not pet.isVisible()))
    menu.addAction("Quit", quit_app)

    def update() -> None:
        focus.setText("Start focus" if desk.focus.state().phase == "idle" else "Stop focus")
        if toggle:
            toggle.setText("Hide robot" if pet.isVisible() else "Show robot")

    menu.aboutToShow.connect(update)
    return menu


def main() -> int:
    parser = argparse.ArgumentParser(prog="jmo")
    parser.add_argument("--skin", type=Path, default=DEFAULT_SKIN, help="skin folder to use")
    parser.add_argument("--toggle", action="store_true",
                        help="open or close the bar of the JMO that is already running")
    args = parser.parse_args()
    if args.toggle:
        if send_toggle(data_dir()):
            return 0
        print("JMO is not running.", file=sys.stderr)
        return 1
    prepare_environment()
    app = QApplication(sys.argv[:1])
    app.setApplicationName("JMO")
    app.setQuitOnLastWindowClosed(False)

    folder = data_dir()
    try:
        settings = Settings.load(folder / "settings.json")
        skin = Skin(args.skin, settings.style, settings.colors)
    except SkinError as e:
        QMessageBox.critical(None, "JMO", str(e))
        return 1

    try:
        conn = connect(folder / "jmo.db")
    except (sqlite3.Error, OSError) as e:
        QMessageBox.critical(None, "JMO", f"Can't open your notes and alarms: {e}")
        return 1

    def now() -> datetime:
        return datetime.now().astimezone()

    set_mode(settings.theme)
    app.setWindowIcon(skin.icon())
    lock = QLockFile(str(folder / "jmo.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None, "JMO", "JMO is already running.")
        return 0
    path = folder / "settings.json"

    def save() -> None:
        try:
            settings.save(path)
        except OSError as e:
            print(f"Could not save settings: {e}", file=sys.stderr)

    if not settings.setup_done:
        dialog = CustomizeDialog(skin, settings, first_run=True)
        if dialog.exec():
            skin = dialog.skin
            save()

    pet = PetWindow(skin, settings)
    editor: CustomizeDialog | None = None

    def customize() -> None:
        nonlocal editor
        if editor is not None:
            editor.raise_()
            editor.activateWindow()
            return
        editor = CustomizeDialog(pet.skin, settings, first_run=False)
        editor.finished.connect(customized)
        editor.show()

    def customized(result: int) -> None:
        nonlocal editor
        if result:
            pet.set_skin(editor.skin)
            app.setWindowIcon(pet.skin.icon())
            tray.setIcon(pet.skin.icon())
            desk.apply_theme()
            save()
            pet.play("proud")
            pet.say(greeting())
        editor.deleteLater()
        editor = None

    def greeting() -> str:
        return f"{settings.name}, reporting for duty!" if settings.name else "Reporting for duty!"

    pet.changed.connect(save)

    def restyle() -> None:
        set_mode(settings.theme)
        desk.apply_theme()

    core = (NotesService(conn, now), TasksService(conn, now), AlarmsService(conn, now),
            FocusService(conn, now))
    memory = MemoryService(conn, now)
    try:
        client = LMStudioClient(settings.ai_url, settings.ai_model)
    except ValueError:
        settings.ai_url = DEFAULT_URL
        client = LMStudioClient(settings.ai_url, settings.ai_model)
    computer = Computer()
    brain = Brain(client, *core, memory, now, lambda: settings.name, computer)
    ai_worker, find_worker = Worker(), Worker()  # a slow folder search must not hold up the chat
    chat = ChatPage(brain, ai_worker, settings, save)
    desk = Desk(pet, *core, now, folder, care=CareService(settings, now),
                extra={"Chat": chat, "Chats": ChatsPage(memory, now), "Find": FindPage(computer, find_worker),
                       "Memory": MemoryPage(memory),
                       "Settings": SettingsPage(
                           settings, save, client, pet=pet, customize=lambda: customize(),
                           on_bar=lambda on: desk.window.set_hover(on),
                           on_look=lambda: restyle(), chat=chat,
                           on_memory=lambda: desk.open("Memory"))},
                computer=computer, worker=find_worker, hover=settings.top_bar)
    shortcut = Shortcut(settings, desk.window.call)
    shortcut.start()
    remote = Remote(folder)
    remote.toggled.connect(desk.window.call)
    remote.listen()
    voice_worker = Worker()
    voice = Voice(desk, settings, save, voice_worker, Transcriber(folder))
    for row in (ShortcutRow(shortcut), VoiceRow(voice)):
        desk.pages["Settings"].add_row(row)
    app.styleHints().colorSchemeChanged.connect(lambda _: desk.apply_theme())
    menu = build_menu(pet, desk, app.quit)
    pet.menu_requested.connect(menu.popup)
    tray = QSystemTrayIcon(skin.icon())
    tray.setToolTip("JMO")
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda why: pet.setVisible(not pet.isVisible())
        if why == QSystemTrayIcon.ActivationReason.Trigger else None)
    tray.show()
    pet.show()
    pet.say(shortcut.error or greeting())
    desk.start(lambda title, text: tray.showMessage(title, text, pet.skin.icon()))
    try:
        return app.exec()
    finally:
        shortcut.release()
        remote.close()
        voice.close()
        voice_worker.close()
        desk.close()
        brain.close()
        ai_worker.close()
        find_worker.close()
        conn.close()
