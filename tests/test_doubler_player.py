# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Double in the player (Upscaling choice 'double-movie'): where its shader goes, what
the rows and the I overlay say, and that it is off with a visible reason (never a
silent stand-in) while it is unsupported, failed or still compiling in the background."""
import re
from pathlib import Path

import pytest

from conftest import use_your_shaders

from luxacris import doubler, matrix_cores, picture_status as ps, shader_warmup
from luxacris.config import DOUBLER, DOUBLER_MAX, DOUBLER_STREAM, SCALERS, picture_properties, with_doubler, with_downscaler
from luxacris.picture_status import Scaling
from test_picture_status import change, osd, youtube  # noqa: F401

HD = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}

pytestmark = pytest.mark.skipif(not doubler.shipped('clean'), reason='Double Movie weights are not in this build')


def kinds(props):
    return [Path(s).name.split('-')[0] for s in props['glsl-shaders']]


def show(window, params, w, h):
    change(window, 'video-params', params)
    change(window, 'osd-dimensions', osd(w, h))
    window._scaling_timer.timeout.emit()


def test_choice_properties_and_order():
    assert SCALERS[DOUBLER] == 'Double · learned'
    props = picture_properties(scaler=DOUBLER)
    assert props['scale'] == 'ewa_lanczossharp'      # where Upscale cannot run (a failure, said)
    props = with_downscaler(with_doubler({'glsl-shaders': ['pmp-x.glsl']}, 'double-x.glsl'), 'downscale-x.glsl')
    assert props['glsl-shaders'] == ['pmp-x.glsl', 'double-x.glsl', 'downscale-x.glsl']
    assert with_doubler({'glsl-shaders': []}, None) == {'glsl-shaders': []}


def test_pure_upscaling_rows():
    up2, up167, up11 = (Scaling((1920, 1080), s) for s in ((3840, 2160), (3200, 1800), (2112, 1188)))
    assert ps.upscaling(up2, True) == (True, 'Double', '1920×1080 → 3840×2160 · Double 2×')
    assert ps.upscaling(up2, True, model='clean').value == 'Double Movie'
    assert ps.upscaling(up2, True, path='restores luma', model='streamed') == (
        True, 'Double Stream', '1920×1080 → 3840×2160 · Double Stream 2× · restores luma')
    # the line is the doubler's own step; the step from there to the window is separate
    up3 = Scaling((1280, 720), (3840, 2160))
    assert ps.upscaling(up3, True).line == '1280×720 → 2560×1440 · Double 2×'
    assert ps.after_doubler(ps.doubled(up3), '') == '2560×1440 → 3840×2160 · Upscale'
    assert ps.after_doubler(ps.doubled(up3), 'Upscale failed on this GPU') == (
        '2560×1440 → 3840×2160 · Lanczos · Upscale failed on this GPU')
    assert ps.upscaling(up167, True).line == '1920×1080 → 3840×2160 · Double 2×'
    assert ps.doubled(up167) == Scaling((3840, 2160), (3200, 1800)) and ps.doubled(up167).down
    assert ps.after_doubler(ps.doubled(up167)) == '' and ps.after_doubler(ps.doubled(up2)) == ''
    # at or below the gate (1.6×) Upscale enlarges, and nothing names Double
    assert ps.upscaling(up11, True) == (True, 'Upscale', '1920×1080 → 2112×1188 · Upscale')
    assert ps.upscaling(up2, True, 'failed on this GPU') == (
        True, 'Upscale', '1920×1080 → 3840×2160 · Upscale · Double failed on this GPU')
    assert ps.upscaling(up2, False) == (False, 'bilinear', '1920×1080 → 3840×2160 · bilinear')
    assert not Scaling((1920, 1080), (3840, 1200)).doubles and up2.doubles
    # PAL 16:9 (720x576 shown 1920x1080): doubled, then stretched one way by Mitchell (a known, visible limit)
    pal = Scaling((720, 576), (1920, 1080))
    assert ps.rescale(pal, True, '', pal.doubles).value == 'On · Double → Mitchell (stretched one way)'


def test_doubler_runs_before_the_downscaler_and_rows_say_it(youtube):
    youtube.set_picture({'rescale': True})
    show(youtube, HD, 3840, 2160)
    assert 'double' in youtube.active_shaders and youtube.doubler_model == 'clean'
    stages = youtube.props['glsl-shaders'].stages
    assert stages.index('chroma') < stages.index('double') < stages.index('upscale') < stages.index('downscale')
    assert youtube.picture_values()['rescale'] == 'On · Double'
    assert youtube._scale_status('upscaling') == 'Active · 1920×1080 → 3840×2160 · Double Movie 2×'
    assert 'Double' in youtube.active_stages() and 'Downscale' not in youtube.active_stages()
    # a 1800p window (1.67×): Double, then Downscale to the window's size
    show(youtube, HD, 3200, 1800)
    assert youtube.picture_values()['rescale'] == 'On · Double → Downscale'
    assert 'Double → Downscale' in youtube.active_stages() and 'Downscale' not in youtube.active_stages()
    lines = youtube.processing_lines()
    # each step with its own sizes: the doubler's output, then the downscaler to the window
    assert 'Upscaling: 1920×1080 → 3840×2160 · Double Movie 2×' in lines
    assert 'Downscaling: 3840×2160 → 3200×1800 · Downscale' in lines
    assert youtube._scale_status('upscaling') == 'Active · 1920×1080 → 3840×2160 · Double Movie 2×'
    assert youtube._scale_status('downscaling') == 'Active · 3840×2160 → 3200×1800 · Downscale'
    # a 1440p window (1.33×): Upscale alone
    show(youtube, HD, 2560, 1440)
    assert youtube.picture_values()['rescale'] == 'On · Upscale' and 'Upscale' in youtube.active_stages()
    assert 'Upscaling: 1920×1080 → 2560×1440 · Upscale' in youtube.processing_lines()
    # a 720p video in a 2160p window (3×): Upscale enlarges the doubled 1440p picture on
    show(youtube, {**HD, 'w': 1280, 'h': 720, 'dw': 1280, 'dh': 720}, 3840, 2160)
    lines = youtube.processing_lines()
    assert [line for line in lines if line.startswith(('Upscaling', 'Downscaling'))] == [
        'Upscaling: 1280×720 → 2560×1440 · Double Movie 2×', 'Upscaling: 2560×1440 → 3840×2160 · Upscale']
    assert youtube._scale_status('upscaling') == ('Active · 1280×720 → 2560×1440 · Double Movie 2×'
                                                  ' · then 2560×1440 → 3840×2160 · Upscale')
    assert youtube.picture_values()['rescale'] == 'On · Double → Upscale'
    assert 'Double → Upscale' in youtube.active_stages()
    # Rescale off loads none of its plugins: mpv scales plainly
    youtube.set_picture({'rescale': False})
    assert not {'double', 'upscale', 'downscale'} & youtube.active_shaders and youtube.doubler_off == ''
    assert youtube.props['scale'] == 'bilinear' and youtube.picture_values()['rescale'] == 'Off'


def test_off_with_a_reason_never_a_silent_stand_in(youtube):
    youtube.set_picture({'rescale': True})
    show(youtube, {**HD, 'pixelformat': 'rgb24'}, 3840, 2160)
    assert 'double' not in youtube.active_shaders
    assert youtube.picture_values()['rescale'].startswith('On · Upscale (Double off · ')
    show(youtube, HD, 3840, 2160)
    assert 'double' in youtube.active_shaders
    youtube._diagnostic('[vo/gpu-next/libplacebo] shader compilation failed: DBL L1k1 ...')
    assert youtube.doubler_failed and 'double' not in youtube.active_shaders
    assert youtube.picture_values()['rescale'] == 'On · Upscale (Double failed on this GPU)'
    youtube._event({'event': 'start-file'})          # another file tries again
    assert not youtube.doubler_failed


@pytest.mark.parametrize('pixelformat', ['yuv444p', 'gbrp', 'rgb24'])
def test_full_resolution_chroma_and_rgb_are_not_supported_and_say_so(youtube, pixelformat):
    """4:4:4 has a luma plane of its own: the reason is that Double does not run on it, not that the
    plane is missing."""
    youtube.set_picture({'rescale': True})
    show(youtube, {**HD, 'pixelformat': pixelformat}, 3840, 2160)
    assert 'double' not in youtube.active_shaders
    assert youtube.doubler_off == f'off · pixel format {pixelformat} not supported'
    assert youtube.picture_values()['rescale'] == f'On · Upscale (Double off · pixel format {pixelformat} not supported)'


class FakeWarmup:
    def __init__(self):
        self.warm, self.requests, self.target = set(), [], None

    def ready(self, job):
        return job in self.warm

    def request(self, job=None, prewarm=(), behind=False):
        self.requests.append((job, tuple(prewarm)))

    def retarget_renderer(self, api):
        pass

    def drop_ahead(self):
        pass

    def stop(self):
        pass


def test_waits_for_its_background_compile(youtube):
    warm = youtube.rca_warmup = FakeWarmup()
    youtube.set_picture({'rescale': True})
    show(youtube, HD, 3840, 2160)
    assert 'double' not in youtube.active_shaders and youtube.props['scale'] == 'ewa_lanczossharp'
    assert youtube.picture_values()['rescale'] == 'On · Upscale (Double being prepared for this GPU (one time))'
    job = youtube._doubler_job('clean')
    cls, src = job
    assert cls == doubler.WarmClass('clean', 1920, 1088, 8) and dict(src)['fmt'] == 'yuv420p'
    assert (job, ()) in warm.requests
    warm.warm.add(job)
    youtube._rca_warmed(job, True)
    assert 'double' in youtube.active_shaders


def test_a_window_it_would_not_double_prepares_it_behind_and_a_resize_moves_it_up(youtube):
    """Rescale loads the doubler at any size: while the window does not double the picture its
    programs are prepared behind the jobs the picture waits for (Restore, Deband), not ahead of
    them; when a resize makes it double, the picture waits for them."""
    warm = youtube.rca_warmup = FakeWarmup()
    youtube.set_picture({'rescale': True})
    show(youtube, HD, 1920, 1080)
    job = youtube._doubler_job('clean')
    assert youtube.doubler_off.startswith('being prepared') and youtube.picture_values()['rescale'] == 'On · Not needed (1:1)'
    assert (None, (job,)) in warm.requests and (job, ()) not in warm.requests
    assert 'Double' not in youtube.preparing()
    show(youtube, HD, 3840, 2160)
    assert (job, ()) in warm.requests


def test_before_the_first_frame_it_waits_for_the_format_and_never_calls_it_unsupported(youtube):
    """Until the first frame is decoded mpv's video-params holds only the size (its fallback
    for early readers). The row then says Double waits for that frame, not that the format
    has no luma plane, and it turns to the real state when the frame's params arrive."""
    youtube.rca_warmup = FakeWarmup()
    youtube.set_picture({'rescale': True})
    show(youtube, {'w': 1920, 'h': 1080}, 3840, 2160)
    assert youtube.doubler_off == 'off · waiting for the first frame'
    assert youtube.picture_values()['rescale'] == 'On · Upscale (Double off · waiting for the first frame)'
    show(youtube, HD, 3840, 2160)
    assert youtube.doubler_off == 'being prepared for this GPU (one time)'
    assert youtube.picture_values()['rescale'] == 'On · Upscale (Double being prepared for this GPU (one time))'


def test_warm_classes_and_the_warm_up_shader(tmp_path):
    fmt = doubler.VideoFormat(1920, 1080, 10)
    assert doubler.compile_class(fmt) == doubler.WarmClass('clean', 1920, 1088, 10)
    assert doubler.compile_class(doubler.VideoFormat(1280, 720, 8)).width == 1280
    assert doubler.compile_class(doubler.VideoFormat(3840, 2160, 8)) == doubler.WarmClass('clean', 3840, 2160, 8)
    assert doubler.compile_class(doubler.VideoFormat(reason='No video')) is None
    cls = doubler.compile_class(fmt)
    play = doubler.shader_file(cls.format, 'clean', tmp_path).read_text(encoding='utf-8')
    warm = doubler.shader_file(cls.format, 'clean', tmp_path, activate=0).read_text(encoding='utf-8')

    def bodies(text):
        return [line for line in text.splitlines() if not line.startswith(('//!WHEN', '// Lux Acris'))]
    assert bodies(play) == bodies(warm) and play != warm      # the same programs; only //!WHEN differs
    assert '1.6 * >' in play and ' 0 * >' in warm
    w = shader_warmup.RcaWarmup(cache=tmp_path / 'cache', shaders=tmp_path)
    assert w._shader(cls).name.startswith('double-clean-1920x1088-10bit-warm-')
    jobs = shader_warmup.doubler_prewarm('clean')
    assert [j[0].bits for j in jobs] == [8, 10] and all(j[0].model == 'clean' for j in jobs)


@pytest.mark.integration
@pytest.mark.serial                     # times the first frame after the warm-up
@pytest.mark.parametrize('api', ['auto', 'vulkan'])
def test_doubler_warmup_serves_the_player(tmp_path, monkeypatch, api):
    """Real mpv, private shader cache: with the doubler chosen, Lanczos enlarges while the
    doubler's programs compile beneath the picture (FXC: 24-97 s on Direct3D 11); then
    the doubler runs at once (the warm-up's //!WHEN differs, its programs do not), and the
    I overlay names it. On Vulkan it is the matrix-core variant, warmed and run as such.
    The window stays off-screen and never activates."""
    import time
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    import luxacris.backend
    from test_rca_player import make_clip
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    monkeypatch.setattr(shader_warmup, 'PREWARM', ())
    monkeypatch.setattr(shader_warmup, 'doubler_prewarm', lambda *_: ())
    monkeypatch.setattr(shader_warmup, 'DEBAND_SIZES', ())
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    mma = api == 'vulkan'
    clip = tmp_path / 'blocks.y4m'
    make_clip(clip, 640, 360, 8, frames=48)

    def wait(condition, seconds):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        return condition()

    settings = QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat)
    settings.setValue('deband', False)     # no Deband jobs beside the doubler's while it is timed
    window = PlayerWindow(str(clip), settings=settings)
    window.responses, window.results = {}, []
    window.backend.event.connect(lambda m: window.responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.resize(1600, 1000)
    window.show()
    window.set_picture({'rescale': True})
    window.enable_rca_warmup(delay_ms=0)
    window.rca_warmup.done.connect(lambda job, ok: window.results.append((job, ok)))
    warm, asked = window.rca_warmup, []
    request = warm.request

    def recorded(job=None, *args, **kwargs):
        # the job running when the doubler's is first asked for as one the picture waits for
        running = warm.current
        request(job, *args, **kwargs)
        if job and isinstance(job[0], doubler.WarmClass) and not asked:
            asked.append((running, warm.current, list(warm.queue), [done for done, _ in window.results]))
    warm.request = recorded

    def passes(prefix):
        r = window.backend.command('get_property', 'vo-passes')
        wait(lambda: r in window.responses, 5)
        fresh = (window.responses.get(r, {}).get('data') or {}).get('fresh', [])
        return {p['desc'] for p in fresh if p['desc'].startswith(prefix)}

    try:
        assert wait(lambda: window.backend.connected, 20), window.backend.last_log
        window.backend.set('loop-file', 'inf')
        assert wait(lambda: window.rca_warmup.busy and window.doubler_off.startswith('being'), 30), window.doubler_off
        job = window._doubler_job('clean')
        assert job[0] == doubler.WarmClass('clean', 1280, 720, 8, mma)
        # The picture size arrives on its own timer after the format: wait for the row, not read it once.
        assert wait(lambda: window.picture_values()['rescale'].startswith('On · Upscale (Double being prepared'), 30), (window.picture_values()['rescale'], window.scale_state)
        # Until the size says the picture doubles, the doubler's job waits behind the common jobs already
        # queued (Chroma's, which Chroma chosen asks for at launch); once it doubles the picture waits for it,
        # and a running common job gives way to it (shader_warmup.request, _preempt).
        assert wait(lambda: window.rca_warmup.current == job, 30), window.rca_warmup.current
        # it took over at once: the common job that ran (Chroma's) gave way and waits in the queue, not done
        assert asked, 'the doubler was never asked for as a job the picture waits for'
        running, current, queue, done = asked[0]
        assert current in (job, None), (running, current)      # None: its shader is still being named
        if running is not None and running != job:
            assert running in queue and running not in done, (running, queue, done)
        assert not passes('DBL')
        assert wait(lambda: any(done == job for done, _ in window.results), shader_warmup.TIMEOUT), \
            'warm-up did not finish'
        assert [(done, ok) for done, ok in window.results if done == job] == [(job, True)]
        start = time.monotonic()
        assert wait(lambda: len(passes('DBL')) >= 5, 30), window.doubler_off
        assert time.monotonic() - start < 5, 'the doubler compiled in the player despite the warm-up'
        # the window's video area is about 2× (its chrome decides which way the rest goes)
        assert window.picture_values()['rescale'] in ('On · Double', 'On · Double → Upscale',
                                                      'On · Double → Downscale')
        assert window.doubler_mma == mma and matrix_cores.decide(window.gpu_context)[0] == mma, window.gpu_context
        assert any(line.startswith('Upscaling: 640×360 → ') and 'Double Movie 2×' in line
                   and ('· matrix cores' in line) == mma for line in window.processing_lines())
    finally:
        window.close()
        app.processEvents()


def test_real_time_status_says_when_frames_drop_and_upscale_takes_over(youtube):
    """The doubler's GPU time comes from vo-passes. When the whole frame no longer fits the
    frame interval (e.g. 4K120 on Direct3D 11) in two readings in a row, Rescale turns to
    Upscale for the rest of the file and the row says why."""
    def passes(dbl_ms, rest_ms):
        return {'fresh': [{'desc': 'DBL L0', 'avg': dbl_ms * 1e6 / 2}, {'desc': 'DBL L1', 'avg': dbl_ms * 1e6 / 2},
                          {'desc': 'color decoding', 'avg': rest_ms * 1e6}]}
    assert ps.render_cost(passes(3.0, 1.0)) == ps.RenderCost(3.0, 4.0)
    assert ps.render_cost({'fresh': []}) is None and ps.render_cost(None) is None
    assert ps.keeps_up(ps.RenderCost(3.0, 4.0), 60)[0] is True
    assert ps.keeps_up(ps.RenderCost(7.3, 9.0), 120)[0] is False and ps.keeps_up(None, 120) == (None, '')
    youtube.set_picture({'rescale': True})
    youtube.loaded = True                       # the file is loaded before its size arrives
    show(youtube, HD, 3840, 2160)
    assert youtube._cost_timer.isActive()
    requests = []
    youtube.backend.command = lambda *args: requests.append(args) or 77
    youtube._query_cost()
    assert requests == [('get_property', 'vo-passes')]
    youtube.video_fps = 120.0
    youtube._event({'request_id': 77, 'data': passes(7.3, 1.7)})
    assert youtube.doubler_cost == ps.RenderCost(7.3, 9.0)
    # A single late frame shows its timing. Double stays on without a drop warning.
    assert youtube.picture_values()['rescale'] == 'On · Double' and 'double' in youtube.active_shaders
    status = youtube._scale_status('upscaling')
    assert '7.3 ms per frame (whole frame 9.0 of 8.3 ms at 120 fps)' in status and 'frames drop' not in status
    # a reading that fits starts the count again
    youtube._cost_request = 78
    youtube._event({'request_id': 78, 'data': passes(3.0, 1.0)})
    youtube._cost_request = 79
    youtube._event({'request_id': 79, 'data': passes(7.3, 1.7)})
    assert 'double' in youtube.active_shaders and not youtube.doubler_slow
    # the second slow reading in a row: Upscale takes Double's place, visibly, for this file
    youtube._cost_request = 80
    youtube._event({'request_id': 80, 'data': passes(7.3, 1.7)})
    assert youtube.doubler_slow and 'double' not in youtube.active_shaders and 'upscale' in youtube.active_shaders
    assert youtube.picture_values()['rescale'] == 'On · Upscale (Double too slow on this GPU)'
    assert youtube._scale_status('upscaling').endswith('· Upscale · Double too slow on this GPU')
    assert 'Upscale' in youtube.active_stages()
    # the next file tries Double again
    youtube._event({'event': 'start-file'})
    assert not youtube.doubler_slow
    youtube.set_picture({'rescale': False})
    assert not youtube._cost_timer.isActive() and youtube.doubler_cost is None


def test_frames_that_drop_without_double_too_keep_the_chain(youtube):
    """Upscale takes Double's place only when that would make the frame fit: the whole frame less the
    doubler's measured time plus Upscale's estimate (quality_tiers.decide). When the rest
    of the frame alone does not fit, Double is not why frames drop: the chain stays, the row says
    "frames drop", and so does the log, once."""
    def passes(dbl_ms, rest_ms):
        return {'fresh': [{'desc': 'DBL L0', 'avg': dbl_ms * 1e6}, {'desc': 'color decoding', 'avg': rest_ms * 1e6}]}
    from luxacris import quality_tiers as qt
    scale = Scaling((1920, 1080), (3840, 2160))
    assert qt.decide(qt.Costs(9.0, 7.3), 1000 / 120, scale).steps == ('double',)      # 1.7 + 0.8 of 8.3 ms
    assert not qt.decide(qt.Costs(11.0, 2.0), 1000 / 120, scale).fits                # 9.0 + 0.22
    log = []
    youtube._diagnostic = log.append
    youtube.set_picture({'rescale': True})
    show(youtube, HD, 3840, 2160)
    youtube.loaded, youtube.video_fps = True, 120.0
    for request in range(90, 94):
        youtube._cost_request = request
        youtube._event({'request_id': request, 'data': passes(2.0, 9.0)})
    assert not youtube.doubler_slow and 'double' in youtube.active_shaders and youtube.doubler_drops
    assert youtube.picture_values()['rescale'] == 'On · Double (frames drop)'
    assert len([line for line in log if line.startswith('Player: Frames drop with Double')]) == 1
    # two readings in a row that fit clear it
    youtube._cost_request = 95
    youtube._event({'request_id': 95, 'data': passes(2.0, 1.0)})
    assert youtube.doubler_drops
    youtube._cost_request = 96
    youtube._event({'request_id': 96, 'data': passes(2.0, 1.0)})
    assert not youtube.doubler_drops and youtube.picture_values()['rescale'] == 'On · Double'


def test_the_doubler_is_loaded_only_where_this_screen_can_double_the_source(youtube, monkeypatch):
    """A 4K source at 1:1 on a 4K screen can never pass Double's gate: no doubler (its buffers follow
    the source: about 1 GB at 4K) and no warm-up of it. A zoom that doubles it loads it; a 1080p screen
    loads none for 1080p either, until the picture is doubled."""
    warm = youtube.rca_warmup = FakeWarmup()
    youtube.set_picture({'rescale': True})
    uhd = {**HD, 'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160}
    show(youtube, uhd, 3840, 2160)
    assert 'double' not in youtube.active_shaders and youtube.doubler_off == ''
    assert not any(isinstance(job, tuple) and job and isinstance(job[0], doubler.WarmClass)
                   for request in warm.requests for job in (request[0], *request[1]))
    assert youtube.picture_values()['rescale'] == 'On · Not needed (1:1)'
    show(youtube, uhd, 7680, 4320)         # zoomed past the screen: 2x
    assert youtube.doubler_off.startswith('being prepared') and youtube._doubles_now()
    youtube.rca_warmup = None
    youtube.apply_picture()
    assert 'double' in youtube.active_shaders
    show(youtube, uhd, 3840, 2160)          # back: unloaded
    assert 'double' not in youtube.active_shaders
    monkeypatch.setattr(type(youtube), '_display_pixels', lambda self: (1920, 1080))
    show(youtube, HD, 1920, 1080)
    assert 'double' not in youtube.active_shaders
    show(youtube, HD, 3840, 2160)
    assert 'double' in youtube.active_shaders
    # another screen alone (the picture's size unchanged) checks again: 4K on an 8K screen can double
    show(youtube, uhd, 3840, 2160)
    assert 'double' not in youtube.active_shaders
    monkeypatch.setattr(type(youtube), '_display_pixels', lambda self: (7680, 4320))
    monkeypatch.setattr('luxacris.app.display_mode.window_device', lambda hwnd: youtube.display.device)
    youtube._screen_changed()
    assert youtube._scaling_timer.isActive()
    youtube._scaling_timer.stop()
    youtube._scaling_changed()
    assert 'double' in youtube.active_shaders
    # a new resolution of the same screen, once Windows has settled it, likewise
    monkeypatch.setattr(type(youtube), '_display_pixels', lambda self: (3840, 2160))
    monkeypatch.setattr(youtube.display, 'reprobe', lambda: None)
    youtube._display_settled()
    assert youtube._scaling_timer.isActive()
    youtube._scaling_timer.stop()
    youtube._scaling_changed()
    assert 'double' not in youtube.active_shaders


def test_matrix_cores_on_vulkan_and_a_visible_fallback(youtube):
    """On Vulkan the doubler runs its matrix-core variant (the same network, fp16 math). If
    that variant fails on this GPU, the plain variant takes over and the row says why; on
    Direct3D 11 nothing is said (it has no matrix cores to offer)."""
    assert doubler.matrix_cores('winvk') and doubler.matrix_cores('vulkan') and not doubler.matrix_cores('d3d11')
    assert not doubler.matrix_cores('') and not doubler.matrix_cores(None)
    youtube.set_picture({'rescale': True})
    show(youtube, HD, 3840, 2160)
    assert not youtube.doubler_mma and '-mma' not in youtube.props['glsl-shaders'][-1]
    change(youtube, 'current-gpu-context', 'winvk')
    shader = next(s for s in youtube.props['glsl-shaders'] if Path(s).name.startswith('double-'))
    assert youtube.doubler_mma and '-mma' in Path(shader).name
    assert 'matrix cores' in Path(shader).read_text(encoding='utf-8').splitlines()[2]    # after the licence header
    assert youtube._scale_status('upscaling') == 'Active · 1920×1080 → 3840×2160 · Double Movie 2× · matrix cores'
    assert youtube._doubler_job('clean')[0].mma
    assert re.findall(r'//!DESC (DBL \S+)', Path(shader).read_text(encoding='utf-8'))[:2] == ['DBL L0', 'DBL L1']
    assert all(d.endswith(' mma') for d in re.findall(r'//!DESC (DBL .*)', Path(shader).read_text(encoding='utf-8')))
    youtube._diagnostic('[vo/gpu-next/libplacebo] shader compilation failed: DBL L1 mma ...')
    assert not youtube.doubler_failed and youtube.doubler_mma_failed and not youtube.doubler_mma
    assert 'double' in youtube.active_shaders and not youtube._doubler_job('clean')[0].mma
    status = youtube._scale_status('upscaling')
    assert status.endswith('Double Movie 2× · without matrix cores (its shader failed)'), status
    # libplacebo repeats the matrix variant's failure for frames already queued: its passes'
    # names carry the ' mma' tag (L0 and L5 are named alike in both variants but for the tag)
    for name in ('L0', 'L1', 'L2', 'L5'):
        youtube._diagnostic(f'[vo/gpu-next/libplacebo] Failed executing hook DBL {name} mma')
    assert not youtube.doubler_failed and 'double' in youtube.active_shaders
    # a vo-passes reply asked before the switch is the matrix variant's timing, not the plain one's
    youtube.doubler_cost, samples = None, youtube._cost_samples
    youtube._cost_request = 9002
    youtube._event({'request_id': 9002, 'error': 'success', 'data': {'fresh': [
        {'desc': 'DBL L0 mma', 'avg': 400_000}, {'desc': 'DBL L1 mma', 'avg': 400_000}, {'desc': 'scale', 'avg': 100_000}]}})
    assert youtube.doubler_cost is None and youtube._cost_samples == samples
    # the plain variant's first failure counts at once: off
    youtube._diagnostic('[vo/gpu-next/libplacebo] shader compilation failed: DBL L1k1 ...')
    assert youtube.doubler_failed and 'double' not in youtube.active_shaders


def test_a_gpu_off_the_allow_list_runs_the_plain_doubler_and_says_why(youtube, monkeypatch):
    """One allow-list for every matrix-core shader (luxacris.matrix_cores): on Vulkan on an
    untested GPU the doubler runs its plain variant, as Restore does, and says why."""
    from luxacris import matrix_cores as MC
    monkeypatch.setattr(MC, 'device', lambda: MC.Device('Intel(R) Arc(TM) A770 Graphics', MC.INTEL))
    youtube.set_picture({'rescale': True})
    change(youtube, 'current-gpu-context', 'winvk')
    show(youtube, HD, 3840, 2160)
    shader = next(s for s in youtube.props['glsl-shaders'] if Path(s).name.startswith('double-'))
    assert not youtube.doubler_mma and '-mma' not in Path(shader).name and not youtube._doubler_job('clean')[0].mma
    status = youtube._scale_status('upscaling')
    assert status.endswith('Double Movie 2× · without matrix cores '
                           '(not used on this GPU: Intel: untested)'), status


def test_a_renderer_known_late_or_changed_reapplies_the_plain_layout(youtube, monkeypatch):
    """Without matrix cores the plain variant's gate layout follows the API (doubler.layout): a
    renderer that becomes known, or changes, after Double was applied re-applies the picture, so the
    layout that runs (and the cost Fit to this GPU measures) is the API's own."""
    from luxacris import matrix_cores as MC
    monkeypatch.setattr(MC, 'device', lambda: MC.Device('Intel(R) Arc(TM) A770 Graphics', MC.INTEL))
    youtube.set_picture({'rescale': True})
    show(youtube, HD, 3840, 2160)

    def shader():
        return Path(next(s for s in youtube.props['glsl-shaders'] if Path(s).name.startswith('double-'))).name
    assert '-vk-' not in shader() and '-mma' not in shader()           # not known yet: Direct3D 11's layout
    change(youtube, 'current-gpu-context', 'winvk')
    assert shader().startswith('double-clean-1920x1080-8bit-vk-') and youtube._doubler_job('clean')[0].api == 'vulkan'
    change(youtube, 'current-gpu-context', 'd3d11')                   # mpv fell back mid-session
    assert '-vk-' not in shader() and youtube._doubler_job('clean')[0].api == ''


def test_a_matrix_core_warm_up_that_fails_falls_back_visibly(youtube):
    warm = youtube.rca_warmup = FakeWarmup()
    youtube.set_picture({'rescale': True})
    change(youtube, 'current-gpu-context', 'winvk')
    show(youtube, HD, 3840, 2160)
    job = youtube._doubler_job('clean')
    assert job[0].mma and (job, ()) in warm.requests
    warm.warm.add(job)          # tried: the warm-up treats a failed job as done
    youtube._rca_warmed(job, False, shader_warmup.SHADER)
    assert youtube.doubler_mma_failed == 'its shader did not compile'
    plain = youtube._doubler_job('clean')
    assert not plain[0].mma and (plain, ()) in warm.requests
    assert youtube.doubler_off.startswith('being prepared')


@pytest.mark.integration
@pytest.mark.serial                     # real-time 4K120 pacing needs the GPU to itself
def test_real_time_status_in_a_real_4k120_player(tmp_path, monkeypatch):
    """A real player doubling 1080p at 120 fps into a 3840×2160 window (off-screen): the
    doubler's measured GPU time decides the row. If the whole frame does not fit 8.3 ms
    twice in a row, Upscale takes over and the row says "Double too slow on this GPU"; if it
    fits, Double stays. The numbers are printed (pytest -s)."""
    import time
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    import luxacris.backend
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    monkeypatch.setattr(shader_warmup, 'PREWARM', ())
    monkeypatch.setattr(shader_warmup, 'doubler_prewarm', lambda *_: ())
    w, h = 1920, 1080
    clip = tmp_path / 'hd120.y4m'
    luma = bytes(16 + (x * 219) // w for x in range(w)) * h
    with clip.open('wb') as f:
        f.write(f'YUV4MPEG2 W{w} H{h} F120:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(12):
            f.write(b'FRAME\n' + luma + bytes([128]) * (w * h // 2))

    def wait(condition, seconds):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        return condition()

    window = PlayerWindow(str(clip), settings=QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat))
    window.resize(3840, 2160 + (window.height() - window.video.height()))
    window.show()
    window.set_picture({'rescale': True})
    window.enable_rca_warmup(delay_ms=0)
    try:
        assert wait(lambda: window.backend.connected, 20), window.backend.last_log
        window.backend.set('loop-file', 'inf')
        assert wait(lambda: 'double' in window.active_shaders, shader_warmup.TIMEOUT + 30), window.doubler_off
        assert wait(lambda: window.doubler_cost is not None and window.video_fps, 30), (window.doubler_cost, window.video_fps)
        assert window.scale_state.doubles, window.scale_state
        costs = []
        wait(lambda: costs.append(window.doubler_cost) or window.doubler_slow, 6)     # a few more cost samples
        cost, fps = next(c for c in reversed(costs) if c is not None), window.video_fps
        value, status = window.picture_values()['rescale'], window._scale_status('upscaling')
        print(f'\n{window.gpu_context}: {window.scale_state.text()} at {fps:g} fps: doubler {cost.doubler:.2f} ms, '
              f'whole frame {cost.frame:.2f} ms -> {value} | {status}')
        if window.doubler_slow:     # two readings in a row did not fit: Upscale, said
            assert cost.frame > 1000.0 / fps and 'double' not in window.active_shaders
            assert value == 'On · Upscale (Double too slow on this GPU)'
        else:
            assert value in ('On · Double', 'On · Double → Upscale', 'On · Double → Downscale'), value
            assert 'ms per frame' in status and 'double' in window.active_shaders
    finally:
        window.close()
        app.processEvents()


@pytest.fixture
def with_model_b(tmp_path, monkeypatch):
    """A weights folder with Double Movie and a stand-in Double Stream (the test family 'streamed')."""
    import shutil
    from luxacris.doubler import shader as dshader
    weights = tmp_path / 'weights'
    weights.mkdir()
    shutil.copy(dshader.WEIGHTS / 'a.json', weights / 'a.json')
    shutil.copy(Path(__file__).parent / 'doubler_nets' / 'streamed.json', weights / 'b.json')
    monkeypatch.setattr(dshader, 'WEIGHTS', weights)
    monkeypatch.setattr(doubler, 'WEIGHTS', weights)
    assert doubler.shipped('streamed')
    return weights


def test_rca_luma_steps_aside_where_the_streaming_doubler_restores(tmp_path):
    from luxacris import rca
    fmt = rca.video_format({'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'})
    plain = rca.shader.generate(1920, 1080, 8)
    fused = rca.shader.generate(1920, 1080, 8, luma_unless=doubler.runs_when())
    when = [line for line in fused.splitlines() if line.startswith('//!WHEN')]
    luma = [w for w, block in zip(when, fused.split('//!HOOK ')[1:]) if block.startswith('LUMA') and 'guide' not in block[:40]]
    assert luma and all(w.endswith(f'* {doubler.runs_when()} ! *') for w in luma)
    # the guide copy and the chroma net still run; only //!WHEN differs, so the GPU programs are the same
    assert sum(w.endswith('! *') for w in when) == len(luma) == len(rca.shader.load_weights(rca.shader.LUMA_NET)['W'])
    assert [ln for ln in plain.splitlines() if not ln.startswith('//!WHEN')] == \
        [ln for ln in fused.splitlines() if not ln.startswith('//!WHEN')]
    assert doubler.runs_when() == 'OUTPUT.w NATIVE_CROPPED.w 1.6 * > OUTPUT.h NATIVE_CROPPED.h 1.6 * > *'     # the doubler's own gate
    assert '-xdbl-' in rca.shader_file(fmt, 'compressed', str(tmp_path), doubler.runs_when()).name


def choose_stream(window, picture=None):
    window.rescale_policy = window.rescale_policy._replace(double=DOUBLER_STREAM)
    window.set_picture({'rescale': True, 'artifacts': True, **(picture or {})})


def test_auto_never_takes_double_stream(youtube, with_model_b):
    """Opt-in only: with b.json in the build, Double's Auto still takes Double
    Movie for a source Restore's Auto restores, and Restore restores luma itself."""
    from luxacris.rca import auto as rca_auto
    youtube.set_picture({'rescale': True, 'artifacts': True})
    show(youtube, HD, 3840, 2160)
    for choice in (rca_auto.Choice('compressed', 'H.264 at 3 Mbit/s'), rca_auto.Choice(None, ''),
                   rca_auto.Choice(None, 'lossless')):
        youtube.rca_choice = choice
        youtube.apply_picture()
        assert youtube.doubler_model == 'clean', choice
        assert not any('-xdbl-' in Path(s).name for s in youtube.props['glsl-shaders'])
        assert 'Double Movie 2×' in youtube._scale_status('upscaling')


def test_double_stream_chosen_restores_luma_once(youtube, with_model_b):
    from luxacris.rca import auto as rca_auto
    choose_stream(youtube)
    show(youtube, HD, 3840, 2160)
    youtube.rca_choice = rca_auto.Choice('compressed', 'H.264 at 3 Mbit/s')
    youtube.apply_picture()
    assert youtube.doubler_model == 'streamed'
    assert youtube._doubler_choice().sigma == doubler.SIGMA['compressed']['sdr']
    shaders = [Path(s).name for s in youtube.props['glsl-shaders']]
    rca_file = next(s for s in shaders if s.startswith('rca-'))
    assert '-xdbl-' in rca_file and shaders.index(rca_file) < next(i for i, s in enumerate(shaders) if s.startswith('double-'))
    assert 'Double Stream 2× · restores luma' in youtube._scale_status('upscaling')
    assert youtube.artifact_status.endswith('luma restored while doubling')


def test_double_stream_runs_at_the_strength_of_restores_preset(youtube, with_model_b):
    """Restore's preset sets Double Stream's strength: Auto's pick (it waits, said, until Auto has the
    source's codec and bitrate), a preset picked by hand, the detail strength where Auto restores
    nothing or Restore is off; SDR and HDR values (luxacris.doubler.SIGMA). Never Double Movie in its
    place."""
    from luxacris.rca import auto as rca_auto
    choose_stream(youtube)
    show(youtube, HD, 3840, 2160)
    youtube.rca_choice = rca_auto.Choice(None, '')
    youtube.apply_picture()
    assert youtube.doubler_model is None and youtube.doubler_off == "waiting for the source's codec and bitrate"
    assert 'double' not in kinds(youtube.props)
    assert youtube.picture_values()['rescale'] == "On · Upscale (Double waiting for the source's codec and bitrate)"
    for choice, preset in ((rca_auto.Choice('detail', 'H.264 at 6 Mbit/s'), 'detail'),
                           (rca_auto.Choice('compressed', 'H.264 at 3 Mbit/s'), 'compressed'),
                           (rca_auto.Choice(None, 'Blu-ray remux'), 'detail')):
        youtube.rca_choice = choice
        youtube.apply_picture()
        assert youtube.doubler_model == 'streamed' and youtube._doubler_choice().sigma == doubler.SIGMA[preset]['sdr']
    youtube.rca_choice = rca_auto.Choice('compressed', 'H.264 at 3 Mbit/s')
    youtube.set_picture({'restorer': 'Restore · detail-preserving'})          # picked by hand
    assert youtube.doubler_model == 'streamed' and youtube._doubler_choice().sigma == doubler.SIGMA['detail']['sdr']
    youtube.set_picture({'artifacts': False})                                  # Restore off
    assert youtube.doubler_model == 'streamed' and youtube._doubler_choice().sigma == doubler.SIGMA['detail']['sdr']
    assert not any(Path(s).name.startswith('rca-') for s in youtube.props['glsl-shaders'])
    youtube.set_picture({'artifacts': True, 'restorer': 'Auto'})
    show(youtube, {**HD, 'pixelformat': 'yuv420p10', 'gamma': 'pq'}, 3840, 2160)
    youtube.rca_choice = rca_auto.Choice('compressed', 'HEVC at 4 Mbit/s')     # a new format: Auto reads it again
    youtube.apply_picture()
    assert youtube.doubler_model == 'streamed' and youtube._doubler_choice().sigma == doubler.SIGMA['compressed']['hdr']


def test_double_stream_not_in_the_build_is_off_with_the_reason(youtube, monkeypatch):
    """A saved Double Stream in a build without b.json: Double stays off and says why; Upscale
    enlarges; never Double Movie in its place."""
    from luxacris.rca import auto as rca_auto
    real = doubler.shipped                      # a build without b.json, whatever this tree ships
    monkeypatch.delitem(SCALERS, DOUBLER_STREAM, raising=False)
    monkeypatch.setattr(doubler, 'shipped', lambda model: model != 'streamed' and real(model))
    choose_stream(youtube)
    show(youtube, HD, 3840, 2160)
    youtube.rca_choice = rca_auto.Choice('compressed', 'H.264 at 3 Mbit/s')
    youtube.apply_picture()
    assert youtube.doubler_model is None and 'double' not in kinds(youtube.props)
    assert youtube.picture_values()['rescale'] == 'On · Upscale (Double off · Double Stream is not in this build)'


def test_double_stream_too_slow_gives_restore_its_luma_back(youtube, with_model_b):
    """Fit to this GPU with Double Stream (design 11.20): Upscale in place of Double also gives Restore's
    luma net back; Restore luma only keeps Double Stream restoring luma where it doubles, the luma net
    idle there (rca_may_idle)."""
    from luxacris.rca import auto as rca_auto
    choose_stream(youtube)
    show(youtube, HD, 3840, 2160)
    youtube.rca_choice = rca_auto.Choice('compressed', 'H.264 at 3 Mbit/s')
    youtube.tier_steps = ('double',)
    youtube.apply_picture()
    shaders = [Path(s).name for s in youtube.props['glsl-shaders']]
    assert youtube.doubler_model is None and youtube.doubler_off == 'too slow on this GPU'
    assert 'double' not in kinds(youtube.props)
    assert any(s.startswith('rca-') and '-xdbl-' not in s for s in shaders), shaders
    assert youtube.picture_values()['rescale'] == 'On · Upscale (Double too slow on this GPU)'
    youtube.tier_steps = ('restore_chroma',)
    youtube.apply_picture()
    shaders = [Path(s).name for s in youtube.props['glsl-shaders']]
    assert youtube.doubler_model == 'streamed' and 'double' in kinds(youtube.props)
    assert any(s.startswith('rca-') and '-xdbl-' in s for s in shaders) and youtube.rca_may_idle


# ---------------------------------------------------------------- the GUI thread stays free

def test_a_cached_shader_is_found_without_generating_it(tmp_path, monkeypatch):
    """shader_path names the file from a digest of the inputs, so a cached shader costs no
    generation (25-50 ms of Python); writers in parallel never share a temporary file."""
    import threading
    fmt = doubler.VideoFormat(1920, 1080, 8)
    first = doubler.shader_file(fmt, 'clean', tmp_path)
    assert first == doubler.shader_path(fmt, 'clean', tmp_path)
    assert doubler.shader_path(fmt, 'clean', tmp_path, mma=True) != first
    assert doubler.shader_path(fmt, 'clean', tmp_path, activate=0).name.startswith('double-clean-1920x1080-8bit-warm-')
    # a file gated at another factor says that factor, never "warm"
    assert doubler.shader_path(fmt, 'clean', tmp_path, activate=1.2).name.startswith('double-clean-1920x1080-8bit-from1.2-')
    with monkeypatch.context() as patch:
        patch.setattr(doubler, 'generate', lambda *a, **k: pytest.fail('a cached shader was generated again'))
        assert doubler.shader_file(fmt, 'clean', tmp_path) == first
    other = tmp_path / 'parallel'
    threads = [threading.Thread(target=doubler.shader_file, args=(fmt, 'clean', other)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [p.name for p in other.iterdir()] == [first.name]
    assert other.joinpath(first.name).read_text(encoding='utf-8') == first.read_text(encoding='utf-8')


def test_the_plain_variant_takes_the_gate_layout_of_its_api(tmp_path):
    """The plain variant's gated layers are laid out per GPU API (doubler.GATE_LAST_IN, the faster
    one on each: docs/plugins/double.md, "Gate layout"): Vulkan's is its own file, with its own
    warm-up class and preparation key; Direct3D 11, an unknown API and the matrix-core variant keep
    the default. Only the gated layers' passes differ, and they keep their names."""
    from luxacris.doubler import glsl
    fmt = doubler.VideoFormat(1920, 1080, 8)
    assert doubler.GATE_LAST_IN == {'d3d11': None, 'vulkan': 8}
    assert [doubler.layout(api) for api in ('winvk', 'vulkan', 'd3d11', 'auto', '', None)] == ['vulkan', 'vulkan', '', '', '', '']
    assert doubler.layout('winvk', mma=True) == ''
    d3d11 = doubler.generate(fmt, 'clean', api='d3d11')
    vulkan = doubler.generate(fmt, 'clean', api='winvk')
    assert doubler.generate(fmt, 'clean') == d3d11 and vulkan != d3d11
    assert doubler.generate(fmt, 'clean', mma=True, api='winvk') == doubler.generate(fmt, 'clean', mma=True)
    assert glsl.GATE_LAST_IN is None            # the module's own value is left as it was

    def passes(text):
        return [line for line in text.splitlines() if line.startswith('//!DESC DBL')]
    assert passes(vulkan) == passes(d3d11)
    assert vulkan.splitlines()[2].startswith('// Lux Acris Double Movie for 1920x1080 8-bit SDR (Vulkan);')
    assert d3d11.splitlines()[2].startswith('// Lux Acris Double Movie for 1920x1080 8-bit SDR;')
    path = doubler.shader_path(fmt, 'clean', tmp_path, api='winvk')
    assert path.name.startswith('double-clean-1920x1080-8bit-vk-') and path != doubler.shader_path(fmt, 'clean', tmp_path)
    assert doubler.shader_file(fmt, 'clean', tmp_path, api='vulkan') == path
    assert path.read_text(encoding='utf-8') == vulkan
    assert doubler.shader_path(fmt, 'clean', tmp_path, mma=True, api='winvk') == doubler.shader_path(fmt, 'clean', tmp_path, mma=True)
    assert doubler.compile_class(fmt, 'clean', api='winvk') == doubler.WarmClass('clean', 1920, 1088, 8, api='vulkan')
    assert doubler.compile_class(fmt, 'clean', True, 'winvk') == doubler.WarmClass('clean', 1920, 1088, 8, True)
    assert doubler.compile_class(fmt, 'clean', api='d3d11') == doubler.compile_class(fmt)
    w = shader_warmup.RcaWarmup(cache=tmp_path / 'cache', shaders=tmp_path)
    cls = doubler.compile_class(fmt, 'clean', api='winvk')
    assert w._shader(cls).name.startswith('double-clean-1920x1088-8bit-vk-warm-') and w._path(cls) == w._shader(cls)
    assert [job[0] for job in shader_warmup.doubler_prewarm('clean', api='winvk')] == [
        doubler.WarmClass('clean', 1920, 1088, bits, api='vulkan') for bits in (8, 10)]


def wait_for(app, condition, seconds=10):
    import time
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    return condition()


def test_a_missing_shader_is_written_off_the_gui_thread(youtube, tmp_path, monkeypatch):
    """The first use of a doubler shader writes it on a worker thread. Meanwhile mpv's
    Lanczos enlarges and the Upscaling row says why; then the doubler takes over."""
    import threading
    from PySide6.QtWidgets import QApplication
    monkeypatch.setattr('luxacris.player_shaders.SHADER_CACHE', tmp_path)
    monkeypatch.setattr(type(youtube), 'SHADER_WORKER', True)
    writers = []
    write = doubler.shader_file

    def recorded(*args, **kwargs):
        writers.append(threading.get_ident())
        return write(*args, **kwargs)
    monkeypatch.setattr(doubler, 'shader_file', recorded)
    youtube.set_picture({'rescale': True})
    show(youtube, HD, 3840, 2160)
    assert youtube.doubler_off == 'shader being written' and 'double' not in youtube.active_shaders
    assert youtube.picture_values()['rescale'] == 'On · Upscale (Double shader being written)'
    assert wait_for(QApplication.instance(), lambda: 'double' in youtube.active_shaders), youtube.doubler_off
    assert writers and threading.get_ident() not in writers
    assert youtube.picture_values()['rescale'] == 'On · Double'
    # once written, the file is used at once (no worker round trip)
    youtube.apply_picture()
    assert 'double' in youtube.active_shaders and len(writers) == 1


def test_a_shader_the_worker_cannot_write_is_off_with_its_reason(youtube, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    monkeypatch.setattr('luxacris.player_shaders.SHADER_CACHE', tmp_path)
    monkeypatch.setattr(type(youtube), 'SHADER_WORKER', True)
    calls, log = [], []
    monkeypatch.setattr(youtube, '_diagnostic', log.append)

    def broken(*args, **kwargs):
        calls.append(1)
        raise OSError('disk full')
    monkeypatch.setattr(doubler, 'shader_file', broken)
    youtube.set_picture({'rescale': True})
    show(youtube, HD, 3840, 2160)
    assert wait_for(QApplication.instance(), lambda: youtube.doubler_off == 'shader could not be written')
    assert 'double' not in youtube.active_shaders
    assert youtube.picture_values()['rescale'] == 'On · Upscale (Double shader could not be written)'
    assert log == ['Player: Double unavailable: disk full']
    youtube.apply_picture()                     # not retried on every re-apply, said once
    assert calls == [1] and len(log) == 1


def test_doubler_failures_as_libplacebo_reports_them(youtube):
    """The compile log names the doubler (its textures, and a matrix pass's cooperative
    matrices); the failure after it names nothing and comes once per variant."""
    from test_rca_mma import HOOK_FAILED, compile_log
    youtube.set_picture({'rescale': True})
    show(youtube, HD, 3840, 2160)
    change(youtube, 'current-gpu-context', 'winvk')
    assert youtube.doubler_mma
    youtube._diagnostic(compile_log('#extension GL_KHR_cooperative_matrix : require', '#define DBL_FA _4'))
    youtube._diagnostic(HOOK_FAILED)
    assert youtube.doubler_mma_failed == 'its shader failed' and not youtube.doubler_failed
    youtube._diagnostic(compile_log('#define DBL_FA _4'))
    youtube._diagnostic(HOOK_FAILED)
    assert youtube.doubler_failed and 'double' not in youtube.active_shaders


def test_two_shaders_failing_in_one_read_are_each_attributed(youtube):
    """Artifact removal and the doubler both on matrix cores, on a GPU that rejects
    cooperative-matrix code: both fail in the same frame, and both compile logs and both
    failures can arrive in one read of mpv's output. Each failure is attributed to the log
    just before it: both fall back to their plain variants, visibly."""
    from test_rca_mma import HOOK_FAILED, compile_log
    youtube.set_picture({'rescale': True})
    show(youtube, HD, 3840, 2160)
    change(youtube, 'current-gpu-context', 'winvk')
    youtube.restorer.setCurrentText('Restore · compressed video')
    assert youtube.doubler_mma and youtube.rca_mma, youtube.active_shaders
    coop = '#extension GL_KHR_cooperative_matrix : require'
    youtube._diagnostic('\r\n'.join([compile_log(coop, '#define RCA_FA _8'), HOOK_FAILED,
                                      compile_log(coop, '#define DBL_FA _4'), HOOK_FAILED]))
    assert youtube.rca_mma_failed == 'its shader failed' and youtube.doubler_mma_failed == 'its shader failed'
    assert not youtube.rca_failed and not youtube.doubler_failed
    assert not youtube.rca_mma and not youtube.doubler_mma and 'double' in youtube.active_shaders
    assert 'without matrix cores (its shader failed)' in youtube._scale_status('upscaling')


@pytest.mark.parametrize('worker', [False, True])
def test_a_matrix_core_shader_that_cannot_be_written_falls_back_to_plain_visibly(youtube, tmp_path, monkeypatch, worker):
    """As for artifact removal: the plain variant takes over and the Upscaling row says why."""
    from PySide6.QtWidgets import QApplication
    monkeypatch.setattr('luxacris.player_shaders.SHADER_CACHE', tmp_path)
    monkeypatch.setattr(type(youtube), 'SHADER_WORKER', worker)
    write, log = doubler.shader_file, []
    monkeypatch.setattr(youtube, '_diagnostic', log.append)

    def broken_matrix(fmt, model, directory, sigma=None, mma=False, **kwargs):
        if mma:
            raise AssertionError('a generator check')
        return write(fmt, model, directory, sigma, mma, **kwargs)
    monkeypatch.setattr(doubler, 'shader_file', broken_matrix)
    youtube.set_picture({'rescale': True})
    change(youtube, 'current-gpu-context', 'winvk')
    show(youtube, HD, 3840, 2160)
    assert wait_for(QApplication.instance(), lambda: 'double' in youtube.active_shaders), youtube.doubler_off
    assert not youtube.doubler_mma and youtube.doubler_mma_failed == 'its shader could not be written'
    assert not youtube.doubler_failed
    status = youtube._scale_status('upscaling')
    assert status.endswith('Double Movie 2× · without matrix cores (its shader could not be written)'), status
    assert sum('matrix cores unavailable (its shader could not be written)' in m for m in log) == 1
    youtube.apply_picture()                     # said once
    assert sum('matrix cores unavailable' in m for m in log) == 1


@pytest.mark.parametrize('worker', [False, True])
def test_a_doubler_shader_neither_variant_can_be_written_does_not_blame_the_matrix_cores(youtube, tmp_path,
                                                                                         monkeypatch, worker):
    from PySide6.QtWidgets import QApplication
    monkeypatch.setattr('luxacris.player_shaders.SHADER_CACHE', tmp_path)
    monkeypatch.setattr(type(youtube), 'SHADER_WORKER', worker)
    log = []
    monkeypatch.setattr(youtube, '_diagnostic', log.append)

    def broken(*args, **kwargs):
        raise OSError('disk full')
    monkeypatch.setattr(doubler, 'shader_file', broken)
    youtube.set_picture({'rescale': True})
    change(youtube, 'current-gpu-context', 'winvk')
    show(youtube, HD, 3840, 2160)
    rows = []

    def done():         # the Upscaling row on every turn, also while the worker writes
        rows.append(youtube._scale_status('upscaling'))
        return youtube.doubler_off == 'shader could not be written' and not youtube._shader_jobs
    assert wait_for(QApplication.instance(), done), youtube.doubler_off
    youtube.apply_picture()
    assert youtube.doubler_off == 'shader could not be written' and youtube.doubler_mma_failed == ''
    assert 'double' not in youtube.active_shaders and not youtube.doubler_failed
    assert not [m for m in log if 'matrix' in m], log       # never blamed, not even for a moment
    assert not [r for r in rows if 'matrix cores' in r], rows
    assert any('Double unavailable: disk full' in m for m in log), log


def test_the_cost_is_read_only_while_it_matters(youtube, monkeypatch):
    """vo-passes can hold mpv's core for tens of ms with the doubler's passes: it is read a few
    times after the doubler starts (to say "too slow"), then every 2 s while the timing is on
    screen, otherwise every 4 s (inside mpv 0013's 5 s copy window), and never right after a seek."""
    import time
    youtube.set_picture({'rescale': True})
    youtube.loaded = True                       # the file is loaded before its size arrives
    show(youtube, HD, 3840, 2160)
    assert 'double' in youtube.active_shaders and youtube._cost_timer.isActive()
    sent = []
    monkeypatch.setattr(youtube.backend, 'command', lambda *args: sent.append(args) or len(sent))
    passes = {'fresh': [{'desc': 'DBL Double 1', 'avg': 2_000_000}, {'desc': 'scale', 'avg': 1_000_000}]}

    def tick():
        youtube._query_cost()
        if youtube._cost_request is not None:
            youtube._event({'request_id': youtube._cost_request, 'data': passes})
    for _ in range(6):
        tick()
    assert len(sent) == youtube.COST_PROBES and youtube.doubler_cost is not None
    youtube.settings_menu.show()                # the Upscaling status shows the timing
    tick()
    assert len(sent) == youtube.COST_PROBES + 1
    youtube._event({'event': 'seek'})               # mpv's own seeks (a looping file) do not stop it
    tick()
    assert len(sent) == youtube.COST_PROBES + 2
    youtube.backend.last_seek = time.monotonic()    # a seek the player sent
    tick()
    assert len(sent) == youtube.COST_PROBES + 2, 'read during a seek'
    youtube.settings_menu.hide()
    youtube.backend.last_seek = time.monotonic() - 10
    tick()
    assert len(sent) == youtube.COST_PROBES + 2
    youtube._cost_last -= youtube.COST_IDLE_S
    tick()
    assert len(sent) == youtube.COST_PROBES + 3      # the idle check
    assert 2 * youtube.COST_MS / 1000 > youtube.COST_IDLE_S > youtube.COST_MS / 1000    # every second tick
    patch = Path(__file__).resolve().parents[1] / 'installer/mpv-patches/0013-vo-passes-read-without-waiting-for-the-vo.patch'
    assert f'#define PERF_COPY_FOR MP_TIME_S_TO_NS({youtube.COPY_WINDOW_S:g})' in patch.read_text(encoding='utf-8')
    assert 2 * youtube.COST_MS / 1000 < youtube.COPY_WINDOW_S     # within mpv 0013's copy window
    # a pass timer that has not answered (about 2^56 ns) is no measurement
    bogus = {'fresh': [{'desc': 'DBL Double 1', 'avg': 2_000_000}, {'desc': 'scale', 'avg': 2 ** 56}]}
    assert ps.render_cost(bogus) is None and ps.render_cost(passes) == ps.RenderCost(2.0, 3.0)


def test_generations_on_several_threads_keep_their_own_variant():
    """The player's shader worker and a warm-up may generate at the same time, one for the
    matrix cores and one scalar. Each output is the variant it asked for: glsl.plan takes the
    variant as an argument and holds its lock while it applies it (a mixed-up shader would
    be cached under a valid digest for good)."""
    import threading
    from luxacris.doubler import glsl, shader as S
    d = S.load_weights(doubler.MODELS['clean'])
    wrong, barrier = [], threading.Barrier(2)

    def run(mma):
        barrier.wait()
        for _ in range(4):
            text = S.generate_net(d, 1920, 1080, 8, mma=mma)
            if ('coopmat' in text) != mma:
                wrong.append(mma)
    threads = [threading.Thread(target=run, args=(m,)) for m in (True, False)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not wrong and not glsl.MMA          # and the module's own state is restored


def test_warm_up_shaders_are_written_on_the_shader_worker(tmp_path, monkeypatch):
    """The warm-up names its doubler job without generating (shader_path) and has the
    shader written on the player's worker, never on the GUI thread (25-50 ms each)."""
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    main, writers = threading.get_ident(), []
    real = doubler.generate

    def generate(*args, **kwargs):
        writers.append(threading.get_ident())
        return real(*args, **kwargs)
    monkeypatch.setattr(doubler, 'generate', generate)
    pool = ThreadPoolExecutor(1)
    try:
        w = shader_warmup.RcaWarmup(cache=tmp_path / 'cache', shaders=tmp_path, executor=pool)
        launched = []
        monkeypatch.setattr(w, '_launch', lambda: launched.append(w.shader))
        (job,) = shader_warmup.doubler_prewarm('clean', mma=True)[:1]
        assert not w.ready(job) and not writers            # naming the job generated nothing
        w.request(job, prewarm=())
        assert w.current == job and not launched           # the worker writes it meanwhile
        assert wait_for(app, lambda: launched)
        assert writers and main not in writers
        assert launched[0].is_file() and '-mma' in launched[0].name
    finally:
        pool.shutdown()


@pytest.mark.parametrize('why, lost', [(shader_warmup.SHADER, True), (shader_warmup.TIMED_OUT, False),
                                       (shader_warmup.NO_MPV, False), (shader_warmup.NO_FILE, False)])
def test_only_a_shader_failure_in_the_warm_up_costs_the_matrix_cores(youtube, why, lost):
    warm = youtube.rca_warmup = FakeWarmup()
    youtube.set_picture({'rescale': True})
    change(youtube, 'current-gpu-context', 'winvk')
    show(youtube, HD, 3840, 2160)
    job = youtube._doubler_job('clean')
    warm.warm.add(job)
    youtube._rca_warmed(job, False, why)
    assert bool(youtube.doubler_mma_failed) == lost
    assert youtube._doubler_job('clean')[0].mma == (not lost)


def test_a_crop_is_measured_as_the_doubler_gate_measures_it(youtube):
    """The doubler's //!WHEN compares the rendered rectangle with the source after a crop
    (NATIVE_CROPPED), as the status does: a 2.39:1 crop of 1080p (1920x804, the W key's Crop 2.39:1)
    shown at 3840x1608 on a 4K screen is 2x and doubled; at 3200x1340 (1.67x) it is doubled, then
    shrunk; at 2880x1206 (1.5x) Upscale enlarges it all."""
    youtube.rca_warmup = None
    youtube.set_picture({'rescale': True})
    change(youtube, 'video-out-params/crop-w', 1920)
    change(youtube, 'video-out-params/crop-h', 804)
    show(youtube, HD, 3840, 1608)
    scale = youtube.scale_state
    assert scale.source == (1920, 804) and scale.plane == (1920, 1080) and scale.doubles
    assert 'double' in youtube.active_shaders
    assert youtube.picture_values()['rescale'] == 'On · Double'
    show(youtube, HD, 3200, 1340)
    assert youtube.picture_values()['rescale'] == 'On · Double → Downscale'
    show(youtube, HD, 2880, 1206)
    assert not youtube.scale_state.doubles and youtube.picture_values()['rescale'] == 'On · Upscale'


def test_chroma_upscaling_is_chroma_with_rescale_and_plain_without(youtube):
    """Double doubles the luma only: chroma is Chroma · detail by default (the policy's chroma, in
    its variant for Double), or Spline36 or Bilinear where the pipeline
    editor picks it; 'auto' is no chroma choice: the chroma that runs stays; Rescale off scales
    chroma plainly too."""
    youtube.set_picture({'rescale': True})
    show(youtube, HD, 3840, 2160)
    assert youtube._chroma_scaler() == 'chroma' and youtube.props['cscale'] == 'spline36'
    assert youtube.props['glsl-shaders'].stages.index('chroma') < youtube.props['glsl-shaders'].stages.index('double')
    value = youtube.picture_values()['chroma']
    assert value == 'Chroma' and 'Double' not in value and 'doubler' not in value, value
    youtube.set_picture({'chroma': 'spline36'})
    assert youtube.rescale_policy.chroma == 'spline36' == youtube._chroma_scaler() == youtube.props['cscale']
    assert 'chroma' not in youtube.props['glsl-shaders'].stages
    youtube.set_picture({'chroma': 'bilinear'})
    assert youtube.rescale_policy.chroma == 'bilinear' == youtube._chroma_scaler() == youtube.props['cscale']
    youtube.set_picture({'chroma': 'auto'})
    assert youtube.rescale_policy.chroma == 'bilinear' == youtube._chroma_scaler() == youtube.props['cscale']
    youtube.set_picture({'rescale': False})
    assert youtube._chroma_scaler() == 'bilinear' == youtube.props['cscale'] == youtube.props['scale']


def test_the_player_builds_the_whole_chain_in_pipeline_order(youtube, tmp_path):
    """Every stage on at once, plus the user's own shader: apply_picture's glsl-shaders follow
    config.PIPELINE, whatever order it adds them in."""
    custom = tmp_path / 'mine.glsl'
    custom.write_text('//!HOOK MAIN\n')
    use_your_shaders(youtube, custom, apply=False)
    youtube.set_picture({'rescale': True, 'artifacts': True, 'restorer': 'Restore · compressed video',
                         'deband': True, 'debander': 'Deband · compressed video',
                         'sharpen': True, 'sharpener': 'High', 'dither': 'Error diffusion'})
    show(youtube, HD, 3840, 2160)
    shaders = youtube.props['glsl-shaders']
    assert [Path(s).name.split('-')[0] for s in shaders] == ['rca', 'pmp', 'yours', 'chroma', 'double', 'upscale',
                                                              'downscale', 'sharpen', 'dither']
    assert 'chroma-' in shaders[3] and 'upscale-' in shaders[5]
    assert 'sharpen-high-' in shaders[7] and 'dither-' in shaders[8]
    assert shaders.stages == ['restore', 'deband', 'custom', 'chroma', 'double', 'upscale', 'downscale', 'sharpen',
                              'dither']


def test_a_user_shader_named_like_the_doubler_is_not_its_cost_shader(youtube, tmp_path):
    # The cost (vo-passes) belongs to the shader added at the "double" stage; a user's
    # double-*.glsl comes earlier in the chain and must not be taken for it.
    custom = tmp_path / 'double-mine.glsl'
    custom.write_text('//!HOOK MAIN\n')
    use_your_shaders(youtube, custom, apply=False)
    youtube.set_picture({'rescale': True})
    youtube.loaded = True                       # the file is loaded before its size arrives
    show(youtube, HD, 3840, 2160)
    shaders = youtube.props['glsl-shaders']
    copy = next(s for s in shaders if Path(s).name.startswith('yours-'))     # mpv gets a copy, by its text
    assert shaders.index(copy) < shaders.index(shaders.paths_of('double')[0])
    assert youtube._cost_shader == shaders.paths_of('double')[0] != copy
    # The user's double-*.glsl alone starts no timing. The built-in Sharpen has its own Fit step.
    youtube.set_picture({'rescale': False, 'sharpen': False, 'deband': False})
    show(youtube, HD, 3840, 2160)
    assert copy in youtube.props['glsl-shaders'] and 'double' not in youtube.active_shaders
    assert youtube._cost_shader is None and not youtube._cost_timer.isActive()


# ---------------------------------------------------------------- Double Max

@pytest.fixture
def with_model_max(tmp_path, monkeypatch, youtube):
    """A weights folder with Double Movie and a stand-in Double Max (a copy of a.json: the player code
    does not depend on the architecture). Which model Rescale doubles with is the policy's (the
    Advanced editor's)."""
    import shutil
    from luxacris.doubler import shader as dshader
    weights = tmp_path / 'weights'
    weights.mkdir()
    shutil.copy(dshader.WEIGHTS / 'a.json', weights / 'a.json')
    shutil.copy(dshader.WEIGHTS / 'a.json', weights / 'a60.json')
    monkeypatch.setattr(dshader, 'WEIGHTS', weights)
    monkeypatch.setattr(doubler, 'WEIGHTS', weights)
    assert doubler.shipped('max')
    return weights


def choose_max(window):
    window.rescale_policy = window.rescale_policy._replace(double=DOUBLER_MAX)
    window.set_picture({'rescale': True})


def test_double_max_rows():
    up2 = Scaling((1920, 1080), (3840, 2160))
    assert ps.upscaling(up2, True, path='matrix cores', model='max') == (
        True, 'Double Max', '1920×1080 → 3840×2160 · Double Max 2× · matrix cores')
    off = 'off · Double Max needs matrix cores (Vulkan only)'
    assert ps.upscaling(up2, True, off).line == f'1920×1080 → 3840×2160 · Upscale · Double {off}'
    assert ps.rescale(up2, True, doubler_off=off).value == f'On · Upscale (Double {off})'
    assert ps.upscaling(up2, False, model='max') == (False, 'bilinear', '1920×1080 → 3840×2160 · bilinear')


def test_double_max_runs_on_matrix_cores_only_and_says_why_elsewhere(youtube, with_model_max):
    """Double Max runs only on matrix cores: on Direct3D 11, on a GPU off the allow-list or after its
    matrix-core shader failed, it is off with the reason and Upscale enlarges. Its plain variant or
    Double Movie never runs in its place (off means off); only Fit to this GPU may choose Double Movie
    instead, where Double Max does not fit (design 11.20)."""
    choose_max(youtube)
    show(youtube, HD, 3840, 2160)
    assert 'double' not in youtube.active_shaders and youtube.doubler_model is None
    assert 'upscale' in youtube.active_shaders
    assert youtube.picture_values()['rescale'] == ('On · Upscale (Double off · Double Max needs matrix cores '
                                                   '(Vulkan only))')
    assert not any(Path(s).name.startswith('double-') for s in youtube.props['glsl-shaders'])
    change(youtube, 'current-gpu-context', 'winvk')
    shader = next(s for s in youtube.props['glsl-shaders'] if Path(s).name.startswith('double-max-'))
    assert youtube.doubler_model == 'max' and youtube.doubler_mma and '-mma' in Path(shader).name
    assert youtube.picture_values()['rescale'] == 'On · Double'
    assert youtube._scale_status('upscaling') == 'Active · 1920×1080 → 3840×2160 · Double Max 2× · matrix cores'
    assert youtube._doubler_job('max')[0].mma and youtube._doubler_job('max')[0].model == 'max'
    # its matrix-core shader fails on this GPU: off, not the plain variant
    youtube._diagnostic('[vo/gpu-next/libplacebo] shader compilation failed: DBL L1 mma ...')
    assert not youtube.doubler_mma and 'double' not in youtube.active_shaders
    assert not any(Path(s).name.startswith('double-') for s in youtube.props['glsl-shaders'])
    value = youtube.picture_values()['rescale']
    assert value.startswith('On · Upscale (Double off · Double Max needs matrix cores (matrix cores failed:'), value


def test_double_max_on_a_gpu_off_the_allow_list_is_off_with_the_reason(youtube, with_model_max, monkeypatch):
    from luxacris import matrix_cores as MC
    monkeypatch.setattr(MC, 'device', lambda: MC.Device('Intel(R) Arc(TM) A770 Graphics', MC.INTEL))
    choose_max(youtube)
    change(youtube, 'current-gpu-context', 'winvk')
    show(youtube, HD, 3840, 2160)
    assert 'double' not in youtube.active_shaders
    assert youtube.picture_values()['rescale'] == ('On · Upscale (Double off · Double Max needs matrix cores '
                                                   '(not used on this GPU: Intel: untested))')


def test_double_max_keeps_its_matrix_cores_where_double_movies_were_found_slower(youtube, with_model_max):
    """The check's time is Double Movie's matrix passes against its own plain ones. Double Movie then runs
    the plain ones and says why; Double Max has none to run instead and keeps its matrix cores. Another
    picture is the GPU's verdict: Double Max is off with it."""
    gpu = matrix_cores.device()
    slow = 'in Double they are slower than the plain passes here'
    matrix_cores.checked(gpu.vendor, gpu.device_id, gpu.driver, True, slower={'double': slow})
    choose_max(youtube)
    change(youtube, 'current-gpu-context', 'winvk')
    show(youtube, HD, 3840, 2160)
    shader = next(s for s in youtube.props['glsl-shaders'] if Path(s).name.startswith('double-max-'))
    assert youtube.doubler_model == 'max' and youtube.doubler_mma and '-mma' in Path(shader).name
    assert youtube._scale_status('upscaling') == 'Active · 1920×1080 → 3840×2160 · Double Max 2× · matrix cores'
    assert youtube._doubler_job('max')[0].mma and not youtube._doubler_job('clean')[0].mma
    # Double Movie on the same GPU
    youtube.rescale_policy = youtube.rescale_policy._replace(double=DOUBLER)
    youtube.set_picture({'rescale': True})
    shader = next(s for s in youtube.props['glsl-shaders'] if Path(s).name.startswith('double-'))
    assert youtube.doubler_model == 'clean' and not youtube.doubler_mma and '-mma' not in Path(shader).name
    assert youtube._scale_status('upscaling').endswith(f'without matrix cores (not used on this GPU: {slow})')
    # the GPU's verdict turns Double Max off
    differs = "in Restore their picture differs from the plain passes'"
    matrix_cores.checked(gpu.vendor, gpu.device_id, gpu.driver, False, differs)
    choose_max(youtube)
    assert 'double' not in youtube.active_shaders
    assert youtube.doubler_off == f'off · Double Max needs matrix cores (not used on this GPU: {differs})'


def test_the_presets_renderer_is_vulkan_with_matrix_cores_while_the_gpus_are_in_use(youtube):
    """The presets' condition Renderer reads 'Vulkan · matrix cores' by the GPU's verdict, the one Double Max
    goes by: a plugin that runs its plain passes because its matrix passes are slower here leaves it, and a GPU
    whose matrix cores did not pass the check is plain Vulkan, as is one where Double's matrix shader failed."""
    from luxacris import preset_player
    gpu = matrix_cores.device()
    change(youtube, 'current-gpu-context', 'winvk')
    assert preset_player.context(youtube)['api'] == 'vk_mc'
    for slower in ({'double': 'slower'}, {'restore': 'slower'}, {'restore': 'slower', 'double': 'slower'}):
        matrix_cores.checked(gpu.vendor, gpu.device_id, gpu.driver, True, slower=slower)
        assert preset_player.context(youtube)['api'] == 'vk_mc', slower
    youtube.doubler_mma_failed = 'a pass did not compile'
    assert preset_player.context(youtube)['api'] == 'vk'
    youtube.doubler_mma_failed = ''
    assert preset_player.context(youtube)['api'] == 'vk_mc'
    matrix_cores.checked(gpu.vendor, gpu.device_id, gpu.driver, False, 'in Restore they did not get through the check')
    assert preset_player.context(youtube)['api'] == 'vk'
    youtube.gpu_context = 'd3d11'
    assert preset_player.context(youtube)['api'] == 'd3d11'


def test_double_max_waits_for_its_matrix_core_warm_up(youtube, with_model_max):
    warm = youtube.rca_warmup = FakeWarmup()
    choose_max(youtube)
    change(youtube, 'current-gpu-context', 'winvk')
    show(youtube, HD, 3840, 2160)
    job = youtube._doubler_job('max')
    assert job[0].model == 'max' and job[0].mma and (job, ()) in warm.requests
    assert youtube.doubler_off == 'being prepared for this GPU (one time)'
    warm.warm.add(job)
    youtube._rca_warmed(job, True)
    assert youtube.doubler_model == 'max' and 'double' in youtube.active_shaders
    # a matrix-core warm-up that fails: off with the reason (there is no plain variant to warm instead)
    warm.warm.discard(job)
    youtube.apply_picture()
    warm.warm.add(job)
    youtube._rca_warmed(job, False, shader_warmup.SHADER)
    assert youtube.doubler_mma_failed == 'its shader did not compile'
    assert youtube.doubler_off == 'off · Double Max needs matrix cores (matrix cores failed: its shader did not compile)'
    assert 'double' not in youtube.active_shaders
