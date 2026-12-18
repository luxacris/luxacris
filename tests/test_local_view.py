# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""WP-E: subtitle size/position, second subtitles, crop/zoom, screenshots and the A-B loop (fake mpv)."""
import os
from pathlib import Path
import tempfile
import threading
import time

import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QColorSpace, QImage, QImageWriter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QMenu, QPushButton

from luxacris import crop_check, local_view, subtitle_text, view_math
from luxacris.field_check import file_key
from luxacris.local_features import RESERVED_KEYS, RESERVED_SETTINGS
from luxacris.local_keys import parse
from luxacris.local_view import LOOP_COLOR, NATIVE, SHOWN, ViewFeature
from test_local_player import (AUDIO, listed, load, loadfile, make_window, media, no_display_probe,  # noqa: F401
                               qapp)

K, M = Qt.Key, Qt.KeyboardModifier
UHD = {'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160, 'gamma': 'bt.1886', 'primaries': 'bt.709'}
TEXT_TRACKS = [*AUDIO, {'type': 'sub', 'id': 3, 'lang': 'fre', 'codec': 'ass'}]


# ---------------------------------------------------------------- view_math

def test_a_crops_shape_is_the_pictures_on_screen():
    ratio = view_math.crop_ratio
    assert round(ratio('3840x1608+0+276', UHD), 2) == 2.39
    dvd = {'w': 720, 'h': 480, 'dw': 853, 'dh': 480}          # anamorphic: the display aspect, coded rows
    assert round(ratio('720x358+0+61', dvd), 2) == 2.38
    assert round(ratio('3840x1608+0+276', UHD, '4:3'), 2) == 1.79    # the aspect override's
    turned = {**UHD, 'rotate': 270}                             # a quarter turn: shown the other way round
    assert round(ratio('3840x1608+0+276', turned), 2) == round(1 / 2.39, 2)
    assert ratio('3840x1608+0+276', {**UHD, 'rotate': 180}) == ratio('3840x1608+0+276', UHD)
    assert ratio('', UHD) is None and ratio('3840x1608+0+276', None) is None


def test_crop_for_ratio_uses_the_coded_size_and_display_aspect():
    crop = view_math.crop_for_ratio
    assert crop(3840, 2160, 2.39) == '3840x1606+0+277'      # UHD remux, 2.39 film in a 16:9 frame
    assert crop(3840, 2160, 1.85) == '3840x2076+0+42'
    assert crop(1920, 800, 2.39) is None                      # already that shape (±1 %)
    assert crop(1920, 800, 1.85) == '1480x800+220+0'          # narrower: the sides go
    assert crop(720, 480, 2.39, 16 / 9) == '720x358+0+61'     # anamorphic DVD: display aspect, coded rows
    assert crop(0, 2160, 2.39) is None
    assert view_math.crop_for_mode('crop-2.39', UHD) == '3840x1606+0+277'
    assert view_math.crop_for_mode('crop-2.39', {**UHD, 'dw': 5120}, '4:3') == '3840x1206+0+477'  # override wins
    assert view_math.crop_for_mode('fill', UHD) == view_math.crop_for_mode('crop-2.39', None) == ''
    assert view_math.parse_ratio('2.39:1') == pytest.approx(2.39) and view_math.parse_ratio('x') is None


def test_view_values_and_text():
    assert view_math.view_properties() == {'video-crop': '', 'panscan': '0', 'video-zoom': '0',
                                           'video-aspect-override': 'no'}
    assert view_math.view_properties('fill', 0.3, '4:3', '')['panscan'] == '1'
    assert view_math.view_properties('crop-2.39', -0.2, 'bogus', '1x1+0+0') == {
        'video-crop': '1x1+0+0', 'panscan': '0', 'video-zoom': '-0.2', 'video-aspect-override': 'no'}
    assert view_math.view_text('crop-2.39', 0.0, 'no') == 'Crop 2.39:1'
    assert view_math.view_text('fit', 1.0, '4:3') == 'Fit · 200 % · 4:3'


def test_subtitle_placement_and_second_subtitle_choices():
    pgs, srt = {'codec': 'hdmv_pgs_subtitle'}, {'codec': 'subrip'}
    assert view_math.is_image_subtitle(pgs) and not view_math.is_image_subtitle(srt)
    assert not view_math.is_image_subtitle(None)
    assert view_math.subtitle_position(100, True, True) == 110     # image: sub-pos moves the bitmap
    assert view_math.subtitle_position(100, True, False) == 100    # text: margins, never cut off
    assert view_math.subtitle_position(120, True, True) == 130
    # The viewer's position as kept, resolved per kind: image subtitles take it to 120 (mpv keeps a bitmap inside the
    # picture), text and styled ones no lower than their own place, 100.
    assert [view_math.subtitle_position(p, False, True) for p in (98, 104, 120)] == [98, 104, 120]
    assert [view_math.subtitle_position(p, bars, False) for p in (98, 104, 120) for bars in (False, True)] == \
        [98, 98, 100, 100, 100, 100]
    tracks = [{'type': 'sub', 'id': 1, 'codec': 'hdmv_pgs_subtitle'}, {'type': 'sub', 'id': 2, 'codec': 'subrip'},
              {'type': 'audio', 'id': 1}, {'type': 'sub', 'id': 3, 'codec': 'ass'}]
    assert view_math.secondary_choices(tracks) == [2, 3, 1]
    assert view_math.secondary_choices(tracks, primary=2) == [3, 1]
    assert [view_math.next_choice([2, 3], c) for c in ('no', 2, 3, 9)] == [2, 3, 'no', 2]


def test_screenshot_names_hdr_and_loop_range(tmp_path, monkeypatch):
    assert view_math.timestamp(3723.4567) == '1-02-03.457' and view_math.timestamp(None) == '0-00-00.000'
    assert view_math.precise(83.5) == '1:23.500' and view_math.precise(3723.0) == '1:02:03.000'
    monkeypatch.chdir(tmp_path)
    folder = Path('shots')
    folder.mkdir()
    first = view_math.screenshot_path(folder, tmp_path / 'Films' / 'Movie (2020).mkv', 62.5)
    assert first == folder / 'Movie (2020) 0-01-02.500.jpg'
    first.write_bytes(b'x')
    assert view_math.screenshot_path(folder, 'Movie (2020).mkv', 62.5, 'png').name == 'Movie (2020) 0-01-02.500.png'
    assert view_math.screenshot_path(folder, 'Movie (2020).mkv', 62.5).name == 'Movie (2020) 0-01-02.500 (2).jpg'
    disc = tmp_path / 'Film.2009.2160p.UHD.BluRay'
    disc.mkdir()
    assert view_math.screenshot_path(folder, disc, 1.0).name == 'Film.2009.2160p.UHD.BluRay 0-00-01.000.jpg'
    assert view_math.is_hdr({'gamma': 'pq'}) and view_math.is_hdr({'gamma': 'hlg'}) and view_math.is_hdr({}, 5)
    assert not view_math.is_hdr({'gamma': 'bt.1886'}) and not view_math.is_hdr(None)
    assert view_math.loop_range(10, 30, 100) == (0.1, 0.3)
    assert view_math.loop_range(30, 10, 100) == (0.1, 0.3)
    assert view_math.loop_range(50, None, 100) == (0.5, pytest.approx(0.504))
    assert view_math.loop_range(None, None, 100) is None and view_math.loop_range(1, 2, 0) is None


# ---------------------------------------------------------------- the feature in the window

class Async:
    """command_async recorder (the fake's command ids are shared)."""

    def __init__(self, fake):
        self.fake, self.calls = fake, []

    def __call__(self, *args):
        self.calls.append(args)
        return self.fake.command('async', *args)


def screenshot_folder(tmp_path, monkeypatch):
    """Give the fake player's absolute destination the same filename space at every pytest depth."""
    monkeypatch.setattr(view_math, 'PATH_LIMIT', len(str(tmp_path)) + 1 + 259)
    return tmp_path / 'shots'


def view_window(tmp_path, monkeypatch, settings=None, **kwargs):
    """A window whose mpv renders a shot's own options (config.SHOT_OPTIONS_PATCH, the player's build), its
    screenshots' commands recorded."""
    from luxacris import mpv_build
    from luxacris.config import SHOT_OPTIONS_PATCH
    monkeypatch.setattr(mpv_build, 'carries', lambda _, prefix: prefix == SHOT_OPTIONS_PATCH)
    folder = screenshot_folder(tmp_path, monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch, settings={'screenshot/folder': str(folder),
                                                                **(settings or {})}, **kwargs)
    shots = Async(fake)
    monkeypatch.setattr(window.backend, 'command_async', shots)
    view = next(f for f in window.features if isinstance(f, ViewFeature))
    return window, fake, view, shots


def press(window, key, modifiers=M.NoModifier):
    action = window.key_action(key, modifiers)
    assert action is not None, (key, modifiers)
    action()


def texts(fake):
    return [a[1] for a in fake.named('show-text')]


def shots_sent(fake):
    """The screenshots asked of mpv, each (its flags, the target options it renders to, of its own), and any of the
    window's target options set (a shot sets none)."""
    return [(call[2], {key: value for key, value in (call[4] if len(call) > 4 else {}).items()
                       if key.startswith('target-')}) if call[0] == 'async' else call
            for call in fake.calls
            if call[:2] == ('async', 'screenshot') or (call[0] == 'set_property' and call[1].startswith('target-'))]


def params(window, data=UHD):
    window._event({'event': 'property-change', 'name': 'video-params', 'data': data})


def test_the_screenshot_and_auto_crop_choices_are_the_shared_stores_where_used(tmp_path, monkeypatch, media):
    """Screenshots' choices and Auto crop's are one setting for both players, read where used: a shot takes what the
    YouTube player chose meanwhile at once, the next file opens at its Auto crop; a Fit picked here is the films'
    choice whatever the other player picked since."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        assert (view.shot_format, view.mode) == ('jpg', 'fit')
        window.settings.setValue('screenshot/format', 'png')         # the YouTube player's picks
        window.settings.setValue('screenshot/folder', str(tmp_path / 'theirs'))
        window.settings.setValue('view/auto_crop', True)
        assert (view.shot_format, view.screenshot_folder(), view.mode) == ('png', tmp_path / 'theirs', 'fit')
        load(window, fake, files['Ep 2.mkv'])
        assert view.mode == 'auto'
        window.settings.setValue('view/auto_crop', True)
        view.set_mode('fit')
        assert window.settings.value('view/auto_crop') in (False, 'false')
    finally:
        window.close()


def test_a_shot_asked_while_a_file_opens_says_nothing(tmp_path, monkeypatch, media):
    """The local player's keys act on a file open or opening: a shot asked while it opens says nothing (the YouTube
    window, where nothing may be open, says why)."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    try:
        window.open_path(files['Ep 1.mkv'])          # asked for, not loaded yet
        fake.clear()
        press(window, K.Key_S, M.ControlModifier)
        assert texts(fake) == [] and not window.loaded
    finally:
        window.close()


def test_keys_are_exactly_the_reserved_ones(tmp_path, monkeypatch):
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    try:
        own = {parse(text) for action in view.actions() for text in action.keys}
        assert own == {parse(text) for text, owner in RESERVED_KEYS.items() if owner == 'E'}
        assert not any(action.home for action in view.actions())
    finally:
        window.close()


def test_subtitle_size_position_and_black_bars(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch,
                                        settings={'subtitles/scale': 1.2, 'subtitles/position': '96'})
    try:
        assert view.arguments() == ['--sub-scale=1.2', '--secondary-sub-scale=1.2', '--sub-pos=96']
        load(window, fake, files['Ep 1.mkv'])    # the English PGS (forced) is selected by Auto
        fake.clear()
        press(window, K.Key_Equal)
        press(window, K.Key_Plus, M.ShiftModifier)
        assert ('sub-scale', 1.4) in fake.sets() and ('secondary-sub-scale', 1.4) in fake.sets()
        assert texts(fake)[-1] == 'Subtitle size 140 %' and window.settings.value('subtitles/scale') == 1.4
        for _ in range(10):
            press(window, K.Key_Plus)
        assert window.subtitle_style.scale == 2.0
        press(window, K.Key_Minus)
        assert window.subtitle_style.scale == 1.9
        press(window, K.Key_Up, M.ShiftModifier)
        assert ('sub-pos', 94) in fake.sets() and texts(fake)[-1] == 'Subtitle position 94 %'
        press(window, K.Key_Down, M.ShiftModifier)
        press(window, K.Key_Down, M.ShiftModifier)
        press(window, K.Key_Down, M.ShiftModifier)
        assert window.subtitle_style.position == 100 and texts(fake)[-1] == 'Subtitle position 100 % (default)'
        fake.clear()
        window.set_subtitle_style(in_bars=True)
        # PGS: mpv shifts the bitmap; text would be cut off above 100, so it gets margins instead.
        assert ('sub-pos', 110) in fake.sets() and ('sub-ass-force-margins', True) in fake.sets()
        fake.clear()
        window.select_subtitle(2)    # German SRT
        window._event({'event': 'property-change', 'name': 'sid', 'data': 2})
        assert fake.sets().count(('sub-pos', 100)) == 1
        window._event({'event': 'property-change', 'name': 'sid', 'data': 2})
        assert fake.sets().count(('sub-pos', 100)) == 1      # only changes are sent
        assert window.settings.value('subtitles/position_bars') in (True, 'true')
        assert '--sub-ass-force-margins=yes' in view.arguments()
    finally:
        window.close()
    keys = window.settings.allKeys()
    assert {'subtitles/scale', 'subtitles/position', 'subtitles/position_bars'} <= set(keys)
    assert all(any(k.startswith(p) and o == 'E' for p, o in RESERVED_SETTINGS.items())
               for k in keys if k.startswith(('subtitles/scale', 'subtitles/position', 'screenshot/')))


def test_picture_modes_crop_from_the_coded_size_and_are_per_file(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        options = loadfile(fake)[4]
        # Every view key is a loadfile option: file-local, so mpv undoes runtime changes when the file ends.
        assert {k: options[k] for k in ('video-crop', 'panscan', 'video-zoom', 'video-aspect-override',
                                        'secondary-sid', 'ab-loop-a', 'ab-loop-b')} == {
            'video-crop': '', 'panscan': '0', 'video-zoom': '0', 'video-aspect-override': 'no',
            'secondary-sid': 'no', 'ab-loop-a': 'no', 'ab-loop-b': 'no'}
        params(window)
        fake.clear()
        press(window, K.Key_W)
        assert ('panscan', '1') in fake.sets() and texts(fake)[-1] == 'Picture: Fill'
        press(window, K.Key_W)
        assert ('video-crop', '3840x1606+0+277') in fake.sets() and ('panscan', '0') in fake.sets()
        assert texts(fake)[-1] == 'Picture: Crop 2.39:1'
        fake.clear()
        params(window)       # the same coded size: nothing re-sent
        assert not [s for s in fake.sets() if s[0] == 'video-crop']
        view.nudge_zoom(1)
        assert ('video-zoom', '0.1') in fake.sets() and texts(fake)[-1] == 'Zoom 107 %'
        menu = window.settings_menu
        menu.main()
        assert dict((r[0], r[1]) for r in menu.video_rows())['Picture size'] == 'Crop 2.39:1 · 107 %'
        assert dict((r[0], r[1]) for r in menu.main_rows())['Video'] == 'Crop 2.39:1 · 107 %'
        menu.hide()
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        assert window.library.entry(files['Ep 1.mkv']).extras['view'] == {
            'mode': 'crop-2.39', 'zoom': 0.1, 'crop': '3840x1606+0+277'}

        window.open_path(files['Ep 2.mkv'])     # another file starts at Fit
        options = loadfile(fake)[4]
        assert options['video-crop'] == '' and options['panscan'] == '0' and view.mode == 'fit'
        load(window, fake, files['Ep 2.mkv'], open=False)
        params(window, {**UHD, 'w': 1920, 'h': 800, 'dw': 1920, 'dh': 800})
        fake.clear()
        view.set_mode('crop-2.39')
        assert ('video-crop', '') in fake.sets() and texts(fake)[-1] == 'Picture: Crop 2.39:1 · nothing to crop'

        window.open_path(files['Ep 1.mkv'])     # resumed: its crop from the first frame
        options = loadfile(fake)[4]
        assert options['video-crop'] == '3840x1606+0+277' and options['video-zoom'] == '0.1'
        load(window, fake, files['Ep 1.mkv'], open=False)
        fake.clear()
        params(window)
        assert not [s for s in fake.sets() if s[0] == 'video-crop']
        # Reopening the file after a renderer restart keeps its view.
        window.open_source(resume=True)
        assert loadfile(fake)[4]['video-crop'] == '3840x1606+0+277'
        load(window, fake, files['Ep 1.mkv'], open=False)
        params(window)
        view.set_aspect('4:3')
        assert ('video-aspect-override', '4:3') in fake.sets()
        assert ('video-crop', '3840x1206+0+477') in fake.sets()   # the crop follows the overridden shape
        window.close_file()
        assert view.mode == 'fit' and view.video is None
    finally:
        window.close()


SCOPE_BOUNDS = (0, 3839, 276, 1883)     # what is not black in a 2.39:1 film in UHD (test_crop_check)
FULL_BOUNDS = (0, 3839, 0, 2159)


def auto_checks(view, monkeypatch):
    """Auto crop's check on, with no helper mpv: the starts are recorded, the test gives the verdicts."""
    from luxacris import crop_check
    monkeypatch.setattr(crop_check, 'ENABLED', True)
    starts, check = [], view.crop_check

    def start(path, vid=None, edition=None):
        starts.append((path, vid) if edition is None else (path, vid, edition))
        check.key = (*file_key(path), vid, edition)
        return True
    monkeypatch.setattr(check, 'start', start)
    return starts


def found(*places, failure='', seconds=4.2, size=(3840, 2160), opening=None):
    """A check's verdict: the places' bounds read on a picture of `size`, the file's start at `opening` (None: at
    `size`)."""
    from luxacris.crop_check import Verdict
    return Verdict(tuple(places), failure, seconds, () if failure else (size,) * len(places),
                   None if failure else opening or size)


def crops(fake):
    return [value for name, value in fake.sets() if name == 'video-crop']


def auto_lines(view):
    return [line for _, line in view.log_lines if line.startswith('Player: Auto crop')]


def test_auto_crop_crops_the_bars_its_check_found_and_the_next_videos_start_at_it(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    ep1, ep2 = (str(files[name].resolve()) for name in ('Ep 1.mkv', 'Ep 2.mkv'))
    menu = window.settings_menu
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window)
        assert starts == []                         # Fit looks for nothing
        for _ in range(4):
            press(window, K.Key_W)                  # Fill, Crop 2.39:1, Crop 1.85:1, Auto crop
        assert view.mode == 'auto' and starts == [(ep1, 1)] and view.crop_check.running
        assert crops(fake)[-1] == '' and texts(fake)[-1] == 'Picture: Auto crop · checking…'
        assert window.settings.value('view/auto_crop') in (True, 'true')
        menu.main()
        assert dict((r[0], r[1]) for r in menu.video_rows())['Picture size'] == 'Auto crop · checking…'
        menu.hide()
        fake.clear()
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert crops(fake) == ['3840x1608+0+276'] and not view.crop_check.running
        assert view.view_text() == 'Auto crop · 2.39:1'
        assert texts(fake) == ['Picture: Auto crop · 2.39:1']        # the OSD said 'checking…': it says this
        assert auto_lines(view) == [
            'Player: Auto crop: 2.39:1 (3840x1608+0+276) · 10 places, 10 with a picture in 4.2 s']
        params(window)                              # the same picture: nothing sent again, nothing looked for
        assert crops(fake) == ['3840x1608+0+276'] and len(starts) == 1
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        assert window.library.entry(files['Ep 1.mkv']).extras['view'] == {
            'mode': 'auto', 'crop': '3840x1608+0+276',
            'auto': {'size': [3840, 2160], 'time': file_key(ep1)[2], 'vid': 1, 'edition': None}}

        window.open_path(files['Ep 2.mkv'])         # the next video starts at Auto crop
        assert view.mode == 'auto' and loadfile(fake)[4]['video-crop'] == '' and not view.crop_check.running
        load(window, fake, files['Ep 2.mkv'], open=False)
        assert len(starts) == 1                     # looked for once its picture is known
        params(window)
        assert starts == [(ep1, 1), (ep2, 1)]
        fake.clear()
        view.crop_check._emit(found(*[FULL_BOUNDS] * 10))
        assert crops(fake) == [] and view.view_text() == 'Auto crop · no black bars'
        assert auto_lines(view)[-1] == 'Player: Auto crop: no black bars · 10 places, 10 with a picture in 4.2 s'

        window.open_path(files['Ep 1.mkv'])         # resumed: the crop found, from the first frame
        assert loadfile(fake)[4]['video-crop'] == '3840x1608+0+276'
        load(window, fake, files['Ep 1.mkv'], open=False)
        fake.clear()
        params(window)
        assert len(starts) == 2 and crops(fake) == [] and view.view_text() == 'Auto crop · 2.39:1'

        view.set_mode('fit')                        # Fit: the next videos start at Fit again
        assert crops(fake) == [''] and window.settings.value('view/auto_crop') in (False, 'false')
        window.open_path(files['Ep 10.mkv'])
        load(window, fake, files['Ep 10.mkv'], open=False)
        params(window)
        assert view.mode == 'fit' and len(starts) == 2
    finally:
        window.close()


def test_auto_crop_says_why_it_crops_nothing_and_passing_it_by_sets_nothing(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        view.set_mode('auto')                       # no picture yet: nothing looked for, nothing to say
        assert starts == [] and texts(fake)[-1] == 'Picture: Auto crop'
        params(window)
        assert len(starts) == 1
        view.crop_check._emit(found(failure='the check took longer than 60 s', seconds=60.0))
        assert view.view_text() == 'Auto crop · not checked: the check took longer than 60 s'
        assert auto_lines(view) == ['Player: Auto crop: not checked: the check took longer than 60 s in 60.0 s']
        params(window, {**UHD, 'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080})   # another picture: not again
        assert len(starts) == 1 and crops(fake)[-1] == ''
        view.set_mode('fill')                       # only Fit takes Auto crop back for the next videos
        assert window.settings.value('view/auto_crop') in (True, 'true')

        window.open_path(files['Ep 2.mkv'])
        assert view.mode == 'auto'
        load(window, fake, files['Ep 2.mkv'], open=False)
        params(window)
        assert len(starts) == 2 and view.crop_check.running
        window.open_path(files['Ep 10.mkv'])        # a check still running is stopped by the next video
        assert not view.crop_check.running
        load(window, fake, files['Ep 10.mkv'], open=False)
        params(window)
        assert len(starts) == 3 and view.crop_check.running
        window.close_file()                         # and by closing the video
        assert not view.crop_check.running and view.auto_verdict is None

        window.open_stream('https://example.com/film.m3u8')     # a stream is not looked at: it opens at Fit,
        for message in ({'event': 'start-file'}, {'event': 'file-loaded'},     # Auto crop greyed with the reason
                        {'event': 'property-change', 'name': 'track-list', 'data': AUDIO}):
            window._event(message)
        params(window)
        assert view.mode == 'fit' and len(starts) == 3
        auto = next(r for r in view.view_rows('view') if r.get('change') == {'mode': 'auto'})
        assert (auto['value'], auto['enabled']) == ('Not checked: not a file on this PC', False)
        view.set_mode('auto')
        assert view.mode == 'fit'
        view.set_mode('crop-1.85')
        press(window, K.Key_W)                      # W passes Auto crop on the way to Fit
        assert texts(fake)[-1] == 'Picture: Fit' and view.mode == 'fit'
        assert window.settings.value('view/auto_crop') in (True, 'true'), 'the films\' choice, not the stream\'s'
        window.open_path(files['Ep 1.mkv'])
        load(window, fake, files['Ep 1.mkv'], open=False)
        view.set_mode('auto')
        press(window, K.Key_W)                      # from Auto crop on a file W wraps to Fit: the next videos at Fit
        assert view.mode == 'fit' and window.settings.value('view/auto_crop') in (False, 'false')
    finally:
        window.close()


def test_auto_crops_stored_crop_holds_for_the_file_picture_and_track_it_was_found_on(tmp_path, monkeypatch,
                                                                                       media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    ep1 = files['Ep 1.mkv']

    def played():
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        window.close_file()
    try:
        load(window, fake, ep1)
        view.set_mode('auto', False)
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        played()
        # Written again since, at the same size (the library knows a file by its size): checked again.
        stat = os.stat(ep1)
        os.utime(ep1, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10 ** 9))
        window.open_path(ep1)
        assert view.mode == 'auto' and loadfile(fake)[4]['video-crop'] == ''
        load(window, fake, ep1, open=False)
        params(window)
        assert len(starts) == 2
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        played()
        second = [{**AUDIO[0], 'id': 2}, *AUDIO[1:]]
        window.open_path(ep1)                       # as it was found: its crop from the first frame...
        assert loadfile(fake)[4]['video-crop'] == '3840x1608+0+276'
        load(window, fake, ep1, open=False, tracks=second)
        fake.clear()
        params(window)                              # ...but another video track plays: checked again
        assert crops(fake) == [''] and len(starts) == 3 and view.view_text() == 'Auto crop · checking…'
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert crops(fake) == ['', '3840x1608+0+276']
        played()
        window.open_path(ep1)
        assert loadfile(fake)[4]['video-crop'] == '3840x1608+0+276'
        load(window, fake, ep1, open=False, tracks=second)
        fake.clear()
        params(window, {**UHD, 'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080})     # another picture size
        assert crops(fake) == [''] and len(starts) == 4 and view.view_text() == 'Auto crop · checking…'
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))          # a verdict read at another size
        assert crops(fake) == [''] and view.view_text() == 'Auto crop · checked at another picture size'
        assert auto_lines(view)[-1] == ('Player: Auto crop: 3840x1608+0+276 · 10 places, 10 with a picture '
                                        'in 4.2 s')
    finally:
        window.close()


def test_auto_crop_checks_each_video_track_and_edition_apart(tmp_path, monkeypatch, media):
    from luxacris.local_disc import feature_of
    from test_local_disc import editions
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    ep1, ep2 = (str(files[name].resolve()) for name in ('Ep 1.mkv', 'Ep 2.mkv'))
    first = [{**AUDIO[0], 'selected': True}, {**AUDIO[0], 'id': 2, 'selected': False}, *AUDIO[1:]]
    second = [{**AUDIO[0], 'selected': False}, {**AUDIO[0], 'id': 2, 'selected': True}, *AUDIO[1:]]

    def tracks(data):
        window._event({'event': 'property-change', 'name': 'track-list', 'data': data})
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=first)
        view.set_mode('auto', False)
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert starts == [(ep1, 1)] and crops(fake)[-1] == '3840x1608+0+276'
        tracks(second)                              # the second video track: its own check
        assert starts == [(ep1, 1), (ep1, 2)] and crops(fake)[-1] == '' and view.auto_verdict is None
        tracks(first)                               # back while it runs: its verdict is not the first's
        view.crop_check._emit(found(*[(0, 3839, 140, 2019)] * 10))
        assert starts[-1] == (ep1, 1) and '3840x1880+0+140' not in crops(fake)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert crops(fake)[-1] == '3840x1608+0+276'

        window.library.record(ep2, 120, 3000, extras={'edition': 1})
        window.open_path(files['Ep 2.mkv'])
        load(window, fake, files['Ep 2.mkv'], open=False)
        params(window)
        assert starts[-1] == (ep2, 1, 1)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert crops(fake)[-1] == '3840x1608+0+276'
        editions(window, current=1)
        feature_of(window).select_edition(2)
        assert view.auto_verdict is None and loadfile(fake)[4]['video-crop'] == ''
        load(window, fake, files['Ep 2.mkv'], open=False)
        params(window)
        assert starts[-1] == (ep2, 1, 2)
    finally:
        window.close()


@pytest.mark.parametrize('named', [False, True], ids=['before-editions', 'after-editions'])
def test_renderer_reopen_keeps_the_edition_and_its_auto_crop(tmp_path, monkeypatch, media, named):
    from test_local_disc import editions
    path = media[1]['Ep 1.mkv']
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    crop = '3840x1608+0+276'
    try:
        window.library.record(path, 120, 3000, extras={'edition': 0})
        load(window, fake, path)
        editions(window, current=0)
        view.set_mode('auto', False)
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert view.crop == crop
        load(window, fake, path)
        assert loadfile(fake)[4]['edition'] == '0'
        if named:
            editions(window, current=0)
        window.open_source(resume=True)
        options = loadfile(fake)[4]
        assert options['edition'] == '0' and options['video-crop'] == crop
        load(window, fake, None, open=False)
        editions(window, current=0)
        params(window)
        assert view.crop == crop and starts == [(str(path), 1, 0)]
    finally:
        window.close()


def test_auto_crop_says_its_verdict_keeps_it_through_the_aspect_and_stops_when_left(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    menu = window.settings_menu

    def rows():
        return [b.accessibleName() for b in menu.body.findChildren(QPushButton) if b.accessibleName()]
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window)
        view.set_mode('crop-1.85')
        press(window, K.Key_W)                      # Auto crop: its check runs
        assert view.mode == 'auto' and len(starts) == 1 and view.crop_check.running
        press(window, K.Key_W)                      # passed by on the way to Fit: its check stops
        assert view.mode == 'fit' and not view.crop_check.running
        view.set_mode('auto')
        assert len(starts) == 2 and texts(fake)[-1] == 'Picture: Auto crop · checking…'
        menu.options('view')
        assert 'Auto crop checking…' in rows()
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert texts(fake)[-1] == 'Picture: Auto crop · 2.39:1'
        menu.options('view')
        assert 'Auto crop 2.39:1' in rows() and 'Fit' in rows()
        view.set_aspect('16:9')                     # the aspect changes the shape, not the crop found
        assert view.crop == '3840x1608+0+276' and crops(fake)[-1] == '3840x1608+0+276'
        view.set_mode('auto', False)
        view.set_mode('fit', False)
        view.set_mode('auto', False)                # chosen from the page: no OSD
        shown = len(texts(fake))
        view.auto_verdict = None
        params(window)
        assert view.crop_check.running and len(starts) == 3
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert len(texts(fake)) == shown
        view.auto_verdict = None
        params(window)
        assert view.crop_check.running
        window.close()                              # closing the player stops its check
        assert not view.crop_check.running
    finally:
        window.close()


def test_auto_crop_does_not_check_a_disc_or_a_still_picture(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        view.set_mode('auto', False)                # the next videos start at it
        window.close_file()
        cover = [{'type': 'video', 'id': 1, 'codec': 'mjpeg', 'image': True, 'albumart': True, 'selected': True},
                 *AUDIO[1:]]
        load(window, fake, files['Ep 2.mkv'], tracks=cover)
        params(window, {**UHD, 'w': 600, 'h': 600, 'dw': 600, 'dh': 600})
        assert view.mode == 'auto' and starts == []
        assert view.view_text() == 'Auto crop · not checked: a still picture'
    finally:
        window.close()


def test_auto_crop_is_greyed_where_the_open_finds_on_the_disk_it_cannot_look(tmp_path, monkeypatch, media):
    """What only the disk tells, a file on a mapped network drive or an edit list, the open reads on its own thread
    (local_open: field_check.Video): Auto crop is greyed with the reason as the file opens, the file opens at Fit
    where Auto crop is the films' choice, W passes it, and a Fit there leaves that choice; the next file on this PC
    opens at Auto crop."""
    from luxacris import field_check
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch, settings={'view/auto_crop': True})
    starts = auto_checks(view, monkeypatch)
    share = os.path.normcase(str(files['Ep 2.mkv'].resolve()))
    monkeypatch.setattr(field_check, '_drive_type',             # Ep 2 on a mapped share
                        lambda path: field_check.DRIVE_REMOTE if os.path.normcase(path) == share else 0)
    edl = folder / 'Parts.mkv'
    edl.write_bytes(b'# mpv EDL v0\n' + bytes(64))
    try:
        for path, reason in ((files['Ep 2.mkv'], 'a network drive'), (edl, 'an edit list')):
            load(window, fake, path)
            params(window)
            assert view.mode == 'fit' and starts == [], reason
            auto = next(r for r in view.view_rows('view') if r.get('change') == {'mode': 'auto'})
            assert (auto['value'], auto['enabled']) == (f'Not checked: {reason}', False)
            view.set_mode('auto')
            assert view.mode == 'fit'
            view.set_mode('crop-1.85')
            press(window, K.Key_W)                  # W passes Auto crop on the way to Fit
            assert view.mode == 'fit'
            assert window.settings.value('view/auto_crop') in (True, 'true'), reason
        load(window, fake, files['Ep 1.mkv'])
        assert view.mode == 'auto' and not view.auto_cannot
    finally:
        window.close()



def test_auto_crop_checks_a_picture_known_before_its_file_was_loaded(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch, settings={'view/auto_crop': True})
    starts = auto_checks(view, monkeypatch)
    ep1 = str(files['Ep 1.mkv'].resolve())
    try:
        window.open_path(files['Ep 1.mkv'])         # the first video of the session starts at Auto crop
        assert view.mode == 'auto'
        listed(window)
        window._event({'event': 'start-file'})
        params(window)                              # before file-loaded
        assert starts == []
        window._event({'event': 'file-loaded'})
        assert starts == []
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        assert starts == [(ep1, 1)]
        window.video_params = None                  # its picture not known again (a reload)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert auto_lines(view) == ['Player: Auto crop: 3840x1608+0+276 · 10 places, 10 with a picture in 4.2 s']
        params(window)
        assert crops(fake)[-1] == '3840x1608+0+276' and view.view_text() == 'Auto crop · 2.39:1'
    finally:
        window.close()


def test_auto_crop_waits_for_the_playing_video_track(tmp_path, monkeypatch, media):
    """The picture is known before the track list: the check waits for the track playing, then checks it."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch, settings={'view/auto_crop': True})
    starts = auto_checks(view, monkeypatch)
    ep1 = str(files['Ep 1.mkv'].resolve())
    try:
        window.open_path(files['Ep 1.mkv'])
        listed(window)
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        params(window)                              # the picture before the track list
        assert window.selected_video() is None and starts == []
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        assert starts == [(ep1, 1)]
    finally:
        window.close()


def test_a_stored_auto_crop_record_holds_only_as_the_player_writes_it(tmp_path):
    """Auto crop's record stored with a file is read only where each field is what the player writes: the
    picture's size, the file's time, the video track (an id, or none for mpv's default) and the edition playing."""
    clip = tmp_path / 'a.mkv'
    clip.write_bytes(b'x' * 10)
    key = file_key(str(clip))
    time = key[2]
    good = {'size': [3840, 2160], 'time': time, 'vid': 1, 'edition': None}
    crop = '3840x1608+0+276'
    assert local_view.stored_crop(crop, good, key, None) == local_view.StoredCrop(crop, (3840, 2160), time, 1, None)
    assert local_view.stored_crop(crop, {**good, 'vid': None}, key, None).vid is None
    assert local_view.stored_crop(crop, {**good, 'edition': 2}, key, 2).edition == 2
    for bad in ({'vid': '1'}, {'vid': True}, {'vid': 1.0}, {'edition': 2}, {'time': time + 1}, {'time': None},
                {'size': [3840]}, {'size': [3840, '2160']}, {'size': (3840, 2160)}):
        assert local_view.stored_crop(crop, {**good, **bad}, key, None) is None, bad
    assert local_view.stored_crop(crop, good, key, 2) is None                   # another edition plays
    assert local_view.stored_crop(crop, good, None, None) is None               # a file the open could not read
    assert local_view.stored_crop('', good, key, None) is None


def test_a_shapes_stored_crop_is_not_auto_crops(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window)
        view.set_mode('crop-2.39', False)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        window.close_file()
        window.open_path(files['Ep 1.mkv'])
        assert loadfile(fake)[4]['video-crop'] == '3840x1606+0+277'
        load(window, fake, files['Ep 1.mkv'], open=False)
        params(window)
        view.set_mode('auto', False)                # the shape's crop is not one Auto crop found
        assert crops(fake)[-1] == '' and len(starts) == 1
    finally:
        window.close()


def test_auto_crop_stores_no_crop_for_a_file_of_several_video_tracks(tmp_path, monkeypatch, media):
    """The next opening sends a stored crop before its video track is known: with several moving tracks it
    would reach whichever plays, so such a file is checked again each time it opens. A cover is no track to
    crop: a file of one moving track and a cover keeps its crop."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    ep1, ep2 = files['Ep 1.mkv'], files['Ep 2.mkv']
    second = [{**AUDIO[0], 'selected': False}, {**AUDIO[0], 'id': 2, 'selected': True}, *AUDIO[1:]]
    cover = [AUDIO[0], {'type': 'video', 'id': 2, 'codec': 'mjpeg', 'image': True, 'albumart': True}, *AUDIO[1:]]

    def played():
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        window.close_file()
    try:
        load(window, fake, ep1, tracks=second)
        view.set_mode('auto', False)
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert starts == [(str(ep1.resolve()), 2)] and crops(fake)[-1] == '3840x1608+0+276'
        played()
        assert window.library.entry(ep1).extras['view'] == {'mode': 'auto'}
        window.open_path(ep1)
        assert view.mode == 'auto' and loadfile(fake)[4]['video-crop'] == ''
        load(window, fake, ep1, open=False, tracks=second)
        params(window)
        assert len(starts) == 2 and view.crop_check.running
        window.close_file()

        load(window, fake, ep2, tracks=cover)
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        played()
        assert window.library.entry(ep2).extras['view'] == {
            'mode': 'auto', 'crop': '3840x1608+0+276',
            'auto': {'size': [3840, 2160], 'time': file_key(str(ep2))[2], 'vid': 1, 'edition': None}}
        window.open_path(ep2)
        assert loadfile(fake)[4]['video-crop'] == '3840x1608+0+276'
    finally:
        window.close()


def test_auto_crop_checks_the_open_file_again_where_it_was_written_since(tmp_path, monkeypatch, media):
    """The file playing opened again without closing it keeps its crop and verdict; written since at the same
    size (the library knows a file by its size), its crop is not sent and it is checked again."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    ep1 = files['Ep 1.mkv']
    try:
        load(window, fake, ep1)
        view.set_mode('auto', False)
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window.open_path(ep1)                       # as it is: its crop, no check
        assert loadfile(fake)[4]['video-crop'] == '3840x1608+0+276'
        load(window, fake, ep1, open=False)
        params(window)
        assert len(starts) == 1 and view.view_text() == 'Auto crop · 2.39:1'
        stat = os.stat(ep1)
        os.utime(ep1, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10 ** 9))
        window.open_path(ep1)                       # written since
        assert view.mode == 'auto' and loadfile(fake)[4]['video-crop'] == ''
        load(window, fake, ep1, open=False)
        params(window)
        assert len(starts) == 2 and view.view_text() == 'Auto crop · checking…'
    finally:
        window.close()


def test_auto_crop_checks_a_moving_track_chosen_after_a_still_one(tmp_path, monkeypatch, media):
    """A still picture is not checked; the moving track chosen after it is. A track mpv names album art alone
    is a still picture too."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    ep1 = str(files['Ep 1.mkv'].resolve())
    cover = {'type': 'video', 'id': 1, 'codec': 'mjpeg', 'image': True, 'albumart': True}
    moving = {**AUDIO[0], 'id': 2}
    try:
        load(window, fake, files['Ep 1.mkv'],
             tracks=[{**cover, 'selected': True}, {**moving, 'selected': False}, *AUDIO[1:]])
        view.set_mode('auto', False)
        params(window, {**UHD, 'w': 600, 'h': 600, 'dw': 600, 'dh': 600})
        assert starts == [] and view.view_text() == 'Auto crop · not checked: a still picture'
        window._event({'event': 'property-change', 'name': 'track-list',
                       'data': [{**cover, 'selected': False}, {**moving, 'selected': True}, *AUDIO[1:]]})
        assert starts == [(ep1, 2)] and view.view_text() == 'Auto crop · checking…'
        window.close_file()
        art = {'type': 'video', 'id': 1, 'codec': 'png', 'image': False, 'albumart': True, 'selected': True}
        load(window, fake, files['Ep 2.mkv'], tracks=[art, *AUDIO[1:]])
        params(window, {**UHD, 'w': 600, 'h': 600, 'dw': 600, 'dh': 600})
        assert len(starts) == 1 and view.view_text() == 'Auto crop · not checked: a still picture'
    finally:
        window.close()


def test_auto_crop_of_a_file_of_several_editions_is_stored_with_the_edition_playing(tmp_path, monkeypatch, media):
    """Opened without choosing, the file plays mpv's default edition, which the Discs feature stores and the next
    opening asks for: the crop is stored with that edition, and it holds then. A file of one edition has none
    to choose: its crop is stored with none."""
    from test_local_disc import EDITIONS, editions
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    ep1 = files['Ep 1.mkv']
    try:
        load(window, fake, ep1)
        editions(window)                            # three editions, the first playing
        view.set_mode('auto', False)
        params(window)
        assert starts == [(str(ep1.resolve()), 1)]   # mpv's default: no edition asked for
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        extras = window.library.entry(ep1).extras
        assert extras['edition'] == 0 and extras['view']['auto']['edition'] == 0
        window.close_file()
        window.open_path(ep1)                       # the edition stored is asked for: the crop holds
        options = loadfile(fake)[4]
        assert options['edition'] == '0' and options['video-crop'] == '3840x1608+0+276'
        load(window, fake, ep1, open=False)
        editions(window)
        params(window)
        assert len(starts) == 1 and view.view_text() == 'Auto crop · 2.39:1'
        window.close_file()

        ep2 = files['Ep 2.mkv']
        load(window, fake, ep2)
        editions(window, items=EDITIONS[:1])
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        extras = window.library.entry(ep2).extras
        assert 'edition' not in extras and extras['view']['auto']['edition'] is None
        window.close_file()
        window.open_path(ep2)
        options = loadfile(fake)[4]
        assert 'edition' not in options and options['video-crop'] == '3840x1608+0+276'
    finally:
        window.close()


def test_w_says_auto_crops_verdict_where_its_check_waits_for_the_video_track(tmp_path, monkeypatch, media):
    """Chosen while the picture is known and its track not yet: the OSD says 'checking…', then the verdict."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    ep1 = str(files['Ep 1.mkv'].resolve())
    try:
        window.open_path(files['Ep 1.mkv'])
        listed(window)
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        params(window)                              # the picture before the track list
        view.set_mode('crop-1.85')
        press(window, K.Key_W)
        assert view.mode == 'auto' and starts == [] and texts(fake)[-1] == 'Picture: Auto crop · checking…'
        assert view.view_text() == 'Auto crop · checking…'
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        assert starts == [(ep1, 1)]
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert texts(fake)[-1] == 'Picture: Auto crop · 2.39:1'
    finally:
        window.close()


def test_w_says_auto_crops_state_once_known_where_it_is_chosen_before_the_picture(tmp_path, monkeypatch, media):
    """Chosen while the video track is known and the picture not yet, the OSD names Auto crop alone, says nothing
    while the check runs, then its verdict."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    ep1 = str(files['Ep 1.mkv'].resolve())
    try:
        window.open_path(files['Ep 1.mkv'])
        listed(window)
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        view.set_mode('crop-1.85')
        press(window, K.Key_W)
        assert view.mode == 'auto' and starts == [] and texts(fake)[-1] == 'Picture: Auto crop'
        said = len(texts(fake))
        params(window)
        assert starts == [(ep1, 1)] and len(texts(fake)) == said       # checking: said once known
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert texts(fake)[-1] == 'Picture: Auto crop · 2.39:1' and len(texts(fake)) == said + 1
    finally:
        window.close()


def test_w_says_why_auto_crop_checks_nothing_where_the_track_turns_out_a_still_picture(tmp_path, monkeypatch,
                                                                                        media):
    """Chosen while the picture is known and its track not yet, the OSD says 'checking…'; a track list that shows
    a still picture ends it, and the OSD says so."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    cover = [{'type': 'video', 'id': 1, 'codec': 'mjpeg', 'image': True, 'albumart': True, 'selected': True},
             *AUDIO[1:]]
    try:
        window.open_path(files['Ep 1.mkv'])
        listed(window)
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        params(window, {**UHD, 'w': 600, 'h': 600, 'dw': 600, 'dh': 600})
        view.set_mode('crop-1.85')
        press(window, K.Key_W)
        assert texts(fake)[-1] == 'Picture: Auto crop · checking…'
        window._event({'event': 'property-change', 'name': 'track-list', 'data': cover})
        assert starts == [] and texts(fake)[-1] == 'Picture: Auto crop · not checked: a still picture'
        said = len(texts(fake))
        params(window, {**UHD, 'w': 600, 'h': 600, 'dw': 600, 'dh': 600})
        assert len(texts(fake)) == said                                 # said once
    finally:
        window.close()


def test_auto_crop_stores_no_crop_for_a_file_that_starts_at_another_picture_size(tmp_path, monkeypatch, media):
    """mpv draws a file's first frames with a crop sent as it opens, before the player hears their size: a
    recording that starts at another size (an advert) would show them cropped. Such a file's crop is not stored
    and it is checked again at each opening; this session's crop stands."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    ep1 = files['Ep 1.mkv']
    try:
        load(window, fake, ep1)
        view.set_mode('auto', False)
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10, opening=(1920, 1080)))
        assert crops(fake)[-1] == '3840x1608+0+276'
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        assert window.library.entry(ep1).extras['view'] == {'mode': 'auto'}
        window.close_file()
        window.open_path(ep1)
        assert view.mode == 'auto' and loadfile(fake)[4]['video-crop'] == ''
        load(window, fake, ep1, open=False)
        params(window)
        assert len(starts) == 2 and view.crop_check.running
    finally:
        window.close()


def test_auto_crops_record_keeps_the_edition_its_check_asked_for(tmp_path, monkeypatch, media):
    """A check of an edition asked for keeps that edition with the crop, the one the next opening asks for; a
    check of mpv's default (none asked for) keeps the edition playing."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    monkeypatch.setattr(local_view, 'playing_edition', lambda window: 0)
    key = (*file_key(str(files['Ep 1.mkv'])), 1, 2)
    try:
        view.auto_verdict, view.auto_of, view.auto_alone = found(*[SCOPE_BOUNDS] * 10), key, True
        assert view._auto_record()['edition'] == 2
        view.auto_of = (*key[:4], None)
        assert view._auto_record()['edition'] == 0
    finally:
        window.close()


def test_auto_crop_counts_a_track_marked_only_album_art_as_no_moving_track(tmp_path, monkeypatch, media):
    """mpv marks an attached picture `albumart`; one without `image` is still a cover, not a moving track: the
    file's crop is stored."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    auto_checks(view, monkeypatch)
    ep2 = files['Ep 2.mkv']
    cover = [AUDIO[0], {'type': 'video', 'id': 2, 'codec': 'mjpeg', 'albumart': True}, *AUDIO[1:]]
    try:
        load(window, fake, ep2, tracks=cover)
        view.set_mode('auto', False)
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        assert window.library.entry(ep2).extras['view']['crop'] == '3840x1608+0+276'
    finally:
        window.close()


def test_a_stored_auto_crop_holds_only_in_mpvs_shape(tmp_path, monkeypatch, media):
    """A stored crop that is not mpv's WxH+X+Y (written by hand, or by another program) is not sent."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    ep1 = files['Ep 1.mkv']
    try:
        load(window, fake, ep1)
        view.set_mode('auto', False)
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        window.close_file()
        extras = window.library.entry(ep1).extras
        for crop in ('3840x1608+0', '0x1608+0+276', '3840x1608+0+276 ', 'no', 3840, '3840x1608+0+276'):
            window.library.record(ep1, 120.0, 1000.0, extras={**extras, 'view': {**extras['view'], 'crop': crop}})
            window.open_path(ep1)
            wanted = crop if crop == '3840x1608+0+276' else ''
            assert loadfile(fake)[4]['video-crop'] == wanted, crop
            window.close_file()
        assert len(starts) == 1
    finally:
        window.close()


def test_a_stored_auto_crop_of_another_picture_size_is_taken_back_before_the_track_is_known(tmp_path, monkeypatch,
                                                                                            media):
    """The stored crop goes with loadfile; the picture known before its track: of the size it was found on,
    it stays; of another size, it is taken back at once, and the track is checked once known."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    ep1 = files['Ep 1.mkv']

    def reopened(picture):
        window.open_path(ep1)
        assert loadfile(fake)[4]['video-crop'] == '3840x1608+0+276'
        listed(window)
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        fake.clear()
        params(window, picture)                     # the picture before the track list
        sent = crops(fake)
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        return sent
    try:
        load(window, fake, ep1)
        view.set_mode('auto', False)
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        window.close_file()
        assert reopened(UHD) == [] and len(starts) == 1 and view.crop == '3840x1608+0+276'
        window.close_file()
        assert reopened({**UHD, 'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080}) == ['']
        assert len(starts) == 2 and view.crop == ''
    finally:
        window.close()


def test_second_subtitles_cycle_text_first_and_are_remembered(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=TEXT_TRACKS)
        assert window.subtitles.currentData() == 1      # the PGS is primary
        fake.clear()
        press(window, K.Key_S, M.ShiftModifier)
        assert ('secondary-sid', 2) in fake.sets() and texts(fake)[-1] == 'Second subtitles: German · SRT'
        press(window, K.Key_S, M.ShiftModifier)
        assert window.secondary_sid == 3
        press(window, K.Key_S, M.ShiftModifier)
        assert ('secondary-sid', 'no') in fake.sets() and texts(fake)[-1] == 'Second subtitles off'
        press(window, K.Key_S, M.ShiftModifier)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        assert window.library.entry(files['Ep 1.mkv']).extras == {'secondary_sid': 2}
        window.open_path(files['Ep 2.mkv'])
        assert loadfile(fake)[4]['secondary-sid'] == 'no'
        window.open_path(files['Ep 1.mkv'])
        assert loadfile(fake)[4]['secondary-sid'] == '2'
        load(window, fake, files['Ep 1.mkv'], tracks=TEXT_TRACKS, open=False)

        # Picking the second subtitles as the main ones swaps (mpv refuses a track shown twice).
        menu = window.settings_menu
        menu.open_page('subtitles')
        names = [b.accessibleName() for b in menu.body.findChildren(QPushButton)]
        assert 'Second subtitles German · SRT' in names and 'Size and position 100 %' in names
        assert names[1].startswith('Track ') and names[2] == 'Second subtitles German · SRT'   # Track's sibling
        fake.clear()
        menu.options('sub_track')
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == 'German · SRT').click()
        assert fake.sets()[:3] == [('secondary-sid', 'no'), ('sid', 2), ('secondary-sid', 1)]   # the order mpv takes
        assert window.secondary_sid == 1 and menu.page == 'subtitles'
        menu.options('sub_second')
        names = [b.accessibleName() for b in menu.body.findChildren(QPushButton)]
        assert names == ['Second subtitles', 'Off', 'French · ASS', 'English · PGS · Forced']
        menu.hide()
    finally:
        window.close()


def test_screenshots_go_async_into_the_folder(tmp_path, monkeypatch, media):
    folder, files = media
    selected = tmp_path / 'selected' / '100% Gallery'
    window, fake, view, shots = view_window(tmp_path, monkeypatch, settings={'screenshot/folder': str(selected)})

    def answer(error='success'):        # mpv's answer for each shot out (one at a time: the next is asked after it)
        while view.shots:
            window._event({'request_id': next(iter(view.shots)), 'error': error, 'data': {}})
    try:
        assert view.screenshot() is None and not shots.calls      # nothing open
        load(window, fake, files['Ep 1.mkv'])
        params(window)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 62.5})
        fake.clear()
        press(window, K.Key_S, M.ControlModifier)
        path = selected / 'Ep 1 0-01-02.500.jpg'
        # As shown: the window's picture with every effect, the file named by the template (design 11.29).
        assert shots.calls == [('screenshot', 'scaled+subtitles')] and path.parent.is_dir()
        assert fake.sets() == [('screenshot-sw', False), ('screenshot-high-bit-depth', False),
                               ('screenshot-tag-colorspace', True), ('screenshot-format', 'jpg'),
                               ('screenshot-template', str(path.with_suffix('')).replace('%', '%%'))]
        window._event({'request_id': fake.request, 'error': 'success', 'data': {'filename': str(path)}})
        assert texts(fake)[-1] == 'Screenshot saved · Ep 1 0-01-02.500.jpg' and view.last_shot == path
        press(window, K.Key_S, M.ControlModifier | M.ShiftModifier)
        assert shots.calls[-1] == ('screenshot', 'scaled')
        # A failure says mpv's reason (its log line since the shot was asked for), on the picture
        # and in the Playback log.
        window.backend._log(b'[screenshot] Error writing screenshot!')
        window._event({'request_id': fake.request, 'error': 'error running command', 'data': None})
        assert texts(fake)[-1] == 'Screenshot failed · Error writing screenshot!'
        assert window.backend.last_log.endswith('Player: Screenshot failed · Error writing screenshot!')
        # A shot mpv does not take answers why (a shot with options of its own: an option refused, or the render
        # that failed): that reason, not mpv's generic line after it.
        for data, said in (({'refused': 'image-lut', 'reason': "not an option of the screenshot's render"},
                            "image-lut refused (not an option of the screenshot's render)"),
                           ({'reason': 'no frame to render'}, 'no frame to render')):
            press(window, K.Key_S, M.ControlModifier)
            window.backend._log(b'[screenshot] Taking screenshot failed.')
            window._event({'request_id': fake.request, 'error': 'error running command', 'data': data})
            assert texts(fake)[-1] == f'Screenshot failed · {said}'
        # The next failure with no new line from mpv: never the last one's reason, nor the player's own line.
        press(window, K.Key_S, M.ControlModifier)
        window.backend.note('Player: screenshot folder checked')
        window._event({'request_id': fake.request, 'error': 'error running command', 'data': None})
        assert texts(fake)[-1] == 'Screenshot failed · error running command'
        # mpv not running: nothing is asked for, and that is said.
        window.backend.command_async = lambda *args: None
        assert view.screenshot() is None and texts(fake)[-1] == 'Screenshot failed · the video renderer is not running'
        assert view.screenshot_pair() is not None
        assert texts(fake)[-1] == 'Screenshot pair failed (both) · the video renderer is not running'
        window.backend.command_async = shots

        # HDR video on an SDR output: as shown (tone-mapped) by default; HDR PNG at the video's own size.
        params(window, {**UHD, 'gamma': 'pq', 'primaries': 'bt.2020'})
        view.screenshot()
        assert shots.calls[-1] == ('screenshot', 'scaled+subtitles') and ('screenshot-format', 'jpg') in fake.sets()
        answer('error running command')         # no JPEG made from a render that is not there
        view.set_screenshot_options(hdr='png', format='png')
        fake.clear()
        view.screenshot()
        assert shots.calls[-1] == ('screenshot', 'subtitles') and view.screenshot_value() == 'PNG · HDR · video size'
        assert ('screenshot-format', 'png') in fake.sets() and ('screenshot-high-bit-depth', True) in fake.sets()
        answer()
        window.dv_profile = 5         # needs the renderer's RPU reshaping: always as shown
        fake.clear()
        view.screenshot()
        assert shots.calls[-1] == ('screenshot', 'scaled+subtitles') and ('screenshot-high-bit-depth', False) in fake.sets()
        answer()
        window.dv_profile = None
        assert window.settings.value('screenshot/hdr') == 'png' and window.settings.value('screenshot/format') == 'png'
        # HDR video on an HDR output: a 16-bit PNG of the HDR signal as shown, whatever the format
        # and the SDR output's choice; SDR copy: the video's sRGB render in the format chosen.
        view.set_screenshot_options(format='jpg', hdr='sdr')
        window.set_display_setup(mode='hdr10')
        fake.clear()
        view.screenshot(False)
        assert shots.calls[-1] == ('screenshot', 'scaled') and ('screenshot-format', 'png') in fake.sets()
        assert ('screenshot-high-bit-depth', True) in fake.sets() and view.screenshot_value() == 'PNG · HDR as shown'
        assert ('screenshot-tag-colorspace', True) in fake.sets()
        answer()
        view.set_screenshot_options(hdr_output='sdr')
        assert window.settings.value('screenshot/hdr_output') == 'sdr'
        fake.clear()
        view.screenshot()
        assert shots.calls[-1] == ('screenshot', 'subtitles') and ('screenshot-format', 'jpg') in fake.sets()
        assert ('screenshot-high-bit-depth', False) in fake.sets() and ('screenshot-tag-colorspace', False) in fake.sets()
        assert view.screenshot_value() == 'JPEG · SDR copy · video size'
        window._event({'request_id': fake.request, 'error': 'success', 'data': {}})
        assert texts(fake)[-1].endswith('.jpg · SDR copy'), texts(fake)       # said after the shot
        view.set_screenshot_options(hdr_output='png')
        # SDR video on an HDR output: never an HDR file, an SDR copy whatever the HDR choice.
        params(window)
        fake.clear()
        view.screenshot()
        assert shots.calls[-1] == ('screenshot', 'subtitles') and ('screenshot-format', 'jpg') in fake.sets()
        assert ('screenshot-tag-colorspace', False) in fake.sets() and ('screenshot-high-bit-depth', False) in fake.sets()
        answer()
        fake.clear()
        view.screenshot_pair()
        answer()
        assert shots.calls[-2:] == [('screenshot', 'video')] * 2 and ('screenshot-format', 'png') in fake.sets()
        assert ('screenshot-tag-colorspace', False) in fake.sets()
        window.set_display_setup(mode='auto')
        window._event({'event': 'property-change', 'name': 'video-target-params', 'data': {'gamma': 'pq'}})
        assert view.hdr_output()          # Auto rendering to PQ (Windows HDR on)
        window._event({'event': 'property-change', 'name': 'video-target-params', 'data': {'gamma': 'srgb'}})
        assert not view.hdr_output()

        menu = QMenu(window)
        window.context_actions(menu)
        actions = [a.text() for a in menu.actions()]
        assert 'Screenshot\tCtrl+S' in actions and 'Open screenshot folder' in actions
        assert 'Screenshots original and processed\tAlt+S' in actions
        assert 'A-B loop: Off\tShift+L' in actions
        menu.deleteLater()
    finally:
        window.close()


def test_a_shot_of_the_hdr_signal_at_auto_is_rendered_to_mpvs_own_target(tmp_path, monkeypatch, media):
    """Design 11.29: mpv renders a screenshot to its target options, which the output format at Auto leaves to
    mpv, so a shot of the HDR signal came out in sRGB on a real Windows HDR desktop. The shot carries mpv's own
    target (video-target-params) in its command and the window's options never change; an option the plan sets (a
    peak, an HDR output format's transfer and primaries) is the window's already, and an SDR copy carries none. A
    second shot waits for the first's answer; a new mpv waits for no shot of the one before."""
    folder, files = media
    window, fake, view, shots = view_window(tmp_path, monkeypatch)

    def done(*requests):
        for request in requests:
            window._event({'request_id': request, 'error': 'success', 'data': {}})

    def target_params(gamma='pq', primaries='bt.2020', luma=1499.7):
        window._event({'event': 'property-change', 'name': 'video-target-params',
                       'data': {'gamma': gamma, 'primaries': primaries, 'max-luma': luma}})
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window, {**UHD, 'gamma': 'pq', 'primaries': 'bt.2020'})
        target_params()
        assert window.display.setup.mode == 'auto' and view.hdr_output()
        target = {'target-trc': 'pq', 'target-prim': 'bt.2020', 'target-peak': 1500}
        fake.clear()
        view.screenshot()
        first = fake.request
        assert shots_sent(fake) == [('scaled+subtitles', target)]
        fake.clear()
        assert view.screenshot(False) is None and shots_sent(fake) == []    # it waits for the first's answer
        done(first)
        second = fake.request
        assert shots_sent(fake) == [('scaled', target)]          # then is taken, at the same target
        fake.clear()
        done(second)
        assert shots_sent(fake) == []                            # nothing to put back
        # A failed shot is done too; the pair: both shots of the HDR signal, the second after the first's answer.
        view.screenshot()
        window._event({'request_id': fake.request, 'error': 'error running command', 'data': None})
        fake.clear()
        assert view.screenshot_pair() is not None
        (first,) = view.shots
        assert shots_sent(fake) == [('scaled', target)]
        fake.clear()
        done(first)
        (second,) = view.shots
        assert shots_sent(fake) == [('scaled', target)]
        fake.clear()
        done(second)
        assert shots_sent(fake) == []
        # A peak the plan sets is the window's: the transfer and primaries follow mpv's target.
        window.set_display_setup(peak=1000)
        assert window.display.sent.get('target-peak') == 1000
        fake.clear()
        view.screenshot()
        assert shots_sent(fake) == [('scaled+subtitles', {'target-trc': 'pq', 'target-prim': 'bt.2020'})]
        done(fake.request)
        # An HDR output format sets the transfer and primaries itself; with Peak brightness at auto the shot
        # takes mpv's own peak, as the window shows it, kept within 10 to 10000 nits.
        window.set_display_setup(peak=0, mode='hdr10')
        for luma, peak in ((1499.7, 1500), (5, 10), (20000, 10000)):
            target_params(luma=luma)
            fake.clear()
            view.screenshot()
            assert shots_sent(fake) == [('scaled+subtitles', {'target-peak': peak})]
            done(fake.request)
        # A window that got no HDR format: mpv's own target is SDR, the plan's transfer PQ. The shot takes
        # mpv's peak, tone-mapped to the white the window shows, not a render for a 10000-nit display.
        target_params('gamma2.2', 'bt.709', 203.0)
        fake.clear()
        view.screenshot()
        assert shots_sent(fake) == [('scaled+subtitles', {'target-peak': 203})]
        # A new mpv: a shot asked of the one before is not waited for.
        assert view.shots
        view.arguments()
        assert not view.shots
        fake.clear()
        view.screenshot()
        assert shots_sent(fake) == [('scaled+subtitles', {'target-peak': 203})]
        done(fake.request)
        # An SDR copy is rendered in sRGB: no target options.
        window.set_display_setup(mode='auto')
        target_params()
        assert view.hdr_output()
        view.set_screenshot_options(hdr_output='sdr')
        fake.clear()
        view.screenshot()
        assert shots_sent(fake) == [('subtitles', {})]
    finally:
        window.close()


def test_a_shot_with_options_of_its_own_sends_only_its_own(tmp_path, monkeypatch, media):
    """A shot with render options of its own sends those alone (its target here): mpv renders it with the window's
    options as they are at its render, so none of the picture last sent is in its command; a shot that needs none
    of its own sends none: the window's picture as shown."""
    folder, files = media
    window, fake, view, shots = view_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window, {**UHD, 'gamma': 'pq', 'primaries': 'bt.2020'})
        window._event({'event': 'property-change', 'name': 'video-target-params',
                       'data': {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1499.7}})
        window._sent_deinterlace = None             # as for a new mpv: the picture sets deinterlace too
        window.apply_picture()
        fake.clear()
        view.screenshot()
        assert {'glsl-shaders', 'scale'} <= set(window.picture_sent()[1])
        target = {'target-trc': 'pq', 'target-prim': 'bt.2020', 'target-peak': 1500}
        assert fake.calls[-1] == ('async', 'screenshot', 'scaled+subtitles', 'unused', target)
        window._event({'request_id': fake.request, 'error': 'success', 'data': {}})
        params(window, UHD)                                 # SDR video: an SDR copy, nothing of its own
        fake.clear()
        view.screenshot()
        assert fake.calls[-1] == ('async', 'screenshot', 'subtitles')
    finally:
        window.close()


def test_a_native_hdr_png_takes_the_levels_for_the_videos_own_signal_or_says_why_not(tmp_path, monkeypatch, media):
    """HDR video on an SDR output with HDR PNG (design 11.29): the shot renders in the video's own transfer and
    primaries, with the levels in their plan for that signal (PQ BT.2020: the video's own colours), not the window's
    SDR form; HLG video has no form for them, so the shot leaves them out and its saved message says why."""
    from luxacris import levels, mpv_build
    from luxacris.config import LEVELS_PATCH, SHOT_OPTIONS_PATCH
    folder, files = media
    window, fake, view, shots = view_window(tmp_path, monkeypatch)
    monkeypatch.setattr(mpv_build, 'carries', lambda _, prefix: prefix in (SHOT_OPTIONS_PATCH, LEVELS_PATCH))

    def shot(video):
        params(window, video)
        fake.clear()
        view.screenshot()
        command = fake.calls[-1]
        window._event({'request_id': fake.request, 'error': 'success', 'data': {}})
        value = command[4].get('libplacebo-opts', '') if len(command) > 4 else ''
        return {k: v for k, _, v in (o.partition('=') for o in value.split(',')) if k.startswith('levels')}
    try:
        load(window, fake, files['Ep 1.mkv'])
        view.set_screenshot_options(hdr='png', format='png')
        hdr = {**UHD, 'gamma': 'pq', 'primaries': 'bt.2020', 'colormatrix': 'bt.2020-ncl'}
        params(window, hdr)
        window._event({'event': 'property-change', 'name': 'video-target-params',
                       'data': {'gamma': 'bt.1886', 'primaries': 'bt.709', 'colorlevels': 'full'}})
        window.set_picture({'brightness': 10})
        assert window.levels_mapped == levels.placebo_options(10, 100, 100, levels.BT2020,
                                                              levels.transform('bt.709', 'bt.2020'))
        assert view.shot_plan()[4] == 'native_hdr'
        assert shot(hdr) == levels.placebo_options(10, 100, 100, levels.BT2020, levels.IDENTITY)
        assert texts(fake)[-1].endswith('.png')
        assert shot({**hdr, 'gamma': 'hlg'}) == {'levels': 'no'}
        assert texts(fake)[-1].endswith('.png · Brightness and colour off · not on an HLG output')
    finally:
        window.close()


def test_a_native_hdr_png_of_compares_original_carries_none_of_the_processed_picture(tmp_path, monkeypatch, media):
    """HDR video on an SDR output with HDR PNG (design 11.29), Brightness at 10: the shot of the processed picture
    carries the levels planned for the video's own signal; the shot of Compare's original carries none of the
    processed picture (no levels, no shader list): the original is the video with no effect."""
    from luxacris import mpv_build
    from luxacris.config import LEVELS_PATCH, SHOT_OPTIONS_PATCH
    folder, files = media
    window, fake, view, shots = view_window(tmp_path, monkeypatch)
    monkeypatch.setattr(mpv_build, 'carries', lambda _, prefix: prefix in (SHOT_OPTIONS_PATCH, LEVELS_PATCH))
    try:
        load(window, fake, files['Ep 1.mkv'])
        view.set_screenshot_options(hdr='png', format='png')
        params(window, {**UHD, 'gamma': 'pq', 'primaries': 'bt.2020', 'colormatrix': 'bt.2020-ncl'})
        window._event({'event': 'property-change', 'name': 'video-target-params',
                       'data': {'gamma': 'bt.1886', 'primaries': 'bt.709', 'colorlevels': 'full'}})
        window.set_picture({'brightness': 10})
        own = {}
        for compare in (False, True):
            window.compare.setChecked(compare)
            fake.clear()
            view.screenshot()
            command = fake.calls[-1]
            window._event({'request_id': fake.request, 'error': 'success', 'data': {}})
            own[compare] = command[4] if len(command) > 4 else {}
        assert 'levels=yes' in own[False].get('libplacebo-opts', ''), own[False]
        assert not {'libplacebo-opts', 'glsl-shaders'} & set(own[True]), own[True]
    finally:
        window.close()


def picture(path, value=60):
    """A PNG as mpv writes one for a JPEG (to_jpeg), in a colour space Qt would write into the JPEG."""
    image = QImage(64, 36, QImage.Format.Format_RGB32)
    image.fill(QColor(value, value, value))
    image.setColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgbLinear))
    assert image.save(str(path))
    return path


def screenshot_workers():
    return {worker for worker in threading.enumerate() if worker.name == 'luxacris-screenshot'}


def finish_jpegs(release, existing):
    """Finish the screenshot workers started during this test."""
    workers = screenshot_workers() - existing
    release.set()
    for worker in workers:
        worker.join(10)
        assert not worker.is_alive()


def until_converted(view, seconds=10):
    """The JPEGs the player makes from mpv's PNG (to_jpeg, on a thread of their own) said."""
    deadline = time.monotonic() + seconds
    while view.converting and time.monotonic() < deadline:
        QTest.qWait(10)
    assert not view.converting


def test_hdr_video_as_shown_on_an_sdr_output_is_rendered_to_mpvs_own_sdr_target(tmp_path, monkeypatch, media):
    """Design 11.29: on an SDR output at Auto mpv rendered the shot of HDR video as shown in sRGB, while the window
    shows mpv's own SDR transfer (gamma 2.2 on a Windows SDR desktop): darker in the shadows than the screen. A
    shot as shown (a JPEG, a PNG, a pair always) carries the transfer and primaries of mpv's own target in its
    command; the peak stays mpv's SDR white. mpv's JPEG writer converts a picture in another transfer to
    BT.1886, so a JPEG is rendered as a PNG in the temp folder and the player makes the JPEG from it: the same
    values, no colour space said, the PNG removed. SDR video and the HDR PNG at the video's size are left alone."""
    folder, files = media
    temp = tmp_path / 'temp'
    temp.mkdir()
    monkeypatch.setattr(tempfile, 'tempdir', str(temp))
    renders = temp / local_view.RENDER_FOLDER
    renders.mkdir()
    stale, fresh = picture(renders / '1-1.png'), picture(renders / '1-2.png')     # another player's, ended
    os.utime(stale, (time.time() - 700,) * 2)
    window, fake, view, shots = view_window(tmp_path, monkeypatch)

    def sent():
        return shots_sent(fake)

    def done(*requests, error='success'):
        for request in requests:
            window._event({'request_id': request, 'error': error, 'data': {}})

    def hdr_video_on_sdr(name='Ep 1.mkv'):
        load(window, fake, files[name])
        params(window, {**UHD, 'gamma': 'pq', 'primaries': 'bt.2020'})
        window._event({'event': 'property-change', 'name': 'video-target-params',
                       'data': {'gamma': 'gamma2.2', 'primaries': 'bt.709', 'max-luma': 203.0}})
    logged = []         # the Playback log's lines (a file opened starts last_log again)
    window.backend.diagnostic.connect(logged.append)
    target = {'target-trc': 'gamma2.2', 'target-prim': 'bt.709'}
    existing = screenshot_workers()
    made = threading.Event()
    try:
        hdr_video_on_sdr()
        assert not view.hdr_output() and view.shot_plan()[4] == 'shown'
        # A JPEG, the Format setting's default: mpv renders it as a PNG in the temp folder at its own target.
        fake.clear()
        jpeg = view.screenshot()
        request = fake.request
        assert sent() == [('scaled+subtitles', target)]
        render = view.shots[request].render
        assert jpeg.suffix == '.jpg' and jpeg.parent == tmp_path / 'shots'
        assert render.suffix == '.png' and render.parent == renders
        assert ('set_property', 'screenshot-format', 'png') in fake.calls
        assert ('set_property', 'screenshot-template', str(render.with_suffix('')).replace('%', '%%')) in fake.calls
        picture(render)
        fake.clear()
        done(request)
        assert sent() == []
        until_converted(view)
        assert view.last_shot == jpeg and f'Screenshot saved · {jpeg.name}' in texts(fake)
        assert not render.exists() and b'ICC_PROFILE' not in jpeg.read_bytes()
        assert abs(QImage(str(jpeg)).pixelColor(32, 18).green() - 60) <= 1
        # a JPEG at mpv's own quality (90): the same bytes as Qt's JPEG of that picture
        image = QImage(str(picture(tmp_path / 'reference.png')))
        image.setColorSpace(QColorSpace())
        writer = QImageWriter(str(tmp_path / 'reference.jpg'), b'jpg')
        writer.setQuality(90)
        assert writer.write(image)
        assert jpeg.read_bytes()[:3] == b'\xff\xd8\xff'
        assert jpeg.read_bytes() == (tmp_path / 'reference.jpg').read_bytes()
        # a PNG left by a player that ended goes once it is old; a recent one stays
        assert not stale.exists() and fresh.exists()
        # Its name stays taken while the JPEG is made: the next shot of the same frame gets another.
        real = local_view.to_jpeg
        monkeypatch.setattr(local_view, 'to_jpeg', lambda png, path: (made.wait(5), real(png, path))[1])
        first = view.screenshot()
        request = fake.request
        picture(view.shots[request].render)
        done(request)
        assert view.converting and view.screenshot() not in (first, None)
        made.set()
        done(fake.request, error='error running command')
        until_converted(view)
        assert first.is_file() and view.last_shot == first
        monkeypatch.setattr(local_view, 'to_jpeg', real)
        # mpv says it saved the PNG, but it is not there; the JPEG cannot be written; mpv failed: said, and the
        # PNG of each removed.
        for case in ('unread', 'unwritten', 'mpv'):
            fake.clear()
            path = view.screenshot()
            request = fake.request
            render = view.shots[request].render
            if case != 'unread':
                picture(render)
            if case == 'unwritten':
                path.mkdir()
            done(request, error='success' if case != 'mpv' else 'error running command')
            until_converted(view)
            why = {'unread': 'the rendered picture could not be read', 'unwritten': 'the JPEG could not be written',
                   'mpv': 'error running command'}[case]
            assert f'Player: Screenshot failed · {why}' in logged and not render.exists(), (case, logged[-3:])
        # a JPEG partly written when the writer fails is removed too

        class Partial:
            def __init__(self, path, form):
                self.path = path

            def setQuality(self, quality):
                pass

            def write(self, image):
                Path(self.path).write_bytes(b'\xff\xd8\xff')
                return False
        monkeypatch.setattr(local_view, 'QImageWriter', Partial)
        said = len(logged)
        path = view.screenshot()
        request = fake.request
        render = picture(view.shots[request].render)
        done(request)
        until_converted(view)
        assert 'Player: Screenshot failed · the JPEG could not be written' in logged[said:]
        assert not path.exists() and not render.exists()
        monkeypatch.setattr(local_view, 'QImageWriter', QImageWriter)
        view.set_screenshot_options(format='png')
        fake.clear()
        view.screenshot()
        request = fake.request
        assert sent() == [('scaled+subtitles', target)] and view.shots[request].render is None
        fake.clear()
        done(request)
        assert sent() == []
        # The pair (always PNG, whatever the format): both shots as shown, the second asked once mpv has answered
        # for the first.
        view.set_screenshot_options(format='jpg')
        fake.clear()
        assert view.screenshot_pair() is not None
        (first,) = view.shots
        assert sent() == [('scaled', target)]
        fake.clear()
        done(first)
        (second,) = view.shots
        assert sent() == [('scaled', target)]
        fake.clear()
        done(second)
        assert sent() == []
        # A JPEG asked while the pair is out waits for it, then is taken at its own target.
        fake.clear()
        assert view.screenshot_pair() is not None
        (first,) = view.shots
        fake.clear()
        assert view.screenshot() is None and len(view.queued) == 1 and sent() == []
        done(first)
        (second,) = view.shots
        fake.clear()
        done(second)
        request = fake.request
        assert sent() == [('scaled+subtitles', target)] and not view.queued
        picture(view.shots[request].render)
        fake.clear()
        done(request)
        assert sent() == []
        until_converted(view)
        # With HDR PNG at the video's size, a shot asked while the pair is out waits for the pair, then is the
        # video's own (with or without subtitles, as asked), once, with no target of its own; a new mpv drops a waiting shot with the shots it waited for; another video or the video closing drops it
        # and says so; the same file loaded again keeps it.
        view.set_screenshot_options(hdr='png')
        for end in ('saved', 'no subtitles', 'reloaded', 'restart', 'closed', 'opened'):
            fake.clear()
            assert view.screenshot_pair() is not None
            (first,) = view.shots
            fake.clear()
            subtitles = end != 'no subtitles'
            assert view.screenshot(subtitles) is None and sent() == [] and list(view.shots) == [first]
            if end == 'restart':
                view.arguments()
                done(first)
                assert sent() == [] and view.queued == [] and not view.shots and view.pair_wait is None
                continue
            if end in ('closed', 'opened'):
                if end == 'closed':
                    window.close_file()
                else:
                    hdr_video_on_sdr('Ep 2.mkv')
                why = 'the video was closed' if end == 'closed' else 'another video opened'
                # said (on the home page, or over the next video) and in the Playback log
                assert f'Player: Screenshot failed · {why}' in logged and view.queued == []
                fake.clear()
                done(first)
                assert sent() == [] and not view.shots
                if end == 'closed':
                    hdr_video_on_sdr()
                continue
            if end == 'reloaded':
                said = len(logged)
                hdr_video_on_sdr()          # the same path in the same mpv (e.g. a stream at another quality)
                assert view.queued and not any('Screenshot failed' in line for line in logged[said:])
                fake.clear()
            done(first)
            (second,) = view.shots
            fake.clear()
            done(second)
            assert sent() == [(NATIVE[subtitles], {})]
            (native, shot), = view.shots.items()
            assert shot.path.suffix == '.png' and shot.render is None and view.queued == []
            done(native)
            fake.clear()
            assert view.screenshot_pair() is not None      # the next pair takes no shot after it
            (first,) = view.shots
            done(first)
            (second,) = view.shots
            fake.clear()
            done(second)
            assert sent() == [] and not view.shots
        # HDR PNG at the video's size: the signal itself, no target of its own.
        view.set_screenshot_options(format='png')
        fake.clear()
        view.screenshot()
        assert sent() == [(NATIVE[True], {})]
        done(fake.request)
        view.set_screenshot_options(hdr='sdr', format='jpg')
        # SDR video: mpv already renders the shot as the window shows it, a JPEG too.
        params(window, UHD)
        window._event({'event': 'property-change', 'name': 'video-target-params',
                       'data': {'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 203.0}})
        fake.clear()
        path = view.screenshot()
        assert sent() == [(SHOWN[True], {})] and view.shots[fake.request].render is None
        assert ('set_property', 'screenshot-format', 'jpg') in fake.calls and path.suffix == '.jpg'
    finally:
        finish_jpegs(made, existing)
        window.close()


def test_a_jpeg_being_made_when_the_window_goes_is_saved_and_its_png_removed(tmp_path, monkeypatch, media):
    """The window closed and gone while the player makes a JPEG from mpv's PNG (to_jpeg): the JPEG is still saved
    and the PNG removed by the thread that made it; nothing is said and the thread raises nothing."""
    folder, files = media
    temp = tmp_path / 'temp'
    temp.mkdir()
    monkeypatch.setattr(tempfile, 'tempdir', str(temp))
    window, fake, view, shots = view_window(tmp_path, monkeypatch)
    existing = screenshot_workers()
    made, real = threading.Event(), local_view.to_jpeg
    monkeypatch.setattr(local_view, 'to_jpeg', lambda png, path: (made.wait(5), real(png, path))[1])
    raised = []
    monkeypatch.setattr(threading, 'excepthook', raised.append)
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window, {**UHD, 'gamma': 'pq', 'primaries': 'bt.2020'})
        window._event({'event': 'property-change', 'name': 'video-target-params',
                       'data': {'gamma': 'gamma2.2', 'primaries': 'bt.709', 'max-luma': 203.0}})
        path = view.screenshot()
        request = fake.request
        render = picture(view.shots[request].render)
        window._event({'request_id': request, 'error': 'success', 'data': {}})
        assert view.converting
        # the player quitting waits for it: not a daemon thread
        assert [worker.daemon for worker in screenshot_workers() - existing] == [False]
        fake.clear()
        window.close()
        shiboken6.delete(window)
        made.set()
        until_converted(view)
        assert path.is_file() and not render.exists()
        assert not any('Screenshot' in text for text in texts(fake)) and not raised
        assert view.last_shot is None           # not said: the JPEG is not taken as the last shot either
    finally:
        finish_jpegs(made, existing)
        if shiboken6.isValid(window):
            window.close()


def test_a_saved_png_says_its_hdr_transfer(tmp_path):
    def png(path, cicp=None):
        def chunk(kind, data):
            return len(data).to_bytes(4, 'big') + kind + data + b'\0\0\0\0'
        body = chunk(b'IHDR', bytes(13)) + (chunk(b'cICP', bytes(cicp)) if cicp else b'') + chunk(b'IDAT', b'x')
        path.write_bytes(b'\x89PNG\r\n\x1a\n' + body)
        return path
    assert local_view.png_transfer(png(tmp_path / 'pq.png', (9, 16, 0, 1))) == 'PQ'
    assert local_view.png_transfer(png(tmp_path / 'hlg.png', (9, 18, 0, 1))) == 'HLG'
    assert local_view.png_transfer(png(tmp_path / 'srgb.png', (1, 13, 0, 1))) == ''
    assert local_view.png_transfer(png(tmp_path / 'none.png')) == ''
    assert local_view.png_transfer(tmp_path / 'missing.png') == ''
    assert ViewFeature._described(local_view.Shot(tmp_path / 'pq.png')) == ' · HDR (PQ)'
    assert ViewFeature._described(local_view.Shot(tmp_path / 'pq.png', kind_of='sdr_copy')) == ' · SDR copy'


def pair_timers(window):
    """The window's 50 ms timers (a pair's shader wait) once deleted objects are gone."""
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return len([t for t in window.findChildren(QTimer) if t.interval() == 50])


def test_screenshot_pair_is_one_frame_processed_then_original(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, shots = view_window(tmp_path, monkeypatch)
    states = []
    real = window.apply_picture
    monkeypatch.setattr(window, 'apply_picture', lambda *a: (states.append(window.compare.isChecked()), real()))
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 62.5})
        window._event({'event': 'property-change', 'name': 'pause', 'data': False})
        fake.clear()
        states.clear()
        timers = pair_timers(window)
        press(window, K.Key_S, M.AltModifier)
        base = tmp_path / 'shots' / 'Ep 1 0-01-02.500'
        original, processed = (base.with_name(f'{base.name} {kind}.png') for kind in ('original', 'processed'))
        # Paused for both shots, processed first; once mpv has answered for it, Compare original for the original;
        # once it has answered for that, Compare and playback back.
        assert fake.sets()[0] == ('pause', True) and ('pause', False) not in fake.sets()
        assert shots.calls == [('screenshot', 'scaled')] and states == []
        (first,) = view.shots
        window._event({'request_id': first, 'error': 'success', 'data': {}})
        assert shots.calls == [('screenshot', 'scaled')] * 2 and states == [True] and window.compare.isChecked()
        assert not any(t.startswith('Screenshots saved') for t in texts(fake))      # both, then once
        (second,) = view.shots
        window._event({'request_id': second, 'error': 'success', 'data': {}})
        sets = fake.sets()
        templates = [value for key, value in sets if key == 'screenshot-template']
        assert templates == [str(p.with_suffix('')).replace('%', '%%') for p in (processed, original)]
        assert ('screenshot-format', 'png') in sets and ('screenshot-format', 'jpg') not in sets
        assert sets[-1] == ('pause', False) and states == [True, False] and not window.compare.isChecked()
        assert texts(fake)[-1] == 'Screenshots saved · Ep 1 0-01-02.500 original and processed'
        assert view.last_shot == processed

        # Paused already, Compare original on: no pause sent; the original first (what is shown),
        # then the processed one once its chain's shaders are written; Compare back on; one fails.
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        window.compare.setChecked(True)
        states.clear()
        fake.clear()
        window._shader_jobs.add('a shader being written')
        before = len(shots.calls)
        view.screenshot_pair()
        assert shots.calls[before:] == [('screenshot', 'scaled')] and states == [] and window.compare.isChecked()
        (first,) = view.shots
        window._event({'request_id': first, 'error': 'error running command', 'data': None})
        assert states == [False] and not window.compare.isChecked()
        QTest.qWait(120)
        assert len(shots.calls) == before + 1            # still waiting for the shader
        assert view.screenshot() is None and view.queued      # a shot asked meanwhile waits for the pair
        window._shader_jobs.clear()
        QTest.qWait(120)
        assert len(shots.calls) == before + 2 and states == [False]
        templates = [value for key, value in fake.sets() if key == 'screenshot-template']
        assert templates == [str(p.with_suffix('')).replace('%', '%%') for p in (original, processed)]
        (second,) = view.shots
        window._event({'request_id': second, 'error': 'success', 'data': {}})
        assert states == [False, True] and window.compare.isChecked()
        assert ('pause', True) not in fake.sets() and ('pause', False) not in fake.sets()
        (queued,) = view.shots                          # then taken, as shown now: Compare original back on
        assert shots.calls[-1] == ('screenshot', 'scaled+subtitles') and not view.queued
        text = texts(fake)[-1]
        assert text.startswith('Screenshot pair failed (original) · ') and text.endswith(
            'saved Ep 1 0-01-02.500 processed.png'), text
        window._event({'request_id': queued, 'error': 'success', 'data': {}})
        # Shaders never written in time (counted from mpv's answer for the original): the processed shot is not
        # taken, and that is said.
        monkeypatch.setattr(local_view, 'PAIR_WAIT_S', 0.05)
        window._shader_jobs.add('a shader being written')
        fake.clear()
        view.screenshot_pair()
        (request,) = view.shots
        window._event({'request_id': request, 'error': 'success', 'data': {}})
        QTest.qWait(200)
        window._shader_jobs.clear()
        assert not view.shots and view.pair_wait is None
        assert texts(fake)[-1].startswith('Screenshot pair failed (processed) · its shaders were not ready in time')
        assert window.compare.isChecked()
        assert pair_timers(window) == timers          # each pair's own timer gone with it
        assert view_math.screenshot_pair_paths(tmp_path / 'shots', 'A.mkv', 1.0)[0].name == 'A 0-00-01.000 original.png'
    finally:
        window.close()


def test_shots_reach_mpv_one_at_a_time(tmp_path, monkeypatch, media):
    """Design 11.29: mpv runs `screenshot` on a thread of its own, which reads the shot's options (its file name,
    format and target, the picture's own) when it gets to the shot, at times after a set sent behind the command.
    Nothing reaches mpv between a shot's command and mpv's answer for it: shots and a pair asked meanwhile wait and
    are taken in the order asked, each with its own name, a pair's Compare and pause wait for the answers too, and
    the pause a pair asked for ends after the shots asked during it (of its frame)."""
    folder, files = media
    window, fake, view, shots = view_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 62.5})
        window._event({'event': 'property-change', 'name': 'pause', 'data': False})
        view.set_screenshot_options(format='png')
        fake.clear()
        assert view.screenshot() is not None
        press(window, K.Key_S, M.AltModifier)
        press(window, K.Key_S, M.AltModifier)                # a pair during a pair waits as well
        assert view.screenshot(subtitles=False) is None and view.screenshot() is None
        assert len(shots.calls) == 1 and len(view.queued) == 4 and ('pause', True) not in fake.sets()
        asked, pauses = [], []
        while view.shots:
            (request,) = view.shots
            calls = list(fake.calls)
            at = max(i for i, a in enumerate(calls) if a[0] == 'async')
            assert calls[at + 1:] == [], calls[at:]          # nothing behind the command before mpv's answer
            template = [a[2] for a in calls[:at] if a[:2] == ('set_property', 'screenshot-template')][-1]
            asked.append((Path(template).name, calls[at][2]))
            pauses.append([value for key, value in fake.sets() if key == 'pause'])
            Path(template + '.png').touch()                  # mpv's file: a later shot of the frame is named after it
            fake.clear()
            window._event({'request_id': request, 'error': 'success', 'data': {}})
        base = 'Ep 1 0-01-02.500'
        assert [flags for _, flags in asked] == ['scaled+subtitles'] + ['scaled'] * 5 + ['scaled+subtitles']
        assert asked[0][0] == base and [name for name, _ in asked[1:3]] == [f'{base} processed', f'{base} original']
        assert asked[3][0].endswith(' processed') and asked[4][0].endswith(' original')
        assert len({name for name, _ in asked}) == 7, asked
        assert pauses == [[], [True], [], [True], [], [], []]
        assert [value for key, value in fake.sets() if key == 'pause'] == [False]
        assert not view.queued and not view.resume and not window.compare.isChecked()
        # A pair asked while a pair is under way (mpv has not answered for its first shot) waits as well.
        press(window, K.Key_S, M.AltModifier)
        press(window, K.Key_S, M.AltModifier)
        assert len(view.shots) == 1 and len(view.queued) == 1
        for _ in range(4):
            (request,) = view.shots
            window._event({'request_id': request, 'error': 'success', 'data': {}})
        assert not view.shots and not view.queued
        # The pair's pause is never ended on another video: the video closed while a shot asked during the pair
        # is out.
        window._event({'event': 'property-change', 'name': 'pause', 'data': False})
        press(window, K.Key_S, M.AltModifier)
        assert view.screenshot() is None
        for _ in range(2):
            (request,) = view.shots
            window._event({'request_id': request, 'error': 'success', 'data': {}})
        assert view.resume and len(view.shots) == 1      # the shot asked during the pair is out, of its frame
        window.close_file()
        fake.clear()
        (request,) = view.shots
        window._event({'request_id': request, 'error': 'success', 'data': {}})
        assert ('pause', False) not in fake.sets() and not view.resume

        def playing():
            load(window, fake, files['Ep 1.mkv'])
            params(window)
            window._event({'event': 'property-change', 'name': 'time-pos', 'data': 62.5})
            window._event({'event': 'property-change', 'name': 'pause', 'data': False})

        def answer():
            (request,) = view.shots
            window._event({'request_id': request, 'error': 'success', 'data': {}})

        def pair_then_shot():
            press(window, K.Key_S, M.AltModifier)
            assert view.screenshot() is None
            window._event({'event': 'property-change', 'name': 'pause', 'data': True})     # the pair's own
            answer()
            answer()
            assert view.resume and len(view.shots) == 1      # the shot asked during the pair is out
        # Played on and paused again by the user while the shot asked during the pair is out: the pause is theirs.
        playing()
        pair_then_shot()
        window._event({'event': 'property-change', 'name': 'pause', 'data': False})
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        fake.clear()
        answer()
        assert ('pause', False) not in fake.sets() and not view.resume
        # A new mpv meanwhile: no pause ended there either.
        window._event({'event': 'property-change', 'name': 'pause', 'data': False})
        pair_then_shot()
        view.arguments()
        assert not view.resume and not view.shots and not view.queued
        # The same file loading again when mpv answers: the shot asked during a pair waits until it has loaded,
        # and so does the end of the pair's pause.
        playing()
        fake.clear()
        press(window, K.Key_S, M.AltModifier)
        assert view.screenshot() is None
        answer()                                         # the pair's first shot
        window.loaded = False
        answer()                                         # its second: the pair is said, the shot waits
        assert view.queued and not view.shots and view.resume and ('pause', False) not in fake.sets()
        assert len([c for c in fake.calls if c[0] == 'async']) == 2
        window._event({'event': 'file-loaded'})
        assert not view.queued and len(view.shots) == 1 and ('pause', False) not in fake.sets()
        answer()
        assert [value for key, value in fake.sets() if key == 'pause'] == [True, False] and not view.resume
        # A pair asked during a pair's shader wait (no shot out) waits as well.
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        window.compare.setChecked(True)
        window._shader_jobs.add('a shader being written')
        press(window, K.Key_S, M.AltModifier)
        answer()                                         # the original: Compare off, the processed chain's wait
        assert not view.shots and view.pair_wait is not None
        press(window, K.Key_S, M.AltModifier)
        assert not view.shots and len(view.queued) == 1
        window._shader_jobs.clear()
        QTest.qWait(120)
        for _ in range(3):                               # the processed shot, then the next pair's two
            answer()
        assert not view.shots and not view.queued and view.pair_wait is None and window.compare.isChecked()
        window.compare.setChecked(False)
        window._event({'event': 'property-change', 'name': 'pause', 'data': False})
        # A shot taken from the queue that cannot be (its folder cannot be made: said) leaves the rest to go on.
        real, folders = view._shot_folder, []

        def folder():
            folders.append(1)
            if len(folders) == 2:
                view._failed('Cannot save screenshots in the folder · denied')
                return None
            return real()
        monkeypatch.setattr(view, '_shot_folder', folder)
        assert view.screenshot() is not None and view.screenshot() is None and view.screenshot() is None
        answer()
        assert len(folders) == 3 and not view.queued and len(view.shots) == 1
        assert 'Cannot save screenshots in the folder · denied' in texts(fake)
        answer()
        monkeypatch.setattr(view, '_shot_folder', real)
        # mpv gone between the pair's shots (the second not sent): said, Compare and the pause put back.
        fake.clear()
        press(window, K.Key_S, M.AltModifier)
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        monkeypatch.setattr(window.backend, 'command_async', lambda *args: None)
        answer()
        assert not view.shots and view.pair_wait is None and not window.compare.isChecked()
        assert fake.sets()[-1] == ('pause', False)
        assert texts(fake)[-1].startswith('Screenshot pair failed (original) · the video renderer is not running · '
                                          'saved Ep 1 0-01-02.500')
    finally:
        window.close()


def test_a_screenshot_name_stays_within_max_path():
    """The stem is cut to the room the number leaves (number 100 and up too); a folder whose path
    leaves no room for a name gives None, never a path past MAX_PATH."""
    folder, taken = Path('C:/' + 'f' * 200), []
    for number in range(1, 102):
        path = view_math.screenshot_path(folder, 'M' * 100 + '.mkv', 1.0, taken=taken)
        assert len(str(path)) <= view_math.PATH_LIMIT and path.name.endswith(f' ({number}).jpg' if number > 1 else '0.jpg')
        taken.append(path)
    assert view_math.screenshot_path(Path('C:/' + 'f' * 240), 'Movie.mkv', 1.0) is None
    assert view_math.screenshot_pair_paths(Path('C:/' + 'f' * 240), 'Movie.mkv', 1.0) is None


def test_the_longer_name_of_a_screenshot_pair_fits_exactly(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = Path('d' * 231)
    original, processed = view_math.screenshot_pair_paths(folder, 'Movie.mkv', 1.0)
    assert original == folder / 'M 0-00-01.000 original.png'
    assert processed == folder / 'M 0-00-01.000 processed.png' and len(str(processed)) == 259
    assert view_math.screenshot_pair_paths(Path('d' * 232), 'Movie.mkv', 1.0) is None


@pytest.fixture
def absolute_shot_folder():
    """An existing folder at the requested length, even when pytest's basetemp is longer."""
    with tempfile.TemporaryDirectory(prefix='') as directory:
        parent = Path(directory)

        def at_length(length):
            folder = parent / ('d' * (length - len(str(parent)) - 1))
            assert folder.is_absolute() and len(str(folder)) == length
            folder.mkdir()
            return folder
        yield at_length


def test_all_parents_count_towards_the_screenshot_path_limit(absolute_shot_folder):
    folder = absolute_shot_folder(241)
    path = view_math.screenshot_path(folder, folder / 'Movie.mkv', 1.0)
    assert path == folder / 'M 0-00-01.000.jpg' and len(str(path)) == 259


@pytest.mark.parametrize(('modifier', 'length'), [(M.ControlModifier, 242), (M.AltModifier, 232)],
                         ids=['single', 'pair'])
def test_a_screenshot_folder_too_long_says_so(tmp_path, monkeypatch, media, absolute_shot_folder, modifier, length):
    folder = absolute_shot_folder(length)
    window, fake = make_window(tmp_path, monkeypatch, settings={'screenshot/folder': str(folder)})
    monkeypatch.setattr(window.backend, 'command_async', Async(fake))
    try:
        load(window, fake, media[1]['Ep 1.mkv'])
        fake.clear()
        press(window, K.Key_S, modifier)
        reply, = fake.calls
        assert reply[:2] == ('show-text', f'Cannot save screenshots in {local_view.osd_literal(folder)} · its path is too long')
    finally:
        window.close()


def test_unwritable_screenshot_folder_says_so(tmp_path, monkeypatch, media):
    folder, files = media
    blocker = tmp_path / 'file'
    blocker.write_text('x')
    window, fake, view, shots = view_window(tmp_path, monkeypatch, settings={'screenshot/folder': str(blocker / 'x')})
    try:
        load(window, fake, files['Ep 1.mkv'])
        assert view.screenshot() is None and not shots.calls
        assert texts(fake)[-1].startswith('Cannot save screenshots in')
    finally:
        window.close()


def test_default_folder_is_pictures_lux_acris():
    folder = local_view.pictures_folder()
    assert folder.name == 'Lux Acris' and folder.parent.name


def test_a_folder_chosen_before_the_rename_is_kept(tmp_path):
    """A folder the user picked is a saved setting and stays, even one named like an earlier default;
    nothing is moved."""
    from PySide6.QtCore import QSettings
    old = tmp_path / 'Pictures' / 'Earlier'
    old.mkdir(parents=True)
    (old / 'shot.jpg').write_bytes(b'jpg')
    from types import SimpleNamespace
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('screenshot/folder', str(old))
    view = local_view.ViewFeature.__new__(local_view.ViewFeature)
    view.window = SimpleNamespace(settings=settings)
    assert view.screenshot_folder() == old and (old / 'shot.jpg').read_bytes() == b'jpg'
    settings.remove('screenshot/folder')
    assert view.screenshot_folder() == local_view.pictures_folder()


def test_ab_loop_sets_a_then_b_then_clears_and_shows_the_range(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], duration=1000.0)
        window.seek.ranges = [(0.9, 1.0, '#00ff00')]   # another feature's band stays
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 300.0})
        fake.clear()
        press(window, K.Key_L, M.ShiftModifier)
        # A alone is not sent: mpv would loop from the end of the file back to A.
        assert not fake.sets() and texts(fake)[-1].startswith('Loop start A: 5:00.000')
        assert window.seek.ranges[-1][:2] == (0.3, pytest.approx(0.304)) and window.seek.ranges[-1][2] is LOOP_COLOR
        press(window, K.Key_L, M.ShiftModifier)                # same spot: B must come later
        assert texts(fake)[-1] == 'Move to the end of the loop, then press Shift+L'
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 200.0})
        press(window, K.Key_L, M.ShiftModifier)                # before A: swapped
        assert ('ab-loop-a', 200.0) in fake.sets() and ('ab-loop-b', 300.0) in fake.sets()
        assert fake.named('seek')[-1] == ('seek', 200.0, 'absolute+exact')   # looping starts at A
        assert window.seek.ranges == [(0.9, 1.0, '#00ff00'), (0.2, 0.3, LOOP_COLOR)]
        assert view.loop_text() == '3:20.000 → 5:00.000'
        window.open_source(resume=True)                        # a reload keeps it
        assert loadfile(fake)[4]['ab-loop-a'] == '200.000' and loadfile(fake)[4]['ab-loop-b'] == '300.000'
        load(window, fake, files['Ep 1.mkv'], duration=1000.0, open=False)
        assert window.seek.ranges[-1] == (0.2, 0.3, LOOP_COLOR)
        press(window, K.Key_L, M.ShiftModifier)
        assert ('ab-loop-a', 'no') in fake.sets() and texts(fake)[-1] == 'Loop off'
        assert window.seek.ranges == [(0.9, 1.0, '#00ff00')]
        press(window, K.Key_L, M.ShiftModifier)
        window.open_path(files['Ep 2.mkv'])                     # session only, per file
        assert loadfile(fake)[4]['ab-loop-a'] == 'no' and view.loop_a is None
        assert window.seek.ranges == [(0.9, 1.0, '#00ff00')]
    finally:
        window.close()


def test_picture_and_subtitle_pages(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    menu = window.settings_menu

    def names():
        return [b.accessibleName() for b in menu.body.findChildren(QPushButton) if b.accessibleName()]

    def click(name):
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == name).click()
    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window)
        menu.main()
        assert 'Video Fit' in names()       # the Video page's summary: the picture size
        menu.open_page('video')
        titles = [b.property('title') for b in menu.body.findChildren(QPushButton) if b.property('title')]
        assert titles == ['Video', 'Picture size', 'Refresh rate', 'Input range', 'Output range',
                          'Colour profile', 'Seek-bar thumbnails', 'Screenshots', 'Addresses', 'New versions']
        assert 'Picture size Fit' in names() and 'Screenshots JPEG' in names()
        click('Picture size Fit')
        assert menu.page == 'view' and menu.PARENTS['view'] == 'video'
        assert names()[:8] == ['Picture size', 'Fit', 'Fill', 'Crop 2.39:1', 'Crop 1.85:1', 'Auto crop', 'Zoom in 100 %',
                               'Zoom out']
        click('Crop 1.85:1')
        assert ('video-crop', '3840x2076+0+42') in fake.sets() and menu.page == 'view'
        click('Zoom in 100 %')
        assert 'Reset zoom' in names() and view.zoom == pytest.approx(0.1)
        click('Aspect ratio Auto · 16:9')                 # Auto names the file's shape (design 10 R1)
        assert menu.page == 'aspect' and menu.PARENTS['aspect'] == 'view' and 'Auto 16:9' in names()
        click('4:3')
        assert view.aspect == '4:3' and menu.page == 'view'
        menu.options('sub_style')
        click('Larger 100 %')
        assert window.subtitle_style.scale == pytest.approx(1.1) and 'Larger 110 %' in names()
        click('Higher 100 %')
        assert window.subtitle_style.position == 98 and 'Reset' in names()
        click('In black bars off')
        assert window.subtitle_style.in_bars and 'In black bars on' in names()
        click('Reset')
        assert window.subtitle_style[:2] == (1.0, 100)
        assert menu.PARENTS['sub_style'] == menu.PARENTS['sub_second'] == 'subtitles'
        # Screenshots (before design 11.1 in Advanced): a page on the Video page.
        menu.open_page('video')
        click('Screenshots JPEG')
        assert menu.page == 'screenshots' and menu.PARENTS['screenshots'] == 'video'
        assert names() == ['Screenshots', 'JPEG', 'PNG (lossless)', 'HDR PNG', 'SDR copy', 'As shown (tone-mapped)',
                           "HDR PNG at the video's size", 'Change…', 'Open',
                           f'Default {local_view.pictures_folder()}']
        notes = [label.text() for label in menu.body.findChildren(QLabel)]
        assert str(tmp_path / 'shots') in notes
        click('PNG (lossless)')
        click("HDR PNG at the video's size")
        assert (view.shot_format, view.shot_hdr) == ('png', 'png') and menu.page == 'screenshots'
        assert menu.focusWidget().accessibleName() == "HDR PNG at the video's size"
        assert window.settings.value('screenshot/format') == 'png' and view.screenshot_value() == 'PNG'
        opened = []
        monkeypatch.setattr(view, 'open_screenshot_folder', lambda: opened.append('open'))
        monkeypatch.setattr(local_view.QFileDialog, 'getExistingDirectory', lambda *a: str(tmp_path / 'new'))
        click('Open')
        assert opened == ['open'] and not menu.isVisible()
        menu.open_page('screenshots')
        click('Change…')                                # the folder dialog: the menu closes first
        assert view.folder == str(tmp_path / 'new') and not menu.isVisible()
        menu.open_page('screenshots')
        click(f'Default {local_view.pictures_folder()}')
        assert view.screenshot_folder() == local_view.pictures_folder() and 'Default' in names()
        QTest.keyClick(menu, K.Key_Escape)
        assert menu.page == 'video'
        menu.hide()
    finally:
        window.close()


def test_subtitle_text_style_page_and_override_policy(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    menu = window.settings_menu

    def names():
        return [b.accessibleName() for b in menu.body.findChildren(QPushButton) if b.accessibleName()]

    def click(name):
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == name).click()
    try:
        assert view.arguments() == [] and subtitle_text.value(window.subtitle_text) == 'White · outline'
        load(window, fake, files['Ep 1.mkv'])
        fake.clear()
        menu.open_block('subtitles')
        assert 'Text style White · outline' in names()
        click('Text style White · outline')
        assert menu.page == 'sub_text' and menu.PARENTS['sub_text'] == 'subtitles'
        assert names() == ['Text style', 'White', 'Yellow', 'Light grey', 'Outline', 'Outline and shadow', 'Box',
                           'Thin', 'Normal', 'Thick', 'Apply to styled subtitles (ASS) off']
        assert not any(key.startswith('sub-color') for key, _ in fake.sets())     # mpv's own until chosen
        click('Yellow')
        assert ('sub-color', '#FFE600') in fake.sets() and ('sub-ass-override', 'scale') in fake.sets()
        assert menu.page == 'sub_text' and menu.focusWidget().accessibleName() == 'Yellow' and 'Reset' in names()
        click('Box')
        assert ('sub-border-style', 'background-box') in fake.sets() and ('sub-back-color', '#B0000000') in fake.sets()
        click('Thick')
        assert ('sub-outline-size', 3.0) in fake.sets() and subtitle_text.value(window.subtitle_text) == 'Yellow · box · thick outline'
        # Styled (ASS) subtitles keep their own look unless forced.
        click('Apply to styled subtitles (ASS) off')
        assert ('sub-ass-override', 'force') in fake.sets() and subtitle_text.value(window.subtitle_text).endswith('· styled too')
        assert window.settings.value('subtitles/text_colour') == 'yellow'
        assert window.settings.value('subtitles/text_ass') in (True, 'true')
        args = view.arguments()
        assert '--sub-color=#FFE600' in args and '--sub-ass-override=force' in args and '--sub-outline-size=3' in args
        fake.clear()
        click('Reset')
        assert window.subtitle_text == subtitle_text.DEFAULT and 'Reset' not in names()
        assert ('sub-color', '#FFFFFF') in fake.sets() and ('sub-ass-override', 'scale') in fake.sets()
        assert ('sub-border-style', 'outline-and-shadow') in fake.sets() and ('sub-shadow-offset', 0.0) in fake.sets()
        click('Outline and shadow')
        assert ('sub-shadow-offset', 2.0) in fake.sets() and subtitle_text.value(window.subtitle_text) == 'White · shadow'
        menu.hide()
    finally:
        window.close()
    restored, fake2, view2, _ = view_window(tmp_path / 'b', monkeypatch, settings={
        'subtitles/text_colour': 'pink', 'subtitles/text_edge': 'shadow', 'subtitles/text_outline': 'huge',
        'subtitles/text_ass': 'true'})
    try:
        assert restored.subtitle_text == ('white', 'shadow', 'normal', True)
        assert subtitle_text.properties(subtitle_text.DEFAULT) == {
            'sub-color': '#FFFFFF', 'sub-outline-size': 1.65, 'sub-border-style': 'outline-and-shadow',
            'sub-shadow-offset': 0.0, 'sub-back-color': '#00000000', 'sub-ass-override': 'scale'}
    finally:
        restored.close()


def test_settings_restore_and_bad_values(tmp_path, monkeypatch):
    window, fake, view, _ = view_window(tmp_path, monkeypatch, settings={
        'subtitles/scale': 'huge', 'subtitles/position': 400, 'subtitles/position_bars': 'true',
        'screenshot/format': 'bmp', 'screenshot/hdr': 'png'})
    try:
        assert window.subtitle_style == (1.0, 120, True)
        assert (view.shot_format, view.shot_hdr) == ('jpg', 'png')
        assert view.arguments() == ['--sub-pos=120', '--sub-ass-force-margins=yes']
    finally:
        window.close()


def test_main_subtitles_never_take_the_second_track(tmp_path, monkeypatch, media):
    """Every way of choosing the main subtitles (S, C, the subtitles model, the subtitle mode) frees the second track."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=TEXT_TRACKS)
        assert window.subtitles.currentData() == 1
        window.set_secondary(2)
        fake.clear()
        press(window, K.Key_S)                          # S: PGS → German, the second track: swapped
        assert fake.sets()[:3] == [('secondary-sid', 'no'), ('sid', 2), ('secondary-sid', 1)]   # the order mpv takes
        assert window.subtitles.currentData() == 2 and window.secondary_sid == 1
        press(window, K.Key_C)                          # off, then C brings German back
        press(window, K.Key_C)
        assert window.subtitles.currentData() == 2 and window.secondary_sid == 1
        window.set_secondary(3)
        press(window, K.Key_C)
        window.last_sid = 3                             # C restores a track that is now the second
        fake.clear()
        press(window, K.Key_C)                          # main was off: the second is turned off
        assert fake.sets()[:2] == [('secondary-sid', 'no'), ('sid', 3)] and window.secondary_sid == 'no'
        window.set_secondary(1)
        fake.clear()
        window.subtitles.setCurrentIndex(window.subtitles.findData(1))   # the base's (hidden) model combo
        assert fake.sets()[:2] == [('secondary-sid', 'no'), ('sid', 1)]   # the old main is unknown here
        window.set_secondary(3)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        entry = window.library.entry(files['Ep 1.mkv'])
        assert entry.extras['secondary_sid'] == 3 and entry.sid != 3

        # A resume whose stored second track is its main one is not restored...
        window.library.record(files['Ep 2.mkv'], 120.0, 1000.0, sid=2, extras={'secondary_sid': 2})
        window.open_path(files['Ep 2.mkv'])
        assert loadfile(fake)[4]['secondary-sid'] == 'no'
        # ...and the subtitle mode's own pick frees it too.
        window.open_path(files['Ep 10.mkv'])
        window.secondary_sid = 1
        fake.clear()
        load(window, fake, files['Ep 10.mkv'], tracks=TEXT_TRACKS, open=False)
        sets = fake.sets()
        assert ('sid', 1) in sets and window.secondary_sid == 'no'
        assert sets.index(('secondary-sid', 'no')) < sets.index(('sid', 1))
    finally:
        window.close()


def test_external_second_subtitles_are_not_remembered(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    try:
        tracks = [*TEXT_TRACKS, {'type': 'sub', 'id': 4, 'lang': 'eng', 'codec': 'subrip', 'external': True,
                                 'external-filename': str(folder / 'Ep 1.en.srt')}]
        load(window, fake, files['Ep 1.mkv'], tracks=tracks)
        window.set_secondary(4)
        assert view.entry_state() == {}     # external ids are reassigned on every load
        window.set_secondary(3)
        assert view.entry_state() == {'secondary_sid': 3}
    finally:
        window.close()


def test_a_alone_lets_the_file_end_and_a_new_start_clears_the_loop(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], duration=1000.0)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 300.0})
        press(window, K.Key_L, M.ShiftModifier)
        assert view.loop_a == 300.0 and not [s for s in fake.sets() if s[0].startswith('ab-loop')]
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert window.up_next_target == files['Ep 2.mkv']      # the file ended: up next counts down
        window._cancel_up_next(quiet=True)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 400.0})
        press(window, K.Key_L, M.ShiftModifier)
        assert view.loop_b == 400.0 and ('ab-loop-a', 300.0) in fake.sets() and ('ab-loop-b', 400.0) in fake.sets()
        # The same file loaded from another start (e.g. another edition): a new timeline.
        window.open_source(start_position=0)
        options = loadfile(fake)[4]
        assert options['ab-loop-a'] == options['ab-loop-b'] == 'no' and view.loop_a is None
        assert window.seek.ranges == []
    finally:
        window.close()


def test_screenshot_names_skip_pending_shots_and_stay_short(tmp_path, monkeypatch, media):
    # Relative folders keep the same length in every run. All file lookups stay inside tmp_path.
    with monkeypatch.context() as local:
        local.chdir(tmp_path)
        shots = Path('shots')
        pending = shots / 'Movie 0-00-01.000.jpg'
        assert view_math.screenshot_path(shots, 'Movie.mkv', 1.0, taken=[pending]) == shots / 'Movie 0-00-01.000 (2).jpg'
        suffix = ' 0-00-01.000.jpg'
        source = 'x' * 250 + '.mkv'
        long = view_math.screenshot_path(shots, source, 1.0)
        assert long == shots / ('x' * 120 + suffix)
        deep = Path('d' * 120) / ('e' * 120)  # room for one stem character and the timestamp
        cut = view_math.screenshot_path(deep, source, 1.0)
        assert cut == deep / ('x' + suffix) and len(str(cut)) == view_math.PATH_LIMIT
        assert view_math.screenshot_path(Path('d' * 242), source, 1.0) is None
    folder, files = media
    window, fake, view, shots = view_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        first = view.screenshot()
        assert first.name == 'Ep 1 0-00-00.000.jpg' and view.screenshot() is None   # the second waits for it
        first.touch()                                                                # mpv wrote it
        window._event({'request_id': fake.request, 'error': 'success', 'data': {}})
        (second,) = view.shots.values()
        assert second.path.name == 'Ep 1 0-00-00.000 (2).jpg'
    finally:
        window.close()


def test_the_pair_waiting_for_its_processed_chain_is_cancelled_by_the_user(tmp_path, monkeypatch, media):
    """Alt+S with Compare on, a shader still being written: Compare turned on again, the video
    played on, another video opened or the video closed fail the processed shot with the reason;
    Compare and the pause are never put back onto another video."""
    folder, files = media
    window, fake, view, shots = view_window(tmp_path, monkeypatch)

    def waiting(playing=False):
        window._event({'event': 'property-change', 'name': 'pause', 'data': not playing})
        window.compare.setChecked(True)
        window._shader_jobs.add('a shader being written')
        fake.clear()
        before = len(shots.calls)
        assert view.screenshot_pair() is not None and view.pair_wait is not None
        assert len(shots.calls) == before + 1 and window.compare.isChecked()    # the original only, as shown
        (request,) = view.shots
        window._event({'request_id': request, 'error': 'success', 'data': {}})
        assert not window.compare.isChecked()      # switched once mpv has answered for the original
        return before

    try:
        load(window, fake, files['Ep 1.mkv'])
        params(window)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 62.5})
        # B during the wait: no shot with Compare on (it would be the original); the pause it asked for ends.
        before = waiting(playing=True)
        assert ('pause', True) in fake.sets()
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        window.compare.setChecked(True)
        window._shader_jobs.clear()
        QTest.qWait(120)
        assert len(shots.calls) == before + 1 and view.pair_wait is None and window.compare.isChecked()
        assert texts(fake)[-1] == ('Screenshot pair failed (processed) · Compare original was turned on again · '
                                   'saved Ep 1 0-01-02.500 original.png'), texts(fake)
        assert fake.sets()[-1] == ('pause', False)
        # Played on during the wait: the frame is gone; the pause is the user's, Compare is put back.
        before = waiting()
        window._event({'event': 'property-change', 'name': 'pause', 'data': False})
        assert view.pair_wait is None and window.compare.isChecked() and ('pause', False) not in fake.sets()
        assert texts(fake)[-1].startswith('Screenshot pair failed (processed) · the video was played on')
        window._shader_jobs.clear()
        QTest.qWait(120)
        assert len(shots.calls) == before + 1
        # Another video opened during the wait: nothing of the pair reaches it, Compare as the viewer had it.
        before = waiting(playing=True)
        load(window, fake, files['Ep 2.mkv'])
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        assert view.pair_wait is None and window.compare.isChecked()
        assert any(t.startswith('Screenshot pair failed (processed) · another video opened') for t in texts(fake))
        window._shader_jobs.clear()
        QTest.qWait(120)
        assert len(shots.calls) == before + 1 and ('pause', False) not in fake.sets()
        # Played on before mpv has answered for the first shot (Compare off: the processed one): the original is
        # not taken; Compare is left as it is and the pause sent nowhere; said with mpv's answer.
        window._event({'event': 'property-change', 'name': 'pause', 'data': False})
        window.compare.setChecked(False)
        fake.clear()
        before = len(shots.calls)
        assert view.screenshot_pair() is not None
        (request,) = view.shots
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})     # the pair's own
        window.compare.setChecked(True)                                                 # the user's, meanwhile
        fake.clear()
        window._event({'event': 'property-change', 'name': 'pause', 'data': False})    # played on
        assert view.pair_wait is not None and len(shots.calls) == before + 1       # until mpv answers for the first
        assert [a for a in fake.calls if a[0] == 'set_property'] == []                  # nothing before the answer
        window._event({'request_id': request, 'error': 'success', 'data': {}})
        assert not view.shots and len(shots.calls) == before + 1 and not window.compare.isChecked()   # put back
        assert view.pair_wait is None
        assert ('pause', False) not in fake.sets()
        assert texts(fake)[-1].startswith('Screenshot pair failed (original) · the video was played on · saved')
        # The video closed during the wait: no pause sent; Compare as the viewer had it.
        before = waiting(playing=True)
        window.close_file()
        assert view.pair_wait is None and window.compare.isChecked() and ('pause', False) not in fake.sets()
        # said on the home page and in the Playback log
        assert 'Player: Screenshot pair failed (processed) · the video was closed' in window.backend.last_log
        window._shader_jobs.clear()
        QTest.qWait(120)
        assert len(shots.calls) == before + 1 and ('pause', False) not in fake.sets()
        # Played on, the video closed, or another video opened while the second shot is out (the original,
        # with Compare original on): mpv's answer for it ends the pair; Compare is put back as the viewer had it (off),
        # as the video ends or with the answer after playing on; the pair is said as it went (both saved here), once.
        failed = []
        monkeypatch.setattr(view, '_failed', failed.append)
        for end in ('played on', 'closed', 'opened'):
            load(window, fake, files['Ep 1.mkv'])
            params(window)
            window._event({'event': 'property-change', 'name': 'time-pos', 'data': 62.5})
            window._event({'event': 'property-change', 'name': 'pause', 'data': False})
            window.compare.setChecked(False)
            view.last_shot = None
            assert view.screenshot_pair() is not None
            (request,) = view.shots
            window._event({'event': 'property-change', 'name': 'pause', 'data': True})     # the pair's own
            window._event({'request_id': request, 'error': 'success', 'data': {}})
            assert window.compare.isChecked() and len(view.shots) == 1     # the original out
            (request,) = view.shots
            if end == 'played on':
                window._event({'event': 'property-change', 'name': 'pause', 'data': False})
            elif end == 'closed':
                window.close_file()
            else:
                load(window, fake, files['Ep 2.mkv'])
                window._event({'event': 'property-change', 'name': 'pause', 'data': False})   # it plays
            assert window.compare.isChecked() == (end == 'played on'), end
            fake.clear()
            window._event({'request_id': request, 'error': 'success', 'data': {}})
            assert not view.shots and view.pair_wait is None and not view.resume, end
            assert ('pause', False) not in fake.sets(), end
            assert not window.compare.isChecked(), end
            assert view.last_shot is not None and view.last_shot.name.endswith(' processed.png'), end
            assert failed == [], (end, failed)
    finally:
        window._shader_jobs.clear()
        window.close()


# ------------------------------------------------------------------ reopenings and what the W key says
HD = {**UHD, 'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080}


def said(fake):
    return [t for t in texts(fake) if t.startswith('Picture: Auto crop')]


def played(window, at=120.0):
    window._event({'event': 'property-change', 'name': 'time-pos', 'data': at})
    window._record_current()


def w_before_the_picture(window, fake, view, path):
    window.open_path(path)
    listed(window)
    window._event({'event': 'start-file'})
    window._event({'event': 'file-loaded'})
    window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
    view.set_mode('crop-1.85')
    press(window, K.Key_W)
    assert view.mode == 'auto' and view.auto_osd and said(fake)[-1] == 'Picture: Auto crop'


def test_auto_crop_stores_no_crop_found_on_a_file_whose_start_mixes_sizes(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    auto_checks(view, monkeypatch)
    ep1 = files['Ep 1.mkv']
    try:
        load(window, fake, ep1)
        view.set_mode('auto', False)
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10, opening=crop_check.MIXED))
        assert view.crop == '3840x1608+0+276' and view._auto_record() is None
        played(window)
        assert window.library.entry(ep1).extras['view'] == {'mode': 'auto'}
    finally:
        window.close()


def test_w_says_a_state_known_when_it_is_pressed_once(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    auto_checks(view, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        view.set_mode('auto', False)
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        view.set_mode('crop-1.85', False)
        press(window, K.Key_W)
        assert said(fake)[-1] == 'Picture: Auto crop · 2.39:1'
        before = len(said(fake))
        params(window)
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        assert said(fake)[before:] == []
    finally:
        window.close()


def test_ws_pending_word_is_not_carried_to_the_next_file(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    try:
        w_before_the_picture(window, fake, view, files['Ep 1.mkv'])
        before = len(said(fake))
        load(window, fake, files['Ep 2.mkv'])
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert len(starts) == 1 and view.crop == '3840x1608+0+276' and said(fake)[before:] == []
    finally:
        window.close()


def test_ws_pending_word_ends_when_the_menu_leaves_auto_crop(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    auto_checks(view, monkeypatch)
    try:
        w_before_the_picture(window, fake, view, files['Ep 1.mkv'])
        view.set_mode('fit', False)
        view.set_mode('auto', False)
        before = len(said(fake))
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert view.crop == '3840x1608+0+276' and said(fake)[before:] == []
    finally:
        window.close()


def test_ws_pending_word_says_no_empty_state(tmp_path, monkeypatch, media):
    """A track list again while the picture is still not known: nothing is said; the shape once found."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    auto_checks(view, monkeypatch)
    try:
        w_before_the_picture(window, fake, view, files['Ep 1.mkv'])
        before = len(said(fake))
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        assert said(fake)[before:] == []
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        assert said(fake)[before:] == ['Picture: Auto crop · 2.39:1']
    finally:
        window.close()


def test_ws_pending_word_names_no_shape_of_a_stored_crop_dropped_for_another_size(tmp_path, monkeypatch, media):
    """A crop stored for 3840x2160; W before the picture; the picture comes at 1920x1080: the stored crop is
    dropped and the file checked again, and the OSD names no shape of the dropped crop."""
    folder, files = media
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    starts = auto_checks(view, monkeypatch)
    ep1 = files['Ep 1.mkv']
    try:
        load(window, fake, ep1)
        view.set_mode('auto', False)
        params(window)
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        played(window)
        window.close_file()
        window.open_path(ep1)
        listed(window)
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        view.set_mode('crop-1.85')
        press(window, K.Key_W)
        before = len(said(fake))
        params(window, HD)
        assert said(fake)[before:] == [] and view.crop == '' and len(starts) == 2
    finally:
        window.close()


def test_a_result_found_before_the_same_file_loads_again_is_said_when_it_loads(tmp_path, monkeypatch, media):
    """W, then the same file reloaded at its position, its verdict and picture before file-loaded: the crop
    applies at file-loaded and the OSD says it."""
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    auto_checks(view, monkeypatch)
    try:
        load(window, fake, media[1]['Ep 1.mkv'])
        params(window)
        view.set_mode('crop-1.85', False)
        press(window, K.Key_W)
        assert view.auto_osd and view.crop_check.running
        window.open_source(resume=True)
        window._event({'event': 'start-file'})
        assert not window.loaded and not window.video_params and view.auto_osd and view.crop_check.running
        view.crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
        params(window)
        assert not window.loaded and view.auto_osd and not view.crop
        window._event({'event': 'file-loaded'})
        assert view.crop == '3840x1608+0+276'
        assert texts(fake)[-1] == 'Picture: Auto crop · 2.39:1' and not view.auto_osd
    finally:
        window.close()


def test_a_disc_opened_again_after_its_time_changed_keeps_its_view(tmp_path, monkeypatch):
    """A disc has no key (it is never checked): opened again while it plays, after its file's time changed and
    with no resume entry (no duration), it keeps Fill."""
    disc = tmp_path / 'Example.iso'
    disc.write_bytes(b'VIDEO_TS' + bytes(512))
    window, fake, view, _ = view_window(tmp_path, monkeypatch)
    try:
        load(window, fake, disc, duration=0)
        assert loadfile(fake)[1] == 'dvd://' and view.auto_cannot == 'a disc'
        view.set_mode('fill', False)
        assert window.library.entry(disc) is None
        stamp = disc.stat().st_mtime_ns + 2_000_000_000
        os.utime(disc, ns=(stamp, stamp))
        window.open_path(disc)
        assert view.mode == 'fill' and loadfile(fake)[4]['panscan'] == '1'
    finally:
        window.close()
