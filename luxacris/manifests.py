# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""HLS and DASH manifests read by the local player before mpv opens a stream (design 11.31).

What a manifest says that mpv learns only later, or never:
- the variants (HLS ``EXT-X-STREAM-INF``, DASH ``Representation``) with their height and bandwidth,
  so Quality picks one (``choose``) before mpv opens the stream: mpv's HLS demuxer opens only the
  variant ``hls-bitrate`` selects, so the choice has to be made before it;
- the colours of that variant (HLS ``VIDEO-RANGE``, ``CODECS`` and ``SUPPLEMENTAL-CODECS``; DASH's
  ``codecs``, ``supplementalCodecs`` and the CICP ``TransferCharacteristics`` property), so its
  first frames are handled as HDR before mpv decodes one (``colour``, a media_colour.Colour);
- whether it is live (an HLS media playlist without ``EXT-X-ENDLIST``, a DASH ``type="dynamic"``);
- where a WebVTT rendition's cues sit on the video's clock (``X-TIMESTAMP-MAP``), which mpv's
  HLS demuxer does not apply (measured: the cues are shown at their own times).

``read`` fetches the master manifest (one request, the address the user opened, with the request
headers the player sends there); ``follow`` the chosen variant's playlist and the first subtitle
segment. Each answer is capped (``LIMIT``), each request has ``TIMEOUT`` in all, the host's name
lookup included (the window waits at most local_addresses.MANIFEST_WAIT for the answer); anything
that does not parse gives None, never an exception. Only http and https, never a redirect to another scheme.
The request headers go only to the opened address's own site (host and port): not to playlists,
segments or redirect targets on another host (mpv itself sends them to all of those).
"""
from concurrent.futures import Future
from dataclasses import dataclass, field
import errno
import functools
import math
import os
import re
import select
import socket
import threading
import time
import urllib.error
import urllib.parse

from .media_colour import Colour, DolbyVision

# http.client, urllib.request (with email and ssl) and xml.etree are imported where a manifest is fetched or
# parsed: the player imports this module at start, and they would cost its first frame tens of ms
# (tests/test_startup_imports.py).

LIMIT = 1 << 20          # bytes of a manifest read at most (a long VOD playlist is a few hundred KiB)
VTT_HEAD = 4096          # bytes of a WebVTT segment read for its X-TIMESTAMP-MAP
TIMEOUT = 3.0            # s per request
USER_AGENT = 'libmpv'    # what mpv sends: the server answers the player's request as it answers mpv's
MPEG_CLOCK = 90000
WRAP = 1 << 33           # MPEG-TS timestamps wrap at 2^33 ticks


class ManifestError(Exception):
    """A manifest that could not be read; its text says why, in a few words."""


class PlainList(ManifestError):
    """An .m3u or .m3u8 address that is a plain list of addresses, not HLS: mpv opens it as a
    playlist of its own (its entries), so nothing of the manifest applies."""


@dataclass(frozen=True)
class Variant:
    url: str = ''
    bandwidth: int = 0
    width: int = 0
    height: int = 0
    codecs: str = ''
    video_range: str = ''        # HLS VIDEO-RANGE (SDR, PQ, HLG), '' when not given
    supplemental: str = ''       # HLS SUPPLEMENTAL-CODECS, DASH supplementalCodecs
    transfer: int | None = None  # DASH's CICP TransferCharacteristics
    primaries: int | None = None
    subtitles: str = ''          # HLS: the SUBTITLES group

    @property
    def video(self):
        return bool(self.height) or _codec(self.codecs) is not None


@dataclass(frozen=True)
class Rendition:
    """An HLS EXT-X-MEDIA of TYPE=SUBTITLES."""
    url: str
    group: str = ''
    language: str = ''
    name: str = ''


@dataclass(frozen=True)
class Stream:
    kind: str                                   # 'hls' or 'dash'
    variants: tuple = ()
    subtitles: tuple = ()                       # HLS subtitle renditions
    live: bool | None = None                    # None: not known yet (an HLS master: its variant says)
    master: bool = False                        # an HLS master playlist (variants), not a media playlist
    target: float = 0.0                         # a part's length: HLS EXT-X-TARGETDURATION of a media
                                                # playlist, a DASH MPD's last period's longest video part
                                                # (part_length)
    window: float = 0.0                         # a live media playlist's length in seconds


@dataclass(frozen=True)
class Follow:
    """What the chosen variant's playlist and the first subtitle segment said (follow)."""
    live: bool | None = None
    target: float = 0.0
    window: float = 0.0
    sub_offset: float | None = None             # s to add to the WebVTT cues' times (sub-delay)
    errors: tuple = field(default_factory=tuple)


def is_manifest(url):
    """'hls' or 'dash' for an address whose path names a manifest (.m3u8, .m3u, .mpd), else None."""
    try:
        path = urllib.parse.urlsplit(url).path.lower()
    except ValueError:
        return None
    if path.endswith(('.m3u8', '.m3u')):
        return 'hls'
    if path.endswith('.mpd'):
        return 'dash'
    return None


# ------------------------------------------------------------------ HLS
_ATTRIBUTE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^",]*)')


def attributes(text):
    return {key: value[1:-1] if value.startswith('"') else value for key, value in _ATTRIBUTE.findall(text)}


def _int(value):
    """A whole number, 0 for anything else (also inf and nan)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    return int(number) if math.isfinite(number) else 0


def _join(base, address):
    """``address`` against ``base``, None when it is no address (urljoin refuses it)."""
    try:
        return urllib.parse.urljoin(base, address)
    except ValueError:
        return None


HLS_TAGS = ('#EXT-X-STREAM-INF:', '#EXT-X-TARGETDURATION:', '#EXT-X-MEDIA-SEQUENCE:')


def parse_hls(text, base=''):
    """A Stream from an HLS playlist's text, or None when it is not one."""
    lines = [line.strip() for line in text.replace('\r', '').split('\n')]
    if not lines or not lines[0].lstrip('\ufeff').startswith('#EXTM3U'):
        return None
    if not any(line.startswith(HLS_TAGS) for line in lines):
        return None     # an extended M3U list (#EXTINF and addresses), not HLS (as FFmpeg's hls_probe)
    variants, subtitles, pending = [], [], None
    target, ended, vod, durations = 0.0, False, False, []
    for line in lines[1:]:
        if line.startswith('#EXT-X-STREAM-INF:'):
            pending = attributes(line.split(':', 1)[1])
        elif line.startswith('#EXT-X-MEDIA:'):
            media = attributes(line.split(':', 1)[1])
            uri = _join(base, media['URI']) if media.get('TYPE') == 'SUBTITLES' and media.get('URI') else None
            if uri:
                subtitles.append(Rendition(uri, media.get('GROUP-ID', ''), media.get('LANGUAGE', ''),
                                           media.get('NAME', '')))
        elif line.startswith('#EXT-X-TARGETDURATION:'):
            target = float(max(0, _int(line.split(':', 1)[1])))
        elif line.startswith('#EXTINF:'):
            try:
                duration = float(line.split(':', 1)[1].split(',', 1)[0])
            except ValueError:
                continue
            if math.isfinite(duration) and duration >= 0:
                durations.append(duration)
        elif line == '#EXT-X-ENDLIST':
            ended = True
        elif line.startswith('#EXT-X-PLAYLIST-TYPE:'):
            vod = line.split(':', 1)[1].strip().upper() == 'VOD'
        elif line and not line.startswith('#') and pending is not None:
            address = _join(base, line)
            if address is None:         # no address: the variant is left out
                pending = None
                continue
            width, _, height = pending.get('RESOLUTION', '').partition('x')
            variants.append(Variant(address, _int(pending.get('BANDWIDTH')), _int(width),
                                    _int(height), pending.get('CODECS', ''), pending.get('VIDEO-RANGE', '').upper(),
                                    pending.get('SUPPLEMENTAL-CODECS', ''), subtitles=pending.get('SUBTITLES', '')))
            pending = None
    if variants:
        return Stream('hls', tuple(variants), tuple(subtitles), master=True)
    live = not (ended or vod)
    return Stream('hls', live=live, target=target, window=sum(durations) if live else 0.0)


# ------------------------------------------------------------------ DASH
CICP = 'urn:mpeg:mpegB:cicp:'


def _local(tag):
    return tag.rsplit('}', 1)[-1]


def _attribute(element, name):
    """An attribute by its local name, whatever its namespace (scte214:supplementalCodecs)."""
    for key, value in element.attrib.items():
        if _local(key) == name:
            return value
    return ''


_DURATION = re.compile(r'P(?:(\d+(?:\.\d+)?)D)?(?:T(?=\d)(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?)?')


def _seconds(text):
    """An xs:duration without years or months (``PT2S``, ``PT1M30.5S``, ``P1DT2H``) in seconds, 0.0 for anything
    else."""
    match = _DURATION.fullmatch((text or '').strip())
    if not match or not any(match.groups()):
        return 0.0
    days, hours, minutes, seconds = (float(group or 0) for group in match.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds


def _positive(value):
    """A finite number above 0, else 0.0."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) and number > 0 else 0.0


def part_length(root, period, adaptation, representation):
    """A DASH representation's part length in seconds. Its segments (SegmentTemplate or SegmentList) of the
    nearest of the Representation, its AdaptationSet and the Period that gives one: their ``duration``, else the
    longest entry of their SegmentTimeline, over the nearest ``timescale``; else the MPD's
    ``maxSegmentDuration``. A length that is no finite number above 0 is passed over for the next; 0.0 when
    none says."""
    lists = [child for element in (representation, adaptation, period) if element is not None for child in element
             if _local(child.tag) in ('SegmentTemplate', 'SegmentList')]
    scale = next((_positive(e.get('timescale')) for e in lists if _positive(e.get('timescale'))), 0.0) or 1.0
    for element in lists:
        duration = _positive(element.get('duration'))
        if not duration:
            timeline = next((t for t in element if _local(t.tag) == 'SegmentTimeline'), None)
            duration = max((_positive(s.get('d')) for s in (timeline if timeline is not None else ())
                            if _local(s.tag) == 'S'), default=0.0)
        if duration and _positive(duration / scale):
            return _positive(duration / scale)
    return _positive(_seconds(root.get('maxSegmentDuration')))


def _videos(period):
    """(AdaptationSet, Representation) for each video representation of ``period``."""
    for adaptation in (period if period is not None else ()):
        if _local(adaptation.tag) != 'AdaptationSet':
            continue
        kind = adaptation.get('contentType') or adaptation.get('mimeType', '').split('/', 1)[0]
        for representation in adaptation:
            if _local(representation.tag) != 'Representation':
                continue
            mime = representation.get('mimeType') or adaptation.get('mimeType', '')
            codecs = representation.get('codecs') or adaptation.get('codecs', '')
            if (kind or mime.split('/', 1)[0]) == 'video' or _codec(codecs) is not None:
                yield adaptation, representation


def _properties(element):
    found = {}
    for child in element:
        if _local(child.tag) in ('SupplementalProperty', 'EssentialProperty'):
            scheme = child.get('schemeIdUri', '')
            if scheme.startswith(CICP):
                found[scheme[len(CICP):]] = _int(child.get('value'))
    return found


def parse_dash(text, base=''):
    """A Stream from a DASH MPD's text (its first period's video representations; a live one's part length from
    its last period that gives one, where its newest parts are), or None."""
    if '<MPD' not in text[:4096]:
        return None
    if re.search(r'<!(DOCTYPE|ENTITY)', text, re.I):
        return None          # no document type definitions: nothing a manifest needs, and entity expansion
    import xml.etree.ElementTree as ElementTree
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError:
        return None
    if _local(root.tag) != 'MPD':
        return None
    variants = []
    periods = [child for child in root if _local(child.tag) == 'Period']
    for adaptation, representation in _videos(periods[0] if periods else None):
        own = {**_properties(adaptation), **_properties(representation)}
        codecs = representation.get('codecs') or adaptation.get('codecs', '')
        variants.append(Variant('', _int(representation.get('bandwidth')),
                                _int(representation.get('width') or adaptation.get('width')),
                                _int(representation.get('height') or adaptation.get('height')), codecs,
                                supplemental=_attribute(representation, 'supplementalCodecs')
                                or _attribute(adaptation, 'supplementalCodecs'),
                                transfer=own.get('TransferCharacteristics'),
                                primaries=own.get('ColourPrimaries')))
    # The last period whose video gives a part length (a last one may be audio only, or an ad's placeholder).
    target = next((length for length in (max((part_length(root, period, adaptation, representation)
                                              for adaptation, representation in _videos(period)), default=0.0)
                                         for period in reversed(periods)) if length), 0.0)
    return Stream('dash', tuple(variants), live=root.get('type', 'static') == 'dynamic', target=target)


def parse(text, kind, base=''):
    return parse_hls(text, base) if kind == 'hls' else parse_dash(text, base)


# ------------------------------------------------------------------ the variant Quality picks
def choose(stream, height):
    """The video variant mpv will play with Quality's ``height`` (None: Best). HLS: the highest
    bandwidth (mpv's hls-bitrate=max, Best), else the highest bandwidth among the tallest
    variants up to ``height``; none that low: the lowest. DASH: the tallest (then highest
    bandwidth) up to ``height``, which luxacris/mpv_scripts/stream_quality.lua selects; Best: the
    tallest. None when there is no video variant."""
    videos = [v for v in stream.variants if v.video]
    if not videos:
        return None
    if stream.kind == 'hls' and height is None:
        return max(videos, key=lambda v: v.bandwidth)
    fitting = [v for v in videos if height is None or (v.height and v.height <= height)]
    if not fitting:
        return min(videos, key=lambda v: (v.height or 0, v.bandwidth))
    return max(fitting, key=lambda v: (v.height, v.bandwidth))


def tied(stream, variant):
    """The variants mpv could take for ``variant`` (HLS: the same bandwidth; DASH: the same height and
    bandwidth): when they differ in colour, the manifest does not say what plays."""
    if stream.kind == 'hls':
        return [v for v in stream.variants if v.video and v.bandwidth == variant.bandwidth]
    return [v for v in stream.variants if v.video and (v.height, v.bandwidth) == (variant.height, variant.bandwidth)]


# ------------------------------------------------------------------ colours
CODECS = {'avc1': 'h264', 'avc3': 'h264', 'hvc1': 'hevc', 'hev1': 'hevc', 'dvh1': 'hevc', 'dvhe': 'hevc',
          'av01': 'av1', 'dav1': 'av1', 'dva1': 'av1', 'vp09': 'vp9', 'vp08': 'vp8'}
DV_CODECS = ('dvh1', 'dvhe', 'dav1', 'dva1')
RANGES = {'PQ': 16, 'HLG': 18, 'SDR': 1}
# HLS SUPPLEMENTAL-CODECS brands: the Dolby Vision base layer's signal compatibility.
BRANDS = {'db1p': 1, 'db2g': 2, 'db4h': 4}
COMPATIBILITY = {16: 1, 18: 4, 1: 2}


def _codec(codecs):
    """mpv's name of the first video codec in a CODECS list ('hevc', 'h264', …), else None."""
    for item in codecs.split(','):
        name = CODECS.get(item.strip().split('.', 1)[0].lower())
        if name:
            return name
    return None


def _dolby_vision(text):
    """(profile, level, compatibility brand id) of the first Dolby Vision entry in a codecs text."""
    for item in re.split(r'[,\s]+', text):
        head, _, brand = item.partition('/')
        parts = head.split('.')
        if parts[0].lower() in DV_CODECS and len(parts) >= 2:
            try:
                return int(parts[1]), int(parts[2]) if len(parts) > 2 else 0, BRANDS.get(brand.lower(), 0)
            except ValueError:
                return None
    return None


def colour(variant):
    """The media_colour.Colour ``variant`` declares (source 'manifest'), or None when its manifest
    says too little: a range that is not given for a codec that can carry HDR."""
    if variant is None:
        return None
    dv = _dolby_vision(variant.codecs) or _dolby_vision(variant.supplemental)
    codec = _codec(variant.codecs)
    transfer = variant.transfer if variant.transfer is not None else RANGES.get(variant.video_range)
    if codec is None:
        return None
    if transfer is None and dv is None:
        if codec != 'h264':
            return None         # HEVC, AV1 or VP9 without a range: either kind
        transfer = 1            # H.264 is SDR in HLS and DASH as packaged (no HDR range named)
    dolby_vision = None
    if dv is not None:
        profile, level, brand = dv
        compatibility = (brand or COMPATIBILITY.get(transfer, 0)) if profile != 5 else 0
        dolby_vision = DolbyVision(profile, level, rpu=True, compatibility=compatibility)
        if transfer is None:
            transfer = 16 if profile == 5 else None
    primaries = variant.primaries if variant.primaries is not None else (9 if transfer in (16, 18) else None)
    return Colour(codec, transfer, primaries, 'manifest', dolby_vision, known=transfer is not None)


def predicted(stream, height):
    """(Colour or None, the variant) for Quality's ``height``: None when variants mpv could take
    differ in kind."""
    variant = choose(stream, height)
    if variant is None:
        return None, None
    found = colour(variant)
    kinds = {(c.kind if c else None, bool(c and c.dolby_vision)) for c in map(colour, tied(stream, variant))}
    return (found if len(kinds) == 1 else None), variant


# ------------------------------------------------------------------ WebVTT timing
_MAP = re.compile(r'X-TIMESTAMP-MAP=([^\r\n]*)')


def _clock(text):
    """Seconds of a WebVTT time (hh:mm:ss.ttt or mm:ss.ttt), None when it is not one (a negative
    or not finite part included)."""
    parts = text.strip().split(':')
    try:
        seconds = 0.0
        for part in parts[:-1]:
            if int(part) < 0:
                return None
            seconds = seconds * 60 + int(part)
        last = float(parts[-1])
    except ValueError:
        return None
    return seconds * 60 + last if math.isfinite(last) and last >= 0 else None


def vtt_offset(head):
    """The seconds to add to a WebVTT segment's cue times, from its X-TIMESTAMP-MAP (MPEGTS minus
    LOCAL), or None without one. mpv shows the cues at their own times."""
    match = _MAP.search(head)
    if not match:
        return None
    values = dict(part.split(':', 1) for part in match.group(1).replace(' ', '').upper().split(',') if ':' in part)
    try:
        ticks = int(values.get('MPEGTS', 'x'))
    except ValueError:
        return None
    local = _clock(values.get('LOCAL', '00:00:00.000'))
    if local is None or ticks < 0:
        return None
    return round((ticks % WRAP) / MPEG_CLOCK - local, 3)


def first_segment(text, base):
    """The first media segment's address in an HLS media playlist, or None."""
    for line in text.replace('\r', '').split('\n'):
        line = line.strip()
        if line and not line.startswith('#'):
            return _join(base, line)
    return None


# ------------------------------------------------------------------ fetching
CONNECT_STAGGER = 0.25   # s before the next of a host's addresses is tried as well (RFC 8305)
_CONNECTING = {errno.EINPROGRESS, errno.EWOULDBLOCK, getattr(errno, 'WSAEWOULDBLOCK', 10035)}
CHUNK = 4096            # bytes a read waits for at most: a slow answer meets the deadline between them


def site(url):
    """(host, port, scheme) of ``url``, the scope of the request headers in the player's own reads."""
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or '').lower()
        return host, parts.port or (443 if parts.scheme == 'https' else 80), parts.scheme.lower()
    except ValueError:
        return '', 0, ''


def same_site(origin, url):
    """True when ``url`` is on ``origin``'s site (``site``'s (host, port, scheme)): the same host, port
    and scheme, or the same host's https on 443 for an http origin on port 80 (an upgrade to https). Any
    other change of port, host or scheme (https to http too) is another site."""
    found = site(url)
    if found == origin:
        return True
    return (found[0] == origin[0] and origin[1:] == (80, 'http') and found[1:] == (443, 'https'))


def _check(url):
    """Every address a read reaches, the first and each redirect's (tests/conftest.py keeps them local)."""


class _Deadline:
    """One request's overall time: the sockets it opened are shut at the deadline, so a server that
    answers a byte at a time cannot hold the read past it."""

    def __init__(self, seconds):
        self.end = time.monotonic() + seconds
        self.expired = False
        self.sockets = []
        self.timer = threading.Timer(seconds, self._expire)
        self.timer.daemon = True
        self.timer.start()

    def left(self):
        return self.end - time.monotonic()

    def _expire(self):
        self.expired = True
        for sock in self.sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def watch(self, sock):
        self.sockets.append(sock)
        if self.expired:
            self._expire()

    def close(self):
        self.timer.cancel()

    def lookup(self, host, port):
        """socket.getaddrinfo within the time left: a lookup Windows' resolver has not answered by the deadline
        ends the request as timed out. Its thread, which nothing can stop, ends on its own and its answer is
        dropped."""
        found = {}

        def look():
            try:
                found['infos'] = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
            except Exception as error:      # raised on the caller's thread (a malformed name: UnicodeError)
                found['error'] = error
        thread = threading.Thread(target=look, name='manifest lookup', daemon=True)
        thread.start()
        thread.join(max(0.0, self.left()))
        if thread.is_alive():
            raise socket.timeout('timed out looking up the address')
        if 'error' in found:
            raise found['error']
        return found['infos']

    def connect(self, address, timeout=None, source_address=None, *args):
        """socket.create_connection, the host's addresses raced (RFC 8305's Happy Eyeballs): the next
        one starts CONNECT_STAGGER after the last, the first connected wins. localhost's ::1 comes
        first on Windows, and a refused connect there takes about 2 s (Windows tries again)."""
        host, port = address
        infos = self.lookup(host, port)
        trying, error, index, start_next = [], None, 0, time.monotonic()
        try:
            while self.left() > 0 and (trying or index < len(infos)):
                now = time.monotonic()
                if index < len(infos) and (not trying or now >= start_next):
                    family, kind, proto, _, sockaddr = infos[index]
                    index += 1
                    start_next = now + CONNECT_STAGGER
                    sock = socket.socket(family, kind, proto)
                    try:
                        sock.setblocking(False)
                        if source_address:
                            sock.bind(source_address)
                        code = sock.connect_ex(sockaddr)
                    except OSError as failed:
                        error = failed
                        sock.close()
                        continue
                    if code == 0:
                        return self._won(sock, trying)
                    if code not in _CONNECTING:
                        error = OSError(code, os.strerror(code))
                        sock.close()
                        continue
                    trying.append(sock)
                    continue
                wait = self.left()
                if index < len(infos):
                    wait = min(wait, start_next - now)
                _, done, failed = select.select([], trying, trying, max(0.0, wait))
                for sock in set(done) | set(failed):
                    code = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                    if code == 0 and sock not in failed:
                        trying.remove(sock)
                        return self._won(sock, trying)
                    error = OSError(code, os.strerror(code)) if code else OSError('connect failed')
                    trying.remove(sock)
                    sock.close()
        finally:
            for sock in trying:
                sock.close()
        raise error or socket.timeout('timed out')

    def _won(self, sock, others):
        for other in others:
            other.close()
        others.clear()
        sock.setblocking(True)
        sock.settimeout(max(0.01, self.left()))
        self.watch(sock)
        return sock


def _connection(base, deadline):
    class Connection(base):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._create_connection = deadline.connect

        def connect(self):
            # The socket reads go through once connected: over https the TLS socket (wrapping
            # detaches the TCP one the deadline watched), through a proxy's tunnel too.
            super().connect()
            self.sock.settimeout(max(0.01, deadline.left()))
            deadline.watch(self.sock)
    return Connection


@functools.cache
def _handlers():
    """fetch's urllib handlers (_Http, _Https, _Redirect), defined at the first fetch (the imports above)."""
    import http.client
    import urllib.request

    class _Http(urllib.request.HTTPHandler):
        def __init__(self, deadline):
            super().__init__()
            self.deadline = deadline

        def http_open(self, req):
            return self.do_open(_connection(http.client.HTTPConnection, self.deadline), req)

    class _Https(urllib.request.HTTPSHandler):
        def __init__(self, deadline):
            super().__init__()
            self.deadline = deadline

        def https_open(self, req):
            return self.do_open(_connection(http.client.HTTPSConnection, self.deadline), req,
                                context=self._context)

    class _Redirect(urllib.request.HTTPRedirectHandler):
        """Only http(s) targets; the request headers go no further than the site they were given for
        (urllib would copy them to any host a redirect names)."""

        def __init__(self, origin):
            super().__init__()
            self.origin = origin

        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if urllib.parse.urlsplit(newurl).scheme not in ('http', 'https'):
                raise ManifestError('it redirects to another kind of address')
            _check(newurl)
            new = super().redirect_request(req, fp, code, msg, headers, newurl)
            if new is not None and not same_site(self.origin, newurl):
                for name in list(new.headers):
                    new.remove_header(name)
                new.add_header('User-Agent', USER_AGENT)
            return new

    return {'_Http': _Http, '_Https': _Https, '_Redirect': _Redirect}


def __getattr__(name):
    """manifests._Http, _Https and _Redirect, as before they were defined on first use (_handlers)."""
    if name in ('_Http', '_Https', '_Redirect'):
        return _handlers()[name]
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


def _headers(headers):
    found = {'User-Agent': USER_AGENT}
    for name, value in headers or ():
        found[name] = value
    return found


class Answer(str):
    """fetch's text, with ``url`` the address it came from after any redirect. The addresses in it
    are still taken from the address asked for (``base_of``): mpv does so (measured: a 302 from
    C/only/r.m3u8 to B/vod.m3u8 made it ask C/only/v1080/...)."""

    def __new__(cls, text, url):
        answer = super().__new__(cls, text)
        answer.url = url
        return answer


def base_of(text, url):
    """The base of the relative addresses in ``text`` fetched from ``url``: ``url`` itself, as mpv."""
    return url


def environment_proxies(host=None):
    """The player's environment routes. ProxyHandler checks no_proxy on each request
    and redirect. A client choosing the route itself supplies the destination host."""
    from urllib.request import getproxies_environment, proxy_bypass_environment
    proxies = getproxies_environment()
    if 'http' in proxies:
        proxies.setdefault('https', proxies['http'])
    return {} if host and proxy_bypass_environment(host, proxies) else proxies


def fetch(url, headers=(), limit=LIMIT, timeout=TIMEOUT, cut=False, origin=None):
    """The text at ``url`` (UTF-8, at most ``limit`` bytes; a longer answer is refused, or with
    ``cut`` its first ``limit`` bytes are kept: a WebVTT segment's head). ``headers`` go only to
    ``origin``'s site (host and port, or its https on 443 for port 80: ``same_site``; default:
    ``url``'s own), never to another host or port the address or a redirect names. ``timeout`` is the whole request's,
    each host name's lookup included (_Deadline.lookup). Only environment proxies are used.
    HTTPS uses ``https_proxy`` when set and otherwise uses ``http_proxy``. Hosts in ``no_proxy`` go direct.
    Raises ManifestError with a short reason."""
    import http.client
    import urllib.request       # binds urllib here: the first statement, before any use of urllib.parse
    if urllib.parse.urlsplit(url).scheme not in ('http', 'https'):
        raise ManifestError('not a web address')
    _check(url)
    origin = site(url) if origin is None else site(origin)
    # a class set on the module (manifests._Http = ..., a test's patch) is the one used
    handlers = {name: globals().get(name) or handler for name, handler in _handlers().items()}
    deadline = _Deadline(timeout)
    opener = urllib.request.OpenerDirector()
    for handler in (urllib.request.ProxyHandler(environment_proxies()),
                    urllib.request.UnknownHandler(), handlers['_Http'](deadline), handlers['_Https'](deadline),
                    urllib.request.HTTPDefaultErrorHandler(), handlers['_Redirect'](origin),
                    urllib.request.HTTPErrorProcessor()):
        opener.add_handler(handler)
    request = urllib.request.Request(url, headers=_headers(headers if same_site(origin, url) else ()))
    try:
        with opener.open(request, timeout=timeout) as answer:
            final = answer.geturl() or url
            data = b''
            while len(data) <= limit:
                if deadline.left() <= 0:
                    raise ManifestError('timed out')
                chunk = answer.read1(min(CHUNK, limit + 1 - len(data)))
                if not chunk:
                    break
                data += chunk
    except ManifestError:
        raise
    except urllib.error.HTTPError as error:
        raise ManifestError(f'HTTP {error.code}') from None
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as error:
        reason = getattr(error, 'reason', error)
        timed_out = deadline.expired or 'timed out' in str(reason) or isinstance(reason, TimeoutError)
        raise ManifestError('timed out' if timed_out else 'no answer') from None
    finally:
        deadline.close()
    if deadline.expired and not cut and len(data) <= limit:
        raise ManifestError('timed out')     # the answer was cut short at the deadline
    if len(data) > limit and not cut:
        raise ManifestError('it is too large')
    return Answer(data[:limit].decode('utf-8', errors='replace'), final)


def read(url, headers=()):
    """The Stream of the manifest at ``url`` (is_manifest's kind). Raises ManifestError."""
    kind = is_manifest(url)
    if kind is None:
        raise ManifestError('not a manifest address')
    text = fetch(url, headers)
    stream = parse(text, kind, base_of(text, url))
    if stream is None:
        if kind == 'hls' and (text.lstrip('\ufeff \r\n').startswith('#EXTM3U')
                              or urllib.parse.urlsplit(url).path.lower().endswith('.m3u')):
            raise PlainList('a plain list of addresses, not HLS')
        raise ManifestError(f"it is not an {'HLS playlist' if kind == 'hls' else 'MPD'}")
    return stream


def follow(stream, variant, headers=(), origin=''):
    """Follow: the chosen HLS variant's playlist (live or not, its window) and the first segment of
    the variant's WebVTT rendition (its X-TIMESTAMP-MAP). ``headers`` go only to ``origin``'s site
    (the address opened; none without it), not to the playlists or segments of another host.
    Never raises: what failed is in errors."""
    headers = headers if origin else ()
    live, target, window, offset, errors = stream.live, stream.target, stream.window, None, []
    if stream.kind != 'hls':
        return Follow(live, target, window)
    if stream.master and variant is not None and variant.url:
        try:
            text = fetch(variant.url, headers, origin=origin)
            media = parse_hls(text, base_of(text, variant.url))
            if media is not None and not media.master:
                live, target, window = media.live, media.target, media.window
        except Exception as error:      # a ManifestError, or anything a hostile answer causes
            errors.append(f'variant playlist: {error}')
    group = variant.subtitles if variant is not None else ''
    rendition = next((r for r in stream.subtitles if not group or r.group == group), None)
    if rendition is not None:
        try:
            playlist = fetch(rendition.url, headers, origin=origin)
            segment = first_segment(playlist, base_of(playlist, rendition.url))
            if segment is not None and segment.lower().split('?', 1)[0].endswith(('.vtt', '.webvtt')):
                offset = vtt_offset(fetch(segment, headers, limit=VTT_HEAD, cut=True, origin=origin))
        except Exception as error:      # a ManifestError, or anything a hostile answer causes
            errors.append(f'subtitles: {error}')
    return Follow(live, target, window, offset, tuple(errors))


def read_async(url, headers=()):
    """(read's Future: a Stream or a ManifestError, a function starting follow on the same thread
    for the chosen variant, returning its Future). Tests replace it (tests/conftest.py)."""
    first, rest = Future(), Future()
    chosen = Future()

    def run():
        try:
            stream = read(url, headers)
        except Exception as error:      # ManifestError, or anything a hostile answer causes
            first.set_result(error if isinstance(error, ManifestError) else ManifestError('it does not parse'))
            rest.set_result(None)
            return
        first.set_result(stream)
        try:
            variant = chosen.result(timeout=30)
            rest.set_result(follow(stream, variant, headers, url) if variant is not False else None)
        except Exception:
            rest.set_result(None)
    threading.Thread(target=run, name='luxacris-manifest', daemon=True).start()

    def then(variant):
        """Continue with ``variant`` (False: stop); the Future of follow's answer."""
        if not chosen.done():
            chosen.set_result(variant)
        return rest
    return first, then
