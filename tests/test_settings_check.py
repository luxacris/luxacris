# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Settings that cannot be saved are said (luxacris.settings_check), in both players: a store that cannot be
written, at the start or after a write, is named in the player log (with what Windows answers for a registry key)
and the window's Warning says what is not kept, on its settings banner or, attached to the browser's page, in the
page's note. No test opens a registry key: stores are files of the test's own, made read-only, and a registry
store is a stand-in (tests/conftest.py refuses any key a test does not answer for)."""
import os
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
import time

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from luxacris import (component_updates, local_release, mpv_updates, preset_player, release_check, settings_check,
                      user_shader_player)
from luxacris.backend import MpvBackend
from luxacris.player_log import scrub
from test_local_player import make_window, no_display_probe  # noqa: F401

OPEN_KEY = settings_check.open_key       # the real one, read before conftest stands in for it
# A store file that cannot be written: no Windows answer (the product's stores are registry keys: below).
NOTICE = 'Your settings are not being saved: a write to them failed. Changes you make are not kept.'
PRESETS_NOTICE = 'Presets are not being saved: a write to them failed. Changes to presets are not kept.'
SHADERS_NOTICE = ('The list in Your shaders is not being saved: a write to it failed. Shaders you add or remove are '
                  'not kept.')
SWITCHES_NOTICE = 'A change to the update and new-version checks was not saved, so it is not kept: a write to it failed.'


def wait(what, done, seconds=5):
    """Run the event loop until done(), `seconds` at most: Qt writes a store's changes, and a check reads them,
    only as it runs."""
    deadline = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < deadline, f'waited {seconds} s for {what}'
        QApplication.processEvents()
        time.sleep(0.002)


def read_only(path, on=True):
    path = Path(path)
    if not path.exists():
        path.write_text('[General]\n', encoding='utf-8')
    os.chmod(path, stat.S_IREAD if on else stat.S_IREAD | stat.S_IWRITE)


def name(path):
    return Path(path).as_posix()


def line(path):
    """The player log's line for a store file refused (scrubbed as the log is: the profile folder)."""
    return scrub(f'Player: Settings not saved: a write to {name(path)} failed')


def banner(window):
    """The settings banner: (kind, message) while shown, else None."""
    shown = window.settings_banner
    return None if shown.isHidden() else (shown.kind(), shown.message())


class Journal:
    """The player log's lines (MpvBackend's journal)."""

    def __init__(self):
        self.lines = []

    def info(self, text):
        self.lines.append(text)

    def settings(self):
        return [text for text in self.lines if 'Settings' in text]


@pytest.fixture
def checked(monkeypatch):
    """The stores the checks have read, in order, as the log names them."""
    seen = []
    real = settings_check.SettingsCheck.check

    def check(self, settings, what=settings_check.SETTINGS):
        real(self, settings, what)
        seen.append(settings_check.where(settings))
    monkeypatch.setattr(settings_check.SettingsCheck, 'check', check)
    return seen


def write(checked, settings, path, value):
    """Write to `settings` (the store at `path`) and wait for the check's reading after Qt wrote it."""
    since = len(checked)
    settings.setValue('probe', value)
    wait('the reading after the write', lambda: name(path) in checked[since:])


@pytest.fixture(params=['browser', 'local'])
def player(request, tmp_path, monkeypatch):
    """make() -> (window, journal): the player whose store is tmp_path/local.ini (made read-only first by the
    test, or not), its log lines recorded from before the check's first reading."""
    made = []

    def make():
        if request.param == 'local':
            window, _fake = make_window(tmp_path, monkeypatch, connect=False)
        else:
            from luxacris.app import PlayerWindow
            QApplication.instance() or QApplication([])
            monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
            window = PlayerWindow(settings=QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat))
        made.append(window)
        journal = window.backend.journal = Journal()
        return window, journal
    yield make
    for path in tmp_path.glob('*.ini'):
        read_only(path, on=False)
    for window in made:
        window.settings_menu.hide()
        window.close()


def test_a_store_that_cannot_be_written_at_the_start_is_logged_and_said(player, tmp_path, checked):
    store = tmp_path / 'local.ini'
    read_only(store)
    window, journal = player()
    wait("the start's reading", lambda: name(store) in checked)
    assert journal.settings() == [line(store)]
    assert banner(window) == ('warning', NOTICE)


@pytest.mark.parametrize('player', ['browser'], indirect=True)
@pytest.mark.parametrize('file, notice', [('local.ini', NOTICE), (preset_player.SHARED_INI, PRESETS_NOTICE),
                                          (user_shader_player.SHARED_INI, SHADERS_NOTICE)])
def test_a_write_the_store_refuses_is_logged_and_said_once(player, tmp_path, monkeypatch, checked, file, notice):
    """Writable at the start, nothing is said; a write refused later is logged and said, once, in its store's
    words. The store reads writable throughout, as a registry key opened for writing whose write fails: only Qt's
    write tells (AccessError)."""
    monkeypatch.setattr(QSettings, 'isWritable', lambda self: True)
    path = tmp_path / file
    window, journal = player()
    store = {'local.ini': window.settings, preset_player.SHARED_INI: window.presets.shared,
             user_shader_player.SHARED_INI: window.your_shaders.shared}[file]
    wait("the start's reading", lambda: name(path) in checked)
    assert journal.settings() == [] and banner(window) is None
    read_only(path)
    store.setValue('probe', 1)
    wait('the refusal said', lambda: banner(window) is not None)     # a reading queued before it may come first
    assert journal.settings() == [line(path)] and banner(window) == ('warning', notice)
    write(checked, store, path, 2)
    assert journal.settings() == [line(path)]


@pytest.mark.parametrize('player', ['browser'], indirect=True)
def test_the_shared_stores_are_read_and_the_settings_notice_said_once(player, tmp_path, checked):
    """Presets and Your shaders, which both players share (beside the player's store here), are read as well and
    each logged; the notice, named by the first refused (the presets here), comes once a session."""
    presets, yours = tmp_path / preset_player.SHARED_INI, tmp_path / user_shader_player.SHARED_INI
    read_only(presets)
    window, journal = player()
    shared = window.your_shaders.shared
    wait("the shared stores' readings", lambda: name(presets) in checked and name(yours) in checked)
    assert journal.settings() == [line(presets)]
    assert banner(window) == ('warning', PRESETS_NOTICE)
    read_only(yours)
    write(checked, shared, yours, 1)
    assert journal.settings() == [line(presets), line(yours)]
    assert banner(window) == ('warning', PRESETS_NOTICE)


@pytest.mark.parametrize('player', ['browser'], indirect=True)
@pytest.mark.parametrize('module', [component_updates, mpv_updates, release_check],
                         ids=['component_updates', 'mpv_updates', 'release_check'])
def test_a_switch_change_not_saved_is_answered_and_said_by_the_players_check(player, tmp_path, monkeypatch,
                                                                             checked, module):
    """The update and new-version switches make their store for each write: set_enabled answers whether it kept
    the change, and the player's check it is given logs and says one it did not, in the switches' own words,
    beside the settings' notice."""
    own, store = tmp_path / 'local.ini', tmp_path / 'maintenance.ini'
    window, journal = player()
    wait("the start's reading", lambda: name(own) in checked)

    def switch(on):
        with monkeypatch.context() as patch:      # only for the write: the player's own code reads QtCore too
            maintenance = lambda *scope: QSettings(str(store), QSettings.Format.IniFormat)
            if module is release_check:
                patch.setattr(release_check, '_store', maintenance)
            else:
                patch.setattr(settings_check, 'open_store', maintenance)
            return module.set_enabled(on, window.settings_check)
    assert switch(True) is True and journal.settings() == [] and banner(window) is None
    read_only(store)
    assert switch(False) is False
    assert journal.settings() == [line(store)] and banner(window) == ('warning', SWITCHES_NOTICE)
    read_only(own)
    write(checked, window.settings, own, 1)
    assert banner(window) == ('warning', f'{SWITCHES_NOTICE} {NOTICE}')


def test_the_local_new_version_switch_gives_its_change_to_the_players_check(monkeypatch):
    """Updates ▸ New versions (local player) writes through the window's check, which says a change not saved
    (the Use updates row: tests/test_local_ytdlp.py); a change not saved leaves a newer release's notice."""
    given, withdrawn = [], []
    monkeypatch.setattr(release_check, 'set_enabled', lambda on, check=None: given.append((on, check)) or False)
    monkeypatch.setattr(release_check, 'withdraw', withdrawn.append)
    window = SimpleNamespace(settings_check=object())
    local_release.ReleaseFeature(window).switch(False)
    assert given == [(False, window.settings_check)] and withdrawn == []


class Surface:
    """The page's surface the attached player sits in (tests/test_overlay.py's stand-in)."""
    found = (7, (0, 0, 1500, 1050))

    def conceal(self, hwnd):
        pass

    def enter(self, hwnd):
        return (1, 2)

    def leave(self, hwnd, styles):
        pass

    def hide(self, hwnd):
        pass

    def viewport(self, value):
        return self.found

    def place(self, hwnd, *args):
        pass


def test_attached_to_the_page_the_warning_goes_to_the_pages_note(tmp_path, monkeypatch, checked):
    """The browser player as the browser starts it, hidden: attached to the page, its banner stays hidden (it would
    sit over the page), also for a refusal met while attached, and each full-state reply carries the Warning
    (settingsWarning), which the page's note shows (tests/extension.test.cjs); detached, or an attach the page
    refused, the banner shows it."""
    from luxacris.app import PlayerWindow
    from luxacris.attached_overlay import AttachedOverlay
    from luxacris.browser_bridge import BrowserBridge
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    store, switches = tmp_path / 'BrowserPlayer.ini', tmp_path / 'maintenance.ini'
    monkeypatch.setattr(release_check, '_store', lambda: QSettings(str(switches), QSettings.Format.IniFormat))
    read_only(store)
    read_only(switches)
    window = PlayerWindow()
    try:
        window.backend.journal = Journal()
        bridge = window.browser_bridge = BrowserBridge(window, name=f'luxacris-unit-{os.getpid()}-{id(window)}')
        bridge.overlay = window.attached_overlay = AttachedOverlay(window, Surface())
        wait("the start's reading", lambda: name(store) in checked)
        window.attached_overlay.attach()
        assert window.settings_banner.isHidden()
        assert bridge.handle({'action': 'status'})['settingsWarning'] == NOTICE
        release_check.set_enabled(False, window.settings_check)
        assert window.settings_banner.isHidden()
        assert bridge.handle({'action': 'status'})['settingsWarning'] == f'{NOTICE} {SWITCHES_NOTICE}'
        window.attached_overlay.detach(show=False)
        assert banner(window) == ('warning', f'{NOTICE} {SWITCHES_NOTICE}')       # the window's own again

        def refuse(hwnd):
            raise OSError('the surface refused the window')
        window.attached_overlay.surface.enter = refuse
        with pytest.raises(OSError):
            window.attached_overlay.attach()                                        # back without a detach
        assert banner(window) == ('warning', f'{NOTICE} {SWITCHES_NOTICE}')
    finally:
        read_only(store, on=False)
        read_only(switches, on=False)
        window.settings_menu.hide()
        window.close()


class Winreg:
    """winreg's stand-in: every call recorded; `refuse` answers OpenKeyEx with an error."""
    HKEY_CURRENT_USER, KEY_READ, KEY_WRITE = 'hkcu', 0x20019, 0x20006

    def __init__(self, refuse=None):
        self.refuse, self.calls = refuse, []

    def OpenKeyEx(self, *args):
        self.calls.append(('OpenKeyEx', *args))
        if self.refuse:
            raise self.refuse
        return self

    def Close(self):
        self.calls.append(('Close',))


class Store:
    """A registry store's stand-in, as Qt names its key, opened read-only or not."""

    def __init__(self, key, writable=False):
        self.key, self.writable = key, writable

    def isWritable(self):
        return self.writable

    def status(self):
        return QSettings.Status.NoError if self.writable else QSettings.Status.AccessError

    def format(self):
        return QSettings.Format.NativeFormat

    def fileName(self):
        return self.key


KEY = 'HKCU\\Software\\LuxAcris\\LocalPlayer'


@pytest.mark.parametrize('refuse, logged, shown', [
    (PermissionError(13, 'Access is denied', None, 5),
     f'Settings not saved: {KEY} cannot be written (Windows error 5 opening it for writing: Access is denied)',
     'Your settings are not being saved: Windows could not save them (Access is denied). Changes you make are not '
     'kept.'),
    (FileNotFoundError(2, 'The system cannot find the file specified', None, 2),
     f'Settings not saved: {KEY} cannot be written (Windows error 2 opening it for writing: the key is missing)',
     'Your settings are not being saved: Windows could not save them (the key is missing). Changes you make are '
     'not kept.'),
    (None, f'Settings not saved: a write to {KEY} failed',
     'Your settings are not being saved: a write to them failed. Changes you make are not kept.')])
def test_a_registry_store_is_logged_by_its_key_with_what_windows_answers(monkeypatch, refuse, logged, shown):
    """The key is opened for reading and writing as Qt opens it, nothing made; a key that opens now had a write
    fail for another reason."""
    fake = Winreg(refuse)
    monkeypatch.setitem(sys.modules, 'winreg', fake)
    monkeypatch.setattr(settings_check, 'open_key', OPEN_KEY)
    logs, says = [], []
    settings_check.SettingsCheck(logs.append, says.append).check(
        Store('\\HKEY_CURRENT_USER\\Software\\LuxAcris\\LocalPlayer'))
    assert fake.calls == [('OpenKeyEx', 'hkcu', 'Software\\LuxAcris\\LocalPlayer', 0,
                           fake.KEY_READ | fake.KEY_WRITE)] + ([] if refuse else [('Close',)])
    assert logs == [logged] and says == [shown]


@pytest.mark.parametrize('first', ['LocalPlayer', 'BrowserPlayer'])
def test_first_player_imports_only_saved_picture_choices_once(tmp_path, monkeypatch, first):
    from luxacris import app_ids
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    local = settings_check.open_store(app_ids.LOCAL_SCOPE)
    browser = settings_check.open_store(app_ids.BROWSER_SCOPE)
    old = {local: {'deband': False, 'motion': 'auto', 'volume': 75, 'addresses/headers': 'private'},
           browser: {'deband': True, 'motionRate': 60, 'display/peak': '600', 'speed': 1.5,
                     'display/refresh_sync': 'audio', 'userShaderTrial': 'private'}}
    for store, values in old.items():
        for key, value in values.items():
            store.setValue(key, value)
        store.sync()
    scopes = {scope[1]: scope for scope in (app_ids.LOCAL_SCOPE, app_ids.BROWSER_SCOPE)}
    settings = settings_check.PlayerSettings(scopes.pop(first), lambda _: None)
    imported = {'deband': False, 'motion': 'auto', 'motionRate': 60, 'display/peak': '600'}
    assert {k: settings.picture.value(k) for k in settings.picture.allKeys()} == {**imported, 'imported': True}
    assert settings.value('deband', True, bool) is False
    assert settings.value('motionRate', 0, int) == 60
    assert settings.value('denoise', False, bool) is False and not settings.contains('denoise')
    assert settings.value('display/peak') == '600'
    assert all({k: store.value(k) for k in store.allKeys()} == values for store, values in old.items())
    settings.remove('motionRate')
    settings.setValue('display/peak', '800')
    settings.sync()
    browser.setValue('denoise', True)       # a later run of the earlier version
    other = settings_check.PlayerSettings(scopes.popitem()[1], lambda _: None)
    assert not other.picture.contains('motionRate') and other.picture.contains('imported')
    assert other.value('display/peak') == '800' and not other.contains('denoise')
    assert other.value('motionRate', 0, int) == 0 and not other.contains('motionRate')
    assert 'motionRate' not in other.allKeys() and 'display/peak' in other.allKeys()
    assert browser.value('motionRate') == 60


@pytest.mark.parametrize('finished', [False, True])
def test_interrupted_first_import_can_restart_from_the_old_stores(tmp_path, monkeypatch, finished):
    import subprocess
    from luxacris import app_ids
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    local = settings_check.open_store(app_ids.LOCAL_SCOPE)
    browser = settings_check.open_store(app_ids.BROWSER_SCOPE)
    local.setValue('motion', 'smooth')
    browser.setValue('deband', False)
    local.sync()
    browser.sync()
    # Stop after the first copied key reaches disk, or just after the completed import returns.
    child = """
import os, sys
from PySide6.QtCore import QCoreApplication, QSettings
from luxacris import app_ids, settings_check
app = QCoreApplication([])
if sys.argv[1] == 'midway':
    write = QSettings.setValue
    def first_key(store, key, value):
        write(store, key, value)
        store.sync()
        os._exit(17)
    QSettings.setValue = first_key
settings = settings_check.PlayerSettings(app_ids.BROWSER_SCOPE, lambda _: None)
os._exit(17)
"""
    stopped = subprocess.run([sys.executable, '-c', child, 'done' if finished else 'midway'],
                             env={**os.environ, 'LUXACRIS_TEST_SETTINGS_DIR': str(tmp_path)},
                             creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
    assert stopped.returncode == 17
    picture = settings_check.open_store(app_ids.PICTURE_SCOPE)
    assert picture.value('motion') == 'smooth'
    assert picture.contains('imported') is finished and picture.contains('deband') is finished
    local.setValue('motion', 'off')
    browser.setValue('deband', True)
    restarted = settings_check.PlayerSettings(app_ids.LOCAL_SCOPE, lambda _: None)
    assert restarted.value('motion') == 'smooth'
    assert restarted.value('deband', True, bool) is (not finished)
    assert picture.contains('imported') and local.value('motion') == 'off'


@pytest.mark.parametrize('failed_store', ['LocalPlayer', 'BrowserPlayer', 'Picture'])
def test_first_import_retries_after_a_store_error(tmp_path, monkeypatch, failed_store):
    from luxacris import app_ids
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    local = settings_check.open_store(app_ids.LOCAL_SCOPE)
    browser = settings_check.open_store(app_ids.BROWSER_SCOPE)
    local.setValue('motion', 'auto')
    browser.setValue('motion', 'smooth')
    browser.setValue('deband', False)
    status = QSettings.status
    with monkeypatch.context() as failed:
        failed.setattr(QSettings, 'status', lambda store: QSettings.Status.AccessError
                       if Path(store.fileName()).stem == failed_store else status(store))
        attempt = settings_check.PlayerSettings(app_ids.LOCAL_SCOPE, lambda _: None)
        assert not attempt.picture.contains('imported')
        assert attempt.picture.contains('deband') is (failed_store == 'Picture')
        assert attempt.picture.contains('motion') is (failed_store != 'LocalPlayer')
    retry = settings_check.PlayerSettings(app_ids.BROWSER_SCOPE, lambda _: None)
    assert retry.picture.contains('imported') and retry.value('motion') == 'auto'
    assert retry.value('deband', True, bool) is False


def test_a_supplied_store_keeps_only_the_windows_own_picture_edits(tmp_path, monkeypatch):
    from luxacris import app_ids
    from luxacris.app import PlayerWindow
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    legacy = settings_check.open_store(app_ids.LOCAL_SCOPE)
    legacy.setValue('display/peak', 400)
    supplied = settings_check.ini_store(tmp_path / 'isolated.ini')
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=supplied)
    try:
        assert not window.settings.contains('display/peak')
        supplied.setValue('display/room', 'dim')
        supplied.setValue('sharpen', True)
        window.set_display_setup(peak=600)
    finally:
        window.close()
    assert supplied.value('display/peak', 0, int) == 600 and supplied.value('display/room') == 'dim'
    assert supplied.value('sharpen', False, bool) is True
    assert not supplied.contains('imported') and not (tmp_path / 'Picture.ini').exists()


def test_windows_share_picture_edits_and_keep_window_settings_separate(tmp_path, monkeypatch):
    from luxacris.app import PlayerWindow
    from luxacris.local_app import LocalPlayerWindow
    from luxacris import app_ids
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_args, **_kw: None)
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    # A previous browser session used a fine Deband setting outside the local player's strength presets.
    settings_check.open_store(app_ids.BROWSER_SCOPE).setValue('grain', 11)
    local, youtube = LocalPlayerWindow(), PlayerWindow()
    try:
        local.volume.setValue(31)
        youtube.volume.setValue(17)
        local.set_display_setup(peak=600)
        youtube.set_display_setup(room='dim')
        local.set_picture({'sharpen': True, 'sharpener': 'High'})
        youtube.set_picture({'motion': 'Smooth', 'chroma': 'bilinear'})
    finally:
        youtube.close()
        local.close()
    youtube, local = PlayerWindow(), LocalPlayerWindow()
    try:
        for window in (youtube, local):
            assert window.display_setup().peak == 600 and window.display_setup().room == 'dim'
            assert window.sharpen.isChecked() and window.sharpener.currentText() == 'High'
            assert window.motion.currentText() == 'Smooth' and window.rescale_policy.chroma == 'bilinear'
        assert (local.volume.value(), youtube.volume.value()) == (31, 17)
        assert local.grain.value() == youtube.grain.value() == 11
        local.set_picture({'motion': 'Auto'})
    finally:
        local.close()
        youtube.close()
    youtube = PlayerWindow()
    try:
        assert youtube.motion_auto
    finally:
        youtube.close()


def test_choosing_a_preset_replaces_all_its_picture_values_in_the_other_player(tmp_path, monkeypatch):
    from luxacris.app import PlayerWindow
    from luxacris.local_app import LocalPlayerWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_args, **_kw: None)
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    local, youtube = LocalPlayerWindow(), PlayerWindow()
    try:
        # The local window already has Debanding on. The named preset also keeps it on.
        local.presets.command({'op': 'new'})
        named = local.presets.chosen
        youtube.set_picture({'deband': False})
        youtube.close()
        local.presets.command({'op': 'choose', 'id': named})
        other = PlayerWindow()
        try:
            assert other.presets.chosen == named and other.deband.isChecked()
        finally:
            other.close()
    finally:
        youtube.close()
        local.close()
