# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Where both players open their settings and how they report a failed write.

Normal starts use the existing native scopes. A checked player opens its stores in the existing,
writable folder named by LUXACRIS_TEST_SETTINGS_DIR, read once at start.

Qt's settings store drops a write it cannot make without a word: no exception, `QSettings.status()` reads
AccessError and `isWritable()` false (a registry key Windows will not open for writing is opened read-only, and
every write to it is dropped). So a player reads each store it writes when it makes it (its own store at the
start) and after each of its writes; the update and new-version switches, whose store is made for each write,
after that write (`wrote`). A store that cannot be written is named once in the player log with what Windows
answers when its key is opened for writing (`open_error`: opened only, nothing made), and the window's Warning
says what is not kept, once a session for the player's settings and once for the switches
(PlayerWindow.settings_not_saved). Qt keeps a store's first error: one refused stays refused for the session.
"""
from functools import partial
import json
import os
from pathlib import Path
from tempfile import TemporaryFile

from PySide6 import QtCore
from PySide6.QtCore import QEvent, QObject, QSettings, QTimer


def _test_directory():
    value = os.environ.get('LUXACRIS_TEST_SETTINGS_DIR')
    if value is None:
        return None
    folder = Path(value)
    if not folder.is_absolute():
        raise ValueError(f'LUXACRIS_TEST_SETTINGS_DIR requires an absolute folder: {value!r}')
    try:
        with TemporaryFile(dir=folder):
            pass
    except OSError as error:
        raise OSError(f'LUXACRIS_TEST_SETTINGS_DIR={folder}: {error}') from error
    return folder


_TEST_DIRECTORY = _test_directory()


def ini_store(path):
    """An explicitly located store, including the package check's scratch settings."""
    return QSettings(str(path), QSettings.Format.IniFormat)


def open_store(scope, *, player=None, sibling=None, file=None):
    """Open a player or shared store. An injected window INI keeps its shared stores beside it."""
    if _TEST_DIRECTORY is not None:
        return ini_store(_TEST_DIRECTORY / (sibling or (scope[1] + '.ini')))
    if player is not None and player.format() == QSettings.Format.IniFormat:
        file = Path(player.fileName()).with_name(sibling)
    if file is not None:
        return ini_store(file)
    return QtCore.QSettings(*scope)


# Keys that describe the picture. The other display keys control Windows and the playback clock.
POST_SETTING_NAMES = {'debandStrength': 'deband_strength'}


class PlayerSettings:
    """The settings a window uses, with picture choices shared across the two window scopes."""

    def __init__(self, scope, watch, store=None):
        from . import app_ids, presets
        from .config import MOTION_MODE_SETTING, MOTION_RATE_SETTING
        from .display_output import DisplaySetup, dump_display

        self.picture_keys = {
            *(POST_SETTING_NAMES.get(k, k) for k in presets.POST_KEYS),
            *('display/' + k for k in dump_display(DisplaySetup())),
            'strength', 'grain', 'rescalePolicy', MOTION_MODE_SETTING, MOTION_RATE_SETTING, 'view/auto_crop',
            'presets/defaults', 'presets/chosen', 'presets/changes',
        }
        self.private = store if store is not None else open_store(scope)
        watch(self.private)
        if store is not None:
            self.picture = store
            return
        self.picture = open_store(app_ids.PICTURE_SCOPE)
        watch(self.picture)
        if not self.picture.contains('imported'):
            # Read the local choices first. A failed read can be retried before a lower-priority value takes its place.
            records = {}
            for old_scope in (app_ids.LOCAL_SCOPE, app_ids.BROWSER_SCOPE):
                old = self.private if scope == old_scope else open_store(old_scope)
                values = {key: old.value(key) for key in self.picture_keys.intersection(old.allKeys())}
                if old.status() != QSettings.Status.NoError:
                    return
                for key, value in values.items():
                    if self.picture.contains(key):
                        continue
                    if key in ('rescalePolicy', 'presets/changes'):
                        records[key] = merge_record(records[key], value) if key in records else value
                    else:
                        self.picture.setValue(key, value)
            for key, value in records.items():
                self.picture.setValue(key, value)
            if self.picture.status() == QSettings.Status.NoError:
                self.picture.setValue('imported', True)
            self.picture.sync()

    def __getattr__(self, name):
        # The window's own file name, format and shortcut key group belong to its private store.
        return getattr(self.private, name)

    def _store(self, key):
        return self.picture if key in self.picture_keys else self.private

    def value(self, key, *args, **kwargs):
        return self._store(key).value(key, *args, **kwargs)

    def allKeys(self):
        return sorted((set(self.private.allKeys()) - self.picture_keys)
                      | self.picture_keys.intersection(self.picture.allKeys()))

    def contains(self, key):
        return self._store(key).contains(key)

    def setValue(self, key, value):
        self._store(key).setValue(key, value)

    def remove(self, key):
        self._store(key).remove(key)

    def sync(self):
        for store in {self.private, self.picture}:
            store.sync()


def merge_record(preferred, other):
    """Combine legacy records without replacing any field the preferred player saved."""
    def merge(first, second):
        if not isinstance(first, dict) or not isinstance(second, dict):
            return first
        return {**second, **{k: merge(v, second.get(k)) for k, v in first.items()}}

    try:
        first, second = json.loads(preferred), json.loads(other)
    except (TypeError, ValueError):
        return preferred
    return json.dumps(merge(first, second)) if isinstance(first, dict) and isinstance(second, dict) else preferred


# Registry hives as Qt names a store's key in its file name ('\HKEY_CURRENT_USER\Software\LuxAcris\LocalPlayer'),
# and as the log names them.
HIVES = {'HKEY_CURRENT_USER': 'HKCU', 'HKEY_LOCAL_MACHINE': 'HKLM'}

# What a store holds, as its notice names it. The first three are the player's settings: one notice a session
# for them (the first refused names it); the switches' store has its own.
SETTINGS, PRESETS, SHADERS, SWITCHES = 'settings', 'presets', 'shaders', 'switches'
NOTICES = {
    SETTINGS: 'Your settings are not being saved: {why}. Changes you make are not kept.',
    PRESETS: 'Presets are not being saved: {why}. Changes to presets are not kept.',
    SHADERS: 'The list in Your shaders is not being saved: {why}. Shaders you add or remove are not kept.',
    SWITCHES: 'A change to the update and new-version checks was not saved, so it is not kept: {why}.',
}


def registry_key(settings):
    """A registry store's (hive, path) from its file name as Qt gives it; None for a file store."""
    if settings.format() != QSettings.Format.NativeFormat:
        return None
    hive, _, path = settings.fileName().lstrip('\\').partition('\\')
    return (hive, path) if hive in HIVES and path else None


def where(settings):
    """The store as the log names it: its registry key (HKCU\\Software\\LuxAcris\\LocalPlayer) or its file."""
    key = registry_key(settings)
    return f'{HIVES[key[0]]}\\{key[1]}' if key else settings.fileName()


def refused(settings):
    """True when Qt cannot write `settings`: it opened it read-only, or a write of it failed."""
    return not settings.isWritable() or settings.status() == QSettings.Status.AccessError


def open_key(hive, path):
    """Open a registry key for reading and writing as Qt does (RegOpenKeyEx); nothing is made: a missing key
    is FileNotFoundError. OSError with Windows' answer when it cannot. Tests replace it (tests/conftest.py): no
    test opens a real key."""
    import winreg
    winreg.OpenKeyEx(getattr(winreg, hive), path, 0, winreg.KEY_READ | winreg.KEY_WRITE).Close()


def open_error(settings):
    """What Windows answers when the store's registry key is opened for writing: (code, text), e.g. (5, 'Access is
    denied'); None for a file store, or a key that opens now (the write failed for another reason)."""
    key = registry_key(settings)
    if key is None:
        return None
    try:
        open_key(*key)
    except FileNotFoundError as error:
        return error.winerror, 'the key is missing'
    except OSError as error:
        return error.winerror, error.strerror
    return None


def log_line(name, answer):
    """The log's line for a store that cannot be written (`name`: as `where` gives it)."""
    if answer:
        return f'Settings not saved: {name} cannot be written (Windows error {answer[0]} opening it for writing: ' \
               f'{answer[1]})'
    return f'Settings not saved: a write to {name} failed'


def notice(answer, what=SETTINGS):
    """The session's message for a store holding `what` that cannot be written, and why."""
    them = 'it' if what in (SHADERS, SWITCHES) else 'them'
    why = f'Windows could not save {them} ({answer[1]})' if answer else f'a write to {them} failed'
    return NOTICES[what].format(why=why)


def wrote(settings, check=None):
    """A switch's store, made for one write, after its sync: True when it kept the write. `check`: a player's
    SettingsCheck, which logs and says one it did not keep."""
    if check is not None:
        check.check(settings, SWITCHES)
    return not refused(settings)


class SettingsCheck(QObject):
    """One player's reading of its settings stores. `log(text)` writes a line to the player's log; `show(text)`
    says a notice (at most one for the player's settings and one for the switches a session)."""

    def __init__(self, log, show, parent=None):
        super().__init__(parent)
        self._log = log
        self._show = show
        self._watched = {}          # the stores watched: store -> what it holds
        self._refused = set()       # the stores found refused (as `where` names them): logged once
        self._said = set()          # the notices given: SETTINGS (for any of the player's settings), SWITCHES

    def watch(self, settings, what=SETTINGS):
        """Read `settings` (holding `what`) once the event loop runs (the start) and after each of its writes."""
        self._watched[settings] = what
        settings.installEventFilter(self)
        QTimer.singleShot(0, self, partial(self.check, settings, what))

    def eventFilter(self, watched, event):
        # Qt writes a store's changes when this event reaches it: read the store after it.
        if event.type() == QEvent.Type.UpdateRequest:
            QTimer.singleShot(0, self, partial(self.check, watched, self._watched[watched]))
        return False

    def check(self, settings, what=SETTINGS):
        """A store that cannot be written is logged once, and said once a session for its kind."""
        if refused(settings):
            self.write_failed(settings, what)

    def write_failed(self, settings, what=SETTINGS):
        name = where(settings)
        if name in self._refused:
            return
        self._refused.add(name)
        answer = open_error(settings)
        self._log(log_line(name, answer))
        kind = SWITCHES if what == SWITCHES else SETTINGS
        if kind not in self._said:
            self._said.add(kind)
            self._show(notice(answer, what))


__all__ = ['NOTICES', 'PRESETS', 'SETTINGS', 'SHADERS', 'SWITCHES', 'PlayerSettings', 'SettingsCheck', 'ini_store', 'log_line', 'notice',
           'open_error', 'open_key', 'open_store', 'refused', 'registry_key', 'where', 'wrote']
