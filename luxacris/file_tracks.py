# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A processed copy's sound and subtitle tracks: what each track of the video can become in the file (kept as it
is, written in another format, or left out), why a choice cannot be taken, and how the file is put together.

mpv's encode mode writes one video and one sound track and copies nothing, so a copy is written in pieces: the
picture alone (file_copy.command, PIECE), each sound track in another format by a sound-only run of mpv
(sound_command), and the build's ffmpeg program beside mpv.exe (ffmpeg_path) puts them and the tracks kept as
they are together, every one copied as it is, into the file (join_command).

Every piece is on one timeline, the player's: mpv's playback time, which starts at the source's own start (mpv's
demuxer-start-time: a recording's .ts starts anywhere on its clock, before 0 too). Each mpv run writes each frame
at the time it plays it there (--orawts), where no picture is before 0, so no muxer moves a piece's picture; a
subtitle file is on it as it is (mpv plays one on the playback's time); a track taken from the video's own file
is moved onto it by the source's start at the join (ffmpeg reads the file's own times). The whole file is then
moved back by one offset, its picture's first time there (first_time), so its picture starts at 0 as the one-run
copy's does. (Moved by the muxer, make_zero, it would start at its picture's first decoding time: a reordering
encoder's is earlier.) A track that starts before the picture (a sound offset that plays it earlier) keeps what
comes before the first picture: the muxer moves the whole file on by that much, every track alike.

A track's offset in the file is the player's (Track.offset): sound, the film's own offset and Motion's lag
(the plan's --audio-delay); subtitles, the viewer's subtitle delay and Motion's lag. Every track takes its offset
on its input at the join, a sound piece too (mpv's own run writes a negative delay as none); a sound-only run
starts at the sound that plays with the picture's first one. A track keeps its own flags but the default sound
track, which is the one playing (a piece written by mpv gets the flags mpv knows of it), and where a subtitle
track is drawn into the picture, no subtitle track is the default and the drawn one's copy is not forced (another
player would show it over the drawn one). Every time a command takes is written to the microsecond (seconds): a
recording's run to tens of thousands of seconds. After the join mpv reads the file back and its tracks are
compared with the plan (check).

A sound track's speakers are mpv's name of them once it decodes the track: its track list names the others by
their channels alone, so a helper mpv plays such a track to read them (hear_command, heard), for the menu and for
the copy alike. A sound track is written in a layout its format writes and FFmpeg's decoders read back speaker for
speaker on the build (Format.layouts, each measured: FFmpeg's encoder for the Opus audio codec, libopus, writes 5.0
and 6.1 with their speakers moved, and refuses most others; the Dolby formats hold 5.1 at most): the track's own
where it is one of them, else the smallest that holds each of its speakers (silent channels added: 2.1 as 5.1),
else the one that keeps most of them, which mpv mixes the others into (6.1 as 5.1); a track written in another
layout than its own says so on its row (layout_note). A layout's one pair of surround speakers is the same pair,
named side or back (the decoders of Dolby Digital, DTS and TrueHD say side, others back; mpv's mixer moves one to
the other where a layout has only the other: landed). The viewer may choose another layout (offered): 7.1, 5.1 or
stereo where the player plays the track so at that Speaker layout (played: mpv's pick, measured), or mono; mpv mixes
the track as the player plays it on such speakers, its LFE left out of a layout without one (left_out). Each sound
track mpv writes is read back in the layout planned (layout_read).

A track whose packets ffmpeg would not read as the player plays them is never kept as it is: one of a video
played as parts joined together (an edition of parts, an EDL: mpv's timeline), a subtitle file timed by frames;
nor one Matroska cannot hold (keep_reason)."""
from pathlib import Path
import re
from typing import NamedTuple

from .picture_status import Reason

KEEP, OUT, SRT = 'keep', 'out', 'srt'
PIECE = ('--orawts',)          # every mpv run of a copy: each frame at its time on the player's timeline
CONTAINER = 'matroska'
TIMELINE = 'timeline'           # mpv's demuxer for a video played as parts joined together (current-demuxer)


# mpv's layouts by its names, as their speakers (mpv's ids: audio/chmap.c); a layout mpv names by none is its
# speakers joined by '-'. mpv's 5.1 has back speakers; the decoders of Dolby Digital, DTS and TrueHD give 5.1(side)
SPEAKERS = {
    'mono': 'fc', '1.0': 'fc', 'stereo': 'fl-fr', '2.0': 'fl-fr', 'downmix': 'fl-fr', '2.1': 'fl-fr-lfe',
    '3.0': 'fl-fr-fc', '3.0(back)': 'fl-fr-bc', '4.0': 'fl-fr-fc-bc', 'quad': 'fl-fr-bl-br',
    'quad(side)': 'fl-fr-sl-sr', '3.1': 'fl-fr-fc-lfe', '3.1(back)': 'fl-fr-lfe-bc', '5.0': 'fl-fr-fc-bl-br',
    '5.0(alsa)': 'fl-fr-bl-br-fc', '5.0(side)': 'fl-fr-fc-sl-sr', '4.1': 'fl-fr-fc-lfe-bc',
    '4.1(alsa)': 'fl-fr-bl-br-lfe', '5.1': 'fl-fr-fc-lfe-bl-br', '5.1(alsa)': 'fl-fr-bl-br-fc-lfe',
    '5.1(side)': 'fl-fr-fc-lfe-sl-sr', '6.0': 'fl-fr-fc-bc-sl-sr', '6.0(front)': 'fl-fr-flc-frc-sl-sr',
    'hexagonal': 'fl-fr-fc-bl-br-bc', '6.1': 'fl-fr-fc-lfe-bc-sl-sr', '6.1(back)': 'fl-fr-fc-lfe-bl-br-bc',
    '6.1(top)': 'fl-fr-fc-lfe-bl-br-tc', '6.1(front)': 'fl-fr-lfe-flc-frc-sl-sr', '7.0': 'fl-fr-fc-bl-br-sl-sr',
    '7.0(front)': 'fl-fr-fc-flc-frc-sl-sr', '7.0(rear)': 'fl-fr-fc-bl-br-sdl-sdr', '7.1': 'fl-fr-fc-lfe-bl-br-sl-sr',
    '7.1(alsa)': 'fl-fr-bl-br-fc-lfe-sl-sr', '7.1(wide)': 'fl-fr-fc-lfe-bl-br-flc-frc',
    '7.1(wide-side)': 'fl-fr-fc-lfe-flc-frc-sl-sr', '7.1(top)': 'fl-fr-fc-lfe-bl-br-tfl-tfr',
    '7.1(rear)': 'fl-fr-fc-lfe-bl-br-sdl-sdr', 'octagonal': 'fl-fr-fc-bl-br-bc-sl-sr',
    'cube': 'fl-fr-bl-br-tfl-tfr-tbl-tbr',
}
TOPS = ('tc', 'tfl', 'tfc', 'tfr', 'tbl', 'tbc', 'tbr', 'tsl', 'tsr')     # speakers above
SPEAKER_IDS = frozenset({'fl', 'fr', 'fc', 'lfe', 'bl', 'br', 'flc', 'frc', 'bc', 'sl', 'sr', 'dl', 'dr', 'wl', 'wr',
                         'sdl', 'sdr', 'lfe2', 'bfc', 'bfl', 'bfr', *TOPS})


class Format(NamedTuple):
    """A sound format a track can be written in: its name in the menu, mpv's encoder (--oac), the codec mpv reads
    back, the layouts it is written in (mpv's names, the order a choice between equals takes: each measured on the
    build, written by mpv and read back by FFmpeg speaker for speaker; test_file_tracks_mpv), its bit rates in
    kbit/s for up to two channels, up to 5.1 and more (None: without loss)."""
    label: str
    encoder: str
    codec: str
    layouts: tuple
    rates: tuple = None

    @property
    def most(self):
        """The most channels it holds."""
        return max(len(speakers(layout)) for layout in self.layouts)


DOLBY = ('mono', 'stereo', '2.1', '3.0', '3.0(back)', 'quad', 'quad(side)', '4.0', '3.1', '3.1(back)', '4.1', '5.0',
         '5.0(side)', '5.1', '5.1(side)')
MANY = (*DOLBY, '6.0', '6.0(front)', 'hexagonal', '6.1', '6.1(back)', '6.1(front)', '7.0', '7.0(front)', '7.1',
        '7.1(wide)', '7.1(wide-side)', 'octagonal')
SOUND = {
    'flac': Format('FLAC', 'flac', 'flac', (*MANY, 'fl-fr-lfe-sl-sr', 'fl-fr-lfe-bl-br')),
    'ac3': Format('Dolby Digital', 'ac3', 'ac3', DOLBY, (256, 640, 640)),
    'eac3': Format('Dolby Digital Plus', 'eac3', 'eac3', DOLBY, (256, 768, 768)),
    'aac': Format('AAC', 'aac', 'aac', tuple(layout for layout in MANY if layout != '3.1(back)'), (256, 512, 640)),
    # FFmpeg's encoder for the Opus audio codec (libopus) takes these alone, Vorbis' order; its 5.0 and 6.1 are
    # read back with their speakers moved
    'opus': Format(  # Opus audio (libopus)
        'Opus', 'libopus', 'opus',  # audio codec
        ('mono', 'stereo', '3.0', 'quad', '5.1', '7.1'), (192, 384, 512)),
}
# What a Matroska file holds as it is (FFmpeg's Matroska muxer), by mpv's codec names
MATROSKA_SOUND = frozenset({
    'aac', 'ac3', 'eac3', 'dts', 'truehd', 'mlp', 'flac', 'opus', 'vorbis', 'mp3', 'mp2', 'mp1', 'alac', 'tta',
    'wavpack', 'pcm_s16le', 'pcm_s24le', 'pcm_s32le', 'pcm_u8', 'pcm_s16be', 'pcm_s24be', 'pcm_s32be',
    'pcm_f32le', 'pcm_f64le'})
MATROSKA_SUBTITLES = frozenset({'subrip', 'ass', 'ssa', 'webvtt', 'hdmv_pgs_subtitle', 'dvd_subtitle',
                                'dvb_subtitle', 'hdmv_text_subtitle'})
TO_SRT = frozenset({'subrip', 'ass', 'ssa', 'webvtt', 'mov_text', 'text'})     # text FFmpeg writes as SRT
PICTURE_SUBTITLES = frozenset({'hdmv_pgs_subtitle', 'dvd_subtitle', 'dvb_subtitle', 'xsub'})
BY_FRAMES = frozenset({'microdvd'})     # subtitle files timed by frames, counted at the reader's rate
FONTS = frozenset({'ass', 'ssa'})       # tracks that draw with the source's attached fonts

JOINED = Reason('This video plays as parts joined together (an edition of parts, or a list of files), which only '
                'the player follows: a track taken from the file as it is would not match the picture.',
                'Not for joined parts')
FRAMES = Reason('This subtitle file times its lines by frames, which another program may count at another rate.',
                'Timed by frames')
PICTURES = Reason('These subtitles are pictures, and SRT holds text only.', 'Picture subtitles')
SOUND_FILE = Reason("A sound file added to the video is not copied: the player plays it on the video's start, "
                    'which a copy cannot read for that file.', 'Not from a sound file')


def not_in_matroska(name):
    return Reason(f'A Matroska file cannot hold {name} as it is.', 'Not in Matroska')


def not_to_srt(name):
    return Reason(f'{name} subtitles are not made into SRT here.', 'Not this format')


def _codec(track):
    return str(track.get('codec') or '').lower()


def channels(track):
    """The channels of a sound track as the video holds it (0 where mpv does not say)."""
    count = track.get('demux-channel-count')
    return count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 0


def speakers(layout):
    """The speakers of a layout by mpv's name of it (SPEAKERS), or of its speakers joined by '-'."""
    return tuple(SPEAKERS.get(layout, layout).split('-')) if layout else ()


def named(layout):
    """Whether mpv's name of a layout (demux-channels) says its speakers: one of SPEAKERS, or speakers joined by '-'.
    mpv names a sound track it has not decoded by its channels alone ('unknown8': a file's but its first, unless
    it plays one)."""
    return layout in SPEAKERS or bool(layout) and set(layout.split('-')) <= SPEAKER_IDS


def own_layout(track):
    """A sound track's layout as mpv names it (demux-channels), '' where it names no speakers (hear_command reads
    those of a track it has not decoded)."""
    layout = str(track.get('demux-channels') or '')
    return layout if named(layout) else ''


TWINS = {'sl': 'bl', 'sr': 'br', 'bl': 'sl', 'br': 'sr'}     # a pair of surround speakers, named side or back


def landed(own, written):
    """The speakers of layout `own` that keep their place in layout `written`, as mpv's mixer (FFmpeg's
    swresample) places them: in their own speaker, or a pair of surrounds in the other pair where `written` has
    that pair and `own` has not (one pair is the same pair, side or back); the others it mixes into those near."""
    have, there = speakers(own), set(speakers(written))
    return [name for name in have if name in there or (TWINS.get(name) in there and TWINS.get(name) not in have)]


def same_layout(one, other):
    """Whether layouts `one` and `other` are the same speakers (one pair of surrounds named side or back)."""
    return len(landed(one, other)) == len(speakers(one)) == len(speakers(other))


LFES = frozenset({'lfe', 'lfe2'})


def left_out(own, written):
    """The speakers of layout `own` that mpv's mixer (FFmpeg's swresample, as the player plays a track) leaves out
    of layout `written` altogether: an LFE where `written` has none (a second LFE goes into the LFE of one that has
    it). It mixes every other speaker into those near (measured on the build: test_file_tracks_mpv)."""
    return tuple(name for name in speakers(own) if name in LFES and not LFES & set(speakers(written)))


USUAL = ('7.1', '5.1', 'stereo', 'mono')        # the layouts a track can be written in besides its own (offered)
# The layout the player plays a track in at its Speaker layouts 7.1 surround and 5.1 surround (mpv's pick from
# local_audio.CHANNEL_VALUES), by the track's layout, measured on the build (test_file_tracks_mpv): PLAYS_STEREO as
# stereo at both, PLAYS_71 as 7.1 at 7.1 surround and as 5.1 at 5.1 surround, PLAYS_51 as 5.1 at both. At Stereo it
# plays every track as stereo. A layout of none of them (one with speakers a WAVE file cannot carry) is not measured.
PLAYS_STEREO = ('mono', 'stereo', '3.0(back)')
PLAYS_71 = ('6.0', '6.0(front)', '6.1', '6.1(front)', '7.0', '7.0(front)', '7.1', '7.1(wide-side)', 'octagonal',
            'fl-fr-fc-lfe-sl-sr-tfl-tfr', 'fl-fr-fc-lfe-sl-sr-tfl-tfr-tbl-tbr', 'fl-fr-fc-lfe-bl-br-sl-sr-tfl-tfr',
            'fl-fr-fc-lfe-bl-br-sl-sr-tfl-tfr-tbl-tbr')       # 5.1.2 and 5.1.4 with side surrounds, 7.1.2, 7.1.4
PLAYS_51 = ('2.1', '3.0', '3.1', '3.1(back)', '4.0', 'quad', 'quad(side)', '4.1', '4.1(alsa)', '5.0', '5.0(side)',
            'fl-fr-lfe-sl-sr', '5.1', '5.1(side)', 'hexagonal', '6.1(back)', '6.1(top)', '7.1(top)', '7.1(wide)', 'cube',
            'fl-fr-fc-lfe-bl-br-tfl-tfr-tbl-tbr')             # 7.1(top) is 5.1.2 with back surrounds; 5.1.4 so


def played(own, setup):
    """The layout the player plays a track of layout `own` in at its Speaker layout `setup` (one of USUAL; mono,
    which it offers none of, as mpv's --audio-channels=mono), None where it is not measured."""
    if setup in ('stereo', 'mono'):
        return setup
    have = frozenset(speakers(own))
    group = next((group for group in (PLAYS_STEREO, PLAYS_71, PLAYS_51)
                  if any(have == frozenset(speakers(name)) for name in group)), None)
    if group is None:
        return None
    return 'stereo' if group is PLAYS_STEREO else '7.1' if group is PLAYS_71 and setup == '7.1' else '5.1'


def offered(track):
    """The layouts the viewer can choose for sound track `track`: its own, and each of USUAL that is not its own
    and that the player plays it in at that Speaker layout (played); none where mpv names no speakers of it."""
    own = own_layout(track)
    return (own, *(usual for usual in USUAL if played(own, usual) == usual and not same_layout(own, usual))) \
        if own else ()


def layout(track, how, chosen=None):
    """mpv's layout of the track `track` written in format `how` (its sound-only run asks for it: --audio-channels):
    the viewer's `chosen` (a layout of USUAL; None: none), where it is offered and the format writes it
    (Format.layouts); else the track's own where the format writes it; else the format's that keeps most of its
    speakers in their places (landed), the closest to its channels first, then the format's order: one that holds
    each of them has silent channels added (the smallest such), any other has the rest mixed in by mpv; 'auto' (as
    mpv decodes it) where mpv names no speakers of it."""
    own, written = own_layout(track), SOUND[how].layouts
    if chosen in written and chosen in offered(track):
        return chosen
    if own in written or not own:
        return own or 'auto'
    count = len(speakers(own))
    return min(written, key=lambda layout: (-len(landed(own, layout)), abs(len(speakers(layout)) - count),
                                            written.index(layout)))


def layouts(track, how):
    """The layouts the viewer chooses between for `track` written in format `how`, most speakers first: those
    offered and the format's own pick (layout) where it is none of them (4.0 as 3.0); each with the choice it is
    (its name; None for the track's own and the format's own pick, which is the track's own where it writes it) and
    why the format does not write it (a Reason; None where it does). [(layout, choice, reason)]"""
    own, offers, pick, label = own_layout(track), offered(track), layout(track, how), SOUND[how].label
    names = sorted(dict.fromkeys((*offers, pick)), key=lambda name: -len(speakers(name)))
    return [(name, name if name in offers[1:] else None,
             None if name == pick or name in SOUND[how].layouts else
             Reason(f'The {label} encoder here does not write {layout_label(name)}.', f'Not in {label}'))
            for name in names]


def written_channels(track, how, chosen=None):
    """The channels the copy's track has: its layout's in format `how` (layout, with the viewer's `chosen`), else the
    track's own (kept as it is, or written as mpv decodes it)."""
    written = layout(track, how, chosen) if how in SOUND else 'auto'
    return channels(track) if written == 'auto' else len(speakers(written))


def layout_label(layout):
    """A layout in the viewer's words: mpv's name of it ('5.1', '7.1(wide)', 'hexagonal'; stereo and mono as the
    player's speaker layouts name them), else its speakers around, those for low frequencies and those above
    ('7.1.4')."""
    if layout in SPEAKERS:
        return {'mono': 'Mono', '1.0': 'Mono', 'stereo': 'Stereo', '2.0': 'Stereo', 'downmix': 'Stereo'}.get(
            layout, layout)
    names = speakers(layout)
    low = sum(name.startswith('lfe') for name in names)
    top = sum(name in TOPS for name in names)
    return f'{len(names) - low - top}.{low}' + (f'.{top}' if top else '')


def bitrate(how, count):
    """The format's bit rate in kbit/s for `count` channels, None for one without loss."""
    rates = SOUND[how].rates
    if not rates:
        return None
    return rates[0] if count <= 2 else rates[1] if count <= 6 else rates[2]


def keep_reason(track, joined):
    """Why `track` (an entry of mpv's track-list) cannot go into the file as it is, None where it can; `joined`:
    whether the video plays as parts joined together (mpv's current-demuxer is TIMELINE)."""
    from .local_media import codec_label
    codec = _codec(track)
    if track.get('type') == 'audio' and track.get('external'):
        return SOUND_FILE
    if joined and not track.get('external'):
        return JOINED
    if codec in BY_FRAMES:
        return FRAMES
    holds = MATROSKA_SOUND if track.get('type') == 'audio' else MATROSKA_SUBTITLES
    if codec not in holds:
        return not_in_matroska(codec_label(track) or codec or 'this track')
    return None


def srt_reason(track, joined):
    """Why a subtitle track cannot be written as SRT, None where it can."""
    from .local_media import codec_label
    codec = _codec(track)
    if codec in PICTURE_SUBTITLES:
        return PICTURES
    if joined and not track.get('external'):
        return JOINED
    if codec in BY_FRAMES:
        return FRAMES
    if codec not in TO_SRT:
        return not_to_srt(codec_label(track) or codec or 'These')
    return None


def default_how(track, joined):
    """What a track becomes where the viewer has not said: kept as it is; where it cannot be, a sound track FLAC,
    a subtitle track SRT, else left out."""
    if keep_reason(track, joined) is None:
        return KEEP
    if track.get('type') == 'audio':
        return OUT if track.get('external') else 'flac'
    return SRT if srt_reason(track, joined) is None else OUT


def refusal(track, how, joined):
    """Why `how` cannot be taken for `track` (a Reason), None where it can. A sound track whose speakers mpv names
    none of even as it plays it (heard: its demux-channels '') is written as mpv plays it, by no format that holds
    fewer channels: no mix is made of speakers not known."""
    if how == OUT:
        return None
    if how == KEEP:
        return keep_reason(track, joined)
    if track.get('type') == 'audio':
        if track.get('external'):
            return SOUND_FILE
        if how not in SOUND:
            return Reason(f'{how} is not a sound format of a copy.')
        label, most, count = SOUND[how].label, SOUND[how].most, channels(track)
        if track.get('demux-channels') == '' and count > most:
            return Reason(f'{label} holds {most} channels at most, and mpv does not name the speakers of these '
                          f'{count}: a copy mixes none it does not know.', f'{count} channels, not named')
        return None
    return srt_reason(track, joined) if how == SRT else Reason(f'{how} is not a subtitle format of a copy.')


def layout_note(track, how, chosen=None):
    """'5.1 from 2.1', 'Stereo from 5.1', 'Mono from stereo' where format `how` writes `track` in another layout than
    its own (layout, with the viewer's `chosen`), '' where it is the track's own."""
    own, written = own_layout(track), layout(track, how, chosen)
    if written == 'auto' or same_layout(own, written):
        return ''
    return f"{layout_label(written)} from {layout_label(own).lower() if own else f'{channels(track)} channels'}"


# ------------------------------------------------------------------ the plan of the file's tracks
class Track(NamedTuple):
    """A track of the file: its kind ('audio', 'sub'), mpv's id in the source, what it becomes (KEEP, SRT or a
    SOUND key), the file it is taken from and its stream there as ffmpeg names it (`select`; the piece's for a
    track written by mpv) and whether that is another file than the video, its language and title (a piece's: a
    track taken from its file keeps its own title), whether it is the default one (True, False; None: as its file
    has it), the flags mpv knows of it (FFmpeg's names: a piece's, which has none of its own), what mpv should read
    back of it (its codec and channels), its offset at the join (s), the layout its sound-only run asks for and
    whether it is the subtitle track drawn into the picture as well."""
    kind: str
    id: int
    how: str
    file: str
    select: str
    external: bool = False
    lang: str = ''
    title: str = ''
    default: bool = None
    flags: tuple = ()
    codec: str = ''
    channels: int = 0
    offset: float = 0.0
    layout: str = 'auto'
    drawn: bool = False


def stream(track):
    """ffmpeg's name of `track` (mpv's track-list entry) in its own file: its index there where mpv read the file
    through FFmpeg (ff-index), else its stream id (src-id: a Matroska track's number)."""
    index = track.get('ff-index')
    if isinstance(index, int) and not isinstance(index, bool) and index >= 0:
        return str(index)
    return f"i:{track.get('src-id')}"


# mpv's track flags and FFmpeg's names of them, for a piece written by mpv
FLAGS = (('forced', 'forced'), ('hearing-impaired', 'hearing_impaired'), ('visual-impaired', 'visual_impaired'))


def plan(tracks, chosen, source, joined, playing=None, delays=None, start=0.0, drawn=None, layouts=None):
    """The file's tracks after its picture, in order (sound, then subtitles, each in the video's order): `tracks`,
    mpv's track-list of the source as the planning player plays it, each sound track mpv writes with its speakers
    read (hear_command); `chosen`, {(kind, id): how} of the tracks the copy takes (a track not in it is left out);
    `layouts`, {id: the viewer's choice of layout} (layout: one of USUAL; none, the format's own pick);
    `source`, the video's path; `joined` as in keep_reason;
    `playing`, the sound track playing (the file's default sound track); `delays`, {kind: s} each kind's offset
    as the player plays it; `start`, the source's own start (mpv's demuxer-start-time), where the player's
    timeline starts: a track taken from the video's own file is moved back by it; `drawn`, the subtitle track
    drawn into the picture (mpv's id), None for none: then no subtitle track is the default one, and its own copy
    is not forced (a subtitle track is otherwise as its file has it). ValueError with the reason where a choice
    cannot be taken."""
    delays, out = delays or {}, []
    for kind in ('audio', 'sub'):
        for track in sorted((t for t in tracks if t.get('type') == kind), key=lambda t: t.get('id') or 0):
            how = chosen.get((kind, track.get('id')), OUT)
            if how == OUT:
                continue
            external, piece = bool(track.get('external')), how in SOUND
            asked = (layouts or {}).get(track.get('id')) if piece else None
            why = refusal(track, how, joined)
            if why is not None:
                raise ValueError(why)
            if asked is not None and asked not in offered(track):      # the menu could not offer it
                raise ValueError(f"sound track {track['id']} is not one the player plays in "
                                 f'{layout_label(asked)}, the layout chosen for it')
            if how == KEEP:
                codec = _codec(track)
            else:
                codec = SOUND[how].codec if kind == 'audio' else 'subrip'
            out.append(Track(
                kind, track['id'], how, str(track.get('external-filename') if external else source), stream(track),
                external, str(track.get('lang') or ''), str(track.get('title') or '') if piece else '',
                track.get('id') == playing if kind == 'audio' else (None if drawn is None else False),
                tuple(name for flag, name in FLAGS if track.get(flag)) if piece else (), codec,
                written_channels(track, how, asked) if kind == 'audio' else 0,
                round((delays.get(kind) or 0.0) - (0.0 if piece or external else start), 6),
                layout(track, how, asked) if piece else 'auto', kind == 'sub' and track.get('id') == drawn))
    return out


# ------------------------------------------------------------------ the commands
def ffmpeg_path(mpv):
    """The build's ffmpeg program, beside its mpv (it loads the build's own libraries)."""
    return Path(mpv).with_name('ffmpeg.exe')


def seconds(value):
    """A time as every command of a copy takes it: seconds to the microsecond (a recording's times run to tens of
    thousands of seconds)."""
    return f'{value:.6f}'


def sound_command(mpv, source, target, track, start, edition=None):
    """mpv's arguments that write the sound of `track` (a Track of plan's in a SOUND format) of `source` alone to
    `target` on the player's timeline, from the sound that plays with the picture's first one (`start`, the
    picture's first time there, less the track's offset, never before the source's start: playback with the
    picture plays none before it), in its layout (Track.layout), in edition `edition` (mpv's number, None: the
    video's own first), its rate converted as the player converts it (backend.RESAMPLER); its delay is the join's."""
    from .backend import RESAMPLER
    chosen = SOUND[track.how]
    rate = bitrate(track.how, track.channels)
    return [str(mpv), str(source), '--no-config', '--load-scripts=no', '--input-terminal=no', '--terminal=yes',
            *([] if edition is None else [f'--edition={edition}']), '--vid=no', '--sid=no', f'--aid={track.id}',
            f'--start={seconds(max(0.0, start - track.offset))}', f'--audio-channels={track.layout}', *RESAMPLER,
            *PIECE, f'--o={target}', f'--of={CONTAINER}', f'--oac={chosen.encoder}',
            *([f'--oacopts=b={rate}k'] if rate else [])]


def hear_command(mpv, source, track, edition=None):
    """A helper mpv that plays sound track `track` (mpv's id) of `source`, in edition `edition` (mpv's number, None:
    the video's own first), and prints the track list (read_back_command's, without the picture): mpv names a
    track's speakers once it decodes it, the others' by their channels alone."""
    return [*read_back_command(mpv, source)[:-1], '--vid=no', f'--aid={track}',
            *([] if edition is None else [f'--edition={edition}']), str(source)]


def heard(output, track):
    """The layout of sound track `track` (mpv's id) as hear_command's mpv names it, '' where it names no speakers."""
    found = _listed(output)
    name = next((str(t.get('demux-channels') or '') for t in found or () if isinstance(t, dict)
                 and t.get('type') == 'audio' and t.get('id') == track), '')
    return name if named(name) else ''


def join_command(ffmpeg, picture, pieces, tracks, start, target):
    """The build's ffmpeg program's arguments that put the file `target` together: the picture piece `picture`
    and each of `tracks` (plan's), a sound track written by mpv from its piece (`pieces`: {id: path}), a track
    kept as it is or made SRT from its own file, each moved by its offset, with the fonts the video file carries
    where a styled subtitle track of it is kept; everything copied as it is but SRT, each track's own flags but the
    default ones' (Track.default) and the drawn subtitle track's (neither default nor forced), no chapters (mpv
    writes none with the picture; a source's would be on its timeline, not the file's), the whole file moved back
    by `start` (its picture's first time, first_time), its progress on stdout."""
    args = [str(ffmpeg), '-hide_banner', '-nostdin', '-y', '-v', 'error', '-nostats', '-progress', 'pipe:1',
            '-copyts', '-i', str(picture)]
    maps, after, fonts = ['-map', '0:v:0'], ['-disposition:0', 'default'], None     # the picture: the default one
    for index, track in enumerate(tracks, start=1):
        piece = track.how in SOUND
        args += [*(['-itsoffset', seconds(track.offset)] if track.offset else []), '-i',
                 str(pieces[track.id]) if piece else track.file]
        maps += ['-map', f'{index}:a:0' if piece else f'{index}:{track.select}']
        if fonts is None and track.how == KEEP and track.codec in FONTS and not track.external:
            fonts = index
        # each input gives the file one track, after its picture: the input's number is the track's
        if track.how == SRT:
            after += [f'-c:{index}', 'srt']
        if track.lang:
            after += [f'-metadata:s:{index}', f'language={track.lang}']
        if piece:           # mpv's piece: the source track's title and flags, which it does not carry itself
            after += [f'-metadata:s:{index}', f'title={track.title}', f'-disposition:{index}',
                      '+'.join([*(['default'] if track.default else []), *track.flags]) or '0']
        elif track.drawn:                   # its own flags, but shown in the picture already
            after += [f'-disposition:{index}', '-default-forced']
        elif track.default is not None:     # its own flags, the default one as the viewer plays it
            after += [f'-disposition:{index}', ('+' if track.default else '-') + 'default']
    if fonts is not None:
        maps += ['-map', f'{fonts}:t?']
    return [*args, *maps, '-map_chapters', '-1', '-c', 'copy', *after,
            *(['-output_ts_offset', seconds(-start)] if start else []), '-f', CONTAINER, str(target)]


def first_time_command(ffmpeg, path):
    """The build's ffmpeg program's arguments that print the first packet of a file's picture with its time."""
    return [str(ffmpeg), '-hide_banner', '-nostdin', '-v', 'error', '-copyts', '-i', str(path), '-map', '0:v:0',
            '-c', 'copy', '-frames:v', '1', '-f', 'framemd5', '-']


def first_time(output):
    """The time of the first packet first_time_command printed (FFmpeg's framemd5: its time base, then a line
    `stream, dts, pts, duration, size, hash` a packet), s; None where it printed none."""
    base = None
    for line in output.splitlines():
        if line.startswith('#tb 0:'):
            num, den = line.split(':', 1)[1].strip().split('/')
            base = int(num) / int(den)
        elif line.strip() and not line.startswith('#') and base:
            parts = [part.strip() for part in line.split(',')]
            try:
                return int(parts[2]) * base
            except (IndexError, ValueError):
                return None
    return None


# ------------------------------------------------------------------ the file read back
READ_BACK = 'COPYTRACKS ${=track-list}\nCOPYLENGTH ${=duration}'


def read_back_command(mpv, path):
    """A helper mpv that reads a written file (no window, no sound, no GPU) and prints its tracks and length."""
    return [str(mpv), '--no-config', '--load-scripts=no', '--vo=null', '--ao=null', '--hwdec=no', '--frames=1',
            '--msg-level=all=no,term-msg=info', f'--term-playing-msg={READ_BACK}', str(path)]


def _listed(output):
    """The track list read_back_command's mpv printed (mpv's track-list), None where it printed none."""
    import json
    line = next((line for line in output.splitlines() if line.startswith('COPYTRACKS ')), None)
    try:
        found = json.loads(line[len('COPYTRACKS '):]) if line else None
    except ValueError:
        return None
    return found if isinstance(found, list) else None


def read_back(output):
    """([(kind, codec, language, channels, layout)] of the file's tracks in order, its length or None) from what
    read_back_command printed; None where it printed no track list."""
    found, length = _listed(output), None
    for line in output.splitlines():
        if line.startswith('COPYLENGTH '):
            try:
                length = float(line.split()[1])
            except (IndexError, ValueError):
                length = None
    if found is None:
        return None
    return [(t.get('type'), _codec(t), str(t.get('lang') or ''), channels(t), str(t.get('demux-channels') or ''))
            for t in found if isinstance(t, dict)], length


def planned(tracks, video='hevc'):
    """What mpv should read back of a file with `tracks`: its video, then each track."""
    return [('video', video, '', 0), *((t.kind, t.codec, t.lang, t.channels) for t in tracks)]


def check(want, found, picture_length, length):
    """'' where the file read back (`found`, its `length`) is the plan (`want`, planned's) with its picture's
    length (`picture_length`, the picture piece's), else the difference in words."""
    from .subtitles import language
    if len(found) != len(want):
        return f'it holds {len(found)} tracks, not the {len(want)} planned'
    for number, (one, other) in enumerate(zip(want, found)):
        kind, codec, lang, count = one
        if (other[0], other[1]) != (kind, codec):
            return f'its track {number + 1} is {other[1] or "unknown"} {other[0]}, not {codec} {kind}'
        if lang and language(other[2]) != language(lang):
            return f'its track {number + 1} is in {other[2] or "no language"}, not {lang}'
        if kind == 'audio' and count and other[3] != count:
            return f'its track {number + 1} has {other[3]} channels, not {count}'
    if picture_length and (length is None or length < picture_length - 0.1):
        return f"it is {length or 0:.3f} s long, shorter than its picture's {picture_length:.3f} s"
    return ''


def layout_read(track, found):
    """'' where a sound track mpv wrote alone (`track`, plan's), read back (`found`, read_back's tracks of its
    piece), is in the layout planned (one pair of surrounds named side or back), else what it is in words. mpv names
    the speakers of a track it decodes, a piece's one; a file's other sound tracks it names by their channels."""
    held = next((t[4] for t in found if t[0] == 'audio'), '')
    if track.layout == 'auto' or same_layout(track.layout, held):
        return ''
    return f"it is {layout_label(held) if named(held) else 'of speakers not named'}, not {layout_label(track.layout)}"


PROGRESS = re.compile(r'^out_time_us=(\d+)$')
