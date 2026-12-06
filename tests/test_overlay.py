# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import math
import os
import re
import types

import pytest
from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtWidgets import QApplication, QWidget

from luxacris import attached_overlay
from luxacris.attached_overlay import AttachedOverlay, layout
from luxacris.browser_protocol import validate
from luxacris.app import PlayerWindow
from conftest import FOREGROUND, background_window


def frame(**changes):
    return dict(visible=True, title='Video - YouTube', dpr=1.5, width=1000,
                height=700, rect=dict(x=20, y=-40, width=800, height=450),
                holes=[dict(x=20, y=350, width=800, height=60)], **changes)


def test_a_moving_overlay_logs_its_place_once_a_second(monkeypatch):
    """A page scrolling under the attached player moves it every frame: one line a second at
    most, the last place written before the next state's line."""
    lines, now = [], [0.0]
    monkeypatch.setattr(attached_overlay.player_log, 'write_line', lambda path, line: lines.append(line))
    from luxacris.player_log import PlaybackJournal
    player = types.SimpleNamespace(journal=PlaybackJournal('youtube'))
    overlay = types.SimpleNamespace(player=player, traced=None, traced_at=float('-inf'), trace_pending=None, clock=lambda: now[0])
    AttachedOverlay.trace(overlay, 'shown A')
    for n in range(10):
        now[0] += 0.05
        AttachedOverlay.trace(overlay, f'shown B{n}', moving=True)
    assert lines == ['shown A']
    AttachedOverlay.trace(overlay, 'hidden: page hidden')
    assert lines == ['shown A', 'shown B9', 'hidden: page hidden']
    AttachedOverlay.trace(overlay, 'shown C')
    now[0] += 2
    AttachedOverlay.trace(overlay, 'shown D', moving=True)
    assert lines[-2:] == ['shown C', 'shown D']


def test_layout_clips_scrolling_and_preserves_video_aspect_on_negative_monitor():
    geometry, clip, holes = layout(frame(), (-1920, 100, 1500, 1050))
    assert geometry == (-1890, 40, 1200, 675)
    assert clip == (0, 60, 1200, 675)
    assert holes == [(0, 585, 1200, 675)]


def test_layout_snaps_video_and_cutouts_to_shared_device_pixel_edges():
    # 150% scaling puts odd CSS coordinates on half pixels. Python's banker's
    # rounding moved some edges down; rounding sizes separately left a 1 px
    # sliver of video beside a cutout covering the same element.
    rect = dict(x=101, y=41, width=301, height=169)
    value = frame(); value.update(rect=rect, holes=[rect])
    geometry, clip, holes = layout(value, (0, 0, 1500, 1050))
    assert geometry == (152, 62, 451, 253)
    assert holes == [(0, 0, 451, 253)] and clip == (0, 0, 451, 253)
    rect = dict(x=103, y=43, width=300, height=168)
    value.update(rect=rect, holes=[])
    assert layout(value, (0, 0, 1500, 1050))[0] == (155, 65, 450, 252)


@pytest.mark.parametrize('patch', [dict(dpr=math.nan), dict(dpr=20), dict(width=True),
    dict(title=''), dict(holes=[{}]*33), dict(rect={'x':0,'y':0,'width':-1,'height':200}),
    dict(visible='yes')])
def test_invalid_overlay_geometry_rejected(patch):
    value = frame(); value.update(patch)
    with pytest.raises(ValueError):
        validate(dict(action='overlay', video='aqz-KE-bpKQ', value=value))


def test_hidden_overlay_discards_all_coordinates():
    assert validate(dict(action='overlay',video='aqz-KE-bpKQ',value={'visible':False,'hwnd':1234}))['value'] == {'visible':False}


def test_binding_retains_owner_when_an_identical_browser_window_gets_focus():
    import ctypes
    from luxacris.attached_overlay import WindowsSurface
    class User32:
        foreground = 11
        def GetForegroundWindow(self): return self.foreground
        def GetWindowThreadProcessId(self, hwnd, pid):
            ctypes.cast(pid, ctypes.POINTER(ctypes.c_ulong)).contents.value = 100 + hwnd
            return 1
    surface = WindowsSurface.__new__(WindowsSurface)
    surface.u = User32(); surface.binding = None; surface.binding_token = None
    surface.watch = lambda process_id: None
    surface.browser_viewport = lambda hwnd, _: (hwnd, (0, 0, 800, 600))
    value = frame(windowToken='first', focused=True)
    assert surface.viewport(value)[0] == 11
    surface.u.foreground = 22; value['focused'] = False
    assert surface.viewport(value)[0] == 11
    # A moved tab has a new extension-assigned window identity. Never silently
    # attach its content to the previous window, even with an identical title.
    value['windowToken'] = 'second'
    assert surface.viewport(value) is None
    value['focused'] = True
    assert surface.viewport(value)[0] == 22


@pytest.mark.skipif(os.name != 'nt', reason='Win32 window placement')
def test_placement_corrects_external_resize_and_follows_browser_events():
    import ctypes
    from ctypes import wintypes
    from luxacris.attached_overlay import WindowsSurface
    app = QApplication.instance() or QApplication([])
    surface = WindowsSurface()
    video, browser = QWidget(), QWidget()
    for window in (video, browser):
        window.resize(300, 200); background_window(window); window.show()
    app.processEvents()
    hwnd, browser_hwnd = int(video.winId()), int(browser.winId())
    geometry = (-10000, -9000, 320, 180)
    def rect():
        r = wintypes.RECT(); surface.u.GetWindowRect(hwnd, ctypes.byref(r))
        return (r.left, r.top, r.right-r.left, r.bottom-r.top)
    styles = surface.enter(hwnd)  # borderless, as attached; no minimum frame size
    try:
        surface.place(hwnd, geometry, (0, 0, 320, 180), [], browser_hwnd)
        assert rect() == geometry
        # Qt resizes the HWND itself on WM_DPICHANGED (browser dragged to a
        # monitor with another scale). An unchanged frame must still correct it.
        surface.u.SetWindowPos(hwnd, None, -10000, -9000, 480, 270, 0x14)
        surface.place(hwnd, geometry, (0, 0, 320, 180), [], browser_hwnd)
        assert rect() == geometry
        # A click raises the browser over the video without changing the
        # insert-after target (HWND_NOTOPMOST); the same frame must restack it.
        assert surface.stacked(hwnd, browser_hwnd)
        surface.u.SetWindowPos(browser_hwnd, None, 0, 0, 0, 0, 0x13)  # HWND_TOP, no move/size/activation
        assert not surface.stacked(hwnd, browser_hwnd)
        surface.place(hwnd, geometry, (0, 0, 320, 180), [], browser_hwnd)
        assert surface.stacked(hwnd, browser_hwnd)
        # Browser moves are delivered immediately rather than at the next poll.
        events = []
        surface.changed = events.append
        surface.binding = (browser_hwnd, os.getpid())
        surface.watch(os.getpid())
        assert surface.hooks
        surface.u.SetWindowPos(browser_hwnd, None, -10000, -8000, 300, 200, 0x14)
        for _ in range(20):
            app.processEvents()
            if 0x800B in events:
                break
        assert 0x800B in events
        surface.leave(hwnd, styles)
        assert not surface.hooks and surface.hooked is None
    finally:
        surface.watch(None); video.close(); browser.close()


def test_private_overlay_keeps_geometry_and_omits_external_error_text(player, monkeypatch, tmp_path):
    path = tmp_path / 'overlay.log'
    monkeypatch.setenv('LUXACRIS_OVERLAY_LOG', str(path))
    surface = Surface()
    overlay = AttachedOverlay(player, surface)
    player.attached_overlay = overlay
    player.journal.select('pRiVaTe_492')
    overlay.attach()
    player.loaded = True
    overlay.update(frame())
    def refused(*args):
        raise OSError('could not place private title pRiVaTe_492')
    monkeypatch.setattr(surface, 'place', refused)
    overlay.refresh()
    assert 'private title' in overlay.error
    player.journal.select(None)
    overlay.refresh()
    text = path.read_text(encoding='utf-8')
    assert 'shown (' in text and 'hidden: failed (Could not place the video window.)' in text
    assert 'pRiVaTe_492' not in text and 'private title' not in text


def test_overlay_binds_browser_during_loading_before_focus_can_move(player):
    surface = Surface(); seen = []
    surface.viewport = lambda f: seen.append(f) or surface.found
    overlay = AttachedOverlay(player, surface); player.attached_overlay = overlay
    overlay.attach(); player.loaded = False; overlay.update(frame())
    assert seen and not overlay.visible
    player.loaded = True; overlay.refresh()
    assert overlay.visible


class Surface:
    def __init__(self):
        self.found = (7, (0, 0, 1500, 1050))
        self.placements = []
        self.hidden = False
    def conceal(self, hwnd): self.hidden = True
    def enter(self, hwnd): return (1, 2)
    def leave(self, hwnd, styles): self.hidden = True
    def hide(self, hwnd): self.hidden = True
    def viewport(self, value): return self.found
    def place(self, hwnd, *args): self.hidden = False; self.placements.append(args)


@pytest.fixture
def player(tmp_path, monkeypatch):
    from luxacris.backend import MpvBackend
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_, **__: None)   # never a real mpv in a routine test
    window = PlayerWindow(settings=QSettings(str(tmp_path/'overlay.ini'), QSettings.Format.IniFormat))
    yield window
    window.close()


def test_overlay_hides_on_focus_loss_hidden_page_and_expired_heartbeat(player):
    clock = [0]
    surface = Surface()
    overlay = AttachedOverlay(player, surface, lambda: clock[0])
    player.attached_overlay = overlay
    original = player.minimumSize()
    overlay.attach(); player.loaded = True
    overlay.update(frame())
    assert overlay.visible and not surface.hidden
    surface.found = None; overlay.refresh()
    assert not overlay.visible and surface.hidden
    surface.found = (7, (0,0,1500,1050)); overlay.refresh()
    assert overlay.visible
    overlay.update({'visible':False}); assert not overlay.visible
    # Background tabs throttle heartbeats to about once a minute (or freeze):
    # a hidden page going quiet must not stop native playback.
    clock[0] = 400; overlay.refresh()
    assert not overlay.visible and not overlay.error
    clock[0] = 0
    overlay.update(frame()); clock[0] = 3; overlay.refresh()
    assert not overlay.visible and not overlay.error
    player.paused = False
    clock[0] = 11; overlay.refresh()
    assert overlay.error and overlay.recovery_paused is False
    overlay.update(frame()); assert not overlay.visible  # sticky recovery, no ghost reappearance
    overlay.detach(False)
    assert overlay.mode == 'detached' and player.minimumSize() == original
    assert player.settings_banner.isHidden()        # settings saved: no Warning to show again


def test_the_state_log_of_a_test_never_reaches_the_users_log(player, monkeypatch, tmp_path):
    """A test's surface states never reach the overlay's log of the user's real sessions: conftest
    moves it (LUXACRIS_OVERLAY_LOG); without the variable it is the user's, overlay.log in the
    players' log folder (%LOCALAPPDATA%\\LuxAcris\\Logs)."""
    import luxacris.attached_overlay as attached
    from luxacris import player_log
    monkeypatch.delenv('LUXACRIS_LOG_DIR')
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'AppData'))
    users = tmp_path / 'AppData' / 'LuxAcris' / 'Logs' / 'overlay.log'
    assert os.environ.get('LUXACRIS_OVERLAY_LOG') and os.path.normcase(attached.trace_path()) != os.path.normcase(users)
    own = tmp_path / 'overlay.log'
    monkeypatch.setenv('LUXACRIS_OVERLAY_LOG', str(own))
    overlay = AttachedOverlay(player, Surface())
    player.attached_overlay = overlay
    overlay.attach()
    assert 'hidden: attaching' in own.read_text(encoding='utf-8')
    overlay.detach(False)
    monkeypatch.delenv('LUXACRIS_OVERLAY_LOG')
    assert os.path.normcase(attached.trace_path()) == os.path.normcase(str(users))
    assert player_log.folder() == users.parent


def test_the_overlay_log_is_scrubbed_and_rotated_like_the_players_logs(monkeypatch, tmp_path):
    """Three files of MAX_BYTES at most (player_log.write_line), each line timed and scrubbed, and a
    folder that cannot be written never raises."""
    from luxacris import player_log
    monkeypatch.setattr(player_log, 'MAX_BYTES', 300)
    monkeypatch.setenv('USERPROFILE', r'C:\Users\Somebody')
    path = tmp_path / 'Logs' / 'overlay.log'
    for n in range(40):
        player_log.write_line(path, f'shown (0, 0, 1920, 1080) {n} https://www.youtube.com/watch?v=Xy0_aB1-cD2&t=1 '
                                    r'C:\Users\Somebody\x')
    player_log.close()
    assert sorted(p.name for p in path.parent.iterdir()) == ['overlay.log', 'overlay.log.1', 'overlay.log.2']
    assert all(p.stat().st_size <= 400 for p in path.parent.iterdir())
    last = path.read_text(encoding='utf-8').splitlines()[-1]
    assert last.endswith(r'39 <youtube Xy0_aB1-cD2> %USERPROFILE%\x') and 'Somebody' not in last
    assert re.match(r'\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} \[\d+\] shown', last)
    blocked = tmp_path / 'file'
    blocked.write_text('')
    player_log.write_line(blocked / 'overlay.log', 'hidden')      # its folder is a file: skipped
    player_log.close()


def test_a_failed_attach_leaves_the_detached_window_whole(player):
    """Windows refuses the attached style: the error goes up, and the window is as before, hidden
    as the native one is (so Detached window shows it again)."""
    surface = Surface()

    def refuse(hwnd):
        surface.hidden = True       # enter's own leave() hides the window natively
        raise OSError('SetLayeredWindowAttributes failed')
    surface.enter = refuse
    overlay = AttachedOverlay(player, surface)
    player.attached_overlay = overlay
    original = player.minimumSize()
    with pytest.raises(OSError):
        overlay.attach()
    assert overlay.mode == 'detached' and not player.isVisible() and player.minimumSize() == original
    assert not player.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)


def test_always_on_top_is_the_windows_own_never_the_pages(player, keep_window_calls_contained):
    """Always on top keeps the player above the others in its own window only: attached, its surface takes the
    browser's place among the windows (a topmost one would cover every window), so it is off before the page's
    styles are taken, and stays off through a window state change; back in its own window it is on again, also
    after an attach Windows refused. With Always on top off, the page and back leave it alone."""
    calls = keep_window_calls_contained
    surface = Surface()
    overlay = AttachedOverlay(player, surface)
    player.attached_overlay = overlay
    hwnd = int(player.winId())
    player.set_on_top(True)
    entered = []
    surface.enter = lambda h: entered.append(calls.named('topmost')[-1]) or (1, 2)
    overlay.attach()
    assert entered == [('topmost', hwnd, False)]
    QApplication.sendEvent(player, QEvent(QEvent.Type.WindowStateChange))
    assert calls.named('topmost')[-1] == ('topmost', hwnd, False)
    player.set_on_top(True)          # chosen again while in the page: kept, and the surface stays among the others
    assert player.on_top and calls.named('topmost')[-1] == ('topmost', hwnd, False)
    overlay.detach(False)
    assert calls.named('topmost')[-1] == ('topmost', hwnd, True)

    def refuse(h):
        raise OSError('SetLayeredWindowAttributes failed')
    surface.enter = refuse
    with pytest.raises(OSError):
        overlay.attach()
    assert overlay.mode == 'detached' and calls.named('topmost')[-1] == ('topmost', hwnd, True)
    player.set_on_top(False)
    calls.calls.clear()
    surface.enter = lambda h: (1, 2)
    overlay.attach()
    overlay.detach(False)
    assert calls.named('topmost') == []


def test_tracking_timer_and_banner_only_while_attached(player):
    surface = Surface()
    overlay = AttachedOverlay(player, surface); player.attached_overlay = overlay
    assert not overlay.timer.isActive()  # no 30 Hz wakeups for a detached player
    player.error_banner.show()
    overlay.attach(); player.loaded = True
    assert overlay.timer.isActive() and player.error_banner.isHidden()
    player._error('mpv: property unavailable')  # e.g. a failed set_property
    overlay.update(frame())
    assert overlay.visible and player.error_banner.isHidden()
    # Activation/minimize hooks: a minimize hides before the next poll.
    surface.changed(0x0016)
    assert not overlay.visible and surface.hidden
    surface.changed(0x0003)
    assert overlay.visible
    overlay.detach(False)
    assert not overlay.timer.isActive()


def test_ambiguous_renderer_recovers_instead_of_guessing(player):
    clock = [0]; surface = Surface(); surface.found = (7, None)
    overlay = AttachedOverlay(player, surface, lambda: clock[0]); player.attached_overlay = overlay
    overlay.attach(); player.loaded = True; player.paused = True
    overlay.update(frame())
    for i in range(1,5):
        clock[0]=i; overlay.update(frame())
    assert 'Could not align' in overlay.error
    assert overlay.recovery_paused is True and not overlay.visible


@pytest.mark.integration
def test_real_overlay_keeps_mpv_hwnd_and_restores_window(tmp_path):
    from test_player import make_clip, wait_until
    from luxacris.attached_overlay import WindowsSurface
    app = QApplication.instance() or QApplication([])
    clip = tmp_path/'overlay.y4m'; make_clip(clip)
    player = PlayerWindow(str(clip), QSettings(str(tmp_path/'gpu.ini'), QSettings.Format.IniFormat))
    surface = WindowsSurface()
    browser = QWidget(); browser.resize(1000, 700); background_window(browser); browser.show()
    # Native placement and clipping use real Win32; discovery is exercised
    # separately against live browsers, never faked as a live-browser test.
    origin = (100, 100) if FOREGROUND else (-10000, -10000)
    surface.viewport = lambda _: (int(browser.winId()), (*origin,1000,700))
    overlay = AttachedOverlay(player, surface); player.attached_overlay = overlay
    player.show()
    errors=[]; player.backend.error.connect(errors.append)
    try:
        wait_until(app, lambda: player.loaded)
        player.backend.set('pause', True)
        wait_until(app, lambda: player.paused)
        native_video = int(player.video.winId())
        original = player.geometry()
        overlay.attach()
        value = frame(); value.update(dpr=1,rect=dict(x=20,y=30,width=800,height=450))
        overlay.update(value)
        for _ in range(10): app.processEvents()
        assert overlay.visible and surface.u.IsWindowVisible(overlay.hwnd)
        assert not surface.u.GetWindowLongPtrW(overlay.hwnd, -20) & 0x8
        assert int(player.video.winId()) == native_video
        assert player.backend.connected and not errors, errors
        assert surface.u.GetWindowLongPtrW(overlay.hwnd,-20) & 0x80020 == 0x80020
        # Another normal application window must cover the video, while the
        # video remains immediately above its own browser window underneath.
        cover = QWidget(); cover.resize(400, 400); background_window(cover); cover.show()
        surface.u.SetWindowPos(int(cover.winId()), None, 0, 0, 0, 0, 0x13)  # HWND_TOP, no move/size/activation
        try:
            for _ in range(10): app.processEvents()
            overlay.refresh()
            assert surface.u.GetWindow(int(browser.winId()), 3) == overlay.hwnd
            above = surface.u.GetWindow(overlay.hwnd, 3)
            seen = set()
            while above and above not in seen:
                seen.add(above); above = surface.u.GetWindow(above, 3)
            assert int(cover.winId()) in seen
            assert overlay.visible and not surface.u.GetWindowLongPtrW(overlay.hwnd, -20) & 0x8
        finally:
            cover.close()
        overlay.detach()
        for _ in range(10): app.processEvents()
        assert player.isVisible() and surface.u.IsWindowVisible(int(player.winId()))
        assert int(player.video.winId()) == native_video
        if FOREGROUND:
            assert player.geometry() == original
        else:
            # The fixture deliberately replaces desktop placement on every
            # show, because Qt clamps restored offscreen geometry to a monitor.
            assert player.size() == original.size()
            assert not any(player.frameGeometry().intersects(screen.geometry()) for screen in app.screens())
        assert not surface.u.GetWindowLongPtrW(int(player.winId()),-20) & 0x80020
        # Returning to YouTube hides Qt; the next connection must restore all
        # native children without replacing the HWND mpv renders into.
        overlay.attach(); overlay.update(value); overlay.detach(False)
        assert not player.isVisible()
        for _ in range(10): app.processEvents()
        # Qt's hidden flag is insufficient: restoring a saved Win32 style must
        # not resurrect WS_VISIBLE after Qt already hid the window.
        assert not surface.u.IsWindowVisible(int(player.winId()))
        overlay.attach(); overlay.update(value)
        for _ in range(10): app.processEvents()
        assert int(player.video.winId()) == native_video
        assert surface.u.IsWindowVisible(native_video)
        assert overlay.visible
        # Repeat return/reconnect cycles: a hidden normal window must never
        # survive a release, and reattaching must retain the mpv video child.
        for _ in range(3):
            overlay.detach(False)
            for _ in range(10): app.processEvents()
            assert not player.isVisible()
            assert not surface.u.IsWindowVisible(int(player.winId()))
            assert not surface.u.GetWindowLongPtrW(int(player.winId()), -20) & 0x8  # WS_EX_TOPMOST
            overlay.attach(); overlay.update(value)
            for _ in range(10): app.processEvents()
            assert surface.u.IsWindowVisible(native_video)
            assert int(player.video.winId()) == native_video
        overlay.close()
        for _ in range(10): app.processEvents()
        assert not surface.u.IsWindowVisible(int(player.winId()))
    finally:
        overlay.close(); player.close(); browser.close()
