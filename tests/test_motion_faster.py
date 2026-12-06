# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Motion for frames faster than the refreshes (docs/plugins/motion.md, "Frames faster than the refreshes"): which
form runs, its texts, Fit to this GPU's step-down and cache, the too-slow rule and the sound's timing."""
import time
from pathlib import Path

import pytest

from luxacris import motion, quality_tiers as qt
from luxacris.picture_status import Scaling
from luxacris.player_motion import EVERY_FRAME, FASTER_LINE, OVER_SHOWN, faster_off, motion_offered
from test_motion import counting, poll, youtube_player

# a 1080p SDR video as hardware decoding hands it over (two planes, 8 bits)
NV12 = {'w': 1920, 'h': 1080, 'pixelformat': 'nv12', 'colormatrix': 'bt.709', 'colorlevels': 'limited',
        'gamma': 'bt.1886', 'primaries': 'bt.709'}
FULL_1080 = {'w': 1920, 'h': 1080, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
FULL_2160 = {'w': 3840, 'h': 2160, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
UHD_NV12 = {**NV12, 'w': 3840, 'h': 2160}


@pytest.mark.parametrize('hz, fps, speed, kind', [
    (120.0, 150.0, 1.0, 'faster'), (120.0, 60.0, 2.5, 'faster'), (60.0, 60.0, 1.25, 'faster'),
    (120.0, 119.88, 1.25, 'faster'), (120.0, 230.0, 1.0, 'faster'),
    (120.0, 120.0, 1.0, 'whole'), (120.0, 240.0, 1.0, 'whole'), (60.0, 180.0, 1.0, 'whole'),
    (120.0, 120.5, 1.0, 'whole'), (120.0, 239.0, 1.0, 'whole'), (120.0, 360.0, 1.0, 'whole'),
    (120.0, 300.0, 1.0, 'over2'), (60.0, 60.0, 2.5, 'over2'), (120.0, 264.0, 1.0, 'over2'),
    (120.0, 420.0, 1.0, 'over3'), (60.0, 60.0, 3.9, 'over3'),
    (120.0, 520.0, 1.0, 'over'), (60.0, 60.0, 4.5, 'over'),
    (120.0, 23.976, 1.0, 'slower')])
def test_the_frames_a_refresh_decide_the_case(hz, fps, speed, kind):
    frames = motion.frames_per_refresh(hz, fps, speed)
    offered = motion_offered(hz, fps, speed)
    forms = {'faster': (motion.FULL, motion.LIGHTER), 'over2': (motion.OVER2,), 'over3': (motion.OVER3,)}
    assert motion.faster_runs(hz, fps, speed) == (kind in forms)
    assert motion.faster_form(hz, fps, speed) == forms.get(kind)
    if kind in forms:
        assert [(s.rate, s.every) for s in offered] == [(hz, 1)]      # one picture a refresh
    elif kind == 'slower':
        assert offered and all(s.ratio >= 1 for s in offered)
    else:
        assert offered == [] and (frames >= motion.FASTER[1]) == (kind == 'over' or frames >= 1.98)


def test_a_form_runs_at_the_sizes_it_has():
    """The forms over 2 and over 3 frames a refresh up to motion.SOURCE_MAX, the forms between 1 and 2 at any size:
    the generator refuses what has_form refuses (the player and the preparation ask has_form)."""
    for form in (motion.FULL, motion.LIGHTER):
        assert motion.has_form(7680, 4320, form)
        assert motion.generate(3842, 2160, 'sdr', False, form)
    for form in (motion.OVER2, motion.OVER3):
        assert motion.has_form(3840, 2160, form)
        for size in ((3842, 2160), (3840, 2162)):
            assert not motion.has_form(*size, form)
            with pytest.raises(ValueError):
                motion.generate(*size, 'sdr', False, form)


def test_an_over_form_is_judged_at_the_pictures_width_and_height(tmp_path, monkeypatch):
    """The player asks has_form with the picture's width, then its height: at 2560x1440 the form over 2 frames
    a refresh runs (as 1440x2560, taller than motion.SOURCE_MAX, it would not)."""
    window, props = faster_player(tmp_path, monkeypatch)
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window, fps=300.0, dims={'w': 2560, 'h': 1440, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0})
        assert ours(props) == [motion.shader_name(2560, 1440, faster=motion.OVER2)]
    finally:
        window.close()


def test_only_a_video_turned_by_90_degrees_keeps_the_frames_from_motion():
    """libplacebo renders the frames mpv skips through the whole chain for every video (HDR, any format and size,
    turned upside down) but one turned by 90°."""
    for params in (NV12, {**NV12, 'gamma': 'pq', 'primaries': 'bt.2020'}, {**NV12, 'pixelformat': 'yuv420p'},
                   {**NV12, 'w': 4096, 'h': 2160}, {**NV12, 'rotate': 180}, {}, None):
        assert faster_off(params) == ''
    for rotate in (90, 270, '90'):
        assert faster_off({**NV12, 'rotate': rotate}) == 'frames skipped: not for a video turned by 90° yet'


def faster_player(tmp_path, monkeypatch, build=True):
    window, props, settings = youtube_player(tmp_path, monkeypatch)
    monkeypatch.setattr(window, '_motion_next_frames', lambda: build)
    notes = []
    monkeypatch.setattr(window, '_player_note', notes.append)
    window.notes = notes
    return window, props


def playing(window, hz=120.0, fps=150.0, dims=FULL_1080, params=NV12):
    window.video_params = dict(params)
    window.osd_dimensions = dict(dims)
    window.display_fps = hz
    window.video_fps = fps
    window.loaded = True
    window.apply_picture()


def ours(props):
    from conftest import effects
    return [Path(s).name for s in effects(props['glsl-shaders']) if Path(s).name.startswith('motion-')]


def test_smooth_and_partial_use_every_frame_and_say_so(tmp_path, monkeypatch):
    from luxacris.player_ui import picture_rows
    window, props = faster_player(tmp_path, monkeypatch)
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth'})
        assert ours(props) == [motion.shader_name(1920, 1080, faster=motion.FULL)]
        assert '-f2-' in ours(props)[0]
        assert window.motion_status == 'Smooth · every frame used · 150 fps on 120 Hz'
        assert window.picture_values()['motion'] == 'Smooth · every frame used'
        assert 'Motion: Smooth · every frame used · 150 fps on 120 Hz' in window.processing_lines()
        opts = props['glsl-shader-opts']
        assert opts['motion_level'] == str(motion.LEVEL_IDS['smooth']) and float(opts['motion_f']) == 1.25
        assert not {'motion_sw', 'motion_sh', 'motion_c', 'motion_b'} & set(opts)       # the video's format: none
        assert props['video-sync'] == 'display-resample'
        assert props['audio-delay'] == round(1 / 150, 3)      # one source frame, no held picture
        slider = next(r for r in picture_rows(window, 'motion') if r['kind'] == 'slider')
        assert [r['title'] for r in slider['steps']] == ['120 fps · 0.8×']     # one step: no slider drawn
        line = window.motion_menu()['rateLine']
        assert line.startswith("The video's frames come faster than the display's refreshes: one picture a refresh")
        window.set_picture({'motion': 'Partial'})
        assert window.motion_status == 'Partial · every frame used · 150 fps on 120 Hz'
        assert props['glsl-shader-opts']['motion_level'] == str(motion.LEVEL_IDS['partial'])
        # Remove judder: every frame is already shown for the same time (one a refresh)
        window.set_picture({'motion': 'Remove judder'})
        assert not ours(props) and window.motion_status.startswith('Not needed · ')
        window.set_picture({'motion': 'Smooth'})
        # above 1920x1080 the lighter form starts (a 2160p video at its size)
        playing(window, dims=FULL_2160, params=UHD_NV12)
        assert ours(props) == [motion.shader_name(3840, 2160, faster=motion.LIGHTER)]
        assert window.motion_status == 'Smooth · every frame used, lighter for this GPU · 150 fps on 120 Hz'
        assert window.picture_values()['motion'] == 'Smooth · every frame used, lighter for this GPU'
        # the full display rate is one picture a refresh; a cap below it leaves none
        window.set_motion_cap(60)
        assert not ours(props) and window.motion_status.startswith('Off · capped at 60 fps')
        window.set_motion_cap(None)
        assert ours(props)
    finally:
        window.close()


@pytest.mark.parametrize('change, status, row', [
    ({'fps': 520.0}, 'Off · frames skipped: more than 4 frames a refresh', 'Off · over 4 frames a refresh'),
    ({'params': {**NV12, 'rotate': 90}}, 'Off · frames skipped: not for a video turned by 90° yet',
     'Off · not for a turned video'),
    ({'fps': 300.0, 'dims': {**FULL_2160, 'w': 5120, 'h': 2880}},
     'Off · frames skipped: not above 3840×2160 at over 2 frames a refresh', 'Off · not above 3840×2160'),
    ({'build': False}, 'Off · frames skipped: this mpv build does not pass every frame to Motion',
     'Off · not with this mpv build'),
    ({'build': False, 'fps': 300.0}, 'Off · frames skipped: this mpv build does not pass every frame to Motion',
     'Off · not with this mpv build')])
def test_where_it_cannot_run_motion_is_off_and_says_why(tmp_path, monkeypatch, change, status, row):
    """Off means off: frames are skipped as mpv skips them, nothing else runs in Motion's place."""
    window, props = faster_player(tmp_path, monkeypatch, build=change.pop('build', True))
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window, **change)
        assert not ours(props) and window.motion_status == status
        assert window.picture_values()['motion'] == row        # the switch is on: Off, and why in short
        assert props['video-sync'] == 'audio'          # the viewer's sync, as for every other off
        assert props.get('audio-delay', 0.0) == 0.0 and window.motion_lag() == 0.0
        if change.get('fps') == 520.0:
            why = window.motion_menu()['why']['Smooth']        # a limit, not "not needed"
            assert (why, why.short) == ('Frames skipped: more than 4 frames a refresh', 'Over 4 frames a refresh')
            assert window.motion_menu()['rateLine'] == 'Off · frames skipped: more than 4 frames a refresh'
    finally:
        window.close()


@pytest.mark.parametrize('fps, form, pool', [(300.0, motion.OVER2, 8), (420.0, motion.OVER3, 10)])
def test_between_2_and_4_frames_a_refresh_the_frames_ahead_even_it_out(tmp_path, monkeypatch, fps, form, pool):
    """Short of whole ratios, the lighter form with the frames ahead, which says some frames are not shown; on a
    decoder with a fixed pool of surfaces the pool is made larger for them, once, and said."""
    window, props = faster_player(tmp_path, monkeypatch)
    sets = []
    real_set = window.backend.set
    monkeypatch.setattr(window.backend, 'set', lambda prop, value: (sets.append((prop, value)), real_set(prop, value))[1])
    try:
        window.hwdec = 'vulkan'
        window.set_picture({'motion': 'Smooth'})
        playing(window, fps=fps)
        assert ours(props) == [motion.shader_name(1920, 1080, faster=form)]
        assert f'-f{form}-' in ours(props)[0]
        assert window.motion_status == f'Smooth · evened out, some frames not shown · {fps:g} fps on 120 Hz'
        assert window.picture_values()['motion'] == 'Smooth · evened out, some frames not shown'
        assert window.motion_menu()['rateLine'].startswith(
            "The video's frames come faster than the display's refreshes: one picture a refresh, evened out, some "
            "frames not shown")
        assert float(props['glsl-shader-opts']['motion_f']) == fps / 120.0
        assert props['audio-delay'] == round(1 / fps, 3)
        assert ('hwdec-extra-frames', pool) not in sets          # Vulkan Video's pool grows
        window.hwdec = 'd3d11va-copy'
        window._motion_pool(window.motion_runs)
        assert not [s for s in sets if s[0] == 'hwdec-extra-frames']
        window.hwdec = 'd3d11va'
        window._motion_pool(window.motion_runs)
        window._motion_pool(window.motion_runs)
        assert sets.count(('hwdec-extra-frames', pool)) == 1
        assert any(f'keeps {pool} frames beyond' in n for n in window.notes)
        # a new mpv process (a restart after a driver reset) starts with mpv's own pool: set again when it says so
        window.backend.generation = getattr(window.backend, 'generation', 0) + 1
        window._event({'event': 'property-change', 'name': 'hwdec-current', 'data': 'd3d11va'})
        assert sets.count(('hwdec-extra-frames', pool)) == 2
        window._event({'event': 'property-change', 'name': 'hwdec-current', 'data': 'd3d11va'})
        assert sets.count(('hwdec-extra-frames', pool)) == 2
        # too slow on this GPU: off, frames skipped, for this file at this size and rate
        window._motion_faster_down('a test')
        assert not ours(props) and window.motion_status == 'Smooth · frames skipped: faster than this GPU'
        assert window.notes[-1].endswith('a test with Smooth (evened out, some frames not shown), off at this size '
                                         'and rate: frames skipped')
    finally:
        window.close()


@pytest.mark.parametrize('change, size, form', [
    ({'params': {**NV12, 'pixelformat': 'yuv420p'}}, (1920, 1080), motion.FULL),
    ({'params': {**NV12, 'gamma': 'pq', 'primaries': 'bt.2020'}}, (1920, 1080), motion.FULL),
    ({'params': {**NV12, 'rotate': 180}}, (1920, 1080), motion.FULL),
    ({'dims': {**FULL_1080, 'ml': -100, 'mr': -100}}, (2120, 1080), motion.LIGHTER),
    ({'dims': FULL_2160}, (3840, 2160), motion.LIGHTER)])
def test_every_frame_reaches_motion_as_the_chain_renders_it(tmp_path, monkeypatch, change, size, form):
    """Any video format, HDR video, a picture turned upside down, zoomed in or at another size than the video's:
    the frames mpv skips reach Motion as the chain renders them (libplacebo 0021)."""
    window, props = faster_player(tmp_path, monkeypatch)
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window, **change)
        assert ours(props) == [motion.shader_name(*size, faster=form)]
        assert window.motion_status.startswith('Smooth · every frame used')
    finally:
        window.close()


def test_the_stages_before_motion_leave_it_every_frame(tmp_path, monkeypatch):
    """The frames mpv skips reach Motion through the stages before it (libplacebo 0021): mpv's debanding, Deband and
    Chroma leave Motion every frame."""
    window, props = faster_player(tmp_path, monkeypatch)
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window)
        assert ours(props)
        window.set_picture({'deband': True, 'debander': 'mpv built-in'})
        assert props['deband'] is True
        assert ours(props) and window.motion_status.startswith('Smooth · every frame used')
        window.set_picture({'debander': 'Deband · detail-preserving'})
        window._video_format_changed(force=True)     # Deband reads the video's format (and Chroma runs)
        assert {'pmp', 'chroma'} <= set(window.active_shaders), window.deband_status
        assert ours(props) and window.motion_status.startswith('Smooth · every frame used')
    finally:
        window.close()


@pytest.mark.parametrize('fps, form, runs, pool', [(150.0, motion.FULL, True, 8), (300.0, motion.OVER2, True, 10),
                                                   (420.0, motion.OVER3, False, None)])
def test_a_stage_that_reads_the_next_frame_itself_counts_in_the_frames_ahead(tmp_path, monkeypatch, fps, form, runs,
                                                                               pool):
    """libplacebo renders and mpv maps up to 3 frames after the picture: Motion's form's, and after each the frames
    the stages before it read themselves (Denoise's temporal strengths read the next frame). Over 3 the form is
    off with the stage named; up to 3 the decoder's fixed pool holds as many more."""
    window, props = faster_player(tmp_path, monkeypatch)
    sets = []
    real_set = window.backend.set
    monkeypatch.setattr(window.backend, 'set', lambda prop, value: (sets.append((prop, value)), real_set(prop, value))[1])
    try:
        window.hwdec = 'd3d11va'
        window.set_picture({'motion': 'Smooth', 'denoise': True, 'denoiseTemporal': True})
        playing(window, fps=fps)
        window._video_format_changed(force=True)
        assert 'denoise' in props['glsl-shaders'].stages, window.denoise_status
        if runs:
            assert ours(props) == [motion.shader_name(1920, 1080, faster=form)]
            assert window.motion_status.startswith(f'Smooth · {OVER_SHOWN if form in motion.OVER else EVERY_FRAME}')
            assert sets.count(('hwdec-extra-frames', pool)) == 1
        else:
            assert not ours(props) and window.motion_status == 'Off · frames skipped: not with Denoise yet'
            assert window.picture_values()['motion'] == 'Off · not with Denoise yet'       # the row says why too
        window.set_picture({'denoiseTemporal': False})
        assert ours(props) == [motion.shader_name(1920, 1080, faster=form)]
    finally:
        window.close()


# The frames-ahead limit's real cases. libplacebo renders and mpv maps at most MOST_AHEAD (3) frames
# after the picture: Motion's form's (FORM_AHEAD) plus what the stages before it read themselves. A shipped
# stage may read ahead itself (one frame, NEXT_); the user's shaders may read up to three.
@pytest.mark.parametrize('form, reads, runs', [
    (motion.FULL, 0, True), (motion.LIGHTER, 1, True), (motion.FULL, 2, True), (motion.FULL, 3, False),
    (motion.OVER2, 0, True), (motion.OVER2, 1, True), (motion.OVER2, 2, False),
    (motion.OVER3, 0, True), (motion.OVER3, 1, False)])
def test_the_frames_ahead_table(tmp_path, form, reads, runs):
    from luxacris.player_motion import FORM_AHEAD, MOST_AHEAD, frames_read_ahead
    shader = tmp_path / f'reads-{reads}.glsl'
    binds = {0: [], 1: ['NEXT_LUMA'], 2: ['NEXT_LUMA', 'NEXT2_LUMA'], 3: ['NEXT3_CHROMA']}[reads]
    shader.write_text('//!HOOK LUMA\n' + ''.join(f'//!BIND {b}\n' for b in ['HOOKED', 'NEXT_OUTPUT'] + binds)
                      + '//!DESC reads\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n', encoding='utf-8')
    assert frames_read_ahead(shader) == reads      # NEXT_OUTPUT is Motion's own, not a plane's
    assert (FORM_AHEAD[form] + frames_read_ahead(shader) <= MOST_AHEAD) == runs


def test_whole_ratios_keep_mpvs_skipping(tmp_path, monkeypatch):
    window, props = faster_player(tmp_path, monkeypatch)
    try:
        window.set_picture({'motion': 'Smooth'})
        for fps in (120.0, 240.0):
            playing(window, fps=fps)
            assert not ours(props) and window.motion_status.startswith('Not needed · ')
    finally:
        window.close()


def test_on_an_hdr_output_every_frame_is_used_too(tmp_path, monkeypatch):
    window, props = faster_player(tmp_path, monkeypatch)
    try:
        window.set_picture({'motion': 'Smooth'})
        window.display.target_seen({'gamma': 'pq', 'primaries': 'bt.2020'})
        window.display.target = window.display.signal_report[0]  # mpv reports a PQ output
        playing(window)
        assert ours(props) == [motion.shader_name(1920, 1080, 'pq', faster=motion.FULL)]
        assert window.motion_status.startswith('Smooth · every frame used')
    finally:
        window.close()


def test_the_output_arriving_after_motion_started_is_judged_again(tmp_path, monkeypatch):
    """mpv reports the output target after the first frames: with Sharpen off, Motion still follows it."""
    window, props = faster_player(tmp_path, monkeypatch)
    try:
        window.set_picture({'motion': 'Smooth', 'sharpen': False})
        assert not window.sharpen.isChecked()
        playing(window)
        assert ours(props)
        for target in ({'gamma': 'pq', 'primaries': 'bt.2020'}, {'gamma': 'bt.1886', 'primaries': 'bt.2020'}):
            window._target_changed(target)
            assert ours(props) and window.motion_status.startswith('Smooth · every frame used')
            assert window.motion_key[2] == ('pq' if target['gamma'] == 'pq' else 'sdr')
            window._target_changed({'gamma': 'bt.1886', 'primaries': 'bt.709'})
            assert ours(props) and window.motion_status.startswith('Smooth · every frame used')
        # frames slower than the refreshes: the shader follows the output's transfer, and a linear-light output
        # turns Motion off until another output comes
        window.video_fps = 23.976
        window.apply_picture()
        assert window.motion_key[2] == 'sdr'
        window._target_changed({'gamma': 'pq', 'primaries': 'bt.2020'})
        assert window.motion_running and window.motion_key[2] == 'pq'
        window._target_changed({'gamma': 'linear', 'primaries': 'bt.709'})
        assert not ours(props) and window.motion_status == 'Off · linear-light output'
        window._target_changed({'gamma': 'bt.1886', 'primaries': 'bt.709'})
        assert window.motion_running and window.motion_key[2] == 'sdr'
    finally:
        window.close()


def reading(frame):
    return qt.Costs(frame)


def test_fits_readings_step_the_form_down_for_the_rest_of_the_file(tmp_path, monkeypatch):
    window, props = faster_player(tmp_path, monkeypatch)
    monkeypatch.setattr(window, '_tier_measurable', lambda: True)
    stored = []
    monkeypatch.setattr(window, '_tier_store', lambda cost, again=False: stored.append((cost.frame, again)))
    line = FASTER_LINE * 1000 / 120
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window)
        assert window.motion_faster_key() == (1920, 1080, 120.0, 150.0)
        # one reading over the line, then one under: nothing changes (two in a row are needed)
        assert not window._motion_fit_reading(reading(line + 1))
        assert not window._motion_fit_reading(reading(line - 0.1))
        assert not window._motion_fit_reading(reading(line + 1))
        assert window.motion_runs.faster == motion.FULL
        # two in a row: the lighter form, the better reading written to Fit's cache
        assert window._motion_fit_reading(reading(line + 0.5))
        assert stored[-1] == (pytest.approx(line + 0.5), True)
        assert window.motion_runs.faster == motion.LIGHTER and '-f1-' in ours(props)[0]
        assert window.motion_status.startswith('Smooth · every frame used, lighter for this GPU · ')
        assert window.notes[-1].startswith('Motion: the whole frame took ')
        assert window.notes[-1].endswith('with Smooth (every frame used), the lighter form from now')
        # a seek or a pause keeps it; the lighter one's readings over the line leave it to Fit's own steps (only
        # Motion's too-slow rule turns it off)
        window._event({'event': 'playback-restart'})
        assert window.motion_runs.faster == motion.LIGHTER
        for _ in range(3):
            assert not window._motion_fit_reading(reading(line + 2))
        assert window.motion_runs.faster == motion.LIGHTER and len(stored) == 1
        # a speed change judges again (another rate), as does the next file
        window.speed.setValue(1.1)
        window.apply_picture()
        assert window.motion_runs.faster == motion.FULL
        window.speed.setValue(1.0)
        window.apply_picture()
        assert window.motion_runs.faster == motion.LIGHTER
        window._event({'event': 'start-file'})
        playing(window)
        assert window.motion_runs.faster == motion.FULL
    finally:
        window.close()


def test_readings_in_a_row_count_at_one_rate_only(tmp_path, monkeypatch):
    """A reading over the line at one speed and one at another are not two in a row: no step."""
    window, props = faster_player(tmp_path, monkeypatch)
    monkeypatch.setattr(window, '_tier_measurable', lambda: True)
    monkeypatch.setattr(window, '_tier_store', lambda cost, again=False: None)
    line = FASTER_LINE * 1000 / 120
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window)
        assert not window._motion_fit_reading(reading(line + 1))
        window.speed.setValue(1.1)          # 165 fps on 120 Hz: still between 1 and 2 frames a refresh
        window.apply_picture()
        assert window.motion_faster_key() == (1920, 1080, 120.0, 165.0)
        assert not window._motion_fit_reading(reading(line + 1))
        assert window.motion_runs.faster == motion.FULL
        assert window._motion_fit_reading(reading(line + 1))      # the second at this rate
        assert window.motion_runs.faster == motion.LIGHTER
    finally:
        window.close()


def test_keep_my_choices_takes_no_step_from_fits_readings(tmp_path, monkeypatch):
    window, props = faster_player(tmp_path, monkeypatch)
    monkeypatch.setattr(window, '_tier_measurable', lambda: True)
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window)
        window.gpu_fit.setCurrentText('Keep my choices')
        for _ in range(3):
            assert not window._motion_fit_reading(reading(8.0))
        assert window.motion_runs.faster == motion.FULL
    finally:
        window.close()


def test_motions_too_slow_rule_steps_the_form_down(tmp_path, monkeypatch):
    window, props = faster_player(tmp_path, monkeypatch)
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window)
        for form, late in ((motion.LIGHTER, True), (0, False)):     # late frames, then frames paced by mpv's estimate
            counting(window)
            for _ in range(window.MOTION_SLOW_POLLS):
                poll(window, 0.76 * window.display_fps, late=late, paced=1.0 if late else 0.76)
            assert (window.motion_runs.faster if window.motion_running else 0) == form
            said = window.notes[-1]
        assert window.motion_status == 'Smooth · frames skipped: faster than this GPU'
        assert window.picture_values()['motion'] == 'Off · faster than this GPU' and not ours(props)
        assert said.startswith('Motion: mpv showed 91.2 of 120 refreshes a second and frames paced to them at')
        assert any(n.startswith('Motion: mpv showed 91.2 of 120 refreshes a second and late frames at')
                   for n in window.notes)
        assert props['video-sync'] == 'display-resample' and window._motion_check is not None   # read on, synced
        checked(window, 1.0)                            # the display's rate without Motion: the step stays
        assert props['video-sync'] == 'audio' and window._motion_check is None   # mpv's skipping, as without Motion
    finally:
        window.close()


def checked(window, share):
    """The polls of the check after a step down left Motion off, at `share` of the display's rate (a list: one
    each)."""
    counting(window)
    shares = share if isinstance(share, list) else [share] * window.MOTION_CHECK_POLLS
    assert len(shares) == window.MOTION_CHECK_POLLS
    for s in shares:
        poll(window, s * window.display_fps, late=False)


def test_a_shortfall_there_without_motion_keeps_motion(tmp_path, monkeypatch):
    """Film at 3840x2160 and 300 fps on 120 Hz showed about 55 refreshes a second with Motion off as with it: the
    too-slow rule stepped Smooth's form off for nothing. Now mpv is read on after a step that left Motion off;
    showing no more there (MOTION_GAIN_SHARE), the form comes back, the log says so, and the rule counts only
    polls below MOTION_SLOW_SHARE of what mpv showed with Motion off, for this size and rate."""
    window, props = faster_player(tmp_path, monkeypatch)
    asked = []
    monkeypatch.setattr(window, 'query', lambda name, reply: asked.append(name))
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window, fps=300.0, dims=FULL_2160, params=UHD_NV12)
        assert window.motion_runs.faster == motion.OVER2
        counting(window)
        for _ in range(window.MOTION_SLOW_POLLS):
            poll(window, 0.46 * window.display_fps)
        assert not window.motion_running and window.motion_status == 'Smooth · frames skipped: faster than this GPU'
        assert window._motion_timer.isActive()                    # mpv is read on while Motion is off
        window._motion_poll()
        assert asked[-3:] == ['vsync-ratio', 'vo-delayed-frame-count', 'estimated-display-fps']
        poll(window, 0.46 * window.display_fps, late=False)       # before the reads count again: nothing
        assert window._motion_checked == []
        counting(window)
        window._motion_rate_reply(None)                            # no reading: nothing either
        assert window._motion_checked == []
        checked(window, [0.9, 0.47, 0.47])                          # a spike does not decide: the median
        assert window.motion_running and window.motion_runs.faster == motion.OVER2 and ours(props)
        assert window.motion_status.startswith(f'Smooth · {OVER_SHOWN}')
        assert window.notes[-1] == ('Motion: mpv showed 55.2 of 120 refreshes a second with Smooth and 56.4 with '
                                    'Motion off at 3840x2160: the shortfall is there without Motion, Smooth again')
        counting(window)
        for _ in range(3 * window.MOTION_SLOW_POLLS):              # as before: no step
            poll(window, 0.46 * window.display_fps)
        assert window.motion_running and window.motion_runs.faster == motion.OVER2
        for _ in range(window.MOTION_SLOW_POLLS):                  # under 0.9 of 0.47: Motion's own shortfall
            poll(window, 0.40 * window.display_fps)
        assert not window.motion_running and window._motion_check is None      # stays: no check, no coming back
        assert props['video-sync'] == 'audio' and window._motion_from == {}
        window._forget_video_motion()                              # the next file judges afresh
        assert window._motion_shown == {} and window._motion_check is None
    finally:
        window.close()


def test_a_gpu_that_cannot_keep_up_keeps_the_step_and_only_then_the_cache_entry(tmp_path, monkeypatch):
    """Where Motion off shows the display's rate, or MOTION_GAIN_SHARE more than with it, the step stays; the
    lighter form's entry in Fit to this GPU's cache is written then, not at the step."""
    window, props = faster_player(tmp_path, monkeypatch)
    monkeypatch.setattr(window, 'gpu_fit_auto', lambda: True)
    puts = []
    monkeypatch.setattr(qt.cache(), 'put', lambda key, *a, **k: puts.append(k.get('steps')))
    window._props = props
    try:
        window.set_picture({'motion': 'Smooth'})
        # keeping up; 0.06 more than with Motion; up to the line (0.9) with 0.03 more
        for before, after in ((0.76, 1.0), (0.76, 0.82), (0.88, 0.91)):
            window._forget_video_motion()
            playing(window, dims=FULL_2160, params=UHD_NV12)
            assert window.motion_runs.faster == motion.LIGHTER
            window._tier_parts = fit_parts(window)
            counting(window)
            for _ in range(window.MOTION_SLOW_POLLS):
                poll(window, before * window.display_fps)
            assert not window.motion_running and puts == [] and window._motion_check is not None
            assert props['video-sync'] == 'display-resample'
            checked(window, after)
            assert not window.motion_running and window._motion_check is None and window._motion_from == {}
            assert props['video-sync'] == 'audio'
            assert puts == [('motion_too_slow',)] and window.motion_status.endswith('faster than this GPU')
            puts.clear()
        window._forget_video_motion()                              # 0.04 more: not Motion's
        playing(window, dims=FULL_2160, params=UHD_NV12)
        counting(window)
        for _ in range(window.MOTION_SLOW_POLLS):
            poll(window, 0.76 * window.display_fps)
        checked(window, 0.80)
        assert window.motion_running and window.motion_runs.faster == motion.LIGHTER and puts == []
    finally:
        window.close()


def test_a_change_during_the_check_ends_it_and_keeps_the_step(tmp_path, monkeypatch):
    """Another size, mode or rate while mpv is read after a step: the rule judges there afresh, the step stays
    and its entry in Fit to this GPU's cache is written; where Motion stays off, the viewer's own sync comes
    back."""
    window, props = faster_player(tmp_path, monkeypatch)
    monkeypatch.setattr(window, 'gpu_fit_auto', lambda: True)
    puts = []
    monkeypatch.setattr(qt.cache(), 'put', lambda key, *a, **k: puts.append(k.get('steps')))
    window._props = props
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window, dims=FULL_2160, params=UHD_NV12)
        assert window.motion_runs.faster == motion.LIGHTER
        window._tier_parts = fit_parts(window)
        counting(window)
        for _ in range(window.MOTION_SLOW_POLLS):
            poll(window, 0.76 * window.display_fps)
        assert window._motion_check is not None and puts == []
        window.speed.setValue(1.25)
        window.apply_picture()
        checked(window, 0.76)
        assert window._motion_check is None and window._motion_checked == [] and window._motion_from == {}
        assert puts == [('motion_too_slow',)]
        window.speed.setValue(1.0)
        window.apply_picture()
        assert not window.motion_running                           # the step stayed
        window._forget_video_motion()                              # Motion turned off during the check
        playing(window, dims=FULL_2160, params=UHD_NV12)
        counting(window)
        for _ in range(window.MOTION_SLOW_POLLS):
            poll(window, 0.76 * window.display_fps)
        assert window._motion_check is not None
        window.set_picture({'motion': 'Off'})
        assert props['video-sync'] == 'display-resample'           # the change was made while the check held
        checked(window, 0.76)
        assert window._motion_check is None and props['video-sync'] == 'audio'   # the viewer's own sync
    finally:
        window.close()


def test_the_checks_reads_wait_for_the_refreshes_shown_before_the_step(tmp_path, monkeypatch):
    """mpv's estimate is a mean over 1000 refreshes shown: at 0.46 of 120 they take 18 s, not the 8.3 s of the
    display's rate, and reads sooner still hold Motion's own. The check's reads count after 1.5 s and 1000
    refreshes at the share before the step, MOTION_CHECK_FLOOR at least; a seek starts that wait again, and so
    does each poll while Compare is on, which does not count (the whole chain is bypassed)."""
    clock = [100.0]
    monkeypatch.setattr('luxacris.player_motion.time.monotonic', lambda: clock[0])
    window, props = faster_player(tmp_path, monkeypatch)
    try:
        window.set_picture({'motion': 'Smooth'})
        for before, wait in ((0.46, 1.5 + 1000 / (0.46 * 120)), (0.10, 1.5 + 1000 / (0.25 * 120))):
            window._forget_video_motion()
            playing(window, fps=300.0, dims=FULL_2160, params=UHD_NV12)
            assert window.motion_runs.faster == motion.OVER2
            counting(window)
            for _ in range(window.MOTION_SLOW_POLLS):
                poll(window, before * window.display_fps)
            assert window._motion_check is not None and not window.motion_running
            assert window._motion_rate_after == pytest.approx(clock[0] + wait)
            clock[0] += wait - 0.1          # long after the display's own 9.8 s: still no read
            poll(window, 0.47 * window.display_fps, late=False)
            assert window._motion_checked == []
            window._motion_restart()        # a seek: the same wait again
            assert window._motion_rate_after == pytest.approx(clock[0] + wait)
            clock[0] += wait
            poll(window, 0.47 * window.display_fps, late=False)
            assert window._motion_checked == [pytest.approx(0.47)]
            window.compare.setChecked(True)
            poll(window, 1.0 * window.display_fps, late=False)
            assert window._motion_checked == [] and window._motion_rate_after == pytest.approx(clock[0] + wait)
            window.compare.setChecked(False)
            clock[0] += wait - 0.1
            poll(window, 0.47 * window.display_fps, late=False)
            assert window._motion_checked == [] and window._motion_check is not None
            clock[0] += 0.1
            for _ in range(window.MOTION_CHECK_POLLS):
                poll(window, 0.47 * window.display_fps, late=False)
            assert window._motion_check is None, before
            # 0.47 is no gain on 0.46: Smooth again; on 0.10 it is: the step stays
            assert window.motion_running == (before == 0.46), before
    finally:
        window.close()


@pytest.mark.parametrize('fps, dims, params', [(150.0, FULL_2160, UHD_NV12), (23.976, FULL_1080, NV12)])
def test_a_step_never_gives_the_viewers_sync_before_the_check(tmp_path, monkeypatch, fps, dims, params):
    """From the step that leaves Motion off to the check's end, mpv keeps display sync: the viewer's own is never
    sent between the step and the check (two sync changes in a row). A step that leaves Motion running starts
    no check and holds none. Both ways of stepping: frames faster than the refreshes, and Smooth's rates."""
    clock = [100.0]
    monkeypatch.setattr('luxacris.player_motion.time.monotonic', lambda: clock[0])
    window, props = faster_player(tmp_path, monkeypatch)
    sent = []

    def put(key, value):
        props[key] = value
        if key == 'video-sync':
            sent.append(value)
    monkeypatch.setattr(window.backend, 'set', put)
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window, fps=fps, dims=dims, params=params)
        assert window.motion_running and props['video-sync'] == 'display-resample'
        sent.clear()
        for _ in range(8):
            counting(window)
            for _ in range(window.MOTION_SLOW_POLLS):
                poll(window, 0.5 * window.display_fps)
            if not window.motion_running:
                break
            assert window._motion_check is None             # Motion runs on: no check held
            # and the rule waits at the display's rate again, not at the share before the step
            assert window._motion_rate_after == pytest.approx(clock[0] + 1.5 + 1000 / window.display_fps)
            clock[0] += 60
        assert not window.motion_running and window._motion_check is not None
        assert 'audio' not in sent and props['video-sync'] == 'display-resample', sent
        checked(window, 1.0)
        assert window._motion_check is None and sent[-1] == 'audio'   # the check's end gives it back
    finally:
        window.close()


def test_the_check_keeps_the_step_at_its_bounds(tmp_path, monkeypatch):
    """Exactly MOTION_GAIN_SHARE more than with Motion, or exactly MOTION_SLOW_SHARE of the display's rate (the
    gain short of it): the shortfall was Motion's, the step stays."""
    window, props = faster_player(tmp_path, monkeypatch)
    assert 66.0 / 120 == 60.0 / 120 + window.MOTION_GAIN_SHARE and 108.0 / 120 == window.MOTION_SLOW_SHARE
    try:
        window.set_picture({'motion': 'Smooth'})
        for before, after in ((60.0, 66.0), (105.6, 108.0)):
            window._forget_video_motion()
            playing(window, dims=FULL_2160, params=UHD_NV12)
            assert window.motion_runs.faster == motion.LIGHTER
            counting(window)
            for _ in range(window.MOTION_SLOW_POLLS):
                poll(window, before)
            assert window._motion_check is not None
            counting(window)
            for _ in range(window.MOTION_CHECK_POLLS):
                poll(window, after, late=False)
            assert window._motion_check is None and not window.motion_running, (before, after)
    finally:
        window.close()


def test_steps_at_a_low_share_never_come_and_go(tmp_path, monkeypatch):
    """Smooth's lighter form showing 36 of 120 refreshes, 40.8 with Motion off: the check finds the shortfall
    there without Motion (0.34 is under 0.30 + MOTION_GAIN_SHARE), Smooth comes back with the line at 0.9 of 0.34,
    and under it the next step is Motion's own: it stays without a check and its cache entry is written, so the
    form never switches off and on with each step."""
    window, props = faster_player(tmp_path, monkeypatch)
    monkeypatch.setattr(window, 'gpu_fit_auto', lambda: True)
    puts = []
    monkeypatch.setattr(qt.cache(), 'put', lambda key, *a, **k: puts.append(k.get('steps')))
    window._props = props
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window, dims=FULL_2160, params=UHD_NV12)
        window._tier_parts = fit_parts(window)
        counting(window)
        for _ in range(window.MOTION_SLOW_POLLS):
            poll(window, 36.0)
        checked(window, 0.34)
        assert window.motion_running and window.motion_runs.faster == motion.LIGHTER and puts == []
        counting(window)
        for _ in range(window.MOTION_SLOW_POLLS):
            poll(window, 36.0)
        assert not window.motion_running and window._motion_check is None and puts == [('motion_too_slow',)]
        counting(window)
        for _ in range(3 * window.MOTION_SLOW_POLLS):
            poll(window, 40.8, late=False)
        assert not window.motion_running and len(window.notes) == 3       # two steps, one undo
    finally:
        window.close()


def test_the_moved_line_holds_only_where_it_was_found(tmp_path, monkeypatch):
    """The line moved by a check holds at its own size, mode and rates: at another speed it is MOTION_SLOW_SHARE
    of the display's rate again."""
    window, props = faster_player(tmp_path, monkeypatch)
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window, fps=300.0, dims=FULL_2160, params=UHD_NV12)
        counting(window)
        for _ in range(window.MOTION_SLOW_POLLS):
            poll(window, 0.46 * window.display_fps)
        checked(window, 0.47)
        assert window.motion_running and window._motion_shown
        window.speed.setValue(1.1)
        window.apply_picture()
        assert window.motion_running and window._motion_where() not in window._motion_shown
        counting(window)
        for _ in range(window.MOTION_SLOW_POLLS):
            poll(window, 0.46 * window.display_fps)
        assert not window.motion_running                           # stepped: under 0.9 here
    finally:
        window.close()


def fit_parts(window):
    """The cache key's parts of the chain as it plays (a made-up GPU: Fit's cache needs one)."""
    shaders = [f'motion:{ours(window._props)[0]}', 'sharpen:sharpen-x.glsl']
    return {'gpu': ['Example GPU', 1, 2, '1.0'], 'api': 'vulkan', 'source': [1920, 1080, 'nv12', 'bt.1886'],
            'shown': [window.motion_key[0], window.motion_key[1]], 'shaders': sorted(shaders)}


def cached(parts, form, frame, size=(1920, 1080)):
    shaders = [s for s in parts['shaders'] if not s.startswith('motion:')]
    shaders.append(f'motion:{motion.shader_name(*size, faster=form)}')
    qt.cache().put(qt.key({**parts, 'shaders': sorted(shaders)}), qt.Costs(frame), 'test')


@pytest.mark.parametrize('dims, full, lighter, form', [
    (FULL_1080, None, None, motion.FULL), (FULL_2160, None, None, motion.LIGHTER),
    (FULL_1080, 6.0, None, motion.FULL), (FULL_1080, 7.5, None, motion.LIGHTER),
    (FULL_1080, 7.5, 6.0, motion.LIGHTER), (FULL_1080, 7.5, 7.2, motion.LIGHTER), (FULL_1080, None, 7.2, motion.LIGHTER),
    (FULL_2160, 6.5, 5.0, motion.FULL), (FULL_2160, None, 5.0, motion.LIGHTER),
    (FULL_2160, 9.0, None, motion.LIGHTER)])
def test_the_cache_decides_the_form_at_the_start(tmp_path, monkeypatch, dims, full, lighter, form):
    """Fit to this GPU's cache, at or under FASTER_LINE of a refresh (7.08 ms at 120 Hz): the full form, else the
    lighter one (never off: that is Motion's too-slow rule's); without an entry the default by size."""
    window, props = faster_player(tmp_path, monkeypatch)
    window._props = props
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window, dims=dims, params=NV12 if dims is FULL_1080 else UHD_NV12)
        parts = fit_parts(window)
        size = (dims['w'], dims['h'])
        for f, frame in ((motion.FULL, full), (motion.LIGHTER, lighter)):
            if frame is not None:
                cached(parts, f, frame, size)
        changed = window._motion_cache_judge(parts)
        if changed:
            window.apply_picture()
        assert (window.motion_runs.faster if window.motion_running else 0) == form
        assert changed == (form != (motion.FULL if dims is FULL_1080 else motion.LIGHTER))
        assert not window._motion_cache_judge(fit_parts(window) if window.motion_running else parts)  # once
    finally:
        window.close()


def test_the_lighter_form_found_too_slow_stays_off_for_the_next_file(tmp_path, monkeypatch):
    """The lighter form found too slow (Motion's too-slow rule) is kept in Fit to this GPU's cache: once
    separate plays (CONFIRM_PLAYS) found it so, the next file at the same size and rate starts with it off instead
    of 60-138 late pictures again. One play under a load beside the player is not lasting; Keep my choices keeps
    nothing; a full form measured to fit still wins."""
    window, props = faster_player(tmp_path, monkeypatch)
    window._props = props
    auto = {'on': False}
    monkeypatch.setattr(window, 'gpu_fit_auto', lambda: auto['on'])
    try:
        window.set_picture({'motion': 'Smooth'})

        def play(n, verdict=True, fps=150.0):
            window._forget_video_motion()                           # a file at the same size and rate
            window._tier_play = f'play-{n}'
            playing(window, fps=fps, dims=FULL_2160, params=UHD_NV12)
            judged = window._motion_cache_judge(fit_parts(window))
            if judged:
                window.apply_picture()
            if verdict and window.motion_running:
                assert window.motion_runs.faster == motion.LIGHTER   # the default above FULL_UP_TO
                window._tier_parts = fit_parts(window)
                window._motion_faster_down('a test')
                assert not ours(props)
            return judged

        assert qt.CONFIRM_PLAYS == 2
        play(0)
        play(1)                                                     # Keep my choices: nothing kept
        auto['on'] = True
        assert not play(2, verdict=False) and window.motion_runs.faster == motion.LIGHTER
        play(3)
        assert not play(4)                                          # one play: the lighter form tried again
        assert play(5, verdict=False)                               # two plays: off from the start
        assert not ours(props) and window.motion_status.endswith('frames skipped: faster than this GPU')
        assert window.notes[-1].startswith('Motion (') and 'too slow at this size and rate' in window.notes[-1]
        assert not play(6, verdict=False, fps=144.0) and window.motion_runs.faster == motion.LIGHTER  # another rate
        cached(fit_parts(window), motion.FULL, 5.0, (3840, 2160))  # a full form measured to fit wins
        assert play(7, verdict=False) and window.motion_runs.faster == motion.FULL
    finally:
        window.close()


@pytest.mark.parametrize('cap, every, extra', [(None, 1, 0.0), (60, 2, 1 / 240), (40, 3, 1 / 120)])
def test_held_pictures_play_the_sound_later_by_half_their_hold(tmp_path, monkeypatch, cap, every, extra):
    """At the 60 and 40 steps on 120 Hz the sound plays 4.2 and 8.3 ms later than at 120."""
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    try:
        window.set_motion_cap(cap)
        for level in ('Smooth', 'Partial'):
            window.set_picture({'motion': level})
            window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
            window.osd_dimensions = dict(FULL_1080)
            window.display_fps, window.video_fps, window.loaded = 120.0, 23.976, True
            window.apply_picture()
            assert window.motion_runs.step.every == every
            assert window.motion_lag() == pytest.approx(1 / 23.976 + extra)
            assert props['audio-delay'] == round(1 / 23.976 + extra, 3)
            assert props['sub-delay'] == round(1 / 23.976 + extra, 3)
        # at another speed (30 fps: steps 120 and 60), in the media time mpv's delays are in
        window.speed.setValue(1.25)
        window.apply_picture()
        if cap != 40:
            hold = (window.motion_runs.step.every - 1) / 2 / 120 * 1.25
            assert window.motion_lag() == pytest.approx(1 / 23.976 + hold)
    finally:
        window.close()


def test_on_vulkan_the_sound_also_waits_for_the_screen_while_motion_runs(tmp_path, monkeypatch):
    """Motion syncs to the display, where each picture waits 3 refreshes to be shown on Vulkan: the sound waits
    for it on top of Motion's lag; the subtitles, drawn into the picture, wait with it already."""
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    try:
        window.gpu_context = 'winvk'
        window.set_picture({'motion': 'Smooth'})
        window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
        window.media_tracks = [{'type': 'video', 'id': 1, 'selected': True}]    # a picture to sync (mpv's track list)
        window.osd_dimensions = dict(FULL_1080)
        window.display_fps, window.video_fps, window.loaded = 120.0, 23.976, True
        window.apply_picture()
        assert window.motion_running and window.screen_lag() == 3 / 120
        assert props['audio-delay'] == round(1 / 23.976 + 3 / 120, 3)
        assert props['sub-delay'] == round(1 / 23.976, 3)
        window.set_picture({'motion': 'Off'})
        window.apply_picture()
        assert window.screen_lag() == 0 and props['audio-delay'] == 0     # the audio clock again
    finally:
        window.close()


def test_fits_readings_reach_motion_through_the_players_cost_reading(tmp_path, monkeypatch):
    """A vo-passes reply read while the form runs: Fit's reading reaches Motion's rule (and Fit tracks the chain
    for it alone)."""
    window, props = faster_player(tmp_path, monkeypatch)
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window)
        window.scale_state = Scaling((1920, 1080), (1920, 1080))
        assert window._tier_tracked()
        monkeypatch.setattr(window, '_tier_measurable', lambda: True)
        seen = []
        monkeypatch.setattr(window, '_motion_fit_reading', lambda cost: seen.append(cost.frame) or False)
        window._tier_since = time.monotonic() - 60
        window._cost_from({'fresh': [{'desc': 'color decoding', 'avg': 7.5e6}]})
        assert seen == [pytest.approx(7.5)]
    finally:
        window.close()


def test_a_shader_compile_holds_the_readings_back(tmp_path, monkeypatch):
    """mpv's log saying libplacebo spent time on a shader (the render waited): the readings of the next
    STALL_READS x SAMPLES refreshes take no step (measured on Direct3D 11: 148.8 ms a refresh during a resize)."""
    window, props = faster_player(tmp_path, monkeypatch)
    monkeypatch.setattr(window, '_tier_measurable', lambda: True)
    monkeypatch.setattr(window, '_tier_store', lambda cost, again=False: None)
    clock = [1000.0]
    monkeypatch.setattr('luxacris.player_motion.time.monotonic', lambda: clock[0])
    try:
        window.set_picture({'motion': 'Smooth'})
        playing(window)
        window._diagnostic('[vo/gpu-next/libplacebo] Spent 1976.399 ms translating HLSL to DXBC (slow!)')
        for _ in range(3):
            assert not window._motion_fit_reading(reading(148.8))
        assert window.motion_runs.faster == motion.FULL
        clock[0] += window.STALL_READS * qt.SAMPLES / 120 + 0.01
        assert not window._motion_fit_reading(reading(8.0))
        assert window._motion_fit_reading(reading(8.0))
        assert window.motion_runs.faster == motion.LIGHTER
    finally:
        window.close()


# ---------------------------------------------------------------- at Match's display mode (Even motion at faster speeds)
def matched_player(tmp_path, monkeypatch, hold=True, **kw):
    """A player whose display Match the display to the video holds at the video's mode (the Local Player's
    local_refresh.holds_video_rate; tests/test_refresh_rate.py drives the real one)."""
    window, props = faster_player(tmp_path, monkeypatch, **kw)
    state = {'hold': hold}
    monkeypatch.setattr(window, 'motion_matched_hold', lambda: state['hold'])
    window.hold = state
    return window, props


def at_speed(window, speed, hz=24.0, fps=24.0, **kw):
    window.speed.setValue(speed)
    playing(window, hz=hz, fps=fps, **kw)


@pytest.mark.parametrize('speed, form, status', [
    (1.25, motion.FULL, 'Every frame used · 30 fps on 24 Hz'),
    (1.5, motion.FULL, 'Every frame used · 36 fps on 24 Hz'),
    (2.5, motion.OVER2, 'Evened out, some frames not shown · 60 fps on 24 Hz'),
    (3.5, motion.OVER3, 'Evened out, some frames not shown · 84 fps on 24 Hz')])
def test_with_motion_off_a_faster_speed_at_matchs_mode_uses_every_frame(tmp_path, monkeypatch, speed, form, status):
    """24p held at 24 Hz by Match, sped up: one picture a refresh (every frame used up to 2x; above it some
    frames are not shown), Motion's mode left off and the display left alone; the sound and subtitles follow
    Motion's delay; Fit's key is this display rate."""
    window, props = matched_player(tmp_path, monkeypatch)
    try:
        assert window._motion_level() == 'off'
        at_speed(window, speed)
        assert ours(props) == [motion.shader_name(1920, 1080, faster=form)]
        assert window.motion_status == status
        assert window.picture_values()['motion'] == status.split(' · ')[0]
        assert f'Motion: {status}' in window.processing_lines()
        # Motion's page says what runs while its switch is off, not that nothing does
        from luxacris.player_ui import kept_line, picture_rows

        def sections():
            return [r['text'] for r in picture_rows(window, 'motion') if r['kind'] == 'section']
        assert status in sections() and kept_line(window.motion_mode) not in sections()
        assert window.motion_wish() is None                  # Motion asks nothing of the display
        opts = props['glsl-shader-opts']
        assert opts['motion_level'] == str(motion.LEVEL_IDS['smooth'])
        assert float(opts['motion_f']) == pytest.approx(speed)
        assert props['video-sync'] == 'display-resample'
        assert props['audio-delay'] == round(motion.lag(24.0), 3) and props['sub-delay'] == round(motion.lag(24.0), 3)
        assert window.motion_faster_key() == (1920, 1080, 24.0, round(24.0 * speed, 3))
        # back at the display's rate or below: Motion is off again, as chosen
        for slower in (1.0, 0.75):
            at_speed(window, slower)
            assert not ours(props) and window.motion_status == 'Off' and window.picture_values()['motion'] == 'Off'
            # 24p on 24 Hz: nothing judders, Remove judder (kept) is not needed; at 0.75x it would help
            assert kept_line('Remove judder' + (', not needed for this video' if slower == 1.0 else '')) in sections()
            assert props.get('video-sync', 'audio') == 'audio' and window.motion_lag() == 0.0
    finally:
        window.close()


def test_remove_judder_at_matchs_mode_uses_every_frame_too_and_partial_and_smooth_keep_their_rules(
        tmp_path, monkeypatch):
    window, props = matched_player(tmp_path, monkeypatch)
    try:
        window.set_picture({'motion': 'Remove judder'})
        at_speed(window, 1.5)
        assert ours(props) and window.motion_status == 'Every frame used · 36 fps on 24 Hz'
        assert window.motion_wish() == 'multiple'            # as before: Match's mode with Match on
        window.set_picture({'motion': 'Smooth'})
        assert window.motion_status == 'Smooth · every frame used · 36 fps on 24 Hz'      # Smooth's own, unchanged
        assert window.motion_wish() == 'highest'
        window.set_picture({'motion': 'Off'})
        window.compare.setChecked(True)                      # the original: nothing runs
        window.apply_picture()
        assert not ours(props) and window.picture_values()['motion'] == 'Off'
    finally:
        window.close()


@pytest.mark.parametrize('speed', [2.0, 3.0, 4.0, 5.0])
def test_whole_ratios_and_more_than_4_frames_keep_mpvs_skipping_at_matchs_mode(tmp_path, monkeypatch, speed):
    window, props = matched_player(tmp_path, monkeypatch)
    try:
        at_speed(window, speed)
        assert not ours(props) and window.motion_status == 'Off' and props.get('video-sync', 'audio') == 'audio'
    finally:
        window.close()


def test_without_matchs_hold_motion_off_stays_off(tmp_path, monkeypatch):
    """Windowed, Match off, the display at Motion's or the desktop's rate, or Even motion at faster speeds off."""
    from PySide6.QtTest import QTest
    window, props = matched_player(tmp_path, monkeypatch, hold=False)
    try:
        at_speed(window, 1.5)
        assert not ours(props) and window.motion_status == 'Off'
        window.hold['hold'] = True
        window.motion_hold_changed()
        QTest.qWait(1)
        assert ours(props)
        window.hold['hold'] = False
        window.motion_hold_changed()
        QTest.qWait(1)
        assert not ours(props) and window.motion_status == 'Off' and props.get('video-sync', 'audio') == 'audio'
    finally:
        window.close()


@pytest.mark.parametrize('change, status, row', [
    ({'params': {**NV12, 'rotate': 270}}, 'Off · frames skipped: not for a video turned by 90° yet',
     'Frames skipped · not for a turned video'),
    ({'build': False}, 'Off · frames skipped: this mpv build does not pass every frame to Motion',
     'Frames skipped · not with this mpv build')])
def test_at_matchs_mode_where_it_cannot_run_frames_are_skipped_and_it_says_why(tmp_path, monkeypatch, change,
                                                                               status, row):
    """Off means off: nothing runs in its place; the Motion row says why and Refresh rate keeps saying frames are
    skipped (tests/test_refresh_rate.py)."""
    window, props = matched_player(tmp_path, monkeypatch, build=change.pop('build', True))
    try:
        at_speed(window, 1.5, **change)
        assert not ours(props) and window.motion_status == status
        assert window.picture_values()['motion'] == row
        assert props.get('video-sync', 'audio') == 'audio' and window.motion_lag() == 0.0
        assert window.motion_faster_key() is None
    finally:
        window.close()


@pytest.mark.parametrize('change, value', [({}, 'Every frame used'),
                                           ({'params': {**NV12, 'rotate': 270}},
                                            'Frames skipped · not for a turned video')], ids=['runs', 'cannot'])
@pytest.mark.parametrize('auto', [False, True], ids=['off', 'Auto'])
def test_at_matchs_mode_the_motion_row_says_what_its_forms_do(tmp_path, monkeypatch, change, value, auto):
    """Motion off, or following Auto, which gives Off here, at Match's mode with the video sped up past the display:
    the row says what the forms for faster frames do, run or not, in one form, beside a switch that shows the setting
    (design 10 R2): no "Off" beside an off switch, and Auto, on, is not credited with what it did not choose (its
    choice on the Motion page says its own answer first)."""
    from luxacris.player_ui import picture_rows
    window, props = matched_player(tmp_path, monkeypatch)
    try:
        if auto:
            window.set_picture({'motion': 'Auto'})
        at_speed(window, 1.5, **change)
        window._frame_deinterlace(window._file_serial, False)
        said = f'Auto · off · {value[:1].lower()}{value[1:]}' if auto else value
        row = next(r for r in picture_rows(window, 'post') if r.get('title') == 'Motion')
        assert (row['checked'], row['value']) == (auto, said)
        choice = next(r for r in picture_rows(window, 'motion') if r.get('title') == 'Auto')
        assert choice['value'] == (said.removeprefix('Auto · ') if auto else '')
    finally:
        window.close()


def test_fits_readings_at_matchs_mode_are_judged_at_its_rate(tmp_path, monkeypatch):
    window, props = matched_player(tmp_path, monkeypatch)
    monkeypatch.setattr(window, '_tier_measurable', lambda: True)
    stored = []
    monkeypatch.setattr(window, '_tier_store', lambda cost, again=False: stored.append((cost.frame, again)))
    line = FASTER_LINE * 1000 / 24
    try:
        at_speed(window, 1.5)
        assert window.motion_runs.faster == motion.FULL
        assert not window._motion_fit_reading(reading(line - 0.1))
        assert not window._motion_fit_reading(reading(line + 1))
        assert window._motion_fit_reading(reading(line + 0.5))
        assert window.motion_runs.faster == motion.LIGHTER
        assert window.motion_status == 'Every frame used, lighter for this GPU · 36 fps on 24 Hz'
        assert window.picture_values()['motion'] == 'Every frame used, lighter for this GPU'
        assert window.notes[-1].endswith("with Motion at the video's display mode (every frame used), the lighter "
                                         "form from now")
    finally:
        window.close()


def test_a_speed_change_alone_starts_and_stops_the_forms_at_matchs_mode(tmp_path, monkeypatch):
    """The speed control's own path (no other change): the forms start above the display's rate and stop at it."""
    from PySide6.QtTest import QTest
    window, props = matched_player(tmp_path, monkeypatch)
    try:
        playing(window, hz=24.0, fps=24.0)
        assert not ours(props)
        window.speed.setValue(1.5)
        QTest.qWait(5)
        assert ours(props) and window.motion_status == 'Every frame used · 36 fps on 24 Hz'
        window.speed.setValue(1.0)
        QTest.qWait(5)
        assert not ours(props) and window.motion_status == 'Off'
    finally:
        window.close()


def test_at_matchs_mode_the_check_names_what_ran(tmp_path, monkeypatch):
    """A step at Match's mode undone by the check: the Playback log names Motion at the video's display mode,
    not the Motion menu's Off."""
    window, props = matched_player(tmp_path, monkeypatch)
    try:
        at_speed(window, 2.5)
        assert window.motion_runs.faster == motion.OVER2
        counting(window)
        for _ in range(window.MOTION_SLOW_POLLS):
            poll(window, 0.76 * window.display_fps)
        assert not window.motion_running and window._motion_check is not None
        checked(window, 0.77)
        assert window.motion_running and window.motion_runs.faster == motion.OVER2
        assert window.notes[-1] == ("Motion: mpv showed 18.2 of 24 refreshes a second with Motion at the video's "
                                    "display mode and 18.5 with Motion off at 1920x1080: the shortfall is there "
                                    "without Motion, Motion at the video's display mode again")
    finally:
        window.close()


def test_at_matchs_mode_too_slow_says_off_and_leaves_motions_own_memory(tmp_path, monkeypatch):
    """Neither form fits: frames skipped and said, as Off (Remove judder too); what Smooth found too slow
    elsewhere stays known."""
    window, props = matched_player(tmp_path, monkeypatch)
    try:
        smooth_slow = (1920, 1080, 'smooth', 120.0, 'every')
        window.motion_slow = smooth_slow
        at_speed(window, 1.5)
        assert ours(props) and window.motion_slow == smooth_slow
        window.set_picture({'motion': 'Remove judder'})
        assert ours(props)
        window._motion_faster_down('a test')                # the lighter form first, then off
        assert window.motion_runs.faster == motion.LIGHTER
        window._motion_faster_down('a test')
        assert not ours(props) and window.motion_status == 'Off · frames skipped: faster than this GPU'
        assert window.motion.toolTip().endswith('Now: Off · frames skipped: faster than this GPU')
    finally:
        window.close()


def test_at_matchs_mode_an_output_in_other_colours_keeps_the_forms(tmp_path, monkeypatch):
    window, props = matched_player(tmp_path, monkeypatch)
    try:
        at_speed(window, 1.5)
        assert ours(props)
        assert window.motion.toolTip().endswith('Now: Every frame used · 36 fps on 24 Hz')
        window._target_changed({'gamma': 'bt.1886', 'primaries': 'bt.2020'})
        assert ours(props) and window.motion_status == 'Every frame used · 36 fps on 24 Hz'
        window._target_changed({'gamma': 'bt.1886', 'primaries': 'bt.709'})
        assert ours(props) and window.motion_status == 'Every frame used · 36 fps on 24 Hz'
    finally:
        window.close()
