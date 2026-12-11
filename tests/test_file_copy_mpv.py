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


def make_clip(folder, seconds, channels=2):
    video = write_y4m(folder / 'video.y4m', seconds=seconds, fps=24, width=320, height=180)
    sound = write_wav(folder / 'sound.wav', seconds=seconds, channels=channels)
    path = folder / 'clip.mkv'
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
    # status line above, so this run has none. The clip's frame rate is told: a file written by mpv carries none,
    # and mpv then knows no time for its last frame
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


def test_the_copys_process_writes_the_players_picture_of_the_video(clip, tmp_path):
    """The whole copy: the planning player with a fresh player's settings, then the writing. The file is the
    video's length from its start at the size asked, SDR, with the sound; its part is gone."""
    mpv()
    folder = tmp_path / 'job'
    folder.mkdir()
    target = tmp_path / 'copy.mkv'
    job = {'source': str(clip), 'target': str(target), 'kind': 'sdr', 'peak': 1000, 'rate': None, 'size': '1080p',
           'encoder': 'x265'}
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
        part = J.part_file(target)
        feature.ask_path = lambda: str(target)
        for stage in ('preparing', 'writing'):
            feature.save()
            folder = Path(feature.folder.name)
            if stage == 'writing':
                player.wait(lambda: (feature.message or {}).get('stage') == 'writing' or not feature.writing(), 300)
                assert feature.writing() and part.is_file(), feature.ended
            asked = time.monotonic()
            feature.cancel()
            assert time.monotonic() - asked < L.STOP_MS / 1000 - 2, stage
            assert not feature.writing() and feature.ended == 'Cancelled: nothing was saved.', (stage, feature.ended)
            assert not part.exists() and not target.exists() and not folder.exists(), stage
        assert window.loaded and window.backend.connected
    finally:
        player.close()
