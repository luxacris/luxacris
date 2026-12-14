# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Denoise (luxacris/denoise.py) and its Noise reduction setting.

These tests pin the generator, the formats it runs on and the player wiring: off is
no shader at all, a video it cannot run on is off with its reason, nothing is substituted.
"""
import re

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication


from luxacris import denoise as D
from luxacris.browser_protocol import validate_picture
from luxacris.shader_write import passes, read_header
from luxacris.config import (DEFAULT_DENOISE_TEMPORAL, DEFAULT_DENOISER, DENOISERS, denoise_mode, picture_properties,
                          with_denoiser, with_restorer)
from luxacris.shader_write import SPDX_TAG
from luxacris.player_stages import DENOISE_NO_TEMPORAL
from shader_words import GLSL_WORDS, MPV_WORDS, code_names

FHD = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
UHD10 = {'w': 3840, 'h': 2160, 'pixelformat': 'd3d11', 'hw-pixelformat': 'p010', 'gamma': 'pq'}
EL_FEL = 'Dolby Vision enhancement layer (FEL)'


def test_formats_it_runs_on_and_why_not():
    assert D.video_format(FHD) == D.VideoFormat(1920, 1080, 8, (2, 2))
    assert D.video_format(UHD10) == D.VideoFormat(3840, 2160, 10, (2, 2))
    assert D.video_format({**FHD, 'pixelformat': 'yuv422p10'}).sub == (2, 1)
    assert D.video_format(None).reason == 'no video'
    assert D.video_format({**FHD, 'pixelformat': 'yuv444p'}).reason == 'pixel format yuv444p not supported'
    assert D.video_format({**FHD, 'pixelformat': 'rgb24'}).reason == 'pixel format rgb24 not supported'
    # FEL composed: the form after the layer, named by the chroma siting; an untagged
    # siting is left, as mpv renders it; a siting or layout it is not made for stays off with the layer's reason
    assert D.video_format(UHD10, 'composed') == D.VideoFormat(3840, 2160, 10, (2, 2), after='left')
    assert D.video_format({**UHD10, 'chroma-location': 'uhd'}, 'composed').after == 'top-left'
    assert D.video_format({**UHD10, 'chroma-location': 'mpeg1/jpeg'}, 'composed').after == 'centre'
    assert D.video_format({**UHD10, 'chroma-location': 'top'}, 'composed').reason == EL_FEL
    assert D.video_format({**UHD10, 'hw-pixelformat': 'p210'}, 'composed').reason == EL_FEL
    assert D.video_format({'w': 3840, 'h': 2160}, 'composed').reason == 'waiting for the first frame'
    assert D.video_format(UHD10, 'unknown').reason == 'Dolby Vision profile 7 (enhancement layer not identified)'
    for layer in (None, 'mel', 'off', 'base'):        # no residual added after Denoise
        assert D.video_format(UHD10, layer).supported and not D.video_format(UHD10, layer).after, layer
    assert D.video_format(FHD).describe() == '1920×1080 8-bit 4:2:0'


def test_strengths_and_the_default():
    # Two levels named by what they do, each with Temporal off or on (Light and Medium are one
    # level, at Medium's strength; docs/plugins/denoise.md).
    assert D.STRENGTHS == ('medium', 'medium-temporal', 'strong', 'strong-temporal')
    assert D.DEFAULT == 'medium' and DENOISERS[DEFAULT_DENOISER] == D.DEFAULT and not DEFAULT_DENOISE_TEMPORAL
    assert DENOISERS == {'Denoise · keeps grain': 'medium', 'Denoise · removes grain': 'strong'}
    assert [denoise_mode(label, temporal) for label in DENOISERS for temporal in (False, True)] == list(D.STRENGTHS)
    assert set(D.PRESETS) == set(D.STRENGTHS)
    # The pinned settings of both temporal presets.
    extra = []
    for strength in DENOISERS.values():
        temporal = D.PRESETS[f'{strength}-temporal']
        assert {k: v for k, v in temporal.items() if k in D.PRESETS[strength]} == D.PRESETS[strength]
        extra.append({k: v for k, v in temporal.items() if k not in D.PRESETS[strength]})
    assert extra[0] == extra[1] and set(extra[0]) == {'p6', 'p7', 'p8', 'p10', 'p11'}
    with pytest.raises(KeyError):      # Light is no longer a strength
        D.generate(64, 64, 8, strength='light')


@pytest.mark.parametrize('small,large,expected', [
    (False, False, '470662032fa2f560b67238b3ff4de26199b2cf16bb39f46da83f3f85eddffcd4'),
    (True, False, '4925dc4f8a2061a59318bb7edd1120c2c16f8740dd294d173f33ebba09ab7720'),
    (False, True, '65216d0017d858d4770ba9e29411b2e685f01138a0d1920c23d5db7ba5dcb261')])
def test_the_programs_for_each_renderer_are_pinned(small, large, expected):
    import hashlib
    digest = hashlib.sha256()
    for mode in D.STRENGTHS:
        for after in ('', 'top-left', 'left', 'centre'):
            if after and mode.endswith('-temporal'):
                continue
            args = dict(strength=mode, after=after)
            text = D.generate(641, 359, 10, **args, small=small, large=large)
            if not (small or large):
                assert text == D.generate(641, 359, 10, **args)
            digest.update(text.encode())
    assert digest.hexdigest() == expected


def test_incompatible_program_sizes_are_rejected(tmp_path):
    with pytest.raises(ValueError):
        D.generate(640, 360, small=True, large=True)
    for make in (D.shader_path, D.shader_file):
        with pytest.raises(ValueError):
            make(D.video_format(FHD), 'medium', tmp_path, small=True, large=True)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('w,h,sub,expected', [
    (3839, 1599, (2, 2), True), (3838, 1599, (2, 2), False),
    (3839, 1598, (2, 2), False), (3839, 800, (2, 1), True),
    (3839, 799, (2, 1), False), (3200, 1920, (2, 2), True)])
def test_vulkan_profile_uses_the_visible_chroma_area(w, h, sub, expected):
    fmt = D.VideoFormat(w, h, 10, sub)
    assert D.wide_chroma(fmt) is expected
    args = w, h, 10, sub
    assert (D.generate(*args, vulkan=True) != D.generate(*args)) is expected


def test_vulkan_profile_exclusions():
    fmt = D.video_format(UHD10, 'composed')
    assert fmt.supported and not D.wide_chroma(fmt)
    assert not D.wide_chroma(D.VideoFormat(3840, 2160, reason='unsupported'))
    for opts in (dict(after=fmt.after), dict(small=True), dict(chroma=False)):
        assert D.generate(3840, 2160, 10, vulkan=True, **opts) == D.generate(3840, 2160, 10, **opts)
    with pytest.raises(ValueError):
        D.generate(3840, 2160, 10, small=True, large=True, vulkan=True)


@pytest.mark.parametrize('strength,expected', [
    ('medium', '71c2555b32844e1c8dd995451cd32a27aea9db42a261295150ff86c1c81f4dff'),
    ('strong', 'e23bfe7839945ef0364235a8a6862837310e54a6cd9a243fc452c22d6d3dc18a'),
    ('medium-temporal', 'b0647523e9dfb9a3a0fbc8fd23afe581aed878ac996f8bc2d49f850891f571da'),
    ('strong-temporal', '81bf2104835e540dc8aabca65aa4834427ade8d625e5bab39b2e45a40119c043')])
def test_the_vulkan_profile_program_and_its_file(strength, expected, tmp_path):
    import hashlib
    fmt = D.video_format(UHD10)
    large = not strength.endswith('-temporal')
    opts = dict(large=large, vulkan=True)
    src = D.generate(fmt.width, fmt.height, fmt.bits, fmt.sub, strength, **opts)
    assert hashlib.sha256(src.encode()).hexdigest() == expected
    path = D.shader_path(fmt, strength, tmp_path, **opts)
    assert path.name.endswith(f'-{expected[:12]}.glsl') and not path.exists()
    assert D.shader_file(fmt, strength, tmp_path, **opts) == path
    assert path.read_text(encoding='utf-8') == src


def test_the_smaller_programs_fit_the_minimum_vulkan_limit():
    from math import prod
    widths = {'int': 4, 'uint': 4, 'float': 4, 'vec2': 8, 'vec4': 16}
    sizes = []
    for mode in D.STRENGTHS:
        for after in (('',) if mode.endswith('-temporal') else ('', 'left')):
            shader = D.generate(1279, 719, 10, strength=mode, after=after, small=True)
            for hook in shader.split('//!HOOK ')[1:]:
                size = 0
                for line in hook.splitlines():
                    if line.startswith('shared '):
                        kind, names = line[7:-1].split(' ', 1)
                        for name in names.split(', '):
                            assert re.fullmatch(r'\w+(?:\[\d+\])*', name)
                            size += widths[kind] * prod(map(int, re.findall(r'\[(\d+)\]', name)))
                sizes.append(size)
    assert 0 < max(sizes) <= 16384


def test_the_levels_passes_are_pinned():
    # The passes of both levels, pinned: the one that keeps grain (golden frames denoise), the one that
    # removes grain (denoise-strong), each with Temporal (denoise-medium-temporal, denoise-strong-temporal). A deliberate change updates these and the golden
    # references. The digests are of the passes (shader_write.passes).
    import hashlib
    pinned = {'medium': '12954fea827e24c1', 'strong': '030a700188780c64',
              'medium-temporal': 'd9425ea1b25cccde', 'strong-temporal': 'cee6a4a113359412'}
    assert {s: hashlib.sha256(passes(D.generate(640, 360, 8, strength=s)).encode()).hexdigest()[:16]
            for s in pinned} == pinned
    texts = {s: D.generate(1920, 1080, 10, strength=s) for s in D.STRENGTHS}
    assert len(set(texts.values())) == len(D.STRENGTHS)


def check_planes(text, sub):
    from luxacris import user_shaders
    shader = user_shaders.parse(text)
    assert {p.hooks for p in shader.passes} == {('LUMA',), ('CHROMA',)}
    names = [p.desc for p in shader.passes]
    assert len(set(names)) == len(names)
    for p in shader.passes:
        assert p.desc.startswith(D.PASS_PREFIX + ' ')
        w, h = (1920, 1080) if p.hooks == ('LUMA',) else (1920 // sub[0], 1080 // sub[1])
        for dw, dh in ((0, 0), (0, 63), (63, 0), (63, 63), (-1, 0), (0, -1), (64, 0), (0, 64)):
            sizes = {'HOOKED': (w + dw, h + dh)}
            assert user_shaders.evaluate_rpn(p.when, sizes) == (0 <= dw < 64 and 0 <= dh < 64), (p.desc, sizes)


@pytest.mark.parametrize('bits,sub', [(8, (2, 2)), (10, (2, 2)), (10, (2, 1))])
def test_generated_shader_hooks_both_planes_of_exactly_this_video(bits, sub):
    text = D.generate(1920, 1080, bits, sub)
    lines = text.splitlines()
    # The new-plugin rule: a neutral title, the licence and the interface header, no other comment.
    assert lines[:2] == ['// Lux Acris Denoise',
                         f'// {SPDX_TAG} GPL-3.0-only']
    assert read_header(text)['Plugin-Version'] == str(D.VERSION) == '4'       # the hook-interface header
    assert not [ln for ln in passes(text).splitlines() if '//' in ln and not ln.startswith('//!')]
    assert not re.search(r'/\*', text)
    check_planes(text, sub)


@pytest.mark.parametrize('strength', ['medium-temporal', 'strong-temporal'])
def test_the_temporal_strength_has_its_own_passes(strength):
    # Temporal: its own passes, with the same header rule.
    text = D.generate(1920, 1080, 10, strength=strength)
    lines = text.splitlines()
    assert lines[:2] == ['// Lux Acris Denoise',
                         f'// {SPDX_TAG} GPL-3.0-only']
    assert read_header(text)['Plugin-Version'] == str(D.VERSION)       # the hook-interface header
    assert not [ln for ln in passes(text).splitlines() if '//' in ln and not ln.startswith('//!')]
    check_planes(text, (2, 2))
    # It uses the next frame (the player's mpv build)
    assert re.findall(r'^//!BIND (NEXT_\w+)$', text, re.M) == ['NEXT_LUMA', 'NEXT_CHROMA']


def test_the_film_depth_and_level_select_different_programs():
    assert D.generate(64, 64, 8) != D.generate(64, 64, 10)
    assert D.generate(64, 64, 8, strength='medium') != D.generate(64, 64, 8, strength='strong')


@pytest.mark.parametrize('small', [False, True])
def test_shader_file_is_written_once_and_named_by_content(tmp_path, small):
    fmt = D.video_format(FHD)
    path = D.shader_file(fmt, 'medium', tmp_path, small=small)
    assert path.name.startswith('denoise-1920x1080-8bit-22-medium-') and path.read_text().startswith('// Lux Acris')
    stamp = path.stat().st_mtime_ns
    assert D.shader_file(fmt, 'medium', tmp_path, small=small) == path and path.stat().st_mtime_ns == stamp
    assert D.shader_file(fmt, 'strong', tmp_path, small=small) != path
    # One file per level and Temporal
    names = {D.shader_file(fmt, s, tmp_path, small=small).name for s in D.STRENGTHS}
    assert len(names) == 4 and {n.split('-22-')[1].rsplit('-', 1)[0] for n in names} == set(D.STRENGTHS)
    with pytest.raises(ValueError):
        D.shader_file(D.video_format(None), 'medium', tmp_path)


def test_denoise_runs_first_on_the_decoded_planes():
    props = with_restorer(with_denoiser(picture_properties(), 'dn.glsl'), 'rca.glsl')
    assert props['glsl-shaders'] == ['dn.glsl', 'rca.glsl']
    assert with_denoiser(picture_properties(), None) == picture_properties()


def test_browser_accepts_the_switch_and_strengths():
    assert validate_picture({'denoise': True, 'denoiser': DEFAULT_DENOISER}) == {'denoise': True,
                                                                                 'denoiser': DEFAULT_DENOISER}
    assert validate_picture({'denoiseTemporal': True}) == {'denoiseTemporal': True}
    # the strengths of earlier builds are unknown values (the clean break)
    for bad in ({'denoiser': 'Light · temporal'}, {'denoiser': 'Light · keeps grain'},
                {'denoiser': 'Medium · keeps grain'}, {'denoiser': 'Strong · removes grain'},
                {'denoiser': 'Extreme'}, {'denoiser': 'Strong'}, {'denoiser': 'medium'}, {'denoiser': True},
                {'denoiser': 'Light'}, {'denoiser': 'Keeps grain'},
                {'denoise': 'Light'}, {'denoiseTemporal': 'On'}, {'denoiser': 'Medium · temporal'}):
        with pytest.raises(ValueError):
            validate_picture(bad)


@pytest.fixture
def player(tmp_path, monkeypatch):
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    window = PlayerWindow(settings=settings)
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    window.props = props
    window.settings_file = settings
    yield window
    window.settings_menu.hide()
    window.close()


def denoisers(window):
    return [s for s in window.props['glsl-shaders'] if 'denoise-' in s]


def video(window, params=FHD, dv=None):
    window.dv_profile = dv
    window._event({'event': 'property-change', 'name': 'video-params', 'data': {'dw': params['w'], 'dh': params['h'],
                                                                               **params}})


def test_off_by_default_and_off_is_no_shader(player):
    assert not player.denoise.isChecked() and player.denoiser.currentText() == DEFAULT_DENOISER
    video(player)
    assert denoisers(player) == [] and player.denoise_status == 'Noise reduction off'
    assert 'Denoise' not in player.active_stages()


def test_player_runs_the_chosen_strength_first(player):
    video(player)
    player.set_picture({'denoise': True})
    shaders = denoisers(player)
    assert len(shaders) == 1 and 'denoise-1920x1080-8bit-22-medium-' in shaders[0]
    assert player.props['glsl-shaders'][0] == shaders[0]
    assert player.denoise_status == 'Denoise · keeps grain · 1920×1080 8-bit 4:2:0'
    assert player.active_stages()[0] == 'Denoise' and player.picture_values()['denoise'] == DEFAULT_DENOISER
    assert any(line == 'Noise reduction: Denoise · keeps grain' for line in player.processing_lines())
    assert player.denoiser.isEnabled()
    player.compare.click()
    assert denoisers(player) == []
    player.compare.click()
    assert len(denoisers(player)) == 1
    # Each level with Temporal off and on is its own shader, and the status and the row name it.
    seen = set()
    for label, strength in DENOISERS.items():
        for temporal in (False, True):
            player.set_picture({'denoiser': label, 'denoiseTemporal': temporal})
            shaders = denoisers(player)
            mode = strength + ('-temporal' if temporal else '')
            assert len(shaders) == 1 and f'denoise-1920x1080-8bit-22-{mode}-' in shaders[0]
            seen.add(shaders[0])
            name = label + (' · temporal' if temporal else '')
            assert player.denoise_status == f'{name} · 1920×1080 8-bit 4:2:0'
            assert player.picture_values()['denoise'] == name
            assert f'Noise reduction: {name}' in player.processing_lines()
    assert len(seen) == 4
    assert player.denoise_status == 'Denoise · removes grain · temporal · 1920×1080 8-bit 4:2:0'
    # Off means off with Temporal on too: no shader, under Compare or with the switch off
    player.compare.click()
    assert denoisers(player) == [] and player.denoise_status == 'Noise reduction off'
    player.compare.click()
    player.set_picture({'denoise': False})
    assert denoisers(player) == [] and player.denoise_status == 'Noise reduction off'
    # Temporal is a setting of its own: it can change while Noise reduction is off, and that loads nothing
    assert not player.denoiser.isEnabled() and player.denoise_temporal.isEnabled()
    player.denoise_temporal.setChecked(False)
    assert not player.denoise.isChecked() and denoisers(player) == []
    player.denoise_temporal.setChecked(True)
    assert not player.denoise.isChecked() and denoisers(player) == []
    assert player.denoise_status == 'Noise reduction off'


@pytest.mark.parametrize('temporal', [False, True])
def test_a_video_it_cannot_run_on_is_off_with_its_reason(player, temporal):
    player.set_picture({'denoise': True, 'denoiseTemporal': temporal})
    video(player, {**FHD, 'pixelformat': 'yuv444p'})
    assert denoisers(player) == []
    assert player.denoise_status == 'Noise reduction off · pixel format yuv444p not supported'
    assert player.picture_values()['denoise'] == 'Off · pixel format yuv444p not supported'
    # The page keeps the settings as chosen, like the level rows, and its status line says why
    from luxacris.player_ui import picture_rows
    page = picture_rows(player, 'denoise')
    assert page[2]['title'] == 'Temporal' and page[2]['checked'] == temporal
    assert page[-1] == {'kind': 'section', 'text': 'Noise reduction off · pixel format yuv444p not supported'}
    dolby_vision(player, residual=True)       # FEL composed: the form after the layer
    assert [s for s in denoisers(player) if '-el-left-' in s] == denoisers(player) != []


def dolby_vision(player, residual, profile=7):
    """A Dolby Vision video whose file's first RPU says `residual` (media_colour.DolbyVision)."""
    from luxacris.media_colour import Colour, DolbyVision
    player.display.expect(Colour('hevc', 16, 9, 'bitstream', DolbyVision(profile, 6, el=profile == 7, compatibility=6,
                                                                          in_stream=True, residual=residual)))
    video(player, {**UHD10, 'colormatrix': 'dolbyvision'}, dv=profile)
    player._video_format_changed(force=True)


@pytest.mark.parametrize('case', ['mel', 'layer off', 'rpu off'])
def test_it_runs_on_profile_7_where_no_enhancement_layer_is_added(player, case):
    """Measured (docs/plugins/denoise.md): MEL, the layer off, the RPU off."""
    player.set_picture({'denoise': True})
    if case == 'layer off':
        player.set_display_setup(enhancement_layer=False)
    elif case == 'rpu off':
        player.set_display_setup(dolby_vision=False)
    dolby_vision(player, residual=case != 'mel')
    assert denoisers(player), (case, player.denoise_status)
    assert not any('-el-' in s for s in denoisers(player)), case
    if case != 'mel':
        player.set_display_setup(enhancement_layer=True, dolby_vision=True)
        assert len(denoisers(player)) == 1 and '-el-left-' in denoisers(player)[0]
        assert D.AFTER_LAYER in player.denoise_status


@pytest.mark.parametrize('temporal', [False, True])
@pytest.mark.parametrize('limit,invocations,small,large', [(16384, 512, True, False), (32768, 256, False, False),
                                                         (32768, 512, False, True)])
def test_with_a_full_enhancement_layer_it_runs_after_the_layer_and_says_so(player, monkeypatch, temporal, limit,
                                                                           invocations, small, large):
    """Dolby Vision (docs/plugins/denoise.md): FEL composed runs the form after the
    layer, never the plane form; the status, the I overlay and the Playback log name it."""
    from luxacris import matrix_cores
    gpu = matrix_cores.Device('GPU', 1, shared_memory=limit, workgroup_invocations=invocations, workgroup_size=(16, 32, 1))
    monkeypatch.setattr(matrix_cores, 'answered', lambda: gpu)
    player.gpu_context = 'winvk'
    notes = []
    monkeypatch.setattr(player.backend, 'note', notes.append)
    player.set_picture({'denoise': True, 'denoiseTemporal': temporal})
    dolby_vision(player, residual=True)
    shaders = denoisers(player)
    assert len(shaders) == 1 and '-el-left-' in shaders[0] and player.props['glsl-shaders'][0] == shaders[0]
    # Temporal does not run after the layer: the level runs without it, and the row, the status and the log say so
    assert open(shaders[0], encoding='utf-8').read() == D.generate(3840, 2160, 10, (2, 2), 'medium', after='left',
                                                                   small=small, large=large)
    label = 'Denoise · keeps grain' + (DENOISE_NO_TEMPORAL if temporal else '')
    assert player.picture_values()['denoise'] == label
    assert player.denoise_status == f'{label} · {D.AFTER_LAYER} · 3840×2160 10-bit 4:2:0'
    assert f'Noise reduction: {label} · {D.AFTER_LAYER}' in player.processing_lines()
    said = [n for n in notes if D.AFTER_LAYER in n]
    assert len(said) == 1 and said[0].endswith('; Temporal does not run there') == temporal, notes
    player._video_format_changed(force=True)
    assert len([n for n in notes if D.AFTER_LAYER in n]) == 1        # once per file and form
    # a layer the player could not identify stays off, as before
    player.dv_profile = 7
    player.display.expect(None)
    player._video_format_changed(force=True)
    assert denoisers(player) == [] and player.denoise_status.endswith('(enhancement layer not identified)')


def test_double_never_runs_with_the_form_after_the_layer(player):
    """The form after the layer expects MAIN at the source size; Double, which doubles the luma plane
    before MAIN, is off on every Dolby Vision profile 7 video by its own guard (doubler.video_format),
    so the two never combine (docs/plugins/denoise.md, "Dolby Vision")."""
    from pathlib import Path
    from luxacris import doubler
    from luxacris.media_colour import Colour, DolbyVision
    hd10 = {**UHD10, 'w': 1920, 'h': 1080}
    player.set_picture({'denoise': True})
    player.osd_dimensions = {'w': 3456, 'h': 1944, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}

    def doubled():
        return [s for s in player.props['glsl-shaders'] if Path(s).name.startswith('double-')]

    video(player, hd10)
    player._video_format_changed(force=True)
    player._scaling_changed()
    assert doubled() and '-el-' not in denoisers(player)[0]            # without Dolby Vision it doubles
    player.display.expect(Colour('hevc', 16, 9, 'bitstream', DolbyVision(7, 6, el=True, compatibility=6,
                                                                          in_stream=True, residual=True)))
    video(player, {**hd10, 'colormatrix': 'dolbyvision'}, dv=7)
    player._video_format_changed(force=True)
    player._scaling_changed()
    assert doubled() == [] and '-el-left-' in denoisers(player)[0]
    assert player.doubler_format.reason == doubler.video_format(hd10, 'composed').reason == \
        'Dolby Vision enhancement layer (FEL)'


def test_the_form_after_the_layer():
    """Its passes hook only the picture after the layer (MAIN), at the source size, and every name
    in it is Denoise's (failure blame, SHADER_NAMES); the plane form's texts are unchanged (above)."""
    from luxacris.app import SHADER_NAMES
    from luxacris import shader_warmup
    for mode in D.STRENGTHS:
        for where in ('left', 'top-left', 'centre'):
            if mode.endswith('-temporal'):              # Temporal reads the planes of the next frame: not there
                with pytest.raises(ValueError):
                    D.generate(3840, 2160, 10, (2, 2), mode, after=where)
                continue
            text = D.generate(3840, 2160, 10, (2, 2), mode, after=where)
            hooks = re.findall(r'^//!HOOK (\S+)', text, re.M)
            assert hooks and set(hooks) == {'MAIN'}, (mode, where)
            assert all(d.startswith(D.PASS_PREFIX) for d in re.findall(r'^//!DESC (.+)$', text, re.M))
            assert all(re.match(r'(3839|3840) ', w.split('HOOKED.w ')[1]) for w in re.findall(r'^//!WHEN .+$', text, re.M))
            names = set(re.findall(r'^//!(?:SAVE|BIND|BUFFER|TEXTURE) (\S+)', text, re.M)) - {'HOOKED'}
            assert names and all(SHADER_NAMES['denoise'].search(n) for n in names), names
            assert 'LUMA' not in text and 'CHROMA' not in text
    fmt = D.VideoFormat(3840, 2160, 10, (2, 2), after='top-left')
    assert '-medium-el-top-left-' in D.shader_path(fmt, 'medium', 'x').name
    assert shader_warmup.denoise_class(fmt, 'medium').format == fmt


@pytest.mark.parametrize('temporal', [False, True])
def test_a_shader_failure_turns_it_off_until_the_next_file(player, temporal):
    video(player)
    player.set_picture({'denoise': True, 'denoiser': 'Denoise · removes grain', 'denoiseTemporal': temporal})
    player._diagnostic('[vo/gpu-next/libplacebo] Failed compiling compute shader: luxacris denoise Y 4')
    assert player.denoise_failed and denoisers(player) == []
    assert player.denoise_status == 'Noise reduction off · Denoise failed on this GPU'
    assert player.picture_values()['denoise'] == 'Off · failed on this GPU'
    assert not player.rca_failed and not player.deband_failed
    player._event({'event': 'start-file'})
    video(player)
    assert not player.denoise_failed and len(denoisers(player)) == 1


def test_switch_and_strength_are_saved(player):
    assert not player.denoise_temporal.isChecked()          # Temporal is off by default
    player.set_picture({'denoise': True, 'denoiser': 'Denoise · removes grain', 'denoiseTemporal': True})
    player.close()
    from luxacris.app import PlayerWindow
    again = PlayerWindow(settings=player.settings_file)
    try:
        assert again.denoise.isChecked() and again.denoiser.currentText() == 'Denoise · removes grain'
        assert again.denoise_temporal.isChecked()
    finally:
        again.close()
    player.settings_file.setValue('denoiser', 'Extreme')     # a level that is not offered
    third = PlayerWindow(settings=player.settings_file)
    try:
        assert third.denoiser.currentText() == DEFAULT_DENOISER
    finally:
        third.close()


def test_menu_row_and_page(player):
    from luxacris.player_ui import PICTURE_PAGES, PAGE_TITLES, picture_rows
    video(player)
    rows = picture_rows(player, 'post')
    titles = [r.get('title') for r in rows]
    assert titles.index('Noise reduction') == titles.index('Deinterlacing') + 1
    assert titles.index('Noise reduction') + 1 == titles.index('Artifact removal')
    row = rows[titles.index('Noise reduction')]
    assert row['page'] == 'denoise' and row['change'] == {'denoise': True} and row['tip'].startswith('Denoise ')
    assert 'denoise' in PICTURE_PAGES and PAGE_TITLES['denoise'] == 'Noise reduction'
    page = picture_rows(player, 'denoise')
    assert [r['title'] for r in page if r['kind'] == 'choice'] == list(DENOISERS)
    choice = [r for r in page if r['kind'] == 'choice'][0]
    player.set_picture(choice['change'])
    assert player.denoise.isChecked() and player.denoiser.currentText() == DEFAULT_DENOISER
    page = picture_rows(player, 'denoise')
    assert page[-1] == {'kind': 'section', 'text': player.denoise_status}
    # Two settings: the two levels, then the Temporal switch (off), then the status
    assert [(r['kind'], r.get('title')) for r in page] == [
        ('choice', 'Denoise · keeps grain'), ('choice', 'Denoise · removes grain'),
        ('toggle', 'Temporal'), ('section', None)]
    switch = page[2]
    assert not switch['checked'] and switch['value'] == '' and switch['page'] is None   # the switch says it
    assert switch['change'] == {'denoiseTemporal': True} and switch['tip'].startswith('Temporal ')
    assert 'Off by default' not in switch['tip']
    player.set_picture(switch['change'])
    assert player.denoise_temporal.isChecked() and player.denoiser.currentText() == DEFAULT_DENOISER
    page = picture_rows(player, 'denoise')
    assert page[2]['checked'] and page[2]['value'] == '' and page[2]['change'] == {'denoiseTemporal': False}
    assert picture_rows(player, 'post')[titles.index('Noise reduction')]['value'] == 'Denoise · keeps grain · temporal'
    # The level keeps Temporal
    player.set_picture([r for r in page if r.get('title') == 'Denoise · removes grain'][0]['change'])
    assert player.denoise_temporal.isChecked() and player._denoise_mode() == 'strong-temporal'
    player.set_picture([r for r in page if r.get('title') == 'Denoise · keeps grain'][0]['change'])
    assert player.denoise_temporal.isChecked() and player._denoise_mode() == 'medium-temporal'
    # With Denoise off the level in use stays ticked (turning it on brings it back);
    # Temporal shows its saved value, and the status line says nothing runs
    player.set_picture({'denoise': False})
    page = picture_rows(player, 'denoise')
    assert [r['title'] for r in page if r['kind'] == 'choice' and r['checked']] == ['Denoise · keeps grain']
    assert page[2]['checked'] and page[2]['value'] == ''
    # Not "again": it may never have run; Temporal is part of what turning it on runs
    assert page[-1] == {'kind': 'section', 'text': 'Off: nothing runs. Turned on, it uses Denoise · keeps grain · temporal.'}
    assert denoisers(player) == []
    # Toggling Temporal there changes only Temporal: Denoise stays off and loads nothing
    player.set_picture(page[2]['change'])
    assert not player.denoise.isChecked() and not player.denoise_temporal.isChecked() and denoisers(player) == []
    assert picture_rows(player, 'denoise')[-1]['text'] == 'Off: nothing runs. Turned on, it uses Denoise · keeps grain.'
    page = picture_rows(player, 'denoise')
    assert not page[2]['checked'] and page[2]['value'] == '' and page[2]['change'] == {'denoiseTemporal': True}
    player.set_picture(page[2]['change'])
    assert not player.denoise.isChecked() and player.denoise_temporal.isChecked() and denoisers(player) == []
    # Choosing a level then runs it with Temporal
    player.set_picture([r for r in page if r.get('title') == 'Denoise · removes grain'][0]['change'])
    assert player.denoise.isChecked() and player._denoise_mode() == 'strong-temporal'
    assert 'strong-temporal' in denoisers(player)[0]


def test_a_saved_level_and_temporal_load_as_saved(player):
    from luxacris.app import PlayerWindow
    settings = player.settings_file
    player.close()
    for level, temporal, mode in (('Denoise · keeps grain', True, 'medium-temporal'),
                                  ('Denoise · removes grain', False, 'strong')):
        settings.setValue('denoise', True)
        settings.setValue('denoiser', level)
        settings.setValue('denoiseTemporal', temporal)
        again = PlayerWindow(settings=settings)
        try:
            assert again.denoiser.currentText() == level and again.denoise_temporal.isChecked() == temporal
            assert again._denoise_mode() == mode
        finally:
            again.close()


def test_odd_sizes_and_deep_formats():
    # An odd-sized 4:2:0 picture and 12-bit video.
    text = D.generate(1279, 719, 12)
    assert 'Z0 ivec2(1279, 719)' in text and 'Z0 ivec2(640, 360)' in text
    assert D.code_scale(12) == 4095 / 16 and D.code_scale(10) == 1023 / 4 and D.code_scale(8) == 255.0
    # The generated shader holds up to the largest picture (8K).
    for w, h in ((7680, 4320), (3840, 2160), (64, 64)):
        s = D.s1(w, h)
        n = -(-(w // 8) // s) * -(-(h // 8) // s)
        assert n <= D.M0 and n * D.C0 * D.f2(n) <= 0xFFFFFFFF


def test_temporal_needs_each_renderers_figure_along_the_source_size():
    """Each renderer's figure at 1080p and 2160p is the largest of the evaluation clip's reading and a film's in a
    player just opened (docs/plugins/denoise.md, Video memory): straight between and beyond them, never below
    1080p's, plus the 1 GiB."""
    def mib(w, h, api):
        return (D.temporal_memory(w, h, api) >> 20) - D.TEMPORAL_MARGIN

    assert D.TEMPORAL_MARGIN == 1024
    assert [mib(1920, 1080, api) for api in ('vulkan', 'd3d11')] == [1432, 504]
    assert [mib(3840, 2160, api) for api in ('vulkan', 'd3d11')] == [2736, 1876]
    assert mib(1280, 720, 'd3d11') == 504 and mib(640, 360, 'vulkan') == 1432
    assert mib(2560, 1440, 'd3d11') == 504 + (1876 - 504) * (2560 * 1440 - 1920 * 1080) // (3840 * 2160 - 1920 * 1080)
    assert mib(7680, 4320, 'd3d11') == 1876 + (1876 - 504) * 4


def test_passes_that_never_run_turn_it_off_and_say_so(player):
    video(player)
    player.set_picture({'denoise': True})
    assert 'denoise' in player._hook_pending()
    player.loaded = True
    notes = []
    player.backend.note = notes.append
    player._hook_sig = ()      # a frame was rendered before; each reply below is a new one
    for n in range(player.HOOK_CHECK_TRIES):
        player._hooks_ran({'fresh': [{'desc': 'PMP Y 1', 'samples': [n]},
                                     {'desc': 'luxacris chroma 1', 'samples': [n]}]})    # Chroma ran
    assert 'denoise' in player.hook_idle and denoisers(player) == []
    assert player.denoise_status.startswith('Noise reduction off · Denoise did not run on the decoded frames')
    assert player.picture_values()['denoise'] == 'Off · did not run'
    assert any(line.startswith('Noise reduction: off · Denoise did not run') for line in player.processing_lines())
    assert notes and notes[0].startswith('Player: Denoise did not run on the decoded frames')


def test_the_form_after_the_layer_that_never_runs_says_where_it_did_not_run(player):
    """The form after the Dolby Vision enhancement layer works on the picture after that layer, not
    on the decoded frames: its "did not run" says so, without the decoder's name."""
    player.set_picture({'denoise': True})
    dolby_vision(player, residual=True)
    assert player.denoise_format.after and 'denoise' in player._hook_pending()
    player.loaded = True
    notes = []
    player.backend.note = notes.append
    player._hook_sig = ()
    for n in range(player.HOOK_CHECK_TRIES):
        player._hooks_ran({'fresh': [{'desc': 'PMP Y 1', 'samples': [n]}, {'desc': 'luxacris chroma 1', 'samples': [n]},
                                     {'desc': 'scale', 'samples': [n]}]})     # the others ran
    reason = f'did not run {D.AFTER_LAYER}'
    assert 'denoise' in player.hook_idle and denoisers(player) == []
    assert player.denoise_status == f'Noise reduction off · Denoise {reason}'
    assert player.picture_values()['denoise'] == 'Off · did not run'
    assert f'Noise reduction: off · Denoise {reason}' in player.processing_lines()
    assert notes == [f'Player: Denoise {reason}; switched off for this video.']
    assert 'decoded frames' not in player.denoise_status


def other_passes(count):
    # Restore's and Deband's passes: they render on the planes too, so they can come before
    # Denoise's chroma passes and prove nothing about a cut-off list.
    return [{'desc': ('RCA Y conv' if i % 2 else 'PMP C 1'), 'samples': [i]} for i in range(count)]


def frames(player, passes):
    player._hook_sig = ()      # a frame was rendered before; each reply below is a new one
    for n in range(player.HOOK_CHECK_TRIES + 1):
        player._hooks_ran({'fresh': passes + [{'desc': 'scale', 'samples': [n]}]})


def test_a_full_pass_list_is_no_verdict(player):
    # mpv lists at most VO_PASSES_MAX passes: with every stage on, later stages can be cut off the list.
    video(player)
    player.set_picture({'denoise': True})
    player.loaded = True
    frames(player, other_passes(player.VO_PASSES_MAX - 1))     # 64 passes, none of them Denoise's
    assert 'denoise' not in player.hook_idle and len(denoisers(player)) == 1
    frames(player, other_passes(player.VO_PASSES_MAX - 2))     # 63: the whole frame is listed
    assert 'denoise' in player.hook_idle and denoisers(player) == []


def test_a_full_list_still_judges_the_stages_before_its_cut_off(player):
    video(player)
    player.set_picture({'denoise': True})
    player.loaded = True
    # a Sharpen pass renders after every plane pass: Denoise's passes would have been listed
    frames(player, other_passes(player.VO_PASSES_MAX - 2) + [{'desc': 'luxacris sharpen', 'samples': [0]}])
    assert 'denoise' in player.hook_idle and denoisers(player) == []


def test_a_full_list_gives_no_verdict_on_the_stages_after_its_cut_off(player):
    video(player)
    player.set_picture({'denoise': True})
    player.loaded = True
    player._hook_paths['dither'] = 'dither.glsl'      # pending, and renders last
    denoise = [{'desc': 'luxacris denoise Y 1', 'samples': [0]}]
    frames(player, denoise + other_passes(player.VO_PASSES_MAX - 2))
    assert 'dither' not in player.hook_idle and 'denoise' not in player.hook_idle
    frames(player, denoise + other_passes(player.VO_PASSES_MAX - 3))
    assert 'dither' in player.hook_idle and 'denoise' not in player.hook_idle


def test_failures_are_attributed_by_pass_or_texture_name(player):
    video(player)
    player.set_picture({'denoise': True})
    player._diagnostic('[vo/gpu-next/libplacebo] Failed compiling compute shader: LUXACRIS_DNZ_C_3 undeclared')
    assert player.denoise_failed and denoisers(player) == []
    assert not player.rca_failed and not player.deband_failed


def test_an_unwritable_shader_is_off_with_its_reason(player, monkeypatch):
    from luxacris import denoise

    def unwritable(*_, **__):
        raise OSError('read-only')
    monkeypatch.setattr(denoise, 'shader_file', unwritable)
    player._shader_files.clear()
    video(player)
    player.set_picture({'denoise': True})
    assert denoisers(player) == []
    assert player.denoise_status == 'Noise reduction off · Denoise shader could not be written'
    assert player.picture_values()['denoise'] == 'Off · shader could not be written'


@pytest.mark.parametrize('strength', D.STRENGTHS)
def test_every_storage_variable_is_declared_by_its_name(strength):
    # The shader's code and its //!VAR declarations must use the same names (a renamed one does not compile).
    import re
    text = D.generate(1920, 1080, 10, strength=strength)
    declared = set(re.findall(r'^//!VAR \w+ (\w+)\[', text, re.M))
    assert declared
    body = '\n'.join(ln for ln in text.split('\n') if not ln.startswith('//'))
    for name in declared:
        assert re.search(r'\b%s\[' % name, body), name


# The generated pass names are neutral (docs/dev/names.md, Shader pass names): every name in the generated shader is a
# short token, a numbered texture or buffer LUXACRIS_DNZ_[<plane>_]<n> or X<n>, or a word of GLSL's or mpv's
# vocabulary (shader_words), its pass names' prefix, or the header's.
_TOKEN = re.compile(r'[A-Za-z]{1,2}\d*|LUXACRIS_DNZ_(?:[YC]_)?X?\d{1,2}(?:_PREV)?(?:_raw|_mul|_size|_valid)?|x[0-9A-F]+u')
_GLSL_WORDS = GLSL_WORDS
_MPV_WORDS = MPV_WORDS | {'luxacris', 'denoise'}
_HEADER_WORDS = set('Lux Acris Denoise SPDX License Identifier GPL later Copyright The Lux Acris authors Source code see its LuxAcris SOURCE OFFER txt only'.split())


@pytest.mark.parametrize('after', ['', 'left'])
@pytest.mark.parametrize('strength', D.STRENGTHS)
@pytest.mark.parametrize('size', [(1920, 1080, 8, (2, 2)), (3840, 2160, 10, (2, 2)), (1279, 719, 10, (2, 1))])
@pytest.mark.parametrize('vulkan', [False, True])
def test_shader_names_are_neutral_tokens(size, strength, after, vulkan):
    if after and strength.endswith('-temporal'):
        pytest.skip('no Temporal after the layer (test_the_form_after_the_layer)')
    text = D.generate(*size, strength=strength, after=after, vulkan=vulkan)
    words = _GLSL_WORDS | _MPV_WORDS | _HEADER_WORDS
    names = code_names(passes(text) + '\n'.join(text.splitlines()[:2]))
    assert sorted(n for n in names if not _TOKEN.fullmatch(n) and n not in words) == []
    comments = [ln for ln in text.splitlines() if '//' in ln and not ln.startswith('//!')]
    head = text[:text.index('//!')].splitlines()
    assert comments == [ln for ln in head if ln] and len(read_header(text)) > 2     # title, licence, interface


def test_a_name_equal_to_a_builtin_function_is_still_checked():
    # shader_words.code_names: a built-in function's name is GLSL's only where it is called
    assert code_names('float max = max(a, b) + min (c, d);') == {'float', 'max', 'a', 'b', 'c', 'd'}
    assert 'max' not in GLSL_WORDS and 'vec4' in GLSL_WORDS


# The generator's own Python names: its interface, Python and library names, and plain words.
_GENERATOR_WORDS = set('''
    DEFAULT FIRST_FRAME LICENCE PASS_PREFIX PRESETS Path STRENGTHS TITLE VERSION ValueError VideoFormat
    _layout abs append binds bits bool chroma code_scale compute cos dataclass decoded describe dict digest
    made_for with_header vulkan wide_chroma
    directory dst encode exist_ok float fmt frozen generate get hashlib height
    hexdigest hook int is_file join layer layer_reason layout lines math max min mkdir name out params parent parents path
    plane_gate property range reason replace save self shader_file shader_path size small large sqrt src str strength
    sub supported tag text tuple video_format width write_once
    AFTER_LAYER EL_COMPOSED SITES after enumerate len partition split startswith
    TEMPORAL_MARGIN TEMPORAL_MEASURED api mib temporal_memory
'''.split())


def test_generator_names_and_comments_say_nothing():
    import ast
    import io
    import tokenize
    from pathlib import Path
    source = Path(D.__file__).read_text(encoding='utf-8')
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.keyword) and node.arg:
            names.add(node.arg)
        elif isinstance(node, ast.alias):
            names.add(node.asname or node.name)
    token = re.compile(r'[A-Za-z]{1,2}\d*(_\d+)?|[A-Za-z]{1,3}\d+(_\d+)?|_[A-Za-z]{1,2}\d*')
    assert sorted(n for n in names if not token.fullmatch(n) and n not in _GENERATOR_WORDS) == []
    comments = [t.string for t in tokenize.generate_tokens(io.StringIO(source).readline) if t.type == tokenize.COMMENT]
    assert comments == [f'# {SPDX_TAG} GPL-3.0-only',
                        '# Copyright 2026 The Lux Acris authors']
    preset_keys = {k for p in D.PRESETS.values() for k in p}
    assert all(re.fullmatch(r'p\d+', k) for k in preset_keys), preset_keys
