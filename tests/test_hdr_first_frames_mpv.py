# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The first frames of a video whose kind (SDR / HDR) differs from the last one's, and Dolby
Vision without its RPU, in a real mpv. Run with LUXACRIS_INTEGRATION=1 on Windows.

A recorder script inside mpv notes, for every change of hdr-reference-white, the frame mpv is
at (estimated-frame-number) and whether the new file's first frame has been shown yet
(playback-restart), and the white in force when that first frame is shown. Windows stay
off-screen and never take focus (conftest); mpv runs muted.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

from conftest import styled_app
from disc_fixtures import CLUSTER, INFO, SEGMENT, TRACKS, children, element, uint
from luxacris import display_probe
from luxacris.config import executable
from luxacris.display_probe import DisplayInfo
from test_display_output_mpv import make_clip
from test_local_integration import WAIT_S, Player

pytestmark = [pytest.mark.integration, pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')]

RECORDER = r'''local utils = require 'mp.utils'
local log, restarted = {}, false
local function rec(what, value)
  log[#log + 1] = {what = what, value = value, frame = mp.get_property_native('estimated-frame-number'),
                   restarted = restarted, path = mp.get_property('path')}
  mp.set_property('user-data/luxacris-first-frames', utils.format_json(log))
end
mp.register_event('start-file', function() restarted = false; rec('start-file') end)
mp.register_event('playback-restart', function()
  if not restarted then restarted = true; rec('first-frame', mp.get_property_native('hdr-reference-white')) end
end)
mp.observe_property('hdr-reference-white', 'native', function(_, v) rec('white', v) end)
mp.observe_property('video-params/gamma', 'native', function(_, v) rec('gamma', v) end)
'''

STAND_IN = DisplayInfo(hdr_enabled=True, hdr_supported=True, max_nits=1000.0, sdr_white_nits=160.0)


def encode(source, path, x265, vf):
    result = subprocess.run([executable('mpv'), '--no-config', '--really-quiet', str(source), vf,
                             '--ovc=libx265', f'--ovcopts=preset=ultrafast,x265-params=%{len(x265)}%{x265}',
                             f'--o={path}'], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=120)
    if result.returncode or not path.is_file() or not path.stat().st_size:
        pytest.skip(f'libx265 could not encode {path.name}: {result.stderr[-300:]!r}')
    return path


@pytest.fixture(scope='module')
def clips(tmp_path_factory):
    folder = tmp_path_factory.mktemp('first-frames')
    source = folder / 'ramp.y4m'
    make_clip(source, seconds=12)
    sdr = encode(source, folder / 'sdr.mkv', 'colorprim=bt709:transfer=bt709:colormatrix=bt709:log-level=error',
                 '--vf=format=fmt=yuv420p:colormatrix=bt.709:primaries=bt.709:gamma=bt.1886')
    pq = encode(source, folder / 'pq.mkv',
                'colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:range=limited:max-cll=1000,400:'
                'log-level=error', '--vf=format=fmt=yuv420p10:colormatrix=bt.2020-ncl:primaries=bt.2020:gamma=pq')
    hlg = encode(source, folder / 'hlg.mkv',
                 'colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc:range=limited:log-level=error',
                 '--vf=format=fmt=yuv420p10:colormatrix=bt.2020-ncl:primaries=bt.2020:gamma=hlg')
    source.unlink()
    return {'sdr': sdr, 'pq': pq, 'hlg': hlg, 'folder': folder}


@pytest.fixture
def recorded(monkeypatch, clips):
    script = clips['folder'] / 'recorder.lua'
    script.write_text(RECORDER, encoding='utf-8')
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: STAND_IN)
    from luxacris.app import PlayerWindow
    original = PlayerWindow.mpv_arguments
    monkeypatch.setattr(PlayerWindow, 'mpv_arguments', lambda self: [*original(self), f'--script={script}'])


def log(player):
    return json.loads(player.query('user-data/luxacris-first-frames', WAIT_S) or '[]')


def same(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def first_frame(player, path):
    """(the white when `path`'s first frame was shown, the recorder's entries since its start)."""
    entries = log(player)
    begin = max(i for i, e in enumerate(entries) if e['what'] == 'start-file' and same(e['path'], path))
    mine = entries[begin:]
    shown = [e for e in mine if e['what'] == 'first-frame']
    return (shown[0]['value'] if shown else None), mine


def changed_after(entries, white):
    """White changes after the first frame was shown: playback-restart comes after that frame,
    so the white read there could already be a corrected one."""
    return [e for e in entries if e['what'] == 'white' and e['restarted'] and e['value'] != white]


def play(player, path, white):
    """Open `path`; wait for its first decoded frame and for the white the player settles on."""
    window = player.window
    window.open_path(path)
    # a new kind of video: a cold Direct3D 11 cache compiles its programs, mpv answering nothing (WAIT_S)
    player.loaded(path, WAIT_S)
    player.wait(lambda: (window.video_params or {}).get('gamma'), WAIT_S)
    player.wait(lambda: player.query('hdr-reference-white', WAIT_S) == white, WAIT_S)
    player.wait(lambda: first_frame(player, path)[0] is not None, WAIT_S)
    return first_frame(player, path)


def start(app, tmp_path, clips, **setup):
    """The SDR clip opened with the setup as the defaults: chosen before a video plays (a choice changed
    while one plays is that video's own (design 11.29), and the next file would not
    get it)."""
    player = Player(app, tmp_path)
    window = player.window
    window.set_display_setup(mode='hdr10', sdr_mode='brighter', sdr_white=300, **setup)
    window.open_path(clips['sdr'])
    player.loaded(clips['sdr'], WAIT_S)
    player.wait(lambda: (window.video_params or {}).get('gamma'), WAIT_S)
    player.wait(lambda: player.query('hdr-reference-white', WAIT_S) == 300, WAIT_S)
    return player


def test_the_first_frame_after_a_change_of_kind_gets_its_own_settings(hdr_swapchain, clips, recorded, tmp_path):
    """SDR (Brighter, 300 nits) then HDR10, HLG, SDR: each file's first frame is shown with
    its own kind's white (HDR10 after SDR never shows its first frame at SDR's 300 before its 160)."""
    app = styled_app()
    player = start(app, tmp_path, clips)
    try:
        wrong = []
        for kind, white in (('pq', 160), ('hlg', 160), ('sdr', 300)):
            shown, entries = play(player, clips[kind], white)
            print(kind, 'first frame at', shown, json.dumps(entries))
            if shown != white or changed_after(entries, white):
                wrong.append((kind, shown, entries))
            expected = player.window.display.expected
            if expected is None or expected.kind != ('sdr' if kind == 'sdr' else 'hdr'):
                wrong.append((kind, 'predicted', expected))
        assert not wrong, wrong
        assert not player.errors, player.errors
    finally:
        player.close()


DVVC = int.from_bytes(b'dvvC', 'big')


def with_dolby_vision(source, destination, record):
    """Rewrite a Matroska file (from mpv/lavf) with a Dolby Vision configuration record on its
    video track (a BlockAdditionMapping, as FFmpeg writes it) and no RPU in its frames: what
    a remux that dropped the RPU NAL units leaves."""
    data = Path(source).read_bytes()
    top = children(data, 0, len(data))
    header = next(raw for eid, raw, _ in top if eid != SEGMENT)
    segment = next(payload for eid, _, payload in top if eid == SEGMENT)
    parts = children(segment, 0, len(segment))
    keep = {eid: payload for eid, _, payload in parts if eid in (INFO, TRACKS)}
    entries = []
    for eid, raw, payload in children(keep[TRACKS], 0, len(keep[TRACKS])):
        if eid == 0xBF:         # CRC-32 of the old Tracks: wrong once rewritten, and not a child list
            continue
        if eid != 0xAE:         # not a TrackEntry
            entries.append(raw)
            continue
        fields = {child: value for child, _, value in children(payload, 0, len(payload))}
        if fields.get(0x83) == b'\x01':      # TrackType: video
            raw = element(eid, payload, element(0x41E4, uint(0x41E7, DVVC), element(0x41ED, record)))
        entries.append(raw)
    clusters = b''.join(raw for eid, raw, _ in parts if eid == CLUSTER)
    body = element(INFO, keep[INFO]) + element(TRACKS, *entries) + clusters
    Path(destination).write_bytes(header + element(SEGMENT, body))
    return Path(destination)


def record_8_2(compatibility=2):
    """Profile 8, level 6, RPU and base-layer flags set, the signal compatibility id."""
    return bytes([1, 0, 8 << 1, (6 << 3) | 0b101, compatibility << 4]) + bytes(19)


def test_dolby_vision_without_an_rpu_plays_as_its_base_layer(hdr_swapchain, clips, recorded, tmp_path):
    """A profile 8.2 record on an SDR HEVC stream without RPU NAL units. mpv's track-list says
    profile 8; the frames are the BT.709 base layer (no colormatrix=dolbyvision). The player
    finds no RPU in the first frame, so its first frame gets the SDR white; it treats it as SDR
    and says why the RPU is not applied."""
    from luxacris.display_menu import dolby_vision_value
    dv = with_dolby_vision(clips['sdr'], tmp_path / 'dv82-norpu.mkv', record_8_2())
    app = styled_app()
    player = start(app, tmp_path, clips)
    window = player.window
    try:
        shown, entries = play(player, dv, 300)
        print('dv82-norpu', shown, json.dumps(entries))
        assert shown == 300 and not changed_after(entries, 300), entries
        assert window.display.expected.dolby_vision.in_stream is False
        assert window.dv_profile == 8
        assert window.video_params['gamma'] == 'bt.1886'
        assert window.video_params.get('colormatrix') != 'dolbyvision'
        assert window.display.rpu() == 'missing' and window.display.kind() == 'sdr'
        assert 'no RPU in the stream (base layer)' in window.display.input_lines()[1]
        assert dolby_vision_value(window) == 'Not used · no RPU in the stream (profile 8)'
        assert 'Dolby Vision' not in window.display.tone_line()
        assert not player.errors, player.errors
    finally:
        player.close()


def archived_dolby_vision():
    """A profile 8.1 span of a real film (media outside the repository, tests/media.py; skips without it)."""
    import media
    return Path(media.span('dolby-vision-8.1')[0])


@pytest.mark.parametrize('rpu', [True, False])
def test_dolby_vision_8_1_with_its_rpu_on_and_off(hdr_swapchain, clips, recorded, tmp_path, rpu):
    """A real 8.1 stream after SDR: predicted HDR from its header (HDR10 base, RPU present),
    its first frame at the HDR white either way. With the RPU applied mpv maps it
    (colormatrix=dolbyvision); with Base layer the format filter gives the PQ base
    (video-out-params)."""
    dv = archived_dolby_vision()
    app = styled_app()
    player = start(app, tmp_path, clips, dolby_vision=rpu)
    window = player.window
    try:
        shown, entries = play(player, dv, 160)
        print('dv81', rpu, json.dumps(entries))
        assert shown == 160 and not changed_after(entries, 160), entries
        assert window.display.expected.dolby_vision.in_stream is True
        assert window.dv_profile == 8 and window.video_params.get('colormatrix') == 'dolbyvision'
        assert window.display.rpu() == ('applied' if rpu else 'off')
        if not rpu:
            player.wait(lambda: window.video_out_gamma == 'pq', WAIT_S)
        assert window.display.kind() == 'hdr'
        assert not player.errors, player.errors
    finally:
        player.close()
