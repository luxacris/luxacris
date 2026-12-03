# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Dolby Digital encoding against a real mpv (LUXACRIS_INTEGRATION=1), design 10.4.

Pins each VERIFY result. The window runs with --ao=null (conftest), which takes
spdif formats like an exclusive WASAPI device would; the bitstream checks run a
headless mpv with --ao=pcm into a file and decode that file again. No test opens
an audio device. Whether the TV decodes the stream (and keeps its signal while
paused) can only be checked with the TV (design 10.4).
"""
import os
from pathlib import Path
import struct
import subprocess

import pytest
from PySide6.QtCore import QSettings

from luxacris.config import executable
from luxacris.local_audio import ENCODE_FILTER
from test_local_integration import Player, app  # noqa: F401

pytestmark = pytest.mark.integration

RATE = 48000
EDL = '# mpv EDL v0\nvideo.y4m,0,10\n!new_stream\n!no_chapters\n!track_meta,lang=eng\n{audio}\n'
SYNC = b'\x72\xf8\x1f\x4e'   # IEC 61937 burst preamble Pa Pb (little endian)
# A source whose audio does not end within the night-mode test: 6 times the 10 s video and 5.1 FLAC.
LONG_TIMES = 6
LONG_S = 10 * LONG_TIMES
LONG_EDL = ('# mpv EDL v0\n' + 'video.y4m,0,10\n' * LONG_TIMES + '!new_stream\n!no_chapters\n!track_meta,lang=eng\n'
            + 's51.flac,0,10\n' * LONG_TIMES)


@pytest.fixture(scope='module')
def media(tmp_path_factory):
    from local_fixtures import mpv_encode, write_wav, write_y4m
    folder = tmp_path_factory.mktemp('ac3-media')
    write_y4m(folder / 'video.y4m', 10)
    paths = {'stereo.wav': write_wav(folder / 'stereo.wav', 10, 2),
             'mono.wav': write_wav(folder / 'mono.wav', 10, 1),
             's51_441.wav': write_wav(folder / 's51_441.wav', 10, 6, rate=44100)}
    s51, s71 = write_wav(folder / 's51.wav', 10, 6), write_wav(folder / 's71.wav', 10, 8)
    paths['s51.flac'] = mpv_encode(s51, folder / 's51.flac', 'flac', '5.1')
    paths['s71.flac'] = mpv_encode(s71, folder / 's71.flac', 'flac', '7.1')
    paths['s51.ac3'] = mpv_encode(s51, folder / 's51.ac3', 'ac3')
    for name in list(paths):
        edl = folder / (Path(name).stem + Path(name).suffix.replace('.', '_') + '.edl')
        edl.write_bytes(EDL.format(audio=name).encode('utf-8'))
        paths[name + '.edl'] = edl
    # The 5.1 FLAC and the video LONG_TIMES over (LONG_S): see test_live_switch_night_mode_order_and_release.
    paths['s51.flac.long.edl'] = folder / 's51_flac_long.edl'
    paths['s51.flac.long.edl'].write_bytes(LONG_EDL.encode('utf-8'))
    return paths


def saved(tmp_path, **values):
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    for key, value in values.items():
        settings.setValue(f'audio/{key}', value)
    settings.sync()


def out_params(window):
    return window.audio_state.get('audio-out-params') or {}


def labels(player):
    return [f.get('label') for f in player.query('af') or []]


def run_mpv(*args):
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    # --ao=null unless the caller names an output (the last --ao wins): no test opens an audio device
    result = subprocess.run([executable('mpv'), '--no-config', '--vo=null', '--ao=null', '--msg-level=all=error',
                             *map(str, args)],
                            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120,
                            stdin=subprocess.DEVNULL, creationflags=flags)
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def spdif_frames(path):
    """The AC3 frames inside an IEC 61937 stream (payload words are byte-swapped)."""
    data, frames = Path(path).read_bytes(), []
    i = data.find(SYNC)
    while i >= 0:
        size = struct.unpack_from('<H', data, i + 6)[0] // 8          # AC3: length in bits
        payload = data[i + 8:i + 8 + size + (size & 1)]
        frames.append(bytes(b for k in range(0, len(payload), 2) for b in (payload[k + 1], payload[k]))[:size])
        i = data.find(SYNC, i + 8 + size)
    return frames


def encode_to_file(source, target, *extra):
    run_mpv(source, '--ao=pcm', f'--ao-pcm-file={target}', '--ao-pcm-waveheader=no', f'--af={ENCODE_FILTER}', *extra)
    return target


def test_multichannel_pcm_goes_out_as_dolby_digital(app, media, tmp_path):
    saved(tmp_path, encode_ac3=True)
    player = Player(app, tmp_path, media['s51.flac.edl'])
    window = player.window
    try:
        player.loaded()
        # VERIFY: the AO takes the encoder's spdif output without --audio-spdif.
        player.wait(lambda: out_params(window).get('format') == 'spdif-ac3')
        assert player.query('audio-spdif') == '' and player.query('audio-exclusive') is True
        assert labels(player) == ['luxacris-ac3']
        assert player.query('audio-params')['channel-count'] == 6
        player.wait(lambda: window.audio_status()[0] == 'Dolby Digital')
        assert window.audio_status()[1] == 'Encoding FLAC 5.1 → Dolby Digital 5.1 · 640 kb/s'
        # VERIFY: A/V sync is kept (mpv times the encoder's output by its input).
        player.wait(lambda: window.position > 1.5)
        assert player.query('avsync') == pytest.approx(0, abs=0.05)
        assert not player.errors, player.errors
    finally:
        player.close()


@pytest.mark.parametrize('name, layout', [('stereo.wav', 'stereo'), ('mono.wav', 'mono')])
def test_stereo_and_mono_stay_pcm(app, media, tmp_path, name, layout):
    saved(tmp_path, encode_ac3=True)
    player = Player(app, tmp_path, media[name + '.edl'])
    window = player.window
    try:
        player.loaded()
        # VERIFY: minch=3 leaves fewer channels as PCM (the filter stays, passing them on).
        player.wait(lambda: out_params(window).get('format'))
        assert not out_params(window)['format'].startswith('spdif') and out_params(window)['channels'] == layout
        assert labels(player) == ['luxacris-ac3']
        player.wait(lambda: window.encode_status().startswith('Not used'))
        assert window.encode_status() == f'Not used · {layout} source'
        assert window.audio_status()[1].endswith('(nothing to encode)')
        assert not player.errors, player.errors
    finally:
        player.close()


def test_seven_one_and_44_1_khz_sources(app, media, tmp_path):
    saved(tmp_path, encode_ac3=True, channels='7.1')
    player = Player(app, tmp_path, media['s71.flac.edl'])
    window = player.window
    try:
        player.loaded()
        # VERIFY: 7.1 is encoded (folded into 5.1 by the encoder), whatever audio-channels says.
        player.wait(lambda: out_params(window).get('format') == 'spdif-ac3')
        assert player.query('audio-channels') == '7.1,5.1,stereo'
        player.wait(lambda: window.audio_status()[0] == 'Dolby Digital')
        assert window.encode_status() == 'Active · 7.1 → 5.1'
        window.open_path(media['s51_441.wav.edl'])
        player.loaded(media['s51_441.wav.edl'])
        # VERIFY: a 44.1 kHz source is resampled to 48 kHz for the encoder.
        player.wait(lambda: (window.audio_state.get('audio-params') or {}).get('samplerate') == 44100)
        player.wait(lambda: out_params(window).get('format') == 'spdif-ac3')
        assert out_params(window)['samplerate'] == 48000
        assert not player.errors, player.errors
    finally:
        player.close()
    # The bitstream itself: a real AC3 5.1 stream (decoded again from the spdif file).
    spdif = encode_to_file(media['s71.flac'], tmp_path / 's71.spdif')
    frames = spdif_frames(spdif)
    assert frames and all(f[:2] == b'\x0b\x77' for f in frames)
    assert {len(f) for f in frames} == {2560}                     # 640 kb/s at 48 kHz
    decoded = run_mpv(spdif, '--demuxer=lavf', '--demuxer-lavf-format=spdif', '--ao=null', '--length=0.5',
                      '--msg-level=all=error,cplayer=info').stdout
    assert '(ac3 6ch 48000 Hz 640 kbps)' in decoded and 'AO: [null] 48000Hz 5.1(side) 6ch' in decoded
    spdif441 = encode_to_file(media['s51_441.wav'], tmp_path / 's51_441.spdif')
    assert {len(f) for f in spdif_frames(spdif441)} == {2560}     # a 48 kHz frame size


def test_passthrough_bitstream_is_not_encoded(app, media, tmp_path):
    saved(tmp_path, encode_ac3=True, passthrough='ac3')
    player = Player(app, tmp_path, media['s51.ac3.edl'])
    window = player.window
    try:
        player.loaded()
        player.wait(lambda: out_params(window).get('format') == 'spdif-ac3')
        assert player.query('audio-params')['format'] == 'spdif-ac3'   # the decoder passes the bitstream
        player.wait(lambda: window.audio_status()[0] == 'Bitstream')
        assert window.audio_status()[1] == 'Bitstream · AC3 → default device · TV or receiver decodes'
        assert window.encode_status() == 'Not used · passthrough'
        assert not player.errors, player.errors
    finally:
        player.close()
    # VERIFY: the encoder passes the bitstream through byte for byte. It drops the
    # first frame (32 ms) when the chain starts; every other frame is the source's.
    source = media['s51.ac3'].read_bytes()
    plain = spdif_frames(encode_to_file(media['s51.ac3'], tmp_path / 'plain.spdif', '--audio-spdif=ac3', '--af='))
    through = spdif_frames(encode_to_file(media['s51.ac3'], tmp_path / 'through.spdif', '--audio-spdif=ac3'))
    assert b''.join(plain) == source
    assert len(through) == len(plain) - 1 and b''.join(through) == b''.join(plain[1:])


def test_live_switch_night_mode_order_and_release(app, media, tmp_path, monkeypatch):
    from luxacris.local_audio_extras import AudioExtrasFeature
    monkeypatch.setattr(AudioExtrasFeature, 'RELEASE_UNIT_MS', 10)    # "after 30 s" → 0.3 s
    saved(tmp_path, silence=True, release_paused=30)
    # Not the 10 s clip: after Play brings the released track back (at about 5 s), mpv's audio input reaches the
    # clip's end within 0.1 s, and when it has ended before the last step's rebuild (af remove, ao-reload), mpv
    # may open no output for the rest of the file (audio-out-params stays empty: no wait is long enough), as on the
    # 10 s clip, whose audio can end first (mpv's log: "[af] filter input EOF" before the ao-reload). This
    # source's audio runs on past the last step.
    player = Player(app, tmp_path, media['s51.flac.long.edl'])
    window = player.window
    feature = window.audio_extras
    try:
        player.loaded()
        player.wait(lambda: out_params(window).get('format') == 's16')
        # VERIFY: `af add` reopens the output as spdif by itself (no reselect).
        window.set_audio_setup(encode_ac3=True)
        player.wait(lambda: out_params(window).get('format') == 'spdif-ac3')
        assert not any(c[:2] == ('set_property', 'aid') for c in player.sent)
        # Night mode goes first (`af pre`): the compressor works on PCM before encoding.
        feature.set_receiver(night='light')
        player.wait(lambda: labels(player) == ['luxacris-night', 'luxacris-ac3'])
        assert all(f.get('enabled') for f in player.query('af'))
        assert feature.night_value() == 'Light'
        feature.set_receiver(night='strong')      # replaced in place, still first
        player.wait(lambda: player.query('af')[0]['params']['graph'].startswith('dynaudnorm'))
        assert labels(player) == ['luxacris-night', 'luxacris-ac3']
        # A rebuilt chain resyncs within a moment (dynaudnorm adds its look-ahead).
        player.wait(lambda: window.position > 2 and abs(player.query('avsync')) < 0.05)
        # VERIFY: release when paused (aid no) and Play bring the encoded output back;
        # keep-awake (audio-stream-silence) runs alongside.
        assert player.query('audio-stream-silence') is True
        window.toggle_pause()
        player.wait(lambda: feature.released)
        player.wait(lambda: player.query('current-ao') is None)
        window.toggle_pause()
        player.wait(lambda: not window.paused)
        player.wait(lambda: player.query('audio-out-params')['format'] == 'spdif-ac3')
        assert labels(player) == ['luxacris-night', 'luxacris-ac3']
        # Off again: PCM 5.1, night mode stays. Far from the audio's end (above), however slow the steps were.
        assert window.position < LONG_S - 20, window.position
        window.set_audio_setup(encode_ac3=False)
        player.wait(lambda: not str(out_params(window).get('format', 'spdif')).startswith('spdif'))
        assert labels(player) == ['luxacris-night'] and player.query('audio-exclusive') is False
        assert not player.errors, player.errors
    finally:
        player.close()


def test_encoder_latency_is_a_few_milliseconds(tmp_path):
    """A click at 1.000 s lands later after AC3 encoding and decoding than on the PCM path, by the
    encoder's delay: 254 samples (5.3 ms) measured, under 10 ms asserted."""
    rate, channels, at = RATE, 6, RATE
    samples = bytearray()
    for n in range(3 * rate):
        value = (12000 if (n // 12) % 2 == 0 else -12000) if at <= n < at + rate // 100 else 0
        samples += struct.pack('<h', value) * channels
    block = channels * 2
    guid = bytes.fromhex('0100000000001000800000aa00389b71')
    fmt = struct.pack('<HHIIHHHHI', 0xFFFE, channels, rate, rate * block, block, 16, 22, 16, 0x3F) + guid
    source = tmp_path / 'click.wav'
    source.write_bytes(b'RIFF' + struct.pack('<I', 4 + 8 + len(fmt) + 8 + len(samples)) + b'WAVE' + b'fmt '
                       + struct.pack('<I', len(fmt)) + fmt + b'data' + struct.pack('<I', len(samples)) + samples)

    def click(raw):
        data = Path(raw).read_bytes()
        return next(i // 4 for i in range(0, len(data) - 4, 4) if abs(struct.unpack_from('<h', data, i)[0]) > 2000)
    pcm = ('--ao=pcm', '--ao-pcm-waveheader=no', '--audio-format=s16', '--audio-channels=stereo')
    run_mpv(source, *pcm, f'--ao-pcm-file={tmp_path / "plain.raw"}')
    spdif = encode_to_file(source, tmp_path / 'click.spdif')
    run_mpv(spdif, '--demuxer=lavf', '--demuxer-lavf-format=spdif', *pcm, f'--ao-pcm-file={tmp_path / "ac3.raw"}')
    assert click(tmp_path / 'plain.raw') == at
    assert 0 < click(tmp_path / 'ac3.raw') - at < rate * 0.010
