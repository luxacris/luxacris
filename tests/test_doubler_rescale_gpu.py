# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Rescale's default policy on the GPU (LUXACRIS_INTEGRATION=1): which passes actually run.

A real player with the default settings' Rescale (on, the default bands) in one off-screen,
non-activating window (conftest): video-crop sets the source rectangle, so the one window shows it
enlarged about 1.8x (Double, then Downscale), about 3x (Double, then Upscale) and as a 2.39:1 crop
at about 2x, whose whole frame does not grow by 1.6x (Double still runs: its gate measures the crop,
NATIVE_CROPPED). The passes that ran agree with the Rescale row each time.

The doubler's gate itself (doubler.runs_when) is pinned on both APIs with a one-pass probe shader:
the crop, and a 90° rotation (OUTPUT and NATIVE_CROPPED in the source's orientation).
"""
import time

import pytest

from luxacris import doubler, picture_status as ps
from test_picture_status_mpv import mpv, W, H  # noqa: F401 (the bare-mpv fixture)

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not doubler.shipped('clean'), reason='Double Movie weights are not in this build')]


def _probe(path, desc, when):
    path.write_text('\n'.join(['//!HOOK LUMA', f'//!DESC {desc}', f'//!WHEN {when}', '//!BIND HOOKED', '',
                               'vec4 hook() { return HOOKED_tex(HOOKED_pos); }', '']), encoding='utf-8')
    return str(path)


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_the_doubler_gate_measures_the_crop_on_both_apis(api, monkeypatch, tmp_path, request):
    """runs_when() in a LUMA hook: a 1280x720 frame cropped to its middle 640x360 and shown at
    1280x720 is 2x (the gate opens, though the whole frame is shown 1:1); uncropped, it stays shut;
    rotated 90° and shown 1:1, it stays shut on both axes."""
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    player = request.getfixturevalue('mpv')
    player.backend.set('glsl-shaders', [_probe(tmp_path / 'gate.glsl', 'PROBE gate', doubler.runs_when())])
    seen = {}
    for name, crop, rotate, size in (('whole', '', 0, (W, H)), ('crop', f'{W // 2}x{H // 2}+{W // 4}+{H // 4}', 0, (W, H)),
                                     ('rotated', '', 90, (H, W))):
        player.backend.set('video-crop', crop)
        player.backend.set('video-rotate', rotate)
        player.resize(*size)
        scale, passes = player.state()
        seen[name] = ('PROBE gate' in passes, scale.doubles_by(doubler.ACTIVATE), scale)
    assert seen['whole'][:2] == (False, False), seen
    assert seen['crop'][:2] == (True, True) and seen['crop'][2].plane == (W, H), seen
    assert seen['rotated'][:2] == (False, False), seen


def test_the_default_policy_runs_double_then_downscale_or_upscale(tmp_path, monkeypatch):
    """Default settings' Rescale on the default API (Vulkan: the doubler compiles in about a second;
    no warm-up here). Each step: the Rescale row and the passes mpv ran agree."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    app = QApplication.instance() or QApplication([])
    w, h = 1920, 1080
    clip = tmp_path / 'ramp.y4m'
    row = bytes(60 + x * 175 // w for x in range(w))
    with clip.open('wb') as f:
        f.write(f'YUV4MPEG2 W{w} H{h} F4:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(8):
            f.write(b'FRAME\n' + row * h + bytes([128]) * (w * h // 2))
    settings = QSettings(str(tmp_path / 's.ini'), QSettings.Format.IniFormat)
    for key in ('deband', 'artifacts', 'denoise'):      # Rescale's plugins alone
        settings.setValue(key, False)
    window = PlayerWindow(str(clip), settings=settings)
    assert window.rescale.isChecked() and window.rescale_policy.double_above == 1.6     # the defaults
    responses, errors = {}, []
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.show()

    def wait(cond, timeout=20, what=lambda: ''):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if cond():
                return
            time.sleep(0.02)
        raise AssertionError(f'Timed out: {what()} {errors or window.backend.last_log[-2000:]}')

    def query(prop):
        req = window.backend.command('get_property', prop)
        wait(lambda: req in responses)
        return responses[req].get('data')

    def descs():
        return [p['desc'] for p in (query('vo-passes') or {}).get('fresh', [])]

    def kinds(names):
        return {kind for kind, prefix in (('double', 'DBL '), ('upscale', 'luxacris upscale'),
                                          ('downscale', 'luxacris downscale')) if any(d.startswith(prefix) for d in names)}

    def even(v):
        return int(v) // 2 * 2

    def crop(cw, ch, expected):
        """Show the top-left cw x ch of the frame; wait for the player's state and for mpv's passes."""
        window.backend.set('video-crop', f'{cw}x{ch}+0+0')
        window.backend.command('seek', 0, 'absolute')
        wait(lambda: window.scale_state is not None and window.scale_state.source == (cw, ch)
             and window.scale_state.shown == ps.video_rect(query('osd-dimensions')), 20,
             lambda: (window.scale_state, query('video-out-params/crop-w')))
        match = expected if callable(expected) else lambda found: found == expected
        wait(lambda: match(kinds(descs())), 30, lambda: (window.scale_state, window.doubler_off, descs()))
        return window.scale_state, window.picture_values()['rescale']

    try:
        wait(lambda: window.loaded and window.position > 0.3 or bool(errors), 30)
        assert window.loaded, errors
        window.backend.set('loop-file', 'inf')
        wait(lambda: window.scale_state is not None, 10)
        rw, rh = window.scale_state.shown
        assert rw >= 960, window.scale_state          # room for a 3x enlargement of a 320-pixel crop
        # about 1.8x: Double, then Downscale to the window
        scale, value = crop(even(rw / 1.8), even(rh / 1.8), {'double', 'downscale'})
        ratio = min(s / c for s, c in zip(scale.shown, scale.source))
        assert 1.6 < ratio < 2 and value == 'On · Double → Downscale', (scale, value)
        # about 3x: Double, then Upscale
        scale, value = crop(even(rw / 3), even(rh / 3), {'double', 'upscale'})
        assert min(s / c for s, c in zip(scale.shown, scale.source)) > 2 and value == 'On · Double → Upscale', (scale, value)
        # a 2.39:1 crop at about 2x: the whole frame's height grows by less than 1.6x, Double runs all the same
        cw = even(rw / 2)
        scale, value = crop(cw, even(cw / 2.39), lambda found: 'double' in found and 'downscale' not in found)
        assert scale.shown[1] < 1.6 * h and scale.doubles and value.startswith('On · Double'), (scale, value)
        assert window.doubler_model == 'clean' and not errors
    finally:
        window.close()
        app.processEvents()
