# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A processed copy's tracks (luxacris.file_tracks) without mpv: what each track can become and why a choice
cannot be taken, the file's plan of tracks, the commands that write a sound track and put the file together, and
the check of the file read back. With a real mpv and ffmpeg: tests/test_file_copy_mpv.py."""
from pathlib import Path

import pytest

from luxacris import file_tracks as T

SOURCE = 'C:\\films\\a.mkv'
LIBOPUS = 'opus'  # the Opus audio codec's key in SOUND (FFmpeg's libopus)
TRUEHD = {'id': 1, 'type': 'audio', 'codec': 'truehd', 'codec-profile': 'TrueHD + Atmos', 'demux-channel-count': 8,
          'demux-channels': '7.1', 'src-id': 2, 'lang': 'eng', 'title': 'Atmos'}
AC3 = {'id': 2, 'type': 'audio', 'codec': 'ac3', 'demux-channel-count': 2, 'demux-channels': 'stereo', 'src-id': 3,
       'lang': 'ger'}
PCM_DVD = {'id': 3, 'type': 'audio', 'codec': 'pcm_dvd', 'demux-channel-count': 2, 'ff-index': 4}
PGS = {'id': 1, 'type': 'sub', 'codec': 'hdmv_pgs_subtitle', 'src-id': 5, 'forced': True, 'lang': 'eng'}
SRT = {'id': 2, 'type': 'sub', 'codec': 'subrip', 'src-id': 6}
ASS = {'id': 3, 'type': 'sub', 'codec': 'ass', 'src-id': 7}
TIMED = {'id': 4, 'type': 'sub', 'codec': 'mov_text', 'ff-index': 2}
FRAMES = {'id': 5, 'type': 'sub', 'codec': 'microdvd', 'external': True, 'external-filename': 'C:\\films\\a.sub',
          'ff-index': 0}
EXTERNAL = {'id': 6, 'type': 'sub', 'codec': 'subrip', 'external': True, 'external-filename': 'C:\\films\\a.srt',
            'ff-index': 0}
SOUND_FILE = {'id': 4, 'type': 'audio', 'codec': 'ac3', 'demux-channel-count': 6, 'external': True,
              'external-filename': 'C:\\films\\a.ac3', 'ff-index': 0}


def test_a_track_is_kept_as_it_is_where_matroska_holds_it_and_the_file_is_what_the_player_plays():
    assert [T.keep_reason(t, joined=False) for t in (TRUEHD, AC3, PGS, SRT, ASS, EXTERNAL)] == [None] * 6
    assert T.keep_reason(PCM_DVD, False).short == T.keep_reason(TIMED, False).short == 'Not in Matroska'
    assert str(T.keep_reason(TIMED, False)) == 'A Matroska file cannot hold Text as it is.'
    assert T.keep_reason(FRAMES, False) is T.FRAMES
    # a video played as parts joined together: none of its own tracks; a subtitle file is timed to the playback
    assert [T.keep_reason(t, joined=True) for t in (TRUEHD, PGS, SRT)] == [T.JOINED] * 3
    assert T.keep_reason(EXTERNAL, joined=True) is None


def test_srt_is_made_of_text_subtitles_only():
    assert [T.srt_reason(t, False) for t in (SRT, ASS, TIMED, EXTERNAL)] == [None] * 4
    assert T.srt_reason(PGS, False) is T.PICTURES and T.srt_reason(PGS, True) is T.PICTURES
    assert T.srt_reason(SRT, True) is T.JOINED and T.srt_reason(EXTERNAL, True) is None
    assert T.srt_reason(FRAMES, False) is T.FRAMES
    assert T.srt_reason({'type': 'sub', 'codec': 'dvb_teletext'}, False).short == 'Not this format'


def test_what_a_track_becomes_where_the_viewer_has_not_said():
    assert [T.default_how(t, False) for t in (TRUEHD, PCM_DVD, PGS, SRT, TIMED, FRAMES)] == [
        'keep', 'flac', 'keep', 'keep', 'srt', 'out']
    # joined parts: sound FLAC, the video's subtitles left out (they cannot be read on its timeline), a file's kept
    assert [T.default_how(t, True) for t in (TRUEHD, PGS, SRT, EXTERNAL)] == ['flac', 'out', 'out', 'keep']
    assert T.refusal(TRUEHD, 'opus', True) is None and T.refusal(SRT, 'flac', False)
    assert T.refusal(TRUEHD, 'srt', False) and T.refusal(PGS, 'out', True) is None
    # a sound file added to the video: left out, every other choice greyed on its own row with why
    assert T.default_how(SOUND_FILE, False) == 'out' and T.refusal(SOUND_FILE, 'out', False) is None
    assert [T.refusal(SOUND_FILE, how, False) for how in ('keep', 'flac', 'opus')] == [T.SOUND_FILE] * 3


def test_bit_rates_and_channels_are_the_formats_own():
    assert [T.bitrate('ac3', n) for n in (1, 2, 6, 8)] == [256, 256, 640, 640]
    assert [T.bitrate('eac3', n) for n in (2, 6)] == [256, 768]
    assert [T.bitrate(how, n) for how in ('aac', 'opus') for n in (2, 6, 8)] == [256, 512, 640, 192, 384, 512]
    assert T.bitrate('flac', 8) is None
    assert [T.written_channels(TRUEHD, how) for how in ('keep', 'flac', 'ac3', 'eac3', 'aac', 'opus')] == [
        8, 8, 6, 6, 8, 8]
    assert T.layout_note(TRUEHD, 'ac3') == '5.1 from 7.1' and T.layout_note(TRUEHD, 'aac') == ''
    assert T.layout_note(AC3, 'ac3') == '' and T.layout_note({'type': 'audio'}, 'ac3') == ''
    # the channels written, and so the bit rate, are those of the layout the viewer chose
    assert [T.written_channels(TRUEHD, how, 'stereo') for how in ('keep', 'flac', 'ac3', 'opus')] == [8, 2, 2, 2]
    assert [T.written_channels(AC3, how, 'mono') for how in ('keep', 'aac')] == [2, 1]


def sound(layout, count):
    return {'type': 'audio', 'codec': 'pcm_s24le', 'demux-channel-count': count, 'demux-channels': layout}


def test_a_sound_track_is_written_in_its_own_layout_where_its_format_writes_it_else_in_the_nearest_said():
    """Each format writes the layouts it reads back speaker for speaker (measured on the build); another track
    is written in the smallest of them that holds each of its speakers (silent channels added), else in the one
    that keeps most of them (mpv mixes the rest in), and its row says the layout it is written in."""
    side, twelve = sound('5.1(side)', 6), sound('fl-fr-fc-lfe-bl-br-sl-sr-tfl-tfr-tbl-tbr', 12)
    assert [T.layout(side, how) for how in T.SOUND] == ['5.1(side)'] * 4 + ['5.1']
    assert [T.layout_note(side, how) for how in T.SOUND] == [''] * 5        # one pair of surrounds, side or back
    assert [T.layout(AC3, LIBOPUS), T.layout(TRUEHD, LIBOPUS), T.layout(TRUEHD, 'ac3')] == ['stereo', '7.1', '5.1']
    assert [T.layout(twelve, how) for how in ('flac', 'aac', LIBOPUS, 'eac3')] == ['7.1', '7.1', '7.1', '5.1']
    assert T.written_channels(twelve, 'flac') == 8 and T.layout_note(twelve, 'flac') == '7.1 from 7.1.4'
    # FFmpeg's encoder of the Opus audio codec: 2.1 and 5.0 held by 5.1 with silent channels, 6.1 mixed to 5.1
    for own, written in (('2.1', '5.1'), ('5.0', '5.1'), ('5.0(side)', '5.1'), ('6.1', '5.1'), ('4.0', '3.0')):
        track = sound(own, len(T.speakers(own)))
        assert T.layout(track, LIBOPUS) == written and T.layout_note(track, LIBOPUS) == f'{written} from {own}'
        assert [T.layout(track, how) for how in ('flac', 'aac')] == [own, own]
    assert T.written_channels(sound('2.1', 3), LIBOPUS) == 6
    # as many channels, other speakers: the side pair kept as side in 7.1, the front centres mixed in
    assert T.layout(sound('7.1(wide-side)', 8), LIBOPUS) == '7.1'
    assert T.layout_note(sound('7.1(wide-side)', 8), LIBOPUS) == '7.1 from 7.1(wide-side)'
    # both pairs of surrounds: 7.0 held by 7.1 (a silent LFE added), not mixed into 5.1's one pair
    assert (T.layout(sound('7.0', 7), LIBOPUS), T.layout_note(sound('7.0', 7), LIBOPUS)) == ('7.1', '7.1 from 7.0')
    # the Dolby formats: 5.1 at most, 6.0 and hexagonal mixed (FFmpeg's encoders refuse them)
    for own in ('6.0', 'hexagonal', '7.1(wide)'):
        assert T.layout_note(sound(own, 6 + own.startswith('7') * 2), 'ac3').startswith('5.1 from ')
    assert T.layout(sound('2.1', 3), 'ac3') == '2.1' and T.layout(sound('quad(side)', 4), 'eac3') == 'quad(side)'
    # a track whose speakers mpv names none of (not decoded: unknown6; none said at all) is written as mpv decodes
    # it, with its own channels, and no row says a layout of it
    assert T.layout(sound('unknown6', 6), LIBOPUS) == 'auto' and T.layout(sound('', 3), 'flac') == 'auto'
    assert T.layout({'type': 'audio'}, LIBOPUS) == 'auto' and T.written_channels(sound('unknown6', 6), 'ac3') == 6
    assert T.layout_note(sound('unknown6', 6), 'ac3') == ''
    assert all(T.SOUND[how].most == most for how, most in (('flac', 8), ('ac3', 6), ('eac3', 6), ('aac', 8),
                                                           (LIBOPUS, 8)))


def test_the_viewer_chooses_a_layout_the_player_plays_the_track_in_taken_where_the_format_writes_it():
    """A track's own layout, each of 7.1, 5.1 and stereo the player plays it in at that Speaker layout (mpv's pick,
    measured: played), and mono; a choice the format writes is taken, else the format's own pick, and the rows say
    which."""
    seven, side, twelve = sound('7.1', 8), sound('5.1(side)', 6), sound('fl-fr-fc-lfe-bl-br-sl-sr-tfl-tfr-tbl-tbr', 12)
    assert T.offered(seven) == ('7.1', '5.1', 'stereo', 'mono') and T.offered(side) == ('5.1(side)', 'stereo', 'mono')
    # a 6.1 track plays as 7.1 at 7.1 surround, a 5.0 or 2.1 one as 5.1 at 5.1 surround, a 7.1(wide) one as 5.1 at
    # 7.1 surround; a stereo one as stereo at both, a mono one as stereo at Stereo
    assert T.offered(sound('6.1', 7)) == ('6.1', '7.1', '5.1', 'stereo', 'mono')
    assert T.offered(sound('5.0', 5))[:2] == ('5.0', '5.1') and T.offered(sound('2.1', 3))[:2] == ('2.1', '5.1')
    assert T.offered(sound('7.1(wide)', 8)) == ('7.1(wide)', '5.1', 'stereo', 'mono')
    assert T.offered(sound('stereo', 2)) == ('stereo', 'mono') and T.offered(sound('mono', 1)) == ('mono', 'stereo')
    assert T.offered(sound('3.0(back)', 3)) == ('3.0(back)', 'stereo', 'mono')
    assert T.offered(twelve)[1:] == T.USUAL and T.offered(sound('unknown6', 6)) == ()
    # a layout of speakers a WAVE file cannot carry is not measured: stereo and mono alone; a layout is known by its
    # speakers, whatever their order
    assert T.offered(sound('7.1(rear)', 8)) == ('7.1(rear)', 'stereo', 'mono')
    # top speakers a remux carries: with side surrounds 7.1 at 7.1 surround, 5.1.4 with back ones 5.1 alone
    assert T.offered(sound('fl-fr-fc-lfe-sl-sr-tfl-tfr', 8))[1:] == T.USUAL
    assert T.offered(sound('fl-fr-fc-lfe-bl-br-tfl-tfr-tbl-tbr', 10))[1:] == ('5.1', 'stereo', 'mono')
    assert [T.played('5.1(alsa)', setup) for setup in T.USUAL] == ['5.1', '5.1', 'stereo', 'mono']
    # taken in each format that writes it; 7.1 is not Dolby Digital's: its own pick, 5.1
    assert [T.layout(seven, how, 'stereo') for how in T.SOUND] == ['stereo'] * 5
    assert [T.layout(twelve, how, '7.1') for how in T.SOUND] == ['7.1', '5.1', '5.1', '7.1', '7.1']
    assert T.layout(seven, 'flac', None) == '7.1' and T.layout(seven, 'flac', 'mono') == 'mono'
    # no choice: its own as the copy reads it, where the format writes it, else the format's own pick
    assert T.layout(side, 'aac') == '5.1(side)' and T.layout(seven, 'ac3') == '5.1'
    # a layout that is not offered is not taken
    assert T.layout(sound('stereo', 2), 'flac', '5.1') == 'stereo' and T.layout(seven, 'flac', '6.1') == '7.1'
    # the rows: most speakers first, each with the choice it is and why its format does not write it
    assert T.layouts(seven, 'flac') == [('7.1', None, None), ('5.1', '5.1', None), ('stereo', 'stereo', None),
                                        ('mono', 'mono', None)]
    rows = T.layouts(seven, 'ac3')
    assert [(name, choice, why and why.short) for name, choice, why in rows] == [
        ('7.1', None, 'Not in Dolby Digital'), ('5.1', '5.1', None), ('stereo', 'stereo', None), ('mono', 'mono', None)]
    assert rows[0][2] == 'The Dolby Digital encoder here does not write 7.1.'
    # the format's own pick where it is none of them: a choice of none
    label = T.SOUND[LIBOPUS].label
    assert [(name, choice, why and why.short) for name, choice, why in T.layouts(sound('4.0', 4), LIBOPUS)] == [
        ('5.1', '5.1', None), ('4.0', None, f'Not in {label}'), ('3.0', None, None), ('stereo', 'stereo', None),
        ('mono', 'mono', None)]
    assert T.layouts(sound('unknown6', 6), 'flac') == [('auto', None, None)]
    # the row says the layout written and what it is from
    assert [T.layout_note(seven, 'aac', chosen) for chosen in (None, '5.1', 'stereo', 'mono')] == [
        '', '5.1 from 7.1', 'Stereo from 7.1', 'Mono from 7.1']
    assert T.layout_note(sound('stereo', 2), 'aac', 'mono') == 'Mono from stereo'
    assert T.layout_note(seven, 'ac3') == '5.1 from 7.1'


def test_a_track_whose_speakers_mpv_names_none_of_even_played_is_written_by_no_format_holding_fewer_channels():
    """Read (heard: no name) and of more channels than a format holds: that format is greyed with why, the track
    kept or left out; no mix is made of speakers not known. Not read yet (unknown12), nothing is refused for it."""
    unnamed = {'id': 1, 'type': 'audio', 'codec': 'pcm_s24le', 'demux-channel-count': 12, 'demux-channels': ''}
    reasons = [T.refusal(unnamed, how, False) for how in T.SOUND]
    assert [why.short for why in reasons] == ['12 channels, not named'] * 5
    assert reasons[1] == ('Dolby Digital holds 6 channels at most, and mpv does not name the speakers of these 12: a '
                          'copy mixes none it does not know.')
    assert [T.refusal(unnamed, how, False) for how in (T.KEEP, T.OUT)] == [None, None]
    six = {**unnamed, 'demux-channel-count': 6}
    assert [T.refusal(six, how, False) for how in T.SOUND] == [None] * 5         # as many as each holds
    assert [T.refusal({**unnamed, 'demux-channels': 'unknown12'}, how, False) for how in T.SOUND] == [None] * 5
    with pytest.raises(ValueError, match='^FLAC holds 8 channels at most'):
        T.plan([unnamed], {('audio', 1): 'flac'}, SOURCE, False)


def test_a_mix_leaves_out_the_lfe_alone_and_the_formats_own_pick_nothing():
    """mpv's mixer leaves a track's LFE out of a layout without one and mixes every other speaker into those
    near (measured: test_file_tracks_mpv); the layout a format writes where the viewer has not chosen keeps every
    speaker of every track mpv names."""
    assert T.left_out('7.1', 'stereo') == ('lfe',) and T.left_out('2.1', 'mono') == ('lfe',)
    assert T.left_out('7.1', '5.1') == () and T.left_out('5.0', 'stereo') == () and T.left_out('stereo', 'mono') == ()
    # a second LFE alike: left out of stereo, mixed into the LFE of 5.1 (measured)
    assert T.left_out('fl-fr-lfe2', 'stereo') == ('lfe2',) and T.left_out('fl-fr-lfe2', '5.1') == ()
    for own in T.SPEAKERS:
        for how in T.SOUND:
            assert T.left_out(own, T.layout(sound(own, len(T.speakers(own))), how)) == (), (own, how)


def test_the_files_tracks_are_planned_in_the_videos_order_with_the_playing_one_the_default():
    tracks = [{'id': 1, 'type': 'video'}, TRUEHD, {**AC3, 'hearing-impaired': True, 'title': 'For the deaf'}, PGS,
              SRT, ASS, EXTERNAL]
    chosen = {('sub', 6): 'keep', ('audio', 2): 'eac3', ('audio', 1): 'keep', ('sub', 1): 'keep', ('sub', 3): 'srt'}
    planned = T.plan(tracks, chosen, SOURCE, joined=False, playing=2, delays={'audio': 0.25, 'sub': -0.5},
                     start=10.0)
    # a track taken from its file keeps its own title and flags but the default sound track's; a piece mpv writes
    # gets the source track's title and the flags mpv knows; each its offset on the player's timeline, which starts
    # at the source's start: a track taken from the video's file moved back by it, a piece and a file as they are
    assert planned == [
        T.Track('audio', 1, 'keep', SOURCE, 'i:2', lang='eng', default=False, codec='truehd', channels=8,
                offset=-9.75),
        T.Track('audio', 2, 'eac3', SOURCE, 'i:3', lang='ger', title='For the deaf', default=True,
                flags=('hearing_impaired',), codec='eac3', channels=2, offset=0.25, layout='stereo'),
        T.Track('sub', 1, 'keep', SOURCE, 'i:5', lang='eng', codec='hdmv_pgs_subtitle', offset=-10.5),
        T.Track('sub', 3, 'srt', SOURCE, 'i:7', codec='subrip', offset=-10.5),
        T.Track('sub', 6, 'keep', 'C:\\films\\a.srt', '0', external=True, codec='subrip', offset=-0.5)]
    # a subtitle track drawn into the picture: no subtitle track is the default one, and the drawn one is marked
    drawn = T.plan(tracks, chosen, SOURCE, joined=False, playing=2, drawn=6)
    assert [(t.default, t.drawn) for t in drawn] == [(False, False), (True, False), (False, False), (False, False),
                                                     (False, True)]
    assert [t.default for t in T.plan(tracks, chosen, SOURCE, False, 2, drawn=9)[2:]] == [False] * 3
    assert T.plan([TRUEHD], {('audio', 1): 'opus'}, SOURCE, False)[0].layout == '7.1'
    # the viewer's choice of layout, resolved on the track as the copy reads it, with its channels
    chosen = T.plan([TRUEHD], {('audio', 1): 'aac'}, SOURCE, False, layouts={1: 'stereo'})[0]
    assert (chosen.layout, chosen.channels) == ('stereo', 2)
    assert T.plan([TRUEHD], {('audio', 1): 'ac3'}, SOURCE, False, layouts={1: '5.1'})[0].layout == '5.1'
    assert T.plan([TRUEHD], {('audio', 1): 'keep'}, SOURCE, False, layouts={1: 'stereo'})[0].layout == 'auto'
    # a choice the format does not write: the format's own pick, as the menu's rows say
    twelve = {**TRUEHD, 'demux-channels': 'fl-fr-fc-lfe-bl-br-sl-sr-tfl-tfr-tbl-tbr', 'demux-channel-count': 12}
    assert [T.plan([track], {('audio', 1): 'ac3'}, SOURCE, False, layouts={1: choice})[0].layout
            for track, choice in ((twelve, '7.1'), (TRUEHD, None))] == ['5.1'] * 2
    # a layout the player does not play the track in (the menu offers none such) is no copy
    with pytest.raises(ValueError, match='^sound track 2 is not one the player plays in 5.1, the layout chosen for '
                                         'it$'):
        T.plan([AC3], {('audio', 2): 'flac'}, SOURCE, False, layouts={2: '5.1'})
    assert T.plan(tracks, {}, SOURCE, False) == []                   # nothing chosen: only the picture
    with pytest.raises(ValueError, match='joined together'):        # a choice that cannot be taken is no copy
        T.plan(tracks, {('audio', 1): 'keep'}, SOURCE, joined=True)
    with pytest.raises(ValueError, match='SRT holds text only'):
        T.plan(tracks, {('sub', 1): 'srt'}, SOURCE, joined=False)


def test_a_sound_track_is_written_alone_on_the_players_timeline_in_its_format():
    flac = T.Track('audio', 1, 'flac', SOURCE, 'i:2', codec='flac', channels=8, offset=0.25)
    # from the sound that plays with the picture's first one: the picture's first time less the track's offset;
    # its rate converted as the player converts it, by the player's own options
    from luxacris.backend import RESAMPLER
    assert T.sound_command('mpv.exe', SOURCE, 'C:\\out\\s.mka', flac, 10.0) == [
        'mpv.exe', SOURCE, '--no-config', '--load-scripts=no', '--input-terminal=no', '--terminal=yes', '--vid=no',
        '--sid=no', '--aid=1', '--start=9.750000', '--audio-channels=auto', *RESAMPLER, '--orawts',
        '--o=C:\\out\\s.mka', '--of=matroska', '--oac=flac']
    assert RESAMPLER[0].startswith('--audio-swresample-o=')
    # never before the source's start, where the player's timeline starts (mpv reads a negative start from the end)
    assert '--start=0.000000' in T.sound_command('mpv.exe', SOURCE, 's.mka', flac, 0.1)
    assert '--start=0.300000' in T.sound_command('mpv.exe', SOURCE, 's.mka', flac._replace(offset=-0.2), 0.1)
    # Dolby Digital holds 5.1 at most: mpv mixes a 7.1 track down; the bit rate and the edition (the delay is
    # the join's: mpv's own run would write a negative one as none)
    ac3 = flac._replace(how='ac3', channels=6, layout='5.1')
    line = T.sound_command('mpv.exe', SOURCE, 's.mka', ac3, 0.0, edition=1)
    assert '--audio-channels=5.1' in line and '--oacopts=b=640k' in line and '--oac=ac3' in line
    assert '--edition=1' in line and not [a for a in line if a.startswith('--audio-delay')]
    assert '--oac=libopus' in T.sound_command('mpv.exe', SOURCE, 's.mka', flac._replace(how='opus'), 0.0)


PICTURE = Path('C:\\out\\a.mkv.pieces\\picture.mkv')


def test_the_file_is_put_together_from_its_pieces_and_the_tracks_kept_all_copied_but_srt():
    sound = Path('C:\\out\\a.mkv.pieces\\sound-2.mka')
    # plan's tracks of a source from 10 s (test_the_files_tracks_are_planned_in_the_videos_order_...)
    tracks = [T.Track('audio', 1, 'keep', SOURCE, 'i:2', lang='eng', default=False, codec='truehd', channels=8,
                      offset=-9.75),
              T.Track('audio', 2, 'eac3', SOURCE, 'i:3', lang='ger', title='For the deaf', default=True,
                      flags=('hearing_impaired',), codec='eac3', channels=2, offset=0.25),
              T.Track('sub', 1, 'keep', SOURCE, 'i:5', lang='eng', codec='hdmv_pgs_subtitle', offset=-10.5),
              T.Track('sub', 3, 'srt', SOURCE, 'i:7', codec='subrip', offset=-10.5),
              T.Track('sub', 6, 'keep', 'C:\\films\\a.srt', '0', external=True, codec='subrip', offset=-0.5)]
    line = T.join_command(Path('ffmpeg.exe'), PICTURE, {2: sound}, tracks, 0.042, 'C:\\out\\a.mkv.part')
    assert line == [
        'ffmpeg.exe', '-hide_banner', '-nostdin', '-y', '-v', 'error', '-nostats', '-progress', 'pipe:1', '-copyts',
        '-i', str(PICTURE),
        '-itsoffset', '-9.750000', '-i', SOURCE,        # kept: onto the player's timeline, moved as the player does
        '-itsoffset', '0.250000', '-i', str(sound),     # written by mpv on the player's timeline: moved alike
        '-itsoffset', '-10.500000', '-i', SOURCE,       # subtitles: the subtitle delay and Motion's lag
        '-itsoffset', '-10.500000', '-i', SOURCE,
        '-itsoffset', '-0.500000', '-i', 'C:\\films\\a.srt',   # a subtitle file: on the player's timeline
        '-map', '0:v:0', '-map', '1:i:2', '-map', '2:a:0', '-map', '3:i:5', '-map', '4:i:7', '-map', '5:0',
        '-map_chapters', '-1',                          # no chapters of a source's timeline
        '-c', 'copy', '-disposition:0', 'default',
        '-metadata:s:1', 'language=eng', '-disposition:1', '-default',      # its own flags, not the default
        '-metadata:s:2', 'language=ger', '-metadata:s:2', 'title=For the deaf',
        '-disposition:2', 'default+hearing_impaired',   # the piece: the source track's title and flags
        '-metadata:s:3', 'language=eng',                # subtitles: their own flags, titles and defaults
        '-c:4', 'srt',
        '-output_ts_offset', '-0.042000',               # the whole file moved back by its picture's first time
        '-f', 'matroska', 'C:\\out\\a.mkv.part']
    # every time to the microsecond: a recording's run to tens of thousands of seconds
    far = T.join_command('ffmpeg.exe', PICTURE, {}, [tracks[4]._replace(offset=-72000.285334)], 72000.31, 'p')
    assert far[far.index('-itsoffset') + 1] == '-72000.285334' and far[-4] == '-72000.310000'
    assert T.seconds(72000.285334) == '72000.285334' and T.seconds(-0.0416667) == '-0.041667'
    # a subtitle track drawn into the picture as well: its copy neither default nor forced, no other the default
    drawn = T.join_command('ffmpeg.exe', PICTURE, {}, [tracks[2]._replace(default=False),
                                                       tracks[4]._replace(default=False, drawn=True)], 0.0, 'p')
    assert drawn[drawn.index('-disposition:1'):drawn.index('-disposition:1') + 2] == ['-disposition:1', '-default']
    assert drawn[drawn.index('-disposition:2'):drawn.index('-disposition:2') + 2] == ['-disposition:2',
                                                                                      '-default-forced']
    # the fonts the video carries go with a styled subtitle track kept from it (not with one made SRT)
    styled = [T.Track('sub', 3, 'keep', SOURCE, 'i:7', codec='ass')]
    line = T.join_command('ffmpeg.exe', PICTURE, {}, styled, 0.0, 'p')
    assert line[line.index('-c') - 6:line.index('-c') - 2] == ['-map', '1:i:7', '-map', '1:t?']
    assert '-itsoffset' not in line and '-output_ts_offset' not in line     # no delay, a picture from 0
    for other in ([styled[0]._replace(how='srt')], [styled[0]._replace(file='C:\\a.ass', external=True)]):
        assert '1:t?' not in T.join_command('ffmpeg.exe', PICTURE, {}, other, 0.0, 'p')


# The first packets of a clip as the build's ffmpeg prints them (framemd5; recorded on build 20261212): the
# picture's first time is its first packet's (the third column), not its decoding time
FRAMEMD5 = '''#format: frame checksums
#version: 2
#hash: MD5
#extradata 0,                              42, 864a5c8e56a7e096a23e122ef14b5b4e
#extradata 1,                              34, 471c890d93f55a881e4a91d95dc471c9
#software: Lavf63.7.101
#tb 0: 1/1000
#media_type 0: video
#codec_id 0: ffv1
#dimensions 0: 320x180
#sar 0: 1/1
#tb 1: 1/1000
#media_type 1: audio
#codec_id 1: flac
#sample_rate 1: 48000
#channel_layout_name 1: stereo
#stream#, dts,        pts, duration,     size, hash
0,          0,          0,       42,     3942, 31de3dbb177d90d48f53c8821f636432
'''


def test_the_pictures_first_time_is_read_from_its_first_packet():
    assert T.first_time(FRAMEMD5) == 0.0
    assert T.first_time(FRAMEMD5.replace('0,          0,          0,', '0,       9918,      10000,')) == 10.0
    assert T.first_time(FRAMEMD5.replace('#tb 0: 1/1000', '#tb 0: 1/90000').replace(
        '0,          0,          0,', '0,          0,     900000,')) == 10.0
    assert T.first_time(FRAMEMD5.split('#stream#')[0]) is None and T.first_time('') is None
    assert T.first_time_command('ffmpeg.exe', 'p.mkv')[-9:] == ['-map', '0:v:0', '-c', 'copy', '-frames:v', '1',
                                                                 '-f', 'framemd5', '-']


def test_a_track_of_a_file_is_named_to_ffmpeg_by_its_index_or_its_stream_id():
    assert T.stream({'ff-index': 3, 'src-id': 9}) == '3'
    assert T.stream({'src-id': 2}) == 'i:2' and T.stream({'ff-index': -1, 'src-id': 2}) == 'i:2'


# What the helper mpv printed of a copy read back (read_back_command), recorded on build 20261212
READ = ('COPYTRACKS [{"id":1,"type":"video","src-id":1,"image":false,"albumart":false,"default":true,'
        '"forced":false,"dependent":false,"visual-impaired":false,"hearing-impaired":false,"external":false,'
        '"selected":true,"main-selection":0,"ff-index":0,"codec":"hevc","codec-desc":"H.265 / HEVC",'
        '"demux-w":640,"demux-h":360},{"id":1,"type":"audio","src-id":2,"lang":"ger","default":false,'
        '"external":false,"selected":true,"main-selection":0,"ff-index":1,"codec":"ac3",'
        '"demux-channel-count":6,"demux-channels":"5.1","demux-samplerate":48000},{"id":1,"type":"sub",'
        '"src-id":3,"default":false,"external":false,"selected":false,"ff-index":2,"codec":"subrip"}]\n'
        'COPYLENGTH 2.000000\n')


def test_the_file_read_back_is_compared_with_the_plan():
    found, length = T.read_back(READ)
    assert found == [('video', 'hevc', '', 0, ''), ('audio', 'ac3', 'ger', 6, '5.1'), ('sub', 'subrip', '', 0, '')]
    assert length == 2.0
    assert T.read_back('nothing') is None and T.read_back('COPYTRACKS {not json') is None
    tracks = [T.Track('audio', 2, 'ac3', SOURCE, 'i:3', lang='de', codec='ac3', channels=6),
              T.Track('sub', 3, 'srt', SOURCE, 'i:7', codec='subrip')]
    want = T.planned(tracks)
    assert T.check(want, found, 1.999, length) == ''                # 'de' and 'ger' are one language
    assert T.check(want[:2], found, 2.0, length) == 'it holds 3 tracks, not the 2 planned'
    assert T.check(T.planned([tracks[0]._replace(channels=8), tracks[1]]), found, 2.0, length) == \
        'its track 2 has 6 channels, not 8'
    assert T.check(T.planned([tracks[0]._replace(codec='eac3'), tracks[1]]), found, 2.0, length) == \
        'its track 2 is ac3 audio, not eac3 audio'
    assert T.check(T.planned([tracks[0]._replace(lang='jpn'), tracks[1]]), found, 2.0, length) == \
        'its track 2 is in ger, not jpn'
    assert T.check(want, found, 2.5, length) == "it is 2.000 s long, shorter than its picture's 2.500 s"


def test_a_sound_track_written_by_mpv_is_read_back_in_the_layout_planned():
    """Its piece read back alone, where mpv names the speakers of its one track: the same speakers, one pair of
    surrounds side or back; a track of the copy's own layout ('auto') is not compared."""
    piece = [('audio', 'ac3', '', 6, '5.1')]
    track = T.Track('audio', 2, 'ac3', SOURCE, 'i:3', codec='ac3', channels=6, layout='5.1(side)')
    assert T.layout_read(track, piece) == '' and T.layout_read(track._replace(layout='auto'), []) == ''
    assert T.layout_read(track._replace(layout='hexagonal'), piece) == 'it is 5.1, not hexagonal'
    assert T.layout_read(track._replace(layout='stereo', channels=2), [('audio', 'ac3', '', 2, 'unknown2')]) == \
        'it is of speakers not named, not Stereo'
    assert T.layout_read(track, []) == 'it is of speakers not named, not 5.1(side)'
    # mpv names a track it has not decoded by its channels alone: no speakers of it are known
    assert not T.named('unknown8') and not T.named('') and T.named('fl-fr-lfe') and T.named('5.1(side)')
    assert T.own_layout({'demux-channels': 'unknown8', 'demux-channel-count': 8}) == ''


def test_a_sound_tracks_speakers_are_read_by_a_helper_mpv_that_plays_it():
    """The read-back's helper mpv without the picture, the track played (in the edition played): mpv names its
    speakers there; the others' it names by their channels alone."""
    assert T.hear_command('mpv.exe', SOURCE, 2, 1) == [*T.read_back_command('mpv.exe', SOURCE)[:-1], '--vid=no',
                                                        '--aid=2', '--edition=1', SOURCE]
    assert '--edition=0' not in T.hear_command('mpv.exe', SOURCE, 2) and '--aid=3' in T.hear_command('m', SOURCE, 3)
    printed = ('COPYTRACKS [{"id":1,"type":"video"},{"id":1,"type":"audio","demux-channels":"unknown2"},'
               '{"id":2,"type":"audio","demux-channels":"5.1(side)"},{"id":2,"type":"sub"}]\nCOPYLENGTH 2.0\n')
    assert [T.heard(printed, number) for number in (2, 1, 3)] == ['5.1(side)', '', '']
    assert T.heard('nothing', 2) == '' and T.heard('COPYTRACKS {not json', 2) == ''
