# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The output follows Windows HDR without a relaunch, against a real mpv (LUXACRIS_INTEGRATION=1).

Nothing here changes the display: the probe is a stand-in whose Windows HDR state the test flips,
and the off-screen window keeps whatever swapchain the driver offers it. Vulkan with Auto follows HDR
off on the same output and renews for HDR on when the output has never shown PQ. Direct3D 11 with
Auto keeps its output until a drawn frame still shows the wrong target. A renewal preserves playback
and reads previously used programs from the disk cache. The real switch on
the real display is tests/test_hdr_switch_real.py (opt-in: it changes the display's HDR mode).
"""
from pathlib import Path
import re
import time

import pytest

from mpv_log import log_through
from luxacris import backend, display_probe, gpu_api
from luxacris.display_probe import DisplayInfo
from test_hdr_first_frames_mpv import clips  # noqa: F401
from test_local_integration import Player, app, media  # noqa: F401

pytestmark = pytest.mark.integration


def contexts(log):
    """How often mpv made its GPU context (its video output) so far."""
    return log.read_text(encoding='utf-8', errors='replace').count('Initializing GPU context') if log.exists() else 0


def label(player):
    return (player.query('vo') or [{}])[0].get('label')


def test_windows_hdr_toggled_makes_mpvs_output_anew_and_keeps_the_file(app, media, tmp_path, monkeypatch):
    """Vulkan: told to make its video output anew, mpv makes a new GPU context and swapchain, and the
    file, its position and pause stay as they were."""
    monkeypatch.setenv('LUXACRIS_GPU_API', 'vulkan')
    state = {'on': False}
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: DisplayInfo(
        name='Stand-in', device=r'\\.\DISPLAY1', hdr_enabled=state['on'], hdr_supported=True,
        max_nits=1000.0, min_nits=0.005, sdr_white_nits=200.0))
    from luxacris.app import PlayerWindow
    log = tmp_path / 'mpv.log'
    original = PlayerWindow.mpv_arguments
    monkeypatch.setattr(PlayerWindow, 'mpv_arguments', lambda self: [*original(self), f'--log-file={log}'])
    player = Player(app, tmp_path, media['video'])
    window = player.window
    display = window.display
    # An off-screen window is offered no HDR10 whatever Windows says, so the checks after a renewal
    # (check_renewal, tested with the fake backend) would make it anew again: not here.
    display.RENEW_RETRIES = 0
    display.RENEW_GAP_S = 0.0      # the two renewals below may come within it
    try:
        player.loaded(media['video'])
        window.backend.set('loop-file', 'inf')
        player.wait(lambda: window.display.target and contexts(log) == 1)
        assert window.render_api() == 'vulkan' and display.setup.mode == 'auto'
        assert display.vo_hdr is False and label(player) is None
        # Windows HDR on (the player's switch or the user's): one new output, the video plays on.
        state['on'] = True
        assert display.reprobe()
        player.wait(lambda: contexts(log) == 2)
        assert label(player) == 'luxacris-renewed-1' and player.query('current-vo') == gpu_api.VIDEO_OUTPUT
        assert display.vo_hdr is True and display.renewals == 1
        before = player.query('time-pos')
        player.wait(lambda: (player.query('time-pos') or 0) > before + 0.5)
        player.wait(lambda: player.query('video-target-params'))
        assert window.local_path and str(window.local_path) == str(media['video'])
        # Auto follows HDR off on the same output, including while paused.
        window.backend.set('pause', True)
        player.wait(lambda: player.query('pause') is True)
        time.sleep(0.3)
        paused_at = player.query('time-pos')
        state['on'] = False
        assert display.reprobe()
        assert display.vo_hdr is False and display.renewals == 1
        assert label(player) == 'luxacris-renewed-1' and contexts(log) == 2
        # Off-screen this output has never shown PQ. HDR on needs a new output even while paused.
        assert player.query('video-target-params')['gamma'] != 'pq'
        state['on'] = True
        assert display.reprobe()
        player.wait(lambda: contexts(log) == 3)
        assert display.vo_hdr is True and display.renewals == 2
        assert label(player) == 'luxacris-renewed-2'
        player.wait(lambda: player.query('video-target-params'))
        assert player.query('pause') is True
        assert player.query('time-pos') == pytest.approx(paused_at, abs=0.1)
        # The same state again: nothing made anew.
        assert not display.reprobe()
        display.poll_hdr()
        time.sleep(0.5)
        app.processEvents()
        assert contexts(log) == 3
        assert not player.errors, player.errors
    finally:
        player.close()


def hlsl(text):
    """Programs Direct3D 11 translated HLSL -> DXBC (FXC), in an mpv log's text."""
    return len(re.findall(r'\[vo/gpu-next/libplacebo\] [^\n]*translating HLSL to DXBC', text))


def shader_objects(text):
    """The cache key and log of each shader mpv loaded or compiled. It logs a save for either.
    Other objects, such as lookup tables, have a key too but no shader source."""
    start = 0
    for saved in re.finditer(r'\[vo/gpu-next\] cache_save_obj: key\(([0-9a-f]+)\)', text):
        entry = text[start:saved.start()]
        start = saved.end()
        if re.search(r'\[vo/gpu-next/libplacebo\] (?:compute|vertex|fragment) shader source:', entry):
            yield saved[1], entry


def test_direct3d_11_follows_windows_hdr_without_a_new_output(app, clips, tmp_path, monkeypatch):
    """Direct3D 11 with Auto (follows_alone): a change of the stand-in's state makes no new context and the
    PQ clip plays on; a state seen before compiles nothing (a renewal compiled about 17 programs again each
    time, 5.5 s of FXC, when its disk cache was not kept). Off-screen the Direct3D 11 target never follows
    (the window has no monitor), so that the swapchain follows by itself is shown on a real display
    (tests/test_hdr_switch_real.py);
    here the check after a change (check_renewal) finds it still SDR and makes the output
    anew, as it would on a display that did not follow: a new context whose programs come back from the
    disk cache, playing on. An HDR format (forced PQ target) renews at once, also paused: the pause and
    the position stay."""
    monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')
    monkeypatch.setattr(backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu' / 'cache')
    state = {'on': False}
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: DisplayInfo(
        name='Stand-in', device=r'\\.\DISPLAY1', hdr_enabled=state['on'], hdr_supported=True,
        max_nits=1000.0, min_nits=0.005, sdr_white_nits=200.0))
    from luxacris.app import PlayerWindow
    log = tmp_path / 'mpv.log'
    original = PlayerWindow.mpv_arguments
    monkeypatch.setattr(PlayerWindow, 'mpv_arguments', lambda self: [*original(self), f'--log-file={log}'])
    player = Player(app, tmp_path, clips['pq'])
    window = player.window
    display = window.display
    display.RENEW_RETRIES = 0           # the check after a change would renew the off-screen output
    display.RENEW_GAP_S = 0.0

    def text():
        return log.read_text(encoding='utf-8', errors='replace') if log.exists() else ''

    def query(prop):
        # FXC holds mpv's replies while it compiles (a cold cache: Restore's programs about 15 s)
        request = window.backend.command('get_property', prop)
        player.wait(lambda: request in player.responses, 120)
        return player.responses[request].get('data')

    def playing_on():
        at = query('time-pos') or 0
        player.wait(lambda: not (at <= (query('time-pos') or 0) <= at + 0.5), 120)    # on, or looped

    try:
        player.loaded(clips['pq'])
        window.backend.set('loop-file', 'inf')
        player.wait(lambda: display.target and 'first video frame after restart shown' in text(), 120)
        assert window.render_api() == 'd3d11' and display.follows_alone()
        # On a slower display Auto may keep 10-bit error diffusion. Exercise the same change to
        # blue noise there as Auto makes when the display renders too often for it.
        if window.output_float32_on:
            window.set_picture({'dither': 'Blue noise'})
        end = time.monotonic() + 30     # Auto Restore turns on about 10 s in: its programs first
        while time.monotonic() < end and not any('rca-' in s for s in query('glsl-shaders') or []):
            app.processEvents()
            time.sleep(0.1)
        playing_on()
        compiled = []
        def snapshot(mark):
            window.backend.command('print-text', mark)
            return log_through(log, mark, player.wait)

        for index, on in enumerate((True, False, True, False)):
            before = len(snapshot(f'HDRFOLLOW begin {index}'))
            state['on'] = on
            assert display.reprobe()
            assert display.vo_hdr is on and display.renewals == 0
            playing_on()
            after = snapshot(f'HDRFOLLOW end {index}')
            assert after.count('Initializing GPU context') == 1 and (query('vo') or [{}])[0].get('label') is None
            compiled.append(hlsl(after[before:]))
        assert compiled[2:] == [0, 0], compiled     # a cold cache compiles each state once, then never
        # The check's renewal: Windows HDR on, the off-screen target still SDR RENEW_CHECK_MS later.
        display.RENEW_RETRIES = 1
        before = len(snapshot('HDRFOLLOW before renewal'))
        state['on'] = True
        assert display.reprobe() and display.renewals == 0
        player.wait(lambda: display.renewals == 1, display.RENEW_CHECK_MS / 1000 + 10)
        context = 'Initializing GPU context'
        player.wait(lambda: 'first video frame after restart shown' in text()[before:].partition(context)[2], 60)
        assert label(player) == 'luxacris-renewed-1' and contexts(log) == 2
        playing_on()  # include frames drawn after the restart in the cache check
        first, renewed = snapshot('HDRFOLLOW renewed').rsplit(context, 1)
        # The depth can arrive before mpv needs its first output texture. The fresh context gives
        # a reference allocation either way: the same size and site must already be at half
        # precision in the old context after the player stops asking for 32-bit stages.
        checking = first.index('output_fbos_float32=yes')
        # the renderer's options reach mpv as a property of their own or among the options of a picture change
        # sent together (set-options, its JSON quoted in the log)
        off = re.search(r'(?:Set property: libplacebo-opts="|\\"libplacebo-opts\\":\\")(?![^"\\]*output_fbos_float32=yes)',
                        first[checking:])
        assert off
        ordinary = first[checking + off.end():]
        def textures(log_slice, fmt):
            pattern = rf'\[vo/gpu-next/libplacebo\] \(Re\)creating (\d+x\d+x0) texture with format {fmt}: (\S+)'
            return set(re.findall(pattern, log_slice))

        half = textures(renewed, 'rgba16hf')
        assert half & textures(ordinary, 'rgba16hf')
        assert not half & textures(ordinary, 'rgba32f')
        known = {key for key, _ in shader_objects(first)}
        # A first-use shader may compile here. Every previously used shader requested again must load.
        reused = [(key, entry) for key, entry in shader_objects(renewed) if key in known]
        assert reused, 'the renewed output used no shader from its first context'
        loaded = set(re.findall(r'cache_load_obj: key\(([0-9a-f]+)\)', renewed))
        assert {key for key, _ in reused} <= loaded
        assert not [key for key, entry in reused if hlsl(entry)]
        # A first-use output pass may translate its vertex/fragment pair. No compute shader is new.
        assert hlsl(renewed) <= 2
        for key, entry in shader_objects(renewed):
            if hlsl(entry):
                assert 'fragment shader source:' in entry and '// pl_shader_dither' in entry, key
        assert str(window.local_path) == str(clips['pq'])
        # An HDR format renews at once (its PQ target hides the swapchain from the check), paused here.
        window.set_display_setup(mode='hdr10')
        assert not display.follows_alone()
        window.backend.set('pause', True)
        player.wait(lambda: query('pause') is True)
        time.sleep(0.3)
        paused_at = query('time-pos')
        state['on'] = False
        assert display.reprobe() and display.renewals == 2
        player.wait(lambda: contexts(log) == 3, 60)
        player.wait(lambda: query('video-target-params'), 60)
        assert query('pause') is True and query('time-pos') == pytest.approx(paused_at, abs=0.1)
        assert not player.errors, player.errors
    finally:
        player.close()


@pytest.mark.parametrize('alone', [True, False])
def test_the_end_of_an_hdr_video_stays_ended(app, clips, tmp_path, monkeypatch, alone):
    """HDR10 leaves a renewal due when the switch turns HDR off at EOF. Auto follows HDR off
    during Up next and plays the next file. The HDR switch and display probe are stand-ins."""
    import shutil
    from PySide6.QtCore import QSettings
    from luxacris import display_mode, local_hdr
    from test_hdr_switch import DEVICE, FakeHdr
    monkeypatch.setenv('LUXACRIS_GPU_API', 'vulkan')
    fake = FakeHdr()
    monkeypatch.setattr(local_hdr, 'SYSTEM', fake)
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: DisplayInfo(
        name='Stand-in', device=DEVICE, hdr_enabled=fake.on[DEVICE], hdr_supported=True,
        max_nits=1000.0, min_nits=0.005, sdr_white_nits=200.0))
    monkeypatch.setattr(display_mode, 'window_device', lambda hwnd: DEVICE)
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('display/hdr_switch', 'on')
    if alone:
        settings.setValue('display/mode', 'hdr10')
    settings.sync()
    clip = clips['pq']
    if alone:
        (tmp_path / 'alone').mkdir()
        clip = Path(shutil.copy(clips['pq'], tmp_path / 'alone' / 'pq.mkv'))
    player = Player(app, tmp_path, clip)
    window = player.window
    display = window.display
    display.RENEW_RETRIES = 0           # an off-screen window gets no HDR10: only the state changes renew
    try:
        player.loaded(clip)
        player.wait(lambda: display.renewals == 1)            # the switch on's
        window.backend.command('seek', 97, 'absolute-percent+exact')
        player.wait(lambda: display.at_end, 10)
        if alone:
            player.wait(lambda: fake.calls[-1] == ('set', DEVICE, False), 5)
            end = time.monotonic() + 9                          # the follow-ups reach 7 s, the poll 3 s
            while time.monotonic() < end:
                app.processEvents()
                time.sleep(0.05)
            assert fake.calls == [('set', DEVICE, True), ('set', DEVICE, False)] and not fake.on[DEVICE]
            assert display.info.hdr_enabled is False and display.vo_hdr is True
            assert display.renewals == 1 and display.renewal_due()
            assert player.query('eof-reached') is True and display.at_end
            assert not local_hdr.marker_for(DEVICE).exists()
        else:
            assert window.up_next_target is not None
            fake.on[DEVICE] = False                             # Windows HDR off meanwhile (Win+Alt+B)
            display.poll_hdr()
            assert display.renewals == 1 and window.up_next_target is not None
            player.wait(lambda: str(window.local_path) == str(clips['sdr']), 30)     # Up next played on
        assert not player.errors, player.errors
    finally:
        window.close()
        player.wait(lambda: window.backend.process.state().name == 'NotRunning', 30)
