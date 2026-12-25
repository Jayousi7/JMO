"""Package JMO as a standalone app folder, for the system this runs on.

    python tools/build_app.py [output folder]     # default: dist, giving dist/JMO
"""

import shutil
import sys
from importlib.util import find_spec
from pathlib import Path

import PyInstaller.__main__
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SRC, BUILD = ROOT / "src/jmo", ROOT / "build"
UNUSED = ("PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtPdf", "PySide6.QtWebEngineCore",
          "PIL", "pytest", "tkinter")


def swap_in(new: Path, target: Path) -> None:
    """Replace target only once new is complete. A copy that is in use stays whole."""
    old = BUILD / "old"
    shutil.rmtree(old, ignore_errors=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        try:
            target.rename(old)
        except OSError:
            sys.exit(f"{target} is in use, so it was left alone. The new app is in {new}")
    new.rename(target)
    shutil.rmtree(old, ignore_errors=True)


def main():
    out = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "dist"
    BUILD.mkdir(exist_ok=True)
    sheet = Image.open(SRC / "skins/robot/joystick.png")
    icon = sheet.crop((0, 0, 48, 48)).resize((240, 240), Image.Resampling.NEAREST)
    canvas = Image.new("RGBA", (256, 256))
    canvas.paste(icon, (8, 8))
    canvas.save(BUILD / "jmo.png")  # for packaging/make_appimage.sh
    canvas.save(BUILD / "jmo.ico", sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
    launcher = BUILD / "launch_jmo.py"
    launcher.write_text("from jmo.app import main\n\nraise SystemExit(main())\n")
    args = [str(launcher), "--name=JMO", "--windowed", "--noconfirm", "--log-level=WARN",
            f"--paths={ROOT / 'src'}", f"--specpath={BUILD}", f"--workpath={BUILD / 'work'}",
            f"--distpath={BUILD / 'new'}"]
    args += [f"--add-data={SRC / d}:jmo/{d}" for d in ("skins", "ui/icons")]
    args += [f"--exclude-module={m}" for m in UNUSED]
    if find_spec("pywhispercpp"):  # the optional voice extra
        args.append("--copy-metadata=pywhispercpp")
    if sys.platform == "win32":
        args.append(f"--icon={BUILD / 'jmo.ico'}")
    PyInstaller.__main__.run(args)
    for file in ("LICENSE", "packaging/THIRD-PARTY.txt"):
        shutil.copy(ROOT / file, BUILD / "new/JMO")
    swap_in(BUILD / "new/JMO", out / "JMO")
    print(f"Built {out / 'JMO'}")


if __name__ == "__main__":
    main()
