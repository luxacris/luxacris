# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""WP-C (design 9.2): per-title/edition places, discs among several paths, view state
across a title switch, watched discs, drive roots, names, slow discs (fake mpv)."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import time

import pytest
from PySide6.QtCore import Qt

from luxacris import local_disc, local_library, local_queue, local_shell
from luxacris.local_disc import bluray_titles, disc_error, disc_name
from luxacris.local_library import Library
from luxacris.local_media import MediaTarget, disc_path, media_name
from luxacris.local_ui import RecentRow, disc_kind
from luxacris.local_view import ViewFeature
from luxacris.rca import auto
from disc_fixtures import write_bdmv
from test_local_disc import PLAYLISTS, QTestKey, bluray, editions  # noqa: F401
from test_local_player import load, loadfile, make_window, media, no_display_probe, qapp  # noqa: F401

K = Qt.Key
SUB_TRACKS = [{'type': 'video', 'id': 1, 'codec': 'hevc', 'selected': True},
              {'type': 'audio', 'id': 1, 'lang': 'eng', 'codec': 'ac3', 'selected': True},
              {'type': 'sub', 'id': 1, 'lang': 'eng', 'codec': 'subrip'},
              {'type': 'sub', 'id': 2, 'lang': 'fre', 'codec': 'subrip'}]


def at(window, seconds):
    window._event({'event': 'property-change', 'name': 'time-pos', 'data': seconds})


def view_of(window):
    return next(f for f in window.features if isinstance(f, ViewFeature))


# ---------------------------------------------------------------- 1. places per title and edition

def test_switching_titles_back_resumes_each_where_it_was_left(tmp_path, monkeypatch, bluray):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_path(bluray)
        load(window, fake, None, open=False, duration=7200.0)
        at(window, 4200.0)
        QTestKey(window, K.Key_E)                       # a stray E at 1:10:00
        assert loadfile(fake)[1] == 'bd://mpls/5' and loadfile(fake)[4]['start'] == '0'
        load(window, fake, None, open=False, duration=600.0)
        at(window, 40.0)
        window._record_current()                         # 30 s later the entry is title 5
        assert window.library.entry(bluray).extras['title'] == 5
        QTestKey(window, K.Key_E)                       # back to the film, where it was
        _, url, _, _, options = loadfile(fake)
        assert url == 'bd://mpls/800' and options['start'] == '4200.0' and options['aid'] == 'auto'
        load(window, fake, None, open=False, duration=7200.0)
        at(window, 4300.0)
        QTestKey(window, K.Key_E)
        assert loadfile(fake)[4]['start'] == '40.0'
        extras = window.library.entry(bluray).extras
        assert extras['title'] == 800 and extras['positions'] == {'5': [40.0, 600.0], '800': [4300.0, 7200.0]}
        # The remembered title keeps the normal resume, tracks included.
        load(window, fake, None, open=False, duration=600.0)
        window.close_file()
        window.library.record(bluray, 4300, 7200, aid=2, extras=extras)
        window.open_path(bluray)
        options = loadfile(fake)[4]
        assert loadfile(fake)[1] == 'bd://mpls/800' and options['start'] == '4300.0' and options['aid'] == '2'
    finally:
        window.close()


def test_positions_stay_small_and_valid():
    clean = local_disc.clean_positions
    many = {str(n): [n * 10.0, 7200] for n in range(10)}
    assert list(clean(many)) == ['6', '7', '8', '9'] and clean(many)['9'] == [90.0, 7200.0]
    assert clean({'1': [1, 2], 'x': [1, 2], '2': [True, 2], '3': [float('nan'), 1], '4': [1], '5': 'a'}) == \
        {'1': [1.0, 2.0]}
    assert clean(None) == {} and clean([1]) == {}


def test_switching_editions_back_resumes_each(tmp_path, monkeypatch, media):
    _, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        editions(window)
        at(window, 300.0)
        QTestKey(window, K.Key_E)
        assert loadfile(fake)[4]['edition'] == '1' and loadfile(fake)[4]['start'] == '0'
        load(window, fake, None, open=False)
        editions(window, current=1)
        at(window, 120.0)
        QTestKey(window, K.Key_E)
        load(window, fake, None, open=False)
        editions(window, current=2)
        at(window, 50.0)
        QTestKey(window, K.Key_E)                       # back to the first: where it was, same tracks
        options = loadfile(fake)[4]
        assert options['edition'] == '0' and options['start'] == '300.0' and options['aid'] == '1'
        # A switch still pending for one file never applies to the next one.
        local_disc.feature_of(window).pending = 2
        window.open_path(files['Ep 2.mkv'])
        assert 'edition' not in loadfile(fake)[4]
    finally:
        window.close()


# ---------------------------------------------------------------- 2. discs among several paths

def test_multi_path_opens_keep_discs(tmp_path, monkeypatch, bluray):
    clip = tmp_path / 'x.mkv'
    clip.write_bytes(b'x' * 100)
    image = tmp_path / 'Other.iso'
    image.write_bytes(bytes(1000))
    other = write_bdmv(tmp_path / 'Discs' / 'SECOND', PLAYLISTS)
    notes = tmp_path / 'notes.txt'
    notes.write_text('x', encoding='utf-8')
    assert disc_path(bluray / 'BDMV' / 'index.bdmv') == str(bluray) and disc_path(clip) is None
    assert local_queue.expand([bluray / 'BDMV', clip, image, notes]) == [str(bluray), str(clip), str(image)]
    window, fake = make_window(tmp_path, monkeypatch)
    now = [100.0]
    monkeypatch.setattr(local_queue, 'clock', lambda: now[0])
    try:
        window.open_paths([str(bluray), str(clip)])      # a disc folder and a file: both are queued
        queue = local_queue.queue_of(window).queue
        assert queue.items == [str(bluray), str(clip)] and loadfile(fake)[1] == 'bd://mpls/800'
        assert local_queue.target(window, 1) == Path(clip)
        window.open_paths([str(bluray), str(other)])     # two discs: the second is not lost
        assert queue.items == [str(bluray), str(other)]
        assert local_queue.target(window, 1) == Path(other)
        # An "Open with" batch: a late image joins; nothing usable is not swallowed.
        window.open_forwarded([str(clip)])
        load(window, fake, None, open=False)
        now[0] += 0.3
        window.open_forwarded([str(image)])
        assert local_queue.queue_of(window).queue.items == [str(image), str(clip)]
        now[0] += 0.3
        assert local_queue.queue_of(window).join([str(notes)]) is False
    finally:
        window.close()


# ---------------------------------------------------------------- 3. the view across a switch

def loop_and_second(window):
    view = view_of(window)
    window.set_secondary(2, osd=False)
    at(window, 100.0)
    view.ab_loop()
    at(window, 200.0)
    view.ab_loop()
    view.set_mode('fill', osd=False)
    assert (view.loop_a, view.loop_b, window.secondary_sid) == (100.0, 200.0, 2)


def test_a_title_or_edition_switch_clears_the_loop_and_second_subtitles(tmp_path, monkeypatch, bluray, media):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_path(bluray)
        load(window, fake, None, open=False, duration=7200.0, tracks=SUB_TRACKS)
        loop_and_second(window)
        window.open_source(resume=True)                  # a reload at the position keeps all of it
        options = loadfile(fake)[4]
        assert options['ab-loop-a'] == '100.000' and options['secondary-sid'] == '2'
        load(window, fake, None, open=False, duration=7200.0, tracks=SUB_TRACKS)
        local_disc.feature_of(window).select_title(5)
        options = loadfile(fake)[4]
        assert (options['ab-loop-a'], options['ab-loop-b'], options['secondary-sid']) == ('no', 'no', 'no')
        assert options['panscan'] == '1'                  # the picture size stays
        # A file's editions: the same.
        _, files = media
        load(window, fake, files['Ep 1.mkv'], tracks=SUB_TRACKS)
        editions(window)
        loop_and_second(window)
        QTestKey(window, K.Key_E)
        options = loadfile(fake)[4]
        assert options['edition'] == '1' and options['ab-loop-a'] == 'no' and options['secondary-sid'] == 'no'
        assert options['panscan'] == '1'
    finally:
        window.close()


# ---------------------------------------------------------------- 4. watched discs

def test_a_watched_disc_keeps_its_choices_and_kind(tmp_path, monkeypatch, bluray):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        done = window.library.record(bluray, 7190, 7200, extras={'kind': 'bluray', 'title': 800,
                                                                 'view': {'mode': 'fill'}, 'audio_offset': 0.04})
        assert done.watched and done.extras == {'kind': 'bluray', 'view': {'mode': 'fill'}, 'audio_offset': 0.04}
        window.open_path(bluray)
        options = loadfile(fake)[4]
        assert loadfile(fake)[1] == 'bd://mpls/800' and options['start'] == '0'
        assert options['panscan'] == '1' and window.file_audio_offset() == 0.04
    finally:
        window.close()
    # A watched DVD image is a DVD on the home page: its kind is kept; an entry without one is no disc.
    library = Library(tmp_path / 'other.json')
    image = tmp_path / 'dvd.iso'
    image.write_bytes(bytes(40000) + b'VIDEO_TS')
    watched = library.record(image, 3590, 3600, extras={'kind': 'dvd'})
    assert watched.extras == {'kind': 'dvd'} and RecentRow(watched).folder.text.startswith('DVD · ')
    legacy = library.record(image, 3590, 3600, extras={})
    assert disc_kind(legacy) is None


# ---------------------------------------------------------------- 5. drive roots

def command_line_args(line):
    shell32, kernel32 = ctypes.windll.shell32, ctypes.windll.kernel32
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    count = ctypes.c_int()
    argv = shell32.CommandLineToArgvW(line, ctypes.byref(count))
    try:
        return [argv[i] for i in range(count.value)]
    finally:
        kernel32.LocalFree(ctypes.cast(argv, ctypes.c_void_p))


@pytest.mark.skipif(os.name != 'nt', reason='Windows command lines and drives')
def test_discs_at_a_drive_root_have_a_name_and_a_safe_argument(tmp_path, monkeypatch):
    qapp()
    assert media_name('E:\\') == 'Disc (E:)' and media_name(tmp_path / 'clip.mkv') == 'clip.mkv'
    assert disc_name('Q:\\', 'dvd', read=False) == 'Disc (Q:)'
    monkeypatch.setattr(local_disc, 'volume_label', lambda root: 'MY_DISC' if root == 'Q:\\' else '')
    assert disc_name('Q:\\', 'dvd') == 'MY_DISC'
    # "E:\" would reach the player as E:" (CommandLineToArgvW): the backslash is doubled.
    for path in ('E:\\', 'C:\\Films\\Disc\\', 'C:\\Films\\clip.mkv', 'C:\\My Films\\x.mkv'):
        quoted = local_shell.quote_argument(path)
        assert command_line_args(f'LuxAcris.exe --local {quoted}') == ['LuxAcris.exe', '--local', path]
    items, _ = local_shell.jump_links([Library(tmp_path / 'x.json').record('Q:\\', 0, 0)])
    assert items[0].arguments.endswith('"Q:\\\\"') and items[0].title == 'Disc (Q:)'
    # A disc drive (or mounted image) is listed without being read; a letter that is gone is not.
    library = Library(tmp_path / 'library.json')
    library.record('Q:\\', 600, 7200, extras={'kind': 'bluray', 'title': 800})
    monkeypatch.setattr(local_library, 'drive_type',
                        lambda root: local_library.DRIVE_CDROM if root.upper() == 'Q:\\' else 3)
    (entry,) = library.recent()
    row = RecentRow(entry)
    assert not entry.verified and row.name.text == 'Disc (Q:)' and row.folder.text == 'Blu-ray · Q:\\'
    monkeypatch.setattr(local_library, 'drive_type', lambda root: 1)   # DRIVE_NO_ROOT_DIR
    assert library.recent() == []


# ---------------------------------------------------------------- 6. dotted folder names

def test_dotted_disc_folders_keep_their_whole_name(tmp_path):
    qapp()
    folder = write_bdmv(tmp_path / 'Film.2000.2160p.UHD.BluRay', {})
    assert disc_name(folder) == 'Film.2000.2160p.UHD.BluRay'
    assert disc_name(folder, read=False) == 'Film.2000.2160p.UHD.BluRay'
    assert disc_name(tmp_path / 'Film.2000.iso') == 'Film.2000'
    entry = Library(tmp_path / 'library.json').record(folder, 600, 7200, extras={'kind': 'bluray'})
    entry.verified = False
    assert RecentRow(entry).name.text == 'Film.2000.2160p.UHD.BluRay'


# ---------------------------------------------------------------- 7. slow discs, passing errors

def test_a_slow_disc_finishes_reading_its_titles_on_a_worker(tmp_path, monkeypatch, bluray):
    monkeypatch.setattr(local_disc, 'SCAN_SECONDS', 0.0)
    target = MediaTarget(str(bluray), 'bluray')
    assert local_disc.titles_for(target) == []            # not read yet: a menu shows mpv's editions meanwhile
    deadline = time.monotonic() + 5
    while not local_disc.titles_for(target) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert [t.number for t in local_disc.titles_for(target)] == [800, 5]
    other = write_bdmv(tmp_path / 'Other', PLAYLISTS)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_path(other)         # an open reads them all on its own thread: the main title plays
        assert loadfile(fake)[1] == 'bd://mpls/800'
    finally:
        window.close()
    monkeypatch.setattr(local_disc, 'SCAN_LIMIT', 2)      # 00001 (short) and 00005 only
    assert [t.number for t in bluray_titles(bluray)] == [5]


def test_a_passing_read_error_keeps_a_discs_resume(tmp_path, monkeypatch, bluray):
    library = Library(tmp_path / 'library.json')
    library.record(bluray, 600, 7200, extras={'kind': 'bluray', 'title': 800})
    real = local_library.os.scandir

    def failing(path):
        raise OSError('the share is busy')
    monkeypatch.setattr(local_library.os, 'scandir', failing)
    assert local_library._disc_size(str(bluray)) is None and library.entry(bluray) is None
    library.record(bluray, 900, 7200, extras={'kind': 'bluray', 'title': 800})
    monkeypatch.setattr(local_library.os, 'scandir', real)
    assert library.entry(bluray).position == 900.0        # the stored size was kept
    dvd = tmp_path / 'DVD'
    (dvd / 'VIDEO_TS').mkdir(parents=True)
    (dvd / 'VIDEO_TS' / 'VIDEO_TS.IFO').write_bytes(b'DVDVIDEO-VMG')
    (dvd / 'VIDEO_TS' / 'VTS_01_1.VOB').write_bytes(b'x' * 100)
    assert local_library._disc_size(str(dvd)) == 112      # a DVD's streams are in VIDEO_TS itself


# ---------------------------------------------------------------- 8, 10. messages and the RCA hint

def test_encryption_messages_follow_mpvs_words_and_discs_hint_remux():
    assert 'encrypted' in disc_error('[bd] AACS error: no matching processing key found', 'bluray')
    assert disc_error('unable to open disc', 'bluray') is None
    # libdvdread without a libdvdcss (the player ships none) reads only unencrypted DVDs: a DVD that fails then
    # says that an encrypted one needs libdvdcss; a Blu-ray's log never says this
    dvd = disc_error('libdvdread: Encrypted DVD support unavailable.', 'dvd')
    assert 'needs libdvdcss' in dvd and 'does not include' in dvd
    assert disc_error('libdvdread: Encrypted DVD support unavailable.', 'bluray') is None
    # libdvdread logs those words for every DVD: one that does not open at all keeps its own message
    opened = disc_error("libdvdread: Encrypted DVD support unavailable.\n[dvdnav] Couldn't open DVD device", 'dvd')
    assert opened.startswith('Could not read this DVD · not a DVD folder') and 'libdvdcss' not in opened
    # with the viewer's own libdvdcss that cannot decrypt the disc, its own words win
    assert 'could not be decrypted' in disc_error('libdvdread: Error cracking CSS key for /VIDEO_TS/VTS_01_1.VOB',
                                                  'dvd')
    assert auto.source_hint('bd://mpls/800') == 'remux' and auto.source_hint('bd://') == 'remux'
    assert auto.source_hint('dvd://') is None and auto.source_hint('https://x/y.mkv') is None
