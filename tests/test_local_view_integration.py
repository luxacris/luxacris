# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""WP-E against a real mpv (gpu-next): crop with the shader chain, subtitle placement on PGS, screenshots
(SDR and HDR; as shown against the window's own picture), A-B loop and second subtitles. Run with
LUXACRIS_INTEGRATION=1 on Windows.

Windows stay off-screen and never take focus. The four player screenshot cases save to short absolute
folders directly under pytest's session basetemp. The other cases save under their own tmp_path.
"""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter

from conftest import effects
from luxacris.config import executable
from luxacris.local_view import ViewFeature, to_jpeg
from test_local_integration import Player, app, dither_settled, media  # noqa: F401

sys.path.append(str(Path(__file__).resolve().parent.parent / 'scripts'))   # after tests/: scripts/ has a golden_frames.py too
from capture_user_guide import print_window  # noqa: E402

pytestmark = pytest.mark.integration

K, M = Qt.Key, Qt.KeyboardModifier


def write_y4m(path, width, height, frames=36, bars=0, level=None, bits=8):
    """A gradient (or flat ``level``) picture with ``bars`` black rows top and bottom."""
    one = 1 << (bits - 8)
    black = [16 * one] * width
    picture = [(16 + (x * 219) // max(1, width - 1) if level is None else level) * one for x in range(width)]
    code, tag = ('B', 'C420jpeg') if bits == 8 else ('<H', f'C420p{bits}')

    def pack(values):
        return bytes(values) if bits == 8 else b''.join(struct.pack('<H', v) for v in values)
    luma = pack(black) * bars + pack(picture) * (height - 2 * bars) + pack(black) * bars
    chroma = pack([128 * one]) * (width * height // 2)
    with Path(path).open('wb') as out:
        out.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 {tag}\n'.encode())
        for _ in range(frames):
            out.write(b'FRAME\n' + luma + chroma)
    return Path(path)


def _segment(kind, pts, data):
    return b'PG' + struct.pack('>IIBH', pts, 0, kind, len(data)) + data


def write_sup(path, canvas, rect, end=60.0):
    """A PGS subtitle: one opaque white rectangle ``rect`` (x, y, w, h) on ``canvas`` from 0 s to ``end``."""
    (cw, ch), (x, y, w, h) = canvas, rect
    row = b''
    left = w
    while left:
        run = min(left, 16383)
        row += b'\x00' + (bytes([0xC0 | (run >> 8), run & 0xFF, 1]) if run >= 64 else bytes([0x80 | run, 1]))
        left -= run
    bitmap = struct.pack('>HH', w, h) + (row + b'\x00\x00') * h
    wds = struct.pack('>BBHHHH', 1, 0, x, y, w, h)
    show = (_segment(0x16, 0, struct.pack('>HHBHBBBB', cw, ch, 0x10, 0, 0x80, 0, 0, 1) + struct.pack('>HBBHH', 0, 0, 0, x, y))
            + _segment(0x17, 0, wds) + _segment(0x14, 0, bytes([0, 0, 1, 235, 128, 128, 255]))
            + _segment(0x15, 0, struct.pack('>HBB', 0, 0, 0xC0) + len(bitmap).to_bytes(3, 'big') + bitmap)
            + _segment(0x80, 0, b''))
    t = int(end * 90000)
    hide = (_segment(0x16, t, struct.pack('>HHBHBBBB', cw, ch, 0x10, 1, 0, 0, 0, 0)) + _segment(0x17, t, wds)
            + _segment(0x80, t, b''))
    Path(path).write_bytes(show + hide)
    return Path(path)


def write_pq_clip(folder, ramp=False):
    """A 10-bit clip tagged PQ/BT.2020 in the container (FFV1 by the bundled mpv): black, ~PQ 50 %, peak;
    ``ramp``: a ramp from black to peak instead."""
    stem = 'hdr-ramp' if ramp else 'hdr'
    source = folder / f'{stem}-source.y4m'
    width, height = 320, 180
    levels = [64] * (width // 3) + [512] * (width // 3) + [940] * (width - 2 * (width // 3))
    if ramp:
        levels = [64 + (x * (940 - 64)) // (width - 1) for x in range(width)]
    row = b''.join(struct.pack('<H', v) for v in levels)
    with source.open('wb') as out:
        out.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 C420p10\n'.encode())
        for _ in range(48):
            out.write(b'FRAME\n' + row * height + struct.pack('<H', 512) * (width * height // 2))
    clip = folder / f'{stem}.mkv'
    subprocess.run([executable('mpv'), '--no-config', '--msg-level=all=error', str(source),
                    '--vf=format=gamma=pq:primaries=bt.2020', f'--o={clip}', '--ovc=ffv1', '--of=matroska',
                    '--ovcopts=color_trc=smpte2084,color_primaries=bt2020,colorspace=bt2020nc'],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return clip


def white_box(path):
    """Bounding box of near-white pixels (the test subtitles), sampled every 2 px."""
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB32)
    xs, ys = [], []
    for y in range(0, image.height(), 2):
        for x in range(0, image.width(), 2):
            color = image.pixelColor(x, y)
            if min(color.red(), color.green(), color.blue()) > 225:
                xs.append(x)
                ys.append(y)
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def png_chunks(path):
    data = Path(path).read_bytes()
    pos, chunks = 8, {}
    while pos < len(data):
        length, kind = struct.unpack('>I4s', data[pos:pos + 8])
        chunks[kind.decode()] = data[pos + 8:pos + 8 + length]
        pos += 12 + length
    return chunks


class ViewPlayer(Player):
    def __init__(self, app, folder, *, shots=None, **kwargs):
        super().__init__(app, folder, **kwargs)
        self.settings.setValue('screenshot/folder', str(shots if shots is not None else folder / 'shots'))
        self.view = next(f for f in self.window.features if isinstance(f, ViewFeature))
        self.view.restore(self.settings)

    def press(self, key, modifiers=M.NoModifier):
        self.window.key_action(key, modifiers)()

    def passes(self, prefix):
        return {p['desc'] for p in (self.query('vo-passes') or {}).get('fresh', []) if p['desc'].startswith(prefix)}

    def shot(self, flag='video', name='probe.png'):
        path = Path(self.settings.value('screenshot/folder')) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        request = self.window.backend.command_async('screenshot-to-file', str(path), flag)
        self.wait(lambda: request in self.responses, 30)
        assert self.responses[request]['error'] == 'success'
        return path


def test_crop_keeps_shaders_display_filter_and_compare(app, tmp_path, media):  # noqa: F811
    # 1280x720 like the RCA test (its compiled programs are cached), a 2.39 picture in a 16:9 frame.
    movie = write_y4m(tmp_path / 'letterbox.y4m', 1280, 720, bars=92)
    player = ViewPlayer(app, tmp_path)
    window, view = player.window, player.view
    try:
        window.open_path(movie)
        window.resize(960, 600)
        player.loaded(movie)
        window.backend.set('loop-file', 'inf')   # fresh frames through a first-use compile
        window.set_picture({'restorer': 'Restore · compressed video'})
        player.wait(lambda: len(player.passes('RCA')) == 11, 120)   # 5 luma, the luma guide copy, 5 chroma
        assert player.passes('PMP') or not window.deband_choice.preset
        dither_settled(player, window)
        shaders = player.query('glsl-shaders')
        player.press(K.Key_W)
        assert player.query('panscan') == 1.0
        player.press(K.Key_W)
        assert player.query('video-crop') == '1280x536+0+92' and player.query('panscan') == 0.0
        coded = player.query('video-params')                     # mpv keeps the uncropped size
        assert (coded['w'], coded['h'], coded['dw'], coded['dh']) == (1280, 720, 1280, 720)
        assert player.query('osd-dimensions')['mt'] > 0         # mpv letterboxes the 2.39 picture itself
        assert QImage(str(player.shot('video'))).size().height() == 536
        # The renderer crops: the hooks still run on the whole planes, nothing recompiles.
        player.wait(lambda: len(player.passes('RCA')) == 11)
        assert player.query('glsl-shaders') == shaders and not window.rca_failed and not window.deband_failed
        # The HDR display filter (a labelled format filter) and the crop are independent.
        window.set_display_setup(input_range='full')
        player.wait(lambda: any(f.get('label') == 'luxacris-display' for f in player.query('vf') or []))
        assert player.query('video-crop') == '1280x536+0+92'
        window.set_display_setup(input_range='auto')
        # Compare (B) turns the processing off, not the framing.
        player.press(K.Key_B)
        assert effects(player.query('glsl-shaders')) == []
        assert player.query('video-crop') == '1280x536+0+92'
        player.press(K.Key_B)
        player.wait(lambda: player.query('glsl-shaders') == shaders)
        # Per file: the next file starts at Fit (file-local options), a resume brings the crop back.
        player.wait(lambda: window.position > 0.2)
        window.open_path(media['ep01'])
        player.loaded(media['ep01'])
        assert player.query('video-crop') == '' and player.query('panscan') == 0.0
        window.open_path(movie)
        player.loaded(movie)
        assert player.query('video-crop') == '1280x536+0+92' and view.mode == 'crop-2.39'
        assert not player.errors, player.errors
    finally:
        player.close()


def test_auto_crop_finds_the_files_bars_and_the_next_video_starts_at_it(app, tmp_path, monkeypatch):  # noqa: F811
    """The helper mpv (crop_check) on real files: a 2.39:1 picture in a 16:9 frame is cropped to it, a full
    frame is not, and the first file played again has its crop from the first frame without a check. The clips
    are long enough for each place's frames to come after the place before's (crop_check.reached)."""
    from luxacris import crop_check
    monkeypatch.setattr(crop_check, 'ENABLED', True)
    frames = 320            # places 9 % of the file apart: more than crop_check.FRAMES (24) frames
    scope = write_y4m(tmp_path / 'scope.y4m', 640, 360, frames=frames, bars=46, level=128)
    full = write_y4m(tmp_path / 'full.y4m', 640, 360, frames=frames, level=128)
    player = ViewPlayer(app, tmp_path)
    window, view = player.window, player.view
    try:
        window.open_path(scope)
        player.loaded(scope)
        view.set_mode('auto')
        player.wait(lambda: view.auto_verdict is not None, 90)
        assert view.auto_verdict.failure == '' and len(view.auto_verdict.places) == len(crop_check.SAMPLES)
        player.wait(lambda: player.query('video-crop') == '640x268+0+46')
        assert view.view_text() == 'Auto crop · 2.39:1'
        player.wait(lambda: window.position > 0.2)
        window.open_path(full)
        player.loaded(full)
        assert view.mode == 'auto'
        player.wait(lambda: view.auto_verdict is not None, 90)
        assert view.view_text() == 'Auto crop · no black bars' and player.query('video-crop') == ''
        window.open_path(scope)
        player.loaded(scope)
        assert player.query('video-crop') == '640x268+0+46' and not view.crop_check.running
        assert view.auto_verdict is None and view.view_text() == 'Auto crop · 2.39:1'
        assert not player.errors, player.errors
    finally:
        player.close()


def test_auto_crop_crops_a_rotated_video_as_it_plays(app, tmp_path, monkeypatch):  # noqa: F811
    """A video whose file says to turn it a quarter (a phone's) is checked on the picture as the file codes it,
    the size playback's video-params name: its bars are found and cropped, as mpv crops before it turns."""
    from luxacris import crop_check
    monkeypatch.setattr(crop_check, 'ENABLED', True)
    from stream_server import ffmpeg as find_ffmpeg
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        pytest.skip('no FFmpeg to write the rotated clip: set LUXACRIS_FFMPEG (docs/dev/testing.md)')
    scope = write_y4m(tmp_path / 'scope.y4m', 640, 360, frames=320, bars=46, level=128)
    plain, rotated = tmp_path / 'plain.mp4', tmp_path / 'rotated.mp4'
    quiet = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y']
    for args in (['-i', str(scope), '-c:v', 'libx264', '-preset', 'ultrafast', '-qp', '0', '-g', '24',
                  str(plain)],
                 ['-display_rotation:v:0', '90', '-i', str(plain), '-c', 'copy', str(rotated)]):
        subprocess.run(quiet + args, check=True, capture_output=True, timeout=120,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    player = ViewPlayer(app, tmp_path)
    window, view = player.window, player.view
    try:
        window.open_path(rotated)
        player.loaded(rotated)
        player.wait(lambda: (window.video_params or {}).get('rotate') in (90, 270))     # the clip is turned
        view.set_mode('auto')
        player.wait(lambda: view.auto_verdict is not None, 90)
        assert view.auto_verdict.failure == '' and view.auto_verdict.size == (640, 360)
        player.wait(lambda: player.query('video-crop') == '640x268+0+46')
        assert not player.errors, player.errors
    finally:
        player.close()


def test_subtitle_size_and_position_move_pgs(app, tmp_path):  # noqa: F811
    """VERIFY (9.4 E): sub-scale and sub-pos apply to image subtitles; In black bars uses sub-pos for PGS only."""
    movie = write_y4m(tmp_path / 'dark.y4m', 640, 360, frames=96, level=40)
    pgs = write_sup(tmp_path / 'dark.sup', (640, 360), (220, 280, 200, 40))
    srt = tmp_path / 'dark.en.srt'
    srt.write_text('1\n00:00:00,000 --> 00:01:00,000\nHHHHHHHH\n', encoding='utf-8')
    player = ViewPlayer(app, tmp_path)
    window, view = player.window, player.view
    try:
        window.open_path(movie)
        player.loaded(movie)
        window.backend.set('pause', True)
        window.add_subtitle(str(pgs))
        player.wait(lambda: player.query('current-tracks/sub/codec') == 'hdmv_pgs_subtitle')
        assert white_box(player.shot('subtitles', 'scale100.png')) == (220, 280, 418, 318)
        for _ in range(10):
            player.press(K.Key_Equal)
        x0, y0, x1, y1 = white_box(player.shot('subtitles', 'scale200.png'))
        assert window.subtitle_style.scale == 2.0
        assert (x1 - x0, y1 - y0) == pytest.approx((398, 78), abs=4)   # about its centre
        assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx((319, 299), abs=3)
        window.set_subtitle_style(scale=1.0)
        for _ in range(10):
            player.press(K.Key_Up, M.ShiftModifier)
        assert player.query('sub-pos') == 80
        assert white_box(player.shot('subtitles', 'pos80.png'))[1] == pytest.approx(280 - 72, abs=2)  # 20 % of 360
        window.set_subtitle_style(position=100)
        window.set_subtitle_style(in_bars=True)
        player.wait(lambda: player.query('sub-pos') == 110)          # image subtitle: moved down
        assert player.query('sub-ass-force-margins') is True
        assert white_box(player.shot('subtitles', 'bars.png'))[1] == pytest.approx(280 + 36, abs=2)
        window.add_subtitle(str(srt))
        player.wait(lambda: player.query('current-tracks/sub/codec') == 'subrip')
        player.wait(lambda: player.query('sub-pos') == 100)          # text: margins, never cut off
        assert white_box(player.shot('subtitles', 'srt.png')) is not None
        assert not player.errors, player.errors
    finally:
        player.close()


def write_bars(path, width=320, height=180, frames=48):
    """Vertical bars 6 px wide (16 / 216): edges every effect changes."""
    row = bytes(16 + 200 * ((x // 6) % 2) for x in range(width))
    with Path(path).open('wb') as out:
        out.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(frames):
            out.write(b'FRAME\n' + row * height + bytes([128]) * (width * height // 2))
    return Path(path)


def middle_row(path):
    image = QImage(str(path))
    return [image.pixelColor(x, image.height() // 2).red() for x in range(image.width())]


def apart(first, second):
    """Pixels of the middle row more than 2 codes apart (8-bit): more than the temporal dither,
    whose noise frame differs between renders."""
    return sum(abs(a - b) > 2 for a, b in zip(middle_row(first), middle_row(second)))


def wait_saved(player, view):
    player.wait(lambda: not (view.shots or view.converting or view.queued or view.pair_wait), 30)
    assert not player.errors, player.errors


def test_screenshots_as_shown_and_the_original_processed_pair(app, tmp_path, tmp_path_factory):  # noqa: F811
    """Design 11.29: Ctrl+S is the window's picture with every effect (Sharpen here), at the
    window's size; Alt+S saves one frame processed and as Compare original shows it."""
    clip = write_bars(tmp_path / 'bars.y4m')
    player = ViewPlayer(app, tmp_path, shots=tmp_path_factory.mktemp('s'))
    window, view = player.window, player.view
    try:
        window.open_path(clip)
        player.loaded(clip)
        dither_settled(player, window)     # every shot then has the same Dither
        window.backend.set('pause', True)
        view.set_screenshot_options(format='png')
        window.set_picture({'sharpen': True, 'sharpener': 'High'})
        player.wait(lambda: 'sharpen' in window.active_shaders, 20)
        size = player.query('osd-dimensions')
        player.press(K.Key_S, M.ControlModifier)
        wait_saved(player, view)
        shown = view.last_shot
        assert QImage(str(shown)).size().toTuple() == (size['w'], size['h'])         # the window's picture
        assert png_chunks(shown)['IHDR'][8] == 8                                     # SDR: 8 bits
        player.press(K.Key_S, M.AltModifier)
        wait_saved(player, view)
        processed = view.last_shot
        original = processed.with_name(processed.name.replace(' processed.png', ' original.png'))
        assert processed.name.endswith(' processed.png') and original.exists()
        assert not window.compare.isChecked() and window.paused
        window.set_picture({'sharpen': False})
        player.wait(lambda: 'sharpen' not in window.active_shaders, 20)
        player.press(K.Key_S, M.ControlModifier | M.ShiftModifier)
        wait_saved(player, view)
        plain = view.last_shot
        # Same picture within the temporal dither's code (each render has its own noise frame).
        def state():        # read only when the assertion fails
            return (window.dither_method, window.dither_stepped, window.tier_steps, sorted(window.active_shaders),
                    [Path(s).name for s in player.query('glsl-shaders')], player.query('osd-dimensions'),
                    QImage(str(original)).size().toTuple(), QImage(str(plain)).size().toTuple())
        assert apart(original, plain) == 0, state()                # the original: no effect ran
        assert apart(processed, shown) == 0                        # Ctrl+S's: the effects (no subtitles here)
        assert apart(processed, plain) > 50                        # Sharpen ran on the processed one
        assert not player.errors, player.errors
    finally:
        player.close()


def test_shots_asked_back_to_back_are_each_saved(app, tmp_path, tmp_path_factory):  # noqa: F811
    """Design 11.29: shots and a pair asked faster than mpv saves them each get their own file, in their own
    format: JPEGs (the default) with and without subtitles, the pair's PNGs; none fails (mpv reads a shot's
    options when its thread gets to it: one at a time)."""
    clip = write_bars(tmp_path / 'bars.y4m')
    shots = tmp_path_factory.mktemp('s')
    player = ViewPlayer(app, tmp_path, shots=shots)
    window, view = player.window, player.view
    try:
        window.open_path(clip)
        player.loaded(clip)
        window.backend.set('pause', True)
        dither_settled(player, window)
        for _ in range(3):
            player.press(K.Key_S, M.ControlModifier)
        player.press(K.Key_S, M.AltModifier)
        player.press(K.Key_S, M.ControlModifier | M.ShiftModifier)
        player.press(K.Key_S, M.ControlModifier)
        wait_saved(player, view)
        files = sorted(shots.iterdir())
        jpegs = [f for f in files if f.suffix == '.jpg']
        pngs = [f for f in files if f.suffix == '.png']
        assert len(jpegs) == 5 and len(pngs) == 2 and len(files) == 7, [f.name for f in files]
        assert all(f.read_bytes()[:3] == b'\xff\xd8\xff' for f in jpegs)
        assert all(f.read_bytes()[:8] == b'\x89PNG\r\n\x1a\n' for f in pngs)
        assert sorted(f.name.rsplit(' ', 1)[1] for f in pngs) == ['original.png', 'processed.png']
        assert not window.compare.isChecked() and window.paused
    finally:
        player.close()


def test_screenshots_sdr_and_hdr(app, tmp_path, tmp_path_factory, media):  # noqa: F811
    """VERIFY (9.4 E, design 11.29): on an SDR output HDR video is saved as shown (tone-mapped);
    HDR PNG keeps the video's PQ at its own size (16-bit, cICP); on an HDR output (the HDR10
    output format forced; Windows HDR is off here) HDR video is saved as its PQ signal at the
    window's size, or as an SDR copy whose levels are the SDR output's, and SDR video always as
    SDR with the SDR output's mid-grey."""
    hdr = write_pq_clip(tmp_path)
    grey = write_y4m(tmp_path / 'grey.y4m', 320, 180, level=126, frames=48)

    def shot(keys):
        view.last_shot = None
        player.press(K.Key_S, keys)
        player.wait(lambda: view.last_shot is not None)
        return view.last_shot

    def centre(path, fraction=0.5):
        image = QImage(str(path))
        return image.pixelColor(int(image.width() * fraction), image.height() // 2).red()
    shots = tmp_path_factory.mktemp('s')
    player = ViewPlayer(app, tmp_path, shots=shots)
    window, view = player.window, player.view
    try:
        window.open_path(media['ep01'])
        player.loaded(media['ep01'])
        window.backend.set('pause', True)
        player.press(K.Key_S, M.ControlModifier)
        player.wait(lambda: view.last_shot is not None)
        assert view.last_shot.parent == shots and view.last_shot.name.startswith('ep01 0-00-')
        assert view.last_shot.suffix == '.jpg'
        window.set_display_setup(mode='sdr')
        window.open_path(grey)
        player.loaded(grey)
        window.backend.set('pause', True)
        sdr_grey = centre(shot(M.ControlModifier))

        window.open_path(hdr)
        player.loaded(hdr)
        player.wait(lambda: (window.video_params or {}).get('gamma') == 'pq')
        # Spline, the curve the levels below were measured with, chosen for this video (a choice made while a
        # video plays is that video's: local_film): Auto picks BT.2390 for a PQ video, which keeps mid-tones near
        # their code values, too near to tell a tone-mapped copy from an unmapped one
        window.set_display_setup(tone_curve='spline')
        window.backend.set('pause', True)
        view.last_shot = None
        player.press(K.Key_S, M.ControlModifier | M.ShiftModifier)
        player.wait(lambda: view.last_shot is not None)
        image = QImage(str(view.last_shot))
        assert view.last_shot.suffix == '.jpg'
        y = image.height() // 2
        black, middle, peak = (image.pixelColor(int(image.width() * f), y).red() for f in (1 / 6, 0.5, 5 / 6))
        # Tone-mapped like the SDR window shows it: PQ 50 % (~90 nits) is not left at its code value (~130).
        assert black < 8 and peak > 245 and 40 < middle < 110, (black, middle, peak)
        sdr_middle = middle
        view.set_screenshot_options(hdr='png')
        view.last_shot = None
        player.press(K.Key_S, M.ControlModifier)
        player.wait(lambda: view.last_shot is not None)
        chunks = png_chunks(view.last_shot)
        assert view.last_shot.suffix == '.png' and chunks['IHDR'][8] == 16          # 16-bit
        assert tuple(chunks['cICP']) == (9, 16, 0, 1)                               # BT.2020, PQ, RGB, full
        assert QImage(str(view.last_shot)).size().toTuple() == (320, 180)           # the video's size
        middle = QImage(str(view.last_shot)).pixelColor(160, 90).red()
        assert 120 < middle < 140                                                   # the PQ code value itself
        # An HDR output format: the PQ signal at the window's size, whatever the format chosen.
        view.set_screenshot_options(hdr='sdr', format='jpg')
        window.set_display_setup(mode='hdr10')
        view.last_shot = None
        player.press(K.Key_S, M.ControlModifier)
        player.wait(lambda: view.last_shot is not None)
        chunks = png_chunks(view.last_shot)
        size = player.query('osd-dimensions')
        assert view.last_shot.suffix == '.png' and chunks['IHDR'][8] == 16 and tuple(chunks['cICP']) == (9, 16, 0, 1)
        assert QImage(str(view.last_shot)).size().toTuple() == (size['w'], size['h'])
        assert ('show-text', f'Screenshot saved · {view.last_shot.name} · HDR (PQ)', 3000) in player.sent
        # SDR copy: the picture tone-mapped to sRGB at the video's size, its levels the SDR output's.
        view.set_screenshot_options(hdr_output='sdr')
        copy = shot(M.ControlModifier)
        assert copy.suffix == '.jpg' and QImage(str(copy)).size().toTuple() == (320, 180)
        black, middle, peak = (centre(copy, f) for f in (1 / 6, 0.5, 5 / 6))
        assert black < 8 and peak > 245 and abs(middle - sdr_middle) <= 3, (black, middle, peak, sdr_middle)
        assert ('show-text', f'Screenshot saved · {copy.name} · SDR copy', 3000) in player.sent
        view.set_screenshot_options(hdr_output='png')
        # SDR video on the HDR output: SDR, in the format chosen, with the SDR output's mid-grey
        # (a `scaled` render there is the HDR signal: 172 for 128, measured).
        window.open_path(grey)
        player.loaded(grey)
        window.backend.set('pause', True)
        copy = shot(M.ControlModifier)
        assert copy.suffix == '.jpg' and abs(centre(copy) - sdr_grey) <= 3, (centre(copy), sdr_grey)
        assert not player.errors, player.errors
        assert not list(Path(tmp_path).glob('*.jpg'))                               # only into the folder
    finally:
        player.close()


def test_as_shown_is_the_windows_own_picture(app, tmp_path, tmp_path_factory):  # noqa: F811
    """Design 11.29: on an SDR output a PNG from Ctrl+S is what the window shows (its own picture, read with
    PrintWindow) along a ramp, within the temporal dither's code: SDR video, and HDR video tone-mapped to
    mpv's own SDR target (gamma 2.2 on a Windows SDR desktop), which the file says (cICP); the target
    options are back at 'auto' after the shot. A JPEG of HDR video is that picture too, within its compression:
    mpv renders it as a PNG in the temp folder and the player makes the JPEG from it (mpv's writer converts a
    picture in another transfer to BT.1886), the PNG then removed; a JPEG asked right behind a pair waits for it,
    then is taken with its own target."""
    clips = {'sdr': write_y4m(tmp_path / 'ramp.y4m', 320, 180, frames=48), 'pq': write_pq_clip(tmp_path, ramp=True)}
    player = ViewPlayer(app, tmp_path, shots=tmp_path_factory.mktemp('s'))
    window, view = player.window, player.view
    try:
        view.set_screenshot_options(format='png')
        for name, clip in clips.items():
            window.open_path(clip)
            player.loaded(clip)
            window.backend.set('pause', True)
            player.wait(lambda: view.hdr_video() == (name == 'pq'))
            dither_settled(player, window)
            if view.shot_plan()[4] != 'shown':                      # an HDR output (a Windows HDR desktop)
                pytest.skip(f'needs an SDR output; mpv\'s target is {player.query("video-target-params")}')
            target = player.query('video-target-params')
            player.press(K.Key_S, M.ControlModifier)
            wait_saved(player, view)
            shot = QImage(str(view.last_shot))
            screen = print_window(int(window.video.winId()))
            assert shot.size() == screen.size()                     # the window's size, in device pixels
            y = shot.height() // 2
            far = [x for x in range(shot.width())
                   if abs(shot.pixelColor(x, y).green() - screen.pixelColor(x, y).green()) > 2]
            assert not far, (name, target, len(far), far[:8])
            player.wait(lambda: (player.query('target-trc'), player.query('target-prim')) == ('auto', 'auto'))
        assert target['gamma'] == 'gamma2.2' and tuple(png_chunks(view.last_shot)['cICP']) == (1, 4, 0, 1)
        png = QImage(str(view.last_shot))
        temp = Path(tempfile.gettempdir())

        def jpeg_as_shown(name, path):
            """The JPEG's middle row against the screen's and the PNG's: (most apart, mean) of each."""
            jpeg, screen = QImage(str(path)), print_window(int(window.video.winId()))
            assert path.suffix == '.jpg' and jpeg.size() == screen.size(), (path, jpeg.size())
            assert b'ICC_PROFILE' not in path.read_bytes()
            assert not list((temp / 'luxacris-shots').glob(f'{os.getpid()}-*.png'))      # the PNG removed
            y = jpeg.height() // 2
            found = []
            for other in (screen, png):
                apart = [abs(jpeg.pixelColor(x, y).green() - other.pixelColor(x, y).green())
                         for x in range(jpeg.width())]
                found.append((max(apart), round(sum(apart) / len(apart), 3)))
            print(f'{name}: JPEG against the screen {found[0]}, against the PNG {found[1]}')
            for most, mean in found:
                assert most <= 4 and mean < 1, (name, found)
            return y
        view.set_screenshot_options(format='jpg')
        player.press(K.Key_S, M.ControlModifier)
        wait_saved(player, view)
        y = jpeg_as_shown('the JPEG', view.last_shot)
        player.wait(lambda: (player.query('target-trc'), player.query('target-prim')) == ('auto', 'auto'))
        # mpv's own JPEG (its writer's conversion) is not the screen's picture.
        jpeg, own = QImage(str(view.last_shot)), QImage(str(player.shot('scaled', 'own.jpg')))
        apart = [abs(jpeg.pixelColor(x, y).green() - own.pixelColor(x, y).green()) for x in range(jpeg.width())]
        print(f'mpv\'s own JPEG: {sum(a > 4 for a in apart)} of {len(apart)} more than 4 codes apart, most {max(apart)}')
        assert max(apart) > 4, max(apart)
        # A JPEG asked right behind a pair waits for it (one shot at a time), then is the same picture.
        player.press(K.Key_S, M.AltModifier)
        assert view.screenshot() is None and view.queued, 'the JPEG was asked while the pair was out'
        wait_saved(player, view)
        assert view.last_shot.suffix == '.jpg'
        jpeg_as_shown('the JPEG behind a pair', view.last_shot)
        assert not player.errors, player.errors
    finally:
        player.close()


SRT = '1\n00:00:00,000 --> 00:00:09,000\nIIIIIIIIIIII\n'
ASS = ('[Script Info]\nScriptType: v4.00+\nPlayResX: 320\nPlayResY: 180\n\n[V4+ Styles]\n'
       'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, '
       'Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, '
       'MarginR, MarginV, Encoding\n'
       'Style: Default,Arial,40,&H000000FF,&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1\n\n'
       '[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
       'Dialogue: 0,0:00:00.00,0:00:09.00,Default,,0,0,0,,IIIIIIIIIIII\n')


def colours(path):
    """Counts of yellow, red and white pixels (every 2nd), the subtitles' colours."""
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB32)
    found = {'yellow': 0, 'red': 0, 'white': 0}
    for y in range(0, image.height(), 2):
        for x in range(0, image.width(), 2):
            c = image.pixelColor(x, y)
            r, g, b = c.red(), c.green(), c.blue()
            if r > 200 and g > 190 and b < 90:
                found['yellow'] += 1
            elif r > 200 and g < 70 and b < 70:
                found['red'] += 1
            elif min(r, g, b) > 225:
                found['white'] += 1
    return found


def test_subtitle_text_style_and_the_ass_override(app, tmp_path):  # noqa: F811
    """Text style: a text subtitle takes the colour; a styled (ASS) one keeps its own red
    until Apply to styled subtitles (ASS) forces it (design 11.29)."""
    clip = write_y4m(tmp_path / 'dark.y4m', 320, 180, level=40)
    (tmp_path / 'dark.srt').write_text(SRT, encoding='utf-8')
    styled = tmp_path / 'styled.ass'
    styled.write_text(ASS, encoding='utf-8')
    player = ViewPlayer(app, tmp_path)
    window, view = player.window, player.view

    def shot(name):
        return player.shot('window', name)     # the window's size: the text large enough to count
    try:
        window.open_path(clip)
        player.loaded(clip)
        window.backend.set('pause', True)
        player.wait(lambda: any(t.get('type') == 'sub' for t in window.media_tracks), 15)
        text = next(t for t in window.media_tracks if t.get('type') == 'sub')
        window.backend.set('sid', text['id'])
        player.wait(lambda: player.query('sid') == text['id'])
        white = colours(shot('white.png'))
        assert white['white'] > 20 and white['yellow'] == 0, white
        view.set_text_style(colour='yellow', osd=False)
        player.wait(lambda: player.query('sub-color') is not None)
        yellow = colours(shot('yellow.png'))
        assert yellow['yellow'] > 20 and yellow['white'] < white['white'] / 4, yellow
        window.add_subtitle(str(styled))
        player.wait(lambda: any(t.get('external') and t.get('codec') == 'ass' for t in window.media_tracks), 15)
        track = next(t for t in window.media_tracks if t.get('external') and t.get('codec') == 'ass')
        window.backend.set('sid', track['id'])
        player.wait(lambda: player.query('sid') == track['id'])
        kept = colours(shot('ass-kept.png'))
        assert kept['red'] > 20 and kept['yellow'] == 0, kept                      # its own style
        view.set_text_style(ass=True, osd=False)
        player.wait(lambda: player.query('sub-ass-override') == 'force')
        forced = colours(shot('ass-forced.png'))
        assert forced['yellow'] > 20 and forced['red'] == 0, forced
        assert not player.errors, player.errors
    finally:
        player.close()


def test_ab_loop_and_second_subtitles(app, tmp_path, media):  # noqa: F811
    player = ViewPlayer(app, tmp_path)
    window, view = player.window, player.view
    try:
        window.open_path(media['movie'])
        player.loaded(media['movie'])
        window.backend.command('seek', 2, 'absolute+exact')
        player.wait(lambda: abs(window.position - 2) < 0.2)
        player.press(K.Key_L, M.ShiftModifier)
        window.backend.command('seek', 3.5, 'absolute+exact')
        player.wait(lambda: abs(window.position - 3.5) < 0.2)
        player.press(K.Key_L, M.ShiftModifier)
        assert player.query('ab-loop-a') == pytest.approx(2, abs=0.2)
        assert player.query('ab-loop-b') == pytest.approx(3.5, abs=0.2)
        assert window.seek.ranges and window.seek.ranges[-1][0] == pytest.approx(0.2, abs=0.02)
        window.backend.set('pause', False)
        player.wait(lambda: window.position > 3.3)
        player.wait(lambda: window.position < 2.6)                  # looped back to A
        player.press(K.Key_L, M.ShiftModifier)
        assert player.query('ab-loop-a') == 'no' and not window.seek.ranges

        primary = player.query('sid')
        player.press(K.Key_S, M.ShiftModifier)
        secondary = player.query('secondary-sid')
        subs = [t for t in window.media_tracks if t['type'] == 'sub']
        assert secondary not in (False, primary) and secondary == view.secondary
        assert next(t for t in subs if t['id'] == secondary).get('codec') in ('subrip', 'ass')
        # Choosing the second track as the main one swaps them (mpv refuses one track twice).
        window.select_subtitle(secondary)
        player.wait(lambda: player.query('sid') == secondary)
        assert player.query('secondary-sid') == (primary if primary is not False else False)
        assert not player.errors, player.errors
    finally:
        player.close()


def test_a_alone_lets_the_file_end(app, tmp_path, media):  # noqa: F811
    """Only A set: nothing reaches mpv (an unset B means the end of the file), so EOF still starts Up next."""
    player = ViewPlayer(app, tmp_path)
    window, view = player.window, player.view
    try:
        window.open_path(media['ep01'])
        player.loaded(media['ep01'])
        player.wait(lambda: window.position > 0.5)
        player.press(K.Key_L, M.ShiftModifier)
        assert view.loop_a is not None and player.query('ab-loop-a') == 'no'
        player.wait(lambda: window.up_next_target is not None, 20)
        assert window.up_next_target == media['ep02']
        window._cancel_up_next(quiet=True)
        assert not player.errors, player.errors
    finally:
        player.close()


def test_the_time_a_4k_jpeg_as_shown_takes_after_mpvs_png(app, tmp_path):  # noqa: F811
    """to_jpeg, on its own thread after mpv wrote the PNG (design 11.29): a 4K picture, smooth (a gradient) and
    the worst case (noise), five times each."""
    smooth = QImage(3840, 2160, QImage.Format.Format_RGB32)
    painter = QPainter(smooth)
    gradient = QLinearGradient(0, 0, 3840, 2160)
    gradient.setColorAt(0, QColor(10, 40, 90))
    gradient.setColorAt(1, QColor(240, 200, 120))
    painter.fillRect(smooth.rect(), gradient)
    painter.end()
    noise = QImage(os.urandom(3840 * 2160 * 4), 3840, 2160, 3840 * 4, QImage.Format.Format_RGB32).copy()
    for name, image in (('smooth', smooth), ('noise', noise)):
        png = tmp_path / f'{name}.png'
        assert image.save(str(png))
        took = []
        for n in range(5):
            start = time.perf_counter()
            assert to_jpeg(png, tmp_path / f'{name}-{n}.jpg') is None
            took.append(time.perf_counter() - start)
        print(f'\n4K JPEG from the PNG, {name}: {min(took):.3f}-{max(took):.3f} s')
        assert min(took) < 2
