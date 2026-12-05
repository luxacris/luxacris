# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The players' taskbar identity, their icons and luxacris-core.exe's resources.

Routine tests never reach the shell: conftest's RecordedShell stands in for
app_identity.SHELL, so no test sets an AppUserModelID or a relaunch command, and nothing
here pins, unpins or touches the user's taskbar. LUXACRIS_SHELL_TESTS=1 adds one round trip of
the real window properties on an off-screen window under a throw-away ID.
"""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tomllib
import types
import uuid

import pytest

from luxacris import app_identity, brand

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
try:
    import app_icon
    import build_installer as bi
    import build_native_host
    import exe_resources
finally:
    sys.path.remove(str(ROOT / 'scripts'))
WINDOWS = pytest.mark.skipif(os.name != 'nt', reason='Windows resources')
SHELL = pytest.mark.skipif(os.environ.get('LUXACRIS_SHELL_TESTS') != '1',
                           reason='real window properties (LUXACRIS_SHELL_TESTS=1)')
BUNDLE = ROOT / 'dist/bundle/LuxAcris'
ALL_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def qt():
    return qapp()


def project_version():
    with open(ROOT / 'pyproject.toml', 'rb') as file:
        return tomllib.load(file)['project']['version']


def ico_images(data):
    """[(directory size, PNG bytes)] of an ICO file."""
    reserved, kind, count = struct.unpack_from('<HHH', data)
    assert (reserved, kind) == (0, 1)
    images = []
    for index in range(count):
        width, height, _, _, _, _, size, offset = struct.unpack_from('<BBBBHHII', data, 6 + 16 * index)
        assert width == height
        images.append((width or 256, data[offset:offset + size]))
    return images


# ---------------------------------------------------------------- IDs and properties

def test_each_player_has_its_own_internal_app_id():
    from luxacris import local_app
    assert app_identity.PLAYER_APP_ID == 'LuxAcris.BrowserPlayer' and app_identity.LOCAL_APP_ID == 'LuxAcris.LocalPlayer'
    assert local_app.APP_ID == app_identity.LOCAL_APP_ID
    # The jump list's ID is the local player's (conftest swaps in a throw-away one for tests).
    assert 'APP_ID = app_identity.LOCAL_APP_ID' in (ROOT / 'luxacris/local_shell.py').read_text(encoding='utf-8')
    # One source each: the installer's shortcuts carry the same IDs ([Icons], from its defines).
    iss = (ROOT / 'installer/luxacris.iss').read_text(encoding='utf-8')
    assert f'#define BrowserAppId "{app_identity.PLAYER_APP_ID}"' in iss
    assert f'#define LocalAppId "{app_identity.LOCAL_APP_ID}"' in iss
    icons = iss[iss.index('\n[Icons]'):iss.index('\n[Registry]')]
    assert icons.count('AppUserModelID: "{#BrowserAppId}"') == 2 and icons.count('AppUserModelID: "{#LocalAppId}"') == 2
    assert 'AppUserModelID: "' not in icons.replace('AppUserModelID: "{#', '')


def test_the_process_id_goes_through_the_shell(monkeypatch):
    shell = app_identity.SHELL
    assert app_identity.set_process_app_id('LuxAcris.BrowserPlayer') is (os.name == 'nt')
    assert shell.calls == ([('process', 'LuxAcris.BrowserPlayer')] if os.name == 'nt' else [])

    class Refused:
        def set_process_app_id(self, app_id):
            raise OSError('refused')
    monkeypatch.setattr(app_identity, 'SHELL', Refused())
    assert app_identity.set_process_app_id('LuxAcris.BrowserPlayer') is False       # logged, the player still starts


def test_the_youtube_player_sets_its_id_before_any_window(qt, monkeypatch):
    from luxacris import app, component_updates, mpv_updates, shader_names, browser_bridge
    calls = []
    monkeypatch.setattr(shader_names, 'install', lambda: None)
    monkeypatch.setattr(component_updates, 'start_optional_update', lambda **kwargs: None)
    monkeypatch.setattr(mpv_updates, 'start_optional_update', lambda **kwargs: None)
    monkeypatch.setattr(app_identity, 'set_process_app_id', lambda app_id: calls.append(('process', app_id)))
    monkeypatch.setattr(app_identity, 'attach', lambda window, app_id, local: calls.append(('window', app_id, local)))

    class App:
        def __init__(self, argv):
            calls.append('QApplication')
        setStyle = setStyleSheet = setWindowIcon = lambda self, *_: None

        def exec(self):
            return 0

    class Window:
        LOG_NAME = app.PlayerWindow.LOG_NAME

        def __init__(self, source):
            calls.append('PlayerWindow')
            self.status = types.SimpleNamespace(setText=lambda text: None)
            self.source, self.loading = '', False

        def enable_rca_warmup(self):
            calls.append('warm-up')

        def enable_preparation(self):
            calls.append('preparation')

        def show(self):
            calls.append('show')

    class Bridge:
        listening = True

        def __init__(self, window):
            pass
    monkeypatch.setattr(app, 'QApplication', App)
    monkeypatch.setattr(app, 'PlayerWindow', Window)
    monkeypatch.setattr(browser_bridge, 'BrowserBridge', Bridge)
    monkeypatch.setattr(sys, 'argv', ['luxacris', 'https://example.invalid/v'])
    with pytest.raises(SystemExit):
        app.main()
    assert calls == [('process', 'LuxAcris.BrowserPlayer'), 'QApplication', 'PlayerWindow',
                     ('window', 'LuxAcris.BrowserPlayer', False), 'warm-up', 'preparation', 'show']


@pytest.mark.parametrize('held, kind', [('own', 'info'), ('other', 'warning'), ('unknown', 'warning')])
def test_the_youtube_player_shows_why_the_browser_cannot_reach_it(qt, monkeypatch, held, kind):
    """A connection held elsewhere: the window shows the bridge's refusal on its message line (the
    status line sits in the hidden legacy layout), a Note when another window of the player has it
    (a normal state), else a Warning."""
    from luxacris import app, component_updates, mpv_updates, shader_names, browser_bridge, release_check
    warnings, statuses = [], []
    monkeypatch.setattr(shader_names, 'install', lambda: None)
    monkeypatch.setattr(component_updates, 'start_optional_update', lambda **kwargs: None)
    monkeypatch.setattr(mpv_updates, 'start_optional_update', lambda **kwargs: None)
    monkeypatch.setattr(release_check, 'start', lambda window: None)
    monkeypatch.setattr(app_identity, 'set_process_app_id', lambda app_id: None)
    monkeypatch.setattr(app_identity, 'attach', lambda window, app_id, local: None)

    class App:
        def __init__(self, argv):
            pass
        setStyle = setStyleSheet = setWindowIcon = lambda self, *_: None

        def exec(self):
            return 0

    class Window:
        LOG_NAME = app.PlayerWindow.LOG_NAME

        def __init__(self, source):
            self.status = types.SimpleNamespace(setText=statuses.append)
            self.message_banner = types.SimpleNamespace(
                show_message=lambda text, kind: warnings.append((kind, text)))
            self.source, self.loading = '', False
        enable_rca_warmup = enable_preparation = show = lambda self: None

    class Bridge:
        listening = False
        refusal = browser_bridge.BRIDGE_HELD_BY[held]

        def __init__(self, window):
            pass
    monkeypatch.setattr(app, 'QApplication', App)
    monkeypatch.setattr(app, 'PlayerWindow', Window)
    monkeypatch.setattr(browser_bridge, 'BrowserBridge', Bridge)
    monkeypatch.setattr(sys, 'argv', ['luxacris', 'https://example.invalid/v'])
    with pytest.raises(SystemExit):
        app.main()
    assert warnings == [(kind, browser_bridge.BRIDGE_HELD_BY[held])]
    assert statuses == []


def test_browser_setup_shows_under_the_players_button(qt, monkeypatch):
    from luxacris import extension_setup
    calls = []
    monkeypatch.setattr(app_identity, 'set_process_app_id', lambda app_id: calls.append(('process', app_id)))

    class App:
        def __init__(self, argv):
            calls.append('QApplication')
        setStyle = setWindowIcon = lambda self, *_: None

        def exec(self):
            return 0
    monkeypatch.setattr(extension_setup, 'QApplication', App)
    monkeypatch.setattr(extension_setup, 'ExtensionSetup', lambda: types.SimpleNamespace(show=lambda: None))
    assert extension_setup.main() == 0
    assert calls == [('process', 'LuxAcris.BrowserPlayer'), 'QApplication']


def test_a_run_from_source_relaunches_this_checkouts_player(monkeypatch):
    monkeypatch.delattr(sys, 'frozen', raising=False)
    local = app_identity.relaunch(local=True)
    windowed = Path(sys.executable).with_name('pythonw.exe')
    python = windowed if windowed.is_file() else Path(sys.executable)
    launcher = ROOT / 'scripts' / 'run_from_source.py'
    assert app_identity.SOURCE_LAUNCHER == launcher and launcher.is_file()
    assert local == {app_identity.PKEY_RELAUNCH_COMMAND: subprocess.list2cmdline([str(python), str(launcher), '--local']),
                     app_identity.PKEY_RELAUNCH_NAME: 'Lux Acris',
                     app_identity.PKEY_RELAUNCH_ICON: f'{ROOT / "luxacris/assets/breakout.ico"},0'}
    player = app_identity.relaunch(local=False)
    assert player[app_identity.PKEY_RELAUNCH_COMMAND] == subprocess.list2cmdline([str(python), str(launcher)])
    assert player[app_identity.PKEY_RELAUNCH_NAME] == brand.PLAYER_NAME == 'Lux Acris for the browser'
    # Never python.exe alone: a pinned button would start an empty interpreter.
    assert 'run_from_source.py' in player[app_identity.PKEY_RELAUNCH_COMMAND]
    assert app_identity.ICON.is_file()


def test_without_pythonw_the_fallback_is_logged(monkeypatch, tmp_path, caplog):
    monkeypatch.delattr(sys, 'frozen', raising=False)
    python = tmp_path / 'python.exe'
    python.write_bytes(b'')
    monkeypatch.setattr(sys, 'executable', str(python))
    with caplog.at_level('WARNING', logger='luxacris.app_identity'):
        command = app_identity.relaunch(local=True)[app_identity.PKEY_RELAUNCH_COMMAND]
    assert command.startswith(str(python)) and 'console window' in caplog.text


def test_a_comma_in_the_checkout_path_stays_in_the_icon_path(monkeypatch, tmp_path):
    monkeypatch.delattr(sys, 'frozen', raising=False)
    icon = tmp_path / 'a,b' / 'breakout.ico'
    monkeypatch.setattr(app_identity, 'ICON', icon)
    location = app_identity.relaunch(local=False)[app_identity.PKEY_RELAUNCH_ICON]
    # The shell splits at the last comma (PathParseIconLocation): path, then index 0.
    assert location.rsplit(',', 1) == [str(icon), '0']


def test_the_frozen_build_keeps_its_shortcut_identity(monkeypatch):
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    assert app_identity.relaunch(local=True) is None
    assert app_identity.attach(object(), app_identity.LOCAL_APP_ID, local=True) is None
    assert app_identity.SHELL.calls == []


def test_the_id_is_set_last_and_cleared_first():
    keys = app_identity
    properties = app_identity.relaunch(local=True)
    values = app_identity.window_values('LuxAcris.LocalPlayer', properties)
    assert [key for key, _ in values] == [keys.PKEY_RELAUNCH_COMMAND, keys.PKEY_RELAUNCH_NAME,
                                          keys.PKEY_RELAUNCH_ICON, keys.PKEY_ID]
    assert values[-1] == (keys.PKEY_ID, 'LuxAcris.LocalPlayer')
    assert app_identity.clear_values(properties) == [(keys.PKEY_ID, None), (keys.PKEY_RELAUNCH_ICON, None),
                                                     (keys.PKEY_RELAUNCH_NAME, None),
                                                     (keys.PKEY_RELAUNCH_COMMAND, None)]
    # System.AppUserModel.RelaunchCommand / RelaunchIconResource / RelaunchDisplayNameResource / ID.
    assert {key[1] for key, _ in values} == {2, 3, 4, 5}
    assert {key[0] for key, _ in values} == {'9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3'}


def shown_with_identity(monkeypatch):
    """(widget, hwnd, set values, clear values): an off-screen window given the browser
    player's identity, shown once."""
    from conftest import background_window
    from PySide6.QtWidgets import QApplication, QWidget
    monkeypatch.delattr(sys, 'frozen', raising=False)
    qapp()
    widget = QWidget()
    background_window(widget)
    identity = app_identity.attach(widget, app_identity.PLAYER_APP_ID, local=False)
    assert identity is not None and identity.parent() is None and widget._taskbar_identity is identity
    widget.show()
    QApplication.processEvents()
    properties = app_identity.relaunch(local=False)
    return (widget, int(widget.winId()), app_identity.window_values(app_identity.PLAYER_APP_ID, properties),
            app_identity.clear_values(properties))


@WINDOWS
def test_deleting_the_window_later_clears_its_identity(monkeypatch):
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    widget, hwnd, values, cleared = shown_with_identity(monkeypatch)
    widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QApplication.processEvents()
    assert app_identity.SHELL.calls == [('window', hwnd, values), ('window', hwnd, cleared)]


@WINDOWS
def test_deleting_the_window_at_once_clears_its_identity(monkeypatch):
    import shiboken6
    widget, hwnd, values, cleared = shown_with_identity(monkeypatch)
    shiboken6.delete(widget)
    assert app_identity.SHELL.calls == [('window', hwnd, values), ('window', hwnd, cleared)]


def dispose(widget):
    """Close and delete a test window now (its identity is cleared on the way)."""
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    widget.close()
    widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QApplication.processEvents()


@WINDOWS
def test_quitting_clears_the_identity_once(monkeypatch):
    from PySide6.QtCore import SIGNAL
    from PySide6.QtWidgets import QApplication
    app = qapp()
    before = app.receivers(SIGNAL('aboutToQuit()'))
    widget, hwnd, values, cleared = shown_with_identity(monkeypatch)
    assert app.receivers(SIGNAL('aboutToQuit()')) == before + 1      # attach connected it
    # The slot itself (emitting the app's aboutToQuit would reach every other receiver).
    widget._taskbar_identity.quit()
    assert app_identity.SHELL.calls == [('window', hwnd, values), ('window', hwnd, cleared)]
    widget.hide()
    widget.show()
    QApplication.processEvents()
    dispose(widget)
    assert len(app_identity.SHELL.calls) == 2       # cleared for good: nothing set or cleared again


@WINDOWS
def test_a_window_carries_the_identity_while_its_native_window_lives(monkeypatch):
    from conftest import background_window
    from PySide6.QtWidgets import QApplication, QWidget
    monkeypatch.delattr(sys, 'frozen', raising=False)
    qapp()
    shell = app_identity.SHELL
    widget = QWidget()
    background_window(widget)
    identity = app_identity.attach(widget, app_identity.PLAYER_APP_ID, local=False)
    assert identity is not None and shell.calls == []          # no native window yet
    widget.show()
    QApplication.processEvents()
    hwnd = int(widget.winId())
    expected = app_identity.window_values(app_identity.PLAYER_APP_ID, app_identity.relaunch(local=False))
    assert shell.calls == [('window', hwnd, expected)]
    widget.hide()
    widget.show()                                              # the same native window: nothing again
    QApplication.processEvents()
    assert len(shell.calls) == 1
    widget.destroy()                                           # cleared before the native window goes
    assert shell.calls[1] == ('window', hwnd, app_identity.clear_values(app_identity.relaunch(local=False)))
    widget.show()                                              # a new native window gets it again
    QApplication.processEvents()
    assert shell.calls[2] == ('window', int(widget.winId()), expected)
    dispose(widget)
    assert shell.calls[3][2] == app_identity.clear_values(app_identity.relaunch(local=False))


@WINDOWS
@SHELL
def test_real_window_properties_round_trip_under_a_throw_away_id():
    """The real property store on an off-screen window; the ID is a throw-away one and
    every property is cleared again (nothing is pinned)."""
    from conftest import background_window
    from PySide6.QtWidgets import QApplication, QWidget
    qapp()
    widget = QWidget()
    background_window(widget)
    widget.show()
    QApplication.processEvents()
    hwnd = int(widget.winId())
    shell = app_identity.Shell()
    properties = app_identity.relaunch(local=True)
    try:
        shell.set_window_properties(hwnd, app_identity.window_values(f'LuxAcris.Test.{uuid.uuid4().hex[:12]}',
                                                                      properties))
        for key, text in properties.items():
            assert shell.window_property(hwnd, key) == text
        assert shell.window_property(hwnd, app_identity.PKEY_ID).startswith('LuxAcris.Test.')
    finally:
        shell.set_window_properties(hwnd, app_identity.clear_values(properties))
    assert all(shell.window_property(hwnd, key) is None for key in (*properties, app_identity.PKEY_ID))
    widget.close()
    widget.deleteLater()
    QApplication.processEvents()


def test_the_source_launcher_starts_this_checkouts_package(monkeypatch, tmp_path):
    import runpy
    calls = []
    monkeypatch.setattr(sys, 'path', [str(ROOT / 'scripts'), *sys.path])
    monkeypatch.setattr(os, 'chdir', lambda path: calls.append(('chdir', Path(path))))
    monkeypatch.setattr(runpy, 'run_module', lambda name, **options: calls.append((name, options)))
    runpy.run_path(str(ROOT / 'scripts/run_from_source.py'), run_name='__main__')
    assert calls == [('chdir', ROOT), ('luxacris', {'run_name': '__main__', 'alter_sys': True})]
    assert sys.path[0] == str(ROOT) and str(ROOT / 'scripts') not in sys.path[:1]
    # From any folder, the checkout's luxacris is the one imported (not an installed copy).
    probe = (f"import runpy; runpy.run_path({str(ROOT / 'scripts/run_from_source.py')!r}, run_name='probe'); "
             "import luxacris; print(luxacris.__file__)")
    result = subprocess.run([sys.executable, '-c', probe], cwd=tmp_path, capture_output=True, text=True,
                            timeout=60, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert result.returncode == 0, result.stderr
    assert Path(result.stdout.strip()) == ROOT / 'luxacris' / '__init__.py'


# ---------------------------------------------------------------- icons

def test_every_ico_holds_every_size(qt, tmp_path):
    from PySide6.QtGui import QImage
    assert brand.ICON_SIZES == app_icon.SIZES == ALL_SIZES
    built = app_icon.write_icons(tmp_path / 'icons')
    for path in (*built.values(), app_identity.ICON):
        images = ico_images(Path(path).read_bytes())
        assert [size for size, _ in images] == list(ALL_SIZES), path
        for size, png in images:
            image = QImage.fromData(png)
            assert (image.width(), image.height()) == (size, size), (path, size)


def test_the_source_icon_is_a_current_render(qt):
    """luxacris/assets/breakout.ico is what scripts/app_icon.py --assets draws today."""
    from PySide6.QtGui import QImage
    for size, png in ico_images(app_identity.ICON.read_bytes()):
        shipped, fresh = QImage.fromData(png), QImage.fromData(app_icon.render(size))
        worst = max(abs(getattr(shipped.pixelColor(x, y), c)() - getattr(fresh.pixelColor(x, y), c)())
                    for x in range(0, size, max(1, size // 64)) for y in range(0, size, max(1, size // 64))
                    for c in ('red', 'green', 'blue', 'alpha'))
        assert worst <= 8, f'breakout.ico {size} px is stale: run python scripts/app_icon.py --assets'


# ---------------------------------------------------------------- luxacris-core.exe's resources

def test_the_core_version_strings_follow_the_names_and_the_version():
    assert bi.core_version_strings('0.11.0') == {
        'CompanyName': 'Lux Acris', 'FileDescription': 'Lux Acris', 'FileVersion': '0.11.0',
        'InternalName': 'luxacris-core', 'OriginalFilename': 'luxacris-core.exe', 'ProductName': 'Lux Acris',
        'ProductVersion': '0.11.0'}
    assert bi.version_tuple('0.11.0') == (0, 11, 0, 0) and bi.version_tuple('1.2.3.4') == (1, 2, 3, 4)


def test_the_build_freezes_the_core_with_its_icon_and_version():
    script = (ROOT / 'scripts/build_installer.py').read_text(encoding='utf-8')
    freeze = script[script.index("'-m', 'PyInstaller'"):script.index("(bundle / 'LuxAcris.exe').rename(bundle / 'luxacris-core.exe')")]
    assert "'--icon', str(icons['LuxAcris-Browser.exe'])" in freeze
    assert "'--version-file', str(core_version_file(version, ROOT / 'build/luxacris-core-version.txt'))" in freeze
    # The icons exist before the freeze, and every build checks what it made before signing.
    assert script.index("icons = write_icons(ROOT / 'build/icons')") < script.index("'-m', 'PyInstaller'")
    assert script.index('check_identity(bundle, version)') < script.index('for name in SIGNED:')


@WINDOWS
def test_a_bootloader_stamped_like_the_core_reads_back(tmp_path, monkeypatch):
    """The build's own steps on PyInstaller's bootloader (what becomes luxacris-core.exe): the
    icon and the version file, then the resources as Windows reads them."""
    pytest.importorskip('PyInstaller')
    import PyInstaller
    from PyInstaller import config
    from PyInstaller.utils.win32 import icon, versioninfo
    monkeypatch.setitem(config.CONF, 'workpath', str(tmp_path / 'work'))     # as during a freeze
    bootloader = Path(PyInstaller.__file__).parent / 'bootloader/Windows-64bit-intel/run.exe'
    exe = tmp_path / 'luxacris-core.exe'
    shutil.copy2(bootloader, exe)
    ico = app_icon.write_icons(tmp_path / 'icons')['LuxAcris-Browser.exe']
    version = project_version()
    icon.CopyIcons(str(exe), str(ico))
    versioninfo.write_version_info_to_executable(
        str(exe), versioninfo.load_version_info_from_text_file(str(bi.core_version_file(version, tmp_path / 'v.txt'))))
    assert exe_resources.version_strings(exe) == bi.core_version_strings(version)
    assert exe_resources.fixed_version(exe) == (bi.version_tuple(version),) * 2
    assert exe_resources.icon_sizes(exe) == list(ALL_SIZES)
    # With both launchers built as the build builds them, the build's check passes; a
    # launcher without its version resource or icon stops it.
    for name, defines in (('LuxAcris-Browser.exe', ()), ('LuxAcris.exe', ('LOCAL_PLAYER',))):
        build_native_host.build(tmp_path / name, ROOT / 'scripts/app_launcher.cs', defines=defines, icon=ico,
                                version=bi.launcher_version(name, version))
    build_native_host.build(tmp_path / 'native-host.exe', version=bi.host_version(version))
    bi.check_identity(tmp_path, version)
    # A native host with csc's default resource stops it too.
    build_native_host.build(tmp_path / 'native-host.exe')
    with pytest.raises(SystemExit, match='native-host.exe version strings'):
        bi.check_identity(tmp_path, version)
    build_native_host.build(tmp_path / 'native-host.exe', version=bi.host_version(version))
    build_native_host.build(tmp_path / 'LuxAcris.exe', ROOT / 'scripts/app_launcher.cs',
                            defines=('LOCAL_PLAYER',), icon=ico)
    with pytest.raises(SystemExit, match='LuxAcris.exe version strings'):
        bi.check_identity(tmp_path, version)
    shutil.copy2(bootloader, tmp_path / 'LuxAcris-Browser.exe')
    with pytest.raises(SystemExit, match='LuxAcris-Browser.exe icon sizes'):
        bi.check_identity(tmp_path, version)


@WINDOWS
def test_each_launcher_is_built_with_its_players_name(tmp_path):
    """csc writes the version resource from the generated attributes, under the launcher's
    own file name (not the staging name), and leaves nothing beside it."""
    version = project_version()
    for name, title in (('LuxAcris-Browser.exe', 'Lux Acris for the browser'), ('LuxAcris.exe', 'Lux Acris')):
        exe = build_native_host.build(tmp_path / name, ROOT / 'scripts/app_launcher.cs',
                                      defines=('LOCAL_PLAYER',) if name == 'LuxAcris.exe' else (),
                                      version=bi.launcher_version(name, version))
        strings = exe_resources.version_strings(exe)
        assert strings == bi.launcher_version_strings(name, version)
        assert strings['FileDescription'] == title and strings['OriginalFilename'] == name
        assert exe_resources.fixed_version(exe)[0] == bi.version_tuple(version)
    assert sorted(path.name for path in tmp_path.iterdir()) == ['LuxAcris-Browser.exe', 'LuxAcris.exe']


@WINDOWS
def test_the_native_host_is_built_with_its_description(tmp_path):
    """native-host.exe's FileDescription is the browser connection's description (its manifests'), not
    csc's defaults, under its own file name."""
    version = project_version()
    exe = build_native_host.build(tmp_path / 'native-host.exe', version=bi.host_version(version))
    strings = exe_resources.version_strings(exe)
    assert strings == bi.host_version_strings(version)
    assert strings['FileDescription'] == 'Lux Acris browser connection'
    assert strings['OriginalFilename'] == 'native-host.exe' and strings['ProductName'] == 'Lux Acris'
    assert exe_resources.fixed_version(exe)[0] == bi.version_tuple(version)
    assert sorted(path.name for path in tmp_path.iterdir()) == ['native-host.exe']


def test_assembly_attributes_are_quoted():
    source = build_native_host.assembly_info(dict(title='A "b" \\ c', product='P', company='C', version='1.2.3'))
    assert '[assembly: System.Reflection.AssemblyTitle("A \\"b\\" \\\\ c")]' in source
    assert '[assembly: System.Reflection.AssemblyInformationalVersion("1.2.3")]' in source
    assert '[assembly: System.Reflection.AssemblyFileVersion("1.2.3")]' in source


def current_bundle():
    """Why the built bundle is not this checkout's (None when it is): a stale dist/ is skipped."""
    import json
    marker = BUNDLE.with_name('LuxAcris.freeze.json')
    if not (BUNDLE / 'luxacris-core.exe').is_file() or not marker.is_file():
        return 'no built bundle (scripts/build_installer.py)'
    frozen = json.loads(marker.read_text(encoding='utf-8'))
    if frozen.get('version') != project_version() or frozen.get('core_inputs') != bi.core_inputs():
        return 'the built bundle is from other sources; rebuild to check it'
    return None


@WINDOWS
def test_the_built_bundle_carries_its_identity():
    reason = current_bundle()
    if reason:
        pytest.skip(reason)
    bi.check_identity(BUNDLE, project_version())
