# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Win32 calls the players make for their windows:

- ``set_topmost``: Always on top, through SetWindowPos (HWND_TOPMOST / HWND_NOTOPMOST,
  without moving, sizing or activating). Qt's WindowStaysOnTopHint would make the window
  again, and with it the native video surface mpv draws into (``--wid``).
- ``dark_title_bar``: DwmSetWindowAttribute(DWMWA_USE_IMMERSIVE_DARK_MODE) on a top-level
  window, so its title bar is dark like the player (attribute 20; 19 before Windows 10 20H1).
- ``keep_awake``: SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED |
  ES_DISPLAY_REQUIRED) while a video plays, ES_CONTINUOUS alone to let the display and the
  PC sleep again. The state belongs to the calling thread (the GUI thread) and ends with it.
- ``title_bar_on_screen``: a window whose title bar stands above the work area of the monitor
  it is on (DWM's extended frame bounds against GetMonitorInfo's rcWork) moves down by that
  much (SetWindowPos, without sizing or activating), unless the middle of its top edge is on a
  work area (a monitor above); a window on no monitor, a minimized one (IsIconic) and one whose
  frame covers its monitor (full screen) stay. A maximized one fills its work area.
- ``watch_front`` and ``front_changes``: which program came to the front, and when. A WinEvent hook
  (SetWinEventHook for EVENT_SYSTEM_FOREGROUND, out of context: it listens in this process and changes
  nothing) notes each new foreground window with its program: the file name of its process, or that it is
  a window of this process. The hook belongs to the thread that starts it, and Windows hands an event over
  when that thread next reads its messages (the GUI thread): a note takes the time it is handed over, and
  the program the window belongs to then ('' once it has ended). The latest ``FRONT_KEPT`` notes are kept;
  ``front_changes`` gives those between two times.

``SYSTEM`` is the one object that makes them; tests replace it (tests/conftest.py), so no
test puts a window on top of the user's desktop or holds the display awake.
"""
import ctypes
import logging
import ntpath
import os
import sys
import time
from collections import deque

log = logging.getLogger(__name__)

HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_NOOWNERZORDER = 0x0001, 0x0002, 0x0010, 0x0200
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19      # Windows 10 before 20H1
DWMWA_EXTENDED_FRAME_BOUNDS = 9             # the frame as drawn, without the invisible resize borders
MONITOR_DEFAULTTONULL = 0
SWP_NOZORDER = 0x0004
ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002
AWAKE = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
EVENT_SYSTEM_FOREGROUND = 0x0003
WINEVENT_OUTOFCONTEXT = 0x0000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PATH_CHARS = 32768                          # the longest path Windows gives, with its end
FRONT_KEPT = 32                             # the latest changes of the foreground window that are kept


class Win32:
    """The real calls (Windows only). Each returns True when Windows accepted it."""

    def __init__(self):
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT), ('rcWork', wintypes.RECT),
                        ('dwFlags', wintypes.DWORD)]
        self.MONITORINFO = MONITORINFO
        self.user32 = user32 = ctypes.WinDLL('user32', use_last_error=True)
        self.kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        user32.SetWindowPos.restype = wintypes.BOOL
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        self.kernel32.SetThreadExecutionState.argtypes = [ctypes.c_uint32]
        self.kernel32.SetThreadExecutionState.restype = ctypes.c_uint32
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.kernel32.OpenProcess.restype = wintypes.HANDLE
        self.kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                             ctypes.POINTER(wintypes.DWORD)]
        self.kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        self.kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel32.CloseHandle.restype = wintypes.BOOL
        # WinEventProc(hook, event, hwnd, idObject, idChild, thread, time)
        self.front_proc_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                                  wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
        user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, self.front_proc_type,
                                           wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
        user32.SetWinEventHook.restype = wintypes.HANDLE
        self._dwm = None
        # The windows that came to the front since watch_front: (time.monotonic() when handed over, own, name)
        self.front = deque(maxlen=FRONT_KEPT)
        self._front_proc = None             # the hook's callback once Windows granted it: kept as long as the hook

    def dwm(self):
        if self._dwm is None:
            from ctypes import wintypes
            self._dwm = ctypes.WinDLL('dwmapi')
            self._dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p,
                                                        wintypes.DWORD]
            self._dwm.DwmSetWindowAttribute.restype = ctypes.c_long
            self._dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p,
                                                        wintypes.DWORD]
            self._dwm.DwmGetWindowAttribute.restype = ctypes.c_long
        return self._dwm

    def set_topmost(self, hwnd, on):
        after = HWND_TOPMOST if on else HWND_NOTOPMOST
        return bool(self.user32.SetWindowPos(int(hwnd), after, 0, 0, 0, 0,
                                             SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER))

    def dark_title_bar(self, hwnd):
        value = ctypes.c_int(1)
        dwm = self.dwm()
        for attribute in (DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD):
            if dwm.DwmSetWindowAttribute(int(hwnd), attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                return True
        return False

    def title_bar_dark(self, hwnd):
        """Whether the window's title bar is dark (DwmGetWindowAttribute; the tests' check)."""
        value = ctypes.c_int(0)
        if self.dwm().DwmGetWindowAttribute(int(hwnd), DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(value),
                                            ctypes.sizeof(value)) != 0:
            return None
        return bool(value.value)

    def keep_awake(self, on):
        return self.kernel32.SetThreadExecutionState(AWAKE if on else ES_CONTINUOUS) != 0

    def program(self, hwnd):
        """(own, name) of the process a window belongs to: ``own`` for this process, ``name`` another
        program's file name ('' for this process, and where Windows would not say)."""
        from ctypes import wintypes
        pid = wintypes.DWORD(0)
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid():
            return True, ''
        handle = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value) if pid.value else None
        if not handle:
            return False, ''
        try:
            size = wintypes.DWORD(PATH_CHARS)
            path = ctypes.create_unicode_buffer(PATH_CHARS)
            if not self.kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                return False, ''
            return False, ntpath.basename(path.value)
        finally:
            self.kernel32.CloseHandle(handle)

    def watch_front(self):
        """Start noting each new foreground window: one hook for the process (a later call starts none), on
        the thread whose message loop then hands its events over. Where Windows refuses the hook nothing is
        noted, and the next call asks again."""
        if self._front_proc is None:
            proc = self.front_proc_type(self._front_event)
            if self.user32.SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None, proc,
                                           0, 0, WINEVENT_OUTOFCONTEXT):
                self._front_proc = proc

    def _front_event(self, hook, event, hwnd, *_):
        """The hook's callback, as Windows hands an event over: the window's program, noted at that time."""
        if hwnd:
            self.front.append((time.monotonic(),) + self.program(hwnd))

    def front_changes(self, since, until):
        return [(own, name) for at, own, name in self.front if since <= at <= until]

    def monitor(self, handle):
        """A monitor's rectangle and its work area, each (left, top, right, bottom) in physical pixels;
        None for no monitor."""
        info = self.MONITORINFO(cbSize=ctypes.sizeof(self.MONITORINFO))
        if not handle or not self.user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            return None
        return edges(info.rcMonitor), edges(info.rcWork)

    def placement(self, hwnd):
        """The window's visible frame, the monitor it is on and that monitor's work area, each (left,
        top, right, bottom) in physical pixels; None when it is on no monitor or Windows would not say."""
        from ctypes import wintypes
        screen = self.monitor(self.user32.MonitorFromWindow(int(hwnd), MONITOR_DEFAULTTONULL))
        frame = wintypes.RECT()
        if not screen or self.dwm().DwmGetWindowAttribute(int(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS,
                                                          ctypes.byref(frame), ctypes.sizeof(frame)) != 0:
            return None
        return (edges(frame),) + screen

    def on_a_work_area(self, x, y):
        """Whether the point (physical pixels) is on the work area of a monitor."""
        from ctypes import wintypes
        screen = self.monitor(self.user32.MonitorFromPoint(wintypes.POINT(x, y), MONITOR_DEFAULTTONULL))
        if not screen:
            return False
        work = screen[1]
        return work[0] <= x < work[2] and work[1] <= y < work[3]

    def move_down(self, hwnd, pixels):
        from ctypes import wintypes
        rect = wintypes.RECT()
        if not self.user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
            return False
        return bool(self.user32.SetWindowPos(int(hwnd), None, rect.left, rect.top + pixels, 0, 0,
                                             SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER))

    def title_bar_on_screen(self, hwnd):
        if self.user32.IsIconic(int(hwnd)):
            return 0            # minimized: Windows keeps it far off every screen until it is restored
        placed = self.placement(hwnd)
        if not placed:
            return 0
        frame, screen, work = placed
        if covers(frame, screen):
            return 0            # full screen: the taskbar's place is the window's own
        down = 0 if self.on_a_work_area((frame[0] + frame[2]) // 2, frame[1]) else overhang(frame, work)
        if down:
            self.move_down(hwnd, down)
        return down


SYSTEM = Win32() if sys.platform == 'win32' else None


def edges(rect):
    return rect.left, rect.top, rect.right, rect.bottom


def covers(frame, screen):
    """Whether the frame covers the whole monitor (a full-screen window)."""
    return (frame[0] <= screen[0] and frame[1] <= screen[1]
            and frame[2] >= screen[2] and frame[3] >= screen[3])


def overhang(frame, work):
    """How far the visible frame's top stands above the work area's top (the title bar partly off
    the screen or under nothing), 0 when it does not; never more than moves the frame's top onto
    the work area."""
    return max(0, work[1] - frame[1])


def set_topmost(hwnd, on):
    """Put the window ``hwnd`` above all others (or back among them); False when it could not."""
    try:
        return SYSTEM is not None and SYSTEM.set_topmost(hwnd, on)
    except Exception:          # never let a window call break the player
        log.exception('Always on top failed')
        return False


def dark_title_bar(hwnd):
    try:
        return SYSTEM is not None and SYSTEM.dark_title_bar(hwnd)
    except Exception:
        log.debug('dark title bar failed', exc_info=True)
        return False


def title_bar_on_screen(hwnd):
    """Move the window ``hwnd`` down so its title bar is on its monitor's work area: the pixels moved."""
    try:
        return SYSTEM.title_bar_on_screen(hwnd) if SYSTEM is not None else 0
    except Exception:
        log.debug('keeping the title bar on the screen failed', exc_info=True)
        return 0


def keep_awake(on):
    try:
        return SYSTEM is not None and SYSTEM.keep_awake(on)
    except Exception:
        log.exception('keeping the display awake failed')
        return False


def watch_front():
    """Start noting which program comes to the front (one hook for the process; on the GUI thread)."""
    try:
        if SYSTEM is not None:
            SYSTEM.watch_front()
    except Exception:
        log.debug('watching the foreground window failed', exc_info=True)


def front_changes(since, until):
    """The windows that came to the front from ``since`` to ``until`` (time.monotonic(), as handed over), in
    that order: (own, name) each, ``own`` for a window of this process, ``name`` another program's file name
    ('' where Windows would not say, or the program had ended). Nothing before watch_front."""
    return SYSTEM.front_changes(since, until) if SYSTEM is not None else []
