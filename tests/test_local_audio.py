# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import pytest

from luxacris.local_audio import (
    CHANNELS, PASSTHROUGH, SETUP_KEYS, AudioSetup, audio_arguments, audio_properties, audio_status, can_bitstream,
    delay_for, device_choices, dump_setup, is_bitstreaming, is_wasapi_device, load_setup, reload_plan,
    spdif_value,
    with_delay)


# ---------------------------------------------------------------- setup and mpv mapping

def test_spdif_value_uses_canonical_order_and_ignores_unknown():
    assert spdif_value(()) == ''
    assert spdif_value(['truehd', 'ac3', 'dts-hd', 'eac3', 'dts']) == 'ac3,eac3,dts,dts-hd,truehd'
    assert spdif_value(['TrueHD', 'bogus', 'ac3', 'ac3']) == 'ac3,truehd'
    assert spdif_value('truehd,ac3') == 'ac3,truehd'
    assert list(PASSTHROUGH) == ['ac3', 'eac3', 'dts', 'dts-hd', 'truehd']


def test_exclusive_is_forced_by_passthrough():
    assert not AudioSetup().exclusive_mode
    assert AudioSetup(exclusive=True).exclusive_mode
    assert AudioSetup(passthrough=('ac3',)).exclusive_mode
    assert AudioSetup(passthrough=('ac3',), exclusive=False).exclusive_mode


def test_properties_and_arguments():
    setup = AudioSetup(device='wasapi/{abc}', passthrough=('truehd', 'ac3'), channels='7.1')
    assert audio_properties(setup) == {'audio-device': 'wasapi/{abc}', 'audio-spdif': 'ac3,truehd',
                                       'audio-exclusive': True, 'audio-channels': '7.1,5.1,stereo'}
    assert audio_arguments(setup, 0.12) == [
        '--audio-device=wasapi/{abc}', '--audio-spdif=ac3,truehd', '--audio-exclusive=yes',
        '--audio-channels=7.1,5.1,stereo', '--audio-delay=0.12']
    assert audio_arguments(AudioSetup()) == [
        '--audio-device=auto', '--audio-exclusive=no', '--audio-channels=auto-safe', '--audio-delay=0']
    assert audio_arguments(AudioSetup(channels='5.1'), -0.0504)[-2:] == [
        '--audio-channels=5.1,stereo', '--audio-delay=-0.05']
    assert audio_arguments(AudioSetup(channels='stereo'), 9)[-2:] == [
        '--audio-channels=stereo', '--audio-delay=2']


def test_reload_plan_delay_only_needs_nothing():
    setup = AudioSetup(device='x', channels='5.1')
    assert reload_plan(setup, AudioSetup(device='x', channels='5.1')) == ({}, None)


@pytest.mark.parametrize('change, props', [
    ({'device': 'wasapi/{new}'}, {'audio-device': 'wasapi/{new}'}),
    ({'exclusive': True}, {'audio-exclusive': True}),
    ({'channels': 'stereo'}, {'audio-channels': 'stereo'}),
])
def test_reload_plan_output_changes_reload_ao(change, props):
    assert reload_plan(AudioSetup(), AudioSetup(**change)) == (props, 'ao-reload')


def test_reload_plan_spdif_change_reselects_and_carries_other_changes():
    old = AudioSetup()
    changed, action = reload_plan(old, AudioSetup(passthrough=('truehd',), channels='7.1'))
    assert action == 'reselect'
    assert changed == {'audio-spdif': 'truehd', 'audio-exclusive': True,
                       'audio-channels': '7.1,5.1,stereo'}
    assert reload_plan(AudioSetup(passthrough=('ac3',)), old) == (
        {'audio-spdif': '', 'audio-exclusive': False}, 'reselect')


def test_reload_plan_uses_effective_exclusive():
    # Exclusive switch toggled while passthrough keeps it on anyway: nothing to do.
    old = AudioSetup(passthrough=('ac3',), exclusive=False)
    assert reload_plan(old, AudioSetup(passthrough=('ac3',), exclusive=True)) == ({}, None)
    # Same codecs in another order are no change.
    assert reload_plan(AudioSetup(passthrough=('ac3', 'dts')),
                       AudioSetup(passthrough=('dts', 'ac3'))) == ({}, None)


def test_is_bitstreaming():
    assert is_bitstreaming({'format': 'spdif-truehd'})
    assert not is_bitstreaming({'format': 'floatp'})
    assert not is_bitstreaming(None) and not is_bitstreaming({}) and not is_bitstreaming({'format': None})


# ---------------------------------------------------------------- status

TRUEHD = {'id': 1, 'type': 'audio', 'codec': 'truehd', 'codec-profile': 'Dolby TrueHD + Dolby Atmos',
          'demux-channel-count': 8, 'demux-channels': '7.1'}
DTS_MA = {'id': 2, 'type': 'audio', 'codec': 'dts', 'codec-profile': 'DTS-HD MA',
          'demux-channel-count': 8, 'demux-channels': '7.1'}
AC3 = {'id': 3, 'type': 'audio', 'codec': 'ac3', 'demux-channel-count': 6}


def state(track, out, decoded=None, ao='wasapi', **extra):
    return {'track': track, 'audio-codec-name': track and track.get('codec'), 'audio-params': decoded,
            'audio-out-params': out, 'current-ao': ao, 'audio-device': 'auto', **extra}


def test_status_bitstream():
    setup = AudioSetup(passthrough=('truehd',))
    assert audio_status(state(TRUEHD, {'format': 'spdif-truehd', 'samplerate': 192000,
                                       'channel-count': 8}), setup) == (
        'Bitstream', 'Bitstream · TrueHD Atmos → default device · TV or receiver decodes')
    assert audio_status(state(TRUEHD, {'format': 'spdif-truehd'}, device_label='HDMI TV (HDMI)'),
                        setup)[1] == 'Bitstream · TrueHD Atmos → HDMI TV (HDMI) · TV or receiver decodes'
    dts = AudioSetup(passthrough=('dts', 'dts-hd'))
    assert audio_status(state(DTS_MA, {'format': 'spdif-dtshd'}), dts)[1] == \
        'Bitstream · DTS-HD MA → default device · TV or receiver decodes'
    assert audio_status(state(DTS_MA, {'format': 'spdif-dts'}), AudioSetup(passthrough=('dts',)))[1] == \
        'Bitstream · DTS core → default device · TV or receiver decodes'
    assert audio_status(state(AC3, {'format': 'spdif-ac3'}), AudioSetup(passthrough=('ac3',)))[1] == \
        'Bitstream · AC3 → default device · TV or receiver decodes'


def test_status_pcm_decoding_and_downmix():
    decoded = {'format': 'floatp', 'samplerate': 48000, 'channel-count': 8, 'hr-channels': '7.1'}
    out = {'format': 'float', 'samplerate': 48000, 'channel-count': 6, 'hr-channels': '5.1'}
    assert audio_status(state(DTS_MA, out, decoded), AudioSetup()) == (
        'PCM 5.1', 'Decoding DTS-HD MA 7.1 → PCM 5.1 · 48 kHz (downmix)')
    same = {'format': 's16', 'samplerate': 44100, 'channel-count': 8, 'channels': '7.1'}
    assert audio_status(state(DTS_MA, same, decoded), AudioSetup()) == (
        'PCM 7.1', 'Decoding DTS-HD MA 7.1 → PCM 7.1 · 44.1 kHz')
    pcm = {'id': 1, 'type': 'audio', 'codec': 'pcm_s24le', 'demux-channel-count': 2}
    stereo = {'format': 's32', 'samplerate': 96000, 'channel-count': 2, 'hr-channels': 'stereo'}
    assert audio_status(state(pcm, stereo, stereo), AudioSetup()) == ('PCM 2.0', 'PCM 2.0 · 96 kHz')
    pcm71 = {**pcm, 'demux-channel-count': 8}
    decoded71 = {'format': 's32', 'samplerate': 48000, 'channel-count': 8, 'hr-channels': '7.1'}
    out20 = {**stereo, 'samplerate': 48000}
    assert audio_status(state(pcm71, out20, decoded71), AudioSetup()) == (
        'PCM 2.0', 'PCM 7.1 → PCM 2.0 · 48 kHz (downmix)')


def test_status_failed_passthrough():
    out = {'format': 'float', 'samplerate': 48000, 'channel-count': 2, 'hr-channels': 'stereo'}
    decoded = {'format': 'floatp', 'samplerate': 48000, 'channel-count': 8}
    assert audio_status(state(TRUEHD, out, decoded), AudioSetup(passthrough=('truehd',))) == (
        'PCM 2.0', 'Passthrough not accepted by device · decoding to PCM 2.0')
    # dts-hd also covers DTS core streams; another codec's passthrough is no failure.
    assert audio_status(state(DTS_MA, out, decoded), AudioSetup(passthrough=('dts-hd',)))[1].startswith(
        'Passthrough not accepted')
    assert audio_status(state(DTS_MA, out, decoded), AudioSetup(passthrough=('ac3',)))[1].startswith(
        'Decoding DTS-HD MA')


def test_status_no_output_no_track_and_starting():
    assert audio_status(state(TRUEHD, None, ao=None), AudioSetup()) == (
        'No output', 'No audio output (see the Playback log)')
    assert audio_status(state(None, None), AudioSetup()) == ('No audio', 'No audio track')
    assert audio_status({}, AudioSetup()) == ('No audio', 'No audio track')
    assert audio_status(None, AudioSetup()) == ('No audio', 'No audio track')
    short, long = audio_status(state(TRUEHD, None), AudioSetup())
    assert short == 'Starting…' and 'TrueHD' in long


def test_status_uses_codec_name_when_track_lacks_codec():
    track = {'id': 1, 'type': 'audio'}
    out = {'format': 'float', 'samplerate': 48000, 'channel-count': 2}
    status = audio_status({**state(track, out), 'audio-codec-name': 'eac3'}, AudioSetup())
    assert status == ('PCM 2.0', 'Decoding E-AC3 → PCM 2.0 · 48 kHz')


# ---------------------------------------------------------------- devices and delay

DEVICES = [{'name': 'auto', 'description': 'Autoselect device'},
           {'name': 'wasapi/{a}', 'description': 'Speakers (Desk audio)'},
           {'name': 'wasapi/{b}', 'description': 'HDMI TV (HDMI Audio)'},
           {'name': 'wasapi/{a}', 'description': 'duplicate'}, 'junk', {'description': 'no name'},
           {'name': 'openal', 'description': 'Default (openal)'},
           {'name': 'openal/Speakers (Desk audio)', 'description': 'Speakers (openal)'},
           {'name': 'wasapi/', 'description': 'empty id'}]


def test_device_choices():
    assert device_choices(DEVICES, 'auto') == [
        ('auto', 'System default'), ('wasapi/{a}', 'Speakers (Desk audio)'),
        ('wasapi/{b}', 'HDMI TV (HDMI Audio)')]
    assert device_choices(DEVICES, 'wasapi/{b}') == device_choices(DEVICES, 'auto')
    assert device_choices(None, 'wasapi/{gone}') == [
        ('auto', 'System default'), ('wasapi/{gone}', 'Saved device (unavailable)')]
    assert device_choices([{'name': 'wasapi/{c}'}], '')[-1] == ('wasapi/{c}', 'wasapi/{c}')
    # Only WASAPI devices: a saved openal device is not offered (the setup maps it to auto).
    assert device_choices(DEVICES, 'openal') == device_choices(DEVICES, 'auto')
    assert load_setup({'device': 'openal'}).device == 'auto'
    assert load_setup({'device': 'openal/Speakers (Desk audio)'}).device == 'auto'
    assert load_setup({'device': ' wasapi/{a} '}).device == 'wasapi/{a}'
    assert is_wasapi_device('wasapi/{a}') and not is_wasapi_device('wasapi/')
    assert not is_wasapi_device('auto') and not is_wasapi_device(None)


def test_delay_per_device_clamped_and_round_trips():
    delays = with_delay({}, 'wasapi/{a}', 0.1204)
    assert delays == {'wasapi/{a}': 0.12}
    delays = with_delay(delays, 'auto', -5)
    assert delays == {'wasapi/{a}': 0.12, 'auto': -2.0}
    assert delay_for(delays, 'wasapi/{a}') == 0.12 and delay_for(delays, 'auto') == -2.0
    assert delay_for(delays, 'wasapi/{other}') == 0.0
    assert with_delay(delays, 'auto', 0) == {'wasapi/{a}': 0.12}  # zero is not stored
    assert with_delay({'x': 'bad', 'y': 3}, 'z', float('nan')) == {'y': 2.0}
    assert delay_for(None, 'auto') == 0.0 and delay_for({'auto': 'x'}, 'auto') == 0.0
    assert delay_for({'auto': '0.05'}, None) == 0.05


# ---------------------------------------------------------------- settings

def test_load_and_dump_round_trip():
    setup = AudioSetup(device='wasapi/{a}', passthrough=('ac3', 'truehd'), channels='5.1',
                       exclusive=True)
    assert dump_setup(setup) == {'device': 'wasapi/{a}', 'passthrough': 'ac3,truehd',
                                 'channels': '5.1', 'exclusive': True, 'encode_ac3': False}
    assert load_setup(dump_setup(setup)) == setup
    encode = AudioSetup(encode_ac3=True)
    assert set(dump_setup(encode)) == set(SETUP_KEYS) and load_setup(dump_setup(encode)) == encode
    assert load_setup({'encode_ac3': 'true'}).encode_ac3 and not load_setup({'encode_ac3': 'false'}).encode_ac3
    assert load_setup(dump_setup(AudioSetup())) == AudioSetup()


def test_load_setup_accepts_qsettings_values():
    assert load_setup({}) == AudioSetup()
    assert load_setup(None) == AudioSetup()
    assert load_setup({'exclusive': 'true', 'passthrough': 'truehd'}) == AudioSetup(
        passthrough=('truehd',), exclusive=True)
    assert load_setup({'exclusive': 'false'}).exclusive is False
    assert load_setup({'exclusive': 1}).exclusive is True
    assert load_setup({'passthrough': ['truehd', 'bogus', 'ac3']}).passthrough == ('ac3', 'truehd')
    assert load_setup({'passthrough': None, 'channels': 'bogus'}) == AudioSetup()
    assert load_setup({'channels': ['5.1']}).channels == 'auto-safe'
    assert load_setup({'device': '', 'channels': '7.1'}) == AudioSetup(channels='7.1')
    assert set(CHANNELS) == {'auto-safe', 'auto', 'stereo', '5.1', '7.1'}


@pytest.mark.parametrize(('channels', 'possible'), [(1, False), (2, False), (3, True), (8, True), (None, True)])
def test_dolby_digital_encoding_leaves_only_known_mono_and_stereo_sources_as_pcm(channels, possible):
    track = {'codec': 'truehd', 'demux-channel-count': channels}
    assert can_bitstream(AudioSetup(encode_ac3=True, passthrough=('ac3',)), track) is possible


def test_a_stereo_track_can_still_use_receiver_passthrough_with_encoding_on():
    assert can_bitstream(AudioSetup(encode_ac3=True, passthrough=('ac3',)),
                         {'codec': 'ac3', 'demux-channel-count': 2})
