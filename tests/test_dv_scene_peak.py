# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The current Dolby Vision scene's brightness in the I overlay.

For a film mastered far above the output peak whose scene peaks stay below it, the overlay read
"Tone mapping: not needed · nothing above the output peak" scene after scene. On a Dolby Vision 8.1 stream
mastered at 4000 nits whose L1 peaks stay at about 450-500 nits, on a 1000-nit output: libplacebo
fits the curve to each frame's L1 peak, which is below the output's, so the frame has no tone-map
pass, and the line took that as the static 4000-nit source fitting. The values below are made
up in mpv's form; the pass lists are mpv's (tests/test_dv_scene_peak_mpv.py reads them live)."""
import pytest

from luxacris import picture_status as ps
from luxacris.display_output import input_summary
from luxacris.display_probe import DisplayInfo
from test_local_player import load, make_window, media, no_display_probe, qapp  # noqa: F401

# scene_line without `tone` (the line above it) is the form under a Tone mapping line that names no L1:
# 'Scene peak: 500 nits (Dolby Vision L1)'; the overlay passes its line (test_the_l1_is_named_once_...).
DV81 = {'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'limited', 'colormatrix': 'dolbyvision',
            'max-luma': 4000.0, 'min-luma': 0.005, 'max-cll': 600.0, 'max-fall': 400.0,
            'avg-pq-y': 0.25, 'max-pq-y': 0.676679, 'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160}
TARGET = {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1000.0, 'min-luma': 0.005}
TARGET_400 = {**TARGET, 'max-luma': 400.0}
CURVE = 'Auto · Spline · dynamic: Dolby Vision (L1)'
# vo-passes of a frame at 3200×1800 on a 1000-nit and a 400-nit PQ output (Direct3D 11, d3d11va)
FITS = ['map frame (hwdec)', 'color decoding, reshaping', 'ortho (vert) downscaling (mitchell)',
        'ortho (horiz) downscaling (mitchell), gamut map (perceptual), color encoding, dithering (10 bits)',
        'overlay, color decoding, colorspace conversion, color encoding']
MAPS = ['map frame (hwdec)', 'color decoding, reshaping', 'ortho (vert) downscaling (mitchell)',
        'ortho (horiz) downscaling (mitchell), spline tone map (500 -> 400), gamut map (perceptual), color encoding, '
        'dithering (10 bits)']
# paused, just after a seek: the last pass ends at the gamut map, without 'color encoding'
SEEK_FITS = FITS[:3] + ['ortho (horiz) downscaling (mitchell), gamut map (perceptual)']


def test_pq_signal_values_decode_to_nits():
    assert ps.pq_nits(1.0) == pytest.approx(10000)
    assert ps.pq_nits(0.508078) == pytest.approx(100, abs=0.05)     # ST 2084: 100 nits
    assert ps.pq_nits(0.751827) == pytest.approx(1000, abs=0.5)
    assert ps.pq_nits(0) == 0 and ps.pq_nits(None) == 0
    # The 8.1 film's L1 (max_pq / 4095): libplacebo's pass maps exactly these peaks
    assert round(ps.pq_nits(0.676679)) == 500 and round(ps.pq_nits(0.665201)) == 450
    assert ps.scene_peak(DV81) == pytest.approx(500.4, abs=0.1)
    assert ps.scene_peak({'gamma': 'pq'}) == 0


def test_a_scene_below_the_target_fits_and_keeps_its_metadata():
    """The reported bug: not "not needed" for the film, but the curve and what drives it named, and the
    scene line without "tone mapped"; the static and scene peaks are each shown apart."""
    for passes in (FITS, SEEK_FITS):
        assert ps.tone_line(DV81, TARGET, 'player', CURVE, True, passes) == (
            'Tone mapping: player · Auto · Spline · dynamic: Dolby Vision (L1)')
        assert ps.scene_line(DV81, TARGET, 'player', True, passes) == 'Scene peak: 500 nits (Dolby Vision L1)'
    assert input_summary(DV81, {'dolby-vision-profile': 8, 'dolby-vision-level': 6}).endswith(
        'limited · mastered at 4000 nits · MaxCLL 600 nits')


def test_a_scene_above_the_target_says_it_is_tone_mapped_beside_its_l1_peak():
    """The Tone mapping line names the curve; the scene line says this scene is tone mapped, and to what."""
    assert ps.tone_line(DV81, TARGET_400, 'player', CURVE, True, MAPS) == (
        'Tone mapping: player · Auto · Spline · dynamic: Dolby Vision (L1)')
    assert ps.scene_line(DV81, TARGET_400, 'player', True, MAPS) == (
        'Scene peak: 500 nits (Dolby Vision L1) · tone mapped to HDR 400 nits')
    assert ps.scene_line(DV81, TARGET_400, 'player', True) == 'Scene peak: 500 nits (Dolby Vision L1)'
    # the rendered frame may trail the decoder's, or Offsets (L3) lift libplacebo's peak: a peak apart
    # from the L1's is named
    later = {**DV81, 'max-pq-y': 0.669841}
    behind = [MAPS[0], MAPS[1], MAPS[2], MAPS[3].replace('500 -> 400', '450 -> 400')]
    assert ps.scene_line(later, TARGET_400, 'player', True, behind) == (
        'Scene peak: 470 nits (Dolby Vision L1) · tone mapped 450 → HDR 400 nits')
    near = [MAPS[0], MAPS[1], MAPS[2], MAPS[3].replace('500 -> 400', '465 -> 400')]
    assert ps.scene_line(later, TARGET_400, 'player', True, near).endswith('tone mapped to HDR 400 nits')
    # before the output's target is known: the pass's target, without the output's kind
    assert ps.scene_line(DV81, None, 'player', True, MAPS) == (
        'Scene peak: 500 nits (Dolby Vision L1) · tone mapped to 400 nits')


def test_dolby_vision_without_an_l1_peak_keeps_the_mapping_on_the_tone_line():
    """No scene line without an L1 peak: the Tone mapping line keeps libplacebo's mapping."""
    no_l1 = {**DV81, 'max-pq-y': 0}
    assert ps.scene_line(no_l1, TARGET_400, 'player', True, MAPS) == ''
    assert ps.tone_line(no_l1, TARGET_400, 'player', CURVE, True, MAPS) == f'Tone mapping: player · {CURVE} · maps 500 nits → output'


def test_a_per_scene_peak_not_read_yet_is_not_shown_as_fitting():
    """On an HDR output a scene that fits names the curve alone; before the passes are read a measured or
    HDR10+ peak says "mapping pending", not the same text."""
    hdr10 = {k: v for k, v in DV81.items() if k not in ('colormatrix', 'avg-pq-y', 'max-pq-y', 'max-cll', 'max-fall')}
    curve = 'Spline · measured peak'
    measured = ['color decoding, peak detection', 'gamut map (perceptual), color encoding']
    fits = ps.tone_line(hdr10, TARGET_400, 'player', curve, False, measured)
    pending = ps.tone_line(hdr10, TARGET_400, 'player', curve, False)
    assert fits == 'Tone mapping: player · Spline · measured peak'
    assert pending == 'Tone mapping: player · Spline · measured peak · mapping pending'


def test_the_scene_line_names_the_trim_in_use():
    """--hdr-trims: libplacebo's tone-map pass names the trim and the title's trims it comes from; the overlay
    says which metadata it uses, and the trim's nits only where nothing else on it gives them."""
    trims = [*MAPS[:3], MAPS[3].replace('(500 -> 400), ', '(500 -> 400), trim for 400 nits (the 100 and 600-nit '
                                                         'trims), ')]
    assert ps.trim_label(trims) == 'trim for 400 nits (100 and 600-nit metadata)'
    assert ps.scene_line(DV81, TARGET_400, 'player', True, trims) == (
        'Scene peak: 500 nits (Dolby Vision L1) · tone mapped to HDR 400 nits · trim (100 and 600-nit metadata)')
    for text, said in (('the 100-nit trim', '100-nit metadata'),
                       ('none below the 4000-nit master', 'no trim below the 4000-nit master'),
                       ('the 1000-nit trim and none at the 4000-nit master', '1000-nit metadata on the 4000-nit master'),
                       ('the 600 and 1000-nit trims', '600 and 1000-nit metadata')):
        assert ps.trim_label([f'spline tone map (500 -> 400), trim for 400 nits ({text}), gamut map']) == (
            f'trim for 400 nits ({said})')
    # a single trim of the trim's own nits gives them; the pass rounds to three digits, the Output line not
    assert ps.trim_label(['trim for 100 nits (the 100-nit trim)']) == 'trim (100-nit metadata)'
    pass_1500 = ['trim for 1500 nits (the 1000-nit trim and none at the 4000-nit master)']
    assert ps.trim_label(pass_1500, {**TARGET, 'max-luma': 1499.0}) == 'trim (1000-nit metadata on the 4000-nit master)'
    assert ps.trim_label(pass_1500, {**TARGET, 'max-luma': 1400.0}).startswith('trim for 1500 nits')
    assert ps.trim_label(['trim for 1010 nits (the 1000-nit trim)'], {**TARGET, 'max-luma': 1005.0}) == (
        'trim (1000-nit metadata)')        # libplacebo rounds half away from zero
    sdr = {'gamma': 'bt.1886', 'max-luma': 203.0}
    assert ps.trim_label(['trim for 100 nits (the 100-nit trim and none at the 4000-nit master)'], sdr) == (
        'trim for 100 nits (100-nit metadata on the 4000-nit master)')
    assert ps.trim_label(MAPS) == '' and ps.trim_label(None) == ''
    assert ps.scene_line(DV81, TARGET_400, 'player', True, MAPS) == (
        'Scene peak: 500 nits (Dolby Vision L1) · tone mapped to HDR 400 nits')


def test_equal_pass_peaks_say_the_scene_fits():
    """A pass that keeps the peak (libplacebo raised the scene's to the output's) moves only the black point:
    nothing is tone mapped."""
    black = FITS[:3] + ['ortho (horiz) downscaling (mitchell), spline tone map (1000 -> 1000), gamut map (perceptual), '
                        'color encoding']
    assert ps.tone_line(DV81, {**TARGET, 'min-luma': 0.01}, 'player', CURVE, True, black) == (
        'Tone mapping: player · Auto · Spline · dynamic: Dolby Vision (L1) · black level only (0.01 nits)')
    assert ps.scene_line(DV81, TARGET, 'player', True, black) == 'Scene peak: 500 nits (Dolby Vision L1)'


def test_a_trim_on_a_scene_that_fits_is_not_tone_mapping():
    """With a trim, libplacebo's pass keeps the scene's own peak ('548 -> 548') and applies the trim after the
    curve: nothing is tone mapped, and the pass is there for the trim, not the black level alone (mpv's pass
    list, tests/test_dv_scene_peak_mpv.py)."""
    trim = FITS[:3] + ['ortho (horiz) downscaling (mitchell), st2094-10 tone map (548 -> 548), trim for 1000 nits '
                       '(the 100-nit trim and none at the 4000-nit master), gamut map (perceptual), color encoding']
    assert ps.tone_line(DV81, TARGET, 'player', CURVE, True, trim) == (
        'Tone mapping: player · Auto · Spline · dynamic: Dolby Vision (L1)')
    assert ps.scene_line(DV81, TARGET, 'player', True, trim) == (
        'Scene peak: 500 nits (Dolby Vision L1) · trim (100-nit metadata on the 4000-nit master)')
    # before the output's target is known the same
    assert ps.tone_line(DV81, None, 'player', CURVE, True, trim) == (
        'Tone mapping: player · Auto · Spline · dynamic: Dolby Vision (L1)')


@pytest.mark.parametrize('passes, reason', [
    (['upload frame', 'merging planes'], 'passes not recognised'),         # no colour stage named
    ([], 'passes not recognised'),
    (FITS[:3] + ['ortho (horiz) downscaling (mitchell), spline tone map (500 → 400), color encoding'],
     'passes not recognised'),                                              # a tone map in a form not read
    ([f'user shader pass {i}' for i in range(ps.VO_PASSES_MAX - 2)] + FITS[:2], 'pass list cut off'),
])
def test_a_missing_tone_pass_proves_nothing_in_a_list_that_cannot_show_it(passes, reason):
    assert ps.tone_pass_unknown(passes) == reason
    line = ps.tone_line(DV81, TARGET, 'player', CURVE, True, passes)
    assert line == f'Tone mapping: player · Auto · Spline · dynamic: Dolby Vision (L1) · mapping unknown ({reason})'
    assert 'not needed' not in line and 'fits' not in line
    # the scene's L1 peak is metadata: known either way; the line above names the L1
    assert ps.scene_line(DV81, TARGET, 'player', True, passes, line) == 'Scene peak: 500 nits'


def test_a_full_list_that_shows_the_colour_output_answers():
    """mpv cuts the list at VO_PASSES_MAX passes; the tone map is in or before the output pass, so a full
    list that still names the output stage shows it (here: none, the scene fits)."""
    full = [f'user shader pass {i}' for i in range(ps.VO_PASSES_MAX - len(FITS))] + FITS
    assert len(full) == ps.VO_PASSES_MAX and ps.tone_pass_unknown(full) == ''
    assert ps.tone_line(DV81, TARGET, 'player', CURVE, True, full) == f'Tone mapping: player · {CURVE}'


def test_before_the_passes_are_read_nothing_is_concluded():
    assert ps.tone_pass_unknown(None) == 'not read yet'
    pending = ps.tone_line(DV81, TARGET, 'player', CURVE, True, None)
    assert pending == 'Tone mapping: player · Auto · Spline · dynamic: Dolby Vision (L1) · mapping pending'
    assert ps.scene_line(DV81, TARGET, 'player', True, None, pending) == 'Scene peak: 500 nits'


def test_with_the_rpu_off_the_decoders_l1_is_not_the_scene_peak():
    """Base layer: video-params keeps the decoder's L1, but libplacebo does not get it (it measures)."""
    assert ps.scene_line(DV81, TARGET, 'player', False) == ''
    measured = ['map frame (hwdec)', 'color decoding, peak detection',
                'spline tone map (900 -> 1000), gamut map (perceptual), color encoding']
    line = ps.tone_line(DV81, TARGET, 'player', 'Auto · Spline · measured peak', False, measured)
    assert line == 'Tone mapping: player · Auto · Spline · measured peak · black level only (0.005 nits)'
    # no pass while measuring: this scene fits, the 4000-nit film is not said to
    nothing = ['map frame (hwdec)', 'color decoding, peak detection', 'gamut map (perceptual), color encoding']
    assert ps.tone_line(DV81, TARGET, 'player', 'Auto · Spline · measured peak', False, nothing) == (
        'Tone mapping: player · Auto · Spline · measured peak')
    # static HDR10 with no pass: the static peak decides, as before; with MaxCLL that is MaxCLL
    # (the player's libplacebo maps from it, libplacebo-0006), which fits the output
    static = {k: v for k, v in DV81.items() if k not in ('colormatrix', 'avg-pq-y', 'max-pq-y', 'max-cll', 'max-fall')}
    assert ps.tone_line(static, TARGET, 'player', 'Spline', False, FITS) == (
        'Tone mapping: not needed · nothing above the output peak')
    static_cll = {k: v for k, v in DV81.items() if k not in ('colormatrix', 'avg-pq-y', 'max-pq-y')}
    assert ps.tone_line(static_cll, TARGET, 'player', 'Spline', False, FITS) == (
        'Tone mapping: not needed · 600 nits fit the output')


def test_the_output_peak_is_named_only_where_the_output_line_does_not_give_it():
    """The Output line gives an HDR output's peak; the Processing lines call it "the output". An SDR output's
    line has no peak (203 nits is the SDR white the player maps to), nor has a target not known yet: there the
    numbers stay. A pass or trim for another peak than the target's keeps its own."""
    sdr = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 203.0}
    assert ps.output_names(TARGET) and ps.output_names(TARGET, 1000.3) and not ps.output_names(TARGET, 600)
    assert not ps.output_names(sdr) and not ps.output_names(None) and not ps.output_names({'gamma': 'pq'})
    maps = [*MAPS[:3], MAPS[3].replace('500 -> 400', '500 -> 203')]
    assert ps.tone_line(DV81, sdr, 'player', CURVE, True, maps) == f'Tone mapping: player · {CURVE}'
    assert ps.scene_line(DV81, sdr, 'player', True, maps) == (
        'Scene peak: 500 nits (Dolby Vision L1) · tone mapped to SDR 203 nits')
    assert ps.scene_line(DV81, sdr, 'player', True, FITS) == 'Scene peak: 500 nits (Dolby Vision L1)'
    trim = ['spline tone map (500 -> 203), trim for 100 nits (the 100-nit trim), gamut map']
    assert ps.scene_line(DV81, sdr, 'player', True, trim) == (
        'Scene peak: 500 nits (Dolby Vision L1) · tone mapped to SDR 203 nits · trim (100-nit metadata)')
    # a manual peak the display maps after: the player's own mapping, then to the output
    also = [*MAPS[:3], MAPS[3].replace('500 -> 400', '1200 -> 400')]
    assert ps.tone_line(DV81, TARGET_400, 'display', CURVE, False, also) == (
        'Tone mapping: display · HDR10 metadata · player also maps 1200 nits → output')
    static = {k: v for k, v in DV81.items() if k not in ('colormatrix', 'avg-pq-y', 'max-pq-y')}
    assert ps.tone_line(static, TARGET_400, 'player', 'BT.2390', False, MAPS) == (
        'Tone mapping: player · BT.2390 · 500 nits → output')
    # on an HDR output, a pass or trim for another peak than the target's keeps its own numbers
    other = [*MAPS[:3], MAPS[3].replace('500 -> 400', '1500 -> 800')]
    assert ps.scene_line(DV81, TARGET, 'player', True, other) == (
        'Scene peak: 500 nits (Dolby Vision L1) · tone mapped 1500 → HDR 800 nits')
    static_other = {k: v for k, v in DV81.items() if k not in ('colormatrix', 'avg-pq-y', 'max-pq-y')}
    assert ps.tone_line(static_other, TARGET, 'player', 'Spline', False, other).endswith('1500 → 800 nits')
    trim_400 = [*MAPS[:3], MAPS[3].replace('(500 -> 400), ', '(500 -> 400), trim for 400 nits (the 100-nit trim), ')]
    assert ps.scene_line(DV81, TARGET, 'player', True, trim_400) == (
        'Scene peak: 500 nits (Dolby Vision L1) · tone mapped to HDR 400 nits · trim for 400 nits (100-nit metadata)')
    # a per-scene peak not known before the passes: pending, not the curve alone (a scene that fits)
    measured = {k: v for k, v in static.items() if k not in ('max-cll', 'max-fall')}
    assert ps.tone_line(measured, TARGET_400, 'player', 'Spline · measured peak', False) == (
        'Tone mapping: player · Spline · measured peak · mapping pending')
    assert ps.tone_line(measured, {**TARGET_400, 'gamma': 'bt.1886'}, 'player', 'Spline · measured peak',
                        False) == 'Tone mapping: player · Spline · measured peak · source → 400 nits'


def test_display_mapping_shows_the_scene_peak_only():
    assert ps.scene_line(DV81, TARGET, 'display', True) == 'Scene peak: 500 nits (Dolby Vision L1)'
    # the display maps: the Tone mapping line names no L1, so the scene line says where its peak is from
    display = ps.tone_line(DV81, TARGET, 'display-dynamic', CURVE, True)
    assert ps.scene_line(DV81, TARGET, 'display', True, tone=display) == 'Scene peak: 500 nits (Dolby Vision L1)'
    assert ps.scene_line({**DV81, 'gamma': 'bt.1886'}, TARGET, 'player', True) == ''


def test_the_scene_line_does_not_repeat_the_l1_the_tone_line_names():
    tone = ps.tone_line(DV81, TARGET_400, 'player', CURVE, True, MAPS)
    assert ps.DV_METADATA in tone
    assert ps.scene_line(DV81, TARGET_400, 'player', True, MAPS, tone) == (
        'Scene peak: 500 nits · tone mapped to HDR 400 nits')
    clip = ps.tone_line(DV81, TARGET_400, 'player', 'Clip · Clip ignores the metadata', True, MAPS)
    assert ps.scene_line(DV81, TARGET_400, 'player', True, MAPS, clip).startswith(
        'Scene peak: 500 nits (Dolby Vision L1)')


TARGETS = {'hdr 1000': TARGET, 'hdr 400': TARGET_400, 'sdr': {**TARGET, 'gamma': 'bt.1886', 'max-luma': 203.0},
           'none': None}
PASS_LISTS = {'not read': None, 'fits': FITS, 'maps': MAPS, 'empty': [],
              'trim': FITS[:3] + ['ortho (horiz) downscaling (mitchell), spline tone map (500 -> 500, trim for 1000 '
                                  'nits (the 1000-nit trim)), color encoding'],
              'cut off': [f'user shader pass {i}' for i in range(ps.VO_PASSES_MAX - 2)] + FITS[:2]}


@pytest.mark.parametrize('mapper', ['player', 'display', 'display-dynamic'])
@pytest.mark.parametrize('target', TARGETS)
@pytest.mark.parametrize('passes', PASS_LISTS)
@pytest.mark.parametrize('curve', ['spline', 'st2094-10', 'st2094-40', 'clip'])
@pytest.mark.parametrize('source', ['dv', 'dv + hdr10+'])
def test_the_l1_is_named_once_under_tone_mapping(mapper, target, passes, curve, source):
    """The Tone mapping line and the Scene peak line under it name the Dolby Vision L1 once, whatever the
    state (who maps, the output, the passes read, the curve, HDR10+ with it). The curve's part is built as
    the overlay builds it (DisplayIntegration.tone_line): its name, then tone_metadata."""
    run = PASS_LISTS[passes]
    params = DV81 if source == 'dv' else {**DV81, 'scene-max-r': 900.0, 'scene-max-g': 900.0, 'scene-max-b': 900.0}
    name = {'spline': 'Auto · Spline', 'st2094-10': 'Auto · ST 2094-10', 'st2094-40': 'ST 2094-40',
            'clip': 'Clip'}[curve]
    summary = ' · '.join(p for p in (name, ps.tone_metadata(params, run, curve, True)) if p)
    tone = ps.tone_line(params, TARGETS[target], mapper, summary, True, run)
    scene = ps.scene_line(params, TARGETS[target], 'player' if mapper == 'player' else 'display', True, run, tone)
    assert scene.startswith('Scene peak: 500 nits'), scene
    assert (tone + '\n' + scene).count('L1') == 1, (tone, scene)


def test_the_overlay_shows_the_scene_under_tone_mapping_while_the_rpu_is_applied(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    dv = [{'type': 'video', 'id': 1, 'codec': 'hevc', 'selected': True, 'dolby-vision-profile': 8,
           'dolby-vision-level': 6, 'demux-w': 3840, 'demux-h': 2160}]
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=dv)
        window.set_display_setup(mode='hdr10', peak=1000)
        assert window.display.scene_line() == ''        # no decoded frame yet: no L1 to show
        for name, data in (('video-params', DV81), ('video-target-params', TARGET)):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        window.display.passes = FITS
        assert window.display.rpu() == 'applied'
        tone = 'Tone mapping: player · Auto · ST 2094-10 · dynamic: Dolby Vision (L1)'
        scene = 'Scene peak: 500 nits'      # the Tone mapping line above names the L1: not said twice
        lines = window.processing_lines(window.display.tone_line(), window.display.gamut_line(),
                                        window.display.scene_line())
        assert tone in lines and lines[lines.index(tone) + 1] == ps.INDENT + scene
        text = '\n'.join(window.info_lines())
        assert ps.INDENT + scene + '\n' in text and 'mastered at 4000 nits' in text
        assert text.count('Dolby Vision (L1)') == 1 and 'Dolby Vision L1' not in text, text
        # the output's peak once (not once per line): on the Output line; the Display line
        # leaves out the display's peak where it is the target's, and keeps another one
        window.display.info = DisplayInfo(name='TV', hdr_enabled=True, hdr_supported=True, max_nits=1000.0)
        text = '\n'.join(window.info_lines())
        assert text.count('1000') == 1 and 'Output: HDR10 · PQ BT.2020 · 1000 nits' in text, text
        assert ps.INDENT + 'Display: TV · HDR on\n' in text, text
        assert 'reported by Windows' not in text, text
        window.display.info = DisplayInfo(name='TV', hdr_enabled=True, hdr_supported=True, max_nits=1500.0)
        assert 'Display: TV · HDR on · 1500 nits peak · reported by Windows' in '\n'.join(window.info_lines())
        # not loaded (the renderer lost; the target kept): no Output line, so the Tone mapping line does not
        # call the kept target "the output" (the Scene peak line shows only for a loaded file's decoded frame)
        window.loaded = False
        assert window.display.tone_line() == 'Tone mapping: player · Auto · ST 2094-10 · dynamic: Dolby Vision (L1)'
        assert window.display.output_target() == {} and window.display.target
        window.loaded = True
        # the next scene (the frame's own L1): the line follows it
        window._event({'event': 'property-change', 'name': 'video-params', 'data': {**DV81, 'max-pq-y': 0.665201}})
        assert window.display.scene_line().startswith('Scene peak: 450 nits')
        # Base layer: the decoder still reports the L1, the overlay does not show it as the scene's
        window.set_display_setup(dolby_vision=False)
        assert window.display.rpu() == 'off' and window.display.scene_line() == ''
        assert 'Scene peak' not in '\n'.join(window.info_lines())
    finally:
        window.close()
