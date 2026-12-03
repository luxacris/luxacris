# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Local Player's display and audio options in a real mpv (vo=gpu-next): the
subtitles' white on an HDR output, the colour profile, sync to the display,
maximum volume and ReplayGain. Run with LUXACRIS_INTEGRATION=1 on Windows.

mpv renders into an off-screen, non-activating Qt widget (test_display_output_mpv's
`player`: --force-render, --ao=null); screenshots are files in the target colour
space (16-bit PNG, tagged), read here.
"""
from dataclasses import replace
import os
from pathlib import Path
import struct
import subprocess
import time
import zlib

import pytest
from PySide6.QtCore import QSettings

from luxacris.config import executable
from luxacris.display_output import ASS_COLOUR_SPACE, DisplaySetup, display_arguments, display_properties
from luxacris.display_probe import DisplayInfo, icc_file_problem
from luxacris.display_integration import DisplayIntegration
from test_display_output_mpv import HDR_TAG, make_clip, player  # noqa: F401 (the fixture)

pytestmark = [pytest.mark.integration, pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')]

# A white box at (40,40)-(160,100) of the 320x180 clip: no outline, no shadow.
BOX_ASS = r"""[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 180

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Box,Arial,20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,9:00:00.00,Box,,0,0,0,,{\pos(40,40)\p1}m 0 0 l 120 0 120 60 0 60
"""
SHOT = ['--screenshot-format=png', '--screenshot-high-bit-depth=yes', '--screenshot-tag-colorspace=yes',
        '--screenshot-png-filter=0', '--screenshot-png-compression=1']
M1, M2, C1, C2, C3 = 2610 / 16384, 2523 / 4096 * 128, 3424 / 4096, 2413 / 4096 * 32, 2392 / 4096 * 32
HDR_DISPLAY = DisplayInfo(hdr_supported=True, hdr_enabled=True, max_nits=1000, sdr_white_nits=160,
                          advanced_color=True)
SDR_DISPLAY = DisplayInfo(hdr_supported=False, hdr_enabled=False, max_nits=300, sdr_white_nits=80,
                          advanced_color=False, sdr_profile_name='sRGB Color Space Profile.icm')
COLOR = Path(os.environ.get('SystemRoot') or r'C:\Windows') / 'System32' / 'spool' / 'drivers' / 'color'
FFMPEG = Path(os.environ.get('LUXACRIS_FFMPEG')
              or Path(__file__).resolve().parents[1] / '.tools' / 'ffmpeg' / 'bin' / 'ffmpeg.exe')


def pgs_box(path, width=320, height=180, box=(40, 40, 160, 100), y=235):
    """A PGS (.sup) with one box (palette Y=y, neutral chroma, opaque) from 0 s, cleared at one hour."""
    def segment(kind, body, pts):
        return b'PG' + struct.pack('>IIBH', pts, 0, kind, len(body)) + body
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    rle = bytes([0, 0xC0 | (w >> 8), w & 0xFF, 1, 0, 0]) * h
    pcs = struct.pack('>HHBHBBBB', width, height, 0x10, 0, 0x80, 0, 0, 1) + struct.pack('>HBBHH', 0, 0, 0, x0, y0)
    wds = struct.pack('>BBHHHH', 1, 0, x0, y0, w, h)
    pds = struct.pack('>BB', 0, 0) + bytes([1, y, 128, 128, 255])
    ods = struct.pack('>HBB', 0, 0, 0xC0) + (len(rle) + 4).to_bytes(3, 'big') + struct.pack('>HH', w, h) + rle
    clear = struct.pack('>HHBHBBBB', width, height, 0x10, 1, 0x00, 0, 0, 0)
    end = 3600 * 90000
    Path(path).write_bytes(segment(0x16, pcs, 0) + segment(0x17, wds, 0) + segment(0x14, pds, 0)
                           + segment(0x15, ods, 0) + segment(0x80, b'', 0) + segment(0x16, clear, end)
                           + segment(0x17, wds, end) + segment(0x80, b'', end))


def pq_nits(code):
    p = max(code, 0.0) ** (1 / M2)
    return 10000 * (max(p - C1, 0) / (C2 - C3 * p)) ** (1 / M1)


def read_png(path):
    """[rows][x] -> (r, g, b) in 0..1 of an unfiltered 16-bit RGB(A) PNG."""
    data = Path(path).read_bytes()
    pos, idat, info = 8, b'', None
    while pos < len(data):
        length, kind = struct.unpack('>I4s', data[pos:pos + 8])
        if kind == b'IHDR':
            info = struct.unpack('>IIBBBBB', data[pos + 8:pos + 8 + length])
        elif kind == b'IDAT':
            idat += data[pos + 8:pos + 8 + length]
        pos += 12 + length
    width, height, depth, ctype = info[:4]
    assert depth == 16, depth
    chans = {2: 3, 6: 4}[ctype]
    raw = zlib.decompress(idat)
    stride = 1 + width * chans * 2

    def pixel(x, y):
        row = raw[y * stride:(y + 1) * stride]
        assert row[0] == 0, 'filtered PNG row'
        at = 1 + x * chans * 2
        return tuple(int.from_bytes(row[at + 2 * c:at + 2 * c + 2], 'big') / 65535 for c in range(3))
    return width, height, pixel


def box_nits(path):
    """The subtitle box's and the background's luminance (PQ, BT.2020 weights), in nits."""
    width, height, pixel = read_png(path)
    sx, sy = width / 320, height / 180

    def nits(x, y):
        r, g, b = (pq_nits(c) for c in pixel(int(x * sx), int(y * sy)))
        return 0.2627 * r + 0.6780 * g + 0.0593 * b
    return nits(100, 70), nits(100, 140)


def needs_the_players_mpv(player):
    """What the test reads needs sub-ass-color-space, which a stock mpv lacks."""
    if not isinstance(player.query(ASS_COLOUR_SPACE), str):
        pytest.skip("needs the player's mpv build (a stock mpv has no sub-ass-color-space: installer/mpv-patches)")


def shot(player, path):
    response = player.reply('screenshot-to-file', str(path), 'window')
    assert response.get('error') == 'success', response
    return path


def test_the_subtitles_white_follows_the_setting_on_an_hdr_output(hdr_swapchain, player, tmp_path):
    """sub-hdr-peak sets the text subtitles' white over HDR video: a white box reads
    the chosen nits (PQ screenshot of the HDR10 target); mpv reads the value back."""
    clip, subs = tmp_path / 'clip.y4m', tmp_path / 'box.ass'
    make_clip(clip)
    subs.write_text(BOX_ASS, encoding='utf-8')
    info = HDR_DISPLAY
    setup = DisplaySetup(mode='hdr10', peak=1000)
    player.start(clip, [f'--vf={HDR_TAG}', f'--sub-file={subs}', '--sub-visibility=yes', *SHOT,
                        *display_arguments(setup, info)])
    found = {}
    for white in (100, 203, 300):
        props = display_properties(replace(setup, sub_white=white), info, 'hdr')
        assert props['sub-hdr-peak'] == white
        player.apply(replace(setup, sub_white=white), info)
        assert player.query('sub-hdr-peak') == ('sdr' if white == 203 else white)    # mpv names 203 'sdr'
        found[white] = box_nits(shot(player, tmp_path / f'w{white}.png'))
    print('subtitle white (box, background) nits:', found)
    for white, (box, _) in found.items():
        assert box == pytest.approx(white, rel=0.05), found
    # The Windows white: the probed SDR white goes out as the number.
    player.apply(replace(setup, sub_white=0), info)
    assert player.query('sub-hdr-peak') == 160
    # SDR output: mpv's own auto again (the subtitles follow the SDR white).
    player.apply(DisplaySetup(mode='sdr'), info)
    assert player.query('sub-hdr-peak') == 'auto'


def test_a_chosen_colour_profile_reaches_mpv_on_sdr_output(player, tmp_path):
    """Colour profile ▸ a file: icc-profile carries it on classic SDR output and mpv
    reads it back; Off and HDR output send none (MHC2 stays Windows')."""
    profile = next((p for p in sorted(COLOR.glob('*.ic[cm]')) if not icc_file_problem(p)), None)
    if profile is None:
        pytest.skip('no RGB display profile in the Windows colour folder')
    clip = tmp_path / 'clip.y4m'
    make_clip(clip)
    info = SDR_DISPLAY
    chosen = DisplaySetup(icc_mode='file', icc_file=str(profile))
    logs = []
    player.backend.event.connect(lambda m: logs.append(m) if m.get('event') == 'log-message' else None)
    player.start(clip, display_arguments(DisplaySetup(), info))
    player.reply('request_log_messages', 'warn')
    player.apply(chosen, info)
    assert player.query('icc-profile') == str(profile)
    assert player.query('icc-profile-auto') is False
    passes = ' '.join(p.get('desc', '') for p in (player.query('vo-passes') or {}).get('fresh', []))
    assert 'ICC 3DLUT' in passes, passes                     # libplacebo maps through the profile
    # A good profile gives no ICC failure (DisplayIntegration.log_message would take it as one).
    warned = [m for m in logs if DisplayIntegration.icc_failure(m)]
    assert not warned, warned
    # A profile with a valid header and a broken body: mpv says so in its log, and draws without it.
    broken = tmp_path / 'broken.icm'
    broken.write_bytes(profile.read_bytes()[:128] + bytes(range(256)) * 4)
    assert icc_file_problem(broken) == ''                    # the header check passes
    player.apply(replace(chosen, icc_file=str(broken)), info)
    player.settle(1.0)
    warned = [m for m in logs if DisplayIntegration.icc_failure(m)]
    print('broken profile log:', [(m.get('level'), m.get('prefix'), m.get('text')) for m in logs][-8:])
    assert warned, logs[-8:]
    passes = ' '.join(p.get('desc', '') for p in (player.query('vo-passes') or {}).get('fresh', []))
    assert 'ICC 3DLUT' not in passes, passes
    # The next file keeps the profile mpv has (it reads one only when the path changes)
    # and says nothing again, so the player keeps the verdict across files
    # (DisplayIntegration.icc_follow).
    before = len(logs)
    player.reply('loadfile', str(clip))
    player.settle(1.5)
    again = [m for m in logs[before:] if DisplayIntegration.icc_failure(m)]
    assert not again, again
    passes = ' '.join(p.get('desc', '') for p in (player.query('vo-passes') or {}).get('fresh', []))
    assert 'ICC 3DLUT' not in passes, passes
    player.apply(DisplaySetup(icc_mode='off'), info)
    assert player.query('icc-profile') == '' and player.query('icc-profile-auto') is False
    player.apply(DisplaySetup(), info)
    assert player.query('icc-profile-auto') is True          # Auto: the Windows profile
    player.apply(replace(chosen, mode='hdr10'), info)
    assert player.query('icc-profile') == '' and player.query('icc-profile-auto') is False


@pytest.mark.serial                  # display sync follows frame timing: the GPU to itself
def test_sync_to_the_display_reports_whether_it_runs(player, tmp_path):
    """video-sync=display-resample: mpv's display-sync-active and the speed it plays
    at; back to the audio clock it stops."""
    clip = tmp_path / 'clip.y4m'
    make_clip(clip, seconds=8)
    player.start(clip, ['--video-sync=display-resample'])
    player.reply('set_property', 'pause', False)
    player.settle(3.0)
    state = {name: player.query(name) for name in ('video-sync', 'display-sync-active', 'display-fps',
                                                   'video-speed-correction', 'audio-speed-correction',
                                                   'mistimed-frame-count', 'vsync-jitter')}
    print('display sync:', state)
    assert state['video-sync'] == 'display-resample'
    assert state['display-sync-active'] is True
    assert isinstance(state['video-speed-correction'], float)
    player.reply('set_property', 'video-sync', 'audio')
    player.settle(1.0)
    assert player.query('display-sync-active') is False


@pytest.mark.serial                  # display sync follows frame timing: the GPU to itself
def test_the_sync_row_follows_real_mpv(app, tmp_path):
    """The Local Player's Sync to the display row against a real mpv: mpv never sends
    display-sync-active as an observed property, so the row must come from the poll.
    It reads active (with the speed) while the video plays, and again after a seek
    and a pause/resume."""
    from local_fixtures import write_y4m
    from luxacris.local_refresh import RefreshRateFeature
    from test_local_integration import Player
    clip = write_y4m(tmp_path / 'sync.y4m', seconds=20, fps=24)
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('display/refresh_sync', 'display-resample')
    settings.sync()
    player = Player(app, tmp_path, clip)
    window = player.window
    sync = next(f for f in window.features if isinstance(f, RefreshRateFeature))

    def running():
        return sync.sync_value().startswith('On · speed')

    try:
        player.loaded(clip)
        if window.paused:
            window.toggle_pause()
        player.wait(running, timeout=10)
        seen = {'playing': sync.sync_value(), 'mpv': player.query('display-sync-active')}
        assert seen['mpv'] is True, seen
        window.seek_percent(50)
        player.wait(lambda: player.query('time-pos') > 8)
        player.wait(running, timeout=10)
        window.toggle_pause()
        player.wait(lambda: window.paused)
        settle = time.monotonic() + 1.5          # the poll asks once after a pause change
        player.wait(lambda: time.monotonic() > settle)
        seen['paused'] = sync.sync_value()
        assert seen['paused'] == 'On · paused', seen
        window.toggle_pause()
        player.wait(lambda: not window.paused)
        player.wait(running, timeout=10)
        seen['resumed'] = sync.sync_value()
        print('sync row:', seen)
        assert not player.errors, player.errors
    finally:
        player.close()


@pytest.fixture
def app():
    from conftest import styled_app
    return styled_app()


def test_maximum_volume_and_replaygain_read_back(player, tmp_path):
    """volume-max lets the volume go above 100 % (and caps it again); replaygain is
    mpv's and the track's gain is in track-list."""
    song = tmp_path / 'tagged.flac'
    result = subprocess.run([executable('mpv'), '--no-config', '--really-quiet',
                             'av://lavfi:sine=frequency=440:duration=3', '--of=flac', '--oac=flac',
                             '--oset-metadata=REPLAYGAIN_TRACK_GAIN=-6.50 dB,REPLAYGAIN_TRACK_PEAK=0.5',
                             f'--o={song}'],
                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=60)
    if result.returncode != 0 or not song.is_file():
        pytest.skip(f'mpv could not write a tagged FLAC: {result.stderr[-300:]!r}')
    clip = tmp_path / 'clip.y4m'
    make_clip(clip)
    player.start(clip, ['--volume-max=150', '--replaygain=track'])
    assert player.query('volume-max') == 150
    assert player.query('replaygain') == 'track'
    player.reply('set_property', 'volume', 140)
    assert player.query('volume') == 140
    player.reply('set_property', 'volume-max', 100)
    assert player.query('volume-max') == 100
    # mpv keeps a volume above a lowered maximum: the player sends the capped volume itself
    # (the slider's range, local_volume.set_volume_max).
    assert player.query('volume') == 140
    player.reply('loadfile', str(song))
    player.settle(1.5)
    tracks = [t for t in player.query('track-list') or [] if t.get('type') == 'audio']
    print('audio track:', {k: v for k, v in tracks[0].items() if 'replaygain' in k} if tracks else None)
    assert tracks and tracks[0].get('replaygain-track-gain') == pytest.approx(-6.5, abs=0.01)


def test_image_subtitles_keep_their_authored_brightness(hdr_swapchain, player, tmp_path):
    """Image subtitles (PGS) over HDR video: mpv reads their colours as the video's (PQ),
    so a box authored at about 200 nits comes out at that level whatever the subtitle
    white is; the player leaves image-subs-hdr-peak at mpv's 1000."""
    if not FFMPEG.is_file():
        pytest.skip('no ffmpeg to mux the PGS track')
    clip, sup, muxed = tmp_path / 'clip.y4m', tmp_path / 'box.sup', tmp_path / 'pgs.mkv'
    make_clip(clip)
    luma = 143                                   # limited-range Y: PQ code (143-16)/219, about 200 nits
    authored = pq_nits((luma - 16) / 219)
    pgs_box(sup, y=luma)
    # Muxed: mpv does not read an external .sup while paused on the first frame.
    subprocess.run([str(FFMPEG), '-y', '-hide_banner', '-loglevel', 'error', '-i', str(clip), '-i', str(sup),
                    '-map', '0:v', '-map', '1:s', '-c:v', 'ffv1', '-c:s', 'copy', str(muxed)],
                   check=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=60)
    info = HDR_DISPLAY
    setup = DisplaySetup(mode='hdr10', peak=1000)
    player.start(muxed, [f'--vf={HDR_TAG}', '--sid=1', '--sub-visibility=yes', *SHOT,
                         *display_arguments(setup, info)])
    needs_the_players_mpv(player)
    found = {}
    for white in (100, 300):
        player.apply(replace(setup, sub_white=white), info)
        assert player.query('image-subs-hdr-peak') == 1000          # mpv's default, untouched
        found[white] = box_nits(shot(player, tmp_path / f'pgs{white}.png'))
    print(f'image subtitle (box, background) nits, authored {authored:.1f}:', found)
    for white, (box, _) in found.items():
        assert box == pytest.approx(authored, rel=0.03), found
