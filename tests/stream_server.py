# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Streams for the address tests, made with ffmpeg and served on 127.0.0.1 (design 11.31).

Nothing leaves the machine: the media are ffmpeg's own test sources (testsrc2, a sine tone), made
in a temporary folder, and the server listens on 127.0.0.1 only.

- ``make_vod``: an HLS master playlist of three H.264 variants (1080p, 720p, 432p; 2 s segments,
  a keyframe every second) with an English WebVTT subtitle rendition (a cue every second,
  ``Cue 1`` … ``Cue 8``), and a DASH manifest of 1080p and 720p representations.
- ``make_hdr``: one-variant HLS masters of HEVC Main 10, PQ (``pq.m3u8``) and HLG (``hlg.m3u8``),
  declared by ``VIDEO-RANGE``, and the PQ one again as DASH with its transfer as a
  ``SupplementalProperty`` (``pq.mpd``).
- ``make_live``: 60 segments of 2 s for a live HLS playlist (below).

``Server`` serves the folder, and:
- ``/live/index.m3u8``: a sliding window of ``LIVE_WINDOW`` segments that moves on one segment every
  2 s from the server's ``live_start`` (no ``EXT-X-ENDLIST``: a live stream);
- ``/slow/<bytes per second>/<path>``: the file at that rate (buffering);
- ``/hold/<path>``: answers only once ``release`` is set (a stream that has not loaded yet);
- ``/redirect/<path>``: a 302 to ``<path>`` on 127.0.0.1 (another host for a localhost address);
- ``/away/<path>``: the playlist at ``<path>`` with its addresses on 127.0.0.1;
- every request's path and headers in ``requests`` (the request headers' test).
"""
import functools
import http.server
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time

from luxacris.config import ROOT

SEGMENT = 2.0
LIVE_WINDOW = 3
LIVE_SEGMENTS = 60
VARIANTS = ((1920, 1080, 3_000_000), (1280, 720, 1_500_000), (768, 432, 600_000))


def ffmpeg():
    """FFmpeg: LUXACRIS_FFMPEG, the checkout's (.tools\\ffmpeg\\bin), or PATH's."""
    for path in (os.environ.get('LUXACRIS_FFMPEG'), ROOT / '.tools' / 'ffmpeg' / 'bin' / 'ffmpeg.exe'):
        if path and Path(path).is_file():
            return str(path)
    return shutil.which('ffmpeg')


def run(*args, cwd=None):
    """ffmpeg with ``args``; in ``cwd`` (its DASH muxer writes the segments in the current folder)."""
    result = subprocess.run([ffmpeg(), '-hide_banner', '-loglevel', 'error', '-y', *map(str, args)], cwd=cwd,
                            capture_output=True, text=True, timeout=300, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError(f'ffmpeg failed: {result.stderr[-2000:]}')


def _source(seconds, width, height):
    return ('-f', 'lavfi', '-i', f'testsrc2=size={width}x{height}:rate=24:duration={seconds}',
            '-f', 'lavfi', '-i', f'sine=frequency=440:sample_rate=48000:duration={seconds}')


H264 = ('-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-g', '24', '-keyint_min', '24',
        '-sc_threshold', '0', '-c:a', 'aac', '-b:a', '64k')


def _hls(folder, seconds, width, height, *options, playlist_type='vod', start=0):
    folder.mkdir(parents=True, exist_ok=True)
    run(*_source(seconds, width, height), *H264, *options, '-f', 'hls', '-hls_time', str(int(SEGMENT)),
        '-hls_playlist_type', playlist_type, '-start_number', str(start),
        '-hls_segment_filename', folder / 'seg%03d.ts', folder / 'index.m3u8')


VTT_SECONDS = 8


def _subtitles(folder):
    """An English WebVTT rendition: ``Cue n`` from n-1 to n s (n = 1 … 8). The TS segments ffmpeg
    writes start at 1.4 s (its MPEG-TS offset), so the cues are mapped there (X-TIMESTAMP-MAP)."""
    folder.mkdir(parents=True, exist_ok=True)
    cues = ''.join(f'\n{n}\n00:00:{n - 1:02d}.000 --> 00:00:{n:02d}.000\nCue {n}\n' for n in range(1, VTT_SECONDS + 1))
    (folder / 'en.vtt').write_text('WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:126000,LOCAL:00:00:00.000\n' + cues,
                                   encoding='utf-8', newline='\n')
    (folder / 'index.m3u8').write_text(
        '#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:8\n#EXT-X-PLAYLIST-TYPE:VOD\n'
        f'#EXTINF:{VTT_SECONDS}.0,\nen.vtt\n#EXT-X-ENDLIST\n', encoding='utf-8', newline='\n')


def make_vod(folder, seconds=8):
    """The VOD HLS master (``vod.m3u8``) with subtitles, and ``vod.mpd`` (DASH)."""
    folder = Path(folder)
    lines = ['#EXTM3U', '#EXT-X-VERSION:4',
             '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="English",LANGUAGE="en",DEFAULT=NO,'
             'AUTOSELECT=YES,URI="subs/index.m3u8"']
    for width, height, rate in VARIANTS:
        _hls(folder / f'v{height}', seconds, width, height, '-b:v', str(rate))
        lines += [f'#EXT-X-STREAM-INF:BANDWIDTH={rate + 64000},RESOLUTION={width}x{height},'
                  'CODECS="avc1.640028,mp4a.40.2",VIDEO-RANGE=SDR,SUBTITLES="subs"', f'v{height}/index.m3u8']
    _subtitles(folder / 'subs')
    (folder / 'vod.m3u8').write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
    dash = folder / 'dash'
    dash.mkdir(exist_ok=True)
    run(*_source(seconds, 1920, 1080), '-map', '0:v', '-map', '0:v', '-map', '1:a', *H264,
        '-s:v:1', '1280x720', '-b:v:0', '3000k', '-b:v:1', '1500k', '-f', 'dash', '-seg_duration', str(int(SEGMENT)),
        '-use_template', '1', '-use_timeline', '0', '-adaptation_sets', 'id=0,streams=v id=1,streams=a',
        'vod.mpd', cwd=dash)
    return folder


HEVC_PARAMS = {'pq': 'colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:master-display='
                     'G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1):max-cll=1000,400',
               'hlg': 'colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc'}
RANGES = {'pq': 'PQ', 'hlg': 'HLG'}


def make_hdr(folder, seconds=4):
    """``pq.m3u8``, ``hlg.m3u8`` (HLS, HEVC Main 10 in MPEG-TS) and ``pq.mpd`` (DASH)."""
    folder = Path(folder)
    for kind, params in HEVC_PARAMS.items():
        out = folder / kind
        out.mkdir(parents=True, exist_ok=True)
        run('-f', 'lavfi', '-i', f'testsrc2=size=640x360:rate=24:duration={seconds}', '-c:v', 'libx265',
            '-preset', 'ultrafast', '-pix_fmt', 'yuv420p10le', '-tag:v', 'hvc1',
            '-x265-params', f'log-level=error:keyint=24:{params}',
            '-f', 'hls', '-hls_time', str(int(SEGMENT)), '-hls_playlist_type', 'vod',
            '-hls_segment_filename', out / 'seg%03d.ts', out / 'index.m3u8')
        (folder / f'{kind}.m3u8').write_text(
            '#EXTM3U\n#EXT-X-VERSION:4\n'
            f'#EXT-X-STREAM-INF:BANDWIDTH=900000,RESOLUTION=640x360,CODECS="hvc1.2.4.L93.B0",'
            f'VIDEO-RANGE={RANGES[kind]}\n{kind}/index.m3u8\n', encoding='utf-8', newline='\n')
    dash = folder / 'pqdash'
    dash.mkdir(exist_ok=True)
    run('-f', 'lavfi', '-i', f'testsrc2=size=640x360:rate=24:duration={seconds}', '-c:v', 'libx265',
        '-preset', 'ultrafast', '-pix_fmt', 'yuv420p10le', '-tag:v', 'hvc1',
        '-x265-params', f"log-level=error:keyint=24:{HEVC_PARAMS['pq']}", '-f', 'dash',
        '-seg_duration', str(int(SEGMENT)), '-use_template', '1', '-use_timeline', '0', 'pq.mpd', cwd=dash)
    text = (dash / 'pq.mpd').read_text(encoding='utf-8')
    # ffmpeg's DASH muxer does not write the transfer: the manifest says it as a packager does.
    if 'TransferCharacteristics' not in text:
        text = text.replace('<Representation ', '<SupplementalProperty schemeIdUri='
                            '"urn:mpeg:mpegB:cicp:TransferCharacteristics" value="16"/>\n\t\t\t<Representation ', 1)
        (dash / 'pq.mpd').write_text(text, encoding='utf-8')
    return folder


def make_live(folder):
    """``live/seg000.ts`` … (LIVE_SEGMENTS segments of 2 s, continuous timestamps), 320x180."""
    out = Path(folder) / 'live'
    _hls(out, int(LIVE_SEGMENTS * SEGMENT), 320, 180, '-b:v', '200k')
    return out


def live_playlist(start, now, window=LIVE_WINDOW, target=SEGMENT, segments=LIVE_SEGMENTS):
    """The live media playlist at ``now`` for a stream that started at ``start``: the last
    ``window`` segments that have "aired", no EXT-X-ENDLIST."""
    aired = min(segments, window + int((now - start) / target))
    first = max(0, aired - window)
    lines = ['#EXTM3U', '#EXT-X-VERSION:3', f'#EXT-X-TARGETDURATION:{int(target)}', f'#EXT-X-MEDIA-SEQUENCE:{first}']
    for n in range(first, aired):
        lines += [f'#EXTINF:{target:.1f},', f'seg{n:03d}.ts']
    return '\n'.join(lines) + '\n'


class Server:
    """A web server on 127.0.0.1 for ``folder`` (see the module's docstring)."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.requests = []          # (path, {header: value}) of every request
        self.live_start = time.monotonic()
        self.release = threading.Event()
        server = self

        class Handler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                server.requests.append((self.path, dict(self.headers.items())))
                path = self.path.split('?', 1)[0]
                if path == '/live/index.m3u8':
                    body = live_playlist(server.live_start, time.monotonic()).encode('ascii')
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/vnd.apple.mpegurl')
                    self.send_header('Content-Length', str(len(body)))
                    self.send_header('Cache-Control', 'no-cache')
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path.startswith('/redirect/'):
                    # A redirect to the same file on another host (127.0.0.1 for a localhost address).
                    self.send_response(302)
                    self.send_header('Location', f'{server.address}/{path[len("/redirect/"):]}')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                if path.startswith('/away/'):
                    # The playlist with every address in it on another host (127.0.0.1).
                    self._away(path[len('/away'):])
                    return
                if path.startswith('/hold/'):
                    server.release.wait(60)
                    self.path = self.path[len('/hold'):]
                elif path.startswith('/slow/'):
                    _, _, rate, rest = path.split('/', 3)
                    self._slow(int(rate), '/' + rest)
                    return
                super().do_GET()

            def _away(self, path):
                file = Path(self.translate_path(path))
                if not file.is_file():
                    self.send_error(404)
                    return
                base = server.address + path.rsplit('/', 1)[0] + '/'
                lines = []
                for line in file.read_text(encoding='utf-8').splitlines():
                    if line and not line.startswith('#'):
                        line = base + line
                    lines.append(re.sub(r'URI="([^"]+)"', lambda m: f'URI="{base}{m.group(1)}"', line))
                body = ('\n'.join(lines) + '\n').encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/vnd.apple.mpegurl')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _slow(self, rate, path):
                file = Path(self.translate_path(path))
                if not file.is_file():
                    self.send_error(404)
                    return
                data = file.read_bytes()
                self.send_response(200)
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Content-Type', self.guess_type(str(file)))
                self.end_headers()
                chunk = max(1, rate // 20)
                try:
                    for at in range(0, len(data), chunk):
                        self.wfile.write(data[at:at + chunk])
                        time.sleep(0.05)
                except (ConnectionError, OSError):
                    pass

        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0),
                                                     functools.partial(Handler, directory=str(self.folder)))
        self.httpd.daemon_threads = True
        self.address = f'http://127.0.0.1:{self.httpd.server_port}'
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.release.set()
        self.httpd.shutdown()
        self.httpd.server_close()
