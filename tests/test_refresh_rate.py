# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Refresh-rate matching in the Local Player (design 9.2 WP-A) with a fake
display-mode API: nothing here changes the real display (conftest's
NoDisplaySwitch fails any test that reaches the real API)."""
import os
import time
from types import SimpleNamespace

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from luxacris import display_mode, display_probe, local_hdr, local_refresh, player_display
from luxacris.backend import MpvBackend
from luxacris.display_mode import Mode, read_marker, write_marker
from luxacris.display_probe import DisplayInfo
from luxacris.local_refresh import RefreshRateFeature
from luxacris.player_motion import MOTION_WAITING
from step_sliders import pick, slider_names, step_titles as slider_steps
from test_browser import bridge  # noqa: F401
from test_hdr_switch import FakeHdr
from test_local_player import Fake, load, make_window, media, no_display_probe, qapp  # noqa: F401
from test_picture_status import youtube  # noqa: F401

UHD = (3840, 2160, 32)
DESKTOP = Mode(*UHD, 60)
EXACT = {23: 24000 / 1001, 59: 60000 / 1001, 119: 120000 / 1001}
VIDEO = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886', 'primaries': 'bt.709',
         'colormatrix': 'bt.709'}


def rate_steps(window):
    """Pictures per second's steps (the Motion page's slider), highest first."""
    from luxacris.player_ui import picture_rows
    slider = next((r for r in picture_rows(window, 'motion') if r['kind'] == 'slider'), None)
    return list(reversed(slider['steps'])) if slider else []


class FakeModes:
    """Stands in for display_mode.ModeApi; records what a real one would do."""

    def __init__(self, rates=(23, 24, 50, 59, 60), device=r'\\.\DISPLAY1', accept=True):
        self.device = device
        self.available = [Mode(*UHD, hz) for hz in rates] + [Mode(*UHD, 25, interlaced=True)]
        self.mode = {device: DESKTOP}
        self.accept = accept
        self.calls = []
        self.markers = []      # the marker as it was when each switch happened

    def device_for_window(self, hwnd):
        return self.device

    def modes(self, device):
        return list(self.available)

    def current(self, device):
        return self.mode.get(device, DESKTOP)

    def exact_rate(self, device):
        hz = self.mode[device].hz
        return EXACT.get(hz, float(hz))

    def switch(self, device, mode):
        self.calls.append(('switch', device, mode.hz))
        self.markers.append(read_marker(local_refresh.MARKER))
        if self.accept:
            self.mode[device] = mode
        return self.accept

    def restore(self, device):
        self.calls.append(('restore', device))
        self.mode[device] = DESKTOP
        return True


@pytest.fixture
def modes(monkeypatch):
    fake = FakeModes()
    monkeypatch.setattr(local_refresh, 'SYSTEM', fake)
    return fake


def feature_of(window):
    return next(f for f in window.features if isinstance(f, RefreshRateFeature))


def pictures(window, fake, fps, deinterlaced=False, params=VIDEO):
    """mpv's order: at file-loaded the file's rate, a video-params without a frame and deinterlace-active
    false; a turn later the first frame through the filters (video-out-params/pixelformat), after which
    the window asks deinterlace-active, and mpv reports its deinterlacer. Only then is the window's
    picture rate settled (PlayerWindow.picture_rate) and Refresh rate reads it."""
    decoded(window, fps, params)
    filtered(window, fake, deinterlaced)


def decoded(window, fps, params=VIDEO):
    """pictures' first part: up to the first decoded frame's video-params (whose transfer says SDR or HDR, and turns
    Windows HDR on: local_hdr); the picture rate is not settled yet."""
    window._event({'event': 'property-change', 'name': 'container-fps', 'data': fps})
    window._event({'event': 'property-change', 'name': 'video-params', 'data': {'w': 1920, 'h': 1080}})
    window._event({'event': 'property-change', 'name': 'deinterlace-active', 'data': False})
    QTest.qWait(1)
    window._event({'event': 'property-change', 'name': 'video-params', 'data': params})


def filtered(window, fake, deinterlaced=False):
    """pictures' second part: the first frame through the filters and the deinterlacer's report; the rate settles."""
    window._event({'event': 'property-change', 'name': 'video-out-params/pixelformat', 'data': 'nv12'})
    fake.reply(window, 'deinterlace-active', deinterlaced)
    window._event({'event': 'property-change', 'name': 'deinterlace-active', 'data': deinterlaced})
    QTest.qWait(1)


def playing(tmp_path, monkeypatch, files, fps=23.976, policy='same', hold=0, path='Ep 1.mkv', sync=None):
    settings = {'display/refresh_match': policy, 'display/refresh_hold': hold}
    if sync:
        settings['display/refresh_sync'] = sync
    window, fake = make_window(tmp_path, monkeypatch, settings=settings)
    load(window, fake, files[path])
    pictures(window, fake, fps)
    return window, fake, feature_of(window)


def sets(fake, prop):
    return [a[2] for a in fake.named('set_property') if a[1] == prop]


def osd(fake):
    return [a[1] for a in fake.named('show-text')]


@pytest.mark.parametrize('fps, rates, hz', [
    (23.976, (23, 24, 50, 59, 60), 23),
    (30.0, (24, 30, 50, 60), 30),       # the desktop's 60 Hz shows 30p evenly: the display still goes to 30 Hz
    (25.0, (24, 50, 60), 50),           # no 25 Hz mode: the nearest whole multiple
])
def test_a_fresh_install_matches_the_display_in_full_screen(tmp_path, monkeypatch, media, shipped_display_defaults,
                                                            fps, rates, hz):
    """Nothing saved: Match is on for every video in full screen, and reading it saves nothing."""
    assert shipped_display_defaults['match'] == 'same'
    fake_modes = FakeModes(rates=rates)
    monkeypatch.setattr(local_refresh, 'SYSTEM', fake_modes)
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        refresh = feature_of(window)
        assert refresh.policy == 'same' and refresh.row_value() == 'On'
        load(window, fake, files['Ep 1.mkv'])
        pictures(window, fake, fps)
        assert fake_modes.calls == [] and refresh.row_value() == 'On · in full screen'      # windowed: nothing
        refresh.window_state(True, False)
        assert fake_modes.calls == [('switch', fake_modes.device, hz)]
        refresh.window_state(False, False)
        assert fake_modes.calls[-1] == ('restore', fake_modes.device)
        assert not window.settings.contains('display/refresh_match')
    finally:
        window.close()


def test_a_calibration_clip_is_not_matched(tmp_path, monkeypatch, media, shipped_display_defaults):
    """The preparation's clip is not the viewer's video: in full screen too, Match does not switch the display
    for it; a Motion mode's own ask for the display stays (Fit to this GPU measures Motion at the rate it
    will run at); the first video after it is matched."""
    from luxacris import prepare_screen
    modes = FakeModes(rates=(23, 24, 60, 120))
    monkeypatch.setattr(local_refresh, 'SYSTEM', modes)
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        refresh = feature_of(window)
        clip = tmp_path / 'calibration.mkv'
        clip.write_bytes(b'x')
        window.calibrate(prepare_screen.Calibration(clip, '1080p SDR'), lambda ok: None)
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        pictures(window, fake, 23.976)
        refresh.window_state(True, False)
        assert window.calibrating() and window.loaded and refresh.policy == 'same'
        assert modes.calls == [] and (refresh.reason, refresh.why) == ('', '')      # as with Match off
        refresh.why = 'already'             # as Remove judder leaves it where the desktop runs at the clip's rate
        assert not refresh.holds_video_rate()               # Match holds nothing for a clip: Motion hears none
        refresh.why = ''
        monkeypatch.setattr(window, 'motion_asks_display', lambda: True)
        # Partial and Smooth: the highest mode. Remove judder: a whole multiple of the clip's rate, as with
        # Match off (Match's own mode would be the same 23.976 Hz here, so the last case tells them apart)
        for wish, hz in (('highest', 120), ('multiple', 23)):
            monkeypatch.setattr(window, 'motion_wish', lambda speed: wish)
            refresh.motion_changed()
            assert modes.calls[-1] == ('switch', modes.device, hz) and refresh.for_motion, wish
        refresh.restore_mode(quiet=True)
        everything = modes.available
        modes.available = [mode for mode in everything if mode.hz == 60]
        refresh.motion_changed()                            # Remove judder where no multiple exists
        assert refresh.switched is None
        assert refresh.reason.startswith('No whole multiple of 23.976 fps on this display')
        modes.available = everything
        monkeypatch.setattr(window, 'motion_asks_display', lambda: False)
        refresh.motion_changed()
        assert refresh.switched is None and modes.mode[modes.device] == DESKTOP and refresh.reason == ''
        calls = list(modes.calls)
        window.end_calibration(True)
        assert not window.calibrating() and modes.calls == calls
        load(window, fake, files['Ep 1.mkv'])
        pictures(window, fake, 23.976)
        assert modes.calls[len(calls):] == [('switch', modes.device, 23)]
    finally:
        window.close()


def test_a_saved_value_of_another_type_is_no_choice(tmp_path, monkeypatch, media, modes):
    """A list (a hand-edited settings file) for Match or for Sync to the display: the default, not an error."""
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, policy=['same', 'off'],
                                    sync=['audio', 'display-resample'])
    try:
        assert (refresh.policy, refresh.sync) == (local_refresh.MATCH_DEFAULT, local_refresh.SYNC_DEFAULT)
    finally:
        window.close()


@pytest.mark.parametrize('saved, policy', [('same', 'same'), ('off', 'off'), ('always', 'same'), ('', 'same'),
                                           (['off', 'same'], 'same')])
def test_a_saved_match_stays_and_anything_else_is_the_default(tmp_path, monkeypatch, media, modes,
                                                              shipped_display_defaults, saved, policy):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, policy=saved)
    try:
        assert refresh.policy == policy
        refresh.window_state(True, False)
        assert modes.calls == ([('switch', modes.device, 23)] if policy == 'same' else [])
        assert window.settings.value('display/refresh_match') == saved       # what was saved is not rewritten
    finally:
        window.close()


@pytest.mark.parametrize('fresh_install', [False, True])
def test_switched_off_it_never_touches_the_display(tmp_path, monkeypatch, media, request, fresh_install):
    """Saved off in a fresh install, and a test's own player with nothing saved (conftest's default)."""
    if fresh_install:
        request.getfixturevalue('shipped_display_defaults')
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch,
                               settings={'display/refresh_match': 'off'} if fresh_install else None)
    try:
        refresh = feature_of(window)
        assert refresh.policy == 'off' and refresh.hold == 2
        load(window, fake, files['Ep 1.mkv'])
        # NoDisplaySwitch (conftest) raises on any use of the real API.
        refresh.window_state(True, False)
        refresh.screen_changed()
        refresh.window_state(False, False)
        assert not fake.queries('container-fps') and not sets(fake, 'display-fps-override')
        rows = dict((name, value) for name, value, _, _ in window.settings_menu.video_rows())
        assert rows['Refresh rate'] == 'Off' == refresh.row_value()      # its own row on the Video page (11.1)
        main = [name for name, _, _, _ in window.settings_menu.main_rows()]
        assert 'Refresh rate' not in main
        assert main.index('Audio') < main.index('Video') < main.index('HDR')
        # only Sync to the display, on by default, goes to mpv: nothing for the display's mode
        assert refresh.arguments() == ['--video-sync=display-resample']
        assert refresh.load_options(None) == {} and refresh.actions() == []
    finally:
        window.close()


def test_switches_in_full_screen_and_restores_on_leaving(tmp_path, monkeypatch, media, modes):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        assert modes.calls == [] and refresh.switched is None     # windowed: nothing yet
        refresh.window_state(True, False)
        assert modes.calls == [('switch', r'\\.\DISPLAY1', 23)]
        # The marker existed before the switch, naming this process and the desktop mode.
        (marker,) = modes.markers
        assert marker['pid'] == os.getpid() and marker['device'] == r'\\.\DISPLAY1' and marker['original']['hz'] == 60
        assert sets(fake, 'display-fps-override') == [pytest.approx(24000 / 1001)]
        assert 'Refresh rate 23.976 Hz · 23.976 fps video' in osd(fake)
        rows = dict((name, value) for name, value, _, _ in window.settings_menu.video_rows())
        assert rows['Refresh rate'] == 'On · 23.976 Hz' == refresh.row_value()
        main = dict((name, value) for name, value, _, _ in window.settings_menu.main_rows())
        # The HDR row and status no longer carry the rate (design 10 R4).
        assert 'Hz' not in main['HDR'] and 'Refresh rate' not in window.display_status()[1]
        assert refresh.status_line() == 'Now 23.976 Hz for 23.976 fps video · desktop 60 Hz'
        refresh.window_state(True, False)                         # nothing changed: no second switch
        assert len(modes.calls) == 1

        refresh.window_state(False, False)
        assert modes.calls[-1] == ('restore', r'\\.\DISPLAY1') and modes.mode[modes.device] == DESKTOP
        # mpv gets the desktop's rate back (the one the display runs at now, not mpv's own reading)
        assert sets(fake, 'display-fps-override')[-1] == 60.0 and not local_refresh.MARKER.exists()
        assert osd(fake)[-1] == 'Refresh rate restored · 60 Hz' and refresh.switched is None
        assert local_refresh._ACTIVE == {}
    finally:
        window.close()


def test_a_mode_the_driver_reports_otherwise_is_still_restored(tmp_path, monkeypatch, media, modes):
    """A driver may apply a requested mode with another field (here 24 Hz timing for a 23 request): the
    mode Windows reports after the switch is ours too, so leaving full screen still restores the desktop
    mode, as it does for the mode asked for."""
    from dataclasses import replace
    folder, files = media
    asked = modes.switch

    def rounding(device, mode):
        ok = asked(device, mode)
        modes.mode[device] = replace(mode, hz=24) if mode.hz == 23 else mode
        return ok
    monkeypatch.setattr(modes, 'switch', rounding)
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        refresh.window_state(True, False)
        assert modes.calls == [('switch', r'\\.\DISPLAY1', 23)] and modes.mode[modes.device].hz == 24
        refresh.window_state(False, False)
        assert modes.calls[-1] == ('restore', r'\\.\DISPLAY1') and modes.mode[modes.device] == DESKTOP
    finally:
        window.close()


def test_a_restore_that_fails_is_tried_again_when_the_player_closes(tmp_path, monkeypatch, media, modes):
    """The OSD says the rate returns when the player closes: a failed restore is tried again then."""
    folder, files = media
    restore, tries = modes.restore, []

    def refusing_once(device):
        tries.append(device)
        return restore(device) if len(tries) > 1 else False
    monkeypatch.setattr(modes, 'restore', refusing_once)
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        refresh.window_state(True, False)
        refresh.window_state(False, False)
        assert osd(fake)[-1] == 'Could not restore the refresh rate · it returns when the player closes'
        assert modes.mode[modes.device].hz == 23 and refresh.pending
    finally:
        window.close()
    assert len(tries) == 2 and modes.mode[modes.device] == DESKTOP and local_refresh._ACTIVE == {}


@pytest.mark.parametrize('leave', ['minimize', 'close_file', 'other_monitor', 'close', 'quit', 'atexit'])
def test_every_way_out_restores_the_desktop_mode(tmp_path, monkeypatch, media, modes, leave):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        refresh.window_state(True, False)
        assert refresh.switched is not None and local_refresh.MARKER.exists()
        if leave == 'minimize':
            refresh.window_state(True, True)
        elif leave == 'close_file':
            window.close_file()
        elif leave == 'other_monitor':
            modes.device = r'\\.\DISPLAY2'
            window._screen_changed()
        elif leave == 'close':
            window.close()
        elif leave == 'quit':
            window._close_features()              # what aboutToQuit runs
        else:
            local_refresh.restore_all()
        assert ('restore', r'\\.\DISPLAY1') in modes.calls and modes.mode[r'\\.\DISPLAY1'] == DESKTOP
        if leave == 'other_monitor':
            # Still full screen on the new monitor: matched there, with a marker for that one.
            assert modes.calls[-1] == ('switch', r'\\.\DISPLAY2', 23) and refresh.switched.device == r'\\.\DISPLAY2'
            assert read_marker(local_refresh.MARKER)['device'] == r'\\.\DISPLAY2'
        else:
            assert refresh.switched is None and not local_refresh.MARKER.exists()
    finally:
        window.close()


def test_a_screen_change_on_the_same_monitor_keeps_the_switch(tmp_path, monkeypatch, media, modes):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        refresh.window_state(True, False)
        window._screen_changed()                  # Qt re-announcing the screen after the mode change
        assert modes.calls == [('switch', r'\\.\DISPLAY1', 23)] and refresh.switched is not None
    finally:
        window.close()


def test_next_files_reswitch_only_when_their_rate_differs(tmp_path, monkeypatch, media, modes):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        refresh.window_state(True, False)
        load(window, fake, files['Ep 2.mkv'])
        assert refresh.fps_known is False                   # asked again, the switch stays meanwhile
        pictures(window, fake, 23.976024)
        assert modes.calls == [('switch', r'\\.\DISPLAY1', 23)]
        load(window, fake, files['Ep 10.mkv'])
        pictures(window, fake, 50.0)           # straight to the next rate, marker kept
        assert modes.calls[-1] == ('switch', r'\\.\DISPLAY1', 50) and len(modes.markers[-1]) and \
            modes.markers[-1]['original']['hz'] == 60
        load(window, fake, files['Ep 1.mkv'])
        pictures(window, fake, None)           # unknown / VFR: back to the desktop
        assert modes.calls[-1] == ('restore', r'\\.\DISPLAY1') and refresh.switched is None
        assert 'unknown or variable' in refresh.status_line()
        load(window, fake, files['Ep 2.mkv'])
        pictures(window, fake, 60.0)           # the desktop rate already fits
        assert modes.calls[-1] == ('restore', r'\\.\DISPLAY1') and refresh.status_line() == (
            'The display already runs at 60 Hz')
    finally:
        window.close()


def test_a_saved_rate_or_multiple_is_on_and_missing_rates(tmp_path, monkeypatch, media, modes):
    """Match is Off or On; a saved 'Same rate or a multiple' is On, the nearest whole
    multiple where the display has no mode at the video's rate."""
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, fps=25.0, policy='multiple')
    try:
        assert refresh.policy == 'same' and window.settings.value('display/refresh_match') == 'same'
        refresh.window_state(True, False)
        assert modes.calls == [('switch', r'\\.\DISPLAY1', 50)]      # no progressive 25 Hz
        refresh.set_policy('off')
        assert modes.calls[-1][0] == 'restore' and window.settings.value('display/refresh_match') == 'off'
        modes.available = [DESKTOP]
        refresh.set_policy('same')
        assert modes.calls[-1][0] == 'restore' and refresh.status_line() == 'No 25 fps mode on this display'
    finally:
        window.close()


def test_a_refused_mode_leaves_no_marker_and_is_not_retried(tmp_path, monkeypatch, media, modes):
    folder, files = media
    modes.accept = False
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        refresh.window_state(True, False)
        assert modes.calls == [('switch', r'\\.\DISPLAY1', 23)] and modes.markers[0] is not None
        assert not local_refresh.MARKER.exists() and refresh.switched is None
        assert 'Refresh rate: the display refused 23.976 Hz' in osd(fake)
        refresh.window_state(False, False)
        refresh.window_state(True, False)
        assert len(modes.calls) == 1
    finally:
        window.close()


def test_hdr_dropped_by_the_switch_restores_and_refuses_that_rate(tmp_path, monkeypatch, media, modes):
    folder, files = media
    hdr = {'on': True}
    monkeypatch.setattr(display_probe, 'display_info',
                        lambda target=None: DisplayInfo(device=r'\\.\DISPLAY1', hdr_enabled=hdr['on']))
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        refresh.window_state(True, False)
        assert refresh.switched.hdr_before is True
        hdr['on'] = False                           # Windows turned HDR off at 23.976 Hz
        refresh._check_hdr()
        assert modes.calls[-1] == ('restore', r'\\.\DISPLAY1') and refresh.switched is None
        assert osd(fake)[-1] == 'HDR turned off at 23.976 Hz · refresh rate restored'
        settled(window)                             # the restore's own display change: the reason stays
        assert refresh.status_line() == 'HDR turned off at 23.976 Hz, so that rate is not used'
        hdr['on'] = True
        refresh.window_state(False, False)
        refresh.window_state(True, False)
        assert [c for c in modes.calls if c[0] == 'switch'] == [('switch', r'\\.\DISPLAY1', 23)]
        assert refresh.status_line() == '23.976 Hz is not used on this display (see the last message)'
    finally:
        window.close()


def test_hdr_kept_keeps_the_switch(tmp_path, monkeypatch, media, modes):
    folder, files = media
    monkeypatch.setattr(display_probe, 'display_info',
                        lambda target=None: DisplayInfo(device=r'\\.\DISPLAY1', hdr_enabled=True))
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        refresh.window_state(True, False)
        refresh._check_hdr()
        assert refresh.switched is not None and modes.calls == [('switch', r'\\.\DISPLAY1', 23)]
    finally:
        window.close()


def test_another_running_windows_switch_is_left_alone(tmp_path, monkeypatch, media, modes):
    folder, files = media
    # This test process is "the other window": same pid would be ours, so use the parent's.
    other = os.getppid()
    write_marker(local_refresh.MARKER, r'\\.\DISPLAY1', DESKTOP, pid=other)
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        assert local_refresh.MARKER.exists()         # startup did not restore a live owner's switch
        refresh.window_state(True, False)
        assert modes.calls == [] and refresh.status_line() == 'Another player window has changed the refresh rate'
        assert read_marker(local_refresh.MARKER)['pid'] == other
    finally:
        window.close()


def test_a_stale_marker_is_restored_at_start(tmp_path, monkeypatch, media, modes):
    write_marker(local_refresh.MARKER, r'\\.\DISPLAY3', DESKTOP, pid=0x7FFFFFF0, started=1)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        assert modes.calls == [('restore', r'\\.\DISPLAY3')] and not local_refresh.MARKER.exists()
    finally:
        window.close()


def test_playback_waits_while_the_tv_switches(tmp_path, monkeypatch, media, modes):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, hold=2)
    try:
        refresh.window_state(True, False)
        assert sets(fake, 'pause') == [True] and refresh.held
        refresh._release_hold(refresh._hold_token)
        assert sets(fake, 'pause') == [True, False] and not refresh.held
        # A user unpause during the hold wins (and the timer no longer unpauses).
        refresh.window_state(False, False)
        refresh.window_state(True, False)
        assert refresh.held and sets(fake, 'pause') == [True, False, True]
        token = refresh._hold_token
        window.paused = True
        window.toggle_pause()
        assert not refresh.held
        count = len(fake.calls)
        refresh._release_hold(token)
        assert len(fake.calls) == count
    finally:
        window.close()


def test_a_pause_during_the_hold_stays_paused(tmp_path, monkeypatch, media, modes):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, hold=2)
    try:
        refresh.window_state(True, False)
        token = refresh._hold_token
        assert refresh.held and sets(fake, 'pause') == [True]
        window.request_pause()                  # MediaPause, the media session
        assert not refresh.held
        refresh._release_hold(token)
        assert sets(fake, 'pause') == [True, True]
    finally:
        window.close()


def test_restoring_during_the_hold_resumes_playback(tmp_path, monkeypatch, media, modes):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, hold=3)
    try:
        refresh.window_state(True, False)
        refresh.window_state(False, False)
        assert sets(fake, 'pause') == [True, False] and not refresh.held
    finally:
        window.close()


def test_refresh_pages(tmp_path, monkeypatch, media, modes):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/refresh_hold': 3})
    menu = window.settings_menu
    buttons = lambda: {b.accessibleName(): b for b in menu.body.findChildren(QPushButton) if b.accessibleName()}
    try:
        refresh = feature_of(window)
        assert refresh.hold == 3 and refresh.policy == 'off'
        menu.open_page('display')
        assert not any(name.startswith('Refresh rate') for name in buttons())
        menu.main()
        assert not any(name.startswith('Refresh rate') for name in buttons())
        buttons()['Video'].click()
        buttons()['Refresh rate Off'].click()
        assert menu.page == 'refresh' and menu.PARENTS['refresh'] == 'video'    # Back returns to Video
        assert menu.TITLES['refresh'] == 'Refresh rate' and menu.status_note.text().startswith('Off')
        names = buttons()
        assert 'Match the display to the video off' in names
        assert slider_names(menu) == ['Pause while the TV switches 3 s']       # a slider
        assert slider_steps(menu, 'Pause while the TV switches') == ['Off', '1 s', '2 s', '3 s', '5 s']
        assert not {'Same rate (24p → 24 Hz)', 'On'} & set(names)        # one question, a switch
        names['Match the display to the video off'].click()
        assert refresh.policy == 'same' and window.settings.value('display/refresh_match') == 'same'
        assert menu.page == 'refresh'
        assert menu.status_note.text() == 'Switches when a video plays in full screen'
        assert 'refresh_hold' not in menu.TITLES
        pick(menu, 'Pause while the TV switches', '5 s')
        assert refresh.hold == 5 and int(window.settings.value('display/refresh_hold')) == 5
        assert menu.page == 'refresh' and slider_names(menu) == ['Pause while the TV switches 5 s']
        buttons()['Match the display to the video on'].click()
        assert refresh.policy == 'off' and window.settings.value('display/refresh_match') == 'off'
        assert not hasattr(refresh, 'policy_box') and window.advanced is None     # no Advanced window
    finally:
        menu.hide()
        window.close()


def test_a_mode_the_user_chose_meanwhile_is_left_alone(tmp_path, monkeypatch, media, modes):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        refresh.window_state(True, False)
        modes.mode[modes.device] = Mode(*UHD, 50)        # changed in Windows Settings while switched
        refresh.window_state(False, False)
        assert modes.calls == [('switch', r'\\.\DISPLAY1', 23)]      # no reset, no switch back
        assert modes.mode[modes.device] == Mode(*UHD, 50)
        assert refresh.switched is None and not local_refresh.MARKER.exists()
    finally:
        window.close()


def test_a_mode_windows_applied_with_other_fields_is_still_restored(tmp_path, monkeypatch, media, modes):
    folder, files = media
    asked = modes.switch

    def switch(device, mode):           # Windows picks the rate asked for at another colour depth
        ok = asked(device, mode)
        modes.mode[device] = Mode(mode.width, mode.height, 24, mode.hz)
        return ok
    monkeypatch.setattr(modes, 'switch', switch)
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        refresh.window_state(True, False)
        refresh.window_state(False, False)
        assert modes.calls[-1] == ('restore', r'\\.\DISPLAY1') and modes.mode[modes.device] == DESKTOP
        assert refresh.switched is None and not local_refresh.MARKER.exists()
    finally:
        window.close()


def test_a_failed_restore_is_tried_again_at_close(tmp_path, monkeypatch, media, modes):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        refresh.window_state(True, False)
        restore, fails = modes.restore, [True]

        def flaky(device):
            if fails.pop() if fails else False:
                modes.calls.append(('restore', device))
                return False
            return restore(device)
        monkeypatch.setattr(modes, 'restore', flaky)
        refresh.window_state(False, False)
        assert modes.mode[modes.device] != DESKTOP and local_refresh.MARKER.exists()
        assert osd(fake)[-1] == 'Could not restore the refresh rate · it returns when the player closes'
        assert refresh.pending and id(refresh) in local_refresh._ACTIVE
        window.close()
        assert modes.calls[-2:] == [('restore', r'\\.\DISPLAY1')] * 2 and modes.mode[modes.device] == DESKTOP
        assert refresh.pending == [] and not local_refresh.MARKER.exists() and local_refresh._ACTIVE == {}
    finally:
        window.close()


def test_a_failed_reswitch_returns_to_the_desktop_mode(tmp_path, monkeypatch, media, modes):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        refresh.window_state(True, False)
        modes.accept = False
        load(window, fake, files['Ep 2.mkv'])
        pictures(window, fake, 50.0)
        assert modes.calls[-2:] == [('switch', r'\\.\DISPLAY1', 50), ('restore', r'\\.\DISPLAY1')]
        assert modes.mode[modes.device] == DESKTOP and refresh.switched is None
        assert not local_refresh.MARKER.exists() and (r'\\.\DISPLAY1', 50) in refresh.refused
    finally:
        window.close()


class Timers:
    """local_refresh.QTimer stand-in: the test runs the single shots; a timer made as an instance (the sync
    poll's, as Sync to the display is on by default) is kept but never fires."""
    shots = []

    def __init__(self, parent=None):
        self.active = False
        self.timeout = self

    def connect(self, callback):            # timeout.connect
        pass

    def setInterval(self, ms):
        pass

    def setSingleShot(self, single):
        pass

    def start(self):
        self.active = True

    def stop(self):
        self.active = False

    def isActive(self):
        return self.active

    @classmethod
    def singleShot(cls, ms, context, callback):
        cls.shots.append((ms, callback))


def test_after_an_hdr_drop_the_output_follows_windows_again(tmp_path, monkeypatch, media, modes):
    folder, files = media
    hdr = {'on': True}
    monkeypatch.setattr(display_probe, 'display_info',
                        lambda target=None: DisplayInfo(device=r'\\.\DISPLAY1', hdr_enabled=hdr['on']))
    monkeypatch.setattr(local_refresh, 'QTimer', Timers)
    monkeypatch.setattr(Timers, 'shots', [])
    window, fake, refresh = playing(tmp_path, monkeypatch, files)     # Sync to the display on, the default
    held = []
    monkeypatch.setattr(window, 'rca_job_changing', lambda *a, **kw: held.append(True))
    def checks():
        return [shot for shot in Timers.shots
                if getattr(shot[1], 'func', shot[1]) in (refresh._check_hdr, refresh._follow_display)]

    try:
        assert refresh.sync == 'display-resample' and refresh._sync_timer is not None
        Timers.shots.clear()
        refresh.window_state(True, False)
        (ms, check), = checks()
        assert ms == local_refresh.HDR_CHECK_MS
        Timers.shots.clear()
        hdr['on'] = False                     # Windows dropped HDR at 23.976 Hz
        check()
        assert refresh.switched is None and window.display.info.hdr_enabled is False
        assert held == [True]                 # followed at once (SDR now)...
        (ms, later), = checks()
        assert ms == local_refresh.HDR_CHECK_MS
        hdr['on'] = True                      # ...and again once Windows has HDR back after the restore
        later()
        assert window.display.info.hdr_enabled is True and held == [True, True]
        later()                               # nothing new: no further RCA step-aside
        assert held == [True, True]
    finally:
        window.close()


def test_the_same_monitor_reannounced_keeps_rca_running(tmp_path, monkeypatch, media):
    from luxacris import local_app
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    held = []
    monkeypatch.setattr(window, 'rca_job_changing', lambda *a, **kw: held.append(True))
    try:
        load(window, fake, files['Ep 1.mkv'])
        assert window.display.device                       # the GDI name at the last probe
        sent = len(fake.calls)
        window._screen_changed()                           # Qt after a refresh-rate switch
        assert held == [] and len(fake.calls) == sent
        monkeypatch.setattr(display_mode, 'window_device', lambda hwnd: r'\\.\DISPLAY9')
        window._screen_changed()                           # really another monitor
        assert held == [True] and window.display.device == r'\\.\DISPLAY9'
        window._screen_changed()
        assert held == [True]
    finally:
        window.close()


def test_a_monitor_that_cannot_be_named_is_probed_again_not_taken_as_another(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    held, probed = [], []
    monkeypatch.setattr(window, 'rca_job_changing', lambda *a, **kw: held.append(True))
    try:
        load(window, fake, files['Ep 1.mkv'])
        device = window.display.device
        reprobe = window.display.reprobe
        monkeypatch.setattr(window.display, 'reprobe', lambda: probed.append(True) or reprobe())
        monkeypatch.setattr(display_mode, 'window_device', lambda hwnd: '')     # the lookup failed
        window._screen_changed()
        assert probed == [True] and held == [] and window.display.device == device
    finally:
        window.close()


# ---------------------------------------------------------------- Motion's display rate (design 11.17)
@pytest.fixture
def tv(monkeypatch):
    """A TV with 24, 48, 50, 60 and 120 Hz (and 23.976, 59.94, 119.88)."""
    fake = FakeModes(rates=(23, 24, 48, 50, 59, 60, 119, 120))
    monkeypatch.setattr(local_refresh, 'SYSTEM', fake)
    return fake


def test_motion_leaves_a_display_set_outside_the_player(tmp_path, monkeypatch, media, tv):
    """Match off, Smooth: a display already at its highest rate is read again when it changes outside the player
    (switched back to that rate); a mode set outside the player while switched is left as it is: Motion does
    not take the display back with its next rate, and its steps no longer divide the highest one."""
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, policy='off')
    device = tv.device
    try:
        tv.mode[device] = Mode(*UHD, 120)                   # the desktop at the highest rate already
        window.set_picture({'motion': 'Smooth'})
        refresh.window_state(True, False)
        assert tv.calls == [] and refresh.motion_target_hz() == 120.0
        tv.mode[device] = Mode(*UHD, 60)
        settled(window)
        assert tv.calls == [('switch', device, 120)]       # Motion's mode again
        tv.mode[device] = Mode(*UHD, 50)                    # set outside the player while switched
        settled(window)
        assert refresh.switched is None and tv.mode[device].hz == 50
        refresh.motion_changed()                            # what a new display-fps sets off
        refresh.window_state(False, False)
        refresh.window_state(True, False)
        assert tv.calls == [('switch', device, 120)] and refresh.motion_target_hz() is None
        assert window.motion_display_note() == ('The refresh rate was changed outside the player: Motion uses the '
                                                'rate the display runs at.')
        assert refresh.motion_note('even') == refresh.motion_note('partial') == window.motion_display_note()
        refresh.set_policy('same')
        refresh.set_policy('off')                           # the choice changed: Motion's mode again
        assert tv.calls[-1] == ('switch', device, 120)
    finally:
        window.close()


def test_partial_and_smooth_take_the_display_to_its_highest_mode_and_back(tmp_path, monkeypatch, media, tv):
    """Picking Partial or Smooth is the consent: in full screen the display runs at its highest mode while
    Motion is on, whatever Match is, with a one-line notice; it comes back when Motion is off."""
    from luxacris.player_ui import picture_rows
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, policy='off')
    try:
        window.set_picture({'motion': 'Smooth'})
        assert tv.calls == []                                     # windowed: the display is left alone
        refresh.window_state(True, False)
        assert tv.calls == [('switch', r'\\.\DISPLAY1', 120)]
        assert osd(fake)[-1] == 'Refresh rate 120 Hz for Motion · 60 Hz again when Motion is off'
        assert refresh.row_value() == 'Off · 120 Hz for Motion'
        assert refresh.status_line() == 'Now 120 Hz for Motion (Smooth) · desktop 60 Hz'
        assert window.motion_display_hz() == 120.0
        assert window.motion_display_note() == 'The display runs at 120 Hz for Motion; 60 Hz again when Motion is off.'
        rows = [r['title'] for r in rate_steps(window)]
        assert rows == ['120 fps · 5×', '60 fps · 2.5×', '40 fps · 1.7×']
        window.set_picture({'motion': 'Partial', 'motionRate': 60})
        assert tv.calls[-1] == ('switch', r'\\.\DISPLAY1', 120) and len(tv.calls) == 1    # the steps keep the mode
        window.set_picture({'motion': 'Off'})
        assert tv.calls[-1] == ('restore', r'\\.\DISPLAY1') and osd(fake)[-1] == 'Refresh rate restored · 60 Hz'
        # with Match on, Motion's mode takes its place and Match's comes back after
        refresh.set_policy('same')
        assert tv.calls[-1] == ('switch', r'\\.\DISPLAY1', 23)
        window.set_picture({'motion': 'Smooth'})
        assert tv.calls[-1] == ('switch', r'\\.\DISPLAY1', 120) and refresh.row_value() == 'On · 120 Hz for Motion'
        assert osd(fake)[-1] == "Refresh rate 120 Hz for Motion · the video's rate again when Motion is off"
        window.compare.click()                                    # Compare shows the original: Match's rate
        assert tv.calls[-1] == ('switch', r'\\.\DISPLAY1', 23)
        window.compare.click()
        assert tv.calls[-1] == ('switch', r'\\.\DISPLAY1', 120)
        # a cap below this video's lowest step turns Motion off for it: the display goes back
        window.set_picture({'motionRate': 30})
        assert tv.calls[-1] == ('switch', r'\\.\DISPLAY1', 23) and window.motion_wish() is None
        window.set_picture({'motionRate': 0})
        refresh.window_state(False, False)
        assert tv.calls[-1] == ('restore', r'\\.\DISPLAY1') and refresh.switched is None
        assert window.motion_display_hz() is None                 # windowed: the display's own rate (unknown here)
    finally:
        window.close()


def test_60p_gets_partial_and_smooth_only_where_the_display_has_120(tmp_path, monkeypatch, media, tv):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, fps=60.0, policy='off')
    try:
        window.set_picture({'motion': 'Smooth'})
        refresh.window_state(True, False)
        assert tv.calls == [('switch', r'\\.\DISPLAY1', 120)]
        window.set_picture({'motion': 'Off'})
        tv.available = [Mode(*UHD, hz) for hz in (50, 59, 60)]   # a 60 Hz display: no step for 60p
        refresh.highest = None                                   # (its modes are read once per monitor)
        window.set_picture({'motion': 'Smooth'})
        assert tv.calls[-1] == ('restore', r'\\.\DISPLAY1') and window.motion_wish() is None
        assert refresh.switched is None
    finally:
        window.close()


def test_remove_judder_takes_a_whole_multiple_first(tmp_path, monkeypatch, media, tv):
    """Remove judder runs the display at a whole multiple of the video's rate where Match is off (an exact
    one, the highest), and evens out the frames itself only where the display has none."""
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, policy='off')
    try:
        window.set_picture({'motion': 'Remove judder'})
        refresh.window_state(True, False)
        assert tv.calls == [('switch', r'\\.\DISPLAY1', 119)]      # 119.88 Hz: 5 refreshes a frame, exactly
        assert refresh.row_value() == 'Off · 119.88 Hz for Motion'
        window.set_picture({'motion': 'Off'})
        assert tv.calls[-1] == ('restore', r'\\.\DISPLAY1')
        tv.available = [Mode(*UHD, hz) for hz in (50, 60)]
        window.set_picture({'motion': 'Remove judder'})
        assert len(tv.calls) == 2 and refresh.switched is None
        assert refresh.status_line() == ('No whole multiple of 23.976 fps on this display: Remove judder evens out '
                                         'the frames')
        # with Match on, Match's choice stands (the video's rate is a whole multiple)
        tv.available = [Mode(*UHD, hz) for hz in (23, 24, 60, 120)]
        refresh.set_policy('same')
        assert tv.calls[-1] == ('switch', r'\\.\DISPLAY1', 23) and refresh.row_value() == 'On · 23.976 Hz'
    finally:
        window.close()


def test_motion_never_switches_while_its_mode_is_off(tmp_path, monkeypatch, media, tv):
    """Match off and Motion off: full screen switches nothing (the display's modes may be read)."""
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, policy='off')
    try:
        refresh.window_state(True, False)
        window.set_picture({'motionRate': 60})
        assert tv.calls == [] and refresh.switched is None and window.motion_wish() is None
    finally:
        window.close()


def menu_button(window, page, start):
    """The visible button on a menu page whose accessible name starts with `start`."""
    menu = window.settings_menu
    menu.options(page)
    QTest.qWait(1)
    return next(b for b in menu.findChildren(QPushButton)
                if b.isVisibleTo(menu) and b.accessibleName().startswith(start))


def click(window, page, start):
    button = menu_button(window, page, start)
    assert button.isEnabled(), f'{start} is greyed'
    button.click()
    QTest.qWait(1)


def step_titles(window):
    """The steps Pictures per second offers now (its slider shows them once Partial or Smooth is on)."""
    return [step['title'] for step in window.motion_menu()['steps']]


def test_the_steps_follow_the_highest_mode_before_motion_asks_for_it(tmp_path, monkeypatch, media, tv):
    """A 60 Hz desktop on a 120 Hz TV: in full screen the Motion page offers Partial and Smooth for 60p, and 24p
    gets every step of 120 Hz, before any Motion mode is on (the menu, not set_picture)."""
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, fps=60.0, policy='off')
    try:
        refresh.window_state(True, False)
        assert menu_button(window, 'motion', 'Smooth').isEnabled()
        assert menu_button(window, 'motion', 'Partial').isEnabled()
        assert tv.calls == []
        click(window, 'motion', 'Smooth')
        assert window.motion.currentText() == 'Smooth' and tv.calls == [('switch', r'\\.\DISPLAY1', 120)]
        assert step_titles(window) == ['120 fps · 2×']
        click(window, 'post', 'Motion on')          # the switch, Motion's Off
        assert tv.calls[-1] == ('restore', r'\\.\DISPLAY1')
        load(window, fake, files['Ep 2.mkv'])
        pictures(window, fake, 23.976)
        assert step_titles(window) == ['120 fps · 5×', '60 fps · 2.5×', '40 fps · 1.7×']
        refresh.window_state(False, False)      # windowed: the display keeps its rate, the steps divide that
        assert menu_button(window, 'motion', 'Smooth').isEnabled()
    finally:
        window.close()


def test_partial_or_smooth_takes_the_highest_mode_after_match_switched(tmp_path, monkeypatch, media, tv):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, policy='same')
    try:
        refresh.window_state(True, False)
        assert tv.calls == [('switch', r'\\.\DISPLAY1', 23)]
        assert step_titles(window) == ['120 fps · 5×', '60 fps · 2.5×', '40 fps · 1.7×']
        click(window, 'motion', 'Partial')
        assert tv.calls[-1] == ('switch', r'\\.\DISPLAY1', 120) and refresh.for_motion
        assert refresh.status_line() == 'Now 120 Hz for Motion (Partial) · desktop 60 Hz'
        click(window, 'post', 'Motion on')
        assert tv.calls[-1] == ('switch', r'\\.\DISPLAY1', 23) and not refresh.for_motion
    finally:
        window.close()


def test_a_saved_speed_at_the_files_start_picks_the_mode(tmp_path, monkeypatch, media):
    """The rate that counts is the video's times the speed: a saved 1.25x makes 24p a 30 fps video, and the mode
    is picked for it at the file's start; above the display's fastest mode it keeps its rate, frames skipped."""
    fake_modes = FakeModes(rates=(24, 30, 60))
    monkeypatch.setattr(local_refresh, 'SYSTEM', fake_modes)
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/refresh_match': 'same',
                                                                 'display/refresh_hold': 0, 'speed': 1.25})
    try:
        refresh = feature_of(window)
        assert window.speed.value() == 1.25
        refresh.window_state(True, False)
        load(window, fake, files['Ep 1.mkv'])
        pictures(window, fake, 24.0)
        assert fake_modes.calls == [('switch', r'\\.\DISPLAY1', 30)]
        assert refresh.status_line() == 'Now 30 Hz for 24 fps video at 1.25× · desktop 60 Hz'
        load(window, fake, files['Ep 2.mkv'])
        window.speed.setValue(1.5)
        load(window, fake, files['Ep 10.mkv'])
        pictures(window, fake, 59.94)                  # 89.91 fps: above 60 Hz
        assert fake_modes.calls[-1] == ('restore', r'\\.\DISPLAY1') and refresh.switched is None
        assert refresh.status_line() == 'Frames skipped: 89.91 fps on a 60 Hz display'
    finally:
        window.close()


def test_a_speed_change_during_play_never_switches_the_display(tmp_path, monkeypatch, media, tv):
    """Each switch blanks the TV for seconds: a speed change keeps the mode (Match's and Motion's), and the
    status line says when frames are skipped; Motion's steps follow the speed."""
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, fps=24.0, policy='same')
    try:
        refresh.window_state(True, False)
        assert tv.calls == [('switch', r'\\.\DISPLAY1', 24)]
        window.speed.setValue(1.25)
        QTest.qWait(1)
        refresh.evaluate()
        refresh.picture_rate_changed()
        assert tv.calls == [('switch', r'\\.\DISPLAY1', 24)]
        assert refresh.status_line() == 'Frames skipped: 30 fps on a 24 Hz display · desktop 60 Hz'
        window.speed.setValue(1.0)
        click(window, 'motion', 'Smooth')
        assert tv.calls[-1] == ('switch', r'\\.\DISPLAY1', 120)
        calls = len(tv.calls)
        window.speed.setValue(2.5)                    # 60 fps: Smooth's steps are those of 60 fps, the mode stays
        QTest.qWait(1)
        refresh.evaluate()
        assert len(tv.calls) == calls and step_titles(window) == ['120 fps · 2×']
        window.speed.setValue(1.0)
        QTest.qWait(1)
        window.set_picture({'motion': 'Remove judder'})
        assert tv.calls[-1] == ('switch', r'\\.\DISPLAY1', 24)      # with Match on, Match's mode
        calls = len(tv.calls)
        window.speed.setValue(1.25)
        QTest.qWait(1)
        refresh.evaluate()
        assert len(tv.calls) == calls
    finally:
        window.close()


class Desktop:
    """player_display.RATES: the monitor's rate as the test sets it (the desktop's rate changed in Windows'
    settings while the player runs, another monitor)."""

    def __init__(self, hz, exact=None, device=r'\\.\DISPLAY1'):
        self.hz, self.exact, self.device = hz, exact, device

    def device_for_window(self, hwnd):
        return self.device

    def exact_rate(self, device):
        return self.exact

    def current(self, device):
        return Mode(*UHD, self.hz)


def settled(window):
    """A WM_DISPLAYCHANGE, and DISPLAY_CHANGE_MS later the settled change."""
    window.display_message()
    assert window._display_timer.isActive()
    window._display_timer.stop()
    window._display_settled()


def test_a_desktop_rate_change_while_the_player_runs_reaches_mpv_and_motion(tmp_path, monkeypatch, media):
    """mpv's window, embedded in the player's, never hears of a change of the desktop's rate: it kept the rate
    it started with (Remove judder greyed where it is needed, Motion timed for the old rate). Once a display
    change has settled, mpv gets the rate the monitor runs at now, and Motion follows mpv's display-fps.
    Started at 120 Hz, the desktop then at 59.94 Hz, then 120 Hz again."""
    folder, files = media
    desktop = Desktop(120, 120.0)
    monkeypatch.setattr(player_display, 'RATES', desktop)
    window, fake, refresh = playing(tmp_path, monkeypatch, files, fps=24.0, policy='off')
    try:
        window._event({'event': 'property-change', 'name': 'display-fps', 'data': 120.0})    # mpv at its start
        assert 'Remove judder' in window.motion_menu()['why']       # 5 refreshes a frame: no judder to remove
        given = len(sets(fake, 'display-fps-override'))
        desktop.hz, desktop.exact = 59, 60000 / 1001
        settled(window)
        assert sets(fake, 'display-fps-override')[given:] == [pytest.approx(60000 / 1001)]
        window._event({'event': 'property-change', 'name': 'display-fps', 'data': 60000 / 1001})   # mpv takes it
        assert 'Remove judder' not in window.motion_menu()['why']   # 2.5 refreshes a frame: judder
        desktop.hz, desktop.exact = 120, None                       # the exact rate unreadable: Windows' 120
        settled(window)
        assert sets(fake, 'display-fps-override')[-1] == 120.0
        assert len(sets(fake, 'display-fps-override')) == given + 2
    finally:
        window.close()


def test_an_unreadable_rate_leaves_mpv_its_own(tmp_path, monkeypatch, media):
    """Where the monitor's rate cannot be read (conftest's UnknownRate), mpv keeps the rate it reads itself:
    nothing is given to it."""
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, fps=24.0, policy='off')
    try:
        settled(window)
        window._screen_changed()
        assert window.follow_display_rate() is None and not sets(fake, 'display-fps-override')
    finally:
        window.close()


def test_a_restore_gives_mpv_the_rate_the_display_runs_at_now(tmp_path, monkeypatch, media, modes):
    """Undoing a switch resets the display to the desktop's mode in Windows' settings, which may have changed
    while the player ran: mpv gets that rate (mpv's own reading is from its start), and 0, mpv's own reading,
    only where the rate cannot be read."""
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    try:
        refresh.window_state(True, False)
        assert modes.calls == [('switch', r'\\.\DISPLAY1', 23)]
        changed = Mode(*UHD, 50)          # the desktop's rate set to 50 Hz in Windows' settings meanwhile

        def restore(device):
            modes.calls.append(('restore', device))
            modes.mode[device] = changed
            return True
        monkeypatch.setattr(modes, 'restore', restore)
        refresh.window_state(False, False)
        assert modes.calls[-1] == ('restore', r'\\.\DISPLAY1') and refresh.switched is None
        assert sets(fake, 'display-fps-override')[-1] == 50.0
        refresh.window_state(True, False)                 # switched again, from the 50 Hz desktop
        assert modes.calls[-1] == ('switch', r'\\.\DISPLAY1', 23)
        assert sets(fake, 'display-fps-override')[-1] == pytest.approx(24000 / 1001)
        monkeypatch.setattr(modes, 'exact_rate', lambda device: None)
        monkeypatch.setattr(modes, 'device_for_window', lambda hwnd: '')    # the monitor cannot be found
        refresh.restore_mode()
        assert refresh.switched is None and sets(fake, 'display-fps-override')[-1] == 0
    finally:
        window.close()


def test_the_browser_player_follows_the_display_rate_too(youtube, monkeypatch):
    """The browser player's mpv is embedded the same way: a settled display change and a screen change give
    it the monitor's rate."""
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
    desktop = Desktop(59, 60000 / 1001)
    monkeypatch.setattr(player_display, 'RATES', desktop)
    settled(youtube)
    assert youtube.props['display-fps-override'] == pytest.approx(60000 / 1001)
    desktop.device, desktop.hz, desktop.exact = r'\\.\DISPLAY2', 144, None
    monkeypatch.setattr('luxacris.app.display_mode.window_device', lambda hwnd: youtube.display.device)
    youtube._screen_changed()
    assert youtube.props['display-fps-override'] == 144.0
    youtube._closing = True                         # closing: mpv is left alone
    desktop.hz = 60
    assert youtube.follow_display_rate() is None and youtube.props['display-fps-override'] == 144.0
    youtube._closing = False
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: False))
    assert youtube.follow_display_rate() is None    # no mpv: nothing given


def test_the_display_changed_outside_the_player_is_read_again(tmp_path, monkeypatch, media, modes):
    """Another program (or Windows' settings) changes the display's mode while a video plays in full screen.
    Nothing switched (the display already ran at the video's rate): Match's choice is made again. Switched:
    the mode is theirs; the switch is let go without a mode change and nothing is switched on that display
    until the Refresh rate choice changes. Motion's highest rate is read again (another resolution's modes)."""
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, fps=24.0)
    device = modes.device
    try:
        modes.mode[device] = Mode(*UHD, 24)                 # the desktop already at the video's rate
        refresh.window_state(True, False)
        assert modes.calls == [] and refresh.row_value() == 'On · 24 Hz'
        settled(window)                                     # nothing changed: nothing done
        assert modes.calls == [] and refresh.row_value() == 'On · 24 Hz'
        modes.mode[device] = Mode(*UHD, 60)                 # another program: 60 Hz
        settled(window)
        assert modes.calls == [('switch', device, 24)] and refresh.row_value() == 'On · 24 Hz'
        settled(window)                                     # the player's own switch settled: its mode
        assert modes.calls == [('switch', device, 24)] and refresh.switched is not None
        modes.mode[device] = Mode(*UHD, 50)                 # another program again, while switched
        settled(window)
        assert refresh.switched is None and modes.calls == [('switch', device, 24)]     # their mode stays
        assert modes.mode[device].hz == 50 and sets(fake, 'display-fps-override')[-1] == 50.0
        left = 'The refresh rate was changed outside the player (from 24 Hz), so it is left as it is'
        assert refresh.row_value() == '50 Hz · set outside the player' and refresh.status_line() == left
        assert osd(fake)[-1] == 'Refresh rate changed outside the player · left as it is'
        refresh.window_state(False, False)
        refresh.window_state(True, False)                   # full screen again: left as it is
        assert modes.calls == [('switch', device, 24)] and refresh.status_line() == left
        menu = []
        monkeypatch.setattr(refresh, '_refresh_menu', lambda: menu.append(True))
        modes.mode[device] = Mode(*UHD, 59)                 # changed again: the row follows
        settled(window)
        assert modes.calls == [('switch', device, 24)] and menu
        assert refresh.row_value() == '59.94 Hz · set outside the player'
        refresh.set_policy('off')
        refresh.set_policy('same')                          # the choice changed: it is used again
        assert modes.calls[-1] == ('switch', device, 24)
        assert refresh.motion_target_hz() == 60.0           # the highest of the modes
        modes.available.append(Mode(*UHD, 120))
        assert refresh.motion_target_hz() == 60.0           # read once per monitor
        settled(window)
        assert refresh.motion_target_hz() == 120.0
    finally:
        window.close()


def test_a_settled_display_change_reads_nothing_while_refresh_rate_is_idle(tmp_path, monkeypatch, media, modes):
    """Match off with Motion asking nothing, or windowed: a display change reads no display mode. Nor does a
    closing window's."""
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, fps=24.0, policy='off')
    read = []
    monkeypatch.setattr(modes, 'current', lambda device: read.append(device) or DESKTOP)
    try:
        refresh.window_state(True, False)
        settled(window)                                     # full screen, Off
        refresh.window_state(False, False)
        refresh.set_policy('same')
        settled(window)                                     # On, windowed
        assert read == [] and modes.calls == []
        called = []
        monkeypatch.setattr(refresh, 'display_settled', lambda: called.append(True))
        window._closing = True
        window._display_settled()
        window._closing = False
        assert called == []
    finally:
        window.close()


def test_the_players_own_switch_is_never_taken_for_a_change_outside_it(tmp_path, monkeypatch, media, modes):
    """A driver may report the mode it set with another whole rate (the switch's `applied`), settle at the mode
    asked for later, or the mode may not read: the switch holds."""
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files)
    device, switch = modes.device, modes.switch

    def rounding(device, mode):
        ok = switch(device, mode)
        modes.mode[device] = Mode(*UHD, 24)               # 23.976 asked, 24 reported
        return ok
    monkeypatch.setattr(modes, 'switch', rounding)
    try:
        refresh.window_state(True, False)
        assert modes.calls == [('switch', device, 23)] and refresh.switched.applied.hz == 24
        settled(window)
        assert refresh.switched is not None
        modes.mode[device] = Mode(*UHD, 23)                 # the mode asked for, after all
        settled(window)
        assert refresh.switched is not None
        monkeypatch.setattr(modes, 'current', lambda device: None)
        settled(window)
        assert refresh.switched is not None and not refresh.left
    finally:
        window.close()


def motion_running_at(window, hz):
    """The size and display rate Motion's plan needs (mpv's osd-dimensions and display-fps)."""
    window.osd_dimensions = {'w': 1920, 'h': 1080, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
    window.display_fps = hz
    window.apply_picture()


@pytest.mark.parametrize('why', ['too slow', 'size', 'shader', 'linear light'])
def test_the_display_returns_when_motion_is_off_whatever_the_reason(tmp_path, monkeypatch, media, tv, why):
    from luxacris import motion
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, policy='off')
    try:
        refresh.window_state(True, False)
        window.set_picture({'motion': 'Smooth'})
        assert tv.calls == [('switch', r'\\.\DISPLAY1', 120)]
        motion_running_at(window, 120.0)
        assert window.motion_running
        if why == 'too slow':
            window.motion_slow = (1920, 1080, 'smooth', 120.0, 'even')
        elif why == 'size':
            window.osd_dimensions = {'w': 16000, 'h': 9000, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
        elif why == 'shader':
            def refuse(*args, **kwargs):
                raise OSError('disk full')
            monkeypatch.setattr(motion, 'shader_file', refuse)
            window._shader_files.clear()
        else:
            window.display.target_seen({'gamma': 'linear'})
            window.display.target = window.display.signal_report[0]  # a linear-light output
        window.apply_picture()
        assert not window.motion_running and window.motion_status.startswith('Off · ')
        assert tv.calls[-1] == ('restore', r'\\.\DISPLAY1') and refresh.switched is None
    finally:
        window.close()


def test_still_frames_never_switch_the_display(tmp_path, monkeypatch, media, tv):
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, fps=1.0, policy='off')
    try:
        window.set_picture({'motion': 'Smooth'})
        refresh.window_state(True, False)
        assert tv.calls == [] and window.motion_wish() is None
    finally:
        window.close()


def test_remove_judder_in_partials_place_takes_a_whole_multiple(tmp_path, monkeypatch, media):
    """Every step too slow on this GPU: Remove judder stands in, and the display goes to a whole multiple of the
    video's rate as for Remove judder (25p: 100 Hz), not the highest mode."""
    fake_modes = FakeModes(rates=(50, 60, 100, 120))
    monkeypatch.setattr(local_refresh, 'SYSTEM', fake_modes)
    folder, files = media
    window, fake, refresh = playing(tmp_path, monkeypatch, files, fps=25.0, policy='off')
    try:
        refresh.window_state(True, False)
        window.set_picture({'motion': 'Partial'})
        assert fake_modes.calls == [('switch', r'\\.\DISPLAY1', 120)]
        motion_running_at(window, 120.0)
        assert window.motion_runs.step.rate == 120.0
        window.motion_slow = (1920, 1080, 'partial', 120.0, 40.0)     # 40 fps, the lowest step, too slow
        window.apply_picture()
        assert window.motion_runs.level == 'even' and window.motion_wish() == 'multiple'
        assert fake_modes.calls[-1] == ('switch', r'\\.\DISPLAY1', 100)
        motion_running_at(window, 100.0)                             # the record holds at the new rate
        assert window.motion_status == ('Not needed · every frame is already shown for the same time '
                                        '(Partial too slow on this GPU)')
        assert fake_modes.calls[-1] == ('switch', r'\\.\DISPLAY1', 100)
    finally:
        window.close()


@pytest.mark.parametrize('fps, speed, line, row', [
    (24.0, 1.1, 'No 26.4 fps mode on this display (24 fps at 1.1×)', '60 Hz · no 26.4 mode'),
    (24.0, 1.5, 'No 36 fps mode on this display (24 fps at 1.5×)', '60 Hz · no 36 mode'),
    (50.0, 1.25, 'Frames skipped: 62.5 fps on a 60 Hz display', 'On · frames skipped'),
])
def test_a_known_rate_without_a_mode_says_so_on_the_row_and_the_page(tmp_path, monkeypatch, media, tv, fps, speed,
                                                                      line, row):
    """At a speed other than 1x the rate is known even where it is no nominal one: no mode for it (named with the
    rate it came from), and frames skipped while it is faster than the display; the row and the status line say
    the same. Back at 1x during play nothing is skipped any more, and the display does not switch."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/refresh_match': 'same',
                                                                 'display/refresh_hold': 0, 'speed': speed})
    try:
        refresh = feature_of(window)
        refresh.window_state(True, False)
        load(window, fake, files['Ep 1.mkv'])
        pictures(window, fake, fps)
        assert tv.calls == [] and refresh.switched is None
        assert refresh.status_line() == line and refresh.row_value() == row
        window.speed.setValue(1.0)
        QTest.qWait(1)
        refresh.evaluate()
        rate = f'{fps * speed:g}'
        assert tv.calls == [] and refresh.switched is None
        assert refresh.status_line() == f'No {rate} fps mode on this display ({fps:g} fps at {speed:g}×)'
        assert refresh.row_value() == f'60 Hz · no {rate} mode'
    finally:
        window.close()


# ---------------------------------------------------------------- Even motion at faster speeds (Match's mode)
def faster_at_match(tmp_path, monkeypatch, files, chain_off=True):
    """24p held at 24 Hz by Match in full screen, a video Motion's frames-faster forms read (two planes), its build
    marks; the default chain's Deband and Chroma off unless `chain_off` is False."""
    window, fake, refresh = playing(tmp_path, monkeypatch, files, fps=24.0, policy='same')
    monkeypatch.setattr(window, '_motion_next_frames', lambda: True)
    if chain_off:
        window.set_picture({'deband': False})
        window.change_rescale('chroma', 'spline36')
    refresh.window_state(True, False)
    QTest.qWait(1)
    window.video_params = {**VIDEO, 'pixelformat': 'nv12', 'colorlevels': 'limited'}
    motion_running_at(window, 24.0)
    return window, fake, refresh


def faster(window, speed):
    window.speed.setValue(speed)
    QTest.qWait(1)
    window.apply_picture()
    QTest.qWait(1)


def test_a_faster_speed_at_matchs_mode_uses_every_frame_and_never_switches(tmp_path, monkeypatch, media, tv):
    folder, files = media
    window, fake, refresh = faster_at_match(tmp_path, monkeypatch, files)
    try:
        assert tv.calls == [('switch', r'\\.\DISPLAY1', 24)] and refresh.holds_video_rate()
        assert window._motion_level() == 'off' and not window.motion_running
        faster(window, 1.5)
        assert window.motion_running and window.motion_status == 'Every frame used · 36 fps on 24 Hz'
        assert window.picture_values()['motion'] == 'Every frame used'
        assert refresh.skipped() == '' and refresh.row_value() == 'On · 24 Hz'
        assert refresh.status_line() == 'Now 24 Hz for 24 fps video · desktop 60 Hz'
        faster(window, 2.5)                                  # 2 to 4 frames a refresh: the over form
        from luxacris import motion
        assert window.motion_running and window.motion_runs.faster == motion.OVER2
        faster(window, 2.0)                                  # a whole ratio: mpv's skipping
        assert not window.motion_running and refresh.row_value() == 'On · 24 Hz · frames skipped'
        faster(window, 1.0)
        assert not window.motion_running and refresh.row_value() == 'On · 24 Hz'
        assert tv.calls == [('switch', r'\\.\DISPLAY1', 24)]          # no speed ever switched the display
        # the switch: off, frames are skipped again; on, every frame again; saved
        faster(window, 1.5)
        refresh.set_every_frame(False)
        QTest.qWait(1)
        assert not window.motion_running and window.motion_status == 'Off'
        assert refresh.row_value() == 'On · 24 Hz · frames skipped'
        assert refresh.settings.value('display/refresh_every_frame') in (False, 'false')
        refresh.set_every_frame(True)
        QTest.qWait(1)
        assert window.motion_running
        # leaving full screen: the desktop's rate, Motion off as chosen
        refresh.window_state(False, False)
        QTest.qWait(1)
        assert tv.calls[-1][0] == 'restore' and not window.motion_running and window.motion_status == 'Off'
    finally:
        window.close()


def test_with_the_default_chain_every_frame_is_used(tmp_path, monkeypatch, media, tv):
    """Deband and Chroma run by default: the frames mpv skips reach the form through them (libplacebo 0021), so it
    uses every frame and Refresh rate says no frame is skipped."""
    folder, files = media
    window, fake, refresh = faster_at_match(tmp_path, monkeypatch, files, chain_off=False)
    try:
        window._video_format_changed(force=True)
        faster(window, 1.5)
        assert window.motion_running and window.motion_status == 'Every frame used · 36 fps on 24 Hz'
        assert refresh.skipped() == '' and refresh.row_value() == 'On · 24 Hz'
    finally:
        window.close()


def test_motion_takes_no_part_without_matchs_hold(tmp_path, monkeypatch, media, tv):
    """Match off, or Partial or Smooth chosen (the display at its highest mode for them): no form at Match's mode."""
    folder, files = media
    window, fake, refresh = faster_at_match(tmp_path, monkeypatch, files)
    try:
        refresh.set_policy('off')
        QTest.qWait(1)
        assert not refresh.holds_video_rate()
        faster(window, 1.5)
        assert not window.motion_running and window.motion_status == 'Off'
        refresh.set_policy('same')
        QTest.qWait(1)
        assert refresh.holds_video_rate()
        click(window, 'motion', 'Smooth')
        QTest.qWait(1)
        assert tv.calls[-1] == ('switch', r'\\.\DISPLAY1', 120) and not refresh.holds_video_rate()
    finally:
        window.close()


def test_the_refresh_page_has_the_every_frame_switch(tmp_path, monkeypatch, media, tv):
    folder, files = media
    window, fake, refresh = faster_at_match(tmp_path, monkeypatch, files)
    menu = window.settings_menu
    buttons = lambda: {b.accessibleName(): b for b in menu.body.findChildren(QPushButton) if b.accessibleName()}
    try:
        menu.open_page('refresh')
        buttons()['Even motion at faster speeds on'].click()
        assert not refresh.every_frame and menu.page == 'refresh'
        assert 'Even motion at faster speeds off' in buttons()
        refresh.set_policy('off')
        greyed = buttons()['Even motion at faster speeds off Needs Match on']      # only with Match on, saying why
        assert not greyed.isEnabled() and greyed.toolTip() == local_refresh.NEEDS_MATCH
    finally:
        menu.hide()
        window.close()


def test_a_display_already_at_the_videos_mode_holds_it_too(tmp_path, monkeypatch, media, tv):
    folder, files = media
    tv.mode[tv.device] = Mode(*UHD, 24)
    window, fake, refresh = faster_at_match(tmp_path, monkeypatch, files)
    try:
        assert tv.calls == [] and refresh.why == 'already' and refresh.holds_video_rate()
        faster(window, 1.5)
        assert window.motion_running and window.motion_status == 'Every frame used · 36 fps on 24 Hz'
        assert tv.calls == []
    finally:
        window.close()


def test_the_next_file_is_not_held_at_the_last_ones_mode(tmp_path, monkeypatch, media, tv):
    """Until the next file's own rate is known the hold ends: no form runs for it on the last file's mode."""
    folder, files = media
    window, fake, refresh = faster_at_match(tmp_path, monkeypatch, files)
    try:
        faster(window, 1.5)
        assert window.motion_running
        load(window, fake, files['Ep 2.mkv'])
        assert not refresh.fps_known and not refresh.holds_video_rate() and not refresh._held
        QTest.qWait(5)
        assert not window.motion_running
    finally:
        window.close()


def test_a_restore_ends_the_hold_and_the_forms(tmp_path, monkeypatch, media, tv):
    folder, files = media
    window, fake, refresh = faster_at_match(tmp_path, monkeypatch, files)
    try:
        faster(window, 1.5)
        assert window.motion_running
        refresh.restore_mode(quiet=True)
        QTest.qWait(5)
        assert not refresh.holds_video_rate() and not window.motion_running
        refresh._held = True                                  # as if a hold were still heard
        refresh.file_closed()
        assert not refresh._held
    finally:
        window.close()


# ------------------------------------------------------------------ Windows HDR changed by the player while switched
HDR_VIDEO = {**VIDEO, 'pixelformat': 'yuv420p10', 'gamma': 'pq', 'primaries': 'bt.2020', 'colormatrix': 'bt.2020-ncl'}
PUT_BACK = ('Player: the display went back to 60 Hz as Windows HDR was turned {} (from {}); the refresh rate is '
            'chosen again')
PUT_BACK_ENDED = ('Player: the display went back to 60 Hz as Windows HDR was turned off (from 23.976 Hz); the video '
                  'has ended, so it is not switched again')


@pytest.fixture
def clock(monkeypatch):
    """local_refresh's time.monotonic, moved by the test (`clock.t`, seconds)."""
    now = SimpleNamespace(t=1000.0)
    monkeypatch.setattr(local_refresh, 'time', SimpleNamespace(monotonic=lambda: now.t))
    return now


@pytest.fixture
def rechecks(monkeypatch):
    """The HDR checks local_refresh schedules (its QTimer.singleShot of _check_hdr, for the switch then held), kept
    as (ms, check) for the test to run when the clock says so; any other single shot as usual."""
    from PySide6.QtCore import QTimer
    seen = []

    class Timer(QTimer):
        @staticmethod
        def singleShot(ms, *args):
            if getattr(getattr(args[-1], 'func', args[-1]), '__name__', None) == '_check_hdr':
                seen.append((ms, args[-1]))
            else:
                QTimer.singleShot(ms, *args)

    monkeypatch.setattr(local_refresh, 'QTimer', Timer)
    return seen


def read_again(refresh, clock, rechecks):
    """The HDR check the player scheduled last, run once its time has come: the re-read HDR_READ_S after the
    player's HDR request."""
    ms, check = rechecks.pop()
    assert check.func == refresh._check_hdr and ms > 0
    clock.t += ms / 1000
    assert clock.t >= refresh._hdr_request[2] + local_refresh.HDR_READ_S
    check()


def reported(window, refresh, clock, at):
    """Windows reports a display change `at` seconds after the player's last HDR change, and DISPLAY_CHANGE_MS
    later the change has settled (the window's own wait)."""
    clock.t = refresh._hdr_request[2] + at
    window.display_message()
    assert window._display_timer.isActive()
    window._display_timer.stop()
    clock.t += window.DISPLAY_CHANGE_MS / 1000
    window._display_settled()


class ResettingHdr(FakeHdr):
    """Windows HDR (local_hdr.SYSTEM) of a display whose HDR change puts a temporary mode back at the desktop's: seen
    on a TV turning HDR on at 23.976 Hz (its desktop rate read again as the request returned), taken to be so for
    off too. `late`: the mode goes back only after the request has returned (catch_up); `resets` False: a display
    that keeps its mode. local_refresh's HDR reading (display_probe.display_info) reads this state, or after
    `lag()` the state as it was then, until catch_up (a display whose reading follows late)."""

    def __init__(self, modes, monkeypatch, late=False, resets=True):
        super().__init__(device=modes.device)
        self.modes, self.late, self.resets, self.due, self.read = modes, late, resets, False, None
        monkeypatch.setattr(local_hdr, 'SYSTEM', self)
        monkeypatch.setattr(display_probe, 'display_info', lambda target=None: DisplayInfo(
            device=self.device, hdr_enabled=(self.read or self.on)[self.device]))

    def lag(self):
        self.read = dict(self.on)

    def set_hdr(self, device, on):
        before = self.on.get(device)
        ok = super().set_hdr(device, on)
        if ok and before != on and self.resets and self.modes.mode.get(device, DESKTOP) != DESKTOP:
            if self.late:
                self.due = True
            else:
                self.modes.mode[device] = DESKTOP
        return ok

    def catch_up(self):
        self.read = None
        if self.due:
            self.due, self.modes.mode[self.device] = False, DESKTOP


def both(tmp_path, monkeypatch, files, modes, params=VIDEO, policy='same', **display):
    """A file playing in full screen with Match (policy) and Turn on Windows HDR for HDR video on: the window, the
    mpv fake, Refresh rate and the display's HDR (ResettingHdr)."""
    hdr = ResettingHdr(modes, monkeypatch, **display)
    settings = {'display/refresh_match': policy, 'display/refresh_hold': 0, 'display/hdr_switch': 'on'}
    window, fake = make_window(tmp_path, monkeypatch, settings=settings)
    refresh = feature_of(window)
    refresh.window_state(True, False)
    load(window, fake, files['Ep 1.mkv'])
    pictures(window, fake, 23.976, params=params)
    return window, fake, refresh, hdr


def held_at(refresh, modes, hz, hdr):
    """The switch the player holds is the mode the display runs, with HDR as the player set it, and its marker
    names the desktop's mode."""
    switch = refresh.switched
    assert switch is not None and switch.mode.hz == hz == modes.mode[modes.device].hz and switch.hdr_before is hdr
    marker = read_marker(local_refresh.MARKER)
    assert marker['pid'] == os.getpid() and marker['original']['hz'] == DESKTOP.hz and not refresh.left


def late_hdr_frame(window):
    """The video's frames turn out HDR after its rate was matched (local_hdr turns Windows HDR on)."""
    window._event({'event': 'property-change', 'name': 'video-params', 'data': HDR_VIDEO})


def test_hdr_turned_on_for_a_late_hdr_frame_switches_the_rate_again(tmp_path, monkeypatch, media, modes):
    """Matched at 23.976 Hz as SDR, then the video's frames say HDR: Windows HDR on put the display back at the
    desktop's 60 Hz; the player reads the mode again and switches it back, so the switch, the row, mpv's display
    rate and the marker are the display's; the display's settling after it is the player's own switch."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes)
    try:
        assert modes.calls == [('switch', modes.device, 23)] and hdr.calls == []
        late_hdr_frame(window)
        assert hdr.calls == [('set', modes.device, True)]
        assert modes.calls == [('switch', modes.device, 23)] * 2
        held_at(refresh, modes, 23, True)
        assert sets(fake, 'display-fps-override')[-1] == pytest.approx(24000 / 1001)
        assert refresh.row_value() == 'On · 23.976 Hz'
        assert PUT_BACK.format('on', '23.976 Hz') in window.backend.last_log
        settled(window)
        assert modes.calls == [('switch', modes.device, 23)] * 2 and refresh.row_value() == 'On · 23.976 Hz'
        held_at(refresh, modes, 23, True)
    finally:
        window.close()


def test_a_mode_unread_after_an_hdr_change_keeps_the_switch_until_it_reads(tmp_path, monkeypatch, media, modes):
    """Windows HDR turned on while switched, and the display's mode cannot be read just then: nothing says the switch
    is gone, so it is kept, with HDR as the player set it; once the display has settled the mode reads back at the
    desktop's, and the switch is made again."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes)
    current = modes.current
    try:
        monkeypatch.setattr(modes, 'current', lambda device: None)
        late_hdr_frame(window)
        assert hdr.calls == [('set', modes.device, True)] and modes.calls == [('switch', modes.device, 23)]
        assert refresh.switched.mode.hz == 23 and refresh.switched.hdr_before is True
        monkeypatch.setattr(modes, 'current', current)
        settled(window)
        assert modes.calls == [('switch', modes.device, 23)] * 2
        held_at(refresh, modes, 23, True)
    finally:
        window.close()


def test_a_switch_that_cannot_be_made_again_after_hdr_says_why(tmp_path, monkeypatch, media, modes):
    """Windows HDR put the display back and the display refuses the rate when it is asked again: nothing is held,
    no marker is left, mpv gets the rate the display runs at, and the row and the page say why (off means off)."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes)
    try:
        modes.accept = False
        late_hdr_frame(window)
        assert modes.calls == [('switch', modes.device, 23)] * 2 and modes.mode[modes.device] == DESKTOP
        assert refresh.switched is None and not local_refresh.MARKER.exists()
        assert sets(fake, 'display-fps-override')[-1] == 60.0
        assert refresh.row_value() == '60 Hz · 23.976 Hz refused'
        assert refresh.status_line() == 'The display refused 23.976 Hz'
        assert 'Refresh rate: the display refused 23.976 Hz' in osd(fake)
    finally:
        window.close()


@pytest.mark.parametrize('fps, hz', [(23.976, 23), (50.0, 50)])
def test_the_next_file_turning_hdr_on_gets_its_own_switch_only(tmp_path, monkeypatch, media, modes, fps, hz):
    """An SDR film at 23.976 Hz, then an HDR film in the queue: the last file's switch stays until the next one's rate
    settles, and Windows HDR, turned on at the next one's first frame, put the display back as the request returned.
    The switch is let go there (no marker, mpv at the display's 60 Hz, the row waiting for the rate) and the next
    file's rate takes one switch from the desktop's mode (a reset reported after that switch takes one more:
    test_a_reset_after_the_next_files_switch_switches_it_again)."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes)
    try:
        assert modes.calls == [('switch', modes.device, 23)]
        load(window, fake, files['Ep 2.mkv'])
        decoded(window, fps, HDR_VIDEO)
        assert hdr.calls == [('set', modes.device, True)] and modes.mode[modes.device] == DESKTOP
        assert refresh.switched is None and not local_refresh.MARKER.exists() and local_refresh._ACTIVE == {}
        assert sets(fake, 'display-fps-override')[-1] == 60.0 and refresh.row_value() == 'On · …'
        filtered(window, fake)
        assert modes.calls == [('switch', modes.device, 23), ('switch', modes.device, hz)]
        held_at(refresh, modes, hz, True)
        settled(window)
        held_at(refresh, modes, hz, True)
    finally:
        window.close()


@pytest.mark.parametrize('motion, hz, rate', [('Smooth', 120, '120 Hz'), ('Partial', 120, '120 Hz'),
                                               ('Remove judder', 119, '119.88 Hz')])
def test_motions_own_switch_is_made_again_after_hdr_put_it_back(tmp_path, monkeypatch, media, tv, motion, hz, rate):
    """Match off, Motion switched the display in full screen (its highest rate, or Remove judder's whole multiple);
    HDR frames then turn Windows HDR on, which put the display back: Motion's switch is made again."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, tv, policy='off')
    try:
        window.set_picture({'motion': motion})
        assert tv.calls == [('switch', tv.device, hz)] and refresh.for_motion
        late_hdr_frame(window)
        assert hdr.calls == [('set', tv.device, True)] and tv.calls == [('switch', tv.device, hz)] * 2
        held_at(refresh, tv, hz, True)
        assert refresh.for_motion and refresh.row_value() == f'Off · {rate} for Motion'
        assert sets(fake, 'display-fps-override')[-1] == pytest.approx(EXACT.get(hz, float(hz)))
    finally:
        window.close()


@pytest.mark.parametrize('late', [False, True], ids=['as the request returns', 'later'])
def test_hdr_turned_off_at_the_end_lets_the_switch_go(tmp_path, monkeypatch, media, modes, late):
    """An HDR film: Windows HDR on first, then the rate (the display keeps both). At its end, with nothing next,
    Windows HDR goes off while the switch stays, and it put the display back (as the request returned, or later):
    the switch is let go and not made again for a video that has ended (closing it would undo that at once), so the
    display goes through one change. Played on (a seek back), HDR comes on again and then the rate, one switch."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, params=HDR_VIDEO, late=late)
    try:
        assert hdr.calls == [('set', modes.device, True)] and modes.calls == [('switch', modes.device, 23)]
        held_at(refresh, modes, 23, True)
        window.autoplay_next = False
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert hdr.calls[-1] == ('set', modes.device, False) and refresh.ended
        if late:
            hdr.catch_up()
            settled(window)
        assert modes.calls == [('switch', modes.device, 23)] and modes.mode[modes.device] == DESKTOP
        assert refresh.switched is None and not local_refresh.MARKER.exists() and local_refresh._ACTIVE == {}
        assert PUT_BACK_ENDED in window.backend.last_log and refresh.row_value() == 'On · 60 Hz'
        assert sets(fake, 'display-fps-override')[-1] == 60.0
        window.close_file()
        assert modes.calls == [('switch', modes.device, 23)] and modes.mode[modes.device] == DESKTOP
    finally:
        window.close()


def test_a_video_played_on_after_its_end_is_switched_again_after_hdr(tmp_path, monkeypatch, media, modes):
    """The switch let go at the end (Windows HDR off put the display back), then the video plays on: Windows HDR is
    turned on again first and the rate after it, so the display holds both with one switch."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, params=HDR_VIDEO)
    try:
        window.autoplay_next = False
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert refresh.switched is None and modes.calls == [('switch', modes.device, 23)]
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': False})
        assert hdr.calls[-1] == ('set', modes.device, True) and len(modes.calls) == 1
        QTest.qWait(5)
        assert modes.calls == [('switch', modes.device, 23)] * 2
        held_at(refresh, modes, 23, True)
        assert refresh.row_value() == 'On · 23.976 Hz'
    finally:
        window.close()


def eof(window, data):
    window._event({'event': 'property-change', 'name': 'eof-reached', 'data': data})


def test_the_choice_made_again_switches_nothing_once_the_window_closed(tmp_path, monkeypatch, media, modes):
    """The switch let go at the video's end (Windows HDR off put the display back); the video plays on and the
    window closes before the choice made again runs (queued at eof-reached False): nothing is switched, no marker
    comes back, and the display stays at the desktop's mode."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, params=HDR_VIDEO)
    try:
        window.autoplay_next = False
        eof(window, True)
        assert refresh.switched is None and refresh._replay_choice and modes.calls == [('switch', modes.device, 23)]
        eof(window, False)
        window.close()
        QTest.qWait(10)
        assert modes.calls[:1] == [('switch', modes.device, 23)] and ('switch', modes.device, 23) not in modes.calls[1:]
        assert modes.mode[modes.device] == DESKTOP and refresh.switched is None
        assert not local_refresh.MARKER.exists() and local_refresh._ACTIVE == {}
    finally:
        local_refresh.restore_all()
        window.close()


def test_at_the_end_again_in_the_same_turn_the_choice_waits_for_the_video_to_play_on(tmp_path, monkeypatch, media,
                                                                                     modes):
    """The switch let go at the video's end; mpv then reports eof-reached False and True in one read (a seek that
    lands at the end again): nothing is switched at the end, and once the video plays on (a seek back) Windows HDR
    and then the rate come back, one switch."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, params=HDR_VIDEO)
    try:
        window.autoplay_next = False
        eof(window, True)
        eof(window, False)
        eof(window, True)
        QTest.qWait(5)
        assert refresh.switched is None and modes.calls == [('switch', modes.device, 23)] and refresh._replay_choice
        eof(window, False)
        QTest.qWait(5)
        assert modes.calls == [('switch', modes.device, 23)] * 2 and hdr.calls[-1] == ('set', modes.device, True)
        held_at(refresh, modes, 23, True)
        assert not refresh._replay_choice
    finally:
        window.close()


def test_a_late_reset_at_the_end_with_up_next_leaves_the_next_file_one_switch(tmp_path, monkeypatch, media, modes):
    """An SDR film at 23.976 Hz whose frames turn out HDR, on a display whose mode goes back only after Windows HDR's
    request returned; the video ends, the next file up next (Windows HDR stays on), before the reset is read: the
    switch is let go and not made again for the ended video, and the next file at 50 fps gets one switch from the
    desktop's mode."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, late=True)
    try:
        late_hdr_frame(window)
        assert hdr.calls == [('set', modes.device, True)] and hdr.due
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert window.up_next_target is not None and refresh.ended and hdr.calls == [('set', modes.device, True)]
        hdr.catch_up()
        settled(window)
        assert modes.calls == [('switch', modes.device, 23)] and refresh.switched is None
        assert 'the video has ended, so it is not switched again' in window.backend.last_log
        load(window, fake, files['Ep 2.mkv'])
        decoded(window, 50.0, HDR_VIDEO)
        filtered(window, fake)
        assert modes.calls == [('switch', modes.device, 23), ('switch', modes.device, 50)]
        held_at(refresh, modes, 50, True)
    finally:
        window.close()


@pytest.mark.parametrize('lagging', [False, True], ids=['read at once', 'read late'])
def test_hdr_turned_off_by_the_player_soon_after_a_switch_is_no_drop(tmp_path, monkeypatch, media, modes, lagging):
    """An HDR film switched with Windows HDR on; the output set to SDR turns HDR off, which put the display back: the
    switch is made again with HDR off as the player set it, and the HDR check after it reads no drop, also where the
    display's reading still says HDR on."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, params=HDR_VIDEO)
    try:
        if lagging:
            hdr.lag()
        window.set_display_setup(mode='sdr')
        assert hdr.calls[-1] == ('set', modes.device, False) and modes.calls == [('switch', modes.device, 23)] * 2
        held_at(refresh, modes, 23, False)
        assert PUT_BACK.format('off', '23.976 Hz') in window.backend.last_log
        refresh._check_hdr()
        hdr.catch_up()
        refresh._check_hdr()
        held_at(refresh, modes, 23, False)
        assert refresh.refused == set()
    finally:
        window.close()


@pytest.mark.parametrize('case', ['late HDR frame', 'next file at another rate', 'switch made again'])
def test_a_late_hdr_reading_after_the_players_hdr_on_is_no_drop(tmp_path, monkeypatch, media, modes, clock, rechecks,
                                                                 case):
    """Windows took the player's HDR on while switched, and the display's HDR reading (the HDR check's) follows only
    later, as a TV's does (1-5 s): the HDR check 2 s after the switch reads off then, which is no drop yet; read
    again once HDR_READ_S has passed, HDR reads on and the rate is kept. A late HDR frame on a display that keeps
    its mode; the next file in a queue, HDR, at another rate; and a switch made again after HDR put the mode back."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, resets=case == 'switch made again')
    try:
        hdr.lag()                                                   # the display still reads HDR off
        if case == 'next file at another rate':
            load(window, fake, files['Ep 2.mkv'])
            decoded(window, 50.0, HDR_VIDEO)
            filtered(window, fake)
            hz = 50
        else:
            late_hdr_frame(window)
            hz = 23
        calls = list(modes.calls)
        assert hdr.on[modes.device] is True and refresh._hdr() is False
        held_at(refresh, modes, hz, True)
        clock.t += local_refresh.HDR_CHECK_MS / 1000
        refresh._check_hdr()
        held_at(refresh, modes, hz, True)
        assert refresh.refused == set() and modes.calls == calls
        hdr.catch_up()
        scheduled = len(rechecks)
        read_again(refresh, clock, rechecks)
        held_at(refresh, modes, hz, True)
        assert refresh.refused == set() and modes.calls == calls and len(rechecks) == scheduled - 1
    finally:
        window.close()


def test_a_late_reset_after_the_players_hdr_off_is_switched_again_with_hdr_off(tmp_path, monkeypatch, media, modes,
                                                                                clock):
    """Windows HDR turned off by the player (the output set to SDR) while switched, and the mode goes back only once
    the request returned: read once settled, it is that Off's reset, and the switch made again runs with HDR off (the
    HDR check finds no drop: HDR off is the player's own)."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, params=HDR_VIDEO, late=True)
    try:
        window.set_display_setup(mode='sdr')
        assert hdr.calls[-1] == ('set', modes.device, False) and modes.calls == [('switch', modes.device, 23)]
        hdr.catch_up()
        reported(window, refresh, clock, 1.0)
        assert modes.calls == [('switch', modes.device, 23)] * 2
        held_at(refresh, modes, 23, False)
        assert PUT_BACK.format('off', '23.976 Hz') in window.backend.last_log
        clock.t += local_refresh.HDR_READ_S
        refresh._check_hdr()
        held_at(refresh, modes, 23, False)
        assert refresh.refused == set()
    finally:
        window.close()


@pytest.mark.parametrize('on', [False, True], ids=['hdr off', 'hdr on'])
def test_the_hdr_check_after_a_switch_reads_hdr_as_the_player_set_it(tmp_path, monkeypatch, media, modes, clock,
                                                                    rechecks, on):
    """A display that keeps its mode at an HDR change: the switch stays, with HDR as the player set it. Off: the
    output format set to SDR soon after a switch turns HDR off, which the HDR check after the switch reads as the
    player's, not as a drop at that rate. On: an SDR film's switch, then an HDR film at another rate; Windows drops
    HDR at that rate, and the check finds it once the display's reading has had HDR_READ_S to follow the player's
    HDR on (a reading off before that may be a late one)."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, params=VIDEO if on else HDR_VIDEO,
                                      resets=False)
    try:
        held_at(refresh, modes, 23, not on)
        if not on:
            window.set_display_setup(mode='sdr')
            assert hdr.calls[-1] == ('set', modes.device, False)
            held_at(refresh, modes, 23, False)
            refresh._check_hdr()
            held_at(refresh, modes, 23, False)
            assert refresh.refused == set() and modes.calls == [('switch', modes.device, 23)]
        else:
            load(window, fake, files['Ep 2.mkv'])
            decoded(window, 50.0, HDR_VIDEO)
            assert hdr.calls == [('set', modes.device, True)]
            held_at(refresh, modes, 23, True)                       # kept until the next file's rate settles
            filtered(window, fake)
            held_at(refresh, modes, 50, True)
            hdr.on[modes.device] = False                            # Windows dropped HDR at 50 Hz
            clock.t += local_refresh.HDR_CHECK_MS / 1000
            refresh._check_hdr()
            held_at(refresh, modes, 50, True)                       # no drop yet: the reading may follow late
            assert refresh.refused == set()
            read_again(refresh, clock, rechecks)
            assert refresh.switched is None and (modes.device, 50) in refresh.refused
            assert modes.calls[-1] == ('restore', modes.device)
    finally:
        window.close()


@pytest.mark.parametrize('last', ["the player's HDR off there", "the player's HDR on on another display"])
def test_only_the_players_hdr_on_there_waits_for_the_hdr_reading(tmp_path, monkeypatch, media, modes, clock, rechecks,
                                                                  last):
    """Windows HDR on before the player (the viewer's), a switch, and Windows drops HDR at that rate: the HDR check
    refuses the rate at once. It waits for a late reading only where the player's last HDR change
    on that display turned HDR on: not after its HDR off there, nor after its HDR on on another display."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, policy='off', resets=False)
    try:
        hdr.on[modes.device] = True
        refresh.set_policy('same')
        held_at(refresh, modes, 23, True)
        refresh._hdr_request = ((modes.device, False, clock.t) if last.endswith('off there')
                                else (r'\\.\DISPLAY2', True, clock.t))
        hdr.on[modes.device] = False                                # Windows dropped HDR at 23.976 Hz
        clock.t += local_refresh.HDR_CHECK_MS / 1000
        scheduled = len(rechecks)
        refresh._check_hdr()
        assert refresh.switched is None and (modes.device, 23) in refresh.refused and len(rechecks) == scheduled
    finally:
        window.close()


@pytest.mark.parametrize('check', ['the re-read', "the switch's own check"])
@pytest.mark.parametrize('newer', ['the next file at 50 Hz', "Motion's 120 Hz"])
def test_an_hdr_check_set_for_an_earlier_switch_leaves_a_newer_one(tmp_path, monkeypatch, media, tv, clock, rechecks,
                                                                   check, newer):
    """Matched at 23.976 Hz with Windows HDR on (the display keeps its modes). An HDR check set for that switch runs
    only once a newer switch is held (the next file's 50 Hz, or Motion's Smooth at 120 Hz), just after whose mode
    change the display reads HDR off: its own check (2 s after it, HDR on before the player), or the re-read it was
    put off to (HDR_READ_S after the player's HDR on, whose reading followed late). It does nothing to the newer
    switch, which has a check of its own (that one reads HDR on: kept)."""
    folder, files = media
    if check == 'the re-read':
        window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, tv, resets=False)
    else:
        window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, tv, policy='off', resets=False)
    try:
        if check == 'the re-read':
            own = rechecks.pop()                                    # the 23.976 switch's own check
            hdr.lag()
            late_hdr_frame(window)                                  # the player's HDR on; the reading follows late
            request = refresh._hdr_request[2]
            assert hdr.on[tv.device] is True and refresh._hdr() is False
            clock.t = request + local_refresh.HDR_CHECK_MS / 1000
            own[1]()                                                # reads off: put off to HDR_READ_S after the request
            assert refresh.switched is not None and refresh.refused == set()
            stale = rechecks.pop()
            hdr.catch_up()
            clock.t = request + 3.0
        else:
            hdr.on[tv.device] = True                                # Windows HDR on before the player (the viewer's)
            refresh.set_policy('same')
            assert refresh._hdr_request is None
            stale = rechecks.pop()                                  # the 23.976 switch's own check
        held_at(refresh, tv, 23, True)
        if newer == 'the next file at 50 Hz':
            load(window, fake, files['Ep 2.mkv'])
            decoded(window, 50.0, HDR_VIDEO)
            filtered(window, fake)
            hz = 50
        else:
            window.set_picture({'motion': 'Smooth'})
            hz = 120
        held_at(refresh, tv, hz, True)
        newest = rechecks.pop()                                     # the newer switch's own check
        hdr.lag()
        hdr.read[tv.device] = False                                 # just after the mode change: HDR reads off
        if check == 'the re-read':
            clock.t = request + local_refresh.HDR_READ_S
        stale[1]()
        held_at(refresh, tv, hz, True)
        assert refresh.refused == set() and ('restore', tv.device) not in tv.calls
        hdr.catch_up()
        newest[1]()
        held_at(refresh, tv, hz, True)
        assert refresh.refused == set()
    finally:
        window.close()


def test_a_reading_that_follows_4_s_after_the_players_hdr_on_is_no_drop(tmp_path, monkeypatch, media, modes, clock,
                                                                        rechecks):
    """The display keeps its mode and its HDR reading follows the player's HDR on 4 s after the request (a TV takes
    1-5 s): the HDR check put off to 5 s after the request reads it on, and the rate is kept."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, resets=False)
    try:
        hdr.lag()
        late_hdr_frame(window)
        request = refresh._hdr_request[2]
        rechecks.clear()
        clock.t = request + local_refresh.HDR_CHECK_MS / 1000
        refresh._check_hdr()
        while rechecks and refresh.switched is not None:
            ms, check = rechecks.pop()
            clock.t += ms / 1000
            if clock.t >= request + 4.0:
                hdr.catch_up()
            check()
        held_at(refresh, modes, 23, True)
        assert refresh.refused == set() and clock.t >= request + local_refresh.HDR_READ_S
    finally:
        window.close()


@pytest.mark.parametrize('at, ours', [(1.0, True), (3.5, True), (4.9, True), (5.1, False)])
def test_a_mode_that_goes_back_after_the_hdr_request_is_switched_again_once_settled(tmp_path, monkeypatch, media,
                                                                                     modes, clock, at, ours):
    """The mode goes back only after Windows HDR's request returned: read once the display has settled (2 s after
    Windows' last message), a change Windows reported within SETTLE_S of the player's HDR change is its reset and
    the switch is made again; one reported later is a change outside the player, left as it is."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, late=True)
    try:
        late_hdr_frame(window)
        assert hdr.calls == [('set', modes.device, True)] and modes.calls == [('switch', modes.device, 23)]
        held_at(refresh, modes, 23, True)
        hdr.catch_up()                                              # the display back at 60 Hz
        reported(window, refresh, clock, at)
        if ours:
            assert modes.calls == [('switch', modes.device, 23)] * 2
            assert PUT_BACK.format('on', '23.976 Hz') in window.backend.last_log
            held_at(refresh, modes, 23, True)
        else:
            assert modes.calls == [('switch', modes.device, 23)] and refresh.switched is None
            assert refresh.row_value() == '60 Hz · set outside the player'
    finally:
        window.close()


@pytest.mark.parametrize('notices, back, settles, ours', [
    ((4.9,), 0, 7.3, True), ((5.1,), 0, 7.1, False), ((4.5, 5.5), 0, 7.5, True), ((4.5, 5.5), 1, 7.5, False),
    ((1.0, 4.9), 1, 7.3, True)],
    ids=['back at 4.9 s, settled late', 'back at 5.1 s', 'back at 4.5 s, noticed again at 5.5 s',
         'another change noticed at 4.5 s, back at 5.5 s', 'another change noticed at 1 s, back at 4.9 s'])
def test_a_reset_is_counted_from_the_notice_that_first_read_it(tmp_path, monkeypatch, media, modes, clock, notices,
                                                               back, settles, ours):
    """The mode goes back after Windows HDR's request returned. Windows reports each display change (its
    WM_DISPLAYCHANGE) and the player reads the mode at each: the notice that first read the desktop's mode is what
    counts against SETTLE_S, however late the settle runs (the window busy), and not a notice of another change in
    the same settle (another monitor's, the mode still the switch's then). `back`: the notice before which the mode
    goes back."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, late=True)
    try:
        late_hdr_frame(window)
        request = refresh._hdr_request[2]
        for i, at in enumerate(notices):
            if i == back:
                hdr.catch_up()
            clock.t = request + at
            window.display_message()
        window._display_timer.stop()
        clock.t = request + settles
        window._display_settled()
        if ours:
            held_at(refresh, modes, 23, True)
            assert modes.calls == [('switch', modes.device, 23)] * 2
        else:
            assert refresh.switched is None and refresh.row_value() == '60 Hz · set outside the player'
            assert modes.calls == [('switch', modes.device, 23)]
    finally:
        window.close()


@pytest.mark.parametrize('reading', ['read', 'unread'])
def test_a_mode_read_for_an_earlier_hdr_change_times_none_of_a_later_ones(tmp_path, monkeypatch, media, modes, clock,
                                                                          reading):
    """Windows HDR turned on puts the mode back, noticed 1 s later (the mode read then, or not readable then): the
    player's, switched again. Later the player turns HDR off, and the desktop's mode comes back 6 s after that
    change: no reset of it, a change outside the player (each HDR change of the player's is timed by its own
    notices)."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, late=True)
    try:
        late_hdr_frame(window)
        hdr.catch_up()
        with monkeypatch.context() as patch:
            if reading == 'unread':
                patch.setattr(modes, 'current', lambda device: None)
            clock.t = refresh._hdr_request[2] + 1.0
            window.display_message()
        window._display_timer.stop()
        clock.t += window.DISPLAY_CHANGE_MS / 1000
        window._display_settled()
        held_at(refresh, modes, 23, True)
        assert modes.calls == [('switch', modes.device, 23)] * 2
        clock.t += 30
        window.set_display_setup(mode='sdr')            # the player turns Windows HDR off
        assert hdr.calls[-1] == ('set', modes.device, False) and refresh.switched is not None
        hdr.catch_up()
        reported(window, refresh, clock, 6.0)
        assert refresh.switched is None and refresh.row_value() == '60 Hz · set outside the player'
        assert modes.calls == [('switch', modes.device, 23)] * 2
    finally:
        window.close()


def no_mode(device):
    """A display mode reading that fails (the display still changing)."""
    raise OSError('the display mode cannot be read')


@pytest.mark.parametrize('notices, back, settles, ours', [
    (((4.5, None),), 0, 6.5, True), (((4.5, no_mode),), 0, 6.5, True), (((5.1, None),), 0, 7.1, False),
    (((1.0, 'read'), (4.5, None)), 1, 6.5, True), (((4.5, None), (5.5, 'read')), 0, 7.5, True),
    (((4.5, None), (5.5, 'read')), 2, 7.5, False), (((1.0, 'read'),), 1, 6.0, False)],
    ids=['back at 4.5 s unread, settled at 6.5 s', 'back at 4.5 s, its reading failing', 'back at 5.1 s unread',
         "the switch's mode read at 1 s, back at 4.5 s unread", 'back at 4.5 s unread, read at 5.5 s',
         "unread at 4.5 s, the switch's mode read at 5.5 s, back unreported",
         "the switch's mode read at 1 s, back unreported"])
def test_a_notice_that_cannot_read_the_mode_times_the_mode_read_after_it(tmp_path, monkeypatch, media, modes, clock,
                                                                         notices, back, settles, ours):
    """Windows reports a display change while the mode cannot be read (the display still changing): that report
    may be the first of the mode that is back, and its time counts for the next new mode a report reads, or, with
    none read after it, for the mode the settle reads. A mode no report gave (the last one read another mode) is
    timed by the settle. `back`: the notice before which the mode goes back (after all of them: their count);
    None or no_mode: the notice's reading of the mode, 'read' as the display runs."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, late=True)
    try:
        late_hdr_frame(window)
        request = refresh._hdr_request[2]
        for i, (at, reading) in enumerate(notices):
            if i == back:
                hdr.catch_up()
            clock.t = request + at
            with monkeypatch.context() as patch:
                if reading != 'read':
                    patch.setattr(modes, 'current', reading or (lambda device: None))
                window.display_message()
        if back == len(notices):
            hdr.catch_up()
        window._display_timer.stop()
        clock.t = request + settles
        window._display_settled()
        if ours:
            held_at(refresh, modes, 23, True)
            assert modes.calls == [('switch', modes.device, 23)] * 2
        else:
            assert refresh.switched is None and refresh.row_value() == '60 Hz · set outside the player'
            assert modes.calls == [('switch', modes.device, 23)]
    finally:
        window.close()


def test_another_size_at_the_desktops_rate_is_a_change_outside_the_player(tmp_path, monkeypatch, media, modes, clock):
    """Within SETTLE_S of the player's HDR change, the viewer sets 1920x1080 at the desktop's 60 Hz: not the reset
    (Windows' reset goes to the registry mode, the switch's original, 3840x2160): left as it is."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, late=True)
    try:
        late_hdr_frame(window)
        modes.mode[modes.device] = Mode(1920, 1080, 32, 60)
        reported(window, refresh, clock, 1.0)
        assert modes.calls == [('switch', modes.device, 23)] and refresh.switched is None
        assert refresh.row_value() == '60 Hz · set outside the player' and modes.device in refresh.left
    finally:
        window.close()


def test_a_reset_read_once_settled_is_that_of_the_display_the_hdr_change_was_on(tmp_path, monkeypatch, media,
                                                                                  modes):
    """A mode change on the switch's display after an HDR change on another display (now, or on the one a switch
    was on before a move, its HDR as the switch's display reads it, so only the display tells them apart) is a change
    outside the player: left as it is."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes)
    try:
        other = r'\\.\DISPLAY2'
        for case in ('another display', 'the display before a move'):
            calls = len(modes.calls)
            if case == 'another display':
                refresh._hdr_request = None
                window.hdr_switched(other, False)
                assert len(modes.calls) == calls and refresh._hdr_request is None
            else:
                refresh._hdr_request, refresh._reset_open = (other, False, time.monotonic()), True
                assert hdr.on[modes.device] is False
            modes.mode[modes.device] = DESKTOP                      # set outside the player
            settled(window)
            assert refresh.switched is None and refresh.row_value() == '60 Hz · set outside the player', case
            assert len(modes.calls) == calls
            refresh.set_policy('off')
            refresh.set_policy('same')                              # the choice changed: switched again
            held_at(refresh, modes, 23, False)
    finally:
        window.close()


@pytest.mark.parametrize('change',['another rate', 'HDR turned off outside', 'a second change',
                                    'HDR turned off outside after a recovery'])
def test_a_change_outside_the_player_soon_after_its_hdr_change_is_left_as_it_is(tmp_path, monkeypatch, media, modes,
                                                                                change):
    """Within SETTLE_S of the player's HDR change, the display's mode changes for another reason: Windows' settings
    at another rate; Windows HDR turned off outside the player (Win+Alt+B), which put the mode back; the desktop's
    mode set again after the HDR change's own reset was switched back (one reset per change); or HDR turned off
    outside the player just after that recovery. Each is a change outside the player, left as it is."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes,
                                      resets=change in ('a second change', 'HDR turned off outside after a recovery'))
    try:
        late_hdr_frame(window)
        assert hdr.calls == [('set', modes.device, True)]
        held_at(refresh, modes, 23, True)
        calls, rate = list(modes.calls), '60 Hz'
        if change == 'another rate':
            modes.mode[modes.device], rate = Mode(*UHD, 50), '50 Hz'
        elif change == 'HDR turned off outside':
            hdr.on[modes.device] = False
            modes.mode[modes.device] = DESKTOP
        elif change == 'a second change':
            assert calls == [('switch', modes.device, 23)] * 2      # the HDR change's own reset, switched back
            modes.mode[modes.device] = DESKTOP
        else:
            assert calls == [('switch', modes.device, 23)] * 2
            hdr.set_hdr(modes.device, False)                        # outside the player: the window is not told
            assert modes.mode[modes.device] == DESKTOP
        settled(window)
        assert modes.calls == calls and refresh.switched is None
        assert refresh.row_value() == f'{rate} · set outside the player' and modes.device in refresh.left
        assert not local_refresh.MARKER.exists()
    finally:
        window.close()


def test_another_rate_read_as_the_hdr_request_returns_is_left_as_it_is(tmp_path, monkeypatch, media, modes):
    """The player's HDR request returns with the display at another rate than its switch's or the desktop's (Windows'
    settings changed meanwhile): no reset of that request, so nothing is switched then, and the switch expects HDR as
    the player set it; once settled it is a change outside the player, left as it is."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, resets=False)
    try:
        asked = hdr.set_hdr

        def elsewhere(device, on):
            ok = asked(device, on)
            modes.mode[device] = Mode(*UHD, 50)
            return ok

        monkeypatch.setattr(hdr, 'set_hdr', elsewhere)
        late_hdr_frame(window)
        assert hdr.calls == [('set', modes.device, True)] and modes.calls == [('switch', modes.device, 23)]
        assert refresh.switched.hdr_before is True                  # until the settle: HDR as the player set it
        settled(window)
        assert modes.calls == [('switch', modes.device, 23)] and refresh.switched is None
        assert refresh.row_value() == '50 Hz · set outside the player' and modes.device in refresh.left
    finally:
        window.close()


def unreadable_hdr(monkeypatch, hdr, reading, when):
    """local_hdr's reading of Windows HDR fails (state() None, or raises) while `when()` holds."""
    state = hdr.state

    def failing(device):
        if when(device):
            if reading == 'None':
                return None
            raise OSError('DisplayConfigGetDeviceInfo failed')
        return state(device)
    monkeypatch.setattr(hdr, 'state', failing)


@pytest.mark.parametrize('reading', ['None', 'raises'])
@pytest.mark.parametrize('change', ['HDR on', 'HDR off'])
def test_windows_hdr_unreadable_as_the_request_returns_counts_as_set_by_the_player(tmp_path, monkeypatch, media,
                                                                                    modes, reading, change):
    """Windows took the player's HDR change and put the desktop's mode back as the request returned, but its HDR
    state cannot be read just then: the player's reset all the same (Windows has just taken the request); the switch
    is made again with HDR as the player set it."""
    folder, files = media
    on = change == 'HDR on'
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, params=VIDEO if on else HDR_VIDEO)
    try:
        held_at(refresh, modes, 23, not on)
        unreadable_hdr(monkeypatch, hdr, reading, lambda device: hdr.on.get(device) is on)
        if on:
            late_hdr_frame(window)
        else:
            window.set_display_setup(mode='sdr')
        assert hdr.calls[-1] == ('set', modes.device, on)
        assert modes.calls == [('switch', modes.device, 23)] * 2
        held_at(refresh, modes, 23, on)
        assert PUT_BACK.format('on' if on else 'off', '23.976 Hz') in window.backend.last_log
    finally:
        window.close()


@pytest.mark.parametrize('reading', ['None', 'raises'])
@pytest.mark.parametrize('change', ["the player's late reset", "the viewer's HDR off"])
def test_windows_hdr_unreadable_once_settled_is_no_reset_of_the_players(tmp_path, monkeypatch, media, modes,
                                                                        reading, change):
    """The desktop's mode is back within SETTLE_S of the player's Windows HDR on, read once the display has settled,
    and Windows HDR cannot be read then: it may have changed outside the player since the request (the viewer's HDR
    off puts the mode back too), so the change is taken for one outside the player and left as it is, a late reset
    of the player's own included: no switch over a viewer's change."""
    folder, files = media
    late = change == "the player's late reset"
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, late=late, resets=late)
    try:
        late_hdr_frame(window)
        assert hdr.calls[-1] == ('set', modes.device, True) and refresh.switched is not None
        if late:
            hdr.catch_up()
        else:
            hdr.on[modes.device] = False                # the viewer: Win+Alt+B, and Windows puts the desktop's back
            modes.mode[modes.device] = DESKTOP
        unreadable_hdr(monkeypatch, hdr, reading, lambda device: True)
        settled(window)
        assert refresh.switched is None and refresh.row_value() == '60 Hz · set outside the player'
        assert modes.calls == [('switch', modes.device, 23)]
    finally:
        window.close()


def test_windows_hdr_read_off_as_the_players_on_request_returns_is_no_reset_of_its(tmp_path, monkeypatch, media,
                                                                                  modes, clock):
    """Windows takes the player's HDR on and puts the desktop's mode back as the request returns, but HDR reads off
    just then (it did not stay on, or the viewer turned it off at that moment): only an unreadable HDR counts as the
    player's there, so nothing is switched again, and once settled the change is one outside the player."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes)
    set_hdr = hdr.set_hdr

    def not_kept(device, on):
        ok = set_hdr(device, on)
        hdr.on[device] = False
        return ok
    monkeypatch.setattr(hdr, 'set_hdr', not_kept)
    try:
        late_hdr_frame(window)
        assert hdr.calls[-1] == ('set', modes.device, True) and modes.mode[modes.device] == DESKTOP
        assert modes.calls == [('switch', modes.device, 23)]
        settled(window)
        assert refresh.switched is None and refresh.row_value() == '60 Hz · set outside the player'
        assert modes.calls == [('switch', modes.device, 23)]
    finally:
        window.close()


@pytest.mark.parametrize('check', ['the check after the switch', 'the re-read after the player\'s HDR on'])
def test_an_hdr_check_once_the_display_left_the_switchs_mode_refuses_no_rate(tmp_path, monkeypatch, media, modes,
                                                                            clock, rechecks, check):
    """The viewer turns Windows HDR off and Windows puts the desktop's mode back before the switch's HDR check reads
    HDR off: the display no longer runs the switch's mode, so HDR off is no drop at that rate and nothing is refused;
    the change is read once settled, a change outside the player, and left as it is. The check after a switch made
    with HDR on, and the re-read it is put off to after the player's own HDR on (the TV's reading late)."""
    folder, files = media
    after_switch = check == 'the check after the switch'
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, params=HDR_VIDEO if after_switch else VIDEO,
                                      resets=False)
    try:
        ms, run = rechecks.pop()
        if after_switch:
            assert refresh.switched.hdr_before is True and refresh._hdr_request is None
            clock.t += 1.0
        else:
            hdr.lag()
            late_hdr_frame(window)
            clock.t += 2
            run()                                       # HDR reads off yet: put off to the re-read
            ms, run = rechecks.pop()
            clock.t += ms / 1000 - 0.5
            hdr.catch_up()
        hdr.on[modes.device] = False                    # the viewer: Win+Alt+B
        modes.mode[modes.device] = DESKTOP              # and Windows puts the desktop's mode back
        window.display_message()
        clock.t += 0.5
        run()
        assert not refresh.refused and refresh.switched is not None
        window._display_timer.stop()
        clock.t += 1.5
        window._display_settled()
        assert not refresh.refused and refresh.switched is None and modes.device in refresh.left
        assert refresh.row_value() == '60 Hz · set outside the player'
        assert modes.calls == [('switch', modes.device, 23)]
    finally:
        window.close()


@pytest.mark.parametrize('reading', ['as switched', 'rounded by the driver', 'unreadable'])
def test_hdr_dropped_at_the_rate_is_refused_however_the_mode_reads_back(tmp_path, monkeypatch, media, modes, rechecks,
                                                                        reading):
    """An HDR video switched at 23.976 Hz with Windows HDR on, and the display drops HDR at that rate (its mode kept).
    The check reads the mode as switched, as the driver reports it (24 Hz for 23.976, the switch's applied mode) or
    not at all: none of these shows the display left the switch's mode, so the rate is refused and undone."""
    if reading == 'rounded by the driver':
        asked = modes.switch

        def rounding(device, mode):
            ok = asked(device, mode)
            modes.mode[device] = Mode(*UHD, 24) if mode.hz == 23 else mode
            return ok
        monkeypatch.setattr(modes, 'switch', rounding)
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, params=HDR_VIDEO, resets=False)
    try:
        assert refresh.switched.hdr_before is True and refresh.switched.mode.hz == 23
        assert modes.mode[modes.device].hz == (24 if reading == 'rounded by the driver' else 23)
        hdr.on[modes.device] = False                    # HDR dropped at the rate
        if reading == 'unreadable':
            monkeypatch.setattr(modes, 'current', lambda device: None)
        rechecks.pop()[1]()
        assert refresh.refused == {(modes.device, 23)} and refresh.switched is None
        assert refresh.why == '23.976 Hz drops HDR'
    finally:
        window.close()


def test_an_hdr_re_read_that_cannot_read_the_mode_refuses_the_rate(tmp_path, monkeypatch, media, modes, clock,
                                                                   rechecks):
    """The player turns Windows HDR on at 23.976 Hz and the display's reading follows late, so the check is put off
    to the re-read; just before it the viewer turns HDR off and Windows puts the desktop's mode back, but the
    re-read cannot read the mode: nothing shows the display left the switch's, so HDR off counts as a drop at that
    rate and the rate is refused. (Read back at the desktop's, it refuses nothing:
    test_an_hdr_check_once_the_display_left_the_switchs_mode_refuses_no_rate.)"""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, resets=False)
    try:
        ms, run = rechecks.pop()
        hdr.lag()
        late_hdr_frame(window)
        clock.t += 2
        run()                                           # HDR reads off yet: put off to the re-read
        assert not refresh.refused
        ms, run = rechecks.pop()
        clock.t += ms / 1000 - 0.5
        hdr.catch_up()
        hdr.on[modes.device] = False                    # the viewer: Win+Alt+B
        modes.mode[modes.device] = DESKTOP              # and Windows puts the desktop's mode back
        window.display_message()
        clock.t += 0.5
        with monkeypatch.context() as patch:
            patch.setattr(modes, 'current', lambda device: None)
            run()
        assert refresh.refused == {(modes.device, 23)} and refresh.switched is None
        assert refresh.why == '23.976 Hz drops HDR'
    finally:
        window.close()


def test_a_picture_rate_change_pending_at_the_close_switches_nothing(tmp_path, monkeypatch, media):
    """A 25 fps video matched at 25 Hz; the deinterlacer turns on (50 pictures a second, followed once it has held
    RATE_SETTLE_MS) and the window closes within that wait, its event loop running on (an embedded window, the
    tests): the close undoes the switch and stops the wait, and a picture rate the window reports after the close
    is not taken. Nothing is switched after the close and no marker comes back."""
    folder, files = media
    tv = FakeModes(rates=(23, 24, 25, 50, 59, 60))
    monkeypatch.setattr(local_refresh, 'SYSTEM', tv)
    ResettingHdr(tv, monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/refresh_match': 'same',
                                                               'display/refresh_hold': 0})
    refresh = feature_of(window)
    try:
        refresh.window_state(True, False)
        load(window, fake, files['Ep 1.mkv'])
        pictures(window, fake, 25.0)
        assert tv.calls == [('switch', tv.device, 25)]
        fake.reply(window, 'deinterlace-active', True)
        window._event({'event': 'property-change', 'name': 'deinterlace-active', 'data': True})
        QTest.qWait(1)
        assert window.picture_rate().fps == 50.0 and refresh._rate_timer.isActive()
        window.close()
        assert refresh.closed and not refresh._rate_timer.isActive()
        QTest.qWait(local_refresh.RATE_SETTLE_MS + 300)
        refresh.picture_rate_changed()                  # the window's picture rate, reported after the close
        assert tv.calls == [('switch', tv.device, 25), ('restore', tv.device)]
        assert tv.mode[tv.device] == DESKTOP and refresh.switched is None and not local_refresh.MARKER.exists()
    finally:
        local_refresh.restore_all()
        window.close()


@pytest.mark.parametrize('closed', [True, False], ids=['closed', 'open, its switch undone'])
@pytest.mark.parametrize('change', ['motion_changed', 'screen_changed', 'window_state'])
def test_no_motion_screen_or_window_change_switches_after_the_close(tmp_path, monkeypatch, media, change, closed):
    """A 25 fps video matched at 25 Hz, and the window closed with its event loop running on (an embedded window, the
    tests): a change of Motion's wish, of the monitor or of the window's state delivered after the close switches
    nothing and leaves no marker. Open, with its switch undone, the same change switches again."""
    folder, files = media
    tv = FakeModes(rates=(23, 24, 25, 50, 59, 60))
    monkeypatch.setattr(local_refresh, 'SYSTEM', tv)
    ResettingHdr(tv, monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/refresh_match': 'same',
                                                               'display/refresh_hold': 0})
    refresh = feature_of(window)
    try:
        refresh.window_state(True, False)
        load(window, fake, files['Ep 1.mkv'])
        pictures(window, fake, 25.0)
        assert tv.calls == [('switch', tv.device, 25)]
        if closed:
            window.close()
            assert refresh.closed
        else:
            refresh.restore_mode(quiet=True)
        assert tv.calls == [('switch', tv.device, 25), ('restore', tv.device)]
        if change == 'window_state':
            refresh.window_state(True, False)
        else:
            getattr(refresh, change)()
        QTest.qWait(50)
        if closed:
            assert tv.calls == [('switch', tv.device, 25), ('restore', tv.device)]
            assert tv.mode[tv.device] == DESKTOP and refresh.switched is None and not local_refresh.MARKER.exists()
        else:
            assert tv.calls[2:] == [('switch', tv.device, 25)] and refresh.switched.mode.hz == 25
    finally:
        local_refresh.restore_all()
        window.close()


@pytest.mark.parametrize('closed', [True, False], ids=['closed before it', 'open'])
def test_the_outputs_follow_up_after_an_hdr_drop_waits_for_no_closed_window(tmp_path, monkeypatch, media, modes,
                                                                            rechecks, closed):
    """An HDR video switched at 23.976 Hz with Windows HDR on; the display drops HDR there, and the check refuses
    the rate and puts the output's follow-up off by HDR_CHECK_MS (Windows turning HDR back on). The window closes
    before it: the output is not probed after the close (open, it is, with Windows HDR's own follow-ups)."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, params=HDR_VIDEO, resets=False)
    try:
        hdr.on[modes.device] = False
        rechecks.pop()[1]()
        assert refresh.switched is None and (modes.device, 23) in refresh.refused
        if closed:
            window.close()
        probes = []
        monkeypatch.setattr(window.display, 'reprobe', lambda: probes.append(True))
        QTest.qWait(local_refresh.HDR_CHECK_MS + 250)
        assert (probes == []) is closed
    finally:
        window.close()


def test_after_an_unreadable_reset_the_next_files_switch_checks_hdr_afresh(tmp_path, monkeypatch, media, modes,
                                                                           clock, rechecks):
    """An SDR film at 23.976 Hz, then an HDR film at 50 fps in the queue: Windows HDR on puts the display back and
    cannot be read just then. The 23.976 switch is let go (no expectation of HDR off carried on), so the next file's
    switch reads HDR as on, and Windows dropping HDR at 50 Hz is refused once the reading has had HDR_READ_S."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes)
    unread = {'on': True}
    unreadable_hdr(monkeypatch, hdr, 'None', lambda device: unread['on'] and hdr.on.get(device))
    switch = modes.switch

    def dropping(device, mode):
        ok = switch(device, mode)
        if mode.hz == 50:
            hdr.on[device] = False
        return ok

    monkeypatch.setattr(modes, 'switch', dropping)
    try:
        load(window, fake, files['Ep 2.mkv'])
        decoded(window, 50.0, HDR_VIDEO)
        assert hdr.calls == [('set', modes.device, True)] and refresh.switched is None
        unread['on'] = False
        filtered(window, fake)
        assert refresh.switched.mode.hz == 50 and refresh.switched.hdr_before is True
        clock.t += local_refresh.HDR_READ_S
        rechecks.pop()[1]()
        assert refresh.switched is None and (modes.device, 50) in refresh.refused
    finally:
        window.close()


def test_the_desktops_mode_set_outside_before_the_reset_cannot_be_told_from_it(tmp_path, monkeypatch, media, modes):
    """A display that keeps its mode at the player's HDR on, and within SETTLE_S the desktop's own mode is set outside
    the player with HDR left on: that reads as the HDR change's reset (the same mode, the same HDR, the first change
    since), so it is switched back once; set again, it is the viewer's and left as it is."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, resets=False)
    try:
        late_hdr_frame(window)
        modes.mode[modes.device] = DESKTOP
        settled(window)
        assert modes.calls == [('switch', modes.device, 23)] * 2
        held_at(refresh, modes, 23, True)
        modes.mode[modes.device] = DESKTOP
        settled(window)
        assert modes.calls == [('switch', modes.device, 23)] * 2 and refresh.switched is None
        assert refresh.row_value() == '60 Hz · set outside the player'
    finally:
        window.close()


def test_a_reset_after_the_next_files_switch_switches_it_again(tmp_path, monkeypatch, media, modes):
    """An SDR film at 23.976 Hz, then an HDR film at 50 fps in the queue, on a display whose mode goes back only
    after Windows HDR's request returned and after the next file's own switch: the next file's rate is switched
    again (one switch more than where the mode goes back as the request returns), and the display runs it."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, late=True)
    try:
        load(window, fake, files['Ep 2.mkv'])
        decoded(window, 50.0, HDR_VIDEO)
        filtered(window, fake)
        assert modes.calls == [('switch', modes.device, 23), ('switch', modes.device, 50)] and hdr.due
        hdr.catch_up()
        settled(window)
        assert modes.calls == [('switch', modes.device, 23), ('switch', modes.device, 50), ('switch', modes.device, 50)]
        held_at(refresh, modes, 50, True)
    finally:
        window.close()


def test_hdr_on_with_a_rounded_mode_keeps_the_switch(tmp_path, monkeypatch, media, modes):
    """A driver that reports 24 Hz for an asked 23.976 (the mode Windows applied): Windows HDR on while switched, and
    the mode holds as applied: the switch is kept, with HDR as the player set it, and not made again."""
    asked = modes.switch

    def rounding(device, mode):
        ok = asked(device, mode)
        modes.mode[device] = Mode(*UHD, 24) if mode.hz == 23 else mode
        return ok

    monkeypatch.setattr(modes, 'switch', rounding)
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes, resets=False)
    try:
        assert modes.calls == [('switch', modes.device, 23)] and refresh.switched.applied.hz == 24
        late_hdr_frame(window)
        assert hdr.calls == [('set', modes.device, True)] and modes.calls == [('switch', modes.device, 23)]
        assert refresh.switched.mode.hz == 23 and refresh.switched.hdr_before is True
    finally:
        window.close()


@pytest.mark.parametrize('ending', ['close', 'close file', 'exit, Refresh rate first', 'exit, Windows HDR first',
                                    'crash'])
def test_a_switch_made_again_after_hdr_is_put_back_every_way(tmp_path, monkeypatch, media, modes, ending):
    """After Windows HDR, turned on by the player, put the display back and the switch was made again, every way out
    leaves the desktop's mode with HDR off (the player turned it on) and no marker: a close, the file closed, the
    exit's restores in either order (each can come first: the one hooked first runs last), and a crash's markers
    restored at the next start."""
    folder, files = media
    window, fake, refresh, hdr = both(tmp_path, monkeypatch, files, modes)
    try:
        late_hdr_frame(window)
        held_at(refresh, modes, 23, True)
        if ending == 'close':
            window.close()
        elif ending == 'close file':
            window.close_file()
        elif ending.startswith('exit'):
            ends = [local_refresh.restore_all, local_hdr.restore_all]
            for end in ends if ending.endswith('Refresh rate first') else reversed(ends):
                end()
        else:
            for path in (local_refresh.MARKER, local_hdr.marker_for(modes.device)):
                marker = read_marker(path)          # the crashed player's markers, as it wrote them
                original = Mode(**marker['original']) if marker.get('original') else None
                write_marker(path, marker['device'], original, pid=0x7FFFFFF0, started=1,
                             extra={'session': marker['session']} if 'session' in marker else None)
            refresh.switched = None
            next(f for f in window.features if isinstance(f, local_hdr.HdrSwitchFeature)).switched = None
            local_refresh._ACTIVE.clear()
            local_hdr._ACTIVE.clear()
            (tmp_path / 'next').mkdir()
            later, _ = make_window(tmp_path / 'next', monkeypatch)       # the next start
            later.close()
        assert modes.mode[modes.device] == DESKTOP and hdr.on[modes.device] is False
        assert not local_refresh.MARKER.exists() and not local_hdr.marker_for(modes.device).exists()
    finally:
        window.close()


# ---------------------------------------------------------------- Motion's Auto (design 11.17)
SWITCH = "Turning Motion on or off, or picking a mode, takes Auto's place; picking Auto brings it back."
AUTO_ON = ("Auto gives Remove judder here: this display has no mode at the video's {fps} fps or a whole multiple of "
           "it, and at {hz} Hz the video's frames show for uneven times. " + SWITCH)
AUTO_FITS = "Auto gives Off here: this display has a {mode} Hz mode for the video's {fps} fps. " + SWITCH
AUTO_EVEN = ("Auto gives Off here: at {hz} Hz every frame of the video's {fps} fps already shows for the same time. "
             + SWITCH)
AUTO_UNREAD = "Auto gives Off here: this display's modes could not be read. " + SWITCH
RULE = f'{local_refresh.AUTO_RULE} {SWITCH}'


class TwoDisplays(FakeModes):
    """FakeModes with a second monitor of its own modes and desktop rate (the window moved there: `device`)."""

    def __init__(self, rates, other_rates, other_desktop):
        super().__init__(rates=rates)
        self.other = r'\\.\DISPLAY2'
        self.mode[self.other] = Mode(*UHD, other_desktop)
        self.other_available = [Mode(*UHD, hz) for hz in other_rates]

    def modes(self, device):
        return list(self.other_available if device == self.other else self.available)


def auto_player(tmp_path, monkeypatch, rates, desktop=60, settings=None, display=None):
    """A player with Motion's shipped default (shipped_display_defaults) on a display with `rates`, its desktop at
    `desktop` Hz; Match as `settings` save it (the shipped On where they save nothing)."""
    display = display or FakeModes(rates=rates)
    display.mode[display.device] = Mode(*UHD, desktop)
    monkeypatch.setattr(local_refresh, 'SYSTEM', display)
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/refresh_hold': 0, **(settings or {})})
    return window, fake, feature_of(window), display


def auto_playing(window, fake, path, fps):
    load(window, fake, path)
    pictures(window, fake, fps)
    QTest.qWait(1)          # Auto's level is put in place once the event loop turns (motion_default_changed)


def motion_row(window):
    """The Post-processing page's Motion row: its value and whether its switch is on."""
    from luxacris.player_ui import picture_rows
    row = next(r for r in picture_rows(window, 'post') if r.get('title') == 'Motion')
    return row['value'], row['checked']


def motion_lines(window):
    from luxacris.player_ui import picture_rows
    return [r['text'] for r in picture_rows(window, 'motion') if r['kind'] == 'section']


@pytest.mark.parametrize('fps, rates, desktop, level, line', [
    (23.976, (60,), 60, 'even', AUTO_ON.format(fps='23.976', hz=60)),
    (24.0, (50, 60), 60, 'even', AUTO_ON.format(fps='24', hz=60)),
    (23.976, (24, 60, 120), 60, 'even', AUTO_ON.format(fps='23.976', hz=60)),     # near multiples: Match takes none
    (50.0, (60,), 60, 'even', AUTO_ON.format(fps='50', hz=60)),
    (25.0, (60, 144), 144, 'even', AUTO_ON.format(fps='25', hz=144)),
    (23.976, (23, 24, 50, 59, 60), 60, 'off', AUTO_FITS.format(mode='23.976', fps='23.976')),
    (25.0, (50, 60), 60, 'off', AUTO_FITS.format(mode=50, fps='25')),               # a whole multiple
    (30.0, (60,), 60, 'off', AUTO_FITS.format(mode=60, fps='30')),                  # the desktop's own rate
    (24.0, (60, 144), 144, 'off', AUTO_FITS.format(mode=144, fps='24')),
    (23.976, (60, 120), 120, 'off', AUTO_EVEN.format(hz=120, fps='23.976')),        # no mode, nothing to even out
    (59.94, (60,), 60, 'off', AUTO_EVEN.format(hz=60, fps='59.94')),
    (60.0, (50,), 50, 'off', "Auto gives Off here: at 50 Hz the display is not faster than the video's 60 fps. "
     + SWITCH),
])
def test_auto_gives_remove_judder_where_the_display_has_no_mode_for_the_video(tmp_path, monkeypatch, media,
                                                                             shipped_display_defaults, fps, rates,
                                                                             desktop, level, line):
    """Nothing saved: Motion follows Auto. Remove judder where Match the display to the video finds no mode at the
    video's rate or a whole multiple of it and the display's own rate shows its frames for uneven times; Off where
    a mode fits, or where the display already shows every frame as long (or is no faster). The row says Auto and
    what runs; the page says why; reading it saves nothing and changes no display mode."""
    assert shipped_display_defaults['motion'] == 'Auto'
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, rates, desktop)
    try:
        assert window.motion_auto and window._motion_level() == 'off' and motion_row(window) == ('Auto', True)
        assert RULE in motion_lines(window)                              # before a video: the rule
        auto_playing(window, fake, files['Ep 1.mkv'], fps)
        assert refresh.motion_default() == level and window._motion_level() == level and window.motion_auto
        assert window.motion_menu()['auto'] == line and line in motion_lines(window)
        motion_running_at(window, float(desktop))
        assert motion_row(window) == ('Auto · Remove judder' if level == 'even' else 'Auto · off', True)
        assert display.calls == [] and not window.settings.contains('motion')
    finally:
        window.close()


@pytest.mark.parametrize('policy', ['same', 'off'])
def test_auto_is_the_same_in_a_window_and_full_screen_and_never_changes_the_display(tmp_path, monkeypatch, media,
                                                                                    shipped_display_defaults, policy):
    """23.976p on a display with 24, 60 and 120 Hz (no NTSC rates: Match finds no mode): Remove judder by default in a
    window and in full screen, Match on or off, and the display keeps its rate for it; Remove judder chosen asks
    for a whole multiple where Match is off (120 Hz, near enough for it)."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (24, 60, 120),
                                                 settings={'display/refresh_match': policy})
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        for fullscreen in (True, False, True):
            refresh.window_state(fullscreen, False)
            QTest.qWait(1)
            assert window._motion_level() == 'even' and window.motion_auto and refresh.default.why == 'none'
        assert display.calls == [] and not window.motion_asks_display()
        window.set_picture({'motion': 'Remove judder'})         # the same level, chosen: Auto ends
        assert not window.motion_auto and not motion_row(window)[0].startswith('Auto')
        assert display.calls == ([('switch', display.device, 120)] if policy == 'off' else [])
    finally:
        window.close()


@pytest.mark.parametrize('policy', ['same', 'off'])
def test_where_a_mode_fits_auto_is_off_whether_match_uses_it_or_not(tmp_path, monkeypatch, media,
                                                                   shipped_display_defaults, policy):
    """The display has the video's rate: Off by default, in a window and in full screen, switched by Match or not
    (Auto reads the desktop's modes, not the mode Match put in place)."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (23, 24, 60),
                                                 settings={'display/refresh_match': policy})
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        refresh.window_state(True, False)
        settled(window)                                     # the player's own switch settles
        QTest.qWait(1)
        assert display.calls == ([('switch', display.device, 23)] if policy == 'same' else [])
        assert window._motion_level() == 'off' and window.motion_auto
        assert window.motion_menu()['auto'] == AUTO_FITS.format(mode='23.976', fps='23.976')
    finally:
        window.close()


def test_auto_shows_no_other_level_while_the_rate_is_not_known(tmp_path, monkeypatch, media, shipped_display_defaults):
    """Before a video's rate is settled Auto gives nothing yet: the row says so ('Auto · …'), the first video keeps
    Off meanwhile and then turns Remove judder on once; the next video of the queue keeps it until its own rate is
    known (no Off between two videos that need it); a video whose answer differs gets its own; the next file closed
    keeps the level."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    levels = []
    window.motion.currentTextChanged.connect(levels.append)
    try:
        load(window, fake, files['Ep 1.mkv'])
        decoded(window, 23.976)
        QTest.qWait(1)
        assert refresh.motion_default() is None and motion_row(window) == ('Auto · …', True)
        assert RULE in motion_lines(window)
        filtered(window, fake)
        QTest.qWait(1)
        assert levels == ['Remove judder']
        load(window, fake, files['Ep 2.mkv'])
        decoded(window, 24.0)
        QTest.qWait(1)
        assert refresh.motion_default() is None and motion_row(window) == ('Auto · …', True)
        filtered(window, fake)
        QTest.qWait(1)
        assert levels == ['Remove judder'] and refresh.motion_default() == 'even'
        auto_playing(window, fake, files['Ep 10.mkv'], 30.0)       # 60 Hz fits 30p
        assert levels == ['Remove judder', 'Off']
        window.close_file()
        QTest.qWait(1)
        assert levels == ['Remove judder', 'Off'] and refresh.motion_default() is None
    finally:
        window.close()


def test_a_mode_refused_this_session_turns_remove_judder_on(tmp_path, monkeypatch, media, shipped_display_defaults):
    """The display has the video's rate but refuses it: Remove judder by default from then on (Match keeps the
    desktop's rate for the session), in full screen and back in a window."""
    folder, files = media
    display = FakeModes(rates=(23, 24, 60), accept=False)
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (), display=display)
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        assert window._motion_level() == 'off'
        refresh.window_state(True, False)
        QTest.qWait(1)
        assert display.calls == [('switch', display.device, 23)] and window._motion_level() == 'even'
        line = ("Auto gives Remove judder here: this display's 23.976 Hz mode for the video's 23.976 fps could not be "
                "used, and at 60 Hz the video's frames show for uneven times. " + SWITCH)
        assert window.motion_menu()['auto'] == line
        refresh.window_state(False, False)
        QTest.qWait(1)
        assert window._motion_level() == 'even' and len(display.calls) == 1
    finally:
        window.close()


def test_a_rate_refused_for_dropping_hdr_turns_remove_judder_on(tmp_path, monkeypatch, media, modes,
                                                                shipped_display_defaults):
    """Windows turned HDR off at the video's mode: the rate is not used again, and Remove judder comes on."""
    folder, files = media
    hdr = {'on': True}
    monkeypatch.setattr(display_probe, 'display_info',
                        lambda target=None: DisplayInfo(device=r'\\.\DISPLAY1', hdr_enabled=hdr['on']))
    monkeypatch.setattr(local_hdr, 'DEFAULT', 'off')            # this test's HDR is the display_info above
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (), display=modes)
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        refresh.window_state(True, False)
        QTest.qWait(1)
        assert refresh.switched is not None and window._motion_level() == 'off'
        hdr['on'] = False
        refresh._check_hdr()
        QTest.qWait(1)
        assert refresh.switched is None and window._motion_level() == 'even' and refresh.default.why == 'refused'
    finally:
        window.close()


def test_auto_follows_the_display_changed_outside_the_player(tmp_path, monkeypatch, media, shipped_display_defaults):
    """Windows' settings or another program change the desktop's rate while a video plays (a window): Auto reads the
    display again. Switched by Match, a mode set outside the player is left as it is, and Auto turns Remove judder
    on at that rate."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60, 120))
    device = display.device
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        assert window._motion_level() == 'even'
        display.mode[device] = Mode(*UHD, 120)
        settled(window)
        QTest.qWait(1)
        assert window._motion_level() == 'off'
        assert window.motion_menu()['auto'] == AUTO_EVEN.format(hz=120, fps='23.976')
        display.mode[device] = Mode(*UHD, 60)
        settled(window)
        QTest.qWait(1)
        assert window._motion_level() == 'even' and display.calls == []
        display.available = [Mode(*UHD, hz) for hz in (23, 50, 60)]
        settled(window)                                     # a new resolution's modes
        QTest.qWait(1)
        assert window._motion_level() == 'off' and refresh.default.why == 'fits'
        refresh.window_state(True, False)
        assert display.calls == [('switch', device, 23)]
        display.mode[device] = Mode(*UHD, 50)               # set outside the player while switched
        settled(window)
        QTest.qWait(1)
        assert refresh.switched is None and display.mode[device].hz == 50
        assert window._motion_level() == 'even' and refresh.default.why == 'left'
        assert window.motion_menu()['auto'] == (
            "Auto gives Remove judder here: this display's mode was set outside the player, and at 50 Hz the video's "
            "frames show for uneven times. " + SWITCH)
        assert window.motion_menu()['display'] == ''        # Match's line on a mode left as it is: Auto's says it
    finally:
        window.close()


def test_auto_follows_the_window_to_another_monitor(tmp_path, monkeypatch, media, shipped_display_defaults):
    """Each monitor gives its own answer: a 60 Hz-only one Remove judder, one with 23.976 Hz Off, read where the
    window is."""
    folder, files = media
    display = TwoDisplays(rates=(60,), other_rates=(23, 24, 60), other_desktop=60)
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (), display=display)
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        assert window._motion_level() == 'even'
        display.device = display.other
        window._screen_changed()
        QTest.qWait(1)
        assert window._motion_level() == 'off' and refresh.default.why == 'fits'
        display.device = r'\\.\DISPLAY1'
        window._screen_changed()
        QTest.qWait(1)
        assert window._motion_level() == 'even' and display.calls == []
    finally:
        window.close()


@pytest.mark.parametrize('unread', ['raises', 'no modes', 'no monitor', 'no rate'])
def test_auto_is_off_where_the_display_or_the_rate_cannot_be_read(tmp_path, monkeypatch, media,
                                                                  shipped_display_defaults, unread):
    """No answer without a reading: Off by default where the display's modes cannot be read, and for a video of
    unknown or variable rate; the page says why."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    if unread == 'raises':
        def refuse(device):
            raise OSError('EnumDisplaySettings failed')
        monkeypatch.setattr(display, 'modes', refuse)
    elif unread == 'no modes':
        display.available = []
    elif unread == 'no monitor':
        monkeypatch.setattr(display, 'device_for_window', lambda hwnd: '')
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], None if unread == 'no rate' else 23.976)
        assert refresh.motion_default() == 'off' and window._motion_level() == 'off' and window.motion_auto
        assert window.motion_menu()['auto'] == (
            "Auto gives Off here: the video's frame rate is unknown or variable. " + SWITCH if unread == 'no rate'
            else AUTO_UNREAD)
    finally:
        window.close()


@pytest.mark.parametrize('rates, speed, line', [
    ((24, 60), 1.25, "Auto gives Off here: this display has a 60 Hz mode for the video's 30 fps (24 fps at 1.25×). "
     + SWITCH),
    ((50,), 2.5, "Auto gives Off here: at 50 Hz the display is not faster than the video's 60 fps (24 fps at 2.5×). "
     + SWITCH),
])
def test_a_start_speed_names_the_rate_it_came_from(tmp_path, monkeypatch, media, shipped_display_defaults, rates,
                                                   speed, line):
    """The display mode is picked for the rate at the file's start speed: so is Auto's answer, and its line says
    where that rate came from."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, rates, desktop=max(rates),
                                                 settings={'speed': speed})
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 24.0)
        assert window._motion_level() == 'off' and window.motion_menu()['auto'] == line
    finally:
        window.close()


@pytest.mark.parametrize('saved, choice, auto', [
    (None, 'Off', True),                # nothing saved: Auto (Off where it gives Off, before a video too)
    ('auto', 'Off', True),              # saved by this build where nothing was chosen
    ('off', 'Off', False),              # a chosen Off, or an older install's default: stays Off
    ('even', 'Remove judder', False),
    ('smooth', 'Smooth', False),
    ('sometimes', 'Off', True),         # a value this build does not offer: said, and the default runs
])
def test_a_saved_motion_choice_stays_and_nothing_saved_is_auto(tmp_path, monkeypatch, media,
                                                               shipped_display_defaults, saved, choice, auto):
    """On a 60 Hz-only display with 23.976p (Auto: Remove judder): every saved choice stays as it is, Off included;
    nothing saved is Auto. Closing the window keeps the saved choice, including an absent or unrecognized key."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,),
                                                 settings={} if saved is None else {'motion': saved})
    try:
        assert window.motion_auto is auto and window.motion.currentText() == choice
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        assert window.motion_auto is auto
        assert window.motion.currentText() == ('Remove judder' if auto else choice)
    finally:
        window.close()
    assert window.settings.value('motion') == saved


def test_turning_motion_off_is_kept_as_the_page_says(tmp_path, monkeypatch, media, shipped_display_defaults):
    """Auto gave Remove judder; the switch turned off during a video: Off for that video (its own choice), the page
    no longer on Auto; the next video gets the preset's Auto. Saved to the preset: Off for every video, and saved
    as off (which the next start keeps: test_a_saved_motion_choice_stays_and_nothing_saved_is_auto)."""
    from luxacris import local_film
    from luxacris.player_ui import picture_rows
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        assert window.motion_menu()['auto'].endswith(SWITCH)
        row = next(r for r in picture_rows(window, 'post') if r.get('title') == 'Motion')
        assert row['checked'] and row['change'] == {'motion': 'Off'}
        window.set_picture(row['change'])
        assert not window.motion_auto and window._motion_level() == 'off' and motion_row(window) == ('', False)
        assert window.motion_default_line() == '' and window.motion_menu()['auto'] == ''
        auto_playing(window, fake, files['Ep 2.mkv'], 23.976)
        assert window.motion_auto and window._motion_level() == 'even'
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        assert not window.motion_auto and window._motion_level() == 'off'
        local_film.feature_of(window).save_to_preset()
        assert window.presets.defaults.values['post']['motion'] == 'Off'
        auto_playing(window, fake, files['Ep 2.mkv'], 23.976)
        assert not window.motion_auto and window._motion_level() == 'off'
    finally:
        window.close()
    assert window.presets.saved_working(window.presets.effect)['post']['motion'] == 'Off'


def test_where_remove_judder_cannot_run_the_auto_row_says_why(tmp_path, monkeypatch, media, shipped_display_defaults):
    """Off means off: Auto gives Remove judder, which cannot run on a linear-light output; the row says Auto, Off and
    why, as it would for Remove judder chosen."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        motion_running_at(window, 60.0)
        assert motion_row(window) == ('Auto · Remove judder', True) and window.motion_running
        window.display.target_seen({'gamma': 'linear'})
        window.display.target = window.display.signal_report[0]  # a linear-light output
        window.apply_picture()
        value, checked = motion_row(window)
        assert not window.motion_running and window.motion_auto and window._motion_level() == 'even'
        assert window._motion_level_value().startswith('Off · ') and value == 'Auto · ' + window._motion_level_value()
    finally:
        window.close()


def test_auto_is_a_motion_choice_the_viewer_picks_to_go_back_to_it(tmp_path, monkeypatch, media,
                                                                    shipped_display_defaults):
    """Auto is the Motion page's first choice (the menus, the remote and the browser's page read the one definition):
    ticked alone while chosen, its value what it gives for this video, its rule as its tip. A saved Off (a viewer's,
    or an older install's default) stays Off; picking Auto is the way back: during a video for that video, saved to
    the preset for every video, and saved as auto."""
    from luxacris import local_film
    from luxacris.local_control import Control
    from luxacris.player_ui import picture_rows
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,), settings={'motion': 'off'})
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        assert not window.motion_auto and window._motion_level() == 'off'
        choices = [r for r in picture_rows(window, 'motion') if r['kind'] == 'choice']
        assert [r['title'] for r in choices] == ['Auto', 'Remove judder', 'Partial', 'Smooth']
        assert (choices[0]['checked'], choices[0]['value'], choices[0]['change'], choices[0]['tip']) == (
            False, '', {'motion': 'Auto'}, local_refresh.AUTO_RULE)
        answer = Control(window).handle({'cmd': 'set', 'page': 'motion', 'row': 'Auto'})     # the menu's own row
        assert answer['ok'] and answer['clicked'], answer
        assert window.motion_auto and window._motion_level() == 'even'
        motion_running_at(window, 60.0)
        ticked = [(r['title'], r['value']) for r in picture_rows(window, 'motion')
                  if r['kind'] == 'choice' and r['checked']]
        assert ticked == [('Auto', 'Remove judder')] and motion_row(window) == ('Auto · Remove judder', True)
        auto_playing(window, fake, files['Ep 2.mkv'], 23.976)          # another video: the preset's Off
        assert not window.motion_auto and window._motion_level() == 'off'
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)          # Ep 1's own choice: Auto
        assert window.motion_auto and window._motion_level() == 'even'
        local_film.feature_of(window).save_to_preset()
        assert window.presets.defaults.values['post']['motion'] == 'Auto'
        auto_playing(window, fake, files['Ep 2.mkv'], 23.976)
        assert window.motion_auto and window._motion_level() == 'even'
    finally:
        window.close()
    assert window.presets.saved_working(window.presets.effect)['post']['motion'] == 'Auto'


def test_a_mode_picked_while_auto_gives_it_is_the_one_the_switch_keeps(tmp_path, monkeypatch, media,
                                                                        shipped_display_defaults):
    """The viewer's kept mode is Partial; Auto gives Remove judder; the viewer picks Remove judder (its level does not
    change, so the list sends no signal): a choice, Auto ends, and Remove judder is the mode the switch turns on
    again."""
    from luxacris.player_ui import picture_rows
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,), settings={'motionMode': 'partial'})
    try:
        assert window.motion_mode == 'Partial'
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        assert window.motion_auto and window._motion_level() == 'even' and window.motion_mode == 'Partial'
        window.set_picture(next(r for r in picture_rows(window, 'motion') if r.get('title') == 'Remove judder')['change'])
        assert (window.motion_auto, window.motion.currentText(), window.motion_mode) == (
            False, 'Remove judder', 'Remove judder')
        switch = next(r for r in picture_rows(window, 'post') if r.get('title') == 'Motion')
        window.set_picture(switch['change'])                    # off
        switch = next(r for r in picture_rows(window, 'post') if r.get('title') == 'Motion')
        assert switch['change'] == {'motion': 'Remove judder'}
    finally:
        window.close()


@pytest.mark.parametrize('fps, expected', [
    (24.0, ('even', 'held')),           # Match would switch to 24 Hz: another window's switch keeps it from it
    (25.0, ('off', 'fits')),            # the desktop's own 50 Hz fits: no switch needed
])
def test_another_players_switch_keeps_match_from_a_mode_and_auto_counts_it_as_none(tmp_path, monkeypatch, media,
                                                                                    shipped_display_defaults, fps,
                                                                                    expected):
    """Another running player window holds a display switch (its marker: 50 Hz for its 25p): Match switches nothing
    here, so a mode that needs a switch counts as none for Auto, with its own reason, in a window and in full
    screen; a mode the display already runs at still fits. Once that switch is let go and the display settles, the
    mode fits again."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (24, 50, 60), desktop=50)
    try:
        write_marker(local_refresh.MARKER, display.device, Mode(*UHD, 60), pid=os.getppid())
        auto_playing(window, fake, files['Ep 1.mkv'], fps)
        assert (refresh.default.level, refresh.default.why) == expected
        refresh.window_state(True, False)
        QTest.qWait(1)
        assert (refresh.default.level, refresh.default.why) == expected and window._motion_level() == expected[0]
        assert display.calls == []
        if expected[1] == 'held':
            assert refresh.status_line() == 'Another player window has changed the refresh rate'
            assert window.motion_menu()['auto'] == (
                "Auto gives Remove judder here: another player window has changed the refresh rate, so this "
                "display's 24 Hz mode for the video's 24 fps is not used, and at 50 Hz the video's frames show for "
                "uneven times. " + SWITCH)
            local_refresh.MARKER.unlink()                       # that player let its switch go
            settled(window)
            QTest.qWait(1)
            assert refresh.default.why == 'fits' and window._motion_level() == 'off'
    finally:
        window.close()


@pytest.mark.parametrize('why', ['speed', 'linear light'])
def test_the_motion_page_says_what_runs_and_autos_answer_beside_it(tmp_path, monkeypatch, media,
                                                                  shipped_display_defaults, why):
    """Off means off: Auto gives Remove judder, which then does not run, at a speed where it is not needed (24p at
    1.25x on 60 Hz: 30 fps, two refreshes a frame) or on a linear-light output. The page's status line says what
    runs, Auto's line what Auto gives and why, and no line says Remove judder evens out the frames."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 24.0)
        motion_running_at(window, 60.0)
        assert window.motion_running
        if why == 'speed':
            window.speed.setValue(1.25)
            QTest.qWait(1)
        else:
            window.display.target_seen({'gamma': 'linear'})
            window.display.target = window.display.signal_report[0]
            window.apply_picture()
        assert not window.motion_running and window.motion_auto and refresh.default.level == 'even'
        lines = motion_lines(window)
        assert window.motion_status in lines
        assert window.motion_status.startswith('Not needed' if why == 'speed' else 'Off · ')
        assert AUTO_ON.format(fps='24', hz=60) in lines
        assert not any('evens out' in line for line in lines)
        assert motion_row(window)[0] == 'Auto · ' + window._motion_level_value()
    finally:
        window.close()


def test_the_local_players_motion_tip_says_its_own_default(tmp_path, monkeypatch, media, shipped_display_defaults):
    """The Motion row's tip, its page's last line and the hidden list's tooltip say this player's default: Auto and its rule for this display."""
    from luxacris.player_ui import MOTION_TIP, picture_rows
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    try:
        tip = f'{MOTION_TIP} {local_refresh.AUTO_TIP}'
        assert next(r for r in picture_rows(window, 'post') if r.get('title') == 'Motion')['tip'] == tip
        assert picture_rows(window, 'motion')[-1] == {'kind': 'section', 'text': tip}
        assert window.motion.toolTip().startswith(tip) and 'Off by default' not in tip
    finally:
        window.close()


@pytest.mark.parametrize('rates, level', [((60,), 'Remove judder'), ((23, 60), 'Off')])
def test_the_remotes_motion_switch_is_the_switchs_own_click(tmp_path, monkeypatch, media, shipped_display_defaults,
                                                            rates, level):
    """The remote's (a tour's) `set post Motion <value>` is the switch's own click, as for every switch: following
    Auto, whatever level it gives, the switch is on, so `true` changes nothing (Auto stays) and `false` turns Motion
    off in Auto's place; `true` then puts back the kept mode. `clicked` says whether the switch changed."""
    from luxacris.local_control import Control
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, rates)
    control = Control(window)
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        assert window.motion_auto and window.motion.currentText() == level
        answers = [control.handle({'cmd': 'set', 'page': 'post', 'row': 'Motion', 'value': value})
                   for value in (True, False)]
        assert [(a['ok'], a['clicked'], a['row']['on']) for a in answers] == [(True, False, True), (True, True, False)]
        assert not window.motion_auto and window.motion.currentText() == 'Off'
        assert answers[1]['row']['value'] == motion_row(window)[0] == ''
        answer = control.handle({'cmd': 'set', 'page': 'post', 'row': 'Motion', 'value': True})
        assert answer['clicked'] and window.motion.currentText() == 'Remove judder'
    finally:
        window.close()


def test_an_open_motion_page_follows_autos_answer_where_its_level_stays(tmp_path, monkeypatch, media,
                                                                        shipped_display_defaults):
    """Auto's reason changes, its level not (at 120 Hz the 23.976 Hz mode gone while 23.976p plays: Off, now as every
    frame already shows as long): an open Motion page is drawn again with the new reason, with nothing else to
    draw it (the feature's own reading of a settled display; the window's scaling timer, which draws an open page
    too, has fired before and stays idle)."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (23, 120), desktop=120,
                                                 settings={'display/refresh_match': 'off'})
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        motion_running_at(window, 120.0)
        for _ in range(200):                                 # the file's own redraws come first
            QTest.qWait(10)
            if not window._scaling_timer.isActive():
                break
        menu = window.settings_menu
        menu.options('motion')
        monkeypatch.setattr(menu, 'isVisible', lambda: True)  # an open page, never shown
        assert 'this display has a 23.976 Hz mode' in menu._picture_shown
        assert not window._scaling_timer.isActive()
        display.available = [Mode(*UHD, 120)]
        refresh.display_settled()
        QTest.qWait(1)
        assert not window._scaling_timer.isActive()          # no redraw of its own in between
        assert (refresh.default.level, refresh.default.why) == ('off', 'even')
        assert 'already shows for the same time' in menu._picture_shown
    finally:
        window.close()


def test_a_rate_mpv_estimates_gives_off(tmp_path, monkeypatch, media, shipped_display_defaults):
    """A file without a frame rate of its own: mpv's estimate from its timestamps is no rate Auto (or Match) trusts,
    so Off by default and nothing read from the display."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], None)
        window.fps_request = fake.command('get_property', 'estimated-vf-fps')
        window._event({'request_id': window.fps_request, 'error': 'success', 'data': 24.0})
        QTest.qWait(1)
        assert window.picture_rate().estimated and window.picture_rate().fps == 24.0
        assert (refresh.motion_default(), refresh.default.why) == ('off', 'rate') and window._motion_level() == 'off'
        assert display.calls == []
    finally:
        window.close()


@pytest.mark.parametrize('desktop, exact, fps, expected', [
    (59, 59.0, 30.0, ('even', 'none')),             # a display at 59.000 Hz: 30p shows unevenly there
    (59, None, 30.0, ('off', 'even')),              # no exact reading: Windows' 59 stands for 59.94 Hz
    (119, None, 24.0, ('off', 'even')),             # 119 for 119.88 Hz: 24p's five refreshes, near enough
    (119, 120000 / 1001, 24.0, ('off', 'even')),
])
def test_auto_judges_the_cadence_at_the_rate_the_renderer_uses(tmp_path, monkeypatch, media,
                                                               shipped_display_defaults, desktop, exact, fps,
                                                               expected):
    """Auto's cadence is the display's rate as the renderer gets it (display_mode.window_rate: the exact rate, else
    the one Windows' whole rate stands for), not Windows' whole number."""
    class Exact(FakeModes):
        def exact_rate(self, device):
            return exact

    folder, files = media
    display = Exact(rates=(desktop,))
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (), desktop=desktop, display=display)
    monkeypatch.setattr(player_display, 'RATES', display)
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], fps)
        assert window.follow_display_rate() == (exact or display_mode.hz_rate(desktop))
        assert (refresh.default.level, refresh.default.why) == expected
    finally:
        window.close()


def test_auto_tells_the_window_only_where_its_level_changes(tmp_path, monkeypatch, media, shipped_display_defaults):
    """A settled display change that leaves Auto's level as it is does not put that level in place again; one that
    changes it does, once."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60, 120))
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        assert window._motion_level() == 'even'
        told, tell = [], window.motion_default_changed
        monkeypatch.setattr(window, 'motion_default_changed', lambda: (told.append(refresh.default.level), tell()))
        settled(window)
        QTest.qWait(1)
        assert told == []
        display.mode[display.device] = Mode(*UHD, 120)         # 23.976p shows evenly at 120 Hz
        settled(window)
        QTest.qWait(1)
        assert told == ['off'] and window._motion_level() == 'off'
    finally:
        window.close()


def test_a_refused_mode_leaves_auto_no_other_multiple(tmp_path, monkeypatch, media, shipped_display_defaults):
    """The display refuses the video's 24 Hz: Match tries no other whole multiple (48 Hz), so neither does Auto: the
    desktop's 60 Hz shows 24p unevenly, and Remove judder comes on."""
    folder, files = media
    display = FakeModes(rates=(24, 48, 60), accept=False)
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (), display=display)
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 24.0)
        assert refresh.default.why == 'fits'
        refresh.window_state(True, False)
        QTest.qWait(1)
        assert display.calls == [('switch', display.device, 24)] and display.mode[display.device].hz == 60
        assert (refresh.default.level, refresh.default.why, refresh.default.mode) == ('even', 'refused', 24)
        assert window._motion_level() == 'even'
    finally:
        window.close()


def test_auto_keeps_the_start_speeds_rate_at_a_display_change(tmp_path, monkeypatch, media, shipped_display_defaults):
    """Auto reads the rate at the file's start speed, as the display mode is picked: a speed changed during play
    (24p at 1.25x: 30 fps, which 60 Hz would fit) leaves its answer as it was at the display's next change."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 24.0)
        assert window._motion_level() == 'even'
        window.speed.setValue(1.25)
        QTest.qWait(1)
        settled(window)
        QTest.qWait(1)
        assert (refresh.default.level, refresh.default.why, refresh.default.rate) == ('even', 'none', 24.0)
        assert window._motion_level() == 'even'
    finally:
        window.close()


@pytest.mark.parametrize('policy', ['same', 'off'])
def test_a_level_set_on_the_list_ends_auto_before_the_picture_is_set(tmp_path, monkeypatch, media,
                                                                    shipped_display_defaults, policy):
    """The Motion list's level changed by anything but Auto is a choice: Auto ends before the picture is set, so
    Smooth asks the display for its highest mode at once (120 Hz in full screen)."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (24, 60, 120),
                                                 settings={'display/refresh_match': policy})
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        refresh.window_state(True, False)
        QTest.qWait(1)
        assert window.motion_auto and window._motion_level() == 'even' and display.calls == []
        window.motion.setCurrentText('Smooth')
        assert not window.motion_auto and window._motion_level() == 'smooth'
        assert display.calls == [('switch', display.device, 120)]
    finally:
        window.close()


def test_a_saved_auto_is_read_without_a_note(tmp_path, monkeypatch, media, shipped_display_defaults):
    """`auto`, saved at each close while Auto is followed, is offered at the next start: Auto, said nowhere; a value
    this build does not offer is said, and Auto runs (the control)."""
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,), settings={'motion': 'auto'})
    try:
        assert window.motion_auto and 'Motion: the saved choice' not in window.backend.last_log
    finally:
        window.close()
    (tmp_path / 'b').mkdir()
    window, fake, refresh, display = auto_player(tmp_path / 'b', monkeypatch, (60,), settings={'motion': 'retired'})
    try:
        assert window.motion_auto
        assert 'Player: Motion: the saved choice retired is not offered, Auto runs' in window.backend.last_log
    finally:
        window.close()


def test_with_nothing_playing_the_switch_and_the_summary_say_auto_alone(tmp_path, monkeypatch, media,
                                                                        shipped_display_defaults):
    """Following Auto with nothing playing, the row reads Auto beside its switch, which shows the setting (on), and
    the summary names no Motion, before the first video and after one that got Remove judder (the level kept for a
    queue's next video runs nothing); the switch turns Motion off in Auto's place, and the page has no kept line."""
    from luxacris.player_ui import kept_line, picture_rows
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    try:
        assert motion_row(window) == ('Auto', True) and 'Motion' not in window.picture_summary()
        # the page's whole lines: Auto's, the display's, the tip; no status line (nothing runs) and no kept line
        assert motion_lines(window) == [line for key in ('auto', 'display', 'tip')
                                        if (line := window.motion_menu()[key])]
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        motion_running_at(window, 60.0)
        assert motion_row(window) == ('Auto · Remove judder', True)
        window.close_file()
        QTest.qWait(1)
        assert window._motion_level() == 'even' and window.motion_auto       # kept for the next video
        assert motion_row(window) == ('Auto', True) and 'Motion' not in window.picture_summary()
        # the status of the level kept for the next video, then Auto's lines; no kept line
        assert motion_lines(window) == [MOTION_WAITING, *(line for key in ('auto', 'display', 'tip')
                                                          if (line := window.motion_menu()[key]))]
        switch = next(r for r in picture_rows(window, 'post') if r.get('title') == 'Motion')
        assert switch['change'] == {'motion': 'Off'}
    finally:
        window.close()


@pytest.mark.parametrize('rates, saved, speed, prepared', [
    ((60,), None, 1.0, True),       # Auto gives the 23.976p clips Remove judder on this display
    ((23, 60), None, 1.0, False),   # a mode fits them: Off
    ((23, 60), None, 0.75, True),   # at 0.75x (17.98 fps) no mode fits: Remove judder at 60 Hz
    ((60,), None, 1.25, False),     # at 1.25x (29.97 fps) 60 Hz is a whole multiple: Off
    ((60,), None, 0.75, True),
    ((60,), 'off', 1.0, False),     # a level chosen counts as it is
    ((23, 60), 'smooth', 1.0, True),
])
def test_the_preparation_counts_motion_as_its_calibration_clips_get_it(tmp_path, monkeypatch, media,
                                                                       shipped_display_defaults, rates, saved,
                                                                       speed, prepared):
    """The calibration clips play with what Auto gives them on this display at the speed they start from (the
    player's saved one), as the films of their rate do (Fit to this GPU measures the chain those get); the
    preparation counts Motion on where that is Remove judder, so its programs are prepared before the screen's
    calibration, and only then. Nothing switches the display."""
    from luxacris import prepare_screen
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, rates, settings={
        'speed': speed, **({} if saved is None else {'motion': saved})})
    try:
        assert window.speed.value() == speed
        assert window._prepare_context({'api': 'd3d11'}).motion is prepared
        clip = tmp_path / 'calibration.mkv'
        clip.write_bytes(b'x')
        window.calibrate(prepare_screen.Calibration(clip, '1080p SDR'), lambda ok: None)
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        pictures(window, fake, prepare_screen.CALIBRATIONS[0].fps)
        QTest.qWait(1)
        assert refresh.start_speed == speed
        assert window.calibrating() and (window._motion_level() != 'off') is prepared
        assert display.calls == []
    finally:
        window.close()


def test_auto_logs_a_failed_reading_of_the_modes_once_until_one_works(tmp_path, monkeypatch, media,
                                                                      shipped_display_defaults, caplog):
    """The display's modes that cannot be read give Off and one log entry, not one at each reading (in a window, where
    Match reads nothing); a reading that works and a failure after it log again."""
    import logging
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    broken, modes = {'on': True}, display.modes

    def read(device):
        if broken['on']:
            raise OSError('EnumDisplaySettings failed')
        return modes(device)

    monkeypatch.setattr(display, 'modes', read)

    def failures():
        return [r for r in caplog.records if r.name == 'luxacris.local_refresh'
                and r.getMessage() == 'reading the display modes failed']

    try:
        with caplog.at_level(logging.ERROR, logger='luxacris.local_refresh'):
            auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
            for _ in range(3):
                refresh.evaluate()
            assert len(failures()) == 1 and refresh.default.why == 'unread'
            broken['on'] = False
            refresh.evaluate()
            assert refresh.default.why == 'none'
            broken['on'] = True
            refresh.evaluate()
            refresh.evaluate()
            assert len(failures()) == 2
    finally:
        window.close()


def motion_shaders_sent(fake, start, end=None):
    """Motion's shaders in the glsl-shaders mpv was sent, calls `start` to `end`."""
    found = []
    for call in fake.calls[start:end]:
        if call[:2] == ('set_property', 'glsl-shaders'):
            items = call[2].split(';') if isinstance(call[2], str) else list(call[2] or [])
            found += [os.path.basename(item) for item in items if os.path.basename(item).startswith('motion-')]
    return found


@pytest.mark.parametrize('saved, rates, answer', [
    ('even', (24, 60), ('off', 'fits')),        # Remove judder chosen; Auto then gives Off (a 24 Hz mode fits)
    ('even', (60,), ('even', 'none')),          # Remove judder chosen; Auto then gives it (no mode fits)
    ('partial', (24, 60), ('off', 'fits')),
    ('off', (24, 60), ('off', 'fits')),
])
def test_a_level_chosen_before_auto_is_off_until_autos_first_answer(tmp_path, monkeypatch, media,
                                                                    shipped_display_defaults, saved, rates, answer):
    """A level chosen and saved, then Auto picked with nothing playing: Off at once (the level chosen is none of
    Auto's), and the first video, 24p on a 60 Hz desktop, keeps Off until Auto's answer, which then runs: mpv is sent
    no Motion before it, Remove judder after it where Auto gives it."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, rates, settings={'motion': saved})
    try:
        assert not window.motion_auto and window._motion_level() == saved
        window.set_picture({'motion': 'Auto'})
        assert window.motion_auto and window._motion_level() == 'off' and motion_row(window) == ('Auto', True)
        motion_running_at(window, 60.0)                         # mpv's window at home: its size and rate
        start = len(fake.calls)
        load(window, fake, files['Ep 1.mkv'])
        decoded(window, 24.0)                                   # the first decoded frame: the rate not settled yet
        motion_running_at(window, 60.0)
        assert refresh.motion_default() is None
        assert window._motion_level() == 'off' and not window.motion_running and motion_row(window) == ('Auto · …', True)
        pending = len(fake.calls)
        filtered(window, fake)
        QTest.qWait(1)                                          # Auto's answer followed once the event loop turns
        assert (refresh.default.level, refresh.default.why) == answer and window.motion_auto
        assert window._motion_level() == answer[0] and window.motion_running is (answer[0] == 'even')
        assert motion_shaders_sent(fake, start, pending) == []
        assert bool(motion_shaders_sent(fake, pending)) is (answer[0] == 'even')
        assert display.calls == []
    finally:
        window.close()


def test_autos_own_level_carries_into_the_next_video_until_its_answer(tmp_path, monkeypatch, media,
                                                                      shipped_display_defaults):
    """The pending rule's own case: Auto gives a 23.976p video Remove judder at 60 Hz (no mode fits); the queue's
    next video keeps it until its own answer, with no Off between them, also where Auto is picked again
    meanwhile."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        motion_running_at(window, 60.0)
        assert refresh.default.level == 'even' and window.motion_running
        levels = []
        window.motion.currentTextChanged.connect(levels.append)
        load(window, fake, files['Ep 2.mkv'])
        decoded(window, 23.976)
        motion_running_at(window, 60.0)
        assert refresh.motion_default() is None and window._motion_level() == 'even' and window.motion_running
        window.set_picture({'motion': 'Auto'})                 # Auto again while it is chosen
        assert window.motion_auto and window._motion_level() == 'even'
        filtered(window, fake)
        QTest.qWait(1)
        assert refresh.default.level == 'even' and window.motion_running and levels == []
    finally:
        window.close()


class WindowsRate(FakeModes):
    """A display whose exact rate is `exact` (None: not read), its whole rate as the test sets the mode."""
    exact = None

    def exact_rate(self, device):
        return self.exact


@pytest.mark.parametrize('desktop', [0, 1])
def test_a_desktop_rate_windows_does_not_give_is_not_known_to_auto(tmp_path, monkeypatch, media,
                                                                   shipped_display_defaults, desktop):
    """Windows' mode at the hardware's default value (0 or 1) and no exact rate: the renderer gets no rate, and
    Auto, reading the rate the same way, gives Off as for a rate not known (not 'at 1 Hz'); with an exact rate both
    read it, and Auto gives Remove judder at it (the control)."""
    folder, files = media
    display = WindowsRate(rates=(60,))
    window, fake, refresh, _ = auto_player(tmp_path, monkeypatch, (), desktop=desktop, display=display)
    monkeypatch.setattr(player_display, 'RATES', display)
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 24.0)
        assert window.follow_display_rate() is None
        assert (refresh.default.level, refresh.default.why) == ('off', 'hz') and window._motion_level() == 'off'
        assert window.motion_menu()['auto'] == f'Auto gives Off here: the rate this display runs at is not known. {SWITCH}'
        display.exact = 60.0
        settled(window)
        QTest.qWait(1)
        assert window.follow_display_rate() == 60.0
        assert (refresh.default.level, refresh.default.why) == ('even', 'none') and window._motion_level() == 'even'
        assert 'and at 60 Hz the video' in window.motion_menu()['auto']
        assert display.calls == []
    finally:
        window.close()


@pytest.mark.parametrize('owner', ['ended', 'this one'])
def test_a_marker_no_other_running_player_holds_keeps_nothing_from_auto_or_match(tmp_path, monkeypatch, media,
                                                                                  shipped_display_defaults, owner):
    """A marker whose player has ended (its process started at another time) or this process's own holds nothing:
    the 24 Hz mode fits for Auto (Off) and Match takes it in full screen; a running player's marker keeps both from
    it (the control: test_another_players_switch_keeps_match_from_a_mode_and_auto_counts_it_as_none)."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (24, 50, 60), desktop=50)
    try:
        pid = os.getpid() if owner == 'this one' else os.getppid()
        write_marker(local_refresh.MARKER, display.device, Mode(*UHD, 60), pid=pid,
                     started=1.0 if owner == 'ended' else None)
        auto_playing(window, fake, files['Ep 1.mkv'], 24.0)
        assert (refresh.default.level, refresh.default.why) == ('off', 'fits') and display.calls == []
        refresh.window_state(True, False)
        QTest.qWait(1)
        assert ('switch', display.device, 24) in display.calls and refresh.status_line() != (
            'Another player window has changed the refresh rate')
    finally:
        window.close()


def test_a_mode_added_while_motion_is_chosen_counts_when_auto_is_picked_again(tmp_path, monkeypatch, media,
                                                                             shipped_display_defaults):
    """Auto gives Remove judder (60 Hz only); Off chosen; the display gains a 24 Hz mode meanwhile: Auto picked
    again gives its answer for the modes the display has now at once (Off, the mode fits), not the old one for a
    moment."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 24.0)
        motion_running_at(window, 60.0)
        assert refresh.default.level == 'even' and window.motion_running
        window.set_picture({'motion': 'Off'})
        display.available.append(Mode(*UHD, 24))
        settled(window)
        QTest.qWait(1)
        levels = []
        window.motion.currentTextChanged.connect(levels.append)
        window.set_picture({'motion': 'Auto'})
        assert window.motion_auto and window._motion_level() == 'off' and not window.motion_running
        assert refresh.default.why == 'fits' and levels == [] and display.calls == []
    finally:
        window.close()


def test_an_open_motion_page_follows_a_new_desktop_rate_with_the_same_answer(tmp_path, monkeypatch, media,
                                                                            shipped_display_defaults):
    """Auto gives Remove judder at 60 Hz (no mode fits); the desktop goes to 50 Hz: the same level and reason at
    another rate, and an open Motion page says 50 Hz, drawn again by Auto's own reading of the settled display (the
    window's scaling timer, which draws it too, has fired before and stays idle)."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (50, 60))
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        motion_running_at(window, 60.0)
        for _ in range(200):
            QTest.qWait(10)
            if not window._scaling_timer.isActive():
                break
        menu = window.settings_menu
        menu.options('motion')
        monkeypatch.setattr(menu, 'isVisible', lambda: True)  # an open page, never shown
        assert 'and at 60 Hz' in menu._picture_shown and not window._scaling_timer.isActive()
        display.mode[display.device] = Mode(*UHD, 50)
        refresh.display_settled()
        QTest.qWait(1)
        assert not window._scaling_timer.isActive()
        assert (refresh.default.level, refresh.default.why, refresh.default.hz) == ('even', 'none', 50)
        assert 'and at 50 Hz' in menu._picture_shown and 'and at 60 Hz' not in menu._picture_shown
    finally:
        window.close()


def test_a_level_chosen_reads_on_with_nothing_playing(tmp_path, monkeypatch, media, shipped_display_defaults):
    """Nothing playing reads the switch off only for Auto's own level (test_with_nothing_playing_the_switch_and_the_
    summary_say_auto_alone): Remove judder chosen and saved, the switch is on and the summary names Motion."""
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,), settings={'motion': 'even'})
    try:
        assert not window.motion_auto and not window.video_params
        assert motion_row(window) == ('Remove judder', True) and 'Motion' in window.picture_summary().split(' · ')
    finally:
        window.close()


def test_the_remotes_set_of_another_switch_leaves_auto(tmp_path, monkeypatch, media, shipped_display_defaults):
    """Auto gives Remove judder; the remote sets Sharpening to the state it has already: Motion is not touched and
    Auto stays (only the Motion switch's set is a choice of Motion)."""
    from luxacris.local_control import Control
    from luxacris.player_ui import picture_rows
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        motion_running_at(window, 60.0)
        sharpen = next(r for r in picture_rows(window, 'post') if r.get('title') == 'Sharpening')
        answer = Control(window).handle({'cmd': 'set', 'page': 'post', 'row': 'Sharpening',
                                         'value': bool(sharpen['checked'])})
        assert answer['ok'] and window.motion_auto and window._motion_level() == 'even'
        assert motion_row(window) == ('Auto · Remove judder', True)
    finally:
        window.close()


@pytest.mark.parametrize('fps', [60.0, None])
@pytest.mark.parametrize('desktop', [0, 1, 50])
def test_matchs_lines_name_no_rate_where_windows_gives_none(tmp_path, monkeypatch, media, shipped_display_defaults,
                                                            desktop, fps):
    """In full screen Match keeps the display (no mode at 60 fps; a file with no rate of its own) and, before mpv
    reports the rate it renders at, its lines read Windows' rate. Windows' 0 or 1 (the hardware's default) with no
    exact rate is no rate, as for the renderer and Auto: no 'Frames skipped' at '1 Hz', no rate on the row; at 50 Hz
    (the control) the status says frames are skipped and the row names the rate kept."""
    folder, files = media
    display = WindowsRate(rates=(50,))
    window, fake, refresh, _ = auto_player(tmp_path, monkeypatch, (), desktop=desktop, display=display)
    monkeypatch.setattr(player_display, 'RATES', display)
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], fps)
        if fps is None:
            window.fps_request = fake.command('get_property', 'estimated-vf-fps')
            window._event({'request_id': window.fps_request, 'error': 'success', 'data': 24.0})
            QTest.qWait(1)
        refresh.window_state(True, False)
        QTest.qWait(1)
        assert window.display_fps is None and display.calls == []
        status, row = refresh.status_line(), refresh.row_value()
        if fps is None:
            assert status == 'Frame rate unknown or variable: the display keeps its rate'
            assert row == ('50 Hz · variable fps' if desktop == 50 else 'On · variable fps')
        elif desktop == 50:
            assert status == 'Frames skipped: 60 fps on a 50 Hz display' and row == 'On · frames skipped'
        else:
            assert 'Frames skipped' not in status and 'Hz' not in row and 'frames skipped' not in row
    finally:
        window.close()


def test_auto_reads_a_rate_known_late_once_mpv_reports_it(tmp_path, monkeypatch, media, shipped_display_defaults):
    """Windows' 1 and no exact rate when the video's rate settles: Auto gives Off, the rate not known. mpv reporting
    the rate it renders at (display-fps) reads Auto again: while the exact rate still reads nothing it stays Off and
    says why; once it reads (60 Hz), the next report gives Remove judder without a display notice (mpv's order)."""
    folder, files = media
    display = WindowsRate(rates=(60,))
    window, fake, refresh, _ = auto_player(tmp_path, monkeypatch, (), desktop=1, display=display)
    monkeypatch.setattr(player_display, 'RATES', display)
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 24.0)
        assert (refresh.default.level, refresh.default.why) == ('off', 'hz')
        window._event({'event': 'property-change', 'name': 'display-fps', 'data': 60.0})
        QTest.qWait(1)
        assert (refresh.default.level, refresh.default.why) == ('off', 'hz') and window._motion_level() == 'off'
        assert window.motion_menu()['auto'] == f'Auto gives Off here: the rate this display runs at is not known. {SWITCH}'
        display.exact = 60.0
        window._event({'event': 'property-change', 'name': 'display-fps', 'data': 60.0})
        QTest.qWait(1)
        assert (refresh.default.level, refresh.default.why) == ('even', 'none') and window._motion_level() == 'even'
        assert window.motion_menu()['auto'] == AUTO_ON.format(fps='24', hz=60) and display.calls == []
    finally:
        window.close()


@pytest.mark.parametrize('desktop', [0, 1])
@pytest.mark.parametrize('rates, exact, fps, level, line', [
    ((60,), 60.0, 23.976, 'even', AUTO_ON.format(fps='23.976', hz=60)),
    ((60, 120), 120.0, 23.976, 'off', AUTO_EVEN.format(hz=120, fps='23.976')),
    ((50,), 50.0, 60.0, 'off', "Auto gives Off here: at 50 Hz the display is not faster than the video's 60 fps. "
     + SWITCH),
])
def test_autos_line_names_the_exact_rate_where_windows_gives_no_whole_rate(tmp_path, monkeypatch, media,
                                                                          shipped_display_defaults, desktop, rates,
                                                                          exact, fps, level, line):
    """Windows' whole rate 0 or 1 (the hardware's default) while the exact rate reads: Auto and the renderer read the
    exact rate, and each of Auto's lines that names the display's rate names it."""
    folder, files = media
    display = WindowsRate(rates=rates)
    display.exact = exact
    window, fake, refresh, _ = auto_player(tmp_path, monkeypatch, (), desktop=desktop, display=display)
    monkeypatch.setattr(player_display, 'RATES', display)
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], fps)
        assert window.follow_display_rate() == exact and refresh.default.level == level
        assert window.motion_menu()['auto'] == line and display.calls == []
    finally:
        window.close()


def test_auto_picked_while_a_chosen_level_runs_before_the_rate_settles_puts_off(tmp_path, monkeypatch, media,
                                                                                shipped_display_defaults):
    """Remove judder chosen and running on a video whose rate is not settled yet (a 24 Hz mode: Auto will give Off);
    Auto picked then: Off at once, and mpv's last glsl-shaders holds no Motion shader while Off shows."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (24, 60), settings={'motion': 'even'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        decoded(window, 24.0)
        motion_running_at(window, 60.0)
        assert window.motion_running and motion_shaders_sent(fake, 0) and refresh.motion_default() is None
        start = len(fake.calls)
        window.set_picture({'motion': 'Auto'})
        sets = [i for i, call in enumerate(fake.calls) if i >= start and call[:2] == ('set_property', 'glsl-shaders')]
        assert window.motion_auto and window._motion_level() == 'off' and not window.motion_running
        assert sets and motion_shaders_sent(fake, sets[-1]) == []
        filtered(window, fake)
        QTest.qWait(1)
        assert refresh.default.level == 'off' and window.motion_auto and display.calls == []
    finally:
        window.close()


@pytest.mark.parametrize('chosen', ['Remove judder', 'Partial', 'Off'])
def test_auto_picked_with_its_answer_known_goes_straight_to_it(tmp_path, monkeypatch, media, shipped_display_defaults,
                                                              chosen):
    """A video playing, its rate settled (23.976p on a 60 Hz-only display: Auto gives Remove judder); a level chosen,
    then Auto picked: the level goes straight to Remove judder, no Off between (the list signals once at most, and
    mpv is never sent glsl-shaders without Motion's)."""
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    try:
        motion_running_at(window, 60.0)
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        window.set_picture({'motion': chosen})
        assert not window.motion_auto and refresh.motion_default() == 'even'
        levels = []
        window.motion.currentTextChanged.connect(levels.append)
        start = len(fake.calls)
        window.set_picture({'motion': 'Auto'})
        QTest.qWait(1)
        sets = [i for i, call in enumerate(fake.calls) if i >= start and call[:2] == ('set_property', 'glsl-shaders')]
        assert window.motion_auto and window._motion_level() == 'even' and window.motion_running
        assert levels == ([] if chosen == 'Remove judder' else ['Remove judder'])
        assert all(motion_shaders_sent(fake, i, i + 1) for i in sets)
    finally:
        window.close()


@pytest.mark.parametrize('rates, answer', [((24, 60), 'off'), ((60,), 'even')])
def test_a_videos_own_level_does_not_run_into_the_next_videos_auto(tmp_path, monkeypatch, media,
                                                                   shipped_display_defaults, rates, answer):
    """Auto chosen (the Defaults preset); Remove judder chosen during video 1 is that video's own (local_film). Video
    2 gets the preset's Auto back: Off until Auto's answer for it (no Motion shader before it), then that answer."""
    from luxacris import local_film
    folder, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, rates)
    film = local_film.feature_of(window)
    try:
        motion_running_at(window, 60.0)
        auto_playing(window, fake, files['Ep 1.mkv'], 24.0)
        window.set_picture({'motion': 'Remove judder'})
        assert film.own() == {'post': {'motion': 'Remove judder'}} and not window.motion_auto and window.motion_running
        start = len(fake.calls)
        load(window, fake, files['Ep 2.mkv'])
        decoded(window, 24.0)
        motion_running_at(window, 60.0)
        assert window.motion_auto and window._motion_level() == 'off' and not window.motion_running
        assert refresh.motion_default() is None
        pending = len(fake.calls)
        filtered(window, fake)
        QTest.qWait(1)
        assert motion_shaders_sent(fake, start, pending) == []
        assert window.motion_auto and window._motion_level() == answer and film.own() == {} and display.calls == []
    finally:
        window.close()


def test_local_auto_retries_after_the_display_rate_changes(tmp_path, monkeypatch, media, shipped_display_defaults):
    from test_motion import confirm_slow_at_60
    _, files = media
    window, fake, refresh, display = auto_player(tmp_path, monkeypatch, (60,))
    try:
        auto_playing(window, fake, files['Ep 1.mkv'], 23.976)
        motion_running_at(window, 60)
        confirm_slow_at_60(window)
        display.available = [Mode(*UHD, 60), Mode(*UHD, 120)]
        for hz, expected in ((120, 'Auto · off'), (60, 'Auto · Remove judder')):
            display.mode[display.device] = Mode(*UHD, hz)
            refresh.display_settled()
            window._event({'event': 'property-change', 'name': 'display-fps', 'data': hz})
            QTest.qWait(1)
            assert motion_row(window) == (expected, True)
        assert window.motion_running
    finally:
        window.close()


@pytest.fixture
def browser_video(shipped_display_defaults, modes, bridge, monkeypatch):
    """The real window and bridge, with a recorded mpv and two ordinary Qt window states off-screen."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QWindowStateChangeEvent
    from test_overlay import Surface
    window = bridge.window
    bridge.overlay.surface = Surface()
    fake = Fake()
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda _: True))
    monkeypatch.setattr(window.backend, 'command', fake.command)
    window.browser_refresh.set_hold(0)
    window.show()

    def fullscreen(on):
        monkeypatch.setattr(window, 'isFullScreen', lambda: on)
        window.changeEvent(QWindowStateChangeEvent(Qt.WindowState.WindowNoState))

    def play(fps):
        window.loading, window.loaded = True, False
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        pictures(window, fake, fps)

    return window, fake, modes, fullscreen, play


def test_youtube_refresh_choices_in_the_window(browser_video):
    window, fake, modes, fullscreen, play = browser_video
    menu = window.settings_menu
    menu.options('video')

    def button(title):
        return next(b for b in menu.focus_stops() if b.property('title') == title)

    assert next(value for name, value, _, _ in menu.main_rows() if name == 'Video') == window.browser_refresh.menu_value()
    button('Refresh rate').click()
    match, sync = local_refresh.MATCH_TITLE, local_refresh.SYNC_TITLE
    assert menu.page == 'refresh' and menu.PARENTS['refresh'] == 'video'
    assert window.browser_refresh.policy == 'same' and window.video_sync_choice() == 'display-resample'
    button(sync).click()
    assert window.settings.value('display/refresh_sync') == 'audio' and sets(fake, 'video-sync')[-1] == 'audio'
    button(match).click()
    assert window.settings.value('display/refresh_match') == 'off'
    play(24)
    fullscreen(True)
    assert modes.calls == []
    button(match).click()
    assert window.motion_matched_hold() and window.refresh_rate_now() == '24 Hz'
    assert menu.status_note.text() == 'Now 24 Hz for 24 fps video · desktop 60 Hz'
    fullscreen(False)
    assert modes.calls == [('switch', modes.device, 24), ('restore', modes.device)]


def test_youtube_holds_the_mode_through_eof_replay_and_playlist_entries(browser_video, monkeypatch):
    window, fake, modes, fullscreen, play = browser_video
    fullscreen(True)
    play(24)
    resume = window.youtube_resume
    writes = []
    monkeypatch.setattr(resume.library, 'record_youtube', lambda *args: writes.append(args))
    resume.video = 'aqz-KE-bpKQ'
    resume.timer.start()
    for name, value in [('duration', 600), ('time-pos', 596), ('eof-reached', True)]:
        window._event({'event': 'property-change', 'name': name, 'data': value})
    assert writes == [(resume.video, 596, 600)]
    fullscreen(True)    # a window-state notification while the last frame still owns this mode
    assert window.loaded and window.browser_refresh.ended and window.refresh_rate_now() == '24 Hz'
    eof(window, False)
    window._event({'event': 'end-file', 'reason': 'eof'})
    assert window.loaded and window.refresh_rate_now() == '24 Hz'
    play(24)
    play(25)
    assert modes.calls == [('switch', modes.device, 24), ('switch', modes.device, 50)]
    window._event({'event': 'end-file', 'reason': 'error'})
    assert not window.loaded and modes.calls[-1] == ('restore', modes.device)
    assert not local_refresh.MARKER.exists()


@pytest.mark.parametrize('level', ['Partial', 'Smooth'])
def test_youtube_motion_uses_the_highest_mode_and_returns_to_match(browser_video, level):
    window, fake, modes, fullscreen, play = browser_video
    modes.available.append(Mode(*UHD, 120))
    play(24)
    window._event({'event': 'property-change', 'name': 'display-fps', 'data': 60})
    assert window.motion_default() == 'off'   # 24 Hz is available for full screen
    fullscreen(True)
    assert window.motion_default() == 'off' and '24 Hz' in window.motion_default_line()
    window.set_picture({'motion': level})
    assert window.motion_display_hz() == 120 and window.refresh_rate_now() == '120 Hz'
    assert window.motion_display_note() == "The display runs at 120 Hz for Motion; the video's rate again when Motion is off."
    window.set_picture({'motion': 'Auto'})
    assert window.motion_matched_hold() and window.refresh_rate_now() == '24 Hz'
    window.close()
    assert modes.calls == [('switch', modes.device, 24), ('switch', modes.device, 120),
                           ('switch', modes.device, 24), ('restore', modes.device)]


def test_the_page_and_a_released_tab_cannot_hold_a_display_mode(browser_video, monkeypatch):
    window, fake, modes, fullscreen, play = browser_video
    bridge = window.browser_bridge
    play(24)
    fullscreen(True)
    assert window.refresh_rate_now() == '24 Hz'
    video = {'video': 'aqz-KE-bpKQ'}
    state = bridge.handle(dict(video, action='mode', value='attached', page='motion'))
    fullscreen(True)    # even a later fullscreen notification cannot switch under the page
    assert not window.motion_matched_hold()
    match, sync = state['pages']['motion']['rows'][-2:]
    assert match['kind'] == sync['kind'] == 'toggle'
    assert match['title'] == local_refresh.MATCH_TITLE and match['enabled'] is False
    assert 'change' not in match and 'browser is under the picture' in match['tip']
    assert 'Playback location → Detached window' in match['tip']
    assert sync['title'] == local_refresh.SYNC_TITLE and sync['checked']
    assert '--video-sync=display-resample' in window.mpv_arguments()
    assert sets(fake, 'video-sync')[-1] == 'display-resample'
    sync_off = bridge.handle(dict(video, action=sync['action'], value=sync['change'], page='motion'))
    assert not sync_off['pages']['motion']['rows'][-1].get('checked')
    assert sets(fake, 'video-sync')[-1] == 'audio'
    window._event({'event': 'property-change', 'name': 'display-fps', 'data': 60})
    window._motion_follow_default()
    motion_running_at(window, 60)
    assert window.motion_default() == 'even' and sets(fake, 'video-sync')[-1] == 'display-resample'
    assert modes.calls == [('switch', modes.device, 24), ('restore', modes.device)]
    bridge.handle(dict(video, action='mode', value='detached'))
    assert window._motion_level() == 'off' and window.refresh_rate_now() == '24 Hz'
    assert sets(fake, 'video-sync')[-1] == 'audio'
    # The tab gives playback back while the TV is switching. It was playing before the hold.
    window.browser_refresh.set_hold(2)
    window.browser_refresh.set_policy('off')
    window.browser_refresh.set_policy('same')
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})
    assert window.browser_refresh.held
    assert bridge.handle({'action': 'status'})['paused'] is False
    before = len(sets(fake, 'pause'))
    hidden_at = []
    hide = window.hide
    def hide_window():
        window.picture_rate_changed()   # a final report during handoff still belongs to the parked player
        hidden_at.append(window.refresh_rate_now())
        hide()
    monkeypatch.setattr(window, 'hide', hide_window)
    reply = bridge.handle(dict(video, action='release'))
    assert hidden_at == [None] and sets(fake, 'pause')[before:] == [True]
    assert reply['paused'] is False
    fullscreen(True)
    assert window.refresh_rate_now() is None and not local_refresh.MARKER.exists()
    assert modes.calls == [('switch', modes.device, 24), ('restore', modes.device)] * 3


@pytest.mark.parametrize('ending', ['renderer_lost', 'renderer_exit'])
def test_browser_renderer_restart_keeps_the_mode_and_the_viewers_pause(browser_video, ending):
    window, fake, modes, fullscreen, play = browser_video
    refresh = window.browser_refresh
    refresh.set_hold(2)
    play(24)
    fullscreen(True)
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})
    assert refresh.held and window.paused
    if ending == 'renderer_lost':
        window.backend.renderer_lost.emit('display driver reset')
    else:
        window.backend.was_ready = window.backend._framed = True
        window.backend._finished(1, window.backend.process.ExitStatus.CrashExit)
    window._restart_timer.stop()
    assert window.restart_pending and window._resume['paused'] is False and not refresh.held
    assert modes.calls == [('switch', modes.device, 24)]
    window.backend.failed = True
    window.backend.error.emit('The renderer could not restart.')
    assert modes.calls[-1] == ('restore', modes.device)


@pytest.mark.parametrize('reopen', [False, True])
def test_browser_load_during_the_tv_hold_uses_its_own_pause(browser_video, reopen):
    window, fake, modes, fullscreen, play = browser_video
    refresh = window.browser_refresh
    refresh.set_hold(2)
    play(24)
    fullscreen(True)
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})
    token = refresh._hold_token
    if reopen:
        window.url.setText(window.source)
        window.open_source(resume=True)
    else:
        window.browser_bridge.handle(dict(action='open', url='https://youtu.be/dQw4w9WgXcQ', mode='detached', paused=True))
    assert fake.named('loadfile')[-1][-1]['pause'] == ('no' if reopen else 'yes')
    assert not refresh.held
    window._event({'event': 'start-file'})
    window._event({'event': 'file-loaded'})
    before = sets(fake, 'pause')
    refresh._release_hold(token)
    assert sets(fake, 'pause') == before


def test_browser_playlist_entry_cancels_the_previous_entries_tv_hold(browser_video):
    window, fake, modes, fullscreen, play = browser_video
    refresh = window.browser_refresh
    refresh.set_hold(2)
    play(24)
    fullscreen(True)
    token = refresh._hold_token
    window._event({'event': 'start-file'})
    assert not refresh.held
    before = sets(fake, 'pause')
    refresh._release_hold(token)
    assert sets(fake, 'pause') == before


@pytest.mark.parametrize('paused', [True, False])
def test_browser_pause_command_during_the_hold_keeps_the_viewers_choice(browser_video, paused):
    window, fake, modes, fullscreen, play = browser_video
    refresh = window.browser_refresh
    refresh.set_hold(2)
    play(24)
    fullscreen(True)
    token = refresh._hold_token
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})
    bridge = window.browser_bridge
    reply = bridge.handle(dict(action='pause', video='aqz-KE-bpKQ', value=paused))
    assert reply['paused'] is paused and not refresh.held
    before = sets(fake, 'pause')
    refresh._release_hold(token)
    assert sets(fake, 'pause') == before and before[-1] is paused


def test_local_renderer_loss_during_the_tv_hold_keeps_playing(tmp_path, monkeypatch, media, modes):
    window, _, refresh = playing(tmp_path, monkeypatch, media[1], fps=24, hold=2)
    try:
        refresh.window_state(True, False)
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        window.backend.renderer_lost.emit('device lost')
        window._restart_timer.stop()
        assert window._resume['paused'] is False and not refresh.held
        assert modes.calls == [('switch', modes.device, 24)]
    finally:
        window.close()


def test_browser_sync_readback_in_the_page(browser_video):
    from luxacris.backend import OBSERVED
    window, fake, _, _, play = browser_video
    play(24)
    window.browser_bridge.overlay.attach()
    window.set_picture({'motion': 'Off'})
    refresh = window.browser_refresh
    assert 'video-sync' in OBSERVED and refresh._polling()
    for name, value in [('video-sync', 'display-resample'), ('track-list', [{'type': 'video', 'id': 1, 'selected': True}]),
                        ('display-fps', 60)]:
        window._event({'event': 'property-change', 'name': name, 'data': value})
    refresh.poll_sync()
    fake.reply(window, 'display-sync-active', True)
    fake.reply(window, 'video-speed-correction', 1.001)
    assert refresh.sync_row()['value'] == 'speed +0.10 %'
    refresh._active_reply(False, False)
    refresh._active_reply(False, True)
    assert window.display_sync_said_off()
    assert refresh.sync_row()['value'] == 'not active'
    window.browser_bridge.overlay.detach()
    assert window.display_sync_said_off() and refresh.sync_row()['value'] == 'not active'


def test_browser_failed_attach_keeps_the_clock_sent_to_mpv(browser_video, monkeypatch):
    window, fake, modes, fullscreen, play = browser_video
    play(24)
    window._event({'event': 'property-change', 'name': 'display-fps', 'data': 60})
    motion_running_at(window, 60)
    window.browser_refresh.set_sync('audio')
    def refuse(hwnd):
        assert window._motion_level() == 'even' and sets(fake, 'video-sync')[-1] == 'display-resample'
        raise OSError('refused')
    overlay = window.browser_bridge.overlay
    monkeypatch.setattr(overlay.surface, 'enter', refuse)
    with pytest.raises(OSError, match='refused'):
        overlay.attach()
    assert overlay.mode == 'detached' and window._motion_level() == 'off'
    assert sets(fake, 'video-sync')[-1] == 'audio'


def test_browser_marker_and_modes_follow_monitor_move(browser_video, monkeypatch):
    window, _, _, fullscreen, play = browser_video
    displays = TwoDisplays((24, 60), (25, 50, 75), 75)
    first = displays.device
    second = displays.other
    # Restore each monitor to its own desktop rate.
    def restore(device):
        displays.calls.append(("restore", device))
        displays.mode[device] = DESKTOP if device == first else Mode(*UHD, 75)
        return True
    monkeypatch.setattr(local_refresh, "SYSTEM", displays)
    monkeypatch.setattr(displays, "restore", restore)
    displays.other_available.append(Mode(*UHD, 48))
    play(24)
    fullscreen(True)
    assert read_marker(local_refresh.MARKER)["device"] == first
    displays.device = second
    window._screen_changed()
    assert read_marker(local_refresh.MARKER)["device"] == second
    fullscreen(False)
    assert displays.calls == [("switch", first, 24), ("restore", first),
                              ("switch", second, 48), ("restore", second)]
    assert not local_refresh.MARKER.exists()


def test_browser_minimize_and_hide_restore(browser_video, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QWindowStateChangeEvent
    window, _, modes, fullscreen, play = browser_video
    play(24)
    fullscreen(True)
    monkeypatch.setattr(window, "isMinimized", lambda: True)
    window.changeEvent(QWindowStateChangeEvent(Qt.WindowState.WindowFullScreen))
    monkeypatch.setattr(window, "isMinimized", lambda: False)
    window.changeEvent(QWindowStateChangeEvent(Qt.WindowState.WindowMinimized))
    window.hide()
    assert modes.calls == [("switch", modes.device, 24), ("restore", modes.device)] * 2
    window.show()
    assert window.refresh_rate_now() == '24 Hz'


def test_browser_hdr_drop_restores_and_refuses_that_rate(browser_video, monkeypatch):
    window, _, modes, fullscreen, play = browser_video
    refresh = window.browser_refresh
    monkeypatch.setattr(refresh, "_hdr", lambda: modes.current(modes.device).hz != 24)
    play(24)
    fullscreen(True)
    assert window.refresh_rate_now() == "24 Hz"
    refresh._check_hdr()
    assert refresh.status_line() == "HDR turned off at 24 Hz, so that rate is not used"
    assert refresh.why == "24 Hz drops HDR"
    fullscreen(False)
    fullscreen(True)
    assert modes.calls == [("switch", modes.device, 24), ("restore", modes.device)]


def test_youtube_even_motion_at_faster_speeds_in_the_own_window(browser_video, monkeypatch):
    window, fake, modes, fullscreen, play = browser_video
    monkeypatch.setattr(window, '_motion_next_frames', lambda: True)
    window.set_picture({'deband': False})
    window.change_rescale('chroma', 'spline36')
    window.set_picture({'motion': 'Off'})
    play(24)
    fullscreen(True)
    QTest.qWait(1)
    window.video_params = {**window.video_params, 'pixelformat': 'nv12', 'colorlevels': 'limited'}
    motion_running_at(window, 24.0)
    assert window.refresh_rate_now() == '24 Hz' and window.motion_matched_hold()
    assert window._motion_level() == 'off' and not window.motion_running
    window.speed.setValue(1.5)
    QTest.qWait(1)
    window.apply_picture()
    QTest.qWait(1)
    assert window.motion_running and window.motion_status == 'Every frame used · 36 fps on 24 Hz'


def test_browser_attaching_during_the_hold_continues_playback_after_the_handoff(browser_video, monkeypatch):
    window, fake, modes, fullscreen, play = browser_video
    window.browser_refresh.set_hold(2)
    play(24)
    fullscreen(True)
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})
    bridge = window.browser_bridge
    during = []
    enter = bridge.overlay.surface.enter
    def enter_page(hwnd):
        during.append((window.browser_refresh.held, sets(fake, 'pause')[-1], window.refresh_rate_now()))
        return enter(hwnd)
    monkeypatch.setattr(bridge.overlay.surface, 'enter', enter_page)
    reply = bridge.handle(dict(video='aqz-KE-bpKQ', action='mode', value='attached'))
    assert during == [(False, True, None)]
    assert sets(fake, 'pause') == [True, False] and reply['paused'] is False
