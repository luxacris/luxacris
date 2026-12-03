# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Tone-mapping curve, dynamic peak and contrast recovery (design 9.2 WP-A): what the rows say.

The values live in display_output.DisplaySetup (tone_curve, tone_peak_detect,
tone_contrast) and reach mpv through display_properties() with the rest of
the display output, live. The pages (HDR output ▸ Tone curve ▸ Contrast recovery)
are display_menu's, in both players; the window's set_display_setup()
applies a change without calling rca_job_changing(): tone mapping runs in
libplacebo's output pass, after the shader hooks.

The curve is separate from "Tone mapping by" (display/tone_mapper): that one
decides who tone-maps; the curve is what the player uses when it does.
"""
from .display_output import AUTO_CURVES, CONTRAST_RECOVERY, TONE_CURVES, hdr_output
from .picture_status import has_hdr10plus

# What tone-mapping=auto is in this mpv's libplacebo (design 10 R1). Since
# libplacebo 6, `pl_tone_map_auto` is a plain alias of `pl_tone_map_spline`
# (tone_mapping.h); mpv 0.41 passes it for `auto`. Verified off-screen
# (tests/test_menu_values_mpv.py): window screenshots of auto and spline are
# identical for SDR and 400-nit HDR targets, the other curves differ, and
# vo-passes names the pass "spline tone map". A libplacebo update re-runs that test.
AUTO_CURVE = 'spline'
HDR_GAMMAS = ('pq', 'hlg')
# Every curve but Clip follows the per-scene brightness libplacebo is given
# (Dolby Vision L1, HDR10+, or the measured peak).
# Only ST 2094-40 adds metadata of its own: the HDR10+ curve (Bezier OOTF).
# ST 2094-10 is libplacebo's curve "inspired by" its Annex B.2: it uses the
# scene peak and average. Dolby Vision's trims are a switch of their own
# (hdr-trims, Trims for this display) and act with every curve.
# The notes say what each curve does when it maps a scene: on an SDR output always; on a PQ output with the
# player's mpv build and a display black at or below the video's, only a scene whose peak is above the target's
# (by 0.01 nits or more); one at or below it is left as it is (docs/dev/third-party.md, libplacebo-0002).
CURVE_NOTES = {
    'auto': 'Picks by the video: Dolby Vision ST 2094-10, HDR10+ ST 2094-40, HDR10 BT.2390, else Spline',
    'bt.2390': 'ITU reference roll-off, keeps midtones',
    'spline': 'Smooth roll-off that also lowers midtones',
    'st2094-40': "Follows the file's HDR10+ curve when it has one",
    'st2094-10': 'Knee from the scene average and peak',
    'bt.2446a': 'Broadcast method A, made for SDR: reshapes midtones',
    'hable': 'Filmic shape over the whole range, midtones too',
    'mobius': 'Keeps colours below the knee untouched',
    'clip': 'No roll-off: highlights clip',
}


def curve_in_use(setup, display=None):
    """False when HDR output is tone-mapped by the display (the player then passes
    the source through and its curve is unused); True otherwise (SDR output, or
    the player tone-maps). None when Auto and the display state is unknown and
    the display was chosen to tone-map.

    A manual peak counts as the player tone-mapping: with hint-mode source mpv
    still fits the source to target-peak, with the curve (verified in mpv 0.41,
    tests/test_tone_mapping_mpv.py: clip and hable differ at 400 nits, are
    identical without a peak)."""
    if setup.tone_mapper == 'player' or setup.peak:
        return True
    out_hdr = hdr_output(setup, display)
    return None if out_hdr is None else not out_hdr


def tone_unused(setup, display=None, video_params=None):
    """Why the player's tone mapping does nothing now, or '' when it runs (or
    may): 'display tone-maps' while the display does, 'SDR video' for a video
    without HDR (video-params gamma), which needs no tone mapping."""
    if curve_in_use(setup, display) is False:
        return 'display tone-maps'
    gamma = (video_params or {}).get('gamma')
    if gamma and gamma not in HDR_GAMMAS:
        return 'SDR video'
    return ''


def not_used(reason):
    """The one form a value takes when its setting does nothing now (design 10):
    the reason first, short enough for the value column."""
    return f'Not used · {reason}'


NO_HDR10PLUS = 'no HDR10+ in this file'


def hdr10plus_missing(setup, video_params=None):
    """ST 2094-40 is chosen for an HDR video without HDR10+ scene data: its
    HDR10+ curve cannot apply (libplacebo then runs its plain knee curve on the
    peak it has), and the menu says so instead of implying it does."""
    params = video_params or {}
    return (setup.tone_curve == 'st2094-40' and params.get('gamma') in HDR_GAMMAS
            and not has_hdr10plus(params))


def auto_name(metadata=None):
    """The name of the curve Auto uses for the video's `metadata` (display_output.mpv_curve): 'BT.2390'."""
    return TONE_CURVES[AUTO_CURVES.get(metadata, AUTO_CURVE)]


def curve_value(setup, display=None, video_params=None, metadata=None):
    """The Tone curve row: 'Auto · BT.2390' (`metadata`: what the video's tone mapping follows,
    DisplayIntegration.tone_source), 'Hable', 'Not used · SDR video', 'ST 2094-40 · no HDR10+ in this file'."""
    unused = tone_unused(setup, display, video_params)
    if unused:
        return not_used(unused)
    if setup.tone_curve not in TONE_CURVES or setup.tone_curve == 'auto':
        return f'Auto · {auto_name(metadata)}'
    if hdr10plus_missing(setup, video_params):
        return f'{TONE_CURVES[setup.tone_curve]} · {NO_HDR10PLUS}'
    return TONE_CURVES[setup.tone_curve]


def rpu_applied(window):
    """The open video's Dolby Vision metadata (RPU) reaches libplacebo: its frames carry
    one (DisplayIntegration.rpu) and "Apply Dolby Vision metadata" is on, or profile 5,
    which has no base layer and always keeps it."""
    display = getattr(window, 'display', None)
    return bool(display is not None and window.loaded and display.rpu_applied())


def peak_detect_value(setup, display=None, video_params=None, loaded=False, dolby_vision=False):
    """Dynamic peak detection: on is mpv's hdr-compute-peak=auto, which gpu-next
    always enables; libplacebo then measures every frame of an HDR video it
    tone-maps (its "peak detection" pass, verified in vo-passes) and skips SDR
    video; the peak is the frame's 99.995th percentile (display_output.PEAK_PERCENTILE).
    '' when off or nothing is open.

    libplacebo skips the measurement when the frame already carries CIE Y
    brightness (`hdr.avg_pq_y`; renderer.c hdr_update_peak in the bundled
    libplacebo v7.360.0-132-gc42968d, "DV metadata already present"):
    - Dolby Vision: the RPU's L1 while the RPU is applied (`dolby_vision`,
      rpu_applied). With the RPU off mpv clears it from the frame it renders
      and the measurement runs; video-params (the decoder's metadata, before
      the format filter) still lists it then, so avg-pq-y there alone does not
      mean Dolby Vision.
    - HDR10+: libplacebo derives it from the HDR10+ percentiles (the usual
      9-percentile distribution); mpv then lists avg-pq-y in video-params
      besides the scene-max-* fields.
    Verified on real files: a peak-detection pass
    runs for HDR10 and for Dolby Vision with the RPU off, none for Dolby
    Vision with the RPU on or for HDR10+."""
    if not setup.tone_peak_detect or not loaded:
        return ''
    params = video_params or {}
    unused = tone_unused(setup, display, params)
    if unused:
        return not_used(unused)
    if dolby_vision:
        return not_used('Dolby Vision')
    if has_hdr10plus(params) and (params.get('avg-pq-y') or setup.tone_curve == 'st2094-40'):
        return not_used('HDR10+ metadata')
    return 'Measuring' if params.get('gamma') in HDR_GAMMAS else ''


PEAK_DETECT_TIPS = {
    'Not used · Dolby Vision': "The Dolby Vision metadata gives each scene's brightness, so nothing is measured.",
    'Not used · HDR10+ metadata': "The HDR10+ metadata gives each scene's brightness, so nothing is measured.",
    'Measuring': 'Measures the brightness of every frame to fit its highlights.',
}


def contrast_label(value):
    return CONTRAST_RECOVERY.get(value, f'{value:g}')


def tone_summary(setup):
    """'BT.2390 · peak detection on · contrast recovery 0.3' (the message on a
    change). The settings only: whether the curve follows Dolby Vision, HDR10+,
    the measured peak or static metadata depends on the file
    (picture_status.tone_metadata, in the I overlay)."""
    parts = [TONE_CURVES.get(setup.tone_curve, 'Auto')]
    parts.append('peak detection on' if setup.tone_peak_detect else 'peak detection off')
    if setup.tone_contrast:
        parts.append(f'contrast recovery {contrast_label(setup.tone_contrast)}')
    return ' · '.join(parts)
