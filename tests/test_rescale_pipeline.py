# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Rescale pipeline editor (docs/local-player-design.md 11.18): its model (luxacris/rescale_pipeline.py),
what it saves, a saved chroma choice that is no longer offered, live re-apply in the player, the
browser's keys and pages, and the editor window of both desktop players. Windows stay off-screen
and never activate (tests/conftest.py background_window)."""
import json
import math
import re
from pathlib import Path

import pytest

from luxacris import rescale_pipeline as RP
from luxacris.config import (CHROMA_SCALERS, DEFAULT_CHROMA, DOUBLER, DOUBLER_MAX, DOUBLER_STREAM, SCALERS, RescalePolicy,
                          read_rescale_policy, rescale_bands, rescale_overrides)
from conftest import background_window, effects

DEFAULT = RescalePolicy()


# ------------------------------------------------------------------ the model
def test_the_defaults_as_the_editor_shows_them():
    assert RP.fields(DEFAULT) == RP.Fields(1.6, 'downscale', 'upscale', 'chroma', DOUBLER)    # Chroma: the default
    assert [(s.title, s.chain) for s in RP.segments(DEFAULT)] == [
        ('Below 1×', 'Downscale'), ('1× to 1.6×', 'Upscale'), ('1.6× to 2×', 'Double → Downscale'),
        ('Above 2×', 'Double → Upscale')]
    assert RP.summary(DEFAULT) == 'Defaults'


def test_the_chroma_choices_are_the_real_ones_without_lanczos_sharp():
    assert list(CHROMA_SCALERS) == ['chroma', 'spline36', 'bilinear'] and DEFAULT_CHROMA == 'chroma'
    assert [(o.value, o.label, o.reason) for o in RP.options(DEFAULT, 'chroma')] == [
        ('chroma', 'Chroma · detail', ''), ('spline36', 'Spline36 · neutral', ''), ('bilinear', 'Bilinear', '')]
    for unknown in ('ewa_lanczossharp', 'auto'):
        with pytest.raises(ValueError):
            RP.change(DEFAULT, 'chroma', unknown)


def test_each_change_makes_the_policy_the_shaders_run():
    p = RP.change(DEFAULT, 'double_from', 2.5)
    assert p.bands == rescale_bands(2.5) and p.chroma == DEFAULT.chroma
    p = RP.change(p, 'shrink', 'plain')
    assert p.bands == rescale_bands(2.5, downscale=False) and not p.downscales and p.upscales
    assert [s.chain for s in RP.segments(p)] == ['Mitchell', 'Upscale', 'Double → Upscale']
    p = RP.change(p, 'double_from', None)
    p = RP.change(p, 'enlarge', 'plain')
    assert p.bands == rescale_bands(math.inf, downscale=False, upscale=False) and not p.upscales
    assert [s.chain for s in RP.segments(p)] == ['Mitchell', 'Lanczos']
    assert RP.summary(p) == 'Custom · Double off, Mitchell below 1×, Lanczos from 1×'
    p = RP.change(p, 'chroma', 'bilinear')
    assert RP.summary(p) == 'Custom · Double off, Mitchell below 1×, Lanczos from 1×, chroma Bilinear'
    assert RP.change(p, 'reset') == DEFAULT


@pytest.mark.parametrize('key, value, reason', [
    ('shrink', 'plain', RP.NEEDS_GATE_2),               # Double from 1.6x: Downscale must take its picture down
    ('enlarge', 'plain', RP.NEEDS_NO_DOUBLE),           # Double on: Upscale must take its picture up
])
def test_a_choice_that_cannot_run_is_refused_and_nothing_else_changes(key, value, reason):
    with pytest.raises(ValueError, match=re.escape(reason)):
        RP.change(DEFAULT, key, value)
    option = next(o for o in RP.options(DEFAULT, key) if o.value == value)
    assert option.reason == reason


def test_a_threshold_that_needs_another_step_is_refused_not_made():
    plain_below = RP.change(RP.change(DEFAULT, 'double_from', 2.0), 'shrink', 'plain')
    with pytest.raises(ValueError, match=re.escape(RP.NEEDS_DOWNSCALE)):
        RP.change(plain_below, 'double_from', 1.6)
    assert RP.change(plain_below, 'double_from', 3).double_above == 3
    plain_above = RP.change(RP.change(DEFAULT, 'double_from', None), 'enlarge', 'plain')
    with pytest.raises(ValueError, match=re.escape(RP.NEEDS_UPSCALE)):
        RP.change(plain_above, 'double_from', 2.5)
    gates = {o.label: o.reason for o in RP.options(plain_below, 'double_from')}
    assert gates['1.6×'] == RP.NEEDS_DOWNSCALE and gates['2×'] == gates['3×'] == gates['Off'] == ''
    # each reason once, however many choices it blocks
    assert RP.explanations(RP.options(plain_above, 'double_from')) == ([RP.NEEDS_UPSCALE], [])


@pytest.mark.parametrize('value', ['1.6', True, False, float('nan'), -1, 0.99, 1, 1.02, 4.03, 1e9, [], {}])
def test_a_malformed_or_out_of_range_threshold_is_refused(value):
    with pytest.raises(ValueError):
        RP.change(DEFAULT, 'double_from', value)


def test_thresholds_from_1_05x_to_4x_snapped_to_the_step():
    """From one step above 1x (at 1x Upscale's band would hold 1:1 alone) to 4x, on the 0.05x grid."""
    assert RP.change(DEFAULT, 'double_from', 1.05).double_above == 1.05
    assert RP.change(DEFAULT, 'double_from', 1.03).double_above == 1.05
    assert RP.change(DEFAULT, 'double_from', 4).double_above == 4.0
    assert RP.change(DEFAULT, 'double_from', 1.63).double_above == 1.65
    assert RP.change(DEFAULT, 'double_from', 1.234).double_above == 1.25
    assert RP.change(DEFAULT, 'double_from', math.inf).double_above == math.inf
    assert [s.title for s in RP.segments(RP.change(DEFAULT, 'double_from', 1.05))][:2] == ['Below 1×', '1× to 1.05×']


@pytest.mark.parametrize('value, snapped', [(1.625, 1.65), (1.675, 1.7), (1.725, 1.75), (2.025, 2.05),
                                            (1.075, 1.1), (1.624, 1.6), (1.626, 1.65), (3.975, 4.0)])
def test_a_half_step_rounds_up_never_to_the_even_step(value, snapped):
    """round() would take 1.625 to 1.6 and 1.675 to 1.7: half-steps go up, whichever step is even."""
    from luxacris.config import snap_gate
    assert snap_gate(value) == snapped
    assert RP.change(DEFAULT, 'double_from', value).double_above == snapped


def test_a_saved_threshold_is_read_on_the_step():
    """Both players read saved data alike (config.read_rescale_policy): a float a hair off the grid is
    the step, said nowhere; one off the grid runs the nearest step, said."""
    from luxacris.config import rescale_data
    near = rescale_data(DEFAULT)
    near['bands'][1]['upto'] = 1.6000001
    assert read_rescale_policy(near) == (DEFAULT, [])
    assert RP.summary(read_rescale_policy(near)[0]) == 'Defaults'
    off = rescale_data(DEFAULT)
    off['bands'][1]['upto'] = 1.63
    policy, problems = read_rescale_policy(off)
    assert policy.double_above == 1.65 and problems == [
        "bands: Double's threshold 1.63x is not a step of 0.05x: 1.65x runs"]


@pytest.mark.parametrize('key, value', [('shrink', 'upscale'), ('enlarge', 'downscale'), ('shrink', None),
                                        ('chroma', 'mitchell'), ('double', 'nope'), ('double', 3), ('bands', [])])
def test_unknown_values_and_keys_are_refused(key, value):
    with pytest.raises(ValueError):
        RP.change(DEFAULT, key, value)


def double_max(monkeypatch, ships):
    """A build with Double Max's weights or without them, whichever this tree ships."""
    from luxacris import doubler
    real = doubler.shipped
    if ships:
        monkeypatch.setitem(SCALERS, DOUBLER_MAX, 'Double Max · learned')
    else:
        monkeypatch.delitem(SCALERS, DOUBLER_MAX, raising=False)
    monkeypatch.setattr(doubler, 'shipped', lambda model: ships if model == 'max' else real(model))


@pytest.mark.parametrize('ships', [True, False], ids=['shipped', 'not in this build'])
def test_double_max_is_offered_only_where_its_weights_ship(monkeypatch, ships):
    monkeypatch.delitem(SCALERS, DOUBLER_STREAM, raising=False)      # Double Stream: its own test below
    double_max(monkeypatch, ships)
    names = [o.label for o in RP.options(DEFAULT, 'double')]
    if ships:
        assert names == ['Double Movie', 'Double Max']
        return
    assert names == ['Double Movie']
    # without its weights and without a saved policy asking for it, nothing names Double Max
    # (docs/dev/names.md)
    texts = json.dumps([RP.menu_rows(DEFAULT, {}, page) for page in RP.PAGES], ensure_ascii=False)
    assert 'Double Max' not in texts and RP.explanations(RP.options(DEFAULT, 'double')) == ([], [])
    with pytest.raises(ValueError, match=RP.NOT_IN_BUILD):
        RP.change(DEFAULT, 'double', DOUBLER_MAX)
    # a saved Double Max (another build) is named only in its reason, and cannot be chosen again
    saved = RescalePolicy(double=DOUBLER_MAX)
    assert [(o.label, o.reason) for o in RP.options(saved, 'double')] == [
        ('Double Movie', ''), ('Double Max', RP.NOT_IN_BUILD)]
    assert RP.options(saved, 'double')[1].reason.short == 'Not in this build'
    assert RP.change(saved, 'double', DOUBLER).double == DOUBLER


def test_double_stream_is_an_opt_in_choice_of_the_window_and_the_browsers_pages_alike(monkeypatch):
    """Double Stream (opt-in only) is a Double model where b.json ships, offered alike in the desktop players'
    editor window and on the browser's in-page pages (the desktop player renders the video there): the same
    choices in the same order, its label and note saying what it trades, the note on the page a muted line as
    the window has it; browser_protocol takes it, and a saved one is checked and can be chosen again. Double
    Movie stays the default; the main page says nothing more of it. A build without b.json names it only for a
    saved policy, greyed with its reason."""
    from luxacris import browser_protocol
    monkeypatch.setitem(SCALERS, DOUBLER_STREAM, 'Double Stream · learned')
    double_max(monkeypatch, True)
    model = RP.options(DEFAULT, 'double')
    assert model[1] == RP.Option(DOUBLER_STREAM, 'Double Stream · faster, less faithful', '', RP.STREAM_NOTE)
    note = ('Double Stream: with Restore, about 40 % less GPU time than Double Movie; on clean video 1.7 dB '
            'below it (PSNR), with more flicker')
    assert RP.explanations(model)[1] == [note]
    chosen = RP.change(DEFAULT, 'double', DOUBLER_STREAM)
    assert chosen.double == DOUBLER_STREAM and RP.summary(chosen) == 'Custom · Double Stream'
    assert RP.current_value(chosen, 'double') == 'Double Stream'
    # the browser's page: the model's choices, Double Movie the default, the checked one the policy's
    for policy in (DEFAULT, chosen):
        page = RP.menu_rows(policy, {}, 'pipeline_double')
        assert [(r['title'], r['change'], r.get('enabled', True), r.get('value'), r.get('checked', False),
                 r.get('tip', '')) for r in page if r['kind'] == 'choice'] == [
            ('Double Movie', {'rescaleDouble': DOUBLER}, True, 'Default', policy.double == DOUBLER, ''),
            (RP.STREAM_LABEL, {'rescaleDouble': DOUBLER_STREAM}, True, None, policy.double == DOUBLER_STREAM,
             RP.STREAM_NOTE),
            ('Double Max', {'rescaleDouble': DOUBLER_MAX}, True, None, False, '')]
        assert [r for r in page if r['kind'] != 'choice'] == [{'kind': 'note', 'tone': 'muted', 'text': note}]
    main = RP.menu_rows(chosen, {}, 'pipeline')
    assert next(r for r in main if r.get('page') == 'pipeline_double')['value'] == 'Double Stream'
    assert [r for r in main if r['kind'] == 'note'] == []
    assert browser_protocol.validate_picture({'rescaleDouble': DOUBLER_STREAM}) == {'rescaleDouble': DOUBLER_STREAM}
    # a build without b.json: a saved Double Stream is named only in its reason, on the page as in the window
    monkeypatch.delitem(SCALERS, DOUBLER_STREAM)
    assert DOUBLER_STREAM not in [o.value for o in RP.options(DEFAULT, 'double')]
    assert 'Double Stream' not in json.dumps(RP.menu_rows(DEFAULT, {}, 'pipeline_double'), ensure_ascii=False)
    with pytest.raises(ValueError, match='Double Stream is not in this build'):
        RP.change(DEFAULT, 'double', DOUBLER_STREAM)       # what the page sends is refused by the player's rule
    missing = next(o for o in RP.options(chosen, 'double') if o.value == DOUBLER_STREAM)
    assert (missing.label, missing.reason, missing.reason.short) == (
        'Double Stream', 'Double Stream is not in this build', 'Not in this build')
    row = next(r for r in RP.menu_rows(chosen, {}, 'pipeline_double') if r.get('change') == {'rescaleDouble': DOUBLER_STREAM})
    assert (row['title'], row['checked'], row['enabled'], row['value'], row['tip']) == (
        'Double Stream', True, False, 'Not in this build', 'Double Stream is not in this build')


def test_a_choices_note_is_a_muted_line_on_the_page_and_chroma_off_a_warning(monkeypatch):
    """On the browser's pages a choice's note (Double Max's on a GPU without matrix cores) is a muted line, as the
    editor window says it under its list; that Chroma is off for this video stays a warning."""
    monkeypatch.delitem(SCALERS, DOUBLER_STREAM, raising=False)
    double_max(monkeypatch, True)
    why = 'Needs matrix cores (Vulkan only): Upscale enlarges in its place here'
    page = RP.menu_rows(DEFAULT, {'doubleMax': why}, 'pipeline_double')
    assert [r for r in page if r['kind'] == 'note'] == [
        {'kind': 'note', 'tone': 'muted', 'text': 'Double Max: needs matrix cores (Vulkan only): Upscale enlarges in its place here'}]
    page = RP.menu_rows(DEFAULT, {'chromaOff': 'its shader failed'}, 'pipeline_chroma')
    assert [r for r in page if r['kind'] == 'note'] == [
        {'kind': 'note', 'tone': 'warning', 'text': 'Chroma is off for this video: its shader failed. Spline36 scales the chroma.'}]


@pytest.mark.parametrize('bands', [
    'x', [], [{'below': 1.0, 'chain': ['downscale']}],
    # overlapping, out of order, a step the shaders do not have, a threshold out of range
    [{'below': 1.0, 'chain': ['downscale']}, {'upto': 0.8, 'chain': ['upscale']}, {'upto': None, 'chain': ['double', 'upscale']}],
    [{'below': 1.0, 'chain': ['downscale']}, {'upto': 1.6, 'chain': ['upscale']},
     {'upto': 1.4, 'chain': ['double', 'downscale']}, {'upto': None, 'chain': ['double', 'upscale']}],
    [{'below': 1.0, 'chain': ['sharpen']}, {'upto': None, 'chain': ['upscale']}],
    [{'below': 1.0, 'chain': ['downscale']}, {'upto': 5.0, 'chain': ['upscale']}, {'upto': None, 'chain': ['double', 'upscale']}],
    # Mitchell below 1x with Double below 2x: Downscale would have to take the doubled picture down
    [{'below': 1.0, 'chain': []}, {'upto': 1.6, 'chain': ['upscale']}, {'upto': 2.0, 'chain': ['double', 'downscale']},
     {'upto': None, 'chain': ['double', 'upscale']}],
])
def test_saved_bands_that_cannot_run_keep_the_default_bands_and_say_so(bands):
    policy, problems = read_rescale_policy({'bands': bands, 'chroma': 'bilinear'})
    assert policy.bands == DEFAULT.bands and policy.chroma == 'bilinear'
    assert len(problems) == 1 and problems[0].startswith('bands: '), problems


def test_only_overrides_are_saved_and_read_back_the_same():
    assert rescale_overrides(DEFAULT) == {}
    chroma = RP.change(DEFAULT, 'chroma', 'bilinear')
    assert rescale_overrides(chroma) == {'chroma': 'bilinear'}
    plain = RP.change(RP.change(DEFAULT, 'double_from', 2.5), 'shrink', 'plain')
    saved = rescale_overrides(plain)
    assert set(saved) == {'bands'}
    assert read_rescale_policy(json.loads(json.dumps(saved))) == (plain, [])


def test_the_live_line_follows_the_rescale_row():
    from luxacris import picture_status as ps
    scale = ps.Scaling((1920, 1080), (3456, 1944))
    assert RP.this_video(scale, 'On · Double → Downscale') == 'This video: 1.8× → Double, then Downscale'
    assert RP.this_video(scale, 'On · Upscale (Upscale failed on this GPU)') == (
        'This video: 1.8× → Upscale (Upscale failed on this GPU)')
    assert RP.this_video(scale, 'Off') == 'This video: 1.8× → Rescale is off (scaled plainly)'
    assert RP.this_video(None, 'On') == 'This video: size not known yet'
    assert RP.this_video(None, 'On', video=False) == 'No video open'
    assert RP.this_video(scale, 'On', compare=True) == 'This video: 1.8× → Compare shows the original (scaled plainly)'
    assert RP.this_video(scale, 'On') == 'This video: 1.8× → On'       # never an arrow to nothing
    assert RP.this_video(ps.Scaling((1920, 1080), (1440, 1080)), 'On · Downscale') == (
        'This video: 0.75× by 1× → Downscale')
    assert RP.current_band(DEFAULT, scale) == 2


# ------------------------------------------------------------------ the player
def _window(tmp_path, monkeypatch, name='player', local=False, **saved):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris import app as player
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    monkeypatch.setattr('luxacris.player_shaders.SHADER_CACHE', tmp_path / 'shaders')
    settings = QSettings(str(tmp_path / f'{name}.ini'), QSettings.Format.IniFormat)
    for key, value in saved.items():
        settings.setValue(key, value)
    if local:
        from luxacris.local_app import LocalPlayerWindow
        from luxacris.local_library import Library
        return LocalPlayerWindow(settings=settings, library=Library(tmp_path / f'{name}-library.json'))
    return player.PlayerWindow(settings=settings)


def _show(window, w, h, shown_w, shown_h):
    window.video_params = {'w': w, 'h': h, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
    window._video_format_changed()
    window.osd_dimensions = {'w': shown_w, 'h': shown_h, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
    window._scaling_changed()


def _loaded(props):
    names = [Path(s).name for s in effects(props['glsl-shaders'])]
    return {step for step, prefix in (('double', 'double-'), ('upscale', 'upscale'),
                                      ('downscale', 'downscale')) if any(n.startswith(prefix) for n in names)}


def test_a_change_applies_live_and_only_the_overrides_are_saved(tmp_path, monkeypatch):
    window = _window(tmp_path, monkeypatch)
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    try:
        window.set_picture({'deband': False, 'artifacts': False, 'sharpen': False})
        _show(window, 1920, 1080, 3456, 1944)
        assert _loaded(props) == {'double', 'upscale', 'downscale'}
        assert window.picture_values()['rescale'] == 'On · Double → Downscale'
        assert window.pipeline_state()['video'] == 'This video: 1.8× → Double, then Downscale'
        # Double from 2.5x: at 1.8x Upscale runs, at once
        window.change_rescale('double_from', 2.5)
        assert _loaded(props) == {'upscale', 'downscale'}
        assert window.picture_values()['rescale'] == 'On · Upscale'
        assert window.pipeline_state()['band'] == 1
        assert window.backend.last_log.endswith('Player: Rescale pipeline: Custom · Double from 2.5×')
        # Mitchell below 1x: Downscale is no longer loaded, the row names mpv's scaler
        window.change_rescale('shrink', 'plain')
        _show(window, 1920, 1080, 960, 540)
        assert 'downscale' not in _loaded(props) and 'downscale' not in window.active_shaders
        assert window.picture_values()['rescale'] == 'On · Mitchell'
        # Double off and Lanczos from 1x: nothing of Rescale's runs at 1.5x
        window.change_rescale('double_from', None)
        window.change_rescale('enlarge', 'plain')
        _show(window, 1920, 1080, 2880, 1620)
        assert _loaded(props) == set() and window.picture_values()['rescale'] == 'On · Lanczos'
        assert window.pipeline_state()['video'] == 'This video: 1.5× → Lanczos'
        # a refused change is said and changes nothing
        before = window.rescale_policy
        with pytest.raises(ValueError):
            window.change_rescale('double_from', 1.6)
        assert window.rescale_policy == before
        assert 'Rescale pipeline: Double from 1.6 not applied: ' in window.backend.last_log
    finally:
        window.close()
    assert [window.settings.value('pipeline/' + key) for key in ('shrink', 'enlarge', 'double_from')] == [
        'plain', 'plain', 'off']
    again = _window(tmp_path, monkeypatch)
    try:
        assert again.rescale_policy == before
    finally:
        again.close()
    # Reset: nothing is saved, so a later build's defaults reach every field
    again = _window(tmp_path, monkeypatch)
    try:
        again.change_rescale('reset')
        assert again.rescale_policy == DEFAULT
    finally:
        again.close()
    assert not any(key.startswith('pipeline/') for key in again.settings.allKeys())


def test_the_threshold_is_part_of_doubles_shader(tmp_path, monkeypatch):
    window = _window(tmp_path, monkeypatch)
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    try:
        _show(window, 1280, 720, 3840, 2160)
        first = {Path(s).name for s in effects(props['glsl-shaders']) if Path(s).name.startswith('double-')}
        window.change_rescale('double_from', 2.5)
        second = {Path(s).name for s in effects(props['glsl-shaders']) if Path(s).name.startswith('double-')}
        assert first and second and first != second
    finally:
        window.close()


def test_a_saved_unknown_chroma_gives_way_visibly(tmp_path, monkeypatch):
    """A saved chroma no build offers (here Lanczos · sharp's value, since retired) gives way to the
    default, Chroma (Spline36 where Chroma cannot run), the Playback log says so, and so does the
    editor until a chroma is chosen, Chroma included."""
    note = "the chroma upscaler ewa_lanczossharp is not known: Chroma runs instead"
    saved = {'rescalePolicy': json.dumps({'chroma': 'ewa_lanczossharp'})}
    window = _window(tmp_path, monkeypatch, **saved)
    try:
        assert window.rescale_policy.chroma == 'chroma' and window._chroma_scaler() == 'spline36'   # no video yet
        assert f'Player: Rescale settings: {note}' in window.backend.last_log
        assert window.pipeline_state()['notes'] == ['T' + note[1:]]
        rows = RP.menu_rows(window.rescale_policy, window.pipeline_state(), 'pipeline')
        assert {'kind': 'note', 'tone': 'info', 'text': 'T' + note[1:]} in rows
        editor = window.pipeline_editor
        editor.refresh()        # as on show
        assert [label.text() for label in editor._note_labels] == ['Note: T' + note[1:]]
        _choose(editor.chroma, 'chroma')          # the same chroma, chosen now: the note has been read
        assert window.pipeline_state()['notes'] == [] and editor._note_labels == []
        assert window.rescale_policy.chroma == 'chroma'
    finally:
        window.close()


def test_the_browser_keys_are_allowlisted_and_apply_like_the_editor(tmp_path, monkeypatch):
    from luxacris.browser_protocol import validate_picture
    for good in ({'rescaleDoubleFrom': 2.5}, {'rescaleDoubleFrom': None}, {'rescaleShrink': 'plain'},
                 {'rescaleEnlarge': 'upscale'}, {'rescaleDouble': DOUBLER}, {'rescaleReset': True},
                 {'chroma': 'bilinear'}):
        assert validate_picture(good) == good
    for bad in ({'rescaleDoubleFrom': '2'}, {'rescaleDoubleFrom': True}, {'rescaleDoubleFrom': float('nan')},
                {'rescaleDoubleFrom': 0.5}, {'rescaleDoubleFrom': 1}, {'rescaleDoubleFrom': 9},
                {'rescaleShrink': 'upscale'}, {'rescaleEnlarge': None}, {'rescaleDouble': 'nope'},
                {'rescaleReset': False}, {'chroma': 'mitchell'}, {'chroma': 'ewa_lanczossharp'}):
        with pytest.raises(ValueError):
            validate_picture(bad)
    window = _window(tmp_path, monkeypatch)
    try:
        window.set_picture({'rescaleDoubleFrom': 2.5})
        assert window.rescale_policy.double_above == 2.5
        window.set_picture({'rescaleDoubleFrom': 2.43})     # on the step, as in the window
        assert window.rescale_policy.double_above == 2.45
        window.set_picture({'rescaleShrink': 'plain'})
        assert not window.rescale_policy.downscales
        before = window.rescale_policy
        window.set_picture({'rescaleDoubleFrom': 1.6})      # refused, said, nothing changed
        assert window.rescale_policy == before and 'not applied' in window.backend.last_log
        window.set_picture({'rescaleReset': True})
        assert window.rescale_policy == DEFAULT
    finally:
        window.close()


def gate_lines(rows):
    """The lines under the pipeline page's Double from slider: each reason a threshold cannot be chosen."""
    at = next(i for i, r in enumerate(rows) if r['kind'] == 'slider' and r['title'] == 'Double from')
    lines = []
    for row in rows[at + 1:]:
        if row['kind'] != 'section':
            break
        lines.append(row['text'])
    return lines


def test_the_browser_pages_offer_what_the_model_offers(tmp_path, monkeypatch):
    """Every pipeline page's choices are rescale_pipeline.options, a blocked one disabled with its reason as its
    tip, each returning to the pipeline page; the main page links every field and says each reason a threshold
    of Double from cannot be chosen once, under its slider."""
    from luxacris.player_ui import PIPELINE_PAGES, menu_pages
    window = _window(tmp_path, monkeypatch)
    try:
        window.change_rescale('double_from', None)
        window.change_rescale('enlarge', 'plain')
        menu = menu_pages(window, PIPELINE_PAGES)
        main = menu['pipeline']
        assert main['parent'] == 'post' and main['title'] == 'Rescale pipeline'
        assert main['rows'][0]['kind'] == 'bands' and [b['chain'] for b in main['rows'][0]['bands']] == [
            'Downscale', 'Lanczos']
        assert [r['page'] for r in main['rows'] if r['kind'] == 'link'] == [
            'pipeline_shrink', 'pipeline_enlarge', 'pipeline_chroma', 'pipeline_double']
        # Double from: a slider over the thresholds, Off at its high end
        gate = next(r for r in main['rows'] if r['kind'] == 'slider')
        model = RP.options(window.rescale_policy, 'double_from')
        assert gate['title'] == 'Double from' and gate['value'] == 'Off' and 'pipeline_gate' not in menu
        assert [(s['label'], s['title'], s.get('enabled', True), s.get('tip', '')) for s in gate['steps']] == [
            (o.label.removesuffix('×'), o.label, not o.reason, o.reason or ('Default' if o.value == 1.6 else ''))
            for o in model]
        assert [s['title'] for s in gate['steps'] if s.get('checked')] == ['Off'] and gate['steps'][-1]['title'] == 'Off'
        assert all(list(s['change']) == ['rescaleDoubleFrom'] for s in gate['steps'])
        assert gate_lines(main['rows']) == [RP.NEEDS_UPSCALE]
        reset = next(r for r in main['rows'] if r.get('title') == 'Reset to defaults')
        assert reset['enabled'] and reset['change'] == {'rescaleReset': True}
        for page, (key, picture_key) in RP._PAGE_FIELDS.items():
            assert menu[page]['parent'] == 'pipeline'
            rows = menu[page]['rows']
            choices = [r for r in rows if r['kind'] == 'choice']
            model = RP.options(window.rescale_policy, key, window.pipeline_state()['doubleMax'])
            assert [(r['title'], r.get('enabled', True), r.get('tip', '')) for r in choices] == [
                (o.label, not o.reason, o.tip) for o in model], page
            assert all(r['next'] == 'pipeline' and list(r['change']) == [picture_key] for r in choices)
            assert not [r for r in rows if r['kind'] == 'section'], page       # a reason is said on its choice
    finally:
        window.close()


def test_a_model_chosen_on_the_page_runs_and_is_read_again_from_the_saved_choice(tmp_path, monkeypatch):
    """The page's Double Stream row, sent as the in-page menu sends it (the bridge's picture action, through its
    allowlist): the renderer gets Double Stream's shader at once, the choice is saved, and a player started on the
    same settings runs it and shows it checked on its page."""
    import os
    from luxacris.browser_bridge import BrowserBridge
    from luxacris.player_ui import PIPELINE_PAGES, menu_pages
    monkeypatch.setitem(SCALERS, DOUBLER_STREAM, 'Double Stream · learned')
    window = _window(tmp_path, monkeypatch)
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    bridge = BrowserBridge(window, name=f'luxacris-page-double-{os.getpid()}-{id(window)}')
    try:
        window.set_picture({'deband': False, 'artifacts': False, 'sharpen': False})
        _show(window, 1920, 1080, 3456, 1944)
        assert window.doubler_model == 'clean'
        bridge.page_video, window.loaded = 'aqz-KE-bpKQ', True
        row = next(r for r in menu_pages(window, PIPELINE_PAGES)['pipeline_double']['rows']
                   if r.get('change') == {'rescaleDouble': DOUBLER_STREAM})
        bridge.handle({'action': 'picture', 'video': 'aqz-KE-bpKQ', 'page': row['next'], 'value': row['change']})
        assert window.rescale_policy.double == DOUBLER_STREAM and window.doubler_model == 'streamed'
        assert any('streamed' in Path(s).name for s in effects(props['glsl-shaders'])), props['glsl-shaders']
    finally:
        bridge.close()
        window.close()
    again = _window(tmp_path, monkeypatch)
    try:
        _show(again, 1920, 1080, 3456, 1944)
        assert again.rescale_policy.double == DOUBLER_STREAM and again.doubler_model == 'streamed'
        assert next(r for r in menu_pages(again, PIPELINE_PAGES)['pipeline_double']['rows']
                    if r.get('change') == {'rescaleDouble': DOUBLER_STREAM}).get('checked')
    finally:
        again.close()


def test_a_greyed_choice_says_why_on_its_own_row(tmp_path, monkeypatch):
    """With the defaults (Double from 1.6×) Mitchell below 1× cannot be chosen, and the choice itself says why: in
    short beside its name, whole as its tip, on the browser's page and in the editor window's list alike; no line
    of its own under the choices says it (one there was not taken as the reason). From 1×'s Lanczos the same."""
    from PySide6.QtWidgets import QLabel
    window = _window(tmp_path, monkeypatch)
    try:
        editor = window.pipeline_editor
        editor.refresh()
        for page, combo, label, short, reason in (
                ('pipeline_shrink', editor.shrink, "Mitchell · mpv's scaler", 'Needs Double from 2× or more, or off',
                 RP.NEEDS_GATE_2),
                ('pipeline_enlarge', editor.enlarge, "Lanczos · mpv's scaler", 'Needs Double off', RP.NEEDS_NO_DOUBLE)):
            rows = RP.menu_rows(window.rescale_policy, window.pipeline_state(), page)
            assert [r for r in rows if r['kind'] != 'choice'] == [], page
            row = next(r for r in rows if r['title'] == label)
            assert (row['enabled'], row['value'], row['tip']) == (False, short, reason)
            item = combo.model().item(combo.findData('plain'))
            assert (item.text(), item.isEnabled(), item.toolTip()) == (f'{label} · {RP.lower_first(short)}', False,
                                                                       reason)
            assert not [text.text() for text in editor.findChildren(QLabel) if reason in text.text()], page
    finally:
        window.close()


def test_a_failure_naming_no_shader_is_blamed_on_a_shader_that_runs_here(tmp_path, monkeypatch):
    """With mpv's Lanczos chosen and Double off, only Downscale is loaded while the picture is
    enlarged: a failure naming no shader is not Downscale's (it does not run at an enlargement).
    Spline36 chosen: Chroma, the default, would be a suspect too (tests/test_chroma.py)."""
    window = _window(tmp_path, monkeypatch)
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    failure = '[vo/gpu-next/libplacebo] Failed compiling shader'
    try:
        window.set_picture({'deband': False, 'artifacts': False, 'sharpen': False, 'denoise': False})
        window.change_rescale('chroma', 'spline36')
        window.change_rescale('double_from', None)
        window.change_rescale('enlarge', 'plain')
        _show(window, 1920, 1080, 2880, 1620)
        assert window.active_shaders & {'upscale', 'downscale', 'double'} == {'downscale'}
        assert window._shader_culprit(failure) is None
        _show(window, 1920, 1080, 960, 540)
        assert window._shader_culprit(failure) == 'downscale'
        # Mitchell below 1x: at a shrink Downscale is not loaded, and at an enlargement Upscale is blamed
        window.change_rescale('reset')
        window.change_rescale('chroma', 'spline36')
        window.change_rescale('double_from', 2.0)
        window.change_rescale('shrink', 'plain')
        _show(window, 1920, 1080, 960, 540)
        assert 'downscale' not in window.active_shaders and window._shader_culprit(failure) is None
        _show(window, 1920, 1080, 2880, 1620)
        assert window._shader_culprit(failure) == 'upscale'
    finally:
        window.close()


def test_a_change_ends_compare_from_every_view(tmp_path, monkeypatch):
    """As every Post-processing choice does (set_picture), a change in the editor window ends
    Compare, so its result is visible; in Compare the live line says so."""
    window = _window(tmp_path, monkeypatch)
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    try:
        _show(window, 1920, 1080, 3456, 1944)
        for change in (lambda: window.change_rescale('double_from', 2.5),
                       lambda: window.change_rescale('chroma', 'chroma'),         # no change of policy
                       lambda: window.set_picture({'rescaleDoubleFrom': 3.0})):
            window.compare.setChecked(True)
            window.apply_picture()
            assert window.pipeline_state()['video'] == (
                'This video: 1.8× → Compare shows the original (scaled plainly)')
            assert window.pipeline_state()['band'] is None
            change()
            assert not window.compare.isChecked() and props['cscale'] == 'spline36'    # Chroma's, under it
            assert window.pipeline_state()['video'].startswith('This video: 1.8× → ')
            assert 'Compare' not in window.pipeline_state()['video']
    finally:
        window.close()


# ------------------------------------------------------------------ the editor window
def test_the_editor_readings_hold_their_width(tmp_path, monkeypatch):
    from PySide6.QtGui import QFont, QPainter
    from luxacris import pipeline_editor
    axis = []

    class Painter(QPainter):
        def drawText(self, rect, flags, text):
            if text.endswith('×'):
                axis.append(self.font())
            return super().drawText(rect, flags, text)

    monkeypatch.setattr(pipeline_editor, 'QPainter', Painter)
    window = _window(tmp_path, monkeypatch)
    try:
        editor = window.pipeline_editor
        background_window(editor)
        window.show_pipeline_editor()
        editor.picture.grab()
        tnum = QFont.Tag('tnum')
        assert axis and all(font.featureValue(tnum) == 1 for font in axis)
        for reading in (editor.live, editor.gate, editor.enlarge_title, editor.double_bands[0][0]):
            assert reading.font().featureValue(tnum) == 1, reading
    finally:
        window.pipeline_editor.close()
        window.close()


def _items(combo):
    model = combo.model()
    return [(combo.itemText(i), model.item(i).isEnabled()) for i in range(combo.count())]


def _choose(combo, value):
    """A viewer's choice in a combo box: what Qt does on a click or Enter (activated, even for the
    current item)."""
    index = combo.findData(value)
    combo.setCurrentIndex(index)
    combo.activated.emit(index)


@pytest.mark.parametrize('ships', [True, False], ids=['Double Max', 'no Double Max'])
@pytest.mark.parametrize('local', [False, True], ids=['youtube', 'local'])
def test_the_editor_window_offers_what_the_pages_offer(tmp_path, monkeypatch, local, ships):
    """Parity: both desktop players' editor windows offer the choices of the
    browser's pages, from the same model, and show the same live line and lines, in a build with Double Max
    and in one without it."""
    from PySide6.QtCore import Qt
    from luxacris.player_ui import PIPELINE_PAGES, menu_pages
    double_max(monkeypatch, ships)
    window = _window(tmp_path, monkeypatch, local=local)
    try:
        editor = window.pipeline_editor
        assert editor.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        _show(window, 1920, 1080, 3456, 1944)
        for state in ({}, {'double_from': 2.5, 'shrink': 'plain'}, {'double_from': None, 'enlarge': 'plain'}):
            for key, value in state.items():
                window.change_rescale(key, value)
            editor.refresh()
            menu = menu_pages(window, PIPELINE_PAGES)
            for combo, reason, page in ((editor.shrink, None, 'pipeline_shrink'),
                                        (editor.enlarge, None, 'pipeline_enlarge'),
                                        (editor.chroma, None, 'pipeline_chroma'),
                                        (editor.double, editor.double_reason, 'pipeline_double')):
                rows = menu[page]['rows']
                # a greyed choice says why after its name, as the page's row says it beside it
                items = [(f"{r['title']} · {RP.lower_first(r['value'])}" if r.get('enabled', True) is False
                          and r.get('value') else r['title'], r.get('enabled', True))
                         for r in rows if r['kind'] == 'choice']
                lines = [r['text'] for r in rows if r['kind'] in ('section', 'note')]
                assert _items(combo) == items
                assert [combo.model().item(i).toolTip() for i in range(combo.count())] == [
                    r.get('tip', '') for r in rows if r['kind'] == 'choice'], page
                assert combo.currentText() == next(r['title'] for r in rows if r['kind'] == 'choice' and r.get('checked'))
                if reason is not None:
                    assert (reason.text().split('\n') if reason.text() else []) == lines, page
            lines = gate_lines(menu['pipeline']['rows'])
            assert (editor.gate_reason.text().split('\n') if editor.gate_reason.text() else []) == lines
            assert editor.live.text() == window.pipeline_state()['video']
            gate = window.rescale_policy.double_above
            assert editor.gate.text() == ('Off' if gate == math.inf else f'{gate:.2f}×')
            assert [s.chain for s in editor.picture.segments] == [s.chain for s in RP.segments(window.rescale_policy)]
        assert editor.gate.text() == 'Off' and editor.gate_value() is None
        if not ships:
            assert 'Double Max' not in editor.double_reason.text() and not editor.double_reason.isVisible()
            assert 'Double Max' not in [label for label, _ in _items(editor.double)]
    finally:
        window.close()


def test_the_editor_window_changes_refuses_and_resets(tmp_path, monkeypatch):
    window = _window(tmp_path, monkeypatch)
    try:
        editor = window.pipeline_editor
        background_window(editor)
        window.show_pipeline_editor()
        assert editor.isVisible() and editor.pos().x() < -5000 and editor._timer.isActive()
        assert not editor.reset_button.isEnabled() and editor.gate.text() == '1.60×'
        # a blocked choice made anyway (keyboard on a disabled item): refused, the combo shows what runs
        _choose(editor.shrink, 'plain')
        assert window.rescale_policy == DEFAULT and editor.shrink.currentData() == 'downscale'
        assert 'not applied' in window.backend.last_log
        # a threshold applies once it settles, on the step, and the blocked choice opens up
        editor.gate.setValue(2.43)
        assert window.rescale_policy.double_above == 1.6 and editor._gate_timer.isActive()
        editor._gate_timer.timeout.emit()
        assert window.rescale_policy.double_above == 2.45 and editor.gate.text() == '2.45×'
        assert dict(_items(editor.shrink))["Mitchell · mpv's scaler"]
        _choose(editor.shrink, 'plain')
        assert not window.rescale_policy.downscales
        # below 2x is refused while Mitchell shrinks; the spin box shows what runs again
        editor.gate.setValue(1.5)
        editor._gate_timer.timeout.emit()
        assert window.rescale_policy.double_above == 2.45 and editor.gate.text() == '2.45×'
        assert editor.gate_reason.text() == RP.NEEDS_DOWNSCALE
        _choose(editor.chroma, 'bilinear')
        assert window.rescale_policy.chroma == 'bilinear'
        # Off is the spin box's lowest value, named as the browser's page names it
        editor.gate.setValue(editor.gate.minimum())
        editor._gate_timer.timeout.emit()
        assert window.rescale_policy.double_above == math.inf and editor.gate.text() == 'Off'
        assert dict(_items(editor.enlarge))["Lanczos · mpv's scaler"]
        # a threshold still settling when another choice is made, or the window closes, is applied
        editor.gate.setValue(3.0)
        _choose(editor.chroma, 'spline36')
        assert window.rescale_policy.double_above == 3.0 and window.rescale_policy.chroma == 'spline36'
        editor.gate.setValue(3.5)
        editor.hide()
        assert window.rescale_policy.double_above == 3.5 and not editor._timer.isActive()
        editor.reset_button.click()
        assert window.rescale_policy == DEFAULT and not editor.reset_button.isEnabled()
    finally:
        window.close()


def test_enter_commits_the_typed_threshold_and_never_resets(tmp_path, monkeypatch):
    """No default button: a shown dialog would make Reset (the first button) its default, and Enter
    in Double from or in a combo box would then undo every change. Keys go to the spin box's own
    focus child (QTest), the window never activates (docs/dev/testing.md)."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton
    window = _window(tmp_path, monkeypatch)
    try:
        editor = window.pipeline_editor
        background_window(editor)
        window.change_rescale('chroma', 'bilinear')
        window.show_pipeline_editor()
        QApplication.processEvents()
        assert editor.reset_button.isEnabled()
        for button in editor.findChildren(QPushButton):
            assert not button.autoDefault() and not button.isDefault(), button.text()
        field = editor.gate.findChild(QLineEdit)
        editor.gate.selectAll()
        QTest.keyClicks(field, '2.5')
        QTest.keyClick(field, Qt.Key.Key_Return)
        assert window.rescale_policy.double_above == 2.5 and window.rescale_policy.chroma == 'bilinear'
        assert not editor._gate_timer.isActive() and editor.isVisible()
        QTest.keyClick(editor.chroma, Qt.Key.Key_Return)
        assert window.rescale_policy.chroma == 'bilinear' and window.rescale_policy.double_above == 2.5
    finally:
        window.close()


def test_a_step_skips_the_thresholds_the_other_choices_refuse(tmp_path, monkeypatch):
    """With Mitchell below 1x, Double runs only from 2x or Off: one step down from 2x is Off and one
    step up from Off is 2x, never a refused value. With Lanczos
    from 1x only Off can run, so a step stays there. A typed refused value is still refused."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit
    window = _window(tmp_path, monkeypatch)
    try:
        editor = window.pipeline_editor
        background_window(editor)
        window.change_rescale('double_from', 2.0)
        window.change_rescale('shrink', 'plain')
        window.show_pipeline_editor()
        assert editor.gate.text() == '2.00×'
        editor.gate.stepBy(-1)
        assert editor.gate.text() == 'Off'
        editor._gate_timer.timeout.emit()
        assert window.rescale_policy.double_above == math.inf and not window.rescale_policy.downscales
        editor.gate.stepBy(1)
        assert editor.gate.text() == '2.00×'
        editor._gate_timer.timeout.emit()
        assert window.rescale_policy.double_above == 2.0
        # the keyboard's arrows and Page keys step the same way (the spin box's own focus child)
        field = editor.gate.findChild(QLineEdit)
        QTest.keyClick(field, Qt.Key.Key_Down)
        assert editor.gate.text() == 'Off'
        QTest.keyClick(field, Qt.Key.Key_Up)
        QTest.keyClick(field, Qt.Key.Key_Up)
        assert editor.gate.text() == '2.05×'      # from 2x up every step can run
        editor._gate_timer.timeout.emit()
        assert window.rescale_policy.double_above == 2.05
        # Lanczos from 1x needs Double off: no threshold can run, so a step up from Off stays there
        window.change_rescale('double_from', None)
        window.change_rescale('enlarge', 'plain')
        editor.refresh()
        assert editor.gate.text() == 'Off'
        editor.gate.stepBy(1)
        assert editor.gate.text() == 'Off' and not editor._gate_timer.isActive()
        # typed, a refused value is refused, said, and the box shows what runs
        window.change_rescale('enlarge', 'upscale')
        window.change_rescale('double_from', 2.0)
        editor.refresh()
        editor.gate.setValue(1.5)
        editor._gate_timer.timeout.emit()
        assert window.rescale_policy.double_above == 2.0 and editor.gate.text() == '2.00×'
    finally:
        window.close()


def test_the_rescale_rows_arrow_opens_the_editor_in_both_gear_menus(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QPushButton
    for local in (False, True):
        window = _window(tmp_path, monkeypatch, f'arrow{local}', local=local)
        opened = []
        monkeypatch.setattr(window, 'show_pipeline_editor', lambda: opened.append(True))
        try:
            menu = window.settings_menu
            menu.open_page('post')
            buttons = {b.property('title'): b for b in menu.body.findChildren(QPushButton) if b.property('title')}
            row = buttons['Rescale']
            assert row.property('advanced') is not None
            row.property('advanced').click()
            assert opened == [True] and not menu.isVisible()
            assert window.rescale.isChecked()       # the arrow opens the editor; the switch is untouched
        finally:
            window.close()
