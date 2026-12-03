# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""WP-D navigation: play queue, multi-open, forwarded batches, seasons, home grouping."""
import json
import os
from pathlib import Path
import threading
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu, QPushButton

from luxacris import local_app, local_queue
from luxacris.local_app import LocalPlayerWindow, parse_arguments
from luxacris.local_library import Library
from luxacris.local_media import episode_code, season_info, season_neighbor, show_key
from luxacris.local_queue import PlayQueue, expand, group_recent, natural_order, next_episode
from luxacris.local_shell import OPEN_DIALOG
from test_local_player import (drop, listed, load, loadfile, make_window, media, no_display_probe, qapp,  # noqa: F401
                               wait_scan)

K, M = Qt.Key, Qt.KeyboardModifier


def touch(path, size=100):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x' * size)
    return path


@pytest.fixture
def show(tmp_path):
    """Show/Season 1 (2 episodes), Specials, Season 2 (empty), Season 3, plus another show."""
    root = tmp_path / 'TV' / 'Show'
    files = {
        's1e1': touch(root / 'Season 1' / 'Show S01E01.mkv'),
        's1e2': touch(root / 'Season 1' / 'Show S01E02.mkv'),
        'special': touch(root / 'Specials' / 'Show S00E01.mkv'),
        's3e1': touch(root / 'Season 3' / 'Show S03E01.mkv'),
        's3e2': touch(root / 'Season 3' / 'Show S03E02.mkv'),
        'other': touch(tmp_path / 'TV' / 'Other' / 'Season 2' / 'Other S02E01.mkv'),
    }
    (root / 'Season 2').mkdir()
    touch(root / 'Season 2' / 'notes.txt')
    return root, files


# ---------------------------------------------------------------- pure parts

def test_season_folder_names():
    assert season_info('Season 1') == ('', 1)
    assert season_info('Season 01 (2019)') == ('', 1)
    assert season_info('Staffel 2') == ('', 2) and season_info('Saison 3') == ('', 3)
    assert season_info('Temporada 4') == ('', 4) and season_info('Series 5') == ('', 5)
    assert season_info('S02') == ('', 2) and season_info('s7') == ('', 7)
    assert season_info('Show.Name.S02.2160p.UHD.BluRay.REMUX') == ('showname', 2)
    assert season_info('Show Name Season 3') == ('showname', 3)
    for name in ('Specials', 'Season 0', 'S00', 'Season 1 Extras', 'Movies', 'Saga Episode 4',
                 'Show S01E02', '2019', 'Series'):
        assert season_info(name) is None, name


def test_episode_codes_and_show_keys(tmp_path):
    assert episode_code('Show.S02E01.2160p.mkv') == 'S02E01'
    assert episode_code('show s1e5.mkv') == 'S01E05' and episode_code('Show 2x07.mkv') == 'S02E07'
    assert episode_code('Movie (2019).mkv') is None and episode_code('x264.mkv') is None
    a = tmp_path / 'Show' / 'Season 1' / 'a.mkv'
    b = tmp_path / 'Show' / 'Season 2' / 'b.mkv'
    assert show_key(a) == show_key(b) is not None
    flat = tmp_path / 'Flat'
    assert show_key(flat / 'Show S01E01.mkv') == show_key(flat / 'show.s01e02.mkv')
    assert show_key(flat / 'Show S01E01.mkv') != show_key(flat / 'Other S01E01.mkv')
    assert show_key(tmp_path / 'Movies' / 'Film (2019).mkv') is None


def test_season_neighbor_crosses_seasons_and_skips_specials(show):
    root, files = show
    assert season_neighbor(files['s1e1'], 1) == files['s1e2']           # within the folder first
    assert season_neighbor(files['s1e2'], 1) == files['s3e1']           # Season 2 is empty, Specials skipped
    assert season_neighbor(files['s3e1'], -1) == files['s1e2']          # backwards: the previous season's last
    assert season_neighbor(files['s1e1'], -1) is None
    assert season_neighbor(files['s3e2'], 1) is None                    # never into another show
    assert season_neighbor(files['special'], 1) is None                 # Specials are not a season
    assert next_episode(files['s1e2']) == (str(files['s3e1']), 'Next episode')
    assert next_episode(files['s3e2']) is None


def test_release_named_seasons_stay_within_their_show(tmp_path):
    a1 = touch(tmp_path / 'Show.Name.S01.2160p' / 'Show.Name.S01E01.mkv')
    a2 = touch(tmp_path / 'Show.Name.S02.1080p' / 'Show.Name.S02E01.mkv')
    touch(tmp_path / 'Another.Show.S02.2160p' / 'Another.Show.S02E01.mkv')
    assert season_neighbor(a1, 1) == a2 and season_neighbor(a2, -1) == a1


def test_play_queue_model(tmp_path):
    a, b, c = (touch(tmp_path / n) for n in ('a.mkv', 'b.mkv', 'c.mkv'))
    queue = PlayQueue([a, b, str(a).upper(), c])  # duplicates (case-insensitive on Windows) dropped
    assert len(queue) == (3 if os.name == 'nt' else 4)
    queue = PlayQueue([a, b, c])
    assert queue.index(b) == 1 and queue.index(tmp_path / 'x.mkv') is None
    assert queue.neighbor(a, 1) == str(b) and queue.neighbor(c, 1) is None and queue.neighbor(a, -1) is None
    assert queue.neighbor(a, 2) == str(c) and queue.neighbor(tmp_path / 'x.mkv', 1) is None
    b.unlink()
    assert queue.neighbor(a, 1) == str(c) and queue.neighbor(c, -1) == str(a)  # vanished files skipped
    assert queue.label(a) == '1/3' and queue.label(tmp_path / 'x.mkv') == '3 files'
    assert queue.add([a, tmp_path / 'd.mkv']) == 1
    assert PlayQueue.load(queue.dump()).items == queue.items
    assert PlayQueue.load('not json').items == [] and PlayQueue.load('{"a": 1}').items == []
    assert PlayQueue.load(json.dumps(['x', 3, None])).items == [os.path.abspath('x')]
    queue.remove(a)
    assert queue.index(a) is None
    monkey = PlayQueue(str(tmp_path / f'{i}.mkv') for i in range(local_queue.LIMIT + 5))
    assert len(monkey) == local_queue.LIMIT


def test_expand_and_natural_order(tmp_path):
    folder = tmp_path / 'Show'
    for name in ('Ep 10.mkv', 'Ep 2.mkv', 'notes.txt'):
        touch(folder / name)
    touch(folder / 'Sub' / 'Ep 3.mkv')  # subfolders too, after the folder's own videos
    single = touch(tmp_path / 'film.mkv')
    assert expand([folder, single, tmp_path / 'x.srt']) == [
        str(folder / 'Ep 2.mkv'), str(folder / 'Ep 10.mkv'), str(folder / 'Sub' / 'Ep 3.mkv'), str(single)]
    assert natural_order([str(folder / 'Ep 10.mkv'), str(single), str(folder / 'Ep 2.mkv')]) == [
        str(single), str(folder / 'Ep 2.mkv'), str(folder / 'Ep 10.mkv')]  # folder by folder


def test_group_recent_folds_a_shows_episodes(tmp_path, show):
    root, files = show
    clock = iter(range(100, 200))
    library = Library(tmp_path / 'library.json', clock=lambda: next(clock))
    film = touch(tmp_path / 'Movies' / 'Film.mkv')
    library.record(files['s1e1'], 3000, 3000)
    library.record(film, 600, 6000)
    library.record(files['s1e2'], 3000, 3000)
    library.record(files['other'], 100, 3000)
    groups = group_recent(library.recent(48), 12)
    assert [g.entry.path for g in groups] == [str(files['other']), str(files['s1e2']), str(film)]
    assert groups[1].members == [str(files['s1e2']), str(files['s1e1'])] and groups[2].show is None
    assert len(group_recent(library.recent(48), 2)) == 2


# ---------------------------------------------------------------- the window

def queue_of(window):
    return local_queue.queue_of(window)


def test_multi_open_builds_the_queue_and_next_uses_it_first(tmp_path, monkeypatch, media, show):
    folder, files = media
    root, episodes = show
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_paths([files['Ep 10.mkv'], episodes['s1e2'], files['Ep 1.mkv']])
        queue = queue_of(window)
        assert queue.queue.items == [str(files['Ep 10.mkv']), str(episodes['s1e2']), str(files['Ep 1.mkv'])]
        assert json.loads(window.settings.value('queue/items')) == queue.queue.items
        load(window, fake, files['Ep 10.mkv'], open=False)
        assert window.next_button.isEnabled() and 'Show S01E02.mkv' in window.next_button.toolTip()
        window.key_action(K.Key_N, M.ShiftModifier)()                      # queue, not the folder
        assert loadfile(fake)[1] == str(episodes['s1e2'])
        load(window, fake, episodes['s1e2'], open=False)
        window.key_action(K.Key_MediaNext, M.NoModifier)()
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'])
        load(window, fake, files['Ep 1.mkv'], open=False)
        fake.clear()
        window.play_neighbor(1)                                            # end of the queue: the folder
        assert loadfile(fake)[1] == str(files['Ep 2.mkv'].resolve())
        listed(window)
        # Not in the playlist: its folder becomes the playlist, in name order.
        assert queue.queue.items == [str(files[n].resolve()) for n in ('Ep 1.mkv', 'Ep 2.mkv', 'Ep 10.mkv')]
        load(window, fake, files['Ep 2.mkv'], open=False)
        window.play_neighbor(-1)
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'].resolve())

        # The menu: a Queue row after chapters, a page listing it.
        window.open_paths([files['Ep 10.mkv'], episodes['s1e2'], files['Ep 1.mkv']])
        window.open_path(files['Ep 1.mkv'])
        load(window, fake, files['Ep 1.mkv'], open=False)
        menu = window.settings_menu
        rows = [row[0] for row in menu.main_rows()]
        assert ('Playlist', '3/3', 'playlist-play', 'queue') in menu.main_rows()
        assert rows.index('Playlist') == rows.index('Subtitles') + 1 == rows.index('Video') - 1
        assert window.menu_block_buttons['queue'].accessibleName() == 'Playlist'
        menu.open_page('queue')
        names = [b.accessibleName() for b in menu.body.findChildren(QPushButton)]
        # Files from two folders: a sub-page per folder (the playlist mirrors them).
        season = os.path.join('TV', 'Show', 'Season 1')
        assert names == ['Playlist', f'{folder.name} Playing · 2/2', f'{season} 1 video',
                         'Add to playlist… Ctrl+Shift+O', 'Open playlist…', 'Save playlist…', 'Clear playlist',
                         'Shuffle off', 'Repeat Off', 'Play the next file automatically on',
                         'Continue into the next season folder on']
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName().startswith(folder.name)).click()
        names = [b.accessibleName() for b in menu.body.findChildren(QPushButton)]
        assert names == [folder.name, 'Ep 10.mkv', 'Ep 1.mkv']
        fake.clear()
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == 'Ep 10.mkv').click()
        assert loadfile(fake)[1] == str(files['Ep 10.mkv']) and not menu.isVisible()
        menu.open_page('queue')
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == 'Clear playlist').click()
        assert len(queue.queue) == 0 and menu.page == 'queue'
        assert ('Playlist', 'Empty', 'playlist-play', 'queue') in menu.main_rows()   # always shown
        names = [b.accessibleName() for b in menu.body.findChildren(QPushButton)]
        assert names[1:3] == ['Open folder…', 'Add to playlist… Ctrl+Shift+O']
        menu.hide()
    finally:
        window.close()


def test_queue_persists_across_windows(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        drop(window, [files['Ep 2.mkv'], files['Ep 1.mkv']])               # a drop of several: a queue too
        assert queue_of(window).queue.items == [str(files['Ep 2.mkv']), str(files['Ep 1.mkv'])]
    finally:
        window.close()
    other = tmp_path / 'other'
    other.mkdir()
    settings = {'queue/items': window.settings.value('queue/items')}
    window, fake = make_window(other, monkeypatch, settings)
    try:
        assert queue_of(window).queue.items == [str(files['Ep 2.mkv']), str(files['Ep 1.mkv'])]
    finally:
        window.close()


def test_one_folder_is_a_playlist_and_folders_among_several_expand(tmp_path, monkeypatch, media):
    folder, files = media
    film = touch(tmp_path / 'Film.mkv')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        assert window.open_paths([folder]) is True
        wait_scan(window)
        assert queue_of(window).queue.items == [str(files[n]) for n in ('Ep 1.mkv', 'Ep 2.mkv', 'Ep 10.mkv')]
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'])
        window.open_paths([film, folder])
        wait_scan(window)
        assert queue_of(window).queue.items == [str(film), *(str(files[n]) for n in ('Ep 1.mkv', 'Ep 2.mkv',
                                                                                      'Ep 10.mkv'))]
        assert loadfile(fake)[1] == str(film)
    finally:
        window.close()


def test_folders_among_several_paths_are_expanded_off_the_gui_thread(tmp_path, monkeypatch, media):
    folder, files = media
    film = touch(tmp_path / 'Film.mkv')
    subtitle = touch(tmp_path / 'Film.srt')
    threads, expand = [], local_queue.expand

    def recording(paths, *args, **kwargs):
        threads.append(threading.current_thread() is threading.main_thread())
        return expand(paths, *args, **kwargs)
    monkeypatch.setattr(local_queue, 'expand', recording)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        assert window.open_paths([folder, film, subtitle]) is True
        wait_scan(window)
        assert threads and not any(threads)
        assert queue_of(window).queue.items[-1] == str(film) and loadfile(fake)[1] == str(files['Ep 1.mkv'])
        assert window._pending_subtitles == [str(subtitle)]
        # A folder handed off during a batch of files opens on its own, expanded off the GUI thread too.
        threads.clear()
        queue = queue_of(window)
        queue.batch = local_queue.Batch(local_queue.clock(), [str(film)], {})
        assert queue.join([str(folder)]) is False
        assert threads == []
    finally:
        window.close()


def test_up_next_follows_the_queue_then_the_next_season(tmp_path, monkeypatch, show):
    root, episodes = show
    monkeypatch.setattr(LocalPlayerWindow, 'UP_NEXT_SECONDS', 0)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, episodes['s1e2'])
        window.position = 999.5
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        QTest.qWait(30)
        assert loadfile(fake)[1] == str(episodes['s3e1'])                  # across seasons
        load(window, fake, episodes['s3e1'], open=False)
        assert window.previous_button.isEnabled() and 'Show S01E02.mkv' in window.previous_button.toolTip()
        # Seasons off (the Playlist page's switch): the folder only.
        menu = window.settings_menu
        menu.open_page('queue')
        next(b for b in menu.body.findChildren(QPushButton)
             if b.accessibleName() == 'Continue into the next season folder on').click()
        assert window.settings.value('library/seasons') in (False, 'false') and menu.page == 'queue'
        assert any(b.accessibleName() == 'Continue into the next season folder off'
                   for b in menu.body.findChildren(QPushButton))
        menu.hide()
        assert not window.previous_button.isEnabled()
        assert window.previous_button.toolTip() == window.previous_button.accessibleName() == 'No previous file'
        load(window, fake, episodes['s3e2'])
        fake.clear()
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert not window.up_next_active()
        window.play_neighbor(1)
        assert ('show-text', 'No next file', 2000) in fake.calls
    finally:
        window.close()


def test_forwarded_files_close_together_join_one_sorted_queue(tmp_path, monkeypatch, media):
    folder, files = media
    now = [100.0]
    monkeypatch.setattr(local_queue, 'clock', lambda: now[0])
    raised = []
    window, fake = make_window(tmp_path, monkeypatch)
    monkeypatch.setattr(LocalPlayerWindow, '_bring_to_front', lambda self: raised.append(True))
    subtitle = folder / 'Ep 1.en.srt'
    try:
        # Explorer: one process per selected file, arriving in any order.
        window.open_forwarded([str(files['Ep 10.mkv'])])
        assert loadfile(fake)[1] == str(files['Ep 10.mkv'].resolve())
        load(window, fake, files['Ep 10.mkv'], open=False)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 3.0})
        now[0] += 0.3
        window.open_forwarded([str(files['Ep 2.mkv'])])
        now[0] += 0.3
        window.open_forwarded([str(files['Ep 1.mkv']), str(subtitle)])
        queue = queue_of(window).queue
        assert queue.items == [str(files[n]) for n in ('Ep 1.mkv', 'Ep 2.mkv', 'Ep 10.mkv')]
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'])                 # the selection's first file plays
        assert window._pending_subtitles == [str(subtitle)]
        # The file that played for a moment is not "Continue watching".
        assert window.library.entry(files['Ep 10.mkv']) is None
        assert len(raised) == 3
        # Later: a new selection replaces the queue.
        load(window, fake, files['Ep 1.mkv'], open=False)
        now[0] += 5
        window.open_forwarded([str(files['Ep 2.mkv'])])
        assert loadfile(fake)[1] == str(files['Ep 2.mkv'].resolve()) and len(queue_of(window).queue) == 3
        now[0] += 0.1
        window.open_forwarded([str(files['Ep 10.mkv'])])
        assert queue_of(window).queue.items == [str(files['Ep 2.mkv']), str(files['Ep 10.mkv'])]
        assert loadfile(fake)[1] == str(files['Ep 2.mkv'].resolve())       # already the first: no reload
    finally:
        window.close()


def test_a_known_file_opened_first_keeps_its_history(tmp_path, monkeypatch, media):
    folder, files = media
    now = [100.0]
    monkeypatch.setattr(local_queue, 'clock', lambda: now[0])
    library = Library(tmp_path / 'library.json')
    library.record(files['Ep 2.mkv'], 600, 3000)
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    try:
        window.open_forwarded([str(files['Ep 2.mkv'])])
        load(window, fake, files['Ep 2.mkv'], open=False, duration=3000)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 600.0})
        now[0] += 0.2
        window.open_forwarded([str(files['Ep 1.mkv'])])
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'])
        assert library.entry(files['Ep 2.mkv']).position == 600
    finally:
        window.close()


def watch(window, fake, path, seconds, duration=6000):
    """``path`` (already opened) loaded and played for ``seconds``, then saved."""
    load(window, fake, path, open=False, duration=duration)
    window._event({'event': 'property-change', 'name': 'time-pos', 'data': float(seconds)})
    window._record_current()


def test_a_subtitle_handed_over_first_waits_for_its_video(tmp_path, monkeypatch, media):
    """Watching film Y; Explorer hands over Ep 1.srt, then Ep 1.mkv. Y (which
    sorts first, and played only briefly) keeps its history and is not queued."""
    folder, files = media
    now = [100.0]
    monkeypatch.setattr(local_queue, 'clock', lambda: now[0])
    film = touch(tmp_path / 'Films' / 'Alpha.mkv')
    subtitle = folder / 'Ep 1.en.srt'
    subtitle.write_text('1\n00:00:01,000 --> 00:00:02,000\nHi\n')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_forwarded([str(film)])  # Y came by "Open with" too (its batch is long over)
        watch(window, fake, film, 4)
        now[0] += 60
        fake.clear()
        window.open_forwarded([str(subtitle)])
        assert not fake.named('sub-add') and loadfile(fake) is None   # waits for the selection's video
        now[0] += 0.4
        window.open_forwarded([str(files['Ep 1.mkv'])])
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'])
        assert window._pending_subtitles == [str(subtitle)] and not fake.named('sub-add')
        assert queue_of(window).queue.items in ([], [str(files['Ep 1.mkv'])])
        entry = window.library.entry(film)
        assert entry is not None and entry.position == 4
    finally:
        window.close()


def test_a_video_joining_never_adopts_the_file_already_playing(tmp_path, monkeypatch, media):
    """A hand-off that opened no video starts no batch: Ep 1 arriving next opens
    on its own instead of being queued after the stale (earlier-sorting) Y."""
    folder, files = media
    now = [100.0]
    monkeypatch.setattr(local_queue, 'clock', lambda: now[0])
    film = touch(tmp_path / 'Films' / 'Alpha.mkv')
    window, fake = make_window(tmp_path, monkeypatch)
    queue = queue_of(window)
    try:
        window.open_path(film)  # opened from the dialog: no batch
        watch(window, fake, film, 3)
        queue.opened([str(film)])  # a stale note of what opened last ...
        window.open_forwarded([str(folder / 'Missing.mkv')])
        assert queue.batch is None and queue.last_opened == []  # ... is not adopted
        now[0] += 0.3
        window.open_forwarded([str(files['Ep 1.mkv'])])
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'].resolve())
        assert window.library.entry(film).position == 3
        # The batch Ep 1 started forgets only files it opened itself.
        assert queue.batch.opened == {local_queue.key(files['Ep 1.mkv']): False}
    finally:
        window.close()


def test_subtitles_handed_over_alone_go_to_the_open_file(tmp_path, monkeypatch, media):
    folder, files = media
    now = [100.0]
    monkeypatch.setattr(local_queue, 'clock', lambda: now[0])
    monkeypatch.setattr(local_queue, 'BATCH_SECONDS', 0.1)
    subtitles = [folder / 'Ep 1.en.srt', folder / 'Ep 1.de.srt']
    for subtitle in subtitles:
        subtitle.write_text('1\n00:00:01,000 --> 00:00:02,000\nHi\n')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        fake.clear()
        window.open_forwarded([str(subtitles[0])])
        now[0] += 0.05
        window.open_forwarded([str(subtitles[1])])  # the same selection: waits with it
        QTest.qWait(200)
        assert not fake.named('sub-add')             # 0.1 s after the latest arrival only
        now[0] += 0.2
        assert wait_for(lambda: len(fake.named('sub-add')) == 2)
        assert loadfile(fake) is None and queue_of(window).batch is None
    finally:
        window.close()


def test_command_line_files_wait_for_mpv_and_join_hand_offs(tmp_path, monkeypatch, media):
    folder, files = media
    now = [100.0]
    monkeypatch.setattr(local_queue, 'clock', lambda: now[0])
    window, fake = make_window(tmp_path, monkeypatch, connect=False)
    try:
        window.open_paths([str(files['Ep 2.mkv'])])
        queue_of(window).begin_batch()
        now[0] += 3  # the window took a while to build ...
        queue_of(window).hold_batch()  # ... main: the event loop's first turn
        now[0] += 0.2
        window.open_forwarded([str(files['Ep 1.mkv'])])
        assert window.initial_source == str(files['Ep 1.mkv']) and loadfile(fake) is None
        from luxacris.backend import MpvBackend
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window._ready()
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'])
        assert queue_of(window).queue.items == [str(files['Ep 1.mkv']), str(files['Ep 2.mkv'])]
    finally:
        window.close()


def test_add_to_queue(tmp_path, monkeypatch, media):
    folder, files = media
    film = touch(tmp_path / 'Film.mkv')
    picked = []
    monkeypatch.setattr(local_app.QFileDialog, 'getOpenFileNames', lambda *a: (picked.pop(0), ''))
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        # On the home page Ctrl+Shift+O plays the files, queued.
        picked.append([str(files['Ep 2.mkv']), str(film)])
        window.key_action(K.Key_O, M.ControlModifier | M.ShiftModifier)()
        assert loadfile(fake)[1] == str(files['Ep 2.mkv'].resolve())
        assert queue_of(window).queue.items == [str(files['Ep 2.mkv']), str(film)]
        load(window, fake, files['Ep 2.mkv'], open=False)
        # Playing a file outside the queue: its folder becomes the playlist.
        window.open_path(files['Ep 10.mkv'])
        load(window, fake, files['Ep 10.mkv'], open=False)
        assert queue_of(window).queue.items == [str(files[n].resolve()) for n in ('Ep 1.mkv', 'Ep 2.mkv',
                                                                                    'Ep 10.mkv')]
        # The playing file taken out of it: Add to playlist starts a new one with it.
        queue_of(window).remove(files['Ep 10.mkv'])
        fake.clear()
        picked.append([str(folder)])
        menu = QMenu(window)
        window.context_actions(menu)
        next(a for a in menu.actions() if a.text() == 'Add to playlist…\tCtrl+Shift+O').trigger()
        menu.deleteLater()
        assert queue_of(window).queue.items == [str(files[n].resolve()) for n in ('Ep 10.mkv', 'Ep 1.mkv',
                                                                                    'Ep 2.mkv')]
        assert ('show-text', 'Added 2 to the playlist · 1/3', 2000) in fake.calls
        assert window.next_button.isEnabled() and 'Ep 1.mkv' in window.next_button.toolTip()
        picked.append([str(files['Ep 1.mkv'])])
        window.key_action(K.Key_O, M.ControlModifier | M.ShiftModifier)()
        assert ('show-text', 'Already in the playlist', 2000) in fake.calls
        picked.append([])
        window.key_action(K.Key_O, M.ControlModifier | M.ShiftModifier)()  # cancelled: nothing
    finally:
        window.close()


def test_open_dialog_flag_and_forwarded_request(tmp_path, monkeypatch):
    assert parse_arguments(['--open-dialog']).open_dialog and not parse_arguments([]).open_dialog
    opened = []
    monkeypatch.setattr(LocalPlayerWindow, 'open_file', lambda self: opened.append(True))
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_forwarded([OPEN_DIALOG])
        QTest.qWait(20)
        assert opened == [True] and loadfile(fake) is None
    finally:
        window.close()


def test_main_hands_the_open_dialog_request_to_a_running_window(monkeypatch):
    forwarded = []

    class Instance:
        def claim(self):
            return False

        def hand_off(self, paths):
            forwarded.append(paths)
            return True

    monkeypatch.setattr(local_app, 'LocalInstance', Instance)
    monkeypatch.setattr(local_app, 'set_app_id', lambda: None)
    qapp()
    assert local_app.main(['--open-dialog']) == 0
    assert forwarded == [[OPEN_DIALOG]]


# ---------------------------------------------------------------- home grouping

def wait_for(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(10)
    return condition()


def test_home_groups_a_show_and_offers_the_next_episode(tmp_path, monkeypatch, show):
    root, episodes = show
    clock = iter(range(100, 200))
    library = Library(tmp_path / 'library.json', clock=lambda: next(clock))
    film = touch(tmp_path / 'Movies' / 'Film.mkv')
    library.record(episodes['s1e1'], 3000, 3000)
    library.record(film, 600, 6000)
    library.record(episodes['s1e2'], 3000, 3000)    # watched: the row offers Season 3's first
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    home = window.home
    try:
        assert wait_for(lambda: home.list.item(0).data(Qt.ItemDataRole.UserRole) == str(episodes['s3e1']))
        assert [e.path for e in home.entries] == [str(episodes['s3e1']), str(film)]
        row = home.list.itemWidget(home.list.item(0))
        assert row.remaining.text() == 'Next episode'     # the row's name names the episode
        home.list.setCurrentRow(0)
        QTest.keyClick(home.list, K.Key_Return)
        assert loadfile(fake)[1] == str(episodes['s3e1'])
        window.close_file()
        # Remove: the show's row forgets all of its episodes.
        library.record(episodes['s1e2'], 3000, 3000)
        home.refresh()
        assert wait_for(lambda: home.list.item(0).data(Qt.ItemDataRole.UserRole) == str(episodes['s3e1']))
        home.list.setCurrentRow(0)
        QTest.keyClick(home.list, K.Key_Delete)
        assert [e.path for e in home.entries] == [str(film)]
        assert all(library.entry(episodes[k]) is None for k in ('s1e1', 's1e2', 's3e1'))
    finally:
        window.close()


def test_home_keeps_an_unfinished_episode_and_ignores_stale_lookups(tmp_path, monkeypatch, show):
    root, episodes = show
    library = Library(tmp_path / 'library.json')
    library.record(episodes['s1e2'], 600, 3000)
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    home = window.home
    try:
        assert [e.path for e in home.entries] == [str(episodes['s1e2'])]
        home._next_found(home.generation - 1, str(episodes['s1e2']), str(episodes['s3e1']), 'Next episode')
        QTest.qWait(30)
        assert home.list.item(0).data(Qt.ItemDataRole.UserRole) == str(episodes['s1e2'])
    finally:
        window.close()


def test_next_episode_lookups_share_one_worker(tmp_path, monkeypatch, show):
    """A hung share never piles up threads: one worker for every page, each
    page's latest request only; a page closed meanwhile gets nothing."""
    from luxacris import local_ui
    root, episodes = show
    library = Library(tmp_path / 'library.json')
    library.record(episodes['s1e2'], 3000, 3000)
    gate = threading.Event()
    calls = []

    def slow(path):
        calls.append(path)
        gate.wait(5)
        return next_episode(path)
    monkeypatch.setattr(local_ui, 'next_episode', slow)
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    home = window.home
    try:
        for _ in range(5):
            home.refresh()
        closed = local_ui.HomePage(window)
        closed.refresh()
        token = closed.next_token
        closed.deleteLater()
        assert wait_for(lambda: local_ui.NEXT_EPISODES.page(token) is None)
        assert token not in local_ui.NEXT_EPISODES.requests
        assert [t.name for t in threading.enumerate()].count('luxacris-next-episode') == 1
        gate.set()
        assert wait_for(lambda: home.list.item(0).data(Qt.ItemDataRole.UserRole) == str(episodes['s3e1']))
        assert 1 <= len(calls) <= 2   # the lookup in flight, then the latest refresh's
        assert home.list.itemWidget(home.list.item(0)).remaining.text() == 'Next episode'
    finally:
        gate.set()
        window.close()


def test_a_playlist_leaves_out_shares_on_other_computers(tmp_path):
    """A downloaded list naming shares on another computer would sign in to that computer: they are
    left out and counted; a share on the list's own computer is read as listed."""
    playlist = tmp_path / 'list.m3u8'
    playlist.write_text('\\\\203.0.113.5\\x\\a.mkv\nfile://203.0.113.5/x/b.mkv\n//203.0.113.5/x/c.mkv\nd.mkv\n',
                        encoding='utf-8')
    report = local_queue.PlaylistRead()
    assert local_queue.read_playlist(playlist, report) == [str(tmp_path / 'd.mkv')]
    assert report.network == 3 and report.summary(1) == 'Playlist · 1 video · 3 network paths skipped'
    assert local_queue._server(r'\\NAS\films\list.m3u8') == 'nas' == local_queue._server('//nas/films/a.mkv')
    assert local_queue._server(r'C:\films\a.mkv') == ''
