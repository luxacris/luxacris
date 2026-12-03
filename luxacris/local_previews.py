# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Seek-bar hover previews (design 9.2 WP-F).

Hovering the seek bar shows a popup (preview_popup) with the time and chapter
at once, and a thumbnail from the disk cache, or from the helper mpv
(previews.ThumbnailHelper) 120 ms after the pointer settles: the bucket under
it first, then two each side. "On hover + prepare" also fills the cache in the
background, one thumbnail at a time from the playing position on, for files on
this PC's fixed drives only (a network share or USB stick serves the player
first).

The helper must never slow the player: no requests while the player buffers
(paused-for-cache) or loads, nothing prepared until it has played a while, the
helper runs at below-normal priority and quits when idle, on file close, on a
switch to another file and when the setting is Off; preparation also holds
while the player seeks. Only a plain file that mpv itself plays gets
thumbnails (not an ISO or bd:// title). Settings: previews/mode = off | hover | prepare; Off
keeps the time and chapter popup.
"""
from collections import OrderedDict
import logging
import os
import time

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QPixmap

from . import previews
from .config import clock_text
from .local_disc import variant_of
from .local_features import LOCAL_DATA, Feature
from .preview_popup import PreviewPopup

log = logging.getLogger(__name__)

# Off in tests unless a test enables it (tests/conftest.py): no helper mpv.
ENABLED = True
CACHE = LOCAL_DATA / 'previews'
MODES = {'off': 'Off', 'hover': 'On hover', 'prepare': 'On hover + prepare'}
HOVER_DELAY_MS = 120
PREPARE_DELAY_MS = 15000    # after a file opens: the player's own start (and RCA) first
PREPARE_INTERVAL_MS = 250
IDLE_MS = 60000             # the helper quits after this long without work
SEEK_HOLD = 3.0             # seconds preparation waits after the player's seek
PIXMAPS = 48                # decoded thumbnails kept in memory


class PreviewsFeature(Feature):
    PAGES = {'previews': 'Seek-bar thumbnails'}
    PARENTS = {'previews': 'video'}

    def __init__(self, window):
        super().__init__(window)
        self.mode = 'hover'
        self.popup = self.helper = None
        self.media = None           # the open file's cache facts (_media())
        self.known = set()          # buckets in the cache
        self.missing = set()        # buckets the helper could not make (this file)
        self.pixmaps = OrderedDict()
        self.hover = None           # (fraction, seconds, bucket) under the pointer
        self.buffering = False
        self.dead = False           # the helper cannot run this session
        self.made = 0
        self.prepare_after = 0.0
        self.seek_hold = 0.0        # preparation waits until then (inf while seeking)
        self.unusable = False       # this file gets no thumbnails until it is reopened
        self._plain = (None, False)  # (path, _plain_file(path)) for the menu's value
        self._hooked = False
        self.hover_timer = QTimer(window)
        self.hover_timer.setSingleShot(True)
        self.hover_timer.timeout.connect(self._request_hover)
        self.prepare_timer = QTimer(window)
        self.prepare_timer.setInterval(PREPARE_INTERVAL_MS)
        self.prepare_timer.timeout.connect(self._prepare_tick)
        self.idle_timer = QTimer(window)
        self.idle_timer.setSingleShot(True)
        self.idle_timer.timeout.connect(self._idle)

    @property
    def thumbnails(self):
        return ENABLED and self.mode != 'off' and not self.dead

    # -- settings and UI
    def restore(self, settings):
        mode = settings.value('previews/mode', 'hover')
        self.mode = mode if mode in MODES else 'hover'
        if not self._hooked:
            self._hooked = True
            self.window.seek.hoverMoved.connect(self._hovered)
            self.window.seek.hoverLeft.connect(self._left)

    def set_mode(self, mode):
        if mode not in MODES:
            return
        self.mode = mode
        self.settings.setValue('previews/mode', mode)
        if not self.thumbnails:
            self._stop_helper()
            if self.popup is not None:
                self.popup.set_pixmap(None)
        if mode == 'prepare':
            self._start_preparing(0)
        else:
            self.prepare_timer.stop()

    # A row on the gear menu's Video page (design 11.1), not on the main page.
    def main_rows(self):
        return [('video', ('Seek-bar thumbnails', self.row_value(), 'image-multiple-outline', 'previews'))]

    def row_value(self):
        """The mode, or why it does nothing for the open file (live_value)."""
        return self.live_value() or MODES[self.mode]

    def live_value(self):
        """'' while thumbnails work (or nothing is open), else why they don't:
        'Unavailable' (no helper this session), 'Not for this file' (a disc or
        an image), 'Not prepared · USB/network' (Prepare makes them only on
        hover for a file on a network or USB drive)."""
        w = self.window
        if self.mode == 'off' or not w.loaded or not ENABLED:
            return ''
        if self.dead:
            return 'Unavailable'
        # Asked again on every menu refresh: the file check (a NAS can be slow) once per file.
        if self._plain[0] != w.local_path:
            self._plain = (w.local_path, self._plain_file(w.local_path))
        if self.unusable or not self._plain[1]:
            return 'Not for this file'
        media = self.media
        if self.mode == 'prepare' and media is not None and not media['fixed']:
            return 'Not prepared · USB/network'
        return ''

    def fill(self, menu, page):
        if page != 'previews':
            return False
        menu.note('Thumbnails above the seek bar. Prepare also makes them in the background for files '
                  "on this PC's own drives. Off still shows the time and chapter.")
        for mode, name in MODES.items():
            # The chosen mode says when it does nothing for the open file (design 10 R2).
            menu.row(name, self.live_value() if mode == self.mode else '', checked=self.mode == mode,
                     callback=lambda _=False, mode=mode, name=name: (self.set_mode(mode),
                                                                    menu.options('previews', name)))
        if self.dead:
            menu.note('Thumbnails are unavailable this session: their helper could not start.', 'muted')
        return True

    # -- hover
    def _hovered(self, fraction, _point=None):
        w = self.window
        if not w.loaded or w.loading or w.duration <= 0 or w.home_visible():
            self._left()
            return
        seconds = max(0.0, min(1.0, fraction)) * w.duration
        media = self._media() if self.thumbnails else None
        bucket = previews.bucket_of(seconds, w.duration) if media else None
        self.hover = (fraction, seconds, bucket)
        self._show()
        if media is not None and bucket not in self.known:
            self.hover_timer.start(HOVER_DELAY_MS)

    def _left(self):
        self.hover_timer.stop()
        self.hover = None
        if self.popup is not None:
            self.popup.hide()

    def _show(self):
        if self.hover is None:
            return
        w = self.window
        fraction, seconds, bucket = self.hover
        if self.popup is None:
            self.popup = PreviewPopup(w)
        # Placed from the player's own geometry only: wherever the player is.
        picture = QRect(w.video.mapToGlobal(QPoint(0, 0)), w.video.size())
        bar = w.seek
        x = bar.mapToGlobal(QPoint(round(6 + fraction * max(1, bar.width() - 12)), 0)).x()
        chapter = previews.chapter_at(w.chapter_items, min(seconds, w.duration - 0.001))
        self.popup.show_at(picture, bar.mapToGlobal(QPoint(0, 0)).y(), x, clock_text(seconds), chapter,
                           self._nearest(bucket))

    def _nearest(self, bucket):
        """The bucket's thumbnail, else a neighbour's while it is being made."""
        if bucket is None or not self.thumbnails:
            return None
        for candidate in previews.around(bucket, self.media['count']):
            pixmap = self._pixmap(candidate)
            if pixmap is not None:
                return pixmap
        return None

    def _pixmap(self, bucket):
        if bucket not in self.known or self.media is None:
            return None
        path = str(self.media['folder'] / f'{bucket}.jpg')
        pixmap = self.pixmaps.get(path)
        if pixmap is None:
            pixmap = QPixmap(path)
            if pixmap.isNull():
                self.known.discard(bucket)      # pruned meanwhile, or unreadable: make it again
                return None
            self.pixmaps[path] = pixmap
            while len(self.pixmaps) > PIXMAPS:
                self.pixmaps.popitem(last=False)
        else:
            self.pixmaps.move_to_end(path)
        return pixmap

    def _can_ask(self):
        w = self.window
        return self.thumbnails and not self.buffering and w.loaded and not w.loading and self._media() is not None

    def _request_hover(self):
        if self.hover is None or not self._can_ask():
            return
        bucket = self.hover[2]
        if bucket is None:
            return
        jobs = [self._job(b) for b in previews.around(bucket, self.media['count'])
                if b not in self.known and b not in self.missing]
        if jobs:
            self._helper().request(jobs)
            self.idle_timer.start(IDLE_MS)

    # -- the open file
    def _media(self):
        """Facts about the open file for the cache; None when it has none (nothing
        loaded, not a plain file mpv plays, given up) or not yet (no aspect).
        Rebuilt when what shapes the thumbnails changed: the aspect, the input
        filter (set once the Dolby Vision profile is known, or by the user), the
        edition playing (another timeline)."""
        w = self.window
        if self.media is not None:
            if self._shape() == (self.media['size'], self.media['vf'], self.media['duration'],
                                 self.media['edition']):
                return self.media
            self._reset_media()
        if self.unusable or not w.loaded or w.duration <= 0:
            return None
        params = w.video_params or {}
        if not params.get('dw') or not params.get('dh'):
            return None     # the aspect comes with the first video-params
        path = w.local_path
        if not self._plain_file(path):
            self.unusable = True
            return None
        size, vf, duration, edition = self._shape()
        shape = vf if edition is None else f'{vf}|edition={edition}'
        key = previews.cache_key(path, duration, f'{size[0]}x{size[1]}', shape)
        if key is None:
            return None
        folder = CACHE / key
        known = set()
        if folder.is_dir():         # created with the first thumbnail
            try:
                os.utime(folder)    # its least-recently-used time
                known = {int(name[:-4]) for name in os.listdir(folder)
                         if name.endswith('.jpg') and name[:-4].isdigit()}
            except OSError:
                pass
        self.media = {'path': path, 'key': key, 'folder': folder, 'duration': duration,
                      'count': previews.bucket_count(duration), 'size': size, 'vf': vf, 'edition': edition,
                      'options': {**({'vf': vf} if vf else {}), **({'edition': str(edition)} if edition is not None
                                                                   else {})},
                      'fixed': previews.is_fixed_drive(path)}
        self.known, self.missing = known, set()
        previews.prune_async(CACHE, keep={key})
        return self.media

    def _shape(self):
        """(thumbnail size, input filter, duration, edition or None) as the player has them now."""
        w = self.window
        params = w.video_params or {}
        aspect = params['dw'] / params['dh'] if params.get('dw') and params.get('dh') else None
        vf = getattr(getattr(w, 'display', None), 'filter', '') or ''
        return previews.thumbnail_size(aspect, w.video.devicePixelRatioF()), vf, w.duration, variant_of(w)

    def _plain_file(self, path):
        """mpv plays this very file (not an ISO or bd:// title opened for it)."""
        source = self.window.source
        try:
            return (bool(path) and os.path.isfile(path) and not path.lower().endswith('.iso')
                    and bool(source) and os.path.isfile(source) and os.path.samefile(source, path))
        except (OSError, TypeError, ValueError):
            return False

    def _job(self, bucket):
        m = self.media
        return previews.Job(m['path'], previews.bucket_time(bucket, m['duration']), m['folder'] / f'{bucket}.jpg',
                            bucket, m['options'])

    def _reset_media(self):
        self.media = None
        self.known, self.missing = set(), set()
        self.pixmaps.clear()
        self.prepare_timer.stop()
        self.hover_timer.stop()
        if self.helper is not None:
            self.helper.clear()
        if self.popup is not None:
            self.popup.set_pixmap(None)

    # -- the helper
    def _helper(self):
        if self.helper is None:
            self.helper = previews.ThumbnailHelper(self.window.video)
            self.helper.ready.connect(self._made)
            self.helper.missed.connect(self._missed)
            self.helper.failed.connect(self._failed)
            self.helper.gave_up.connect(self._gave_up)
        if self.media is not None:
            self.helper.resize(self.media['size'])
        return self.helper

    def _ours(self, job):
        return self.media is not None and job.target.parent == self.media['folder'] and job.bucket is not None

    def _made(self, job):
        self.made += 1
        if self.made % 50 == 0:
            previews.prune_async(CACHE, keep={self.media['key']} if self.media else ())
        if not self._ours(job):
            return
        self.known.add(job.bucket)
        if self.hover is not None and self.popup is not None and self.popup.isVisible():
            self._show()

    def _missed(self, job):
        if self._ours(job):
            self.missing.add(job.bucket)

    def _gave_up(self, path):
        """The helper could not use this file: no more helpers for it (each
        bucket would start one) until it is opened again."""
        if self.media is not None and os.path.normcase(path) == os.path.normcase(self.media['path']):
            self.unusable = True
            self._reset_media()
            log.warning("No seek-bar thumbnails for %s", path)

    def _failed(self, message):
        self.dead = True
        self.prepare_timer.stop()
        log.warning("Seek-bar thumbnails are off for this session: %s", message[:400])

    def _stop_helper(self):
        self.idle_timer.stop()
        self.prepare_timer.stop()
        if self.helper is not None:
            self.helper.stop()

    def _idle(self):
        if self.helper is None:
            return
        if self.helper.busy:
            self.idle_timer.start(IDLE_MS)      # still working: look again later
        else:
            self.helper.stop()

    # -- background preparation
    def _start_preparing(self, delay_ms=PREPARE_DELAY_MS):
        if self.mode == 'prepare' and self.thumbnails and self.window.loaded:
            self.prepare_after = time.monotonic() + delay_ms / 1000
            self.prepare_timer.start()

    def _prepare_tick(self):
        w = self.window
        if not (self.mode == 'prepare' and self.thumbnails and w.loaded):
            self.prepare_timer.stop()
            return
        now = time.monotonic()
        if (now < self.prepare_after or now < self.seek_hold or self.buffering or w.loading
                or self.hover is not None or w.isMinimized() or not w.video.isVisible()):
            return
        media = self._media()
        if media is None:
            if self.unusable:
                self.prepare_timer.stop()
            return              # no aspect yet
        if not media['fixed']:
            self.prepare_timer.stop()
            return
        helper = self._helper()
        if helper.busy:
            return
        bucket = self._next_unprepared()
        if bucket is None:
            self.prepare_timer.stop()       # all made (or given up)
            return
        helper.add(self._job(bucket))
        self.idle_timer.start(IDLE_MS)

    def _next_unprepared(self):
        """From the playing position on, wrapping: what is watched next first."""
        count = self.media['count']
        start = previews.bucket_of(self.window.position, self.media['duration']) or 0
        for offset in range(count):
            bucket = (start + offset) % count
            if bucket not in self.known and bucket not in self.missing:
                return bucket
        return None

    # -- player events
    def event(self, message):
        event = message.get('event')
        if event == 'start-file':
            self._reset_media()
            self.unusable = False
            self.seek_hold = 0.0
            # Another file: the helper must not keep the previous one open
            # (Explorer could not move or delete it).
            loaded = self.helper.loaded if self.helper is not None else None
            if loaded and os.path.normcase(loaded[0]) != os.path.normcase(self.window.local_path or ''):
                self.helper.stop()
        elif event == 'seek':
            self.seek_hold = float('inf')
        elif event == 'playback-restart' and self.seek_hold:
            self.seek_hold = time.monotonic() + SEEK_HOLD

    def property(self, name, data):
        if name == 'paused-for-cache':
            self.buffering = bool(data)
            if self.buffering and self.helper is not None:
                self.helper.clear()
        elif (name in ('video-params', 'duration') and self.hover is not None and self.media is None
              and self.thumbnails and not self.unusable):
            # The aspect (or duration) a hover waited for. Not on every update:
            # HDR video-params change per frame.
            self._hovered(self.hover[0])

    def file_loaded(self):
        if self.thumbnails:
            self._media()
            self._start_preparing()

    def history_cleared(self):
        """The thumbnails of every video go with the history (on a worker thread)."""
        self.pixmaps.clear()
        self.known = set()
        previews.clear_async(CACHE)

    def file_closed(self):
        self._reset_media()
        self.unusable = False
        self._stop_helper()
        self._left()

    def window_state(self, fullscreen, minimized):
        if minimized:
            self._left()

    def close(self):
        self._reset_media()
        self._stop_helper()
        self.idle_timer.stop()
        if self.popup is not None:
            self.popup.hide()
            self.popup.deleteLater()
            self.popup = None


FEATURES = (PreviewsFeature,)
