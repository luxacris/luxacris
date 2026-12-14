# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Denoise's first use: its GPU programs are compiled in the background (luxacris.shader_warmup). On
Direct3D 11, where the first compile would stop the picture, Denoise is off while
they compile, says so in its row, the status, the I overlay and on the picture, and turns on once
they are cached. On Vulkan it applies at once. While it is on, the common sizes are
prepared after launch. mpv is faked (routine tier)."""
from pathlib import Path
import time

import pytest
from PySide6.QtWidgets import QApplication

from luxacris import denoise as dnz
from luxacris import matrix_cores, shader_warmup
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


def test_denoise_classes_distinguish_only_the_programs_that_change():
    from dataclasses import replace
    fmt = dnz.VideoFormat(1920, 1600, 10, (2, 1))
    for mode in dnz.STRENGTHS:
        plain = shader_warmup.denoise_class(fmt, mode)
        wide = shader_warmup.denoise_class(fmt, mode, full_vulkan=True)
        assert wide == replace(plain, vulkan=True) and len({wide, plain}) == 2
        compact = shader_warmup.denoise_class(fmt, mode, small=True, full_vulkan=True)
        assert compact == replace(plain, small=True)
        narrow = replace(fmt, height=1599)
        assert shader_warmup.denoise_class(narrow, mode, full_vulkan=True) == shader_warmup.denoise_class(narrow, mode)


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
    assert names and w.expected == set(names)
    w._poll()
    mpv.rendered(names[:-1])                       # one pass still missing
    assert w.current == JOB and not w.results
    w._poll()
    mpv.rendered(names + ['scale'])
    assert w.results == [(JOB, True)] and w.is_warm(JOB)
    assert warmup().is_warm(JOB)                    # recorded for the next session
    assert not w.is_warm((shader_warmup.DenoiseClass(1280, 720, 10, (2, 2), 'medium'), JOB[1]))


def test_pending_denoise_jobs_follow_the_renderer_through_failure_and_retry(warmup, tmp_path):
    from dataclasses import replace
    w = warmup()
    w.target = shader_warmup.target(SDR_TARGET, 'd3d11')
    cls, src = JOB
    small = replace(cls, small=True), src
    large = replace(cls, large=True), src
    w.admit = lambda *args: False
    w.request(small, prewarm=(JOB,))
    w.retarget_renderer('d3d11')
    assert w.queue == [large] and list(w.urgent.values()) == [large]
    w.admit = None
    w._next()
    mpv = FakeMpv.instances[-1]
    mpv.ready.emit()
    expected = dnz.shader_path(cls.format, cls.strength, tmp_path / 'shaders', large=True)
    assert w.current == large and Path(mpv.props['glsl-shaders'][-1]) == expected
    w._finish(False, shader_warmup.NO_FILE)
    assert w.ready(large) and not w.is_warm(large) and not w.ready(JOB)
    w.forget(large)
    assert not w.ready(large)
    w.request(large, prewarm=())
    mpv = FakeMpv.instances[-1]
    mpv.ready.emit()
    assert Path(mpv.props['glsl-shaders'][-1]) == expected
    w._poll()
    mpv.rendered(list(w.expected), context='d3d11')
    assert w.results == [(large, False), (large, True)] and w.is_warm(large) and not w.is_warm(JOB)


@pytest.mark.parametrize('running', [False, True])
def test_changing_renderer_replaces_an_inflight_denoise_job(warmup, monkeypatch, running):
    from dataclasses import replace
    w = warmup()
    if not running:
        monkeypatch.setattr(w, '_prepare', lambda: None)
    w.request(JOB, prewarm=())
    assert w.current == JOB and (w.backend is not None) == running
    large = replace(JOB[0], large=True), JOB[1]
    w.retarget_renderer('d3d11')
    assert w.current is None and w.queue == [large] and list(w.urgent.values()) == [large]


def test_common_denoise_jobs_use_the_answer_while_the_current_file_keeps_its_program(warmup, monkeypatch):
    from dataclasses import replace
    w = warmup()
    w.admit = lambda *args: False
    current = replace(JOB[0], small=True, width=3839, height=1599), JOB[1]
    common = replace(current[0], height=1600, strength='medium-temporal'), JOB[1]
    w.request(current, prewarm=(common,))
    gpu = matrix_cores.Device('GPU', 1, shared_memory=32768, workgroup_invocations=512, workgroup_size=(16, 32, 1))
    monkeypatch.setattr(matrix_cores, 'answered', lambda: gpu)
    w.retarget_renderer('vulkan')
    assert w.queue == [current, (replace(common[0], small=False, vulkan=True), common[1])]
    assert list(w.urgent.values()) == [current]


def test_queued_spatial_and_temporal_jobs_follow_the_renderer(warmup, monkeypatch):
    from dataclasses import replace
    gpu = matrix_cores.Device('GPU', 1, shared_memory=32768, workgroup_invocations=512, workgroup_size=(16, 32, 1))
    monkeypatch.setattr(matrix_cores, 'answered', lambda: gpu)
    w = warmup()
    w.admit = lambda *args: False
    cls, src = JOB
    cls = replace(cls, width=3840, height=1600)
    temporal = replace(cls, strength='strong-temporal')
    smaller = replace(temporal, height=1598)
    w.request((temporal, src), prewarm=((cls, src), (smaller, src)))
    for api, spatial_large, temporal_large in (('d3d11', True, True), ('vulkan', True, False), ('opengl', False, False)):
        w.retarget_renderer(api)
        full = api == 'vulkan'
        urgent = replace(temporal, large=temporal_large, vulkan=full), src
        assert w.queue == [urgent, (replace(cls, large=spatial_large, vulkan=full), src),
                           (replace(smaller, large=temporal_large), src)]
        assert list(w.urgent.values()) == [urgent]


def test_preparation_failure_applies_only_to_the_program_this_renderer_uses(player, warmup, monkeypatch):
    from dataclasses import replace
    from luxacris import gpu_prepare
    w = warmup()
    player.rca_warmup.warm = True
    monkeypatch.setattr(player.rca_warmup, 'stem', w.name, raising=False)
    denoise_on(player, 'd3d11')
    cls, src = player._denoise_job()
    assert cls.large and denoise_shaders(player)
    for other in (replace(cls, large=False), replace(cls, small=True, large=False)):
        player.prepared_failure(gpu_prepare.signature('denoise', other, src, w.name(other)), 'Denoise')
        assert denoise_shaders(player) and not player.denoise_failed
    player.prepared_failure(gpu_prepare.signature('denoise', cls, src, w.name(cls)), 'Denoise')
    assert not denoise_shaders(player) and player.denoise_failed


def test_on_direct3d_11_denoise_waits_for_its_programs(player):
    from luxacris.app import PREPARING
    window, warm = player, player.rca_warmup
    denoise_on(window, 'd3d11')
    job = window._denoise_job()
    assert job[0] == shader_warmup.DenoiseClass(1280, 720, 8, (2, 2), 'medium', large=True)
    assert job[1][0] == ('fmt', 'yuv420p')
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


@pytest.mark.parametrize('api,limit,small', [
    ('vulkan', None, True), ('vulkan', 0, True), ('vulkan', 32767, True), ('vulkan', 32768, False),
    ('vulkan', 65536, False), (None, 16384, True), (None, 32768, False), ('d3d11', None, False),
    ('opengl', None, False)])
def test_denoise_reads_only_the_available_device_answer(monkeypatch, api, limit, small):
    def unexpected(*args):
        pytest.fail('unexpected device query')
    monkeypatch.setattr(matrix_cores, 'device', unexpected)
    monkeypatch.setattr(matrix_cores, 'prefetch', unexpected)
    device = None if limit is None else matrix_cores.Device('GPU', 1, shared_memory=limit)
    monkeypatch.setattr(matrix_cores, 'answered', unexpected if api in ('d3d11', 'opengl') else lambda: device)
    assert shader_warmup.denoise_layout(api) == (small, api == 'd3d11', False)


@pytest.mark.parametrize('api,source,memory,invocations,size,small,wide', [
    ('vulkan', 'vulkan', 32768, 512, (16, 32, 1), False, True),
    ('vulkan', 'vulkan', 32767, 512, (16, 32, 1), True, False),
    ('vulkan', 'vulkan', 32768, 511, (16, 32, 1), False, False),
    ('vulkan', 'vulkan', 32768, 512, (15, 32, 1), False, False),
    ('vulkan', 'vulkan', 32768, 512, (16, 31, 1), False, False),
    ('vulkan', 'vulkan', 32768, 512, (16, 32, 0), False, False),
    ('vulkan', 'vulkan', 32768, 512, (), False, False),
    ('vulkan', 'dxgi', 32768, 512, (16, 32, 1), False, False),
    (None, 'vulkan', 32768, 512, (16, 32, 1), False, False)])
def test_vulkan_spatial_program_requires_all_device_limits(monkeypatch, api, source, memory, invocations, size, small, wide):
    gpu = matrix_cores.Device('GPU', 1, source=source, shared_memory=memory, workgroup_invocations=invocations,
                              workgroup_size=size)
    monkeypatch.setattr(matrix_cores, 'answered', lambda: gpu)
    for strength in dnz.STRENGTHS:
        assert shader_warmup.denoise_layout(api, strength=strength) == (small, wide and not strength.endswith('-temporal'), wide)


@pytest.mark.parametrize('capable', [False, True])
@pytest.mark.parametrize('requested,first', [('auto', 'd3d11'), ('d3d11', 'winvk')])
def test_the_reported_renderer_selects_denoise_without_a_warmer(player, monkeypatch, tmp_path, requested, first, capable):
    from luxacris import gpu_api
    from luxacris.shader_forms import before_grain_path
    monkeypatch.setattr(gpu_api, 'vulkan_problem', lambda: 'unavailable')
    gpu = matrix_cores.Device('GPU', 1, shared_memory=32768 if capable else 16384, workgroup_invocations=512,
                              workgroup_size=(16, 32, 1))
    monkeypatch.setattr(matrix_cores, 'answered', lambda: gpu)
    monkeypatch.setenv('LUXACRIS_GPU_API', requested)
    monkeypatch.setenv('LUXACRIS_SUBTITLES_AS_ON_SDR', '0')
    player.rca_warmup = None
    player.set_picture({'denoise': True, 'denoiseTemporal': True, 'artifacts': False, 'deband': False, 'rescale': False})
    player.loaded = True
    playing(player, 3839, 1599, 'yuv420p', 'C:/videos/talk.mkv')

    def name(mode, small, large, vulkan=False):
        path = dnz.shader_path(player.denoise_format, mode, tmp_path, small=small, large=large, vulkan=vulkan)
        return before_grain_path(path, player._grain_after()).name

    assert player.render_api() is None
    assert denoise_shaders(player) == [name('medium-temporal', requested == 'auto' and not capable, requested == 'd3d11')]
    for context in (first, 'win', 'd3d11', 'winvk'):
        change(player, 'current-gpu-context', context)
        small, large = context == 'winvk' and not capable, context == 'd3d11'
        vulkan = capable and context == 'winvk'
        wanted = name('medium-temporal', small, large, vulkan)
        assert denoise_shaders(player) == [wanted] and player._tier_denoise_key == wanted
        player.tier_steps = ('denoise_temporal',)
        player.apply_picture()
        spatial = name('medium', small, large or vulkan, vulkan)
        assert denoise_shaders(player) == [spatial] and player._tier_denoise_key == wanted
        player.tier_steps = ()
        player.apply_picture()


@pytest.mark.parametrize('height,wide', [(1598, False), (1599, True)])
def test_the_default_renderer_starts_with_the_ready_spatial_program(player, monkeypatch, tmp_path, height, wide):
    from luxacris.shader_forms import before_grain_path
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    gpu = matrix_cores.Device('GPU', 1, shared_memory=32768, workgroup_invocations=512, workgroup_size=(16, 32, 1))
    monkeypatch.setattr(matrix_cores, 'answered', lambda: gpu)
    player.rca_warmup = None
    player.set_picture({'denoise': True, 'artifacts': False, 'deband': False, 'rescale': False})
    player.loaded = True
    playing(player, 3839, height, 'yuv420p', 'C:/videos/talk.mkv')
    assert player.render_api() is None
    for context in (None, 'winvk', 'd3d11'):
        if context:
            change(player, 'current-gpu-context', context)
        path = dnz.shader_path(player.denoise_format, 'medium', tmp_path, large=True, vulkan=wide and context != 'd3d11')
        assert denoise_shaders(player) == [before_grain_path(path, player._grain_after()).name]


def test_a_pending_probe_keeps_this_files_temporal_program(player, monkeypatch, tmp_path):
    window = player
    monkeypatch.setenv('LUXACRIS_GPU_API', 'auto')
    monkeypatch.setattr(matrix_cores, 'answered', lambda: matrix_cores.PENDING)
    window.set_picture({'denoise': True, 'denoiseTemporal': True, 'artifacts': False, 'deband': False})
    window.loaded = True
    playing(window, 3840, 1600, 'yuv420p', 'C:/videos/first.mkv')
    assert window.render_api() is None

    def name(mode, small, vulkan=False):
        from luxacris.shader_forms import before_grain_path
        return before_grain_path(dnz.shader_path(window.denoise_format, mode, tmp_path, small=small, vulkan=vulkan),
                                 window._grain_after()).name

    compact = name('medium-temporal', True)
    full = name('medium-temporal', False, vulkan=True)
    assert compact != full
    assert denoise_shaders(window) == [compact]
    change(window, 'current-gpu-context', 'winvk')
    gpu = matrix_cores.Device('GPU', 1, shared_memory=65536, workgroup_invocations=1024, workgroup_size=(128, 128, 64))
    monkeypatch.setattr(matrix_cores, 'answered', lambda: gpu)
    window._matrix_cores_known()
    assert denoise_shaders(window) == [compact] and window._denoise_job()[0].small
    window.tier_steps = ('denoise_temporal',)
    window.apply_picture()
    assert denoise_shaders(window) == [name('medium', True)] and window._tier_denoise_key == compact
    window._event({'event': 'start-file'})
    playing(window, 3840, 1600, 'yuv420p', 'C:/videos/next.mkv')
    cls = window._denoise_job()[0]
    assert denoise_shaders(window) == [full] and cls.vulkan and not cls.small and not cls.large
    window.set_picture({'denoiseTemporal': False})
    assert window._denoise_job()[0].large


@pytest.mark.parametrize('limit,small', [(16384, True), (32768, False)])
def test_on_vulkan_denoise_applies_at_once(player, monkeypatch, limit, small):
    """Vulkan compiles it in 1-4 s, about what a warm-up takes: it applies at once."""
    window = player
    monkeypatch.setattr(matrix_cores, 'answered', lambda: matrix_cores.Device('GPU', 1, shared_memory=limit))
    denoise_on(window, 'winvk')
    assert denoise_shaders(window) and not window._denoise_wait
    assert window._denoise_job()[0].small is small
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


@pytest.mark.parametrize('api,limit,small,large', [('auto', 16384, True, False), ('auto', 32768, False, False),
                                                  ('auto', None, None, False), ('vulkan', 32768, False, True),
                                                  (None, 32768, False, True), (None, None, None, False),
                                                  ('d3d11', None, False, True)])
def test_denoise_is_prewarmed_after_launch_while_it_is_on(player, monkeypatch, api, limit, small, large):
    if api is None:
        monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    else:
        monkeypatch.setenv('LUXACRIS_GPU_API', api)
    device = matrix_cores.PENDING if limit is None else matrix_cores.Device(
        'GPU', 1, shared_memory=limit, workgroup_invocations=512, workgroup_size=(16, 32, 1))
    monkeypatch.setattr(matrix_cores, 'answered', lambda: device)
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
    if small is None:
        assert prewarmed() == []
        return
    window._denoise_small = True      # this file started during the probe; common sizes serve future files
    sizes = shader_warmup.DENOISE_SIZES + ((3840, 1600, 10),)
    monkeypatch.setattr(shader_warmup, 'DENOISE_SIZES', sizes)

    def expected(mode, large):
        jobs = tuple((shader_warmup.DenoiseClass(w, h, bits, strength=mode, small=small, large=large,
                                                 vulkan=api in (None, 'vulkan') and w == 3840),
                      (('fmt', 'nv12' if bits == 8 else 'p010'),) + shader_warmup.SDR) for w, h, bits in sizes)
        return [(jobs, True)]

    assert prewarmed() == expected('medium', large)
    window.set_picture({'denoiser': 'Denoise · removes grain'})
    assert prewarmed() == expected('strong', large)
    window.set_picture({'denoiseTemporal': True})
    assert prewarmed() == expected('strong-temporal', api == 'd3d11')


@pytest.mark.parametrize('schedule', ['ready', 'late', 'small', 'unknown', 'change', 'off', 'closing'])
def test_launch_preparation_follows_a_late_vulkan_answer_once(player, monkeypatch, schedule):
    monkeypatch.setenv('LUXACRIS_GPU_API', 'vulkan')
    limit = 16384 if schedule == 'small' else 32768
    gpu = matrix_cores.Device('GPU', 1, shared_memory=limit, workgroup_invocations=512, workgroup_size=(16, 32, 1))
    device = gpu if schedule == 'ready' else matrix_cores.PENDING
    monkeypatch.setattr(matrix_cores, 'device', lambda: device)
    monkeypatch.setattr(matrix_cores, 'answered', lambda: device)
    warm = player.rca_warmup
    requests = []
    monkeypatch.setattr(warm, 'request', lambda job=None, prewarm=None, behind=False: requests.append((job, prewarm, behind)))
    monkeypatch.setattr(shader_warmup, 'RcaWarmup', lambda host, **kw: warm)
    monkeypatch.setattr(player, 'isVisible', lambda: True)
    player.set_picture({'rescale': False})
    denoise_on(player, 'winvk')
    player.enable_rca_warmup(delay_ms=0)
    for _ in range(3):
        QApplication.processEvents()
    if schedule != 'ready':
        assert requests == []
        assert player._denoise_job()[0].small
    if schedule == 'change':
        player.set_picture({'denoiser': 'Denoise · removes grain', 'denoiseTemporal': True})
    elif schedule == 'off':
        player.set_picture({'denoise': False})
    device = None if schedule == 'unknown' else gpu
    with monkeypatch.context() as state:
        if schedule == 'closing':
            state.setattr(player, '_closing', True)
        player.matrix_cores_known.emit()
        player.matrix_cores_known.emit()
    if schedule in ('off', 'closing'):
        assert requests == []
        return
    small = schedule in ('small', 'unknown')
    strength = 'strong-temporal' if schedule == 'change' else 'medium'
    expected = shader_warmup.denoise_prewarm(strength, small=small, large=not small and schedule != 'change')
    assert requests == [(None, expected, True)]
    assert player._denoise_job()[0].small == (schedule != 'ready')
    player._event({'event': 'start-file'})
    player.loaded = True
    player.source = 'C:/videos/next.mkv'
    change(player, 'video-params', dict(shader_warmup.SDR, w=1920, h=1080, pixelformat='nv12'))
    change(player, 'container-fps', 23.976)
    assert player._denoise_job() in expected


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
@pytest.mark.parametrize('mode', ['medium', 'strong', 'medium-temporal', 'strong-temporal'])
def test_on_direct3d_11_the_picture_never_stops_for_denoise(tmp_path, monkeypatch, mode):
    """Real mpv on Direct3D 11, an empty private shader cache: the player shows frames while Denoise
    compiles in the background (no gap longer than STALL_S), and it runs once warm, its programs found
    in the cache. Restore and Deband the same way: test_d3d11_first_frame.py. Denoise first changes
    none of their programs (measured)."""
    from PySide6.QtCore import QSettings
    from luxacris.app import PlayerWindow
    import luxacris.backend
    from luxacris.shader_forms import before_grain
    from luxacris.user_shaders import descriptions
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
    settings = {'denoise': True, 'artifacts': False, 'deband': False, 'rescale': False}
    if mode.startswith('strong'):
        settings['denoiser'] = 'Denoise · removes grain'
    if mode.endswith('-temporal'):
        settings['denoiseTemporal'] = True
    window.set_picture(settings)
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
        assert wait(lambda: window.loaded, 20), window.backend.last_log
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

        start = time.monotonic()
        path, = [Path(s) for s in query('glsl-shaders') if Path(s).name.startswith('denoise-')]
        expected = dnz.generate(640, 360, 8, (2, 2), strength=mode, large=True)
        assert path.read_text(encoding='utf-8') == (before_grain(expected) if window._grain_after() else expected)
        names = descriptions(path)
        assert names and len(set(names)) == len(names)

        def ran():
            passes = [p for p in (query('vo-passes') or {}).get('fresh', [])
                      if p.get('desc', '').startswith(dnz.PASS_PREFIX)]
            return (sorted(p['desc'] for p in passes) == sorted(names) and
                    all(sum(p.get('samples') or []) > 0 for p in passes))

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
