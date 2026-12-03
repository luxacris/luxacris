# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Player messages and live numbers against a real mpv (local-player-design 11.25):
Playback info's backdrop (one box fitted to its lines, read from the rendered picture), its
Frames line with mpv's counters and the GPU time of a frame, and a file that fails to open: the
banner with Show log, and the live Playback log holding mpv's error. Run with LUXACRIS_INTEGRATION=1
on Windows.

The picture is read with PrintWindow from the off-screen player window; nothing is activated or
moved on-screen (conftest). LUXACRIS_INFO_SHOTS=<folder> saves the frames read.
"""
import os
from pathlib import Path

import pytest

from luxacris import picture_status

from test_local_integration import Player, app  # noqa: F401
from test_local_view_integration import write_y4m
from test_subtitles_console_mpv import fit, frame, settle

pytestmark = pytest.mark.integration
SHOTS = os.environ.get('LUXACRIS_INFO_SHOTS')


def dark_box(image, limit=90):
    """Bounding box (device px) of the dark pixels over the white picture, every 2 px, and their count."""
    xs, ys = [], []
    for y in range(0, image.height(), 2):
        for x in range(0, image.width(), 2):
            colour = image.pixelColor(x, y)
            if max(colour.red(), colour.green(), colour.blue()) < limit:
                xs.append(x)
                ys.append(y)
    return ((min(xs), min(ys), max(xs), max(ys)) if xs else None), len(xs)


def white_inside(image, box):
    """Near-white pixels (the overlay's text) inside `box`."""
    x0, y0, x1, y1 = box
    return sum(1 for y in range(y0, y1, 2) for x in range(x0, x1, 2)
               if min(image.pixelColor(x, y).red(), image.pixelColor(x, y).green(), image.pixelColor(x, y).blue()) > 200)


def test_playback_info_has_a_fitted_backdrop_and_live_numbers(app, tmp_path):  # noqa: F811
    clip = write_y4m(tmp_path / 'white.y4m', 640, 360, frames=48, level=235)
    player = Player(app, tmp_path)
    window = player.window
    try:
        window.open_path(clip)
        player.loaded(clip)
        fit(app, window, 1280, 720)
        window.backend.set('loop-file', 'inf')
        settle(app, 0.5)
        before, dark = dark_box(frame(window))
        assert before is None, f'the white picture has dark pixels before the overlay: {before} ({dark})'
        window.toggle_info()
        lines = []

        def numbers():
            nonlocal lines
            settle(app, 0.2)
            lines = [line for line in window.info_lines() if line.startswith('Frames: ')]
            return bool(lines) and ' · GPU ' in lines[0]
        player.wait(numbers, 15)
        assert lines[0].startswith('Frames: ') and ' dropped' in lines[0] and lines[0].endswith(' ms per frame'), lines
        assert window.info_gpu_ms is not None and 0 < window.info_gpu_ms < 1000
        # late frames only where mpv counts them (display sync); the players start with audio sync
        assert window.frame_counts.get('display-sync-active') is not None
        assert (' late' in lines[0]) == window.frame_counts['display-sync-active'], lines
        # the Playback log's drop record: real mpv gives the counters and the position in its one request
        replies = []
        window._drops_read = lambda text, source, asked, run: replies.append(text)
        window._query_drops()
        player.wait(lambda: settle(app, 0.1) or bool(replies), 10)
        counts, position = picture_status.drops_read(replies[0])
        assert 'frame-drop-count' in counts and position is not None and position >= 0, replies
        settle(app, 1.5)
        image = frame(window)
        if SHOTS:
            Path(SHOTS).mkdir(parents=True, exist_ok=True)
            image.save(str(Path(SHOTS) / 'info-backdrop.png'))
        box, dark = dark_box(image)
        assert box is not None, 'no backdrop behind Playback info'
        x0, y0, x1, y1 = box
        width, height = image.width(), image.height()
        # one box from the top left, as wide as its longest line: the picture still shows to its right
        assert x0 < width * 0.1 and y0 < height * 0.1, box
        assert width * 0.2 < x1 < width * 0.97 and y1 > height * 0.2, box
        filled = dark / (((x1 - x0) // 2 + 1) * ((y1 - y0) // 2 + 1))
        assert filled > 0.6, f'the backdrop is one box, not an outline around the letters ({filled:.2f})'
        assert white_inside(image, box) > 200, 'the overlay text on the backdrop'
        right = image.pixelColor(min(width - 2, x1 + 20), (y0 + y1) // 2)
        assert min(right.red(), right.green(), right.blue()) > 200, 'the picture beside the box is untouched'
        print(ascii(f'backdrop {box} of {width}x{height}, filled {filled:.2f}; {lines[0]}'))
        window.toggle_info()
        settle(app, 1.0)
        after, dark = dark_box(frame(window))
        assert after is None, f'the backdrop stays after Playback info closed: {after} ({dark})'
        assert player.query('osd-border-style') == 'outline-and-shadow'
    finally:
        player.close()


def test_a_file_that_fails_shows_the_banner_and_the_live_log(app, tmp_path):  # noqa: F811
    broken = tmp_path / 'broken.mkv'
    broken.write_bytes(b'not a video at all' * 64)
    player = Player(app, tmp_path)
    window = player.window
    try:
        window.show_log()                       # open before: it fills while open
        log = window.log_window
        window.open_path(broken)
        player.wait(lambda: not window.error_banner.isHidden())
        banner = window.error_banner
        assert window.home_visible() and 'Could not open the video' in banner.text()
        assert not banner.log_button.isHidden() and not banner.close_button.isHidden()
        # A file opened by itself is in its folder's playlist (design 11.26): Remove takes it out.
        assert not banner.remove_button.isHidden() and 'the playlist' in banner.remove_button.toolTip()
        player.wait(lambda: len(log.view.toPlainText().splitlines()) > 1)     # mpv's lines, at the next flush
        text = log.view.toPlainText()
        assert '── broken.mkv ──' in text and len(text.splitlines()) > 1, text
        print(ascii(text[-600:]))
        banner.close_button.click()
        assert banner.isHidden()
    finally:
        player.errors.clear()                   # the failure was the point
        player.close()
