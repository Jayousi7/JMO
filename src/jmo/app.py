"""Startup, single instance, tray and menu."""

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from jmo.agent.lmstudio_cli import LMStudio
from jmo.agent.ollama_app import Ollama
from jmo.agent.providers import ADDRESSES, AIClient
from jmo.platform.desktop import data_dir, prepare_environment
from jmo.platform.presence import Presence
from jmo.platform.remote import Remote, send_toggle
from jmo.platform.shortcut import Shortcuts
from jmo.services.alarms import AlarmsService
from jmo.services.backup import BackupService
from jmo.services.briefing import BriefingService
from jmo.services.care import CareService
from jmo.services.computer import Computer
from jmo.services.focus import FocusService
from jmo.services.friendship import FriendshipService
from jmo.services.memory import MemoryService
from jmo.services.notes import NotesService
from jmo.services.tasks import TasksService
from jmo.services.voice import Transcriber
from jmo.settings import Settings
from jmo.ui.backups import BackupKeeper, BackupRow, open_data
from jmo.ui.brain import Brain
from jmo.ui.customize import CustomizeDialog
from jmo.ui.desk import Desk
from jmo.ui.friend import Friend
from jmo.ui.panels.chat import ChatPage
from jmo.ui.panels.chats import ChatsPage
from jmo.ui.panels.find import FindPage
from jmo.ui.panels.memory import MemoryPage
from jmo.ui.panels.models import ModelsPage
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
    parser.add_argument("--data", type=Path, help="folder for your notes and settings")
    parser.add_argument("--toggle", action="store_true",
                        help="open or close the bar of the JMO that is already running")
    args = parser.parse_args()
    folder = data_dir(args.data)
    if args.toggle:
        if send_toggle(folder):
            return 0
        print("JMO is not running.", file=sys.stderr)
        return 1
    prepare_environment()
    app = QApplication(sys.argv[:1])
    app.setApplicationName("JMO")
    app.setQuitOnLastWindowClosed(False)

    lock = QLockFile(str(folder / "jmo.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None, "JMO", "JMO is already running.")
        return 0
    backups = BackupService(folder)
    try:
        conn = open_data(backups)  # may restore a backup, so before the settings
    except (sqlite3.Error, OSError, RuntimeError) as e:
        QMessageBox.critical(None, "JMO", f"Can't open your notes and alarms: {e}")
        return 1
    try:
        settings = Settings.load(folder / "settings.json")
        skin = Skin(args.skin, settings.style, settings.colors, settings.outfit)
    except SkinError as e:
        QMessageBox.critical(None, "JMO", str(e))
        return 1

    def now() -> datetime:
        return datetime.now().astimezone()

    set_mode(settings.theme)
    app.setWindowIcon(skin.icon())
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
    friendship = FriendshipService(conn, now)
    editor: CustomizeDialog | None = None

    def customize() -> None:
        nonlocal editor
        if editor is not None:
            editor.raise_()
            editor.activateWindow()
            return
        editor = CustomizeDialog(pet.skin, settings, first_run=False, friendship=friendship)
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
            refresh_shortcuts()
            pet.play("proud")
            pet.say(greeting())
        editor.deleteLater()
        editor = None

    def greeting() -> str:
        return f"{settings.name}, reporting for duty!" if settings.name else "Reporting for duty!"

    pet.changed.connect(save)
    shortcuts = Shortcuts(folder)

    def refresh_shortcuts() -> None:
        try:
            shortcuts.refresh(pet.skin)
        except OSError as e:
            print(f"Could not update the shortcuts: {e}", file=sys.stderr)

    refresh_shortcuts()

    def restyle() -> None:
        set_mode(settings.theme)
        desk.apply_theme()

    core = (NotesService(conn, now), TasksService(conn, now), AlarmsService(conn, now),
            FocusService(conn, now))
    memory = MemoryService(conn, now)
    starters = {"lmstudio": LMStudio(), "ollama": Ollama()}
    if not settings.ai_app:  # not chosen yet: Ollama only if it is the one that is here
        here = {app: s.can_start(ADDRESSES[app]) for app, s in starters.items()}
        only_ollama = here["ollama"] and not here["lmstudio"] and not settings.ai_model
        settings.ai_app = "ollama" if only_ollama else "lmstudio"
    try:
        client = AIClient(settings.ai_app, settings.chat_url)
    except ValueError:
        settings.chat_url = ADDRESSES[settings.ai_app]
        client = AIClient(settings.ai_app, settings.chat_url)
    computer = Computer()
    brain = Brain(client, *core, memory, now, lambda: settings.name, computer)
    ai_worker, find_worker = Worker(), Worker()  # a slow folder search must not hold up the chat
    backup_worker = Worker()
    keeper = BackupKeeper(backups, conn, backup_worker)
    chat = ChatPage(brain, ai_worker, settings, save, starters)
    model_worker = Worker()  # a download can take an hour
    models = ModelsPage(chat, settings, save, model_worker)
    desk = Desk(pet, *core, now, folder, care=CareService(settings, now),
                extra={"Chat": chat, "Chats": ChatsPage(memory, now), "Find": FindPage(computer, find_worker),
                       "Memory": MemoryPage(memory), "Models": models,
                       "Settings": SettingsPage(
                           settings, save, pet=pet, customize=lambda: customize(),
                           on_bar=lambda on: desk.window.set_hover(on),
                           on_look=lambda: restyle(),
                           on_memory=lambda: desk.open("Memory"), on_models=lambda: desk.open("Models"),
                           backups=BackupRow(keeper, app.quit), shortcuts=shortcuts)},
                computer=computer, worker=find_worker, hover=settings.top_bar,
                briefing=BriefingService(conn, settings, *core[1:], now, Presence(QCursor.pos).idle))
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
    keeper.start(lambda mood, text: (desk.react(mood, text), desk.notify("JMO", text)))
    friend = Friend(desk, friendship)
    friend.start()
    try:
        return app.exec()
    finally:
        shortcut.release()
        remote.close()
        voice.close()
        voice_worker.close()
        keeper.timer.stop()
        friend.timer.stop()
        desk.close()
        brain.close()
        ai_worker.close()
        find_worker.close()
        backup_worker.close()
        models.cancel_install()
        model_worker.close()
        conn.close()
