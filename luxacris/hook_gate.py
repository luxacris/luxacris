# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""The //!WHEN gate of our plane hooks (Restore, Double, and the plugins that import it).

mpv hands the plane hooks (LUMA, CHROMA) their textures at the decoder's
surface size. With software decoding and d3d11va(-copy) that is the picture
size. Vulkan Video (hwdec=vulkan) maps the decoder's image directly, at the
coded size: H.264 codes whole 16x16 macroblocks, so a 1920x1080 frame arrives as
1920x1088 in LUMA (960x544 in CHROMA). The rows below the picture are the
encoder's padding, which libplacebo crops away when it merges the planes
(NATIVE and MAIN are 1920x1080 again; measured with mpv 0.41 / libplacebo
7.372 on an RX 9070 XT; HEVC 1080p and 2160p frames arrive unpadded).

So a plane hook made for a w x h picture runs on any texture from w x h up to
PAD pixels larger in each direction (`plane_gate`), and processes only the
picture: reads are clamped to it, and the padding is copied through unchanged
(the scalers may sample a row of it at the picture's edge, as on Direct3D 11
they repeat the edge). One shader file serves one video, so the tolerance never
lets a hook run on another video's frames except for the few frames of a file
change, where it still only touches the w x h corner.
"""
from .shader_write import APACHE, COPYRIGHT, licence_line

# The header comment of the Apache-2.0 generators' shaders: Restore and Double. dither.py and
# sharpen.py build the same lines (they import only shader_write).
SHADER_LICENCE = (licence_line(APACHE), f'// {COPYRIGHT}')

PAD = 64        # macroblock (16), interlaced H.264 (32) and decoder alignment, with room


def plane_gate(w, h):
    """//!WHEN for a hook made for a w x h plane: textures of w..w+PAD-1 by h..h+PAD-1."""
    return f'//!WHEN HOOKED.w {w - 1} > HOOKED.w {w + PAD} < * HOOKED.h {h - 1} > * HOOKED.h {h + PAD} < *'


def exact_gate(w, h):
    """//!WHEN for exactly a w x h texture (shader bundles that hold several sizes)."""
    return f'//!WHEN HOOKED.w {w} = HOOKED.h {h} = *'
