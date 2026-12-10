# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A lost GPU device or an mpv crash restarts mpv visibly and resumes what played
(measured). Fake mpv output, fake exits and a harmless stand-in
process only: these tests never touch a GPU, let alone cause a device loss."""
import os
from pathlib import Path
import sys
import time

import pytest

URL = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
OTHER = 'https://www.youtube.com/watch?v=Ab3_dE5-gH7'
LOST = b'[vo/gpu-next/libplacebo] vkQueueSubmit2(...): VK_ERROR_DEVICE_LOST\n[vo/gpu-next/libplacebo] Device lost!\n'


@pytest.fixture
def player(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    from luxacris.browser_bridge import BrowserBridge

    app = QApplication.instance() or QApplication([])
    sent, restarts = [], []
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    def restart(self, start=None):            # what the real one leaves (tested below with a process)
        restarts.append(start)
        self.failed = self.closing = self._lost = False
        self.generation += 1                  # a new process
    monkeypatch.setattr(MpvBackend, 'restart', restart)
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: getattr(self, 'fake_connected', False)))
    monkeypatch.setattr(MpvBackend, '_send', lambda self, args, extra=None: sent.append(args) or len(sent))
    monkeypatch.setattr(PlayerWindow, 'RESTART_DELAY_MS', 0)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'recovery.ini'), QSettings.Format.IniFormat))
    window.browser_bridge = BrowserBridge(window, name=f'luxacris-unit-{os.getpid()}-{id(window)}')
    window.backend.fake_connected = True
    window.url.setText(URL)
    window.source, window.loaded, window.position, window.duration = URL, True, 754.2, 3600.0
    window.browser_bridge.page_video = 'aqz-KE-bpKQ'  # as a page's hand-over of it, whose open records it
    window.sent, window.restarts, window.app = sent, restarts, app
    yield window
    window.close()
    app.processEvents()


def loadfiles(sent):
    return [args for args in sent if args[0] == 'loadfile']


def reconnect(w):
    """The new mpv has connected."""
    w.backend.fake_connected = True
    w.sent.clear()
    w.backend.ready.emit()


@pytest.mark.parametrize('paused', [False, True], ids=['already-playing', 'already-paused'])
def test_repeated_pause_choice_follows_the_next_renderer_change(player, paused):
    w, bridge = player, player.browser_bridge
    w.backend.event.emit({'event': 'property-change', 'name': 'pause', 'data': paused})
    start = len(w.sent)
    reply = bridge.handle({'action': 'pause', 'video': 'aqz-KE-bpKQ', 'value': paused})
    assert reply['paused'] is paused
    request = w.sent.index(('set_property', 'pause', paused), start) + 1
    # mpv acknowledges the command. An unchanged property has no change event.
    w.backend.event.emit({'request_id': request, 'error': 'success'})
    if not paused:   # mpv pauses on the last frame with keep-open
        w.backend.event.emit({'event': 'property-change', 'name': 'eof-reached', 'data': True})
    w.backend.event.emit({'event': 'property-change', 'name': 'pause', 'data': not paused})
    status = bridge.state()
    w.backend._lines('stderr', LOST)
    assert (status['paused'], w._resume['paused']) == (not paused, not paused)


def test_device_loss_restarts_mpv_says_so_and_resumes_where_it_was(player):
    w, bridge = player, player.browser_bridge
    w.paused = True
    w.compare.setChecked(True)
    w.subtitle_preference = {'lang': 'en'}
    w._cost_request = 41                      # a stats query the dying mpv will never answer
    w.backend._lines('stderr', LOST)
    notice = bridge.state()['notice']
    assert notice['id'] == 1 and notice['text'].startswith('The display driver reset at ')
    assert 'is resuming at 12:34' in notice['text'] and 'frames in between are not shown' in notice['text']
    assert bridge.state()['loading'] and bridge.state()['error'] == ''   # the page waits; no handoff back
    assert 'restarting the video renderer' in w.status.text()
    assert 'The display driver reset' in w.backend.last_log
    w.app.processEvents()
    assert len(w.restarts) == 1 and w.restarts[0] == w._start_backend   # the owner rebuilds the arguments
    # The new mpv connects: the same video at the same place, paused, with Compare and the
    # subtitle choice restored.
    reconnect(w)
    (load,) = loadfiles(w.sent)
    assert load[1] == URL and load[4]['start'] == '754.2' and load[4]['pause'] == 'yes'
    assert w.restore_subtitle and w.compare.isChecked() and w.status.text() == notice['text']
    assert w._cost_request is None and not w.restart_pending
    w._event({'event': 'file-loaded'})
    assert ['show-text', notice['text'], 8000] in [list(args) for args in w.sent]
    assert w.status.text() == notice['text']
    log = w.journal.logger.handlers[0].baseFilename
    text = open(log, encoding='utf-8').read()
    assert 'Device lost!' in text and 'The display driver reset' in text and 'watch?v=' not in text


def test_a_loss_read_with_the_exit_is_one_restart_not_two(player):
    """mpv prints "Device lost!" and exits: the line is read in finished(), which then reports
    the exit too. Both are the same restart (a second trigger is not a "second loss")."""
    from PySide6.QtCore import QProcess
    w, bridge = player, player.browser_bridge
    w.backend.was_ready = True
    w.backend.process.readAllStandardError = lambda: LOST
    w.backend._finished(1, QProcess.ExitStatus.NormalExit)
    assert not w.backend.failed and bridge.state()['error'] == ''
    assert bridge.state()['notice']['id'] == 1 and w.restart_pending
    w.app.processEvents()
    assert len(w.restarts) == 1


def test_a_second_loss_soon_after_stops_and_returns_playback_to_the_browser(player, monkeypatch):
    import luxacris.app as A
    w, bridge = player, player.browser_bridge
    now = [5000.0]
    monkeypatch.setattr(A.time, 'monotonic', lambda: now[0])
    w.backend._lines('stderr', LOST)
    w.app.processEvents()
    reconnect(w)
    w._event({'event': 'file-loaded'})
    now[0] += 20
    w.backend._lost = False                       # a new mpv process
    w.backend._lines('stderr', LOST)
    w.app.processEvents()
    assert len(w.restarts) == 1
    error = bridge.state()['error']
    assert error.startswith('Playback stopped: the display driver reset again, 20 s after the last restart')
    assert error.endswith('10 minutes after the last restart starts the video renderer again.')     # no raw detail
    assert w.backend.failed and not w.restart_pending
    # Turning the switch on too soon says how long is left; 10 minutes after the restart it
    # starts the renderer again and plays the video there.
    open_other = {'action': 'open', 'url': OTHER, 'position': 7, 'paused': False, 'mode': 'detached'}
    with pytest.raises(ValueError, match=r'starts again for a video played in 10 min'):
        bridge.handle(open_other)
    assert len(w.restarts) == 1
    now[0] += w.RESTART_WINDOW_S
    w.backend.fake_connected = False
    bridge.handle(open_other)
    assert len(w.restarts) == 2 and w.restart_pending
    reconnect(w)
    (load,) = loadfiles(w.sent)
    assert load[1] == OTHER and float(load[4]['start']) == 7


def test_a_loss_in_the_new_mpv_before_it_connects_is_a_second_loss(player):
    """The reset is still going on when the delay ends (or a second one follows): the new mpv
    loses its device before it connects. That is not the restart's own trigger seen again: it
    stops with the reason instead of resuming into a renderer without a device."""
    w, bridge = player, player.browser_bridge
    w.backend._lines('stderr', LOST)
    assert w._mpv_stopped('mpv stopped unexpectedly (exit code 1)')   # the old one's exit: same restart
    w.app.processEvents()
    assert len(w.restarts) == 1 and w.restart_pending
    w.backend.fake_connected = False              # the new process has not connected yet
    w.backend._lines('stderr', LOST)
    error = bridge.state()['error']
    assert error.startswith('Playback stopped: the display driver reset again, ')
    assert w.backend.failed and not w.restart_pending and w._resume is None
    w.app.processEvents()
    assert len(w.restarts) == 1


def test_the_stop_after_two_crashes_says_crashes_not_driver_resets(player):
    from PySide6.QtCore import QProcess
    w, bridge = player, player.browser_bridge
    w.backend.was_ready = True
    w.backend._finished(-1073741819, QProcess.ExitStatus.CrashExit)
    w.app.processEvents()
    reconnect(w)
    w.backend.was_ready = True
    w.backend._finished(-1073741819, QProcess.ExitStatus.CrashExit)
    assert bridge.state()['error'].startswith('Playback stopped: the mpv renderer stopped unexpectedly again')
    assert 'GPU' not in bridge.state()['error']       # a crash of mpv says nothing about the GPU
    with pytest.raises(ValueError) as stopped:
        bridge.handle({'action': 'open', 'url': OTHER, 'position': 0, 'paused': False, 'mode': 'detached'})
    assert str(stopped.value).startswith('The video renderer is stopped: the mpv renderer stopped unexpectedly '
                                         'again soon after a restart. It starts again for a video played in 10 min')
    assert 'display driver' not in str(stopped.value) and 'GPU' not in str(stopped.value)


def test_a_loss_ten_minutes_after_the_last_restart_restarts_again(player, monkeypatch):
    import luxacris.app as A
    w = player
    now = [5000.0]
    monkeypatch.setattr(A.time, 'monotonic', lambda: now[0])
    w.backend._lines('stderr', LOST)
    w.app.processEvents()
    reconnect(w)
    w._event({'event': 'file-loaded'})
    now[0] += w.RESTART_WINDOW_S + 1
    w.backend._lost = False
    w.backend._lines('stderr', LOST)
    w.app.processEvents()
    assert len(w.restarts) == 2 and not w.backend.failed and w.browser_bridge.state()['notice']['id'] == 2


def test_an_mpv_crash_restarts_it_but_a_failed_start_still_reports(player):
    from PySide6.QtCore import QProcess
    w, bridge = player, player.browser_bridge
    w.backend.was_ready = True
    w.backend._finished(-1073741819, QProcess.ExitStatus.CrashExit)
    assert not w.backend.failed and bridge.state()['error'] == ''
    assert bridge.state()['notice']['text'].startswith('The mpv renderer stopped unexpectedly at ')
    w.app.processEvents()
    assert len(w.restarts) == 1
    reconnect(w)
    # A process that never connected is a failed start: no restart loop, the error as before.
    w.backend.was_ready = False
    w.backend._finished(1, QProcess.ExitStatus.NormalExit)
    assert w.backend.failed and bridge.state()['error'].startswith('The video renderer stopped (exit code 1)')
    assert len(w.restarts) == 1


def test_a_browser_open_during_the_restart_delay_plays_in_the_new_mpv(player):
    """The old, device-less mpv is still connected during the delay: an open must wait for the
    new mpv, and the new mpv plays the new video at its position, not the old one."""
    w, bridge = player, player.browser_bridge
    w.backend._lines('stderr', LOST)
    bridge.handle({'action': 'open', 'url': OTHER, 'position': 42, 'paused': False, 'mode': 'detached'})
    assert loadfiles(w.sent) == [] and bridge.state()['loading'] and bridge.state()['video'] == 'Ab3_dE5-gH7'
    assert 'is resuming' not in bridge.state()['notice']['text']    # nothing says the old video resumes
    w.app.processEvents()
    assert len(w.restarts) == 1
    reconnect(w)
    (load,) = loadfiles(w.sent)
    assert load[1] == OTHER and float(load[4]['start']) == 42


def test_the_log_of_a_browser_open_names_no_video(player):
    """The handoff log records the playback location, time and pause state."""
    w, bridge = player, player.browser_bridge
    # An earlier ordinary open may legitimately have named the same video.
    with open(w.journal.logger.handlers[0].baseFilename, 'a+', encoding='utf-8') as log:
        log.seek(0, os.SEEK_END)
        bridge.handle({'action': 'open', 'url': OTHER, 'position': 42, 'paused': False, 'mode': 'detached'})
        bridge.handle({'action': 'release', 'video': bridge.state()['video']})
        text = log.read()
    assert 'browser open at 42.0 s, detached, playing' in text and 'browser release at ' in text
    assert 'Ab3_dE5-gH7' not in text


def test_a_file_opened_during_the_restart_delay_plays_in_the_new_mpv(player):
    w = player
    w.backend._lines('stderr', LOST)
    w.url.setText(OTHER)
    w.open_source()
    assert loadfiles(w.sent) == []
    w.app.processEvents()
    reconnect(w)
    (load,) = loadfiles(w.sent)
    assert load[1] == OTHER
    w._event({'event': 'file-loaded'})
    assert not [args for args in w.sent if args[0] == 'show-text']   # no "resumed" note on another file


def test_the_browser_taking_playback_back_cancels_the_resume_and_a_later_loss_does_not_reload(player):
    w, bridge = player, player.browser_bridge
    w.backend._lines('stderr', LOST)
    w.app.processEvents()
    w.backend.fake_connected = False
    bridge.handle({'action': 'release', 'video': 'aqz-KE-bpKQ'})
    reconnect(w)
    assert loadfiles(w.sent) == []
    w._event({'event': 'file-loaded'})
    assert not [args for args in w.sent if args[0] == 'show-text']
    # Released, then a loss while hidden (10 min later): mpv restarts, but the released video
    # is not loaded again.
    w._restarts.clear()
    w.loaded = True
    w.backend._lost = False
    w.backend._lines('stderr', LOST)
    w.app.processEvents()
    reconnect(w)
    assert loadfiles(w.sent) == [] and not w.loading


def test_a_pending_restart_does_not_fire_after_the_window_closes(player):
    w = player
    w.backend._lines('stderr', LOST)
    w.close()
    w.app.processEvents()
    assert w.restarts == []


def test_only_renderer_output_counts_as_a_device_loss(player):
    from luxacris.backend import device_lost
    w = player
    w.backend.note('The display driver reset; device lost')   # the player's own words
    w.backend._lines('stderr', b'[vo/gpu-next] Failed rendering frame!\n[cplayer] Playing: Device Lost (2019).mkv\n'
                               b'[ytdl_hook] title: device lost compilation\n'
                               b'[vo/gpu/d3d11] Direct3D device lost! Resetting.\n')
    assert w.renderer_notice is None and w.restarts == []
    assert device_lost('[vo/gpu-next/libplacebo] Device lost!')
    assert device_lost('[vo/gpu-next/d3d11] DXGI_ERROR_DEVICE_REMOVED')
    assert not device_lost('Device lost!') and not device_lost('[cplayer] device lost')
    w.backend.closing = True                  # quitting: a loss while closing is not restarted
    w.backend._lines('stderr', LOST)
    assert w.renderer_notice is None


@pytest.fixture
def backend(monkeypatch):
    """A real MpvBackend whose process is a harmless sleeping Python (no window, no GPU)."""
    from PySide6.QtWidgets import QApplication
    from luxacris.backend import MpvBackend
    app = QApplication.instance() or QApplication([])
    b = MpvBackend()
    b.app = app
    yield b
    b.cancel_restart()
    if b.process.state() != b.process.ProcessState.NotRunning:
        b.process.kill()
        b.process.waitForFinished(3000)


def sleeper(b):
    pythonw = Path(sys.executable).with_name('pythonw.exe')
    b.process.start(str(pythonw if pythonw.exists() else sys.executable), ['-c', 'import time; time.sleep(60)'])
    assert b.process.waitForStarted(5000)


def spin(app, condition, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        app.processEvents()
        time.sleep(0.01)
    return condition()


def test_backend_restart_kills_the_old_process_without_reporting_it_and_starts_afresh(backend):
    b = backend
    started, stopped, errors, recovered = [], [], [], []
    b.stopped.connect(lambda: stopped.append(1))
    b.error.connect(errors.append)
    b.recover = lambda reason: recovered.append(reason) or True
    sleeper(b)
    b.was_ready, b.failed, b.last_log, b.attempts = True, True, 'old log', 7
    b.restart(lambda: started.append(1))
    assert started == [] and b._restarting          # never blocks: waits for finished()
    assert spin(b.app, lambda: started)
    assert started == [1] and not b._restarting
    assert stopped == [] and errors == [] and recovered == []   # the old exit is not reported
    assert (b.was_ready, b.failed, b.last_log, b.attempts) == (False, False, '', 0)
    # Not running: the new process starts at once.
    b.restart(lambda: started.append(2))
    assert started == [1, 2]


def test_backend_restart_gives_up_on_a_process_that_does_not_exit(backend, monkeypatch):
    b = backend
    started, errors = [], []
    b.error.connect(errors.append)
    sleeper(b)
    # Only this patch ends with the block (conftest's autouse patches stay): the fixture's
    # teardown then kills the sleeper for real.
    with monkeypatch.context() as patch:
        patch.setattr(b.process, 'kill', lambda: None)    # stuck in the driver
        b.RESTART_EXIT_S = 0.2
        b.restart(lambda: started.append(1))
        assert spin(b.app, lambda: errors, 3)
        assert started == [] and b.failed and 'did not exit' in errors[0]


def test_two_windows_writing_one_log_lose_no_lines_at_its_size_limit(tmp_path, monkeypatch):
    """Two windows of one player share its log file; Windows refuses to rename it while the other has
    it open. The writer keeps appending (and tries again later) instead of losing every line."""
    import logging
    from luxacris import player_log
    monkeypatch.setattr(player_log, 'MAX_BYTES', 4000)
    path = tmp_path / 'youtube.log'
    first, second = player_log._handler(path), player_log._handler(path)
    try:
        def line(handler, text):
            handler.handle(logging.makeLogRecord({'msg': text, 'levelno': logging.INFO, 'levelname': 'INFO'}))
        line(second, 'the other window')            # it holds the file open from now on
        for n in range(200):
            line(first, f'line {n:03d} ' + 'x' * 40)
        first.flush()
        second.flush()
        text = ''.join(p.read_text(encoding='utf-8') for p in tmp_path.glob('youtube.log*'))
        assert all(f'line {n:03d} ' in text for n in range(200))
    finally:
        first.close()
        second.close()


def test_player_log_scrubs_addresses_and_the_profile_and_rotates(tmp_path, monkeypatch):
    from luxacris import player_log
    monkeypatch.setenv('LUXACRIS_LOG_DIR', str(tmp_path))
    monkeypatch.setenv('USERPROFILE', r'C:\Users\Someone')
    line = player_log.scrub(r'open https://www.youtube.com/watch?v=aqz-KE-bpKQ&list=PLx from C:\Users\Someone\Videos '
                            'via https://rr3---sn.googlevideo.com/videoplayback?sig=abc')
    assert line == r'open <youtube aqz-KE-bpKQ> from %USERPROFILE%\Videos via <url>'
    assert player_log.scrub('sub-add C:/Users/Someone/Videos/a.srt') == 'sub-add %USERPROFILE%/Videos/a.srt'
    assert player_log.scrub('c:/users/someone') == '%USERPROFILE%'
    assert player_log.scrub('C:/Users/Someone2/a.srt') == 'C:/Users/Someone2/a.srt'
    # An address right after a number, a dot or a word: from its scheme's first letter, its query gone.
    assert player_log.scrub('HTTP error 403.https://example.com/a?token=SECRET') == 'HTTP error 403.<url>'
    assert player_log.scrub('loading 2https://example.com/a?token=SECRET') == 'loading 2<url>'
    assert player_log.scrub('Opening.https://host/x?sig=SECRET') == '<url>'
    assert player_log.scrub('redirect-https://example.com/a?token=SECRET') == '<url>'
    assert player_log.scrub('url=https://example.com/a?token=SECRET') == 'url=<url>'
    assert player_log.scrub('[ffmpeg] tls: ytdl://https://www.youtube.com/watch?v=aqz-KE-bpKQ') == '[ffmpeg] tls: <url>'
    # A search's query is what was looked for: to the line's end, or to its closing quote.
    assert player_log.scrub('[cplayer] Playing: ytdl://ytsearch:our wedding') == '[cplayer] Playing: <search>'
    assert player_log.scrub('Opening "ytdl://ytsearch5:Lucy\'s party" failed\nnext') == 'Opening "<search>" failed\nnext'
    assert player_log.scrub('[cplayer] search: no results') == '[cplayer] search: no results'
    # yt-dlp's search extractor gives the query as its ID.
    assert (player_log.scrub('[ytdl_hook] ERROR: [youtube:search] our wedding: no results')
            == '[ytdl_hook] ERROR: [youtube:search] <search>: no results')
    assert player_log.scrub('[youtube:search] Extracting URL: x') == '[youtube:search] Extracting URL: x'
    assert (player_log.scrub('[youtube:search] our wedding 10:30: no results')
            == '[youtube:search] <search>: no results')
    assert player_log.scrub('ERROR: [youtube:search] a:b: x') == 'ERROR: [youtube:search] <search>: x'
    monkeypatch.setattr(player_log, 'MAX_BYTES', 2000)
    log = player_log.get('rotation')
    for i in range(200):
        log.info(f'line {i:04d} ' + 'x' * 60)
    player_log.close()
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ['rotation.log', 'rotation.log.1', 'rotation.log.2']
    assert all(p.stat().st_size <= 2100 for p in tmp_path.iterdir())


@pytest.mark.parametrize('reload', ['quality', 'renderer'])
@pytest.mark.parametrize('history', ['page', 'off'])
def test_youtube_position_tracking_follows_a_reload(player, reload, history):
    from test_browser import elapsed, loaded_youtube
    w = player
    video = 'aqz-KE-bpKQ'
    library = w.youtube_resume.library
    library.record_youtube(video, 293, 3600)
    w.browser_bridge.handle({'action': 'open', 'url': URL, 'history': history, 'position': 60})
    loaded_youtube(w, video)
    elapsed(w, 104)
    if reload == 'renderer':
        w.backend._lines('stderr', LOST)
        w.app.processEvents()
        reconnect(w)
    else:
        w._quality_changed()
    assert float(loadfiles(w.sent)[-1][-1]['start']) == 104
    loaded_youtube(w, video)
    elapsed(w, 196)
    w.close()
    assert library.youtube_position(video) == (293 if history == 'off' else 196)


@pytest.mark.parametrize('reload', ['quality', 'renderer'])
@pytest.mark.parametrize('forget', ['clear', 'finished elsewhere'])
def test_paused_reload_cannot_restore_a_forgotten_stop(player, reload, forget):
    from test_browser import elapsed, loaded_youtube
    w = player
    video = 'aqz-KE-bpKQ'
    library = w.youtube_resume.library
    w.browser_bridge.handle({'action': 'open', 'url': URL, 'history': 'auto'})
    loaded_youtube(w, video)
    elapsed(w, 104)
    w._event({'event': 'property-change', 'name': 'pause', 'data': True})
    other = type(library)(library.path)
    if forget == 'clear':
        other.clear()
    else:
        other.record_youtube(video, 293, 600)
        other.record_youtube(video, 598, 600)
    if reload == 'renderer':
        w.backend._lines('stderr', LOST)
        w.app.processEvents()
        reconnect(w)
    else:
        w._quality_changed()
    loaded_youtube(w, video)
    elapsed(w, 104.01)  # mpv reports the loaded frame, even when it stays paused
    w.close()
    assert library.youtube_position(video) == 0


@pytest.mark.parametrize('last', ['page', 'window'])
def test_latest_queued_open_owns_playback_and_position(player, last):
    from test_browser import elapsed, loaded_youtube
    w = player
    library = w.youtube_resume.library
    w.backend._lines('stderr', LOST)
    def page_open():
        w.browser_bridge.handle({'action': 'open', 'url': OTHER, 'position': 71, 'history': 'page'})
    def window_open():
        w.url.setText(URL + '&t=64')
        w.open_source()
    if last == 'page':
        window_open()
        page_open()
        source, video, seconds = OTHER, 'Ab3_dE5-gH7', 71
    else:
        page_open()
        window_open()
        source, video, seconds = URL + '&t=64', 'aqz-KE-bpKQ', 64
    w.app.processEvents()
    reconnect(w)
    load, = loadfiles(w.sent)
    assert load[1] == source and float(load[-1]['start']) == seconds
    loaded_youtube(w, video)
    elapsed(w, 151)
    w.close()
    assert library.youtube_position(video) == 151
    assert not library.youtube_position('Ab3_dE5-gH7' if last == 'window' else 'aqz-KE-bpKQ')
