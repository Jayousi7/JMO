# JMO

A pixel-art robot that lives on your desktop (Windows and Linux).

    python -m venv .venv
    .venv/Scripts/python -m pip install -e ".[dev]"    # Linux: .venv/bin/python
    .venv/Scripts/python -m jmo

On first launch you name your robot and choose its colors and style. Change them any time
under **Settings**.

Touch the top middle of the screen, or double-click the robot, and type: `remind me at 5 to call
mom`, `what's left today?`, `open blender`, `find my invoices folder`. The answer unfolds below.
Type `/` to see
every command, such as `/new`, `/chats` or `/open blender`. The button beside the box opens your
chat, tasks, notes, alarms and settings. `note: ...`, `task: ...`
and `focus 25` are instant. Without a chat model the box still adds tasks, notes and alarms.

The chat model runs on your own computer, in [LM Studio](https://lmstudio.ai) or
[Ollama](https://ollama.com). Choose the app under **Settings > Chat model**, then use a model you
have or install one from there. JMO starts the app by itself if it is on this PC; that can be
turned off on the same page.

**Settings** can also add JMO to the Start menu and desktop.

Press **Ctrl+Alt+J** anywhere to open the box ready to type, and again to close it. Change it under
**Settings**. Wayland doesn't allow this: bind a key to `jmo --toggle` in your desktop's keyboard
settings instead.

To talk instead of typing, install the extra with `pip install -e ".[voice]"`, turn on **Voice** in
Settings (a 60 MB download) and hold Space in the empty box. Speech is turned into text on your own
processor; the sound never leaves the PC and is never saved.

Click to pet, drag to move, right-click for the short menu.

Once a day, when you first sit down after 6:00, the robot tells you what is due, which alarms are
coming and what you finished yesterday. `/today` shows it again; turn it off under **Settings**.

Alarms ring only while JMO is running;
ones missed while the PC was asleep or JMO was closed are reported afterwards. Click the robot
to snooze.

JMO backs up your notes, tasks, alarms, chats and settings once a day, and before an update. Go
back to one under **Settings > Backups**; it is put back the next time JMO starts.

You and the robot become friends as you finish tasks and focus sessions. Each level unlocks a
small outfit or a new trick; see **Change name, colors and style** in the settings.

- Redraw the sprites: `python tools/make_sprites.py`
- Score a chat model: `python tools/score_model.py` (`--app ollama` for Ollama)
- Build a standalone app in `dist/JMO`: `python tools/build_app.py`
- Run the tests: `python -m pytest`
- Custom skin: a folder with `skin.json` and its sheet; start with `python -m jmo --skin <folder>`.
  Optional outfits are see-through sheets with the same layout, listed under `outfits`
