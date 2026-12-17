# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Brightness, Contrast and Saturation (luxacris.levels): this extension's definition on other sites, run in both
players in the renderer's conversion to the output (libplacebo-opts, config.LEVELS_PATCH), in the video's own
colours on every output, with live values; a row on Post-processing opening their page of three sliders, each step
shown on the picture while it is dragged and only a pick kept; Compare original takes them away."""
import itertools

import pytest

from luxacris import config, levels, player_ui
from luxacris.browser_protocol import validate, validate_picture
from step_sliders import pick, slider
from test_picture_status import change, osd, youtube  # noqa: F401

SDR = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886',
       'primaries': 'bt.709', 'colormatrix': 'bt.709'}
SD = {**SDR, 'w': 720, 'h': 480, 'dw': 640, 'dh': 480, 'primaries': 'bt.601-525', 'colormatrix': 'bt.601'}
HDR = {**SDR, 'gamma': 'pq', 'primaries': 'bt.2020', 'colormatrix': 'bt.2020-ncl'}
SDR_OUT = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'colorlevels': 'full'}
PQ_OUT = {'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'full', 'max-luma': 1000.0}
TO_709 = levels.transform('bt.2020', 'bt.709')


def page(rgb, brightness, contrast, saturation, k=levels.BT709):
    """This extension's present pass on other sites (processing/chain.js PRESENT), clamped as it is."""
    kr, kb = k
    y = kr * rgb[0] + (1 - kr - kb) * rgb[1] + kb * rgb[2]
    cb = (rgb[2] - y) / (2 * (1 - kb)) * saturation / 100
    cr = (rgb[0] - y) / (2 * (1 - kr)) * saturation / 100
    y = (y - 0.5) * contrast / 100 + 0.5 + brightness / 100
    r, b = y + 2 * (1 - kr) * cr, y + 2 * (1 - kb) * cb
    return tuple(min(max(v, 0.0), 1.0) for v in (r, (y - kr * r - kb * b) / (1 - kr - kb), b))


def on_pq(rgb, white=203.0):
    """SDR BT.709 video's signal as libplacebo puts it on a PQ BT.2020 output, SDR white at `white` nits."""
    light = levels._apply_matrix(levels.transform('bt.709', 'bt.2020'), [x ** 2.4 for x in rgb])
    return [levels.nits_to_pq(white * x) for x in light]


def from_pq(codes, white=203.0):
    """A PQ BT.2020 output's codes back to the BT.709 signal relative to the SDR white (gamma 2.4)."""
    light = levels._apply_matrix(TO_709, [levels.pq_to_nits(x) / white for x in codes])
    return [levels._power(x, 1 / 2.4) for x in light]


@pytest.fixture(autouse=True)
def shipped(monkeypatch):
    """The player's mpv build: the levels in the renderer's conversion to the output (config.LEVELS_PATCH)."""
    from luxacris import mpv_build
    monkeypatch.setattr(mpv_build, 'carries', lambda _, prefix: prefix == config.LEVELS_PATCH)


def placebo(window):
    """The levels' part of libplacebo-opts sent."""
    return {k: v for k, _, v in (o.partition('=') for o in (window.props.get('libplacebo-opts') or '').split(','))
            if k.startswith('levels')}


def running(window):
    """Whether the libplacebo-opts sent run them."""
    return placebo(window).get('levels') == 'yes'


def playing(window, video=SDR, output=SDR_OUT):
    """A video decoded (`video`: mpv's video-params) and mpv's report of its output (None: none yet)."""
    window.loaded = True
    change(window, 'video-params', video)
    if output is not None:
        change(window, 'video-target-params', output)


def test_the_definition_is_the_pages_in_the_videos_own_colours():
    pixels = [(r, g, b) for r in (0.0, 0.3, 0.9) for g in (0.05, 0.5, 1.0) for b in (0.0, 0.7)]
    for values in itertools.product((-20, -3, 0, 20), (50, 95, 100, 150), (0, 100, 135, 200)):
        for k in (levels.BT709, levels.MATRICES['bt.601']):
            for rgb in pixels:
                # inside the picture's range the page's present pass, which also cuts at white
                ours = levels.apply(rgb, *values, weights=k)
                assert tuple(min(v, 1.0) for v in ours) == pytest.approx(page(rgb, *values, k), abs=1e-12)
        for rgb in pixels:
            # SDR video on a PQ output, its SDR white at 203 or 250 nits: the same picture relative to it
            for white in (203.0, 250.0):
                pq = levels.apply(on_pq(rgb, white), *values, form='pq', white=white, into=TO_709)
                assert [min(max(v, 0.0), 1.0) for v in from_pq(pq, white)] == pytest.approx(page(rgb, *values),
                                                                                            abs=1e-5)
    assert levels.apply((0.2, 0.5, 0.7), 0, 100, 100) == pytest.approx((0.2, 0.5, 0.7))
    assert levels.apply((0.0, 0.0, 0.0), -20, 100, 100) == (0.0, 0.0, 0.0)              # below black: cut at black
    assert levels.apply((1.0, 1.0, 1.0), 20, 100, 100) == pytest.approx((1.2, 1.2, 1.2))   # above white: kept
    assert levels.apply((-0.05,) * 3, 10, 100, 100) == pytest.approx((0.05,) * 3)     # below black: through it
    # contrast moves the luma only: a grey keeps no colour, a colour keeps its difference from its grey
    r, g, b = levels.apply((0.8, 0.4, 0.2), 0, 150, 100)
    y0 = 0.2126 * 0.8 + 0.7152 * 0.4 + 0.0722 * 0.2
    assert r - g == pytest.approx(0.8 - 0.4) and r - b == pytest.approx(0.8 - 0.2)
    assert 0.2126 * r + 0.7152 * g + 0.0722 * b == pytest.approx((y0 - 0.5) * 1.5 + 0.5)
    # HDR video on a PQ output: relative to 203 nits, coded with gamma 2.4; above the SDR white kept and moved
    white = levels.nits_to_pq(203.0)
    lifted = levels.apply((white,) * 3, 20, 100, 100, levels.BT2020, 'pq', 203.0)
    assert levels.pq_to_nits(lifted[0]) == pytest.approx(203.0 * 1.2 ** 2.4)
    hdr = levels.nits_to_pq(1000.0)
    assert levels.pq_to_nits(levels.apply((hdr,) * 3, 0, 100, 100, levels.BT2020, 'pq', 203.0)[0]) == \
        pytest.approx(1000.0)


def test_the_colour_transforms_are_libplacebos():
    # BT.709 to BT.2020 (ITU-R BT.2087) and back
    def flat(m):
        return [x for row in m for x in row]
    assert flat(levels.transform('bt.709', 'bt.2020')) == pytest.approx(
        [0.6274, 0.3293, 0.0433, 0.0691, 0.9195, 0.0114, 0.0164, 0.0880, 0.8956], abs=1e-4)
    there, back = levels.transform('bt.601-525', 'bt.2020'), levels.transform('bt.2020', 'bt.601-525')
    assert flat(levels._product(there, back)) == pytest.approx(flat(levels.IDENTITY), abs=1e-12)
    for source, target in (('bt.709', 'bt.2020'), ('dci-p3', 'bt.709'), ('bt.601-625', 'display-p3')):
        assert levels._apply_matrix(levels.transform(source, target), (1.0, 1.0, 1.0)) == pytest.approx((1, 1, 1))
    assert levels.transform('bt.709', 'bt.709') == levels.transform('bt.709', None) == levels.IDENTITY
    assert levels.working('sdr', 'bt.601-525', 'bt.601') == ('bt.601-525', levels.MATRICES['bt.601'], None)
    assert levels.working('sdr', 'bt.709', 'rgb') == ('bt.709', levels.BT709, None)
    assert levels.working('sdr', 'bt.709', None) == ('bt.709', None, None)          # the matrix not known yet
    assert levels.working('hdr', None, None) == ('bt.2020', levels.BT2020, 203.0)


def test_the_shader_is_the_reference():
    for form in levels.FORMS:
        text = levels.generate(form)
        assert text.startswith(levels.LICENCE) and '@' not in text
        assert text.count(f'//!HOOK CONVERTED\n//!BIND HOOKED\n//!DESC luxacris levels ({form})\n') == 1
        for name, default in (('brightness', '0.0'), ('contrast', '1.0'), ('saturation', '1.0'), ('kr', '0.2126'),
                              ('kb', '0.0722')):
            assert f'//!PARAM levels_{name}\n//!TYPE DYNAMIC float\n{default}\n' in text
        formula = ('float kr = levels_kr, kb = levels_kb, kg = 1.0 - kr - kb;',
                   'float y = kr * v.r + kg * v.g + kb * v.b;',
                   'float cb = (v.b - y) / (2.0 * (1.0 - kb)) * levels_saturation;',
                   'float cr = (v.r - y) / (2.0 * (1.0 - kr)) * levels_saturation;',
                   'y = (y - 0.5) * levels_contrast + 0.5 + levels_brightness;',
                   'v.r = y + 2.0 * (1.0 - kr) * cr;', 'v.b = y + 2.0 * (1.0 - kb) * cb;',
                   'v.g = (y - kr * v.r - kb * v.b) / kg;', 'v = max(v, 0.0);')
        at = [text.index('    ' + line + '\n') for line in formula]
        assert at == sorted(at), form
        assert text.rstrip().endswith('return c;\n}') and 'c.a' not in text
    # the output's own signal (an SDR output in SDR video's own colours): the definition on it, as it is
    direct = levels.generate('direct')
    assert direct.index('    vec3 v = c.rgb;\n') < direct.index('    float kr') < direct.index('    c.rgb = v;\n')
    assert 'levels_in00' not in direct and 'GAMMA' not in direct and 'levels_white' not in direct
    for form in ('sdr', 'pq'):
        text = levels.generate(form)
        for name, default in (('in00', '1.0'), ('in01', '0.0'), ('out22', '1.0')):
            assert f'//!PARAM levels_{name}\n//!TYPE DYNAMIC float\n{default}\n' in text
        lines = ('light = vec3(dot(vec3(levels_in00, levels_in01, levels_in02), light),',
                 'vec3 v = levels_power(light, 1.0 / GAMMA);',
                 'float kr = levels_kr, kb = levels_kb, kg = 1.0 - kr - kb;',
                 'float y = kr * v.r + kg * v.g + kb * v.b;',
                 'float cb = (v.b - y) / (2.0 * (1.0 - kb)) * levels_saturation;',
                 'float cr = (v.r - y) / (2.0 * (1.0 - kr)) * levels_saturation;',
                 'y = (y - 0.5) * levels_contrast + 0.5 + levels_brightness;',
                 'v.r = y + 2.0 * (1.0 - kr) * cr;', 'v.b = y + 2.0 * (1.0 - kb) * cb;',
                 'v.g = (y - kr * v.r - kb * v.b) / kg;', 'v = max(v, 0.0);', 'light = pow(v, vec3(GAMMA));',
                 'light = vec3(dot(vec3(levels_out00, levels_out01, levels_out02), light),')
        at = [text.index('    ' + line + '\n') for line in lines]
        assert at == sorted(at), form
        assert 'const float GAMMA = 2.4;' in text
    sdr, pq = levels.generate('sdr'), levels.generate('pq')
    assert '    vec3 light = levels_power(c.rgb, GAMMA);\n' in sdr and 'levels_white' not in sdr
    assert '    c.rgb = levels_power(light, 1.0 / GAMMA);\n' in sdr
    assert '//!PARAM levels_white\n//!TYPE DYNAMIC float\n203.0\n' in pq
    assert '    vec3 light = 10000.0 / levels_white * pow(max(p - C1, 0.0) / (C2 - C3 * p), vec3(1.0 / M1));\n' in pq
    assert '    vec3 m = pow(max(light, 0.0) * levels_white / 10000.0, vec3(M1));\n' in pq
    assert '    c.rgb = pow((C1 + C2 * m) / (1.0 + C3 * m), vec3(M2));\n' in pq
    assert f'M1 = {levels.M1!r}, M2 = {levels.M2!r}, C1 = {levels.C1!r}, C2 = {levels.C2!r}, C3 = {levels.C3!r};' in pq
    with pytest.raises(ValueError):
        levels.generate('hlg')
    assert levels.form('sdr') == 'direct' and levels.form('sdr', TO_709) == 'sdr' and levels.form('pq') == 'pq'
    assert levels.form('hlg') is levels.form('linear') is levels.form(None) is None
    assert levels.shader_opts(5, 110, 80, levels.MATRICES['bt.601']) == {
        'levels_brightness': '0.05', 'levels_contrast': '1.1', 'levels_saturation': '0.8', 'levels_kr': '0.299',
        'levels_kb': '0.114'}
    sent = levels.shader_opts(5, 110, 80, levels.MATRICES['bt.601'], levels.IDENTITY)
    assert (sent['levels_in00'], sent['levels_in01'], sent['levels_out11']) == ('1.0', '0.0', '1.0')
    assert 'levels_white' not in sent and len(sent) == 5 + 18
    # the transforming form at the identity is the direct one
    for rgb in ((0.2, 0.5, 0.7), (0.9, 0.05, 0.4), (-0.02, 0.3, 1.0)):
        assert levels.apply(rgb, 8, 120, 140, form='sdr') == pytest.approx(levels.apply(rgb, 8, 120, 140), abs=1e-12)
    sent = levels.shader_opts(0, 100, 100, levels.BT2020, TO_709, 250)
    assert sent['levels_white'] == '250.0' and float(sent['levels_in01']) == pytest.approx(TO_709[0][1])
    assert float(sent['levels_out01']) == pytest.approx(levels.transform('bt.709', 'bt.2020')[0][1])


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


def test_they_wait_for_the_videos_colours_and_its_output(youtube):
    """Nothing is assumed: until the video is decoded and its output known the picture is the video as mpv
    shows it; here the display is not known (Auto), so its output is mpv's report."""
    youtube.set_picture({'contrast': 120})
    assert not running(youtube) and youtube.levels_status == ''
    playing(youtube, output=None)
    assert youtube.output_trc() is None and not running(youtube)
    assert player_ui.picture_rows(youtube, 'levels')[1]['value'] == '120 %'     # no reason for a moment's wait
    change(youtube, 'video-target-params', SDR_OUT)
    assert placebo(youtube) == levels.placebo_options(0, 120, 100)


def opening(window, header):
    """A file opened (open_source): its header read (media_colour.Colour, None: a stream), then its start-file."""
    window.loading = True
    window.display.expect(header)
    window._event({'event': 'start-file'})


def sdr_display(window):
    from luxacris.display_probe import DisplayInfo
    window.display.info = DisplayInfo(name='TV', hdr_enabled=False, hdr_supported=True)     # Auto, Windows HDR off


def test_this_files_header_and_the_plan_decide_from_its_first_frame(youtube):
    """An SDR output the plan names and an SDR BT.709 header: the levels run from start-file, in the direct form
    with the header's weights; the decoded frames correct them where they differ."""
    from luxacris.media_colour import Colour
    sdr_display(youtube)
    youtube.set_picture({'brightness': 15})
    opening(youtube, Colour('h264', 1, 1, 'bitstream', matrix=1))
    assert youtube.video_params is None and placebo(youtube) == levels.placebo_options(15, 100, 100)
    opening(youtube, Colour('h264', 6, 6, 'bitstream', matrix=6))       # SD: BT.601's weights
    assert placebo(youtube)['levels_kr'] == '0.299'
    opening(youtube, Colour('h264', 1, None, 'bitstream', matrix=1))    # no primaries named: mpv's are the output's
    assert placebo(youtube) == levels.placebo_options(15, 100, 100)
    youtube.loading = False                                            # closed: its header is no video's
    youtube.apply_picture()
    assert not running(youtube)
    opening(youtube, Colour('h264', 1, 1, 'bitstream'))                 # no matrix named: its frames will
    assert not running(youtube)
    youtube.loaded = True
    change(youtube, 'video-params', SDR)
    assert placebo(youtube) == levels.placebo_options(15, 100, 100)


def test_a_stream_whose_header_says_nothing_waits_for_its_frames_never_the_last_videos(youtube):
    from luxacris.media_colour import Colour
    sdr_display(youtube)
    youtube.set_picture({'saturation': 60})
    playing(youtube, SD)
    assert placebo(youtube)['levels_kr'] == '0.299'
    opening(youtube, None)                                               # a stream: no header
    assert not running(youtube)
    change(youtube, 'video-params', SDR)
    assert placebo(youtube) == levels.placebo_options(0, 100, 60)
    opening(youtube, Colour('hevc', 16, 9, 'bitstream', matrix=9))       # an HDR10 header: BT.2020's, from start
    assert placebo(youtube) == levels.placebo_options(0, 100, 60, levels.BT2020,
                                                      levels.transform('bt.709', 'bt.2020'))


def test_the_video_decoded_in_other_colours_than_its_header_takes_its_own(youtube):
    """The frames' colours replace the header's: their weights, and the transform where wide primaries on an SDR
    output need it."""
    from luxacris.media_colour import Colour
    sdr_display(youtube)
    youtube.set_picture({'contrast': 130})
    opening(youtube, Colour('h264', 1, 1, 'bitstream', matrix=1))
    youtube.loaded = True
    change(youtube, 'video-params', SDR)
    change(youtube, 'video-params', {**SDR, 'colormatrix': 'bt.601'})    # the frames name another matrix
    assert placebo(youtube)['levels_kr'] == '0.299'
    change(youtube, 'video-params', {**SDR, 'primaries': 'bt.2020', 'colormatrix': 'bt.2020-ncl'})
    assert float(placebo(youtube)['levels_m01']) == pytest.approx(levels.transform('bt.709', 'bt.2020')[0][1])


def test_the_output_the_plan_names_comes_before_mpvs_report(youtube, monkeypatch):
    """The HDR formats name a PQ BT.2020 output: the first video's first frames get the PQ form, Sharpen's too."""
    monkeypatch.setattr(type(youtube.backend), 'connected', property(lambda _: True))
    youtube.set_display_setup(mode='hdr10')
    youtube.set_picture({'brightness': 10, 'sharpen': True, 'sharpener': 'Medium'})
    assert not running(youtube)                                       # no video yet: its colours not known
    playing(youtube, output=None)
    assert youtube.display.output_signal() == ('pq', 'bt.2020')
    assert placebo(youtube) == levels.placebo_options(10, 100, 100, levels.BT709, TO_709)    # in its own BT.709
    assert any('sharpen-medium-pq-' in s for s in youtube.props['glsl-shaders'])
    sent = list(youtube.props['glsl-shaders']), youtube.props['libplacebo-opts']
    change(youtube, 'video-target-params', PQ_OUT)                    # mpv's report: the same, nothing made again
    assert (list(youtube.props['glsl-shaders']), youtube.props['libplacebo-opts']) == sent


def test_a_change_of_output_mid_video_takes_the_plans_form_at_once(youtube, monkeypatch):
    monkeypatch.setattr(type(youtube.backend), 'connected', property(lambda _: True))
    youtube.set_picture({'contrast': 120})
    playing(youtube)
    assert placebo(youtube) == levels.placebo_options(0, 120, 100)
    youtube.set_display_setup(mode='hdr10')                           # mpv's report is still the SDR output's
    assert placebo(youtube) == levels.placebo_options(0, 120, 100, levels.BT709, TO_709)


def test_a_report_that_contradicts_the_plan_does_not_replace_it(youtube, monkeypatch):
    """HDR10 sends a PQ target: mpv's reports of another transfer at its start describe no renderer that plan made;
    one of PQ gives the output's primaries."""
    monkeypatch.setattr(type(youtube.backend), 'connected', property(lambda _: True))
    youtube.set_display_setup(mode='hdr10')
    youtube.set_picture({'brightness': 10})
    playing(youtube, output={'gamma': 'gamma2.2', 'primaries': 'bt.709'})
    assert youtube.display.output_signal() == ('pq', 'bt.2020')
    assert placebo(youtube) == levels.placebo_options(10, 100, 100, levels.BT709, TO_709)
    change(youtube, 'video-target-params', {**PQ_OUT, 'primaries': 'display-p3'})
    assert youtube.display.output_signal() == ('pq', 'display-p3')
    assert float(placebo(youtube)['levels_m01']) == pytest.approx(levels.transform('display-p3', 'bt.709')[0][1])


def test_mpvs_last_report_holds_only_for_the_same_display_and_source(youtube):
    """Auto on an HDR display: mpv chooses. Its last report is not another display's, and where the display maps
    the video (the hint follows the source) not another transfer's."""
    from luxacris.display_probe import DisplayInfo
    youtube.display.info = DisplayInfo(name='TV', hdr_enabled=True, hdr_supported=True)
    youtube.set_picture({'brightness': 5})
    playing(youtube, output=PQ_OUT)
    youtube._event({'event': 'start-file'})
    assert youtube.display.output_signal() == ('pq', 'bt.2020')
    youtube.display.info = DisplayInfo(name='Monitor', hdr_enabled=True, hdr_supported=True)
    assert youtube.display.output_signal() is None
    youtube.display.info = DisplayInfo(name='TV', hdr_enabled=True, hdr_supported=True)
    youtube.display.sent = {**youtube.display.sent, 'target-colorspace-hint-mode': 'source'}
    playing(youtube, HDR, PQ_OUT)
    youtube._event({'event': 'start-file'})
    playing(youtube, SDR, output=None)                                   # an SDR video: mpv's output may be SDR
    assert youtube.display.output_signal() is None


def test_a_closing_window_sets_no_picture_for_a_new_output(youtube, monkeypatch):
    monkeypatch.setattr(type(youtube.backend), 'connected', property(lambda _: True))
    youtube.set_picture({'contrast': 120})
    playing(youtube)
    monkeypatch.setattr(youtube, '_closing', True)
    youtube.props.clear()
    youtube.set_display_setup(mode='hdr10')
    assert 'glsl-shaders' not in youtube.props


def test_an_sdr_output_the_plan_names_is_in_the_videos_primaries(youtube):
    from dataclasses import replace
    from luxacris.display_probe import DisplayInfo
    youtube.display.info = DisplayInfo(name='TV', hdr_enabled=False, hdr_supported=True)     # Auto, Windows HDR off
    youtube.set_picture({'saturation': 50})
    playing(youtube, SD, output=None)
    assert youtube.display.output_signal() == ('sdr', 'bt.601-525')
    assert placebo(youtube) == levels.placebo_options(0, 100, 50, levels.MATRICES['bt.601'])     # its own colours
    playing(youtube, {**SDR, 'primaries': 'bt.2020', 'colormatrix': 'bt.2020-ncl'}, output=None)   # a wide one
    assert youtube.display.output_signal() == ('sdr', 'bt.709')
    assert float(placebo(youtube)['levels_m01']) == pytest.approx(levels.transform('bt.709', 'bt.2020')[0][1])
    youtube.display.setup = replace(youtube.display.setup, mode='sdr')
    youtube.display.info = None
    assert youtube.display.output_signal() == ('sdr', 'bt.709')        # the SDR format names it on any display


def test_where_mpv_chooses_its_last_report_for_the_same_choice_holds(youtube, monkeypatch):
    """Auto on a display not known: mpv chooses; its report holds for the next video while the display, its
    settings and the API are the same."""
    youtube.set_picture({'brightness': 5})
    playing(youtube, output=PQ_OUT)
    youtube._event({'event': 'start-file'})
    assert youtube.display.target is None and youtube.display.output_signal() == ('pq', 'bt.2020')
    playing(youtube, output=None)
    assert placebo(youtube) == levels.placebo_options(5, 100, 100, levels.BT709, TO_709)
    monkeypatch.setattr(youtube, 'render_api', lambda: 'd3d11')         # another API: not known
    youtube._event({'event': 'start-file'})
    assert youtube.display.output_signal() is None


def test_the_options_are_the_videos_own_colours_on_each_output(youtube):
    youtube.set_picture({'brightness': 5, 'sharpen': False})
    playing(youtube, SD)                                                  # on an SDR output: its own colours
    assert placebo(youtube) == levels.placebo_options(5, 100, 100, levels.MATRICES['bt.601'],
                                                      levels.transform('bt.709', 'bt.601-525'))
    playing(youtube, SDR, PQ_OUT)                                         # a PQ output: back to BT.709
    assert placebo(youtube) == levels.placebo_options(5, 100, 100, levels.BT709, TO_709, levels.WHITE)
    youtube.display.sent = {**youtube.display.sent, 'hdr-reference-white': 250}
    change(youtube, 'hdr-reference-white', 250)                           # mpv took another SDR white
    assert placebo(youtube)['levels_white'] == '250.0'
    playing(youtube, HDR, PQ_OUT)                                         # HDR video: BT.2020, 203 nits
    assert placebo(youtube) == levels.placebo_options(5, 100, 100, levels.BT2020, levels.IDENTITY, levels.WHITE)
    playing(youtube, HDR, SDR_OUT)                                        # tone-mapped to SDR: still BT.2020
    assert placebo(youtube) == levels.placebo_options(5, 100, 100, levels.BT2020,
                                                      levels.transform('bt.709', 'bt.2020'))
    change(youtube, 'video-target-params', {**PQ_OUT, 'gamma': 'hlg'})    # no form for it: off, said
    assert placebo(youtube) == {'levels': 'no'}
    assert player_ui.picture_rows(youtube, 'levels')[0]['value'] == '+5 · not on an HLG output'
    link = next(row for row in player_ui.picture_rows(youtube, 'post') if row.get('title') == 'Brightness and colour')
    assert link['value'] == 'Brightness +5 · not on an HLG output'
    change(youtube, 'video-target-params', {**PQ_OUT, 'gamma': 'scrgb'})
    assert player_ui.picture_rows(youtube, 'levels')[0]['value'] == '+5 · not on a linear-light output'


def test_an_mpv_without_them_in_its_conversion_has_them_off_and_says_why(youtube, monkeypatch):
    """An mpv whose renderer lacks them (no config.LEVELS_PATCH): they are off, the row says why, and nothing of
    theirs is sent (such an mpv has no such option)."""
    from luxacris import mpv_build
    from luxacris.player_shaders import LEVELS_UNCARRIED
    monkeypatch.setattr(mpv_build, 'carries', lambda _, prefix: False)
    playing(youtube)
    youtube.set_picture({'brightness': 5})
    assert placebo(youtube) == {} and not youtube.levels_running()
    assert player_ui.picture_rows(youtube, 'levels')[0]['value'] == f'+5 · {LEVELS_UNCARRIED}'


def test_they_are_the_renderers_options_off_at_no_change_in_compare_and_where_they_cannot_run(youtube):
    """The levels are libplacebo's options in its conversion to the output, no pass of their own; off at no change,
    in Compare and where they cannot run (sent off: libplacebo keeps a value left out), the reason shown."""
    playing(youtube)
    assert placebo(youtube) == {'levels': 'no'}
    youtube.set_picture({'brightness': 10, 'saturation': 60})
    assert not any('levels' in str(path) for path in youtube.props['glsl-shaders'])
    assert placebo(youtube) == levels.placebo_options(10, 100, 60) and youtube.levels_running()
    youtube.compare.click()
    assert placebo(youtube) == {'levels': 'no'} and not youtube.levels_running()
    youtube.compare.click()
    change(youtube, 'video-target-params', {**PQ_OUT, 'gamma': 'hlg'})
    assert placebo(youtube) == {'levels': 'no'}
    assert player_ui.picture_rows(youtube, 'levels')[0]['value'] == '+10 · not on an HLG output'
    change(youtube, 'video-target-params', SDR_OUT)
    youtube.set_picture({'brightness': 0, 'saturation': 100})
    assert placebo(youtube) == {'levels': 'no'}


def test_a_value_in_the_conversion_makes_no_new_picture_and_is_sent_at_once(youtube, monkeypatch):
    """Another value, a drag's step or a pick, is a value of the same render: what mpv renders is the same chain
    (nothing compiles), so the passes and Fit to this GPU's readings of it hold; the value is sent at once and the
    picture last sent holds it (Room's swap sends that), and the picture is not made again. Their start in the
    conversion is a new render."""
    playing(youtube)
    changed, made, owner = [], [], object()
    monkeypatch.setattr(youtube, 'picture_changed', lambda: changed.append(True))
    youtube.preview_picture({'contrast': 120}, owner)
    assert placebo(youtube)['levels_contrast'] == '1.2' and changed == [True]
    apply_picture = youtube.apply_picture
    monkeypatch.setattr(youtube, 'apply_picture', lambda *args, **kwargs: (made.append(1),
                                                                           apply_picture(*args, **kwargs))[1])
    youtube.preview_picture({'contrast': 130}, owner)
    youtube.preview_picture({'contrast': 140}, owner)
    assert placebo(youtube)['levels_contrast'] == '1.4' and changed == [True] and made == []
    assert youtube._tier_applied[1]['libplacebo-opts'] == youtube.props['libplacebo-opts']
    youtube.set_picture({'contrast': 125})
    assert placebo(youtube)['levels_contrast'] == '1.25' and changed == [True]
    assert youtube._tier_applied[1]['libplacebo-opts'] == youtube.props['libplacebo-opts']


def test_fit_to_this_gpu_keys_the_levels_in_the_conversion_by_whether_they_run(youtube, monkeypatch):
    monkeypatch.setattr(youtube, 'render_api', lambda: 'vulkan')
    youtube.set_picture({'sharpen': False})
    playing(youtube)
    change(youtube, 'osd-dimensions', osd(1920, 1080))
    youtube._scaling_changed()

    def key():
        return repr(youtube._tier_cache_parts(*youtube._tier_applied))
    plain = key()
    youtube.set_picture({'brightness': 5})
    on = key()
    youtube.set_picture({'brightness': -9, 'saturation': 140})
    assert plain != on and key() == on


def test_a_shot_rendered_to_another_output_takes_their_plan_for_that_output(youtube):
    """A screenshot rendered to another output than the window's (an SDR copy in sRGB, a native HDR PNG) takes the
    levels in their plan for that output from the values asked for, whatever the window runs, and leaves them out
    where they have no form there, saying why; the window's stay; Compare's original has nothing of its own."""
    playing(youtube, HDR, PQ_OUT)
    youtube.set_picture({'brightness': 10})
    live = youtube.props['libplacebo-opts']
    copy = levels.placebo_options(10, 100, 100, levels.BT2020, levels.transform('bt.709', 'bt.2020'))

    def shot(signal, original=False):
        options, off = youtube.shot_picture(signal, original)
        return {k: v for k, _, v in (o.partition('=') for o in options.get('libplacebo-opts', '').split(','))
                if k.startswith('levels')}, off
    assert shot(('sdr', 'bt.709')) == (copy, '')
    assert shot(('hlg', 'bt.2020')) == ({'levels': 'no'}, 'Brightness and colour off · not on an HLG output')
    assert shot(('pq', 'bt.2020')) == ({}, '')                  # the window's own plan: nothing of its own
    assert youtube.props['libplacebo-opts'] == live
    assert youtube.shot_picture(('sdr', 'bt.709'), original=True) == ({}, '')
    change(youtube, 'video-target-params', {**PQ_OUT, 'gamma': 'hlg'})    # the window cannot run them
    assert not running(youtube) and shot(('sdr', 'bt.709')) == (copy, '')
    youtube.set_picture({'brightness': 0})
    assert shot(('sdr', 'bt.709')) == ({}, '')


def test_a_new_mpv_gets_the_options_again(youtube):
    playing(youtube)
    youtube.set_picture({'brightness': -7})
    youtube.props.clear()
    youtube._ready()                    # mpv restarted: it has none of our options
    assert placebo(youtube) == levels.placebo_options(-7, 100, 100)


# ---------------------------------------------------------------- a drag: one owner, only a pick saves

def test_a_drag_shows_each_step_and_saves_nothing_until_the_pick(youtube):
    presets, owner = youtube.presets, object()
    playing(youtube)
    youtube.preview_picture({'brightness': 7}, owner)
    assert placebo(youtube) == levels.placebo_options(7, 100, 100)
    assert youtube.brightness.value() == 0 and presets.changed() == {} and not youtube.settings.contains('brightness')
    youtube.preview_picture({}, object())           # another owner's end: not this drag's
    assert placebo(youtube)['levels_brightness'] == '0.07'
    youtube.preview_picture({}, owner)              # let go on the step in effect
    assert not running(youtube)
    youtube.preview_picture({'brightness': 7}, owner)
    youtube.set_picture({'brightness': 6})          # the pick: saved, the drag's step gone
    assert placebo(youtube) == levels.placebo_options(6, 100, 100) and presets.changed() == {'post': {'brightness': 6}}


def test_a_new_file_ends_the_drag_without_saving_and_tells_its_owner(youtube):
    ended, first, second = [], object(), object()
    playing(youtube)
    youtube.preview_picture({'contrast': 140}, first, lambda: ended.append('first'))
    youtube.preview_picture({'contrast': 60}, second, lambda: ended.append('second'))    # another owner's drag
    assert ended == ['first'] and placebo(youtube)['levels_contrast'] == '0.6'
    youtube._event({'event': 'start-file'})
    assert ended == ['first', 'second'] and youtube.level_values()['contrast'] == 100
    youtube.preview_picture({}, second)             # its late end: nothing left to end
    playing(youtube)
    assert not running(youtube) and youtube.contrast.value() == 100


def drag_in(menu, title, step):
    """A drag of the open page's `title` slider, its handle over `step` (as StepTrack._drag): the control."""
    control = slider(menu, title)
    control.track.setSliderDown(True)
    control.preview(next(i for i, s in enumerate(control.steps) if s['title'] == step))
    return control


def release(control, step):
    """Let go of the handle over `step` (StepTrack.mouseReleaseEvent)."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    track = control.track
    index = next(i for i, s in enumerate(control.steps) if s['title'] == step)
    x = track.inset() + index * (track.width() - 2 * track.inset()) / (len(control.steps) - 1)
    track.mouseReleaseEvent(QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(x, 5), QPointF(x, 5),
                                        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                                        Qt.KeyboardModifier.NoModifier))


@pytest.mark.parametrize('end', ['release on the step in effect', 'Escape', 'the menu closed', 'the page drawn again',
                                 'the window leaves full screen', 'a new file', 'a pick'])
def test_each_way_a_drag_in_the_players_menu_ends(youtube, end):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent
    playing(youtube)
    menu = youtube.settings_menu
    menu.show()
    menu.options('levels')
    control = drag_in(menu, 'Saturation', '60 %')
    assert placebo(youtube)['levels_saturation'] == '0.6' and youtube.saturation.value() == 100
    if end == 'release on the step in effect':
        release(control, '100 %')
    elif end == 'Escape':                           # on its page: back to Post-processing
        menu.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        assert menu.page == 'post'
    elif end == 'the menu closed':
        menu.hide()
    elif end == 'the page drawn again':
        menu.options('levels')
    elif end == 'the window leaves full screen':    # the window takes its menu away (a popup: so does Windows)
        youtube.exit_fullscreen()
        assert not menu.isVisible()
    elif end == 'a new file':
        youtube._event({'event': 'start-file'})
        playing(youtube)
        assert not control.track.isSliderDown() and control.shown.text() == '100 %'
        release(control, '60 %')                    # its release picks nothing
    else:
        release(control, '60 %')
        assert youtube.saturation.value() == 60 and placebo(youtube)['levels_saturation'] == '0.6'
        return
    assert youtube.saturation.value() == 100 and not running(youtube) and youtube.presets.changed() == {}


def test_the_local_players_menu_ends_a_drag_at_a_new_file(tmp_path, monkeypatch):
    from test_youtube_parity import make_local
    window = make_local(tmp_path, monkeypatch)
    try:
        window.props, window.local_path = {}, str(tmp_path / 'a.mkv')       # a file plays
        monkeypatch.setattr(window.backend, 'set', lambda key, value: window.props.__setitem__(key, value))
        playing(window)
        menu = window.settings_menu
        menu.show()
        menu.options('levels')
        control = drag_in(menu, 'Brightness', '+10')
        assert placebo(window)['levels_brightness'] == '0.1'
        window._event({'event': 'start-file'})
        playing(window)
        release(control, '+10')
        assert window.brightness.value() == 0 and not running(window)
    finally:
        window.close()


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


def test_the_menus_slider_pick_saves_it(youtube):
    playing(youtube)
    menu = youtube.settings_menu
    menu.show()
    menu.options('levels')
    pick(menu, 'Saturation', '60 %')
    assert youtube.saturation.value() == 60 and placebo(youtube)['levels_saturation'] == '0.6'
    assert slider(menu, 'Saturation').value == '60 %'


def test_the_summary_and_playback_info_name_them_while_they_run(youtube):
    youtube.set_picture({'denoise': False, 'artifacts': False, 'deband': False, 'rescale': False, 'sharpen': False,
                         'saturation': 55})
    playing(youtube)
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
