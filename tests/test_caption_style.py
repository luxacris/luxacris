# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Windows' caption style for the browser's subtitles on a processed page (luxacris/caption_style.py): the browser
connection answers the extension's request itself, from the values Windows gives; no test reads the user's settings
(a stand-in reads them)."""
import sys

import pytest

from luxacris import browser_bridge, browser_protocol, caption_style, native_host

THEME = {'fontColor': 1, 'fontOpacity': 1, 'fontSize': 2, 'fontStyle': 4, 'fontEffect': 1, 'backgroundColor': 2,
         'backgroundOpacity': 2, 'regionColor': 2, 'regionOpacity': 4}


@pytest.fixture
def no_player(monkeypatch):
    """The host may not reach the player for this request: a relay fails the test."""
    def request(*_, **__):
        raise AssertionError('relayed to the player')
    monkeypatch.setattr(browser_bridge, 'request', request)


def test_the_host_answers_the_caption_style_itself(monkeypatch, no_player):
    monkeypatch.setattr(caption_style, 'reading', lambda: dict(THEME))
    assert native_host.dispatch({'action': 'captionStyle', 'video': 'x', 'page': 'audio'}) == {'ok': True, 'values': THEME}
    # No reading (not Windows, the API refused): no style, which keeps the page's processing off with its reason.
    monkeypatch.setattr(caption_style, 'reading', lambda: None)
    assert native_host.dispatch({'action': 'captionStyle'}) == {'ok': False}


def test_the_request_carries_nothing_but_its_action():
    assert browser_protocol.validate({'action': 'captionStyle', 'value': 'x', 'url': 'https://a.example/'}) == {
        'action': 'captionStyle'}


def test_no_reading_off_windows_or_where_windows_refuses(monkeypatch):
    monkeypatch.setattr(caption_style.sys, 'platform', 'linux')
    assert caption_style.reading() is None
    monkeypatch.setattr(caption_style.sys, 'platform', 'win32')
    calls = []

    class Refusing:
        """Windows' runtime as a stand-in: started, the class's statics refused."""
        def __getattr__(self, name):
            def call(*_):
                calls.append(name)
                return -2147221164 if name == 'RoGetActivationFactory' else 0      # REGDB_E_CLASSNOTREG
            return call
    monkeypatch.setattr(caption_style.ctypes, 'WinDLL', lambda name: Refusing())
    assert caption_style.reading() is None
    assert calls == ['RoInitialize', 'WindowsCreateString', 'RoGetActivationFactory', 'WindowsDeleteString',
                     'RoUninitialize']


# IClosedCaptionPropertiesStatics as Windows' SDK declares it (windows.media.closedcaptioning.h), its getters after
# IUnknown's three methods and IInspectable's three; the Computed ones give a colour structure, which no reading asks for.
INTERFACE = ['FontColor', 'ComputedFontColor', 'FontOpacity', 'FontSize', 'FontStyle', 'FontEffect', 'BackgroundColor',
             'ComputedBackgroundColor', 'BackgroundOpacity', 'RegionColor', 'ComputedRegionColor', 'RegionOpacity']


def _windows(monkeypatch, failing=None):
    """Windows' runtime as a stand-in whose statics give each getter's own value (7 + its place in INTERFACE), and
    refuse `failing`'s; returns the calls made (a getter's by its name, on the object it was called on) and the values
    Windows gives."""
    import ctypes
    monkeypatch.setattr(caption_style.sys, 'platform', 'win32')
    calls, given = [], {}
    getter_type = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int32))
    release_type = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)

    def getter(name, value):
        def get(this, out):
            calls.append(name if this == ctypes.addressof(statics) else 'elsewhere')
            out[0] = value
            return -2147467259 if name == failing else 0       # E_FAIL
        return getter_type(get)
    functions = [None] * 6
    for place, name in enumerate(INTERFACE):
        functions.append(getter(name, 7 + place))
        given[name[0].lower() + name[1:]] = 7 + place
    functions[2] = release_type(lambda this: calls.append('Release') or 0)
    table = (ctypes.c_void_p * len(functions))(*[ctypes.cast(f, ctypes.c_void_p) if f else None for f in functions])
    statics = ctypes.c_void_p(ctypes.addressof(table))      # the object: its first word, the table of its methods

    class Runtime:
        def __getattr__(self, name):
            def call(*args):
                calls.append(name)
                if name == 'RoGetActivationFactory':
                    args[2]._obj.value = ctypes.addressof(statics)
                return 0
            return call
    runtime = Runtime()
    runtime.kept = table, statics, functions        # alive while the stand-in is
    monkeypatch.setattr(caption_style.ctypes, 'WinDLL', lambda name: runtime)
    return calls, given


@pytest.mark.skipif(sys.platform != 'win32', reason="Windows' runtime calls")
def test_a_reading_takes_each_value_from_its_own_getter(monkeypatch):
    calls, given = _windows(monkeypatch)
    values = caption_style.reading()
    # No Computed getter read: it gives a colour structure, not a number.
    assert values == {field: value for field, value in given.items() if not field.startswith('computed')}
    assert len(set(values.values())) == len(values) == 9
    assert 'elsewhere' not in calls
    assert calls[:3] == ['RoInitialize', 'WindowsCreateString', 'RoGetActivationFactory']
    assert calls[-2:] == ['Release', 'RoUninitialize']


@pytest.mark.skipif(sys.platform != 'win32', reason="Windows' runtime calls")
def test_a_getter_refused_gives_no_reading_and_releases_the_statics(monkeypatch):
    calls, _ = _windows(monkeypatch, failing='FontStyle')
    assert caption_style.reading() is None
    assert calls[-3:] == ['FontStyle', 'Release', 'RoUninitialize']
