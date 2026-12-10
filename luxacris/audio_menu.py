# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The sound choices both players share: Night mode, Maximum volume, Output device and Audio delay.

Their rows and pages as data, one definition that both players' gear menus render (SettingsMenu.fill_rows) and
the browser's in-page menu receives for the YouTube player (youtube_audio.page); and the settings both players keep
them under, one set for both (SHARED, settings_check.PlayerSettings). The store is the one owner of each choice: a
pick writes it, the rows read it, and a player holds only what it told mpv, applying the store's choice when it
sends mpv the sound's settings (a pick, a video's start). Kept apart: the volume itself and the Local Player's delay
for a file (its library record; a YouTube video has none). Night mode itself is one owner for both players
(NightMode).

A row's `change` is one choice: {'night': mode}, {'volumeMax': percent}, {'device': mpv's name}, {'delay': ms or
'reset'} (the output's delay) or {'fileDelay': ms or 'reset'} (the Local Player's file)."""
import json
import time

from .local_audio import (NIGHT_LABEL, NIGHT_MODES, OUTPUT_PATHS, UNAVAILABLE, load_setup, night_arguments,
                          night_filter, night_properties, path_delays, with_delay)
from .local_tone import not_used
from .picture_status import Reason

# The settings both players share (one set: settings_check.PlayerSettings, joined from the Local Player's).
NIGHT_KEY, VOLUME_KEY, DEVICE_KEY, DELAYS_KEY = 'audio/night', 'audio/volume_max', 'audio/device', 'audio/delays'
SHARED = (NIGHT_KEY, VOLUME_KEY, DEVICE_KEY, DELAYS_KEY)

VOLUME_MAX = (100, 130, 150, 200)            # %; 100 = unity gain (the default)
DEFAULT_VOLUME_MAX = 100
VOLUME_TITLE = 'Maximum volume'
VOLUME_TIP = ('The top of the volume slider. 100 % plays the sound as it is; above it the player amplifies it, '
              'which can distort loud passages.')

NIGHT_TITLE = 'Night mode'
NIGHT_NOTE = 'Evens out loud effects and quiet dialogue for late-night listening.'
BITSTREAM_ROW = 'By your receiver (bitstreaming)'
# Why Night mode does nothing where the video renderer does not run its filter (it refused it, or said it failed on
# the sound): the row's short form and tip, and the message on the picture
NIGHT_NOT_TAKEN = 'The video renderer did not take the night filter, so the sound plays as it is.'
NIGHT_NOT_RUN = Reason(f'{NIGHT_NOT_TAKEN} The Playback log says why.', 'Not used · not taken')
# mpv's word that the night filter failed on the sound (it then passes the sound through)
NIGHT_FAILED = f'Disabling filter {NIGHT_LABEL[1:]} because it has failed'
BITSTREAM_NOTE = (f"{BITSTREAM_ROW}: the player sends the sound untouched, so use the receiver's own night mode "
                  '(dynamic range compression).')

DEVICE_TITLE = 'Output device'
DEVICE_DEFAULT = 'System default'
# The in-page menu sits in YouTube's page, which can read it: it names no device.
DEVICE_CHOSEN = 'Chosen device'
DEVICE_PAGE_NOTE = ("Device names stay out of the web page. Choose a device in this extension's menu (its button in "
                    "the toolbar), in the player's own window or in the local player: one setting for both players.")

DELAY_TITLE = 'Audio delay'
DELAY_STEPS = (-50, -10, 10, 50)    # ms
DELAY_NOTE = ('Positive values play the sound later (use when the picture lags behind, for example on a TV with '
              'processing).')
# What the output delay is kept for: the Local Player's, then the YouTube player's (it always plays PCM).
PATHS_NOTE = ('The output delay is kept separately for PCM, Dolby Digital encoding and each passthrough format, and '
              'follows the one playing.')
PCM_NOTE = ('The output delay is kept for each device and sound format, one setting for both players; this player '
            'always plays PCM.')


def delay_text(seconds):
    """'+200 ms', '0 ms': a subtitle or audio delay as the menus and the OSD say it."""
    ms = round(seconds * 1000)
    return f'{ms:+d} ms' if ms else '0 ms'


def step_label(ms):
    """'+10 ms', '−50 ms' (a real minus sign)."""
    return f'{ms:+d} ms'.replace('-', '−')


def keys_text(earlier, later):
    """'Ctrl+− / Ctrl+=': the delay keys as the delay page names them."""
    return ' / '.join(key for key in (earlier, later) if key).replace('-', '−')


# ---------------------------------------------------------------- what is stored
def read_delays(value):
    """The output delays as stored ('device|path' -> seconds, local_audio.path_delays); unreadable: none."""
    try:
        return path_delays(json.loads(value or '{}'))
    except (TypeError, ValueError):
        return {}


def save_delay(settings, device, seconds, path):
    """Store this device and path's delay over the delays stored now, which the other player may have changed
    since this one read them; the delays stored after it."""
    delays = with_delay(read_delays(settings.value(DELAYS_KEY)), device, seconds, path)
    settings.setValue(DELAYS_KEY, json.dumps(delays))
    return delays


def read_volume_max(value):
    """A stored Maximum volume, or the default for one not offered."""
    try:
        value = int(float(value))
    except (TypeError, ValueError):
        return DEFAULT_VOLUME_MAX
    return value if value in VOLUME_MAX else DEFAULT_VOLUME_MAX


def chosen_device(settings):
    """The output device chosen ('auto' or mpv's name); one not offered (another version's) plays as System default,
    and stays stored."""
    return load_setup({'device': settings.value(DEVICE_KEY)}).device


def chosen_delays(settings):
    """The output delays chosen, by device and path (read_delays)."""
    return read_delays(settings.value(DELAYS_KEY))


# ---------------------------------------------------------------- Night mode
class NightMode:
    """Night mode in a player's window, one owner for both players. The choice is the store's (NIGHT_KEY: a pick
    writes it, the row reads it); this holds what mpv has: the filter entry in its chain (`given`) and the mode whose
    decoder options it was told (`told`), the entry it refused (left out until a pick), and whether it said the
    filter failed on this file's sound. The player says where the filter can run (`can_run`: the YouTube player always
    decodes; the Local Player on known PCM, never on a bitstream)."""

    def __init__(self, window):
        self.window = window
        self.given = ''         # the filter entry in mpv's chain ('' none)
        self.told = 'off'       # the mode whose decoder options mpv was told
        self.refused = ''       # the entry mpv refused: left out until a pick
        self.failed = False     # mpv said the filter failed on this file's sound (NIGHT_FAILED)

    def chosen(self):
        """The mode chosen; one not offered (another version's) plays as Off, and stays stored."""
        mode = self.window.settings.value(NIGHT_KEY)
        return mode if isinstance(mode, str) and mode in NIGHT_MODES else 'off'

    def _runs(self):
        """The mode mpv is to run: the chosen one, unless mpv refused its filter."""
        mode = self.chosen()
        return 'off' if self.refused and night_filter(mode) == self.refused else mode

    def arguments(self, can_run):
        """mpv's start arguments: the decoder options and, where the filter can run, the filter first in the chain
        (prepended: the Local Player's Dolby Digital encoder stays after it)."""
        self.told = self._runs()
        self.given = night_filter(self.told, not can_run)
        return [*night_arguments(self.told), *([f'--af-pre={self.given}'] if self.given else [])]

    def pick(self, mode, can_run):
        """A pick: stored, then applied; a filter mpv refused, or disabled on this file's sound, is asked for again.
        False for a mode not offered."""
        if mode not in NIGHT_MODES:
            return False
        self.window.settings.setValue(NIGHT_KEY, mode)
        self.refused = ''
        self.apply(can_run, again=self.failed)
        return True

    def apply(self, can_run, again=False):
        """mpv runs the chosen mode: its decoder options, and its filter where it can run (none elsewhere); `again`:
        given anew where mpv holds it (disabled on this file's sound; a labelled entry replaces it in place)."""
        mode, backend = self._runs(), self.window.backend
        if mode != self.told:
            for key, value in night_properties(mode).items():
                backend.set(key, value)
            self.told = mode
        wanted = night_filter(mode, not can_run)
        if wanted and (again or wanted != self.given):
            backend.command('af', 'pre', wanted)    # a labelled entry replaces ours in place
            self.given, self.failed = wanted, False
        elif not wanted and self.given:
            backend.command('af', 'remove', NIGHT_LABEL)
            self.given = ''

    def refuse(self):
        """mpv refused the filter it was given last and keeps the chain it had: the entry it may still hold of an
        earlier mode is taken out and the decoder options go back to none, so the sound plays as it is, as the row
        says, and Off has nothing left behind. True where Night mode is on (the player says why)."""
        if not self.given:
            return False        # refused after an Off took it out: nothing is left
        self.refused, self.given = self.given, ''
        self.window.backend.command('af', 'remove', NIGHT_LABEL)
        self.apply(False)       # the decoder options of none
        return self.chosen() != 'off'

    def heard(self, text):
        """A line of mpv's log: True where it says the filter failed on the sound (the row then says so)."""
        if self.given and not self.failed and NIGHT_FAILED in text:
            self.failed = True
            return True
        return False

    def file_started(self):
        """A file's chain is made anew: mpv's word on the filter is to come."""
        self.failed = False

    def reason(self):
        """Why the chosen mode does nothing, or None: mpv refused its filter, or said it failed on the sound."""
        mode = self.chosen()
        if mode != 'off' and (self.failed or self.refused and night_filter(mode) == self.refused):
            return NIGHT_NOT_RUN
        return None

    def value(self, no_sound=False, bitstream=False):
        """The Night mode row: the chosen mode, or why it does nothing (the receiver decodes a bitstream, the track
        has no sound now: the Local Player's)."""
        mode = self.chosen()
        if mode != 'off' and no_sound:
            return not_used('no sound')
        if bitstream:
            return BITSTREAM_ROW
        reason = self.reason()
        return reason.short if reason else NIGHT_MODES[mode]


def night_row(value, why=None):
    """The Audio page's Night mode row: `value` what it does now, its tooltip too, or why it does nothing (`why`,
    a picture_status.Reason) whole."""
    return {'kind': 'link', 'title': NIGHT_TITLE, 'value': value, 'page': 'night', 'glyph': 'weather-night',
            'tip': str(why or value)}


def night_rows(mode, bitstream=False):
    """The Night mode page: its note, the modes (a pick stays on the page) and, while the sound goes to a receiver
    as a bitstream (`bitstream`), why nothing runs."""
    rows = [{'kind': 'note', 'text': NIGHT_NOTE}]
    rows += [{'kind': 'choice', 'title': label, 'checked': mode == key, 'change': {'night': key}, 'next': 'night',
              'enabled': True} for key, label in NIGHT_MODES.items()]
    if bitstream:
        rows.append({'kind': 'note', 'text': BITSTREAM_NOTE})
    return rows


# ---------------------------------------------------------------- Maximum volume
def volume_slider(chosen, value, tip=VOLUME_TIP):
    """The Audio page's Maximum volume, a slider over its steps; `value` what is in effect (mpv's volume-max read
    back, or why it does nothing), `tip` its whole. A pick stays on the Audio page."""
    return {'kind': 'slider', 'title': VOLUME_TITLE, 'value': value, 'glyph': 'volume-high', 'tip': tip,
            'steps': [{'label': str(percent), 'title': f'{percent} %', 'checked': chosen == percent, 'enabled': True,
                       'tip': 'Default' if percent == DEFAULT_VOLUME_MAX else '', 'change': {'volumeMax': percent}}
                      for percent in VOLUME_MAX]}


# ---------------------------------------------------------------- Output device
class DefaultDevice:
    """The Windows default output's name in mpv's device list (what 'auto' opens), or None. Windows is asked again
    only after forget() (mpv reported another device list or output) or, `fresh` (a page is being built), when the
    last answer is older than SECONDS; a live re-check while a page is open never asks Windows by itself."""
    SECONDS = 2.0

    def __init__(self):
        self.read = None      # (read at, mpv's name of the device); None: read it again

    def name(self, devices, fresh=False):
        from . import local_audio_extras
        now = time.monotonic()
        if self.read is None or (fresh and now - self.read[0] > self.SECONDS):
            self.read = (now, local_audio_extras.default_output_device())
        device = self.read[1]
        return dict(devices).get(device) if device and device != 'auto' else None

    def forget(self):
        self.read = None


def device_short(name):
    """"HDMI TV (HDMI Audio)" → "HDMI TV"; pages list full names."""
    return name.split(' (')[0] if ' (' in name and not name.startswith('(') else name


def device_value(chosen, choices, default, named=True):
    """The Output device row: 'Default · HDMI TV' (`default`, the device 'auto' opens) or the chosen device;
    without names (`named` False, the in-page menu) 'Default' or 'Chosen device'. A chosen device not connected
    now reads as local_audio.device_choices names it, whole: nothing plays elsewhere in its place."""
    if chosen in ('', 'auto'):
        return f'Default · {device_short(default)}' if named and default else 'Default'
    label = dict(choices).get(chosen, chosen)
    if label == UNAVAILABLE:
        return label
    return device_short(label) if named else DEVICE_CHOSEN


def device_row(value, tip=''):
    return {'kind': 'link', 'title': DEVICE_TITLE, 'value': value, 'page': 'device', 'glyph': 'speaker', 'tip': tip}


def device_tip(chosen, choices, default):
    """The Output device row's tooltip: the device's whole name ('System default · HDMI TV (HDMI Audio)')."""
    if chosen in ('', 'auto'):
        return f'{DEVICE_DEFAULT} · {default}' if default else DEVICE_DEFAULT
    return dict(choices).get(chosen, chosen)


def device_rows(chosen, choices, default, named=True):
    """The Output device page: a choice per device (local_audio.device_choices), System default naming the device
    it opens (`default`); a pick returns to Audio. Without names (`named` False): a note on where to choose, System
    default, and the chosen device as device_value says it."""
    def choice(title, change, value=''):
        return {'kind': 'choice', 'title': title, 'value': value, 'checked': change is None or chosen == change,
                'change': change and {'device': change}, 'next': 'audio', 'enabled': True}
    if named:
        return [choice(label, name, device_short(default) if name == 'auto' and default else '')
                for name, label in choices]
    rows = [{'kind': 'note', 'text': DEVICE_PAGE_NOTE}, choice(DEVICE_DEFAULT, 'auto')]
    if chosen not in ('', 'auto'):
        rows.append(choice(device_value(chosen, choices, None, named=False), None))
    return rows


# ---------------------------------------------------------------- Audio delay
def delay_row(total):
    """The Audio page's Audio delay row: the delay mpv plays with (`total`)."""
    return {'kind': 'link', 'title': DELAY_TITLE, 'value': delay_text(total), 'page': 'delay',
            'glyph': 'timer-outline'}


def _steps(key, named=''):
    """The step rows of a delay section and its Reset; `named`: the rows' names in a second section ('File +10 ms',
    'File reset', so a pick keeps the focus there)."""
    rows = [(step_label(ms), ms) for ms in DELAY_STEPS] + [('Reset', 'reset')]
    return [{'kind': 'choice', 'title': title, 'checked': False, 'change': {key: change}, 'next': 'delay',
             'enabled': True, **({'name': f'{named} {title if change != "reset" else change}'} if named else {})}
            for title, change in rows]


def delay_rows(total, kept, output, device, keys='', file=None, file_keys='', motion=0.0, screen=0.0):
    """The Audio delay page: the total and what the output delay is kept for (`kept`: PATHS_NOTE, PCM_NOTE), the
    output's section (`output`: 'This output · PCM', its `device` delay, the delay keys where they move it) with its
    steps and Reset, the file's (`file`: its delay, or None without one) with its own, then the shares that keep
    the sound with the picture: Motion's (`motion`) and the display's (`screen`)."""
    rows = [{'kind': 'note', 'text': f'{delay_text(total)} in total. {DELAY_NOTE} {kept}'},
            {'kind': 'section', 'text': f'{output} · {delay_text(device)}' + (f' · {keys}' if keys else '')},
            *_steps('delay')]
    if file is not None:
        rows += [{'kind': 'section',
                  'text': f'This file · {delay_text(file)}' + (f' · {file_keys}' if file_keys else '')},
                 *_steps('fileDelay', 'File')]
    if motion:
        rows.append({'kind': 'section', 'text': f'Motion · {delay_text(motion)}, keeps the sound with the picture'})
    if screen:
        rows.append({'kind': 'section', 'text': f'Display · {delay_text(screen)}, keeps the sound with the picture'})
    return rows


def output_name(path):
    """An output path's name in the delay page ('PCM', 'AC3 passthrough'), '' when unknown."""
    return OUTPUT_PATHS.get(path, '')
