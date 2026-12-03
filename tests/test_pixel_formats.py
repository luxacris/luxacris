# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""luxacris/pixel_formats.py and the plane-hook plugins' video_format(): what each reads from
mpv's video-params, including the size-only video-params mpv reports before the first frame."""
import pytest

from luxacris import denoise, doubler, pixel_formats, pmp_deband, rca

FORMATS = {'Deband': pmp_deband.video_format, 'Restore': rca.video_format, 'Denoise': denoise.video_format,
           'Double': doubler.video_format}
FHD = {'w': 1920, 'h': 1080}


def test_any_layout_reads_every_depth():
    assert pixel_formats.any_layout('p016') == (16, (2, 2)) and pixel_formats.layout('p016') is None
    assert pixel_formats.any_layout('yuv420p16le') == (16, (2, 2))
    assert pixel_formats.any_layout('yuvj422p') == (8, (2, 1)) and pixel_formats.any_layout('p410') == (10, (1, 1))
    assert pixel_formats.any_layout('nv12') == pixel_formats.layout('nv12')
    assert pixel_formats.any_layout('gbrp') is None and pixel_formats.any_layout('') is None


def test_decoded_names_the_layout_or_none_before_the_first_frame():
    assert pixel_formats.decoded({'w': 640, 'h': 360}) is None
    assert pixel_formats.decoded(None) is None
    assert pixel_formats.decoded({'pixelformat': 'yuv420p10'}) == 'yuv420p10'
    assert pixel_formats.decoded({'pixelformat': 'd3d11', 'hw-pixelformat': 'p010'}) == 'p010'
    assert pixel_formats.decoded({'pixelformat': 'd3d11'}) == ''       # a hardware frame without a layout


@pytest.mark.parametrize('plugin', FORMATS)
def test_every_plane_plugin_follows_the_dolby_vision_enhancement_layer_alike(plugin):
    """Restore, Double, Deband and Denoise (and Chroma, test_chroma) read the layer as the
    player renders it (enhancement_layer.state), not the profile: they run with a minimal layer, the
    layer off, the RPU off and without one (profiles 5 and 8), and are off, with the same reason,
    for a profile 7 layer not identified. With a full layer (FEL) Restore, Double and Deband are
    off with its reason; Denoise runs."""
    video_format = FORMATS[plugin]
    uhd = {'w': 3840, 'h': 2160, 'pixelformat': 'p010', 'gamma': 'pq', 'chroma-location': 'uhd'}
    for layer in (None, pixel_formats.EL_MEL, pixel_formats.EL_OFF, pixel_formats.EL_BASE):
        assert video_format(uhd, layer).supported, layer
    assert video_format(uhd, pixel_formats.EL_UNKNOWN).reason == pixel_formats.EL_UNKNOWN_REASON
    assert video_format(uhd, pixel_formats.EL_UNREAD).reason == pixel_formats.EL_UNREAD_REASON
    fel = video_format(uhd, pixel_formats.EL_COMPOSED)
    if plugin == 'Denoise':
        assert fel.supported and not fel.reason
    else:
        assert fel.reason == pixel_formats.EL_FEL_REASON


@pytest.mark.parametrize('plugin', ['Deband', 'Restore'])
def test_restore_and_deband_run_after_a_full_layer_where_the_stage_runs(plugin):
    """With the stage after a full layer (libplacebo-0019, on Vulkan: the player's after_layer) Restore and
    Deband run there, at the stream's chroma siting, and say so; a layer not identified keeps them off, as
    does a layout the form cannot carry (4:2:2)."""
    video_format = FORMATS[plugin]
    uhd = {'w': 3840, 'h': 2160, 'pixelformat': 'p010', 'gamma': 'pq', 'chroma-location': 'uhd'}
    fel = video_format(uhd, pixel_formats.EL_COMPOSED, True)
    assert fel.supported and fel.after == 'top-left' and fel.bits == 10
    assert fel.describe().endswith(f' · {pixel_formats.EL_AFTER}')
    assert video_format({**uhd, 'chroma-location': 'mpeg2/4/h264'}, pixel_formats.EL_COMPOSED, True).after == 'left'
    assert video_format({**uhd, 'chroma-location': None}, pixel_formats.EL_COMPOSED, True).after == 'left'
    assert video_format({**uhd, 'chroma-location': 'mpeg1/jpeg'}, pixel_formats.EL_COMPOSED, True).after == 'centre'
    for layer in (None, pixel_formats.EL_MEL, pixel_formats.EL_OFF):
        assert video_format(uhd, layer, True).after == ''
    assert video_format(uhd, pixel_formats.EL_UNKNOWN, True).reason == pixel_formats.EL_UNKNOWN_REASON
    fel422 = video_format({**uhd, 'pixelformat': 'p210'}, pixel_formats.EL_COMPOSED, True)
    assert fel422.reason == pixel_formats.EL_FEL_REASON
    assert video_format(uhd, pixel_formats.EL_COMPOSED, True).describe() != video_format(uhd).describe()


@pytest.mark.parametrize('plugin', FORMATS)
def test_every_plugin_waits_for_the_first_frame_and_names_a_real_unsupported_format(plugin):
    video_format = FORMATS[plugin]
    early = video_format(FHD)
    assert not early.supported and early.reason == pixel_formats.FIRST_FRAME
    assert (early.width, early.height) == (1920, 1080)
    assert video_format({**FHD, 'pixelformat': 'yuv420p'}).supported
    assert video_format({**FHD, 'pixelformat': 'd3d11', 'hw-pixelformat': 'nv12'}).supported
    assert 'unknown' in video_format({**FHD, 'pixelformat': 'd3d11'}).reason
    assert 'rgb24' in video_format({**FHD, 'pixelformat': 'rgb24'}).reason
