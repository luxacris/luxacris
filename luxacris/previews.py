# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Seek-bar thumbnails: bucket math, the disk cache and the helper mpv that
makes them (design 9.2 WP-F).

A thumbnail stands for a bucket of max(10 s, duration/200). The helper is a
second, paused mpv started on demand, modelled on shader_warmup: it renders
into a small native child beneath the player's own picture (nothing appears on
screen or takes focus), runs at below-normal priority, seeks to the keyframe
nearest a bucket and saves a window screenshot as a JPEG. It outputs SDR
(sRGB/BT.709) whatever the display does, so libplacebo tone-maps HDR and Dolby
Vision into the thumbnail; the explicit target also makes the child's monitor
irrelevant (a hidden host gets none). Checked with the bundled mpv: a window
screenshot of an occluded off-screen child is complete, a seek plus a shot
takes about 30 ms for UHD HEVC, and hardware decoding runs beside the
player's own without dropped frames. The helper renders with the player's GPU
API (config.renderer_arguments: Vulkan by default).

Thumbnails live in CACHE/<key>/<bucket>.jpg; the key covers the file (path,
size, time), the bucket length, the thumbnail width and the input filter. The
cache is capped at CACHE_LIMIT, least recently used folders first, pruned on a
worker thread.
"""
import ctypes
import hashlib
import os
from pathlib import Path
import shutil
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QWidget

from . import backend as mpv_backend

MIN_BUCKET = 10.0           # seconds
BUCKETS = 200               # at most this many thumbnails per file
NEIGHBOURS = 2              # a hover also asks for this many buckets each side
CACHE_LIMIT = 300 * 1024 * 1024
THUMB_WIDTH = 192           # logical px: the popup's width; rendered at the screen's pixel ratio
MAX_PIXELS = 480            # rendered width cap (192 px at 250 %)
BELOW_NORMAL_PRIORITY_CLASS = 0x4000
DRIVE_FIXED = 3
LOAD_TIMEOUT_MS = 15000
JOB_TIMEOUT_MS = 5000
MAX_MISSES = 3              # consecutive failed shots before a file is given up
# The helper never plays: paused, no audio or subtitles, keyframe seeks, no
# read-ahead, no OSD in the window screenshot, and an SDR target of its own.
HELPER_ARGUMENTS = (
    '--pause=yes', '--audio=no', '--sid=no', '--sub-auto=no', '--audio-file-auto=no', '--hr-seek=no',
    '--osd-level=0', '--osd-bar=no', '--cache=no', '--demuxer-readahead-secs=0', '--demuxer-max-bytes=16MiB',
    '--demuxer-max-back-bytes=0', '--vd-lavc-threads=4',
    '--target-trc=srgb', '--target-prim=bt.709', '--target-colorspace-hint=no',
    # Least GPU work per shot: no peak measurement, a cheap downscale, no
    # decoder surfaces beyond what one frame needs.
    '--hdr-compute-peak=no', '--dscale=bilinear', '--correct-downscaling=no', '--hwdec-extra-frames=0',
    '--screenshot-format=jpg', '--screenshot-jpeg-quality=80', '--screenshot-high-bit-depth=no')


# ---------------------------------------------------------------- pure helpers
def bucket_seconds(duration):
    return max(MIN_BUCKET, float(duration or 0) / BUCKETS)


def bucket_count(duration):
    duration = float(duration or 0)
    return max(1, int(-(-duration // bucket_seconds(duration)))) if duration > 0 else 0


def bucket_of(seconds, duration):
    count = bucket_count(duration)
    if not count:
        return None
    return max(0, min(count - 1, int(max(0.0, float(seconds)) // bucket_seconds(duration))))


def bucket_time(bucket, duration):
    """The moment a bucket's thumbnail shows: its middle, inside the file."""
    size = bucket_seconds(duration)
    return max(0.0, min(float(duration) - 0.5, (bucket + 0.5) * size))


def around(bucket, count, radius=NEIGHBOURS):
    """bucket, then its neighbours nearest first, alternating forward/back."""
    order = [bucket]
    for step in range(1, radius + 1):
        order += [bucket + step, bucket - step]
    return [b for b in order if 0 <= b < count]


def chapter_at(chapters, seconds):
    """The title of the chapter playing at ``seconds`` (local_media.chapter_marks shape)."""
    title = ''
    for chapter in chapters or ():
        if chapter.get('start', 0) <= seconds:
            title = chapter.get('title') or ''
        else:
            break
    return title


def cache_key(path, duration, size, filter_text=''):
    """None when the file cannot be read (gone, or not a regular file).
    ``size``: the rendered thumbnail size (e.g. '480x200')."""
    try:
        stat = os.stat(path)
    except (OSError, ValueError, TypeError):
        return None
    name = os.path.normcase(os.path.abspath(path))
    text = f'{name}|{stat.st_size}|{stat.st_mtime_ns}|{bucket_seconds(duration):.3f}|{size}|{filter_text}'
    return hashlib.sha1(text.encode('utf-8', 'surrogatepass')).hexdigest()[:20]


# STORAGE_BUS_TYPE values of disks Windows may report as fixed although they
# are external: 1394, USB, SD, MMC.
EXTERNAL_BUSES = frozenset((0x4, 0x7, 0xC, 0xD))
IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400


def drive_type(root):
    return ctypes.windll.kernel32.GetDriveTypeW(root) if os.name == 'nt' else 0


def bus_type(root):
    """The volume's STORAGE_BUS_TYPE (IOCTL_STORAGE_QUERY_PROPERTY, device
    descriptor), or None when unknown. The volume is opened without access
    rights, which needs no elevation."""
    if os.name != 'nt':
        return None
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    kernel.DeviceIoControl.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                       ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                       ctypes.c_void_p)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    # Share read/write, OPEN_EXISTING.
    handle = kernel.CreateFileW(r'\\.' + '\\' + root.rstrip('\\/'), 0, 3, None, 3, 0, None)
    if not handle or handle == ctypes.c_void_p(-1).value:
        return None
    try:
        query = (ctypes.c_uint32 * 3)(0, 0, 0)      # StorageDeviceProperty, PropertyStandardQuery
        out = ctypes.create_string_buffer(1024)
        returned = wintypes.DWORD()
        if not kernel.DeviceIoControl(handle, IOCTL_STORAGE_QUERY_PROPERTY, query, ctypes.sizeof(query),
                                      out, len(out), ctypes.byref(returned), None) or returned.value < 32:
            return None
        return int.from_bytes(out.raw[28:32], 'little')    # STORAGE_DEVICE_DESCRIPTOR.BusType
    finally:
        kernel.CloseHandle(handle)


def is_fixed_drive(path, kind=None, bus=None):
    """A local fixed drive (not a network share, optical or removable drive,
    nor a USB/1394/SD disk that Windows reports as fixed): background
    preparation reads there only."""
    try:
        full = os.path.abspath(path)
    except (TypeError, ValueError):
        return False
    drive = os.path.splitdrive(full)[0]
    if not drive or drive.startswith(('\\\\', '//')):
        return False        # UNC path: a share
    try:
        if (kind or drive_type)(drive + '\\') != DRIVE_FIXED:
            return False
        return (bus or bus_type)(drive + '\\') not in EXTERNAL_BUSES
    except (AttributeError, OSError, ValueError):
        return False


def prune(root, limit=CACHE_LIMIT, keep=()):
    """Delete least recently used thumbnail folders until the cache fits; a
    folder's time is its last use (touched on open, bumped by new files).
    Leftover temporary files go too. Returns the bytes kept."""
    root = Path(root)
    folders = []
    try:
        entries = list(os.scandir(root))
    except OSError:
        return 0
    for entry in entries:
        if not entry.is_dir(follow_symlinks=False):
            continue
        size = 0
        try:
            for item in os.scandir(entry.path):
                if item.name.endswith('.tmp.jpg') and time.time() - item.stat().st_mtime > 600:
                    try:
                        os.unlink(item.path)
                    except OSError:
                        pass
                    continue
                size += item.stat().st_size
            folders.append((entry.stat().st_mtime, entry.name, entry.path, size))
        except OSError:
            continue
    total = sum(f[3] for f in folders)
    for _, name, path, size in sorted(folders):
        if total <= limit:
            break
        if name in keep:
            continue
        shutil.rmtree(path, ignore_errors=True)
        total -= size
    return total


_prune_lock = threading.Lock()


def clear_async(root):
    """Every thumbnail folder under ``root`` deleted on a worker thread (Clear viewing
    history), after a prune that runs."""
    def run():
        with _prune_lock:
            prune(root, limit=-1)
    thread = threading.Thread(target=run, name='luxacris-preview-clear', daemon=True)
    thread.start()
    return thread


def prune_async(root, limit=CACHE_LIMIT, keep=()):
    """prune() on a worker thread; skipped while another prune runs."""
    if not _prune_lock.acquire(blocking=False):
        return None

    def run():
        try:
            prune(root, limit, keep)
        finally:
            _prune_lock.release()
    thread = threading.Thread(target=run, name='luxacris-preview-prune', daemon=True)
    thread.start()
    return thread


def thumbnail_size(aspect, ratio):
    """Rendered pixels (w, h) for a video of display ``aspect`` on a screen of
    pixel ``ratio``: the popup's width at that ratio, even sizes."""
    width = max(THUMB_WIDTH, min(MAX_PIXELS, round(THUMB_WIDTH * (ratio or 1.0))))
    width -= width % 2
    aspect = min(3.0, max(1.0, aspect or 16 / 9))
    height = max(2, round(width / aspect))
    return width, height - height % 2


class Job:
    """One thumbnail: ``path`` (the video), loadfile ``options``, the moment
    ``seconds``, the ``target`` JPEG and its ``bucket``."""
    __slots__ = ('path', 'options', 'seconds', 'target', 'bucket')

    def __init__(self, path, seconds, target, bucket=None, options=None):
        self.path, self.seconds, self.target, self.bucket = str(path), float(seconds), Path(target), bucket
        self.options = dict(options or {})

    def __eq__(self, other):
        return isinstance(other, Job) and self.target == other.target

    def __hash__(self):
        return hash(self.target)

    def __repr__(self):
        return f'Job({self.bucket}, {self.seconds:.1f}s)'


# ---------------------------------------------------------------- the helper mpv
class ThumbnailHelper(QObject):
    """A paused mpv that turns Jobs into JPEGs, one at a time.

    ``request(jobs)`` replaces what is waiting (the job in flight finishes);
    ``ready(job)`` follows each saved thumbnail and ``missed(job)`` each one it
    could not make; ``gave_up(path)`` when it stops trying a file (unreadable,
    or its shots keep failing). ``failed(message)`` means mpv could not run at all: the
    caller stops asking this session. ``size`` is the rendered (w, h) in pixels.
    """
    ready = Signal(object)
    missed = Signal(object)
    gave_up = Signal(str)
    failed = Signal(str)

    def __init__(self, host=None, arguments=tuple):
        super().__init__(host)
        self.host = host
        self.arguments = arguments
        self.queue = []
        self.current = None
        self.backend = self.widget = None
        self.loaded = None          # (path, options) the helper has open
        self.state = 'idle'         # idle, starting, loading, seeking, shooting
        self.size = (THUMB_WIDTH * 2, round(THUMB_WIDTH * 2 * 9 / 16))
        self.misses = 0
        self.dead = False
        self._got_file = False
        self._shot = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._timeout)

    @property
    def busy(self):
        return self.current is not None or bool(self.queue)

    @property
    def running(self):
        return self.backend is not None

    def request(self, jobs):
        if self.dead:
            return
        self.queue = [j for j in dict.fromkeys(jobs) if j != self.current]
        self._next()

    def add(self, job):
        """Append a background job behind whatever waits."""
        if not self.dead and job != self.current and job not in self.queue:
            self.queue.append(job)
            self._next()

    def clear(self):
        """Drop the waiting jobs (the one in flight finishes)."""
        self.queue.clear()

    def resize(self, size):
        """The rendered size for later jobs (mpv follows its window)."""
        if tuple(size) != tuple(self.size):
            self.size = tuple(size)
            if self.widget is not None:
                self._fit()

    def stop(self):
        self.queue.clear()
        self.current = None
        self.timer.stop()
        self._shutdown()

    # -- process
    def _launch(self):
        if self.host is not None:
            # Beneath the player's picture in its own surface: never on screen.
            self.widget = QWidget(self.host)
            self.widget.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
            self.widget.lower()
            self._fit()
            self.widget.show()
        else:
            self.widget = QWidget()     # never shown: the explicit SDR target needs no monitor
            self.widget.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
            self.widget.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                                       | Qt.WindowType.WindowDoesNotAcceptFocus)
            self._fit()
        self.state, self.loaded = 'starting', None
        self.backend = mpv_backend.MpvBackend(self)
        self.backend.ready.connect(self._connected)
        self.backend.event.connect(self._event)
        self.backend.error.connect(self._error)
        self.backend.process.started.connect(self._lower_priority)
        self.backend.start(int(self.widget.winId()), web=False, extra=(*HELPER_ARGUMENTS, *self.arguments()))
        self.timer.start(LOAD_TIMEOUT_MS)

    def _fit(self):
        """Window size in pixels: the screenshot is the window."""
        ratio = self.widget.devicePixelRatioF() or 1.0
        self.widget.resize(max(1, round(self.size[0] / ratio)), max(1, round(self.size[1] / ratio)))

    def _lower_priority(self):
        """Decoding a thumbnail must never take time from the player."""
        if os.name != 'nt' or self.backend is None:
            return
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x0200, False, int(self.backend.process.processId()))  # PROCESS_SET_INFORMATION
        if handle:
            kernel.SetPriorityClass(handle, BELOW_NORMAL_PRIORITY_CLASS)
            kernel.CloseHandle(handle)

    def _shutdown(self):
        self.state, self.loaded, self._shot = 'idle', None, None
        if self.backend is not None:
            backend, self.backend = self.backend, None
            backend.close()
            backend.deleteLater()
        if self.widget is not None:
            self.widget.hide()
            self.widget.deleteLater()
            self.widget = None

    # -- jobs
    def _next(self):
        if self.dead or self.current is not None:
            return
        if not self.queue:
            return
        self.current = self.queue.pop(0)
        if self.backend is None:
            self._launch()
        elif self.state == 'ready':
            self._start_job()
        # starting/loading: _connected / the load continue with self.current

    def _connected(self):
        if self.backend is None:
            return
        self.state = 'ready'
        if self.current is not None:
            self._start_job()
        else:
            self.timer.stop()

    def _start_job(self):
        job = self.current
        want = (job.path, tuple(sorted(job.options.items())))
        if self.loaded != want:
            # Paused at the job's moment: the first frame is the first thumbnail.
            self.loaded, self._got_file, self.state = want, False, 'loading'
            self.backend.command('loadfile', job.path, 'replace', -1, {**job.options, 'start': f'{job.seconds:.3f}'})
            self.timer.start(LOAD_TIMEOUT_MS)
            return
        self.state = 'seeking'
        self.backend.command('seek', round(job.seconds, 3), 'absolute+keyframes')
        self.timer.start(JOB_TIMEOUT_MS)

    def _shoot(self):
        job = self.current
        self.state = 'shooting'
        temporary = job.target.with_name(job.target.stem + '.tmp.jpg')
        try:
            job.target.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            self._done(False)
            return
        self._shot = (self.backend.command_async('screenshot-to-file', str(temporary), 'window'), temporary)
        self.timer.start(JOB_TIMEOUT_MS)

    def _event(self, message):
        if self.backend is None:
            return
        event = message.get('event')
        if self._shot is not None and message.get('request_id') == self._shot[0]:
            request, temporary = self._shot
            self._shot = None
            ok = message.get('error') == 'success'
            if ok:
                try:
                    os.replace(temporary, self.current.target)
                except OSError:
                    ok = False
            self._done(ok)
        elif event == 'file-loaded' and self.state == 'loading':
            self._got_file = True
        elif event == 'end-file' and message.get('reason') == 'error' and self.state == 'loading':
            # This file cannot be read here: drop its jobs; the helper itself is fine.
            self.loaded = None
            self._done(False, give_up=True, restart=False)
        elif event == 'playback-restart':
            # After a load, only once the file is in (an older file's restart
            # can still arrive); after a seek, the frame at the keyframe.
            if (self.state == 'loading' and self._got_file) or self.state == 'seeking':
                self._shoot()

    def _done(self, ok, give_up=False, restart=True):
        self.timer.stop()
        job, self.current = self.current, None
        if self.backend is not None and self.state != 'starting':
            self.state = 'ready'
        if job is not None:
            if ok:
                self.misses = 0
                self.ready.emit(job)
            else:
                self.misses += 1
                self.missed.emit(job)
                if give_up or self.misses >= MAX_MISSES:
                    # Something about this file (or this mpv) does not work: its
                    # jobs go, a stuck mpv is replaced, and the caller is told so
                    # it stops asking for this file.
                    self.queue = [j for j in self.queue if j.path != job.path]
                    self.misses = 0
                    if restart:
                        self._shutdown()
                    self.gave_up.emit(job.path)
        QTimer.singleShot(0, self._next)

    def _timeout(self):
        if self.state in ('starting', 'loading') and self.current is None:
            return
        if self.state in ('starting', 'loading'):
            self._done(False, give_up=True)
        elif self.current is not None:
            # The abandoned seek may still end in a playback-restart: the next job loads the
            # file again, so only a restart after its own file-loaded takes its picture.
            self._shot, self.loaded = None, None
            self._done(False)

    def _error(self, message):
        """mpv could not start or exited: no thumbnails this session."""
        self.dead = True
        job, self.current = self.current, None
        self.queue.clear()
        self.timer.stop()
        self._shutdown()
        if job is not None:
            self.missed.emit(job)
        self.failed.emit(message)
