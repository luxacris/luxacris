# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Design 10 (UX-A) VERIFY items in a real mpv 0.41 (vo=gpu-next, libplacebo):
what the menus' Auto values resolve to. Run with LUXACRIS_INTEGRATION=1 on Windows.

Same off-screen, non-activating, muted player as test_display_output_mpv (its
fixture samples the foreground window throughout); nothing changes a system
setting (the default audio device is only read)."""
import hashlib
import os

import pytest

import media
from luxacris import local_audio_extras
from luxacris.display_output import DisplaySetup, display_arguments
from luxacris.local_tone import AUTO_CURVE, peak_detect_value
from test_display_output_mpv import HDR_TAG, make_clip, player, pytestmark  # noqa: F401

HDR400 = {'target-colorspace-hint': 'yes', 'target-trc': 'pq', 'target-prim': 'bt.2020', 'target-peak': 400}


def shot(player, tmp_path, name):
    path = tmp_path / f'{name}.png'
    player.settle(0.3)
    response = player.reply('screenshot-to-file', str(path), 'window')
    assert response.get('error') == 'success', response
    return hashlib.sha1(path.read_bytes()).hexdigest()


def passes(player):
    """Descriptions of the render passes of the last fresh frame (vo-passes)."""
    player.settle(0.8)
    return [p.get('desc', '') for p in (player.query('vo-passes') or {}).get('fresh', [])]


def test_auto_tone_curve_is_spline(player, tmp_path):
    """tone-mapping=auto renders exactly as spline (libplacebo's pl_tone_map_auto
    alias), for an SDR and a 400-nit HDR target; the other curves differ."""
    clip = tmp_path / 'ramp.y4m'
    make_clip(clip)
    player.start(clip, [f'--vf={HDR_TAG}', '--screenshot-format=png',
                        *display_arguments(DisplaySetup(mode='sdr'), player.info)])
    assert AUTO_CURVE == 'spline'
    for target in ('sdr', 'hdr400'):
        if target == 'hdr400':
            for key, value in HDR400.items():
                assert player.reply('set_property', key, value).get('error') == 'success'
        looks = {}
        for curve in ('auto', 'spline', 'bt.2390', 'bt.2446a', 'clip'):
            assert player.reply('set_property', 'tone-mapping', curve).get('error') == 'success'
            looks[curve] = shot(player, tmp_path, f'{target}-{curve}')
        assert looks['auto'] == looks['spline'], target
        assert len({looks[c] for c in ('spline', 'bt.2390', 'bt.2446a', 'clip')}) == 4, target
    player.reply('set_property', 'tone-mapping', 'auto')
    player.reply('set_property', 'pause', False)
    assert any('spline tone map' in desc for desc in passes(player))     # mpv names the curve it runs


def test_auto_peak_detection_runs_for_hdr_video_only(player, tmp_path):
    """hdr-compute-peak=auto (Dynamic peak detection on) is on in gpu-next: the
    "peak detection" pass runs for HDR video the player tone-maps, as with yes;
    no removes it; SDR video gets none."""
    clip = tmp_path / 'ramp.y4m'
    make_clip(clip)
    player.start(clip, [f'--vf={HDR_TAG}', *display_arguments(DisplaySetup(mode='sdr'), player.info)])
    found = {}
    for value in ('auto', 'yes', 'no'):
        assert player.reply('set_property', 'hdr-compute-peak', value).get('error') == 'success'
        found[value] = any('peak detection' in desc for desc in passes(player))
    assert found == {'auto': True, 'yes': True, 'no': False}
    # The clip is tagged HDR by a filter, so video-out-params carries what a real file's video-params do.
    video = player.query('video-out-params')
    assert 'avg-pq-y' not in video          # no Dolby Vision brightness: nothing replaces the measurement
    assert peak_detect_value(DisplaySetup(mode='sdr'), player.info, video, loaded=True) == 'Measuring'
    player.reply('set_property', 'hdr-compute-peak', 'auto')
    assert player.reply('vf', 'remove', '@hdrtag').get('error') == 'success'      # now SDR video
    assert not any('peak detection' in desc for desc in passes(player))
    video = player.query('video-out-params')
    assert peak_detect_value(DisplaySetup(mode='sdr'), player.info, video, loaded=True) == 'Not used · SDR video'


def test_output_range_auto_is_reported_in_the_target(player, tmp_path):
    """video-output-levels=auto renders full range (an RGB swapchain), and
    video-target-params colorlevels follows a manual choice: the Output range
    row reads the target, not a rule of ours."""
    clip = tmp_path / 'ramp.y4m'
    make_clip(clip)
    player.start(clip, [f'--vf={HDR_TAG}', *display_arguments(DisplaySetup(), player.info)])
    assert player.query('video-output-levels') == 'auto'
    assert player.query('video-target-params')['colorlevels'] == 'full'
    for levels in ('limited', 'full', 'auto'):
        assert player.reply('set_property', 'video-output-levels', levels).get('error') == 'success'
        player.settle()
        assert player.query('video-target-params')['colorlevels'] == ('full' if levels == 'auto' else levels)
    assert player.query('video-params')['colorlevels'] == 'limited'      # the Input range row's source


def test_windows_default_device_is_named_as_in_mpvs_list(player, tmp_path):
    """The Core Audio default endpoint (read only) is one of mpv's own WASAPI
    devices, by the same name 'auto' opens."""
    clip = tmp_path / 'ramp.y4m'
    make_clip(clip)
    player.start(clip, [])
    device = local_audio_extras.default_output_device()
    names = [entry.get('name') for entry in player.query('audio-device-list') or []]
    if device is None:
        assert not any(str(name).startswith('wasapi/') for name in names)   # no output device at all
    else:
        assert device.startswith('wasapi/{') and device in names


def test_peak_detection_with_dolby_vision_is_pinned_by_the_source(player, tmp_path):
    """The repository has no Dolby Vision sample and none can be made without an
    RPU tool (test_tone_metadata_on_real_dolby_vision_and_hdr10plus_films checks
    local films when present). libplacebo skips "peak
    detection" when a frame carries the RPU's L1 brightness (renderer.c
    hdr_update_peak: `if (pass->img.color.hdr.avg_pq_y) goto cleanup;` in
    v7.360.0-132-gc42968d; upstream b8afb286, 2026-09-30, later runs it unless
    HDR10+ and CIE-Y metadata are both present), so the menu says 'Not used ·
    Dolby Vision' (local_tone.peak_detect_value). This pins the libplacebo
    build that statement was read from: a different one re-checks it. The player's
    mpv build carries patches on c42968d (installer/mpv-patches/libplacebo-*.patch); none changes
    hdr_update_peak's Dolby Vision skip for the frames shown. A new build re-reads it."""
    clip = tmp_path / 'ramp.y4m'
    make_clip(clip)
    player.start(clip, [f'--vf={HDR_TAG}'])
    version = str(player.query('libplacebo-version'))
    assert any(build in version for build in ('c42968d', 'v7.360.0-133-g47357091', 'v7.360.0-134-g847fac5e',
                                              'v7.360.0-139-g7023006e2', 'v7.360.0-146-g8231e00c7',
                                              'v7.360.0-146-gd11dec344', 'v7.360.0-148-g2e929d388',
                                              'v7.360.0-149-g1d089c363', 'v7.360.0-150-g8e4b8476f',
                                              'v7.360.0-151-g12434dc6b', 'v7.360.0-152-g823612552',
                                              'v7.360.0-154-gd001cd0d3', 'v7.360.0-157-gc15e48163',
                                              'v7.360.0-159-gb592bef61', 'v7.360.0-160-g93e022c0b',
                                              'v7.360.0-162-g1a79612ea', 'v7.360.0-162-g3863f18ca',
                                              'v7.360.0-163-g6dd29b6fd')), \
        f'libplacebo {version}: re-read hdr_update_peak for Dolby Vision'


def tone_metadata_now(player, curve, dolby_vision=False, peak_detect=True, params='video-params'):
    from luxacris.picture_status import tone_metadata
    return tone_metadata(player.query(params), passes(player), curve, dolby_vision, peak_detect)


def test_tone_metadata_follows_libplacebo_on_a_tagged_clip(player, tmp_path):
    """picture_status.tone_metadata from the real video-params and vo-passes: an
    HDR clip without metadata is measured (hdr-compute-peak=auto); with peak
    detection off libplacebo assumes PQ's 10000 nits, as its tone-map pass shows.
    The clip is tagged HDR by a filter, so video-out-params carries what a real
    file's video-params do."""
    from luxacris.picture_status import tone_pass
    clip = tmp_path / 'ramp.y4m'
    make_clip(clip)
    player.start(clip, [f'--vf={HDR_TAG}', *display_arguments(DisplaySetup(mode='sdr'), player.info)])
    player.reply('set_property', 'pause', False)
    out = {'params': 'video-out-params'}
    assert tone_metadata_now(player, 'spline', **out) == 'measured peak'
    assert tone_metadata_now(player, 'st2094-40', **out) == 'measured peak · no HDR10+ in this file'
    assert player.reply('set_property', 'hdr-compute-peak', 'no').get('error') == 'success'
    assert tone_metadata_now(player, 'spline', peak_detect=False, **out) == 'no HDR metadata · assumes 10000 nits'
    assert tone_pass(passes(player)).source == 10000


def test_on_enlarged_video_the_measured_peak_the_status_names_drives_the_mapping(tmp_path):
    """The player's window, its own options (the peak kept on the GPU where the build carries libplacebo 0010), an
    SDR output, Measure scenes ahead off, Lanczos chosen from 1x in the Rescale pipeline editor (Double off): mpv's
    scaler enlarges the 320x180 clip in a pass of its own, and libplacebo measures the peak before that pass. The
    tone line the player shows and libplacebo's tone pass, read from one pass list: the line says "measured peak"
    and the curve maps a flat 300-nit HDR10 clip (MaxCLL 1000) from its measured peak. Build 20261224 said
    "measured peak" there and mapped from 1000."""
    import json
    from PySide6.QtCore import QSettings
    from conftest import styled_app
    from luxacris.picture_status import tone_pass
    from test_display_output_mpv import make_hdr10
    from test_local_integration import Player
    from test_mpv_patches_mpv import write_flat_pq
    clip = make_hdr10(write_flat_pq(tmp_path / 'flat.y4m', 300), tmp_path / 'flat.mkv')
    if clip is None:
        pytest.skip('libx265 could not encode the clip')
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    for key, value in {'rescale': True, 'display/mode': 'sdr', 'display/scene_ahead': False,
                       'rescalePolicy': json.dumps({'bands': [{'below': 1.0, 'chain': ['downscale']},
                                                              {'upto': None, 'chain': []}]})}.items():
        settings.setValue(key, value)
    settings.sync()
    del settings
    player = Player(styled_app(), tmp_path, clip)
    window = player.window
    try:
        player.loaded()
        window.backend.set('loop-file', 'inf')
        window.set_info(True)       # the I overlay reads libplacebo's passes while it shows
        # The GPU path's pass names the peak of a frame the GPU has finished: where none has since the start or
        # the 1-second clip's loop, it names the static one for a frame or two. A curve from the measured peak
        # within 20 s; 20261224's stays at 1000.
        try:
            player.wait(lambda: (t := tone_pass(window.display.passes or ())) is not None and t.source < 350, 20)
        except AssertionError:
            pass        # the assertion below says what was read
        passes = list(window.display.passes or ())   # one snapshot: the line and the curve from one pass list
        line, tone = window.display.tone_line(), tone_pass(passes)
        assert any('upscaling' in p for p in passes), passes        # mpv's scaler, a pass of its own
        assert tone and 'measured peak' in line and tone.dynamic and 250 < tone.source < 350, (line, passes)
    finally:
        player.close()


@pytest.mark.parametrize('name, rpu_on, rpu_off, menu_off', [
    # Dolby Vision 8.1 only: the RPU's L1; with the RPU off the peak is measured
    ('dolby-vision-8.1', 'dynamic: Dolby Vision (L1)', 'measured peak', 'Measuring'),
    # Dolby Vision 8.1 + HDR10+ (with its percentiles): with the RPU off HDR10+ takes over, unmeasured
    ('dolby-vision-8.1-hdr10plus', 'dynamic: Dolby Vision (L1)', 'dynamic: HDR10+ (ST 2094-40)',
     'Not used · HDR10+ metadata'),
])
def test_tone_metadata_on_real_dolby_vision_and_hdr10plus_films(player, name, rpu_on, rpu_off, menu_off):
    """What drives the tone curve on real films (measured), with
    hardware decoding, as libplacebo's passes show it: the "reshaping" pass and no
    "peak detection" while the RPU is applied; with it off (format:dolbyvision=no,
    what "Apply Dolby Vision metadata" off sends) video-params keeps the L1, but
    libplacebo measures unless HDR10+ gives the brightness."""
    path, start = media.span(name)      # spans of your own videos (tests/media.py)
    player.start(path, ['--hwdec=d3d11va', f'--start={start}', '--mute=yes',
                        *display_arguments(DisplaySetup(mode='sdr'), player.info)])
    player.reply('set_property', 'pause', False)
    names = passes(player)
    assert any('reshaping' in n for n in names) and not any('peak detection' in n for n in names)
    assert tone_metadata_now(player, 'spline', dolby_vision=True) == rpu_on
    assert player.reply('vf', 'add', '@luxacris-dv:format:dolbyvision=no').get('error') == 'success'
    player.settle(1.0)
    video = player.query('video-params')
    assert video.get('colormatrix') == 'dolbyvision' and video.get('avg-pq-y')     # the decoder's L1 stays
    assert player.query('video-out-params').get('colormatrix') != 'dolbyvision'
    assert tone_metadata_now(player, 'spline') == rpu_off
    assert peak_detect_value(DisplaySetup(mode='sdr'), player.info, video, loaded=True) == menu_off
