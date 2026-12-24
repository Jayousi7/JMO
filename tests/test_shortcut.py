import sys
from io import BytesIO

import pytest
from PIL import Image

from jmo.platform import shortcut, winlink
from jmo.platform.shortcut import MARK, SIZES, Shortcuts, ico
from jmo.ui.sprites import Skin

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="needs the Windows shell")
SYSTEMS = [pytest.param(True, marks=windows_only), False]


@pytest.fixture(params=SYSTEMS, ids=["windows", "linux"])
def made(request, monkeypatch, tmp_path, qapp):
    monkeypatch.setattr(shortcut, "WINDOWS", request.param)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    home = tmp_path / "Мои файлы $5 100% 机器人"
    app = home / "JMO app" / "JMO.exe"
    app.parent.mkdir(parents=True)
    app.write_text("")
    end = "lnk" if request.param else "desktop"
    places = {"Start menu": home / "Start Menu" / f"JMO.{end}", "Desktop": home / f"JMO.{end}"}
    out = Shortcuts(home / "data", places, lambda: [str(out.app)])
    out.app = app
    return out


def test_add_and_remove(made):
    assert not any(made.made(p) for p in made.places) and not made.icons.exists()
    made.add("Start menu", Skin())
    assert made.made("Start menu") and not made.places["Desktop"].exists()
    link = made._read("Start menu")
    assert (link.target, link.folder) == (str(made.app), str(made.app.parent))
    assert Image.open(link.icon).size == (256, 256)
    made.remove("Start menu")
    made.remove("Start menu")
    assert not made.places["Start menu"].exists()


def test_the_icon_follows_the_look(made):
    made.refresh(Skin())
    assert not made.places["Desktop"].exists()  # nothing appears without asking
    made.add("Desktop", Skin())
    before = made._read("Desktop")
    made.refresh(Skin().variant("Sprout", {"body": "#4a5296"}))
    after = made._read("Desktop")
    assert after.icon != before.icon and after.target == before.target
    image = Image.open(after.icon).convert("RGBA")
    assert (0x4A, 0x52, 0x96, 255) in {c for _, c in image.getcolors(70000)}


def test_a_moved_app_is_mended_but_another_copy_is_left_alone(made):
    made.add("Desktop", Skin())
    old, new = made.app, made.app.parent.parent / "Новое место" / "JMO.exe"
    new.parent.mkdir()
    new.write_text("")
    made.app = new
    made.refresh(Skin())
    assert made._read("Desktop").target == str(old)
    old.unlink()
    made.refresh(Skin())
    assert made._read("Desktop").target == str(new)


def test_someone_elses_shortcut_is_never_touched(made):
    path = made.places["Desktop"]
    path.write_bytes(b"[Desktop Entry]\nName=JMO\nExec=other\n")
    before = path.read_bytes()
    with pytest.raises(OSError):
        made.add("Desktop", Skin())
    made.remove("Desktop")
    made.refresh(Skin())
    assert not made.made("Desktop") and path.read_bytes() == before


def test_icon_file_has_every_size(qapp):
    data = ico(Skin())
    for side in SIZES:
        image = Image.open(BytesIO(data))
        image.size = (side, side)
        image.load()
        assert image.size == (side, side)
        pixels = image.convert("RGBA")
        assert pixels.getpixel((0, 0))[3] == 0
        assert pixels.getpixel((side * 20 // 48, side * 25 // 48))[3] == 255


@pytest.mark.parametrize("windows", SYSTEMS)
def test_from_source_it_starts_the_module_in_its_folder(monkeypatch, tmp_path, qapp, windows):
    monkeypatch.setattr(shortcut, "WINDOWS", windows)
    path = tmp_path / "JMO.lnk"
    links = Shortcuts(tmp_path, {"Desktop": path}, lambda: [sys.executable, "-m", "jmo"])
    links.add("Desktop", Skin())
    link = links._read("Desktop")
    assert link.target == sys.executable
    assert (tmp_path / link.folder / "jmo" / "app.py").exists()
    if windows:
        assert link.arguments == "-m jmo"
    else:
        assert '"-m" "jmo"' in path.read_text(encoding="utf-8")


def test_linux_entry_escapes_odd_paths(tmp_path):
    path = tmp_path / "jmo.desktop"
    link = winlink.Link('/a "b"/$x\\n', "", "/a\\n b", "/i.png", MARK)
    shortcut.write_entry(path, link, [link.target])
    assert shortcut.read_entry(path) == link
    # The file format eats one level of backslashes, the quoting rules another.
    assert 'Exec="/a \\\\"b\\\\"/\\\\$x\\\\\\\\n"' in path.read_text(encoding="utf-8")
