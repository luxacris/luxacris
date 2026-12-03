# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Play queue (the "Playlist"), folder playlists and season navigation (design
9.2 WP-D, 11.2).

Opening a folder, however it is opened (Open folder…, a drop, the command line,
Explorer's hand-off, the home page), scans it and its subfolders into the queue
off the GUI thread (``scan_folder``, ``QueueFeature.open_folder``) and starts at
the item being watched (``start_index``). A Blu-ray/DVD folder still opens as a
disc. Several files opened at once (Explorer multi-select "Open with", a drop,
the command line, Ctrl+Shift+O "Add to playlist…") form the queue as well; when
folders or playlists are among them they are expanded off the GUI thread too
(``QueueFeature.open_several``), and such a hand-off opens on its own instead of
joining the files of a batch (``join``).
Next/previous, the ⏮ ⏭ buttons, media keys and the Up-next countdown all ask
``target()``: the queue first (while the open file is in it), then the folder,
then the adjacent season folder (local_media.season_neighbor, "library/seasons").

Opening a single file (not one in the playlist) makes the videos of its folder
the playlist, in name order, with the file playing (``QueueFeature.file_opening``).
The playlist can be saved and opened as ``.m3u8``
(``read_playlist``, ``write_playlist``), its items removed and moved, and it
plays in order or shuffled, once or repeated (``REPEATS``).

Explorer starts one process per selected file; the first becomes the window
and the others hand their file over (local_instance). Hand-offs arriving within
BATCH_SECONDS of each other are one selection: they join the queue, which is
sorted naturally (the processes race, so arrival order means nothing).
"""
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import random
import threading
import time
from urllib.parse import unquote, urlparse

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QFileDialog, QMenu

from .config import clock_text
from .local_features import Action, Feature
from .player_ui import osd_literal
from .local_media import (SUBTITLE_EXTENSIONS, VIDEO_EXTENSIONS, disc_path, is_video, list_folder,
                          media_name, natural_key, neighbor, season_neighbor, show_key)

log = logging.getLogger(__name__)

# From the latest arrival: frozen-core processes started together (cold disk,
# antivirus scans) can be well over 400 ms apart.
BATCH_SECONDS = 1.5
TRANSIENT_SECONDS = 10  # a file shown for less than this by a batch leaves no history
LIMIT = 500
# Folders one scan reads at most: a whole drive or a big share is not a playlist,
# and every read of a network folder takes a while.
FOLDER_LIMIT = 2000
SCANNING_MS = 300       # "Scanning folder…" only when a scan takes longer than this
VIDEO_FILTER = ("Video files (" + " ".join("*" + e for e in sorted(VIDEO_EXTENSIONS)) + ");;All files (*)")
# Playlists the player opens and saves (UTF-8; .m3u is read as UTF-8, else the system code page).
PLAYLIST_EXTENSIONS = ('.m3u8', '.m3u')
PLAYLIST_FILTER = 'Playlist (*.m3u8);;All files (*)'
PLAYLIST_NAME = 'Playlist.m3u8'
# Repeat (queue/repeat): what plays after the last item, or after each one.
REPEATS = {'off': 'Off', 'one': 'This video', 'all': 'The whole playlist'}
REPEAT_SHORT = {'off': 'Off', 'one': 'This video', 'all': 'Playlist'}
clock = time.monotonic  # tests patch it


def key(path):
    return os.path.normcase(os.path.abspath(str(path)))


@dataclass
class PlaylistRead:
    """What an .m3u8 / .m3u gave (load_playlist): the videos found, and what was left out:
    entries not found, web addresses (a playlist here lists files), network paths on another
    computer than the playlist's own, playlists already followed (a list that lists itself, or two
    that list each other) and unreadable ones."""
    videos: list = field(default_factory=list)
    missing: int = 0
    web: int = 0
    network: int = 0
    loops: int = 0
    unreadable: int = 0

    def summary(self, shown):
        text = f'Playlist · {shown} video' + ('s' if shown != 1 else '')
        left = [(self.missing, 'not found', 'not found'),
                (self.loops, 'playlist listed again', 'playlists listed again'),
                (self.unreadable, 'playlist not readable', 'playlists not readable'),
                (self.web, 'web address skipped', 'web addresses skipped'),
                (self.network, 'network path skipped', 'network paths skipped')]
        for count, one, many in left:
            if count > 0:
                text += f' · {count} {one if count == 1 else many}'
        return text


def expand(paths, visited=None, report=None):
    """Absolute video paths: a disc (its folder, BDMV, index file or image) stays
    one item, by its root; other folders become their playlist (scan_folder,
    subfolders included); a playlist its entries, each list followed once (``visited``:
    a list that lists itself, or two that list each other, end there); subtitles and other
    files are dropped. With ``report`` (a PlaylistRead) an entry that does not exist is
    counted and left out, and what was skipped is counted."""
    visited = set() if visited is None else visited
    videos = []
    for path in paths:
        path = str(path)
        if report is not None and not os.path.exists(path):
            if is_video(path) or is_playlist(path) or not Path(path).suffix:
                report.missing += 1
            continue
        if is_video(path):
            videos.append(os.path.abspath(path))
        elif is_file_playlist(path):
            if key(path) in visited:
                if report is not None:
                    report.loops += 1
                log.warning('the playlist %s is listed again: not followed', path)
                continue
            visited.add(key(path))
            try:
                videos += expand(read_playlist(path, report), visited, report)
            except OSError:
                if report is not None:
                    report.unreadable += 1
                log.warning('could not read the playlist %s', path)
        elif is_stream_playlist(path):
            videos.append(os.path.abspath(path))
        elif (disc := disc_path(path)) is not None:
            videos.append(disc)
        elif os.path.isdir(path):
            videos += scan_folder(path).items
    return list(dict.fromkeys(videos))


def is_playlist(path):
    """A playlist by its name (.m3u8 / .m3u), whatever it holds."""
    return Path(str(path)).suffix.lower() in PLAYLIST_EXTENSIONS


STREAM_MARK = b'#EXT-X-'       # an HLS tag
STREAM_HEAD = 1 << 14          # bytes read to find one


def is_stream_playlist(path):
    """An existing .m3u8 / .m3u with HLS tags (#EXT-X-) near its top: one video, its segments
    played by mpv as a stream, not a list of files."""
    if not is_playlist(path):
        return False
    try:
        with open(str(path), 'rb') as handle:
            return STREAM_MARK in handle.read(STREAM_HEAD)
    except OSError:
        return False


def is_file_playlist(path):
    """An existing playlist of files: opened as the playlist of its entries."""
    return is_playlist(path) and os.path.isfile(str(path)) and not is_stream_playlist(path)


def load_playlist(path):
    """The worker thread's part of Open playlist: its videos (existing ones, folders and
    discs as when opened, each once) and what was left out (PlaylistRead). Raises OSError
    when the playlist itself cannot be read."""
    report = PlaylistRead()
    entries = read_playlist(path, report)
    report.videos = list(dict.fromkeys(expand(entries, {key(path)}, report)))
    return report


def read_playlist(path, report=None):
    """The entries of an .m3u8 / .m3u playlist as absolute paths, in order: comment and
    #EXT lines are skipped, a relative entry is resolved against the playlist's folder,
    a file:// address becomes its path; web addresses are left out (the playlist holds
    files; counted in ``report``). UTF-8 (with or without a BOM); an .m3u that is not UTF-8
    is read in the system code page. Raises OSError when the file cannot be read."""
    path = Path(str(path))
    data = path.read_bytes()
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        if path.suffix.lower() == '.m3u8':
            raise OSError(f'{path.name} is not UTF-8') from None
        text = data.decode('mbcs' if os.name == 'nt' else 'latin-1', errors='replace')
    folder = path.parent
    entries = []
    for line in text.splitlines():
        line = line.strip().strip('"')            # a leading space or '#' is kept behind .\ (write_playlist)
        if not line or line.startswith('#'):
            continue
        if line.lower().startswith('file:'):
            parsed = urlparse(line)
            line = unquote(parsed.path)
            if parsed.netloc and parsed.netloc.lower() != 'localhost':   # file://server/share/x.mkv
                line = f'//{parsed.netloc}{line}'
            elif len(line) > 2 and line[0] == '/' and line[2] == ':':
                line = line[1:]                   # file:///C:/x.mkv
        elif '://' in line:
            if report is not None:
                report.web += 1
            continue
        entry = Path(line)
        entry = os.path.abspath(entry if entry.is_absolute() or entry.drive else folder / entry)
        if _server(entry) and _server(entry) != _server(os.path.abspath(path)):
            # A share on another computer: opening it would sign in to that computer (a downloaded
            # list could name any); one on the playlist's own computer is read as listed.
            if report is not None:
                report.network += 1
            continue
        entries.append(entry)
    return entries


def _server(path):
    """The computer a network path (\\\\server\\share\\…) is on, lower case; '' for a local path."""
    drive = os.path.splitdrive(path)[0]
    return drive.replace('/', '\\').lstrip('\\').split('\\')[0].lower() if drive[:2] in ('\\\\', '//') else ''


def write_playlist(path, items):
    """Save ``items`` as an .m3u8 (UTF-8, no BOM): a video inside the playlist's folder
    (or below it) relative to it, so the list still plays when the folder moves with its
    videos; any other absolute. A relative name that starts with '#' or a space gets '.\\'
    before it, so it is not read back as a comment or without its spaces."""
    path = Path(str(path))
    folder = os.path.abspath(path.parent)
    lines = ['#EXTM3U']
    for item in items:
        item = os.path.abspath(str(item))
        try:
            relative = os.path.relpath(item, folder)
        except ValueError:                        # another drive
            relative = item
        inside = not os.path.isabs(relative) and relative.split(os.sep)[0] != '..'
        if inside and relative[:1] in ('#', ' ', '\t'):
            relative = '.' + os.sep + relative
        lines.append(relative if inside else item)
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')


def is_folder(path):
    """A folder that opens as a playlist (not a Blu-ray/DVD folder)."""
    return os.path.isdir(str(path)) and disc_path(path) is None


# ---------------------------------------------------------------- folder playlists (11.2)

@dataclass
class Scan:
    """A folder playlist: ``items`` in play order. ``stopped`` says why the scan
    ended early: 'items' (LIMIT), 'folders' (FOLDER_LIMIT) or 'cancelled'."""
    root: str
    items: list
    folders: int = 0      # folders read
    stopped: str = ''

    def summary(self):
        """The OSD on open: "Folder · 24 videos in 3 folders"."""
        count = len(self.items)
        text = f'Folder · {count} video' + ('s' if count != 1 else '')
        groups = len({os.path.normcase(os.path.dirname(p)) for p in self.items})
        if groups > 1:
            text += f' in {groups} folders'
        if self.stopped == 'items':
            text += f' · stopped at {count}'
        elif self.stopped == 'folders':
            text += f' · stopped after {self.folders} folders'
        return text


def scan_folder(root, listing=list_folder, limit=None, max_folders=None, cancelled=lambda: False):
    """``root`` and its subfolders as a playlist, folder by folder: a folder's own
    videos (and disc images) in natural order, then each subfolder in natural
    order, depth first. A Blu-ray/DVD folder is one item and is not descended
    into. ``listing(folder)`` returns a local_media.FolderListing (tests pass
    their own); a folder that cannot be read is skipped. Pure: no Qt."""
    limit = LIMIT if limit is None else limit
    max_folders = FOLDER_LIMIT if max_folders is None else max_folders
    root = os.path.abspath(str(root))
    items, stack, visited = [], [root], 0

    def name(path):
        return natural_key(os.path.basename(path))

    while stack:
        if cancelled():
            return Scan(root, items, visited, 'cancelled')
        if visited >= max_folders:
            return Scan(root, items, visited, 'folders')
        folder = stack.pop()
        visited += 1
        try:
            found = listing(folder)
        except OSError:
            continue
        if found.disc:
            items.append(folder)
        else:
            items += sorted(found.videos, key=name)
            stack += sorted(found.folders, key=name, reverse=True)  # popped in natural order
        if len(items) >= limit:
            return Scan(root, items[:limit], visited, 'items' if len(items) > limit or stack else '')
    return Scan(root, items, visited)


def start_index(items, entries, valid=lambda path: True):
    """Where a folder playlist starts: the most recently played half-watched item
    (a library entry with a position that is not watched) unless an item was
    finished after it; else the first unwatched after the most recently finished
    one; else the first unwatched; else the first. A sampled E08 last month does
    not beat E01-E05 watched this week: E06 is next. ``entries``: {key(path):
    Entry}; ``valid`` confirms a half-watched pick (Library.entry: still the same
    file, not a replaced one)."""
    found = [entries.get(key(path)) for path in items]
    watched = [i for i, entry in enumerate(found) if entry is not None and entry.watched]
    last = max(watched, key=lambda i: (found[i].updated, i), default=None)
    since = found[last].updated if last is not None else float('-inf')
    half = [i for i, entry in enumerate(found) if entry is not None and entry.position > 0 and not entry.watched]
    for index in sorted(half, key=lambda i: (-found[i].updated, i)):
        if found[index].updated >= since and valid(items[index]):
            return index
    unwatched = [i for i, entry in enumerate(found) if entry is None or not entry.watched]
    after = [i for i in unwatched if last is not None and i > last]
    return (after or unwatched or [0])[0]


def library_entries(library):
    """{key(path): Entry} for the whole library in one read of the store."""
    if library is None:
        return {}
    from .local_library import LIMIT as STORED
    return {key(entry.path): entry for entry in library.recent(STORED)}


@dataclass(eq=False)
class ScanJob:
    root: str
    subtitles: list = field(default_factory=list)   # opened with the folder: added to the first video
    playlist: bool = False                           # an .m3u8 / .m3u (load_playlist), not a folder
    several: list | None = None                      # several paths opened at once (run_several)
    cancel: threading.Event = field(default_factory=threading.Event)
    shown: bool = False                              # "Scanning folder…" is on the OSD
    open: object = None                              # the window's open its first video goes on (local_open.Open)


def run_scan(job, library):
    """The worker thread's part: (Scan, start index). The library is read here
    too: recent() checks each entry's file, and the queued files may be on a share."""
    scan = scan_folder(job.root, cancelled=job.cancel.is_set)
    if not scan.items or scan.stopped == 'cancelled':
        return scan, 0
    valid = (lambda path: library.entry(path) is not None) if library is not None else (lambda path: True)
    return scan, start_index(scan.items, library_entries(library), valid)


def needs_walk(path):
    """A folder or a playlist of files: expanding it reads the disk, maybe a share. A video's
    name says it is none (no look at the disk)."""
    return not is_video(path) and (is_file_playlist(path) or is_folder(path))


def existing(videos):
    """The videos that exist, each by its disc root or path (QueueFeature.opened). Looks at each: call
    it off the GUI thread."""
    return [disc_path(video) or os.path.abspath(video) for video in videos if os.path.exists(video)]


def run_several(job, library):
    """The worker thread's part of several paths opened at once: (their videos, the ones
    that exist, each by its disc root or path, whether the first had history; for
    QueueFeature.opened), 0."""
    videos = expand(job.several) or list(job.several)
    found = existing(videos)
    known = bool(found) and library is not None and library.entry(found[0]) is not None
    return (videos, found, known), 0


def run_playlist(job, library):
    """The worker thread's part of Open playlist: (PlaylistRead, start index), or (the
    OSError, 0) when the playlist cannot be read."""
    try:
        read = load_playlist(job.root)
    except OSError as error:
        return error, 0
    if not read.videos:
        return read, 0
    valid = (lambda path: library.entry(path) is not None) if library is not None else (lambda path: True)
    return read, start_index(read.videos[:LIMIT], library_entries(library), valid)


class ScanRelay(QObject):
    """Carries a finished scan from the worker thread to the GUI thread (queued); ``listed``
    a single file's folder (QueueFeature.file_opening); ``checked`` which of the Playlist page's files are
    there (QueueFeature.check_found)."""
    done = Signal(object, object)
    listed = Signal(int, object)
    checked = Signal(object)


def list_folder_videos(path):
    """The worker thread's part of a single file's folder: (the videos around ``path``, in
    natural order and at most LIMIT around it, the folder's video count)."""
    try:
        found = list_folder(os.path.dirname(path))
    except OSError:
        found = None
    videos = sorted(found.videos, key=lambda p: natural_key(os.path.basename(p))) if (
        found is not None and not found.disc) else []
    keys = [key(v) for v in videos]
    if key(path) not in keys:
        return [path], 1
    total = len(videos)
    if total > LIMIT:
        at = keys.index(key(path))
        start = max(0, min(at - LIMIT // 2, total - LIMIT))
        videos = videos[start:start + LIMIT]
    return videos, total


@dataclass
class Folder:
    """One folder of the playlist tree (playlist_tree): its own items and its
    subfolders, both in playlist order. ``key`` is its gear-menu page id."""
    name: str
    key: str
    parent: str = ''
    files: list = field(default_factory=list)      # [(playlist index, path)]
    folders: list = field(default_factory=list)    # [Folder]

    def indexes(self):
        """Every playlist index under this folder, in order."""
        return [i for i, _ in self.files] + [i for f in self.folders for i in f.indexes()]


ROOT_PAGE = 'queue'


def playlist_tree(items):
    """The playlist as its folder structure (design 11.2), rooted at the folder
    all items share (on different drives: one branch per drive). A folder that
    holds nothing but one subfolder is merged into it ("Show\\Season 1"), so no
    page is a single row to click through. Page ids: 'queue' for the root,
    'queue:<relative path>' below it."""
    root = Folder('Playlist', ROOT_PAGE)
    if not items:
        return root
    folders = [os.path.dirname(p) for p in items]
    try:
        base = os.path.commonpath(folders)
    except ValueError:   # on different drives
        base = None
    nodes = {(): root}
    for index, (path, folder) in enumerate(zip(items, folders)):
        parts = Path(folder).parts if base is None else Path(os.path.relpath(folder, base)).parts
        parts = tuple(p for p in parts if p not in ('', '.'))
        # Keyed by the folder names as Windows compares them (a playlist added
        # to by hand may spell one folder two ways); the first spelling shows.
        keys = tuple(os.path.normcase(p) for p in parts)
        for depth in range(1, len(parts) + 1):
            if keys[:depth] not in nodes:
                parent = nodes[keys[:depth - 1]]
                node = Folder(parts[depth - 1], f"{ROOT_PAGE}:{'/'.join(keys[:depth])}", parent.key)
                parent.folders.append(node)
                nodes[keys[:depth]] = node
        nodes[keys].files.append((index, path))

    def merge(node):
        for i, child in enumerate(node.folders):
            while not child.files and len(child.folders) == 1:
                only = child.folders[0]
                child = Folder(os.path.join(child.name, only.name), only.key, node.key, only.files, only.folders)
            child.parent = node.key
            for grandchild in child.folders:
                grandchild.parent = child.key
            node.folders[i] = child
            merge(child)
    merge(root)
    return root


def find_folder(node, key):
    if node.key == key:
        return node
    return next((found for child in node.folders if (found := find_folder(child, key)) is not None), None)


def _short(text, limit=48):
    """A long section header keeps its end (the folder's own name)."""
    return text if len(text) <= limit else '…' + text[-(limit - 1):]


def natural_order(paths):
    """Folder by folder, then by name ("Ep 2" before "Ep 10")."""
    return sorted(paths, key=lambda p: (natural_key(os.path.dirname(p)), natural_key(os.path.basename(p))))


@dataclass(frozen=True)
class Route:
    """Where Next and Previous go from ``path``, as the GUI thread knows it without looking at the
    disk (QueueFeature.route): the playlist in its play order (``items``: () when it has none),
    whether it wraps (Repeat ▸ The whole playlist), and what comes past its ends. Equal routes
    lead to the same files while the disk stays as it was; ``find`` looks at the disk."""
    path: str
    items: tuple = ()
    wrap: bool = False
    ghost: bool = False       # the file playing was taken out of the playlist: never through the folder
    stop: bool = False        # a shuffled playlist that holds it: it ends there
    seasons: bool = False     # past the playlist: the folder, then the next season (else the folder only)

    def find(self, step, exists=None):
        """The file Next (step > 0) or Previous opens, or None. Reads folders: off the GUI thread."""
        found = sequence_neighbor(self.items, self.path, step, exists, self.wrap)
        if self.ghost:
            return Path(found) if found is not None and key(found) != key(self.path) else None
        if found is not None:
            return Path(found)
        if self.stop:
            return None
        return season_neighbor(self.path, step) if self.seasons else neighbor(self.path, step)


def sequence_neighbor(items, path, step, exists=None, wrap=False):
    """PlayQueue.neighbor over ``items`` (a play order)."""
    exists = exists or os.path.exists
    wanted = key(path) if path else None
    index = next((i for i, item in enumerate(items) if key(item) == wanted), None) if wanted else None
    if index is None or not step:
        return None
    direction = 1 if step > 0 else -1
    remaining, count = abs(step), len(items)
    for moved in range(1, count + 1 if wrap else count):
        position = index + direction * moved
        if not wrap and not 0 <= position < count:
            return None
        candidate = items[position % count]
        if exists(candidate):
            remaining -= 1
            if not remaining:
                return candidate
    return None


class PlayQueue:
    """An ordered list of distinct files (pure; no Qt). The open file's place
    in it is looked up by path, so opening a file from elsewhere simply leaves
    the queue inactive until a queued file plays again."""

    def __init__(self, paths=()):
        self.items = []
        self.set(paths)

    def __len__(self):
        return len(self.items)

    def __iter__(self):
        return iter(self.items)

    def set(self, paths):
        self.items = []
        self.add(paths)

    def add(self, paths):
        """Append the files not already queued; returns how many were added."""
        known = {key(p) for p in self.items}
        added = 0
        for path in paths:
            if len(self.items) >= LIMIT:
                break
            if str(path) and key(path) not in known:
                known.add(key(path))
                self.items.append(os.path.abspath(str(path)))
                added += 1
        return added

    def remove(self, path):
        self.items = [p for p in self.items if key(p) != key(path)]

    def clear(self):
        self.items = []

    def index(self, path):
        if not path:
            return None
        wanted = key(path)
        return next((i for i, item in enumerate(self.items) if key(item) == wanted), None)

    def move(self, path, other):
        """Swap ``path`` with the queued file ``other`` (Move up / Move down); True when both are queued."""
        a, b = self.index(path), self.index(other)
        if a is None or b is None or a == b:
            return False
        self.items[a], self.items[b] = self.items[b], self.items[a]
        return True

    def neighbor(self, path, step, exists=None, order=None, wrap=False):
        """The queued file ``step`` places from ``path`` (files and discs that vanished are
        skipped), or None past either end or when ``path`` is not queued. ``order``: the
        play order when it is not the list's (shuffle); ``wrap``: past the end comes the
        start again (repeat the playlist), up to ``path`` itself. Looks at the disk (``exists``,
        os.path.exists): Route.find calls it off the GUI thread."""
        return sequence_neighbor(self.items if order is None else list(order), path, step, exists, wrap)

    def label(self, path):
        """"2/5" while ``path`` is queued, else "5 files"."""
        index = self.index(path)
        return f'{index + 1}/{len(self.items)}' if index is not None else f'{len(self.items)} files'

    def dump(self):
        return json.dumps(self.items)

    @classmethod
    def load(cls, text):
        try:
            items = json.loads(text) if text else []
        except (TypeError, ValueError):
            items = []
        return cls(p for p in items if isinstance(p, str) and p) if isinstance(items, list) else cls()


@dataclass
class Batch:
    """The files of the latest multi-open, for joining late hand-offs."""
    time: float                                    # the latest arrival
    paths: list = field(default_factory=list)      # its videos (natural order once joined)
    opened: dict = field(default_factory=dict)     # key -> had history (None: not known yet), each file it opened
    subtitles: list = field(default_factory=list)  # subtitle files waiting for the batch's video


# ---------------------------------------------------------------- home page grouping

@dataclass
class Group:
    entry: object            # the show's most recent library entry (or the only one)
    members: list            # every entry path in the group
    show: tuple | None       # local_media.show_key, None for films


def group_recent(entries, limit):
    """Recent entries (newest first) with a show's episodes folded into one group
    led by its newest. Files that are not episodes stay one group each."""
    groups, shows = [], {}
    for entry in entries:
        show = show_key(entry.path)
        if show is not None and show in shows:
            shows[show].members.append(entry.path)
            continue
        group = Group(entry, [entry.path], show)
        groups.append(group)
        if show is not None:
            shows[show] = group
    return groups[:limit]


NEXT_EPISODE = 'Next episode'     # a show's home row once its next episode is found


def next_episode(path):
    """(next file, "Next episode") after a watched episode, or None. The label names no episode:
    the home page's row shows the file's name, which does."""
    found = season_neighbor(path, 1)
    if found is None:
        return None
    return str(found), NEXT_EPISODE


# ---------------------------------------------------------------- the feature

def queue_of(window):
    """The window's QueueFeature, or None (tests may build windows without it)."""
    return next((f for f in getattr(window, 'features', ()) if isinstance(f, QueueFeature)), None)


def target(window, step):
    """Where next (step > 0) / previous goes from the open file: queue, folder, season."""
    found = route(window)
    return found.find(step) if found is not None else None


def route(window):
    """The open file's Route (no look at the disk), None when no file is open. While a file is being
    opened (window.opening()) and named as a video, its Route: Next pressed twice goes two files on
    (as _current); a folder, a playlist or a disc being opened goes from the open file."""
    path = getattr(window, 'local_path', '')
    if not path:
        return None
    opening = window.opening() if hasattr(window, 'opening') else None
    if opening is not None and is_video(opening.path):
        path = str(opening.path)
    feature = queue_of(window)
    return feature.route(path) if feature is not None else Route(str(path))


def cancel_scan(window):
    """Opening anything else drops a folder scan still running."""
    feature = queue_of(window)
    if feature is not None:
        feature.cancel_scan()


def scanning(window):
    """A folder the user opened is still being scanned: it plays next."""
    feature = queue_of(window)
    return feature is not None and feature.job is not None


def ghost_place(removed, sequence):
    """Where the removed file playing goes back into ``sequence`` (paths) for Next and
    Previous: after the nearest video before it in the order it was removed from that is
    still listed, else before the nearest one after it, else first. Later removes, moves and
    adds change ``sequence``; the ghost order (keys) stays as it was."""
    gone, ghost = removed
    places = {key(item): i for i, item in enumerate(sequence)}
    at = ghost.index(gone) if gone in ghost else len(ghost)
    for earlier in reversed(ghost[:at]):
        if earlier in places:
            return places[earlier] + 1
    for later in ghost[at + 1:]:
        if later in places:
            return places[later]
    return 0


class QueueFeature(Feature):
    PAGES = {'queue': 'Playlist', 'repeat': 'Repeat'}
    PARENTS = {'repeat': 'queue'}

    def __init__(self, window):
        super().__init__(window)
        self.queue = PlayQueue()
        self.seasons = True
        self.repeat = 'off'        # REPEATS (queue/repeat)
        self.shuffle = False       # queue/shuffle: Next follows a shuffled order of the playlist
        self.order = None          # that order (paths), for the playlist it was made for
        self._order_for = None
        self.shuffler = random.Random()   # tests seed it
        self.shuffle_turns = 0     # set_shuffle calls: a page's playlist makes its shuffled order again
        self.batch = None
        self.last_opened = []
        self.last_known = False
        self.job = None          # the folder scan running (ScanJob)
        self.relay = None
        self.announce = None     # [key, summary, resumed at] for the folder playlist's first file
        self._focus = None       # the Playlist page row to keep in view after a change
        self.listing = None      # the file whose folder is being listed (file_opening)
        self.listing_token = 0
        self.removed = None      # (key, the play order's keys then) of the file playing, taken out (target)
        self.changes = 0         # set_queue calls: an open that found its files later sees whether one came since
        self.found = {}          # key(path) -> whether the file was there when last looked up (check_found)
        self.checking = None     # the paths being looked up on a worker thread; then the ones asked for meanwhile
        self.undo = None         # the Playlist page's last Remove (take_out), until put_back or it lapses

    # -- navigation
    def target(self, path, step):
        """Next (step > 0) or previous from ``path`` (route(path).find)."""
        return self.route(path).find(step)

    def route(self, path):
        """The Route from ``path``: the playlist in its play order (shuffled, and from the end to the
        start again under Repeat ▸ The whole playlist), then the folder and the next season. A
        shuffled playlist that has played through ends there: the folder's order would only repeat
        what it played. Made on the GUI thread (the shuffled order is made here); no disk."""
        removed, wrap = self.removed, self.repeat == 'all'
        if removed is not None and path and key(path) == removed[0] and self.queue.index(path) is None:
            # The file playing was taken out of the playlist: Next and Previous go on from its
            # place, never through the folder, which would bring back what was removed.
            sequence = list(self.play_order() or self.queue.items)
            sequence.insert(ghost_place(removed, sequence), str(path))
            return Route(str(path), tuple(sequence), wrap, ghost=True)
        stop = self.shuffle and self.queue.index(path) is not None
        return Route(str(path), tuple(self.play_order() or self.queue.items), wrap, stop=stop, seasons=self.seasons)

    def play_order(self):
        """The shuffled play order (paths; the file playing first when it is in the playlist),
        made again whenever the playlist changes; None in list order."""
        if not self.shuffle or not len(self.queue):
            return None
        items = tuple(self.queue.items)
        if self._order_for != items:
            if self.order is not None and self._order_for is not None:
                # The playlist changed (a remove, a move, an add): the order played so far stays,
                # new videos join it at random places after the file playing.
                keys = {key(p) for p in items}
                kept = [p for p in self.order if key(p) in keys]
                known = {key(p) for p in kept}
                current = key(self.window.local_path) if getattr(self.window, 'local_path', '') else None
                start = next((i + 1 for i, p in enumerate(kept) if key(p) == current), 0)
                for path in (p for p in items if key(p) not in known):
                    kept.insert(self.shuffler.randint(start, len(kept)), path)
                self.order = kept
            else:
                current = key(self.window.local_path) if getattr(self.window, 'local_path', '') else None
                rest = [p for p in items if key(p) != current]
                self.shuffler.shuffle(rest)
                self.order = [p for p in items if key(p) == current][:1] + rest
            self._order_for = items
        return self.order

    def set_repeat(self, mode):
        if mode not in REPEATS:
            return
        self.repeat = mode
        self.settings.setValue('queue/repeat', mode)
        if getattr(self.window, 'loaded', False):
            self.backend.set('loop-file', 'inf' if mode == 'one' else 'no')   # this file; the next get load_options
        self._neighbors_changed()

    def set_shuffle(self, enabled):
        self.shuffle = bool(enabled)
        self.settings.setValue('queue/shuffle', self.shuffle)
        self.order = self._order_for = None     # a new order, from the file playing
        self.shuffle_turns += 1
        self._neighbors_changed()

    def cycle_repeat(self):
        modes = list(REPEATS)
        self.set_repeat(modes[(modes.index(self.repeat) + 1) % len(modes)])
        self.window.show_text(f'Repeat: {REPEATS[self.repeat]}')

    def toggle_shuffle(self):
        self.set_shuffle(not self.shuffle)
        self.window.show_text('Shuffle on' if self.shuffle else 'Shuffle off')

    def _neighbors_changed(self):
        update = getattr(self.window, '_update_neighbor_buttons', None)
        if update is not None and (getattr(self.window, 'local_path', '') or getattr(self.window, 'stream_url', '')):
            update()                # a page's playlist follows Repeat and Shuffle too

    def set_queue(self, paths):
        self.changes += 1
        self.queue.set(paths)
        self.removed = None
        self.order = self._order_for = None     # a new playlist: a new shuffled order
        self._save()

    def _save(self):
        self.settings.setValue('queue/items', self.queue.dump())

    def restore(self, settings):
        self.queue = PlayQueue.load(settings.value('queue/items', '') or '')
        self.seasons = settings.value('library/seasons', True, bool)
        repeat = settings.value('queue/repeat', 'off')
        self.repeat = repeat if repeat in REPEATS else 'off'
        self.shuffle = settings.value('queue/shuffle', False, bool)

    def set_seasons(self, enabled):
        self.seasons = bool(enabled)
        self.settings.setValue('library/seasons', self.seasons)
        update = getattr(self.window, '_update_neighbor_buttons', None)
        if update is not None and getattr(self.window, 'local_path', ''):
            update()

    # -- folders (11.2)
    def open_folder(self, folder, subtitles=(), record=None):
        """Scan ``folder`` (and its subfolders) on a worker thread; the playlist
        replaces the queue and opens at its start item once it is done. Opening
        anything else meanwhile, or closing the window, drops the result."""
        self.cancel_scan()
        job = self.job = ScanJob(os.path.abspath(str(folder)), [os.path.abspath(p) for p in subtitles],
                                 open=record)
        self._start(job)

    def _relay(self):
        if self.relay is None:
            self.relay = ScanRelay(self.window)
            self.relay.done.connect(self._scanned)
            self.relay.listed.connect(self._listed)
            self.relay.checked.connect(self._checked)
        return self.relay

    def _start(self, job):
        relay = self._relay()
        self.window.setCursor(Qt.CursorShape.BusyCursor)
        QTimer.singleShot(SCANNING_MS, self.window, lambda: self._scanning(job))
        threading.Thread(target=self._work, args=(job, self.library, relay), name='luxacris-folder-scan',
                         daemon=True).start()

    @staticmethod
    def _work(job, library, relay):
        try:
            if job.several is not None:
                result = run_several(job, library)
            elif job.playlist:
                result = run_playlist(job, library)
            else:
                result = run_scan(job, library)
        except Exception as error:   # never leave the window waiting
            log.exception('scanning %s failed', job.root)
            result = ((error, 0) if job.playlist else ((list(job.several), [], False), 0) if job.several is not None
                      else (Scan(job.root, []), 0))
        try:
            relay.done.emit(job, result)
        except RuntimeError:   # the window is gone
            pass

    def _scanning(self, job):
        if job is self.job:   # still running: say so (the busy cursor alone is easy to miss)
            job.shown = True
            self.window.show_text('Scanning folder…', 60000)

    def cancel_scan(self):
        job, self.job = self.job, None
        if job is not None:
            job.cancel.set()
            self.window.unsetCursor()
            if job.shown:
                self.window.show_text('', 1)   # clears "Scanning folder…"

    def _scanned(self, job, result):
        if job is not self.job:
            return   # replaced, cancelled or the window closed
        self.cancel_scan()
        if job.several is not None:
            self._several_expanded(job, *result[0])
            return
        if job.playlist:
            self._playlist_read(job, *result)
            return
        scan, start = result
        window = self.window
        if not scan.items:
            window._open_failed(job.open, f'No video files in {job.root}')
            return
        self.set_queue(scan.items)
        first = scan.items[start]
        self.announce = [key(first), scan.summary(), 0]
        window.open_path(first, subtitles=job.subtitles, record=job.open)

    def load_options(self, entry):
        # Where open_path resumes the playlist's first file (its own toast is replaced below).
        if self.announce and key(self.window.local_path) == self.announce[0]:
            self.announce[2] = getattr(self.window, '_resume_toast', 0)
        # Repeat ▸ This video: mpv plays the file again at its end (per file, so a stream or a
        # calibration clip after it is unaffected).
        return {'loop-file': 'inf' if self.repeat == 'one' else 'no'}

    # -- several paths at once, folders or playlists among them
    def open_several(self, paths, subtitles=(), record=None):
        """Expand ``paths`` on a worker thread (open_paths: folders and playlists among them);
        the first video opens once it is done, as open_paths opens one. Opening anything else
        meanwhile, or closing the window, drops the result."""
        self.cancel_scan()
        self.opened([])     # opened later: no batch adopts it
        job = self.job = ScanJob(os.path.abspath(str(paths[0])), [os.path.abspath(p) for p in subtitles],
                                 several=[str(p) for p in paths], open=record)
        self._start(job)

    def _several_expanded(self, job, videos, found, known):
        window = self.window
        self.opened(found, known)
        window.open_path(videos[0], subtitles=job.subtitles, record=job.open)

    # -- a single file brings its folder
    def file_opening(self, path):
        """open_path is opening the file ``path`` (not a disc): one not in the playlist makes
        the videos of its folder the playlist, in name order, so Next and Previous work. A
        folder of more than LIMIT videos gives the LIMIT around the file. The file plays at
        once as a playlist of one; the folder is listed on a worker thread (a share can take
        seconds) and becomes the playlist when it is back, unless the playlist or the file
        changed meanwhile."""
        if self.removed is not None and key(path) != self.removed[0]:
            self.removed = None
        if self.queue.index(path) is not None:
            return
        path = os.path.abspath(str(path))
        self.set_queue([path])
        self.listing_token += 1
        token, relay = self.listing_token, self._relay()
        self.listing = path

        def work():
            try:
                result = list_folder_videos(path)
            except Exception:
                log.exception('listing the folder of %s failed', path)
                result = [path], 1
            try:
                relay.listed.emit(token, (path, *result))
            except RuntimeError:   # the window is gone
                pass
        threading.Thread(target=work, name='luxacris-folder-list', daemon=True).start()

    def check_found(self, paths):
        """Look up on a worker thread whether ``paths`` are there (a share can take seconds); the open page
        shows what changed when the answer is back (_checked). Paths asked for while a lookup runs are
        looked up after it."""
        if not paths:
            return
        if self.checking is not None:
            self.checking = list(paths)
            return
        self.checking = []
        relay, paths = self._relay(), list(paths)

        def work():
            try:
                result = {key(path): os.path.exists(path) for path in paths}
            except Exception:     # never left looking up: the page keeps what it showed
                log.exception('looking up the playlist files failed')
                result = {}
            try:
                relay.checked.emit(result)
            except RuntimeError:   # the window is gone
                pass
        threading.Thread(target=work, name='luxacris-playlist-check', daemon=True).start()

    def _checked(self, result):
        again, self.checking = self.checking, None
        changed = any(self.found.get(name, True) != there for name, there in result.items())
        self.found.update(result)
        if changed:
            menu = getattr(self.window, 'settings_menu', None)
            if menu is not None:
                menu.refresh_status()
        if again:
            self.check_found(again)

    def _listed(self, token, result):
        if token != self.listing_token:
            return
        self.listing = None
        path, videos, total = result
        playing = getattr(self.window, 'local_path', '') or ''
        if not playing or key(playing) != key(path) or [key(p) for p in self.queue.items] != [key(path)]:
            return                 # closed, another file, or the playlist changed meanwhile: theirs wins
        if len(videos) <= 1:
            return
        self.set_queue(videos)
        self._neighbors_changed()
        if total > len(videos):
            self.window.show_text(f'Playlist · {len(videos)} of {total} videos in this folder', 3000)
        menu = getattr(self.window, 'settings_menu', None)
        if menu is not None:
            menu.refresh_status()

    # -- .m3u8 playlists
    def open_playlist(self, path, record=None):
        """Open an .m3u8 / .m3u: its videos (folders and discs in it count as when opened)
        become the playlist, which starts where a folder's would (start_index). Read on a
        worker thread as a folder is (each entry is looked up, maybe on a share)."""
        self.cancel_scan()
        self.job = ScanJob(os.path.abspath(str(path)), playlist=True, open=record)
        self._start(self.job)

    def _playlist_read(self, job, read, start):
        name = os.path.basename(job.root)
        window = self.window
        if isinstance(read, BaseException):
            reason = read.strerror if isinstance(read, OSError) and read.strerror else read
            window._open_failed(job.open, f'Could not open the playlist {name}: {reason}')
            return
        videos = read.videos[:LIMIT]
        if not videos:
            skipped = read.summary(0).split(' · ')[2:]     # without 'Playlist · 0 videos'
            window._open_failed(job.open, f'No videos found from the playlist {name}' + (
                f' ({" · ".join(skipped)})' if skipped else ''))
            return
        self.set_queue(videos)
        first = videos[min(start, len(videos) - 1)]
        summary = read.summary(len(videos))
        if len(read.videos) > len(videos):
            summary = summary.replace(f'Playlist · {len(videos)} video', f'Playlist · {len(videos)} of '
                                      f'{len(read.videos)} video', 1)
        self.announce = [key(first), summary, 0]
        window.open_path(first, record=job.open)

    def ask_save_path(self):
        """Where Save playlist… writes (the dialog; tests replace it). '' when cancelled."""
        window = self.window
        folder = os.path.dirname(self.queue.items[0]) if len(self.queue) else getattr(window, 'last_folder', '')
        path, _ = QFileDialog.getSaveFileName(window, 'Save playlist', os.path.join(folder, PLAYLIST_NAME),
                                              PLAYLIST_FILTER)
        return path

    def save_playlist(self):
        path = self.ask_save_path()
        if not path:
            return False
        if not is_playlist(path):
            path += '.m3u8'
        try:
            write_playlist(path, self.queue.items)
        except OSError as error:
            self.window.show_text(f'Playlist not saved: {error.strerror or error}', 4000)
            return False
        self.window.show_text(f'Playlist saved · {osd_literal(os.path.basename(path))}', 3000)
        return True

    def ask_open_path(self):
        """The playlist Open playlist… opens (the dialog; tests replace it). '' when cancelled."""
        path, _ = QFileDialog.getOpenFileName(self.window, 'Open playlist', getattr(self.window, 'last_folder', ''),
                                              'Playlist (*.m3u8 *.m3u);;All files (*)')
        return path

    def open_playlist_dialog(self):
        path = self.ask_open_path()
        if path:
            self.window.open_path(path)

    def file_loaded(self):
        announce, self.announce = self.announce, None
        if not announce or key(self.window.local_path) != announce[0]:
            return
        text = osd_literal(announce[1])
        if announce[2]:
            start_over = self.window.key_text('start_over')
            text += f'\nResumed at {clock_text(announce[2])}' + (f' · {start_over}: start over' if start_over else '')
        self.window.show_text(text, 4000)

    def close(self):
        self.cancel_scan()

    # -- multi-open
    def opened(self, videos, known=False, verify=False):
        """open_paths is about to open ``videos[0]`` ([] when it opens no video):
        several become the queue. ``known``: whether the first had history, read
        before opening it records it (on a worker thread). ``verify``: the paths as
        asked, not looked at yet: the open's thread finds which exist (``verified``),
        and they become the queue then."""
        self.last_opened = list(videos)
        self.last_known = None if verify else bool(videos) and bool(known)
        if len(videos) > 1 and not verify:
            self.set_queue(videos)

    def verified(self, asked, found, known, changes, playable):
        """The open of open_paths' ``asked`` videos found those that exist (``found``) and whether
        the first had history: as ``opened`` with them, unless the playlist changed since
        (``changes``: a hand-off joined). A batch begun with ``asked`` keeps them; it ends when the
        first is not a video that plays (``playable`` False: missing, a folder, a playlist)."""
        batch = self.batch
        mine = batch is not None and [key(p) for p in batch.paths] == [key(p) for p in asked]
        if self.changes == changes:
            self.opened(found if playable else [], known)
        if mine:
            if not playable or not found:
                self.batch = None
            else:
                batch.paths = list(found) if self.changes == changes else batch.paths
                batch.opened = {key(found[0]): known}

    def history_known(self, path, known):
        """An open found whether ``path`` had history: a batch that opened it without knowing notes it."""
        batch = self.batch
        if batch is not None and key(path) in batch.opened and batch.opened[key(path)] is None:
            batch.opened[key(path)] = bool(known)

    def _current(self):
        window = self.window
        opening = window.opening() if hasattr(window, 'opening') else None   # being looked at: it opens next
        return str(opening.path) if opening is not None else window.local_path or window.initial_source

    def begin_batch(self):
        """The files just opened came from "Open with" or the command line: other
        Explorer processes' hand-offs may still join them (not so for a drop).
        Only when that call really opened a video: a batch never adopts a file
        that was already playing."""
        videos, self.last_opened = self.last_opened, []
        current = self._current()
        if not videos or not current or key(current) != key(videos[0]):
            self.batch = None
            return
        self.batch = Batch(clock(), list(videos), {key(videos[0]): self.last_known})

    def hold_batch(self):
        """The command line's files count as arriving now (main: the event loop
        delivers the other processes' hand-offs only once it runs)."""
        if self.batch is not None:
            self.batch.time = clock()

    def _live_batch(self):
        batch = self.batch
        if batch is None or clock() - batch.time > BATCH_SECONDS:
            return None
        return batch

    def hold_subtitles(self, paths):
        """Subtitle files handed over alone wait BATCH_SECONDS for a video of the
        same selection (Explorer may start the .srt's process first) before they
        go to whatever is playing (True: taken)."""
        if not paths or any(Path(p).suffix.lower() not in SUBTITLE_EXTENSIONS for p in paths):
            return False
        self.batch = Batch(clock(), [], {}, [os.path.abspath(p) for p in paths])
        self._flush_later(self.batch)
        return True

    def _flush_later(self, batch):
        QTimer.singleShot(int(BATCH_SECONDS * 1000) + 50, self.window, lambda: self._flush(batch))

    def _flush(self, batch):
        if batch is not self.batch or batch.paths:
            return  # a video joined: the subtitles went to it
        left = BATCH_SECONDS - (clock() - batch.time)
        if left > 0:
            self._flush_later(batch)  # more subtitles arrived meanwhile
            return
        self.batch = None
        self.window.open_paths(batch.subtitles)

    def _forget_transient(self, path, batch):
        """A file this batch opened only for a moment leaves no "Continue
        watching" entry. Anything that had history before, or real watch time
        now, is kept. On the window's saving thread after its save of the file (local_open.Saver): the
        save would bring the entry back, and the library's file is not read on the GUI thread."""
        library = self.library
        if batch.opened.get(key(path), True) is not False or library is None:
            return      # had history, or not known yet

        def forget():
            entry = library.entry(path)
            if entry is not None and not entry.watched and entry.position < TRANSIENT_SECONDS:
                library.forget(path)
        job = getattr(self.window, 'library_job', None)
        if job is not None:
            job(forget)
        else:
            forget()

    def join(self, paths):
        """Add hand-off ``paths`` to the latest batch when it is still open
        (True: handled). The batch becomes the queue in natural order, and its
        first file plays: Explorer's processes race, so whichever file opened
        first was arbitrary."""
        batch = self._live_batch()
        if batch is None:
            return False
        window = self.window
        plain = [p for p in paths if Path(p).suffix.lower() not in SUBTITLE_EXTENSIONS]
        if any(needs_walk(p) for p in plain):
            return False   # a folder or a playlist: open_paths expands it off the GUI thread
        videos = expand(plain)
        subtitles = [os.path.abspath(p) for p in paths if Path(p).suffix.lower() in SUBTITLE_EXTENSIONS]
        if not videos and not subtitles:
            return False   # nothing playable: open_paths says so
        batch.time = clock()
        if not videos and not batch.paths:
            batch.subtitles += subtitles  # still waiting for the selection's video
            return True
        if videos:
            batch.paths = natural_order(dict.fromkeys(batch.paths + videos))
            self.set_queue(batch.paths)
            current, first = self._current(), batch.paths[0]
            subtitles = batch.subtitles + subtitles
            batch.subtitles = []
            if not current or key(current) != key(first):
                known = None        # the open finds it (history_known)
                # The subtitles waiting for the open this one replaces go with it.
                window.open_path(first, subtitles=list(window.subtitles_after_open()) + subtitles)
                batch.opened[key(first)] = known
                if current:
                    self._forget_transient(current, batch)
                return True
        for subtitle in subtitles:
            if window.loaded and window.opening() is None:
                window.add_subtitle(subtitle)
            else:
                window.subtitles_after_open().append(subtitle)
        return True

    # -- adding
    def actions(self):
        return [Action('add_to_queue', 'Add to playlist…', 'Files', ('Ctrl+Shift+O',), lambda: self.add_dialog(),
                       home=True),
                Action('shuffle', 'Shuffle on/off', 'Files', (), lambda: self.toggle_shuffle()),
                Action('repeat', 'Repeat: off, this video, the playlist', 'Files', (), lambda: self.cycle_repeat())]

    def add_dialog(self):
        window = self.window
        paths, _ = QFileDialog.getOpenFileNames(window, "Add to playlist", getattr(window, 'last_folder', ''),
                                                VIDEO_FILTER)
        if paths:
            self.add(paths)

    def add(self, paths):
        """Queue ``paths`` after the open file (playing the first when nothing is open)."""
        videos = expand(paths)
        if not videos:
            return 0
        window = self.window
        current = window.local_path
        if not current:
            self.set_queue(videos)
            window.open_path(videos[0])
            return len(videos)
        if self.queue.index(current) is None:
            self.queue.set([current])  # a queue starts with the file playing now
        added = self.queue.add(videos)
        self._save()
        window._update_neighbor_buttons()
        window.show_text(f'Added {added} to the playlist · {osd_literal(self.queue.label(current))}' if added
                         else 'Already in the playlist')
        return added

    def play(self, path):
        self.window.open_path(path)

    def remove(self, path):
        """Take `path` out of the playlist (the Playlist page's Remove from playlist, the error
        banner's Remove for a file that failed). The file playing goes on playing, and Next and
        Previous go on from its place in the playlist (target)."""
        playing = getattr(self.window, 'local_path', '') or ''
        if playing and key(path) == key(playing) and self.queue.index(path) is not None:
            # Only the file playing leaves a ghost; it stays through later removes and moves.
            self.removed = (key(path), [key(item) for item in (self.play_order() or self.queue.items)])
        self.queue.remove(path)
        self._save()
        if getattr(self.window, 'local_path', ''):
            self.window._update_neighbor_buttons()

    def take_out(self, path, menu):
        """The Playlist page's Remove: remove(), and Undo remove (a row pinned under the page's rows,
        Ctrl+Z) puts the video back while ``menu`` stays open and the playlist has not changed since."""
        before = (list(self.queue.items), self.order, self._order_for, self.removed)
        self.remove(path)
        self.undo = (path, before, tuple(self.queue.items), time.monotonic(), menu)

    def undo_offered(self):
        """Whether Undo remove can put the last removed video back: the menu it was removed in has
        stayed open on a Playlist page and the playlist is as the Remove left it."""
        if self.undo is None:
            return False
        _, _, after, when, menu = self.undo
        hidden = getattr(menu, '_hidden_at', None)     # when the menu last closed
        page = getattr(menu, 'page', '') or ''
        return (tuple(self.queue.items) == after and menu.isVisible() and (hidden is None or hidden < when)
                and (page == ROOT_PAGE or page.startswith(ROOT_PAGE + ':')))

    def put_back(self):
        """Undo remove: the playlist, its shuffled order and the playing file's place as they were
        before the last Remove; the page shows the video again. False when nothing can be put back."""
        if not self.undo_offered():
            self.undo = None
            return False
        path, (items, order, order_for, removed), _, _, menu = self.undo
        self.undo = None
        self.queue.items = items
        self.order, self._order_for, self.removed = order, order_for, removed
        self._save()
        if getattr(self.window, 'local_path', ''):
            self.window._update_neighbor_buttons()
        self._focus = media_name(path)
        menu.options(menu.page)
        return True

    def move(self, path, other):
        """Swap two items (Move up / Move down on the Playlist page)."""
        if self.queue.move(path, other):
            self._save()
            self._neighbors_changed()

    def clear(self):
        self.queue.clear()
        self.removed = None
        self._save()
        if getattr(self.window, 'local_path', ''):
            self.window._update_neighbor_buttons()

    # -- UI
    def live_value(self):
        """The Playlist pages re-render when the list or the playing item changes (R1), or a file is found gone
        or back (check_found), a page's playlist too (its entries, the one playing, opening or failed, its title)."""
        from .local_addresses import streams_of
        streams = streams_of(self.window)
        page = (tuple(streams.page_entries()), streams.current_index(), tuple(streams.failures.items()),
                bool(self.window.loading), streams.page_title) if streams is not None else None
        gone = tuple(sorted(name for name, there in self.found.items() if not there))
        return tuple(self.queue.items), self.queue.index(self.window.local_path), page, gone

    def main_rows(self):
        # Always shown (11.2): "3/24" while the open file is in it, "24 files" when not; a page's
        # playlist's "2/5" while one plays (design 11.31).
        from .local_addresses import streams_of
        streams = streams_of(self.window)
        page = streams.playlist_label() if streams is not None else None
        if page:
            return [('after:speed', ('Playlist', page, 'playlist-play', 'queue'))]
        value = self.queue.label(self.window.local_path) if len(self.queue) else 'Empty'
        return [('after:speed', ('Playlist', value, 'playlist-play', 'queue'))]

    def fill(self, menu, page):
        if page == 'repeat':
            menu.note('What plays at the end of a video: Off plays the next video in the playlist, This video '
                      'plays it again, The whole playlist starts the playlist again after the last video.')
            for mode, label in REPEATS.items():
                menu.row(label, checked=self.repeat == mode,
                         callback=menu._stay(page, lambda m=mode: self.set_repeat(m), label))
            return True
        if page != ROOT_PAGE and not page.startswith(ROOT_PAGE + ':'):
            return False
        window = self.window
        current = self.queue.index(window.local_path)
        tree = playlist_tree(self.queue.items)
        shown = menu.TITLES.get(page), menu.PARENTS.get(page)   # the back row options() already drew
        self._register(menu, tree)
        folder = find_folder(tree, page)
        if folder is None:   # a folder gone from a changed playlist: the top page
            menu.options(ROOT_PAGE)
            return True
        if (menu.TITLES.get(page), menu.PARENTS.get(page)) != shown:
            menu.options(page)   # the playlist changed its shape: draw the back row again
            return True
        reveal = None
        if folder is tree:
            # A page's playlist plays (design 11.31): its entries first, then the playlist of files.
            from .local_addresses import streams_of
            streams = streams_of(window)
            reveal = streams.fill_playlist(menu) if streams is not None else None
        # The folder's own videos, then its subfolders: the playlist's order.
        files = [path for _, path in folder.files]
        for at, (index, path) in enumerate(folder.files):
            # A file gone since it was listed says so and stays, so it can still be removed (check_found).
            there = self.found.get(key(path), True)
            # Every row of the Playlist has its glyph (local_ui.icon_rule): a video the home page's
            # Open file… one, the video playing the console's play glyph (in place of the tick).
            row = menu.row(media_name(path), '' if there else 'Not found',
                           'play' if index == current else 'file-video-outline', checked=index == current,
                           callback=(lambda _=False, p=path: (menu.hide(), self.play(p))) if there else None)
            row.setToolTip(f'{path}\n{self.ITEM_HINT}')
            self._item_controls(menu, page, row, path, files[at - 1] if at else None,
                                files[at + 1] if at + 1 < len(files) else None)
            if index == current:
                reveal = row
        self.check_found(files)
        for child in folder.folders:
            indexes = child.indexes()
            value = (f'Playing · {indexes.index(current) + 1}/{len(indexes)}' if current in indexes
                     else f"{len(indexes)} video{'s' if len(indexes) != 1 else ''}")
            row = menu.row(_short(child.name), value, 'folder-outline',
                           lambda _=False, key=child.key: menu.options(key), arrow=True)
            if current in indexes:
                reveal = row
        if self.undo_offered():
            # Pinned under the rows, so a long page keeps it in view.
            removed = media_name(self.undo[0])
            undo = menu.row('Undo remove', removed, 'undo', callback=lambda _=False: self.put_back(), add=False)
            undo.setToolTip(window.key_tip(f'Put {removed} back in the playlist', 'undo_remove')
                            if hasattr(window, 'key_tip') else f'Put {removed} back in the playlist')
            menu.footer_rows.addWidget(undo)
            menu.footer.show()
            undo.show()
        if folder is not tree:
            focus, self._focus = self._focus, None
            body = menu.body
            QTimer.singleShot(0, menu, lambda: self._reveal(menu, body, focus, reveal))
            return True
        if not len(self.queue):
            menu.note('Empty. Opening a folder makes its videos and subfolders the playlist; so do several '
                      'files opened at once.')
            menu.row('Open folder…', glyph='folder-open-outline', callback=lambda: (menu.hide(), window.open_folder()),
                     opens='dialog')
        menu.row('Add to playlist…', window.key_text('add_to_queue'), 'playlist-plus',
                 lambda: (menu.hide(), self.add_dialog()), opens='dialog')
        menu.row('Open playlist…', glyph='playlist-play', callback=lambda: (menu.hide(), self.open_playlist_dialog()),
                 opens='dialog')
        if len(self.queue):
            menu.row('Save playlist…', glyph='content-save-outline',
                     callback=lambda: (menu.hide(), self.save_playlist()), opens='dialog')
            menu.row('Clear playlist', glyph='playlist-remove', callback=lambda: (self.clear(), self._stay(menu, 'Add to')))
        menu.toggle_row('Shuffle', '', self.shuffle,
                        lambda _=False: (self.set_shuffle(not self.shuffle), self._stay(menu, 'Shuffle')),
                        glyph='shuffle-variant').setToolTip('Next and Previous follow a shuffled order of the playlist, or of a '
                                     "page's playlist while one plays; the list keeps its own.")
        menu.row('Repeat', REPEAT_SHORT[self.repeat], 'repeat', lambda: menu.options('repeat'), arrow=True)
        autoplay = bool(getattr(window, 'autoplay_next', True))
        menu.toggle_row('Play the next file automatically', '', autoplay,
                        lambda _=False: (window.set_autoplay(not autoplay), self._stay(menu, 'Play the next')),
                        glyph='skip-next').setToolTip('At the end of a video, count down and open the next one (Esc cancels).')
        menu.toggle_row('Continue into the next season folder', '', self.seasons,
                        lambda _=False: (self.set_seasons(not self.seasons), self._stay(menu, 'Continue into')),
                        glyph='folder-arrow-right-outline').setToolTip('At the end of a season folder ("Season 1", "S01", "Staffel 1"…), the player goes '
                                     'on to the first episode of the following season. Specials are skipped.')
        # A long playlist opens at the file playing, or keeps the row just changed in view.
        focus, self._focus = self._focus, None
        body = menu.body
        QTimer.singleShot(0, menu, lambda: self._reveal(menu, body, focus, reveal))
        return True

    ITEM_HINT = 'Right-click, Delete or Alt+Up / Alt+Down: remove or move it'

    def _item_controls(self, menu, page, row, path, before, after):
        """A video row's own keys and right-click menu: Remove from playlist (Delete), Move up
        (Alt+Up) and Move down (Alt+Down), within its folder's videos (the playlist's pages
        show it folder by folder)."""
        name = media_name(path)

        def remove():
            following = after or before
            self._focus = media_name(following) if following else 'Add to'
            self.take_out(path, menu)
            menu.options(page if find_folder(playlist_tree(self.queue.items), page) else ROOT_PAGE)

        def move(other):
            if other is None:
                return
            self.move(path, other)
            self._focus = name
            menu.options(page)

        alt = Qt.KeyboardModifier.AltModifier.value
        row.row_keys = {(Qt.Key.Key_Delete.value, 0): remove,
                        (Qt.Key.Key_Up.value, alt): lambda: move(before),
                        (Qt.Key.Key_Down.value, alt): lambda: move(after)}

        def context(point):
            actions = QMenu(row)
            if self.found.get(key(path), True):
                actions.addAction('Play', lambda: (menu.hide(), self.play(path)))
            actions.addAction('Move up\tAlt+Up', lambda: move(before)).setEnabled(before is not None)
            actions.addAction('Move down\tAlt+Down', lambda: move(after)).setEnabled(after is not None)
            actions.addAction('Remove from playlist\tDel', remove)
            self.item_menu(actions, row.mapToGlobal(point))
        row.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        row.customContextMenuRequested.connect(context)

    @staticmethod
    def item_menu(actions, point):
        """Show a playlist row's right-click menu (tests replace it)."""
        actions.exec(point)

    def _stay(self, menu, focus):
        """Re-render the page after a change, keeping the changed row in view."""
        self._focus = focus
        menu.options(ROOT_PAGE)

    @staticmethod
    def _register(menu, node):
        """Folder pages get their back-row title and parent (Back, Escape, Left)."""
        for child in node.folders:
            menu.TITLES[child.key] = _short(child.name)
            menu.PARENTS[child.key] = child.parent
            QueueFeature._register(menu, child)

    @staticmethod
    def _reveal(menu, body, focus, row):
        try:
            if menu.body is not body or not menu.page.startswith(ROOT_PAGE):
                return   # re-rendered or left meanwhile
            if focus:
                row = menu.refocus(focus)
            if row is not None:
                row.setFocus()
                menu.scroll.reveal(row)
        except RuntimeError:   # deleted with the menu
            pass

    def context_actions(self, menu):
        menu.addAction('Add to playlist…', self.add_dialog)  # the window adds the key (local_keys.hint_menu)


FEATURES = (QueueFeature,)
