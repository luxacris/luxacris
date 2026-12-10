# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Audio rows read the output open now (LocalPlayerWindow.audio_output_state): with no output none of them
says bitstreaming or names the last output as this one, while the output opens (a switch, a released track
coming back) they read it as opening, and they settle on the output that opens. A fake mpv, in the order mpv
reports; each phase asserts every row and everything mpv was sent."""
from dataclasses import replace

import pytest
from PySide6.QtWidgets import QLabel, QPushButton

from luxacris.audio_menu import chosen_delays
from luxacris.local_audio import night_filter
from luxacris.local_replaygain import ReplayGainFeature
from test_local_display_options import (bitstream_on_receiver, delay_sections, expired_audio_switch, feature,  # noqa: F401
                                        prop, window)
from test_local_player import load, make_window, media, qapp  # noqa: F401

GAIN = 'Track · no tags in this file'
FREE, LOCKED = (True, 'Volume'), (False, 'Volume is controlled by your TV or receiver')
REFUSED = [('show-text', 'Volume is controlled by your TV or receiver', 2000)]     # a volume key, locked
NIGHT_NOTE = ("By your receiver (bitstreaming): the player sends the sound untouched, so use the receiver's own "
              'night mode (dynamic range compression).')
GAIN_NOTE = 'The sound is bitstreamed to your receiver now, so the player cannot change its level.'
NIGHT_IN = ('af', 'pre', night_filter('light'))
AC3_OUT = {'format': 'spdif-ac3'}
PCM51 = {'format': 'floatp', 'channel-count': 6, 'channels': '5.1'}
PCM71 = {'format': 'floatp', 'channel-count': 8, 'channels': '7.1'}
ENCODED = {'format': 'spdif-ac3', 'channel-count': 6, 'channels': '5.1'}
NO_OUTPUT = ('No output', 'No audio output (see the Playback log)')
RELEASED = ('Released', 'Audio device released (paused)')
OTHER = 'wasapi/{other}'
OTHER_LIST = [{'name': OTHER, 'description': 'Other HDMI'}]
# the two outputs a track plays on: the AC3 track (2) bitstreamed to the receiver, the TrueHD track (1) decoded to
# 7.1 and encoded to Dolby Digital
PATH = {'passthrough': 'AC3 passthrough', 'encode': 'Dolby Digital encoding'}
TRACK = {'passthrough': ('Japanese', 'AC3', 2), 'encode': ('English', 'TrueHD Atmos', 1)}
DECODED = {'passthrough': AC3_OUT, 'encode': PCM71}
PLAYING = {
    'passthrough': {'status': ('Bitstream', 'Bitstream · AC3 → default device · TV or receiver decodes'),
                    'night': 'By your receiver (bitstreaming)', 'gain': 'Not used · bitstreaming',
                    'layout': 'TV or receiver decodes', 'encode': '', 'volume': LOCKED,
                    'delay': ['This output · AC3 passthrough · +120 ms'], 'notes': [NIGHT_NOTE, GAIN_NOTE],
                    'line': 'Japanese · Bitstream · AC3 → default device · TV or receiver decodes'},
    'encode': {'status': ('Dolby Digital', 'Encoding TrueHD Atmos 7.1 → Dolby Digital 5.1 · 640 kb/s (downmix)'),
               'night': 'Light', 'gain': GAIN, 'layout': 'Dolby Digital 5.1', 'encode': 'Active · 7.1 → 5.1',
               'volume': LOCKED, 'delay': ['This output · Dolby Digital encoding · +120 ms'], 'notes': [],
               'line': 'English · Encoding TrueHD Atmos 7.1 → Dolby Digital 5.1 · 640 kb/s (downmix) · default '
                       'device'}}


def no_output(path, lang, status=NO_OUTPUT):
    """No output open (lost, released, a reopen mpv could not make): the settings' own values, the volume free,
    the last output's delay."""
    return {'status': status, 'night': 'Light', 'gain': GAIN, 'layout': 'Windows', 'encode': '', 'volume': FREE,
            'delay': [f'Last output · {path} · +120 ms'], 'notes': [], 'line': f'{lang} · {status[1]}'}


def opening(path, lang, codec, volume):
    """The output opening: 'Starting…', the layout not known yet, the last output's delay; the volume the
    receiver's where the track can bitstream (passthrough or Dolby Digital encoding), free otherwise."""
    long = f'Starting {codec} output…'
    return {'status': ('Starting…', long), 'night': 'Light', 'gain': GAIN, 'layout': 'Windows · …', 'encode': '',
            'volume': volume, 'delay': [f'Last output · {path} · +120 ms'], 'notes': [], 'line': f'{lang} · {long}'}


def pcm(lang, layout, long):
    return {'status': (f'PCM {layout}', long), 'night': 'Light', 'gain': GAIN, 'layout': f'Windows · {layout}',
            'encode': '', 'volume': FREE, 'delay': ['This output · PCM · 0 ms'], 'notes': [],
            'line': f'{lang} · {long} → default device'}


def receiver_notes(window):
    """The notes Night mode's and ReplayGain's pages add while the receiver decodes."""
    menu, texts = window.settings_menu, []
    for page in ('night', 'replaygain'):
        menu.options(page)
        texts += [label.text() for label in menu.body.findChildren(QLabel)
                  if label.text().startswith(('By your receiver', 'The sound is bitstreamed'))]
    return texts


def rows(window):
    extras, volume = window.audio_extras, feature(window, ReplayGainFeature)
    return {'status': window.audio_status(), 'night': extras.night_value(), 'gain': volume.replaygain_value(),
            'layout': window.settings_menu.channels_value(), 'encode': window.encode_status(),
            'volume': (window.volume.isEnabled(), window.volume.toolTip()), 'delay': delay_sections(window),
            'notes': receiver_notes(window), 'line': window.audio_line()}


def phase(window):
    """(the rows, everything mpv was sent since the last phase); reading the rows sends nothing."""
    calls = list(window.fake.calls)
    window.fake.clear()
    now = rows(window)
    assert window.fake.calls == []
    return now, calls


def playing(window, kind):
    """The track plays with Night mode Light and ReplayGain Track, its output's delay +120 ms; mpv's pending
    replies answered."""
    lang, codec, aid = TRACK[kind]
    if kind == 'passthrough':
        bitstream_on_receiver(window)
    else:
        window.audio = replace(window.audio, encode_ac3=True)
        load(window, window.fake, window.files['Ep 1.mkv'], aid=aid)
        for name, data in (('display-fps', 120.0), ('current-ao', 'wasapi'), ('audio-params', PCM71),
                           ('audio-out-params', ENCODED), ('video-sync', 'display-resample')):
            prop(window, name, data)
    window.fake.reply(window, 'audio-params', DECODED[kind])
    window.fake.reply(window, 'audio-out-params', AC3_OUT if kind == 'passthrough' else ENCODED)
    window.set_audio_delay(0.12)
    window.audio_extras.set_night('light')
    window.audio_extras.set_receiver(release_after=30)
    feature(window, ReplayGainFeature).set_replaygain('track')
    prop(window, 'replaygain', 'track')
    prop(window, 'pause', False)
    window.fake.clear()
    assert phase(window) == (PLAYING[kind], [])
    assert window.audio_extras.night.given == ('' if kind == 'passthrough' else night_filter('light'))


def release(window, kind, rows=None):
    """Release when paused, in mpv's order: the track, the decoder, the output and the device go."""
    lang, codec, aid = TRACK[kind]
    prop(window, 'pause', True)
    window.fake.clear()
    window.audio_extras._release()
    for name, data in (('aid', False), ('audio-params', None), ('audio-out-params', None), ('current-ao', None)):
        prop(window, name, data)
    assert phase(window) == (rows or no_output(PATH[kind], lang, RELEASED),
                             [('set_property', 'file-local-options/aid', 'no')])


def play_released(window, kind, rows=None):
    """Play: the released track is asked back; the rows read it as opening from Play, before mpv answers. Both
    tracks can bitstream (an AC3 passthrough, the TrueHD encoded), so the volume is the receiver's meanwhile."""
    lang, codec, aid = TRACK[kind]
    assert window.audio_extras.before_unpause()
    assert phase(window) == (rows or opening(PATH[kind], lang, codec, LOCKED),
                             [('set_property', 'file-local-options/aid', aid)])
    prop(window, 'aid', aid)


@pytest.mark.parametrize('kind', ['passthrough', 'encode'])
def test_an_output_lost_while_playing_reads_no_output(window, kind):
    """The device goes while playing (an output that fails at an ao-reload): mpv reports no output and no device;
    no row keeps the last output's bitstream, encoding or layout."""
    playing(window, kind)
    prop(window, 'audio-out-params', None)
    prop(window, 'current-ao', None)
    window.fake.reply(window, 'audio-out-params', None)
    assert phase(window) == (no_output(PATH[kind], TRACK[kind][0]), [])
    window.audio_extras.set_night('strong')      # its message names no receiver either
    # the filter's own state is the last output's: kept out of a bitstream, replaced in place on PCM
    stronger = [] if kind == 'passthrough' else [('af', 'pre', night_filter('strong'))]
    assert window.fake.calls == [('set_property', 'ad-lavc-ac3drc', 2.0),
                                 ('set_property', 'audio-normalize-downmix', True), *stronger,
                                 ('show-text', 'Night mode: Strong', 2000)]


@pytest.mark.parametrize('kind', ['passthrough', 'encode'])
def test_a_device_reported_gone_before_its_output_reads_no_output(window, kind):
    """mpv reports no device before it clears the output's format: the rows read no output at once, the volume
    free, none of them the old bitstream or layout."""
    playing(window, kind)
    prop(window, 'current-ao', None)
    assert window.audio_state['audio-out-params'] == (AC3_OUT if kind == 'passthrough' else ENCODED)
    assert phase(window) == (no_output(PATH[kind], TRACK[kind][0]), [])
    window.change_volume(-20)
    assert window.fake.calls == [('set_property', 'volume', 80), ('show-text', 'Volume 80 %', 1000)]


@pytest.mark.parametrize('kind', ['passthrough', 'encode'])
def test_a_reopen_mpv_cannot_make_reads_opening_then_no_output(window, kind):
    """Release when paused, then Play with the device gone: the decoder reports, the device does not. The rows
    read the output as opening until the restore's deadline, then no output (the menu closed: the deadline
    refreshes the volume too); a device that opens later is read as it is."""
    playing(window, kind)
    lang, codec, aid = TRACK[kind]
    release(window, kind)
    play_released(window, kind)
    prop(window, 'audio-params', DECODED[kind])
    assert phase(window) == (opening(PATH[kind], lang, codec, LOCKED),
                             [('get_property', 'audio-out-params'), ('set_property', 'pause', False)])
    prop(window, 'pause', False)
    window.fake.reply(window, 'audio-out-params', None)
    assert phase(window) == (opening(PATH[kind], lang, codec, LOCKED), [])
    deadline = window.audio_extras.clock_deadline
    assert deadline.isActive() and not window.settings_menu.isVisible()
    deadline.stop()
    deadline.timeout.emit()
    assert phase(window) == (no_output(PATH[kind], lang), [])
    # another device opens later: the AC3 track as PCM (that device takes no bitstream), the encoder's output again
    decoded, out = {'passthrough': (PCM51, PCM51), 'encode': (PCM71, ENCODED)}[kind]
    prop(window, 'current-ao', 'wasapi')
    prop(window, 'audio-params', decoded)
    window.fake.reply(window, 'audio-out-params', out)
    prop(window, 'audio-out-params', out)
    asked = [('get_property', 'audio-out-params'), ('get_property', 'audio-out-params')]
    if kind == 'encode':        # its path as before; night mode asks whether the encoder's AC3 carries PCM
        assert phase(window) == (PLAYING['encode'], [*asked, ('get_property', 'audio-params')])
        window.fake.reply(window, 'audio-params', decoded)
        assert window.fake.calls == [] and window.audio_extras.night.given == night_filter('light')
    else:
        assert phase(window) == (pcm(lang, '5.1', 'Passthrough not accepted by device · decoding to PCM 5.1'),
                                 [*asked, ('set_property', 'audio-delay', 0.0), NIGHT_IN])


@pytest.mark.parametrize('output', ['pcm', 'bitstream'])
def test_a_restore_reads_opening_until_its_output_reports(window, output):
    """Release when paused, then Play: the rows read the output as opening from Play until the restored
    output reports, then settle on it, PCM (the device no longer takes the bitstream) or the bitstream again."""
    playing(window, 'passthrough')
    release(window, 'passthrough')
    play_released(window, 'passthrough')
    assert phase(window) == (opening('AC3 passthrough', 'Japanese', 'AC3', LOCKED), [])
    prop(window, 'current-ao', 'wasapi')
    decoded = AC3_OUT if output == 'bitstream' else PCM51
    prop(window, 'audio-params', decoded)
    assert phase(window) == (opening('AC3 passthrough', 'Japanese', 'AC3', LOCKED),
                             [('get_property', 'audio-out-params'), ('get_property', 'audio-out-params'),
                              ('set_property', 'pause', False)])
    prop(window, 'pause', False)
    window.fake.reply(window, 'audio-out-params', decoded)
    prop(window, 'audio-out-params', decoded)
    if output == 'bitstream':
        assert phase(window) == (PLAYING['passthrough'], [])
    else:
        assert phase(window) == (pcm('Japanese', '5.1', 'Passthrough not accepted by device · decoding to PCM 5.1'),
                                 [('set_property', 'audio-delay', 0.0), NIGHT_IN])
    assert not window.audio_extras.restoring_output()


@pytest.mark.parametrize('change', ['layout', 'device'])
def test_a_restore_after_a_setting_changed_while_released_reads_opening(window, change):
    """A device or layout chosen while released reopens nothing then (no switch, no ao-reload: the device opens
    with it at Play); the restore reads as opening from Play, with no 'no sound' while the device reports before
    the decoder, until the output reports."""
    playing(window, 'passthrough')
    release(window, 'passthrough')
    released = no_output('AC3 passthrough', 'Japanese', RELEASED)
    if change == 'layout':
        window.set_audio_setup(channels='5.1')
        layout, device, delay = '5.1', 'default device', 'Last output · AC3 passthrough · +120 ms'
        sent = [('set_property', 'audio-channels', '5.1,stereo')]
    else:
        prop(window, 'audio-device-list', OTHER_LIST)
        window.set_audio_setup(device=OTHER)
        layout, device, delay = 'Windows', 'Other HDMI', 'Other HDMI · AC3 passthrough · 0 ms'
        sent = [('set_property', 'audio-delay', 0.0), ('set_property', 'audio-device', OTHER)]
    assert phase(window) == ({**released, 'layout': layout, 'delay': [delay]}, sent)
    assert not window.audio_output_opening() and not window.audio_extras.kept_said_off
    opens = {**opening('AC3 passthrough', 'Japanese', 'AC3', LOCKED), 'delay': [delay]}
    if change == 'layout':
        opens['layout'] = '5.1'
    play_released(window, 'passthrough', opens)
    prop(window, 'current-ao', 'wasapi')
    assert phase(window) == (opens, [('get_property', 'audio-out-params')])
    prop(window, 'audio-params', AC3_OUT)
    assert phase(window) == (opens, [('get_property', 'audio-out-params'), ('set_property', 'pause', False)])
    window.fake.reply(window, 'audio-out-params', AC3_OUT)
    prop(window, 'audio-out-params', AC3_OUT)
    long = f'Bitstream · AC3 → {device} · TV or receiver decodes'
    shown = {**PLAYING['passthrough'], 'status': ('Bitstream', long), 'line': f'Japanese · {long}'}
    if change == 'device':      # the device's own delay for the path, sent when it was chosen
        shown['delay'] = ['This output · AC3 passthrough · 0 ms']
    assert phase(window) == (shown, [])
    assert not window.audio_extras.restoring_output()


@pytest.mark.parametrize('device', ['other', 'same'])
def test_a_restore_that_may_bitstream_takes_the_night_filter_out_first(window, device):
    """The AC3 track played as PCM (the device refused the passthrough), then released. At Play it may bitstream
    (another device chosen meanwhile, or the same one taking it now): Night mode's filter leaves before the track
    is asked back, as at a switch, and comes back only on PCM."""
    refused(window)
    release(window, 'passthrough', RELEASED_PCM)
    extras = window.audio_extras
    if device == 'other':
        window.set_audio_setup(device=OTHER)
        delay = ['Other HDMI · PCM · 0 ms']
        assert phase(window) == ({**RELEASED_PCM, 'delay': delay},
                                 [('set_property', 'audio-delay', 0.0), ('set_property', 'audio-device', OTHER)])
        opens = {**opening('PCM', 'Japanese', 'AC3', LOCKED), 'delay': delay}
    else:
        opens = {**opening('PCM', 'Japanese', 'AC3', LOCKED), 'delay': ['Last output · PCM · 0 ms']}
    assert extras.before_unpause()
    assert phase(window) == (opens, [('af', 'remove', '@luxacris-night'), ('set_property', 'file-local-options/aid', 2)])
    assert extras.night.given == ''
    out = AC3_OUT if device == 'other' else PCM51
    for name, data in (('aid', 2), ('current-ao', 'wasapi'), ('audio-params', out), ('pause', False),
                       ('audio-out-params', out)):
        prop(window, name, data)
    now, calls = phase(window)
    asked = [('get_property', 'audio-out-params'), ('get_property', 'audio-out-params'), ('set_property', 'pause', False)]
    if device == 'other':
        long = 'Bitstream · AC3 → Other HDMI · TV or receiver decodes'
        assert (now, calls) == ({**PLAYING['passthrough'], 'status': ('Bitstream', long), 'line': f'Japanese · {long}',
                                 'delay': ['This output · AC3 passthrough · 0 ms']}, asked)
        assert extras.night.given == ''
    else:
        assert (now, calls) == (pcm('Japanese', '5.1', REFUSED_LONG), [*asked, NIGHT_IN])


DECODED_AC3 = 'Decoding AC3 5.1 → PCM 5.1'


REFUSED_LONG = 'Passthrough not accepted by device · decoding to PCM 5.1'
RELEASED_PCM = {**no_output('PCM', 'Japanese', RELEASED), 'delay': ['Last output · PCM · 0 ms']}


def refused(window):
    """The AC3 track plays as PCM (the device refused the passthrough), with Night mode's filter; Other HDMI is in
    the device list."""
    playing(window, 'passthrough')
    prop(window, 'audio-device-list', OTHER_LIST)
    prop(window, 'audio-params', PCM51)
    prop(window, 'audio-out-params', PCM51)
    assert phase(window) == (pcm('Japanese', '5.1', REFUSED_LONG), [('set_property', 'audio-delay', 0.0), NIGHT_IN])


def decoded_ac3(window):
    """Exclusive mode on, the AC3 track bitstreamed, then AC3 passthrough turned off: it is reselected and plays
    as PCM with Night mode's filter."""
    window.audio = replace(window.audio, exclusive=True)
    playing(window, 'passthrough')
    window.set_passthrough('ac3', False)
    prop(window, 'audio-params', PCM51)
    window.fake.reply(window, 'audio-out-params', PCM51)
    prop(window, 'audio-out-params', PCM51)
    assert phase(window) == (pcm('Japanese', '5.1', DECODED_AC3),
                             [('set_property', 'audio-spdif', ''), ('set_property', 'aid', 'no'),
                              ('set_property', 'aid', 2), ('get_property', 'audio-out-params'),
                              ('set_property', 'audio-delay', 0.0), NIGHT_IN])


@pytest.mark.parametrize('turn', ['off', 'on'])
def test_passthrough_changed_while_released_reopens_nothing_until_play(window, turn):
    """AC3 passthrough turned off (the track bitstreamed before the release) or on (decoded before it) while the
    device is released: only the new list is sent, the device stays released (Night mode's filter leaves at once
    where the track may bitstream now), and the restore at Play opens the new output: PCM with the filter back
    once it reports, or the bitstream with the filter out."""
    if turn == 'off':
        window.audio = replace(window.audio, exclusive=True)
        playing(window, 'passthrough')
        path, spdif, sent = 'AC3 passthrough', '', []
        released = no_output(path, 'Japanese', RELEASED)
    else:
        decoded_ac3(window)
        path, spdif, sent = 'PCM', 'ac3', [('af', 'remove', '@luxacris-night')]
        released = {**no_output(path, 'Japanese', RELEASED), 'delay': ['Last output · PCM · 0 ms']}
    release(window, 'passthrough', released)
    extras = window.audio_extras
    window.set_passthrough('ac3', turn == 'on')
    assert phase(window) == (released, [('set_property', 'audio-spdif', spdif), *sent])
    assert extras.released and not window.audio_output_opening() and not window._audio_switching()
    opens = {**opening(path, 'Japanese', 'AC3', FREE if turn == 'off' else LOCKED), 'delay': released['delay']}
    play_released(window, 'passthrough', opens)
    out = PCM51 if turn == 'off' else AC3_OUT
    prop(window, 'current-ao', 'wasapi')
    prop(window, 'audio-params', out)
    assert phase(window) == (opens, [('get_property', 'audio-out-params'), ('get_property', 'audio-out-params'),
                                     ('set_property', 'pause', False)])
    prop(window, 'pause', False)
    window.fake.reply(window, 'audio-out-params', out)
    prop(window, 'audio-out-params', out)
    if turn == 'off':
        assert phase(window) == (pcm('Japanese', '5.1', DECODED_AC3), [('set_property', 'audio-delay', 0.0), NIGHT_IN])
    else:
        assert phase(window) == (PLAYING['passthrough'], [('set_property', 'audio-delay', 0.12)])
        assert extras.night.given == ''
    assert not extras.released and not window.audio_output_opening()


@pytest.mark.parametrize('release_after', ['keep', 'counting'])
def test_passthrough_changed_while_paused_with_the_device_kept_reselects_the_track(window, release_after):
    """Release when paused set to Keep, or its countdown still running: AC3 passthrough turned off while paused
    reselects the track at once, as while playing (nothing else would apply the new list); the rows read it as
    opening, the volume free (it cannot bitstream any more)."""
    window.audio = replace(window.audio, exclusive=True)
    playing(window, 'passthrough')
    if release_after == 'keep':
        window.audio_extras.set_receiver(release_after=0)
    prop(window, 'pause', True)
    assert window.audio_extras.release_timer.isActive() == (release_after == 'counting')
    window.fake.clear()
    window.set_passthrough('ac3', False)
    assert phase(window) == (opening('AC3 passthrough', 'Japanese', 'AC3', FREE),
                             [('set_property', 'audio-spdif', ''), ('set_property', 'aid', 'no'),
                              ('set_property', 'aid', 2)])
    assert not window.audio_extras.released and window._audio_switching()


def test_restart_audio_output_while_released_waits_for_play(window):
    """Restart audio output while the device is released: the setup is pushed again, nothing reopens (the
    restore at Play opens a new device and decoder: the device stays free for the app it was released for), and
    the message says so; Play opens the output."""
    playing(window, 'passthrough')
    release(window, 'passthrough')
    window.apply_audio()
    assert phase(window) == (no_output('AC3 passthrough', 'Japanese', RELEASED),
                             [('set_property', 'audio-device', 'auto'), ('set_property', 'audio-spdif', 'ac3'),
                              ('set_property', 'audio-exclusive', True),
                              ('set_property', 'audio-channels', 'auto-safe'), ('set_property', 'audio-delay', 0.12),
                              ('show-text', 'Audio output restarts at Play', 2000)])
    assert window.audio_extras.released and not window.audio_output_opening()
    play_released(window, 'passthrough')
    prop(window, 'current-ao', 'wasapi')
    prop(window, 'audio-params', AC3_OUT)
    prop(window, 'pause', False)
    window.fake.reply(window, 'audio-out-params', AC3_OUT)
    prop(window, 'audio-out-params', AC3_OUT)
    assert phase(window) == (PLAYING['passthrough'], [('get_property', 'audio-out-params'),
                                                      ('get_property', 'audio-out-params'),
                                                      ('set_property', 'pause', False)])


def test_restart_audio_output_during_a_restore_restarts_at_once(window):
    """Play on a released track, then Restart audio output before its output reports: the device is no longer
    released, so the output restarts now and the message says so."""
    playing(window, 'passthrough')
    release(window, 'passthrough')
    play_released(window, 'passthrough')
    window.apply_audio()
    assert phase(window) == (opening('AC3 passthrough', 'Japanese', 'AC3', LOCKED), REOPEN['restart'][0])
    assert not window.audio_extras.released and window._audio_switching()


def test_encoding_turned_on_while_a_restored_track_opens_reads_opening(window):
    """Release when paused, Play, then Encode to Dolby Digital turned on before the restored output reports: no
    switch starts, and the restore still reads as opening until its output reports or its deadline."""
    playing(window, 'passthrough')
    release(window, 'passthrough')
    play_released(window, 'passthrough')
    extras = window.audio_extras
    window.set_audio_setup(encode_ac3=True)
    assert phase(window) == (opening('AC3 passthrough', 'Japanese', 'AC3', LOCKED),
                             [('af', 'add', '@luxacris-ac3:lavcac3enc=bitrate=640:minch=3')])
    assert not window._audio_switching() and extras.restoring_output()
    deadline = extras.clock_deadline
    deadline.stop()
    deadline.timeout.emit()
    assert not window.audio_output_opening() and phase(window)[0] == no_output('AC3 passthrough', 'Japanese')


# the ways a playing AC3 bitstream's output reopens, what each sends, and the layout read while it opens
REOPEN = {'restart': ([('set_property', 'audio-device', 'auto'), ('set_property', 'audio-spdif', 'ac3'),
                       ('set_property', 'audio-exclusive', True), ('set_property', 'audio-channels', 'auto-safe'),
                       ('set_property', 'audio-delay', 0.12), ('ao-reload',), ('set_property', 'aid', 'no'),
                       ('set_property', 'aid', 2), ('show-text', 'Restarting audio output', 2000)], 'Windows · …'),
          'keep-awake': ([('set_property', 'audio-stream-silence', True), ('ao-reload',)], 'Windows · …'),
          'layout': ([('set_property', 'audio-channels', '5.1,stereo'), ('ao-reload',)], '5.1')}


@pytest.mark.parametrize('how', ['restart', 'keep-awake', 'layout', 'track'])
def test_the_volume_stays_the_receivers_while_a_bitstream_reopens(window, how):
    """Restart audio output, Keep receiver awake, another Speaker layout or another AC3 track while an AC3
    bitstream plays: the rows read it as opening at once, and a volume key is refused until the output reports."""
    playing(window, 'passthrough')
    lang = 'English' if how == 'track' else 'Japanese'
    if how == 'restart':
        window.apply_audio()
    elif how == 'keep-awake':
        window.audio_extras.set_receiver(silence=True)
    elif how == 'layout':
        window.set_audio_setup(channels='5.1')
    else:
        window.select_audio(3)
    sent, layout = REOPEN.get(how, ([('set_property', 'aid', 3),
                                     ('show-text', 'Audio: English · Director commentary · AC3 2.0', 2000)],
                                    'Windows · …'))
    opens = {**opening('AC3 passthrough', lang, 'AC3', LOCKED), 'layout': layout}
    assert phase(window) == (opens, sent)
    window.change_volume(-20)
    assert phase(window) == (opens, REFUSED) and window.volume.value() == 100
    prop(window, 'audio-params', AC3_OUT)
    window.fake.reply(window, 'audio-out-params', AC3_OUT)
    long = 'Bitstream · AC3 → default device · TV or receiver decodes'
    assert phase(window) == ({**PLAYING['passthrough'], 'line': f'{lang} · {long}'},
                             [('get_property', 'audio-out-params')])


def test_a_switch_after_no_sound_reads_opening_not_the_last_device(window):
    """The commentary picked after its end has no sound at the deadline; the TrueHD track picked then (decoded:
    passthrough covers AC3 only) reads as opening, not as the device kept open from before, until its decoder
    and output report."""
    playing(window, 'passthrough')
    window.select_audio(3)
    expired_audio_switch(window)
    assert phase(window) == ({'status': ('No sound', 'This track has no sound at this point'),
                              'night': 'Not used · no sound', 'gain': GAIN, 'layout': 'Not used · no sound',
                              'encode': '', 'volume': FREE, 'delay': ['Last output · AC3 passthrough · +120 ms'],
                              'notes': [], 'line': 'English · This track has no sound at this point'},
                             [('set_property', 'aid', 3),
                              ('show-text', 'Audio: English · Director commentary · AC3 2.0', 2000),
                              ('get_property', 'audio-out-params')])
    window.select_audio(1)
    assert phase(window) == (opening('AC3 passthrough', 'English', 'TrueHD Atmos', FREE),
                             [('set_property', 'aid', 1),
                              ('show-text', 'Audio: English · TrueHD Atmos 7.1 · Default', 2000)])
    prop(window, 'audio-params', PCM71)
    window.fake.reply(window, 'audio-out-params', PCM71)
    prop(window, 'audio-out-params', PCM71)
    assert phase(window) == (pcm('English', '7.1', 'Decoding TrueHD Atmos 7.1 → PCM 7.1'),
                             [('get_property', 'audio-out-params'), ('set_property', 'audio-delay', 0.0), NIGHT_IN])


@pytest.mark.parametrize('kept', ['old', 'none'])
def test_a_decoder_report_reads_opening_until_its_output_reports_or_the_deadline(window, kept):
    """The decoder reports with the device open while mpv keeps the output before the switch, or reports none:
    the rows read opening until the output reports, at most until the switch's deadline. From there they read
    what mpv has, asked again: the format it kept, or none (an open device with no format reads Starting…)."""
    playing(window, 'passthrough')
    window.select_audio(1)
    window.fake.clear()
    opens = opening('AC3 passthrough', 'English', 'TrueHD Atmos', FREE)
    prop(window, 'audio-params', PCM71)        # mpv still reports the AC3 bitstream's format
    assert not window._audio_switching() and window.audio_output_opening()
    assert phase(window) == (opens, [('get_property', 'audio-out-params')])
    if kept == 'none':
        prop(window, 'audio-out-params', None)
    window.fake.clear()
    window._audio_switch_timer.stop()
    window._audio_switch_timer.timeout.emit()
    asked = [('get_property', 'audio-out-params')]
    if kept == 'old':
        long = 'Bitstream · AC3 → default device · TV or receiver decodes'
        assert not window.audio_output_opening()
        assert phase(window) == ({**PLAYING['passthrough'], 'line': f'English · {long}'}, asked)
        window.fake.reply(window, 'audio-out-params', PCM71)
    else:
        assert window.audio_output_opening() and phase(window) == (opens, asked)
        prop(window, 'audio-out-params', PCM71)
    assert phase(window) == (pcm('English', '7.1', 'Decoding TrueHD Atmos 7.1 → PCM 7.1'),
                             [('set_property', 'audio-delay', 0.0), NIGHT_IN])


def test_a_device_open_without_its_format_reads_opening(window):
    """A file's first output: mpv reports the device and the decoder before the output's format (a reply with
    none): the rows read the output as opening, not the layout of an output not known yet, until it reports."""
    window.audio = replace(window.audio, passthrough=('ac3',))
    load(window, window.fake, window.files['Ep 1.mkv'], aid=2)
    window.fake.clear()
    opens = {**opening('PCM', 'Japanese', 'AC3', LOCKED), 'night': 'Off', 'gain': 'Off',
             'delay': ['Last output · PCM · 0 ms']}
    prop(window, 'current-ao', 'wasapi')
    assert phase(window) == (opens, [('get_property', 'audio-out-params')])
    prop(window, 'audio-params', AC3_OUT)
    assert phase(window) == (opens, [('get_property', 'audio-out-params')])
    window.fake.reply(window, 'audio-out-params', None)
    assert phase(window) == (opens, [])
    prop(window, 'audio-out-params', AC3_OUT)
    assert phase(window) == ({**PLAYING['passthrough'], 'gain': 'Off',
                              'delay': ['This output · AC3 passthrough · 0 ms']}, [])


def test_the_encode_row_reads_opening_during_a_switch(window):
    """Encoding the TrueHD track, then the AC3 track picked (decoded and encoded too): the Encode row leaves
    'Active' until the new decoder reports; the encoder's output keeps its format (mpv sends none), asked."""
    playing(window, 'encode')
    window.select_audio(2)
    assert phase(window) == (opening('Dolby Digital encoding', 'Japanese', 'AC3', LOCKED),
                             [('set_property', 'aid', 2), ('show-text', 'Audio: Japanese · AC3 5.1', 2000)])
    prop(window, 'audio-params', PCM51)
    window.fake.reply(window, 'audio-out-params', ENCODED)
    long = 'Encoding AC3 5.1 → Dolby Digital 5.1 · 640 kb/s'
    assert phase(window) == ({**PLAYING['encode'], 'status': ('Dolby Digital', long), 'encode': 'Active · 5.1',
                              'line': f'Japanese · {long} · default device'},
                             [('get_property', 'audio-out-params')])


@pytest.mark.parametrize('output', ['pcm', 'bitstream'])
def test_a_reply_for_the_output_before_a_switch_leaves_the_night_filter_out(window, output):
    """The TrueHD track plays as PCM with Night mode's filter; the AC3 track picked may bitstream, so the filter
    leaves. A reply asked before the switch (the PCM before it) is not taken, night mode asks nothing while it
    opens, and the filter comes back only once the new output reports PCM."""
    playing(window, 'passthrough')
    window.select_audio(1)
    prop(window, 'audio-params', PCM71)
    window.fake.reply(window, 'audio-out-params', PCM71)
    prop(window, 'audio-out-params', PCM71)
    window.fake.clear()
    extras = window.audio_extras
    assert extras.night.given == night_filter('light')
    extras._query_output()                     # asked as the switch starts
    window.select_audio(2)
    extras._query_output()                     # its own question while it opens: not asked
    opens = opening('PCM', 'Japanese', 'AC3', LOCKED)
    opens['delay'] = ['Last output · PCM · 0 ms']
    assert phase(window) == (opens, [('get_property', 'audio-out-params'), ('af', 'remove', '@luxacris-night'),
                                     ('set_property', 'aid', 2), ('show-text', 'Audio: Japanese · AC3 5.1', 2000)])
    window.fake.reply(window, 'audio-out-params', PCM71)
    assert phase(window) == (opens, []) and extras.night.given == ''
    decoded = PCM51 if output == 'pcm' else AC3_OUT
    prop(window, 'audio-params', decoded)      # the decoder reports; the output reported is still the PCM before it
    assert phase(window) == (opens, [('get_property', 'audio-out-params')]) and extras.night.given == ''
    window.fake.reply(window, 'audio-out-params', decoded)
    if output == 'pcm':
        assert phase(window) == (pcm('Japanese', '5.1', 'Passthrough not accepted by device · decoding to PCM 5.1'),
                                 [NIGHT_IN])
    else:
        assert phase(window) == ({**PLAYING['passthrough'], 'delay': ['This output · AC3 passthrough · +120 ms']},
                                 [('set_property', 'audio-delay', 0.12)])
        assert extras.night.given == ''


@pytest.mark.parametrize('answer', ['reply', 'report'])
@pytest.mark.parametrize('how', ['track', 'passthrough-on'])
def test_a_pcm_reply_after_the_decoder_reports_a_bitstream_moves_no_filter(window, how, answer):
    """A decoded track with Night mode's filter; the AC3 track picked, or AC3 passthrough turned on: the decoder
    reports a bitstream, then mpv answers the window's question, or reports again, with the PCM output it still
    has. That PCM is not this track's output: the rows read opening and the filter stays out until the bitstream
    reports."""
    window.audio = replace(window.audio, passthrough=('ac3',) if how == 'track' else (), exclusive=True)
    aid, old = (1, PCM71) if how == 'track' else (2, PCM51)
    load(window, window.fake, window.files['Ep 1.mkv'], aid=aid)
    for name, data in (('current-ao', 'wasapi'), ('audio-params', old), ('audio-out-params', old)):
        prop(window, name, data)
    window.fake.reply(window, 'audio-out-params', old)
    extras = window.audio_extras
    extras.set_night('light')
    prop(window, 'pause', False)
    assert extras.night.given == night_filter('light')
    window.fake.clear()
    if how == 'track':
        window.select_audio(2)
    else:
        window.set_passthrough('ac3', True)
    window.fake.clear()
    opens = {**opening('PCM', 'Japanese', 'AC3', LOCKED), 'night': 'Light', 'gain': 'Off',
             'delay': ['Last output · PCM · 0 ms']}
    prop(window, 'audio-params', AC3_OUT)                     # the decoder reports
    assert phase(window) == (opens, [('get_property', 'audio-out-params')])
    if answer == 'reply':
        window.fake.reply(window, 'audio-out-params', old)    # mpv answers with the PCM it still has
    else:
        prop(window, 'audio-out-params', old)                 # or reports it
    assert phase(window) == (opens, []) and extras.night.given == ''
    prop(window, 'audio-out-params', AC3_OUT)                 # the bitstream opens
    assert phase(window) == ({**PLAYING['passthrough'], 'gain': 'Off', 'delay': ['This output · AC3 passthrough · 0 ms']},
                             [])
    assert extras.night.given == ''


def test_a_pcm_reported_while_a_bitstream_opens_leaves_the_night_filter_out(window):
    """The TrueHD track plays as PCM with Night mode's filter; the AC3 track picked may bitstream, so the filter
    leaves. A PCM output mpv reports while it opens (the decoder not reported yet) is not taken: the filter stays
    out, and the bitstream's report keeps it out."""
    playing(window, 'passthrough')
    window.select_audio(1)
    prop(window, 'audio-params', PCM71)
    prop(window, 'audio-out-params', PCM71)
    window.select_audio(2)
    extras = window.audio_extras
    assert extras.night.given == ''
    window.fake.clear()
    opens = {**opening('PCM', 'Japanese', 'AC3', LOCKED), 'delay': ['Last output · PCM · 0 ms']}
    prop(window, 'audio-out-params', PCM51)
    assert phase(window) == (opens, []) and extras.night.given == ''
    prop(window, 'audio-params', AC3_OUT)
    assert phase(window) == (opens, [('get_property', 'audio-out-params')])
    prop(window, 'audio-out-params', AC3_OUT)
    assert phase(window) == (PLAYING['passthrough'], [('set_property', 'audio-delay', 0.12)])
    assert extras.night.given == '' and extras.bitstreaming is True


def test_a_new_files_decoder_leaves_the_night_filter_out_until_its_output_reports(window):
    """The TrueHD track plays as PCM with Night mode's filter; the next file's AC3 track may bitstream, so the
    filter leaves at the load. Its decoder reports while mpv still has the PCM output the file before kept: the
    filter stays out until the output reports, here the bitstream."""
    playing(window, 'passthrough')
    window.select_audio(1)
    prop(window, 'audio-params', PCM71)
    window.fake.reply(window, 'audio-out-params', PCM71)
    prop(window, 'audio-out-params', PCM71)
    assert phase(window) == (pcm('English', '7.1', 'Decoding TrueHD Atmos 7.1 → PCM 7.1'),
                             [('set_property', 'aid', 1),
                              ('show-text', 'Audio: English · TrueHD Atmos 7.1 · Default', 2000),
                              ('get_property', 'audio-out-params'), ('set_property', 'audio-delay', 0.0), NIGHT_IN])
    extras = window.audio_extras
    load(window, window.fake, window.files['Ep 2.mkv'], aid=2)
    kept = pcm('Japanese', '7.1', 'Passthrough not accepted by device · decoding to PCM 7.1')     # a file's start
    now, calls = phase(window)
    assert now == kept and [c for c in calls if c[0] == 'af'] == [('af', 'remove', '@luxacris-night')]
    prop(window, 'audio-params', AC3_OUT)
    assert phase(window) == (kept, [('get_property', 'audio-out-params')])
    assert extras.night.given == '' and extras.bitstreaming is None
    window.fake.reply(window, 'audio-out-params', AC3_OUT)
    assert phase(window) == (PLAYING['passthrough'], [('set_property', 'audio-delay', 0.12)])
    assert extras.night.given == '' and extras.bitstreaming is True


def test_a_device_chosen_while_a_bitstream_plays_names_its_own_delay(window):
    """Another output device chosen while the AC3 bitstream plays at +120 ms: until it reports, the delay page
    names that device and its own AC3 delay (the one mpv has), a nudge saves under it; it reads This output once
    it opens, and the default device chosen back is named too (the path last played on the other one)."""
    playing(window, 'passthrough')
    prop(window, 'audio-device-list', OTHER_LIST)
    window.fake.clear()
    window.set_audio_setup(device=OTHER)
    opens = {**opening('AC3 passthrough', 'Japanese', 'AC3', LOCKED), 'delay': ['Other HDMI · AC3 passthrough · 0 ms']}
    assert phase(window) == (opens, [('set_property', 'audio-delay', 0.0), ('set_property', 'audio-device', OTHER),
                                     ('ao-reload',)])
    window.nudge_device_delay(10)
    assert phase(window) == ({**opens, 'delay': ['Other HDMI · AC3 passthrough · +10 ms']},
                             [('set_property', 'audio-delay', 0.01),
                              ('show-text', 'Audio delay +10 ms · AC3 passthrough', 2000)])
    assert chosen_delays(window.settings) == {'auto|ac3': 0.12, f'{OTHER}|ac3': 0.01}
    prop(window, 'audio-params', AC3_OUT)
    window.fake.reply(window, 'audio-out-params', AC3_OUT)
    long = 'Bitstream · AC3 → Other HDMI · TV or receiver decodes'
    assert phase(window) == ({**PLAYING['passthrough'], 'status': ('Bitstream', long), 'line': f'Japanese · {long}',
                              'delay': ['This output · AC3 passthrough · +10 ms']},
                             [('get_property', 'audio-out-params')])
    window.set_audio_setup(device='auto')
    assert phase(window) == ({**opens, 'delay': ['Default · AC3 passthrough · +120 ms']},
                             [('set_property', 'audio-delay', 0.12), ('set_property', 'audio-device', 'auto'),
                              ('ao-reload',)])


def test_a_start_with_another_device_chosen_reads_last_output(tmp_path, monkeypatch):
    """The device of the last path is kept for the session only: the player started with another device chosen
    reads the last path's delay as Last output."""
    again, _ = make_window(tmp_path, monkeypatch, settings={'audio/device': OTHER, 'audio/output_path': 'ac3',
                                                           'audio/output_path_device': 'auto'})
    try:
        prop(again, 'audio-device-list', OTHER_LIST)
        assert delay_sections(again) == ['Last output · AC3 passthrough · 0 ms · Ctrl+− / Ctrl+=']
    finally:
        again.settings_menu.hide()
        again.close()


def test_a_decoder_report_alone_keeps_the_path_held_after_an_encoding_change(window):
    """Encoding turned off while exclusive mode stays (passthrough on): a changed decoder report before the new
    output's format keeps the path held (no passthrough delay sent, no receiver's bitstream on Night mode or the
    delay page); the output's own report ends it."""
    window.audio = replace(window.audio, passthrough=('eac3',))
    playing(window, 'encode')
    window.set_audio_setup(encode_ac3=False)
    assert phase(window)[1] == [('af', 'remove', '@luxacris-ac3')]
    prop(window, 'audio-params', {**PCM71, 'samplerate': 48000})
    now, calls = phase(window)
    assert calls == []
    assert (now['night'], now['gain'], now['notes'], now['encode']) == ('Light', GAIN, [], '')
    assert now['delay'] == ['Last output · Dolby Digital encoding · +120 ms'] and window.output_path == 'encode'
    prop(window, 'audio-out-params', PCM71)
    assert phase(window) == (pcm('English', '7.1', 'Decoding TrueHD Atmos 7.1 → PCM 7.1'),
                             [('set_property', 'audio-delay', 0.0)])


def test_passthrough_turned_off_follows_the_encoders_output(window):
    """The AC3 track bitstreamed with Dolby Digital encoding also on; AC3 passthrough turned off: the track is
    reselected, decoded and encoded, its output keeping the same format. The path held at the change ends with
    the switch: the rows read opening, then the encoder's output and its own delay."""
    window.audio = replace(window.audio, encode_ac3=True)
    bitstream_on_receiver(window)
    window.fake.reply(window, 'audio-params', AC3_OUT)
    window.fake.reply(window, 'audio-out-params', AC3_OUT)
    window.set_audio_delay(0.12)
    window.fake.clear()
    window.set_passthrough('ac3', False)
    opens = {**opening('AC3 passthrough', 'Japanese', 'AC3', LOCKED), 'night': 'Off', 'gain': 'Off'}
    assert phase(window) == (opens, [('set_property', 'audio-spdif', ''), ('set_property', 'aid', 'no'),
                                     ('set_property', 'aid', 2)])
    prop(window, 'audio-params', PCM51)
    assert phase(window) == (opens, [('get_property', 'audio-out-params')])
    window.fake.reply(window, 'audio-out-params', AC3_OUT)
    long = 'Encoding AC3 5.1 → Dolby Digital 5.1 · 640 kb/s'
    assert phase(window) == ({'status': ('Dolby Digital', long), 'night': 'Off', 'gain': 'Off',
                              'layout': 'Dolby Digital 5.1', 'encode': 'Active · 5.1', 'volume': LOCKED,
                              'delay': ['This output · Dolby Digital encoding · 0 ms'], 'notes': [],
                              'line': f'Japanese · {long} · default device'},
                             [('set_property', 'audio-delay', 0.0)])


def test_a_path_held_after_an_encoding_change_is_named_once_mpv_reports_it(window):
    """Encoding turned off while exclusive mode stays (passthrough on): until mpv reports the new output, its
    old AC3 is no receiver's bitstream and the delay page names the delay in use as the last output's."""
    window.audio = replace(window.audio, passthrough=('eac3',))
    playing(window, 'encode')
    window.set_audio_setup(encode_ac3=False)
    now, calls = phase(window)
    assert calls == [('af', 'remove', '@luxacris-ac3')]
    assert (now['night'], now['gain'], now['notes'], now['encode']) == ('Light', GAIN, [], '')
    assert now['delay'] == ['Last output · Dolby Digital encoding · +120 ms']
    prop(window, 'audio-out-params', PCM71)
    assert phase(window) == (pcm('English', '7.1', 'Decoding TrueHD Atmos 7.1 → PCM 7.1'),
                             [('set_property', 'audio-delay', 0.0)])


def audio_page(window):
    menu = window.settings_menu
    menu.open_block('audio')
    assert menu.isVisible()

    def shown():
        names = [b.accessibleName() for b in menu.body.findChildren(QPushButton)]
        return [menu.status_note.text()] + [name for name in names if name.startswith(('Speaker layout', 'Night'))]
    return shown


def test_an_open_audio_page_reads_opening_from_play(window):
    """Play on a released track: the open Audio page reads the output as opening at once, before mpv reports the
    track back."""
    playing(window, 'passthrough')
    release(window, 'passthrough')
    shown = audio_page(window)
    assert shown() == ['Now: Audio device released (paused)', 'Night mode Light', 'Speaker layout Windows']
    assert window.audio_extras.before_unpause()
    assert shown() == ['Now: Starting AC3 output…', 'Night mode Light', 'Speaker layout Windows · …']
    assert window.fake.calls[-1:] == [('set_property', 'file-local-options/aid', 2)]


def test_an_open_audio_page_follows_the_restore_deadline(window):
    """The restore's deadline ends the opening with no event from mpv: an open Audio page shows it."""
    playing(window, 'passthrough')
    release(window, 'passthrough')
    play_released(window, 'passthrough')
    prop(window, 'audio-params', AC3_OUT)
    window.fake.reply(window, 'audio-out-params', None)
    shown = audio_page(window)
    assert shown() == ['Now: Starting AC3 output…', 'Night mode Light', 'Speaker layout Windows · …']
    deadline = window.audio_extras.clock_deadline
    deadline.stop()
    deadline.timeout.emit()
    assert shown() == ['Now: No audio output (see the Playback log)', 'Night mode Light', 'Speaker layout Windows']


def test_closing_the_file_during_a_switch_frees_the_volume(window):
    """The file closes while a switch to another AC3 track opens, the volume the receiver's: Home reads no audio
    and the volume is free at once, not at the switch's deadline."""
    playing(window, 'passthrough')
    window.select_audio(3)
    assert not window.volume.isEnabled()
    window.close_file()
    assert window.audio_status()[0] == 'No audio' and (window.volume.isEnabled(), window.volume.toolTip()) == FREE


def test_closing_the_file_ends_the_restore(window):
    """The file closes while a released track comes back: its deadline and the wait for the device end with it,
    and nothing reads as opening."""
    playing(window, 'passthrough')
    release(window, 'passthrough')
    play_released(window, 'passthrough')
    extras = window.audio_extras
    assert extras.clock_deadline.isActive() and extras.restore_timer.isActive()
    window.close_file()
    assert not extras.clock_deadline.isActive() and not extras.restore_timer.isActive()
    assert not window.audio_output_opening() and window.audio_status()[0] == 'No audio'
