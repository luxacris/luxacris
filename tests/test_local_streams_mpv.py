# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Open URL… against a real mpv (design 11.15). Run with LUXACRIS_INTEGRATION=1 on Windows.

The streams are served on 127.0.0.1 by the test (nothing leaves the machine): an HLS playlist of
one MPEG-TS segment, and a web page with a <video> that only yt-dlp's generic extractor can open.
Windows stay off-screen and never take focus (conftest); mpv runs with --ao=null.
Measured in two integration tier runs: 1.6-2.5 s for the HLS test and 2.8-7.1 s for
the page test, setup and teardown included.
"""
import functools
import http.server
from pathlib import Path
import subprocess
import threading

import pytest

from luxacris.config import executable
from luxacris.sharpen import AUTO_STREAM
from conftest import styled_app
from local_fixtures import write_y4m
from test_local_integration import Player

pytestmark = pytest.mark.integration

# mpv's ytdl hook logs this (at verbose level) each time it starts yt-dlp.
YTDL_RUN = '[ytdl_hook] Starting subprocess'
PAGE = ('<!doctype html><html><head><title>Local clip page</title></head><body>'
        '<video controls src="clip.mp4"></video></body></html>')
PLAYLIST = ('#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:6\n#EXT-X-PLAYLIST-TYPE:VOD\n'
            '#EXTINF:6.0,\nseg.ts\n#EXT-X-ENDLIST\n')


def encode(source, destination, *options):
    result = subprocess.run([executable('mpv'), '--no-config', '--msg-level=all=error', str(source),
                             f'--o={destination}', '--ovc=libx264', '--ovcopts=preset=ultrafast,g=24', *options],
                            capture_output=True, text=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or not Path(destination).is_file():
        raise RuntimeError(f'mpv could not encode {destination}: {result.stderr or result.stdout}')


@pytest.fixture(scope='module')
def served(tmp_path_factory):
    """(address, folder) of a local web server; the HLS playlist and its segment are in the folder."""
    folder = tmp_path_factory.mktemp('streams')
    write_y4m(folder / 'clip.y4m', seconds=6)
    encode(folder / 'clip.y4m', folder / 'seg.ts', '--of=mpegts')
    (folder / 'index.m3u8').write_text(PLAYLIST, encoding='utf-8', newline='\n')

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=str(folder)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{httpd.server_port}', folder
    httpd.shutdown()


@pytest.fixture
def app():
    return styled_app()


def stream_loaded(player, timeout=30):
    window = player.window
    player.wait(lambda: (window.loaded and bool(window.media_tracks)) or player.errors, timeout)
    assert not player.errors, player.errors
    return window


def logged(player):
    """Every mpv log line from now on, with the ytdl hook at verbose level (it names each yt-dlp run)."""
    lines = []
    player.window.backend.diagnostic.connect(lines.append)
    player.window.backend.command('set_property', 'msg-level', 'all=warn,ytdl_hook=v')
    return lines


def test_hls_stream_plays_with_the_picture_chain_and_a_file_never_runs_yt_dlp(app, served, tmp_path):
    address, _ = served
    clip = tmp_path / 'clip.y4m'
    write_y4m(clip, seconds=2)
    player = Player(app, tmp_path)
    window = player.window
    try:
        log = logged(player)
        url = f'{address}/index.m3u8'
        assert window.open_stream(url)
        stream_loaded(player)
        assert window.stream_url == url and window.local_path == ''
        assert player.query('file-format') == 'hls'
        assert player.query('ytdl') is True
        # Auto's stream rules: Sharpen sharpens a stream (a local file takes its class's strength).
        player.wait(lambda: window.sharpen_strength == AUTO_STREAM)
        assert window._sharpen_reason() == 'stream'
        assert any('sharpen' in Path(s).name.lower() for s in player.query('glsl-shaders')), player.query('glsl-shaders')
        window.backend.command('seek', 4, 'absolute')
        player.wait(lambda: (player.query('time-pos') or 0) >= 3.9)
        assert any(line.startswith('Input: HLS · H.264') for line in window.info_lines()), window.info_lines()
        window.close_file()
        assert not window.library.has_entries()
        # A local file in the same mpv (started with --ytdl=yes for Open URL…): the hook leaves it alone,
        # as it left the direct stream (mpv opened that itself).
        window.open_path(clip)
        player.loaded(clip)
        assert not any(YTDL_RUN in line for line in log), [line for line in log if 'ytdl_hook' in line]
    finally:
        player.close()


@pytest.mark.skipif(executable('yt-dlp') is None, reason='no yt-dlp')
def test_a_web_page_opens_through_yt_dlp(app, served, tmp_path):
    address, folder = served
    encode(folder / 'clip.y4m', folder / 'clip.mp4')
    (folder / 'page.html').write_text(PAGE, encoding='utf-8')
    player = Player(app, tmp_path)
    window = player.window
    try:
        log = logged(player)
        assert window.open_stream(f'{address}/page.html')
        stream_loaded(player, timeout=60)
        assert player.query('file-format') in ('multi/edl', 'mp4', 'mov,mp4,m4a,3gp,3g2,mj2', 'edl')
        # The hook ran yt-dlp and said so (the control for the local-file check above).
        assert any(YTDL_RUN in line for line in log), [line for line in log if 'ytdl_hook' in line]
        # yt-dlp's generic extractor names the page's first <video> 'Local clip page (1)'.
        player.wait(lambda: window.windowTitle().startswith('Local clip page') and window.windowTitle().endswith(' · Lux Acris'))
    finally:
        player.close()
