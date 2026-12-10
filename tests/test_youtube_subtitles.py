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
from luxacris.player_source import SourceMixin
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


def test_the_main_subtitles_take_the_second_track_and_the_second_takes_the_main(window, monkeypatch):
    """Both players: mpv refuses a track in two slots, so picking the second subtitles' track as the main one frees
    the second slot first, then shows the new main and the old main second; from off, or picked in the Advanced
    window's list (which moves first), the second goes off. The menu names mpv's main (main-selection 0), never the
    last track marked selected."""
    recorded(window, monkeypatch)
    window.loaded = True
    both = [dict(t, selected=True, **{'main-selection': 1 if t.get('id') == 3 else 0}) if t.get('id') in (1, 3)
            and t['type'] == 'sub' else t for t in TRACKS]
    window._tracks(both)                     # mpv shows German (1) as the main, English (3) second, listed after it
    assert window.subtitles.currentData() == 1
    window.set_secondary(3, osd=False)
    window.sets.clear()
    window.select_subtitle(3)                # either player's pick of English as the main
    assert [s for s in window.sets if s[0] in ('sid', 'secondary-sid')] == [
        ('secondary-sid', 'no'), ('sid', 3), ('secondary-sid', 1)]
    assert (window.subtitles.currentData(), window.secondary_sid) == (3, 1)
    window.select_subtitle('no')
    window.sets.clear()
    window.select_subtitle(1)                # the second's track from off: the second goes off
    assert [s for s in window.sets if s[0] in ('sid', 'secondary-sid')] == [('secondary-sid', 'no'), ('sid', 1)]
    assert window.secondary_sid == 'no'
    window.set_secondary(3, osd=False)
    window.sets.clear()
    window.subtitles.setCurrentIndex(window.subtitles.findData(3))     # the Advanced window's list
    assert [s for s in window.sets if s[0] in ('sid', 'secondary-sid')] == [('secondary-sid', 'no'), ('sid', 3)]
    assert (window.subtitles.currentData(), window.secondary_sid) == (3, 'no')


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

def handed_over(window, captions, tracks=TRACKS):
    """A new hand-over at the viewer's switch, as the browser's side starts it: a sequence of its own, its video
    starting with `captions` (how YouTube showed them: subtitles.caption_choice's form, or None: no reading)."""
    window.end_caption_sequence()
    opens(window, tracks, captions)


def test_every_checked_open_checks_again_unchanged():
    """The native host checks an open and relays what it checked; the player checks it again: whatever the check
    gives (captions shown or off, an audio track, YouTube's caption size, a follow) passes it again, unchanged, after a
    JSON round trip."""
    import json
    opened = {'action': 'open', 'url': f'https://www.youtube.com/watch?v={VIDEO}', 'position': 20, 'speed': 1,
              'paused': False, 'language': 'en', 'mode': 'attached', 'history': 'page', 'playId': 'a' * 32}
    for extra in ({}, {'captions': 'off'}, {'captions': {'language': 'en', 'generated': True}},
                  {'captions': {'language': 'zh-Hant', 'generated': False}}, {'audio': 'de'},
                  {'captionSize': 1, 'captionWritten': 1796766373974}, {'follow': 'b' * 32}, {'upNext': True}):
        once = validate({**opened, **extra})
        assert validate(json.loads(json.dumps(once))) == once, extra
    assert validate({**opened, 'captions': {'language': 'en', 'generated': True}})['captions'] == {
        'language': 'en', 'generated': True}


def test_the_hand_over_carries_youtubes_captions_to_the_open(tmp_path, monkeypatch):
    """'captions' at the viewer's switch: 'off' or {language, generated}, checked, the open taking it as the player's
    (code, automatic captions); a hand-over without it (an older extension) has none."""
    from test_youtube_parity import OPENED, taken_window
    opened = {**OPENED, 'video': VIDEO}
    assert validate({**opened, 'captions': 'off'})['captions'] == 'off'
    assert 'captions' not in validate(opened)
    for bad in ('on', None, {'language': 'en'}, {'language': 'en', 'generated': 1}, {'language': 'e', 'generated': False},
                {'language': 'en', 'generated': False, 'name': 'English'}):
        with pytest.raises(ValueError):
            validate({**opened, 'captions': bad})
    window, bridge = taken_window(tmp_path, monkeypatch, 'captions')
    try:
        for given, want in (({'captions': {'language': 'de', 'generated': False}}, ('de', False)),
                            ({'captions': 'off'}, 'off'), ({}, None)):
            bridge.handle({**OPENED, **given})
            bridge._ready()
            assert window.opens[-1]['captions'] == want
    finally:
        bridge.close()
        window.close()


def test_the_matcher_takes_what_youtube_showed_then_its_language_and_script():
    """The handed-over video: the track YouTube showed, its code and kind exactly (automatic captions are yt-dlp's
    '-orig' or so titled). The next videos: the language and script ('zh-Hant' is not 'zh-Hans'), a video's own track
    before automatic captions, then the same code. None where none matches."""
    english, automatic = TRACKS[4], TRACKS[3]
    assert [caption_choice(t) for t in (None, english, automatic, {'id': 9, 'type': 'sub'})] == [
        'off', ('en', False), ('en-US', True), None]
    assert caption_track(TRACKS, 'off') == 'no' and caption_track(TRACKS, 'off', exact=True) == 'no'
    assert caption_track(TRACKS, ('en', False), exact=True) == 3 and caption_track(TRACKS, ('en-US', True), exact=True) == 2
    assert caption_track(TRACKS, ('en', True), exact=True) is None       # YouTube's own en-US automatic: not 'en'
    titled = [{'type': 'sub', 'id': 8, 'lang': 'en', 'title': 'English (auto-generated)'}, TRACKS[4]]
    assert caption_track(titled, ('en', True), exact=True) == 8 and caption_track(titled, ('en', False), exact=True) == 3
    assert caption_track(TRACKS, ('en', True)) == 3                     # the next video: its own track first
    assert caption_track(TRACKS, ('en-GB', False)) == 3                 # the language, whatever its region
    regions = [{'type': 'sub', 'id': 5, 'lang': 'en-US', 'title': 'English'}, {'type': 'sub', 'id': 6, 'lang': 'en-GB'}]
    assert caption_track(regions, ('en-GB', False)) == 6 and caption_track(regions, ('en', False)) == 5   # its code first
    chinese = [{'type': 'sub', 'id': 7, 'lang': 'zh-Hans', 'title': 'Chinese (Simplified)'},
               {'type': 'sub', 'id': 9, 'lang': 'zh-Hant', 'title': 'Chinese (Traditional)'}]
    assert caption_track(chinese, ('zh-Hant', False), exact=True) == 9 and caption_track(chinese, ('zh-Hant', True)) == 9
    assert caption_track(chinese[:1], ('zh-Hant', False)) is None       # another script is no match
    assert caption_track([TRACKS[2], TRACKS[3]], ('en', False)) == 2    # automatic captions where it has no own
    assert caption_track(TRACKS, ('es', False)) is None


@pytest.mark.parametrize('shown, sid', [(('en', False), 3), (('en-US', True), 2), ('off', 'no'), (('fr', False), 4)])
def test_a_handed_over_video_starts_with_the_captions_youtube_showed(tmp_path, monkeypatch, shown, sid):
    """The captions YouTube's own player showed as the viewer moved the video here, whatever the Subtitle mode, and
    the mode's row says so."""
    window = youtube(tmp_path, monkeypatch)
    try:
        window.subtitle_mode = 'always'
        handed_over(window, shown)
        assert window.subtitles.currentData() == sid
        assert (('sid', sid) in window.sets) == (sid != 'no')
        assert window.subtitle_outcome == ('always', 'as on YouTube')
        assert menu_rows(window)['sub_mode']['value'] == 'Always · as on YouTube'
    finally:
        window.close()


def test_youtubes_captions_with_no_such_track_here_stay_off_and_say_why(tmp_path, monkeypatch):
    """A track YouTube showed that the video has not here (another code or kind), or a language it lacks: off, said
    on the OSD and on the mode's row; never another track in its place. With no subtitles at all: the mode's."""
    window = youtube(tmp_path, monkeypatch)
    try:
        for shown, name in ((('es', False), 'Spanish'), (('en-GB', False), 'English'), (('en', True), 'English')):
            window.shown.clear()
            handed_over(window, shown)
            assert window.subtitles.currentData() == 'no' and not any(k == 'sid' for k, _ in window.sets)
            assert window.shown == [f'{name} subtitles are not offered for this video here.']
            assert window.subtitle_outcome == ('auto', f'{name} not offered here')
        window.shown.clear()
        handed_over(window, ('es', False), [t for t in TRACKS if t['type'] != 'sub'])   # no subtitles at all
        assert window.shown == [] and window.subtitle_outcome == ('auto', 'no subtitles')
    finally:
        window.close()


def test_the_next_videos_keep_the_choice_until_a_mode_is_picked(tmp_path, monkeypatch):
    """The sequence's next videos (YouTube's next video, a page's entry) start with its choice: YouTube's reading,
    then every pick in the player, in its language and script, a video's own track first, said "kept your choice";
    a Subtitle mode picked then decides from the next video, for the account's language, then English."""
    window = youtube(tmp_path, monkeypatch)
    try:
        handed_over(window, ('en-US', True))                  # YouTube's automatic captions
        assert window.subtitles.currentData() == 2
        opens(window)                                         # a video that follows: its own English track
        assert window.subtitles.currentData() == 3 and window.subtitle_outcome == ('auto', 'kept your choice')
        window.select_subtitle(1, osd=False)                  # the viewer's pick: German
        assert window.subtitle_outcome == ('auto', 'your choice')
        opens(window)
        assert window.subtitles.currentData() == 1 and window.subtitle_outcome == ('auto', 'kept your choice')
        window.toggle_captions()                              # C: off
        opens(window)
        assert window.subtitles.currentData() == 'no' and window.subtitle_outcome == ('auto', 'kept your choice')
        window.set_subtitle_mode('always')
        assert window.shown[-1] == 'Subtitle mode: Always · from the next video'
        assert menu_rows(window)['sub_mode']['value'] == 'Always · next video'
        window.account_language = 'fr-FR'
        opens(window)
        assert window.subtitles.currentData() == 4 and window.subtitle_outcome == ('always', 4)
        assert menu_rows(window)['sub_mode']['value'] == 'Always · French'
        window.set_subtitle_mode('off')                       # Off also turns them off now
        assert window.subtitles.currentData() == 'no' and window.shown[-1] == 'Subtitles off'
        assert window.settings.value('subtitles/mode') == 'off'
    finally:
        window.close()


@pytest.mark.parametrize('pick', ['window menu', 'page', 'C'])
def test_every_pick_is_the_choice_even_where_it_shows_already(tmp_path, monkeypatch, pick):
    """German at the switch, then a video without German (off, said): Off picked there, in the window's Subtitles/CC,
    by the page's (its captions button too) or C, is the choice, so the next video with German starts off."""
    from luxacris.browser_bridge import BrowserBridge
    window = youtube(tmp_path, monkeypatch)
    bridge = BrowserBridge(window, name=f'luxacris-subs-pick-{os.getpid()}-{id(window)}')
    window.source = f'https://www.youtube.com/watch?v={VIDEO}'
    bridge.page_video = VIDEO
    try:
        handed_over(window, ('de', False))
        opens(window, [t for t in TRACKS if t.get('lang') != 'de'])
        assert window.subtitles.currentData() == 'no' and window.captions_chosen == ('de', False)
        if pick == 'window menu':
            window.settings_menu.open_page('subtitles')
            next(b for b in window.settings_menu.page_widgets() if b.property('title') == 'Off').click()
            window.settings_menu.hide()
        elif pick == 'page':
            assert bridge.handle({'action': 'subtitle', 'video': VIDEO, 'value': 'no'})['ok']
        else:
            window.select_subtitle(3, osd=False)
            window.toggle_captions()
        assert window.captions_chosen == 'off'
        opens(window)
        assert window.subtitles.currentData() == 'no' and window.subtitle_outcome == ('auto', 'kept your choice')
    finally:
        bridge.close()
        window.close()


def test_a_pick_before_the_tracks_are_read_is_kept(tmp_path, monkeypatch):
    """A video's start waits for its track list, and its row says so; a pick before it is kept ("kept your
    choice") and the start does not run; a track list read before the video is loaded starts nothing yet."""
    window = youtube(tmp_path, monkeypatch)
    try:
        window._new_video(None, ('de', False))
        window.loaded = True
        assert menu_rows(window)['sub_mode']['value'] == 'Auto · waiting for its tracks'
        window.select_subtitle('no', osd=False)
        assert window.subtitle_outcome == ('auto', 'kept your choice')
        window._tracks([dict(t) for t in TRACKS])
        assert window.subtitles.currentData() == 'no' and window.subtitle_outcome == ('auto', 'kept your choice')
        window.end_caption_sequence()
        window._new_video(None, ('de', False))
        window.loaded = False
        window.sets.clear()
        window._tracks([dict(t) for t in TRACKS])            # before file-loaded: nothing started
        assert window.subtitles.currentData() == 'no' and not any(k == 'sid' for k, _ in window.sets)
        window.loaded = True
        window._tracks([dict(t) for t in TRACKS])            # the list read again at file-loaded
        assert window.subtitles.currentData() == 1 and window.subtitle_outcome == ('auto', 'as on YouTube')
    finally:
        window.close()


def test_the_captions_chosen_end_with_their_playback(tmp_path, monkeypatch):
    """The choice lives with its hand-over's playback (its follows, its page's entries) and ends with it: at a new
    hand-over (with no reading: the mode), the window's own open, a release, a private hand-over's sign-in. No
    "as on YouTube" for a video YouTube did not show."""
    from test_youtube_parity import OPENED
    from luxacris.browser_bridge import BrowserBridge
    window = youtube(tmp_path, monkeypatch)
    bridge = BrowserBridge(window, name=f'luxacris-subs-end-{os.getpid()}-{id(window)}')
    def open_source(**kwargs):
        window.source = OPENED['url']
        window._new_video(None, kwargs.get('captions'))
    monkeypatch.setattr(window, 'open_source', open_source)
    german = {'captions': {'language': 'de', 'generated': False}}

    def hand_over(**given):
        bridge.handle({**OPENED, **given})
        bridge._ready()
        window.loaded = True
        window._tracks([dict(t) for t in TRACKS])
        return window.subtitles.currentData(), window.subtitle_outcome[1]
    try:
        assert hand_over(**german) == (1, 'as on YouTube')
        assert hand_over(follow=bridge.play_id) == (1, 'kept your choice')     # a video that follows
        assert hand_over() == ('no', 'off for this video')                     # a new hand-over, no reading
        for end in ('own open', 'release', 'private sign-in'):
            hand_over(**german)
            if end == 'own open':           # the window's own open (window_opens, also with no browser)
                SourceMixin.open_source(window, viewing=None)
            elif end == 'release':
                bridge.handle({'action': 'release', 'video': VIDEO})
            else:
                window.journal.private_video = True
                bridge._end_signin()
                window.journal.private_video = None
            assert window.captions_chosen is None, end
        # A private hand-over's sign-in ends before its video's tracks are read: the video (reloaded, the same one)
        # starts from the mode, not from that window's reading.
        bridge.handle({**OPENED, **german})
        bridge._ready()
        window.journal.private_video = True
        bridge._end_signin()
        window.journal.private_video = None
        window.loaded = True
        window._tracks([dict(t) for t in TRACKS])
        assert (window.subtitles.currentData(), window.subtitle_outcome[1]) == ('no', 'off for this video')
    finally:
        bridge.close()
        window.close()


def test_mode_off_says_what_started_the_video(tmp_path, monkeypatch):
    """The Mode row and page say what started the open video whatever the mode, but the Off mode's own off; the
    note says a switch always starts with YouTube's captions."""
    from luxacris.player_ui import subtitle_mode_rows
    window = youtube(tmp_path, monkeypatch)
    try:
        window.set_subtitle_mode('off')
        opens(window)
        assert menu_rows(window)['sub_mode']['value'] == 'Off'
        assert subtitle_mode_rows(window)[-1] == {'kind': 'choice', 'title': 'Off', 'value': '', 'checked': True,
                                                  'change': 'off', 'next': 'subtitles'}
        handed_over(window, ('en', False))
        assert window.subtitles.currentData() == 3 and menu_rows(window)['sub_mode']['value'] == 'Off · as on YouTube'
        assert subtitle_mode_rows(window)[-1]['value'] == 'as on YouTube'
        assert 'always starts with the captions YouTube showed for it, whatever the mode' in window.MODE_NOTE
    finally:
        window.close()


def test_c_turns_on_the_last_track_the_choice_or_the_first_offered(tmp_path, monkeypatch):
    """C on a video started without captions: its last shown track, else the sequence's choice (its language), else
    the first language the Subtitles/CC page offers; never mpv's first track (Afar, by its code)."""
    listed = [*TRACKS[:2], {'type': 'sub', 'id': 9, 'lang': 'aa', 'title': 'Afar'}, *TRACKS[2:]]
    window = youtube(tmp_path, monkeypatch)
    try:
        handed_over(window, 'off', listed)
        window.toggle_captions()
        assert window.subtitles.currentData() == 2 and window.shown[-1] == 'Subtitles: English · Original'
        window.toggle_captions()
        window.select_subtitle(4, osd=False)
        window.toggle_captions()
        window.toggle_captions()                              # off, then on again: its last track
        assert window.subtitles.currentData() == 4
        handed_over(window, ('en-GB', False), listed)         # not offered as YouTube showed it
        assert window.subtitles.currentData() == 'no'
        window.toggle_captions()                              # its choice's language: English
        assert window.subtitles.currentData() == 3
    finally:
        window.close()


def test_the_open_subtitles_pages_show_what_changed(tmp_path, monkeypatch):
    """The window's open Subtitles page and its Second subtitles, Text style and Subtitle mode pages follow a change
    made elsewhere (the page's menu, a key) and the brightness mpv reads back."""
    from luxacris.browser_bridge import BrowserBridge
    from test_youtube_parity import rendered_rows
    window = youtube(tmp_path, monkeypatch)
    bridge = BrowserBridge(window, name=f'luxacris-subs-open-{os.getpid()}-{id(window)}')
    window.source = f'https://www.youtube.com/watch?v={VIDEO}'
    bridge.page_video = VIDEO
    menu = window.settings_menu

    def shown(checked=False):
        for _ in range(3):
            QApplication.processEvents()
        return {row[0]: row[3 if checked else 1] for row in rendered_rows(menu)}
    try:
        opens(window)
        window.display.info = HDR_DESKTOP
        menu.open_page('subtitles')
        for action, value in (('secondSubtitles', 4), ('subtitleText', 'yellow'), ('subtitleMode', 'always'),
                              ('subtitle', 2)):
            assert bridge.handle({'action': action, 'video': VIDEO, 'value': value})['ok']
        rows = shown()
        assert (rows['Second subtitles'], rows['Text style'], rows['Subtitle mode']) == (
            'French', 'Yellow · outline', 'Always · your choice')
        checked = shown(checked=True)
        assert checked['English · Original'] and not checked['Off']
        window._event({'event': 'property-change', 'name': 'sub-hdr-peak', 'data': 250})
        shown()
        assert slider_names(menu) == ['Brightness in HDR 250 nits']
        window.toggle_captions()                                # C, alone: the open page checks Off
        assert shown(checked=True)['Off']
        for page, action, value, title in (('sub_second', 'secondSubtitles', 'no', 'Off'),
                                           (subtitle_text.PAGE, 'subtitleText', 'box', 'Box'),
                                           ('sub_mode', 'subtitleMode', 'forced', 'Forced only')):
            menu.open_page(page)
            assert not shown(checked=True)[title], page
            bridge.handle({'action': action, 'video': VIDEO, 'value': value})
            assert shown(checked=True)[title], page
    finally:
        menu.hide()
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
        handed_over(window, ('en', False))
        rows = menu_page(window, 'sub_mode')['rows']
        assert rows[0]['text'].startswith('Which subtitles start automatically.') and window.MODE_NOTE in rows[0]['text']
        assert [(r['title'], r.get('value', ''), r.get('checked', False)) for r in rows[1:]] == [
            ('Auto', 'as on YouTube', True), ('Always', '', False), ('Forced only', '', False), ('Off', '', False)]
        state = bridge.handle({'action': 'subtitleMode', 'video': VIDEO, 'value': 'forced', 'page': 'sub_mode'})
        assert window.subtitle_mode == 'forced' and window.captions_chosen is None
        assert state['menuRows']['sub_mode']['value'] == 'Forced only · next video'
    finally:
        if bridge is not None:
            bridge.close()
        window.close()
