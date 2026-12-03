# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Capture the screenshots of docs/user-guide.md without touching the desktop.

    python scripts/locked_run.py guide-shots -- python scripts/capture_user_guide.py
        [--clip CLIP] [--start S] [--out docs/user-guide] [--ffmpeg FFMPEG] [--work DIR]

The picture is synthetic: a clip this script makes (a dusk-coloured sky over a dark band, drawn at
16 bits on a smooth curve through its colours, with grain finer than an 8-bit step, encoded by ffmpeg
as HEVC Main 10 at a streaming rate; a tone, two subtitle tracks), so no film and no file of a film
library is shown.
--clip takes a clip of your own instead (a site's check may refuse it: LUXACRIS_TOOL_CHECK,
scripts/tool_check.py).

The Local Player runs in this process with a real mpv, in windows placed at
(-10000, -10000) that are shown without activation and never accept focus.
The settings menu (a Qt popup, which would activate itself) becomes a
non-activating tool window, as in tests/conftest.py. mpv renders off-screen
(--force-render) and silently (--mute, --ao=null). The video frame is read
with PrintWindow(PW_RENDERFULLCONTENT); the control bar and the settings menu
are separate Qt windows, rendered by Qt (QWidget.grab) and laid over the frame
where they sit; the screen is never grabbed. Settings, viewing history, the logs, Fit to this
GPU's cache, the overlay log and every feature file live in a temporary folder; the GPU's
compiled programs go to LUXACRIS_TEST_GPU_CACHE (the tests' cache) when it is set; the display mode
and Windows HDR are never switched, no window goes on top and the display's sleep is left alone
(docs/dev/testing.md).

The video area is 1280x720 pixels, drawn at 100 % whatever the monitor's scaling (QT_SCALE_FACTOR
undoes the system's; the capture stops if the window's pixels are not 1:1), so every pixel of the
picture is one the player put out. The player is told its display is 8-bit, the PNG's depth: its own
Dither then quantises to 8 bits (the Dithering row says how) and PrintWindow reads that output
as it is, where a deeper swapchain read at 8 bits, or a rescaled frame, would band the sky again.
The images are true-colour PNGs: a palette would band it too (--colours keeps one for drafts). The
clip plays as "Sample Movie", and the playlist shot opens a made-up series folder of hard links to it.

Check a run with scripts/fgwatch.py -- <this command>: the
foreground must not change.
"""
import argparse
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, QRect, QSettings, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QImageWriter, QPainter, QPen  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QWidget  # noqa: E402

from luxacris import design_tokens as T  # noqa: E402

sys.path.insert(0, str(ROOT / 'scripts'))
import tool_check  # noqa: E402  (refused: a clip the site's check refuses)

WIDTH, HEIGHT = 1280, 720    # the window's video area, logical pixels = the saved image
PW_CLIENTONLY, PW_RENDERFULLCONTENT = 1, 2
# Kept exactly in every palette: the player's own colours (luxacris/design_tokens.py).
UI_COLOURS = ('#ffffff', '#000000', T.TEXT_PRIMARY, T.TEXT_SECONDARY, T.TEXT_DISABLED, T.SURFACE_BASE,
              T.SURFACE_RAISED, T.SURFACE_HOVER, T.ACCENT, T.SEEK_PLAYED_START, T.SEEK_TRACK, T.TEXT_ON_ACCENT)


# ------------------------------------------------------------------ containment
class NoDisplaySwitch:
    def __getattr__(self, name):
        raise RuntimeError(f'the capture reached the display-mode API ({name})')


def refuse(name):
    def method(*args, **kwargs):
        raise RuntimeError(f'the capture called display_mode.ModeApi.{name}')
    return method


class NoWindowCalls:
    """win_window.SYSTEM here: Always on top, dark title bars and keeping the display awake are
    never made, and no hook listens for the foreground window (tests/conftest.FakeWindowCalls)."""

    def watch_front(self):
        pass

    def front_changes(self, since, until):
        return []

    def set_topmost(self, hwnd, on):
        return True

    def dark_title_bar(self, hwnd):
        return True

    def keep_awake(self, on):
        return True


def contain(data):
    """What tests/conftest.py does for every test: temp files, no display-mode or Windows HDR
    switch, no media flyout or jump list, no audio device, no topmost window or held display,
    forced off-screen render."""
    for name, value in (('LUXACRIS_GPU_FIT_CACHE', data / 'gpu-fit.json'), ('LUXACRIS_LOG_DIR', data / 'logs'),
                        ('LUXACRIS_OVERLAY_LOG', data / 'luxacris-overlay.log'),
                        ('LUXACRIS_DISPLAY_MARKER', data / 'display-restore.json'),
                        ('LUXACRIS_HDR_MARKER', data / 'hdr-restore.json')):
        os.environ[name] = str(value)
    from luxacris import (backend, display_hdr, display_mode, local_features, local_hdr, local_library, local_previews,
                       local_refresh, local_shell, downscale, pmp_deband, playback_log, player_log, quality_tiers,
                       rca, shader_names, upscale, win_window)
    from luxacris.local_app import LocalPlayerWindow
    assert os.environ[quality_tiers.CACHE_ENV] == str(data / 'gpu-fit.json')
    local_library.DEFAULT_PATH = data / 'library.json'
    local_features.LOCAL_DATA = data
    local_refresh.SYSTEM = NoDisplaySwitch()
    local_refresh.MARKER = data / 'display-restore.json'
    local_hdr.SYSTEM = NoDisplaySwitch()
    local_hdr.MARKER = data / 'hdr-restore.json'
    for name in ('switch', 'restore'):
        setattr(display_mode.ModeApi, name, refuse(name))
    for name in ('set_hdr', 'restore'):
        setattr(display_hdr.HdrApi, name, refuse(name))
    win_window.SYSTEM = NoWindowCalls()
    playback_log.set_clipboard = lambda text: None
    player_log.open_folder = lambda: None
    playback_log.PlaybackLog.come_forward = lambda self: None
    for module in (rca, pmp_deband, downscale, upscale):     # no kept shader names (conftest)
        setattr(module, shader_names.slot(module), None)
    # the generated shaders, mpv's compiled-shader cache, the shared presets and Your shaders: as a probe's;
    # the two display switches read off too (no shot shows them: one that does saves them on in the capture's
    # settings, as the shipped player has them)
    import probe_env
    probe_env.patch_modules(data)
    local_shell.SMTC_ENABLED = False
    local_shell.JUMPLIST_ENABLED = False
    local_shell.APP_ID = f'LuxAcris.Capture.{os.getpid()}'
    local_previews.ENABLED = False
    local_previews.CACHE = data / 'previews'
    neutral_display()
    generic_overlay()
    renderer = backend.renderer_arguments
    backend.renderer_arguments = lambda *a, **k: [*renderer(*a, **k), '--force-render=yes', '--mute=yes']
    arguments = LocalPlayerWindow.mpv_arguments
    LocalPlayerWindow.mpv_arguments = lambda self: [*arguments(self), '--ao=null']


NEUTRAL_DISPLAY = 'TV'     # what the shots call the monitor (the HDR block)
# The I overlay's display line, refresh rate and mpv build, fixed: the shot shows none of this
# machine's display (its peak, black level, calibration, refresh rate) nor its mpv build.
GENERIC_DISPLAY = f'Display: {NEUTRAL_DISPLAY} · SDR mode'
GENERIC_REFRESH = '60 Hz'
GENERIC_MPV = 'mpv: the bundled build'


SHOT_BITS = 8      # the PNGs' depth per channel, given to the player as its display's (neutral_display)


def neutral_display():
    """The display probe's real values under a neutral name: the shots never show this
    machine's monitor model or its colour profiles' file names. Its depth is the PNG's (SHOT_BITS): the
    player's Dither quantises to it, as it does on an 8-bit display, and the shot keeps that dither."""
    import dataclasses
    from luxacris import display_probe
    probe = display_probe.display_info

    def display_info(*args, **kwargs):
        info = probe(*args, **kwargs)
        if info is None:
            return None
        return dataclasses.replace(info, name=NEUTRAL_DISPLAY, device='', bits_per_color=SHOT_BITS, link_encoding=None,
                                   profile_name=info.profile_name and 'HDR profile',
                                   sdr_profile_name=info.sdr_profile_name and 'SDR profile')
    display_probe.display_info = display_info


def generic_overlay():
    """The I overlay's Display line, its refresh rate and the mpv line as GENERIC_*, whatever the player passes
    them (tests/test_capture_user_guide.py)."""
    from luxacris import display_integration, mpv_updates, picture_status
    display_integration.display_summary = lambda *args, **kwargs: GENERIC_DISPLAY
    picture_status.refresh_text = lambda *args, **kwargs: GENERIC_REFRESH
    mpv_updates.overlay_line = lambda *args, **kwargs: GENERIC_MPV


def background(window):
    """tests/conftest.background_window: off-screen, never activated."""
    if window.windowType() == Qt.WindowType.Popup:
        window.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
    else:
        window.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    window.move(-10000, -10000)


# ------------------------------------------------------------------ pixels
class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', wintypes.DWORD), ('biWidth', wintypes.LONG), ('biHeight', wintypes.LONG),
                ('biPlanes', wintypes.WORD), ('biBitCount', wintypes.WORD), ('biCompression', wintypes.DWORD),
                ('biSizeImage', wintypes.DWORD), ('biXPelsPerMeter', wintypes.LONG),
                ('biYPelsPerMeter', wintypes.LONG), ('biClrUsed', wintypes.DWORD), ('biClrImportant', wintypes.DWORD)]


def print_window(hwnd):
    """The window's client area as a QImage, via PrintWindow (never the screen)."""
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                       ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    rect = wintypes.RECT()
    user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(rect))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    header = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    dc = gdi32.CreateCompatibleDC(None)
    bitmap = gdi32.CreateDIBSection(dc, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
    old = gdi32.SelectObject(dc, bitmap)
    try:
        if not user32.PrintWindow(wintypes.HWND(hwnd), dc, PW_CLIENTONLY | PW_RENDERFULLCONTENT):
            raise RuntimeError('PrintWindow failed')
        data = ctypes.string_at(bits, width * height * 4)
    finally:
        gdi32.SelectObject(dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(dc)
    return QImage(data, width, height, width * 4, QImage.Format.Format_RGB32).copy()


def rect_in(widget, origin, ratio=1.0):
    """``widget``'s rectangle relative to the global logical point ``origin``, times ``ratio``."""
    top_left = widget.mapToGlobal(QPoint(0, 0)) - origin
    return QRect(round(top_left.x() * ratio), round(top_left.y() * ratio),
                 round(widget.width() * ratio), round(widget.height() * ratio))


def grab(widget):
    image = widget.grab().toImage()
    image.setDevicePixelRatio(1)
    return image


def badge(painter, center, number, radius=11):
    """A numbered callout: the accent with ink figures, ringed in ink so it stands off the UI."""
    painter.setPen(QPen(QColor(T.TEXT_ON_ACCENT), 2))
    painter.setBrush(QColor(T.ACCENT))
    painter.drawEllipse(center, radius, radius)
    font = QFont(T.FONT_FAMILY, 9)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(QRect(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius),
                     Qt.AlignmentFlag.AlignCenter, str(number))


def palette(image, size=256, bits=7):
    """A median-cut palette of ``image`` (every other pixel, ``bits`` bits per channel: 7 keeps a
    smooth gradient's steps apart), plus the player's own UI colours exactly."""
    shift = 8 - bits
    width, height = image.width(), image.height()
    data = bytes(image.constBits())     # Format_RGB32: B, G, R, A per pixel
    counts = {}
    for y in range(0, height, 2):
        row = data[y * width * 4:(y + 1) * width * 4]
        for i in range(0, len(row), 8):
            key = (row[i + 2] >> shift, row[i + 1] >> shift, row[i] >> shift)
            counts[key] = counts.get(key, 0) + 1
    boxes = [list(counts.items())]
    while len(boxes) < size - len(UI_COLOURS):
        def spread(box):
            return max(max(k[c] for k, _ in box) - min(k[c] for k, _ in box) for c in range(3))
        splittable = [b for b in boxes if len(b) > 1]
        if not splittable:
            break
        box = max(splittable, key=lambda b: spread(b) * sum(n for _, n in b) ** 0.5)
        boxes.remove(box)
        channel = max(range(3), key=lambda c: max(k[c] for k, _ in box) - min(k[c] for k, _ in box))
        box.sort(key=lambda item: item[0][channel])
        total, running = sum(n for _, n in box), 0
        for cut, (_, n) in enumerate(box):
            running += n
            if running >= total / 2:
                break
        cut = min(max(cut, 0), len(box) - 2) + 1
        boxes += [box[:cut], box[cut:]]
    table = []
    for box in boxes:
        total = sum(n for _, n in box)
        r, g, b = (round((sum(k[c] * n for k, n in box) / total + 0.5) * (1 << shift)) for c in range(3))
        table.append(0xFF000000 | min(r, 255) << 16 | min(g, 255) << 8 | min(b, 255))
    return table + [QColor(c).rgba() for c in UI_COLOURS]


COLOURS = 0        # true colour; a palette (palette(): the picture's colours and the UI's own) bands the sky


def save(image, path, colours=None):
    """A true-colour PNG (COLOURS 0: 380-490 KiB at 1280x720, the player's dither kept), or a
    ``colours``-colour one (nearest colour, 20-120 KiB, for drafts: it bands the gradient)."""
    colours = COLOURS if colours is None else colours
    image = image.convertToFormat(QImage.Format.Format_RGB32)
    indexed = image.convertToFormat(QImage.Format.Format_Indexed8, palette(image, colours)) if colours else image
    writer = QImageWriter(str(path), b'png')
    writer.setQuality(0)        # PNG: the strongest (lossless) compression
    if not writer.write(indexed):
        raise RuntimeError(f'{path}: {writer.errorString()}')
    print(f'{path.name}: {image.width()}x{image.height()}, {path.stat().st_size // 1024} KiB')


# ------------------------------------------------------------------ the player
class Capture:
    def __init__(self, app, data):
        from luxacris.local_app import LocalPlayerWindow
        from luxacris.local_library import Library
        self.app = app
        settings = QSettings(str(data / 'local.ini'), QSettings.Format.IniFormat)
        self.window = window = LocalPlayerWindow('', settings=settings, library=Library(data / 'library.json'))
        background(window)
        for child in window.findChildren(QWidget):
            if child.isWindow():
                background(child)
        window.show()
        background(window)     # restoreGeometry may have moved it
        self.wait(lambda: window.backend.connected, 20)
        window.resize(WIDTH, HEIGHT)
        self.settle(0.5)

    def fit_video(self):
        """Give the video area exactly WIDTH x HEIGHT (once it shows: the home
        page hides it until a file plays)."""
        window = self.window
        for _ in range(3):
            video = window.video.size()
            if (video.width(), video.height()) == (WIDTH, HEIGHT):
                break
            window.resize(window.width() + WIDTH - video.width(), window.height() + HEIGHT - video.height())
            self.settle(0.5)
        print(f'video area {window.video.width()}x{window.video.height()}, scale {window.devicePixelRatioF():g}')
        if window.devicePixelRatioF() != 1:
            raise SystemExit(f'the window is drawn at {window.devicePixelRatioF():g}x, not 1:1 (unscaled): a '
                             'rescaled frame loses the dither (set QT_SCALE_FACTOR to 1 / that)')

    def wait(self, condition, timeout=30.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if condition():
                return True
            time.sleep(0.01)
        raise RuntimeError(f'timed out; mpv log: {self.window.backend.last_log[-800:]}')

    def settle(self, seconds):
        """Run the event loop for ``seconds``."""
        until = time.monotonic() + seconds
        self.wait(lambda: time.monotonic() >= until, seconds + 5)

    def playing(self, path):
        window = self.window
        return window.loaded and bool(window.local_path) and Path(window.local_path) == Path(path)

    def pause_at(self, start):
        window = self.window
        window.request_pause()
        window.backend.command('seek', start, 'absolute+exact')
        self.wait(lambda: window.paused)
        self.settle(8)          # shaders compile, the seek's OSD fades
        window.show_text('', 0)
        self.settle(1)

    def settle_fit(self, timeout=60.0):
        """Play until Fit to this GPU has measured this chain (its row no longer reads "measuring"), so the
        shots show what it settled on; then the frame is paused again by pause_at. The clip loops meanwhile:
        after a shader compile holds the render (every start) Fit takes no reading for
        PlayerWindow.STALL_READS readings of quality_tiers.SAMPLES renders, about 21 s at 24 fps, longer than
        the clip plays after the shots' frame (CLIP_SECONDS from --start), and at its end the player pauses
        with no reading taken (tests/test_capture_user_guide.py)."""
        window = self.window

        def measured():     # the chain is loaded, and Fit to this GPU has a reading of it (or none to take)
            return (window.loaded and window.video_params and window.active_shaders
                    and 'measuring' not in window._gpu_fit_value()
                    and (window.tier_cost is not None or not window._tier_tracked()))
        deadline, held = time.monotonic() + timeout, 0
        window.backend.set('loop-file', 'inf')
        try:
            while held < 4 and time.monotonic() < deadline:     # 2 s in a row: no later change of the chain
                self.settle(0.5)
                held = held + 1 if measured() else 0
        finally:
            window.backend.set('loop-file', 'no')
        print(f'Fit to this GPU: {window._gpu_fit_value()} ({window.gpu_fit_line()})')
        if not measured():
            raise SystemExit('Fit to this GPU did not settle: the shots would show it measuring')

    def show_controls(self):
        """The bar shows only while the player is the active window, which it
        never is here: place and show it by hand (tests/test_gear_toggle.py)."""
        window = self.window
        controls = window.controls
        controls.timer.stop()
        controls.setGeometry(controls.bar_rect())
        controls.show()
        controls.state = None
        controls.sync()
        self.settle(0.5)

    def frame(self, menu=True):
        """The video area with the control bar (and the open settings menu),
        scaled to its logical size."""
        window = self.window
        video = window.video
        ratio = window.devicePixelRatioF()
        image = print_window(int(window.winId())).copy(rect_in(video, window.mapToGlobal(QPoint(0, 0)), ratio))
        painter = QPainter(image)
        origin = video.mapToGlobal(QPoint(0, 0))
        overlays = [window.controls] + ([window.settings_menu] if menu and window.settings_menu.isVisible() else [])
        for overlay in overlays:
            painter.drawImage(rect_in(overlay, origin, ratio).topLeft(), grab(overlay))
        painter.end()
        return image.scaled(video.width(), video.height(), Qt.AspectRatioMode.IgnoreAspectRatio,
                            Qt.TransformationMode.SmoothTransformation)

    def badges(self, image, widgets):
        """Numbered badges on the top right corner of the given widgets."""
        origin = self.window.video.mapToGlobal(QPoint(0, 0))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for number, widget in enumerate(widgets, 1):
            rect = rect_in(widget, origin)
            if widget is self.window.seek:
                center = QPoint(rect.left() + 40, rect.top() - 6)
            elif isinstance(widget, QLabel):   # the clocks: above their text
                center = QPoint(rect.center().x(), rect.top() - 6)
            elif widget is self.window.volume:   # the middle, clear of the handle at full volume
                center = QPoint(rect.center().x(), rect.top() + 4)
            else:
                center = QPoint(rect.right() - 4, rect.top() + 4)
            badge(painter, center, number)
        painter.end()
        return image


def link(video, path):
    """A hard link to ``video`` at ``path`` (a copy of a short clip on another drive)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(video, path)
    except OSError:
        if video.stat().st_size > 1 << 30:
            raise SystemExit(f'{video} is on another drive than {path.parent} and too big to copy: use a short clip')
        shutil.copyfile(video, path)
    return path


def series(folder, video):
    """A made-up two-season folder of links to ``video``."""
    root = folder / 'Sample Series'
    paths = []
    for season, count in ((1, 6), (2, 4)):
        for episode in range(1, count + 1):
            name = f'Sample Series S{season:02}E{episode:02}{video.suffix}'
            paths.append(link(video, root / f'Season {season}' / name))
    return root, paths


def run(capture, video, start, out, data):
    window = capture.window
    menu = window.settings_menu
    # 1. The main screen with the control bar, numbered. The file is named
    # neutrally (the I overlay shows its name).
    video = link(video, data / 'media' / f'Sample Movie{video.suffix}')
    window.open_path(video, start=start)
    capture.wait(lambda: capture.playing(video))
    capture.fit_video()
    capture.settle_fit()
    capture.pause_at(start)
    capture.show_controls()
    image = capture.badges(capture.frame(menu=False), [
        window.time, window.seek, window.total, window.mute, window.volume, window.previous_button, window.play,
        window.next_button, window.info_button, window.cc, *window.menu_block_buttons.values(),
        window.theater_button, window.fullscreen_button])
    save(image, out / 'main-window.png')

    # 2. The menus: the Subtitles block (no device names), then Post-processing.
    menu.open_block('subtitles')
    menu.show()
    capture.settle(0.5)
    save(capture.frame(), out / 'settings-menu.png')
    menu.options('post')
    capture.settle(0.5)
    bar = menu.scroll.verticalScrollBar()       # the page's foot: whole rows, no fold cue, Noise reduction
    bar.setValue(bar.maximum())                 # to Compare original
    capture.settle(0.5)
    save(capture.frame(), out / 'post-processing.png')
    menu.hide()

    # 3. The I overlay.
    window.toggle_info()
    capture.settle(3)
    save(capture.frame(menu=False), out / 'info-overlay.png')
    window.toggle_info()

    # 4. A folder playlist: the series' top page.
    root, paths = series(data / 'media', video)
    window.open_path(root)
    capture.wait(lambda: capture.playing(paths[0]))
    window.play_neighbor(1)
    capture.wait(lambda: capture.playing(paths[1]))
    capture.pause_at(start)
    capture.show_controls()
    menu.options('queue')
    menu.show()
    capture.settle(0.5)
    save(capture.frame(), out / 'playlist.png')
    menu.hide()
    window.close_file()
    capture.settle(1)


SUBTITLES = (('eng', 'Sample subtitles'), ('ger', 'Beispieluntertitel'))
CLIP_SECONDS = 20


def ffmpeg_path(given):
    for candidate in (given, ROOT / '.tools' / 'ffmpeg' / 'bin' / 'ffmpeg.exe', shutil.which('ffmpeg')):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    raise SystemExit('no ffmpeg: pass --ffmpeg')


# The sky's colours at its top, middle and horizon, and where the horizon is (rows of 1080).
SKY = ((0x16, 0x21, 0x3e), (0x7a, 0x40, 0x69), (0xf5, 0xa6, 0x5b))
GROUND, HORIZON = (0x10, 0x14, 0x1c), 760
GRAIN = 4                 # ffmpeg noise strength on 16-bit planes: below an 8-bit step, about 14 Mb/s at CRF 16


def sky(t):
    """The sky at height t (0 top, 1 horizon), 8-bit units: the quadratic through SKY at t = 0, 0.5 and 1,
    so its slope has no kink at the middle colour."""
    a, b, c = (2 * t - 1) * (t - 1), -4 * t * (t - 1), t * (2 * t - 1)
    return [a * p + b * q + c * r for p, q, r in zip(*SKY)]


def sky_png(path, width=1920, height=1080):
    """The picture as a 16-bit RGB PNG (written here: no 8-bit step on the way)."""
    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body) & 0xffffffff)
    ground = struct.pack('>HHH', *(v * 257 for v in GROUND))
    rows = []
    for y in range(height):
        pixel = ground if y >= HORIZON else struct.pack(
            '>HHH', *(min(65535, max(0, round(v * 257))) for v in sky(y / (HORIZON - 1))))
        rows.append(b'\0' + pixel * width)
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 16, 2, 0, 0, 0))
                     + chunk(b'IDAT', zlib.compress(b''.join(rows), 6)) + chunk(b'IEND', b''))


def make_clip(ffmpeg, folder):
    """The synthetic clip: 1920x1080 24 fps HEVC Main 10 (BT.709, limited range) of sky_png() with
    temporal grain (GRAIN), a 220 Hz tone (English) and two subtitle tracks (English, German),
    CLIP_SECONDS long."""
    folder.mkdir(parents=True, exist_ok=True)
    inputs, maps = [], []
    for index, (lang, text) in enumerate(SUBTITLES):
        srt = folder / f'{lang}.srt'
        srt.write_text(f'1\n00:00:00,500 --> 00:00:{CLIP_SECONDS - 1:02},000\n{text}\n', encoding='utf-8')
        inputs += ['-i', str(srt)]
        maps += ['-map', f'{index + 2}:s', f'-metadata:s:s:{index}', f'language={lang}']
    sky_png(folder / 'sky.png')
    picture = ('scale=out_color_matrix=bt709:out_range=limited,format=yuv420p16le,'
               f'noise=alls={GRAIN}:allf=t,format=yuv420p10le')
    clip = folder / 'clip.mkv'
    subprocess.run([str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-y',
                    '-loop', '1', '-framerate', '24', '-t', str(CLIP_SECONDS), '-i', str(folder / 'sky.png'),
                    '-f', 'lavfi', '-i', f'sine=f=220:d={CLIP_SECONDS}', *inputs,
                    '-map', '0:v', '-map', '1:a', *maps, '-metadata:s:a:0', 'language=eng', '-vf', picture,
                    '-c:v', 'libx265', '-preset', 'fast', '-crf', '16', '-x265-params', 'log-level=error',
                    '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709', '-color_range', 'tv',
                    '-c:a', 'aac', '-c:s', 'srt', str(clip)],
                   check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return clip


def unscaled():
    """QT_SCALE_FACTOR for 100 %: 96 / the system's DPI (set before the QApplication; the process
    made per-monitor DPI aware first, as Qt makes it, so that Windows gives the real DPI)."""
    if 'QT_SCALE_FACTOR' in os.environ:
        return
    ctypes.windll.shcore.SetProcessDpiAwareness(2)                # PROCESS_PER_MONITOR_DPI_AWARE
    os.environ['QT_SCALE_FACTOR'] = repr(96 / ctypes.windll.user32.GetDpiForSystem())


def main(argv=None):
    global COLOURS
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--clip', type=Path, help='a prepared clip in place of the synthetic one')
    parser.add_argument('--start', type=float, default=10.0, help='the frame shown (seconds)')
    parser.add_argument('--out', type=Path, default=ROOT / 'docs' / 'user-guide')
    parser.add_argument('--ffmpeg', type=Path, help='ffmpeg.exe (default: .tools, then PATH)')
    parser.add_argument('--colours', type=int, default=COLOURS,
                        help='the palette of the PNGs (default 0: true colour; a palette bands the sky)')
    parser.add_argument('--work', type=Path, help='the folder the temporary one is made in (default: TEMP)')
    args = parser.parse_args(argv)
    COLOURS = args.colours
    if args.clip is not None and tool_check.refused(args.clip):
        raise SystemExit(f'--clip {args.clip} is refused by the check of {tool_check.SWITCH}: use a clip of your own')
    args.out.mkdir(parents=True, exist_ok=True)
    if args.work is not None:
        args.work.mkdir(parents=True, exist_ok=True)
    data = Path(tempfile.mkdtemp(prefix='luxacris-guide-', dir=args.work))
    try:
        contain(data)
        clip = args.clip or make_clip(ffmpeg_path(args.ffmpeg), data / 'clip')
        from luxacris.player_ui import STYLE
        if QApplication.instance() is None:
            unscaled()
        app = QApplication.instance() or QApplication(sys.argv[:1])
        app.setStyle('Fusion')
        app.setStyleSheet(STYLE)
        capture = Capture(app, data)
        try:
            run(capture, clip.resolve(), args.start, args.out.resolve(), data)
        finally:
            capture.window.close()
            app.processEvents()
    finally:
        from luxacris import player_log
        player_log.close()          # the open log files would keep the folder
        shutil.rmtree(data, ignore_errors=True)
        if data.exists():
            print(f'left behind: {data}', file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
