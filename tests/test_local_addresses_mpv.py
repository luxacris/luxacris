# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Streams and addresses against a real mpv (design 11.31). Run with LUXACRIS_INTEGRATION=1 on Windows.

The streams are made by ffmpeg from its own test sources and served on 127.0.0.1 by the test
(tests/stream_server.py): an HLS master of three variants with WebVTT subtitles, a DASH manifest
of two representations, HDR (PQ) HLS, a live HLS playlist that moves on every 2 s, and the same
files at a limited rate. A page's playlist comes from the yt-dlp stand-in (tests/ytdlp_stub.py).
Nothing leaves the machine. Windows stay off-screen and never take focus (conftest); mpv runs
with --ao=null. The numbers each test measures are printed (``-s``) and recorded in design 11.31.
"""
import json
import time

import pytest
from PySide6.QtCore import QSettings

from conftest import styled_app
from luxacris import display_probe, local_addresses, local_ytdlp, page_playlist
from luxacris.display_probe import DisplayInfo
from test_hdr_first_frames_mpv import RECORDER, changed_after
from test_local_integration import WAIT_S, Player
from test_local_ytdlp_mpv import player_with, runs, stub
import stream_server

pytestmark = pytest.mark.integration


@pytest.fixture(scope='module')
def server(tmp_path_factory):
    if stream_server.ffmpeg() is None:
        pytest.skip('no ffmpeg to make the streams')
    folder = tmp_path_factory.mktemp('streams')
    stream_server.make_vod(folder)
    stream_server.make_hdr(folder)
    stream_server.make_live(folder)
    # The PQ stream's twin whose manifest does not say its range (the control: no prediction).
    (folder / 'pq-unsaid.m3u8').write_text((folder / 'pq.m3u8').read_text().replace(',VIDEO-RANGE=PQ', ''),
                                          encoding='utf-8', newline='\n')
    served = stream_server.Server(folder)
    yield served
    served.close()


@pytest.fixture
def app():
    return styled_app()


def restarts(player):
    """playback-restart events from now on, as monotonic times."""
    times = []
    player.window.backend.event.connect(lambda m: times.append(time.monotonic())
                                        if m.get('event') == 'playback-restart' else None)
    return times


def opened(player, url, timeout=30):
    """Open ``url``; the seconds to its first frame."""
    window, times = player.window, restarts(player)
    start = time.monotonic()
    assert window.open_stream(url)
    player.wait(lambda: (times and window.loaded) or player.errors, timeout)
    assert not player.errors, player.errors
    return times[0] - start


def seek_time(player, target):
    times = restarts(player)
    start = time.monotonic()
    player.window.backend.command('seek', target, 'absolute')
    player.wait(lambda: times, 10)
    return times[0] - start


def after_seek(player, target, until):
    """{time-pos: sub-text} sampled from a seek to target until time-pos passes until."""
    player.window.backend.command('seek', target, 'absolute')
    player.wait(lambda: abs((player.query('time-pos') or -9) - target) < 0.5, 10)
    shown = {}

    def sampled():
        at = player.query('time-pos') or 0.0
        shown[round(at, 2)] = player.query('sub-text')
        return at > until
    player.wait(sampled, 15)
    return shown


def height(player):
    player.wait(lambda: (player.query('video-params') or {}).get('h'), 10)
    return player.query('video-params')['h']


def test_hls_quality_seek_and_webvtt_subtitles_in_their_place(app, server, tmp_path):
    player = player_with(app, tmp_path, quality='720')
    window = player.window
    try:
        first = opened(player, f'{server.address}/vod.m3u8')
        # The variant's bandwidth as the file's own hls-bitrate: mpv opened the 720p variant.
        assert height(player) == 720 and player.query('hls-bitrate') == 1564000
        assert 'Quality 720p: 1280x720, 1.6 Mb/s' in window.log_window.text()
        seeks = [seek_time(player, target) for target in (6.0, 1.0, 4.0)]
        # The stream's WebVTT cues where X-TIMESTAMP-MAP puts them: Cue n from n-1 to n s
        # (mpv alone showed Cue 5 at 2.6-3.6 s, 1.4 s early, measured).
        streams = local_addresses.streams_of(window)
        player.wait(lambda: streams.sub_offset == 1.4, 10)
        sub = next(t for t in window.media_tracks if t['type'] == 'sub')
        assert sub['codec'] == 'webvtt' and sub.get('lang') == 'en'
        window.backend.set('sid', sub['id'])
        player.wait(lambda: player.query('sub-delay') == 1.4, 10)
        # From the start: a cue whose packet lies before a seek point is not read again, so after a
        # seek into the stream the cue under it shows from the next one on (measured).
        # Cue n from n-1 to n s: after each seek every sample shows the cue of its second, once (mpv shows each cue
        # of an HLS WebVTT segment again after every seek without sub-clear-on-seek, the stream's per-file option).
        assert player.query('sub-clear-on-seek') is True
        cues = {}
        for target, until in ((0, 3.0), (0, 5.0)):
            shown = after_seek(player, target, until)
            cues.update({at: text for at, text in shown.items() if text})
            wrong = {at: text for at, text in shown.items()
                     if text and 0.15 < at % 1 < 0.85 and text != f'Cue {int(at) + 1}'}
            assert shown and not wrong, (target, wrong, shown)
        # A WebVTT file added to the stream is read again from a seek point: its cues once, none lost.
        added = tmp_path / 'added.vtt'
        added.write_text('WEBVTT\n' + ''.join(f'\n00:00:{n - 1:02d}.000 --> 00:00:{n:02d}.000\nAdded {n}\n'
                                               for n in range(1, 9)), encoding='utf-8')
        window.backend.command('sub-add', str(added), 'select')
        player.wait(lambda: any(t.get('external') and t.get('selected') for t in window.media_tracks
                                if t['type'] == 'sub'), 10)
        for target, until in ((4.0, 6.0), (1.0, 3.0)):
            shown = after_seek(player, target, until)
            mid = {at: text for at, text in shown.items() if 0.15 < at % 1 < 0.85}
            wrong = {at: text for at, text in mid.items() if text != f'Added {int(at) + 1}'}
            assert mid and not wrong, (target, wrong, shown)
        window.close_file()
        local_ytdlp.feature_of(window).set_quality('best')
        best = opened(player, f'{server.address}/vod.m3u8')
        assert height(player) == 1080
        import re
        reads = re.findall(r'manifest read in (\d+) ms', window.log_window.text())
        print(f'HLS VOD: first frame {first:.3f} s (720p), {best:.3f} s (1080p), manifest read {reads} ms; '
              f'seeks {[round(s, 3) for s in seeks]} s; cues {cues}')
    finally:
        player.close()


def ass_film(tmp_path):
    """A 10 s MKV with an ASS track: Line n from n-1 to n s. Its .ass is made in a folder of its own: beside the
    MKV the player's mpv (sub-auto) would add it as an external track, read whole and so never repeated."""
    (tmp_path / 'ass').mkdir()
    ass = tmp_path / 'ass' / 'lines.ass'
    ass.write_text('[Script Info]\nScriptType: v4.00+\nPlayResX: 384\nPlayResY: 288\n\n[V4+ Styles]\n'
                   'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, '
                   'Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, '
                   'Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n'
                   'Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,1,0,'
                   '2,10,10,10,1\n\n[Events]\n'
                   'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
                   + ''.join(f'Dialogue: 0,0:00:{n - 1:02d}.00,0:00:{n:02d}.00,Default,,0,0,0,,Line {n}\n'
                             for n in range(1, 11)), encoding='utf-8')
    mkv = tmp_path / 'lines.mkv'
    stream_server.run('-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=24:duration=10', '-i', ass,
                      '-map', '0', '-map', '1', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
                      '-g', '24', '-c:s', 'ass', '-metadata:s:s:0', 'language=eng', mkv)
    return mkv


def test_a_file_opened_after_an_hls_stream_shows_its_subtitles_once(app, server, tmp_path):
    """The stream's sub-clear-on-seek is its file's own: a local file opened next with no close between, its
    remembered ASS track selected as it opens, shows each line once after seeks (an ASS track started while the
    option is on shows its lines again after every seek, measured)."""
    mkv = ass_film(tmp_path)
    values = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    values.setValue('subtitles/mode', 'always')
    values.setValue('languages/subtitles', 'en')
    values.sync()
    player = player_with(app, tmp_path)
    window = player.window
    try:
        window.open_path(str(mkv), start=0)
        player.loaded(str(mkv), 30)
        player.wait(lambda: player.query('sid') not in (False, None), 10)
        window.select_subtitle(player.query('sid'))
        window.backend.set('pause', False)
        player.wait(lambda: (player.query('time-pos') or 0) > 5.5, 15)      # remembered, with its track
        opened(player, f'{server.address}/vod.m3u8')
        assert player.query('sub-clear-on-seek') is True
        window.open_path(str(mkv))
        player.loaded(str(mkv), 30)
        assert player.query('sub-clear-on-seek') is False

        def subs():
            return [t for t in player.query('track-list') or [] if t.get('type') == 'sub']
        player.wait(lambda: any(t.get('selected') for t in subs()), 10)
        assert [(t.get('selected'), t.get('external')) for t in subs()] == [(True, False)], subs()   # its own
        window.backend.set('pause', False)
        for target in (0.0, 0.5, 0.5):
            shown = after_seek(player, target, 3.0)
            repeated = {at: text for at, text in shown.items() if text and len(text.split('\n')) > 1}
            assert shown and not repeated, (target, repeated)
    finally:
        player.close()


def test_dash_quality_picks_the_representation_and_seeks(app, server, tmp_path):
    player = player_with(app, tmp_path, quality='720')
    try:
        first = opened(player, f'{server.address}/dash/vod.mpd')
        assert player.query('file-format') == 'dash'
        videos = [t for t in player.window.media_tracks if t['type'] == 'video']
        assert sorted(t.get('demux-h') for t in videos) == [720, 1080]
        assert height(player) == 720
        assert player.query('user-data/luxacris/stream-vid')['height'] == 720
        seeks = [seek_time(player, target) for target in (5.0, 1.0)]
        player.window.close_file()
        local_ytdlp.feature_of(player.window).set_quality('best')
        opened(player, f'{server.address}/dash/vod.mpd')
        assert height(player) == 1080
        print(f'DASH: first frame {first:.3f} s; seeks {[round(s, 3) for s in seeks]} s')
    finally:
        player.close()


STAND_IN = DisplayInfo(hdr_enabled=True, hdr_supported=True, max_nits=1000.0, sdr_white_nits=160.0)


def test_an_hdr_streams_first_frame_is_hdr_from_its_manifest(app, server, tmp_path, monkeypatch, hdr_swapchain):
    """After an SDR stream with Brighter SDR at 300 nits, the PQ stream's first frame is shown at
    its own white (160) when its manifest says PQ; the same stream whose manifest does not say it
    shows its first frame at the SDR one's 300 (the control: what mpv's own report does alone)."""
    script = tmp_path / 'recorder.lua'
    script.write_text(RECORDER, encoding='utf-8')
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: STAND_IN)
    from luxacris.app import PlayerWindow
    original = PlayerWindow.mpv_arguments
    monkeypatch.setattr(PlayerWindow, 'mpv_arguments', lambda self: [*original(self), f'--script={script}'])
    player = Player(app, tmp_path)
    window = player.window
    try:
        window.set_display_setup(mode='hdr10', sdr_mode='brighter', sdr_white=300)
        results = {}
        for name, white in (('vod.m3u8', 300), ('pq.m3u8', 160), ('vod.m3u8', 300), ('pq-unsaid.m3u8', None)):
            url = f'{server.address}/{name}'
            def starts():       # the log's start-file entries for this address
                log = json.loads(player.query('user-data/luxacris-first-frames', WAIT_S) or '[]')
                return [i for i, e in enumerate(log) if e['what'] == 'start-file' and e['path'] == url]
            before = len(starts())
            opened(player, url, WAIT_S)       # a cold Direct3D 11 cache compiles at each new kind (WAIT_S)
            # opened() can return on the previous file's last restart: wait for this file's own start
            player.wait(lambda: len(starts()) > before, WAIT_S)
            begin = starts()[-1]
            player.wait(lambda: any(e['what'] == 'first-frame' for e in
                                    json.loads(player.query('user-data/luxacris-first-frames', WAIT_S) or '[]')[begin:]),
                        WAIT_S)
            mine = json.loads(player.query('user-data/luxacris-first-frames', WAIT_S))[begin:]
            shown = next(e['value'] for e in mine if e['what'] == 'first-frame')
            results[name] = (shown, changed_after(mine, shown))
            if white is not None:
                assert shown == white and not changed_after(mine, white), (name, shown, mine)
        # The control: without the manifest's range its first frame had the SDR video's white.
        assert results['pq-unsaid.m3u8'][0] == 300, results
        assert window.display.expected is None
        print('first frames:', results)
    finally:
        player.close()


def test_a_live_stream_plays_live_and_goes_back_to_live(app, server, tmp_path):
    server.live_start = time.monotonic()
    player = Player(app, tmp_path)
    window = player.window
    streams = local_addresses.streams_of(window)
    try:
        first = opened(player, f'{server.address}/live/index.m3u8')
        player.wait(lambda: streams.live, 10)
        assert any(line.startswith('Input: HLS · live') for line in window.info_lines()), window.info_lines()
        player.wait(lambda: (player.query('time-pos') or 0) > 6, 20)
        behind = [streams.behind()]
        player.wait(lambda: window.total.text() == 'Live', 5)
        # Back 8 s: how far behind it is; Go to live: where mpv plays a live stream from.
        window.seek_relative(-8)
        player.wait(lambda: window.total.text().startswith('−'), 10)
        behind.append(streams.behind())
        streams.go_live()
        player.wait(lambda: window.total.text() == 'Live', 10)
        player.wait(lambda: not player.query('paused-for-cache'), 10)
        start = player.query('time-pos')
        player.wait(lambda: (player.query('time-pos') or 0) > start + 1.5, 10)
        behind.append(streams.behind())
        assert player.query('seekable') is True
        print(f'live: first frame {first:.3f} s; behind the newest part {[round(b, 2) for b in behind]} s '
              f'(playing, after 8 s back, after Go to live); duration {player.query("duration"):.2f} s')
    finally:
        player.close()


def test_a_pages_live_video_plays_live_and_opens_again_at_its_newest_part(app, server, tmp_path, monkeypatch):
    """A page's live video through mpv's own ytdl hook: the stub answers as yt-dlp does for one (is_live, two HLS
    formats: the live playlist, chosen, and a taller one not served, which the hook lists first), the hook opens
    them as one edl:// address and tags it; the playing format's playlist gives the parts' length; the clock reads
    Live, how far behind after a step back, Live after Go to live, and a Quality change's reopen opens it again
    from its start option 0 (the newest part), not from the place it played. Quality itself stays Best (a .cmd
    stub cannot take
    another quality's format, test_local_ytdlp_mpv), so the reopen is the one a change makes (_reopen)."""
    server.live_start = time.monotonic()
    port = server.address.rsplit(':', 1)[1]
    path, record = stub(tmp_path / 'stubs', 'live', f'{server.address}/live/index.m3u8')
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(path))
    player = player_with(app, tmp_path)
    window = player.window
    streams = local_addresses.streams_of(window)
    try:
        assert window.open_stream(f'http://localhost:{port}/watch?v=live')
        player.wait(lambda: streams.page_live, 60)
        assert streams.live and 'Player: stream: live, as its page says' in window.log_window.text()
        assert str(player.query('stream-open-filename') or '').startswith('edl://'), player.query('stream-open-filename')
        assert any(line.startswith('Input: Stream · live') for line in window.info_lines()), window.info_lines()
        # The playing format's playlist: parts of 2 s, so Live within 8 s of the newest part.
        player.wait(lambda: streams.target() == 2.0, 15)
        assert 'Player: stream: parts of 2 s, as its manifest says' in window.log_window.text()
        assert not any('/gone.m3u8' in path for path, _ in server.requests), server.requests
        player.wait(lambda: (player.query('time-pos') or 0) > 21, 45)
        player.wait(lambda: window.total.text() == 'Live', 5)
        # each seek to its end (the clock shows where a seek goes at once)
        window.seek_relative(-19)
        player.wait(lambda: not window.seek_pending() and window.total.text().startswith('−'), 10)
        streams.go_live()
        player.wait(lambda: not window.seek_pending() and window.total.text() == 'Live', 10)
        window.seek_to(5)                                        # a place of its own, far behind the newest part
        player.wait(lambda: not window.seek_pending() and window.total.text().startswith('−'), 10)
        place = window.position
        assert place > 1, place
        count = len(runs(record))
        assert local_ytdlp.feature_of(window)._reopen()
        player.wait(lambda: len(runs(record)) > count, 60)          # opened again through the hook
        player.wait(lambda: streams.page_live and window.loaded and not window.loading, 60)
        start = str(player.query('file-local-options/start') or '0').lstrip('+')
        assert float(start) == 0, (start, place)
        player.wait(lambda: window.total.text() == 'Live', 15)
        player.wait(lambda: streams.target() == 2.0, 15)
        print(f'page live: behind after a step back, then from start {start} (it played at {place:.1f} s); '
              f'stream {str(player.query("stream-open-filename"))[:60]}…')
    finally:
        player.close()


def test_a_slow_stream_says_it_is_buffering(app, server, tmp_path):
    player = Player(app, tmp_path)
    window = player.window
    texts, stalls = [], []
    window.backend.event.connect(lambda m: stalls.append((time.monotonic(), m.get('data')))
                                 if m.get('event') == 'property-change' and m.get('name') == 'paused-for-cache'
                                 else None)
    try:
        start = time.monotonic()
        # 432p at 0.66 Mb/s from a server sending 60 kB/s (0.48 Mb/s): mpv waits for its cache.
        assert window.open_stream(f'{server.address}/slow/60000/v432/index.m3u8')
        player.wait(lambda: (window.loaded and any(data for _, data in stalls)) or player.errors, 30)
        player.wait(lambda: texts.append(window.status.text()) or texts[-1] == 'Buffering…'
                    or stalls[-1][1] is False, 10)
        player.wait(lambda: stalls and stalls[-1][1] is False, 30)
        waits = []
        pending = None
        for at, data in stalls:
            if data:
                pending = at
            elif data is False and pending is not None:
                waits.append(round(at - pending, 2))
                pending = None
        assert 'Buffering…' in texts
        print(f'buffering at 60 kB/s: first stall {min(t for t, d in stalls if d) - start:.2f} s after the '
              f'open; stalls {waits} s; cache-buffering-state {player.query("cache-buffering-state")}')
    finally:
        player.close()


def playing(window, title):
    """The entry titled ``title`` has loaded in the window (its playlist entry is mpv's current one)."""
    page = page_playlist.page_playlist_of(window)
    at = page.current_index()
    entries = page.page_entries()
    return (window.loaded and not window.loading and at is not None and entries[at].title == title
            and window.windowTitle().startswith(title))


def test_a_pages_playlist_plays_in_the_window(app, server, tmp_path, monkeypatch):
    port = server.address.rsplit(':', 1)[1]
    path, record = stub(tmp_path / 'stubs', 'playlist', f'{server.address}/v432/index.m3u8')
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(path))
    player = player_with(app, tmp_path)
    window = player.window
    streams = page_playlist.page_playlist_of(window)
    try:
        start = time.monotonic()
        assert window.open_stream(f'http://127.0.0.1:{port}/watch?list=pl')
        # The first entry loads in the window (before, it stayed "Opening video…": its events were
        # dropped as another file's).
        player.wait(lambda: window.loaded and len(streams.page_entries()) == 2, 60)
        first = time.monotonic() - start
        assert [e.title for e in streams.page_entries()] == ['Entry 1', 'Entry 2']
        assert window.next_button.isEnabled() and window.next_button.toolTip().startswith('Next: Entry 2')
        menu = window.settings_menu
        assert ('Playlist', '1/2', 'playlist-play', 'queue') in menu.main_rows()
        start = time.monotonic()
        window.play_neighbor(1)
        player.wait(lambda: playing(window, 'Entry 2'), 60)
        step = time.monotonic() - start
        assert streams.current_index() == 1 and not window.next_button.isEnabled()
        # At its end (kept open there) Up next counts down to nothing: it is the last entry. Previous then.
        window.backend.command('seek', 7.0, 'absolute')
        player.wait(lambda: player.query('eof-reached'), 20)
        assert not window.up_next_active()
        window.play_neighbor(-1)
        player.wait(lambda: playing(window, 'Entry 1'), 60)
        window.backend.command('seek', 7.0, 'absolute')
        player.wait(lambda: window.up_next_active(), 20)
        assert window.up_next_target.name == 'Entry 2'
        window.play_up_next()
        player.wait(lambda: playing(window, 'Entry 2'), 60)
        assert len(runs(record)) >= 4
        print(f'page playlist: first entry playing {first:.2f} s after the open; Next {step:.2f} s')
    finally:
        player.close()


def test_an_entry_that_fails_says_why_and_the_next_one_plays(app, server, tmp_path, monkeypatch):
    port = server.address.rsplit(':', 1)[1]
    path, _ = stub(tmp_path / 'stubs', 'failing', f'{server.address}/v432/index.m3u8')
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(path))
    player = player_with(app, tmp_path)
    window = player.window
    streams = page_playlist.page_playlist_of(window)
    try:
        assert window.open_stream(f'http://127.0.0.1:{port}/watch?list=pf')
        player.wait(lambda: playing(window, 'Entry 2'), 60)
        assert window.stack.currentWidget() is window.video and window.error_banner.isHidden()
        assert list(streams.failures.values()) == ['The video is private.']
        assert 'Player: playlist entry not opened: The video is private.' in window.log_window.text()
    finally:
        player.close()


def test_request_headers_reach_the_listed_sites_requests_only(app, server, tmp_path):
    port = server.address.rsplit(':', 1)[1]
    player = Player(app, tmp_path)
    window = player.window
    streams = local_addresses.streams_of(window)
    try:
        streams.headers = [('Referer', 'http://localhost/'), ('X-Token', 'tok, 42')]
        streams.header_sites = ['localhost']     # the Sites box takes names with a dot; the rule is the same
        server.requests.clear()
        opened(player, f'http://localhost:{port}/vod.m3u8')
        player.wait(lambda: any(p.endswith('.ts') for p, _ in server.requests), 10)
        paths = {p: h for p, h in server.requests}
        for path in ('/vod.m3u8', '/v1080/index.m3u8', '/v1080/seg000.ts'):
            headers = paths[path]
            assert headers.get('Referer') == 'http://localhost/' and headers.get('X-Token') == 'tok, 42', (path, headers)
        assert paths['/v1080/seg000.ts'].get('User-Agent') == 'libmpv'
        assert 'tok, 42' not in window.log_window.text()
        window.close_file()
        server.requests.clear()
        opened(player, f'http://127.0.0.1:{port}/vod.m3u8')
        late = [(p, h.get('Host')) for p, h in server.requests if 'X-Token' in h]
        assert not any(host.startswith('127.0.0.1') for _, host in late), late
    finally:
        player.close()


def test_mpv_sends_request_headers_to_every_host_the_stream_names_the_players_read_does_not(app, server, tmp_path):
    """The stream's playlists and segments on another host, and a redirect to another host: mpv sends
    the headers there too (it has no per-host rule); the player's own read sends them only to the
    listed host. 127.0.0.1 is the other host of a localhost address (the Host header tells them apart)."""
    port = server.address.rsplit(':', 1)[1]
    player = Player(app, tmp_path)
    window = player.window
    streams = local_addresses.streams_of(window)
    try:
        streams.headers = [('X-Token', 'tok, 42')]
        streams.header_sites = ['localhost']
        for path in ('away/vod.m3u8', 'redirect/vod.m3u8'):
            server.requests.clear()
            opened(player, f'http://localhost:{port}/{path}')
            player.wait(lambda: any(p.endswith('.ts') for p, _ in server.requests), 10)
            requests = list(server.requests)
            elsewhere = [(p, h) for p, h in requests if h.get('Host', '').startswith('127.0.0.1')]
            # mpv: the segments on the other host have the header.
            assert any(p.endswith('.ts') and h.get('X-Token') == 'tok, 42' for p, h in elsewhere), (path, elsewhere)
            # The player's own reads there (the manifest, a variant or subtitle playlist, a WebVTT head) have none.
            without = [p for p, h in elsewhere if 'X-Token' not in h]
            assert without and not any(p.endswith('.ts') for p in without), (path, without)
            # At the listed host itself both send it.
            assert all(h.get('X-Token') == 'tok, 42' for p, h in requests
                       if h.get('Host', '').startswith('localhost')), path
            print(f'{path}: other host requests {[(p, "X-Token" in h) for p, h in elsewhere][:8]}')
            window.close_file()
    finally:
        player.close()
