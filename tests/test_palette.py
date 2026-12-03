# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The approved palette in the UI: no hard-coded colours in the modules, the yellow accent
and the seek beam where design-code.md puts them, and errors and warnings shown with a hue,
an icon and a word (never colour alone). Pixels come from QWidget.grab() of widgets that are
never shown, so nothing reaches the desktop."""
import ast
from pathlib import Path
import re

import pytest

from luxacris import design_tokens as T

ROOT = Path(__file__).resolve().parents[1]
HEX = re.compile(r'#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3}(?:[0-9a-fA-F]{2})?)?\b')
OLD_RED = ('#ff0033', '#d60035', '#b8002e', '#ff2856', '#ffb4c2', '#e0b050', '#542323')


@pytest.fixture(scope='module')
def qt():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def literals(path):
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, node.value


def test_ui_modules_take_every_colour_from_the_tokens():
    found = []
    for path in sorted((ROOT / 'luxacris').rglob('*.py')):
        if path.name == 'design_tokens.py':
            continue
        for line, text in literals(path):
            # Shader sources carry '#define', '#version' and similar: HEX takes none of them (its digits end
            # at a word boundary), so a colour of letters only ('#fff', '#abcdef') counts like any other.
            for match in HEX.findall(text):
                found.append((path.relative_to(ROOT).as_posix(), line, match))
            if re.search(r"\bArial\b|color:\s*white\b|background:\s*white\b|\brgba?\(", text):
                found.append((path.relative_to(ROOT).as_posix(), line, text[:50]))
        # QColor(r, g, b[, a]) written out in numbers: a colour outside the tokens too
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if (isinstance(node, ast.Call) and getattr(node.func, 'id', None) == 'QColor' and len(node.args) >= 3
                    and all(isinstance(a, ast.Constant) and isinstance(a.value, int) for a in node.args[:3])):
                found.append((path.relative_to(ROOT).as_posix(), node.lineno, 'QColor(...)'))
    assert not found, found


def test_a_tint_is_written_for_style_sheets_and_painters():
    assert T.rgba(T.TINT, T.TINT_HOVER) == 'rgba(255,255,255,25)' and T.rgb(T.SHADE) == (0, 0, 0)


def test_no_old_red_or_amber_is_left_in_the_ui_or_the_extension():
    modules = [p for p in sorted((ROOT / 'luxacris').rglob('*.py')) if p.name != 'design_tokens.py']
    for path in [*modules, ROOT / 'edge-extension/player-controls.js', ROOT / 'edge-extension/popup.html']:
        text = path.read_text(encoding='utf-8').lower()
        assert not [c for c in OLD_RED if c in text], path


def test_the_style_uses_the_accent_the_beam_and_the_system_font():
    from luxacris.player_ui import ON_STYLE, STYLE
    assert f'QPushButton#primary {{ background: {T.ACCENT}; color: {T.TEXT_ON_ACCENT};' in STYLE
    assert f'stop:0 {T.SEEK_PLAYED_START}, stop:1 {T.SEEK_PLAYED_END}' in STYLE
    assert f'QSlider#seek::groove:horizontal {{ background: {T.SEEK_TRACK}; }}' in STYLE
    assert f'font-family: "{T.FONT_FAMILY}", "{T.FONT_FALLBACK}"' in STYLE
    assert ON_STYLE == f'border-bottom: 3px solid {T.ACCENT};'
    # Orange only in the logo and the seek beam: nowhere else in the style.
    assert STYLE.count(T.ORANGE_500) == 1


def test_both_seek_bars_draw_the_beam(qt):
    source = (ROOT / 'luxacris/app.py').read_text(encoding='utf-8')
    assert 'self.seek.setObjectName("seek")' in source
    assert "p.seek.setObjectName('seek')" in (ROOT / 'luxacris/player_ui.py').read_text(encoding='utf-8')
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QSlider
    from luxacris.player_ui import STYLE
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setObjectName('seek')
    slider.setStyleSheet(STYLE)
    slider.setRange(0, 100)
    slider.setValue(60)
    slider.resize(400, 20)
    image = slider.grab().toImage()
    scale = image.devicePixelRatio()
    y = round(10 * scale)
    start, end = image.pixelColor(round(12 * scale), y), image.pixelColor(round(200 * scale), y)
    # Orange at the start of the played part, turning yellow towards the handle.
    assert start.red() > 240 and 80 < start.green() < 140 and start.blue() < 60, start.name()
    assert end.green() > start.green() + 40, (start.name(), end.name())
    # Where played meets unplayed (by the handle) the beam is yellow: the boundary pair is
    # SEEK_PLAYED_END on SEEK_TRACK (4.85:1), never the orange start (design_tokens).
    edge = image.pixelColor(round(226 * scale), y)
    assert edge.red() > 240 and edge.green() > 190, edge.name()
    assert image.pixelColor(round(380 * scale), y).name() == T.SEEK_TRACK
    # The beam is the seek bar's alone (design-code.md): any other slider fills plainly.
    other = QSlider(Qt.Orientation.Horizontal)
    other.setStyleSheet(STYLE)
    other.setRange(0, 100)
    other.setValue(60)
    other.resize(400, 20)
    image = other.grab().toImage()
    assert image.pixelColor(round(12 * scale), y).name() == T.TEXT_PRIMARY
    assert 'QSlider#seek::sub-page:horizontal {{ background: qlineargradient'.replace('{{', '{') in STYLE


def test_the_switch_is_yellow_with_an_ink_knob_when_on(qt):
    from luxacris.player_ui import Switch
    on, off = Switch(True), Switch(False)
    image = on.grab().toImage()
    s = image.devicePixelRatio()
    assert image.pixelColor(round(8 * s), round(10 * s)).name() == T.ACCENT          # track
    assert image.pixelColor(round(26 * s), round(10 * s)).name() == T.TEXT_ON_ACCENT  # knob, right
    image = off.grab().toImage()
    assert image.pixelColor(round(28 * s), round(10 * s)).name() == T.SWITCH_TRACK_OFF   # track
    assert image.pixelColor(round(10 * s), round(10 * s)).name() == T.SWITCH_KNOB_OFF    # knob, left
    assert T.contrast_ratio(T.SWITCH_TRACK_OFF, T.SURFACE_RAISED) >= 3
    assert T.contrast_ratio(T.SWITCH_KNOB_OFF, T.SWITCH_TRACK_OFF) >= 3


def icon_pixels(image, hue, x0, x1, scale):
    from PySide6.QtGui import QColor
    want = QColor(hue)
    return [(x, y) for x in range(round(x0 * scale), round(x1 * scale)) for y in range(image.height())
            if image.pixelColor(x, y).alpha() and abs(image.pixelColor(x, y).red() - want.red()) < 12
            and abs(image.pixelColor(x, y).green() - want.green()) < 12
            and abs(image.pixelColor(x, y).blue() - want.blue()) < 12]


def test_the_error_banner_has_its_word_icon_and_rose_surface(qt):
    from luxacris.player_ui import MessageLabel, STYLE
    banner = MessageLabel('error')
    banner.setObjectName('error')
    banner.setStyleSheet(STYLE)
    banner.setText('Could not open the video: x')
    assert banner.text() == 'Error: Could not open the video: x' and banner.message() == 'Could not open the video: x'
    banner.setText(banner.text())                                     # never "Error: Error: "
    assert banner.text() == 'Error: Could not open the video: x'
    banner.resize(500, banner.heightForWidth(500))
    image = banner.grab().toImage()
    scale = image.devicePixelRatio()
    assert image.pixelColor(round(300 * scale), 2).name() == T.ERROR_SURFACE
    assert icon_pixels(image, T.ERROR, 10, 34, scale), 'no rose alert icon in the margin'
    assert T.contrast_ratio(T.TEXT_PRIMARY, T.ERROR_SURFACE) >= 4.5
    assert T.contrast_ratio(T.ERROR, T.ERROR_SURFACE) >= 3


def test_a_warning_note_has_its_word_icon_and_violet_text(qt):
    from PySide6.QtWidgets import QWidget, QVBoxLayout
    from luxacris.local_ui import LocalSettingsMenu
    menu = LocalSettingsMenu.__new__(LocalSettingsMenu)
    holder = QWidget()
    menu.rows = QVBoxLayout(holder)
    label = LocalSettingsMenu.note(menu, 'Expansion is off.', 'warning')
    assert menu.rows.indexOf(label) == 0
    assert label.text() == 'Warning: Expansion is off.'
    assert T.WARNING in label.styleSheet()
    label.resize(360, label.heightForWidth(360))
    image = label.grab().toImage()
    scale = image.devicePixelRatio()
    assert icon_pixels(image, T.WARNING, 24, 44, scale), 'no violet alert icon in the icon column'
    plain = LocalSettingsMenu.note(menu, 'Plain note.')
    assert plain.text() == 'Plain note.' and T.TEXT_SECONDARY in plain.styleSheet()
    assert menu.rows.indexOf(plain) == 1                        # a page with no stretch: in order
    assert T.contrast_ratio(T.WARNING, T.SURFACE_RAISED) >= 4.5


def test_an_info_note_has_its_word_icon_and_blue_text(qt):
    from PySide6.QtWidgets import QWidget, QVBoxLayout
    from luxacris.local_ui import LocalSettingsMenu
    menu = LocalSettingsMenu.__new__(LocalSettingsMenu)
    holder = QWidget()
    menu.rows = QVBoxLayout(holder)
    label = LocalSettingsMenu.note(menu, 'Now your display tone-maps, so this has no effect.', 'info')
    assert label.text() == 'Note: Now your display tone-maps, so this has no effect.'
    assert T.INFO in label.styleSheet() and label.message().startswith('Now your display')
    label.resize(360, label.heightForWidth(360))
    image = label.grab().toImage()
    scale = image.devicePixelRatio()
    assert icon_pixels(image, T.INFO, 24, 44, scale), 'no blue information icon in the icon column'
    assert not icon_pixels(image, T.WARNING, 0, 360, scale)
    assert T.contrast_ratio(T.INFO, T.SURFACE_RAISED) >= 4.5


# Each note in the settings menus, and its kind (docs/dev/names.md, "Note or Warning").
NOTE_KINDS = [('display_menu.py', "note(SDR_OUTPUT_NOTE, 'info')"),            # SDR output: no effect now
              ('display_menu.py', "note(UNKNOWN_NOTE, 'info')"),               # HDR state not known yet
              ('display_menu.py', "note(text, 'info' if used is False else None)"),   # display tone-maps
              ('display_menu.py', "f'Choose {INVERSE_NAMES} under Tone curve.', 'warning')"),
              ('display_menu.py', "note(build_notice(p), 'warning')")]     # an mpv without the player's patches


def test_each_note_has_the_kind_the_plan_lists():
    for name, call in NOTE_KINDS:
        assert call in (ROOT / 'luxacris' / name).read_text(encoding='utf-8'), (name, call)


def test_the_guides_missing_files_line_is_a_warning(qt):
    from luxacris import extension_setup
    assert f'QPushButton#primary {{ background: {T.ACCENT}; color: {T.TEXT_ON_ACCENT};' in extension_setup.GUIDE_STYLE
    assert f'border-bottom: 3px solid {T.ACCENT}' in extension_setup.GUIDE_STYLE
    source = (ROOT / 'luxacris/extension_setup.py').read_text(encoding='utf-8')
    assert "self.missing = MessageLabel('warning'," in source


def test_the_extension_overlay_follows_design_code_section_7():
    js = (ROOT / 'edge-extension/player-controls.js').read_text(encoding='utf-8')
    assert '.luxacris-toggle[aria-checked=true] .luxacris-switch-track{background:#ffd60a}' in js
    assert '.luxacris-toggle-row[aria-checked=true] .luxacris-switch-track{background:#ffd60a}' in js
    assert '.luxacris-switch-thumb{background:#0f0f10' in js
    assert 'background:linear-gradient(90deg,#ff6b1a,#ffd60a)' in js       # the attached timeline's beam
    assert f'background:{T.EXT_MENU_SURFACE}' in js
    # YouTube's own red stays YouTube's: the caption underline imitates its button.
    assert 'background:#f00!important' in js
    assert (T.EXT_SWITCH_ON, T.EXT_SWITCH_KNOB_ON) == ('#ffd60a', '#0f0f10')
