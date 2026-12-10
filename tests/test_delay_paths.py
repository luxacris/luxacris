# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The audio delay per device and output path: a TV takes a different time for
PCM, a Dolby Digital it decodes and an Atmos bitstream, so each keeps its own
delay (0 until set) and the one playing applies (against a fake mpv)."""
import json

from PySide6.QtWidgets import QLabel

from luxacris.audio_menu import chosen_delays
from luxacris.local_audio import AudioSetup, delay_for, delay_osd, output_path, path_delays, with_delay
from test_local_ac3 import AC3, DEC20, DEC71, ENCODE, PCM20, SPDIF, TRUEHD71, state
from test_local_audio_extras import loadfile, prop
from test_local_player import listed, load, make_window, media, no_display_probe  # noqa: F401

TRUEHD_OUT = {'format': 'spdif-truehd', 'samplerate': 192000, 'channel-count': 8, 'channels': '7.1'}
PASS_AC3 = AudioSetup(encode_ac3=True, passthrough=('ac3',))


def test_output_path_of_the_playing_track():
    assert output_path(state(TRUEHD71, SPDIF, DEC71), ENCODE) == 'encode'
    assert output_path(state(AC3, SPDIF, SPDIF), PASS_AC3) == 'ac3'
    assert output_path(state(TRUEHD71, TRUEHD_OUT), AudioSetup(passthrough=('truehd',))) == 'truehd'
    assert output_path(state(TRUEHD71, PCM20, DEC71), AudioSetup()) == 'pcm'
    # Not known yet: no track, no output, no format.
    assert output_path(state(None, PCM20), AudioSetup()) == ''
    assert output_path(state(TRUEHD71, PCM20, ao=None), AudioSetup()) == ''
    assert output_path(state(TRUEHD71, {}), AudioSetup()) == ''
    assert output_path(None, AudioSetup()) == ''


def test_every_path_starts_at_zero():
    delays = with_delay({}, 'auto', -0.05, 'encode')
    assert delays == {'auto|encode': -0.05}
    assert delay_for(delays, 'auto', 'encode') == -0.05
    assert delay_for(delays, 'auto', 'pcm') == 0 and delay_for(delays, 'wasapi/{x}', 'encode') == 0
    assert with_delay(delays, 'auto', 0, 'encode') == {}   # 0 is the default: not stored
    # The settings keep path entries only: anything else is dropped.
    stored = {'auto': -0.17, 'auto|pcm': '0.0405', 'auto|truehd': 0, 'wasapi/{a}|eac3': 9, '|pcm': 1,
              'auto|bogus': 1, 3: 1}
    assert path_delays(stored) == {'auto|pcm': 0.041, 'wasapi/{a}|eac3': 2.0}
    assert path_delays(None) == {}
    assert delay_osd(-0.05, 0.0, path='encode') == 'Audio delay -50 ms · Dolby Digital encoding'


def test_the_delay_follows_the_output_path(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'audio/encode_ac3': 'true', 'audio/passthrough': 'ac3',
                                                       'audio/delays': json.dumps({'auto': -0.17})})
    try:
        assert chosen_delays(window.settings) == {}   # the old device-wide delay is gone: 0 everywhere
        load(window, fake, files['Ep 1.mkv'], tracks=[{'type': 'video', 'id': 1}, TRUEHD71])
        assert window.output_path == 'pcm' and window.audio_delay() == 0   # PCM until known
        fake.clear()
        for name, data in (('current-ao', 'wasapi'), ('audio-params', DEC71), ('audio-out-params', SPDIF)):
            prop(window, name, data)
        assert window.output_path == 'encode' and fake.sets() == []   # also 0: nothing to send
        assert window.settings.value('audio/output_path') == 'encode'
        window.set_audio_delay(-0.05)
        assert fake.calls[-1] == ('show-text', 'Audio delay -50 ms · Dolby Digital encoding', 2000)
        assert json.loads(window.settings.value('audio/delays')) == {'auto|encode': -0.05}
        # A stereo track goes out as PCM: its own delay, 0 as it was never set.
        fake.clear()
        prop(window, 'audio-params', DEC20)
        prop(window, 'audio-out-params', PCM20)
        assert window.output_path == 'pcm' and fake.sets() == [('audio-delay', 0)]
        assert window.device_audio_delay() == 0
        window.set_audio_delay(-0.12)
        # Back to the encoder: its own delay comes back.
        fake.clear()
        prop(window, 'audio-params', DEC71)
        prop(window, 'audio-out-params', SPDIF)
        assert fake.sets() == [('audio-delay', -0.05)] and window.device_audio_delay() == -0.05
        # The delay page names the path it changes.
        menu = window.settings_menu
        menu.options('delay')
        texts = [w.text() for w in menu.body.findChildren(QLabel)]
        assert 'This output · Dolby Digital encoding · -50 ms' in texts, texts
        assert chosen_delays(window.settings) == {'auto|encode': -0.05, 'auto|pcm': -0.12}
        # The file's own offset stays on top of whichever path plays.
        window.set_file_audio_delay(0.02)
        assert window.audio_delay() == -0.03
        # The next file starts with the last path's delay (corrected once its output is known).
        window.close_file()
        load(window, fake, files['Ep 2.mkv'], tracks=[{'type': 'video', 'id': 1}, AC3])
        assert window.audio_delay() == -0.05
        fake.clear()
        prop(window, 'current-ao', 'wasapi')
        prop(window, 'audio-params', SPDIF)   # the AC3 track passes through
        prop(window, 'audio-out-params', SPDIF)
        assert window.output_path == 'ac3' and fake.sets() == [('audio-delay', 0)]
    finally:
        window.close()


def test_the_next_session_starts_with_the_last_paths_delay(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'audio/output_path': 'encode', 'audio/encode_ac3': 'true',
                                                       'audio/delays': json.dumps({'auto|encode': -0.05})})
    try:
        assert window.output_path == 'encode' and window.device_audio_delay() == -0.05
        load(window, fake, files['Ep 1.mkv'])
        assert loadfile(fake)[4]['audio-delay'] == '-0.05'
    finally:
        window.close()
    window, fake = make_window(tmp_path, monkeypatch, {'audio/output_path': 'bogus'})
    try:
        assert window.output_path == 'pcm'
    finally:
        window.close()


def test_a_setup_change_waits_for_mpvs_new_output(tmp_path, monkeypatch, media):
    """Encoding turned off over an spdif-ac3 output: until mpv reports the new
    output, the old one would read as AC3 passthrough (its delay sent, saved)."""
    folder, files = media
    delays = {'auto|encode': -0.05, 'auto|ac3': -0.1, 'auto|pcm': -0.02}
    window, fake = make_window(tmp_path, monkeypatch, {'audio/encode_ac3': 'true', 'audio/passthrough': 'ac3',
                                                       'audio/delays': json.dumps(delays)})
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=[{'type': 'video', 'id': 1}, TRUEHD71])
        for name, data in (('current-ao', 'wasapi'), ('audio-params', DEC71), ('audio-out-params', SPDIF)):
            prop(window, name, data)
        assert window.output_path == 'encode'
        fake.clear()
        window.set_audio_setup(encode_ac3=False)
        assert [s for s in fake.sets() if s[0] == 'audio-delay'] == []
        assert window.output_path == 'encode' and window.settings.value('audio/output_path') == 'encode'
        prop(window, 'audio-out-params', DEC71)   # mpv reopens the output as PCM
        assert window.output_path == 'pcm' and ('audio-delay', -0.02) in fake.sets()
    finally:
        window.close()


def test_a_delay_changed_while_the_file_opens_is_sent_again(tmp_path, monkeypatch, media):
    """loadfile carries the delay as a per-file option, applied when the file
    starts: a change made in between would be undone, so the delay mpv plays with is sent again at each file's load
    (an entry mpv opens itself has no option of ours)."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_path(files['Ep 1.mkv'])
        assert loadfile(fake)[4]['audio-delay'] == '0'
        window.set_audio_delay(-0.05, osd=False)
        fake.clear()
        load(window, fake, files['Ep 1.mkv'], open=False)
        assert ('audio-delay', -0.05) in fake.sets()
        # Unchanged since loadfile: the same delay again.
        window.close_file()
        load(window, fake, files['Ep 2.mkv'])
        fake.clear()
        load(window, fake, files['Ep 2.mkv'], open=False)
        assert [s for s in fake.sets() if s[0] == 'audio-delay'] == [('audio-delay', -0.05)]
    finally:
        window.close()


def test_by_default_the_sound_waits_for_the_screen_on_vulkan(tmp_path, monkeypatch, media):
    """Sync to the display is on by default: with nothing stored, the sound waits the screen's 3 refreshes on
    Vulkan from the first file on (design 10.5), and the next file starts with it before its track list is read."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    delays = lambda: [s for s in fake.sets() if s[0] == 'audio-delay']     # noqa: E731
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'current-gpu-context', 'winvk')
        prop(window, 'display-fps', 23.976)
        assert window.screen_lag() == 3 / 23.976
        assert delays()[-1] == ('audio-delay', 0.125)
        fake.clear()
        window.open_path(files['Ep 2.mkv'])
        listed(window)
        assert loadfile(fake)[4]['audio-delay'] == '0.125'      # the file's start option holds the share
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        assert window.media_tracks == [] and window.screen_lag() == 3 / 23.976     # its track list not read yet
        window.audio_state['audio-out-params'] = {'format': 'floatp'}
        window._update_audio_status()                   # an output change before the track list's reply
        prop(window, 'track-list', [{'type': 'video', 'id': 1, 'selected': True}])
        assert delays() == [('audio-delay', 0.125)]     # its load's, never one without the share
    finally:
        window.close()


def test_the_sound_waits_with_the_picture_for_the_screen(tmp_path, monkeypatch, media):
    """mpv on Vulkan is not told when a picture is shown: under display sync each one waits 3 refreshes to be
    shown, so the sound is delayed by as much on top of the viewer's own delay, and sent again when the display's
    rate, the GPU API, the sync, bitstreaming, the speed, the video track or its rate changes it (design 10.5)."""
    from luxacris.local_refresh import RefreshRateFeature
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch,
                               {'audio/delays': json.dumps({'auto|pcm': 0.02, 'auto|ac3': 0.02}),
                                'display/refresh_sync': 'audio'})       # the viewer turned Sync to the display off
    sync = next(f for f in window.features if isinstance(f, RefreshRateFeature))
    delays = lambda: [s for s in fake.sets() if s[0] == 'audio-delay']     # noqa: E731
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'current-gpu-context', 'winvk')
        prop(window, 'display-fps', 23.976)
        assert window.screen_lag() == 0 and window.audio_delay() == 0.02     # the audio clock: not known, none
        fake.clear()
        sync.set_sync('display-resample')
        assert window.screen_lag() == 3 / 23.976
        assert delays() == [('audio-delay', 0.145)]
        # mpv's delays are in the video's time: at 2x the wait is twice as much of it
        fake.clear()
        window.speed.setValue(2.0)
        assert window.screen_lag() == 6 / 23.976 and delays()[-1] == ('audio-delay', 0.27)
        window.speed.setValue(1.0)
        assert delays()[-1] == ('audio-delay', 0.145)
        fake.clear()
        prop(window, 'display-fps', 120.0)
        assert delays() == [('audio-delay', 0.045)]
        fake.clear()
        prop(window, 'display-fps', 120.0)
        prop(window, 'current-gpu-context', 'winvk')
        assert delays() == []                           # nothing changed: nothing sent
        # mpv reads the wait itself on Direct3D 11 (the change alone: Double or Restore chosen would also
        # apply the picture again, which sends it too)
        window._gpu_context_changed('d3d11')
        assert delays() == [('audio-delay', 0.02)] and window.screen_lag() == 0
        fake.clear()
        prop(window, 'current-gpu-context', 'winvk')
        assert delays() == [('audio-delay', 0.045)]
        sections = lambda: [label.text() for label in window.settings_menu.body.findChildren(QLabel)]  # noqa: E731
        window.settings_menu.options('delay')
        assert 'Display · +25 ms, keeps the sound with the picture' in sections()
        assert window.info_tail().count('Audio delay: +20 ms') == 1    # the overlay: the viewer's own alone
        # Bitstreamed, mpv leaves display sync (it cannot resample the sound): no wait to follow (the two
        # paths' delays are the same, so the share alone changes)
        fake.clear()
        prop(window, 'audio-params', {'format': 'spdif-ac3'})
        prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
        assert window.screen_lag() == 0 and delays() == [('audio-delay', 0.02)]
        # ... unless Motion syncs, which then times the frames without resampling
        with monkeypatch.context() as m:
            m.setattr(window, 'motion_sync_mode', lambda: 'display-vdrop')
            assert window.screen_lag() == 3 / 120
        fake.clear()
        window.audio_state['audio-out-params'] = {'format': 'floatp'}
        window._update_audio_status()
        assert window.screen_lag() == 3 / 120 and delays() == [('audio-delay', 0.045)]
        # Nor where mpv leaves display sync otherwise, or the API or the rate is not known
        with monkeypatch.context() as m:
            for name, value in (('gpu_context', ''), ('gpu_context', 'd3d11'), ('display_fps', True),
                                ('motion_sync_active', False)):
                m.setattr(window, name, value)
                if name == 'motion_sync_active':       # mpv's word counts while Motion asks for its sync
                    assert window.screen_lag() == 3 / 120
                    m.setattr(window, 'motion_sync_mode', lambda: 'display-resample')
                assert window.screen_lag() == 0, name
                m.undo()
        # Frames over 0.5 s at the playback speed (mpv's handle_display_sync_frame), followed as the rate arrives
        fps = window.video_fps
        fake.clear()
        window._set_fps(1.0)
        assert delays() == [('audio-delay', 0.02)]
        window.speed.setValue(2.0)                      # 1 frame a second at 2x: 0.5 s, synced
        assert delays()[-1] == ('audio-delay', 0.07)
        window.speed.setValue(1.0)
        assert delays()[-1] == ('audio-delay', 0.02)
        window._set_fps(2.0)                            # 0.5 s: synced
        assert delays()[-1] == ('audio-delay', 0.045)
        window._set_fps(fps)
        fake.clear()
        cover = [{'type': 'video', 'id': 1, 'selected': True, 'albumart': True}]
        prop(window, 'track-list', cover)               # cover art: a still picture
        assert delays() == [('audio-delay', 0.02)]
        # an attached cover ahead of the film, not selected: the film is synced
        prop(window, 'track-list', [{'type': 'video', 'id': 1, 'albumart': True},
                                    {'type': 'video', 'id': 2, 'selected': True}])
        assert delays()[-1] == ('audio-delay', 0.045)
        fake.clear()
        prop(window, 'track-list', [{'type': 'video', 'id': 1, 'selected': True, 'image': True}])    # an image
        assert delays() == [('audio-delay', 0.02)]
        prop(window, 'track-list', [{'type': 'video', 'id': 1, 'selected': True}])
        assert delays()[-1] == ('audio-delay', 0.045)
        fake.clear()                                    # an audio-only file: no picture to sync to the display
        prop(window, 'track-list', [{'type': 'audio', 'id': 1, 'selected': True}])
        assert delays() == [('audio-delay', 0.02)] and window.screen_lag() == 0
        prop(window, 'track-list', [{'type': 'video', 'id': 1, 'selected': True}])
        assert delays()[-1] == ('audio-delay', 0.045)
        # a delay sent with the share (here Motion's or the viewer's) counts as sent: not sent twice
        window.display_fps = 60.0
        window._send_delays()
        fake.clear()
        window._follow_screen()
        assert delays() == []
        for unknown in (None, 0, 0.0):                  # no rate known: no wait to follow
            prop(window, 'display-fps', unknown)
            assert window.screen_lag() == 0
        prop(window, 'display-fps', 120.0)
        fake.clear()
        sync.set_sync('audio')
        assert delays() == [('audio-delay', 0.02)]
        window.settings_menu.options('delay')
        assert not any(text.startswith('Display') for text in sections())
    finally:
        window.close()


def test_with_the_audio_clock_the_sound_waits_for_the_screen_where_the_frames_come_at_its_rate(
        tmp_path, monkeypatch, media):
    """mpv's audio clock (Sync to the display off, or bitstreamed sound, where mpv leaves display sync): where the
    frames at the playback speed come at the display's rate (within 0.005 %) each picture waits about as long as under
    display sync, so the sound waits the same 3 refreshes on Vulkan; at another rate it does not (design 10.5)."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'display/refresh_sync': 'audio'})
    delays = lambda: [s for s in fake.sets() if s[0] == 'audio-delay']     # noqa: E731
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'current-gpu-context', 'winvk')
        prop(window, 'display-fps', 23.976)
        assert window.screen_lag() == 0                 # the frames' rate not known yet
        fake.clear()
        window._set_fps(23.976)
        assert window.screen_lag() == 3 / 23.976 and delays() == [('audio-delay', 0.125)]
        prop(window, 'display-fps', 23.975)             # a display a hair slower: still one frame a refresh
        assert window.screen_lag() == 3 / 23.975
        prop(window, 'display-fps', 23.9745)            # 0.006 % apart: more than rounding, not matched
        assert window.screen_lag() == 0
        prop(window, 'display-fps', 23.975)
        fake.clear()
        window._set_fps(24.0)                           # 0.1 % off the display: not matched
        assert window.screen_lag() == 0 and delays() == [('audio-delay', 0.0)]
        window._set_fps(60000 / 1001)                   # 59.94 fps on a display reporting 59.951 Hz: 0.018 % apart,
        prop(window, 'display-fps', 59.951)             # more than rounding: not matched
        assert window.screen_lag() == 0
        prop(window, 'display-fps', 59.94)
        assert window.screen_lag() == 3 / 59.94
        prop(window, 'display-fps', 23.976)
        window._set_fps(23.976)
        fake.clear()
        prop(window, 'display-fps', 120.0)              # 5 refreshes a frame: about half a refresh, not followed
        assert window.screen_lag() == 0 and delays() == [('audio-delay', 0.0)]
        # the frames at the playback speed: 23.976 fps at 2x on 47.952 Hz is one a refresh
        prop(window, 'display-fps', 47.952)
        assert window.screen_lag() == 0
        fake.clear()
        window.speed.setValue(2.0)
        assert window.screen_lag() == 6 / 47.952 and delays() == [('audio-delay', 0.125)]
        window.speed.setValue(1.0)
        assert window.screen_lag() == 0
        # deinterlaced, one frame per field: 25 fps interlaced on 50 Hz is one picture a refresh
        window._set_fps(25.0)
        prop(window, 'display-fps', 50.0)
        assert window.screen_lag() == 0
        fake.clear()
        window._deinterlace_now(True)
        assert window.screen_lag() == 3 / 50 and delays() == [('audio-delay', 0.06)]
        fake.clear()
        window._deinterlace_now(False)
        assert delays() == [('audio-delay', 0.0)]
        # no moving picture: none at a matched rate either
        window._set_fps(23.976)
        prop(window, 'display-fps', 23.976)
        assert window.screen_lag() == 3 / 23.976
        prop(window, 'track-list', [{'type': 'video', 'id': 1, 'selected': True, 'albumart': True}])
        assert window.screen_lag() == 0
        prop(window, 'track-list', [{'type': 'video', 'id': 1, 'selected': True},
                                    {'type': 'audio', 'id': 1, 'selected': True}])
        # Direct3D 11 reads the wait itself
        window._gpu_context_changed('d3d11')
        assert window.screen_lag() == 0
        prop(window, 'current-gpu-context', 'winvk')
        # Sync to the display on, then bitstreamed: mpv leaves display sync for its audio clock, at the same rate
        from luxacris.local_refresh import RefreshRateFeature
        sync = next(f for f in window.features if isinstance(f, RefreshRateFeature))
        sync.set_sync('display-resample')
        assert window.screen_lag() == 3 / 23.976
        fake.clear()
        prop(window, 'audio-params', {'format': 'spdif-ac3'})
        prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
        assert window.screen_lag() == 3 / 23.976 and delays() == []     # the same wait: nothing sent
        prop(window, 'display-fps', 120.0)              # but mpv's audio clock on a faster display: none
        assert window.screen_lag() == 0
    finally:
        window.close()
