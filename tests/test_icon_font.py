# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The player's icons load one font, Material Design Icons 6, into the application only: nothing is
copied into the user's fonts folder, added to the Windows session or named in the registry, at a
start of either player too, and no WINDIR is needed (luxacris/icons.py). Qt Virtual Keyboard, left out of the build, is never
loaded by the player."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def qapp():
    """The QApplication as these tests found it: they set no style, style sheet or font, and the
    teardown puts back any that changed, so the tests after them (the clocks' tabular figures in
    test_player_layout) see the same application whatever the order."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    style, sheet, font = app.style().name(), app.styleSheet(), app.font()
    yield app
    if app.style().name() != style:
        app.setStyle(style)
    if app.styleSheet() != sheet:
        app.setStyleSheet(sheet)
    if app.font() != font:
        app.setFont(font)


@pytest.fixture
def fresh_icons(monkeypatch, tmp_path):
    """luxacris.icons with no font loaded yet, an empty LOCALAPPDATA, no WINDIR, and QtAwesome's install
    step, its own all-fonts singleton and every registry write turned into failures."""
    if os.name != 'nt':
        pytest.skip('the registry guard is Windows only')
    import winreg
    from qtawesome import iconic_font
    import qtawesome
    from luxacris import icons

    def refused(*args, **kwargs):
        raise AssertionError('QtAwesome tried to install fonts or write the registry')

    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'localappdata'))
    monkeypatch.delenv('WINDIR', raising=False)
    monkeypatch.setattr(iconic_font.IconicFont, '_install_fonts', refused)
    monkeypatch.setattr(iconic_font.IconicFont, '_get_fonts_directory', refused)
    monkeypatch.setattr(qtawesome, '_instance', refused)
    monkeypatch.setattr(winreg, 'SetValueEx', refused)
    monkeypatch.setattr(icons, '_font', None)
    return icons


@pytest.fixture
def font_installs(monkeypatch, tmp_path):
    """Every way QtAwesome installs a font, redirected and recorded rather than refused, so a start that
    tries shows it: LOCALAPPDATA (the per-user font folder under it) in tmp_path, its GDI calls (a font
    added to the session) recorded and failed, and any opening of a Fonts registry key recorded and
    refused. Nothing reaches the real registry or the user's font folder. -> (font folder, record)."""
    import winreg
    import qtawesome
    from qtawesome import iconic_font
    from luxacris import icons
    tried = []

    class Gdi:
        def AddFontResourceW(self, path):
            tried.append(('AddFontResourceW', path))
            return 0                                          # failed: QtAwesome stops before the registry

        def GetFontResourceInfoW(self, *args):
            tried.append(('GetFontResourceInfoW', args[0]))
            return 0

    def guard(name):
        real = getattr(winreg, name)

        def opened(key, sub_key, *args, **kwargs):
            if 'currentversion\\fonts' in str(sub_key).lower():
                tried.append((name, sub_key))
                raise OSError('a Fonts key: refused by the test')
            return real(key, sub_key, *args, **kwargs)
        return opened

    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'localappdata'))
    monkeypatch.setattr(iconic_font, 'gdi32', Gdi())
    for name in ('OpenKey', 'OpenKeyEx', 'CreateKey', 'CreateKeyEx'):
        monkeypatch.setattr(winreg, name, guard(name))
    monkeypatch.setitem(qtawesome._resource, 'iconic', None)    # QtAwesome's own fonts not loaded yet
    monkeypatch.setattr(icons, '_font', None)
    return tmp_path / 'localappdata' / 'Microsoft' / 'Windows' / 'Fonts', tried


@pytest.mark.skipif(os.name != 'nt', reason='QtAwesome installs fonts only on Windows')
@pytest.mark.parametrize('player', ['browser', 'local'])
def test_a_player_start_installs_no_font(qapp, font_installs, monkeypatch, tmp_path, player):
    """Both players' windows, made and drawn (off-screen, never shown) as at a start, copy no font into
    the user's font folder, add none to the session and open no Fonts registry key; the start's icons
    come from Material Design Icons 6 loaded into the application."""
    from PySide6.QtCore import QSettings
    from luxacris import icons
    from luxacris.backend import MpvBackend
    folder, tried = font_installs
    monkeypatch.setattr(MpvBackend, 'start', lambda *args, **kwargs: None)
    settings = QSettings(str(tmp_path / f'{player}.ini'), QSettings.Format.IniFormat)
    if player == 'local':
        from luxacris import local_app
        window = local_app.LocalPlayerWindow(settings=settings, library=local_app.Library(tmp_path / 'library.json'))
    else:
        from luxacris.app import PlayerWindow
        window = PlayerWindow(settings=settings)
    try:
        assert not window.grab().isNull()
        qapp.processEvents()
        assert not folder.exists(), sorted(path.name for path in folder.iterdir())
        assert tried == []
        assert icons._font is not None and set(icons._font.fontids) == {'mdi6'}
    finally:
        window.close()


def test_icons_load_only_mdi6_into_the_application(qapp, fresh_icons, tmp_path):
    from PySide6.QtGui import QColor, QFontDatabase
    icon = fresh_icons.icon('mdi6.alert-octagon', color='#ff0000', color_active='#ff0000')
    image = icon.pixmap(32, 32).toImage()
    assert any(image.pixelColor(x, y).alpha() and image.pixelColor(x, y) == QColor('#ff0000')
               for x in range(32) for y in range(32)), 'no glyph drawn'
    font = fresh_icons.iconic_font()
    assert set(font.fontids) == {'mdi6'} and set(font.charmap) == {'mdi6'}
    assert 'Material Design Icons' in QFontDatabase.applicationFontFamilies(font.fontids['mdi6'])
    assert not (tmp_path / 'localappdata').exists()
    # Only Material Design Icons 6: another QtAwesome prefix is not available.
    with pytest.raises(Exception, match='Invalid font prefix'):
        fresh_icons.icon('fa5s.music')
    # The font is loaded once and kept.
    assert fresh_icons.iconic_font() is font


def test_qtawesomes_system_fonts_switch_does_not_stop_the_icons(qapp, fresh_icons, monkeypatch, tmp_path):
    """With QtAwesome's QTA_FORCE_SYSTEM_FONTS_LOAD set, QtAwesome skips the load into the application
    and reads the font from Windows' font folder, where it is not: the player builds its font without
    the switch, and leaves it set for the rest of the process."""
    monkeypatch.setenv('QTA_FORCE_SYSTEM_FONTS_LOAD', '1')
    monkeypatch.setenv('WINDIR', str(tmp_path / 'windows'))            # no Fonts folder holds the font
    assert not fresh_icons.icon('mdi6.play', color='#ff0000').pixmap(32, 32).isNull()
    assert set(fresh_icons._font.fontids) == {'mdi6'}
    assert os.environ.get('QTA_FORCE_SYSTEM_FONTS_LOAD') == '1'


def test_icons_before_a_qapplication_load_the_font_later(qapp, fresh_icons, monkeypatch):
    """IconicFont loads nothing without a QApplication; luxacris.icons makes it again once one exists."""
    from PySide6.QtWidgets import QApplication
    with monkeypatch.context() as patch:
        patch.setattr(QApplication, 'instance', staticmethod(lambda: None))
        empty = fresh_icons.iconic_font()
    assert empty.fontids == {}
    font = fresh_icons.iconic_font()
    assert font is not empty and set(font.fontids) == {'mdi6'}


def test_the_player_draws_icons_only_through_luxacris_icons():
    """No player module calls QtAwesome's own icon(), which would load (and install) all its fonts."""
    users = []
    for path in sorted((ROOT / 'luxacris').rglob('*.py')):
        if path.name == 'icons.py':
            continue
        if re.search(r'\bqtawesome\b|\bqta\.', path.read_text(encoding='utf-8')):
            users.append(path.relative_to(ROOT).as_posix())
    assert users == []
    brand = (ROOT / 'docs/brand/tools/build_brand.py').read_text(encoding='utf-8')
    assert 'qta.' not in brand and 'from luxacris import icons' in brand


@pytest.mark.skipif(os.name != 'nt', reason='Windows modules')
def test_the_player_never_loads_qt_virtual_keyboard():
    """The player sets no input method, so Qt on Windows keeps its own input context and never loads
    Qt Virtual Keyboard's plugin (left out of the build, GPL-3.0-only), nor Qt Quick or Qml. The modules
    are read in a process of its own: the test process holds whatever earlier tests loaded."""
    for path in sorted((ROOT / 'luxacris').rglob('*.py')) + [ROOT / 'scripts/frozen_entry.py']:
        text = path.read_text(encoding='utf-8')
        assert not re.search(r'QT_IM_MODULE|virtualkeyboard|QtQuick|QtQml', text, re.I), path.name
    if os.environ.get('QT_IM_MODULE'):
        pytest.skip(f'this session asks Qt for the input method {os.environ["QT_IM_MODULE"]!r}')
    dlls = ('Qt6Gui.dll', 'Qt6VirtualKeyboard.dll', 'qtvirtualkeyboardplugin.dll', 'Qt6Quick.dll', 'Qt6Qml.dll')
    probe = '\n'.join([
        'import ctypes, json',
        'from PySide6.QtGui import QGuiApplication',
        'from PySide6.QtWidgets import QApplication, QLineEdit',
        'app = QApplication([])',
        'edit = QLineEdit()',
        'edit.setFocus()',
        'QGuiApplication.inputMethod().reset()     # the input context exists and is asked',
        'kernel32 = ctypes.WinDLL("kernel32")',
        'kernel32.GetModuleHandleW.restype = ctypes.c_void_p',
        'kernel32.GetModuleHandleW.argtypes = (ctypes.c_wchar_p,)',
        f'print(json.dumps({{dll: bool(kernel32.GetModuleHandleW(dll)) for dll in {dlls!r}}}))'])
    done = subprocess.run([sys.executable, '-c', probe], capture_output=True, text=True, timeout=120, cwd=ROOT,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    assert done.returncode == 0, done.stderr
    loaded = json.loads(done.stdout.splitlines()[-1])
    assert loaded.pop('Qt6Gui.dll')
    assert not [dll for dll, there in loaded.items() if there], loaded
