# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Player messages, errors and live numbers (local-player-design 11.25): messages
on the home page, the error banner's Show log, Remove and Close, the live Playback log with Copy,
Save… and Open log folder, and Playback info's Frames line, width and backdrop. Background
windows only (conftest): the Playback log's clipboard, folder, dialog and coming forward are
stubbed (conftest.keep_playback_log_contained)."""
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QFocusEvent, QFont, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

import conftest
from luxacris import design_tokens as T
from luxacris import local_queue, picture_status, playback_log, player_info, player_log
from luxacris.local_library import Library
from luxacris.player_ui import STYLE, ErrorBanner
from test_local_player import load, loadfile, make_window, media  # noqa: F401 (media: a fixture)
from test_shared_hooks import make_window as youtube_window


@pytest.fixture(scope='module')
def qt():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def click(button):
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


def fail(window, error='unrecognized file format'):
    window._event({'event': 'end-file', 'reason': 'error', 'file_error': error})


# ------------------------------------------------------------------ the error banner
def test_the_banner_shows_its_message_with_show_log_and_close(qt):
    shown = []
    refocused = []
    banner = ErrorBanner(lambda: shown.append('log'), lambda: refocused.append(1))
    conftest.background_window(banner)          # a window of its own here: off-screen, never activated
    banner.setStyleSheet(STYLE)
    banner.show_error('Could not open the video: x')
    assert banner.text() == 'Error: Could not open the video: x' and banner.message() == 'Could not open the video: x'
    assert [b.text() for b in (banner.log_button, banner.remove_button, banner.close_button)] == [
        'Show log', 'Remove', 'Close']
    assert banner.remove_button.isHidden(), 'Remove only where the player offers it'
    click(banner.log_button)
    assert shown == ['log'] and not banner.isHidden()
    for button in (banner.log_button, banner.remove_button, banner.close_button):
        assert button.focusPolicy() == Qt.FocusPolicy.TabFocus      # a click leaves the keyboard where it was
    removed = []
    banner.offer_remove(lambda: removed.append(1), 'Remove x from Continue watching')
    assert not banner.remove_button.isHidden() and banner.remove_button.toolTip() == 'Remove x from Continue watching'
    assert banner.remove_button.accessibleDescription() == 'Remove x from Continue watching'
    assert banner.close_button.accessibleDescription() == 'Close this message'
    banner.show_error('Another failure')
    assert banner.remove_button.isHidden(), "a new message withdraws the last one's Remove"
    banner.offer_remove(lambda: removed.append(1))
    click(banner.remove_button)
    assert removed == [1] and banner.isHidden()
    banner.show_error('Again')
    click(banner.close_button)
    assert banner.isHidden() and removed == [1] and refocused == [], 'a click never took the keyboard'
    # Close pressed from the keyboard (the button had the focus): the keyboard goes back
    banner.show_error('Again')
    banner.close_button.hasFocus = lambda: True
    banner.close_button.click()
    assert banner.isHidden() and refocused == [1]
    banner.show_error('Again')
    banner.offer_remove(lambda: removed.append(2))
    banner.remove_button.hasFocus = lambda: True
    banner.remove_button.click()
    assert removed == [1, 2] and refocused == [1, 1]
    banner.show_error('Again')
    banner.log_button.hasFocus = lambda: True
    banner.log_button.click()
    assert refocused == [1, 1], 'Show log hands the keyboard to the log, not back'


def test_the_banner_is_rose_behind_its_buttons_too(qt):
    banner = ErrorBanner(lambda: None)
    conftest.background_window(banner)
    banner.setStyleSheet(STYLE)
    banner.show_error('Could not open the video: x')
    banner.resize(900, banner.sizeHint().height())
    image = banner.grab().toImage()
    scale = image.devicePixelRatio()
    gap = banner.log_button.geometry().left() - 2          # between the text and the buttons
    for x in (300, gap, banner.width() - 3):
        assert image.pixelColor(round(x * scale), round(2 * scale)).name() == T.ERROR_SURFACE, x
    assert T.contrast_ratio(T.TEXT_PRIMARY, T.ERROR_SURFACE) >= 4.5
    # a button focused from the keyboard shows the focus ring (design-code 2) outside it, the button
    # the same size; the Playback log's buttons ring within theirs, in a border kept without focus too (the
    # button does not grow when focus comes)
    assert f'QWidget#playbackLog QPushButton:focus {{ border: 2px solid {T.FOCUS_RING}; }}' in STYLE
    assert 'QWidget#playbackLog QPushButton { border: 2px solid transparent; }' in STYLE
    button = banner.close_button
    size = button.size()
    QApplication.sendEvent(button, QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason))
    image = button.grab().toImage()
    ratio = image.devicePixelRatio()
    middle = image.height() // 2
    assert button.ring_shown() and button.size() == size
    assert QColor(image.pixel(int(1 * ratio), middle)).name() == QColor(T.FOCUS_RING).name()
    assert QColor(image.pixel(int(5 * ratio), middle)).name() != QColor(T.FOCUS_RING).name()
    assert T.contrast_ratio(T.FOCUS_RING, T.ERROR_SURFACE) >= 3


def test_the_youtube_player_banner_opens_the_log_and_offers_no_remove(tmp_path, monkeypatch):
    window, _ = youtube_window(tmp_path, monkeypatch)
    try:
        window.backend.command_error.emit("mpv: error running command (('loadfile', 'x'))")
        banner = window.error_banner
        assert not banner.isHidden() and banner.remove_button.isHidden()
        click(banner.log_button)
        assert window.log_window.isVisible() and window.log_window.windowTitle() == 'Playback log'
        assert "('loadfile', 'x')" in window.log_window.view.toPlainText()
    finally:
        window.close()


def test_remove_takes_a_missing_file_out_of_continue_watching(tmp_path, monkeypatch, media):
    folder, files = media
    library = Library(tmp_path / 'library.json')
    gone = folder / 'Gone.mkv'
    gone.write_bytes(b'x' * 100)
    library.record(gone, 300, 1000)
    gone.unlink()
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    try:
        window.open_path(gone)
        banner = window.error_banner
        assert 'File not found' in banner.text() and window.home_visible()
        assert not banner.remove_button.isHidden()
        # gone, it is not on the Continue watching list: its stored entry is named as such
        assert banner.remove_button.toolTip() == 'Remove Gone.mkv from the viewing history'
        click(banner.remove_button)
        assert not library.knows(gone) and banner.isHidden()
        assert window.home.message_text() == 'Removed Gone.mkv from the viewing history'
        # a file listed nowhere fails without Remove
        window.open_path(folder / 'Never.mkv')
        assert 'File not found' in banner.text() and banner.remove_button.isHidden()
    finally:
        window.close()


def test_remove_takes_a_failing_file_out_of_the_playlist_and_continue_watching(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        queue = local_queue.queue_of(window)
        queue.set_queue([str(files['Ep 1.mkv']), str(files['Ep 2.mkv'])])
        window.library.record(files['Ep 2.mkv'], 100, 1000)
        window.open_path(files['Ep 2.mkv'])
        assert loadfile(fake) is not None
        fail(window)
        banner = window.error_banner
        assert window.home_visible() and 'Could not open the video' in banner.text()
        assert banner.remove_button.toolTip() == 'Remove Ep 2.mkv from Continue watching and the playlist'
        click(banner.remove_button)
        assert queue.queue.index(str(files['Ep 2.mkv'])) is None and queue.queue.index(str(files['Ep 1.mkv'])) == 0
        assert not window.library.knows(files['Ep 2.mkv'])
        assert window.home.message_text() == 'Removed Ep 2.mkv from Continue watching and the playlist'
        # a file opened from a dialog brings its folder: it is in the playlist
        window.open_path(files['Ep 10.mkv'])
        fail(window)
        assert not banner.isHidden() and banner.remove_button.toolTip() == 'Remove Ep 10.mkv from the playlist'
    finally:
        window.close()


# ------------------------------------------------------------------ messages on the home page
def test_messages_show_on_the_home_page_not_on_the_hidden_osd(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        assert window.home_visible()
        fake.clear()
        window.show_text('Diagnostics saved · a $$5 file.txt', 2000)
        assert window.home.message_text() == 'Diagnostics saved · a $5 file.txt'
        assert not fake.named('show-text'), "mpv's OSD is not on screen on the home page"
        assert window.home.message_timer.interval() == window.home.MESSAGE_MIN_MS
        message = window.home.message
        assert message.geometry().bottom() < window.home.height() and message.width() <= window.home.MESSAGE_WIDTH
        assert QColor(T.SURFACE_OVERLAY).name() in message.styleSheet()
        window.home.message_timer.timeout.emit()
        assert window.home.message_text() == ''
        # On the video it is mpv's OSD; a message still showing when the file closes stays on the home page.
        load(window, fake, files['Ep 1.mkv'])
        fake.clear()
        window.show_text('Refresh rate restored · 60 Hz', 3000)
        assert fake.named('show-text') == [('show-text', 'Refresh rate restored · 60 Hz', 3000)]
        assert window.home.message_text() == ''
        window.close_file()
        assert window.home_visible() and window.home.message_text() == 'Refresh rate restored · 60 Hz'
    finally:
        window.close()


def test_the_home_page_menu_has_the_playback_log(tmp_path, monkeypatch):
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        menu = QMenu(window)
        window.home_menu(menu)
        texts = [a.text() for a in menu.actions()]
        assert texts[1:3] == ['Playback log', 'Save diagnostics…']
        next(a for a in menu.actions() if a.text() == 'Playback log').trigger()
        assert window.log_window.isVisible()
        menu.deleteLater()
    finally:
        window.close()


# ------------------------------------------------------------------ the live Playback log
def test_ctrl_wheel_zooms_the_log_by_two_pixels_a_notch():
    conftest.styled_app()
    log = playback_log.PlaybackLog(None)
    conftest.background_window(log)
    try:
        log.show()
        view = log.view

        def wheel(delta, modifiers=Qt.KeyboardModifier.ControlModifier):
            QApplication.sendEvent(view.viewport(), QWheelEvent(
                QPointF(8, 8), QPointF(8, 8), QPoint(), QPoint(0, delta), Qt.MouseButton.NoButton,
                modifiers, Qt.ScrollPhase.NoScrollPhase, False))
            return view.document().defaultFont().pixelSize()

        # a notch is 2 px, part notches add up both ways, a turn back acts at once, from 10 to 32 px
        assert [wheel(d) for d in (120, 60, 60, 60, -120, -60, -60, 90, 2400, -2400)] == [
            16, 16, 18, 18, 16, 16, 14, 14, 32, 10]
        assert wheel(120, Qt.KeyboardModifier.NoModifier) == 10          # the wheel alone scrolls
        assert view.document().defaultFont().featureValue(QFont.Tag('tnum')) == 1    # the counts hold their width
    finally:
        log.close()
        log.deleteLater()


def test_the_playback_log_is_live_and_copies_saves_and_opens_its_folder(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    log = window.log_window
    try:
        window.backend.note('Player: before the window opened')
        load(window, fake, files['Ep 1.mkv'])
        window.show_log()
        assert log.isVisible() and log.parent() is window
        assert log.view.toPlainText().splitlines()[-2:] == ['Player: before the window opened', '── Ep 1.mkv ──']
        window.backend.note('Player: while it is open')
        assert log.flush_timer.isActive() and log.flush_timer.interval() == playback_log.FLUSH_MS
        QTest.qWait(playback_log.FLUSH_MS + 60)
        assert log.view.toPlainText().splitlines()[-1] == 'Player: while it is open'   # live, no reopening
        assert [b.text() for b in (log.folder_button, log.save_button, log.copy_button)] == [
            'Open log folder', 'Save…', 'Copy']
        click(log.copy_button)
        assert conftest.PLAYBACK_LOG[-1] == ('clipboard', log.shared_text() + '\n') and log.status.text() == 'Copied 3 lines'
        target = tmp_path / 'saved.txt'
        monkeypatch.setattr(playback_log.PlaybackLog, 'ask_path', lambda self: str(target))
        click(log.save_button)
        assert target.read_text(encoding='utf-8').splitlines() == log.shared_text().splitlines()
        assert log.status.text() == 'Saved · saved.txt'
        click(log.folder_button)
        assert conftest.PLAYBACK_LOG[-1] == ('folder', str(Path(conftest.os.environ['LUXACRIS_LOG_DIR'])))
        monkeypatch.setattr(playback_log.PlaybackLog, 'ask_path', lambda self: '')
        click(log.save_button)                      # cancelled: nothing said, nothing written
        assert log.status.text() == 'Saved · saved.txt'
        # a second file heads its lines; the earlier file's lines stay
        load(window, fake, files['Ep 2.mkv'])
        log.flush()
        assert log.view.toPlainText().splitlines()[-1] == '── Ep 2.mkv ──'
        assert 'Player: while it is open' in log.view.toPlainText()
    finally:
        window.close()


def test_the_playback_log_follows_the_end_only_when_there(tmp_path, monkeypatch):
    window, _ = make_window(tmp_path, monkeypatch)
    log = window.log_window
    try:
        for n in range(200):
            log.add(f'line {n}')
        window.show_log()
        bar = log.view.verticalScrollBar()
        assert bar.maximum() > 0 and bar.value() == bar.maximum()
        log.add('line 200')
        log.flush()
        assert bar.value() == bar.maximum()
        bar.setValue(10)
        log.add('line 201')
        log.flush()
        assert bar.value() == 10, 'reading further up: the view stays where it is'
        assert len(log.lines) == 202 and log.lines.maxlen == playback_log.LINES
        # at the cap the oldest lines go: the view stays on the same lines
        log.view.setMaximumBlockCount(202)
        document = log.view.document()
        bar.setValue(50)
        before = document.findBlockByNumber(bar.value()).text()
        for n in range(202, 232):
            log.add(f'line {n}')
        log.flush()
        assert document.blockCount() == 202 and document.findBlockByNumber(0).text() == 'line 30'
        assert document.findBlockByNumber(bar.value()).text() == before == 'line 50' and bar.value() == 20
    finally:
        window.close()


def test_a_line_again_right_after_itself_is_kept_once_with_its_count(tmp_path, monkeypatch):
    """A file can make FFmpeg say the same thing for every frame (a Dolby Vision profile 5 file: 443 of 514
    lines): a line that comes again right after itself is kept once, with its count, closed and open, and
    in what Copy writes; the same line after another one is a line of its own."""
    window, _ = make_window(tmp_path, monkeypatch)
    log = window.log_window
    rpu = '[ffmpeg/video] hevc: Multiple Dolby Vision RPUs found in one AU. Skipping previous.'
    try:
        log.add('Player: opened')
        for _ in range(3):
            log.add(rpu)
        log.add(f'{rpu}\n{rpu}')                        # one read of mpv's output can hold several
        assert list(log.lines) == ['Player: opened', f'{rpu} (5 times)']
        window.show_log()
        assert log.view.toPlainText().splitlines() == ['Player: opened', f'{rpu} (5 times)']
        log.add(rpu)                                      # shown already: its count rises in place
        log.flush()
        assert log.view.toPlainText().splitlines() == ['Player: opened', f'{rpu} (6 times)']
        log.add('Player: next')
        log.add('Player: next')                           # came again before the flush
        log.add(rpu)
        log.flush()
        assert log.view.toPlainText().splitlines() == ['Player: opened', f'{rpu} (6 times)',
                                                       'Player: next (2 times)', rpu]
        log.add(rpu)
        log.add('Player: last')                           # counted, then a new line, in one flush
        log.flush()
        assert log.view.toPlainText().splitlines()[-2:] == [f'{rpu} (2 times)', 'Player: last']
        assert log.view.toPlainText().splitlines() == list(log.lines) == log.text().splitlines()
        log.add('Player: last')                           # counted while open, not shown yet
        log.close()
        log.add('Player: last')                           # and while closed
        window.show_log()
        log.add('Player: after')
        log.flush()
        assert log.view.toPlainText().splitlines()[-2:] == ['Player: last (3 times)', 'Player: after']
        log.add('Player: after')                          # its count waits for the flush
        log.add('Player: new')
        window.show_log()                                 # shown again before it: the view is read anew
        log.flush()
        assert log.view.toPlainText().splitlines()[-2:] == ['Player: after (2 times)', 'Player: new']
        assert playback_log.counted('x', 1) == 'x' and playback_log.counted('x', 2) == 'x (2 times)'
        assert [playback_log.times(line) for line in log.lines][-3:] == [3, 2, 1]
    finally:
        window.close()


def test_a_counted_line_keeps_its_count_in_copy_and_save(tmp_path, monkeypatch):
    """Copy and Save scrub each line as the persistent log is, in order; a count stays after the scrub,
    also where it runs to the line's end (a search), and only a count at the line's end is one."""
    window, _ = make_window(tmp_path, monkeypatch)
    log = window.log_window
    before = 'Player: open https://example.com/before'
    opened = 'Player: open https://example.com/a?sig=1'
    inside = 'Player: x (2 times) https://c.example/z'      # "(2 times)" in the line's own text
    once = 'Player: y (3 times) https://d.example/w'        # and so, once: no count of its own
    try:
        for line in (before, *['[ytdl] ytdl://ytsearch:some words'] * 12, *[opened] * 2, *[inside] * 2, once,
                     'Player: plain'):
            log.add(line)
        shared = log.shared_text().splitlines()
        assert len(shared) == len(log.lines) == 6
        assert shared[0] == player_log.scrub(before) and 'example.com' not in shared[0]
        assert shared[1].endswith(' (12 times)') and 'some words' not in shared[1]   # the search's runs to the end
        assert shared[2] == player_log.scrub(opened) + ' (2 times)' and 'example.com' not in shared[2]
        assert shared[3] == player_log.scrub(inside) + ' (2 times)' and 'c.example' not in shared[3]
        assert shared[4] == player_log.scrub(once) and 'd.example' not in shared[4]
        assert shared[5] == 'Player: plain' and playback_log.times(log.lines[1]) == 12
    finally:
        window.close()


def test_esc_closes_the_playback_log(tmp_path, monkeypatch):
    window, _ = make_window(tmp_path, monkeypatch)
    log = window.log_window
    try:
        window.show_log()
        assert log.isVisible()
        QTest.keyClick(log.view, Qt.Key.Key_A)               # other keys stay the view's
        QTest.keyClick(log.view, Qt.Key.Key_Escape, Qt.KeyboardModifier.ShiftModifier)
        assert log.isVisible()
        QTest.keyClick(log.view, Qt.Key.Key_Escape)
        assert not log.isVisible() and not window._closing           # the log only
        window.show_log()                                   # it opens again with its lines
        assert log.isVisible()
        QTest.keyClick(log.view, Qt.Key.Key_Escape, Qt.KeyboardModifier.KeypadModifier)
        assert not log.isVisible()                          # a keypad's Esc too
    finally:
        window.close()


def test_copy_and_save_leave_out_addresses_and_the_user_folder(tmp_path, monkeypatch):
    """As the persistent log: web addresses (they can carry an IP or signatures) and the user's
    profile folder are left out; local file names stay."""
    profile = tmp_path / 'Users' / 'Somebody'
    profile.mkdir(parents=True)
    monkeypatch.setenv('USERPROFILE', str(profile))
    window, _ = make_window(tmp_path, monkeypatch)
    log = window.log_window
    try:
        log.add('[ffmpeg] https://cdn.example.com/v.m3u8?ip=203.0.113.9&sig=abc123: HTTP error 403')
        log.add(f'Failed to open {profile}\\Videos\\Film 2.mkv')
        log.add('Player: https://www.youtube.com/watch?v=Xy0_aB1-cD2 needs sign-in')
        window.show_log()
        assert '203.0.113.9' in log.view.toPlainText()        # the window shows what came
        click(log.copy_button)
        copied = conftest.PLAYBACK_LOG[-1][1]
        assert '203.0.113.9' not in copied and 'sig=' not in copied and 'Somebody' not in copied
        assert copied.splitlines() == ['[ffmpeg] <url> HTTP error 403',
                                       'Failed to open %USERPROFILE%\\Videos\\Film 2.mkv',
                                       'Player: <youtube Xy0_aB1-cD2> needs sign-in']
        target = tmp_path / 'log.txt'
        monkeypatch.setattr(playback_log.PlaybackLog, 'ask_path', lambda self: str(target))
        click(log.save_button)
        assert target.read_text(encoding='utf-8') == copied
    finally:
        window.close()


def test_open_log_folder_makes_and_shows_the_log_folder(tmp_path, monkeypatch):
    """The real player_log.open_folder (the shell call patched): LUXACRIS_LOG_DIR, made if missing."""
    from luxacris import player_log
    folder = tmp_path / 'not' / 'yet' / 'logs'
    monkeypatch.setenv('LUXACRIS_LOG_DIR', str(folder))
    shown = []
    monkeypatch.setattr(player_log.os, 'startfile', shown.append, raising=False)
    assert conftest.PLAYBACK_LOG_REAL['open_folder']() == folder
    assert folder.is_dir() and shown == [str(folder)]


def test_save_suggests_a_dated_file_in_documents(tmp_path, monkeypatch):
    """The real PlaybackLog.ask_path (the dialog patched): Documents, 'Playback log <date> <time>.txt'."""
    from PySide6.QtCore import QStandardPaths
    window, _ = make_window(tmp_path, monkeypatch)
    asked = []

    def dialog(parent, title, start, filters):
        asked.append((parent, title, start, filters))
        return str(tmp_path / 'chosen.txt'), filters
    monkeypatch.setattr(playback_log.QFileDialog, 'getSaveFileName', dialog)
    try:
        log = window.log_window
        assert conftest.PLAYBACK_LOG_REAL['ask_path'](log) == str(tmp_path / 'chosen.txt')
        parent, title, start, filters = asked[0]
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        assert parent is log and title == 'Save Playback log' and filters == 'Text files (*.txt)'
        assert Path(start).parent == Path(documents) and Path(start).name.startswith('Playback log ')
        assert Path(start).suffix == '.txt'
    finally:
        window.close()


def test_the_playback_log_save_reports_a_failure(tmp_path, monkeypatch):
    window, _ = make_window(tmp_path, monkeypatch)
    log = window.log_window
    try:
        log.add('Player: x')
        monkeypatch.setattr(playback_log.PlaybackLog, 'ask_path', lambda self: str(tmp_path / 'missing' / 'x.txt'))
        click(log.save_button)
        assert log.status.text().startswith('Not saved: ')
        assert playback_log.default_name().startswith('Playback log ') and playback_log.default_name().endswith('.txt')
    finally:
        window.close()


# ------------------------------------------------------------------ Playback info's live numbers
def test_frames_line_and_width():
    assert picture_status.FRAME_COUNT_TEXT == ('${frame-drop-count:}/${decoder-frame-drop-count:}/'
                                               '${vo-delayed-frame-count:}/${display-sync-active:}')
    counts = picture_status.frame_counts('3/1/12/yes')
    assert counts == {'frame-drop-count': 3, 'decoder-frame-drop-count': 1, 'vo-delayed-frame-count': 12,
                      'display-sync-active': True}
    assert picture_status.frames_line(counts, 4.214) == 'Frames: 4 dropped (1 by the decoder) · 12 late · GPU 4.21 ms per frame'
    assert picture_status.frames_line(picture_status.frame_counts('0/0/0/yes'), 12.34) == (
        'Frames: 0 dropped · 0 late · GPU 12.3 ms per frame')
    # under audio sync (mpv's default) mpv does not count late frames: no "0 late" that means nothing
    assert picture_status.frames_line(picture_status.frame_counts('0/0/0/no'), 3.0) == (
        'Frames: 0 dropped · GPU 3.00 ms per frame')
    assert picture_status.frames_line(picture_status.frame_counts('0/0/5/'), None) == 'Frames: 0 dropped'
    assert picture_status.frames_line(picture_status.frame_counts('2///'), None) == 'Frames: 2 dropped'
    assert picture_status.frames_line({}, None) == '' and picture_status.frames_line({}, 0.5) == (
        'Frames: GPU 0.50 ms per frame')
    assert picture_status.info_width(None) == picture_status.WIDTH
    assert picture_status.info_width({'w': 3840, 'h': 2160}) == 80 and picture_status.info_width({'w': 5120, 'h': 1440}) == 80
    assert picture_status.info_width({'w': 1440, 'h': 1080}) == 60
    assert picture_status.info_width({'w': 400, 'h': 1000}) == picture_status.INFO_MIN_WIDTH
    # lines that fit the window's height keep the font; more shrink it until they fit, lines holding more
    rows = [f'Item {i}: ' + ' · '.join(['some words'] * 4) for i in range(15)]
    wide = {'w': 3840, 'h': 2160}
    assert picture_status.info_layout(rows, wide) == (rows, picture_status.OSD_FONT_SIZE)
    lines, size = picture_status.info_layout(rows, {'w': 1000, 'h': 1000})
    assert size < picture_status.OSD_FONT_SIZE
    assert len(lines) * size <= picture_status.INFO_ROWS * picture_status.OSD_FONT_SIZE
    assert max(map(len, lines)) <= 45 * picture_status.OSD_FONT_SIZE // size
    lines, size = picture_status.info_layout(rows * 9, wide)
    assert size == picture_status.INFO_MIN_FONT and len(lines) == 135     # too many even there: the smallest


def test_drops_line_says_what_rose_where_and_the_totals():
    assert picture_status.DROPS_TEXT == picture_status.FRAME_COUNT_TEXT + '/${=time-pos:}'
    counts, at = picture_status.drops_read('3/1/0/no/3972.5')
    assert counts == {'frame-drop-count': 3, 'decoder-frame-drop-count': 1, 'vo-delayed-frame-count': 0,
                      'display-sync-active': False} and at == 3972.5
    assert picture_status.drops_read('3/1/0/no/') == (counts, None)
    assert picture_status.DROPS_LINES == 40
    from luxacris.config import clock_text
    for s in (0, 59.9, 372, 3972.5, -1, 36000):
        assert picture_status.clock(s) == clock_text(s)
    assert picture_status.clock(3972.5) == '1:06:12'
    before = picture_status.drops_read('1/0/0/no/10')[0]
    assert picture_status.drops_line(before, counts, at) == (
        'Player: 3 frames dropped (1 by the decoder) at 1:06:12; this video so far: 4 dropped')
    assert picture_status.drops_line(counts, counts, at) == ''                     # nothing rose: no line
    one = picture_status.drops_read('2/0/0/no/1')[0]
    assert picture_status.drops_line(before, one, None) == 'Player: 1 frame dropped; this video so far: 2 dropped'
    # late frames count only while display sync is active (mpv counts them only then)
    synced = picture_status.drops_read('1/0/0/yes/1')[0]
    assert picture_status.drops_line(synced, picture_status.drops_read('1/0/2/yes/1')[0], 61) == (
        'Player: 2 frames late at 1:01; this video so far: 1 dropped · 2 late')
    assert picture_status.drops_line(synced, picture_status.drops_read('1/0/1/yes/1')[0], 3972) == (
        'Player: 1 frame late at 1:06:12; this video so far: 1 dropped · 1 late')
    assert picture_status.drops_line(synced, picture_status.drops_read('2/0/1/yes/1')[0], 61) == (
        'Player: 1 frame dropped · 1 late at 1:01; this video so far: 2 dropped · 1 late')
    assert picture_status.drops_line(before, picture_status.drops_read('1/0/5/no/1')[0], 61) == ''
    # a counter mpv did not give in either read counts nothing; a smaller count (mpv's start again) neither
    assert picture_status.drops_line(picture_status.drops_read('//0/no/1')[0], counts, at) == ''
    assert picture_status.drops_line(picture_status.drops_read('1//0/no/1')[0], counts, at) == (
        'Player: 2 frames dropped at 1:06:12; this video so far: 4 dropped')
    assert picture_status.drops_line(counts, before, at) == ''


def test_the_playback_log_records_dropped_frames_with_the_time(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    logged, kept = [], []
    window.backend.apart.connect(logged.append)             # the Playback log's lines of the drop record
    window.backend.journal = SimpleNamespace(info=kept.append)     # local.log, the record that outlasts the session
    try:
        assert (window.DROPS_INTERVAL_MS, window.DROPS_SETTLE_S, window.DROPS_LATEST) == (2000, 5.0, 10)
        load(window, fake, files['Ep 1.mkv'])
        assert window.drops_timer.isActive() and window.drops_timer.interval() == window.DROPS_INTERVAL_MS

        def read(data):
            fake.clear()
            window._query_drops()
            asked = [i for i, a in fake.by_id.items() if a == ('expand-text', picture_status.DROPS_TEXT)]
            assert asked, 'the counters are read while the video plays'
            window._event({'request_id': asked[-1], 'error': 'success', 'data': data})
            return asked[-1]

        def settled():
            window._drops_quiet = time.monotonic() - 0.01    # DROPS_SETTLE_S have passed

        def lines():
            assert 'this video so far' not in window.backend.last_log    # mpv's lines keep last_log
            return sum('this video so far' in line for line in logged)

        def unpause_only():
            window._event({'event': 'property-change', 'name': 'pause', 'data': True})
            assert window._drops_seen is not None, 'a pause stops nothing: play after it starts the count again'
            window._drops_quiet = time.monotonic() - 0.01
            window._event({'event': 'property-change', 'name': 'pause', 'data': False})
        # the file has just loaded: for DROPS_SETTLE_S the reads only start the count (the start's own drops)
        read('2/0/0/no/1')
        read('7/0/0/no/3')
        assert lines() == 0 and window._drops_seen['frame-drop-count'] == 7
        assert window._drops_quiet > time.monotonic() + window.DROPS_SETTLE_S - 2
        settled()
        read('7/0/0/no/12')
        assert lines() == 0
        read('10/1/0/no/3972.5')
        assert logged[-1] == 'Player: 4 frames dropped (1 by the decoder) at 1:06:12; this video so far: 11 dropped'
        assert window.drops_latest == logged[-1:] and kept[-1] == logged[-1]
        # the count moves on with each read: an unchanged one writes nothing, the next rise only what is new
        read('10/1/0/no/3974.5')
        assert lines() == 1
        read('12/1/0/no/3976.5')
        assert lines() == 2 and logged[-1] == 'Player: 2 frames dropped at 1:06:16; this video so far: 13 dropped'
        # a failed reply knows nothing: the count stays where it was
        fake.clear()
        window._query_drops()
        failed = [i for i, a in fake.by_id.items() if a == ('expand-text', picture_status.DROPS_TEXT)][-1]
        window._event({'request_id': failed, 'error': 'property unavailable'})
        assert window._drops_seen['frame-drop-count'] == 12
        # the player's own changes start the count again once settled: a seek or the output made again
        # (playback-restart), the refresh rate (display-fps), play after a pause (not the pause), the window's
        # state, another audio track or the sound's output made again (mpv resyncs them without a seek)
        for change in (lambda: window._event({'event': 'playback-restart'}),
                       lambda: window._event({'event': 'property-change', 'name': 'display-fps', 'data': 23.976}),
                       unpause_only,
                       lambda: window.changeEvent(QEvent(QEvent.Type.WindowStateChange)),
                       lambda: window._event({'event': 'property-change', 'name': 'aid', 'data': 2}),
                       lambda: window._event({'event': 'property-change', 'name': 'current-ao', 'data': 'null'})):
            settled()
            read('12/1/0/no/100')
            change()
            assert window._drops_seen is None and window._drops_quiet > time.monotonic() + 4
            read('20/1/0/no/101')
            read('30/1/0/no/102')
            assert lines() == 2, 'drops within the settling time after a change of the player\'s own'
        settled()
        read('31/1/0/no/110')
        assert lines() == 3
        # paused: nothing is read
        window.paused = True
        fake.clear()
        window._query_drops()
        assert not [a for a in fake.calls if a[0] == 'expand-text']
        window.paused = False
        # the first DROPS_LINES rises after a load are written, then one line says the rest are not
        for n in range(picture_status.DROPS_LINES + 3):
            read(f'{40 + n}/1/0/no/{200 + n}')
        assert lines() == picture_status.DROPS_LINES
        assert 'Player: 9 frames dropped at 3:20; this video so far: 41 dropped' in logged
        assert 'Player: 1 frame dropped at 3:21; this video so far: 42 dropped' in logged
        assert logged.count(picture_status.DROPS_MORE) == 1
        rises = [line for line in logged if 'this video so far' in line]
        assert window.drops_latest == rises[-9:] + [picture_status.DROPS_MORE]       # the latest DROPS_LATEST
        # a new file starts again; the last file's reply does not count for it
        fake.clear()
        window._query_drops()
        stale = [i for i, a in fake.by_id.items() if a == ('expand-text', picture_status.DROPS_TEXT)][-1]
        load(window, fake, files['Ep 2.mkv'])
        assert window._drops_seen is None and window._drops_lines == 0 and window.drops_timer.isActive()
        assert window.drops_latest == []
        window._event({'request_id': stale, 'error': 'success', 'data': '0/0/0/no/1'})
        assert window._drops_seen is None
        settled()
        read('0/0/0/no/1')
        read('1/0/0/no/3')
        assert logged[-1] == 'Player: 1 frame dropped at 0:03; this video so far: 1 dropped'
        # no file: nothing is read, and the reads stop until the next file has loaded
        window.close_file()
        fake.clear()
        window._query_drops()
        assert not [a for a in fake.calls if a[0] == 'expand-text'] and not window.drops_timer.isActive()
    finally:
        window.close()


def test_a_drop_line_names_what_came_to_the_front_before_it():
    before, after = (picture_status.drops_read(text)[0] for text in ('1/0/0/yes/1', '3/0/1/yes/1'))
    assert picture_status.drops_line(before, after, 61, []) == (
        'Player: 2 frames dropped · 1 late at 1:01; this video so far: 3 dropped · 1 late')
    assert picture_status.drops_line(before, after, 61, [(False, 'ipoint.exe')]) == (
        'Player: 2 frames dropped · 1 late at 1:01, after ipoint.exe came to the front; '
        'this video so far: 3 dropped · 1 late')
    assert picture_status.drops_line(before, after, None, [(False, 'ipoint.exe'), (True, '')]) == (
        'Player: 2 frames dropped · 1 late, after ipoint.exe, then a window of the player came to the front; '
        'this video so far: 3 dropped · 1 late')
    assert picture_status.drops_line(before, after, 61, [(False, 'ipoint.exe')], named=False) == (
        'Player: 2 frames dropped · 1 late at 1:01, after another program came to the front; '
        'this video so far: 3 dropped · 1 late')
    assert picture_status.drops_line(after, after, 61, [(False, 'ipoint.exe')]) == ''      # nothing rose: no line
    text = picture_status.front_text
    assert text([]) == '' and text([], named=False) == ''
    assert text([(True, 'never said.exe')]) == ', after a window of the player came to the front'
    assert text([(False, '')]) == ', after another program came to the front'          # Windows gave no name
    # a name twice in a row is said once; the same program later is said again
    assert text([(False, 'a.exe'), (False, 'a.exe'), (True, ''), (True, ''), (False, 'a.exe')]) == (
        ', after a.exe, then a window of the player, then a.exe came to the front')
    # only the latest DROPS_FRONT_NAMES, counted after the repeats are joined
    assert picture_status.DROPS_FRONT_NAMES == 3
    assert text([(False, f'{n}.exe') for n in 'aabcdee']) == ', after c.exe, then d.exe, then e.exe came to the front'
    # without names (Save diagnostics): every other program reads the same, so two in a row are one
    assert text([(False, 'a.exe'), (False, 'b.exe'), (True, ''), (False, '')], named=False) == (
        ', after another program, then a window of the player, then another program came to the front')
    # a name is written as Windows gives it, but for what a line cannot hold: a line or paragraph separator, a
    # control character and half of a surrogate pair (Windows allows each in a file name) read '?'
    clean = picture_status.program_text
    assert clean('IPoint.EXE') == 'IPoint.EXE' and clean('Mein Öl é 字.exe') == 'Mein Öl é 字.exe'
    odd = 'Helper\u2028screen\u2029shot\x85a\tb\nc\ud800.exe'
    assert clean(odd) == 'Helper?screen?shot?a?b?c?.exe'
    line = picture_status.drops_line(before, after, 61, [(False, odd)])
    assert line == ('Player: 2 frames dropped · 1 late at 1:01, after Helper?screen?shot?a?b?c?.exe came to the '
                    'front; this video so far: 3 dropped · 1 late')
    assert line.splitlines() == [line] and line.encode('utf-8')


def test_the_playback_log_names_the_program_that_came_to_the_front_before_a_drop(
        tmp_path, monkeypatch, media, keep_window_calls_contained):
    system = keep_window_calls_contained            # win_window.SYSTEM here: no hook listens
    clock = [100.0]
    monkeypatch.setattr(player_info, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    logged, parsed, kept = [], [], []
    window.backend.apart.connect(logged.append)             # the drop record's lines
    window.backend.diagnostic.connect(parsed.append)        # what the readers of mpv's output get
    window.backend.journal = SimpleNamespace(info=kept.append)
    try:
        assert window.DROPS_FRONT_LEAD_S == 1.0
        assert system.watched == 0, 'nothing is noted before a video plays'
        load(window, fake, files['Ep 1.mkv'])
        assert system.watched == 1 and logged == []

        def ask():
            fake.clear()
            window._query_drops()
            return [i for i, a in fake.by_id.items() if a == ('expand-text', picture_status.DROPS_TEXT)][-1]

        def read(data, handled=None):
            request = ask()
            if handled is not None:
                clock[0] = handled                  # the reply is handled later than mpv was asked
            window._event({'request_id': request, 'error': 'success', 'data': data})
        clock[0] = 106.0                            # DROPS_SETTLE_S have passed
        read('0/0/0/no/10')
        # The names: from DROPS_FRONT_LEAD_S before mpv was asked for the counts the rise is counted from, until it
        # was asked for the counts that show it; both ends count. The reply is handled 4 s late here (a busy GUI
        # thread): what came to the front meanwhile came after these frames.
        system.front = [(104.9, False, 'before.exe'), (105.0, False, 'Edge.EXE'), (107.5, True, ''),
                        (108.0, False, 'last.exe'), (108.1, False, 'after.exe')]
        clock[0] = 108.0
        read('3/0/0/no/12', handled=112.0)
        assert logged == ['Player: 3 frames dropped at 0:12, after Edge.EXE, then a window of the player, then '
                          'last.exe came to the front; this video so far: 3 dropped']
        assert kept == logged, 'the persistent log has the line as the Playback log does'
        assert logged[0] in window.log_window.lines
        # Save diagnostics' copy of the line names no other program
        assert window.drops_latest == ['Player: 3 frames dropped at 0:12, after another program, then a window '
                                       'of the player, then another program came to the front; this video so far: '
                                       '3 dropped']
        # a reply that failed leaves the count and its time: the next rise covers both spans, and so do its names
        system.front = [(107.2, False, 'slow.exe')]
        clock[0] = 114.0
        window._event({'request_id': ask(), 'error': 'property unavailable'})
        clock[0] = 116.0
        read('4/0/0/no/16')
        assert logged[-1] == 'Player: 1 frame dropped at 0:16, after slow.exe came to the front; this video so far: 4 dropped'
        # nothing came to the front in that time: the line as it was
        clock[0] = 118.0
        read('5/0/0/no/18')
        assert logged[-1] == 'Player: 1 frame dropped at 0:18; this video so far: 5 dropped'
        assert window.drops_latest[-1] == logged[-1]
        # a program's name is read by nothing that reads mpv's output for failures and reasons
        system.front = [(118.5, False, 'failed to parse user shader screenshot.exe')]
        clock[0] = 120.0
        read('6/0/0/no/20')
        assert logged[-1] == ('Player: 1 frame dropped at 0:20, after failed to parse user shader screenshot.exe '
                              'came to the front; this video so far: 6 dropped')
        assert not [text for text in parsed if 'this video so far' in text or 'screenshot.exe' in text]
        assert 'screenshot.exe' not in window.backend.last_log and window._parse_log is None
        # a change of the player's own starts the count again (the settling time ends at 125 here): counts asked
        # for in the settling time only start it, also when their reply is handled after it; from its end on they count
        system.front = []
        window._drops_restart()
        lines = len(logged)
        clock[0] = 122.0
        read('6/0/0/no/22')
        clock[0] = 124.0
        read('9/0/0/no/24', handled=125.0)
        assert len(logged) == lines
        read('10/0/0/no/25')
        assert logged[-1] == 'Player: 1 frame dropped at 0:25; this video so far: 10 dropped'
        # counts asked for before the count started again hold the frames of before that change: their reply,
        # handled after it, starts nothing (the settling time ends at 145 here)
        lines = len(logged)
        clock[0] = 140.0
        request = ask()
        window._drops_restart()
        window._event({'request_id': request, 'error': 'success', 'data': '20/0/0/no/40'})
        clock[0] = 146.0
        read('30/0/0/no/46')
        assert len(logged) == lines, 'the first counts asked for after the change start the count'
        clock[0] = 148.0
        read('31/0/0/no/48')
        assert logged[-1] == 'Player: 1 frame dropped at 0:48; this video so far: 31 dropped'
        load(window, fake, files['Ep 2.mkv'])
        assert system.watched == 2, 'each file loaded asks for the hook again (one hook for the process)'
    finally:
        window.close()

# Each pass's average mixes in older samples (a chain or size rendered before); its last 8 are this one's.
VO_PASSES = {'fresh': [{'desc': 'scale', 'avg': 5_000_000, 'last': 1_500_000, 'peak': 9_000_000, 'count': 16,
                        'samples': [9_000_000] * 8 + [1_500_000] * 8},
                       {'desc': 'output', 'avg': 700_000, 'last': 700_000, 'peak': 900_000, 'count': 16,
                        'samples': [700_000] * 16}],
             'redraw': []}


def test_playback_info_shows_dropped_and_late_frames_and_gpu_time(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.video_params = {'w': 1920, 'h': 1080, 'gamma': 'bt.1886', 'primaries': 'bt.709', 'pixelformat': 'yuv420p'}
        fake.clear()
        window.toggle_info()
        asked = [i for i, a in fake.by_id.items() if a == ('expand-text', picture_status.FRAME_COUNT_TEXT)]
        assert asked and not any(a[0] == 'get_property' and 'frame' in str(a[1]) for a in fake.calls)
        window._event({'request_id': asked[-1], 'error': 'success', 'data': '5/2/7/yes'})
        # The GPU time is Fit to this GPU's measure: none while it would not count, then only the
        # samples rendered since the change (8 of 16 here), not mpv's mixed average.
        window._passes_after = 0                    # the frame has settled: the overlay reads its passes
        window._show_info()
        fake.reply(window, 'vo-passes', VO_PASSES)
        assert window.info_gpu_ms is None, 'not measurable here (no picture size yet): no time shown'
        monkeypatch.setattr(window, '_tier_measurable', lambda: True)
        monkeypatch.setattr(window, '_tier_newest', lambda asked=None, counted=0.0: 7)
        window._show_info()
        fake.reply(window, 'vo-passes', VO_PASSES)
        assert window.info_gpu_ms is None, 'fewer than MIN_SAMPLES since the change: no reading yet'
        monkeypatch.setattr(window, '_tier_newest', lambda asked=None, counted=0.0: 8)
        window._show_info()
        fake.reply(window, 'vo-passes', VO_PASSES)
        assert window.info_gpu_ms == 2.2
        stale = {'fresh': [dict(VO_PASSES['fresh'][0], desc='DBL conv1 mma'), *VO_PASSES['fresh']]}
        window.doubler_mma = False                  # the matrix-core variant's passes after the switch to plain
        window._show_info()
        fake.reply(window, 'vo-passes', stale)
        assert window.info_gpu_ms is None
        window.doubler_mma = None
        window._show_info()
        fake.reply(window, 'vo-passes', VO_PASSES)
        window._show_info()
        text = [a for a in fake.calls if a[0] == 'show-text'][-1][1]
        lines = text.splitlines()
        assert 'Frames: 7 dropped (2 by the decoder) · 7 late · GPU 2.20 ms per frame' in lines
        frames = lines.index('Frames: 7 dropped (2 by the decoder) · 7 late · GPU 2.20 ms per frame')
        assert frames < next(i for i, line in enumerate(lines) if line.startswith('Audio: '))   # after Renderer
        # a new file starts its counts again; the last file's reply does not count for it
        stale = asked[-1]
        load(window, fake, files['Ep 2.mkv'])
        assert window.frame_counts == {} and window.info_gpu_ms is None
        window._requests[stale] = lambda text: window._frame_counts(text, str(files['Ep 1.mkv']))
        window._event({'request_id': stale, 'error': 'success', 'data': '9/9/9/yes'})
        assert window.frame_counts == {}
        # a failed request knows nothing: the counts go, never the last ones kept
        window.frame_counts = {'frame-drop-count': 4}
        window._frame_counts(None, window.source)
        assert window.frame_counts == {}
        # a narrow window wraps the overlay's lines shorter, and shrinks its font while they would not fit
        # its height; the font is mpv's again once it closes
        window.osd_dimensions = {'w': 800, 'h': 900, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
        lines, size = picture_status.info_layout(window.info_rows(), window.osd_dimensions)
        assert window.info_lines() == lines
        width = picture_status.info_width(window.osd_dimensions)
        assert max(map(len, lines)) <= width * picture_status.OSD_FONT_SIZE // size
        monkeypatch.setattr(window, 'info_rows', lambda: ['Item: ' + ' · '.join(['some words'] * 4)] * 15)
        fake.clear()
        window._show_info()
        lines, size = picture_status.info_layout(window.info_rows(), window.osd_dimensions)
        assert size < picture_status.OSD_FONT_SIZE and ('set_property', 'osd-font-size', size) in fake.calls
        assert [a for a in fake.calls if a[0] == 'show-text'][-1][1] == '\n'.join(lines)
        window.toggle_info()
        assert fake.calls[-1] == ('set_property', 'osd-font-size', picture_status.OSD_FONT_SIZE)
    finally:
        window.close()


def test_playback_infos_own_requests_never_reach_the_banner(tmp_path, monkeypatch):
    window, _ = make_window(tmp_path, monkeypatch)
    try:
        for message in ("mpv: error running command (('expand-text', '${frame-drop-count:}'))",
                        "mpv: unsupported format for accessing property (('set_property', 'osd-border-style'))"):
            window.backend.command_error.emit(message)
            assert window.error_banner.isHidden(), message
            assert message in window.log_window.text()
        # any other command naming an OSD property still shows
        window.backend.command_error.emit("mpv: error running command (('observe_property', 1, 'osd-dimensions'))")
        assert not window.error_banner.isHidden()
    finally:
        window.close()


def test_removed_says_what_was_and_was_not_removed():
    from luxacris.local_app import removed_text
    both = ['Continue watching', 'the playlist']
    assert removed_text('Ep 2.mkv', both, []) == 'Removed Ep 2.mkv from Continue watching and the playlist'
    assert removed_text('Ep 2.mkv', both, ['Continue watching']) == (
        'Removed Ep 2.mkv from the playlist · could not be removed from Continue watching: the list could not be saved')
    assert removed_text('Ep 2.mkv', ['the viewing history'], ['Continue watching']) == (
        'Ep 2.mkv could not be removed from Continue watching: the list could not be saved')
    assert removed_text('Ep 2.mkv', [], []) == (
        'Nothing to remove: Ep 2.mkv is not in the viewing history or the playlist')


def test_a_remove_that_could_not_be_saved_says_so(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        queue = local_queue.queue_of(window)
        queue.set_queue([str(files['Ep 2.mkv'])])
        window.library.record(files['Ep 2.mkv'], 100, 1000)
        monkeypatch.setattr(window.library, 'forget', lambda path: None)     # the store could not be written
        window.open_path(files['Ep 2.mkv'])
        fail(window)
        click(window.error_banner.remove_button)
        assert window.library.knows(files['Ep 2.mkv']) and queue.queue.index(str(files['Ep 2.mkv'])) is None
        assert window.home.message_text() == ('Removed Ep 2.mkv from the playlist · could not be removed from '
                                              'Continue watching: the list could not be saved')
        # listed nowhere any more by the time Remove is pressed
        window.remove_entry(str(files['Ep 10.mkv']))
        assert window.home.message_text() == ('Nothing to remove: Ep 10.mkv is not in the viewing history '
                                              'or the playlist')
    finally:
        window.close()


def test_the_home_message_lets_clicks_through_and_close_gives_the_list_the_keyboard(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        assert window.home.message.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        focused = []
        monkeypatch.setattr(window.home, 'focus_list', lambda: focused.append('list'))
        window.open_path(folder / 'Never.mkv')
        banner = window.error_banner
        banner.close_button.hasFocus = lambda: True     # Close pressed from the keyboard
        banner.close_button.click()
        assert focused == ['list']
        load(window, fake, files['Ep 1.mkv'])
        monkeypatch.setattr(window.video, 'setFocus', lambda: focused.append('video'))
        window._error('mpv: error running command (x)')
        banner.close_button.click()
        assert focused == ['list', 'video']
    finally:
        window.close()
