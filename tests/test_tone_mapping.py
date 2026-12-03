# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Tone-mapping choice (design 9.2 WP-A): curve, dynamic peak and contrast
recovery in DisplaySetup, mpv's live properties and the gear-menu pages."""
import pytest
from PySide6.QtWidgets import QLabel, QPushButton

from luxacris.display_output import (MPV_DEFAULTS, TONE_CURVES, TONE_PROPERTIES, DisplaySetup,
                                  display_arguments, display_properties, dump_display, load_display,
                                  mpv_curve)
from luxacris.display_probe import DisplayInfo
from luxacris.media_colour import Colour
from luxacris.display_menu import DISPLAY_PAGES
from luxacris.local_tone import curve_in_use, tone_summary
from step_sliders import pick, slider_names, step_titles
from test_local_player import load, make_window, media, no_display_probe, qapp  # noqa: F401

HDR = DisplayInfo(device=r'\\.\DISPLAY1', hdr_enabled=True, hdr_supported=True, max_nits=1000.0)
SDR = DisplayInfo(device=r'\\.\DISPLAY1', hdr_enabled=False, hdr_supported=True)
PQ_VIDEO = {'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'limited', 'w': 3840, 'h': 2160}


def test_curves_are_mpvs_and_defaults_match_mpv_but_the_peak_percentile():
    assert list(TONE_CURVES) == ['auto', 'bt.2390', 'spline', 'st2094-40', 'st2094-10', 'bt.2446a', 'hable',
                                 'mobius', 'clip']
    assert {key: MPV_DEFAULTS[key] for key in TONE_PROPERTIES} == {
        'tone-mapping': 'auto', 'hdr-compute-peak': 'auto', 'hdr-peak-percentile': 100.0,
        'hdr-contrast-recovery': 0.0}
    props = display_properties(DisplaySetup())
    assert {key: props[key] for key in TONE_PROPERTIES} == {**{key: MPV_DEFAULTS[key] for key in TONE_PROPERTIES},
                                                             'hdr-peak-percentile': 99.995}
    assert [arg for arg in display_arguments(DisplaySetup()) if arg.startswith(('--tone-mapping', '--hdr-'))] == [
        '--hdr-peak-percentile=99.995']
    # with peak detection off nothing is measured; the percentile is sent all the same (mpv ignores it then)
    assert display_properties(DisplaySetup(tone_peak_detect=False))['hdr-peak-percentile'] == 99.995


@pytest.mark.parametrize('curve', list(TONE_CURVES))
def test_every_curve_is_always_emitted(curve):
    setup = DisplaySetup(tone_curve=curve, tone_peak_detect=False, tone_contrast=0.3)
    for display in (None, HDR, SDR):
        props = display_properties(setup, display)
        assert set(props) == set(MPV_DEFAULTS)
        assert (props['tone-mapping'], props['hdr-compute-peak'], props['hdr-contrast-recovery']) == (
            curve, 'no', 0.3)
    args = display_arguments(setup)
    assert '--hdr-compute-peak=no' in args and '--hdr-contrast-recovery=0.3' in args
    assert (f'--tone-mapping={curve}' in args) == (curve != 'auto')


@pytest.mark.parametrize('metadata, curve', [('dolby-vision', 'st2094-10'), ('hdr10plus', 'st2094-40'),
                                             ('hdr10', 'bt.2390'), ('hlg', 'auto'), ('sdr', 'auto'), (None, 'auto')])
def test_auto_sends_the_curve_picked_for_the_videos_metadata(metadata, curve):
    """Auto's curve is the one picked for the video's metadata, on an HDR and an SDR output alike; mpv's auto
    (Spline) where that is Spline. A chosen curve is sent whatever the video."""
    for display in (None, HDR, SDR):
        assert display_properties(DisplaySetup(), display, metadata=metadata)['tone-mapping'] == curve
        assert display_properties(DisplaySetup(tone_curve='hable'), display, metadata=metadata)['tone-mapping'] == (
            'hable')
    assert mpv_curve(DisplaySetup(tone_curve='spline'), metadata) == 'spline'


DV_FRAME = {**PQ_VIDEO, 'colormatrix': 'dolbyvision', 'max-luma': 4000.0, 'max-pq-y': 0.68, 'avg-pq-y': 0.25}
HDR10PLUS_SCENE = {'scene-max-r': 113.7, 'scene-max-g': 111.5, 'scene-max-b': 102.2, 'scene-avg': 20.5}
HDR10PLUS_FRAME = {**PQ_VIDEO, **HDR10PLUS_SCENE}
DV_TRACK = [{'type': 'video', 'id': 1, 'codec': 'hevc', 'selected': True, 'dolby-vision-profile': 8,
             'dolby-vision-level': 6, 'demux-w': 3840, 'demux-h': 2160}]


def test_auto_follows_the_open_videos_metadata(tmp_path, monkeypatch, media):
    """The window sends Auto's pick for what the open video's tone mapping follows (tone_source) and
    re-sends it when that changes: Dolby Vision while its RPU is applied, its HDR10+ base layer with the
    RPU off, HDR10+ kept for the file once a frame carried it, HLG and SDR video Spline; a new file starts
    over. The Tone curve row and the Auto choice name the pick."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)

    def frame(params):
        window._event({'event': 'property-change', 'name': 'video-params', 'data': params})
        return window.display.sent['tone-mapping'], window.settings_menu.curve_value()

    try:
        window.set_display_setup(mode='sdr')
        load(window, fake, files['Ep 1.mkv'])
        # before the first frame, the header's transfer
        for transfer, source in ((18, 'hlg'), (16, 'hdr10'), (1, 'sdr')):
            window.display.expect(Colour('hevc', transfer=transfer, source='bitstream'))
            assert window.display.tone_source() == source
        window.display.expect(None)
        assert window.display.tone_source() is None     # neither a frame nor a header, nor a last video
        assert frame(PQ_VIDEO) == ('bt.2390', 'Auto · BT.2390')
        assert ('tone-mapping', 'bt.2390') in fake.sets()
        assert frame({**PQ_VIDEO, 'gamma': 'hlg'}) == ('auto', 'Auto · Spline')
        assert frame(HDR10PLUS_FRAME) == ('st2094-40', 'Auto · ST 2094-40')
        assert frame(PQ_VIDEO) == ('st2094-40', 'Auto · ST 2094-40')    # a frame without it: still HDR10+
        menu = window.settings_menu
        menu.open_page('tone_curve')
        assert 'Auto ST 2094-40' in {b.accessibleName() for b in menu.body.findChildren(QPushButton)}
        menu.hide()
        # the same picks on an HDR output
        window.set_display_setup(mode='hdr10')
        assert window.display.sent['tone-mapping'] == 'st2094-40'
        # a new file starts over; Dolby Vision while its RPU is applied, its base layer with it off
        load(window, fake, files['Ep 2.mkv'], tracks=DV_TRACK)
        assert window.display.sent['tone-mapping'] == 'st2094-10'    # before the first frame: expected
        assert frame(DV_FRAME) == ('st2094-10', 'Auto · ST 2094-10')
        window.set_display_setup(dolby_vision=False)
        assert window.display.sent['tone-mapping'] == 'bt.2390'     # at once: its base layer, HDR10
        assert frame(DV_FRAME) == ('bt.2390', 'Auto · BT.2390')
        assert frame({**DV_FRAME, **HDR10PLUS_SCENE}) == ('st2094-40', 'Auto · ST 2094-40')   # an HDR10+ base layer
        window.set_display_setup(dolby_vision=True)
        assert window.display.sent['tone-mapping'] == 'st2094-10'
        load(window, fake, files['Ep 1.mkv'])
        assert frame(PQ_VIDEO) == ('bt.2390', 'Auto · BT.2390')
        assert frame({**PQ_VIDEO, 'gamma': 'bt.1886', 'primaries': 'bt.709'})[0] == 'auto'     # SDR video
        # a chosen curve stays whatever the video
        window.set_display_setup(tone_curve='mobius')
        assert frame(HDR10PLUS_FRAME) == ('mobius', 'Mobius')
    finally:
        window.close()


def test_tone_settings_round_trip_and_reject_junk():
    setup = DisplaySetup(tone_curve='st2094-40', tone_peak_detect=False, tone_contrast=0.5)
    stored = dump_display(setup)
    assert {k: stored[k] for k in ('tone_curve', 'tone_peak_detect', 'tone_contrast')} == {
        'tone_curve': 'st2094-40', 'tone_peak_detect': 'false', 'tone_contrast': '0.5'}
    assert load_display(stored) == setup
    assert dump_display(DisplaySetup())['tone_contrast'] == '0'
    junk = load_display({'tone_curve': 'reinhard', 'tone_peak_detect': 'maybe', 'tone_contrast': '1.7'})
    assert (junk.tone_curve, junk.tone_peak_detect, junk.tone_contrast) == ('auto', True, 0.0)
    assert load_display({'tone_contrast': 'x'}).tone_contrast == 0.0
    assert load_display({'tone_contrast': 0.3}).tone_contrast == 0.3


def test_curve_matters_only_when_the_player_tone_maps():
    assert curve_in_use(DisplaySetup(), None) is True
    assert curve_in_use(DisplaySetup(mode='sdr', tone_mapper='display'), HDR) is True    # SDR: always the player
    assert curve_in_use(DisplaySetup(mode='hdr10', tone_mapper='display'), None) is False
    assert curve_in_use(DisplaySetup(tone_mapper='display'), HDR) is False
    assert curve_in_use(DisplaySetup(tone_mapper='display'), SDR) is True
    assert curve_in_use(DisplaySetup(tone_mapper='display-dynamic'), None) is None
    # A manual peak makes mpv fit the source to it, with the curve (test_tone_mapping_mpv).
    assert curve_in_use(DisplaySetup(tone_mapper='display', peak=400), HDR) is True
    assert curve_in_use(DisplaySetup(mode='hdr10', tone_mapper='display', peak=400), None) is True
    assert tone_summary(DisplaySetup()) == 'Auto · peak detection on'
    assert tone_summary(DisplaySetup(tone_curve='bt.2390', tone_peak_detect=False, tone_contrast=0.3)) == (
        'BT.2390 · peak detection off · contrast recovery 0.3')


def test_tone_changes_apply_live_without_rca(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        held = []
        monkeypatch.setattr(window, 'rca_job_changing', lambda target=True: held.append(target))
        fake.clear()
        window.set_display_setup(tone_curve='bt.2390')
        window.set_display_setup(tone_peak_detect=False)
        window.set_display_setup(tone_contrast=0.5)
        assert held == []                                   # after the hooks: RCA's programs are unaffected
        sent = [a[1:] for a in fake.named('set_property')]
        assert sent == [('tone-mapping', 'bt.2390'), ('hdr-compute-peak', 'no'), ('hdr-contrast-recovery', 0.5)]
        assert not fake.named('vf')
        texts = [a[1] for a in fake.named('show-text')]
        assert texts[0] == 'Tone curve: BT.2390 · peak detection on'
        assert texts[-1] == 'Tone curve: BT.2390 · peak detection off · contrast recovery 0.5'
        # Changed during a video, they are that video's (local_film, design 11.29): the settings
        # keep the defaults until Use for every video.
        values = window.settings
        assert (values.value('display/tone_curve'), values.value('display/tone_peak_detect'),
                values.value('display/tone_contrast')) == ('auto', 'true', '0')
        from luxacris import local_film
        local_film.feature_of(window).save_to_preset()
        assert (values.value('display/tone_curve'), values.value('display/tone_peak_detect'),
                values.value('display/tone_contrast')) == ('bt.2390', 'false', '0.5')
        # An output change still steps RCA aside.
        window.set_display_setup(mode='sdr')
        assert held == [True]
        # The display tone-maps: the curve is kept but unused, and the toast says so.
        window.set_display_setup(mode='hdr10', tone_mapper='display')
        window.set_display_setup(tone_curve='hable')
        assert [a[1] for a in fake.named('show-text')][-1] == (
            'Tone curve: Hable · peak detection off · contrast recovery 0.5 · not used: the display tone-maps')
    finally:
        window.close()


def test_restored_settings_reach_mpv_and_the_menu(tmp_path, monkeypatch, media):
    window, fake = make_window(tmp_path, monkeypatch, settings={
        'display/tone_curve': 'spline', 'display/tone_peak_detect': 'false', 'display/tone_contrast': '0.3'})
    try:
        setup = window.display_setup()
        assert (setup.tone_curve, setup.tone_peak_detect, setup.tone_contrast) == ('spline', False, 0.3)
        args = window.display.arguments()
        assert {'--tone-mapping=spline', '--hdr-compute-peak=no', '--hdr-contrast-recovery=0.3'} <= set(args)
        # The gear menu shows them (there is no Advanced window: design 11.1).
        menu = window.settings_menu
        assert window.advanced is None and menu.curve_value() == 'Spline'
        menu.options('tone_curve')
        names = {b.accessibleName() for b in menu.body.findChildren(QPushButton)}
        assert 'Dynamic peak detection off' in names and slider_names(menu) == ['Contrast recovery 0.3']
        window.set_display_setup(tone_curve='clip', tone_peak_detect=True, tone_contrast=0.0)
        setup = window.display_setup()
        assert (setup.tone_curve, setup.tone_peak_detect, setup.tone_contrast) == ('clip', True, 0.0)
        window.set_display_setup(mode='hdr10', tone_mapper='display')
        assert menu.curve_value() == 'Not used · display tone-maps'
    finally:
        window.close()


def test_popup_tone_pages(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    buttons = lambda: {b.accessibleName(): b for b in menu.body.findChildren(QPushButton) if b.accessibleName()}
    try:
        assert 'tone_curve' in DISPLAY_PAGES and 'tone_contrast' not in DISPLAY_PAGES    # display_menu, both players
        assert menu.PARENTS['tone_curve'] == 'display'
        menu.open_page('display')
        buttons()['Tone curve Auto · Spline'].click()     # Auto names libplacebo's pick (design 10 R1)
        assert menu.page == 'tone_curve'
        names = buttons()
        assert {'BT.2390', 'Spline', 'ST 2094-40', 'ST 2094-10', 'BT.2446a', 'Hable', 'Mobius', 'Clip',
                'Auto Spline', 'Dynamic peak detection on'} <= set(names)
        assert slider_names(menu) == ['Contrast recovery Off']          # a slider
        assert step_titles(menu, 'Contrast recovery') == ['Off', '0.3', '0.5']
        names['BT.2390'].click()
        assert window.display_setup().tone_curve == 'bt.2390' and menu.page == 'tone_curve'
        assert menu.focusWidget() is None or menu.focusWidget().accessibleName().startswith('BT.2390')
        buttons()['Dynamic peak detection on'].click()
        assert window.display_setup().tone_peak_detect is False
        pick(menu, 'Contrast recovery', '0.3')
        assert window.display_setup().tone_contrast == 0.3 and menu.page == 'tone_curve'
        assert slider_names(menu) == ['Contrast recovery 0.3']
        # Who tone-maps stays a separate setting; with the display tone-mapping the page says so.
        window.set_display_setup(mode='hdr10', tone_mapper='display')
        menu.open_page('display')
        assert 'Tone curve Not used · display tone-maps' in buttons()
        assert 'Tone mapping by Display' in buttons()
        menu.open_page('tone_curve')
        notes = [label.text() for label in menu.body.findChildren(QLabel)]
        assert any('has no effect' in text for text in notes)
    finally:
        menu.hide()
        window.close()


def test_info_overlay_names_the_curve_for_hdr_sources(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.set_display_setup(tone_curve='st2094-40')
        assert window.display.tone_line() == ''   # SDR source
        window._event({'event': 'property-change', 'name': 'video-params', 'data': PQ_VIDEO})
        # No HDR10+ in the file: the curve has no HDR10+ curve to follow, and says so (off means off)
        assert window.display.tone_line().startswith(
            'Tone mapping: player · ST 2094-40 · measured peak · no HDR10+ in this file')
        assert window.settings_menu.curve_value() == 'ST 2094-40 · no HDR10+ in this file'
        menu = window.settings_menu
        menu.open_page('tone_curve')
        assert 'ST 2094-40 No HDR10+ in this file' in {b.accessibleName() for b in menu.body.findChildren(QPushButton)}
        menu.hide()
        assert any(line.endswith(window.display.tone_line()) for line in window.info_lines())  # under Processing
        hdr10plus = {**PQ_VIDEO, 'scene-max-r': 113.7, 'scene-max-g': 111.5, 'scene-max-b': 102.2,
                     'scene-avg': 20.5, 'max-pq-y': 0.52, 'avg-pq-y': 0.35}
        window._event({'event': 'property-change', 'name': 'video-params', 'data': hdr10plus})
        assert window.display.tone_line().startswith(
            'Tone mapping: player · ST 2094-40 · dynamic: HDR10+ scene data and curve')
        assert window.settings_menu.curve_value() == 'ST 2094-40'
        # libplacebo's passes, once read, decide: a peak-detection pass means the measured peak
        window.set_display_setup(tone_curve='auto')
        assert window.display.passes is None    # read before the change: the old curve's passes
        window.display.passes = ['peak detection', 'spline tone map (1000 -> 203)']
        assert window.display.tone_line().startswith(
            'Tone mapping: player · Auto · Spline · measured peak · HDR10+ scene data not used · 1000 → 203 nits')
        window.display.passes = None
        window.set_display_setup(tone_curve='st2094-40')
        window.set_display_setup(mode='hdr10', tone_mapper='display')
        assert window.display.tone_line().startswith('Tone mapping: display · HDR10 metadata')
    finally:
        window.close()


def test_local_player_dithers_for_the_probed_display_depth(tmp_path, monkeypatch, media):
    """The probed monitor's bits per colour cap the swapchain depth for dithering, and a
    re-probe (another monitor) re-plans it: rgb10a2 on an 8-bit desktop is 8-bit output."""
    from luxacris import display_probe
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window._event({'event': 'property-change', 'name': 'container-fps', 'data': 23.976})
        window._event({'event': 'property-change', 'name': 'video-target-params/pixelformat', 'data': 'rgb10a2'})
        assert window.output_depth == 10                       # display unknown: the format's depth
        monkeypatch.setattr(display_probe, 'display_info',
                            lambda target=None: DisplayInfo(device=r'\\.\DISPLAY2', bits_per_color=8))
        window.display.probe()
        assert window.output_depth == 8 and window.dither_status == 'Error diffusion · 8-bit output · 23.976 fps video'
        monkeypatch.setattr(display_probe, 'display_info',
                            lambda target=None: DisplayInfo(device=r'\\.\DISPLAY1', bits_per_color=10))
        window.display.probe()
        assert window.output_depth == 10 and ' · 10-bit output · ' in window.dither_status
    finally:
        window.close()


def test_local_output_line_names_the_depth_an_8_bit_display_gets(tmp_path, monkeypatch, media):
    """The I overlay's Output line on an 8-bit desktop behind the 10-bit swapchain both APIs
    pick for SDR: libplacebo dithers to 8 bits, so the line says 8-bit and names the
    swapchain; a 10-bit display (or one not known) keeps the format's depth."""
    from luxacris import display_probe
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.loaded = True
        target = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 203.0, 'colorlevels': 'full'}
        window._event({'event': 'property-change', 'name': 'video-target-params/pixelformat', 'data': 'rgb10a2'})
        window._event({'event': 'property-change', 'name': 'video-target-params', 'data': target})
        assert window.display.output_lines()[0] == 'Output: SDR · BT.1886 · BT.709 · 10-bit · full range (0–255)'
        monkeypatch.setattr(display_probe, 'display_info',
                            lambda target=None: DisplayInfo(device=r'\\.\DISPLAY2', bits_per_color=8))
        window.display.probe()
        assert window.display.output_lines()[0] == (
            'Output: SDR · BT.1886 · BT.709 · 8-bit (10-bit swapchain) · full range (0–255)')
        monkeypatch.setattr(display_probe, 'display_info',
                            lambda target=None: DisplayInfo(device=r'\\.\DISPLAY1', bits_per_color=10))
        window.display.probe()
        assert ' · 10-bit · ' in window.display.output_lines()[0]
    finally:
        window.close()
