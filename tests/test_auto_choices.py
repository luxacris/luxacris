# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Auto debanding and artifact removal in the player: which source signals
reach pmp_deband.choose and rca.auto.choose, when the picture is reapplied, and
that a debander that cannot run is off, never mpv's deband in its place."""
from pathlib import Path
import re
import time

import pytest

MP4 = {'type': 'video', 'id': 1, 'selected': True, 'codec': 'hevc'}


def change(window, name, data):
    window._event({'event': 'property-change', 'name': name, 'data': data})


@pytest.fixture
def make_player(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    windows = []

    def make(**saved):
        settings = QSettings(str(tmp_path / f'player{len(windows)}.ini'), QSettings.Format.IniFormat)
        for key, value in saved.items():
            settings.setValue(key, value)
        window = PlayerWindow(settings=settings)
        window.props, window.sets = {}, []

        def record(key, value):
            window.props[key] = value
            window.sets.append(key)
        monkeypatch.setattr(window.backend, 'set', record)
        windows.append(window)
        return window
    try:
        yield make
    finally:
        for window in windows:
            window.close()


def pmp(window):
    return [Path(s).name for s in window.props['glsl-shaders'] if Path(s).name.startswith('pmp-')]


def rca_shaders(window):
    return [Path(s).name for s in window.props['glsl-shaders'] if Path(s).name.startswith('rca-')]


def playing(window, w=3840, h=2160, pixelformat='yuv420p10', source='C:/films/film.mkv'):
    window.source = source
    change(window, 'video-params', {'w': w, 'h': h, 'pixelformat': pixelformat, 'gamma': 'pq'})
    change(window, 'container-fps', 23.976)


def test_auto_follows_the_source_as_its_signals_arrive(make_player):
    window = make_player()
    assert window.debander.currentText() == 'Auto'
    playing(window)
    assert 'quality' in pmp(window)[0] and 'bitrate unknown' in window.deband_status
    # A UHD Blu-ray remux (MKV statistics tag): reference grade, left untouched
    change(window, 'track-list', [{**MP4, 'metadata': {'BPS': '60000000'}}])
    assert pmp(window) == [] and window.props['deband'] is False
    assert window.deband_status.startswith('Debanding off · auto · reference-grade 10-bit')
    # A streaming encode, rate from file size over duration
    change(window, 'track-list', [MP4])
    window.duration = 7200
    change(window, 'file-size', 12e6 * 7200 / 8)
    assert 'compressed' in pmp(window)[0] and 'streaming-grade' in window.deband_status
    # Dolby Vision profile 7 is off whatever the rate, and the stats say which profile
    change(window, 'track-list', [{**MP4, 'dolby-vision-profile': 7}])
    assert pmp(window) == [] and 'Dolby Vision profile 7' in window.stats.text()
    # The next file starts from scratch
    window._event({'event': 'start-file'})
    assert (window.file_size, window.stream_bitrate, window.dv_profile) == (0, 0, None)


def test_a_stream_bitrate_counts_only_for_its_own_video(make_player):
    window = make_player()
    playing(window, 1920, 1080, 'yuv420p', 'https://www.youtube.com/watch?v=aqz-KE-bpKQ')
    assert 'compressed' in pmp(window)[0] and 'streamed video, bitrate unknown' in window.deband_status
    # mpv keeps the previous yt-dlp result; another video's bitrate is ignored
    change(window, 'storyboard', {'video': 'Ab3_dE5-gH7', 'bitrate': 40e6})
    assert window.stream_bitrate == 0
    change(window, 'storyboard', {'video': 'aqz-KE-bpKQ', 'bitrate': 40e6})
    assert window.stream_bitrate == 40e6
    change(window, 'track-list', [{**MP4, 'codec': 'vp9'}])
    assert 'quality' in pmp(window)[0] and '40 Mb/s VP9' in window.deband_status


def test_nothing_is_substituted_for_pmp(make_player):
    window = make_player()
    playing(window, 1920, 1080, 'yuv444p')
    assert window.props['deband'] is False and pmp(window) == []
    assert window.deband_status == 'Debanding off · pixel format yuv444p is not supported by Deband'
    assert window.picture_values()['deband'] == 'Off · pixel format yuv444p is not supported by Deband'   # not Auto's
    assert not window.strength.isEnabled()
    playing(window, 1920, 1080, 'yuv420p')
    window._diagnostic('[vo/gpu-next/libplacebo] shader compilation failed')
    # Double is loaded before Deband: which of them ran waits for the picture size (1:1: not Double)
    assert not window.deband_failed and window._held_failure
    change(window, 'osd-dimensions', {'w': 1920, 'h': 1080, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0})
    window._scaling_timer.timeout.emit()
    assert window.deband_failed and window.props['deband'] is False and pmp(window) == []
    assert window.deband_status == 'Debanding off · Deband shader failed on this GPU'
    assert window.picture_values()['deband'] == 'Off · failed on this GPU'      # the row says it too
    window.set_picture({'debander': 'mpv built-in'})
    assert window.props['deband'] is True and window.strength.isEnabled()
    assert window.picture_state()['debanders'] == ['Auto', 'Deband · compressed video', 'Deband · detail-preserving',
                                                   'mpv built-in']


def test_a_saved_choice_loads_as_saved(make_player):
    assert make_player(debander='Deband · compressed video').debander.currentText() == 'Deband · compressed video'
    assert make_player(debander='mpv built-in').debander.currentText() == 'mpv built-in'
    window = make_player(artifacts=False, restorer='Restore · compressed video')
    assert not window.artifacts.isChecked() and window.restorer.currentText() == 'Restore · compressed video'


H264 = {'type': 'video', 'id': 1, 'selected': True, 'codec': 'h264'}


def test_auto_artifact_removal_decides_once_on_the_measured_bitrate(make_player):
    window = make_player()
    assert window.artifacts.isChecked() and window.restorer.currentText() == 'Auto'
    playing(window, 1920, 1080, 'yuv420p', 'C:/videos/talk.mkv')
    change(window, 'track-list', [H264])
    assert rca_shaders(window) == []
    assert window.artifact_status == 'Artifact removal off · auto · measuring the video bitrate'
    for _ in range(3):
        change(window, 'video-bitrate', 3e6)
    assert window.rca_final and window.rca_choice.preset == 'detail'
    assert rca_shaders(window)[0].startswith('rca-1920x1080-8bit-22-hdr-detail-')    # playing() is PQ
    assert window.artifact_status.startswith('Restore detail-preserving · auto · 3 Mb/s H.264 · 1920')
    # Final for the file: a later starved stretch does not flip the preset
    for _ in range(5):
        change(window, 'video-bitrate', 0.2e6)
    assert window.rca_choice.preset == 'detail'
    # The next file is decided afresh
    window._event({'event': 'start-file'})
    assert not window.rca_final and window.rca_estimate.samples == []


def test_a_new_reason_alone_does_not_resend_the_picture(make_player):
    window = make_player()
    playing(window, 1920, 1080, 'yuv420p', 'C:/videos/talk.mkv')
    change(window, 'track-list', [{**H264, 'demux-bitrate': 3e6}])
    assert window.rca_choice.preset == 'detail' and not window.rca_final
    window.sets.clear()
    change(window, 'video-bitrate', 3.2e6)      # a sample: the declared rate still decides
    change(window, 'duration', 3600)
    assert window.sets == [] and 'auto · ' in window.artifact_status
    change(window, 'video-bitrate', 8e6)
    change(window, 'video-bitrate', 8e6)        # measured well above the declared rate: the declared rate decides
    assert window.rca_choice.preset == 'detail' and window.rca_final and window.sets == []


def test_a_whole_stream_rate_that_changes_before_the_pick_is_final_resends_the_picture(make_player):
    # A statistics tag above the file's own rate (copied by a re-encode) is dropped once the file's
    # size and duration are known: the file's average then decides, and the new preset is sent
    window = make_player()
    playing(window, 1920, 1080, 'yuv420p', 'C:/videos/talk.mkv')
    change(window, 'track-list', [{**H264, 'metadata': {'BPS': '3000000'}}])
    assert window.rca_choice.preset == 'detail' and not window.rca_final
    window.sets.clear()
    change(window, 'duration', 3600)
    change(window, 'file-size', 0.5e6 * 3600 / 8)
    assert window.rca_choice.preset == 'compressed' and 'glsl-shaders' in window.sets
    for _ in range(3):
        change(window, 'video-bitrate', 3e6)
    assert window.rca_final and window.rca_choice.preset == 'compressed'


def test_the_frame_rate_falls_back_to_the_track_and_feeds_dithering(make_player):
    window = make_player()
    window.source = 'C:/videos/talk.mkv'
    change(window, 'video-params', {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'})
    change(window, 'track-list', [{**H264, 'demux-fps': 59.94}])
    assert window.video_fps == 59.94
    change(window, 'container-fps', None)       # no container rate: the track's stays
    assert window.video_fps == 59.94


# Labels no build of Lux Acris offers, as a settings file of another build could hold them.
UNKNOWN = {'restorer': 'Restore · a label of another build', 'debander': 'Deband · a label of another build',
           'dither': 'Dither · a label of another build', 'denoiser': 'Denoise · a label of another build'}


def test_an_unknown_saved_label_falls_back_like_any_unknown_value(make_player, tmp_path):
    from PySide6.QtCore import QSettings
    from luxacris.app import PlayerWindow
    from luxacris.config import DEFAULT_DEBANDER, DEFAULT_DENOISER, DEFAULT_DITHER, DEFAULT_RESTORER
    path = tmp_path / 'unknown.ini'
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    for key, value in UNKNOWN.items():
        settings.setValue(key, value)
    settings.sync()
    window = PlayerWindow(settings=QSettings(str(path), QSettings.Format.IniFormat))
    try:
        assert window.restorer.currentText() == DEFAULT_RESTORER
        assert window.debander.currentText() == DEFAULT_DEBANDER
        assert window.dither.currentText() == DEFAULT_DITHER
        assert window.denoiser.currentText() == DEFAULT_DENOISER
    finally:
        window.close()
    saved = QSettings(str(path), QSettings.Format.IniFormat)
    assert {k: saved.value(k) for k in UNKNOWN} == UNKNOWN


@pytest.mark.parametrize('initial, denoiser, strength, deinterlace, keys', [
    ({'denoiser': 'strong', 'deband_strength': 'strong', 'deinterlace': 'no'},
     0, 'Balanced', 'Auto', ('medium', 'balanced', 'auto')),
    ({}, 1, 'Strong', 'Off', ('strong', 'strong', 'no')),
])
def test_text_choices_are_saved_by_their_keys(make_player, initial, denoiser, strength, deinterlace, keys):
    """Denoise, Deband's strength and Deinterlacing are saved by their keys, never their labels."""
    from luxacris.config import DENOISERS
    window = make_player(**initial)
    window.denoiser.setCurrentText(list(DENOISERS)[denoiser])
    window.deband_strength.setCurrentText(strength)
    window.deinterlace.setCurrentText(deinterlace)
    window.close()
    saved = window.settings
    assert (saved.value('denoiser'), saved.value('deband_strength'), saved.value('deinterlace')) == keys


def test_a_saved_list_is_not_offered(make_player):
    """A value the settings file holds as a list (an ini line with a comma) is no choice: the default runs."""
    from luxacris.config import DEFAULT_DENOISER
    window = make_player(denoiser=['medium', 'strong'])
    assert window.denoiser.currentText() == DEFAULT_DENOISER


@pytest.mark.parametrize('key', sorted(UNKNOWN))
def test_an_unknown_label_from_the_browser_is_refused(key):
    from luxacris.browser_protocol import validate_picture
    with pytest.raises(ValueError):
        validate_picture({key: UNKNOWN[key]})


def test_a_quiet_start_never_undercuts_the_whole_file(make_player):
    # A remux without "remux" in its name: logos and fades at the start measure
    # far below the file's own average, which decides
    window = make_player()
    playing(window, 1920, 1080, 'yuv420p', 'C:/films/Movie (2019).mkv')
    window.duration = 7200
    change(window, 'file-size', 30e6 * 7200 / 8)
    change(window, 'track-list', [H264])
    for _ in range(3):
        change(window, 'video-bitrate', 1.5e6)
    assert window.rca_final and window.rca_choice.preset is None
    assert 'high quality source' in window.artifact_status and rca_shaders(window) == []


@pytest.mark.parametrize('start', [(2.0e6, 2.4e6, 2.2e6), (3.4e6, 4.1e6, 3.9e6)])
def test_where_a_web_video_starts_does_not_decide(make_player, start):
    # A 1080p30 VP9 web video at its manifest's 2.6 Mb/s: a busy opening (or a start in a busy
    # scene) measures above the off line, a calm one below; both get what the whole stream gets
    window = make_player()
    window.source = 'https://www.youtube.com/watch?v=abcdefghijk'
    change(window, 'video-params', {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'})
    change(window, 'container-fps', 30)
    change(window, 'track-list', [{'type': 'video', 'id': 1, 'selected': True, 'codec': 'vp9',
                                   'hls-bitrate': 2.6e6}])
    for bitrate in start:
        change(window, 'video-bitrate', bitrate)
    assert window.rca_final and window.rca_choice == window.rca_choice.__class__('detail', '2.6 Mb/s VP9')


def test_artifact_removal_waits_for_the_track_list(make_player):
    window = make_player()
    playing(window, 1920, 1080, 'yuv420p', 'C:/videos/talk.mkv')
    for _ in range(3):
        change(window, 'video-bitrate', 0.3e6)
    assert window.rca_choice == window.rca_choice.__class__(None, '') and not window.rca_final
    change(window, 'track-list', [H264])
    assert window.rca_choice.preset == 'compressed'


def test_a_streams_file_size_is_no_bitrate(make_player):
    window = make_player()
    playing(window, 1920, 1080, 'yuv420p', 'https://www.twitch.tv/videos/1')
    window.duration = 3600
    change(window, 'file-size', 4096)                # a playlist's size
    change(window, 'track-list', [H264])
    assert window._source().bitrate == 0 and 'streamed video, bitrate unknown' in window.deband_status
    assert window.rca_estimate.value is None


def test_a_fixed_choice_ignores_what_auto_would_pick(make_player):
    window = make_player()
    window.set_picture({'debander': 'Deband · detail-preserving', 'restorer': 'Restore · detail-preserving',
                        'sharpener': 'Low'})
    playing(window, 1920, 1080, 'yuv420p', 'C:/videos/talk.mkv')
    change(window, 'track-list', [H264])
    window.sets.clear()
    window.duration = 3600
    change(window, 'file-size', 0.3e6 * 3600 / 8)    # Auto would now pick compressed for both
    assert window.deband_choice.preset == 'compressed' and window.sets == []


def test_sharpens_auto_follows_the_class_restores_auto_reads_whatever_restores_own_choice(make_player):
    window = make_player()
    window.set_picture({'restorer': 'Restore · detail-preserving'})     # Sharpen: Auto, as shipped
    playing(window, 1920, 1080, 'yuv420p', 'C:/videos/talk.mkv')
    change(window, 'track-list', [H264])
    window.sets.clear()
    window.duration = 3600
    change(window, 'file-size', 0.3e6 * 3600 / 8)    # Restore's Auto now reads it as heavily compressed
    assert window.rca_choice.preset == 'compressed' and window.sets != []
    assert 'heavily compressed source' in window.sharpen_status


def test_a_shader_whose_passes_never_run_is_switched_off_and_says_so(make_player, monkeypatch):
    """RCA and PMP gate their passes on the decoded plane size (luxacris.hook_gate).
    A decoder handing planes no gate expects would leave them silently idle:
    the rendered passes (vo-passes) are read after a second of playback, and a
    shader missing from two reads, each on a newly rendered frame, is switched
    off with the reason shown."""
    window = make_player()
    playing(window, 1920, 1080, 'yuv420p')
    window.set_picture({'restorer': 'Restore · compressed video', 'debander': 'Deband · compressed video'})
    assert rca_shaders(window) and pmp(window)
    requests, notes = [], []
    monkeypatch.setattr(window.backend, 'command', lambda *args: requests.append(args) or len(requests))
    monkeypatch.setattr(window.backend, 'note', notes.append)
    shown = {'visible': True, 'minimized': False}
    monkeypatch.setattr(window, 'isVisible', lambda: shown['visible'])
    monkeypatch.setattr(window, 'isMinimized', lambda: shown['minimized'])
    window.loaded, window.paused, window.hwdec = True, False, 'vulkan'

    def reply(data):
        window._event({'request_id': len(requests), 'error': 'success', 'data': data})

    def rca_only(frame):        # libplacebo's timings move with every rendered frame
        return {'fresh': [{'desc': 'RCA compressed conv1', 'samples': [frame, 7]},
                          {'desc': 'luxacris chroma 1', 'samples': [frame, 5]},     # Chroma, the default
                          {'desc': 'spline36 scaling', 'samples': [3, frame]}]}

    def check(position):
        window.position = position
        window._check_hooks()
        return requests[-1] if requests else None
    window._check_hooks()                       # no playback yet: no fresh frame to judge
    assert requests == [] and window._hook_timer.isActive()
    assert check(2.0) == ('get_property', 'vo-passes')
    reply({'fresh': []})                        # no passes reported: no verdict
    assert window.hook_idle == set() and window._hook_misses == 0
    # Minimised, or just after a seek: no read at all
    count = len(requests)
    shown['minimized'] = True
    check(4.0)
    shown['minimized'] = False
    window.backend.last_seek = time.monotonic()
    check(6.0)
    assert len(requests) == count and window._hook_timer.isActive()
    window.backend.last_seek = 0.0
    check(8.0)
    reply(rca_only(1))                          # the first list proves no frame came after the change
    assert window.hook_idle == set() and window._hook_misses == 0
    for position in (10.0, 12.0, 14.0):         # occluded: mpv renders nothing, time-pos moves on
        check(position)
        reply(rca_only(1))
    assert window.hook_idle == set() and window._hook_misses == 0 and window._hook_timer.isActive()
    check(16.0)
    reply(rca_only(2))
    assert window.hook_idle == set() and window._hook_misses == 1 and window._hook_timer.isActive()
    check(18.0)
    reply(rca_only(3))
    reason = 'did not run on the decoded frames (decoder vulkan (zero-copy))'
    assert window.hook_idle == {'pmp'} and pmp(window) == [] and window.props['deband'] is False
    assert window.deband_status == f'Debanding off · Deband {reason}'
    assert notes[-1].startswith('Player: Deband did not run on the decoded frames (decoder vulkan (zero-copy))')
    # the off state and its reason, in the user's terms: no developer switch
    assert notes[-1].endswith('; switched off for this video.') and 'LUXACRIS_' not in notes[-1]
    assert rca_shaders(window) and window.artifact_status.startswith('Restore compressed video')
    assert f'Debanding: off · Deband {reason}' in window.processing_lines()
    assert window.picture_values()['deband'] == 'Off · did not run'
    # Choosing mpv's deband is another debander, not Deband standing in: no Deband line then
    window.set_picture({'debander': 'mpv built-in'})
    assert window.props['deband'] is True and not any(re.search(r'\bDeband\b', line) for line in window.processing_lines())
    # The next file starts from scratch
    window._event({'event': 'start-file'})
    assert window.hook_idle == set() and not window._hook_timer.isActive()


def test_the_idle_note_reaches_the_playback_log(make_player, monkeypatch):
    window = make_player()
    window.hwdec = 'no'
    assert window._hook_idle_reason() == 'did not run on the decoded frames (decoder software)'
    window.backend.note('Player: test line')
    assert 'Player: test line' in window.backend.last_log


def fail_deint(window):
    # mpv's warning as an IPC log-message (request_log_messages), in order with start-file
    window._event({'event': 'log-message', 'prefix': 'deint', 'level': 'error', 'text': 'creating deinterlacer failed' + chr(10)})


def test_a_hardware_decoder_failing_during_play_is_said(make_player, monkeypatch):
    """mpv moves on from a hardware decoder that fails during play (FFmpeg 0001 fails the pictures after a flush
    whose new decoder could not be made): the Playback log says so; mpv's own lines below it say why."""
    notes = []
    window = make_player()
    monkeypatch.setattr(window.backend, 'note', lambda message, *quoted: notes.append(message.format(*quoted)))
    playing(window, 1920, 1080, 'yuv420p')
    change(window, 'hwdec-current', 'd3d11va')
    window._event({'event': 'log-message', 'prefix': 'vd', 'level': 'warn',
                   'text': 'Attempting next decoding method after failure of d3d11va.' + chr(10)})
    assert notes[-1] == ('Player: hardware decoding (d3d11va) failed during play; '
                         'mpv decodes with its next method from here')
    count = len(notes)
    window._event({'event': 'log-message', 'prefix': 'vd', 'level': 'warn',
                   'text': 'Error while decoding frame (hardware decoding)!' + chr(10)})
    assert len(notes) == count


def test_frames_this_mpv_cannot_deinterlace_are_decoded_to_memory_and_said(make_player, monkeypatch):
    """The bundled FFmpeg has no bwdif_vulkan: mpv cannot deinterlace Vulkan Video's
    frames. The player switches that video to vulkan-copy (mpv then deinterlaces on
    the CPU) as a file-local option, says so, and starts the next file afresh."""
    monkeypatch.delenv('LUXACRIS_HWDEC', raising=False)
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    notes = []
    window = make_player()
    monkeypatch.setattr(window.backend, 'note', notes.append)
    playing(window, 1920, 1080, 'yuv420p')
    change(window, 'current-gpu-context', 'winvk')
    change(window, 'deinterlace-active', True)
    assert window.picture_values()['deinterlace'] == 'Auto · active'
    fail_deint(window)      # before mpv names the decoder
    assert 'file-local-options/hwdec' not in window.props and not window.deint_failed
    change(window, 'hwdec-current', 'vulkan')
    assert window.props['file-local-options/hwdec'] == 'vulkan-copy' and window.deint_copy == 'vulkan-copy'
    assert 'decoding with vulkan-copy for this video' in notes[-1]
    fail_deint(window)      # frames already queued: no verdict
    assert not window.deint_failed
    change(window, 'hwdec-current', 'vulkan-copy')
    assert window.picture_values()['deinterlace'] == 'Auto · active (CPU)'
    assert 'Deinterlacing: Auto · frames marked interlaced · on the CPU (decoder vulkan-copy)' in window.processing_lines()
    assert window.renderer_line() == ('Renderer: Vulkan · decoder vulkan-copy (copy-back) · vulkan-copy: this mpv '
                                      'cannot deinterlace vulkan frames on the GPU')
    assert 'Decoder: vulkan-copy (copy-back) · vulkan-copy' in window.stats.text()
    assert window.picture_state()['renderer'] == window.renderer_line()
    fail_deint(window)      # even in memory: failed, said so
    assert window.deint_failed and window.picture_values()['deinterlace'] == 'Auto · failed'
    assert 'Deinterlacing: failed · see the Playback log' in window.processing_lines()
    window._event({'event': 'start-file'})
    assert not window.deint_copy and not window.deint_failed     # mpv drops the file-local decoder itself


def test_mpv_last_words_as_the_window_closes_turn_nothing_off(make_player):
    """backend.close waits for mpv's last output: a shader failure in it is logged, and blames or turns
    off nothing, on a window that is closing."""
    window = make_player()
    playing(window, 1920, 1080, 'yuv420p')
    window._closing = True
    window._diagnostic('[vo/gpu-next/libplacebo] shader compilation failed')
    window._diagnostic('[vo/gpu-next/libplacebo] Failed to parse user shader')
    assert not window.deband_failed and not window._held_failure and window._parse_log is None
    assert not window._parse_timer.isActive()


def test_sharpen_is_chosen_after_restore_on_the_chain_that_runs_and_keyed_as_without_fits_steps(make_player,
                                                                                                monkeypatch):
    """A heavily compressed SDR source enlarged 2× by Upscale: Medium with Restore, Low without it (the
    measured picks). Fit's Restore off runs Low too, and the chain's cache key names Medium, the Sharpen of the
    chain without steps (as it names Restore's)."""
    window = make_player()
    window.set_picture({'restorer': 'Restore · detail-preserving'})
    playing(window, 1920, 1080, 'yuv420p', 'C:/videos/talk.mkv')
    change(window, 'track-list', [H264])
    window.duration = 3600
    change(window, 'file-size', 0.3e6 * 3600 / 8)    # heavily compressed
    monkeypatch.setattr(window, '_doubles_now', lambda: False)     # Upscale enlarges
    change(window, 'osd-dimensions', {'w': 3840, 'h': 2160})
    window._scaling_changed()
    assert window.sharpen_status == 'Medium · auto · heavily compressed source · SDR output'
    assert 'sharpen-medium-sdr-' in window._tier_wants['sharpen']
    window.set_picture({'artifacts': False})
    assert window.sharpen_status == 'Low · auto · heavily compressed source, without Restore · SDR output'
    window.set_picture({'artifacts': True})
    window.tier_steps = ('restore',)                 # Fit to this GPU's Restore off
    window.apply_picture()
    assert window.rca_tier == 'off' and window.sharpen_strength == 'low'
    assert 'sharpen-medium-sdr-' in window._tier_wants['sharpen']
    shaders = [Path(s).name for s in window.props.get('glsl-shaders', [])]
    assert any(s.startswith('sharpen-low-sdr-') for s in shaders), shaders
