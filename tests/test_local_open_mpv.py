# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Opening a file on a slow share never holds the window (design 11.34), in a real player with a real mpv
(vo=gpu-next), off-screen and muted (conftest). The share is a double (tests/slow_files.py): every look
the player's own process takes at its folder waits SLOW_S, as at a sleeping drive or a share that does
not answer; mpv reads the file in its own process, untouched. A 5 ms heartbeat on the GUI thread measures
the longest time the window answered nothing while the file opened. Run with LUXACRIS_INTEGRATION=1."""
import os
import time

import pytest
from PySide6.QtCore import Qt, QTimer

from luxacris.app import PlayerWindow
from conftest import styled_app
from local_fixtures import write_y4m
from slow_files import SlowFolder
from test_local_integration import Player

pytestmark = pytest.mark.integration

SLOW_S = 0.5        # each look at the share (on the code that looked on the GUI thread: 4-7 per open)
STALL_S = 0.4       # the longest the window may answer nothing while a file opens


class Beat:
    """The GUI thread's heartbeat: the longest gap between 5 ms ticks."""

    def __init__(self):
        self.timer = QTimer()
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(5)
        self.timer.timeout.connect(self._tick)
        self.last = self.longest = 0.0

    def _tick(self):
        now = time.perf_counter()
        self.longest = max(self.longest, now - self.last)
        self.last = now

    def start(self):
        self.last, self.longest = time.perf_counter(), 0.0
        self.timer.start()

    def stop(self):
        self.timer.stop()
        return self.longest


def playing(player, path, timeout=60):
    """Player.loaded without its look at the disk (samefile, on the GUI thread: 2 looks at the share)."""
    window = player.window
    player.wait(lambda: (window.loaded and bool(window.media_tracks)
                         and os.path.normcase(str(window.local_path)) == os.path.normcase(str(path))) or player.errors,
                timeout)
    assert not player.errors, player.errors


def test_a_file_on_a_slow_share_opens_without_holding_the_window(tmp_path, monkeypatch):
    monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', True)     # the open's own thread, as the player runs it
    app = styled_app()
    share = tmp_path / 'share' / 'Show'
    share.mkdir(parents=True)
    first, second = write_y4m(share / 'ep01.y4m', 3), write_y4m(share / 'ep02.y4m', 3)
    player = Player(app, tmp_path)
    window = player.window
    beat = Beat()
    try:
        with SlowFolder(share.parent, delay=SLOW_S, network=True) as slow:
            beat.start()
            window.open_path(first)
            player.wait(lambda: window.opening() is not None)
            playing(player, first)
            stall = beat.stop()
            assert stall < STALL_S, f'the window answered nothing for {stall:.3f} s'
            player.wait(lambda: window.next_button.isEnabled(), timeout=60)     # Next, found off the GUI thread
            beat.start()
            window.play_neighbor(1)
            playing(player, second)
            stall = beat.stop()
            assert stall < STALL_S, f'Next held the window for {stall:.3f} s'
        assert slow.calls and slow.on_gui_thread() == []
    finally:
        player.close()
