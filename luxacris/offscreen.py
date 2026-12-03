# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Windows kept off the user's desktop: off-screen, shown without activation, never given focus.

The package check's windows (luxacris.package_check) and the tests' (tests/conftest.py,
background_window) use it, so automated runs never come to the foreground or cover the screen
(docs/dev/testing.md)."""
import functools
import os

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QWindow
from PySide6.QtWidgets import QDialog, QMessageBox, QWidget

POSITION = (-10000, -10000)
SWEEP_MS = 200          # how often the package check looks for a window made outside Qt (Keeper.sweep)
# mpv skips rendering a window that is off-screen or covered unless told to; and it plays muted.
MPV_ARGUMENTS = ('--force-render=yes', '--mute=yes')


def park(window):
    """`window` (a top-level widget not shown yet) goes off-screen and shows without activation. A popup
    becomes a frameless tool window: Qt activates popups on Windows even off-screen. Any other window
    takes no focus."""
    if window.windowType() == Qt.WindowType.Popup:
        window.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
    else:
        window.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    window.move(*POSITION)


def park_all(window):
    """park `window` and every top-level window it holds (dialogs, detached overlays)."""
    park(window)
    for child in window.findChildren(QWidget):
        if child.isWindow():
            park(child)


def on_screen(window):
    """True when any part of `window`'s frame (a QWidget's or a QWindow's) lies on a screen."""
    frame = window.frameGeometry()
    return any(screen.geometry().intersects(frame) for screen in QGuiApplication.screens())


def _bare(window):
    """A top-level QWindow of its own, not the native window of a QWidget (Qt's QWidgetWindow), which the
    widget's own events cover."""
    return (isinstance(window, QWindow) and window.parent() is None
            and window.metaObject().className() != 'QWidgetWindow')


# ------------------------------------------------------------------ windows made outside Qt (Win32)
@functools.cache
def _user32():
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM),
                                   wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
    user32.MonitorFromRect.restype = wintypes.HMONITOR
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.InternalGetWindowText.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, wintypes.UINT]
    return user32


def processes():
    """{process id: its parent's id} of every process (a Toolhelp snapshot); {} where there is none."""
    if os.name != 'nt':
        return {}
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
                    ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wintypes.DWORD),
                    ('cntThreads', wintypes.DWORD), ('th32ParentProcessID', wintypes.DWORD),
                    ('pcPriClassBase', ctypes.c_long), ('dwFlags', wintypes.DWORD),
                    ('szExeFile', ctypes.c_wchar * 260)]
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)        # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return {}
    found = {}
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            found[entry.th32ProcessID] = entry.th32ParentProcessID
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


@functools.cache
def _kernel32():
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel32


def started(pid):
    """When process ``pid`` started (100-ns ticks), or None where Windows does not say (it ended, or may not be
    read)."""
    if os.name != 'nt':
        return None
    import ctypes
    from ctypes import wintypes
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return None
        return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


def family(pid, parents=None, start=started):
    """``pid`` and every process it started, theirs included (``parents``: processes(); ``start``: a process's
    start time, None where unknown). A process counts only if it started after the parent it names: Windows
    gives the id of a process that ended to a new one, and a process keeps naming its ended parent, so an older
    process (the shell, an app it started) would otherwise pass for a child of the new one. A process whose
    parent Windows no longer knows (ended, no handle to it left) no longer counts, nor anything it started."""
    parents = processes() if parents is None else parents
    times = {}

    def when(process):
        if process not in times:
            times[process] = start(process)
        return times[process]
    found, todo = {pid}, [pid]
    while todo:
        parent = todo.pop()
        for child, of in parents.items():
            if of == parent and child not in found and child != of:
                if when(child) is None or when(parent) is None or when(child) < when(parent):
                    continue
                found.add(child)
                todo.append(child)
    return found


def windows_on_screen(pids):
    """The visible top-level windows of the processes ``pids`` whose frame lies on a monitor, as
    {'hwnd', 'pid', 'class', 'title'}: what Windows shows, whoever made them (Qt or Win32)."""
    if os.name != 'nt':
        return []
    import ctypes
    from ctypes import wintypes
    user32 = _user32()
    found = []

    def one(hwnd, _lparam):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids or not user32.IsWindowVisible(hwnd):
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)) or not user32.MonitorFromRect(ctypes.byref(rect), 0):
            return True                 # MONITOR_DEFAULTTONULL: on no monitor
        name, title = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, name, 256)
        user32.InternalGetWindowText(hwnd, title, 256)   # sends no message: a hung window cannot stop it
        found.append({'hwnd': int(hwnd), 'pid': pid.value, 'class': name.value, 'title': title.value})
        return True
    user32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(one), 0)
    return found


def move_off_screen(hwnd):
    """Put a Win32 window at POSITION without activating it, its size and place in the stack kept. A window of
    another thread is moved by that thread (SWP_ASYNCWINDOWPOS): a hung one cannot stop the caller."""
    if os.name == 'nt':
        # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER | SWP_ASYNCWINDOWPOS
        _user32().SetWindowPos(hwnd, None, *POSITION, 0, 0, 0x0001 | 0x0004 | 0x0010 | 0x0200 | 0x4000)


class Keeper(QObject):
    """Installed on the application: every top-level Qt window shown while it is installed (a widget's, or a
    bare QWindow) is shown without activation and without focus, and is put back off-screen when it is shown
    or moved onto a screen. Qt sends the Show event before Windows shows the window, so it never appears on
    the desktop. A modal window (a dialog waiting for an answer nobody off-screen can give) is closed at once
    (a dialog rejected). A window made outside Qt (through Win32, by this process or one it started) sends
    Qt no event: with ``sweep_ms`` the keeper looks every so often for any window of those processes that
    shows on a screen, puts it off-screen without activating it and records it (sweep); it has been seen on
    the desktop by then. Windows' own boxes: package_check.quiet_system_errors.

    `shown`: the class names of the windows shown, in order; `moved`: how often a window was put back;
    `popups`: the popups shown (a popup activates itself even off-screen: seen, not prevented); `dialogs`:
    the modal windows closed, {'window', 'title', 'text'}; `strays`: the windows the sweep found on a screen,
    {'class', 'title', 'process'} (the process: 'this' or 'started')."""

    def __init__(self, app, sweep_ms=None):
        super().__init__(app)
        self.shown, self.popups, self.dialogs, self.strays, self.moved = [], [], [], [], 0
        self._swept = set()
        app.installEventFilter(self)
        self._timer = None
        if sweep_ms:
            self._timer = QTimer(self)
            self._timer.timeout.connect(self.sweep)
            self._timer.start(sweep_ms)

    def record(self):
        """What it saw, for a report."""
        return {'windows': list(self.shown), 'windows_moved_back': self.moved, 'popups': list(self.popups),
                'dialogs': list(self.dialogs), 'stray_windows': list(self.strays)}

    def sweep(self):
        """Every window of this process or one it started that shows on a screen: put off-screen without
        activation, and recorded once in `strays`. A Qt window moved onto a screen may be found here before Qt
        puts it back: it was on the desktop, so it is recorded too. Runs while the event loop runs."""
        me = os.getpid()
        for window in windows_on_screen(family(me)):
            move_off_screen(window['hwnd'])
            if window['hwnd'] not in self._swept:
                self._swept.add(window['hwnd'])
                self.strays.append({'class': window['class'], 'title': window['title'],
                                    'process': 'this' if window['pid'] == me else 'started'})

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in (QEvent.Type.Show, QEvent.Type.Move) and _bare(watched):
            if kind == QEvent.Type.Show:
                name = type(watched).__name__
                self.shown.append(name)
                watched.setProperty('_q_showWithoutActivating', True)
                if watched.type() == Qt.WindowType.Popup:
                    self.popups.append(name)
                else:
                    watched.setFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
                if watched.modality() != Qt.WindowModality.NonModal:
                    self.dialogs.append({'window': name, 'title': watched.title(), 'text': ''})
                    QTimer.singleShot(0, watched.close)
            if on_screen(watched):
                self.moved += 1
                watched.setPosition(*POSITION)
            return False
        if kind in (QEvent.Type.Show, QEvent.Type.Move) and isinstance(watched, QWidget) and watched.isWindow():
            if kind == QEvent.Type.Show:
                name = type(watched).__name__
                self.shown.append(name)
                watched.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
                handle = watched.windowHandle()
                if watched.windowType() == Qt.WindowType.Popup:
                    self.popups.append(name)
                elif handle is not None:
                    handle.setProperty('_q_showWithoutActivating', True)
                    handle.setFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
                if watched.isModal():
                    text = watched.text() if isinstance(watched, QMessageBox) else ''
                    self.dialogs.append({'window': name, 'title': watched.windowTitle(), 'text': text})
                    QTimer.singleShot(0, watched.reject if isinstance(watched, QDialog) else watched.close)
            if on_screen(watched):
                self.moved += 1
                watched.move(*POSITION)
        return False

    def remove(self):
        if self._timer is not None:
            self._timer.stop()
        self.parent().removeEventFilter(self)
