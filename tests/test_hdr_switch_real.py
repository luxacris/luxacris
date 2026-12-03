# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Windows HDR switched for HDR video against the REAL display (local_hdr).

Opt-in: skipped unless LUXACRIS_REFRESH_TESTS=1 (and LUXACRIS_INTEGRATION=1 for the
launcher test, which compiles it). They need a display with an HDR mode and
Windows HDR off on it; they turn HDR on for a few seconds and always turn it off
again (finally). The TV may blank while it switches. Opt-in; they change the
display's HDR mode:

    set LUXACRIS_REFRESH_TESTS=1
    .venv\\Scripts\\python.exe -m pytest -q -s tests\\test_hdr_switch_real.py

test_the_output_follows_the_real_switch plays an HDR clip with a real mpv in an
on-screen window of a process of its own (not a hidden desktop: Windows refuses
display changes from one; not off-screen: the driver offers HDR formats by the
display a window is on), muted, and checks what mpv outputs:
PQ within OUTPUT_SECONDS of the switch on, SDR again within it of the switch off,
and Windows HDR still off a while after the window closed and after a lone HDR
video played to its end; a screenshot on that real HDR output (design 11.29); and
an HLG clip shown on the PQ output, its screenshot that signal. It runs them once per
renderer: the shipped default (Vulkan), whose output is made anew once (mpv started on the
SDR desktop) and then follows Windows HDR off and on again by itself, and Direct3D 11, whose
swapchain follows it by itself (nothing made anew).
"""
import os
import re
from pathlib import Path
import subprocess
import sys
import time

import pytest

from luxacris import display_hdr, local_hdr
from luxacris.display_hdr import HdrApi
from luxacris.display_mode import clear_marker, read_marker, write_marker
from test_hdr_first_frames_mpv import clips  # noqa: F401 (the PQ clip of the inner test)

pytestmark = pytest.mark.skipif(os.name != 'nt' or os.environ.get('LUXACRIS_REFRESH_TESTS') != '1',
                                reason='switches the real Windows HDR; set LUXACRIS_REFRESH_TESTS=1')
HDR = {'w': 3840, 'h': 2160, 'pixelformat': 'yuv420p10', 'gamma': 'pq', 'primaries': 'bt.2020'}
OUTPUT_SECONDS = 8.0        # the TV takes 1-5 s to switch; mpv's output follows once Windows reports it
INNER = os.environ.get('LUXACRIS_HDR_REAL_INNER') == '1'


def wait(seconds, app=None):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if app is not None:
            app.processEvents()
        time.sleep(0.05)


def hdr_off_display(api, device):
    state = api.state(device)
    if state is None or state.enabled is None:
        pytest.skip('Windows does not report this display')
    if state.enabled:
        pytest.skip('Windows HDR is already on: turn it off in Settings > Display first')
    if state.supported is False:
        pytest.skip('this display has no HDR mode')
    return state


def test_real_switch_and_restore_through_the_feature(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from test_local_player import load, make_window, media  # noqa: F401
    api = HdrApi()
    monkeypatch.setattr(local_hdr, 'SYSTEM', api)
    folder = tmp_path / 'Show'
    folder.mkdir()
    video = folder / 'Film.mkv'
    video.write_bytes(b'x' * 100)
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/hdr_switch': 'on'})
    feature = next(f for f in window.features if isinstance(f, local_hdr.HdrSwitchFeature))
    device = feature._device()
    hdr_off_display(api, device)
    app = QApplication.instance()
    try:
        load(window, fake, video)
        window._event({'event': 'property-change', 'name': 'video-params', 'data': HDR})
        assert feature.switched is not None, feature.row_value()
        wait(local_hdr.FOLLOW_MS / 1000 + 0.5, app)
        assert api.state(device).enabled and read_marker(local_hdr.marker_for(device))['pid'] == os.getpid()
        print('\nWindows HDR on:', feature.row_value())
        window.close_file()
        wait(1.0, app)
        assert api.state(device).enabled is False and not local_hdr.marker_for(device).exists()
        # Once more, ended by closing the window (Feature.close).
        load(window, fake, video)
        window._event({'event': 'property-change', 'name': 'video-params', 'data': HDR})
        assert feature.switched is not None
        window.close()
        wait(1.0, app)
        assert api.state(device).enabled is False and feature.switched is None
    finally:
        local_hdr.restore_all()
        if api.state(device).enabled:
            api.set_hdr(device, False)
        window.close()
    assert api.state(device).enabled is False


@pytest.mark.integration
def test_launcher_turns_off_hdr_left_on_by_a_dead_core(tmp_path):
    from scripts import build_native_host
    from test_launcher_scripts import recorder
    # conftest points LUXACRIS_HDR_MARKER (read by the launcher too) at a temp folder.
    base = Path(os.environ['LUXACRIS_HDR_MARKER'])
    assert str(base).startswith(str(tmp_path.parent)) and base.parent == local_hdr.MARKER.parent
    api = HdrApi()
    device = api.device_for_window(0)
    hdr_off_display(api, device)
    marker = local_hdr.marker_for(device)
    assert not marker.exists()
    root = tmp_path / 'app'
    launcher = build_native_host.build(root / 'LuxAcris.exe', Path(__file__).parents[1] / 'scripts/app_launcher.cs',
                                       defines=('LOCAL_PLAYER',))
    recorder(tmp_path, root / 'luxacris-core.exe')                # a core that exits at once (exit code 0)
    dead = subprocess.Popen(['cmd', '/c', 'exit'], creationflags=subprocess.CREATE_NO_WINDOW)
    dead.wait(10)
    try:
        write_marker(marker, device, None, pid=dead.pid,       # a crashed player's switch
                     extra={'session': display_hdr.logon_session()})
        assert api.set_hdr(device, True)
        wait(2.0)
        assert api.state(device).enabled
        assert subprocess.run([str(launcher)], timeout=60, creationflags=subprocess.CREATE_NO_WINDOW).returncode == 0
        wait(1.0)
        assert api.state(device).enabled is False and not marker.exists()
    finally:
        if api.state(device).enabled:
            api.set_hdr(device, False)
        clear_marker(marker)


@pytest.mark.parametrize('gpu', [None, 'd3d11'], ids=['vulkan', 'd3d11'])     # None: the shipped default
def test_the_output_follows_the_real_switch(tmp_path, gpu):
    """After Windows HDR comes on the player stops tone-mapping to SDR without a relaunch, and closing
    it does not turn HDR off and on again, on each renderer (Vulkan, the default, and Direct3D 11). The
    checks run in a process of their own (the inner tests below, on-screen windows); this one starts it
    and makes sure HDR ends off. Not on a hidden desktop: Windows refuses a display change from one (a
    real run: "Windows refused it on this display")."""
    from luxacris.config import executable
    if not executable('mpv'):
        pytest.skip('mpv is not installed (run setup.ps1)')
    api = HdrApi()
    device = api.device_for_window(0)          # the primary display: the inner tests open their windows on it
    hdr_off_display(api, device)
    root = Path(__file__).resolve().parents[1]
    # On screen: with the window off-screen the output stayed SDR after a renewal with Windows HDR on (a real
    # run), as the driver offers a surface's HDR formats by the display it is on.
    env = dict(os.environ, LUXACRIS_INTEGRATION='1', LUXACRIS_HDR_REAL_INNER='1', LUXACRIS_FOREGROUND_TESTS='1',
               PYTHONIOENCODING='utf-8')
    env.pop('LUXACRIS_ON_HIDDEN_DESKTOP', None)
    env.pop('LUXACRIS_GPU_API', None)
    if gpu:
        env['LUXACRIS_GPU_API'] = gpu
    try:
        done = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-s', '-p', 'no:cacheprovider', '-rs',
                               'tests/test_hdr_switch_real.py::test_inner_output_follows',
                               'tests/test_hdr_switch_real.py::test_inner_hdr_stays_off_at_the_end',
                               'tests/test_hdr_switch_real.py::test_inner_screenshots_on_the_real_hdr_output',
                               'tests/test_hdr_switch_real.py::test_inner_hlg_on_the_real_hdr_output'],
                              env=env, cwd=root, timeout=300, capture_output=True, text=True, encoding='utf-8',
                              errors='replace', creationflags=subprocess.CREATE_NO_WINDOW)
        status, output = done.returncode, done.stdout + done.stderr
        kept = tmp_path / f'luxacris-hdr-real-{gpu or "vulkan"}.txt'    # kept with the test's folder (the last runs')
        kept.write_text(output, encoding='utf-8')
        brief = '\n'.join(line for line in output.splitlines() if '[ffmpeg/video]' not in line)
        print(f'{brief[-5000:]}\n(the whole output: {kept})')
        assert status == 0 and '4 passed' in output, f'see above and {kept}'
    finally:
        if api.state(device).enabled:
            api.set_hdr(device, False)
    assert api.state(device).enabled is False      # (the inner run checks its own marker)


def target_gamma(player):
    return (player.query('video-target-params') or {}).get('gamma')


def output_lines(log):
    """mpv's lines on the surface, swapchain and target (its log file), for a failure message."""
    try:
        text = Path(log).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return '(no mpv log)'
    keep = re.compile(r'surface|swapchain|color ?space|colorspace|hdr10|target|Picked|vo=|Player:', re.I)
    return '\n'.join([line for line in text.splitlines() if keep.search(line)][-40:])


def until(player, condition, seconds):
    """Seconds until `condition()` held (polled while the window runs), None if it never did."""
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        player.app.processEvents()
        if condition():
            return round(time.monotonic() - start, 2)
        time.sleep(0.1)
    return None


@pytest.mark.integration
@pytest.mark.skipif(not INNER, reason='started by test_the_output_follows_the_real_switch')
def test_inner_output_follows(tmp_path, monkeypatch, clips):
    from PySide6.QtCore import QSettings
    from conftest import styled_app
    from test_local_integration import Player
    api = HdrApi()
    monkeypatch.setattr(local_hdr, 'SYSTEM', api)
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('display/hdr_switch', 'on')
    settings.sync()
    player = Player(styled_app(), tmp_path, clips['pq'])
    window = player.window
    feature = next(f for f in window.features if isinstance(f, local_hdr.HdrSwitchFeature))
    device = feature._device()
    try:
        hdr_off_display(api, device)
        player.loaded(clips['pq'])
        log = tmp_path / 'mpv.log'
        window.backend.set('log-file', str(log))
        window.backend.set('loop-file', 'inf')
        assert until(player, lambda: feature.switched is not None, 10) is not None, feature.row_value()
        print(f'\nWindows HDR turned on for the PQ clip on {device}')
        took = until(player, lambda: target_gamma(player) == 'pq', OUTPUT_SECONDS)
        print(f'mpv output PQ after {took} s (Windows HDR on: {api.state(device).enabled}); '
              f'target {player.query("video-target-params")}')
        assert took is not None, (f'the output stayed {target_gamma(player)} with Windows HDR on: '
                                  f'{output_lines(log)}')
        # Vulkan: the player reads it at its re-probes after the switch (local_hdr.FOLLOW_AT_MS); Direct3D 11's
        # swapchain follows Windows HDR by itself, and the player reads the display as mpv's output turns PQ
        known = until(player, lambda: window.display.vo_hdr is True, OUTPUT_SECONDS)
        print(f'the player reads its output as made for HDR {known} s later')
        assert known is not None, window.display.vo_hdr
        d3d11 = os.environ.get('LUXACRIS_GPU_API') == 'd3d11'
        made = window.display.renewals                  # Vulkan: mpv started on the SDR desktop (again while it switched)
        assert window.display.follows_alone() is d3d11 and (made == 0) is d3d11, output_lines(log)
        # Turned off (the setting): the output goes back to SDR while the clip plays on.
        feature.set_enabled(False)
        took = until(player, lambda: target_gamma(player) not in (None, 'pq'), OUTPUT_SECONDS)
        print(f'mpv output {target_gamma(player)} after {took} s (Windows HDR on: {api.state(device).enabled})')
        assert took is not None and api.state(device).enabled is False, output_lines(log)
        known = until(player, lambda: window.display.vo_hdr is False, OUTPUT_SECONDS)
        print(f'the player reads its output as made for SDR {known} s later')
        assert known is not None and window.display.renewals == made, output_lines(log)   # followed by itself
        # On again, then the window closes: off, and still off a while later.
        feature.set_enabled(True)
        assert until(player, lambda: feature.switched is not None and target_gamma(player) == 'pq',
                     OUTPUT_SECONDS) is not None, output_lines(log)
        until(player, lambda: False, window.display.RENEW_CHECK_MS / 1000 + 0.5)    # and its check
        print(f'off and on again: {window.display.renewals - made} made anew')
        assert window.display.renewals == made, output_lines(log)                 # the output showed PQ: it follows
        window.close()
        for _ in range(90):                     # 9 s: the follow-ups (to 7 s) and output timers of the last switch
            player.app.processEvents()
            time.sleep(0.1)
            assert api.state(device).enabled is False, 'Windows HDR came on again after the player closed'
        assert not local_hdr.marker_for(device).exists()
        print('closed: Windows HDR stayed off')
    finally:
        local_hdr.restore_all()
        window.close()
        if api.state(device).enabled:
            api.set_hdr(device, False)


@pytest.mark.integration
@pytest.mark.skipif(not INNER, reason='started by test_the_output_follows_the_real_switch')
def test_inner_screenshots_on_the_real_hdr_output(tmp_path, monkeypatch, clips):
    """Design 11.29 on a real Windows HDR desktop, the output format left at Auto: once Windows HDR is on for an HDR
    video and mpv's target is PQ, a shot is the signal the display gets (a 16-bit PNG, cICP BT.2020/PQ, at the
    window's size, whatever the format chosen) with mpv's target options put back after it, the HDR10 output
    format with Peak brightness at auto gives the same picture, and the SDR copy setting gives the tone-mapped
    picture at the video's size in the format chosen."""
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtGui import QImage
    from conftest import styled_app
    from test_local_integration import Player
    from test_local_view_integration import png_chunks
    from luxacris.local_view import ViewFeature
    api = HdrApi()
    monkeypatch.setattr(local_hdr, 'SYSTEM', api)
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('display/hdr_switch', 'on')
    settings.setValue('screenshot/folder', str(tmp_path / 'shots'))
    settings.sync()
    player = Player(styled_app(), tmp_path, clips['pq'])
    window = player.window
    feature = next(f for f in window.features if isinstance(f, local_hdr.HdrSwitchFeature))
    view = next(f for f in window.features if isinstance(f, ViewFeature))
    view.restore(player.settings)
    device = feature._device()

    def shot():
        view.last_shot = None
        window.key_action(Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)()
        player.wait(lambda: view.last_shot is not None)
        return view.last_shot

    def row(path, fractions=(0.1, 0.5, 0.9)):
        image = QImage(str(path))
        return [image.pixelColor(int(image.width() * f), image.height() // 2).red() for f in fractions]
    try:
        hdr_off_display(api, device)
        player.loaded(clips['pq'])
        log = tmp_path / 'mpv.log'
        window.backend.set('log-file', str(log))
        window.backend.set('loop-file', 'inf')
        assert until(player, lambda: feature.switched is not None, 10) is not None, feature.row_value()
        assert until(player, lambda: target_gamma(player) == 'pq', OUTPUT_SECONDS) is not None, \
            output_lines(log)
        window.backend.set('pause', True)
        view.set_screenshot_options(format='jpg')
        pq = shot()
        chunks = png_chunks(pq)
        size = player.query('osd-dimensions')
        print(f'\nshot on the real HDR output: {pq.name}, {QImage(str(pq)).size().toTuple()}, window '
              f'{size["w"]}x{size["h"]}, row {row(pq)}')
        assert pq.parent == tmp_path / 'shots' and pq.suffix == '.png'
        assert chunks['IHDR'][8] == 16 and tuple(chunks['cICP']) == (9, 16, 0, 1)      # 16-bit, BT.2020, PQ
        assert QImage(str(pq)).size().toTuple() == (size['w'], size['h'])
        assert ('show-text', f'Screenshot saved · {pq.name} · HDR (PQ)', 3000) in player.sent
        dark, _, bright = row(pq)
        assert dark < bright                                                            # the ramp, not a flat
        targets = ('target-trc', 'target-prim', 'target-peak')
        assert [player.query(p) for p in targets] == ['auto'] * 3                     # put back after the shot
        # The HDR10 output format leaves the peak to mpv: the shot is tone-mapped to the display's peak as at Auto.
        window.set_display_setup(mode='hdr10')
        hdr10 = shot()
        print(f'HDR10 output format: {hdr10.name}, row {row(hdr10)}, target {player.query("video-target-params")}')
        assert abs(row(hdr10)[2] - bright) <= 3, (row(hdr10), row(pq))
        assert [player.query(p) for p in targets] == ['pq', 'bt.2020', 'auto']
        window.set_display_setup(mode='auto')
        view.set_screenshot_options(hdr_output='sdr')
        copy = shot()
        video = window.video_params or {}
        print(f'SDR copy: {copy.name}, {QImage(str(copy)).size().toTuple()}, row {row(copy)}')
        assert copy.suffix == '.jpg' and QImage(str(copy)).size().toTuple() == (video.get('w'), video.get('h'))
        assert ('show-text', f'Screenshot saved · {copy.name} · SDR copy', 3000) in player.sent
        assert row(copy)[0] < row(copy)[2]
        assert api.state(device).enabled is True and target_gamma(player) == 'pq'     # still the HDR output
        assert not player.errors, player.errors
    finally:
        local_hdr.restore_all()
        window.close()
        if api.state(device).enabled:
            api.set_hdr(device, False)


@pytest.mark.integration
@pytest.mark.skipif(not INNER, reason='started by test_the_output_follows_the_real_switch')
def test_inner_hlg_on_the_real_hdr_output(tmp_path, monkeypatch, clips):
    """An HLG video on a real Windows HDR desktop, the output format at Auto: the switch turns Windows HDR on for
    it as for PQ, mpv's output becomes PQ (HLG shown on a PQ output, BT.2100), and a shot is that signal (a 16-bit
    PNG, cICP BT.2020/PQ, at the window's size) with mpv's target options put back after it."""
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtGui import QImage
    from conftest import styled_app
    from test_local_integration import Player
    from test_local_view_integration import png_chunks
    from luxacris.local_view import ViewFeature
    api = HdrApi()
    monkeypatch.setattr(local_hdr, 'SYSTEM', api)
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('display/hdr_switch', 'on')
    settings.setValue('screenshot/folder', str(tmp_path / 'shots'))
    settings.sync()
    player = Player(styled_app(), tmp_path, clips['hlg'])
    window = player.window
    feature = next(f for f in window.features if isinstance(f, local_hdr.HdrSwitchFeature))
    view = next(f for f in window.features if isinstance(f, ViewFeature))
    view.restore(player.settings)
    device = feature._device()
    try:
        hdr_off_display(api, device)
        player.loaded(clips['hlg'])
        log = tmp_path / 'mpv.log'
        window.backend.set('log-file', str(log))
        window.backend.set('loop-file', 'inf')
        assert until(player, lambda: feature.switched is not None, 10) is not None, feature.row_value()
        took = until(player, lambda: target_gamma(player) == 'pq', OUTPUT_SECONDS)
        print(f'\nHLG: Windows HDR on, mpv output PQ after {took} s; source {player.query("video-params")}; '
              f'target {player.query("video-target-params")}')
        assert took is not None, output_lines(log)
        # Vulkan: the player reads it at its re-probes after the switch (local_hdr.FOLLOW_AT_MS); Direct3D 11's
        # swapchain follows Windows HDR by itself, and the player reads the display as mpv's output turns PQ
        known = until(player, lambda: window.display.vo_hdr is True, OUTPUT_SECONDS)
        print(f'the player reads its output as made for HDR {known} s later')
        assert known is not None, window.display.vo_hdr
        window.backend.set('pause', True)
        view.last_shot = None
        window.key_action(Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)()
        player.wait(lambda: view.last_shot is not None)
        shot = view.last_shot
        assert shot.suffix == '.png', shot
        # the message names what the file is (PQ), not the video's transfer (design 11.29)
        assert ('show-text', f'Screenshot saved · {shot.name} · HDR (PQ)', 3000) in player.sent
        chunks = png_chunks(shot)
        image = QImage(str(shot))
        size = player.query('osd-dimensions')
        row = [image.pixelColor(int(image.width() * f), image.height() // 2).red() for f in (0.1, 0.5, 0.9)]
        print(f'HLG shot: {shot.name}, {image.size().toTuple()}, row {row}')
        assert chunks['IHDR'][8] == 16 and tuple(chunks['cICP']) == (9, 16, 0, 1)      # 16-bit, BT.2020, PQ
        assert image.size().toTuple() == (size['w'], size['h']) and row[0] < row[2]
        assert [player.query(p) for p in ('target-trc', 'target-prim', 'target-peak')] == ['auto'] * 3
        assert not player.errors, player.errors
    finally:
        local_hdr.restore_all()
        window.close()
        if api.state(device).enabled:
            api.set_hdr(device, False)


def stays_off(player, api, device, seconds, why):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        player.app.processEvents()
        time.sleep(0.1)
        assert api.state(device).enabled is False, why


@pytest.mark.integration
@pytest.mark.skipif(not INNER, reason='started by test_the_output_follows_the_real_switch')
def test_inner_hdr_stays_off_at_the_end(tmp_path, monkeypatch, clips):
    """A lone HDR video played to its end, nothing up next: HDR off, and still off ~9 s later (a renewal of
    mpv's output there would clear eof-reached and turn HDR on again)."""
    import shutil
    from PySide6.QtCore import QSettings
    from conftest import styled_app
    from test_local_integration import Player
    api = HdrApi()
    monkeypatch.setattr(local_hdr, 'SYSTEM', api)
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('display/hdr_switch', 'on')
    settings.sync()
    (tmp_path / 'alone').mkdir()
    clip = Path(shutil.copy(clips['pq'], tmp_path / 'alone' / 'pq.mkv'))
    player = Player(styled_app(), tmp_path, clip)
    window = player.window
    feature = next(f for f in window.features if isinstance(f, local_hdr.HdrSwitchFeature))
    device = feature._device()
    try:
        hdr_off_display(api, device)
        player.loaded(clip)
        log = tmp_path / 'mpv.log'
        window.backend.set('log-file', str(log))
        assert until(player, lambda: feature.switched is not None, 10) is not None, feature.row_value()
        assert until(player, lambda: target_gamma(player) == 'pq', OUTPUT_SECONDS) is not None, \
            output_lines(log)
        window.backend.command('seek', 95, 'absolute-percent+exact')
        took = until(player, lambda: feature.switched is None and api.state(device).enabled is False, 10)
        print(f'\nthe end: Windows HDR off after {took} s')
        assert took is not None, output_lines(log)
        stays_off(player, api, device, 9, 'Windows HDR came on again at the end of the video')
        assert player.query('eof-reached') is True and not local_hdr.marker_for(device).exists()
        print('the end: Windows HDR stayed off')
    finally:
        local_hdr.restore_all()
        window.close()
        if api.state(device).enabled:
            api.set_hdr(device, False)
