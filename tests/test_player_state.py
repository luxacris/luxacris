# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""PlayerWindow's per-video state: each part forgets its own at a new file (`_forget_video_<part>`)."""
import ast
import inspect
import textwrap
import types

import pytest

# What a new file resets (the state each part keeps for one video): a name dropped from a part fails here
RESET = set("""_chroma_said _compile_log _deint_pending _denoise_said _denoise_small _doubler_reach _estimate_held _frame_asking
_frame_out pulldown_copy pulldown_off _film_loading _film_last _film_strikes _film_off_speed
_frame_read _frame_restart _held_failure _hook_paths _hook_request _hook_seen _hook_unverified _layer_said _motion_forms
_motion_over _parse_log _passes_first _picture_rate_said chroma_base_layer chroma_failed chroma_siting deband_choice
deband_failed deint_copy deint_failed deinterlace_active film_copy denoise_failed denoise_format doubler_failed doubler_format
downscale_failed downscale_trc dv_profile field_unchecked field_verdict file_size hook_idle motion_failed motion_slow
motion_sync_active partly_seekable rca_failed rca_format scale_state seekable sharpen_failed sharpen_source stream_bitrate
upscale_failed video_format video_fps video_fps_estimated video_out_gamma video_params""".split())


@pytest.fixture
def player(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    monkeypatch.setattr('luxacris.player_shaders.SHADER_CACHE', tmp_path / 'shaders')
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    monkeypatch.setattr(window.backend, 'set', lambda key, value: None)
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    yield window
    window.settings_menu.hide()
    window.close()


def forgotten(cls):
    """The attributes the `_forget_video` methods set, and the `_init_` parts `_forget_video` runs again (the
    video's own facts), read from their source."""
    names = set()
    again = {n.func.attr for n in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(cls._forget_video))))
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr.startswith('_init_')
             and isinstance(n.func.value, ast.Name) and n.func.value.id == 'self'}
    for name in dir(cls):
        if name.startswith('_forget_video') or name in again:
            tree = ast.parse(textwrap.dedent(inspect.getsource(getattr(cls, name))))
            names |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)
                      and isinstance(n.value, ast.Name) and n.value.id == 'self'}
    return names


def test_a_new_file_keeps_nothing_the_last_one_left(player):
    """Whatever the last file left in a part's state (a failure, a format, a rate, a stage seen) is
    gone after _forget_video: each value is the one it has after a file closes on a new window."""
    names = forgotten(type(player)) - {'_file_serial'}      # counts the files: one more each time
    parts = [n for n in dir(type(player)) if n.startswith('_forget_video_')]
    assert len(parts) >= 5 and RESET <= names, sorted(RESET - names)
    names |= RESET
    player._forget_video()
    fresh = {n: repr(getattr(player, n)) for n in names}
    serial = player._file_serial
    left = object()
    for n in names:
        setattr(player, n, left)
    player._forget_video()
    assert {n: repr(getattr(player, n)) for n in names} == fresh
    assert player._file_serial == serial + 1


def stored(function):
    """The self attributes `function` assigns, read from its source."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
    return {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)
            and isinstance(n.value, ast.Name) and n.value.id == 'self'}


def started(function):
    """The start values `function` sets, run on a bare object (a part whose start values are plain ones: before
    the first apply_picture sets some of them again)."""
    state = types.SimpleNamespace()
    function(state)
    return {name: Typed(value) for name, value in vars(state).items()}


class Typed:
    """A start value that equals another only of the same type (0 is not 0.0, False is not 0)."""

    def __init__(self, value):
        self.value = value

    def __eq__(self, other):
        return type(self.value) is type(other) and self.value == other

    def __repr__(self):
        return repr(self.value)


def test_each_part_sets_up_its_own_state(player, monkeypatch):
    """A part that has moved its start values out of PlayerWindow.__init__ (`_init_<part>`) keeps them all
    there: __init__ sets none of them, and every one its `_forget_video_<part>` resets starts there."""
    from luxacris import chroma, denoise, downscale, field_check, pmp_deband
    from luxacris.app import PlayerWindow
    from luxacris.player_events import EventsMixin
    from luxacris.player_failures import FailuresMixin, PARSE_WAIT_MS
    from luxacris.player_fit import FitMixin
    from luxacris import player_fit
    from luxacris.player_motion import MotionMixin
    from luxacris.player_rate import RateMixin
    from luxacris.player_shaders import ShadersMixin
    # __init__ from the class's source: conftest wraps PlayerWindow.__init__ while tests run
    tree = ast.parse(textwrap.dedent(inspect.getsource(PlayerWindow)))
    init = {n.attr for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name == '__init__'
            for n in ast.walk(f) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)
            and isinstance(n.value, ast.Name) and n.value.id == 'self'}
    motion = stored(MotionMixin._init_motion)
    assert {'backend', 'settings'} <= init                  # __init__ itself was read
    parts = [n.func.attr for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name == '__init__'
             for n in ast.walk(f) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr.startswith('_init_')]
    assert len(parts) > 15 and len(parts) == len(set(parts)), parts       # each part set up once
    assert not init & motion, sorted(init & motion)
    assert stored(MotionMixin._forget_video_motion) <= motion
    # besides Motion's own, what it last sent to mpv: the sync mode and the screen's share in the audio delay
    assert {n for n in motion if not n.startswith(('motion', '_motion'))} == {'_sent_video_sync', '_screen_lag_sent'}
    assert (player.motion_running, player.motion_runs) == (False, None)
    assert player._motion_timer.interval() == player.MOTION_POLL_MS and not player._motion_timer.isActive()
    assert player._motion_timer.receivers('2timeout()') == 1                 # it polls (_motion_poll)
    fit = stored(FitMixin._init_fit)
    assert not init & fit, sorted(init & fit)
    assert not motion & fit
    assert stored(FitMixin._tier_reset) <= fit
    assert stored(FitMixin._tier_replan) <= fit                               # the plan it last followed
    assert started(FitMixin._init_fit)['_tier_plan_seen'].value is None
    assert (player.tier_steps, player.tier_drops, player._tier_taken) == ((), False, [])
    assert len(player._tier_play) == 12 and player._power_notify is None
    assert player._tier_power is None                                         # read before the first key
    restore = stored(ShadersMixin._init_rca)
    assert not init & restore, sorted(init & restore)
    assert restore == {'rca_format', 'artifact_status', 'rca_failed', 'rca_error', 'rca_mma', 'rca_mma_failed',
                       'rca_may_idle', 'rca_tier', 'rca_warmup', '_rca_hold'}   # a dropped one fails here
    assert player._rca_hold is None                                              # Auto RCA steps aside for nothing
    assert not restore & (motion | fit)
    assert (player.rca_failed, player.rca_mma, player.rca_tier, player.rca_warmup) == (False, False, None, None)
    assert player.rca_choice.preset is None and not player.rca_final              # _reset_rca_auto ran
    double = stored(ShadersMixin._init_doubler)
    assert double == {'doubler_format', 'doubler_model', 'doubler_off', 'doubler_stepped', 'doubler_asked',
                      'doubler_failed', '_doubler_reach', '_doubler_wanted', 'doubler_up', '_max_up_wait',
                      '_max_up_failed', 'doubler_unwritten'}
    assert started(ShadersMixin._init_doubler)['doubler_unwritten'].value is False
    assert (player.doubler_up, player._max_up_wait, player.tier_up) == (False, False, False)
    assert {n: started(ShadersMixin._init_doubler)[n] for n in ('_doubler_reach', '_doubler_wanted')} == {
        '_doubler_reach': None, '_doubler_wanted': None}
    assert not init & double, sorted(init & double)
    from luxacris import doubler
    assert not player.doubler_failed and player.doubler_format == doubler.video_format(None)
    cost = stored(FitMixin._init_cost)
    assert cost == {'doubler_mma', 'doubler_mma_failed', 'doubler_cost', '_doubler_reading', '_cost_request', '_cost_asked',
                    '_cost_samples', '_cost_skipped', '_tier_since', '_cost_last', '_tier_counted_at', '_cost_shader',
                    '_cost_chain', '_cost_timer', '_tier_ahead_timer', '_redraw_seen', '_redraw_live'}
    assert not init & cost, sorted(init & cost)
    assert not cost & (motion | fit | restore | double)
    assert player._cost_timer.interval() == player.COST_MS and player._cost_timer.receivers('2timeout()') == 1
    ahead = player._tier_ahead_timer
    assert ahead.isSingleShot() and not ahead.isActive() and ahead.receivers('2timeout()') == 1
    assert (player.doubler_mma, player.doubler_mma_failed, player._cost_samples, player._cost_skipped,
            player._cost_asked[0]) == (False, '', 0, 0, None)
    store = stored(ShadersMixin._init_shader_store)
    assert store == {'_mma_unwritten', '_mma_verdict', '_shader_files', '_shader_jobs', '_shader_errors',
                     '_shader_pool'}
    assert not init & store, sorted(init & store)
    assert not store & (motion | fit | restore | double | cost)
    assert (player._mma_unwritten, player._mma_verdict, player._shader_errors) == (set(), None, {})
    assert player.receivers('2shader_written(PyObject,PyObject,QString)') == 1          # _shader_ready
    dith = stored(ShadersMixin._init_dither)
    assert dith == {'dither_status', 'dither_failed', '_stages_state', '_stages_frames', '_tier_dither', '_stages_token',
                    '_target_seen', 'output_float32_on', 'dither_method', '_dither_planned', 'dither_stepped',
                    'swapchain_format', 'output_depth'}
    assert not init & dith, sorted(init & dith)
    assert not dith & (motion | fit | restore | double | cost | store)
    assert (player.dither_failed, player._stages_state, player._stages_frames, player._target_seen) == (
        False, 'unchecked', 0, False)
    dither_start = started(ShadersMixin._init_dither)
    assert {n: dither_start[n] for n in ('dither_method', '_dither_planned', 'dither_stepped', 'swapchain_format',
                                         'output_depth')} == {
        'dither_method': None, '_dither_planned': None, 'dither_stepped': False, 'swapchain_format': '',
        'output_depth': None}
    # a new mpv: its output stages unchecked again, as on a new window
    new_mpv = started(ShadersMixin._new_mpv_dither)
    assert new_mpv == {n: dither_start[n].value for n in ('_stages_state', '_stages_token', '_target_seen')}
    restart = stored(EventsMixin._init_restart)
    assert restart == {'_restarts', 'restart_pending', '_restart_generation', '_restart_timer', '_resume',
                       '_parked', 'stopped_after_loss', '_stop_what', 'renderer_notice', '_notice_base', '_notice_osd'}
    assert not init & restart, sorted(init & restart)
    assert not restart & (motion | fit | restore | double | cost | store | dith)
    assert (player._restarts, player.restart_pending, player._restart_generation, player._resume, player._parked,
            player.stopped_after_loss, player._stop_what, player.renderer_notice, player._notice_base,
            player._notice_osd) == ([], False, None, None, False, False, "", None, "", None)
    assert player._restart_timer.isSingleShot() and player._restart_timer.receivers('2timeout()') == 1
    sharp = stored(ShadersMixin._init_sharpen)
    assert sharp == {'sharpen_failed', 'sharpen_strength', 'sharpen_hdr', 'sharpen_source',
                     'sharpen_status', 'sharpen_at', 'sharpen_chosen', 'sharpen_restored'}
    assert not init & sharp, sorted(init & sharp)
    assert not sharp & (motion | fit | restore | double | cost | store | dith | restart)
    assert started(ShadersMixin._init_sharpen) == {
        'sharpen_failed': False, 'sharpen_strength': None,
        'sharpen_hdr': False, 'sharpen_source': False, 'sharpen_status': '',
        'sharpen_at': 'OUTPUT', 'sharpen_chosen': None, 'sharpen_restored': (False, False)}
    noise = stored(ShadersMixin._init_denoise)
    assert noise == {'denoise_format', 'denoise_failed', 'denoise_error', 'denoise_status', '_denoise_said',
                     'denoise_active', '_denoise_wait', '_denoise_small', '_denoise_prewarm_pending'}
    assert not init & noise, sorted(init & noise)
    assert not noise & (motion | fit | restore | double | cost | store | dith | restart | sharp)
    assert started(ShadersMixin._init_denoise) == {
        'denoise_format': denoise.video_format(None), 'denoise_failed': False, 'denoise_error': '',
        'denoise_status': '', '_denoise_said': '', 'denoise_active': None, '_denoise_wait': False, '_denoise_small': False,
        '_denoise_prewarm_pending': False}
    scale = stored(ShadersMixin._init_downscale_upscale)
    assert scale == {'downscale_trc', 'downscale_failed', 'downscale_error', 'upscale_failed', 'upscale_error'}
    assert not init & scale, sorted(init & scale)
    assert not scale & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise)
    assert started(ShadersMixin._init_downscale_upscale) == {
        'downscale_trc': downscale.transfer(None), 'downscale_failed': False, 'downscale_error': '',
        'upscale_failed': False, 'upscale_error': ''}
    chro = stored(ShadersMixin._init_chroma)
    assert not init & chro, sorted(init & chro)
    assert not chro & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale)
    assert started(ShadersMixin._init_chroma) == {
        'chroma_siting': chroma.siting(None), 'chroma_failed': False, 'chroma_off': '', 'chroma_base_layer': False,
        'spline36_chroma': False, '_chroma_said': '', '_chroma_warm_jobs': ()}
    band = stored(ShadersMixin._init_deband)
    assert not init & band, sorted(init & band)
    assert not band & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                       | chro)
    fmt = pmp_deband.video_format(None)
    assert started(ShadersMixin._init_deband) == {
        'video_format': fmt, 'deband_choice': pmp_deband.choose(fmt, pmp_deband.Source()), 'deband_status': '',
        'deband_failed': False, 'deband_error': '', 'deband_active': None, 'deband_preset': None,
        '_deband_wait': False, '_deband_timer': None}
    rate = stored(RateMixin._init_rate)
    assert rate == {'deinterlace_active', 'field_check', 'field_verdict', 'field_unchecked', '_picture_rate_said',
                    '_picture_rate_queued', '_frame_out', '_frame_read', '_frame_asking', '_frame_restart',
                    '_file_serial', 'video_fps', 'video_fps_estimated', '_estimate_held', 'deint_copy',
                    'deint_failed', '_deint_pending', 'film_copy', 'pulldown_copy', 'pulldown_off', '_film_sent',
                    '_film_loading', '_film_last', '_film_strikes', '_film_off_speed', '_film_speed_at',
                    '_film_cache_at'}
    assert stored(RateMixin._forget_video_rate) <= rate
    assert not init & rate, sorted(init & rate)
    assert not rate & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                       | chro | band)
    assert isinstance(player.field_check, field_check.FieldCheck) and player.field_check.parent() is player
    assert player.field_check.receivers('2finished(PyObject,PyObject)') == 1           # _fields_checked
    assert tuple(Typed(v) for v in (
        player.deinterlace_active, player.field_verdict, player.field_unchecked, player._picture_rate_said,
        player._picture_rate_queued, player._frame_out, player._frame_read, player._frame_asking,
        player._frame_restart, player._file_serial, player.video_fps, player.video_fps_estimated,
        player._estimate_held, player.deint_copy, player.deint_failed, player._deint_pending, player.film_copy,
        player.pulldown_copy, player.pulldown_off, player._film_sent, player._film_loading, player._film_last,
        player._film_strikes, player._film_off_speed, player._film_speed_at, player._film_cache_at)) == (
        None, None, '', None, False, None, False, 0, False, 0, None, False, None, '', False, False, '', '', '', '',
        False, None, (0, 0), None, float('-inf'), float('-inf'))
    fail = stored(FailuresMixin._init_failures)
    assert fail == {'_fallback_at', '_compile_log', '_glsl_error', '_held_failure', '_parse_log', '_parse_timer',
                    'disabled_listed'}
    assert stored(FailuresMixin.read_disabled_shaders) <= fail
    assert Typed(player.disabled_listed) == False                                # nothing read before mpv runs
    assert not init & fail, sorted(init & fail)
    assert not fail & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                       | chro | band | rate)
    assert tuple(Typed(v) for v in (player._fallback_at, player._compile_log, *player._glsl_error,
                                    player._held_failure, player._parse_log)) == (0.0, None, "", 0.0, None, None)
    assert type(player._glsl_error) is tuple
    # a new video resets the failures of other parts too: each starts in its part
    from luxacris.player_picture import PictureMixin
    assert stored(FailuresMixin._forget_video_failures) <= (fail | band | restore | chro | scale | sharp | motion
                                                            | noise | double | stored(PictureMixin._init_picture))
    # and the formats and Auto choices of each shader part; what Deband and Denoise set later starts there too
    assert stored(ShadersMixin._forget_video_formats) <= band | restore | chro | scale | sharp | noise | double
    assert stored(ShadersMixin._deband_request_later) | stored(ShadersMixin._debander_setting) <= band
    assert stored(ShadersMixin._denoise_shader) <= noise
    timer = player._parse_timer
    assert timer.isSingleShot() and timer.interval() == PARSE_WAIT_MS and timer.receivers('2timeout()') == 1
    from luxacris.player_prepare import PrepareMixin
    prep = stored(PrepareMixin._init_prepare)
    assert prep == {'preparation', '_prepared_failed', '_preparing', '_warm_failed', '_hdr_ahead_timer',
                    '_hdr_ahead_fit_since', '_matrix_runner', '_matrix_checking', '_renderer_awaited', 'prepare_overlay',
                    'warm_host', '_prepare_record', '_prepare_lock', '_prepare_timer', '_prepare_screen',
                    '_prepare_waiting_idle', '_failed_fingerprint', '_playback', '_work_watch', '_prepare_waiting_peer',
                    '_prepare_pause', '_running_renderers', '_draining', '_release_pending', '_close_after_workers'}
    assert not init & prep, sorted(init & prep)
    assert not prep & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                       | chro | band | rate | fail)
    assert stored(PrepareMixin._hdr_ahead_later) | stored(PrepareMixin._hdr_ahead) <= prep  # its later state
    assert started(PrepareMixin._init_prepare) == {'preparation': None, '_prepared_failed': {}, '_preparing': [],
                                                   '_warm_failed': {}, '_hdr_ahead_timer': None,
                                                   '_hdr_ahead_fit_since': None, '_matrix_runner': None,
                                                   '_matrix_checking': None, '_renderer_awaited': False,
                                                   'prepare_overlay': None, 'warm_host': None, '_prepare_record': None,
                                                   '_prepare_lock': None, '_prepare_timer': None, '_prepare_screen': False,
                                                   '_prepare_waiting_idle': False, '_failed_fingerprint': None,
                                                   '_playback': None, '_work_watch': None, '_prepare_waiting_peer': False,
                                                   '_prepare_pause': False, '_running_renderers': set(), '_draining': set(), '_release_pending': False, '_close_after_workers': False}
    from luxacris.player_passes import PassesMixin
    passes = stored(PassesMixin._init_passes)
    assert passes == {'_passes_generation', '_passes_after', '_passes_first', '_shown_params', '_passes_timer',
                      '_hook_stages'}
    assert not init & passes, sorted(init & passes)
    assert not passes & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                         | chro | band | rate | fail | prep)
    hooks = stored(PassesMixin._init_hooks)
    assert hooks == {'hook_idle', '_hook_seen', '_hook_misses', '_hook_from', '_hook_request', '_hook_sig',
                     '_hook_scale', '_hook_generation', '_hook_asked', '_hook_full', '_hook_unverified',
                     '_hook_chain', '_hook_timer', '_hook_paths'}
    assert not init & hooks, sorted(init & hooks)
    assert not hooks & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                        | chro | band | rate | fail | prep | passes)
    assert stored(PassesMixin._forget_video_hooks) | stored(PassesMixin._hook_reset) <= hooks
    from PySide6.QtCore import QObject

    class Bare(QObject):                       # a window's own start, before the first picture resets the check
        HOOK_CHECK_MS, PASSES_MS = PassesMixin.HOOK_CHECK_MS, PassesMixin.PASSES_MS

        def _check_hooks(self):
            called.append('_check_hooks')

        def _query_signal_passes(self):
            called.append('_query_signal_passes')
    bare, called = Bare(), []
    PassesMixin._init_passes(bare)
    assert {n: Typed(v) for n, v in vars(bare).items() if n in passes - {'_passes_timer'}} == {
        '_passes_generation': 0, '_passes_after': 0.0, '_passes_first': False, '_shown_params': None,
        '_hook_stages': {}}
    assert bare._passes_timer.parent() is bare
    bare._passes_timer.timeout.emit()
    assert called == ['_query_signal_passes']
    timer = player._passes_timer
    assert timer.isSingleShot() and timer.interval() == player.PASSES_MS and not timer.isActive()
    assert timer.receivers('2timeout()') == 1                                  # it reads (_query_signal_passes)
    PassesMixin._init_hooks(bare)
    assert {n: Typed(v) for n, v in vars(bare).items() if n in hooks - {'_hook_timer'}} == {
        'hook_idle': set(), '_hook_seen': set(), '_hook_misses': 0, '_hook_from': 0.0, '_hook_request': None,
        '_hook_sig': None, '_hook_scale': None, '_hook_generation': 0, '_hook_asked': 0, '_hook_full': 0,
        '_hook_unverified': set(), '_hook_chain': None, '_hook_paths': {}}
    assert bare._hook_timer.parent() is bare
    bare._hook_timer.timeout.emit()
    assert called == ['_query_signal_passes', '_check_hooks']
    timer = player._hook_timer
    assert timer.isSingleShot() and timer.interval() == player.HOOK_CHECK_MS and not timer.isActive()
    assert timer.receivers('2timeout()') == 1                                  # it checks (_check_hooks)
    from luxacris.player_info import InfoMixin
    from luxacris import picture_status
    info = stored(InfoMixin._init_info)
    assert info == {'info_visible', 'info_timer', 'frame_counts', 'info_gpu_ms', '_layer_said', '_info_font',
                    'drops_timer', '_drops_seen', '_drops_seen_at', '_drops_run', '_drops_quiet', '_drops_lines',
                    'drops_latest'}
    assert not init & info, sorted(init & info)
    assert not info & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                       | chro | band | rate | fail | prep | passes | hooks)
    assert stored(InfoMixin._forget_passes) <= info | passes | cost     # what a new chain's reads start again
    assert started(InfoMixin._forget_video_info) == {'_layer_said': {}, '_drops_seen': None,    # said again for the
                                                     '_drops_seen_at': None,
                                                     '_drops_quiet': 0.0, '_drops_lines': 0,    # next file, counted
                                                     'drops_latest': []}                         # anew
    assert (stored(InfoMixin._drops_start) | stored(InfoMixin._drops_restart) | stored(InfoMixin._drops_read)
            | stored(InfoMixin._drops_note)) <= info

    class Shown(QObject):
        INFO_INTERVAL_MS, DROPS_INTERVAL_MS = InfoMixin.INFO_INTERVAL_MS, InfoMixin.DROPS_INTERVAL_MS

        def _show_info(self):
            called.append('_show_info')

        def _query_drops(self):
            called.append('_query_drops')
    shown = Shown()
    InfoMixin._init_info(shown)
    assert {n: Typed(v) for n, v in vars(shown).items() if n in info - {'info_timer', 'drops_timer'}} == {
        'info_visible': False, 'frame_counts': {}, 'info_gpu_ms': None, '_layer_said': {},
        '_info_font': picture_status.OSD_FONT_SIZE, '_drops_seen': None, '_drops_seen_at': None,
        '_drops_run': 0, '_drops_quiet': 0.0, '_drops_lines': 0, 'drops_latest': []}
    assert shown.drops_timer.parent() is shown and not shown.drops_timer.isActive()
    shown.drops_timer.timeout.emit()
    assert called[-1] == '_query_drops'
    timer = player.drops_timer
    assert not timer.isSingleShot() and timer.interval() == player.DROPS_INTERVAL_MS and not timer.isActive()
    assert timer.receivers('2timeout()') == 1                                  # it reads (_query_drops)
    assert shown.info_timer.parent() is shown
    shown.info_timer.timeout.emit()
    assert called[-1] == '_show_info'
    timer = player.info_timer
    assert not timer.isSingleShot() and timer.interval() == player.INFO_INTERVAL_MS and not timer.isActive()
    assert timer.receivers('2timeout()') == 1
    from luxacris.config import PLAIN_SCALER
    from luxacris.player_picture import PictureMixin
    picture = stored(PictureMixin._init_picture)
    assert not init & picture, sorted(init & picture)
    assert not picture & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                          | chro | band | rate | fail | prep | passes | hooks | info)
    assert started(PictureMixin._init_picture) == {
        '_picture_signature': None, '_sigmoid_inputs': (PLAIN_SCALER, PLAIN_SCALER, (), False),
        '_picture_batch': False, '_chain_kinds': {}, 'active_shaders': set(),
        '_sent_deinterlace': None, '_drag': None, 'output_built': None, 'levels_status': '',
        'levels_mapped': None,
        '_shader_opts': {}, '_shader_opts_sent': None}
    from luxacris import subtitle_size, subtitle_text
    from luxacris.player_subtitles import SubtitlesMixin
    subs = stored(SubtitlesMixin._init_subtitles)
    assert not init & subs, sorted(init & subs)
    assert not subs & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                       | chro | band | rate | fail | prep | passes | hooks | info | picture)
    assert started(SubtitlesMixin._init_subtitles) == {
        'console_lift': 0, '_subtitles_sent': {}, 'subtitle_preference': None, 'external_subtitles': [],
        'restore_subtitle': False, 'last_sid': None, 'last_shown': None, 'own_captions': None, 'audio_tracks': None,
        'audio_language': None,
        'subtitle_style': subtitle_size.DEFAULT, 'subtitle_text': subtitle_text.DEFAULT, 'subtitle_mode': 'auto',
        'subtitle_outcome': None, '_auto_subtitle': False, 'captions_chosen': None, '_handed_over': None, 'secondary_sid': 'no',
        'secondary_preference': None}
    from PySide6.QtCore import QLocale
    from luxacris.player_source import Opener, SourceMixin
    source = stored(SourceMixin._init_source)
    assert not init & source, sorted(init & source)
    assert not source & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                         | chro | band | rate | fail | prep | passes | hooks | info | picture | subs)
    # an open starts these again for its file, and so does an entry of a page's playlist (_new_video)
    assert stored(SourceMixin._new_video) >= {'media_tracks', 'original_language', 'chapters'}
    open_calls = {node.func.attr for node in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(
        SourceMixin.open_source)))) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
    assert '_new_video' in open_calls
    assert stored(SourceMixin.set_storyboard) == {'storyboard'}
    pruned = []
    monkeypatch.setattr('luxacris.player_source.signin.prune', lambda: pruned.append(True))
    opens = QObject()                                       # the opener is a child of the window
    SourceMixin._init_source(opens)
    assert {n: Typed(v) for n, v in vars(opens).items() if n in source - {'_opener'}} == {
        'signin_file': None, 'signin_leftovers': [], 'opened_from': 'own', 'media_tracks': [],
        'account_language': QLocale.system().bcp47Name(), 'original_language': '', 'storyboard': None, 'page_stream': '',
        'chapters': [], '_open_count': 0}
    assert pruned == [True]                                       # a past session's sign-in files go
    assert type(opens._opener) is Opener and opens._opener.parent() is opens and opens._opener.pending is None
    assert type(player._opener) is Opener and player._opener.parent() is player
    video = stored(EventsMixin._init_video)
    assert not init & video, sorted(init & video)
    assert not video & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                        | chro | band | rate | fail | prep | passes | hooks | info | picture | subs | source)
    assert started(EventsMixin._init_video) == {
        'video_params': None, 'dv_profile': None, 'video_out_gamma': None, 'file_size': 0, 'stream_bitrate': 0.0,
        'seekable': None, 'partly_seekable': None}
    renderer = stored(EventsMixin._init_renderer)
    assert not init & renderer, sorted(init & renderer)
    assert not renderer & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise
                           | scale | chro | band | rate | fail | prep | passes | hooks | info | picture | subs
                           | source | video)
    assert not renderer & forgotten(type(player))                  # the session's, not a file's
    assert started(EventsMixin._init_renderer) == {
        'hwdec': '', 'gpu_context': '', 'gpu_fallback': '', 'display_fps': None}
    assert not video & stored(EventsMixin._forget_video)          # a new file's facts start again through the part
    from luxacris.player_stages import StagesMixin
    sizing = stored(StagesMixin._init_scaling)
    assert not init & sizing, sorted(init & sizing)
    assert not sizing & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                         | chro | band | rate | fail | prep | passes | hooks | info | picture | subs | source
                         | video | renderer)

    class Sized(QObject):
        SCALING_MS = StagesMixin.SCALING_MS

        def _scaling_changed(self):
            called.append('_scaling_changed')
    sized = Sized()
    StagesMixin._init_scaling(sized)
    assert {n: Typed(v) for n, v in vars(sized).items() if n in sizing - {'_scaling_timer'}} == {
        'osd_dimensions': None, 'video_crop': [None, None], 'scale_state': None}
    assert sized._scaling_timer.parent() is sized and not sized._scaling_timer.isActive()   # made idle
    sized._scaling_timer.timeout.emit()
    assert called[-1] == '_scaling_changed'
    timer = player._scaling_timer
    assert timer.isSingleShot() and timer.interval() == player.SCALING_MS     # (a resize may have started it)
    assert timer.receivers('2timeout()') == 1
    from luxacris import player_display
    screen = stored(player_display.DisplayMixin._init_display)
    assert not init & screen, sorted(init & screen)
    assert not screen & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                        | chro | band | rate | fail | prep | passes | hooks | info | picture | subs | source
                        | video | renderer | sizing)
    assert not screen & forgotten(type(player))                     # the window's, not a file's
    assert player.target_params is None and type(player.display) is player_display.DisplayIntegration
    assert player.display.window is player and player._display_filter.changed == player.display_message
    timer = player._display_timer
    assert timer.isSingleShot() and timer.interval() == player.DISPLAY_CHANGE_MS and not timer.isActive()
    assert timer.receivers('2timeout()') == 1

    filters, removed = [], []

    class Application:
        def installNativeEventFilter(self, f):
            filters.append(f)

        def removeNativeEventFilter(self, f):
            removed.append(f)
    monkeypatch.setattr(player_display, 'QCoreApplication', types.SimpleNamespace(instance=Application))

    class Screen(QObject):
        DISPLAY_CHANGE_MS = player_display.DisplayMixin.DISPLAY_CHANGE_MS
        display_class = staticmethod(lambda window: ('display', window))    # the class a window names is the one made

        def display_message(self):
            called.append('display_message')

        def _display_settled(self):
            called.append('_display_settled')
    bare = Screen()
    player_display.DisplayMixin._init_display(bare)
    assert bare.target_params is None and bare.display == ('display', bare)
    assert filters == [bare._display_filter] and bare._display_timer.parent() is bare
    bare._display_filter.changed()
    bare._display_timer.timeout.emit()
    assert called[-2:] == ['display_message', '_display_settled']
    bare.destroyed.emit()
    assert removed == filters                                      # a deleted window's filter is gone
    power = stored(FitMixin._init_power)
    assert not init & power, sorted(init & power)
    assert not power & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                        | chro | band | rate | fail | prep | passes | hooks | info | picture | subs | source
                        | video | renderer | sizing | screen)
    assert not power & forgotten(type(player))                     # the window's, not a file's
    assert player._power_filter.changed == player._power_timer.start and player._power_notify_held == []
    timer = player._power_timer
    assert timer.isSingleShot() and timer.interval() == 0 and timer.receivers('2timeout()') == 1
    monkeypatch.setattr(player_fit, 'QCoreApplication', types.SimpleNamespace(instance=Application))
    stopped = []
    monkeypatch.setattr(player_fit, 'quality_tiers', types.SimpleNamespace(stop_notify=stopped.append))

    class Powered(QObject):
        def power_message(self):
            called.append('power_message')
    filters.clear()
    removed.clear()
    powered = Powered()
    FitMixin._init_power(powered)
    assert filters == [powered._power_filter] and powered._power_timer.parent() is powered
    powered._power_filter.changed()
    assert powered._power_timer.isActive()
    powered._power_timer.stop()
    powered._power_timer.timeout.emit()
    assert called[-1] == 'power_message'
    powered._power_notify_held.append(1234)
    powered.destroyed.emit()
    assert removed == filters and stopped == [1234]               # a deleted window gives up both
    playing = stored(SourceMixin._init_playback)
    assert not init & playing, sorted(init & playing)
    assert not playing & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                          | chro | band | rate | fail | prep | passes | hooks | info | picture | subs | source
                          | video | renderer | sizing | screen | power)
    assert started(SourceMixin._init_playback) == {
        'source': '', 'opened_video': None, 'source_titles': {}, 'position': 0.0, 'duration': 0.0, 'paused': False,
        '_pause_request': None, 'loaded': False, 'loading': False}
    from luxacris.player_controls import ControlsMixin
    controls = stored(ControlsMixin._init_controls)
    assert not init & controls, sorted(init & controls)
    assert not controls & (motion | fit | restore | double | cost | store | dith | restart | sharp | noise | scale
                           | chro | band | rate | fail | prep | passes | hooks | info | picture | subs | source
                           | video | renderer | sizing | screen | power | playing)
    assert started(ControlsMixin._init_controls) == {'_chapter_now': -1, '_moves': [], '_key_repeat': False,
                                                     '_mpv_seeking': False, '_stepping': False}
    assert player._moves == []                                     # the window ran it
    from luxacris.local_app import LocalPlayerWindow
    every = set().union(*(stored(getattr(PlayerWindow, n)) for n in dir(PlayerWindow) if n.startswith('_init_')))
    again = stored(LocalPlayerWindow._init_local) & (every | init)
    assert not again, sorted(again)                                # the Local Player's own start values only
