# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The preparation screen for this GPU (luxacris.prepare_screen, design 11.22) in a real, shown and
active player window: it covers the video surface, advances while the warm-up lanes compile, plays
a calibration clip beneath itself for Fit to this GPU (its pixels, read with PrintWindow, are the
screen's, not the clip's), and "Continue in the background" (a real click) hides it at once and an
opened video leaves the rest to the background lane.

Real windows take the foreground, so this runs on a hidden Win32 desktop (tests/hidden_desktop.py,
opt-in LUXACRIS_HIDDEN_DESKTOP_TESTS=1): the user's foreground never changes. Routine tests of the same
state machine with fakes: tests/test_gpu_prepare.py.
"""
import json
import os
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from conftest import FOREGROUND, ON_HIDDEN_DESKTOP  # set by the outer test only

HIDDEN_DESKTOP = os.environ.get('LUXACRIS_HIDDEN_DESKTOP_TESTS') == '1'


@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
def test_the_preparation_screen_on_hidden_desktop():
    """Runs the tests below with real windows, activation and mpv on a separate, never-shown
    desktop."""
    sys.path.insert(0, str(Path(__file__).parent))
    from hidden_desktop import run
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, LUXACRIS_FOREGROUND_TESTS='1', LUXACRIS_ON_HIDDEN_DESKTOP='1', PYTHONIOENCODING='utf-8')
    status, output = run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rs',
                          f'{Path(__file__).resolve()}::test_screen_shows_advances_and_measures',
                          f'{Path(__file__).resolve()}::test_screen_continues_in_the_background'],
                         env=env, cwd=root, timeout=540)
    assert status == 0, output[-6000:]
    assert '2 passed' in output and 'skipped' not in output, output[-3000:]


on_hidden_desktop = pytest.mark.skipif(not ON_HIDDEN_DESKTOP or not FOREGROUND,
                                       reason='Runs only on the hidden desktop (test_the_preparation_screen_on_hidden_desktop)')


def pump(ms):
    from test_gear_toggle import pump as gear_pump
    gear_pump(ms)


def wait(condition, seconds):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        pump(20)
    return condition()


def screen_point(overlay, widget):
    """Screen pixel of `widget`'s centre, through the overlay's own native window (the player's
    window has a frame: its window rect is not its client area)."""
    import ctypes
    from ctypes import wintypes
    from test_gear_toggle import user32
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    local = widget.mapTo(overlay, widget.rect().center())
    scale = overlay.devicePixelRatioF()
    point = wintypes.POINT(round(local.x() * scale), round(local.y() * scale))
    user32.ClientToScreen(wintypes.HWND(int(overlay.winId())), ctypes.byref(point))
    return point.x, point.y


def window_at(overlay, widget):
    """The native window Windows routes a click at `widget`'s centre to, and its class name."""
    import ctypes
    from ctypes import wintypes
    from test_gear_toggle import user32
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    x, y = screen_point(overlay, widget)
    hwnd = user32.WindowFromPoint(wintypes.POINT(x, y))
    name = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, name, 256)
    return int(hwnd or 0), name.value


def click(overlay, widget):
    """A real left click at `widget`, posted where Windows routes it (test_gear_toggle.native)."""
    from test_gear_toggle import MK_LBUTTON, WM_LBUTTONDOWN, WM_LBUTTONUP, native
    point = screen_point(overlay, widget)
    native(WM_LBUTTONDOWN, point, MK_LBUTTON)
    pump(60)
    native(WM_LBUTTONUP, point, 0)
    pump(150)


def on_top(overlay, widget):
    """A click at `widget` (a child of the overlay, not native) reaches the overlay's own native
    window: nothing (the video surface, mpv's window, the warm-up host) covers it."""
    from ctypes import wintypes
    from test_gear_toggle import user32
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    hwnd, name = window_at(overlay, widget)
    own = int(overlay.winId())
    while hwnd:
        if hwnd == own:
            return True
        hwnd = int(user32.GetParent(wintypes.HWND(hwnd)) or 0)
    return False


def base_share(window, overlay):
    """The share of the overlay's area that shows the screen's own background (design_tokens
    SURFACE_BASE) in the player window's pixels, read with PrintWindow (what the window shows,
    native children such as mpv's picture included; nothing is moved or grabbed from the screen)."""
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QColor
    from luxacris import design_tokens as T
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
    from capture_user_guide import print_window, rect_in
    ratio = window.devicePixelRatioF()
    image = print_window(int(window.winId())).copy(rect_in(overlay, window.mapToGlobal(QPoint(0, 0)), ratio))
    base = QColor(T.SURFACE_BASE)
    hits = total = 0
    for y in range(4, image.height() - 4, max(1, image.height() // 40)):
        for x in range(4, image.width() - 4, max(1, image.width() // 60)):
            pixel = image.pixelColor(x, y)
            total += 1
            hits += all(abs(a - b) <= 6 for a, b in ((pixel.red(), base.red()), (pixel.green(), base.green()),
                                                     (pixel.blue(), base.blue())))
    return hits / max(1, total)


def short_plan(monkeypatch):
    """The first item of each group, all on screen (the whole list: first_launch.py)."""
    from luxacris import gpu_prepare
    plan = gpu_prepare.plan

    def short(context):
        seen, items = set(), []
        for item in plan(context):
            if item.group not in seen:
                seen.add(item.group)
                items.append(item._replace(screen=True))
        return items
    monkeypatch.setattr(gpu_prepare, 'plan', short)


def launch(tmp_path, monkeypatch, calibrations=(), short=True):
    import luxacris.backend
    from luxacris import prepare_screen
    from luxacris.local_app import LocalPlayerWindow
    from luxacris.local_library import Library
    from test_gear_toggle import qapp
    qapp()
    monkeypatch.setenv('LUXACRIS_GPU_FIT_CACHE', str(tmp_path / 'gpu-fit.json'))
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    monkeypatch.setattr(prepare_screen, 'CALIBRATIONS', tuple(calibrations))
    if short:
        short_plan(monkeypatch)
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    window = LocalPlayerWindow(settings=settings, library=Library(tmp_path / 'library.json'))
    window.notes = []
    note = window.backend.note
    window.backend.note = lambda text: (window.notes.append(text), note(text))
    window.move(60, 60)
    window.resize(1280, 720)
    window.show()
    window.activateWindow()
    window.enable_rca_warmup(delay_ms=10 ** 6)
    window.enable_preparation(screen=True)
    return window


@on_hidden_desktop
def test_screen_shows_advances_and_measures(tmp_path, monkeypatch):
    from luxacris import gpu_prepare, prepare_screen
    window = launch(tmp_path, monkeypatch, calibrations=prepare_screen.CALIBRATIONS[:1])
    try:
        overlay = window.prepare_overlay
        pump(300)
        assert overlay.isVisible() and overlay.geometry() == window.stack.rect()
        assert on_top(overlay, overlay.skip_button), window_at(overlay, overlay.skip_button)
        assert not window.controls.isVisible()           # the console stays hidden behind the screen
        assert wait(lambda: window.preparation is not None and window.preparation.state == 'compiling', 40), window.notes
        prep = window.preparation
        values = set()
        assert wait(lambda: values.add(overlay.bar.value()) or overlay.step.text().startswith('Compiling '), 30)
        assert wait(lambda: values.add(overlay.bar.value()) or prep.state != 'compiling', 240), prep.step()
        # it advanced to the end of the compile (prepare_screen.COMPILED_SHARE of the bar)
        assert len(values) >= 3 and max(values) == round(1000 * prepare_screen.COMPILED_SHARE), sorted(values)
        assert prep.progress.failures == []
        # Fit to this GPU: the clip plays beneath the screen, at the full screen's size
        assert prep.state == 'measuring', (prep.state, window.notes)
        assert overlay.step.text() == 'Measuring this GPU · 1080p SDR'
        assert wait(lambda: window.loaded, 20)
        assert overlay.isVisible() and on_top(overlay, overlay.skip_button), window_at(overlay, overlay.skip_button)
        pump(500)
        # the window's pixels are the screen's, not the clip's: its text and buttons aside, the
        # page's background over the whole of the pages...
        covered = base_share(window, overlay)
        assert covered > 0.8, covered
        # ...and the capture does see the clip where nothing covers it (the check could fail)
        overlay.hide()
        pump(400)
        bare = base_share(window, overlay)
        overlay.show()
        overlay.cover()
        pump(100)
        assert bare < 0.5, (covered, bare)
        assert wait(lambda: prep.state != 'measuring', prepare_screen.CALIBRATION_S + 10), window.notes
        assert [ok for _, ok in prep.measured] == [True], window.notes
        stored = json.loads((tmp_path / 'gpu-fit.json').read_text(encoding='utf-8'))['entries']
        assert len(stored) == 1, stored            # the 1080p SDR clip's chain
        pump(300)
        assert not overlay.isVisible() and window.home_visible() and not window.loaded
        assert prep.state == gpu_prepare.DONE
        assert gpu_prepare.Record(tmp_path / 'gpu').data['state'] == gpu_prepare.DONE
    finally:
        window.close()
        pump(200)


@on_hidden_desktop
def test_screen_continues_in_the_background(tmp_path, monkeypatch):
    from luxacris import gpu_prepare, prepare_screen
    from local_fixtures import write_y4m
    video = write_y4m(tmp_path / 'video.y4m', 20)
    window = launch(tmp_path, monkeypatch, short=False)
    try:
        overlay = window.prepare_overlay
        assert wait(lambda: window.preparation is not None and window.preparation.progress.done >= 1, 120), window.notes
        prep = window.preparation
        assert overlay.isVisible() and prep.state == 'compiling'
        started = time.monotonic()
        click(overlay, overlay.skip_button)              # Continue in the background
        # at once: the lanes it stops quit in the background (a 6-lane skip waited 7.6 s before)
        assert wait(lambda: not overlay.isVisible(), 1.0)
        assert time.monotonic() - started < 1.0, time.monotonic() - started
        assert prep.state == 'background' and len(prep.lanes) <= prepare_screen.BACKGROUND_LANES
        assert gpu_prepare.Record(tmp_path / 'gpu').data['state'] == gpu_prepare.BACKGROUND
        assert window.home_visible()
        # Opening a video stops the worker. Returning home finishes its outstanding items.
        planned = {item.key for item in prep.items}
        window.open_path(str(video))
        assert wait(lambda: window.loaded, 20)
        pump(500)
        assert window.preparation is None and not prep.running and not overlay.isVisible()
        window.close_file()
        assert wait(lambda: window.home_visible(), 10)
        assert wait(lambda: gpu_prepare.Record(tmp_path / 'gpu').done == planned, 400), window.notes
        assert gpu_prepare.Record(tmp_path / 'gpu').data['state'] == gpu_prepare.BACKGROUND
    finally:
        window.close()
        pump(200)
