# JMO

A pixel-art robot that lives on your desktop and helps with your day: notes, tasks, alarms, focus
sessions and a chat that can do all of it for you. It runs on Windows and Linux, and the AI runs
on your own computer.

![The robot sets an alarm, ticks off a task and shows its outfits](docs/jmo.gif)

## What it does

- **Chat that acts.** `remind me at 5 to call mom`, `what's left today?`, `open blender`,
  `find my invoices folder`. It asks before it deletes anything.
- **Notes, tasks, alarms and focus sessions**, which also work without any AI.
- **Memory** of what you tell it about yourself. You can read, change and delete all of it.
- **A daily briefing**, water and stretch reminders, and quiet hours.
- **A robot of your own.** You pick its name, colors and style. It becomes your friend as you
  finish things, and learns tricks and gets outfits.
- **Private.** Your data stays on your computer, with a backup every day.

## Install

Get the newest version from the **[download page](https://github.com/Jayousi7/JMO/releases/latest)**.
You don't need Python or anything else.

- **Windows 10 and 11:** run `JMO-Setup.exe`. It needs no administrator rights. The app isn't signed
  yet, so Windows may warn you: choose **More info > Run anyway**.
- **Linux (64-bit, from about 2022 on):** download `JMO-x86_64.AppImage`, allow it to run
  (`chmod +x JMO-x86_64.AppImage`) and open it.

To update, install the newer version the same way. Your notes and settings stay.

For the chat, install [LM Studio](https://lmstudio.ai) or [Ollama](https://ollama.com). Then open
**Settings > Chat model** in JMO, choose which of the two to use, and pick a model you have or
install one from the list. JMO starts the app by itself when it is on the same computer. It is
tested most with Gemma 4 12B, on a graphics card with 12 GB of memory. The list has smaller models
too, but expect more mistakes from them.

## Use

Touch the top middle of the screen, double-click the robot, or press **Ctrl+Alt+J**, and type. The
answer unfolds below.

| Type | To |
|---|---|
| `note: ...`, `task: ...`, `focus 25` | do it at once, without the AI |
| `/` | see every command, such as `/new`, `/chats`, `/today` or `/open blender` |
| hold Space in the empty box | talk instead (see below) |

Click the robot to pet it, drag it to move it, right-click for a short menu. The button beside the
box opens your chat, tasks, notes, alarms and settings.

- **Alarms** ring only while JMO is running. Ones you missed are reported afterwards. Click the
  robot to snooze.
- **Backups** are made once a day and before an update. Go back to one under
  **Settings > Backups**.
- **Settings** can also add JMO to the Start menu and desktop, start it when you log in, and change
  the shortcut. On Wayland, bind a key to the command shown there in your desktop's keyboard settings.
- **Voice** is off until you turn it on in Settings (a 60 MB download). Speech becomes text on your
  own processor and is never saved.

## Develop

You need Python 3.12 or newer.

    git clone https://github.com/Jayousi7/JMO
    cd JMO
    python -m venv .venv
    .venv/Scripts/python -m pip install -e ".[dev,voice]"    # Linux: .venv/bin/python
    .venv/Scripts/python -m jmo

- Run the tests: `python -m pytest`, or on Ubuntu `bash tools/test_linux.sh`
- Build a standalone app in `dist/JMO`: `python tools/build_app.py`
- Score a chat model: `python tools/score_model.py` (`--app ollama` for Ollama)
- Redraw the sprites: `python tools/make_sprites.py`, and the picture above:
  `python tools/make_gif.py`
- Try things on separate data: `python -m jmo --data <folder>`
- Custom skin: a folder with `skin.json` and its sheet; start with `python -m jmo --skin <folder>`.
  Optional outfits are see-through sheets with the same layout, listed under `outfits`.

Every push is tested on Windows and Linux. To publish a version, raise `version` in
`pyproject.toml` and push a tag such as `v0.1.0`: GitHub then builds the installer and the AppImage,
starts both once, and puts them on the download page.

## License

[MIT](LICENSE). The downloads also contain work by others, listed in
[THIRD-PARTY.txt](packaging/THIRD-PARTY.txt).
