# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The YouTube player's audio tracks: each track YouTube offers for a video (its language, the original or a
dub), as yt-dlp lists it, the yt-dlp format choice that plays one, and the mpv track that plays it.

mpv's ytdl hook opens every format yt-dlp lists as a track of one file, titled with yt-dlp's `format` (its
all_formats, on in the player's mpv): every audio track of every language is in mpv's track list, so a pick
switches mpv's audio track (`aid`), with no reload. The Audio and Track pages are one definition (rows) that the
YouTube window's gear menu and the browser's in-page menu both render."""
import re

from .local_media import channel_label, codec_label
from .subtitles import language_name

PAGES = ('audio', 'audio_track')
TITLES = {'audio': 'Audio', 'audio_track': 'Track'}
PARENTS = {'audio_track': 'audio'}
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


def rows(p, page):
    """The rows of page `page` below its back row. Audio: `Now:` and what plays (the Playback info's audio
    line), the Track row, and a note when the track asked for this video is not offered. Track: a choice per
    track with its stream and bitrate, the playing one checked (a pick returns to Audio); without YouTube's
    tracks the stream playing alone (a live video's), else `No audio tracks`."""
    if page == 'audio':
        playing_now = _selected(p.media_tracks) is not None
        out = [{'kind': 'status', 'text': 'Now: ' + (p.audio_line() if playing_now else 'No audio track')},
               {'kind': 'link', 'title': TITLES['audio_track'], 'value': value(p), 'page': 'audio_track',
                'glyph': GLYPH}]
        asked = p.audio_language
        if asked and p.audio_tracks is not None and not any(t['key'] == asked for t in p.audio_tracks):
            named = language_name(asked) + (' descriptive' if asked.endswith('-desc') else '')
            out.append({'kind': 'note', 'tone': 'info',
                        'text': f'{named} is not offered for this video here: {value(p)} plays.'})
        return out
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
             'rows': rows(p, page_id)}
    if page_id == 'audio':
        model.update(value=value(p), glyph=GLYPH)
    return model
