# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Pure helpers for local files: folders, track labels, languages and video info."""
import math
from dataclasses import dataclass, field
import os
import re
from bisect import bisect_left
from pathlib import Path

from PySide6.QtCore import QLocale

from .subtitles import language, language_name


VIDEO_EXTENSIONS = frozenset((
    '.mkv', '.mk3d', '.m2ts', '.mts', '.ts', '.mp4', '.m4v', '.mov', '.avi', '.webm', '.wmv',
    '.mpg', '.mpeg', '.vob', '.ogv', '.flv', '.3gp', '.y4m',
    # Played in tests/test_file_types_mpv.py (each the bundled mpv can write): transport
    # streams (.m2t, .tp, .trp), program streams (.m2p, .mpe, HD DVD's .evo), ASF and Windows Media
    # Center recordings (.asf, .wtv), RealMedia, 3GPP2, DivX, QuickTime, MXF, DV, F4V, OGM.
    # Raw elementary streams (.h264, .hevc, .m2v) are not containers: not listed.
    '.m2t', '.tp', '.trp', '.m2p', '.mpe', '.evo', '.asf', '.wtv', '.rm', '.rmvb', '.3g2',
    '.divx', '.qt', '.mxf', '.dv', '.f4v', '.ogm'))
# ".ts" is also TypeScript and ".y4m" is a raw test format: never offered in "Open with".
ASSOCIATED_EXTENSIONS = tuple(sorted(VIDEO_EXTENSIONS - {'.ts', '.y4m'}))
SUBTITLE_EXTENSIONS = frozenset(('.srt', '.ass', '.ssa', '.vtt', '.sup', '.sub', '.idx'))

NO_LANGUAGE = frozenset(('', 'und', 'mis', 'zxx', 'mul'))
LABEL_LIMIT = 70


# ---------------------------------------------------------------- folders

def is_video(path):
    return Path(str(path)).suffix.lower() in VIDEO_EXTENSIONS


def natural_key(name):
    """Casefolded, with digit runs compared as numbers: "Ep 2" < "Ep 10"."""
    name = str(name)
    parts = re.split(r'([0-9]+)', name.casefold())
    parts[1::2] = [int(part) for part in parts[1::2]]
    return tuple(parts), name.casefold(), name


def _same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _videos(folder):
    try:
        with os.scandir(folder) as entries:
            found = [Path(entry.path) for entry in entries
                     if is_video(entry.name) and entry.is_file()]
    except OSError:
        return []
    return sorted(found, key=lambda p: natural_key(p.name))


def siblings(path):
    """Videos in the folder of ``path``, in natural order."""
    return _videos(Path(str(path)).parent)


def neighbor(path, step):
    """The video ``step`` places away in the folder, or None past either end.

    A current file that vanished is placed by its name among the remaining files.
    """
    path = Path(str(path))
    if not is_video(path) or not step:
        return None
    videos = siblings(path)
    index = next((i for i, video in enumerate(videos) if _same(video, path)), None)
    if index is None:
        position = bisect_left([natural_key(v.name) for v in videos], natural_key(path.name))
        index = position - 1 if step > 0 else position
    target = index + step
    return videos[target] if 0 <= target < len(videos) else None


def first_video(folder):
    folder = Path(str(folder))
    if not folder.is_dir():
        return None
    videos = _videos(folder)
    return videos[0] if videos else None


# ---------------------------------------------------------------- seasons (WP-D)

# "Season 2", "Series 2" (UK), "Staffel 2", "Saison 2", "Temporada 2", "S02",
# also inside release names ("Show.Name.S02.2160p.UHD.BluRay.REMUX").
_SEASON = re.compile(r'(?:^|(?<=[\s._\-\[(]))(?:(?:season|series|staffel|saison|temporada|stagione|seizoen)'
                     r'[\s._-]*|s)(\d{1,3})(?=$|[\s._\-\])])', re.IGNORECASE)
_SPECIALS = re.compile(r'\b(?:specials?|extras?|featurettes?|bonus)\b', re.IGNORECASE)
_EPISODE = re.compile(r'(?<![a-z0-9])s(\d{1,3})[\s._-]*e(\d{1,4})(?!\d)', re.IGNORECASE)
_EPISODE_X = re.compile(r'(?<![a-z0-9])(\d{1,2})x(\d{2,3})(?![a-z0-9])', re.IGNORECASE)


def _plain(text):
    """Casefolded letters and digits only: "Show.Name." == "show name"."""
    return ''.join(ch for ch in str(text).casefold() if ch.isalnum())


def season_info(name):
    """(show prefix, season number) of a season folder name, or None. Specials
    (Season 0, "Specials", "Extras") are not seasons: navigation skips them."""
    name = str(name)
    if _SPECIALS.search(name):
        return None
    match = None
    for match in _SEASON.finditer(name):
        pass  # the last token: "Series Name Season 2" has its number at the end
    if match is None or int(match.group(1)) == 0:
        return None
    return _plain(name[:match.start()]), int(match.group(1))


def episode_code(name):
    """"S02E01" from an episode's file name ("Show.S02E01.mkv", "Show 2x01.mkv"), or None."""
    stem = Path(str(name)).stem
    match = _EPISODE.search(stem) or _EPISODE_X.search(stem)
    return f'S{int(match.group(1)):02d}E{int(match.group(2)):02d}' if match else None


def episode_text(name):
    """The episode code as `name` writes it ("S02E01", "s2.e1", "2x01"), or ''."""
    match = _EPISODE.search(str(name)) or _EPISODE_X.search(str(name))
    return match.group(0) if match else ''


def show_key(path):
    """What groups a show's episodes (home page): the show folder for files in a
    season folder, the folder and title for "Show S01E02" files, else None (films
    are never grouped)."""
    path = Path(str(path))
    info = season_info(path.parent.name)
    if info is not None:
        return os.path.normcase(str(path.parent.parent)), info[0]
    match = _EPISODE.search(path.stem) or _EPISODE_X.search(path.stem)
    if match:
        return os.path.normcase(str(path.parent)), _plain(path.stem[:match.start()])
    return None


def season_neighbor(path, step):
    """``neighbor``, continuing into the adjacent season folder of the same show
    past either end (Show/Season 1/… → Show/Season 2/first video; backwards the
    previous season's last video). Specials and empty seasons are skipped."""
    found = neighbor(path, step)
    if found is not None or not step or not is_video(path):
        return found
    folder = Path(str(path)).parent
    info = season_info(folder.name)
    if info is None:
        return None
    prefix, number = info
    try:
        with os.scandir(folder.parent) as entries:
            seasons = [(season_info(entry.name), entry.name, Path(entry.path)) for entry in entries
                       if entry.is_dir()]
    except OSError:
        return None
    later = step > 0
    candidates = sorted(((other[1], natural_key(name), where) for other, name, where in seasons
                         if other is not None and other[0] == prefix
                         and (other[1] > number if later else other[1] < number)), reverse=not later)
    for _, _, season in candidates:
        videos = _videos(season)
        if videos:
            return videos[0] if later else videos[-1]
    return None


# ---------------------------------------------------------------- discs (design 9.2 WP-C)

# Disc images open but are never associated ("Open with"): not in VIDEO_EXTENSIONS.
DISC_IMAGE_EXTENSIONS = frozenset(('.iso',))
DISC_KINDS = ('bluray', 'dvd')
ISO_SCAN = 4 << 20   # bytes of an image searched for its top folder names


@dataclass(frozen=True)
class MediaTarget:
    """What opening a path plays. ``path`` is what the library keys: the file, the
    disc's root folder (the one holding BDMV or VIDEO_TS) or the disc image.
    ``title``: the Blu-ray playlist (``bd://mpls/<title>``) once chosen."""
    path: str
    kind: str = 'file'   # 'file', 'bluray' or 'dvd'
    title: int | None = None

    @property
    def disc(self):
        return self.kind in DISC_KINDS


def disc_root(folder):
    """(kind, root) for a disc folder (its root, BDMV or VIDEO_TS), else None."""
    folder = Path(str(folder))
    for root in (folder, folder.parent) if folder.name.casefold() in ('bdmv', 'video_ts') else (folder,):
        if (root / 'BDMV' / 'index.bdmv').is_file():
            return 'bluray', root
        if (root / 'VIDEO_TS' / 'VIDEO_TS.IFO').is_file():
            return 'dvd', root
    return None


def iso_kind(path):
    """'dvd' or 'bluray' for a disc image, from the top folder names its file
    system lists near the start (ISO 9660 records, UDF identifiers); a Blu-ray
    is assumed when neither is found (UDF-only images keep them further in)."""
    try:
        with open(path, 'rb') as stream:
            head = stream.read(ISO_SCAN)
    except OSError:
        return 'bluray'
    return 'dvd' if b'VIDEO_TS' in head and b'BDMV' not in head else 'bluray'


DISC_INDEX_FILES = ('index.bdmv', 'movieobject.bdmv', 'video_ts.ifo')


def disc_path(path):
    """The path a disc among opened paths is played and remembered by (its root
    folder, or the image), else None. Unlike media_target, no image is read."""
    path = Path(str(path))
    if path.is_dir():
        found = disc_root(path)
    elif path.name.casefold() in DISC_INDEX_FILES and path.is_file():
        found = disc_root(path.parent)
    else:
        return os.path.abspath(path) if path.suffix.lower() in DISC_IMAGE_EXTENSIONS and path.is_file() else None
    return os.path.abspath(found[1]) if found else None


def media_name(path):
    """A path's display name: a file's or folder's whole name (a dotted release
    folder keeps its last part), "Disc (E:)" for a drive root (a mounted image
    or a disc drive)."""
    path = Path(str(path))
    if path.name:
        return path.name
    drive = path.drive.rstrip('\\/')
    return f'Disc ({drive})' if drive else str(path)


STREAM_SCHEMES = ('http', 'https')
# Characters Windows refuses in a file name, and runs of white space.
_UNSAFE_NAME = re.compile(r'(?:[<>:"/\\|?*\x00-\x1f]|\s)+')


def stream_url(text):
    """The web address in ``text`` (a typed, pasted or dropped URL), or None: an
    http(s) address with a host. HLS and DASH play directly; a page goes through
    yt-dlp (design 11.15)."""
    from urllib.parse import urlsplit
    text = str(text or '').strip().strip('"').strip()
    if not text or any(c.isspace() for c in text):
        return None
    try:
        parts = urlsplit(text)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme.lower() not in STREAM_SCHEMES or not host:
        return None
    # mpv's ytdl hook and its HLS demuxer recognise only a lower-case scheme.
    return parts.scheme.lower() + text[len(parts.scheme):]


def stream_name(url, title=''):
    """A stream's display and file name: its title when mpv knows one, else the
    host and the last part of the address ("test-streams.mux.dev · x36xhzz"),
    safe as a Windows file name."""
    from urllib.parse import unquote, urlsplit
    name = str(title or '').strip()
    if not name or name == url:
        parts = urlsplit(str(url))
        stem = Path(unquote(parts.path.rstrip('/'))).stem
        name = ' · '.join(p for p in (parts.hostname or '', stem) if p)
    name = _UNSAFE_NAME.sub(' ', name).strip(' .')
    return name[:LABEL_LIMIT].rstrip() or 'Stream'


def media_target(path):
    """The MediaTarget for ``path``: a Blu-ray or DVD folder (its root, BDMV or
    VIDEO_TS folder, index.bdmv or VIDEO_TS.IFO), a disc image, or a file.
    None for a missing path or a folder that is not a disc."""
    path = Path(str(path))
    if path.is_dir():
        found = disc_root(path)
        return MediaTarget(os.path.abspath(found[1]), found[0]) if found else None
    if not path.is_file():
        return None
    name = path.name.casefold()
    if name in DISC_INDEX_FILES:
        found = disc_root(path.parent)
        if found:
            return MediaTarget(os.path.abspath(found[1]), found[0])
    if path.suffix.lower() in DISC_IMAGE_EXTENSIONS:
        return MediaTarget(os.path.abspath(path), iso_kind(path))
    return MediaTarget(os.path.abspath(path))


# ---------------------------------------------------------------- folder playlists (design 11.2)

# Never part of a playlist: the recycle bin, restore points, upgrade leftovers, NAS
# metadata and snapshots (also when they are not marked hidden, e.g. over SMB).
JUNK_FOLDERS = frozenset(('$recycle.bin', 'recycler', 'recycled', 'system volume information', '$windows.~bt',
                          '$windows.~ws', 'found.000', '#recycle', '#snapshot', '@eadir', '@recycle',
                          'lost+found'))
HIDDEN_ATTRIBUTES = 0x2 | 0x4   # FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM
DISC_TOP_FOLDERS = ('bdmv', 'video_ts')


@dataclass
class FolderListing:
    """One folder as a playlist scan sees it (local_queue.scan_folder)."""
    disc: bool = False                          # a Blu-ray/DVD folder: one item, not descended into
    videos: list = field(default_factory=list)  # videos and disc images, in any order
    folders: list = field(default_factory=list) # subfolders to descend into, in any order


def _skipped(entry):
    """Hidden, system and junk entries ("._x.mkv" macOS forks too). Links are not
    followed: a junction back up the tree would loop."""
    if entry.name.startswith('.') or entry.name.casefold() in JUNK_FOLDERS:
        return True
    try:
        # is_junction is Python 3.12's; before it a junction counts as a folder.
        if entry.is_symlink() or getattr(entry, 'is_junction', bool)():
            return True
        # On Windows scandir already has the attributes: no extra request per entry.
        return bool(getattr(entry.stat(follow_symlinks=False), 'st_file_attributes', 0) & HIDDEN_ATTRIBUTES)
    except OSError:
        return True


def list_folder(folder):
    """``folder``'s FolderListing. One directory read per folder (a network share
    answers slowly); only a folder holding BDMV or VIDEO_TS is checked further.
    Raises OSError when the folder cannot be read."""
    found = FolderListing()
    disc_like = False
    with os.scandir(folder) as entries:
        for entry in entries:
            if _skipped(entry):
                continue
            try:
                if entry.is_dir():
                    if entry.name.casefold() in DISC_TOP_FOLDERS:
                        disc_like = True
                    else:
                        found.folders.append(entry.path)
                elif is_video(entry.name) or Path(entry.name).suffix.lower() in DISC_IMAGE_EXTENSIONS:
                    found.videos.append(entry.path)
            except OSError:
                continue
    if disc_like and disc_root(folder) is not None:
        return FolderListing(disc=True)
    return found


# ---------------------------------------------------------------- track labels

AUDIO_CODECS = {
    'truehd': 'TrueHD', 'mlp': 'MLP', 'eac3': 'E-AC3', 'ac3': 'AC3', 'ac4': 'AC-4', 'dts': 'DTS',
    'flac': 'FLAC', 'aac': 'AAC', 'aac_latm': 'AAC', 'opus': 'Opus', 'vorbis': 'Vorbis',
    'mp3': 'MP3', 'mp3float': 'MP3', 'mp2': 'MP2', 'alac': 'ALAC', 'wmav2': 'WMA',
    'wmapro': 'WMA Pro', 'wmalossless': 'WMA Lossless', 'ape': 'APE', 'wavpack': 'WavPack',
    'tta': 'TTA', 'dsd_lsbf': 'DSD', 'dsd_msbf': 'DSD', 'dsd_lsbf_planar': 'DSD',
    'dsd_msbf_planar': 'DSD', 'amr_nb': 'AMR', 'speex': 'Speex',
}
SUBTITLE_CODECS = {
    'hdmv_pgs_subtitle': 'PGS', 'pgssub': 'PGS', 'subrip': 'SRT', 'srt': 'SRT', 'ass': 'ASS',
    'ssa': 'ASS', 'webvtt': 'WebVTT', 'dvd_subtitle': 'VobSub', 'dvb_subtitle': 'DVB',
    'dvb_teletext': 'Teletext', 'mov_text': 'Text', 'text': 'Text', 'arib_caption': 'ARIB',
    'hdmv_text_subtitle': 'TextST', 'eia_608': 'CEA-608', 'microdvd': 'MicroDVD',
    'sami': 'SAMI', 'ttml': 'TTML', 'xsub': 'XSUB', 'jacosub': 'JACOsub', 'realtext': 'RealText',
}
VIDEO_CODECS = {
    'hevc': 'HEVC', 'h265': 'HEVC', 'h264': 'H.264', 'av1': 'AV1', 'vp9': 'VP9', 'vp8': 'VP8',
    'vvc': 'VVC', 'mpeg2video': 'MPEG-2', 'mpeg1video': 'MPEG-1', 'mpeg4': 'MPEG-4',
    'vc1': 'VC-1', 'wmv3': 'WMV', 'prores': 'ProRes', 'rawvideo': 'Raw', 'mjpeg': 'MJPEG',
    'theora': 'Theora', 'ffv1': 'FFV1', 'dnxhd': 'DNxHD', 'msmpeg4v3': 'DivX',
}
DTS_PROFILES = (('dts:x', 'DTS:X'), ('ma', 'DTS-HD MA'), ('hra', 'DTS-HD HRA'),
                ('express', 'DTS Express'), ('96/24', 'DTS 96/24'), ('es', 'DTS-ES'))


def _text(value):
    return value.strip() if isinstance(value, str) else ''


def codec_label(track):
    codec = _text(track.get('codec')).lower()
    profile = _text(track.get('codec-profile'))
    folded = profile.casefold()
    if codec in ('dts', 'dca'):
        words = set(re.findall(r'[a-z0-9]+', folded))
        for key, label in DTS_PROFILES:
            if (key in folded) if not key.isalpha() else (key in words):
                return label
        return 'DTS'
    if codec.startswith('pcm_') or codec == 'pcm':
        return 'PCM'
    if codec in ('aac', 'aac_latm') and folded.startswith('he'):
        return 'HE-AAC' + ('v2' if 'v2' in folded else '')
    label = AUDIO_CODECS.get(codec) or SUBTITLE_CODECS.get(codec) or VIDEO_CODECS.get(codec)
    if not label:
        label = codec.upper() if codec else ''
    if codec in ('truehd', 'eac3', 'mlp') and 'atmos' in folded:
        label += ' Atmos'
    return label


def _count_label(count):
    return {1: '1.0', 2: '2.0', 3: '3.0', 4: '4.0', 5: '5.0', 6: '5.1', 7: '6.1', 8: '7.1'}.get(
        count, f'{count} ch')


def channel_label(track):
    layout = _text(track.get('demux-channels')).lower()
    layout = re.sub(r'\(.*?\)', '', layout).strip()
    if layout in ('stereo', 'mono'):
        return '2.0' if layout == 'stereo' else '1.0'
    if re.fullmatch(r'\d+\.\d+', layout):
        return layout
    count = track.get('demux-channel-count')
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        return ''
    return _count_label(count)


def _language_part(code):
    code = _text(code)
    base = language(code) if code else ''
    if base in NO_LANGUAGE:
        return ''
    name = language_name(code)
    subtags = code.replace('_', '-').split('-')[1:]
    region = next((s for s in subtags if re.fullmatch(r'[A-Za-z]{2}|[0-9]{3}', s)), '')
    if region:
        territory = QLocale.codeToTerritory(region.upper())
        if territory != QLocale.Country.AnyCountry:
            name += f' ({QLocale.territoryToString(territory)})'
    return name


def _tokens(text):
    return re.findall(r'\d+\.\d+|[^\W_]+', str(text).casefold())


FILLER = frozenset((
    'dolby', 'digital', 'plus', 'audio', 'sound', 'track', 'ch', 'channel', 'channels', 'lossless',
    'master', 'hd', 'ma', 'hra', 'x', 'es', 'atmos', 'dd', 'ddp', 'e', 'ac', '3', 'true', 'lpcm',
    'subtitle', 'subtitles', 'subs', 'sub', 'full', 'caption', 'captions', 'imax', 'high',
    'resolution', 'core', 'kbps', 'khz', 'bit', 'default'))
SDH_WORDS = frozenset(('sdh', 'cc', 'hi'))
# A title that only restates codec or layout ("Surround 5.1", "Stereo", "7.1 Atmos") adds
# nothing next to the codec/channels part, even when it disagrees with the stream.
AUDIO_WORDS = frozenset((
    'surround', 'stereo', 'mono', 'truehd', 'dts', 'dtshd', 'ac3', 'eac3', 'aac', 'flac', 'pcm',
    'opus', 'vorbis', 'mp3', 'alac', 'mlp', 'dolby', 'atmos', 'ddplus', 'he', 'lc', 'v2'))


def _external_name(track):
    filename = _text(track.get('external-filename'))
    return Path(filename).name.casefold() if filename else ''


def track_label(track):
    """Compact menu label: "English · TrueHD Atmos 7.1 · Default"."""
    kind = track.get('type')
    lang = _text(track.get('lang'))
    title = ' '.join(_text(track.get('title')).split())
    codec = codec_label(track)
    channels = channel_label(track) if kind == 'audio' else ''
    title_tokens = _tokens(title)
    sdh = bool(track.get('hearing-impaired')) or bool(SDH_WORDS & set(title_tokens))
    forced = bool(track.get('forced')) or 'forced' in title_tokens
    name = _language_part(lang)
    if sdh and kind == 'sub':
        name = f'{name} SDH' if name else 'SDH'
    format_part = ' '.join(p for p in (codec, channels) if p)
    if kind == 'video':
        w, h = track.get('demux-w'), track.get('demux-h')
        if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
            format_part = ' '.join(p for p in (codec, f'{w}×{h}') if p)
    known = set(FILLER) | set(_tokens(name)) | set(_tokens(codec)) | set(_tokens(channels))
    known |= set(_tokens(track.get('codec') or '')) | set(_tokens(track.get('codec-profile') or ''))
    known |= {lang.casefold(), language(lang)}
    if kind == 'audio':
        known |= AUDIO_WORDS | {t for t in title_tokens if re.fullmatch(r'\d+\.\d+|\d+ch', t)}
    known |= {'forced'} if forced else set()
    known |= SDH_WORDS if sdh else set()
    if kind == 'sub':
        known |= {'pgs', 'sup', 'srt', 'subrip', 'ass', 'ssa', 'vobsub', 'text', 'idx'}
    if not title_tokens or set(title_tokens) <= known or (
            track.get('external') and _external_name(track).endswith(title.casefold())):
        title = ''
    elif forced:  # "Latin American Spanish Forced" → the Forced flag already says it
        title = re.sub(r'[\s(\[-]*\bforced\b[)\]]*', '', title, flags=re.I).strip(' -·,') or title
    flags = [label for key, label in (('default', 'Default'), ('forced', 'Forced'),
                                      ('visual-impaired', 'Audio description'),
                                      ('external', 'External')) if track.get(key)]
    if forced and 'Forced' not in flags:
        flags.insert(1 if track.get('default') else 0, 'Forced')
    if sdh and kind != 'sub':
        flags.insert(0, 'SDH')
    if track.get('commentary') and not COMMENTARY_WORDS & set(_tokens(title)):
        flags.insert(0, 'Commentary')
    parts = [p for p in (name, title, format_part, *flags) if p]
    if not parts:
        return f"Track {track.get('id', '?')}"
    label = ' · '.join(parts)
    if title and len(label) > LABEL_LIMIT:
        room = max(8, len(title) - (len(label) - LABEL_LIMIT) - 1)
        parts[parts.index(title)] = title[:room].rstrip() + '…'
        label = ' · '.join(parts)
    return label if len(label) <= LABEL_LIMIT else label[:LABEL_LIMIT - 1].rstrip() + '…'


# ---------------------------------------------------------------- chapters

def _number(value):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value))


def chapter_marks(chapter_list, duration):
    """mpv ``chapter-list`` as [{'start', 'end', 'title', 'index'}] in mpv's order.

    ``index`` is mpv's chapter index (its ``chapter`` property; a chapter is chosen by a seek to its ``start``). Entries without a
    usable time are skipped; ``end`` is the next start, or the duration for the last.
    """
    if not isinstance(chapter_list, list):
        return []
    duration = float(duration) if _number(duration) and duration > 0 else None
    found = []
    for index, item in enumerate(chapter_list):
        if not isinstance(item, dict) or not _number(item.get('time')):
            continue
        start = max(0.0, float(item['time']))
        if duration is not None and start >= duration:
            continue
        title = ' '.join(_text(item.get('title')).split())[:160] or f'Chapter {index + 1}'
        found.append({'start': start, 'title': title, 'index': index})
    for current, following in zip(found, found[1:] + [None]):
        end = following['start'] if following else duration
        current['end'] = max(current['start'], end) if end is not None else current['start']
    return [{'start': c['start'], 'end': c['end'], 'title': c['title'], 'index': c['index']}
            for c in found]


# ---------------------------------------------------------------- languages

def _code(value):
    code = _text(value)
    return code if re.fullmatch(r'[A-Za-z]{2,8}(?:[-_][A-Za-z0-9]{1,8})*', code) else ''


def remember_language(prefs, code, limit=4):
    """Move ``code`` to the front of ``prefs`` (one entry per language)."""
    code = _code(code)
    cleaned = [p for p in (_code(p) for p in (prefs or [])) if p]
    if not code or language(code) in NO_LANGUAGE:
        return cleaned[:limit]
    base = language(code)
    return [code, *[p for p in cleaned if language(p) != base]][:limit]


def mpv_language_list(prefs):
    """"jpn,ja,eng,en": raw codes followed by their normalized 2-letter form."""
    result, seen = [], set()
    for pref in prefs or []:
        code = _code(pref)
        if not code:
            continue
        for item in (code, language(code)):
            if item and item.casefold() not in seen:
                seen.add(item.casefold())
                result.append(item)
    return ','.join(result)


SUBTITLE_MODES = {'auto': 'Auto', 'always': 'Always', 'forced': 'Forced only', 'off': 'Off'}


def subtitle_options(mode):
    """Per-file loadfile options: subtitles start off in every mode.

    mpv's own rules cannot express the modes (verified with mpv 0.41: even with
    subs-fallback=no and subs-fallback-forced=no it auto-selects a German forced track
    for English audio with slang=en), so the real pick is ``choose_subtitle`` right
    after ``file-loaded``; starting with 'no' means nothing wrong ever flashes.
    """
    return {'sid': 'no'}


FORCED_WORDS = frozenset(('forced', 'signs'))   # "Signs & Songs" tracks are forced subtitles
COMMENTARY_WORDS = frozenset(('commentary', 'commentaries', 'kommentar', 'commentaire'))


def _track_language(track):
    code = language(_text(track.get('lang')))
    return '' if code in NO_LANGUAGE else code


def _is_forced(track):
    return bool(track.get('forced')) or bool(FORCED_WORDS & set(_tokens(_text(track.get('title')))))


def _is_sdh(track):
    return bool(track.get('hearing-impaired')) or bool(
        SDH_WORDS & set(_tokens(_text(track.get('title')))))


def _full_rank(item):
    position, track = item
    words = set(_tokens(_text(track.get('title'))))
    commentary = bool(track.get('commentary')) or bool(COMMENTARY_WORDS & words)
    return (_is_sdh(track), commentary, not track.get('external'),
            not track.get('default'), position)


def _forced_rank(item):
    position, track = item
    return (not track.get('forced'), not track.get('external'), not track.get('default'), position)


def choose_subtitle(tracks, mode, sub_langs, audio_lang):
    """The subtitle track to show for the mode: a track id, 'no', or None when the file
    has no subtitle tracks (keep mpv's pick).

    - off: 'no'.
    - forced: a forced track in the audio language, else one in a preferred language.
    - auto: with foreign audio (not a preferred language), full subtitles in the first
      preferred language that has them (else a forced one there); otherwise only a forced
      track in the audio language.
    - always: full subtitles in the first preferred language that has them (non-SDH,
      non-commentary first), else a forced one there; untagged full subtitles last.
    External files beat embedded tracks, then the default flag, then file order.
    """
    subs = [(i, t) for i, t in enumerate(tracks or [])
            if isinstance(t, dict) and t.get('type') == 'sub' and isinstance(t.get('id'), int)]
    if not subs:
        return None
    if mode == 'off':
        return 'no'
    mode = mode if mode in SUBTITLE_MODES else 'auto'
    prefs = list(dict.fromkeys(
        code for code in (language(_code(p)) for p in (sub_langs or [])) if code and code not in NO_LANGUAGE))
    audio = language(_code(audio_lang)) if _code(audio_lang) else ''
    audio = '' if audio in NO_LANGUAGE else audio

    def pick(forced, languages):
        for code in languages:
            found = [s for s in subs if _is_forced(s[1]) == forced and _track_language(s[1]) == code]
            if found:
                return min(found, key=_forced_rank if forced else _full_rank)[1]['id']
        return None

    if mode == 'forced':
        choice = pick(True, [audio] if audio else []) or pick(True, prefs)
    elif mode == 'auto':
        if audio and prefs and audio not in prefs:
            choice = pick(False, prefs) or pick(True, prefs)
        else:
            choice = pick(True, [audio] if audio else [])
    else:
        choice = pick(False, prefs) or pick(True, prefs) or pick(False, [''])
    return choice if choice is not None else 'no'
