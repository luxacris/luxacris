# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Opening a file never looks at the disk on the GUI thread (design 11.34): every way a file opens, on a
drive that sleeps and on a share that does not answer (tests/slow_files.py), with the open's own thread
as the player runs it (PlayerWindow.OPEN_WORKER); a stale answer never undoes a newer open, an error
says why, the window says it is opening, and opening something else cancels it. Fake mpv."""
import os
import threading
import time

import pytest
from PySide6.QtCore import QMimeData, QPointF, QSettings, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest

from luxacris import local_queue
from luxacris.app import PlayerWindow
from luxacris.backend import MpvBackend
from luxacris.local_library import Library
from disc_fixtures import write_bdmv
from slow_files import SlowFolder
from test_local_disc import PLAYLISTS
from test_local_player import AUDIO, Fake, load, loadfile, make_window, no_display_probe, qapp  # noqa: F401

DELAY = 0.05        # s each look at the slow folder takes (a real sleeping drive or dead share: seconds)


@pytest.fixture(autouse=True)
def open_worker(monkeypatch):
    monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', True)


def films(folder):
    """A season of three episodes with a subtitle, a Blu-ray folder and a disc image."""
    season = folder / 'Show' / 'Season 1'
    season.mkdir(parents=True)
    for n in (1, 2, 3):
        (season / f'Show S01E0{n}.mkv').write_bytes(b'\x1a\x45\xdf\xa3' + bytes(400))
    (season / 'Show S01E01.en.srt').write_text('1\n00:00:00,000 --> 00:00:01,000\nHi\n', encoding='utf-8')
    write_bdmv(folder / 'Disc', PLAYLISTS, name='The Disc')
    (folder / 'Film.iso').write_bytes(bytes(70000) + b'BDMV')
    return season


def episode(season, n):
    return season / f'Show S01E0{n}.mkv'


def settle(window, timeout=10):
    """Until the open, the folder listing and Next/Previous are all found."""
    deadline = time.monotonic() + timeout
    queue = local_queue.queue_of(window)

    def busy():
        opener = getattr(window, '_opener', None)     # (none in a build that opened on the GUI thread)
        return ((opener is not None and opener.pending is not None)
                or getattr(window, '_neighbor_waiting', None) is not None
                or (queue is not None and (queue.listing is not None or queue.job is not None)))
    while time.monotonic() < deadline:
        if not busy():
            QTest.qWait(20)      # what the last answer started
            if not busy():
                saves_done(window, max(0.1, deadline - time.monotonic()))
                return
        QTest.qWait(5)
    raise AssertionError('the open never finished')


def saves_done(window, timeout=10):
    """Until the window's saving thread has done what was queued (local_open.Saver)."""
    saver = getattr(window, '_saver', None)
    if saver is None or saver.inline:
        return
    if hasattr(saver, 'run'):
        saver.run(lambda: None).result(timeout)
    else:                                       # a build whose saver runs only saves
        QTest.qWait(1000)


def loaded(window, fake):
    """mpv's answer to the loadfile (fake): the file plays."""
    load(window, fake, None, open=False)


def drop(window, paths):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    event = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier)
    window.dropEvent(event)


ROUTES = ['open file', 'recent list', 'drop with subtitles', 'command line', 'next file', 'up next',
          'disc folder', 'disc image', 'folder', 'hand-off']


@pytest.mark.parametrize('network', [False, True], ids=['sleeping drive', 'share'])
@pytest.mark.parametrize('route', ROUTES)
def test_no_open_looks_at_the_disk_on_the_gui_thread(tmp_path, monkeypatch, route, network):
    """Every way a file opens: the GUI thread never touches the slow folder (on the old code each open
    looked 4-7 times: the file, its folder for Next and Previous, a disc's titles and name, the image)."""
    slow_root = tmp_path / 'slow'
    season = films(slow_root)
    library = Library(tmp_path / 'library.json')
    library.record(episode(season, 1), 300.0, 2000.0, external_subs=[str(season / 'Show S01E01.en.srt')])
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    try:
        if route in ('next file', 'up next'):
            window.open_path(episode(season, 1))
            settle(window)
            loaded(window, fake)
            settle(window)
        with SlowFolder(slow_root, delay=DELAY, network=network) as slow:
            if route == 'open file':
                monkeypatch.setattr(local_app_dialog(), 'getOpenFileName', lambda *a, **k: (str(episode(season, 2)), ''))
                window.open_file()
            elif route == 'recent list':
                window.home.openRequested.emit(str(episode(season, 1)))
            elif route == 'drop with subtitles':
                drop(window, [episode(season, 1), season / 'Show S01E01.en.srt'])
            elif route == 'command line':
                window.open_paths([str(episode(season, 1))])
                local_queue.queue_of(window).begin_batch()
            elif route == 'hand-off':
                window.open_forwarded([str(episode(season, 2))])
            elif route == 'next file':
                window.play_neighbor(1)
            elif route == 'up next':
                window.autoplay_next = True
                window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
            elif route == 'disc folder':
                window.open_path(slow_root / 'Disc')
            elif route == 'disc image':
                window.open_path(slow_root / 'Film.iso')
            elif route == 'folder':
                window.open_path(season)
            settle(window)
            if route == 'up next':
                assert window.up_next_target == episode(season, 2)
                window.play_up_next()
                settle(window)
            assert loadfile(fake)[1] == expected(route, slow_root, season), 'the route opened another file'
            loaded(window, fake)
            settle(window)
        assert slow.calls, 'the open never looked at the folder'
        assert slow.on_gui_thread() == []
    finally:
        window.close()


def expected(route, root, season):
    """What each route's loadfile names."""
    if route == 'disc folder':
        return 'bd://mpls/800'                       # the disc's main title
    if route == 'disc image':
        return 'bd://'                               # an image's titles are mpv's to read
    second = route in ('open file', 'hand-off', 'next file', 'up next')
    return str(episode(season, 2 if second else 1))


def local_app_dialog():
    from luxacris import local_app
    return local_app.QFileDialog


def test_a_slow_answer_never_undoes_a_newer_open(tmp_path, monkeypatch):
    slow_root, fast = tmp_path / 'slow', tmp_path / 'fast'
    season, other = films(slow_root), films(fast)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        with SlowFolder(slow_root, delay=0.3):
            window.open_path(episode(season, 1))        # looked at for a while
            window.open_path(episode(other, 2))         # opened meanwhile: this one plays
            settle(window)
            QTest.qWait(400)                            # the first one's answer has come by now
            settle(window)
        assert [c[1] for c in fake.named('loadfile')] == [str(episode(other, 2))]
        assert window.local_path == str(episode(other, 2))
    finally:
        window.close()


def test_opening_another_closing_or_a_stream_cancels_an_open(tmp_path, monkeypatch):
    slow_root = tmp_path / 'slow'
    season = films(slow_root)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        with SlowFolder(slow_root, delay=0.2):
            window.open_path(episode(season, 1))
            assert window.opening() is not None and window.cursor().shape() == Qt.CursorShape.BusyCursor
            window.close_file()
            assert window.opening() is None and window.cursor().shape() != Qt.CursorShape.BusyCursor
            window.open_path(episode(season, 2))
            window.open_stream('https://example.invalid/live.m3u8')
            QTest.qWait(700)
        assert not [c for c in fake.named('loadfile') if c[1].endswith('.mkv')]
        assert window.local_path == ''
    finally:
        window.close()


def test_the_window_says_the_file_is_being_opened(tmp_path, monkeypatch):
    slow_root = tmp_path / 'slow'
    season = films(slow_root)
    window, fake = make_window(tmp_path, monkeypatch)
    said = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: said.append(text))
    try:
        with SlowFolder(slow_root, delay=0.25):
            window.open_path(episode(season, 1))
            QTest.qWait(local_open_ms() + 150)
            assert said[-1] == 'Opening Show S01E01.mkv…'
            settle(window)
        assert '' in said[said.index('Opening Show S01E01.mkv…'):]     # cleared when it opens
        assert loadfile(fake)[1] == str(episode(season, 1))
    finally:
        window.close()


def local_open_ms():
    from luxacris import player_source
    return player_source.OPENING_MS


def test_an_open_that_fails_says_why(tmp_path, monkeypatch):
    season = films(tmp_path / 'films')
    window, fake = make_window(tmp_path, monkeypatch)
    errors, offered = [], []
    monkeypatch.setattr(window, '_error', errors.append)
    monkeypatch.setattr(window, '_offer_remove', offered.append)
    real = os.stat
    unreachable = str(tmp_path / 'share' / 'Film.mkv')

    def stat(path, *args, **kwargs):
        if os.fspath(path) == unreachable:
            error = OSError(53, 'The network path was not found')
            raise error
        return real(path, *args, **kwargs)
    try:
        monkeypatch.setattr(os, 'stat', stat)
        window.open_path(unreachable)
        settle(window)
        assert errors == [f'Cannot open {unreachable}: The network path was not found'] and offered == []
        monkeypatch.setattr(os, 'stat', real)
        window.open_path(season / 'Gone.mkv')
        settle(window)
        assert errors[-1] == f'File not found: {season / "Gone.mkv"}' and offered == [str(season / 'Gone.mkv')]
        assert fake.named('loadfile') == []
    finally:
        window.close()


def test_subtitles_dropped_while_the_video_is_opened_go_to_it(tmp_path, monkeypatch):
    slow_root = tmp_path / 'slow'
    season = films(slow_root)
    srt = season / 'Show S01E01.en.srt'
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        with SlowFolder(slow_root, delay=0.1):
            window.open_path(episode(season, 1))
            window.open_paths([str(srt)])           # the video is still being looked at
            settle(window)
        loaded(window, fake)
        assert ('sub-add', str(srt), 'select') in fake.calls
    finally:
        window.close()


def test_the_youtube_window_looks_at_a_local_file_off_the_gui_thread(tmp_path, monkeypatch):
    qapp()
    monkeypatch.setattr(MpvBackend, 'start', lambda *a, **k: None)
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat))
    fake = Fake()
    monkeypatch.setattr(window.backend, 'command', fake.command)
    folder = tmp_path / 'slow'
    folder.mkdir()
    film = folder / 'Film.mkv'
    film.write_bytes(b'\x1a\x45\xdf\xa3' + bytes(400))
    errors = []
    monkeypatch.setattr(window, '_error', errors.append)
    try:
        with SlowFolder(folder, delay=DELAY) as slow:
            window.url.setText(str(film))
            window.open_source()
            assert window.status.text() == 'Opening video…'
            settle(window)
        assert loadfile(fake)[1] == str(film) and slow.calls and slow.on_gui_thread() == []
        window.url.setText(str(folder / 'Gone.mkv'))
        window.open_source()
        settle(window)
        assert errors == ['Use an http(s) video URL or an existing local file.']
    finally:
        window.close()


def test_two_threads_saving_the_library_lose_nothing(tmp_path):
    """An open saves the file playing on its own thread while the GUI thread may save: each save is
    whole (Windows refuses to replace the store while another handle reads it)."""
    library = Library(tmp_path / 'library.json')
    files = [tmp_path / f'{n}.mkv' for n in range(80)]
    for f in files:
        f.write_bytes(b'x')

    def save(part):
        for f in part:
            library.record(f, 100.0, 1000.0)
    threads = [threading.Thread(target=save, args=(files[i::4],)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(library.entry(f) is not None for f in files)


def opened(fake):
    return [c[1] for c in fake.named('loadfile')]


def playing(window, fake, path):
    """`path` opened (being looked at, or loadfile sent), then mpv answers."""
    settle(window)
    assert window.local_path == str(path), opened(fake)
    loaded(window, fake)
    settle(window)


def test_a_next_pressed_before_another_open_never_opens_over_it(tmp_path, monkeypatch):
    slow_root, fast = tmp_path / 'slow', tmp_path / 'fast'
    season, other = films(slow_root), films(fast)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_path(episode(season, 1))
        playing(window, fake, episode(season, 1))
        with SlowFolder(slow_root, delay=0.3):
            window.play_neighbor(1)                 # Next from E01: its folder is being looked at
            window.open_path(episode(other, 1))     # the user opens another file meanwhile
            settle(window)
            QTest.qWait(800)                        # Next's answer has come by now
            settle(window)
        assert window.local_path == str(episode(other, 1))
        assert opened(fake)[-1] == str(episode(other, 1))
        assert str(episode(season, 2)) not in opened(fake)
    finally:
        window.close()


@pytest.mark.parametrize('when', ['while Next is found', 'while its file opens'])
def test_next_pressed_twice_goes_two_files_on(tmp_path, monkeypatch, when):
    slow_root = tmp_path / 'slow'
    season = films(slow_root)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_path(episode(season, 1))
        playing(window, fake, episode(season, 1))
        with SlowFolder(slow_root, delay=0.1):
            window.play_neighbor(1)
            if when == 'while its file opens':
                deadline = time.monotonic() + 10
                while window.opening() is None and time.monotonic() < deadline:
                    QTest.qWait(2)
                assert str(window.opening().path) == str(episode(season, 2))
            window.play_neighbor(1)
            settle(window)
        assert window.local_path == str(episode(season, 3))
        assert opened(fake)[1:] == [str(episode(season, 3))]     # E02 never opened over it
    finally:
        window.close()


def test_previous_and_a_playlist_file_look_off_the_gui_thread(tmp_path, monkeypatch):
    slow_root = tmp_path / 'slow'
    season = films(slow_root)
    playlist = slow_root / 'list.m3u'
    playlist.write_text('\n'.join(str(episode(season, n)) for n in (3, 1)) + '\n', encoding='utf-8')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_path(episode(season, 2))
        playing(window, fake, episode(season, 2))
        with SlowFolder(slow_root, delay=DELAY) as slow:
            window.play_neighbor(-1)
            playing(window, fake, episode(season, 1))
            window.open_path(playlist)
            playing(window, fake, episode(season, 3))       # the playlist's order
            window.play_neighbor(1)
            playing(window, fake, episode(season, 1))
        assert slow.calls and slow.on_gui_thread() == []
    finally:
        window.close()


def test_a_disc_title_or_an_edition_switch_looks_off_the_gui_thread(tmp_path, monkeypatch):
    from luxacris import local_disc
    from test_local_disc import EDITIONS, editions, shown
    slow_root = tmp_path / 'slow'
    season = films(slow_root)
    window, fake = make_window(tmp_path, monkeypatch)
    discs = local_disc.feature_of(window)
    try:
        window.open_path(slow_root / 'Disc')
        settle(window)
        load(window, fake, None, open=False, duration=7200.0)
        settle(window)
        window.open_path(episode(season, 1))
        playing(window, fake, episode(season, 1))
        editions(window, items=EDITIONS)
        window.open_path(slow_root / 'Disc')
        settle(window)
        load(window, fake, None, open=False, duration=7200.0)
        settle(window)
        with SlowFolder(slow_root, delay=DELAY) as slow:
            discs.select_title(5)
            settle(window)
            assert opened(fake)[-1] == 'bd://mpls/5'
            assert 'Title 00005.mpls · 10:00' not in shown(fake)       # once it has loaded
            load(window, fake, None, open=False, duration=600.0)
            settle(window)
            assert shown(fake)[-1] == 'Title 00005.mpls · 10:00'
            window.open_path(episode(season, 1))
            playing(window, fake, episode(season, 1))
            editions(window, items=EDITIONS)
            discs.select_edition(1)
            settle(window)
            assert loadfile(fake)[4]['edition'] == '1'
            load(window, fake, None, open=False)
            settle(window)
            assert shown(fake)[-1] == "Edition: Director's Cut"
        assert slow.calls and slow.on_gui_thread() == []
    finally:
        window.close()


def test_a_hand_off_batch_forgets_the_file_it_opened_for_a_moment(tmp_path, monkeypatch):
    """Explorer's processes race: E02 opens first, E01 joins and plays; E02's brief open leaves no
    Continue watching entry (the forget runs after the save of E02, on the saving thread)."""
    slow_root = tmp_path / 'slow'
    season = films(slow_root)
    library = Library(tmp_path / 'library.json')
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    # one selection: E01 joins E02's batch however long E02 takes to play (a loaded run: over BATCH_SECONDS)
    monkeypatch.setattr(local_queue, 'clock', lambda: 0.0)
    try:
        window.open_forwarded([str(episode(season, 2))])
        playing(window, fake, episode(season, 2))
        with SlowFolder(slow_root, delay=0.2) as slow:
            window.open_forwarded([str(episode(season, 1))])
            settle(window)
            saves_done(window)                              # the saves and the forget are done
        assert window.local_path == str(episode(season, 1))
        assert not library.knows(episode(season, 2)), 'the brief open was saved after it was forgotten'
        assert slow.on_gui_thread() == []
    finally:
        window.close()


@pytest.mark.parametrize('failure', ['not found', 'look raises'])
def test_an_open_that_fails_leaves_next_and_previous_on_the_open_file(tmp_path, monkeypatch, failure):
    """E02 opens (its Next and Previous being found on the slow folder), then a file that fails to open:
    that open dropped the refresh, so the buttons follow E02 again once it fails, not E01's."""
    from luxacris import local_open
    slow_root = tmp_path / 'slow'
    season = films(slow_root)
    gone = season / 'Show S01E07.mkv'
    window, fake = make_window(tmp_path, monkeypatch)
    monkeypatch.setattr(window, '_error', lambda message: None)
    monkeypatch.setattr(window, '_offer_remove', lambda path: None)
    if failure == 'look raises':
        real = local_open.find

        def find(request, library):
            if str(request.path) == str(gone):
                time.sleep(0.2)
                raise RuntimeError('the drive went away')
            return real(request, library)
        monkeypatch.setattr(local_open, 'find', find)
    try:
        window.open_path(episode(season, 1))
        playing(window, fake, episode(season, 1))
        assert not window.previous_button.isEnabled()          # E01: the first
        with SlowFolder(slow_root, delay=0.2):
            window.open_path(episode(season, 2))
            deadline = time.monotonic() + 10
            while window.local_path != str(episode(season, 2)) and time.monotonic() < deadline:
                QTest.qWait(2)
            assert window._neighbor_waiting is not None         # E02's buttons being found
            window.open_path(gone)
            settle(window)
        assert window.local_path == str(episode(season, 2))
        assert window.previous_button.isEnabled() and window.next_button.isEnabled()
    finally:
        window.close()


def test_an_open_whose_look_fails_says_why(tmp_path, monkeypatch):
    from luxacris import local_open
    season = films(tmp_path / 'films')
    window, fake = make_window(tmp_path, monkeypatch)
    errors = []
    monkeypatch.setattr(window, '_error', errors.append)

    def find(request, library):
        raise RuntimeError('the drive went away')
    monkeypatch.setattr(local_open, 'find', find)
    try:
        window.open_path(episode(season, 1))
        settle(window)
        assert window.opening() is None and window.cursor().shape() != Qt.CursorShape.BusyCursor
        assert errors == [f'Cannot open {episode(season, 1)}: the drive went away']
        assert fake.named('loadfile') == []
    finally:
        window.close()


def test_closing_the_youtube_window_drops_an_open(tmp_path, monkeypatch):
    qapp()
    monkeypatch.setattr(MpvBackend, 'start', lambda *a, **k: None)
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat))
    delivered = []
    window._opener.start('Film.mkv', lambda: time.sleep(0.2) or 'found', delivered.append)
    window.close()
    QTest.qWait(400)
    assert window._opener.pending is None and delivered == []


def test_a_save_waiting_behind_a_slow_one_is_replaced_by_the_newer_save(tmp_path):
    """A share that does not answer: Close waits for one save of the file, not every save queued."""
    from luxacris import local_open
    gate, records = threading.Event(), []

    class Slow:
        def record(self, path, position, duration):
            if not records:
                gate.wait(10)
            records.append((path, position))
            return position
    saver, library = local_open.Saver(), Slow()
    first = saver.save(library, ('a.mkv', 1.0, 9.0), {})
    time.sleep(0.05)                                   # the first one is being saved
    waiting = [saver.save(library, ('a.mkv', p, 9.0), {}) for p in (2.0, 3.0)]
    other = saver.save(library, ('b.mkv', 1.0, 9.0), {})
    last = saver.save(library, ('a.mkv', 4.0, 9.0), {})
    after = saver.run(lambda: list(records))
    gate.set()
    assert first.result(10) == 1.0 and [f.result(10) for f in waiting] == [3.0, 3.0]
    assert other.result(10) == 1.0 and last.result(10) == 4.0
    assert after.result(10) == [('a.mkv', 1.0), ('a.mkv', 3.0), ('b.mkv', 1.0), ('a.mkv', 4.0)]
