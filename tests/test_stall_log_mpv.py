# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""libplacebo's verbose "Spent ... ms" lines reach the stall guard (_motion_log_line) in the real player.
Run with LUXACRIS_INTEGRATION=1 on Windows; the window is shown off-screen without activation (conftest)."""
import os
import re
import time

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

import luxacris.backend
from luxacris.app import PlayerWindow
from luxacris.player_motion import STALL
from test_player import make_clip
from test_rca_player import encode_h264

SPENT = re.compile(r'Spent ([0-9.]+) ms')
pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.name != 'nt', reason='Requires a Windows GPU desktop and mpv')]


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_libplacebos_verbose_compile_times_reach_the_stall_guard(tmp_path, monkeypatch, api):
    """With a cold shader cache libplacebo says its compiles (and on Vulkan its device creation) only at
    mpv's verbose level: at least one such line reaches _motion_log_line while the file starts. Only lines under
    1000 ms count: libplacebo says longer ones at warn too, which reach the guard through mpv's output without the
    patch."""
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')     # cold
    app = QApplication.instance() or QApplication([])
    raw, clip = tmp_path / 'gradient.y4m', tmp_path / 'gradient.mkv'
    make_clip(raw)
    encode_h264(raw, clip, 20)
    lines = []
    original = PlayerWindow._motion_log_line
    monkeypatch.setattr(PlayerWindow, '_motion_log_line', lambda self, line: (lines.append(line),
                                                                               original(self, line)))
    window = PlayerWindow(str(clip), settings=QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat))
    window.show()
    try:
        deadline = time.monotonic() + 120
        def spent():
            return [line for line in lines if (m := SPENT.search(line)) and float(m[1]) < 1000]
        while time.monotonic() < deadline and not spent():
            app.processEvents()
            time.sleep(0.02)
        found = spent()
        assert all(STALL.search(line) for line in found), found
        assert found, (window.backend.last_log, lines[-20:])
        assert window._motion_stall_at > 0
    finally:
        window.close()
        app.processEvents()
