# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Brightness, Contrast and Saturation (config.LEVELS): one definition for both players and the extension's
page. The players hand mpv its own levels, mapped to that definition, for SDR video only, neutral ones for HDR
video and while Compare original shows the original; three sliders on Post-processing, the same in every menu."""
import itertools

import pytest

from luxacris import config, player_ui
from luxacris.browser_protocol import validate, validate_picture
from luxacris.media_colour import Colour
from luxacris.player_picture import MPV_LEVELS
from step_sliders import pick, slider
from test_picture_status import change, youtube  # noqa: F401

SDR = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886',
       'primaries': 'bt.709', 'colormatrix': 'bt.709'}
HDR = {**SDR, 'gamma': 'pq', 'primaries': 'bt.2020', 'colormatrix': 'bt.2020-ncl'}
BT709 = (0.2126, 0.7152, 0.0722)


def to_rgb(y, cb, cr, k=BT709):
    kr, kg, kb = k
    r = y + 2 * (1 - kr) * cr
    b = y + 2 * (1 - kb) * cb
    return r, (y - kr * r - kb * b) / kg, b


def defined(y, cb, cr, brightness, contrast, saturation):
    """The levels as config.LEVELS defines them, on a pixel of the video's signal (Y' 0..1, Cb and Cr around 0)."""
    c, s = contrast / 100, saturation / 100
    return to_rgb((y - 0.5) * c + 0.5 + brightness / 100, cb * c * s, cr * c * s)


def as_mpv_applies(y, cb, cr, props):
    """mpv's brightness, contrast and saturation as it applies them (video/csputils.c, then libplacebo's
    pl_color_repr_decode): saturation scales Cb and Cr, contrast every channel, brightness is added to each."""
    gain, offset = (props['contrast'] + 100) / 100, props['brightness'] / 100
    saturation = (props['saturation'] + 100) / 100
    return tuple(gain * v + offset for v in to_rgb(y, cb * saturation, cr * saturation))


def mpv_levels(*levels):
    return list(config.levels_properties(*levels).items())


@pytest.fixture
def sent(youtube, monkeypatch):
    """The levels the player sends mpv, in order, with mpv running (DisplayIntegration.apply sends too)."""
    calls = []
    record = youtube.backend.set
    monkeypatch.setattr(type(youtube.backend), 'connected', property(lambda _: True))

    def setting(key, value):
        if key in config.LEVELS:
            calls.append((key, value))
        record(key, value)
    monkeypatch.setattr(youtube.backend, 'set', setting)
    return calls


def test_mpvs_own_levels_give_the_definition():
    pixels = [(y, cb, cr) for y in (0.0, 0.1, 0.5, 0.93) for cb in (-0.4, 0.0, 0.3) for cr in (-0.2, 0.0, 0.45)]
    for levels in itertools.product((-20, -3, 0, 20), (50, 95, 100, 150), (0, 100, 135, 200)):
        props = config.levels_properties(*levels)
        assert all(-100 <= value <= 100 for value in props.values()), (levels, props)     # mpv's ranges
        for pixel in pixels:
            assert as_mpv_applies(*pixel, props) == pytest.approx(defined(*pixel, *levels), abs=1e-12), levels
    assert MPV_LEVELS == {'brightness': 0, 'contrast': 0, 'saturation': 0}


def test_the_browser_may_send_a_whole_level_within_its_limits_only():
    for key, (low, high, _step, neutral) in config.LEVELS.items():
        for value in (low, neutral, high, neutral + 1):
            assert validate_picture({key: value}) == {key: value}
        assert validate({'action': 'picture', 'video': 'aqz-KE-bpKQ', 'value': {key: high}})
        for value in (low - 1, high + 1, float(neutral), True, str(neutral), None):
            with pytest.raises(ValueError):
                validate_picture({key: value})


def test_the_levels_follow_the_videos_kind(youtube, sent):
    youtube.set_picture({'brightness': 10, 'contrast': 130, 'saturation': 50})
    assert sent == []                                       # no video: its kind is not known
    youtube.display.expect(Colour('h264', transfer=1))      # the header of a file being opened says SDR
    youtube.display.apply()
    assert sent == mpv_levels(10, 130, 50)
    sent.clear()
    youtube.set_picture({'saturation': 55})
    assert sent == [('saturation', -45)]                    # only what mpv does not have
    sent.clear()
    youtube.loaded = True
    change(youtube, 'video-params', HDR)                    # its frames say HDR: mpv's neutral
    assert sent == mpv_levels(0, 100, 100)
    sent.clear()
    youtube.set_picture({'brightness': 12})
    change(youtube, 'video-params', SDR)
    assert sent == mpv_levels(12, 130, 55)


def test_compare_original_takes_the_levels_away_and_gives_them_back(youtube, sent):
    youtube.loaded = True
    change(youtube, 'video-params', SDR)
    youtube.set_picture({'contrast': 80})
    sent.clear()
    youtube.compare.click()
    assert sent == mpv_levels(0, 100, 100)[:2]          # mpv's saturation is neutral already
    assert not youtube.contrast.isEnabled()             # the YouTube window's field, as its other choices
    sent.clear()
    youtube.compare.click()
    assert sent == mpv_levels(0, 80, 100)[:2]


def test_a_level_change_starts_no_new_reading(youtube, sent, monkeypatch):
    """The levels cost nothing: a change is not part of the chain Fit to this GPU measures, and what mpv renders
    otherwise is the same, so the passes read before still hold."""
    youtube.loaded = True
    change(youtube, 'video-params', SDR)
    youtube.apply_picture()
    looked_up, changed = [], []
    monkeypatch.setattr(youtube, '_tier_lookup', lambda chain, props: looked_up.append(dict(props)) and False)
    monkeypatch.setattr(youtube, 'picture_changed', lambda: changed.append(True))
    youtube.set_picture({'brightness': 4, 'contrast': 140, 'saturation': 0})
    assert sent and looked_up and not changed
    assert not any(key in props for props in looked_up for key in config.LEVELS)


def test_a_new_mpv_gets_the_levels_again(youtube, sent):
    youtube.loaded = True
    change(youtube, 'video-params', SDR)
    youtube.set_picture({'brightness': -7})
    sent.clear()
    youtube._ready()                    # mpv restarted: its levels are neutral
    assert sent == [('brightness', -7)]


def test_post_processing_has_three_sliders_between_debanding_and_rescale(youtube):
    rows = player_ui.picture_rows(youtube, 'post')
    titles = [row.get('title') for row in rows]
    assert titles[titles.index('Debanding') + 1:titles.index('Rescale')] == ['Brightness', 'Contrast', 'Saturation']
    sliders = {row['title']: row for row in rows if row['kind'] == 'slider'}
    for title, value, count, labels, step in (('Brightness', '0', 41, ['−20', '0', '+20'], ('+5', 5)),
                                              ('Contrast', '100 %', 21, ['50 %', '100 %', '150 %'], ('125 %', 125)),
                                              ('Saturation', '100 %', 41, ['0 %', '100 %', '200 %'], ('125 %', 125))):
        row = sliders[title]
        assert row['value'] == value and len(row['steps']) == count and row['tip'] == player_ui.PICTURE_TIPS[title]
        assert [s['label'] for s in row['steps'] if s['label']] == labels
        assert [s['title'] for s in row['steps'] if s['checked']] == [value]
        chosen = next(s for s in row['steps'] if s['title'] == step[0])
        assert chosen['change'] == {title.lower(): step[1]}
    # a level off the sliders' grid (typed in the YouTube window's field) is a step of its own
    youtube.set_picture({'contrast': 103})
    steps = next(row for row in player_ui.picture_rows(youtube, 'post') if row.get('title') == 'Contrast')['steps']
    assert len(steps) == 22 and [s['title'] for s in steps if s['checked']] == ['103 %']
    # HDR video: a level that would change the picture says why it does not
    youtube.loaded = True
    change(youtube, 'video-params', HDR)
    rows = player_ui.picture_rows(youtube, 'post')
    assert {row['title']: row['value'] for row in rows if row['kind'] == 'slider'} == {
        'Brightness': '0', 'Contrast': '103 % · SDR video only', 'Saturation': '100 %'}
    # the browser's in-page menu receives the same rows
    page = player_ui.menu_page(youtube, 'post')
    assert [row for row in page['rows'] if row['kind'] == 'slider'] == [row for row in rows if row['kind'] == 'slider']


def test_a_pick_on_a_slider_changes_the_playing_picture_at_once(youtube, sent):
    youtube.loaded = True
    change(youtube, 'video-params', SDR)
    menu = youtube.settings_menu
    menu.options('post')
    pick(menu, 'Saturation', '60 %')
    assert youtube.saturation.value() == 60 and sent == [('saturation', -40)]
    assert slider(menu, 'Saturation').value == '60 %'           # the page is drawn again with it


def test_the_youtube_windows_field_changes_and_keeps_the_level(youtube, sent):
    youtube.loaded = True
    change(youtube, 'video-params', SDR)
    box = youtube.contrast
    assert (box.minimum(), box.maximum(), box.singleStep(), box.value(), box.suffix()) == (50, 150, 5, 100, ' %')
    assert box.toolTip() == player_ui.PICTURE_TIPS['Contrast'] and youtube.brightness.suffix() == ''
    box.setValue(115)
    assert sent == mpv_levels(0, 115, 100)[:2] and int(youtube.settings.value('contrast')) == 115


def test_a_level_kept_as_text_in_a_settings_file_comes_back_as_its_number(tmp_path, monkeypatch):
    """An ini file keeps a number as text, as a new process reads it."""
    from PySide6.QtCore import QSettings
    from test_youtube_parity import make_youtube
    make_youtube(tmp_path, monkeypatch).close()                 # its settings, with its Defaults preset
    values = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    values.setValue('saturation', '135')
    values.sync()
    window = make_youtube(tmp_path, monkeypatch)
    try:
        assert window.saturation.value() == 135
    finally:
        window.close()
