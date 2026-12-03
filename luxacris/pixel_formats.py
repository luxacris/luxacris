# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""The decoded pixel formats the plane-hook plugins run on, as mpv reports them (video-params),
shared by the generators so none of them depends on another plugin's module."""
import re

# mpv reports these as video-params/pixelformat for hardware frames; the real
# layout is then video-params/hw-pixelformat.
HW_FORMATS = {'d3d11', 'dxva2', 'dxva2_vld', 'vulkan', 'cuda', 'vaapi', 'vdpau', 'videotoolbox', 'drm_prime',
              'mediacodec', 'mmal', 'opencl', 'qsv', 'd3d12'}
# Planar and semi-planar YUV layouts: name -> (bits, chroma subsampling).
LAYOUTS = {'nv12': (8, (2, 2)), 'nv21': (8, (2, 2)), 'p010': (10, (2, 2)), 'p012': (12, (2, 2)),
           'nv16': (8, (2, 1)), 'p210': (10, (2, 1)), 'p212': (12, (2, 1))}
PLANAR = {'yuv420p': (2, 2), 'yuvj420p': (2, 2), 'yuv422p': (2, 1), 'yuvj422p': (2, 1)}
# Until the first frame is decoded, mpv's video-params holds only the container's size (w and h,
# its fallback for scripts that read the size early): no pixel format yet. A plugin then waits
# for that frame and says so; the format is not unsupported, only not known yet.
FIRST_FRAME = 'waiting for the first frame'

# A Dolby Vision profile 7 video's enhancement layer as the player renders it (the player's
# luxacris/enhancement_layer.py decides which): its residual added to the picture after the plane
# hooks (a full enhancement layer, FEL), attached but never added (a minimal one, MEL), dropped
# ("Enhancement layer" off), with the RPU not applied (the base layer as it is), or not identified;
# or a disc whose header could not be read, so whether it has a layer at all is not known (unread).
EL_COMPOSED, EL_MEL, EL_OFF, EL_BASE, EL_UNKNOWN = 'composed', 'mel', 'off', 'base', 'unknown'
EL_UNREAD = 'unread'
EL_FEL_REASON = 'Dolby Vision enhancement layer (FEL)'
EL_UNKNOWN_REASON = 'Dolby Vision profile 7 (enhancement layer not identified)'
EL_UNREAD_REASON = "Dolby Vision not identified (the disc's header could not be read)"
# A full enhancement layer where the player's mpv has the stage after it (libplacebo-0019) but renders with
# Direct3D 11: the plugins' forms there are not prepared ahead (their compile would stop the picture)
EL_FEL_D3D11_REASON = 'Dolby Vision enhancement layer (FEL) on Direct3D 11'
# How a plugin's status says it runs in its form after the layer
EL_AFTER = 'after the Dolby Vision enhancement layer'
# Where a 4:2:0 chroma sample sits (shader_forms.SITINGS), by mpv's video-params/chroma-location
SITES = {'mpeg2/4/h264': 'left', 'unknown': 'left', 'uhd': 'top-left', 'mpeg1/jpeg': 'centre'}


def layer_reason(layer):
    """Why a plane-hook plugin stays off for this enhancement layer (one of the EL_ states, None
    without one), or '': only an added residual, or one not identified, keeps it off. With MEL,
    the layer off or the RPU not applied, the base layer (reshaped or not) is the whole picture."""
    return {EL_COMPOSED: EL_FEL_REASON, EL_UNKNOWN: EL_UNKNOWN_REASON, EL_UNREAD: EL_UNREAD_REASON}.get(layer, '')


def after_layer_siting(params, layer, stage):
    """The chroma siting (SITES) a plane plugin runs at in its form after a Dolby Vision full enhancement
    layer (shader_forms.after_layer), or '': only with the layer added (EL_COMPOSED) and the stage there
    (`stage`: the player's mpv has it and renders with an API that runs the form)."""
    params = params or {}
    if layer != EL_COMPOSED or not stage:
        return ''
    return SITES.get(params.get('chroma-location') or 'unknown', '')


def decoded(params):
    """The decoded pixel format's name from video-params (hw-pixelformat for hardware frames,
    '' when such a frame names no layout), or None before the first frame (no pixelformat)."""
    name = (params or {}).get('pixelformat')
    if not name:
        return None
    if name in HW_FORMATS:
        return (params or {}).get('hw-pixelformat') or ''
    return name


def layout(name):
    """-> (bits, subsampling) for a supported pixel format name, else None."""
    name = (name or '').lower()
    if name.endswith('le'):     # FFmpeg's explicit little-endian spelling (yuv420p10le)
        name = name[:-2]
    if name in LAYOUTS:
        return LAYOUTS[name]
    base = name.rstrip('0123456789')
    depth = name[len(base):]
    if base in PLANAR and depth in ('', '10', '12'):
        return int(depth or 8), PLANAR[base]
    return None


SUBSAMPLINGS = {'420': (2, 2), '422': (2, 1), '444': (1, 1)}
SEMI_PLANAR = {'0': (2, 2), '2': (2, 1), '4': (1, 1)}     # p010, p216, p416: the digit after p


def any_layout(name):
    """-> (bits, subsampling) of a planar or semi-planar YUV format name at any bit depth, those
    `layout` takes and those it does not (p016, yuv420p16), else None: so a plugin's reason names
    what it does not take (a bit depth) rather than calling the layout another."""
    name = (name or '').lower()
    if name.endswith('le'):
        name = name[:-2]
    if name in LAYOUTS:
        return LAYOUTS[name]
    semi = re.fullmatch(r'p([024])(\d\d)', name)
    if semi:
        return int(semi[2]), SEMI_PLANAR[semi[1]]
    planar = re.fullmatch(r'yuvj?(420|422|444)p(\d*)', name)
    if planar:
        return int(planar[2] or 8), SUBSAMPLINGS[planar[1]]
    return None
