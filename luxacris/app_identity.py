# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The two players' taskbar identity: their AppUserModelIDs and, for runs from source,
the window's relaunch command, name and icon.

Both players run in the same executable (luxacris-core.exe, or python from source), so each
sets an explicit AppUserModelID: its windows group under their own taskbar button, with
their own pins and jump list. The installed build's Start-menu shortcuts carry the same
IDs (installer/luxacris.iss), which gives a pinned button its launcher, name and icon.

Run from source there is no such shortcut, and a pinned button would start python.exe.
The window's relaunch properties (PKEY_AppUserModel_RelaunchCommand,
RelaunchDisplayNameResource, RelaunchIconResource) name this checkout's player instead.
The frozen build sets none of them: its shortcuts are its identity.

The IDs are Windows' keys, never shown (docs/dev/names.md): renaming one would orphan the
user's pins and jump list.
"""
import logging
import os
from pathlib import Path
import subprocess
import sys

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QPlatformSurfaceEvent
import shiboken6

from .brand import ASSETS, LOCAL_PLAYER_NAME, PLAYER_NAME

log = logging.getLogger(__name__)

PLAYER_APP_ID = 'LuxAcris.BrowserPlayer'          # Lux Acris for the browser (LuxAcris-Browser.exe) and its browser setup
LOCAL_APP_ID = 'LuxAcris.LocalPlayer'      # Lux Acris, the local-files player (LuxAcris.exe)
ICON = ASSETS / 'breakout.ico'         # scripts/app_icon.py --assets; the same icon as the launchers'
ROOT = Path(__file__).resolve().parent.parent
SOURCE_LAUNCHER = ROOT / 'scripts' / 'run_from_source.py'

# System.AppUserModel.* (propkey.h): one format id, these property ids.
_FMTID = '9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3'
PKEY_RELAUNCH_COMMAND = (_FMTID, 2)
PKEY_RELAUNCH_ICON = (_FMTID, 3)
PKEY_RELAUNCH_NAME = (_FMTID, 4)
PKEY_ID = (_FMTID, 5)
# The ID is set last and cleared first, so a window never carries the ID without its
# relaunch properties. Cleared before the native window is destroyed.
SET_ORDER = (PKEY_RELAUNCH_COMMAND, PKEY_RELAUNCH_NAME, PKEY_RELAUNCH_ICON, PKEY_ID)


def _window_store(hwnd):
    """The window's IPropertyStore (owned by the caller)."""
    import ctypes
    from . import win_com, win_jumplist
    shell32 = ctypes.windll.shell32
    shell32.SHGetPropertyStoreForWindow.argtypes = (ctypes.c_void_p, ctypes.POINTER(win_com.GUID),
                                                    ctypes.POINTER(ctypes.c_void_p))
    shell32.SHGetPropertyStoreForWindow.restype = win_com.HRESULT
    store = ctypes.c_void_p()
    win_com.check(shell32.SHGetPropertyStoreForWindow(
        ctypes.c_void_p(hwnd), ctypes.byref(win_com.GUID.of(win_jumplist.IID_PROPERTY_STORE)),
        ctypes.byref(store)), 'SHGetPropertyStoreForWindow')
    return win_com.ComPtr(store)


class Shell:
    """The shell calls (tests replace ``SHELL`` and record them instead)."""

    def set_process_app_id(self, app_id):
        import ctypes
        shell32 = ctypes.windll.shell32
        shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = (ctypes.c_wchar_p,)
        shell32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long
        result = shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        if result < 0:
            raise OSError(f'SetCurrentProcessExplicitAppUserModelID failed: 0x{result & 0xFFFFFFFF:08x}')

    def set_window_properties(self, hwnd, values):
        """``values``: [(PROPERTYKEY tuple, text or None)]; None clears the property (VT_EMPTY)."""
        import ctypes
        from . import win_com, win_jumplist
        with _window_store(hwnd) as properties:
            for key, text in values:
                if text is None:
                    empty = win_com.PROPVARIANT()
                    properties.call(win_jumplist.PROPERTY_STORE['SetValue'],
                                    (ctypes.POINTER(win_com.PROPERTYKEY), ctypes.POINTER(win_com.PROPVARIANT)),
                                    ctypes.byref(win_com.PROPERTYKEY.of(*key)), ctypes.byref(empty),
                                    what='SetValue')
                else:
                    win_jumplist.set_property(properties, key, text)
            properties.call(win_jumplist.PROPERTY_STORE['Commit'], (), what='Commit')

    def window_property(self, hwnd, key):
        """A window's string property (None when unset)."""
        from . import win_jumplist
        with _window_store(hwnd) as properties:
            return win_jumplist.get_property(properties, key)


SHELL = Shell()


def set_process_app_id(app_id):
    """The process's explicit AppUserModelID, before any window exists."""
    if os.name != 'nt':
        return False
    try:
        SHELL.set_process_app_id(app_id)
    except (AttributeError, OSError) as error:
        log.warning('Taskbar identity %s not set: %s', app_id, error)
        return False
    return True


def relaunch(local):
    """{key: text} of a run from source's relaunch properties, None in the frozen build.

    The command starts this checkout's player through scripts/run_from_source.py with the
    windowed python beside the current one, so a pinned button starts the player, not
    python.exe, and needs no working folder."""
    if getattr(sys, 'frozen', False):
        return None
    executable = Path(sys.executable)
    windowed = executable.with_name('pythonw.exe')
    python = windowed if windowed.is_file() else executable
    if python != windowed:
        log.warning('No pythonw.exe beside %s: a pinned button starts the player with a console window', executable)
    command = subprocess.list2cmdline([str(python), str(SOURCE_LAUNCHER), *(['--local'] if local else [])])
    return {PKEY_RELAUNCH_COMMAND: command,
            PKEY_RELAUNCH_NAME: LOCAL_PLAYER_NAME if local else PLAYER_NAME,
            # The shell splits an icon location at its last comma, so the explicit ",0" keeps a
            # comma inside the checkout's path part of the path.
            PKEY_RELAUNCH_ICON: f'{ICON},0'}


def window_values(app_id, properties):
    """[(key, text)] to set on a window, in SET_ORDER."""
    values = {**properties, PKEY_ID: app_id}
    return [(key, values[key]) for key in SET_ORDER if key in values]


def clear_values(properties):
    """[(key, None)]: the ID first, then the relaunch properties."""
    return [(key, None) for key in reversed(SET_ORDER) if key == PKEY_ID or key in properties]


def attach(window, app_id, local):
    """Give a top-level window the run from source's relaunch identity (nothing in the
    frozen build). Returns the event filter, or None when there is nothing to set.

    The filter has no Qt parent: a child would be deleted before ~QWidget destroys the
    native window, and the properties would stay on it. The window keeps it alive
    (``window._taskbar_identity``); the application's aboutToQuit clears it too."""
    properties = relaunch(local)
    if os.name != 'nt' or properties is None:
        return None
    identity = WindowIdentity(window, app_id, properties)
    window._taskbar_identity = identity
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance()
    if app is not None:
        app.aboutToQuit.connect(identity.quit)
    return identity



class WindowIdentity(QObject):
    """Sets the properties whenever the window gets a native window and clears them
    before that native window is destroyed (SHGetPropertyStoreForWindow's rule): on
    destroy(), on deleting the window (deleteLater or delete) and when the app quits.

    It watches the widget only: Qt forwards the native window's PlatformSurface events
    to it, also from ~QWidget, where the QWindow's own Python wrapper is already gone."""

    def __init__(self, window, app_id, properties):
        super().__init__()          # no parent: it must outlive the window's children (attach)
        self.window, self.app_id, self.properties = window, app_id, properties
        self.hwnd = None
        self.done = False           # the app quits: nothing is set again
        window.installEventFilter(self)
        self.apply()

    def apply(self):
        """Set the properties on the window's native window, if it has one now (never
        creates one: internalWinId, not winId, also while the window is being deleted)."""
        if self.done or not shiboken6.isValid(self.window):
            return
        hwnd = int(self.window.internalWinId() or 0)
        if not hwnd or hwnd == self.hwnd:
            return
        try:
            SHELL.set_window_properties(hwnd, window_values(self.app_id, self.properties))
            self.hwnd = hwnd
        except (AttributeError, OSError) as error:
            log.warning('Relaunch identity not set: %s', error)

    def clear(self):
        """Clear what apply set (the hwnd it was set on; the window itself may be half gone)."""
        if self.hwnd is None:
            return
        hwnd, self.hwnd = self.hwnd, None
        try:
            SHELL.set_window_properties(hwnd, clear_values(self.properties))
        except (AttributeError, OSError) as error:
            log.warning('Relaunch identity not cleared: %s', error)

    def quit(self):
        """QCoreApplication.aboutToQuit: clear now, and never set again."""
        self.done = True
        self.clear()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.PlatformSurface:
            surface = event.surfaceEventType()
            if surface == QPlatformSurfaceEvent.SurfaceEventType.SurfaceAboutToBeDestroyed:
                self.clear()
            elif surface == QPlatformSurfaceEvent.SurfaceEventType.SurfaceCreated:
                self.apply()
        elif kind in (QEvent.Type.Show, QEvent.Type.WinIdChange):
            self.apply()
        return False
