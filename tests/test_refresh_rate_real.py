# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Refresh-rate matching against the REAL display (design 9.4 A).

Opt-in: skipped unless LUXACRIS_REFRESH_TESTS=1 (and LUXACRIS_INTEGRATION=1 for the
launcher test, which compiles it). These tests change the display mode of the
primary monitor for a few seconds and always restore it (finally). The TV may
blank while it switches. Run them on purpose, with nothing else measuring GPU
timings:

    set LUXACRIS_REFRESH_TESTS=1
    .venv\\Scripts\\python.exe -m pytest -q -s tests\\test_refresh_rate_real.py
"""
import os
from pathlib import Path
import subprocess
import time

import pytest

from luxacris import local_refresh
from luxacris.display_mode import ModeApi, choose_mode, clear_marker, rate_label, read_marker, write_marker

pytestmark = pytest.mark.skipif(os.name != 'nt' or os.environ.get('LUXACRIS_REFRESH_TESTS') != '1',
                                reason='changes the real display mode; set LUXACRIS_REFRESH_TESTS=1')
FPS = (24000 / 1001, 24.0, 25.0, 30000 / 1001, 50.0, 60000 / 1001, 60.0)


def other_rate(api, device):
    """(fps, mode) whose 'same' match is not the current rate, or skip."""
    current = api.current(device)
    modes = api.modes(device)
    for fps in FPS:
        mode = choose_mode(fps, modes, current, 'same')
        if mode is not None and mode.hz != current.hz:
            return fps, mode
    pytest.skip('no other progressive rate at the desktop size')


def wait(seconds, app=None):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if app is not None:
            app.processEvents()
        time.sleep(0.05)


def test_real_switch_and_restore_through_the_feature(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from test_local_player import load, make_window, media  # noqa: F401
    from test_refresh_rate import pictures
    api = ModeApi()
    monkeypatch.setattr(local_refresh, 'SYSTEM', api)
    folder = tmp_path / 'Show'
    folder.mkdir()
    video = folder / 'Film.mkv'
    video.write_bytes(b'x' * 100)
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/refresh_match': 'same',
                                                                 'display/refresh_hold': 0})
    refresh = next(f for f in window.features if isinstance(f, local_refresh.RefreshRateFeature))
    device = refresh._device()
    original = api.current(device)
    fps, mode = other_rate(api, device)
    app = QApplication.instance()
    try:
        load(window, fake, video)
        pictures(window, fake, fps)                                  # the picture rate settles (first frame)
        refresh.window_state(True, False)                     # what entering full screen does
        assert refresh.switched is not None, refresh.status_line()
        assert api.current(device).hz == mode.hz and read_marker(local_refresh.MARKER)['pid'] == os.getpid()
        exact = api.exact_rate(device)
        print(f'\nswitched {rate_label(original.hz)} -> {rate_label(mode.hz, exact)} (CCD {exact})')
        wait(local_refresh.HDR_CHECK_MS / 1000 + 0.5, app)  # the HDR check runs here
        print('after the HDR check:', refresh.status_line())
        refresh.window_state(False, False)                    # leaving full screen
        assert api.current(device).hz == original.hz and not local_refresh.MARKER.exists()
        # Once more, ended by closing the window (Feature.close).
        refresh.window_state(True, False)
        if refresh.switched is not None:
            assert api.current(device).hz == mode.hz
        window.close()
        assert api.current(device).hz == original.hz and refresh.switched is None
    finally:
        local_refresh.restore_all()
        if api.current(device).hz != original.hz:
            api.restore(device)
        window.close()
    assert api.current(device).hz == original.hz


def test_a_rate_changed_by_another_program_reaches_mpv(tmp_path, monkeypatch):
    """Another program (or Windows' settings) changes the desktop's rate while the player runs: the real
    WM_DISPLAYCHANGE reaches the player (an off-screen window), and once it has settled mpv gets the rate the
    monitor runs at, the exact one; after the change back, that one."""
    from PySide6.QtWidgets import QApplication
    from luxacris import player_display
    from test_local_player import make_window
    api = ModeApi()
    monkeypatch.setattr(player_display, 'RATES', api)              # conftest's reads no rate
    window, fake = make_window(tmp_path, monkeypatch)
    app = QApplication.instance()
    device = api.device_for_window(int(window.winId()))
    original = api.current(device)
    fps, mode = other_rate(api, device)

    def given():
        return [a[2] for a in fake.named('set_property') if a[1] == 'display-fps-override']
    try:
        before = len(given())
        assert api.switch(device, mode) and api.current(device).hz == mode.hz      # not through the player
        exact = api.exact_rate(device)
        wait(window.DISPLAY_CHANGE_MS / 1000 + 1.0, app)
        print(f'\n{rate_label(original.hz)} -> {rate_label(mode.hz, exact)}: mpv given {given()[before:]}')
        assert given()[before:] and given()[-1] == pytest.approx(exact)
        assert api.restore(device) and api.current(device).hz == original.hz
        back = api.exact_rate(device)
        wait(window.DISPLAY_CHANGE_MS / 1000 + 1.0, app)
        print(f'back at {rate_label(original.hz, back)}: mpv given {given()[before:]}')
        assert given()[-1] == pytest.approx(back)
    finally:
        if api.current(device).hz != original.hz:
            api.restore(device)
        window.close()
    assert api.current(device).hz == original.hz


@pytest.mark.integration
@pytest.mark.parametrize('name, defines', [('LuxAcris.exe', ('LOCAL_PLAYER',)), ('LuxAcris-Browser.exe', ())])
def test_launcher_restores_a_switch_left_by_a_dead_core(tmp_path, name, defines):
    from scripts import build_native_host
    from test_launcher_scripts import recorder
    # conftest points LUXACRIS_DISPLAY_MARKER (read by the launcher too) at a temp file.
    marker = Path(os.environ['LUXACRIS_DISPLAY_MARKER'])
    assert str(marker).startswith(str(tmp_path.parent)) and not marker.exists()
    api = ModeApi()
    device = api.device_for_window(0)
    original = api.current(device)
    fps, mode = other_rate(api, device)
    root = tmp_path / 'app'
    launcher = build_native_host.build(root / name, Path(__file__).parents[1] / 'scripts/app_launcher.cs',
                                       defines=defines)
    recorder(tmp_path, root / 'luxacris-core.exe')                # a core that exits at once (exit code 0)
    dead = subprocess.Popen(['cmd', '/c', 'exit'], creationflags=subprocess.CREATE_NO_WINDOW)
    dead.wait(10)
    try:
        write_marker(marker, device, original, pid=dead.pid)   # a crashed player's switch
        assert api.switch(device, mode) and api.current(device).hz == mode.hz
        assert subprocess.run([str(launcher)], timeout=60, creationflags=subprocess.CREATE_NO_WINDOW).returncode == 0
        assert api.current(device).hz == original.hz and not marker.exists()
    finally:
        if api.current(device).hz != original.hz:
            api.restore(device)
        clear_marker(marker)


@pytest.mark.integration
def test_youtube_window_switches_and_restores_once(tmp_path, monkeypatch):
    """One muted 24 fps gradient in the YouTube window, fullscreen only until the mode is read back."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from test_player import make_clip, wait_until
    api = ModeApi()
    monkeypatch.setattr(local_refresh, 'SYSTEM', api)
    app = QApplication.instance() or QApplication([])
    clip = tmp_path / 'gradient.y4m'
    make_clip(clip)
    settings = QSettings(str(tmp_path / 'window.ini'), QSettings.Format.IniFormat)
    settings.setValue('display/refresh_match', 'same')
    settings.setValue('display/refresh_hold', 0)
    window = PlayerWindow(str(clip), settings=settings)
    window.show()
    device = api.device_for_window(int(window.winId()))
    original = api.current(device)
    try:
        mode = choose_mode(24, api.modes(device), original, 'same')
        if not mode or mode.hz == original.hz:
            pytest.skip('no different matching mode for the 24 fps clip')
        wait_until(app, lambda: window.browser_refresh.fps_known)
        window.toggle_fullscreen()
        wait_until(app, lambda: window.isFullScreen() and api.current(device).hz == mode.hz, timeout=3)
        assert window.browser_refresh.switched.device == device
        window.exit_fullscreen()
        wait_until(app, lambda: api.current(device) == original and not local_refresh.MARKER.exists(), timeout=3)
    finally:
        window.close()
        if api.current(device) != original:
            api.restore(device)
