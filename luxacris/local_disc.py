# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Editions and Blu-ray/DVD folders and images (design 9.2 WP-C).

Editions: mpv lists a Matroska file's editions (``edition-list``); switching
reopens the file with the loadfile option ``edition`` (where that edition was left, else from
the start), which the
library remembers (``extras.edition``). A live ``set edition`` is not used: mpv
restarts the file with its loadfile options, so after a file was opened with an
``edition`` option the live change is undone (checked with the bundled mpv).

Discs: ``local_media.media_target`` finds a Blu-ray folder or image (or a DVD,
which plays its longest title with ``dvd://``); the window plays it as
``bd://mpls/<n>`` with the per-file option ``bluray-device`` (libbluray reads
images itself, UDF included). Titles of a folder come from our own ``.mpls``
parser; mpv also lists a Blu-ray's titles as its editions ("title: 2
(00:00:06.000) (00800.mpls)"), which is how an image's titles are known. Either
way playlists under 2 minutes and duplicates are dropped, the longest is the
main title, and a disc shows a Title row instead of an Edition row. A disc
whose playlists are slow to read (obfuscated discs, network shares) finishes
on a worker thread. Menus (BD-J) and encrypted discs are not supported; the
latter get a clear message.

One library entry stands for every title of a disc and every edition of a
file; the last few titles'/editions' own places are kept in
``extras.positions``, so switching back resumes where that one was left.
"""
from dataclasses import dataclass, replace
import math
import os
from pathlib import Path
import re
import struct
import threading
import time

from .config import clock_text
from .local_features import Action, Feature
from .player_ui import osd_literal
from .local_media import DISC_IMAGE_EXTENSIONS, media_name

MIN_TITLE_SECONDS = 120
# Obfuscated discs carry hundreds or thousands of playlists, slow to read over a
# network share: the UI thread reads for SCAN_SECONDS, a worker the rest.
SCAN_SECONDS = 0.25
SCAN_LIMIT = 5000      # playlists read at most
POSITIONS = 4          # titles/editions whose own place is remembered (extras.positions)
TICKS = 45000          # .mpls IN/OUT times are 45 kHz ticks
DEVICE_OPTIONS = {'bluray': 'bluray-device', 'dvd': 'dvd-device'}
KIND_NAMES = {'bluray': 'Blu-ray', 'dvd': 'DVD'}
MISSING_PARTS = ('failed to find ordered chapter part', 'missing from the timeline')
# A playlist's file name and a play item's clip name are five ASCII digits (a clip name
# from a .mpls becomes a path, so nothing else is taken).
PLAYLIST_NAME = re.compile(r'[0-9]{5}\.mpls', re.IGNORECASE)
CLIP_NAME = re.compile(r'[0-9]{5}')


# ---------------------------------------------------------------- Blu-ray playlists

@dataclass(frozen=True)
class Title:
    number: int                  # 00800.mpls → 800 (bd://mpls/800)
    duration: float              # seconds
    clips: tuple = ()            # ((clip, in, out), ...) in 45 kHz ticks
    chapters: int = 0            # entry marks

    @property
    def name(self):
        return f'{self.number:05d}.mpls'


def parse_mpls(data):
    """(duration seconds, clips, entry marks) of a .mpls playlist (the Blu-ray
    layout: header, PlayList of PlayItems with IN/OUT at 45 kHz, PlayListMarks).
    Raises ValueError for anything else."""
    try:
        if data[:4] != b'MPLS':
            raise ValueError('not a playlist')
        playlist_start, mark_start = struct.unpack_from('>II', data, 8)
        count = struct.unpack_from('>H', data, playlist_start + 6)[0]
        pos = playlist_start + 10
        clips, ticks = [], 0
        for _ in range(count):
            length = struct.unpack_from('>H', data, pos)[0]
            clip = data[pos + 2:pos + 7].decode('ascii')
            if not CLIP_NAME.fullmatch(clip):     # it becomes a path: five digits only
                raise ValueError('bad clip name')
            in_time, out_time = struct.unpack_from('>II', data, pos + 14)
            if length < 20 or out_time < in_time:
                raise ValueError('bad play item')
            clips.append((clip, in_time, out_time))
            ticks += out_time - in_time
            pos += 2 + length
        marks = 0
        if mark_start:
            total = struct.unpack_from('>H', data, mark_start + 4)[0]
            for n in range(total):
                if data[mark_start + 6 + 14 * n + 1] == 1:   # mark_type 1: entry mark (chapter)
                    marks += 1
    except (struct.error, IndexError, UnicodeDecodeError) as exc:
        raise ValueError(f'damaged playlist: {exc}') from None
    return ticks / TICKS, tuple(clips), marks


class TitleScan:
    """Reading a Blu-ray folder's playlists, resumable: the UI thread reads for a
    moment, a worker finishes (see titles_for). Reading the files is the cost;
    short playlists and duplicates are dropped as they come."""

    def __init__(self, root, minimum=None):
        self.folder = Path(root) / 'BDMV' / 'PLAYLIST'
        self.minimum = MIN_TITLE_SECONDS if minimum is None else minimum
        self.names = None
        self.index = 0
        self.found, self.seen = [], set()

    def run(self, deadline=None):
        """Read on until done (True) or ``deadline`` (time.monotonic) passes (False)."""
        if self.names is None:
            try:
                with os.scandir(self.folder) as entries:
                    names = sorted(entry.name for entry in entries
                                   if PLAYLIST_NAME.fullmatch(entry.name))
            except OSError:
                names = []
            self.names = names[:SCAN_LIMIT]
        while self.index < len(self.names):
            if deadline is not None and time.monotonic() >= deadline:
                return False
            name = self.names[self.index]
            self.index += 1
            try:
                duration, clips, marks = parse_mpls((self.folder / name).read_bytes())
            except (OSError, ValueError):
                continue
            if duration < self.minimum or clips in self.seen:
                continue
            self.seen.add(clips)
            self.found.append(Title(int(name[:5]), duration, clips, marks))
        return True

    def titles(self):
        return sorted(self.found, key=lambda t: (-t.duration, t.number))


def bluray_titles(root, minimum=None):
    """A Blu-ray folder's titles, longest first (the main title): playlists
    shorter than ``minimum`` and duplicates (same clips and times) are dropped,
    as are playlists that do not parse. At most SCAN_LIMIT playlists are read."""
    scan = TitleScan(root, minimum)
    scan.run()
    return scan.titles()


_titles = {}       # folder key -> (stamp, titles)
_scanning = {}     # folder key -> stamp a worker is reading
_lock = threading.Lock()


def titles_for(target, whole=False):
    """Cached bluray_titles for a MediaTarget (none for DVDs, where mpv picks the longest
    title, nor for images: their titles come from mpv's edition list here, and only
    first_clip reads inside an image, off the GUI thread). A disc
    whose playlists take longer than SCAN_SECONDS to read is finished on a
    worker: [] until then (callers fall back to mpv's edition list and its
    own main title, as for an image). `whole`: all are read here (an open's own
    thread, local_open), also while a worker reads them."""
    if target is None or target.kind != 'bluray' or not os.path.isdir(target.path):
        return []
    try:
        stamp = os.stat(Path(target.path) / 'BDMV' / 'PLAYLIST').st_mtime_ns
    except OSError:
        return []
    key, stamp = os.path.normcase(target.path), (stamp, MIN_TITLE_SECONDS)
    with _lock:
        cached = _titles.get(key)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        if _scanning.get(key) == stamp and not whole:
            return []
    scan = TitleScan(target.path)
    if scan.run(None if whole else time.monotonic() + SCAN_SECONDS):
        with _lock:
            _titles[key] = (stamp, scan.titles())
        return scan.titles()
    with _lock:
        _scanning[key] = stamp
    threading.Thread(target=_finish_scan, args=(scan, key, stamp), name='luxacris-disc-titles', daemon=True).start()
    return []


def first_clip(target):
    """The main clip (BDMV/STREAM/<clip>.m2ts: the longest in the playlist) of a Blu-ray title
    (target.title, else the main one): a folder's as its path (the main title read in full here, as
    the GUI thread's titles_for may still be scanning), an image's as its first
    CLIP_HEAD bytes read through the image's UDF file system (luxacris.udf; the main title is the
    longest playlist, as libbluray takes it for bd://), or None (a DVD, a playlist or an image that
    does not read). Its header says what the video carries (media_colour.probe takes either): a UHD
    disc's Dolby Vision enhancement layer and RPU come on a stream of their own beside the base
    layer's, which mpv joins to it without naming a profile (design 11.18). Reads playlists: call it
    off the GUI thread."""
    if target is None or target.kind != 'bluray':
        return None
    if os.path.isfile(target.path):
        return _image_clip(target)
    if not os.path.isdir(target.path):
        return None
    root = Path(target.path) / 'BDMV'
    number = target.title
    if number is None:
        titles = bluray_titles(target.path)
        number = titles[0].number if titles else None
    if number is None:
        return None
    try:
        _, clips, _ = parse_mpls((root / 'PLAYLIST' / f'{number:05d}.mpls').read_bytes())
    except (OSError, ValueError):
        return None
    clip = root / 'STREAM' / f'{main_clip(clips)}.m2ts' if clips else None
    return clip if clip is not None and clip.is_file() else None


def main_clip(clips):
    """The name of the longest clip of a playlist's ((clip, in, out), ...), the first of equal ones."""
    return max(clips, key=lambda clip: clip[2] - clip[1])[0]


CLIP_HEAD = 4 << 20         # bytes of an image's clip read for its header (media_colour.READ_LIMIT)


def _image_clip(target):
    from . import udf
    try:
        with open(target.path, 'rb') as f:
            image = udf.Image(f)
            playlists = {}
            for name in image.listdir('BDMV/PLAYLIST')[:SCAN_LIMIT]:
                if not PLAYLIST_NAME.fullmatch(name):
                    continue
                if target.title is not None and int(name[:5]) != target.title:
                    continue
                try:
                    duration, clips, _ = parse_mpls(image.read(f'BDMV/PLAYLIST/{name}', 1 << 20))
                except (ValueError, struct.error, IndexError, KeyError):
                    continue                # a damaged playlist or file entry: the others still count
                if clips:
                    playlists[int(name[:5])] = (duration, main_clip(clips))
            if not playlists:
                return None
            number = max(playlists, key=lambda n: (playlists[n][0], -n))      # the longest, the lowest number
            return image.read(f'BDMV/STREAM/{playlists[number][1]}.m2ts', CLIP_HEAD)
    except (OSError, ValueError, struct.error, IndexError, KeyError):
        return None


def _finish_scan(scan, key, stamp):
    try:
        scan.run()
    finally:
        with _lock:
            _titles[key] = (stamp, scan.titles())
            if _scanning.get(key) == stamp:
                del _scanning[key]


def edition_playlist(edition):
    """The Title an edition of a ``bd://`` stream stands for ("title: 2
    (00:00:06.000) (00800.mpls)"), else None."""
    text = str(edition.get('title') or '')
    number = re.search(r'\((\d{1,5})\.mpls\)', text)
    if not number:
        return None
    length = re.search(r'\((\d+):(\d\d):(\d\d(?:\.\d+)?)\)', text)
    duration = (int(length[1]) * 3600 + int(length[2]) * 60 + float(length[3])) if length else 0.0
    return Title(int(number[1]), duration)


def edition_titles(editions, minimum=None):
    """A Blu-ray's titles from mpv's edition-list (for images): the same rules as bluray_titles."""
    minimum = MIN_TITLE_SECONDS if minimum is None else minimum
    titles = {}
    for edition in editions:
        title = edition_playlist(edition)
        if title is not None and title.duration >= minimum:
            titles.setdefault(title.number, title)
    return sorted(titles.values(), key=lambda t: (-t.duration, t.number))


def stored_title(entry):
    """The disc title a library entry was left in (its extras' `title`), else None."""
    return _index(entry.extras.get('title')) if entry is not None else None


def choose_title(titles, wanted=None, stored=None):
    """The playlist to play: the one asked for, else the remembered one, else the
    main (longest) title. None plays mpv's own pick (``bd://``)."""
    numbers = [t.number for t in titles]
    for choice in (wanted, stored):
        if isinstance(choice, int) and not isinstance(choice, bool) and (choice in numbers or not numbers):
            return choice
    return numbers[0] if numbers else None


def disc_url(kind, title=None):
    if kind == 'dvd':
        return 'dvd://'
    return f'bd://mpls/{title}' if title is not None else 'bd://'


def is_disc_url(text):
    return str(text).startswith(('bd://', 'br://', 'bluray://', 'dvd://', 'dvdnav://'))


def volume_label(root):
    """The volume label of a drive root ("E:\\"), '' when unknown."""
    if os.name != 'nt':
        return ''
    import ctypes
    buffer = ctypes.create_unicode_buffer(261)
    try:
        ok = ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(str(root)), buffer, len(buffer),
                                                          None, None, None, None, 0)
    except (OSError, AttributeError, ValueError):
        return ''
    return buffer.value.strip() if ok else ''


def disc_name(path, kind='bluray', read=True):
    """The name a Blu-ray gives itself (BDMV/META/DL/bdmt_*.xml, English first),
    else a drive root's volume label (a mounted image or a disc drive), else the
    folder's whole name or the image's stem. ``read=False`` reads nothing (the
    home page's network and optical entries, which can block)."""
    path = Path(str(path))
    image = path.suffix.lower() in DISC_IMAGE_EXTENSIONS
    fallback = (path.stem if image else media_name(path)) or str(path)
    if not read or image:
        return fallback
    name = _meta_name(path) if kind == 'bluray' and path.is_dir() else None
    if name is None and not path.name and path.drive:
        name = volume_label(path.drive + '\\') or None
    return name or fallback


def _meta_name(path):
    meta = path / 'BDMV' / 'META' / 'DL'
    try:
        files = sorted(meta.glob('bdmt_*.xml'), key=lambda f: (f.name.lower() != 'bdmt_eng.xml', f.name))
    except OSError:
        files = []
    if files:
        from xml.etree import ElementTree    # here, not at the player's start (tests/test_startup_imports.py)
    for file in files:
        try:
            tree = ElementTree.parse(file)
        except (OSError, ElementTree.ParseError):
            continue
        for node in tree.iter():
            if node.tag.rsplit('}', 1)[-1] == 'name' and (node.text or '').strip():
                return node.text.strip()
    return None


def disc_error(log, kind):
    """A clear message for a disc mpv could not open, from its log; None when unknown."""
    text = (log or '').lower()
    # mpv 0.41's own words (stream_bluray, libbluray, libdvdcss): "AACS error:" is
    # an installed libaacs without a key for the disc.
    if 'aacs encryption' in text or 'bd+ encryption' in text or 'aacs error:' in text:
        return ("This Blu-ray is encrypted (AACS/BD+) · the player plays only unencrypted discs "
                "and decrypted backups")
    if kind == 'dvd' and 'error cracking css' in text:
        return "This DVD is encrypted (CSS) and could not be decrypted · try a decrypted backup"
    if kind == 'bluray' and "couldn't open blu-ray" in text:
        return "Could not read this Blu-ray · not a Blu-ray folder or image, or damaged · see the Playback log"
    # A DVD that does not open at all is not the encryption: its menus and title tables are never encrypted
    if kind == 'dvd' and "couldn't open dvd" in text:
        return "Could not read this DVD · not a DVD folder or image, or damaged · see the Playback log"
    # libdvdread's words when it finds no libdvdcss-2.dll (the player ships none; it logs them for every DVD): it
    # then reads only unencrypted discs, so a DVD that opened and then failed may be an encrypted one
    if kind == 'dvd' and 'encrypted dvd support unavailable' in text:
        return ("Could not play this DVD · if it is encrypted (CSS), it needs libdvdcss, which the player does "
                "not include · see the Playback log")
    return None


def missing_seconds(message):
    """Seconds of an ordered-chapters edition that are missing (linked files not
    found): 0.0 when mpv only says a part is missing, None for other messages."""
    text = message.lower()
    if not any(marker in text for marker in MISSING_PARTS):
        return None
    found = re.search(r'there are ([0-9.]+) seconds missing', text)
    return float(found.group(1)) if found else 0.0


def clean_positions(value):
    """extras.positions: {"<title or edition>": [position, duration]}, oldest
    first, at most POSITIONS (well within the library's 4 KiB of extras)."""
    if not isinstance(value, dict):
        return {}
    clean = {}
    for key, item in value.items():
        if (isinstance(key, str) and key.isdigit() and isinstance(item, (list, tuple)) and len(item) == 2
                and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0
                        for v in item)):
            clean[key] = [float(item[0]), float(item[1])]
    return dict(list(clean.items())[-POSITIONS:])


def feature_of(window):
    """The window's DiscsFeature, or None (tests may build windows without it)."""
    return next((f for f in getattr(window, 'features', ()) if isinstance(f, DiscsFeature)), None)


def variant_of(window):
    """The disc title or edition the open (or opening) file plays, None for the
    default: what the view's per-timeline state (A-B loop, second subtitles) follows."""
    feature = feature_of(window)
    return feature.variant if feature is not None else None


def asked_edition(window):
    """The edition id the last load asked mpv for, or None for mpv's default.
    Field verdicts are kept and looked up by this value."""
    feature = feature_of(window)
    return feature.asked if feature is not None else None


def playing_edition(window):
    """The edition mpv plays (current-edition) where the open file has several, else None: the edition the Discs
    feature stores with the file (entry_state), which its next opening asks for by its id."""
    feature = feature_of(window)
    if feature is None or feature.loaded_path != window.local_path or len(feature.editions) <= 1:
        return None
    return _index(feature.current)


def edition_title(edition):
    title = str(edition.get('title') or '').strip()
    return title or f"Edition {int(edition.get('id', 0)) + 1}"


class DiscsFeature(Feature):
    PAGES = {'editions': 'Edition', 'titles': 'Title'}
    PARENTS = {'editions': 'video', 'titles': 'video'}   # rows on the Video page, after Chapters (design 11.1)
    OBSERVE = ('edition-list', 'current-edition')

    def __init__(self, window):
        super().__init__(window)
        self.editions = []          # edition-list of the open file
        self.current = None         # current-edition
        self.pending = None         # edition the next load opens with (a switch)
        self.announce = None        # OSD after a switch
        self.missing = None         # seconds an ordered edition is missing (linked files)
        self.loaded_path = ''       # the file the editions belong to
        self.positions = {}         # titles'/editions' own places (extras.positions), from the library
        self.variant = None         # the title or edition being played (variant_of)
        self.asked = None           # the edition the last load asked mpv for, None: none (asked_edition)
        self.read_titles = None     # (disc path, its titles) once read: menus never look at the disc again
        if window is not None:
            window.backend.diagnostic.connect(self._diagnostic)

    # -- state
    def target(self):
        """The open disc's MediaTarget (None for a plain file)."""
        media = getattr(self.window, 'media', None)
        return media if media is not None and media.disc and media.path == self.window.local_path else None

    def titles(self):
        """The open Blu-ray's titles: parsed from its folder, else from mpv's editions. Once
        read they are kept for the open disc (the menus ask on every refresh, and the disc may
        be on a share)."""
        target = self.target()
        if target is None or target.kind != 'bluray':
            return []
        if self.read_titles is not None and self.read_titles[0] == target.path:
            return self.read_titles[1]
        titles = titles_for(target)
        if titles:
            self.read_titles = (target.path, titles)
        return titles or edition_titles(self.editions)

    def current_title(self):
        target = self.target()
        if target is None:
            return None
        if target.title is not None:
            return target.title
        edition = next((e for e in self.editions if e.get('id') == self.current), None)
        title = edition_playlist(edition) if edition else None
        return title.number if title else None

    def edition_menu(self):
        """A file's editions (a disc's editions are its titles: see titles())."""
        if self.target() is not None:
            return []
        return [{'id': e.get('id'), 'name': edition_title(e), 'default': bool(e.get('default')),
                 'selected': e.get('id') == self.current} for e in self.editions]

    # -- files
    def opening(self, target, entry, title=None, titles=None):
        """open_path: (the target with its disc title chosen, the entry to resume).
        One library entry stands for every title of a disc and every edition of
        a file: another title or edition than the stored one resumes from its
        own place (extras.positions), keeping the file's choices (view, audio
        offset); a disc title also leaves the stored tracks behind (another
        playlist has other streams)."""
        window = self.window
        if os.path.normcase(target.path) != os.path.normcase(window.local_path or ''):
            self.pending = self.announce = None   # a switch of the old file never applies to another
        extras = entry.extras if entry is not None else {}
        self.positions = clean_positions(extras.get('positions'))
        if target.disc:
            stored = stored_title(entry)
            if target.kind == 'bluray' and titles is None:
                titles = titles_for(target)
            if titles:
                self.read_titles = (target.path, titles)    # read with the open: menus never read them again
            number = choose_title(titles, title, stored) if target.kind == 'bluray' else None
            target = replace(target, title=number)
            self.variant = number
            # A watched disc keeps no title: its entry still holds the file's choices.
            if entry is not None and number != stored and (stored is not None or title is not None):
                entry = self._elsewhere(entry, number, tracks=False)
            return target, entry
        stored = _index(extras.get('edition'))
        self.variant = self.pending if self.pending is not None else stored
        if entry is not None and self.pending is not None and self.pending != stored:
            entry = self._elsewhere(entry, self.pending, tracks=True)
        return target, entry

    def _elsewhere(self, entry, variant, tracks):
        position, duration = self.positions.get(str(variant), (0.0, 0.0))
        changes = {'position': position, 'duration': duration, 'watched': False}
        if not tracks:
            changes.update(aid=None, sid=None, sid_external=None, external_subs=[],
                           extras={k: v for k, v in entry.extras.items() if k != 'secondary_sid'})
        return replace(entry, **changes)

    def load_options(self, entry):
        """mpv's options for a new load (a disc's device and title, the edition asked for); the edition asked
        is kept (asked_edition)."""
        options = self._load_options(entry)
        self.loaded_path = ''       # the next start-file brings fresh edition reports
        edition = options.get('edition')
        self.asked = int(edition) if edition is not None else None
        return options

    def _load_options(self, entry):
        # A new load: its warnings (mpv's log can arrive before its start-file event).
        self.missing = None
        target = self.target()
        if target is not None:
            # The title is in the URL (bd://mpls/<n>); a disc's editions are its titles.
            return {DEVICE_OPTIONS[target.kind]: target.path}
        if self.pending is not None:
            return {'edition': str(self.pending)}
        if entry is not None and _index(entry.extras.get('edition')) is not None:
            return {'edition': str(entry.extras['edition'])}
        if (entry is None and self.current is not None and len(self.editions) > 1
                and self.loaded_path == self.window.local_path):
            # Reopening the file after a renderer restart keeps the edition mpv played.
            return {'edition': str(self.current)}
        if self.window._keep_tracks and self.asked is not None:
            # The renderer can restart while the file is still opening, before its editions arrive.
            return {'edition': str(self.asked)}
        return {}

    def entry_state(self):
        target, variant = self.target(), None
        if target is not None:
            variant = self.current_title()
            state = {'kind': target.kind, **({'title': variant} if variant is not None else {})}
        elif len(self.editions) > 1 and _index(self.current) is not None:
            variant = self.current
            state = {'edition': variant}
        else:
            state = {}
        positions = dict(self.positions)
        if variant is not None and self.window.duration > 0:
            positions.pop(str(variant), None)
            positions[str(variant)] = [round(self.window.position, 1), round(self.window.duration, 1)]
        if positions:
            state['positions'] = dict(list(positions.items())[-POSITIONS:])
        return state

    def event(self, message):
        event = message.get('event')
        if event == 'start-file':
            # A new load: the editions arrive again (mpv drops them between files).
            self.editions, self.current = [], None
            self.loaded_path = self.window.local_path
        elif event == 'end-file' and message.get('reason') == 'error':
            self.pending = self.announce = None
            media = getattr(self.window, 'media', None)
            if media is not None and media.disc:
                text = disc_error(self.backend.last_log, media.kind)
                if text:
                    self.window._error(text)

    def property(self, name, data):
        if name == 'edition-list':
            self.editions = [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []
        elif name == 'current-edition':
            self.current = _index(data)

    def file_loaded(self):
        self.pending = None
        if self.announce:
            self.window.show_text(self.announce)
            self.announce = None
        self._warn_missing()

    def file_closed(self):
        self.editions, self.current, self.pending, self.announce, self.missing = [], None, None, None, None
        self.read_titles = None
        self.loaded_path = ''
        self.positions, self.variant = {}, None

    def _diagnostic(self, message):
        seconds = missing_seconds(message)
        if seconds is None:
            return
        self.missing = max(self.missing or 0.0, seconds)
        if self.window.loaded:
            self._warn_missing()

    def _warn_missing(self):
        if self.missing is None:
            return
        seconds, self.missing = self.missing, None
        skipped = f" · {clock_text(seconds)} skipped" if seconds >= 1 else ""
        self.window.show_text(f"Linked files of this edition are missing{skipped}", 5000)

    # -- switching
    def select_edition(self, edition_id):
        """Reopen the file in another edition (remembered for it): where that
        edition was left (opening), else from the start."""
        edition = next((e for e in self.edition_menu() if e['id'] == edition_id), None)
        if edition is None or edition['selected'] or not self.window.local_path:
            return
        self.pending = edition_id
        self.announce = f"Edition: {osd_literal(edition['name'])}"
        self.window.open_path(self.window.local_path)

    def select_title(self, number):
        """Reopen the disc in another playlist (bd://mpls/<n>): where it was left, else from the start."""
        target = self.target()
        if target is None or number == self.current_title():
            return
        title = next((t for t in self.titles() if t.number == number), None)
        if title is not None:       # once it has loaded: "Opening <disc>…" would replace it
            self.announce = f"Title {osd_literal(title.name)} · {clock_text(title.duration)}"
        self.window.open_path(target.path, title=number)

    def next_edition(self):
        """E: the next edition; on a Blu-ray, the next title."""
        if not self.window.loaded:
            return
        editions = self.edition_menu()
        if len(editions) > 1:
            index = next((i for i, e in enumerate(editions) if e['selected']), -1)
            self.select_edition(editions[(index + 1) % len(editions)]['id'])
            return
        numbers = [t.number for t in self.titles()]
        if len(numbers) > 1:
            current = self.current_title()
            index = numbers.index(current) if current in numbers else -1
            self.select_title(numbers[(index + 1) % len(numbers)])
            return
        self.window.show_text("No other titles" if self.target() is not None else "No other editions")

    # -- UI
    def actions(self):
        return [Action('next_edition', 'Next edition or title', 'Playback', ('E',), lambda: self.next_edition())]

    def main_rows(self):
        rows = []
        editions = self.edition_menu()
        if len(editions) > 1:
            current = next((e for e in editions if e['selected']), None)
            rows.append(('video', ('Edition', current['name'] if current else str(len(editions)),
                                            'movie-open-outline', 'editions')))
        titles = self.titles()
        if len(titles) > 1:
            current = next((t for t in titles if t.number == self.current_title()), None)
            value = f"{current.number:05d} · {clock_text(current.duration)}" if current else str(len(titles))
            rows.append(('video', ('Title', value, 'disc', 'titles')))
        return rows

    def fill(self, menu, page):
        if page == 'editions':
            for edition in self.edition_menu():
                menu.row(edition['name'], 'Default' if edition['default'] else '', checked=edition['selected'],
                         callback=lambda _=False, e=edition: (menu.hide(), self.select_edition(e['id'])))
            menu.note("Switching resumes an edition where it was left, else starts it from the beginning.")
            return True
        if page == 'titles':
            current = self.current_title()
            for title in self.titles():
                chapters = f" · {title.chapters} chapters" if title.chapters > 1 else ""
                menu.row(f"{clock_text(title.duration)}{chapters}", title.name, checked=title.number == current,
                         callback=lambda _=False, t=title: (menu.hide(), self.select_title(t.number)))
            menu.note("Playlists of 2 min or longer, without duplicates. The longest is the main title.")
            return True
        return False


def _index(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


FEATURES = (DiscsFeature,)
