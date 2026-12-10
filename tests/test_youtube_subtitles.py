# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The local player's subtitle choices in the YouTube player: Second subtitles (Shift+S), Text style, Subtitle mode
and Brightness in HDR on its Subtitles page, in its own window and in the page's menu, with the local player's rows,
keys and words (player_subtitles, player_ui, subtitle_text, display_menu, browser_bridge); and the captions a YouTube
video starts with: as YouTube's page showed them at the viewer's switch, then the viewer's last choice, else the
Subtitle mode (SubtitlesMixin._apply_subtitle_mode)."""
import os

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from luxacris import display_menu, subtitle_text
from luxacris.display_output import DisplaySetup, dump_display
from luxacris.browser_protocol import validate
from luxacris.player_ui import menu_page, menu_rows
from luxacris.subtitles import caption_choice, caption_track
from step_sliders import pick, slider_names
from test_youtube_parity import make_local, make_youtube, rendered, window  # noqa: F401
from test_youtube_hdr_output import HDR_DESKTOP

VIDEO = 'aqz-KE-bpKQ'
# A YouTube video as mpv lists it through yt-dlp: its captions in several languages, English twice (a caption
# track and YouTube's automatic captions of the original audio, '-orig').
TRACKS = [{'type': 'video', 'id': 1, 'selected': True}, {'type': 'audio', 'id': 1, 'lang': 'en', 'selected': True},
          {'type': 'sub', 'id': 1, 'lang': 'de', 'title': 'German'},
          {'type': 'sub', 'id': 2, 'lang': 'en-US-orig', 'title': 'English (United States) (Original)'},
          {'type': 'sub', 'id': 3, 'lang': 'en', 'title': 'English'},
          {'type': 'sub', 'id': 4, 'lang': 'fr', 'title': 'French'}]
SUBTITLE_ROWS = ['Second subtitles', 'Size and position', 'Text style', 'Subtitle delay', 'Subtitle mode']


def recorded(window, monkeypatch):
    """What the window sends mpv and says on the OSD, in order."""
    window.sets, window.shown = [], []
    monkeypatch.setattr(window.backend, 'set', lambda key, value: window.sets.append((key, value)))
    monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: window.shown.append(text))
    return window


def opens(window, tracks=TRACKS, captions=None):
    """A new video opens in the YouTube window (captions: as a hand-over says YouTube showed them) and mpv lists its
    tracks; mpv starts it with no subtitles (load_options)."""
    window._new_video(None, captions)
    window.loaded = True
    window._tracks([dict(t) for t in tracks])


def youtube(tmp_path, monkeypatch, name='player'):
    return recorded(make_youtube(tmp_path, monkeypatch, name), monkeypatch)


# ---------------------------------------------------------------- the Subtitles page, both players

def test_both_subtitles_pages_have_the_local_players_rows_in_its_order(window):
    """Below the tracks: Second subtitles while a video is open, Size and position, Text style, Subtitle delay,
    Subtitle mode, the slider Brightness in HDR, then Load subtitles…, in both players (one definition)."""
    menu = window.settings_menu
    window.loaded = False
    menu.open_page('subtitles')
    titles = rendered(menu)[0]
    assert 'Second subtitles' not in titles
    window.loaded = True
    menu.open_page('subtitles')
    titles = rendered(menu)[0]
    rows = [t for t in titles if t in (*SUBTITLE_ROWS, 'Load subtitles…')]
    assert rows == [*SUBTITLE_ROWS, 'Load subtitles…']
    assert titles.index('Subtitle mode') + 1 == titles.index('Load subtitles…')
    assert slider_names(menu) == [f"Brightness in HDR {display_menu.sub_white_value(window)}"]
    menu.hide()


def test_brightness_in_hdr_is_one_setting_and_both_players_send_it(tmp_path, monkeypatch):
    """The slider on the YouTube player's Subtitles page changes the shared display setting (display/sub_white), sent
    at once as sub-hdr-peak on an HDR output; the local player reads the same value. On an SDR output the row says
    the white is not used, as the local player's does."""
    from luxacris.backend import MpvBackend
    window = youtube(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window.display.info = HDR_DESKTOP
        menu = window.settings_menu
        menu.open_page('subtitles')
        pick(menu, 'Brightness in HDR', '250 nits')
        assert window.display.setup.sub_white == 250 and ('sub-hdr-peak', 250) in window.sets
        assert window.settings.value('display/sub_white') in ('250', 250) and menu.page == 'subtitles'
        pick(menu, 'Brightness in HDR', 'Windows SDR white')
        assert window.display.setup.sub_white == 0 and window.settings.value('display/sub_white') == 'windows'
        # a display setting, which both players share (settings_check.PlayerSettings' picture keys)
        assert 'sub_white' in dump_display(DisplaySetup())
        monkeypatch.setattr(display_menu, 'output_hdr', lambda p: False)
        assert display_menu.sub_white_value(window) == 'Not used · SDR output'
        menu.hide()
    finally:
        window.close()


# ---------------------------------------------------------------- Text style

def test_the_text_style_page_is_one_definition_and_each_player_keeps_its_own(window, monkeypatch):
    """Colour, Edge, Outline, the switch and Reset from subtitle_text.rows in both players: a pick is sent at once,
    kept in the player's own settings and stays on the page; the row reads it."""
    from luxacris.backend import MpvBackend
    recorded(window, monkeypatch)
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
    menu = window.settings_menu
    menu.open_page(subtitle_text.PAGE)
    titles, texts = rendered(menu)
    assert titles == ['White', 'Yellow', 'Light grey', 'Outline', 'Outline and shadow', 'Box', 'Thin', 'Normal',
                      'Thick', 'Apply to styled subtitles (ASS)']
    assert texts == [subtitle_text.NOTE, 'Colour', 'Edge', 'Outline', subtitle_text.ASS_NOTE]
    window.place_subtitles(fresh=True)
    assert not any(key == 'sub-color' for key, _ in window.sets)          # mpv's own until one is chosen
    for title, change in (('Yellow', 'yellow'), ('Box', 'box'), ('Thick', 'thick')):
        next(b for b in menu.page_widgets() if b.property('title') == title).click()
        assert menu.page == subtitle_text.PAGE
    assert window.subtitle_text == ('yellow', 'box', 'thick', False)
    assert {('sub-color', '#FFE600'), ('sub-border-style', 'background-box'), ('sub-outline-size', 3.0)} <= set(window.sets)
    assert subtitle_text.restored(window.settings) == window.subtitle_text
    menu.open_page('subtitles')
    assert 'Text style' in rendered(menu)[0]
    assert subtitle_text.value(window.subtitle_text) == 'Yellow · box · thick outline'
    window.change_subtitle_text('ass')
    assert window.subtitle_text.ass and ('sub-ass-override', 'force') in window.sets
    window.change_subtitle_text('ass')                                     # the switch turned back
    assert not window.subtitle_text.ass and window.sets[-1] == ('sub-ass-override', 'scale')
    window.sets.clear()
    window.change_subtitle_text('reset')
    assert window.subtitle_text == subtitle_text.DEFAULT and ('sub-color', '#FFFFFF') in window.sets   # back: sent
    menu.hide()


def test_the_youtube_player_starts_a_new_mpv_with_its_text_style(tmp_path, monkeypatch):
    from luxacris.backend import MpvBackend
    kept = QSettings(str(tmp_path / 'kept.ini'), QSettings.Format.IniFormat)
    subtitle_text.save(kept, subtitle_text.Style('grey', 'shadow', 'thin', True))
    kept.sync()
    window = youtube(tmp_path, monkeypatch, 'kept')
    try:
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window.place_subtitles(fresh=True)
        assert subtitle_text.properties(window.subtitle_text).items() <= set(window.sets)
        assert ('sub-ass-override', 'force') in window.sets and ('sub-color', '#C8C8C8') in window.sets
    finally:
        window.close()


def test_the_page_sets_the_text_style(tmp_path, monkeypatch):
    """'subtitleText': a change's name (subtitle_text.CHANGES); the reply carries the page and the row."""
    from luxacris.browser_bridge import BrowserBridge
    for name in subtitle_text.CHANGES:
        assert validate({'action': 'subtitleText', 'video': VIDEO, 'value': name})['value'] == name
    for bad in ('pink', '', None, ['yellow'], {'colour': 'yellow'}):
        with pytest.raises(ValueError):
            validate({'action': 'subtitleText', 'video': VIDEO, 'value': bad})
    window = youtube(tmp_path, monkeypatch)
    bridge = None
    try:
        bridge = BrowserBridge(window, name=f'luxacris-subs-text-{os.getpid()}-{id(window)}')
        window.source = f'https://www.youtube.com/watch?v={VIDEO}'
        bridge.page_video = VIDEO
        window.loaded = True
        state = bridge.handle({'action': 'subtitleText', 'video': VIDEO, 'value': 'yellow', 'page': subtitle_text.PAGE})
        assert window.subtitle_text.colour == 'yellow' and not window.shown       # the page's own rows say it
        assert state['menuRows']['sub_text']['value'] == 'Yellow · outline'
        assert state['pages'][subtitle_text.PAGE]['rows'] == menu_page(window, subtitle_text.PAGE)['rows']
    finally:
        if bridge is not None:
            bridge.close()
        window.close()


# ---------------------------------------------------------------- Second subtitles

def test_shift_s_shows_second_subtitles_in_the_youtube_window(tmp_path, monkeypatch):
    """Shift+S goes through the tracks in the Subtitles/CC page's order (its languages, then More languages), then
    off, said on the OSD; a video with no other track says so. The page lists them, Off first."""
    window = youtube(tmp_path, monkeypatch)
    try:
        opens(window)
        window.subtitles.setCurrentIndex(window.subtitles.findData(3))       # English
        window.sets.clear(), window.shown.clear()
        names = []
        for _ in range(4):
            window.key_callback('second_subtitles', None)()
            names.append(window.shown[-1])
        assert names == ['Second subtitles: English · Original', 'Second subtitles: French',
                         'Second subtitles: German', 'Second subtitles off']
        assert [v for k, v in window.sets if k == 'secondary-sid'] == [2, 4, 1, 'no']
        rows = menu_page(window, 'sub_second')['rows']
        assert [r['title'] for r in rows if r['kind'] == 'choice'] == ['Off', 'English · Original', 'French', 'German']
        assert all(r['next'] == 'subtitles' for r in rows if r['kind'] == 'choice')
        assert rows[0]['text'] == "Shown at the top, alongside the main subtitles (Shift+S). Image subtitles sit at the picture's top edge."
        opens(window, [t for t in TRACKS if t.get('id') != 1 or t['type'] != 'sub'][:3])     # one subtitle track
        window.subtitles.setCurrentIndex(1)
        window.key_callback('second_subtitles', None)()
        assert window.shown[-1] == 'No other subtitle track'
    finally:
        window.close()


def test_the_local_player_names_its_second_subtitles_as_before(tmp_path, monkeypatch):
    """The local player's page lists a track by its language, title and codec, and its row names it short, by
    language and codec, as before both players shared the page; the YouTube player names it as its Subtitles/CC page
    does (test_shift_s_shows_second_subtitles_in_the_youtube_window)."""
    from luxacris.player_ui import second_subtitle_rows, second_subtitles_value
    window = make_local(tmp_path, monkeypatch)
    try:
        window.loaded = True
        window.media_tracks = [{'type': 'sub', 'id': 1, 'lang': 'eng', 'codec': 'subrip'},
                               {'type': 'sub', 'id': 2, 'lang': 'ger', 'codec': 'subrip', 'title': 'German SDH'}]
        window.secondary_sid = 2
        assert second_subtitles_value(window) == 'German · SRT'
        assert [r['title'] for r in second_subtitle_rows(window) if r['kind'] == 'choice'] == [
            'Off', 'English · SRT', 'German SDH · SRT']
    finally:
        window.close()


def test_the_main_subtitles_take_the_second_track_and_the_second_takes_the_main(tmp_path, monkeypatch):
    """mpv refuses a track shown twice: picking the second subtitles' track as the main one swaps them (the main
    track mpv shows becomes the second), and from off turns the second off; the second goes before the main."""
    window = youtube(tmp_path, monkeypatch)
    try:
        opens(window)
        window._tracks([dict(t, selected=True) if t.get('id') == 3 and t['type'] == 'sub' else t for t in TRACKS])
        assert window.subtitles.currentData() == 3
        window.set_secondary(1, osd=False)
        window.sets.clear()
        window.subtitles.setCurrentIndex(window.subtitles.findData(1))
        assert window.sets[:2] == [('secondary-sid', 3), ('sid', 1)] and window.secondary_sid == 3
        window._tracks(TRACKS)                      # mpv shows none now: from off the second goes off
        window.set_secondary(4, osd=False)
        window.sets.clear()
        window.subtitles.setCurrentIndex(window.subtitles.findData(4))
        assert window.sets[:2] == [('secondary-sid', 'no'), ('sid', 4)] and window.secondary_sid == 'no'
    finally:
        window.close()


def test_a_reload_keeps_the_second_subtitles_and_another_video_starts_without(tmp_path, monkeypatch):
    """A reload of the video (another quality, a restart) starts mpv with no second subtitles and shows them again
    by their name once its tracks are read, whatever their ids then; another video, a page's next entry too, starts
    without them, in mpv as well (the entries' own options)."""
    window = youtube(tmp_path, monkeypatch)
    monkeypatch.setattr(window, '_ytdl_ready', lambda: '')
    try:
        opens(window)
        window.set_secondary(1, osd=False)                     # German
        options = window.load_options(0, False)
        assert (options['sid'], options['secondary-sid']) == ('no', 'no') and window.secondary_sid == 'no'
        renumbered = [dict(t, id=5 - t['id']) if t['type'] == 'sub' else t for t in TRACKS]
        window._tracks(renumbered)
        assert window.secondary_sid == 4 and window.second_name(window.second_track()) == 'German'
        window.sets.clear()
        window._tracks(renumbered)                              # a later track list: nothing to restore
        assert not any(k == 'secondary-sid' for k, _ in window.sets) and window.secondary_preference is None
        opens(window)
        assert window.secondary_sid == 'no' and window.secondary_preference is None
        window._send_entry_options('')
        entries = next(v for k, v in window.sets if k == 'user-data/luxacris/ytdlp')
        assert entries['subtitles'] == {'sid': 'no', 'secondary-sid': 'no'}
    finally:
        window.close()


def test_the_page_sets_the_second_subtitles_and_shift_s_is_its_key(tmp_path, monkeypatch):
    from luxacris.browser_bridge import BrowserBridge
    for good in ('no', 3):
        assert validate({'action': 'secondSubtitles', 'video': VIDEO, 'value': good})['value'] == good
    for bad in ('de', 0, -1, True, None, 2.5):
        with pytest.raises(ValueError):
            validate({'action': 'secondSubtitles', 'video': VIDEO, 'value': bad})
    window = youtube(tmp_path, monkeypatch)
    bridge = None
    try:
        bridge = BrowserBridge(window, name=f'luxacris-subs-second-{os.getpid()}-{id(window)}')
        window.source = f'https://www.youtube.com/watch?v={VIDEO}'
        bridge.page_video = VIDEO
        opens(window)
        state = bridge.handle({'action': 'secondSubtitles', 'video': VIDEO, 'value': 4, 'page': 'sub_second'})
        assert window.secondary_sid == 4 and state['menuRows']['sub_second'] == {'title': 'Second subtitles',
                                                                                 'value': 'French'}
        with pytest.raises(ValueError, match='no longer available'):
            bridge.handle({'action': 'secondSubtitles', 'video': VIDEO, 'value': 9})
        assert window.secondary_sid == 4
        assert bridge.handle({'action': 'status', 'page': None})['keys']['Shift+s'] == 'second_subtitles'
        bridge.handle({'action': 'key', 'video': VIDEO, 'value': 'second_subtitles'})
        assert window.secondary_sid == 1
    finally:
        if bridge is not None:
            bridge.close()
        window.close()


# ---------------------------------------------------------------- what starts a YouTube video's captions

def test_caption_choices_carry_a_language_and_kind_and_find_it_on_another_video():
    english, generated = TRACKS[4], TRACKS[3]
    assert [caption_choice(t) for t in (None, english, generated, {'id': 9, 'type': 'sub'})] == [
        'off', ('en', False), ('en-US', True), None]
    assert caption_track(TRACKS, 'off') == 'no'
    assert caption_track(TRACKS, ('en', False)) == 3 and caption_track(TRACKS, ('en', True)) == 2
    assert caption_track(TRACKS, ('en-GB', False)) == 3                 # the language, whatever its region
    regions = [{'type': 'sub', 'id': 5, 'lang': 'en-US', 'title': 'English'}, {'type': 'sub', 'id': 6, 'lang': 'en-GB'}]
    assert caption_track(regions, ('en-GB', False)) == 6 and caption_track(regions, ('en', False)) == 5   # its region first
    assert caption_track([TRACKS[2], TRACKS[3]], ('en', False)) == 2    # another kind before no captions
    assert caption_track(TRACKS, ('es', False)) is None


@pytest.mark.parametrize('shown, sid, outcome', [
    (('en', False), 3, 'as on YouTube'), (('en', True), 2, 'as on YouTube'), ('off', 'no', 'as on YouTube'),
    (('fr-CA', False), 4, 'as on YouTube')])
def test_a_handed_over_video_starts_with_the_captions_youtube_showed(tmp_path, monkeypatch, shown, sid, outcome):
    """The captions YouTube's own player showed as the viewer moved the video here: its language (a caption track,
    or its automatic captions), or off, whatever the Subtitle mode; the mode's row says so."""
    window = youtube(tmp_path, monkeypatch)
    try:
        window.subtitle_mode = 'always'
        opens(window, captions=shown)
        assert window.subtitles.currentData() == sid
        assert (('sid', sid) in window.sets) == (sid != 'no')
        assert window.subtitle_outcome == ('always', outcome)
        assert menu_rows(window)['sub_mode']['value'] == f'Always · {outcome}'
    finally:
        window.close()


def test_youtubes_language_with_no_track_here_stays_off_and_says_why(tmp_path, monkeypatch):
    """An auto-translation YouTube showed (yt-dlp gives the player none) or a language the video lacks here: off,
    said on the OSD and on the mode's row; never another language in its place."""
    window = youtube(tmp_path, monkeypatch)
    try:
        opens(window, captions=('es', False))
        assert window.subtitles.currentData() == 'no' and not any(k == 'sid' for k, _ in window.sets)
        assert window.shown == ['Spanish subtitles are not offered for this video here.']
        assert window.subtitle_outcome == ('auto', 'Spanish not offered here')
        window.shown.clear()
        opens(window, [t for t in TRACKS if t['type'] != 'sub'], captions=('es', False))   # no subtitles at all
        assert window.shown == [] and window.subtitle_outcome == ('auto', 'no subtitles')
    finally:
        window.close()


def test_the_next_videos_start_with_the_last_choice_until_a_mode_is_picked(tmp_path, monkeypatch):
    """YouTube's captions at the switch carry to the next videos (YouTube's next video, a page's entry, an open in
    the window), as YouTube keeps them on; a track or Off picked in the player since does the same; a Subtitle mode
    picked then decides from the next video, in the account's language, then English."""
    window = youtube(tmp_path, monkeypatch)
    try:
        opens(window, captions=('de', False))
        assert window.subtitles.currentData() == 1
        opens(window)
        assert window.subtitles.currentData() == 1 and window.subtitle_outcome == ('auto', 'as on YouTube')
        window.subtitles.setCurrentIndex(window.subtitles.findData(2))    # the viewer's pick: automatic English
        assert window.subtitle_outcome == ('auto', 'your choice')
        opens(window)
        assert window.subtitles.currentData() == 2 and window.subtitle_outcome == ('auto', 'kept your choice')
        window.toggle_captions()                                          # C: off
        opens(window)
        assert window.subtitles.currentData() == 'no'
        window.set_subtitle_mode('always')
        assert window.shown[-1] == 'Subtitle mode: Always · from the next video'
        assert menu_rows(window)['sub_mode']['value'] == 'Always · next video'
        window.account_language = 'fr-FR'
        opens(window)
        assert window.subtitles.currentData() == 4 and window.subtitle_outcome == ('always', 4)
        assert menu_rows(window)['sub_mode']['value'] == 'Always · French'
        window.set_subtitle_mode('off')                                   # Off also turns them off now
        assert window.subtitles.currentData() == 'no' and window.shown[-1] == 'Subtitles off'
        assert window.settings.value('subtitles/mode') == 'off'
    finally:
        window.close()


def test_without_youtubes_captions_the_mode_picks_for_the_account_language(tmp_path, monkeypatch):
    """An open in the window, a first video with no reading: Auto shows full subtitles where the audio is not in
    the viewer's language, else only forced ones (YouTube's have none); Off shows none."""
    window = youtube(tmp_path, monkeypatch)
    japanese = [dict(t, lang='ja') if t['type'] == 'audio' else t for t in TRACKS]
    try:
        window.account_language = 'de-DE'
        opens(window, japanese)
        assert window.subtitles.currentData() == 1 and window.subtitle_outcome == ('auto', 1)
        assert menu_rows(window)['sub_mode']['value'] == 'Auto · German'
        window.sets.clear()
        opens(window)                                     # English audio: English is the viewer's too
        assert window.subtitles.currentData() == 'no' and window.subtitle_outcome == ('auto', 'off for this video')
        assert not any(k == 'sid' for k, _ in window.sets)
    finally:
        window.close()


def test_a_reload_keeps_the_captions_the_video_started_with(tmp_path, monkeypatch):
    """The captions YouTube's page or the mode started are the video's choice: a reload shows them again by name."""
    window = youtube(tmp_path, monkeypatch)
    try:
        opens(window, captions=('en', True))
        assert window.subtitle_preference == (window.subtitles.currentText(), False) and window.subtitles.currentData() == 2
        window.restore_subtitle = True                                    # as open_source(resume=True) sets it
        window.sets.clear()
        window._tracks([dict(t, id=7) if t.get('id') == 2 and t['type'] == 'sub' else t for t in TRACKS])
        assert ('sid', 7) in window.sets
    finally:
        window.close()


def test_the_hand_over_carries_youtubes_captions_to_the_open(tmp_path, monkeypatch):
    """'captions' at the viewer's switch: 'off' or {language, generated}, checked, handed to the open as the player
    keeps it; a hand-over without it (a video that follows, an older extension) leaves the player's own."""
    from test_youtube_parity import OPENED, taken_window
    opened = {**OPENED, 'video': VIDEO}
    assert validate({**opened, 'captions': 'off'})['captions'] == 'off'
    assert validate({**opened, 'captions': {'language': 'pt-BR', 'generated': True}})['captions'] == ('pt-BR', True)
    assert 'captions' not in validate(opened)
    for bad in ('on', None, {'language': 'en'}, {'language': 'en', 'generated': 1}, {'language': 'e', 'generated': False},
                {'language': 'en', 'generated': False, 'name': 'English'}, ['en', False]):
        with pytest.raises(ValueError):
            validate({**opened, 'captions': bad})
    window, bridge = taken_window(tmp_path, monkeypatch, 'captions')
    try:
        for given, want in (({'captions': {'language': 'de', 'generated': False}}, ('de', False)), ({}, None)):
            bridge.handle({**OPENED, **given})
            bridge._ready()
            assert window.opens[-1]['captions'] == want
    finally:
        bridge.close()
        window.close()


def test_the_page_picks_the_subtitle_mode(tmp_path, monkeypatch):
    from luxacris.browser_bridge import BrowserBridge
    for mode in ('auto', 'always', 'forced', 'off'):
        assert validate({'action': 'subtitleMode', 'video': VIDEO, 'value': mode})['value'] == mode
    for bad in ('Auto', '', None, 1):
        with pytest.raises(ValueError):
            validate({'action': 'subtitleMode', 'video': VIDEO, 'value': bad})
    window = youtube(tmp_path, monkeypatch)
    bridge = None
    try:
        bridge = BrowserBridge(window, name=f'luxacris-subs-mode-{os.getpid()}-{id(window)}')
        window.source = f'https://www.youtube.com/watch?v={VIDEO}'
        bridge.page_video = VIDEO
        opens(window, captions=('en', False))
        rows = menu_page(window, 'sub_mode')['rows']
        assert rows[0]['text'].startswith('Which subtitles start automatically.') and window.MODE_NOTE in rows[0]['text']
        assert [(r['title'], r.get('value', ''), r.get('checked', False)) for r in rows[1:]] == [
            ('Auto', 'as on YouTube', True), ('Always', '', False), ('Forced only', '', False), ('Off', '', False)]
        state = bridge.handle({'action': 'subtitleMode', 'video': VIDEO, 'value': 'forced', 'page': 'sub_mode'})
        assert window.subtitle_mode == 'forced' and window.caption_carry is None
        assert state['menuRows']['sub_mode']['value'] == 'Forced only · next video'
    finally:
        if bridge is not None:
            bridge.close()
        window.close()
