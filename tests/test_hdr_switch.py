# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Windows HDR turned on for HDR video (local_hdr) with a fake
HDR API: nothing here reads or switches the real display (conftest's
NoHdrSwitch fails any test that reaches the real API, and the real
HdrApi.set_hdr refuses unless LUXACRIS_REFRESH_TESTS=1)."""
import os

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from luxacris import display_hdr, display_integration, gpu_api, local_hdr, settings_check
from luxacris.backend import MpvBackend
from luxacris.display_hdr import HdrState
from luxacris.display_mode import read_marker, write_marker
from luxacris.local_hdr import HdrSwitchFeature
from test_browser import bridge  # noqa: F401
from test_local_player import Fake, load, make_window, media, no_display_probe, qapp  # noqa: F401
from test_local_queue import wait_for
from test_youtube_parity import make_youtube

DEVICE = r'\\.\DISPLAY1'
REAL_SET_HDR = display_hdr.HdrApi.set_hdr      # taken before conftest's fixture makes it refuse
HDR = {'w': 3840, 'h': 2160, 'pixelformat': 'yuv420p10', 'gamma': 'pq', 'primaries': 'bt.2020'}
SDR = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886', 'primaries': 'bt.709'}


class FakeHdr:
    """Stands in for display_hdr.HdrApi; records what a real one would do."""

    def __init__(self, supported=True, enabled=False, accept=True, device=DEVICE):
        self.device = device
        self.supported = supported
        self.on = {device: enabled}
        self.accept = accept
        self.calls = []
        self.markers = []      # the marker as it was when each switch happened
        self.slow = False      # a TV that has not switched yet: the state reads off after set_hdr

    def device_for_window(self, hwnd):
        return self.device

    def state(self, device):
        return HdrState(self.supported, self.on.get(device, False))

    def set_hdr(self, device, on):
        self.calls.append(('set', device, on))
        self.markers.append(read_marker(local_hdr.marker_for(device)))
        if self.accept and not self.slow:
            self.on[device] = on
        return self.accept

    def restore(self, device):
        self.calls.append(('restore', device))
        self.on[device] = False
        return True


@pytest.fixture
def hdr(monkeypatch):
    fake = FakeHdr()
    monkeypatch.setattr(local_hdr, 'SYSTEM', fake)
    return fake


def session():
    """A marker's extra field: this logon session, as local_hdr writes it."""
    return {'session': display_hdr.logon_session()}


def mark(device=DEVICE):
    """The display's marker file (local_hdr.marker_for)."""
    return local_hdr.marker_for(device)


def feature_of(window):
    return next(f for f in window.features if isinstance(f, HdrSwitchFeature))


def change(window, name, data):
    window._event({'event': 'property-change', 'name': name, 'data': data})


def playing(tmp_path, monkeypatch, files, params=HDR, setting='on', path='Ep 1.mkv'):
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/hdr_switch': setting})
    load(window, fake, files[path])
    change(window, 'video-params', params)
    return window, fake, feature_of(window)


def osd(fake):
    return [a[1] for a in fake.named('show-text')]


def test_a_fresh_install_turns_windows_hdr_on_for_an_hdr_video(tmp_path, monkeypatch, media, hdr,
                                                               shipped_display_defaults):
    """Nothing saved: the switch is on, and reading it saves nothing."""
    assert shipped_display_defaults['hdr'] == 'on'
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        feature = feature_of(window)
        assert feature.enabled and hdr.calls == []          # no video yet
        load(window, fake, files['Ep 1.mkv'])
        change(window, 'video-params', HDR)
        assert feature.enabled and hdr.calls == [('set', DEVICE, True)]
        assert feature.row_value() == 'Turned on for this video'
        assert not window.settings.contains('display/hdr_switch')
    finally:
        window.close()
    assert hdr.calls == [('set', DEVICE, True), ('set', DEVICE, False)]      # off again at the close


def calibration(tmp_path, window, step='4K HDR10'):
    """Start a calibration clip in `window` as the preparation does (LocalPlayerWindow.calibrate); the list
    its end is told to."""
    from luxacris import prepare_screen
    clip = tmp_path / 'calibration.mkv'
    clip.write_bytes(b'x')
    done = []
    window.calibrate(prepare_screen.Calibration(clip, step), done.append)
    window._event({'event': 'start-file'})
    window._event({'event': 'file-loaded'})
    return done


def test_a_calibration_clip_never_turns_windows_hdr_on(tmp_path, monkeypatch, media, hdr, shipped_display_defaults):
    """The preparation's HDR10 clip is not the viewer's video: at a fresh install nothing is switched and
    nothing said for it; the first HDR video after it is switched for."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        feature = feature_of(window)
        done = calibration(tmp_path, window)
        change(window, 'video-params', HDR)
        assert window.calibrating() and window.loaded and feature.enabled
        assert hdr.calls == [] and feature.switched is None
        assert not [text for text in osd(fake) if 'Windows HDR' in text]
        window.end_calibration(True)
        assert done == [True] and not window.calibrating() and hdr.calls == []
        load(window, fake, files['Ep 1.mkv'])
        change(window, 'video-params', HDR)
        assert hdr.calls == [('set', DEVICE, True)]
    finally:
        window.close()


@pytest.mark.parametrize('saved, enabled', [('on', True), ('off', False), ('yes', True), ('', True),
                                            (['off', 'on'], True)])
def test_a_saved_choice_stays_and_anything_else_is_the_default(tmp_path, monkeypatch, media, hdr,
                                                               shipped_display_defaults, saved, enabled):
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting=saved)
    try:
        assert feature.enabled is enabled
        assert hdr.calls == ([('set', DEVICE, True)] if enabled else [])
        assert window.settings.value('display/hdr_switch') == saved      # what was saved is not rewritten
    finally:
        window.close()


@pytest.mark.parametrize('fresh_install', [False, True])
def test_switched_off_it_never_touches_windows_hdr(tmp_path, monkeypatch, media, request, fresh_install):
    """Saved off in a fresh install, and a test's own player with nothing saved (conftest's default)."""
    if fresh_install:
        request.getfixturevalue('shipped_display_defaults')
    folder, files = media
    # NoHdrSwitch (conftest) raises on any use of the real API.
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off' if fresh_install else None)
    try:
        assert not feature.enabled and feature.switched is None and feature.row_value() == ''
        window._screen_changed()
        window.close_file()
        assert feature.arguments() == [] and feature.actions() == [] and feature.load_options(None) == {}
    finally:
        window.close()


def test_the_real_switch_refuses_in_tests():
    if os.environ.get('LUXACRIS_REFRESH_TESTS') == '1':
        pytest.skip('LUXACRIS_REFRESH_TESTS=1 lets the real API switch')
    with pytest.raises(AssertionError, match='LUXACRIS_REFRESH_TESTS'):
        display_hdr.HdrApi().set_hdr(DEVICE, True)
    with pytest.raises(AssertionError, match='LUXACRIS_REFRESH_TESTS'):
        display_hdr.HdrApi().restore(DEVICE)


def test_an_hdr_video_turns_windows_hdr_on_and_an_sdr_one_off(tmp_path, monkeypatch, media, hdr):
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        assert hdr.calls == [('set', DEVICE, True)] and hdr.on[DEVICE]
        # The marker existed before the switch, naming this process and the display.
        (marker,) = hdr.markers
        assert marker['pid'] == os.getpid() and marker['device'] == DEVICE
        assert 'Windows HDR on for this video' in osd(fake)
        assert feature.row_value() == 'Turned on for this video' and local_hdr._ACTIVE
        change(window, 'video-params', HDR)                    # nothing changed: no second switch
        assert len(hdr.calls) == 1
        # The next file of the playlist is SDR: Windows HDR off again.
        load(window, fake, files['Ep 2.mkv'])
        change(window, 'video-params', SDR)
        assert hdr.calls[-1] == ('set', DEVICE, False) and not hdr.on[DEVICE]
        assert not mark().exists() and feature.switched is None and local_hdr._ACTIVE == {}
        assert osd(fake)[-1] == 'Windows HDR off again'
        assert feature.row_value() == 'Waits for an HDR video'
    finally:
        window.close()


@pytest.mark.parametrize('leave', ['close_file', 'end', 'setting_off', 'output_sdr', 'other_monitor',
                                   'close', 'quit', 'atexit'])
def test_every_way_out_turns_windows_hdr_off(tmp_path, monkeypatch, media, hdr, leave):
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        assert feature.switched is not None and mark().exists()
        if leave == 'close_file':
            window.close_file()
        elif leave == 'end':
            window.autoplay_next = False                       # nothing plays next
            change(window, 'eof-reached', True)
        elif leave == 'setting_off':
            feature.set_enabled(False)
            assert window.settings.value('display/hdr_switch') == 'off'
        elif leave == 'output_sdr':
            window.set_display_setup(mode='sdr')
            assert osd(fake)[-2:] == ['HDR output: SDR (tone-mapped BT.709)', 'Windows HDR off again']    # said last
        elif leave == 'other_monitor':
            hdr.device = r'\\.\DISPLAY2'
            window._screen_changed()
        elif leave == 'close':
            window.close()
        elif leave == 'quit':
            window._close_features()                           # what aboutToQuit runs
        else:
            local_hdr.restore_all()
        assert ('set', DEVICE, False) in hdr.calls and not hdr.on[DEVICE]
        if leave == 'other_monitor':
            # Still an HDR video on the new display: turned on there, with a marker for that one.
            assert hdr.calls[-1] == ('set', r'\\.\DISPLAY2', True) and feature.switched.device == r'\\.\DISPLAY2'
            assert read_marker(mark(r'\\.\DISPLAY2'))['device'] == r'\\.\DISPLAY2'
        else:
            assert feature.switched is None and not mark().exists()
    finally:
        window.close()


def test_the_end_with_up_next_keeps_it_and_seeking_back_turns_it_on_again(tmp_path, monkeypatch, media, hdr):
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        change(window, 'eof-reached', True)                    # Ep 2 is up next: HDR stays on
        assert window.up_next_target is not None and feature.switched is not None
        window._cancel_up_next(quiet=True)
        window.autoplay_next = False
        change(window, 'eof-reached', False)
        change(window, 'eof-reached', True)                    # the end, nothing next
        assert feature.switched is None and not hdr.on[DEVICE]
        change(window, 'eof-reached', False)                   # seeked back into the video
        assert feature.switched is not None and hdr.calls[-1] == ('set', DEVICE, True)
    finally:
        window.close()


@pytest.mark.parametrize('path, next_found', [('Ep 1.mkv', True), ('Ep 10.mkv', False)],
                         ids=['a next file', 'the last file'])
def test_up_next_found_on_the_open_worker_keeps_windows_hdr(tmp_path, monkeypatch, media, hdr, path, next_found):
    """As the player runs, Up next's file is found off the GUI thread (OPEN_WORKER): at the end it counts as next while
    the finder holds its request; found, HDR stays for its countdown and a cancelled countdown turns HDR off; none
    found, HDR goes off."""
    from luxacris.app import PlayerWindow
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files, path=path)
    try:
        monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', True)
        change(window, 'eof-reached', True)
        assert window.open_on_its_way() and window.plays_next() and on_off(hdr) == [True]
        assert wait_for(lambda: not window.open_on_its_way())
        assert (window.up_next_target is not None) is next_found
        assert on_off(hdr) == ([True] if next_found else [True, False])
        if next_found:
            window._cancel_up_next()
            assert not window.plays_next() and on_off(hdr) == [True, False]
    finally:
        window.close()


def finder_done():
    """The open worker's Next and Previous searches have answered (a dropped answer included)."""
    import threading
    return wait_for(lambda: not any(t.name == 'luxacris-neighbors' for t in threading.enumerate())) and QTest.qWait(50) is None


@pytest.mark.parametrize('leave, calls', [('close_file', [True, False, True, False]), ('open', [True, False])],
                         ids=['closed', 'another file opened'])
def test_up_next_being_found_ends_with_a_close_or_another_open(tmp_path, monkeypatch, media, hdr, leave, calls):
    """The end of Ep 1 holds HDR while the open worker finds its next file; closing the video or opening another file
    drops that request, and with it what plays next: Ep 10, an HDR video, then ends with Up next off, and Windows HDR
    goes off."""
    from luxacris.app import PlayerWindow
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        with monkeypatch.context() as worker:
            worker.setattr(PlayerWindow, 'OPEN_WORKER', True)
            change(window, 'eof-reached', True)
            assert window.plays_next() and on_off(hdr) == [True]
            if leave == 'close_file':
                window.close_file()
                assert on_off(hdr) == [True, False]
        load(window, fake, files['Ep 10.mkv'])
        change(window, 'video-params', HDR)
        assert finder_done() and window.up_next_target is None
        window.set_autoplay(False)
        change(window, 'eof-reached', True)
        assert not window.plays_next() and on_off(hdr) == calls and feature.switched is None
    finally:
        window.close()


@pytest.mark.parametrize('worker', [False, True], ids=['opened at once', 'looked at on the open worker'])
@pytest.mark.parametrize('how', ['play now', 'countdown'])
def test_up_next_whose_file_is_gone_turns_windows_hdr_off(tmp_path, monkeypatch, media, hdr, how, worker):
    """Up next's file went away during its countdown: Play now, or the countdown's end, reaches File not found, and
    the finished video stays at its end with nothing next."""
    from luxacris.app import PlayerWindow
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        change(window, 'eof-reached', True)
        assert window.up_next_target is not None and on_off(hdr) == [True]
        os.remove(files['Ep 2.mkv'])
        monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', worker)
        if how == 'play now':
            window.play_up_next()
        else:
            window.up_next_left = 0
            window.up_next_timer.timeout.emit()
        assert wait_for(lambda: window.asked_open.outcome == 'failed')
        assert 'File not found' in window.asked_open.reason and window.display.at_end
        assert on_off(hdr) == [True, False]
    finally:
        window.close()


@pytest.mark.parametrize('asked', ['open', 'next'], ids=['another file, gone', 'Next of the last file'])
def test_an_open_on_its_way_at_the_end_that_brings_no_file_turns_windows_hdr_off(tmp_path, monkeypatch, media, hdr,
                                                                                  asked):
    """Up next off, the viewer asks for another video before the end: a file that turns out to be gone, or Next of the
    last file (nothing found). HDR is kept while it is on its way, and goes off when it ends without a file."""
    from luxacris.app import PlayerWindow
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files, path='Ep 10.mkv')
    try:
        window.set_autoplay(False)
        assert finder_done()
        monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', True)
        if asked == 'open':
            os.remove(files['Ep 2.mkv'])
            window.open_path(files['Ep 2.mkv'])
        else:
            window.play_neighbor(1)
        change(window, 'eof-reached', True)
        assert window.plays_next() and on_off(hdr) == [True]
        assert wait_for(lambda: not window.open_on_its_way())
        assert finder_done() and on_off(hdr) == [True, False]
    finally:
        window.close()


@pytest.mark.parametrize('asked', ['open', 'next'], ids=['another file', 'Next'])
def test_another_file_opened_during_the_countdown_takes_its_place(tmp_path, monkeypatch, media, hdr, asked):
    """An HDR file opened during Up next's countdown, or Next: HDR is kept while it is found and looked at, a display
    change meanwhile included, and stays on for its own HDR frames."""
    from luxacris.app import PlayerWindow
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    path = files['Ep 10.mkv' if asked == 'open' else 'Ep 2.mkv']
    try:
        change(window, 'eof-reached', True)
        assert window.up_next_target is not None
        monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', True)
        window.open_path(path) if asked == 'open' else window.play_neighbor(1)
        assert window.up_next_target is None and window.open_on_its_way() and on_off(hdr) == [True]
        assert finder_done() and wait_for(lambda: window.opening() is None)
        window.display_changed()
        load(window, fake, path, open=False)
        change(window, 'video-params', HDR)
        assert on_off(hdr) == [True]
    finally:
        window.close()


def test_up_next_ends_when_its_video_plays_again_or_autoplay_is_turned_off(tmp_path, monkeypatch, media, hdr):
    """A seek back while Up next's file is found: the answer that comes once the video plays again starts no countdown,
    and HDR stays on for the video. Autoplay turned off during the countdown: HDR goes off at the end."""
    from luxacris.app import PlayerWindow
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        with monkeypatch.context() as worker:
            worker.setattr(PlayerWindow, 'OPEN_WORKER', True)
            change(window, 'eof-reached', True)
            assert window.open_on_its_way()
            change(window, 'eof-reached', False)
            assert finder_done() and window.up_next_target is None and on_off(hdr) == [True]
        change(window, 'eof-reached', True)
        assert window.up_next_target is not None and on_off(hdr) == [True]
        window.set_autoplay(False)
        assert window.up_next_target is None and on_off(hdr) == [True, False]
    finally:
        window.close()


@pytest.mark.parametrize('worker', [False, True], ids=['opened at once', 'looked at on the open worker'])
def test_the_file_up_next_opens_keeps_windows_hdr_until_its_own_frames_decide(tmp_path, monkeypatch, media, hdr, worker):
    """Play now, as the countdown's end: the file Up next opens counts as next while it is looked at and while it
    opens, a display change meanwhile included; its own frames decide."""
    from luxacris.app import PlayerWindow
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        change(window, 'eof-reached', True)                    # Ep 2 is up next
        assert window.up_next_target is not None
        monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', worker)
        window.play_up_next()
        assert window.up_next_target is None and (window.loading or window.plays_next())    # opens, or looked at
        window.display_changed()
        assert on_off(hdr) == [True]
        assert wait_for(lambda: window.opening() is None)
        window.display_changed()
        load(window, fake, files['Ep 2.mkv'], open=False)
        assert feature.switched is not None
        change(window, 'video-params', SDR)
        assert on_off(hdr) == [True, False]
    finally:
        window.close()


def test_a_video_that_opens_keeps_windows_hdr_until_its_own_frames_decide(tmp_path, monkeypatch, media, hdr):
    """While the next file opens (the playlist's, Up next's) nothing changes, though its start forgets the output
    target mpv reported: its own frames decide; and a file opened after HDR went off never switches on the picture of
    the file before it."""
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        change(window, 'video-target-params', TARGET)
        load(window, fake, files['Ep 2.mkv'])
        change(window, 'video-params', HDR)
        assert on_off(hdr) == [True]
        window.close_file()
        load(window, fake, files['Ep 10.mkv'])
        assert on_off(hdr) == [True, False]
        change(window, 'video-params', SDR)
        assert on_off(hdr) == [True, False]
    finally:
        window.close()


@pytest.mark.parametrize('state, why', [
    (dict(enabled=True), 'Windows HDR is already on'),
    (dict(supported=False), 'This display has no HDR mode'),
    # Before Windows 11 24H2 Windows does not say: the old switch could turn on colour management instead.
    (dict(supported=None), 'Windows does not say whether this display has HDR'),
    (dict(accept=False), 'Windows refused it on this display'),
])
def test_when_it_cannot_act_it_says_why(tmp_path, monkeypatch, media, state, why):
    folder, files = media
    fake_hdr = FakeHdr(**state)
    monkeypatch.setattr(local_hdr, 'SYSTEM', fake_hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        assert feature.switched is None and feature.row_value() == why and not mark().exists()
        if state.get('accept') is False:
            assert fake_hdr.calls == [('set', DEVICE, True)]
            assert 'Windows HDR: Windows refused to turn it on' in osd(fake)
            change(window, 'video-params', {**HDR, 'w': 1920})   # never retried on that display
            assert len(fake_hdr.calls) == 1
        else:
            assert fake_hdr.calls == []                        # HDR the user turned on is never turned off
        window.close_file()
        assert all(call[2] is True for call in fake_hdr.calls)
    finally:
        window.close()


def test_another_running_players_switch_is_left_alone(tmp_path, monkeypatch, media, hdr):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/hdr_switch': 'on'})
    feature = feature_of(window)
    # Another player window switched after this one started (its marker is newer than our start).
    monkeypatch.setattr(local_hdr, 'owner_running', lambda marker: True)
    write_marker(mark(), DEVICE, None, pid=os.getpid() + 1, started=1, extra=session())
    try:
        load(window, fake, files['Ep 1.mkv'])
        change(window, 'video-params', HDR)
        assert hdr.calls == [] and feature.row_value() == 'Another player window switched it'
        assert read_marker(mark())['pid'] == os.getpid() + 1
    finally:
        window.close()


def test_a_stale_marker_is_restored_at_start(tmp_path, monkeypatch, media, hdr):
    write_marker(mark(r'\\.\DISPLAY3'), r'\\.\DISPLAY3', None, pid=0x7FFFFFF0, started=1, extra=session())
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        assert hdr.calls == [('restore', r'\\.\DISPLAY3')] and not mark(r'\\.\DISPLAY3').exists()
    finally:
        window.close()


def test_hdr_turned_off_by_the_user_meanwhile_only_drops_the_marker(tmp_path, monkeypatch, media, hdr):
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        hdr.on[DEVICE] = False                                 # Settings > Display > Use HDR: off
        window.close_file()
        assert hdr.calls == [('set', DEVICE, True)] and not mark().exists()
    finally:
        window.close()


def test_the_output_follows_windows_after_a_switch(tmp_path, monkeypatch, media, hdr):
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    reprobed = []
    monkeypatch.setattr(window.display, 'reprobe', lambda: reprobed.append(True))
    try:
        feature._follow_display()                              # what the timer runs FOLLOW_MS later
        assert reprobed == [True]
    finally:
        window.close()
    feature._follow_display()                                  # a closed window is left alone
    assert reprobed == [True]


def test_the_hdr_output_page_row(tmp_path, monkeypatch, media, hdr):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    buttons = lambda: {b.accessibleName(): b for b in menu.body.findChildren(QPushButton) if b.accessibleName()}
    try:
        feature = feature_of(window)
        menu.open_page('display')
        switch = next(b for name, b in buttons().items() if name.startswith(local_hdr.TITLE))
        assert not switch.isChecked() and switch.isEnabled()
        switch.click()
        assert feature.enabled and window.settings.value('display/hdr_switch') == 'on' and menu.page == 'display'
        load(window, fake, files['Ep 1.mkv'])
        menu.open_page('display')
        switch = next(b for name, b in buttons().items() if name.startswith(local_hdr.TITLE))
        assert switch.isChecked() and 'Turned on' not in switch.accessibleName()
        change(window, 'video-params', HDR)
        assert hdr.on[DEVICE]
        # The open page follows by itself (a live page: LocalSettingsMenu.live_values).
        assert wait_for(lambda: any(name.startswith(local_hdr.TITLE) and 'Turned on for this video' in name
                                    for name in buttons()))
        switch = next(b for name, b in buttons().items() if name.startswith(local_hdr.TITLE))
        assert switch.isChecked()
        switch.click()                                          # off: HDR off again at once
        assert not feature.enabled and not hdr.on[DEVICE] and not mark().exists()
    finally:
        menu.hide()
        window.close()


def test_off_windows_the_row_is_disabled_and_says_why(tmp_path, monkeypatch, media):
    monkeypatch.setattr(local_hdr, 'SYSTEM', None)
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    menu = window.settings_menu
    try:
        assert feature.switched is None
        menu.open_page('display')
        switch = next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName().startswith(local_hdr.TITLE))
        assert not switch.isEnabled() and switch.accessibleName().endswith('Windows only')
        assert switch.toolTip() == local_hdr.OFF_WINDOWS
    finally:
        menu.hide()
        window.close()


def test_a_marker_from_before_windows_restarted_is_dropped_and_said(tmp_path, monkeypatch, media):
    """Windows HDR on (the user's, after a restart), a dead player's marker from an
    earlier boot, the setting off: nothing is switched, the marker goes, a message says so."""
    fake_hdr = FakeHdr(enabled=True)
    monkeypatch.setattr(local_hdr, 'SYSTEM', fake_hdr)
    write_marker(mark(), DEVICE, None, pid=0x7FFFFFF0, started=1, extra=session())
    monkeypatch.setattr(display_hdr, 'boot_time', lambda: read_marker(mark())['written'] + 3600)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        QTest.qWait(20)
        assert fake_hdr.calls == [] and fake_hdr.on[DEVICE] and not mark().exists()
        assert window.home.message_text() == local_hdr.LEFT_ON          # nothing plays: on the home page
        assert 'Player: Windows HDR markers from an earlier Windows start or sign-in dropped' in window.backend.last_log
    finally:
        window.close()


def test_this_boot_compares_the_marker_with_windows_start():
    marker = {'written': 1000.0, 'session': 7}
    assert local_hdr.this_boot(marker, boot=990.0, session=7)
    assert local_hdr.this_boot(marker, boot=1004.0, session=7)              # within BOOT_SLACK
    assert not local_hdr.this_boot(marker, boot=1010.0, session=7)
    assert not local_hdr.this_boot({'session': 7}, boot=990.0, session=7)
    assert not local_hdr.this_boot({'written': True, 'session': 7}, boot=0, session=7)
    # Fast startup keeps the tick count across a shutdown, never the logon session.
    assert not local_hdr.this_boot(marker, boot=990.0, session=8)
    assert not local_hdr.this_boot({'written': 1000.0}, boot=990.0, session=7)
    if os.name == 'nt':
        now = display_hdr.logon_session()
        assert isinstance(now, int) and now > 0 and now == display_hdr.logon_session()
        assert display_hdr.boot_time() is not None


def test_a_session_that_cannot_be_read_counts_as_another(tmp_path, monkeypatch, media):
    """logon_session() fails at check time: the safe way, as for another
    logon (HDR stays on, the marker goes, the message says so)."""
    fake_hdr = FakeHdr(enabled=True)
    monkeypatch.setattr(local_hdr, 'SYSTEM', fake_hdr)
    write_marker(mark(), DEVICE, None, pid=0x7FFFFFF0, started=1, extra=session())
    monkeypatch.setattr(display_hdr, 'logon_session', lambda: None)
    assert not local_hdr.this_boot(read_marker(mark()))
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        QTest.qWait(20)
        assert fake_hdr.calls == [] and fake_hdr.on[DEVICE] and not mark().exists()
        assert window.home.message_text() == local_hdr.LEFT_ON
    finally:
        window.close()


def test_a_marker_from_another_logon_is_dropped_and_said(tmp_path, monkeypatch, media):
    """A shutdown with fast startup keeps the tick count, so a marker of an earlier
    logon looks like this boot's; its session differs: dropped and said, nothing switched."""
    fake_hdr = FakeHdr(enabled=True)
    monkeypatch.setattr(local_hdr, 'SYSTEM', fake_hdr)
    write_marker(mark(), DEVICE, None, pid=0x7FFFFFF0, started=1, extra={'session': 1})
    monkeypatch.setattr(display_hdr, 'logon_session', lambda: 2)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        QTest.qWait(20)
        assert fake_hdr.calls == [] and fake_hdr.on[DEVICE] and not mark().exists()
        assert window.home.message_text() == local_hdr.LEFT_ON
    finally:
        window.close()


def test_markers_are_per_display_and_another_displays_is_kept(tmp_path, monkeypatch, media, hdr):
    """A switch on DISPLAY1 never touches DISPLAY2's marker (another player's)."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/hdr_switch': 'on'})
    other = r'\\.\DISPLAY2'
    monkeypatch.setattr(local_hdr, 'owner_running', lambda marker: marker.get('pid') != os.getpid())
    write_marker(mark(other), other, None, pid=os.getpid() + 1, started=1, extra=session())
    try:
        load(window, fake, files['Ep 1.mkv'])
        change(window, 'video-params', HDR)
        assert hdr.calls == [('set', DEVICE, True)] and mark().exists() and mark() != mark(other)
        window.close_file()
        assert not mark().exists() and read_marker(mark(other))['pid'] == os.getpid() + 1
    finally:
        window.close()


def test_hdr_the_user_turns_off_in_windows_is_theirs(tmp_path, monkeypatch, media, hdr):
    """Once the switch is confirmed, HDR found off means the user took over: the
    player lets go (no switch back, no restore call), drops its marker and says so; the next
    file is switched again."""
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    monkeypatch.setattr(window.display, 'reprobe', lambda: window.display_changed())
    try:
        feature._follow_display()                              # FOLLOW_MS later: HDR reads on
        assert feature.switched.confirmed
        hdr.on[DEVICE] = False                                 # Settings > Display > Use HDR: off
        window.display_changed()
        assert feature.switched is None and not mark().exists() and hdr.calls == [('set', DEVICE, True)]
        assert feature.row_value() == local_hdr.TAKEN_OVER[:1].upper() + local_hdr.TAKEN_OVER[1:]
        change(window, 'video-params', {**HDR, 'w': 1920})
        assert hdr.calls == [('set', DEVICE, True)]            # not turned on again for this file
        assert 'Player: Windows HDR turned off in Windows' in window.backend.last_log
        load(window, fake, files['Ep 2.mkv'])
        change(window, 'video-params', HDR)
        assert hdr.calls[-1] == ('set', DEVICE, True) and len(hdr.calls) == 2
    finally:
        window.close()


def test_hdr_dropped_by_a_refresh_rate_change_is_not_the_users(tmp_path, monkeypatch, media, hdr):
    """Windows drops HDR itself at a refresh rate the display cannot run in HDR, and turns it back on when
    local_refresh restores the rate: HDR read off just after a rate change is read again later, so the
    player keeps its switch (and turns HDR off again at the end) instead of letting go."""
    import time
    from luxacris import local_refresh
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    monkeypatch.setattr(window.display, 'reprobe', lambda: window.display_changed())
    later = []
    monkeypatch.setattr(local_hdr.QTimer, 'singleShot', lambda ms, *args: later.append((ms, args[-1])))
    try:
        feature._follow_display()
        assert feature.switched.confirmed
        monkeypatch.setattr(local_refresh, '_CHANGED', [time.monotonic()])     # a rate restored just now
        hdr.on[DEVICE] = False
        window.display_changed()
        assert feature.switched is not None and mark().exists()
        assert [ms for ms, _ in later] == [local_refresh.HDR_CHECK_MS]
        hdr.on[DEVICE] = True                                  # Windows turned it back on
        later.pop()[1]()
        assert feature.switched is not None and feature.switched.confirmed
        assert 'turned off in Windows' not in window.backend.last_log
        window.close_file()
        assert hdr.calls == [('set', DEVICE, True), ('set', DEVICE, False)] and not mark().exists()
    finally:
        window.close()


def test_each_request_windows_took_is_told_to_the_window(tmp_path, monkeypatch, media, hdr):
    """The window hears of every On and Off request Windows took (a refresh rate switched there may be back at the
    desktop's: local_refresh reads it again), and of nothing else: not an Off found done already, nor a request
    Windows refused."""
    from luxacris.local_app import LocalPlayerWindow
    told = []
    monkeypatch.setattr(LocalPlayerWindow, 'hdr_switched', lambda self, device, on: told.append((device, on)))
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        assert told == [(DEVICE, True)]
        load(window, fake, files['Ep 2.mkv'])
        change(window, 'video-params', SDR)                    # an SDR video next: off
        assert told == [(DEVICE, True), (DEVICE, False)] and hdr.calls[-1] == ('set', DEVICE, False)
        hdr.slow = True                                        # taken, but HDR does not read on (yet)
        load(window, fake, files['Ep 10.mkv'])
        change(window, 'video-params', HDR)
        assert told[-1] == (DEVICE, True) and len(told) == 3 and not feature.switched.confirmed
        window.close_file()                                    # found off: no request
        assert len(told) == 3 and hdr.calls[-1] == ('set', DEVICE, True) and feature.switched is None
        assert not mark().exists()
        hdr.slow = False
        load(window, fake, files['Ep 1.mkv'])
        change(window, 'video-params', HDR)
        assert len(told) == 4
        hdr.accept = False
        window.close_file()                                    # refused: tried again at the close
        assert len(told) == 4 and hdr.calls[-1] == ('set', DEVICE, False) and len(feature.pending) == 1
        load(window, fake, files['Ep 2.mkv'])
        hdr.on[DEVICE] = False
        change(window, 'video-params', HDR)                    # refused
        assert len(told) == 4 and hdr.calls[-1] == ('set', DEVICE, True) and DEVICE in feature.refused
    finally:
        hdr.accept = True
        window.close()


def test_the_exit_tries_a_failed_restore_again(tmp_path, monkeypatch, media, hdr):
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        feature._follow_display()
        hdr.accept = False
        window.close_file()
        assert hdr.on[DEVICE] and mark().exists() and len(feature.pending) == 1
        hdr.accept = True
        local_hdr.restore_all()                             # atexit
        assert not hdr.on[DEVICE] and not mark().exists() and feature.pending == [] and local_hdr._ACTIVE == {}
    finally:
        window.close()


@pytest.mark.parametrize('state', [None, HdrState(True, None)], ids=['unreadable', 'not known'])
def test_a_state_that_does_not_read_off_is_not_taken_as_off(tmp_path, monkeypatch, media, hdr, state):
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        feature._follow_display()
        assert feature.switched.confirmed
        monkeypatch.setattr(hdr, 'state', lambda device: state)
    finally:
        window.close()
    assert hdr.calls == [('set', DEVICE, True), ('set', DEVICE, False)] and not mark().exists()


def test_hdr_the_viewer_turned_off_is_not_asked_for_again(tmp_path, monkeypatch, media, hdr):
    """Off at the undo is someone's own: only the marker goes."""
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        feature._follow_display()
        switch = feature.switched
        assert switch.confirmed
        hdr.on[DEVICE] = False
        assert local_hdr.undo(switch)
        assert hdr.calls == [('set', DEVICE, True)] and not mark().exists()
        feature.switched = None
    finally:
        window.close()


def test_a_slow_display_is_confirmed_when_hdr_reads_on_later(tmp_path, monkeypatch, media, hdr):
    """HDR still off at first (a slow TV) is not the user's; the switch is confirmed
    at the first display change that reads it on, so the user's turning it off is noticed."""
    folder, files = media
    hdr.slow = True                                            # the TV has not switched yet
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    monkeypatch.setattr(window.display, 'reprobe', lambda: None)
    try:
        feature._follow_display()
        window.display_changed()
        assert feature.switched is not None and not feature.switched.confirmed and mark().exists()
        hdr.on[DEVICE] = True                                  # now it has: WM_DISPLAYCHANGE
        window.display_changed()
        assert feature.switched.confirmed
        hdr.on[DEVICE] = False                                 # the user turns it off
        window.display_changed()
        assert feature.switched is None and not mark().exists() and hdr.calls == [('set', DEVICE, True)]
    finally:
        window.close()


def test_each_switch_and_reason_is_in_the_playback_log(tmp_path, monkeypatch, media, hdr):
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        window.close_file()
        log = window.backend.last_log
        assert rf'Player: Windows HDR turned on for an HDR video on {DEVICE}' in log
        assert rf'Player: Windows HDR turned off again on {DEVICE}: the file was closed' in log
    finally:
        window.close()
    monkeypatch.setattr(local_hdr, 'SYSTEM', FakeHdr(supported=False))
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        assert 'Player: Windows HDR not turned on: this display has no HDR mode' in window.backend.last_log
    finally:
        window.close()


def test_a_failed_restore_is_tried_again_at_close(tmp_path, monkeypatch, media, hdr):
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        hdr.accept = False
        window.close_file()
        assert hdr.on[DEVICE] and mark().exists() and feature.pending
        assert 'Could not turn Windows HDR off · it is tried again when the player closes' in osd(fake)
        hdr.accept = True
    finally:
        window.close()
    assert not hdr.on[DEVICE] and not mark().exists() and feature.pending == [] and local_hdr._ACTIVE == {}


def test_a_test_reaching_the_real_api_fails(tmp_path, monkeypatch, media):
    """conftest's NoHdrSwitch raises AssertionError; the feature never swallows it."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/hdr_switch': 'on'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        with pytest.raises(AssertionError, match='real Windows HDR API'):
            feature_of(window)._switch()
    finally:
        window.close()


# -- Windows HDR followed live: the output follows Windows HDR without a relaunch; nothing
# turns HDR on once the window closes.

@pytest.fixture(autouse=True)
def renewals_at_once(monkeypatch):
    """Every test in this module: the tests renew mpv's output several times within a second
    (RENEW_GAP_S has its own test), and they render with Vulkan (the API whose output is made anew) unless a test names another."""
    from luxacris.display_integration import DisplayIntegration
    monkeypatch.setattr(DisplayIntegration, 'RENEW_GAP_S', 0.0)
    monkeypatch.setenv('LUXACRIS_GPU_API', 'vulkan')


def probed(monkeypatch, hdr):
    """The display probe reads the fake's Windows HDR state (as DXGI would, a fresh factory each time)."""
    from luxacris import display_probe
    from luxacris.display_probe import DisplayInfo
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: DisplayInfo(
        device=hdr.device, hdr_enabled=hdr.on.get(hdr.device, False), hdr_supported=True, max_nits=1000.0))


def follow_ups(monkeypatch):
    """The feature's timers (QTimer.singleShot(ms, window, call)) as (ms, call), run by the test."""
    scheduled, real = [], local_hdr.QTimer.singleShot

    def single_shot(*args):
        if len(args) == 3 and getattr(args[2], '__qualname__', '').startswith('HdrSwitchFeature.'):
            scheduled.append((args[0], args[2]))
        else:
            real(*args)
    monkeypatch.setattr(local_hdr.QTimer, 'singleShot', single_shot)
    return scheduled


def renewals(fake):
    """How often mpv was told to make its video output (and swapchain) anew: each time `vo` names
    gpu-next under a label not used before (the same value again would make mpv do nothing)."""
    outputs = [value for key, value in fake.sets() if key == 'vo']
    assert len(set(outputs)) == len(outputs) and all(o.endswith(':' + gpu_api.VIDEO_OUTPUT) for o in outputs)
    return len(outputs)


def test_the_output_follows_a_switch_that_reads_late(tmp_path, monkeypatch, media, hdr):
    """The TV took 1-5 s: a re-probe that still reads SDR changes nothing, and mpv kept its SDR
    swapchain, tone-mapping to SDR inside the HDR signal. Now it re-probes at FOLLOW_AT_MS until
    HDR reads on, and then has mpv make its swapchain again (once)."""
    folder, files = media
    probed(monkeypatch, hdr)
    hdr.slow = True                                            # Windows (or the TV) has not switched yet
    scheduled = follow_ups(monkeypatch)
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        assert feature.switched is not None and window.display.vo_hdr is False
        assert [ms for ms, call in scheduled] == list(local_hdr.FOLLOW_AT_MS) == [2000, 4000, 7000]
        scheduled[0][1]()                                      # 2 s: still SDR
        assert renewals(fake) == 0 and not feature.switched.confirmed
        hdr.on[DEVICE] = True                                  # the switch has landed
        scheduled[1][1]()                                      # 4 s
        assert renewals(fake) == 1 and window.display.vo_hdr is True and feature.switched.confirmed
        assert window.display.info.hdr_enabled is True and window.display.pending()      # "Switching output…"
        assert 'Player: the video output was made again for Windows HDR turned on' in window.backend.last_log
        scheduled[2][1]()                                      # 7 s: settled, nothing more
        assert renewals(fake) == 1
    finally:
        window.close()


def test_a_newer_switch_ends_the_older_ones_follow_ups(tmp_path, monkeypatch, media, hdr):
    folder, files = media
    probed(monkeypatch, hdr)
    scheduled = follow_ups(monkeypatch)
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    reprobed = []
    monkeypatch.setattr(window.display, 'reprobe', lambda: reprobed.append(True))
    try:
        window.close_file()                                    # off again: its own follow-ups
        assert len(scheduled) == 6
        for ms, call in scheduled[:3]:                         # the switch on's: superseded
            call()
        assert reprobed == []
        scheduled[3][1]()
        assert reprobed == [True]
    finally:
        window.close()


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_windows_hdr_toggled_by_the_user_is_followed_both_ways(tmp_path, monkeypatch, media, hdr, api):
    """The player follows a Windows HDR switch without a relaunch. Windows
    HDR turned on or off in Settings or with Win+Alt+B while a video plays (the switch setting off):
    the probe follows at the WM_DISPLAYCHANGE re-probe, in both directions, and the new target goes to
    mpv; on Vulkan mpv makes its swapchain again for HDR on (this output never showed PQ), on Direct3D 11
    its swapchain follows by itself (follows_alone: a renewal there held the picture up to 19 s while it
    compiled its programs again), and HDR off is followed by itself on both (follows); the same state again
    changes nothing."""
    folder, files = media
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    each = 1 if api == 'vulkan' else 0
    try:
        assert window.display.vo_hdr is False and renewals(fake) == 0
        assert window.display.follows_alone() is (api == 'd3d11')
        sdr = dict(window.display.sent)
        hdr.on[DEVICE] = True                                  # Win+Alt+B
        window._display_settled()                              # DISPLAY_CHANGE_MS after WM_DISPLAYCHANGE
        assert renewals(fake) == each and window.display.vo_hdr is True
        assert ('target-colorspace-hint', 'auto') in fake.sets()
        hdr_sent = dict(window.display.sent)
        assert hdr_sent != sdr                                 # the HDR target goes to mpv, either way
        window._display_settled()                              # another WM_DISPLAYCHANGE, same state
        window.display.maybe_reprobe()
        assert renewals(fake) == each
        hdr.on[DEVICE] = False                                 # and off again: no PQ on the SDR desktop
        window._display_settled()
        assert renewals(fake) == each and window.display.vo_hdr is False
        assert window.display.sent == sdr
        assert hdr.calls == []                                 # the player switched nothing itself
    finally:
        window.close()


SDR_TARGET = {'gamma': 'bt.1886', 'primaries': 'bt.709'}
PQ_TARGET = {'gamma': 'pq', 'primaries': 'bt.2020'}


def checked(window, fake, target):
    """The check after a change runs now (its timer ran out) and mpv answers with `target`."""
    window.display.check_timer.stop()
    window.display.check_renewal()
    fake.reply(window, 'video-target-params', target)


def test_direct3d_11_is_made_anew_only_when_its_swapchain_did_not_follow(tmp_path, monkeypatch, media, hdr):
    """Direct3D 11 (here the fallback mpv reports with no API asked for) with Auto: no renewal for a change
    of Windows HDR, but RENEW_CHECK_MS later mpv's target is read as on Vulkan: followed, nothing more;
    still SDR while it plays, made anew (RENEW_RETRIES at most); paused, no frame is drawn, so the check
    stays due until playback goes on. (Off-screen the Direct3D 11 target never follows: that it does by
    itself is shown on a real display, tests/test_hdr_switch_real.py.)"""
    folder, files = media
    monkeypatch.delenv('LUXACRIS_GPU_API')
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        assert not display.follows_alone()                     # mpv has not said what it runs on yet
        change(window, 'current-gpu-context', 'd3d11')
        assert display.follows_alone()
        hdr.on[DEVICE] = True
        window._display_settled()
        assert renewals(fake) == 0 and display.vo_hdr is True
        assert display.check_timer.isActive() and display.check_timer.interval() == display.RENEW_CHECK_MS
        checked(window, fake, PQ_TARGET)                       # followed
        assert renewals(fake) == 0 and not display.check_timer.isActive() and not display.check_due
        hdr.on[DEVICE] = False
        window._display_settled()
        assert renewals(fake) == 0 and display.vo_hdr is False and display.check_timer.isActive()
        hdr.on[DEVICE] = True
        window._display_settled()
        change(window, 'pause', True)
        checked(window, fake, SDR_TARGET)                      # paused: no frame drawn since
        assert renewals(fake) == 0 and display.check_due and not display.check_timer.isActive()
        change(window, 'pause', False)                         # frames again: the check runs once more
        assert display.check_timer.isActive() and not display.check_due
        checked(window, fake, SDR_TARGET)                      # playing and still SDR: made anew
        assert renewals(fake) == 1 and display.renew_retries == 1
        assert 'Player: the video output was made again for Windows HDR turned on, the output still SDR' \
            in window.backend.last_log
        for _ in range(display.RENEW_RETRIES + 1):
            checked(window, fake, SDR_TARGET)
        assert renewals(fake) == display.RENEW_RETRIES
    finally:
        window.close()


def test_direct3d_11_checks_do_not_pile_up(tmp_path, monkeypatch, media, hdr):
    """Toggled five times while paused, one check waits (a newer change restarts it, it never polls for
    good), an answer to an older check is dropped, and once playing the renewals from the check keep
    RENEW_GAP_S (never two at once)."""
    from luxacris.display_integration import DisplayIntegration
    monkeypatch.setattr(DisplayIntegration, 'RENEW_GAP_S', 1.5)
    folder, files = media
    monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        change(window, 'pause', True)
        serials = []
        for on in (True, False, True, False, True):            # rapid toggles while paused
            hdr.on[DEVICE] = on
            window._display_settled()
            serials.append(display.check_serial)
        assert len(set(serials)) == 5 and display.check_timer.isActive() and renewals(fake) == 0
        for _ in range(3):
            checked(window, fake, SDR_TARGET)
        assert display.check_due and not display.check_timer.isActive() and renewals(fake) == 0
        change(window, 'pause', False)
        display.check_timer.stop()
        display.check_renewal()                                # asked; then Windows HDR changes again
        hdr.on[DEVICE] = False
        window._display_settled()
        hdr.on[DEVICE] = True
        window._display_settled()
        fake.reply(window, 'video-target-params', SDR_TARGET)   # the older check's answer: dropped
        assert renewals(fake) == 0
        checked(window, fake, SDR_TARGET)
        assert renewals(fake) == 1
        checked(window, fake, SDR_TARGET)                      # within RENEW_GAP_S: waits, keeps its retry
        assert renewals(fake) == 1 and display.renew_retries == 1 and display.check_timer.isActive()
        assert display.check_timer.interval() <= int(display.RENEW_GAP_S * 1000) + 20
    finally:
        window.close()


@pytest.mark.parametrize('paused', [True, False], ids=['paused', 'playing'])
def test_direct3d_11_check_reads_windows_hdr_again_before_making_anew(tmp_path, monkeypatch, media, hdr, paused):
    """Direct3D 11 with Auto: Windows HDR off, then on again before the probe reads it (within a re-probe's
    wait, playing or paused), while the off change's check is due: the check reads the display again, follows
    it, and makes nothing anew (it held the picture up to 19 s). On a display that did not change again the
    check still makes the output anew (the test above)."""
    folder, files = media
    monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        hdr.on[DEVICE] = True
        window._display_settled()
        checked(window, fake, PQ_TARGET)
        hdr.on[DEVICE] = False
        window._display_settled()
        assert display.vo_hdr is False and display.check_timer.isActive()
        hdr.on[DEVICE] = True                          # the probe has not read it yet
        change(window, 'pause', paused)                # paused: the check reads the display before it waits
        sent = len(fake.sets())
        checked(window, fake, PQ_TARGET)
        assert renewals(fake) == 0 and display.vo_hdr is True and display.info.hdr_enabled is True
        assert len(fake.sets()) > sent                 # the HDR target went to mpv
        assert display.check_timer.isActive()          # and the new state's own check is due
    finally:
        window.close()


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_a_check_still_makes_anew_when_only_another_display_value_changed(tmp_path, monkeypatch, media, hdr, api):
    """The check reads the display again before it makes the output anew: when what changed is not Windows HDR
    (the peak, read again as the display settles) the new reading is followed and the check goes on, so mpv's
    output still SDR with Windows HDR on is made anew (or its retry stays due)."""
    from luxacris import display_probe
    from luxacris.display_probe import DisplayInfo
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    nits = [1000.0]
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: DisplayInfo(
        device=hdr.device, hdr_enabled=hdr.on.get(hdr.device, False), hdr_supported=True, max_nits=nits[0]))
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        hdr.on[DEVICE] = True
        window._display_settled()
        before = renewals(fake)
        nits[0] = 800.0                                # the display, still settling, reports another peak
        checked(window, fake, SDR_TARGET)              # Windows HDR on, mpv's output still SDR
        assert display.info.max_nits == 800.0
        assert renewals(fake) == before + 1 or display.check_timer.isActive(), (before, renewals(fake))
    finally:
        window.close()


@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_the_output_turning_pq_or_back_reads_windows_hdr_at_once(tmp_path, monkeypatch, media, hdr, api):
    """With Auto, mpv's output turning to PQ (or back) by itself means Windows already reports the change
    (follows): the player reads the display at once and sends the new target and settings with it, not at its
    next re-probe (on a real display 1.1-1.8 s later, a re-probe being skipped within PROBE_INTERVAL of the
    last). On Vulkan an output turns PQ by itself only where its surface offered HDR10 when mpv made it, which
    that PQ shows (target_seen)."""
    folder, files = media
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        change(window, 'video-target-params', SDR_TARGET)
        assert display.vo_hdr is False
        sdr = dict(display.sent)
        hdr.on[DEVICE] = True                          # Win+Alt+B, before any re-probe
        change(window, 'video-target-params', PQ_TARGET)
        assert display.vo_hdr is True and display.sent != sdr, (display.vo_hdr, display.sent)
        assert renewals(fake) == 0
        hdr.on[DEVICE] = False
        change(window, 'video-target-params', SDR_TARGET)
        assert display.vo_hdr is False and display.sent == sdr and renewals(fake) == 0
    finally:
        window.close()


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_windows_hdr_turned_off_is_followed_without_a_new_output(tmp_path, monkeypatch, media, hdr, api):
    """With Auto, mpv's swapchain turns SDR by itself when Windows HDR goes off, on Vulkan as on Direct3D 11
    (follows: mpv's colour-space hint follows the display, and SDR is among any surface's formats). Its
    output leaving PQ means Windows already reports the change: the player reads the display at once (on a
    real Vulkan display the next re-probe read it 1.53 s later) and makes nothing anew (before, Vulkan's output
    was made again: a moment of black and a gap in the sound). RENEW_CHECK_MS later mpv's target is read: still
    PQ while it plays, it is made anew; paused, no frame is drawn, so the check waits for playback."""
    folder, files = media
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    each = 1 if api == 'vulkan' else 0
    try:
        change(window, 'video-target-params', SDR_TARGET)
        sdr = dict(display.sent)
        hdr.on[DEVICE] = True
        window._display_settled()
        change(window, 'video-target-params', PQ_TARGET)
        checked(window, fake, PQ_TARGET)
        assert renewals(fake) == each and display.vo_hdr is True and display.sent != sdr
        hdr.on[DEVICE] = False                       # Win+Alt+B, within PROBE_INTERVAL of the last re-probe
        change(window, 'video-target-params', SDR_TARGET)
        assert display.info.hdr_enabled is False and display.vo_hdr is False and display.sent == sdr
        assert renewals(fake) == each and display.check_timer.isActive()
        checked(window, fake, SDR_TARGET)            # followed: nothing more
        assert renewals(fake) == each and not display.check_due
        # Read before mpv's output turned (a WM_DISPLAYCHANGE, the poll): nothing made anew either, and the
        # check finds it still PQ: made anew.
        hdr.on[DEVICE] = True
        window._display_settled()
        change(window, 'video-target-params', PQ_TARGET)
        made = renewals(fake)
        hdr.on[DEVICE] = False
        window._display_settled()
        assert renewals(fake) == made and display.vo_hdr is False
        checked(window, fake, PQ_TARGET)
        assert renewals(fake) == made + 1
        assert 'Player: the video output was made again for Windows HDR turned off, the output still PQ' \
            in window.backend.last_log
        # Paused: the swapchain turns with the next frame drawn, so the check waits for playback.
        hdr.on[DEVICE] = True
        window._display_settled()
        change(window, 'video-target-params', PQ_TARGET)
        checked(window, fake, PQ_TARGET)
        made = renewals(fake)
        change(window, 'pause', True)
        hdr.on[DEVICE] = False
        window._display_settled()
        checked(window, fake, PQ_TARGET)
        assert renewals(fake) == made and display.check_due and not display.check_timer.isActive()
        change(window, 'pause', False)
        assert display.check_timer.isActive() and not display.check_due
        checked(window, fake, SDR_TARGET)
        assert renewals(fake) == made
        # An earlier change's retries ran out: a later change that follows starts its own count, so its check
        # still makes the output anew where it did not follow.
        hdr.on[DEVICE] = True
        window._display_settled()                    # followed (this output has shown PQ, or Direct3D 11)
        checked(window, fake, PQ_TARGET)
        made = renewals(fake)
        display.renew_retries = display.RENEW_RETRIES
        hdr.on[DEVICE] = False
        window._display_settled()
        assert renewals(fake) == made and display.renew_retries == 0
        checked(window, fake, PQ_TARGET)
        assert renewals(fake) == made + 1
    finally:
        window.close()


def test_an_output_that_showed_pq_follows_windows_hdr_on_again(tmp_path, monkeypatch, media, hdr):
    """Vulkan with Auto: libplacebo picks from the formats the window's surface offered when mpv made the output.
    One that has shown PQ follows Windows HDR off and on again by itself (on screen: SDR 0.2 s after the switch
    off, PQ 0.2 s after it came on again): nothing made anew, and RENEW_CHECK_MS later the check reads it. One
    that never showed PQ (mpv started on an SDR desktop, or made anew while the display was still switching) may
    have no HDR10 to pick: made anew."""
    folder, files = media
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        change(window, 'video-target-params', SDR_TARGET)
        hdr.on[DEVICE] = True
        window._display_settled()
        assert renewals(fake) == 1                             # started on the SDR desktop
        checked(window, fake, SDR_TARGET)                      # the display was still switching: still SDR
        assert renewals(fake) == 2 and not display.vo_pq
        hdr.on[DEVICE] = False
        window._display_settled()
        hdr.on[DEVICE] = True
        window._display_settled()
        assert renewals(fake) == 3                             # this output never showed PQ: made anew
        hdr.on[DEVICE] = False
        display.probe()                                        # Windows HDR off again before the check reads
        checked(window, fake, PQ_TARGET)                       # its PQ counts all the same: HDR10 was offered
        assert display.vo_pq and renewals(fake) == 3
        hdr.on[DEVICE] = True
        display.probe()
        change(window, 'video-target-params', PQ_TARGET)
        hdr.on[DEVICE] = False
        change(window, 'video-target-params', SDR_TARGET)      # off: read at once, followed
        assert display.vo_hdr is False
        hdr.on[DEVICE] = True
        change(window, 'video-target-params', PQ_TARGET)       # on again: the same, by itself
        assert renewals(fake) == 3 and display.vo_hdr is True and display.check_timer.isActive()
        checked(window, fake, PQ_TARGET)
        assert renewals(fake) == 3
        hdr.on[DEVICE] = False                                 # read before mpv's output turned: followed too
        window._display_settled()
        hdr.on[DEVICE] = True
        window._display_settled()
        assert renewals(fake) == 3 and display.check_timer.isActive()
        checked(window, fake, SDR_TARGET)                      # it did not follow after all: made anew
        assert renewals(fake) == 4 and not display.vo_pq
        assert 'Player: the video output was made again for Windows HDR turned on, the output still SDR' \
            in window.backend.last_log
        checked(window, fake, PQ_TARGET)                       # the new output is PQ
        assert display.vo_pq
        display.arguments()                                    # a new mpv: its output has shown nothing yet
        assert not display.vo_pq
        window.set_display_setup(mode='hdr10')                 # the HDR formats report PQ whatever the swapchain did
        change(window, 'video-target-params', SDR_TARGET)
        change(window, 'video-target-params', PQ_TARGET)
        assert display.target == PQ_TARGET and not display.vo_pq
    finally:
        window.close()


@pytest.mark.parametrize('mode', ['hdr10', 'hdr-p3'])
def test_forced_hdr_formats_renew_on_direct3d_11(tmp_path, monkeypatch, media, hdr, mode):
    """The HDR formats force a PQ target (target-trc=pq), and mpv reports that target whatever the
    swapchain did, so the check could not see a Direct3D 11 swapchain that did not follow: with them the
    output is made anew as on Vulkan; only Auto relies on libplacebo following by itself."""
    folder, files = media
    monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        window.set_display_setup(mode=mode)
        assert not display.follows_alone() and renewals(fake) == 0
        hdr.on[DEVICE] = True
        window._display_settled()
        assert renewals(fake) == 1 and display.vo_hdr is True
        hdr.on[DEVICE] = False
        window._display_settled()
        assert renewals(fake) == 2
        window.set_display_setup(mode='auto')
        hdr.on[DEVICE] = True
        window._display_settled()
        assert display.follows_alone() and renewals(fake) == 2
    finally:
        window.close()


def test_direct3d_11_at_the_end_leaves_the_check_due(tmp_path, monkeypatch, media, hdr):
    """At the end of a video the Direct3D 11 check does not poll: it stays due and runs once frames come
    again, at a seek back from the end."""
    folder, files = media
    monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        window.autoplay_next = False
        change(window, 'eof-reached', True)
        hdr.on[DEVICE] = True
        window._display_settled()
        checked(window, fake, SDR_TARGET)
        assert renewals(fake) == 0 and display.check_due and not display.check_timer.isActive()
        display.poll_hdr()
        assert not display.check_timer.isActive()
        change(window, 'eof-reached', False)                   # seeked back: playing again
        assert display.check_timer.isActive() and not display.check_due
        checked(window, fake, PQ_TARGET)
        assert renewals(fake) == 0 and not display.check_due
    finally:
        window.close()


def test_direct3d_11_seeking_back_during_up_next_runs_the_check(tmp_path, monkeypatch, media, hdr):
    """A seek back from the end while Up next counts down cancels Up next and runs the check, which waits
    while Up next counts."""
    folder, files = media
    monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        assert window.autoplay_next and display.follows_alone()
        change(window, 'eof-reached', True)                    # Ep 2 is up next
        assert window.up_next_target is not None
        hdr.on[DEVICE] = True
        window._display_settled()
        checked(window, fake, SDR_TARGET)                      # not followed, but nothing drawn: due
        assert renewals(fake) == 0 and display.check_due and not display.check_timer.isActive()
        change(window, 'eof-reached', False)                   # seeked back: Up next is cancelled
        assert window.up_next_target is None and not display.at_end
        assert display.check_timer.isActive() and not display.check_due
        checked(window, fake, SDR_TARGET)                      # playing and still SDR: made anew
        assert renewals(fake) == 1
    finally:
        window.close()


def test_direct3d_11_with_up_next_checks_the_next_file(tmp_path, monkeypatch, media, hdr):
    """A check that comes while the next file loads (loaded False), and one at the end during Up next, stay
    due without polling, and the next file's start runs the check."""
    folder, files = media
    monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        change(window, 'eof-reached', True)                    # Ep 2 is up next
        assert window.up_next_target is not None
        hdr.on[DEVICE] = True                                  # Win+Alt+B meanwhile
        window._display_settled()
        checked(window, fake, SDR_TARGET)
        assert renewals(fake) == 0 and display.check_due and window.up_next_target is not None
        window.open_path(files['Ep 2.mkv'])                    # the next file opens: nothing loaded yet
        assert not window.loaded
        display.check_due = False
        display.check_renewal()                                # a check landing while it loads
        assert display.check_due
        load(window, fake, files['Ep 2.mkv'], open=False)      # its playback start reads it
        assert window.loaded and display.check_timer.isActive() and not display.check_due
        checked(window, fake, SDR_TARGET)                      # still SDR on the next file: made anew
        assert renewals(fake) == 1
    finally:
        window.close()


def test_sdr_output_keeps_its_swapchain_until_another_format_is_chosen(tmp_path, monkeypatch, media, hdr):
    folder, files = media
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    try:
        window.set_display_setup(mode='sdr')
        hdr.on[DEVICE] = True
        window._display_settled()
        assert renewals(fake) == 0 and window.display.vo_hdr is False      # SDR shows on any swapchain
        window.set_display_setup(mode='auto')
        assert renewals(fake) == 1 and window.display.vo_hdr is True
    finally:
        window.close()


def test_a_monitor_in_the_other_state_renews_the_swapchain(tmp_path, monkeypatch, media, hdr):
    folder, files = media
    probed(monkeypatch, hdr)
    from luxacris import display_mode
    monkeypatch.setattr(display_mode, 'window_device', lambda hwnd: hdr.device)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    try:
        hdr.device = r'\\.\DISPLAY2'
        hdr.on[hdr.device] = True
        window._screen_changed()
        assert renewals(fake) == 1 and window.display.device == r'\\.\DISPLAY2'
    finally:
        window.close()


def test_nothing_turns_hdr_on_while_or_after_the_window_closes(tmp_path, monkeypatch, media, hdr):
    """A playback log: "turned off again …: the player closed", "mpv exited", then "turned on for an HDR
    video" again, 0.6 s after the close. The features close before the window's _closing is set, and the
    window still reads loaded: the output switch's timer of the follow-up re-probe (switching ->
    target_settled, 2.1 s) ran out after the close, and its display_changed -> evaluate switched HDR on
    (reproduced on a hidden desktop with a fake HDR API). Every such late entry is tried here."""
    folder, files = media
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    vanish = window._vanish

    def leaving():                                             # what Windows and Qt send meanwhile
        window._screen_changed()
        window.display_changed()
        change(window, 'video-params', HDR)
        vanish()
    monkeypatch.setattr(window, '_vanish', leaving)
    assert feature.switched is not None
    window.close()
    assert hdr.calls == [('set', DEVICE, True), ('set', DEVICE, False)]
    assert not hdr.on[DEVICE] and not mark().exists() and local_hdr._ACTIVE == {}
    # And after close: late events, a pending follow-up, mpv's end; the output switch's own timer
    # (DisplayIntegration.switching: target_settled), which did it in that log.
    window._screen_changed()
    window.display_changed()
    window.target_settled()
    change(window, 'video-params', HDR)
    feature.evaluate()
    feature._follow_display(True, feature._follow)
    assert feature._switch() == 'the player is closing'
    assert hdr.calls == [('set', DEVICE, True), ('set', DEVICE, False)] and not hdr.on[DEVICE]
    local_hdr.restore_all()                                    # atexit
    assert hdr.calls == [('set', DEVICE, True), ('set', DEVICE, False)]


def test_quitting_first_leaves_hdr_off_too(tmp_path, monkeypatch, media, hdr):
    """aboutToQuit closes the features before the window gets its closeEvent."""
    folder, files = media
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    try:
        window._close_features()
        window.display_changed()
        change(window, 'video-params', HDR)
        assert hdr.calls == [('set', DEVICE, True), ('set', DEVICE, False)] and not hdr.on[DEVICE]
    finally:
        window.close()


def test_the_output_is_made_anew_again_while_it_still_shows_the_old_state(tmp_path, monkeypatch, media, hdr):
    """A display still switching when mpv asked offers no HDR10 yet: RENEW_CHECK_MS later mpv's target
    is read; still SDR while Windows HDR is on, the output is made anew again, RENEW_RETRIES times."""
    folder, files = media
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    sdr_target = {'gamma': 'bt.1886', 'primaries': 'bt.709'}
    try:
        hdr.on[DEVICE] = True
        window._display_settled()
        assert renewals(fake) == 1
        for retry in range(1, display.RENEW_RETRIES + 2):
            display.check_renewal()
            fake.reply(window, 'video-target-params', sdr_target)
            assert renewals(fake) == 1 + min(retry, display.RENEW_RETRIES)
        hdr.on[DEVICE] = False
        window._display_settled()                              # the next change starts its own count
        assert renewals(fake) == 1 + display.RENEW_RETRIES      # off: mpv's swapchain follows (follows)
        display.check_renewal()
        fake.reply(window, 'video-target-params', sdr_target)   # off and SDR: as wanted
        hdr.on[DEVICE] = True
        window._display_settled()
        display.check_renewal()
        fake.reply(window, 'video-target-params', {'gamma': 'pq', 'primaries': 'bt.2020'})   # on and PQ
        assert renewals(fake) == 2 + display.RENEW_RETRIES
        assert 'Player: the video output was made again for Windows HDR turned on, the output still SDR' \
            in window.backend.last_log
    finally:
        window.close()


def test_windows_hdr_toggled_with_no_message_is_followed_by_the_poll(tmp_path, monkeypatch, media, hdr):
    """Win+Alt+B while the player plays in front: no activation, maybe no WM_DISPLAYCHANGE either. The
    HDR_POLL_MS poll reads the display and follows a change; the same state changes nothing."""
    folder, files = media
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        assert display.hdr_watch.isActive() and display.hdr_watch.interval() == display.HDR_POLL_MS
        display.poll_hdr()
        assert renewals(fake) == 0
        hdr.on[DEVICE] = True
        display.poll_hdr()
        assert renewals(fake) == 1 and display.info.hdr_enabled is True and display.pending()
        display.poll_hdr()
        assert renewals(fake) == 1
        hdr.on[DEVICE] = False
        display.poll_hdr()
        assert renewals(fake) == 1 and display.info.hdr_enabled is False and display.vo_hdr is False
    finally:
        window.close()
    hdr.on[DEVICE] = True                                      # after close: nothing follows any more
    display.poll_hdr()
    display.check_renewal()
    assert renewals(fake) == 1 and not display.hdr_watch.isActive()


def test_a_new_mpv_starts_from_the_display_it_reads(tmp_path, monkeypatch, media, hdr):
    """mpv restarted (a crash, another GPU API) makes its output for the display as it is then: the
    renewal count starts again from its own `--vo=gpu-next`."""
    folder, files = media
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        hdr.on[DEVICE] = True
        window._display_settled()
        assert renewals(fake) == 1 and display.renewals == 1
        assert f'--vo={gpu_api.VIDEO_OUTPUT}' in gpu_api.arguments()
        display.arguments()                                    # a new mpv, started with HDR on
        assert display.renewals == 0 and display.vo_hdr is True
        window._display_settled()
        assert display.renewals == 0
    finally:
        window.close()


def test_the_end_of_an_hdr_video_leaves_windows_hdr_off(tmp_path, monkeypatch, media, hdr):
    """At the end of a lone HDR video the switch turns HDR off and Windows HDR stays off: nothing is made anew
    at the end (a renewal's exact seek would clear eof-reached, so the video would no longer read as ended and
    HDR would come on again); the output, which has shown PQ, follows HDR off and on again by itself."""
    folder, files = media
    probed(monkeypatch, hdr)
    scheduled = follow_ups(monkeypatch)
    window, fake, feature = playing(tmp_path, monkeypatch, files)
    display = window.display
    try:
        for ms, call in scheduled:
            call()
        change(window, 'video-target-params', PQ_TARGET)       # the output made for HDR shows PQ
        assert renewals(fake) == 1 and display.vo_hdr is True
        window.autoplay_next = False                           # nothing plays next
        change(window, 'eof-reached', True)
        assert hdr.calls == [('set', DEVICE, True), ('set', DEVICE, False)] and display.at_end
        for ms, call in scheduled[3:]:                         # the switch off's follow-ups, at the end
            call()
        display.poll_hdr()
        # followed by itself (follows): nothing due; the check waits for frames
        assert display.info.hdr_enabled is False and display.vo_hdr is False and not display.renewal_due()
        assert renewals(fake) == 1 and not display.renew_timer.isActive()
        assert hdr.calls == [('set', DEVICE, True), ('set', DEVICE, False)] and not hdr.on[DEVICE]
        assert feature.switched is None and not mark().exists()
        # Seeking back plays the HDR video again: on again, followed by the output by itself.
        change(window, 'eof-reached', False)
        assert hdr.calls[-1] == ('set', DEVICE, True) and not display.renew_timer.isActive()
        display.reprobe()                                      # the switch's follow-up reads it on
        assert renewals(fake) == 1 and display.vo_hdr is True
    finally:
        window.close()


def test_a_renewal_waits_while_up_next_counts_down(tmp_path, monkeypatch, media, hdr):
    """The renewal's seek would clear eof-reached and with it cancel Up next (quietly): a change of Windows
    HDR during the countdown waits for the next file."""
    folder, files = media
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        change(window, 'eof-reached', True)                    # Ep 2 is up next
        assert window.up_next_target is not None
        hdr.on[DEVICE] = True                                  # Win+Alt+B meanwhile
        display.poll_hdr()
        window._display_settled()
        window._screen_changed()
        assert renewals(fake) == 0 and display.renewal_due() and window.up_next_target is not None
        load(window, fake, files['Ep 2.mkv'])                  # the next file: its start applies with a probe
        assert not display.at_end and window.up_next_target is None
        assert renewals(fake) == 1 and display.vo_hdr is True
    finally:
        window.close()


def test_renewals_come_at_most_one_per_gap(tmp_path, monkeypatch, media, hdr):
    """A window dragged to and fro between displays in different HDR states, with the HDR10 format (made anew
    both ways; with Auto HDR off follows by itself): one renewal, then one more for the state it ends in,
    RENEW_GAP_S later."""
    from luxacris.display_integration import DisplayIntegration
    monkeypatch.setattr(DisplayIntegration, 'RENEW_GAP_S', 1.5)
    folder, files = media
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        window.set_display_setup(mode='hdr10')
        assert renewals(fake) == 0
        hdr.on[DEVICE] = True
        window._display_settled()
        assert renewals(fake) == 1
        hdr.on[DEVICE] = False
        window._display_settled()
        hdr.on[DEVICE] = True
        window._display_settled()
        hdr.on[DEVICE] = False
        window._display_settled()
        assert renewals(fake) == 1 and display.renew_timer.isActive()
        display.renew_timer.stop()
        display.renewed_at -= 2.0                              # the gap has passed
        display._renew_due()
        assert renewals(fake) == 2 and display.vo_hdr is False
        assert window.display.passes is None                   # Fit to this GPU reads the new output anew
    finally:
        window.close()


def test_every_renewal_names_the_output_anew():
    """A restarted mpv runs its first --vo again without DisplayIntegration.arguments: the next label
    still differs from it and from every earlier one."""
    labels = [gpu_api.renewed_output(n) for n in range(1, 6)]
    assert len(set(labels)) == 5 and f'--vo={gpu_api.VIDEO_OUTPUT}' in gpu_api.arguments()
    assert all(label != gpu_api.VIDEO_OUTPUT and label.endswith(':gpu-next') for label in labels)


def test_a_retry_that_falls_at_the_end_stays_due(tmp_path, monkeypatch, media, hdr):
    """Windows HDR came on just before the end: the first renewal still showed SDR and its check found the
    video at its end, where nothing is renewed. The renewal stays due: a seek back makes it."""
    folder, files = media
    probed(monkeypatch, hdr)
    window, fake, feature = playing(tmp_path, monkeypatch, files, setting='off')
    display = window.display
    try:
        hdr.on[DEVICE] = True
        window._display_settled()
        assert renewals(fake) == 1 and display.vo_hdr is True
        window.autoplay_next = False                           # nothing plays next
        change(window, 'eof-reached', True)
        display.check_renewal()
        fake.reply(window, 'video-target-params', {'gamma': 'bt.1886', 'primaries': 'bt.709'})
        assert renewals(fake) == 1 and display.renewal_due()   # not at the end, but still due
        assert display.renew_retries == 0
        change(window, 'eof-reached', False)                   # seeked back
        assert display.renew_timer.isActive()
        display.renew_timer.stop()
        display._renew_due()
        assert renewals(fake) == 2 and display.vo_hdr is True and not display.renewal_due()
    finally:
        window.close()


@pytest.mark.parametrize('newer, on, statuses, sent_kinds, took', [
    # Windows 11 24H2 refuses HDR: a refusal, never the older request, which can turn on automatic colour
    # management instead (a state local_hdr reads as off, so it would neither report it nor undo it).
    (True, True, [5], [16], False),
    (True, True, [0], [16], True),
    (True, False, [5, 0], [16, 10], True),       # off: SET_HDR_STATE, then the older request
    (False, False, [0], [10], True),             # before 24H2 the older request is the only one
    (False, True, [0], [], False),               # and HDR is not turned on there at all
])
def test_windows_hdr_is_turned_on_only_by_its_own_request(monkeypatch, newer, on, statuses, sent_kinds, took):
    from luxacris import display_probe as probe
    target = type('Target', (), {'adapterId': probe.LUID(), 'id': 1})()
    path = type('Path', (), {'targetInfo': target})()
    monkeypatch.setattr(probe, '_display_path', lambda device: path)
    monkeypatch.setattr(probe, '_device_info',
                        lambda _path, kind, _struct: object() if newer and kind == display_hdr.GET_COLOR_INFO2 else None)
    sent, replies = [], iter(statuses)

    def send(request):
        sent.append((request.header.type, request.value))
        return next(replies, 0)

    monkeypatch.setattr(display_hdr, '_set_device_info', send)
    assert REAL_SET_HDR(display_hdr.HdrApi(), DEVICE, on) is took
    assert sent == [(kind, int(on)) for kind in sent_kinds]


# -- The YouTube player: the same switch in its own window and shown in the page (PlayerWindow._build_extra).

YOUTUBE = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'     # the bridge fixture's video
NEXT = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'
VIDEO = {'video': 'aqz-KE-bpKQ'}


@pytest.fixture
def switch_as_shipped(monkeypatch, keep_local_features_contained):
    """Turn on Windows HDR for HDR video as a fresh install has it, on (conftest starts every test with it off)."""
    from conftest import SHIPPED_DISPLAY_DEFAULTS
    monkeypatch.setattr(local_hdr, 'DEFAULT', SHIPPED_DISPLAY_DEFAULTS['hdr'])


def load_youtube(window, params=HDR, source=YOUTUBE):
    """A video loaded in the YouTube player's window, as mpv reports one."""
    window.source = source
    window.loading, window.loaded = True, False
    window._event({'event': 'start-file'})
    window._event({'event': 'file-loaded'})
    change(window, 'video-params', params)


@pytest.fixture
def youtube_hdr(switch_as_shipped, hdr, bridge, monkeypatch):
    """The YouTube player's window and its browser connection, nothing saved, with a recorded mpv; play(params,
    source) loads a video in it as mpv reports one."""
    from test_overlay import Surface
    window = bridge.window
    bridge.overlay.surface = Surface()
    fake = Fake()
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda _: True))
    monkeypatch.setattr(window.backend, 'command', fake.command)
    return window, fake, lambda params=HDR, source=YOUTUBE: load_youtube(window, params, source)


TARGET = {'gamma': 'pq', 'primaries': 'bt.2020'}        # mpv's video-target-params of an HDR10 output


def on_off(fake):
    """Each request the fake Windows HDR took: True for On, False for Off."""
    return [call[2] for call in fake.calls if call[0] == 'set']


@pytest.mark.parametrize('location', ['detached', 'attached'])
def test_the_youtube_player_turns_windows_hdr_on_in_its_window_and_in_the_page(youtube_hdr, hdr, monkeypatch, location):
    """On where nothing is saved, as in the local player: an HDR video turns Windows HDR on in the YouTube player's own
    window and shown in the page (there the whole display, the browser included, is in HDR until the video ends; on
    the display the page's surface is placed on, once it is placed), says so on the video and in the Playback log,
    and the refresh-rate switch hears of it."""
    from test_overlay import frame
    window, fake, play = youtube_hdr
    feature = local_hdr.feature_of(window)
    told = []
    monkeypatch.setattr(window.browser_refresh, 'hdr_switched', lambda device, on: told.append((device, on)))
    window.browser_bridge.handle(dict(VIDEO, action='mode', value=location))
    assert window.attached_overlay.mode == location and feature.enabled and hdr.calls == []
    play()
    if location == 'attached':
        assert hdr.calls == []
        window.attached_overlay.update(frame())                # the surface placed over the page
    assert hdr.calls == [('set', DEVICE, True)] and hdr.markers[0]['pid'] == os.getpid() and told == [(DEVICE, True)]
    assert 'Windows HDR on for this video' in osd(fake) and feature.row_value() == 'Turned on for this video'
    assert f'Player: Windows HDR turned on for an HDR video on {DEVICE}' in window.backend.last_log
    assert not window.settings.contains(local_hdr.SETTING)


@pytest.mark.parametrize('page, said, next_video, calls', [
    ('follows', [None, True], HDR, [True]), ('follows', [None, True], SDR, [True, False]),
    ('stops', [None, False], None, None), ('stops', [None, False, None, False], None, None),
    ('stops', [None, False, True], None, None), ('cancelled', [True, False], None, None), ('gone', [None], None, None),
    ('browser', [None], None, None), ('older page', [], None, None)],
    ids=['an HDR video next', 'an SDR video next', 'YouTube stops', 'YouTube stops, then not known, then stops',
         'YouTube stops, then commits', 'its countdown cancelled', 'the page gone', 'the browser closed',
         'a page that does not say'])
def test_the_video_youtube_plays_next_keeps_windows_hdr_for_its_own_frames(youtube_hdr, hdr, page, said, next_video,
                                                                          calls):
    """The YouTube player's Up next is the video YouTube plays next, as the page's statuses say once YouTube settled it
    (its countdown, its move to the next video): from the end until then (not known yet) HDR stays, and the next
    video's own frames decide, never the finished one's. With nothing next (YouTube stops, its countdown cancelled,
    the page's connection or the browser gone, a page that does not say it) the end turns it off, and a later answer
    never turns it on for the finished video; an answer about another playback changes nothing; seeking back turns it
    on again, and the next end waits for the page again."""
    from test_browser import FakeClient
    window, fake, play = youtube_hdr
    bridge = window.browser_bridge

    def mpv(name, data):                                    # as mpv reports it: to the window, then the bridge
        window.backend.event.emit({'event': 'property-change', 'name': name, 'data': data})

    def load(params):
        for event in ('start-file', 'file-loaded'):
            window.backend.event.emit({'event': event})
        mpv('video-params', params)
    opened = bridge.handle({'action': 'open', 'url': YOUTUBE, 'mode': 'detached', 'history': 'off',
                            **({} if page == 'older page' else {'upNext': True})})
    watcher = bridge.watcher = FakeClient(b'')
    watcher.deleteLater = lambda: None
    load(HDR)
    mpv('video-target-params', TARGET)                      # forgotten at the next video's start (display_changed)
    window.page_stream, window.duration, window.position = 'recorded', 60.0, 60.0
    mpv('eof-reached', True)
    assert on_off(hdr) == ([True, False] if page == 'older page' else [True])    # until the page says
    bridge.handle({'action': 'status', 'upNext': {'playId': 'f' * 32, 'value': False}})     # another playback's
    assert on_off(hdr) == ([True, False] if page == 'older page' else [True])
    for value in said:                                      # the page's statuses
        bridge.handle({'action': 'status', 'upNext': {'playId': opened['playId'], 'value': value}})
    if page == 'follows':
        assert on_off(hdr) == [True]
        bridge.handle({'action': 'open', 'url': NEXT, 'mode': 'detached', 'history': 'off', 'upNext': True,
                       'follow': opened['playId']})
        assert on_off(hdr) == [True]                        # the next video opens: nothing changes meanwhile
        load(next_video)
        assert on_off(hdr) == calls
        return
    if page == 'gone':
        bridge._remove(watcher)
    elif page == 'browser':
        bridge.browser_pid = 4242
        bridge.browser_exited(4242)                         # the detached window plays on
    assert on_off(hdr) == [True, False]
    mpv('eof-reached', False)                               # seeking back into the video
    assert on_off(hdr) == [True, False, True]
    if page in ('stops', 'cancelled'):
        mpv('eof-reached', True)                            # its end again: the page answers again
        assert on_off(hdr) == [True, False, True]


def test_in_the_page_the_display_is_the_one_the_surface_is_placed_on(youtube_hdr, hdr):
    """Shown in the page, the window sits where the detached one was (Display 1 here) until its surface is placed over
    the page (on Display 2): nothing is switched before the first placement, then the page's display is; a video that
    follows places the surface anew, and what is read of the old place meanwhile moves nothing."""
    from test_overlay import frame
    window, fake, play = youtube_hdr
    overlay, second = window.attached_overlay, r'\\.\DISPLAY2'
    placed = overlay.surface.place

    def place(hwnd, *args):                                 # the surface goes over the page, on the other display
        placed(hwnd, *args)
        hdr.device = second
    overlay.surface.place = place
    window.browser_bridge.handle(dict(VIDEO, action='mode', value='attached'))
    play()
    window._screen_changed()                                # Qt on the old place
    assert hdr.calls == []
    overlay.update(frame())
    assert hdr.calls == [('set', second, True)]
    hdr.device = DEVICE                                     # a video that follows: its surface waits for its place
    overlay.reset()
    window._screen_changed()
    play(HDR, NEXT)
    overlay.update(frame())
    assert hdr.calls == [('set', second, True)] and local_hdr.feature_of(window).switched.device == second


@pytest.mark.parametrize('leave', ['sdr_next', 'failed', 'renderer', 'page', 'setting_off', 'output_sdr',
                                   'output_sdr_silent', 'output_sdr_opening', 'other_monitor', 'close', 'quit'])
def test_youtube_hdr_off_for_sdr_next_failure_return_to_page_switch_off_sdr_output_other_display_close_quit(
        youtube_hdr, hdr, leave):
    """The local player's rules in the YouTube player: an SDR video next; a video that failed; a renderer that could not
    start again; the video given back to the page's own player (the paused video the hidden window keeps turns
    nothing on again); the switch turned off in the page's menu; SDR output, chosen in the page, taken without a
    message (the other player's choice at the next video) or chosen while the next video opens; another display; the
    window's close; the app's quit."""
    window, fake, play = youtube_hdr
    feature, bridge = local_hdr.feature_of(window), window.browser_bridge
    play()
    assert feature.switched is not None and mark().exists()
    if leave == 'sdr_next':
        play(SDR, NEXT)
    elif leave == 'failed':
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
    elif leave == 'renderer':
        window.backend.failed = True
        window._restart_failed('mpv could not start')
    elif leave == 'page':
        bridge.handle(dict(VIDEO, action='release'))
        assert not hdr.on[DEVICE]                              # at once: the paused window may hear nothing more
        change(window, 'video-params', HDR)                    # what it still hears turns nothing on for its video
        window.display_changed()
        assert window.loaded
    elif leave == 'setting_off':
        page = bridge.handle(dict(VIDEO, action='display', value={'hdr_switch': False}, page='display'))['pages']
        switch = next(row for row in page['display']['rows'] if row.get('title') == local_hdr.TITLE)
        assert not switch.get('checked') and switch['change'] == {'hdr_switch': True}
        assert window.settings.value(local_hdr.SETTING) == 'off'
    elif leave == 'output_sdr':
        bridge.handle(dict(VIDEO, action='display', value={'mode': 'sdr'}))
    elif leave == 'output_sdr_silent':
        window.set_display_setup(osd=False, save=False, mode='sdr')
    elif leave == 'output_sdr_opening':
        window.url.setText(NEXT)
        window.open_source()
        assert window.loading and on_off(hdr) == [True]
        window.set_display_setup(mode='sdr')
    elif leave == 'other_monitor':
        hdr.device = r'\\.\DISPLAY2'
        window._screen_changed()
    elif leave == 'close':
        window.close()
    else:
        window._close_browser_features()                       # what aboutToQuit runs
    assert ('set', DEVICE, False) in hdr.calls and not hdr.on[DEVICE]
    if leave == 'other_monitor':
        assert hdr.calls[-1] == ('set', r'\\.\DISPLAY2', True) and feature.switched.device == r'\\.\DISPLAY2'
        return
    assert feature.switched is None and not mark().exists()


def test_the_youtube_players_output_follows_its_switch(youtube_hdr, hdr, monkeypatch):
    """As in the local player, the output follows Windows HDR after the switch: re-probed at FOLLOW_AT_MS."""
    window, fake, play = youtube_hdr
    scheduled = follow_ups(monkeypatch)
    reprobed = []
    monkeypatch.setattr(window.display, 'reprobe', lambda: reprobed.append(True))
    play()
    assert [ms for ms, _ in scheduled] == list(local_hdr.FOLLOW_AT_MS)
    scheduled[0][1]()
    assert reprobed == [True]


def test_another_running_players_switch_is_left_alone_by_the_youtube_player(youtube_hdr, hdr, monkeypatch):
    """One switch owner per display, whichever player holds it: the local player's live marker there."""
    window, fake, play = youtube_hdr
    monkeypatch.setattr(local_hdr, 'owner_running', lambda marker: True)
    write_marker(mark(), DEVICE, None, pid=os.getpid() + 1, started=1, extra=session())
    play()
    assert hdr.calls == [] and local_hdr.feature_of(window).row_value() == 'Another player window switched it'
    assert read_marker(mark())['pid'] == os.getpid() + 1


def test_hdr_the_viewer_turns_off_in_windows_stays_off_for_that_youtube_video(youtube_hdr, hdr, monkeypatch):
    """The YouTube player knows its video by its address (PlayerWindow.opened): HDR the viewer turned off in Windows
    is not turned on again for that video when mpv loads it anew (another quality), and is for the next video."""
    window, fake, play = youtube_hdr
    feature = local_hdr.feature_of(window)
    monkeypatch.setattr(window.display, 'reprobe', lambda: window.display_changed())
    play()
    feature._follow_display()                                  # HDR reads on: the switch is confirmed
    hdr.on[DEVICE] = False                                     # Settings > Display > Use HDR: off
    window.display_changed()
    assert feature.switched is None and not mark().exists()
    play()
    assert hdr.calls == [('set', DEVICE, True)]
    assert feature.row_value() == local_hdr.TAKEN_OVER[:1].upper() + local_hdr.TAKEN_OVER[1:]
    play(HDR, NEXT)
    assert hdr.calls == [('set', DEVICE, True), ('set', DEVICE, True)]


def test_the_other_players_change_of_the_switch_comes_with_the_next_video(tmp_path, monkeypatch, hdr, switch_as_shipped):
    """One choice for both players, each window with its own store and the shared one (settings_check.PlayerSettings):
    turned off in the local player's menu while the YouTube player holds HDR on, the YouTube player's video keeps it
    and its next video turns HDR off; turned on in the YouTube player's menu, the local player's next video has it."""
    from luxacris.app import PlayerWindow
    from luxacris.local_app import LocalPlayerWindow
    from luxacris.local_library import Library
    monkeypatch.setattr(MpvBackend, 'start', lambda *a, **k: None)
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    local, youtube = LocalPlayerWindow(library=Library(tmp_path / 'library.json')), PlayerWindow()
    try:
        load_youtube(youtube)
        assert on_off(hdr) == [True]
        local.set_display_setup(hdr_switch=False)              # the local player's menu
        youtube.display_changed()
        assert local_hdr.feature_of(youtube).enabled and on_off(hdr) == [True]     # the video that plays keeps it
        load_youtube(youtube, HDR, NEXT)
        assert not local_hdr.feature_of(youtube).enabled and on_off(hdr) == [True, False]
        assert (f'Player: Windows HDR turned off again on {DEVICE}: the setting was turned off'
                in youtube.backend.last_log)
        youtube.set_display_setup(hdr_switch=True)              # the YouTube player's menu
        local_hdr.feature_of(local).file_loaded()               # the local player's next video
        assert local_hdr.feature_of(local).enabled
    finally:
        youtube.close()
        local.close()


def test_the_in_page_hdr_output_page_ends_in_the_switch(youtube_hdr, hdr, monkeypatch):
    """The page's menu has the local player's row, words, value and reasons: under Windows HDR the switch with what it
    does now, then its note; where it cannot act (not on Windows) greyed, saying why."""
    window, fake, play = youtube_hdr
    page = lambda: window.browser_bridge.handle(dict(VIDEO, action='page', value='display', page='display'))[
        'pages']['display']['rows']
    play()
    section, switch, note = page()[-3:]
    assert section == {'kind': 'section', 'text': 'Windows HDR'}
    assert switch == {'kind': 'toggle', 'title': local_hdr.TITLE, 'value': 'Turned on for this video', 'checked': True,
                      'change': {'hdr_switch': False}, 'next': 'display', 'glyph': 'monitor-shimmer'}
    assert note == {'kind': 'note', 'text': local_hdr.NOTE, 'tone': 'muted'}
    monkeypatch.setattr(local_hdr, 'SYSTEM', None)
    switch = page()[-2]
    assert (switch['enabled'], switch['value'], switch['tip']) == (False, 'Windows only', local_hdr.OFF_WINDOWS)


def test_the_youtube_players_start_turns_off_hdr_a_player_left_on(tmp_path, monkeypatch, hdr):
    """A player that ended without turning HDR off (a crash) left its marker: the YouTube player's start puts
    it back, as the local player's does."""
    write_marker(mark(r'\\.\DISPLAY3'), r'\\.\DISPLAY3', None, pid=0x7FFFFFF0, started=1, extra=session())
    window = make_youtube(tmp_path, monkeypatch)
    try:
        assert hdr.calls == [('restore', r'\\.\DISPLAY3')] and not mark(r'\\.\DISPLAY3').exists()
    finally:
        window.close()


def test_hdr_a_player_left_on_since_this_start_stays_to_undo_when_windows_refuses(tmp_path, monkeypatch, hdr):
    """Undoing a dead player's switch from this Windows start fails: its marker stays for the next start to undo, and
    no message says it was left on (that message is for switches from before a restart)."""
    write_marker(mark(), DEVICE, None, pid=0x7FFFFFF0, started=1, extra=session())
    monkeypatch.setattr(hdr, 'restore', lambda device: hdr.calls.append(('restore', device)) and False)
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        QTest.qWait(20)
        assert hdr.calls == [('restore', DEVICE)] and mark().exists()
        assert window.home.message_text() != local_hdr.LEFT_ON
    finally:
        window.close()


def left_on_before_a_restart(monkeypatch):
    """Windows HDR on (the user's, after a restart) and a dead player's marker from before it."""
    fake = FakeHdr(enabled=True)
    monkeypatch.setattr(local_hdr, 'SYSTEM', fake)
    write_marker(mark(), DEVICE, None, pid=0x7FFFFFF0, started=1, extra=session())
    monkeypatch.setattr(display_hdr, 'boot_time', lambda: read_marker(mark())['written'] + 3600)
    return fake


def test_hdr_left_on_before_a_restart_is_said_in_the_youtube_players_own_window(tmp_path, monkeypatch):
    """The YouTube player, started by the browser, switches nothing for such a marker; it says so on its message banner
    once its window shows outside the page (in the page nothing is said there), and only then drops the marker."""
    from luxacris.browser_bridge import BrowserBridge
    from test_overlay import Surface
    fake = left_on_before_a_restart(monkeypatch)
    window = make_youtube(tmp_path, monkeypatch)
    bridge = BrowserBridge(window, name=f'luxacris-hdr-left-{os.getpid()}-{id(window)}')
    bridge.overlay.surface = Surface()
    banner = window.message_banner
    try:
        assert fake.calls == [] and mark().exists() and banner.isHidden()
        bridge.overlay.attach()                                 # shown in the page
        assert banner.isHidden() and mark().exists()
        bridge.overlay.detach()                                 # its own window
        assert not banner.isHidden() and local_hdr.LEFT_ON in banner.label.text() and not mark().exists()
        assert 'Player: Windows HDR markers from an earlier Windows start or sign-in dropped' in window.backend.last_log
    finally:
        bridge.close()
        window.close()


def test_hdr_left_on_is_said_once_by_whichever_players_window_the_viewer_sees_first(tmp_path, monkeypatch, media):
    """The marker is the one notice for both players: the YouTube player shown in the page says nothing; the local
    player's start says it and drops the marker; the YouTube player's own window shown later says nothing again."""
    from luxacris.browser_bridge import BrowserBridge
    from test_overlay import Surface
    fake = left_on_before_a_restart(monkeypatch)
    youtube = make_youtube(tmp_path, monkeypatch, 'youtube')
    bridge = BrowserBridge(youtube, name=f'luxacris-hdr-once-{os.getpid()}-{id(youtube)}')
    bridge.overlay.surface = Surface()
    try:
        bridge.overlay.attach()
        local, _ = make_window(tmp_path, monkeypatch)
        try:
            QTest.qWait(20)
            assert local.home.message_text() == local_hdr.LEFT_ON and not mark().exists()
        finally:
            local.close()
        bridge.overlay.detach()
        assert youtube.message_banner.isHidden() and fake.calls == []
    finally:
        bridge.close()
        youtube.close()


def test_hdr_left_on_the_youtube_player_did_not_show_is_said_by_the_local_players_start(tmp_path, monkeypatch, media):
    """Not shown in the YouTube player (it stayed hidden behind the page), the marker stays: the local player's next
    start says it on its home page, as without the YouTube player."""
    fake = left_on_before_a_restart(monkeypatch)
    youtube = make_youtube(tmp_path, monkeypatch)
    youtube.close()
    assert mark().exists()
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        QTest.qWait(20)
        assert window.home.message_text() == local_hdr.LEFT_ON and not mark().exists() and fake.calls == []
    finally:
        window.close()
