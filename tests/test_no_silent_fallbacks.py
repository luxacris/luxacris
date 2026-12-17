# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""No processing stage is replaced or applied without saying so, case by case: each test below is one way
a stage cannot run (a shader that cannot be written or that the preparation found failing, too slow on this
GPU, a pass the translation cannot express, a decoder it lacks...), and in each the stage is off, or uses
mpv's own baseline, with the reason in its status and menu value; nothing is reported as a choice Auto did
not make. A new stage or a new way to fail needs its own case here."""
import json
from pathlib import Path
import re

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from luxacris import browser_shaders, picture_status, plugin_shaders, web_restore
from luxacris.config import picture_properties, with_dither
from luxacris.display_probe import DisplayInfo
from luxacris.rca import auto as rca_auto
from test_local_player import load, make_window, media, no_display_probe  # noqa: F401

UHD = {'w': 3840, 'h': 2160, 'pixelformat': 'yuv420p10', 'gamma': 'pq', 'dw': 3840, 'dh': 2160}


@pytest.fixture
def player(tmp_path, monkeypatch):
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    window.props = props
    yield window
    window.settings_menu.hide()
    window.close()


def unwritable(*_args, **_kwargs):
    raise OSError('disk full')


def test_error_diffusion_never_falls_back_inside_with_dither():
    with pytest.raises(ValueError):
        with_dither(picture_properties(), 'ed', 8, None)


def test_an_unwritable_error_diffusion_shader_says_so(player, monkeypatch):
    from luxacris import app
    monkeypatch.setattr(app.dither, 'shader_file', unwritable)
    player._shader_files.clear()
    player.dither.setCurrentText('Error diffusion')
    player.apply_picture()
    assert player.dither_method == 'temporal' and player.props['dither'] == 'fruit'
    assert player.dither_status == 'libplacebo temporal blue noise · error diffusion unavailable: disk full'
    assert player.picture_state()['ditherStatus'] == player.dither_status
    # an error with no words of its own is said plainly, never by its class name
    def wordless(*_args, **_kwargs):
        raise ValueError()
    monkeypatch.setattr(app.dither, 'shader_file', wordless)
    player._shader_files.clear()
    player.apply_picture()
    assert player.dither_status == 'libplacebo temporal blue noise · error diffusion unavailable: an unexpected error'


def test_an_unwritable_motion_shader_says_so_and_asks_for_no_display_sync(player, monkeypatch):
    from luxacris import app
    monkeypatch.setattr(app.motion, 'shader_file', unwritable)
    player._shader_files.clear()
    player.display_fps, player.video_fps, player.loaded = 120.0, 23.976, True
    player.set_picture({'motion': 'Smooth'})
    player._event({'event': 'property-change', 'name': 'video-params',
                   'data': {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}})
    player._event({'event': 'property-change', 'name': 'osd-dimensions',
                   'data': {'w': 1920, 'h': 1080, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}})
    player._scaling_timer.timeout.emit()
    assert not any('motion' in str(s) for s in player.props['glsl-shaders'])     # off, nothing in its place
    assert player.motion_status == 'Off · shader could not be written: disk full'
    assert 'Motion: Off · shader could not be written: disk full' in player.processing_lines()
    assert player.picture_values()['motion'] == 'Off · shader could not be written'
    assert player.picture_state()['motionStatus'] == player.motion_status
    assert player.motion_sync_mode() is None and player.props.get('video-sync', 'audio') == 'audio'


def test_frames_faster_than_the_refreshes_without_the_players_mpv_build_are_skipped_and_say_so(player, monkeypatch):
    """150 fps on 120 Hz with an mpv that does not pass every frame to Motion's shader: Motion is off with the
    reason, mpv skips frames as it does without Motion, and no other Motion shader runs in its place."""
    monkeypatch.setattr(player, '_motion_next_frames', lambda: False)
    player._shader_files.clear()
    player.display_fps, player.video_fps, player.loaded = 120.0, 150.0, True
    player.set_picture({'motion': 'Smooth'})
    player._event({'event': 'property-change', 'name': 'video-params',
                   'data': {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'nv12',
                            'hw-pixelformat': 'nv12', 'gamma': 'bt.1886', 'colormatrix': 'bt.709',
                            'colorlevels': 'limited'}})
    player._event({'event': 'property-change', 'name': 'osd-dimensions',
                   'data': {'w': 1920, 'h': 1080, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}})
    player._scaling_timer.timeout.emit()
    assert not any('motion' in str(s) for s in player.props['glsl-shaders'])     # off, nothing in its place
    assert player.motion_status == 'Off · frames skipped: this mpv build does not pass every frame to Motion'
    assert player.picture_values()['motion'] == 'Off · not with this mpv build'      # its cause, in short
    assert player.motion_sync_mode() is None and player.props.get('video-sync', 'audio') == 'audio'


def test_an_unwritable_downscaler_says_why_mitchell_runs(player, monkeypatch):
    from luxacris import downscale
    with monkeypatch.context() as patch:
        patch.setattr(downscale, 'shader_file', unwritable)
        player._shader_files.clear()   # written at start: as if it were gone from TEMP
        player.video_params = UHD
        player.scale_state = picture_status.scaling(UHD, [3840, 2160], {'w': 1920, 'h': 1080, 'ml': 0, 'mr': 0,
                                                                        'mt': 0, 'mb': 0})
        player.apply_picture()
        assert not any('downscale-' in s for s in player.props['glsl-shaders'])
        stage = player.picture_stages()['downscaling']
        assert stage.value == 'Mitchell' and stage.line.endswith('· Mitchell · Downscale shader could not be written')
        assert player.picture_values()['rescale'] == 'On · Mitchell (Downscale shader could not be written)'
    player.apply_picture()   # writable again: the next apply uses it and the reason goes
    assert player.downscale_error == ''
    assert player.picture_values()['rescale'] == 'On · Downscale'


def test_a_shader_the_preparation_found_failing_is_off_and_says_so(player):
    """Preparing for this GPU (design 11.22) found Downscale's shader does not compile for SDR here:
    where it would run it is off, the row says the shader failed, and Mitchell (mpv's own, the
    pipeline's other choice) is named; an HDR video's Downscale is another program and still runs."""
    from pathlib import Path
    from luxacris import gpu_prepare
    player.video_params = UHD | {'gamma': 'bt.1886'}
    player.scale_state = picture_status.scaling(UHD, [3840, 2160], {'w': 1920, 'h': 1080, 'ml': 0, 'mr': 0,
                                                                    'mt': 0, 'mb': 0})
    player.apply_picture()
    [shader] = [s for s in player.props['glsl-shaders'] if 'downscale-' in s]
    player.prepared_failure(gpu_prepare.signature('downscale', None, {'gamma': 'bt.1886'}, Path(shader).name),
                            'Downscale · SDR')
    player.apply_picture()
    assert not any('downscale-' in s for s in player.props['glsl-shaders'])     # off, nothing in its place
    assert player.downscale_failed
    assert 'Mitchell' in player.picture_values()['rescale'] and 'failed' in player.picture_values()['rescale']
    player.downscale_failed = False                 # the next file: an HDR one
    player.video_params = UHD
    player.apply_picture()
    assert any('downscale-' in s for s in player.props['glsl-shaders'])


def test_rescale_off_scales_plainly_and_says_so(player):
    """Rescale off: none of its plugins, and mpv scales as Compare's original does (bilinear,
    Mitchell to shrink), chroma included; the row says Off, the lines name the scaler."""
    player.video_params = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p',
                           'gamma': 'bt.1886'}
    player.set_picture({'rescale': False})
    player._video_format_changed()
    player.scale_state = picture_status.Scaling((1920, 1080), (3840, 2160))
    player.apply_picture()
    assert not {'double', 'upscale', 'downscale'} & player.active_shaders
    assert (player.props['scale'], player.props['cscale'], player.props['dscale']) == ('bilinear', 'bilinear',
                                                                                       'mitchell')
    assert player.picture_values()['rescale'] == 'Off'
    assert 'Upscaling: 1920×1080 → 3840×2160 · bilinear' in player.processing_lines()


def test_double_too_slow_turns_to_upscale_visibly(player):
    """A fallback the player makes visibly: where this GPU cannot double in time (two vo-passes readings
    in a row over the frame interval), Upscale takes Double's place for the rest of the file, and
    the row, the overlay and the log say so. Not silent, and not before it is measured."""
    notes = []
    player._diagnostic = notes.append
    player.video_params = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p',
                           'gamma': 'bt.1886'}
    player._video_format_changed()
    player.scale_state = picture_status.Scaling((1920, 1080), (3840, 2160))
    player.apply_picture()
    assert 'double' in player.active_shaders and player.picture_values()['rescale'] == 'On · Double'
    player.video_fps = 120.0
    slow = {'fresh': [{'desc': 'DBL L0', 'avg': 7.0e6}, {'desc': 'color decoding', 'avg': 2.0e6}]}
    player._cost_from(slow)
    assert 'double' in player.active_shaders and not notes        # one reading decides nothing
    player._cost_from(slow)
    assert 'double' not in player.active_shaders and 'upscale' in player.active_shaders
    assert player.picture_values()['rescale'] == 'On · Upscale (Double too slow on this GPU)'
    assert any(line.endswith('· Upscale · Double too slow on this GPU') for line in player.processing_lines())
    assert notes and notes[-1].startswith('Player: Double too slow on this GPU (')


def test_double_max_too_slow_turns_to_double_movie_visibly(player):
    """Fit to this GPU's step: a Double Max whose frame does not fit gives way to
    Double Movie, said on the Rescale row, the Upscaling line, the Fit to this GPU line and the log."""
    from luxacris import config, doubler
    if not doubler.shipped('max') or not doubler.shipped('clean'):
        pytest.skip('Double Max or Double Movie weights are not in this build')
    notes = []
    player._diagnostic = notes.append
    player._set_rescale_policy(config.rescale_policy({'double': config.DOUBLER_MAX}), apply=False)
    player.gpu_context = 'winvk'
    player.video_params = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p',
                           'gamma': 'bt.1886'}
    player._video_format_changed()
    player.scale_state = picture_status.Scaling((1920, 1080), (3840, 2160))
    player.apply_picture()
    assert player.doubler_model == 'max' and player.picture_values()['rescale'] == 'On · Double'
    notes.clear()       # the policy's own note
    player.video_fps = 120.0
    slow = {'fresh': [{'desc': 'DBL L0 mma', 'avg': 12.0e6}, {'desc': 'color decoding', 'avg': 0.5e6}]}
    player._cost_from(slow)
    assert player.doubler_model == 'max' and not notes        # one reading decides nothing
    player._cost_from(slow)
    assert player.doubler_model == 'clean' and 'double' in player.active_shaders
    assert player.picture_values()['rescale'] == 'On · Double (Double Movie in place of Double Max)'
    assert any('· Double Movie 2× · in place of Double Max (too slow on this GPU)' in line
               for line in player.processing_lines())
    assert player.gpu_fit_line().startswith('Double Movie in place of Double Max · ')
    assert notes and notes[-1].startswith('Player: Double Max too slow on this GPU (')


def test_double_stream_as_a_step_is_said_and_an_unwritable_one_is_undone(player, monkeypatch, tmp_path):
    """Fit to this GPU's step for slower GPUs: Double Stream in place of Double Movie where
    Restore runs, said on the Rescale row, the Upscaling line, Restore's status, the Fit to this GPU line and
    the log; where its shader cannot be written the step is undone and said, and Double Movie doubles again
    (never Double off, nor another model, in its place)."""
    from luxacris import doubler
    if not doubler.shipped('streamed') or not doubler.shipped('clean'):
        pytest.skip('Double Stream or Double Movie weights are not in this build')
    notes, said = [], []
    player._diagnostic = notes.append
    monkeypatch.setattr(player.backend, 'note', said.append)
    player.restorer.setCurrentText('Restore · compressed video')
    player.set_picture({'rescale': True, 'artifacts': True})
    player.video_params = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p',
                           'gamma': 'bt.1886'}
    player._video_format_changed()
    player.scale_state = picture_status.Scaling((1920, 1080), (3840, 2160))
    player.apply_picture()
    assert {'double', 'rca'} <= player.active_shaders and player.doubler_model == 'clean'
    player.video_fps = 120.0
    slow = {'fresh': [{'desc': 'DBL L0', 'avg': 7.0e6}, {'desc': 'RCA Y L0', 'avg': 0.25e6},
                      {'desc': 'RCA C L0', 'avg': 0.25e6}, {'desc': 'color decoding', 'avg': 2.6e6}]}
    player._cost_from(slow)
    player._cost_from(slow)
    assert player.doubler_model == 'streamed' and player.tier_steps == ('stream',)
    assert player.picture_values()['rescale'] == 'On · Double (Double Stream in place of Double Movie)'
    assert any('· Double Stream 2× · in place of Double Movie (too slow on this GPU)' in line
               for line in player.processing_lines())
    assert ' · luma restored by Double Stream for this GPU' in player.artifact_status
    assert player.gpu_fit_line().startswith('Double Stream in place of Double Movie · ')
    assert any(n.startswith('Player: Double Movie too slow on this GPU (') for n in said)
    # its shader cannot be written: undone, said, Double Movie again
    real_path, real_file = doubler.shader_path, doubler.shader_file
    monkeypatch.setattr(doubler, 'shader_path', lambda fmt, model, *a, **k: (
        tmp_path / 'missing.glsl' if model == 'streamed' else real_path(fmt, model, *a, **k)))
    monkeypatch.setattr(doubler, 'shader_file', lambda fmt, model, *a, **k: (
        unwritable() if model == 'streamed' else real_file(fmt, model, *a, **k)))
    player._shader_files.clear()
    player.apply_picture()
    assert player.doubler_model == 'clean' and 'stream' not in player.tier_steps and not player.doubler_off
    assert any(n.endswith('Double Stream in place of Double Movie undone (Double Stream shader could not be '
                          'written); Double Movie doubles again') for n in said)
    assert 'Double Stream' not in player.picture_values()['rescale']


def test_a_slow_chain_with_no_step_left_says_frames_drop(player, monkeypatch):
    """Downscale alone (no chroma to upscale, nothing else of ours running) too slow at 120 fps: no step acts on it,
    so nothing is given up, and the Fit to this GPU row, its line and the log say frames drop, never silent."""
    said = []
    monkeypatch.setattr(player.backend, 'note', said.append)
    player.set_picture({'rescale': True, 'artifacts': False, 'deband': False, 'denoise': False, 'sharpen': False,
                        'dither': 'Blue noise · static'})
    player.video_params = dict(UHD, pixelformat='yuv444p10')
    player._video_format_changed()
    player.scale_state = picture_status.Scaling((3840, 2160), (2560, 1440))
    player.apply_picture()
    assert player.active_shaders - {'upscale'} == {'downscale'} and not player._scaler_expected('upscale')
    assert player.picture_values()['rescale'] == 'On · Downscale'
    player.video_fps = 120.0
    slow = {'fresh': [{'desc': 'luxacris downscale 1', 'avg': 2.0e6}, {'desc': 'color decoding', 'avg': 6.6e6}]}
    player._cost_from(slow)
    player._cost_from(slow)
    assert player.tier_drops and not player.tier_steps and 'downscale' in player.active_shaders
    assert player.picture_values()['gpuFit'] == 'Auto · frames drop'
    assert player.gpu_fit_line() == ('Frames drop · 8.6 of 8.3 ms per frame at 120 fps · no lighter step makes the '
                                     'frame fit, so nothing is given up')
    assert 'Player: Frames drop (8.6 of 8.3 ms per frame at 120 fps): no lighter step makes the frame fit, so ' \
           'nothing is given up' in said


@pytest.mark.parametrize('restorer', ['Restore · detail-preserving', 'Auto'])
def test_an_unwritable_rca_shader_is_not_reported_as_autos_choice(player, monkeypatch, restorer):
    from luxacris import rca
    monkeypatch.setattr(rca, 'shader_file', unwritable)
    player._shader_files.clear()
    monkeypatch.setattr(player, '_rca_waiting', lambda: False)
    monkeypatch.setattr(player, '_rca_pending', lambda: False)
    player.video_params = UHD
    player.rca_format = rca.video_format(UHD)
    player.rca_choice = rca_auto.Choice('compressed', 'low bitrate')
    player.artifacts.setChecked(True)
    player.restorer.setCurrentText(restorer)
    player.apply_picture()
    assert not any('rca-' in s for s in player.props['glsl-shaders'])
    assert player.artifact_status == 'Artifact removal off · Restore shader could not be written'
    assert player.picture_values()['artifacts'] == 'Off · shader could not be written'


@pytest.mark.parametrize('debander', ['Deband · detail-preserving', 'Auto'])
def test_an_unwritable_deband_shader_is_off_and_not_reported_as_autos_choice(player, monkeypatch, debander):
    """Deband's shader cannot be written: debanding is off (mpv's deband does not stand in), and the
    status, the line and the row say why, not "off for this video"."""
    from luxacris import pmp_deband
    writable = pmp_deband.shader_file
    monkeypatch.setattr(pmp_deband, 'shader_file', unwritable)
    player._shader_files.clear()
    monkeypatch.setattr(player, '_deband_waiting', lambda *_: '')
    player.video_params = UHD
    player.video_format = pmp_deband.video_format(UHD)
    player.deband_choice = pmp_deband.Choice('quality', 'low bitrate')
    player.deband.setChecked(True)
    player.debander.setCurrentText(debander)
    player.apply_picture()
    assert not any('pmp-' in s for s in player.props['glsl-shaders']) and player.props['deband'] is False
    assert player.deband_status == 'Debanding off · Deband shader could not be written: disk full'
    assert player.picture_values()['deband'] == 'Off · shader could not be written'
    assert not any(line.startswith('Debanding:') for line in player.processing_lines())   # nothing runs
    monkeypatch.setattr(pmp_deband, 'shader_file', writable)     # writable again: the reason goes
    player.apply_picture()
    assert player.deband_error == '' and any('pmp-' in s for s in player.props['glsl-shaders'])


@pytest.mark.parametrize('sharpener', ['Medium', 'Auto'])
def test_an_unwritable_sharpen_shader_is_off_and_not_reported_as_autos_choice(player, monkeypatch, sharpener):
    """Sharpen's shader cannot be written: no sharpener at all (none other in its place), and the
    status and the row say why, not "off for this video" (Auto runs on a stream)."""
    from luxacris import sharpen
    monkeypatch.setattr(sharpen, 'shader_file', unwritable)
    monkeypatch.setattr(player, '_streamed', lambda: True)
    player._shader_files.clear()
    player.video_params = UHD
    player.sharpen.setChecked(True)
    player.sharpener.setCurrentText(sharpener)
    player.apply_picture()
    assert not any('sharpen-' in s for s in player.props['glsl-shaders'])
    assert player.sharpen_status.startswith('Sharpening off · ')
    assert player.sharpen_status.endswith('shader could not be written: disk full')
    assert player.picture_values()['sharpen'] == 'Off · shader could not be written'
    stage = player.picture_stages()['sharpen']
    assert not stage.active and stage.line == 'off · shader could not be written: disk full'


def test_rescales_plugins_that_did_not_run_are_off_and_say_so(player):
    """A scaler whose passes never rendered where it should have (tests/test_scaler_hooks.py) is off
    for the file with that reason; the step in its place is mpv's, named, never shown as the plugin."""
    player.video_params = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p',
                           'gamma': 'bt.1886'}
    player._video_format_changed()
    player.scale_state = picture_status.Scaling((1920, 1080), (2560, 1440))
    player.hook_idle.add('upscale')
    player.apply_picture()
    assert 'upscale' not in player.active_shaders
    assert player.picture_values()['rescale'] == 'On · Lanczos (Upscale did not run)'
    assert 'Upscale' not in player.active_stages()
    player.video_params = UHD | {'gamma': 'bt.1886'}
    player._video_format_changed()
    player.scale_state = picture_status.Scaling((3840, 2160), (2560, 1440))
    player.hook_idle.add('downscale')
    player.apply_picture()
    assert 'downscale' not in player.active_shaders
    assert player.picture_values()['rescale'] == 'On · Mitchell (Downscale did not run)'
    assert 'Downscale' not in player.active_stages()


def test_an_applied_icc_profile_is_named(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'display/mode': 'sdr'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.display.info = DisplayInfo(name='Monitor', hdr_enabled=False, advanced_color=False,
                                          sdr_profile_name='Monitor calibrated.icm')
        window.display.apply()
        assert window.display.sent['icc-profile-auto'] is True
        window._event({'event': 'property-change', 'name': 'icc-profile-auto', 'data': True})   # mpv applies it
        line = 'Colour management: ICC profile Monitor calibrated.icm (Windows SDR display profile)'
        assert line in window.display_status()[1]
        assert any(text.strip() == line for text in window.display.output_lines())
        # Advanced colour (Windows manages colour itself): no ICC, no line.
        window.display.info = DisplayInfo(name='Monitor', hdr_enabled=False, advanced_color=True,
                                          sdr_profile_name='Monitor calibrated.icm')
        window.display.apply()
        assert window.display.sent['icc-profile-auto'] is False
        assert 'Colour management' not in window.display_status()[1]
    finally:
        window.close()


def test_av1_decoded_without_vulkan_video_says_why(player, monkeypatch):
    """Vulkan Video decodes tiled AV1 (YouTube's) wrong, a green
    picture: the guard script decodes AV1 further down the hwdec list, and the
    renderer line (stats, I overlay, the extension's menu) says so."""
    monkeypatch.delenv('LUXACRIS_HWDEC', raising=False)
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    player.gpu_context, player.hwdec = 'winvk', 'd3d11va-copy'
    player.media_tracks = [{'type': 'video', 'selected': True, 'codec': 'av1'}]
    player.video_params = {'pixelformat': 'nv12'}
    assert player.renderer_line() == ('Renderer: Vulkan · decoder d3d11va-copy (copy-back) · Vulkan Video is off '
                                      'for AV1: it decodes tiled AV1 wrong (a green picture)')
    player.media_tracks = [{'type': 'video', 'selected': True, 'codec': 'vp9'}]
    player.hwdec = 'vulkan'
    assert player.renderer_line() == 'Renderer: Vulkan · decoder vulkan (zero-copy)'


def test_a_pass_the_translation_cannot_express_keeps_restore_off_and_says_why(monkeypatch):
    """Off means off: one pass with a construct the translation does not know, and the script has no
    passes and the reason; its `available` then names 'not-translated' (tests/extension.test.cjs)."""
    gen = plugin_shaders.module('restore')
    plan = gen.glsl.plan

    def odd(d, w, h, dynamic=False):
        passes, n, cells = plan(d, w, h, dynamic)
        src = passes[1]['src'].replace('  barrier();', '  memoryBarrierShared();\n  barrier();', 1)
        passes[1] = dict(passes[1], src=src)
        return passes, n, cells
    monkeypatch.setattr(gen.glsl, 'plan', odd)
    text = web_restore.script(gen)
    assert 'const PASSES = [];' in text
    why = json.loads(re.search(r'UNTRANSLATED = (".*?");', text).group(1))
    assert why == 'Restore Y L1: a call to memoryBarrierShared()'
    assert "if (UNTRANSLATED) return 'not-translated';" in text
    assert browser_shaders.untranslated() == {'restore': why}
    logic = (Path(__file__).resolve().parents[1] / 'edge-extension' / 'processing' / 'logic.js').read_text(
        encoding='utf-8')
    assert "'not-translated': 'Off · not available in the browser in this version'" in logic


def test_a_sharpen_pass_the_translation_cannot_express_keeps_sharpen_off_and_says_why(monkeypatch):
    """Off means off for Sharpen in the browser too: its pass with a construct the translation does
    not know, and the script has no passes and the reason; nothing else sharpens in its place."""
    from luxacris import web_sharpen
    gen = plugin_shaders.module('sharpen')
    generate = gen.generate
    monkeypatch.setattr(gen, 'generate', lambda *a, **k: generate(*a, **k).replace(
        '    barrier();', '    memoryBarrierShared();\n    barrier();', 1))
    text = web_sharpen.script(gen)
    assert 'const PASSES = {};' in text
    why = json.loads(re.search(r'UNTRANSLATED = (".*?");', text).group(1))
    assert why == 'Sharpen low: a call to memoryBarrierShared()'
    assert "return UNTRANSLATED ? 'not-translated' : null;" in text
    assert browser_shaders.untranslated() == {'sharpen': why}


# Cases that each have a test of their own: a profile switching mpv's deband off where
# Deband does not run, a transfer Downscale does not take run as another, a shader of yours reported as
# running when its copy was not written, the summary naming Double while your doubler runs in its place,
# and a shader the preparation found failing still loaded.

def test_the_deband_files_for_other_players_never_switch_mpvs_deband_off(tmp_path):
    """A Deband bundle acts on exactly its sizes, as the decoder hands the frames over, which a profile
    cannot see: the release's mpv.conf and the shader pack's profiles leave mpv's own deband as the user
    set it (a profile that switched it off would leave other sizes with neither)."""
    import sys
    from luxacris.pmp_deband.__main__ import release
    release(tmp_path)
    conf = (tmp_path / 'mpv-luxacris-deband.conf').read_text(encoding='utf-8')
    assert 'glsl-shaders-append' in conf and not re.search(r'^\s*deband\s*=', conf, re.M)
    scripts = str(Path(__file__).resolve().parents[1] / 'scripts')
    sys.path.append(scripts)
    try:
        import build_shader_pack as B
    finally:
        sys.path.remove(scripts)
    lines = [line for _, _, profile in B.profiles() for line in profile]
    assert any('deband' in line for line in lines)                           # the bundles are there
    assert not any(re.match(r'#?\s*deband\s*=', line) for line in lines)     # mpv's deband is not touched


def test_a_transfer_downscale_does_not_take_keeps_mitchell_and_says_why(player):
    """A video whose transfer mpv names but Downscale does not know (a name of a later mpv) or mpv does not
    name: Downscale is off and mpv's Mitchell shrinks, said on the row and the line; it never runs as
    another transfer. A log or photo curve mpv names (V-Log) runs."""
    for gamma, why in (('a-later-curve', 'a-later-curve not supported'),
                       ('auto', "transfer not known")):
        params = UHD | {'gamma': gamma}
        player.video_params = params
        player._video_format_changed()
        player.scale_state = picture_status.scaling(params, [3840, 2160], {'w': 1920, 'h': 1080, 'ml': 0, 'mr': 0,
                                                                           'mt': 0, 'mb': 0})
        player.apply_picture()
        assert player.downscale_trc is None
        assert not any('downscale-' in s for s in player.props['glsl-shaders'])     # off, nothing in its place
        assert player.picture_values()['rescale'] == f'On · Mitchell ({why})'
        assert player.picture_stages()['downscaling'].line.endswith(f'· Mitchell · {why}')
    for params in (UHD | {'gamma': 'v-log'}, UHD):  # V-Log, then PQ: both it takes, and it runs again
        player.video_params = params
        player._video_format_changed()
        player.apply_picture()
        assert player.downscale_trc == params['gamma']
        assert any(f"downscale-{params['gamma']}-" in s for s in player.props['glsl-shaders'])
        assert player.picture_values()['rescale'] == 'On · Downscale'


def test_a_shader_of_yours_whose_copy_cannot_be_written_is_off_everywhere(tmp_path, monkeypatch):
    """Its copy for mpv could not be written: it is not in glsl-shaders, and every view of it says off
    with why (the row, Playback info); a doubler of yours then does not take Double's place, and Double
    runs."""
    from conftest import use_your_shaders
    from luxacris import user_shader_player, user_shaders as us
    from test_user_shaders_player import FIXTURES, make, marker, show
    window = make(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(user_shader_player, 'write_once', unwritable)
        window.set_picture({'rescale': True})
        show(window)
        use_your_shaders(window, FIXTURES / 'tint.glsl', FIXTURES / 'double.glsl', tried=False)
        assert not any('yours-' in str(p) for p in window.props.get('glsl-shaders', []))
        # the log never said it on: each line it gave names it off
        said = [n for n in window.notes if n.startswith('Your shaders: tint.glsl')]
        assert said and all(n.endswith('off: its copy for mpv could not be written (disk full)') for n in said), said
        states = window.your_shaders.states
        assert not any(s.runs for s in states) and all('could not be written (disk full)' in s.why for s in states)
        assert us.row_value(states) == '2 off' and 'Your shaders: tint.glsl off · its copy' in us.info_line(states)
        assert window.your_shaders.doubler() is None and 'your doubler' not in window.doubler_off
        assert 'double' in window.active_shaders and window.active_stages()[-1].startswith('Double')
        # not held as a first run (it did not run), and its reason is kept as the other kept failures
        assert not any(phase == 'first run' for _, phase in marker(window))
        saved = us.load(window.your_shaders.shared.value(us.SETTINGS_KEY))[0]
        assert all('could not be written (disk full)' in e.off for e in saved)
    finally:
        window.close()


def test_the_summary_names_your_doubler_where_it_runs_in_doubles_place(tmp_path, monkeypatch):
    """Double is off while a doubler of yours runs in its place: the summary (Post-processing row, the
    status bar) names yours, never Double."""
    from conftest import use_your_shaders
    from test_user_shaders_player import FIXTURES, make, show
    window = make(tmp_path, monkeypatch)
    try:
        window.set_picture({'rescale': True})
        show(window)
        use_your_shaders(window, FIXTURES / 'double.glsl')
        assert 'double' not in window.active_shaders and window._user_doubling()
        stages = window.active_stages()
        assert 'double.glsl (your doubler)' in stages and not any(s.startswith('Double') for s in stages)
        assert 'Double' not in window.picture_summary().replace('double.glsl', '')
    finally:
        window.close()


def test_the_summary_names_mpvs_deband_where_it_runs_not_deband(player):
    """mpv's own deband chosen as the debander: the summary names it as its row does, never as Deband."""
    from luxacris.config import DEBANDERS
    player.video_params = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p',
                           'gamma': 'bt.1886'}
    player._video_format_changed()
    player.deband.setChecked(True)
    player.debander.setCurrentText(next(label for label, v in DEBANDERS.items() if v == 'builtin'))
    player.apply_picture()
    assert player.deband_active == 'builtin'
    stages = player.active_stages()
    assert 'mpv deband' in stages and 'Deband' not in stages


def test_chroma_off_names_the_scaler_that_runs_in_its_place(player, monkeypatch):
    """Chroma off: the note names the chroma scaler mpv runs instead, bilinear where Fit to this GPU
    stepped it down."""
    from luxacris import picture_status
    notes = []
    monkeypatch.setattr(player, '_player_note', lambda text, *a, **k: notes.append(text))
    monkeypatch.setattr(player, '_bilinear_stepped', lambda: True)
    player.video_params = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p',
                           'gamma': 'bt.1886', 'chroma-location': 'mpeg2/4/h264'}
    player._video_format_changed()
    player.chroma_failed = True
    player.apply_picture()
    said = [n for n in notes if n.startswith('Chroma off')]
    assert said and said[-1].endswith(f"; {picture_status.SCALER_NAMES['bilinear']} scales the chroma"), notes


def test_a_chroma_shader_the_preparation_found_failing_is_off(player):
    """Preparing for this GPU (design 11.22) found Chroma's shader does not compile here: where it would
    run it is off (as after a failure in the player's own mpv), and nothing stands in for it."""
    from luxacris import gpu_prepare
    params = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886',
              'chroma-location': 'mpeg2/4/h264'}
    player._prepared_name = lambda cls: f'job-{abs(hash(cls))}'      # the warm-up's job names, one per class
    player.video_params = params
    player._video_format_changed()
    player.apply_picture()
    assert 'chroma' in player.active_shaders
    [(cls, src)] = player._chroma_jobs(player.chroma_siting[0], False)
    player.prepared_failure(gpu_prepare.signature('chroma', cls, src, player._prepared_name(cls)), 'Chroma')
    player.apply_picture()
    assert 'chroma' not in player.active_shaders and player.chroma_failed
    assert not any('chroma' in Path(s).name for s in player.props['glsl-shaders'])


def test_an_mpv_without_the_players_libplacebo_patches_says_so_on_the_hdr_pages(player, tmp_path, monkeypatch):
    """A stock mpv dropped in place of the player's build (its libplacebo lacks the patch marks,
    luxacris/mpv_build.py MARKS): the HDR output page and the Tone curve page carry a Warning that says what
    differs, and the Playback log says so once per mpv; the player's own build gets neither."""
    from luxacris import mpv_build
    from luxacris.display_menu import display_rows
    from test_mpv_updates import own_build
    stock, own = tmp_path / 'stock', tmp_path / 'own'
    stock.mkdir()
    (stock / 'mpv.exe').write_bytes(b'one static mpv.exe')
    for name, data in own_build('20261015').items():
        (own / name).parent.mkdir(parents=True, exist_ok=True)
        (own / name).write_bytes(data)
    logged = []
    monkeypatch.setattr(player.backend, 'note', logged.append)

    def warnings(page):
        return [row['text'] for row in display_rows(player, page) if row['kind'] == 'note' and row['tone'] == 'warning']

    player.backend.mpv_path = str(own / 'mpv.exe')
    player.display.read_build_marks()
    assert warnings('display') == warnings('tone_curve') == [] and logged == []
    player.backend.mpv_path = str(stock / 'mpv.exe')
    player.display.read_build_marks()
    notice = mpv_build.hdr_notice(stock / 'mpv.exe')
    assert notice.startswith("This mpv is not the player's own build") and 'letterbox bars' in notice
    assert warnings('display') == warnings('tone_curve') == [notice]
    player.display.read_build_marks()               # the same mpv started again: said once
    assert logged == ['Player: ' + notice[0].lower() + notice[1:]]


@pytest.mark.parametrize('integrated', [False, True])
@pytest.mark.parametrize('limit,invocations,small,large', [(16384, 512, True, False), (32768, 256, False, False),
                                                         (32768, 512, False, True)])
def test_temporal_on_a_gpu_with_too_little_video_memory_is_off_and_says_why(player, monkeypatch, integrated, limit,
                                                                            invocations, small, large):
    """Denoise's Temporal on a GPU with less video memory than it needs at the video's size
    (denoise.temporal_memory; an integrated GPU counts its dedicated and shared memory, quality_tiers.video_memory)
    does not run: the level runs without it, never another mode in its place, and the row, the status and the
    Playback log say why, in the words docs/dev/names.md gives. With enough memory it runs."""
    from dataclasses import replace
    from luxacris import denoise as D, matrix_cores, quality_tiers
    from luxacris.player_stages import DENOISE_TEMPORAL_MEMORY
    sdr = UHD | {'gamma': 'bt.1886'}
    need = D.temporal_memory(3840, 2160, 'vulkan')
    assert need > D.temporal_memory(3840, 2160, 'd3d11')     # each renderer's own measured line
    gpu = (0x1002, 0x7550)                  # conftest's GPU (matrix_core_gpu, keep_gpu_fit_cache_private)
    # An APU with a 2 GiB carve-out is integrated by Vulkan's device type.
    device = replace(matrix_cores.device(), discrete=not integrated, shared_memory=limit,
                     workgroup_invocations=invocations, workgroup_size=(16, 32, 1))
    monkeypatch.setattr(matrix_cores, 'device', lambda: device)
    monkeypatch.setattr(matrix_cores, 'answered', lambda: device)
    short = (2 << 30, need - (2 << 30) - (1 << 20)) if integrated else (need - (1 << 20), 8 << 30)
    monkeypatch.setattr(quality_tiers, '_MEMORY', [{gpu: short}])
    notes = []
    monkeypatch.setattr(player.backend, 'note', notes.append)
    player.gpu_context = 'winvk'
    player.set_picture({'denoise': True, 'denoiseTemporal': True})
    player._event({'event': 'property-change', 'name': 'video-params', 'data': sdr})

    def denoiser():
        [shader] = [s for s in player.props['glsl-shaders'] if 'denoise-' in s]
        return Path(shader).read_text(encoding='utf-8')

    assert denoiser() == D.generate(3840, 2160, 10, (2, 2), 'medium', small=small, large=large, vulkan=large)
    label = 'Denoise · keeps grain' + DENOISE_TEMPORAL_MEMORY
    assert player.picture_values()['denoise'] == label
    assert player.denoise_status == f'{label} · 3840×2160 10-bit 4:2:0'
    said = [n for n in notes if 'without Temporal' in n]
    assert len(said) == 1 and f'Temporal needs {need >> 20} MiB at 3840×2160' in said[0], notes
    assert ('integrated GPU' in said[0]) == integrated
    names = (Path(__file__).resolve().parents[1] / 'docs' / 'dev' / 'names.md').read_text(encoding='utf-8')
    assert f'`{DENOISE_TEMPORAL_MEMORY}`' in names
    # enough memory: Temporal runs
    enough = (2 << 30, need - (2 << 30)) if integrated else (need, 0)
    monkeypatch.setattr(quality_tiers, '_MEMORY', [{gpu: enough}])
    player.apply_picture()
    assert denoiser() == D.generate(3840, 2160, 10, (2, 2), 'medium-temporal', small=small, vulkan=large)
    assert player.picture_values()['denoise'] == 'Denoise · keeps grain · temporal'


def test_temporal_on_direct3d11_counts_an_apus_shared_memory_by_the_probes_answer(player, monkeypatch):
    """On Direct3D 11 an APU whose carve-out is above INTEGRATED_UP_TO (2 GiB here) is integrated by the Vulkan
    probe's device type (matrix_cores.answered) and counts its shared memory: Temporal runs at 2160p. While the
    probe runs, and where it has not run (the player told to use Direct3D 11), DXGI's 2 GiB of its own decide, as
    for a discrete GPU with 2 GiB: Temporal is off and the log names the dedicated memory; the probe's answer
    applies the picture again."""
    from dataclasses import replace
    from luxacris import denoise as D, matrix_cores, quality_tiers
    from luxacris.player_stages import DENOISE_TEMPORAL_MEMORY
    need = D.temporal_memory(3840, 2160, 'd3d11')
    assert need > 2 << 30
    monkeypatch.setattr(quality_tiers, '_MEMORY', [{(0x1002, 0x7550): (2 << 30, need)}])
    apu = replace(matrix_cores.device(), discrete=False)
    answer = [matrix_cores.PENDING]
    monkeypatch.setattr(matrix_cores, 'answered', lambda: answer[0])
    notes = []
    monkeypatch.setattr(player.backend, 'note', notes.append)
    player.gpu_context = 'd3d11'
    player.set_picture({'denoise': True, 'denoiseTemporal': True})
    player._event({'event': 'property-change', 'name': 'video-params', 'data': UHD | {'gamma': 'bt.1886'}})
    temporal, short = 'Denoise · keeps grain · temporal', 'Denoise · keeps grain' + DENOISE_TEMPORAL_MEMORY
    assert player.picture_values()['denoise'] == short and player._denoise_memory == (2 << 30, False)
    said = [n for n in notes if 'without Temporal' in n]
    assert said and 'the GPU has 2048 MiB of dedicated video memory' in said[-1], notes
    answer[0] = apu
    player._matrix_cores_known()
    assert player.picture_values()['denoise'] == temporal
    assert player._denoise_memory == ((2 << 30) + need, True)
    answer[0] = None
    player._matrix_cores_known()
    assert player.picture_values()['denoise'] == short


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_restore_and_deband_run_after_a_full_layer_on_vulkan_and_are_off_with_why_on_direct3d_11(player, monkeypatch,
                                                                                               api):
    """With a Dolby Vision full enhancement layer and the stage after it in this mpv (libplacebo-0019), Restore and
    Deband run there in their form after the layer on Vulkan, said on their lines and in the Playback log; on
    Direct3D 11 (their forms not prepared ahead there) they are off and say so: neither runs on the base layer."""
    from luxacris import enhancement_layer, mpv_build, pixel_formats, shader_forms
    from luxacris.config import DOVI_COMPOSED_PATCH
    notes = []
    monkeypatch.setattr(player, '_player_note', notes.append)
    monkeypatch.setattr(player.display, 'enhancement_layer', lambda: enhancement_layer.COMPOSED)
    monkeypatch.setattr(mpv_build, 'carries', lambda _mpv, prefix: prefix == DOVI_COMPOSED_PATCH)
    monkeypatch.setattr(player, '_render_api_now', lambda: api)
    player.video_params = dict(UHD, **{'chroma-location': 'uhd'})
    player.artifacts.setChecked(True)
    player.restorer.setCurrentText('Restore · detail-preserving')
    player.deband.setChecked(True)
    player.debander.setCurrentText('Deband · detail-preserving')
    player._video_format_changed(force=True)
    shaders = [Path(s).name for s in player.props['glsl-shaders']]
    after = pixel_formats.EL_AFTER
    if api == 'vulkan':
        assert [s for s in shaders if s.startswith(('rca-', 'pmp-'))] == [
            s for s in shaders if s.startswith(('rca-', 'pmp-'))
            and s.endswith(f'{shader_forms.AFTER_LAYER_SUFFIX}-top-left.glsl')]
        assert any(s.startswith('rca-') for s in shaders) and any(s.startswith('pmp-') for s in shaders)
        assert player.artifact_status.endswith(after) and player.deband_status.endswith(after)
        assert f'Restore runs {after} (FEL), on the picture with the layer added' in notes
        assert f'Deband runs {after} (FEL), on the picture with the layer added' in notes
    else:
        assert not any(s.startswith(('rca-', 'pmp-')) for s in shaders)
        why = pixel_formats.EL_FEL_D3D11_REASON
        assert player.artifact_status == f'Artifact removal off · {why}'
        assert player.deband_status == f'Debanding off · {why}'
        assert f'Restore off: {why}' in notes and f'Deband off: {why}' in notes


def test_the_log_says_a_form_after_the_layer_runs_only_where_it_is_applied_and_names_the_layer_when_idle(
        player, monkeypatch):
    """With the stage after a Dolby Vision full enhancement layer on Vulkan, the Playback log says Restore or
    Deband runs after the layer only where its form is loaded: not for mpv's built-in debanding. Where a form's
    passes never run, its reason names the layer, not the decoded frames."""
    from luxacris import enhancement_layer, mpv_build, pixel_formats
    from luxacris.config import DOVI_COMPOSED_PATCH
    from luxacris.denoise import AFTER_LAYER
    notes, said = [], []
    monkeypatch.setattr(player, '_player_note', notes.append)
    monkeypatch.setattr(player.backend, 'note', said.append)
    monkeypatch.setattr(player.display, 'enhancement_layer', lambda: enhancement_layer.COMPOSED)
    monkeypatch.setattr(mpv_build, 'carries', lambda _mpv, prefix: prefix == DOVI_COMPOSED_PATCH)
    monkeypatch.setattr(player, '_render_api_now', lambda: 'vulkan')
    player.video_params = dict(UHD, **{'chroma-location': 'uhd'})
    player.artifacts.setChecked(True)
    player.restorer.setCurrentText('Restore · detail-preserving')
    player.deband.setChecked(True)
    player.debander.setCurrentText('mpv built-in')
    player._video_format_changed(force=True)
    after = pixel_formats.EL_AFTER
    assert f'Restore runs {after} (FEL), on the picture with the layer added' in notes
    assert not any(n.startswith('Deband runs') for n in notes), notes
    assert player.deband_status == 'mpv deband'
    player.debander.setCurrentText('Deband · detail-preserving')
    player._video_format_changed(force=True)
    assert f'Deband runs {after} (FEL), on the picture with the layer added' in notes
    player._hooks_idle(['rca', 'pmp'])
    for name in ('Restore', 'Deband'):
        assert f'Player: {name} did not run {AFTER_LAYER}; switched off for this video.' in said, said
    assert not any('decoded frames' in n for n in said), said
    assert player.artifact_status == f'Artifact removal off · Restore did not run {AFTER_LAYER}'
    assert player.deband_status == f'Debanding off · Deband did not run {AFTER_LAYER}'
