# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Streams and addresses in the local player (design 11.31), with a fake mpv: the manifest read
before mpv opens an HLS or DASH address (Quality's variant, the first frames' kind), live streams,
the stream's WebVTT timing, a page's playlist in the window, request headers and Recent addresses.
The manifests come from a fake fetch: nothing reaches the network."""
import json

import pytest
from PySide6.QtCore import QSettings

from luxacris import (local_addresses, local_queue, local_ytdlp, manifests, page_playlist, playback_log,
                      player_log)
from luxacris.backend import MpvBackend
from luxacris.local_addresses import HeaderError, check_headers, header_options, stripped
from test_local_player import AUDIO, loadfile, make_window, qapp  # noqa: F401
from test_local_ytdlp import all_text, copies, rows, values  # noqa: F401 (copies: a fixture)
from test_seek_target import ends


def logged(window, text):
    """How often the Playback log got a line with `text` (a line kept once with its count counts that often)."""
    return sum(playback_log.times(line) for line in window.log_window.lines if text in line)


HOST = 'https://streams.example.com'
MASTER = f'{HOST}/show/master.m3u8'
TEXT = '''#EXTM3U
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="English",LANGUAGE="en",URI="subs/en.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=9000000,RESOLUTION=1920x1080,CODECS="hvc1.2.4.L123.B0,mp4a.40.2",VIDEO-RANGE=PQ,SUBTITLES="subs"
v1080.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=4000000,RESOLUTION=1280x720,CODECS="hvc1.2.4.L93.B0,mp4a.40.2",VIDEO-RANGE=PQ,SUBTITLES="subs"
v720.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=1500000,RESOLUTION=768x432,CODECS="hvc1.2.4.L90.B0,mp4a.40.2",VIDEO-RANGE=PQ,SUBTITLES="subs"
v432.m3u8
'''
LIVE = '#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:7\n' + '#EXTINF:2.0,\ns.ts\n' * 3
VOD = '#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2.0,\ns.ts\n#EXT-X-ENDLIST\n'
SUBS = '#EXTM3U\n#EXTINF:60,\nen0.vtt\n#EXT-X-ENDLIST\n'
VTT = 'WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:126000,LOCAL:00:00:00.000\n'


@pytest.fixture
def served(monkeypatch):
    """manifests.fetch answers from ``pages`` (address -> text); every fetch is in ``seen``."""
    pages = {MASTER: TEXT, f'{HOST}/show/v1080.m3u8': VOD, f'{HOST}/show/v720.m3u8': VOD,
             f'{HOST}/show/v432.m3u8': VOD, f'{HOST}/show/subs/en.m3u8': SUBS, f'{HOST}/show/subs/en0.vtt': VTT}
    seen = []

    def fetch(url, headers=(), limit=manifests.LIMIT, timeout=manifests.TIMEOUT, cut=False, origin=None):
        seen.append((url, list(headers)))
        if url not in pages:
            raise manifests.ManifestError('HTTP 404')
        return pages[url]
    monkeypatch.setattr(manifests, 'fetch', fetch)
    return pages, seen


def streams(window):
    return local_addresses.streams_of(window)


def page(window):
    return page_playlist.page_playlist_of(window)


def started(window):
    window._event({'event': 'start-file', 'playlist_entry_id': 1})
    window._event({'event': 'property-change', 'name': 'file-format', 'data': 'hls'})
    window._event({'event': 'property-change', 'name': 'duration', 'data': 30.0})
    window._event({'event': 'file-loaded', 'playlist_entry_id': 1})
    window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})


def test_quality_picks_the_hls_variant_before_mpv_opens_it(tmp_path, monkeypatch, served):
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/quality': '720'})
    try:
        assert window.open_stream(MASTER)
        command = loadfile(fake)
        assert command[1] == MASTER
        # mpv's HLS demuxer opens the variant with the highest bandwidth up to hls-bitrate (measured).
        assert command[4]['hls-bitrate'] == '4000000'
        # DASH's choice is the script's: the height reaches it before the loadfile.
        sets = [i for i, a in enumerate(fake.calls) if a[:2] == ('set_property', 'user-data/luxacris/streams')]
        assert sets and fake.calls[sets[-1]][2] == {'height': 720} and sets[-1] < fake.calls.index(command)
        assert ('Player: stream: HLS · 3 variants (1080p, 720p, 432p) · Quality 720p: 1280x720, 4.0 Mb/s · '
                'HDR (PQ) from the manifest · manifest read in ') in window.log_window.text()
        # Best is mpv's own choice (hls-bitrate=max): nothing is passed.
        local_ytdlp.feature_of(window).set_quality('best')
        window.open_stream(MASTER)
        assert 'hls-bitrate' not in loadfile(fake)[4]
        assert fake.calls[[i for i, a in enumerate(fake.calls) if a[:2] == ('set_property', 'user-data/luxacris/streams')][-1]][2] == {'height': 0}
    finally:
        window.close()


def test_the_first_frames_of_an_hdr_stream_are_handled_as_hdr_from_the_manifest(tmp_path, monkeypatch, served):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(MASTER)
        expected = window.display.expected
        assert expected is not None and expected.kind == 'hdr' and expected.source == 'manifest'
        assert window.display.predicted() == 'hdr'
        # A stream whose manifest says nothing of its kind keeps the last video's (no prediction).
        pages, _ = served
        pages[MASTER] = TEXT.replace(',VIDEO-RANGE=PQ', '')
        window.open_stream(MASTER)
        assert window.display.expected is None
        assert 'its kind not known from the manifest' in window.log_window.text()
        # Not a manifest address: nothing is read.
        _, seen = served
        before = len(seen)
        window.open_stream(f'{HOST}/watch?v=1')
        assert len(seen) == before and window.display.expected is None
    finally:
        window.close()


def test_a_manifest_that_does_not_read_says_quality_was_not_used(tmp_path, monkeypatch, served):
    pages, _ = served
    del pages[MASTER]
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/quality': '1080'})
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    try:
        window.open_stream(MASTER)
        assert 'hls-bitrate' not in loadfile(fake)[4]          # mpv still opens it, with its own choice
        assert "Quality 1080p not used: the stream's manifest could not be read (HTTP 404)" in shown
        assert ('Player: stream: manifest not read (HTTP 404); Quality 1080p not used, mpv plays the highest '
                "variant; the first frames keep the last video's kind") in window.log_window.text()
    finally:
        window.close()


def test_an_opening_waits_for_the_manifest_and_never_opens_a_replaced_address(tmp_path, monkeypatch):
    from concurrent.futures import Future
    pending = []

    def read_async(url, headers=()):
        first, rest = Future(), Future()
        pending.append((url, first, rest))
        return first, lambda variant: rest
    monkeypatch.setattr(manifests, 'read_async', read_async)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        assert window.open_stream(MASTER)
        assert loadfile(fake) is None and window.status.text() == 'Opening video…'
        assert window.stream_url == MASTER
        # Another address meanwhile: the first one's answer opens nothing.
        window.open_stream(f'{HOST}/other.m3u8')
        pending[0][1].set_result(manifests.parse_hls(TEXT, MASTER))
        streams(window)._wait()
        assert loadfile(fake) is None
        pending[1][1].set_result(manifests.ManifestError('HTTP 500'))
        streams(window)._wait()
        assert loadfile(fake)[1] == f'{HOST}/other.m3u8'
        # One that never answers opens after MANIFEST_WAIT.
        monkeypatch.setattr(local_addresses, 'MANIFEST_WAIT', 0.0)
        window.open_stream(MASTER)
        streams(window)._wait()
        assert loadfile(fake)[1] == MASTER
        assert 'manifest not read (no answer in 0 s)' in window.log_window.text()
        # Closed while it waits: nothing opens.
        monkeypatch.setattr(local_addresses, 'MANIFEST_WAIT', 60.0)
        count = len(fake.named('loadfile'))
        window.open_stream(MASTER)
        window.close_file()
        pending[-1][1].set_result(manifests.parse_hls(TEXT, MASTER))
        streams(window)._wait()
        assert len(fake.named('loadfile')) == count
    finally:
        window.close()


def test_a_live_stream_reads_live_and_go_to_live_goes_back_to_its_edge(tmp_path, monkeypatch, served):
    pages, _ = served
    pages[f'{HOST}/show/v1080.m3u8'] = LIVE
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream('https://videos.example.com/watch?v=now')     # a page's live video first
        started(window)
        page_live(window, 'true')
        assert streams(window).page_live
        window.open_stream(MASTER)
        started(window)
        assert streams(window).live
        page_live(window, None)          # the page's video's tag goes after the stream opened: its own live stays
        assert streams(window).live
        said = logged(window, 'as its page says')
        page_live(window, 'true')        # a tag on a stream live by its manifest changes nothing
        page_live(window, None)
        assert streams(window).live and logged(window, 'as its page says') == said
        assert 'Player: stream: live · a window of 6 s, parts of 2 s' in window.log_window.text()
        assert any(line.startswith('Input: HLS · live') for line in window.info_lines()), window.info_lines()
        window._event({'event': 'property-change', 'name': 'duration', 'data': 30.0})
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 25.5})
        assert window.total.text() == 'Live'              # 4.5 s behind: where mpv plays live
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 10.0})
        assert window.total.text() == '−0:20'
        fake.clear()
        streams(window).go_live()
        assert ('seek', window.duration - 6.0, 'absolute+exact') in fake.calls
        assert window.total.text() == 'Live'              # where the viewer is going: the picture is still 20 s behind
        # A stream that is not live has its duration, and End does nothing there.
        pages[f'{HOST}/show/v1080.m3u8'] = VOD
        window.open_stream(MASTER)
        started(window)
        assert not local_addresses.is_live(window)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 10.0})
        assert window.total.text() == '0:30'
    finally:
        window.close()


def test_a_live_dash_stream_counts_its_own_part_length(tmp_path, monkeypatch, served):
    pages, _ = served
    address = f'{HOST}/show/live.mpd'
    pages[address] = ('<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="dynamic"><Period>'
                      '<AdaptationSet mimeType="video/mp4"><SegmentTemplate duration="10000" timescale="1000"/>'
                      '<Representation id="1" bandwidth="4000000" width="1920" height="1080" codecs="avc1.640028"/>'
                      '</AdaptationSet></Period></MPD>')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(address)
        started(window)
        assert streams(window).live and streams(window).target() == 10.0
        assert 'DASH live, parts of 10 s' in window.log_window.text()
        window._event({'event': 'property-change', 'name': 'duration', 'data': 100.0})
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 62.0})
        assert window.total.text() == 'Live'              # 38 s behind: within 4 of its 10-s parts
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 55.0})
        assert window.total.text() == '−0:45'
        fake.clear()
        streams(window).go_live()
        assert ('seek', window.duration - 30.0, 'absolute+exact') in fake.calls
    finally:
        window.close()


def test_the_stream_line_names_the_part_length_of_a_live_stream_only(tmp_path, monkeypatch, served):
    pages, _ = served
    mpd = ('<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="{}"><Period>'
           '<AdaptationSet mimeType="video/mp4"><SegmentTemplate duration="1920" timescale="1000"/>'
           '<Representation id="1" bandwidth="4000000" width="1920" height="1080" codecs="avc1.640028"/>'
           '</AdaptationSet></Period></MPD>')
    pages[f'{HOST}/show/now.m3u8'] = LIVE                 # a live media playlist opened itself
    pages[f'{HOST}/show/live.mpd'] = mpd.format('dynamic')
    pages[f'{HOST}/show/film.mpd'] = mpd.format('static')
    pages[f'{HOST}/show/film.m3u8'] = VOD
    window, _fake = make_window(tmp_path, monkeypatch)
    try:
        lines = {}
        for name in ('now.m3u8', 'live.mpd', 'film.mpd', 'film.m3u8'):
            before = window.log_window.text()
            window.open_stream(f'{HOST}/show/{name}')
            started(window)
            lines[name] = [line for line in window.log_window.text()[len(before):].splitlines()
                           if 'Player: stream: ' in line and ('HLS' in line or 'DASH' in line)]
        assert any('HLS live, parts of 2 s' in line for line in lines['now.m3u8']), lines
        assert any('DASH live, parts of 1.92 s' in line for line in lines['live.mpd']), lines
        for name in ('film.mpd', 'film.m3u8'):
            assert lines[name] and not any('parts of' in line for line in lines[name]), lines
    finally:
        window.close()


def test_the_streams_webvtt_cues_are_moved_where_x_timestamp_map_puts_them(tmp_path, monkeypatch, served):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(MASTER)
        started(window)
        tracks = [t for t in AUDIO if t['type'] != 'sub'] + [
            {'id': 1, 'type': 'sub', 'codec': 'webvtt', 'lang': 'en', 'external': False},
            {'id': 2, 'type': 'sub', 'codec': 'subrip', 'external': True}]
        window._event({'event': 'property-change', 'name': 'track-list', 'data': tracks})
        assert 'stream subtitles: WebVTT cues moved by +1.4 s' in window.log_window.text()
        window._event({'event': 'property-change', 'name': 'sid', 'data': 1})
        assert ('sub-delay', 1.4) in fake.sets()[-3:]
        # The user's own delay adds to it; a file added to the stream is not moved.
        window.set_subtitle_delay(0.5)
        assert fake.sets()[-1] == ('sub-delay', 1.9)
        window._event({'event': 'property-change', 'name': 'sid', 'data': 2})
        assert [s for s in fake.sets() if s[0] == 'sub-delay'][-1] == ('sub-delay', 0.5)
    finally:
        window.close()


def test_an_hls_stream_opens_with_its_subtitle_cues_dropped_at_a_seek(tmp_path, monkeypatch, served):
    """An HLS stream's file carries mpv's sub-clear-on-seek (mpv shows its WebVTT cues once more after every seek
    otherwise), as a per-file option of its loadfile, its Quality reopen too, and an HLS address whose manifest
    did not read (by its name); a DASH stream, a page, a web video file and a local file opened next carry none,
    and the player never sets it while playing."""
    pages, _ = served
    pages[f'{HOST}/show/film.mpd'] = (
        '<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static"><Period>'
        '<AdaptationSet mimeType="video/mp4"><SegmentTemplate duration="1920" timescale="1000"/>'
        '<Representation id="1" bandwidth="4000000" width="1920" height="1080" codecs="avc1.640028"/>'
        '</AdaptationSet></Period></MPD>')
    film = tmp_path / 'film.mkv'
    film.write_bytes(bytes(64))
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(MASTER)
        assert loadfile(fake)[4]['sub-clear-on-seek'] == 'yes'
        started(window)
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        window._event({'event': 'property-change', 'name': 'sid', 'data': 1})
        local_ytdlp.feature_of(window).set_quality('720')       # opened again at another Quality
        window.open_stream(MASTER)
        assert loadfile(fake)[4]['sub-clear-on-seek'] == 'yes' and loadfile(fake)[4]['hls-bitrate'] == '4000000'
        window.open_stream(f'{HOST}/show/gone.m3u8')            # its manifest answers 404: opened by its name
        streams(window)._wait()
        command = loadfile(fake)
        assert command[1] == f'{HOST}/show/gone.m3u8' and command[4]['sub-clear-on-seek'] == 'yes', command
        for url in (f'{HOST}/show/film.mpd', PAGE, f'{HOST}/clips/walk.mp4', None):   # with no close between
            if url:
                window.open_stream(url)
                streams(window)._wait()
            else:
                window.open_path(str(film))
            command = loadfile(fake)
            assert command[1] == (url or str(film)) and 'sub-clear-on-seek' not in command[4], command
        assert not [s for s in fake.sets() if s[0] == 'sub-clear-on-seek']
    finally:
        window.close()


# ------------------------------------------------------------------ a page's playlist
PAGE = 'https://videos.example.com/playlist?list=pl'
ENTRIES = [{'filename': 'https://videos.example.com/watch?v=e1', 'id': 3, 'title': 'Entry 1', 'current': True,
            'playing': True, 'playlist-path': PAGE},
           {'filename': 'https://videos.example.com/watch?v=e2', 'id': 4, 'title': 'Entry 2', 'playlist-path': PAGE},
           {'filename': 'https://videos.example.com/watch?v=e3', 'id': 5, 'playlist-path': PAGE}]


SIX = [{'filename': f'https://videos.example.com/watch?v=s{n}', 'id': 10 + n, 'title': f'Song {n}',
        'playlist-path': PAGE} for n in range(6)]


def expanded(window, current=0, page=ENTRIES):
    """mpv expanded the page into ``page``'s entries (its redirect, once per page: the backend and the window follow
    them) and plays entry ``current``."""
    ids = [e['id'] for e in page]
    if not set(ids) <= page_playlist.page_playlist_of(window).ids:
        window._event({'event': 'end-file', 'reason': 'redirect', 'playlist_entry_id': 1, 'inserted_ids': ids})
    window.backend.expanded = set(ids)
    entries = [{k: v for k, v in e.items() if k not in ('current', 'playing')} for e in page]
    entries[current].update(current=True, playing=True)
    window.backend.current_entry = entries[current]['id']      # the backend's own at start-file
    window._event({'event': 'start-file', 'playlist_entry_id': entries[current]['id']})
    window._event({'event': 'property-change', 'name': 'playlist', 'data': entries})
    window._event({'event': 'file-loaded', 'playlist_entry_id': entries[current]['id']})
    window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})


def redirect(parent, first, count):
    return {'event': 'end-file', 'reason': 'redirect', 'playlist_entry_id': parent,
            'playlist_insert_id': first, 'playlist_insert_num_entries': count}


def dispatch(backend, *messages):
    for message in messages:
        backend.lines.append(json.dumps(message).encode())
    backend._dispatch()


def test_the_backend_follows_the_entries_mpv_expands_a_page_into():
    qapp()
    backend = MpvBackend()
    seen = []
    backend.event.connect(seen.append)
    backend.load_request, backend.load_entry = None, 2

    dispatch(backend, {'event': 'start-file', 'playlist_entry_id': 2},
             redirect(2, 3, 3),
             {'event': 'start-file', 'playlist_entry_id': 3}, {'event': 'file-loaded'})
    assert seen[1]['inserted_ids'] == [3, 4, 5]
    assert backend.expanded == {3, 4, 5} and backend.load_entry == 3
    assert [m['event'] for m in seen] == ['start-file', 'end-file', 'start-file', 'file-loaded']
    # Next (mpv's own, or the window's playlist-play-index): its events are the open address's too.
    dispatch(backend, {'event': 'end-file', 'reason': 'stop', 'playlist_entry_id': 3},
             {'event': 'start-file', 'playlist_entry_id': 5}, {'event': 'file-loaded'})
    assert backend.load_entry == 5 and seen[-1]['event'] == 'file-loaded'
    # Another address: what was expanded is forgotten; a late event of an entry is stale again.
    backend.expanded, backend.load_entry = set(), 9
    dispatch(backend, {'event': 'start-file', 'playlist_entry_id': 4}, {'event': 'file-loaded'})
    assert backend.load_entry == 9 and seen[-1]['event'] == 'start-file'


def test_a_pages_playlist_is_the_windows_playlist(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(PAGE)
        expanded(window)
        assert window.loaded and not window.loading
        menu = window.settings_menu
        assert ('Playlist', '1/3', 'playlist-play', 'queue') in menu.main_rows()
        menu.options('queue')
        assert {'Entry 1', 'Entry 2', 'videos.example.com · watch'} <= set(rows(menu))
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel
        headings = [label.text() for label in menu.body.findChildren(
            QLabel, options=Qt.FindChildOption.FindDirectChildrenOnly)]
        assert headings[:2] == ["This page's playlist · 3 videos", 'Playlist']     # then the playlist of files
        # Next and Previous follow mpv's playlist.
        assert window.next_button.isEnabled() and not window.previous_button.isEnabled()
        assert window.next_button.toolTip().startswith('Next: Entry 2')
        fake.clear()
        window.play_neighbor(1)
        assert ('playlist-play-index', 1) in fake.calls
        expanded(window, 1)
        assert window.previous_button.isEnabled() and window.next_button.isEnabled()
        window.play_neighbor(-1)
        assert ('playlist-play-index', 0) in fake.calls
        # A row plays its entry.
        menu.options('queue')
        fake.clear()
        opens = window.asked_open
        rows(menu)['videos.example.com · watch'].click()
        assert ('playlist-play-index', 2) in fake.calls and window.asked_open is not opens     # an open asked
        # mpv opens an entry itself: the window shows it opening (mpv's script keeps it open at its end, for Up
        # next: test_youtube_playlist_mpv).
        fake.clear()
        window._event({'event': 'start-file', 'playlist_entry_id': 5})
        assert window.loading and not [s for s in fake.sets() if 'keep-open' in s[0]]
    finally:
        window.close()


def page_title(window, data):
    """mpv's ytdl hook set (a str) or cleared (None) the entry's tag for the page's playlist title."""
    window._event({'event': 'property-change', 'name': page_playlist.PAGE_TITLE, 'data': data})


def isolated(title, count=3):
    """The heading for a page's title: the title set apart in its own direction, then the count."""
    return f'\u2068{title}\u2069 · {count} videos'


def heading(window):
    """The Playlist page's heading over a page's entries."""
    from PySide6.QtWidgets import QLabel
    menu = window.settings_menu
    menu.options('queue')
    return next(label.text() for label in menu.body.findChildren(QLabel) if label.text().endswith(' videos'))


def test_a_pages_playlist_is_headed_by_the_pages_own_title(tmp_path, monkeypatch):
    """An entry gives its page's title for the playlist (yt-dlp's, through mpv's ytdl hook): the Playlist page
    heads the entries with it, keeps it while the next entry opens, and forgets it with the address."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        assert page_playlist.PAGE_TITLE in window.observed_properties()
        window.open_stream(PAGE)
        expanded(window)
        assert heading(window) == "This page's playlist · 3 videos"        # until an entry gives it
        page_title(window, '  Evening\nwalks\t')
        assert heading(window) == isolated('Evening walks')
        page_title(window, None)                                            # the next entry opens
        expanded(window, 1)
        page_title(window, '')
        assert heading(window) == isolated('Evening walks')
        page_title(window, PAGE)                                            # an address is no title
        assert heading(window) == isolated('Evening walks')
        page_title(window, 'x' * 200)
        assert heading(window) == isolated('x' * 120)
        window.close_file()
        window.open_stream(PAGE)
        expanded(window)
        assert heading(window) == "This page's playlist · 3 videos"
        page_title(window, 'Evening walks')
        window.open_stream(PAGE + '2')                                      # another page, opened over it
        expanded(window)
        assert heading(window) == "This page's playlist · 3 videos"
    finally:
        window.close()


def page_live(window, data):
    """mpv's ytdl hook set (a str) or cleared (None) the video's tag for yt-dlp's is_live."""
    window._event({'event': 'property-change', 'name': local_addresses.PAGE_LIVE, 'data': data})


def test_a_pages_live_video_is_live_while_its_tag_says_so(tmp_path, monkeypatch):
    """A page's video that yt-dlp calls live (mpv's ytdl hook tags it): the clock reads Live or how far behind,
    Go to live goes back, the Playback log says why; not for another value, a tag that arrives while another
    address's manifest is read, or once the tag is gone or the video closed."""
    window, fake = make_window(tmp_path, monkeypatch)
    page = 'https://videos.example.com/watch?v=now'
    try:
        assert local_addresses.PAGE_LIVE in window.observed_properties()
        window.open_stream(page)
        started(window)                                      # its duration: 30 s
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 25.5})
        for value in ('false', None, 1):
            page_live(window, value)
            assert not local_addresses.is_live(window) and window.total.text() == '0:30'
        page_live(window, 'True ')
        assert local_addresses.is_live(window) and window.total.text() == 'Live'
        assert 'Player: stream: live, as its page says' in window.log_window.text()
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 10.0})
        assert window.total.text() == '−0:20'
        fake.clear()
        streams(window).go_live()
        assert ('seek', window.duration - 12.0, 'absolute+exact') in fake.calls     # 3 parts of 4 s (mpv has not said what it opened)
        ends(window, fake)
        duration, window.duration = window.duration, 0.0     # mpv has no duration yet: no seek (it would be the start)
        fake.clear()
        streams(window).go_live()
        assert fake.named('seek') == [] and fake.calls[-1][:2] == ('show-text', 'Live point not known yet')
        window.duration = duration
        page_live(window, None)                              # the tag went: live no longer
        assert not local_addresses.is_live(window) and window.total.text() == '0:30'
        window.close_file()
        page_live(window, 'true')                            # no address open
        assert not streams(window).live
        streams(window).waiting = ('another address', page)    # its manifest is read: a late tag is not its
        window.stream_url = page
        page_live(window, 'true')
        assert not streams(window).live
    finally:
        window.close()


def edl(*formats):
    """The edl:// address mpv's ytdl hook opens for a page's video: each format (media type or None, w, h, address,
    and a video's fps and byterate: 30 and 25000 unless given) a stream of its own, as the hook writes them (None: no
    !delay_open, as without its all_formats), then the video's tags."""
    streams = []
    for media, w, h, address, *rates in formats:
        fps, byterate = rates or (30, 25000)
        head = ['!new_stream', '!no_clip', '!no_chapters']
        if media == 'video':
            head += [f'!delay_open,media_type=video,codec=h264,w={w},h={h},fps={fps}',
                     f'!track_meta,title=%0%,byterate={byterate},program_id=0']
        elif media:
            head += [f'!delay_open,media_type={media},codec=aac,samplerate=48000',
                     '!track_meta,title=%3%Ton,byterate=0']
        streams.append(';'.join(head + [f'%{len(address)}%{address}']))
    title = 'Grüße, live; now'
    return 'edl://' + ';'.join(streams + [f'!global_tags,title=%{len(title.encode())}%{title},is_live=%4%True'])


def track_list(w, h, fps=None, bitrate=None):
    """mpv's track-list with its selected video of ``w`` × ``h``, its demux-fps and hls-bitrate (each when given:
    mpv gives none of 0)."""
    given = {key: value for key, value in (('demux-w', w), ('demux-h', h), ('demux-fps', fps), ('hls-bitrate', bitrate))
             if value is not None}
    return [{'id': 1, 'type': 'video', 'selected': False, 'demux-w': 1920, 'demux-h': 1080},
            {'id': 2, 'type': 'video', 'selected': True, **given},
            {'id': 1, 'type': 'audio', 'selected': True}]


def test_mpvs_edl_address_is_read_as_mpv_reads_it():
    """Each !new_stream starts a stream, except while one has no part (entries before it are its); its !delay_open
    entries name its media and the video's size and frame rate, the !track_meta after the video's its bitrate
    (byterate × 8); its first address is its own (later ones are parts played after it); %n% takes n bytes as they
    are, separators included, n read as C reads a number (010 octal, 0x hexadecimal), and the text after them starts
    the next entry where it is no ','; a line's end ends an entry as ';' does; '#' at an entry's start skips its
    line; an empty name is none. Only video streams with an HLS or DASH address count, where any stream names its
    media."""
    def esc(text):
        return f'%{len(text.encode())}%{text}'
    title = 'Grüße; a=b, c'
    text = (f'{esc("a.mp4")};!new_stream;!delay_open,media_type=video,codec=h264,w=640,h=360,fps=30;'
            f'!track_meta,title={esc(title)},byterate=2;!delay_open,media_type=audio,codec=aac;'
            f'!track_meta,byterate=1;{esc("b.m3u8?x=1,2")};{esc("c.mpd")}\n!new_stream\n{esc("e.m3u8")},'
            f'length=10;!global_tags,title={esc(title)}')
    assert local_addresses.edl_streams(text) == [((), None, 'a.mp4'),
                                                 (('video', 'audio'), (640, 360, 30, 16), 'b.m3u8?x=1,2'),
                                                 ((), None, 'e.m3u8')]
    assert local_addresses.edl_videos(text) == [((640, 360, 30, 16), 'b.m3u8?x=1,2')]
    first = '!delay_open,media_type=video,w=2,h=1;!track_meta,byterate=3;!new_stream;# g.m3u8\n%010%abcdefghij;f'
    assert local_addresses.edl_streams(first) == [(('video',), (2, 1, 0, 24), 'abcdefgh')]
    more = ('%0xa%abcdefghijk;x;!new_stream;=g.mpd;!new_stream;!delay_open,media_type=video,w=1,h=1;!new_stream;'
            'file=h.mpd')
    assert local_addresses.edl_streams(more) == [((), None, 'abcdefghij'), ((), None, '=g.mpd'),
                                                 (('video',), (1, 1, 0, 0), None), ((), None, 'h.mpd')]
    assert local_addresses.edl_streams('file=a.m3u8,file=b.m3u8') == [((), None, 'a.m3u8')]      # a name's first
    for bad in ('%3%ab', '%x%a', '%3x', '!new_stream;title=%9%'):
        with pytest.raises(ValueError):
            local_addresses.edl_streams(bad)


def test_a_pages_live_video_takes_its_part_length_from_the_manifest_mpv_opened(tmp_path, monkeypatch, served):
    """The manifest mpv plays a page's live video from gives its parts' length, read without request headers: in
    the edl:// address mpv's ytdl hook opens, the video format of the playing track's size, frame rate and bitrate,
    else the first of its size, else the first video format; a master playlist's through its highest variant,
    which mpv plays. 4 s is assumed until it answers, where mpv plays no manifest or it is not read (the Playback
    log says why), and once the tag is gone; an answer for a video no longer open, or no longer live, is not used."""
    pages, seen = served
    pages[f'{HOST}/live/index.m3u8'] = LIVE                                  # parts of 2 s
    pages[f'{HOST}/live/master.m3u8'] = ('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=900000,RESOLUTION=1280x720\nlow.m3u8\n'
                                         '#EXT-X-STREAM-INF:BANDWIDTH=5000000,RESOLUTION=1920x1080\nhigh.m3u8\n')
    pages[f'{HOST}/live/high.m3u8'] = LIVE.replace('TARGETDURATION:2', 'TARGETDURATION:6')
    pages[f'{HOST}/live/low.m3u8'] = LIVE.replace('TARGETDURATION:2', 'TARGETDURATION:5')
    pages[f'{HOST}/live/audio.m3u8'] = LIVE.replace('TARGETDURATION:2', 'TARGETDURATION:3')
    pages[f'{HOST}/live/twice.m3u8'] = '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=2x2\nmaster.m3u8\n'
    pages[f'{HOST}/live/untimed.m3u8'] = '#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:7\n#EXTINF:2.0,\ns.ts\n'
    pages[f'{HOST}/live/seven.m3u8'] = LIVE.replace('TARGETDURATION:2', 'TARGETDURATION:7')
    pages[f'{HOST}/live/eight.m3u8'] = LIVE.replace('TARGETDURATION:2', 'TARGETDURATION:8')
    small = f'{HOST}/live/index.m3u8?token=a,b;c'
    pages[small] = LIVE
    window, fake = make_window(tmp_path, monkeypatch, settings={'addresses/headers': 'X-Token: s3cr3t',
                                                                'addresses/header_sites': 'example.com'})
    page = 'https://videos.example.com/watch?v=now'
    formats = edl(('audio', 0, 0, f'{HOST}/live/audio.m3u8'), ('video', 1920, 1080, f'{HOST}/live/high.m3u8'),
                  ('video', 320, 180, small))

    def opened(address, seconds, tracks=None, error='success'):
        """The tag arrives, mpv says it opened ``address`` (and its track-list): Go to live goes back 3 parts of
        ``seconds``."""
        page_live(window, None)
        page_live(window, 'true')
        assert streams(window).target() == 4.0                              # until it answers
        fake.reply(window, 'stream-open-filename', address)
        fake.reply(window, 'track-list', tracks, error)
        streams(window).go_live()      # the target of the seek that runs (the first go to live's), or its own
        assert window.shown_position() == window.duration - 3 * seconds, address

    def said(text):
        return logged(window, f'Player: stream: {text}')

    try:
        window.open_stream(page)
        started(window)                                      # its duration: 30 s
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 20.0})
        page_live(window, 'false')
        assert fake.queries('stream-open-filename') == []    # not live: nothing is asked
        page_live(window, 'true')
        assert window.total.text() == 'Live'                 # 10 s behind: within 4 parts of 4 s
        fake.reply(window, 'stream-open-filename', f'{HOST}/live/index.m3u8')
        assert window.total.text() == '−0:10'                # not within 4 parts of 2 s
        assert 'Player: stream: parts of 2 s, as its manifest says' in window.log_window.text()
        fake.clear()
        streams(window).go_live()
        assert ('seek', window.duration - 6.0, 'absolute+exact') in fake.calls
        monkeypatch.setattr(local_ytdlp.feature_of(window), 'quality', '720')
        opened(f'{HOST}/live/master.m3u8', 6.0)              # the highest bandwidth's playlist, whatever Quality says
        fetched = len(seen)
        opened(f'{HOST}/live/twice.m3u8', 4.0)               # its variant is a master too: not followed further
        assert said('parts of 4 s assumed (its manifest gives no part length)') == 1 and len(seen) == fetched + 2
        opened(formats, 2.0, track_list(320, 180))           # the playing video's format
        opened(formats, 6.0, track_list(1920, 1080))
        assert said("no format of the playing video's size") == 0
        twins = edl(('video', 1920, 1080, f'{HOST}/live/index.m3u8'), ('video', 1280, 720, f'{HOST}/live/low.m3u8', 30,
                    25000), ('video', 1280, 720, f'{HOST}/live/audio.m3u8', 30, 50000),
                    ('video', 1280, 720, f'{HOST}/live/high.m3u8', 60, 50000),
                    ('video', 1280, 720, f'{HOST}/live/seven.m3u8', 0, 50000),
                    ('video', 1280, 720, f'{HOST}/live/eight.m3u8', 30, 0))
        opened(twins, 6.0, track_list(1280, 720, 60.0, 400000))      # one size: its frame rate and bitrate
        opened(twins, 3.0, track_list(1280, 720, 30.0, 400000))
        opened(twins, 5.0, track_list(1280, 720, 30.0, 200000))
        opened(twins, 7.0, track_list(1280, 720, None, 400000))      # a frame rate of 0: mpv gives none
        opened(twins, 8.0, track_list(1280, 720, 30.0))              # a bitrate of 0: mpv gives none
        opened(twins, 5.0, track_list(1280, 720, 25.0))              # none of them all: the first of its size
        sizeless = edl(('video', 0, 0, f'{HOST}/live/high.m3u8', 30, 100000), ('video', 0, 0, f'{HOST}/live/low.m3u8',
                       30, 50000))
        opened(sizeless, 5.0, track_list(None, None, 30.0, 400000))  # no size: mpv gives none of 0
        assert said("no format of the playing video's size") == 0
        opened(formats, 6.0, track_list(640, 360))           # none of its size: the first video format
        assert said("no format of the playing video's size: its first one is read") == 1
        opened(formats, 6.0, None, 'property unavailable')
        assert said('mpv did not say which video plays: its first format is read') == 1
        opened(edl((None, 0, 0, f'{HOST}/live/low.m3u8'), (None, 0, 0, small)), 5.0, track_list(320, 180))
        for address, why in ((edl(('audio', 0, 0, f'{HOST}/live/audio.m3u8'), ('video', 320, 180, f'{HOST}/a.mp4')),
                              'none of its formats is an HLS or DASH video'),
                             ('edl://%99%a.m3u8', 'its list of formats does not parse: a %n% value past the end'),
                             (None, 'mpv did not say what it opened'),
                             (f'{HOST}/live/a.mp4', 'mpv opened no manifest of its own'),
                             (f'{HOST}/live/gone.m3u8', 'its manifest: HTTP 404'),
                             (f'{HOST}/live/untimed.m3u8', 'its manifest gives no part length')):
            opened(address, 4.0, track_list(320, 180))
            assert f'Player: stream: parts of 4 s assumed ({why})' in window.log_window.text(), address
        assert seen and all(headers == [] for _, headers in seen)      # the site's saved headers are not sent

        before = said('parts of 4 s assumed (mpv did not say what it opened)')
        monkeypatch.setattr(window, 'query', lambda prop, callback: None)    # no mpv to ask
        page_live(window, None)
        page_live(window, 'true')
        assert said('parts of 4 s assumed (mpv did not say what it opened)') == before + 1

        def address_only(prop, callback):                    # mpv answers what it opened, not its tracks
            if prop == 'stream-open-filename':
                callback(formats)
                return 1
            return None
        monkeypatch.setattr(window, 'query', address_only)
        page_live(window, None)
        page_live(window, 'true')
        assert streams(window).target() == 6.0 and said('mpv did not say which video plays') == 2
        del window.query

        page_live(window, None)
        page_live(window, 'true')
        fake.reply(window, 'stream-open-filename', formats)
        page_live(window, None)                              # the tag went before mpv said its tracks
        fetched = len(seen)
        fake.reply(window, 'track-list', track_list(320, 180))
        assert streams(window).target() == 4.0 and len(seen) == fetched

        page_live(window, None)
        page_live(window, 'true')
        page_live(window, None)                              # the tag went before mpv answered
        page_live(window, 'true')
        fetched = len(seen)
        fake.reply(window, 'stream-open-filename', f'{HOST}/live/index.m3u8')   # both asks answered: the last one's
        assert streams(window).target() == 2.0 and len(seen) == fetched + 1      # the other's is not read
        window._event({'event': 'end-file', 'reason': 'redirect'})   # mpv replaced the address by its entries
        assert streams(window).target() == 4.0
        page_live(window, 'true')
        fake.reply(window, 'stream-open-filename', f'{HOST}/live/index.m3u8')
        assert streams(window).target() == 2.0
        page_live(window, None)                              # gone: its length goes with it
        assert streams(window).target() == 4.0
        page_live(window, 'true')
        window.close_file()                                  # closed before mpv answered
        fetched = len(seen)
        fake.reply(window, 'stream-open-filename', f'{HOST}/live/index.m3u8')
        assert streams(window).target() == 4.0 and len(seen) == fetched
    finally:
        window.close()


def test_a_pages_live_manifest_read_ends_when_it_does_not_answer_or_is_no_longer_wanted(tmp_path, monkeypatch):
    """Its read is told to stop (then(False): it never follows a variant) once it answered, when it has not
    answered in PAGE_WAIT (4 s assumed, and said), and when the tag went meanwhile (its wait looks every 20 ms
    on a timer, late on a loaded machine: up to 5 s here)."""
    from concurrent.futures import Future
    from test_local_audio_extras import until
    asked, answers = [], []

    def read_async(url, headers=()):
        asked.append(url)
        return answers.pop(0), asked.append
    monkeypatch.setattr(manifests, 'read_async', read_async)
    window, fake = make_window(tmp_path, monkeypatch)
    address = f'{HOST}/live/index.m3u8'

    def ask(answer):
        asked.clear()
        answers.append(answer)
        page_live(window, None)
        page_live(window, 'true')
        fake.reply(window, 'stream-open-filename', address)
    try:
        window.open_stream('https://videos.example.com/watch?v=now')
        started(window)
        done = Future()
        done.set_result(manifests.Stream('hls', live=True, target=3.0))
        ask(done)
        assert asked == [address, False] and streams(window).target() == 3.0
        monkeypatch.setattr(local_addresses, 'PAGE_WAIT', 0.0)
        ask(Future())                                        # no answer, and no time left
        assert asked == [address, False] and streams(window).target() == 4.0
        assert 'Player: stream: parts of 4 s assumed (its manifest: no answer in 0 s)' in window.log_window.text()
        monkeypatch.setattr(local_addresses, 'PAGE_WAIT', 30.0)
        ask(Future())
        assert asked == [address]                            # still asked
        page_live(window, None)                              # the tag went
        assert until(lambda: asked == [address, False])
    finally:
        window.close()


def test_an_entry_of_a_pages_playlist_is_live_until_the_next_one_opens(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(PAGE)
        expanded(window)
        page_live(window, 'true')
        assert local_addresses.is_live(window)
        page_live(window, None)                              # the next entry opens: its hook sets its own tags
        expanded(window, 1)
        assert not local_addresses.is_live(window)
        page_live(window, 'true')
        window.backend.current_entry = 4
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 12.25})
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('1080')
        # mpv opens the entry again at its newest part, as it opened, not at the place it plays
        assert ('set_property', 'user-data/luxacris/ytdlp-resume', {'entry': 4, 'start': 0.0}) in fake.calls
        assert ('playlist-play-index', 'current') in fake.calls
    finally:
        window.close()


def test_a_pages_title_reaches_the_open_playlist_page_and_keeps_its_direction(tmp_path, monkeypatch):
    """The title arrives after the entry loaded, with the Playlist page open: the page shows it. A right-to-left
    title keeps the count after it, and no character in it can turn the line around or break it."""
    from PySide6.QtWidgets import QLabel
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(PAGE)
        expanded(window)
        menu = window.settings_menu
        menu.options('queue')
        menu.show()
        menu.refresh_status()
        page_title(window, 'Evening walks')
        menu.refresh_status()
        shown = [label.text() for label in menu.body.findChildren(QLabel) if label.text().endswith(' videos')]
        assert shown == [isolated('Evening walks')]
        hebrew = '\u05e9\u05d9\u05e8\u05d9\u05dd 2024'
        page_title(window, f'\u202e{hebrew}\u200f\x07\x1b')
        assert heading(window) == isolated(hebrew)
        page_title(window, 'a \u202e b')                                   # one space where a mark stood
        assert heading(window) == isolated('a b')
        page_title(window, f'abc\u2069 {hebrew}')                           # would end the heading's isolate early
        assert heading(window) == isolated(f'abc {hebrew}')
        # Unicode's bidirectional controls, written out here: each one is dropped.
        for mark in ('\u061c', '\u200e', '\u200f', '\u202a', '\u202b', '\u202c', '\u202d', '\u202e',
                     '\u2066', '\u2067', '\u2068', '\u2069'):
            page_title(window, f'abc{mark}d')
            assert heading(window) == isolated('abcd'), hex(ord(mark))
        family = '\U0001f468\u200d\U0001f469\u200d\U0001f467'                  # joined by U+200D
        england = '\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f'   # tag characters
        persian = '\u0645\u06cc\u200c\u0634\u0648\u062f'                        # U+200C between its letters
        page_title(window, f'{family} {england} {persian}')
        assert heading(window) == isolated(f'{family} {england} {persian}')
    finally:
        window.close()


def test_a_late_title_of_the_last_page_is_not_the_next_ones(tmp_path, monkeypatch):
    """The last page's entry gives its title after another address was asked for: the new page's entries are
    not headed by it, whether that address opens at once or waits for its manifest."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(PAGE)
        expanded(window)
        page_title(window, 'Old page')
        window.open_stream(PAGE + '2')
        window.backend.expanded = set()                 # the backend's own at loadfile (the fake sends it)
        page_title(window, 'Old page')                  # the old entry's tag, still on its way
        expanded(window)
        assert heading(window) == "This page's playlist · 3 videos"
        page_title(window, 'New page')
        assert heading(window) == isolated('New page')
        window.backend.expanded = {3, 4, 5}             # an HLS address waits for its manifest; mpv plays on
        streams = local_addresses.streams_of(window)
        streams.waiting = (streams.token, 'https://cdn.example.com/a.m3u8', None, None, None, 0.0)
        page_title(window, 'Old page')
        assert heading(window) == isolated('New page')
    finally:
        window.close()


def test_up_next_counts_down_to_the_pages_next_entry(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(PAGE)
        expanded(window)
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert window.up_next_active() and window.up_next_target.name == 'Entry 2'
        fake.clear()
        window.play_up_next()
        assert ('playlist-play-index', 1) in fake.calls
        # The last entry: nothing next (Repeat ▸ The whole playlist goes back to the first).
        expanded(window, 2)
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert not window.up_next_active()
    finally:
        window.close()


@pytest.mark.parametrize('snapshot', ['before failure', 'between failure and start', 'after start'])
def test_an_entry_that_fails_says_why_and_the_next_one_plays(tmp_path, monkeypatch, snapshot):
    window, fake = make_window(tmp_path, monkeypatch)
    shown = []
    try:
        window.open_stream(PAGE)
        backend = window.backend
        dispatch(backend, {'event': 'start-file', 'playlist_entry_id': 2},
                 {'event': 'property-change', 'name': 'playlist', 'data': [{'id': 2, 'filename': PAGE}]},
                 redirect(2, 3, 2), {'event': 'start-file', 'playlist_entry_id': 3},
                 {'event': 'client-message', 'args': ['luxacris-entry', 'r1', '3', ENTRIES[0]['filename']]},
                 {'event': 'client-message', 'args': ['luxacris-entry-applied', 'r1']})
        assert not page(window).page_entries()
        backend.last_log += '\n[ytdl_hook] ERROR: [youtube] e1: Private video.'
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        fake.clear()
        if snapshot == 'before failure':
            dispatch(backend, {'event': 'property-change', 'name': 'playlist', 'data': ENTRIES[:2]})
        dispatch(backend, {'event': 'end-file', 'reason': 'error', 'playlist_entry_id': 3,
                           'file_error': 'loading failed'})
        assert window.stack.currentWidget() is window.video and window.error_banner.isHidden()
        if snapshot == 'between failure and start':
            dispatch(backend, {'event': 'property-change', 'name': 'playlist',
                               'data': [dict(ENTRIES[0], playing=False), ENTRIES[1]]})
        dispatch(backend, {'event': 'start-file', 'playlist_entry_id': 4},
                 {'event': 'property-change', 'name': 'playlist',
                  'data': [dict(ENTRIES[0], current=False, playing=False),
                           dict(ENTRIES[1], current=True, playing=True)]},
                 {'event': 'file-loaded'})
        assert window.loaded and window.stack.currentWidget() is window.video and window.stream_url == PAGE
        assert not asked(fake) and not fake.named('stop')
        assert 'Could not open this entry: The video is private. · the next one opens' in shown
        assert 'Player: playlist entry not opened: The video is private.' in window.log_window.text()
        window.settings_menu.options('queue')
        assert 'Entry 1 Failed · The video is private.' in values(window.settings_menu)
        assert ('Playlist', '2/2', 'playlist-play', 'queue') in window.settings_menu.main_rows()
    finally:
        window.close()


def test_the_last_entry_to_fail_ends_the_page(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(PAGE)
        backend = window.backend
        dispatch(backend, {'event': 'start-file', 'playlist_entry_id': 2}, redirect(2, 3, 2))
        fake.clear()
        for row in ENTRIES[:2]:
            dispatch(backend, {'event': 'start-file', 'playlist_entry_id': row['id']},
                     {'event': 'client-message', 'args': ['luxacris-entry', f"r{row['id']}", str(row['id']),
                                                          row['filename']]},
                     {'event': 'client-message', 'args': ['luxacris-entry-applied', f"r{row['id']}"]})
            backend.last_log += '\n[ytdl_hook] ERROR: [youtube] entry: Private video.'
            dispatch(backend, {'event': 'end-file', 'reason': 'error', 'playlist_entry_id': row['id'],
                               'file_error': 'loading failed'})
            if row is ENTRIES[0]:
                assert window.stack.currentWidget() is window.video and window.error_banner.isHidden()
        dispatch(backend, {'event': 'property-change', 'name': 'playlist',
                           'data': [dict(ENTRIES[0], current=False, playing=False), ENTRIES[1]]})
        assert window.stack.currentWidget() is window.home and 'The video is private.' in window.error_banner.message()
        assert not asked(fake) and not fake.named('stop')
    finally:
        window.close()


def asked(fake):
    return [call[1] for call in fake.calls if call[0] == 'playlist-play-index']


def test_shuffle_plays_a_pages_playlist_in_an_order_of_its_own(tmp_path, monkeypatch):
    """Playlist ▸ Shuffle: Next, Previous and Up next go through the page's entries in a shuffled order, the entry
    playing first; the list keeps its order. Played through, the page stops (Repeat ▸ The whole playlist goes
    round, and the buttons follow Repeat). Turned on again, a new order from the entry playing; off, the page's."""
    window, fake = make_window(tmp_path, monkeypatch)
    shown = []
    try:
        queue = local_queue.queue_of(window)
        window.shuffler.seed(7)
        window.set_shuffle(True)
        window.open_stream(PAGE)
        expanded(window, 0, SIX)
        order = [0, 5, 1, 4, 2, 3]                    # random.Random(7)'s order of the other five
        assert page(window).order == order
        assert window.next_button.toolTip().startswith('Next: Song 5') and not window.previous_button.isEnabled()
        assert window.previous_button.toolTip() == 'No previous video'   # play_neighbor's words for a page
        for at, following in zip(order, order[1:]):
            window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
            assert window.up_next_active() and window.up_next_target.name == f'Song {following}'
            fake.clear()
            window.play_neighbor(1)
            assert asked(fake) == [following]
            expanded(window, following, SIX)
        menu = window.settings_menu
        menu.options('queue')
        assert [name for name in rows(menu) if name.startswith('Song')] == [f'Song {n}' for n in range(6)]
        # Played through: no next; Previous goes back along the order.
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        assert not window.next_button.isEnabled() and window.previous_button.isEnabled()
        fake.clear()
        window.play_neighbor(1)
        assert asked(fake) == [] and shown[-1] == 'No next video'
        window.play_neighbor(-1)
        assert asked(fake) == [2]
        expanded(window, 3, SIX)                       # back on the order's last
        window.set_repeat('one')                        # Repeat ▸ This video goes round no page
        assert not window.next_button.isEnabled()
        fake.clear()
        window.play_neighbor(1)
        assert asked(fake) == [] and shown[-1] == 'No next video'
        # Repeat ▸ The whole playlist: past the end, the order's first; the buttons follow at once.
        window.set_repeat('all')
        assert window.next_button.isEnabled() and window.next_button.toolTip().startswith('Next: Song 0')
        fake.clear()
        window.play_neighbor(1)
        assert asked(fake) == [0]
        expanded(window, 0, SIX)
        window.play_neighbor(-1)
        assert asked(fake)[-1] == 3
        # Shuffle off: the page's own order; on again, a new order from the entry playing.
        window.set_repeat('off')
        window.set_shuffle(False)
        expanded(window, 2, SIX)
        fake.clear()
        window.play_neighbor(1)
        assert asked(fake) == [3]
        expanded(window, 2, SIX)                       # still on entry 2
        window.shuffler.seed(4)
        window.set_shuffle(True)
        assert page(window).order == [2, 4, 5, 0, 3, 1]   # random.Random(4)'s order of the other five
        assert window.next_button.toolTip().startswith('Next: Song 4')
    finally:
        window.close()


@pytest.mark.parametrize(('seed', 'continues'), [(0, True), (1, False)])
def test_shuffle_uses_the_first_start_when_the_second_entry_fails(tmp_path, monkeypatch, seed, continues):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        queue = local_queue.queue_of(window)
        window.shuffler.seed(seed)
        window.set_shuffle(True)
        window.open_stream(PAGE)
        fake.clear()
        dispatch(window.backend, {'event': 'start-file', 'playlist_entry_id': 1}, redirect(1, 2, 3),
                 {'event': 'start-file', 'playlist_entry_id': 2}, {'event': 'file-loaded'},
                 {'event': 'end-file', 'playlist_entry_id': 2, 'reason': 'eof'},
                 {'event': 'start-file', 'playlist_entry_id': 3},
                 {'event': 'end-file', 'playlist_entry_id': 3, 'reason': 'error', 'file_error': 'loading failed'},
                 {'event': 'start-file', 'playlist_entry_id': 4}, {'event': 'file-loaded'})
        assert not asked(fake)                         # mpv starts the third entry itself
        if continues:
            assert window.loaded and window.stack.currentWidget() is window.video and window.error_banner.isHidden()
            assert not fake.named('stop')
        else:
            assert window.stack.currentWidget() is window.home and not window.error_banner.isHidden()
            assert fake.named('stop') == [('stop',)]   # the failed entry was last in Shuffle order
    finally:
        window.close()


def test_with_shuffle_an_entry_that_fails_goes_on_in_its_order(tmp_path, monkeypatch):
    """A failed entry: the next in the shuffled order opens (asked for unless it is the page's next, which mpv
    opens itself), the list's last entry too; the order's last ends the address as any failure does."""
    window, fake = make_window(tmp_path, monkeypatch)
    shown = []
    try:
        queue = local_queue.queue_of(window)
        window.shuffler.seed(7)
        window.set_shuffle(True)
        window.open_stream(PAGE)
        expanded(window, 0, SIX)
        assert page(window).order == [0, 5, 1, 4, 2, 3]
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))

        def fail(entry):
            local_ytdlp.feature_of(window).used = (SIX[entry]['filename'], local_ytdlp.feature_of(window).copy(), '',
                                                   '', False)
            window.backend.last_log += f'\n[ytdl_hook] ERROR: [youtube] s{entry}: Private video.'
            fake.clear()
            window._event({'event': 'end-file', 'reason': 'error', 'playlist_entry_id': SIX[entry]['id'],
                           'file_error': 'loading failed'})

        fail(0)
        assert window.stack.currentWidget() is window.video and asked(fake) == [5]
        assert shown[-1].endswith('· the next one opens')
        expanded(window, 5, SIX)
        fail(5)                                        # the list's last: the order goes on to 1
        assert window.stack.currentWidget() is window.video and window.error_banner.isHidden()
        assert asked(fake) == [1] and shown[-1].endswith('· the next one opens')
        expanded(window, 1, SIX)
        fake.clear()
        window.play_neighbor(-1)                       # Previous while entry 1's failure is on its way
        assert asked(fake) == [5]
        fail(1)                                        # the entry asked for wins
        assert window.stack.currentWidget() is window.video and asked(fake) == []
        expanded(window, 5, SIX)                       # mpv starts it
        expanded(window, 2, SIX)
        fail(2)                                        # its next in the order is the page's next: mpv's own
        assert window.stack.currentWidget() is window.video and asked(fake) == []
        expanded(window, 3, SIX)
        fail(3)                                        # the order's last: the address ends, and mpv, which
        assert window.stack.currentWidget() is window.home and asked(fake) == []     # would open 4, is stopped
        assert [call[0] for call in fake.calls].count('stop') == 1
    finally:
        window.close()


def test_with_shuffle_a_failure_and_an_entry_asked_for(tmp_path, monkeypatch):
    """The entry Next asked for fails before mpv's playlist shows it: the order goes on from it, or ends at its last.
    The order's last fails while Previous's entry is on its way: the window stays, and that entry opens (mpv is not
    stopped)."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        queue = local_queue.queue_of(window)
        window.shuffler.seed(7)
        window.set_shuffle(True)
        window.open_stream(PAGE)
        expanded(window, 0, SIX)
        assert page(window).order == [0, 5, 1, 4, 2, 3]

        def fail(entry):
            fake.clear()
            window._event({'event': 'end-file', 'reason': 'error', 'playlist_entry_id': SIX[entry]['id'],
                           'file_error': 'loading failed'})

        expanded(window, 1, SIX)
        fake.clear()
        window.play_neighbor(1)
        assert asked(fake) == [4]
        fail(4)                                        # the entry asked for itself: its next in the order
        assert window.stack.currentWidget() is window.video and asked(fake) == [2]
        expanded(window, 3, SIX)
        fake.clear()
        window.play_neighbor(-1)
        assert asked(fake) == [2]
        fail(3)                                        # the order's last, with 2 asked for since
        assert window.stack.currentWidget() is window.video and asked(fake) == []
        assert 'stop' not in [call[0] for call in fake.calls]
        expanded(window, 2, SIX)
        fake.clear()
        window.play_neighbor(1)
        assert asked(fake) == [3]
        fail(3)                                        # the order's last, asked for itself: the address ends
        assert window.stack.currentWidget() is window.home and [call[0] for call in fake.calls].count('stop') == 1
    finally:
        window.close()


def test_the_pages_last_fails_while_previous_is_on_its_way(tmp_path, monkeypatch):
    """Without Shuffle too: the page's last entry fails after Previous asked for 4; the window stays and 4 opens."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(PAGE)
        expanded(window, 5, SIX)
        fake.clear()
        window.play_neighbor(-1)
        assert asked(fake) == [4]
        fake.clear()
        window._event({'event': 'end-file', 'reason': 'error', 'playlist_entry_id': SIX[5]['id'],
                       'file_error': 'loading failed'})
        assert window.stack.currentWidget() is window.video and asked(fake) == []
        assert 'stop' not in [call[0] for call in fake.calls]
    finally:
        window.close()


def test_a_failure_after_an_entry_expands_keeps_its_sibling(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(PAGE)
        backend = window.backend
        sibling = dict(ENTRIES[1], id=3)
        dispatch(backend, {'event': 'start-file', 'playlist_entry_id': 1}, redirect(1, 2, 2),
                 {'event': 'start-file', 'playlist_entry_id': 2},
                 {'event': 'property-change', 'name': 'playlist',
                  'data': [{'id': 2, 'filename': f'{HOST}/inner.m3u', 'current': True}, sibling]})
        assert window.next_button.isEnabled()
        dispatch(backend, redirect(2, 4, 1))
        assert not window.next_button.isEnabled() and page(window).neighbor(1) is None
        fake.clear()
        dispatch(backend, {'event': 'start-file', 'playlist_entry_id': 4},
                 {'event': 'end-file', 'reason': 'error', 'playlist_entry_id': 4, 'file_error': 'loading failed'},
                 {'event': 'start-file', 'playlist_entry_id': 3},
                 {'event': 'property-change', 'name': 'playlist',
                  'data': [dict(ENTRIES[2], id=4), dict(sibling, current=True, playing=True)]},
                 {'event': 'file-loaded'})
        assert window.loaded and window.stack.currentWidget() is window.video and window.error_banner.isHidden()
        assert [row.id for row in page(window).page_entries()] == [4, 3]
        assert window.previous_button.isEnabled() and not window.next_button.isEnabled()
        assert not asked(fake) and not fake.named('stop')
    finally:
        window.close()


def test_a_new_address_has_no_rows_from_the_page_that_was_playing(tmp_path, monkeypatch):
    from concurrent.futures import Future
    monkeypatch.setattr(manifests, 'read_async', lambda url, headers: (Future(), lambda *_: None))
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(PAGE)
        expanded(window, 0, SIX)
        assert page(window).playlist_label() == '1/6' and window.next_button.isEnabled()
        fake.clear()
        window.open_stream(MASTER)
        assert window.stream_url == MASTER and not fake.named('loadfile')
        assert not page(window).page_entries() and not window.next_button.isEnabled()
        window.play_neighbor(1)
        assert not asked(fake)
    finally:
        window.close()


def test_with_shuffle_new_entries_get_an_order_of_their_own(tmp_path, monkeypatch):
    """mpv's playlist for the page changes (an entry that was itself a playlist, expanded): the order is made again
    for the new entries, the entry playing first; the same entries keep their order."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        queue = local_queue.queue_of(window)
        window.shuffler.seed(7)
        window.set_shuffle(True)
        window.open_stream(PAGE)
        expanded(window, 0, SIX)
        assert page(window).order == [0, 5, 1, 4, 2, 3]
        expanded(window, 5, SIX)                       # another entry of the same page: the same order
        assert page(window).order == [0, 5, 1, 4, 2, 3]
        assert window.next_button.toolTip().startswith('Next: Song 1')
        again = [dict(e, id=30 + n) for n, e in enumerate(SIX)]      # as many entries, new ones
        expanded(window, 3, again)
        assert page(window).order[0] == 3 and sorted(page(window).order) == list(range(6))
        three = [dict(e, id=20 + n) for n, e in enumerate(SIX[:3])]
        expanded(window, 1, three)
        order = page(window).order
        assert order[0] == 1 and sorted(order) == [0, 1, 2]
        fake.clear()
        window.play_neighbor(1)
        assert asked(fake) == [order[1]]
    finally:
        window.close()


# ------------------------------------------------------------------ request headers
def test_request_headers_are_checked_and_never_hold_a_secret():
    assert check_headers('Referer: https://example.com/\n\nX-Client: player, web\r\n') == [
        ('Referer', 'https://example.com/'), ('X-Client', 'player, web')]
    for text, why in (('Cookie: a=b', 'Cookie is refused: it would be saved in plain text'),
                      ('authorization: Bearer abc', 'authorization is refused'),
                      ('Proxy-Authorization: x', 'Proxy-Authorization is refused'),
                      ('Host: example.com', 'Host is set by the player itself'),
                      ('Range: bytes=0-', 'Range is set by the player itself'),
                      ('X-A: 1\nx-a: 2', 'x-a is given twice'), ('Referer', 'each line is a header'),
                      ('Bad Name: 1', 'Bad Name is not a header name'), ('X-A:', 'the value of X-A is empty'),
                      ('\n'.join(f'X-{n}: v' for n in range(17)), 'at most 16 headers')):
        with pytest.raises(HeaderError, match=why) as caught:
            check_headers(text)
        assert 'a=b' not in str(caught.value) and 'Bearer' not in str(caught.value)
    # mpv's own options for the two it sends itself; the rest with their commas escaped.
    assert header_options([('User-Agent', 'Agent/1'), ('Referer', 'https://e.com/'), ('X-A', 'a, b\\c')]) == {
        'user-agent': 'Agent/1', 'referrer': 'https://e.com/', 'http-header-fields': 'X-A: a\\, b\\\\c'}


def test_request_headers_go_only_to_addresses_on_the_listed_sites(tmp_path, monkeypatch, served):
    _, seen = served
    window, fake = make_window(tmp_path, monkeypatch)
    feature = streams(window)
    monkeypatch.setattr(feature, 'ask_headers', lambda text: 'Referer: https://streams.example.com/\nX-Token: s3cr3t-v4lue')
    monkeypatch.setattr(feature, 'ask_text', lambda title, label, text: 'example.com')
    try:
        menu = window.settings_menu
        menu.options('addresses')
        assert {'Request headers None', 'Recent addresses Off'} <= set(values(menu))
        menu.options('address_headers')
        assert 'Cookie, Authorization and Proxy-Authorization are refused' in all_text(menu)
        rows(menu)['Headers…'].click()
        rows(menu)['Sites…'].click()
        assert QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat).value('addresses/header_sites') \
            == 'example.com'
        menu.options('addresses')
        assert 'Request headers Referer, X-Token · 1 site' in values(menu)
        window.open_stream(MASTER)
        options = loadfile(fake)[4]
        assert options['referrer'] == 'https://streams.example.com/' and options['http-header-fields'] == 'X-Token: s3cr3t-v4lue'
        # The manifest read sends them too.
        assert seen[-1][1] == [('Referer', 'https://streams.example.com/'), ('X-Token', 's3cr3t-v4lue')]
        # Named in the Playback log, never their values (and scrubbed wherever a value would show).
        text = window.log_window.text()
        assert 'request headers Referer, X-Token' in text and 's3cr3t-v4lue' not in text
        assert player_log.scrub('mpv said X-Token: s3cr3t-v4lue') == 'mpv said X-Token: <hidden>'
        # A video file there gets them; a page there (yt-dlp's) and another site do not.
        window.open_stream('https://media.example.com/film.mp4')
        assert loadfile(fake)[4]['referrer'] == 'https://streams.example.com/'
        for url in ('https://www.example.com/watch?v=1', 'https://cdn.other.org/live.m3u8'):
            window.open_stream(url)
            assert not set(loadfile(fake)[4]) & {'referrer', 'http-header-fields', 'user-agent'}, url
    finally:
        window.close()


def test_saved_headers_the_check_refuses_are_not_used_and_say_why(tmp_path, monkeypatch, served):
    window, fake = make_window(tmp_path, monkeypatch, settings={'addresses/headers': 'Cookie: a=b',
                                                                'addresses/header_sites': 'example.com'})
    try:
        assert streams(window).headers_value() == 'Not used · refused'
        window.open_stream(MASTER)
        assert 'http-header-fields' not in loadfile(fake)[4]
        window.settings_menu.options('address_headers')
        assert 'Saved headers not used: Cookie is refused' in all_text(window.settings_menu)
        assert 'a=b' not in all_text(window.settings_menu)
    finally:
        window.close()


# ------------------------------------------------------------------ recent addresses
def test_recent_addresses_keep_only_what_identifies_no_one():
    may, short = local_addresses.MAY_NOT_OPEN, local_addresses.SHORTENED
    assert stripped('https://user:pw@Example.com:8443/a/b.m3u8?token=1#t=5') == ('https://example.com:8443/a/b.m3u8', may)
    assert stripped('https://example.com/v.mpd') == ('https://example.com/v.mpd', '')
    assert stripped('https://example.com/v.mpd#t=30') == ('https://example.com/v.mpd', short)
    assert stripped('http://[::1]:8080/x') == ('http://[::1]:8080/x', '')
    assert stripped('https://example.com') == ('https://example.com/', '')
    assert stripped('file:///C:/x.mkv') == ('', '')
    # Another site's query goes whole (no list of parameters kept there): it may not open.
    assert stripped('https://videos.example.com/play?id=42') == ('https://videos.example.com/play', may)
    assert stripped(f'https://example.com/watch?v={VIDEO}&list=PL1') == ('https://example.com/watch', may)
    assert stripped(f'https://www.youtube.com:8443/watch?v={VIDEO}') == ('https://www.youtube.com:8443/watch', may)


VIDEO = 'Xy0_aB1-cD2'                                  # made up: an ID's shape
PLAYLIST = 'PL' + 'abcdefghijklmnopqrstuvwxyz012345'


@pytest.mark.parametrize('url, kept, cut', [
    # A watch address with its video alone is kept as youtu.be/ID; tracking and the time go.
    (f'https://www.youtube.com/watch?v={VIDEO}', f'https://youtu.be/{VIDEO}', ''),
    (f'https://www.youtube.com/watch?v={VIDEO}&t=42&si=abc&pp=ygUE&feature=share&utm_source=x&start=9',
     f'https://youtu.be/{VIDEO}', 'shortened'),
    (f'https://WWW.YouTube.com/watch/?v={VIDEO}#t=5', f'https://youtu.be/{VIDEO}', 'shortened'),
    # A second v is left out too, and said so; an index without a list names nothing.
    (f'https://www.youtube.com/watch?v={VIDEO}&v=other00000', f'https://youtu.be/{VIDEO}', 'shortened'),
    (f'https://www.youtube.com/watch?v={VIDEO}&index=4', f'https://youtu.be/{VIDEO}', 'shortened'),
    # v, list and index: the playlist at that entry, in the order v, list, index, on the same host.
    (f'https://www.youtube.com/watch?index=3&list={PLAYLIST}&v={VIDEO}',
     f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}&index=3', ''),
    (f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}&index=03&si=x&pp=y',
     f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}&index=3', 'shortened'),
    (f'https://m.youtube.com/watch?v={VIDEO}&list={PLAYLIST}', f'https://m.youtube.com/watch?v={VIDEO}&list={PLAYLIST}', ''),
    (f'https://youtube.com/watch?v={VIDEO}&t=42&list=PL1', f'https://youtube.com/watch?v={VIDEO}&list=PL1', 'shortened'),
    (f'https://music.youtube.com/watch?v={VIDEO}&list=RDAMVM{VIDEO}&si=q',
     f'https://music.youtube.com/watch?v={VIDEO}&list=RDAMVM{VIDEO}', 'shortened'),
    (f'https://music.youtube.com/watch?v={VIDEO}&feature=share', f'https://youtu.be/{VIDEO}', 'shortened'),
    # A playlist address keeps its list.
    (f'https://www.youtube.com/playlist?list={PLAYLIST}', f'https://www.youtube.com/playlist?list={PLAYLIST}', ''),
    (f'https://www.youtube.com/playlist?si=abc&list={PLAYLIST}&index=2',
     f'https://www.youtube.com/playlist?list={PLAYLIST}&index=2', 'shortened'),
    (f'https://music.youtube.com/playlist?list=OLAK5uy_abcdefghijklmnopqrstuvwxyz0123456',
     'https://music.youtube.com/playlist?list=OLAK5uy_abcdefghijklmnopqrstuvwxyz0123456', ''),
    # youtu.be holds the video in its path; with a list it becomes the watch address of the playlist.
    (f'https://youtu.be/{VIDEO}?si=xyz&t=3', f'https://youtu.be/{VIDEO}', 'shortened'),
    (f'https://youtu.be/{VIDEO}?list={PLAYLIST}&index=7&si=xyz',
     f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}&index=7', 'shortened'),
    (f'https://youtu.be/{VIDEO}?v=other00000', f'https://youtu.be/{VIDEO}', 'shortened'),
    # Shorts, live and embed keep their path, and a list where they have one.
    ('https://www.youtube.com/shorts/abcdefghijk?feature=share', 'https://www.youtube.com/shorts/abcdefghijk', 'shortened'),
    ('https://www.youtube.com/live/abcdefghijk?si=1', 'https://www.youtube.com/live/abcdefghijk', 'shortened'),
    (f'https://www.youtube.com/embed/{VIDEO}?list={PLAYLIST}&autoplay=1',
     f'https://www.youtube.com/embed/{VIDEO}?list={PLAYLIST}', 'shortened'),
    # A content parameter whose value is no ID is left out, and the row says it may not open:
    # list and index hold only letters, digits, - and _ (index a number), never other text.
    ('https://www.youtube.com/watch?v=bad id', 'https://www.youtube.com/watch', 'shortened, may not open'),
    (f'https://www.youtube.com/watch?v={VIDEO}&list=me@example.com',
     f'https://youtu.be/{VIDEO}', 'shortened, may not open'),
    (f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}&index=1;token',
     f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}', 'shortened, may not open'),
    (f'https://www.youtube.com/watch?v={VIDEO}&list={"L" * 51}', f'https://youtu.be/{VIDEO}', 'shortened, may not open'),
    (f'https://www.youtube.com/playlist?list={"L" * 50}', f'https://www.youtube.com/playlist?list={"L" * 50}', ''),
    # The first of each counts, as YouTube reads it: a first value that is no ID is left out and
    # no later one stands in; a later valid one after a first valid one is only extra.
    (f'https://www.youtube.com/watch?v=bad!&v={VIDEO}', 'https://www.youtube.com/watch', 'shortened, may not open'),
    (f'https://www.youtube.com/watch?v={VIDEO}&list=bad!&list={PLAYLIST}&index=2',
     f'https://youtu.be/{VIDEO}', 'shortened, may not open'),
    (f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}&index=x&index=4',
     f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}', 'shortened, may not open'),
    (f'https://www.youtube.com/playlist?list={PLAYLIST}&list=PL2',
     f'https://www.youtube.com/playlist?list={PLAYLIST}', 'shortened'),
    # Every kept form is https: http and https of one playlist are one row.
    (f'http://www.youtube.com/playlist?list={PLAYLIST}', f'https://www.youtube.com/playlist?list={PLAYLIST}', ''),
    (f'http://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}&index=2',
     f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}&index=2', ''),
    ('http://www.youtube.com/shorts/abcdefghijk', 'https://www.youtube.com/shorts/abcdefghijk', ''),
    (f'http://youtu.be/{VIDEO}', f'https://youtu.be/{VIDEO}', ''),
    (f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}&index=0',
     f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}', 'shortened, may not open'),
    # A query that names nothing on a video host goes whole.
    ('https://www.youtube.com/results?search_query=film', 'https://www.youtube.com/results', 'shortened, may not open'),
    # Sign-in names and passwords never stay, on a video host either; the row says so.
    (f'https://u:p@www.youtube.com/watch?v={VIDEO}', f'https://youtu.be/{VIDEO}', 'shortened, may not open'),
    (f'https://u:p@youtu.be/{VIDEO}?list={PLAYLIST}',
     f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}', 'shortened, may not open'),
    (f'https://user@www.youtube.com/playlist?list={PLAYLIST}',
     f'https://www.youtube.com/playlist?list={PLAYLIST}', 'shortened, may not open'),
])
def test_recent_addresses_keep_a_video_hosts_content_parameters(url, kept, cut):
    assert stripped(url) == (kept, cut)
    assert '@' not in kept and 'si=' not in kept and 't=' not in kept.replace('list=', '')
    assert stripped(kept)[0] == kept         # a saved row reads back the same (restore strips it again)


def test_saved_recent_addresses_read_back_unchanged(tmp_path):
    """Saved rows were stripped already: they stay as they are (nothing to restore); a cut that is not one
    of the three reads as none."""
    old = [{'url': f'https://youtu.be/{VIDEO}', 'title': 'Video', 'cut': 'shortened'},
           {'url': 'https://www.youtube.com/playlist', 'title': '', 'cut': 'shortened, may not open'},
           {'url': 'https://site.example.com/v.m3u8', 'title': 'Show', 'cut': 7},
           {'url': f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}&index=2', 'title': '', 'cut': ''}]
    settings = QSettings(str(tmp_path / 'recent.ini'), QSettings.Format.IniFormat)
    settings.setValue('addresses/recent_on', True)
    settings.setValue('addresses/recent', json.dumps(old))
    feature = local_addresses.StreamsFeature.__new__(local_addresses.StreamsFeature)
    feature.restore(settings)
    assert feature.recent == [
        {'url': f'https://youtu.be/{VIDEO}', 'title': 'Video', 'cut': 'shortened'},
        {'url': 'https://www.youtube.com/playlist', 'title': '', 'cut': 'shortened, may not open'},
        {'url': 'https://site.example.com/v.m3u8', 'title': 'Show', 'cut': ''},
        {'url': f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}&index=2', 'title': '', 'cut': ''}]


def test_recent_addresses_are_off_by_default_kept_when_on_and_cleared(tmp_path, monkeypatch, served):
    window, fake = make_window(tmp_path, monkeypatch)
    feature = streams(window)
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    try:
        window.open_stream(MASTER + '?token=abc')
        started(window)
        assert feature.recent == [] and not settings.contains('addresses/recent')
        menu = window.settings_menu
        menu.options('address_recent')
        assert 'Off by default' in all_text(menu) and 'Recent addresses off' in values(menu)
        rows(menu)['Recent addresses'].click()
        assert feature.recent_on
        for n in range(12):
            window.open_stream(f'https://site{n}.example.com/v.m3u8?session=x')
            started(window)
            window._event({'event': 'property-change', 'name': 'media-title', 'data': f'Show {n}'})
        assert len(feature.recent) == 10 and feature.recent[0] == {
            'url': 'https://site11.example.com/v.m3u8', 'title': 'Show 11', 'cut': local_addresses.MAY_NOT_OPEN}
        saved = json.loads(QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat).value('addresses/recent'))
        assert all('session' not in item['url'] for item in saved) and len(saved) == 10
        # Open URL… offers them (the clipboard's address first).
        assert window.url_choices()[:2] == ['https://site11.example.com/v.m3u8', 'https://site10.example.com/v.m3u8']
        assert window.url_choices(MASTER)[:2] == [MASTER, 'https://site11.example.com/v.m3u8']
        # The page lists them; a row opens its address.
        menu.options('address_recent')
        assert 'Show 11 site11.example.com · shortened, may not open' in values(menu)
        # Clear removes them; off removes them too, and keeps none after.
        rows(menu)['Clear recent addresses'].click()
        assert feature.recent == [] and not QSettings(str(tmp_path / 'local.ini'),
                                                       QSettings.Format.IniFormat).contains('addresses/recent')
        window.open_stream(MASTER)
        started(window)
        assert len(feature.recent) == 1
        feature.set_recent(False)
        assert feature.recent == [] and feature.recent_addresses() == []
        window.open_stream(MASTER)
        started(window)
        assert feature.recent == []
        # Never in the Playback log.
        assert 'site11' not in window.log_window.text()
    finally:
        window.close()


def test_a_recent_youtube_address_keeps_its_playlist_and_entry(tmp_path, monkeypatch):
    """The window keeps a YouTube address with v, list and index, without
    its tracking; the row opens that address again, as the original opened (the video alone by
    default, the playlist from that entry with --yes-playlist; fake mpv: nothing reaches a site)."""
    window, fake = make_window(tmp_path, monkeypatch)
    feature = streams(window)
    try:
        feature.set_recent(True)
        window.open_stream(f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}&index=2&si=track&pp=x')
        expanded(window, 1)
        address = f'https://www.youtube.com/watch?v={VIDEO}&list={PLAYLIST}&index=2'
        saved = json.loads(QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat).value('addresses/recent'))
        assert saved == [{'url': address, 'title': '', 'cut': local_addresses.SHORTENED}]
        assert window.url_choices()[:1] == [address]
        menu = window.settings_menu
        menu.options('address_recent')
        row = next(r for text, r in rows(menu).items() if text.startswith('www.youtube.com'))
        assert row.toolTip().startswith(address) and 'track' not in all_text(menu)
        row.click()
        assert window.stream_url == address
    finally:
        window.close()


def test_a_plain_m3u_list_is_an_ordinary_address(tmp_path, monkeypatch, served):
    pages, _ = served
    plain = f'{HOST}/films.m3u'
    pages[plain] = '#EXTM3U\n#EXTINF:120,Film\nfilm.mp4\n#EXTINF:90,Other\nother.mp4\n'
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/quality': '1080'})
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    try:
        window.open_stream(plain)
        assert loadfile(fake)[1] == plain and 'hls-bitrate' not in loadfile(fake)[4]
        started(window)
        # Not live (no clock reading Live, End does nothing), and no word of Quality.
        assert not local_addresses.is_live(window) and not any('Quality' in text for text in shown)
        assert 'Player: stream: a plain list of addresses, not HLS; mpv opens its entries' in window.log_window.text()
        assert 'manifest not read' not in window.log_window.text()
    finally:
        window.close()


def test_what_the_manifest_said_ends_when_mpv_replaces_the_address_by_entries(tmp_path, monkeypatch, served):
    pages, _ = served
    pages[f'{HOST}/show/v1080.m3u8'] = LIVE
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(MASTER)
        dispatch(window.backend, {'event': 'start-file', 'playlist_entry_id': 1})
        assert local_addresses.is_live(window)
        dispatch(window.backend, redirect(1, 3, 2))
        assert not local_addresses.is_live(window) and streams(window).follow is None
        window._event({'event': 'property-change', 'name': 'duration', 'data': 30.0})
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 25.5})
        assert window.total.text() != 'Live'
        fake.clear()
        streams(window).go_live()
        assert not any(call[0] == 'seek' for call in fake.calls)
    finally:
        window.close()


def test_a_variant_without_bandwidth_says_quality_was_not_used(tmp_path, monkeypatch, served):
    pages, _ = served
    pages[MASTER] = TEXT.replace('BANDWIDTH=4000000,', '')
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/quality': '720'})
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    try:
        window.open_stream(MASTER)
        assert 'hls-bitrate' not in loadfile(fake)[4]      # mpv chooses by bandwidth only
        assert "Quality 720p not used: the stream's manifest gives that variant no bandwidth, so mpv plays its highest one" in shown
        assert ('Quality 720p not used: the manifest gives its 1280x720 variant no bandwidth, mpv plays the '
                'highest variant') in window.log_window.text()
    finally:
        window.close()


def test_a_second_next_goes_on_from_the_entry_asked_for(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(PAGE)
        expanded(window)
        fake.clear()
        window.play_neighbor(1)
        window.play_neighbor(1)          # before mpv's playlist property says entry 2 plays
        assert [call for call in fake.calls if call[0] == 'playlist-play-index'] == [
            ('playlist-play-index', 1), ('playlist-play-index', 2)]
        # mpv's playlist shows the entry asked for: its own current counts again.
        expanded(window, 2)
        assert page(window).asked is None and page(window).current_index() == 2     # mpv started it
        # mpv went elsewhere than asked (an entry failed): its playlist wins.
        page(window).play_entry(page(window).page_entries()[0])
        expanded(window, 1)
        assert page(window).current_index() == 1
        # playlist-play-index failed: mpv's next playlist still shows the old entry, which counts again.
        page(window).play_entry(page(window).page_entries()[2])
        assert page(window).current_index() == 2
        window._event({'event': 'property-change', 'name': 'playlist', 'data': list(page(window).playlist)})
        assert page(window).current_index() == 1
    finally:
        window.close()


def test_header_values_are_hidden_in_mpvs_escaped_form_too():
    local_addresses._hide([('X-Token', 'tok, 42\\x')])
    text = player_log.scrub('http-header-fields: X-Token: tok\\, 42\\\\x · and X-Token: tok, 42\\x')
    assert 'tok' not in text and text.count('<hidden>') == 2


def test_a_quality_change_reopens_the_playing_page_where_it_is(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    f = local_ytdlp.feature_of(window)
    page = 'https://videos.example.com/watch?v=e1'
    try:
        window.open_stream(page)
        window._event({'event': 'start-file', 'playlist_entry_id': 1})
        window._event({'event': 'file-loaded', 'playlist_entry_id': 1})
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 75.5})
        assert window.loaded
        window.seek_to(120.0)                       # a seek runs
        fake.clear()
        f.set_quality('720')
        command = loadfile(fake)
        # the same page, where the viewer is going, its tracks kept, with the new format (mpv's own, given before it)
        assert command is not None and command[1] == page and command[4]['start'] == '120.0', fake.calls
        assert command[4]['aid'] == '1'
        assert dict(fake.sets())['ytdl-format'] == local_ytdlp.ytdlp.format_for('720')
        assert window.status.text() == 'Changing quality…'
        # the same choice again: nothing reopens
        window._event({'event': 'file-loaded', 'playlist_entry_id': 2})
        fake.clear()
        f.set_quality('720')
        assert loadfile(fake) is None
    finally:
        window.close()


def test_a_quality_change_reopens_a_pages_live_video_at_its_newest_part(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    page = 'https://videos.example.com/watch?v=now'
    try:
        window.open_stream(page)
        started(window)
        page_live(window, 'true')
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 75.5})
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('720')
        command = loadfile(fake)
        assert command is not None and command[1] == page and command[4]['start'] == '0.0', fake.calls
    finally:
        window.close()


def test_a_quality_change_reopens_a_playlist_entry_at_its_place(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    f = local_ytdlp.feature_of(window)
    try:
        window.open_stream(PAGE)
        expanded(window, 1)
        window.backend.current_entry = 4
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 12.25})
        window.seek_to(30.5)                        # a seek runs: the place is where the viewer is going
        fake.clear()
        f.set_quality('1080')
        # mpv opens the entry again itself (not the page: its playlist stays), the script at this place once
        assert ('playlist-play-index', 'current') in fake.calls and loadfile(fake) is None, fake.calls
        resume = fake.calls.index(('set_property', 'user-data/luxacris/ytdlp-resume', {'entry': 4, 'start': 30.5}))
        assert resume < fake.calls.index(('playlist-play-index', 'current'))
        # its start-file: the same play for Fit to this GPU, said as a change of quality; asking as it starts, it gets
        # the new format
        assert window._tier_reopen
        window._event({'event': 'start-file', 'playlist_entry_id': 4})
        assert window.status.text() == 'Changing quality…'
        window._event({'event': 'client-message', 'args': ['luxacris-entry', 'r1', '4', ENTRIES[1]['filename']]})
        answer = json.loads([a[3] for a in fake.calls if a[:2] == ('script-message', 'luxacris-entry-options')][-1])
        assert answer['options']['ytdl-format'] == local_ytdlp.ytdlp.format_for('1080')
    finally:
        window.close()


def test_a_quality_change_reopens_an_hls_stream_at_its_new_variant(tmp_path, monkeypatch, served):
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/quality': '720'})
    try:
        assert window.open_stream(MASTER)
        assert loadfile(fake)[4]['hls-bitrate'] == '4000000'
        started(window)
        window._event({'event': 'file-loaded', 'playlist_entry_id': 1})
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 9.0})
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('1080')
        command = loadfile(fake)
        assert command[1] == MASTER and command[4]['hls-bitrate'] == '9000000' and command[4]['start'] == '9.0'
        streamed = [a[2] for a in fake.calls if a[:2] == ('set_property', 'user-data/luxacris/streams')]
        assert streamed[-1] == {'height': 1080}
    finally:
        window.close()


def test_a_quality_change_leaves_a_video_file_on_the_web_playing(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    try:
        window.open_stream('https://videos.example.com/film.mp4')
        window._event({'event': 'start-file', 'playlist_entry_id': 1})
        window._event({'event': 'file-loaded', 'playlist_entry_id': 1})
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('720')
        assert loadfile(fake) is None and ('playlist-play-index', 'current') not in fake.calls
        assert shown == ['A video file on the web has one quality: the change applies to the next address']
        assert 'Player: quality change: A video file on the web has one quality' in window.log_window.text()
    finally:
        window.close()


def resumes(fake):
    return [a[2] for a in fake.calls if a[:2] == ('set_property', 'user-data/luxacris/ytdlp-resume')]


def test_a_quality_change_while_a_page_opens_opens_it_again_at_once(tmp_path, monkeypatch):
    """yt-dlp has already been given the old format at on_load: the open starts again with the new one."""
    window, fake = make_window(tmp_path, monkeypatch)
    page = 'https://videos.example.com/watch?v=e1'
    try:
        window.open_stream(page)
        window._event({'event': 'start-file', 'playlist_entry_id': 1})
        assert window.loading and not window.loaded
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('720')
        command = loadfile(fake)
        assert command is not None and command[1] == page and command[4]['start'] == '0', fake.calls
        assert window.status.text() == 'Changing quality…'
    finally:
        window.close()


def test_a_quality_change_while_an_entry_opens_again_keeps_the_place_it_was_given(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    f = local_ytdlp.feature_of(window)
    try:
        window.open_stream(PAGE)
        expanded(window, 1)
        window.backend.current_entry = 4
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 12.25})
        f.set_quality('1080')
        window._event({'event': 'start-file', 'playlist_entry_id': 4})     # the entry opens again
        assert window.status.text() == 'Changing quality…' and window.loading
        fake.clear()
        f.set_quality('720')
        assert ('playlist-play-index', 'current') in fake.calls and resumes(fake) == [{'entry': 4, 'start': 12.25}]
        # once loaded, the next change takes its place then; a later entry mpv opens (Next) starts at its own
        window._event({'event': 'file-loaded', 'playlist_entry_id': 4})
        assert f.reopened is None
        window._event({'event': 'start-file', 'playlist_entry_id': 5})
        window.backend.current_entry = 5
        assert window.status.text() == 'Opening video…'
        fake.clear()
        f.set_quality('1440')
        assert resumes(fake) == [{'entry': 5, 'start': 0.0}]
    finally:
        window.close()


def test_a_quality_change_reopens_a_live_hls_stream_at_its_newest_part(tmp_path, monkeypatch, served):
    pages, _ = served
    for name in ('v1080', 'v720', 'v432'):
        pages[f'{HOST}/show/{name}.m3u8'] = LIVE
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/quality': '720'})
    try:
        assert window.open_stream(MASTER)
        started(window)
        for _ in range(50):
            if streams(window).live:
                break
            qapp().processEvents()
        assert streams(window).live
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 40.0})
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('1080')
        command = loadfile(fake)
        assert command[1] == MASTER and command[4]['start'] == '0.0' and command[4]['hls-bitrate'] == '9000000'
        assert command[4]['aid'] == '1'
    finally:
        window.close()


def test_a_quality_change_logs_the_new_hls_variant_and_best_passes_none(tmp_path, monkeypatch, served):
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/quality': '720'})
    try:
        assert window.open_stream(MASTER)
        started(window)
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('best')
        command = loadfile(fake)
        assert command[1] == MASTER and 'hls-bitrate' not in command[4]
        assert 'Player: stream: Quality Best: 1920x1080, 9.0 Mb/s' in window.log_window.text()
        # 1080p is the variant Best plays: nothing opens again, and the player says so
        window._event({'event': 'file-loaded', 'playlist_entry_id': 2})
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('1080')
        assert loadfile(fake) is None and shown == ['Quality 1080p: the stream already plays that variant']
    finally:
        window.close()


@pytest.mark.parametrize('case', ['not read', 'no bandwidth', 'one variant'])
def test_a_quality_change_an_hls_stream_cannot_take_plays_on_and_says_why(tmp_path, monkeypatch, served, case):
    pages, _ = served
    if case == 'not read':
        del pages[MASTER]
    elif case == 'no bandwidth':
        pages[MASTER] = TEXT.replace('BANDWIDTH=4000000,', '')
    else:
        pages[MASTER] = VOD
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/quality': '1080'})
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    try:
        window.open_stream(MASTER)
        started(window)
        shown.clear()
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('720')
        assert loadfile(fake) is None, fake.calls
        why = {'not read': "Quality 720p not used: the stream's manifest could not be read (HTTP 404), so mpv "
                           'plays its highest variant',
               'no bandwidth': "Quality 720p not used: the stream's manifest gives that variant no bandwidth, so "
                               'mpv plays its highest one',
               'one variant': 'This stream has one quality: the change applies to the next address'}[case]
        assert shown == [why] and f'Player: quality change: {why}' in window.log_window.text()
        if case == 'not read':      # Best: mpv already plays the highest
            shown.clear()
            local_ytdlp.feature_of(window).set_quality('best')
            assert loadfile(fake) is None and shown == ["Quality Best: mpv already plays the stream's highest variant"]
    finally:
        window.close()


def test_a_quality_change_while_a_new_page_opens_keeps_nothing_of_the_last_video(tmp_path, monkeypatch):
    """The first open of a page, made again: the subtitle mode still chooses, and the last video's subtitle
    track (still in the subtitle box) does not come along."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream('https://videos.example.com/watch?v=e1')
        window._event({'event': 'start-file', 'playlist_entry_id': 1})
        window._event({'event': 'file-loaded', 'playlist_entry_id': 1})
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        window._event({'event': 'property-change', 'name': 'duration', 'data': 600.0})
        window.open_stream('https://videos.example.com/watch?v=e2')
        window._event({'event': 'start-file', 'playlist_entry_id': 2})
        auto = window._auto_subtitle
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('720')
        command = loadfile(fake)
        assert command[1].endswith('v=e2') and command[4]['start'] == '0', fake.calls
        assert command[4]['aid'] == 'auto' and window._auto_subtitle == auto
    finally:
        window.close()


def test_a_quality_change_while_a_new_streams_manifest_is_read_waits_for_it(tmp_path, monkeypatch):
    from concurrent.futures import Future
    pending = []

    def read_async(url, headers=()):
        first, rest = Future(), Future()
        pending.append((url, first, rest))
        return first, lambda variant: rest
    monkeypatch.setattr(manifests, 'read_async', read_async)
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/quality': '1080'})
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    try:
        window.open_stream(PAGE)
        expanded(window, 1)
        window.backend.current_entry = 4
        assert window.open_stream(MASTER)          # the last entry still reads as loaded meanwhile
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('720')
        assert ('playlist-play-index', 'current') not in fake.calls and loadfile(fake) is None and not shown
        # the manifest answers: the opening takes the new choice
        pending[-1][1].set_result(manifests.parse_hls(TEXT, MASTER))
        streams(window)._wait()
        assert loadfile(fake)[4]['hls-bitrate'] == '4000000'
    finally:
        window.close()


MPD_URL = f'{HOST}/show/manifest.mpd'
MPD = ('<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static" '
       'mediaPresentationDuration="PT30S"><Period><AdaptationSet mimeType="video/mp4">'
       '<Representation id="1" bandwidth="9000000" width="1920" height="1080" codecs="avc1.640028"/>'
       '<Representation id="2" bandwidth="4000000" width="1280" height="720" codecs="avc1.64001f"/>'
       '</AdaptationSet></Period></MPD>')


def test_a_quality_change_while_a_dash_manifest_is_read_reaches_the_script(tmp_path, monkeypatch):
    from concurrent.futures import Future
    pending = []

    def read_async(url, headers=()):
        first, rest = Future(), Future()
        pending.append((url, first, rest))
        return first, lambda variant: rest
    monkeypatch.setattr(manifests, 'read_async', read_async)
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/quality': '1080'})
    try:
        assert window.open_stream(MPD_URL)
        local_ytdlp.feature_of(window).set_quality('720')
        fake.clear()
        pending[-1][1].set_result(manifests.parse_dash(MPD, MPD_URL))
        streams(window)._wait()
        command = loadfile(fake)
        heights = [i for i, a in enumerate(fake.calls) if a[:2] == ('set_property', 'user-data/luxacris/streams')]
        assert command is not None and heights and fake.calls[heights[-1]][2] == {'height': 720}
        assert heights[-1] < fake.calls.index(command)
    finally:
        window.close()


def test_a_quality_change_while_another_page_opens_after_a_reopen_keeps_nothing_of_the_first(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    f = local_ytdlp.feature_of(window)
    try:
        window.open_stream('https://videos.example.com/watch?v=e1')
        window._event({'event': 'start-file', 'playlist_entry_id': 1})
        window._event({'event': 'file-loaded', 'playlist_entry_id': 1})
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        f.set_quality('720')                     # page 1 reopens with its tracks
        window.open_stream('https://videos.example.com/watch?v=e2')     # before it loads, another page
        window._event({'event': 'start-file', 'playlist_entry_id': 2})
        auto = window._auto_subtitle
        fake.clear()
        f.set_quality('1080')
        command = loadfile(fake)
        assert command[1].endswith('v=e2') and command[4]['aid'] == 'auto' and window._auto_subtitle == auto
    finally:
        window.close()


def test_a_quality_change_during_a_renderer_restarts_reopen_keeps_the_place_pause_and_tracks(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    page = 'https://videos.example.com/watch?v=e1'
    try:
        window.open_stream(page)
        window._event({'event': 'start-file', 'playlist_entry_id': 1})
        window._event({'event': 'file-loaded', 'playlist_entry_id': 1})
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 80.0})
        window.paused = True
        window.open_source(resume=True)          # as _ready reopens it after an mpv restart
        assert not window.loaded
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('720')
        command = loadfile(fake)
        assert command[1] == page and command[4]['start'] == '80.0' and command[4]['pause'] == 'yes'
        assert command[4]['aid'] == '1', command
    finally:
        window.close()


def test_a_quality_change_reopens_a_dash_entry_of_a_list_at_the_new_height(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/quality': '1080'})
    try:
        window.open_stream(PAGE)
        expanded(window, 1)
        window.backend.current_entry = 4
        playlist = [dict(e, filename=f'https://files.example.com/{n}/manifest.mpd') for n, e in enumerate(page(window).playlist)]
        window._event({'event': 'property-change', 'name': 'playlist', 'data': playlist})
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('720')
        reopen = fake.calls.index(('playlist-play-index', 'current'))
        heights = [i for i, a in enumerate(fake.calls) if a[:2] == ('set_property', 'user-data/luxacris/streams')]
        assert heights and fake.calls[heights[-1]][2] == {'height': 720} and heights[-1] < reopen
    finally:
        window.close()


def test_a_quality_change_leaves_a_video_file_entry_of_a_list_playing(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    try:
        window.open_stream(PAGE)
        expanded(window, 1)
        window.backend.current_entry = 4
        playlist = [dict(e, filename=f'https://files.example.com/{n}.mp4') for n, e in enumerate(page(window).playlist)]
        window._event({'event': 'property-change', 'name': 'playlist', 'data': playlist})
        fake.clear()
        local_ytdlp.feature_of(window).set_quality('720')
        assert ('playlist-play-index', 'current') not in fake.calls and resumes(fake) == []
        assert shown == [local_ytdlp.ONE_QUALITY]
        # an HLS entry: mpv opens it at its highest variant
        playlist[1]['filename'] = 'https://files.example.com/live/master.m3u8'
        window._event({'event': 'property-change', 'name': 'playlist', 'data': playlist})
        shown.clear()
        local_ytdlp.feature_of(window).set_quality('1080')
        assert ('playlist-play-index', 'current') not in fake.calls
        assert shown == ['Quality 1080p not used: mpv opens the HLS streams of a list itself, at their highest variant']
    finally:
        window.close()
