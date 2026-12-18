# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The start options of the subtitles' size, position and text style, the second subtitles kept per file, crop/zoom,
screenshots, A-B loop (design 9.2 WP-E).

Behaviour of the bundled mpv 0.41 (gpu-next) this relies on, checked with
off-screen probes (design 9.2 WP-E "As built"):
- ``sub-scale`` and ``sub-pos`` also move image subtitles (PGS, VobSub): mpv
  scales each bitmap about its centre and shifts it by sub-pos % of the picture
  height. Text subtitles above sub-pos 100 are cut off by libass, so "In black
  bars" uses margins for text and the sub-pos offset only for image subtitles.
- ``video-crop`` is the renderer's: PMP/RCA hooks still run on the whole coded
  planes, the HDR display filter and Compare are untouched. mpv fits an image
  subtitle's canvas into the cropped picture, so PGS are drawn smaller there.
- The view and second subtitles are loadfile options, i.e. file-local: mpv puts
  them back when the file ends, even after a runtime change, so the next file
  starts at Fit (at Auto crop, once chosen, until Fit is) without us resetting anything.
- Screenshots (measured, design 11.29): the renderer's screenshots run the
  player's shaders. ``scaled`` renders the picture at the window's size, black bars
  included, without the OSD (``window`` adds mpv's OSD, so it is not used);
  ``screenshot-to-file`` takes one flag only, so ``scaled+subtitles`` goes through
  ``screenshot`` with ``screenshot-template`` naming the file. With an HDR output
  format chosen, a ``scaled`` render is the PQ signal whatever the format (16-bit PNG,
  cICP BT.2020/PQ; an SDR mid-grey saved as 128 on the SDR output is 172 in a JPEG); on
  an SDR output it is the tone-mapped picture the screen shows (HDR video rendered to
  mpv's own SDR target, a JPEG of it made from such a PNG: _shot_target). ``video`` and
  ``subtitles`` render at the video's own size, in the video's own transfer for a
  tagged PNG (PQ kept, cICP), else in sRGB, on either output: the SDR copy (shot_plan;
  128 for that grey, a PQ clip's middle 67 as on the SDR output). Compare original switched on and
  off around a shot (one IPC burst, paused) gives exactly the plain render and back.
- Text subtitles take the text style (subtitle_text), which the window sends with the size.
"""
from collections import deque
from dataclasses import dataclass
import functools
import itertools
import os
from pathlib import Path
import re
import tempfile
import threading
import time

from PySide6.QtCore import QObject, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QColorSpace, QDesktopServices, QImage, QImageWriter
from PySide6.QtWidgets import QFileDialog

from . import crop_check, mpv_build, subtitle_size, subtitle_text
from . import design_tokens as T
from .config import SHOT_OPTIONS_PATCH
from .display_output import HDR_MODES
from .local_disc import playing_edition, variant_of
from .local_features import Action, Feature
from .local_media import stream_name
from .player_ui import KEY_TABLE, osd_literal
from .view_math import (ASPECTS, MODES, PAGE_SHOTS, SHOT_PAGES, SIZE_PAGES, ZOOM_MAX, ZOOM_MIN, ZOOM_STEP, clamp,
                        crop_for_mode,
                        crop_ratio,
                        display_aspect, is_hdr,
                        loop_range, precise, PAIR_KINDS, screenshot_pair_paths, screenshot_path,
                        view_properties, view_text, zoom_percent)

LOOP_COLOR = QColor(T.LOOP_MARKER)
FORMATS = {'jpg': 'JPEG', 'png': 'PNG (lossless)'}
# HDR video on an SDR output.
HDR_SHOTS = {'sdr': 'As shown (tone-mapped)', 'png': "HDR PNG at the video's size"}
# HDR video on an HDR output (screenshot/hdr_output): the PQ signal as shown, or an SDR copy.
HDR_OUTPUT_SHOTS = {'png': 'HDR PNG', 'sdr': 'SDR copy'}
# How long Alt+S with Compare on waits for the processed chain's shaders to be written.
PAIR_WAIT_S = 10.0
# mpv renders a screenshot to its target options, not to the swapchain it shows (vo_gpu_next's
# video_screenshot): an option left at 'auto' (all three at the output format Auto, the peak at an HDR output
# format with Peak brightness at auto) renders the shot in sRGB or for a 10000-nit display. A shot of the HDR
# signal carries mpv's own target (video-target-params) in its own options, and one of HDR video as shown on an SDR
# output in a PNG (a JPEG's render too: screenshot) its transfer and primaries (_shot_target):
# option -> video-target-params key.
SHOT_TARGET = (('target-trc', 'gamma'), ('target-prim', 'primaries'), ('target-peak', 'max-luma'))
FORMAT_SHORT = {'jpg': 'JPEG', 'png': 'PNG'}
# Why a shot that renders apart from the window (Screenshots._shot_options) is not taken by an mpv without its own
# render options (config.SHOT_OPTIONS_PATCH)
SHOT_UNCARRIED = 'this mpv cannot render it apart from the window'
# mpv's screenshot flags: as shown (the window's picture, every effect, no OSD), or the
# video's own size (HDR PNG).
SHOWN = {True: 'scaled+subtitles', False: 'scaled'}
NATIVE = {True: 'subtitles', False: 'video'}
# PNG cICP transfer codes (ITU-T H.273) a saved shot is described by.
TRANSFERS = {16: 'PQ', 18: 'HLG'}

def png_transfer(path):
    """'PQ' or 'HLG' when the PNG at ``path`` is tagged so (cICP, before the image data),
    '' otherwise or when it cannot be read."""
    try:
        with open(path, 'rb') as file:
            head = file.read(65536)
    except OSError:
        return ''
    position = 8
    while position + 8 <= len(head):
        length = int.from_bytes(head[position:position + 4], 'big')
        kind = head[position + 4:position + 8]
        if kind == b'cICP':
            data = head[position + 8:position + 12]
            return TRANSFERS.get(data[1], '') if len(data) == 4 else ''
        if kind == b'IDAT':
            return ''
        position += 12 + length
    return ''
# Names for the shapes video-params report (dw/dh); anything else reads "2.39:1".
# mpv's own aspect-name says "Panavision" or "Academy Flat", too long for a row.
RATIO_NAMES = ((16 / 9, '16:9'), (4 / 3, '4:3'), (16 / 10, '16:10'), (1.0, '1:1'))


def ratio_label(ratio):
    """'16:9', '2.39:1' for a display shape; '' for none."""
    if not ratio:
        return ''
    return next((name for value, name in RATIO_NAMES if abs(ratio - value) < 0.02), f'{ratio:.2f}:1')


def aspect_label(params):
    """The file's own shape from video-params (anamorphic aware): '16:9',
    '2.39:1'; '' before the first video-params."""
    return ratio_label(display_aspect(params) if params else None)


def pictures_folder():
    """Pictures\\Lux Acris (tests set screenshot/folder instead)."""
    pictures = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
    return Path(pictures or Path.home() / 'Pictures') / 'Lux Acris'


class Shot:
    """A screenshot mpv is writing: its file, and for a pair its kind and both shots; ``since``:
    the count of log lines before it was asked for (its failure reason is read after it); ``render``:
    the PNG mpv writes for a JPEG the player makes from it (to_jpeg), else None; ``options``: the renderer's
    options it renders with, of its own ({}: the window's picture as shown), and ``off``: what its picture leaves
    out and why, said with it ('': nothing; Screenshots._shot_options)."""

    def __init__(self, path, kind='', pair=None, since=0, kind_of='', render=None):
        # kind: a pair's 'original' / 'processed'; kind_of: shot_plan's kind ('sdr_copy', …)
        self.path, self.kind, self.pair, self.since, self.kind_of = path, kind, pair, since, kind_of
        self.render = render
        self.options, self.off = {}, ''
        self.done, self.error = False, None
        self.then = None    # a pair's next step, run once mpv has answered for this shot (event)


JPEG_QUALITY = 90       # mpv's own JPEGs' (screenshot-jpeg-quality's default)
RENDER_FOLDER = 'luxacris-shots'    # in the temp folder: mpv's PNGs of the JPEGs the player makes
RENDER_STALE_S = 600    # a PNG left there (the player ended before mpv answered) goes after this
_RENDERS = itertools.count(1)


def render_path():
    """A new file for mpv's PNG of a JPEG the player makes (to_jpeg), in a folder of its own in the temp folder
    (mpv makes no folder, and writes no file over another)."""
    folder = Path(tempfile.gettempdir()) / RENDER_FOLDER
    try:
        folder.mkdir(exist_ok=True)
    except OSError:
        pass                # mpv then fails to write it, and the shot says so
    while True:
        path = folder / f'{os.getpid()}-{next(_RENDERS)}.png'
        if not path.exists():
            return path


def sweep_renders(folder):
    """The files in ``folder`` (RENDER_FOLDER, the player's own) older than RENDER_STALE_S: PNGs left by a
    player that ended before mpv answered for them."""
    now = time.time()
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return
    for entry in entries:
        try:
            if now - entry.stat().st_mtime > RENDER_STALE_S:
                os.unlink(entry.path)
        except OSError:
            pass


def to_jpeg(png, jpeg):
    """``png`` (mpv's 8-bit render of a shot as shown) saved as the JPEG ``jpeg`` with the same pixel values,
    which says no colour space, as mpv's own JPEGs: a viewer takes it as sRGB and shows the values as the window
    showed them. None, or why not (a part written is removed). Off the GUI thread: a 4K picture takes
    0.07-0.15 s (smooth to noise)."""
    image = QImage()
    if not image.load(str(png)):
        return 'the rendered picture could not be read'
    image.setColorSpace(QColorSpace())      # Qt would write the PNG's colour space as an ICC profile
    writer = QImageWriter(str(jpeg), b'jpg')
    writer.setQuality(JPEG_QUALITY)
    if writer.write(image):
        return None
    try:
        Path(jpeg).unlink(missing_ok=True)
    except OSError:
        pass
    return 'the JPEG could not be written'


def _remove(path):
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


class ShotRelay(QObject):
    """Carries a JPEG made off the GUI thread (to_jpeg) back to it (queued): the Shot and its failure or None."""
    converted = Signal(object, object)


class PairWait:
    """Alt+S from its first shot until it is said (screenshot_pair). ``cancel(reason, compare, pause)``: the second
    shot is not taken (once asked, mpv's answer for it ends the pair), and Compare and the pause are put back only
    where every cancel let them (never onto another video or the home page), once mpv has answered for the shots
    out; ``paused_seen``: mpv has reported the pause the pair asked for; ``second_out``: its second shot is asked;
    ``switched_from``: Compare as the viewer had it, once the pair has switched it for its second shot (None before):
    the switch is the pair's while it is out, put back as its video ends (Screenshots.leave_video)."""

    def __init__(self, timer, cancel, paused_seen):
        self.timer, self.cancel, self.paused_seen = timer, cancel, paused_seen
        self.second_out = False
        self.compare_back = self.pause_back = True
        self.switched_from = None


def _number(value, default, kind=float):
    try:
        return kind(value) if value not in (None, '') else default
    except (TypeError, ValueError):
        return default


def _flag(value):
    return value is True or str(value).lower() in ('true', '1', 'yes')


def _int_id(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


CROP_SHAPE = re.compile(r'[1-9]\d*x[1-9]\d*\+\d+\+\d+')    # mpv's video-crop: WxH+X+Y
STILL = 'a still picture'           # Auto crop's reason for a track of one picture (a cover, an image)


def _coded(params):
    """The picture's coded size (w, h) in video-params."""
    params = params or {}
    return params.get('w'), params.get('h')


@dataclass(frozen=True)
class StoredCrop:
    """Auto crop's crop stored with a file (entry_state's 'auto'): the crop, and the picture's coded size, the
    file's time, the video track and the edition it was found on."""
    crop: str
    size: tuple
    time: int
    vid: int | None
    edition: int | None

    def record(self):
        return {'size': list(self.size), 'time': self.time, 'vid': self.vid, 'edition': self.edition}


def stored_crop(crop, record, key, edition):
    """Auto crop's crop stored with the file as a StoredCrop: only for the file as it was found (the library
    knows a file by its size; its time tells a file of the same size written since: `key`, the file's (path,
    size, time) as its open read it, None where not known) and the edition it plays (`edition`, mpv's id, None
    for its default); None otherwise."""
    if not crop or not isinstance(record, dict):
        return None
    size, time, vid, stored = record.get('size'), record.get('time'), record.get('vid'), record.get('edition')
    if (key is None or not isinstance(size, list) or len(size) != 2 or None in map(_int_id, size)
            or _int_id(time) is None or time != key[2] or vid != _int_id(vid) or stored != edition):
        return None
    return StoredCrop(crop, tuple(size), time, vid, stored)


def feature_of(window):
    """The window's Picture size and Screenshots (the local player's ViewFeature, the YouTube window's
    WindowViewFeature), or None."""
    return next((f for f in getattr(window, 'features', ()) if isinstance(f, PictureSize)), None)


def _staying(menu, page, callback, focus):
    """A row's click: ``callback``, then ``page`` drawn again with the row ``focus`` focused."""
    def run(_=False):
        callback()
        menu.options(page, focus)
    return run


class PictureSize:
    """Video ▸ Picture size, the desktop players' (a part of their view feature, a Feature: its window, backend and
    settings): Fit, Fill, the two crops, Auto crop, the zoom and Aspect ratio, of one video at a time. Its pages are
    one definition (view_rows), which both players' gear menus and the browser's in-page menu render. Where Auto
    crop was chosen last on a video it can look at, every next video it can look at starts at it until Fit is chosen
    there (view/auto_crop: one setting for both players, the shared store's, read where used: auto_crop_chosen); on a
    video it cannot look at (a stream, a disc, a network drive, an edit list: auto_cannot, the reason the window's open
    found, field_check.Video) its row is greyed with the reason and the video opens at Fit. The feature decides what a video starts at (opening_mode) and sends it (the
    local player as loadfile options, the YouTube window as each video loads)."""
    PAGES = SIZE_PAGES
    PARENTS = {'view': 'video', 'aspect': 'view'}
    variant = None      # the disc title or edition the view is of (ViewFeature's per-file state; None: the default)
    # Where the view's options go (_send): the local player gives each file its view as loadfile options, which are the
    # file's own (mpv puts them back when the file ends), so a change sets the option itself; the YouTube window opens
    # no file with them (mpv opens a page's entries itself) and sets them as the file's own (WindowViewFeature).
    VIEW_OPTIONS = ''

    def _init_size(self):
        self.mode, self.zoom, self.aspect, self.crop = 'fit', 0.0, 'no', ''
        # The video the session is of (field_check.Video: the window's open decides it), None before one and once
        # closed; why Auto crop cannot look at it ('' where it can), its Video's
        self.video = None
        self.auto_cannot = ''
        # Auto crop (crop_check): its check's Verdict for the open file, video track and edition (None before
        # it) and the check's key (auto_of: path, size, time, track, edition), why the open file is not checked
        # ('' when it is), its crop stored with the file (load_options: a StoredCrop, None), and whether its
        # state is said on the OSD once known (W chose Auto crop before it was: _say_auto); auto_alone: the
        # verdict's video track is the file's only one (a crop is stored only then: the next opening sends it
        # before the track is known)
        self.auto_verdict = None
        self.auto_alone = False
        self.auto_of = None
        self.auto_unchecked = ''
        self.auto_stored = None
        self.auto_osd = False
        self.crop_check = crop_check.CropCheck(self.window)
        self.crop_check.finished.connect(self._crop_checked)

    def auto_crop_chosen(self):
        """Auto crop was chosen last (view/auto_crop, one setting for both players): a new video starts at it."""
        return _flag(self.settings.value('view/auto_crop', False))

    def _source(self):
        """The open video's file or address."""
        window = self.window
        source = getattr(window, 'source', None)
        return (window.local_path or getattr(window, 'stream_url', '')) if source is None else source

    def opening_mode(self, kept=None):
        """The picture size a video opens at (auto_cannot set for it first): ``kept`` (its own, the local player's
        record of the file), else Auto crop where it was chosen last, else Fit; Fit where Auto crop cannot look at
        the video (its row says why)."""
        mode = kept if kept in MODES else 'auto' if self.auto_crop_chosen() else 'fit'
        return 'fit' if mode == 'auto' and self.auto_cannot else mode

    def _send(self, key, value):
        self.backend.set(self.VIEW_OPTIONS + key, value)

    def property(self, name, data):
        super().property(name, data)
        if name in ('video-params', 'track-list'):
            self._check_bars()          # Auto crop: the picture and its track are known now (or another track)
            self._apply_crop()
            self._say_auto()

    def close(self):
        self.crop_check.cancel()        # Auto crop's helper mpv, if it still runs
        super().close()

    def _wanted_crop(self):
        """The crop of the mode on the open picture: a shape's from the coded size (video-params keep it while
        cropped); Auto crop's from its check (crop_check), the stored one before it (of this picture size),
        else none."""
        params = self.window.video_params
        if self.mode != 'auto':
            return crop_for_mode(self.mode, params, self.aspect)
        if self.auto_verdict is not None:
            return self.auto_verdict.crop(*_coded(params)).crop if params else ''
        stored = self.auto_stored
        if stored is not None and (not params or _coded(params) == stored.size):
            return stored.crop
        return ''

    def _apply_crop(self):
        """The mode's crop once the picture is known, sent where it changed."""
        window = self.window
        if not window.loaded or not window.video_params:
            return
        crop = self._wanted_crop()
        if crop != self.crop:
            self.crop = crop
            self._send('video-crop', crop)

    def _edition(self):
        """The edition the open file plays (mpv's id; the view's variant), None for mpv's default."""
        return _int_id(self.variant)

    def _auto_forget(self):
        """Auto crop knows nothing of what opens (another file, another edition of it, nothing): its check
        stopped, its verdict and stored crop dropped."""
        self.crop_check.cancel()
        self.auto_verdict = self.auto_of = self.auto_stored = None
        self.auto_unchecked, self.auto_osd, self.auto_alone = '', False, False

    def _auto_waits(self):
        """Auto crop's check waits for the playing video track alone: the picture is known, its track not yet."""
        window = self.window
        return (self.mode == 'auto' and window.loaded and bool(window.video_params)
                and window.selected_video() is None and self.auto_verdict is None and self.auto_stored is None
                and not self.auto_unchecked)

    def _check_bars(self):
        """Auto crop's check follows the open picture (crop_check): it runs once the picture is known, for the
        video track and edition playing, where nothing is known of them (a verdict of this track, a crop stored
        with the file for this picture size and track); not for a stream, a disc, an edit list, a file on a
        network drive or a still picture (auto_unchecked says why). Leaving Auto crop stops a check."""
        window = self.window
        if self.mode != 'auto':
            self.crop_check.cancel()        # passed by (W) or left: nothing waits for its verdict
            self.auto_osd = False
            return
        video = window.selected_video()
        if not window.loaded or not window.video_params or video is None:
            return                                          # the picture or its track not known yet
        vid, edition = video.get('id'), self._edition()
        still = bool(video.get('image') or video.get('albumart'))
        if self.auto_unchecked == STILL and not still:
            self.auto_unchecked = ''                        # another track was the still picture
        if self.auto_verdict is not None and (self.auto_of or ())[3:] != (vid, edition):
            self.auto_verdict = self.auto_of = None         # another video track: its own check
        stored = self.auto_stored
        if stored is not None and (stored.size != _coded(window.video_params) or stored.vid != vid):
            self.auto_stored = None                         # found on another picture: checked again
        if (self.auto_verdict is not None or self.auto_stored is not None or self.auto_unchecked
                or self.crop_check.running):
            return
        # what the open could not know (a video Auto crop cannot look at never is at it: opening_mode, set_mode)
        self.auto_unchecked = 'the check is off' if not crop_check.ENABLED else STILL if still else ''
        if not self.auto_unchecked:
            self.crop_check.start(self._source(), vid, edition)

    def _crop_checked(self, key, verdict):
        """The check's verdict for the open file (a check of another file is cancelled before it ends; one of
        another video track of it, where the playing track is known, starts that track's): its crop where Auto
        crop is chosen, the Playback log's line (what the check found on the picture it read), and the OSD's
        where W chose Auto crop before its state was known (_say_auto)."""
        video = self.window.selected_video()
        if video is not None and (key or ())[3:] != (video.get('id'), self._edition()):
            self._check_bars()
            return
        self.auto_verdict, self.auto_of = verdict, key
        self.auto_alone = sum(t.get('type') == 'video' and not (t.get('image') or t.get('albumart'))
                              for t in self.window.media_tracks or ()) == 1
        found, params = verdict.found(), self.window.video_params or {}
        shape = ratio_label(crop_ratio(found.crop, params, self.aspect)) if verdict.size == _coded(params) else ''
        said = (f'{shape} ({found.crop})' if shape else found.crop) if found.crop else found.reason
        seen = '' if verdict.failure else f' · {verdict.summary()}'      # a failure's reason is said already
        seconds = f' in {verdict.seconds:.1f} s' if verdict.seconds else ''
        self.backend.note(f'Player: Auto crop: {said}{seen}{seconds}')
        self._apply_crop()
        self._say_auto()

    def _say_auto(self):
        """Auto crop's state on the OSD once it is known, where W chose Auto crop before it was (auto_osd): the
        shape shown, why nothing is cropped, or why the file is not checked."""
        if not self.auto_osd or self.mode != 'auto':
            return
        state = self._auto_text()
        if state and state != 'checking…':
            self.auto_osd = False
            self.window.show_text(f"Picture: {MODES['auto']} · {state}")

    def _auto_text(self):
        """Auto crop's state after its name: the shape it shows ('2.39:1'), 'checking…', or why nothing is
        cropped ('no black bars', 'not checked: not a file on this PC')."""
        params = self.window.video_params
        if self.crop:
            return ratio_label(crop_ratio(self.crop, params, self.aspect))
        if self.auto_unchecked:
            return f'not checked: {self.auto_unchecked}'
        if self.auto_verdict is not None and params:
            return self.auto_verdict.crop(params.get('w'), params.get('h')).reason
        return 'checking…' if self.crop_check.running or self._auto_waits() else ''

    def _send_view(self):
        for key, value in view_properties(self.mode, self.zoom, self.aspect, self.crop).items():
            self._send(key, value)

    def set_mode(self, mode, osd=True):
        """A picture size picked (its row, W, the page): Fit or Auto crop picked on a video Auto crop can look at is
        what the next videos it can look at start at, in both players; Auto crop is not taken where it cannot look."""
        if mode not in MODES or not self.window.loaded or mode == 'auto' and self.auto_cannot:
            return
        self.mode = mode
        self._check_bars()
        self.crop = self._wanted_crop()
        self._send_view()
        if mode in ('fit', 'auto') and not self.auto_cannot:
            self.settings.setValue('view/auto_crop', mode == 'auto')
        if osd:
            nothing = mode in ('crop-2.39', 'crop-1.85') and not self.crop and self.window.video_params
            state = self._auto_text() if mode == 'auto' else 'nothing to crop' if nothing else ''
            self.window.show_text(f'Picture: {MODES[mode]}' + (f' · {state}' if state else ''))
            # its state is said once known (_say_auto): the check's verdict, also where the picture or its
            # track is not known yet, or why the file is not checked
            self.auto_osd = mode == 'auto' and state in ('', 'checking…')

    def cycle_mode(self):
        """W: the next picture size, past Auto crop where it cannot look at the video."""
        modes = [mode for mode in MODES if mode != 'auto' or not self.auto_cannot]
        self.set_mode(modes[(modes.index(self.mode) + 1) % len(modes)] if self.mode in modes else 'fit')

    def nudge_zoom(self, steps):
        if not self.window.loaded:
            return
        self.zoom = 0.0 if steps == 0 else round(clamp(self.zoom + steps * ZOOM_STEP, ZOOM_MIN, ZOOM_MAX), 2)
        self._send('video-zoom', f'{self.zoom:g}')
        self.window.show_text(f'Zoom {zoom_percent(self.zoom)} %', 1500)

    def set_aspect(self, aspect):
        if aspect not in ASPECTS or not self.window.loaded:
            return
        self.aspect = aspect
        self.crop = self._wanted_crop()
        self._send_view()
        self.window.show_text(f'Aspect ratio: {ASPECTS[aspect]}')

    def view_text(self):
        """'Fit', 'Crop 2.39:1 · 120 %'; a crop with nothing to remove says so
        (design 10 R2): 'Not used · already wide', the video is at least that wide."""
        if self.mode in ('crop-2.39', 'crop-1.85') and not self.crop and self.window.video_params:
            return 'Not used · already wide'
        text = view_text(self.mode, self.zoom, self.aspect)
        state = self._auto_text() if self.mode == 'auto' else ''
        return text.replace(MODES['auto'], f"{MODES['auto']} · {state}", 1) if state else text

    def stream_aspect(self):
        """The open file's own shape ('16:9'), '' when nothing (or no picture yet) is open."""
        return aspect_label(self.window.video_params) if self.window.loaded else ''

    def aspect_value(self):
        """Aspect ratio row: 'Auto · 2.39:1' follows the file (design 10 R1)."""
        if self.aspect != 'no':
            return ASPECTS.get(self.aspect, self.aspect)
        shape = self.stream_aspect()
        waiting = self.window.loaded and self.window.selected_video()
        return f'Auto · {shape}' if shape else 'Auto · …' if waiting else 'Auto'

    def size_row(self):
        """Video ▸ Picture size as (name, value, glyph, page) while a video plays, else None."""
        return ('Picture size', self.view_text(), 'aspect-ratio', 'view') if self.window.loaded else None

    def view_rows(self, page):
        """Picture size ('view') or Aspect ratio ('aspect') below their back row, as data: a note, a choice per
        picture size, Zoom in (its value the zoom), Zoom out, Reset zoom while zoomed and the Aspect ratio row; a
        choice per aspect ratio, which returns to Picture size. A pick of a picture size stays on its page and says
        nothing (its row says it); the zoom and the aspect ratio say theirs on the picture (change_view). Auto crop is
        greyed with the reason where it cannot look at the video (design 10 R6)."""
        if page == 'aspect':
            return [{'kind': 'note', 'text': 'Only for a file whose shape is wrong; Auto follows the file.'},
                    *({'kind': 'choice', 'title': name, 'value': self.stream_aspect() if aspect == 'no' else '',
                       'checked': self.aspect == aspect, 'change': {'aspect': aspect}, 'next': 'view'}
                      for aspect, name in ASPECTS.items())]
        key = self.window.key_text('picture_size')
        rows = [{'kind': 'note', 'text': (f'{key} cycles these. ' if key else '') + 'Crop removes black bars encoded '
                 'in the picture (a 2.39:1 or 1.85:1 film in a 16:9 frame); image subtitles (PGS) are drawn smaller '
                 'while cropped. Auto crop finds the bars in the file itself, so only in a file on this PC (W '
                 'passes it elsewhere); once chosen, the next files start at it until Fit is chosen on one.'}]
        rows += [{'kind': 'choice', 'title': name,
                  'value': self._auto_text() if mode == 'auto' and self.mode == 'auto' else '',
                  'checked': self.mode == mode, 'change': {'mode': mode}, 'next': 'view'}
                 for mode, name in MODES.items()]
        if self.auto_cannot:
            rows[len(MODES)].update(value=f'Not checked: {self.auto_cannot}', enabled=False,
                                    tip=f'Auto crop finds the black bars by reading the file itself, so it checks only '
                                        f'a file on this PC. Not checked: {self.auto_cannot}.')
        zoom = [('Zoom in', f'{zoom_percent(self.zoom)} %', 1), ('Zoom out', '', -1)]
        zoom += [('Reset zoom', '', 0)] if self.zoom else []
        rows += [{'kind': 'choice', 'title': title, 'value': value, 'checked': False, 'change': {'zoom': step},
                  'next': 'view'} for title, value, step in zoom]
        return rows + [{'kind': 'link', 'title': 'Aspect ratio', 'value': self.aspect_value(), 'page': 'aspect'}]

    def change_view(self, change):
        """A row's change on Picture size or Aspect ratio, from either player's gear menu or the in-page menu:
        {'mode': …}, {'zoom': 1, -1 or 0 (Reset zoom)} or {'aspect': …}."""
        (key, value), = change.items()
        if key == 'mode':
            self.set_mode(value, osd=False)
        elif key == 'zoom':
            self.nudge_zoom(value)
        else:
            self.set_aspect(value)

    def fill_view(self, menu, page):
        """Picture size or Aspect ratio in either player's gear menu (view_rows)."""
        menu.fill_rows(page, self.view_rows(page), self.change_view)

    def view_page(self, page):
        """Picture size or Aspect ratio for the browser's in-page menu: {title, parent, action, rows}. Picture size
        is a row of the menu's main page there (the page has no Video page), with this value."""
        model = {'title': self.PAGES[page], 'parent': 'main' if page == 'view' else 'view', 'action': 'view',
                 'rows': self.view_rows(page)}
        if page == 'view':
            model['value'] = self.view_text()
        return model


class Screenshots:
    """Video ▸ Screenshots, the desktop players' (a part of their view feature, a Feature): the picture as shown, or
    the original and processed side by side (design 11.29), in the folder chosen, each named after its video and the
    time in it. Format, HDR and folder are one setting for both players, the shared store's (settings_check), read
    where used. The feature names its video (shot_source) and says, where it does, that none can be shot (unready).
    The browser's in-page menu has the three shots (shots_page)."""
    PAGES = SHOT_PAGES
    PARENTS = {'screenshots': 'video'}
    ACTIONS = ('screenshot', 'screenshot_plain', 'screenshot_pair')

    def _init_shots(self):
        self.shots = {}      # screenshot request id -> Shot: asked of mpv, not answered yet (one at a time: _busy)
        self.queued = []                # shots and pairs asked while one is out (_busy), taken in order (_next)
        self.resume = False             # a pair's pause ends once the shots asked meanwhile are taken (_next)
        self.last_shot = None
        self.converting = set()  # JPEGs the player is making from mpv's PNG (to_jpeg): their names are taken
        self.relay = None        # a ShotRelay, made at the first such JPEG
        self.closed = False      # close() ran: a JPEG still being made is saved, not said
        self.pair_wait = None    # Alt+S: a PairWait until the pair is said
        # mpv's recent log lines, numbered, for a failed shot's reason (only lines after it was asked)
        self.log_lines, self.log_count = deque(maxlen=60), 0
        self.window.backend.diagnostic.connect(self._logged)

    def shot_source(self):
        """What a shot is named after: (the file whose name it takes, '' for none; the name instead, None for the
        file's), or None while no video that can be shot is open."""
        raise NotImplementedError

    def unready(self):
        """A shot asked for while no video can be shot: the local player's keys act on a file open or opening, and
        say nothing then (WindowViewFeature says it)."""

    def _chosen(self, key, choices, default):
        value = self.settings.value(f'screenshot/{key}', default)
        return value if value in choices else default

    @property
    def shot_format(self):
        return self._chosen('format', FORMATS, 'jpg')

    @property
    def shot_hdr(self):
        return self._chosen('hdr', HDR_SHOTS, 'sdr')

    @property
    def shot_hdr_out(self):
        return self._chosen('hdr_output', HDR_OUTPUT_SHOTS, 'png')

    @property
    def folder(self):
        return str(self.settings.value('screenshot/folder', '') or '')

    def end_shots(self):
        """A new mpv (arguments): a shot asked of the one before never answers, so none is waited for (nor a pair's
        second shot)."""
        self.shots = {}
        self.queued = []
        self.resume = False
        if self.pair_wait is not None:
            self.pair_wait.timer.stop()
            self.pair_wait = None

    def leave_video(self, reason):
        """The video the shots are of is left (another opens, it is closed): those waiting are dropped and said, and
        a pair's second shot, which would be of another video, is not taken; the pair's switch of Compare is put back
        now, where the viewer has not changed it since (compare_back), and nothing later."""
        self._drop_queued(reason)
        wait = self.pair_wait
        if wait is not None:
            if wait.switched_from is not None and wait.compare_back:
                self._compare_to(wait.switched_from)
            wait.cancel(reason, compare=False, pause=False)

    def property(self, name, data):
        if name == 'pause' and not data:
            self.resume = False             # played on: the pause is the user's now (a pair's ends with it)
        wait = self.pair_wait
        if name == 'pause' and wait is not None:
            if data:
                wait.paused_seen = True
            elif wait.paused_seen:              # played on during the wait: the frame is gone
                wait.cancel('the video was played on', compare=True, pause=False)
        super().property(name, data)

    def close(self):
        self.closed = True
        super().close()

    def screenshot_folder(self):
        """The folder chosen, read once (another player may change it meanwhile), else pictures_folder()."""
        folder = self.folder
        return Path(folder) if folder else pictures_folder()

    def event(self, message):
        request = message.get('request_id')
        if request not in self.shots:
            return
        shot = self.shots.pop(request)
        shot.error = None if message.get('error') == 'success' else self._failure(message, shot.since)
        shot.done = True
        if shot.pair is None:
            if shot.render is not None and shot.error is None:
                self._convert(shot)
            else:
                self._said(shot)
        elif shot.then is not None:     # every pair shot asked has its next step (screenshot_pair)
            then, shot.then = shot.then, None
            then()
        self._next()

    def _said(self, shot):
        """Say a single shot saved, or why not."""
        if shot.render is not None:
            _remove(shot.render)
        if shot.error is None:
            self.last_shot = shot.path
            self.window.show_text(f'Screenshot saved · {osd_literal(shot.path.name)}{self._described(shot)}', 3000)
        else:
            self._failed(f'Screenshot failed · {shot.error}')

    def _convert(self, shot):
        """The JPEG made from mpv's PNG (to_jpeg) on a thread of its own, the PNG then removed (and any left
        from before, sweep_renders), and said on the GUI thread (_converted); its name stays taken meanwhile
        (_taken). The window closed meanwhile: saved, not said; the player quitting waits for it (not a daemon
        thread). The relay has no parent: the thread's own reference keeps it while it says the JPEG is done,
        whatever happens to the window."""
        if self.relay is None:
            self.relay = ShotRelay()
            self.relay.converted.connect(self._converted)
        relay = self.relay
        self.converting.add(shot)

        def run():
            error = to_jpeg(shot.render, shot.path)
            _remove(shot.render)
            sweep_renders(shot.render.parent)
            relay.converted.emit(shot, error)
        threading.Thread(target=run, name='luxacris-screenshot').start()

    def _converted(self, shot, error):
        self.converting.discard(shot)
        if self.closed:
            return
        shot.error = error
        self._said(shot)

    def _pair_done(self, pair):
        """Say how a pair went, once both shots are done (saved or failed)."""
        original, processed = pair
        if not (original.done and processed.done):
            return
        failed = [s for s in (original, processed) if s.error is not None]
        if not failed:
            self.last_shot = processed.path
            base = processed.path.name[:-len(PAIR_KINDS[1] + processed.path.suffix)]
            self.window.show_text(f'Screenshots saved · {osd_literal(base)} original and processed'
                                  f'{self._described(processed)}', 4000)
        else:
            saved = [s for s in (original, processed) if s.error is None]
            if saved:
                self.last_shot = saved[0].path
            which = 'both' if len(failed) == 2 else failed[0].kind
            self._failed(f'Screenshot pair failed ({which}) · {failed[0].error}'
                         + (f' · saved {osd_literal(saved[0].path.name)}' if saved else ''))

    def _logged(self, message):
        for line in str(message).splitlines():
            self.log_count += 1
            self.log_lines.append((self.log_count, line.strip()))

    def _failure(self, message, since=0):
        """Why mpv did not save a shot: the reason its answer gives (a shot with options of its own: an option
        refused, or the render that failed), else its last screenshot line logged since the shot was asked for
        (warnings and errors reach the log; never the player's own lines), else the command's error."""
        data = message.get('data') if isinstance(message.get('data'), dict) else {}
        if data.get('reason'):
            refused = data.get('refused')
            return osd_literal(f"{refused} refused ({data['reason']})" if refused else str(data['reason']))
        error = message.get('error')
        lines = [line for number, line in self.log_lines if number > since and 'screenshot' in line.lower()
                 and not line.startswith('Player:')]
        reason = lines[-1] if lines else ''
        for prefix in ('[screenshot]', 'screenshot:'):
            if reason.lower().startswith(prefix):
                reason = reason[len(prefix):].strip()
        return osd_literal(reason or str(error or 'mpv gave no reason'))

    def _failed(self, text):
        self.backend.note(f'Player: {text}')     # the Playback log keeps it
        self.window.show_text(text, 5000)

    @staticmethod
    def _described(shot):
        """' · HDR (PQ)' for a PNG that holds the HDR signal (its cICP tag), ' · SDR copy' for an
        SDR copy on an HDR output (shot_plan), else ''; then what its picture leaves out and why (Shot.off)."""
        off = f' · {shot.off}' if shot.off else ''
        if shot.kind_of == 'sdr_copy':
            return ' · SDR copy' + off
        path = shot.path
        transfer = png_transfer(path) if path.suffix.lower() == '.png' else ''
        return (f' · HDR ({transfer})' if transfer else '') + off

    def _shot_folder(self):
        """The screenshot folder, made if missing; None where no video is open to shoot (shot_source: unready), or
        (said) where the folder cannot be made."""
        if self.shot_source() is None:
            self.unready()
            return None
        folder = self.screenshot_folder()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self._failed(f'Cannot save screenshots in {osd_literal(folder)} · {osd_literal(error.strerror or error)}')
            return None
        return folder

    def _folder_too_long(self, folder):
        """Said when the folder's path leaves no room for a file name (MAX_PATH); None, no shot."""
        self._failed(f'Cannot save screenshots in {osd_literal(folder)} · its path is too long')
        return None

    def _taken(self):
        return [shot.path for shot in (*self.shots.values(), *self.converting)]

    def _shot_target(self, kind='hdr'):
        """The target options that render a shot as the window shows it (SHOT_TARGET), for the options the
        output plan leaves to mpv ('auto'). A shot of the HDR signal ('hdr'): video-target-params' transfer,
        primaries and peak at the output format Auto, its peak at an HDR output format with Peak brightness at
        auto; empty when the transfer is not PQ or HLG or mpv's target is not known. The transfer is the plan's
        when it sets one: at an HDR output format whose window got no HDR format mpv's own target is SDR, and the
        PQ shot takes its peak, tone-mapped to the white the window shows. HDR video as shown on an SDR output in
        a PNG ('shown', _shoot): mpv renders that shot in sRGB where the window shows mpv's own SDR transfer
        (gamma 2.2 on a Windows SDR desktop), darker in the shadows; its transfer and primaries are set (the PNG
        says them: cICP), the peak stays mpv's SDR white; empty for SDR video (its shot already is the window's
        picture) and when mpv's target is PQ, HLG or not known. A JPEG says no transfer, and mpv's writer converts a
        picture in another one to BT.1886, brighter than the screen: mpv renders a JPEG's picture as this PNG
        and the player makes the JPEG from it (screenshot, to_jpeg). The peak is rounded to whole nits."""
        display = getattr(self.window, 'display', None)
        if display is None:
            return {}
        target, sent = display.target or {}, display.sent or {}
        keys = SHOT_TARGET
        if kind == 'shown':
            if not self.hdr_video() or target.get('gamma') in (None, 'pq', 'hlg'):
                return {}
            keys = SHOT_TARGET[:2]
        else:
            transfer = sent.get('target-trc', 'auto')
            if (target.get('gamma') if transfer == 'auto' else transfer) not in ('pq', 'hlg'):
                return {}
        wanted = {}
        for prop, key in keys:
            value = target.get(key)
            if sent.get(prop, 'auto') != 'auto' or not value:
                continue
            if prop == 'target-peak':
                value = int(round(min(max(float(value), 10.0), 10000.0)))
            wanted[prop] = value
        return wanted

    def _wanted_target(self, kind, suffix):
        """The target options a shot renders to (_shot_target): the HDR signal's, and HDR video as shown on an SDR
        output in a PNG (a JPEG's too: mpv renders it as a PNG, screenshot); none for any other shot."""
        return self._shot_target(kind) if kind == 'hdr' or (kind == 'shown' and suffix == '.png') else {}

    def _busy(self):
        """A shot mpv has not answered for, or a pair until it is said: mpv runs `screenshot` on
        a thread of its own (spawn_thread), which reads the shot's writer options (its file name and format) and
        the picture's own, such as Compare's, when it gets to the shot, and a set sent behind the command can come first (two shots sent back to back took one file
        name, the second failing: File exists!). So the next shot, and a pair's Compare and pause, wait for mpv's
        answer (event)."""
        return bool(self.shots) or self.pair_wait is not None

    def _next(self):
        """Nothing out (_busy): the shots and pairs asked meanwhile, in order, until one is out (while the same file
        loads again, once it has: file_loaded); none left: playback resumed after a pair (resume: the shots asked
        during it are of its frame)."""
        while self.queued and not self._busy() and self.window.loaded:
            self.queued.pop(0)()
        if self._busy() or self.queued:
            return
        if self.resume:
            self.resume = False
            self.backend.set('pause', False)

    def _drop_queued(self, reason):
        """Shots and pairs waiting for one out (_busy) were asked of the video that was open: dropped, and said;
        a pair's pause stays (resume)."""
        self.resume = False
        if self.queued:
            self.queued = []
            self._failed(f'Screenshot failed · {reason}')

    def _shoot(self, shot, flags, high_bit, tag=True):
        """mpv renders ``shot`` (to its render PNG where it has one) with ``flags`` (SHOWN, NATIVE) through
        `screenshot`, whose template names the file (screenshot-to-file takes one flag only); async, so playback
        never waits for the encoder. ``tag``: the file says its colour space (cICP); off for an SDR copy, which mpv
        then renders in sRGB. A shot with render options of its own (_shot_options) carries them in its command,
        rendered from a render state of its own: nothing of the window changes. None where it is not asked for: the
        renderer not running, or (shot.error) an mpv without a shot's own render options, where such a shot is not
        taken."""
        backend = self.backend
        shot.options, shot.off = self._shot_options(shot)
        if shot.options and not mpv_build.carries(getattr(backend, 'mpv_path', None), SHOT_OPTIONS_PATCH):
            shot.error = SHOT_UNCARRIED
            return None
        path = shot.render or shot.path
        backend.set('screenshot-sw', False)
        # 16-bit only where it carries HDR; an SDR PNG at 8 bits is a quarter of the size.
        backend.set('screenshot-high-bit-depth', high_bit)
        backend.set('screenshot-tag-colorspace', tag)
        backend.set('screenshot-format', path.suffix[1:])
        # An absolute template ignores screenshot-dir; % is the template's own escape.
        backend.set('screenshot-template', str(path.with_suffix('')).replace('%', '%%'))
        # the second argument, before the options: mpv's old form's, unused
        return backend.command_async('screenshot', flags, *(('unused', shot.options) if shot.options else ()))

    def _shot_options(self, shot):
        """(the renderer's options ``shot`` renders with, of its own; what its picture leaves out and why). Its own:
        its target (_wanted_target) and, rendered to another output than the window's (an SDR copy in sRGB, a native
        HDR PNG in the video's own colours), its picture for that output (PlayerWindow.shot_picture), Compare's
        original given as such (a pair's original, or a shot while Compare shows it). mpv renders it with the
        window's options as they are at its render, these over them; with none, the window's picture as shown ({})."""
        window, kind = self.window, shot.kind_of
        original = shot.kind == 'original' or (not shot.kind and window.compare.isChecked())
        params = window.video_params or {}
        signal = {'sdr_copy': ('sdr', 'bt.709'),
                  'native_hdr': (params.get('gamma'), params.get('primaries'))}.get(kind)
        picture, off = window.shot_picture(signal, original) if signal is not None else ({}, '')
        return {**self._wanted_target(kind, (shot.render or shot.path).suffix), **picture}, off

    def shot_plan(self, subtitles=True, pair=False):
        """(extension, mpv flags, 16-bit, tag the colour space, kind) of a shot of the open video
        (design 11.29; measured with the bundled mpv 0.41, SDR output and the HDR10 output format):
        - 'hdr': HDR video on an HDR output with HDR PNG (the default): the PQ signal as shown, a
          16-bit PNG at the window's size (at Auto rendered to mpv's own target: _shot_target);
        - 'sdr_copy': on an HDR output, SDR video always and HDR video with SDR copy: mpv's
          `video` render in sRGB, at the video's size, in the Format setting (a `scaled` render
          there is the HDR signal: SDR mid-grey 172 for the SDR output's 128);
        - 'native_hdr': HDR video on an SDR output with HDR PNG at the video's size;
        - 'shown': on an SDR output, the picture as shown at the window's size (a PNG of HDR video rendered
          to mpv's own SDR target: _shot_target; a JPEG of it made from such a PNG: screenshot).
        A pair is always PNG."""
        fmt = 'png' if pair else self.shot_format
        hdr_video = self.hdr_video()
        if self.hdr_output():
            if hdr_video and self.shot_hdr_out == 'png':
                return 'png', SHOWN[bool(subtitles)], True, True, 'hdr'
            return fmt, NATIVE[bool(subtitles)], False, False, 'sdr_copy'
        if not pair and self.hdr_png():
            return 'png', NATIVE[bool(subtitles)], True, True, 'native_hdr'
        return fmt, SHOWN[bool(subtitles)], False, True, 'shown'

    def screenshot(self, subtitles=True):
        """Ctrl+S (with subtitles) / Ctrl+Shift+S (without): the picture as shown, at the
        window's size with every effect (design 11.29), as <stem> h-mm-ss.mmm.jpg in the
        screenshot folder; on an HDR output a 16-bit PNG of the HDR signal, or an SDR copy
        (shot_plan). A shot mpv cannot be asked for (not running) is said. Asked while a shot or pair is
        out (_busy): taken after it (None now)."""
        if self._busy():
            self.queued.append(lambda: self.screenshot(subtitles))
            return None
        folder = self._shot_folder()
        if folder is None:
            return None
        window = self.window
        extension, flags, high_bit, tag, kind = self.shot_plan(subtitles)
        # A JPEG of HDR video as shown on an SDR output: mpv's JPEG writer would convert the window's transfer
        # (_shot_target) to BT.1886, so mpv renders it as the PNG and the player makes the JPEG from that. mpv
        # writes that PNG at its own compression, on its own thread: playback is not held, the message comes
        # that much later; a lower compression for it would be a global option the user's next PNG needs back.
        render = extension == 'jpg' and kind == 'shown' and bool(self._shot_target('shown'))
        source, name = self.shot_source()
        path = screenshot_path(folder, source, window.position, extension, taken=self._taken(), name=name)
        if path is None:
            return self._folder_too_long(folder)
        shot = Shot(path, since=self.log_count, kind_of=kind, render=render_path() if render else None)
        request = self._shoot(shot, flags, high_bit, tag)
        if request is None:
            self._failed(f'Screenshot failed · {shot.error or "the video renderer is not running"}')
            self._next()
            return None
        self.shots[request] = shot
        return path

    def screenshot_pair(self):
        """Alt+S: the picture as shown, processed and original (what Compare original shows:
        every effect off), as '<stem> h-mm-ss.mmm original.png' and '… processed.png', both
        without subtitles, from one frame: the video pauses for the two shots, and Compare and the
        pause are put back once both are saved. The one shown now is first (the processed one; with
        Compare on, the original); once mpv has answered for it (_busy) Compare is switched and the
        other is asked, the processed one once its chain's shaders are written (PAIR_WAIT_S at most).
        Asked while a shot or a pair is out (_busy): taken after it (None now)."""
        if self._busy():
            self.queued.append(self.screenshot_pair)
            return None
        folder = self._shot_folder()
        if folder is None:
            return None
        window = self.window
        extension, flags, high_bit, tag, kind = self.shot_plan(False, pair=True)
        source, name = self.shot_source()
        paths = screenshot_pair_paths(folder, source, window.position, extension, taken=self._taken(), name=name)
        if paths is None:
            return self._folder_too_long(folder)
        original, processed = paths
        compare, backend = window.compare, self.backend
        was_compare, playing = compare.isChecked(), not window.paused
        since = self.log_count
        shots = (Shot(original, 'original', since=since, kind_of=kind),
                 Shot(processed, 'processed', since=since, kind_of=kind))
        for shot in shots:
            shot.pair = shots
        first, second = (shots[0], shots[1]) if was_compare else (shots[1], shots[0])     # first: what is shown
        if playing:
            backend.set('pause', True)
        deadline = 0.0

        def shoot(shot):
            request = self._shoot(shot, flags, high_bit, tag)
            if request is not None:
                self.shots[request] = shot
            else:
                shot.done, shot.error = True, shot.error or 'the video renderer is not running'
            return request is not None

        def finish():
            timer.stop()        # after a cancel during the wait it would go on firing (ready returns at once)
            timer.deleteLater()     # one timer a pair, gone with it
            if self.pair_wait is wait:
                self.pair_wait = None
            if wait.compare_back:
                self._compare_to(was_compare)
            if playing and wait.pause_back:
                self.resume = True      # once the shots asked meanwhile are taken (_next)
            self._pair_done(shots)
            self._next()

        def take_second():
            wait.second_out = True
            second.then = finish
            if not shoot(second):
                second.then = None
                finish()

        def first_done():
            """mpv has answered for the first shot: Compare switched, then the second shot, at once for the
            original (no shader to wait for), the processed one once its chain's shaders are written (ready)."""
            nonlocal deadline
            if second.done:         # cancelled before this answer: the second shot is not taken
                finish()
                return
            self._compare_to(not was_compare)
            wait.switched_from = was_compare
            if not was_compare:
                take_second()
                return
            deadline = time.monotonic() + PAIR_WAIT_S
            timer.start()
            ready()

        def cancel(reason, compare, pause):
            # each only ever lowered: a later cancel never puts back what an earlier one held
            wait.compare_back = wait.compare_back and compare
            wait.pause_back = wait.pause_back and pause
            if wait.second_out or second.done:
                return          # asked already (mpv's answer for it ends the pair), or not taken already
            second.done, second.error = True, reason
            if first.done:
                finish()
            # else: mpv's answer for the first shot ends the pair (first_done)

        def ready():
            if self.pair_wait is not wait:
                return          # defensive: the timer stops before pair_wait changes (finish, arguments)
            if window.compare.isChecked():      # turned on again: a shot now would be the original
                cancel('Compare original was turned on again', compare=False, pause=True)
                return
            if self.window._shader_jobs and time.monotonic() < deadline:
                return          # a shader of the processed chain is still being written
            timer.stop()
            if self.window._shader_jobs:
                second.done, second.error = True, 'its shaders were not ready in time'
                finish()
            else:
                take_second()
        timer = QTimer(window)
        timer.setInterval(50)
        timer.timeout.connect(ready)
        wait = PairWait(timer, cancel, paused_seen=not playing)
        self.pair_wait = wait
        first.then = first_done
        if not shoot(first):
            first.then = None
            cancel('the video renderer is not running', compare=False, pause=True)    # said as both
        return original, processed

    def _compare_to(self, on):
        compare = self.window.compare
        if compare.isChecked() != on:
            compare.setChecked(on)
            self.window.apply_picture()

    def hdr_video(self):
        """The picture's kind as the renderer gets it is HDR: a Dolby Vision video counts by its
        base layer while its RPU is not applied (8.2 with Base layer, or no RPU: SDR)."""
        window = self.window
        display = getattr(window, 'display', None)
        return display.source() == 'hdr' if display is not None else is_hdr(window.video_params, window.dv_profile)

    def hdr_output(self):
        """The window gets an HDR signal: an HDR output format chosen (mpv renders the shot in PQ),
        or Auto rendering to PQ or HLG (video-target-params)."""
        display = getattr(self.window, 'display', None)
        if display is None:
            return False
        mode = display.setup.mode
        if mode in HDR_MODES:
            return True
        if mode != 'auto':
            return False
        return str((display.target or {}).get('gamma') or '') in ('pq', 'hlg')

    def open_screenshot_folder(self):
        """The folder chosen now, the last shot selected where it lies there."""
        folder = self.screenshot_folder()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        last = self.last_shot
        if os.name == 'nt' and last is not None and last.parent == folder and last.exists():
            import subprocess
            subprocess.Popen(['explorer', '/select,', os.path.normpath(self.last_shot)])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def set_screenshot_options(self, **changes):
        offered = {'format': FORMATS, 'hdr': HDR_SHOTS, 'hdr_output': HDR_OUTPUT_SHOTS}
        for key, value in changes.items():
            if key == 'folder' or value in offered.get(key, ()):
                self.settings.setValue(f'screenshot/{key}', value or '')

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self.window, 'Screenshot folder', str(self.screenshot_folder()))
        if folder:
            self.set_screenshot_options(folder=folder)

    def screenshot_value(self):
        """What a screenshot of the open video is saved as ('JPEG', 'PNG · HDR as shown',
        'PNG · HDR · video size', 'JPEG · SDR copy · video size'); without one, the setting
        ('JPEG · HDR as PNG')."""
        if self.shot_source() is not None:
            extension, *_, kind = self.shot_plan()      # each choice read once
            short = FORMAT_SHORT[extension]
            return {'hdr': 'PNG · HDR as shown', 'native_hdr': 'PNG · HDR · video size',
                    'sdr_copy': f'{short} · SDR copy · video size'}.get(kind, short)
        fmt = self.shot_format
        return FORMAT_SHORT[fmt] + (' · HDR as PNG' if fmt != 'png' and self.shot_hdr == 'png' else '')

    def hdr_png(self):
        """HDR video on an SDR output is saved at its own size, as a 16-bit HDR PNG."""
        return (self.shot_hdr == 'png' and self.hdr_video()
                and self.window.dv_profile != 5)   # profile 5 needs the renderer's RPU reshaping

    def shots_row(self):
        """Video ▸ Screenshots as (name, value, glyph, page)."""
        return 'Screenshots', self.screenshot_value(), 'camera-outline', 'screenshots'

    def fill_shots(self, menu):
        """Video ▸ Screenshots in either player's gear menu: what a shot is, with its keys, Format, the two HDR
        choices and the folder (Change…, Open, Default)."""
        page = 'screenshots'
        stay = functools.partial(_staying, menu, page)
        window = self.window
        with_subs, without = window.key_text('screenshot'), window.key_text('screenshot_plain')
        pair = window.key_text('screenshot_pair')
        menu.note(' '.join(text for text in (
            'On an SDR output, a screenshot is the picture as shown, at the window\'s size, with every '
            'effect.',
            f'{with_subs} saves it with subtitles.' if with_subs else '',
            f'{without} saves it without.' if without else '',
            f'{pair} saves two PNGs of one frame: processed, and the original as Compare original shows it.'
            if pair else '') if text))
        menu.section('Format')
        for key, name in FORMATS.items():
            menu.row(name, checked=self.shot_format == key,
                     callback=stay(lambda k=key: self.set_screenshot_options(format=k), name))
        menu.note('On an HDR output, SDR video is saved as an SDR copy at the video\'s size (the picture in '
                  'this format, in sRGB).', 'muted')
        menu.section('HDR video on an HDR output')
        for key, name in HDR_OUTPUT_SHOTS.items():
            menu.row(name, checked=self.shot_hdr_out == key,
                     callback=stay(lambda k=key: self.set_screenshot_options(hdr_output=k), name))
        menu.note('HDR PNG is the HDR signal as the display gets it (PQ, 16-bit) at the window\'s size. SDR copy '
                  'is the picture tone-mapped to SDR at the video\'s size, in this format, with the effects that '
                  'run at that size (not Rescale).', 'muted')
        menu.section('HDR video on an SDR output')
        for key, name in HDR_SHOTS.items():
            menu.row(name, checked=self.shot_hdr == key,
                     callback=stay(lambda k=key: self.set_screenshot_options(hdr=k), name))
        menu.note('HDR PNG keeps the video\'s PQ or HLG at its own size, 16-bit, with the effects that run at '
                  'that size (not Rescale); Dolby Vision profile 5 is always as shown.', 'muted')
        menu.section('Folder')
        menu.note(str(self.screenshot_folder()))
        # The folder dialog is modal: the menu closes first.
        menu.row('Change…', glyph='folder-edit-outline', callback=lambda: (menu.hide(), self.choose_folder()),
                 opens='dialog')
        menu.row('Open', glyph='folder-open-outline', callback=lambda: (menu.hide(), self.open_screenshot_folder()),
                 opens='explorer')
        # Checked while the default folder is used; otherwise it names that folder.
        menu.row('Default', str(pictures_folder()) if self.folder else '', checked=not self.folder,
                 callback=stay(lambda: self.set_screenshot_options(folder=''), 'Default'))

    def add_shot_actions(self, menu):
        """The right-click menu's Screenshot entries, greyed while no video plays, and Open screenshot folder; each
        names its key."""
        loaded = bool(self.window.loaded)
        menu.addSeparator()
        for action, shoot in zip(self.ACTIONS, (lambda: self.screenshot(True), lambda: self.screenshot(False),
                                                self.screenshot_pair)):
            menu.addAction(self.window.key_hint(KEY_TABLE[action][0], action), shoot).setEnabled(loaded)
        menu.addAction('Open screenshot folder', self.open_screenshot_folder)

    def shots_page(self):
        """Screenshots in the browser's in-page menu: the right-click menu's three shots, each with its key (Edge keeps
        Ctrl+Shift+S for its own capture: here is the page's way to the shot without subtitles); the format, HDR and
        folder are the players' windows' (a folder's path names the Windows account). A row is the key's action;
        a shot keeps the page open. Its main-page row has the format a shot is saved in."""
        return {'title': SHOT_PAGES['screenshots'], 'parent': 'main', 'action': 'key', 'value': self.screenshot_value(),
                'rows': [{'kind': 'choice', 'title': KEY_TABLE[action][0], 'value': self.window.key_text(action),
                          'checked': False, 'change': action, 'next': PAGE_SHOTS} for action in self.ACTIONS]}


class ViewFeature(PictureSize, Screenshots, Feature):
    """The local player's view: Picture size and Screenshots (the parts the YouTube window has too), the start options
    of the subtitles' size, position and text style, and the A-B loop; a file's picture size and second subtitles (the
    window's secondary_sid) are kept with it."""
    PAGES = {**PictureSize.PAGES, **Screenshots.PAGES}
    PARENTS = {**PictureSize.PARENTS, **Screenshots.PARENTS}

    def __init__(self, window):
        super().__init__(window)
        # Size and position and Text style are the window's subtitle_style and subtitle_text (player_subtitles), which
        # mpv starts with here (arguments)
        # per file (extras.view, extras.secondary_sid: the window's secondary_sid); the A-B loop is session only
        self.variant = None  # the disc title or edition of that path (local_disc.variant_of)
        self._init_size()
        self.loop_a = self.loop_b = None
        self._init_shots()

    def arguments(self):
        self.end_shots()
        args = []
        scale, position, in_bars = self.window.subtitle_style
        if scale != 1.0:
            args += [f'--sub-scale={scale:g}', f'--secondary-sub-scale={scale:g}']
        if position != 100:
            args.append(f'--sub-pos={position}')
        if in_bars:
            args.append('--sub-ass-force-margins=yes')
        if self.window.subtitle_text != subtitle_text.DEFAULT:
            args += [f'--{key}={value:g}' if isinstance(value, float) else f'--{key}={value}'
                     for key, value in subtitle_text.properties(self.window.subtitle_text).items()]
        return args

    # ------------------------------------------------------------ per file
    def load_options(self, entry):
        """Every view key, always: loadfile options are file-local, so whatever is
        changed while this file plays is undone by mpv when it ends."""
        window = self.window
        previous, self.variant = self.variant, variant_of(window)
        # A local file (written since, it is another), or a stream's address (design 11.15): the next one starts at
        # Fit. The window's open decided what it is (opened_video).
        video = window.opened_video
        if video != self.video:
            self.leave_video('another video opened')
            self.video = video
            extras = (entry.extras if entry is not None else None) or {}
            view = extras.get('view') if isinstance(extras.get('view'), dict) else {}
            self.auto_cannot = video.auto_cannot if video is not None else ''
            self.mode, aspect = self.opening_mode(view.get('mode')), view.get('aspect')
            self.aspect = aspect if aspect in ASPECTS else 'no'
            self.zoom = clamp(_number(view.get('zoom'), 0.0), ZOOM_MIN, ZOOM_MAX)
            # The crop of the same (size-checked) file, shown from the first frame; a shape's is
            # checked again when video-params arrive, Auto crop's found bars are not looked for again
            # where the file, its picture size, track and edition are the ones they were found on.
            crop = view.get('crop')
            crop = crop if isinstance(crop, str) and CROP_SHAPE.fullmatch(crop) else ''
            self._auto_forget()
            if self.mode == 'auto':
                self.auto_stored = stored_crop(crop, view.get('auto'), video.key, self._edition())
            self.crop = (crop if self.mode in ('crop-2.39', 'crop-1.85')
                         else self.auto_stored.crop if self.auto_stored is not None else '')
            secondary = _int_id(extras.get('secondary_sid'))
            # Never the resumed main track (mpv would refuse one of them).
            window.secondary_sid = secondary if secondary is not None and secondary != entry.sid else 'no'
            self._clear_loop()
        elif self.variant != previous:
            # Another disc title or edition of this path: another timeline and
            # other tracks. The picture size stays (re-sent below; a crop is
            # recomputed from the new video-params; Auto crop's checked again).
            window.secondary_sid = 'no'
            self._clear_loop()
            self._auto_forget()
            if self.mode == 'auto':
                self.crop = ''
        elif not getattr(window, '_keep_tracks', False):
            # The same file from another start (e.g. another edition): a new
            # timeline for the loop; the view is re-sent below.
            self._clear_loop()
        # Reopening at the same position after a renderer restart keeps the view and loop.
        options = view_properties(self.mode, self.zoom, self.aspect, self.crop)
        loop = (self.loop_a, self.loop_b) if self.loop_b is not None else (None, None)
        options.update({'secondary-sid': str(window.secondary_sid),
                        'ab-loop-a': 'no' if loop[0] is None else f'{loop[0]:.3f}',
                        'ab-loop-b': 'no' if loop[1] is None else f'{loop[1]:.3f}'})
        return options

    def entry_state(self):
        state = {}
        if (self.mode, self.zoom, self.aspect) != ('fit', 0.0, 'no'):
            view = {'mode': self.mode}
            if self.zoom:
                view['zoom'] = round(self.zoom, 2)
            if self.aspect != 'no':
                view['aspect'] = self.aspect
            record = self._auto_record() if self.mode == 'auto' else None
            if self.crop and (self.mode != 'auto' or record is not None):
                view['crop'] = self.crop
            if self.crop and record is not None:
                view['auto'] = record
            state['view'] = view
        track = self._sub_track(self.window.secondary_sid)
        # External subtitles get new ids on every load: only embedded tracks are kept.
        if track is not None and not track.get('external'):
            state['secondary_sid'] = track['id']
        return state

    def file_loaded(self):
        self._check_bars()          # Auto crop: where video-params came before the file was loaded
        self._apply_crop()
        self._say_auto()            # a result found before the same file loaded again (a reload)
        self.window.place_subtitles()
        self._show_loop()
        self._next()        # shots asked before the same file loaded again (_next waits for it)

    def file_closed(self):
        self.leave_video('the video was closed')
        self.video, self.variant = None, None
        self.mode, self.zoom, self.aspect, self.crop = 'fit', 0.0, 'no', ''
        self.window.secondary_sid = 'no'
        self._auto_forget()
        self._clear_loop()

    def property(self, name, data):
        super().property(name, data)        # Screenshots' pause, then Picture size's picture (PictureSize.property)
        if name in ('sid', 'track-list'):
            self.window.place_subtitles()
        elif name == 'duration':
            self._show_loop()

    def _auto_record(self):
        """What Auto crop's crop is of, to store with the file beside it (StoredCrop.record): the edition mpv
        plays where the file has several and none was asked for (the Discs feature stores it, so the next opening
        asks for it); None where not known (a verdict read at sizes that change), where the file has more video
        tracks than the one checked (its crop would go to whichever plays, before the track is known) or where it
        starts at another picture size than the places' (crop_check's opening: mpv draws the first frames with a
        crop sent as the file opens, before the player hears their size)."""
        verdict, key, stored = self.auto_verdict, self.auto_of, self.auto_stored
        if verdict is not None and verdict.size and key is not None:
            if not self.auto_alone or verdict.opening not in (None, verdict.size):
                return None
            edition = key[4] if key[4] is not None else playing_edition(self.window)
            return StoredCrop('', verdict.size, key[2], key[3], edition).record()
        return stored.record() if stored is not None else None

    def live_value(self):
        """What the menu re-renders on (LocalSettingsMenu.live_values)."""
        return self.view_text(), self.aspect_value()

    def shot_source(self):
        window = self.window
        stream = getattr(window, 'stream_url', '')
        if not window.loaded or not (window.local_path or stream):
            return None
        # a local file by its name; a stream's address by its title (local_media.stream_name)
        return window.local_path, (stream_name(stream, getattr(window, 'stream_title', '')) if not window.local_path
                                   else None)

    # ------------------------------------------------------------ subtitles
    def _sub_track(self, track_id):
        if _int_id(track_id) is None:
            return None
        return next((t for t in self.window.media_tracks if t.get('type') == 'sub' and t.get('id') == track_id), None)

    # ------------------------------------------------------------ A-B loop
    def ab_loop(self):
        """Shift+L: set A, then B, then clear."""
        window = self.window
        if not window.loaded:
            return
        position = window.position
        if self.loop_a is None:
            # A alone stays ours (seek-bar mark, OSD): mpv would take an unset B as
            # the end of the file and jump back at EOF, so the file would never end.
            self.loop_a = position
            window.show_text(f'Loop start A: {precise(position)} · {self._loop_key()}: set B', 3000)
        elif self.loop_b is None:
            if abs(position - self.loop_a) < 0.05:
                key = window.key_text('ab_loop')
                window.show_text(f'Move to the end of the loop, then press {key}' if key else
                                 'Move to the end of the loop, then choose A-B loop again', 3000)
                return
            a, b = sorted((self.loop_a, position))
            self.loop_a, self.loop_b = a, b
            self.backend.set('ab-loop-a', a)
            self.backend.set('ab-loop-b', b)
            # mpv loops when playback crosses B; we are at (or past) it, so start at A.
            self.backend.command('seek', a, 'absolute+exact')
            window.show_text(f'Loop A–B: {precise(a)} → {precise(b)} · {self._loop_key()}: off', 3000)
        else:
            self._clear_loop()
            self.backend.set('ab-loop-a', 'no')
            self.backend.set('ab-loop-b', 'no')
            window.show_text('Loop off')
        self._show_loop()

    def _loop_key(self):
        """The A-B loop key for the OSD, or the menu entry when it has none."""
        return self.window.key_text('ab_loop') or 'A-B loop'

    def _clear_loop(self):
        self.loop_a = self.loop_b = None
        self._show_loop()

    def _show_loop(self):
        seek = getattr(self.window, 'seek', None)
        if seek is None:
            return
        ranges = [r for r in seek.ranges if r[2] is not LOOP_COLOR]
        span = loop_range(self.loop_a, self.loop_b, self.window.duration)
        if span is not None:
            ranges.append((*span, LOOP_COLOR))
        if ranges != seek.ranges:
            seek.ranges = ranges
            seek.update()

    def loop_text(self):
        if self.loop_a is None:
            return 'Off'
        return f'{precise(self.loop_a)} → {precise(self.loop_b)}' if self.loop_b is not None else f'A {precise(self.loop_a)}'

    # ------------------------------------------------------------ UI
    def actions(self):
        """The keys of Screenshots, Picture size, the second subtitles and Size and position are player_ui.KEY_TABLE's
        (the YouTube window binds them too); the A-B loop is this player's alone."""
        def shared(action, callback):
            return Action(action, *KEY_TABLE[action], callback)
        return [shared('screenshot', lambda: self.screenshot(True)),
                shared('screenshot_plain', lambda: self.screenshot(False)),
                shared('screenshot_pair', lambda: self.screenshot_pair()),
                shared('picture_size', lambda: self.cycle_mode()),
                Action('ab_loop', 'A-B loop', 'Playback', ('Shift+L',), lambda: self.ab_loop()),
                shared('second_subtitles', lambda: self.window.cycle_secondary()),
                *(shared(f'subtitles_{step}', lambda step=step: self.window.change_subtitle_style(step))
                  for step in subtitle_size.STEPS)]

    def main_rows(self):
        """Rows of the gear menu's Video page (design 11.1)."""
        return [('video', row) for row in (self.size_row(), self.shots_row()) if row is not None]

    def fill(self, menu, page):
        if page not in self.PAGES:
            return False
        if page in PictureSize.PAGES:
            self.fill_view(menu, page)
        elif page == 'screenshots':
            self.fill_shots(menu)
        return True

    def context_actions(self, menu):
        self.add_shot_actions(menu)
        loop = menu.addAction(f'A-B loop: {self.loop_text()}', self.ab_loop)
        loop.setEnabled(bool(self.window.loaded))


class WindowViewFeature(PictureSize, Screenshots, Feature):
    """The YouTube window's Picture size and Screenshots (in its own window, the detached one and its picture in the
    page), the local player's for one video at a time: a session per video playing (video: the window's
    playing_video, which its open or the page's playlist decides), which starts as mpv starts a file and ends as mpv
    starts another. Nothing of a video is kept past it: each video starts
    at Fit, or at Auto crop where it was chosen last and can look at it; a reload of the same video (another quality,
    a renderer restart) keeps its picture size, its crop found again from its picture. Its shots still out end with
    it: no answer of the video left goes on with a pair. The window opens a video without the view's loadfile options
    (mpv opens the entries of a page's playlist itself), so it sets them as the file's own options (VIEW_OPTIONS):
    mpv puts them back when the file ends, as the local player's. A shot of a web video is named after its title as
    Windows' media controls show it (Private video for a video from a private window, or one not known not to be), a
    local file opened in the window after its file."""
    PAGES = {**PictureSize.PAGES, **Screenshots.PAGES}
    PARENTS = {**PictureSize.PARENTS, **Screenshots.PARENTS}
    VIEW_OPTIONS = 'file-local-options/'

    def __init__(self, window):
        super().__init__(window)
        self._init_size()
        self._init_shots()

    def arguments(self):
        self.end_shots()
        return []

    def event(self, message):
        super().event(message)          # a shot's answer
        if message.get('event') == 'start-file':
            self.start_video()

    def start_video(self):
        """mpv starts a file: the session of the video before ends (its shots waiting dropped, a pair's second shot
        not taken). The same video opened again keeps its picture size, its crop found from its new picture
        (_apply_crop: mpv put the file's own options back); another video opens at opening_mode."""
        video = self.window.playing_video()
        self.leave_video('the video was opened again' if video == self.video else 'another video opened')
        self.crop = ''
        if video != self.video:
            self.video = video
            self._auto_forget()
            self.auto_cannot = video.auto_cannot if video is not None else ''
            self.mode, self.zoom, self.aspect = self.opening_mode(), 0.0, 'no'

    def file_loaded(self):
        self._send_view()
        self._check_bars()          # Auto crop: where the picture came before the file was loaded
        self._apply_crop()
        self._say_auto()
        self._next()                # shots asked while it opened (_next waits for it)

    def file_closed(self):
        self.leave_video('the video was closed')
        self.video = None
        self._auto_forget()

    def unready(self):
        self.window.show_text('Screenshot: open a video first')

    def shot_source(self):
        window = self.window
        if not window.loaded or not window.source:
            return None
        if '://' in window.source:      # a YouTube video, or a stream: its title as the media controls show it
            return '', stream_name('', window.journal.text(window.source_title(), 'Private video'))
        return window.source, None

    def fill(self, menu, page):
        if page in PictureSize.PAGES:
            self.fill_view(menu, page)
        elif page in Screenshots.PAGES:
            self.fill_shots(menu)
        else:
            return False
        return True


FEATURES = (ViewFeature,)
