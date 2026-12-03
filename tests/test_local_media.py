# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import pytest

from luxacris.local_media import (
    ASSOCIATED_EXTENSIONS, SUBTITLE_EXTENSIONS, SUBTITLE_MODES, VIDEO_EXTENSIONS, channel_label,
    chapter_marks, codec_label, first_video, is_video, mpv_language_list, natural_key, neighbor,
    remember_language, siblings, subtitle_options, track_label, choose_subtitle)


def touch(folder, *names):
    for name in names:
        (folder / name).write_bytes(b'x')
    return folder


# ---------------------------------------------------------------- extensions and folders

def test_extension_sets():
    assert {'.mkv', '.m2ts', '.ts', '.y4m', '.mp4'} <= VIDEO_EXTENSIONS
    assert '.ts' not in ASSOCIATED_EXTENSIONS and '.y4m' not in ASSOCIATED_EXTENSIONS
    assert set(ASSOCIATED_EXTENSIONS) == VIDEO_EXTENSIONS - {'.ts', '.y4m'}
    assert isinstance(ASSOCIATED_EXTENSIONS, tuple) and list(ASSOCIATED_EXTENSIONS) == sorted(ASSOCIATED_EXTENSIONS)
    assert all(ext.startswith('.') and ext == ext.lower() for ext in VIDEO_EXTENSIONS | SUBTITLE_EXTENSIONS)
    assert {'.srt', '.ass', '.sup', '.idx', '.sub', '.vtt', '.ssa'} == SUBTITLE_EXTENSIONS


def test_is_video_is_case_insensitive_and_rejects_others(tmp_path):
    assert is_video('Movie.MKV') and is_video(tmp_path / 'a.M2TS') and is_video('clip.ts')
    assert not is_video('movie.srt') and not is_video('mkv') and not is_video('notes.txt')
    assert not is_video('')


def test_natural_key_orders_numbers_and_ignores_case():
    names = ['Ep 10.mkv', 'ep 2.mkv', 'Ep 1.mkv', 'Ep 02b.mkv', 'extra.mkv', 'Ep 100.mkv']
    assert sorted(names, key=natural_key) == ['Ep 1.mkv', 'ep 2.mkv', 'Ep 02b.mkv', 'Ep 10.mkv',
                                              'Ep 100.mkv', 'extra.mkv']
    assert natural_key('S01E02') < natural_key('s01e10')
    # Mixed shapes never compare int with str.
    sorted(['a1b', 'a1b2', 'a', '1', 'b', 'a01', 'a1'], key=natural_key)
    assert sorted(['a01', 'a1'], key=natural_key) == sorted(['a1', 'a01'], key=natural_key)


def test_siblings_filters_and_sorts(tmp_path):
    touch(tmp_path, 'Show E10.mkv', 'Show E2.MKV', 'Show E1.mp4', 'Show E1.srt', 'cover.jpg', 'x.ts')
    (tmp_path / 'folder.mkv').mkdir()
    names = [p.name for p in siblings(tmp_path / 'Show E1.mp4')]
    assert names == ['Show E1.mp4', 'Show E2.MKV', 'Show E10.mkv', 'x.ts']
    assert siblings(tmp_path / 'missing' / 'a.mkv') == []


def test_neighbor_steps_and_ends(tmp_path):
    touch(tmp_path, 'e1.mkv', 'e2.mkv', 'e10.mkv', 'notes.txt')
    assert neighbor(tmp_path / 'e1.mkv', 1).name == 'e2.mkv'
    assert neighbor(tmp_path / 'e2.mkv', 1).name == 'e10.mkv'
    assert neighbor(tmp_path / 'e2.mkv', -1).name == 'e1.mkv'
    assert neighbor(tmp_path / 'e10.mkv', 1) is None
    assert neighbor(tmp_path / 'e1.mkv', -1) is None
    assert neighbor(tmp_path / 'e1.mkv', 2).name == 'e10.mkv'
    assert neighbor(tmp_path / 'E1.MKV', 1).name == 'e2.mkv'  # case-insensitive match
    assert neighbor(tmp_path / 'notes.txt', 1) is None
    assert neighbor(tmp_path / 'e1.mkv', 0) is None


def test_neighbor_of_vanished_file_uses_sorted_position(tmp_path):
    touch(tmp_path, 'e1.mkv', 'e3.mkv')
    assert neighbor(tmp_path / 'e2.mkv', 1).name == 'e3.mkv'
    assert neighbor(tmp_path / 'e2.mkv', -1).name == 'e1.mkv'
    assert neighbor(tmp_path / 'e4.mkv', 1) is None
    assert neighbor(tmp_path / 'e0.mkv', -1) is None
    assert neighbor(tmp_path / 'e0.mkv', 1).name == 'e1.mkv'


def test_first_video(tmp_path):
    assert first_video(tmp_path) is None
    touch(tmp_path, 'b 10.mkv', 'B 9.mkv', 'a.txt')
    assert first_video(tmp_path).name == 'B 9.mkv'
    assert first_video(tmp_path / 'b 10.mkv') is None
    assert first_video(tmp_path / 'nope') is None


# ---------------------------------------------------------------- codecs and channels

def audio(codec, lang='eng', title=None, profile=None, channels=None, count=None, **flags):
    track = {'id': 1, 'type': 'audio', 'codec': codec, 'lang': lang, 'title': title,
             'codec-profile': profile, 'demux-channels': channels, 'demux-channel-count': count}
    track.update({k.replace('_', '-'): v for k, v in flags.items()})
    return track


def sub(codec, lang='eng', title=None, **flags):
    track = {'id': 2, 'type': 'sub', 'codec': codec, 'lang': lang, 'title': title}
    track.update({k.replace('_', '-'): v for k, v in flags.items()})
    return track


@pytest.mark.parametrize('codec, profile, label', [
    ('truehd', None, 'TrueHD'), ('truehd', 'Dolby TrueHD + Dolby Atmos', 'TrueHD Atmos'),
    ('eac3', None, 'E-AC3'), ('eac3', 'Dolby Digital Plus + Dolby Atmos', 'E-AC3 Atmos'),
    ('ac3', None, 'AC3'), ('dts', None, 'DTS'), ('dts', 'DTS', 'DTS'),
    ('dts', 'DTS-HD MA', 'DTS-HD MA'), ('dts', 'DTS-HD MA + DTS:X', 'DTS:X'),
    ('dts', 'DTS-HD MA + DTS:X IMAX', 'DTS:X'), ('dts', 'DTS-HD HRA', 'DTS-HD HRA'),
    ('dts', 'DTS-ES', 'DTS-ES'), ('dts', 'DTS 96/24', 'DTS 96/24'), ('dts', 'DTS Express', 'DTS Express'),
    ('flac', None, 'FLAC'), ('aac', 'LC', 'AAC'), ('aac', 'HE-AAC', 'HE-AAC'), ('opus', None, 'Opus'),
    ('vorbis', None, 'Vorbis'), ('mp3', None, 'MP3'), ('pcm_s24le', None, 'PCM'),
    ('pcm_bluray', None, 'PCM'), ('alac', None, 'ALAC'), ('ac3', 'Atmos?', 'AC3'),
    ('hdmv_pgs_subtitle', None, 'PGS'), ('subrip', None, 'SRT'), ('ass', None, 'ASS'),
    ('ssa', None, 'ASS'), ('webvtt', None, 'WebVTT'), ('dvd_subtitle', None, 'VobSub'),
    ('dvb_subtitle', None, 'DVB'), ('mov_text', None, 'Text'), ('arib_caption', None, 'ARIB'),
    ('hevc', 'Main 10', 'HEVC'), ('h264', None, 'H.264'), ('weird_codec', None, 'WEIRD_CODEC'),
    (None, None, ''),
])
def test_codec_label(codec, profile, label):
    assert codec_label({'codec': codec, 'codec-profile': profile}) == label


@pytest.mark.parametrize('channels, count, label', [
    ('7.1', 8, '7.1'), ('5.1(side)', 6, '5.1'), ('stereo', 2, '2.0'), ('mono', 1, '1.0'),
    (None, 8, '7.1'), (None, 6, '5.1'), (None, 2, '2.0'), (None, 1, '1.0'), (None, 12, '12 ch'),
    ('unknown8', 8, '7.1'), (None, None, ''), (None, True, ''),
])
def test_channel_label(channels, count, label):
    assert channel_label({'demux-channels': channels, 'demux-channel-count': count}) == label


# ---------------------------------------------------------------- track labels

def test_truehd_atmos_default():
    track = audio('truehd', title='Dolby TrueHD Atmos 7.1', profile='Dolby TrueHD + Dolby Atmos',
                  channels='7.1', count=8, default=True)
    assert track_label(track) == 'English · TrueHD Atmos 7.1 · Default'


def test_dts_hd_ma_versus_dts_x():
    ma = audio('dts', title='DTS-HD Master Audio 5.1', profile='DTS-HD MA', count=6)
    x = audio('dts', lang='ger', title='DTS:X 7.1', profile='DTS-HD MA + DTS:X', count=8)
    assert track_label(ma) == 'English · DTS-HD MA 5.1'
    assert track_label(x) == 'German · DTS:X 7.1'


def test_eac3_atmos_and_meaningful_title_kept():
    track = audio('eac3', lang='jpn', title='Surround', profile='Dolby Digital Plus + Dolby Atmos',
                  channels='5.1(side)')
    assert track_label(track) == 'Japanese · E-AC3 Atmos 5.1'
    commentary = audio('ac3', title="Director's commentary", channels='stereo')
    assert track_label(commentary) == "English · Director's commentary · AC3 2.0"
    assert track_label(audio('ac3', lang='ger', title='Kinofassung', count=6)) == \
        'German · Kinofassung · AC3 5.1'
    assert track_label(audio('eac3', title='Japanese dub', count=6)) == \
        'English · Japanese dub · E-AC3 5.1'
    flagged = audio('ac3', channels='stereo', commentary=True)
    assert track_label(flagged) == 'English · AC3 2.0 · Commentary'
    assert track_label({**commentary, 'commentary': True}) == \
        "English · Director's commentary · AC3 2.0"


@pytest.mark.parametrize('title', ['Surround 5.1', 'Surround', 'Stereo', '5.1', '7.1 Atmos',
                                   'English 5.1', 'Dolby Digital 5.1', 'AC3 Surround 6ch', '2.0'])
def test_titles_restating_codec_or_layout_are_dropped(title):
    assert track_label(audio('ac3', title=title, channels='5.1(side)')) == 'English · AC3 5.1'


def test_pgs_forced_and_srt_sdh_external():
    assert track_label(sub('hdmv_pgs_subtitle', forced=True)) == 'English · PGS · Forced'
    srt = sub('subrip', title='SDH', forced=True, external=True, hearing_impaired=True,
              external_filename=r'C:\Videos\movie.en.sdh.forced.srt')
    assert track_label(srt) == 'English SDH · SRT · Forced · External'
    by_title = sub('subrip', title='English (SDH)')
    assert track_label(by_title) == 'English SDH · SRT'
    forced_title = sub('hdmv_pgs_subtitle', lang='spa', title='Latin American Forced')
    assert track_label(forced_title) == 'Spanish · Latin American · PGS · Forced'


def test_external_filename_title_is_dropped_and_region_named():
    track = sub('subrip', lang='pt-BR', title='movie.pt-BR.srt', external=True,
                external_filename=r'C:\Videos\movie.pt-BR.srt')
    assert track_label(track) == 'Portuguese (Brazil) · SRT · External'
    # mpv 0.41 titles external files by the part after the video name.
    mpv_title = sub('subrip', lang='de', title='de.forced.srt', external=True, forced=True,
                    external_filename=r'C:\Videos\movie.de.forced.srt')
    assert track_label(mpv_title) == 'German · SRT · Forced · External'


def test_untitled_and_undetermined_tracks():
    assert track_label(sub('hdmv_pgs_subtitle', lang='und')) == 'PGS'
    assert track_label(audio('flac', lang=None, count=2)) == 'FLAC 2.0'
    assert track_label({'id': 7, 'type': 'sub'}) == 'Track 7'
    assert track_label(audio('aac', lang='zxx', title='Music', count=2, default=True)) == \
        'Music · AAC 2.0 · Default'


def test_visual_impaired_and_video_tracks():
    assert track_label(audio('eac3', count=6, visual_impaired=True)) == \
        'English · E-AC3 5.1 · Audio description'
    assert track_label({'id': 1, 'type': 'video', 'codec': 'hevc', 'demux-w': 3840,
                        'demux-h': 2160, 'default': True}) == 'HEVC 3840×2160 · Default'


def test_long_titles_are_shortened():
    track = audio('dts', lang='ger', profile='DTS-HD MA + DTS:X', count=8, default=True,
                  title='A very long descriptive title that goes on and on and on forever and ever')
    label = track_label(track)
    assert len(label) <= 70 and label.startswith('German · A very long') and '…' in label
    assert label.endswith(' · DTS:X 7.1 · Default')


# ---------------------------------------------------------------- chapters

def test_chapter_marks_shape_and_ends():
    raw = [{'title': 'Opening', 'time': 0}, {'time': 60.5}, {'title': 'Bad', 'time': None},
           {'title': '  Credits \n roll ', 'time': 300}, {'title': 'After end', 'time': 500}]
    marks = chapter_marks(raw, 400)
    assert marks == [
        {'start': 0.0, 'end': 60.5, 'title': 'Opening', 'index': 0},
        {'start': 60.5, 'end': 300.0, 'title': 'Chapter 2', 'index': 1},
        {'start': 300.0, 'end': 400.0, 'title': 'Credits roll', 'index': 3},
    ]


def test_chapter_marks_without_duration_or_list():
    assert chapter_marks(None, 100) == []
    assert chapter_marks([], 100) == []
    marks = chapter_marks([{'title': 'A', 'time': 5}, {'title': 'B', 'time': 10}], None)
    assert [(m['start'], m['end']) for m in marks] == [(5.0, 10.0), (10.0, 10.0)]
    assert chapter_marks([{'time': float('nan')}, 'x', {'time': True}], 50) == []


# ---------------------------------------------------------------- languages

def test_remember_language_moves_to_front_and_dedupes_by_language():
    assert remember_language([], 'jpn') == ['jpn']
    assert remember_language(['eng', 'ger'], 'jpn') == ['jpn', 'eng', 'ger']
    assert remember_language(['jpn', 'en', 'ger'], 'eng') == ['eng', 'jpn', 'ger']
    assert remember_language(['deu', 'en'], 'ger') == ['ger', 'en']
    assert remember_language(['a1', 'b2', 'c3', 'd4'], 'fre')[:1] == ['fre']
    assert len(remember_language(['eng', 'ger', 'fre', 'spa'], 'jpn')) == 4
    assert remember_language(['eng', 'ger', 'fre', 'spa'], 'jpn', limit=2) == ['jpn', 'eng']


@pytest.mark.parametrize('code', [None, '', 'und', 'mis', 'zxx', 'mul', 'bad,code', '  '])
def test_remember_language_ignores_unknown(code):
    assert remember_language(['eng', 'jpn'], code) == ['eng', 'jpn']


def test_mpv_language_list():
    assert mpv_language_list(['jpn', 'eng']) == 'jpn,ja,eng,en'
    assert mpv_language_list(['en', 'eng', 'EN']) == 'en,eng'
    assert mpv_language_list(['pt-BR', 'ger']) == 'pt-BR,pt,ger,de'
    assert mpv_language_list([]) == '' and mpv_language_list(None) == ''
    assert mpv_language_list(['en,fr', '', None, 'x y']) == ''


# ---------------------------------------------------------------- subtitle modes

def test_subtitle_options_start_with_subtitles_off():
    assert list(SUBTITLE_MODES) == ['auto', 'always', 'forced', 'off']
    for mode in (*SUBTITLE_MODES, 'bogus'):
        assert subtitle_options(mode) == {'sid': 'no'}


# Shapes follow real mpv 0.41 track-lists (headless probe): external files carry lang
# from the file name, forced/hearing-impaired flags, and titles like "de.forced.srt".
def sid(id, lang, title=None, forced=False, sdh=False, external=False, default=False, **extra):
    return {'id': id, 'type': 'sub', 'lang': lang, 'title': title, 'forced': forced,
            'hearing-impaired': sdh, 'external': external, 'default': default,
            'codec': 'subrip', **extra}


AUDIO = [{'id': 1, 'type': 'audio', 'lang': 'eng'}, {'id': 1, 'type': 'video'}]


def test_choose_off_and_no_subtitles():
    assert choose_subtitle(AUDIO, 'auto', ['eng'], 'eng') is None
    assert choose_subtitle([], 'always', ['eng'], 'eng') is None
    assert choose_subtitle(None, 'forced', ['eng'], 'eng') is None
    assert choose_subtitle([sid(1, 'en')], 'off', ['eng'], 'jpn') == 'no'


def test_forced_only_never_picks_full_subtitles():
    # mpv picked the full English file here, with English and with Japanese audio.
    full = [sid(1, 'en', 'en.srt', external=True)]
    assert choose_subtitle(full, 'forced', ['eng'], 'eng') == 'no'
    assert choose_subtitle(full, 'forced', ['eng'], 'jpn') == 'no'
    both = full + [sid(2, 'en', 'en.forced.srt', forced=True, external=True)]
    assert choose_subtitle(both, 'forced', ['eng'], 'eng') == 2


def test_forced_only_prefers_audio_language_then_preferred():
    tracks = [sid(1, 'de', forced=True), sid(2, 'en', 'Signs & Songs'), sid(3, 'ja', forced=True)]
    assert choose_subtitle(tracks, 'forced', ['eng'], 'jpn') == 3
    assert choose_subtitle(tracks, 'forced', ['eng'], 'fre') == 2      # title-only forced
    assert choose_subtitle(tracks, 'forced', ['spa'], 'fre') == 'no'


def test_auto_with_own_language_audio_shows_only_matching_forced():
    # mpv picked the German forced track here.
    tracks = [sid(1, 'en', 'en.srt', external=True),
              sid(2, 'de', 'de.forced.srt', forced=True, external=True)]
    assert choose_subtitle(tracks, 'auto', ['eng'], 'eng') == 'no'
    assert choose_subtitle(tracks + [sid(3, 'en', 'Forced')], 'auto', ['eng'], 'en') == 3


def test_auto_with_foreign_audio_shows_full_preferred_subtitles():
    tracks = [sid(1, 'en', forced=True), sid(2, 'en', sdh=True), sid(3, 'en'), sid(4, 'fr')]
    assert choose_subtitle(tracks, 'auto', ['eng'], 'jpn') == 3
    assert choose_subtitle(tracks, 'auto', ['deu', 'fre', 'eng'], 'jpn') == 4
    # Only signs in the preferred language: better than nothing.
    assert choose_subtitle([sid(1, 'en', forced=True), sid(2, 'de')], 'auto', ['eng'], 'ja') == 1
    # Unknown audio language is not treated as foreign; no preferences → nothing is foreign.
    assert choose_subtitle(tracks, 'auto', ['eng'], 'und') == 'no'
    assert choose_subtitle(tracks, 'auto', [], 'jpn') == 'no'


def test_always_prefers_full_non_sdh_then_forced():
    # mpv picked the forced track here.
    tracks = [sid(1, 'en', 'en.forced.srt', forced=True), sid(2, 'en', 'en.srt')]
    assert choose_subtitle(tracks, 'always', ['eng'], 'eng') == 2
    assert choose_subtitle([sid(1, 'en', sdh=True)], 'always', ['eng'], 'eng') == 1
    assert choose_subtitle([sid(1, 'en', forced=True)], 'always', ['eng'], 'eng') == 1
    assert choose_subtitle([sid(1, 'de')], 'always', ['eng'], 'eng') == 'no'
    assert choose_subtitle([sid(1, 'de'), sid(2, None)], 'always', ['eng'], 'eng') == 2
    assert choose_subtitle([sid(1, 'en')], 'bogus', ['eng'], 'jpn') == 1   # unknown → auto


def test_tie_breaks_external_default_order_and_commentary():
    tracks = [sid(1, 'en', 'Commentary'), sid(2, 'en', commentary=True),
              sid(3, 'en', default=True), sid(4, 'en'), sid(5, 'en', external=True)]
    assert choose_subtitle(tracks, 'always', ['eng'], 'eng') == 5
    assert choose_subtitle(tracks[:4], 'always', ['eng'], 'eng') == 3
    assert choose_subtitle([tracks[0], tracks[3]], 'always', ['eng'], 'eng') == 4
    forced = [sid(1, 'en', 'Forced'), sid(2, 'en', forced=True)]
    assert choose_subtitle(forced, 'forced', ['eng'], 'eng') == 2       # real flag first


def test_multi_language_remux_layout():
    remux = [
        {'id': 1, 'type': 'video', 'codec': 'hevc'},
        {'id': 1, 'type': 'audio', 'lang': 'eng'}, {'id': 2, 'type': 'audio', 'lang': 'jpn'},
        sid(1, 'eng', 'English', default=True, codec='hdmv_pgs_subtitle'),
        sid(2, 'eng', 'English SDH', sdh=True, codec='hdmv_pgs_subtitle'),
        sid(3, 'eng', 'English Forced', forced=True, codec='hdmv_pgs_subtitle'),
        sid(4, 'ger', 'Deutsch', codec='hdmv_pgs_subtitle'),
        sid(5, 'ger', 'Deutsch Forced', forced=True, codec='hdmv_pgs_subtitle'),
        sid(6, 'fre', codec='hdmv_pgs_subtitle'),
        sid(7, 'jpn', 'Signs', codec='ass'),
    ]
    assert choose_subtitle(remux, 'auto', ['deu', 'eng'], 'eng') == 3
    assert choose_subtitle(remux, 'auto', ['deu', 'eng'], 'jpn') == 4
    assert choose_subtitle(remux, 'auto', ['eng'], 'jpn') == 1
    assert choose_subtitle(remux, 'always', ['ger', 'en'], 'eng') == 4
    assert choose_subtitle(remux, 'always', ['spa'], 'eng') == 'no'
    assert choose_subtitle(remux, 'forced', ['eng'], 'jpn') == 7
    assert choose_subtitle(remux, 'forced', ['eng'], 'ger') == 5
    assert choose_subtitle(remux, 'forced', ['fre'], 'fre') == 'no'


def test_a_folder_entry_without_is_junction_is_still_read():
    """Python 3.11's DirEntry has no is_junction: the scan goes on (a junction then counts as a folder)."""
    import types
    from luxacris import local_media
    entry = types.SimpleNamespace(name='Season 1', is_symlink=lambda: False,
                                  stat=lambda follow_symlinks=False: types.SimpleNamespace(st_file_attributes=0))
    assert local_media._skipped(entry) is False
