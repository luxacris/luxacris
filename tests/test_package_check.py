# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""package_check's picture-chain check (check_chain) against a fake player and a fake glsl-shaders reply;
the check's windows and mpv kept off the desktop (keep_off_desktop, luxacris.offscreen); its bundle-only part; its watchdog, the clipboard it puts back and the report's window record."""
import os
import time
from types import SimpleNamespace

import pytest

import conftest
from luxacris import package_check as pc

if conftest.QT:
    from luxacris import offscreen

CHAIN = ['pmp-320x180-8bit-22-quality-1.glsl', 'chroma-2.glsl', 'double-clean-320x180-8bit-mma-3.glsl',
         'upscale-4.glsl', 'downscale-bt.1886-5.glsl', 'sharpen-medium-sdr-6.glsl']
KINDS = {'pmp', 'chroma', 'double', 'upscale', 'downscale', 'sharpen'}


def player(active=KINDS, downscales=True, downscale_error='', downscale_failed=False, sharpen_status='Medium · auto'):
    return SimpleNamespace(active_shaders=set(active), rescale=SimpleNamespace(isChecked=lambda: True),
                           rescale_policy=SimpleNamespace(downscales=downscales), downscale_error=downscale_error,
                           downscale_failed=downscale_failed, sharpen_status=sharpen_status)


@pytest.mark.skipif(not conftest.QT, reason='needs PySide6')
def test_the_checks_local_player_has_both_display_switches_off(tmp_path, shipped_display_defaults):
    """The switches are on where nothing is saved: the check saves them off, and its player reads them so."""
    from PySide6.QtCore import QSettings
    from luxacris.local_hdr import HdrSwitchFeature
    from luxacris.local_refresh import RefreshRateFeature
    fresh = QSettings(str(tmp_path / 'fresh.ini'), QSettings.Format.IniFormat)
    for settings, policy, enabled in ((fresh, 'same', True), (pc.check_settings(tmp_path, 'local.ini'), 'off', False)):
        match, switch = RefreshRateFeature(None), HdrSwitchFeature(None)
        match.restore(settings)
        switch.restore(settings)
        assert (match.policy, switch.enabled) == (policy, enabled)
    for name in ('local.ini', 'isolated.ini'):
        assert pc.check_settings(tmp_path, name).value('motion') == 'off'
    import inspect
    source = inspect.getsource(pc.main)         # the check's own local player takes them (a check of the text)
    assert source.count('LocalPlayerWindow(') == 1
    assert "LocalPlayerWindow(str(clip), settings=check_settings(folder, 'local.ini')" in source
    assert "PlayerWindow(str(clip), settings=check_settings(folder, 'isolated.ini')" in source


def test_the_stages_that_run_in_their_order_pass():
    assert pc.check_chain(player(), lambda: list(CHAIN), lambda: None) == (CHAIN, {})


def test_another_order_fails():
    swapped = CHAIN[:4] + [CHAIN[5], CHAIN[4]]
    with pytest.raises(AssertionError, match='mpv holds'):
        pc.check_chain(player(), lambda: swapped, lambda: None, timeout=0)


def test_a_stage_mpv_lacks_fails():
    with pytest.raises(AssertionError, match='mpv holds'):
        pc.check_chain(player(), lambda: CHAIN[:4] + CHAIN[5:], lambda: None, timeout=0)


def test_downscale_off_with_the_players_reason_passes_and_is_reported():
    p = player(KINDS - {'downscale'}, downscale_error='Downscale shader could not be written')
    names, off = pc.check_chain(p, lambda: CHAIN[:4] + CHAIN[5:], lambda: None)
    assert off == {'downscale': 'Downscale shader could not be written'}


def test_downscale_off_without_a_reason_fails():
    with pytest.raises(AssertionError, match='downscale does not run'):
        pc.check_chain(player(KINDS - {'downscale'}), lambda: CHAIN[:4] + CHAIN[5:], lambda: None)


def test_other_reasons_the_player_states():
    assert pc.off_reason(player(downscales=False), 'downscale') == 'the Rescale pipeline does not downscale'
    assert pc.off_reason(player(downscale_failed=True), 'downscale') == 'Downscale failed in mpv'
    stepped = player(sharpen_status='Sharpening off · too slow on this GPU')
    assert pc.off_reason(stepped, 'sharpen') == 'Sharpening off · too slow on this GPU'
    assert pc.off_reason(player(), 'sharpen') == ''


def test_a_reapply_during_the_query_is_read_again():
    p = player()
    replies = []

    def effects():
        if not replies:      # the picture is set again without Downscale while the reply is on its way
            p.active_shaders.discard('downscale')
            p.downscale_error = 'Downscale shader could not be written'
            replies.append(1)
            return list(CHAIN)
        return CHAIN[:4] + CHAIN[5:]
    settled = []
    names, off = pc.check_chain(p, effects, lambda: settled.append(1))
    assert names == CHAIN[:4] + CHAIN[5:] and off == {'downscale': 'Downscale shader could not be written'}
    assert settled == [1]


def test_a_player_that_never_settles_fails():
    p = player()

    def effects():
        p.active_shaders ^= {'chroma'}
        return list(CHAIN)
    with pytest.raises(AssertionError, match='re-applied'):
        pc.check_chain(p, effects, lambda: None, timeout=0)


def test_dither_is_never_expected():
    assert pc.expected_chain(KINDS | {'dither'}) == pc.expected_chain(KINDS)


# The check's windows and its mpv stay off the user's desktop (luxacris.offscreen). The real check's
# windows: tests/test_package_check_mpv.py.
needs_qt = pytest.mark.skipif(not conftest.QT, reason='needs PySide6')


def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@needs_qt
def test_the_checks_mpv_renders_off_screen_and_muted(monkeypatch):
    """Every mpv a player of the check starts gets --force-render and --mute after the renderer's options."""
    from luxacris import backend
    monkeypatch.setattr(backend, 'renderer_arguments', lambda *a, **k: ['--vo=gpu-next'])
    monkeypatch.setattr(backend, 'executable', lambda name: 'mpv.exe')
    keeper = pc.keep_off_desktop(qapp())
    try:
        mpv = backend.MpvBackend()
        started = []
        monkeypatch.setattr(mpv.process, 'start', lambda program, args: started.append(args))
        monkeypatch.setattr(mpv.retry, 'start', lambda *a: None)
        mpv.start(1, web=False)
    finally:
        keeper.remove()
    args = started[0]
    at = args.index('--vo=gpu-next')
    assert args[at:at + 3] == ['--vo=gpu-next', '--force-render=yes', '--mute=yes'], args


@needs_qt
def test_a_parked_window_is_off_screen_and_takes_no_focus():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QWidget
    qapp()
    window = QWidget()
    child = QWidget(window, Qt.WindowType.Window)
    offscreen.park_all(window)
    for w in (window, child):
        assert (w.x(), w.y()) == offscreen.POSITION and not offscreen.on_screen(w)
        assert w.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        assert w.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    popup = QWidget(None, Qt.WindowType.Popup)
    offscreen.park(popup)
    assert popup.windowType() == Qt.WindowType.Tool and popup.windowFlags() & Qt.WindowType.FramelessWindowHint


@needs_qt
def test_the_keeper_puts_a_window_shown_or_moved_onto_a_screen_back_off_screen():
    """The keeper's Show and Move handling, sent by hand to windows that are never shown."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QMoveEvent, QShowEvent
    from PySide6.QtWidgets import QWidget
    keeper = offscreen.Keeper(qapp())
    keeper.remove()                      # only the events sent here
    window = QWidget()
    window.move(100, 100)
    window.winId()                   # its native window, made but never shown
    assert offscreen.on_screen(window)
    keeper.eventFilter(window, QShowEvent())
    assert (window.x(), window.y()) == offscreen.POSITION and keeper.moved == 1
    assert window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert window.windowHandle().property('_q_showWithoutActivating') is True
    assert window.windowHandle().flags() & Qt.WindowType.WindowDoesNotAcceptFocus
    window.move(200, 200)
    keeper.eventFilter(window, QMoveEvent(QPoint(200, 200), QPoint(*offscreen.POSITION)))
    assert (window.x(), window.y()) == offscreen.POSITION and keeper.moved == 2
    keeper.eventFilter(window, QMoveEvent(QPoint(*offscreen.POSITION), QPoint(0, 0)))
    assert keeper.moved == 2, 'a window already off-screen stays where it is'
    inner = QWidget(window)
    inner.move(5, 5)
    keeper.eventFilter(inner, QShowEvent())
    assert (inner.x(), inner.y()) == (5, 5), 'a child widget is not a window: left alone'
    popup = QWidget(None, Qt.WindowType.Popup)
    keeper.eventFilter(popup, QShowEvent())
    assert keeper.shown == ['QWidget', 'QWidget'] and keeper.popups == ['QWidget']


@needs_qt
def test_the_keeper_puts_a_bare_qt_window_off_screen_too():
    """A QWindow of its own (no widget) gets the same Show and Move handling, sent by hand to windows never
    shown; a widget's native window is left to the widget's own events."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QMoveEvent, QShowEvent, QWindow
    from PySide6.QtWidgets import QApplication, QWidget
    keeper = offscreen.Keeper(qapp())
    keeper.remove()                      # only the events sent here
    window = QWindow()
    window.setPosition(100, 100)
    window.resize(200, 100)
    window.create()                      # its native window, made but never shown
    assert offscreen.on_screen(window)
    keeper.eventFilter(window, QShowEvent())
    assert (window.x(), window.y()) == offscreen.POSITION and keeper.moved == 1
    assert window.property('_q_showWithoutActivating') is True
    assert window.flags() & Qt.WindowType.WindowDoesNotAcceptFocus
    window.setPosition(200, 200)
    keeper.eventFilter(window, QMoveEvent(QPoint(200, 200), QPoint(*offscreen.POSITION)))
    assert (window.x(), window.y()) == offscreen.POSITION and keeper.moved == 2
    widget = QWidget()
    widget.move(100, 100)
    widget.winId()
    keeper.eventFilter(widget.windowHandle(), QShowEvent())
    assert (widget.x(), widget.y()) == (100, 100) and keeper.moved == 2, 'the widget\'s own'
    inner = QWindow(window)
    inner.setPosition(5, 5)
    keeper.eventFilter(inner, QShowEvent())
    assert (inner.x(), inner.y()) == (5, 5), 'a child window is not a top-level one: left alone'
    popup = QWindow()
    popup.setFlags(Qt.WindowType.Popup)
    keeper.eventFilter(popup, QShowEvent())
    ask = QWindow()
    ask.setTitle('Ask')
    ask.setModality(Qt.WindowModality.ApplicationModal)
    closed = []
    ask.close = lambda: closed.append('Ask')
    keeper.eventFilter(ask, QShowEvent())
    QApplication.processEvents()
    assert closed == ['Ask'], 'a modal window is closed at once'
    assert keeper.shown == ['QWindow', 'QWindow', 'QWindow'] and keeper.popups == ['QWindow']
    assert keeper.dialogs == [{'window': 'QWindow', 'title': 'Ask', 'text': ''}]
    assert not popup.flags() & Qt.WindowType.WindowDoesNotAcceptFocus


@needs_qt
def test_the_sweep_puts_a_window_made_outside_qt_off_screen_and_records_it_once(monkeypatch):
    """A window of this process or of one it started that Windows shows on a screen (Win32, outside Qt's
    events): put off-screen at every sweep, recorded once."""
    me = os.getpid()
    found = [{'hwnd': 7, 'pid': me, 'class': 'Static', 'title': 'Made outside Qt'},
             {'hwnd': 9, 'pid': 42, 'class': 'mpv', 'title': 'clip.mkv - mpv'},
             {'hwnd': 11, 'pid': 77, 'class': 'Notepad', 'title': 'not ours'}]
    moved = []
    monkeypatch.setattr(offscreen, 'family', lambda pid: {pid, 42})
    monkeypatch.setattr(offscreen, 'windows_on_screen', lambda pids: [w for w in found if w['pid'] in pids])
    monkeypatch.setattr(offscreen, 'move_off_screen', moved.append)
    keeper = offscreen.Keeper(qapp())
    keeper.remove()
    keeper.sweep()
    keeper.sweep()
    assert moved == [7, 9, 7, 9]
    assert keeper.strays == [{'class': 'Static', 'title': 'Made outside Qt', 'process': 'this'},
                             {'class': 'mpv', 'title': 'clip.mkv - mpv', 'process': 'started'}]
    assert keeper.record()['stray_windows'] == keeper.strays


def test_the_check_fails_on_a_popup_a_modal_window_or_a_window_found_at_its_last_sweep():
    def keeper(popups=(), dialogs=(), found=()):
        k = SimpleNamespace(popups=list(popups), dialogs=list(dialogs), strays=[])
        k.sweep = lambda: k.strays.extend(found)
        return k
    pc.windows_stayed_off(keeper())
    for k, words in ((keeper(popups=['QMenu']), 'popup'), (keeper(dialogs=[{'window': 'QMessageBox'}]), 'modal'),
                     (keeper(found=[{'class': 'mpv', 'title': '', 'process': 'started'}]), 'showed on a screen')):
        with pytest.raises(AssertionError, match=words):
            pc.windows_stayed_off(k)


def test_a_process_family_is_the_process_and_every_process_it_started():
    parents = {1: 0, 2: 1, 3: 2, 4: 9, 5: 5, 6: 3}
    assert offscreen.family(1, parents, start=lambda pid: 10 + pid) == {1, 2, 3, 6}
    # A process that names an id Windows gave again (the one it names ended) is older than the id's new owner:
    # not its child, nor anything it started; one whose start is unknown neither.
    assert offscreen.family(1, {**parents, 7: 1, 8: 7}, start=lambda pid: 5 if pid == 7 else 10 + pid) == {1, 2, 3, 6}
    assert offscreen.family(1, parents, start=lambda pid: None if pid == 3 else 10 + pid) == {1, 2}
    if os.name == 'nt':
        assert offscreen.processes()[os.getpid()] == os.getppid()
        assert offscreen.started(os.getppid()) <= offscreen.started(os.getpid())
        unix = offscreen.started(os.getpid()) / 1e7 - 11644473600          # 100-ns ticks since 1601
        assert 0 <= time.time() - unix < 86400, 'this process started today'
        assert os.getpid() in offscreen.family(os.getpid())
        # By default (the sweep's): the real parent, older, named as a child is none.
        assert offscreen.family(os.getpid(), {os.getppid(): os.getpid()}) == {os.getpid()}


@needs_qt
def test_the_package_checks_keeper_sweeps_while_it_is_installed(monkeypatch):
    from PySide6.QtTest import QTest
    from luxacris import backend
    calls = []
    monkeypatch.setattr(backend, 'renderer_arguments', backend.renderer_arguments)
    monkeypatch.setattr(offscreen, 'windows_on_screen', lambda pids: calls.append(set(pids)) or [])
    monkeypatch.setattr(offscreen, 'SWEEP_MS', 10)
    keeper = pc.keep_off_desktop(qapp())
    try:
        QTest.qWait(200)
        assert calls and os.getpid() in calls[0]
    finally:
        keeper.remove()
    count = len(calls)
    QTest.qWait(100)
    assert len(calls) == count, 'removed, it sweeps no more'


@needs_qt
def test_the_installed_keeper_sees_the_applications_windows():
    """Installed on the application, the keeper gets a real window's Move: making the native window of
    one placed on a screen (never shown) puts it back off-screen."""
    from PySide6.QtWidgets import QWidget
    keeper = offscreen.Keeper(qapp())
    try:
        window = QWidget()
        window.move(100, 100)
        window.winId()
        assert (window.x(), window.y()) == offscreen.POSITION and keeper.moved == 1
    finally:
        keeper.remove()
    other = QWidget()
    other.move(100, 100)
    other.winId()
    assert (other.x(), other.y()) != offscreen.POSITION, 'removed, it leaves windows alone'


def as_text(data, kwargs):
    """A child's ``data`` as subprocess.run(**kwargs) hands it over: decoded in the encoding the call names, else
    the system's (Windows' ANSI code page)."""
    import locale
    return data.decode(kwargs.get('encoding') or locale.getencoding(), kwargs.get('errors') or 'strict')


def test_the_bundle_checks_hold_only_for_an_installed_copy(tmp_path, monkeypatch):
    """check_bundle: the install folder's own mpv and no yt-dlp or Deno (the checkout holds Deno: the
    dev-tree run of the check leaves this part out)."""
    mpv = tmp_path / '.tools' / 'mpv' / 'mpv.exe'
    mpv.parent.mkdir(parents=True)
    mpv.write_bytes(b'')
    monkeypatch.setattr(pc, 'ROOT', tmp_path)
    monkeypatch.setattr(pc, 'executable', lambda name: str(mpv))
    runs = []
    output = 'mpv v0.41.0 Copyright © 2000-2026 mpv/MPlayer/mplayer2 projects\n built on'.encode()   # mpv: UTF-8
    monkeypatch.setattr(pc.subprocess, 'run', lambda command, **kw: runs.append(command) or SimpleNamespace(
        returncode=0, stdout=as_text(output, kw), stderr=''))
    report = {'runtimes': {}}
    pc.check_bundle(report)
    assert report['runtimes'] == {'mpv': 'mpv v0.41.0 Copyright © 2000-2026 mpv/MPlayer/mplayer2 projects'}
    assert runs == [[str(mpv), '--version']]
    (tmp_path / '.tools' / 'deno').mkdir()
    with pytest.raises(AssertionError, match='yt-dlp or Deno'):
        pc.check_bundle({'runtimes': {}})
    monkeypatch.setattr(pc, 'executable', lambda name: str(tmp_path.parent / 'mpv.exe'))
    with pytest.raises(AssertionError, match='not bundled'):
        pc.check_bundle({'runtimes': {}})


@pytest.mark.skipif(os.name != 'nt', reason='Windows error modes')
def test_windows_own_error_boxes_are_off_for_the_check_and_its_children():
    import ctypes
    kernel32 = ctypes.WinDLL('kernel32')
    before = pc.quiet_system_errors()
    try:
        mode = kernel32.GetErrorMode()
        assert mode & 0x8003 == 0x8003 and mode & before == before, (hex(before), hex(mode))
    finally:
        kernel32.SetErrorMode(before)


@needs_qt
def test_the_check_turns_the_error_boxes_off_before_anything_else(monkeypatch, tmp_path):
    """First, before it imports Qt or the player (a check of the order: here Qt is loaded already)."""
    import inspect
    source = inspect.getsource(pc.main)
    assert source.index('quiet_system_errors()') < source.index('import')

    class First(Exception):
        pass

    def quiet():
        raise First
    monkeypatch.setattr(pc, 'quiet_system_errors', quiet)
    monkeypatch.setattr(pc.sys, 'argv', ['luxacris-core.exe', '--package-check', str(tmp_path / 'report.json')])
    with pytest.raises(First):
        pc.main()
    assert not (tmp_path / 'report.json').exists()


@needs_qt
def test_the_check_makes_file_dialogs_qt_windows_the_keeper_sees():
    import inspect
    source = inspect.getsource(pc.main)
    assert source.index('AA_DontUseNativeDialogs') < source.index('QApplication([])')


@needs_qt
def test_the_keeper_closes_a_modal_dialog_and_records_it():
    """A message box run modally off-screen (nobody could answer it) is rejected at once and recorded; a
    window that is not modal (the guide, a QDialog shown with show()) is left open."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialog, QMessageBox
    app = qapp()
    keeper = offscreen.Keeper(app)
    try:
        box = QMessageBox(QMessageBox.Icon.Question, 'Download yt-dlp?', 'Download it now?',
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        offscreen.park(box)
        QTimer.singleShot(5000, lambda: box.done(99))      # the test's own end, should the keeper not act
        result = box.exec()
        assert result != 99 and keeper.dialogs == [
            {'window': 'QMessageBox', 'title': 'Download yt-dlp?', 'text': 'Download it now?'}], keeper.dialogs
        guide = QDialog()
        offscreen.park(guide)
        guide.show()
        app.processEvents()
        assert guide.isVisible() and len(keeper.dialogs) == 1
        guide.close()
        assert keeper.record()['dialogs'] == keeper.dialogs and keeper.record()['windows'] == keeper.shown
    finally:
        keeper.remove()


def fired(tmp_path, monkeypatch, report, keeper, folder=None):
    """Runs a Watchdog of 0.05 s to its end: -> (exit codes, the report written or None, mpv jobs ended)."""
    import json
    import threading
    from luxacris import child_jobs
    ended, codes, jobs = threading.Event(), [], []
    monkeypatch.setattr(child_jobs, 'MPV', SimpleNamespace(terminate=lambda: jobs.append('ended')))
    path = tmp_path / 'report.json'
    dog = pc.Watchdog(path, report, keeper, seconds=0.05, exit=lambda code: (codes.append(code), ended.set()))
    dog.folder = folder
    assert ended.wait(5)
    dog.timer.join(5)
    return codes, json.loads(path.read_text(encoding='utf-8')) if path.exists() else None, jobs


def test_the_watchdog_writes_the_report_and_ends_a_check_that_hangs(tmp_path, monkeypatch):
    """It ends the check's mpv, removes its temporary folder (the clip) and writes a snapshot of the report."""
    folder = tmp_path / 'luxacris-package-check-x'
    folder.mkdir()
    (folder / 'test video.y4m').write_bytes(b'YUV4MPEG2')
    keeper = SimpleNamespace(record=lambda: {'windows': ['ExtensionSetup'], 'dialogs': []})
    codes, written, jobs = fired(tmp_path, monkeypatch, {'root': 'r', 'ok': False}, keeper, str(folder))
    assert codes == [1] and jobs == ['ended'] and not folder.exists()
    assert written == {'root': 'r', 'ok': False, 'windows': ['ExtensionSetup'], 'dialogs': [],
                       'error': 'timed out after 0.05 s'}


def test_the_watchdog_waits_briefly_for_a_clip_still_held_open(tmp_path, monkeypatch):
    """A process the job ended may hold the clip a moment longer: the folder is removed once it lets go."""
    import threading
    folder = tmp_path / 'luxacris-package-check-y'
    folder.mkdir()
    held = open(folder / 'test video.y4m', 'wb')         # no delete sharing: removal fails while open
    threading.Timer(0.4, held.close).start()
    try:
        codes, _, _ = fired(tmp_path, monkeypatch, {}, SimpleNamespace(record=dict), str(folder))
    finally:
        held.close()
    assert codes == [1] and not folder.exists()


def test_the_check_puts_the_clipboard_back_over_its_last_copy_whichever_it_was():
    """A check that fails after its first or second copy still puts the user's content back: the text it
    compares is the copy made last, and nothing is put back before the first copy."""
    import inspect
    source = inspect.getsource(pc.main)
    guide = source[source.index('saved, ours = clipboard_copy'):source.index('guide.close()')]
    assert guide.index('copy_folder.click()') < guide.index("ours = str(ROOT / 'edge-extension')")
    assert guide.index('copy_address.click()') < guide.index("ours = f'{browser}://extensions'")
    assert 'if ours is not None:\n                clipboard_restore(app.clipboard(), saved, ours)' in guide


def test_the_watchdog_writes_a_short_report_when_the_snapshot_fails(tmp_path, monkeypatch):
    keeper = SimpleNamespace(record=lambda: {'windows': []})
    codes, written, _ = fired(tmp_path, monkeypatch, {'root': 'r', 'runtimes': {'mpv': object()}}, keeper)
    assert codes == [1] and written == {'root': str(pc.ROOT), 'ok': False, 'error': 'timed out after 0.05 s'}


def test_a_check_that_ends_first_stops_the_watchdog(tmp_path):
    codes = []
    dog = pc.Watchdog(tmp_path / 'report.json', {}, SimpleNamespace(record=dict), seconds=0.05,
                      exit=codes.append)
    dog.finish()
    dog.fire()                      # late: the check holds the report
    dog.timer.join(5)
    assert codes == [] and not (tmp_path / 'report.json').exists()


class Clipboard:
    """A clipboard of the test's own: the user's real one is never touched."""

    def __init__(self, data):
        self.data = data

    def mimeData(self):
        return self.data

    def setMimeData(self, data):
        self.data = data

    def clear(self):
        from PySide6.QtCore import QMimeData
        self.data = QMimeData()


def text_data(text):
    from PySide6.QtCore import QMimeData
    data = QMimeData()
    data.setText(text)
    return data


@needs_qt
def test_the_clipboard_is_put_back_as_it_was_and_kept_out_of_its_history():
    from PySide6.QtCore import QMimeData
    from PySide6.QtGui import QImage
    qapp()
    users = QMimeData()
    users.setText('the user\'s text')
    users.setHtml('<b>the user\'s text</b>')
    users.setData('application/x-their-app', b'\x00\x01')
    image = QImage(4, 4, QImage.Format.Format_ARGB32)
    image.fill(0xff336699)
    users.setImageData(image)
    clipboard = Clipboard(users)
    saved = pc.clipboard_copy(clipboard)
    clipboard.data = text_data('chrome://extensions')
    assert pc.clipboard_restore(clipboard, saved, 'chrome://extensions')
    back = clipboard.data
    assert back.text() == "the user's text" and back.html() == "<b>the user's text</b>"
    assert bytes(back.data('application/x-their-app')) == b'\x00\x01'
    assert back.imageData().pixelColor(1, 1).rgba() == image.pixelColor(1, 1).rgba()
    for name, value in pc.PRIVATE_CLIPBOARD.items():
        assert bytes(back.data(name)) == value
    assert 'application/x-qt-windows-mime;value="ExcludeClipboardContentFromMonitorProcessing"' in back.formats()
    empty = Clipboard(QMimeData())
    assert pc.clipboard_copy(empty) is None
    empty.data = text_data('chrome://extensions')
    assert pc.clipboard_restore(empty, None, 'chrome://extensions')
    assert not empty.data.text() and set(empty.data.formats()) == set(pc.PRIVATE_CLIPBOARD)


@needs_qt
def test_a_copy_the_user_made_meanwhile_stays():
    qapp()
    clipboard = Clipboard(text_data('copied by the user just now'))
    assert not pc.clipboard_restore(clipboard, text_data('older'), 'chrome://extensions')
    assert clipboard.data.text() == 'copied by the user just now'


@needs_qt
def test_the_guides_copies_carry_the_checks_extra_formats(monkeypatch):
    """ExtensionSetup.copy writes its text, and in the check the formats that keep it out of clipboard
    history (a clipboard of the test's own)."""
    from luxacris import extension_setup
    qapp()
    clipboard = Clipboard(text_data(''))
    monkeypatch.setattr(extension_setup, 'QApplication', SimpleNamespace(clipboard=lambda: clipboard))
    guide = SimpleNamespace(clipboard_formats=pc.PRIVATE_CLIPBOARD, copy_address=None,
                            setText=None)
    button = SimpleNamespace(setText=lambda text: None)
    monkeypatch.setattr(extension_setup.QTimer, 'singleShot', lambda *a: None)
    extension_setup.ExtensionSetup.copy(guide, 'edge://extensions', button)
    assert clipboard.data.text() == 'edge://extensions'
    assert {name: bytes(clipboard.data.data(name)) for name in pc.PRIVATE_CLIPBOARD} == pc.PRIVATE_CLIPBOARD
    guide.clipboard_formats = extension_setup.ExtensionSetup.clipboard_formats
    extension_setup.ExtensionSetup.copy(guide, 'chrome://extensions', button)
    assert clipboard.data.formats() == ['text/plain'], 'a user\'s copy: the text alone'


@needs_qt
def test_a_failed_checks_report_still_says_which_windows_it_showed(tmp_path):
    """The window record is written whatever happens (here the bundle part fails before any window)."""
    import json
    import subprocess
    import sys
    from pathlib import Path
    runner = ('import sys\nfrom luxacris import package_check\n'
              'def fail(report):\n    raise AssertionError("stub bundle")\n'
              'package_check.check_bundle = fail\n'
              'sys.argv = ["luxacris-core.exe", "--package-check", sys.argv[1]]\n'
              'sys.exit(package_check.main())\n')
    report = tmp_path / 'report.json'
    root = Path(__file__).resolve().parent.parent
    done = subprocess.run([sys.executable, '-c', runner, str(report)], cwd=root, timeout=120, capture_output=True,
                          text=True, env={**os.environ, 'PYTHONPATH': str(root)},
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert done.returncode == 1, done.stderr[-2000:]
    result = json.loads(report.read_text(encoding='utf-8'))
    assert result['ok'] is False and 'stub bundle' in result['error']
    assert result['windows'] == [] and result['dialogs'] == [] and result['windows_moved_back'] == 0
    assert result['stray_windows'] == []

