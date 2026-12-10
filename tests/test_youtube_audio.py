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
    assert youtube_audio.rows(w, 'audio')[:2] == [
        {'kind': 'status', 'text': 'Now: No audio track'},
        {'kind': 'link', 'title': 'Track', 'value': 'None', 'page': 'audio_track', 'glyph': 'music-note-outline'}]
    playing(w)
    status, track = youtube_audio.rows(w, 'audio')[:2]
    assert status['text'] == 'Now: English (US) original · Opus · 48 kHz' and track['value'] == 'English (US) original'
    w.audio_language = 'pt-BR'      # asked (the page's, or a pick before a reload), which yt-dlp does not list
    assert youtube_audio.rows(w, 'audio')[2:3] == [
        {'kind': 'note', 'tone': 'info',
         'text': 'Portuguese is not offered for this video here: English (US) original plays.'}]
    w.audio_language = 'en-desc'
    assert youtube_audio.rows(w, 'audio')[2]['text'] == ('English descriptive is not offered for this video here: '
                                                          'English (US) original plays.')
    w.audio_tracks = None           # yt-dlp's answer not read yet
    assert not any(row['kind'] == 'note' for row in youtube_audio.rows(w, 'audio'))
    w.set_audio_tracks(youtube_audio.tracks(SEVERAL))
    w.audio_language = 'de'         # one it lists
    assert not any(row['kind'] == 'note' for row in youtube_audio.rows(w, 'audio'))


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


# ---------------------------------------------------------------- the sound choices the Local Player shares
DEVICES = [{'name': 'auto', 'description': 'Autoselect device'},
           {'name': 'wasapi/{tv}', 'description': 'HDMI TV (HDMI Audio)'},
           {'name': 'wasapi/{phones}', 'description': 'Headphones (USB Audio)'},
           {'name': 'openal/x', 'description': 'OpenAL'}]
NIGHT_FILTER = '@luxacris-night:lavfi=[acompressor=threshold=-24dB:ratio=3:attack=10:release=250:makeup=6dB]'


@pytest.fixture
def sound(window, monkeypatch):
    """The YouTube window with mpv started and its devices reported, Windows' default the TV."""
    from luxacris import local_audio_extras
    monkeypatch.setattr(local_audio_extras, 'default_output_device', lambda: 'wasapi/{tv}')
    window.sound.arguments()
    window._event({'event': 'property-change', 'name': 'audio-device-list', 'data': DEVICES})
    window.calls.clear()
    return window


def rows_of(w, page, browser=False):
    return {row.get('title') or row['text']: row for row in youtube_audio.rows(w, page, browser)}


def click(menu, title):
    next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == title).click()


def test_the_audio_page_has_the_local_players_sound_rows_in_both_menus(sound):
    from step_sliders import slider_names
    w = sound
    rows = youtube_audio.rows(w, 'audio')[2:]
    assert [(r['kind'], r['title'], r['value'], r['glyph'], r.get('page')) for r in rows] == [
        ('link', 'Night mode', 'Off', 'weather-night', 'night'),
        ('slider', 'Maximum volume', '100 %', 'volume-high', None),
        ('link', 'Output device', 'Default · HDMI TV', 'speaker', 'device'),
        ('link', 'Audio delay', '0 ms', 'timer-outline', 'delay')]
    assert [(s['title'], s['tip'], s['change']) for s in rows[1]['steps']] == [
        ('100 %', 'Default', {'volumeMax': 100}), ('130 %', '', {'volumeMax': 130}),
        ('150 %', '', {'volumeMax': 150}), ('200 %', '', {'volumeMax': 200})]
    assert rows[2]['tip'] == 'System default · HDMI TV (HDMI Audio)'
    menu = w.settings_menu
    menu.options('audio')
    buttons = [b for b in menu.body.findChildren(QPushButton) if b.property('title')]
    assert [b.accessibleName() for b in buttons][-3:] == ['Night mode Off', 'Output device Default · HDMI TV',
                                                          'Audio delay 0 ms']
    assert slider_names(menu) == ['Maximum volume 100 %']


def test_night_mode_filters_the_sound_from_the_start_and_when_picked(sound):
    w = sound
    night = w.sound
    assert night.arguments() == ['--audio-device=auto']
    menu = w.settings_menu
    menu.options('night')
    assert [b.property('title') for b in menu.body.findChildren(QPushButton)][1:] == ['Off', 'Light', 'Strong']
    click(menu, 'Light')
    assert w.calls == [('set', 'ad-lavc-ac3drc', 1.0), ('set', 'audio-normalize-downmix', True),
                       ('af', 'pre', NIGHT_FILTER)]
    assert w.shown == ['Night mode: Light'] and w.settings.value('audio/night') == 'light' and menu.page == 'night'
    assert night.arguments() == ['--audio-device=auto', '--ad-lavc-ac3drc=1', '--audio-normalize-downmix=yes',
                                 f'--af-pre={NIGHT_FILTER}'], 'a new mpv starts with it'
    w.calls.clear()
    assert youtube_audio.change(w, {'night': 'off'})
    assert w.calls == [('set', 'ad-lavc-ac3drc', 0.0), ('set', 'audio-normalize-downmix', False),
                       ('af', 'remove', '@luxacris-night')]
    assert w.shown == ['Night mode: Light', 'Night mode: Off'] and w.settings.value('audio/night') == 'off'


def test_night_mode_removes_only_a_filter_mpv_was_given(sound):
    w = sound
    w.sound.arguments()                     # a new mpv, started with Night mode off
    youtube_audio.change(w, {'night': 'off'})
    assert w.calls == [] and w.shown == ['Night mode: Off']
    w.settings.setValue('audio/night', 'light')     # the Local Player's pick
    assert w.sound.arguments()[1:] == ['--ad-lavc-ac3drc=1', '--audio-normalize-downmix=yes',
                                       f'--af-pre={NIGHT_FILTER}'], 'a new mpv started with it'
    youtube_audio.change(w, {'night': 'off'})
    assert w.calls == [('set', 'ad-lavc-ac3drc', 0.0), ('set', 'audio-normalize-downmix', False),
                       ('af', 'remove', '@luxacris-night')]


@pytest.mark.parametrize('key, value, other, stored, sent', [
    ('night', 'light', 'strong', 'audio/night', ('af', 'pre', NIGHT_FILTER)),
    ('device', 'wasapi/{phones}', 'wasapi/{tv}', 'audio/device', ('set', 'audio-device', 'wasapi/{phones}')),
    ('volumeMax', 150, 200, 'audio/volume_max', ('set', 'volume-max', 150))], ids=['night', 'device', 'volume'])
def test_a_pick_is_stored_and_played_whatever_the_other_player_stored_meanwhile(sound, monkeypatch, key, value,
                                                                                  other, stored, sent):
    """The store is the one owner of each choice: a pick always writes it, and mpv is told what it is to play, also
    where the Local Player's pick since is not played here yet, both ways."""
    from luxacris import local_volume
    w = sound
    monkeypatch.setattr(type(w.backend), 'connected', property(lambda _: True))
    w.sound.arguments()
    local_volume.feature_of(w).arguments()             # a started mpv
    youtube_audio.change(w, {key: value})               # played here
    w.settings.setValue(stored, other)                  # the Local Player's pick since
    w.calls.clear()
    youtube_audio.change(w, {key: value})               # picked again here: stored again, mpv has it
    assert str(w.settings.value(stored)) == str(value) and sent not in w.calls
    youtube_audio.change(w, {key: other})               # played here
    w.settings.setValue(stored, value)                  # the Local Player's pick since
    w.calls.clear()
    youtube_audio.change(w, {key: value})               # mpv was not told it: it is
    assert sent in w.calls and str(w.settings.value(stored)) == str(value)


REFUSED = "mpv: error running command (('af', 'pre', '@luxacris-night'))"
NOT_TAKEN = 'The video renderer did not take the night filter, so the sound plays as it is.'


def test_night_mode_says_why_where_mpv_refuses_its_filter_and_changes_nothing_else(sound, monkeypatch):
    """A filter mpv refuses: its row and the picture say why in the player's words, mpv's own go to the Playback log
    alone; it is not asked for again, at the next video or a new mpv, until a pick. An error that is no filter of
    this player's shows as before."""
    w = sound
    logged = []
    monkeypatch.setattr(w, '_diagnostic', logged.append)
    redraws = []
    monkeypatch.setattr(w.settings_menu, 'refresh_status', lambda: redraws.append(1))
    youtube_audio.change(w, {'night': 'strong'})
    w.calls.clear()
    w._error(REFUSED)
    row = rows_of(w, 'audio')['Night mode']
    assert (row['value'], row['tip']) == ('Not used · not taken', NOT_TAKEN + ' The Playback log says why.')
    assert w.shown[-1] == NOT_TAKEN and w.error_banner.isHidden() and logged == [REFUSED] and redraws
    assert w.calls == [('af', 'remove', '@luxacris-night'), ('set', 'ad-lavc-ac3drc', 0.0),
                       ('set', 'audio-normalize-downmix', False)], 'the sound plays as it is'
    w._event({'event': 'start-file'})
    assert w.sound.night.value() == 'Not used · not taken'
    w.calls.clear()
    youtube_audio.change(w, {'night': 'off'})          # nothing of it in mpv's chain: nothing to take out
    assert [c for c in w.calls if c[0] == 'af'] == [] and w.sound.night.value() == 'Off'
    youtube_audio.change(w, {'night': 'light'})        # a pick asks again
    assert w.calls[-1] == ('af', 'pre', NIGHT_FILTER) and w.sound.night.value() == 'Light'
    w._error(REFUSED)                                   # refused again: a new mpv starts without it
    assert w.sound.arguments() == ['--audio-device=auto']
    assert w.sound.night.value() == 'Not used · not taken'
    youtube_audio.change(w, {'night': 'light'})        # the same mode picked again asks again
    assert w.calls[-1] == ('af', 'pre', NIGHT_FILTER) and w.sound.night.value() == 'Light'
    w._error("mpv: error running command (('af', 'add', '@luxacris-ac3'))")    # no feature's here: as before
    assert not w.error_banner.isHidden() and w.sound.night.value() == 'Light'


def test_night_mode_refused_in_place_of_another_mode_leaves_no_filter(sound):
    """mpv keeps the chain it had where it refuses a new entry: the mode it held before is taken out too, so the
    sound plays as it is, as the row says."""
    w = sound
    youtube_audio.change(w, {'night': 'strong'})       # taken
    youtube_audio.change(w, {'night': 'light'})
    w.calls.clear()
    w._error(REFUSED)                                   # Light refused: mpv still holds Strong
    assert ('af', 'remove', '@luxacris-night') in w.calls and w.sound.night.given == ''
    assert w.sound.night.value() == 'Not used · not taken'


def test_night_mode_says_why_where_mpv_disables_its_filter_on_the_sound(sound, monkeypatch):
    w = sound
    redraws = []
    monkeypatch.setattr(w.settings_menu, 'refresh_status', lambda: redraws.append(1))
    youtube_audio.change(w, {'night': 'light'})
    failed = {'event': 'log-message', 'prefix': 'af', 'level': 'error',
              'text': 'Disabling filter luxacris-night because it has failed.\n'}
    w._event(failed)                           # failed on the sound: mpv passes it through
    assert w.sound.night.value() == 'Not used · not taken' and redraws == [1]
    w._event({'event': 'start-file'})          # the next file's chain: mpv's word is to come
    assert w.sound.night.value() == 'Light'
    w._event(failed)
    youtube_audio.change(w, {'night': 'strong'})
    assert w.sound.night.value() == 'Strong', 'a new filter'
    w._event(failed)
    w.calls.clear()
    youtube_audio.change(w, {'night': 'strong'})       # the same mode picked again: mpv's chain gets it anew
    assert w.calls == [('af', 'pre', w.sound.night.given)] and w.sound.night.value() == 'Strong'


@pytest.mark.parametrize('private', [False, True], ids=['ordinary', 'private video'])
def test_the_renderer_names_a_refused_filter_of_ours_by_its_label(private):
    """mpv's refusal names the filter by its label, which holds no address (a private video's requests name only
    their command)."""
    from luxacris.backend import MpvBackend
    backend = MpvBackend()
    errors = []
    backend.command_error.connect(errors.append)
    sent = {1: ('af', 'pre', '@luxacris-night:lavfi=[x]'), 2: ('af', 'pre', 'lavfi=[x]'),
            3: ('loadfile', 'https://example.com/v', 'replace')}
    for request, args in sent.items():
        backend.pending[request] = args
        if private:
            backend.private_requests.add(request)
        backend.lines.append(json.dumps({'request_id': request, 'error': 'error running command'}).encode())
    backend._dispatch()
    named = [('af',), ('loadfile',)] if private else [('af', 'pre'), ('loadfile', 'https://example.com/v')]
    assert errors == ["mpv: error running command (('af', 'pre', '@luxacris-night'))",
                      *(f'mpv: error running command ({command})' for command in named)]


def test_maximum_volume_is_the_top_of_the_windows_slider_and_says_why_not_in_the_page(sound, monkeypatch):
    from types import SimpleNamespace
    from luxacris import local_volume
    w = sound
    volume = local_volume.feature_of(w)
    assert volume.arguments() == ['--volume-max=100'] and w.volume.maximum() == 100
    monkeypatch.setattr(type(w.backend), 'connected', property(lambda _: True))
    assert youtube_audio.change(w, {'volumeMax': 150})
    assert w.calls == [('set', 'volume-max', 150)] and w.volume.maximum() == 150
    assert w.settings.value('audio/volume_max') in (150, '150')
    w.attached_overlay = SimpleNamespace(mode='attached', close=lambda: None)
    slider = rows_of(w, 'audio', browser=True)['Maximum volume']
    assert slider['value'] == 'Not used · in the page' and slider['tip'].startswith(
        "In the page YouTube's volume slider sets the volume, up to 100 %.")
    w.attached_overlay.mode = 'detached'
    assert rows_of(w, 'audio', browser=True)['Maximum volume']['value'] == '150 %'


def test_the_output_device_is_chosen_among_mpvs_and_reopens_the_sound_there(sound):
    w = sound
    device = w.sound
    assert [(r['title'], r['value'], r['checked']) for r in youtube_audio.rows(w, 'device')] == [
        ('System default', 'HDMI TV', True), ('HDMI TV (HDMI Audio)', '', False),
        ('Headphones (USB Audio)', '', False)]
    w.settings.setValue('audio/delays', json.dumps({'wasapi/{phones}|pcm': 0.04}))
    w.loaded = True
    w._event({'event': 'property-change', 'name': 'aid', 'data': 1})
    menu = w.settings_menu
    menu.options('device')
    click(menu, 'Headphones (USB Audio)')
    assert w.calls == [('set', 'audio-device', 'wasapi/{phones}'), ('ao-reload',), ('get_property', 'track-list'),
                       ('set', 'audio-delay', 0.04)]
    assert menu.page == 'audio' and w.settings.value('audio/device') == 'wasapi/{phones}'
    assert device.arguments() == ['--audio-device=wasapi/{phones}']
    assert rows_of(w, 'audio')['Output device']['value'] == 'Headphones'
    w.calls.clear()
    w.loaded = False
    assert youtube_audio.change(w, {'device': 'auto'})
    assert w.calls == [('set', 'audio-device', 'auto'), ('set', 'audio-delay', 0.0)], 'nothing plays: no reload'
    w.calls.clear()
    assert youtube_audio.change(w, {'device': 'wasapi/{gone}'}) is False and w.calls == [], 'one not offered'


def test_a_device_pick_reopens_the_track_wherever_its_output_did_not_open(sound):
    """mpv drops the audio track where the output it was told cannot open, and a reload of no output does nothing: a
    device pick, of the same device again too, selects the viewer's track again (local_audio.reopen): the one picked or
    played, else mpv's own choice. A device that plays is not reopened by a pick of it."""
    w = sound
    playing(w)                                          # English plays
    english, german = aid(w, ENGLISH), aid(w, GERMAN)
    w._event({'event': 'property-change', 'name': 'aid', 'data': english})
    dropped = {'event': 'property-change', 'name': 'aid', 'data': False}
    youtube_audio.change(w, {'device': 'wasapi/{phones}'})
    w.media_tracks = mpv_tracks(SEVERAL, None)          # it could not open: mpv dropped the track
    w._event(dropped)
    assert rows_of(w, 'audio')['Now: No audio output (see the Playback log)']['kind'] == 'status'
    assert youtube_audio.main_row(w)[1] == 'No output'
    w.calls.clear()
    youtube_audio.change(w, {'device': 'wasapi/{phones}'})      # the same device again (switched on meanwhile)
    assert w.calls == [('set_property', 'aid', english), ('get_property', 'track-list'), ('set', 'audio-delay', 0.0)]
    w.media_tracks = mpv_tracks(SEVERAL, ENGLISH)
    w._event({'event': 'property-change', 'name': 'aid', 'data': english})        # it plays there
    w.calls.clear()
    youtube_audio.change(w, {'device': 'wasapi/{phones}'})
    assert w.calls == [('set', 'audio-delay', 0.0)], 'a device that plays is not reopened'
    w.select_audio_track('de')                          # picked; mpv's report of it lost with the drop
    w.media_tracks = mpv_tracks(SEVERAL, None)
    w._event(dropped)
    w.calls.clear()
    youtube_audio.change(w, {'device': 'wasapi/{tv}'})
    assert w.calls == [('set', 'audio-device', 'wasapi/{tv}'), ('set_property', 'aid', german),
                       ('get_property', 'track-list'), ('set', 'audio-delay', 0.0)]
    w._event({'event': 'start-file'})                   # another video, its first report already no track
    w.loaded = True
    w._event(dropped)
    w.calls.clear()
    youtube_audio.change(w, {'device': 'auto'})
    assert w.calls == [('set', 'audio-device', 'auto'), ('set_property', 'aid', 'auto'),
                       ('get_property', 'track-list'), ('set', 'audio-delay', 0.0)]
    w.media_tracks = [t for t in w.media_tracks if t['type'] != 'audio']     # a video with no sound
    assert youtube_audio.main_row(w)[1] == 'None' and 'Now: No audio track' in rows_of(w, 'audio')


def test_a_delay_change_belongs_to_the_output_it_adjusts(sound, monkeypatch):
    """The rule of both players: while a video plays the delay is that of the device mpv plays on, one the Local Player
    chose meanwhile waiting for a device pick here or the next video; a delay key or step stores and sends that delay
    and applies nothing else, and the delay page reads that device, its section and its total. With nothing playing
    the delay is that of the device the next video opens on. The Output device rows read the device chosen."""
    from PySide6.QtCore import Qt
    w = sound
    youtube_audio.change(w, {'device': 'wasapi/{tv}'})
    w.loaded = True
    w.settings.setValue('audio/device', 'wasapi/{phones}')              # the Local Player's pick
    w.settings.setValue('audio/delays', json.dumps({'wasapi/{tv}|pcm': 0.1, 'wasapi/{phones}|pcm': 0.04}))
    w.calls.clear()
    w.key_action(Qt.Key.Key_Equal, Qt.KeyboardModifier.ControlModifier)()
    assert w.calls == [('set', 'audio-delay', 0.11)] and w.sound.device == 'wasapi/{tv}'
    assert json.loads(w.settings.value('audio/delays')) == {'wasapi/{tv}|pcm': 0.11, 'wasapi/{phones}|pcm': 0.04}
    delay = youtube_audio.rows(w, 'delay')
    assert [r['text'] for r in delay if r['kind'] == 'section'][0] == 'HDMI TV · PCM · +110 ms · Ctrl+− / Ctrl+='
    assert rows_of(w, 'audio')['Audio delay']['value'] == '+110 ms'
    assert rows_of(w, 'audio')['Output device']['value'] == 'Headphones'
    assert [r['title'] for r in youtube_audio.rows(w, 'device') if r['checked']] == ['Headphones (USB Audio)']
    page = [r['text'] for r in youtube_audio.rows(w, 'delay', browser=True) if r['kind'] == 'section']
    assert page[0] == 'Chosen device · PCM · +110 ms', 'in the page too, the device that plays'
    w.settings.setValue('audio/device', 'auto')         # the Local Player's System default, pending
    assert [r['text'] for r in youtube_audio.rows(w, 'delay', browser=True) if r['kind'] == 'section'][0] == \
        'Chosen device · PCM · +110 ms'
    w.settings.setValue('audio/device', 'wasapi/{phones}')
    w.loaded = False                                    # nothing plays: the next video's device
    w.calls.clear()
    youtube_audio.change(w, {'delay': 10})
    assert w.calls == [('set', 'audio-delay', 0.05)]
    assert json.loads(w.settings.value('audio/delays')) == {'wasapi/{tv}|pcm': 0.11, 'wasapi/{phones}|pcm': 0.05}


def test_a_device_pick_applies_the_device_alone_and_no_report_is_no_drop(sound):
    """A device pick applies the device and its delay; Night mode the Local Player chose meanwhile waits for its own
    pick or the next video. Before mpv's first report of the video's track, nothing reads as dropped."""
    w = sound
    youtube_audio.change(w, {'night': 'light'})
    w.loaded = True
    w.settings.setValue('audio/night', 'strong')        # the Local Player's, while this video plays
    w.calls.clear()
    youtube_audio.change(w, {'device': 'wasapi/{tv}'})
    assert [c for c in w.calls if c[0] == 'af' or c[1] in ('ad-lavc-ac3drc', 'audio-normalize-downmix')] == []
    w._event({'event': 'start-file'})                   # the next video: Night mode as stored
    assert ('af', 'pre', w.sound.night.given) in w.calls and 'Strong' == w.sound.night.value()
    playing(w)                                          # its tracks listed, mpv's word on the one it plays to come
    assert youtube_audio.main_row(w)[1] != 'No output' and not w.sound.output_failed()


def test_a_device_the_local_player_chose_unplugged_is_offered_as_saved(sound):
    w = sound
    youtube_audio.change(w, {'device': 'wasapi/{tv}'})
    w.loaded = True
    w.settings.setValue('audio/device', 'wasapi/{gone}')                # the Local Player's, not connected here
    rows = youtube_audio.rows(w, 'device')
    assert [(r['title'], r['checked']) for r in rows][-1] == ('Saved device (unavailable)', True)
    assert youtube_audio.change(w, {'device': 'wasapi/{gone}'}), 'picked again here'


def test_a_saved_night_mode_this_player_cannot_read_plays_as_off_and_stays(sound):
    w = sound
    w.settings.setValue('audio/night', ['light', 'strong'])
    assert w.sound.night.chosen() == 'off' and w.settings.value('audio/night') == ['light', 'strong']


def test_a_chosen_device_unplugged_stays_chosen_and_says_so(sound):
    w = sound
    youtube_audio.change(w, {'device': 'wasapi/{phones}'})
    w.calls.clear()
    w._event({'event': 'property-change', 'name': 'audio-device-list', 'data': DEVICES[:2]})
    assert rows_of(w, 'audio')['Output device']['value'] == 'Saved device (unavailable)'
    assert rows_of(w, 'audio', browser=True)['Output device']['value'] == 'Saved device (unavailable)'
    assert w.calls == [] and w.sound.arguments() == ['--audio-device=wasapi/{phones}'], 'no other device instead'


def test_the_audio_delay_is_the_output_devices_pcm_delay_with_its_page_and_keys(sound, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel
    w = sound
    monkeypatch.setattr(w, 'motion_lag', lambda: 0.042)
    menu = w.settings_menu
    menu.options('delay')
    shown = [label.text() for label in menu.body.findChildren(QLabel) if ' · ' in label.text()]
    assert shown[-2:] == ['Default · HDMI TV · PCM · 0 ms · Ctrl+− / Ctrl+=',
                          'Motion · +42 ms, keeps the sound with the picture']
    click(menu, '+50 ms')
    assert w.calls == [('set', 'audio-delay', 0.092)] and w.shown == ['Audio delay +50 ms · PCM']
    assert json.loads(w.settings.value('audio/delays')) == {'auto|pcm': 0.05} and menu.page == 'delay'
    w.calls.clear()
    w.key_action(Qt.Key.Key_Minus, Qt.KeyboardModifier.ControlModifier)()
    w.key_action(Qt.Key.Key_Equal, Qt.KeyboardModifier.ControlModifier)()
    w.key_action(Qt.Key.Key_Minus, Qt.KeyboardModifier.ControlModifier)()
    assert w.calls == [('set', 'audio-delay', 0.082), ('set', 'audio-delay', 0.092), ('set', 'audio-delay', 0.082)]
    assert w.shown[-1] == 'Audio delay +40 ms · PCM'
    assert youtube_audio.change(w, {'delay': 'reset'}) and w.calls[-1] == ('set', 'audio-delay', 0.042)
    assert w.audio_delay() == 0.042 and w.user_audio_delay() == 0.0


def test_another_device_list_asks_windows_for_its_default_again_and_redraws(sound, monkeypatch):
    from luxacris import local_audio_extras
    w = sound
    redraws = []
    monkeypatch.setattr(w.settings_menu, 'refresh_status', lambda: redraws.append(1))
    assert rows_of(w, 'audio')['Output device']['value'] == 'Default · HDMI TV'
    monkeypatch.setattr(local_audio_extras, 'default_output_device', lambda: 'wasapi/{phones}')    # Windows' changed
    assert rows_of(w, 'audio')['Output device']['value'] == 'Default · HDMI TV', 'a live re-check does not ask'
    w._event({'event': 'property-change', 'name': 'audio-device-list', 'data': DEVICES})
    assert rows_of(w, 'audio')['Output device']['value'] == 'Default · Headphones' and redraws == [1]


def test_a_pick_keeps_the_focus_on_its_row_or_on_the_row_that_opened_its_page(sound, monkeypatch):
    w = sound
    menu = w.settings_menu
    shown = []
    render = menu.options
    monkeypatch.setattr(menu, 'options', lambda page, focus=None: (shown.append((page, focus)), render(page, focus)))
    menu.options('night')
    click(menu, 'Light')                                # stays on its page
    menu.options('device')
    click(menu, 'Headphones (USB Audio)')               # back to Audio
    assert shown == [('night', None), ('night', 'Light'), ('device', None), ('audio', 'Output device')]


def test_maximum_volume_ignores_a_late_report_of_a_ceiling_mpv_was_told_before(sound, monkeypatch):
    from luxacris import local_volume
    w = sound
    monkeypatch.setattr(type(w.backend), 'connected', property(lambda _: True))
    local_volume.feature_of(w).arguments()              # mpv started at 100 %
    youtube_audio.change(w, {'volumeMax': 200})
    w.volume.setValue(170)
    w._event({'event': 'property-change', 'name': 'volume-max', 'data': 100})     # the start's, late
    assert (w.volume.maximum(), w.volume.value()) == (200, 170)
    w._event({'event': 'property-change', 'name': 'volume-max', 'data': 200})
    assert (w.volume.maximum(), w.volume.value()) == (200, 170)


def test_the_audio_delay_keys_are_the_windows_not_the_pages():
    """In the page Ctrl+= and Ctrl+- stay the browser's zoom."""
    from luxacris.browser_protocol import PAGE_KEY_ACTIONS
    from luxacris.player_ui import PAGE_ACTIONS, YOUTUBE_ACTIONS, key_bindings
    assert {'audio_later', 'audio_earlier'} <= set(YOUTUBE_ACTIONS)
    assert not {'audio_later', 'audio_earlier'} & {*PAGE_ACTIONS, *PAGE_KEY_ACTIONS}
    assert not [key for key in key_bindings(PAGE_ACTIONS) if key.startswith('Ctrl+') and key[5:] in '=+-']


def test_the_in_page_menu_names_no_device(sound):
    """The in-page menu sits in YouTube's page, which can read it: no device's name reaches it."""
    from luxacris.player_ui import menu_pages
    w = sound
    pages = json.dumps(menu_pages(w, youtube_audio.PAGES))
    assert not any(word in pages for word in ('HDMI', 'Headphones', 'wasapi/{tv}', 'wasapi/{phones}', 'Ctrl+'))
    device = youtube_audio.page(w, 'device')['rows']
    assert [(r['kind'], r.get('title'), r.get('checked'), r.get('change')) for r in device] == [
        ('note', None, None, None), ('choice', 'System default', True, {'device': 'auto'})]
    youtube_audio.change(w, {'device': 'wasapi/{phones}'})
    assert 'Headphones' not in json.dumps(menu_pages(w, youtube_audio.PAGES))
    device = youtube_audio.page(w, 'device')['rows']
    assert [(r.get('title'), r.get('checked'), r.get('change')) for r in device[1:]] == [
        ('System default', False, {'device': 'auto'}), ('Chosen device', True, None)]
    assert rows_of(w, 'audio', browser=True)['Output device']['value'] == 'Chosen device'
    assert rows_of(w, 'delay', browser=True)['Chosen device · PCM · 0 ms']['kind'] == 'section'


def test_a_video_takes_the_local_players_changes_since(sound, monkeypatch):
    """One set for both players: what the Local Player stored meanwhile plays from the next video, not stored again
    and without a message; the device and its delay as one output state, the final delay sent (also where it is the
    last device's); a choice the store no longer holds plays as its default."""
    from luxacris import local_volume
    from luxacris.audio_menu import SHARED
    w = sound
    monkeypatch.setattr(type(w.backend), 'connected', property(lambda _: True))
    volume = local_volume.feature_of(w)
    volume.arguments()
    youtube_audio.change(w, {'delay': 100})            # +100 ms on the default device
    w.settings.setValue('audio/night', 'strong')
    w.settings.setValue('audio/device', 'wasapi/{tv}')
    w.settings.setValue('audio/delays', json.dumps({'auto|pcm': 0.1, 'wasapi/{tv}|pcm': 0.1, 'wasapi/{tv}|ac3': 0.3}))
    w.settings.setValue('audio/volume_max', 130)
    stored = {key: w.settings.value(key) for key in SHARED}
    w.calls.clear()
    w.shown.clear()
    w._event({'event': 'start-file'})
    assert [c for c in w.calls if c[0] in ('af', 'set') and c[1] in ('pre', 'audio-device', 'audio-delay')] == [
        ('af', 'pre', '@luxacris-night:lavfi=[dynaudnorm=f=150:g=15:p=0.9:m=8,'
                      'acompressor=threshold=-30dB:ratio=6:attack=5:release=200:makeup=9dB]'),
        ('set', 'audio-device', 'wasapi/{tv}'), ('set', 'audio-delay', 0.1)]
    assert ('set', 'volume-max', 130) in w.calls and w.volume.maximum() == 130 and w.audio_delay() == 0.1
    assert w.shown == [] and {key: w.settings.value(key) for key in SHARED} == stored
    w.calls.clear()
    for key in SHARED:
        w.settings.remove(key)
    w._event({'event': 'start-file'})
    assert all(call in w.calls for call in (('af', 'remove', '@luxacris-night'), ('set', 'audio-device', 'auto'),
                                            ('set', 'audio-delay', 0.0), ('set', 'volume-max', 100)))
    assert [w.settings.value(key) for key in SHARED] == [None] * 4, 'not stored'


def test_a_value_this_player_does_not_offer_is_taken_as_its_default_and_left_stored(sound, monkeypatch):
    """A choice a newer version stored (a mode, a step this one does not have) plays as the default, as at the
    player's start, and stays stored for the version that knows it."""
    from luxacris import local_volume
    w = sound
    monkeypatch.setattr(type(w.backend), 'connected', property(lambda _: True))
    volume = local_volume.feature_of(w)
    volume.arguments()
    youtube_audio.change(w, {'night': 'light'})
    youtube_audio.change(w, {'volumeMax': 150})
    w.settings.setValue('audio/night', 'extreme')
    w.settings.setValue('audio/volume_max', 175)
    w._event({'event': 'start-file'})
    assert (w.sound.night.chosen(), w.sound.night.given, volume.chosen(), volume.told) == ('off', '', 100, 100)
    assert (w.settings.value('audio/night'), int(w.settings.value('audio/volume_max'))) == ('extreme', 175)


@pytest.mark.parametrize('value, taken', [
    ({'night': 'light'}, True), ({'volumeMax': 130}, True), ({'device': 'auto'}, True),
    ({'device': 'wasapi/{tv}'}, True), ({'delay': -50}, True), ({'delay': 'reset'}, True),
    ({'night': 'loud'}, False), ({'volumeMax': 120}, False), ({'volumeMax': True}, False), ({'delay': 7}, False),
    ({'delay': 10.0}, False), ({'device': 'C:\\x'}, False), ({'device': ['auto']}, False),
    ({'device': 'wasapi/' + 'x' * 600}, False), ({'night': 'off', 'delay': 10}, False), ({}, False),
    ({'other': 1}, False), ([], False)])
def test_the_audio_action_takes_a_track_or_one_sound_choice(value, taken):
    from luxacris.browser_protocol import validate
    message = {'action': 'audio', 'video': 'aqz-KE-bpKQ', 'value': value}
    if taken:
        assert validate(message)['value'] == value
    else:
        with pytest.raises(ValueError):
            validate(message)
    assert validate({**message, 'value': 'de'})['value'] == 'de'
