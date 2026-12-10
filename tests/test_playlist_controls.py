# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The playlist: a single file brings its folder, remove and move, shuffle,
repeat, and .m3u8 playlists (design 11.26)."""
import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton

from luxacris import local_queue
from luxacris.local_queue import PlayQueue, is_playlist, read_playlist, write_playlist
from test_local_player import listed, load, loadfile, make_window, media, no_display_probe, qapp, wait_scan  # noqa: F401
from test_local_queue import wait_for

K, M = Qt.Key, Qt.KeyboardModifier


def settle(window):
    """A playlist file is read, and a single file's folder listed, on worker threads."""
    wait_scan(window)
    listed(window)


def touch(path, size=100):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x' * size)
    return path


def names(menu):
    return [b.accessibleName() for b in menu.body.findChildren(QPushButton)]


def row(menu, name):
    return next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName().startswith(name))


# ---------------------------------------------------------------- pure parts

def test_m3u8_round_trip_keeps_relative_paths_relative(tmp_path):
    inside = touch(tmp_path / 'Show' / 'Season 1' / 'Ep 1.mkv')
    outside = touch(tmp_path / 'Other' / 'Film.mkv')
    playlist = tmp_path / 'Show' / 'Playlist.m3u8'
    write_playlist(playlist, [inside, outside])
    data = playlist.read_bytes()
    assert not data.startswith(b'\xef\xbb\xbf') and b'\r\n' not in data
    lines = data.decode('utf-8').splitlines()
    assert lines == ['#EXTM3U', os.path.join('Season 1', 'Ep 1.mkv'), str(outside)]
    assert read_playlist(playlist) == [str(inside), str(outside)]
    # The folder moves with its videos: the relative entry still finds them.
    moved = tmp_path / 'Moved'
    (tmp_path / 'Show').rename(moved)
    assert read_playlist(moved / 'Playlist.m3u8')[0] == str(moved / 'Season 1' / 'Ep 1.mkv')


def test_m3u8_reading_skips_comments_and_web_addresses(tmp_path):
    film = touch(tmp_path / 'Films' / 'Café (2019).mkv')
    playlist = tmp_path / 'Films' / 'list.m3u8'
    playlist.write_bytes('\ufeff#EXTM3U\r\n#EXTINF:120,Café\r\nCafé (2019).mkv\r\n\r\n'
                         'https://example.com/video.mp4\r\n"Café (2019).mkv"\r\n'
                         f'file:///{film.as_posix().replace(" ", "%20")}\r\n'.encode('utf-8'))
    assert read_playlist(playlist) == [str(film)] * 3
    assert is_playlist(playlist) and is_playlist('X.M3U') and not is_playlist(film)
    # .m3u8 is UTF-8 by name; an .m3u in the system code page still reads.
    bad = tmp_path / 'bad.m3u8'
    bad.write_bytes('Café.mkv\n'.encode('cp1252'))
    with pytest.raises(OSError):
        read_playlist(bad)
    legacy = tmp_path / 'Films' / 'old.m3u'
    legacy.write_bytes('Café (2019).mkv\n'.encode('cp1252'))
    assert read_playlist(legacy) == [str(film)]


def test_m3u8_round_trip_keeps_names_that_start_with_a_hash_or_a_space(tmp_path):
    films = [touch(tmp_path / name) for name in ('#01 Pilot.mkv', ' leading.mkv', 'b.mkv')]
    playlist = tmp_path / 'Playlist.m3u8'
    write_playlist(playlist, films)
    assert read_playlist(playlist) == [str(film) for film in films]


def test_a_file_url_on_localhost_is_a_local_path(tmp_path):
    film = touch(tmp_path / 'Film.mkv')
    playlist = tmp_path / 'list.m3u8'
    playlist.write_text(f'file://localhost/{film.as_posix()}\n', encoding='utf-8')
    assert read_playlist(playlist) == [str(film)]


def test_an_hls_playlist_is_one_video(tmp_path):
    folder = tmp_path / 'Recording'
    for n in range(3):
        touch(folder / f'seg{n:03}.ts')
    index = folder / 'index.m3u8'
    index.write_text('#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:6\n'
                     + ''.join(f'#EXTINF:6.0,\nseg{n:03}.ts\n' for n in range(3)) + '#EXT-X-ENDLIST\n',
                     encoding='utf-8')
    assert is_playlist(index) and local_queue.is_stream_playlist(index)
    assert not local_queue.is_file_playlist(index)
    assert local_queue.expand([index]) == [str(index)]
    films = tmp_path / 'films.m3u8'
    films.write_text(f'#EXTM3U\n{index}\n', encoding='utf-8')
    assert local_queue.is_file_playlist(films) and local_queue.expand([films]) == [str(index)]


def test_opening_an_hls_playlist_plays_it_as_one_video(tmp_path, monkeypatch, media):
    folder = tmp_path / 'Recording'
    touch(folder / 'seg000.ts')
    index = folder / 'index.m3u8'
    index.write_text('#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nseg000.ts\n#EXT-X-ENDLIST\n',
                     encoding='utf-8')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_path(index)
        settle(window)
        assert loadfile(fake)[1] == str(index)
    finally:
        window.close()


def test_queue_order_move_and_wrap(tmp_path):
    a, b, c = (touch(tmp_path / f'{n}.mkv') for n in 'abc')
    queue = PlayQueue([a, b, c])
    assert queue.neighbor(c, 1) is None and queue.neighbor(c, 1, wrap=True) == str(a)
    assert queue.neighbor(a, -1, wrap=True) == str(c)
    assert queue.neighbor(a, 1, order=[str(a), str(c), str(b)]) == str(c)
    assert queue.neighbor(b, 1, order=[str(a), str(c), str(b)]) is None
    assert queue.move(c, b) and queue.items == [str(a), str(c), str(b)]
    assert not queue.move(a, tmp_path / 'gone.mkv')
    alone = PlayQueue([a])
    assert alone.neighbor(a, 1, wrap=True) == str(a) and alone.neighbor(a, 1) is None


# ---------------------------------------------------------------- the window

def test_a_single_file_brings_its_folder_in_name_order(tmp_path, monkeypatch, media):
    folder, files = media
    touch(folder / 'Extras' / 'Making of.mkv')     # subfolders are not part of it
    touch(folder / 'notes.txt')
    window, fake = make_window(tmp_path, monkeypatch)
    queue = local_queue.queue_of(window)
    try:
        window.open_path(files['Ep 2.mkv'])
        settle(window)
        assert queue.queue.items == [str(files[n]) for n in ('Ep 1.mkv', 'Ep 2.mkv', 'Ep 10.mkv')]
        assert queue.queue.label(window.local_path) == '2/3'
        load(window, fake, files['Ep 2.mkv'], open=False)
        assert window.previous_button.isEnabled() and window.next_button.isEnabled()
        window.play_neighbor(1)
        assert loadfile(fake)[1] == str(files['Ep 10.mkv'])
        # A file of the playlist keeps it (a new order the user made stays).
        queue.move(files['Ep 10.mkv'], files['Ep 1.mkv'])
        window.open_path(files['Ep 1.mkv'])
        settle(window)
        assert queue.queue.items == [str(files[n]) for n in ('Ep 10.mkv', 'Ep 2.mkv', 'Ep 1.mkv')]
    finally:
        window.close()


def test_a_big_folder_gives_the_files_around_the_one_opened(tmp_path, monkeypatch):
    monkeypatch.setattr(local_queue, 'LIMIT', 10)
    files = [touch(tmp_path / 'Big' / f'Clip {n}.mkv') for n in range(1, 31)]
    window, fake = make_window(tmp_path, monkeypatch)
    queue = local_queue.queue_of(window)
    try:
        window.open_path(files[19])
        settle(window)
        assert queue.queue.items == [str(f) for f in files[14:24]]
        assert ('show-text', 'Playlist · 10 of 30 videos in this folder', 3000) in fake.calls   # cut: said
        window.open_path(files[29])                       # in it already
        settle(window)
        window.open_path(files[0])
        settle(window)
        assert queue.queue.items == [str(f) for f in files[:10]]
    finally:
        window.close()


def test_shuffle_follows_its_own_order_and_ends(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    queue = local_queue.queue_of(window)
    try:
        window.open_path(files['Ep 1.mkv'])
        settle(window)
        window.shuffler.seed(3)
        window.set_shuffle(True)
        order = queue.play_order()
        assert order[0] == str(files['Ep 1.mkv']) and sorted(order) == sorted(queue.queue.items)
        assert window.settings.value('queue/shuffle', False, bool) is True
        assert local_queue.target(window, 1) == Path(order[1])
        window.open_path(order[2])
        settle(window)
        assert local_queue.target(window, 1) is None      # played through: no folder order after it
        assert local_queue.target(window, -1) == Path(order[1])
        window.set_repeat('all')
        assert local_queue.target(window, 1) == Path(order[0])
        # A changed playlist keeps the order played so far; a new video joins it after
        # the file playing.
        queue.remove(order[1])
        assert queue.play_order() == [order[0], order[2]]
        extra = touch(folder / 'Ep 20.mkv')
        queue.add([str(extra)])
        assert queue.play_order()[:2] == [order[0], order[2]] and queue.play_order()[2] == str(extra)
        queue.toggle_shuffle()
        assert not window.shuffle and ('show-text', 'Shuffle off', 2000) in fake.calls
    finally:
        window.close()


def test_repeat_this_video_and_the_whole_playlist(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    queue = local_queue.queue_of(window)
    try:
        window.open_path(files['Ep 10.mkv'])
        settle(window)
        assert loadfile(fake)[4]['loop-file'] == 'no'
        load(window, fake, files['Ep 10.mkv'], open=False)
        assert local_queue.target(window, 1) is None                    # the last one, repeat off: no next
        window.set_repeat('all')
        assert local_queue.target(window, 1) == files['Ep 1.mkv']      # the last one: the first again
        window.set_repeat('one')
        assert ('loop-file', 'inf') in fake.sets()
        window.open_path(files['Ep 1.mkv'])
        settle(window)
        assert loadfile(fake)[4]['loop-file'] == 'inf'
        queue.cycle_repeat()
        queue.cycle_repeat()
        assert window.repeat == 'off' and ('show-text', 'Repeat: Off', 2000) in fake.calls
    finally:
        window.close()
    # Both are remembered.
    window, fake = make_window(tmp_path, monkeypatch, settings={'queue/repeat': 'all', 'queue/shuffle': True})
    try:
        queue = local_queue.queue_of(window)
        assert window.repeat == 'all' and window.shuffle
    finally:
        window.close()


def test_the_playlist_page_removes_moves_and_repeats(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    queue = local_queue.queue_of(window)
    menu = window.settings_menu
    try:
        window.open_path(files['Ep 1.mkv'])
        settle(window)
        load(window, fake, files['Ep 1.mkv'], open=False)
        menu.open_block('queue')
        assert names(menu)[:4] == ['Playlist', 'Ep 1.mkv', 'Ep 2.mkv', 'Ep 10.mkv']
        direct = Qt.FindChildOption.FindDirectChildrenOnly
        headings = [label.text() for label in menu.body.findChildren(QLabel, options=direct)]
        assert 'Playlist' not in headings       # the files' heading: only below a page's playlist
        assert 'Delete' in row(menu, 'Ep 2.mkv').toolTip()
        # Alt+Down moves the focused row down; the row keeps the focus.
        target = row(menu, 'Ep 1.mkv')
        target.setFocus()
        QTest.keyClick(target, K.Key_Down, M.AltModifier)
        assert queue.queue.items == [str(files[n]) for n in ('Ep 2.mkv', 'Ep 1.mkv', 'Ep 10.mkv')]
        assert names(menu)[1:4] == ['Ep 2.mkv', 'Ep 1.mkv', 'Ep 10.mkv']
        QTest.qWait(10)
        assert menu.focusWidget().accessibleName() == 'Ep 1.mkv'
        # Delete removes it (the file playing goes on).
        QTest.keyClick(menu.focusWidget(), K.Key_Delete)
        assert queue.queue.items == [str(files[n]) for n in ('Ep 2.mkv', 'Ep 10.mkv')]
        assert window.local_path == str(files['Ep 1.mkv'])
        # The right-click menu: Move up and Remove from playlist.
        shown = []
        monkeypatch.setattr(local_queue.QueueFeature, 'item_menu', staticmethod(
            lambda actions, point: shown.append([a.text() for a in actions.actions()])
            or next(a for a in actions.actions() if a.text().startswith('Move up')).trigger()))
        last = row(menu, 'Ep 10.mkv')
        last.customContextMenuRequested.emit(last.rect().center())
        assert shown == [['Play', 'Move up\tAlt+Up', 'Move down\tAlt+Down', 'Remove from playlist\tDel']]
        assert queue.queue.items == [str(files[n]) for n in ('Ep 10.mkv', 'Ep 2.mkv')]
        # A file gone since says so, and can still be removed.
        files['Ep 2.mkv'].unlink()
        menu.options('queue')
        for _ in range(300):    # looked up on a worker thread (check_found)
            if 'Ep 2.mkv Not found' in names(menu):
                break
            QTest.qWait(10)
        assert 'Ep 2.mkv Not found' in names(menu)
        # Repeat has its page; a pick stays there.
        row(menu, 'Repeat').click()
        assert menu.page == 'repeat'
        row(menu, 'The whole playlist').click()
        assert window.repeat == 'all' and menu.page == 'repeat'
        assert window.settings.value('queue/repeat') == 'all'
        menu.go_back()
        assert 'Repeat Playlist' in names(menu)
        row(menu, 'Shuffle').click()
        assert window.shuffle and 'Shuffle on' in names(menu)
        menu.hide()
    finally:
        window.close()


def test_the_playlist_page_undoes_its_last_remove(tmp_path, monkeypatch, media):
    """Remove on the Playlist page pins Undo remove under the rows (named, with its key): it, or
    Ctrl+Z, puts the video back in its place with the shuffled order and the playing file's place as
    they were. It goes once the playlist changes again or the menu closes."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, settings={'queue/shuffle': True})
    queue = local_queue.queue_of(window)
    menu = window.settings_menu
    ctrl_z = lambda: window.key_action(K.Key_Z, M.ControlModifier)     # noqa: E731
    pinned = lambda: [b for b in menu.footer.findChildren(QPushButton) if b.accessibleName().startswith('Undo remove')]  # noqa: E731
    try:
        window.open_path(files['Ep 1.mkv'])
        settle(window)
        load(window, fake, files['Ep 1.mkv'], open=False)
        items = list(queue.queue.items)
        order = list(queue.play_order())
        shuffled = (list(queue.order), queue._order_for)
        menu.open_block('queue')
        assert not pinned() and ctrl_z() is None
        target = row(menu, 'Ep 2.mkv')
        target.setFocus()
        QTest.keyClick(target, K.Key_Delete)
        assert str(files['Ep 2.mkv']) not in queue.queue.items
        undo, = pinned()
        assert undo.accessibleName() == 'Undo remove Ep 2.mkv' and undo.parentWidget() is menu.footer
        assert undo.isVisible() and menu.footer.isVisible()
        assert undo.toolTip() == 'Put Ep 2.mkv back in the playlist (Ctrl+Z)'
        ctrl_z()()
        assert queue.queue.items == items and queue.play_order() == order and queue.removed is None
        assert (queue.order, queue._order_for) == shuffled
        assert 'Ep 2.mkv' in names(menu) and not pinned()
        assert window.settings.value('queue/items') == queue.queue.dump() and ctrl_z() is None
        # The file playing: its place comes back too; the row's click undoes.
        row(menu, 'Ep 1.mkv').setFocus()
        QTest.keyClick(menu.focusWidget(), K.Key_Delete)
        assert queue.removed is not None
        menu.options('repeat')       # another page of the menu: not there, back on the Playlist's
        assert not queue.undo_offered() and ctrl_z() is None
        menu.options('queue')
        pinned()[0].click()
        assert queue.queue.items == items and queue.removed is None
        # Another change since: nothing to put back.
        row(menu, 'Ep 10.mkv').setFocus()
        QTest.keyClick(menu.focusWidget(), K.Key_Delete)
        queue.move(str(files['Ep 1.mkv']), str(files['Ep 2.mkv']))
        assert not queue.undo_offered() and ctrl_z() is None and not queue.put_back()
        # Closed menu: nothing to put back, also once it is open again.
        menu.options('queue')
        row(menu, 'Ep 1.mkv').setFocus()
        QTest.keyClick(menu.focusWidget(), K.Key_Delete)
        assert queue.undo_offered()
        menu.hide()
        assert not queue.undo_offered()
        menu.open_block('queue')
        assert not queue.undo_offered() and not pinned()
        menu.hide()
    finally:
        window.close()


def test_undo_remove_brings_back_the_next_button_and_the_rows_focus(tmp_path, monkeypatch, media):
    """Put back, the video is the console's Next again and its row has the menu's focus."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    queue = local_queue.queue_of(window)
    menu = window.settings_menu
    names_next = lambda name: wait_for(lambda: name in window.next_button.toolTip())   # noqa: E731
    try:
        window.open_path(files['Ep 1.mkv'])
        settle(window)
        load(window, fake, files['Ep 1.mkv'], open=False)
        assert names_next('Ep 2.mkv')
        menu.open_block('queue')
        target = row(menu, 'Ep 2.mkv')
        target.setFocus()
        QTest.keyClick(target, K.Key_Delete)
        assert names_next('Ep 10.mkv')
        row(menu, 'Ep 1.mkv').setFocus()
        assert queue.put_back()
        assert names_next('Ep 2.mkv')
        assert wait_for(lambda: menu.focusWidget() is row(menu, 'Ep 2.mkv'))
        menu.hide()
    finally:
        window.close()


def test_open_and_save_an_m3u8(tmp_path, monkeypatch, media):
    folder, files = media
    saved = tmp_path / 'Lists' / 'Evening'
    saved.parent.mkdir()
    window, fake = make_window(tmp_path, monkeypatch)
    queue = local_queue.queue_of(window)
    try:
        window.open_path(files['Ep 2.mkv'])
        settle(window)
        load(window, fake, files['Ep 2.mkv'], open=False)
        monkeypatch.setattr(local_queue.QueueFeature, 'ask_save_path', lambda self: str(saved))
        assert queue.save_playlist()
        written = saved.with_suffix('.m3u8')
        assert read_playlist(written) == queue.queue.items
        assert ('show-text', 'Playlist saved · Evening.m3u8', 3000) in fake.calls
        # Opening it (as a drop or Open file… would): its videos are the playlist, a gone one is said.
        files['Ep 10.mkv'].unlink()
        window.close_file()
        fake.clear()
        window.open_paths([str(written)])
        settle(window)
        assert queue.queue.items == [str(files[n]) for n in ('Ep 1.mkv', 'Ep 2.mkv')]
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'])
        load(window, fake, files['Ep 1.mkv'], open=False)
        assert any(c[:2] == ('show-text', 'Playlist · 2 videos · 1 not found') for c in fake.calls)
        # A playlist with nothing playable is an error, the playlist stays.
        empty = tmp_path / 'empty.m3u8'
        empty.write_text('#EXTM3U\nnothing.mkv\n', encoding='utf-8')
        window.open_path(empty)
        settle(window)
        assert 'No videos found from the playlist empty.m3u8 (1 not found)' in window.error_banner.text()
        assert len(queue.queue) == 2
    finally:
        window.close()


def test_removing_the_file_playing_keeps_next_in_the_playlist(tmp_path, monkeypatch):
    """A B C D playing B; C removed, then B (the playlist page, or the error
    banner's Remove): Next is D and Previous A from B's place, never the folder's C, and the
    playlist stays A D."""
    a, b, c, d = (touch(tmp_path / 'Show' / f'{n}.mkv') for n in 'ABCD')
    window, fake = make_window(tmp_path, monkeypatch)
    queue = local_queue.queue_of(window)
    try:
        window.open_path(b)
        settle(window)
        load(window, fake, b, open=False)
        assert queue.queue.items == [str(p) for p in (a, b, c, d)]
        queue.remove(str(c))
        window.remove_entry(str(b))                       # the banner's Remove takes the same path
        assert queue.queue.items == [str(a), str(d)]
        assert local_queue.target(window, 1) == d and local_queue.target(window, -1) == a
        assert 'D.mkv' in window.next_button.toolTip() and 'A.mkv' in window.previous_button.toolTip()
        fake.clear()
        window.play_neighbor(1)
        settle(window)
        assert loadfile(fake)[1] == str(d) and queue.queue.items == [str(a), str(d)]
        load(window, fake, d, open=False)
        assert queue.removed is None and local_queue.target(window, -1) == a
        # The file playing first, then its neighbour or an earlier video. Only
        # the file playing leaves a ghost, and later removes keep it in its place.
        for later, after, following, preceding in ((c, [a, d], d, a), (a, [c, d], c, None)):
            queue.set_queue([str(p) for p in (a, b, c, d)])
            window.open_path(b)
            settle(window)
            load(window, fake, b, open=False)
            queue.remove(str(b))
            queue.remove(str(later))
            assert queue.queue.items == [str(p) for p in after] and queue.removed[0] == local_queue.key(b)
            assert local_queue.target(window, 1) == following and local_queue.target(window, -1) == preceding
            fake.clear()
            window.play_neighbor(1)
            settle(window)
            assert loadfile(fake)[1] == str(following) and queue.queue.items == [str(p) for p in after]
        # Shuffled: the same, along the shuffled order.
        window.open_path(a)
        settle(window)
        queue.set_queue([str(p) for p in (a, b, c, d)])
        load(window, fake, b)
        window.shuffler.seed(1)
        window.set_shuffle(True)
        order = queue.play_order()
        queue.remove(str(b))
        after = [p for p in order if p != str(b)]
        assert queue.play_order() == after
        assert local_queue.target(window, 1) == (Path(after[0]) if len(after) else None)
    finally:
        window.close()


def test_playlists_that_list_themselves_or_each_other_end_there(tmp_path, monkeypatch):
    """No RecursionError; each list is followed once and what was skipped is said."""
    film = touch(tmp_path / 'Film.mkv')
    first, second = tmp_path / 'first.m3u8', tmp_path / 'second.m3u8'
    first.write_text('first.m3u8\nsecond.m3u8\n', encoding='utf-8')
    second.write_text('first.m3u8\nFilm.mkv\nhttps://example.com/a.m3u8\n', encoding='utf-8')
    read = local_queue.load_playlist(first)
    assert read.videos == [str(film)] and read.loops == 2 and read.web == 1 and read.missing == 0
    assert local_queue.expand([first, second]) == [str(film)]          # a drop of both
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_path(first)
        settle(window)
        load(window, fake, film, open=False)
        assert any(c[:2] == ('show-text', 'Playlist · 1 video · 2 playlists listed again · 1 web address skipped')
                   for c in fake.calls), [c for c in fake.calls if c[0] == 'show-text']
    finally:
        window.close()


def test_only_real_misses_are_not_found(tmp_path):
    """A folder entry expands, a duplicate and a file that is not a video are not 'not found'."""
    season = tmp_path / 'Season 1'
    one, two = touch(season / 'Ep 1.mkv'), touch(season / 'Ep 2.mkv')
    notes = touch(tmp_path / 'notes.txt')
    playlist = tmp_path / 'list.m3u8'
    playlist.write_text('Season 1\nSeason 1/Ep 1.mkv\nnotes.txt\nGone.mkv\nGone folder\n', encoding='utf-8')
    read = local_queue.load_playlist(playlist)
    assert read.videos == [str(one), str(two)] and read.missing == 2 and notes.exists()
    assert read.summary(2) == 'Playlist · 2 videos · 2 not found'


def test_the_folder_is_listed_off_the_gui_thread(tmp_path, monkeypatch):
    """A slow folder (a share) never holds up the open: the file plays as a playlist
    of one, the folder joins when listed; a playlist changed meanwhile wins. An .m3u8 is read
    on the worker thread too."""
    import threading
    import time
    files = [touch(tmp_path / 'Share' / f'Ep {n}.mkv') for n in (1, 2, 3)]
    gate = threading.Event()
    real = local_queue.list_folder

    def slow(folder, *args, **kwargs):
        gate.wait(5)
        return real(folder, *args, **kwargs)
    monkeypatch.setattr(local_queue, 'list_folder', slow)
    window, fake = make_window(tmp_path, monkeypatch)
    queue = local_queue.queue_of(window)
    try:
        started = time.monotonic()
        window.open_path(files[1])
        assert time.monotonic() - started < 1.0 and loadfile(fake)[1] == str(files[1])
        assert queue.queue.items == [str(files[1])] and queue.listing == str(files[1])
        gate.set()
        settle(window)
        assert queue.queue.items == [str(f) for f in files]
        # Changed before the listing came back: the user's playlist stays.
        gate.clear()
        other = touch(tmp_path / 'Elsewhere' / 'Film.mkv')
        window.open_path(other)
        queue.add([str(files[0])])
        gate.set()
        settle(window)
        assert queue.queue.items == [str(other), str(files[0])]
        # Closed before the listing came back: the folder does not fill the playlist.
        gate.clear()
        lone = touch(tmp_path / 'Closed' / 'A.mkv')
        touch(tmp_path / 'Closed' / 'B.mkv')
        window.open_path(lone)
        window.close_file()
        gate.set()
        settle(window)
        assert queue.queue.items == [str(lone)] and queue.listing is None
        # An .m3u8 is read on the worker thread: the open returns before it is read.
        playlist = tmp_path / 'list.m3u8'
        playlist.write_text('Share/Ep 3.mkv\n', encoding='utf-8')
        monkeypatch.setattr(local_queue, 'load_playlist', lambda path: (gate.wait(5), local_queue.PlaylistRead(
            [str(files[2])]))[1])
        gate.clear()
        window.open_path(playlist)
        assert queue.job is not None and queue.job.playlist
        gate.set()
        settle(window)
        assert queue.queue.items == [str(files[2])] and loadfile(fake)[1] == str(files[2])
    finally:
        gate.set()
        window.close()
