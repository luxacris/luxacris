# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The check on this GPU of the user's own shaders (design 11.32): each new or changed shader is compiled
and run once, alone, off-screen, before the player loads it.

mpv of its own for each check (two in turn, below), as the background warm-up runs its jobs
(shader_warmup): a native child beneath the player's own video surface (the same monitor, so the same output target; nothing on screen, no focus),
or a widget that is never shown, sized to an output size of user_shaders.CHECK_SIZES in device pixels;
muted, without audio, its process at below-normal priority. It plays a two-frame 8-bit 4:2:0 clip of the
clip size, looped, with the shader as the only glsl-shaders entry: a copy whose passes are named
``luxacris check <n>`` (//!DESC only: libplacebo does not compile it), so its passes are found in mpv's
vo-passes whatever the shader calls them. It
compiles into mpv's shader cache, so the player then finds those programs compiled for this kind of video.

Each check runs two mpv processes in turn, on the renderer asked for (explicitly, no fallback): the first
compiles the shader (its first frame, from the clip's load, is the cold time: said, not judged, up to
CHECK_TIMEOUT_S) and quits, writing mpv's shader cache; the second loads it again, as the player's own
mpv will, and is judged (user_shaders.judge):
- its first frame, the programs coming from the cache. Over COMPILE_LIMIT_S (by API) it stops there: off;
- its passes' GPU time a frame (vo-passes 'fresh' averages, over CHECK_SAMPLES samples each). Over
  FRAME_LIMIT_MS: off (said as measured while a video played, if one did: playing());
- a failure: libplacebo could not read it, or a pass does not compile here (config.SHADER_FAILURE, the
  parse markers), or the check's mpv stopped: off, with the line mpv printed.
A GPU reset in the check's mpv (renderer_lost) is no verdict: reset(key, api), and the next job.
A shader none of whose passes run at the check's first sizes (its own //!WHEN) is checked at the next
ones, from a cold load again, and judged there; one whose passes run at none passes, said as not measured.
The player writes the crash marker before a check and clears it after (user_shaders.trial_marker)."""
import ctypes
import itertools
import os
from pathlib import Path
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QWidget

from . import backend as mpv_backend
from . import gpu_api
from . import user_shaders as us
from .config import SHADER_CACHE, SHADER_FAILURE
from .shader_warmup import BELOW_NORMAL_PRIORITY_CLASS, device_size, write_clip

TAG = 'luxacris check'
PARSE_MARKERS = ('failed to parse user shader', 'failed parsing user shader')
POLL_MS = 100
NOT_RUN = ("its passes did not run at the check's sizes (" + ' or '.join(map(us.size_label, us.CHECK_SIZES))
           + '), so they were not measured')
_WRITES = itertools.count(1)        # each clip write's temporary file has a name of its own


class _ClipFormat:
    """What shader_warmup.write_clip needs: the clip's size, bit depth and chroma layout."""
    def __init__(self, width, height, bits=8, sub=(2, 2)):
        self.width, self.height, self.bits, self.sub = width, height, bits, sub


def tagged_text(text, tag=TAG):
    """`text` with each pass's //!DESC set to '<tag> <n>' (n from 1, in file order)."""
    out, header, n = [], [], 0

    def flush():
        nonlocal n
        if not header:
            return
        first = us.directive(header[0])[0]
        if first in ('TEXTURE', 'BUFFER', 'PARAM'):
            out.extend(header)
        else:
            n += 1
            out.extend(raw for raw in header if us.directive(raw)[0] != 'DESC')
            out.append(f'//!DESC {tag} {n}')
        header.clear()

    for raw in text.removeprefix(us.BOM).replace(us.CRLF, us.LF).split(us.LF):
        if raw.strip().startswith('//!'):
            header.append(raw)
            continue
        flush()
        out.append(raw)
    flush()
    return us.LF.join(out), n


class ShaderCheck(QObject):
    """Checks one shader at a time (request queues the rest); done(key, api, Verdict) after each, `api` the
    renderer the check's mpv rendered with (the one asked for if it never said); reset(key, api) when a
    GPU reset cut the check short (not a verdict: the shader is checked again later); check_began(key) when a
    queued shader's check begins (the crash marker names only that one). `arguments` gives
    the player's output options (PlayerWindow.warmup_arguments); `folder` is where the check's copies and
    clip go; `playing()`: a video plays in the player (said with a time a frame over the limit)."""
    done = Signal(str, str, object)
    reset = Signal(str, str)
    check_began = Signal(str)
    clip_written = Signal(object, object)       # (the check it was written for, an error or None): its thread's
    WRITE_IN_THREAD = True                      # the clip's writer is a thread (tests: inline)

    def __init__(self, host=None, arguments=tuple, folder=None, clock=time.monotonic, playing=None):
        super().__init__(host)
        self.host = host
        self.arguments = arguments
        self.folder = Path(folder or (SHADER_CACHE / 'yours'))
        self.clock = clock
        self.playing = playing or (lambda: False)
        self.queue = []                 # [(key, text, api asked)]
        self.current = None
        self.backend = self.widget = None
        self.requests = {}
        self.passes = 0
        self.tail = []
        self.started = self.first = None
        self.phase = 'cold'             # 'cold': the first load, compiling; 'cached': the load judged
        self.size = 0                   # the check's sizes now (user_shaders.CHECK_SIZES)
        self.cold_s = None
        self.played = False
        self.api = ''
        self.after_clip = None
        self.clip_written.connect(self._clip_written)
        self.timer = QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self._poll)

    @property
    def busy(self):
        return self.current is not None or bool(self.queue)

    def checking(self, key):
        return (self.current is not None and self.current[0] == key) or any(job[0] == key for job in self.queue)

    def request(self, key, text, api=''):
        if not self.checking(key):
            self.queue.append((key, text, api))
            QTimer.singleShot(0, self._next)

    def stop(self):
        self.queue.clear()
        self.timer.stop()
        self.current = None
        self._shutdown(wait=True)

    # --------------------------------------------------------------------------------------------
    def _next(self):
        if self.current is not None or not self.queue:
            return
        self.current = self.queue.pop(0)
        key, text, asked = self.current
        self.check_began.emit(key)
        self.api = ''
        self.phase, self.cold_s, self.played, self.size = 'cold', None, False, 0
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            copy, self.passes = tagged_text(text)
            self.shader = self.folder / f'check-{key[:16]}.glsl'
            self.shader.write_text(copy, encoding='utf-8')
        except OSError as error:
            self._unwritten(error)
            return
        self._write_clip(self._start)

    def _write_clip(self, then):
        """The clip of the check's sizes now, then `then()`. Written once, by a thread of its own (25 MB at
        2160p: never on the UI thread), under a temporary name put in place whole, so a write cut short leaves
        no clip to load (its temporary file is spent: YourShaders._clean_copies). A failure ends the check."""
        (width, height), _ = us.CHECK_SIZES[self.size]
        self.clip = clip = self.folder / f'check-{width}x{height}.y4m'
        if clip.exists():
            then()
            return
        job, self.after_clip = self.current, then
        temporary = clip.with_name(f'{clip.name}.{os.getpid()}-{next(_WRITES)}.tmp')

        def write():
            error = None
            try:
                write_clip(_ClipFormat(width, height), temporary)
                os.replace(temporary, clip)
            except Exception as failure:    # noqa: BLE001 -- said: the check ends with it
                error = None if clip.exists() else failure     # unless another check put the clip in place
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                self.clip_written.emit(job, error)
            except RuntimeError:
                pass        # the check is gone (the player closed)
        if self.WRITE_IN_THREAD:
            threading.Thread(target=write, name='luxacris-check-clip', daemon=True).start()
        else:
            write()

    def _clip_written(self, job, error):
        if job is not self.current:
            return          # that check ended meanwhile (stopped, or the player closes)
        if error is not None:
            self._unwritten(error)
        else:
            self.after_clip()

    def _unwritten(self, error):
        said = getattr(error, 'strerror', None) or error
        self._finish(us.Verdict(False, f'the check could not write its files ({said})', at=time.time(),
                                size=self._label()))

    def _label(self):
        return us.size_label(us.CHECK_SIZES[self.size])

    def _start(self):
        """One mpv for the current phase, rendering with the API asked for (the player's own)."""
        asked = self.current[2]
        if self.host is not None:
            self.widget = QWidget(self.host)
            self.widget.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
            self.widget.setGeometry(0, 0, 16, 16)
            self.widget.lower()
            self.widget.show()
        else:
            self.widget = QWidget()         # never shown
            self.widget.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
            self.widget.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                                       | Qt.WindowType.WindowDoesNotAcceptFocus)
        device_size(self.widget, *us.CHECK_SIZES[self.size][1])
        self.started = self.first = None
        self.requests = {}
        self.tail = []
        # the renderer asked for, explicitly (no fallback to another): a verdict is that renderer's
        renderer = ['--gpu-context=auto', *gpu_api.arguments({**os.environ, 'LUXACRIS_GPU_API': asked})] if asked else []
        self.backend = mpv_backend.MpvBackend(self)
        self.backend.ready.connect(self._load)
        self.backend.event.connect(self._event)
        self.backend.diagnostic.connect(self._diagnostic)
        self.backend.error.connect(self._mpv_failed)
        self.backend.renderer_lost.connect(self._lost)
        self.backend.process.started.connect(self._lower_priority)
        self.backend.start(int(self.widget.winId()), web=False, extra=(
            *renderer, '--force-render=yes', '--mute=yes', '--audio=no', '--loop-file=inf', '--hwdec=no',
            '--keep-open=no', *self.arguments()))
        self.timer.start()

    def _lower_priority(self):
        if os.name != 'nt' or self.backend is None:
            return
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x0200, False, int(self.backend.process.processId()))
        if handle:
            kernel.SetPriorityClass(handle, BELOW_NORMAL_PRIORITY_CLASS)
            kernel.CloseHandle(handle)

    def _load(self):
        if self.current is None or self.backend is None:
            return
        self.backend.set('glsl-shaders', [str(self.shader)])
        self.backend.command('loadfile', str(self.clip))
        self.started = self.clock()

    def _poll(self):
        if self.current is None or self.started is None:
            return
        now = self.clock()
        self.played = self.played or bool(self.playing())
        if self.phase == 'cached' and self.first is None and us.over_limit(now - self.started,
                                                                          self.api or self.current[2]):
            # judge's own comparison: a check ended for its time is off
            self._finish(us.judge(now - self.started, None, self.api or self.current[2], cold_s=self.cold_s,
                                  size=self._label()))
            return
        if now - self.started > us.CHECK_TIMEOUT_S:
            self._finish(us.Verdict(False, f'it showed no measurable frame within {us.CHECK_TIMEOUT_S} s on this GPU',
                                    None, None, time.time(), self.cold_s, self._label()))
            return
        if self.backend is not None and self.backend.connected:
            for prop in ('current-gpu-context', 'vo-passes'):
                self.requests[self.backend.command('get_property', prop)] = prop

    def _event(self, message):
        prop = self.requests.pop(message.get('request_id'), None) if 'request_id' in message else None
        if self.current is None or prop is None or self.started is None:
            return
        data = message.get('data') or {}
        if prop == 'current-gpu-context':
            self.api = gpu_api.context_api(data) or self.api
            return
        fresh = [p for p in (data.get('fresh') or []) if isinstance(p, dict)]
        if not fresh:
            return
        ours = [p for p in fresh if str(p.get('desc', '')).startswith(TAG + ' ')]
        others = [p for p in fresh if p not in ours]
        if self.first is None and (ours or others):
            self.first = self.clock()
            if self.phase == 'cold':
                # compiled: now in mpv's shader cache, which a new mpv (the player's too) reads at its load
                self.cold_s = round(self.first - self.started, 2)
                self._again()
                return
        api = self.api or self.current[2]
        count = (lambda p: len(p.get('samples') or ()))
        if ours and all(count(p) >= us.CHECK_SAMPLES for p in ours):
            times = [p.get('avg') for p in ours]
            if any(not isinstance(t, (int, float)) or not 0 <= t < 1e9 for t in times):
                return      # a timer that has not answered (Direct3D 11): wait for a reading
            frame_ms = sum(times) / 1e6
            self._finish(us.judge(self.first - self.started, round(frame_ms, 3), api, cold_s=self.cold_s,
                                  playing=self.played, size=self._label()))
        elif not ours and others and all(count(p) >= us.CHECK_SAMPLES for p in others):
            verdict = us.judge(self.first - self.started, None, api, cold_s=self.cold_s, size=self._label())
            if not verdict.ok:
                self._finish(verdict)
            elif self.size + 1 < len(us.CHECK_SIZES):
                self._resize()
            else:
                # its loads' times are mpv's own, none of the shader's passes in them: not said
                self._finish(us.Verdict(True, NOT_RUN, at=verdict.at, size=''))

    def _resize(self):
        """None of its passes ran at these sizes: the next ones, from a cold load (what did not run was
        not compiled), its time a frame measured anew; their clip written once this mpv has quit."""
        self.size += 1
        self.cold_s, self.played = None, False
        self._again(phase='cold', then=lambda: self._write_clip(self._start))

    def _again(self, phase='cached', then=None):
        """Quit this mpv (it writes the shader cache as it goes), then `then` (a new mpv: _start) to load the
        shader again: after the cold load's first frame, the load judged ('cached'); after the sizes changed,
        a cold load again."""
        self.timer.stop()
        backend, widget = self.backend, self.widget
        self.backend = self.widget = None
        self.requests.clear()
        self.phase = phase
        job, then = self.current, then or self._start
        _disconnect(backend)
        backend.released.connect(lambda: (_retire(backend, widget), then() if self.current is job else None))
        backend.quit_later()

    def _diagnostic(self, message):
        if self.current is None:
            return
        for line in message.splitlines():
            low = line.lower()
            if any(marker in low for marker in PARSE_MARKERS):
                self._finish(us.Verdict(False, 'mpv could not read it: ' + _plain(line), at=time.time(),
                                        size=self._label()))
                return
            if any(marker in low for marker in SHADER_FAILURE):
                # the compiler's own first error line says what (shaderc's 'input:80: error: …')
                said = _plain(self.tail[0]) if self.tail else _plain(line)
                self._finish(us.Verdict(False, 'it does not compile on this GPU: ' + said, at=time.time(),
                                        size=self._label()))
                return
            if not self.tail and ' error' in low and 'status' not in low:
                self.tail.append(line)      # the compiler's first error line ('input:80: error: …')

    def _mpv_failed(self, message):
        if self.current is not None:
            self._finish(us.Verdict(False, 'mpv stopped while it was checked', at=time.time(), size=self._label()))

    def _lost(self, line):
        """The check's mpv lost its GPU device (a driver reset): no verdict; asked again later."""
        if self.current is None:
            return
        self.timer.stop()
        job, self.current = self.current, None
        self._shutdown()
        self.reset.emit(job[0], job[2])
        QTimer.singleShot(0, self._next)

    def _finish(self, verdict):
        self.timer.stop()
        job, self.current = self.current, None
        api = self.api
        self._shutdown()
        if job is not None:
            self.done.emit(job[0], api or job[2], verdict)
        QTimer.singleShot(0, self._next)

    def _shutdown(self, wait=False):
        backend, widget = self.backend, self.widget
        self.backend = self.widget = None
        self.requests.clear()
        if backend is not None:
            _disconnect(backend)
            if not wait:
                # its native child goes once mpv has let it go (as the warm-up's)
                backend.released.connect(lambda: _retire(backend, widget))
                backend.quit_later()
                return
            backend.close()
        _retire(backend, widget)


def _disconnect(backend):
    for signal in (backend.ready, backend.event, backend.diagnostic, backend.error, backend.renderer_lost):
        try:
            signal.disconnect()
        except (RuntimeError, TypeError):
            pass


def _retire(backend, widget):
    if backend is not None:
        backend.deleteLater()
    if widget is not None:
        widget.hide()
        widget.deleteLater()


def _plain(line):
    """A failure line as mpv printed it, without its prefix, at most 200 characters."""
    text = line.strip()
    if text.startswith('[') and ']' in text:
        text = text[text.index(']') + 1:].strip()
    return text[:200]
