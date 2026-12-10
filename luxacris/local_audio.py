# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Pure audio-output model for the local player: settings, mpv mapping and status text."""
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass

from .local_media import channel_label, codec_label
from .picture_status import Reason


PASSTHROUGH = {'ac3': 'Dolby Digital (AC3)', 'eac3': 'Dolby Digital Plus (E-AC3)', 'dts': 'DTS',
               'dts-hd': 'DTS-HD MA / DTS:X', 'truehd': 'Dolby TrueHD / Atmos'}
CHANNELS = {'auto-safe': 'Windows speaker setup', 'auto': 'Everything the device accepts',
            'stereo': 'Stereo', '5.1': '5.1 surround', '7.1': '7.1 surround'}
# A single layout would pad a stereo source to 5.1; mpv recommends a whitelist.
CHANNEL_VALUES = {'5.1': '5.1,stereo', '7.1': '7.1,5.1,stereo'}
MAX_DELAY = 2.0
RELOAD_PROPERTIES = ('audio-device', 'audio-exclusive', 'audio-channels')
# Windows' shared mixer only takes its own speaker setup (often stereo for a TV,
# then mpv falls back to stereo: checked with mpv 0.41's wasapi), so a layout the
# user picks, or the device's maximum, can only be opened exclusively.
EXCLUSIVE_CHANNELS = ('auto', '5.1', '7.1')
# Dolby Digital encoding (design 10.4), for TVs that mishandle multichannel PCM:
# a labelled filter at the end of the af chain (night mode goes before it with
# `af pre`, so the compressor works on PCM). Checked in mpv 0.41: lavcac3enc
# encodes sources of 3+ channels (minch) and leaves stereo/mono as PCM, folds
# 7.1 into 5.1 itself, resamples to 48 kHz, and passes a passthrough bitstream
# through untouched; the AO takes its spdif output without audio-spdif.
ENCODE_LABEL = '@luxacris-ac3'
ENCODE_KBPS = 640
ENCODE_MIN_CHANNELS = 3
ENCODE_FILTER = f'{ENCODE_LABEL}:lavcac3enc=bitrate={ENCODE_KBPS}:minch={ENCODE_MIN_CHANNELS}'
ENCODE_NAME = 'Dolby Digital'
# Who decodes a bitstream: the overlay's Audio line and the Speaker layout row say it alike.
RECEIVER_DECODES = 'TV or receiver decodes'


@dataclass(frozen=True)
class AudioSetup:
    device: str = 'auto'
    passthrough: tuple = ()
    channels: str = 'auto-safe'
    exclusive: bool = False
    encode_ac3: bool = False

    @property
    def exclusive_reason(self):
        """Why exclusive mode is on whatever the switch says, as its greyed row says it (a Reason, design 10 R6;
        '' when it is not forced): passthrough (HBR for TrueHD/DTS-HD MA), Dolby Digital encoding (WASAPI
        sends a bitstream only exclusively) or a chosen speaker layout."""
        cause, short = (('passthrough', 'Required for passthrough') if self.passthrough else
                        ('Dolby Digital encoding', 'Required for Dolby Digital') if self.encode_ac3 else
                        ('speaker layout', 'Required for the speaker layout') if self.channels in EXCLUSIVE_CHANNELS
                        else ('', ''))
        if not cause:
            return ''
        return Reason(f'Required by the {cause}: other apps are silent while the player plays.', short)

    @property
    def exclusive_mode(self):
        return bool(self.exclusive or self.exclusive_reason)


def _codecs(codecs):
    if isinstance(codecs, str):
        codecs = codecs.split(',')
    wanted = {str(c).strip().lower() for c in (codecs or ()) if isinstance(c, str)}
    return tuple(code for code in PASSTHROUGH if code in wanted)


def spdif_value(codecs):
    """Comma list in canonical PASSTHROUGH order; '' when none."""
    return ','.join(_codecs(codecs))


def audio_properties(setup):
    return {'audio-device': setup.device or 'auto',
            'audio-spdif': spdif_value(setup.passthrough),
            'audio-exclusive': setup.exclusive_mode,
            'audio-channels': CHANNEL_VALUES.get(setup.channels, setup.channels)}


def _seconds(value):
    return format(round(float(value), 3), 'g')


def audio_arguments(setup, delay=0.0):
    props = audio_properties(setup)
    arguments = [f"--audio-device={props['audio-device']}"]
    if props['audio-spdif']:
        arguments.append(f"--audio-spdif={props['audio-spdif']}")
    arguments += [f"--audio-exclusive={'yes' if props['audio-exclusive'] else 'no'}",
                  f"--audio-channels={props['audio-channels']}",
                  f'--audio-delay={_seconds(_clamp(delay))}']
    if setup.encode_ac3:
        # Appended (not --af=), so night mode's --af-pre keeps its place before it.
        arguments.append(f'--af-append={ENCODE_FILTER}')
    return arguments


def encoder_command(old, new):
    """The mpv command that switches Dolby Digital encoding, or None. The af
    change rebuilds the chain and reopens the AO in the new format by itself
    (checked in mpv 0.41: no ao-reload or reselect needed); the exclusive mode
    it forces comes through reload_plan's 'ao-reload'."""
    if old.encode_ac3 == new.encode_ac3:
        return None
    return ('af', 'add', ENCODE_FILTER) if new.encode_ac3 else ('af', 'remove', ENCODE_LABEL)


def reload_plan(old, new):
    """(changed properties, action). A passthrough change needs the track reselected
    ('reselect', which also applies every other change); device, exclusive mode and
    speakers need an 'ao-reload'; nothing else (e.g. delay) needs anything.
    Dolby Digital encoding is a filter, not a property: see encoder_command."""
    before, after = audio_properties(old), audio_properties(new)
    changed = {key: value for key, value in after.items() if before[key] != value}
    if 'audio-spdif' in changed:
        return changed, 'reselect'
    if any(key in changed for key in RELOAD_PROPERTIES):
        return changed, 'ao-reload'
    return changed, None


def is_bitstreaming(out_params):
    return isinstance(out_params, Mapping) and str(out_params.get('format') or '').startswith('spdif-')


# ---------------------------------------------------------------- status

SPDIF_NAMES = {'ac3': 'AC3', 'eac3': 'E-AC3', 'dts': 'DTS', 'dtshd': 'DTS-HD', 'dts-hd': 'DTS-HD',
               'truehd': 'TrueHD', 'aac': 'AAC', 'mp3': 'MP3'}
PASSTHROUGH_FOR = {'ac3': {'ac3'}, 'eac3': {'eac3'}, 'truehd': {'truehd'}, 'mlp': {'truehd'},
                   'dts': {'dts', 'dts-hd'}, 'dca': {'dts', 'dts-hd'}}


def _count(params, key='channel-count'):
    count = params.get(key) if isinstance(params, Mapping) else None
    return count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 0


def _layout(params):
    if not isinstance(params, Mapping):
        return ''
    for key in ('hr-channels', 'channels'):
        label = channel_label({'demux-channels': params.get(key)})
        if label:
            return label
    return channel_label({'demux-channel-count': _count(params)})


def output_layout(params):
    """The PCM layout mpv sends (audio-out-params), e.g. '5.1'; '' when unknown."""
    return _layout(params) if _count(params) or isinstance(params, Mapping) and params.get('channels') else ''


def _rate(params):
    rate = params.get('samplerate') if isinstance(params, Mapping) else None
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or rate <= 0:
        return ''
    return f'{rate / 1000:.1f}'.removesuffix('.0') + ' kHz'


# The status of a track whose output did not open (both players)
NO_OUTPUT = ('No output', 'No audio output (see the Playback log)')


def audio_status(state, setup):
    """(short, long) status, e.g. ('Bitstream', 'Bitstream · TrueHD Atmos → default device ·
    TV or receiver decodes'): a bitstream names the output device it goes to, as PCM
    does (the chosen HDMI device when known), and that the TV or receiver decodes it."""
    state = state if isinstance(state, Mapping) else {}
    track = state.get('track')
    if not isinstance(track, Mapping) or not track:
        return 'No audio', 'No audio track'
    raw = str(track.get('codec') or state.get('audio-codec-name') or '').lower()
    codec = codec_label({**track, 'codec': raw}) or 'audio'
    if state.get('switching'):
        # another track or output setup was chosen, or a released track comes back, and its
        # decoder and output have not reported yet: mpv's output state is the one before it
        return 'Starting…', f'Starting {codec} output…'
    if state.get('no_sound'):
        return 'No sound', 'This track has no sound at this point'
    if not state.get('current-ao'):
        return NO_OUTPUT
    out = state.get('audio-out-params')
    decoded = state.get('audio-params')
    if not isinstance(out, Mapping) or not out.get('format'):
        return 'Starting…', f'Starting {codec} output…'
    device = str(state.get('device_label') or '').strip()
    if is_encoding(out, decoded, raw, setup):
        source = _layout(decoded) or channel_label(track)
        target = encoded_layout(decoded, track)
        text = (f"Encoding {codec}{' ' + source if source else ''} → {ENCODE_NAME} {target} · {ENCODE_KBPS} kb/s"
                + (' (downmix)' if source and source != target else '') + (f' · {device}' if device else ''))
        return ENCODE_NAME, text
    if is_bitstreaming(out):
        kind = str(out['format'])[len('spdif-'):].replace('dtshd', 'dts-hd')
        if kind == 'dts' and re.match(r'DTS(-HD|:X)', codec):
            name = 'DTS core'
        elif kind in PASSTHROUGH_FOR.get(raw, ()):
            name = codec
        else:
            name = SPDIF_NAMES.get(kind, kind.upper())
        # '→' names the output device, as the PCM line does; what decodes the bitstream is
        # whatever sits behind it, worded as the Speaker layout row does
        return 'Bitstream', f'Bitstream · {name} → {device or "default device"} · {RECEIVER_DECODES}'
    out_layout = _layout(out) or 'audio'
    short = f'PCM {out_layout}'
    if passes_codec(raw, setup):
        return short, f'Passthrough not accepted by device · decoding to PCM {out_layout}'
    source = _layout(decoded) or channel_label(track)
    source_count = _count(decoded) or track.get('demux-channel-count') or 0
    downmix = isinstance(source_count, int) and 0 < _count(out) < source_count
    rate = _rate(out)
    if codec == 'PCM' and source in ('', out_layout):
        text = f'PCM {out_layout}'   # nothing decoded or remixed
    else:
        verb = '' if codec == 'PCM' else 'Decoding '
        text = f"{verb}{codec}{' ' + source if source else ''} → PCM {out_layout}"
    text += (f' · {rate}' if rate else '') + (' (downmix)' if downmix else '')
    if setup.encode_ac3 and not _encoder_can_take(_count(decoded) or _count(out)):
        text += ' (nothing to encode)'   # lavcac3enc leaves stereo and mono as PCM
    return short, text


def passes_codec(codec, setup):
    """The receiver is enabled for this track's codec."""
    return bool(PASSTHROUGH_FOR.get(str(codec or '').lower(), set()) & set(_codecs(setup.passthrough)))


def _encoder_can_take(count):
    return not count or count >= ENCODE_MIN_CHANNELS


def can_bitstream(setup, track=None):
    """Could this track leave as a bitstream? Before the track is known either enabled path can do so."""
    if track is None:
        return bool(setup.encode_ac3 or _codecs(setup.passthrough))
    return (passes_codec(track.get('codec'), setup)
            or setup.encode_ac3 and _encoder_can_take(_count(track, 'demux-channel-count')))


def is_encoding(out, decoded, codec, setup):
    """The output is our encoder's AC3, not a passthrough bitstream: the
    decoder's output (audio-params) is PCM; before it is known, whether
    passthrough covers the codec decides."""
    if not setup.encode_ac3 or not isinstance(out, Mapping) or out.get('format') != 'spdif-ac3':
        return False
    if isinstance(decoded, Mapping) and decoded.get('format'):
        return not is_bitstreaming(decoded)
    return not passes_codec(codec, setup)


def encoded_layout(decoded, track=None):
    """The layout the encoder makes: the source's, 7.1 folded into 5.1 (AC3 has
    at most 5.1)."""
    count = _count(decoded) or (track or {}).get('demux-channel-count') or 0
    if isinstance(count, int) and count > 6:
        return '5.1'
    return _layout(decoded) or channel_label(track or {}) or '5.1'


def encode_value(state, setup):
    """The 'Encode to Dolby Digital' row (design 10 R1/R2): '' while off or
    before this file's output is known (the switch shows the setting);
    'Active · 5.1' / 'Active · 7.1 → 5.1' while encoding; 'Not used · stereo
    source' (or mono source, passthrough) where it does nothing."""
    def not_used(reason):    # local_tone.not_used's form; this module stays free of Qt
        return f'Not used · {reason}'
    state = state if isinstance(state, Mapping) else {}
    track = state.get('track')
    if not setup.encode_ac3 or not isinstance(track, Mapping) or not track:
        return ''
    if state.get('no_sound'):
        return not_used('no sound')
    out, decoded = state.get('audio-out-params'), state.get('audio-params')
    if not state.get('current-ao') or not isinstance(out, Mapping) or not out.get('format'):
        return ''
    raw = str(track.get('codec') or state.get('audio-codec-name') or '').lower()
    if is_encoding(out, decoded, raw, setup):
        source, target = _layout(decoded) or channel_label(track), encoded_layout(decoded, track)
        return f'Active · {source} → {target}' if source and source != target else f'Active · {target}'
    if is_bitstreaming(out):
        return not_used('passthrough')
    count = _count(decoded) or _count(out)
    if not _encoder_can_take(count):
        return not_used('mono source' if count == 1 else 'stereo source')
    return ''


# ---------------------------------------------------------------- devices and delay

def is_wasapi_device(name):
    return isinstance(name, str) and name.startswith('wasapi/') and len(name) > len('wasapi/')


UNAVAILABLE = 'Saved device (unavailable)'


def device_choices(device_list, saved):
    """[(name, label)]: 'auto' first, then mpv's WASAPI devices (passthrough and exclusive
    mode only work there; e.g. 'openal/…' is left out); a saved WASAPI device that is not
    connected right now stays selectable as UNAVAILABLE."""
    choices = [('auto', 'System default')]
    for device in device_list if isinstance(device_list, list) else []:
        if not isinstance(device, Mapping):
            continue
        name = device.get('name')
        if not is_wasapi_device(name) or any(name == n for n, _ in choices):
            continue
        description = device.get('description')
        choices.append((name, description if isinstance(description, str) and description else name))
    if is_wasapi_device(saved) and all(saved != n for n, _ in choices):
        choices.append((saved, UNAVAILABLE))
    return choices


def _clamp(seconds):
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(seconds):
        return 0.0
    return round(min(MAX_DELAY, max(-MAX_DELAY, seconds)), 3)


# A TV or receiver takes a different time for each signal it gets (PCM, a
# Dolby Digital it decodes, an Atmos bitstream...), so the delay is kept per
# device and output path: 'device|path'. Every path starts at 0; one path's
# delay says nothing about another's. A key that is not 'device|path' is
# ignored when the settings are read (path_delays).
OUTPUT_PATHS = {'pcm': 'PCM', 'encode': 'Dolby Digital encoding', 'ac3': 'AC3 passthrough',
                'eac3': 'E-AC3 passthrough', 'truehd': 'TrueHD passthrough', 'dts': 'DTS passthrough',
                'dts-hd': 'DTS-HD passthrough'}


def output_path(state, setup):
    """The output path of the playing track (an OUTPUT_PATHS key), '' while unknown."""
    state = state if isinstance(state, Mapping) else {}
    track, out = state.get('track'), state.get('audio-out-params')
    if not isinstance(track, Mapping) or not track or not state.get('current-ao'):
        return ''
    if not isinstance(out, Mapping) or not out.get('format'):
        return ''
    raw = str(track.get('codec') or state.get('audio-codec-name') or '').lower()
    if is_encoding(out, state.get('audio-params'), raw, setup):
        return 'encode'
    if is_bitstreaming(out):
        kind = str(out['format'])[len('spdif-'):].replace('dtshd', 'dts-hd')
        return kind if kind in OUTPUT_PATHS else ''
    return 'pcm'


def receiver_decodes(path):
    """The output path (output_path) is a bitstream the TV or receiver decodes: a passthrough, not PCM and
    not the Dolby Digital encoder's output (Night mode and ReplayGain reach the PCM before the encoder)."""
    return path in OUTPUT_PATHS and path not in ('pcm', 'encode')


def _delay_key(device, path=''):
    device = device or 'auto'
    return f'{device}|{path}' if path in OUTPUT_PATHS else device


def delay_for(delays, device, path=''):
    """Stored audio delay (seconds) for an output device and path; 0 when never set."""
    if not isinstance(delays, Mapping):
        return 0.0
    return _clamp(delays.get(_delay_key(device, path), 0.0))


def with_delay(delays, device, seconds, path=''):
    """Copy of ``delays`` with this device and path's delay, clamped to ±2 s
    in 1 ms steps; 0 (the default) is not stored."""
    result = {str(k): _clamp(v) for k, v in (delays.items() if isinstance(delays, Mapping) else ()) if _clamp(v)}
    seconds = _clamp(seconds)
    key = _delay_key(device, path)
    if seconds:
        result[key] = seconds
    else:
        result.pop(key, None)
    return result


def path_delays(delays):
    """The stored delays that belong to an output path ('device|path'), clamped;
    anything else is dropped."""
    if not isinstance(delays, Mapping):
        return {}
    kept = {}
    for key, value in delays.items():
        device, _, path = key.rpartition('|') if isinstance(key, str) else ('', '', '')
        if device and path in OUTPUT_PATHS and _clamp(value):
            kept[key] = _clamp(value)
    return kept


# ---------------------------------------------------------------- settings

def _flag(value):
    if isinstance(value, str):
        return value.strip().lower() in ('true', '1', 'yes', 'on')
    return bool(value) if isinstance(value, (bool, int)) else False


def load_setup(values):
    """AudioSetup from QSettings-style values: string booleans, a single string (or a
    comma list) instead of a list, missing keys; unknown codecs/layouts are ignored and
    a device that is not 'wasapi/…' becomes 'auto'."""
    values = values if isinstance(values, Mapping) else {}
    device = values.get('device')
    channels = values.get('channels')
    passthrough = values.get('passthrough')
    if not isinstance(passthrough, (str, list, tuple)):
        passthrough = ()
    device = device.strip() if isinstance(device, str) else ''
    device = device if is_wasapi_device(device) else 'auto'
    if not isinstance(channels, str) or channels not in CHANNELS:
        channels = 'auto-safe'
    return AudioSetup(device=device or 'auto', passthrough=_codecs(passthrough),
                      channels=channels, exclusive=_flag(values.get('exclusive')),
                      encode_ac3=_flag(values.get('encode_ac3')))


SETUP_KEYS = ('device', 'passthrough', 'channels', 'exclusive', 'encode_ac3')   # under audio/


def dump_setup(setup):
    """Plain values that survive QSettings (INI and registry) round trips."""
    return {'device': setup.device or 'auto', 'passthrough': spdif_value(setup.passthrough),
            'channels': setup.channels, 'exclusive': bool(setup.exclusive), 'encode_ac3': bool(setup.encode_ac3)}


# ---------------------------------------------------------------- receiver, night mode, per-file delay
# Design 9.2 WP-B; the feature itself is local_audio_extras.AudioExtrasFeature.

WAIT_OPEN = {0.0: 'Off', 0.5: '0.5 s', 1.0: '1 s', 2.0: '2 s'}
RELEASE_AFTER = {0: 'Keep', 30: 'After 30 s', 300: 'After 5 min'}
NIGHT_MODES = {'off': 'Off', 'light': 'Light', 'strong': 'Strong'}
NIGHT_LABEL = '@luxacris-night'
# ffmpeg reads "dB" suffixes (av_strtod), so the levels stay readable (checked
# in mpv 0.41). dynaudnorm lifts quiet dialogue, acompressor then tames the
# peaks; mpv keeps A/V sync through the graph's timestamps (avsync stays ~0).
NIGHT_GRAPHS = {
    'light': 'acompressor=threshold=-24dB:ratio=3:attack=10:release=250:makeup=6dB',
    'strong': 'dynaudnorm=f=150:g=15:p=0.9:m=8,'
              'acompressor=threshold=-30dB:ratio=6:attack=5:release=200:makeup=9dB',
}
# Decoder side: the AC3/E-AC3 stream's own dynamic range compression and a
# downmix that cannot clip. Both only affect decoding (never a bitstream) and
# apply when a decoder starts (the next file or track).
NIGHT_DRC = {'off': 0.0, 'light': 1.0, 'strong': 2.0}
RELEASED = ('Released', 'Audio device released (paused)')


@dataclass(frozen=True)
class ReceiverSetup:
    silence: bool = False      # --audio-stream-silence: the receiver stays locked
    wait_open: float = 0.0     # --audio-wait-open: a wait after opening the device (silence with `silence`)
    release_after: int = 0     # release the exclusive device after a pause this long; 0 keeps it


def load_receiver(values):
    """ReceiverSetup from QSettings-style values (strings, missing keys);
    values that are not one of the offered choices fall back to the default."""
    values = values if isinstance(values, Mapping) else {}

    def choice(key, choices, default):
        try:
            value = float(values.get(key))
        except (TypeError, ValueError):
            return default
        return next((c for c in choices if abs(c - value) < 1e-6), default)
    return ReceiverSetup(silence=_flag(values.get('silence')), wait_open=choice('wait_open', WAIT_OPEN, 0.0),
                         release_after=int(choice('release_paused', RELEASE_AFTER, 0)))


def dump_receiver(setup):
    """{key under audio/: value}; the keys are WP-B's reserved settings."""
    return {'silence': bool(setup.silence), 'wait_open': float(setup.wait_open),
            'release_paused': int(setup.release_after)}


def receiver_properties(setup):
    """Keep-awake properties (both need an ao-reload to apply)."""
    return {'audio-stream-silence': bool(setup.silence), 'audio-wait-open': float(setup.wait_open)}


def night_properties(mode):
    """Decoder-side night properties; every key present so Off resets them."""
    return {'ad-lavc-ac3drc': NIGHT_DRC.get(mode, 0.0), 'audio-normalize-downmix': mode in NIGHT_GRAPHS}


def receiver_arguments(setup):
    """mpv start arguments; only what differs from mpv's defaults."""
    arguments = []
    if setup.silence:
        arguments.append('--audio-stream-silence=yes')
    if setup.wait_open:
        arguments.append(f'--audio-wait-open={_seconds(setup.wait_open)}')
    return arguments


def night_arguments(mode):
    """Night mode's decoder options as mpv start arguments; only what differs from mpv's defaults."""
    if mode not in NIGHT_GRAPHS:
        return []
    return [f'--ad-lavc-ac3drc={_seconds(NIGHT_DRC[mode])}', '--audio-normalize-downmix=yes']


def reopen(aid, track):
    """The mpv command that reopens a playing file's sound on the output device set now (both players): an ao-reload
    where a track plays (`aid`, mpv's); where mpv dropped the track because its output did not open (ao-reload then
    does nothing), the viewer's track (`track`: an mpv id, or 'auto' for mpv's own choice) selected again; None
    without one."""
    if isinstance(aid, int) and not isinstance(aid, bool):
        return ('ao-reload',)
    return None if track is None else ('set_property', 'aid', track)


def output_dropped(aid, tracks):
    """mpv dropped the file's audio track: none is selected (`aid`, mpv's) where the file has one (`tracks`, mpv's
    track list). Neither player offers a track off, so its output did not open (both players)."""
    return aid is False and any(isinstance(t, Mapping) and t.get('type') == 'audio' for t in tracks or ())


def night_filter(mode, bitstreaming=False):
    """The labelled entry for `af pre` (first in the chain, before the Dolby
    Digital encoder), or '' when none applies: a bitstream
    cannot be filtered (mpv fails and disables the filter) and the receiver
    has its own night mode."""
    graph = NIGHT_GRAPHS.get(mode)
    return f'{NIGHT_LABEL}:lavfi=[{graph}]' if graph and not bitstreaming else ''


def clamp_delay(seconds):
    """±2 s in 1 ms steps; anything unreadable is 0."""
    return _clamp(seconds)


def _ms(seconds):
    ms = round(seconds * 1000)
    return f'{ms:+d}' if ms else '0'


def delay_osd(device, offset, breakdown=None, path=''):
    """'Audio delay +40 ms (file +20 · device +20) · PCM'. The parts are shown
    when the file has an offset, or when ``breakdown`` asks (a file nudge back
    to 0); the output path the device's delay belongs to, when known."""
    total = round(device + offset, 3)
    text = f'Audio delay {_ms(total)} ms'
    if bool(round(offset * 1000)) if breakdown is None else breakdown:
        text += f' (file {_ms(offset)} · device {_ms(device)})'
    return text + (f' · {OUTPUT_PATHS[path]}' if path in OUTPUT_PATHS else '')
