# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Windows media controls (SMTC) and the taskbar jump list (design 9.2 WP-D).

- Media controls: the media flyout, lock screen and global media keys show the
  open file and drive play/pause/next/previous (win_smtc on our own HWND). mpv
  would register a second, dead "mpv.exe" session, so it runs with
  ``--media-controls=no``. A media key can arrive twice, as a Qt key in the
  focused window and as an SMTC button: the second within MEDIA_KEY_SECONDS is
  dropped.
- Jump list: "Continue watching" (library.recent, minus links the user
  removed from the list) and the task "Open a video…" (``--open-dialog``),
  rebuilt JUMPLIST_DELAY_MS after the history changed.
"""
import json
import logging
import os
from pathlib import Path
import sys
import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer

from . import app_identity, app_ids
from .local_disc import disc_name
from .local_features import Feature
from .local_media import media_name, stream_name

log = logging.getLogger(__name__)

# Always off in tests (tests/conftest.py): a test must never touch the user's media flyout or
# jump list. The tests behind LUXACRIS_SHELL_TESTS=1 call win_smtc and win_jumplist themselves,
# under a throw-away AppID.
SMTC_ENABLED = True
JUMPLIST_ENABLED = True
APP_ID = app_identity.LOCAL_APP_ID  # tests/conftest.py patches a throw-away id
OPEN_DIALOG = '--open-dialog'
MEDIA_KEY_SECONDS = 0.25
JUMPLIST_DELAY_MS = 5000
RECENT_ITEMS = 6
clock = time.monotonic  # tests patch it

K = Qt.Key
# A media key's kind: play, pause and toggle are one kind (Windows sends Play or
# Pause for the same key depending on the session's status).
KEY_KINDS = {K.Key_MediaPlay: 'pause', K.Key_MediaPause: 'pause', K.Key_MediaTogglePlayPause: 'pause',
             K.Key_MediaNext: 'next', K.Key_MediaPrevious: 'previous'}
BUTTON_KEYS = {'play': K.Key_MediaPlay, 'pause': K.Key_MediaPause, 'next': K.Key_MediaNext,
               'previous': K.Key_MediaPrevious}


def duplicate_media_key(pressed, kind, source):
    """The other delivery of the same physical press, through Qt and SMTC."""
    now = clock()
    last = pressed.get(kind)
    if last is not None and last[0] != source and now - last[1] < MEDIA_KEY_SECONDS:
        pressed.pop(kind)
        return True
    pressed[kind] = (source, now)
    return False


def media_controls_enabled():
    return SMTC_ENABLED and os.name == 'nt' and 'LUXACRIS_TEST_SETTINGS_DIR' not in os.environ


def open_media_controls(hwnd):
    try:
        return media_controls(hwnd)
    except (OSError, ValueError) as exc:
        log.warning('Windows media controls unavailable: %s', exc)
        return None


def media_controls(hwnd):
    """The window's win_smtc.MediaControls (tests replace this factory)."""
    from .win_smtc import MediaControls
    return MediaControls(hwnd)


def commit_jumplist(app_id, items, tasks):
    from . import win_jumplist
    return win_jumplist.commit(app_id, 'Continue watching', items, tasks)


def launcher():
    """(executable, leading arguments, working folder, icon) that start the Local
    Player: the installed launcher (app_ids.LOCAL_EXE), or this checkout's pythonw (with the
    Breakout icon of luxacris/assets, as its pinned taskbar button)."""
    executable = Path(sys.executable)
    if getattr(sys, 'frozen', False):
        local = executable.with_name(app_ids.LOCAL_EXE)
        if local.is_file():
            return str(local), '', str(local.parent), str(local)
        return str(executable), '--local', str(executable.parent), str(executable)
    windowed = executable.with_name('pythonw.exe')
    python = windowed if windowed.is_file() else executable
    return str(python), '-m luxacris --local', str(Path(__file__).resolve().parent.parent), str(app_identity.ICON)


def quote_argument(path):
    """``path`` as one command-line argument (CommandLineToArgvW): backslashes
    before the closing quote are doubled, so a drive root stays "E:\\\\", not E:"."""
    path = str(path)
    trailing = len(path) - len(path.rstrip('\\'))
    return '"' + path + '\\' * trailing + '"'


def jump_links(entries):
    """win_jumplist.Link per library entry, plus the tasks."""
    from .win_jumplist import Link
    target, lead, workdir, icon = launcher()
    prefix = f'{lead} ' if lead else ''
    items = [Link(target, f'{prefix}{quote_argument(entry.path)}', media_name(entry.path), entry.path, icon, 0,
                  workdir)
             for entry in entries]
    tasks = [Link(target, f'{prefix}{OPEN_DIALOG}', 'Open a video…', 'Choose a video file to play', icon, 0,
                  workdir)]
    return items, tasks


class MediaKeyFilter(QObject):
    """Sees media keys before the window's own filter (installed later, so it runs first)."""

    def __init__(self, feature):
        super().__init__()
        self.feature = feature

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress:
            kind = KEY_KINDS.get(event.key())
            if kind is not None:
                return self.feature.qt_media_key(kind, event)
        return False


class ShellFeature(Feature):
    def __init__(self, window):
        super().__init__(window)
        self.controls = None
        self.smtc_failed = False
        self.key_filter = None
        self.pressed = {}         # kind -> (source, time) of the last media key
        self.seen_event = None    # (key, timestamp) of the last Qt key (seen once per widget in the chain)
        self.jump_timer = None
        self.jump_state = None    # what was last committed (skip identical rebuilds)
        self.jump_failed = False
        self.removed = {}         # library key -> entry.updated when the user removed it from the jump list
        self.saved = True         # the open file's first periodic save happened

    def arguments(self):
        return ['--media-controls=no']

    def restore(self, settings):
        try:
            removed = json.loads(settings.value('shell/removed', '{}') or '{}')
        except (TypeError, ValueError):
            removed = {}
        self.removed = {k: float(v) for k, v in removed.items()
                        if isinstance(k, str) and isinstance(v, (int, float))} if isinstance(removed, dict) else {}
        if JUMPLIST_ENABLED and self.jump_timer is None:
            self.jump_timer = QTimer(self.window)
            self.jump_timer.setSingleShot(True)
            self.jump_timer.setInterval(JUMPLIST_DELAY_MS)
            self.jump_timer.timeout.connect(self.update_jumplist)
            home = getattr(self.window, 'home', None)
            refreshed = getattr(home, 'refreshed', None)
            if refreshed is not None:
                refreshed.connect(self.schedule_jumplist)
            save_timer = getattr(self.window, 'save_timer', None)
            if save_timer is not None:
                save_timer.timeout.connect(self._saved)  # after the window's own _record_current
            self.schedule_jumplist()

    # -- media controls
    def _controls(self):
        """The session for the viewer's open video, created on its first load."""
        if not self.window.opened:
            return None
        if self.controls is None and media_controls_enabled() and not self.smtc_failed:
            self.controls = open_media_controls(int(self.window.winId()))
            if self.controls is None:
                self.smtc_failed = True
                return None
            self.controls.buttonPressed.connect(self.button)
            if self.key_filter is None:
                from PySide6.QtWidgets import QApplication
                self.key_filter = MediaKeyFilter(self)
                QApplication.instance().installEventFilter(self.key_filter)
        return self.controls

    def _apply(self, *steps, closing=False):
        controls = self.controls if closing else self._controls()
        if controls is None:
            return
        try:
            for step in steps:
                step(controls)
        except OSError as exc:
            log.warning('media controls: %s', exc)

    def _status(self):
        window = self.window
        return 'paused' if window.paused else 'playing'

    def _buttons(self, controls):
        window = self.window
        controls.set_buttons(window.previous_button.isEnabled(), window.next_button.isEnabled())

    def _title(self):
        """(title, subtitle) for the media session: the file and its folder, a disc's name, or a
        stream's name (mpv's title, else host and file name) and, with a title, its host."""
        window = self.window
        stream = getattr(window, 'stream_url', '')
        if stream:
            from urllib.parse import urlsplit
            title = getattr(window, 'stream_title', '')
            name = stream_name(stream, title)
            return name, (urlsplit(stream).hostname or '') if title and title != stream else ''
        path = Path(window.local_path)
        media = getattr(window, 'media', None)
        # A disc: its own name (a release folder's dots are not an extension; a drive root has none), as
        # the open read it off the GUI thread (local_open.Found.name).
        if media is not None and media.disc:
            title = getattr(window, 'opened_name', '') or disc_name(path, media.kind)
        else:
            title = path.stem
        return title, path.parent.name

    def file_loaded(self):
        self._apply(lambda c: c.set_enabled(True),
                    lambda c: c.set_title(*self._title()),
                    lambda c: c.set_status(self._status()),
                    self._buttons)
        self.saved = False
        self.schedule_jumplist()

    def neighbors_changed(self):
        """Previous/next availability changed (another file, the queue, seasons)."""
        if self.controls is not None:
            self._apply(self._buttons)

    def _saved(self):
        """The window's periodic save: a new file reaches the library (and so the
        jump list) only now, 30 s in."""
        if not self.saved and self.window.loaded:
            self.saved = True
            self.schedule_jumplist()

    def property(self, name, data):
        if name == 'pause' and self.controls is not None and self.window.loaded:
            self._apply(lambda c: c.set_status('paused' if data else 'playing'))
        elif (name == 'media-title' and self.controls is not None and self.window.loaded
              and getattr(self.window, 'stream_url', '')):
            title, subtitle = self._title()     # a page's title can arrive after file-loaded
            self._apply(lambda c: c.set_title(title, subtitle))

    def file_closed(self):
        self._apply(lambda c: c.set_status('closed'), lambda c: c.set_enabled(False), closing=True)
        self.schedule_jumplist()

    def button(self, name):
        """An SMTC button (GUI thread): the window's own media-key action."""
        kind = KEY_KINDS.get(BUTTON_KEYS.get(name))
        if kind is None:
            return
        if self._duplicate(kind, 'smtc'):
            return
        action = self.window.key_action(BUTTON_KEYS[name], Qt.KeyboardModifier.NoModifier)
        if action is not None:
            action()

    def qt_media_key(self, kind, event):
        """True drops a Qt media key the media session already handled."""
        from PySide6.QtWidgets import QApplication
        window = self.window
        if QApplication.activeWindow() not in (window, getattr(window, 'controls', None),
                                               getattr(window, 'settings_menu', None)):
            return False
        seen = (event.key(), event.timestamp())
        if seen == self.seen_event:
            return False  # the same key propagating to a parent widget
        self.seen_event = seen
        return self._duplicate(kind, 'qt')

    def _duplicate(self, kind, source):
        """Record a ``kind`` press from ``source``; True when the other source had
        it within MEDIA_KEY_SECONDS (the same physical key, seen twice)."""
        return duplicate_media_key(self.pressed, kind, source)

    # -- jump list
    def schedule_jumplist(self):
        if self.jump_timer is not None and not self.jump_failed:
            self.jump_timer.start()

    def jump_entries(self):
        library = self.library
        if library is None:
            return []
        # A removed link the library no longer knows needs no record (no look at the disk).
        removed = {path_key: when for path_key, when in self.removed.items() if library.knows(path_key)}
        entries = []
        for entry in library.recent(RECENT_ITEMS + len(removed)):
            path_key = library.key(entry.path)
            when = removed.get(path_key)
            if when is not None and entry.updated <= when:
                continue  # removed by the user; offered again only once played again
            if when is not None:
                del removed[path_key]   # played again since: offered again, the record is done
            entries.append(entry)
        if removed != self.removed:
            self.removed = removed
            self.settings.setValue('shell/removed', json.dumps(removed))
        return entries[:RECENT_ITEMS]

    def update_jumplist(self):
        """Commit the jump list when it changed. Links the user removed come back
        from the commit; they are remembered (shell/removed) and the list is
        rebuilt once without them."""
        if self.jump_timer is not None:
            self.jump_timer.stop()
        if not JUMPLIST_ENABLED or self.jump_failed or os.name != 'nt':
            return
        entries = self.jump_entries()
        items, tasks = jump_links(entries)
        state = [(item.arguments, item.title) for item in items]
        if state == self.jump_state:
            return
        try:
            gone = commit_jumplist(APP_ID, items, tasks)
        except OSError as exc:
            self.jump_failed = True
            log.warning('jump list unavailable: %s', exc)
            return
        from .win_jumplist import argument_path
        library = self.library
        updated = {library.key(e.path): e.updated for e in entries} if library is not None else {}
        fresh = False
        for arguments in gone:
            path = argument_path(arguments)
            if path:
                path_key = library.key(path) if library is not None else path
                # New, or removed again after it was played again: its place is filled.
                fresh |= path_key not in self.removed or self.removed[path_key] < updated.get(path_key, 0)
                self.removed[path_key] = updated.get(path_key, time.time())
        if gone:
            self.settings.setValue('shell/removed', json.dumps(self.removed))
        self.jump_state = None if fresh else state
        if fresh:
            self.update_jumplist()  # fill the freed places

    def close(self):
        if self.jump_timer is not None:
            # The window recorded the open file just before: commit it (an
            # unchanged list is skipped).
            self.update_jumplist()
        if self.key_filter is not None:
            from PySide6.QtWidgets import QApplication
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self.key_filter)
            self.key_filter = None
        if self.controls is not None:
            controls, self.controls = self.controls, None
            controls.close()


FEATURES = (ShellFeature,)
