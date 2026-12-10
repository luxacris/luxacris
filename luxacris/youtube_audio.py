# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The YouTube player's audio tracks: each track YouTube offers for a video (its language, the original or a
dub), as yt-dlp lists it, the yt-dlp format choice that plays one, and the mpv track that plays it.

mpv's ytdl hook opens every format yt-dlp lists as a track of one file, titled with yt-dlp's `format` (its
all_formats, on in the player's mpv): every audio track of every language is in mpv's track list, so a pick
switches mpv's audio track (`aid`), with no reload. The Audio pages are one definition (rows) that the
YouTube window's gear menu and the browser's in-page menu both render: Audio, Track, and the sound choices it shares
with the Local Player (audio_menu), Night mode, Maximum volume (local_volume.VolumeFeature), Output device and Audio
delay, which its window's SoundFeature applies."""
from collections.abc import Mapping
import re

from . import local_volume
from .audio_menu import (DELAYS_KEY, DEVICE_KEY, NIGHT_KEY, PCM_NOTE, DefaultDevice, delay_row, delay_rows,
                         device_row, device_rows, device_tip, device_value, keys_text, night_row, night_rows,
                         output_name, save_delay, stored)
from .local_audio import (NIGHT_LABEL, NIGHT_MODES, ReceiverSetup, delay_for, delay_osd, device_choices,
                          night_filter, night_properties, receiver_arguments)
from .local_features import Feature
from .local_media import channel_label, codec_label
from .picture_status import Reason
from .subtitles import language_name

PAGES = ('audio', 'audio_track', 'night', 'device', 'delay')
TITLES = {'audio': 'Audio', 'audio_track': 'Track', 'night': 'Night mode', 'device': 'Output device',
          'delay': 'Audio delay'}
PARENTS = {'audio_track': 'audio', 'night': 'audio', 'device': 'audio', 'delay': 'audio'}
GLYPH = 'music-note-outline'
NO_TRACKS = 'No audio tracks'
# yt-dlp's name of a YouTube audio track: the language of YouTube's track ('en-US', 'zh-Hans', 'es-419'),
# '-desc' after it for a descriptive track. The browser's hand-off names the page's track the same way.
KEY = re.compile(r'[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,3}')
# mpv's names of the codecs yt-dlp names otherwise (the part of its acodec before a dot)
CODECS = {'mp4a': 'aac', 'ac-3': 'ac3', 'ec-3': 'eac3'}


def _title(item):
    """The title mpv's ytdl hook gives a format's track."""
    return item.get('format') or item.get('format_note') or ''


def _youtube_name(note):
    """YouTube's name of a track in a format's note ('English (US) original (default), medium, DRC'): the
    note up to its first ', ' outside brackets, without yt-dlp's ' (default)'."""
    depth = 0
    for index, char in enumerate(note):
        depth += {'(': 1, ')': -1}.get(char, 0)
        if depth == 0 and note.startswith(', ', index):
            note = note[:index]
            break
    return note.removesuffix(' (default)').strip()


def tracks(info):
    """YouTube's audio tracks of a video from yt-dlp's answer (its `formats`, worst first): the formats with
    sound alone, one track per `language` (the KEY of YouTube's track; '' where the video has one unnamed
    track), sorted by name. Each is {'key', 'name': YouTube's ('English (US) original', 'German'), else the
    language's, else '', 'stream': its best format's codec and channels ('Opus 2.0'), 'rate': that format's
    bitrate ('128 kb/s', or ''), 'titles': the mpv titles of its formats, the best first}."""
    groups = {}
    for item in reversed((info or {}).get('formats') or []):
        if not isinstance(item, dict) or item.get('vcodec') != 'none' or item.get('acodec') in (None, 'none'):
            continue
        key = item.get('language') or ''
        if not _title(item) or not isinstance(key, str) or key and not KEY.fullmatch(key):
            continue
        groups.setdefault(key, []).append(item)
    out = []
    for key, items in groups.items():
        best = items[0]
        codec = CODECS.get(str(best['acodec']).split('.')[0], str(best['acodec']).split('.')[0])
        stream = ' '.join(part for part in (codec_label({'codec': codec}),
                                            channel_label({'demux-channel-count': best.get('audio_channels')}))
                          if part)
        rate = best.get('abr') or best.get('tbr')
        name = ''
        if key:
            name = _youtube_name(str(best.get('format_note') or '')) or language_name(key)
        out.append({'key': key, 'name': name, 'stream': stream,
                    'rate': f'{round(rate)} kb/s' if rate else '',
                    'titles': [_title(item) for item in items]})
    return sorted(out, key=lambda track: (track['name'] or track['stream']).casefold())


def selector(language=None):
    """The audio part of the YouTube player's ytdl-format: the best format of the track `language` (a KEY),
    else of the track YouTube plays by default where that is not the original (yt-dlp's language preference
    5), else yt-dlp's best audio (it ranks the original first)."""
    if language and not KEY.fullmatch(language):
        raise ValueError(f'Not an audio track: {language!r}')
    choices = [f'bestaudio[language={language}]'] if language else []
    return '(' + '/'.join([*choices, 'bestaudio[language_preference=5]', 'bestaudio']) + ')'


def _selected(media_tracks):
    return next((t for t in media_tracks or () if t.get('type') == 'audio' and t.get('selected')), None)


def playing(p):
    """The track of p.audio_tracks that mpv plays (the one holding the title of mpv's selected audio track),
    or None."""
    current = _selected(p.media_tracks)
    title = current.get('title') if current else None
    return next((t for t in p.audio_tracks or () if title in t['titles']), None) if title else None


def mpv_id(track, media_tracks):
    """The id of the mpv track that plays `track`: its best format's that mpv lists, or None."""
    ids = {t.get('title'): t.get('id') for t in media_tracks or () if t.get('type') == 'audio'}
    return next((ids[title] for title in track['titles'] if title in ids), None)


def name(track):
    """A track as the Track row names it: YouTube's name, else its stream."""
    return track['name'] or track['stream']


def value(p):
    """The Audio and Track rows' value: the track playing, else mpv's audio stream ('AAC 2.0', a live video's),
    else None."""
    track = playing(p)
    if track is not None:
        return name(track)
    current = _selected(p.media_tracks)
    if current is None:
        return 'None'
    return ' '.join(part for part in (codec_label(current), channel_label(current)) if part) or 'Audio'


def main_row(p):
    """The main page's Audio row as (name, value, glyph, page)."""
    return TITLES['audio'], value(p), GLYPH, 'audio'


def rows(p, page, browser=False, fresh=False):
    """The rows of page `page` below its back row. Audio: `Now:` and what plays (the Playback info's audio
    line), the Track row, a note when the track asked for this video is not offered, then Night mode, Maximum
    volume, Output device and Audio delay. Track: a choice per track with its stream and bitrate, the playing one
    checked (a pick returns to Audio); without YouTube's tracks the stream playing alone (a live video's), else
    `No audio tracks`. Night mode, Output device and Audio delay: audio_menu's pages. For the `browser`'s in-page
    menu, which YouTube's page can read, no device is named; nor the delay keys, the browser's zoom there. `fresh`:
    a page being built (audio_menu.DefaultDevice)."""
    sound, named = p.sound, not browser
    if page == 'night':
        return night_rows(sound.night)
    if page == 'device':
        return device_rows(sound.device, sound.choices(), sound.default_name(fresh) if named else None, named)
    if page == 'delay':
        keys = keys_text(p.key_text('audio_earlier'), p.key_text('audio_later')) if named else ''
        output = f'{sound.device_value(named, fresh)} · {output_name(sound.PATH)}'
        return delay_rows(p.audio_delay(), PCM_NOTE, output, sound.device_delay(), keys, motion=p.motion_lag(),
                          screen=p.screen_lag())
    if page == 'audio':
        playing_now = _selected(p.media_tracks) is not None
        out = [{'kind': 'status', 'text': 'Now: ' + (p.audio_line() if playing_now else 'No audio track')},
               {'kind': 'link', 'title': TITLES['audio_track'], 'value': value(p), 'page': 'audio_track',
                'glyph': GLYPH}]
        asked = p.audio_language
        if asked and p.audio_tracks is not None and not any(t['key'] == asked for t in p.audio_tracks):
            track = language_name(asked) + (' descriptive' if asked.endswith('-desc') else '')
            out.append({'kind': 'note', 'tone': 'info',
                        'text': f'{track} is not offered for this video here: {value(p)} plays.'})
        return out + [night_row(sound.night_value(), sound.night_reason()), local_volume.feature_of(p).slider(),
                      device_row(sound.device_value(named, fresh), sound.device_name(fresh) if named else ''),
                      delay_row(p.audio_delay())]
    now = playing(p)
    if p.audio_tracks:
        return [{'kind': 'choice', 'title': name(track), 'checked': track is now, 'change': track['key'],
                 'next': 'audio', 'enabled': True,
                 'value': ' · '.join(part for part in ((track['stream'] if track['name'] else ''), track['rate'])
                                     if part)}
                for track in p.audio_tracks]
    current = value(p)
    if current != 'None':
        return [{'kind': 'choice', 'title': current, 'value': '', 'checked': True, 'change': None,
                 'next': 'audio', 'enabled': True}]
    return [{'kind': 'choice', 'title': NO_TRACKS, 'value': '', 'checked': False, 'change': None, 'next': 'audio',
             'enabled': False}]


def page(p, page_id):
    """Page `page_id` for the browser's in-page menu: {title, parent, action, rows}; 'action' is the browser
    action a row's `change` goes with. The Audio page also carries its main-page row ('value', 'glyph'), as
    the HDR output page does."""
    model = {'title': TITLES[page_id], 'parent': PARENTS.get(page_id, 'main'), 'action': 'audio',
             'rows': rows(p, page_id, browser=True)}
    if page_id == 'audio':
        model.update(value=value(p), glyph=GLYPH)
    return model


def change(p, change):
    """A pick on the Audio pages (a row's `change`), from the window's gear menu or the in-page menu: a track's key
    (select_audio_track), or one sound choice (audio_menu). False where it is no longer offered."""
    if isinstance(change, str):
        return p.select_audio_track(change)
    (key, value), = change.items()
    if key == 'volumeMax':
        local_volume.feature_of(p).change(change)
        return True
    return p.sound.change(key, value)


# Why Night mode does nothing where mpv does not run its filter: mpv's filter chain, read back, lacks it (refused), or
# mpv said it failed on the sound (NIGHT_FAILED, then it passes the sound through)
NIGHT_FAILED = f'Disabling filter {NIGHT_LABEL[1:]} because it has failed'
NIGHT_NOT_RUN = Reason('The video renderer did not take the night filter, so the sound plays as it is. The Playback '
                       'log says why.', 'Not used · not taken')


class SoundFeature(Feature):
    """The YouTube window's Night mode, Output device and Audio delay (its Maximum volume is
    local_volume.VolumeFeature): one set with the Local Player's (audio_menu.SHARED), read at the window's start and
    again as each video starts (the Local Player's change since). The player always decodes the sound (no
    passthrough or encoding), so Night mode always filters it, and its delay is the output device's for PCM, which
    the Local Player's PCM delay on that device is too. A YouTube video has no file record: the delay keys move the
    output's delay."""
    OBSERVE = ('audio-device-list', 'af')
    PATH = 'pcm'

    def __init__(self, window):
        super().__init__(window)
        self.night, self.device, self.delays = 'off', 'auto', {}
        self.night_on = ''          # the filter entry mpv was given ('' none)
        self.night_failed = False   # mpv said it failed on this file's sound (NIGHT_FAILED)
        self.readback = {}          # mpv's audio-device-list and af (its filter chain) as it reports them
        self.default = DefaultDevice()

    # -- settings
    def restore(self, settings):
        values = stored(settings)
        self.night = values.get(NIGHT_KEY, self.night)
        self.device = values.get(DEVICE_KEY, self.device)
        self.delays = values.get(DELAYS_KEY, self.delays)

    def arguments(self):
        self.night_on = night_filter(self.night)
        return [f'--audio-device={self.device}', *receiver_arguments(ReceiverSetup(night=self.night)),
                *([f'--af-pre={self.night_on}'] if self.night_on else [])]

    def event(self, message):
        event = message.get('event')
        if event == 'start-file':
            self.night_failed = False       # a new file's chain
            self.take(stored(self.settings))
        elif event == 'log-message' and NIGHT_FAILED in str(message.get('text') or ''):
            self.night_failed = True
            self._refresh_menu()

    def take(self, values):
        """The shared choices as stored (audio_menu.stored), the other player's changes since: applied, not saved
        again, without a message."""
        before = self.window.audio_delay()
        self.set_night(values.get(NIGHT_KEY, self.night), save=False)
        self.set_device(values.get(DEVICE_KEY, self.device), save=False)
        self.delays = values.get(DELAYS_KEY, self.delays)
        self._follow_delay(before)

    def change(self, key, value):
        """A pick of a sound choice (youtube_audio.change); False where it is no longer offered."""
        if key == 'night':
            self.set_night(value)
        elif key == 'device':
            if value not in dict(self.choices()):
                return False
            self.set_device(value)
        elif value == 'reset':
            self.set_delay(0.0)
        else:
            self.nudge_delay(value)
        return True

    # -- mpv
    def property(self, name, data):
        if name in self.OBSERVE:
            self.readback[name] = data
            if name == 'audio-device-list':     # Windows' default may have changed too
                self.default.forget()
            self._refresh_menu()

    def _refresh_menu(self):
        menu = getattr(self.window, 'settings_menu', None)
        if menu is not None:
            menu.refresh_status()

    # -- Night mode
    def set_night(self, mode, save=True):
        if mode not in NIGHT_MODES or mode == self.night:
            return
        self.night = mode
        for key, value in night_properties(mode).items():
            self.backend.set(key, value)
        wanted = night_filter(mode)
        if wanted:
            self.backend.command('af', 'pre', wanted)     # a labelled entry replaces ours in place
        elif self.night_on:
            self.backend.command('af', 'remove', NIGHT_LABEL)
        self.night_on, self.night_failed = wanted, False
        # The chain mpv reported is the one before: asked again, the reply comes after the command's (refused, the
        # chain stays as it was, and mpv reports no change)
        self.readback.pop('af', None)
        self.window.query('af', lambda chain: self.property('af', chain))
        if save:
            self.settings.setValue(NIGHT_KEY, mode)
            self.window.show_text(f'Night mode: {NIGHT_MODES[mode]}')

    def night_reason(self):
        """Why Night mode does nothing, or None: mpv said its filter failed on this file's sound, or mpv's filter
        chain as it reports it holds no running filter of ours (until it reports, nothing is said)."""
        chain = self.readback.get('af')
        if self.night != 'off' and (self.night_failed or isinstance(chain, list) and not any(
                isinstance(entry, Mapping) and entry.get('label') == NIGHT_LABEL[1:]
                and entry.get('enabled', True) is not False for entry in chain)):
            return NIGHT_NOT_RUN
        return None

    def night_value(self):
        """The Night mode row: the mode, or why it does nothing (night_reason, its short form)."""
        reason = self.night_reason()
        return reason.short if reason else NIGHT_MODES[self.night]

    # -- Output device
    def choices(self):
        """[(mpv's name, label)] of the devices (local_audio.device_choices)."""
        return device_choices(self.readback.get('audio-device-list'), self.device)

    def default_name(self, fresh=False):
        """The name of the device 'auto' opens (audio_menu.DefaultDevice; `fresh`: a page being built)."""
        return self.default.name(self.choices(), fresh)

    def device_value(self, named=True, fresh=False):
        return device_value(self.device, self.choices(), self.default_name(fresh) if named else None, named)

    def device_name(self, fresh=False):
        """The Output device row's tooltip: the device's whole name."""
        return device_tip(self.device, self.choices(), self.default_name(fresh))

    def set_device(self, device, save=True):
        """Play on `device` ('auto' or mpv's name), the next video too; the output reopens on it."""
        if device == self.device:
            return
        before = self.window.audio_delay()
        self.device = device
        if save:
            self.settings.setValue(DEVICE_KEY, device)
        self.backend.set('audio-device', device)
        if self.window.loaded:
            self.backend.command('ao-reload')
        self._follow_delay(before)          # this device's delay

    # -- Audio delay
    def device_delay(self):
        """The output's delay: the device's for PCM (local_audio.delay_for)."""
        return delay_for(self.delays, self.device, self.PATH)

    def set_delay(self, seconds):
        self.delays = save_delay(self.settings, self.device, seconds, self.PATH)
        self.backend.set('audio-delay', self.window.audio_delay())
        self.window.show_text(delay_osd(self.device_delay(), 0.0, path=self.PATH))

    def nudge_delay(self, ms):
        """+10 ms, −50 ms… (the page's steps, Ctrl+= / Ctrl+-)."""
        self.set_delay(self.device_delay() + ms / 1000)

    def _follow_delay(self, before):
        if self.window.audio_delay() != before:
            self.backend.set('audio-delay', self.window.audio_delay())
