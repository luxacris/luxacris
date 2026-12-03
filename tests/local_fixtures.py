# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Small generated media for the local player's integration tests.

Everything is written by Python (y4m video, wav audio, subtitles, an mpv EDL);
AC3/E-AC3 are encoded by the bundled mpv, headless and without a console
window, so no test data is checked in.
"""
import math
import os
from pathlib import Path
import struct
import subprocess

from luxacris.config import executable

RATE = 48000
FPS = 24
WIDTH, HEIGHT = 320, 180


def write_y4m(path, seconds=10, fps=FPS, width=WIDTH, height=HEIGHT):
    """A horizontal gradient with a moving bar, so neighbouring frames differ."""
    path = Path(path)
    chroma = bytes([128]) * (width * height // 2)
    gradient = [16 + (x * 219) // max(1, width - 1) for x in range(width)]
    with path.open('wb') as output:
        output.write(f'YUV4MPEG2 W{width} H{height} F{fps}:1 Ip A1:1 C420jpeg\n'.encode())
        for frame in range(int(seconds * fps)):
            bar = (frame * 4) % width
            row = bytes(235 if bar <= x < bar + 6 else value for x, value in enumerate(gradient))
            output.write(b'FRAME\n' + row * height + chroma)
    return path


def write_wav(path, seconds=10, channels=2, rate=RATE, frequency=440.0):
    """16-bit PCM; more than two channels use WAVE_FORMAT_EXTENSIBLE with a
    standard mask (5.1 / 7.1) so decoders see a real surround layout."""
    path = Path(path)
    frames = int(seconds * rate)
    masks = {1: 0x4, 2: 0x3, 6: 0x3F, 8: 0x63F}
    samples = bytearray()
    for n in range(frames):
        value = int(8000 * math.sin(2 * math.pi * frequency * n / rate))
        samples += struct.pack('<h', value) * channels
    block = channels * 2
    if channels <= 2:
        fmt = struct.pack('<HHIIHH', 1, channels, rate, rate * block, block, 16)
    else:
        guid = bytes.fromhex('0100000000001000800000aa00389b71')  # KSDATAFORMAT_SUBTYPE_PCM
        fmt = struct.pack('<HHIIHHHHI', 0xFFFE, channels, rate, rate * block, block, 16,
                          22, 16, masks.get(channels, 0)) + guid
    with path.open('wb') as output:
        output.write(b'RIFF' + struct.pack('<I', 4 + 8 + len(fmt) + 8 + len(samples)) + b'WAVE')
        output.write(b'fmt ' + struct.pack('<I', len(fmt)) + fmt)
        output.write(b'data' + struct.pack('<I', len(samples)) + samples)
    return path


def mpv_encode(source, destination, codec, channels='5.1', timeout=120):
    """Encode audio with the bundled mpv (no config, no window, no console)."""
    mpv = executable('mpv')
    if not mpv:
        raise RuntimeError('mpv is not installed (run setup.ps1)')
    destination = Path(destination)
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    result = subprocess.run([mpv, '--no-config', '--msg-level=all=error', '--no-video',
                             str(source), f'--audio-channels={channels}', f'--o={destination}', f'--of={codec}', f'--oac={codec}'],
                            capture_output=True, text=True, timeout=timeout, creationflags=flags,
                            stdin=subprocess.DEVNULL)
    if result.returncode != 0 or not destination.is_file() or destination.stat().st_size == 0:
        raise RuntimeError(f'mpv could not encode {destination.name}: {result.stderr or result.stdout}')
    return destination


EDL = """# mpv EDL v0
video.y4m,0,5,title=Opening
video.y4m,5,5,title=Ending
!new_stream
!no_chapters
!track_meta,lang=eng,title=Stereo
stereo.wav
!new_stream
!no_chapters
!track_meta,lang=jpn,title=Surround
tone.ac3
"""


def make_library(folder, seconds=10):
    """Write every fixture into ``folder``; returns a dict of paths.

    movie.edl: two chapters (Opening/Ending), English stereo PCM (aid 1) and
    Japanese AC3 5.1 (aid 2); movie.en.srt and movie.ja.forced.ass load by sub-auto.
    episodes/ep01.y4m, ep02.y4m: an episode folder for next/previous.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    paths = {'video': write_y4m(folder / 'video.y4m', seconds),
             'stereo': write_wav(folder / 'stereo.wav', seconds, 2),
             'surround': write_wav(folder / 'surround.wav', seconds, 6, frequency=330.0)}
    paths['ac3'] = mpv_encode(paths['surround'], folder / 'tone.ac3', 'ac3')
    paths['eac3'] = mpv_encode(paths['surround'], folder / 'tone51.eac3', 'eac3')
    paths['movie'] = folder / 'movie.edl'
    paths['movie'].write_bytes(EDL.encode('utf-8'))  # mpv needs the exact LF header
    paths['srt'] = folder / 'movie.en.srt'
    paths['srt'].write_text('1\n00:00:00,000 --> 00:00:09,000\nEnglish subtitle\n', encoding='utf-8')
    paths['ass'] = folder / 'movie.ja.forced.ass'
    paths['ass'].write_text(
        '[Script Info]\nScriptType: v4.00+\n\n[V4+ Styles]\n'
        'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, '
        'Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, '
        'Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n'
        'Style: Default,Arial,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,'
        '2,10,10,10,1\n\n[Events]\n'
        'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
        'Dialogue: 0,0:00:00.00,0:00:09.00,Default,,0,0,0,,Forced subtitle\n', encoding='utf-8')
    episodes = folder / 'episodes'
    episodes.mkdir(exist_ok=True)
    paths['ep01'] = write_y4m(episodes / 'ep01.y4m', 3)
    paths['ep02'] = write_y4m(episodes / 'ep02.y4m', 3)
    return paths


if __name__ == '__main__':  # python tests/local_fixtures.py <folder>
    import sys
    print(make_library(sys.argv[1] if len(sys.argv) > 1 else os.path.join('.cache', 'local-fixtures')))
