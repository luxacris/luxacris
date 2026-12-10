# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""WP-B (design 9.2): keep the receiver awake, release the exclusive device on pause, per-file delay, night mode."""
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton

from luxacris.local_app import LocalPlayerWindow
from luxacris.local_audio import (NIGHT_GRAPHS, RELEASED, ReceiverSetup, delay_osd, dump_receiver, load_receiver,
                                  night_arguments,
                               night_filter, night_properties, receiver_arguments)
from luxacris.local_audio_extras import AudioExtrasFeature
from luxacris.local_library import Library
from step_sliders import pick, slider_names
from test_local_player import AUDIO, load, loadfile, make_window, media, no_display_probe  # noqa: F401

K, M = Qt.Key, Qt.KeyboardModifier
PCM = {'format': 'floatp', 'channel-count': 2, 'channels': 'stereo', 'samplerate': 48000}
SPDIF = {'format': 'spdif-ac3', 'channel-count': 2, 'channels': 'stereo', 'samplerate': 48000}
LOCAL_AID = 'file-local-options/aid'


# ---------------------------------------------------------------- pure model

def test_receiver_settings_round_trip_and_reject_unknown_values():
    setup = ReceiverSetup(silence=True, wait_open=0.5, release_after=300)
    assert load_receiver(dump_receiver(setup)) == setup
    # QSettings (INI) hands back strings.
    assert load_receiver({'silence': 'true', 'wait_open': '1', 'release_paused': '30'}) == ReceiverSetup(True, 1.0, 30)
    assert load_receiver({'silence': 'false', 'wait_open': '7', 'release_paused': 'x'}) == ReceiverSetup()
    assert load_receiver(None) == ReceiverSetup()


def test_receiver_arguments_only_differ_from_mpv_defaults():
    assert receiver_arguments(ReceiverSetup()) == []
    assert receiver_arguments(ReceiverSetup(silence=True, wait_open=0.5)) == [
        '--audio-stream-silence=yes', '--audio-wait-open=0.5']
    assert night_arguments('strong') == ['--ad-lavc-ac3drc=2', '--audio-normalize-downmix=yes']
    assert night_arguments('off') == []
    assert night_properties('off') == {'ad-lavc-ac3drc': 0.0, 'audio-normalize-downmix': False}
    assert night_properties('light') == {'ad-lavc-ac3drc': 1.0, 'audio-normalize-downmix': True}


def test_night_filter_is_labelled_and_never_for_a_bitstream():
    assert night_filter('off') == ''
    assert night_filter('light') == f"@luxacris-night:lavfi=[{NIGHT_GRAPHS['light']}]"
    assert night_filter('strong').startswith('@luxacris-night:lavfi=[dynaudnorm=')
    assert night_filter('strong', bitstreaming=True) == ''
    # Levels in dB (ffmpeg parses the suffix; verified against mpv 0.41).
    assert 'threshold=-24dB' in NIGHT_GRAPHS['light'] and 'makeup=9dB' in NIGHT_GRAPHS['strong']


def test_delay_osd_text():
    assert delay_osd(0.02, 0.02) == 'Audio delay +40 ms (file +20 · device +20)'
    assert delay_osd(0.12, 0.0) == 'Audio delay +120 ms'
    assert delay_osd(0.12, 0.0, breakdown=True) == 'Audio delay +120 ms (file 0 · device +120)'
    assert delay_osd(0.0, -0.05) == 'Audio delay -50 ms (file -50 · device 0)'
    assert delay_osd(0.0, 0.0) == 'Audio delay 0 ms'


# ---------------------------------------------------------------- window helpers

def extras_of(window):
    feature = window.audio_extras
    assert isinstance(feature, AudioExtrasFeature)
    return feature


def pause(window, paused=True):
    window._event({'event': 'property-change', 'name': 'pause', 'data': paused})


def prop(window, name, data):
    window._event({'event': 'property-change', 'name': name, 'data': data})


def exclusive_window(tmp_path, monkeypatch, release='30', **settings):
    monkeypatch.setattr(AudioExtrasFeature, 'RELEASE_UNIT_MS', 1)
    monkeypatch.setattr(AudioExtrasFeature, 'RESTORE_MS', 5000)
    values = {'audio/exclusive': 'true', 'audio/release_paused': release, **settings}
    return make_window(tmp_path, monkeypatch, values)


def until(condition, timeout=5.0):
    """Whether ``condition()`` holds within ``timeout`` s, the event loop running: a short product timer can
    run late on a loaded machine."""
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(10)
    return condition()


def released(window, fake, path):
    load(window, fake, path)
    prop(window, 'audio-params', PCM)
    pause(window)
    assert until(lambda: extras_of(window).released)
    return extras_of(window)


def unpaused(fake):
    return [c for c in fake.calls if c in (('cycle', 'pause'), ('set_property', 'pause', False))]


def countdown_ran(window):
    """The pause's release countdown started and ran out, whatever it decided."""
    timer = extras_of(window).release_timer
    return timer.isActive() and until(lambda: not timer.isActive())


# ---------------------------------------------------------------- keep receiver awake

def test_keep_awake_starts_with_mpv_and_changes_live(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'audio/silence': 'true', 'audio/wait_open': '1',
                                                       'audio/night': 'light'})
    try:
        arguments = window.mpv_arguments()
        for expected in ('--audio-stream-silence=yes', '--audio-wait-open=1', '--ad-lavc-ac3drc=1',
                         '--audio-normalize-downmix=yes'):
            assert expected in arguments, expected
        assert arguments[-1] == '--ao=null'
        # Without passthrough nothing can bitstream: night mode starts in the chain.
        assert f"--af-pre={night_filter('light')}" in arguments and extras_of(window).night.given
        window.set_audio_setup(passthrough=('ac3',))
        assert not any(a.startswith('--af') for a in window.mpv_arguments())
        window.set_audio_setup(passthrough=())
        load(window, fake, files['Ep 1.mkv'])
        fake.clear()
        extras_of(window).set_receiver(silence=False)
        assert fake.sets() == [('audio-stream-silence', False)] and fake.named('ao-reload')
        assert window.settings.value('audio/silence') in (False, 'false')
        fake.clear()
        extras_of(window).set_receiver(wait_open=2.0)
        assert fake.sets() == [('audio-wait-open', 2.0)] and fake.named('ao-reload')
        fake.clear()
        extras_of(window).set_receiver(wait_open=3.0)  # not offered: ignored
        assert fake.calls == [] and extras_of(window).setup.wait_open == 2.0
        assert extras_of(window).receiver_value() == 'Wait 2 s'
    finally:
        window.close()


# ---------------------------------------------------------------- release on pause

def test_release_after_pause_and_unpause_waits_for_the_device(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = exclusive_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'audio-params', PCM)
        fake.clear()
        pause(window)
        assert not fake.calls
        assert until(lambda: fake.sets() == [(LOCAL_AID, 'no')]), fake.sets()
        feature = extras_of(window)
        assert feature.released
        # mpv closes the output: the window sees aid no and no audio params.
        prop(window, 'aid', False)
        prop(window, 'audio-params', None)
        prop(window, 'current-ao', None)
        assert window.audio_status() == RELEASED
        assert window.audio_status()[1] == 'Audio device released (paused)'
        # The library keeps the track (intended_aid), not 'no'.
        assert window._record_current().aid == 1
        fake.clear()
        window.key_action(K.Key_Space, M.NoModifier)()
        assert fake.sets() == [(LOCAL_AID, 1)] and not unpaused(fake)
        assert feature.restoring and not feature.released
        prop(window, 'aid', 1)
        assert not unpaused(fake)
        prop(window, 'audio-params', PCM)  # the device is back
        assert unpaused(fake) == [('set_property', 'pause', False)] and not feature.restoring
        pause(window, False)
        assert not feature.release_timer.isActive()
    finally:
        window.close()


def test_every_unpause_path_restores_the_track_first(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = exclusive_window(tmp_path, monkeypatch)
    try:
        paths = {'space': lambda: window.key_action(K.Key_Space, M.NoModifier)(),
                 'media play': lambda: window.key_action(K.Key_MediaPlay, M.NoModifier)(),
                 'media toggle': lambda: window.key_action(K.Key_MediaTogglePlayPause, M.NoModifier)(),
                 'play button': lambda: (window.play.setEnabled(True), window.play.click())}
        for name, run in paths.items():
            released(window, fake, files['Ep 1.mkv'])
            fake.clear()
            run()
            assert fake.sets() == [(LOCAL_AID, 1)] and not unpaused(fake), name
            prop(window, 'audio-params', PCM)
            assert unpaused(fake) == [('set_property', 'pause', False)], name
            pause(window, False)
    finally:
        window.close()


def test_pausing_again_before_the_device_is_back_stays_paused(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = exclusive_window(tmp_path, monkeypatch)
    try:
        feature = released(window, fake, files['Ep 1.mkv'])
        prop(window, 'audio-params', None)
        for again in (lambda: window.key_action(K.Key_Space, M.NoModifier)(),
                      lambda: window.key_action(K.Key_MediaPause, M.NoModifier)()):
            fake.clear()
            window.key_action(K.Key_K, M.NoModifier)()   # play: the device comes back first
            assert feature.restoring
            again()                                      # pause before it is back
            assert not feature.restoring
            prop(window, 'audio-params', PCM)            # the device is back: still paused
            assert not unpaused(fake) and window.paused
            # Still paused, so the device is released again later.
            assert until(lambda: feature.released and fake.sets()[-1] == (LOCAL_AID, 'no')), fake.sets()
            prop(window, 'audio-params', None)
    finally:
        window.close()


def test_restore_gives_up_waiting_after_a_while(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = exclusive_window(tmp_path, monkeypatch)
    monkeypatch.setattr(AudioExtrasFeature, 'RESTORE_MS', 20)
    try:
        released(window, fake, files['Ep 1.mkv'])
        prop(window, 'audio-params', None)
        fake.clear()
        window.toggle_pause()
        assert not unpaused(fake)
        # a busy device never answers: play anyway (status says why)
        assert until(lambda: unpaused(fake) == [('set_property', 'pause', False)]), unpaused(fake)
    finally:
        window.close()


def test_unpause_by_a_path_that_does_not_ask_brings_the_sound_back(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = exclusive_window(tmp_path, monkeypatch)
    try:
        feature = released(window, fake, files['Ep 1.mkv'])
        fake.clear()
        window.unpause()  # e.g. another feature finishing its own deferred unpause
        pause(window, False)
        assert (LOCAL_AID, 1) in fake.sets() and not feature.released
    finally:
        window.close()


def test_release_only_for_an_exclusive_device_with_a_video_track(tmp_path, monkeypatch, media):
    folder, files = media
    monkeypatch.setattr(AudioExtrasFeature, 'RELEASE_UNIT_MS', 1)
    window, fake = make_window(tmp_path, monkeypatch, {'audio/release_paused': '30'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        pause(window)
        assert countdown_ran(window)
        assert not extras_of(window).released and (LOCAL_AID, 'no') not in fake.sets()
        pause(window, False)
        window.set_audio_setup(passthrough=('ac3',))  # passthrough forces exclusive mode
        audio_only = [t for t in window.media_tracks if t['type'] != 'video']
        load(window, fake, files['Ep 2.mkv'], tracks=audio_only)
        pause(window)
        assert countdown_ran(window)
        assert not extras_of(window).released  # aid no would end an audio-only file
        pause(window, False)
        load(window, fake, files['Ep 1.mkv'])
        pause(window)
        assert until(lambda: extras_of(window).released)
    finally:
        window.close()


def test_close_or_open_another_file_while_released(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = exclusive_window(tmp_path, monkeypatch)
    try:
        feature = released(window, fake, files['Ep 1.mkv'])
        window.toggle_pause()  # restoring
        window.close_file()    # mpv drops file-local options with the file
        assert not feature.released and not feature.restoring and window.home_visible()
        assert not feature.release_timer.isActive() and not feature.restore_timer.isActive()
        fake.clear()
        prop(window, 'audio-params', PCM)
        assert not unpaused(fake)
        assert window.audio_status()[0] != RELEASED[0]

        feature = released(window, fake, files['Ep 1.mkv'])
        fake.clear()
        window.open_path(files['Ep 2.mkv'])
        assert not feature.released and LOCAL_AID not in dict(fake.sets())
        assert loadfile(fake)[4]['pause'] == 'no'
        # "Keep" while released takes the device back at once (still paused).
        feature = released(window, fake, files['Ep 2.mkv'])
        fake.clear()
        feature.set_receiver(release_after=0)
        assert fake.sets()[-1] == (LOCAL_AID, 1) and not feature.released and not unpaused(fake)

        feature.set_receiver(release_after=30)
        released(window, fake, files['Ep 1.mkv'])
        window.toggle_pause()
    finally:
        window.close()  # closing while restoring: timers stop, nothing fires later
    QTest.qWait(30)
    assert not extras_of(window).restore_timer.isActive()


# ---------------------------------------------------------------- per-file delay

def delay_sections(window):
    """The Audio delay page's section lines (the output's delay, this file's)."""
    menu = window.settings_menu
    menu.options('delay')
    return [label.text() for label in menu.body.findChildren(QLabel)
            if label.text().startswith(('This output', 'Last output', 'This file'))]


def test_ctrl_keys_nudge_this_files_delay_remembered_with_the_file(tmp_path, monkeypatch, media):
    folder, files = media
    library = Library(tmp_path / 'library.json')
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    try:
        window.set_audio_delay(0.02)
        load(window, fake, files['Ep 1.mkv'])
        assert loadfile(fake)[4]['audio-delay'] == '0.02'
        fake.clear()
        window.key_action(K.Key_Equal, M.ControlModifier)()
        window.key_action(K.Key_Equal, M.ControlModifier)()
        assert fake.sets()[-1] == ('audio-delay', 0.04)
        assert fake.calls[-1] == ('show-text', 'Audio delay +40 ms (file +20 · device +20)', 2000)
        assert window.audio_delay() == 0.04 and window.device_audio_delay() == 0.02
        # The Audio delay page shows both parts (before design 11.1 also two Advanced spins); the last
        # output's until mpv reports the one open now.
        assert delay_sections(window) == ['Last output · PCM · +20 ms', 'This file · +20 ms · Ctrl+− / Ctrl+=']
        prop(window, 'current-ao', 'wasapi')
        prop(window, 'audio-out-params', PCM)
        assert delay_sections(window) == ['This output · PCM · +20 ms', 'This file · +20 ms · Ctrl+− / Ctrl+=']
        window.position = 120.0
        # Another file starts with the device delay only; the offset went to the library.
        window.open_path(files['Ep 2.mkv'])
        assert library.entry(files['Ep 1.mkv']).extras == {'audio_offset': 0.02}
        assert loadfile(fake)[4]['audio-delay'] == '0.02' and window.file_audio_offset() == 0
        load(window, fake, files['Ep 2.mkv'], open=False)
        window.open_path(files['Ep 1.mkv'])
        assert loadfile(fake)[4]['audio-delay'] == '0.04' and window.file_audio_offset() == 0.02
        load(window, fake, files['Ep 1.mkv'], open=False)
        # Reopening the file after a renderer restart keeps it.
        window.open_source(resume=True)
        assert loadfile(fake)[4]['audio-delay'] == '0.04'
        load(window, fake, files['Ep 1.mkv'], open=False)
        # The device delay changes under the file offset.
        fake.clear()
        window.set_audio_delay(0.1)
        assert fake.sets() == [('audio-delay', 0.12)]
        assert fake.calls[-1] == ('show-text', 'Audio delay +120 ms (file +20 · device +100) · PCM', 2000)
        window.set_file_audio_delay(5)
        assert window.file_audio_offset() == 2.0  # ±2 s
        window.set_file_audio_delay(0)
        window.close_file()
        assert library.entry(files['Ep 1.mkv']).extras == {}
        # no file: the keys move the output's delay, and its section names them
        assert window.file_audio_offset() == 0 and delay_sections(window) == [
            'Last output · PCM · +100 ms · Ctrl+− / Ctrl+=']
        # Without a file the keys (not reachable on the home page) would change the device.
        window.nudge_audio_delay(10)
        assert window.device_audio_delay() == 0.11
    finally:
        window.close()


def test_delay_page_has_device_and_file_sections(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    rows = lambda: {b.accessibleName(): b for b in menu.body.findChildren(QPushButton)}
    try:
        menu.options('delay')
        assert 'File +10 ms' not in rows()  # no file: only the device
        load(window, fake, files['Ep 1.mkv'])
        menu.options('delay')
        rows()['File +50 ms'].click()
        assert window.file_audio_offset() == 0.05 and window.device_audio_delay() == 0
        assert menu.page == 'delay' and menu.focusWidget().accessibleName() == 'File +50 ms'
        rows()['+10 ms'].click()
        assert window.device_audio_delay() == 0.01 and window.audio_delay() == 0.06
        rows()['File reset'].click()
        assert window.file_audio_offset() == 0 and window.device_audio_delay() == 0.01
        sections = lambda: [label.text() for label in menu.body.findChildren(QLabel)]
        assert not any(text.startswith('Motion') for text in sections())
        monkeypatch.setattr(window, 'motion_lag', lambda: 0.0417)
        menu.options('delay')
        assert 'Motion · +42 ms, keeps the sound with the picture' in sections()
    finally:
        window.close()


# ---------------------------------------------------------------- night mode

def night_commands(fake):
    return [c for c in fake.calls if c[0] == 'af']


def test_night_mode_follows_the_bitstream_state(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    feature = extras_of(window)
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'current-ao', 'wasapi')
        prop(window, 'audio-out-params', PCM)
        fake.clear()
        feature.set_night('light')
        assert night_commands(fake) == [('af', 'pre', night_filter('light'))]
        assert ('ad-lavc-ac3drc', 1.0) in fake.sets() and ('audio-normalize-downmix', True) in fake.sets()
        assert window.settings.value('audio/night') == 'light'
        assert ('show-text', 'Night mode: Light', 2000) in fake.calls
        fake.clear()
        feature.set_night('strong')  # the label replaces the entry in place
        assert night_commands(fake) == [('af', 'pre', night_filter('strong'))]
        # Passthrough switched on while playing: the receiver gets the bitstream.
        fake.clear()
        prop(window, 'audio-out-params', None)  # reinit
        assert night_commands(fake) == []
        prop(window, 'audio-out-params', SPDIF)
        assert night_commands(fake) == [('af', 'remove', '@luxacris-night')]
        assert feature.night_value() == 'By your receiver (bitstreaming)'
        fake.clear()
        feature.set_night('light')  # chosen while bitstreaming: kept for PCM
        assert night_commands(fake) == []
        assert ('show-text', 'Night mode: Light · by your receiver (bitstreaming)', 2000) in fake.calls
        prop(window, 'audio-out-params', PCM)  # passthrough off again
        assert night_commands(fake) == [('af', 'pre', night_filter('light'))]
        fake.clear()
        feature.set_night('off')
        assert night_commands(fake) == [('af', 'remove', '@luxacris-night')]
        assert ('ad-lavc-ac3drc', 0.0) in fake.sets()
    finally:
        window.close()


def test_night_filter_leaves_before_a_file_that_may_bitstream(tmp_path, monkeypatch, media):
    folder, files = media
    monkeypatch.setattr(LocalPlayerWindow, 'AUDIO_QUERY_MS', (1,))
    window, fake = make_window(tmp_path, monkeypatch, {'audio/night': 'light', 'audio/passthrough': 'ac3'})
    feature = extras_of(window)
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'audio-out-params', PCM)
        assert feature.night.given
        fake.clear()
        window.open_path(files['Ep 2.mkv'])
        commands = [c for c in fake.calls if c[0] in ('af', 'loadfile')]
        assert commands[0] == ('af', 'remove', '@luxacris-night') and commands[1][0] == 'loadfile'
        # The same output format as before is never re-sent: the feature asks.
        load(window, fake, files['Ep 2.mkv'], open=False)
        QTest.qWait(30)
        fake.clear()
        fake.reply(window, 'audio-out-params', PCM)
        assert night_commands(fake) == [('af', 'pre', night_filter('light'))]
        # Without passthrough nothing can bitstream: the filter stays across files.
        window.set_audio_setup(passthrough=())
        fake.clear()
        window.open_path(files['Ep 1.mkv'])
        assert night_commands(fake) == []
    finally:
        window.close()


# ---------------------------------------------------------------- pages

def test_output_page_and_feature_pages(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'audio/exclusive': 'true'})
    menu = window.settings_menu
    names = lambda: [b.accessibleName() for b in menu.body.findChildren(QPushButton) if b.accessibleName()]
    rows = lambda: {b.accessibleName(): b for b in menu.body.findChildren(QPushButton)}
    feature = extras_of(window)
    try:
        load(window, fake, files['Ep 1.mkv'])
        # One Audio block: the sound's rows, then the former Audio output page's.
        menu.open_block('audio')
        assert names()[1:4] == ['Track English · TrueHD', 'Night mode Off', 'ReplayGain Off']
        assert slider_names(menu) == ['Maximum volume 100 %']      # a slider
        assert names()[-3:] == ['Keep receiver awake Off', 'Release when paused Keep', 'Restart audio output']
        # Night mode shapes the sound; Back returns to Audio, as from every moved page.
        rows()['Night mode Off'].click()
        assert menu.page == 'night'
        QTest.keyClick(menu, K.Key_Left)
        assert menu.page == 'audio'
        rows()['Keep receiver awake Off'].click()
        assert menu.page == 'receiver' and menu.TITLES['receiver'] == 'Keep receiver awake'
        rows()['Keep receiver awake off'].click()
        assert feature.setup.silence and menu.page == 'receiver'
        assert menu.focusWidget().accessibleName() == 'Keep receiver awake on'
        assert slider_names(menu) == ['Wait for the receiver Off']        # a slider
        pick(menu, 'Wait for the receiver', '1 s')
        assert feature.setup.wait_open == 1.0 and window.settings.value('audio/wait_open') in (1.0, '1.0', '1')
        assert menu.status_note.text().startswith('Now: ')
        QTest.keyClick(menu, K.Key_Left)
        assert menu.page == 'audio' and 'Keep receiver awake On · wait 1 s' in names()
        menu.options('release')
        rows()['After 5 min'].click()
        assert feature.setup.release_after == 300 and window.settings.value('audio/release_paused') in (300, '300')
        assert not any('shared now' in n for n in names())
        menu.options('night')
        rows()['Strong'].click()
        assert feature.night.chosen() == 'strong'
        prop(window, 'current-ao', 'wasapi')     # the device Keep receiver awake reopened, its decoder, its output
        prop(window, 'audio-params', SPDIF)
        prop(window, 'audio-out-params', SPDIF)
        menu.options('night')
        texts = [label.text() for label in menu.body.findChildren(type(menu.status_note))]
        assert any(t.startswith('By your receiver (bitstreaming)') for t in texts)
        rows()['Off'].click()
        assert feature.night.chosen() == 'off' and menu.page == 'night'
    finally:
        window.close()


# ---------------------------------------------------------------- the device, release on pause and the night filter, more cases

def test_media_play_twice_keeps_waiting_for_the_device(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = exclusive_window(tmp_path, monkeypatch)
    try:
        feature = released(window, fake, files['Ep 1.mkv'])
        prop(window, 'audio-params', None)
        fake.clear()
        play = window.key_action(K.Key_MediaPlay, M.NoModifier)
        play()
        play()  # Play is not a toggle: the second press keeps waiting
        assert feature.restoring and window.unpause_waiting and fake.sets() == [(LOCAL_AID, 1)]
        prop(window, 'audio-params', PCM)
        assert unpaused(fake) == [('set_property', 'pause', False)]
    finally:
        window.close()


def test_any_pause_path_cancels_a_pending_restore(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = exclusive_window(tmp_path, monkeypatch)
    try:
        feature = released(window, fake, files['Ep 1.mkv'])
        prop(window, 'audio-params', None)
        window.toggle_pause()
        assert feature.restoring
        fake.clear()
        window.request_pause()  # e.g. a feature or the media session pausing
        assert not feature.restoring and not window.unpause_waiting
        assert fake.sets() == [('pause', True)]
        prop(window, 'audio-params', PCM)
        assert not unpaused(fake)
        assert feature.release_timer.isActive()  # released again after the pause time
    finally:
        window.close()


def test_the_track_stays_selected_while_released(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = exclusive_window(tmp_path, monkeypatch)
    try:
        released(window, fake, files['Ep 1.mkv'])
        prop(window, 'aid', False)  # what mpv reports while released
        assert window.current_audio_track()['id'] == 1
        assert [t['selected'] for t in window.audio_menu_tracks()] == [True, False, False]
        window.settings_menu.main()
        assert window.settings_menu.main_rows()[0][1] == 'English · TrueHD'
        # A reload at the position keeps the track (not mpv's 'no').
        fake.clear()
        window.open_source(resume=True)
        assert loadfile(fake)[4]['aid'] == '1'
        released(window, fake, files['Ep 1.mkv'])
        prop(window, 'aid', False)
        fake.clear()
        window.cycle_audio()  # A: the next track after the selected one
        assert ('aid', 2) in fake.sets()
    finally:
        window.close()


def test_release_is_rearmed_when_a_track_brings_the_device_back_or_it_turns_exclusive(tmp_path, monkeypatch, media):
    folder, files = media
    monkeypatch.setattr(AudioExtrasFeature, 'RELEASE_UNIT_MS', 1)
    window, fake = make_window(tmp_path, monkeypatch, {'audio/release_paused': '30'})
    feature = extras_of(window)
    try:
        load(window, fake, files['Ep 1.mkv'])
        pause(window)
        assert countdown_ran(window)
        assert not feature.released  # a shared device is kept
        window.set_audio_setup(exclusive=True)  # turned exclusive during the pause
        assert feature.release_timer.isActive()
        assert until(lambda: feature.released)
        # Passthrough changed while released reopens nothing (the restore at Play opens the new list)...
        fake.clear()
        window.set_audio_setup(passthrough=('ac3',))
        assert fake.calls == [('set_property', 'audio-spdif', 'ac3')]
        assert feature.released and not feature.release_timer.isActive()
        # ...a track picked brings the device back, and it is released again after the pause time
        window.select_audio(2)
        assert ('aid', 2) in fake.sets()
        prop(window, 'aid', 2)
        assert not feature.released and feature.release_timer.isActive()
        assert until(lambda: feature.released)
    finally:
        window.close()


def test_cover_art_is_not_a_video_track(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = exclusive_window(tmp_path, monkeypatch)
    try:
        cover = [{**t, 'albumart': True, 'image': True} if t['type'] == 'video' else t for t in AUDIO]
        load(window, fake, files['Ep 1.mkv'], tracks=cover)
        pause(window)
        assert countdown_ran(window)
        assert not extras_of(window).released and (LOCAL_AID, 'no') not in fake.sets()
    finally:
        window.close()


def test_night_mode_says_why_where_mpv_refuses_its_filter(tmp_path, monkeypatch, media):
    """As in the YouTube player (one place: PlayerWindow._error): the row, its tip and the picture say why in the
    player's words, no error banner; the filter is not asked for again at the next file or a new mpv, until a pick."""
    folder, files = media
    not_taken = 'The video renderer did not take the night filter, so the sound plays as it is.'
    window, fake = make_window(tmp_path, monkeypatch, {'audio/night': 'light'})
    feature = extras_of(window)
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'current-ao', 'wasapi')
        prop(window, 'audio-out-params', PCM)
        fake.clear()
        window._error("mpv: error running command (('af', 'pre', '@luxacris-night'))")
        # whatever mpv kept of an earlier mode is taken out: the sound plays as it is
        assert night_commands(fake) == [('af', 'remove', '@luxacris-night')]
        assert feature.night_value() == 'Not used · not taken' and window.error_banner.isHidden()
        assert ('show-text', not_taken, 2000) in fake.calls
        menu = window.settings_menu
        menu.options('audio')
        row = next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'Night mode')
        assert row.toolTip() == not_taken + ' The Playback log says why.'
        fake.clear()
        load(window, fake, files['Ep 2.mkv'])
        prop(window, 'audio-out-params', PCM)
        assert night_commands(fake) == [] and not any(a.startswith('--af-pre') for a in window.mpv_arguments())
        feature.set_night('strong')        # a pick asks again
        assert night_commands(fake) == [('af', 'pre', night_filter('strong'))] and feature.night_value() == 'Strong'
    finally:
        window.close()


def test_night_filter_waits_for_this_files_pcm_output(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'audio/night': 'light', 'audio/passthrough': 'ac3'})
    feature = extras_of(window)
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'audio-out-params', PCM)
        assert feature.night.given
        fake.clear()
        window.open_path(files['Ep 2.mkv'])
        assert night_commands(fake) == [('af', 'remove', '@luxacris-night')] and feature.bitstreaming is None
        # The old file's output, still in flight: not this file's.
        prop(window, 'audio-out-params', PCM)
        assert night_commands(fake) == [('af', 'remove', '@luxacris-night')]
        assert feature.night_value() == 'Light'  # unknown is not "by your receiver"
        load(window, fake, files['Ep 2.mkv'], open=False)  # start-file
        prop(window, 'audio-out-params', SPDIF)
        assert night_commands(fake) == [('af', 'remove', '@luxacris-night')]
        prop(window, 'audio-out-params', PCM)
        assert night_commands(fake)[-1] == ('af', 'pre', night_filter('light'))
    finally:
        window.close()


def test_night_filter_leaves_before_switching_to_a_passthrough_track(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'audio/night': 'light', 'audio/passthrough': 'ac3'})
    feature = extras_of(window)
    try:
        load(window, fake, files['Ep 1.mkv'])  # track 1: TrueHD, decoded
        prop(window, 'current-ao', 'wasapi')
        prop(window, 'audio-out-params', PCM)
        assert feature.night.given
        fake.clear()
        window.select_audio(2)  # AC3: it will bitstream
        order = [c[:2] if c[0] == 'af' else c for c in fake.calls if c[0] in ('af', 'set_property')]
        assert order[:2] == [('af', 'remove'), ('set_property', 'aid', 2)]
        assert not feature.night.given and feature.bitstreaming is None
        fake.clear()
        window.select_audio(1)  # back to TrueHD (not covered): stays out until its PCM output is seen
        assert night_commands(fake) == []
        prop(window, 'audio-out-params', PCM)       # while it opens: still the output before it
        assert night_commands(fake) == []
        prop(window, 'audio-params', PCM)
        prop(window, 'audio-out-params', PCM)
        assert night_commands(fake) == [('af', 'pre', night_filter('light'))]
    finally:
        window.close()


def test_night_mode_refused_in_place_of_another_mode_leaves_no_filter(tmp_path, monkeypatch, media):
    """As in the YouTube player: mpv keeps the mode it held where it refuses another, which is taken out too; the
    same mode picked again asks again, and Off has nothing left behind."""
    folder, files = media
    refused = "mpv: error running command (('af', 'pre', '@luxacris-night'))"
    window, fake = make_window(tmp_path, monkeypatch, {'audio/night': 'strong'})
    feature = extras_of(window)
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'current-ao', 'wasapi')
        prop(window, 'audio-out-params', PCM)
        assert feature.night.given == night_filter('strong')
        feature.set_night('light')
        redraws = []
        monkeypatch.setattr(window.settings_menu, 'refresh_status', lambda: redraws.append(1))
        fake.clear()
        window._error(refused)                          # Light refused: mpv still holds Strong
        assert night_commands(fake) == [('af', 'remove', '@luxacris-night')] and ('ad-lavc-ac3drc', 0.0) in fake.sets()
        assert feature.night_value() == 'Not used · not taken' and redraws
        fake.clear()
        feature.set_night('light')
        assert night_commands(fake) == [('af', 'pre', night_filter('light'))] and feature.night_value() == 'Light'
        window._error(refused)
        fake.clear()
        feature.set_night('off')
        assert night_commands(fake) == [] and feature.night_value() == 'Off'
    finally:
        window.close()


def test_night_mode_says_why_where_mpv_disables_its_filter_on_the_sound(tmp_path, monkeypatch, media):
    """As in the YouTube player: mpv's word that the filter failed on this file's sound goes on the row until the next
    file; a pick gives the filter anew."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'audio/night': 'light'})
    feature = extras_of(window)
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'current-ao', 'wasapi')
        prop(window, 'audio-out-params', PCM)
        redraws = []
        monkeypatch.setattr(window.settings_menu, 'refresh_status', lambda: redraws.append(1))
        window._event({'event': 'log-message', 'prefix': 'af', 'level': 'error',
                       'text': 'Disabling filter luxacris-night because it has failed.\n'})
        assert feature.night_value() == 'Not used · not taken' and redraws
        fake.clear()
        feature.set_night('light')
        assert night_commands(fake) == [('af', 'pre', night_filter('light'))] and feature.night_value() == 'Light'
    finally:
        window.close()

# ---------------------------------------------------------------- one set with the YouTube player (audio_menu.SHARED)
def test_a_change_writes_only_its_own_setting(tmp_path, monkeypatch, media):
    """The YouTube player may have changed the device, Night mode or its delay meanwhile: a change of another
    choice here does not write this window's older value of them back."""
    import json
    window, fake = make_window(tmp_path, monkeypatch, {'audio/device': 'wasapi/{tv}', 'audio/night': 'light',
                                                       'audio/delays': json.dumps({'wasapi/{tv}|pcm': 0.1})})
    try:
        settings = window.settings
        settings.setValue('audio/device', 'wasapi/{phones}')            # the YouTube player's, since
        settings.setValue('audio/night', 'strong')
        settings.setValue('audio/delays', json.dumps({'wasapi/{tv}|pcm': 0.1, 'wasapi/{phones}|pcm': 0.04}))
        window.set_audio_setup(channels='stereo')
        extras_of(window).set_receiver(release_after=30)
        window.set_audio_delay(0.2)         # no file: the delay of the device the next file opens on
        assert settings.value('audio/device') == 'wasapi/{phones}' and settings.value('audio/night') == 'strong'
        assert settings.value('audio/channels') == 'stereo' and int(settings.value('audio/release_paused')) == 30
        assert json.loads(settings.value('audio/delays')) == {'wasapi/{tv}|pcm': 0.1, 'wasapi/{phones}|pcm': 0.2}
    finally:
        window.close()


def test_a_file_takes_the_youtube_players_changes_since(tmp_path, monkeypatch, media):
    """One set for both players: what the YouTube player saved meanwhile plays from the next file, without a
    message."""
    import json
    from luxacris.local_volume import VolumeFeature
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        settings = window.settings
        settings.setValue('audio/device', 'wasapi/{tv}')
        settings.setValue('audio/night', 'light')
        settings.setValue('audio/delays', json.dumps({'wasapi/{tv}|pcm': 0.1}))
        settings.setValue('audio/volume_max', 150)
        fake.clear()
        load(window, fake, files['Ep 1.mkv'])
        assert window.audio.device == 'wasapi/{tv}' and ('audio-device', 'wasapi/{tv}') in fake.sets()
        assert extras_of(window).night.chosen() == 'light'
        assert night_commands(fake) == [('af', 'pre', night_filter('light'))]
        assert window.device_audio_delay() == 0.1
        volume = next(f for f in window.features if isinstance(f, VolumeFeature))
        assert volume.told == 150 and window.volume.maximum() == 150    # sent, or mpv started with it
        assert not fake.named('show-text')
    finally:
        window.close()


def test_a_pick_is_stored_and_played_whatever_the_youtube_player_stored_meanwhile(tmp_path, monkeypatch, media):
    """The store is the one owner of each choice: a pick here always writes it, also where this window plays it
    already, and mpv is told it where this window plays another."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'audio/device': 'wasapi/{tv}', 'audio/night': 'light'})
    feature = extras_of(window)
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'current-ao', 'wasapi')
        prop(window, 'audio-out-params', PCM)
        settings = window.settings
        settings.setValue('audio/device', 'wasapi/{phones}')            # the YouTube player's, since
        settings.setValue('audio/night', 'strong')
        fake.clear()
        window.set_audio_setup(device='wasapi/{tv}')                    # what this window plays, picked again
        feature.set_night('light')
        assert (settings.value('audio/device'), settings.value('audio/night')) == ('wasapi/{tv}', 'light')
        assert ('audio-device', 'wasapi/{tv}') not in fake.sets() and night_commands(fake) == []
        settings.setValue('audio/device', 'wasapi/{phones}')
        settings.setValue('audio/night', 'strong')
        window.set_audio_setup(device='wasapi/{phones}')                # the store's, not played here yet
        feature.set_night('strong')
        assert ('audio-device', 'wasapi/{phones}') in fake.sets()
        assert night_commands(fake) == [('af', 'pre', night_filter('strong'))]
    finally:
        window.close()


def test_opening_a_file_stores_none_of_the_shared_choices(tmp_path, monkeypatch, media):
    """A choice another version stored (a mode, a device this one does not offer) plays as the default and stays
    stored: a file opening writes none of them back."""
    folder, files = media
    stored = {'audio/night': 'extreme', 'audio/device': 'pulse/x', 'audio/volume_max': '175',
              'audio/delays': '{"auto|pcm": 0.07}'}
    window, fake = make_window(tmp_path, monkeypatch, stored)
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'current-ao', 'wasapi')
        prop(window, 'audio-out-params', PCM)
        assert (extras_of(window).night_value(), window.audio.device) == ('Off', 'auto')
        assert {key: window.settings.value(key) for key in stored} == stored
    finally:
        window.close()


def test_a_file_opens_with_the_delay_the_youtube_player_stored_meanwhile(tmp_path, monkeypatch, media):
    """The delay is read where it is sent: the next file opens with the YouTube player's change since, as the menu
    shows it."""
    import json
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.set_audio_delay(0.02)
        load(window, fake, files['Ep 1.mkv'])
        stored = json.loads(window.settings.value('audio/delays'))
        window.settings.setValue('audio/delays', json.dumps({key: 0.05 for key in stored}))     # the YouTube player's
        fake.clear()
        load(window, fake, files['Ep 2.mkv'])
        assert loadfile(fake)[4]['audio-delay'] == '0.05' and window.device_audio_delay() == 0.05
    finally:
        window.close()


def test_a_device_picked_after_one_that_did_not_open_gets_the_track_back(tmp_path, monkeypatch, media):
    """As in the YouTube player (local_audio.reopen): mpv dropped the track where its output did not open, and a reload
    of no output does nothing: a pick of another device selects the track again; one that plays is reloaded."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    reopened = lambda: [c for c in fake.calls if c[0] == 'ao-reload' or c[:2] == ('set_property', 'aid')]  # noqa: E731
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'aid', False)                      # its output did not open
        fake.clear()
        window.set_audio_setup(device='wasapi/{phones}')
        assert reopened() == [('set_property', 'aid', 1)]
        prop(window, 'aid', False)                      # nor there
        fake.clear()
        window.set_audio_setup(device='wasapi/{phones}')        # the same device again (switched on meanwhile)
        assert reopened() == [('set_property', 'aid', 1)]
        prop(window, 'aid', 1)                          # it plays there
        fake.clear()
        window.set_audio_setup(device='wasapi/{phones}')
        assert reopened() == [], 'a device that plays is not reopened by its own pick'
        window.set_audio_setup(device='auto')
        assert reopened() == [('ao-reload',)]
        load(window, fake, files['Ep 2.mkv'], aid=False)        # its first report already no track
        fake.clear()
        window.set_audio_setup(device='wasapi/{phones}')
        assert reopened() == [('set_property', 'aid', 'auto')], "mpv's own choice"
    finally:
        window.close()


def test_the_delay_belongs_to_the_output_it_adjusts(tmp_path, monkeypatch, media):
    """The rule of both players: with no file the delay shown and changed is that of the device the next file opens
    on, one the YouTube player chose meanwhile too, and that file starts with it; while a file plays it is that of the
    device mpv plays on, and a delay change applies nothing else (a device chosen in the YouTube player meanwhile waits
    for a device pick here or the next file). The rows read the device chosen."""
    import json
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'audio/delays': json.dumps({'auto|pcm': 0.04})})
    try:
        prop(window, 'audio-device-list', [{'name': 'auto', 'description': 'Autoselect device'},
                                           {'name': 'wasapi/{tv}', 'description': 'HDMI TV (HDMI Audio)'}])
        settings = window.settings
        settings.setValue('audio/device', 'wasapi/{tv}')                # the YouTube player's pick
        assert window.settings_menu.device_value() == 'HDMI TV'
        window.settings_menu.options('delay')
        assert [label.text() for label in window.settings_menu.body.findChildren(QLabel)
                if ' · PCM · ' in label.text()] == ['HDMI TV · PCM · 0 ms · Ctrl+− / Ctrl+=']
        assert window.home_visible()
        window.key_action(K.Key_Equal, M.ControlModifier)()      # the keys the page names act on the home page
        assert json.loads(settings.value('audio/delays')) == {'auto|pcm': 0.04, 'wasapi/{tv}|pcm': 0.01}
        settings.setValue('audio/device', 'wasapi/{gone}')              # one not connected now
        assert ('wasapi/{gone}', 'Saved device (unavailable)') in window.audio_devices()
        settings.setValue('audio/device', 'wasapi/{tv}')
        load(window, fake, files['Ep 1.mkv'])
        assert loadfile(fake)[4]['audio-delay'] == '0.01' and window.audio.device == 'wasapi/{tv}'
        settings.setValue('audio/device', 'auto')                       # the YouTube player's, while this plays
        fake.clear()
        window.set_audio_delay(0.05, osd=False)
        assert fake.sets() == [('audio-delay', 0.05)] and window.audio.device == 'wasapi/{tv}'
        assert json.loads(settings.value('audio/delays')) == {'auto|pcm': 0.04, 'wasapi/{tv}|pcm': 0.05}
        assert window.device_audio_delay() == 0.05 and window.settings_menu.device_value() == 'Default'
        window.settings_menu.options('delay')           # no output reported yet: the section names the device
        assert [label.text() for label in window.settings_menu.body.findChildren(QLabel)
                if ' · PCM · ' in label.text()] == ['HDMI TV · PCM · +50 ms']
    finally:
        window.close()


def test_an_entry_mpv_opens_itself_plays_the_sound_stored_meanwhile(tmp_path, monkeypatch, media):
    """A page's playlist: mpv opens its next entry itself, with no load options of the player's. Night mode and the
    delay as stored, the YouTube player's change since, apply at that entry's start and load as at a file the player
    opens."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'audio/night': 'light'})
    try:
        load(window, fake, files['Ep 1.mkv'])
        prop(window, 'current-ao', 'wasapi')
        prop(window, 'audio-out-params', PCM)
        window.set_audio_delay(0.1, osd=False)
        assert extras_of(window).night.given
        window.settings.setValue('audio/night', 'off')                  # the YouTube player's, meanwhile
        window.settings.remove('audio/delays')
        fake.clear()
        load(window, fake, files['Ep 2.mkv'], open=False)               # mpv's own next entry
        assert night_commands(fake) == [('af', 'remove', '@luxacris-night')] and not extras_of(window).night.given
        assert [s for s in fake.sets() if s[0] == 'audio-delay'] == [('audio-delay', 0.0)]
    finally:
        window.close()


def test_a_saved_device_unplugged_says_so_on_the_output_device_row(tmp_path, monkeypatch, media):
    window, fake = make_window(tmp_path, monkeypatch, {'audio/device': 'wasapi/{gone}'})
    try:
        prop(window, 'audio-device-list', [{'name': 'auto', 'description': 'Autoselect device'}])
        assert window.settings_menu.device_value() == 'Saved device (unavailable)'
    finally:
        window.close()
