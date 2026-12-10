# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Offline, reusable installation guide. No browser settings are automated."""
import json
from pathlib import Path
import sys

from PySide6.QtCore import QMimeData, QSignalBlocker, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QRadioButton, QScrollArea, QTabBar, QVBoxLayout, QWidget)

from . import design_tokens as T
from .config import ROOT
from . import firefox_release
from .local_ytdlp import YtdlpPage
from .player_ui import MessageLabel
from .settings_check import SWITCH_NOT_SAVED, SettingsCheck
from .ytdlp import TERMS_NOTE

# The footer's note: Browser setup opens no site.
NEXT_NOTE = "Then open a video in the browser and turn on the switch next to the player's gear, as in step 4."
# Under step 4, by browser: the switch shows in a private window only once the browser allows the extension there.
PRIVATE_WINDOWS = {
    'edge': 'In InPrivate windows the switch shows once you allow the extension there: Details on its card, '
            'then Allow in InPrivate.',
    'chrome': 'In incognito windows the switch shows once you allow the extension there: Details on its card, '
              'then Allow in Incognito.',
    'firefox': 'In private windows the switch shows once you allow the add-on there: open it in about:addons and '
               'set Run in Private Windows to Allow.',
}

# The approved palette (design_tokens): ink surfaces, a yellow primary button and tab
# underline, a white focus ring that never touches yellow.
GUIDE_STYLE = f"""
QDialog {{ background: {T.SURFACE_BASE}; color: {T.TEXT_PRIMARY}; font: 10pt "{T.FONT_FAMILY}", "{T.FONT_FALLBACK}"; }}
QScrollArea, QWidget#guideContent {{ background: {T.SURFACE_BASE}; border: none; }}
QLabel {{ color: {T.TEXT_PRIMARY}; background: transparent; }}
QLabel#muted {{ color: {T.TEXT_SECONDARY}; }}
QLabel#warning {{ color: {T.WARNING}; }}
QLabel#heading {{ font-family: "{T.FONT_FAMILY_DISPLAY}", "{T.FONT_FALLBACK}"; font-size: 22pt; font-weight: 600; }}
QLabel#step {{ font-size: 12pt; font-weight: 600; }}
QLabel#section {{ color: {T.TEXT_SECONDARY}; font-weight: 600; }}
QFrame#card {{ background: {T.SURFACE_RAISED}; border: 1px solid {T.SEPARATOR}; border-radius: 12px; }}
QLineEdit {{ background: {T.SURFACE_BASE}; color: {T.TEXT_PRIMARY}; border: 1px solid {T.BORDER_CONTROL};
            padding: 9px; border-radius: 6px; font-size: 9pt; }}
QLineEdit:focus {{ border: 2px solid {T.FOCUS_RING}; }}
QPushButton {{ color: {T.TEXT_PRIMARY}; background: {T.SURFACE_OVERLAY}; border: 1px solid {T.BORDER_CONTROL};
              border-radius: 7px; padding: 9px 16px; }}
QPushButton:hover {{ background: {T.SURFACE_HOVER}; }}
QPushButton:focus {{ border: 2px solid {T.FOCUS_RING}; }}
QPushButton:disabled {{ color: {T.TEXT_DISABLED}; }}
QPushButton#primary {{ background: {T.ACCENT}; color: {T.TEXT_ON_ACCENT}; border-color: {T.ACCENT}; font-weight: 600; }}
QPushButton#primary:hover {{ background: {T.ACCENT_HOVER}; border-color: {T.ACCENT_HOVER}; }}
QPushButton#primary:focus {{ border: 2px solid {T.FOCUS_RING}; }}
QCheckBox, QRadioButton {{ color: {T.TEXT_PRIMARY}; spacing: 9px; }}
QTabBar::tab {{ background: {T.SURFACE_RAISED}; color: {T.TEXT_SECONDARY}; padding: 10px 30px; }}
QTabBar::tab:selected {{ background: {T.SURFACE_OVERLAY}; color: {T.TEXT_PRIMARY}; border-bottom: 3px solid {T.ACCENT}; }}
QTabBar::tab:selected:focus {{ border-bottom: 3px solid {T.FOCUS_RING}; }}
"""

# Browser key: tab title, registry vendor, executable registered under App Paths,
# and where each browser places its Developer mode switch.
BROWSERS = {
    'edge': ('Microsoft Edge', r'Microsoft\Edge', 'msedge.exe', 'in the left sidebar'),
    'chrome': ('Google Chrome', r'Google\Chrome', 'chrome.exe', 'in the top-right corner'),
    'firefox': ('Mozilla Firefox', 'Mozilla', 'firefox.exe', ''),
}


def _registry_default(hive, path):
    import winreg
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
                value = winreg.QueryValueEx(key, '')[0]
            if isinstance(value, str) and value:
                return value
        except OSError:
            pass
    return None


def browser_installed(browser):
    """Best effort: portable or unusual installs may not be detected."""
    if sys.platform != 'win32':
        return True
    import winreg
    executable = BROWSERS[browser][2]
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        value = _registry_default(hive, rf'Software\Microsoft\Windows\CurrentVersion\App Paths\{executable}')
        if value and Path(value.strip('"')).is_file():
            return True
    return False


def connection_configured(root, browser):
    """Whether the registered host manifest belongs to this installation."""
    if sys.platform != 'win32':
        return False
    import winreg
    manifest = Path(root) / f'{browser}-native-host.json'
    value = _registry_default(winreg.HKEY_CURRENT_USER,
                              rf'Software\{BROWSERS[browser][1]}\NativeMessagingHosts\com.luxacris.player')
    try:
        return bool(value) and manifest.is_file() and Path(value).resolve() == manifest.resolve()
    except OSError:
        return False


def high_contrast():
    """Windows high contrast: keep system colors instead of the dark theme."""
    if sys.platform != 'win32':
        return False
    import ctypes
    from ctypes import wintypes

    class HighContrast(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.UINT), ('dwFlags', wintypes.DWORD),
                    ('lpszDefaultScheme', wintypes.LPWSTR)]
    value = HighContrast(cbSize=ctypes.sizeof(HighContrast))
    # SPI_GETHIGHCONTRAST, HCF_HIGHCONTRASTON
    if not ctypes.windll.user32.SystemParametersInfoW(0x42, value.cbSize, ctypes.byref(value), 0):
        return False
    return bool(value.dwFlags & 1)


def preferred_browser(root):
    installed = [name for name in BROWSERS if browser_installed(name)]
    for name in installed + list(BROWSERS):
        if connection_configured(root, name):
            return name
    return installed[0] if installed else 'edge'


class SetupPage(YtdlpPage):
    """The yt-dlp page as Browser setup shows it (its host): outcomes on the card's line, no log, a change not kept
    said on the card (its own settings check), the page drawn again in the card. The YouTube player reads the copy
    and the Deno as each video opens (player_source._ytdl_ready), so a change needs nothing more."""
    SHARED_NOTE = 'One setting for both players: the local player uses this copy too (Video ▸ Addresses ▸ yt-dlp).'

    def __init__(self, setup):
        super().__init__()
        self.window = setup         # the questions' parent

    def _say(self, text, ms):
        self.window.say(text, ms)

    def _check(self):
        return self.window.ytdlp_check

    def _refresh(self):
        card = self.window.ytdlp_card
        focus = QApplication.focusWidget()
        card.options('ytdlp', focus.property('title') if focus is not None and card.isAncestorOf(focus) else None)


class YtdlpCard(QWidget):
    """Draws a page of the player's menu with the guide's widgets, from the same calls (``fill(card)``: note,
    section, row, toggle_row, options): a copy to choose is a radio button, a switch a check box, an action a
    button with its value beside it, greyed with its reason as its tip; a row without an action is its title as
    text. A copy is picked as a row of the menu is: by a click or a key on it (Space), never by moving between the
    copies (arrow keys move the focus only). Each action draws the page again (options), so every widget shows the
    setting in use."""

    def __init__(self, fill):
        super().__init__()
        self._fill = fill
        self.status_note = None     # the page's first line (YtdlpPage._fill_ytdlp sets it)
        self.rows = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.options()

    def options(self, page=None, focus=None):
        """Draw the page again; the focus goes to the row titled ``focus``."""
        old, self.rows = self.rows, QWidget(self)
        self._page = QVBoxLayout(self.rows)
        self._page.setContentsMargins(0, 0, 0, 0)
        self._page.setSpacing(8)
        self._fill(self)
        if old is None:
            self._layout.addWidget(self.rows)
        else:
            self._layout.replaceWidget(old, self.rows)
            old.hide()
            old.deleteLater()       # it may hold the button whose click runs this
        self.rows.show()
        if focus:
            found = [w for w in self.rows.findChildren(QWidget) if w.isEnabled()
                     and w.focusPolicy() != Qt.FocusPolicy.NoFocus and w.property('title') == focus]
            if found:
                found[0].setFocus()

    def _stay(self, page, callback, focus):
        def run(_=False):
            callback()
            self.options(page, focus)
        return run

    def _label(self, text, name=None):
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        if name:
            label.setObjectName(name)
        return label

    def note(self, text, kind=None):
        if kind == 'warning':
            label = MessageLabel('warning', text, icon_x=0, icon_size=18, margins=(26, 0, 0, 0))
            label.setObjectName('warning')
        else:
            label = self._label(text, kind)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._page.addWidget(label)
        return label

    def section(self, text):
        label = self._label(text, 'section')
        self._page.addWidget(label)
        return label

    def row(self, title, value='', callback=None, checked=None, opens=None, reason=None):
        """``checked``: a copy to choose (its radio button's state); ``opens`` is the player's control channel's
        (none here)."""
        value = reason.short if reason else value
        if callback is None:
            return self._add(self._label(title), title, value, None)
        button = QPushButton(title) if checked is None else QRadioButton(title)
        if checked is not None:
            # Not Qt's group of radio buttons, whose arrow keys pick the next copy (for both players) as they move.
            button.setAutoExclusive(False)
            button.setChecked(checked)
        button.clicked.connect(callback)
        return self._add(button, title, value, reason)

    def toggle_row(self, title, value, checked, callback):
        box = QCheckBox(title)
        box.setChecked(checked)
        box.toggled.connect(callback)
        return self._add(box, title, value, None)

    def _add(self, control, title, value, reason):
        control.setProperty('title', title)
        control.setAccessibleName(f'{title} {value}'.strip())
        if reason:
            control.setEnabled(False)
            control.setToolTip(reason)
        line = QHBoxLayout()
        line.addWidget(control)
        if value:
            line.addWidget(self._label(value, 'muted'), 1)
        else:
            line.addStretch()
        self._page.addLayout(line)
        return control


class ExtensionSetup(QDialog):
    def __init__(self, parent=None, root: Path = ROOT, browser: str | None = None):
        super().__init__(parent)
        self.root = Path(root)
        self.setWindowTitle('Browser setup · Lux Acris for the browser')
        if not high_contrast():
            self.setStyleSheet(GUIDE_STYLE)
        screen = (parent.screen() if parent is not None else None) or QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            self.resize(min(780, available.width() - 60), min(760, available.height() - 80))
        frame = QVBoxLayout(self)
        frame.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName('guideContent')
        scroll.setWidget(content)
        frame.addWidget(scroll)
        outer = QVBoxLayout(content)
        outer.setContentsMargins(30, 24, 30, 24)
        outer.setSpacing(14)
        heading = QLabel('Add the extension to your browser')
        heading.setObjectName('heading')
        heading.setWordWrap(True)
        outer.addWidget(heading)
        intro = QLabel('Add it once. Then play YouTube videos here with the switch in YouTube\'s player controls.')
        intro.setWordWrap(True)
        intro.setObjectName('muted')
        outer.addWidget(intro)
        self.tabs = QTabBar()
        self.browsers = list(BROWSERS)
        for name in self.browsers:
            self.tabs.addTab(BROWSERS[name][0])
        self.tabs.setAccessibleName('Browser')
        outer.addWidget(self.tabs)
        self.connection = QLabel()
        self.connection.setWordWrap(True)
        self.connection.setObjectName('muted')
        outer.addWidget(self.connection)
        card = QFrame()
        card.setObjectName('card')
        steps = QVBoxLayout(card)
        steps.setContentsMargins(20, 18, 20, 18)
        steps.setSpacing(12)
        self.step_one = QLabel()
        self.step_one.setObjectName('step')
        self.step_one.setWordWrap(True)
        steps.addWidget(self.step_one)
        row = QHBoxLayout()
        steps.addLayout(row)
        self.address = QLineEdit()
        self.address.setReadOnly(True)
        self.address.setAccessibleName('Extensions page address')
        self.step_one.setBuddy(self.address)
        row.addWidget(self.address, 1)
        self.copy_address = QPushButton('Copy address')
        self.copy_address.clicked.connect(lambda: self.copy(self.address.text(), self.copy_address))
        row.addWidget(self.copy_address)
        self.step_two = QLabel()
        self.step_two.setWordWrap(True)
        self.step_two.setObjectName('step')
        steps.addWidget(self.step_two)
        label = QLabel('3   Click Load unpacked. Select this folder:')
        label.setWordWrap(True)
        label.setObjectName('step')
        steps.addWidget(label)
        extension = self.root / 'edge-extension'
        self.folder = QLineEdit(str(extension))
        self.folder.setReadOnly(True)
        self.folder.setAccessibleName('Extension folder')
        label.setBuddy(self.folder)
        steps.addWidget(self.folder)
        self.missing = MessageLabel('warning', 'The extension files are missing from this folder. '
                                    'Reinstall the players, then open this guide again.',
                                    icon_x=0, icon_size=18, margins=(26, 0, 0, 0))
        self.missing.setObjectName('warning')
        self.missing.setWordWrap(True)
        # Parent it first: showing an unparented label opens a stray window.
        steps.addWidget(self.missing)
        self.missing.setVisible(not (extension / 'manifest.json').is_file())
        row = QHBoxLayout()
        steps.addLayout(row)
        self.copy_folder = QPushButton('Copy folder path')
        self.copy_folder.clicked.connect(lambda: self.copy(self.folder.text(), self.copy_folder))
        row.addWidget(self.copy_folder)
        self.open_folder = QPushButton('Show folder')
        self.open_folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder.text())))
        self.open_folder.setEnabled(extension.is_dir())
        row.addWidget(self.open_folder)
        row.addStretch()
        note = QLabel('Paste the path into the folder picker, press Enter, then Select Folder.')
        note.setObjectName('muted')
        note.setWordWrap(True)
        steps.addWidget(note)
        label = QLabel('4   Refresh YouTube, then turn on the switch next to the gear.')
        label.setObjectName('step')
        label.setWordWrap(True)
        steps.addWidget(label)
        self.private_note = QLabel()        # the tab's browser (refresh_browser)
        self.private_note.setObjectName('muted')
        self.private_note.setWordWrap(True)
        steps.addWidget(self.private_note)
        outer.addWidget(card)
        self.chromium_steps = card
        info = self.root / 'build-info.json'
        firefox = json.loads(info.read_bytes()).get('firefox', {}) if info.is_file() else {}
        steps = firefox_release.notice(firefox)
        if firefox.get('compatible'):
            steps += ("\n\nIn Firefox, open about:addons. In the gear menu, choose Install Add-on From File…, "
                      "select the downloaded .xpi and confirm. Refresh YouTube and turn on the switch next to the gear."
                      "\n\n" + PRIVATE_WINDOWS['firefox'])
        self.firefox_instructions = steps
        self.firefox_steps = QLabel(steps)
        self.firefox_steps.setWordWrap(True)
        self.firefox_steps.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        outer.addWidget(self.firefox_steps)
        self._ytdlp_card(outer)
        more = QPushButton('More options')
        more.setCheckable(True)
        more.setAccessibleName('More options')
        outer.addWidget(more, alignment=Qt.AlignmentFlag.AlignLeft)
        details = QWidget()
        details.hide()
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(details)
        more.toggled.connect(details.setVisible)
        more.toggled.connect(lambda opened: more.setText('Fewer options' if opened else 'More options'))
        self.chromium_help = QLabel('If the browser asks to turn off developer mode extensions, keep this one on.\n'
                           'If Developer mode cannot be turned on, your organization manages this browser.\n'
                           'After an app update: reload the extension and refresh YouTube.')
        self.chromium_help.setWordWrap(True)
        details_layout.addWidget(self.chromium_help)
        help_text = QLabel('Reopen this guide: Start → Lux Acris → Browser setup.\n'
                           'Uninstall: remove the extension, then the app in Windows Settings → Apps → Installed apps.')
        help_text.setObjectName('muted')
        help_text.setWordWrap(True)
        details_layout.addWidget(help_text)
        from . import mpv_updates
        self.mpv_updates = QCheckBox('Automatically install mpv security updates')
        # Off means off: a build that cannot check shows the switch off and greyed, and the
        # status line below says why (the saved setting is kept for a build that can).
        self.mpv_updates.setChecked(not mpv_updates.off_reason() and mpv_updates.enabled())
        self.mpv_updates.setEnabled(not mpv_updates.off_reason())
        details_layout.addWidget(self.mpv_updates)
        self.mpv_warning = self._switch(self.mpv_updates, mpv_updates, details_layout)
        mpv_note = QLabel('Checks weekly for an mpv build tested for both players; it applies on the next '
                          'launch, and the installed mpv stays as the fallback. Turn this off and restart '
                          'to use the installed mpv. Other components update with the app installer.')
        mpv_note.setWordWrap(True)
        mpv_note.setObjectName('muted')
        details_layout.addWidget(mpv_note)
        self.mpv_status = QLabel('\n'.join(text for text in (mpv_updates.planned_text(), mpv_updates.status_text())
                                           if text))
        self.mpv_status.setObjectName('muted')
        self.mpv_status.setWordWrap(True)
        details_layout.addWidget(self.mpv_status)
        self._release_options(details_layout)
        outer.addStretch()
        footer = QWidget()
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(30, 12, 30, 20)
        row = QHBoxLayout()
        footer_layout.addLayout(row)
        # The footer's one action is Close; the note says what comes next (no site is opened from here).
        self.next_note = QLabel(NEXT_NOTE)
        self.next_note.setObjectName('muted')
        self.next_note.setWordWrap(True)
        row.addWidget(self.next_note, 1)
        close = QPushButton('Close')
        close.setObjectName('primary')
        close.clicked.connect(self.close)
        row.addWidget(close)
        frame.addWidget(footer)
        if browser not in BROWSERS:
            browser = preferred_browser(self.root)
        self.tabs.setCurrentIndex(self.browsers.index(browser))
        self.tabs.currentChanged.connect(self.refresh_browser)
        self.refresh_browser()

    def _release_options(self, layout):
        """New versions (luxacris.release_check): the switch both players share, greyed with the
        reason where this build cannot check, the last check's outcome, and Download while a newer
        release is out (it opens the release page in the browser; nothing is downloaded here)."""
        from . import release_check
        reason = release_check.off_reason()
        self.release_switch = QCheckBox(release_check.SWITCH)
        # Off means off: a build that cannot check shows the switch off and greyed, the status says why.
        self.release_switch.setChecked(not reason and release_check.enabled())
        self.release_switch.setEnabled(not reason)
        layout.addWidget(self.release_switch)
        self.release_warning = self._switch(self.release_switch, release_check, layout, lambda: refresh())
        note = QLabel(release_check.NOTE)
        note.setWordWrap(True)
        note.setObjectName('muted')
        layout.addWidget(note)
        self.release_status = QLabel()
        # Plain text: a reason can carry words from GitHub's answer.
        self.release_status.setTextFormat(Qt.TextFormat.PlainText)
        self.release_status.setObjectName('muted')
        self.release_status.setWordWrap(True)
        layout.addWidget(self.release_status)
        self.release_download = QPushButton('Download')
        self.release_download.setToolTip(release_check.DOWNLOAD_TIP)
        self.release_download.setAccessibleDescription(release_check.DOWNLOAD_TIP)
        layout.addWidget(self.release_download, alignment=Qt.AlignmentFlag.AlignLeft)

        def refresh(_=None):
            on = self.release_switch.isChecked()
            self.release_status.setText(release_check.status_line(on=on))
            found = None if reason or not on else release_check.newer(release_check.read_state(),
                                                                       release_check.running_version())
            self.release_download.setVisible(found is not None)
            self._release_url = found[1] if found else None

        self.release_download.clicked.connect(lambda: self._release_url and release_check.open_page(self._release_url))
        refresh()

    def _switch(self, box, module, layout, refresh=None):
        """A switch both players share (mpv_updates, release_check): after a change it shows
        the setting in use, `module.enabled()` (off means off: never shown off while the checks run), with a
        Warning under it when its store did not keep the change (set_enabled's answer); the player that opened
        the guide logs and says it too (its settings_check). The Warning, hidden until then, is returned."""
        check = getattr(self.parent(), 'settings_check', None)
        warning = MessageLabel('warning', icon_x=0, icon_size=18, margins=(26, 0, 0, 0))
        warning.setObjectName('warning')
        warning.setWordWrap(True)
        warning.setText(SWITCH_NOT_SAVED)
        layout.addWidget(warning)       # parented before it can show (no stray window)
        warning.hide()

        def toggled(on):
            kept = module.set_enabled(on, check)
            used = module.enabled()
            if used != on:
                blocker = QSignalBlocker(box)
                box.setChecked(used)
                blocker.unblock()
            warning.setVisible(not kept)
            if refresh is not None:
                refresh()
        box.toggled.connect(toggled)
        return warning

    def _ytdlp_card(self, outer):
        """yt-dlp, which plays the videos: the local player's yt-dlp page (local_ytdlp.YtdlpPage, one definition for
        both players), drawn by YtdlpCard; the copy chosen here is the one both players run (ytdlp.choice)."""
        card = QFrame()
        card.setObjectName('card')
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        title = QLabel('yt-dlp')
        title.setObjectName('step')
        title.setWordWrap(True)
        layout.addWidget(title)
        about = QLabel('The desktop player opens web videos through yt-dlp, a separate open-source program that '
                       'is not included: your own copy (on PATH, or yt-dlp.exe next to the player), or one the '
                       'player downloads when you ask. ' + TERMS_NOTE)
        about.setObjectName('muted')
        about.setWordWrap(True)
        layout.addWidget(about)
        self.ytdlp = SetupPage(self)
        self.ytdlp_card = YtdlpCard(self.ytdlp._fill_ytdlp)
        layout.addWidget(self.ytdlp_card)
        # An action's outcome (the local player says it on the picture), and a change its store did not keep.
        self.ytdlp_said = QLabel()
        self.ytdlp_said.setTextFormat(Qt.TextFormat.PlainText)
        self.ytdlp_said.setWordWrap(True)
        layout.addWidget(self.ytdlp_said)
        self.ytdlp_said.hide()
        self.ytdlp_warning = MessageLabel('warning', icon_x=0, icon_size=18, margins=(26, 0, 0, 0))
        self.ytdlp_warning.setObjectName('warning')
        layout.addWidget(self.ytdlp_warning)    # parented before it can show (no stray window)
        self.ytdlp_warning.hide()
        self.ytdlp_check = SettingsCheck(lambda line: None, self._ytdlp_not_saved, self)
        self._said_timer = QTimer(self)
        self._said_timer.setSingleShot(True)
        self._said_timer.timeout.connect(self.ytdlp_said.hide)
        outer.addWidget(card)

    def showEvent(self, event):
        """Shown (again: the player keeps its guide): the yt-dlp card from the setting in force, which the other player
        may have changed since."""
        super().showEvent(event)
        self.ytdlp._refresh()

    def _ytdlp_not_saved(self, text):
        self.ytdlp_warning.setText(text)
        self.ytdlp_warning.show()

    def say(self, text, ms):
        """The yt-dlp card's outcome line, for about ``ms`` milliseconds."""
        self.ytdlp_said.setText(text)
        self.ytdlp_said.show()
        self._said_timer.start(ms)

    # Extra clipboard formats for each copy, {MIME name: bytes} (the package check keeps its copies out of
    # clipboard history: package_check.PRIVATE_CLIPBOARD).
    clipboard_formats = {}

    def copy(self, value, button):
        data = QMimeData()
        data.setText(value)
        for name, raw in self.clipboard_formats.items():
            data.setData(name, raw)
        QApplication.clipboard().setMimeData(data)
        original = 'Copy address' if button is self.copy_address else 'Copy folder path'
        button.setText('Copied')
        QTimer.singleShot(1600, self, lambda: button.setText(original))

    def refresh_browser(self, *_):
        browser = self.browsers[max(0, self.tabs.currentIndex())]
        name = BROWSERS[browser][0].split()[-1]
        firefox = browser == 'firefox'
        self.chromium_steps.setVisible(not firefox)
        self.chromium_help.setVisible(not firefox)
        self.firefox_steps.setVisible(firefox)
        if not firefox:
            self.address.setText(f'{browser}://extensions')
            self.step_one.setText(f'1   Paste this address into {name} and press Enter.')
            self.step_two.setText(f'2   Turn on Developer mode ({BROWSERS[browser][3]}).')
            self.private_note.setText(PRIVATE_WINDOWS[browser])
        self.next_note.setVisible(not firefox)
        configured = connection_configured(self.root, browser)
        if firefox:
            ready = 'Your Firefox connection is ready. ' if configured else ''
            self.firefox_steps.setText(ready + self.firefox_instructions)
        if configured:
            message = ''
        else:
            message = f'Run the installer again and select the {name} connection.'
            if not browser_installed(browser):
                message = (f'{BROWSERS[browser][0]} was not found on this PC. ' +
                           (message if firefox else 'Install it, or choose another browser.'))
        self.connection.setText(message)
        self.connection.setVisible(bool(message))


def main():
    # The browser player's taskbar button, not the bare core's (luxacris.app_identity).
    from .app_identity import PLAYER_APP_ID, set_process_app_id
    set_process_app_id(PLAYER_APP_ID)
    app = QApplication(sys.argv[:1])
    app.setStyle('Fusion')
    from .brand import app_icon
    app.setWindowIcon(app_icon())
    window = ExtensionSetup()
    window.show()
    return app.exec()
