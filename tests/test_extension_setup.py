# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import ctypes
import json

import dataclasses
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QRadioButton, QWidget

from conftest import background_window
from luxacris import component_updates, extension_setup, local_ytdlp, mpv_updates, ytdlp
from luxacris.ytdlp import Copy
from test_local_player import make_window
from test_local_ytdlp import DOWNLOADED, copies, installed  # noqa: F401 (fixtures; copies: each copy the test's)


@pytest.fixture
def guide(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    installed, configured = {'edge', 'chrome'}, set()
    monkeypatch.setattr(extension_setup, 'browser_installed', lambda browser: browser in installed)
    monkeypatch.setattr(extension_setup, 'connection_configured', lambda root, browser: browser in configured)
    monkeypatch.setattr(extension_setup, 'high_contrast', lambda: False)
    monkeypatch.setattr(component_updates, 'cache_root', lambda: tmp_path / 'Updates')
    monkeypatch.setattr(component_updates, 'enabled', lambda: True)
    mpv_setting = []
    monkeypatch.setattr(mpv_updates, 'enabled', lambda: not mpv_setting or mpv_setting[-1])
    monkeypatch.setattr(mpv_updates, 'set_enabled', lambda on, check=None: mpv_setting.append(on) or True)
    root = tmp_path / 'app'
    (root / 'edge-extension').mkdir(parents=True)
    (root / 'edge-extension' / 'manifest.json').write_text('{}')
    windows = []

    def make(**kwargs):
        window = extension_setup.ExtensionSetup(root=root, **kwargs)
        background_window(window)
        windows.append(window)
        return window
    make.installed, make.configured, make.root, make.app = installed, configured, root, app
    make.mpv_setting = mpv_setting
    yield make
    for window in windows:
        window.close()
        window.deleteLater()
    app.processEvents()


def test_opens_on_the_browser_whose_connection_was_installed(guide):
    guide.configured.add('chrome')
    window = guide()
    assert window.tabs.currentIndex() == 1
    assert window.address.text() == 'chrome://extensions'
    assert window.connection.isHidden()


def test_opens_on_an_installed_browser_when_no_connection_exists(guide):
    guide.installed.discard('edge')
    window = guide()
    assert window.address.text() == 'chrome://extensions'
    assert 'Run the installer again and select the Chrome connection' in window.connection.text()
    window.tabs.setCurrentIndex(0)
    assert window.address.text() == 'edge://extensions'
    assert window.connection.text() == 'Microsoft Edge was not found on this PC. Install it, or choose another browser.'
    assert guide(browser='edge').tabs.currentIndex() == 0


def test_steps_follow_each_browser_layout(guide):
    window = guide(browser='edge')
    assert 'Paste this address into Edge' in window.step_one.text()
    assert 'left sidebar' in window.step_two.text()
    window.tabs.setCurrentIndex(1)
    assert 'Paste this address into Chrome' in window.step_one.text()
    assert 'top-right corner' in window.step_two.text()
    window.copy_address.click()
    assert guide.app.clipboard().text() == 'chrome://extensions'
    assert window.copy_address.text() == 'Copied'


def test_missing_extension_files_are_reported(guide):
    window = guide()
    assert window.missing.isHidden() and window.open_folder.isEnabled()
    (guide.root / 'edge-extension' / 'manifest.json').unlink()
    (guide.root / 'edge-extension').rmdir()

    class Windows(QObject):
        shown = []

        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Show and obj.isWidgetType() and obj.isWindow():
                self.shown.append(obj)
            return False
    watcher = Windows()
    guide.app.installEventFilter(watcher)
    try:
        window = guide()
    finally:
        guide.app.removeEventFilter(watcher)
    # The warning must not open as its own window before joining the guide.
    assert watcher.shown == []
    assert not window.missing.isHidden()
    assert not window.open_folder.isEnabled()


def test_firefox_shows_the_signed_file_steps_and_the_connection_separately(guide):
    guide.installed.clear()
    guide.installed.add('firefox')
    window = guide()
    assert window.tabs.tabText(window.tabs.currentIndex()) == 'Mozilla Firefox'
    assert window.chromium_steps.isHidden() and window.chromium_help.isHidden()
    assert not window.firefox_steps.isHidden()
    assert 'needs Mozilla’s signature' in window.firefox_steps.text()
    assert 'Install Add-on From File' not in window.firefox_steps.text()
    assert 'select the Firefox connection' in window.connection.text()
    guide.configured.add('firefox')
    window.refresh_browser()
    assert window.connection.isHidden() and 'Your Firefox connection is ready.' in window.firefox_steps.text()
    assert window.next_note.isHidden()
    (guide.root / 'build-info.json').write_text('{"firefox":{"compatible":"1.0.2"}}')
    window = guide()
    assert 'Install Add-on From File' in window.firefox_steps.text() and '1.0.2' in window.firefox_steps.text()
    window.tabs.setCurrentIndex(0)
    assert window.firefox_steps.isHidden() and not window.chromium_steps.isHidden()


def test_the_steps_say_what_private_windows_need_in_each_browser(guide):
    """The switch shows in a private window only once the browser allows the extension there: under step 4 in its
    browser's words, and in Firefox's steps once an add-on is offered."""
    window = guide(browser='edge')
    assert window.private_note.text() == ('In InPrivate windows the switch shows once you allow the extension there: '
                                          'Details on its card, then Allow in InPrivate.')
    window.tabs.setCurrentIndex(1)
    assert window.private_note.text() == ('In incognito windows the switch shows once you allow the extension there: '
                                          'Details on its card, then Allow in Incognito.')
    firefox = ('In private windows the switch shows once you allow the add-on there: open it in about:addons and set '
               'Run in Private Windows to Allow.')
    assert firefox not in guide(browser='firefox').firefox_steps.text()       # no add-on to allow yet
    (guide.root / 'build-info.json').write_text('{"firefox":{"compatible":"1.0.2"}}')
    assert guide(browser='firefox').firefox_steps.text().endswith('\n\n' + firefox)


def test_the_guide_names_the_brand_once_even_in_its_longest_state(guide):
    """Worst case: extension files missing, no browser found or connected, every option's text
    counted (shown or not). The window title carries the name; the page names it once, in the
    Start menu path (docs/dev/names.md, "Brand rules")."""
    (guide.root / 'edge-extension' / 'manifest.json').unlink()
    guide.installed.clear()
    window = guide()
    from PySide6.QtWidgets import QWidget
    texts = [widget.text() for widget in window.findChildren(QWidget)
             if callable(getattr(widget, 'text', None)) and isinstance(widget.text(), str)]
    assert not window.missing.isHidden()
    page = '\n'.join(texts)
    assert 'missing from this folder' in page and 'More options' in page
    assert page.count('Lux Acris') == 1 and 'Start → Lux Acris → Browser setup' in page, page
    assert window.windowTitle() == 'Browser setup · Lux Acris for the browser'


def test_high_contrast_keeps_system_colors(guide, monkeypatch):
    assert guide().styleSheet() == extension_setup.GUIDE_STYLE
    monkeypatch.setattr(extension_setup, 'high_contrast', lambda: True)
    assert guide().styleSheet() == ''


def card(window):
    """The yt-dlp card's rows by title: a copy (a radio button), an action, a switch, a line of text."""
    return {w.property('title'): w for w in window.ytdlp_card.rows.findChildren(QWidget) if w.property('title')}


def card_text(window):
    return ' '.join(label.text() for label in window.ytdlp_card.rows.findChildren(QLabel))


def as_read(widgets, notes):
    """A drawn yt-dlp page as the viewer reads it: each row's title, value, whether it is chosen or on, and whether it
    can be taken, in order (the menu's switch says its own word, on or off, in its name: left out); and its notes."""
    rows = []
    for widget in widgets:
        title = widget.property('title')
        if not title or widget.property('back'):        # the menu's Back row, titled with the page
            continue
        value = widget.accessibleName().removeprefix(title).strip()
        checkable = getattr(widget, 'isCheckable', lambda: False)()
        on = bool(widget.property('marked')) or (checkable and widget.isChecked())
        if checkable and isinstance(widget, QPushButton):
            value = value.removeprefix('on' if on else 'off').strip()
        rows.append((title, value, on, widget.isEnabled()))
    return rows, sorted(notes)


DOWNLOADED_DENO = Copy('deno', r'C:\u\Updates\deno\2.9.7\deno.exe', 'downloaded', '2.9.7')


@pytest.mark.parametrize('state', ['checkout', 'installed', 'Deno alone', 'own copy gone', 'switches name no file'])
def test_browser_setup_shows_the_local_players_yt_dlp_page(guide, tmp_path, monkeypatch, copies, state):
    """One definition: for the same copies, Browser setup's yt-dlp card has the local player's yt-dlp page, row for
    row (title, value, chosen, greyed; each value shown beside its row) and note for note, a warning as a warning;
    only the note naming the other player differs. Use updates is there wherever the player downloaded something
    it updates: yt-dlp, or Deno alone."""
    if state in ('installed', 'Deno alone'):
        monkeypatch.setattr(ytdlp, 'installed', lambda: True)
        record = Copy('downloaded', DOWNLOADED.format('2026.08.19'), 'downloaded', '2026.08.19', updated=1.78e9)
        monkeypatch.setattr(ytdlp, '_downloaded', lambda source='downloaded': dataclasses.replace(record, source=source)
                            if state == 'installed' else Copy(source, reason='the player has not downloaded it'))
        monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: DOWNLOADED_DENO)
        (tmp_path / 'Updates').mkdir()
        component_updates.save_state(tmp_path / 'Updates', {'status': 'yt-dlp is up to date', 'last_check': 1.79e9})
    if state == 'own copy gone':
        ytdlp.choose('own', str(tmp_path / 'gone' / 'yt-dlp.exe'))
    if state == 'switches name no file':
        monkeypatch.setenv('LUXACRIS_YT_DLP', str(tmp_path / 'gone' / 'yt-dlp.exe'))
        monkeypatch.setenv('LUXACRIS_DENO', str(tmp_path / 'gone' / 'deno.exe'))
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        menu = window.settings_menu
        menu.options('ytdlp')
        notes = [label.text() for label in menu.body.findChildren(QLabel) if label.parent() is menu.body]
        assert local_ytdlp.AddressesFeature.SHARED_NOTE in notes and local_ytdlp.AddressesFeature.SHARED_NOTE == (
            'One setting for both players: the browser player uses this copy too.')
        local = as_read(menu.body.findChildren(QPushButton),
                        [note for note in notes if note != local_ytdlp.AddressesFeature.SHARED_NOTE])
        setup = guide()
        rows = setup.ytdlp_card.rows
        notes = [label for label in rows.findChildren(QLabel) if rows.layout().indexOf(label) >= 0]
        shared = [label for label in notes if label.text() == extension_setup.SetupPage.SHARED_NOTE]
        assert len(shared) == 1 and shared[0].isVisibleTo(setup) and extension_setup.SetupPage.SHARED_NOTE.startswith(
            'One setting for both players: the local player uses this copy too')
        shown = as_read(rows.findChildren(QWidget), [label.text() for label in notes if label not in shared])
        assert shown == local
        # each value shown beside its row, a text row's (Deno's) too
        beside = [label for label in rows.findChildren(QLabel) if rows.layout().indexOf(label) < 0
                  and not label.property('title')]
        assert [label.text() for label in beside] == [value for _, value, *_ in shown[0] if value]
        assert all(label.isVisibleTo(setup) for label in beside + notes)
        if state == 'switches name no file':
            assert [note for note in shown[1] if note.startswith('Warning: yt-dlp uses no JavaScript runtime: ')]
        titles = [title for title, *_ in shown[0]]
        assert titles[:6] == ['Automatic', 'Downloaded by the player', 'Next to the player', 'Your own copy', 'On PATH',
                              'Choose file…']
        if state == 'installed':
            assert {'Update', 'Use updates', 'Remove downloaded yt-dlp…', 'Remove downloaded Deno…'} <= set(titles)
            # the status line: the copy, when it came, the last check
            assert [note for note in shown[1] if note.startswith('yt-dlp 2026.08.19 · downloaded by the player on ')
                    and '\nLast checked ' in note]
        elif state == 'Deno alone':
            assert {'Download yt-dlp…', 'Use updates', 'Remove downloaded Deno…'} <= set(titles)
            assert 'Update' not in titles and 'Remove downloaded yt-dlp…' not in titles
            assert local_ytdlp.USE_UPDATES_NOTE in shown[1]
        else:
            assert ('Download yt-dlp…', 'only in the installed player', False, False) in shown[0]
            assert 'Use updates' not in titles
    finally:
        window.close()


def test_mpv_security_updates_have_their_own_switch_and_say_why_they_are_off(guide, monkeypatch):
    window = guide()
    assert window.mpv_updates.text() == 'Automatically install mpv security updates'
    # no update address in this build: off means off, the switch shows off and greyed, and the
    # guide says why; the saved setting (on by default) is not changed
    assert not window.mpv_updates.isChecked() and not window.mpv_updates.isEnabled()
    assert guide.mpv_setting == []
    assert window.mpv_status.text().endswith(
        'mpv security updates are off: this version of the player has no update address yet.')
    # a build with an address and a key: on by default, like yt-dlp's, and its own switch
    monkeypatch.setattr(mpv_updates, 'off_reason', lambda *args: '')
    window = guide()
    assert window.mpv_updates.isChecked() and window.mpv_updates.isEnabled()
    window.mpv_updates.setChecked(False)
    assert guide.mpv_setting == [False]


def test_text_wraps_instead_of_clipping_in_a_narrow_window(guide):
    user32 = ctypes.windll.user32
    before = user32.GetForegroundWindow()
    window = guide()
    window.resize(360, 700)
    window.show()
    guide.app.processEvents()
    try:
        labels = [label for label in window.findChildren(QLabel) if label.isVisible()]
        assert labels and all(label.wordWrap() for label in labels)
        for label in labels:
            assert label.height() >= label.heightForWidth(label.width()), label.text()
        assert window.pos().x() < -5000
        assert user32.GetForegroundWindow() == before
    finally:
        window.hide()


def test_registry_detection_matches_this_install(tmp_path, monkeypatch):
    values = {}
    monkeypatch.setattr(extension_setup, '_registry_default', lambda hive, path: values.get(path.rsplit('\\', 2)[-2]))
    manifest = tmp_path / 'chrome-native-host.json'
    manifest.write_text(json.dumps({}))
    values['NativeMessagingHosts'] = str(manifest)
    assert extension_setup.connection_configured(tmp_path, 'chrome')
    values['NativeMessagingHosts'] = str(tmp_path / 'other' / 'chrome-native-host.json')
    assert not extension_setup.connection_configured(tmp_path, 'chrome')
    values['NativeMessagingHosts'] = str(manifest)
    manifest.unlink()
    assert not extension_setup.connection_configured(tmp_path, 'chrome')
    executable = tmp_path / 'chrome.exe'
    executable.write_bytes(b'')
    values['App Paths'] = f'"{executable}"'
    assert extension_setup.browser_installed('chrome')
    values['App Paths'] = str(tmp_path / 'missing.exe')
    assert not extension_setup.browser_installed('chrome')


def test_yt_dlp_is_not_included_and_downloads_only_after_the_user_confirms(guide, monkeypatch, installed):
    """The player ships no yt-dlp: the card says why none plays the videos, and Download yt-dlp asks first, then
    fetches the verified release; the outcome is the local player's (said on the card)."""
    installed['copy'] = None
    monkeypatch.setattr(ytdlp, 'RUNTIME', ytdlp.RUNTIME / 'none')
    (ytdlp.ROOT / '.tools' / 'yt-dlp' / 'yt-dlp.exe').unlink()          # a checkout's own copy: none either
    monkeypatch.setattr(ytdlp, 'installed', lambda: False)
    window = guide()
    assert 'not included' in card_text(window) or 'not included' in ' '.join(
        label.text() for label in window.findChildren(QLabel))
    assert window.ytdlp_card.status_note.text().startswith(f'yt-dlp is not installed: {ytdlp.NOT_FOUND}. Pages cannot open')
    download = card(window)['Download yt-dlp…']
    assert not download.isEnabled() and download.toolTip() == 'only in the installed player'   # a checkout downloads nothing
    monkeypatch.setattr(ytdlp, 'installed', lambda: True)
    window.ytdlp._refresh()
    assert card(window)['Download yt-dlp…'].isEnabled() and card(window)['Automatic'].accessibleName() == (
        'Automatic None found')
    checks = []

    def check(folder, now=None, force=False):
        checks.append(force)
        return {'pending': {'version': '2026.09.29'}, 'status': 'ready'}

    def activate():
        installed['copy'] = Copy('downloaded', DOWNLOADED.format('2026.09.29'), 'downloaded', '2026.09.29')
        return installed['copy'].path
    monkeypatch.setattr(component_updates, 'check_for_update', check)
    monkeypatch.setattr(component_updates, 'activate', activate)
    asked = []
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_download', lambda self: asked.append(1) or False)
    card(window)['Download yt-dlp…'].click()
    assert asked == [1] and checks == []                    # declined: nothing fetched
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_download', lambda self: asked.append(2) or True)
    card(window)['Download yt-dlp…'].click()
    assert asked == [1, 2] and checks == [True]
    assert window.ytdlp_said.text() == 'yt-dlp 2026.09.29 installed · the next address uses it'
    assert window.ytdlp_said.isVisibleTo(window)
    assert window._said_timer.isActive() and window._said_timer.interval() == 4000    # as long as the local player
    assert window.ytdlp_card.status_note.text().startswith('yt-dlp 2026.09.29 · downloaded by the player')
    assert 'Download yt-dlp…' not in card(window) and card(window)['Update'].isEnabled()
    assert card(window)['Use updates'].isChecked()          # the local player's name for the shared switch
    from PySide6.QtWidgets import QCheckBox
    assert [box.text() for box in window.findChildren(QCheckBox)
            if 'yt-dlp' in box.text() or box.text() == 'Use updates'] == ['Use updates']   # none under More options


def test_download_activates_a_copy_another_process_downloaded(guide, monkeypatch, installed):
    """Up to date, since the local player downloaded it meanwhile: the copy is activated all the same, and a chosen
    copy that is not there becomes the downloaded one, for both players."""
    installed['copy'] = None
    ytdlp.choose('path', '')
    window = guide()
    monkeypatch.setattr(component_updates, 'check_for_update',
                        lambda folder, now=None, force=False: {'status': component_updates.UP_TO_DATE})
    activated = []

    def activate():
        activated.append(1)
        installed['copy'] = Copy('downloaded', DOWNLOADED.format('2026.09.29'), 'downloaded', '2026.09.29')
        return installed['copy'].path
    monkeypatch.setattr(component_updates, 'activate', activate)
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_download', lambda self: True)
    card(window)['Download yt-dlp…'].click()
    assert activated == [1] and ytdlp.choice() == ('downloaded', '')
    assert card(window)['Downloaded by the player'].isChecked()


def test_download_keeps_automatic_and_a_copy_picked_while_it_runs_wins(guide, tmp_path, monkeypatch, installed):
    """Download yt-dlp makes the downloaded copy the choice only where the choice shown as its question opened would
    not run it (On PATH here), and only while that choice stands: Automatic stays Automatic (it finds the downloaded
    copy itself), and a copy picked while the question was open or the download ran, here or in the other player,
    stays picked."""
    own = tmp_path / 'mine' / 'yt-dlp.exe'
    own.parent.mkdir()
    own.write_bytes(b'mine')
    picked, asked = [], []

    def check(folder, now=None, force=False):
        if picked:
            ytdlp.choose(*picked.pop())         # the viewer's pick while the download runs
        return {'status': component_updates.UP_TO_DATE}

    def ask(self):
        if asked:
            ytdlp.choose(*asked.pop())          # a pick in the other window while the question is open
        return True

    def activate():
        installed['copy'] = Copy('downloaded', DOWNLOADED.format('2026.09.29'), 'downloaded', '2026.09.29')
        return installed['copy'].path
    monkeypatch.setattr(component_updates, 'check_for_update', check)
    monkeypatch.setattr(component_updates, 'activate', activate)
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_download', ask)
    window = guide()
    for confirmed, pick, at, after in ((('auto', ''), None, None, ('auto', '')),
                                       (('path', ''), None, None, ('downloaded', '')),
                                       (('path', ''), ('own', str(own)), picked, ('own', str(own))),
                                       (('path', ''), ('own', str(own)), asked, ('own', str(own)))):
        installed['copy'] = None
        ytdlp.choose(*confirmed)
        picked[:], asked[:] = [], []
        if pick:
            at.append(pick)
        window.ytdlp._refresh()
        card(window)['Download yt-dlp…'].click()
        assert ytdlp.choice() == after, (confirmed, pick)


def test_browser_setup_shown_again_shows_the_copy_chosen_since(guide, tmp_path, monkeypatch, copies):
    """The player keeps its Browser setup: shown again after the local player chose another copy, its card shows
    that one chosen, as Download and Update then run with it."""
    from PySide6.QtGui import QShowEvent
    on_path = tmp_path / 'bin' / 'yt-dlp.exe'
    on_path.parent.mkdir()
    on_path.write_bytes(b'path')
    monkeypatch.setattr(ytdlp, 'on_path', lambda name='yt-dlp.exe', path=None: on_path if name == 'yt-dlp.exe' else None)
    window = guide()
    assert card(window)['Automatic'].isChecked()
    ytdlp.choose('path', '')                    # in the local player, Browser setup closed
    window.showEvent(QShowEvent())
    assert card(window)['On PATH'].isChecked() and not card(window)['Automatic'].isChecked()


def test_a_copy_chosen_in_browser_setup_is_the_one_both_players_run(guide, tmp_path, monkeypatch, copies):
    """One setting for both players: a copy chosen on the card is the local player's choice (its page shows it
    chosen, its pages run it) and the YouTube player's next video runs it; Your own copy asks for its file first,
    and a cancelled question leaves the choice as it was."""
    on_path = tmp_path / 'bin' / 'yt-dlp.exe'
    on_path.parent.mkdir()
    on_path.write_bytes(b'path')
    monkeypatch.setattr(ytdlp, 'on_path', lambda name='yt-dlp.exe', path=None: on_path if name == 'yt-dlp.exe' else None)
    window = guide()
    assert card(window)['Automatic'].isChecked() and card(window)['Automatic'].accessibleName() == (
        'Automatic Next to the player')
    # Picked by the viewer only, as a row of the menu: not Qt's group of radio buttons, whose arrow keys pick each
    # copy (for both players) as they move.
    assert not [b for b in window.ytdlp_card.rows.findChildren(QRadioButton) if b.autoExclusive()]
    card(window)['On PATH'].click()
    assert ytdlp.choice() == ('path', '') and card(window)['On PATH'].isChecked()
    assert not card(window)['Automatic'].isChecked()
    assert window.focusWidget() is card(window)['On PATH']        # drawn again, the focus where it was
    assert window.ytdlp_card.status_note.text() == f'yt-dlp 2026.08.19 · on PATH\n{on_path}'
    assert window.ytdlp_card.status_note.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse
    local, fake = make_window(tmp_path, monkeypatch)
    try:
        feature = local_ytdlp.feature_of(local)
        assert feature.source == 'path' and feature.copy() == Copy('path', str(on_path), 'path')
        local.settings_menu.options('ytdlp')
        chosen = [b.property('title') for b in local.settings_menu.body.findChildren(QPushButton) if b.property('marked')]
        assert chosen == ['On PATH']
    finally:
        local.close()
    # The YouTube player's next video: mpv's hook gets the chosen copy (mpv started with Automatic's), once.
    from luxacris.app import PlayerWindow
    sent = []
    backend = SimpleNamespace(ytdl_path=str(on_path), connected=True, command=lambda *args: sent.append(args))
    PlayerWindow._send_ytdlp_path(SimpleNamespace(backend=backend), ytdlp.chosen())
    assert sent == []                                       # nothing changed
    backend.ytdl_path = str(copies)
    for _ in range(2):
        PlayerWindow._send_ytdlp_path(SimpleNamespace(backend=backend), ytdlp.chosen())
    assert sent == [('change-list', 'script-opts', 'append', f'ytdl_hook-ytdl_path={on_path}')]
    assert backend.ytdl_path == str(on_path)
    # Your own copy: asked for first; cancelled, the choice stays.
    own = tmp_path / 'mine' / 'yt-dlp.exe'
    own.parent.mkdir()
    own.write_bytes(b'mine')
    answers = [None, str(own)]
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_file', lambda self: answers.pop(0))
    card(window)['Your own copy'].click()
    assert ytdlp.choice() == ('path', '') and card(window)['On PATH'].isChecked()
    card(window)['Your own copy'].click()
    assert ytdlp.choice() == ('own', str(own)) and card(window)['Your own copy'].isChecked()
    assert card(window)['Choose file…'].accessibleName() == 'Choose file… yt-dlp.exe'
    answers.append(str(own))
    card(window)['Choose file…'].click()
    assert window.focusWidget() is card(window)['Choose file…']


def test_the_browser_players_mpv_runs_the_chosen_copy_and_a_gone_one_plays_nothing(monkeypatch, tmp_path, copies):
    """The YouTube player's mpv starts with the copy both players run, and each next video gets it again; a chosen
    copy that is gone is never replaced (off means off): the hook gets a path that is not there, and the video's
    error says why and where to choose another."""
    from luxacris import backend as backend_module
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend, playback_error
    from test_local_player import qapp
    qapp()
    monkeypatch.setattr(backend_module, 'executable', lambda name: f'{name}.exe')
    monkeypatch.setattr(backend_module, 'renderer_arguments', lambda *a, **k: ['--vo=gpu-next'])
    own = tmp_path / 'mine' / 'yt-dlp.exe'
    own.parent.mkdir()
    own.write_bytes(b'mine')
    ytdlp.choose('own', str(own))
    backend = MpvBackend()
    started = []
    monkeypatch.setattr(backend.process, 'start', lambda program, args: started.append(args))
    monkeypatch.setattr(backend.retry, 'start', lambda *a: None)
    backend.start(1)                                    # the YouTube player names no copy: the chosen one
    assert f'--script-opts-append=ytdl_hook-ytdl_path={own}' in started[0] and backend.ytdl_path == str(own)
    own.unlink()
    sent = []
    window = SimpleNamespace(backend=SimpleNamespace(ytdl_path=backend.ytdl_path, connected=True,
                                                     command=lambda *args: sent.append(args)))
    PlayerWindow._send_ytdlp_path(window, ytdlp.chosen())
    assert sent == [('change-list', 'script-opts', 'append', f'ytdl_hook-ytdl_path={ytdlp.NO_COPY}')]
    log = '[ytdl_hook] youtube-dl failed: not found or not enough permissions'
    words = playback_error(log, 'loading failed', copy=ytdlp.chosen())
    assert words == ('yt-dlp is not installed: your own copy is not there, so this video cannot play here. Download '
                     'it or choose another copy in Browser setup.') and str(own.parent) not in words


VIDEO = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'


def video_window(tmp_path):
    """A stand-in for the YouTube window as its video opens (PlayerWindow._ytdl_ready and the steps it takes): its
    own open, no sign-in held, its settings a file of the test's."""
    from PySide6.QtCore import QSettings
    from luxacris.app import PlayerWindow
    window = SimpleNamespace(backend=SimpleNamespace(deno_path='', opened_deno=None), signin_file=None,
                             opened_from='own', settings=QSettings(str(tmp_path / 'window.ini'),
                                                                   QSettings.Format.IniFormat),
                             _send_ytdlp_path=lambda copy: None)
    for name in ('_signin_for', '_yt_dlp_for', '_ran_with'):
        setattr(window, name, (lambda method: lambda *args: method(window, *args))(getattr(PlayerWindow, name)))
    return window


def test_the_browser_players_options_name_a_new_deno_only_to_the_chosen_downloaded_copy(monkeypatch, installed,
                                                                                         tmp_path):
    """The YouTube player's video names a Deno found since mpv started only to the copy the player downloaded (one it
    runs: the chosen one), and a page that wanted one says what comes next by the same copy."""
    from luxacris.app import PlayerWindow
    from luxacris.backend import playback_error
    deno = Copy('deno', r'C:\u\Updates\deno\2.9.7\deno.exe', 'downloaded', '2.9.7')
    monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: deno)
    window = video_window(tmp_path)
    log = '[ytdl_hook] WARNING: [youtube] No supported JavaScript runtime could be found'
    named = f'js-runtimes=%{len("deno:" + deno.path)}%deno:{deno.path}'

    def said():                                         # by what the open recorded (MpvBackend.failure_message)
        b = window.backend
        return playback_error(log, 'loading failed', b.deno_path, b.opened_deno, b.runtime_names, b.opened_copy)
    assert named in PlayerWindow._ytdl_ready(window, VIDEO)     # Automatic: the downloaded copy
    assert window.backend.runtime_names is True
    window.settings.setValue('ytdlp/user_config', True)  # the viewer's config may choose runtimes: none named
    assert named not in PlayerWindow._ytdl_ready(window, VIDEO) and window.backend.runtime_names is False
    window.settings.setValue('ytdlp/user_config', False)
    assert named in PlayerWindow._ytdl_ready(window, VIDEO)
    window.backend.opened_deno = ''                     # a Deno came while it opened
    assert said() == 'yt-dlp needs a JavaScript runtime for this video: Deno is there now; play the video again.'
    ytdlp.RUNTIME.mkdir()
    (ytdlp.RUNTIME / 'yt-dlp.exe').write_bytes(b'beside')
    ytdlp.choose('beside', '')                           # the copy next to the player may be older: not named
    assert 'js-runtimes' not in PlayerWindow._ytdl_ready(window, VIDEO)
    window.backend.opened_deno = ''
    assert said() == 'yt-dlp needs a JavaScript runtime for this video: Deno is there now; restart the player.'
    ytdlp.choose('auto', '')                            # chosen since: the failed video's words stay its own
    assert said().endswith('restart the player.')


def test_the_youtube_players_video_reads_its_deno_once(monkeypatch, installed, tmp_path):
    """The Deno found as a YouTube video is prepared is read once: its options name it and its record keeps it, even
    when another is found a moment later."""
    from luxacris.app import PlayerWindow
    found = iter([DOWNLOADED_DENO, Copy('deno', reason=ytdlp.DENO_NOT_FOUND)])
    monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: next(found))
    window = video_window(tmp_path)
    assert f'deno:{DOWNLOADED_DENO.path}' in PlayerWindow._ytdl_ready(window, VIDEO)
    assert window.backend.opened_deno == DOWNLOADED_DENO.path


def test_the_footer_opens_no_site_and_close_is_its_one_action(guide):
    """No Open YouTube button: the note says to open a video page in the browser."""
    from PySide6.QtWidgets import QPushButton
    window = guide()
    names = [button.text() for button in window.findChildren(QPushButton)]
    assert not [name for name in names if 'YouTube' in name or name.startswith('Open ') and 'folder' not in name]
    assert window.next_note.text() == extension_setup.NEXT_NOTE and 'as in step 4' in window.next_note.text()
    from PySide6.QtWidgets import QLabel
    assert [label for label in window.findChildren(QLabel) if label.text().startswith('4 ')]   # the step it names
    notes = ' '.join(label.text() for label in window.findChildren(QLabel))
    assert local_ytdlp.UPDATES_NOTE in notes        # the yt-dlp page's: your own copies are never changed
    footer = window.next_note.parentWidget()
    buttons = footer.findChildren(QPushButton)
    assert [button.text() for button in buttons] == ['Close'] and buttons[0].objectName() == 'primary'
    from pathlib import Path
    assert 'youtube.com' not in Path(extension_setup.__file__).read_text(encoding='utf-8')


def test_download_deno_shows_only_without_a_runtime_and_asks_first(guide, monkeypatch, installed):
    """Deno as on the local player's page: Download Deno… while none is found, asked first; the outcome says when the
    YouTube player uses it, by the copy it runs (named to the copy the player downloaded, else from its next start);
    the downloaded Deno is removed after a question; a checkout downloads none."""
    from luxacris import deno_runtime
    found = {'copy': Copy('deno', reason=ytdlp.DENO_NOT_FOUND)}
    monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: found['copy'] if downloaded else Copy(
        'deno', reason=ytdlp.DENO_NOT_FOUND))
    window = guide()
    assert card(window)['Deno'].accessibleName() == 'Deno None found' and card(window)['Download Deno…'].isEnabled()
    assert "Deno's official release on GitHub" in card_text(window)
    downloads = []

    def download():
        downloads.append(1)
        found['copy'] = Copy('deno', r'C:\u\Updates\deno\2.9.7\deno.exe', 'downloaded', '2.9.7')
        return {'status': 'Deno 2.9.7 is installed', 'deno': {'version': '2.9.7'}}
    monkeypatch.setattr(deno_runtime, 'download', download)
    monkeypatch.setattr(deno_runtime, 'activate', lambda: found['copy'].path)
    asked = []
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_deno', lambda self: asked.append(1) or False)
    card(window)['Download Deno…'].click()
    assert asked == [1] and downloads == []
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_deno', lambda self: asked.append(2) or True)
    card(window)['Download Deno…'].click()
    assert asked == [1, 2] and downloads == [1]
    assert window.ytdlp_said.text() == 'Deno 2.9.7 installed · the next page uses it' and window.ytdlp_said.isVisibleTo(window)
    assert card(window)['Deno'].accessibleName() == 'Deno Deno 2.9.7 · downloaded by the player'
    assert 'Download Deno…' not in card(window) and card(window)['Remove downloaded Deno…'].isEnabled()
    # Another yt-dlp is not told of it (it may not take the option): the player's next start uses it.
    ytdlp.choose('beside', '')
    window.ytdlp._deno_downloaded({'status': 'Deno 2.9.7 is installed', 'deno': {'version': '2.9.7'}})
    assert window.ytdlp_said.text() == 'Deno 2.9.7 installed · used from the next start of the player'
    removed, questions = [], []
    monkeypatch.setattr(deno_runtime, 'remove', lambda folder: removed.append(folder) or found.update(
        copy=Copy('deno', reason=ytdlp.DENO_NOT_FOUND)))
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_remove_deno',
                        lambda self, version: questions.append(version) or True)
    card(window)['Remove downloaded Deno…'].click()
    assert questions == ['2.9.7'] and len(removed) == 1
    assert window.ytdlp_said.text() == f'Deno 2.9.7 removed · {local_ytdlp.NO_DENO_LEFT}'
    # A checkout downloads nothing.
    monkeypatch.setattr(ytdlp, 'installed', lambda: False)
    window.ytdlp._refresh()
    assert not card(window)['Download Deno…'].isEnabled()


def test_download_says_another_player_or_the_folder_s_own_error_in_plain_words(guide, monkeypatch, installed):
    installed['copy'] = None
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_download', lambda self: True)
    window = guide()
    for error, text in ((component_updates.Busy('another player holds the update lock'),
                         'yt-dlp not updated: another update is running; try again in a moment'),
                        (PermissionError(13, 'Access is denied', r'C:\Users\someone\Updates\state.json'),
                         'yt-dlp not updated: the update folder could not be used (Access is denied)')):
        def fail(folder, now=None, force=False, error=error):
            raise error
        monkeypatch.setattr(component_updates, 'check_for_update', fail)
        card(window)['Download yt-dlp…'].click()
        assert window.ytdlp_said.text().startswith(text) and 'state.json' not in window.ytdlp_said.text()
        assert card(window)['Download yt-dlp…'].accessibleName() == 'Download yt-dlp… Failed'


def test_a_switch_that_names_no_file_is_browser_setups_reason_and_nothing_is_downloaded(guide, monkeypatch, tmp_path,
                                                                                         installed):
    """LUXACRIS_YT_DLP and LUXACRIS_DENO naming no file: the yt-dlp card names each switch, and neither
    Download runs (off means off: nothing in its place)."""
    installed['copy'] = None
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(tmp_path / 'gone' / 'yt-dlp.exe'))
    monkeypatch.setenv('LUXACRIS_DENO', str(tmp_path / 'gone' / 'deno.exe'))
    window = guide()
    reason = ytdlp.resolve('auto').reason
    assert 'LUXACRIS_YT_DLP names ' in reason
    assert window.ytdlp_card.status_note.text().startswith(f'Pages cannot open: {reason}')
    assert card(window)['Automatic'].accessibleName() == 'Automatic LUXACRIS_YT_DLP: not a file'
    assert card(window)['Deno'].accessibleName() == 'Deno LUXACRIS_DENO: not a file'
    assert f'yt-dlp uses no JavaScript runtime: {ytdlp.deno().reason}' in card_text(window)
    assert not card(window)['Download yt-dlp…'].isEnabled() and 'Download Deno…' not in card(window)
    asked = []
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_download', lambda self: asked.append(1) or True)
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_deno', lambda self: asked.append(2) or True)
    window.ytdlp.download()
    window.ytdlp.download_deno()
    assert asked == []


def test_check_update_and_remove_run_only_when_pressed_and_remove_asks_first(guide, monkeypatch, installed):
    """The card's actions are the yt-dlp page's: nothing reaches the network until Check for updates or Update is
    pressed; Remove downloaded yt-dlp… asks first (No: nothing removed), and its outcome names the copy pages use
    then."""
    asked_github = []
    monkeypatch.setattr(component_updates, 'latest_release', lambda: asked_github.append(1) or '2026.09.29')
    checks = []
    monkeypatch.setattr(component_updates, 'check_for_update', lambda folder, now=None, force=False: checks.append(
        force) or {'status': component_updates.UP_TO_DATE})
    monkeypatch.setattr(component_updates, 'activate', lambda: installed['copy'].path)
    window = guide()
    window.ytdlp._refresh()
    assert asked_github == [] and checks == []
    card(window)['Check for updates'].click()
    assert asked_github == [1] and card(window)['Check for updates'].accessibleName() == (
        'Check for updates 2026.09.29 is out · Update installs it')
    card(window)['Update'].click()
    assert checks == [True] and card(window)['Update'].accessibleName() == 'Update Up to date'
    answers, removed = [False, True], []
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_remove', lambda self, version: answers.pop(0))
    monkeypatch.setattr(component_updates, 'remove',
                        lambda folder: removed.append(folder) or installed.update(copy=None) or (['2026.08.19'], '', ''))
    card(window)['Remove downloaded yt-dlp…'].click()
    assert removed == [] and answers == [True]
    card(window)['Remove downloaded yt-dlp…'].click()
    assert len(removed) == 1 and window.ytdlp_said.text() == (
        f'yt-dlp 2026.08.19 removed · {local_ytdlp.NO_COPY_LEFT}')
    assert 'Remove downloaded yt-dlp…' not in card(window) and card(window)['Download yt-dlp…'].isEnabled()


def test_a_copy_an_earlier_version_chose_is_every_processs_from_its_first_start(guide, tmp_path, monkeypatch, copies):
    """The copy is kept where the local player has always kept it (its store, HKCU\\Software\\LuxAcris\\LocalPlayer:
    ytdlp/source, ytdlp/own), which Browser setup and the YouTube player open themselves: after an update, the copy
    chosen before is shown and run from the first start of either, a file chosen while Automatic stayed chosen is
    kept with it, and a change is saved there."""
    from PySide6.QtCore import QSettings
    from conftest import YTDLP_REAL
    from luxacris import app_ids, settings_check
    from luxacris.app import PlayerWindow
    files = {}

    def open_store(scope, **kwargs):            # each store a file of the test's, by its scope
        return QSettings(str(files.setdefault(scope, tmp_path / f'{scope[1]}.ini')), QSettings.Format.IniFormat)
    monkeypatch.setattr(settings_check, 'open_store', open_store)
    monkeypatch.setattr(ytdlp, 'choice_store', YTDLP_REAL['choice_store'])
    own = tmp_path / 'mine' / 'yt-dlp.exe'
    own.parent.mkdir()
    own.write_bytes(b'mine')
    earlier = open_store(app_ids.LOCAL_SCOPE)
    earlier.setValue('ytdlp/own', str(own))     # Choose file… while Automatic stayed chosen
    earlier.sync()
    window = guide()
    assert card(window)['Automatic'].isChecked() and card(window)['Choose file…'].accessibleName() == (
        'Choose file… yt-dlp.exe')
    asked = []
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_file', lambda self: asked.append(1))
    card(window)['Your own copy'].click()       # its file is there: chosen without a question
    assert asked == [] and card(window)['Your own copy'].isChecked()
    assert open_store(app_ids.LOCAL_SCOPE).value('ytdlp/source') == 'own'
    # The YouTube player's next video runs it, as the local player's does.
    sent = []
    backend = SimpleNamespace(ytdl_path=str(copies), connected=True, command=lambda *args: sent.append(args))
    PlayerWindow._send_ytdlp_path(SimpleNamespace(backend=backend), ytdlp.chosen())
    assert sent == [('change-list', 'script-opts', 'append', f'ytdl_hook-ytdl_path={own}')]
    assert card(guide())['Your own copy'].isChecked()       # a Browser setup opened afresh


def test_use_updates_saves_the_state_asked_also_where_the_other_window_changed_it(guide, monkeypatch, installed):
    """Use updates (the consent both players share) saves what the viewer asked: turned off in the local player
    while Browser setup still shows it on, a click on that switch turns it off, never back on."""
    held, saved = [True], []
    monkeypatch.setattr(component_updates, 'enabled', lambda: held[-1])
    monkeypatch.setattr(component_updates, 'set_enabled', lambda on, check=None: saved.append(on) or held.append(on))
    window = guide()
    assert card(window)['Use updates'].isChecked()
    held.append(False)                          # Off in the local player meanwhile; the card is as drawn
    card(window)['Use updates'].click()
    assert saved == [False] and not card(window)['Use updates'].isChecked()


def test_update_deno_on_the_card_replaces_the_downloaded_copy_without_a_question(guide, monkeypatch, installed):
    """An older Deno the player downloaded: Update Deno (no question: the copy was asked for) fetches the one this
    player names, and says so on the card. A redraw puts the focus back on the row of that whole title (Update, not
    Update Deno above it)."""
    from luxacris import deno_runtime
    older = Copy('deno', r'C:\u\Updates\deno\2.9.6\deno.exe', 'downloaded', '2.9.6')
    found = {'copy': older}
    monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: found['copy'])
    monkeypatch.setattr(deno_runtime, 'update_due', lambda: found['copy'] is older)
    downloads, asked = [], []

    def download():
        downloads.append(1)
        found['copy'] = DOWNLOADED_DENO
        return {'status': 'Deno 2.9.7 is installed', 'deno': {'version': '2.9.7'}}
    monkeypatch.setattr(deno_runtime, 'download', download)
    monkeypatch.setattr(deno_runtime, 'activate', lambda: found['copy'].path)
    monkeypatch.setattr(extension_setup.SetupPage, 'ask_deno', lambda self: asked.append(1) or True)
    window = guide()
    window.ytdlp_card.options('ytdlp', 'Update')
    assert window.focusWidget() is card(window)['Update']
    card(window)['Update Deno'].click()
    assert downloads == [1] and asked == []
    assert window.ytdlp_said.text() == 'Deno 2.9.7 installed · the next page uses it' and window.ytdlp_said.isVisibleTo(window)
    assert 'Update Deno' not in card(window)
    assert card(window)['Deno'].accessibleName() == 'Deno Deno 2.9.7 · downloaded by the player'


@pytest.mark.parametrize('row', ['Use updates', 'On PATH'])
def test_a_change_on_the_card_its_store_did_not_keep_shows_the_setting_in_use(guide, monkeypatch, tmp_path, installed,
                                                                             row):
    """Off means off: Use updates (the switch both players share) or a copy chosen on the card whose store did not
    keep the change: the card says the change is not kept (its own settings check), and the switch shows the setting
    in use. (A refused registry key keeps nothing; a read-only file, as here, keeps the change in Qt's memory for
    the process, so the copy's row is not read here.)"""
    import os
    import stat
    from PySide6.QtCore import QSettings
    from luxacris import settings_check
    store = tmp_path / 'refused.ini'
    store.write_text('[General]', encoding='utf-8')
    os.chmod(store, stat.S_IREAD)
    try:
        def refused():          # made for each read or write, as the player's store is
            return QSettings(str(store), QSettings.Format.IniFormat)
        monkeypatch.setattr(component_updates, 'set_enabled', lambda on, check=None: check.check(
            refused(), settings_check.SWITCHES))
        monkeypatch.setattr(ytdlp, 'choice_store', refused)
        on_path = tmp_path / 'bin' / 'yt-dlp.exe'
        on_path.parent.mkdir()
        on_path.write_bytes(b'path')
        monkeypatch.setattr(ytdlp, 'on_path', lambda name='yt-dlp.exe', path=None: on_path if name == 'yt-dlp.exe' else None)
        window = guide()
        assert window.ytdlp_warning.isHidden()
        card(window)[row].click()
        assert card(window)['Use updates'].isChecked()
        assert not window.ytdlp_warning.isHidden() and window.ytdlp_warning.message() == settings_check.notice(
            None, settings_check.SWITCHES if row == 'Use updates' else settings_check.SETTINGS)
    finally:
        os.chmod(store, stat.S_IREAD | stat.S_IWRITE)


def switches(window):
    """Each switch of More options both players share, with the Warning under it."""
    return {'mpv': (window.mpv_updates, window.mpv_warning),
            'release': (window.release_switch, window.release_warning)}


@pytest.fixture
def opener():
    """The player window that opens the guide, a stand-in with its settings check; set up before the guide, so
    it outlives the guide's closing."""
    from PySide6.QtWidgets import QWidget
    QApplication.instance() or QApplication([])         # set up before the guide's fixture makes it
    player = QWidget()
    player.settings_check = object()
    return player


@pytest.mark.parametrize('switch, by_player', [('mpv', True), ('release', True), ('release', False)])
def test_a_switch_change_windows_did_not_save_shows_the_setting_in_use(opener, guide, monkeypatch, switch,
                                                                       by_player):
    """Off means off: a switch turned off whose change its store did not keep shows the setting in use, read
    back (enabled(): still on), with a Warning under it that the change is not kept, also run on its own; the
    player that opened the guide gets the change to say (its settings_check). A change kept later takes the
    Warning away."""
    from luxacris import release_check
    module = {'mpv': mpv_updates, 'release': release_check}[switch]
    held, given = [True], []
    monkeypatch.setattr(release_check, 'off_reason', lambda *_, **__: '')
    monkeypatch.setattr(mpv_updates, 'off_reason', lambda *_, **__: '')
    monkeypatch.setattr(module, 'enabled', lambda: held[-1])
    monkeypatch.setattr(module, 'set_enabled', lambda on, check=None: given.append(check) or False)   # not kept
    window = guide(parent=opener if by_player else None)
    box, warning = switches(window)[switch]
    assert box.isChecked() and warning.isHidden()
    box.setChecked(False)
    assert box.isChecked() and not warning.isHidden() and given == [opener.settings_check if by_player else None]
    assert warning.kind == 'warning' and warning.message() == extension_setup.SWITCH_NOT_SAVED == (
        'Windows could not save this change, so it is not kept. The switch shows the setting in use.')
    if switch == 'release':
        assert window.release_status.text() == release_check.status_line(on=True)
    assert all(w.isHidden() for name, (_b, w) in switches(window).items() if name != switch)
    monkeypatch.setattr(module, 'set_enabled', lambda on, check=None: held.append(on) or True)      # kept now
    box.setChecked(False)
    assert not box.isChecked() and warning.isHidden()

def test_firefox_connection_reads_the_mozilla_registration(tmp_path, monkeypatch):
    manifest = tmp_path / 'firefox-native-host.json'
    manifest.touch()
    import winreg
    key = r'Software\Mozilla\NativeMessagingHosts\com.luxacris.player'
    monkeypatch.setattr(extension_setup, '_registry_default',lambda hive, path:
                        str(manifest) if (hive,path) == (winreg.HKEY_CURRENT_USER,key) else None)
    assert extension_setup.connection_configured(tmp_path,'firefox')
    assert not extension_setup.connection_configured(tmp_path / 'other','firefox')
