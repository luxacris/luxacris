# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""tests/kept_clips.py: a clip is made once and read after, by a later process and another checkout too, and other
arguments make another clip; a clip is its part moved into place once whole, and a make that fails leaves nothing; a
clip another maker put in place and holds open is used; an edit of the recipe's file or the writer makes the clip
again, and what of its name no run used for 30 days goes, not another name's; an encode runs the tool once, with the
clip in OUTPUT's place, and another build or argument makes another clip; the folder and its switch."""
import contextlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

import kept_clips
from kept_clips import OUTPUT

FLAGS = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
TESTS = Path(__file__).resolve().parent
HEADER = 'YUV4MPEG2 W4 H2 F24:1 Ip A1:1 C444\n'      # 24 bytes a frame
ON_FRAME = []               # called with each frame's number as grey makes it (the fixture on_frame)


def grey(level, frames):
    """A recipe: `frames` frames of 4x2 at `level`."""
    def frame(k):
        for call in ON_FRAME:
            call(k)
        return bytes([level]) * 24
    return HEADER, frames, frame


@pytest.fixture
def clips(tmp_path, monkeypatch):
    folder = tmp_path / 'clips'
    monkeypatch.setattr(kept_clips, 'TEST_CLIPS', str(folder))
    return folder


@pytest.fixture
def on_frame(monkeypatch):
    calls = []
    monkeypatch.setattr(sys.modules[__name__], 'ON_FRAME', calls)
    return calls


# a later run in another checkout: argv[1] holds its kept_clips.py and this file
LATER = '''import sys
sys.path.insert(0, sys.argv[1])
import kept_clips, test_kept_clips
made = []
test_kept_clips.ON_FRAME.append(made.append)
print(kept_clips.y4m('grey', test_kept_clips.grey, 16, 2).name, made)
'''


def test_a_clip_is_made_once_then_read_by_later_runs_and_other_checkouts(clips, on_frame, tmp_path):
    made = []
    on_frame.append(made.append)
    first = kept_clips.y4m('grey', grey, 16, 2)
    assert kept_clips.y4m('grey', grey, 16, 2) == first and made == [0, 1]
    other = kept_clips.y4m('grey', grey, 16, 3)
    assert kept_clips.y4m('grey', grey, 16, 3) == other != first and made == [0, 1, 0, 1, 2]
    assert re.fullmatch(r'grey-[0-9a-f]{16}\.kept\.y4m', first.name)
    assert first.read_bytes() == HEADER.encode() + (b'FRAME\n' + bytes([16]) * 24) * 2
    checkout = tmp_path / 'checkout'            # the same files at another path, with the other line endings
    checkout.mkdir()
    for module in (kept_clips.__file__, __file__):
        data = Path(module).read_bytes()
        flipped = data.replace(b'\r\n', b'\n') if b'\r\n' in data else data.replace(b'\n', b'\r\n')
        (checkout / Path(module).name).write_bytes(flipped)
    later = subprocess.run([sys.executable, '-c', LATER, str(checkout)], cwd=tmp_path, capture_output=True, text=True,
                           env={**os.environ, 'LUXACRIS_TEST_CLIPS': str(clips)}, check=True, creationflags=FLAGS)
    assert later.stdout.split() == [first.name, '[]'], later.stdout
    assert sorted(os.listdir(clips)) == sorted([first.name, other.name])


def test_a_clip_is_its_part_moved_into_place_once_whole_and_a_make_that_fails_leaves_nothing(clips, on_frame):
    seen = []
    on_frame.append(lambda k: seen.extend((name, os.stat(clips / name).st_ino) for name in os.listdir(clips)))
    clip = kept_clips.y4m('grey', grey, 16, 2)
    ((part, file_id),) = set(seen)              # while the frames are made: the part alone
    assert len(seen) == 2 and part.endswith(f'.{os.getpid()}.part.y4m') and clip.stat().st_ino == file_id

    def fail(k):
        if k:
            raise OSError('the disk is full')
    on_frame.append(fail)
    with pytest.raises(OSError, match='full'):
        kept_clips.y4m('grey', grey, 16, 3)
    assert os.listdir(clips) == [clip.name]


def test_a_clip_another_maker_put_in_place_and_holds_open_is_used(clips, on_frame):
    """On Windows a clip open in another process (its maker's mpv) cannot be replaced."""
    path = kept_clips.y4m('grey', grey, 16, 1)
    whole = path.read_bytes()
    path.unlink()
    with contextlib.ExitStack() as held:
        def other_maker(k):             # as this maker writes its part
            path.write_bytes(whole)
            held.enter_context(open(path, 'rb'))
        on_frame.append(other_maker)
        assert kept_clips.y4m('grey', grey, 16, 1) == path
        assert os.listdir(clips) == [path.name]


RECIPE = "def flat(level):\n    return 'YUV4MPEG2 W4 H2 F24:1 Ip A1:1 C444\\n', 1, lambda k: bytes([level]) * 24\n"


def test_an_edit_of_the_recipe_or_the_writer_makes_the_clip_again_and_what_no_run_used_for_30_days_goes(
        clips, tmp_path, monkeypatch):
    source = tmp_path / 'recipes.py'
    source.write_text(RECIPE)
    scope = {}
    exec(compile(RECIPE, str(source), 'exec'), scope)
    first = kept_clips.y4m('flat', scope['flat'], 16)
    part, other = clips / 'flat-0123456789abcdef.kept.4321.part.y4m', clips / 'flat-2-0123456789abcdef.kept.y4m'
    recent = clips / 'flat-fedcba9876543210.kept.y4m'      # another version of the name, last used a day ago
    for path in (part, other, recent):          # a killed run's part of the name, another name's clip
        path.write_bytes(b'')
    month_ago = time.time() - 31 * 24 * 3600
    for path, used in ((first, month_ago), (part, month_ago), (other, month_ago), (recent, time.time() - 24 * 3600)):
        os.utime(path, (used, used))
    assert kept_clips.y4m('flat', scope['flat'], 16) == first          # a use
    source.write_text(RECIPE + '# an edit\n')
    second = kept_clips.y4m('flat', scope['flat'], 16)
    assert sorted(os.listdir(clips)) == sorted([first.name, second.name, other.name, recent.name])
    os.utime(first, (month_ago, month_ago))
    writer = tmp_path / 'kept_clips.py'
    writer.write_text(Path(kept_clips.__file__).read_text(encoding='utf-8') + '# an edit\n', encoding='utf-8')
    monkeypatch.setattr(kept_clips, '__file__', str(writer))
    third = kept_clips.y4m('flat', scope['flat'], 16)
    assert len({first, second, third}) == 3
    assert sorted(os.listdir(clips)) == sorted([second.name, third.name, other.name, recent.name])


def test_an_encode_runs_once_with_the_clip_in_outputs_place_and_another_build_or_argument_makes_another(
        clips, tmp_path, monkeypatch):
    runs = []

    def run(command, **options):                # FFmpeg: its last argument the output
        runs.append((command, options))
        Path(command[-1]).write_text(command[-2])
    monkeypatch.setattr(kept_clips, 'subprocess', SimpleNamespace(run=run, CREATE_NO_WINDOW=FLAGS))
    tool = tmp_path / 'ffmpeg.exe'
    tool.write_bytes(b'a build')

    def encoded(text):
        return kept_clips.encoded('out.mkv', str(tool), ['-i', text, OUTPUT], timeout=7)
    first = encoded('one')
    assert encoded('one') == first and first.read_text() == 'one' and len(runs) == 1 and runs[0][0][0] == str(tool)
    assert runs[0][1] == {'check': True, 'creationflags': FLAGS, 'timeout': 7}
    assert re.fullmatch(r'out-[0-9a-f]{16}\.kept\.mkv', first.name)
    copy = shutil.copy2(tool, tmp_path / 'ffmpeg-elsewhere.exe')     # the same build at another checkout's path
    assert kept_clips.encoded('out.mkv', str(copy), ['-i', 'one', OUTPUT]) == first and len(runs) == 1
    second = encoded('two')
    tool.write_bytes(b'another build')
    third = encoded('two')
    assert third.read_text() == 'two' and len({first, second, third}) == 3


def test_the_folder_is_the_tests_own_under_temp_unless_the_switch_moves_it(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != 'LUXACRIS_TEST_CLIPS'}

    def folder(**extra):
        return subprocess.run([sys.executable, '-c', 'import kept_clips; print(kept_clips.TEST_CLIPS)'], cwd=TESTS,
                              env={**env, **extra}, capture_output=True, text=True, check=True,
                              creationflags=FLAGS).stdout.strip()
    assert folder(TEMP=str(tmp_path)) == str(tmp_path / 'LuxAcris-tests' / 'Clips')
    assert folder(TEMP=str(tmp_path), LUXACRIS_TEST_CLIPS=str(tmp_path / 'moved')) == str(tmp_path / 'moved')
