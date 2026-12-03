# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
from luxacris.subtitles import language, original_audio_language, subtitle_menu


def track(id, lang, title):
    return dict(type='sub', id=id, lang=lang, title=title)


TRACKS = [
    track(1, 'en-US-orig', 'English (United States) (Original)'),
    track(2, 'ru-orig', 'Russian (Original)'),
    track(3, 'de', 'German from English (United States)'),
    track(4, 'de', 'German'),
    track(5, 'fr', 'French'),
]


def test_primary_languages_follow_original_audio_not_first_original_caption():
    menu = subtitle_menu(TRACKS, 'de-DE', 'ru')
    assert menu['primary'] == [dict(id='no', name='Off'), dict(id=2, name='Russian · Original'),
                               dict(id=1, name='English'), dict(id=4, name='German · Account')]
    assert {t['id'] for t in menu['more']} == {3, 5}


def test_matching_languages_are_deduplicated_and_other_tracks_are_preserved():
    menu = subtitle_menu(TRACKS, 'en-GB', 'en')
    assert [t['id'] for t in menu['primary']] == ['no', 1]
    assert {t['id'] for t in menu['more']} == {2, 3, 4, 5}


def test_unknown_original_is_not_guessed_when_dubbed_originals_exist():
    menu = subtitle_menu(TRACKS, 'it-IT')
    assert menu['primary'] == [dict(id='no', name='Off'), dict(id=1, name='English')]   # no Italian: left out
    assert {t['id'] for t in menu['more']} == {2, 3, 4, 5}


def test_single_original_and_iso_codes_are_normalized():
    assert language('eng') == 'en'
    menu = subtitle_menu([track(1, 'ru-orig', 'Russian (Original)')], 'ru_RU')
    assert [t['name'] for t in menu['primary']] == ['Off', 'Russian · Original']


def test_a_track_without_a_language_is_never_named_the_original():
    """The video's language unknown: an untagged track is no "Unknown language · Original" row, it
    is under More languages by its title."""
    menu = subtitle_menu([dict(id=1, type='sub', title='Commentary')], 'en-US', '')
    assert menu == {'primary': [dict(id='no', name='Off')], 'more': [dict(id=1, name='Commentary', lang='')]}


def test_a_video_without_subtitles_says_so_once():
    for tracks in ([], [dict(id=1, type='audio', lang='en'), dict(id=1, type='video')]):
        assert subtitle_menu(tracks, 'it-IT', 'ru') == {
            'primary': [dict(id='no', name='Off'), dict(id=None, name='No subtitles for this video')], 'more': []}


def test_original_audio_metadata_ignores_unlabelled_video_and_dubbed_audio():
    assert original_audio_language({'formats': [dict(language_preference=None),
        dict(language='en', language_preference=-1), dict(language='ru', language_preference=10)]}) == 'ru'
    assert original_audio_language({}) == ''
    assert original_audio_language({'formats':[dict(language='en', acodec='opus')]}) == 'en'
    assert original_audio_language({'formats':[dict(language='en'), dict(language='ru')]}) == ''
