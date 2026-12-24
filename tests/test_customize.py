from PySide6.QtGui import QColor

from jmo.settings import Settings
from jmo.ui import theme
from jmo.ui.customize import THEMES, CustomizeDialog
from jmo.ui.sprites import Skin
from jmo.ui.theme import style_sheet


def body(skin):
    return skin.animation("idle").frames[0].pixelColor(20, 25).name()


def test_colors_and_styles_change_the_sprites(qapp):
    plain = Skin()
    assert body(plain) == plain.palette["body"][0]
    assert body(plain.variant("Joystick", {"body": "#4a5296"})) == "#4a5296"
    sheets = [plain.variant(s, {}).animation("idle").frames[0] for s in plain.styles]
    assert len(sheets) == 3 and sheets[0] != sheets[1] != sheets[2]
    assert plain.variant("gone", {}).style == "Joystick"


def test_setup_saves_choices(qtbot, tmp_path):
    settings = Settings()
    assert settings.name == ""
    dialog = CustomizeDialog(Skin(), settings, first_run=True)
    qtbot.addWidget(dialog)
    dialog.name.setText("  Captain   Toast ")
    dialog.style_box.setCurrentText("Sprout")
    dialog.theme_box.setCurrentText("Moss")
    dialog.theme_box.activated.emit(dialog.theme_box.currentIndex())
    dialog.accept()
    path = tmp_path / "s.json"
    settings.save(path)
    saved = Settings.load(path)
    assert (saved.name, saved.style, saved.colors) == ("Captain Toast", "Sprout", THEMES["Moss"])
    assert saved.setup_done and body(dialog.skin) == THEMES["Moss"]["body"]


def test_cancel_changes_nothing(qtbot):
    settings = Settings()
    dialog = CustomizeDialog(Skin(), settings, first_run=True)
    qtbot.addWidget(dialog)
    dialog.name.setText("Nope")
    dialog.colors["body"] = "#112233"
    dialog.reject()
    assert settings == Settings()


def test_damaged_colors_are_dropped(tmp_path):
    path = tmp_path / "s.json"
    path.write_text('{"colors": {"body": "red;", "trim": "#112233"}, "name": 5}')
    s = Settings.load(path)
    assert s.colors == {"trim": "#112233"} and s.name == ""
    assert QColor(s.colors["trim"]).isValid()


def test_icon_has_a_picture_at_every_size(qapp):
    for side in (16, 24, 32, 48, 96):
        image = Skin().icon().pixmap(side, side).toImage()
        colors = {image.pixelColor(x, y).name() for x in range(0, image.width(), 2)
                  for y in range(0, image.height(), 2) if image.pixelColor(x, y).alpha() > 200}
        assert image.width() == side and len(colors) > 3


def test_icons_and_accents_follow_the_theme(qapp):
    seen = set()
    for colors in THEMES.values():
        skin = Skin(colors=colors)
        image = skin.icon().pixmap(48, 48).toImage()
        assert image.pixelColor(20, 25).name() == colors.get("body", skin.palette["body"][0])
        sheet = style_sheet(skin)
        assert "ACCENT" not in sheet and "GLOW" not in sheet
        seen.add(sheet)
    assert len(seen) == len(THEMES)
    assert "background: #f5b32e" in style_sheet(Skin())


def test_dark_theme_is_readable_everywhere(qapp):
    def contrast(a, b):
        def light(c):
            parts = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
                     for v in QColor(c).getRgbF()[:3]]
            return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2] + 0.05
        return max(light(a), light(b)) / min(light(a), light(b))

    try:
        sheets = {}
        for mode in ("light", "dark"):
            theme.set_mode(mode)
            sheets[mode] = style_sheet(Skin())
            for back in ("#fffaf0", "white", "#efe3d6"):
                assert contrast(theme.shade("#38203f"), theme.shade(back)) > 7
            assert contrast(theme.shade("#7a6580"), theme.shade("#fffaf0")) > 4.5
            assert contrast(theme.shade("#b3261e"), theme.shade("white")) > 4.5
            for colors in THEMES.values():
                assert contrast("#2a1830", theme.accent(Skin(colors=colors))) > 4.5
        assert "#fffaf0" in sheets["light"] and "#fffaf0" not in sheets["dark"]
        assert "down_dark.png" in sheets["dark"]
        tab = sheets["dark"].split("QPushButton#nav:checked {")[1].split("}")[0]
        assert contrast(tab.split(" color: ")[1][:7], tab.split("background: ")[1][:7]) > 4.5
    finally:
        theme.set_mode("system")
