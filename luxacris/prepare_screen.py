# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The local player's first-launch preparation screen (design 11.22): it compiles the picture
options for this GPU and takes Fit to this GPU's first measurements, behind an overlay with a
progress bar and the current step.

- Preparation (QObject) runs gpu_prepare.plan's items in warm-up lanes (shader_warmup.RcaWarmup,
  each its own mpv, as the background warm-up), several at once on screen (LANES), then plays the
  calibration clips in the player's own mpv (the player's calibrate()), where Fit to this GPU
  measures and stores the chain as for any file (design 11.20).
- After the screen (all done, skipped, Esc, or a video opened), what is left goes on in one lane,
  only while no video plays (the player's preparation_may_run()): it never shares the GPU with a
  film, and Fit to this GPU's readings wait for it as for the warm-up. At a skip every lane but
  one stops (without waiting for its mpv: RcaWarmup.retire) and the jobs they ran go first in
  line again. What is left at exit goes on at the next launch (gpu_prepare.Record.done); the
  screen does not come back for this GPU, driver and mpv build.
- An item is recorded as prepared only when it compiled, or when its shader does not compile
  (gpu_prepare.Record.failed: the player turns that option off where it would run, with the
  reason). A warm-up that could not run (mpv, a timeout, the disk) is tried once more after the
  rest, and at the next launch.
- WarmHost hosts the lanes' mpv windows: a 16 px native square in the corner of the player's
  pages, painted as the home page and kept beneath the picture, so the warm-up renders for the
  player's own monitor and output target on the home page, under the screen and during playback
  alike, and nothing of it is seen.
- PrepareOverlay is the screen: an opaque native child over the player's pages, raised above the
  video surface, so it also covers the picture while a calibration clip plays beneath it.
"""
from __future__ import annotations

import functools
import itertools
import os
import time
from pathlib import Path
from typing import NamedTuple

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget

from . import design_tokens as T
from . import gpu_prepare, shader_warmup
from .player_ui import RingButton, time_font

# Warm-up lanes on screen, per GPU API: each a warm-up mpv of its own (measured).
# Measured: Vulkan's screen compiled in 11.8 s with 3 (33.8 s one by one); Direct3D 11's in 80 s
# with 4 and 55 s with 6 (FXC runs on the CPU, one thread per mpv).
LANES = {'vulkan': 3, 'd3d11': 6}
CPUS_PER_LANE = 4           # Direct3D 11: a lane per 4 logical CPUs, at least 2


def lanes(api, cpus=None):
    """The lanes on screen for `api` on this PC."""
    most = LANES.get(api, 1)
    if api != 'd3d11':
        return most
    cpus = cpus or os.cpu_count() or CPUS_PER_LANE
    return max(min(2, most), min(most, cpus // CPUS_PER_LANE))


BACKGROUND_LANES = 1
_LANE_NUMBERS = itertools.count(1)
CALIBRATION_S = 45.0        # a calibration clip that has not been measured by then is given up
CALIBRATION_GUESS = 12.0    # seconds a calibration clip takes (start, settling, three readings)
COMPILED_SHARE = 0.9        # of the bar: compiling; the rest is the measurements


class Calibration(NamedTuple):
    """A clip the screen plays in the player's own mpv for Fit to this GPU's first measurement."""
    path: Path
    step: str           # what the screen says ("Measuring this GPU · 1080p SDR")
    fps: float = 24000 / 1001   # its frame rate (scripts/make_calibration.py, RATE): Motion's Auto reads it


# Made by scripts/make_calibration.py: synthetic (ffmpeg's testsrc2 pattern with noise,
# no third-party footage), the commonest kinds of film at a web release's bitrate (Auto Restore
# runs), three seconds each, looped while they play. Bundled by scripts/build_installer.py.
CALIBRATION_DIR = Path(__file__).resolve().parent / 'calibration'
CALIBRATIONS = (Calibration(CALIBRATION_DIR / 'sdr-1080p.mkv', '1080p SDR'),
                Calibration(CALIBRATION_DIR / 'hdr10-2160p.mkv', '4K HDR10'))


class WarmHost(QWidget):
    """Where the preparation's warm-up mpvs render: a native square of shader_warmup.SMALL in the
    bottom-left corner of `pages` (the player's stacked pages), with a native cover above them
    painted as the home page. It is kept beneath the other native windows (the video surface,
    the screen), so it is never seen over the picture."""

    def __init__(self, pages):
        super().__init__(pages)
        self.pages = pages
        self.setObjectName('warmHost')
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cover = QWidget(self)
        self.cover.setObjectName('warmCover')
        self.cover.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.cover.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.cover.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.cover.setStyleSheet(f'QWidget#warmCover {{ background: {T.SURFACE_BASE}; }}')
        self.cover.setGeometry(0, 0, *shader_warmup.SMALL)
        pages.installEventFilter(self)
        self.place()
        self.show()

    def eventFilter(self, watched, event):
        if watched is self.pages and event.type() == QEvent.Type.Resize:
            self.place()
        return False

    def place(self):
        w, h = shader_warmup.SMALL
        self.setGeometry(0, max(0, self.pages.height() - h), w, h)
        self.cover.raise_()
        self.lower()

    def childEvent(self, event):
        # A warm-up job's window goes beneath the cover (shader_warmup lowers it; the cover stays on top)
        super().childEvent(event)
        if event.type() == QEvent.Type.ChildAdded:
            QTimer.singleShot(0, self._cover_on_top)

    def _cover_on_top(self):
        try:
            self.cover.raise_()
        except RuntimeError:
            pass


class Preparation(QObject):
    """One preparation: the screen's items in lanes, then the calibration clips (both on screen),
    then the rest in the background. `changed` after every step; `screen_ended(state)` once, when
    the screen goes (gpu_prepare.DONE: everything on screen ran; BACKGROUND: skipped);
    `finished` when nothing is left."""
    changed = Signal()
    screen_ended = Signal(str)
    finished = Signal()

    def __init__(self, player, items, calibrations=(), record=None, host=None, lanes=1, make_lane=None,
                 local=True):
        super().__init__(player)
        self.player = player
        self.items = list(items)
        self.calibrations = list(calibrations)
        self.record = record
        self.local = local
        self.host = host
        self.lane_count = max(1, int(lanes))
        self._make_lane = make_lane or self._lane
        self.progress = gpu_prepare.Progress([item for item in self.items if item.screen])
        self.pending = [item for item in self.items if item.screen]
        self.later = [item for item in self.items if not item.screen]
        self.lanes = []
        self.retiring = set()
        self.running = {}               # lane -> item
        self.state = 'idle'             # idle, compiling, measuring, background, done, stopped
        self.calibrating = None
        self.measured = []              # (calibration, ok)
        self.started_at = None
        self.retried = set()            # keys of the items given a second try (a warm-up that could not run)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._calibration_timeout)

    # ------------------------------------------------------------------ lanes
    def _lane(self):
        main = self.player.rca_warmup
        lane = shader_warmup.RcaWarmup(self.host, arguments=main.arguments, executor=main.executor)
        lane.warm = main.warm               # one record: what a lane warms, the player knows is warm
        # a clip of its own: two lanes on jobs of one clip (10-bit SDR and HDR10 at one size) must
        # not write or remove each other's (measured: the second lane's mpv waited for its timeout)
        lane.clip_tag = f'.lane{next(_LANE_NUMBERS)}'
        return lane

    def _add_lanes(self, count):
        while len(self.lanes) < count:
            lane = self._make_lane()
            lane.done.connect(lambda job, ok, why, lane=lane: self._lane_done(lane, job, ok, why))
            self.lanes.append(lane)

    def _drop_lanes(self, keep):
        """Stop the lanes beyond `keep`: what they ran goes back to the head of the queue."""
        while len(self.lanes) > keep:
            lane = self.lanes.pop()
            item = self.running.pop(lane, None)
            if item is not None:
                self.pending.insert(0, item)
                if item in self.progress.current:
                    self.progress.current.remove(item)
            self._retire(lane)

    def _retire(self, lane):
        """The lane goes without the GUI thread waiting: its mpv quits in the background and the
        lane is deleted then (stop() waited up to 1.5 s for each)."""
        try:
            lane.done.disconnect()
        except (RuntimeError, TypeError):
            pass
        self.retiring.add(lane)
        lane.destroyed.connect(lambda: self.retiring.discard(lane))
        lane.retire()

    @property
    def active(self):
        """The screen shows: compiling or measuring."""
        return self.state in ('compiling', 'measuring')

    @property
    def busy(self):
        """A lane's warm-up mpv renders (Fit to this GPU does not read the chain meanwhile)."""
        return any(lane.busy for lane in self.lanes)

    def start(self, screen=True):
        """Begin: on screen (the items for it, then the measurements), or straight in the background
        (a video was opened at launch, or the screen ran at an earlier launch)."""
        self.started_at = time.monotonic()
        if screen and (self.pending or self.calibrations):
            self.state = 'compiling'
            self._add_lanes(self.lane_count)
            self.changed.emit()
            self._dispatch()
        else:
            self.calibrations = []
            self._to_background(gpu_prepare.BACKGROUND, quiet=True)

    def _dispatch(self):
        if self.state not in ('background', 'compiling') or not self.player.preparation_may_run():
            return
        target = getattr(self.player.rca_warmup, 'target', None)
        for lane in self.lanes:
            if lane in self.running:
                continue
            while self.pending:
                item = self.pending.pop(0)
                lane.target = target
                lane.named(item.job[0], item.name)      # named on the worker: no shader text here
                if lane.is_warm(item.job):
                    self._ended(item, True, '')         # warm already (another lane, an earlier launch)
                    continue
                if lane.ready(item.job):
                    self._ended(item, False, 'tried', lane)     # this lane tried it this session
                    continue
                self.running[lane] = item
                if self.state == 'compiling':
                    self.progress.started(item)
                # the output options of the item's kind of video (an HDR10 one may get another target)
                lane.arguments = functools.partial(self.player.preparation_arguments, item.kind)
                lane.request(prewarm=(item.job,))
                break
        if not self.running and not self.pending:
            if self.state == 'compiling':
                self._compiled()
            elif self.state == 'background':
                self._all_done()
        self.changed.emit()

    def resume(self):
        """The player may run the background lane again (back on the home page)."""
        if self.state == 'background' and not self.running:
            QTimer.singleShot(0, self._dispatch)

    def pause(self):
        """A video opens: the background lane's running job is put back (its mpv quits at once) and
        waits until the player may run it again (resume)."""
        if self.state != 'background':
            return
        for lane, item in list(self.running.items()):
            del self.running[lane]
            self.pending.insert(0, item)
            lane.withdraw()

    def _lane_done(self, lane, job, ok, why):
        item = self.running.get(lane)
        if item is None or item.job != job:
            return
        del self.running[lane]
        self._ended(item, ok, why, lane)
        QTimer.singleShot(0, self._dispatch)

    def _ended(self, item, ok, why, lane=None):
        """Recorded as prepared only when it compiled or its shader does not compile here; a
        warm-up that could not run (mpv, a timeout, the disk) is tried once more after the rest,
        and at the next launch."""
        if item in self.progress.items and item not in [done for done, _, _ in self.progress.finished]:
            self.progress.ended(item, ok, why)
        failed = None
        if not ok and why == shader_warmup.SHADER:
            cls, source = item.job
            failed = gpu_prepare.signature(item.group, cls, source, self._shader_name(item, lane))
        if ok or failed:
            if self.record is not None:
                self.record.item(item.key, failed, why)
            if failed:
                self.player.prepared_failure(failed, item.step)
        elif item.key not in self.retried:
            self.retried.add(item.key)
            if lane is not None:
                lane.forget(item.job)       # or it would count as tried in this lane (ready())
            (self.pending if self.state == 'background' else self.later).append(item)

    def _shader_name(self, item, lane=None):
        """The name a failure is recorded by (gpu_prepare.signature): the warm-up job's name, or the
        later stages' shader file name (what the player compares with what it runs)."""
        cls = item.job[0]
        if not isinstance(cls, shader_warmup.PluginClass):
            if item.name:
                return item.name
            try:
                return lane.stem(cls) if lane is not None else None
            except (OSError, ValueError):
                return None
        try:
            path = cls.shader(shader_warmup.SHADER_CACHE)
        except (OSError, ValueError):
            return None
        return path.name if path is not None else None

    # ------------------------------------------------------------------ Fit to this GPU
    def _compiled(self):
        if self.calibrations and self.player.can_calibrate():
            self._drop_lanes(0)
            self.state = 'measuring'
            self.changed.emit()
            self._next_calibration()
        else:
            self.calibrations = []
            self._to_background(gpu_prepare.DONE)

    def _next_calibration(self):
        if self.state != 'measuring':
            return
        if not self.calibrations:
            self._to_background(gpu_prepare.DONE)
            return
        self.calibrating = self.calibrations.pop(0)
        self.changed.emit()
        self._timer.start(int(CALIBRATION_S * 1000))
        self.player.calibrate(self.calibrating, self._calibrated)

    def _calibrated(self, ok):
        self._timer.stop()
        if self.calibrating is not None:
            self.measured.append((self.calibrating, ok))
        self.calibrating = None
        if self.state == 'measuring':
            QTimer.singleShot(0, self._next_calibration)

    def _calibration_timeout(self):
        # measured where its whole chain was (a stepped chain's entry still missing is not "nothing measured")
        self.player.end_calibration(bool(self.player.calibration_measured()))

    # ------------------------------------------------------------------ the end of the screen
    def skip(self):
        """Continue in the background (the button, Esc, a video opened): the running jobs go on in
        one lane, Fit to this GPU's measurement is left to the first real files (design 11.20)."""
        if not self.active:
            return
        self.calibrations = []
        if self.state == 'measuring':
            self._timer.stop()
            calibrating, self.calibrating = self.calibrating, None
            self.state = 'background'       # _calibrated's callback must not start the next one
            if calibrating is not None:
                self.player.end_calibration(False)
        self._to_background(gpu_prepare.BACKGROUND)

    def _to_background(self, state, quiet=False):
        self._drop_lanes(BACKGROUND_LANES)
        self.pending = self.pending + self.later
        self.later = []
        self.state = 'background'
        if self.record is not None:
            disposition = state if self.local and (not quiet or not self.record.data.get('state')) else None
            self.record.finish(disposition, objects=gpu_prepare.cache_objects(self.player.rca_warmup.cache),
                               seconds=time.monotonic() - (self.started_at or time.monotonic()))
        if not quiet:
            self.screen_ended.emit(state)
        self.changed.emit()
        if self.pending or self.running:
            self._add_lanes(BACKGROUND_LANES)
            QTimer.singleShot(0, self._dispatch)
        else:
            self._all_done()

    def _all_done(self):
        if self.state == 'done':
            return
        self._drop_lanes(0)
        self.state = 'done'
        if self.record is not None:
            self.record.finish(None, objects=gpu_prepare.cache_objects(self.player.rca_warmup.cache))
        self.finished.emit()

    def stop(self):
        """The player closes: no warm-up mpv outlives it (what is left goes on at the next launch).
        Every lane's mpv is told to quit at once and they are waited for together
        (shader_warmup.stop_all): one wait, not one per lane."""
        self._timer.stop()
        lanes, self.lanes = self.lanes, []
        self.running.clear()
        for lane in lanes:
            try:
                lane.done.disconnect()
            except (RuntimeError, TypeError):
                pass
        lanes.extend(self.retiring)
        self.retiring.clear()
        shader_warmup.stop_all(lanes)
        for lane in lanes:
            lane.deleteLater()
        if self.state != 'done':
            self.state = 'stopped'

    # ------------------------------------------------------------------ what the screen says
    def step(self):
        if self.state == 'measuring':
            what = getattr(self.calibrating, 'step', '') if self.calibrating is not None else ''
            return f'Measuring this GPU · {what}' if what else 'Measuring this GPU'
        if self.state != 'compiling':
            return ''
        step = self.progress.step()
        return f'Compiling {step}' if step else 'Compiling…'

    def fraction(self):
        """Compiling fills COMPILED_SHARE of the bar, the measurements the rest."""
        if self.state not in ('compiling', 'measuring'):
            return 1.0
        if self.state == 'compiling':
            return COMPILED_SHARE * self.progress.fraction
        total = len(self.measured) + len(self.calibrations) + (self.calibrating is not None)
        return COMPILED_SHARE + (1 - COMPILED_SHARE) * (len(self.measured) / total if total else 1.0)

    def remaining(self):
        """Seconds left, from the measured weights and the time so far; None until two items ended."""
        if self.state != 'compiling' or self.started_at is None or self.progress.done < 2:
            return None
        done = self.progress.fraction
        if done <= 0:
            return None
        elapsed = time.monotonic() - self.started_at
        return max(0.0, elapsed / done - elapsed) + CALIBRATION_GUESS * len(self.calibrations)


def remaining_text(seconds):
    if seconds is None:
        return ''
    if seconds < 50:
        return 'Less than a minute left'
    minutes = max(1, round(seconds / 60))
    return f'About {minutes} minute{"s" if minutes != 1 else ""} left'


class PrepareOverlay(QWidget):
    """The screen: an opaque native child over the player's pages (`pages`, the stacked pages),
    raised above them, with the heading, a line on why, the progress bar, the step, the time left
    and two buttons. No brand here: the home page beneath it carries it (docs/dev/names.md)."""
    skipRequested = Signal()
    openRequested = Signal()
    HEADING = 'Preparing for this GPU'
    WHY = ('Compiling the picture options for this GPU, so videos start without a pause. '
           'This runs once, and again after a new GPU, graphics driver or mpv build, or, on Direct3D 11, a '
           'Windows update to its compiler.')
    SKIP = 'Continue in the background'
    OPEN = 'Open a video…'

    def __init__(self, pages):
        super().__init__(pages)
        self.pages = pages
        self.setObjectName('prepareOverlay')
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(f'QWidget#prepareOverlay {{ background: {T.SURFACE_BASE}; }}')
        outer = QHBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.addStretch(1)
        column = QWidget()
        column.setMaximumWidth(560)
        outer.addWidget(column, 6)
        outer.addStretch(1)
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addStretch(1)
        self.heading = QLabel(self.HEADING)
        self.heading.setStyleSheet(f'color: {T.TEXT_PRIMARY}; font-family: "{T.FONT_FAMILY_DISPLAY}"; '
                                   f'font-size: {T.TYPE_SUBTITLE[0]}px; font-weight: {T.TYPE_SUBTITLE[1]};')
        layout.addWidget(self.heading)
        layout.addSpacing(8)
        self.why = QLabel(self.WHY)
        self.why.setWordWrap(True)
        self.why.setStyleSheet(f'color: {T.TEXT_SECONDARY}; font-size: {T.TYPE_BODY[0]}px;')
        layout.addWidget(self.why)
        layout.addSpacing(24)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setAccessibleName('Preparation progress')
        self.bar.setStyleSheet(f'QProgressBar {{ background: {T.SEEK_TRACK}; border: none; border-radius: 3px; }} '
                               f'QProgressBar::chunk {{ background: {T.ACCENT}; border-radius: 3px; }}')
        layout.addWidget(self.bar)
        layout.addSpacing(12)
        self.step = QLabel('')
        self.step.setFont(time_font())
        self.step.setWordWrap(True)
        self.step.setAccessibleName('Current step')
        self.step.setStyleSheet(f'color: {T.TEXT_PRIMARY}; font-size: {T.TYPE_BODY[0]}px;')
        layout.addWidget(self.step)
        layout.addSpacing(4)
        self.left = QLabel('')
        self.left.setFont(time_font(T.TYPE_CAPTION[0]))
        self.left.setStyleSheet(f'color: {T.TEXT_SECONDARY}; font-size: {T.TYPE_CAPTION[0]}px;')
        layout.addWidget(self.left)
        layout.addSpacing(28)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        buttons.setSpacing(14 - 2 * RingButton.MARGIN)
        buttons.setContentsMargins(-RingButton.MARGIN, 0, 0, 0)
        self.skip_button = RingButton(
            self.SKIP, f'background: {T.ACCENT}; color: {T.TEXT_ON_ACCENT}; font-size: {T.TYPE_BODY_STRONG[0]}px; '
            f'font-weight: {T.TYPE_BODY_STRONG[1]}; padding: 10px 20px; border: none; outline: none;', radius=8,
            hover=f'background: {T.ACCENT_HOVER};', pressed=f'background: {T.ACCENT_PRESSED};')
        self.skip_button.clicked.connect(self.skipRequested.emit)
        buttons.addWidget(self.skip_button)
        self.open_button = RingButton(
            self.OPEN, f'background: transparent; color: {T.TEXT_PRIMARY}; font-size: {T.TYPE_BODY[0]}px; '
            f'border: 1px solid {T.BORDER_CONTROL}; padding: 9px 18px; outline: none;', radius=8,
            hover=f'background: {T.SURFACE_HOVER};')
        self.open_button.clicked.connect(self.openRequested.emit)
        buttons.addWidget(self.open_button)
        buttons.addStretch()
        layout.addStretch(1)
        pages.installEventFilter(self)
        self.hide()

    def eventFilter(self, watched, event):
        if watched is self.pages and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.cover()
        return False

    def cover(self):
        """Over the whole of the pages and above them (the video surface is a native window too)."""
        self.setGeometry(self.pages.rect())
        self.raise_()

    def show_progress(self, preparation):
        self.bar.setValue(round(1000 * preparation.fraction()))
        self.step.setText(preparation.step())
        self.left.setText(remaining_text(preparation.remaining()))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.skipRequested.emit()
            return
        super().keyPressEvent(event)

    def focusNextPrevChild(self, next):
        """Tab and Shift+Tab go round the screen's two buttons: the pages it covers never take the
        keyboard (where Esc would no longer reach the screen, and Enter could open a hidden row)."""
        buttons = [b for b in (self.skip_button, self.open_button) if b.isVisibleTo(self) and b.isEnabled()]
        if not buttons:
            return True
        at = buttons.index(self.focusWidget()) if self.focusWidget() in buttons else -1 if next else 0
        reason = Qt.FocusReason.TabFocusReason if next else Qt.FocusReason.BacktabFocusReason
        buttons[(at + (1 if next else -1)) % len(buttons)].setFocus(reason)
        return True
