# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Windows native video aligned with a browser tab (Edge, Chrome, Firefox); never reparents the browser.

Only our own HWND is modified. In Edge and Chrome the tab's visible renderer HWND supplies the
physical viewport origin (including vertical tabs, zoom, DPI and browser chrome). Firefox draws
every tab in its one window, so there the page supplies it (its own place on the screen), kept
relative to that window and checked against it. An ambiguous/missing viewport is a reason to hide,
never to guess coordinates.
"""
import ctypes as C
from ctypes import wintypes as W
import math
import os
import time

from PySide6.QtCore import QObject, QTimer, Qt

from . import player_log

MINIMIZE_START = 0x0016


def trace_path():
    """The surface-state log of real sessions: overlay.log in the players' log folder
    (%LOCALAPPDATA%\\LuxAcris\\Logs, player_log.folder), kept and rotated like the players' logs
    (player_log.write_line: three files of 2 MB at most). LUXACRIS_OVERLAY_LOG moves it; tests set it
    (tests/conftest.py), so no test writes into the user's log."""
    return os.environ.get('LUXACRIS_OVERLAY_LOG') or str(player_log.folder() / 'overlay.log')


# While the shown surface only moves (the page scrolls, the browser is dragged: a new place each
# frame), its place is logged once a second at most.
SHOWN_EVERY_S = 1.0

# What the page is told where the picture found no place over it for 3 s and plays on in the player's own window
# (AttachedOverlay.unplace).
UNPLACED = 'The video could not be placed over this page, so it plays in a detached window.'

# The browsers whose window the picture follows: the class of their top-level window, and the programs that own such
# a window. The native host tells the page where the browser that started it is none of these (native_host.dispatch).
CHROMIUM = ('msedge.exe', 'chrome.exe')
FIREFOX = ('firefox.exe',)
BROWSERS = {'Chrome_WidgetWin_1': CHROMIUM, 'MozillaWindowClass': FIREFOX}
# Edge and Chrome: the browser's window changed place or size since the page's last report, and no renderer has the
# report's size: the report of the window as it is now is on its way (WindowsSurface.browser_viewport).
WAITING = 'waiting for the page'
# The page's reports kept, each for the size of the page's area it was made for (WindowsSurface.kept): the last of
# each of the most recent sizes.
KEPT_SIZES = 4


def layout(frame, viewport):
    """CSS -> physical screen rectangle and local visible region/cutouts."""
    x, y, width, height = viewport
    scale = frame['dpr']
    # Snap edges like Chromium (half up, never banker's rounding). Sizes are
    # edge differences, so video and cutouts share exactly the same pixel edges.
    px = lambda value: math.floor(value * scale + .5)
    r = frame['rect']
    left, top = px(r['x']), px(r['y'])
    w, h = px(r['x'] + r['width']) - left, px(r['y'] + r['height']) - top
    clip = (max(0, -left), max(0, -top), min(w, width-left), min(h, height-top))
    holes = [(px(a['x'])-left, px(a['y'])-top, px(a['x']+a['width'])-left,
              px(a['y']+a['height'])-top) for a in frame['holes']]
    return (x+left, y+top, w, h), clip, holes


def fits(frame, rect):
    """Edge and Chrome: whether a renderer's rectangle (left, top, width, height) has the size of the page's area the
    report was made for (to 4 physical pixels)."""
    return abs(rect[2]-frame['width']*frame['dpr']) <= 4 and abs(rect[3]-frame['height']*frame['dpr']) <= 4


def same_page(kept, frame):
    """Whether a report kept for a size stands for the page as its last report shows it: the same title (the video)
    and zoom, and the same scroll where both give one (none in full screen, where the page scrolls as it will). The
    window back at that size places the picture by such a report only; one from before the page changed (another
    video, a zoom, a scroll at another size) would put it where the page's player no longer is."""
    scrolls = kept.get('scroll'), frame.get('scroll')
    return ((kept['title'], kept['dpr']) == (frame['title'], frame['dpr'])
            and (None in scrolls or scrolls[0] == scrolls[1]))


def page_place(frame):
    """Firefox: the page's viewport in physical pixels (left, top, width, height), from its own place on the screen
    (frame['screen'], CSS pixels) and its size, snapped as layout snaps."""
    scale = frame['dpr']
    px = lambda value: math.floor(value * scale + .5)
    return px(frame['screen']['x']), px(frame['screen']['y']), px(frame['width']), px(frame['height'])


def page_fit(view, client, full):
    """Firefox: the page's viewport `view` where it fits its window's client area `client` as it is now (both left,
    top, width, height), stopped at the area's far edges; else None. A page lies inside the area (its far edges allow
    the page's whole-pixel size, as the renderer's match does), below the toolbars; at the area's top edge only in
    full screen: the window fills its monitor (`full`) and the page spans its width or its height (YouTube's full
    screen; the browser's, with a sidebar or the find bar)."""
    left, top, width, height = view
    x, y, w, h = client
    if left < x or top < y or left+width > x+w+4 or top+height > y+h+4:
        return None
    if top == y and not (full and (abs(width-w) <= 4 or abs(height-h) <= 4)):
        return None
    return left, top, min(width, x+w-left), min(height, y+h-top)


class WindowsSurface:
    def __init__(self):
        self.u = C.WinDLL('user32', use_last_error=True)
        self.g = C.WinDLL('gdi32', use_last_error=True)
        self.k = C.WinDLL('kernel32', use_last_error=True)
        self.placements = {}
        self.regions = {}
        self.browsers = {}
        # Firefox (page_viewport): the page's last report; the window's client area as last seen; the moves and size
        # changes of the window seen (each of Windows' location events of the bound window, each change a refresh
        # sees) and their count when the report before was handled; the page's place relative to the window (with
        # the window and the client area's size it was taken at); and a report not taken because the window moved
        # meanwhile (the page reads its place again: AttachedOverlay.read_again).
        self.page_report = self.page_window = None
        self.page_moves = self.page_mark = 0
        self.page_offsets = {}
        # Edge and Chrome: the reports kept for their page area's size (kept), the page's renderer (the one the last
        # report fitted) and the page's area as last seen (its renderer's rectangle).
        self.kept = []
        self.renderer = self.page_area = None
        self.stale = None
        self.binding = None
        self.binding_token = None
        self.changed = None
        self.hooks, self.hooked = [], None
        self.callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        event_proc = C.WINFUNCTYPE(None, W.HANDLE, W.DWORD, W.HWND, W.LONG, W.LONG, W.DWORD, W.DWORD)
        self.event_proc = event_proc(self.window_event)  # retained while hooks exist
        signatures = {
            'GetForegroundWindow': (W.HWND, []),
            'GetWindow': (W.HWND, [W.HWND, W.UINT]),
            'GetWindowRect': (W.BOOL, [W.HWND, C.POINTER(W.RECT)]),
            'GetClientRect': (W.BOOL, [W.HWND, C.POINTER(W.RECT)]),
            'ClientToScreen': (W.BOOL, [W.HWND, C.POINTER(W.POINT)]),
            'MonitorFromWindow': (W.HANDLE, [W.HWND, W.DWORD]),
            'GetClassNameW': (C.c_int, [W.HWND, W.LPWSTR, C.c_int]),
            'GetWindowTextW': (C.c_int, [W.HWND, W.LPWSTR, C.c_int]),
            'GetWindowThreadProcessId': (W.DWORD, [W.HWND, C.POINTER(W.DWORD)]),
            'EnumChildWindows': (W.BOOL, [W.HWND, self.callback, W.LPARAM]),
            'IsWindowVisible': (W.BOOL, [W.HWND]), 'IsIconic': (W.BOOL, [W.HWND]),
            'GetWindowLongPtrW': (C.c_ssize_t, [W.HWND, C.c_int]),
            'SetWindowLongPtrW': (C.c_ssize_t, [W.HWND, C.c_int, C.c_ssize_t]),
            'SetWindowPos': (W.BOOL, [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT]),
            'ShowWindow': (W.BOOL, [W.HWND, C.c_int]),
            'SetLayeredWindowAttributes': (W.BOOL, [W.HWND, W.DWORD, W.BYTE, W.DWORD]),
            'SetWindowRgn': (C.c_int, [W.HWND, W.HRGN, W.BOOL]),
            'SetWinEventHook': (W.HANDLE, [W.DWORD, W.DWORD, W.HMODULE, event_proc, W.DWORD, W.DWORD, W.DWORD]),
            'UnhookWinEvent': (W.BOOL, [W.HANDLE]),
        }
        for name, (result, args) in signatures.items():
            fn = getattr(self.u, name); fn.restype = result; fn.argtypes = args
        self.g.CreateRectRgn.restype = W.HRGN
        self.g.CreateRectRgn.argtypes = [C.c_int]*4
        self.g.CombineRgn.argtypes = [W.HRGN, W.HRGN, W.HRGN, C.c_int]
        self.g.DeleteObject.argtypes = [W.HANDLE]
        self.k.OpenProcess.restype = W.HANDLE
        self.k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
        self.k.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
        self.k.CloseHandle.argtypes = [W.HANDLE]
        class GUIThreadInfo(C.Structure):
            _fields_ = [('cbSize', W.DWORD), ('flags', W.DWORD),
                        ('hwndActive', W.HWND), ('hwndFocus', W.HWND), ('hwndCapture', W.HWND),
                        ('hwndMenuOwner', W.HWND), ('hwndMoveSize', W.HWND), ('hwndCaret', W.HWND),
                        ('rcCaret', W.RECT)]
        self.gui_info = GUIThreadInfo
        self.u.GetGUIThreadInfo.argtypes = [W.DWORD, C.POINTER(GUIThreadInfo)]
        self.u.GetGUIThreadInfo.restype = W.BOOL
        class MonitorInfo(C.Structure):
            _fields_ = [('cbSize', W.DWORD), ('rcMonitor', W.RECT), ('rcWork', W.RECT), ('dwFlags', W.DWORD)]
        self.monitor_info = MonitorInfo
        self.u.GetMonitorInfoW.argtypes = [W.HANDLE, C.POINTER(MonitorInfo)]
        self.u.GetMonitorInfoW.restype = W.BOOL

    def text(self, hwnd, kind='GetWindowTextW'):
        value = C.create_unicode_buffer(1024)
        getattr(self.u, kind)(hwnd, value, len(value))
        return value.value

    def viewport(self, frame):
        found = self.find_viewport(frame)
        self.watch(self.binding[1] if self.binding else None)
        return found

    def find_viewport(self, frame):
        token = frame.get('windowToken', 'legacy')
        if token != self.binding_token:
            self.binding_token, self.binding = token, None
            self.kept, self.renderer = [], None
        # Bind while the owning browser is foreground, including extraction time.
        # Afterwards validate that HWND independently of the foreground window.
        if self.binding:
            hwnd, process_id = self.binding
            pid = W.DWORD()
            self.u.GetWindowThreadProcessId(hwnd, C.byref(pid))
            if pid.value != process_id:
                self.binding = None
                return None
            return self.browser_viewport(hwnd, frame)
        if not frame.get('focused', True):
            return None
        hwnd = self.u.GetForegroundWindow()
        found = self.browser_viewport(hwnd, frame)
        if found and found[1] is not None:
            pid = W.DWORD()
            self.u.GetWindowThreadProcessId(hwnd, C.byref(pid))
            self.binding = hwnd, pid.value
        return found

    def watch(self, process_id):
        """Follow the bound browser's activation, minimize and moves immediately.

        Polling alone leaves the video behind a newly activated browser, or
        floating over its minimize animation, until the next tick. Out-of-context
        hooks are delivered through this thread's Qt message loop.
        """
        if process_id == self.hooked:
            return
        for hook in self.hooks:
            self.u.UnhookWinEvent(hook)
        self.hooks, self.hooked = [], process_id
        if process_id:
            # EVENT_SYSTEM_FOREGROUND..MINIMIZEEND, and EVENT_OBJECT_LOCATIONCHANGE.
            for first, last in ((0x0003, 0x0017), (0x800B, 0x800B)):
                hook = self.u.SetWinEventHook(first, last, None, self.event_proc, process_id, 0, 0)
                if hook:
                    self.hooks.append(hook)

    def window_event(self, _hook, event, hwnd, object_id, _child, _thread, _time):
        # Menus report their own popup HWND; everything else must be the bound
        # top-level window itself (OBJID_WINDOW), not carets or child renderers.
        menu = 0x0004 <= event <= 0x0007
        if event == 0x800B and self.binding and hwnd == self.binding[0] and object_id == 0:
            self.page_moves += 1          # also a move undone before the next refresh sees the window
        if self.changed and self.binding and (menu or (hwnd == self.binding[0] and object_id == 0)):
            self.changed(event)

    def browser_viewport(self, hwnd, frame):
        if not hwnd or self.u.IsIconic(hwnd) or not self.u.IsWindowVisible(hwnd):
            return None
        browser = BROWSERS.get(self.text(hwnd, 'GetClassNameW'))
        if browser is None:
            return None
        # The active tab (not window focus) is checked in the extension worker.
        title_matches = self.text(hwnd).startswith(frame['title'])
        pid = W.DWORD()
        thread = self.u.GetWindowThreadProcessId(hwnd, C.byref(pid))
        info = self.gui_info(); info.cbSize = C.sizeof(info)
        if hwnd == self.u.GetForegroundWindow() and self.u.GetGUIThreadInfo(thread, C.byref(info)) and info.flags & (4 | 8 | 16):
            return None  # Browser/system context menus must remain unobstructed.
        # The executable of a live (window, process) pair cannot change; avoid
        # opening a process handle on every 33 ms tick.
        if (hwnd, pid.value) not in self.browsers:
            if len(self.browsers) > 64:
                self.browsers.clear()
            self.browsers[hwnd, pid.value] = self.program(pid.value)
        if self.browsers[hwnd, pid.value] not in browser or not title_matches:
            return None
        if browser is FIREFOX:
            return self.page_viewport(hwnd, frame)
        # Each change of the window seen (a refresh's, or Windows' location event: watch) and the count when the page's
        # report came, as Firefox's (page_viewport).
        seen = hwnd, self.window_rect(hwnd)
        if self.page_window != seen:
            self.page_window = seen
            self.page_moves += 1
        if frame is not self.page_report:
            self.page_report, self.page_mark = frame, self.page_moves
        renderers = {}
        @self.callback
        def visit(child, _):
            if self.u.IsWindowVisible(child) and self.text(child, 'GetClassNameW') == 'Chrome_RenderWidgetHostHWND':
                r = W.RECT()
                if self.u.GetWindowRect(child, C.byref(r)):
                    renderers[child] = r.left, r.top, r.right-r.left, r.bottom-r.top
            return True
        self.u.EnumChildWindows(hwnd, visit, 0)
        candidates = [child for child, rect in renderers.items() if fits(frame, rect)]
        if len(candidates) == 1:
            self.renderer = candidates[0]
            self.page_area = renderers[self.renderer]
            self.kept = [frame, *(f for f in self.kept if not fits(f, self.page_area))][:KEPT_SIZES]
            return hwnd, self.page_area
        # The page's renderer at the size of a report kept (the window back from full screen, or at a size it had):
        # that report's place, until the page's report of the window as it is now comes.
        self.page_area = renderers.get(self.renderer)
        kept = next((f for f in self.kept if fits(f, self.page_area) and same_page(f, frame)), None) \
            if self.page_area and not candidates else None
        if kept is not None:
            return hwnd, self.page_area, kept
        return hwnd, WAITING if not candidates and self.page_mark != self.page_moves else None

    def page_viewport(self, hwnd, frame):
        """Firefox, as browser_viewport: (hwnd, the page's viewport) where its place fits the window now,
        (hwnd, None) where it does not (or the page gives none), None while no place has been taken for the window as
        it is (a passing state, as a moment without focus).

        A report's place on the screen (page_place) is taken only where the window has not moved or changed size since
        the report before it was handled: the page reads each report after the reply to the one before, so a report
        read where the window was, before a move or a resize, also one undone since, is not taken. Every move is
        counted: each of Windows' location events of the bound window (watch), and each change of the client area a
        refresh sees. One not taken is `stale`, and the page reads its place again (its next report comes then). The
        place is kept relative to the window, which a drag moves without an event in the page, until the client area's
        size changes; it is checked against the window at each refresh."""
        r, origin = W.RECT(), W.POINT()
        if not self.u.GetClientRect(hwnd, C.byref(r)) or not self.u.ClientToScreen(hwnd, C.byref(origin)):
            return None
        if 'screen' not in frame:
            return hwnd, None
        client = origin.x, origin.y, r.right, r.bottom
        if self.page_window != (hwnd, client):
            self.page_window = hwnd, client
            self.page_moves += 1
        if frame is not self.page_report:
            still = self.page_mark == self.page_moves
            self.page_report, self.page_mark = frame, self.page_moves
            self.stale = None if still else frame
            if still:
                left, top, width, height = page_place(frame)
                key = hwnd, client[2:]
                self.page_offsets.pop(key, None)
                self.page_offsets[key] = left-client[0], top-client[1], width, height, frame
                while len(self.page_offsets) > KEPT_SIZES:
                    self.page_offsets.pop(next(iter(self.page_offsets)))
        kept = self.page_offsets.get((hwnd, client[2:]))
        if not kept:
            return None
        x, y, width, height, taken = kept
        view = page_fit((client[0]+x, client[1]+y, width, height), client, self.fills_monitor(hwnd))
        if view is None or page_place(frame)[2:] == (width, height):
            return hwnd, view
        # The window back at a size a place was taken at (out of full screen): the report it was taken from lays the
        # picture out until one of this size comes, where it stands for the page as it is (same_page).
        return (hwnd, view, taken) if same_page(taken, frame) else None

    def fills_monitor(self, hwnd):
        """Whether the window covers its monitor exactly (full screen; a maximized window reaches past it)."""
        monitor = self.monitor_info(); monitor.cbSize = C.sizeof(monitor)
        if not self.u.GetMonitorInfoW(self.u.MonitorFromWindow(hwnd, 2), C.byref(monitor)):  # MONITOR_DEFAULTTONEAREST
            return False
        m = monitor.rcMonitor
        return self.window_rect(hwnd) == (m.left, m.top, m.right, m.bottom)

    def program(self, process_id):
        """The file name of a process's program, in lower case ('' where it cannot be read)."""
        handle = self.k.OpenProcess(0x1000, False, process_id)
        if not handle:
            return ''
        try:
            path, size = C.create_unicode_buffer(32768), W.DWORD(32768)
            if not self.k.QueryFullProcessImageNameW(handle, 0, path, C.byref(size)):
                return ''
            return os.path.basename(path.value).lower()
        finally:
            self.k.CloseHandle(handle)

    def conceal(self, hwnd):
        # An empty region keeps the normal framed window invisible while Qt
        # restores its children and styles change; place() sets the real one.
        self.regions.pop(hwnd, None)
        region = self.g.CreateRectRgn(0, 0, 0, 0)
        if not self.u.SetWindowRgn(hwnd, region, False):
            self.g.DeleteObject(region)

    def enter(self, hwnd):
        old = (self.u.GetWindowLongPtrW(hwnd, -16), self.u.GetWindowLongPtrW(hwnd, -20))
        # Remove frame; layered + transparent passes input to the browser, while
        # NOACTIVATE and TOOLWINDOW keep this out of focus and Alt-Tab.
        self.u.SetWindowLongPtrW(hwnd, -16, old[0] & ~0x00CF0000)
        self.u.SetWindowLongPtrW(hwnd, -20, (old[1] & ~0x40000) | 0x80000 | 0x20 | 0x08000000 | 0x80)
        if not self.u.SetLayeredWindowAttributes(hwnd, 0, 255, 2):
            self.leave(hwnd, old)
            raise OSError('Windows could not create the attached video surface.')
        self.u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)  # frame change, no move/size/activation/z-order
        return old

    def hide(self, hwnd):
        self.u.ShowWindow(hwnd, 0)

    def place(self, hwnd, geometry, clip, holes, browser_hwnd):
        # Insert directly above the owning browser in normal desktop Z order.
        # Other windows can cover it; a side-by-side browser stays visible.
        above = self.u.GetWindow(browser_hwnd, 3)  # GW_HWNDPREV
        if above == hwnd:
            above = self.u.GetWindow(hwnd, 3)
        if above and self.u.GetWindowLongPtrW(above, -20) & 0x8:
            # HWND_TOP: this non-topmost surface goes above normal windows and
            # stays below topmost UI. HWND_NOTOPMOST would not move it at all
            # (a no-op for a window that is already non-topmost).
            above = 0
        shape = (clip, tuple(holes))
        if self.regions.get(hwnd) != shape:
            # Only a changed clip needs a new region; a z-order-only update
            # must not force a region redraw.
            self.clip(hwnd, shape)
        # Qt can resize this HWND itself (WM_DPICHANGED when the browser moves
        # between monitors with different scaling), so compare the real rect
        # with the one our last placement produced (Windows may clamp sizes).
        key = (tuple(geometry), above)
        shown = self.u.IsWindowVisible(hwnd)
        # The key alone misses a click on the browser: Windows raises it over
        # this surface while the insert-after target stays HWND_NOTOPMOST.
        if self.placements.get(hwnd) == (key, self.window_rect(hwnd)) and shown and self.stacked(hwnd, browser_hwnd):
            return
        if not self.u.SetWindowPos(hwnd, W.HWND(above or 0), *geometry, 0x10 | 0x40 | 0x200):
            raise OSError('Windows could not position the attached video surface.')
        self.placements[hwnd] = (key, self.window_rect(hwnd))
        if not shown:
            # A paused mpv presents no new frame, so a re-shown surface stayed
            # black. Re-applying the region while visible makes mpv redraw
            # (a plain RedrawWindow does not reach its swapchain).
            self.clip(hwnd, shape)

    def stacked(self, hwnd, browser_hwnd):
        """Whether this surface is the first visible window above the browser.

        The browser's own popups (menus, bubbles) are owned by it and stay above
        both, so they do not count as covering the video."""
        above = self.u.GetWindow(browser_hwnd, 3)  # GW_HWNDPREV
        for _ in range(256):
            if not above or above == hwnd:
                break
            if self.u.IsWindowVisible(above) and self.u.GetWindow(above, 4) != browser_hwnd:  # GW_OWNER
                return False
            above = self.u.GetWindow(above, 3)
        return above == hwnd

    def clip(self, hwnd, shape):
        clip, holes = shape
        region = self.g.CreateRectRgn(*clip)
        try:
            for hole in holes:
                part = self.g.CreateRectRgn(*hole)
                self.g.CombineRgn(region, region, part, 4)  # RGN_DIFF
                self.g.DeleteObject(part)
            if not self.u.SetWindowRgn(hwnd, region, True):
                raise OSError('Windows could not clip the attached video surface.')
            region = None  # Windows now owns this HRGN.
        finally:
            if region:
                self.g.DeleteObject(region)
        self.regions[hwnd] = shape

    def inside(self, hwnd):
        """Whether this surface lies within the page's area as last seen (browser_viewport: its renderer)."""
        mine, area = self.window_rect(hwnd), self.page_area
        return bool(mine and area) and area[0] <= mine[0] and area[1] <= mine[1] and mine[2] <= area[0]+area[2] \
            and mine[3] <= area[1]+area[3]

    def window_rect(self, hwnd):
        r = W.RECT()
        return (r.left, r.top, r.right, r.bottom) if self.u.GetWindowRect(hwnd, C.byref(r)) else None

    def leave(self, hwnd, old):
        self.watch(None)
        self.placements.pop(hwnd, None)
        self.regions.pop(hwnd, None)
        self.hide(hwnd)
        self.u.SetWindowRgn(hwnd, None, True)
        # Qt has already hidden the player. The saved normal-window style may
        # contain WS_VISIBLE; restoring that bit resurrects a blank framed HWND
        # while Qt still considers it hidden (so another QWidget.hide is a no-op).
        # Only an explicit later QWidget.show may make the detached player visible.
        self.u.SetWindowLongPtrW(hwnd, -16, old[0] & ~0x10000000)
        self.u.SetWindowLongPtrW(hwnd, -20, old[1])
        self.u.SetWindowPos(hwnd, W.HWND(-2), 0, 0, 0, 0, 0x33 | 0x80)  # SWP_HIDEWINDOW


class AttachedOverlay(QObject):
    def __init__(self, player, surface=None, clock=time.monotonic):
        super().__init__(player)
        self.player = player
        self.surface = surface if surface is not None else (WindowsSurface() if os.name == 'nt' else None)
        self.clock = clock
        self.mode = 'detached'
        self.frame = None
        self.error = ''
        self.visible = False
        # Placed over the page since the attach or the last new source: until then the window sits where the
        # detached one was, maybe on another display (PlayerWindow.picture_placed)
        self.placed = False
        self.last_seen = 0
        self.missing_since = None
        self.recovery_paused = None
        self.refreshing = False
        # The page's note where the picture found no place over it and plays on in the own window (unplace): its
        # count and text, which the player's status carries (browser_bridge), each shown once.
        self.unplaced = None
        self.traced = None
        self.traced_at = float('-inf')
        self.trace_pending = None
        # Tracking only runs while attached; a detached/hidden player must not
        # wake the GUI thread 30 times per second.
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.refresh)
        if self.surface is not None:
            self.surface.changed = self.window_changed

    def attach(self):
        if self.mode == 'attached':
            return
        if not self.surface:
            raise ValueError('Attached playback currently requires Windows and Edge, Chrome or Firefox.')
        p = self.player
        self.saved_geometry = p.saveGeometry()
        self.saved_minimum = p.minimumSize()
        p.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        held = p.browser_refresh.held
        p.cancel_switch_hold()
        self.mode = 'attached'
        p.location_changed()
        p.exit_fullscreen()
        if p.isMaximized() or p.isMinimized():
            p.showNormal()
        p.setMinimumSize(1, 1)
        p.video.setMinimumSize(1, 1)
        p.settings_menu.hide(); p.controls.hide(); p.source_dialog.hide(); p.advanced.hide()
        # Errors reach the browser through the bridge state. An in-window banner
        # would sit over the page, click-through, and push the video off its rect.
        p.error_banner.hide()
        p.notice_banner.hide()      # a newer release waits for the window (release_check)
        p.message_banner.hide()
        p.settings_banner.hide()    # the page's note says it (browser_bridge)
        self.hwnd = int(p.winId())
        # Never flash the framed window (or its borderless form) at its normal
        # position between show and the first hide.
        self.surface.conceal(self.hwnd)
        # Release hides the Qt window. Restore its child visibility before
        # switching native styles; otherwise a subsequent handoff can be black.
        p.show()
        try:
            self.styles = self.surface.enter(self.hwnd)
        except Exception:
            self.mode = 'detached'
            self._restore_window()      # enter left the window hidden: the detached window comes back whole
            p.location_changed()
            raise
        finally:
            if held:       # the same renderer carries the viewer's playback into its new location
                p.set_playback_pause(p.viewer_paused)
        self.reset()
        self.hide("hidden: attaching")
        self.timer.start()

    def reset(self):
        self.frame = None
        self.placed = False
        self.last_seen = self.clock()
        self.error = ''
        self.recovery_paused = None
        self.missing_since = None
        if self.mode == 'attached':
            self.hide("hidden: reset (new source or attach)")

    def detach(self, show=True):
        if self.mode != 'attached':
            return
        self.timer.stop()
        self.player.hide()
        self.surface.leave(self.hwnd, self.styles)
        self.mode = 'detached'
        self.visible = False
        p = self.player
        if show and self.recovery_paused is not None:
            p.backend.set('pause', self.recovery_paused)
        self.error = ''
        self.recovery_paused = None
        self._restore_window()
        p.location_changed()
        if show:
            p.show()

    def _restore_window(self):
        """The detached window as attach found it, hidden (Qt's state matches the native one), its settings
        Warning on its banner again."""
        p = self.player
        p.hide()
        p.setMinimumSize(self.saved_minimum)
        p.video.setMinimumSize(320, 180)
        p.restoreGeometry(self.saved_geometry)
        p.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        p.show_settings_unsaved()

    def update(self, frame):
        if self.mode != 'attached' or self.error:
            return
        self.frame = frame
        self.last_seen = self.clock()
        self.refresh()

    def hide(self, reason='hidden'):
        self.surface.hide(self.hwnd)
        self.visible = False
        self.trace(reason)

    def trace(self, state, moving=False):
        """One line per surface state change, for diagnosing real sessions. ``moving``: the shown
        surface only moved; such lines come once a second at most (SHOWN_EVERY_S), and the last
        place held back is written before the next state's line."""
        if state == self.traced:
            return
        now = self.clock()
        if moving and now - self.traced_at < SHOWN_EVERY_S:
            self.trace_pending = state
            return
        if self.trace_pending is not None and not moving:
            player_log.write_line(trace_path(), self.trace_pending)
        self.trace_pending = None
        self.traced, self.traced_at = state, now
        player_log.write_line(trace_path(), state)

    def fail(self, message, *, log_reason=None):
        self.hide(f"hidden: failed ({log_reason or message})")
        if not self.error:
            self.recovery_paused = self.player.viewer_paused
            self.player.backend.set('pause', True)
            self.error = message + ' Browser playback will resume; you can also choose Detached window.'

    def unplace(self):
        """No place over the page for over 3 s (a browser window with no one renderer of the page's size, a Firefox
        page whose place does not fit its window): the same playback goes on in the player's own window, as Detached
        window would, and the page is told why (UNPLACED, once)."""
        self.trace('hidden: no place over the page for over 3s; playing detached')
        self.detach()
        self.unplaced = ((self.unplaced[0] if self.unplaced else 0) + 1, UNPLACED)

    def window_changed(self, event):
        if self.mode != 'attached':
            return
        if event == MINIMIZE_START:
            self.hide('hidden: minimize')  # Before the animation; IsIconic is only seen afterwards.
        else:
            if event != 0x800B:
                self.trace(f'window event {event:#06x}')
            self.refresh()

    def refresh(self):
        if self.mode != 'attached' or self.refreshing:
            return
        self.refreshing = True
        try:
            self.track()
        finally:
            self.refreshing = False

    def track(self):
        now = self.clock()
        if self.error:
            return    # fail() already hid the surface and recorded the reason
        if now-self.last_seen > 2:
            self.hide('hidden: no frame from the page for over 2s')
            # A hidden tab's timers are throttled to about once a minute (or
            # frozen by sleeping tabs), so its silence is not lost contact.
            # Closing the tab is reported separately by the extension worker.
            hidden_tab = self.frame is not None and not self.frame['visible']
            if not hidden_tab and now-self.last_seen > 10:
                self.fail('Lost contact with the YouTube tab.')
            return
        if not self.frame or not self.frame['visible']:
            self.hide('hidden: page reports not visible'); self.missing_since = None
            return
        found = self.surface.viewport(self.frame)
        if not found:
            self.hide('hidden: browser viewport not found (unfocused, menu mode or title mismatch)')
            self.missing_since = None
            # Switching applications is normal. Only a browser-focused heartbeat
            # continually unable to locate a viewport warrants recovery.
            return
        # The viewport, and the report it was found for where it is not the page's last (a report kept for the page's
        # area at this size: WindowsSurface.kept).
        browser_hwnd, viewport, *kept = found
        # The window changed (a resize, full screen) and the page's report of it is on its way: the playing picture
        # stays as it is, where it lies within the page's area, rather than leaving the page's black for a frame or two.
        if viewport is WAITING and self.player.loaded and self.surface.inside(self.hwnd):
            return
        if viewport in (None, WAITING):
            self.hide('hidden: ambiguous renderer window')
            if self.missing_since is None:
                self.missing_since = now
            elif now-self.missing_since > 3:
                self.unplace()
            return
        self.missing_since = None
        if not self.player.loaded:
            self.hide('hidden: player loading')
            return
        geometry, clip, holes = layout(kept[0] if kept else self.frame, viewport)
        if geometry[2] < 2 or geometry[3] < 2 or clip[2] <= clip[0] or clip[3] <= clip[1]:
            self.hide('hidden: clipped away')
            return
        if self.player.error_banner.isVisible():
            self.player.error_banner.hide()
        for banner in (self.player.notice_banner, self.player.message_banner):
            if banner.isVisible():
                banner.hide()
        try:
            self.surface.place(self.hwnd, geometry, clip, holes, browser_hwnd)
            moving = self.visible
            if not self.visible:
                # shown again: Fit to this GPU counts the frames rendered from now (design 11.20)
                again = getattr(self.player, '_tier_rendering_again', None)
                if again is not None:
                    again()
            self.visible = True
            self.trace(f'shown {geometry} clip={clip} holes={holes}', moving=moving)
            if not self.placed:
                self.placed = True
                self.player._screen_changed()   # the picture is on this display now (local_hdr's switch reads it)
        except OSError as exc:
            self.fail(str(exc), log_reason=self.player.journal.text(str(exc), "Could not place the video window."))

    @property
    def read_again(self):
        """Whether the page should read its place again: Firefox's last report was not taken (WindowsSurface.stale)."""
        return self.frame is not None and self.surface is not None and self.surface.stale is self.frame

    def close(self):
        self.timer.stop()
        if self.mode == 'attached':
            self.detach(False)
