# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""WP-C (design 9.2): editions, Blu-ray folders and images, DVD folders (fake mpv, hand-built playlists)."""
import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from luxacris import local_app, local_disc
from luxacris.local_app import VIDEO_FILTER
from luxacris.local_disc import (Title, bluray_titles, choose_title, disc_error, disc_name, disc_url, missing_seconds,
                              parse_mpls)
from luxacris.local_library import Library
from luxacris.local_media import ASSOCIATED_EXTENSIONS, VIDEO_EXTENSIONS, MediaTarget, iso_kind, media_target
from luxacris.local_ui import RecentRow, disc_kind
from disc_fixtures import mpls_bytes, play_item, write_bdmv
from test_local_player import load, loadfile, make_window, media, no_display_probe, qapp  # noqa: F401

K, M = Qt.Key, Qt.KeyboardModifier
EDITIONS = [{'id': 0, 'title': 'Theatrical', 'default': True}, {'id': 1, 'title': "Director's Cut"},
            {'id': 2}]
# Main feature 800 (2 h, split over two clips), a duplicate of it, an extra, a short menu loop.
PLAYLISTS = {800: [('00001', 0, 3600), ('00002', 10, 3610)], 801: [('00001', 0, 3600), ('00002', 10, 3610)],
             5: [('00010', 0, 600)], 1: [('00011', 0, 30)]}


@pytest.fixture(autouse=True)
def whole_scan_on_the_ui_thread(monkeypatch):
    """The UI thread reads a disc's playlists for SCAN_SECONDS (0.25 s) and leaves the rest to a worker
    (tests/test_local_disc_review.py covers that). Under a loaded parallel run four tiny playlists
    can take longer, and the title is then not known yet: these tests check the choice, not the budget."""
    monkeypatch.setattr(local_disc, 'SCAN_SECONDS', 30.0)


@pytest.fixture
def bluray(tmp_path):
    return write_bdmv(tmp_path / 'Discs' / 'MOVIE_2024', PLAYLISTS, name='The Movie', marks={800: 24, 5: 1})


def names(menu):
    return [b.accessibleName() for b in menu.body.findChildren(QPushButton) if b.accessibleName()]


def click(menu, name):
    next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == name).click()


def shown(fake):
    return [a[1] for a in fake.named('show-text')]


# ---------------------------------------------------------------- playlists and targets

def test_mpls_parser_reads_play_items_at_45_khz_and_marks():
    data = mpls_bytes([('00001', 0, 3600), ('00002', 1.5, 61.5)], marks=3)
    duration, clips, marks = parse_mpls(data)
    assert duration == pytest.approx(3660.0)
    assert clips == (('00001', 0, 3600 * 45000), ('00002', 67500, 61.5 * 45000))
    assert marks == 3
    # A multi-angle item is longer: the parser follows each item's own length.
    angled = mpls_bytes([('00003', 0, 100)]).replace(play_item('00003', 0, 100), play_item('00003', 0, 100, ('00004',)))
    assert parse_mpls(angled)[:2] == (100.0, (('00003', 0, 4500000),))
    for broken in (b'', b'MPLS0200', data[:60], b'XXXX' + data[4:]):
        with pytest.raises(ValueError):
            parse_mpls(broken)


def test_an_mpls_clip_name_is_five_ascii_digits_only(tmp_path, bluray):
    """A clip name becomes a path: one naming a share or another drive is refused, the playlist with it."""
    for clip in ('\\\\a\\b', 'C:/ab', '0001a'):
        data = mpls_bytes([('00001', 0, 3600)]).replace(b'00001', clip.encode('ascii'), 1)
        with pytest.raises(ValueError):
            parse_mpls(data)
    playlist = bluray / 'BDMV' / 'PLAYLIST'
    (playlist / '00800.mpls').write_bytes(mpls_bytes([('00001', 0, 3600)]).replace(b'00001', b'C:/ab', 1))
    assert 800 not in [t.number for t in bluray_titles(bluray)]
    assert local_disc.first_clip(MediaTarget(bluray, 'bluray', 800)) is None
    # Playlist names with other digits than ASCII ones are no playlists.
    for name in ('\u00b2\u00b2\u00b2\u00b2\u00b2.mpls', '\uff10\uff10\uff10\uff11\uff12.mpls'):
        (playlist / name).write_bytes(mpls_bytes([('00001', 0, 3600)]))
    assert 12 not in [t.number for t in bluray_titles(bluray, minimum=0)]


def test_titles_drop_short_and_duplicate_playlists_longest_first(bluray):
    (bluray / 'BDMV' / 'PLAYLIST' / '00009.mpls').write_bytes(b'MPLS0200 damaged')
    titles = bluray_titles(bluray)
    assert [(t.number, t.duration, t.chapters) for t in titles] == [(800, 7200.0, 24), (5, 600.0, 1)]
    assert titles[0].name == '00800.mpls'
    assert bluray_titles(bluray, minimum=0)[-1].number == 1
    assert bluray_titles(bluray.parent / 'missing') == []
    assert choose_title(titles) == 800
    assert choose_title(titles, stored=5) == 5 and choose_title(titles, 5, 800) == 5
    assert choose_title(titles, stored=999) == 800   # a remembered playlist that is gone
    assert choose_title([], stored=7) == 7 and choose_title([]) is None
    assert disc_url('bluray', 800) == 'bd://mpls/800' and disc_url('bluray') == 'bd://'
    assert disc_url('dvd', 3) == 'dvd://'


def test_a_titles_first_clip_is_read_for_its_colour(tmp_path, bluray, monkeypatch):
    """A UHD Blu-ray's Dolby Vision enhancement layer comes on a stream of its own that only the clip's
    header names: the player reads the chosen title's first clip, on the probe's thread."""
    from pathlib import Path
    stream = Path(bluray) / 'BDMV' / 'STREAM'
    assert local_disc.first_clip(MediaTarget(bluray, 'bluray')) == stream / '00001.m2ts'      # the main title
    assert local_disc.first_clip(MediaTarget(bluray, 'bluray', 5)) == stream / '00010.m2ts'
    assert local_disc.first_clip(MediaTarget(bluray, 'bluray', 999)) is None                # no such playlist
    assert local_disc.first_clip(MediaTarget(str(tmp_path / 'x.iso'), 'bluray')) is None    # no such image
    assert local_disc.first_clip(MediaTarget(bluray, 'dvd')) is None
    (stream / '00010.m2ts').unlink()
    assert local_disc.first_clip(MediaTarget(bluray, 'bluray', 5)) is None
    read = []
    monkeypatch.setattr(local_app.media_colour, 'probe', lambda path: read.append(path) or 'colour')
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        window.media = MediaTarget(bluray, 'bluray', 800)
        assert window._colour_within(window._probe_colour('bd://mpls/800'), 5) == 'colour'
        assert read == [stream / '00001.m2ts']
        window.media = MediaTarget(str(tmp_path / 'x.iso'), 'bluray')          # an image that does not read
        assert window._colour_within(window._probe_colour('bd://'), 5) is None and len(read) == 1
    finally:
        window.close()


def test_a_slow_title_scan_still_finds_the_main_titles_clip(tmp_path, monkeypatch):
    """A disc whose playlists take longer than SCAN_SECONDS (an obfuscated one, many playlists): the GUI
    thread's titles_for still knows no title, and the probe's thread reads them in full.
    The title's longest clip is read, not its first."""
    playlists = {n: [(f'{n % 7 + 30:05d}', 0, 20)] for n in range(1, 301)}     # menu loops and stubs
    playlists[900] = [('00020', 0, 60), ('00021', 0, 7200), ('00022', 0, 30)]
    root = write_bdmv(tmp_path / 'SLOW_DISC', playlists, name='Slow')
    monkeypatch.setattr(local_disc, 'SCAN_SECONDS', 0.0)
    target = MediaTarget(str(root), 'bluray')
    assert local_disc.titles_for(target) == []                      # still scanning on the worker
    assert local_disc.first_clip(target) == root / 'BDMV' / 'STREAM' / '00021.m2ts'
    assert local_disc.first_clip(MediaTarget(str(root), 'bluray', 900)) == root / 'BDMV' / 'STREAM' / '00021.m2ts'
    assert local_disc.main_clip((('a', 0, 5), ('b', 10, 15))) == 'a'   # equal ones: the first


def test_an_images_first_clip_is_read_through_its_file_system(tmp_path):
    """A Blu-ray image (UDF 2.50, made by IMAPI2FS; skipped without it) is read without mounting it
    (luxacris.udf): its main title (the longest playlist) or the chosen one, and that title's first clip's
    first bytes, which media_colour.probe reads as it reads a file."""
    from disc_fixtures import bluray_iso
    from luxacris import media_colour, udf
    clips = {name: (b'\x47' + bytes([n]) * 191 + b'\x47' * 192 * (n * 40), 1)
             for n, name in enumerate(('00001', '00002', '00010'), 1)}
    root = write_bdmv(tmp_path / 'IMAGE_DISC', {800: [('00002', 0, 60), ('00001', 0, 3600)], 5: [('00010', 0, 600)]},
                      name='Image', streams=clips)
    image = bluray_iso(root, tmp_path / 'disc.iso')
    assert udf.listdir(image, 'BDMV/PLAYLIST') == ['00005.mpls', '00800.mpls']
    assert udf.listdir(image, 'bdmv/stream') == ['00001.m2ts', '00002.m2ts', '00010.m2ts']
    assert udf.read(image, 'BDMV/STREAM/00002.m2ts', 1 << 20) == clips['00002'][0]
    assert udf.read(image, 'BDMV/STREAM/00002.m2ts', 100) == clips['00002'][0][:100]
    assert local_disc.first_clip(MediaTarget(str(image), 'bluray')) == clips['00001'][0]       # the longest title's longest clip
    assert local_disc.first_clip(MediaTarget(str(image), 'bluray', 5)) == clips['00010'][0]
    assert local_disc.first_clip(MediaTarget(str(image), 'bluray', 7)) is None
    assert media_colour.probe(clips['00001'][0]) is None                      # read as bytes, no video in it
    assert udf.read(image, 'BDMV/STREAM/missing.m2ts', 10) is None and udf.listdir(image, 'BDMV/index.bdmv') is None
    junk = tmp_path / 'junk.iso'
    for data in (b'', b'\x00' * 600_000, bytes(range(256)) * 3000):
        junk.write_bytes(data)
        assert udf.listdir(junk, 'BDMV') is None and local_disc.first_clip(MediaTarget(str(junk), 'bluray')) is None


def test_media_target_finds_discs_by_folder_file_or_image(tmp_path, bluray):
    root = str(bluray)
    for path in (bluray, bluray / 'BDMV', bluray / 'BDMV' / 'index.bdmv'):
        assert media_target(path) == MediaTarget(root, 'bluray')
    dvd = tmp_path / 'DVD'
    (dvd / 'VIDEO_TS').mkdir(parents=True)
    (dvd / 'VIDEO_TS' / 'VIDEO_TS.IFO').write_bytes(b'DVDVIDEO-VMG')
    for path in (dvd, dvd / 'VIDEO_TS', dvd / 'VIDEO_TS' / 'VIDEO_TS.IFO'):
        assert media_target(path) == MediaTarget(str(dvd), 'dvd')
    image = tmp_path / 'Movie.ISO'
    image.write_bytes(bytes(32768) + b'\x01CD001' + bytes(100) + b'\x08BDMV')
    assert media_target(image) == MediaTarget(str(image), 'bluray') and media_target(image).disc
    dvd_image = tmp_path / 'dvd.iso'
    dvd_image.write_bytes(bytes(40000) + b'VIDEO_TS')
    assert iso_kind(dvd_image) == 'dvd' and media_target(dvd_image).kind == 'dvd'
    video = tmp_path / 'clip.mkv'
    video.write_bytes(b'x')
    assert media_target(video) == MediaTarget(str(video)) and not media_target(video).disc
    assert media_target(tmp_path / 'nothing') is None and media_target(tmp_path) is None


def test_iso_is_never_associated_but_opens():
    assert '.iso' not in VIDEO_EXTENSIONS and '.iso' not in ASSOCIATED_EXTENSIONS
    first = VIDEO_FILTER.split(';;')[0]
    assert first.startswith('Video files (') and '*.iso' in first and 'index.bdmv' in first
    assert 'VIDEO_TS.IFO' in first and '*.mkv' in first


def test_disc_names_messages_and_missing_parts(tmp_path, bluray):
    assert disc_name(bluray) == 'The Movie'
    plain = write_bdmv(tmp_path / 'PLAIN_DISC', {})
    assert disc_name(plain) == 'PLAIN_DISC' and disc_name(tmp_path / 'film.iso') == 'film'
    (bluray / 'BDMV' / 'META' / 'DL' / 'bdmt_eng.xml').write_text('<broken', encoding='utf-8')
    assert disc_name(bluray) == 'MOVIE_2024'
    assert 'encrypted' in disc_error('[bd] AACS encryption detected but cannot find libaacs.', 'bluray')
    assert 'encrypted' in disc_error('BD+ encryption detected', 'bluray')
    assert 'encrypted' in disc_error('libdvdread: Error cracking CSS key', 'dvd')
    assert disc_error("[bd] Couldn't open Blu-ray device: X", 'bluray').startswith('Could not read this Blu-ray')
    assert disc_error('Failed to recognize file format.', 'bluray') is None
    # A missing VIDEO_TS mentions CSS too: not an encryption message.
    assert 'encrypted' not in (disc_error('Device X inaccessible, CSS authentication not available.\n'
                                          "[dvdnav] Couldn't open DVD device: X", 'dvd'))
    assert missing_seconds('Failed to find ordered chapter part!') == 0.0
    assert missing_seconds('There are 3.000 seconds missing from the timeline!') == 3.0
    assert missing_seconds('[vo] something else') is None


def test_library_keys_discs_by_folder_with_their_stream_size(tmp_path, bluray):
    library = Library(tmp_path / 'library.json')
    entry = library.record(bluray, 600, 7200, extras={'kind': 'bluray', 'title': 800})
    assert entry.size == 4 * 192 and library.entry(bluray).extras == {'kind': 'bluray', 'title': 800}
    assert [e.path for e in library.recent()] == [str(bluray)]
    # A different disc in the same folder (other streams) is not resumed.
    (bluray / 'BDMV' / 'STREAM' / '00001.m2ts').write_bytes(b'\x47' * 384)
    assert library.entry(bluray) is None
    # Watched: the disc keeps its place in the list and its kind, not its title.
    library.record(bluray, 7190, 7200, extras={'kind': 'bluray', 'title': 800, 'positions': {'5': [60, 600]}})
    (watched,) = library.recent()
    assert watched.watched and watched.extras == {'kind': 'bluray'} and disc_kind(watched) == 'bluray'
    # A plain folder in an old store is not listed; the disc goes when its folder does.
    other = tmp_path / 'Folder'
    other.mkdir()
    store = json.loads((tmp_path / 'library.json').read_text(encoding='utf-8'))
    store['entries'][Library.key(other)] = {'path': str(other), 'size': 0, 'updated': 9e9}
    (tmp_path / 'library.json').write_text(json.dumps(store), encoding='utf-8')
    assert [e.path for e in library.recent()] == [str(bluray)]
    (bluray / 'BDMV' / 'index.bdmv').unlink()
    assert library.recent() == []


def test_recent_rows_name_discs(tmp_path, bluray):
    qapp()
    library = Library(tmp_path / 'library.json')
    library.record(bluray, 600, 7200, extras={'kind': 'bluray', 'title': 800})
    row = RecentRow(library.recent()[0])
    assert row.name.text == 'The Movie' and row.folder.text == f'Blu-ray · {bluray.parent}'
    image = tmp_path / 'film.iso'
    image.write_bytes(b'x' * 10)
    entry = library.record(image, 100, 7200, extras={'kind': 'bluray'})
    entry.verified = False
    row = RecentRow(entry)
    assert row.name.text == 'film' and row.folder.text.startswith('Blu-ray · ')
    clip = tmp_path / 'clip.mkv'
    clip.write_bytes(b'x')
    assert RecentRow(library.record(clip, 100, 7200)).name.text == 'clip.mkv'


def test_remove_from_the_list_names_a_disc_as_its_row_does(tmp_path, monkeypatch, bluray):
    library = Library(tmp_path / 'library.json')
    library.record(bluray, 600, 7200, extras={'kind': 'bluray', 'title': 800})
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    try:
        home = window.home
        home.list.setCurrentRow(0)
        home.remove(str(bluray))
        assert home.undo_text.text() == 'Removed from the list: The Movie' and not library.knows(bluray)
        assert home.undo_remove() and library.knows(bluray)
    finally:
        window.close()


# ---------------------------------------------------------------- the window

def test_a_disc_title_opened_during_a_renderer_restart_plays_in_the_new_mpv(tmp_path, monkeypatch, bluray):
    """The old mpv is still connected during a restart's delay: the disc is stored as the disc
    (its URL is built when the new mpv opens it), with the chosen title."""
    from luxacris.backend import MpvBackend
    window, fake = make_window(tmp_path, monkeypatch)
    restarts = []
    monkeypatch.setattr(MpvBackend, 'restart', lambda self, start=None: restarts.append(start))
    monkeypatch.setattr(local_app.LocalPlayerWindow, 'RESTART_DELAY_MS', 0)
    try:
        window.open_path(bluray / 'BDMV')
        load(window, fake, None, open=False, duration=7200.0)
        window.backend._lines('stderr', b'[vo/gpu-next/libplacebo] Device lost!\n')
        fake.clear()
        window.open_path(bluray, title=5)
        assert window.restart_pending and window.initial_source == str(bluray) and not loadfile(fake)
        window._ready()
        assert loadfile(fake)[1] == 'bd://mpls/5' and loadfile(fake)[4]['bluray-device'] == str(bluray)
        assert 'File not found' not in window.error_banner.text()
    finally:
        window.close()


def test_menu_refreshes_do_not_look_at_the_open_disc_again(tmp_path, monkeypatch, bluray):
    """The gear menu asks for the titles on every refresh; the disc (maybe on a share) is read once."""
    window, fake = make_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        window.open_path(bluray / 'BDMV')
        load(window, fake, None, open=False, duration=7200.0)
        assert menu.video_rows()      # the first ask reads the disc
        stats = []
        stat = local_disc.os.stat
        monkeypatch.setattr(local_disc.os, 'stat', lambda path, *a, **k: stats.append(str(path)) or stat(path, *a, **k))
        for _ in range(3):
            menu.video_rows()
        assert not any(str(bluray) in path for path in stats)
        window.close_file()
        assert local_disc.feature_of(window).read_titles is None
    finally:
        window.close()


def test_blu_ray_folder_plays_its_main_title_and_resumes_per_title(tmp_path, monkeypatch, bluray):
    window, fake = make_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        window.open_path(bluray / 'BDMV')
        _, url, mode, _, options = loadfile(fake)
        assert url == 'bd://mpls/800' and options['bluray-device'] == str(bluray) and options['start'] == '0'
        assert window.local_path == str(bluray) and window.windowTitle() == 'The Movie · Lux Acris'
        from luxacris.brand import BRAND    # a disc title has no extension: the brand names the player's window
        assert window.windowTitle().endswith(f' · {BRAND}')
        assert not window.next_button.isEnabled()
        load(window, fake, None, open=False, duration=7200.0)
        rows = {row[0]: row for row in menu.video_rows()}       # on the Video page (design 11.1)
        assert rows['Title'][1:] == ('00800 · 2:00:00', 'disc', 'titles')
        assert menu.PARENTS['titles'] == 'video'
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 900.0})
        menu.open_page('titles')
        assert names(menu)[1:3] == ['2:00:00 · 24 chapters 00800.mpls', '10:00 00005.mpls']
        click(menu, '10:00 00005.mpls')
        assert loadfile(fake)[1] == 'bd://mpls/5' and loadfile(fake)[4]['start'] == '0'
        assert 'Title 00005.mpls · 10:00' not in shown(fake)     # once it has loaded
        entry = window.library.entry(bluray)
        assert entry.position == 900.0
        assert entry.extras == {'kind': 'bluray', 'title': 800, 'positions': {'800': [900.0, 7200.0]}}
        # E on a disc with one edition: the next title, where it was left.
        load(window, fake, None, open=False, duration=600.0)
        assert 'Title 00005.mpls · 10:00' in shown(fake)
        QTestKey(window, K.Key_E)
        assert loadfile(fake)[1] == 'bd://mpls/800' and loadfile(fake)[4]['start'] == '900.0'
        # Reopened from the home page: the remembered title, at its position.
        window.close_file()
        window.library.record(bluray, 900, 7200, aid=2, extras={'kind': 'bluray', 'title': 800})
        window.home.openRequested.emit(str(bluray))
        options = loadfile(fake)[4]
        assert loadfile(fake)[1] == 'bd://mpls/800' and options['start'] == '900.0' and options['aid'] == '2'
        # Another title of the same disc starts at 0 without the remembered tracks.
        window.open_path(bluray, title=5)
        options = loadfile(fake)[4]
        assert loadfile(fake)[1] == 'bd://mpls/5' and options['start'] == '0' and options['aid'] == 'auto'
        # A renderer restart reopens the disc at its position with the same device.
        load(window, fake, None, open=False, duration=600.0)
        window.open_source(resume=True)
        assert loadfile(fake)[1] == 'bd://mpls/5' and loadfile(fake)[4]['bluray-device'] == str(bluray)
    finally:
        window.close()


def QTestKey(window, key):
    action = window.key_action(key, M.NoModifier)
    assert action is not None
    action()


def test_images_and_dvds_play_through_their_device(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        image = tmp_path / 'Movie.iso'
        image.write_bytes(bytes(1000))
        window.open_path(image)
        _, url, _, _, options = loadfile(fake)
        assert url == 'bd://' and options['bluray-device'] == str(image)
        assert window.windowTitle().startswith('Movie · ')
        load(window, fake, None, open=False, duration=7200.0)
        assert 'Title' not in [row[0] for row in window.settings_menu.main_rows()]
        dvd = tmp_path / 'DVD'
        (dvd / 'VIDEO_TS').mkdir(parents=True)
        (dvd / 'VIDEO_TS' / 'VIDEO_TS.IFO').write_bytes(b'DVDVIDEO-VMG')
        window.open_path(dvd / 'VIDEO_TS' / 'VIDEO_TS.IFO')
        _, url, _, _, options = loadfile(fake)
        assert url == 'dvd://' and options['dvd-device'] == str(dvd) and 'bluray-device' not in options
        load(window, fake, None, open=False, duration=3600.0)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window.close_file()
        assert window.library.entry(dvd).extras == {'kind': 'dvd'}
        # A plain file afterwards gets no disc options.
        clip = tmp_path / 'clip.mkv'
        clip.write_bytes(b'x')
        window.open_path(clip)
        _, url, _, _, options = loadfile(fake)
        assert url == str(clip) and not {'bluray-device', 'dvd-device'} & options.keys()
    finally:
        window.close()


BD_EDITIONS = [{'id': 0, 'title': 'title: 1 (00:00:30.000) (00001.mpls)'},
               {'id': 1, 'title': 'title: 2 (02:00:00.000) (00800.mpls)', 'default': True},
               {'id': 2, 'title': 'title: 3 (00:10:00.000) (00005.mpls)'}]


def test_image_titles_come_from_mpvs_editions(tmp_path, monkeypatch):
    assert local_disc.edition_playlist(BD_EDITIONS[1]) == Title(800, 7200.0)
    assert local_disc.edition_playlist({'title': 'Director'}) is None
    assert [t.number for t in local_disc.edition_titles(BD_EDITIONS)] == [800, 5]
    window, fake = make_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        image = tmp_path / 'Movie.iso'
        image.write_bytes(bytes(1000))
        window.open_path(image)
        load(window, fake, None, open=False, duration=7200.0)
        editions(window, current=1, items=BD_EDITIONS)
        rows = {row[0]: row[1] for row in menu.video_rows()}
        assert rows['Title'] == '00800 · 2:00:00' and 'Edition' not in rows   # a disc's editions are titles
        menu.open_page('titles')
        assert names(menu)[1:3] == ['2:00:00 00800.mpls', '10:00 00005.mpls']
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 60.0})
        QTestKey(window, K.Key_E)
        _, url, _, _, options = loadfile(fake)
        assert url == 'bd://mpls/5' and options == {**options, 'bluray-device': str(image), 'start': '0'}
        assert 'edition' not in options
        assert window.library.entry(image).extras == {'kind': 'bluray', 'title': 800,
                                                      'positions': {'800': [60.0, 7200.0]}}
        # Reopened: the remembered playlist (mpv's own pick only the first time).
        load(window, fake, None, open=False, duration=600.0)
        editions(window, current=2, items=BD_EDITIONS)
        window.close_file()
        window.open_path(image)
        assert loadfile(fake)[1] == 'bd://mpls/5'
        load(window, fake, None, open=False, duration=600.0)
        editions(window, current=2, items=BD_EDITIONS[2:])
        QTestKey(window, K.Key_E)
        assert shown(fake)[-1] == 'No other titles'
    finally:
        window.close()


def test_encrypted_disc_gets_a_clear_message(tmp_path, monkeypatch, bluray):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_path(bluray)
        window.backend.last_log = '[bd] AACS encryption detected but cannot find libaacs.'
        monkeypatch.setattr(window.backend, 'failure_message', lambda error='': 'Could not open the video: x')
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
        assert 'encrypted' in window.error_banner.text() and window.home_visible()
        # A plain file's failure keeps the generic message.
        clip = tmp_path / 'clip.mkv'
        clip.write_bytes(b'x')
        window.open_path(clip)
        window.backend.last_log = 'AACS'
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
        assert window.error_banner.text() == 'Error: Could not open the video: x'
    finally:
        window.close()


def editions(window, current=0, items=EDITIONS):
    window._event({'event': 'property-change', 'name': 'edition-list', 'data': items})
    window._event({'event': 'property-change', 'name': 'current-edition', 'data': current})


@pytest.mark.parametrize('asked, current, expected', [(1, 0, '0'), (0, None, '0'), (None, None, None)])
def test_renderer_reopen_keeps_the_edition(tmp_path, monkeypatch, media, asked, current, expected):
    path = media[1]['Ep 1.mkv']
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        if asked is not None:
            window.library.record(path, 120, 3000, extras={'edition': asked})
        window.open_path(path)
        window._event({'event': 'start-file'})   # the renderer can restart even before file-loaded
        if current is not None:
            editions(window, current=current)
        window.open_source(resume=True)
        assert loadfile(fake)[4].get('edition') == expected
    finally:
        window.close()


def test_editions_row_page_key_and_memory(tmp_path, monkeypatch, media):
    folder, files = media
    path = files['Ep 1.mkv']
    window, fake = make_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        load(window, fake, path, chapters=[{'title': 'A', 'time': 0.0}, {'title': 'B', 'time': 60.0}])
        assert 'edition' not in loadfile(fake)[4]
        editions(window, items=EDITIONS[:1])
        assert 'Edition' not in [row[0] for row in menu.video_rows()]   # one edition: no row
        QTestKey(window, K.Key_E)
        assert shown(fake)[-1] == 'No other editions'
        editions(window)
        # On the Video page, right after Chapters (design 11.1); Back returns there.
        rows = [row[0] for row in menu.video_rows()]
        assert rows.index('Edition') == rows.index('Chapters') + 1
        assert 'Edition' not in [row[0] for row in menu.main_rows()]
        assert dict((r[0], r[1]) for r in menu.video_rows())['Edition'] == 'Theatrical'
        assert menu.PARENTS['editions'] == 'video'
        menu.open_page('editions')
        assert names(menu)[1:4] == ['Theatrical Default', "Director's Cut", 'Edition 3']
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 300.0})
        click(menu, "Director's Cut")
        _, url, _, _, options = loadfile(fake)
        assert url == str(path) and options['edition'] == '1' and options['start'] == '0'
        assert window.library.entry(path).position == 300.0   # the old edition's place was saved
        load(window, fake, None, open=False)
        editions(window, current=1)
        assert "Edition: Director's Cut" in shown(fake)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        # A renderer restart reopens the file at its position in the same edition.
        window.open_source(resume=True)
        assert loadfile(fake)[4]['edition'] == '1'
        load(window, fake, None, open=False)
        editions(window, current=1)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        # E cycles; the remembered edition reopens with the file.
        QTestKey(window, K.Key_E)
        assert loadfile(fake)[4]['edition'] == '2'
        load(window, fake, None, open=False)
        editions(window, current=2)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 200.0})
        window.open_path(files['Ep 2.mkv'])
        assert 'edition' not in loadfile(fake)[4]
        assert window.library.entry(path).extras['edition'] == 2
        window.open_path(path)
        options = loadfile(fake)[4]
        assert options['edition'] == '2' and options['start'] == '200.0'
    finally:
        window.close()


def test_missing_linked_files_warn_on_the_osd(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_path(files['Ep 1.mkv'])
        window._event({'event': 'start-file'})
        window.backend.diagnostic.emit('Failed to find ordered chapter part!\n'
                                       'There are 3.000 seconds missing from the timeline!')
        assert not any('Linked' in text for text in shown(fake))
        window._event({'event': 'file-loaded'})
        assert 'Linked files of this edition are missing · 0:03 skipped' in shown(fake)
        fake.clear()
        window.backend.diagnostic.emit('Failed to find ordered chapter part!')   # while playing
        assert shown(fake) == ['Linked files of this edition are missing']
    finally:
        window.close()


def test_home_page_opens_disc_entries(tmp_path, monkeypatch, bluray):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.library.record(bluray, 600, 7200, extras={'kind': 'bluray', 'title': 5})
        window.home.refresh()
        assert window.home.list.count() == 1
        window.home.openRequested.emit(window.home.list.item(0).data(Qt.ItemDataRole.UserRole))
        assert loadfile(fake)[1] == 'bd://mpls/5' and loadfile(fake)[4]['start'] == '600.0'
    finally:
        window.close()


def test_open_folder_dialog_accepts_disc_folders(tmp_path, monkeypatch, bluray):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(local_app.QFileDialog, 'getExistingDirectory', lambda *a, **k: str(bluray / 'BDMV'))
        window.open_folder()
        assert loadfile(fake)[1] == 'bd://mpls/800'
        assert window.resolve_source('bd://mpls/800') == 'bd://mpls/800'
        assert window.resolve_source(str(bluray / 'BDMV' / 'index.bdmv')) == str((bluray / 'BDMV' / 'index.bdmv').resolve())
    finally:
        window.close()
