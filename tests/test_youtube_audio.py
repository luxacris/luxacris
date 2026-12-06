# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The YouTube player's audio tracks (luxacris.youtube_audio): the tracks of two real yt-dlp listings
(tests/data/youtube_audio: the formats of public videos, signed out, trimmed to the fields the player reads),
the format yt-dlp is asked for, a pick and A in the window, and the Audio and Track pages in both menus."""
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QPushButton

from luxacris import youtube_audio
from isolation import require_isolated

DATA = Path(__file__).parent / 'data' / 'youtube_audio'
SEVERAL = json.loads((DATA / 'several_tracks.json').read_text(encoding='utf-8'))    # 24 languages
ONE = json.loads((DATA / 'one_track.json').read_text(encoding='utf-8'))             # one unnamed track
DESCRIBED = json.loads((DATA / 'descriptive_track.json').read_text(encoding='utf-8'))  # English and its described
ENGLISH = '251-23 - audio only (English (US) original (default), medium)'
GERMAN = '251-2 - audio only (German, medium)'


@pytest.fixture(scope='module', autouse=True)
def qt():
    return QApplication.instance() or QApplication([])


def mpv_tracks(info, audio):
    """mpv's track list for yt-dlp's answer `info` as its ytdl hook opens it (all_formats): each format a track
    of its own, the last listed first, titled with yt-dlp's `format`; a format with picture and sound gives two,
    ' muxed-N' after their title. The audio track titled `audio` is selected."""
    tracks, ids = [], {'video': 0, 'audio': 0}
    formats = info['formats']
    for index in range(len(formats), 0, -1):
        item = formats[index - 1]
        kinds = [kind for kind, codec in (('video', item.get('vcodec')), ('audio', item.get('acodec')))
                 if codec not in (None, 'none')]
        for kind in kinds:
            ids[kind] += 1
            title = (item.get('format') or '') + (f' muxed-{index}' if len(kinds) > 1 else '')
            codec = youtube_audio.CODECS.get(item[f'{kind[0]}codec'].split('.')[0], item[f'{kind[0]}codec'])
            tracks.append({'type': kind, 'id': ids[kind], 'title': title, 'codec': codec,
                           'selected': kind == 'audio' and title == audio,
                           **({'demux-samplerate': item['asr']} if kind == 'audio' else {})})
    return tracks


# ---------------------------------------------------------------- the tracks yt-dlp lists
def test_a_videos_tracks_are_youtubes_named_as_youtube_names_them():
    tracks = youtube_audio.tracks(SEVERAL)
    by_key = {t['key']: t for t in tracks}
    assert len(tracks) == 24
    names = [t['name'] for t in tracks]
    assert names == sorted(names, key=str.casefold) and names[:3] == ['Arabic', 'Bangla', 'Chinese (Simplified)']
    # YouTube's own names, without yt-dlp's '(default)'
    assert (by_key['en-US']['name'], by_key['de']['name'], by_key['zh-Hant']['name']) == (
        'English (US) original', 'German', 'Chinese (Traditional)')
    # The best format first: what yt-dlp 2026.11.23 picks on this listing for bestaudio[language=de] (251-2)
    # and for bestaudio (251-23); the track's other formats after it, as mpv lists them.
    assert by_key['de']['titles'] == [GERMAN, '140-5 - audio only (German, medium)',
                                      '250-1 - audio only (German, low)', '249-1 - audio only (German, low)',
                                      '139-4 - audio only (German, low)']
    assert by_key['en-US']['titles'][0] == ENGLISH and len(by_key['en-US']['titles']) == 9
    assert by_key['de']['stream'] + ' · ' + by_key['de']['rate'] == 'Opus 2.0 · 127 kb/s'  # audio of 251-2
    # format 18 has the picture with its sound (language 'en'): no track of its own
    assert 'en' not in by_key


def test_a_video_with_one_unnamed_track_has_that_track():
    [track] = youtube_audio.tracks(ONE)
    assert {k: v for k, v in track.items() if k != 'titles'} == {'key': '', 'name': '', 'stream': 'AAC 5.1',
                                                                  'rate': '388 kb/s'}
    assert track['titles'][0] == '258 - audio only (high)' and len(track['titles']) == 14


def test_a_descriptive_track_is_a_track_of_its_own():
    assert [(t['key'], t['name'], t['titles'][0]) for t in youtube_audio.tracks(DESCRIBED)] == [
        ('en-desc', 'English descriptive', '251-0 - audio only (English descriptive, medium)'),
        ('en', 'English original', '251-1 - audio only (English original (default), medium)')]


def test_youtubes_name_ends_at_its_first_comma_outside_brackets():
    note = 'Chinese (Traditional, Hong Kong) (default), medium, DRC'
    info = {'formats': [{'format': '251 - audio only', 'format_note': note, 'language': 'zh-HK', 'vcodec': 'none',
                         'acodec': 'opus', 'abr': 0}]}
    assert youtube_audio.tracks(info) == [{'key': 'zh-HK', 'name': 'Chinese (Traditional, Hong Kong)',
                                           'titles': ['251 - audio only'], 'stream': 'Opus', 'rate': ''}]


def test_a_format_mpv_cannot_title_or_yt_dlp_cannot_be_asked_for_is_no_track():
    base = {'format': '251 - audio only (German, medium)', 'format_note': 'German, medium', 'language': 'de',
            'vcodec': 'none', 'acodec': 'opus'}
    assert [t['key'] for t in youtube_audio.tracks({'formats': [base]})] == ['de']
    for bad in ({'format': '', 'format_note': ''}, {'language': 'de]'}, {'language': 7}):
        assert youtube_audio.tracks({'formats': [{**base, **bad}]}) == []


def test_yt_dlp_is_asked_for_the_track_then_youtubes_default_then_its_best():
    assert youtube_audio.selector() == '(bestaudio[language_preference=5]/bestaudio)'
    assert youtube_audio.selector('es-419') == ('(bestaudio[language=es-419]/bestaudio[language_preference=5]'
                                                '/bestaudio)')
    for bad in ('de]', 'd', 'de US', 'de/x'):
        with pytest.raises(ValueError):
            youtube_audio.selector(bad)


def test_the_yt_dlp_preview_carries_the_tracks():
    from luxacris.backend import MpvBackend
    backend = MpvBackend()
    events = []
    backend.event.connect(events.append)
    backend.pending[1] = ('get_property', 'user-data/mpv/ytdl/json-subprocess-result')
    backend.lines.append(json.dumps({'request_id': 1, 'data': {'stdout': json.dumps({'id': 'x', **SEVERAL})}}).encode())
    backend._dispatch()
    [preview] = [event['data'] for event in events if event.get('name') == 'storyboard']
    assert preview['audio'] == youtube_audio.tracks(SEVERAL)


# ---------------------------------------------------------------- the window
@pytest.fixture
def window(tmp_path, monkeypatch):
    require_isolated('test_youtube_audio.window')
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    w = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    w.calls, w.shown = [], []
    monkeypatch.setattr(w.backend, 'set', lambda key, value: w.calls.append(('set', key, value)))
    monkeypatch.setattr(w.backend, 'command', lambda *args: w.calls.append(args))
    monkeypatch.setattr(w, 'show_text', lambda text, *_: w.shown.append(text))
    yield w
    w.settings_menu.hide()
    w.close()


def playing(w, info=SEVERAL, audio=ENGLISH):
    w.source = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
    w.loaded = True
    w.media_tracks = mpv_tracks(info, audio)
    w.set_audio_tracks(youtube_audio.tracks(info))


def aid(w, title):
    return next(t['id'] for t in w.media_tracks if t['type'] == 'audio' and t['title'] == title)


def loaded_format(w):
    """The ytdl-format of the window's last loadfile."""
    return next(call for call in reversed(w.calls) if call[0] == 'loadfile')[4]['ytdl-format']


def test_a_pick_switches_mpvs_audio_track_with_no_reload(window):
    w = window
    playing(w)
    assert youtube_audio.playing(w)['key'] == 'en-US'
    run = w._drops_run
    assert w.select_audio_track('de') is True
    assert w._drops_run == run + 1      # mpv resyncs the sound: the frames it drops meanwhile are no stutter
    assert w.calls == [('set', 'aid', aid(w, GERMAN)), ('get_property', 'track-list')]
    assert w.shown == ['Audio: German'] and w.audio_language == 'de'
    # a track the video does not have, or whose formats mpv does not list: nothing changes
    w.set_audio_tracks([*w.audio_tracks, {'key': 'xx', 'name': 'Other', 'stream': '', 'rate': '', 'titles': ['gone']}])
    assert w.select_audio_track('xx') is False and w.select_audio_track('yy') is False
    assert len(w.calls) == 2 and w.audio_language == 'de'


def test_a_reload_asks_yt_dlp_for_the_track_picked_and_a_new_video_for_the_one_asked(window, monkeypatch):
    w = window
    playing(w)
    options = w.load_options(0, False)
    assert options['ytdl-format'] == 'bestvideo+(bestaudio[language_preference=5]/bestaudio)/best'
    assert options['aid'] == 'auto', 'each file starts on the track its format choice marks, not a number left'
    w.select_audio_track('de')
    assert w.load_options(0, False)['ytdl-format'].startswith(
        'bestvideo+(bestaudio[language=de]/bestaudio[language_preference=5]/bestaudio)/')
    monkeypatch.setattr(type(w.backend), 'connected', property(lambda _: True))
    w.url.setText(w.source)
    w.open_source(resume=True)          # another quality, the sign-in: the same video
    assert w.audio_language == 'de' and 'bestaudio[language=de]' in loaded_format(w)
    w.open_source(audio='fr')           # a handoff: the page's track
    assert w.audio_language == 'fr' and w.audio_tracks is None and 'bestaudio[language=fr]' in loaded_format(w)
    w.open_source()                     # a video of its own: YouTube's default
    assert w.audio_language is None and 'bestaudio[language=' not in loaded_format(w)


def test_a_steps_through_the_tracks_and_without_any_says_what_plays(window):
    w = window
    playing(w)
    w.cycle_audio_tracks()          # by name: English (US) original, then French
    assert w.calls[0] == ('set', 'aid', aid(w, '251-4 - audio only (French, medium)'))
    assert w.shown == ['Audio: French']
    w.media_tracks = mpv_tracks(SEVERAL, '251-3 - audio only (Vietnamese, medium)')
    w.cycle_audio_tracks()          # the last one goes round to the first
    assert w.shown[-1] == 'Audio: Arabic'
    muxed = next(t['title'] for t in mpv_tracks(SEVERAL, '') if t['type'] == 'audio' and 'muxed' in t['title'])
    w.media_tracks = mpv_tracks(SEVERAL, muxed)
    w.cycle_audio_tracks()          # from a track outside YouTube's list (a picture's own sound): the first
    assert w.shown[-1] == 'Audio: Arabic'
    w.set_audio_tracks([])          # a live video: its sound comes with the picture
    w.media_tracks = [{'type': 'audio', 'id': 1, 'selected': True, 'codec': 'aac', 'demux-channel-count': 2}]
    w.cycle_audio_tracks()
    w.media_tracks = []
    w.cycle_audio_tracks()
    assert w.shown[-2:] == ['Audio: AAC 2.0', 'No audio tracks'] and len(w.calls) == 6


def test_a_runs_the_track_step_in_the_window_and_from_the_page(window):
    from PySide6.QtCore import Qt
    from luxacris.browser_protocol import PAGE_KEY_ACTIONS
    w = window
    playing(w)
    w.key_action(Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier)()
    assert w.shown == ['Audio: French'] and 'next_audio' in PAGE_KEY_ACTIONS


def test_the_audio_page_says_what_plays_and_when_the_track_asked_for_is_not_offered(window):
    w = window
    assert youtube_audio.rows(w, 'audio') == [
        {'kind': 'status', 'text': 'Now: No audio track'},
        {'kind': 'link', 'title': 'Track', 'value': 'None', 'page': 'audio_track', 'glyph': 'music-note-outline'}]
    playing(w)
    status, track = youtube_audio.rows(w, 'audio')
    assert status['text'] == 'Now: English (US) original · Opus · 48 kHz' and track['value'] == 'English (US) original'
    w.audio_language = 'pt-BR'      # asked (the page's, or a pick before a reload), which yt-dlp does not list
    assert youtube_audio.rows(w, 'audio')[2:] == [
        {'kind': 'note', 'tone': 'info',
         'text': 'Portuguese is not offered for this video here: English (US) original plays.'}]
    w.audio_language = 'en-desc'
    assert youtube_audio.rows(w, 'audio')[2]['text'] == ('English descriptive is not offered for this video here: '
                                                          'English (US) original plays.')
    w.audio_tracks = None           # yt-dlp's answer not read yet
    assert len(youtube_audio.rows(w, 'audio')) == 2
    w.set_audio_tracks(youtube_audio.tracks(SEVERAL))
    w.audio_language = 'de'         # one it lists
    assert len(youtube_audio.rows(w, 'audio')) == 2


def test_the_track_page_lists_the_tracks_or_what_plays(window):
    w = window
    playing(w)
    rows = youtube_audio.rows(w, 'audio_track')
    assert len(rows) == 24 and [r['title'] for r in rows if r['checked']] == ['English (US) original']
    w.media_tracks = mpv_tracks(SEVERAL, '140-5 - audio only (German, medium)')     # not its best format
    assert [r['title'] for r in youtube_audio.rows(w, 'audio_track') if r['checked']] == ['German']
    german = next(r for r in rows if r['title'] == 'German')
    assert german == {'kind': 'choice', 'title': 'German', 'checked': False, 'change': 'de', 'next': 'audio',
                      'enabled': True, 'value': 'Opus 2.0 · 127 kb/s'}  # audio of 251-2
    playing(w, ONE, '258 - audio only (high)')
    assert youtube_audio.rows(w, 'audio_track') == [
        {'kind': 'choice', 'title': 'AAC 5.1', 'checked': True, 'change': '', 'next': 'audio', 'enabled': True,
         'value': '388 kb/s'}]
    w.set_audio_tracks([])
    w.media_tracks = [{'type': 'audio', 'id': 1, 'selected': True, 'codec': 'aac'}]
    assert youtube_audio.rows(w, 'audio_track') == [
        {'kind': 'choice', 'title': 'AAC', 'value': '', 'checked': True, 'change': None, 'next': 'audio',
         'enabled': True}]
    w.media_tracks = []
    assert youtube_audio.rows(w, 'audio_track') == [
        {'kind': 'choice', 'title': 'No audio tracks', 'value': '', 'checked': False, 'change': None,
         'next': 'audio', 'enabled': False}]
    w.settings_menu.options('audio_track')      # the window's menu: a line that cannot be picked
    [row] = [b for b in w.settings_menu.body.findChildren(QPushButton) if b.property('title') == 'No audio tracks']
    assert not row.isEnabled()


def test_both_menus_have_the_audio_pages_from_one_definition(window):
    from luxacris.player_ui import compact_page, menu_page, menu_rows
    w = window
    playing(w)
    menu = w.settings_menu
    menu.main()
    first = next(b for b in menu.body.findChildren(QPushButton) if b.property('title'))
    assert (first.property('title'), first.accessibleName()) == ('Audio', 'Audio English (US) original')
    menu.options('audio_track')
    rows = {b.property('title'): b for b in menu.body.findChildren(QPushButton) if b.property('title')}
    assert [t for t in rows if t != 'Track'][:3] == ['Arabic', 'Bangla', 'Chinese (Simplified)']
    rows['German'].click()
    assert w.calls[0] == ('set', 'aid', aid(w, GERMAN)) and menu.page == 'audio'
    # the browser's in-page menu: the same pages, and the main page's row
    for page in youtube_audio.PAGES:
        assert menu_page(w, page) == compact_page(youtube_audio.page(w, page))
    assert menu_page(w, 'audio_track')['parent'] == 'audio' and menu_page(w, 'audio')['action'] == 'audio'
    assert menu_rows(w)['audio'] == {'title': 'Audio', 'value': 'English (US) original'}


def test_an_open_track_page_follows_yt_dlps_answer_and_the_track_playing(window, monkeypatch):
    w = window
    w.source, w.loaded = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ', True
    w.media_tracks = mpv_tracks(SEVERAL, ENGLISH)
    menu = w.settings_menu
    monkeypatch.setattr(menu, 'isVisible', lambda: True)
    menu.options('audio_track')         # before yt-dlp's answer is read: the stream playing alone
    shown = []
    render = menu.options
    monkeypatch.setattr(menu, 'options', lambda page, *a: (shown.append(page), render(page, *a)))
    tracks = youtube_audio.tracks(SEVERAL)
    w._event({'event': 'property-change', 'name': 'storyboard', 'data': {'video': 'aqz-KE-bpKQ', 'audio': tracks}})
    QApplication.processEvents()
    assert w.audio_tracks == tracks and shown == ['audio_track']
    w._event({'event': 'property-change', 'name': 'track-list', 'data': mpv_tracks(SEVERAL, ENGLISH)})
    QApplication.processEvents()
    assert shown == ['audio_track'], 'the same track list: the page is left as it is'
    w._event({'event': 'property-change', 'name': 'track-list', 'data': mpv_tracks(SEVERAL, GERMAN)})
    QApplication.processEvents()
    assert shown == ['audio_track'] * 2
    assert youtube_audio.playing(w)['key'] == 'de'


def test_playback_info_names_the_youtube_track(window):
    w = window
    playing(w, audio=GERMAN)
    assert w.audio_line() == 'German · Opus · 48 kHz'
