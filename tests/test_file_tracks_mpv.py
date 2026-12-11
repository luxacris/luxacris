# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A processed copy's tracks with the player's real mpv and the build's ffmpeg program: every sound format
written and read back, each layout speaker for speaker, tracks kept as they are (their packets), subtitle tracks
kept, made SRT and drawn into the picture, the sound offset, a source that does not start at 0 (a recording's far
on its clock, one whose first picture is before 0), sound before the picture that the offset brings after it, a
sound track that starts late, an edition of parts, and what a failed or cancelled copy leaves. Run with
LUXACRIS_INTEGRATION=1 on Windows.

The times are measured against today's copy written in one run (file_copy.command with its sound track), the
copy the player wrote before its tracks were written in pieces: the sound of a short tone burst at known times,
decoded by the build's ffmpeg on the file's own timeline, to within a millisecond. Nothing here has a window on
the desktop (the output renders without one; the helper mpv has none)."""
import json
import math
import os
from pathlib import Path
import struct

import pytest

from luxacris import config as C, display_output as D, file_copy as F, file_copy_job as J, file_tracks as T
from local_fixtures import write_y4m
from test_file_copy_mpv import FLAGS, mpv, read, run
from test_local_integration import Player, app  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')]

RATE = 48000
BURSTS = (0.5, 1.0, 1.5)            # s: a 20 ms tone burst in every channel
SIZE = (320, 180)
MS = 0.001
SRT_TEXT = '1\n00:00:00,500 --> 00:00:01,200\nFirst line\n\n2\n00:00:01,400 --> 00:00:01,900\nSecond line\n'


def ffmpeg():
    program = Path(mpv()).with_name('ffmpeg.exe')
    if not program.is_file():
        pytest.skip("the player's mpv build has no ffmpeg program (INSTALLER.md)")
    return str(program)


def write_bursts(path, seconds=2, channels=2, times=BURSTS):
    """A WAV of silence with a 1 kHz tone burst of 20 ms (a Hann window) at each of `times`, in every channel;
    more than two channels with WAVE_FORMAT_EXTENSIBLE's standard masks (5.1, 7.1)."""
    frames = [0] * int(seconds * RATE)
    length = int(0.02 * RATE)
    for at in times:
        start = int(at * RATE) - length // 2
        for n in range(length):
            window = 0.5 - 0.5 * math.cos(2 * math.pi * n / (length - 1))
            frames[start + n] = int(16000 * window * math.sin(2 * math.pi * 1000 * n / RATE))
    samples = b''.join(struct.pack('<h', value) * channels for value in frames)
    block = channels * 2
    if channels <= 2:
        fmt = struct.pack('<HHIIHH', 1, channels, RATE, RATE * block, block, 16)
    else:
        mask = {6: 0x3F, 8: 0x63F, 12: 0x2D63F}[channels]       # 5.1 and 7.1 with back channels, 7.1.4
        fmt = struct.pack('<HHIIHHHHI', 0xFFFE, channels, RATE, RATE * block, block, 16, 22, 16, mask) + \
            bytes.fromhex('0100000000001000800000aa00389b71')
    path = Path(path)
    path.write_bytes(b'RIFF' + struct.pack('<I', 4 + 8 + len(fmt) + 8 + len(samples)) + b'WAVE' + b'fmt '
                     + struct.pack('<I', len(fmt)) + fmt + b'data' + struct.pack('<I', len(samples)) + samples)
    return path


def make_source(folder, name='source', seconds=2, sounds=(2,), subtitles=(), late=0.0, start=0.0, times=BURSTS,
                codec='flac', flags=()):
    """A 24 fps clip with a sound track of bursts at `times` for each of `sounds` (its channels, in `codec`) and
    the subtitle files `subtitles` (as their own tracks, ASS as ASS), with FFmpeg's `flags` (-disposition
    arguments); its sound `late` s after its picture, the whole of it from `start` s."""
    folder = Path(folder)
    video = write_y4m(folder / f'{name}.y4m', seconds=seconds, fps=24, width=SIZE[0], height=SIZE[1])
    picture = folder / f'{name}-picture.mkv'
    made = run([mpv(), '--no-config', '--msg-level=all=error', str(video), f'--o={picture}', '--of=matroska',
                '--ovc=ffv1'])
    assert made.returncode == 0, made.stderr
    inputs, maps = ['-i', str(picture)], ['-map', '0:v']
    for index, channels in enumerate(sounds, start=1):
        wav = write_bursts(folder / f'{name}-{index}.wav', seconds, channels, times)
        inputs += [*(['-itsoffset', f'{late:g}'] if late else []), '-i', str(wav)]
        maps += ['-map', f'{index}:a']
    for index, text in enumerate(subtitles, start=1 + len(sounds)):
        inputs += ['-i', str(text)]
        maps += ['-map', f'{index}:s']
    path = folder / f'{name}.mkv'
    made = run([ffmpeg(), '-v', 'error', '-y', *inputs, *maps, '-c:v', 'copy', '-c:a', codec, '-c:s', 'copy', *flags,
                *(['-output_ts_offset', T.seconds(start)] if start else []), str(path)])
    assert made.returncode == 0, made.stderr
    return path


def subtitle_files(folder):
    srt = Path(folder) / 'text.srt'
    srt.write_text(SRT_TEXT, encoding='utf-8')
    ass = Path(folder) / 'styled.ass'
    ass.write_text('[Script Info]\nScriptType: v4.00+\nPlayResX: 320\nPlayResY: 180\n\n[V4+ Styles]\n'
                   'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, '
                   'Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, '
                   'Alignment, MarginL, MarginR, MarginV, Encoding\n'
                   'Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,'
                   '2,10,10,10,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, '
                   'Effect, Text\nDialogue: 0,0:00:00.60,0:00:01.30,Default,,0,0,0,,Styled line\n', encoding='utf-8')
    return srt, ass


def track_list(path, *more):
    """mpv's track-list of a file, as the helper mpv reads it (file_tracks.read_back_command), with mpv's `more`
    arguments (a subtitle file added: --sub-file=...)."""
    out = run([*T.read_back_command(mpv(), path)[:-1], *more, str(path)]).stdout
    line = next(line for line in out.splitlines() if line.startswith('COPYTRACKS '))
    return json.loads(line[len('COPYTRACKS '):])


def start_of(path):
    """The source's own start on its timeline, as mpv reads it (demuxer-start-time; the planning player asks
    it too)."""
    out = run([mpv(), '--no-config', '--vo=null', '--ao=null', '--frames=1', '--msg-level=all=no,term-msg=info',
               '--term-playing-msg=START ${=demuxer-start-time}', str(path)]).stdout
    return float(next(line for line in out.splitlines() if line.startswith('START ')).split()[1])


def dispositions(path):
    """Each stream's flags as the build's ffmpeg names them for a file ('default', 'comment', ...)."""
    import re
    text = run([ffmpeg(), '-hide_banner', '-i', str(path)]).stderr
    return [set(re.findall(r'\((default|forced|comment|hearing impaired|visual impaired|dub|original)\)', line))
            for line in text.splitlines() if re.match(r'\s+Stream #0:\d+', line)]


def packets(path, select):
    """[(pts s, duration s, size, md5)] of a stream's packets as the build's ffmpeg reads them, on the file's own
    timeline."""
    made = run([ffmpeg(), '-v', 'error', '-copyts', '-i', str(path), '-map', select, '-c', 'copy', '-f', 'framemd5',
                '-'])
    assert made.returncode == 0, made.stderr
    base, out = None, []
    for line in made.stdout.splitlines():
        if line.startswith('#tb'):
            num, den = line.split(':', 1)[1].strip().split('/')
            base = int(num) / int(den)
        elif line and not line.startswith('#'):
            parts = [p.strip() for p in line.split(',')]
            out.append((round(int(parts[2]) * base, 6), round(int(parts[3]) * base, 6), int(parts[4]), parts[5]))
    return out


def bursts(path, select, shift=0.0):
    """The times of the tone bursts in a sound track, decoded on the file's own timeline (the stream's start
    padded with silence from 0): each burst's energy centroid within 120 ms of where it is looked for (BURSTS
    moved by `shift`), s; None for one not found there."""
    made = subprocess_run([ffmpeg(), '-v', 'error', '-copyts', '-i', str(path), '-map', select,
                           '-af', 'aresample=async=1:first_pts=0', '-ac', '1', '-ar', str(RATE), '-f', 's16le', '-'])
    samples = struct.unpack(f'<{len(made) // 2}h', made[:len(made) // 2 * 2])
    found = []
    for at in BURSTS:
        lo = max(0, int((at + shift - 0.12) * RATE))
        energy = [samples[n] ** 2 for n in range(lo, min(len(samples), int((at + shift + 0.12) * RATE)))]
        total = sum(energy)
        found.append((lo + sum(n * e for n, e in enumerate(energy)) / total) / RATE if total else None)
    return found


def subprocess_run(arguments):
    import subprocess
    made = subprocess.run(arguments, capture_output=True, timeout=300, creationflags=FLAGS, stdin=subprocess.DEVNULL)
    assert made.returncode == 0, made.stderr[-1000:]
    return made.stdout


def one_run(source, target, track=1, delay=0.0, edition=None):
    """Today's copy in one run: the picture and the playing sound track as FLAC (file_copy.command)."""
    plan = F.Plan({**F.SET, **F.SDR_FORM, **({F.DELAY: delay} if delay else {})}, 0.0, '')
    made = run(F.command(mpv(), source, target, plan, SIZE, 'x265', track=track, edition=edition))
    assert made.returncode == 0, made.stdout[-1500:]
    return target


def copy(source, target, chosen, delay=0.0, sub_delay=0.0, edition=None, joined=False, playing=1, drawn=None,
         stop=None, files=(), layouts=None):
    """The copy written in pieces and put together (file_copy_job.write), with the tracks `chosen` ({(kind, id):
    how}) as the planning player would plan them (the subtitle track `drawn` mpv's options draw: {'sid': id, ...};
    `layouts`, {id: layout} a sound track is asked for instead of its plan's), the subtitle files `files` added to
    the video; its part given the name. -> the Reading written."""
    plan = F.Plan({**F.SET, **F.SDR_FORM, **({F.DELAY: delay} if delay else {}), **(drawn or {})}, 0.0, '')
    tracks = track_list(source, *(f'--sub-file={file}' for file in files))
    # each sound track written in a format with its speakers as mpv plays it, as the copy's planning reads them
    tracks = [J.hear(mpv(), source, track, edition) if chosen.get((track.get('type'), track.get('id'))) in T.SOUND
              else track for track in tracks]
    planned = T.plan(tracks, chosen, str(source), joined, playing, {'audio': delay, 'sub': sub_delay},
                     start_of(source), (drawn or {}).get('sid'))
    planned = [t._replace(layout=(layouts or {}).get(t.id, t.layout)) if t.kind == 'audio' else t for t in planned]
    reading = J.Reading(plan, SIZE, edition, planned)
    job = {'source': str(source), 'target': str(target), 'encoder': 'x265', 'rate': None, 'kind': 'sdr'}
    folder = Path(target).with_name(Path(target).stem + '-job')
    folder.mkdir(exist_ok=True)
    made = J.claim(folder, target)
    try:
        J.write(mpv(), job, reading, SIZE, Path(target).with_name('mpv.log'), stop)
        J.Stop(None).commit(J.part_file(target), target)
    finally:
        J.unmake(made)
    assert not J.part_file(target).exists()
    return reading


def after_picture(path, select, shift=0.0):
    """The bursts of a sound track as bursts finds them, measured from the file's first picture (the join moves
    the whole file on where a track starts before it)."""
    picture = packets(path, '0:v')[0][0]
    return [None if at is None else at - picture for at in bursts(path, select, shift + picture)]


def close(found, wanted, what):
    assert all(a is not None and b is not None and abs(a - b) <= MS for a, b in zip(found, wanted)), (what, found, wanted)


@pytest.mark.parametrize('how', ['flac', 'ac3', 'eac3', 'aac', 'opus'])
def test_each_sound_format_is_written_with_its_channels_at_the_one_run_copys_times(tmp_path, how):
    """A 5.1 track and a 7.1 one in each format: read back as planned (format, channels: 7.1 mixed to 5.1 by
    mpv where the format holds 5.1 at most), each burst within a millisecond of the one-run copy's."""
    source = make_source(tmp_path, sounds=(6, 8))
    one = one_run(source, tmp_path / 'one.mkv', track=1)
    target = tmp_path / 'copy.mkv'
    reading = copy(source, target, {('audio', 1): how, ('audio', 2): how})
    most, codec = T.SOUND[how].most, T.SOUND[how].codec
    assert [(t.codec, t.channels) for t in reading.tracks] == [(codec, 6), (codec, min(8, most))]
    found = track_list(target)
    assert [(t['type'], t['codec'], t.get('demux-channel-count')) for t in found] == [
        ('video', 'hevc', None), ('audio', codec, 6), ('audio', codec, min(8, most))]
    assert [t.get('default') for t in found[1:]] == [True, False]       # the playing track is the default one
    wanted = bursts(one, '0:a:0')
    close(wanted, BURSTS, 'the one-run copy')
    close(bursts(target, '0:a:0'), wanted, how)
    close(bursts(target, '0:a:1'), wanted, f'{how} from 7.1')
    assert packets(target, '0:v')[0][0] == packets(one, '0:v')[0][0]          # the picture's times are the one run's
    assert len(packets(target, '0:v')) == len(packets(one, '0:v'))


def test_a_track_kept_as_it_is_has_the_sources_packets_and_the_one_run_copys_times(tmp_path):
    source = make_source(tmp_path, sounds=(6,))
    one = one_run(source, tmp_path / 'one.mkv')
    target = tmp_path / 'copy.mkv'
    copy(source, target, {('audio', 1): 'keep'})
    kept, own = packets(target, '0:a:0'), packets(source, '0:a:0')
    assert [p[2:] for p in kept] == [p[2:] for p in own] and [p[:2] for p in kept] == [p[:2] for p in own]
    close(bursts(target, '0:a:0'), bursts(one, '0:a:0'), 'kept')


@pytest.mark.parametrize('case', ['shifted', 'far', 'late'])
def test_a_source_that_starts_late_or_whose_sound_starts_late_keeps_its_times(tmp_path, case):
    """A source whose whole timeline starts at 10 s, one from 72,000.285 s (a recording's clock: every time a
    command takes is written to the microsecond), and one whose sound starts 0.3 s after its picture: kept and
    written as FLAC, each with the one-run copy's times (the source's start taken off once, for the whole file)."""
    source = make_source(tmp_path, sounds=(2, 2), **{'shifted': {'start': 10.0}, 'far': {'start': 72000.285334},
                                                     'late': {'late': 0.3}}[case])
    one = one_run(source, tmp_path / 'one.mkv', track=1)
    target = tmp_path / 'copy.mkv'
    copy(source, target, {('audio', 1): 'keep', ('audio', 2): 'flac'})
    late = 0.3 if case == 'late' else 0.0
    wanted = bursts(one, '0:a:0', late)
    close(wanted, [at + late for at in BURSTS], 'the one-run copy')
    close(bursts(target, '0:a:0', late), wanted, f'{case}: kept')
    close(bursts(target, '0:a:1', late), wanted, f'{case}: FLAC')
    assert packets(target, '0:v')[0][0] == packets(one, '0:v')[0][0] == 0.0
    assert [p[2:] for p in packets(target, '0:a:0')] == [p[2:] for p in packets(source, '0:a:0')]


@pytest.mark.parametrize('delay', [0.25, -0.2])
def test_the_films_sound_offset_moves_a_kept_track_and_a_written_one_as_the_one_run_copy(tmp_path, delay):
    source = make_source(tmp_path, sounds=(2, 2))
    one = one_run(source, tmp_path / 'one.mkv', delay=delay)
    target = tmp_path / 'copy.mkv'
    copy(source, target, {('audio', 1): 'keep', ('audio', 2): 'ac3'}, delay=delay)
    wanted = bursts(one, '0:a:0', delay)
    close(wanted, [at + delay for at in BURSTS], 'the one-run copy')
    picture = packets(target, '0:v')[0][0] - packets(one, '0:v')[0][0]       # 0, or the whole file moved alike
    close([t - picture for t in bursts(target, '0:a:0', delay + picture)], wanted, 'kept')
    close([t - picture for t in bursts(target, '0:a:1', delay + picture)], wanted, 'Dolby Digital')


def test_two_sound_and_two_subtitle_tracks_with_one_of_each_left_out(tmp_path):
    srt, ass = subtitle_files(tmp_path)
    source = make_source(tmp_path, sounds=(2, 6), subtitles=(srt, ass))
    target = tmp_path / 'copy.mkv'
    copy(source, target, {('audio', 2): 'keep', ('sub', 2): 'keep'}, playing=2)
    assert [(t['type'], t['codec'], t.get('demux-channel-count')) for t in track_list(target)] == [
        ('video', 'hevc', None), ('audio', 'flac', 6), ('sub', 'ass', None)]


def test_a_subtitle_track_kept_and_one_made_srt_have_the_players_times(tmp_path):
    """Kept: its packets as they are, moved by the subtitle delay; made SRT: each line at its time."""
    srt, ass = subtitle_files(tmp_path)
    source = make_source(tmp_path, sounds=(2,), subtitles=(srt, ass))
    target = tmp_path / 'copy.mkv'
    copy(source, target, {('audio', 1): 'keep', ('sub', 1): 'keep', ('sub', 2): 'srt'}, sub_delay=0.2)
    assert [(t['type'], t['codec']) for t in track_list(target)] == [
        ('video', 'hevc'), ('audio', 'flac'), ('sub', 'subrip'), ('sub', 'subrip')]
    kept, own = packets(target, '0:s:0'), packets(source, '0:s:0')
    assert [p[2:] for p in kept] == [p[2:] for p in own]
    close([p[0] for p in kept], [p[0] + 0.2 for p in own], 'kept')
    close([p[1] for p in kept], [p[1] for p in own], 'kept: durations')
    made, styled = packets(target, '0:s:1'), packets(source, '0:s:1')
    close([p[0] for p in made], [p[0] + 0.2 for p in styled], 'SRT')
    close([p[1] for p in made], [p[1] for p in styled], 'SRT: durations')


def luma_frames(path):
    """Each picture of a file's video, its luma at SIZE (bytes), decoded by the build's ffmpeg."""
    made = subprocess_run([ffmpeg(), '-v', 'error', '-i', str(path), '-map', '0:v:0', '-f', 'rawvideo',
                           '-pix_fmt', 'gray', '-'])
    frame = SIZE[0] * SIZE[1]
    return [made[n:n + frame] for n in range(0, len(made) - frame + 1, frame)]


def test_a_subtitle_track_drawn_into_the_picture_changes_it_where_its_lines_stand_only(tmp_path):
    """The output draws the track the set selects, as the player shows it: against the same picture without it,
    both written without loss, the pictures differ while a line shows, in the lower part where it stands, and in
    no picture where none shows."""
    srt, _ = subtitle_files(tmp_path)
    source = make_source(tmp_path, sounds=(2,), subtitles=(srt,))
    pictures = {}
    for drawn in (None, 1):
        plan = F.Plan({**F.SET, **F.SDR_FORM, **({'sid': drawn, 'sub-auto': 'no'} if drawn else {})}, 0.0, '')
        out = tmp_path / f'drawn-{drawn}.mkv'
        line = F.command(mpv(), source, out, plan, SIZE, 'x265', None)
        line[line.index(f"--ovcopts={F.ENCODERS['x265'].options}")] = '--ovcopts=x265-params=lossless=1'
        made = run([*line, *T.PIECE])
        assert made.returncode == 0, made.stdout[-1500:]
        pictures[drawn] = luma_frames(out)
    plain, drawn = pictures[None], pictures[1]
    assert len(plain) == len(drawn) == 48
    lines = ((0.5, 1.2), (1.4, 1.9))
    for number, (one, other) in enumerate(zip(plain, drawn)):
        start, end = number / 24, (number + 1) / 24
        differ = [n // SIZE[0] for n in range(len(one)) if one[n] != other[n]]
        if any(a + 0.05 <= start and end <= b - 0.05 for a, b in lines):        # a line shows all along
            assert differ and min(differ) >= SIZE[1] // 2, number
        elif not any(a - 0.05 < end and start < b + 0.05 for a, b in lines):    # none shows
            assert not differ, number


def test_a_subtitle_file_of_a_source_that_starts_late_has_the_videos_own_times(tmp_path):
    """A source whose timeline starts at 10 s (a recording) with the same lines in it and in a file beside it:
    kept, made SRT and drawn, the file's lines are where the video's own are (mpv plays a subtitle file on the
    playback's time, the player's timeline, which starts at the source's start: every piece's)."""
    srt, ass = subtitle_files(tmp_path)
    source = make_source(tmp_path, sounds=(2,), subtitles=(srt, ass), start=10.0)
    assert start_of(source) == 10.0
    target = tmp_path / 'copy.mkv'
    # the video's own SRT and ASS tracks (ids 1 and 2), the SRT file kept (3), the ASS file made SRT (4)
    copy(source, target, {('audio', 1): 'keep', ('sub', 1): 'keep', ('sub', 2): 'srt', ('sub', 3): 'keep',
                          ('sub', 4): 'srt'}, files=(srt, ass))
    own, made, kept, converted = (packets(target, f'0:s:{n}') for n in range(4))
    assert [p[:2] for p in kept] == [p[:2] for p in own] and [p[:2] for p in converted] == [p[:2] for p in made]
    assert own[0][0] == 0.5 and packets(target, '0:v')[0][0] == 0.0          # against the picture's start
    # drawn: the file's track in the picture where the video's own track stands, written without loss
    pictures = {}
    for name, drawn in (('none', None), ('own', 1), ('file', 3)):
        files = [str(srt)] if drawn == 3 else []
        plan = F.file_options({}, C.ShaderChain([], []), F.Video(24.0, 'sdr'), D.DisplaySetup(), 'off', SIZE,
                              drawn=drawn, subtitle_files=files)
        out = tmp_path / f'drawn-{name}.mkv'
        line = F.command(mpv(), source, out, plan, SIZE, 'x265', None)
        line[line.index(f"--ovcopts={F.ENCODERS['x265'].options}")] = '--ovcopts=x265-params=lossless=1'
        made = run([*line, *T.PIECE])
        assert made.returncode == 0, made.stdout[-1500:]
        pictures[name] = luma_frames(out)
    assert pictures['file'] == pictures['own'] != pictures['none']


def test_each_format_writes_a_dolby_digital_51_track_and_flac_holds_a_twelve_channel_one(tmp_path):
    """A Dolby Digital 5.1 track decodes as 5.1(side), which FFmpeg's libopus refuses unless mpv gives it the
    standard 5.1: every format writes it, at the one-run copy's times; FLAC holds 8 of a 7.1.4 track's 12."""
    source = make_source(tmp_path, sounds=(6,), codec='ac3')
    assert track_list(source)[1]['demux-channels'] == '5.1(side)'
    one = one_run(source, tmp_path / 'one.mkv')
    wanted = bursts(one, '0:a:0')
    for how in T.SOUND:
        target = tmp_path / f'{how}.mkv'
        copy(source, target, {('audio', 1): how})
        found = track_list(target)[1]
        assert (found['codec'], found['demux-channel-count']) == (T.SOUND[how].codec, 6), how
        close(bursts(target, '0:a:0'), wanted, how)
    # (WavPack carries its speakers; PCM in Matroska its channels alone, which no format writes as they are)
    twelve = make_source(tmp_path, name='twelve', sounds=(12,), codec='wavpack')
    target = tmp_path / 'twelve-flac.mkv'
    copy(twelve, target, {('audio', 1): 'flac'})
    assert (track_list(target)[1]['codec'], track_list(target)[1]['demux-channel-count']) == ('flac', 8)


# speakers in WAVE_FORMAT_EXTENSIBLE's order (mpv's speaker ids, file_tracks.SPEAKERS, are the same)
WAVE = ('fl', 'fr', 'fc', 'lfe', 'bl', 'br', 'flc', 'frc', 'bc', 'sl', 'sr', 'tc', 'tfl', 'tfc', 'tfr', 'tbl', 'tbc',
        'tbr')
SPACING = 0.2           # s between two speakers' bursts


def write_speakers(path, layout):
    """A WAV of `layout` (file_tracks.speakers) with one burst a speaker at its own time, speaker n in WAVE's order
    at 0.2 (n + 1) s: the LFE's at 70 Hz for 120 ms (the Dolby encoders low-pass it), the others' at 1 kHz for
    20 ms. -> its speakers in order."""
    names = sorted(T.speakers(layout), key=WAVE.index)
    columns = []
    for n, name in enumerate(names):
        frames = [0] * int(SPACING * (len(names) + 2) * RATE)
        freq, length = (70, int(0.12 * RATE)) if name == 'lfe' else (1000, int(0.02 * RATE))
        start = int(SPACING * (n + 1) * RATE) - length // 2
        for k in range(length):
            window = 0.5 - 0.5 * math.cos(2 * math.pi * k / (length - 1))
            frames[start + k] = int(16000 * window * math.sin(2 * math.pi * freq * k / RATE))
        columns.append(frames)
    samples = b''.join(struct.pack(f'<{len(names)}h', *row) for row in zip(*columns))
    block = len(names) * 2
    fmt = struct.pack('<HHIIHHHHI', 0xFFFE, len(names), RATE, RATE * block, block, 16, 22, 16,
                      sum(1 << WAVE.index(name) for name in names)) + bytes.fromhex('0100000000001000800000aa00389b71')
    Path(path).write_bytes(b'RIFF' + struct.pack('<I', 4 + 8 + len(fmt) + 8 + len(samples)) + b'WAVE' + b'fmt '
                           + struct.pack('<I', len(fmt)) + fmt + b'data' + struct.pack('<I', len(samples)) + samples)
    return names


def read_speakers(path):
    """A file's sound track as the build's ffmpeg decodes it, written to a WAV: (its speakers in order, by the mask
    FFmpeg writes; each one's samples)."""
    wav = Path(path).with_suffix('.back.wav')
    made = run([ffmpeg(), '-v', 'error', '-y', '-i', str(path), '-map', '0:a:0', '-c:a', 'pcm_s16le', str(wav)])
    assert made.returncode == 0, made.stderr
    data, at, chunks = wav.read_bytes(), 12, {}
    while at < len(data):
        size = struct.unpack('<I', data[at + 4:at + 8])[0]
        chunks[data[at:at + 4]] = data[at + 8:at + 8 + size]
        at += 8 + size + (size & 1)
    tag, count = struct.unpack('<HH', chunks[b'fmt '][:4])
    if tag == 0xFFFE:
        mask = struct.unpack('<I', chunks[b'fmt '][20:24])[0]
        names = [name for n, name in enumerate(WAVE) if mask >> n & 1]
    else:
        names = {1: ['fc'], 2: ['fl', 'fr']}[count]
    values = struct.unpack(f'<{len(chunks[b"data"]) // 2}h', chunks[b'data'][:len(chunks[b'data']) // 2 * 2])
    return names, [values[n::count] for n in range(count)]


def energies(samples, count):
    """Each burst's energy in a channel, by its speaker's slot (0.09 s each side of its time)."""
    return [sum(v * v for v in samples[max(0, int((SPACING * (n + 1) - 0.09) * RATE)):
                                       int((SPACING * (n + 1) + 0.09) * RATE)]) for n in range(count)]


def places(names):
    """Each speaker's place: a layout's one pair of surround speakers, side or back, as the back pair (a decoder
    names that pair either way)."""
    both = {'sl', 'bl'} <= set(names) or {'sr', 'br'} <= set(names)
    return {name: name if both else {'sl': 'bl', 'sr': 'br'}.get(name, name) for name in names}


def landing(names, written):
    """Where each speaker of `names` lands in the layout `written` (mpv's mixer, FFmpeg's swresample): in its own
    speaker, else a pair of surrounds in the other pair where `written` has that and `names` has not; None: mixed
    into others."""
    twin = {'sl': 'bl', 'sr': 'br', 'bl': 'sl', 'br': 'sr'}
    return {name: name if name in written else twin.get(name) if twin.get(name) in written and
            twin.get(name) not in names else None for name in names}


LAYOUTS = sorted({*(layout for fmt in T.SOUND.values() for layout in fmt.layouts), '5.0', '6.1', '6.0', 'hexagonal',
                  '7.1(wide)', 'fl-fr-fc-lfe-bl-br-sl-sr-tfl-tfr-tbl-tbr'})


def test_each_format_writes_each_layout_speaker_for_speaker_or_in_the_layout_its_row_says(tmp_path):
    """One burst a speaker at its own time, each layout a format writes and some it does not, each format, read
    back by FFmpeg's decoder channel by channel: the layout planned is the one read back; a layout the format
    writes, and one held by a larger (silent channels added), has each burst in its own speaker at its level and
    nowhere else; one mixed has each speaker the layout keeps at its level, and the others' bursts mixed in."""
    def level(own, back):
        return own and 0.6 < back / own < 1.6          # within 2 dB
    failures = []
    for layout in LAYOUTS:
        source = tmp_path / f"{layout.replace('(', '_').replace(')', '').replace('-', '')}.wav"
        names = write_speakers(source, layout)
        _, own = read_speakers(source)
        own = [energies(channel, len(names))[n] for n, channel in enumerate(own)]
        track = track_list(source)[0]
        for how in T.SOUND:
            planned = T.plan([track], {('audio', track['id']): how}, str(source), False, track['id'])[0]
            piece = tmp_path / f'{source.stem}-{how}.mka'
            made = run(T.sound_command(mpv(), source, piece, planned, 0.0))
            if made.returncode:
                failures.append((layout, how, 'not written', made.stdout[-300:]))
                continue
            written, channels = read_speakers(piece)
            asked = T.speakers(planned.layout)
            if sorted(places(written).values()) != sorted(places(asked).values()):
                failures.append((layout, how, 'read back as', written, 'planned', planned.layout))
                continue
            # each channel read back by the speaker asked for there (a decoder names one pair side or back)
            heard = dict(zip((dict(zip(places(asked).values(), asked))[places(written)[w]] for w in written),
                             (energies(c, len(names)) for c in channels)))
            lands = landing(names, asked)
            for n, name in enumerate(names):
                if lands[name] is not None:
                    if not level(own[n], heard[lands[name]][n]):
                        failures.append((layout, how, name, 'at', heard[lands[name]][n] / own[n] if own[n] else None))
                elif not any(e[n] > own[n] / 20 for e in heard.values()):
                    failures.append((layout, how, name, 'lost'))
            held = None not in lands.values()
            if held:        # nothing mixed: each channel holds its own speaker's burst alone, an added one none
                for speaker, slots in heard.items():
                    loud = [names[n] for n, e in enumerate(slots) if e > own[n] / 10]
                    if loud != [name for name in names if lands[name] == speaker]:
                        failures.append((layout, how, speaker, 'holds', loud))
            assert bool(T.layout_note(track, how)) == (not held or len(asked) != len(names)), (layout, how)
    assert not failures, failures


def players_mix(source, layout, target):
    """The player's own mix of `source` on speakers of `layout`, written to the WAV `target`: its mpv with the
    arguments the player plays with (its Speaker layout's, local_audio.audio_arguments; mono, which it offers none
    of, as a device Windows sets up as mono; its resampler; Night mode off), the sound going to a file in place of
    a device (no mix is made there)."""
    from luxacris import backend, local_audio as A
    setup = A.AudioSetup(channels=layout if layout in A.CHANNELS else 'auto-safe')
    arguments = [f'--audio-channels={layout}' if argument.startswith('--audio-channels=') and layout not in A.CHANNELS
                 else argument for argument in A.audio_arguments(setup)]
    made = run([mpv(), str(source), '--no-config', '--load-scripts=no', '--vid=no', '--ao=pcm',
                f'--ao-pcm-file={target}', *arguments, *backend.RESAMPLER, *A.night_arguments('off')])
    assert made.returncode == 0, made.stdout[-500:]
    return target


MIXED = ('fl-fr-fc-lfe-bl-br-sl-sr-tfl-tfr-tbl-tbr', '7.1', '7.1(wide)', '7.0', '6.1', '5.1', '5.1(side)', '5.0', '2.1',
         'stereo', 'mono')


# The layouts the player's pick is measured for: each of mpv's names a WAVE file can carry, the speaker lists FLAC
# writes, and those with top speakers a remux carries (5.1.2 and 5.1.4 with side or back surrounds, 7.1.2, 7.1.4)
MEASURED = (*(name for name, spoken in T.SPEAKERS.items() if set(spoken.split('-')) <= set(WAVE)),
            'fl-fr-lfe-sl-sr', 'fl-fr-lfe-bl-br', 'fl-fr-fc-lfe-bl-br-tfl-tfr', 'fl-fr-fc-lfe-sl-sr-tfl-tfr',
            'fl-fr-fc-lfe-bl-br-tfl-tfr-tbl-tbr', 'fl-fr-fc-lfe-sl-sr-tfl-tfr-tbl-tbr', 'fl-fr-fc-lfe-bl-br-sl-sr-tfl-tfr',
            'fl-fr-fc-lfe-bl-br-sl-sr-tfl-tfr-tbl-tbr')


def test_the_player_plays_each_layout_measured_as_played_says(tmp_path):
    """Which layouts a track is offered comes from the player's own pick at each of its Speaker layouts
    (file_tracks.played, a table measured on the build): the table holds each layout measured (MEASURED), and a
    track of each, played by the player's mpv with its arguments for 7.1 surround, 5.1 surround and Stereo, is
    heard in the layout the table says."""
    assert [layout for layout in MEASURED if T.played(layout, '7.1') is None] == []
    failures = []
    for layout in dict.fromkeys(MEASURED):
        source = tmp_path / f"{layout.replace('(', '_').replace(')', '').replace('-', '').replace('.', '')}.wav"
        write_speakers(source, layout)
        for setup in ('7.1', '5.1', 'stereo'):
            heard, _ = read_speakers(players_mix(source, setup, source.with_name(f'{source.stem}-{setup}.wav')))
            if sorted(places(heard).values()) != sorted(places(T.speakers(T.played(layout, setup))).values()):
                failures.append((layout, setup, heard, T.played(layout, setup)))
    assert not failures, failures


def test_each_layout_chosen_is_the_players_mix_on_speakers_of_that_layout(tmp_path):
    """Each track a viewer meets, written in each format in each layout it can choose besides its own, one
    burst a speaker at its own time, read back by FFmpeg's decoder channel by channel and by mpv as the copy's check
    reads a file: each burst is in the speakers the player's own mix puts it in (players_mix: the reference), at
    the level it puts it there (within 0.1 dB without loss, 1.5 dB with), and nowhere else; the speakers the mix
    leaves out are those the menu names (file_tracks.left_out), and the layout read back is the one chosen."""
    def gains(path, names, own):
        written, samples = read_speakers(path)
        return {place: [math.sqrt(e / o) if o else 0.0 for e, o in zip(energies(channel, len(names)), own)]
                for place, channel in zip(places(written).values(), samples)}
    failures, cases = [], 0
    for source_layout in MIXED:
        source = tmp_path / f"{source_layout.replace('(', '_').replace(')', '').replace('-', '')}.wav"
        names = write_speakers(source, source_layout)
        _, own = read_speakers(source)
        own = [energies(channel, len(names))[n] for n, channel in enumerate(own)]
        track = track_list(source)[0]
        reference = {}
        for how in T.SOUND:
            for layout, choice, why in T.layouts(track, how):
                if why is not None or layout not in T.offered(track)[1:]:      # a layout the viewer chose
                    continue
                cases += 1
                if layout not in reference:
                    mix = players_mix(source, layout, source.with_name(f'{source.stem}-player-{layout}.wav'))
                    reference[layout] = gains(mix, names, own)
                    assert sorted(reference[layout]) == sorted(places(T.speakers(layout)).values()), layout
                    lost = [name for n, name in enumerate(names) if all(g[n] < 0.05 for g in reference[layout].values())]
                    if lost != list(T.left_out(source_layout, layout)):
                        failures.append((source_layout, layout, 'the player leaves out', lost))
                planned = T.plan([track], {('audio', track['id']): how}, str(source), False, track['id'],
                                 layouts={track['id']: layout})[0]
                piece = tmp_path / f'{source.stem}-{how}-{layout}.mka'
                made = run(T.sound_command(mpv(), source, piece, planned, 0.0))
                if made.returncode:
                    failures.append((source_layout, how, layout, 'not written', made.stdout[-300:]))
                    continue
                back = T.read_back(run(T.read_back_command(mpv(), piece)).stdout)
                differs = T.layout_read(planned, back[0])          # the copy's own check of a piece
                if differs:
                    failures.append((source_layout, how, layout, differs))
                heard, tolerance = gains(piece, names, own), 0.1 if how == 'flac' else 1.5
                for place, wanted in reference[layout].items():
                    for n, name in enumerate(names):
                        got = heard.get(place, [0.0] * len(names))[n]
                        if wanted[n] >= 0.05:
                            if not got or abs(20 * math.log10(got / wanted[n])) > tolerance:
                                failures.append((source_layout, how, layout, name, 'in', place, got, wanted[n]))
                        elif got >= 0.1:
                            failures.append((source_layout, how, layout, name, 'in', place, got, 'nothing'))
    assert cases >= 140 and not failures, (cases, failures)


def test_a_recording_whose_first_picture_is_before_zero_keeps_its_times(tmp_path):
    """A transport stream recorded 0.4 s before its clock wraps (every 26.5 h): FFmpeg reads its first picture
    at -0.4 s. Its sound kept and written as FLAC has the one-run copy's times, and the picture its pictures."""
    from local_fixtures import write_y4m
    video = write_y4m(tmp_path / 'ts.y4m', seconds=2, fps=24, width=SIZE[0], height=SIZE[1])
    wav = write_bursts(tmp_path / 'ts.wav', 2, 2)
    source = tmp_path / 'recording.ts'
    made = run([ffmpeg(), '-v', 'error', '-y', '-i', str(video), '-i', str(wav), '-map', '0:v', '-map', '1:a',
                '-map', '1:a', '-c:v', 'mpeg2video', '-q:v', '4', '-c:a', 'ac3', '-muxdelay', '0', '-muxpreload', '0',
                '-output_ts_offset', T.seconds(2 ** 33 / 90000 - 0.4), '-f', 'mpegts', str(source)])
    assert made.returncode == 0, made.stderr
    assert -0.41 < packets(source, '0:v')[0][0] < -0.39 and start_of(source) < -0.4
    one = one_run(source, tmp_path / 'one.mkv')
    target = tmp_path / 'copy.mkv'
    copy(source, target, {('audio', 1): 'keep', ('audio', 2): 'flac'})
    wanted = after_picture(one, '0:a:0')
    assert all(at is not None for at in wanted), wanted
    close(after_picture(target, '0:a:0'), wanted, 'kept')
    close(after_picture(target, '0:a:1'), wanted, 'FLAC')
    assert len(packets(target, '0:v')) == len(packets(one, '0:v')) == 48


def test_sound_before_the_picture_that_the_offset_brings_after_it_is_in_every_track(tmp_path):
    """A source whose sound starts 0.6 s before its picture (a recording's), the film's sound offset +0.2 s: its
    burst at 0.5 s plays 0.1 s after the first picture, in the kept track, the one-run copy and the ones written
    as FLAC and Dolby Digital (each sound-only run starts at the sound that plays with the first picture)."""
    source = make_source(tmp_path, sounds=(2, 2, 2), late=-0.6)
    assert abs(packets(source, '0:v')[0][0] - 0.6) < 0.002 and packets(source, '0:a:0')[0][0] == 0.0
    one = one_run(source, tmp_path / 'one.mkv', delay=0.2)
    target = tmp_path / 'copy.mkv'
    copy(source, target, {('audio', 1): 'keep', ('audio', 2): 'flac', ('audio', 3): 'ac3'}, delay=0.2)
    wanted = after_picture(one, '0:a:0', -0.4)
    close(wanted, [at - 0.4 for at in BURSTS], 'the one-run copy')
    for n, how in enumerate(('kept', 'FLAC', 'Dolby Digital')):
        close(after_picture(target, f'0:a:{n}', -0.4), wanted, how)


def test_a_sound_encoder_that_does_not_open_ends_the_copy_in_the_viewers_words(tmp_path):
    """The build ends a sound-only run whose encoder does not open at once (2), its words on stdout and its log
    short: the copy says which format, for which track, and what to try; nothing of it is left."""
    source = make_source(tmp_path, sounds=(6,), codec='ac3')
    target = tmp_path / 'copy.mkv'
    with pytest.raises(J.Failed) as failed:     # the Opus audio codec's encoder given Dolby Digital's 5.1(side)
        copy(source, target, {('audio', 1): 'opus'}, layouts={1: '5.1(side)'})
    label = T.SOUND['opus'].label     # Opus audio
    assert str(failed.value) == (
        f'sound track 1 of 1 was not written: the encoder of {label} did not start for this track in 5.1(side): '
        "choose another format for it (its own words are in the copy's Playback log)")
    assert not target.exists() and not J.pieces_folder(target).exists()


def test_a_subtitle_track_drawn_into_the_picture_is_kept_neither_default_nor_forced(tmp_path):
    """The video's subtitle track, its default and forced one, drawn into the picture and kept: in the file no
    subtitle track is the default one and the drawn one's copy is not forced, so another player shows it once;
    its other flags stay."""
    srt, ass = subtitle_files(tmp_path)
    source = make_source(tmp_path, sounds=(2,), subtitles=(srt, ass),
                         flags=('-disposition:s:0', 'default+forced+hearing_impaired', '-disposition:s:1', 'default'))
    target = tmp_path / 'copy.mkv'
    copy(source, target, {('audio', 1): 'keep', ('sub', 1): 'keep', ('sub', 2): 'srt'},
         drawn={'sid': 1, 'sub-auto': 'no'})
    assert dispositions(target)[2:] == [{'hearing impaired'}, set()]


def test_a_track_kept_keeps_its_own_flags_and_the_playing_one_is_the_default(tmp_path):
    """A commentary track, a hearing-impaired subtitle track that is the video's default: kept, their flags are
    theirs; the sound playing is the default sound track whatever the source says."""
    srt, _ = subtitle_files(tmp_path)
    source = make_source(tmp_path, sounds=(2, 2), subtitles=(srt,),
                         flags=('-disposition:a:0', 'default', '-disposition:a:1', 'comment',
                                '-disposition:s:0', 'default+hearing_impaired'))
    assert dispositions(source)[1:] == [{'default'}, {'comment'}, {'default', 'hearing impaired'}]
    target = tmp_path / 'copy.mkv'
    copy(source, target, {('audio', 1): 'keep', ('audio', 2): 'keep', ('sub', 1): 'keep'}, playing=2)
    assert dispositions(target) == [{'default'}, set(), {'default', 'comment'}, {'default', 'hearing impaired'}]


def test_an_edition_of_parts_is_not_kept_and_its_flac_has_the_editions_times(tmp_path):
    """mpv plays the edition's parts as one timeline, which ffmpeg does not read: its tracks are never kept as they
    are (the plan refuses), and written as FLAC they have the one-run copy's times of the edition (its 2 to 5 s:
    the bursts at 2.5, 3 and 3.5 s of the file)."""
    from disc_fixtures import with_editions
    source = with_editions(make_source(tmp_path, seconds=8, times=[2 + at for at in BURSTS]),
                           tmp_path / 'editions.mkv')
    tracks = track_list(source)
    with pytest.raises(ValueError, match='joined together'):
        T.plan(tracks, {('audio', 1): 'keep'}, str(source), joined=True)
    one = one_run(source, tmp_path / 'one.mkv', edition=1)
    target = tmp_path / 'copy.mkv'
    copy(source, target, {('audio', 1): 'flac'}, edition=1, joined=True)
    assert len(packets(target, '0:v')) == len(packets(one, '0:v')) == 3 * 24
    assert packets(target, '0:v')[0][0] == packets(one, '0:v')[0][0] == 0.0
    wanted = bursts(one, '0:a:0')
    close(wanted, BURSTS, 'the one-run copy')
    close(bursts(target, '0:a:0'), wanted, 'FLAC of the edition')


def test_the_tracks_chosen_in_the_player_are_the_copys(app, tmp_path):
    """The menu's own way, in a real player: of two sound tracks one kept and one written as Dolby Digital, the
    subtitle track kept and drawn into the picture as well; the copy's process plans them by the planning player's
    tracks, and the file holds them in the video's order with the playing track the default one."""
    mpv()
    from luxacris import local_copy as L
    srt, _ = subtitle_files(tmp_path)
    source = make_source(tmp_path, sounds=(2, 6), subtitles=(srt,))
    player = Player(app, tmp_path, source)
    try:
        window = player.loaded(source)
        feature = next(f for f in window.features if isinstance(f, L.CopyFeature))
        player.wait(lambda: feature.unavailable() is None and len(feature.tracks('audio')) == 2, 30)
        feature.choose('size', 'video')
        feature.choose('encoder', 'x265')
        feature.own()[('audio', 2)] = 'ac3'
        feature.drawn = 1
        target = tmp_path / 'saved.mkv'
        feature.ask_path = lambda: str(target)
        feature.save()
        player.wait(lambda: not feature.writing(), 900)
        assert feature.ended == 'Saved · saved.mkv', feature.ended
        found = track_list(target)
        assert [(t['type'], t['codec'], t.get('demux-channel-count'), t.get('default')) for t in found] == [
            ('video', 'hevc', None, True), ('audio', 'flac', 2, True), ('audio', 'ac3', 6, False),
            ('sub', 'subrip', None, False)]
        assert [p[2:] for p in packets(target, '0:s:0')] == [p[2:] for p in packets(source, '0:s:0')]
        assert read(target)['size'] == SIZE
        # the line drawn: where it shows (0.75 s) many pixels of the copy's lower half are far from the source's,
        # where none shows (0.25 s) none; in the upper halves none
        copied, own = luma_frames(target), luma_frames(source)
        half = SIZE[0] * SIZE[1] // 2

        def apart(number, part):
            return sum(abs(a - b) > 40 for a, b in zip(copied[number][part], own[number][part]))
        lower, upper = slice(half, None), slice(None, half)
        found = [apart(n, part) for n in (18, 6) for part in (lower, upper)]
        assert found[0] > 50 and found[1:] == [0, 0, 0], found
        # the planning player asks its mpv for no subtitle option that is gone or replaced
        from luxacris import player_log
        log = (Path(player_log.folder()) / 'copy.log').read_text(encoding='utf-8', errors='replace')
        assert 'mpv started' in log and 'was removed' not in log and 'was replaced' not in log
    finally:
        player.close()


@pytest.mark.parametrize('how', ['aac', 'flac'])
def test_the_track_switched_to_is_written_in_a_format_with_no_layout_chosen(app, tmp_path, how):
    """A film of two Dolby Digital tracks, stereo and 5.1: the viewer switches to the second, which the player's
    track list knows by its channels alone, and asks for it in `how` with no speaker layout chosen: the copy reads
    its speakers as mpv plays them and writes it in its own, as before a layout could be chosen."""
    mpv()
    from luxacris import local_copy as L
    source = make_source(tmp_path, sounds=(2, 6), codec='ac3')
    player = Player(app, tmp_path, source)
    try:
        window = player.loaded(source)
        feature = next(f for f in window.features if isinstance(f, L.CopyFeature))
        player.wait(lambda: feature.unavailable() is None and len(feature.tracks('audio')) == 2, 30)
        window.select_audio(2)
        player.wait(lambda: (window.current_audio_track() or {}).get('id') == 2, 30)
        player.wait(lambda: 'channels' in str(player.query('audio-params')), 30)
        assert not T.named(str(feature.tracks('audio')[1].get('demux-channels') or ''))   # the menu's view
        feature.choose('size', 'video')
        feature.choose('encoder', 'x265')
        feature.own()[('audio', 2)] = how
        assert 'layout' not in feature.job('x.mkv')['sound'][1]
        target = tmp_path / 'saved.mkv'
        feature.ask_path = lambda: str(target)
        feature.save()
        player.wait(lambda: not feature.writing(), 900)
        assert feature.ended == 'Saved · saved.mkv', feature.ended
        found = track_list(target)
        assert [(t['type'], t['codec'], t.get('demux-channel-count')) for t in found] == [
            ('video', 'hevc', None), ('audio', 'ac3', 2), ('audio', how, 6)]
    finally:
        player.close()


def test_the_menu_reads_the_speakers_of_a_track_mpv_has_not_played_and_the_copy_writes_them(app, tmp_path):
    """A film of three Dolby Digital tracks, stereo, 5.1 and 2.1: the player's track list knows the second and
    third by their channels alone. Processed copy's Sound page reads their speakers (a helper mpv plays each), the
    2.1 track's rows say them (its stereo mix without the LFE), and the copy writes it whole in FLAC with no layout
    chosen, the 5.1 one as the Stereo chosen."""
    mpv()
    from PySide6.QtWidgets import QPushButton
    from luxacris import local_copy as L
    two = make_source(tmp_path, sounds=(2, 6), codec='ac3')
    wav = tmp_path / 'two-one.wav'
    write_speakers(wav, '2.1')
    source = tmp_path / 'three.mkv'
    made = run([ffmpeg(), '-v', 'error', '-y', '-i', str(two), '-i', str(wav), '-map', '0', '-map', '1:a', '-c',
                'copy', '-c:a:2', 'ac3', str(source)])
    assert made.returncode == 0, made.stderr
    player = Player(app, tmp_path, source)
    try:
        window = player.loaded(source)
        feature = next(f for f in window.features if isinstance(f, L.CopyFeature))
        player.wait(lambda: feature.unavailable() is None and len(feature.tracks('audio')) == 3, 30)
        assert [T.named(str(t.get('demux-channels') or '')) for t in feature.tracks('audio')[1:]] == [False, False]
        menu = window.settings_menu
        menu.options(L.SOUND_PAGE)
        player.wait(lambda: feature.hearing is None and {2, 3} <= set(feature.heard), 30)
        assert (feature.heard[2], feature.heard[3]) == ('5.1(side)', '2.1')
        feature.own()[('audio', 3)] = 'flac'
        menu.options(f'copy_track:{feature.video}:audio:3')
        shown = [b.accessibleName() for b in menu.body.findChildren(QPushButton) if b.accessibleName()]
        assert {'2.1 Its own', 'Stereo Without the LFE', 'Mono Without the LFE'} <= set(shown), shown
        feature.own()[('audio', 2)] = 'aac'
        feature.layouts[2] = 'stereo'
        feature.choose('size', 'video')
        feature.choose('encoder', 'x265')
        target = tmp_path / 'saved.mkv'
        feature.ask_path = lambda: str(target)
        feature.save()
        player.wait(lambda: not feature.writing(), 900)
        assert feature.ended == 'Saved · saved.mkv', feature.ended
        found = track_list(target)
        assert [(t['type'], t['codec'], t.get('demux-channel-count')) for t in found] == [
            ('video', 'hevc', None), ('audio', 'ac3', 2), ('audio', 'aac', 2), ('audio', 'flac', 3)]
        written, samples = read_speakers(_track(target, 3))
        assert written == ['fl', 'fr', 'lfe'] and max(map(abs, samples[2])) > 1000     # the LFE kept
    finally:
        player.close()


def _track(path, number):
    """The sound track `number` (1: the first) of a file alone, in a file of its own (read_speakers reads one)."""
    alone = Path(path).with_name(f'{Path(path).stem}-a{number}.mka')
    made = run([ffmpeg(), '-v', 'error', '-y', '-i', str(path), '-map', f'0:a:{number - 1}', '-c', 'copy', str(alone)])
    assert made.returncode == 0, made.stderr
    return alone


def test_a_join_that_fails_or_a_cancel_at_each_step_leaves_no_part_and_no_pieces(tmp_path, monkeypatch):
    """The copy's own process (file_copy_job.run) on a planning player that stands in with the plan: a kept track
    ffmpeg cannot find fails the join; the word to stop, said while the picture, a sound track and the join are
    written, ends each. Nothing of the copy is left, and a file of the target's name stays as it was."""
    source = make_source(tmp_path, seconds=6, sounds=(2, 2))
    target = tmp_path / 'copy.mkv'
    target.write_bytes(b'an older file of that name')
    monkeypatch.setattr(J, 'application', lambda: None)

    def planner(tracks):
        plan = F.Plan({**F.SET, **F.SDR_FORM}, 0.0, '')
        reading = J.Reading(plan, SIZE, None, tracks)

        class Planned:
            window = type('W', (), {'backend': type('B', (), {'mpv_path': mpv()})()})()

            def __init__(self, *args):
                pass

            open = settled = close = lambda self: None
            size = lambda self: SIZE        # noqa: E731
            read = lambda self, size: reading   # noqa: E731
        return Planned
    planned = T.plan(track_list(source), {('audio', 1): 'keep', ('audio', 2): 'flac'}, str(source), False, 1)
    job = tmp_path / 'job' / 'job.json'
    job.parent.mkdir()
    job.write_text(json.dumps({'source': str(source), 'target': str(target), 'encoder': 'x265', 'rate': None,
                               'kind': 'sdr'}), encoding='utf-8')
    said = []
    monkeypatch.setattr(J, 'say', lambda stage, **more: said.append({'stage': stage, **more}))
    monkeypatch.setattr(J, 'Planner', planner([planned[0]._replace(select='i:99'), planned[1]]))
    assert J.run(job) == 1
    assert said[-1]['why'].startswith('the file was not put together: ffmpeg ended with'), said[-1]
    assert not J.part_file(target).exists() and not J.pieces_folder(target).exists()
    assert target.read_bytes() == b'an older file of that name'
    monkeypatch.setattr(J, 'Planner', planner(planned))
    for step in ('picture', 'sound', 'join'):
        said.clear()
        stops = []

        class Asked(J.Stop):
            def __init__(self, source):
                super().__init__(None)
                stops.append(self)

        def say(stage, at=step, **more):
            said.append({'stage': stage, **more})
            if more.get('step') == at and stops:
                stops[0].listen(['stop\n'])        # while that step writes: its program is ended at once
        monkeypatch.setattr(J, 'Stop', Asked)
        monkeypatch.setattr(J, 'say', say)
        assert J.run(job) == 1, step
        assert said[-1] == {'stage': 'failed', 'why': 'it was cancelled'}, (step, said[-1])
        assert any(m.get('step') == step for m in said), step
        assert not J.part_file(target).exists() and not J.pieces_folder(target).exists(), step
        assert target.read_bytes() == b'an older file of that name'
