# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Local file viewing history and the browser player's YouTube resume positions."""
import json
import logging
import math
import os
import sqlite3
import threading
from contextlib import closing
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import app_ids, atomic_file


DEFAULT_PATH = app_ids.local_data() / 'Local' / 'library.json'
LIMIT = 500
VERSION = 1
# Read at call time so tests with short clips can patch them.
SAVE_INTERVAL_MS = 30000
RESUME_SECONDS = 30
END_SECONDS = 60
END_FRACTION = 0.95
SUBS_OFF = 0          # Entry.sid when the user turned subtitles off for the file
READ_ATTEMPTS = 3     # a locked store (AV scan, second window) is retried briefly
READ_RETRY_DELAY = 0.05
EXTRAS_LIMIT = 4096   # bytes of an entry's serialized extras (features' per-file state)
# Extras a finished (watched) file keeps: choices about the file, not about a viewing
# (a disc's kind, a file's edition; not a disc title or the places in other titles).
PERSISTENT_EXTRAS = frozenset({'audio_offset', 'view', 'kind', 'edition', 'picture'})
# Dropped last when the extras are too large: a video's own picture choices (local_film).
KEPT_LAST = ('picture',)
log = logging.getLogger('luxacris.library')


def _number(value, default=0.0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return float(value)


def is_finished(position, duration):
    """Watched: within END_SECONDS of the end (for a video longer than twice that), or past
    END_FRACTION of it."""
    position, duration = _number(position), _number(duration)
    near_end = duration > 2 * END_SECONDS and duration - position <= END_SECONDS
    return duration > 0 and (near_end or position >= END_FRACTION * duration)


def should_resume(position, duration):
    return _number(position) >= RESUME_SECONDS and not is_finished(position, duration)


def _track_id(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _extras_text(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(',', ':'))


def clean_extras(value):
    """A JSON-safe copy of a features' extras dict (string keys). Values that do not
    serialize are dropped, then the largest ones until it fits EXTRAS_LIMIT (KEPT_LAST only
    after every other unless it is too large on its own; each drop is logged): one feature's bad or oversized state must not
    lose the file's resume entry."""
    if not isinstance(value, dict):
        return {}
    clean = {}
    for key, item in value.items():
        if not isinstance(key, str):
            continue
        try:
            clean[key] = json.loads(_extras_text(item))  # also a deep copy; tuples become lists
        except (TypeError, ValueError, RecursionError):
            log.warning("extras %r dropped: not JSON", key)
            continue
    while clean and len(_extras_text(clean)) > EXTRAS_LIMIT:
        # KEPT_LAST goes after every other key, unless it can never fit on its own
        alone = [k for k in KEPT_LAST if k in clean and len(_extras_text({k: clean[k]})) > EXTRAS_LIMIT]
        dropped = alone[0] if alone else max(clean, key=lambda k: (k not in KEPT_LAST, len(_extras_text(clean[k]))))
        log.warning("extras %r dropped: the entry's extras are over %d bytes", dropped, EXTRAS_LIMIT)
        del clean[dropped]
    return clean


def _subtitle_id(value):
    """A track id, SUBS_OFF for 0/'no', else None."""
    if value == 'no' or (isinstance(value, int) and not isinstance(value, bool) and value == 0):
        return SUBS_OFF
    return _track_id(value)


@dataclass
class Entry:
    path: str
    size: int
    position: float = 0.0
    duration: float = 0.0
    watched: bool = False
    aid: int | None = None
    sid: int | None = None          # None: follow preferences; SUBS_OFF (0): off; else track id
    external_subs: list = field(default_factory=list)
    sid_external: str | None = None
    updated: float = 0.0
    extras: dict = field(default_factory=dict)  # features' per-file state (clean_extras)
    # Not stored. False when recent() did not check the file (network path, may be offline).
    verified: bool = field(default=True, compare=False)

    @property
    def remaining(self):
        return max(0.0, self.duration - self.position)

    @property
    def subtitles_off(self):
        return self.sid == SUBS_OFF

    def to_dict(self):
        data = asdict(self)
        data.pop('verified')
        return data

    @classmethod
    def from_dict(cls, data):
        """None unless ``data`` looks like a stored entry."""
        if not isinstance(data, dict) or not isinstance(data.get('path'), str) or not data['path']:
            return None
        size = data.get('size')
        subs = data.get('external_subs')
        external = data.get('sid_external')
        return cls(path=data['path'],
                   size=size if isinstance(size, int) and not isinstance(size, bool) else -1,
                   position=max(0.0, _number(data.get('position'))),
                   duration=max(0.0, _number(data.get('duration'))),
                   watched=data.get('watched') is True, aid=_track_id(data.get('aid')),
                   sid=_subtitle_id(data.get('sid')),
                   external_subs=[s for s in subs if isinstance(s, str) and s]
                   if isinstance(subs, list) else [],
                   sid_external=external if isinstance(external, str) and external else None,
                   updated=_number(data.get('updated')),
                   extras=clean_extras(data.get('extras')))


# A disc folder's streams (Blu-ray, DVD): its size tells a replaced disc from the same one.
# (top folder, its index file, the streams' folder inside it: a DVD's are in VIDEO_TS itself)
DISC_STREAMS = (('BDMV', 'index.bdmv', 'STREAM'), ('VIDEO_TS', 'VIDEO_TS.IFO', ''))


def is_disc_folder(path):
    return any(os.path.isfile(os.path.join(path, top, index)) for top, index, _ in DISC_STREAMS)


def _disc_size(path):
    """The total size of a disc folder's stream files; None when it is not a disc
    or cannot be read now (a passing network error must not look like another disc)."""
    for top, index, streams in DISC_STREAMS:
        if os.path.isfile(os.path.join(path, top, index)):
            try:
                with os.scandir(os.path.join(path, top, streams)) as entries:
                    return sum(entry.stat().st_size for entry in entries if entry.is_file())
            except OSError:
                return None
    return None


def _size(path):
    try:
        if os.path.isdir(path):
            return _disc_size(path)
        return os.path.getsize(path)
    except (OSError, ValueError):
        return None


DRIVE_REMOTE, DRIVE_CDROM = 4, 5


def drive_type(root):
    """GetDriveTypeW of a drive root ("E:\\"); 0 when unknown. It reads no media."""
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(root)
    except (OSError, AttributeError, ValueError):
        return 0


def is_network(path):
    """UNC paths and mapped network (or optical) drives: stat can block for many seconds.
    Optical includes mounted images (fast, but not told apart) and a disc drive, whose
    stat spins the disc up; an unmounted image's letter is gone (no root: checked)."""
    path = os.fspath(path)
    if path.startswith(('\\\\', '//')):
        return True
    drive = os.path.splitdrive(path)[0]
    if os.name != 'nt' or len(drive) != 2:
        return False
    return drive_type(drive + '\\') in (DRIVE_REMOTE, DRIVE_CDROM)


class _Unreadable(Exception):
    """The store exists but cannot be read right now: never overwrite it."""


# One reader or writer of a store at a time in this process: an open saves and reads on its own thread
# (local_open) while the GUI thread may save, and Windows refuses to replace a file another handle is
# reading. Held only around the store's own file, never while a video's file is looked at.
_store_lock = threading.RLock()


class Library:
    def __init__(self, path=DEFAULT_PATH, clock=time.time):
        self.path = Path(path)
        self.clock = clock

    @staticmethod
    def key(path):
        return os.path.normcase(os.path.abspath(os.fspath(path)))

    @classmethod
    def _key(cls, path):
        try:
            return cls.key(path)
        except (TypeError, ValueError):   # embedded NUL, not a path
            return None

    def _set_aside(self):
        try:
            os.replace(self.path, self.path.with_name(self.path.name + '.bad'))
        except OSError:
            pass

    # The file is re-read for every call: tiny, and a second window's writes survive, unless two
    # windows write at the same moment (no lock between processes: the last replace wins).
    def _load(self):
        """Stored entries by key; {} when there is no store (or it was corrupt and was set
        aside as library.json.bad). Raises _Unreadable when it exists but can't be read."""
        with _store_lock:
            for attempt in range(READ_ATTEMPTS):
                try:
                    raw_bytes = self.path.read_bytes()
                    break
                except FileNotFoundError:
                    return {}
                except OSError:
                    if attempt + 1 == READ_ATTEMPTS:
                        raise _Unreadable from None
                    time.sleep(READ_RETRY_DELAY)
        try:
            data = json.loads(raw_bytes.decode('utf-8'))
            raw = data['entries']
            if not isinstance(raw, dict):
                raise TypeError
        except (ValueError, TypeError, KeyError, RecursionError):  # incl. UnicodeDecodeError
            with _store_lock:
                self._set_aside()
            return {}
        entries = {}
        for value in raw.values():
            entry = Entry.from_dict(value)
            key = self._key(entry.path) if entry is not None else None
            if key is not None:
                entries[key] = entry
        return entries

    def _entries(self):
        try:
            return self._load()
        except _Unreadable:
            return {}

    def _save(self, entries):
        if len(entries) > LIMIT:
            newest = sorted(entries.items(), key=lambda item: item[1].updated, reverse=True)
            entries = dict(newest[:LIMIT])
        try:
            payload = {'version': VERSION, 'entries': {k: e.to_dict() for k, e in entries.items()}}
            text = json.dumps(payload, ensure_ascii=True, separators=(',', ':'))
            with _store_lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                atomic_file.write_text(self.path, text, fsync=True)
        except (OSError, ValueError):
            pass  # History is a convenience; playback must never fail on it.

    def entry(self, path):
        """The stored entry, or None if unknown, missing, or replaced (size changed)."""
        key = self._key(path)
        entry = self._entries().get(key) if key is not None else None
        if entry is None:
            return None
        size = _size(path)
        return entry if size is not None and size == entry.size else None

    def record(self, path, position, duration, aid=None, sid=None, external_subs=(),
               sid_external=None, extras=None):
        """Store the file's state and return it. ``sid``: a track id, or 0/'no' for
        "subtitles off". ``extras``: the features' per-file state (None keeps the
        stored one); a finished file keeps only PERSISTENT_EXTRAS. Nothing is
        written when the store can't be read right now."""
        key = self._key(path)
        measured = _size(path)     # the video's own file: looked at before the store is held
        with _store_lock:          # read, change and write as one (another thread may save meanwhile)
            try:
                entries = self._load()
            except _Unreadable:
                entries = None
            previous = entries.get(key) if entries else None
            size = measured
            if size is None:   # unreadable right now: the stored size, so the entry still matches later
                size = previous.size if previous is not None else -1
            stored_path = os.path.abspath(os.fspath(path)) if key is not None else os.fspath(path)
            position, duration = max(0.0, _number(position)), max(0.0, _number(duration))
            if extras is None:
                same = previous is not None and previous.size == size  # not a replaced file's
                extras = previous.extras if same else {}
            extras = clean_extras(extras)
            if is_finished(position, duration):
                entry = Entry(path=stored_path, size=size, position=0.0, duration=duration,
                              watched=True, updated=self.clock(),
                              extras={k: v for k, v in extras.items() if k in PERSISTENT_EXTRAS})
            else:
                # Opening a watched file for a moment keeps it watched.
                watched = bool(previous and previous.watched and previous.size == size
                               and not should_resume(position, duration))
                entry = Entry(path=stored_path, size=size, position=position, duration=duration,
                              watched=watched, aid=_track_id(aid), sid=_subtitle_id(sid),
                              external_subs=list(dict.fromkeys(
                                  str(s) for s in (external_subs or ()) if s)),
                              sid_external=str(sid_external) if sid_external else None,
                              updated=self.clock(), extras=extras)
            if entries is not None and key is not None:
                entries.pop(key, None)
                entries[key] = entry
                self._save(entries)
        return entry

    def recent(self, limit=12):
        """Most recently updated first; files (and disc folders) that no longer exist are skipped.

        Network paths are not checked (a dead share can block for many seconds): they
        are returned with ``verified=False``.
        """
        ordered = sorted(self._entries().values(), key=lambda e: e.updated, reverse=True)
        result = []
        for entry in ordered:
            if len(result) >= limit:
                break
            if is_network(entry.path):
                entry.verified = False
                result.append(entry)
            elif os.path.isfile(entry.path) or (os.path.isdir(entry.path) and is_disc_folder(entry.path)):
                result.append(entry)
        return result

    def forget(self, path):
        key = self._key(path)
        with _store_lock:
            try:
                entries = self._load()
            except _Unreadable:
                return
            if key is not None and entries.pop(key, None) is not None:
                self._save(entries)

    def take(self, paths):
        """Forget ``paths`` in one write and return what was stored for them ({key: Entry}), for
        put_back (the home page's Undo remove). {} when none was stored or the store can't be read."""
        taken = {}
        with _store_lock:
            try:
                entries = self._load()
            except _Unreadable:
                return taken
            for path in paths:
                key = self._key(path)
                if key is not None and key in entries:
                    taken[key] = entries.pop(key)
            if taken:
                self._save(entries)
        return taken

    def put_back(self, taken):
        """Store again what take() returned, as it was; a file recorded since keeps its newer entry."""
        if not taken:
            return
        with _store_lock:
            try:
                entries = self._load()
            except _Unreadable:
                return
            for key, entry in taken.items():
                entries.setdefault(key, entry)
            self._save(entries)

    def knows(self, path):
        """Whether `path` has a stored entry, also when the file is gone or replaced (entry() is None then)."""
        key = self._key(path)
        return key is not None and key in self._entries()

    def youtube_reader(self):
        """A viewing's read-only connection; opening an unknown video creates nothing."""
        path = self.path.with_suffix('.youtube.sqlite')
        if not path.exists():
            return None
        return sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)

    @staticmethod
    def youtube_snapshot(db, video):
        """The last clear and this video's row, read together when its position is observed."""
        if db is None:
            return (0, None)
        return db.execute('SELECT user_version, (SELECT seconds FROM positions WHERE id=?) '
                          'FROM pragma_user_version', (video,)).fetchone()

    def _youtube(self, statement, params=(), *, create=False, observed=None, clear=False):
        """One transaction on just the requested video. Local file records can be written
        by another player at the same time. Reading an unknown video creates no file."""
        path = self.path.with_suffix('.youtube.sqlite')
        try:
            if create:
                path.parent.mkdir(parents=True, exist_ok=True)
            elif not path.exists():
                return None
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('BEGIN IMMEDIATE' if create or observed is not None else 'BEGIN')
                if create:
                    db.execute('CREATE TABLE IF NOT EXISTS positions '
                               '(id TEXT PRIMARY KEY, seconds REAL NOT NULL) WITHOUT ROWID')
                db.execute('PRAGMA secure_delete=ON')
                if clear:
                    generation, = db.execute('PRAGMA user_version').fetchone()
                    db.execute(f'PRAGMA user_version={(generation + 1) & 0x7fffffff}')
                elif observed is not None and observed != self.youtube_snapshot(db, params[0]):
                    return None   # Clear or another window committed since this sample
                return db.execute(statement, params).fetchone()
        except (OSError, sqlite3.Error):
            return None

    def youtube_position(self, video):
        row = self._youtube('SELECT seconds FROM positions WHERE id=?', (video,))
        return _number(row[0]) if row else 0.0

    def record_youtube(self, video, position, duration, observed=None):
        if should_resume(position, duration):
            self._youtube('INSERT OR REPLACE INTO positions VALUES (?, ?)', (video, position), create=True,
                          observed=observed)
        else:
            self._youtube('DELETE FROM positions WHERE id=?', (video,), observed=observed)

    def has_entries(self):
        """Anything stored, also files that no longer exist (recent() skips those)."""
        try:
            return bool(self._entries() or self._youtube('SELECT 1 FROM positions LIMIT 1'))
        except Exception:   # an unreadable store: nothing to offer
            return False

    def clear(self):
        """Clear viewing history: every entry, and an older history set aside as unreadable."""
        self._youtube('DELETE FROM positions', create=True, clear=True)
        self._save({})
        try:
            self.path.with_name(self.path.name + '.bad').unlink(missing_ok=True)
        except OSError:
            pass
