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
import re

from . import local_volume
from .audio_menu import (DEVICE_KEY, NIGHT_NOT_TAKEN, PCM_NOTE, DefaultDevice, NightMode, chosen_delays,
                         chosen_device, delay_row, delay_rows, device_row, device_rows, device_tip, device_value,
                         keys_text, night_row, night_rows, output_name, save_delay)
from .local_audio import (NIGHT_LABEL, NIGHT_MODES, NO_OUTPUT, delay_for, delay_osd, device_choices, output_dropped,
                          reopen)
from .local_features import Feature
from .local_media import channel_label, codec_label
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
    """The Audio and Track rows' value: the track playing, else mpv's audio stream ('AAC 2.0', a live video's), else
    why none plays: its output did not open, or none is selected."""
    track = playing(p)
    if track is not None:
        return name(track)
    current = _selected(p.media_tracks)
    if current is None:
        return NO_OUTPUT[0] if p.sound.output_failed() else 'None'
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
        return night_rows(sound.night.chosen())
    if page == 'device':
        return device_rows(sound.chosen(), sound.choices(), sound.default_name(fresh) if named else None, named)
    if page == 'delay':
        keys = keys_text(p.key_text('audio_earlier'), p.key_text('audio_later')) if named else ''
        output = f'{sound.device_value(named, fresh, sound.delay_device())} · {output_name(sound.PATH)}'
        return delay_rows(p.audio_delay(), PCM_NOTE, output, sound.device_delay(), keys, motion=p.motion_lag(),
                          screen=p.screen_lag())
    if page == 'audio':
        playing_now = _selected(p.media_tracks) is not None
        now = p.audio_line() if playing_now else NO_OUTPUT[1] if sound.output_failed() else 'No audio track'
        out = [{'kind': 'status', 'text': 'Now: ' + now},
               {'kind': 'link', 'title': TITLES['audio_track'], 'value': value(p), 'page': 'audio_track',
                'glyph': GLYPH}]
        asked = p.audio_language
        if asked and p.audio_tracks is not None and not any(t['key'] == asked for t in p.audio_tracks):
            track = language_name(asked) + (' descriptive' if asked.endswith('-desc') else '')
            out.append({'kind': 'note', 'tone': 'info',
                        'text': f'{track} is not offered for this video here: {value(p)} plays.'})
        return out + [night_row(sound.night.value(), sound.night.reason()), local_volume.feature_of(p).slider(),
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


class SoundFeature(Feature):
    """The YouTube window's Night mode, Output device and Audio delay (its Maximum volume is
    local_volume.VolumeFeature). The choices are the store's, one set with the Local Player's (audio_menu.SHARED): a
    pick writes them, the rows read them, and this holds only what mpv was told: the device, the viewer's track
    (`device`, `intended`) and Night mode's own state (audio_menu.NightMode). Each choice is applied by its own pick
    and at each video's start (the Local Player's change since); a device the Local Player chose meanwhile waits for
    a device pick here or the next video, and the delay belongs to the output it adjusts (delay_device). The player
    always decodes the sound (no passthrough or encoding), so Night mode can always run on it, and its delay is the
    output device's for PCM, which the Local Player's PCM delay on that device is too. A YouTube video has no file
    record: the delay keys move the output's delay."""
    OBSERVE = ('audio-device-list', 'aid')
    PATH = 'pcm'

    def __init__(self, window):
        super().__init__(window)
        self.night = NightMode(window)
        self.device = None          # the device mpv was told (arguments, apply)
        # The viewer's track, selected again where mpv dropped it (local_audio.reopen): picked (track_picked) or the
        # one mpv played, else mpv's own choice
        self.intended = 'auto'
        self.readback = {}          # mpv's audio-device-list as it reports it
        self.default = DefaultDevice()

    def arguments(self):
        self.device = chosen_device(self.settings)
        return [f'--audio-device={self.device}', *self.night.arguments(True)]

    def event(self, message):
        event = message.get('event')
        if event == 'start-file':
            self.readback.pop('aid', None)      # the last video's track
            self.intended = 'auto'
            self.night.file_started()
            self.night.apply(True)      # the Local Player's choices since
            self.apply()
        elif event == 'log-message' and self.night.heard(str(message.get('text') or '')):
            self._refresh_menu()

    def apply(self):
        """The device chosen and its delay, as one output state (a video's start, a device pick): mpv is told the
        device; the playing video's sound reopens where the device changed or its output did not open (a pick of the
        same device retries it); then the delay mpv plays with, sent once (PlayerWindow.audio_delay: delay_device)."""
        device = chosen_device(self.settings)
        changed = device != self.device
        if changed:
            self.device = device
            self.backend.set('audio-device', device)
        if self.window.loaded and (changed or self.output_failed()):
            self.backend.command(*reopen(self.readback.get('aid'), self.intended))
            self.backend.command('get_property', 'track-list')     # what plays now, as a track's pick reads it
        self.backend.set('audio-delay', self.window.audio_delay())

    def change(self, key, value):
        """A pick of a sound choice (youtube_audio.change): stored, then applied; False where it is no longer
        offered."""
        if key == 'night':
            self.set_night(value)
        elif key == 'device':
            if value not in dict(self.choices()):
                return False
            self.settings.setValue(DEVICE_KEY, value)
            self.apply()
        elif value == 'reset':
            self.set_delay(0.0)
        else:
            self.nudge_delay(value)
        return True

    # -- mpv
    def property(self, name, data):
        if name not in self.OBSERVE:
            return
        self.readback[name] = data
        if name == 'aid':
            if isinstance(data, int) and not isinstance(data, bool):
                self.intended = data
            return
        self.default.forget()           # another device list: Windows' default may have changed too
        self._refresh_menu()

    def track_picked(self, aid):
        """The viewer picked the track `aid` (PlayerWindow.select_audio_track)."""
        self.intended = aid

    def output_failed(self):
        """mpv dropped the video's track: its output did not open (a device pick reopens it, local_audio.reopen)."""
        return output_dropped(self.readback.get('aid'), self.window.media_tracks)

    def _refresh_menu(self):
        menu = getattr(self.window, 'settings_menu', None)
        if menu is not None:
            menu.refresh_status()

    # -- Night mode
    def set_night(self, mode):
        if self.night.pick(mode, True):
            self.window.show_text(f'Night mode: {NIGHT_MODES[mode]}')

    def filter_refused(self, label):
        """mpv refused the night filter (PlayerWindow._error): Night mode says why, on its row and on the picture,
        and the sound plays as it is (audio_menu.NightMode.refuse)."""
        if label != NIGHT_LABEL:
            return False
        if self.night.refuse():
            self.window.show_text(NIGHT_NOT_TAKEN)
            self._refresh_menu()
        return True

    # -- Output device
    def chosen(self):
        """The output device chosen (the store's)."""
        return chosen_device(self.settings)

    def choices(self):
        """[(mpv's name, label)] of the devices (local_audio.device_choices)."""
        return device_choices(self.readback.get('audio-device-list'), self.chosen())

    def default_name(self, fresh=False):
        """The name of the device 'auto' opens (audio_menu.DefaultDevice; `fresh`: a page being built)."""
        return self.default.name(self.choices(), fresh)

    def device_value(self, named=True, fresh=False, device=None):
        """The Output device row's value for the device chosen (or `device`, audio_menu.device_value)."""
        return device_value(device or self.chosen(), self.choices(), self.default_name(fresh) if named else None,
                            named)

    def device_name(self, fresh=False):
        """The Output device row's tooltip: the device's whole name."""
        return device_tip(self.chosen(), self.choices(), self.default_name(fresh))

    # -- Audio delay
    def delay_device(self):
        """The output the delay belongs to (both players): while a video plays, the device mpv plays on (one the Local
        Player chose meanwhile waits for a device pick here or the next video); else the device the next video opens
        on."""
        return self.device if self.window.loaded and self.device else self.chosen()

    def device_delay(self):
        """That output's stored delay for PCM: the delay page's section, and the delay mpv plays with."""
        return delay_for(chosen_delays(self.settings), self.delay_device(), self.PATH)

    def set_delay(self, seconds):
        """The output's delay (delay_device) stored and sent; nothing else is applied."""
        save_delay(self.settings, self.delay_device(), seconds, self.PATH)
        self.backend.set('audio-delay', self.window.audio_delay())
        self.window.show_text(delay_osd(self.device_delay(), 0.0, path=self.PATH))

    def nudge_delay(self, ms):
        """+10 ms, −50 ms… (the page's steps, Ctrl+= / Ctrl+-)."""
        self.set_delay(self.device_delay() + ms / 1000)
