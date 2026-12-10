# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Opening a local path off the GUI thread (design 11.34): what is there (a video, a disc, a folder, a
playlist, nothing), its resume entry, a Blu-ray's titles and name, the subtitles it had, and its
header's colour (the wait for it, PROBE_BUDGET, is spent here too). Every look at the disk is made on
a worker thread, so a sleeping drive or a network share that does not answer never holds the window.
The file playing is saved to the library on the window's one saving thread (`Saver`, in order); an open
of that same file (another title or edition) waits for the save, so it reads what was just saved. The window takes the answer of its newest open only (player_source.Opener):
a newer one, a stream, closing the file or the window drops an older one."""
import collections
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
import logging
import os
from pathlib import Path
import threading

from . import local_disc, local_queue, media_colour
from .field_check import file_video
from .local_media import media_target

log = logging.getLogger(__name__)

# What a path turned out to be (Found.kind)
PLAYLIST, FOLDER, EMPTY, MISSING, UNREADABLE, MEDIA = 'playlist', 'folder', 'empty', 'missing', 'unreadable', 'media'


@dataclass(eq=False)
class Open:
    """An open asked of the window, the viewer's or a client's (LocalPlayerWindow._count_open), as far as the window
    knows how it ended: a tour reads it (local_tour)."""
    outcome: str = ''                 # 'failed' (its own failure) or 'closed' (Close file); '' meanwhile
    reason: str = ''                  # the player's text for its failure


@dataclass
class Request:
    """One open: the path asked for and what open_path was given with it, the window's features that
    take a folder or playlist (`queue`) and resume a disc per title (`discs`), and the save of the file
    playing (`saved`: (its path, the Saver's Future) or None), waited for when it is this same file."""
    path: Path
    start: float | None = None
    title: int | None = None
    subtitles: list | None = None     # opened with it: added once it has loaded
    queue: bool = False
    discs: bool = False
    saved: tuple | None = None
    budget: float = 0.0               # s waited for the header's colour (the GUI's PROBE_BUDGET)
    several: list | None = None       # open_paths' videos as asked, this one first: which exist is found too
    changes: int = 0                  # the playlist's set_queue count when it was asked (QueueFeature.verified)
    open: Open | None = None          # the window's open this look goes on


@dataclass
class Found:
    request: Request
    kind: str
    path: Path                        # what plays: the target's path (a folder's first video without a playlist)
    target: object = None             # local_media.MediaTarget
    entry: object = None              # local_library.Entry to resume, as stored
    titles: list | None = None        # a Blu-ray folder's titles, read in full (local_disc.titles_for)
    name: str = ''                    # the window title's name (a disc's own name)
    subtitles: list = field(default_factory=list)   # the entry's external subtitles that are still there
    selected: str | None = None       # the entry's chosen external subtitle, if it is still there
    probe: object = None              # media_colour.probe_async's Future (None: no header to read)
    error: str = ''                   # UNREADABLE: why
    existing: list | None = None      # of request.several, those that exist (local_queue.existing)
    video: object = None              # what plays as the view's session knows it, read here (field_check.Video)


def _same(a, b):
    try:
        return os.path.normcase(os.path.abspath(os.fspath(a))) == os.path.normcase(os.path.abspath(os.fspath(b)))
    except (TypeError, ValueError):
        return False


class Saver:
    """A window's saves of the file playing (library.record), one at a time and in order on a thread of
    their own, so a save never holds the GUI thread (it looks at the video's file, maybe on a share)
    and an older one never lands after a newer one. A save of a file whose earlier saves are still
    waiting (a share that does not answer) replaces them: each is the whole state, so closing waits for
    one, not a backlog. `inline`: at once, as routine tests run."""

    def __init__(self, inline=False):
        self.inline = inline
        self._jobs = collections.deque()    # [job, path or None, [futures]]: waiting, oldest first
        self._ready = threading.Condition()
        self._thread = None

    def save(self, library, args, kwargs):
        """library.record(*args, **kwargs) after the saves before it: a Future of its Entry (None if it failed)."""
        return self._put(lambda: self._record(library, args, kwargs), args[0])

    def run(self, job):
        """`job()` after the saves before it (one that reads or changes what they save): a Future of its result."""
        return self._put(job, None)

    def _put(self, job, path):
        future = Future()
        if self.inline:
            future.set_result(job())
            return future
        with self._ready:
            futures = [future]
            while self._jobs and path is not None and self._jobs[-1][1] is not None and _same(self._jobs[-1][1], path):
                futures += self._jobs.pop()[2]      # this file's older saves, still waiting: this one replaces them
            self._jobs.append([job, path, futures])
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name='luxacris-library-save', daemon=True)
                self._thread.start()
            self._ready.notify()
        return future

    def _run(self):
        while True:
            with self._ready:
                while not self._jobs:
                    self._ready.wait()
                job, _, futures = self._jobs.popleft()
            try:
                result = job()
            except Exception:
                log.exception('a library job failed')
                result = None
            for future in futures:
                future.set_result(result)

    @staticmethod
    def _record(library, args, kwargs):
        try:
            return library.record(*args, **kwargs)
        except Exception:               # history is a convenience: playback goes on
            log.exception('saving the file playing failed')
            return None


def _reason(error):
    return error.strerror or str(error) if isinstance(error, OSError) else str(error)


def find(request, library):
    """The worker's part of an open (Found). Never raises: what fails is UNREADABLE with its reason."""
    path = request.path
    if request.saved is not None and _same(request.saved[0], path):
        try:
            request.saved[1].result()   # this file's own place, just saved: its resume entry has it
        except Exception:               # history is a convenience: the open goes on
            pass
    try:
        found = _find(request, library, path)
    except Exception as error:          # never leave the window waiting
        log.exception('opening %s failed', path)
        found = Found(request, UNREADABLE, path, error=_reason(error))
    if request.several is not None:
        try:
            found.existing = local_queue.existing(request.several)
        except Exception:
            log.exception('looking at the videos opened with %s failed', path)
            found.existing = []
    return found


def _find(request, library, path):
    try:
        os.stat(path)
    except FileNotFoundError:
        return Found(request, MISSING, path)
    except (OSError, ValueError) as error:  # an unreachable share, no access, a name Windows refuses
        return Found(request, UNREADABLE, path, error=_reason(error))
    if request.queue and local_queue.is_file_playlist(path):     # an HLS one is one video
        return Found(request, PLAYLIST, path)
    target = media_target(path)
    if target is None and path.is_dir():
        if request.queue:
            return Found(request, FOLDER, path)
        items = local_queue.scan_folder(path).items    # a window built without the playlist feature
        if not items:
            return Found(request, EMPTY, path)
        path = Path(items[0])
        target = media_target(path)
    if target is None:
        return Found(request, MISSING, path)
    path = Path(target.path)
    entry = library.entry(path) if library is not None else None
    titles = local_disc.titles_for(target, whole=True) if target.kind == 'bluray' else None
    name = local_disc.disc_name(path, target.kind) if target.disc else path.name
    subtitles, selected = [], None
    if entry is not None:
        subtitles = [s for s in entry.external_subs if os.path.isfile(s)]
        if entry.sid_external and os.path.isfile(entry.sid_external):
            selected = entry.sid_external
    found = Found(request, MEDIA, path, target, entry, titles, name, subtitles, selected)
    found.video = file_video(path, disc=target.disc)     # its key and Auto crop's reason, read off the GUI thread
    found.probe = _probe(found)
    if found.probe is not None:
        try:
            found.probe.result(timeout=request.budget)
        except Exception:               # not in time: the window looks again later (_colour_late)
            pass
    return found


def _probe(found):
    """The header read for the colour (SourceMixin._probe_colour's choice): a file's own, a Blu-ray
    title's main clip (the title the disc feature will choose), none for a DVD."""
    target = found.target
    try:
        if target.kind == 'bluray':
            stored = local_disc.stored_title(found.entry) if found.request.discs else None
            title = local_disc.choose_title(found.titles or [], found.request.title, stored)
            chosen = replace(target, title=title)
            probe = media_colour.probe_async(lambda: local_disc.first_clip(chosen))
            probe.disc = True
            return probe
        if target.disc:
            return None
        return media_colour.probe_async(str(found.path))
    except Exception:                   # a thread that cannot start: no prediction
        return None
