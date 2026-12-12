# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Your shaders (luxacris.user_shaders, design 11.32) against real mpv on Vulkan and Direct3D 11: the check on
this GPU (luxacris.user_shader_check) passes the test shaders that run, measures their first frame and their
time a frame (one that runs only where the picture is shown smaller at 2160p shown at 1080p), and keeps off a
shader that does not compile, one that mpv cannot read and one over the time limit a frame; in a player, each
placement runs where it says, a doubler takes Double's place, and a shader that fails in the player is named
and turned off. Run with LUXACRIS_INTEGRATION=1 (the numbers with
-s); windows stay off-screen and never take focus."""
import os
import time
from pathlib import Path

import pytest

from conftest import styled_app
from luxacris import user_shaders as us

pytestmark = pytest.mark.integration
FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'user_shaders'
HEAVY_STATEMENTS = int(os.environ.get('LUXACRIS_HEAVY_STATEMENTS', '3000'))


def wait(app, condition, seconds, holds=3):
    """True once `condition` held on `holds` samples in a row within `seconds`. What the loop saw decides:
    no fresh sample after it (mpv's pass list can change for a frame while shaders are swapped, so a fresh
    sample could read a transient list as a failure)."""
    end = time.monotonic() + seconds
    held = 0
    while True:
        held = held + 1 if condition() else 0
        if held >= holds:
            return True
        if time.monotonic() >= end:
            return False
        app.processEvents()
        time.sleep(0.01)


def heavy_text(statements=HEAVY_STATEMENTS):
    """A test shader that compiles slowly and runs fast: a long run of arithmetic behind a branch that is
    never taken (no picture is narrower than 0), so the compiler sees all of it and the GPU none."""
    lines = ['// A test shader for the Your shaders tests: slow to compile, fast to run (generated).',
             '//!HOOK MAIN', '//!BIND HOOKED', '//!DESC test heavy', '', 'vec4 hook()', '{',
             '    vec4 color = HOOKED_texOff(0);', '    if (HOOKED_size.x < 0.0) {', '        vec4 a = color;']
    lines += [f'        a = sin(a * {1 + i * 1e-4:.4f} + vec4({i % 97 * 0.01:.2f})) * cos(a.yzwx + {i * 1e-3:.3f});'
              for i in range(statements)]
    lines += ['        color = a;', '    }', '    return color;', '}', '']
    return '\n'.join(lines)


def check(app, texts, folder, api):
    """{name: (api seen, Verdict)} of the check of each {name: text} on `api` (asked explicitly)."""
    from luxacris.user_shader_check import ShaderCheck
    checker = ShaderCheck(None, folder=folder)
    results = {}
    checker.done.connect(lambda key, seen, verdict: results.__setitem__(key, (seen, verdict)))
    keys = {}
    for name, text in texts.items():
        keys[name] = us.content_key(text)
        checker.request(keys[name], text, api)
    try:
        assert wait(app, lambda: len(results) == len(texts), 120 * len(texts)), results
    finally:
        checker.stop()
    return {name: results[key] for name, key in keys.items()}


def said(verdict):
    """A verdict as plain ASCII (a cp1252 console prints it under -s)."""
    why = verdict.why.replace('→', '->').replace('·', '-').replace('×', 'x')
    return (f'ok={verdict.ok} first frame {verdict.compile_s} s (cold {verdict.cold_s} s), '
            f'{verdict.frame_ms} ms a frame - {why}').encode('ascii', 'replace').decode()


@pytest.mark.serial
@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_the_check_on_this_gpu(api, tmp_path, monkeypatch):
    import luxacris.backend
    app = styled_app()
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)           # the check asks for its renderer itself
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')     # cold: a first compile
    names = ['identity.glsl', 'tint.glsl', 'output_tint.glsl', 'scaled_tint.glsl', 'double.glsl', 'chroma.glsl',
             'broken.glsl', 'slow.glsl', 'strength.glsl', 'smaller_tint.glsl']
    texts = {name: (FIXTURES / name).read_text(encoding='utf-8') for name in names}
    texts['heavy'] = heavy_text()
    texts['never'] = texts['tint.glsl'].replace('//!DESC test tint', '//!DESC test never\n//!WHEN 0')
    # a value set in the Your shaders window: the text that runs carries it as its default
    texts['strength 0.8'] = us.with_values(*us.read(FIXTURES / 'strength.glsl'), {'strength': '0.8'})[0]
    results = check(app, texts, tmp_path / 'check', api)
    for name, (seen, verdict) in results.items():
        print(f'\n{api} {name}: ran on {seen or "?"}: {said(verdict)}')
    for name in ('identity.glsl', 'tint.glsl', 'output_tint.glsl', 'scaled_tint.glsl', 'double.glsl', 'chroma.glsl',
                 'heavy', 'strength.glsl', 'strength 0.8', 'smaller_tint.glsl'):
        seen, verdict = results[name]
        assert seen == api and verdict.ok and not verdict.why, (name, verdict)
        assert None not in (verdict.compile_s, verdict.cold_s, verdict.frame_ms), (name, verdict)
        assert verdict.compile_s <= us.COMPILE_LIMIT_S[api] and verdict.frame_ms <= us.FRAME_LIMIT_MS
        # judged at 1080p shown at 2160p, but the one whose passes run only where the picture is shown smaller
        size = '2160p → 1080p' if name == 'smaller_tint.glsl' else '1080p → 2160p'
        assert verdict.size == size, (name, verdict)
    # passes that run at neither size: on, not measured
    never = results['never'][1]
    assert never.ok and never.size == '' and never.frame_ms is None and never.why.endswith('were not measured'), never
    assert never.compile_s is None and never.cold_s is None, never      # mpv's own load times: not said
    # the heavy one: its compile is slow the first time only; the load judged finds it in mpv's cache.
    # Both renderers: the cached load is faster than the cold one. At least twice as fast only on
    # Direct3D 11: on Vulkan the driver keeps compiled pipelines of its own across runs, so after the
    # first run on a machine the cold load is fast too (measured 3.95 s first, 0.88 s after; cached 0.27-0.31 s).
    heavy = results['heavy'][1]
    assert 0 < heavy.compile_s < heavy.cold_s, heavy
    if api == 'd3d11':
        assert heavy.cold_s > 2 * heavy.compile_s, heavy
    broken = results['broken.glsl'][1]
    assert not broken.ok and broken.why.startswith('it does not compile on this GPU'), broken
    slow = results['slow.glsl'][1]
    assert not slow.ok and 'ms a frame on this GPU' in slow.why and slow.frame_ms > us.FRAME_LIMIT_MS, slow


def _clip(path, w=640, h=360, frames=8):
    row = bytes(60 + x * 175 // w for x in range(w))
    with path.open('wb') as f:
        f.write(f'YUV4MPEG2 W{w} H{h} F4:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(frames):
            f.write(b'FRAME\n' + row * h + bytes([128]) * (w * h // 2))


@pytest.mark.serial
@pytest.mark.parametrize('sync_off', [True, False], ids=['sync-off', 'sync-on'])
@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_in_the_player(api, sync_off, tmp_path, monkeypatch):
    """A real player, Sync video to the display off and at its default (on): the four placements run in their
    order (a doubler in Double's place, gated where Double would run), a new shader is checked on this GPU and
    then runs, and one that fails to compile in the player is named, off with mpv's reason, while the others keep
    running."""
    from PySide6.QtCore import QSettings
    from luxacris import app as player
    from conftest import use_your_shaders
    app = styled_app()
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    monkeypatch.setattr('luxacris.player_shaders.SHADER_CACHE', tmp_path / 'shaders')
    clip = tmp_path / 'ramp.y4m'
    _clip(clip)
    settings = QSettings(str(tmp_path / 's.ini'), QSettings.Format.IniFormat)
    for key in ('deband', 'artifacts', 'denoise'):      # Rescale and your shaders alone
        settings.setValue(key, False)
    if sync_off:        # one render per new frame; at the default the output stage runs in libplacebo's frame mixing
        settings.setValue('display/refresh_sync', 'audio')
    window = player.PlayerWindow(str(clip), settings=settings)
    model = window.your_shaders
    model.folder = tmp_path / 'yours'
    responses, errors = {}, []
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.resize(1500, 1000)
    window.show()

    def until(cond, timeout=30, what=lambda: ''):
        if not wait(app, cond, timeout):
            raise AssertionError(f'Timed out: {what()} {errors or window.backend.last_log[-2000:]}')

    def query(prop):
        req = window.backend.command('get_property', prop)
        until(lambda: req in responses)
        return responses[req].get('data')

    def descs():
        # a new frame's passes; under display sync the output stage runs at each refresh in libplacebo's frame
        # mixing, which mpv lists as `redraw` (without it, that list is a past render's)
        found = query('vo-passes') or {}
        return [p['desc'] for kind in (('fresh',) if sync_off else ('fresh', 'redraw')) for p in found.get(kind, [])]

    def mine(names):
        return [d for d in names if d.startswith('test ')]

    try:
        until(lambda: window.loaded and window.position > 0.3 or bool(errors))
        assert window.loaded, errors
        assert query('video-sync') == ('audio' if sync_off else 'display-resample')
        window.backend.set('loop-file', 'inf')
        until(lambda: window.scale_state is not None, 10)
        assert min(s / c for s, c in zip(window.scale_state.shown, window.scale_state.source)) > 1.6, window.scale_state
        use_your_shaders(window, *(FIXTURES / n for n in ('output_tint.glsl', 'scaled_tint.glsl', 'double.glsl',
                                                           'tint.glsl')))
        # libplacebo runs hook points in their own order (LUMA before MAIN), so the doubler (LUMA) comes
        # before the Source tint (MAIN); each comes where its stage puts it among the player's passes on
        # its own hook point: the tint before Upscale (MAIN), the scaled tint after mpv's scalers and
        # Upscale, the output tint before the dithering
        order = ['test doubler', 'test tint', 'test scaled tint', 'test output tint']
        until(lambda: mine(descs()) == order, 60, descs)
        names = descs()
        at = {d: names.index(d) for d in names}
        upscale = [i for d, i in at.items() if d.startswith('luxacris upscale')]
        assert upscale and at['test tint'] < min(upscale) < max(upscale) < at['test scaled tint'], names
        # the dithering: libplacebo's, or Dither's error diffusion where Auto runs it
        assert at['test output tint'] < at[next(d for d in names if d.startswith(('dithering', 'luxacris dither')))], names
        assert not any(d.startswith('DBL ') for d in names) and 'double' not in window.active_shaders
        assert 'double.glsl (your doubler)' in window.picture_stages()['upscaling'].line
        # a new shader: checked on this GPU (its own off-screen mpv), then it runs at its placement
        refused = model.add([FIXTURES / 'identity.glsl'])
        assert refused == [] and model.states[-1].why == us.CHECKING
        until(lambda: 'test identity' in descs(), 90, lambda: (model.states[-1].line(), descs()))
        assert mine(descs())[:3] == ['test doubler', 'test tint', 'test identity']   # MAIN: in list order
        # a shader that fails in the player (passed here as if checked): named, off with mpv's reason
        use_your_shaders(window, *(e.path for e in model.entries), FIXTURES / 'broken.glsl')
        until(lambda: model.entries[-1].off.startswith('failed on this GPU'), 60,
              lambda: [e.off for e in model.entries])
        print(f'\n{api}: blamed: ' + model.entries[-1].off.encode('ascii', 'replace').decode())
        assert 'undefined_name_here' in model.entries[-1].off       # the compiler's own error line
        until(lambda: mine(descs()) == ['test doubler', 'test tint', 'test identity'] + order[2:], 60, descs)
        assert [e.off for e in model.entries[:-1]] == [''] * (len(model.entries) - 1)
        assert not (window.dither_failed or window.downscale_failed or window.upscale_failed)
        assert not errors
    finally:
        window.close()
        app.processEvents()
