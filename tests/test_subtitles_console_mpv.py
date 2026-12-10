# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The console never covers the main subtitles (local-player-design 11.19), against a real mpv
render: plain text, styled (ASS) and image (PGS) subtitles, on a 16:9 and a 2.39:1 picture, with
and without In black bars, in a window and at a full-screen size (the console drawn larger), in
both players. While the console shows, no subtitle pixel lies under it; once it hides, the
subtitles are back where they were. Run with LUXACRIS_INTEGRATION=1 on Windows.

The pictures are read with PrintWindow from the off-screen player window (the console is a
window of its own, never in that image); nothing is activated or moved on-screen (conftest).
With LUXACRIS_SUBTITLE_SHOTS=<folder> each case is also saved there with the console drawn in.
"""
import os
from pathlib import Path
import sys
import time

import pytest
from PySide6.QtCore import QPoint, QSettings
from PySide6.QtGui import QPainter

from conftest import styled_app
from luxacris.app import PlayerWindow
from luxacris.player_ui import ui_scale
from test_local_integration import Player, app  # noqa: F401
from test_local_view_integration import ViewPlayer, write_sup, write_y4m

sys.path.append(str(Path(__file__).resolve().parent.parent / 'scripts'))   # after tests/: scripts/ has a golden_frames.py too
from capture_user_guide import grab, print_window, rect_in  # noqa: E402

pytestmark = pytest.mark.integration
SHOTS = os.environ.get('LUXACRIS_SUBTITLE_SHOTS')


def settle(app, seconds):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        app.processEvents()
        time.sleep(0.01)


def frame(window):
    """The video area as mpv drew it, in device pixels."""
    ratio = window.devicePixelRatioF()
    return print_window(int(window.winId())).copy(rect_in(window.video, window.mapToGlobal(QPoint(0, 0)), ratio))


def subtitle_box(image, ratio, start=45):
    """Bounding box (logical px of the video area) of the near-white subtitle pixels, every 2 px,
    below ``start`` % of the picture (by default its lower 55 %: the player's OSD messages
    appear at the top left)."""
    xs, ys = [], []
    for y in range(image.height() * start // 100 // 2 * 2, image.height(), 2):
        for x in range(0, image.width(), 2):
            color = image.pixelColor(x, y)
            if min(color.red(), color.green(), color.blue()) > 225:
                xs.append(x)
                ys.append(y)
    return tuple(v / ratio for v in (min(xs), min(ys), max(xs), max(ys))) if xs else None


def stable_box(app, window, previous=None, timeout=5.0, start=45):
    """The subtitle box once mpv has redrawn (it differs from ``previous``, if given, and holds)."""
    ratio = window.devicePixelRatioF()
    deadline, last = time.monotonic() + timeout, None
    while time.monotonic() < deadline:
        settle(app, 0.25)
        box = subtitle_box(frame(window), ratio, start)
        if box is not None and box == last and box != previous:
            return box
        last = box
    return last


def show_console(app, window):
    """The console shows only while the player is the active window, which it never is here:
    place and show it as the capture script does (tests/test_gear_toggle.py)."""
    controls = window.controls
    controls.timer.stop()
    controls.apply_scale(ui_scale(window))
    controls.setGeometry(controls.bar_rect())
    controls.show()
    controls.state = None
    controls.sync()
    settle(app, 0.2)
    return controls


def save(window, name, console):
    if not SHOTS:
        return
    folder = Path(SHOTS)
    folder.mkdir(parents=True, exist_ok=True)
    image = frame(window)
    ratio = window.devicePixelRatioF()
    if console:
        painter = QPainter(image)
        origin = window.video.mapToGlobal(QPoint(0, 0))
        painter.drawImage(rect_in(window.controls, origin, ratio).topLeft(), grab(window.controls))
        painter.end()
    image.save(str(folder / f'{name}.png'))


def fit(app, window, width, height):
    for _ in range(4):
        video = window.video.size()
        if (video.width(), video.height()) == (width, height):
            break
        window.resize(window.width() + width - video.width(), window.height() + height - video.height())
        settle(app, 0.4)
    assert (window.video.width(), window.video.height()) == (width, height)


def check(app, window, name):
    """Hidden: where the subtitle is; shown: entirely above the console; hidden again: back.
    Returns whether the console would have covered it without the lift."""
    controls = window.controls
    controls.hide()
    settle(app, 0.2)
    before = stable_box(app, window)
    assert before is not None, f'{name}: no subtitle drawn'
    show_console(app, window)            # at the window's scale (ui_scale)
    top = window.video.height() - controls.bar_height()
    assert window.console_lift == controls.height() == controls.bar_height()
    shown = stable_box(app, window, before if before[3] >= top else None)
    save(window, name, True)
    assert shown is not None and shown[3] < top, (name, before, shown, top)
    controls.hide()
    settle(app, 0.2)
    assert window.console_lift == 0
    after = stable_box(app, window, shown if before != shown else None)
    assert after == pytest.approx(before, abs=1), (name, before, after)
    print(f'{name}: hidden {before}, console up {shown}, console top {top}')
    return before[3] >= top


ASS = ('[Script Info]\nScriptType: v4.00+\nPlayResX: 1280\nPlayResY: 720\n\n[V4+ Styles]\n'
       'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, '
       'Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, '
       'MarginR, MarginV, Encoding\n'
       'Style: Default,Arial,44,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,20,1\n\n'
       '[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
       'Dialogue: 0,0:00:00.00,0:01:00.00,Default,,0,0,0,,HHHHHHHH\\NHHHHHHHH\n')


@pytest.fixture
def clips(tmp_path):
    srt = tmp_path / 'text.en.srt'
    srt.write_text('1\n00:00:00,000 --> 00:01:00,000\nHHHHHHHH\nHHHHHHHH\n', encoding='utf-8')
    ass = tmp_path / 'styled.en.ass'
    ass.write_text(ASS, encoding='utf-8')
    return {'flat': write_y4m(tmp_path / 'flat.y4m', 640, 360, frames=24, level=40),
            'scope': write_y4m(tmp_path / 'scope.y4m', 640, 268, frames=24, level=40),
            'text': srt, 'ass': ass,
            # A bitmap near the bottom of its 640x360 canvas (bottom at 95 %), with room below it for
            # In black bars to move it down (mpv keeps a bitmap inside the picture).
            'image': write_sup(tmp_path / 'image.sup', (640, 360), (170, 302, 300, 40))}


def open_with(player, movie, subtitle, codec):
    window = player.window
    window.open_path(movie)
    player.loaded(movie)
    window.backend.set('pause', True)
    window.backend.set('osd-level', 0)      # no OSD message among the subtitle's pixels
    if subtitle is not None:
        window.add_subtitle(str(subtitle))
        player.wait(lambda: player.query('current-tracks/sub/codec') == codec)


CODECS = {'text': 'subrip', 'ass': 'ass', 'image': 'hdmv_pgs_subtitle'}


def check_second_image(app, player, tmp_path):
    """An image track as the second subtitles: mpv draws it at the picture's top whatever its
    authored place (secondary-sub-pos 0 moves a bitmap up to the edge), so it is never under
    the console and the console moves nothing. Authored at the bottom here, the worst case."""
    window, view = player.window, player.view
    open_with(player, clips_flat(tmp_path), None, None)
    fit(app, window, 1280, 720)
    low = write_sup(tmp_path / 'late-bitmap.sup', (640, 360), (170, 302, 300, 40))
    window.backend.command('sub-add', str(low), 'auto')     # never the main track: decoded fresh
    player.wait(lambda: any(t.get('type') == 'sub' for t in window.media_tracks))
    second = next(t['id'] for t in window.media_tracks if t.get('type') == 'sub')
    window.set_secondary(second, osd=False)
    player.wait(lambda: player.query('secondary-sid') == second)
    controls = window.controls
    controls.hide()
    hidden = stable_box(app, window, start=0)
    assert hidden is not None and hidden[3] < window.video.height() / 4, hidden     # at the top
    show_console(app, window)
    shown = stable_box(app, window, start=0)
    save(window, 'local-second-image', True)
    top = window.video.height() - controls.bar_height()
    assert shown == hidden and shown[3] < top, (hidden, shown, top)
    controls.hide()
    window.set_secondary('no', osd=False)


def clips_flat(tmp_path):
    return write_y4m(tmp_path / 'second.y4m', 640, 360, frames=24, level=40)


def test_the_local_player_lifts_every_kind_of_subtitle_clear_of_the_console(app, tmp_path, clips):  # noqa: F811
    player = ViewPlayer(app, tmp_path)
    window = player.window
    results = {}
    try:
        for shape in ('flat', 'scope'):
            for kind in ('text', 'ass', 'image'):
                for bars in ((False, True) if shape == 'scope' else (False,)):
                    open_with(player, clips[shape], clips[kind], CODECS[kind])
                    window.set_subtitle_style(osd=False, in_bars=bars)
                    fit(app, window, 1280, 720)
                    name = f'local-{shape}-{kind}' + ('-in-bars' if bars else '')
                    results[name] = check(app, window, name)
        # Lower as far as it goes (ten presses, 120): image subtitles move down inside the picture, to its edge, and
        # the console still never covers them (2.39:1 at 1280x720: the picture ends at 628, the console starts at 632).
        open_with(player, clips['scope'], clips['image'], CODECS['image'])
        window.set_subtitle_style(osd=False, in_bars=False, position=100)
        fit(app, window, 1280, 720)
        at_default = stable_box(app, window)
        for _ in range(10):
            window.change_subtitle_style('lower')
        assert window.subtitle_style.position == 120
        check(app, window, 'local-scope-image-lowest')
        lowest = stable_box(app, window, at_default)
        print('image subtitle at 100', at_default, 'at 120', lowest)
        assert lowest[3] > at_default[3] and lowest[3] <= (720 + 1280 * 268 / 640) / 2 + 1, (at_default, lowest)
        window.set_subtitle_style(osd=False, position=100)
        # Black bars thinner than the console (a 16:9 picture in a 1280x800 window, 40 px bars):
        # In black bars moves a bitmap down to the picture's edge, under the console's top.
        open_with(player, clips['flat'], clips['image'], CODECS['image'])
        window.set_subtitle_style(osd=False, in_bars=True)
        fit(app, window, 1280, 800)
        results['local-thin-bars-image-in-bars'] = check(app, window, 'local-thin-bars-image-in-bars')
        check_second_image(app, player, tmp_path)
        # Full screen's size on a 4K screen at 250 % (1536x864): the console is drawn larger
        # (ui_scale 1.2), and the subtitles rise above that taller console. The window's state
        # is stood in for: a real full screen would cover the user's screen (docs/dev/testing.md).
        open_with(player, clips['flat'], clips['image'], CODECS['image'])
        window.set_subtitle_style(osd=False, in_bars=True)
        fit(app, window, 1536, 864)
        window.isFullScreen = lambda: True
        try:
            assert ui_scale(window) == 1.2
            results['local-fullscreen-image-in-bars'] = check(app, window, 'local-fullscreen-image-in-bars')
            assert window.controls.bar_height() == round(88 * 1.2)
            open_with(player, clips['scope'], clips['text'], CODECS['text'])
            results['local-fullscreen-text'] = check(app, window, 'local-fullscreen-text')
        finally:
            del window.isFullScreen
            window.controls.apply_scale(ui_scale(window))
        assert not player.errors, player.errors
    finally:
        player.close()
    # The cases the console covered before the lift (each one now clear of it, check()). On a
    # 2.39:1 picture at 1280x720 the bars (92 px) are taller than the console (88 px): styled
    # subtitles in the picture and bitmaps (kept inside it) are never under it, and stay put.
    assert sorted(name for name, covered in results.items() if covered) == sorted([
        'local-flat-text', 'local-flat-ass', 'local-flat-image', 'local-scope-text', 'local-scope-text-in-bars',
        'local-scope-ass-in-bars', 'local-thin-bars-image-in-bars', 'local-fullscreen-image-in-bars',
        'local-fullscreen-text']), results


class YoutubeWindow:
    """The YouTube player's window on a local clip, paused, without OSD messages."""

    def __init__(self, tmp_path, movie):
        self.app = styled_app()
        settings = QSettings(str(tmp_path / 'youtube.ini'), QSettings.Format.IniFormat)
        settings.setValue('rescale', False)
        self.window = PlayerWindow(str(movie), settings=settings)
        self.errors, self.responses = [], {}
        self.window.backend.error.connect(self.errors.append)
        self.window.backend.event.connect(
            lambda m: self.responses.update({m['request_id']: m}) if 'request_id' in m else None)
        self.window.show()
        self.wait(lambda: self.window.loaded or self.errors)
        self.window.backend.set('pause', True)
        self.window.backend.set('osd-level', 0)

    def wait(self, condition, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if condition():
                return
            time.sleep(0.02)
        raise AssertionError(self.errors or self.window.backend.last_log[-800:])

    def query(self, prop):
        request = self.window.backend.command('get_property', prop)
        self.wait(lambda: request in self.responses)
        return self.responses[request].get('data')

    def subtitles(self, path, codec):
        self.window.backend.command('sub-add', str(path), 'select')
        self.wait(lambda: self.query('current-tracks/sub/codec') == codec)

    def close(self):
        self.window.close()
        self.app.processEvents()


def test_the_youtube_player_lifts_its_captions_too(tmp_path, clips):
    player = YoutubeWindow(tmp_path, clips['flat'])
    try:
        player.subtitles(clips['text'], 'subrip')
        fit(player.app, player.window, 1280, 720)
        check(player.app, player.window, 'youtube-flat-text')
        assert not player.errors, player.errors
    finally:
        player.close()


def test_the_youtube_player_puts_its_captions_in_the_black_bars(tmp_path, clips):
    """Size and position's In black bars in the YouTube window, as in the local player: on a 2.39:1 picture in a
    1280x720 window (bars of 92 px), captions as YouTube's reach mpv (SubRip, plain text: mpv places them from the
    window's bottom) sit below the picture with it off and on; a styled file (ASS) in the picture with it off and
    below it with it on. The console never covers them (check()). Lower stops these at 100; a position kept lower
    (120, as an image track leaves it) keeps the two lines of SubRip and the styled file in the bars tested here where
    they are at 100, clear of the console and inside the window."""
    srt = tmp_path / 'captions.en.srt'
    srt.write_text('1\n00:00:00,000 --> 00:01:00,000\nHHHHHHHH\n', encoding='utf-8')
    ass = tmp_path / 'one-line.en.ass'
    ass.write_text(ASS.replace('HHHHHHHH\\NHHHHHHHH', 'HHHHHHHH'), encoding='utf-8')
    player = YoutubeWindow(tmp_path, clips['scope'])
    window, boxes = player.window, {}
    try:
        for path, codec in ((srt, 'subrip'), (ass, 'ass')):
            player.subtitles(path, codec)
            for bars in (False, True):
                window.set_subtitle_style(osd=False, in_bars=bars)
                fit(player.app, window, 1280, 720)
                name = f'youtube-scope-{codec}' + ('-in-bars' if bars else '')
                check(player.app, window, name)
                boxes[name] = stable_box(player.app, window)
        picture_bottom = (720 + 1280 * 268 / 640) / 2
        print({name: box[1::2] for name, box in boxes.items()}, 'picture bottom', picture_bottom)
        assert boxes['youtube-scope-ass'][3] <= picture_bottom
        assert boxes['youtube-scope-ass-in-bars'][1] >= picture_bottom
        assert boxes['youtube-scope-subrip'][1] >= picture_bottom
        assert boxes['youtube-scope-subrip-in-bars'][1] >= picture_bottom
        for path, codec, bars in ((clips['text'], 'subrip', False), (clips['ass'], 'ass', True)):
            player.subtitles(path, codec)
            window.set_subtitle_style(osd=False, in_bars=bars, position=100)
            for _ in range(10):
                window.change_subtitle_style('lower')
            assert window.subtitle_style.position == 100
            window.set_subtitle_style(osd=False, position=120)
            fit(player.app, window, 1280, 720)
            name = f'youtube-lowest-{codec}' + ('-in-bars' if bars else '')
            check(player.app, window, name)
            box = stable_box(player.app, window)
            assert box[3] < window.video.height() - 2, (name, box)      # inside the window, not cut at its edge
        assert not player.errors, player.errors
    finally:
        player.close()


def two_tracks(tmp_path):
    a, b = tmp_path / 'a.en.srt', tmp_path / 'b.de.srt'
    a.write_text('1\n00:00:00,000 --> 00:01:00,000\nAAAA\n', encoding='utf-8')
    b.write_text('1\n00:00:00,000 --> 00:01:00,000\nBBBB\n', encoding='utf-8')
    return a, b


def test_c_brings_back_the_file_load_subtitles_showed_in_mpv(tmp_path, monkeypatch):
    """The YouTube window: English shown, then a file loaded with Load subtitles... (mpv adds it and shows it); C turns
    the subtitles off, and C again brings back that file's track, the one mpv showed last, not English."""
    from luxacris import player_subtitles
    movie = write_y4m(tmp_path / 'flat.y4m', 640, 360, frames=24, level=40)
    a, b = two_tracks(tmp_path)
    player = YoutubeWindow(tmp_path, movie)
    window = player.window
    try:
        window.backend.command('sub-add', str(a), 'auto')
        player.wait(lambda: any(t.get('type') == 'sub' for t in window.media_tracks))
        english = next(t['id'] for t in window.media_tracks if t.get('type') == 'sub')
        window.select_subtitle(english)
        player.wait(lambda: player.query('sid') == english)
        monkeypatch.setattr(player_subtitles, 'QFileDialog',
                            type('Dialog', (), {'getOpenFileName': staticmethod(lambda *args: (str(b), ''))}))
        window.open_subtitle()                                          # Load subtitles...
        player.wait(lambda: len([t for t in window.media_tracks if t.get('type') == 'sub']) == 2
                    and player.query('sid') not in (english, False))
        loaded = player.query('sid')
        window.toggle_captions()
        player.wait(lambda: player.query('sid') is False)
        window.toggle_captions()
        player.wait(lambda: player.query('sid') == loaded)
        assert window.subtitles.currentData() == loaded
    finally:
        player.close()


@pytest.mark.parametrize('player_kind', ['youtube', 'local'])
def test_the_second_subtitles_track_picked_as_the_main_one_swaps_in_mpv(app, tmp_path, player_kind):  # noqa: F811
    """Two tracks shown, A main and B second; B picked as the main one: mpv shows B main and A second (it refuses a
    track in two slots, so the player frees the second slot first), the menu names mpv's main, also after mpv's
    track list (both marked selected) is read again; then A picked back: the swap the other way."""
    movie = write_y4m(tmp_path / 'flat.y4m', 640, 360, frames=24, level=40)
    a, b = two_tracks(tmp_path)
    if player_kind == 'youtube':
        player = YoutubeWindow(tmp_path, movie)
        query, wait = player.query, player.wait
    else:
        player = Player(app, tmp_path)
        player.window.open_path(movie)
        player.loaded(movie)
        player.window.backend.set('pause', True)
        query, wait = player.query, player.wait
    window = player.window
    try:
        for path in (a, b):
            window.backend.command('sub-add', str(path), 'auto')
        wait(lambda: len([t for t in window.media_tracks if t.get('type') == 'sub']) == 2)
        first, second = [t['id'] for t in window.media_tracks if t.get('type') == 'sub']
        window.select_subtitle(first)
        wait(lambda: query('sid') == first)
        assert window.set_secondary(second, osd=False)
        wait(lambda: query('secondary-sid') == second)
        window.backend.command('get_property', 'track-list')          # both marked selected now
        wait(lambda: sum(1 for t in window.media_tracks if t.get('type') == 'sub' and t.get('selected')) == 2)
        assert window.subtitles.currentData() == first                 # the menu: mpv's main, not the last selected
        for main, other in ((second, first), (first, second)):
            window.select_subtitle(main)
            wait(lambda: (query('sid'), query('secondary-sid')) == (main, other))
            assert (window.subtitles.currentData(), window.secondary_sid) == (main, other)
    finally:
        player.close()
