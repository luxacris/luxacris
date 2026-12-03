# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The I overlay's lines: what each claims and when, one test each (routine,
fakes only; the claims only a real mpv can check are in test_overlay_audit_mpv.py)."""
import time

import pytest


from conftest import use_your_shaders

from luxacris import dither, picture_status as ps
from luxacris.display_output import input_summary
from luxacris.local_audio import AudioSetup, audio_status
from luxacris.picture_status import INDENT, Scaling
from luxacris.pmp_deband import VideoFormat, auto as pmp_auto
from luxacris.rca import auto as rca_auto
from test_local_player import load, make_window, media, no_display_probe, qapp  # noqa: F401
from test_picture_status import osd

OSD = 'overlay, color decoding, color encoding'      # the OSD's own pass (the overlay itself)
DIRECT = ['color decoding, color encoding, dithering (10 bits)', OSD]
SCALED = ['polar upscaling (ewa_lanczossharp), color decoding',
          'polar upscaling (ewa_lanczossharp), color encoding, dithering (10 bits)', OSD]
# A MAIN hook wrote the picture out: sigmoidize is a nameless pass of its own.
SIGMOIDIZED = ['polar upscaling (ewa_lanczossharp), color decoding', '(unknown shader)',
               'polar upscaling (ewa_lanczossharp), color encoding, dithering (10 bits)', OSD]
# A bilinear upscale of that written-out picture: sampled straight into the output.
WRITTEN_OUT = ['color decoding', 'color encoding, dithering (10 bits)', OSD]


# ---------------------------------------------------------------- sigmoid only where libplacebo runs it

# Measured by pixels with sigmoid-upscaling on and off:
# (main scaler, chroma scaler, subsampled, HOOK stages loaded) -> sigmoid runs.
SIGMOID_MATRIX = [
    ('bilinear', 'bilinear', True, set(), False),               # Compare
    ('bilinear', 'bilinear', True, {'MAIN'}, False),            # a MAIN hook writes the picture out
    ('bilinear', 'bilinear', True, {'LUMA'}, False),
    ('bilinear', 'bilinear', True, {'NATIVE'}, False),
    ('bilinear', 'bilinear', True, {'CHROMA_SCALED'}, False),
    ('bilinear', 'bilinear', True, {'PREKERNEL'}, True),        # forces a main-scaler pass
    ('bilinear', 'bilinear', False, {'PREKERNEL'}, True),
    ('bilinear', 'ewa_lanczossharp', True, set(), True),        # fixed-size chroma pass pending
    ('bilinear', 'ewa_lanczossharp', True, {'LUMA'}, True),     # a plane hook does not write it out
    ('bilinear', 'ewa_lanczossharp', True, {'MAIN'}, False),    # a MAIN hook writes it out
    ('bilinear', 'ewa_lanczossharp', True, {'NATIVE'}, False),
    ('bilinear', 'ewa_lanczossharp', True, {'CHROMA_SCALED'}, False),
    ('bilinear', 'spline36', True, set(), True),
    ('bilinear', 'spline36', True, {'MAIN'}, False),
    ('bilinear', 'spline36', False, set(), False),              # 4:4:4: no chroma pass at all
    ('bilinear', 'bilinear', False, {'MAIN'}, False),
    ('ewa_lanczossharp', 'bilinear', True, set(), True),
    ('ewa_lanczossharp', 'ewa_lanczossharp', True, {'MAIN'}, True),
    ('spline36', 'bilinear', False, {'MAIN'}, True),
]


@pytest.mark.parametrize('scaler, chroma, subsampled, hooks, runs', SIGMOID_MATRIX)
def test_sigmoid_rule_matches_libplacebo(scaler, chroma, subsampled, hooks, runs):
    assert ps.sigmoid_rule(scaler, chroma, subsampled, hooks) is runs


# mpv's deband and GPU film grain, bilinear scale and chroma, measured by pixels on a paused
# frame (measured):
# (subsampled, hooks, deband, film grain) -> sigmoid runs.
DEBAND_GRAIN_MATRIX = [
    (True, set(), True, False, True),                   # the debanded luma is merged, fixed size
    (True, {'MAIN'}, True, False, False),               # a MAIN hook writes it out
    (True, {'NATIVE'}, True, False, False),
    (True, {'LUMA'}, True, False, False),               # the LUMA hook writes the luma out
    (True, {'CHROMA_SCALED'}, True, False, True),       # writes the chroma only
    (False, set(), True, False, True),
    (False, {'MAIN'}, True, False, False),
    (False, {'NATIVE'}, True, False, False),
    (False, {'LUMA'}, True, False, True),               # 4:4:4: the chroma is merged too
    (False, {'CHROMA_SCALED'}, True, False, True),
    (True, set(), False, True, True),                   # AV1 film grain on the GPU
    (True, {'MAIN'}, False, True, False),
    (True, {'NATIVE'}, False, True, False),
    (True, set(), False, False, False),                 # AV1 without grain
    # a hook before the film grain (libplacebo-0018) writes its plane out where no grain follows it
    (True, {'LUMA_PREGRAIN'}, True, False, False),
    (False, {'LUMA_PREGRAIN', 'CHROMA_PREGRAIN'}, True, False, False),
    (False, {'LUMA_PREGRAIN'}, True, False, True),       # 4:4:4: the chroma is pending
    (True, {'LUMA_PREGRAIN'}, False, True, True),       # the grain after it is pending again
    (True, {'LUMA_PREGRAIN', 'LUMA'}, False, True, False),
]


@pytest.mark.parametrize('subsampled, hooks, deband, grain, runs', DEBAND_GRAIN_MATRIX)
def test_sigmoid_rule_counts_mpvs_deband_and_film_grain(subsampled, hooks, deband, grain, runs):
    assert ps.sigmoid_rule('bilinear', 'bilinear', subsampled, hooks, deband, grain) is runs


def test_sigmoid_rule_says_nothing_it_cannot_know():
    """An AV1 source before the passes say whether libplacebo applies film grain, and a
    plane hook that sets its own size (a chroma upscaler that removes the chroma
    pass): no claim. A hook that forces or writes out the picture still decides."""
    assert ps.sigmoid_rule('bilinear', 'bilinear', True, set(), False, None) is None
    assert ps.sigmoid_rule('bilinear', 'bilinear', True, {'MAIN'}, False, None) is False
    assert ps.sigmoid_rule('bilinear', 'bilinear', True, {'LUMA_PREGRAIN'}, False, None) is None
    assert ps.sigmoid_rule('bilinear', 'ewa_lanczossharp', True, {'CHROMA', ps.RESIZES_PLANE}) is None
    assert ps.sigmoid_rule('bilinear', 'bilinear', True, {'CHROMA', ps.RESIZES_PLANE, 'MAIN'}) is False
    assert ps.sigmoid_rule('bilinear', 'bilinear', True, {'CHROMA', ps.RESIZES_PLANE, 'PREKERNEL'}) is True
    assert ps.sigmoid_rule('ewa_lanczossharp', 'bilinear', True, {ps.RESIZES_PLANE}) is True
    # the passes tell film grain apart once known
    grain = ['merging planes', 'AV1 film grain', 'AV1 film grain, color decoding', 'color encoding, dithering (10 bits)']
    clean = ['color decoding', 'color encoding, dithering (10 bits)']
    assert ps.sigmoid_upscaling(grain, 'bilinear', 'bilinear', True, set(), av1=True) is True
    assert ps.sigmoid_upscaling(clean, 'bilinear', 'bilinear', True, set(), av1=True) is False
    assert ps.sigmoid_upscaling(None, 'bilinear', 'bilinear', True, set(), av1=True) is None
    assert ps.sigmoid_upscaling(None, 'bilinear', 'bilinear', True, set(), deband=True) is True
    up = Scaling((1920, 1080), (3200, 1800))
    assert ps.scaling_light(up, False, None) == ''


def test_sigmoid_from_the_pass_names():
    assert ps.sigmoid_in_passes(None) is None
    assert ps.sigmoid_in_passes(DIRECT) is False        # no intermediate picture
    assert ps.sigmoid_in_passes(SIGMOIDIZED) is True
    # the same names with and without sigmoid: the rule decides
    assert ps.sigmoid_in_passes(SCALED) is None
    assert ps.sigmoid_in_passes(WRITTEN_OUT) is None
    # the OSD pass decodes and encodes too, but it is not the video's
    assert ps.sigmoid_in_passes([OSD]) is None
    # a nameless pass before colour decoding (a NATIVE hook writing the planes) is not sigmoidize
    assert ps.sigmoid_in_passes(['(unknown shader)', 'color decoding', 'color encoding']) is None
    # passes prove it either way, whatever the rule says
    assert ps.sigmoid_upscaling(DIRECT, 'ewa_lanczossharp', 'ewa_lanczossharp', True, set()) is False
    assert ps.sigmoid_upscaling(SIGMOIDIZED, 'bilinear', 'bilinear', True, {'MAIN'}) is True
    assert ps.sigmoid_upscaling(WRITTEN_OUT, 'bilinear', 'bilinear', True, {'MAIN'}) is False
    assert ps.sigmoid_upscaling(None, 'bilinear', 'ewa_lanczossharp', True, set()) is True


def test_shader_hooks_reads_the_hook_lines():
    source = '//!HOOK MAIN\n//!BIND HOOKED\n//!DESC x\nvec4 hook() {}\n//!HOOK  LUMA\n//!HOOK\n'
    assert ps.shader_hooks(source) == {'MAIN', 'LUMA'}


def test_shader_hooks_reads_what_libplacebo_reads():
    """libplacebo also runs a shader at the stages it binds and at those its size and
    WHEN expressions read (to save their textures); OUTPUT is always there. Directives
    may be indented. A plane hook with its own size is marked."""
    binds = '//!HOOK LUMA\n//!BIND HOOKED\n//!BIND NATIVE\n//!BIND OUTPUT\nvec4 hook() {}\n'
    assert ps.shader_hooks(binds) == {'LUMA', 'NATIVE'}
    sizes = ('  //!HOOK CHROMA\n  //!BIND HOOKED\n  //!WIDTH LUMA.w\n  //!HEIGHT LUMA.h\n'
             '  //!WHEN MAIN.w OUTPUT.w <\nvec4 hook() {}\n')
    assert ps.shader_hooks(sizes) == {'CHROMA', 'LUMA', 'MAIN', ps.RESIZES_PLANE}
    # a MAIN hook sized by OUTPUT (a picture hook, not a plane)
    down = '//!HOOK MAIN\n//!BIND HOOKED\n//!WIDTH OUTPUT.w\n//!HEIGHT OUTPUT.h\n//!WHEN OUTPUT.w HOOKED.w <\n'
    assert ps.shader_hooks(down) == {'MAIN'}
    # a resize in one pass does not mark the next pass's plane hook
    two = '//!HOOK MAIN\n//!WIDTH OUTPUT.w\nvec4 hook() {}\n//!HOOK LUMA\nvec4 hook() {}\n'
    assert ps.shader_hooks(two) == {'MAIN', 'LUMA'}


def test_scaling_light_says_sigmoid_only_when_it_runs():
    up, down = Scaling((1920, 1080), (3200, 1800)), Scaling((3840, 2160), (3200, 1800))
    assert ps.scaling_light(up, False) == 'sigmoid'
    assert ps.scaling_light(up, False, sigmoid=False) == ''
    assert ps.scaling_light(up, True) == ''
    assert ps.scaling_light(down, False, sigmoid=False) == 'linear light'


SDR_1080 = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'vulkan', 'hw-pixelformat': 'nv12',
            'gamma': 'bt.1886', 'primaries': 'bt.709', 'colorlevels': 'limited'}
SDR_TARGET = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 160.0, 'colorlevels': 'full'}
H264 = [{'type': 'video', 'id': 1, 'codec': 'h264', 'codec-profile': 'High', 'demux-fps': 24.0, 'selected': True}]


def sdr_window(tmp_path, monkeypatch, media, params=SDR_1080, target=SDR_TARGET, tracks=H264):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    load(window, fake, files['Ep 1.mkv'], tracks=tracks)
    for name, data in (('video-params', params), ('video-target-params', target),
                       ('video-target-params/pixelformat', 'rgb10a2'), ('osd-dimensions', osd(3200, 1800))):
        window._event({'event': 'property-change', 'name': name, 'data': data})
    window._scaling_changed()
    return window, fake


def stage(window, name):
    # the overlay's line before it is fitted to the screen's width (a long one continues below)
    return next((line for line in window.processing_lines(window.display.tone_line(), window.display.gamut_line())
                 if line.startswith(name + ':')), '')


def test_compare_does_not_claim_sigmoid(tmp_path, monkeypatch, media):
    window, fake = sdr_window(tmp_path, monkeypatch, media)
    try:
        # 1.5x with Upscale failed: Lanczos enlarges (Upscale runs otherwise)
        window._event({'event': 'property-change', 'name': 'osd-dimensions', 'data': osd(2880, 1620)})
        window.upscale_failed = True
        window.apply_picture()
        window._scaling_changed()
        assert stage(window, 'Upscaling') == ('Upscaling: 1920×1080 → 2880×1620 · Lanczos · Upscale failed on this GPU'
                                              ' · sigmoid')
        window.display.passes = SCALED          # with the OSD's own pass: still sigmoid
        assert stage(window, 'Upscaling').endswith('· sigmoid')
        window.toggle_compare()      # B
        # before the passes come back, predicted from the settings Compare sets
        assert window.display.passes is None
        assert stage(window, 'Upscaling') == 'Upscaling: 1920×1080 → 2880×1620 · bilinear'
        window.display.passes = DIRECT
        assert stage(window, 'Upscaling') == 'Upscaling: 1920×1080 → 2880×1620 · bilinear'
        window.toggle_compare()
        assert stage(window, 'Upscaling').endswith('· sigmoid')
    finally:
        window.close()


def test_rescale_off_scales_plainly_and_claims_no_sigmoid(tmp_path, monkeypatch, media):
    """Rescale off, Deband off: no shader hooks the picture and luma and chroma are bilinear, so
    the bilinear upscale samples the source directly: no sigmoid, before the passes are known or
    after. A chroma choice does not apply while Rescale is off (plain, as in Compare)."""
    window, fake = sdr_window(tmp_path, monkeypatch, media)
    try:
        window.set_picture({'deband': False, 'rescale': False})
        assert not window._shader_hooks(window._sigmoid_inputs[2]) & {'MAIN', 'LUMA'}
        assert window._sigmoid_inputs[:2] == ('bilinear', 'bilinear')
        assert stage(window, 'Upscaling') == 'Upscaling: 1920×1080 → 3200×1800 · bilinear'
        window.display.passes = DIRECT
        assert stage(window, 'Upscaling') == 'Upscaling: 1920×1080 → 3200×1800 · bilinear'
        window.set_picture({'chroma': 'ewa_lanczossharp'})
        assert window._sigmoid_inputs[1] == 'bilinear'
        assert stage(window, 'Upscaling') == 'Upscaling: 1920×1080 → 3200×1800 · bilinear'
        # Rescale on (1.67x): Double, then Downscale, and no sigmoid claimed
        window.set_picture({'rescale': True})
        assert stage(window, 'Upscaling') == 'Upscaling: 1920×1080 → 3840×2160 · Double Movie 2×'
    finally:
        window.close()


def test_a_custom_shader_on_a_scaling_stage_brings_sigmoid_back(tmp_path, monkeypatch, media):
    """The loaded shaders' HOOK stages count, the user's own included: a PREKERNEL hook
    forces libplacebo's main-scaler pass, so a bilinear upscale is sigmoidized."""
    window, fake = sdr_window(tmp_path, monkeypatch, media)
    try:
        custom = tmp_path / 'prekernel.glsl'
        custom.write_text('//!HOOK PREKERNEL\n//!BIND HOOKED\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n')
        use_your_shaders(window, custom, apply=False)
        window.set_picture({'rescale': False})
        assert 'PREKERNEL' in window._shader_hooks(window._sigmoid_inputs[2])
        assert stage(window, 'Upscaling') == 'Upscaling: 1920×1080 → 3200×1800 · bilinear · sigmoid'
    finally:
        window.close()


def test_mpvs_own_deband_brings_sigmoid_back(tmp_path, monkeypatch, media):
    """Debanding mpv built-in, Rescale off, SDR 4:2:0 in a bigger window.
    mpv's deband leaves a fixed-size luma pass pending, so libplacebo sigmoidizes the bilinear
    upscale."""
    window, fake = sdr_window(tmp_path, monkeypatch, media)
    try:
        window.set_picture({'deband': True, 'debander': 'mpv built-in', 'rescale': False})
        assert window._sigmoid_inputs[3] is True
        assert stage(window, 'Upscaling') == 'Upscaling: 1920×1080 → 3200×1800 · bilinear · sigmoid'
    finally:
        window.close()


def test_an_av1_source_claims_nothing_until_the_passes_tell_its_grain(tmp_path, monkeypatch, media):
    """libplacebo applies AV1 film grain (and so forces the main-scaler pass) only when
    the stream carries grain; the passes name it ('AV1 film grain')."""
    av1 = [{'type': 'video', 'id': 1, 'codec': 'av1', 'codec-profile': 'Main', 'demux-fps': 24.0, 'selected': True}]
    window, fake = sdr_window(tmp_path, monkeypatch, media, tracks=av1)
    try:
        window.set_picture({'deband': False, 'rescale': False})
        window.video_codec = 'av1'
        window.display.passes = None
        assert stage(window, 'Upscaling') == 'Upscaling: 1920×1080 → 3200×1800 · bilinear'
        assert window._sigmoid() is None
        window.display.passes = ['merging planes', 'AV1 film grain', 'AV1 film grain, color decoding',
                                 'color encoding, dithering (10 bits)']
        assert stage(window, 'Upscaling').endswith('· bilinear · sigmoid')
        window.display.passes = ['color decoding', 'color encoding, dithering (10 bits)']
        assert window._sigmoid() is False
    finally:
        window.close()


def test_an_edited_custom_shader_is_read_again(tmp_path, monkeypatch, media):
    """The shader stages are cached per file and read again when its modification time
    or size changes: a user shader edited to hook PREKERNEL brings sigmoid back."""
    import os
    window, fake = sdr_window(tmp_path, monkeypatch, media)
    try:
        custom = tmp_path / 'custom.glsl'
        custom.write_text('//!HOOK LUMA\n//!BIND HOOKED\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n')
        use_your_shaders(window, custom, apply=False)
        window.set_picture({'rescale': False})
        assert stage(window, 'Upscaling') == 'Upscaling: 1920×1080 → 3200×1800 · bilinear'
        custom.write_text('//!HOOK PREKERNEL\n//!BIND HOOKED\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n')
        later = os.stat(custom).st_mtime_ns + 5_000_000_000
        os.utime(custom, ns=(later, later))
        use_your_shaders(window, custom)     # an edited shader is checked again before it runs (design 11.32)
        assert stage(window, 'Upscaling') == 'Upscaling: 1920×1080 → 3200×1800 · bilinear · sigmoid'
    finally:
        window.close()


def test_the_picture_signature_is_stable(tmp_path, monkeypatch, media):
    """picture_changed fires only when what mpv renders changes: deinterlace, sent only
    on a change, is part of the signature every time."""
    window, fake = sdr_window(tmp_path, monkeypatch, media)
    try:
        calls = []
        monkeypatch.setattr(window, 'picture_changed', lambda: calls.append(1))
        window.apply_picture()
        window.apply_picture()
        assert calls == []
        window.set_picture({'deinterlace': 'Off'})
        assert calls == [1]
        window.apply_picture()
        assert calls == [1]
    finally:
        window.close()


# ---------------------------------------------------------------- no stale passes

def test_passes_are_forgotten_when_the_picture_or_display_changes(tmp_path, monkeypatch, media):
    window, fake = sdr_window(tmp_path, monkeypatch, media)
    try:
        window.display.passes = SCALED
        window.sharpen.setChecked(not window.sharpen.isChecked())     # nothing sent changes: kept
        assert window.display.passes == SCALED
        window.deband.setChecked(not window.deband.isChecked())       # a shader comes off
        assert window.display.passes is None
        assert window._passes_after > 0
        window.display.passes = SCALED
        window.set_display_setup(tone_curve='bt.2390')                 # a display setting
        assert window.display.passes is None
        # while it settles, the overlay does not ask: a read now could describe the old frame
        fake.clear()
        window.info_visible = True
        window._show_info()
        assert not fake.queries('vo-passes')
        window._passes_after = 0.0
        window._show_info()
        assert fake.queries('vo-passes')
        window.info_visible = False
    finally:
        window.close()


def test_an_output_change_drops_the_passes_and_reads_them_again_once_settled(tmp_path, monkeypatch, media):
    """Windows HDR toggled, another monitor or Auto switching the output change
    video-target-params, not a setting: the tone and gamut steps read before are the
    old output's. They are dropped, and read again PASSES_SETTLE_S later, not at the
    next overlay refresh up to a second on."""
    from PySide6.QtTest import QTest
    window, fake = sdr_window(tmp_path, monkeypatch, media)
    try:
        window.display.passes = SCALED
        window._event({'event': 'property-change', 'name': 'video-target-params', 'data': dict(SDR_TARGET)})
        assert window.display.passes == SCALED              # the same target: kept
        hdr = {**SDR_TARGET, 'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1000.0}
        window._event({'event': 'property-change', 'name': 'video-target-params', 'data': hdr})
        assert window.display.passes is None
        assert window._passes_after > time.monotonic()
        window.info_visible = True
        fake.clear()
        QTest.qWait(int(window.PASSES_SETTLE_S * 1000) + 150)
        assert fake.queries('vo-passes')
        window.info_visible = False
    finally:
        window.close()


def test_per_scene_target_metadata_does_not_drop_the_passes(tmp_path, monkeypatch, media):
    """A dynamic output may pass per-scene metadata through video-target-params; only
    the fields the overlay reads (transfer, primaries, peak, black, range, size) drop
    the passes, so the overlay does not flash its prediction at every scene cut."""
    window, fake = sdr_window(tmp_path, monkeypatch, media)
    try:
        hdr = {**SDR_TARGET, 'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1000.0, 'max-cll': 400.0}
        window._event({'event': 'property-change', 'name': 'video-target-params', 'data': hdr})
        window.display.passes = SCALED
        window._event({'event': 'property-change', 'name': 'video-target-params',
                       'data': {**hdr, 'max-cll': 900.0, 'max-fall': 120.0}})
        assert window.display.passes == SCALED
        window._event({'event': 'property-change', 'name': 'video-target-params', 'data': {**hdr, 'min-luma': 0.005}})
        assert window.display.passes is None
    finally:
        window.close()


def test_timers_do_nothing_after_the_window_closed(tmp_path, monkeypatch, media):
    """The 0.3 s pass re-read and the audio switch deadline fire on a closed window: they
    return without touching it."""
    from PySide6.QtTest import QTest
    window, fake = sdr_window(tmp_path, monkeypatch, media)
    calls = []
    monkeypatch.setattr(window, '_show_info', lambda: calls.append('info'))
    monkeypatch.setattr(window, '_update_audio_status', lambda: calls.append('audio'))
    window.info_visible = True
    window._forget_passes(settle=True)      # re-read due in PASSES_SETTLE_S
    window._arm_audio_switch(0.1)           # deadline due in 0.1 s
    window.close()
    calls.clear()                           # what closing itself refreshes
    QTest.qWait(int(window.PASSES_SETTLE_S * 1000) + 200)
    assert calls == []
    window._passes_settled()
    window._audio_switch_expired()
    assert calls == []


def test_a_new_files_first_frame_settles_before_passes_are_read(tmp_path, monkeypatch, media):
    window, fake = sdr_window(tmp_path, monkeypatch, media)
    try:
        window._passes_after = 0.0
        window._event({'event': 'start-file'})
        assert window._passes_first
        window._event({'event': 'property-change', 'name': 'video-params', 'data': SDR_1080})
        assert not window._passes_first and window._passes_after > 0
    finally:
        window.close()


# ---------------------------------------------------------------- tone and gamut against the passes

HDR10 = {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1000.0, 'max-cll': 0.0}
HDR10PLUS = {**HDR10, 'max-cll': 329.0, 'scene-max-r': 190.0, 'scene-max-g': 183.0, 'scene-max-b': 195.5,
             'scene-avg': 37.0}
SDR_OUT = {'gamma': 'gamma2.2', 'primaries': 'bt.709', 'max-luma': 203.0, 'min-luma': 0.2}
FITS = ['peak detection', 'spline tone map (203 -> 203), gamut map (perceptual), color encoding']


def test_a_scene_within_the_output_is_not_called_the_films_peak():
    """A UHD film (HDR10, mastered at 1000 nits) after a dark scene: libplacebo raises the
    measured peak to the output's, so its pass says '203 -> 203'. That is the scene, not
    the film; the curve and what drives it stay named (they did not change), and no peaks: nothing is mapped."""
    curve = 'Auto · Spline · measured peak'
    assert ps.tone_line(HDR10, SDR_OUT, 'player', curve, passes=FITS) == (
        'Tone mapping: player · Auto · Spline · measured peak · black level only (0.2 nits)')
    # HDR10+ scene data and Dolby Vision L1 drive it per scene too (no peak detection pass)
    hdr10plus = ['spline tone map (203 -> 203), gamut map (perceptual), color encoding']
    assert ps.tone_line(HDR10PLUS, SDR_OUT, 'player', 'Auto · Spline · dynamic: HDR10+ (ST 2094-40)',
                        passes=hdr10plus) == (
        'Tone mapping: player · Auto · Spline · dynamic: HDR10+ (ST 2094-40) · black level only (0.2 nits)')
    assert ps.tone_line(HDR10, SDR_OUT, 'player', 'Auto · Spline · dynamic: Dolby Vision (L1)', dolby_vision=True,
                        passes=hdr10plus) == (
        'Tone mapping: player · Auto · Spline · dynamic: Dolby Vision (L1) · black level only (0.2 nits)')
    # before the passes come back (just after a change) a per-scene peak is not known: the
    # static peak is not shown as if it were measured (a Dolby Vision 8.1 video with HDR10+, RPU off: "HDR10+ · 1001 → 203")
    assert ps.tone_line(HDR10, SDR_OUT, 'player', curve) == (
        'Tone mapping: player · Auto · Spline · measured peak · source → 203 nits')
    assert ps.tone_line(HDR10PLUS, SDR_OUT, 'player', 'Auto · Spline · dynamic: HDR10+ (ST 2094-40)').endswith(
        'source → 203 nits')
    assert ps.tone_line(HDR10, SDR_OUT, 'player', 'Auto · Spline · static HDR10 · mastering 1000 nits').endswith(
        '1000 → 203 nits')
    # a static source that fits keeps its own numbers
    static = ['bt2390 tone map (10000 -> 10000), gamut map (perceptual), color encoding']
    assert ps.tone_line({'gamma': 'pq'}, {'gamma': 'pq', 'max-luma': 10000.0}, 'player', 'x', passes=static) == (
        'Tone mapping: player · black level only · 10000 nits fit the output')


def test_gamut_line_from_primaries_and_passes():
    assert ps.gamut_line(HDR10, SDR_OUT) == 'Gamut: BT.2020 → BT.709'
    assert ps.gamut_line(HDR10, SDR_OUT, FITS) == 'Gamut: BT.2020 → BT.709 · perceptual mapping'
    # SDR BT.2020 into a BT.709 output: libplacebo's pass is the plain matrix (measured on the
    # BlackPLUGE BT.2020 pattern), so colours outside BT.709 clip
    plain = ['colorspace conversion, color encoding, dithering (10 bits)']
    assert ps.gamut_line({'primaries': 'bt.2020'}, SDR_OUT, plain) == (
        'Gamut: BT.2020 → BT.709 · matrix only · colours outside BT.709 clip')
    assert ps.gamut_line({'primaries': 'bt.709'}, SDR_OUT, plain) == ''
    assert ps.gamut_line({}, SDR_OUT) == '' and ps.gamut_line(HDR10, {}) == ''
    assert ps.gamut_line({'primaries': 'bt.2020'}, SDR_OUT, DIRECT) == 'Gamut: BT.2020 → BT.709'


def test_matrix_only_claims_clipping_only_when_the_source_gamut_exceeds_the_output():
    """A DVD's BT.601 NTSC (SMPTE C) primaries fit inside BT.709 (red 0.0023 outside in
    xy, a matrix excursion under 1 %): the matrix clips nothing visible. BT.601 PAL's
    green lies 0.0096 outside BT.709, and BT.2020 far outside: those clip. Primaries
    without known chromaticities make no claim."""
    plain = ['merging planes', 'colorspace conversion, color encoding, dithering (10 bits)']
    assert ps.gamut_line({'primaries': 'bt.601-525'}, SDR_OUT, plain) == 'Gamut: BT.601 → BT.709 · matrix only'
    assert ps.gamut_line({'primaries': 'bt.601-625'}, SDR_OUT, plain) == (
        'Gamut: BT.601 → BT.709 · matrix only · colours outside BT.709 clip')
    assert ps.gamut_exceeds('bt.2020', 'bt.709') is True
    assert ps.gamut_exceeds('dci-p3', 'bt.709') is True
    assert ps.gamut_exceeds('bt.709', 'bt.2020') is False
    assert ps.gamut_exceeds('dci-p3', 'bt.2020') is False      # within the tolerance
    assert ps.gamut_exceeds('bt.601-525', 'bt.709') is False
    assert ps.gamut_exceeds('bt.601-625', 'bt.709') is True
    assert ps.gamut_exceeds('v-gamut', 'bt.709') is None
    assert ps.gamut_line({'primaries': 'v-gamut'}, SDR_OUT, plain) == 'Gamut: v-gamut → BT.709 · matrix only'


def test_overlay_shows_the_gamut_step_after_tone_mapping(tmp_path, monkeypatch, media):
    window, fake = sdr_window(tmp_path, monkeypatch, media, params={**SDR_1080, 'primaries': 'bt.2020'})
    try:
        assert stage(window, 'Gamut') == 'Gamut: BT.2020 → BT.709'
        window.display.passes = ['colorspace conversion, color encoding, dithering (10 bits)']
        assert stage(window, 'Gamut') == 'Gamut: BT.2020 → BT.709 · matrix only · colours outside BT.709 clip'
        window._event({'event': 'property-change', 'name': 'video-params', 'data': SDR_1080})
        assert stage(window, 'Gamut') == ''
    finally:
        window.close()


# ---------------------------------------------------------------- Input and Output lines

def test_dolby_vision_over_an_hdr10plus_base_says_so():
    track = {'dolby-vision-profile': 8, 'dolby-vision-level': 6}
    assert input_summary(HDR10PLUS, track).startswith('Dolby Vision 8.1 (level 6) · HDR10+ base · PQ')
    assert input_summary(HDR10, track).startswith('Dolby Vision 8.1 (level 6) · HDR10 base · PQ')
    assert input_summary(HDR10PLUS, {'dolby-vision-profile': 7}).startswith(
        'Dolby Vision 7 (enhancement layer) · HDR10+ base')
    assert input_summary(HDR10PLUS).startswith('HDR10+ · PQ')


def test_nominal_peaks_mpv_fills_in_are_not_called_mastering():
    """An HLG test clip carries no mastering data (ffprobe: no side data), yet mpv's
    video-params say max-luma 1000 (HLG's nominal), and the Input line said "mastered at
    1000 nits". PQ without metadata reads 10000 the same way."""
    hlg = {'gamma': 'hlg', 'primaries': 'bt.2020', 'colorlevels': 'limited', 'max-luma': 1000.0, 'max-cll': 0.0}
    assert input_summary(hlg) == 'HLG · BT.2020 · limited · nominal 1000 nits'
    assert ps.tone_metadata(hlg, [], 'spline') == 'static · HLG nominal 1000 nits'
    pq = {'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'limited', 'max-luma': 10000.0, 'max-cll': 0.0}
    assert input_summary(pq) == 'HDR10 · PQ · BT.2020 · limited · no HDR metadata'
    assert input_summary({**pq, 'max-luma': 4000.0}).endswith('mastered at 4000 nits')
    assert ps.tone_metadata(pq, [], 'spline', peak_detect=False) == 'no HDR metadata · assumes 10000 nits'


def test_mastering_primaries_without_a_peak_are_not_no_metadata():
    """PQ with P3-D65 mastering primaries but no peak and no MaxCLL: 'no HDR metadata'
    sat next to '(P3-D65 mastering)'. Only the peak is missing, in both lines."""
    p3 = {'prim-red-x': 0.68, 'prim-red-y': 0.32, 'prim-green-x': 0.265, 'prim-green-y': 0.69,
          'prim-blue-x': 0.15, 'prim-blue-y': 0.06, 'prim-white-x': 0.3127, 'prim-white-y': 0.329}
    pq = {'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'limited', 'max-luma': 10000.0, 'max-cll': 0.0, **p3}
    assert input_summary(pq) == 'HDR10 · PQ · BT.2020 (P3-D65 mastering) · limited · no peak metadata'
    assert ps.tone_metadata(pq, [], 'spline', peak_detect=False) == 'no peak metadata · assumes 10000 nits'


def test_a_long_codec_profile_is_shortened_not_dropped(tmp_path, monkeypatch, media):
    tracks = [{**H264[0], 'codec-profile': 'High 4:4:4 Predictive'}]
    window, fake = sdr_window(tmp_path, monkeypatch, media, tracks=tracks)
    try:
        assert ' · H.264 High 4:4:4 · ' in window.info_lines()[1]
    finally:
        window.close()


def test_output_names_transfer_before_primaries_for_every_source():
    sdr = ps.output_line('SDR · BT.709', SDR_TARGET, 'rgb10a2')
    assert sdr == 'Output: SDR · BT.1886 · BT.709 · 10-bit · full range (0–255)'   # as the Range menu says
    assert ps.output_line('SDR', SDR_TARGET, 'rgb10a2') == sdr
    mapped = ps.output_line('SDR · tone-mapped', {**SDR_TARGET, 'gamma': 'gamma2.2'}, 'rgb10a2')
    assert mapped == 'Output: SDR · tone-mapped · gamma 2.2 · BT.709 · 10-bit · full range (0–255)'


# ---------------------------------------------------------------- the same words everywhere

def test_static_dither_says_static_as_the_menu_does():
    assert dither.plan('static', 10)[2] == 'libplacebo static blue noise'


def test_deband_and_restore_write_the_bitrate_alike():
    """Both Auto reasons sit next to each other in the overlay (measured on the BlackPLUGE
    pattern: '0.196 Mb/s HEVC' against '0.2 Mb/s hevc')."""
    src = pmp_auto.Source(bitrate=196e3, codec='hevc', fps=23.976)
    fmt = VideoFormat(width=3840, height=2160, bits=10)
    reason = pmp_auto.choose(fmt, src).reason
    assert '0.196 Mb/s HEVC' in reason
    assert rca_auto.choose('hevc', 196e3, 3840, 2160, 23.976).reason.startswith('0.196 Mb/s HEVC')


def test_bitstream_names_the_output_device_and_who_decodes():
    state = {'track': {'codec': 'ac3', 'demux-channel-count': 6}, 'current-ao': 'wasapi',
             'audio-out-params': {'format': 'spdif-ac3', 'samplerate': 48000, 'channel-count': 2}}
    setup = AudioSetup(passthrough=('ac3',))
    assert audio_status(state, setup)[1] == 'Bitstream · AC3 → default device · TV or receiver decodes'
    assert audio_status({**state, 'device_label': 'TV (HDMI)'}, setup)[1] == 'Bitstream · AC3 → TV (HDMI) · TV or receiver decodes'


@pytest.mark.parametrize('field', ['Lux Acris', 'LuxAcris'])
def test_new_overlay_text_carries_no_brand(field):
    texts = [ps.gamut_line(HDR10, SDR_OUT, FITS), ps.tone_line(HDR10, SDR_OUT, 'player', 'Auto · Spline', passes=FITS),
             input_summary(HDR10PLUS, {'dolby-vision-profile': 8})]
    assert not any(field in text for text in texts)


def test_a_track_switch_does_not_mix_the_new_track_with_the_old_output(tmp_path, monkeypatch, media):
    """A file with Dolby Vision profile 7 whose TrueHD 7.1 track is switched to AC3 5.1: mpv kept the TrueHD track's 7.1
    audio-out-params for over 3 s after the switch while audio-params was
    unavailable, and the overlay said 'Decoding AC3 5.1 → PCM 7.1'."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        seven = {'format': 's32', 'samplerate': 48000, 'channel-count': 8, 'hr-channels': '7.1'}
        five = {'format': 'floatp', 'samplerate': 48000, 'channel-count': 6, 'hr-channels': '5.1(side)'}
        for name, data in (('current-ao', 'wasapi'), ('audio-codec-name', 'truehd'), ('audio-params', seven),
                           ('audio-out-params', seven)):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        assert window.audio_status()[1].startswith('Decoding TrueHD Atmos 7.1 → PCM 7.1')
        window.select_audio(2)
        for name, data in (('audio-codec-name', 'ac3'), ('audio-params', None)):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        assert window.audio_status() == ('Starting…', 'Starting AC3 output…')
        # while the overlay shows, it asks (observe may never re-send an equal value)
        fake.clear()
        window.info_visible = True
        window._show_info()
        assert fake.queries('audio-params')
        window.info_visible = False
        window._event({'event': 'property-change', 'name': 'audio-params', 'data': five})
        window._event({'event': 'property-change', 'name': 'audio-out-params', 'data': five})
        assert window.audio_status()[1].startswith('Decoding AC3 5.1 → PCM 5.1')
        # a switch whose decoder never reports does not stay "Starting" forever
        window.select_audio(1)
        window._audio_switch_until = 0.0
        assert window.audio_status()[0] != 'Starting…'
    finally:
        window.close()


def test_an_early_reply_does_not_settle_a_switch_on_the_old_tracks_params(tmp_path, monkeypatch, media):
    """This event order: TrueHD 7.1 playing, switch to AC3, and a current-ao reply
    (unchanged, the device stays open) comes before the new decoder reports. The old
    track's audio-params must not count as the new one's: they are dropped at the switch."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        seven = {'format': 's32', 'samplerate': 48000, 'channel-count': 8, 'hr-channels': '7.1'}
        five = {'format': 'floatp', 'samplerate': 48000, 'channel-count': 6, 'hr-channels': '5.1(side)'}
        for name, data in (('current-ao', 'wasapi'), ('audio-codec-name', 'truehd'), ('audio-params', seven),
                           ('audio-out-params', seven)):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        window.select_audio(2)
        assert window.audio_state['audio-params'] is None
        window._audio_reply('current-ao', 'wasapi')         # unchanged reply: not settled
        window._event({'event': 'property-change', 'name': 'audio-codec-name', 'data': 'ac3'})
        assert window.audio_status() == ('Starting…', 'Starting AC3 output…')
        window._audio_reply('audio-params', five)
        window._event({'event': 'property-change', 'name': 'audio-out-params', 'data': five})
        assert window.audio_status()[1].startswith('Decoding AC3 5.1 → PCM 5.1')
    finally:
        window.close()


def until(condition, ms=5000):
    """Events processed until condition() holds (True) or ms pass (False). The queries' counts include the ones
    asked since the window was made (Fake.clear keeps them)."""
    from PySide6.QtTest import QTest
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        if condition():
            return True
        QTest.qWait(1)
    return bool(condition())


def test_a_reply_asked_before_a_switch_does_not_end_it(tmp_path, monkeypatch, media):
    """AC3 2.0 decoded to PCM; the output is asked for, then passthrough is turned on before mpv
    answers. mpv answers those queries with the output before the switch: they must not end it
    (the status would say PCM 2.0, then No output, before Bitstream). The replies to the queries
    asked after it do, and the status settles as before."""
    from PySide6.QtTest import QTest
    from luxacris.local_app import LocalPlayerWindow
    monkeypatch.setattr(LocalPlayerWindow, 'AUDIO_QUERY_MS', (1,))
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], aid=2)
        stereo = {'format': 'floatp', 'samplerate': 48000, 'channel-count': 2, 'hr-channels': 'stereo'}
        spdif = {'format': 'spdif-ac3', 'samplerate': 48000, 'channel-count': 2, 'hr-channels': 'stereo'}
        for name, data in (('current-ao', 'wasapi'), ('audio-codec-name', 'ac3'), ('audio-params', stereo),
                           ('audio-out-params', stereo)):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        fake.clear()
        window.refresh_audio_state()
        props = ('current-ao', 'audio-params', 'audio-out-params')
        counts = lambda: {p: len(fake.queries(p)) for p in props}           # noqa: E731
        before = counts()       # the load may have asked already: the counts include every query so far
        assert until(lambda: all(n > before[p] for p, n in counts().items()))     # the queries are asked
        at_switch = counts()
        window.set_passthrough('ac3', True)                 # the switch starts before mpv answers
        for name, data in (('current-ao', 'wasapi'), ('audio-params', stereo), ('audio-out-params', stereo)):
            fake.reply(window, name, data)                  # the old output
        assert window.audio_status() == ('Starting…', 'Starting AC3 output…')
        fake.clear()
        # asked after the switch: these count (the output is asked once the new decoder reports)
        assert until(lambda: all(counts()[p] > at_switch[p] for p in ('current-ao', 'audio-params')))

        def answered():     # the switch may ask again: each reply goes to every query still pending
            for name, data in (('current-ao', 'wasapi'), ('audio-params', spdif), ('audio-out-params', spdif)):
                fake.reply(window, name, data)
            return window.audio_status()[0] == 'Bitstream'
        assert until(answered), window.audio_status()
    finally:
        window.close()


def test_a_switch_to_a_track_of_the_same_format_asks_and_ends_on_the_reply(tmp_path, monkeypatch, media):
    """AC3 to another AC3 track of the same layout: the new decoder's params equal the old ones, so observe
    sends nothing. The switch asks, and the reply (unchanged from mpv's view) ends it, not the cap."""
    from luxacris.local_app import LocalPlayerWindow
    monkeypatch.setattr(LocalPlayerWindow, 'AUDIO_QUERY_MS', (1,))
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], aid=2)
        stereo = {'format': 'floatp', 'samplerate': 48000, 'channel-count': 2, 'hr-channels': 'stereo'}
        for name, data in (('current-ao', 'wasapi'), ('audio-codec-name', 'ac3'), ('audio-params', stereo),
                           ('audio-out-params', stereo)):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        assert until(lambda: fake.queries('audio-params') and fake.queries('current-ao'))     # the load's
        before = set(fake.by_id)                            # the load's queries, some never answered
        window.select_audio(3, remember=False)
        assert window.audio_status()[0] == 'Starting…'

        def asked():
            return {prop: [r for r in fake.queries(prop) if r not in before]
                    for prop in ('audio-params', 'current-ao')}
        assert until(lambda: all(asked().values())), asked()  # asked by the switch itself (its 1 ms timer)
        assert window._audio_switching()                    # not ended by the cap: the reply ends it
        for name in ('current-ao', 'audio-params', 'audio-out-params'):
            fake.reply(window, name, {'current-ao': 'wasapi'}.get(name, stereo))
        assert not window._audio_switching()
        assert window.audio_status()[1].startswith('Decoding AC3')
    finally:
        window.close()


def test_a_device_that_refuses_the_format_is_not_hidden_behind_starting(tmp_path, monkeypatch, media):
    """Passthrough to a device that rejects AC3: mpv reports no output. The wait is cut to
    AUDIO_NO_AO_S, and when it ends the status is refreshed by itself (the Audio output
    page's 'Now:' too, also while paused): 'No audio output (see the Playback log)'."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], aid=2)
        stereo = {'format': 'floatp', 'samplerate': 48000, 'channel-count': 2, 'hr-channels': 'stereo'}
        for name, data in (('current-ao', 'wasapi'), ('audio-codec-name', 'ac3'), ('audio-params', stereo),
                           ('audio-out-params', stereo)):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        window.set_passthrough('ac3', True)
        assert window._audio_switch_until > time.monotonic() + window.AUDIO_NO_AO_S
        window._event({'event': 'property-change', 'name': 'current-ao', 'data': None})
        assert window._audio_switch_until <= time.monotonic() + window.AUDIO_NO_AO_S
        assert window.audio_status()[0] == 'Starting…'
        refreshed = []
        monkeypatch.setattr(window.settings_menu, 'refresh_status', lambda: refreshed.append(1))
        window._audio_switch_until = time.monotonic() - 0.01     # the deadline passes
        window._audio_switch_expired()
        assert refreshed and window._audio_switch_until == 0.0
        assert window.audio_status()[1] == 'No audio output (see the Playback log)'
    finally:
        window.close()


def test_an_unchanged_reply_that_settles_a_switch_refreshes_the_status(tmp_path, monkeypatch, media):
    """ao-reload with the same device and format: nothing changes, so only the asked
    replies end the switch, the decoder's and then the output's; they refresh the status (and the menu's
    'Now:')."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], aid=2)
        stereo = {'format': 'floatp', 'samplerate': 48000, 'channel-count': 2, 'hr-channels': 'stereo'}
        for name, data in (('current-ao', 'wasapi'), ('audio-codec-name', 'ac3'), ('audio-params', stereo),
                           ('audio-out-params', stereo)):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        window._reload_output()
        assert window.audio_status()[0] == 'Starting…'
        window._audio_reply('audio-params', stereo)         # dropped at the switch: a change
        refreshed = []
        monkeypatch.setattr(window.settings_menu, 'refresh_status', lambda: refreshed.append(1))
        window._start_audio_switch()
        window.audio_state['audio-params'] = stereo         # already back when asked again
        window._audio_reply('audio-params', stereo)         # unchanged: ends the switch, and the output is asked
        assert not window._audio_switching() and refreshed
        assert window.audio_status()[0] == 'Starting…'      # until this track's output answers
        refreshed.clear()
        fake.reply(window, 'audio-out-params', stereo)      # unchanged too: settles
        assert refreshed and window.audio_status()[1].startswith('Decoding AC3')
    finally:
        window.close()


def test_turning_passthrough_on_is_not_reported_as_a_failure(tmp_path, monkeypatch, media):
    """A 25 fps test clip (AC3 2.0), passthrough AC3 turned on: while mpv reopened
    the device, current-ao was empty and the overlay said 'No audio output (see
    Playback log)' for a refresh; then 'Bitstream · AC3'."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], aid=2)
        stereo = {'format': 'floatp', 'samplerate': 48000, 'channel-count': 2, 'hr-channels': 'stereo'}
        for name, data in (('current-ao', 'wasapi'), ('audio-codec-name', 'ac3'), ('audio-params', stereo),
                           ('audio-out-params', stereo)):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        window.set_passthrough('ac3', True)
        window._event({'event': 'property-change', 'name': 'current-ao', 'data': None})
        assert window.audio_status() == ('Starting…', 'Starting AC3 output…')
        spdif = {'format': 'spdif-ac3', 'samplerate': 48000, 'channel-count': 2}
        window._event({'event': 'property-change', 'name': 'audio-params', 'data': spdif})
        assert window.audio_status()[0] == 'Starting…'      # the device is not open yet
        window._event({'event': 'property-change', 'name': 'audio-out-params', 'data': spdif})
        window._event({'event': 'property-change', 'name': 'current-ao', 'data': 'wasapi'})
        assert window.audio_status()[0] == 'Starting…'      # the device open: its output is asked (no device before)
        fake.reply(window, 'audio-out-params', spdif)
        assert window.audio_status() == ('Bitstream', 'Bitstream · AC3 → default device · TV or receiver decodes')
    finally:
        window.close()
