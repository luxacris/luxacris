# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import ctypes
import json

import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QLabel

from conftest import background_window
from luxacris import component_updates, extension_setup, mpv_updates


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


def test_update_status_is_dated(guide, tmp_path):
    folder = tmp_path / 'Updates'
    folder.mkdir()
    component_updates.save_state(folder, {'status': 'YouTube extraction is up to date', 'last_check': 1.79e9})
    assert guide().update_status.text().startswith('Last checked ')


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


def test_yt_dlp_is_not_included_and_downloads_only_after_the_user_confirms(guide, monkeypatch):
    """The player ships no yt-dlp: Browser setup says which copy plays the videos,
    or why none does, and Download yt-dlp asks first, then fetches the verified release."""
    from luxacris.ytdlp import Copy, NOT_FOUND, TERMS_NOTE
    found = {'copy': Copy('auto', reason=NOT_FOUND)}
    monkeypatch.setattr(extension_setup, 'resolve', lambda source: found['copy'])
    monkeypatch.setattr(extension_setup, 'installed', lambda: False)
    window = guide()
    text = ' '.join(label.text() for label in window.findChildren(QLabel))
    assert 'not included' in text and TERMS_NOTE in text
    assert window.ytdlp_status.text().startswith(f'yt-dlp is not installed: {NOT_FOUND}.')
    assert not window.download.isHidden() and not window.download.isEnabled()     # a checkout downloads nothing
    monkeypatch.setattr(extension_setup, 'installed', lambda: True)
    window.refresh_ytdlp()
    assert window.download.isEnabled() and window.download.text() == 'Download yt-dlp…'
    checks = []

    def check(folder, now=None, force=False):
        checks.append(force)
        return {'pending': {'version': '2026.09.29'}, 'status': 'ready'}

    def activate():
        found['copy'] = Copy('auto', r'C:\u\Updates\2026.09.29\yt-dlp.exe', 'downloaded', '2026.09.29')
        return found['copy'].path
    monkeypatch.setattr(component_updates, 'check_for_update', check)
    monkeypatch.setattr(component_updates, 'activate', activate)
    asked = []
    monkeypatch.setattr(extension_setup.ExtensionSetup, 'ask_download', lambda self: asked.append(1) or False)
    window.download.click()
    assert asked == [1] and checks == []                    # declined: nothing fetched
    monkeypatch.setattr(extension_setup.ExtensionSetup, 'ask_download', lambda self: asked.append(2) or True)
    window.download.click()
    assert asked == [1, 2] and checks == [True]
    assert window.ytdlp_status.text() == ('yt-dlp 2026.09.29 · downloaded by the player\n'
                                          r'C:\u\Updates\2026.09.29\yt-dlp.exe' '\nDownloaded · the next video uses it')
    assert window.download.isHidden()
    # The updates switch names what it updates; never "YouTube".
    from PySide6.QtWidgets import QCheckBox
    names = [box.text() for box in window.findChildren(QCheckBox)]
    assert 'Keep the downloaded yt-dlp and Deno up to date' in names and not [name for name in names if 'YouTube' in name]


def test_download_activates_a_copy_another_process_downloaded(guide, monkeypatch):
    from luxacris.ytdlp import Copy, NOT_FOUND
    found = {'copy': Copy('auto', reason=NOT_FOUND)}
    monkeypatch.setattr(extension_setup, 'resolve', lambda source: found['copy'])
    monkeypatch.setattr(extension_setup, 'installed', lambda: True)
    window = guide()
    monkeypatch.setattr(component_updates, 'check_for_update',
                        lambda folder, now=None, force=False: {'status': component_updates.UP_TO_DATE})
    activated = []

    def activate():
        activated.append(1)
        found['copy'] = Copy('auto', r'C:\u\Updates\2026.09.29\yt-dlp.exe', 'downloaded', '2026.09.29')
        return found['copy'].path
    monkeypatch.setattr(component_updates, 'activate', activate)
    monkeypatch.setattr(extension_setup.ExtensionSetup, 'ask_download', lambda self: True)
    window.refresh_ytdlp()
    window.download.click()
    assert activated == [1] and window.ytdlp_status.text().endswith('Downloaded · the next video uses it')


def test_the_browser_players_next_video_runs_a_copy_downloaded_since_mpv_started(monkeypatch):
    """Browser setup downloads while the browser player runs: its next video gives the hook the copy."""
    from types import SimpleNamespace
    from luxacris import ytdlp
    from luxacris.app import PlayerWindow
    sent = []
    backend = SimpleNamespace(ytdl_path=ytdlp.NO_COPY, connected=True, command=lambda *args: sent.append(args))
    window = SimpleNamespace(backend=backend)
    copy = {'path': ytdlp.NO_COPY}
    monkeypatch.setattr(ytdlp, 'resolve', lambda source='auto', own='': SimpleNamespace(hook_path=copy['path']))
    PlayerWindow._send_ytdlp_path(window)
    assert sent == []                                       # nothing changed
    copy['path'] = r'C:\u\Updates\2026.09.29\yt-dlp.exe'
    PlayerWindow._send_ytdlp_path(window)
    PlayerWindow._send_ytdlp_path(window)
    assert sent == [('change-list', 'script-opts', 'append', f'ytdl_hook-ytdl_path={copy["path"]}')]
    assert backend.ytdl_path == copy['path']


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
    assert 'downloads the newer Deno that a player update names' in notes and 'Your own yt-dlp and Deno' in notes
    footer = window.next_note.parentWidget()
    buttons = footer.findChildren(QPushButton)
    assert [button.text() for button in buttons] == ['Close'] and buttons[0].objectName() == 'primary'
    from pathlib import Path
    assert 'youtube.com' not in Path(extension_setup.__file__).read_text(encoding='utf-8')


def test_download_deno_shows_only_without_a_runtime_and_asks_first(guide, monkeypatch):
    from luxacris import deno_runtime
    from luxacris.ytdlp import Copy, DENO_NOT_FOUND
    found = {'copy': Copy('deno', reason=DENO_NOT_FOUND)}
    monkeypatch.setattr(extension_setup, 'find_deno', lambda: found['copy'])
    monkeypatch.setattr(extension_setup, 'installed', lambda: True)
    window = guide()
    window.refresh_deno()
    assert window.deno_status.text().startswith(f'No JavaScript runtime for yt-dlp: {DENO_NOT_FOUND}.')
    assert not window.download_deno.isHidden() and window.download_deno.isEnabled()
    assert window.download_deno.text() == 'Download Deno…'
    assert "Deno's official release on GitHub" in window.download_deno.toolTip()
    downloads = []

    def download():
        downloads.append(1)
        found['copy'] = Copy('deno', r'C:\u\Updates\deno\2.9.7\deno.exe', 'downloaded', '2.9.7')
        return {'status': 'Deno 2.9.7 is installed', 'deno': {'version': '2.9.7'}}
    monkeypatch.setattr(deno_runtime, 'download', download)
    monkeypatch.setattr(deno_runtime, 'activate', lambda: found['copy'].path)
    ytdlp_copy = {'now': Copy('auto', r'C:\u\Updates\2026.10.26\yt-dlp.exe', 'downloaded', '2026.10.26')}
    monkeypatch.setattr(extension_setup, 'resolve', lambda source: ytdlp_copy['now'])
    asked = []
    monkeypatch.setattr(extension_setup.ExtensionSetup, 'ask_deno', lambda self: asked.append(1) or False)
    window.download_deno.click()
    assert asked == [1] and downloads == []
    monkeypatch.setattr(extension_setup.ExtensionSetup, 'ask_deno', lambda self: asked.append(2) or True)
    window.download_deno.click()
    assert asked == [1, 2] and downloads == [1]
    assert window.deno_status.text() == ('Deno 2.9.7 · downloaded by the player\n'
                                         r'C:\u\Updates\deno\2.9.7\deno.exe' '\nDownloaded · the next video uses it')
    assert window.download_deno.isHidden()
    # Another yt-dlp is not told of it (it may not take the option): the player's next start uses it.
    ytdlp_copy['now'] = Copy('auto', 'C:/tools/yt-dlp.exe', 'path')
    window._deno_downloaded({'status': 'Deno 2.9.7 is installed', 'deno': {'version': '2.9.7'}})
    assert window.deno_status.text().endswith('\nDownloaded · used from the next start of the player')
    # A checkout downloads nothing.
    found['copy'] = Copy('deno', reason=DENO_NOT_FOUND)
    monkeypatch.setattr(extension_setup, 'installed', lambda: False)
    window.refresh_deno()
    assert not window.download_deno.isHidden() and not window.download_deno.isEnabled()


def test_download_says_another_player_or_the_folder_s_own_error_in_plain_words(guide, monkeypatch):
    from luxacris.ytdlp import Copy, NOT_FOUND
    monkeypatch.setattr(extension_setup, 'resolve', lambda source: Copy('auto', reason=NOT_FOUND))
    monkeypatch.setattr(extension_setup, 'installed', lambda: True)
    monkeypatch.setattr(extension_setup.ExtensionSetup, 'ask_download', lambda self: True)
    window = guide()
    for error, text in ((component_updates.Busy('another player holds the update lock'),
                         'yt-dlp not downloaded: another update is running; try again in a moment'),
                        (PermissionError(13, 'Access is denied', r'C:\Users\someone\Updates\state.json'),
                         'yt-dlp not downloaded: the update folder could not be used (Access is denied)')):
        def fail(folder, now=None, force=False, error=error):
            raise error
        monkeypatch.setattr(component_updates, 'check_for_update', fail)
        window.refresh_ytdlp()
        window.download.click()
        assert window.ytdlp_status.text().endswith(text) and 'state.json' not in window.ytdlp_status.text()


def test_a_switch_that_names_no_file_is_browser_setups_reason_and_nothing_is_downloaded(guide, monkeypatch, tmp_path):
    """LUXACRIS_YT_DLP and LUXACRIS_DENO naming no file: the yt-dlp card names each switch, and neither
    Download is offered or runs (off means off: nothing in its place)."""
    from luxacris import ytdlp
    monkeypatch.setattr(extension_setup, 'resolve', ytdlp.resolve)
    monkeypatch.setattr(extension_setup, 'find_deno', ytdlp.deno)
    monkeypatch.setattr(extension_setup, 'installed', lambda: True)
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(tmp_path / 'gone' / 'yt-dlp.exe'))
    monkeypatch.setenv('LUXACRIS_DENO', str(tmp_path / 'gone' / 'deno.exe'))
    window = guide()
    window.refresh_ytdlp()
    window.refresh_deno()
    assert window.ytdlp_status.text() == f"Videos cannot play in the desktop player: {ytdlp.resolve('auto').reason}"
    assert 'LUXACRIS_YT_DLP names ' in window.ytdlp_status.text()
    assert window.deno_status.text() == f'yt-dlp uses no JavaScript runtime: {ytdlp.deno().reason}'
    assert window.download.isHidden() and not window.download.isEnabled()
    assert window.download_deno.isHidden() and not window.download_deno.isEnabled()
    asked = []
    monkeypatch.setattr(extension_setup.ExtensionSetup, 'ask_download', lambda self: asked.append(1) or True)
    monkeypatch.setattr(extension_setup.ExtensionSetup, 'ask_deno', lambda self: asked.append(2) or True)
    window.download_ytdlp()
    window.download_deno_runtime()
    assert asked == []


def switches(window):
    """Each switch both players share in the guide, with the Warning under it."""
    return {'updates': (window.updates_switch, window.updates_warning),
            'mpv': (window.mpv_updates, window.mpv_warning),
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


@pytest.mark.parametrize('switch, by_player', [('updates', True), ('mpv', True), ('release', True),
                                               ('updates', False)])
def test_a_switch_change_windows_did_not_save_shows_the_setting_in_use(opener, guide, monkeypatch, switch,
                                                                       by_player):
    """Off means off: a switch turned off whose change its store did not keep shows the setting in use, read
    back (enabled(): still on), with a Warning under it that the change is not kept, also run on its own; the
    player that opened the guide gets the change to say (its settings_check). A change kept later takes the
    Warning away."""
    from luxacris import release_check
    module = {'updates': component_updates, 'mpv': mpv_updates, 'release': release_check}[switch]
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
