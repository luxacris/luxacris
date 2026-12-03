# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Write the preparation screen's calibration clips (luxacris/calibration, design 11.22).

Fit to this GPU measures a chain as it plays (design 11.20); the screen plays these clips in the
player's own mpv, beneath it, so the first measurements are stored before the first film. Each
clip stands for a common kind of film: what Fit to this GPU's key reads from it is its size, pixel
format, transfer and frame rate, and Auto Restore's preset follows its bitrate (rca/auto.py), so
each is encoded at a constant rate where Auto restores (a web release's), with noise that keeps the
encoder at that rate. Three seconds each; the player loops them.

They are synthetic: ffmpeg's testsrc2 test pattern with noise, nothing else (no third-party
footage). The HDR10 clip's picture stays at moderate PQ levels, its brightest parts near SDR's
reference white (about 203 nits, PQ code 0.58), never near PQ's 10,000-nit top: it plays beneath
the screen, but a clip shown by mistake should not flash at full HDR brightness.

  python scripts/make_calibration.py [--ffmpeg PATH]
"""
from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'luxacris' / 'calibration'
SECONDS = 3
PQ_WHITE = 0.58         # the HDR10 clip's brightest code value: about 203 nits (SDR reference white in PQ)
MAX_CLL, MAX_FALL = 203, 100    # its content light levels, in nits (the pattern's peak; its average is below)
RATE = '24000/1001'
CLIPS = {
    # 1080p H.264 8-bit SDR at 3 Mb/s: Auto Restore's detail-preserving preset (rca/auto.py)
    'sdr-1080p.mkv': [
        '-f', 'lavfi', '-i', f'testsrc2=s=1920x1080:r={RATE},noise=alls=10:allf=t+u,format=yuv420p,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv',
        '-c:v', 'libx264', '-profile:v', 'high', '-preset', 'medium', '-g', '24', '-bf', '3',
        '-b:v', '3M', '-minrate', '3M', '-maxrate', '3M', '-bufsize', '1500k', '-x264-params', 'nal-hrd=cbr',
        '-threads', '1',     # x264 writes its options into the stream: one thread, so they name no machine's CPUs
        '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709', '-color_range', 'tv'],
    # 4K HEVC Main 10 HDR10 at 6 Mb/s: Auto Restore's detail-preserving preset (rca/auto.py). The
    # pattern's full scale is brought down to PQ code 0.58 (about 203 nits) before it is coded as PQ
    'hdr10-2160p.mkv': [
        '-f', 'lavfi', '-i', (f'testsrc2=s=3840x2160:r={RATE},colorlevels=romax={PQ_WHITE}:gomax={PQ_WHITE}:bomax={PQ_WHITE},'
                              'noise=alls=10:allf=t+u,scale=out_color_matrix=bt2020:out_range=tv,format=yuv420p10le,'
                              'setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc:range=tv'),
        '-c:v', 'libx265', '-preset', 'fast', '-b:v', '6M',
        '-x265-params', ('keyint=24:min-keyint=24:vbv-maxrate=6000:vbv-bufsize=3000:strict-cbr=1:hrd=1:'
                         'colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:range=limited:'
                         'chromaloc=2:hdr10=1:hdr10-opt=1:repeat-headers=1:'
                         'master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,50):'
                         f'max-cll={MAX_CLL},{MAX_FALL}:log-level=error:'
                         # no options SEI (it names the CPU's features), one thread pool: the same stream on any machine
                         'info=0:pools=1:frame-threads=1'),
        '-color_primaries', 'bt2020', '-color_trc', 'smpte2084', '-colorspace', 'bt2020nc', '-color_range', 'tv'],
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ffmpeg', default=os.environ.get('LUXACRIS_FFMPEG') or
                    str(ROOT / '.tools' / 'ffmpeg' / 'bin' / 'ffmpeg.exe'))
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    for name, args in CLIPS.items():
        path = OUT / name
        subprocess.run([a.ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', *args[:4], '-t', str(SECONDS),
                        *args[4:], '-an', '-map_metadata', '-1', '-fflags', '+bitexact', str(path)], check=True)
        size = path.stat().st_size
        print(f'{name}: {size / 1e6:.2f} MB, {size * 8 / SECONDS / 1e6:.2f} Mb/s')


if __name__ == '__main__':
    main()
