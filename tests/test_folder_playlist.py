# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Design 11.2 (M2): a folder opens as a playlist of it and its subfolders,
scanned off the GUI thread, starting where the user is."""
import os
from pathlib import Path
import threading
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from luxacris import local_queue
from luxacris.local_library import Entry, Library
from luxacris.local_media import FolderListing, list_folder
from luxacris.local_queue import QueueFeature, Scan, find_folder, playlist_tree, scan_folder, start_index
from test_local_player import listed, loadfile, make_window, no_display_probe, wait_scan  # noqa: F401


def touch(path, size=100):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x' * size)
    return str(path)


def wait_for(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(10)
    return condition()


def names(paths, root):
    return [os.path.relpath(p, root) for p in paths]


@pytest.fixture
def library_tree(tmp_path):
    """Films/: two films, a Blu-ray folder, an image, seasons, extras and junk."""
    root = tmp_path / 'Films'
    for name in ('Film 10.mkv', 'Film 2.mkv', 'notes.txt', 'cover.jpg', 'Film 2.en.srt', '._Film 2.mkv'):
        touch(root / name)
    touch(root / 'Concert.iso')
    touch(root / 'Show' / 'Season 10' / 'S10E01.mkv')
    touch(root / 'Show' / 'Season 2' / 'S02E02.mkv')
    touch(root / 'Show' / 'Season 2' / 'S02E01.mkv')
    touch(root / 'Show' / 'Season 2' / 'Extras' / 'Making of.mp4')
    touch(root / 'Show' / 'Pilot.mkv')
    touch(root / 'Movie (2024)' / 'BDMV' / 'index.bdmv')
    touch(root / 'Movie (2024)' / 'BDMV' / 'STREAM' / '00800.m2ts')
    for junk in ('$RECYCLE.BIN', 'System Volume Information', '.thumbnails', '@eaDir'):
        touch(root / junk / 'deleted.mkv')
    return root


# ---------------------------------------------------------------- the scan (pure)

def test_scan_orders_folder_by_folder_with_discs_as_one_item(library_tree):
    root = library_tree
    scan = scan_folder(root)
    assert names(scan.items, root) == [
        'Concert.iso', 'Film 2.mkv', 'Film 10.mkv',     # the folder's own videos and images, natural order
        'Movie (2024)',                                  # a Blu-ray folder: one item, not descended into
        os.path.join('Show', 'Pilot.mkv'),               # a subfolder's own videos before its subfolders
        os.path.join('Show', 'Season 2', 'S02E01.mkv'), os.path.join('Show', 'Season 2', 'S02E02.mkv'),
        os.path.join('Show', 'Season 2', 'Extras', 'Making of.mp4'),
        os.path.join('Show', 'Season 10', 'S10E01.mkv')]   # "Season 2" before "Season 10"
    assert scan.stopped == '' and scan.summary() == 'Folder · 9 videos in 5 folders'


@pytest.mark.skipif(os.name != 'nt', reason='Windows file attributes and junctions')
def test_scan_skips_hidden_and_system_entries_and_links(tmp_path):
    import ctypes
    import _winapi
    root = tmp_path / 'Root'
    keep = touch(root / 'a.mkv')
    hidden_file = touch(root / 'b.mkv')
    touch(root / 'Hidden' / 'c.mkv')
    touch(root / 'System' / 'd.mkv')
    ctypes.windll.kernel32.SetFileAttributesW(hidden_file, 0x2)
    ctypes.windll.kernel32.SetFileAttributesW(str(root / 'Hidden'), 0x2)
    ctypes.windll.kernel32.SetFileAttributesW(str(root / 'System'), 0x4)
    _winapi.CreateJunction(str(root), str(root / 'Loop'))   # a junction back to the root
    try:
        assert scan_folder(root).items == [keep]
    finally:
        for path in (hidden_file, root / 'Hidden', root / 'System'):
            ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x80)
        os.rmdir(root / 'Loop')


def fake_listing(tree, failing=()):
    """A listing over {folder: ([videos], [subfolders])}; folders in ``failing`` raise."""
    def listing(folder):
        if folder in failing:
            raise OSError('unreachable')
        videos, folders = tree.get(folder, ([], []))
        return FolderListing(videos=[os.path.join(folder, v) for v in videos],
                             folders=[os.path.join(folder, f) for f in folders])
    return listing


def test_scan_caps_and_unreadable_folders():
    root = os.path.abspath('/r')
    sub = [f'S{i}' for i in range(1, 6)]
    tree = {root: (['a.mkv', 'b.mkv'], sub)}
    tree.update({os.path.join(root, s): ([f'{s} e1.mkv', f'{s} e2.mkv'], []) for s in sub})
    full = scan_folder(root, fake_listing(tree))
    assert len(full.items) == 12 and full.folders == 6 and full.stopped == ''
    capped = scan_folder(root, fake_listing(tree), limit=5)
    assert len(capped.items) == 5 and capped.stopped == 'items'
    assert capped.summary() == 'Folder · 5 videos in 3 folders · stopped at 5'
    exact = scan_folder(root, fake_listing({root: (['a.mkv', 'b.mkv'], [])}), limit=2)
    assert exact.stopped == ''                          # nothing was left out
    folders = scan_folder(root, fake_listing(tree), max_folders=3)
    assert folders.folders == 3 and folders.stopped == 'folders' and len(folders.items) == 6
    assert folders.summary() == 'Folder · 6 videos in 3 folders · stopped after 3 folders'
    broken = scan_folder(root, fake_listing(tree, failing={os.path.join(root, 'S2')}))
    assert len(broken.items) == 10 and broken.stopped == ''   # an unreadable folder is skipped
    calls = []
    cancelled = scan_folder(root, fake_listing(tree), cancelled=lambda: calls.append(1) or len(calls) > 2)
    assert cancelled.stopped == 'cancelled' and cancelled.folders == 2
    assert scan_folder(root, fake_listing({}), limit=5).items == []
    assert Scan(root, [os.path.join(root, 'a.mkv')]).summary() == 'Folder · 1 video'


def test_list_folder_reports_a_disc_and_raises_for_missing(library_tree):
    assert list_folder(library_tree / 'Movie (2024)').disc
    assert not list_folder(library_tree / 'Show').disc
    with pytest.raises(OSError):
        list_folder(library_tree / 'missing')


# ---------------------------------------------------------------- where it starts

def entry(path, position=0.0, watched=False, updated=0.0):
    return Entry(path=path, size=100, position=position, duration=3000, watched=watched, updated=updated)


def test_start_index():
    items = [os.path.abspath(f'/s/e{i}.mkv') for i in range(1, 6)]
    by_key = lambda *entries: {local_queue.key(e.path): e for e in entries}  # noqa: E731
    assert start_index(items, {}) == 0
    # The most recently played half-watched item wins over earlier unwatched ones.
    entries = by_key(entry(items[0], watched=True, updated=2), entry(items[1], 600, updated=1),
                     entry(items[3], 120, updated=3))
    assert start_index(items, entries) == 3
    # A replaced file is skipped; e2 was played before e1 was finished: the one after e1.
    assert start_index(items, entries, valid=lambda p: p != items[3]) == 1
    # E05 sampled long ago, E01-E03 finished since: E04 is next, not E05.
    entries = by_key(entry(items[4], 300, updated=1), *(entry(items[i], watched=True, updated=2 + i) for i in range(3)))
    assert start_index(items, entries) == 3
    # The newest finished is the last: the first unwatched before it.
    entries = by_key(entry(items[4], watched=True, updated=9), entry(items[0], watched=True, updated=1))
    assert start_index(items, entries) == 1
    # Nothing half-watched: the first unwatched (no entry, or not finished).
    entries = by_key(entry(items[0], watched=True), entry(items[1], watched=True))
    assert start_index(items, entries) == 2
    entries = by_key(*(entry(p, watched=True) for p in items))
    assert start_index(items, entries) == 0                                   # all watched: the first


def test_playlist_tree_mirrors_the_folders(tmp_path):
    root = str(tmp_path / 'Show')
    page = lambda *parts: 'queue:' + '/'.join(os.path.normcase(p) for p in parts)  # noqa: E731
    one = [os.path.join(root, 'a.mkv'), os.path.join(root, 'b.mkv')]
    tree = playlist_tree(one)
    assert tree.key == 'queue' and tree.files == [(0, one[0]), (1, one[1])] and tree.folders == []
    assert playlist_tree([]).files == [] and playlist_tree([]).folders == []
    j = os.path.join
    items = [j(root, 'Pilot.mkv'), j(root, 'Season 1', 'e1.mkv'), j(root, 'Season 1', 'e2.mkv'),
             j(root, 'Season 1', 'Extras', 'x.mkv'), j(root, 'Specials', 'Disc', 'Bonus', 'b.mkv')]
    tree = playlist_tree(items)
    assert [i for i, _ in tree.files] == [0]
    season, specials = tree.folders
    assert (season.name, season.key, season.parent) == ('Season 1', page('Season 1'), 'queue')
    assert [i for i, _ in season.files] == [1, 2] and season.indexes() == [1, 2, 3]
    extras, = season.folders
    assert (extras.key, extras.parent, extras.files) == (page('Season 1', 'Extras'), page('Season 1'), [(3, items[3])])
    # A folder that only holds one folder is merged into it: no page with a single row.
    assert (specials.name, specials.key, specials.parent) == (j('Specials', 'Disc', 'Bonus'),
                                                              page('Specials', 'Disc', 'Bonus'), 'queue')
    assert find_folder(tree, page('Season 1', 'Extras')) is extras and find_folder(tree, 'queue:gone') is None
    # One folder spelled two ways (a playlist added to by hand) is one page, shown as first spelled.
    if os.name == 'nt':
        tree = playlist_tree([j(root, 'Season 1', 'a.mkv'), j(root.upper(), 'SEASON 1', 'b.mkv'), j(root, 'x.mkv')])
        assert [(f.name, len(f.files)) for f in tree.folders] == [('Season 1', 2)]
    if os.name == 'nt':   # no common folder: one branch per drive
        tree = playlist_tree(['C:\\a\\x.mkv', 'D:\\b\\y.mkv'])
        assert [f.name for f in tree.folders] == ['C:\\a', 'D:\\b']


# ---------------------------------------------------------------- the window

def test_open_folder_resumes_the_half_watched_item(tmp_path, monkeypatch, library_tree):
    root = library_tree
    clock = iter(range(100, 200))
    library = Library(tmp_path / 'library.json', clock=lambda: next(clock))
    library.record(root / 'Film 2.mkv', 3000, 3000)                          # watched
    library.record(root / 'Show' / 'Season 2' / 'S02E01.mkv', 600, 3000)     # half-watched, older
    library.record(root / 'Show' / 'Pilot.mkv', 900, 3000)                   # half-watched, latest
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    feature = local_queue.queue_of(window)
    try:
        monkeypatch.setattr(local_app_dialog(), 'getExistingDirectory', lambda *a, **k: str(root))
        window.open_folder()
        wait_scan(window)
        pilot = str(root / 'Show' / 'Pilot.mkv')
        assert len(feature.queue) == 9 and loadfile(fake)[1] == pilot
        assert loadfile(fake)[4]['start'] == '900.0'                          # open_path resumes as usual
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        assert ('show-text', 'Folder · 9 videos in 5 folders\nResumed at 15:00 · Home: start over',
                4000) in fake.calls
        # The key named is the one bound now; none bound, no hint.
        for combo in list(window.keymap.bound['start_over']):
            window.keymap.remove('start_over', combo)
        feature.announce = [local_queue.key(pilot), 'Folder · 9 videos in 5 folders', 900]
        window._event({'event': 'file-loaded'})
        assert ('show-text', 'Folder · 9 videos in 5 folders\nResumed at 15:00', 4000) in fake.calls
        assert ('Playlist', '5/9', 'playlist-play', 'queue') in window.settings_menu.main_rows()
        # The Playlist page mirrors the folders: the opened folder's own items,
        # then a sub-page per subfolder, which says where the playing file is.
        menu = window.settings_menu
        names = lambda: [b.accessibleName() for b in menu.body.findChildren(QPushButton)]  # noqa: E731
        menu.open_page('queue')
        assert names()[:6] == ['Playlist', 'Concert.iso', 'Film 2.mkv', 'Film 10.mkv', 'Movie (2024)',
                               'Show Playing · 1/5']
        QTest.qWait(20)
        assert menu.focusWidget().accessibleName() == 'Show Playing · 1/5'
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName().startswith('Show ')).click()
        show = 'queue:' + os.path.normcase('Show')
        assert menu.page == show and names() == ['Show', 'Pilot.mkv', 'Season 2 3 videos', 'Season 10 1 video']
        QTest.qWait(20)
        assert menu.focusWidget().accessibleName() == 'Pilot.mkv'
        menu.options(show + '/' + os.path.normcase('Season 2'))
        assert names() == ['Season 2', 'S02E01.mkv', 'S02E02.mkv', 'Extras 1 video']
        QTest.keyClick(menu, Qt.Key.Key_Left)   # back up the tree
        assert menu.page == show
        QTest.keyClick(menu, Qt.Key.Key_Escape)
        assert menu.page == 'queue'
        menu.hide()
        # Nothing half-watched: the first unwatched after the newest finished (S02E01).
        library.record(root / 'Show' / 'Pilot.mkv', 3000, 3000)
        library.record(root / 'Show' / 'Season 2' / 'S02E01.mkv', 3000, 3000)
        window.open_path(root)
        wait_scan(window)
        assert window.local_path == str(root / 'Show' / 'Season 2' / 'S02E02.mkv')
    finally:
        window.close()


def local_app_dialog():
    from luxacris import local_app
    return local_app.QFileDialog


def test_folder_with_subtitles_and_without_videos(tmp_path, monkeypatch, library_tree):
    root = library_tree
    empty = tmp_path / 'Empty'
    touch(empty / 'readme.txt')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_paths([str(empty)])
        wait_scan(window)
        assert loadfile(fake) is None and 'No video files' in window.error_banner.text()
        subtitle = touch(tmp_path / 'extra.srt')
        window.open_paths([str(root / 'Show'), subtitle])       # a drop of a folder with a subtitle
        wait_scan(window)
        assert loadfile(fake)[1] == str(root / 'Show' / 'Pilot.mkv')
        assert window._pending_subtitles == [subtitle]
        window.open_forwarded([str(root / 'Show' / 'Season 2')])  # Explorer's "Open with" on a folder
        wait_scan(window)
        assert loadfile(fake)[1] == str(root / 'Show' / 'Season 2' / 'S02E01.mkv')
        assert len(local_queue.queue_of(window).queue) == 3
    finally:
        window.close()


class Gate:
    """scan_folder held on the worker thread until released."""

    def __init__(self, monkeypatch):
        self.events = {}
        self.threads = []
        real = local_queue.scan_folder

        def scan(root, *args, **kwargs):
            self.threads.append(threading.current_thread())
            self.events.setdefault(os.path.normcase(str(root)), threading.Event()).wait(5)
            return real(root, *args, **kwargs)
        monkeypatch.setattr(local_queue, 'scan_folder', scan)

    def release(self, root):
        self.events.setdefault(os.path.normcase(str(root)), threading.Event()).set()


def scans_delivered(monkeypatch):
    """The threads that took each scan's result (applied there, or dropped)."""
    delivered = []
    real = QueueFeature._scanned
    monkeypatch.setattr(QueueFeature, '_scanned', lambda self, job, result: (
        delivered.append(threading.current_thread()), real(self, job, result)))
    return delivered


def test_a_slow_scan_never_blocks_and_stale_results_are_dropped(tmp_path, monkeypatch, library_tree):
    root = library_tree
    gate = Gate(monkeypatch)
    applied = scans_delivered(monkeypatch)
    monkeypatch.setattr(local_queue, 'SCANNING_MS', 10)
    window, fake = make_window(tmp_path, monkeypatch)
    feature = local_queue.queue_of(window)
    try:
        window.open_path(root)                     # returns at once: the scan waits on its thread
        assert feature.job is not None and loadfile(fake) is None
        # said on the home page, where it was opened (mpv's OSD is not on screen there)
        assert wait_for(lambda: window.home.message_text() == 'Scanning folder…')
        assert feature.job is not None
        # Another file opened meanwhile wins; the scan's late result is dropped.
        film = str(root / 'Film 10.mkv')
        window.open_path(film)
        assert feature.job is None and ('show-text', '', 1) in fake.calls and window.home.message_text() == ''
        gate.release(root)
        assert wait_for(lambda: len(applied) == 1)   # delivered, and dropped
        # The film brought its own folder's videos, not the scan's.
        assert loadfile(fake)[1] == film and film in feature.queue.items
        assert {os.path.dirname(p) for p in feature.queue.items} == {str(root)}
        # A second folder replaces the first one still scanning.
        window.open_path(root / 'Show')
        window.open_path(root / 'Show' / 'Season 2')
        gate.release(root / 'Show' / 'Season 2')
        wait_scan(window)
        assert loadfile(fake)[1] == str(root / 'Show' / 'Season 2' / 'S02E01.mkv')
        gate.release(root / 'Show')
        assert wait_for(lambda: len(applied) == 3)
        assert loadfile(fake)[1] == str(root / 'Show' / 'Season 2' / 'S02E01.mkv') and len(feature.queue) == 3
        # Scans ran on worker threads; their results were applied on the GUI thread.
        assert gate.threads and threading.main_thread() not in gate.threads
        assert applied and all(thread is threading.main_thread() for thread in applied)
    finally:
        for event in gate.events.values():
            event.set()
        window.close()


def test_closing_the_window_drops_a_running_scan(tmp_path, monkeypatch, library_tree):
    root = library_tree
    gate = Gate(monkeypatch)
    delivered = scans_delivered(monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch)
    feature = local_queue.queue_of(window)
    try:
        window.open_path(root)
        job = feature.job
        before = list(feature.queue.items)
        window.close()
        assert feature.job is None and job.cancel.is_set()
        gate.release(root)
        assert wait_for(lambda: len(delivered) == 1)   # the result arrived, and was dropped
        assert loadfile(fake) is None and feature.queue.items == before
    finally:
        for event in gate.events.values():
            event.set()
        window.close()


def test_up_next_and_close_file_never_take_over_a_running_scan(tmp_path, monkeypatch, library_tree):
    """The folder the user just opened plays: a running Up next countdown ends,
    none starts while the scan runs, and Close file backs out of the folder."""
    root = library_tree
    gate = Gate(monkeypatch)
    delivered = scans_delivered(monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch)
    feature = local_queue.queue_of(window)
    try:
        window.open_path(root / 'Show' / 'Season 2' / 'S02E01.mkv')
        listed(window)                              # its folder is the playlist (listed off the GUI thread)
        window.display.end_reached(True)            # at its end: Up next counts down
        window._start_up_next()
        assert str(window.up_next_target) == str(root / 'Show' / 'Season 2' / 'S02E02.mkv')
        window.open_path(root)
        assert window.up_next_target is None and feature.job is not None
        window._start_up_next()                     # the playing file ended meanwhile
        assert window.up_next_target is None
        job = feature.job
        window.close_file()
        assert feature.job is None and job.cancel.is_set()
        fake.clear()
        count = len(delivered)
        gate.release(root)
        assert wait_for(lambda: len(delivered) == count + 1)
        # The scan's result is dropped: the playlist is still the episode's own folder.
        assert loadfile(fake) is None and feature.queue.items == [str(root / 'Show' / 'Season 2' / name)
                                                                  for name in ('S02E01.mkv', 'S02E02.mkv')]
    finally:
        for event in gate.events.values():
            event.set()
        window.close()


def test_playlist_pages_follow_the_playlist(tmp_path, monkeypatch, library_tree):
    """A folder page re-renders when the playlist or the playing file changes,
    and a folder gone from it shows the top page (with its own back row)."""
    root = library_tree
    window, fake = make_window(tmp_path, monkeypatch)
    feature = local_queue.queue_of(window)
    menu = window.settings_menu
    names = lambda: [b.accessibleName() for b in menu.body.findChildren(QPushButton)]  # noqa: E731
    try:
        window.open_path(root / 'Show')
        wait_scan(window)
        menu.options('queue')                        # its rows register the folder pages
        menu.options('queue:' + os.path.normcase('Season 2'))
        assert names()[:3] == ['Season 2', 'S02E01.mkv', 'S02E02.mkv']
        checked = lambda: [b.accessibleName() for b in menu.body.findChildren(QPushButton)  # noqa: E731
                           if b.accessibleName().endswith('.mkv') and b.property('marked')]   # the playing one (its play glyph)
        assert checked() == []                       # Show\Pilot.mkv plays
        window.open_path(root / 'Show' / 'Season 2' / 'S02E02.mkv')
        menu.refresh_values()
        assert checked() == ['S02E02.mkv']
        feature.set_queue([str(root / 'Film 2.mkv')])   # the folder is no longer in the playlist
        menu.refresh_values()
        assert menu.page == 'queue' and names()[:2] == ['Playlist', 'Film 2.mkv']
    finally:
        menu.hide()
        window.close()


def test_playlist_page_switches(tmp_path, monkeypatch, library_tree):
    window, fake = make_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        menu.open_page('queue')
        click = lambda name: next(b for b in menu.body.findChildren(QPushButton)  # noqa: E731
                                  if b.accessibleName() == name).click()
        click('Play the next file automatically on')
        assert window.autoplay_next is False and window.settings.value('library/autoplay') in (False, 'false')
        assert menu.page == 'queue'
        click('Play the next file automatically off')
        assert window.autoplay_next is True
        opened = []
        monkeypatch.setattr(type(window), 'open_folder', lambda self: opened.append(True))
        click('Open folder…')
        assert opened == [True] and not menu.isVisible()
    finally:
        menu.hide()
        window.close()
