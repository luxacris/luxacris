# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A processed copy with the player's real mpv (the build's output gpu-next-lavc, patch 0019). Run with
LUXACRIS_INTEGRATION=1 on Windows.

Nothing here has a window on the desktop: the output renders without one, and the copy's own process keeps its
planning player off the desktop (luxacris.offscreen). The encoder is x265, which every PC has."""
import json
import os
from pathlib import Path
import subprocess
import sys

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
        '${video-params/primaries} ${video-params/gamma}')
SMALL = (64, 36)        # the size a written file's pictures are counted at


def mpv():
    path = executable('mpv')
    if not path or not mpv_build.carries(path, F.PATCH):
        pytest.skip("the player's mpv build with the output gpu-next-lavc is not here (INSTALLER.md)")
    return path


def run(arguments, timeout=300):
    return subprocess.run(arguments, capture_output=True, text=True, encoding='utf-8', errors='replace',
                          timeout=timeout, creationflags=FLAGS, stdin=subprocess.DEVNULL)


@pytest.fixture(scope='module')
def clip(tmp_path_factory):
    """A 24 fps SDR clip of SECONDS with a stereo track."""
    folder = tmp_path_factory.mktemp('copy-clip')
    video = write_y4m(folder / 'video.y4m', seconds=SECONDS, fps=24, width=320, height=180)
    sound = write_wav(folder / 'stereo.wav', seconds=SECONDS)
    path = folder / 'clip.mkv'
    made = run([mpv(), '--no-config', '--msg-level=all=error', str(video), f'--audio-file={sound}', f'--o={path}',
                '--of=matroska', '--ovc=ffv1', '--oac=flac'])
    assert made.returncode == 0 and path.is_file(), made.stderr
    return path


def read(path):
    """What mpv reads of a written file: its duration, size, codecs and colour."""
    out = run([mpv(), '--no-config', '--vo=null', '--ao=null', '--frames=1', '--msg-level=all=no,term-msg=info',
               f'--term-playing-msg={READ}', str(path)])
    line = next(line for line in out.stdout.splitlines() if line.startswith('file '))
    duration, w, h, video, sound, primaries, gamma = line.split()[1:]
    return {'duration': float(duration), 'size': (int(w), int(h)), 'video': video, 'sound': sound,
            'primaries': primaries, 'gamma': gamma}


def pictures(path, folder):
    """How many pictures a written file's video holds: each decoded and written small to a raw file, one FRAME
    record a picture (mpv's own encode mode: no window)."""
    raw = folder / 'pictures.y4m'
    made = run([mpv(), '--no-config', '--msg-level=all=error', '--audio=no', '--hwdec=no', str(path),
                f'--vf=scale={SMALL[0]}:{SMALL[1]},format=yuv420p', f'--o={raw}', '--of=yuv4mpegpipe',
                '--ovc=rawvideo'])
    assert made.returncode == 0, made.stderr[-1000:]
    data = raw.read_bytes()
    record = len(b'FRAME') + 1 + SMALL[0] * SMALL[1] * 3 // 2
    count, rest = divmod(len(data) - data.index(bytes([10])) - 1, record)
    assert rest == 0 and count > 0, (len(data), record)
    return count


def test_the_output_writes_a_file_to_its_videos_end_with_sound(clip, tmp_path):
    """The build's output alone, as file_copy.command runs it: a picture a refresh at 60 Hz of a 24 fps clip with
    sound. The file is the output's (its size, HEVC, the SDR form), carries the sound and its progress is read; mpv
    ends with 0."""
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
    assert file['gamma'] == 'bt.1886' and file['primaries'] == 'bt.709'
    assert file['duration'] == pytest.approx(SECONDS, abs=0.1)
    # 47 frames of 2.5 refreshes and the refresh that shows the last frame: 118 (measured on this clip; with the
    # last frame's whole time, 120)
    assert pictures(target, tmp_path) in (118, 119, 120)


def test_an_encoder_that_cannot_write_ends_with_an_error_and_its_reason(clip, tmp_path):
    plan = F.Plan({**F.SET, **F.SDR_FORM}, 0.0, '')
    line = F.command(mpv(), clip, tmp_path / 'out.mkv', plan, (640, 360), 'x265')
    line[line.index('--ovc=libx265')] = '--ovc=no-such-encoder'
    made = run([*line, f'--msg-level={J.MESSAGES}', f"--log-file={tmp_path / 'mpv.log'}"])
    assert made.returncode != 0 and not (tmp_path / 'out.mkv').exists()
    assert 'no-such-encoder' in J.reason(tmp_path / 'mpv.log')             # mpv's first error names the cause


def test_the_copys_process_writes_the_players_picture_of_the_video(clip, tmp_path):
    """The whole copy: the planning player with a fresh player's settings, then the writing. The file is the
    video's length at the size asked, SDR, with the sound; its part is gone."""
    mpv()
    folder = tmp_path / 'job'
    folder.mkdir()
    target = tmp_path / 'copy.mkv'
    job = {'source': str(clip), 'target': str(target), 'kind': 'sdr', 'peak': 1000, 'rate': None, 'size': '1080p',
           'encoder': 'x265', 'track': 1, 'audio_offset': 0.0, 'aspect': 'no'}
    path = J.prepare(folder, ini_store(tmp_path / 'viewer.ini'), {}, job)
    root = Path(F.__file__).resolve().parents[1]
    made = subprocess.run([sys.executable, '-m', 'luxacris', '--local', '--copy', str(path)], cwd=root,
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=1500,
                          creationflags=FLAGS, stdin=subprocess.DEVNULL)
    said = [json.loads(line) for line in made.stdout.splitlines() if line.startswith('{')]
    assert made.returncode == 0 and said[-1] == {'stage': 'done'}, (said[-3:], made.stderr[-2000:])
    stages = [m['stage'] for m in said]
    assert stages[0] == 'preparing' and 'writing' in stages and 'failed' not in stages
    writing = [m for m in said if m['stage'] == 'writing']
    assert writing[-1]['size'] == [1920, 1080] and writing[-1]['duration'] == pytest.approx(SECONDS, abs=0.1)
    # the planning player asks its mpv for no option that is gone: the copy's log has no such line
    from luxacris import player_log
    log = (Path(player_log.folder()) / 'copy.log').read_text(encoding='utf-8', errors='replace')
    assert 'mpv started' in log and 'deprecated' not in log and 'was removed' not in log
    assert target.is_file() and not J.part_file(target).exists()
    file = read(target)
    assert file['size'] == (1920, 1080) and file['video'] == 'hevc' and file['sound'] == 'flac'
    assert file['duration'] == pytest.approx(SECONDS, abs=0.1) and pictures(target, tmp_path) == SECONDS * 24
    assert file['gamma'] == 'bt.1886' and file['primaries'] == 'bt.709'


def test_save_a_copy_in_the_player_writes_the_open_video(app, clip, tmp_path):
    """The menu's own way, in a real player: Save a copy… starts the copy's process with this player's settings,
    the row follows it, and the player still has its video when the file is there."""
    mpv()
    from luxacris import local_copy as L
    player = Player(app, tmp_path, clip)
    try:
        window = player.loaded(clip)
        feature = next(f for f in window.features if isinstance(f, L.CopyFeature))
        player.wait(lambda: feature.unavailable() is None, 30)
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
        assert file['duration'] == pytest.approx(SECONDS, abs=0.1) and pictures(target, tmp_path) == SECONDS * 24
    finally:
        player.close()
