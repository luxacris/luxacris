# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Dolby Digital encoding (design 10.4): settings, mpv mapping, status texts and the
filter order with night mode, against a fake mpv."""
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from luxacris.local_app import LocalPlayerWindow
from luxacris.local_audio import (ENCODE_FILTER, AudioSetup, audio_arguments, audio_status, encode_value,
                               encoded_layout, encoder_command, is_encoding, night_filter, reload_plan)
from test_local_audio_extras import extras_of, night_commands, prop
from test_local_player import load, make_window, media, no_display_probe  # noqa: F401

ENCODE = AudioSetup(encode_ac3=True)
FLAC51 = {'id': 1, 'type': 'audio', 'codec': 'flac', 'demux-channel-count': 6, 'demux-channels': '5.1'}
TRUEHD71 = {'id': 1, 'type': 'audio', 'codec': 'truehd', 'codec-profile': 'Dolby TrueHD + Dolby Atmos',
            'demux-channel-count': 8, 'demux-channels': '7.1'}
AAC20 = {'id': 1, 'type': 'audio', 'codec': 'aac', 'demux-channel-count': 2, 'demux-channels': 'stereo'}
AC3 = {'id': 1, 'type': 'audio', 'codec': 'ac3', 'demux-channel-count': 6}
DEC51 = {'format': 's16', 'samplerate': 48000, 'channel-count': 6, 'channels': '5.1', 'hr-channels': '5.1'}
DEC71 = {'format': 'floatp', 'samplerate': 48000, 'channel-count': 8, 'channels': '7.1', 'hr-channels': '7.1'}
DEC20 = {'format': 'floatp', 'samplerate': 48000, 'channel-count': 2, 'channels': 'stereo', 'hr-channels': 'stereo'}
DEC10 = {'format': 'floatp', 'samplerate': 48000, 'channel-count': 1, 'channels': 'mono', 'hr-channels': 'mono'}
SPDIF = {'format': 'spdif-ac3', 'samplerate': 48000, 'channel-count': 2, 'channels': 'stereo'}
PCM20 = {**DEC20, 'format': 'float'}


def state(track, out, decoded=None, ao='wasapi', **extra):
    return {'track': track, 'audio-codec-name': track and track.get('codec'), 'audio-params': decoded,
            'audio-out-params': out, 'current-ao': ao, **extra}


# ---------------------------------------------------------------- setup and mpv mapping

def test_encoding_forces_exclusive_mode_and_appends_the_encoder():
    # What forces it, as Exclusive mode's greyed row says it (in short) and its tip (whole); passthrough names
    # itself first, the speaker layout comes last.
    assert ENCODE.exclusive_mode and (ENCODE.exclusive_reason, ENCODE.exclusive_reason.short) == (
        'Required by the Dolby Digital encoding: other apps are silent while the player plays.',
        'Required for Dolby Digital')
    assert AudioSetup(encode_ac3=True, passthrough=('ac3',)).exclusive_reason.short == 'Required for passthrough'
    assert AudioSetup(encode_ac3=True, channels='7.1').exclusive_reason.short == 'Required for Dolby Digital'
    assert AudioSetup(channels='5.1').exclusive_reason.short == 'Required for the speaker layout'
    assert AudioSetup().exclusive_reason == '' and not AudioSetup().exclusive_mode
    assert ENCODE_FILTER == '@luxacris-ac3:lavcac3enc=bitrate=640:minch=3'
    arguments = audio_arguments(ENCODE)
    assert arguments[-1] == f'--af-append={ENCODE_FILTER}' and '--audio-exclusive=yes' in arguments
    # Not --audio-spdif (mpv 0.41's AO takes the encoder's output without it) and
    # the speaker layout is left alone (it never reaches the encoder).
    assert not any(a.startswith('--audio-spdif') for a in arguments)
    assert '--audio-channels=auto-safe' in arguments
    assert not any(a.startswith('--af') for a in audio_arguments(AudioSetup()))


def test_encoder_is_a_filter_command_and_exclusive_mode_reloads_the_output():
    assert encoder_command(AudioSetup(), ENCODE) == ('af', 'add', ENCODE_FILTER)
    assert encoder_command(ENCODE, AudioSetup()) == ('af', 'remove', '@luxacris-ac3')
    assert encoder_command(ENCODE, ENCODE) is None
    assert reload_plan(AudioSetup(), ENCODE) == ({'audio-exclusive': True}, 'ao-reload')
    assert reload_plan(ENCODE, AudioSetup()) == ({'audio-exclusive': False}, 'ao-reload')
    # Already exclusive: the filter command alone reopens the output.
    assert reload_plan(AudioSetup(exclusive=True), AudioSetup(exclusive=True, encode_ac3=True)) == ({}, None)
    assert reload_plan(AudioSetup(passthrough=('dts',)), AudioSetup(passthrough=('dts',), encode_ac3=True)) == (
        {}, None)


# ---------------------------------------------------------------- status

def test_status_while_encoding():
    assert audio_status(state(FLAC51, SPDIF, DEC51), ENCODE) == (
        'Dolby Digital', 'Encoding FLAC 5.1 → Dolby Digital 5.1 · 640 kb/s')
    assert audio_status(state(FLAC51, SPDIF, DEC51, device_label='TV'), ENCODE)[1] == \
        'Encoding FLAC 5.1 → Dolby Digital 5.1 · 640 kb/s · TV'
    # 7.1 (TrueHD without passthrough): the encoder folds it into 5.1.
    assert audio_status(state(TRUEHD71, SPDIF, DEC71), ENCODE)[1] == \
        'Encoding TrueHD Atmos 7.1 → Dolby Digital 5.1 · 640 kb/s (downmix)'
    # An AC3 track decoded and encoded again (AC3 passthrough is off).
    assert audio_status(state(AC3, SPDIF, {**DEC51, 'channels': '5.1(side)'}), ENCODE)[0] == 'Dolby Digital'


def test_status_of_what_the_encoder_leaves_alone():
    # Stereo and mono stay PCM.
    assert audio_status(state(AAC20, PCM20, DEC20), ENCODE) == (
        'PCM 2.0', 'Decoding AAC 2.0 → PCM 2.0 · 48 kHz (nothing to encode)')
    assert audio_status(state(AAC20, PCM20, DEC20), AudioSetup())[1] == 'Decoding AAC 2.0 → PCM 2.0 · 48 kHz'
    # A passthrough bitstream keeps its text: the decoder's output is the bitstream.
    passthrough = AudioSetup(encode_ac3=True, passthrough=('ac3',))
    assert audio_status(state(AC3, SPDIF, SPDIF), passthrough) == ('Bitstream', 'Bitstream · AC3 → default device · TV or receiver decodes')
    assert audio_status(state(TRUEHD71, {'format': 'spdif-truehd'}, None),
                        AudioSetup(encode_ac3=True, passthrough=('truehd',)))[0] == 'Bitstream'
    # The decoder's output not known yet: passthrough covering the codec decides.
    assert audio_status(state(AC3, SPDIF, None), passthrough)[0] == 'Bitstream'
    assert audio_status(state(AC3, SPDIF, None), ENCODE)[0] == 'Dolby Digital'
    # Encoding off: spdif-ac3 is always a bitstream.
    assert not is_encoding(SPDIF, DEC51, 'flac', AudioSetup())


def test_encode_row_value_shows_what_is_in_effect():
    assert encode_value(state(FLAC51, SPDIF, DEC51), AudioSetup()) == ''
    assert encode_value(state(FLAC51, SPDIF, DEC51), ENCODE) == 'Active · 5.1'
    assert encode_value(state(TRUEHD71, SPDIF, DEC71), ENCODE) == 'Active · 7.1 → 5.1'
    assert encode_value(state(AAC20, PCM20, DEC20), ENCODE) == 'Not used · stereo source'
    assert encode_value(state(AAC20, {**PCM20, 'channel-count': 1}, DEC10), ENCODE) == 'Not used · mono source'
    assert encode_value(state(AC3, SPDIF, SPDIF), AudioSetup(encode_ac3=True, passthrough=('ac3',))) == \
        'Not used · passthrough'
    # No file, no track, or the output not known yet: only the switch.
    assert encode_value(state(None, None), ENCODE) == ''
    assert encode_value(state(FLAC51, None, DEC51), ENCODE) == ''
    assert encode_value(state(FLAC51, SPDIF, DEC51, ao=None), ENCODE) == ''
    assert encoded_layout(DEC71) == '5.1' and encoded_layout({'channel-count': 3, 'channels': '3.0'}) == '3.0'
    assert encoded_layout(None, TRUEHD71) == '5.1'


# ---------------------------------------------------------------- the window

def test_saved_setting_starts_mpv_with_the_encoder_after_night_mode(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch, {'audio/encode_ac3': 'true', 'audio/night': 'strong'})
    try:
        assert window.audio_setup() == ENCODE
        arguments = window.mpv_arguments()
        # --af-pre/--af-append never replace each other's entry (a second --af= would).
        assert f"--af-pre={night_filter('strong')}" in arguments and f'--af-append={ENCODE_FILTER}' in arguments
        assert not any(a.startswith('--af=') for a in arguments)
        assert '--audio-exclusive=yes' in arguments
        # The Audio block (the former Audio output page's rows): the switch is on and forces
        # exclusive mode, which says why.
        menu = window.settings_menu
        menu.options('audio')
        rows = {b.property('title'): b for b in menu.body.findChildren(QPushButton) if b.property('title')}
        assert rows['Encode to Dolby Digital'].isChecked()
        assert not rows['Exclusive mode'].isEnabled() and rows['Exclusive mode'].isChecked()
        assert rows['Exclusive mode'].toolTip().startswith('Required by the Dolby Digital encoding')
    finally:
        window.close()


def test_switching_live_adds_the_filter_and_reopens_the_output(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        # Without a file the option alone changes (the next file starts with it).
        window.set_audio_setup(encode_ac3=True)
        assert ('af', 'add', ENCODE_FILTER) in fake.calls and ('ao-reload',) not in fake.calls
        assert window.settings.value('audio/encode_ac3') in (True, 'true')
        window.set_audio_setup(encode_ac3=False)
        load(window, fake, files['Ep 1.mkv'], tracks=[{'type': 'video', 'id': 1}, FLAC51])
        fake.clear()
        menu = window.settings_menu      # the Audio block's switch
        menu.options('audio')
        next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'Encode to Dolby Digital').click()
        assert window.audio.encode_ac3 and menu.page == 'audio'
        commands = [c for c in fake.calls if c[0] in ('set_property', 'af', 'ao-reload')]
        assert commands == [('set_property', 'audio-exclusive', True), ('af', 'add', ENCODE_FILTER), ('ao-reload',)]
        fake.clear()
        window.set_audio_setup(encode_ac3=False)
        commands = [c for c in fake.calls if c[0] in ('set_property', 'af', 'ao-reload')]
        assert commands == [('set_property', 'audio-exclusive', False), ('af', 'remove', '@luxacris-ac3'),
                            ('ao-reload',)]
        menu.options('audio')
        assert not next(b for b in menu.body.findChildren(QPushButton)
                        if b.property('title') == 'Encode to Dolby Digital').isChecked()
        # Exclusive mode already on: no ao-reload, the filter change reopens the output.
        window.set_audio_setup(exclusive=True)
        fake.clear()
        window.set_audio_setup(encode_ac3=True)
        assert [c for c in fake.calls if c[0] in ('set_property', 'af', 'ao-reload')] == [
            ('af', 'add', ENCODE_FILTER)]
    finally:
        window.close()


def test_night_mode_stays_before_the_encoder(tmp_path, monkeypatch, media):
    folder, files = media
    monkeypatch.setattr(LocalPlayerWindow, 'AUDIO_QUERY_MS', (1,))
    window, fake = make_window(tmp_path, monkeypatch, {'audio/encode_ac3': 'true', 'audio/passthrough': 'ac3'})
    feature = extras_of(window)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=[{'type': 'video', 'id': 1}, FLAC51])
        QTest.qWait(20)
        fake.clear()
        feature.set_receiver(night='light')
        # Passthrough is set: night mode waits until the output is known.
        assert night_commands(fake) == []
        # spdif-ac3 is the encoder's or an AC3 passthrough: the decoder's output tells.
        prop(window, 'current-ao', 'wasapi')
        prop(window, 'audio-out-params', SPDIF)
        assert fake.queries('audio-params') and night_commands(fake) == []
        prop(window, 'audio-params', DEC51)
        fake.reply(window, 'audio-params', DEC51)
        # `af pre`: first in the chain, so the compressor works on PCM before encoding.
        assert night_commands(fake) == [('af', 'pre', night_filter('light'))]
        assert feature.night_value() == 'Light'
        fake.clear()
        prop(window, 'audio-out-params', SPDIF)
        prop(window, 'audio-params', SPDIF)
        fake.reply(window, 'audio-params', SPDIF)   # an AC3 track passed through
        assert night_commands(fake) == [('af', 'remove', '@luxacris-night')]
        assert feature.night_value() == 'By your receiver (bitstreaming)'
    finally:
        window.close()


def test_rows_and_overlay_while_encoding(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'audio/encode_ac3': 'true', 'audio/channels': 'stereo'})
    menu = window.settings_menu
    names = lambda: [b.accessibleName() for b in menu.body.findChildren(QPushButton) if b.accessibleName()]
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=[{'type': 'video', 'id': 1}, {**TRUEHD71, 'lang': 'eng'}])
        for name, data in (('current-ao', 'wasapi'), ('audio-params', DEC71), ('audio-out-params', SPDIF)):
            prop(window, name, data)
        assert window.audio_status() == ('Dolby Digital',
                                         'Encoding TrueHD Atmos 7.1 → Dolby Digital 5.1 · 640 kb/s (downmix)')
        assert window.audio_line() == \
            'English · Encoding TrueHD Atmos 7.1 → Dolby Digital 5.1 · 640 kb/s (downmix) · default device'
        assert any(line.startswith('Audio: English · Encoding TrueHD') for line in window.info_lines())
        assert not window.volume.isEnabled()   # mpv's volume cannot reach an encoded stream
        menu.open_page('audio')
        assert menu.status_note.text() == 'Now: ' + window.audio_status()[1]    # the former Audio output row
        # The layout chosen (Stereo) only reaches PCM: a 7.1 source goes out as Dolby Digital 5.1.
        assert 'Speaker layout Dolby Digital 5.1' in names()
        assert 'Encode to Dolby Digital on Active · 7.1 → 5.1' in names()
        assert 'Exclusive mode on Required for Dolby Digital' in names()
        # A stereo track stays PCM: the switch says it does nothing now (R2).
        prop(window, 'audio-params', DEC20)
        prop(window, 'audio-out-params', PCM20)
        menu.refresh_status()
        assert 'Encode to Dolby Digital on Not used · stereo source' in names()
        assert window.audio_status()[1].endswith('(nothing to encode)')
        menu.options('channels')
        assert any(n.startswith('Stereo') for n in names())
    finally:
        window.close()
