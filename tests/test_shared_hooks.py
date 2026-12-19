# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Hooks a second player app overrides; their base versions keep the YouTube
player's behavior unchanged."""
import pytest
from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (QApplication, QCheckBox, QLabel, QLineEdit, QMenu, QPushButton,
                               QStackedWidget)

from luxacris import app as app_module
from luxacris import preset_menu
from luxacris.app import PlayerWindow
from luxacris.backend import MpvBackend
from luxacris.config import DEFAULT_DEBANDER
from luxacris.local_keys import parse
from luxacris.player_source import OpenSignin
from luxacris.display_menu import DISPLAY_PAGES, DISPLAY_PARENTS
from luxacris.player_ui import KEY_TABLE, PARENT_PAGES, PIPELINE_PAGES, YOUTUBE_ACTIONS, SeekBar, SettingsMenu, icon_button
from isolation import require_isolated


def qapp():
    return QApplication.instance() or QApplication([])


def make_window(tmp_path, monkeypatch, cls=PlayerWindow):
    require_isolated('test_shared_hooks.make_window')
    qapp()
    monkeypatch.setattr(MpvBackend, 'start', lambda *a, **k: None)
    window = cls(settings=QSettings(str(tmp_path / 'hooks.ini'), QSettings.Format.IniFormat))
    calls = []
    monkeypatch.setattr(window.backend, 'command', lambda *args: calls.append(args))
    return window, calls


def press(window, key, modifiers=Qt.KeyboardModifier.NoModifier, focus=None):
    """Run the app-wide key filter as if `window` were active with `focus` focused."""
    class FakeApplication:
        activePopupWidget = staticmethod(lambda: None)
        activeWindow = staticmethod(lambda: window)
        focusWidget = staticmethod(lambda: focus)
    original = app_module.QApplication
    app_module.QApplication = FakeApplication
    try:
        return window.eventFilter(window, QKeyEvent(QEvent.Type.KeyPress, key, modifiers))
    finally:
        app_module.QApplication = original


def test_class_attributes_keep_the_youtube_player(tmp_path, monkeypatch):
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        assert PlayerWindow.SETTINGS_SCOPE == ("LuxAcris", "BrowserPlayer")
        assert window.windowTitle() == PlayerWindow.WINDOW_TITLE == "Lux Acris for the browser"
        assert window.debander.currentText() == DEFAULT_DEBANDER
        assert PlayerWindow.settings_menu_class is None and type(window.settings_menu) is SettingsMenu
        assert PlayerWindow.SUBTITLE_FILTER == "Subtitles (*.srt *.ass *.ssa *.vtt);;All files (*)"
        assert window.quality_caption.text() == "Quality"
    finally:
        window.close()


def test_base_key_action_map_and_modifiers(tmp_path, monkeypatch):
    window, calls = make_window(tmp_path, monkeypatch)
    try:
        window.loaded = True
        K = Qt.Key
        M = Qt.KeyboardModifier
        none = M.NoModifier
        # The Local Player's default keys (player_ui.KEY_TABLE) for what this window has; the
        # QShortcuts F11, Esc, Ctrl+O and Ctrl+L stay QShortcuts.
        bound = {}
        for action in YOUTUBE_ACTIONS:
            for text in KEY_TABLE[action][2]:
                if text not in PlayerWindow.SHORTCUT_KEYS:
                    key, modifiers = parse(text)
                    bound[(key, modifiers)] = action
                    assert callable(window.key_action(key, M(modifiers))), text
        assert len(bound) == 58 and bound[parse('A')] == 'next_audio' and bound[parse('Shift+T')] == 'on_top'
        assert bound[parse('Shift+Up')] == 'subtitles_higher' and bound[parse('Shift+S')] == 'second_subtitles'
        # the local player's speed steps, screenshots, picture size and window sizes
        assert [bound[parse(text)] for text in ('[', ']', 'Backspace', 'Ctrl+S', 'Ctrl+Shift+S', 'Alt+S', 'W', 'Alt+0',
                                                'Alt+1', 'Alt+2')] == [
            'speed_down', 'speed_up', 'speed_reset', 'screenshot', 'screenshot_plain', 'screenshot_pair',
            'picture_size', 'size_50', 'size_100', 'size_200']
        # a page's playlist in the window (player_next): Up next, Next and Previous
        assert (bound[parse('N')], bound[parse('Shift+N')], bound[parse('Shift+P')]) == (
            'up_next_now', 'next_file', 'previous_file')
        # the audio delay: the output's (youtube_audio.SoundFeature)
        assert (bound[parse('Ctrl+=')], bound[parse('Ctrl++')], bound[parse('Ctrl+-')]) == (
            'audio_later', 'audio_later', 'audio_earlier')
        for text in ('F11', 'Esc', 'Ctrl+O', 'Ctrl+L', 'Ctrl+W'):
            key, modifiers = parse(text)
            assert window.key_action(key, M(modifiers)) is None, text
        for modifier in (M.ShiftModifier, M.AltModifier):
            for key in (K.Key_B, K.Key_K, K.Key_Left, K.Key_Right):
                assert window.key_action(key, modifier) is None
        # Keypad arrows (NumLock off) are the arrows, as in the Local Player.
        assert window.key_action(K.Key_Left, M.KeypadModifier) is not None
        assert window.key_text('compare') == 'B' and window.key_text('fullscreen') == 'F'
        assert window.key_text('next_audio') == 'A' and window.key_text('open_file') == ''
        assert window.key_text('escape') == 'Esc'          # its QShortcut's, which Up next's card names
        assert window.key_action(K.Key_Space, none).__func__ is PlayerWindow.toggle_pause
        assert window.key_action(K.Key_K, none).__func__ is PlayerWindow.toggle_pause
        assert window.key_action(K.Key_F, none).__func__ is PlayerWindow.toggle_fullscreen
        assert window.key_action(K.Key_C, none).__func__ is PlayerWindow.toggle_captions
        assert window.key_action(K.Key_T, none).__func__ is PlayerWindow.toggle_theater
        assert window.key_action(K.Key_I, none).__func__ is PlayerWindow.toggle_info
        assert window.key_action(K.Key_M, none).__func__ is PlayerWindow.toggle_mute
        assert window.key_action(K.Key_B, none).__func__ is PlayerWindow.toggle_compare
        assert window.key_action(K.Key_S, none).__func__ is PlayerWindow.cycle_subtitles
        window.position, window.duration = 100.0, 600.0
        window.key_action(K.Key_Left, none)()
        window.key_action(K.Key_Right, none)()
        window.key_action(K.Key_J, none)()
        window.key_action(K.Key_L, none)()
        window.key_action(K.Key_Left, M.ControlModifier)()
        window.key_action(K.Key_Right, M.ControlModifier)()
        window.key_action(K.Key_5, none)()
        # every seek lands on the time asked (no request is made here: none runs, and each is from where the
        # picture is)
        assert calls == [('seek', 95.0, 'absolute+exact'), ('seek', 105.0, 'absolute+exact'),
                         ('seek', 90.0, 'absolute+exact'), ('seek', 110.0, 'absolute+exact'),
                         ('seek', 40.0, 'absolute+exact'), ('seek', 160.0, 'absolute+exact'),
                         ('seek', 300.0, 'absolute+exact')]

        calls.clear()
        assert press(window, K.Key_Space) is True
        assert calls == [('cycle', 'pause')]
        calls.clear()
        assert press(window, K.Key_Right, Qt.KeyboardModifier.ShiftModifier) is False
        assert press(window, K.Key_Space, focus=window.url) is False
        assert press(window, K.Key_Space, focus=window.artifacts) is False   # a button outside the bar
        assert press(window, K.Key_Right, focus=window.seek) is False
        assert calls == []
        # The control bar's buttons never take Space from play/pause (test_player_input).
        assert press(window, K.Key_Space, focus=window.gear) is True
        assert calls == [('cycle', 'pause')] and not window.settings_menu.isVisible()
    finally:
        window.close()


def test_a_deno_downloaded_since_mpv_started_is_named_for_the_next_video(tmp_path, monkeypatch):
    """Browser setup's Download Deno after mpv started: the next video's yt-dlp, the one the player downloaded,
    gets it (js-runtimes); another yt-dlp does not (mpv's next start uses it); the Deno mpv started with is on
    its PATH and is not named. Each video keeps the Deno found as it opened: a failure says play the video again
    only for a Deno that came while it opened."""
    from luxacris import ytdlp
    found = ytdlp.Copy('deno', r'C:\u\Updates\deno\2.9.7\deno.exe', 'downloaded', '2.9.7')
    copy = {'now': ytdlp.Copy('auto', r'C:\u\Updates\2026.10.26\yt-dlp.exe', 'downloaded', '2026.10.26')}
    monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: found)
    monkeypatch.setattr(ytdlp, 'resolve', lambda source, own='', downloaded=True: copy['now'])
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        window.backend.deno_path, window.backend.opened_deno = '', None
        value = f'deno:{found.path}'
        assert f'js-runtimes=%{len(value)}%{value}' in window.load_options(0, False)['ytdl-raw-options']
        assert window.backend.opened_deno == found.path
        window.backend.last_log += ('\n[ytdl_hook] WARNING: [youtube] No supported JavaScript runtime could be found.'
                                    '\n[ytdl_hook] ERROR: [youtube] abc: Requested format is not available')
        assert 'download Deno in Browser setup' in window.backend.failure_message('loading failed')
        window.backend.opened_deno = ''                     # opened before it came
        assert window.backend.failure_message('loading failed').endswith('Deno is there now; play the video again.')
        window.backend.deno_path = found.path
        assert 'js-runtimes' not in window.load_options(0, False)['ytdl-raw-options']
        window.backend.deno_path = ''
        copy['now'] = ytdlp.Copy('auto', 'C:/tools/yt-dlp.exe', 'path')
        assert 'js-runtimes' not in window.load_options(0, False)['ytdl-raw-options']
    finally:
        window.close()


def test_load_options_and_track_label(tmp_path, monkeypatch):
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        options = window.load_options(12.5, True)
        assert set(options) == {"ytdl-format", "ytdl-raw-options", "aid", "sid", "secondary-sid", "start", "pause",
                                "loop-file"}
        assert (options["sid"], options["secondary-sid"]) == ("no", "no")   # the window starts them (_tracks)
        assert options["start"] == "12.5" and options["pause"] == "yes" and options["aid"] == "auto"
        assert options["loop-file"] == "no"         # a video alone plays once (Repeat is a page's playlist's)
        assert window.load_options(0, False)["pause"] == "no"
        assert window.track_label({'id': 3, 'lang': 'en', 'title': 'SDH'}) == 'en · SDH'
        assert window.track_label({'id': 4}) == 'Subtitle 4'
        window._tracks([{'type': 'sub', 'id': 2, 'lang': 'de'}, {'type': 'sub', 'id': 5}])
        assert [window.subtitles.itemText(i) for i in range(window.subtitles.count())] == ['Off', 'de', 'Subtitle 5']
    finally:
        window.close()


def test_menu_readings_hold_their_width(tmp_path, monkeypatch):
    """A row's value, a section, a note and a slider's value take tabular figures (design-code, Numbers)."""
    from PySide6.QtGui import QFont
    from luxacris.player_ui import ValueLabel
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        menu = window.settings_menu
        menu.open_page('sub_delay')
        step = {'label': '1', 'title': '1 s', 'checked': True, 'enabled': True, 'tip': '', 'change': {}}
        readings = [menu.row('Delay', '+10 ms').findChild(ValueLabel), menu.section('Now +10 ms'),
                    menu.note('+10 ms in total.'),
                    menu.step_slider({'title': 'Wait', 'value': '1 s', 'steps': [step]}, print).shown]
        for label in readings:
            label.ensurePolished()
            assert label.font().featureValue(QFont.Tag('tnum')) == 1, label.text()
    finally:
        window.close()


def test_settings_menu_rows_pages_and_context_menu(tmp_path, monkeypatch):
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        menu = window.settings_menu
        rows = menu.main_rows()
        assert [(name, glyph, page) for name, _, glyph, page in rows] == [
            ('Audio', 'music-note-outline', 'audio'),
            ('Subtitles/CC', 'closed-caption-outline', 'subtitles'), ('Playback speed', 'play-speed', 'speed'),
            ('Quality', 'tune', 'quality'), ('Video', 'video-outline', 'video'), ('HDR output', 'hdr', 'display'), ('Post-processing', 'auto-fix', 'post')]
        assert SettingsMenu.PARENTS == {**PARENT_PAGES, **DISPLAY_PARENTS, **preset_menu.PARENTS}
        assert set(SettingsMenu.TITLES) == {'subtitles', 'subtitle_more', 'sub_second', 'sub_style', 'sub_text',
                                            'sub_delay', 'sub_mode', 'speed',
                                            'quality', 'post',
                                            'denoise', 'deband', 'artifacts', 'levels', 'motion', 'sharpen',
                                            'dither', 'deinterlace', 'gpufit', 'shaders', *DISPLAY_PAGES,
                                            *PIPELINE_PAGES,     # the browser's; the gear menus open its window
                                            *preset_menu.PAGES,  # the presets
                                            'audio', 'audio_track', 'night', 'device', 'delay'}
        menu.open_page('speed')
        assert menu.isVisible() and menu.page == 'speed'
        names = [b.accessibleName() for b in menu.body.findChildren(QPushButton)]
        # the local player's inline control (local_speed): its back row, then minus and plus around the slider
        assert names == ['Playback speed', 'Slower', 'Faster'] and menu.speed_control.model is window.speed
        menu.options('subtitles')
        names = [b.accessibleName() for b in menu.body.findChildren(QPushButton)]
        assert names[-5:] == ['Size and position 100 %', 'Text style White · outline', 'Subtitle delay 0 ms',
                              'Subtitle mode Auto', 'Load subtitles…']     # Brightness in HDR: a slider
        menu.hide()

        context = QMenu(window)
        window.context_actions(context)
        assert [a.text() for a in context.actions()] == [
            'Open URL…\tCtrl+L', 'Open file…\tCtrl+O', '', 'Settings', 'Window size', 'Always on top\tShift+T',
            'Playback info\tI', 'Advanced…',
            'Playback log', 'Browser setup…', '', 'Screenshot\tCtrl+S', 'Screenshot without subtitles\tCtrl+Shift+S',
            'Screenshots original and processed\tAlt+S', 'Open screenshot folder', '', 'User guide', 'About…']
        context.deleteLater()
    finally:
        window.close()


def test_seek_bar_marks():
    qapp()
    bar = SeekBar(Qt.Orientation.Horizontal)
    bar.resize(400, 16)
    assert bar.marks == []
    plain = bar.grab().toImage()
    bar.marks = [0.0, 0.25, 0.5, 1.0, 1.5]
    marked = bar.grab().toImage()
    assert marked != plain
    x = round(6 + 0.25 * (400 - 12))
    assert marked.pixelColor(x, 8).lightness() <= plain.pixelColor(x, 8).lightness()
    bar.deleteLater()


def test_start_backend_calls_start_positionally(tmp_path, monkeypatch):
    qapp()
    calls = []
    monkeypatch.setattr(MpvBackend, 'start', lambda self, *args, **kwargs: calls.append((args, kwargs)))
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'hooks.ini'), QSettings.Format.IniFormat))
    monkeypatch.setattr(window.display, 'arguments', lambda: ['--display-arg'])   # not this machine's display
    try:
        window._start_backend()
        # the YouTube window's features' arguments and the properties they read (local_refresh, local_hdr,
        # page_playlist, local_volume, youtube_audio)
        from luxacris import local_ytdlp, page_playlist
        arguments = ['--osd-font-size=28', '--display-arg', '--video-sync=display-resample', '--volume-max=100',
                     '--audio-device=auto', f'--script={local_ytdlp.SCRIPT}']
        observed = ('video-sync', 'video-params', 'playlist', page_playlist.PAGE_TITLE, 'volume-max',
                    'audio-device-list', 'aid')
        assert calls == [((int(window.video.winId()), arguments, True, observed), {})]
    finally:
        window.close()


class Menu(SettingsMenu):
    TITLES = {**SettingsMenu.TITLES, 'extra': 'Extra'}
    PARENTS = {**SettingsMenu.PARENTS, 'extra': 'speed'}

    def main_rows(self):
        return [('Extra', 'value', 'tune', 'extra')]

    def fill(self, page):
        if page == 'extra':
            self.row('Extra row')
        else:
            super().fill(page)


class Custom(PlayerWindow):
    SETTINGS_SCOPE = ("LuxAcris", "HookTest")
    WINDOW_TITLE = "Hook test"
    settings_menu_class = Menu

    def _start_backend(self):
        self.backend.start(int(self.video.winId()), web=False, extra=['--x=y'])

    def central_content(self):
        self.stack = QStackedWidget()
        self.stack.addWidget(QLabel('home'))
        self.stack.addWidget(self.video)
        return self.stack

    def leading_controls(self):
        self.next_button = icon_button('skip-next', 'Next', lambda: None)
        return [self.next_button]

    def trailing_controls(self):
        self.audio_button = icon_button('music', 'Audio', lambda: None)
        return [self.audio_button]

    def _build_extra(self, controls):
        self.extra = QCheckBox('Extra')
        controls.addWidget(self.extra)
        self.quality.hide()
        self.quality_caption.hide()

    def key_action(self, key, modifiers):
        if key == Qt.Key.Key_N and modifiers == Qt.KeyboardModifier.ShiftModifier:
            return lambda: self.backend.command('next')
        return super().key_action(key, modifiers)

    def context_actions(self, menu):
        menu.addAction('Only this')


def test_subclass_hooks_are_wired(tmp_path, monkeypatch):
    window, calls = make_window(tmp_path, monkeypatch, Custom)
    try:
        assert window.windowTitle() == "Hook test"
        assert type(window.settings_menu) is Menu
        assert window.stack.parent() is window.centralWidget()
        assert window.video.parent() is window.stack

        # indexOf, not itemAt: itemAt wraps the layout item, and that wrapper
        # outlives the item (see test_no_layout_item_wrappers_outlive_their_items).
        controls = window.controls
        assert controls.centre.indexOf(window.next_button) == controls.centre.indexOf(window.play) + 1
        assert controls.right.indexOf(window.audio_button) == controls.right.indexOf(window.cc) - 1
        assert window.next_button.window() is window.controls

        panel = window.stats.parentWidget()
        assert window.extra.parentWidget() is panel
        panel_layout = panel.layout()
        index = lambda w: panel_layout.indexOf(w)
        assert index(window.grain) < index(window.extra) < index(window.stats)
        assert window.quality.isHidden() and window.quality_caption.isHidden()

        window.settings_menu.main()
        assert [b.accessibleName() for b in window.settings_menu.body.findChildren(QPushButton)] == ['Extra value', 'Advanced…']   # (the YouTube menu's own last row)
        window.settings_menu.open_page('extra')
        assert window.settings_menu.page == 'extra'
        assert [b.accessibleName() for b in window.settings_menu.body.findChildren(QPushButton)] == ['Extra', 'Extra row']
        from PySide6.QtTest import QTest
        QTest.keyClick(window.settings_menu, Qt.Key.Key_Escape)
        assert window.settings_menu.page == 'speed'
        window.settings_menu.hide()

        assert press(window, Qt.Key.Key_N, Qt.KeyboardModifier.ShiftModifier) is True
        assert calls == [('next',)]
        assert press(window, Qt.Key.Key_N, Qt.KeyboardModifier.ShiftModifier, focus=window.url) is False
        assert calls == [('next',)]

        context = QMenu(window)
        window.context_actions(context)
        assert [a.text() for a in context.actions()] == ['Only this']
        context.deleteLater()

        started = []
        monkeypatch.setattr(MpvBackend, 'start', lambda self, *a, **k: started.append((a, k)))
        window._start_backend()
        assert started == [((int(window.video.winId()),), {'web': False, 'extra': ['--x=y']})]
    finally:
        window.close()


def test_sub_and_audio_remove_refresh_the_track_list(monkeypatch):
    qapp()
    backend = MpvBackend()
    calls = []
    monkeypatch.setattr(backend, 'command', lambda *args: calls.append(args))
    for request, args in enumerate((('sub-remove', 2), ('audio-remove', 3), ('audio-add', 'a.ac3'),
                                    ('set_property', 'sid', 1)), start=1):
        backend.pending[request] = args
        backend.lines.append(f'{{"request_id": {request}, "error": "success"}}'.encode())
    backend._dispatch()
    assert calls == [('get_property', 'track-list')] * 3
    backend.deleteLater()


def laid_out(menu, *labels):
    """How the sheet and its labels were laid out and in which font: what a failed elision check says, the
    check having failed now and then under load on eight workers and never alone."""
    app = QApplication.instance()
    return {'sheet': (menu.width(), menu.px(1), menu.isVisible()), 'style': (app.style().name(), len(app.styleSheet())),
            'labels': [(label.width(), label.parentWidget().width(), label.font().family(), label.font().pointSizeF(),
                        label.font().pixelSize(), label.fontMetrics().horizontalAdvance(label.full_text),
                        label.text()) for label in labels]}


def test_settings_rows_elide_and_keep_their_height(tmp_path, monkeypatch):
    from luxacris.player_ui import ElideLabel
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        menu = window.settings_menu
        assert menu.width() == SettingsMenu.WIDTH == 430
        menu.open_page('post')
        long_title = ('A very long row title that cannot possibly fit into the settings menu, '
                      'not even on the two lines a row has room for')
        button = menu.row(long_title, 'Short')
        menu.fit()
        QApplication.processEvents()
        title, value = button.findChildren(ElideLabel)
        assert title.elided(), laid_out(menu, title)     # how it was laid out, when it is not cut
        assert title.elided() and title.text().endswith('…') and title.full_text == long_title
        assert value.text() == 'Short' and not value.elided()
        assert button.accessibleName() == f'{long_title} Short'
        # Toggle rows reserve the switch and keep the menu's own background.
        toggle = next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName().startswith('Artifact'))
        assert toggle.parentWidget().height() == 44 and 'transparent' in toggle.parentWidget().styleSheet()
        assert {b.height() for b in menu.body.findChildren(QPushButton) if b.accessibleName()} == {44}
        # The sheet spans its docked place, whatever the page; a page shorter than it
        # (wrapped section lines included) never scrolls.
        menu.open_page('deband')
        QApplication.processEvents()
        assert menu.geometry() == menu.sheet_rect()
        assert menu.body.layout().heightForWidth(menu.width() - 16) + 16 <= menu.height()
        assert menu.scroll.verticalScrollBar().maximum() == 0
        menu.hide()
    finally:
        window.close()


def test_disabled_volume_slider_looks_disabled(tmp_path, monkeypatch):
    from luxacris.player_ui import STYLE
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        window.volume.setStyleSheet(STYLE)  # the app sets STYLE application-wide
        window.volume.resize(64, 20)
        enabled = window.volume.grab().toImage()
        window.volume.setEnabled(False)
        disabled = window.volume.grab().toImage()
        assert enabled != disabled
    finally:
        window.close()


def test_every_mpv_skips_its_own_media_session(monkeypatch):
    """mpv registers a Windows media session by default; ours would be a dead
    "mpv" entry in the media flyout (input bindings are off), for the players
    and their helper mpvs alike."""
    from luxacris import backend as backend_module
    qapp()
    monkeypatch.setattr(backend_module, 'executable', lambda name: 'mpv.exe')
    monkeypatch.setattr(backend_module, 'renderer_arguments', lambda *a, **k: ['--vo=gpu-next'])
    for web in (True, False):
        backend = MpvBackend()
        started = []
        monkeypatch.setattr(backend.process, 'start', lambda program, args: started.append(args))
        monkeypatch.setattr(backend.retry, 'start', lambda *a: None)
        backend.start(1, web=web)
        assert '--media-controls=no' in started[0]

# ---------------------------------------------------------------- the standalone's keys and OSD texts
def test_the_youtube_window_has_always_on_top_of_its_own(tmp_path, monkeypatch, keep_window_calls_contained):
    """Shift+T and the right-click menu's Always on top, as in the Local Player: the window above the others
    (win_window, the conftest's recorder), ticked in the menu after Settings, remembered in this window's own
    store for its next start; Windows' refusal is said and leaves it off."""
    calls = keep_window_calls_contained
    window, _ = make_window(tmp_path, monkeypatch)
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    menu = QMenu()
    try:
        hwnd = int(window.winId())
        assert not window.on_top and calls.named('topmost') == []
        assert press(window, Qt.Key.Key_T, Qt.KeyboardModifier.ShiftModifier) is True
        assert window.on_top and calls.named('topmost') == [('topmost', hwnd, True)] and shown == ['Always on top']
        assert window.settings.value('window/on_top', False, bool) is True
        window.context_actions(menu)        # its place in the menu: test_settings_menu_rows_pages_and_context_menu
        entry = next(a for a in menu.actions() if a.text().startswith('Always on top'))
        assert entry.text() == 'Always on top\tShift+T' and entry.isCheckable() and entry.isChecked()
        entry.trigger()
        assert not window.on_top and calls.named('topmost')[-1] == ('topmost', hwnd, False)
        assert shown[-1] == 'Always on top: off' and window.settings.value('window/on_top', True, bool) is False
        with monkeypatch.context() as refusing:
            refusing.setattr(calls, 'set_topmost', lambda hwnd, on: False)       # Windows refuses
            window.set_on_top(True)
        assert not window.on_top and shown[-1] == 'Always on top is not available: Windows refused it'
        assert window.settings.value('window/on_top', True, bool) is False
    finally:
        menu.deleteLater()
        window.close()
    calls.calls.clear()
    again = tmp_path / 'again'
    again.mkdir()
    seed = QSettings(str(again / 'hooks.ini'), QSettings.Format.IniFormat)
    seed.setValue('window/on_top', True)
    seed.sync()
    window, _ = make_window(again, monkeypatch)
    try:
        assert window.on_top and calls.named('topmost') == [('topmost', int(window.winId()), True)]
    finally:
        window.close()


def test_the_youtube_window_has_the_standalone_keys_and_osd_texts(tmp_path, monkeypatch):
    """Every action the YouTube window has runs on the Local Player's default key and says on the
    OSD what the Local Player says (local_app: Start, Volume N %, Mute / Sound on, Original /
    Processed, Subtitles off / Subtitles: …, Chapter i/N · title, Frame N · time)."""
    from luxacris.local_keys import parse
    from luxacris.player_ui import KEY_TABLE, YOUTUBE_ACTIONS
    window, calls = make_window(tmp_path, monkeypatch)
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
    replies = {'estimated-frame-number': 1250, 'time-pos': 52.125}
    monkeypatch.setattr(window, 'query', lambda prop, callback: callback(replies[prop]))

    def press(text):
        key, modifiers = parse(text)
        window.key_action(key, Qt.KeyboardModifier(modifiers))()
    try:
        window.loaded = True
        press('Home')
        assert calls[-1] == ('seek', 0, 'absolute+exact') and shown[-1] == 'Start'
        window.volume.setValue(50)
        press('Up')
        assert window.volume.value() == 55 and shown[-1] == 'Volume 55 %'
        press('Down')
        assert shown[-1] == 'Volume 50 %'
        press('M')
        assert window.mute.isChecked() and shown[-1] == 'Mute'
        press('M')
        assert shown[-1] == 'Sound on'
        press('B')
        assert window.compare.isChecked() and shown[-1] == 'Original'
        press('B')
        assert shown[-1] == 'Processed'
        press('Z')
        assert shown[-1] == 'Subtitle delay -100 ms'
        press('C')
        assert shown[-1] == 'No subtitles', 'as the Local Player says'
        # Subtitles: C turns them off and back on with the last track; S steps through them,
        # named as the gear menu names them (subtitles.subtitle_menu), $ kept literal.
        window.account_language = 'en'
        window._tracks([{'id': 1, 'type': 'video', 'selected': True},
                        {'id': 1, 'type': 'sub', 'lang': 'en', 'title': 'English'},
                        {'id': 2, 'type': 'sub', 'lang': 'de', 'title': 'German $1'}])
        press('C')
        assert window.subtitles.currentData() == 1 and shown[-1] == 'Subtitles: English'
        press('S')
        assert window.subtitles.currentData() == 2 and shown[-1] == 'Subtitles: German $$1'
        window._event({'event': 'property-change', 'name': 'sid', 'data': 2})     # mpv reports the track it shows
        press('C')
        assert window.subtitles.currentData() == 'no' and shown[-1] == 'Subtitles off'
        press('C')
        assert window.subtitles.currentData() == 2, 'back on with the last track'
        press('S')
        assert shown[-1] == 'Subtitles off'
        # Chapters (YouTube's): PgDn the next; PgUp this chapter's start once 5 s in, else the previous.
        press('PgUp')
        assert shown[-1] == 'No chapters'
        window.chapters = [{'start': 0.0, 'end': 60.0, 'title': 'Intro'}, {'start': 60.0, 'end': 200.0, 'title': 'Main'},
                           {'start': 200.0, 'end': 300.0, 'title': 'Make $$$ fast'}]
        window.position = 70.0
        press('PgDown')
        assert calls[-1] == ('seek', 200.0, 'absolute+exact') and shown[-1] == 'Chapter 3/3 · Make $$$$$$ fast'
        press('PgUp')
        assert calls[-1] == ('seek', 60.0, 'absolute+exact') and shown[-1] == 'Chapter 2/3 · Main'
        window.position = 62.0
        press('PgUp')
        assert calls[-1] == ('seek', 0.0, 'absolute+exact') and shown[-1] == 'Chapter 1/3 · Intro'
        window.position = 250.0
        before = list(calls)
        press('PgDown')
        assert calls == before, 'past the last chapter a stream keeps playing'
        # Frames: the frame number and the precise time, once mpv shows the step's frame (mpv answers each request
        # from here)
        ids = iter(range(10 ** 6, 2 * 10 ** 6))
        monkeypatch.setattr(window.backend, 'command', lambda *args: calls.append(args) or next(ids))
        press('.')
        assert calls[-1] == ('frame-step',)
        window._event({'request_id': window._moves[0].request, 'error': 'success'})
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})      # paused after its frame
        assert shown[-1] == 'Frame 1250 · 0:00:52.125'
        press(',')
        assert calls[-1] == ('frame-back-step',) and shown[-1] == 'Stepping back…'
        window._event({'request_id': window._moves[0].request, 'error': 'success'})
        window._event({'event': 'seek'})
        window._event({'event': 'playback-restart'})
        assert shown[-1] == 'Frame 1250 · 0:00:52.125' and not window.seek_pending()
        # Nothing acts while no video plays.
        window.loaded = False
        calls.clear()
        for action in YOUTUBE_ACTIONS:
            if action in ('pause', 'start_over', 'back_5', 'previous_chapter', 'next_frame', 'seek_percent'):
                press(KEY_TABLE[action][2][0])
        assert calls == []
    finally:
        window.close()


def test_the_base_query_hands_replies_to_their_callbacks(tmp_path, monkeypatch):
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(window.backend, 'command', lambda *args: 7)
        got = []
        assert window.query('time-pos', got.append) == 7
        window._event({'request_id': 7, 'error': 'success', 'data': 3.5})
        window._event({'request_id': 7, 'error': 'success', 'data': 9.0})   # answered once
        assert got == [3.5] and window._requests == {}
        window.query('time-pos', got.append)
        window._event({'request_id': 7, 'error': 'property unavailable'})
        assert got == [3.5, None]
    finally:
        window.close()


def test_a_new_mpv_answers_the_queries_the_old_one_left(tmp_path, monkeypatch):
    """A renderer restart: a query the dead mpv never answered gets its failure reply (None) in both
    players, so nothing waits on it for ever."""
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(window.backend, 'command', lambda *args: 11)
        monkeypatch.setattr(window.backend, 'set', lambda *args: None)
        got = []
        window.query('vo-passes', got.append)
        window._ready()
        assert got == [None] and window._requests == {}
    finally:
        window.close()


def test_a_sign_in_file_written_back_after_sign_in_is_off_is_removed_again(tmp_path, monkeypatch):
    """Sign-in turned off while yt-dlp runs: its file is removed, and removed again once the next
    video has loaded (yt-dlp writes it back when it ends); a file that cannot be written is said."""
    from luxacris import signin
    from test_signin import ACCOUNT
    window, calls = make_window(tmp_path, monkeypatch)
    monkeypatch.setattr(signin, 'write', lambda cookies, directory=tmp_path / 'signin', write=signin.write:
                        write(cookies, directory))
    try:
        window.set_signin(signin.validate(ACCOUNT))
        path = window.signin_file
        assert path is not None and path.exists()
        window.set_signin(None)
        assert window.signin_file is None and not path.exists()
        path.write_text('written back by yt-dlp')
        window._event({'event': 'file-loaded'})
        assert not path.exists() and window.signin_leftovers == []

        def full(cookies, directory=None):
            raise OSError(28, 'There is not enough space on the disk')
        monkeypatch.setattr(signin, 'write', full)
        window.set_signin(signin.validate(ACCOUNT))
        assert window.signin_file is None
        assert window.message_banner.label.text().endswith(
            'Your sign-in is not used: its file could not be written (There is not enough space on the disk)')

        def wordless(cookies, directory=None):
            raise OSError()
        monkeypatch.setattr(signin, 'write', wordless)
        window.set_signin(signin.validate(ACCOUNT))
        assert window.message_banner.label.text().endswith('its file could not be written (an unexpected error)')
    finally:
        window.close()


def test_a_failing_step_of_closing_still_quits_mpv_and_removes_the_sign_in_file(tmp_path, monkeypatch):
    """A step of the teardown that raises (here saving the window's playback settings) does not skip mpv's quit, the
    removal of the sign-in file or the bridge's close."""
    from PySide6.QtGui import QCloseEvent
    window, calls = make_window(tmp_path, monkeypatch)
    cookie = tmp_path / 'youtube-signin-1-1.txt'
    cookie.write_text('x')
    window.signin_file = cookie
    closed = []

    def broken(key, value):
        raise RuntimeError('the playback settings could not be saved')
    try:
        with monkeypatch.context() as patch:
            patch.setattr(window.backend, 'close', lambda *a, **k: closed.append('mpv'))
            patch.setattr(window.settings, 'setValue', broken)
            with pytest.raises(RuntimeError, match='could not be saved'):
                window.closeEvent(QCloseEvent())
            assert closed == ['mpv'] and not cookie.exists() and window.signin_file is None
    finally:
        window.close()


@pytest.mark.parametrize("address,loaded,extracted,reloads", [
    ("https://example.test/stream.m3u8", True, False, False),
    ("https://example.test/watch", True, None, True),  # extraction reply still in flight
    ("film.mkv", True, True, False),
    ("https://example.test/watch", False, True, False),
])
def test_signin_off_reloads_only_an_affected_source(tmp_path, monkeypatch, address, loaded, extracted, reloads):
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        window.source, window.loaded = address, loaded
        window.backend.ytdl_extracted = extracted
        path = window.signin_file = tmp_path / "signin.txt"
        path.write_text("made-up")
        window.backend.opened_signin = OpenSignin('page', path)      # the load ran with it
        opened = []
        monkeypatch.setattr(window, "open_source", lambda **kwargs: opened.append(window.url.text()))
        window.set_signin(None, reload=True)
        assert window.signin_file is None and not path.exists()
        assert opened == ([address] if reloads else [])
    finally:
        window.close()


def test_a_reopen_of_the_playing_video_says_why(tmp_path, monkeypatch):
    """The player reopens the playing stream for another quality, a sign-in change or a renderer
    restart: the status names that reason, not always a resolution change."""
    window, calls = make_window(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window.source, window.loaded = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ', True
        window.backend.ytdl_extracted = True
        window.signin_file = tmp_path / "signin.txt"
        window.signin_file.write_text("made-up")
        window.backend.opened_signin = OpenSignin('page', window.signin_file)      # the load ran with it
        window.set_signin(None, reload=True)
        assert window.status.text() == 'Reloading without your sign-in…'
        assert any(c[0] == 'loadfile' for c in calls)
        window._quality_changed()
        assert window.status.text() == 'Changing resolution…'
        window.open_source(resume=True)
        assert window.status.text() == 'Reopening the video…'
    finally:
        window.close()


def test_one_key_table_for_both_players():
    """player_ui.KEY_TABLE owns every action's label, group and default keys:
    the local player's actions are its rows (Screenshots', Picture size's, Second subtitles' and Size and position's
    bound by its view feature, which owns those keys there), and the YouTube window's are a subset of them."""
    from luxacris import local_keys, subtitle_size
    from luxacris.local_view import ViewFeature
    from luxacris.player_ui import KEY_TABLE, YOUTUBE_ACTIONS

    class Window:
        def __getattr__(self, name):
            return lambda *a, **k: None
    actions = local_keys.window_actions(Window())
    view = [a for a in ViewFeature.actions(Window()) if a.id in KEY_TABLE]
    assert [a.id for a in view] == ['screenshot', 'screenshot_plain', 'screenshot_pair', 'picture_size',
                                    'second_subtitles', *(f'subtitles_{step}' for step in subtitle_size.STEPS)]
    assert [a.id for a in actions] == [key for key in KEY_TABLE if key not in {a.id for a in view}]
    assert all((a.label, a.group, tuple(a.keys)) == KEY_TABLE[a.id] for a in actions + view)
    assert set(YOUTUBE_ACTIONS) <= set(KEY_TABLE)


def test_new_youtube_keys_leave_focused_fields_and_sliders_alone(tmp_path, monkeypatch):
    """The keys the YouTube window took from the Local Player (digits, S, J / L, Home, Up / Down)
    never reach the player while a text field or a list has the focus; a focused slider keeps
    its own keys (Home, the arrows) and lets the others act."""
    window, calls = make_window(tmp_path, monkeypatch)
    try:
        window.loaded = True
        window.position, window.duration = 100.0, 600.0
        K = Qt.Key
        keys = (K.Key_0, K.Key_5, K.Key_9, K.Key_S, K.Key_J, K.Key_L, K.Key_Home, K.Key_Up, K.Key_Down)
        volume = window.volume.value()
        for focus in (window.url, window.quality):
            for key in keys:
                assert press(window, key, focus=focus) is False, (focus, key)
        assert calls == [] and window.volume.value() == volume
        for key in (K.Key_Home, K.Key_Up, K.Key_Down):
            assert press(window, key, focus=window.seek) is False, key
        assert calls == [] and window.volume.value() == volume
        for key in (K.Key_5, K.Key_J, K.Key_L):
            assert press(window, key, focus=window.seek) is True, key
        assert calls == [('seek', 300.0, 'absolute+exact'), ('seek', 90.0, 'absolute+exact'),
                         ('seek', 110.0, 'absolute+exact')]
    finally:
        window.close()


def test_a_failed_query_goes_to_the_log_not_the_banner(tmp_path, monkeypatch):
    """. / , ask mpv for the frame number and time; a stream that cannot answer (a live one)
    leaves a log line, not the red banner. Other command errors still show."""
    window, _ = make_window(tmp_path, monkeypatch)
    logged = []
    monkeypatch.setattr(window, '_diagnostic', logged.append)
    try:
        status = window.status.text()
        window.backend.command_error.emit("mpv: property unavailable ('get_property', 'estimated-frame-number')")
        assert window.error_banner.isHidden() and window.status.text() == status
        assert logged == ["mpv: property unavailable ('get_property', 'estimated-frame-number')"]
        window.backend.command_error.emit("mpv: error running command (('loadfile', 'x'))")
        assert not window.error_banner.isHidden()
    finally:
        window.close()


def test_a_new_video_forgets_the_last_subtitle_track(tmp_path, monkeypatch):
    """C after another video turns on that video's preferred track, not the last video's id."""
    window, _ = make_window(tmp_path, monkeypatch)
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
    try:
        window.last_sid = 2
        window.url.setText('https://www.youtube.com/watch?v=aqz-KE-bpKQ')
        window.open_source(resume=True)
        assert window.last_sid == 2, 'a reload of the same video keeps it'
        window.open_source()
        assert window.last_sid is None
    finally:
        window.close()


def test_outside_text_on_the_osd_keeps_its_dollar_signs(tmp_path, monkeypatch):
    """show-text expands ${...}: titles and names are passed with $ doubled (osd_literal)."""
    from luxacris.player_ui import osd_literal
    assert osd_literal('Make $$$ fast') == 'Make $$$$$$ fast' and osd_literal('${pause}') == '$${pause}'
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        window.loaded = True
        window.title.setText('Make $$$ fast')
        assert window.info_lines()[0] == 'Make $$$$$$ fast'
    finally:
        window.close()


def test_subtitle_name_of_a_track_the_list_does_not_have(tmp_path, monkeypatch):
    """An id neither the gear menu nor the subtitle list knows is named by its id, never 'Off'."""
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        window.account_language = 'en'
        window._tracks([{'id': 1, 'type': 'sub', 'lang': 'en', 'title': 'English'}])
        assert window.subtitle_name(1) == 'English'
        assert window.subtitle_name(7) == 'Subtitle 7'
    finally:
        window.close()
