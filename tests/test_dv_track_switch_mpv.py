# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Subtitles and audio picked during play on a Dolby Vision profile 7 file with both layers in one track, against
the player's mpv build (LUXACRIS_INTEGRATION=1, Windows): mpv splits the enhancement layer off into a hidden track,
whose packets get the base layer's file positions (installer/mpv-patches 0007), so the demuxer fetches the packets
of a track selected later (without them every refresh seek was refused: no subtitles and no sound after a switch).
S (cycle_subtitles) shows the text and then the image subtitles, Off hides them, S shows them again; another audio
track plays. The pictures are read with PrintWindow from the off-screen window, on Direct3D 11 with an HDR10 (PQ)
output and on Vulkan (an off-screen window gets no HDR swapchain there: SDR). Nothing is activated or moved
on-screen (conftest). A build without mpv 0007 is skipped, with the reason.

The clip is generated here, never a film: a PQ HEVC base layer from FFmpeg's libx265 with a second, smaller HEVC
stream interleaved as the enhancement layer (NAL type 63), two AC3 tracks, an SRT and a PGS track, in Matroska
with a profile 7 configuration record (dvcC) added."""
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest
from PySide6.QtCore import QPoint

from conftest import styled_app
from mpv_marks import carries, mark_of
from stream_server import ffmpeg
from test_local_integration import WAIT_S, Player
from test_local_view_integration import write_sup

sys.path.append(str(Path(__file__).resolve().parent.parent / 'scripts'))   # after tests/ (see test_subtitles_console_mpv)
from capture_user_guide import print_window, rect_in  # noqa: E402

pytestmark = [pytest.mark.integration, pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')]

SECONDS = 6
AT = 1.0        # the paused frame every picture is read at


def _run(tool, *args):
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)
    result = subprocess.run([tool, '-hide_banner', '-nostdin', '-loglevel', 'error', '-y', *map(str, args)],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, creationflags=flags, timeout=300)
    if result.returncode:
        pytest.skip(f'FFmpeg could not make the clip: {result.stderr[-300:]!r}')


def _nals(stream):
    """The NAL units of an Annex B stream, without their start codes."""
    starts, i = [], stream.find(b'\x00\x00\x01')
    while i >= 0:
        starts.append(i + 3)
        i = stream.find(b'\x00\x00\x01', i + 3)
    units = []
    for n, start in enumerate(starts):
        end = starts[n + 1] - 3 if n + 1 < len(starts) else len(stream)
        units.append(stream[start:end].rstrip(b'\x00'))
    return units


def _access_units(stream):
    """NAL units grouped by access unit (x265's aud=1: each starts with an access unit delimiter, type 35)."""
    units = []
    for nal in _nals(stream):
        if (nal[0] >> 1) & 0x3F == 35 or not units:
            units.append([])
        units[-1].append(nal)
    return units


def interleave(base, enhancement):
    """Profile 7 in one track: each base layer access unit followed by the enhancement layer's NAL units of the
    same frame, each carried in a NAL unit of type 63 (header 7E 01)."""
    out = bytearray()
    for bl, el in zip(_access_units(base), _access_units(enhancement)):
        for nal in bl:
            out += b'\x00\x00\x00\x01' + nal
        for nal in el:
            if (nal[0] >> 1) & 0x3F != 35:
                out += b'\x00\x00\x00\x01\x7e\x01' + nal
    return bytes(out)


def _vint(data, pos, marker):
    length = 9 - data[pos].bit_length()
    value = data[pos] if marker else data[pos] & ((1 << (8 - length)) - 1)
    for byte in data[pos + 1:pos + length]:
        value = value << 8 | byte
    return value, pos + length


def _children(data):
    pos, found = 0, []
    while pos < len(data):
        element, pos = _vint(data, pos, True)
        size, pos = _vint(data, pos, False)
        found.append((element, data[pos:pos + size]))
        pos += size
    return found


def _element(element, body):
    return element.to_bytes((element.bit_length() + 7) // 8, 'big') + b'\x01' + len(body).to_bytes(7, 'big') + body


SEGMENT, SEEK_HEAD, CUES, VOID, TRACKS, TRACK_ENTRY, TRACK_TYPE = (
    0x18538067, 0x114D9B74, 0x1C53BB6B, 0xEC, 0x1654AE6B, 0xAE, 0x83)
BLOCK_ADDITION_MAPPING, BLOCK_ADD_ID_TYPE, BLOCK_ADD_ID_EXTRA_DATA = 0x41E4, 0x41E7, 0x41ED
# The configuration record: version 1.0, profile 7, level 6, RPU, enhancement and base layer present, base layer
# compatibility 6 (as profile 7 discs are), the rest reserved.
DVCC = bytes([1, 0, 7 << 1 | 6 >> 5, (6 & 0x1F) << 3 | 0b111, 6 << 4]) + bytes(19)


def with_dolby_vision(path):
    """The video track's BlockAdditionMapping 'dvcC' (DVCC) added. The segment is written again without its
    SeekHead and Cues (their offsets would point past the longer Tracks; mpv indexes the clusters as it reads)."""
    data = path.read_bytes()
    (header_id, header), (segment_id, segment) = _children(data)
    assert segment_id == SEGMENT
    body = b''
    for element, content in _children(segment):
        if element in (SEEK_HEAD, CUES, VOID):
            continue
        if element == TRACKS:
            entries = b''
            for entry_id, entry in _children(content):
                if entry_id == TRACK_ENTRY and (TRACK_TYPE, b'\x01') in _children(entry):
                    entry += _element(BLOCK_ADDITION_MAPPING, _element(BLOCK_ADD_ID_TYPE, b'dvcC')
                                      + _element(BLOCK_ADD_ID_EXTRA_DATA, DVCC))
                entries += _element(entry_id, entry)
            content = entries
        body += _element(element, content)
    path.write_bytes(_element(header_id, header) + _element(SEGMENT, body))
    return path


@pytest.fixture(scope='module')
def dv7(tmp_path_factory):
    if not carries('0007-'):      # before the clip is made
        pytest.skip('this mpv lacks mpv 0007 (the enhancement layer\'s packets at the base layer\'s positions)')
    tool = ffmpeg()
    if not tool:
        pytest.skip('no FFmpeg to make the clip: set LUXACRIS_FFMPEG to an ffmpeg.exe (docs/dev/testing.md), '
                    'or put one in .tools\\ffmpeg\\bin or on PATH')
    folder = tmp_path_factory.mktemp('dv7')
    # No B-frames: a raw HEVC stream's timestamps follow from its order (+genpts). mpv's Matroska demuxer leaves
    # video packets without a DTS either way, so the enhancement layer's packets have neither DTS nor position.
    x265 = 'aud=1:bframes=0:keyint=24:min-keyint=24:log-level=error'
    pq = ':colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:range=limited'
    for name, size in (('base', '640x360'), ('enhancement', '320x180')):
        _run(tool, '-f', 'lavfi', '-i', f'color=c=0x303030:s={size}:r=24:d={SECONDS}', '-c:v', 'libx265',
             '-pix_fmt', 'yuv420p10le', '-x265-params', x265 + pq, '-f', 'hevc', folder / f'{name}.hevc')
    joined = folder / 'joined.hevc'
    joined.write_bytes(interleave((folder / 'base.hevc').read_bytes(), (folder / 'enhancement.hevc').read_bytes()))
    srt = folder / 'text.srt'
    srt.write_text(f'1\n00:00:00,000 --> 00:00:{SECONDS:02d},000\nHHHHHHHH\nHHHHHHHH\n', encoding='utf-8')
    sup = write_sup(folder / 'image.sup', (640, 360), (170, 302, 300, 40), end=SECONDS)
    clip = folder / 'dv7.mkv'
    _run(tool, '-fflags', '+genpts', '-r', '24', '-f', 'hevc', '-i', joined, '-f', 'lavfi', '-i', f'sine=f=440:d={SECONDS}',
         '-f', 'lavfi', '-i', f'sine=f=660:d={SECONDS}', '-i', srt, '-i', sup,
         '-map', '0:v', '-map', '1:a', '-map', '2:a', '-map', '3:s', '-map', '4:s', '-c:v', 'copy',
         '-c:a', 'ac3', '-c:s:0', 'srt', '-c:s:1', 'copy',
         '-metadata:s:a:0', 'language=eng', '-metadata:s:a:1', 'language=eng',
         '-metadata:s:s:0', 'language=eng', '-metadata:s:s:1', 'language=eng', clip)
    return with_dolby_vision(clip)


def settle(app, seconds):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        app.processEvents()
        time.sleep(0.01)


def frame(window):
    ratio = window.devicePixelRatioF()
    return print_window(int(window.winId())).copy(rect_in(window.video, window.mapToGlobal(QPoint(0, 0)), ratio))


def changed(before, after, start=60):
    """Pixels (every 2nd, below ``start`` % of the picture) that differ clearly between two pictures of the same
    paused frame: the subtitles drawn on one of them."""
    count = 0
    for y in range(after.height() * start // 100, after.height(), 2):
        for x in range(0, after.width(), 2):
            p, q = before.pixelColor(x, y), after.pixelColor(x, y)
            count += abs(p.red() - q.red()) + abs(p.green() - q.green()) + abs(p.blue() - q.blue()) > 90
    return count


def drawn(app, player, off, want, timeout=10.0):
    """The subtitles' pixels once the picture holds: True as soon as some show (``want``), else after it held."""
    window = player.window
    deadline, last = time.monotonic() + timeout, None
    while time.monotonic() < deadline:
        settle(app, 0.4)
        count = changed(off, frame(window))
        if want and count > 200:
            return count
        if not want and count == last:
            return count
        last = count
    return last


@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_s_shows_subtitles_and_another_audio_track_plays_on_a_dolby_vision_profile_7_file(api, dv7, tmp_path,
                                                                                           monkeypatch):
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    from luxacris.app import PlayerWindow
    log = tmp_path / 'mpv.log'
    original = PlayerWindow.mpv_arguments
    monkeypatch.setattr(PlayerWindow, 'mpv_arguments', lambda self: [*original(self), f'--log-file={log}'])
    app = styled_app()
    player = Player(app, tmp_path, dv7)
    window = player.window
    try:
        player.loaded(timeout=WAIT_S)
        # mpv split the layer off with 0007's change (its mark is in the splitter's line): an FFmpeg or mpv
        # without the splitter would leave nothing to switch around, and the test would pass without it.
        splitter = mark_of('0007-')[1]
        player.wait(lambda: log.is_file() and splitter in log.read_text(encoding='utf-8', errors='replace'),
                    WAIT_S)
        assert 'Dolby Vision Profile 7 splitter: BL stream' in log.read_text(encoding='utf-8', errors='replace')
        assert player.query('current-gpu-context') == {'d3d11': 'd3d11', 'vulkan': 'winvk'}[api]
        assert (window.selected_video() or {}).get('dolby-vision-profile') == 7
        if api == 'd3d11':
            window.set_display_setup(mode='hdr10', tone_mapper='player')
            player.wait(lambda: (player.query('video-target-params') or {}).get('gamma') == 'pq', WAIT_S)
        # Auto: English audio, English subtitles: none shown at the start (local_media.choose_subtitle).
        assert window.subtitles.currentData() == 'no'
        window.backend.set('osd-level', 0)
        window.backend.set('pause', True)
        window.backend.command('seek', AT, 'absolute+exact')
        settle(app, 1.5)
        off = frame(window)
        subs = [t['id'] for t in window.media_tracks if t.get('type') == 'sub']
        for want in (subs[0], subs[1], 'no', subs[0]):    # S: text, image, Off, text again
            window.cycle_subtitles()
            player.wait(lambda: player.query('sid') == (False if want == 'no' else want), WAIT_S)
            count = drawn(app, player, off, want != 'no')
            assert (count > 200) == (want != 'no'), (api, want, count)
        assert player.query('sub-text') == 'HHHHHHHH\nHHHHHHHH'
        # Another audio track, while playing: its decoder gets packets and plays on.
        window.backend.set('pause', False)
        before = window.current_audio_track()['id']
        window.cycle_audio()
        player.wait(lambda: player.query('aid') != before, WAIT_S)
        player.wait(lambda: (player.query('audio-pts') or 0) > 0 and abs(player.query('audio-pts')
                                                                         - player.query('time-pos')) < 0.5, WAIT_S)
        assert not player.errors, player.errors
    finally:
        player.close()
