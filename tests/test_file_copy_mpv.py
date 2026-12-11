# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A processed copy with the player's real mpv (the build's output gpu-next-lavc, patch 0019). Run with
LUXACRIS_INTEGRATION=1 on Windows.

Nothing here has a window on the desktop: the output renders without one, and the copy's own process keeps its
planning player off the desktop (luxacris.offscreen). The encoder is x265, which every PC has."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import pytest

from luxacris import file_copy as F, file_copy_job as J, mpv_build
from luxacris.config import executable
from luxacris.settings_check import ini_store
from local_fixtures import write_wav, write_y4m
from test_local_integration import Player, app  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')]

FLAGS = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
SECONDS = 2
READ = ('file ${=duration} ${video-params/w} ${video-params/h} ${video-format} ${audio-codec-name} '
        '${video-params/primaries} ${video-params/gamma} ${audio-params/channel-count}')
SMALL = (64, 36)        # the size a written file's pictures are counted at
BRIGHTER = 20           # a picture choice of the video's own (Brightness), and what it adds to a picture's mean luma
ADDS = 12


def mpv():
    path = executable('mpv')
    if not path or not mpv_build.carries(path, F.PATCH):
        pytest.skip("the player's mpv build with the output gpu-next-lavc is not here (INSTALLER.md)")
    return path


def run(arguments, timeout=300):
    return subprocess.run(arguments, capture_output=True, text=True, encoding='utf-8', errors='replace',
                          timeout=timeout, creationflags=FLAGS, stdin=subprocess.DEVNULL)


def make_clip(folder, seconds, channels=2, size=(320, 180), name='clip'):
    video = write_y4m(folder / 'video.y4m', seconds=seconds, fps=24, width=size[0], height=size[1])
    sound = write_wav(folder / 'sound.wav', seconds=seconds, channels=channels)
    path = folder / f'{name}.mkv'
    made = run([mpv(), '--no-config', '--msg-level=all=error', str(video), f'--audio-file={sound}', f'--o={path}',
                '--audio-channels=auto', '--of=matroska', '--ovc=ffv1', '--oac=flac'])
    assert made.returncode == 0 and path.is_file(), made.stderr
    video.unlink()
    return path


@pytest.fixture(scope='module')
def clip(tmp_path_factory):
    """A 24 fps SDR clip of SECONDS with a stereo track."""
    return make_clip(tmp_path_factory.mktemp('copy-clip'), SECONDS)


@pytest.fixture(scope='module')
def surround(tmp_path_factory):
    """The same with a 5.1 track."""
    path = make_clip(tmp_path_factory.mktemp('copy-surround'), SECONDS, channels=6)
    assert read(path)['channels'] == 6
    return path


@pytest.fixture(scope='module')
def long_clip(tmp_path_factory):
    """One long enough to be stopped while it is written."""
    return make_clip(tmp_path_factory.mktemp('copy-long-clip'), 15)


def read(path):
    """What mpv reads of a written file: its duration, size, codecs and colour."""
    out = run([mpv(), '--no-config', '--vo=null', '--ao=null', '--frames=1', '--msg-level=all=no,term-msg=info',
               f'--term-playing-msg={READ}', str(path)])
    line = next(line for line in out.stdout.splitlines() if line.startswith('file '))
    duration, w, h, video, sound, primaries, gamma, channels = line.split()[1:]
    return {'duration': float(duration), 'size': (int(w), int(h)), 'video': video, 'sound': sound,
            'primaries': primaries, 'gamma': gamma, 'channels': int(channels)}


def small(path, folder):
    """(how many pictures a written file's video holds, the first one's mean luma): each decoded and written small
    to a raw file, one FRAME record a picture (mpv's own encode mode: no window)."""
    raw = folder / 'pictures.y4m'
    made = run([mpv(), '--no-config', '--msg-level=all=error', '--audio=no', '--hwdec=no', str(path),
                f'--vf=scale={SMALL[0]}:{SMALL[1]},format=yuv420p', f'--o={raw}', '--of=yuv4mpegpipe',
                '--ovc=rawvideo'])
    assert made.returncode == 0, made.stderr[-1000:]
    data = raw.read_bytes()
    record = len(b'FRAME') + 1 + SMALL[0] * SMALL[1] * 3 // 2
    start = data.index(bytes([10])) + 1
    count, rest = divmod(len(data) - start, record)
    assert rest == 0 and count > 0, (len(data), record)
    first = data[start + len(b'FRAME') + 1:][:SMALL[0] * SMALL[1]]
    return count, sum(first) / len(first)


def pictures(path, folder):
    return small(path, folder)[0]


def luma(path, folder):
    return small(path, folder)[1]


def test_the_output_writes_a_file_to_its_videos_end_with_sound(clip, surround, tmp_path):
    """The build's output alone, as file_copy.command runs it: a picture a refresh at 60 Hz of a 24 fps clip with
    sound. The file is the output's (its size, HEVC, the SDR form), carries the sound, every channel of it, and
    its progress is read; mpv ends with 0."""
    plan = F.Plan({**F.SET, **F.SDR_FORM, 'video-sync': 'display-desync', F.RATE: 60.0}, 0.0, '')
    target = tmp_path / 'out.mkv'
    made = run([*F.command(mpv(), clip, target, plan, (640, 360), 'x265', track=1),
                f'--msg-level={J.MESSAGES}', f'--term-status-msg={J.STATUS}'])
    assert made.returncode == 0, made.stdout[-2000:]
    status = [J.STATUS_LINE.match(line.strip()) for line in made.stdout.splitlines()]
    assert [m for m in status if m] and float([m for m in status if m][-1]['position']) > SECONDS - 0.5
    assert J.PICTURE_LINE.search(made.stdout)['w'] == '640'
    file = read(target)
    assert file['size'] == (640, 360) and file['video'] == 'hevc' and file['sound'] == 'flac'
    assert file['channels'] == 2
    assert file['gamma'] == 'bt.1886' and file['primaries'] == 'bt.709'
    assert file['duration'] == pytest.approx(SECONDS, abs=0.1)
    # Every frame's whole time, the last one's too: 48 frames of 2.5 refreshes. Measured without the patch's change
    # to a file's end: 118, playback ending with the sound a refresh into the last frame; 120 there too with the
    # status line above, so this run has none. The clip gives no frame rate (a file written by mpv carries
    # none), so its last frame lasts as the one before it: 118 too where the output left that frame out, and
    # 121 where its end took the frames' times, rounded to a millisecond, as they add up
    made = run([*F.command(mpv(), clip, target, plan, (640, 360), 'x265', track=1), '--msg-level=all=warn'])
    assert made.returncode == 0 and pictures(target, tmp_path) == SECONDS * 60, made.stdout[-2000:]
    # the same where the file's frame rate is known
    made = run([*F.command(mpv(), clip, target, plan, (640, 360), 'x265', track=1), '--container-fps-override=24',
                '--msg-level=all=warn'])
    assert made.returncode == 0 and pictures(target, tmp_path) == SECONDS * 60, made.stdout[-2000:]
    # a 5.1 track keeps its six channels (mpv's own default writes two)
    made = run(F.command(mpv(), surround, target, plan, (640, 360), 'x265', track=1))
    assert made.returncode == 0 and read(target)['channels'] == 6, made.stdout[-2000:]


def test_an_encoder_that_cannot_write_ends_with_an_error_and_its_reason(clip, tmp_path):
    plan = F.Plan({**F.SET, **F.SDR_FORM}, 0.0, '')
    line = F.command(mpv(), clip, tmp_path / 'out.mkv', plan, (640, 360), 'x265')
    line[line.index('--ovc=libx265')] = '--ovc=no-such-encoder'
    made = run([*line, f'--msg-level={J.MESSAGES}', f"--log-file={tmp_path / 'mpv.log'}"])
    assert made.returncode != 0 and not (tmp_path / 'out.mkv').exists()
    assert 'no-such-encoder' in J.reason(tmp_path / 'mpv.log')             # mpv's first error names the cause


@pytest.mark.parametrize('rate', [60.0, None])
def test_an_encoder_that_does_not_start_ends_with_an_error_and_its_reason(clip, tmp_path, rate):
    """An encoder that is there and refuses what it is given (x265 a preset it does not know; a GPU maker's
    encoder a picture too small for it): mpv ends with its own error code and the encoder's words, at a set
    rate too, where the output draws on after the refusal (measured before the fix: 0xC0000005 there)."""
    options = {**F.SET, **F.SDR_FORM, **({F.RATE: rate} if rate else {})}
    line = F.command(mpv(), clip, tmp_path / 'out.mkv', F.Plan(options, 0.0, ''), (640, 360), 'x265', track=1)
    made = run([*line, '--ovcopts=preset=no-such-preset', f'--msg-level={J.MESSAGES}',
                f"--log-file={tmp_path / 'mpv.log'}"])
    assert made.returncode == 2, made.returncode
    assert 'no-such-preset' in J.reason(tmp_path / 'mpv.log')


def again(one, name, options):
    """The clip `one` written again by mpv with `options`, beside it."""
    path = one.with_name(f'{name}.mkv')
    made = run([mpv(), '--no-config', '--msg-level=all=error', str(one), *options, f'--o={path}', '--of=matroska',
                '--oac=flac'])
    assert made.returncode == 0 and path.is_file(), made.stderr
    return path


def remuxed(source, name, before=(), after=()):
    """The clip `source` written again beside it by the build's ffmpeg program, its packets as they are but for
    what `before` (options of the input) and `after` (of the output) say."""
    path = source.with_name(f'{name}.mkv')
    made = run([str(Path(mpv()).with_name('ffmpeg.exe')), '-v', 'error', '-y', *before, '-i', str(source),
                '-c', 'copy', *after, str(path)])
    assert made.returncode == 0 and path.is_file(), made.stderr[-500:]
    return path


def retagged(source, name, change):
    """The HEVC clip `source` with its stream's own tags changed (FFmpeg's hevc_metadata): nothing is decoded, so
    nothing else differs."""
    return remuxed(source, name, after=['-bsf:v', f'hevc_metadata={change}'])


TAGS = ('w', 'h', 'crop-y', 'par', 'rotate', 'pixelformat', 'colormatrix', 'colorlevels', 'primaries', 'gamma')


def tags(path, *more):
    """What mpv reads of a video's first frame, {name: value} of TAGS (with `more`, the copy's own options for
    the part)."""
    said = 'TAGS ' + ' '.join(f'${{video-params/{name}}}' for name in TAGS)
    out = run([mpv(), '--no-config', '--vo=null', '--ao=null', '--hwdec=no', '--frames=1', *more,
               '--msg-level=all=no,term-msg=info', f'--term-playing-msg={said}', str(path)])
    line = next(line for line in out.stdout.splitlines() if line.startswith('TAGS '))
    return dict(zip(TAGS, line.split()[1:]))


# Frames as a hardware decoder hands them over: the coded size, the crop beside it
AS_DECODED = ['--vd-apply-cropping=no']
# A second part of a timeline whose first is the clip (320x180, 8-bit 4:2:0, BT.601, limited, BT.709, BT.1886):
# its name, what mpv reads of it that differs from the clip, the options of the copy's run, and whether the
# file is written whole or what the output's error names
PARTS = (
    ('one', set(), [], True),
    ('format', {'pixelformat'}, [], True),
    ('matrix', {'colormatrix'}, [], True),
    ('range', {'colorlevels', 'gamma'}, [], True),     # no transfer tag: mpv takes sRGB for full range
    ('primaries', {'primaries'}, [], True),
    ('transfer', {'gamma'}, [], True),
    ('coded', {'h'}, AS_DECODED, True),                # 184 rows coded, 180 shown
    ('moved', {'h', 'crop-y'}, AS_DECODED, True),      # the same, its crop four rows lower
    ('size', {'h'}, [], '320x180, pixels 1:1, turned 0, SDR to 320x240, pixels 1:1, turned 0, SDR'),
    ('pixels', {'par'}, [], '320x180, pixels 1:1, turned 0, SDR to 320x180, pixels 3:4, turned 0, SDR'),
    ('turned', {'rotate'}, [], '320x180, pixels 1:1, turned 0, SDR to 320x180, pixels 1:1, turned 90, SDR'),
    ('hdr', {'colormatrix', 'primaries', 'gamma'}, [],
     '320x180, pixels 1:1, turned 0, SDR to 320x180, pixels 1:1, turned 0, HDR'),
)


@pytest.fixture(scope='module')
def parts(tmp_path_factory):
    """PARTS' clips in one folder, each second part checked to differ from the clip in what its row says and in
    nothing else mpv reads (so a part that lost its difference fails here, not in silence)."""
    folder = tmp_path_factory.mktemp('copy-parts')
    one = make_clip(folder, 1, name='one')
    make_clip(folder, 1, size=(320, 240), name='size')
    again(one, 'format', ['--vf=format=yuv444p', '--ovc=ffv1'])
    again(one, 'matrix', ['--vf=format=colormatrix=bt.709', '--ovc=libx265'])
    again(one, 'range', ['--vf=format=colorlevels=full', '--ovc=libx265'])
    again(one, 'pixels', ['--video-aspect-override=4:3', '--ovc=libx265'])
    coded = again(one, 'coded', ['--ovc=libx265'])
    retagged(coded, 'primaries', 'colour_primaries=5')
    retagged(coded, 'transfer', 'transfer_characteristics=13')
    retagged(coded, 'moved', 'crop_top=4:crop_bottom=0')
    remuxed(coded, 'turned', before=['-display_rotation', '-90'])
    retagged(coded, 'hdr', 'colour_primaries=9:transfer_characteristics=16:matrix_coefficients=9')
    for name, differs, more, _ in PARTS:
        first, second = tags(one, *more), tags(folder / f'{name}.mkv', *more)
        assert {tag for tag in TAGS if first[tag] != second[tag]} == differs, (name, first, second)
    return folder


def timeline(folder, second):
    both = folder / f'{second}.edl'
    both.write_bytes(f'# mpv EDL v0\none.mkv\n{second}.mkv\n'.encode())
    return both


@pytest.mark.parametrize('rate', [60.0, None])
def test_a_video_whose_picture_changes_while_it_is_written_fails_the_file(parts, tmp_path, rate):
    """A file is written of one video: a timeline (an EDL) whose second part has another size, other pixels or
    is HDR after SDR ends the output with an error that names the change. What the renderer converts into the
    copy's set target is no change: a second part in another pixel format (as a hardware decoder that gives up
    leaves it), with another matrix, range, primaries or SDR transfer, or with another coded size or crop under
    the same picture, is written whole, with as many pictures as the same clip twice, each after the output was
    set up again for it (measured before the fixes: the matrix, the range, the primaries and the transfer each
    ended the file)."""
    options = {**F.SET, **F.SDR_FORM, **({F.RATE: rate} if rate else {})}
    target, log = tmp_path / 'out.mkv', tmp_path / 'mpv.log'
    whole = None
    for second, _, more, written in PARTS:
        log.unlink(missing_ok=True)
        made = run([*F.command(mpv(), timeline(parts, second), target, F.Plan(options, 0.0, ''), (640, 360), 'x265',
                               track=1), *more, f'--msg-level={J.MESSAGES}', f'--log-file={log}'])
        assert (made.returncode == 0) == (written is True), (second, made.returncode, J.reason(log))
        set_up = log.read_text(encoding='utf-8', errors='replace').count(f'VO: [{F.OUTPUT}]')
        assert set_up == (1 if second == 'one' else 2), (second, set_up)
        if written is True:
            whole = whole or pictures(target, tmp_path)
            assert pictures(target, tmp_path) == whole, (second, whole)
        else:
            assert made.returncode == 2 and f'The video changes after' in J.reason(log) \
                and f'({written})' in J.reason(log), (second, J.reason(log))


@pytest.mark.parametrize('second, change', [('primaries', '(bt.709 bt.1886 to bt.601-625 bt.1886)'),
                                            ('transfer', '(bt.709 bt.1886 to bt.709 gamma2.2)')])
def test_a_file_has_the_colour_space_of_its_first_picture(parts, tmp_path, second, change):
    """The output alone, with no target set: the picture is rendered for the video's own colour space, which is
    the file's from its first picture on, so a part with other primaries or another transfer ends the file and
    says so. (The copy sets the target: the test above writes the same timelines whole.)"""
    plan = F.Plan({**F.SET, F.RATE: 60.0}, 0.0, '')
    log = tmp_path / 'mpv.log'
    made = run([*F.command(mpv(), timeline(parts, second), tmp_path / 'out.mkv', plan, (640, 360), 'x265',
                           track=1), f'--msg-level={J.MESSAGES}', f'--log-file={log}'])
    assert made.returncode == 2, made.returncode
    assert "The picture's colour space changes after" in J.reason(log) and change in J.reason(log), J.reason(log)


@pytest.mark.parametrize('picture', [True, False])
def test_a_sound_encoder_that_does_not_open_ends_the_run_with_an_error(parts, tmp_path, picture):
    """A file asked with sound is not written without it: where the sound's encoder does not open (libopus,
    handed the 5.1 layout a Dolby Digital decoder gives), the run ends with mpv's error code and words, with the
    picture and for the sound alone (measured before the fix: mpv never ended, at 25 s with any option)."""
    source = remuxed(parts / 'one.mkv', 'surround', after=['-c:a', 'ac3', '-ac', '6'])
    target, plan = tmp_path / 'out.mkv', F.Plan({**F.SET, **F.SDR_FORM}, 0.0, '')
    made = run([*F.command(mpv(), source, target, plan, (640, 360), 'x265', track=1), '--oac=libopus',
                *([] if picture else ['--vid=no'])], timeout=60)
    said = made.stdout + made.stderr
    # mpv's track list: the picture is selected in the one case and not in the other
    assert ('\u25cf' if picture else '\u25cb') + ' Video  --vid=1' in said, said[:600]
    assert made.returncode == 2, (made.returncode, said[-600:])
    assert '5.1(side)' in said and 'a file asked with sound is not written without it' in said, said[-600:]
    assert not target.exists() or not target.stat().st_size, target.stat().st_size


def test_amds_encoder_names_the_sizes_it_takes_where_it_refuses_a_picture(clip, tmp_path):
    """AMD's encoder refuses a picture outside the sizes it takes on its GPU. The build's FFmpeg names them
    (ffmpeg-0004), so the copy's reason is the sizes, not an error's number (measured on an RX 9070 XT: 384x128
    to 8192x4352). Where the encoder does not run at all (another maker's GPU) there is nothing to refuse."""
    plan = F.Plan({**F.SET, **F.SDR_FORM, F.RATE: 60.0}, 0.0, '')
    target, log = tmp_path / 'out.mkv', tmp_path / 'mpv.log'
    made = run([*F.command(mpv(), clip, target, plan, (640, 360), 'amf', track=1), f'--msg-level={J.MESSAGES}'])
    if made.returncode:
        pytest.skip("AMD's encoder does not run on this PC")
    made = run([*F.command(mpv(), clip, target, plan, (128, 72), 'amf', track=1), f'--msg-level={J.MESSAGES}',
                f'--log-file={log}'])
    if made.returncode == 0:
        pytest.skip("this GPU's encoder takes a picture of 128x72")
    assert made.returncode == 2, made.returncode
    assert re.search(r'takes pictures of \d+x\d+ to \d+x\d+ on this GPU, not 128x72', J.reason(log)), J.reason(log)
    # the copy says them in the player's words, from that line
    said = J.picture_failed({'encoder': 'amf', 'rate': 60.0}, (128, 72), J.Ran(2, None, '', None), log)
    assert re.fullmatch(r'the encoder AMD GPU takes pictures of \d+ × \d+ to \d+ × \d+ on this GPU, not 128 × 72: '
                        r"choose a size inside them, or the encoder x265 \(its own words are in the copy's Playback "
                        r'log\)', said), said


def encoder_help(name):
    """(options {name: the named values it takes}, the pixel formats) of the build's encoder `name`, as the
    build's ffmpeg program lists them; None where the build has no such encoder."""
    program = Path(mpv()).with_name('ffmpeg.exe')
    assert program.is_file(), f'{program}: the build has no ffmpeg program'
    text = run([str(program), '-hide_banner', '-h', f'encoder={name}']).stdout
    if f'Encoder {name} [' not in text:
        return None
    options, current = {}, None
    for line in text.splitlines():
        option = re.match(r'^  -(\S+)\s+<\w+>', line)
        value = re.match(r'^     (\S+)\s', line)
        if option:
            current = options.setdefault(option[1], set())
        elif value and current is not None:
            current.add(value[1])
    forms = re.search(r'Supported pixel formats: (.*)', text)
    return options, set(forms[1].split()) if forms else set()


# Options every encoder of FFmpeg takes (AVCodecContext's own), which an encoder's help does not list
GENERAL = {'global_quality', 'flags'}


@pytest.mark.parametrize('key', sorted(F.ENCODERS))
def test_the_build_has_each_encoder_with_the_options_and_the_form_the_copy_gives_it(key):
    """Every encoder the copy offers, the GPU makers' too, which run only on their GPUs: the build's FFmpeg has
    it, it knows each option the copy sets (and each named value) and takes the form the output hands it."""
    chosen = F.ENCODERS[key]
    known = encoder_help(chosen.codec)
    assert known is not None, f'the build has no {chosen.codec}'
    options, forms = known
    assert {chosen.form, chosen.form + 'le'} & forms, (chosen.form, forms)
    for pair in chosen.options.split(','):
        name, _, value = pair.partition('=')
        if name in GENERAL:
            continue
        assert name in options, f'{chosen.codec} has no option {name}'
        if not options[name]:
            continue        # no named values (x265's own strings, a number): the encoder reads it when it starts
        try:
            float(value)
        except ValueError:
            assert value in options[name], f'{chosen.codec}: {name} takes {sorted(options[name])}, not {value}'


@pytest.mark.parametrize('key', sorted(F.ENCODERS))
def test_each_encoder_writes_the_file_or_ends_with_its_own_error(clip, tmp_path, key):
    """Every encoder through the copy's own command, at a set rate: where it runs (a GPU maker's on its GPU, x265
    everywhere) the file is whole; elsewhere mpv ends with its error code and words that name the encoder. Never
    another end, and never a file where the encoder did not start."""
    options = {**F.SET, **F.SDR_FORM, F.RATE: 60.0}
    target, log = tmp_path / 'out.mkv', tmp_path / 'mpv.log'
    made = run([*F.command(mpv(), clip, target, F.Plan(options, 0.0, ''), (640, 360), key, track=1),
                f'--msg-level={J.MESSAGES}', f'--log-file={log}'])
    assert made.returncode in (0, 2), (made.returncode, made.stdout[-1000:])
    if made.returncode:
        assert key != 'x265' and F.ENCODERS[key].codec.split('_')[1] in J.reason(log).lower(), J.reason(log)
        assert not target.exists() or not pictures(target, tmp_path)
    else:
        assert pictures(target, tmp_path) == SECONDS * 60


def test_the_copys_process_writes_the_players_picture_of_the_video(clip, tmp_path):
    """The whole copy: the planning player with a fresh player's settings, then the writing. The file is the
    video's length from its start at the size asked, SDR, with the sound; its part is gone."""
    mpv()
    folder = tmp_path / 'job'
    folder.mkdir()
    target = tmp_path / 'copy.mkv'
    job = {'source': str(clip), 'target': str(target), 'kind': 'sdr', 'peak': 1000, 'rate': None, 'size': '1080p',
           'encoder': 'x265', 'sound': [{'id': 1, 'how': 'keep', 'codec': 'flac', 'file': '', 'src': None}],
           'subtitles': [], 'drawn': None, 'sub_delay': 0.0}
    # the viewer is a second into it; of the picture's choices, which the player sends whole, one stands for all
    record = ((str(clip), 1.0, float(SECONDS)),
              {'aid': 1, 'sid': None, 'external_subs': [], 'sid_external': None,
               'extras': {'picture': {'post': {'brightness': 0}}}})
    path = J.prepare(folder, ini_store(tmp_path / 'viewer.ini'), {}, job, record)
    root = Path(F.__file__).resolve().parents[1]
    made = subprocess.run([sys.executable, '-m', 'luxacris', '--local', '--copy', str(path)], cwd=root,
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=1500,
                          creationflags=FLAGS, stdin=subprocess.DEVNULL)
    said = [json.loads(line) for line in made.stdout.splitlines() if line.startswith('{')]
    assert made.returncode == 0 and said[-1] == {'stage': 'done'}, (said[-3:], made.stderr[-2000:])
    stages = [m['stage'] for m in said]
    assert stages[0] == 'preparing' and 'writing' in stages and 'failed' not in stages
    # the picture, then the file put together (its sound kept as it is: no sound track to write)
    steps = [m['step'] for m in said if m['stage'] == 'writing']
    assert steps[0] == 'picture' and steps[-1] == 'join' and 'sound' not in steps
    picture = [m for m in said if m.get('step') == 'picture']
    assert picture[-1]['size'] == [1920, 1080] and picture[-1]['duration'] == pytest.approx(SECONDS, abs=0.1)
    # the planning player asks its mpv for no option that is gone: the copy's log has no such line
    from luxacris import player_log
    log = (Path(player_log.folder()) / 'copy.log').read_text(encoding='utf-8', errors='replace')
    assert 'mpv started' in log and 'deprecated' not in log and 'was removed' not in log
    assert target.is_file() and not J.part_file(target).exists() and not J.pieces_folder(target).exists()
    file = read(target)
    assert file['size'] == (1920, 1080) and file['video'] == 'hevc' and file['sound'] == 'flac'
    assert file['duration'] == pytest.approx(SECONDS, abs=0.1) and pictures(target, tmp_path) == SECONDS * 24
    assert file['gamma'] == 'bt.1886' and file['primaries'] == 'bt.709'
    assert luma(target, tmp_path) == pytest.approx(luma(clip, tmp_path), abs=ADDS / 3)     # the video's picture


def test_save_a_copy_in_the_player_writes_the_open_video(app, surround, tmp_path):
    clip = surround
    """The menu's own way, in a real player: Save a copy… starts the copy's process with this player's settings
    and this video's own choices, the row follows it, and the player still has its video when the file is there."""
    mpv()
    from luxacris import local_copy as L
    player = Player(app, tmp_path, clip)
    try:
        window = player.loaded(clip)
        feature = next(f for f in window.features if isinstance(f, L.CopyFeature))
        player.wait(lambda: feature.unavailable() is None, 30)
        window.set_picture({'brightness': BRIGHTER})    # changed while the video plays: this video's own choice
        assert not window.settings.value('brightness')  # and not the settings' the copy's player starts from
        feature.choose('size', 'video')
        feature.choose('encoder', 'x265')
        target = tmp_path / 'saved.mkv'
        feature.ask_path = lambda: str(target)
        feature.save()
        assert feature.writing() and feature.row_value() == 'Preparing…'
        player.wait(lambda: not feature.writing(), 900)
        assert feature.ended == 'Saved · saved.mkv', feature.ended
        assert target.is_file() and not J.part_file(target).exists()
        assert window.loaded and os.path.samefile(window.local_path, clip) and window.backend.connected
        file = read(target)
        assert file['size'] == (320, 180) and file['video'] == 'hevc' and file['sound'] == 'flac'
        assert file['channels'] == 6
        assert file['duration'] == pytest.approx(SECONDS, abs=0.1) and pictures(target, tmp_path) == SECONDS * 24
        assert luma(target, tmp_path) > luma(clip, tmp_path) + ADDS
    finally:
        player.close()


def test_a_preset_chosen_by_hand_and_the_edition_playing_are_the_copys(app, tmp_path):
    """A preset chosen by hand holds for the playing video only, and the copy's player lets its selection rules
    choose again: the file still has the picture on the screen. With it, the edition playing of a video with
    several, and every channel of a 7.1 track."""
    mpv()
    from disc_fixtures import with_editions
    from luxacris import local_copy as L, local_disc, presets as ps
    raw = make_clip(tmp_path, 8, channels=8)
    source = with_editions(raw, tmp_path / 'editions.mkv')
    player = Player(app, tmp_path, source)
    try:
        window = player.loaded(source)
        model = window.presets
        values = model.saved_working(model.effect)
        model.new_preset({**values, 'post': {**values['post'], 'brightness': BRIGHTER}}, 'Brighter by rule')
        by_rule = model.effect
        model.command({'op': 'rule', 'condition': 'sd', 'preset': by_rule})
        disc = local_disc.feature_of(window)
        player.wait(lambda: len(disc.editions) == 3, 10)
        disc.select_edition(1)
        player.wait(lambda: window.loaded and local_disc.playing_edition(window) == 1, 25)
        player.wait(lambda: window.duration > 0 and not window.waiting_for_tracks, 15)
        window.backend.set('pause', True)
        player.wait(lambda: model.effect == by_rule and window.brightness.value() == BRIGHTER, 10)
        model.command({'op': 'choose', 'id': ps.DEFAULTS})      # by hand, for this video: the rule's no longer
        assert model.manual and window.brightness.value() == 0
        feature = next(f for f in window.features if isinstance(f, L.CopyFeature))
        player.wait(lambda: feature.unavailable() is None, 30)
        feature.choose('size', 'video')
        feature.choose('encoder', 'x265')
        target = tmp_path / 'saved.mkv'
        feature.ask_path = lambda: str(target)
        feature.save()
        player.wait(lambda: not feature.writing(), 900)
        assert feature.ended == 'Saved · saved.mkv', feature.ended
        assert pictures(target, tmp_path) == 3 * 24 and read(target)['channels'] == 8      # the edition, 3 s of 8
        assert luma(target, tmp_path) == pytest.approx(luma(raw, tmp_path), abs=ADDS / 3)
    finally:
        player.close()


def test_cancel_in_the_player_ends_the_copy_and_removes_its_part(app, long_clip, tmp_path):
    """Cancel while the copy is prepared and while it is written: its process answers (it is not ended from
    outside), the mpv writing the part has let go of it, and nothing of the copy is left."""
    mpv()
    from luxacris import local_copy as L
    player = Player(app, tmp_path, long_clip)
    try:
        window = player.loaded(long_clip)
        feature = next(f for f in window.features if isinstance(f, L.CopyFeature))
        player.wait(lambda: feature.unavailable() is None, 30)
        feature.choose('size', '4k')
        feature.choose('encoder', 'x265')
        target = tmp_path / 'saved.mkv'
        part, pieces = J.part_file(target), J.pieces_folder(target)
        feature.ask_path = lambda: str(target)
        for stage in ('preparing', 'writing'):
            feature.save()
            folder = Path(feature.folder.name)
            if stage == 'writing':
                player.wait(lambda: (feature.message or {}).get('stage') == 'writing' or not feature.writing(), 300)
                assert feature.writing() and (pieces / 'picture.mkv').is_file(), feature.ended
            asked = time.monotonic()
            feature.cancel()
            assert time.monotonic() - asked < L.STOP_MS / 1000 - 2, stage
            assert not feature.writing() and feature.ended == 'Cancelled: nothing was saved.', (stage, feature.ended)
            assert not part.exists() and not pieces.exists() and not target.exists() and not folder.exists(), stage
        assert window.loaded and window.backend.connected
    finally:
        player.close()
