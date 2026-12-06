# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""WP-D shell: COM plumbing, pinned interface layouts, media controls and the jump list.

Routine tests never create a media session or touch a jump list: the feature
runs against fakes, and only in-memory COM objects (shell links, property
stores, object collections) are real. LUXACRIS_SHELL_TESTS=1 adds a real media
session and a real jump list under a throw-away AppID, both removed again.
"""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

import pytest
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from luxacris import local_queue, local_shell, prepare_screen, win_com, win_jumplist, win_smtc
from luxacris.backend import MpvBackend
from luxacris.local_library import Library
from luxacris.local_shell import MediaKeyFilter, ShellFeature, jump_links, launcher
from luxacris.win_com import GUID, HRESULT, ComObject, ComPtr
from test_local_player import load, loadfile, make_window, media, no_display_probe, qapp  # noqa: F401

K, M = Qt.Key, Qt.KeyboardModifier
WINDOWS = pytest.mark.skipif(os.name != 'nt', reason='Windows COM')
SHELL = pytest.mark.skipif(os.environ.get('LUXACRIS_SHELL_TESTS') != '1' or os.name != 'nt',
                           reason='touches the media flyout / jump list (LUXACRIS_SHELL_TESTS=1)')
NO_WINDOW = 0x08000000


# ---------------------------------------------------------------- pinned layouts

def test_parameterized_iids():
    # The button handler's IID, also computed by .NET's WinRT projection
    # (typeof(TypedEventHandler<SMTC, ButtonPressedEventArgs>).GUID).
    assert win_smtc.IID_BUTTON_HANDLER == '0557e996-7b23-5bae-aa81-ea0d671143a4'
    assert win_smtc.BUTTON_HANDLER_SIGNATURE == (
        'pinterface({9de1c534-6ae1-11e0-84e1-18a905bcc53f};'
        'rc(Windows.Media.SystemMediaTransportControls;{99fa3ff4-1742-42a6-902e-087d41f965ec});'
        'rc(Windows.Media.SystemMediaTransportControlsButtonPressedEventArgs;{b7f47116-a56f-4dc8-9e11-92031f4a87c2}))')
    # A well-known anchor: IIterable<String>.
    assert win_com.pinterface_iid('pinterface({faa585ea-6214-4217-afda-7f46de5869b3};string)') == \
        'e2fcc7c1-3bfc-5a0b-b2b0-72e769d1cb7e'


def test_smtc_layout_is_pinned():
    """From C:\\Windows\\System32\\WinMetadata\\Windows.Media.winmd (and the interop header's layout)."""
    assert (win_smtc.IID_INTEROP, win_smtc.IID_CONTROLS, win_smtc.IID_DISPLAY_UPDATER,
            win_smtc.IID_VIDEO_PROPERTIES, win_smtc.IID_BUTTON_ARGS) == (
        'ddb0472d-c911-4a1f-86d9-dc3d71a95f5a', '99fa3ff4-1742-42a6-902e-087d41f965ec',
        '8abbc53e-fa55-4ecf-ad8e-c984e5dd1550', '5609fdb1-5d2d-4872-8170-45dee5bc2f5c',
        'b7f47116-a56f-4dc8-9e11-92031f4a87c2')
    assert win_smtc.INTEROP == {'GetForWindow': 6}
    used = {name: win_smtc.CONTROLS[name] for name in (
        'put_PlaybackStatus', 'get_DisplayUpdater', 'put_IsEnabled', 'put_IsPlayEnabled', 'put_IsStopEnabled',
        'put_IsPauseEnabled', 'put_IsPreviousEnabled', 'put_IsNextEnabled', 'add_ButtonPressed',
        'remove_ButtonPressed')}
    assert used == {'put_PlaybackStatus': 7, 'get_DisplayUpdater': 8, 'put_IsEnabled': 11, 'put_IsPlayEnabled': 13,
                    'put_IsStopEnabled': 15, 'put_IsPauseEnabled': 17, 'put_IsPreviousEnabled': 25,
                    'put_IsNextEnabled': 27, 'add_ButtonPressed': 32, 'remove_ButtonPressed': 33}
    assert sorted(win_smtc.CONTROLS.values()) == list(range(6, 36))
    assert win_smtc.DISPLAY_UPDATER['put_Type'] == 7 and win_smtc.DISPLAY_UPDATER['get_VideoProperties'] == 13
    assert win_smtc.DISPLAY_UPDATER['Update'] == 17 and sorted(win_smtc.DISPLAY_UPDATER.values()) == list(range(6, 18))
    assert win_smtc.VIDEO_PROPERTIES == {'get_Title': 6, 'put_Title': 7, 'get_Subtitle': 8, 'put_Subtitle': 9}
    assert win_smtc.BUTTON_ARGS == {'get_Button': 6} and win_smtc.HANDLER_INVOKE == 3
    assert win_smtc.STATUS == {'closed': 0, 'changing': 1, 'stopped': 2, 'playing': 3, 'paused': 4}
    assert {k: win_smtc.BUTTONS[k] for k in (0, 1, 2, 6, 7)} == {0: 'play', 1: 'pause', 2: 'stop', 6: 'next',
                                                                    7: 'previous'}
    assert win_smtc.MEDIA_TYPE_VIDEO == 2


def test_jumplist_layout_is_pinned():
    """ShObjIdl_core.h / PropSys.h order (no SDK here; see win_jumplist)."""
    assert win_jumplist.DESTINATION_LIST == {
        'SetAppID': 3, 'BeginList': 4, 'AppendCategory': 5, 'AppendKnownCategory': 6, 'AddUserTasks': 7,
        'CommitList': 8, 'GetRemovedDestinations': 9, 'DeleteList': 10, 'AbortList': 11}
    assert win_jumplist.OBJECT_COLLECTION == {'GetCount': 3, 'GetAt': 4, 'AddObject': 5, 'AddFromArray': 6,
                                              'RemoveObjectAt': 7, 'Clear': 8}
    assert sorted(win_jumplist.SHELL_LINK.values()) == list(range(3, 21))
    assert (win_jumplist.SHELL_LINK['GetArguments'], win_jumplist.SHELL_LINK['SetArguments'],
            win_jumplist.SHELL_LINK['SetPath']) == (10, 11, 20)
    assert win_jumplist.PROPERTY_STORE == {'GetCount': 3, 'GetAt': 4, 'GetValue': 5, 'SetValue': 6, 'Commit': 7}
    assert (win_jumplist.CLSID_DESTINATION_LIST, win_jumplist.IID_DESTINATION_LIST, win_jumplist.IID_OBJECT_ARRAY,
            win_jumplist.IID_OBJECT_COLLECTION, win_jumplist.CLSID_OBJECT_COLLECTION, win_jumplist.IID_SHELL_LINK,
            win_jumplist.IID_PROPERTY_STORE) == (
        '77f10cf0-3db5-4966-b520-b7c54fd35ed6', '6332debf-87b5-4670-90c0-5e57b408a49e',
        '92ca9dcd-5622-4bba-a805-5e9f541bd8c9', '5632b1a4-e38a-400a-928a-d4cd63230295',
        '2d3468c1-36a7-43b6-ac24-d3f02fd9607a', '000214f9-0000-0000-c000-000000000046',
        '886d8eeb-8cf2-4446-8d02-cdba1dbdcf99')


METADATA_SCRIPT = r'''
$null = [Windows.Media.SystemMediaTransportControls,Windows.Media,ContentType=WindowsRuntime]
$null = [Windows.Foundation.TypedEventHandler`2,Windows.Foundation,ContentType=WindowsRuntime]
$asm = [Windows.Media.SystemMediaTransportControls].Assembly
foreach ($n in 'ISystemMediaTransportControls','ISystemMediaTransportControlsDisplayUpdater','IVideoDisplayProperties','ISystemMediaTransportControlsButtonPressedEventArgs') {
  $t = $asm.GetType('Windows.Media.' + $n); $i = 6
  "$n $($t.GUID) " + (($t.GetMethods() | % { "$($_.Name)=$i"; $i++ }) -join ',')
}
"handler " + [Windows.Foundation.TypedEventHandler`2].MakeGenericType([Windows.Media.SystemMediaTransportControls],[Windows.Media.SystemMediaTransportControlsButtonPressedEventArgs]).GUID
'''


@WINDOWS
def test_smtc_layout_matches_the_systems_winrt_metadata():
    """The pinned values against this Windows' own Windows.Media.winmd (read-only reflection)."""
    try:
        out = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', METADATA_SCRIPT],
                             capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip('Windows PowerShell unavailable')
    lines = dict(line.split(' ', 1) for line in out.splitlines() if ' ' in line)
    if 'handler' not in lines:
        pytest.skip('WinRT metadata unavailable: ' + out[-200:])
    assert lines['handler'].strip() == win_smtc.IID_BUTTON_HANDLER
    for name, iid, table in (('ISystemMediaTransportControls', win_smtc.IID_CONTROLS, win_smtc.CONTROLS),
                             ('ISystemMediaTransportControlsDisplayUpdater', win_smtc.IID_DISPLAY_UPDATER,
                              win_smtc.DISPLAY_UPDATER),
                             ('IVideoDisplayProperties', win_smtc.IID_VIDEO_PROPERTIES, win_smtc.VIDEO_PROPERTIES),
                             ('ISystemMediaTransportControlsButtonPressedEventArgs', win_smtc.IID_BUTTON_ARGS,
                              win_smtc.BUTTON_ARGS)):
        found_iid, methods = lines[name].split(' ', 1)
        assert found_iid == iid
        slots = dict(item.split('=') for item in methods.strip().split(','))
        assert {k: int(v) for k, v in slots.items() if k in table} == table


# ---------------------------------------------------------------- in-memory COM (harmless)

@WINDOWS
def test_shell_link_property_store_and_collection_round_trip(tmp_path):
    win_com.co_initialize()
    link = win_jumplist.Link(sys.executable, '-m luxacris --local "C:\\A Show\\Ep 1.mkv"', 'Ep 1.mkv',
                             'C:\\A Show\\Ep 1.mkv', sys.executable, 0, str(tmp_path))
    with win_jumplist.make_link(link) as shell_link:
        target, arguments, description, workdir, icon = win_jumplist.read_link(shell_link)
        assert os.path.samefile(target, sys.executable) and arguments == link.arguments
        assert description == link.description and os.path.samefile(workdir, tmp_path)
        assert icon == (sys.executable, 0)
        with shell_link.query(win_jumplist.IID_PROPERTY_STORE) as store:
            assert win_jumplist.get_property(store, win_jumplist.PKEY_TITLE) == 'Ep 1.mkv'
            count = ctypes.c_uint()
            store.call(win_jumplist.PROPERTY_STORE['GetCount'], (ctypes.POINTER(ctypes.c_uint),), ctypes.byref(count))
            assert count.value >= 1
    with win_jumplist.collection([link, link]) as objects:
        assert win_jumplist.count(objects) == 2
        assert [found[1] for found in win_jumplist.links_in(objects)] == [link.arguments] * 2
        objects.call(win_jumplist.OBJECT_COLLECTION['RemoveObjectAt'], (ctypes.c_uint,), 0)
        assert win_jumplist.count(objects) == 1
        objects.call(win_jumplist.OBJECT_COLLECTION['Clear'], ())
        assert win_jumplist.count(objects) == 0
    assert win_jumplist.argument_path(link.arguments) == 'C:\\A Show\\Ep 1.mkv'
    assert win_jumplist.argument_path('--open-dialog') is None


@WINDOWS
def test_system_classes_accept_the_pinned_iids():
    """Creating the destination list object or the interop factory changes nothing;
    QueryInterface succeeding confirms the IIDs. No list is begun, no window used."""
    win_com.co_initialize()
    with win_com.co_create(win_jumplist.CLSID_DESTINATION_LIST, win_jumplist.IID_DESTINATION_LIST) as destinations:
        assert destinations
    with win_com.activation_factory(win_smtc.CLASS, win_smtc.IID_INTEROP) as interop:
        assert interop
    with pytest.raises(win_com.ComError):
        win_com.activation_factory(win_smtc.CLASS, '00000000-0000-0000-0000-0000000000ff')


@WINDOWS
def test_hstrings_and_variants():
    with win_com.HString('Ep 1 · 🎬') as text:
        assert win_com.hstring_text(text.handle) == 'Ep 1 · 🎬'
    assert win_com.bool_variant(True).value == 0xFFFF and win_com.bool_variant(False).value is None
    assert ctypes.sizeof(win_com.PROPVARIANT) == (24 if ctypes.sizeof(ctypes.c_void_p) == 8 else 16)
    assert str(GUID.of(win_smtc.IID_CONTROLS)) == win_smtc.IID_CONTROLS


# ---------------------------------------------------------------- objects implemented in Python

def call(pointer, slot, argtypes, *args, restype=HRESULT):
    return ComPtr(pointer).method(slot, *argtypes, restype=restype)(pointer, *args)


def inspectable(methods, iids=()):
    """A fake WinRT object: IInspectable stubs (3-5), then ``methods`` from slot 6."""
    stubs = [(HRESULT, (), lambda: 0)] * 3
    return ComObject(iids, stubs + list(methods))


def test_com_object_reference_counting_and_query():
    seen = []
    handler = ComObject([win_smtc.IID_BUTTON_HANDLER],
                        [(HRESULT, (ctypes.c_void_p, ctypes.c_void_p), lambda sender, args: seen.append(args))])
    pointer = handler.pointer
    out = ctypes.c_void_p()
    for iid in (win_smtc.IID_BUTTON_HANDLER, '00000000-0000-0000-c000-000000000046', win_com.IID_IAGILE):
        guid = GUID.of(iid) if isinstance(iid, str) else iid
        assert call(pointer, 0, (ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)), ctypes.byref(guid),
                    ctypes.byref(out)) == 0
        assert out.value == pointer.value
    assert handler.count == 4
    marshal = GUID.of('00000003-0000-0000-c000-000000000046')  # IMarshal: not offered
    assert call(pointer, 0, (ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)), ctypes.byref(marshal),
                ctypes.byref(out)) == win_com.E_NOINTERFACE and not out.value
    for expected in (3, 2, 1):
        assert call(pointer, 2, (), restype=ctypes.c_ulong) == expected
    assert call(pointer, win_smtc.HANDLER_INVOKE, (ctypes.c_void_p, ctypes.c_void_p), None, 1234) == 0
    assert seen == [1234]
    assert handler in win_com._LIVE
    handler.release()
    assert handler not in win_com._LIVE


def test_com_callbacks_never_raise_into_native_code(caplog):
    broken = ComObject([], [(HRESULT, (), lambda: 1 / 0)])
    assert call(broken.pointer, 3, ()) == win_com.E_FAIL
    assert 'COM callback failed' in caplog.text
    broken.release()


class FakeSession:
    """Fake SMTC COM objects recording what MediaControls sets."""

    def __init__(self):
        self.calls = []
        self.handler = None
        self.video = inspectable([
            (HRESULT, (), lambda: 0),
            (HRESULT, (ctypes.c_void_p,), lambda h: self.calls.append(('title', win_com.hstring_text(h)))),
            (HRESULT, (), lambda: 0),
            (HRESULT, (ctypes.c_void_p,), lambda h: self.calls.append(('subtitle', win_com.hstring_text(h))))])
        updater = [(HRESULT, (), lambda: 0)] * 12
        updater[1] = (HRESULT, (ctypes.c_int,), lambda kind: self.calls.append(('type', kind)))
        updater[7] = (HRESULT, (ctypes.POINTER(ctypes.c_void_p),), self._video)
        updater[11] = (HRESULT, (), lambda: self.calls.append(('update',)))
        self.updater = inspectable(updater)
        controls = [(HRESULT, (), lambda: 0)] * 30
        for name, slot in win_smtc.CONTROLS.items():
            if name.startswith('put_Is'):
                controls[slot - 6] = (HRESULT, (ctypes.c_bool,), lambda v, n=name[6:]: self.calls.append((n, v)))
        controls[1] = (HRESULT, (ctypes.c_int,), lambda status: self.calls.append(('status', status)))
        controls[2] = (HRESULT, (ctypes.POINTER(ctypes.c_void_p),), self._updater)
        controls[26] = (HRESULT, (ctypes.c_void_p, ctypes.POINTER(ctypes.c_int64)), self._add)
        controls[27] = (HRESULT, (ctypes.c_int64,), lambda token: self.calls.append(('remove', token)))
        self.controls = inspectable(controls, [win_smtc.IID_CONTROLS])
        self.interop = inspectable([(HRESULT, (ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)),
                                     self._get_for_window)])
        self.args = inspectable([(HRESULT, (ctypes.POINTER(ctypes.c_int),), self._button)])
        self.button = 6

    def _give(self, obj, out):
        obj._add_ref(None)
        out[0] = obj.pointer.value

    def _get_for_window(self, hwnd, iid, out):
        self.calls.append(('window', hwnd, str(iid.contents)))
        self._give(self.controls, out)

    def _updater(self, out):
        self._give(self.updater, out)

    def _video(self, out):
        self._give(self.video, out)

    def _add(self, handler, token):
        self.handler = handler
        ComPtr.method_of(ctypes.c_void_p(handler), 1)(ctypes.c_void_p(handler))  # AddRef, as WinRT does
        token[0] = 77

    def _button(self, out):
        out[0] = self.button

    def press(self, button):
        self.button = button
        return call(ctypes.c_void_p(self.handler), win_smtc.HANDLER_INVOKE, (ctypes.c_void_p, ctypes.c_void_p),
                    self.controls.pointer, self.args.pointer)


@WINDOWS
def test_media_controls_drive_the_session_through_its_vtables(monkeypatch):
    qapp()
    session = FakeSession()
    monkeypatch.setattr(win_smtc, 'activation_factory', lambda name, iid: (
        session.interop._add_ref(None), ComPtr(session.interop.pointer))[1])
    controls = win_smtc.MediaControls(0x1234)
    pressed = []
    controls.buttonPressed.connect(pressed.append)
    try:
        assert session.calls[0] == ('window', 0x1234, win_smtc.IID_CONTROLS)
        assert ('PlayEnabled', True) in session.calls and ('StopEnabled', False) in session.calls
        assert controls.token == 77
        session.calls.clear()
        controls.set_enabled(True)
        controls.set_title('Ep 1', 'Show · Season 1')
        controls.set_status('paused')
        controls.set_buttons(False, True)
        assert session.calls == [('Enabled', True), ('type', 2), ('title', 'Ep 1'), ('subtitle', 'Show · Season 1'),
                                 ('update',), ('status', 4), ('PreviousEnabled', False), ('NextEnabled', True)]
        assert session.press(6) == 0 and session.press(1) == 0
        assert pressed == ['next', 'pause']
        session.calls.clear()
    finally:
        controls.close()
    assert session.calls == [('Enabled', False), ('remove', 77)]
    assert controls.handler is None and not controls.controls
    controls.close()  # idempotent


# ---------------------------------------------------------------- the feature

class FakeControls(QObject):
    buttonPressed = Signal(str)

    def __init__(self, hwnd):
        super().__init__()
        self.hwnd = hwnd
        self.calls = []

    def __getattr__(self, name):
        if name.startswith('set_') or name == 'close':
            return lambda *args: self.calls.append((name, *args))
        raise AttributeError(name)


@pytest.fixture
def smtc(monkeypatch):
    made = []
    monkeypatch.setattr(local_shell, 'SMTC_ENABLED', True)
    monkeypatch.setattr(local_shell, 'media_controls', lambda hwnd: made.append(FakeControls(hwnd)) or made[-1])
    return made


def wait(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(10)
    return condition()


def shell_of(window):
    return next(f for f in window.features if isinstance(f, ShellFeature))


def test_mpv_never_registers_its_own_media_session(tmp_path, monkeypatch):
    started = []
    window, fake = make_window(tmp_path, monkeypatch, connect=False)
    monkeypatch.setattr(MpvBackend, 'start', lambda self, *a, **k: started.append(k))
    try:
        window._start_backend()
        assert '--media-controls=no' in started[-1]['extra']
    finally:
        window.close()


def test_checked_settings_disable_the_local_media_session(tmp_path, monkeypatch, media, smtc):
    monkeypatch.setenv('LUXACRIS_TEST_SETTINGS_DIR', str(tmp_path))
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, media[1]['Ep 1.mkv'])
        assert not smtc
    finally:
        window.close()


def test_media_session_follows_the_open_file(tmp_path, monkeypatch, media, smtc):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        assert smtc == []  # created with the first file, not at startup
        load(window, fake, files['Ep 1.mkv'])
        (controls,) = smtc
        assert controls.hwnd == int(window.winId())
        assert controls.calls == [('set_enabled', True), ('set_title', 'Ep 1', 'Show'), ('set_status', 'playing'),
                                  ('set_buttons', False, True)]
        controls.calls.clear()
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        assert controls.calls == [('set_status', 'paused')]
        fake.clear()
        controls.buttonPressed.emit('play')
        assert ('set_property', 'pause', False) in fake.calls
        controls.buttonPressed.emit('stop')  # not offered; ignored
        controls.buttonPressed.emit('next')
        assert loadfile(fake)[1] == str(files['Ep 2.mkv'].resolve())
        load(window, fake, files['Ep 2.mkv'], open=False)
        assert controls.calls[-1] == ('set_buttons', True, True)
        controls.calls.clear()
        window.close_file()
        assert controls.calls == [('set_status', 'closed'), ('set_enabled', False)]
        controls.buttonPressed.emit('next')  # home page: nothing to do
    finally:
        window.close()
    assert controls.calls[-1] == ('close',)
    assert shell_of(window).key_filter is None


@pytest.mark.parametrize('previous_video', [False, True])
def test_calibration_has_no_media_session(tmp_path, monkeypatch, media, smtc, jumplist, previous_video):
    _, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        if previous_video:
            load(window, fake, files['Ep 1.mkv'])
            window.close_file()
            (controls,) = smtc
            assert controls.calls[-2:] == [('set_status', 'closed'), ('set_enabled', False)]
            controls.calls.clear()

        window.calibrate(prepare_screen.CALIBRATIONS[0], lambda ok: None)
        window._event({'event': 'file-loaded'})
        assert window.loaded
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        window._event({'event': 'property-change', 'name': 'media-title', 'data': 'Calibration'})
        window.save_timer.timeout.emit()
        if previous_video:
            fake.clear()
            controls.buttonPressed.emit('pause')
            assert fake.calls == []
        assert [c.calls for c in smtc] == ([[]] if previous_video else [])
        assert all(window.key_action(key, M.NoModifier) is None for key in (*local_shell.KEY_KINDS, K.Key_K))
        assert window.key_action(K.Key_1, M.AltModifier) is None

        window.end_calibration(True)
        load(window, fake, files['Ep 2.mkv'])
        (controls,) = smtc
        assert controls.calls[-4:] == [('set_enabled', True), ('set_title', 'Ep 2', 'Show'),
                                      ('set_status', 'playing'), ('set_buttons', True, True)]
        fake.clear()
        controls.buttonPressed.emit('pause')
        assert ('set_property', 'pause', True) in fake.calls
    finally:
        window.close()


def test_media_buttons_follow_the_queue_and_seasons(tmp_path, monkeypatch, media, smtc):
    folder, files = media
    film = tmp_path / 'Films' / 'Film.mkv'
    film.parent.mkdir()
    film.write_bytes(b'x' * 100)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, film)
        (controls,) = smtc
        assert controls.calls[-1] == ('set_buttons', False, False)
        controls.calls.clear()
        queue = next(f for f in window.features if isinstance(f, local_queue.QueueFeature))
        queue.add([str(files['Ep 2.mkv'])])        # Ctrl+Shift+O: ⏭ becomes available
        assert ('set_buttons', False, True) in controls.calls
        controls.calls.clear()
        queue.set_seasons(False)                    # the Seasons switch updates the buttons too
        assert controls.calls and controls.calls[-1][0] == 'set_buttons'
    finally:
        window.close()


def test_a_media_key_seen_twice_acts_once(tmp_path, monkeypatch, media, smtc):
    folder, files = media
    now = [10.0]
    monkeypatch.setattr(local_shell, 'clock', lambda: now[0])
    window, fake = make_window(tmp_path, monkeypatch)
    monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: window))
    try:
        load(window, fake, files['Ep 1.mkv'])
        shell = shell_of(window)
        key_filter = shell.key_filter
        assert isinstance(key_filter, MediaKeyFilter)
        (controls,) = smtc

        def key(code, stamp):
            event = QKeyEvent(QEvent.Type.KeyPress, code, M.NoModifier)
            event.setTimestamp(stamp)
            return key_filter.eventFilter(window, event)

        fake.clear()
        controls.buttonPressed.emit('next')               # SMTC first ...
        assert loadfile(fake)[1] == str(files['Ep 2.mkv'].resolve())
        now[0] += 0.1
        assert key(K.Key_MediaNext, 1) is True            # ... the same key from Qt is dropped
        now[0] += 1
        assert key(K.Key_MediaNext, 2) is False           # a later press is a new press
        assert key(K.Key_MediaNext, 2) is False           # (the same event, propagating, counts once)
        now[0] += 0.1
        fake.clear()
        controls.buttonPressed.emit('next')               # Qt first: SMTC's copy is dropped
        assert loadfile(fake) is None
        now[0] += 0.1
        controls.buttonPressed.emit('pause')              # play/pause/toggle are one kind
        now[0] += 0.05
        assert key(K.Key_MediaTogglePlayPause, 3) is True
        assert key(K.Key_A, 4) is False                   # other keys pass untouched
        # The open gear menu as the active window: its key copy is still the same press.
        monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: window.settings_menu))
        now[0] += 1
        controls.buttonPressed.emit('pause')
        now[0] += 0.05
        assert key(K.Key_MediaTogglePlayPause, 6) is True
        monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: None))
        now[0] += 0.01
        controls.buttonPressed.emit('previous')
        assert key(K.Key_MediaPrevious, 5) is False       # not our active window: Qt's business
    finally:
        window.close()


def test_media_controls_failure_is_quiet(tmp_path, monkeypatch, media, caplog):
    folder, files = media
    monkeypatch.setattr(local_shell, 'SMTC_ENABLED', True)
    attempts = []

    def broken(hwnd):
        attempts.append(hwnd)
        raise win_com.ComError(-2147221164, 'GetForWindow')
    monkeypatch.setattr(local_shell, 'media_controls', broken)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        load(window, fake, files['Ep 2.mkv'])
        assert len(attempts) == 1 and 'media controls unavailable' in caplog.text
        assert loadfile(fake)[1] == str(files['Ep 2.mkv'].resolve())
    finally:
        window.close()


def test_launcher_targets():
    target, lead, workdir, icon = launcher()
    assert Path(target).name.lower() in ('pythonw.exe', 'python.exe', 'python', 'pythonw')
    assert lead == '-m luxacris --local' and (Path(workdir) / 'luxacris' / 'local_shell.py').is_file()
    assert icon == str(Path(workdir) / 'luxacris' / 'assets' / 'breakout.ico')


def test_launcher_in_an_installed_copy(tmp_path, monkeypatch):
    core = tmp_path / 'luxacris-core.exe'
    core.write_bytes(b'')
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(core))
    assert launcher() == (str(core), '--local', str(tmp_path), str(core))
    (tmp_path / 'LuxAcris.exe').write_bytes(b'')
    local = str(tmp_path / 'LuxAcris.exe')
    assert launcher() == (local, '', str(tmp_path), local)
    items, tasks = jump_links([])
    assert items == [] and tasks[0].arguments == '--open-dialog' and tasks[0].title == 'Open a video…'


@pytest.fixture
def jumplist(monkeypatch):
    commits = []
    gone = []
    monkeypatch.setattr(local_shell, 'JUMPLIST_ENABLED', True)

    def commit(app_id, items, tasks):
        commits.append((app_id, items, tasks))
        removed, gone[:] = list(gone), []
        return removed
    monkeypatch.setattr(local_shell, 'commit_jumplist', commit)
    return commits, gone


def test_jump_list_continue_watching(tmp_path, monkeypatch, media, jumplist):
    folder, files = media
    commits, gone = jumplist
    clock = iter(range(100, 200))
    library = Library(tmp_path / 'library.json', clock=lambda: next(clock))
    for name in ('Ep 1.mkv', 'Ep 2.mkv', 'Ep 10.mkv'):
        library.record(files[name], 600, 3000)
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    shell = shell_of(window)
    try:
        assert shell.jump_timer.isActive() and shell.jump_timer.interval() == 5000 and not commits
        shell.update_jumplist()
        app_id, items, tasks = commits[-1]
        assert app_id == local_shell.APP_ID and app_id.startswith('LuxAcris.Test.')  # never the player's own list
        assert [i.title for i in items] == ['Ep 10.mkv', 'Ep 2.mkv', 'Ep 1.mkv']
        assert items[0].arguments == f'-m luxacris --local "{files["Ep 10.mkv"]}"'
        assert items[0].description == str(files['Ep 10.mkv']) and tasks[0].arguments.endswith('--open-dialog')
        shell.update_jumplist()
        assert len(commits) == 1  # nothing changed: not rebuilt

        # The user removed Ep 2 from the jump list: it is rebuilt without it, and it stays out.
        gone.append(items[1].arguments)
        library.record(files['Ep 1.mkv'], 700, 3000)
        shell.update_jumplist()
        assert [i.title for i in commits[-1][1]] == ['Ep 1.mkv', 'Ep 10.mkv']
        assert len(commits) == 3
        stored = json.loads(window.settings.value('shell/removed'))
        assert list(stored) == [library.key(files['Ep 2.mkv'])]
        # Played again: offered again, and its record is done.
        library.record(files['Ep 2.mkv'], 800, 3000)
        shell.update_jumplist()
        assert [i.title for i in commits[-1][1]] == ['Ep 2.mkv', 'Ep 1.mkv', 'Ep 10.mkv']
        assert json.loads(window.settings.value('shell/removed')) == {}

        # The home page changing (e.g. Remove) schedules a rebuild; closing commits a pending one.
        shell.jump_timer.stop()
        window.home.remove(str(files['Ep 10.mkv']))
        assert shell.jump_timer.isActive()
        count = len(commits)
    finally:
        window.close()
    assert len(commits) == count + 1 and [i.title for i in commits[-1][1]] == ['Ep 2.mkv', 'Ep 1.mkv']


def test_a_link_removed_again_or_forgotten_keeps_no_record(tmp_path, monkeypatch, media, jumplist):
    folder, files = media
    commits, gone = jumplist
    clock = iter(range(100, 200))
    library = Library(tmp_path / 'library.json', clock=lambda: next(clock))
    for name in ('Ep 1.mkv', 'Ep 2.mkv', 'Ep 10.mkv'):
        library.record(files[name], 600, 3000)
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    shell = shell_of(window)
    ep2 = library.key(files['Ep 2.mkv'])
    try:
        shell.update_jumplist()
        # Removed, played again, removed again: each time the list is rebuilt without it at once.
        for position in (700, 800):
            gone.append(next(i.arguments for i in commits[-1][1] if i.title == 'Ep 2.mkv'))
            library.record(files['Ep 1.mkv'], position, 3000)     # Windows says so at the next commit
            shell.update_jumplist()
            assert [i.title for i in commits[-1][1]] == ['Ep 1.mkv', 'Ep 10.mkv']
            library.record(files['Ep 2.mkv'], position, 3000)
            shell.update_jumplist()
            assert [i.title for i in commits[-1][1]][0] == 'Ep 2.mkv'
        # A record of a link the library no longer knows is dropped.
        shell.removed[ep2] = 1.0
        library.forget(files['Ep 2.mkv'])
        shell.jump_entries()
        assert ep2 not in shell.removed and ep2 not in json.loads(window.settings.value('shell/removed'))
    finally:
        window.close()


def test_jump_list_gets_a_new_file_after_its_first_save_and_on_close(tmp_path, monkeypatch, media, jumplist):
    folder, files = media
    commits, gone = jumplist
    window, fake = make_window(tmp_path, monkeypatch)
    shell = shell_of(window)
    try:
        load(window, fake, files['Ep 1.mkv'], duration=3000)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        shell.update_jumplist()                      # file_loaded's rebuild: Ep 1 is not saved yet
        assert commits == [] or commits[-1][1] == []
        window.save_timer.start(1)                   # the periodic save (30 s in)
        assert wait(lambda: shell.jump_timer.isActive())
        window.save_timer.stop()
        shell.update_jumplist()
        assert [i.title for i in commits[-1][1]] == ['Ep 1.mkv']
        window.save_timer.start(1)                   # later saves do not reschedule
        QTest.qWait(30)
        window.save_timer.stop()
        assert not shell.jump_timer.isActive()
        # Ep 2 is closed with the window before any save: still committed.
        load(window, fake, files['Ep 2.mkv'], duration=3000)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 200.0})
        assert window.library.entry(files['Ep 2.mkv']) is None
    finally:
        window.close()
    assert [i.title for i in commits[-1][1]] == ['Ep 2.mkv', 'Ep 1.mkv']


def test_jump_list_keeps_removed_items_across_restarts_and_survives_errors(tmp_path, monkeypatch, media, jumplist,
                                                                           caplog):
    folder, files = media
    commits, gone = jumplist
    library = Library(tmp_path / 'library.json')
    entry = library.record(files['Ep 1.mkv'], 600, 3000)
    library.record(files['Ep 2.mkv'], 600, 3000)
    settings = {'shell/removed': json.dumps({library.key(files['Ep 1.mkv']): entry.updated})}
    window, fake = make_window(tmp_path, monkeypatch, settings, library)
    shell = shell_of(window)
    try:
        shell.update_jumplist()
        assert [i.title for i in commits[-1][1]] == ['Ep 2.mkv']

        def failing(*args):
            raise win_com.ComError(-2147024891, 'BeginList')
        monkeypatch.setattr(local_shell, 'commit_jumplist', failing)
        library.record(files['Ep 10.mkv'], 600, 3000)
        shell.update_jumplist()
        assert shell.jump_failed and 'jump list unavailable' in caplog.text
        shell.schedule_jumplist()
        assert not shell.jump_timer.isActive()
    finally:
        window.close()


def test_nothing_reaches_the_shell_while_disabled(tmp_path, monkeypatch, media):
    folder, files = media
    monkeypatch.setattr(local_shell, 'media_controls', lambda hwnd: pytest.fail('media session created'))
    monkeypatch.setattr(local_shell, 'commit_jumplist', lambda *a: pytest.fail('jump list written'))
    assert not local_shell.SMTC_ENABLED and not local_shell.JUMPLIST_ENABLED  # also with LUXACRIS_SHELL_TESTS=1
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        shell = shell_of(window)
        shell.update_jumplist()
        assert shell.jump_timer is None and shell.controls is None and shell.key_filter is None
    finally:
        window.close()


# ---------------------------------------------------------------- real shell (opt-in)

def foreground():
    return ctypes.windll.user32.GetForegroundWindow()


@SHELL
def test_real_jump_list_under_a_throw_away_app_id(tmp_path):
    app_id = f'LuxAcris.Test.{uuid.uuid4().hex[:12]}'
    folder = Path(os.environ['APPDATA']) / 'Microsoft' / 'Windows' / 'Recent' / 'CustomDestinations'
    before = set(folder.glob('*')) if folder.is_dir() else set()
    video = tmp_path / 'Ep 1.mkv'
    video.write_bytes(b'x')
    target, lead, workdir, icon = launcher()
    items = [win_jumplist.Link(target, f'{lead} "{video}"', video.name, str(video), icon, 0, workdir)]
    tasks = [win_jumplist.Link(target, f'{lead} --open-dialog', 'Open a video…', '', icon, 0, workdir)]
    window = foreground()
    try:
        assert win_jumplist.commit(app_id, 'Continue watching', items, tasks) == []
        assert win_jumplist.commit(app_id, 'Continue watching', items, tasks) == []
    finally:
        win_jumplist.delete(app_id)
    assert foreground() == window
    after = set(folder.glob('*')) if folder.is_dir() else set()
    assert not after - before, after - before  # DeleteList removed the throw-away list's file


def set_window_app_id(hwnd, app_id):
    """Per-window AUMID (PKEY_AppUserModel_ID) so a test session never uses the player's."""
    shell32 = ctypes.windll.shell32
    store = ctypes.c_void_p()
    win_com.check(shell32.SHGetPropertyStoreForWindow(ctypes.c_void_p(hwnd),
                                                      ctypes.byref(GUID.of(win_jumplist.IID_PROPERTY_STORE)),
                                                      ctypes.byref(store)), 'SHGetPropertyStoreForWindow')
    key = ('9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3', 5)
    with ComPtr(store) as properties:
        if app_id is None:
            variant = win_com.PROPVARIANT()  # VT_EMPTY clears it
            properties.call(win_jumplist.PROPERTY_STORE['SetValue'],
                            (ctypes.POINTER(win_com.PROPERTYKEY), ctypes.POINTER(win_com.PROPVARIANT)),
                            ctypes.byref(win_com.PROPERTYKEY.of(*key)), ctypes.byref(variant))
        else:
            win_jumplist.set_property(properties, key, app_id)
        properties.call(win_jumplist.PROPERTY_STORE['Commit'], ())


@SHELL
def test_real_media_session_on_an_offscreen_window():
    from conftest import background_window
    qapp()
    widget = QWidget()
    widget.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
    background_window(widget)
    widget.show()
    hwnd = int(widget.winId())
    window = foreground()
    set_window_app_id(hwnd, f'LuxAcris.Test.{uuid.uuid4().hex[:12]}')
    controls = win_smtc.MediaControls(hwnd)
    try:
        controls.set_enabled(True)
        controls.set_title('Shell test', 'off-screen')
        controls.set_status('paused')
        controls.set_buttons(False, True)
        QApplication.processEvents()
    finally:
        controls.close()
        set_window_app_id(hwnd, None)
        widget.close()
        widget.deleteLater()
        QApplication.processEvents()
    assert foreground() == window
