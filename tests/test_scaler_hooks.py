# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Double, Upscale and Downscale checked at run time, as Restore is: each runs only at some
picture sizes, so its passes are expected only where the player says it runs
(PlayerWindow._scaler_expected), and judged again at each new size. A scaler whose passes never
render where expected is off for the rest of the file, its row says "did not run", and the
Playback log says so; nothing is reported as running while it does not (tests/test_no_silent_fallbacks.py)."""
import pytest

from luxacris import doubler, picture_status as ps
from luxacris.app import SHADER_NAMES
from test_picture_status import change, osd, youtube  # noqa: F401

HD = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
UHD = {'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160, 'pixelformat': 'yuv420p10', 'gamma': 'bt.1886'}
# A pass name of each kind, as libplacebo lists it (vo-passes desc)
PASS = {'denoise': 'LUXACRIS_DNZ_1', 'rca': 'RCA compressed conv1', 'pmp': 'PMP Y 1', 'chroma': 'luxacris chroma 1',
        'double': 'DBL L0', 'upscale': 'luxacris upscale 1', 'downscale': 'luxacris downscale 1',
        'motion': 'luxacris motion 1', 'sharpen': 'luxacris sharpen', 'dither': 'luxacris dither'}

needs_double = pytest.mark.skipif(not doubler.shipped('clean'), reason='Double Movie weights are not in this build')


def show(window, params, w, h):
    change(window, 'video-params', params)
    change(window, 'osd-dimensions', osd(w, h))
    window._scaling_timer.timeout.emit()


@pytest.fixture
def player(youtube):  # noqa: F811
    notes = []
    youtube.backend.note = notes.append
    youtube.notes = notes
    youtube.set_picture({'rescale': True})
    return youtube


def frames(window, without=(), count=None):
    """Replies to the check's vo-passes reads, each a newly rendered frame: a pass of every applied
    kind but `without` (a shader that did not run)."""
    window._hook_scale = window.scale_state       # asked at this size
    window._hook_sig = ()
    for n in range(window.HOOK_CHECK_TRIES if count is None else count):
        passes = [{'desc': PASS[kind], 'samples': [n]} for kind in sorted(window.active_shaders)
                  if kind not in without]
        window._hooks_ran({'fresh': passes + [{'desc': 'scale', 'samples': [n]}]})


def test_every_pass_name_here_is_its_kinds():
    assert all(SHADER_NAMES[kind].search(name) for kind, name in PASS.items())


@needs_double
def test_double_that_never_runs_where_it_doubles_is_off_and_says_so(player):
    show(player, HD, 3840, 2160)
    assert 'double' in player.active_shaders and 'double' in player._hook_pending()
    assert player.picture_values()['rescale'] == 'On · Double'
    frames(player, without={'double'})
    assert 'double' in player.hook_idle and 'double' not in player.active_shaders
    assert player.doubler_off == 'did not run'
    assert player.picture_values()['rescale'] == 'On · Upscale (Double did not run)'
    assert any(line.endswith('· Upscale · Double did not run') for line in player.processing_lines())
    assert player.notes[-1] == ('Player: Double did not run at this picture size (1920×1080 → 3840×2160); '
                                'switched off for this video.')
    show(player, HD, 3456, 1944)                       # off for the file, at every size
    assert 'double' not in player.active_shaders
    player._event({'event': 'start-file'})             # another file tries again
    assert player.hook_idle == set()


@needs_double
def test_double_is_expected_only_where_it_doubles(player):
    show(player, HD, 2560, 1440)                       # 1.33×: at or below the doubler's gate
    assert player.picture_values()['rescale'] == 'On · Upscale'
    assert 'double' not in player._hook_pending() and 'upscale' in player._hook_pending()
    frames(player, without={'double'})                 # no DBL pass: right here
    assert player.hook_idle == set() and player._hook_pending() == {}
    # seen at one doubling size, judged again at another
    show(player, HD, 3840, 2160)
    assert 'double' in player._hook_pending()
    frames(player, count=1)
    assert 'double' not in player._hook_pending()
    show(player, HD, 3456, 1944)
    assert 'double' in player._hook_pending()
    show(player, HD, 3840, 2160)                       # back at a size it was seen at
    assert 'double' not in player._hook_pending()


@needs_double
def test_a_read_asked_before_a_resize_or_a_new_chain_gives_no_verdict(player):
    """A reply asked before the picture size or the chain changed (in flight, or inside the
    SCALING_MS before the new size is known) may hold either's frames: no verdict, and it is read again."""
    show(player, HD, 3840, 2160)
    for change in ('osd', 'size', 'chain'):
        asked = player._hook_generation
        if change == 'osd':                  # mpv already renders the new size; scale_state not yet
            change_window = osd(3456, 1944)
            player._event({'event': 'property-change', 'name': 'osd-dimensions', 'data': change_window})
        elif change == 'size':
            show(player, HD, 3840, 2160)
        else:
            player.set_picture({'sharpen': True, 'sharpener': 'Medium'})
        player._hook_sig = ()
        for n in range(player.HOOK_CHECK_TRIES + 1):
            player._hooks_ran({'fresh': [{'desc': 'scale', 'samples': [n]}]}, asked)    # nothing of ours ran
        assert player.hook_idle == set(), change
        assert player._hook_timer.isActive(), change          # read again
        assert asked != player._hook_generation, change


@needs_double
def test_misses_at_two_sizes_never_add_up(player):
    """One miss at 3840×2160 and one at 3456×1944 are one miss at each size: no verdict."""
    show(player, HD, 3840, 2160)
    frames(player, without={'double'}, count=1)       # one miss (a newly rendered frame)
    assert player._hook_misses == 1 and player.hook_idle == set()
    show(player, HD, 3456, 1944)
    assert player._hook_misses == 0
    frames(player, without={'double'}, count=1)
    assert player.hook_idle == set() and 'double' in player.active_shaders


@needs_double
def test_double_that_does_not_run_is_judged_alone(player):
    """Downscale after the doubler shrinks the doubled picture: where Double did not run there is
    nothing for it to shrink, so it is not blamed with it. It is judged again under the chain
    applied next (no Double: the picture is enlarged, Downscale not expected)."""
    show(player, HD, 3456, 1944)                       # 1.8×: Double, then Downscale
    assert {'double', 'downscale'} <= set(player._hook_pending())
    frames(player, without={'double', 'downscale'})
    assert player.hook_idle == {'double'} and 'downscale' in player.active_shaders
    assert player.notes[-1].startswith('Player: Double did not run at this picture size')
    assert 'downscale' not in player._hook_pending() and 'upscale' in player._hook_pending()
    assert player.picture_values()['rescale'] == 'On · Upscale (Double did not run)'


@needs_double
def test_a_scaler_a_full_list_always_cuts_off_stays_unverified_and_the_reads_stop(player):
    """With Double's passes a frame's list can be full (VO_PASSES_MAX) every frame and cut Downscale
    off: after HOOK_FULL_READS such frames it stays unverified at this size, and the reads stop."""
    show(player, HD, 3456, 1944)
    others = [{'desc': PASS[kind], 'samples': [0]} for kind in player.active_shaders
              if kind not in ('double', 'downscale')]
    full = others + [{'desc': f'DBL L{i}', 'samples': [0]} for i in range(player.VO_PASSES_MAX - len(others))]
    player._hook_sig = ()
    for n in range(player.HOOK_FULL_READS):
        assert 'downscale' in player._hook_pending()
        player._hooks_ran({'fresh': [dict(p, samples=[n]) for p in full]})
    assert player.hook_idle == set() and player._hook_pending() == {}
    asked = []
    player.backend.command = lambda *args: asked.append(args)
    player.loaded, player.position, player._hook_from = True, 10.0, 0.0
    player._check_hooks()
    assert asked == []                                 # nothing left to read at this size
    show(player, HD, 3840, 2160)                       # another size: checked there again
    assert 'double' in player._hook_pending()


@needs_double
def test_a_plane_stage_a_full_list_cuts_off_is_checked_again_at_the_next_size(player):
    """Chroma (keyed by its file, not the size) behind a pass list full of Double's passes: after
    HOOK_FULL_READS such frames it stays unverified at this size only, as the scalers do,
    and is checked again at the next picture size."""
    show(player, HD, 3840, 2160)
    assert 'chroma' in player._hook_pending()
    full = [{'desc': f'DBL L{i}', 'samples': [0]} for i in range(player.VO_PASSES_MAX)]
    player._hook_sig = ()
    for n in range(player.HOOK_FULL_READS):
        assert 'chroma' in player._hook_pending()
        player._hooks_ran({'fresh': [dict(p, samples=[n]) for p in full]})
    assert 'chroma' not in player._hook_pending() and 'chroma' not in player.hook_idle
    show(player, HD, 3456, 1944)                       # another size: checked there again
    assert 'chroma' in player._hook_pending()
    frames(player)
    assert 'chroma' not in player._hook_pending() and player.hook_idle == set()
    show(player, HD, 3840, 2160)                       # seen running: not checked again at the first size
    assert 'chroma' not in player._hook_pending()


def test_upscale_that_never_runs_where_it_enlarges_is_off_and_says_so(player):
    show(player, HD, 2560, 1440)
    assert 'upscale' in player._hook_pending()
    frames(player, without={'upscale'})
    assert 'upscale' in player.hook_idle and 'upscale' not in player.active_shaders
    assert player.picture_values()['rescale'] == 'On · Lanczos (Upscale did not run)'
    assert any('· Lanczos · Upscale did not run' in line for line in player.processing_lines())
    assert player.notes[-1] == ('Player: Upscale did not run at this picture size (1920×1080 → 2560×1440); '
                                'switched off for this video.')


def test_downscale_that_never_runs_where_it_shrinks_is_off_and_says_so(player):
    show(player, UHD, 2560, 1440)
    assert 'downscale' in player._hook_pending() and 'upscale' not in player._hook_pending()
    frames(player, without={'downscale', 'upscale'})   # Upscale does not run when the picture shrinks
    assert player.hook_idle == {'downscale'} and 'downscale' not in player.active_shaders
    assert player.picture_values()['rescale'] == 'On · Mitchell (Downscale did not run)'
    assert any('· Mitchell · Downscale did not run' in line for line in player.processing_lines())
    assert player.notes[-1] == ('Player: Downscale did not run at this picture size (3840×2160 → 2560×1440); '
                                'switched off for this video.')


def test_scalers_that_run_where_expected_stay_on(player):
    for params, w, h in ((UHD, 2560, 1440), (HD, 2560, 1440), (HD, 1920, 1080)):
        show(player, params, w, h)
        frames(player, without={'downscale'} if params is HD else {'upscale'})
    assert player.hook_idle == set() and player._hook_pending() == {}
    assert player.notes == []


def test_the_doublers_time_without_its_passes_is_not_zero():
    """vo-passes without a DBL pass: the doubler did not render (its time is None, said as such),
    never 0.0 ms per frame."""
    cost = ps.render_cost({'fresh': [{'desc': 'scale', 'avg': 2e6}]})
    assert cost == ps.RenderCost(None, 2.0)
    assert ps.keeps_up(cost, 24)[1] == 'no passes rendered (whole frame 2.0 of 41.7 ms at 24 fps)'


@pytest.mark.integration
def test_a_real_player_turns_off_a_scaler_whose_passes_never_render(tmp_path, monkeypatch):
    """LUXACRIS_INTEGRATION=1, the default GPU API. A real player enlarges a small clip (Double not loaded):
    Upscale's passes are found in mpv's own vo-passes. Downscale is loaded but cannot run while the picture
    enlarges; told it should run here (a forced mismatch, the case the check exists for), the check
    finds no Downscale pass in two newly rendered frames and turns it off, saying so."""
    import time
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    app = QApplication.instance() or QApplication([])
    clip = tmp_path / 'small.y4m'
    w, h = 320, 180
    luma = bytes(16 + (x * 7 + y * 3) % 200 for y in range(h) for x in range(w))
    clip.write_bytes(f'YUV4MPEG2 W{w} H{h} F24:1 Ip A1:1 C420jpeg\n'.encode()
                     + (b'FRAME\n' + luma + bytes([128]) * (w * h // 2)) * 240)     # 10 s: no loop while it reads
    settings = QSettings(str(tmp_path / 's.ini'), QSettings.Format.IniFormat)
    for key in ('deband', 'artifacts', 'denoise'):
        settings.setValue(key, False)
    window = PlayerWindow(str(clip), settings=settings)
    errors = []
    window.backend.error.connect(errors.append)
    # Double not loaded: with its passes mpv's list of a frame is full (VO_PASSES_MAX), which says nothing
    # about a stage it cuts off, so no verdict would come (_hooks_ran)
    window._doubler_shader = lambda bypass=False: None
    real = window._scaler_expected
    window._scaler_expected = lambda kind: (kind == 'downscale' and kind in window.active_shaders
                                            and window.scale_state is not None) or real(kind)
    window.show()

    def wait(cond, timeout=40):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if cond():
                return
            time.sleep(0.02)
        raise AssertionError(f'Timed out: {window.loaded} {window.scale_state} {window.active_shaders} '
                             f'{window._hook_seen} {window.hook_idle} {errors or window.backend.last_log[-1500:]}')

    try:
        wait(lambda: window.loaded and window.position > 0.2 or bool(errors))
        window.backend.set('loop-file', 'inf')
        wait(lambda: window.scale_state is not None and {'upscale', 'downscale'} <= window.active_shaders)
        assert window.scale_state.up, window.scale_state
        wait(lambda: 'downscale' in window.hook_idle)
        assert 'downscale' not in window.active_shaders and not window.downscale_failed
        if real('upscale'):         # Upscale enlarges here (not Double alone at exactly 2×): seen running
            wait(lambda: (window._hook_paths['upscale'], window.scale_state) in window._hook_seen)
        assert 'upscale' not in window.hook_idle and not errors
        assert 'Player: Downscale did not run at this picture size' in window.backend.last_log
    finally:
        window.close()
        app.processEvents()
