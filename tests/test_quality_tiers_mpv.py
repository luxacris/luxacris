# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Fit to this GPU (luxacris.quality_tiers, design 11.20) with real mpv on the GPU. Run with LUXACRIS_INTEGRATION=1.

A 1080p video doubled into an off-screen 3840×2160 window, Double and Restore on, on Vulkan and Direct3D 11:
- the chain is measured from mpv's pass timers and written to the cache, and on a GPU that keeps it all
  nothing is given up (the costs are printed with -s);
- a frame budget forced below the measured costs (a test hook: the window's frame_budget) steps down in
  order, each step from the cache before any new reading. It checks Spline36 in Chroma's place,
  with a longer Chroma time for that one step where Spline36 would save nothing. At the measured
  costs it checks Restore's luma part alone, then no Restore passes, then Upscale in place of
  Double. Chroma stays where it costs less than Spline36. A budget that only
  Upscale in Double's place meets takes that step alone, with all of Restore running (these with Double
  Stream kept out of the ranking); then a budget that Double Stream in Double Movie's place meets and the
  lighter steps do not takes it: Double's passes run with Restore's chroma part and without its luma part.
- a slower GPU's budget with nothing forced: on Direct3D 11 a playback speed puts the
  budget where only Double Stream in Double Movie's place meets it, and Fit to this GPU takes that step itself.
- a GPU with room: on Vulkan matrix cores a 24 fps film's chain takes Double Max in Double Movie's place by
  itself, measured under its own cache entry, and gives it back when a forced budget leaves it no room.
The window stays off-screen and never activates; GPU work runs under the gate's lock (scripts/test_tiers.py).
A top-level window cannot be larger than the desktop (Windows clamps it), so mpv's surface, a native child,
is sized in device pixels with SetWindowPos, as in tests/test_output_sizes_mpv.py."""
import ctypes
import functools
import math
import os
import time
from ctypes import wintypes
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

import kept_clips
from luxacris import doubler, quality_tiers as qt, shader_warmup
from luxacris.app import PlayerWindow
import luxacris.backend

pytestmark = [pytest.mark.integration, pytest.mark.serial,     # timings: the GPU to itself
              pytest.mark.skipif(not doubler.shipped('clean'), reason='Double Movie weights are not in this build')]


# The GPU the measurements of tests/data/fit_to_gpu/ come from: there (and with LUXACRIS_STRICT_TIMING=1) a
# part this test cannot show fails; on other hardware it is skipped and named at the end.
REFERENCE_GPU = 'AMD Radeon RX 9070 XT'


def strict():
    from conftest import STRICT_TIMING
    return STRICT_TIMING or any(adapter[0] == REFERENCE_GPU for adapter in qt.gpu_identity())


def not_here(unchecked, reason):
    """A part this GPU did not show: a failure on the reference GPU or under the strict switch, else noted."""
    assert not strict(), reason
    unchecked.append(reason)


def ramp_clip(w=1920, h=1080, frames=24, fps=60):
    """8-bit 4:2:0 Y4M: a horizontal ramp with 8×8 blocks on it (something for Restore to work on): a recipe of
    kept_clips.y4m (the picture is made at the first frame written, once)."""
    @functools.cache
    def luma():
        return bytes(16 + (x * 219) // w + (12 if ((x // 8) + (y // 8)) % 2 else 0) for y in range(h) for x in range(w))
    return f'YUV4MPEG2 W{w} H{h} F{fps}:1 Ip A1:1 C420jpeg\n', frames, lambda k: luma() + bytes([128]) * (w * h // 2)


def make_clip(name, w=1920, h=1080, frames=24, fps=60):
    """The kept clip of ramp_clip."""
    return kept_clips.y4m(name, ramp_clip, w, h, frames, fps)


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_a_real_chain_is_measured_cached_and_steps_down_in_order(tmp_path, monkeypatch, api):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    monkeypatch.setattr(shader_warmup, 'PREWARM', ())
    monkeypatch.setattr(shader_warmup, 'doubler_prewarm', lambda *_: ())
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    clip = make_clip('hd60')
    settings = QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat)
    window = PlayerWindow(str(clip), settings=settings)
    window.restorer.setCurrentText('Restore · compressed video')     # by hand: a lossless clip's Auto is off
    responses, errors = {}, []
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.resize(1280, 720)
    window.show()
    window.set_picture({'rescale': True, 'artifacts': True})
    window.enable_rca_warmup(delay_ms=0)

    def wait(condition, seconds, what):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            if condition():
                return
            time.sleep(0.02)
        what = what() if callable(what) else what
        raise AssertionError(f'Timed out waiting for {what}: {errors or window.backend.last_log[-1500:]}')

    def passes():
        request = window.backend.command('get_property', 'vo-passes')
        wait(lambda: request in responses, 30, 'vo-passes')
        return [p['desc'] for p in (responses[request].get('data') or {}).get('fresh', [])]

    try:
        wait(lambda: window.backend.connected, 20, 'mpv')
        wait(lambda: window.loaded, 30, 'the clip')
        window.backend.set('loop-file', 'inf')      # before the short clip ends; the open plays it once
        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, wintypes.UINT]
        assert user32.SetWindowPos(int(window.video.winId()), None, 0, 0, 3840, 2160,
                                   0x0002 | 0x0004 | 0x0010)   # SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE
        wait(lambda: window.scale_state is not None and window.scale_state.shown == (3840, 2160), 30,
             f'mpv to render at 3840×2160 ({window.scale_state})')
        wait(lambda: {'double', 'rca'} <= window.active_shaders, shader_warmup.TIMEOUT + 60,
             f'Double and Restore ({window.doubler_off} / {window.artifact_status})')
        assert window.render_api() == api and window.scale_state.doubles, (window.gpu_context, window.scale_state)
        # measured in the first seconds of play, and written to the cache
        # not while the background warm-up renders in its own mpv (it shares the GPU): on Direct3D 11 it
        # may still be compiling programs this window does not wait for
        wait(lambda: window._tier_key is not None and qt.cache().get(window._tier_key) is not None,
             shader_warmup.TIMEOUT + 60,
             lambda: f'the first measurement (key {window._tier_key}, cost {window.tier_cost}, budget '
                     f'{window.frame_budget()}, measurable {window._tier_measurable()}, warm-up busy '
                     f'{window.rca_warmup and window.rca_warmup.busy} ({window.rca_warmup and window.rca_warmup.current}), preparing {window.preparing()}, '
                     f'timer {window._cost_timer.isActive()}, samples {window._cost_samples})')
        key, cost, budget = window._tier_key, qt.cache().get(window._tier_key), window.frame_budget()
        print(f'\n{api}: {window.scale_state.text()} at {window.video_fps:g} fps (budget {budget:.2f} ms): '
              f'whole frame {cost.frame:.2f} ms, Double {cost.double:.2f}, Restore {cost.restore:.2f} '
              f'(chroma {cost.restore_chroma:.2f}) -> {window.gpu_fit_line()}')
        assert cost.double > 0 and cost.restore > cost.restore_chroma > 0 and cost.chroma > 0
        unchecked = []          # parts that need a GPU like the reference GPU (said at the end)
        if cost.frame <= budget:                                        # it keeps everything at 1080p → 4K
            assert window.tier_steps == () and not window.tier_drops
            assert window.gpu_fit_line().startswith('Everything runs · ')
            assert window.picture_values()['gpuFit'] == 'Auto'
        else:
            not_here(unchecked, f'this GPU does not keep everything at 1080p → 4K ({cost.frame:.2f} ms, budget '
                             f'{budget:.2f} ms), so "everything runs" was not checked')
            window._tier_reset()                    # the forced budgets below start from the whole chain
        # From here on only the forced budgets decide (no new readings): each step from the cached costs.
        monkeypatch.setattr(window, '_query_cost', lambda: None)
        # the forced budgets sit between two steps' frames, closer than a timing's noise: here they test
        # the order, so the cache decides at any distance (the noise rule has its routine test)
        monkeypatch.setattr(qt, 'NOISE', 0.0)
        # Double Stream kept out of these steps (its own part follows)
        stream_off = window._tier_stream_off()
        monkeypatch.setattr(window, '_tier_stream_off', lambda asked=True: None)
        scale = window.scale_state
        # Check the switch to Spline36 on every GPU. Where none of the measured Chroma time
        # can be saved this way, force a slower Chroma for that one switch. The remaining
        # budgets use the real reading, and must leave the faster Chroma running.
        keep = cost.chroma_back >= cost.chroma
        prefix = () if keep else ('chroma',)
        rest = ('restore_chroma', 'restore', 'double')
        ladder = [(), ('chroma',), *(prefix + rest[:i] for i in range(1, len(rest) + 1))]
        frames = [qt.predict(cost, steps, scale) for steps in ladder]
        if keep:
            assert frames[1] == frames[0]
        for n in range(1, len(ladder)):
            step = ladder[n][-1]
            forced = (frames[n - 1] + frames[n]) / 2
            if keep and n == 1:
                added = cost.chroma_back - cost.chroma + cost.chroma / 4
                slow = cost._replace(frame=cost.frame + added, chroma=cost.chroma + added)
                assert qt.cache().put(key, slow)
                forced = (slow.frame + qt.predict(slow, ('chroma',), scale)) / 2
            if keep and n == 2:
                window._tier_reset()
                assert qt.cache().put(key, cost)
            monkeypatch.setattr(window, 'frame_budget', lambda *args, forced=forced, **kwargs: forced)
            window._tier_judged = None
            window.apply_picture()
            assert window.tier_steps == qt.ordered(ladder[n]) and window.tier_cached, (window.tier_steps, n)
            if step == 'chroma':
                assert 'chroma' not in window.active_shaders and window.chroma_off == 'too slow on this GPU'
                assert {'double', 'rca'} <= window.active_shaders
                wait(lambda: not any(d.startswith(qt.CHROMA_PASSES) for d in passes()), 30,
                     'Chroma gone from the passes')
            elif step == 'double':
                assert 'double' not in window.active_shaders and 'upscale' in window.active_shaders
                assert window.picture_values()['rescale'] == 'On · Upscale (Double too slow on this GPU)'
                wait(lambda: not any(d.startswith('DBL ') for d in passes()), 30, 'Double gone from the passes')
            elif step == 'restore_chroma':
                wait(lambda: 'rca' in window.active_shaders, shader_warmup.TIMEOUT + 60, 'Restore luma only')
                wait(lambda: (lambda names: any(d.startswith('RCA Y L') for d in names)
                              and not any(d.startswith(qt.RESTORE_CHROMA_PASSES) for d in names))(passes()),
                     60, "Restore's luma part alone")
                assert ' · luma only for this GPU · ' in window.artifact_status
            else:
                assert 'rca' not in window.active_shaders
                assert window.artifact_status == 'Artifact removal off · Restore too slow on this GPU'
                wait(lambda: not any(d.startswith('RCA ') for d in passes()), 30, 'Restore gone from the passes')
            if keep and n > 1:
                assert 'chroma' in window.active_shaders and not window.chroma_off
                wait(lambda: any(d.startswith(qt.CHROMA_PASSES) for d in passes()), 30, 'Chroma still running')
            assert window._tier_key == key          # the same chain: the steps do not change what it is
            visible = [s for s in qt.ordered(ladder[n]) if s != 'restore_chroma' or 'restore' not in ladder[n]]
            assert window.gpu_fit_line().startswith(' · '.join(qt.STEP_NAMES[s] for s in visible))
            assert any(line.startswith('Fit to this GPU: ') and qt.STEP_NAMES[step] in line
                       for line in window.processing_lines())
        # Where Double costs more than Restore (as on the GPU the test was written on): a budget below Restore
        # off's frame that Double's step alone meets gives up Double and keeps Restore whole.
        alone = qt.predict(cost, ('double',), scale)
        if alone < frames[3]:
            forced = (alone + frames[3]) / 2
            monkeypatch.setattr(window, 'frame_budget', lambda *args, **kwargs: forced)
            window._tier_reset()
            window._tier_judged = None
            window.apply_picture()
            assert window.tier_steps == ('double',) and window.tier_cached
            wait(lambda: {'rca', 'upscale'} <= window.active_shaders and 'double' not in window.active_shaders,
                 shader_warmup.TIMEOUT + 60, 'Restore whole, Upscale in place of Double')
            wait(lambda: (lambda names: any(d.startswith(qt.RESTORE_CHROMA_PASSES) for d in names)
                          and not any(d.startswith('DBL ') for d in names))(passes()), 60, 'Restore whole, no Double')
            assert (window.artifact_status.startswith('Restore compressed video · ')
                    and 'luma only' not in window.artifact_status)
        else:
            not_here(unchecked, f'Double costs no more than Restore on this GPU (frame {alone:.2f} ms with Double '
                             f'off, {frames[3]:.2f} ms with Restore off), so Double alone was not checked')
        # Double Stream in Double Movie's place: a budget below every lighter combination's
        # frame that Double Stream's predicted frame (its time an estimate until read) meets
        # where Double Stream ships it can take Double Movie's place here (Restore runs beside it)
        assert stream_off == ('' if doubler.shipped('streamed') else 'Double Stream is not in this build'), stream_off
        if stream_off == '':
            del window.__dict__['_tier_stream_off']
            with_stream = cost._replace(stream=qt.stream_estimate(cost.double, window.render_api(),
                                                                  window._doubler_mma()))
            stepped = qt.predict(with_stream, ('stream',), scale)
            lighter = min(qt.predict(cost, steps, scale) for steps in qt.RANKED[:6])
        if stream_off == '' and not stepped < lighter:
            not_here(unchecked, f"Double Stream's predicted frame ({stepped:.2f} ms) is not below every lighter step's "
                             f'({lighter:.2f} ms) on this GPU, so its step was not checked')
        elif stream_off == '':
            forced = (stepped + lighter) / 2
            monkeypatch.setattr(window, 'frame_budget', lambda *args, **kwargs: forced)
            window._tier_reset()
            window._tier_judged = None
            window.apply_picture()
            assert window.tier_steps == ('stream',) and window.tier_cached, window.tier_steps
            wait(lambda: {'double', 'rca'} <= window.active_shaders and window.doubler_model == 'streamed',
                 shader_warmup.TIMEOUT + 60, lambda: f'Double Stream ({window.doubler_off} / {window.artifact_status})')
            wait(lambda: (lambda names: any(d.startswith('DBL ') for d in names)
                          and any(d.startswith(qt.RESTORE_CHROMA_PASSES) for d in names)
                          and not any(d.startswith('RCA Y L') for d in names))(passes()), 60,
                 "Double Stream with Restore's chroma part and without its luma part")
            assert window._tier_key == key
            assert window.picture_values()['rescale'] == 'On · Double (Double Stream in place of Double Movie)'
            assert ' · luma restored by Double Stream for this GPU' in window.artifact_status
            assert window.gpu_fit_line().startswith('Double Stream in place of Double Movie')
        assert not errors and not window.rca_failed and not window.upscale_failed
        if unchecked:
            pytest.skip('the rest passed; ' + '; '.join(unchecked))
    finally:
        window.close()
        app.processEvents()


# ---------------------------------------------------------------- the budget by field, adapter and display rate
def ffmpeg():
    """The bundled FFmpeg (LUXACRIS_FFMPEG, or the checkout's .tools), or None."""
    from luxacris.config import ROOT
    for path in (os.environ.get('LUXACRIS_FFMPEG'), ROOT / '.tools' / 'ffmpeg' / 'bin' / 'ffmpeg.exe'):
        if path and Path(path).is_file():
            return str(path)
    return None


def player_on(tmp_path, monkeypatch, api, clip, extra=(), saved=None, warm=False):
    """A real player on `api` playing `clip` in a loop, off-screen (as the test above), and a wait(). `saved`:
    settings saved before the window is made; `warm`: the background warm-up enabled before the window opens the
    clip, as the player does at its start (the warm-up for a playing video waits for the open it sees)."""
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    monkeypatch.setattr(shader_warmup, 'PREWARM', ())
    monkeypatch.setattr(shader_warmup, 'doubler_prewarm', lambda *_: ())
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    if extra:
        monkeypatch.setattr(PlayerWindow, 'mpv_arguments', lambda self, own=PlayerWindow.mpv_arguments: [*own(self), *extra])
    settings = QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat)
    for key, value in (saved or {}).items():
        settings.setValue(key, value)
    window = PlayerWindow(str(clip), settings=settings)
    responses, errors, window.mpv_lines = {}, [], []
    window.backend.diagnostic.connect(window.mpv_lines.append)      # all of mpv's output (last_log keeps 6000 chars)
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.resize(1280, 720)
    window.show()
    if warm:
        window.enable_rca_warmup(delay_ms=0)

    def wait(condition, seconds, what):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            if condition():
                return
            time.sleep(0.02)
        what = what() if callable(what) else what
        raise AssertionError(f'Timed out waiting for {what}: {errors or window.backend.last_log[-1500:]}')

    def get(name):
        # mpv answers once its core is free: with an empty shader cache Direct3D 11 compiles for minutes
        request = window.backend.command('get_property', name)
        wait(lambda: request in responses, shader_warmup.TIMEOUT + 60, name)
        return responses[request].get('data')

    wait(lambda: window.backend.connected, 20, 'mpv')
    wait(lambda: window.loaded, 30, 'the clip')
    window.backend.set('loop-file', 'inf')     # once it is open: the open plays it once (its own loop-file)
    return app, window, wait, get, errors


def test_motion_measures_eight_bit_dither_in_the_redraws(tmp_path, monkeypatch):
    clip = make_clip('film720', w=1280, h=720, frames=48, fps=24)
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, 'vulkan', clip)
    try:
        wait(lambda: window.display_fps and window.output_depth, 30, 'the display rate and depth')
        if window.display_fps <= 30:
            pytest.skip('Partial needs a faster display than this clip')
        monkeypatch.setattr(window, 'display_bits', lambda: 8)
        window._swapchain(window.swapchain_format)
        window.presets.command({'op': 'step', 'id': 'dither', 'on': True})
        window.set_picture({'motion': 'Partial', 'dither': 'Error diffusion', 'rescale': False,
                            'artifacts': False, 'denoise': False, 'deband': False, 'sharpen': False})
        wait(lambda: window.motion_running and window.tier_cost and window.tier_cost.between > 0, 90,
             lambda: f'{window.motion_status}, {window.dither_status}, {window.gpu_fit_line()}')
        reply = get('vo-passes')
        assert not any(p['desc'].startswith(qt.DITHER_PASSES) for p in reply['fresh'])
        assert any('8-bit' in p['desc'] and p['desc'].startswith(qt.DITHER_PASSES) for p in reply['redraw'])
        assert window.tier_cost.dither > 0 and window.tier_cost.dither10 == 0 and not errors
    finally:
        window.close()
        app.processEvents()


def test_compare_restores_sharpen_at_the_first_picture_after_its_step_is_disallowed(tmp_path, monkeypatch):
    clip = make_clip('film', w=640, h=360, fps=30)
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, 'vulkan', clip)
    try:
        window.set_picture({'rescale': False, 'artifacts': False, 'deband': False, 'denoise': False,
                            'motion': 'Off', 'dither': 'Blue noise · static', 'sharpen': True, 'sharpener': 'Medium'})
        wait(lambda: window._tier_key and window.sharpen_strength == 'medium', 30, 'Sharpen')
        original = get('glsl-shaders')
        assert original and qt.cache().put(window._tier_key, qt.Costs(45, sharpen=30))
        window._tier_judged = None
        window.apply_picture()
        assert window.tier_steps == ('sharpen',) and get('glsl-shaders') != original
        window.toggle_compare()
        window.presets.command({'op': 'step', 'id': 'sharpen', 'on': False})
        assert window.tier_steps == ('sharpen',) and get('glsl-shaders') == []
        window.toggle_compare()
        assert not window.tier_steps and get('glsl-shaders') == original and not errors
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize('menu', [True, False], ids=['menu', 'display notification'])
def test_a_display_change_uses_its_saved_sharpen_choice_in_mpv(tmp_path, monkeypatch, menu):
    from dataclasses import replace
    clip = make_clip('film', w=640, h=360, fps=30)
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, 'vulkan', clip)
    try:
        window.set_picture({'rescale': False, 'artifacts': False, 'deband': False, 'denoise': False,
                            'motion': 'Off', 'dither': 'Blue noise · static', 'sharpen': True, 'sharpener': 'Medium'})
        wait(lambda: window._tier_key and window.sharpen_strength == 'medium', 30, 'Sharpen')
        original = get('glsl-shaders')
        previous = window.display.setup.tone_curve
        window.set_display_setup(osd=False, tone_curve='hable')
        window.apply_picture()
        target = window._tier_key
        window.set_display_setup(osd=False, tone_curve=previous)
        window.apply_picture()
        assert original and target != window._tier_key and qt.cache().put(target, qt.Costs(45, sharpen=30))
        if menu:
            window.set_display_setup(osd=False, tone_curve='hable')
        else:
            window.display.setup = replace(window.display.setup, tone_curve='hable')
            window.display.apply(probe=True)
        assert window.tier_cached and window.tier_steps == ('sharpen',)
        assert get('tone-mapping') == 'hable' and get('glsl-shaders') != original and not errors
    finally:
        window.close()
        app.processEvents()


def test_real_player_measures_sharpen_running_alone(tmp_path, monkeypatch):
    clip = make_clip('hd60')
    app, window, wait, _, errors = player_on(tmp_path, monkeypatch, 'vulkan', clip)
    try:
        window.set_picture({'rescale': False, 'artifacts': False, 'deband': False, 'denoise': False,
                            'dither': 'Blue noise · static', 'sharpen': True, 'sharpener': 'Medium'})
        wait(lambda: window.tier_cost is not None and window.tier_cost.sharpen > 0, 60,
             lambda: f"Sharpen's reading ({window.active_shaders}, {window.gpu_fit_line()})")
        assert window.tier_cost.frame >= window.tier_cost.sharpen and not errors
    finally:
        window.close()
        app.processEvents()


# 3 s of 1080i59.94, top field first (kept_clips.encoded)
INTERLACED = ['-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
              'testsrc2=size=1920x1080:rate=60000/1001,format=yuv420p', '-t', '3', '-vf', 'interlace=scan=tff',
              '-c:v', 'libx264', '-flags', '+ildct+ilme', '-x264-params', 'tff=1', '-b:v', '8M', kept_clips.OUTPUT]


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_an_interlaced_video_is_budgeted_per_field(tmp_path, monkeypatch, api):
    """mpv's deinterlacer under Deinterlacing Auto hands the VO one frame per field (measured:
    estimated-vf-fps 59.94 for a 1080i 29.97 clip on both APIs), so the budget is one field: the player's
    FIELD_RATE must hold for this mpv build."""
    tool = ffmpeg()
    if tool is None:
        pytest.skip('no FFmpeg to make an interlaced clip')
    clip = kept_clips.encoded('i1080.mkv', tool, INTERLACED, timeout=120)
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, api, clip)
    try:
        assert window.deinterlace.currentText() == 'Auto'
        wait(lambda: window.deinterlace_active, 30, 'mpv to deinterlace')
        # on Vulkan the player may switch to vulkan-copy once mpv finds no deinterlacer for Vulkan frames:
        # the estimate restarts then, so it counts once two reads a second apart agree
        readings = []

        def settled():
            readings.append(get('estimated-vf-fps') or 0)
            time.sleep(1)
            return len(readings) > 1 and readings[-2] > 1 and abs(readings[-1] - readings[-2]) < 0.05 * readings[-2]
        wait(settled, shader_warmup.TIMEOUT + 60, "mpv's estimate of the filtered rate")
        container, filtered = get('container-fps'), readings[-1]
        print(f'\n{api}: container-fps {container}, estimated-vf-fps {filtered}, hwdec {window.hwdec}, '
              f'budget {window.frame_budget():.2f} ms')
        assert container == pytest.approx(29.97, abs=0.01)
        assert filtered == pytest.approx(window.FIELD_RATE * container, rel=0.05)      # one frame per field
        assert window.filtered_fps() == pytest.approx(window.FIELD_RATE * container, rel=1e-3)
        assert window.frame_budget() == pytest.approx(1000 / (2 * container), rel=1e-3)
        assert not errors
    finally:
        window.close()
        app.processEvents()


def test_direct3d_11_renders_on_the_adapter_the_cache_key_names(tmp_path, monkeypatch):
    """With several adapters the player tells mpv which one to use (--d3d11-adapter): DXGI's first in its
    own process, the one the key names. A second adapter is added to the list here (a machine may have only one),
    and mpv's own log (its d3d11 context at verbose level) says which device it created."""
    real = qt.gpu_identity()
    if not real:
        pytest.skip('DXGI lists no hardware adapter')
    monkeypatch.setattr(qt, '_IDENTITY', [(real[0], ('Test adapter', 0xFFFF, 0x0001, '1.0'))])
    clip = make_clip('hd60')
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, 'd3d11', clip,
                                               extra=['--msg-level=all=warn,ytdl_hook=info,vo/gpu-next/d3d11=v'])
    try:
        assert f'--d3d11-adapter={real[0][0]}' in luxacris.backend.renderer_arguments()
        def found():
            return next((line for text in window.mpv_lines for line in text.splitlines() if 'Device ID: ' in line), None)
        wait(lambda: found() is not None, 60, "mpv's Direct3D 11 device")
        line = found()
        vendor, device = (int(part, 16) for part in line.split('Device ID: ')[1].split()[0].split(':'))
        print(f'\nmpv: {line.strip()} · the player names {real[0]}')
        assert (vendor, device) == real[0][1:3]
        assert window.render_api() == 'd3d11'
        wait(lambda: window._tier_parts is not None, 30, "the chain's key")
        assert window._tier_parts['gpu'] == list(real[0])
        assert not errors
    finally:
        window.close()
        app.processEvents()


# 60 s of 1080p60 with a tone (kept_clips.encoded)
WITH_SOUND = ['-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
              'testsrc2=size=1920x1080:rate=60,format=yuv420p', '-f', 'lavfi', '-i', 'sine=f=440:r=48000',
              '-t', '60', '-c:v', 'libx264', '-b:v', '8M', '-c:a', 'aac', kept_clips.OUTPUT]


def test_frames_faster_than_the_display_are_dropped_unrendered_under_audio_sync(tmp_path, monkeypatch):
    """The budget is one refresh where the display is slower than the frames, under video-sync=audio (Sync
    video to the display off) as under display sync: mpv renders one frame per refresh and drops the rest before
    rendering them (measured on a 120 Hz display at 3x and 4x of a 60 fps clip: 120 rendered
    a second on Vulkan, 113 on Direct3D 11, the rest in frame-drop-count)."""
    tool = ffmpeg()
    if tool is None:
        pytest.skip('no FFmpeg to make a clip with sound')
    clip = kept_clips.encoded('p60.mkv', tool, WITH_SOUND)
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, 'vulkan', clip, saved={'display/refresh_sync': 'audio'})
    try:
        wait(lambda: (get('estimated-vf-fps') or 0) > 1 and window.display_fps, shader_warmup.TIMEOUT + 60,
             'the rates')
        assert get('video-sync') == 'audio'
        hz = window.display_fps
        speed = round(2 * hz / 60.0, 2)                 # frames twice as fast as the display
        window.speed.setValue(speed)
        settle = time.monotonic() + 3
        wait(lambda: time.monotonic() > settle, 5, 'the new speed')
        t0, p0, d0 = time.monotonic(), get('playback-time'), get('frame-drop-count') or 0
        end = time.monotonic() + 5
        wait(lambda: time.monotonic() > end, 7, 'five seconds')
        t1, p1, d1 = time.monotonic(), get('playback-time'), get('frame-drop-count') or 0
        assert p1 > p0, 'the clip looped: counters restarted'
        frames, dropped = 60.0 * (p1 - p0) / (t1 - t0), (d1 - d0) / (t1 - t0)
        print(f'\n{hz} Hz at {speed}x: {frames:.1f} frames a second, {dropped:.1f} dropped, '
              f'{frames - dropped:.1f} rendered; budget {window.frame_budget():.2f} ms')
        assert frames - dropped <= hz * 1.05            # one per refresh at most
        assert window.frame_budget() == pytest.approx(1000.0 / hz, rel=1e-3)
        assert not errors
    finally:
        window.close()
        app.processEvents()


# ---------------------------------------------------------------- the budget with Motion
def test_with_motion_the_new_frame_has_the_film_frames_time(tmp_path, monkeypatch):
    """While Motion runs, a 24 fps film on the faster desktop: Fit to this GPU reads the cost of the refreshes'
    pictures with the new frame's render, and judges the new frame against quality_tiers.motion_budget of what it read, not one refresh; the Fit line
    says both, and the cache keeps the pictures with the chain (design 11.20)."""
    clip = make_clip('hd24', frames=48, fps=24)
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, 'vulkan', clip)
    try:
        window.restorer.setCurrentText('Restore · compressed video')
        window.set_picture({'rescale': True, 'artifacts': True, 'motion': 'Smooth'})
        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, wintypes.UINT]
        assert user32.SetWindowPos(int(window.video.winId()), None, 0, 0, 3840, 2160, 0x0002 | 0x0004 | 0x0010)
        wait(lambda: window.display_fps, 30, "the display's rate")
        if window.display_fps <= 30:
            pytest.skip(f'the desktop runs at {window.display_fps} Hz: not faster than the film')
        wait(lambda: window.motion_running and {'double', 'rca'} <= window.active_shaders,
             shader_warmup.TIMEOUT + 60, lambda: f'Motion, Double and Restore ({window.motion_status}, '
                                                 f'{window.doubler_off}, {window.artifact_status})')
        wait(lambda: window._tier_between is not None and window.tier_cost is not None, shader_warmup.TIMEOUT + 60,
             lambda: f"a reading with Motion's pictures ({window.tier_cost}, {window._tier_between}, "
                     f'{window.gpu_fit_line()})')
        mean, arrival = window._tier_between
        hz, budget = window.display_fps, window.frame_budget()
        print(f'\nvulkan, Motion Smooth, 24 fps on {hz:g} Hz: new frame {window.tier_cost.frame:.2f} ms, pictures '
              f'{mean:.2f} ms ({arrival:.2f} at a new frame) -> budget {budget:.2f} ms: {window.gpu_fit_line()}')
        assert 0 < mean <= arrival
        # with the new frame's passes where libplacebo renders it ahead (spread over the refreshes before it)
        ahead = window._tier_ahead_passes() or ()
        assert budget == pytest.approx(qt.motion_budget(24, hz, mean, arrival, ahead), rel=1e-6)
        assert window.frame_rate() == pytest.approx(24)
        assert ' ms per new frame at 24 fps · Motion ' in window.gpu_fit_line()
        cached = qt.cache().get(window._tier_key)
        assert cached is not None and cached.between > 0 and cached.arrival >= cached.between
        assert not errors
        # a GPU that draws the pictures within a refresh and the new frame within its budget (as the reference
        # GPU does): nothing is given up
        fast = arrival < 1000 / hz and window.tier_cost.frame <= budget
        if not fast and not strict():
            pytest.skip(f'the rest passed; on this GPU the pictures take {arrival:.2f} ms (a refresh: '
                        f'{1000 / hz:.2f} ms) and the new frame {window.tier_cost.frame:.2f} ms (budget '
                        f'{budget:.2f} ms), so "nothing given up" was not checked')
        assert fast, (arrival, window.tier_cost.frame, budget)
        assert budget > 1000 / hz                   # light pictures: more than one refresh
        assert window.tier_steps == () and not window.tier_drops
    finally:
        window.close()
        app.processEvents()


# ---------------------------------------------------------------- a slower GPU's budget
@pytest.mark.skipif(not doubler.shipped('streamed'), reason='Double Stream weights are not in this build')
def test_a_slower_gpus_budget_takes_double_stream_in_double_movies_place(tmp_path, monkeypatch):
    """Fit to this GPU's step "Double Stream in place of Double Movie" on the real GPU, nothing changed on it
    (no clocks, no driver or Windows settings): only the frame budget is a slower GPU's, relative to the frame,
    through the playback speed. Direct3D 11, a 1080p 60 fps clip shown at 3840x2160, Restore compressed video
    and Double Movie: measured at 1x, everything runs; at the speed whose budget lies between Double Stream's
    predicted frame and every lighter step's (at 1x, a GPU frame / budget times as slow), the step lands from
    the cached costs, mpv runs Double Stream's passes with Restore's chroma part and without its luma part,
    Double Stream's own readings fit the budget, and the rows say why. Skips where the display cannot show
    frames that fast (the budget is then one refresh)."""
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    monkeypatch.setattr(shader_warmup, 'PREWARM', ())
    monkeypatch.setattr(shader_warmup, 'doubler_prewarm', lambda *_: ())
    monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')
    clip = make_clip('hd60')
    settings = QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat)
    settings.setValue('display/refresh_sync', 'audio')     # the frame's budget, not the display's refresh
    window = PlayerWindow(str(clip), settings=settings)
    window.restorer.setCurrentText('Restore · compressed video')     # by hand: a lossless clip's Auto is off
    responses, errors = {}, []
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.resize(1280, 720)
    window.show()
    window.set_picture({'rescale': True, 'artifacts': True})
    window.enable_rca_warmup(delay_ms=0)

    def wait(condition, seconds, what):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            if condition():
                return
            time.sleep(0.02)
        what = what() if callable(what) else what
        raise AssertionError(f'Timed out waiting for {what}: {errors or window.backend.last_log[-1500:]}')

    def passes():
        request = window.backend.command('get_property', 'vo-passes')
        wait(lambda: request in responses, 30, 'vo-passes')
        return [p['desc'] for p in (responses[request].get('data') or {}).get('fresh', [])]

    try:
        wait(lambda: window.backend.connected, 20, 'mpv')
        wait(lambda: window.loaded, 30, 'the clip')
        window.backend.set('loop-file', 'inf')      # once it is open: the open plays it once
        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, wintypes.UINT]
        assert user32.SetWindowPos(int(window.video.winId()), None, 0, 0, 3840, 2160, 0x0002 | 0x0004 | 0x0010)
        wait(lambda: window.scale_state is not None and window.scale_state.shown == (3840, 2160), 30,
             f'mpv to render at 3840×2160 ({window.scale_state})')
        wait(lambda: {'double', 'rca'} <= window.active_shaders and window.doubler_model == 'clean',
             shader_warmup.TIMEOUT + 60, f'Double Movie and Restore ({window.doubler_off} / {window.artifact_status})')
        wait(lambda: window._tier_key is not None and qt.cache().get(window._tier_key) is not None,
             shader_warmup.TIMEOUT + 60, lambda: f'the first measurement ({window.tier_cost}, {window.gpu_fit_line()})')
        assert window.render_api() == 'd3d11' and window._tier_stream_off() == ''
        key, cost, scale = window._tier_key, qt.cache().get(window._tier_key), window.scale_state
        if window.tier_steps != ():
            pytest.skip(f'this GPU gives up {window.tier_steps} at 1x already ({cost.frame:.2f} ms, budget '
                        f'{window.frame_budget():.2f} ms): the test starts from a GPU that runs everything')
        stepped = qt.predict(cost._replace(stream=qt.stream_estimate(cost.double, 'd3d11')), ('stream',), scale)
        lighter = min(qt.predict(cost, steps, scale) for steps in qt.RANKED[:6])
        if not stepped < lighter:
            pytest.skip(f"Double Stream's predicted frame ({stepped:.2f} ms) is not below every lighter step's "
                        f'({lighter:.2f} ms) on this GPU')
        wait(lambda: window.display_fps, 30, "the display's rate")
        hz = window.display_fps
        # nearer Double Stream's predicted frame than the lighter steps' (a busier GPU reads a little faster), and
        # well below the display's rate, where the budget is one refresh, not the speed's (2.0x of 60 fps on a
        # 120 Hz display played at 118.2 fps)
        target = max(stepped + 0.3 * (lighter - stepped), 1000 / (0.95 * hz))
        if target >= lighter:
            pytest.skip(f'the {hz:g} Hz display cannot show frames fast enough for a budget below {lighter:.2f} ms')
        speed = math.floor(100 * 1000 / (target * window.video_fps)) / 100
        print(f'\nd3d11 at 1x: frame {cost.frame:.2f} ms, Double Movie {cost.double:.2f}, Restore {cost.restore:.2f} '
              f'(chroma {cost.restore_chroma:.2f}); Double Stream predicted {stepped:.2f}, lighter steps at best '
              f'{lighter:.2f} -> {speed}x on a {hz:g} Hz display')
        window.speed.setValue(speed)
        wait(lambda: window.tier_steps == ('stream',) and window.doubler_model == 'streamed', 60,
             lambda: f'the step ({window.tier_steps}, {window.doubler_model}, {window.gpu_fit_line()})')
        budget = window.frame_budget()           # the budget Fit decided on, the display's rate included
        print(f'budget {budget:.2f} ms (at 1x: a GPU {cost.frame / budget:.2f} times as slow)')
        assert window._tier_key == key and stepped < budget < lighter, (stepped, budget, lighter)
        wait(lambda: {'double', 'rca'} <= window.active_shaders, shader_warmup.TIMEOUT + 60,
             lambda: f'Double Stream ({window.doubler_off} / {window.artifact_status})')
        wait(lambda: (lambda names: any(d.startswith('DBL ') for d in names)
                      and any(d.startswith(qt.RESTORE_CHROMA_PASSES) for d in names)
                      and not any(d.startswith('RCA Y L') for d in names))(passes()), 60,
             "Double Stream with Restore's chroma part and without its luma part")
        # Double Stream's own readings: they fit, so the step stays and nothing more is given up. The step was
        # taken from the reading at 1x, kept for this chain (the row says "measured before on this GPU"), or, where
        # that reading lies within quality_tiers.NOISE of the budget, from the readings at this speed
        wait(lambda: window.tier_cost is not None and window.tier_cost.double > 0
             and window.gpu_fit_line().startswith('Double Stream in place of Double Movie')
             and ' ms per frame at ' in window.gpu_fit_line(),
             shader_warmup.TIMEOUT + 60, lambda: f'a reading of Double Stream ({window.gpu_fit_line()})')
        settle = time.monotonic() + 3
        wait(lambda: time.monotonic() > settle, 5, 'more readings')
        ran = window.tier_cost
        print(f'Double Stream in its place: frame {ran.frame:.2f} ms, Double Stream {ran.double:.2f}, Restore '
              f'{ran.restore:.2f} -> {window.gpu_fit_line()}')
        assert ran.frame <= budget and window.tier_steps == ('stream',) and not window.tier_drops
        values = window.picture_values()
        assert values['rescale'] == 'On · Double (Double Stream in place of Double Movie)'
        assert values['artifacts'] == 'Restore · compressed · luma by Double Stream'
        assert values['gpuFit'] == 'Auto · 1 step down'
        assert ' · luma restored by Double Stream for this GPU' in window.artifact_status
        assert any('Double Stream 2× · in place of Double Movie (too slow on this GPU)' in text
                   for text in window.processing_lines())
        assert not errors and not window.rca_failed and not window.doubler_failed
    finally:
        window.close()
        app.processEvents()


# ---------------------------------------------------------------- a GPU with room


@pytest.mark.skipif(not doubler.shipped('max'), reason='Double Max weights are not in this build')
def test_a_gpu_with_room_takes_double_max_and_keeps_it_only_while_it_has_room(tmp_path, monkeypatch):
    """Fit to this GPU's step up on the real GPU: Vulkan, a 1080p 24 fps clip shown at 3840x2160, Restore compressed
    video and Double Movie, the background warm-up on. After readings of the chain that fit, where Double Max's
    estimated frame leaves room, Double Max's programs are prepared behind the picture and it takes Double Movie's
    place: mpv loads another Double shader, the chain with it gets its own cache entry beside the chain's own, and
    the rows say so. A budget then forced where Double Max's frame has no room and Double Movie's chain still
    fits ends the step up by its own readings: Double Movie's shader is back, nothing is stepped down, and it is
    not taken again in the file. Double Movie's time swings with the GPU's clocks at light load (3.7 to 7.1 ms on the
    reference GPU), and so does the estimate: every reading that fits tries again, and the test waits for one
    whose estimate has room. Skips where the step up may not be taken (no matrix cores, the battery) or no
    reading's estimate leaves room; on the reference GPU that is a failure."""
    clip = make_clip('hd24', frames=48, fps=24)
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, 'vulkan', clip,
                                               saved={'display/refresh_sync': 'audio'}, warm=True)

    def doubles():
        return [Path(s).name for s in get('glsl-shaders') or [] if Path(s).name.startswith('double-')]

    try:
        window.restorer.setCurrentText('Restore · compressed video')     # by hand: a lossless clip's Auto is off
        window.set_picture({'rescale': True, 'artifacts': True})
        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, wintypes.UINT]
        assert user32.SetWindowPos(int(window.video.winId()), None, 0, 0, 3840, 2160, 0x0002 | 0x0004 | 0x0010)
        wait(lambda: window.scale_state is not None and window.scale_state.shown == (3840, 2160), 30,
             lambda: f'mpv to render at 3840×2160 ({window.scale_state})')
        wait(lambda: {'double', 'rca'} <= window.active_shaders and window.doubler_model == 'clean',
             shader_warmup.TIMEOUT + 60, lambda: f'Double Movie and Restore ({window.doubler_off} / '
                                                 f'{window.artifact_status})')
        why = window._tier_up_off()
        if why:
            assert not strict(), f'the step up may not be taken on the reference GPU: {why}'
            pytest.skip(f'the step up may not be taken on this PC: {why}')
        wait(lambda: window._tier_key is not None and qt.cache().get(window._tier_key) is not None,
             shader_warmup.TIMEOUT + 60, lambda: f'the first measurement ({window.tier_cost}, {window.gpu_fit_line()})')
        key, movie, budget = window._tier_key, qt.cache().get(window._tier_key), window.frame_budget()
        movie_file = window._tier_wants['double']
        expected = qt.up_frame(movie)
        print(f'\nvulkan at {window.video_fps:g} fps (budget {budget:.2f} ms): whole frame {movie.frame:.2f} ms, Double '
              f'Movie {movie.double:.2f} ms -> with Double Max {expected:.2f} ms expected')
        seen, tried = [expected], window._tier_up_try         # the estimate at each reading that fits

        def trying(cost, budget):
            seen.append(qt.up_frame(cost))
            return tried(cost, budget)
        monkeypatch.setattr(window, '_tier_up_try', trying)
        assert window.tier_steps == () and (window.tier_up or doubles() == [movie_file])
        # taken once two readings fitted, one's estimate has room and Double Max's programs are prepared
        # (requested behind the picture)
        deadline = time.monotonic() + shader_warmup.TIMEOUT + 120
        wait(lambda: (window.doubler_up and window.doubler_model == 'max') or time.monotonic() > deadline,
             shader_warmup.TIMEOUT + 130, 'the step up, or the time for it')
        if not window.doubler_up:
            reason = (f"Double Max's expected frame left no room in {budget:.2f} ms at any of {len(seen)} readings "
                      f'({min(seen):.2f} to {max(seen):.2f} ms; tier_up {window.tier_up}, pending '
                      f'{window._doubler_pending("max")}, held {window._tier_held()!r}, {window.gpu_fit_line()})')
            assert not strict(), reason
            pytest.skip(reason)
        assert window.doubler_asked == 'clean' and window.tier_steps == () and window._tier_key == key
        up = window._tier_up_key
        assert up is not None and up != key
        wait(lambda: qt.cache().get(up) is not None, shader_warmup.TIMEOUT + 60,
             lambda: f"a reading of the chain with Double Max ({window.tier_cost}, held {window._tier_held()!r}, "
                     f'{window.gpu_fit_line()})')
        ran = qt.cache().get(up)
        print(f'Double Max in its place: whole frame {ran.frame:.2f} ms, Double Max {ran.double:.2f} ms '
              f'-> {window.gpu_fit_line()}')
        assert ran.double > movie.double and qt.room(ran.frame, budget)       # Double Max's own passes were read
        assert qt.cache().get(key).double < ran.double                        # the chain's entry is Double Movie's
        assert qt.cache().entries[up]['stepped'] == list(qt.UP_STEPS)
        loaded = doubles()
        assert len(loaded) == 1 and loaded != [movie_file], (loaded, movie_file)
        values = window.picture_values()
        assert values['rescale'] == 'On · Double (Double Max in place of Double Movie)'
        assert values['gpuFit'] == 'Auto · 1 step up'
        assert window.gpu_fit_line().startswith('Double Max in place of Double Movie · ')
        assert any('Double Max 2× · in place of Double Movie (this GPU has room)' in text
                   for text in window.processing_lines())
        assert not window.tier_drops and not errors and not window.doubler_failed
        # a budget Double Movie's chain fits and Double Max's frame has no room in (qt.room: NOISE above it), as far
        # from both as it can be: the geometric mean of the two limits, which leaves each the same share of swing
        forced = (movie.frame * ran.frame * (1 + qt.NOISE)) ** 0.5
        assert movie.frame < forced and not qt.room(ran.frame, forced), (movie.frame, forced, ran.frame)
        monkeypatch.setattr(window, 'frame_budget', lambda *args, **kwargs: forced)
        wait(lambda: not window.tier_up and window.doubler_model == 'clean', 60,
             lambda: f'the step up to end ({window.tier_cost}, {window.gpu_fit_line()})')
        wait(lambda: doubles() == [movie_file], shader_warmup.TIMEOUT + 60, "Double Movie's shader again")
        fitted = len(seen)          # more readings: Double Movie's chain fits them, and no second try
        wait(lambda: len(seen) >= fitted + qt.SLOW_READINGS, 30, "readings of Double Movie's chain that fit")
        assert up in window._tier_up_tried and not window.tier_up and window.doubler_model == 'clean'
        assert window.tier_steps == () and window.picture_values()['rescale'] == 'On · Double'
        assert not qt.room(qt.cache().get(up).frame, forced)         # the readings that ended it are its entry
        assert not errors and not window.doubler_failed and not window.rca_failed
    finally:
        window.close()
        app.processEvents()
