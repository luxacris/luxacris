# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""WP-D against a real mpv: no stray media session, Up next across seasons, the queue.
Run with LUXACRIS_INTEGRATION=1 (off-screen, muted, --ao=null via conftest)."""
import os

import pytest
from PySide6.QtCore import Qt

from luxacris.local_app import LocalPlayerWindow
from test_local_integration import Player, app  # noqa: F401

pytestmark = pytest.mark.integration
K, M = Qt.Key, Qt.KeyboardModifier


@pytest.fixture(scope='module')
def seasons(tmp_path_factory):
    from local_fixtures import write_y4m
    root = tmp_path_factory.mktemp('tv') / 'Show'
    files = {}
    for season, name in ((1, 'Show S01E01.y4m'), (2, 'Show S02E01.y4m')):
        folder = root / f'Season {season}'
        folder.mkdir(parents=True)
        files[name[5:11]] = write_y4m(folder / name, seconds=2)
    return files


def test_no_mpv_media_session_and_up_next_crosses_seasons(app, seasons, tmp_path, monkeypatch):
    """Also the episode flow: Up next plays the next file and marks this one watched, Shift+P goes back."""
    monkeypatch.setattr(LocalPlayerWindow, 'UP_NEXT_SECONDS', 1)
    monkeypatch.setattr(LocalPlayerWindow, 'UP_NEXT_TICK_MS', 100)
    player = Player(app, tmp_path, seasons['S01E01'])
    window = player.window
    try:
        player.loaded(seasons['S01E01'])
        # mpv's own SMTC session ("mpv.exe" in the media flyout) is off.
        assert player.query('media-controls') is False
        assert window.next_button.isEnabled() and 'Show S02E01.y4m' in window.next_button.toolTip()
        assert not window.previous_button.isEnabled()
        player.wait(lambda: window.loaded and os.path.samefile(window.local_path, seasons['S02E01']), timeout=20)
        assert window.up_next_card.name == 'Show S02E01.y4m' and not window.up_next_card.counting
        assert player.library.entry(seasons['S01E01']).watched
        window.key_action(K.Key_P, M.ShiftModifier)()
        player.loaded(seasons['S01E01'])
        assert not player.errors, player.errors
    finally:
        player.close()


def test_queue_order_wins_over_folder_order(app, seasons, tmp_path):
    player = Player(app, tmp_path)
    window = player.window
    try:
        window.open_paths([str(seasons['S02E01']), str(seasons['S01E01'])])
        player.loaded(seasons['S02E01'])
        window.key_action(K.Key_N, M.ShiftModifier)()
        player.loaded(seasons['S01E01'])
        # The queue's end: then the folder, then the next season (Season 2 again).
        assert window.next_button.isEnabled() and 'Show S02E01.y4m' in window.next_button.toolTip()
        assert not player.errors, player.errors
    finally:
        player.close()
