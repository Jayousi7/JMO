import sys
import threading

import pytest

from jmo.services import computer as c
from jmo.services.computer import App, Computer
from jmo.ui.panels.find import FindPage
from jmo.ui.worker import Worker


@pytest.fixture
def pc(monkeypatch, tmp_path):
    for p in ("Documents/Invoices/2026", "Pictures/Holiday photos", "Old invoices",
              "AppData/Invoices", ".hidden/Invoices", "code/node_modules/invoices"):
        (tmp_path / p).mkdir(parents=True)
    (tmp_path / "invoices.txt").write_text("a file, not a folder")
    out = Computer()
    names = ("Blender 5.0", "Calculator", "Visual Studio 2022", "Visual Studio Code", "Word")
    out.apps = lambda: [App(n, f"id.{n}") for n in names]
    out.launched = []
    monkeypatch.setattr(c, "_launch", out.launched.append)
    monkeypatch.setattr(c, "_roots", lambda: [str(tmp_path)])
    return out


def test_opens_the_right_app(pc):
    assert pc.open_app("blender").name == "Blender 5.0"
    assert pc.open_app("studio code").name == "Visual Studio Code"
    assert len(pc.launched) == 2


@pytest.mark.parametrize("name, says", [
    ("visual studio", "Which one"), ("calculater", "Did you mean Calculator"), ("zzz", "can't find"),
    ("", "can't find"), ("cmd /c del *", "can't find")])
def test_unclear_or_unknown_apps_open_nothing(pc, name, says):
    with pytest.raises(LookupError, match=says):
        pc.open_app(name)
    assert not pc.launched


def test_only_listed_apps_start(pc):
    with pytest.raises(LookupError):
        pc.start(App("Evil", "evil.exe"))
    assert not pc.launched


def test_folder_search_skips_files_hidden_and_system_places(pc):
    found = pc.find_folders("invoices")
    assert [f.name for f in found] == ["Invoices", "Old invoices"]
    pc.open_folder(found[0].path)
    assert pc.launched[0][-1] == found[0].path
    stop = threading.Event()
    stop.set()
    assert pc.find_folders("invoices", cancel=stop) == []
    with pytest.raises(ValueError):
        pc.find_folders("  ")


def test_only_found_folders_open(pc, tmp_path):
    for path in (str(tmp_path), "C:\\Windows", "\\\\server\\share", str(tmp_path / "invoices.txt")):
        with pytest.raises(LookupError):
            pc.open_folder(path)
    found = pc.find_folders("holiday")[0]
    (tmp_path / "Pictures/Holiday photos").rmdir()
    with pytest.raises(LookupError, match="any more"):
        pc.open_folder(found.path)
    assert not pc.launched


def test_linux_desktop_entries(monkeypatch, tmp_path):
    apps = tmp_path / "applications"
    apps.mkdir()
    entry = "[Desktop Entry]\nType=Application\nName={}\nExec={}\n{}"
    (apps / "a.desktop").write_text(entry.format("Paint", 'paint --new "my file" %U', ""))
    (apps / "b.desktop").write_text(entry.format("Secret", "x", "NoDisplay=true\n"))
    (apps / "c.desktop").write_text("broken")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "none"))
    launched = []
    monkeypatch.setattr(c, "_linux_apps", c._linux_apps)
    found = [a for a in c._linux_apps() if a.name in ("Paint", "Secret")]
    assert [a.name for a in found] == ["Paint"]
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(c, "_launch", launched.append)
    pc = Computer()
    pc.apps = lambda: found
    pc.start(found[0])
    assert launched == [["paint", "--new", "my file"]]


def test_find_page_lists_and_opens(pc, qtbot):
    worker = Worker()
    page = FindPage(pc, worker)
    qtbot.addWidget(page)
    page.look_for("invoices")
    qtbot.waitUntil(lambda: page.hint.text().startswith("Click"))
    assert page.items.count() == 2
    with qtbot.waitSignal(page.reacted):
        page._open_first()
    assert len(pc.launched) == 1
    page.look_for("nothing like this")
    qtbot.waitUntil(lambda: page.hint.text().startswith("Nothing"))
    worker.close()
