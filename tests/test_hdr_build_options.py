# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The switches for options only the player's own mpv build has (display_output.BUILD_OPTIONS): Measure scenes
ahead on the Tone curve page, and three switches for more of the Dolby Vision metadata. On by default; each
option goes to an mpv only when that mpv carries the patch that adds it, and a row says when it does not."""
from dataclasses import replace

from luxacris import display_integration, display_menu, picture_status as ps
from luxacris.display_output import (BUILD_OPTIONS, DV_LEVELS, DisplaySetup, build_options, display_arguments,
                                     display_properties, dump_display, load_display)
from test_local_player import make_window, no_display_probe, qapp  # noqa: F401

ALL = frozenset(BUILD_OPTIONS)
PQ = {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1000.0, 'max-cll': 0.0}


def rows(window, page):
    return {row['title']: row for row in display_menu.display_rows(window, page) if row.get('title')}


def test_the_options_go_only_to_an_mpv_that_has_them():
    assert not set(BUILD_OPTIONS) & set(display_properties(DisplaySetup()))
    props = display_properties(DisplaySetup(), options=ALL)
    assert {key: props[key] for key in BUILD_OPTIONS} == dict.fromkeys(BUILD_OPTIONS, 'yes')    # on by default
    off = DisplaySetup(scene_ahead=False, dv_offsets=False, dv_trims=False, dv_levels=False)
    assert {key: display_properties(off, options=ALL)[key] for key in BUILD_OPTIONS} == dict.fromkeys(
        BUILD_OPTIONS, 'no')
    on = DisplaySetup()
    some = display_properties(on, options=frozenset({'hdr-offsets', 'hdr-trims'}))
    assert (some['hdr-offsets'], some['hdr-trims']) == ('yes', 'yes') and not set(DV_LEVELS) & set(some)
    # Nothing is measured ahead for a display that tone-maps.
    assert display_properties(DisplaySetup(mode='hdr10', tone_mapper='display'), options=ALL)['hdr-scene-ahead'] == 'no'
    assert display_properties(DisplaySetup(mode='hdr10'), options=ALL)['hdr-scene-ahead'] == 'yes'
    # Measuring ahead is peak detection's: off with it.
    assert display_properties(DisplaySetup(scene_ahead=True, tone_peak_detect=False),
                              options=ALL)['hdr-scene-ahead'] == 'no'
    # An mpv starts without them (the start does not know its build): none is a start argument.
    assert not any(arg.startswith(tuple(f'--{key}' for key in BUILD_OPTIONS)) for arg in display_arguments(on))
    assert build_options(None) == frozenset()


def test_the_switches_persist_on_by_default():
    setup = DisplaySetup()
    assert (setup.scene_ahead, setup.dv_offsets, setup.dv_trims, setup.dv_levels) == (True,) * 4
    off = DisplaySetup(scene_ahead=False, dv_trims=False)
    assert load_display(dump_display(off)) == off
    assert load_display({'dv_levels': 'maybe'}).dv_levels is True
    assert load_display({}) == setup


def test_the_tone_mapping_line_says_measured_ahead():
    detected = ['map frame (hwdec)', 'peak detection', 'spline tone map (1000 -> 400)']
    ahead = ['map frame (hwdec)', 'spline tone map (1000 -> 400)']
    assert ps.tone_metadata(PQ, detected, 'spline', ahead=False) == 'measured peak'
    assert ps.tone_metadata(PQ, ahead, 'spline', ahead=True) == 'measured ahead per scene'
    # Waiting for a cut, the frames still have their peak detected.
    assert ps.tone_metadata(PQ, detected, 'spline', ahead=True) == 'measured peak'
    assert ps.tone_metadata(PQ, None, 'spline', ahead=True) == 'measured ahead per scene'


def test_the_rows_say_what_this_mpv_and_video_do(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        tone, dv = rows(window, 'tone_curve'), rows(window, 'dolby_vision')
        assert tone['Measure scenes ahead']['value'] == display_menu.NOT_IN_BUILD
        assert all(dv[title]['value'] == display_menu.NOT_IN_BUILD for title, *_ in display_menu.DV_EXTRAS)
        window.display.options = ALL
        assert tone['Measure scenes ahead']['checked'] is True              # on by default
        window.set_display_setup(scene_ahead=False, dv_trims=False)
        assert rows(window, 'tone_curve')['Measure scenes ahead']['value'] == ''
        assert dict(fake.sets()).get('hdr-scene-ahead') == 'no'
        window.set_display_setup(scene_ahead=True, dv_trims=True)
        sent = dict(fake.sets())
        assert (sent.get('hdr-scene-ahead'), sent.get('hdr-trims')) == ('yes', 'yes')
        assert rows(window, 'tone_curve')['Measure scenes ahead']['value'] == ''      # the switch says it
        assert rows(window, 'dolby_vision')['Trims for this display']['value'] == ''
        window.loaded = True
        for state, value in (('in use', 'On · in use'), ('waiting for a cut', 'On · from the next scene'),
                             ('off: the video is not PQ (HDR10)', 'On · HDR10 (PQ) video only'),
                             ('off: decoding ahead failed', 'On · could not run: decoding ahead failed'),
                             ('starting', 'On · starting')):
            window.display._scene_ahead_state(state)
            assert rows(window, 'tone_curve')['Measure scenes ahead']['value'] == value
        assert window.display.scene_ahead_used() is False
        window.display._scene_ahead_state('in use')
        assert window.display.scene_ahead_used() is True
        window.set_display_setup(tone_peak_detect=False)
        assert rows(window, 'tone_curve')['Measure scenes ahead']['value'] == 'On · needs Dynamic peak detection'
        assert window.display.scene_ahead_used() is False
        window.set_display_setup(tone_peak_detect=True, mode='hdr10', tone_mapper='display')
        assert dict(fake.sets()).get('hdr-scene-ahead') == 'no'           # nothing measured for the display
        assert rows(window, 'tone_curve')['Measure scenes ahead']['value'] == 'On · the display tone-maps'
        assert rows(window, 'dolby_vision')['Trims for this display']['value'] == 'On · the display tone-maps'
        # The display gives the tone mapping back without a settings change (a probe): mpv measures again from the
        # start, and the old state does not hold
        window.display.setup = replace(window.display.setup, tone_mapper='player')
        window.display.ahead_state = 'in use'
        window.display.apply()
        assert dict(fake.sets()).get('hdr-scene-ahead') == 'yes'
        assert window.display.ahead_state is None and window.display.ahead_watch.isActive()
        assert window.display.scene_ahead_used() is False
    finally:
        window.close()


def test_a_new_mpv_gets_the_options_its_build_has(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/dv_offsets': 'true'})
    try:
        monkeypatch.setattr(display_integration, 'build_options', lambda path: ALL)
        window.display.read_build_marks()
        assert window.display.options == ALL and dict(fake.sets()).get('hdr-offsets') == 'yes'
    finally:
        window.close()
