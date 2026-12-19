# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The viewer's seeks and frame steps (PlayerWindow.seek_toward, design 11.26). Every seek input moves one target,
shown at once while where the picture is stays mpv's; mpv runs one seek at a time toward it; while a held key goes on
a seek whose target moved is followed by one to the key frame, and once the input has ended at most one seek follows,
the exact one. Frame steps run in the order asked; a move holds the ones after it while mpv promises its end (a seek's
or a back step's seek event, then its playback-restart; a forward step only to mpv's answer), and what mpv would take
and not run is not sent. mpv is faked and answers when the test says (tests/test_seek_target_mpv.py: the real
player)."""
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QPushButton

from luxacris import local_view
from luxacris.local_control import Control
from test_local_player import AUDIO, CHAPTERS, load, make_window, media  # noqa: F401

K, M = Qt.Key, Qt.KeyboardModifier


@pytest.fixture
def playing(tmp_path, monkeypatch, media):
    """A local window playing a 1000 s file at 100 s; mpv answers nothing until the test says."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    load(window, fake, files['Ep 1.mkv'], chapters=CHAPTERS)
    clock(window, 100.0)
    fake.clear()
    yield window, fake, files
    window.close()


def seeks(fake):
    return [call for call in fake.calls if call[0] == 'seek']


def last(fake, *names):
    return max(i for i, args in fake.by_id.items() if args[0] in names)


def clock(window, seconds):
    window._event({'event': 'property-change', 'name': 'time-pos', 'data': seconds})


def ends(window, fake, at=None):
    """mpv answers the last seek sent, starts it (its seek event) and restarts playback, its clock at that seek's time
    or ``at``."""
    request = last(fake, 'seek')
    window._event({'request_id': request, 'error': 'success'})
    window._event({'event': 'seek'})
    window._event({'event': 'playback-restart'})
    clock(window, fake.by_id[request][1] if at is None else at)


def press(window, key, modifiers=M.NoModifier):
    window.key_action(key, modifiers)()


@pytest.fixture
def keys(playing, monkeypatch):
    """Keys as Qt on Windows delivers them to the player (its eventFilter): a press; a held key's repeat, a release
    and a press both marked as repeats; the release."""
    window = playing[0]
    monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: window))

    def key(kind, key, repeat=False):
        QApplication.sendEvent(window, QKeyEvent(kind, key, M.NoModifier, '', repeat))

    def down(k, repeat=False):
        if repeat:
            key(QEvent.Type.KeyRelease, k, True)
        key(QEvent.Type.KeyPress, k, repeat)
    return down, lambda k: key(QEvent.Type.KeyRelease, k)


def shown(window):
    return window.shown_position(), window.time.text(), window.seek.value()


def test_a_press_alone_is_one_exact_seek_and_nothing_follows(playing):
    window, fake, _ = playing
    press(window, K.Key_Right)
    assert seeks(fake) == [('seek', 105.0, 'absolute+exact')] and shown(window) == (105.0, '1:45', 1050)
    ends(window, fake)
    clock(window, 105.5)
    assert seeks(fake) == [('seek', 105.0, 'absolute+exact')] and not window.seek_pending()
    assert window.position == window.shown_position() == 105.5


def test_presses_add_up_on_the_target_and_land_with_one_exact_seek(playing):
    """Ten quick presses of Right end 50 s ahead: the first is a seek, the other nine only move its target, which the
    seek bar and the clocks show at once; where the picture is stays mpv's clock. Not a held key: once the seek
    running ends, the exact one to the newest target, and nothing after."""
    window, fake, _ = playing
    for _ in range(10):
        press(window, K.Key_Right)
    assert seeks(fake) == [('seek', 105.0, 'absolute+exact')] and shown(window) == (150.0, '2:30', 1500)
    clock(window, 100.2)                                # mpv still plays at 100
    assert window.position == 100.2 and shown(window) == (150.0, '2:30', 1500)
    ends(window, fake)
    assert seeks(fake)[1:] == [('seek', 150.0, 'absolute+exact')]
    ends(window, fake)
    assert len(seeks(fake)) == 2 and not window.seek_pending() and window.position == 150.0


def test_a_held_key_seeks_to_key_frames_and_lands_with_one_exact_seek_after_its_release(playing, keys):
    """Right held: the press is one exact seek; its repeats move the target, and while they go on each seek's end is
    followed by one to the key frame before the newest target; let go, at most one seek follows: the exact one."""
    window, fake, _ = playing
    down, up = keys
    down(K.Key_Right)
    down(K.Key_Right, repeat=True)
    down(K.Key_Right, repeat=True)
    assert seeks(fake) == [('seek', 105.0, 'absolute+exact')] and window.shown_position() == 115.0
    ends(window, fake)
    assert seeks(fake)[1:] == [('seek', 115.0, 'absolute+keyframes')]
    down(K.Key_Right, repeat=True)
    ends(window, fake, at=110.0)
    assert seeks(fake)[2:] == [('seek', 120.0, 'absolute+keyframes')]
    down(K.Key_Right, repeat=True)
    up(K.Key_Right)                                     # let go while a key-frame seek runs, its target moved
    ends(window, fake, at=118.0)
    assert seeks(fake)[3:] == [('seek', 125.0, 'absolute+exact')]
    ends(window, fake)
    assert len(seeks(fake)) == 4 and not window.seek_pending() and window.position == 125.0


def test_a_held_key_let_go_with_its_key_frame_seek_at_the_target_ends_with_the_exact_one(playing, keys):
    window, fake, _ = playing
    down, up = keys
    down(K.Key_Right)
    down(K.Key_Right, repeat=True)
    ends(window, fake)
    assert seeks(fake)[1:] == [('seek', 110.0, 'absolute+keyframes')]
    up(K.Key_Right)
    ends(window, fake, at=108.0)
    assert seeks(fake)[2:] == [('seek', 110.0, 'absolute+exact')]
    ends(window, fake)
    assert len(seeks(fake)) == 3 and not window.seek_pending()


def test_a_held_keys_target_that_stood_still_gets_the_exact_seek_while_still_held(playing, keys):
    window, fake, _ = playing
    down, _ = keys
    down(K.Key_Right)
    down(K.Key_Right, repeat=True)
    ends(window, fake)
    assert seeks(fake)[1:] == [('seek', 110.0, 'absolute+keyframes')]
    ends(window, fake, at=108.0)                        # no repeat came meanwhile
    assert seeks(fake)[2:] == [('seek', 110.0, 'absolute+exact')]


def test_a_held_keys_repeat_does_not_let_it_go(playing, keys):
    """Qt marks a held key's repeats, the release before each repeated press too: a seek that ends between the two
    is still followed by the key-frame seek."""
    window, fake, _ = playing
    down, _up = keys
    down(K.Key_Right)
    down(K.Key_Right, repeat=True)
    QApplication.sendEvent(window, QKeyEvent(QEvent.Type.KeyRelease, K.Key_Right, M.NoModifier, '', True))
    ends(window, fake)
    assert seeks(fake)[1:] == [('seek', 110.0, 'absolute+keyframes')]


def test_the_control_channel_reads_where_the_viewer_is_going(playing):
    window, fake, _ = playing
    control = Control(window)
    press(window, K.Key_Right)
    clock(window, 101.0)
    assert control.handle({'cmd': 'state'})['time'] == 105.0 and window.position == 101.0
    ends(window, fake)
    clock(window, 105.5)
    assert control.handle({'cmd': 'state'})['time'] == 105.5


def test_input_that_leaves_the_target_where_the_exact_seek_goes_sends_nothing_more(playing):
    window, fake, _ = playing
    press(window, K.Key_Right)
    press(window, K.Key_Right)
    press(window, K.Key_Left)                           # back at 105 s, where the seek in flight goes
    ends(window, fake)
    assert seeks(fake) == [('seek', 105.0, 'absolute+exact')] and not window.seek_pending()


def test_the_seek_bar_follows_the_pointer_and_seeks_once_where_it_is_let_go(playing):
    """A drag moves the handle and the clock with the pointer and sends nothing; the release is one exact seek. A
    click held still while the picture plays on seeks once, at its release."""
    window, fake, _ = playing
    bar = window.seek
    bar.setEnabled(True)
    bar.setSliderDown(True)
    for value in (2000, 2500, 3000):
        bar.setValue(value)                             # SeekBar._position: the value under the pointer
    assert seeks(fake) == [] and window.time.text() == '5:00'
    clock(window, 100.3)                                # mpv plays on meanwhile
    assert bar.value() == 3000 and window.time.text() == '5:00' and window.position == 100.3
    bar.setSliderDown(False)
    assert seeks(fake) == [('seek', 300.0, 'absolute+exact')]
    ends(window, fake)
    clock(window, 302.0)
    bar.setSliderDown(True)                             # a click at 5:00, held while the picture plays on
    bar.setValue(3000)
    assert seeks(fake)[1:] == []
    bar.setSliderDown(False)
    assert seeks(fake)[1:] == [('seek', 300.0, 'absolute+exact')]


def test_an_answer_that_is_not_the_seeks_does_not_end_it(playing):
    """A playback-restart before mpv has answered the seek in flight belongs to an earlier one; another request's
    answer is not its own."""
    window, fake, _ = playing
    press(window, K.Key_Right)
    press(window, K.Key_Right)
    window._event({'event': 'playback-restart'})
    window._event({'request_id': 999, 'error': 'success'})
    window._event({'event': 'playback-restart'})
    assert seeks(fake) == [('seek', 105.0, 'absolute+exact')]
    ends(window, fake)
    assert seeks(fake)[1:] == [('seek', 110.0, 'absolute+exact')]


def test_a_restart_before_the_seeks_own_seek_event_is_not_its_end(playing):
    """mpv answers a seek, then a playback-restart comes before that seek's own seek event (the file's first frame, an
    output made anew): it is not the seek's, nor is a seek event before mpv's answer (the file's own, opened at a
    position); the seek after it waits for this one's own restart, and so does each seek of a move."""
    window, fake, _ = playing
    window.seek_to(500.0)
    window.seek_to(550.0)
    window._event({'event': 'seek'})
    window._event({'request_id': last(fake, 'seek'), 'error': 'success'})
    window._event({'event': 'playback-restart'})
    assert seeks(fake) == [('seek', 500.0, 'absolute+exact')]
    window._event({'event': 'seek'})
    window._event({'event': 'playback-restart'})
    assert seeks(fake)[1:] == [('seek', 550.0, 'absolute+exact')]
    window._event({'request_id': last(fake, 'seek'), 'error': 'success'})
    window._event({'event': 'playback-restart'})
    assert window.seek_pending()


def test_the_picture_time_mpv_reports_last_stands_after_the_restart(playing):
    """mpv can send a seek's last time-pos before its playback-restart: where the picture is, is that."""
    window, fake, _ = playing
    window.seek_to(550.0)
    window._event({'request_id': last(fake, 'seek'), 'error': 'success'})
    window._event({'event': 'seek'})
    clock(window, 550.025)
    window._event({'event': 'playback-restart'})
    assert not window.seek_pending() and window.position == window.shown_position() == 550.025


def test_the_target_stays_within_the_video(playing):
    window, fake, _ = playing
    window.seek_relative(-500)
    assert seeks(fake) == [('seek', 0.0, 'absolute+exact')] and window.shown_position() == 0.0
    for _ in range(3):
        window.seek_relative(600)
    assert window.shown_position() == 1000.0
    window.seek_relative(-60)                           # back from the end, not from 1800 s
    assert window.shown_position() == 940.0
    ends(window, fake)
    assert seeks(fake)[1:] == [('seek', 940.0, 'absolute+exact')]


def test_a_refused_seek_ends_it_and_the_clock_is_the_pictures(playing):
    window, fake, _ = playing
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})
    window.seek_to(550.0)
    press(window, K.Key_Right)
    window._event({'request_id': last(fake, 'seek'), 'error': 'property unavailable'})
    assert not window.seek_pending() and shown(window) == (100.0, '1:40', 1000)
    press(window, K.Key_Right)
    assert seeks(fake)[1:] == [('seek', 105.0, 'absolute+exact')]


def test_a_seek_that_cannot_be_sent_leaves_the_clock_to_mpv(playing, monkeypatch):
    """mpv not connected (backend.command gives no request): nothing runs toward the target."""
    window, fake, _ = playing
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    press(window, K.Key_Right)
    assert not window.seek_pending() and window.shown_position() == 100.0


@pytest.mark.parametrize('end', ['new file', 'end of file', 'closed', 'mpv started again', 'window closed'])
def test_the_file_ends_the_seek_and_its_late_answers_wake_nothing(playing, end):
    window, fake, files = playing
    window.seek_to(500.0)
    window.seek_to(600.0)
    request = last(fake, 'seek')
    window._event({'event': 'seek'})                    # mpv runs it
    if end == 'new file':
        load(window, fake, files['Ep 2.mkv'])
    elif end == 'end of file':
        window._event({'event': 'end-file', 'reason': 'eof'})
    elif end == 'closed':
        window.close_file()
    elif end == 'mpv started again':
        window._restart_mpv(window.DRIVER_RESET, 'a test of the restart')
        window._restart_timer.stop()
        assert window._resume['position'] == 600.0 and 'resuming at 10:00' in window.renderer_notice[1]
    else:
        window.close()
    window._event({'request_id': request, 'error': 'success'})
    window._event({'event': 'playback-restart'})
    assert seeks(fake) == [('seek', 500.0, 'absolute+exact')] and not window.seek_pending()
    if end == 'new file':
        clock(window, 0.0)
        window.frame_step(False)                        # the last file's seek ran in it: nothing waits for it
        assert fake.calls[-1] == ('frame-back-step',)
        step_ends(window, fake, 'frame-back-step')
        press(window, K.Key_Right)
        assert seeks(fake)[1:] == [('seek', 5.0, 'absolute+exact')]


def test_moves_the_renderer_ends_show_the_pictures_time_at_once(playing):
    window, fake, _ = playing
    press(window, K.Key_Right)
    assert shown(window) == (105.0, '1:45', 1050)
    window.end_seeks()                                  # a park, mpv started again
    assert shown(window) == (100.0, '1:40', 1000)


def test_a_frame_step_that_ends_after_the_close_shows_nothing(playing):
    window, fake, _ = playing
    window.frame_step(True)
    window._event({'request_id': last(fake, 'frame-step'), 'error': 'success'})
    window.close()
    fake.clear()
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})
    assert ('get_property', 'estimated-frame-number') not in fake.calls and not window.seek_pending()


def test_closing_during_a_seek_keeps_the_picture_reached(playing):
    """Closed while a seek into the last minute runs: the file is kept where its picture was, not watched."""
    window, fake, files = playing
    window.seek_to(990.0)
    clock(window, 101.0)                                # mpv has not reached it yet
    window.close_file()
    entry = window.library.entry(files['Ep 1.mkv'])
    assert not entry.watched and entry.position == 101.0


def test_a_duration_mpv_does_not_know_still_lands_exactly(playing):
    window, fake, _ = playing
    window._event({'event': 'property-change', 'name': 'duration', 'data': None})
    window.seek_to(125.0)
    window.seek_to(170.0)
    ends(window, fake)
    ends(window, fake, at=170.0)
    assert seeks(fake) == [('seek', 125.0, 'absolute+exact'), ('seek', 170.0, 'absolute+exact')]
    assert not window.seek_pending()


def test_the_digit_row_without_a_duration_is_mpvs_percent_seek(playing):
    """No duration: mpv's own percent seek (by bytes), through the same one seek at a time; no target to show."""
    window, fake, _ = playing
    window._event({'event': 'property-change', 'name': 'duration', 'data': None})
    press(window, K.Key_5)
    assert seeks(fake) == [('seek', 50, 'absolute-percent+exact')]
    assert window.seek_pending() and window.shown_position() == 100.0
    press(window, K.Key_Right)                          # from where the picture is: no target is known
    ends(window, fake, at=480.0)
    assert seeks(fake)[1:] == [('seek', 105.0, 'absolute+exact')]
    ends(window, fake)
    assert not window.seek_pending()


def test_digit_presses_without_a_duration_land_on_the_last(playing):
    """A percent the target moved to while the first ran is a new target, its time unknown alike."""
    window, fake, _ = playing
    window._event({'event': 'property-change', 'name': 'duration', 'data': None})
    press(window, K.Key_3)
    press(window, K.Key_5)
    assert seeks(fake) == [('seek', 30, 'absolute-percent+exact')]
    ends(window, fake, at=300.0)
    assert seeks(fake)[1:] == [('seek', 50, 'absolute-percent+exact')]
    ends(window, fake, at=500.0)
    assert not window.seek_pending()


def test_the_digit_row_with_a_duration_seeks_to_its_share(playing):
    window, fake, _ = playing
    press(window, K.Key_3)
    press(window, K.Key_0)
    assert seeks(fake) == [('seek', 300.0, 'absolute+exact')] and window.shown_position() == 0.0


def cache(window, fake, *ranges, bof=False, eof=False):
    """mpv answers the cached ranges asked last (and whether they hold the file's start, its end)."""
    request = last(fake, 'get_property')
    assert fake.by_id[request] == ('get_property', 'demuxer-cache-state')
    window._event({'request_id': request, 'error': 'success',
                   'data': {'seekable-ranges': [{'start': start, 'end': end} for start, end in ranges],
                            'bof-cached': bof, 'eof-cached': eof}})


def test_a_stream_mpv_cannot_seek_in_seeks_only_within_its_cache_and_says_why_elsewhere(playing):
    """mpv seeks a stream it cannot seek in (a web server without byte ranges) within what it has cached, and
    nowhere else: it would take the seek and drop it, with no playback-restart. Outside, nothing is sent, the clock
    stays mpv's and the picture says why; inside, the seek runs."""
    window, fake, _ = playing
    window._event({'event': 'property-change', 'name': 'seekable', 'data': False})
    window._event({'event': 'property-change', 'name': 'partially-seekable', 'data': False})
    press(window, K.Key_Right, M.ControlModifier)       # 60 s on: past what is cached
    cache(window, fake, (0.0, 112.0))
    assert seeks(fake) == [] and not window.seek_pending() and shown(window) == (100.0, '1:40', 1000)
    assert ('show-text', 'This stream can only seek within what it has loaded', 2000) in fake.calls
    for t in range(101, 111):
        clock(window, float(t))
    assert shown(window) == (110.0, '1:50', 1100)
    press(window, K.Key_Left)                           # within it
    cache(window, fake, (0.0, 112.0))
    assert seeks(fake) == [('seek', 105.0, 'absolute+exact')]
    window._event({'event': 'property-change', 'name': 'duration', 'data': None})
    press(window, K.Key_5)                              # mpv's percent seek: no time to find in the cache
    assert fake.calls[-1] == ('show-text', 'This stream can only seek within what it has loaded', 2000)


def test_a_late_answer_of_the_cached_ranges_belongs_to_its_own_seek(playing):
    """A seek in a stream mpv cannot seek in waits for the cached ranges; the file ends meanwhile and a seek in the
    next one asks again: the first answer, coming late, sends nothing."""
    window, fake, files = playing
    window._event({'event': 'property-change', 'name': 'seekable', 'data': False})
    press(window, K.Key_Right, M.ControlModifier)
    first = last(fake, 'get_property')
    load(window, fake, files['Ep 2.mkv'])
    clock(window, 100.0)
    window._event({'event': 'property-change', 'name': 'seekable', 'data': False})
    press(window, K.Key_Right)
    window._event({'request_id': first, 'error': 'success',
                   'data': {'seekable-ranges': [{'start': 0.0, 'end': 999.0}]}})
    assert seeks(fake) == [] and window.seek_pending()
    cache(window, fake, (0.0, 200.0))
    assert seeks(fake) == [('seek', 105.0, 'absolute+exact')]


def test_a_partly_seekable_stream_seeks_only_within_its_cache(playing):
    window, fake, _ = playing
    window._event({'event': 'property-change', 'name': 'seekable', 'data': True})
    window._event({'event': 'property-change', 'name': 'partially-seekable', 'data': True})
    press(window, K.Key_Right, M.ControlModifier)
    cache(window, fake, (0.0, 112.0))
    assert seeks(fake) == [] and not window.seek_pending()


# (target, the cached ranges, they hold the file's start, its end; mpv seeks there)
CACHED = [(1000.0, [(0.0, 999.958)], False, True, True),           # the seek bar's right end, the film fully cached
          (0.0, [(0.2, 400.0), (600.0, 999.958)], True, True, True),
          (999.99, [(0.2, 400.0), (600.0, 999.958)], True, True, True),
          (500.0, [(0.2, 400.0), (600.0, 999.958)], True, True, False),
          (0.0, [(0.2, 400.0)], False, False, False),
          (999.99, [(0.2, 400.0), (600.0, 999.958)], True, False, False),
          (500.0, [(600.0, 999.958), (0.2, 400.0)], True, True, False),     # the ranges not in time order
          (600.0, [(0.2, 400.0), (600.0, 999.958)], True, True, True)]       # a range's first time


@pytest.mark.parametrize('target, ranges, bof, eof, runs', CACHED)
def test_the_cache_takes_mpvs_own_rule_at_the_files_start_and_end(playing, target, ranges, bof, eof, runs):
    """mpv's own rule: the range holding the file's start takes any time before its first timestamp, the one holding
    its end any time after its last (a seek to the end lands on the last frame); other times only within a range."""
    window, fake, _ = playing
    window._event({'event': 'property-change', 'name': 'seekable', 'data': False})
    window.seek_to(target)
    cache(window, fake, *ranges, bof=bof, eof=eof)
    assert seeks(fake) == ([('seek', target, 'absolute+exact')] if runs else [])
    assert window.seek_pending() is runs


def test_a_release_while_the_cache_is_asked_sends_the_exact_seek_only(playing, keys):
    """Let go while the cached ranges are asked for the key-frame seek a repeat set off: the answer sends the exact
    seek, read as the input is when it comes."""
    window, fake, _ = playing
    down, up = keys
    window._event({'event': 'property-change', 'name': 'seekable', 'data': False})
    down(K.Key_Right)
    cache(window, fake, (0.0, 900.0))
    down(K.Key_Right, repeat=True)
    ends(window, fake)
    up(K.Key_Right)
    cache(window, fake, (0.0, 900.0))
    assert seeks(fake) == [('seek', 105.0, 'absolute+exact'), ('seek', 110.0, 'absolute+exact')]


def test_go_to_the_end_past_the_last_chapter_needs_the_end(playing):
    """Next chapter in the last one goes to the end; with the end unknown it does nothing."""
    window, fake, _ = playing
    clock(window, 950.0)
    press(window, K.Key_PageDown)
    assert seeks(fake) == [('seek', 1000.0, 'absolute+exact')]
    ends(window, fake)
    window._event({'event': 'property-change', 'name': 'duration', 'data': None})
    clock(window, 950.0)
    press(window, K.Key_PageDown)
    assert seeks(fake)[1:] == []


def test_chapter_keys_step_from_the_target(playing):
    """PgDown pressed twice while the first seek runs steps two chapters (from where the target points); PgUp more
    than a few seconds into a chapter goes to its start."""
    window, fake, _ = playing
    press(window, K.Key_PageDown)
    press(window, K.Key_PageDown)
    assert seeks(fake) == [('seek', 300.0, 'absolute+exact')] and window.shown_position() == 900.0
    ends(window, fake)
    ends(window, fake)
    assert seeks(fake)[1:] == [('seek', 900.0, 'absolute+exact')]
    clock(window, 950.0)
    press(window, K.Key_PageUp)
    assert seeks(fake)[2:] == [('seek', 900.0, 'absolute+exact')]


def test_the_chapter_playing_is_where_the_viewer_is_going(playing):
    """The chapters' tick (Video, Chapters) follows the target while the seek runs, the picture still before it."""
    window, fake, _ = playing
    window.chapters = [{'start': 0.0, 'title': 'One'}, {'start': 300.0, 'title': 'Two'}]
    window.seek_to(500.0)
    assert window._chapter_now == 1 and window.position == 100.0


def test_before_a_first_chapter_that_starts_late_is_the_videos_start(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], chapters=[{'title': 'Late', 'time': 60.0}, {'time': 300.0}])
        clock(window, 62.0)
        fake.clear()
        press(window, K.Key_PageUp)
        assert seeks(fake) == [('seek', 0.0, 'absolute+exact')]
    finally:
        window.close()


def step_ends(window, fake, name):
    """mpv answers the step sent last and ends it: a back step's seek event and playback-restart, a forward step's
    pause after its frame."""
    window._event({'request_id': last(fake, name), 'error': 'success'})
    if name == 'frame-back-step':
        window._event({'event': 'seek'})
        window._event({'event': 'playback-restart'})
    else:
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})


def moves(fake):
    return [call[0] for call in fake.calls if call[0] in ('seek', 'frame-step', 'frame-back-step')]


def test_frame_steps_and_seeks_reach_mpv_in_the_order_asked_each_to_its_own_end(playing):
    """, then Right then . while a seek runs: each waits for the one before it to end; the back step's frame number
    and time are asked together after its own playback-restart, before the seek after it is sent; the forward step
    holds nothing once mpv has answered, and its frame is asked after mpv paused after it."""
    window, fake, _ = playing
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})
    window.seek_to(500.0)
    window.frame_step(False)
    press(window, K.Key_Right)
    window.frame_step(True)
    assert moves(fake) == ['seek']
    ends(window, fake)
    assert moves(fake) == ['seek', 'frame-back-step'] and not fake.named('get_property')
    step_ends(window, fake, 'frame-back-step')
    assert fake.calls[-3:] == [('get_property', 'estimated-frame-number'), ('get_property', 'time-pos'),
                               ('seek', 505.0, 'absolute+exact')]
    ends(window, fake)
    assert moves(fake)[3:] == ['frame-step']
    window._event({'request_id': last(fake, 'frame-step'), 'error': 'success'})
    assert not window.seek_pending()
    asked = len(fake.named('get_property'))
    window._event({'event': 'property-change', 'name': 'pause', 'data': False})     # it plays its frame
    assert len(fake.named('get_property')) == asked
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})
    assert fake.calls[-2:] == [('get_property', 'estimated-frame-number'), ('get_property', 'time-pos')]


def test_a_held_step_key_adds_at_most_one_step_behind_the_one_running(playing, keys):
    window, fake, _ = playing
    down, up = keys
    down(K.Key_Comma)
    for _ in range(5):
        down(K.Key_Comma, repeat=True)
    up(K.Key_Comma)
    assert moves(fake) == ['frame-back-step']
    step_ends(window, fake, 'frame-back-step')
    step_ends(window, fake, 'frame-back-step')
    assert moves(fake) == ['frame-back-step', 'frame-back-step'] and not window.seek_pending()


def paused(window):
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})


def test_a_forward_step_holds_what_follows_only_until_mpv_answers(playing):
    """mpv promises no end of a forward step (with no frame to show it changes nothing): it holds the page's clock and
    the moves after it until mpv's answer; a seek then goes at once, mpv paused first (it drops the step at a seek,
    not the play the step began), and no frame is said for it."""
    window, fake, _ = playing
    paused(window)
    window.frame_step(True)
    assert window.seek_pending()
    press(window, K.Key_Right)
    assert moves(fake) == ['frame-step']
    window._event({'request_id': last(fake, 'frame-step'), 'error': 'success'})    # and nothing more
    assert fake.calls[-2:] == [('set_property', 'pause', True), ('seek', 105.0, 'absolute+exact')]
    ends(window, fake)
    paused(window)
    assert not window.seek_pending() and not fake.named('get_property')


def test_the_pause_before_a_seek_after_a_step_is_the_viewers(playing):
    """`.` pauses the viewer whatever mpv shows of its frame, until they play: in play the seek before its frame
    pauses mpv; a step mpv drops as the viewer plays at once (`.` and Space together) pauses nothing."""
    window, fake, _ = playing
    window.frame_step(True)
    window._event({'request_id': last(fake, 'frame-step'), 'error': 'success'})
    press(window, K.Key_Right)
    assert fake.calls[-2:] == [('set_property', 'pause', True), ('seek', 105.0, 'absolute+exact')]
    ends(window, fake)
    paused(window)
    window.frame_step(True)
    window._event({'request_id': last(fake, 'frame-step'), 'error': 'success'})
    press(window, K.Key_Space)                          # mpv drops the step: nothing more comes
    press(window, K.Key_Right)
    assert fake.calls[-1] == ('seek', 110.0, 'absolute+exact') and fake.calls[-2] != ('set_property', 'pause', True)


@pytest.mark.parametrize('then', ['back step', 'the end'])
def test_a_forward_step_whose_frame_does_not_come_says_none(playing, then):
    """A back step right after a forward step: mpv's back step pauses and drops the forward one, whose frame is said
    by no one; at the end mpv shows no frame and changes nothing: the next seek does not pause the play the viewer
    starts there."""
    window, fake, _ = playing
    paused(window)
    window.frame_step(True)
    window._event({'request_id': last(fake, 'frame-step'), 'error': 'success'})
    if then == 'back step':
        window.frame_step(False)
        paused(window)                                  # the back step's own pause
        assert moves(fake) == ['frame-step', 'frame-back-step'] and not fake.named('get_property')
        return
    window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
    assert not fake.named('get_property')
    window._event({'event': 'property-change', 'name': 'pause', 'data': False})   # the viewer plays
    press(window, K.Key_Left)
    assert fake.calls[-1] == ('seek', 95.0, 'absolute+exact') and ('set_property', 'pause', True) not in fake.calls


def test_a_forward_step_from_a_pause_is_said_at_the_pictures_new_time(playing):
    """mpv sends a property only if its value differs where it reads it: unpaused for the step and paused again in
    between, it sends no pause, but the picture's time moves to the frame. A time heard during a seek of mpv's own
    is that seek's; in play only the pause tells the frame (the times before it are of frames played)."""
    window, fake, _ = playing
    paused(window)
    window._event({'event': 'seek'})                    # mpv's own seek (an A-B loop), from a pause
    window.frame_step(True)
    window._event({'request_id': last(fake, 'frame-step'), 'error': 'success'})
    clock(window, 100.0)
    assert not fake.named('get_property')
    window._event({'event': 'playback-restart'})
    clock(window, 100.042)
    assert fake.calls[-2:] == [('get_property', 'estimated-frame-number'), ('get_property', 'time-pos')]
    clock(window, 100.083)
    assert len(fake.named('get_property')) == 2
    window._event({'event': 'property-change', 'name': 'pause', 'data': False})   # the viewer plays
    window.frame_step(True)
    window._event({'request_id': last(fake, 'frame-step'), 'error': 'success'})
    clock(window, 101.0)
    assert len(fake.named('get_property')) == 2
    paused(window)
    assert len(fake.named('get_property')) == 4


def test_forward_presses_are_each_a_step_and_a_held_key_waits_for_its_frame(playing, keys):
    window, fake, _ = playing
    down, _ = keys
    paused(window)
    for _ in range(3):
        press(window, K.Key_Period)
    for _ in range(3):
        step_ends(window, fake, 'frame-step')
    assert moves(fake) == ['frame-step'] * 3 and not window.seek_pending()
    down(K.Key_Period)
    window._event({'request_id': last(fake, 'frame-step'), 'error': 'success'})
    down(K.Key_Period, repeat=True)                     # its frame is still to come: no step added
    assert len(moves(fake)) == 4
    press(window, K.Key_Period)                         # a fresh press is a step
    assert len(moves(fake)) == 5
    window._event({'request_id': last(fake, 'frame-step'), 'error': 'success'})
    paused(window)                                      # mpv paused after them: their frame said, the next repeat steps
    down(K.Key_Period, repeat=True)
    assert len(moves(fake)) == 6 and fake.calls[-3:-1] == [('get_property', 'estimated-frame-number'),
                                                           ('get_property', 'time-pos')]


def test_a_step_that_cannot_be_sent_lets_the_next_move_run(playing, monkeypatch):
    window, fake, _ = playing
    paused(window)
    command = window.backend.command
    monkeypatch.setattr(window.backend, 'command', lambda *args: None if args[0] == 'frame-step' else command(*args))
    press(window, K.Key_Period)
    press(window, K.Key_Right)
    assert seeks(fake) == [('seek', 105.0, 'absolute+exact')]


@pytest.mark.parametrize('case', ['no video', 'video off', 'still picture', 'end of video'])
def test_a_step_mpv_would_take_and_not_run_is_not_sent_and_the_picture_says_why(playing, case):
    """mpv drops a frame step without a video track (none, or none selected), and a forward step past the last
    frame shows nothing (a still picture is one frame; at the end of the video mpv sits on its last): not sent, said
    on the picture, the seek after it at once. A back step there runs."""
    window, fake, _ = playing
    if case == 'end of video':
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
    else:
        cover = [{'type': 'video', 'id': 1, 'codec': 'mjpeg', 'selected': True, 'image': True, 'albumart': True}]
        sound = [t for t in AUDIO if t['type'] != 'video']
        tracks = {'no video': sound, 'still picture': sound + cover,
                  'video off': [dict(t, selected=False) if t['type'] == 'video' else t for t in AUDIO]}[case]
        window._event({'event': 'property-change', 'name': 'track-list', 'data': tracks})
    fake.clear()
    window.frame_step(True)
    if case in ('no video', 'video off'):
        window.frame_step(False)
    word = {'still picture': 'Still picture', 'end of video': 'End of video'}.get(case, 'No video')
    assert not moves(fake) and fake.calls[-1] == ('show-text', word, 2000) and not window.seek_pending()
    press(window, K.Key_Left)
    assert seeks(fake) == [('seek', 95.0, 'absolute+exact')]
    if case not in ('no video', 'video off'):
        ends(window, fake)
        window.frame_step(False)
        assert moves(fake)[1:] == ['frame-back-step']


def test_a_back_step_needs_the_cache_to_hold_where_mpv_decodes_it_from(playing):
    """In a stream mpv seeks only within its cache, a back step is a seek that decodes from at least half a second
    before the picture: elsewhere mpv drops it. Not sent there, and said why; sent where the cache holds it."""
    window, fake, _ = playing
    window._event({'event': 'property-change', 'name': 'seekable', 'data': False})
    window.frame_step(False)
    cache(window, fake, (99.6, 112.0))
    assert not moves(fake) and not window.seek_pending()
    assert fake.calls[-1] == ('show-text', window.SEEKS_IN_CACHE, 2000)
    window.frame_step(False)
    cache(window, fake, (99.4, 112.0))
    assert moves(fake) == ['frame-back-step']


def test_a_restart_while_a_back_steps_cache_is_asked_asks_it_once(playing):
    window, fake, _ = playing
    window._event({'event': 'property-change', 'name': 'seekable', 'data': False})
    window.frame_step(False)
    window._event({'event': 'playback-restart'})
    assert fake.named('get_property') == [('get_property', 'demuxer-cache-state')]
    cache(window, fake, (0.0, 400.0))
    assert moves(fake) == ['frame-back-step']


def test_a_back_step_waits_for_a_seek_mpv_runs_on_its_own(playing):
    """mpv drops a back step while it runs a seek (one of its own: a file opened at a position, the A-B loop's
    jump): the step goes at that seek's playback-restart, the moves after it after the step."""
    window, fake, _ = playing
    window._event({'event': 'seek'})
    window.frame_step(False)
    press(window, K.Key_Right)
    assert not moves(fake) and window.seek_pending()
    window._event({'event': 'playback-restart'})
    assert moves(fake) == ['frame-back-step']
    step_ends(window, fake, 'frame-back-step')
    assert moves(fake)[1:] == ['seek']


def wheel(widget, dy, dx=0):
    QApplication.sendEvent(widget, QWheelEvent(QPointF(5, 5), QPointF(-9995, -9995), QPoint(), QPoint(dx, dy),
                                               Qt.MouseButton.NoButton, M.NoModifier,
                                               Qt.ScrollPhase.NoScrollPhase, False))


def button(window, text):
    next(b for b in window.findChildren(QPushButton) if b.text() == text).click()


def seek_bar(window, value):
    window.seek.setValue(value)
    window.seek.sliderReleased.emit()


def loop_to_a(window):
    view = local_view.feature_of(window)
    view.loop_a = 50.0
    view.ab_loop()                                      # B at 105: playback starts again at A


# Each seek input of the local window, pressed while a seek to 105 s runs (from 100 s), and the target it sets
INPUTS = {
    'Left': (lambda w: press(w, K.Key_Left), 100.0),
    'J': (lambda w: press(w, K.Key_J), 95.0),
    'L': (lambda w: press(w, K.Key_L), 115.0),
    'Ctrl+Left': (lambda w: press(w, K.Key_Left, M.ControlModifier), 45.0),
    'Ctrl+Right': (lambda w: press(w, K.Key_Right, M.ControlModifier), 165.0),
    'Home': (lambda w: press(w, K.Key_Home), 0.0),
    'digit 3': (lambda w: press(w, K.Key_3), 300.0),
    'PgDown': (lambda w: press(w, K.Key_PageDown), 300.0),
    'PgUp': (lambda w: press(w, K.Key_PageUp), 0.0),
    'wheel tilted right': (lambda w: wheel(w.video, 0, -120), 115.0),
    'wheel over the seek bar': (lambda w: wheel(w.seek, 120), 115.0),
    '+10 s button': (lambda w: button(w, '+10 s'), 115.0),
    'seek bar released': (lambda w: seek_bar(w, 5000), 500.0),
    'control channel': (lambda w: Control(w).handle({'cmd': 'seek', 'time': '1:30'}), 90.0),
    'A-B loop': (loop_to_a, 50.0),
}


@pytest.mark.parametrize('name', INPUTS)
def test_every_seek_input_moves_the_one_target(playing, name):
    window, fake, _ = playing
    window.seek.setEnabled(True)
    press(window, K.Key_Right)
    act, target = INPUTS[name]
    act(window)
    assert seeks(fake) == [('seek', 105.0, 'absolute+exact')] and window.shown_position() == target
    assert window.position == 100.0
    ends(window, fake)
    assert seeks(fake)[1:] == [('seek', target, 'absolute+exact')]
