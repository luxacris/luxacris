# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Settings that cannot be saved are said (luxacris.settings_check), in both players: a store that cannot be
written, at the start or after a write, is named in the player log (with what Windows answers for a registry key)
and the window's Warning says what is not kept, on its settings banner or, attached to the browser's page, in the
page's note. No test opens a registry key: stores are files of the test's own, made read-only, and a registry
store is a stand-in (tests/conftest.py refuses any key a test does not answer for)."""
import json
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
from test_local_player import make_window, media, no_display_probe  # noqa: F401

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
    from luxacris import app_ids, audio_menu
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
    assert {k: settings.picture.value(k) for k in settings.picture.allKeys()} == {
        **imported, 'imported': True, 'joined/display/hdr_switch': True,
        **{f'joined/{key}': True for key in (*audio_menu.SHARED, *settings_check.SCREENSHOT_KEYS,
                                             *settings_check.YTDLP_KEYS)}}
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


@pytest.mark.parametrize('made', [False, True], ids=['shared store made now', 'shared store made before'])
def test_a_shared_key_that_joined_later_is_taken_once_with_the_saved_choice(tmp_path, monkeypatch, made):
    """Turn on Windows HDR for HDR video joined the shared choices after the shared store's first import: the local
    player's saved Off is taken into it once, whether that store is made now or was made before it joined; once
    taken, a value the shared store holds is kept and the player's own store is not read for it again."""
    from luxacris import app_ids, local_hdr
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    local = settings_check.open_store(app_ids.LOCAL_SCOPE)
    local.setValue(local_hdr.SETTING, 'off')
    local.sync()
    browser = settings_check.open_store(app_ids.BROWSER_SCOPE)      # a probe's seed: the local player's comes first
    browser.setValue(local_hdr.SETTING, 'on')
    browser.sync()
    if made:
        shared = settings_check.open_store(app_ids.PICTURE_SCOPE)
        shared.setValue('imported', True)
        shared.sync()
    youtube = settings_check.PlayerSettings(app_ids.BROWSER_SCOPE, lambda _: None)
    assert youtube.value(local_hdr.SETTING) == 'off'
    youtube.setValue(local_hdr.SETTING, 'on')
    youtube.sync()
    assert settings_check.PlayerSettings(app_ids.LOCAL_SCOPE, lambda _: None).value(local_hdr.SETTING) == 'on'
    youtube.remove(local_hdr.SETTING)
    youtube.sync()
    assert not settings_check.PlayerSettings(app_ids.LOCAL_SCOPE, lambda _: None).contains(local_hdr.SETTING)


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


@pytest.fixture
def windows(tmp_path, monkeypatch):
    from luxacris.app import PlayerWindow
    from luxacris.local_app import LocalPlayerWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_args, **_kw: None)
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    opened = []

    def make(local=False):
        window = LocalPlayerWindow() if local else PlayerWindow()
        opened.append(window)
        return window

    yield make
    for window in reversed(opened):
        window.close()


@pytest.mark.parametrize('local_closes_first', [False, True])
def test_the_latest_picture_edit_is_visible_before_and_after_either_close_order(windows, local_closes_first):
    local, youtube = windows(True), windows()
    local.set_picture({'sharpen': True, 'sharpener': 'Low', 'chroma': 'bilinear'})
    youtube.set_picture({'sharpener': 'High', 'rescaleDoubleFrom': 3.0})
    youtube.presets.command({'op': 'save'})

    def check(window):
        assert window.sharpen.isChecked() and window.sharpener.currentText() == 'High'
        assert (window.rescale_policy.chroma, window.rescale_policy.double_above) == ('bilinear', 3.0)
        assert window.presets.changed() == {}

    check(windows(True))
    first, second = (local, youtube) if local_closes_first else (youtube, local)
    first.close()
    second.close()
    check(windows())


def test_a_level_set_in_one_player_is_the_others_too(windows):
    windows(True).set_picture({'brightness': -5, 'saturation': 120})
    youtube = windows()
    assert (youtube.brightness.value(), youtube.contrast.value(), youtube.saturation.value()) == (-5, 100, 120)


def test_a_new_window_reads_an_open_players_edits_before_save_to_preset(windows):
    youtube = windows()
    enabled = not youtube.sharpen.isChecked()
    youtube.sharpen.setChecked(enabled)
    youtube.set_picture({'sharpener': 'High', 'motion': 'Smooth', 'rescaleDoubleFrom': 3.0})
    youtube.set_display_setup(peak=600)
    local = windows(True)
    assert local.sharpen.isChecked() == enabled and local.sharpener.currentText() == 'High'
    assert local.motion.currentText() == 'Smooth' and local.rescale_policy.double_above == 3.0
    assert local.display_setup().peak == 600 and local.presets.changed()
    local.set_display_setup(peak=800, room='dim')
    youtube.set_display_setup(peak=600)
    youtube.set_picture({'motion': 'Off'})
    again = windows()
    assert again.motion.currentText() == 'Off' and again.motion_mode == 'Smooth'
    assert (again.display_setup().peak, again.display_setup().room) == (600, 'dim')


def test_each_edit_belongs_to_the_preset_in_effect_in_its_window(windows):
    from luxacris.presets import DEFAULTS
    local, youtube = windows(True), windows()
    youtube.presets.command({'op': 'new'})
    named = youtube.presets.chosen
    local.set_picture({'denoise': True, 'chroma': 'bilinear'})
    youtube.set_picture({'sharpener': 'High'})
    again = windows()
    assert again.presets.effect == named and not again.denoise.isChecked()
    assert again.rescale_policy.chroma != 'bilinear' and again.sharpener.currentText() == 'High'
    again.presets.command({'op': 'choose', 'id': DEFAULTS})
    assert again.denoise.isChecked() and again.rescale_policy.chroma == 'bilinear'
    local.set_picture({'deband': False})
    youtube.set_picture({'rescaleDoubleFrom': 3.0})
    again.presets.command({'op': 'choose', 'id': named})
    assert again.rescale_policy.double_above == 3.0 and again.sharpener.currentText() == 'High'
    assert again.deband.isChecked()


def test_a_named_deband_strength_replaces_the_fine_pair_in_both_players(windows):
    youtube = windows()
    youtube.strength.setValue(70)
    youtube.grain.setValue(11)
    local = windows(True)
    assert (local.strength.value(), local.grain.value()) == (70, 11)
    local.set_picture({'debandStrength': 'Strong'})
    assert (local.strength.value(), local.grain.value()) == (48, 6)
    local.set_picture({'debandStrength': 'Balanced'})
    for window in (local, windows()):
        assert (window.strength.value(), window.grain.value()) == (32, 4)
    youtube.strength.setValue(71)
    assert local.settings.value('fine/balanced/strength', 0, int) == 71
    local.set_picture({'debandStrength': 'Balanced'})
    assert windows().strength.value() == 32


def test_a_refused_write_to_the_shared_picture_store_warns_the_window(windows, monkeypatch, checked):
    window = windows()
    picture = window.settings.picture
    wait('initial reading', lambda: settings_check.where(picture) in checked)
    writable = QSettings.isWritable
    monkeypatch.setattr(QSettings, 'isWritable', lambda s: False if s is picture else writable(s))
    window.set_picture({'denoise': True})
    wait('warning after the edit', lambda: window.settings_unsaved)
    assert banner(window)[1] == NOTICE


@pytest.mark.parametrize('local', [False, True])
def test_close_flushes_both_stores_without_writing_a_picture_choice(windows, monkeypatch, local):
    window = windows(local)
    settings = window.settings
    writes, flushes = [], []
    for name in ('setValue', 'remove'):
        method = getattr(QSettings, name)
        def record(store, key, *args, call=method):
            if store is settings.picture:
                writes.append(key)
            return call(store, key, *args)
        monkeypatch.setattr(QSettings, name, record)
    sync = QSettings.sync
    def flush(store):
        flushes.append(store)
        return sync(store)
    monkeypatch.setattr(QSettings, 'sync', flush)
    window.close()
    assert not writes
    assert {settings.private, settings.picture} <= set(flushes)


def test_the_two_window_stores_route_each_kind_of_choice(windows):
    local, youtube = windows(True).settings, windows().settings
    picture_keys = set("""deinterlace denoise denoiser denoiseTemporal artifacts restorer deband debander
        deband_strength brightness contrast saturation rescale rescalePolicy motion motionMode motionRate sharpen sharpener
        dither gpuFit view/auto_crop presets/defaults presets/chosen""".split())
    picture_keys.update('display/' + k for k in """mode tone_mapper peak input_range output_range dolby_vision
        enhancement_layer tone_curve tone_peak_detect tone_contrast scene_ahead dv_offsets dv_trims dv_levels
        sdr_mode sdr_white sdr_peak sdr_wide sub_white icc_mode icc_file room hdr_switch""".split())
    picture_keys.update('audio/' + k for k in 'night volume_max device delays'.split())     # the sound's too
    picture_keys.update('screenshot/' + k for k in 'format hdr hdr_output folder'.split())    # and the screenshots'
    picture_keys.update('ytdlp/' + k for k in 'user_config signin browser sites profile container'.split())  # yt-dlp's
    assert picture_keys == local.picture_keys
    picture_keys.update("pipeline/" + k for k in ("double_from", "shrink", "enlarge", "chroma", "double"))
    picture_keys.update("fine/balanced/" + k for k in ("strength", "grain"))
    picture_keys.update("working/p1/" + k for k in tuple(picture_keys) if not k.startswith(("display/", "presets/")))
    for key in picture_keys:
        local.setValue(key, 'saved picture')
        assert youtube.value(key) == 'saved picture' and not local.private.contains(key), key
    private_keys = """windowGeometry window/on_top height speed volume userShaderTrial keys/play previews/mode
        home/tour_done display/refresh_match display/refresh_every_frame display/refresh_hold display/refresh_sync
        audio/passthrough audio/channels audio/exclusive audio/encode_ac3
        audio/output_path audio/silence audio/wait_open audio/release_paused
        audio/replaygain languages/audio languages/subtitles subtitles/mode subtitles/scale
        subtitles/position subtitles/position_bars subtitles/text_colour subtitles/text_edge subtitles/text_outline
        subtitles/text_ass queue/items
        queue/repeat queue/shuffle library/seasons library/folder library/autoplay shell/removed addresses/headers
        addresses/header_sites addresses/recent_on addresses/recent ytdlp/quality ytdlp/extra""".split()
    for key in private_keys:
        youtube.setValue(key, 'window choice')
        assert youtube.private.value(key) == 'window choice' and not youtube.picture.contains(key), key
        assert local.value(key) != 'window choice', key


def test_the_first_copy_merges_rescale_and_preset_working_fields(tmp_path, monkeypatch):
    from luxacris import app_ids, config
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    local, youtube = (settings_check.open_store(scope) for scope in (app_ids.LOCAL_SCOPE, app_ids.BROWSER_SCOPE))
    bands = config.rescale_overrides(config.rescale_policy({'bands': config.rescale_bands(3.0)}))['bands']
    first = {'rescalePolicy': {'chroma': 'bilinear'}, 'presets/changes': {
        'p1': {'post': {'sharpen': True, 'deband': False}}, 'p2': {'pipeline': {'chroma': 'bilinear'}}}}
    second = {'rescalePolicy': {'chroma': 'spline36', 'bands': bands}, 'presets/changes': {
        'p1': {'post': {'deband': True, 'denoise': True}, 'pipeline': {'bands': bands}},
        'p3': {'post': {'denoise': True}}}}
    for store, values in ((local, first), (youtube, second)):
        for key, record in values.items():
            store.setValue(key, json.dumps(record))
        store.sync()
    for scope in (app_ids.BROWSER_SCOPE, app_ids.LOCAL_SCOPE):
        settings = settings_check.PlayerSettings(scope, lambda _: None)
        assert settings.value('pipeline/chroma') == 'bilinear' and settings.value('pipeline/double_from', 0, float) == 3
        assert settings.value('working/p1/sharpen', False, bool) and not settings.value('working/p1/deband', True, bool)
        assert settings.value('working/p1/denoise', False, bool) and settings.value('working/p1/pipeline/double_from', 0, float) == 3
        assert settings.value('working/p2/pipeline/chroma') == 'bilinear' and settings.value('working/p3/denoise', False, bool)
    for store, values in ((local, first), (youtube, second)):
        assert {k: json.loads(store.value(k)) for k in store.allKeys()} == values


@pytest.mark.parametrize('same', [False, True])
def test_upgrading_keeps_the_working_picture_under_each_original_preset(tmp_path, windows, same):
    from luxacris import app_ids, config, presets as ps
    before = config.rescale_data(config.rescale_policy({'bands': config.rescale_bands(2.0)}))
    a = ps.Preset('a', 'Films', {'post': {'sharpen': True}, 'pipeline': before})
    b = ps.Preset('b', 'Streams', {'post': {'sharpen': True}, 'pipeline': before})
    shared = settings_check.open_store(app_ids.PRESETS_SCOPE)
    shared.setValue('library', ps.dump_library(ps.Library(presets=(a, b))))
    shared.sync()
    local = settings_check.open_store(app_ids.LOCAL_SCOPE)
    browser = settings_check.open_store(app_ids.BROWSER_SCOPE)
    for store, pid, gate, shrink in ((local, 'a', 2.0, False), (browser, 'a' if same else 'b', 1.8 if same else 3.0, True)):
        store.setValue('presets/chosen', pid)
        store.setValue('sharpen', True)
        store.setValue('rescalePolicy', json.dumps({'bands': config.rescale_data(config.rescale_policy(
            {'bands': config.rescale_bands(gate, shrink)}))['bands']}))
    local.setValue('denoise', False)
    local.setValue('presets/changes', json.dumps({'b': {'post': {'sharpener': 'high'}}}))
    browser.setValue('denoise', True)
    browser.setValue('sharpen', False)
    browser.setValue('deband_strength', 'strong')
    browser.setValue('strength', 67)
    local.setValue('grain', 11)
    browser.setValue('sharpener', 'low')
    browser.setValue('deband', False)
    original = [{k: s.value(k) for k in s.allKeys()} for s in (local, browser)]
    local.sync()
    browser.sync()
    window = windows()
    assert window.presets.chosen == 'a' and not window.denoise.isChecked()
    assert window.rescale_policy.double_above == 2.0
    assert window.rescale_policy.bands[0].chain == ()
    assert window.deband.isChecked() != same
    assert window.sharpen.isChecked()
    assert window.deband_fine('Balanced')[1] == 11
    if same:
        assert window.deband_fine('Strong')[0] == 67
    assert not window.settings.contains('working/a/sharpen')     # the definition supplies it
    window.presets.command({'op': 'choose', 'id': 'b'})
    assert window.sharpener.currentText() == 'High'
    assert window.denoise.isChecked() != same
    if not same:
        assert not window.sharpen.isChecked() and window.deband_fine('Strong')[0] == 67
    assert window.rescale_policy.double_above == (2.0 if same else 3.0)
    assert [{k: s.value(k) for k in s.allKeys()} for s in (local, browser)] == original


def test_a_new_source_reads_changes_to_the_same_or_a_different_preset(windows, monkeypatch, media):
    from luxacris import config, local_film
    from test_local_player import Fake, load
    youtube, local = windows(), windows(True)
    youtube.source = 'https://youtu.be/aqz-KE-bpKQ'
    local.set_picture({'deband': False})
    local.set_display_setup(peak=600)
    local.presets.command({'op': 'save'})
    youtube._event({'event': 'start-file'})
    assert not youtube.deband.isChecked() and youtube.display_setup().peak == 600
    youtube.presets.command({'op': 'new'})
    youtube.set_picture({'sharpener': 'High'})
    fake = Fake()
    monkeypatch.setattr(local.backend, 'command', fake.command)
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda _: True))
    local._ready()
    one = media[1]['Ep 1.mkv']
    youtube.set_picture({'rescaleDoubleFrom': 3.0})
    youtube.set_display_setup(tone_curve='spline')
    stored = config.rescale_data(config.RescalePolicy(config.rescale_bands(3.0, downscale=False)))
    local.library.record(one, 0.0, 1000.0, extras={'picture': {'pipeline': {'bands': stored['bands']}}})
    load(local, fake, one)
    assert local.rescale_policy.double_above == 3.0 and local.rescale_policy.bands[0].chain == ()
    assert local.display_setup().tone_curve == 'spline'
    assert 'hdr' not in local_film.feature_of(local).own()
    assert local.presets.effect == youtube.presets.chosen and local.sharpener.currentText() == 'High'
    local.set_picture({'denoise': True})
    youtube.set_picture({'deband': True})
    load(local, fake, media[1]['Ep 2.mkv'])
    assert local.deband.isChecked() and not local.denoise.isChecked()
    load(local, fake, media[1]['Ep 1.mkv'])
    assert local.denoise.isChecked() and local.deband.isChecked()


def test_a_source_start_reads_working_choices_under_rules_and_announces_a_removed_rule(windows, monkeypatch):
    from luxacris.picture_status import Scaling
    from luxacris.presets import DEFAULTS
    youtube, local = windows(), windows(True)
    youtube.presets.command({'op': 'new'})
    sd = youtube.presets.effect
    youtube.presets.command({'op': 'choose', 'id': DEFAULTS})
    youtube.presets.command({'op': 'rule', 'condition': 'sd', 'preset': sd})

    def video():
        youtube._event({'event': 'start-file'})
        youtube.video_params = {'w': 720, 'h': 576, 'gamma': 'bt.1886'}
        youtube.scale_state = Scaling((720, 576), (1920, 1080))
        youtube.presets.video_known()

    video()
    assert youtube.presets.effect == sd and youtube.sharpen.isChecked()
    local.presets.command({'op': 'choose', 'id': sd})
    local.set_picture({'sharpen': False})
    local.presets.command({'op': 'choose', 'id': DEFAULTS})
    notes, messages = [], []
    monkeypatch.setattr(youtube, '_player_note', notes.append)
    monkeypatch.setattr(youtube, 'show_text', lambda text, *_: messages.append(text))
    video()
    assert youtube.presets.effect == sd and not youtube.sharpen.isChecked()
    assert not [n for n in notes if n.startswith('Presets:')]
    assert not [m for m in messages if m.startswith('Preset:')]
    local.presets.command({'op': 'rule', 'condition': 'sd', 'preset': None})
    video()
    assert youtube.presets.effect == DEFAULTS and youtube.sharpen.isChecked()
    assert [n for n in notes if n.startswith('Presets:')] == ['Presets: Defaults (chosen in the menu)']
    assert [m for m in messages if m.startswith('Preset:')] == ['Preset: Defaults']


def test_back_to_preset_reads_defaults_saved_in_the_other_window(windows):
    local, youtube = windows(True), windows()
    youtube.set_picture({'deband': False})
    youtube.presets.command({'op': 'save'})
    local.presets.command({'op': 'back'})
    assert not local.deband.isChecked()
    assert not windows().presets.changed()


def test_each_rescale_control_keeps_the_edits_of_the_other_window(windows, monkeypatch):
    from luxacris import rescale_pipeline
    first = windows(True)
    first.set_picture({'rescaleDoubleFrom': 2.0})
    other = windows()
    first.set_picture({'rescaleShrink': 'plain'})
    with pytest.raises(ValueError):
        other.change_rescale('double_from', 1.6)    # another window already chose Mitchell
    written = []
    for method in ('setValue', 'remove'):
        write = getattr(other.settings, method)
        def record(key, *args, write=write):
            written.append(key)
            return write(key, *args)
        monkeypatch.setattr(other.settings, method, record)
    other.set_picture({'rescaleDoubleFrom': 3.0})
    assert written == ['pipeline/double_from']
    assert rescale_pipeline.fields(windows().rescale_policy)[:3] == (3.0, 'plain', 'upscale')
    other.set_picture({'rescaleDoubleFrom': None, 'rescaleEnlarge': 'plain'})
    first.set_picture({'rescaleShrink': 'downscale'})
    assert rescale_pipeline.fields(windows().rescale_policy)[:3] == (float('inf'), 'downscale', 'plain')



@pytest.mark.parametrize('local_chroma, youtube_chroma, youtube_gate, expected_chroma, expected_gate', [
    (None, 'bilinear', 1.8, 'bilinear', 1.8),
    ('bilinear', 'spline36', None, 'bilinear', 1.6),
    (None, None, None, 'chroma', 1.6),
])
def test_import_of_explicit_and_omitted_selected_rescale_choices(
        windows, local_chroma, youtube_chroma, youtube_gate, expected_chroma, expected_gate):
    from luxacris import app_ids, config, presets as ps
    before = config.rescale_data(config.RescalePolicy(config.rescale_bands(2.0), chroma='spline36', double=config.DOUBLER_MAX))
    shared = settings_check.open_store(app_ids.PRESETS_SCOPE)
    shared.setValue('library', ps.dump_library(ps.Library(presets=(ps.Preset('a', 'Film', {'pipeline': before}),))))
    shared.sync()
    for scope, chroma, gate in ((app_ids.LOCAL_SCOPE, local_chroma, None),
                                (app_ids.BROWSER_SCOPE, youtube_chroma, youtube_gate)):
        store = settings_check.open_store(scope)
        store.setValue('presets/chosen', 'a')
        pipeline = {'chroma': chroma} if chroma else {}
        if chroma:
            pipeline['double'] = config.DOUBLER_STREAM if chroma == 'bilinear' else config.DOUBLER_MAX
        if gate:
            pipeline.update(config.rescale_overrides(config.RescalePolicy(config.rescale_bands(gate))))
        if pipeline:
            store.setValue('rescalePolicy', json.dumps(pipeline))
        store.sync()
    policy = windows().rescale_policy
    assert (policy.chroma, policy.double_above) == (expected_chroma, expected_gate)
    assert policy.double == (config.DOUBLER_STREAM if expected_chroma == 'bilinear' else config.DOUBLER)


def test_an_inactive_presets_omitted_fields_follow_its_saved_definition(windows):
    from luxacris import app_ids, config, presets as ps
    before = config.rescale_data(config.RescalePolicy(config.rescale_bands(2.0), chroma='spline36'))
    shared = settings_check.open_store(app_ids.PRESETS_SCOPE)
    preset = ps.Preset('a', 'Film', {'pipeline': before})
    shared.setValue('library', ps.dump_library(ps.Library(presets=(preset,))))
    shared.sync()
    local = settings_check.open_store(app_ids.LOCAL_SCOPE)
    local.setValue('presets/chosen', ps.DEFAULTS)
    local.setValue('presets/changes', json.dumps({'a': {'pipeline': {'chroma': 'bilinear'}}}))
    local.sync()
    window = windows()
    window.presets.command({'op': 'choose', 'id': 'a'})
    assert (window.rescale_policy.chroma, window.rescale_policy.double_above) == ('bilinear', 2.0)


def test_imported_band_fields_equal_to_the_preset_follow_a_later_saved_definition(windows):
    from luxacris import app_ids, config, presets as ps
    shared = settings_check.open_store(app_ids.PRESETS_SCOPE)

    def saved_preset(gate):
        policy = config.RescalePolicy(config.rescale_bands(gate))
        preset = ps.Preset('a', 'Film', {'pipeline': config.rescale_data(policy)})
        shared.setValue('library', ps.dump_library(ps.Library(presets=(preset,))))
        shared.sync()

    saved_preset(2.0)
    local = settings_check.open_store(app_ids.LOCAL_SCOPE)
    local.setValue('presets/chosen', 'a')
    policy = config.RescalePolicy(config.rescale_bands(2.0, downscale=False))
    local.setValue('rescalePolicy', json.dumps(config.rescale_overrides(policy)))
    local.sync()
    first = windows()
    assert first.rescale_policy.double_above == 2.0 and first.rescale_policy.bands[0].chain == ()
    first.close()
    # A previous version still publishes into the same named preset library.
    saved_preset(3.0)
    reopened = windows()
    assert reopened.rescale_policy.double_above == 3.0 and reopened.rescale_policy.bands[0].chain == ()


def test_a_named_presets_shrink_edit_and_back_to_preset(windows):
    youtube = windows()
    youtube.set_picture({'rescaleDoubleFrom': 2.0})
    youtube.presets.command({'op': 'save'})
    youtube.presets.command({'op': 'new'})
    named = youtube.presets.effect
    youtube.set_picture({'rescaleShrink': 'plain'})
    local = windows(True)
    assert local.presets.effect == named and local.rescale_policy.bands[0].chain == ()
    local.presets.command({'op': 'choose', 'id': 'defaults'})
    assert local.rescale_policy.bands[0].chain == ('downscale',)
    local.presets.command({'op': 'choose', 'id': named})
    local.presets.command({'op': 'back'})
    assert windows().rescale_policy.bands[0].chain == ('downscale',)


def test_next_source_reads_the_mode_the_motion_switch_will_restore(windows):
    local = windows(True)
    local.set_picture({'motion': 'Partial'})
    local.set_picture({'motion': 'Off'})
    youtube = windows()
    assert youtube.motion_mode == 'Partial'
    local.set_picture({'motion': 'Smooth'})
    local.set_picture({'motion': 'Off'})
    youtube._event({'event': 'start-file'})
    assert (youtube.motion.currentText(), youtube.motion_mode) == ('Off', 'Smooth')


def test_fine_controls_belong_to_their_strength_and_preset(windows):
    from luxacris.presets import DEFAULTS
    youtube, local = windows(), windows(True)
    local.set_picture({'debandStrength': 'Strong'})
    local.strength.setValue(67)
    youtube.strength.setValue(70)       # still on Balanced in the same preset
    assert windows().strength.value() == 67
    local.presets.command({'op': 'new'})
    assert windows().strength.value() == 67
    local.set_picture({'debandStrength': 'Balanced'})
    local.grain.setValue(12)
    youtube.grain.setValue(11)
    assert windows().grain.value() == 12
    local.presets.command({'op': 'choose', 'id': DEFAULTS})
    assert local.deband_fine('Balanced') == (70, 11)


def test_the_sound_choices_are_one_set_for_both_players(tmp_path, monkeypatch):
    """Night mode, Maximum volume, Output device and Audio delay (audio_menu.SHARED) joined the shared choices after
    the shared store was made: the local player's saved ones are taken into it once; then either player's change is
    the other's. The rest of the local player's sound setup stays its own."""
    from luxacris import app_ids, audio_menu
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    local = settings_check.open_store(app_ids.LOCAL_SCOPE)
    saved = {'audio/night': 'light', 'audio/volume_max': '150', 'audio/device': 'wasapi/{tv}',
             'audio/delays': '{"wasapi/{tv}|pcm": 0.1}'}
    for key, value in {**saved, 'audio/passthrough': 'ac3'}.items():
        local.setValue(key, value)
    local.sync()
    shared = settings_check.open_store(app_ids.PICTURE_SCOPE)
    shared.setValue('imported', True)
    shared.sync()
    youtube = settings_check.PlayerSettings(app_ids.BROWSER_SCOPE, lambda _: None)
    assert set(audio_menu.SHARED) == set(saved)
    assert {key: youtube.value(key) for key in saved} == saved and youtube.value('audio/passthrough') is None
    youtube.setValue('audio/night', 'strong')
    youtube.sync()
    again = settings_check.PlayerSettings(app_ids.LOCAL_SCOPE, lambda _: None)
    assert again.value('audio/night') == 'strong' and again.value('audio/passthrough') == 'ac3'
    local.setValue('audio/night', 'off')            # the player's own store is not read for it again
    local.sync()
    assert settings_check.PlayerSettings(app_ids.LOCAL_SCOPE, lambda _: None).value('audio/night') == 'strong'


def test_browser_sign_in_and_the_users_config_are_one_set_for_both_players(tmp_path, monkeypatch):
    """Browser sign-in's choices and Use my yt-dlp config and plugins (settings_check.YTDLP_KEYS) joined the shared
    choices after the shared store was made: the local player's saved ones are taken into it once; then either
    player's change is the other's. The local player's other yt-dlp choices stay its own."""
    from luxacris import app_ids
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    local = settings_check.open_store(app_ids.LOCAL_SCOPE)
    saved = {'ytdlp/signin': 'true', 'ytdlp/browser': 'firefox', 'ytdlp/sites': 'youtube.com',
             'ytdlp/profile': 'k3x9.default', 'ytdlp/container': 'none', 'ytdlp/user_config': 'true'}
    for key, value in {**saved, 'ytdlp/extra': '--geo-bypass'}.items():
        local.setValue(key, value)
    local.sync()
    shared = settings_check.open_store(app_ids.PICTURE_SCOPE)
    shared.setValue('imported', True)
    shared.sync()
    youtube = settings_check.PlayerSettings(app_ids.BROWSER_SCOPE, lambda _: None)
    assert set(settings_check.YTDLP_KEYS) == set(saved)
    assert {key: youtube.value(key) for key in saved} == saved and youtube.value('ytdlp/extra') is None
    youtube.setValue('ytdlp/signin', False)
    youtube.sync()
    again = settings_check.PlayerSettings(app_ids.LOCAL_SCOPE, lambda _: None)
    assert again.value('ytdlp/signin', True, bool) is False and again.value('ytdlp/extra') == '--geo-bypass'
