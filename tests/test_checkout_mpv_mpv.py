# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The player started from a source checkout with LUXACRIS_MPV unset runs the checkout's own mpv build
(.tools/mpv-patched, luxacris.config.checkout_mpv) on the real GPU, and says so. Run with LUXACRIS_INTEGRATION=1
on Windows. The window is shown off-screen without activation (conftest), mpv is muted."""
import ctypes
import os
from pathlib import Path
import time

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from luxacris import config, mpv_build
from luxacris.app import PlayerWindow
from test_player import make_clip
from test_rca_player import encode_h264

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.name != 'nt', reason='Requires a Windows GPU desktop and mpv')]


def image_path(pid):
    """The executable of the process `pid` (QueryFullProcessImageNameW)."""
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    handle = kernel32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
    assert handle, ctypes.get_last_error()
    try:
        buffer, size = ctypes.create_unicode_buffer(32768), ctypes.c_ulong(32768)
        assert kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
        return buffer.value
    finally:
        kernel32.CloseHandle(handle)


def test_a_player_started_from_the_checkout_runs_its_own_build(tmp_path, monkeypatch):
    own = config.ROOT / '.tools' / config.CHECKOUT_MPV
    if not (own / 'mpv.exe').is_file():
        pytest.skip(f'no {own} in this checkout (installer/mpv-patches/build-mpv.sh builds it)')
    release, problem = mpv_build.checked_build(own)
    assert release, problem                   # a build that is there but broken: the player would play nothing
    print(f'checkout build {release}: {own}')
    monkeypatch.delenv('LUXACRIS_MPV', raising=False)        # as a plain start from the checkout
    app = QApplication.instance() or QApplication([])
    raw, clip = tmp_path / 'gradient.y4m', tmp_path / 'gradient.mkv'
    make_clip(raw)
    encode_h264(raw, clip, 20)
    window = PlayerWindow(str(clip), settings=QSettings(str(tmp_path / 'own.ini'), QSettings.Format.IniFormat))
    errors, responses = [], {}
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.show()

    def wait(condition, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if condition():
                return
            time.sleep(0.02)
        raise AssertionError(errors or window.backend.last_log)

    def query(prop):
        request = window.backend.command('get_property', prop)
        wait(lambda: request in responses)
        return responses[request]

    try:
        wait(lambda: window.loaded and window.gpu_context)
        expected = str(own / 'mpv.exe')
        assert window.backend.mpv_path == expected
        assert os.path.normcase(image_path(window.backend.process.processId())) == \
            os.path.normcase(str(Path(expected).resolve()))
        running = query('mpv-version')['data']
        assert running.startswith('mpv v'), running
        # the player's own build answers its patch's property (0003, glsl-shaders-disabled); a stock mpv has none
        disabled = query('glsl-shaders-disabled')
        assert disabled.get('error') == 'success', disabled
        said = f"mpv build {release} (this checkout's own build)"
        # in the Playback log, before the file's heading (backend.last_log holds the open file's lines only)
        assert f'Player: {said}' in window.log_window.text()
        assert window.mpv_line() == f'mpv: build {release} (this checkout\'s own build)'
        print(f'running {running} from {expected}: {said}')
        assert not errors, errors
    finally:
        window.close()
        app.processEvents()
