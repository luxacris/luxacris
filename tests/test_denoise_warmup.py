# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Denoise's first use: its GPU programs are compiled in the background (luxacris.shader_warmup). On
Direct3D 11, where the first compile would stop the picture for about 24 s, Denoise is off while
they compile, says so in its row, the status, the I overlay and on the picture, and turns on once
they are cached; on Vulkan (1-4 s) it applies at once. While it is on, the common sizes are
prepared after launch. mpv is faked (routine tier)."""
from pathlib import Path
import time

import pytest
from PySide6.QtWidgets import QApplication

from luxacris import denoise as dnz
from luxacris import shader_warmup
from luxacris.shader_forms import BEFORE_GRAIN_SUFFIX
from test_d3d11_first_frame import change, playing, started
from test_shader_warmup import SDR_TARGET, FakeMpv, player, warmup  # noqa: F401

JOB = (shader_warmup.DenoiseClass(1280, 720, 8, (2, 2), 'medium'), (('fmt', 'yuv420p'),) + shader_warmup.SDR)


def denoise_shaders(window):
    return [Path(s).name for s in window.props['glsl-shaders'] if Path(s).name.startswith('denoise-')]


def denoise_on(window, context):
    window.set_picture({'denoise': True, 'artifacts': False, 'deband': False})
    started(window, context)


def test_denoise_jobs_are_the_players_own_shader(tmp_path):
    """The pass text depends on the exact size, bit depth, chroma layout and strength, so a job is
    all of these; its shader is the player's file, named before it is written."""
    fmt = dnz.video_format({'w': 1280, 'h': 720, 'pixelformat': 'nv12'})
    cls = shader_warmup.denoise_class(fmt, 'medium')
    assert cls == JOB[0] and cls.format == dnz.VideoFormat(1280, 720, 8, (2, 2))
    assert shader_warmup.denoise_class(fmt, None) is None
    assert shader_warmup.denoise_class(dnz.video_format({'w': 64, 'h': 64, 'pixelformat': 'yuv444p'}), 'medium') is None
    path = dnz.shader_path(cls.format, 'medium', tmp_path)
    assert not path.exists()
    assert dnz.shader_file(cls.format, 'medium', tmp_path) == path and path.is_file()
    assert dnz.shader_path(dnz.VideoFormat(1280, 718, 8, (2, 2)), 'medium', tmp_path) != path
    # After launch: SDR 1080p 8 and 10 bit, as the hardware decoder hands them over
    assert shader_warmup.denoise_prewarm() == (
        (shader_warmup.DenoiseClass(1920, 1080, 8, (2, 2), 'medium'), (('fmt', 'nv12'),) + shader_warmup.SDR),
        (shader_warmup.DenoiseClass(1920, 1080, 10, (2, 2), 'medium'), (('fmt', 'p010'),) + shader_warmup.SDR))


def test_the_warm_up_compiles_a_denoise_job(warmup, tmp_path):
    w = warmup()
    cls = JOB[0]
    w.request(JOB, prewarm=())
    mpv = FakeMpv.instances[0]
    mpv.ready.emit()
    shader = Path(mpv.props['glsl-shaders'][-1])
    assert shader == dnz.shader_path(cls.format, 'medium', tmp_path / 'shaders') and shader.is_file()
    assert Path(mpv.commands[0][1]).read_bytes().startswith(b'YUV4MPEG2 W1280 H720 ')    # its own size
    names = [line[len('//!DESC '):] for line in shader.read_text(encoding='utf-8').splitlines()
             if line.startswith('//!DESC ' + dnz.PASS_PREFIX)]
    assert len(names) == 8 and w.expected == set(names)
    w._poll()
    mpv.rendered(names[:4])                         # luma only so far
    assert w.current == JOB and not w.results
    w._poll()
    mpv.rendered(names + ['scale'])
    assert w.results == [(JOB, True)] and w.is_warm(JOB)
    assert warmup().is_warm(JOB)                    # recorded for the next session
    assert not w.is_warm((shader_warmup.DenoiseClass(1280, 720, 10, (2, 2), 'medium'), JOB[1]))


def test_on_direct3d_11_denoise_waits_for_its_programs(player):
    from luxacris.app import PREPARING
    window, warm = player, player.rca_warmup
    denoise_on(window, 'd3d11')
    job = window._denoise_job()
    assert job == (shader_warmup.DenoiseClass(1280, 720, 8, (2, 2), 'medium'), job[1]) and job[1][0] == ('fmt', 'yuv420p')
    assert denoise_shaders(window) == [] and warm.requested[-1] == job
    assert window.picture_values()['denoise'] == PREPARING
    assert window.denoise_status == ('Noise reduction off · Denoise · keeps grain once it is prepared for this '
                                     'GPU (one time)')
    assert window.picture_state()['denoiseStatus'] == window.denoise_status
    assert window.preparing() == ['Denoise']
    assert 'Preparing for this GPU (one time): Denoise · off until ready' in window.processing_lines()
    assert window.osd == ['Preparing Denoise for this GPU (one time) · it turns on when ready']
    # Another job finishing changes nothing; this one turns Denoise on, and the picture says so
    window._rca_warmed((shader_warmup.DenoiseClass(1920, 1080, 8, (2, 2), 'medium'), job[1]), True)
    assert denoise_shaders(window) == []
    warm.warm = True
    window._rca_warmed(job, True)
    assert denoise_shaders(window)[0].startswith('denoise-1280x720-8bit-22-medium-')
    assert window.picture_values()['denoise'] == 'Denoise · keeps grain'
    assert window.denoise_status.startswith('Denoise · keeps grain ·') and window.preparing() == []
    assert window.osd[-1] == 'Denoise is ready and on' and len(window.osd) == 2
    # Once it runs it keeps running, though another session's record no longer says it is cached
    warm.warm = False
    window.apply_picture()
    assert denoise_shaders(window) and not window._denoise_wait


@pytest.mark.parametrize('label,temporal,mode', [('Denoise · keeps grain', True, 'medium-temporal'),
                                                  ('Denoise · removes grain', True, 'strong-temporal'),
                                                  ('Denoise · removes grain', False, 'strong')])
def test_while_it_is_prepared_the_status_names_the_strength_as_the_menu_does(player, label, temporal, mode):
    # Each strength and Temporal is its own background preparation, and the status names it as the menu
    # row does (the strength's label, then ' · temporal').
    window = player
    window.set_picture({'denoise': True, 'denoiser': label, 'denoiseTemporal': temporal, 'artifacts': False,
                        'deband': False})
    started(window, 'd3d11')
    assert window._denoise_wait
    named = label + (' · temporal' if temporal else '')
    assert window.denoise_status == (f'Noise reduction off · {named} once it is prepared for this GPU '
                                     '(one time)')
    assert window._denoise_job()[0].strength == mode


def test_denoise_applied_before_the_renderer_is_known_waits_once_it_is_direct3d_11(player):
    """The video's format can arrive before mpv names its renderer: Denoise then goes on at once, and
    when the renderer turns out to be Direct3D 11 it waits for its programs like any other start."""
    window, warm = player, player.rca_warmup
    window.set_picture({'denoise': True, 'artifacts': False, 'deband': False})
    window.osd = []
    window.show_text = lambda text, ms=2000: window.osd.append(text)
    window.loaded = True
    playing(window, 1280, 720, 'yuv420p', 'C:/videos/talk.mkv')
    assert denoise_shaders(window) and window.render_api() is None
    change(window, 'current-gpu-context', 'd3d11')
    assert denoise_shaders(window) == [] and warm.requested[-1] == window._denoise_job()
    assert window.preparing() == ['Denoise']
    warm.warm = True
    window._rca_warmed(window._denoise_job(), True)
    assert denoise_shaders(window) and window.preparing() == []


def test_on_vulkan_denoise_applies_at_once(player):
    """Vulkan compiles it in 1-4 s, about what a warm-up takes: it applies at once."""
    window = player
    denoise_on(window, 'winvk')
    assert denoise_shaders(window) and not window._denoise_wait
    assert window.osd == [] and not window.preparing()


def test_compare_has_nothing_waiting_and_a_failed_preparation_says_so(player):
    from luxacris import shader_warmup as sw
    window, warm = player, player.rca_warmup
    denoise_on(window, 'd3d11')
    window.compare.click()
    assert window.preparing() == [] and window.denoise_status == 'Noise reduction off'
    window.compare.click()
    assert window.preparing() == ['Denoise']
    job = window._denoise_job()
    warm.warm = True                    # the real warm-up records a failed job as finished too
    window._rca_warmed(job, False, sw.TIMED_OUT)
    assert denoise_shaders(window) and window.preparing() == []
    assert window.osd[-1] == 'Denoise is on, prepared by the player itself (background preparation failed: timed out)'


def test_denoise_and_restore_wait_together(player):
    window = player
    window.set_picture({'denoise': True, 'restorer': 'Restore · detail-preserving', 'deband': False})
    started(window, 'd3d11')
    assert window.preparing() == ['Denoise', 'Restore']
    assert window.osd[-1] == 'Preparing Denoise and Restore for this GPU (one time) · they turn on when ready'


def test_three_plugins_waiting_are_named_in_one_line_each_time(player):
    """Three names read as a list ("A, B and C"), when they start waiting and when they turn on."""
    window, warm = player, player.rca_warmup
    window.set_picture({'denoise': True, 'restorer': 'Restore · detail-preserving',
                        'debander': 'Deband · detail-preserving'})
    started(window, 'd3d11')
    assert window.preparing() == ['Denoise', 'Restore', 'Deband']
    assert window.osd[-1] == ('Preparing Denoise, Restore and Deband for this GPU (one time) · '
                              'they turn on when ready')
    warm.warm = True
    window._rca_warmed(window._denoise_job(), True)
    assert window.preparing() == [] and window.osd[-1] == 'Denoise, Restore and Deband are ready and on'


def test_denoise_is_prewarmed_after_launch_while_it_is_on(player, monkeypatch):
    window, warm = player, player.rca_warmup
    asked = []
    monkeypatch.setattr(warm, 'request', lambda job=None, prewarm=None, behind=False: asked.append((prewarm, behind)))
    monkeypatch.setattr(window, 'isVisible', lambda: True)
    monkeypatch.setattr(shader_warmup, 'RcaWarmup', lambda host, **options: warm)

    def prewarmed():
        asked.clear()
        window.enable_rca_warmup(delay_ms=0)
        for _ in range(3):
            QApplication.processEvents()      # the launch timer (0 ms)
        return [(p, behind) for p, behind in asked if p and isinstance(p[0][0], shader_warmup.DenoiseClass)]
    assert prewarmed() == []                  # off by default
    window.set_picture({'denoise': True})
    assert prewarmed() == [(shader_warmup.denoise_prewarm('medium'), True)]
    window.set_picture({'denoiser': 'Denoise · removes grain'})
    assert prewarmed() == [(shader_warmup.denoise_prewarm('strong'), True)]


def test_a_real_warm_up_job_for_the_players_video(warmup, tmp_path):
    """The job the player asks for runs in the real warm-up queue ahead of the common jobs."""
    w = warmup()
    w.target = shader_warmup.target(SDR_TARGET)
    w.request()
    common = w.current
    w.request(JOB, prewarm=())
    assert w.current == JOB and w.queue[0] == common


@pytest.mark.integration
@pytest.mark.serial                     # times the picture against the wall clock
def test_on_direct3d_11_the_picture_never_stops_for_denoise(tmp_path, monkeypatch):
    """Real mpv on Direct3D 11, an empty private shader cache: the player shows frames while Denoise
    compiles in the background (no gap longer than STALL_S), and it runs once warm, its programs found
    in the cache. Restore and Deband the same way: test_d3d11_first_frame.py. Denoise first changes
    none of their programs (measured)."""
    from PySide6.QtCore import QSettings
    from luxacris.app import PlayerWindow
    import luxacris.backend
    from test_rca_player import make_clip
    STALL_S = 3.0
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    monkeypatch.setattr(shader_warmup, 'PREWARM', ())
    monkeypatch.setattr(shader_warmup, 'deband_prewarm', lambda *_: ())
    monkeypatch.setattr(shader_warmup, 'denoise_prewarm', lambda *_: ())
    monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')
    clip = tmp_path / 'blocks.y4m'
    make_clip(clip, 640, 360, 8, frames=48)
    window = PlayerWindow(str(clip), settings=QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat))
    responses = {}
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.resize(1280, 800)
    window.show()
    window.set_picture({'denoise': True, 'artifacts': False, 'deband': False, 'rescale': False})  # Denoise alone
    window.enable_rca_warmup(delay_ms=0)

    def wait(condition, seconds):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        return condition()

    def query(prop):
        r = window.backend.command('get_property', prop)
        wait(lambda: r in responses, 5)
        return (responses.get(r) or {}).get('data')

    try:
        assert wait(lambda: window.backend.connected, 20), window.backend.last_log
        window.backend.set('loop-file', 'inf')
        assert wait(lambda: window.preparing() == ['Denoise'], 30), (window.preparing(), window.denoise_status)
        assert window.render_api() == 'd3d11'
        t0 = last = time.monotonic()
        end, frame, gaps, changes = t0 + 3 * shader_warmup.TIMEOUT, None, [], 0
        while window.preparing() and time.monotonic() < end:
            number = query('estimated-frame-number')
            now = time.monotonic()
            if number is not None and number != frame:
                if frame is not None and now - last > 1.0:
                    gaps.append((round(last - t0, 1), round(now - last, 1), window.preparing()))
                changes += frame is not None
                frame, last = number, now
            wait(lambda: False, 0.1)
        assert not window.preparing(), window.denoise_status
        elapsed, tail = time.monotonic() - t0, time.monotonic() - last
        assert frame is not None, 'estimated-frame-number never answered'
        assert tail < STALL_S, f'the picture stopped {tail:.1f} s before Denoise was prepared'
        assert changes >= max(3, int(elapsed / 2)), f'{changes} new frames in {elapsed:.1f} s'
        assert all(gap < STALL_S for _, gap, _ in gaps), f'the picture stopped while Denoise compiled: {gaps}'
        assert wait(lambda: 'denoise' in window.active_shaders, 10), window.active_shaders

        def ran():
            fresh = [p.get('desc', '') for p in (query('vo-passes') or {}).get('fresh', [])]
            return any(d.startswith(dnz.PASS_PREFIX) for d in fresh)
        start = time.monotonic()
        assert wait(ran, 20)
        assert time.monotonic() - start < 5, 'Denoise compiled in the player despite the warm-up'
        print(f'prepared in {elapsed:.1f} s, {changes} new frames, longest gap '
              f'{max([g for _, g, _ in gaps], default=0):.1f} s')
    finally:
        window.close()
        app.processEvents()


def test_where_the_build_has_the_stages_before_the_grain_denoise_restore_and_deband_run_there(player, monkeypatch):
    """config.GRAIN_AFTER_PATCH: the same three shaders, in the same order, moved before the film grain
    (shader_forms.before_grain_file); what each says stays the same. Another build runs them as before."""
    from luxacris import mpv_build, shader_forms
    from luxacris.config import GRAIN_AFTER_PATCH
    window = player
    window.rca_warmup.warm = True
    monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: False)
    window.set_picture({'denoise': True, 'restorer': 'Restore · detail-preserving',
                        'debander': 'Deband · detail-preserving', 'deband': True})
    started(window, 'winvk')

    def ours():
        return [Path(s) for s in window.props['glsl-shaders'] if Path(s).name.startswith(('denoise-', 'rca-', 'pmp-'))]
    plain, said = ours(), (window.denoise_status, window.artifact_status, window.deband_status)
    assert len(plain) == 3 and not any(p.name.endswith(f'{BEFORE_GRAIN_SUFFIX}.glsl') for p in plain)
    monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: prefix == GRAIN_AFTER_PATCH)
    window.apply_picture()
    assert ours() == [shader_forms.before_grain_path(p) for p in plain]
    assert all('//!HOOK LUMA_PREGRAIN' in p.read_text(encoding='utf-8') for p in ours())
    assert (window.denoise_status, window.artifact_status, window.deband_status) == said
    assert window._deband_running_preset() == 'quality'
