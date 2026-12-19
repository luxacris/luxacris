# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The viewer's seeks and frame steps in the real player (design 11.26, PlayerWindow.seek_toward). A held key seeks to
key frames while it is held and lands with at most one seek after its release; ten quick presses and the page's
seek-bar drag land with at most one seek after the last input; frame steps run in the order pressed, each to its own
frame; a seek waits for the one before it to end at its own restart, also as the file loads; a step mpv would take and
not run (no video, a cover picture, the end) holds nothing; a stream mpv seeks only within its cache is sent no seek or
back step past it, and a seek to its end where its cache holds the end. Each test reads mpv's events to the end of the
viewer's seeks, then that nothing moves after; the order of what the owner hears and sends is read from one log, not
from times. Run with LUXACRIS_INTEGRATION=1 on Windows (off-screen, muted: the conftest).

The film makes an exact seek slow: 1080p H.264 with a key frame every 30 s, so an exact seek decodes up to 720 frames.
The player has its playback session and warm-up, as main() makes them (enable_rca_warmup); seeks are timed once the
warm-up is idle."""
from pathlib import Path
import time

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

import kept_clips
import stream_server
from test_local_integration import Player, app  # noqa: F401
from test_quality_tiers_mpv import ffmpeg

pytestmark = [pytest.mark.integration, pytest.mark.serial]     # seek times are measured

K, M = Qt.Key, Qt.KeyboardModifier
GOP_S = 30          # the film's key frames: every 30 s
FPS = 24
EXACT = 0.01        # mpv's clock at an exact seek's target: its frame's time, under a quarter of a frame away
FILM = ['-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', f'testsrc2=size=1920x1080:rate={FPS},format=yuv420p',
        '-t', '300', '-c:v', 'libx264', '-preset', 'ultrafast', '-b:v', '2M', '-g', str(FPS * GOP_S),
        '-keyint_min', str(FPS * GOP_S), '-sc_threshold', '0', kept_clips.OUTPUT]
SETTLE_S = 30       # the longest the viewer's seeks may take to end, far beyond any measured here
TONE = ['-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=120']
MUSIC = {'no video': ('tone.m4a', [*TONE, '-c:a', 'aac', kept_clips.OUTPUT]),
         'a cover picture': ('tone-cover.m4a', [*TONE, '-f', 'lavfi', '-i', 'color=c=red:s=320x320:d=0.04',
                                                '-map', '0:a', '-map', '1:v', '-c:a', 'aac', '-c:v', 'mjpeg',
                                                '-disposition:v:0', 'attached_pic', kept_clips.OUTPUT])}


@pytest.fixture(scope='module')
def film():
    tool = ffmpeg()
    if tool is None:
        pytest.skip('no FFmpeg to make the film')
    return kept_clips.encoded('slow-seek.mkv', tool, FILM)


class Seeking:
    """The player paused on the film; what the seeks' owner hears and sends, in that order (`log`): mpv's seek events
    and playback-restarts ((kind, None)), every command sent (('sent', its arguments))."""

    def __init__(self, app, folder, source, stream=False):
        self.player = player = Player(app, folder)
        self.window = window = player.window
        window.enable_rca_warmup(delay_ms=0)
        self.log = []
        heard = window._seek_event

        def hearing(message):       # as the seeks' owner hears it, before it sends what follows
            if message.get('event') in ('seek', 'playback-restart'):
                self.log.append((message['event'], None))
            heard(message)
        window._seek_event = hearing
        command = window.backend.command

        def logged(*args):
            self.log.append(('sent', args))
            return command(*args)
        window.backend.command = logged
        if stream:
            assert window.open_stream(source)
        else:
            window.open_path(source)
        player.loaded(timeout=60)
        player.wait(lambda: not (window.rca_warmup.busy or window.rca_warmup.queue), 300)
        if not stream:
            window.backend.set('pause', True)
            player.wait(lambda: window.paused)

    def exact_seek(self, seconds):
        """One exact seek to `seconds`, run to its end."""
        self.window.seek_to(seconds)
        self.settled()
        assert self.clock() == pytest.approx(seconds, abs=EXACT)

    def clock(self):
        return self.player.query('time-pos')

    def mark(self):
        """Where the log is now: what comes after it came later."""
        return len(self.log)

    def sent(self, since, name):
        return [args for kind, args in self.log[since:] if kind == 'sent' and args[0] == name]

    def seeks_since(self, since, kind=None):
        return [args for args in self.sent(since, 'seek') if kind is None or args[2] == kind]

    def settled(self):
        """The viewer's seeks and steps have all ended (mpv's events read to the end)."""
        self.player.wait(lambda: not self.window.seek_pending(), SETTLE_S)

    def stands_at(self, target, since):
        """The viewer's seeks ended with mpv's clock at `target`, at most one seek sent after `since` (the last
        input), and nothing moves a second later."""
        self.settled()
        at = self.clock()
        after = self.seeks_since(since)
        assert at == pytest.approx(target, abs=EXACT) and len(after) <= 1, (at, target, after)
        settled = self.mark()
        self.pump(1.0)
        assert self.clock() == at and ('playback-restart', None) not in self.log[settled:]
        assert not self.seeks_since(settled)

    def pump(self, seconds):
        end = time.perf_counter() + seconds
        self.player.wait(lambda: time.perf_counter() >= end, max(0.0, seconds) + 5)

    def key(self, key, repeat=False, release=False):
        """A key as Qt on Windows delivers it to the player (its eventFilter): a press; a held key's repeat, a release
        and a press both marked as repeats; the release."""
        if repeat:
            QApplication.sendEvent(self.window, QKeyEvent(QEvent.Type.KeyRelease, key, M.NoModifier, '', True))
        kind = QEvent.Type.KeyRelease if release else QEvent.Type.KeyPress
        QApplication.sendEvent(self.window, QKeyEvent(kind, key, M.NoModifier, '', repeat))


@pytest.fixture
def seeking(app, tmp_path, film, monkeypatch):  # noqa: F811
    rig = Seeking(app, tmp_path, film)
    monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: rig.window))   # its keys: no real focus
    yield rig
    rig.player.close()


def test_a_held_key_seeks_to_key_frames_and_lands_with_one_seek_after_its_release(seeking):
    """Right held 2 s: the press, then Windows' default repeat (from 0.5 s, about 30 a second), then the release."""
    seeking.exact_seek(10.0)
    start, began, presses = seeking.mark(), time.perf_counter(), 0
    while True:
        seeking.key(K.Key_Right, repeat=presses > 0)
        presses += 1
        seeking.pump(0.5 if presses == 1 else 0.033)
        if time.perf_counter() - began >= 2.0:
            break
    seeking.key(K.Key_Right, release=True)
    released = seeking.mark()
    assert seeking.seeks_since(start, 'absolute+keyframes'), 'no key-frame seek while the key was held'
    seeking.stands_at(10.0 + 5 * presses, released)


def test_ten_quick_presses_land_fifty_seconds_ahead(seeking):
    seeking.exact_seek(3 * GOP_S - 50.5)    # 50 s on: just before a key frame, the slowest landing
    for _ in range(10):
        seeking.key(K.Key_Right)
        seeking.key(K.Key_Right, release=True)
        last = seeking.mark()
        seeking.pump(0.1)
    assert not seeking.seeks_since(0, 'absolute+keyframes')     # no key was held
    seeking.stands_at(3 * GOP_S - 0.5, last)


def test_a_drag_on_the_pages_seek_bar_ends_where_it_was_let_go(seeking):
    """The page sends a seek per pointer move, one request at a time (player-controls.js `latest`), each the bridge's
    `seek` action: PlayerWindow.seek_to."""
    window = seeking.window
    end = 8 * GOP_S - 0.5
    moves = 60
    for k in range(1, moves + 1):
        window.seek_to(GOP_S + (end - GOP_S) * k / moves)
        last = seeking.mark()
        seeking.pump(1 / moves)
    seeking.stands_at(end, last)


def frame_texts(seeking, since):
    return [args[1] for args in seeking.sent(since, 'show-text') if args[1].startswith('Frame ')]


def test_a_key_after_a_frame_step_seeks_from_the_steps_frame(seeking):
    """`.`, then Right once its frame is said: the step says that frame's number at mpv's pause after it; the seek
    goes on from it, one frame and five seconds on."""
    seeking.exact_seek(GOP_S + 0.5)
    frame = seeking.player.query('estimated-frame-number')
    start = seeking.mark()
    seeking.key(K.Key_Period)
    seeking.settled()
    seeking.player.wait(lambda: frame_texts(seeking, start), 5)
    seeking.key(K.Key_Right)
    last = seeking.mark()
    seeking.stands_at(GOP_S + 0.5 + 1 / FPS + 5, last)
    assert seeking.player.query('estimated-frame-number') == frame + 1 + 5 * FPS
    assert frame_texts(seeking, start)[:1] and frame_texts(seeking, start)[0].startswith(f'Frame {frame + 1} ·')


def test_a_back_step_pressed_during_a_seek_says_its_own_frame(seeking):
    """`,` pressed while a slow exact seek runs: it runs after the seek and its number is its own frame's, one before
    the seek's."""
    window = seeking.window
    seeking.exact_seek(2 * GOP_S + 0.5)
    target = 3 * GOP_S - 0.5                # just before a key frame: the slowest exact seek
    start = seeking.mark()
    window.seek_to(target)
    seeking.key(K.Key_Comma)
    seeking.settled()
    seeking.player.wait(lambda: frame_texts(seeking, start), 5)     # its two queries, then the text
    seeking.pump(0.5)
    frame = seeking.player.query('estimated-frame-number')
    assert frame == round(target * FPS) - 1
    steps = [i for i, (kind, args) in enumerate(seeking.log) if i >= start and kind == 'sent'
             and args[0] == 'frame-back-step']
    assert len(steps) == 1 and ('playback-restart', None) in seeking.log[start:steps[0]]   # once the seek restarted
    assert frame_texts(seeking, start) == [frame_texts(seeking, start)[-1]]
    assert frame_texts(seeking, start)[-1].startswith(f'Frame {frame} ·')


def test_a_seek_to_another_time_while_the_seek_to_the_end_runs_lands_there(seeking):
    window = seeking.window
    seeking.exact_seek(180.5)
    window.seek_to(window.duration)
    window.seek_to(150.25)
    seeking.stands_at(150.25, seeking.mark())
    assert not window.display.at_end


def test_a_back_step_then_right_says_the_steps_own_frame_and_time(seeking):
    """`,` and at once Right: the frame said is the back step's, its number and its time asked together before the
    seek after it is sent (one frame before 30.5 s: its time agrees with its number)."""
    seeking.exact_seek(GOP_S + 0.5)
    start = seeking.mark()
    seeking.key(K.Key_Comma)
    seeking.key(K.Key_Right)
    seeking.settled()
    seeking.player.wait(lambda: frame_texts(seeking, start), 5)
    number, clock = frame_texts(seeking, start)[-1].removeprefix('Frame ').split(' · ')
    hours, minutes, seconds = clock.split(':')
    assert int(number) == round((GOP_S + 0.5) * FPS) - 1
    assert (int(hours) * 60 + int(minutes)) * 60 + float(seconds) == pytest.approx(int(number) / FPS, abs=0.5 / FPS)


@pytest.mark.parametrize('route', ['played into it', 'sought to it'])
def test_a_forward_step_at_the_end_holds_nothing(seeking, route):
    """At the end of the film mpv takes `.` and changes nothing: it is not sent where the player knows the end
    (eof-reached), said on the picture, and Left lands 5 s back."""
    window, player = seeking.window, seeking.player
    if route == 'played into it':
        seeking.exact_seek(298.0)
        window.backend.set('pause', False)
        player.wait(lambda: window.display.at_end, 30)
    else:
        window.seek_to(window.duration)
        seeking.settled()
    end, at_end, start = seeking.clock(), window.display.at_end, seeking.mark()
    seeking.key(K.Key_Period)
    seeking.key(K.Key_Left)
    seeking.stands_at(end - 5, seeking.mark())
    assert not at_end or (not seeking.sent(start, 'frame-step')
                          and ('show-text', 'End of video', 2000) in seeking.sent(start, 'show-text'))


@pytest.mark.parametrize('kind', MUSIC)
def test_frame_steps_with_no_frame_to_step_hold_nothing(app, tmp_path, kind):  # noqa: F811
    """A file without video takes neither `.` nor `,`, and one with a cover picture no `.` (mpv drops the first and
    shows nothing for the second): not sent, said on the picture; a seek after them lands."""
    tool = ffmpeg()
    if tool is None:
        pytest.skip('no FFmpeg to make the music')
    name, arguments = MUSIC[kind]
    rig = Seeking(app, tmp_path, kept_clips.encoded(name, tool, arguments))
    window = rig.window
    try:
        start = rig.mark()
        window.frame_step(True)
        if kind == 'no video':
            window.frame_step(False)
        window.seek_to(30.0)
        rig.settled()
        assert rig.seeks_since(start) == [('seek', 30.0, 'absolute+exact')]
        assert rig.clock() == pytest.approx(30.0, abs=0.25)     # time-pos without video: less what the output holds
        word = 'No video' if kind == 'no video' else 'Still picture'
        assert not rig.sent(start, 'frame-step') and not rig.sent(start, 'frame-back-step')
        assert ('show-text', word, 2000) in rig.sent(start, 'show-text')
    finally:
        rig.player.close()


def test_a_seek_sent_as_the_file_loads_ends_at_its_own_restart(app, tmp_path, film):  # noqa: F811
    """A seek sent at file-loaded and its target moved at once, eight opens: mpv's first restart of the file can come
    after mpv's answer to the seek and before its seek event (about one open in five); the exact seek to the moved
    target follows the seek's own restart only, and lands."""
    rig = Seeking(app, tmp_path, film)
    window, player = rig.window, rig.player

    def at_load(message):
        if message.get('event') == 'file-loaded':
            window.backend.set('pause', True)       # the file resumes playing where it was left
            window.seek_to(100.0)
            window.seek_to(110.0)
    window.backend.event.connect(at_load)
    try:
        for _ in range(8):
            start = rig.mark()
            window.open_path(film)
            player.wait(lambda: rig.seeks_since(start), 60)
            rig.settled()
            log = rig.log[start:]
            first, second = (log.index(('sent', ('seek', t, 'absolute+exact'))) for t in (100.0, 110.0))
            between = [kind for kind, _ in log[first:second]]
            assert 'seek' in between and 'playback-restart' in between[between.index('seek'):], log[first:second + 1]
            assert rig.clock() == pytest.approx(110.0, abs=EXACT)
    finally:
        window.backend.event.disconnect(at_load)
        player.close()


@pytest.mark.parametrize('route', ['all loaded', 'arriving'])
def test_a_stream_mpv_seeks_only_in_its_cache_is_sent_no_seek_past_it(app, tmp_path, film, route):  # noqa: F811
    """A web server without byte ranges: mpv cannot seek the stream itself (seekable false), only within what its
    cache holds. Served at once, the whole film is cached and a seek 60 s on runs; served at about the film's rate,
    nothing is (the cache holds no seekable range), so no seek is sent, the clock stays mpv's and the picture says
    why."""
    film = Path(film)
    server = stream_server.Server(film.parent)
    path = film.name if route == 'all loaded' else f'slow/300000/{film.name}'
    rig = None
    try:
        rig = Seeking(app, tmp_path, f'{server.address}/{path}', stream=True)
        window, player = rig.window, rig.player
        if route == 'all loaded':           # mpv's own word that the cache holds the whole film, as the rule reads it
            def whole():
                state = player.query('demuxer-cache-state') or {}
                return state.get('bof-cached') and state.get('eof-cached')
            player.wait(whole, 60)
        else:
            rig.pump(3.0)
        window.backend.set('pause', True)
        player.wait(lambda: window.paused)
        assert player.query('seekable') is False
        start, at = rig.mark(), player.query('time-pos')
        if route == 'all loaded':
            window.seek_relative(60)
            rig.stands_at(at + 60, start)
            window.seek.setValue(10000)         # the seek bar let go at its right end: the last frame, cached
            window.seek.sliderReleased.emit()
            rig.stands_at(window.duration - 1 / FPS, rig.mark())
            assert ('show-text', window.SEEKS_IN_CACHE, 2000) not in rig.sent(start, 'show-text')
            return
        window.frame_step(False)                # a back step too: it decodes from before the picture, not cached
        window.seek_relative(60)
        rig.settled()
        rig.pump(2.0)
        assert not rig.seeks_since(start) and not rig.sent(start, 'frame-back-step')
        assert rig.sent(start, 'show-text').count(('show-text', window.SEEKS_IN_CACHE, 2000)) == 2
        assert window.shown_position() == pytest.approx(player.query('time-pos'), abs=0.5)
    finally:
        if rig is not None:
            rig.player.close()
        server.close()
