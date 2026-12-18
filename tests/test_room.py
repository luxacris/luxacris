# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Room: HDR video's picture for a room that is not dark (luxacris.room, display_output.room_plan and the
player's HDR page)."""
from dataclasses import replace
import math
from pathlib import Path

import pytest

from luxacris import motion, room, shader_write
from luxacris.browser_protocol import validate_display
from luxacris.config import PIPELINE, picture_properties, with_dither, with_room, with_stage
from luxacris.display_menu import display_rows
from luxacris.display_output import ROOMS, DisplaySetup, RoomPlan, dump_display, load_display, room_plan
from luxacris.display_probe import DisplayInfo
from luxacris.media_colour import Colour
from luxacris.plugin_shaders import SHADER_NAMES
from test_local_player import load, loadfile, make_window, media, no_display_probe, qapp  # noqa: F401

HDR = DisplayInfo(name='TV', hdr_enabled=True, hdr_supported=True, advanced_color=True, max_nits=1100.0,
                  min_nits=0.0, sdr_white_nits=160.0)
SDR = DisplayInfo(name='TV', hdr_enabled=False, hdr_supported=True, advanced_color=False, max_nits=1100.0,
                  sdr_white_nits=80.0)
PQ = {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1000.0}
SDR_ON_PQ = {**PQ, 'max-luma': 10000.0}                # mpv's target for SDR frames on a PQ output
SDR_VIDEO = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'colorlevels': 'limited', 'w': 1920, 'h': 1080}
PQ_VIDEO = {'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'limited', 'w': 3840, 'h': 2160}
HDR10_HEADER = Colour('hevc', 16, 9, 'bitstream')       # a file whose header says PQ, BT.2020
SDR_HEADER = Colour('h264', 1, 1, 'bitstream')          # and one that says BT.709


def grey(nits):
    return (room.nits_to_pq(nits),) * 3


def nits(pixel):
    return [room.pq_to_nits(v) for v in pixel]


def luminance(pixel):
    return sum(w * v for w, v in zip(room.LUMA, nits(pixel)))


# ---- the form

def test_the_brighter_the_room_the_lower_the_power_and_the_dark_room_has_none():
    assert set(room.SURROUND) == {'dim', 'bright'} == set(ROOMS) - {'dark'}
    assert room.exponent('dim') == pytest.approx(0.98 ** math.log2(50 / 5))
    assert room.exponent('bright') == pytest.approx(0.98 ** math.log2(250 / 5))
    assert room.exponent('bright') < room.exponent('dim') < 1.0
    with pytest.raises(KeyError):
        room.exponent('dark')


def test_pq_goes_there_and_back():
    for level in (0.0, 0.005, 1.0, 100.0, 1000.0, 4000.0, 10000.0):
        assert room.pq_to_nits(room.nits_to_pq(level)) == pytest.approx(level, rel=1e-9, abs=1e-12)
    assert room.nits_to_pq(10000.0) == pytest.approx(1.0) and room.nits_to_pq(100.0) == pytest.approx(0.5081, abs=1e-4)


@pytest.mark.parametrize('name', ['dim', 'bright'])
def test_black_the_peak_and_everything_above_it_stay(name):
    power = room.exponent(name)
    assert room.adapt((0.0, 0.0, 0.0), power, 1000) == (0.0, 0.0, 0.0)
    for level in (1000.0, 1000.001, 2500.0, 10000.0):
        assert room.adapt(grey(level), power, 1000) == grey(level)


@pytest.mark.parametrize('name', ['dim', 'bright'])
def test_a_grey_follows_the_power_on_its_luminance_relative_to_the_peak(name):
    power = room.exponent(name)
    for peak in (400, 1000, 4000):
        for level in (0.01, 1.0, 18.0, 100.0, 399.0):
            out = nits(room.adapt(grey(level), power, peak))
            assert out[0] == out[1] == out[2]
            assert out[0] == pytest.approx(peak * (level / peak) ** power, rel=1e-9)
            assert level < out[0] < peak


def test_brighter_in_never_comes_out_darker():
    power = room.exponent('bright')
    last = 0.0
    for step in range(1, 2001):
        out = luminance(room.adapt(grey(step * 0.6), power, 1000))
        assert out >= last
        last = out


def test_a_colour_keeps_its_hue_and_its_luminance_follows_the_power():
    power = room.exponent('bright')
    pixel = (room.nits_to_pq(120.0), room.nits_to_pq(40.0), room.nits_to_pq(10.0))
    before, after = nits(pixel), nits(room.adapt(pixel, power, 1000))
    y = luminance(pixel)
    assert luminance(room.adapt(pixel, power, 1000)) == pytest.approx(1000 * (y / 1000) ** power, rel=1e-9)
    gains = [a / b for a, b in zip(after, before)]
    assert gains[0] == pytest.approx(gains[1], rel=1e-9) and gains[1] == pytest.approx(gains[2], rel=1e-9)


def test_no_channel_is_raised_beyond_the_peak():
    """A saturated colour's luminance is far below its brightest channel: the power on the luminance alone
    would push that channel over the output's peak."""
    power = room.exponent('bright')
    blue = (0.0, 0.0, room.nits_to_pq(900.0))
    assert 1000 * (luminance(blue) / 1000) ** power / luminance(blue) > 1000 / 900      # the gain unlimited
    out = nits(room.adapt(blue, power, 1000))
    assert out[2] == pytest.approx(1000.0, rel=1e-9) and out[:2] == [0.0, 0.0]
    full = (0.0, 0.0, room.nits_to_pq(1000.0))
    assert nits(room.adapt(full, power, 1000)) == pytest.approx([0.0, 0.0, 1000.0])
    # a channel over the peak already (the display tone-maps): never lowered
    over = (room.nits_to_pq(30.0), 0.0, room.nits_to_pq(3000.0))
    assert luminance(over) < 1000 and room.adapt(over, power, 1000) == over
    assert room.adapt(full, power, 1000) == full


# ---- the shader

def test_the_shader_is_the_reference_with_its_numbers():
    text = room.generate('bright', 1000)
    assert text.startswith(room.LICENCE) and room.LICENCE.count('\n') == 2
    assert all(line.startswith('// ') for line in room.LICENCE.splitlines())
    assert text.count('//!HOOK OUTPUT\n//!BIND HOOKED\n//!DESC luxacris room (bright, 1000 nits)\n') == 1
    assert f'PEAK = 0.1, POWER = {room.exponent("bright")!r};' in text
    assert f'M1 = {room.M1!r}, M2 = {room.M2!r}, C1 = {room.C1!r}, C2 = {room.C2!r}, C3 = {room.C3!r};' in text
    assert 'vec3(0.2627, 0.678, 0.0593)' in text
    # the same checks in the same order as adapt (the real-mpv test compares the pictures)
    assert text.index('if (y <= 0.0)') < text.index(
        'float gain = min(pow(y / PEAK, POWER - 1.0), PEAK / top);') < text.index('if (gain <= 1.0)')
    assert 'float top = max(light.r, max(light.g, light.b));' in text and 'light *= gain;' in text
    assert '@' not in text
    for line in ('vec4 c = HOOKED_texOff(0);',
                 'vec3 p = pow(clamp(c.rgb, 0.0, 1.0), vec3(1.0 / M2));',
                 'vec3 light = pow(max(p - C1, 0.0) / (C2 - C3 * p), vec3(1.0 / M1));',
                 'float y = dot(light, LUMA);', 'const vec3 LUMA = vec3(0.2627, 0.678, 0.0593);',
                 'vec3 m = pow(light, vec3(M1));',
                 'c.rgb = pow((C1 + C2 * m) / (1.0 + C3 * m), vec3(M2));'):
        assert text.count('    ' + line + '\n') == 1 or text.count(line + '\n') == 1, line
    assert text.rstrip().endswith('return c;\n}') and text.count('c.rgb') == 2     # alpha as it came:
    assert 'c.a' not in text and 'c[' not in text and 'c.w' not in text and text.count('c = ') == 1
    assert room.generate('dim', 1000) != text != room.generate('bright', 600)
    for peak in (100, 10000):       # the bounds themselves are made
        assert f'luxacris room (dim, {peak} nits)' in room.generate('dim', peak)


@pytest.mark.parametrize('name, peak', [('dark', 1000), ('sunny', 1000), ('dim', 99), ('dim', 10001), ('dim', 1000.0),
                                        ('dim', True), ('dim', None)])
def test_no_shader_for_a_room_or_a_peak_it_is_not_made_for(name, peak):
    with pytest.raises(ValueError):
        room.generate(name, peak)


def test_the_file_is_written_once_and_named_as_the_player_knows_its_shader(tmp_path):
    path = room.shader_file('dim', 800, tmp_path)
    assert path.read_text(encoding='utf-8') == room.generate('dim', 800)
    assert path.name.startswith('room-dim-800nits-') and path.suffix == '.glsl'
    stamp = path.stat().st_mtime_ns
    assert room.shader_file('dim', 800, tmp_path) == path and path.stat().st_mtime_ns == stamp
    assert room.shader_file('bright', 800, tmp_path) != path
    for line in (str(path), 'luxacris room (dim, 800 nits)'):
        assert [kind for kind, pattern in SHADER_NAMES.items() if pattern.search(line)] == ['room'], line


def test_the_shader_hooks_either_stage_with_the_same_pass(tmp_path):
    """OUTPUT (every render) or CONVERTED (once per frame): only the hook line differs, and the file says which."""
    output, converted = (room.generate('bright', 1000, stage) for stage in room.STAGES)
    assert converted == output.replace('//!HOOK OUTPUT\n', '//!HOOK CONVERTED\n') != output
    assert room.generate('bright', 1000) == output
    path = room.shader_file('bright', 1000, tmp_path, stage='CONVERTED')
    assert path.read_text(encoding='utf-8') == converted
    assert path.name.startswith('room-bright-1000nits-converted-') and room.shader_file('bright', 1000, tmp_path) != path
    assert [kind for kind, pattern in SHADER_NAMES.items() if pattern.search(str(path))] == ['room']


def test_room_is_the_last_stage_before_dither(tmp_path):
    assert PIPELINE[-2:] == ('room', 'dither')
    props = picture_properties()
    assert with_room(props) == props and with_room(props, None)['glsl-shaders'] == []
    dithered = with_dither(props, 'ed', 8, str(tmp_path / 'dither.glsl'))
    chain = with_room(dithered, str(tmp_path / 'room.glsl'))['glsl-shaders']
    assert [Path(p).name for p in chain] == ['room.glsl', 'dither.glsl'] and chain.stages == ['room', 'dither']


# ---- where it runs

def plan(display=HDR, source='hdr', target=PQ, mapped=False, **setup):
    return room_plan(DisplaySetup(**setup), display, source, target, mapped)


def test_dark_runs_nothing_and_says_nothing():
    assert plan() == RoomPlan('dark') == plan(room='cellar')
    assert plan(source='sdr', target=None, display=None) == RoomPlan('dark')


def test_it_runs_for_hdr_video_on_an_hdr10_output_at_the_peak_the_video_is_fitted_to():
    assert plan(room='bright') == RoomPlan('bright', True, 1000)
    assert plan(room='dim', target={**PQ, 'max-luma': 648.6}) == RoomPlan('dim', True, 649)
    assert plan(room='dim', peak=600) == RoomPlan('dim', True, 600)                 # the chosen Peak brightness
    assert plan(room='dim', target=None) == RoomPlan('dim', True, 1100)             # before mpv reports: the display's
    assert plan(room='dim', target={}, mode='hdr10', display=SDR) == RoomPlan('dim', True, 1100)
    assert plan(room='dim', target={**PQ, 'colorlevels': 'full'}, output_range='full') == RoomPlan('dim', True, 1000)
    assert plan(room='dim', target={**PQ, 'max-luma': 99.6}) == RoomPlan('dim', True, 100)
    assert plan(room='dim', target={**PQ, 'max-luma': 10000.4}) == RoomPlan('dim', True, 10000)
    # the display tone-maps: the output's peak is the video's (each scene's), the display's own is used
    for mapper in ('display', 'display-dynamic'):
        assert plan(room='dim', tone_mapper=mapper, target={**PQ, 'max-luma': 4000.0}) == RoomPlan('dim', True, 1100)
        assert plan(room='dim', tone_mapper=mapper, peak=600) == RoomPlan('dim', True, 600)


@pytest.mark.parametrize('kwargs, reason', [
    (dict(source='sdr'), 'HDR video only'),
    (dict(source=None), 'no HDR video yet'),
    (dict(target={'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 203.0}), 'SDR output'),
    (dict(target={'gamma': 'hlg', 'primaries': 'bt.2020', 'max-luma': 1000.0}), 'PQ output only'),
    (dict(target=None, display=SDR), 'SDR output'),
    (dict(target=None, mode='sdr'), 'SDR output'),
    (dict(target=None, display=None), 'display not known'),
    (dict(target={**PQ, 'primaries': 'display-p3'}), 'BT.2020 output only'),
    (dict(target={'gamma': 'pq', 'primaries': 'bt.2020'}, display=None), "the output's peak is not known"),
    (dict(target={**PQ, 'max-luma': 50.0}), 'the peak is under 100 nits'),
    (dict(peak=80), 'the peak is under 100 nits'),                      # chosen, and known
    (dict(target={**PQ, 'max-luma': float('nan')}), "the output's peak is not known"),
    (dict(target={**PQ, 'max-luma': float('inf')}), "the output's peak is not known"),
    (dict(target={'gamma': 'linear', 'primaries': 'bt.709'}), 'PQ output only'),         # scRGB is an HDR output
    (dict(target={'gamma': 'scrgb', 'primaries': 'bt.709'}), 'PQ output only'),
    (dict(target={**PQ, 'max-luma': 10000.6}), 'the peak is over 10000 nits'),
    (dict(target={**PQ, 'max-luma': 20000.0}), 'the peak is over 10000 nits'),
    (dict(target={**PQ, 'colorlevels': 'limited'}), 'full-range output only'),
    (dict(target=None, output_range='limited'), 'full-range output only'),               # before mpv reports
    (dict(output_range='limited', target={**PQ, 'colorlevels': 'full'}), 'full-range output only'),
    (dict(mode='sdr'), 'SDR output'),                   # chosen: mpv still reports the last frame's PQ target
    (dict(target={**PQ, 'max-luma': 4000.0}, tone_mapper='display', display=replace(HDR, max_nits=None)),
     "the output's peak is not known"),
])
def test_where_it_does_not_run_it_says_why_and_nothing_stands_in(kwargs, reason):
    assert plan(room='bright', **kwargs) == RoomPlan('bright', reason=reason)


def test_in_the_colour_mapping_any_pq_output_takes_it():
    """The place decides first: in the renderer's colour mapping Room works on the light before the output's coding,
    so a limited-range or another gamut's PQ output takes it; its pass needs full-range BT.2020 codes."""
    for kwargs in (dict(target={**PQ, 'colorlevels': 'limited'}), dict(target=None, output_range='limited'),
                   dict(target={**PQ, 'primaries': 'display-p3'})):
        assert plan(room='bright', mapped=True, **kwargs) == RoomPlan('bright', True, 1000 if kwargs['target'] else 1100)
    assert plan(room='bright', mapped=True, target={'gamma': 'hlg', 'primaries': 'bt.2020'}).reason == 'PQ output only'


def test_the_choice_is_stored_and_the_browsers_menu_may_change_it():
    assert DisplaySetup().room == 'dark' and dump_display(DisplaySetup())['room'] == 'dark'
    for key in ROOMS:
        assert load_display(dump_display(DisplaySetup(room=key))).room == key
        assert validate_display({'room': key}) == {'room': key}
    assert load_display({'room': 'sunny'}).room == 'dark' and load_display({'room': True}).room == 'dark'
    for junk in ('sunny', True, None, 1):
        with pytest.raises(ValueError):
            validate_display({'room': junk})


# ---- the player

def hdr_window(tmp_path, monkeypatch, info=HDR, **kwargs):
    from luxacris import display_probe
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: info)
    return make_window(tmp_path, monkeypatch, **kwargs)


def event(window, name, data):
    window._event({'event': 'property-change', 'name': name, 'data': data})


def room_shaders(window):
    return sorted(Path(path).name for path, kind in window._chain_kinds.items() if kind == 'room')


def test_the_player_runs_it_for_hdr_video_on_an_hdr_output_only(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        assert window.display_setup().room == 'bright' and window.room_active is None
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', SDR_VIDEO)
        event(window, 'video-target-params', SDR_ON_PQ)
        assert window.room_active is None and 'room' not in window.active_shaders
        assert window.display.room_value() == 'Bright · HDR video only'
        assert not any(line.startswith('Room') for line in window.processing_lines())
        event(window, 'video-params', PQ_VIDEO)                 # an HDR video: Room with its first frames
        assert window.room_active == ('bright', 1100)           # the SDR frames' target is not taken: the display's
        event(window, 'video-target-params', PQ)                # the HDR frame's
        assert window.room_active == ('bright', 1000) and 'room' in window.active_shaders
        name = room.shader_file('bright', 1000, tmp_path).name
        assert room_shaders(window) == [name]
        chain = [value for key, value in fake.sets() if key == 'glsl-shaders'][-1]
        assert name in [Path(p).name for p in chain]
        assert chain.stages.index('room') == len(chain.stages) - 1 - chain.stages.count('dither')
        assert window.display.room_value() == 'Bright'
        assert 'Room: Bright · dark and middle tones raised, up to the 1000 nits peak' in window.processing_lines()
        event(window, 'video-target-params', {**PQ, 'max-luma': 800.0})     # another peak: made for it
        assert window.room_active == ('bright', 800)
        assert room_shaders(window) == [room.shader_file('bright', 800, tmp_path).name]
        event(window, 'video-target-params', {'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 203.0})
        assert window.room_active is None and room_shaders(window) == []
        assert window.display.room_value() == 'Bright · SDR output'
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        event(window, 'video-params', SDR_VIDEO)
        assert window.room_active is None and room_shaders(window) == []
    finally:
        window.close()


def test_its_pass_runs_at_output_the_last_before_dither(tmp_path, monkeypatch, media):
    """Its pass (a build without the colour mapping's Room, here one with the frame's stage CONVERTED) runs at
    OUTPUT, the last before Dither whatever Dither runs (error diffusion as Auto plans it on a 10-bit output, an
    output hook after Room, or Fit to this GPU's first step to blue noise in its place), after Motion's pictures
    and after your shaders at Output."""
    from luxacris import mpv_build
    from luxacris.config import CONVERTED_PATCH, OUTPUT_FLOAT32_PATCH
    from luxacris.player_motion import MotionPlan
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright', 'display/refresh_sync': 'audio'})
    try:
        monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: prefix in (CONVERTED_PATCH, OUTPUT_FLOAT32_PATCH))
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'container-fps', 24.0)
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        output = room.shader_file('bright', 1000, tmp_path).name
        window._stages_state = 'exact'                      # its 32-bit output stages checked
        event(window, 'video-target-params/pixelformat', 'rgb10a2')     # a 10-bit output
        assert window.output_depth == 10 and window._dither_planned[1][:2] == ('ed', 10)
        assert last_chain(fake).stages[-2:] == ['room', 'dither'] and room_shaders(window) == [output]
        assert window.room_active == ('bright', 1000)
        # Fit to this GPU's first step: blue noise in place of the error diffusion
        candidate = window._tier_apply_candidate
        monkeypatch.setattr(window, '_tier_apply_candidate', lambda step: step == 'dither10')
        window.apply_picture()
        assert window.dither_stepped and last_chain(fake).stages[-1] == 'room' and room_shaders(window) == [output]
        monkeypatch.setattr(window, '_tier_apply_candidate', candidate)

        def moving(bypass=False):
            window.motion_runs = MotionPlan('smooth')
            return str(tmp_path / 'motion-x.glsl'), 'On'
        monkeypatch.setattr(window, '_motion_setting', moving)
        yours = tmp_path / 'yours.glsl'
        yours.write_text('//!HOOK OUTPUT\n//!BIND HOOKED\nvec4 hook() { return HOOKED_texOff(0); }\n',
                         encoding='utf-8')
        original = window.your_shaders.with_shaders
        monkeypatch.setattr(window.your_shaders, 'with_shaders',
                            lambda props, bypass: with_stage(original(props, bypass), 'custom_output', str(yours)))
        window.apply_picture()
        stages = last_chain(fake).stages
        assert stages.index('motion') < stages.index('custom_output') < stages.index('room') == len(stages) - 2
        assert room_shaders(window) == [output]
    finally:
        window.close()


def last_opts(fake):
    """Room's options in the last libplacebo-opts sent."""
    sent = [value for key, value in fake.sets() if key == 'libplacebo-opts']
    return [o for o in (sent[-1] if sent else '').split(',') if o.startswith('surround_')]


def mapped(name, peak):
    return [f'surround_power={room.exponent(name)!r}', f'surround_peak={peak}']


def test_where_the_build_has_it_room_runs_in_the_colour_mapping_unless_your_output_shaders_come_first(
        tmp_path, monkeypatch, media):
    """On a build with Room's options in the renderer's colour mapping (SURROUND_PATCH) that sets a picture change's
    options together (TOGETHER_PATCH) Room runs there: no shader, its power and peak in libplacebo-opts. Your
    shaders at Output take it to its shader at OUTPUT, after them; gone, it is back in the mapping. A build without
    set-options or without the options runs its shader at OUTPUT; wherever its shader runs, its power 0 is sent,
    and a build without the options gets none of them."""
    from luxacris import mpv_build
    from luxacris.config import CONVERTED_PATCH, SURROUND_PATCH
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: prefix in (CONVERTED_PATCH, SURROUND_PATCH))
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        output = room.shader_file('bright', 1000, tmp_path).name
        inside, off = ([], mapped('bright', 1000)), ['surround_power=0']
        assert window.room_active == ('bright', 1000) and (room_shaders(window), last_opts(fake)) == inside
        assert 'room' not in last_chain(fake).stages
        yours = tmp_path / 'yours.glsl'
        yours.write_text('//!HOOK OUTPUT\n//!BIND HOOKED\nvec4 hook() { return HOOKED_texOff(0); }\n',
                         encoding='utf-8')
        original = window.your_shaders.with_shaders
        monkeypatch.setattr(window.your_shaders, 'with_shaders',
                            lambda props, bypass: with_stage(original(props, bypass), 'custom_output', str(yours)))
        window.apply_picture()
        assert (room_shaders(window), last_opts(fake)) == ([output], off)
        monkeypatch.setattr(window.your_shaders, 'with_shaders', original)
        window.apply_picture()
        assert (room_shaders(window), last_opts(fake)) == inside
        window.backend.options_together = False      # a build without set-options: Room is its pass there
        window.apply_picture()
        assert (room_shaders(window), last_opts(fake)) == ([output], off)
        window.backend.options_together = True
        monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: prefix == CONVERTED_PATCH)
        window.apply_picture()
        assert (room_shaders(window), last_opts(fake)) == ([output], [])
        assert window.room_active == ('bright', 1000)
    finally:
        window.close()


MOTION_FORMS = {'regular': 0, 'full': motion.FULL, 'lighter': motion.LIGHTER, 'over2': motion.OVER2,
                'over3': motion.OVER3}
MAPPED_OUTPUTS = {'bt2020': ({}, PQ), 'limited': ({'output_range': 'limited'}, {**PQ, 'colorlevels': 'limited'}),
                  'p3': ({}, {**PQ, 'primaries': 'display-p3'})}


@pytest.mark.parametrize('output', MAPPED_OUTPUTS)
@pytest.mark.parametrize('form', MOTION_FORMS)
def test_beside_each_form_of_motion_room_stays_in_the_colour_mapping_on_every_pq_output(
        tmp_path, monkeypatch, media, form, output):
    """Beside Motion in each of its forms (the regular one and those for frames faster than the refreshes) Room stays
    in the colour mapping on each PQ output it takes there (full-range BT.2020, limited range, other primaries: its
    pass takes neither of the last two), at the peak chosen: no shader of its own, its power and peak in
    libplacebo-opts, and the row and the Processing line say the Room that runs; another room is its options."""
    from luxacris import mpv_build
    from luxacris.config import CONVERTED_PATCH, SURROUND_PATCH
    from luxacris.player_motion import MotionPlan
    folder, files = media
    setup, target = MAPPED_OUTPUTS[output]
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: prefix in (CONVERTED_PATCH, SURROUND_PATCH))
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', target)
        window.set_display_setup(peak=600, **setup)

        def moving(bypass=False):
            window.motion_runs = MotionPlan('smooth', faster=MOTION_FORMS[form])
            return str(tmp_path / 'motion-x.glsl'), 'On'
        monkeypatch.setattr(window, '_motion_setting', moving)
        window.apply_picture()
        assert window.motion_runs.faster == MOTION_FORMS[form] and 'motion' in last_chain(fake).stages
        assert (room_shaders(window), last_opts(fake)) == ([], mapped('bright', 600))
        assert window.room_active == ('bright', 600) and window.display.room_value() == 'Bright'
        assert 'Room: Bright · dark and middle tones raised, up to the 600 nits peak' in window.processing_lines()
        window.set_display_setup(room='dim')
        assert (room_shaders(window), last_opts(fake)) == ([], mapped('dim', 600))
    finally:
        window.close()


def test_in_the_colour_mapping_every_change_of_room_is_its_options_alone(tmp_path, monkeypatch, media):
    """In the colour mapping what moves Room mid-file (another room, Dark, the peak the output reports or the one
    chosen, the display tone-mapping, an SDR output, Compare) changes its part of libplacebo-opts and nothing of the
    shader list, and the row and the Processing line say the Room that runs."""
    from luxacris import mpv_build
    from luxacris.config import SURROUND_PATCH
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: prefix == SURROUND_PATCH)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        chain = last_chain(fake)
        assert last_opts(fake) == mapped('bright', 1000) and 'room' not in chain.stages
        steps = [(lambda: window.set_display_setup(room='dim'), mapped('dim', 1000)),
                 (lambda: window.set_display_setup(room='dark'), ['surround_power=0']),
                 (lambda: window.set_display_setup(room='bright'), mapped('bright', 1000)),
                 (lambda: event(window, 'video-target-params', {**PQ, 'max-luma': 800.0}), mapped('bright', 800)),
                 (lambda: window.set_display_setup(peak=600), mapped('bright', 600)),
                 (lambda: window.set_display_setup(peak=None, tone_mapper='display'), mapped('bright', 1100)),
                 (lambda: window.compare.click(), ['surround_power=0']),
                 (lambda: window.compare.click(), mapped('bright', 1100)),
                 (lambda: window.set_display_setup(mode='sdr'), ['surround_power=0'])]
        for change, wanted in steps:
            change()
            assert last_opts(fake) == wanted, wanted
            assert last_chain(fake) == (chain if not window.compare.isChecked() else []), wanted
        assert window.room_active is None and window.display.room_value() == 'Bright · SDR output'
        window.set_display_setup(mode='auto')
        event(window, 'video-target-params', PQ)
        assert last_opts(fake) == mapped('bright', 1100) and window.room_active == ('bright', 1100)
        assert 'Room: Bright · dark and middle tones raised, up to the 1100 nits peak' in window.processing_lines()
    finally:
        window.close()


def test_while_the_next_file_is_opened_room_in_the_colour_mapping_changes_its_options_alone(
        tmp_path, monkeypatch, media):
    """A change while a file is being opened reaches the outgoing video's picture with Room's options alone (the
    shader list sent again as it was, in the same command), and nothing of the incoming video's picture is built
    before its start-file."""
    from luxacris import mpv_build
    from luxacris.config import SURROUND_PATCH
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: prefix == SURROUND_PATCH)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        sent = window._tier_applied[0]
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)    # the next one: no header
        window.open_path(files['Ep 2.mkv'])
        built = []
        monkeypatch.setattr(window, 'apply_picture', lambda *args: built.append(args))
        fake.clear()
        window.set_display_setup(room='dim')
        assert window.room_active == ('dim', 1000) and last_opts(fake) == mapped('dim', 1000)
        assert last_chain(fake) == sent
        fake.clear()
        event(window, 'video-target-params', {**PQ, 'max-luma': 800.0})    # the outgoing video's own report
        assert last_opts(fake) == mapped('dim', 800) and fake.together('glsl-shaders', 'libplacebo-opts')
        window.set_display_setup(room='dark')
        assert window.room_active is None and last_opts(fake) == ['surround_power=0'] and last_chain(fake) == sent
        assert built == []
    finally:
        window.close()


def test_the_row_changes_it_live_and_says_it(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active is None and window.display.room_value() == 'Dark'
        row = next(r for r in display_rows(window, 'display') if r.get('title') == 'Room')
        assert row['kind'] == 'slider' and row['value'] == 'Dark'
        assert [(s['title'], s['checked'], s['change']) for s in row['steps']] == [
            ('Dark', True, {'room': 'dark'}), ('Dim', False, {'room': 'dim'}), ('Bright', False, {'room': 'bright'})]
        fake.clear()
        window.set_display_setup(room='dim')
        assert window.room_active == ('dim', 1000)
        assert [a[1] for a in fake.named('show-text')][-1] == 'Room: Dim'
        assert window.settings.value('display/room') == 'dim'
        again = []
        with monkeypatch.context() as held:         # nothing changed: the picture is not set again
            held.setattr(window, 'apply_picture', lambda *a, **k: again.append(a))
            window._room_follows()
            event(window, 'video-target-params', PQ)
        assert again == []
        row = next(r for r in display_rows(window, 'display') if r.get('title') == 'Room')
        assert row['value'] == 'Dim' and [s['checked'] for s in row['steps']] == [False, True, False]
        window.set_display_setup(peak=600)                      # the peak it is made for follows
        assert window.room_active == ('dim', 600)
        window.set_display_setup(room='dark')
        assert window.room_active is None and room_shaders(window) == []
        assert [a[1] for a in fake.named('show-text')][-1] == 'Room: Dark'
    finally:
        window.close()


def test_compare_shows_the_picture_without_it(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        fake.clear()
        window.compare.click()
        assert window.room_active is None and room_shaders(window) == []
        assert fake.together('glsl-shaders', 'scale', 'dither')     # the picture without it: one command
        assert window.display_setup().room == 'bright'
        assert window.display.room_value() == 'Bright · Compare shows the original'
        assert not any(line.startswith('Room') for line in window.processing_lines())
        window.compare.click()
        assert window.room_active == ('bright', 1000)
    finally:
        window.close()


def test_beside_the_levels_in_the_conversion_room_keeps_its_place_in_the_colour_mapping(tmp_path, monkeypatch, media):
    """A build with the levels in the renderer's conversion (LEVELS_PATCH): they come before Room's part of the
    mapping there, so with them on Room stays in the mapping, no shader for either, on a limited-range output too
    (both work on the light before the output's coding)."""
    from luxacris import mpv_build
    from luxacris.config import CONVERTED_PATCH, LEVELS_PATCH, SURROUND_PATCH
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright', 'display/peak': '1000'})
    try:
        monkeypatch.setattr(mpv_build, 'carries',
                            lambda mpv, prefix: prefix in (CONVERTED_PATCH, SURROUND_PATCH, LEVELS_PATCH))
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        window.set_picture({'brightness': 10})
        sent = [value for key, value in fake.sets() if key == 'libplacebo-opts'][-1]
        assert 'levels=yes' in sent.split(',') and not {'levels', 'room'} & set(last_chain(fake).stages)
        assert window.room_active == ('bright', 1000) and (room_shaders(window), last_opts(fake)) == (
            [], mapped('bright', 1000))
        window.set_display_setup(output_range='limited')
        event(window, 'video-target-params', {**PQ, 'colorlevels': 'limited'})
        assert window.room_active == ('bright', 1000) and last_opts(fake) == mapped('bright', 1000)
        assert window.levels_running()
    finally:
        window.close()


@pytest.mark.parametrize('form', ['mapped', 'pass'])
def test_an_sdr_copy_needing_a_picture_of_its_own_is_not_taken_by_an_mpv_without_it(tmp_path, monkeypatch, media,
                                                                                     form):
    """An mpv without a shot's own render options (SHOT_OPTIONS_PATCH): an SDR copy (a screenshot on an HDR output,
    rendered in sRGB) that needs Room's pass left out is not taken and says why; with Room in the colour mapping,
    which runs on a PQ output only, it needs nothing of its own and is taken. The live picture is never changed."""
    from luxacris import mpv_build
    from luxacris.config import CONVERTED_PATCH, SURROUND_PATCH
    from luxacris.local_view import SHOT_UNCARRIED, ViewFeature
    from test_local_view import Async, screenshot_folder, texts
    folder, files = media
    shots = screenshot_folder(tmp_path, monkeypatch)
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright',
                                                               'screenshot/folder': str(shots)})
    try:
        carried = (CONVERTED_PATCH, SURROUND_PATCH) if form == 'mapped' else (CONVERTED_PATCH,)
        monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: prefix in carried)
        monkeypatch.setattr(window.backend, 'command_async', Async(fake))
        view = next(f for f in window.features if isinstance(f, ViewFeature))
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        assert ('room' in last_chain(fake).stages) == (form == 'pass')
        view.set_screenshot_options(hdr_output='sdr')
        fake.clear()
        view.screenshot()
        shot = [call for call in fake.calls if call[:2] == ('async', 'screenshot')]
        if form == 'pass':
            assert shot == [] and texts(fake)[-1] == f'Screenshot failed · {SHOT_UNCARRIED}'
        else:
            assert shot == [('async', 'screenshot', 'subtitles')]
            window._event({'request_id': fake.request, 'error': 'success', 'data': {}})
        assert [key for key, value in fake.sets() if key in ('glsl-shaders', 'libplacebo-opts')] == []
    finally:
        window.close()


def test_an_sdr_copy_with_its_own_render_options_has_no_room(tmp_path, monkeypatch, media):
    """A build with a shot's own render options (SHOT_OPTIONS_PATCH): an SDR copy runs the window's shaders but
    Room's (it adapts the window's HDR picture to the room), named in its command: the window's list without Room's
    shader, in its order and naming no other (mpv refuses a shot's shader the window does not run); the live list
    stays as it is."""
    from luxacris import mpv_build
    from luxacris.config import CONVERTED_PATCH, SHOT_OPTIONS_PATCH
    from luxacris.local_view import ViewFeature
    from test_local_view import Async, screenshot_folder
    folder, files = media
    shots = screenshot_folder(tmp_path, monkeypatch)
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright',
                                                               'screenshot/folder': str(shots)})
    try:
        monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: prefix in (CONVERTED_PATCH, SHOT_OPTIONS_PATCH))
        monkeypatch.setattr(window.backend, 'command_async', Async(fake))
        view = next(f for f in window.features if isinstance(f, ViewFeature))
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        chain = last_chain(fake)
        assert 'room' in chain.stages
        view.set_screenshot_options(hdr_output='sdr')
        fake.clear()
        view.screenshot()
        command = fake.calls[-1]
        assert command[:4] == ('async', 'screenshot', 'subtitles', 'unused')
        assert command[4]['glsl-shaders'] == [str(p) for p in chain if p not in chain.paths_of('room')]
        window._event({'request_id': fake.request, 'error': 'success', 'data': {}})
        assert [value for key, value in fake.sets() if key == 'glsl-shaders'] == []
    finally:
        window.close()


def test_a_shader_that_fails_on_this_gpu_is_off_and_says_so(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        path = next(path for path, kind in window._chain_kinds.items() if kind == 'room')
        deband = window.deband_failed
        window._disabled_reply([path], 'Failed executing hook, disabling')      # mpv names the shader it disabled
        assert window.room_failed == 'failed on this GPU'
        assert window.room_active is None and room_shaders(window) == []
        assert window.deband_failed == deband                                   # nothing else is blamed
        assert window.display.room_value() == 'Bright · failed on this GPU'
        assert 'Room: off · failed on this GPU' in window.processing_lines()
        window.set_display_setup(room='dim')                                    # off for the session
        assert window.room_active is None and window.display.room_value() == 'Dim · failed on this GPU'
        window.set_display_setup(room='dark')
        assert window.display.room_value() == 'Dark'                            # Dark is no failure
    finally:
        window.close()


def test_a_failure_of_its_pass_is_the_passs_alone(tmp_path, monkeypatch, media):
    """A failure of Room's pass (mpv disabled its shader) is the pass's: beside Motion with your shaders at Output
    Room is its pass, which fails and stays off for the session, and the row says so; with them gone Room's place is
    the colour mapping, where it runs and the row and the Processing line say nothing of the failure; back with
    them, the pass is off again."""
    from luxacris import mpv_build
    from luxacris.config import SURROUND_PATCH
    from luxacris.player_motion import MotionPlan
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: prefix == SURROUND_PATCH)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert last_opts(fake) == mapped('bright', 1000)

        def moving(bypass=False):
            window.motion_runs = MotionPlan('smooth')
            return str(tmp_path / 'motion-x.glsl'), 'On'
        monkeypatch.setattr(window, '_motion_setting', moving)
        yours = tmp_path / 'yours.glsl'
        yours.write_text('//!HOOK OUTPUT\n//!BIND HOOKED\nvec4 hook() { return HOOKED_texOff(0); }\n',
                         encoding='utf-8')
        original = window.your_shaders.with_shaders
        with_yours = lambda props, bypass: with_stage(original(props, bypass), 'custom_output', str(yours))  # noqa: E731
        monkeypatch.setattr(window.your_shaders, 'with_shaders', with_yours)
        window.apply_picture()
        failed, = last_chain(fake).paths_of('room')
        window._disabled_reply([failed], 'Failed executing hook, disabling')
        assert window.room_active is None and window.display.room_value() == 'Bright · failed on this GPU'
        monkeypatch.setattr(window.your_shaders, 'with_shaders', original)
        window.apply_picture()
        assert 'motion' in last_chain(fake).stages and window.room_mapped()
        assert (room_shaders(window), last_opts(fake)) == ([], mapped('bright', 1000))
        assert window.room_active == ('bright', 1000) and window.display.room_value() == 'Bright'
        assert 'Room: Bright · dark and middle tones raised, up to the 1000 nits peak' in window.processing_lines()
        monkeypatch.setattr(window.your_shaders, 'with_shaders', with_yours)
        window.apply_picture()
        assert window.room_active is None and room_shaders(window) == []
        assert window.display.room_value() == 'Bright · failed on this GPU'
    finally:
        window.close()


def test_a_shader_that_cannot_be_written_is_off_and_says_so(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        asked = []

        def full(*args):
            asked.append(args[:2])
            raise OSError('the disk is full')

        said = []
        monkeypatch.setattr(room, 'shader_file', full)
        monkeypatch.setattr(window, '_player_note', said.append)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)         # the first frame, before mpv's target: the display's peak
        event(window, 'video-target-params', PQ)
        window.apply_picture()
        assert asked == [('bright', 1100)]              # asked once: off for the session, not at every picture
        assert window.room_failed == 'its shader could not be written'
        assert window.room_active is None and room_shaders(window) == []
        assert [n for n in said if n.startswith('Room')] == [
            'Room is off: its shader could not be written: the disk is full']
        assert window.display.room_value() == 'Bright · its shader could not be written'
        assert 'Room: off · its shader could not be written' in window.processing_lines()
        window.set_display_setup(peak=600)
        assert asked == [('bright', 1100)] and window.room_active is None
    finally:
        window.close()


def test_the_player_knows_rooms_file_and_its_pass_names(tmp_path):
    from luxacris import package_check, user_shaders
    name = room.shader_file('dim', 1000, tmp_path).name
    assert name.startswith(package_check.CHAIN_PREFIXES['room'])
    assert user_shaders.PLUGIN_NAMES['room'] == 'Room' and set(SHADER_NAMES) <= set(user_shaders.PLUGIN_NAMES)


def test_another_displays_peak_is_followed_while_the_display_tone_maps(tmp_path, monkeypatch, media):
    """With the display tone-mapping mpv's target is the video's: only the probe says the display's peak."""
    from luxacris import display_probe
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright',
                                                               'display/tone_mapper': 'display'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-target-params', {**PQ, 'max-luma': 4000.0})
        event(window, 'video-params', PQ_VIDEO)
        assert window.room_active == ('bright', 1100)
        monkeypatch.setattr(display_probe, 'display_info', lambda target=None: replace(HDR, max_nits=600.0))
        assert window.display.reprobe()
        assert window.room_active == ('bright', 600)
        assert room_shaders(window) == [room.shader_file('bright', 600, tmp_path).name]
        assert 'Room: Bright · dark and middle tones raised, up to the 600 nits peak' in window.processing_lines()
        monkeypatch.setattr(display_probe, 'display_info', lambda target=None: replace(HDR, max_nits=800.0))
        window.display.probed_at = -1e9
        assert window.display.maybe_reprobe()           # the check on activation
        assert window.room_active == ('bright', 800)
        monkeypatch.setattr(display_probe, 'display_info', lambda target=None: None)
        window.display.reprobe()                        # the display is lost: nothing runs, and the row says why
        assert window.room_active is None and room_shaders(window) == []
        assert not any(line.startswith('Room') for line in window.processing_lines())
    finally:
        window.close()


def test_a_video_whose_kind_is_not_known_yet_gets_none(tmp_path, monkeypatch, media):
    """The next file after an HDR one: until its frames are decoded, or its header predicts it, it is not
    taken for HDR; a closed file leaves nothing running."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000) and window.display.kind() == 'hdr'
        load(window, fake, files['Ep 2.mkv'])           # no prediction: its kind is not known
        assert window.display.kind() == 'hdr' and window.display.room_kind() is None
        assert window.room_active is None and room_shaders(window) == []
        assert window.display.room_value() == 'Bright · no HDR video yet'
        event(window, 'video-params', SDR_VIDEO)
        assert window.room_active is None and window.display.room_value() == 'Bright · HDR video only'
        load(window, fake, files['Ep 10.mkv'])
        event(window, 'video-params', PQ_VIDEO)         # an HDR one: from its first decoded frame
        assert window.room_active == ('bright', 1000)   # before this file's target: Ep 1's, on the same output
        event(window, 'video-target-params', {**PQ, 'max-luma': 900.0})
        assert window.room_active == ('bright', 900)
        load(window, fake, files['Ep 2.mkv'])           # another HDR one, not predicted either
        assert window.display.kind() == 'hdr' and window.room_active is None
        event(window, 'video-params', PQ_VIDEO)         # the display's kind did not change, Room's did
        assert window.room_active == ('bright', 900) and room_shaders(window) != []
        with monkeypatch.context() as held:             # the test's own stand-in alone ends here
            held.setattr(window.display, 'predicted', lambda: 'hdr')
            load(window, fake, files['Ep 1.mkv'])       # predicted from its header: Room stays through the change
            assert window.room_active is not None and room_shaders(window) != []
        window.close_file()
        assert window.room_active is None and room_shaders(window) == []
        assert not any(line.startswith('Room') for line in window.processing_lines())
    finally:
        window.close()


@pytest.mark.parametrize('place', ['mapping', 'another build'])
def test_on_a_limited_range_pq_output_it_runs_where_its_place_is_the_colour_mapping(tmp_path, monkeypatch, media,
                                                                                     place):
    """Output range Limited (the HDR page's row): on the player's build Room stays in the renderer's colour mapping,
    which works on the light before the output's coding; as its pass (another build) it needs full-range codes, so
    it is off and the row says why."""
    from luxacris import mpv_build
    from luxacris.config import SURROUND_PATCH
    from luxacris.display_menu import display_rows
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright', 'display/peak': '1000'})
    try:
        monkeypatch.setattr(mpv_build, 'carries',
                            lambda mpv, prefix: place != 'another build' and prefix == SURROUND_PATCH)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        limited = next(row['change'] for row in display_rows(window, 'output_range')
                       if row.get('change') == {'output_range': 'limited'})
        window.set_display_setup(**limited)
        event(window, 'video-target-params', {**PQ, 'colorlevels': 'limited'})
        assert ('video-output-levels', 'limited') in fake.sets()
        if place == 'mapping':
            assert window.room_active == ('bright', 1000) and last_opts(fake) == mapped('bright', 1000)
            assert window.display.room_value() == 'Bright' and not room_shaders(window)
        else:
            assert window.room_active is None and not room_shaders(window)
            assert window.display.room_value() == 'Bright · full-range output only'
    finally:
        window.close()


def test_an_output_chosen_as_sdr_takes_it_out_before_mpv_reports(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        window.set_display_setup(mode='sdr')            # mpv's last report is still the PQ target
        assert window.display.output_target().get('gamma') == 'pq'
        assert window.room_active is None and room_shaders(window) == []
        assert window.display.room_value() == 'Bright · SDR output'
        window.set_display_setup(mode='hdr10', output_range='limited')
        assert window.room_active is None and window.display.room_value() == 'Bright · full-range output only'
        window.set_display_setup(output_range='auto')
        assert window.room_active == ('bright', 1000)
        event(window, 'video-target-params', {**PQ, 'colorlevels': 'limited'})    # mpv chose limited itself
        assert window.room_active is None and window.display.room_value() == 'Bright · full-range output only'
    finally:
        window.close()


def test_a_dolby_vision_base_layer_shown_without_its_rpu_is_followed(tmp_path, monkeypatch, media):
    """The kind changes with no new video-params: the output's transfer of the decoded frames says so."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        kinds = iter(['sdr'])
        monkeypatch.setattr(window.display, 'source', lambda: next(kinds, 'sdr'))
        event(window, 'video-out-params/gamma', 'bt.1886')
        assert window.room_active is None and room_shaders(window) == []
    finally:
        window.close()


def test_frames_that_turn_dolby_vision_with_an_sdr_base_layer_are_followed(tmp_path, monkeypatch, media):
    """With the Dolby Vision metadata off the base layer decides the kind. Frames that turn Dolby Vision with
    the same transfer and size change no format of the chain: Room alone follows the video."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        window.set_display_setup(dolby_vision=False)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-out-params/gamma', 'bt.1886')
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.display.source() == 'hdr' and window.room_active == ('bright', 1000)
        event(window, 'video-params', dict(PQ_VIDEO, colormatrix='dolbyvision'))    # its base layer is SDR
        assert window.display.source() == 'sdr'
        assert window.room_active is None and room_shaders(window) == []
        assert window.display.room_value() == 'Bright · HDR video only'
        event(window, 'video-params', PQ_VIDEO)
        assert window.room_active == ('bright', 1000) and room_shaders(window) != []
    finally:
        window.close()


def first_call(fake, *names):
    """The place in fake.calls of the first command that names one of `names` (a property, a command)."""
    places = [n for n, call in enumerate(fake.calls) if any(name in call for name in names)]
    assert places, (names, sorted({str(call[1]) for call in fake.calls if len(call) > 1}))
    return places[0]


def test_a_closed_file_leaves_nothing_running_though_its_header_is_kept(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.display.expect(HDR10_HEADER)             # as the open does where the header is read in time
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.display.predicted() == 'hdr' and window.room_active == ('bright', 1000)
        window.close_file()
        assert window.display.predicted() == 'hdr'      # the header is still kept
        assert window.display.room_kind() is None
        assert window.room_active is None and room_shaders(window) == []
        assert window.display.room_value() == 'Bright · no HDR video yet'
        assert not any(line.startswith('Room') for line in window.processing_lines())
    finally:
        window.close()


def test_room_leaves_with_the_outputs_signal_or_range_change(tmp_path, monkeypatch, media):
    """The output's options and the shader list Room leaves go as one command: no frame is drawn between them."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        fake.clear()
        window.set_display_setup(output_range='limited')
        assert window.room_active is None and fake.together('glsl-shaders', 'video-output-levels')
        window.set_display_setup(output_range='auto')
        assert window.room_active == ('bright', 1000)
        fake.clear()
        window.set_display_setup(mode='sdr')
        assert window.room_active is None and fake.together('glsl-shaders', 'target-colorspace-hint')
    finally:
        window.close()


@pytest.mark.parametrize('header, stays', [(None, False), (SDR_HEADER, False), (HDR10_HEADER, True)])
def test_the_next_videos_room_is_decided_when_it_starts(tmp_path, monkeypatch, media, header, stays):
    """Until start-file the picture is the outgoing video's: nothing of the next one's is sent before
    loadfile, neither Room's shader list nor the display's settings for its kind."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: header)
        fake.clear()
        window.open_path(files['Ep 2.mkv'])
        before = fake.calls[:first_call(fake, 'loadfile')]
        assert not [call for call in before if 'glsl-shaders' in call or 'tone-mapping' in call], before
        assert window.room_active == ('bright', 1000)           # still the outgoing video's picture
        window._event({'event': 'start-file'})
        assert (window.room_active is not None) == stays and (room_shaders(window) != []) == stays
    finally:
        window.close()


def test_a_header_read_late_sets_no_picture_before_the_file_is_loaded(tmp_path, monkeypatch, media):
    """While a file is being opened the window still holds the outgoing video's state."""
    from concurrent.futures import Future
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-target-params', PQ)
        event(window, 'video-params', SDR_VIDEO)        # SDR video on the HDR10 output
        assert window.room_active is None
        window.open_path(files['Ep 2.mkv'])
        assert window.loading and not window.loaded
        late = Future()
        late.set_result(HDR10_HEADER)
        fake.clear()
        window._colour_late(late, window._open_count, None)
        assert window.room_active is None and not [call for call in fake.calls if 'glsl-shaders' in call]
        window._event({'event': 'start-file'})          # the file starts: its header says HDR
        assert window.room_active is not None and room_shaders(window) != []
    finally:
        window.close()


def test_a_header_read_late_brings_room_before_the_first_frame(tmp_path, monkeypatch, media):
    from concurrent.futures import Future
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])           # the header was not read in time: its kind is not known
        assert window.room_active is None and window.display.room_value() == 'Bright · no HDR video yet'
        late = Future()
        late.set_result(HDR10_HEADER)
        fake.clear()
        window._colour_late(late, window._open_count, None)
        assert fake.together('glsl-shaders', 'tone-mapping')    # the output for its kind and Room: one command
        assert window.display.room_value() == 'Bright'
        assert window.room_active == ('bright', 1100) and room_shaders(window) != []   # no frame yet: the display's
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
    finally:
        window.close()


def test_a_window_that_is_closing_sets_no_picture_for_room(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        with monkeypatch.context() as held:
            held.setattr(window, '_closing', True)
            fake.clear()
            event(window, 'video-target-params', dict(PQ, **{'max-luma': 600.0}))
            assert window.room_active == ('bright', 1000)
            assert not [call for call in fake.calls if 'glsl-shaders' in call]
        window._room_follows()
        assert window.room_active == ('bright', 600)
    finally:
        window.close()


def test_a_failure_mpv_does_not_name_is_rooms_where_only_room_runs(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        monkeypatch.setattr(window, 'active_shaders', {'room'})
        window._fallback_at = -1e9
        window._disabled_reply(None, 'Failed executing hook, disabling')        # no list: the log's text decides
        assert window.room_failed == 'failed on this GPU'
    finally:
        window.close()


def test_another_monitors_peak_is_followed(tmp_path, monkeypatch, media):
    from luxacris import display_mode, display_probe
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright',
                                                               'display/tone_mapper': 'display'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-target-params', {**PQ, 'max-luma': 4000.0})
        event(window, 'video-params', PQ_VIDEO)
        assert window.room_active == ('bright', 1100)
        monkeypatch.setattr(display_probe, 'display_info', lambda target=None: replace(HDR, max_nits=700.0))
        monkeypatch.setattr(display_mode, 'window_device', lambda handle: 'another monitor')
        window._screen_changed()
        assert window.room_active == ('bright', 700)
    finally:
        window.close()


def test_a_display_change_sends_the_outputs_options_and_the_picture_for_them_as_one_command(
        tmp_path, monkeypatch, media):
    """Windows HDR found off by a probe (a refresh-rate switch), on again (on activation), another monitor: the
    output's options and the picture made again for them (Room) reach mpv as one command."""
    from luxacris import display_mode, display_probe
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-target-params', PQ)
        event(window, 'video-params', PQ_VIDEO)
        monkeypatch.setattr(display_probe, 'display_info', lambda target=None: SDR)
        fake.clear()
        assert window.display.reprobe()
        assert window.room_active is None and fake.together('glsl-shaders', 'hdr-reference-white')
        monkeypatch.setattr(display_probe, 'display_info', lambda target=None: HDR)
        window.display.probed_at = -1e9
        fake.clear()
        assert window.display.maybe_reprobe()
        assert window.room_active == ('bright', 1100) and fake.together('glsl-shaders', 'hdr-reference-white')
        monkeypatch.setattr(display_probe, 'display_info', lambda target=None: SDR)
        monkeypatch.setattr(display_mode, 'window_device', lambda handle: 'another monitor')
        fake.clear()
        window._screen_changed()
        assert fake.together('glsl-shaders', 'hdr-reference-white')
    finally:
        window.close()


def room_names(fake):
    """The Room shaders of every shader list sent."""
    return [Path(path).name for key, value in fake.sets() if key == 'glsl-shaders' for path in value
            if Path(path).name.startswith('room-')]


def test_an_sdr_videos_target_is_never_taken_for_an_hdr_videos_room(tmp_path, monkeypatch, media):
    """On a PQ output mpv's target for SDR frames is its 10000 nits, no peak of the display's. At a change of video
    the outgoing frame is drawn again when the picture's options change (start-file), and its target may come after
    the next file is loaded: before this file's first video-params a target is the outgoing video's."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', SDR_VIDEO)
        event(window, 'video-target-params', SDR_ON_PQ)
        assert window.room_active is None
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: HDR10_HEADER)
        fake.clear()
        window.open_path(files['Ep 2.mkv'])
        event(window, 'video-target-params', {**SDR_ON_PQ, 'w': 1280})   # the outgoing SDR video's frames
        load(window, fake, files['Ep 2.mkv'], open=False)
        assert window.room_active == ('bright', 1100)                   # predicted HDR: none reported, the display's
        event(window, 'video-target-params', SDR_ON_PQ)                 # the SDR frame drawn again, after file-loaded
        assert window.room_active == ('bright', 1100)
        event(window, 'video-params', PQ_VIDEO)
        assert window.room_active == ('bright', 1100)
        event(window, 'video-target-params', PQ)                        # this file's first frame
        assert window.room_active == ('bright', 1000)
        assert not [name for name in room_names(fake) if name.startswith('room-bright-10000nits')], room_names(fake)
        event(window, 'video-target-params', SDR_ON_PQ)     # control: an HDR frame's target of 10000 nits is taken
        assert window.room_active == ('bright', 10000)
        assert [name for name in room_names(fake) if name.startswith('room-bright-10000nits')]
    finally:
        window.close()


def test_the_row_says_why_by_the_target_room_is_made_for(tmp_path, monkeypatch, media):
    """The row's reason comes from the target Room is made for (room_target), as the chain's Room does: the
    outgoing SDR video's frame, drawn again after the next file is loaded, reports an SDR output while Room runs
    for the HDR video."""
    sdr_out = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 203.0}
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', SDR_VIDEO)
        event(window, 'video-target-params', sdr_out)
        assert window.display.room_value() == 'Bright · HDR video only'
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: HDR10_HEADER)
        window.open_path(files['Ep 2.mkv'])
        load(window, fake, files['Ep 2.mkv'], open=False)
        event(window, 'video-target-params', sdr_out)                  # the SDR frame drawn again, after file-loaded
        assert window.room_active == ('bright', 1100)                   # predicted HDR: the display's peak
        assert window.display.room_value() == 'Bright'
        assert 'Room: Bright · dark and middle tones raised, up to the 1100 nits peak' in window.processing_lines()
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000) and window.display.room_value() == 'Bright'
        event(window, 'video-target-params', sdr_out)                  # control: this file's SDR target is taken
        assert window.room_active is None
        assert window.display.room_value() == 'Bright · SDR output'
    finally:
        window.close()


def test_the_last_hdr_videos_target_holds_for_the_next_one_while_the_output_is_the_same(tmp_path, monkeypatch, media):
    """Until mpv reports the next HDR video's target, Room is made for the last one's: the same display, its
    settings and the API give the same target. A report of this file's own stays through a new reading."""
    from luxacris import display_probe
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: HDR10_HEADER)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', {**PQ, 'max-luma': 800.0})
        assert window.room_active == ('bright', 800)
        window.open_path(files['Ep 2.mkv'])             # the outgoing video plays on until start-file
        event(window, 'video-target-params', {**PQ, 'max-luma': 900.0})     # its frames on an output with another peak
        assert window.room_active == ('bright', 900)    # its Room follows, its shader alone (_room_swap)
        load(window, fake, files['Ep 2.mkv'], open=False)
        assert window.room_active == ('bright', 900)    # the last HDR frames' target, not the display's 1100
        window.set_display_setup(room='dim')            # Room's own choice is no setting the target follows
        load(window, fake, files['Ep 10.mkv'])
        assert window.room_active == ('dim', 900)
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', {**PQ, 'max-luma': 950.0})
        assert window.room_active == ('dim', 950)
        monkeypatch.setattr(display_probe, 'display_info', lambda target=None: replace(HDR, sdr_white_nits=200.0))
        assert window.display.reprobe()                 # this file's own report stays through another reading
        assert window.room_active == ('dim', 950)
        load(window, fake, files['Ep 1.mkv'])           # a reading other than the report's: the display's peak
        assert window.room_active == ('dim', 1100)
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('dim', 1000)
        window.set_display_setup(sub_white=200)         # another setting of the HDR pages
        load(window, fake, files['Ep 2.mkv'])
        assert window.room_active == ('dim', 1100)
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        monkeypatch.setattr(window, 'render_api', lambda: 'other')
        load(window, fake, files['Ep 10.mkv'])          # another API than the report's
        assert window.room_active == ('dim', 1100)
    finally:
        window.close()


def test_while_the_next_file_is_opened_room_is_the_outgoing_videos(tmp_path, monkeypatch, media):
    """Until the next file's start-file the outgoing video plays with its picture: the row and the Processing line
    say the Room that runs, not the next video's."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)    # no header (a stream)
        window.open_path(files['Ep 2.mkv'])
        assert window.loading and not window.loaded
        assert window.display.room_kind() == 'hdr' and window.display.room_value() == 'Bright'
        assert window.display.room_line() == 'Room: Bright · dark and middle tones raised, up to the 1000 nits peak'
        window.open_path(files['Ep 10.mkv'])            # opened again before the first start-file
        assert window.display.room_kind() == 'hdr' and window.room_active == ('bright', 1000)
        window._event({'event': 'start-file'})          # the next video's picture: its kind is not known
        assert window.display.room_kind() is None and window.room_active is None
        assert window.display.room_value() == 'Bright · no HDR video yet' and window.display.room_line() == ''
        window.close_file()
        assert window.display.room_kind() is None
        load(window, fake, files['Ep 1.mkv'])           # opened with nothing open: none until it starts
        event(window, 'video-params', SDR_VIDEO)
        window.open_path(files['Ep 2.mkv'])
        assert window.display.room_kind() == 'sdr' and window.display.room_value() == 'Bright · HDR video only'
    finally:
        window.close()


def test_room_leaves_with_the_output_change_while_the_next_file_is_opened(tmp_path, monkeypatch, media):
    """The outgoing video plays on until start-file, and the output's options reach it."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: HDR10_HEADER)
        window.open_path(files['Ep 2.mkv'])
        assert window.room_active == ('bright', 1000)
        fake.clear()
        window.set_display_setup(mode='sdr')
        assert window.room_active is None and room_shaders(window) == []
        assert fake.together('glsl-shaders', 'target-colorspace-hint')
        window.set_display_setup(mode='auto')           # back at once in the outgoing video's picture
        assert window.room_active == ('bright', 1000)
        window._event({'event': 'start-file'})
        assert window.room_active == ('bright', 1000)
        window.open_path(files['Ep 10.mkv'])
        with monkeypatch.context() as held:
            held.setattr(window, '_closing', True)
            fake.clear()
            window.set_display_setup(mode='sdr')        # a window that is closing sets no picture
            assert not [call for call in fake.calls if 'glsl-shaders' in call]
            assert window.room_active == ('bright', 1000)
    finally:
        window.close()


def last_chain(fake):
    """The last shader list sent."""
    return [value for key, value in fake.sets() if key == 'glsl-shaders'][-1]


def test_while_the_next_file_is_opened_only_rooms_shader_changes(tmp_path, monkeypatch, media):
    """A change while a file is being opened (the room chosen, the outgoing frames' peak, the output) reaches the
    outgoing video's picture with Room's shader alone: the rest of the chain is the one sent, nothing of the incoming
    video's picture is built before its start-file, and the row and the Processing line say the Room that runs."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        window.set_picture({'dither': 'Error diffusion'})      # for every video: an output hook after Room's
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        sent = window._tier_applied[0]
        assert sent.stages[-2:] == ['room', 'dither']
        others = [path for path, stage in zip(sent, sent.stages) if stage != 'room']
        assert len(others) < len(sent)
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)    # the next one: no header
        window.open_path(files['Ep 2.mkv'])
        built = []
        monkeypatch.setattr(window, 'apply_picture', lambda *args: built.append(args))
        fake.clear()
        window.set_display_setup(room='dark')
        assert window.room_active is None and last_chain(fake) == others and room_shaders(window) == []
        assert window.display.room_line() == ''
        window.set_display_setup(room='dim')
        chain = last_chain(fake)
        assert window.room_active == ('dim', 1000)
        assert [Path(path).name for path in chain if path not in others] == room_shaders(window)
        assert [path for path in chain if path in others] == others
        assert window.display.room_value() == 'Dim'
        assert window.display.room_line() == 'Room: Dim · dark and middle tones raised, up to the 1000 nits peak'
        event(window, 'video-target-params', {**PQ, 'max-luma': 900.0})     # the outgoing frames on another peak
        assert window.room_active == ('dim', 900)
        assert room_shaders(window) == [room.shader_file('dim', 900, tmp_path).name]
        assert window.display.room_line() == 'Room: Dim · dark and middle tones raised, up to the 900 nits peak'
        fake.clear()
        window.set_display_setup(mode='sdr')
        assert window.room_active is None and last_chain(fake) == others
        assert fake.together('glsl-shaders', 'target-colorspace-hint')
        assert built == []
    finally:
        window.close()


def test_a_file_closed_while_the_next_is_opened_leaves_nothing_running(tmp_path, monkeypatch, media):
    """Closing ends the opening: no video plays, so Room's row and line say nothing runs, and the next file
    opened is a new opening."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        window.open_path(files['Ep 2.mkv'])
        assert window.display.leaving() and window.display.room_kind() == 'hdr'
        window.close_file()
        assert not window.display.leaving() and window.display.room_kind() is None
        assert window.display.room_value() == 'Bright · no HDR video yet' and window.display.room_line() == ''
    finally:
        window.close()


def test_an_sdr_videos_first_target_before_its_video_params_is_not_kept_for_the_next_hdr_video(
        tmp_path, monkeypatch, media):
    """mpv does not order its property changes: an SDR video's first target (its 10000 nits on a PQ output) may
    come before its video-params. Nothing reported before a video's frames are decoded is kept, so the next HDR
    video on the same output starts with the last HDR video's target."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: SDR_HEADER)
        window.open_path(files['Ep 2.mkv'])
        load(window, fake, files['Ep 2.mkv'], open=False)
        event(window, 'video-target-params', SDR_ON_PQ)     # the SDR file's first frame's target ...
        event(window, 'video-params', SDR_VIDEO)            # ... then its video-params
        assert window.room_active is None
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: HDR10_HEADER)
        window.open_path(files['Ep 10.mkv'])
        load(window, fake, files['Ep 10.mkv'], open=False)
        assert window.room_active == ('bright', 1000)
    finally:
        window.close()


IDLE = {'gamma': 'gamma2.2', 'primaries': 'bt.709', 'colorlevels': 'full', 'max-luma': 203.0}  # a new mpv's idle frame


def test_a_new_renderers_idle_target_is_not_kept_for_the_resumed_video(tmp_path, monkeypatch, media):
    """A renderer started again (a reset, a crash) shows an idle frame before the resumed file opens: its SDR
    target is no HDR video's, and the resumed video starts with the last HDR video's target."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: HDR10_HEADER)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        window.loading, window.loaded = True, False         # as a restart that resumes the file leaves them
        window._init_video()
        event(window, 'video-params', {})
        event(window, 'video-target-params', IDLE)
        window.open_path(files['Ep 1.mkv'])
        assert window.display.room_kind() == 'hdr'          # its header's kind, its frames not decoded
        event(window, 'video-target-params', IDLE)          # the idle frame's target, late
        load(window, fake, files['Ep 1.mkv'], open=False)
        assert window.room_active == ('bright', 1000)
    finally:
        window.close()


class Warmup:
    """A stand-in for the shader warm-up: _gpu_context_changed sends the stored target again where one runs."""
    target = None

    def ready(self, job):
        return False

    def retarget_renderer(self, api):
        self.api = api

    def drop_ahead(self):
        pass

    def stop(self):
        pass


def test_the_target_sent_again_for_a_new_renderer_is_no_report(tmp_path, monkeypatch, media):
    """When a renderer starts, the stored target is sent again for the warm-up's programs: it was the old
    process's, maybe on another API, so Room's record is not told, and a video resumed on another API has the
    display's peak until its own report."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(window, 'rca_warmup', Warmup())
        window._gpu_context_changed('winvk')
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: HDR10_HEADER)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', {**PQ, 'max-luma': 800.0})
        assert window.room_active == ('bright', 800) and window.render_api() == window.rca_warmup.api == 'vulkan'
        report = window.display.room_report
        window.rca_warmup.target = None
        window._gpu_context_changed('d3d11')                # the new renderer on Direct3D 11
        assert window.display.room_report == report
        assert window.rca_warmup.api == 'd3d11'
        assert window.rca_warmup.target is not None         # control: the target was sent again
        load(window, fake, files['Ep 1.mkv'])
        assert window.room_active == ('bright', 1100)
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
    finally:
        window.close()


def test_opened_again_before_its_start_file_the_outgoing_videos_frames_are_still_followed(
        tmp_path, monkeypatch, media):
    """A file opened again before the first one's start-file: the picture is still the outgoing video's, and
    Room follows its frames' target."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)    # the next ones: no header
        window.open_path(files['Ep 2.mkv'])
        event(window, 'video-target-params', {**PQ, 'max-luma': 950.0})
        assert window.room_active == ('bright', 950)                    # control: the first opening follows
        window.open_path(files['Ep 10.mkv'])
        event(window, 'video-target-params', {**PQ, 'max-luma': 900.0})
        assert window.room_active == ('bright', 900)
        assert window.display.room_line() == 'Room: Bright · dark and middle tones raised, up to the 900 nits peak'
    finally:
        window.close()


def test_a_room_shader_that_fails_while_the_next_file_is_opened_leaves_the_rest_of_the_picture(
        tmp_path, monkeypatch, media):
    """Room's shader in the outgoing video's picture fails while the next file is being opened: it leaves the
    chain sent alone, and nothing of the next video's picture is built before its start-file."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        sent = window._tier_applied[0]
        others = [path for path, stage in zip(sent, sent.stages) if stage != 'room']
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)
        window.open_path(files['Ep 2.mkv'])
        window.set_display_setup(room='dim')
        assert window.room_active == ('dim', 1000)
        path = next(path for path, kind in window._chain_kinds.items() if kind == 'room')
        built = []
        monkeypatch.setattr(window, 'apply_picture', lambda *args: built.append(args))
        fake.clear()
        window._disabled_reply([path], 'Failed executing hook, disabling')
        assert window.room_failed == 'failed on this GPU' and window.room_active is None
        assert last_chain(fake) == others and room_shaders(window) == [] and built == []
        assert window.display.room_value() == 'Dim · failed on this GPU'
        window._event({'event': 'start-file'})
        assert built                                    # control: the next video's picture at its start-file
    finally:
        window.close()


@pytest.mark.parametrize('paused', [True, False])
def test_an_hdr_videos_target_that_came_before_its_video_params_is_followed(tmp_path, monkeypatch, media, paused):
    """mpv does not order its reports: an HDR video's first target may reach the player before its video-params,
    when no HDR frame is decoded, and is not kept. Playing, the next frame's report follows; paused, none does,
    so the target is read once as the frames turn HDR."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)    # the next: no header (a stream)
        window.open_path(files['Ep 2.mkv'])
        load(window, fake, files['Ep 2.mkv'], open=False)
        event(window, 'pause', paused)
        event(window, 'video-target-params', {**PQ, 'max-luma': 750.0})     # its first frame's target ...
        assert window.room_active is None                                   # (no HDR video known yet)
        reads = len(fake.queries('video-target-params'))
        event(window, 'video-params', PQ_VIDEO)                             # ... then its video-params
        assert window.room_active == ('bright', 1000)                       # the last HDR video's target
        assert len(fake.queries('video-target-params')) == reads + paused
        if paused:
            fake.reply(window, 'video-target-params', {**PQ, 'max-luma': 750.0})    # mpv's target now
        else:
            event(window, 'video-target-params', {**PQ, 'max-luma': 750.0})         # the next frame's
        assert window.room_active == ('bright', 750)
        event(window, 'video-params', PQ_VIDEO)                             # already HDR: nothing read again
        assert len(fake.queries('video-target-params')) == reads + paused
    finally:
        window.close()


def test_paused_frames_a_base_layer_turns_hdr_have_their_target_read(tmp_path, monkeypatch, media):
    """A Dolby Vision base layer's transfer turns the frames HDR with no new video-params: paused, the target is
    read as at video-params where Room keeps none of this file's; frames that stay SDR read nothing."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(window.display, 'source', lambda: (
            'hdr' if window.video_out_gamma in ('pq', 'hlg') else 'sdr') if window.loaded else None)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-out-params/gamma', 'bt.1886')          # its base layer: SDR frames
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', SDR_ON_PQ)             # an SDR frame's target: not kept
        event(window, 'pause', True)
        reads = len(fake.queries('video-target-params'))
        event(window, 'video-out-params/gamma', 'bt.1886')          # SDR frames: nothing read
        assert window.room_active is None and len(fake.queries('video-target-params')) == reads
        event(window, 'video-out-params/gamma', 'pq')               # HDR frames
        assert window.room_active == ('bright', 1100) and len(fake.queries('video-target-params')) == reads + 1
        fake.reply(window, 'video-target-params', {**PQ, 'max-luma': 750.0})
        assert window.room_active == ('bright', 750)
        event(window, 'video-out-params/gamma', 'hlg')              # HDR already: nothing read again
        assert len(fake.queries('video-target-params')) == reads + 1
    finally:
        window.close()


def test_a_target_read_for_the_last_file_is_not_taken_for_the_next(tmp_path, monkeypatch, media):
    """The read's answer comes after the next file has started: it was the last file's frame's, and is not kept;
    the next file's own read is."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)    # no header: streams
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'pause', True)
        event(window, 'video-params', PQ_VIDEO)
        first, = fake.queries('video-target-params')
        window.open_path(files['Ep 2.mkv'])
        load(window, fake, files['Ep 2.mkv'], open=False)
        event(window, 'pause', True)                                # opened paused too
        event(window, 'video-params', PQ_VIDEO)
        second, = [request for request in fake.queries('video-target-params') if request != first]
        assert window.room_active == ('bright', 1100)               # the display's peak: no report yet
        window._event({'request_id': first, 'error': 'success', 'data': {**PQ, 'max-luma': 600.0}})
        assert window.room_active == ('bright', 1100)
        window._event({'request_id': second, 'error': 'success', 'data': {**PQ, 'max-luma': 700.0}})
        assert window.room_active == ('bright', 700)
    finally:
        window.close()


def test_paused_the_target_read_at_an_output_switchs_end_is_a_report(tmp_path, monkeypatch, media):
    """Paused, mpv draws again for a new output but reports nothing: the target read once at the switch's end is
    mpv's for this frame, and Room is made for it."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        event(window, 'pause', True)
        window.target_settled()
        fake.reply(window, 'video-target-params', {**PQ, 'max-luma': 750.0})
        assert window.room_active == ('bright', 750)
    finally:
        window.close()


def test_the_swap_changes_rooms_stage_alone_and_the_chain_sent_is_known(tmp_path, monkeypatch, media):
    """While the next file is being opened Room's stage alone changes, found by its stage and not its file's name
    (a shader of yours named like Room's stays), and what the player keeps of the chain sent follows it: each
    file's kind, the hooks counted anew, the files marked as used for the shader folder's bound."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        yours = tmp_path / 'room-tint.glsl'
        yours.write_text('//!HOOK OUTPUT\n//!BIND HOOKED\nvec4 hook() { return HOOKED_texOff(0); }\n',
                         encoding='utf-8')
        original = window.your_shaders.with_shaders
        monkeypatch.setattr(window.your_shaders, 'with_shaders',
                            lambda props, bypass: with_stage(original(props, bypass), 'custom', str(yours)))
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        before = last_chain(fake)
        assert str(yours) in before and window.room_active == ('bright', 1000)
        hooks, generation = dict(window._hook_paths), window._hook_generation
        assert hooks
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)
        window.open_path(files['Ep 2.mkv'])
        marked = []
        monkeypatch.setattr(shader_write, 'mark_used', marked.append)
        fake.clear()
        window.set_display_setup(room='dim')
        after = last_chain(fake)
        old, = before.paths_of('room')
        new, = after.paths_of('room')
        assert after.stages == before.stages and list(after) == [new if path == old else path for path in before]
        assert window._culprit_of_path(old) is None and window._culprit_of_path(new) == 'room'
        assert window._hook_chain == tuple(after) and window._hook_generation == generation + 1
        assert window._hook_paths == hooks
        assert marked == list(after)
        assert [key for key, _ in fake.sets()] == ['glsl-shaders']
    finally:
        window.close()


def test_a_file_resumed_after_a_restart_gets_no_picture_from_room_before_its_start_file(
        tmp_path, monkeypatch, media):
    """A renderer started again resumes the file: it is loading, and a change of Room meanwhile sets no picture
    (start-file sets it)."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: HDR10_HEADER)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        window.loading, window.loaded = True, False         # as a restart that resumes the file leaves them
        built = []
        monkeypatch.setattr(window, 'apply_picture', lambda *args: built.append(args))
        window.set_display_setup(room='dim')
        assert built == []
        window._event({'event': 'start-file'})
        assert built                                        # control: start-file sets the picture
    finally:
        window.close()


def test_a_renderer_started_again_while_the_next_file_is_opened_keeps_no_idle_target(tmp_path, monkeypatch, media):
    """mpv stops while the next file is being opened, before its start-file, and the player starts it again: the
    new renderer shows none of the outgoing video's frames, so its idle frame's target is no HDR video's, and the
    resumed video starts with the last HDR video's target."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: HDR10_HEADER)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        window.open_path(files['Ep 2.mkv'])                 # the outgoing video plays on
        assert window.display.leaving()
        source = str(files['Ep 2.mkv'].resolve())
        window._resume = {'source': source, 'position': 0.0, 'paused': False}
        window.loading, window.loaded = True, False         # as a restart that resumes the file leaves them
        window._init_video()
        built = []
        apply_picture = window.apply_picture
        monkeypatch.setattr(window, 'apply_picture', lambda *a: (built.append(window.display.room_kind()),
                                                                 apply_picture(*a))[1])
        fake.clear()
        window._ready()                                     # the new mpv: the file is opened again
        assert built[:1] == ['hdr'] and window.room_active == ('bright', 1000)    # its picture: the file opened
        sent = [a[1] if a[0] == 'set_property' else a[0] for a in fake.calls]
        assert 'glsl-shaders' in sent[:sent.index('loadfile')]                    # sent before the file's loadfile
        assert loadfile(fake)[1] == source
        event(window, 'video-target-params', IDLE)          # its idle frame
        assert window.display.room_report[0] == PQ
        load(window, fake, files['Ep 2.mkv'], open=False)
        assert window.room_active == ('bright', 1000)
    finally:
        window.close()


def test_a_renderer_started_again_while_an_sdr_file_is_opened_builds_no_room(tmp_path, monkeypatch, media):
    """An HDR video plays and an SDR file is being opened when mpv stops and the player starts it again: the new
    renderer shows none of the outgoing video, so its first picture, sent before the file's loadfile, is the SDR
    file's, without Room, and the Processing line says nothing of Room."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        assert window.room_active == ('bright', 1000)
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: SDR_HEADER)
        window.open_path(files['Ep 2.mkv'])                 # the outgoing HDR video plays on
        assert window.display.leaving() and window.room_active == ('bright', 1000)
        source = str(files['Ep 2.mkv'].resolve())
        window._resume = {'source': source, 'position': 0.0, 'paused': False}
        window.loading, window.loaded = True, False         # as a restart that resumes the file leaves them
        window._init_video()
        built = []
        apply_picture = window.apply_picture
        monkeypatch.setattr(window, 'apply_picture', lambda *a: (built.append(window.display.room_kind()),
                                                                 apply_picture(*a))[1])
        fake.clear()
        window._ready()
        assert built[:1] == ['sdr'] and window.room_active is None and window.display.room_line() == ''
        sent = [a[1] if a[0] == 'set_property' else a[0] for a in fake.calls]
        assert 'glsl-shaders' in sent[:sent.index('loadfile')]
        assert loadfile(fake)[1] == source
    finally:
        window.close()


def hdr_after_sdr_stream(window, fake, files, paused):
    """Ep 1 (HDR, its target reported), then Ep 2 opened with no header (a stream), loaded, `paused`; its first
    frame's target (750) reaches the player before its video-params and is not kept."""
    load(window, fake, files['Ep 1.mkv'])
    event(window, 'video-params', PQ_VIDEO)
    event(window, 'video-target-params', PQ)
    window.open_path(files['Ep 2.mkv'])
    load(window, fake, files['Ep 2.mkv'], open=False)
    event(window, 'pause', paused)
    event(window, 'video-target-params', {**PQ, 'max-luma': 750.0})
    assert window.room_active is None


def test_paused_at_once_after_the_frames_turn_hdr_the_target_is_read(tmp_path, monkeypatch, media):
    """The frames turn HDR while the player still sees the video playing (no read), and the pause comes next: the
    target is read then, as Room keeps none of this file's; once one is kept, a pause reads nothing."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)
        hdr_after_sdr_stream(window, fake, files, paused=False)
        reads = len(fake.queries('video-target-params'))
        event(window, 'video-params', PQ_VIDEO)
        assert window.room_active == ('bright', 1000) and len(fake.queries('video-target-params')) == reads
        event(window, 'pause', True)
        assert len(fake.queries('video-target-params')) == reads + 1
        fake.reply(window, 'video-target-params', {**PQ, 'max-luma': 750.0})
        assert window.room_active == ('bright', 750)
        event(window, 'pause', False)
        event(window, 'pause', True)                        # this file's target is kept: nothing read
        assert len(fake.queries('video-target-params')) == reads + 1
    finally:
        window.close()


def test_paused_the_dolby_vision_setting_that_turns_the_frames_hdr_reads_the_target(tmp_path, monkeypatch, media):
    """Paused, "Apply Dolby Vision metadata" turned on for an SDR base layer turns the frames HDR with no event
    of mpv's: the target is read as at video-params; turned off, and on again with this file's target kept,
    nothing is read."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        window.set_display_setup(dolby_vision=False)
        monkeypatch.setattr(window.display, 'source',
                            lambda: ('hdr' if window.display.setup.dolby_vision else 'sdr') if window.loaded else None)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'pause', True)
        reads = len(fake.queries('video-target-params'))
        window.set_display_setup(dolby_vision=True)
        assert len(fake.queries('video-target-params')) == reads + 1
        fake.reply(window, 'video-target-params', {**PQ, 'max-luma': 750.0})
        assert window.room_active == ('bright', 750)
        window.set_display_setup(dolby_vision=False)
        assert window.room_active is None
        window.set_display_setup(dolby_vision=True)
        assert window.room_active == ('bright', 750) and len(fake.queries('video-target-params')) == reads + 1
    finally:
        window.close()


def test_the_reads_answer_is_a_report_and_an_empty_one_is_none(tmp_path, monkeypatch, media):
    """The read's answer goes the way of every report (the output's target the player keeps, Room's), and an
    empty answer (mpv had none, or a renderer that stopped) changes nothing."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)
        hdr_after_sdr_stream(window, fake, files, paused=True)
        event(window, 'video-params', PQ_VIDEO)
        first, = [r for r in fake.queries('video-target-params')][-1:]
        window._event({'request_id': first, 'error': 'success', 'data': None})
        assert window.room_active == ('bright', 1000) and window.display.room_report[0] == PQ
        assert window.target_params == {**PQ, 'max-luma': 750.0}
        asked = len(fake.queries('video-target-params'))
        event(window, 'video-params', {**PQ_VIDEO, 'max-cll': 900})    # frames HDR already: nothing read
        assert len(fake.queries('video-target-params')) == asked
        event(window, 'pause', False)
        event(window, 'pause', True)                        # read again: still none of this file's
        assert len(fake.queries('video-target-params')) == asked + 1
        second = fake.queries('video-target-params')[-1]
        answer = {**PQ, 'max-luma': 700.0, 'min-luma': 0.005}
        window._event({'request_id': second, 'error': 'success', 'data': answer})
        assert window.target_params == answer and window.room_active == ('bright', 700)
    finally:
        window.close()


def test_paused_a_setting_changed_reads_where_none_of_the_files_targets_is_kept(tmp_path, monkeypatch, media):
    """Paused with HDR frames and no target of this file's kept (the read's answer was empty), any HDR setting
    changed reads it again; once one is kept, a setting changed reads nothing, also one that changes what
    mpv's target follows (a report of this file's stays this file's)."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)
        hdr_after_sdr_stream(window, fake, files, paused=True)
        event(window, 'video-params', PQ_VIDEO)
        fake.reply(window, 'video-target-params', None)
        asked = len(fake.queries('video-target-params'))
        window.set_display_setup(room='dim')
        assert len(fake.queries('video-target-params')) == asked + 1
        fake.reply(window, 'video-target-params', {**PQ, 'max-luma': 750.0})
        assert window.room_active == ('dim', 750)
        window.set_display_setup(dv_trims=False)
        window.set_display_setup(room='bright')
        assert len(fake.queries('video-target-params')) == asked + 1
    finally:
        window.close()


def test_paused_under_compare_the_target_is_read(tmp_path, monkeypatch, media):
    """Compare shows the picture without Room; the pause reads mpv's target all the same, and Room takes it
    once Compare is off."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)
        hdr_after_sdr_stream(window, fake, files, paused=False)
        event(window, 'video-params', PQ_VIDEO)
        window.compare.click()
        asked = len(fake.queries('video-target-params'))
        event(window, 'pause', True)
        assert len(fake.queries('video-target-params')) == asked + 1
        fake.reply(window, 'video-target-params', {**PQ, 'max-luma': 750.0})
        assert window.room_active is None
        window.compare.click()
        assert window.room_active == ('bright', 750)
    finally:
        window.close()


def test_a_read_answered_after_another_file_is_opened_is_the_outgoing_videos(tmp_path, monkeypatch, media):
    """The answer comes while the next file is being opened, before its start-file: it is mpv's target for the
    frames still shown, the outgoing HDR video's, and Room follows it."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)
        hdr_after_sdr_stream(window, fake, files, paused=True)
        event(window, 'video-params', PQ_VIDEO)
        request = fake.queries('video-target-params')[-1]
        window.open_path(files['Ep 10.mkv'])
        window._event({'request_id': request, 'error': 'success', 'data': {**PQ, 'max-luma': 750.0}})
        assert window.room_active == ('bright', 750)
    finally:
        window.close()


def test_the_frames_turning_hdr_are_the_decoded_ones_not_the_headers(tmp_path, monkeypatch, media):
    """Paused, a file whose header says HDR: Room runs from the header before a frame is decoded, and the target
    that came before the first decoded frame was not kept; the first HDR video-params still reads it."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: HDR10_HEADER)
        window.open_path(files['Ep 2.mkv'])
        load(window, fake, files['Ep 2.mkv'], open=False)
        event(window, 'pause', True)
        event(window, 'video-target-params', {**PQ, 'max-luma': 750.0})
        assert window.display.room_kind() == 'hdr' and window.room_active == ('bright', 1000)
        reads = len(fake.queries('video-target-params'))
        event(window, 'video-params', PQ_VIDEO)
        assert len(fake.queries('video-target-params')) == reads + 1
        fake.reply(window, 'video-target-params', {**PQ, 'max-luma': 750.0})
        assert window.room_active == ('bright', 750)
    finally:
        window.close()


def test_the_target_is_read_while_room_is_dark_for_a_room_chosen_later(tmp_path, monkeypatch, media):
    """Room is Dark (off) while the frames turn HDR paused: the target is still read, and Room chosen later is
    made for it."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'dark'})
    try:
        monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        window.open_path(files['Ep 2.mkv'])
        load(window, fake, files['Ep 2.mkv'], open=False)
        event(window, 'pause', True)
        event(window, 'video-target-params', {**PQ, 'max-luma': 750.0})
        reads = len(fake.queries('video-target-params'))
        event(window, 'video-params', PQ_VIDEO)
        assert window.room_active is None and len(fake.queries('video-target-params')) == reads + 1
        fake.reply(window, 'video-target-params', {**PQ, 'max-luma': 750.0})
        window.set_display_setup(room='bright')
        assert window.room_active == ('bright', 750)
    finally:
        window.close()


@pytest.mark.parametrize('opening, culprit', [(False, 'room'), (True, 'other'), (False, 'other')])
def test_a_failure_sets_the_picture_again_but_rooms_own_while_the_next_file_is_opened(
        tmp_path, monkeypatch, media, opening, culprit):
    """A failing shader sets the picture again: while a video plays Room's too, and while the next file is being
    opened any other's (Room's alone then leaves the chain sent by itself: the test above)."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/room': 'bright'})
    try:
        yours = tmp_path / 'tint.glsl'
        yours.write_text('//!HOOK OUTPUT\n//!BIND HOOKED\nvec4 hook() { return HOOKED_texOff(0); }\n',
                         encoding='utf-8')
        original = window.your_shaders.with_shaders
        monkeypatch.setattr(window.your_shaders, 'with_shaders',
                            lambda props, bypass: with_stage(original(props, bypass), 'custom', str(yours)))
        load(window, fake, files['Ep 1.mkv'])
        event(window, 'video-params', PQ_VIDEO)
        event(window, 'video-target-params', PQ)
        if opening:
            monkeypatch.setattr(window, '_colour_within', lambda probe, wait: None)
            window.open_path(files['Ep 2.mkv'])
        path = next(path for path, kind in window._chain_kinds.items() if (kind == 'room') == (culprit == 'room'))
        kind = window._culprit_of_path(path)
        assert (kind == 'room') == (culprit == 'room') and kind is not None
        built = []
        monkeypatch.setattr(window, 'apply_picture', lambda *args: built.append(args))
        window._disabled_reply([path], 'Failed executing hook, disabling')
        assert built == [()]
    finally:
        window.close()
