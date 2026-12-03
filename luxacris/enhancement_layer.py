# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""What happens to a Dolby Vision profile 7 enhancement layer in the picture the player renders.

mpv's renderer (libplacebo) adds the enhancement layer's residual to the picture only when the
frame has an enhancement layer attached, its Dolby Vision metadata (RPU) is applied, and the RPU's
residual is active (libplacebo's nlq_active: a full enhancement layer, FEL). A minimal
enhancement layer (MEL) is attached but never added. With a full enhancement layer
added, Chroma's status says it runs on the base layer (chroma.BASE_LAYER), and Denoise runs on the
picture with the enhancement layer added (denoise.video_format).

mpv reports none of this as a property: track-list says only the profile (dolby-vision-profile),
video-params only that the RPU is there (colormatrix=dolbyvision). The player therefore reads it
from two places: the first frame's RPU in the file (media_colour.rpu_residual, before mpv opens
it), and the rendered frame's passes, where libplacebo names the pass that adds the residual
"enhancement layer" (vo-passes; composed_in).

A profile 7 title is either FEL or MEL throughout, and the "enhancement layer" pass shows
exactly for FEL with the layer and the RPU on (tests/test_dv_enhancement_layer_mpv.py).
"""
from __future__ import annotations

# The states and the plugins' off reasons live with the generators' shared formats (Apache-2.0).
from .pixel_formats import (EL_BASE as BASE, EL_COMPOSED as COMPOSED, EL_FEL_REASON as FEL_REASON, EL_MEL as MEL,
                            EL_OFF as OFF, EL_UNKNOWN as UNKNOWN, EL_UNKNOWN_REASON as UNKNOWN_REASON,
                            EL_UNREAD as UNREAD, EL_UNREAD_REASON as UNREAD_REASON, layer_reason as reason)

__all__ = ['COMPOSED', 'MEL', 'OFF', 'BASE', 'UNKNOWN', 'UNREAD', 'FEL_REASON', 'UNKNOWN_REASON', 'UNREAD_REASON',
           'PASS', 'state', 'reason', 'composed_in']

PASS = 'enhancement layer'      # libplacebo's description of the pass that adds the residual


def state(profile, *, layer_on=True, rpu_applied=True, residual=None, composed_seen=False, unread=False):
    """The enhancement layer of the open video, or None for a video without one (not profile 7).
    `layer_on`: the "Enhancement layer" option; `rpu_applied`: the RPU reaches the renderer
    (DisplayIntegration.rpu_applied); `residual`: the file's first RPU (DolbyVision.residual: True
    FEL, False MEL, None not known); `composed_seen`: a rendered frame of this video listed the
    residual's pass, which outweighs the file's record. `unread`: a disc whose header could not be read
    (DisplayIntegration.header_unread), its profile not known: UNREAD where the layer would be."""
    if profile != 7:
        return None
    if not rpu_applied:
        return BASE
    if not layer_on:
        return OFF
    if composed_seen or residual is True:
        return COMPOSED
    if residual is False:
        return MEL
    return UNREAD if unread else UNKNOWN


def composed_in(passes):
    """A rendered frame's pass descriptions (vo-passes) include the residual's pass."""
    return any(PASS in (name or '') for name in passes or ())

