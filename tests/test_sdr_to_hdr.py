# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""SDR video on an HDR output: the mapping to mpv, the status texts and the menu (pure / routine)."""
from dataclasses import replace

import pytest
from PySide6.QtWidgets import QLabel, QPushButton

from luxacris.display_output import (MPV_DEFAULTS, SDR_EXACT_GAMUT, SDR_MODES, SDR_PROPERTIES, SDR_WIDE_GAMUT,
                                  DisplaySetup, display_arguments,
                                  display_properties, dump_display, load_display, output_summary, sdr_plan,
                                  sdr_status)
from luxacris.display_probe import DisplayInfo
from luxacris import local_sdr
from step_sliders import pick, slider, slider_names, step_titles
from test_local_player import load, make_window, media, no_display_probe, qapp  # noqa: F401

HDR = DisplayInfo(name='TV', hdr_enabled=True, hdr_supported=True, advanced_color=True, max_nits=1100.0,
                  min_nits=0.0, sdr_white_nits=160.0)
SDR = DisplayInfo(name='TV', hdr_enabled=False, hdr_supported=True, advanced_color=False, max_nits=1100.0,
                  sdr_white_nits=80.0)
PQ = {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1100.0}
SDR_OUT = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 160.0}
SDR_IN = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'colorlevels': 'limited'}


def props(display=HDR, source='sdr', **setup):
    return display_properties(DisplaySetup(**setup), display, source)


def test_every_key_is_always_sent_and_defaults_are_mpvs():
    assert MPV_DEFAULTS['hdr-reference-white'] == 'auto' and MPV_DEFAULTS['inverse-tone-mapping'] is False
    for mode in SDR_MODES:
        for source in ('sdr', 'hdr', None):
            for display in (HDR, SDR, None):
                assert set(display_properties(DisplaySetup(sdr_mode=mode), display, source)) == set(MPV_DEFAULTS)
    # Nothing known (no display, no video): mpv's own defaults.
    assert {k: props(None, None)[k] for k in SDR_PROPERTIES} == {'hdr-reference-white': 'auto',
                                                                  'inverse-tone-mapping': False,
                                                                  'gamut-mapping-mode': 'auto'}


def test_sdr_video_keeps_bt709_unless_wider_colours_is_on():
    """mpv's auto gamut mapping is perceptual, which stretches saturated BT.709
    colours toward the display's wider primaries (pure red lands past BT.709's
    x 0.64). SDR video gets an exact mapping; Wider colours asks for
    the stretch; HDR video keeps mpv's auto."""
    for mode in SDR_MODES:
        assert props(sdr_mode=mode)['gamut-mapping-mode'] == SDR_EXACT_GAMUT
        assert props(sdr_mode=mode, sdr_wide=True)['gamut-mapping-mode'] == SDR_WIDE_GAMUT == 'perceptual'
        assert props(source='hdr', sdr_mode=mode, sdr_wide=True)['gamut-mapping-mode'] == 'auto'
        assert props(SDR, sdr_mode=mode, sdr_wide=True)['gamut-mapping-mode'] == 'auto'
    assert SDR_EXACT_GAMUT == 'clip'
    plan = sdr_plan(DisplaySetup(sdr_wide=True), HDR, 'sdr')
    assert plan.wide
    assert sdr_status(plan, PQ, 160, False).endswith('BT.709 widened (perceptual) · no expansion')
    # mpv's read-back mode wins over the setting.
    assert sdr_status(plan, PQ, 160, False, False, 'clip').endswith('· BT.709 · no expansion')
    # The passes are known and hold no gamut mapping: off, and it says so.
    assert sdr_status(plan, PQ, 160, False, False, '') == ('SDR in HDR · white 160 nits (Windows) · BT.709 · wider '
                                                          'colours not applied: libplacebo ran no gamut mapping'
                                                          ' · no expansion')
    assert local_sdr.row_value(plan, DisplaySetup(sdr_wide=True), HDR) == 'As SDR · 160 nits · wide'
    assert local_sdr.change_text(plan, DisplaySetup(sdr_wide=True)).endswith('· wider colours')


def test_as_sdr_sends_the_windows_white_and_never_expands():
    p = props()
    assert p['hdr-reference-white'] == 160 and p['inverse-tone-mapping'] is False
    assert p['target-peak'] == 'auto' and p['target-colorspace-hint-mode'] == 'target'
    # HDR video keeps the Windows white too (it only sets subtitle/OSD brightness there).
    assert props(source='hdr')['hdr-reference-white'] == 160
    # Unknown Windows white: mpv's auto.
    assert props(replace(HDR, sdr_white_nits=None))['hdr-reference-white'] == 'auto'


def test_brighter_sdr_changes_only_sdr_video():
    p = props(sdr_mode='brighter', sdr_white=300)
    assert p['hdr-reference-white'] == 300 and p['inverse-tone-mapping'] is False
    hdr = props(source='hdr', sdr_mode='brighter', sdr_white=300)
    assert hdr['hdr-reference-white'] == 160          # HDR video's subtitles stay at the Windows white
    assert props(source=None, sdr_mode='brighter', sdr_white=300)['hdr-reference-white'] == 160


def test_expand_turns_on_inverse_tone_mapping_for_sdr_video_only():
    p = props(sdr_mode='expand')
    assert p['inverse-tone-mapping'] is True and p['hdr-reference-white'] == 160
    assert p['target-peak'] == 'auto'                   # the output's own peak
    assert props(sdr_mode='expand', sdr_peak=1000)['target-peak'] == 1000
    assert props(sdr_mode='expand', peak=800)['target-peak'] == 800      # a manual output peak
    assert props(sdr_mode='expand', peak=800, sdr_peak=600)['target-peak'] == 600
    # Never for HDR video (it would brighten HDR mastered below the display's peak).
    hdr = props(source='hdr', sdr_mode='expand', sdr_peak=1000)
    assert hdr['inverse-tone-mapping'] is False and hdr['target-peak'] == 'auto'
    assert props(source=None, sdr_mode='expand')['inverse-tone-mapping'] is False


@pytest.mark.parametrize('curve', ['auto', 'spline', 'bt.2446a'])
def test_expand_runs_with_curves_libplacebo_can_invert(curve):
    plan = sdr_plan(DisplaySetup(sdr_mode='expand', tone_curve=curve), HDR, 'sdr')
    assert plan.expand and plan.reason == ''


@pytest.mark.parametrize('curve', ['bt.2390', 'hable', 'mobius', 'st2094-40', 'st2094-10', 'clip'])
def test_expand_with_a_curve_without_inverse_stays_off_and_says_why(curve):
    setup = DisplaySetup(sdr_mode='expand', tone_curve=curve)
    plan = sdr_plan(setup, HDR, 'sdr')
    assert not plan.expand and 'cannot expand' in plan.reason
    p = display_properties(setup, HDR, 'sdr')
    assert p['inverse-tone-mapping'] is False and p['target-peak'] == 'auto'   # off means off
    assert 'not expanded: the' in sdr_status(plan, PQ, 160, False, False, False)
    assert local_sdr.row_value(plan, setup, HDR).startswith('Expand · not with ')
    assert 'not possible' in local_sdr.change_text(plan, setup)


def test_sdr_output_makes_the_setting_inert():
    for mode in SDR_MODES:
        setup = DisplaySetup(sdr_mode=mode, sdr_white=300, sdr_peak=1000)
        p = display_properties(setup, SDR, 'sdr')
        assert (p['hdr-reference-white'], p['inverse-tone-mapping'], p['target-peak']) == ('auto', False, 'auto')
        # Forced SDR output on an HDR desktop too.
        forced = display_properties(replace(setup, mode='sdr'), HDR, 'sdr')
        assert (forced['hdr-reference-white'], forced['inverse-tone-mapping']) == ('auto', False)
        plan = sdr_plan(setup, SDR, 'sdr')
        assert not plan.active and plan.reason == 'SDR output'
        assert sdr_status(plan, SDR_OUT) == ''
        assert local_sdr.row_value(plan, setup, SDR) == 'Not used · SDR output'
        assert local_sdr.change_text(plan, setup).endswith('not used: the output is SDR')


def test_sdr_video_is_converted_by_the_player_even_with_display_tone_mapping():
    """hint-mode source would put SDR video on an SDR swapchain for Windows to
    convert (its own white and sRGB curve): the SDR choice would do nothing."""
    assert props(tone_mapper='display')['target-colorspace-hint-mode'] == 'target'
    assert props(source='hdr', tone_mapper='display')['target-colorspace-hint-mode'] == 'source'
    assert props(source='hdr', tone_mapper='display-dynamic')['target-colorspace-hint-mode'] == 'source-dynamic'


def test_start_arguments_carry_only_what_differs():
    subs = '--sub-hdr-peak=203'     # text subtitles' white on an HDR output (display_output.sub_white)
    pct = '--hdr-peak-percentile=99.995'       # the measured peak (display_output.PEAK_PERCENTILE)
    assert display_arguments(DisplaySetup(), replace(HDR, sdr_white_nits=None)) == [pct, subs]
    assert display_arguments(DisplaySetup(), HDR) == [pct, '--hdr-reference-white=160', subs]
    # No video yet at start: Brighter/Expand wait for the video's transfer.
    assert display_arguments(DisplaySetup(sdr_mode='expand'), HDR) == [pct, '--hdr-reference-white=160', subs]


def test_status_texts_name_what_happens():
    plan = sdr_plan(DisplaySetup(), HDR, 'sdr')
    assert sdr_status(plan, PQ, 160, False) == 'SDR in HDR · white 160 nits (Windows) · BT.709 · no expansion'
    assert sdr_status(plan, PQ, 'auto', False) == 'SDR in HDR · white 160 nits (Windows) · BT.709 · no expansion'
    brighter = sdr_plan(DisplaySetup(sdr_mode='brighter', sdr_white=240), HDR, 'sdr')
    assert sdr_status(brighter, PQ, 240, False) == 'SDR in HDR · white 240 nits · BT.709 · no expansion'
    # mpv's own value wins over the setting (read back).
    assert sdr_status(brighter, PQ, 250, False).startswith('SDR in HDR · white 250 nits')
    expand = sdr_plan(DisplaySetup(sdr_mode='expand'), HDR, 'sdr')
    # libplacebo's tone-map pass names the white it expands from and the peak.
    assert sdr_status(expand, PQ, 160, True, ('spline', 160.0, 1100.0), False) == \
        'SDR expanded to HDR · white 160 → 1100 nits · Spline · BT.709'
    assert sdr_status(expand, {**PQ, 'max-luma': 1000.0}, 160, True, ('bt2446a', 160.0, 1000.0)) == \
        'SDR expanded to HDR · white 160 → 1000 nits · BT.2446a · BT.709'
    # Without the passes (the I overlay is closed): mpv's values and the output's peak.
    assert sdr_status(expand, PQ, 160, True) == 'SDR expanded to HDR · white 160 → 1100 nits · BT.709'
    # A white above the output's peak is compressed, and says so.
    high = sdr_plan(DisplaySetup(sdr_mode='brighter', sdr_white=400), replace(HDR, max_nits=300.0), 'sdr')
    assert 'above the 300 nits peak: compressed' in sdr_status(high, {**PQ, 'max-luma': 300.0}, 400, False,
                                                               ('spline', 400.0, 300.0))
    # Beside the I overlay's Output line, which gives the output's peak: "the output" (said once); a pass to
    # another peak keeps its number
    assert sdr_status(expand, PQ, 160, True, ('spline', 160.0, 1100.0), False, peak_said=True) == \
        'SDR expanded to HDR · white 160 nits → output · Spline · BT.709'
    assert sdr_status(expand, PQ, 160, True, peak_said=True) == 'SDR expanded to HDR · white 160 nits → output · BT.709'
    assert sdr_status(expand, PQ, 160, True, ('spline', 160.0, 900.0), False, peak_said=True) == \
        'SDR expanded to HDR · white 160 → 900 nits · Spline · BT.709'
    assert 'above the output peak: compressed' in sdr_status(high, {**PQ, 'max-luma': 300.0}, 400, False,
                                                             ('spline', 400.0, 300.0), peak_said=True)
    assert 'above the output peak: compressed' in sdr_status(high, {**PQ, 'max-luma': 300.0}, 400, False,
                                                             peak_said=True)
    assert 'BT.709 widened (perceptual)' in sdr_status(plan, PQ, 160, False, False, 'perceptual')
    # Not SDR video, or not an HDR output: nothing to say.
    assert sdr_status(sdr_plan(DisplaySetup(), HDR, 'hdr'), PQ, 160, False) == ''
    assert sdr_status(sdr_plan(DisplaySetup(), HDR, None), PQ, 160, False) == ''
    assert sdr_status(plan, SDR_OUT, 160, False) == ''


def test_output_summary_replaces_tone_mapping_detail_for_sdr_video():
    line = 'SDR in HDR · white 160 nits (Windows) · BT.709 · no expansion'
    short, long = output_summary(PQ, DisplaySetup(), HDR, SDR_IN, sdr_line=line)
    assert short == 'HDR10 · PQ BT.2020'
    assert long.split('\n')[1] == line and 'tone mapping:' not in long
    hdr10 = {'gamma': 'pq', 'primaries': 'bt.2020'}
    assert 'tone mapping: player' in output_summary(PQ, DisplaySetup(), HDR, hdr10, sdr_line=line)[1]


def test_row_values_and_messages():
    setup = DisplaySetup()
    assert local_sdr.row_value(sdr_plan(setup, HDR, 'sdr'), setup, HDR) == 'As SDR · 160 nits'
    brighter = DisplaySetup(sdr_mode='brighter', sdr_white=300)
    assert local_sdr.row_value(sdr_plan(brighter, HDR, 'sdr'), brighter, HDR) == 'Brighter · 300 nits'
    expand = DisplaySetup(sdr_mode='expand')
    assert local_sdr.row_value(sdr_plan(expand, HDR, 'sdr'), expand, HDR, PQ) == 'Expand · to 1100 nits'
    assert local_sdr.row_value(sdr_plan(expand, HDR, 'sdr'), replace(expand, sdr_peak=600), HDR) == \
        'Expand · to 600 nits'
    assert local_sdr.change_text(sdr_plan(brighter, HDR, 'sdr'), brighter) == 'Brighter SDR · white 300 nits'
    assert local_sdr.change_text(sdr_plan(brighter, HDR, 'hdr'), brighter) == \
        'Brighter SDR · white 300 nits · applies to SDR video'
    assert local_sdr.change_text(sdr_plan(setup, HDR, 'sdr'), setup) == 'As SDR · white 160 nits (Windows)'


def test_settings_round_trip_and_reject_junk():
    setup = DisplaySetup(sdr_mode='expand', sdr_white=250, sdr_peak=1000, sdr_wide=True)
    assert load_display(dump_display(setup)) == setup
    assert load_display(dump_display(DisplaySetup())) == DisplaySetup()
    junk = load_display({'sdr_mode': 'vivid', 'sdr_white': '5', 'sdr_peak': 'lots'})
    assert (junk.sdr_mode, junk.sdr_white, junk.sdr_peak) == ('as-sdr', 203, None)
    assert load_display({'sdr_white': '20000', 'sdr_peak': '5'}).sdr_white == 203


# --- the Local Player (routine: fake mpv, off-screen window) -------------------------------------
SDR_VIDEO = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'colorlevels': 'limited', 'w': 1920, 'h': 1080}
PQ_VIDEO = {'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'limited', 'w': 3840, 'h': 2160}


def hdr_window(tmp_path, monkeypatch, info=HDR, **kwargs):
    from luxacris import display_probe
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: info)
    return make_window(tmp_path, monkeypatch, **kwargs)


def params(window, data):
    window._event({'event': 'property-change', 'name': 'video-params', 'data': data})


def test_the_player_applies_the_choice_per_video_and_reads_mpv_back(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/sdr_mode': 'brighter',
                                                                'display/sdr_white': '300'})
    try:
        assert '--hdr-reference-white=160' in window.display.arguments()    # no video yet: the Windows white
        load(window, fake, files['Ep 1.mkv'])
        held = []
        monkeypatch.setattr(window, 'rca_job_changing', lambda target=True: held.append(target))
        fake.clear()
        params(window, SDR_VIDEO)
        sent = fake.sets()
        assert ('hdr-reference-white', 300) in sent and ('gamut-mapping-mode', SDR_EXACT_GAMUT) in sent
        # An HDR video next: its subtitles stay at the Windows white, nothing expands.
        fake.clear()
        params(window, PQ_VIDEO)
        assert all(pair in fake.sets() for pair in [('hdr-reference-white', 160), ('gamut-mapping-mode', 'auto')])
        # The same transfer again (per-frame metadata) sends nothing.
        fake.clear()
        params(window, {**PQ_VIDEO, 'max-cll': 1000})
        assert fake.sets() == []
        params(window, SDR_VIDEO)
        # A new kind (mpv's start to SDR, SDR to PQ and back) gives RCA a new job anyway: nothing is held off
        assert held == []
        held.clear()
        fake.clear()
        window.set_display_setup(sdr_mode='expand', sdr_peak=1000)
        assert set(fake.sets()) >= {('inverse-tone-mapping', True), ('target-peak', 1000),
                                    ('hdr-reference-white', 160)}
        assert held == [True]       # target-peak is part of the target RCA compiles for
        assert [a[1] for a in fake.named('show-text')][-1] == 'SDR video: Expand to HDR · peak 1000 nits'
        held.clear()
        fake.clear()
        window.set_display_setup(sdr_mode='brighter', sdr_white=250, sdr_peak=None)
        assert set(fake.sets()) >= {('inverse-tone-mapping', False), ('hdr-reference-white', 250)}
        assert held == [True]       # the white (and the peak) RCA's programs are compiled with changed
        assert window.rca_warmup is None or window.rca_warmup.white == 250.0
        # Status: from mpv's own values (observed) and its target.
        window._event({'event': 'property-change', 'name': 'video-target-params',
                       'data': {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1100.0}})
        window._event({'event': 'property-change', 'name': 'hdr-reference-white', 'data': 250})
        window._event({'event': 'property-change', 'name': 'inverse-tone-mapping', 'data': False})
        line = 'SDR in HDR · white 250 nits · BT.709 · no expansion'
        assert window.display.sdr_line() == line
        assert line in window.display.status()[1]
        assert window.display.tone_line() == line
        info = window.info_lines()
        assert sum(line in text for text in info) == 1      # under Processing, not again under Output
    finally:
        window.close()


def test_expansion_status_uses_libplacebos_pass(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/sdr_mode': 'expand'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window, SDR_VIDEO)
        assert ('inverse-tone-mapping', True) in fake.sets()
        window._event({'event': 'property-change', 'name': 'video-target-params',
                       'data': {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1100.0}})
        window._event({'event': 'property-change', 'name': 'inverse-tone-mapping', 'data': True})
        window._event({'event': 'property-change', 'name': 'hdr-reference-white', 'data': 160})
        assert window.display.sdr_line() == 'SDR expanded to HDR · white 160 → 1100 nits · BT.709'
        window.display.passes = ['colorspace conversion', 'spline tone map (160 -> 1100)']
        assert window.display.sdr_line() == 'SDR expanded to HDR · white 160 → 1100 nits · Spline · BT.709'
        # The gamut mapping libplacebo ran is read from its pass names too.
        window.display.passes = ['color decoding, spline tone map (160 -> 1100), gamut map (perceptual), '
                                 'color encoding, dithering (10 bits)']
        assert window.display.sdr_line().endswith('· Spline · BT.709 widened (perceptual)')
        window.display.passes = ['colorspace conversion', 'spline tone map (160 -> 1100)']
        # A curve libplacebo cannot invert: expansion is off, visibly.
        fake.clear()
        window.set_display_setup(tone_curve='hable')
        assert ('inverse-tone-mapping', False) in fake.sets()
        window._event({'event': 'property-change', 'name': 'inverse-tone-mapping', 'data': False})
        window.display.passes = ['colorspace conversion']
        assert window.display.sdr_line().endswith('not expanded: the Hable tone curve cannot expand '
                                                  '(choose Auto, Spline or BT.2446a)')
        assert window.settings_menu.sdr_value() == 'Expand · not with Hable'
    finally:
        window.close()


def test_sdr_video_page(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    buttons = lambda: {b.accessibleName(): b for b in menu.body.findChildren(QPushButton) if b.accessibleName()}
    notes = lambda: [label.text() for label in menu.body.findChildren(QLabel)]
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window, SDR_VIDEO)
        assert menu.PARENTS['sdr_hdr'] == 'display' and 'sdr_white' not in menu.PARENTS
        menu.open_page('display')
        buttons()['SDR video As SDR · 160 nits'].click()
        assert menu.page == 'sdr_hdr'
        names = buttons()
        assert {'As SDR 160 nits · Windows', 'Brighter SDR 203 nits', 'Expand to HDR to 1100 nits'} <= set(names), names
        assert 'Moving White level picks Brighter SDR; moving Expansion peak picks Expand to HDR.' in notes()
        assert notes().index('Colours') > notes().index('Levels') and 'Wider colours off BT.709' in names
        # The levels are sliders: the level kept shows whichever mode is on; a pick picks the mode too
        assert slider_names(menu) == ['White level 203 nits', 'Expansion peak Auto · 1100 nits']
        assert step_titles(menu, 'White level') == ['160 nits', '203 nits', '250 nits', '300 nits', '400 nits']
        assert [s['tip'] for s in slider(menu, 'White level').steps] == ['Windows', '', '', '', '']
        assert [s['checked'] for s in slider(menu, 'White level').steps] == [False, True, False, False, False]
        assert step_titles(menu, 'Expansion peak') == ['Auto', '400 nits', '600 nits', '1000 nits']
        assert slider(menu, 'Expansion peak').steps[0]['tip'] == '1100 nits'
        pick(menu, 'White level', '300 nits')
        setup = window.display_setup()
        assert (setup.sdr_mode, setup.sdr_white, menu.page) == ('brighter', 300, 'sdr_hdr')
        # Changed during a video, it is that video's (local_film, design 11.29): the setting keeps the default.
        assert window.settings.value('display/sdr_white') == '203'
        pick(menu, 'Expansion peak', '1000 nits')
        assert (window.display_setup().sdr_mode, window.display_setup().sdr_peak) == ('expand', 1000)
        assert menu.page == 'sdr_hdr' and slider_names(menu) == ['White level 300 nits', 'Expansion peak 1000 nits']
        assert menu.focusWidget().property('title') == 'Expansion peak'      # the pick keeps the slider in focus
        # The level kept, picked again, picks its mode (repick): Brighter SDR at 300, then Expand at 1000
        assert slider(menu, 'White level').track.repick and not slider(menu, 'Expansion peak').track.repick
        pick(menu, 'White level', '300 nits')
        assert (window.display_setup().sdr_mode, window.display_setup().sdr_white) == ('brighter', 300)
        assert menu.focusWidget().property('title') == 'White level'
        assert not slider(menu, 'White level').track.repick and slider(menu, 'Expansion peak').track.repick
        pick(menu, 'Expansion peak', '1000 nits')
        assert (window.display_setup().sdr_mode, window.display_setup().sdr_peak) == ('expand', 1000)
        buttons()['As SDR 160 nits · Windows'].click()
        assert window.display_setup().sdr_mode == 'as-sdr' and menu.page == 'sdr_hdr'
        fake.clear()
        buttons()['Wider colours off BT.709'].click()
        assert window.display_setup().sdr_wide and ('gamut-mapping-mode', 'perceptual') in fake.sets()
        assert window.settings.value('display/sdr_wide') == 'false'        # this video's (as the white level)
        last = [a[1] for a in fake.named('show-text')][-1]
        assert last == 'SDR video: As SDR · white 160 nits (Windows) · wider colours'
        buttons()['Wider colours on Perceptual'].click()
        assert not window.display_setup().sdr_wide
        # An SDR desktop: the setting is inert, and the page says so.
        window.display.info = SDR
        window.display.apply()
        menu.open_page('display')
        assert 'SDR video Not used · SDR output' in buttons()
        menu.open_page('sdr_hdr')
        assert any('has no effect' in text for text in notes())
    finally:
        menu.hide()
        window.close()


def test_return_and_space_repick_the_level_kept_in_the_shown_menu(tmp_path, monkeypatch, media):
    """The menu's key filter leaves Return, Enter and Space to a slider that repicks (and only to one)."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from conftest import background_window
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window, SDR_VIDEO)
        background_window(menu)
        menu.show()
        menu.open_page('sdr_hdr')
        assert window.display_setup().sdr_mode == 'as-sdr'
        for title, key, mode in (('Expansion peak', Qt.Key.Key_Return, 'expand'),
                                 ('White level', Qt.Key.Key_Space, 'brighter'),
                                 ('Expansion peak', Qt.Key.Key_Enter, 'expand')):
            track = slider(menu, title).track
            assert track.repick
            track.setFocus()
            QTest.keyClick(track, key)
            assert window.display_setup().sdr_mode == mode, (title, key)
            assert menu.page == 'sdr_hdr' and menu.focusWidget().property('title') == title
        assert not menu.keeps_key(slider(menu, 'Expansion peak').track, Qt.Key.Key_Return)    # in effect: no repick
    finally:
        menu.hide()
        window.close()


# --- edge cases (each pinned) --------------------------------------------------------------------
SDR_KEYS = (*SDR_PROPERTIES, 'target-colorspace-hint-mode', 'target-peak')


def sdr_sets(fake):
    return [(key, value) for key, value in fake.sets() if key in SDR_KEYS]


def test_an_sdr_playlist_keeps_its_sdr_set_between_files(tmp_path, monkeypatch, media):
    """start-file clears video-params: the next file must not get the HDR-video set
    (hint mode source, gamut auto) and then the SDR set again. With display tone
    mapping that would switch the swapchain PQ -> SDR -> PQ on every file."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={
        'display/sdr_mode': 'brighter', 'display/sdr_white': '300', 'display/tone_mapper': 'display'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window, SDR_VIDEO)
        assert ('target-colorspace-hint-mode', 'target') in fake.sets()
        fake.clear()
        load(window, fake, files['Ep 2.mkv'])              # start-file -> file-loaded -> ...
        assert sdr_sets(fake) == []
        params(window, SDR_VIDEO)                           # ... -> video-params
        assert sdr_sets(fake) == []
    finally:
        window.close()


def test_an_expand_playlist_keeps_expanding_and_rca_running_between_files(tmp_path, monkeypatch, media):
    """Expand at 600 nits, SDR file after SDR file: nothing is sent between the
    files (no off/on pair that would race the first frame and pop its
    brightness) and Auto RCA is never held off. A change to HDR video turns the
    expansion off, and RCA steps aside once for the new target."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/sdr_mode': 'expand',
                                                                'display/sdr_peak': '600'})
    held = []
    monkeypatch.setattr(window, 'rca_job_changing', lambda target=True: held.append(target))
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window, SDR_VIDEO)
        assert ('inverse-tone-mapping', True) in fake.sets() and ('target-peak', 600) in fake.sets()
        for name in ('Ep 2.mkv', 'Ep 10.mkv'):
            fake.clear()
            held.clear()
            load(window, fake, files[name])
            params(window, SDR_VIDEO)
            assert sdr_sets(fake) == [] and held == [], (name, fake.sets())
        load(window, fake, files['Ep 1.mkv'])
        fake.clear()
        held.clear()
        params(window, PQ_VIDEO)
        sent = fake.sets()
        assert ('inverse-tone-mapping', False) in sent and ('target-peak', 'auto') in sent
        assert ('gamut-mapping-mode', 'auto') in sent and held == [True]
    finally:
        window.close()


def test_a_dolby_vision_file_is_known_as_hdr_before_its_first_frame(tmp_path, monkeypatch, media):
    """track-list names the Dolby Vision profile before decoding starts: after an
    SDR file with Expand, the HDR set goes out then, not at video-params (a file whose
    header the player cannot read: its kind is predicted from track-list)."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/sdr_mode': 'expand'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window, SDR_VIDEO)
        fake.clear()
        dv = [{'type': 'video', 'id': 1, 'codec': 'hevc', 'selected': True, 'dolby-vision-profile': 8}]
        load(window, fake, files['Ep 2.mkv'], tracks=dv)
        assert window.display.source() is None and window.display.kind() == 'hdr'
        assert window.display.rpu() == 'pending' and window.display.rpu_applied()
        assert ('inverse-tone-mapping', False) in fake.sets() and ('gamut-mapping-mode', 'auto') in fake.sets()
    finally:
        window.close()


def test_the_rca_warm_up_compiles_for_the_target_sdr_video_gets(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={
        'display/sdr_mode': 'expand', 'display/sdr_peak': '1000', 'display/tone_mapper': 'display'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window, SDR_VIDEO)
        args = window.warmup_arguments()
        assert '--target-peak=1000' in args and '--inverse-tone-mapping=yes' in args
        assert not any(a.startswith('--target-colorspace-hint-mode') for a in args)    # target: mpv's default
        params(window, PQ_VIDEO)
        args = window.warmup_arguments()
        assert '--target-colorspace-hint-mode=source' in args and not any('--target-peak' in a for a in args)
    finally:
        window.close()


def test_without_a_pass_the_status_claims_expansion_only_when_it_can_happen():
    expand = sdr_plan(DisplaySetup(sdr_mode='expand'), replace(HDR, sdr_white_nits=480.0, max_nits=400.0), 'sdr')
    small = {**PQ, 'max-luma': 400.0}
    line = sdr_status(expand, small, 480, True)
    assert 'expanded' not in line.split(' · ')[0] and 'above the 400 nits peak: compressed' in line
    assert sdr_status(expand, small, 400, True).endswith('not expanded: the white is at the output peak')
    # Either number unknown (no probed white and mpv's auto; no max-luma): say only what is set.
    unknown = sdr_plan(DisplaySetup(sdr_mode='expand'), replace(HDR, sdr_white_nits=None), 'sdr')
    assert sdr_status(unknown, small, 'auto', True).endswith('· expansion on (no pass to read)')
    assert sdr_status(expand, {'gamma': 'pq'}, 480, True).endswith('· expansion on (no pass to read)')
    assert sdr_status(expand, PQ, 160, True).startswith('SDR expanded to HDR · white 160 → 1100 nits')


def test_rows_and_messages_name_a_curve_that_cannot_expand_during_hdr_video():
    setup = DisplaySetup(sdr_mode='expand', tone_curve='hable')
    plan = sdr_plan(setup, HDR, 'hdr')
    assert local_sdr.row_value(plan, setup, HDR) == 'Expand · not with Hable'
    assert 'not possible: the Hable tone curve cannot expand' in local_sdr.change_text(plan, setup)
    ok = DisplaySetup(sdr_mode='expand')
    assert local_sdr.change_text(sdr_plan(ok, HDR, 'hdr'), ok).endswith('· applies to SDR video')


def test_compare_shows_sdr_video_as_sdr(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={
        'display/sdr_mode': 'expand', 'display/sdr_peak': '1000', 'display/sdr_wide': 'true'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window, SDR_VIDEO)
        fake.clear()
        window.compare.click()                              # B: the original
        sent = fake.sets()
        assert ('inverse-tone-mapping', False) in sent and ('gamut-mapping-mode', SDR_EXACT_GAMUT) in sent
        assert ('target-peak', 'auto') in sent
        assert window.display.sdr_plan().mode == 'as-sdr' and window.display_setup().sdr_mode == 'expand'
        fake.clear()
        window.compare.click()                              # processing back
        sent = fake.sets()
        assert ('inverse-tone-mapping', True) in sent and ('gamut-mapping-mode', 'perceptual') in sent
    finally:
        window.close()


def test_hdr_video_gets_the_probed_windows_white_not_auto():
    """mpv's auto caches the white per monitor and misses a slider change; the
    probe re-reads it, so the player sends the number for HDR video too (it only
    sets subtitle and OSD brightness there)."""
    assert props(source='hdr')['hdr-reference-white'] == 160
    assert props(replace(HDR, sdr_white_nits=240.0), source='hdr')['hdr-reference-white'] == 240


def test_junk_nits_in_the_settings_are_ignored():
    setup = load_display({'sdr_white': 'inf', 'sdr_peak': '-inf', 'peak': 'inf'})
    assert (setup.sdr_white, setup.sdr_peak, setup.peak) == (203, None, None)


BT709 = ((0.64, 0.33), (0.30, 0.60), (0.15, 0.06))
BT2020 = ((0.708, 0.292), (0.170, 0.797), (0.131, 0.046))


def target_primaries(target):
    """The target's gamut triangle from video-target-params (prim-red-x ...): the
    display's primaries when the swapchain's HDR hint carries them, else BT.2020."""
    try:
        return tuple((float(target[f'prim-{c}-x']), float(target[f'prim-{c}-y'])) for c in ('red', 'green', 'blue'))
    except (KeyError, TypeError, ValueError):
        return BT2020


def outside(point, triangle, eps=1e-4):
    """True when the chromaticity lies outside the triangle (beyond eps)."""
    def side(a, b, p):
        return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    r, g, b = triangle
    orient = 1 if side(r, g, b) > 0 else -1
    return any(orient * side(a, c, point) < -eps for a, c in ((r, g), (g, b), (b, r)))


def test_the_gamut_check_itself():
    narrow_blue = ((0.680, 0.320), (0.240, 0.700), (0.160, 0.040))
    assert [outside(p, narrow_blue) for p in BT709] == [False, False, True]     # BT.709 blue: past the blue-green edge
    assert not any(outside(p, BT2020) for p in BT709)
    assert target_primaries({}) == BT2020
