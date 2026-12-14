# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The first use of the plugins on Direct3D 11, with nothing in the shader cache
(measured). FXC compiles Restore in 13-42 s, Double in 24-97 s and Deband
in 3-28 s (a quiet to a loaded CPU), on the render thread, so the picture would stop that long.
Instead those plugins wait for the background warm-up (luxacris.shader_warmup) and are off
meanwhile, hand-picked presets included, saying so in their rows, the status, the I overlay and
on the picture; they turn on, said again, once their programs are cached. On Vulkan a hand-picked
Restore and Deband compile in the player as before (1.4-1.6 s). Auto Deband's own warm-up on
every API is tested in test_shader_warmup.py. mpv is faked in the routine tests; the last test
plays on a real Direct3D 11 (LUXACRIS_INTEGRATION=1)."""
import time

import pytest
from PySide6.QtWidgets import QApplication

from luxacris import shader_warmup
from test_auto_choices import change, playing, pmp, rca_shaders
from test_shader_warmup import SDR_TARGET, FakeMpv, FakeWarmup, player, warmup  # noqa: F401


def started(window, context):
    """A file plays (its picture rendered) with mpv on `context`; the player's OSD is recorded."""
    window.osd = []
    window.show_text = lambda text, ms=2000: window.osd.append(text)
    change(window, 'current-gpu-context', context)
    window.loaded = True
    playing(window, 1280, 720, 'yuv420p', 'C:/videos/talk.mkv')


def test_a_hand_picked_restore_waits_for_its_programs_on_direct3d_11(player):
    from luxacris.app import PREPARING
    window, warm = player, player.rca_warmup
    window.set_picture({'restorer': 'Restore · detail-preserving', 'deband': False})
    started(window, 'd3d11')
    assert rca_shaders(window) == [] and warm.requested[-1] == window._rca_job()
    assert window.picture_values()['artifacts'] == PREPARING
    assert window.artifact_status == ('Artifact removal off · Restore detail-preserving once it is prepared '
                                      'for this GPU (one time)')
    assert 'Preparing for this GPU (one time): Restore · off until ready' in window.processing_lines()
    assert window.osd == ['Preparing Restore for this GPU (one time) · it turns on when ready']
    assert window.picture_state()['artifactStatus'] == window.artifact_status
    # Another job finishing changes nothing; this one turns Restore on, and the picture says so
    window._rca_warmed((shader_warmup.DebandClass(64, 32, 8, (2, 2), 'quality'), ()), True)
    assert rca_shaders(window) == []
    warm.warm = True
    window._rca_warmed(window._rca_job(), True)
    assert rca_shaders(window)[0].startswith('rca-1280x720-8bit-')
    assert window.picture_values()['artifacts'] == 'Restore · detail'
    assert window.osd[-1] == 'Restore is ready and on' and len(window.osd) == 2
    assert not any(line.startswith('Preparing') for line in window.processing_lines())


def test_on_vulkan_a_hand_picked_restore_and_deband_apply_at_once(player):
    """Vulkan compiles them in about 1.5 s, less than a warm-up takes: they apply at once."""
    window = player
    window.set_picture({'restorer': 'Restore · detail-preserving', 'debander': 'Deband · detail-preserving'})
    started(window, 'winvk')
    assert rca_shaders(window) and pmp(window) and not window._deband_wait
    assert window.osd == [] and not window.preparing()


def test_auto_deband_on_direct3d_11_says_it_is_being_prepared(player):
    window, warm = player, player.rca_warmup
    window.artifacts.setChecked(False)
    started(window, 'd3d11')
    assert window.debander.currentText() == 'Auto' and window.deband_choice.preset == 'quality'
    assert pmp(window) == [] and window._deband_wait
    QApplication.processEvents()        # Auto asks once its preset settles
    job = window._deband_job('quality')
    assert warm.requested[-1] == job
    assert window.picture_values()['deband'] == 'Auto · preparing…'
    assert window.preparing() == ['Deband'] and window.osd[-1].startswith('Preparing Deband for this GPU')
    assert 'Preparing for this GPU (one time): Deband · off until ready' in window.processing_lines()
    # Debanding stays off: mpv's own debander never stands in
    assert window.props['deband'] is False
    warm.warm = True
    window._rca_warmed(job, True)
    assert pmp(window)[0].startswith('pmp-1280x720-8bit-22-quality-') and not window._deband_wait
    assert window.picture_values()['deband'] == 'Auto · Deband detail'
    assert window.osd[-1] == 'Deband is ready and on'


def test_a_hand_picked_deband_preset_waits_too_on_direct3d_11(player):
    from luxacris.app import PREPARING
    window, warm = player, player.rca_warmup
    window.artifacts.setChecked(False)
    started(window, 'd3d11')
    window.set_picture({'debander': 'Deband · compressed video'})
    assert pmp(window) == [] and window.picture_values()['deband'] == PREPARING
    assert window.deband_status == ('Debanding off · Deband compressed video once it is prepared for this GPU '
                                    '(one time)')
    QApplication.processEvents()
    job = window._deband_job('compressed')
    assert warm.requested[-1] == job and window._deband_auto_job() == job
    warm.warm = True
    window._rca_warmed(job, True)
    assert pmp(window)[0].startswith('pmp-1280x720-8bit-22-compressed-')
    assert window.picture_values()['deband'] == 'Deband · compressed'


def test_restore_and_deband_picked_by_hand_wait_together(player):
    """One line names what waits; Deband after Restore waits for both, and Compare (the original
    picture) has nothing waiting."""
    window, warm = player, player.rca_warmup
    window.set_picture({'restorer': 'Restore · compressed video', 'debander': 'Deband · detail-preserving'})
    started(window, 'd3d11')
    assert window.preparing() == ['Restore', 'Deband']
    assert 'Preparing for this GPU (one time): Restore, Deband · off until ready' in window.processing_lines()
    assert window.osd[-1] == 'Preparing Restore and Deband for this GPU (one time) · they turn on when ready'
    assert window._deband_job('quality')[0].restore == window._rca_job()[0]
    window.compare.setChecked(True)
    assert window.preparing() == [] and not any(line.startswith('Preparing') for line in window.processing_lines())
    window.compare.setChecked(False)
    warm.warm = True
    window._rca_warmed(window._rca_job(), True)
    assert rca_shaders(window) and pmp(window) and window.preparing() == []
    assert window.osd[-1] == 'Restore and Deband are ready and on'
    from luxacris.player_picture import listed
    assert listed(['Denoise', 'Restore', 'Deband']) == 'Denoise, Restore and Deband'


def test_a_job_the_player_waits_for_goes_ahead_of_a_running_common_job(warmup, tmp_path):
    """The common jobs warm for later videos; a job the open video waits for stops the running
    one, which is queued again right behind it (what it compiled so far stays cached)."""
    w = warmup()
    w.request()                                         # the common jobs, 3 s after launch
    common = w.current
    assert common == shader_warmup.PREWARM[0]
    first = FakeMpv.instances[-1]
    deband = (shader_warmup.DebandClass(640, 360, 8, (2, 2), 'quality'), (('fmt', 'nv12'),) + shader_warmup.SDR)
    w.request(deband, prewarm=())
    assert w.current == deband and first.closed and w.queue[0] == common
    # A second job the player waits for queues behind the first, ahead of the common ones
    rca_job = (shader_warmup.PREWARM[1][0], (('fmt', 'yuv420p'),) + shader_warmup.SDR)
    w.request(rca_job, prewarm=())
    assert w.current == deband and w.queue[:2] == [rca_job, common]
    # A later request for the common jobs keeps both ahead of them
    w.request()
    assert w.current == deband and w.queue[0] == rca_job


def test_a_preparation_that_failed_says_the_player_compiled_it(player):
    """A job that timed out (or whose mpv could not start) counts as done: the plugin turns on
    and the player's own mpv compiles it, and the picture says so, not "prepared"."""
    window, warm = player, player.rca_warmup
    window.set_picture({'restorer': 'Restore · detail-preserving', 'deband': False})
    started(window, 'd3d11')
    job = window._rca_job()
    assert window.preparing() == ['Restore']
    warm.warm = True                    # the real warm-up records a failed job as finished too
    window._rca_warmed(job, False, shader_warmup.TIMED_OUT)
    assert rca_shaders(window) and window.preparing() == []
    assert window.osd[-1] == ('Restore is on, prepared by the player itself (background preparation failed: timed out)')
    # A later job that is cached says "prepared" again
    window.set_picture({'artifacts': False})
    warm.warm = False
    window.set_picture({'artifacts': True, 'restorer': 'Restore · compressed video'})
    warm.warm = True
    window._rca_warmed(job, True)
    assert window.osd[-1] == 'Restore is ready and on'


def test_an_output_switch_is_not_announced_as_a_preparation(player):
    """rca_job_changing (HDR mode, monitor) holds Restore off until mpv reports the new target:
    a moment, not a one-time preparation. Nothing is said on the picture or in the overlay, and
    Restore comes back silently when the new target's programs are cached."""
    from test_shader_warmup import rca_running
    window, warm = player, player.rca_warmup
    window.set_picture({'deband': False})
    window.osd = []
    window.show_text = lambda text, ms=2000: window.osd.append(text)
    window.loaded = True
    rca_running(window)                 # Auto Restore running, its programs cached
    window.osd.clear()
    window.rca_job_changing()
    assert rca_shaders(window) == [] and window._rca_hold is not None
    assert window.preparing() == [] and window.osd == []
    assert not any(line.startswith('Preparing') for line in window.processing_lines())
    change(window, 'video-target-params', {**SDR_TARGET, 'gamma': 'pq', 'max-luma': 1000.0})
    assert window._rca_hold is None and rca_shaders(window) and window.osd == []


def test_an_output_switch_on_direct3d_11_holds_a_hand_picked_restore_silently(player):
    window, warm = player, player.rca_warmup
    warm.warm = True
    window.set_picture({'restorer': 'Restore · detail-preserving', 'deband': False})
    started(window, 'd3d11')
    change(window, 'video-target-params', SDR_TARGET)
    assert rca_shaders(window) and window.osd == []
    window.rca_job_changing()
    assert rca_shaders(window) == [] and window.preparing() == [] and window.osd == []
    # The new target needs its own programs: that is a preparation, and it is said once
    warm.warm = False
    change(window, 'video-target-params', {**SDR_TARGET, 'gamma': 'pq', 'max-luma': 1000.0})
    assert window.preparing() == ['Restore'] and window.osd[-1].startswith('Preparing Restore for this GPU')
    warm.warm = True
    window._rca_warmed(window._rca_job(), True)
    assert rca_shaders(window) and window.osd[-1] == 'Restore is ready and on'


def test_each_waiter_waits_for_one_job_at_a_time(warmup, tmp_path):
    """A plugin's new job replaces the one it waited for: the old one, if running, gives way to
    the jobs still waited for, and a job dropped as cached is waited for no longer."""
    w = warmup()
    src = (('fmt', 'nv12'),) + shader_warmup.SDR
    old = (shader_warmup.DebandClass(640, 360, 8, (2, 2), 'quality'), src)
    new = (shader_warmup.DebandClass(640, 360, 8, (2, 2), 'compressed'), src)
    w.request(old, prewarm=())
    assert w.current == old and set(w.urgent.values()) == {old}
    w.request(new, prewarm=())
    assert w.current == new and set(w.urgent.values()) == {new} and old in w.queue
    # Another plugin's job waits beside it, and a running waited-for job is not pre-empted
    rca_job = (shader_warmup.PREWARM[1][0], (('fmt', 'yuv420p'),) + shader_warmup.SDR)
    w.request(rca_job, prewarm=())
    assert w.current == new and w.queue[0] == rca_job and set(w.urgent.values()) == {new, rca_job}
    # The running job ends; a queued job found cached is dropped, and nobody waits for either
    w.ready = lambda job: job in (new, rca_job)
    w._finish(True)
    w._next()
    assert w.urgent == {} and w.current == old
    w.stop()
    assert w.urgent == {}


@pytest.mark.integration
@pytest.mark.serial                     # times the picture against the wall clock
def test_on_direct3d_11_the_picture_never_stops_for_the_first_compile(tmp_path, monkeypatch):
    """Real mpv on Direct3D 11, an empty private shader cache, Restore and Deband picked by hand:
    the player shows frames while both compile in the background (no gap in the picture longer than
    STALL_S), the rows say they are being prepared, and both run once warm."""
    from PySide6.QtCore import QSettings
    from luxacris.app import PREPARING, PlayerWindow
    import luxacris.backend
    from test_rca_player import make_clip
    STALL_S = 3.0
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    monkeypatch.setattr(shader_warmup, 'PREWARM', ())
    monkeypatch.setattr(shader_warmup, 'deband_prewarm', lambda *_: ())
    monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')
    clip = tmp_path / 'blocks.y4m'
    make_clip(clip, 640, 360, 8, frames=48)
    settings = QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat)
    # Restore and Deband alone: with Rescale on this window doubles the clip and Double waits too
    # (its warm-up order: test_shader_warmup.py, test_doubler_player.py)
    settings.setValue('rescale', False)
    settings.setValue('library/autoplay', False)
    window = PlayerWindow(str(clip), settings=settings)
    responses = {}
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.resize(1280, 800)
    window.show()
    window.set_picture({'restorer': 'Restore · detail-preserving', 'debander': 'Deband · detail-preserving'})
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
        # loadfile carries loop-file=no. Apply the loop after that file's options
        # take effect so the two-second clip keeps playing through both jobs.
        assert wait(lambda: window.backend.connected and window.loaded, 20), window.backend.last_log
        window.backend.set('loop-file', 'inf')
        assert query('loop-file') == 'inf'
        assert wait(lambda: window.preparing() == ['Restore', 'Deband'], 30), (window.preparing(), window.artifact_status,
                                                                               window.deband_status)
        assert window.picture_values()['artifacts'] == PREPARING == window.picture_values()['deband']
        assert window.render_api() == 'd3d11'
        # While FXC compiles beneath the picture, the picture goes on: frames keep coming
        t0 = last = time.monotonic()
        end, frame, gaps, changes = t0 + shader_warmup.TIMEOUT, None, [], 0
        while window.preparing() and time.monotonic() < end:
            number = query('estimated-frame-number')
            now = time.monotonic()
            if number is not None and number != frame:
                if frame is not None and now - last > 1.0:
                    gaps.append((round(last - t0, 1), round(now - last, 1), window.preparing()))
                changes += frame is not None
                frame, last = number, now
            wait(lambda: False, 0.1)
        assert not window.preparing(), (window.artifact_status, window.deband_status)
        # The picture was moving to the end, not frozen at it, and frames were really read
        elapsed, tail = time.monotonic() - t0, time.monotonic() - last
        assert frame is not None, 'estimated-frame-number never answered'
        assert tail < STALL_S, f'the picture stopped {tail:.1f} s before the plugins were prepared'
        assert changes >= max(3, int(elapsed / 2)), f'{changes} new frames in {elapsed:.1f} s'
        assert all(gap < STALL_S for _, gap, _ in gaps), f'the picture stopped while the plugins compiled: {gaps}'
        # Once warm, both run, and the player's own mpv found their programs in the cache
        assert wait(lambda: {'rca', 'pmp'} <= window.active_shaders, 10), window.active_shaders
        start = time.monotonic()
        assert wait(lambda: any(p.get('desc', '').startswith('RCA') for p in (query('vo-passes') or {}).get('fresh', []))
                    and any(p.get('desc', '').startswith('PMP') for p in (query('vo-passes') or {}).get('fresh', [])),
                    20)
        assert time.monotonic() - start < 5, 'the plugins compiled in the player despite the warm-up'
    finally:
        window.close()
        app.processEvents()
