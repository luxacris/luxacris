# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""Write the Lux Acris Restore shader for one video format, for use in any mpv/libplacebo player.

    python -m luxacris.rca 3840 2160 --bits 10 --hdr --preset detail -o luxacris-restore.glsl

The hooks run on planes of that size and of up to 63 pixels more each way (the padded planes
some hardware decoders hand over), where they process the top-left of that size: load the file
only while a video of that size plays (4:2:0; --luma-only for 4:2:2).
"""
import argparse
from pathlib import Path

from .shader import PRESETS, generate


def main(argv=None):
    ap = argparse.ArgumentParser(prog='python -m luxacris.rca', description=__doc__.split('\n')[0])
    ap.add_argument('width', type=int)
    ap.add_argument('height', type=int)
    ap.add_argument('--bits', type=int, choices=(8, 10, 12), default=8)
    ap.add_argument('--hdr', action='store_true', help='PQ or HLG transfer (lower strength)')
    ap.add_argument('--preset', choices=tuple(PRESETS), default='detail')
    ap.add_argument('--luma-only', action='store_true', help='4:2:2 video: restore luma only')
    ap.add_argument('-o', '--output', type=Path, required=True)
    a = ap.parse_args(argv)
    text = generate(a.width, a.height, a.bits, sub=(2, 1) if a.luma_only else (2, 2), preset=a.preset, hdr=a.hdr)
    a.output.write_text(text, encoding='utf-8', newline='\n')
    print(a.output)


if __name__ == '__main__':
    main()
