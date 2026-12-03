# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""HDR / Dolby Vision display output mapping (pure; no mpv, no windows)."""
import struct
import sys

import pytest

from luxacris import display_probe
from luxacris.display_output import (DV_OUTPUT_REASON, MPV_DEFAULTS, OUTPUT_MODES, RANGES,
                                  TONE_MAPPERS, DisplaySetup, display_arguments, display_properties,
                                  display_summary, dolby_vision_output_supported, dump_display, filter_commands,
                                  hdr_output, input_summary, load_display, output_modes, output_summary,
                                  video_filter)
from luxacris.display_probe import Calibration, DisplayInfo, display_info, read_calibration

PRIMS = (0.680, 0.320, 0.265, 0.690, 0.150, 0.060, 0.3127, 0.3290)
SDR_DISPLAY = DisplayInfo(name='TV', device=r'\\.\DISPLAY1', hdr_enabled=False, hdr_supported=True,
                          advanced_color=False, max_nits=1200.0, min_nits=0.01, max_full_frame_nits=500.0,
                          primaries=PRIMS)
CALIBRATED = DisplayInfo(name='TV', device=r'\\.\DISPLAY1', hdr_enabled=False, hdr_supported=True,
                         max_nits=1200.0, min_nits=0.01, primaries=PRIMS, calibrated=True,
                         profile_name='Display.icc', calibration=Calibration(1000.0, 0.0, 1000.0, True, True))
HDR_DISPLAY = DisplayInfo(name='TV', hdr_enabled=True, hdr_supported=True, advanced_color=True,
                          max_nits=1050.0, min_nits=0.005, primaries=PRIMS)
P3_TARGET = {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1000.0,
             'prim-red-x': 0.675, 'prim-red-y': 0.322, 'prim-green-x': 0.265, 'prim-green-y': 0.69,
             'prim-blue-x': 0.15, 'prim-blue-y': 0.06, 'prim-white-x': 0.3127, 'prim-white-y': 0.329}
HDR10_IN = {'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'limited', 'max-cll': 1000.0,
            'max-luma': 1000.0, 'min-luma': 0.005}


def test_defaults_leave_mpv_untouched_but_the_peak_percentile():
    setup = DisplaySetup()
    # the measured peak is the 99.995th percentile, not mpv's brightest pixel (display_output.PEAK_PERCENTILE)
    assert display_arguments(setup) == ['--hdr-peak-percentile=99.995']
    assert display_arguments(setup, SDR_DISPLAY) == ['--hdr-peak-percentile=99.995']
    # On an HDR output text subtitles get their own white (203 nits, not mpv's
    # auto, which takes the Windows SDR white)
    assert display_arguments(setup, HDR_DISPLAY) == ['--hdr-peak-percentile=99.995', '--sub-hdr-peak=203']
    assert video_filter(setup) == ''
    props = display_properties(setup)
    assert props == {**MPV_DEFAULTS, 'target-gamut': 'bt.2020', 'hdr-peak-percentile': 99.995}


@pytest.mark.parametrize('mode', OUTPUT_MODES)
@pytest.mark.parametrize('tone_mapper', TONE_MAPPERS)
@pytest.mark.parametrize('display', [None, SDR_DISPLAY, HDR_DISPLAY, CALIBRATED])
def test_every_combination_sets_every_key(mode, tone_mapper, display):
    setup = DisplaySetup(mode=mode, tone_mapper=tone_mapper, peak=800, output_range='limited')
    props = display_properties(setup, display)
    assert set(props) == set(MPV_DEFAULTS)
    assert props['target-gamut'] != ''              # mpv rejects '' at runtime
    assert props['target-gamut'] != 'auto'          # 'auto' would mean a BT.709 gamut
    for argument in display_arguments(setup, display):
        key, value = argument[2:].split('=', 1)
        assert key == 'vf-append' or str(props[key]).lower() in (value, value.replace('yes', 'true'))


def test_auto_follows_the_display():
    props = display_properties(DisplaySetup(), HDR_DISPLAY)
    assert props['target-colorspace-hint'] == 'auto'
    assert (props['target-trc'], props['target-prim'], props['target-peak']) == ('auto', 'auto', 'auto')
    # Reset value for the gamut is the display's own primaries: what mpv uses.
    assert props['target-gamut'] == '0.68,0.32,0.265,0.69,0.15,0.06,0.3127,0.329'
    assert hdr_output(DisplaySetup(), HDR_DISPLAY) is True
    assert hdr_output(DisplaySetup(), SDR_DISPLAY) is False
    assert hdr_output(DisplaySetup(), None) is None


@pytest.mark.parametrize('tone_mapper, hint_mode', [('player', 'target'), ('display', 'source'),
                                                    ('display-dynamic', 'source-dynamic')])
def test_tone_mapper_maps_to_hint_mode_for_hdr_output(tone_mapper, hint_mode):
    setup = DisplaySetup(tone_mapper=tone_mapper)
    assert display_properties(setup, HDR_DISPLAY)['target-colorspace-hint-mode'] == hint_mode
    for mode in ('hdr10', 'hdr-p3'):
        for display in (None, SDR_DISPLAY, HDR_DISPLAY):
            props = display_properties(DisplaySetup(mode=mode, tone_mapper=tone_mapper), display)
            assert props['target-colorspace-hint-mode'] == hint_mode
    # Never push the PQ source onto an SDR (or unknown) desktop in Auto/SDR.
    assert display_properties(setup, SDR_DISPLAY)['target-colorspace-hint-mode'] == 'target'
    assert display_properties(setup, None)['target-colorspace-hint-mode'] == 'target'
    assert display_properties(DisplaySetup(mode='sdr', tone_mapper=tone_mapper), HDR_DISPLAY)[
        'target-colorspace-hint-mode'] == 'target'


def test_hdr10_and_p3_force_pq_in_bt2020():
    hdr10 = display_properties(DisplaySetup(mode='hdr10'), HDR_DISPLAY)
    assert (hdr10['target-colorspace-hint'], hdr10['target-trc'], hdr10['target-prim'],
            hdr10['target-gamut']) == ('yes', 'pq', 'bt.2020', 'bt.2020')
    assert hdr10['target-peak'] == 'auto'        # mpv reads the (calibrated) DXGI peak in HDR mode
    p3 = display_properties(DisplaySetup(mode='hdr-p3'), HDR_DISPLAY)
    assert (p3['target-trc'], p3['target-prim'], p3['target-gamut']) == ('pq', 'bt.2020', 'display-p3')
    assert display_arguments(DisplaySetup(mode='hdr-p3')) == [
        '--target-colorspace-hint=yes', '--target-trc=pq', '--target-prim=bt.2020', '--target-gamut=display-p3',
        '--hdr-peak-percentile=99.995', '--sub-hdr-peak=203']
    assert '--target-gamut=bt.2020' in display_arguments(DisplaySetup(mode='hdr10'))


def test_sdr_mode_disables_the_hint():
    props = display_properties(DisplaySetup(mode='sdr', peak=600), HDR_DISPLAY)
    assert props['target-colorspace-hint'] == 'no'
    assert (props['target-trc'], props['target-prim'], props['target-peak']) == ('auto', 'auto', 'auto')
    assert display_arguments(DisplaySetup(mode='sdr')) == ['--target-colorspace-hint=no', '--hdr-peak-percentile=99.995']


def test_forced_hdr_on_sdr_desktop_tone_maps_to_the_calibrated_display():
    props = display_properties(DisplaySetup(mode='hdr10'), CALIBRATED)
    assert props['target-peak'] == 1000           # MHC2 value, not the EDID 1200
    assert props['target-contrast'] == 'inf'      # calibrated black is 0 nits
    props = display_properties(DisplaySetup(mode='hdr-p3'), SDR_DISPLAY)
    assert props['target-peak'] == 1200 and props['target-contrast'] == 120000
    props = display_properties(DisplaySetup(mode='hdr10', peak=700), SDR_DISPLAY)
    assert props['target-peak'] == 700 and props['target-contrast'] == 70000
    # The display tone-maps: pass the source metadata untouched.
    props = display_properties(DisplaySetup(mode='hdr10', tone_mapper='display'), SDR_DISPLAY)
    assert props['target-peak'] == 'auto' and props['target-contrast'] == 'auto'


def test_forced_hdr_takes_a_bare_zero_black_as_unknown():
    import dataclasses
    bare = dataclasses.replace(SDR_DISPLAY, min_nits=0.0)
    props = display_properties(DisplaySetup(mode='hdr10'), bare)
    assert props['target-peak'] == 1200 and props['target-contrast'] == 'auto'


def test_peak_only_for_hdr_output():
    assert display_properties(DisplaySetup(peak=600), HDR_DISPLAY)['target-peak'] == 600
    assert display_properties(DisplaySetup(peak=600), None)['target-peak'] == 600
    assert display_properties(DisplaySetup(peak=600), SDR_DISPLAY)['target-peak'] == 'auto'
    assert display_properties(DisplaySetup(mode='hdr10', peak=600), HDR_DISPLAY)['target-peak'] == 600


@pytest.mark.parametrize('output_range', RANGES)
def test_output_range(output_range):
    props = display_properties(DisplaySetup(output_range=output_range))
    assert props['video-output-levels'] == output_range
    assert (f'--video-output-levels={output_range}' in display_arguments(DisplaySetup(output_range=output_range))) \
        is (output_range != 'auto')


@pytest.mark.parametrize('input_range, dv, el, profile, expected', [
    ('auto', True, True, None, ''),
    ('limited', True, True, None, '@luxacris-display:format:colorlevels=limited'),
    ('full', True, True, 8, '@luxacris-display:format:colorlevels=full'),
    ('auto', False, True, 8, '@luxacris-display:format:dolbyvision=no'),
    ('auto', False, True, 5, ''),                        # profile 5 has no usable base layer
    ('auto', True, False, 7, '@luxacris-display:format:enhancement-layer=no'),
    ('full', False, False, 7, '@luxacris-display:format:colorlevels=full:dolbyvision=no:enhancement-layer=no'),
])
def test_video_filter(input_range, dv, el, profile, expected):
    setup = DisplaySetup(input_range=input_range, dolby_vision=dv, enhancement_layer=el)
    assert video_filter(setup, profile) == expected
    commands = filter_commands(setup, profile)
    assert commands == ([['vf', 'add', expected]] if expected else [['vf', 'remove', '@luxacris-display']])
    arguments = display_arguments(setup, dolby_vision_profile=profile)
    assert (f'--vf-append={expected}' in arguments) is bool(expected)


def test_icc_profile_only_for_classic_sdr_output():
    classic = DisplayInfo(hdr_enabled=False, advanced_color=False, sdr_profile_name='calibrated.icm')
    assert display_properties(DisplaySetup(mode='sdr'), classic)['icc-profile-auto'] is True
    assert display_properties(DisplaySetup(), classic)['icc-profile-auto'] is True
    assert display_properties(DisplaySetup(mode='hdr10'), classic)['icc-profile-auto'] is False
    acm = DisplayInfo(hdr_enabled=False, advanced_color=True, sdr_profile_name='calibrated.icm')
    assert display_properties(DisplaySetup(mode='sdr'), acm)['icc-profile-auto'] is False
    assert display_properties(DisplaySetup(mode='sdr'), SDR_DISPLAY)['icc-profile-auto'] is False
    assert display_properties(DisplaySetup(), HDR_DISPLAY)['icc-profile-auto'] is False
    assert display_properties(DisplaySetup(mode='sdr'))['icc-profile-auto'] is False


def test_dolby_vision_output_is_offered_but_unsupported():
    supported, reason = dolby_vision_output_supported(HDR_DISPLAY)
    assert supported is False and 'Dolby Vision' in reason and 'HDR10' in reason
    rows = {key: (label, enabled, note) for key, label, enabled, note in output_modes(HDR_DISPLAY)}
    assert list(rows) == list(OUTPUT_MODES)
    assert rows['dolby-vision'][1:] == (False, DV_OUTPUT_REASON)
    assert all(rows[key][1] for key in ('auto', 'hdr10', 'hdr-p3', 'sdr'))
    assert rows['auto'][2] == 'HDR (Windows HDR is on)'
    sdr_rows = {key: note for key, _, _, note in output_modes(SDR_DISPLAY)}
    assert "'Use HDR'" in sdr_rows['hdr10'] and sdr_rows['auto'] == 'SDR (Windows HDR is off)'
    no_hdr = {key: note for key, _, _, note in output_modes(DisplayInfo(hdr_enabled=False, hdr_supported=False))}
    assert no_hdr['hdr-p3'] == "This display does not report HDR support"
    # A stored or forced 'dolby-vision' behaves like Auto (player tone mapping).
    assert display_properties(DisplaySetup(mode='dolby-vision'), HDR_DISPLAY) == \
        display_properties(DisplaySetup(), HDR_DISPLAY)
    assert load_display({'mode': 'dolby-vision'}).mode == 'auto'
    assert DV_OUTPUT_REASON in output_summary(P3_TARGET, DisplaySetup(mode='dolby-vision'), HDR_DISPLAY)[1]


@pytest.mark.parametrize('params, track, expected', [
    (HDR10_IN, {'dolby-vision-profile': 8, 'dolby-vision-level': 6},
     'Dolby Vision 8.1 (level 6) · HDR10 base · PQ · BT.2020 · limited · mastered at 1000 nits · MaxCLL 1000 nits'),
    (HDR10_IN, {'dolby-vision-profile': 8},
     'Dolby Vision 8.1 · HDR10 base · PQ · BT.2020 · limited · mastered at 1000 nits · MaxCLL 1000 nits'),
    ({**HDR10_IN, 'colormatrix': 'dolbyvision'}, {'dolby-vision-profile': 5, 'dolby-vision-level': 6},
     'Dolby Vision 5 (IPT) · PQ · BT.2020 · mastered at 1000 nits · MaxCLL 1000 nits'),
    (HDR10_IN, {'dolby-vision-profile': 7, 'dolby-vision-level': 6},
     'Dolby Vision 7 (enhancement layer) (level 6) · HDR10 base · PQ · BT.2020 · limited · mastered at 1000 nits · MaxCLL 1000 nits'),
    ({'gamma': 'hlg', 'primaries': 'bt.2020', 'colorlevels': 'limited'}, {'dolby-vision-profile': 8},
     'Dolby Vision 8.4 · HLG base · BT.2020 · limited'),
    ({**HDR10_IN, 'scene-max-r': 900.0, 'scene-max-g': 950.0, 'scene-max-b': 700.0}, {},
     'HDR10+ · PQ · BT.2020 · limited · mastered at 1000 nits · MaxCLL 1000 nits'),
    ({'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'limited', 'max-luma': 4000.0,
      'prim-red-x': 0.68, 'prim-red-y': 0.32, 'prim-green-x': 0.265, 'prim-green-y': 0.69,
      'prim-blue-x': 0.15, 'prim-blue-y': 0.06, 'prim-white-x': 0.3127, 'prim-white-y': 0.329}, None,
     'HDR10 · PQ · BT.2020 (P3-D65 mastering) · limited · mastered at 4000 nits'),
    ({'gamma': 'hlg', 'primaries': 'bt.2020', 'colorlevels': 'limited'}, {}, 'HLG · BT.2020 · limited'),
    ({'gamma': 'bt.1886', 'primaries': 'bt.709', 'colorlevels': 'limited'}, {}, 'SDR · BT.709 · limited'),
    ({}, None, 'No video'),
])
def test_input_summary(params, track, expected):
    assert input_summary(params, track) == expected


def test_output_summary_pq_p3_sdr():
    pq = {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1050.0}
    short, long = output_summary(pq, DisplaySetup(mode='hdr10'), HDR_DISPLAY, HDR10_IN)
    assert short == 'HDR10 · PQ BT.2020'
    assert 'peak 1050 nits' in long and 'tone mapping: player' in long and 'Warning' not in long
    assert output_summary(P3_TARGET, DisplaySetup(mode='hdr-p3'), HDR_DISPLAY)[0] == 'HDR · P3 in BT.2020'
    sdr = {'gamma': 'gamma2.2', 'primaries': 'bt.709', 'max-luma': 203.0}
    short, long = output_summary(sdr, DisplaySetup(mode='sdr'), HDR_DISPLAY, HDR10_IN)
    assert short == 'SDR · tone-mapped' and 'tone-mapped by the player to 203 nits SDR' in long
    assert output_summary(sdr, DisplaySetup(), None, {'gamma': 'bt.1886'})[0] == 'SDR · BT.709'
    assert output_summary({}, DisplaySetup())[0] == 'No video'
    assert output_summary({'gamma': 'hlg', 'primaries': 'bt.2020'}, DisplaySetup())[0] == 'HDR · HLG'


def test_output_summary_warns_when_hdr_requested_but_sdr():
    sdr = {'gamma': 'gamma2.2', 'primaries': 'bt.709', 'max-luma': 203.0}
    short, long = output_summary(sdr, DisplaySetup(mode='hdr10'), None, HDR10_IN)
    assert short == 'HDR requested · display in SDR'
    assert "turn on 'Use HDR' in Windows display settings" in long
    # mpv does render PQ, but Windows is in SDR mode and clips it.
    pq = {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1000.0}
    short, long = output_summary(pq, DisplaySetup(mode='hdr-p3'), CALIBRATED, HDR10_IN)
    assert short == 'HDR requested · display in SDR' and 'Warning' in long
    assert 'Display: TV · SDR mode · 1000 nits peak · true black · HDR calibration profile' in long
    # Just switched: the swapchain is still SDR for up to ~1.5 s.
    short, long = output_summary(sdr, DisplaySetup(mode='hdr10'), HDR_DISPLAY, HDR10_IN, pending=True)
    assert short == 'Switching output…' and long.startswith('Output: Switching output…') and 'Warning' not in long
    assert output_summary(sdr, DisplaySetup(mode='hdr10'), SDR_DISPLAY, HDR10_IN, pending=True)[0] == \
        'HDR requested · display in SDR'            # a known SDR desktop won't switch
    assert output_summary(pq, DisplaySetup(mode='hdr10'), HDR_DISPLAY, HDR10_IN, pending=True)[0] == \
        'HDR10 · PQ BT.2020'
    no_hdr = DisplayInfo(hdr_enabled=False, hdr_supported=False)
    short, long = output_summary(sdr, DisplaySetup(mode='hdr10'), no_hdr, HDR10_IN)
    assert short == 'HDR requested · display is SDR' and "does not support HDR" in long
    # Unknown HDR support (pre-24H2 Windows, wide-colour SDR monitor): no Use-HDR hint in Auto.
    unknown = DisplayInfo(hdr_enabled=False, hdr_supported=None)
    assert "'Use HDR'" not in output_summary(sdr, DisplaySetup(), unknown, HDR10_IN)[1]
    rows = {key: note for key, _, _, note in output_modes(unknown)}
    assert rows['hdr10'] == "Needs an HDR display with 'Use HDR' on in Windows"
    # Auto on an HDR-capable display in SDR mode only hints.
    short, long = output_summary(sdr, DisplaySetup(), SDR_DISPLAY, HDR10_IN)
    assert short == 'SDR · tone-mapped' and 'Warning' not in long and "'Use HDR'" in long


def test_display_summary():
    assert display_summary(None) == 'Display: unknown'
    assert display_summary(HDR_DISPLAY) == 'Display: TV · HDR on · 1050 nits peak · black 0.005 nits · reported by Windows'
    assert display_summary(CALIBRATED).endswith('1000 nits peak · true black · HDR calibration profile')
    named = DisplayInfo(name='Mon', hdr_enabled=True, max_nits=600.0, min_nits=0.1, profile_name='x.icc')
    assert display_summary(named) == 'Display: Mon · HDR on · 600 nits peak · black 0.1 nits · profile x.icc'
    unknown_black = DisplayInfo(name='Mon', hdr_enabled=False, max_nits=300.0, min_nits=0.0)
    assert display_summary(unknown_black) == 'Display: Mon · SDR mode · 300 nits peak · reported by Windows'
    # the I overlay's Output line gives the peak already: left out, with where it came from; the rest stays
    assert display_summary(HDR_DISPLAY, peak_said=True) == 'Display: TV · HDR on · black 0.005 nits'
    assert display_summary(CALIBRATED, peak_said=True) == 'Display: TV · SDR mode · true black · HDR calibration profile'
    assert display_summary(named, peak_said=True) == 'Display: Mon · HDR on · black 0.1 nits · profile x.icc'


@pytest.mark.parametrize('encoding, said', [('YCbCr 4:2:0', 'YCbCr 4:2:0 link'), ('YCbCr 4:2:2', 'YCbCr 4:2:2 link'),
                                            ('YCbCr 4:4:4', None), ('RGB', None), (None, None)])
def test_display_summary_names_a_link_that_loses_colour_detail(encoding, said):
    from dataclasses import replace
    line = display_summary(replace(HDR_DISPLAY, link_encoding=encoding), peak_said=True)
    assert line == ('Display: TV · HDR on · ' + (f'{said} · ' if said else '') + 'black 0.005 nits')
    # SDR mode, the peak not said above (the long status): named all the same
    line = display_summary(replace(SDR_DISPLAY, link_encoding=encoding))
    assert line == ('Display: TV · SDR mode · ' + (f'{said} · ' if said else '')
                    + '1200 nits peak · black 0.01 nits · reported by Windows')


def test_load_dump_round_trip():
    setups = [DisplaySetup(), DisplaySetup('hdr-p3', 'display-dynamic', 1000, 'full', 'limited', False, False),
              DisplaySetup('sdr', 'display', None, 'limited', 'full', True, False)]
    for setup in setups:
        stored = dump_display(setup)
        assert all(isinstance(value, str) for value in stored.values())
        assert load_display(stored) == setup
    assert dump_display(DisplaySetup())['peak'] == 'auto'
    assert dump_display(DisplaySetup(dolby_vision=False))['dolby_vision'] == 'false'


def test_load_display_rejects_unknown_values():
    assert load_display(None) == DisplaySetup()
    assert load_display({'mode': 'hdr12', 'tone_mapper': 3, 'peak': 'bright', 'input_range': 'tv',
                         'output_range': None, 'dolby_vision': 'maybe', 'enhancement_layer': []}) == DisplaySetup()
    assert load_display({'peak': '5'}).peak is None and load_display({'peak': '20000'}).peak is None
    assert load_display({'peak': 800}).peak == 800 and load_display({'peak': '650.0'}).peak == 650
    assert load_display({'peak': True}).peak is None
    assert load_display({'dolby_vision': False, 'enhancement_layer': 'false'}) == \
        DisplaySetup(dolby_vision=False, enhancement_layer=False)


# --- display probe --------------------------------------------------------------------------------

def icc(tags):
    """Minimal ICC profile bytes with the given {signature: payload} tags."""
    header = bytearray(128)
    table = struct.pack('>I', len(tags))
    offset = 128 + 4 + 12 * len(tags)
    body = b''
    for signature, payload in tags.items():
        table += struct.pack('>4sII', signature, offset + len(body), len(payload))
        body += payload
    return bytes(header) + table + body


def s15(value):
    return struct.pack('>i', round(value * 65536))


def mhc2(min_nits, max_nits, matrix=True, entries=2):
    return (b'MHC2' + bytes(4) + struct.pack('>I', entries) + s15(min_nits) + s15(max_nits)
            + struct.pack('>IIII', 36 if matrix else 0, 84, 96, 108) + bytes(60))


def test_read_calibration():
    lumi = b'XYZ ' + bytes(4) + s15(0) + s15(800) + s15(0)
    calibration = read_calibration(icc({b'desc': b'x' * 10, b'lumi': lumi, b'MHC2': mhc2(0.0, 1000.0)}))
    assert calibration == Calibration(max_nits=1000.0, min_nits=0.0, max_full_frame_nits=800.0, matrix=True, lut=True)
    plain = read_calibration(icc({b'MHC2': mhc2(0.005, 1050.0, matrix=False, entries=0)}))
    assert plain == Calibration(1050.0, 0.005, None, False, False)
    assert read_calibration(icc({b'desc': b'classic', b'vcgt': b'x' * 20})) is None
    assert read_calibration(b'') is None and read_calibration(b'\0' * 131) is None
    assert read_calibration(icc({b'MHC2': b'MHC2'})) == Calibration()         # truncated tag body
    broken = bytearray(icc({b'MHC2': mhc2(0, 100)}))
    broken[128:132] = struct.pack('>I', 50)                                   # tag table overruns
    assert read_calibration(bytes(broken)) is None


def test_calibrated_values_prefer_the_mhc2_profile():
    assert CALIBRATED.calibrated_max_nits == 1000.0 and CALIBRATED.calibrated_min_nits == 0.0
    assert SDR_DISPLAY.calibrated_max_nits == 1200.0 and SDR_DISPLAY.calibrated_min_nits == 0.01
    assert DisplayInfo().calibrated_max_nits is None and DisplayInfo().calibrated_min_nits is None


def test_probe_never_raises(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'linux')
    assert display_info() is None
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setenv('LUXACRIS_DISPLAY_PROBE', '0')
    assert display_info() is None
    monkeypatch.delenv('LUXACRIS_DISPLAY_PROBE')
    if hasattr(display_probe, '_monitor'):          # Windows plumbing is defined

        def fail(*_):
            raise OSError('no display')

        monkeypatch.setattr(display_probe, '_monitor', fail)
        assert display_info(123) is None
        monkeypatch.setattr(display_probe, '_monitor', lambda target: 1)
        monkeypatch.setattr(display_probe, '_device_name', lambda monitor: r'\\.\DISPLAY9')
        monkeypatch.setattr(display_probe, '_dxgi_outputs', fail)
        monkeypatch.setattr(display_probe, '_display_path', fail)
        assert display_info() == DisplayInfo(name=r'\\.\DISPLAY9', device=r'\\.\DISPLAY9')


@pytest.mark.skipif(not hasattr(display_probe, '_device_info'), reason='Windows plumbing only')
@pytest.mark.parametrize('bits, expected', [(0b11, None), (0b10, False), (0b00, False)])
def test_pre_24h2_advanced_color_bit_is_not_hdr_support(monkeypatch, bits, expected):
    from types import SimpleNamespace
    monkeypatch.setattr(display_probe, '_monitor', lambda target: 1)
    monkeypatch.setattr(display_probe, '_device_name', lambda monitor: r'\\.\DISPLAY9')
    monkeypatch.setattr(display_probe, '_dxgi_outputs', lambda: [])
    monkeypatch.setattr(display_probe, '_display_path', lambda device: object())
    monkeypatch.setattr(display_probe, '_profile', lambda path, extended: (None, b''))

    def device_info(path, kind, cls, source=False):
        return SimpleNamespace(value=bits, colorEncoding=0) if kind == 9 else None    # no type 15 before 24H2

    monkeypatch.setattr(display_probe, '_device_info', device_info)
    info = display_info()
    assert info.hdr_supported is expected and info.advanced_color is bool(bits & 2)


@pytest.mark.skipif(not hasattr(display_probe, '_device_info'), reason='Windows plumbing only')
@pytest.mark.parametrize('kind', [15, 9])
@pytest.mark.parametrize('encoding, expected', [(0, 'RGB'), (1, 'YCbCr 4:4:4'), (2, 'YCbCr 4:2:2'), (3, 'YCbCr 4:2:0'),
                                                (4, None), (7, None)])
def test_the_link_encoding_is_read_from_either_colour_info(monkeypatch, kind, encoding, expected):
    """Windows 11 24H2's type 15 and the older type 9 both carry the signal's colour format;
    intensity (4) and values Windows may add later are unknown."""
    from types import SimpleNamespace
    monkeypatch.setattr(display_probe, '_monitor', lambda target: 1)
    monkeypatch.setattr(display_probe, '_device_name', lambda monitor: r'\\.\DISPLAY9')
    monkeypatch.setattr(display_probe, '_dxgi_outputs', lambda: [])
    monkeypatch.setattr(display_probe, '_display_path', lambda device: object())
    monkeypatch.setattr(display_probe, '_profile', lambda path, extended: (None, b''))

    def device_info(path, asked, cls, source=False):
        if asked != kind:
            return None
        return SimpleNamespace(value=0, colorEncoding=encoding, bitsPerColorChannel=10, activeColorMode=0)

    monkeypatch.setattr(display_probe, '_device_info', device_info)
    assert display_info().link_encoding == expected
