# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Brightness, Contrast and Saturation (luxacris.levels): this extension's definition on other sites, run in both
players as one shader on the picture as shown, with live values; a row on Post-processing opening their page of
three sliders, each step shown on the picture while it is dragged; Compare original takes them away."""
import itertools

import pytest

from luxacris import config, levels, player_ui
from luxacris.browser_protocol import validate, validate_picture
from step_sliders import pick, slider
from test_picture_status import change, osd, youtube  # noqa: F401

SDR = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886',
       'primaries': 'bt.709', 'colormatrix': 'bt.709'}
HDR = {**SDR, 'gamma': 'pq', 'primaries': 'bt.2020', 'colormatrix': 'bt.2020-ncl'}
PQ_OUT = {'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'full', 'max-luma': 1000.0}


def page(rgb, brightness, contrast, saturation, k=levels.BT709):
    """This extension's present pass on other sites (processing/chain.js PRESENT), clamped as it is."""
    kr, kb = k
    y = kr * rgb[0] + (1 - kr - kb) * rgb[1] + kb * rgb[2]
    cb = (rgb[2] - y) / (2 * (1 - kb)) * saturation / 100
    cr = (rgb[0] - y) / (2 * (1 - kr)) * saturation / 100
    y = (y - 0.5) * contrast / 100 + 0.5 + brightness / 100
    r, b = y + 2 * (1 - kr) * cr, y + 2 * (1 - kb) * cb
    return tuple(min(max(v, 0.0), 1.0) for v in (r, (y - kr * r - kb * b) / (1 - kr - kb), b))


def shaders(window):
    chain = window.props.get('glsl-shaders')
    return list(chain.paths_of('levels')) if chain is not None else []


def opts(window):
    return {k: v for k, v in window.props.get('glsl-shader-opts', {}).items() if k.startswith('levels_')}


def test_the_definition_is_the_pages_on_an_sdr_signal_and_relative_to_sdr_white_on_pq():
    pixels = [(r, g, b) for r in (0.0, 0.3, 0.9) for g in (0.05, 0.5, 1.0) for b in (0.0, 0.7)]
    for values in itertools.product((-20, -3, 0, 20), (50, 95, 100, 150), (0, 100, 135, 200)):
        for k in (levels.BT709, levels.MATRICES['bt.601']):
            for rgb in pixels:
                # inside the picture's range the page's present pass, which also cuts at white
                ours = levels.apply(rgb, *values, weights=k)
                assert tuple(min(v, 1.0) for v in ours) == pytest.approx(page(rgb, *values, k), abs=1e-12)
    assert levels.apply((0.2, 0.5, 0.7), 0, 100, 100) == pytest.approx((0.2, 0.5, 0.7))
    assert levels.apply((0.0, 0.0, 0.0), -20, 100, 100) == (0.0, 0.0, 0.0)              # below black: cut at black
    assert levels.apply((1.0, 1.0, 1.0), 20, 100, 100) == pytest.approx((1.2, 1.2, 1.2))   # above white: kept
    # contrast moves the luma only: a grey keeps no colour, a colour keeps its difference from its grey
    r, g, b = levels.apply((0.8, 0.4, 0.2), 0, 150, 100)
    y0 = 0.2126 * 0.8 + 0.7152 * 0.4 + 0.0722 * 0.2
    assert r - g == pytest.approx(0.8 - 0.4) and r - b == pytest.approx(0.8 - 0.2)
    assert 0.2126 * r + 0.7152 * g + 0.0722 * b == pytest.approx((y0 - 0.5) * 1.5 + 0.5)
    # a PQ output: the light relative to the SDR white, coded with gamma 2.4, and back
    white = levels.nits_to_pq(203.0)
    assert levels.apply((white,) * 3, 0, 100, 100, levels.BT2020, 'pq', 203.0) == pytest.approx((white,) * 3)
    lifted = levels.apply((white,) * 3, 20, 100, 100, levels.BT2020, 'pq', 203.0)
    assert levels.pq_to_nits(lifted[0]) == pytest.approx(203.0 * 1.2 ** 2.4)
    hdr = levels.nits_to_pq(1000.0)            # above the SDR white: kept and moved as everything else
    assert levels.pq_to_nits(levels.apply((hdr,) * 3, 0, 100, 100, levels.BT2020, 'pq', 203.0)[0]) == \
        pytest.approx(1000.0)


def test_the_shader_is_the_reference():
    for form in levels.FORMS:
        text = levels.generate(form)
        assert text.startswith(levels.LICENCE) and '@' not in text
        assert text.count(f'//!HOOK CONVERTED\n//!BIND HOOKED\n//!DESC luxacris levels ({form})\n') == 1
        for name, default in (('brightness', '0.0'), ('contrast', '1.0'), ('saturation', '1.0'), ('kr', '0.2126'),
                              ('kb', '0.0722')):
            assert f'//!PARAM levels_{name}\n//!TYPE DYNAMIC float\n{default}\n' in text
        lines = ('float kr = levels_kr, kb = levels_kb, kg = 1.0 - kr - kb;',
                 'float y = kr * v.r + kg * v.g + kb * v.b;',
                 'float cb = (v.b - y) / (2.0 * (1.0 - kb)) * levels_saturation;',
                 'float cr = (v.r - y) / (2.0 * (1.0 - kr)) * levels_saturation;',
                 'y = (y - 0.5) * levels_contrast + 0.5 + levels_brightness;',
                 'v.r = y + 2.0 * (1.0 - kr) * cr;', 'v.b = y + 2.0 * (1.0 - kb) * cb;',
                 'v.g = (y - kr * v.r - kb * v.b) / kg;', 'v = max(v, 0.0);')
        at = [text.index('    ' + line + '\n') for line in lines]
        assert at == sorted(at), form
        assert text.rstrip().endswith('return c;\n}') and 'c.a' not in text
    sdr, pq = levels.generate('sdr'), levels.generate('pq')
    assert '    vec3 v = c.rgb;\n' in sdr and '    c.rgb = v;\n' in sdr and 'levels_white' not in sdr
    assert '//!PARAM levels_white\n//!TYPE DYNAMIC float\n203.0\n' in pq
    assert '    vec3 v = pow(light / levels_white, vec3(1.0 / GAMMA));\n' in pq
    assert '    vec3 m = pow(levels_white * pow(v, vec3(GAMMA)) / 10000.0, vec3(M1));\n' in pq
    assert f'M1 = {levels.M1!r}, M2 = {levels.M2!r}, C1 = {levels.C1!r}, C2 = {levels.C2!r}, C3 = {levels.C3!r}, ' \
           f'GAMMA = 2.4;' in pq
    with pytest.raises(ValueError):
        levels.generate('hlg')
    assert levels.form('sdr') == 'sdr' and levels.form('pq') == 'pq' and levels.form('hlg') is levels.form(None) is None
    assert levels.shader_opts(5, 110, 80, levels.MATRICES['bt.601']) == {
        'levels_brightness': '0.05', 'levels_contrast': '1.1', 'levels_saturation': '0.8', 'levels_kr': '0.299',
        'levels_kb': '0.114'}
    assert levels.shader_opts(0, 100, 100, levels.BT2020, 250)['levels_white'] == '250.0'


def test_the_browser_may_send_a_levels_step_only():
    for key, (low, high, step, neutral) in config.LEVELS.items():
        for value in (low, neutral, high, neutral + step):
            assert validate_picture({key: value}) == {key: value}
        between = (neutral + 1,) if step > 1 else ()                 # a whole number off the sliders' steps
        for value in (low - step, high + step, *between, float(neutral), True, str(neutral), None):
            with pytest.raises(ValueError):
                validate_picture({key: value})
    preview = {'action': 'preview', 'video': 'aqz-KE-bpKQ'}
    assert validate({**preview, 'value': {'brightness': 5}})['value'] == {'brightness': 5}
    assert validate({**preview, 'value': {}})['value'] == {}
    for value in ({'deband': True}, {'brightness': 4.5}, None):
        with pytest.raises(ValueError):
            validate({**preview, 'value': value})


def test_the_shader_runs_away_from_no_change_and_compare_takes_it_away(youtube):
    assert shaders(youtube) == [] and opts(youtube) == {}
    youtube.set_picture({'brightness': 10, 'saturation': 60})
    (path,) = shaders(youtube)
    assert path.endswith('.glsl') and '/levels-sdr-' in path.replace('\\', '/')
    assert opts(youtube) == levels.shader_opts(10, 100, 60)
    youtube.compare.click()
    assert shaders(youtube) == [] and opts(youtube) == {}
    youtube.compare.click()
    assert shaders(youtube) == [path] and opts(youtube) == levels.shader_opts(10, 100, 60)
    youtube.set_picture({'brightness': 0, 'saturation': 100})
    assert shaders(youtube) == [] and opts(youtube) == {}


def test_a_shader_that_did_not_compile_here_is_off_and_says_so(youtube, tmp_path):
    """The preparation for this GPU found it does not compile: it stays off with the reason, nothing in its place."""
    from luxacris import gpu_prepare, shader_warmup
    name = levels.shader_file('sdr', tmp_path).name
    youtube._prepared_failed = {gpu_prepare.signature('levels', None, {}, name): shader_warmup.SHADER}
    youtube.set_picture({'brightness': 5})
    assert shaders(youtube) == [] and opts(youtube) == {} and youtube.levels_failed
    assert player_ui.picture_rows(youtube, 'levels')[0]['value'] == '+5 · failed on this GPU'


def test_the_player_knows_the_shaders_file_and_pass_names(tmp_path):
    from luxacris import package_check, plugin_shaders, user_shaders
    for form in levels.FORMS:
        path = levels.shader_file(form, tmp_path)
        assert path.name.startswith(package_check.CHAIN_PREFIXES['levels'])
        assert [kind for kind, names in plugin_shaders.SHADER_NAMES.items()
                if names.search(str(path)) or names.search(f'luxacris levels ({form})')] == ['levels']
    assert user_shaders.PLUGIN_NAMES['levels'] == 'Brightness and colour'


def test_a_value_moves_on_the_running_shader_and_starts_no_new_reading(youtube, monkeypatch):
    """Another value is an option of the same shader: what mpv renders is the same chain, so the passes and Fit to
    this GPU's readings of it hold."""
    youtube.set_picture({'contrast': 120})
    chain = shaders(youtube)
    applied = []
    monkeypatch.setattr(youtube, 'picture_changed', lambda: applied.append(True))
    youtube.set_picture({'contrast': 125})
    assert opts(youtube)['levels_contrast'] == '1.25' and shaders(youtube) == chain and not applied


def test_the_form_follows_the_output_and_the_luma_weights_the_video(youtube):
    youtube.set_picture({'brightness': 5, 'sharpen': False})          # nothing else follows the output here
    youtube.loaded = True
    change(youtube, 'video-params', {**SDR, 'colormatrix': 'bt.601'})       # SD video's own weights, as the page's
    assert opts(youtube)['levels_kr'] == '0.299'
    change(youtube, 'video-params', HDR)                                      # tone-mapped to SDR: BT.709's
    assert opts(youtube)['levels_kr'] == '0.2126'
    change(youtube, 'video-target-params', PQ_OUT)                            # a PQ output: relative to SDR white
    (path,) = shaders(youtube)
    assert '/levels-pq-' in path.replace('\\', '/') and opts(youtube)['levels_kr'] == '0.2627'
    assert opts(youtube)['levels_white'] == repr(levels.WHITE)
    youtube.display.sent = {**youtube.display.sent, 'hdr-reference-white': 250}
    change(youtube, 'hdr-reference-white', 250)                               # mpv took another SDR white
    assert opts(youtube)['levels_white'] == '250.0'
    change(youtube, 'video-target-params', {**PQ_OUT, 'gamma': 'hlg'})        # no form for it: off, said
    assert shaders(youtube) == [] and opts(youtube) == {}
    assert player_ui.picture_rows(youtube, 'levels')[0]['value'] == '+5 · not on an HLG output'
    link = next(row for row in player_ui.picture_rows(youtube, 'post') if row.get('title') == 'Brightness and colour')
    assert link['value'] == 'Brightness +5 · not on an HLG output'


def test_before_the_video_is_decoded_its_weights_are_bt709_never_the_last_videos(youtube):
    youtube.set_picture({'saturation': 80})
    youtube.loaded = True
    change(youtube, 'video-params', {**SDR, 'colormatrix': 'bt.601'})
    youtube.loaded = False
    youtube._send_levels_opts()                                                # the next file, not decoded yet
    assert opts(youtube)['levels_kr'] == '0.2126'


def test_motion_and_the_levels_share_the_shader_options(youtube, monkeypatch):
    """glsl-shader-opts is one property: each owner's options are sent with the other's, and only a change."""
    sent = []
    monkeypatch.setattr(youtube.backend, 'set', lambda key, value: sent.append((key, value)))
    youtube._send_shader_opts('motion', {'motion_level': '2'})
    youtube._send_shader_opts('levels', {'levels_brightness': '0.1'})
    youtube._send_shader_opts('levels', {'levels_brightness': '0.1'})
    youtube._send_shader_opts('levels', {})
    youtube._send_shader_opts('motion', {})
    youtube._send_shader_opts('motion', {})
    assert sent == [('glsl-shader-opts', {'motion_level': '2'}),
                    ('glsl-shader-opts', {'motion_level': '2', 'levels_brightness': '0.1'}),
                    ('glsl-shader-opts', {'motion_level': '2'}), ('glsl-shader-opts', {})]


def test_a_new_mpv_gets_the_options_again(youtube):
    youtube.set_picture({'brightness': -7})
    youtube.props.clear()
    youtube._ready()                    # mpv restarted: it has none of our options
    assert opts(youtube) == levels.shader_opts(-7, 100, 100)


def test_a_drag_shows_each_step_and_saves_nothing_until_the_pick(youtube):
    presets = youtube.presets
    youtube.preview_picture({'brightness': 7})
    assert opts(youtube) == levels.shader_opts(7, 100, 100) and shaders(youtube)
    assert youtube.brightness.value() == 0 and presets.changed() == {} and not youtube.settings.contains('brightness')
    youtube.preview_picture({})                     # let go on the step in effect
    assert shaders(youtube) == [] and opts(youtube) == {}
    youtube.preview_picture({'brightness': 7})
    youtube.set_picture({'brightness': 6})          # the pick: saved, the drag's step gone
    assert opts(youtube) == levels.shader_opts(6, 100, 100) and presets.changed() == {'post': {'brightness': 6}}


def test_the_menus_slider_shows_the_step_under_the_handle_and_its_pick_saves_it(youtube):
    menu = youtube.settings_menu
    menu.show()
    menu.options('levels')
    control = slider(menu, 'Saturation')
    control.preview(control.steps.index(next(s for s in control.steps if s['title'] == '60 %')))
    assert opts(youtube)['levels_saturation'] == '0.6' and youtube.saturation.value() == 100
    control.restore()
    assert opts(youtube) == {}
    control.preview(0)
    control.track.setSliderDown(True)
    menu.hide()                                     # the menu closed under the drag: no pick
    assert opts(youtube) == {} and youtube.saturation.value() == 100
    menu.show()
    menu.options('levels')
    pick(menu, 'Saturation', '60 %')
    assert youtube.saturation.value() == 60 and opts(youtube)['levels_saturation'] == '0.6'
    assert slider(menu, 'Saturation').value == '60 %'


def test_post_processing_has_a_row_opening_the_three_sliders(youtube):
    rows = player_ui.picture_rows(youtube, 'post')
    titles = [row.get('title') or row.get('text') for row in rows]
    assert titles.index('Rescale') < titles.index('Brightness and colour') < titles.index('Motion')
    row = rows[titles.index('Brightness and colour')]
    assert (row['kind'], row['value'], row['page']) == ('link', 'No change', 'levels')
    assert row['tip'] == player_ui.PICTURE_TIPS['Brightness and colour']
    sliders = player_ui.picture_rows(youtube, 'levels')
    assert [s['title'] for s in sliders] == ['Brightness', 'Contrast', 'Saturation']
    for row, value, count, labels in zip(sliders, ('0', '100 %', '100 %'), (41, 21, 41),
                                         (['−20', '0', '+20'], ['50 %', '100 %', '150 %'], ['0 %', '100 %', '200 %'])):
        assert row['kind'] == 'slider' and row['live'] is True and row['value'] == value and len(row['steps']) == count
        assert [s['label'] for s in row['steps'] if s['label']] == labels
        assert [s['title'] for s in row['steps'] if s['checked']] == [value]
        assert all(validate_picture(s['change']) == s['change'] for s in row['steps'])
    youtube.set_picture({'brightness': 5, 'contrast': 110})
    link = next(row for row in player_ui.picture_rows(youtube, 'post') if row.get('title') == 'Brightness and colour')
    assert link['value'] == 'Brightness +5 · Contrast 110 %'
    page_ = player_ui.menu_page(youtube, 'levels')                  # the in-page menu gets the same page
    assert page_['title'] == 'Brightness and colour' and page_['parent'] == 'post'
    assert page_['rows'] == player_ui.picture_rows(youtube, 'levels')


def test_the_summary_and_playback_info_name_them_while_they_run(youtube):
    youtube.set_picture({'denoise': False, 'artifacts': False, 'deband': False, 'rescale': False, 'sharpen': False,
                         'saturation': 55})
    youtube.loaded = True
    change(youtube, 'video-params', SDR)
    change(youtube, 'osd-dimensions', osd(1920, 1080))
    youtube._scaling_changed()
    assert youtube.picture_summary() == 'Brightness and colour'
    assert 'Brightness and colour: Saturation 55 %' in youtube.processing_lines()
    youtube.set_picture({'saturation': 100})
    assert youtube.picture_summary() == 'Nothing needed for this video'
    assert not any(line.startswith('Brightness and colour') for line in youtube.processing_lines())


def test_a_level_kept_as_text_in_a_settings_file_comes_back_as_its_number(tmp_path, monkeypatch):
    """An ini file keeps a number as text, as a new process reads it; a negative one too."""
    from PySide6.QtCore import QSettings
    from test_youtube_parity import make_youtube
    make_youtube(tmp_path, monkeypatch).close()                 # its settings, with its Defaults preset
    values = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    values.setValue('saturation', '135')
    values.setValue('brightness', '-5')
    values.sync()
    window = make_youtube(tmp_path, monkeypatch)
    try:
        assert (window.saturation.value(), window.brightness.value()) == (135, -5)
    finally:
        window.close()
