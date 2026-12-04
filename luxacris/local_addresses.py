# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Streams and addresses in the local player (design 11.31): what the player does for an HLS or
DASH address itself, a page's playlist in the window, request headers and Recent addresses.

- **Manifests.** Before mpv opens an HLS or DASH address (its path ends in .m3u8, .m3u or .mpd)
  the player reads the manifest (luxacris.manifests, one request, at most MANIFEST_WAIT): Quality
  picks the variant (HLS: ``hls-bitrate``, the loadfile option mpv's demuxer selects the variant
  by; DASH: mpv_scripts/stream_quality.lua, which selects the representation's track), and the
  variant's colours predict the first frames' kind (``colour_future``, the HDR set before mpv
  decodes a frame, design 11.21). After the loadfile, on the same thread, the variant's own
  playlist says whether the stream is live, and the first WebVTT segment where its cues belong
  (mpv's HLS demuxer does not apply X-TIMESTAMP-MAP: the cues are moved by sub-delay).
- **Live** streams: the console's right clock reads ``Live`` at the newest part, else how far
  behind it; Go to live (End) jumps there.
- **A page's playlist** (the entries mpv expands a page into, which it opens itself; the backend
  follows them, MpvBackend.expanded): the Playlist page lists them, Next and Previous and Up next
  follow them, an entry that fails says why and the next one plays.
- **Request headers** (for listed sites only) go with every request mpv makes for such an
  address, never to pages (yt-dlp's own --add-headers is an Extra argument). Cookie,
  Authorization and Proxy-Authorization are refused: they would be saved in plain text. The
  Playback log names the headers, never their values (player_log.scrub hides the values too).
- **Recent addresses** (off by default): the last RECENT
  addresses opened, without sign-in names, passwords, query strings or fragments, except that a
  video host's address keeps v, list and index (``stripped``); Clear removes them, turning it off
  clears them. They are never in the Playback log or diagnostics.
"""
from concurrent.futures import Future
from dataclasses import dataclass
import json
from pathlib import Path
import re
import time
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QInputDialog

from . import manifests, player_log, ytdlp
from .config import clock_text
from .local_features import Action, Feature
from .local_media import VIDEO_EXTENSIONS, stream_name
from .local_queue import queue_of
from .ytdlp import ExtraError, QUALITIES, check_sites

SCRIPT = Path(__file__).resolve().parent / 'mpv_scripts' / 'stream_quality.lua'
MANIFEST_WAIT = 2.0          # s an opening waits for the manifest before mpv opens the address anyway
RECENT = 10
# mpv plays a live HLS stream about three parts behind the newest one it received (FFmpeg's
# live_start_index; measured 4.0-5.4 s behind with 2 s parts): up to one part more still reads Live,
# and Go to live goes back there.
LIVE_PARTS = 3
LIVE_TARGET = 4.0            # s a part lasts when no manifest says
PAGE_WAIT = manifests.TIMEOUT + 1.0     # s a page's live video waits for its manifest (a read ends at TIMEOUT itself)
HEADERS_TITLE = 'Request headers'
RECENT_TITLE = 'Recent addresses'
MAX_HEADERS = 16
# Refused: secrets that would be saved in plain text, and what mpv's HTTP client sets itself.
SECRET_HEADERS = {'cookie', 'authorization', 'proxy-authorization'}
OWN_HEADERS = {'host', 'content-length', 'transfer-encoding', 'connection', 'range', 'icy-metadata', 'te',
               'upgrade', 'expect', 'keep-alive', 'trailer'}
TOKEN = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
HEADERS_NOTE = ('Sent with every request mpv makes for an HLS or DASH stream, or a video file on the web, '
                'whose address is on a listed site, and to every server the stream points mpv to: its '
                'playlists and segments on other hosts, and any address a server redirects to. The '
                'player\'s own read of the stream\'s manifest sends them only to the listed host. Pages that go '
                'through yt-dlp do not use them: give yt-dlp --add-headers in Extra arguments. One header '
                'a line, Name: value. They are saved as typed in the player\'s settings on this PC, so '
                'Cookie, Authorization and Proxy-Authorization are refused; the Playback log names the '
                'headers, never their values.')
RECENT_NOTE = ('Off by default. When on, the player keeps the last 10 addresses you open in its settings '
               'on this PC and offers them in Open URL… and here. They are kept without sign-in names, '
               'passwords and everything after ? or #, which can hold an account or a session, so an '
               'address that needs them opens without them. A YouTube address keeps only its video, '
               'its playlist and the position in it, so it opens as it did the first time. On some '
               'sites the path itself holds a sign-in token (signed CDN '
               'links): it is kept as it is. The Playback log and Save diagnostics never '
               'include them. Clear removes them; turning this off removes them too.')


def streams_of(window):
    return next((f for f in getattr(window, 'features', ()) if isinstance(f, StreamsFeature)), None)


def is_live(window):
    feature = streams_of(window)
    return bool(feature is not None and feature.live and getattr(window, 'stream_url', ''))


# ------------------------------------------------------------------ request headers
class HeaderError(ValueError):
    """Request headers refused; the message says which and why, never a value."""


def check_headers(text):
    """[(name, value)] of the typed headers (one ``Name: value`` a line); HeaderError for a line
    that is not one, a refused name, a duplicate or too many."""
    headers, seen = [], set()
    for line in str(text or '').replace('\r', '\n').split('\n'):
        if not line.strip():
            continue
        name, colon, value = line.partition(':')
        name, value = name.strip(), value.strip()
        if not colon or not name:
            raise HeaderError('each line is a header, Name: value')
        shown = name if len(name) <= 40 else name[:40] + '…'
        if not TOKEN.match(name) or len(name) > 64:
            raise HeaderError(f'{shown} is not a header name')
        key = name.lower()
        if key in SECRET_HEADERS:
            raise HeaderError(f'{name} is refused: it would be saved in plain text')
        if key in OWN_HEADERS:
            raise HeaderError(f'{name} is set by the player itself')
        if key in seen:
            raise HeaderError(f'{name} is given twice')
        if not value or len(value) > 1024 or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise HeaderError(f'the value of {name} is empty, too long or holds control characters')
        seen.add(key)
        headers.append((name, value))
    if len(headers) > MAX_HEADERS:
        raise HeaderError(f'at most {MAX_HEADERS} headers')
    return headers


def _escaped(value):
    """A value in mpv's string list (http-header-fields): its commas and backslashes escaped
    (measured: ``a\\, b`` reaches the server as ``a, b``)."""
    return value.replace('\\', '\\\\').replace(',', '\\,')


def _hide(headers):
    """The Playback log and diagnostics write these values as <hidden>: as typed, and as they
    stand in mpv's http-header-fields (commas and backslashes escaped)."""
    player_log.hide([form for _, value in headers for form in (value, _escaped(value))])


def header_options(headers):
    """loadfile options for ``headers``: User-Agent and Referer are mpv's own options (else its
    HTTP client would send its own as well), the others http-header-fields."""
    options, fields = {}, []
    for name, value in headers:
        if name.lower() == 'user-agent':
            options['user-agent'] = value
        elif name.lower() == 'referer':
            options['referrer'] = value
        else:
            fields.append(f'{name}: {_escaped(value)}')
    if fields:
        options['http-header-fields'] = ','.join(fields)
    return options


def direct(url):
    """True for an address mpv opens itself: an HLS or DASH manifest, or a video file by its name."""
    if manifests.is_manifest(url):
        return True
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        return False
    return any(path.endswith(ext) for ext in VIDEO_EXTENSIONS)


# ------------------------------------------------------------------ recent addresses
# Video hosts: their addresses keep the content parameters v, list and
# index, so a row reopens the same video or playlist; everything else in the query goes.
YOUTU_BE = 'youtu.be'
YOUTUBE_WATCH = ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com')
VIDEO_HOSTS = YOUTUBE_WATCH + (YOUTU_BE,)
VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{6,20}')
# Playlist IDs (PL…, UU…, OLAK5uy_…, RD… mixes, WL, LL): letters, digits, - and _ only, so a kept
# list holds no address, e-mail, session or other text; index is the entry's number.
LIST_ID = re.compile(r'[A-Za-z0-9_-]{2,50}')     # the longest real ones (RDCLAK5uy_…) about 43
INDEX = re.compile(r'[0-9]{1,5}')
CONTENT = {'v': VIDEO_ID.fullmatch, 'list': LIST_ID.fullmatch,
           'index': lambda value: bool(INDEX.fullmatch(value)) and int(value) > 0}
YOUTUBE_PATH = re.compile(r'/(?:shorts|live|embed)/[A-Za-z0-9_-]{6,20}')
SHORTENED, MAY_NOT_OPEN = 'shortened', 'shortened, may not open'


def _content(query):
    """A video host's query reduced to its content parameters: (kept, lost, dropped). ``kept`` is
    {name: value} of the first v, list and index, each when its value is an ID (index only with a
    list); ``lost`` is True when such a first value is not an ID (the parameter is left out, a
    later one does not stand in), ``dropped`` when anything else was left out (other parameters,
    a repeated one, an index without a list)."""
    kept, lost, dropped = {}, False, False
    seen = set()
    for name, value in parse_qsl(query, keep_blank_values=True):
        if name not in CONTENT or name in seen:
            dropped = True          # the first of each counts, as YouTube reads it
        elif CONTENT[name](value):
            kept[name] = str(int(value)) if name == 'index' else value
        else:
            lost = True             # a first value that is no ID: no later one stands in
        seen.add(name)
    if 'index' in kept and 'list' not in kept:
        del kept['index']
        dropped = True
    return kept, lost, dropped


def stripped(url):
    """``url`` without its sign-in name and password, query string and fragment: (address, cut).
    On a video host (VIDEO_HOSTS, no port) the query keeps v, list and index, in that order, and
    the address is https: a video alone becomes https://youtu.be/ID, a video in a playlist
    https://<host>/watch?v=ID&list=LIST&index=N (www.youtube.com for youtu.be). The kept address
    opens as the original did: mpv's ytdl hook passes yt-dlp --no-playlist unless --yes-playlist
    is in Extra arguments, so a watch address plays its video alone by default and the playlist
    from that entry with --yes-playlist; playlist?list= opens the playlist either way. The
    player's playlist behaviour is not changed here. ``cut`` is '' when nothing was left out, SHORTENED
    when only what the address does not need was (other parameters, a fragment), else
    MAY_NOT_OPEN (a query on another host or one that names nothing on a video host, a content
    parameter whose value is not an ID, a sign-in)."""
    try:
        parts = urlsplit(str(url))
        host = (parts.hostname or '').lower()
        port = parts.port
    except ValueError:
        return '', ''
    if parts.scheme not in ('http', 'https') or not host:
        return '', ''
    signed = bool(parts.username or parts.password or '@' in parts.netloc)
    netloc = (f'[{host}]' if ':' in host else host) + (f':{port}' if port else '')
    if host not in VIDEO_HOSTS or port:
        cut = MAY_NOT_OPEN if signed or parts.query else SHORTENED if parts.fragment else ''
        return urlunsplit((parts.scheme, netloc, parts.path or '/', '', '')), cut
    kept, lost, dropped = _content(parts.query)
    path = parts.path.rstrip('/')
    if host == YOUTU_BE:
        video = path.strip('/') if VIDEO_ID.fullmatch(path.strip('/')) else ''
        if kept.pop('v', ''):
            dropped = True          # the path holds the video
    else:
        video = kept.pop('v', '') if path == '/watch' else ''
    kept = {name: kept[name] for name in CONTENT if name in kept}     # v, list, index
    # What the address names: a video (watch?v=, youtu.be/ID, /shorts/ID, /live/ID, /embed/ID),
    # a playlist (list=) or a v kept on another path.
    named = bool(video or kept.get('list') or kept.get('v') or YOUTUBE_PATH.fullmatch(path))
    cut = (MAY_NOT_OPEN if signed or lost or (parts.query and not named)
           else SHORTENED if dropped or parts.fragment else '')
    if video and 'list' in kept:
        watch = 'www.youtube.com' if host == YOUTU_BE else host
        return f'https://{watch}/watch?' + urlencode({'v': video, **kept}), cut
    if video:
        return f'https://{YOUTU_BE}/{video}', cut
    # https for every kept form: http and https of the same video or playlist are one row.
    return urlunsplit(('https', netloc, parts.path or '/', urlencode(kept), '')), cut


def _cut(value):
    """A saved row's cut ('' / SHORTENED / MAY_NOT_OPEN; anything else counts as none)."""
    return value if value in ('', SHORTENED, MAY_NOT_OPEN) else ''


def _title(text):
    """A title worth keeping: not empty, not an address (mpv's title before it knows one)."""
    text = str(text or '').strip()
    return '' if not text or '://' in text else text[:120]


# ------------------------------------------------------------------ a page's playlist
# The page's own title for its playlist (yt-dlp's playlist_title): mpv's ytdl hook gives it as this tag to each
# entry of a page whose yt-dlp result names one.
PAGE_TITLE = 'metadata/by-key/ytdl_playlist_title'
# A page's live video (yt-dlp's is_live, "true"): mpv's ytdl hook gives this tag to the video it opens from a page,
# a page's one video or an entry of its playlist alike (with the page's other tags).
PAGE_LIVE = 'metadata/by-key/ytdl_is_live'
ISOLATE = '\u2068{}\u2069'      # a title in its own direction: a right-to-left one leaves " · 3 videos" in order
# The marks that set a direction (Unicode's bidirectional controls): one in a title could turn the count around.
DIRECTION_MARKS = frozenset('\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069')


def _page_title(text):
    """A page's title for its heading: one line, without control characters or direction marks, else ''.
    Joiners and other format characters stay: Persian, Indic scripts and emoji need them."""
    text = ''.join(c for c in text if c.isspace() or not (unicodedata.category(c) == 'Cc' or c in DIRECTION_MARKS))
    return _title(' '.join(text.split()))


# mpv's EDL (an edl:// address without its prefix), as demux_edl.c's parse_edl reads it: an entry starts after ';' or
# a line's end ('#' there skips the line) and is a header when it starts with '!'; its values end at ',', and an entry
# at the first character after a value that is no ','; a value may be named (name=, the name not empty); %n% takes
# the next n bytes as they are, n as C's strtoll reads it in base 0 (decimal, 0 octal, 0x hexadecimal; a space or
# sign before it, which mpv would take and the hook never writes, is not read).
_EDL_NAME = re.compile(rb'[=%,;\n]')
_EDL_VALUE = re.compile(rb'[,;\n]')
_EDL_LENGTH = re.compile(rb'0[xX]([0-9a-fA-F]+)|0([0-7]*)|([1-9][0-9]*)')


def _edl_stop(pattern, data, at):
    found = pattern.search(data, at)
    return found.start() if found else len(data)


def _edl_number(text):
    return int(text) if text and text.isdigit() else 0


def _edl_entries(data):
    """The entries of an EDL's bytes: [(a header, {name: value})], an unnamed value named by its place as mpv names it
    (a header's first `type`, an entry's `file`, `start`, `length`), the first of a name kept."""
    entries, at = [], 0
    while at < len(data):
        mark = data[at:at + 1]
        if mark == b'#':
            end = data.find(b'\n', at)
            at = len(data) if end < 0 else end + 1
            continue
        if mark in (b';', b'\n'):
            at += 1
            continue
        header = mark == b'!'
        at += header
        places = ('type',) if header else ('file', 'start', 'length')
        values, place = {}, 0
        while True:
            name = places[place] if place < len(places) else '-'
            stop = _edl_stop(_EDL_NAME, data, at)
            if at < stop < len(data) and data[stop:stop + 1] == b'=':
                name, at = data[at:stop].decode('utf-8', 'replace'), stop + 1
            if data[at:at + 1] == b'%':
                length = _EDL_LENGTH.match(data, at + 1)
                if length is None or data[length.end():length.end() + 1] != b'%':
                    raise ValueError('a % with no length')
                hexadecimal, octal, decimal = length.groups()
                n = int(hexadecimal, 16) if hexadecimal else int(octal or b'0', 8) if decimal is None else int(decimal)
                start = length.end() + 1
                if start + n > len(data):
                    raise ValueError('a %n% value past the end')
                value, at = data[start:start + n], start + n
            else:
                stop = _edl_stop(_EDL_VALUE, data, at)
                value, at = data[at:stop], stop
            values.setdefault(name, value.decode('utf-8', 'replace'))
            if data[at:at + 1] != b',':
                break
            at, place = at + 1, place + 1
        entries.append((header, values))
    return entries


def edl_streams(text):
    """The streams of an EDL as mpv makes them: [(the media types its !delay_open entries name, its video as mpv's
    track-list shows it, (w, h, fps, bitrate) or None, its address (its first part's file) or None)]. A !new_stream
    starts one, except while there is one with no part yet (headers before the first !new_stream belong to the one
    it starts); a !track_meta's byterate (× 8, the bitrate) belongs to the !delay_open before it. mpv's ytdl hook lists
    every format of a page's video, each a stream of its own. ValueError where it does not parse."""
    streams = [{'media': [], 'video': None, 'address': None, 'parts': False, 'last': None}]
    for header, values in _edl_entries(text.encode('utf-8')):
        stream, kind = streams[-1], values.get('type')
        if not header:
            if not stream['parts']:
                stream['address'], stream['parts'] = values.get('file'), True
        elif kind == 'new_stream':
            if len(streams) > 1 or stream['parts']:
                streams.append({'media': [], 'video': None, 'address': None, 'parts': False, 'last': None})
        elif kind == 'delay_open':
            stream['last'] = values.get('media_type', '')
            stream['media'].append(stream['last'])
            if stream['last'] == 'video':
                stream['video'] = [_edl_number(values.get(key)) for key in ('w', 'h', 'fps')] + [0]
        elif kind == 'track_meta' and stream['last'] == 'video':
            stream['video'][3] = 8 * _edl_number(values.get('byterate'))
    return [(tuple(s['media']), tuple(s['video']) if s['video'] else None, s['address'] or None) for s in streams]


def edl_videos(text):
    """The formats of an EDL that carry video from an HLS or DASH address: [((w, h, fps, bitrate) or None, address)]
    in its order. Where the EDL names no media at all (the hook lists only the formats it plays), each stream counts."""
    streams = edl_streams(text)
    named = any(media for media, _, _ in streams)
    return [(video, address) for media, video, address in streams
            if address and manifests.is_manifest(address) and ('video' in media or not named)]


def _playing_video(tracks):
    """(demux-w, demux-h, demux-fps, hls-bitrate) of track-list's selected video track (0 for a value mpv does not
    give: it gives none of 0, as for a format with no size), or None."""
    for track in tracks if isinstance(tracks, list) else ():
        if isinstance(track, dict) and track.get('type') == 'video' and track.get('selected'):
            return (track.get('demux-w') or 0, track.get('demux-h') or 0, track.get('demux-fps') or 0,
                    track.get('hls-bitrate') or 0)
    return None


@dataclass(frozen=True)
class PageEntry:
    """An entry of a page's playlist as Up next and the buttons name it."""
    index: int
    id: int
    url: str
    title: str = ''

    @property
    def name(self):
        return stream_name(self.url, self.title)


class StreamsFeature(Feature):
    PAGES = {'address_headers': HEADERS_TITLE, 'address_recent': RECENT_TITLE}
    PARENTS = {'address_headers': 'addresses', 'address_recent': 'addresses'}
    OBSERVE = ('playlist', 'demuxer-cache-duration', PAGE_TITLE, PAGE_LIVE)

    def __init__(self, window):
        super().__init__(window)
        self.headers, self.header_text, self.header_sites, self.header_error = [], '', [], ''
        self.refused = ''
        self.recent_on, self.recent = False, []
        self._reset()
        self.cache_duration = 0.0
        self.failures = {}            # entry id -> why it could not open
        self.page_url = ''            # the page whose playlist mpv expanded

    def _reset(self):
        self.token = getattr(self, 'token', 0)
        self.waiting = None           # (token, url, first Future, then, proceed, deadline)
        self.stream = None            # manifests.Stream of the open address
        self.stream_url = ''
        self.manifest_error = ''
        self.plain = False            # the address is a plain .m3u list, not HLS (manifests.PlainList)
        self.playlist = []            # mpv's playlist, including entries just inserted by a redirect
        self.asked_index = None       # the entry of a page's playlist last asked for (play_entry)
        self.order = None             # with Shuffle: the page's entries in play order (indices), made for
        self._order_for = None        # these entries and this turn of Shuffle (play_order)
        self.requality_entry = None   # the entry a Quality change opens again (local_ytdlp's _reopen)
        self.variant = None
        self.colour = None
        self.follow = None            # manifests.Follow
        self.live = False
        self.page_live = False        # live as the page's tag says (PAGE_LIVE), not as a manifest
        self._page_forget()
        self.sub_offset = None
        self.used_headers = []
        self.recent_pending = ''
        self.asked, self.read_ms = 0.0, 0.0
        self.page_title = ''          # the open page's title for its playlist (PAGE_TITLE), once an entry gives it

    # -- settings
    def restore(self, settings):
        self.header_text = str(settings.value('addresses/headers', '') or '')
        try:
            self.headers, self.header_error = check_headers(self.header_text), ''
        except HeaderError as error:
            self.headers, self.header_error = [], str(error)
        try:
            self.header_sites = check_sites(settings.value('addresses/header_sites', '') or '')
        except ExtraError:
            self.header_sites = []
        self.recent_on = settings.value('addresses/recent_on', False, type=bool)
        try:
            recent = json.loads(str(settings.value('addresses/recent', '[]') or '[]'))
        except ValueError:
            recent = []
        self.recent = []
        for item in recent if isinstance(recent, list) and self.recent_on else ():
            address, cut = stripped(item.get('url', '')) if isinstance(item, dict) else ('', '')
            if address:
                saved = _cut(item.get('cut'))
                cut = MAY_NOT_OPEN if MAY_NOT_OPEN in (cut, saved) else cut or saved
                self.recent.append({'url': address, 'title': _title(item.get('title')), 'cut': cut})
        self.recent = self.recent[:RECENT]
        _hide(self.headers)

    def arguments(self):
        return [f'--script={SCRIPT}']

    def _height(self):
        from .local_ytdlp import feature_of
        feature = feature_of(self.window)
        height = QUALITIES.get(feature.quality, ('', 0))[1] if feature is not None else 0
        return height or None

    def _quality_name(self):
        from .local_ytdlp import feature_of
        feature = feature_of(self.window)
        return QUALITIES.get(feature.quality, ('Best', 0))[0] if feature is not None else 'Best'

    # -- request headers
    def headers_for(self, url):
        """The request headers for ``url``: an HLS or DASH manifest or a video file on a listed site
        (a page goes to yt-dlp, whose own --add-headers is an Extra argument), else []."""
        if not self.headers or not ytdlp.site_of(url, self.header_sites) or not direct(url):
            return []
        return list(self.headers)

    def headers_value(self):
        if self.header_error:
            return 'Not used · refused'
        if not self.headers:
            return 'None'
        names = ', '.join(name for name, _ in self.headers)
        if not self.header_sites:
            return f'{names} · no sites listed'
        count = len(self.header_sites)
        return f"{names} · {count} site{'s' if count != 1 else ''}"

    def edit_headers(self):
        text = self.ask_headers(self.header_text)
        if text is None:
            return
        try:
            headers = check_headers(text)
        except HeaderError as error:
            self.refused = str(error)
            self.window.show_text(f'Request headers not saved: {error}', 4000)
            return
        self.refused = ''
        self.headers, self.header_error = headers, ''
        self.header_text = '\n'.join(f'{name}: {value}' for name, value in headers)
        self.settings.setValue('addresses/headers', self.header_text)
        _hide(headers)

    def edit_header_sites(self):
        text = self.ask_text(HEADERS_TITLE, 'Sites whose addresses get these headers, such as example.com:',
                             ', '.join(self.header_sites))
        if text is None:
            return
        try:
            self.header_sites = check_sites(text)
        except ExtraError as error:
            self.refused = str(error)
            self.window.show_text(f'Sites not saved: {error}', 4000)
            return
        self.refused = ''
        self.settings.setValue('addresses/header_sites', ', '.join(self.header_sites))

    # -- recent addresses
    def set_recent(self, on):
        self.recent_on = bool(on)
        self.settings.setValue('addresses/recent_on', self.recent_on)
        if not self.recent_on:
            self.clear_recent()

    def clear_recent(self):
        self.recent = []
        self.settings.remove('addresses/recent')

    def remember(self, url, title=''):
        if not self.recent_on:
            return
        address, cut = stripped(url)
        if not address:
            return
        old = next((item for item in self.recent if item['url'] == address), None)
        self.recent = [item for item in self.recent if item['url'] != address]
        self.recent.insert(0, {'url': address, 'title': _title(title) or (old or {}).get('title', ''),
                               'cut': cut})     # the newest opening says what the address needs
        del self.recent[RECENT:]
        self.settings.setValue('addresses/recent', json.dumps(self.recent, ensure_ascii=False))

    def recent_addresses(self):
        return [item['url'] for item in self.recent] if self.recent_on else []

    # -- rows on the Addresses page (local_ytdlp draws the page)
    def address_rows(self, menu):
        menu.row(HEADERS_TITLE, self.headers_value(), callback=lambda: menu.options('address_headers'), arrow=True)
        menu.row(RECENT_TITLE, self.recent_value(), callback=lambda: menu.options('address_recent'), arrow=True)

    def recent_value(self):
        if not self.recent_on:
            return 'Off'
        return f"On · {len(self.recent)}" if self.recent else 'On · none yet'

    def fill(self, menu, page):
        if page == 'address_headers':
            menu.note(HEADERS_NOTE, 'muted')
            menu.row('Headers…', ', '.join(n for n, _ in self.headers) or 'None',
                     callback=lambda: (self.edit_headers(), menu.options('address_headers', 'Headers')), opens='dialog')
            menu.row('Sites…', ', '.join(self.header_sites) or 'None listed',
                     callback=lambda: (self.edit_header_sites(), menu.options('address_headers', 'Sites')),
                     opens='dialog')
            if self.header_error:
                menu.note(f'Saved headers not used: {self.header_error}.', 'warning')
            elif self.refused:
                menu.note(f'Not saved: {self.refused}.', 'warning')
            return True
        if page == 'address_recent':
            menu.note(RECENT_NOTE, 'muted' if self.recent_on else 'warning')
            menu.toggle_row(RECENT_TITLE, '', self.recent_on,
                            menu._stay('address_recent', lambda: self.set_recent(not self.recent_on), RECENT_TITLE))
            if self.recent_on:
                for item in self.recent:
                    host = urlsplit(item['url']).hostname or ''
                    cut = _cut(item['cut'])
                    row = menu.row(stream_name(item['url'], item['title']), host + (f' · {cut}' if cut else ''),
                                   'web', callback=lambda _=False, url=item['url']: (menu.hide(),
                                                                                    self.window.open_stream(url)),
                                   opens='address')
                    row.setToolTip(item['url'] + {
                        MAY_NOT_OPEN: '\nKept without its query string or sign-in: it may not open without them',
                        SHORTENED: '\nKept without the parts it does not need to open'}.get(cut, ''))
                clear = menu.row('Clear recent addresses', '', 'delete-outline',
                                 callback=lambda: (self.clear_recent(), menu.options('address_recent', RECENT_TITLE)))
                clear.setEnabled(bool(self.recent))
            return True
        return False

    # -- opening an address
    def before_open(self, url, proceed):
        """Read an HLS or DASH address's manifest before mpv opens it; ``proceed()`` opens it (at
        once when the manifest is not read: not one, or the read is not possible). True when the
        opening waits for the manifest."""
        self.token += 1
        self._reset()
        self.stream_url, self.recent_pending = url, url
        self.used_headers = self.headers_for(url)
        self._send_state()
        kind = manifests.is_manifest(url)
        if kind is None:
            proceed()
            return False
        first, then = manifests.read_async(url, self.used_headers)
        self.asked = time.monotonic()
        self.waiting = (self.token, url, first, then, proceed, self.asked + MANIFEST_WAIT)
        if first.done():
            self._wait()
            return False
        self._wait()
        return True

    def cancel_read(self):
        """The manifest read waited for ends (a newer open was asked, or Close file): its address does not open."""
        waiting, self.waiting = self.waiting, None
        if waiting is not None:
            waiting[3](False)

    def _wait(self):
        waiting = self.waiting
        if waiting is None:
            return
        token, url, first, then, proceed, deadline = waiting
        if token != self.token or self.window.stream_url != url:
            self.waiting = None
            then(False)
            return
        if not first.done() and time.monotonic() < deadline:
            QTimer.singleShot(20, self.window, self._wait)
            return
        self.waiting = None
        self.read_ms = (time.monotonic() - self.asked) * 1000
        found = first.result() if first.done() else manifests.ManifestError(f'no answer in {MANIFEST_WAIT:g} s')
        if isinstance(found, manifests.Stream):
            self.stream = found
            self.colour, self.variant = manifests.predicted(found, self._height())
            self.live = bool(found.live)
            self._follow(then(self.variant), token)
        else:
            self.manifest_error = str(found) if found is not None else 'not read'
            self.plain = isinstance(found, manifests.PlainList)
            then(False)
        self._said()
        proceed()

    def _follow(self, future, token):
        if future is None:
            return
        if not future.done():
            QTimer.singleShot(50, self.window, lambda: self._follow(future, token))
            return
        if token != self.token:
            return
        follow = future.result()
        if not isinstance(follow, manifests.Follow):
            return
        self.follow = follow
        if follow.live and not self.live:
            self.live = True
            self.window._player_note(f'stream: live · {self._window_text(follow)}')
            self.window._show_clock()
        if follow.sub_offset:
            self.sub_offset = follow.sub_offset
            self.window._player_note(f"stream subtitles: WebVTT cues moved by {follow.sub_offset:+.3g} s, "
                                     "as the stream's X-TIMESTAMP-MAP places them")
            self.window._send_sub_delay()
        for error in follow.errors:
            self.window._player_note(f'stream: {error}')

    @staticmethod
    def _window_text(follow):
        if follow.window:
            return f'a window of {follow.window:.0f} s, parts of {follow.target:.0f} s'
        return 'its manifest has no end'

    def _said(self):
        """The Playback log's line for the address's manifest, and Quality's reason where it
        could not choose."""
        parts = []
        height, quality = self._height(), self._quality_name()
        stream = self.stream
        if stream is None and self.plain:
            # An .m3u list of addresses: an ordinary address, whose entries mpv opens itself.
            self.window._player_note(f'stream: {self.manifest_error}; mpv opens its entries')
            return
        if stream is None:
            note = f'stream: manifest not read ({self.manifest_error})'
            if height and manifests.is_manifest(self.stream_url) == 'hls':
                note += f'; Quality {quality} not used, mpv plays the highest variant'
                self.window.show_text(f'Quality {quality} not used: the stream\'s manifest could not be read '
                                      f'({self.manifest_error})', 4000)
            self.window._player_note(note + '; the first frames keep the last video\'s kind')
            return
        videos = [v for v in stream.variants if v.video]
        parts.append(f"{'HLS' if stream.kind == 'hls' else 'DASH'}" + (' live' if stream.live else '')
                     + (f', parts of {stream.target:g} s' if stream.live and stream.target else ''))
        if videos:
            heights = sorted({v.height for v in videos if v.height}, reverse=True)
            parts.append(f"{len(videos)} variant{'s' if len(videos) != 1 else ''}"
                         + (f" ({', '.join(f'{h}p' for h in heights)})" if heights else ''))
        variant = self.variant
        if variant is not None and len(videos) > 1:
            size = f'{variant.width}x{variant.height}' if variant.height else 'no size given'
            if variant.bandwidth or stream.kind != 'hls' or not height:
                parts.append(f'Quality {quality}: {size}, {variant.bandwidth / 1e6:.1f} Mb/s')
            else:
                # mpv chooses an HLS variant by bandwidth only (hls-bitrate): off means off.
                parts.append(f'Quality {quality} not used: the manifest gives its {size} variant no '
                             'bandwidth, mpv plays the highest variant')
                self.window.show_text(f"Quality {quality} not used: the stream's manifest gives that "
                                      'variant no bandwidth, so mpv plays its highest one', 4000)
        colour = self.colour
        if colour is not None:
            if colour.dolby_vision is not None:
                kind = f'Dolby Vision profile {colour.dolby_vision.profile}'
            else:
                kind = {16: 'HDR (PQ)', 18: 'HDR (HLG)'}.get(colour.transfer, 'SDR')
            parts.append(f'{kind} from the manifest')
        elif videos:
            parts.append('its kind not known from the manifest')
        if self.used_headers:
            parts.append('request headers ' + ', '.join(name for name, _ in self.used_headers))
        parts.append(f'manifest read in {self.read_ms:.0f} ms')
        self.window._player_note('stream: ' + ' · '.join(parts))

    def _send_state(self):
        """Quality's height for mpv_scripts/stream_quality.lua (DASH), before each loadfile."""
        if self.backend.connected:
            self.backend.set('user-data/luxacris/streams', {'height': self._height() or 0})

    def requality(self):
        """Quality changed while this HLS or DASH stream plays or opens (local_ytdlp's _reopen): '' when it
        opens again at the new quality (DASH's height for the script; HLS's variant from the manifest
        already read, logged), else why it plays on as it is: an HLS stream whose manifest could not be
        read, with one variant, whose variant for this height gives no bandwidth, or that plays it already."""
        self._send_state()
        stream, height, quality = self.stream, self._height(), self._quality_name()
        if self.plain:
            return ''       # a plain .m3u list, not HLS: an address mpv opens its entries from
        if (stream.kind if stream is not None else manifests.is_manifest(self.stream_url)) == 'hls':
            if stream is None:
                return (f"Quality {quality} not used: the stream's manifest could not be read "
                        f'({self.manifest_error}), so mpv plays its highest variant' if height else
                        "Quality Best: mpv already plays the stream's highest variant")
            if not stream.master or sum(1 for v in stream.variants if v.video) < 2:
                return 'This stream has one quality: the change applies to the next address'
            colour, variant = manifests.predicted(stream, height)
            if variant is not None and height and not variant.bandwidth:
                # mpv chooses an HLS variant by bandwidth only (hls-bitrate): off means off.
                return (f"Quality {quality} not used: the stream's manifest gives that variant no bandwidth, "
                        'so mpv plays its highest one')
            if variant is not None and variant == self.variant:
                return f'Quality {quality}: the stream already plays that variant'
        elif stream is not None:
            colour, variant = manifests.predicted(stream, height)
        else:
            return ''       # a DASH manifest not read: the script picks among mpv's tracks
        self.colour, self.variant = colour, variant
        if variant is not None:
            size = f'{variant.width}x{variant.height}' if variant.height else 'no size given'
            self.window._player_note(f'stream: Quality {quality}: {size}, {variant.bandwidth / 1e6:.1f} Mb/s')
        return ''

    def entry_address(self, entry):
        """The address of the entry of mpv's playlist with the id ``entry`` ('' when it is not there)."""
        return next((str(item.get('filename') or '') for item in self.playlist
                     if isinstance(item, dict) and item.get('id') == entry), '')

    def load_options(self, entry):
        url = self.window.stream_url
        if url:
            self._send_state()      # DASH's height as Quality is now (it may have changed since before_open)
        if not url or url != self.stream_url:
            return {}
        options = header_options(self.used_headers)
        stream, variant = self.stream, self.variant
        if (stream is not None and stream.kind == 'hls' and stream.master and variant is not None
                and self._height() and variant.bandwidth):
            # mpv's HLS demuxer opens the variant with the highest bandwidth up to this (measured).
            options['hls-bitrate'] = str(variant.bandwidth)
        if (stream.kind if stream is not None else manifests.is_manifest(url)) == 'hls':
            # mpv reads an HLS segment's WebVTT cues again after a seek and shows each once more for every seek
            # (measured, design 11.31): this file drops the cues it holds at a seek. Per file: mpv puts it back as
            # the stream ends, before the next file's subtitles are made (ASS needs it off from its start).
            options['sub-clear-on-seek'] = 'yes'
        return options

    def colour_future(self, url):
        """The first frames' colours from the manifest for ``url``, as media_colour.probe_async's
        Future (None: no prediction)."""
        if url != self.stream_url or self.colour is None:
            return None
        future = Future()
        future.set_result(self.colour)
        return future

    # -- subtitles
    def sub_timing(self):
        """Seconds sub-delay adds for the stream's own WebVTT track while it is selected."""
        if not self.sub_offset or not self.window.stream_url:
            return 0.0
        track = self.window._track('sub', self.window.last_sid) if hasattr(self.window, '_track') else None
        if track and track.get('codec') == 'webvtt' and not track.get('external'):
            return self.sub_offset
        return 0.0

    # -- live
    def behind(self):
        """Seconds the position is behind the newest part received (mpv's duration of a live
        stream grows with it, measured), or None."""
        window = self.window
        if not self.live or not window.duration:
            return None
        return max(0.0, (window.duration or 0.0) - (window.position or 0.0))

    def target(self):
        follow = self.follow.target if self.follow and self.follow.target else 0
        return follow or self.page_target or LIVE_TARGET

    # -- a page's live video: its parts
    def _page_forget(self):
        """No part length of a page's video; a read still running for one is not used."""
        self.page_ask = getattr(self, 'page_ask', 0) + 1
        self.page_target = 0.0

    def _page_parts(self):
        """A page's live video (its tag arrived): the part length of the HLS or DASH manifest mpv plays it from,
        read as an address's own manifest is, without request headers (mpv sends a page's none of ours). mpv's
        ytdl hook opens an edl:// address that lists every format of the video, each with its size, frame rate,
        bitrate and address: the one the selected video track shows all four of, else the first of its size, else
        the first, is read; a master playlist through its variant mpv plays (the highest). LIVE_TARGET until it
        answers, and where mpv plays no manifest or it is not read: the Playback log says which."""
        self._page_forget()
        ask = self.page_ask

        def opened(url):
            if ask != self.page_ask:
                return
            if not isinstance(url, str) or not url:
                self._page_assumed('mpv did not say what it opened')
            elif url.startswith('edl://'):
                self._page_formats(url[len('edl://'):], ask)
            elif manifests.is_manifest(url):
                self._page_read(url, ask, False)
            else:
                self._page_assumed('mpv opened no manifest of its own')
        if self.window.query('stream-open-filename', opened) is None:
            opened(None)

    def _page_formats(self, text, ask):
        try:
            videos = edl_videos(text)
        except ValueError as error:
            self._page_assumed(f'its list of formats does not parse: {error}')
            return
        if not videos:
            self._page_assumed('none of its formats is an HLS or DASH video')
            return

        def listed(tracks):
            if ask != self.page_ask:
                return
            playing = _playing_video(tracks)
            exact = [address for video, address in videos if playing is not None and video == playing]
            same = [address for video, address in videos if playing is not None and video and video[:2] == playing[:2]]
            if not isinstance(tracks, list):
                self.window._player_note('stream: mpv did not say which video plays: its first format is read')
            elif not same:
                self.window._player_note("stream: no format of the playing video's size: its first one is read")
            self._page_read((exact or same or [videos[0][1]])[0], ask, False)
        if self.window.query('track-list', listed) is None:
            listed(None)

    def _page_read(self, url, ask, variant):
        first, then = manifests.read_async(url)
        self._page_wait(first, then, ask, time.monotonic() + PAGE_WAIT, variant)

    def _page_wait(self, first, then, ask, deadline, variant):
        if ask != self.page_ask:
            then(False)
            return
        if not first.done():
            if time.monotonic() < deadline:
                QTimer.singleShot(20, self.window, lambda: self._page_wait(first, then, ask, deadline, variant))
                return
            then(False)
            self._page_assumed(f'its manifest: no answer in {PAGE_WAIT:g} s')
            return
        then(False)                     # its read never follows a variant
        found = first.result()
        if not isinstance(found, manifests.Stream):
            self._page_assumed(f"its manifest: {found if found is not None else 'not read'}")
        elif found.master and not variant:
            chosen = manifests.choose(found, None)        # a page's video: mpv plays the highest
            if chosen is not None and chosen.url:
                self._page_read(chosen.url, ask, True)
            else:
                self._page_assumed('its manifest names no variant')
        elif found.target > 0:
            self.page_target = found.target
            self.window._player_note(f'stream: parts of {found.target:g} s, as its manifest says')
            self.window._show_clock()
        else:
            self._page_assumed('its manifest gives no part length')

    def _page_assumed(self, why):
        self.window._player_note(f'stream: parts of {LIVE_TARGET:g} s assumed ({why})')

    def clock_text(self):
        """The right clock of a live stream: ``Live`` near the newest part, else ``−0:12``."""
        behind = self.behind()
        if behind is None:
            return None
        return 'Live' if behind <= (LIVE_PARTS + 1) * self.target() else f'−{clock_text(behind)}'

    def go_live(self):
        """Back to where mpv plays a live stream from (LIVE_PARTS parts behind the newest)."""
        if not is_live(self.window):
            self.window.show_text('Not a live stream')
            return
        self.backend.command('seek', -LIVE_PARTS * self.target(), 'absolute')
        self.window.show_text('Live')

    def actions(self):
        return [Action('go_live', 'Go to live', 'Playback', ('End',), self.go_live,
                       when=lambda: is_live(self.window))]

    def context_actions(self, menu):
        if is_live(self.window):
            menu.addAction('Go to live', self.go_live)

    # -- a page's playlist
    def page_entries(self, *, pending=False):
        """The page's playlist. The play order can use inserted ids while the rows wait for their addresses."""
        if not self.window.stream_url or len(self.playlist) < 2:
            return []
        expanded = getattr(self.backend, 'expanded', set())
        if not all(entry.get('id') in expanded and (pending or 'filename' in entry) for entry in self.playlist):
            return []
        return [PageEntry(i, entry.get('id'), str(entry.get('filename', '')), str(entry.get('title') or ''))
                for i, entry in enumerate(self.playlist)]

    def current_index(self, entries=None):
        """The entry playing, or the one last asked for until mpv's playlist shows it (a second
        Next before mpv's playlist property changes goes on from there, not from the old one)."""
        entries = self.page_entries() if entries is None else entries
        if not entries:
            return None
        if self.asked_index is not None and self.asked_index < len(entries):
            return self.asked_index
        return next((i for i, entry in enumerate(self.playlist) if entry.get('current')), None)

    def play_order(self, entries, at):
        """The page's entries in the order Next goes through them (indices): the page's own, or with the playlist's
        Shuffle (local_queue) a shuffled order, the entry ``at`` first, made again when the entries change or Shuffle
        is turned on again; the list keeps its order."""
        queue = queue_of(self.window)
        if queue is None or not queue.shuffle:
            return list(range(len(entries)))
        made_for = (tuple(entry.id for entry in entries), queue.shuffle_turns)
        if self._order_for != made_for:
            rest = [entry.index for entry in entries if entry.index != at]
            queue.shuffler.shuffle(rest)
            self.order, self._order_for = [at, *rest], made_for
        return self.order

    def neighbor(self, step):
        """The entry Next (step > 0) or Previous goes to, in play order; past either end only with Repeat ▸ The whole
        playlist (a page that has played through stops); None when there is none."""
        entries = self.page_entries()
        at = self.current_index(entries)
        if at is None:
            return None
        order = self.play_order(entries, at)
        place = order.index(at) + (1 if step > 0 else -1)
        queue = queue_of(self.window)
        if queue is not None and queue.repeat == 'all':
            place %= len(order)
        return entries[order[place]] if 0 <= place < len(order) and order[place] != at else None

    def play_entry(self, entry):
        """mpv plays ``entry`` of the page's playlist: the command's request id (None: mpv is away)."""
        self.failures.pop(entry.id, None)
        self.asked_index = entry.index
        return self.backend.command('playlist-play-index', entry.index)

    def after_failure(self, message):
        """Whether playback continues and the entry the window must ask mpv to open, if any."""
        entries = self.page_entries(pending=True)
        failed = message.get('playlist_entry_id')
        at = next((entry.index for entry in entries if entry.id == failed), None)
        if at is None:
            return False, None
        if self.asked_index is not None and self.asked_index != at:
            return True, None                       # another entry was already asked for
        order = self.play_order(entries, at)
        place = order.index(at) + 1
        if place == len(order):
            return False, None                      # a failure never wraps
        following = entries[order[place]]
        return True, None if following.index == at + 1 else following

    def entry_goes_on(self, message):
        """The window stays on the video when another entry follows the failure."""
        return self.after_failure(message)[0]

    def open_after_failure(self, message):
        """mpv opens the next index itself. Ask for a shuffled successor when needed."""
        _, entry = self.after_failure(message)
        if entry is not None:
            self.play_entry(entry)

    def end_after_failure(self, message):
        """A failed entry ends the address (the last in play order): mpv, which opens the page's next entry
        itself, is stopped when the page has one (with Shuffle, an entry the order has played)."""
        entries = self.page_entries(pending=True)
        failed = message.get('playlist_entry_id')
        at = next((entry.index for entry in entries if entry.id == failed), None)
        if at is not None and at + 1 < len(entries):
            self.backend.command('stop')

    def playlist_label(self):
        entries = self.page_entries()
        at = self.current_index(entries)
        return f'{at + 1}/{len(entries)}' if at is not None else None

    def fill_playlist(self, menu):
        """The page's playlist at the top of the Playlist page: its entries, the one playing, the
        one opening, the ones that failed and why."""
        entries = self.page_entries()
        if not entries:
            return None
        at = self.current_index(entries)
        heading = ISOLATE.format(self.page_title) if self.page_title else "This page's playlist"
        menu.section(f'{heading} · {len(entries)} videos')
        reveal = None
        for entry in entries:
            playing = entry.index == at
            why = self.failures.get(entry.id)
            value = (f'Failed · {why}' if why else 'Opening…' if playing and self.window.loading else '')
            row = menu.row(entry.name, value, 'play' if playing else 'web', checked=playing,
                           callback=lambda _=False, e=entry: (menu.hide(), self.window.open_page_entry(e)),
                           opens='address')
            row.setToolTip(stream_name(entry.url) if not entry.title else entry.title)
            if playing:
                reveal = row
        menu.section('Playlist')
        return reveal

    # -- events
    def _set_playlist(self, rows):
        self.playlist = rows
        update = getattr(self.window, '_update_neighbor_buttons', None)
        if update is not None:
            update()

    def property(self, name, data):
        if name == 'playlist':
            # mpv's playlist says where it is: the entry asked for, another (it went elsewhere), or
            # still the old one (playlist-play-index failed); its own current counts from now on.
            self.asked_index = None
            self._set_playlist(data if isinstance(data, list) else [])
        elif name == 'demuxer-cache-duration':
            self.cache_duration = data if isinstance(data, (int, float)) else 0.0
        elif name == PAGE_TITLE:
            # Kept while the next entry opens (the tag is gone until its hook sets it again). Only an entry of the
            # open page's playlist gives it: not a tag of the last page's entry that arrives after another
            # address was asked for (its loadfile forgets the entries; its manifest may still be read).
            title = _page_title(data) if isinstance(data, str) else ''
            backend = self.backend
            if title and self.waiting is None and backend.current_entry in getattr(backend, 'expanded', set()):
                self.page_title = title
        elif name == PAGE_LIVE:
            # Only the open address's video: not a tag that arrives while another address's manifest is read.
            # Gone (its video ended; the next entry of the page's playlist sets its own): live no longer.
            live = isinstance(data, str) and data.strip().lower() == 'true'
            if live and not self.live and self.waiting is None and self.window.stream_url:
                self.live = self.page_live = True
                self.window._player_note('stream: live, as its page says')
                self.window._show_clock()
                self._page_parts()
            elif not live and self.page_live:
                self.live = self.page_live = False
                self._page_forget()
                self.window._show_clock()
        elif name == 'media-title':
            self.media_title(data)
        elif name == 'sid':
            self.window._send_sub_delay()

    def event(self, message):
        event = message.get('event')
        backend = self.backend
        if event == 'start-file':
            entry = message.get('playlist_entry_id')
            if entry is not None and entry in getattr(backend, 'expanded', set()) and self.window.stream_url:
                # mpv opens an entry of the page's playlist itself: the window shows it opening, and
                # keeps it at its end (keep-open=always), so Up next counts down to the next one.
                self.window.loading, self.window.loaded = True, False
                queue = queue_of(self.window)
                if queue is not None and queue.shuffle:
                    entries = self.page_entries(pending=True)
                    at = next((item.index for item in entries if item.id == entry), None)
                    if at is not None:
                        self.play_order(entries, at)
                again, self.requality_entry = entry == self.requality_entry, None
                self.window.status.setText('Changing quality…' if again else 'Opening video…')
                backend.set('file-local-options/keep-open', 'always')
                self.page_url = self.page_url or self.window.stream_url
        elif event == 'end-file' and message.get('reason') == 'redirect':
            self._expanded(message)
        elif event == 'file-loaded':
            if self.recent_pending:
                url, self.recent_pending = self.recent_pending, ''
                expanded = backend.current_entry in getattr(backend, 'expanded', set())
                self.remember(url, '' if expanded else self.window.stream_title)

    def _expanded(self, message):
        """Replace the redirected row in place until mpv gives the playlist with its names and addresses."""
        inserted = [{'id': entry} for entry in message.get('inserted_ids', ())]
        if inserted:
            parent = message.get('playlist_entry_id')
            ids = [row.get('id') for row in self.playlist]
            if parent in ids:
                at = ids.index(parent)
                inserted = self.playlist[:at] + inserted + self.playlist[at + 1:]
            self._set_playlist(inserted)
        was_live, had_offset = self.live, self.sub_offset
        self.live, self.page_live, self.follow, self.sub_offset = False, False, None, None
        self._page_forget()
        self.stream, self.variant, self.colour = None, None, None
        if had_offset:
            self.window._send_sub_delay()
        if was_live:
            self.window._show_clock()

    def entry_failed(self, entry_id, reason):
        """An entry of the page's playlist could not open (local_ytdlp names the reason)."""
        self.failures[entry_id] = reason

    def file_closed(self):
        self.token += 1
        self._reset()
        self.failures, self.page_url = {}, ''

    def media_title(self, title):
        """The open address's title arrived (media-title): Recent addresses keeps it."""
        if self.recent_on and self.stream_url and not self.recent_pending and title:
            expanded = self.backend.current_entry in getattr(self.backend, 'expanded', set())
            address, _ = stripped(self.stream_url)
            for item in self.recent:
                if item['url'] == address and not expanded and _title(title):
                    item['title'] = _title(title)
                    self.settings.setValue('addresses/recent', json.dumps(self.recent, ensure_ascii=False))
                    break

    # -- dialogs (tests replace them)
    def ask_headers(self, text):
        value, ok = QInputDialog.getMultiLineText(self.window, HEADERS_TITLE,
                                                  'One header a line, such as Referer: https://example.com/', text)
        return value if ok else None

    def ask_text(self, title, label, text):
        from PySide6.QtWidgets import QLineEdit
        value, ok = QInputDialog.getText(self.window, title, label, QLineEdit.EchoMode.Normal, text)
        return value if ok else None


FEATURES = (StreamsFeature,)
