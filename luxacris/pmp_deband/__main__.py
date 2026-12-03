# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Write Lux Acris Deband shaders for mpv, mpv-based and other libplacebo players.

  python -m luxacris.pmp_deband 3840 2160 --bits 10 --preset compressed -o luxacris-deband.glsl
  python -m luxacris.pmp_deband --bundle --bits 10 -o luxacris-deband-10bit.glsl     (common sizes)
  python -m luxacris.pmp_deband --release DIR       (every depth x preset bundle + mpv.conf)

A single-size shader is for one video of that size: it acts on frames of that size
and of up to 63 pixels more each way (the padded frames some hardware decoders
hand over), where it processes the top-left WIDTH x HEIGHT and leaves the rest
as it is. Load it only while that video plays. It carries that size as two
parameters (pmp_w, pmp_h: no setting), so the player's libplacebo must read
//!PARAM blocks of TYPE DYNAMIC; a bundle has no parameter. A bundle acts on exactly the
sizes in its Made-For line and on no other. Bit depth cannot be detected inside
a shader, so select the file per depth (the release's mpv.conf does that with
profiles). mpv's own deband stays as it is set: turn it off where a file acts.
"""
import argparse
from pathlib import Path

from .. import atomic_file
from .shader import BUNDLE_SIZES, PRESETS, bundle, generate

CHROMA = {'420': (2, 2), '422': (2, 1)}
MIN_SIZE, MAX_SIZE = 16, 16384      # WIDTH and HEIGHT a single-size shader is made for
MPV_CONF = '''# Lux Acris Deband for mpv. Copy the luxacris-deband-*.glsl files into mpv's
# shaders directory (~~/shaders/) and append these profiles to mpv.conf.
# They use the "quality" preset (clean / high-bitrate sources); for streaming
# and low-bitrate video replace -quality.glsl with -compressed.glsl.
# 4:2:0 video only. A file acts on exactly the sizes in its Made-For line (its
# first lines), at the size the decoder hands the frames over, and on no other.
# mpv's own deband stays as you set it (mpv's default is off): with it on, both
# run on those sizes.
{profiles}'''
PROFILE = '''
[luxacris-deband-{bits}bit]
profile-cond=p["video-params/pixelformat"] and ({cond})
profile-restore=copy
glsl-shaders-append=~~/shaders/luxacris-deband-{bits}bit-quality.glsl
'''
_FMT, _HW = 'p["video-params/pixelformat"]', 'p["video-params/hw-pixelformat"]'
CONDITIONS = {
    8: f'{_FMT}:match("^yuvj?420p$") or {_FMT} == "nv12" or {_HW} == "nv12"',
    10: f'{_FMT}:match("^yuv420p10") or {_FMT} == "p010" or {_HW} == "p010"',
    12: f'{_FMT}:match("^yuv420p12") or {_FMT} == "p012" or {_HW} == "p012"',
}


def _write(path, text):
    """Write `text` to `path` whole, through a temporary file beside it: an interrupted run leaves no
    partial file under the final name."""
    atomic_file.write_text(path, text, newline='\n')


def _size(text):
    """argparse type of WIDTH and HEIGHT: a whole number of pixels, MIN_SIZE to MAX_SIZE."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f'{text!r} is not a whole number') from None
    if not MIN_SIZE <= value <= MAX_SIZE:
        raise argparse.ArgumentTypeError(f'{value} is not a size from {MIN_SIZE} to {MAX_SIZE}')
    return value


def release(directory):
    directory.mkdir(parents=True, exist_ok=True)
    for bits in (8, 10, 12):
        for preset in PRESETS:
            path = directory / f'luxacris-deband-{bits}bit-{preset}.glsl'
            _write(path, bundle(BUNDLE_SIZES, bits, preset=preset))
            print(path)
    conf = MPV_CONF.format(profiles=''.join(PROFILE.format(bits=b, cond=CONDITIONS[b]) for b in (8, 10, 12)))
    _write(directory / 'mpv-luxacris-deband.conf', conf)
    print(directory / 'mpv-luxacris-deband.conf')


def main(argv=None):
    ap = argparse.ArgumentParser(prog='python -m luxacris.pmp_deband', description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('width', type=_size, nargs='?')
    ap.add_argument('height', type=_size, nargs='?')
    ap.add_argument('--bits', type=int, default=8, choices=(8, 10, 12))
    ap.add_argument('--chroma', default='420', choices=sorted(CHROMA))
    ap.add_argument('--preset', default='quality', choices=sorted(PRESETS))
    ap.add_argument('--bundle', action='store_true', help='cover the common sizes instead of one size')
    ap.add_argument('--release', type=Path, metavar='DIR', help='write every bundle and an mpv.conf snippet')
    ap.add_argument('-o', '--output', type=Path)
    a = ap.parse_args(argv)
    if a.release:
        release(a.release)
        return
    if a.bundle:
        text = bundle(BUNDLE_SIZES, a.bits, CHROMA[a.chroma], a.preset)
    elif a.width and a.height:
        text = generate(a.width, a.height, a.bits, CHROMA[a.chroma], a.preset)
    else:
        ap.error('give WIDTH HEIGHT, --bundle or --release')
    if not a.output:
        ap.error('-o/--output is required')
    _write(a.output, text)
    print(a.output)


if __name__ == '__main__':
    main()
