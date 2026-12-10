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


def working_key(pid, key):
    """Defaults keeps its scalar names. Other presets own exactly the same fields under their ID."""
    from .presets import DEFAULTS
    from urllib.parse import quote
    return key if pid == DEFAULTS else f'working/{quote(pid, safe="")}/{key}'


_IN_PRESET = object()  # a saved local field equal to its definition still wins a collision


def legacy_fields(old, library, defaults, omitted):
    """Project this store's selected and inactive working fields onto their original preset owners."""
    from . import config, presets, rescale_pipeline
    chosen = str(old.value('presets/chosen', presets.DEFAULTS) or presets.DEFAULTS)
    result = {}
    definitions = {p.id: presets.over(defaults, p.values) for p in library.presets}
    definitions[presets.DEFAULTS] = defaults

    def post(pid, key, value):
        name = working_key(pid, POST_SETTING_NAMES.get(key, key))
        base = definitions.get(pid, {}).get('post', {})
        if key in base:
            if isinstance(base[key], bool):
                value = str(value).lower() in ('true', '1')
            else:
                value = config.stored_choice(key, value)
        result[name] = _IN_PRESET if value == base.get(key) and key in base else value

    def pipeline(pid, data, selected):
        base_data = definitions.get(pid, {}).get('pipeline', {})
        before = rescale_pipeline.controls(config.read_rescale_policy(base_data)[0])
        policy, problems = config.read_rescale_policy(data)
        after = rescale_pipeline.controls(policy)
        for key in ('chroma', 'double'):
            if key in data:
                after[key] = data[key]
        for key, value in after.items():
            band = key in ('double_from', 'shrink', 'enlarge')
            present = ('bands' if band else key) in data
            path = working_key(pid, 'pipeline/' + key)
            if present:
                result[path] = value if value != before[key] else _IN_PRESET
            elif selected and value != before[key]:
                # An omitted selected field ran the shipped choice. Use it only if neither store wrote the field.
                omitted.setdefault(path, value)
        if 'bands' in data and any(p.startswith('bands:') for p in problems):
            result[working_key(pid, 'rescalePolicy')] = json.dumps({'bands': data['bands']})

    try:
        changes = json.loads(old.value('presets/changes', '') or '{}')
    except (ValueError, TypeError):
        changes = {}
    for pid, edits in changes.items() if isinstance(changes, dict) else ():
        if not isinstance(edits, dict):
            continue
        if isinstance(edits.get('post'), dict):
            for key, value in edits['post'].items():
                if key in presets.POST_KEYS:
                    post(pid, key, value)
        if isinstance(edits.get('pipeline'), dict):
            pipeline(pid, edits['pipeline'], False)

    for key in presets.POST_KEYS:
        name = POST_SETTING_NAMES.get(key, key)
        if old.contains(name):
            post(chosen, key, old.value(name))
    baseline = definitions.get(chosen, {}).get('post', {}).get('debandStrength', 'balanced')
    level = config.stored_choice('debandStrength', old.value('deband_strength', baseline))
    for key in ('strength', 'grain'):
        if old.contains(key):
            result[working_key(chosen, f'fine/{level}/{key}')] = old.value(key)
    raw = old.value('rescalePolicy', '')
    try:
        data = json.loads(raw or '{}')
        if not isinstance(data, dict):
            raise ValueError
        if raw or old.contains('presets/chosen') or old.contains('presets/defaults'):
            pipeline(chosen, data, True)
    except (TypeError, ValueError):
        result[working_key(chosen, 'rescalePolicy')] = raw
    return result


# Video ▸ Screenshots' choices (local_view.Screenshots): one set for both players.
SCREENSHOT_KEYS = ('screenshot/format', 'screenshot/hdr', 'screenshot/hdr_output', 'screenshot/folder')
# The yt-dlp choices both players share: Use my yt-dlp config and plugins (local_ytdlp.config_chosen) and Browser
# sign-in's (local_ytdlp.SigninPage).
YTDLP_KEYS = ('ytdlp/user_config', 'ytdlp/signin', 'ytdlp/browser', 'ytdlp/sites', 'ytdlp/profile', 'ytdlp/container')


class PlayerSettings:
    """The settings a window uses, with the choices both players share (the picture's, the sound's:
    audio_menu.SHARED, the screenshots': SCREENSHOT_KEYS, and yt-dlp's: YTDLP_KEYS) kept across the two window
    scopes."""

    def __init__(self, scope, watch, store=None):
        from . import app_ids, presets
        from .audio_menu import SHARED as SOUND
        from .config import MOTION_MODE_SETTING, MOTION_RATE_SETTING
        from .display_output import DisplaySetup, dump_display
        from .local_hdr import SETTING as HDR_SWITCH

        self.picture_keys = {
            *(POST_SETTING_NAMES.get(k, k) for k in presets.POST_KEYS),
            *('display/' + k for k in dump_display(DisplaySetup())), HDR_SWITCH,
            MOTION_MODE_SETTING, MOTION_RATE_SETTING, 'view/auto_crop', 'presets/defaults', 'presets/chosen',
            'rescalePolicy',  # read-only input for a pipeline this build cannot decode
            *SOUND, *SCREENSHOT_KEYS, *YTDLP_KEYS,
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
            from . import preset_player, quality_tiers
            shared = open_store(app_ids.PRESETS_SCOPE, player=self.private, sibling=preset_player.SHARED_INI,
                                file=preset_player.SHARED_FILE)
            library, _ = presets.read_library(shared.value('library', ''), quality_tiers.LADDER, quality_tiers.ON_AS_SHIPPED)
            post = {POST_SETTING_NAMES.get(k, k) for k in presets.POST_KEYS}
            claimed = set()
            omitted = {}
            defaults = None
            for old_scope in (app_ids.LOCAL_SCOPE, app_ids.BROWSER_SCOPE):
                old = self.private if scope == old_scope else open_store(old_scope)
                if defaults is None:
                    defaults = presets.read_defaults(old.value('presets/defaults', ''))
                values = {k: old.value(k) for k in (self.picture_keys - post - {'rescalePolicy'}).intersection(old.allKeys())}
                values.update(legacy_fields(old, library, defaults.values if defaults else {}, omitted))
                if old.status() != QSettings.Status.NoError or shared.status() != QSettings.Status.NoError:
                    return
                for key, value in values.items():
                    if key not in claimed and value is not _IN_PRESET and not self.picture.contains(key):
                        self.picture.setValue(key, value)
                    claimed.add(key)
            for key, value in omitted.items():
                if key not in claimed and not self.picture.contains(key):
                    self.picture.setValue(key, value)
            if self.picture.status() == QSettings.Status.NoError:
                self.picture.setValue('imported', True)
            self.picture.sync()
        # Shared keys that joined the set after a store's first import, which took the keys of its time: a key added
        # to picture_keys later is listed here too.
        for key in (HDR_SWITCH, *SOUND, *SCREENSHOT_KEYS, *YTDLP_KEYS):
            self._join(scope, key)

    def _join(self, scope, key):
        """A shared key that joined after the shared store's first import, taken once on its own (joined/<key>) as
        that import takes a key: the local player's saved value first, a value the shared store holds kept."""
        from . import app_ids
        record = 'joined/' + key
        if self.picture.contains(record):
            return
        for old_scope in (app_ids.LOCAL_SCOPE, app_ids.BROWSER_SCOPE):
            old = self.private if scope == old_scope else open_store(old_scope)
            if old.status() != QSettings.Status.NoError:
                return              # read again at the next start, before a lower-priority value takes its place
            if old.contains(key) and not self.picture.contains(key):
                self.picture.setValue(key, old.value(key))
        self.picture.setValue(record, True)
        self.picture.sync()

    def __getattr__(self, name):
        # The window's own file name, format and shortcut key group belong to its private store.
        return getattr(self.private, name)

    def _store(self, key):
        return self.picture if key in self.picture_keys or key.startswith(('working/', 'pipeline/', 'fine/')) else self.private

    def value(self, key, *args, **kwargs):
        return self._store(key).value(key, *args, **kwargs)

    def allKeys(self):
        return sorted({k for store in {self.private, self.picture} for k in store.allKeys()
                       if self._store(k) is store})

    def contains(self, key):
        return self._store(key).contains(key)

    def setValue(self, key, value):
        self._store(key).setValue(key, value)

    def remove(self, key):
        self._store(key).remove(key)

    def sync(self):
        for store in {self.private, self.picture}:
            store.sync()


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
# Under a switch both players share whose change Windows did not save, where it is changed outside a player (Browser
# setup, the extension's menu): the switch shows the setting in use.
SWITCH_NOT_SAVED = 'Windows could not save this change, so it is not kept. The switch shows the setting in use.'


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
