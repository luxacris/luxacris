# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A processed copy's own process (luxacris.file_copy_job) without mpv: the job the player prepares, and how the
writing reads mpv and decides that a file is whole. The planning player and real writing:
tests/test_file_copy_mpv.py."""
import json
import types

import pytest

from luxacris import display_output as D, file_copy as F, file_copy_job as J
from luxacris.settings_check import ini_store

PLAN = F.Plan({'glsl-shaders': ['C:\\s\\one.glsl'], 'target-trc': 'bt.1886'}, 0.0, '')
JOB = {'source': 'C:\\films\\a.mkv', 'target': 'C:\\out\\a.mkv', 'kind': 'sdr', 'peak': 1000, 'rate': None,
       'size': '1080p', 'encoder': 'x265', 'track': 1, 'audio_offset': 0.0, 'aspect': 'no'}


class Mpv:
    """mpv as write() runs it: the lines it prints, its exit code."""
    pid = 0

    def __init__(self, out=(), err=(), code=0):
        self.stdout = [line.encode() + b'\r\n' for line in out]
        self.stderr = [line.encode() + b'\n' for line in err]
        self.code, self.killed, self.arguments = code, False, None

    def __call__(self, arguments, **_):
        self.arguments = arguments
        return self

    def kill(self):
        self.killed = True

    def wait(self):
        return self.code


@pytest.fixture(autouse=True)
def no_job(monkeypatch):
    from luxacris import child_jobs
    monkeypatch.setattr(child_jobs, 'contain_mpv', lambda pid: True)
    monkeypatch.setattr(J, 'cache_arguments', lambda: ['--gpu-shader-cache=yes'])
    monkeypatch.setattr(J, 'PROGRESS_S', 0.0)


def said(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


DREW = '[vo/gpu-next-lavc] The picture 1920x1080 at 0,0 of the 1920x1080 file'


def test_the_job_holds_the_viewers_settings_with_the_files_display(tmp_path):
    viewer = ini_store(tmp_path / 'viewer.ini')
    for key, value in (('picture/sharpen', 'on'), ('display/refresh_match', 'on'), ('display/hdr_switch', 'on'),
                       ('display/mode', 'auto'), ('view/auto_crop', True), ('previews/mode', 'on'),
                       ('queue/items', 'x.mkv')):
        viewer.setValue(key, value)
    presets = ini_store(tmp_path / 'viewer-presets.ini')
    presets.setValue('presets/mine', 'a')
    folder = tmp_path / 'job'
    folder.mkdir()
    path = J.prepare(folder, viewer, {'presets.ini': presets}, dict(JOB, kind='hdr', peak=1500))
    assert json.loads(path.read_text(encoding='utf-8')) == dict(JOB, kind='hdr', peak=1500)
    local = ini_store(folder / 'local.ini')
    assert local.value('picture/sharpen') == 'on'                           # the viewer's choices
    assert local.value('display/refresh_match') == 'off' and local.value('display/hdr_switch') == 'off'
    assert local.value('view/auto_crop') in (False, 'false') and local.value('previews/mode') == 'off'
    assert not local.value('queue/items')
    setup = D.load_display({key: local.value(f'display/{key}') for key in D.dump_display(D.DisplaySetup())})
    assert setup == F.file_setup(D.DisplaySetup(), 'hdr', 1500)             # the display is the file
    assert ini_store(folder / 'presets.ini').value('presets/mine') == 'a'
    # nothing of the viewer's is written
    assert viewer.value('display/refresh_match') == 'on' and viewer.value('queue/items') == 'x.mkv'


def test_a_planning_player_that_gave_up_or_holds_back_a_part_of_the_picture_ends_the_copy():
    # read()'s first questions, before anything is asked of mpv: the player's own record of what it left out
    whole = {'tier_steps': [], 'motion_slow': None, 'motion_fit': None, 'preparing': lambda: []}
    for left_out, why in (({'tier_steps': ['restore']}, 'gave up a step'), ({'motion_slow': 2}, 'gave up a step'),
                          ({'motion_fit': 1}, 'gave up a step'),
                          ({'preparing': lambda: ['Restore', 'Deband']}, 'left out Restore, Deband until prepared')):
        planner = J.Planner.__new__(J.Planner)
        planner.window, planner.job = types.SimpleNamespace(**{**whole, **left_out}), JOB
        with pytest.raises(J.Failed, match=why):
            planner.read((1920, 1080))


def write(tmp_path, mpv, text='', **more):
    (tmp_path / 'mpv.log').write_text(text, encoding='utf-8')
    return J.write('mpv.exe', JOB, PLAN, (1920, 1080), (1920, 1080), tmp_path / 'mpv.log', run=mpv, **more)


def test_a_whole_file_is_mpvs_0_the_planned_rectangle_and_no_shader_off(capsys, tmp_path):
    mpv = Mpv(out=[DREW, 'copy 0.000000 20.000000 ', 'copy 10.000000 20.000000 ', 'copy 20.000000 20.000000 '],
              err=['x265 [info]: frame I:      1, Avg QP:27.17  kb/s: 1944.96'])
    said_too = []
    write(tmp_path, mpv, log=said_too.append)
    # an encoder's own lines come apart from mpv's: none is read as progress or as a stopped shader
    assert sorted(said_too) == sorted([DREW, 'x265 [info]: frame I:      1, Avg QP:27.17  kb/s: 1944.96'])
    assert f"--log-file={tmp_path / 'mpv.log'}" in mpv.arguments
    assert mpv.arguments[:2] == ['mpv.exe', JOB['source']] and '--o=C:\\out\\a.mkv.part' in mpv.arguments
    assert '--gpu-shader-cache=yes' in mpv.arguments and f'--term-status-msg={J.STATUS}' in mpv.arguments
    assert f'--msg-level={J.MESSAGES}' in mpv.arguments and 'statusline=status' in J.MESSAGES
    assert said(capsys) == [{'stage': 'writing', 'position': p, 'duration': 20.0, 'size': [1920, 1080], 'motion': ''}
                            for p in (0.0, 10.0, 20.0)]


def test_progress_is_said_no_more_often_than_its_interval(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(J, 'PROGRESS_S', 3600.0)
    write(tmp_path, Mpv(out=[DREW, 'copy 0.000000 20.000000 ', 'copy 10.000000 20.000000 ',
                             'copy 20.000000 20.000000 ']))
    assert [m['position'] for m in said(capsys)] == [0.0]


LOG = '''[   0.004][v][cplayer] mpv v0.41.0
[   0.120][w][ffmpeg] flac: encoding as 24 bits-per-sample, more is considered experimental
[   0.311][e][encode] codec 'no-such' not found
[   0.312][f][cplayer] Could not open video_out
'''


def test_a_file_is_not_whole_when_mpv_fails_draws_elsewhere_or_a_shader_stops(capsys, tmp_path):
    # mpv's reason is its first error, read from its log: not a warning before it, not what followed from it
    with pytest.raises(J.Failed, match=r"ended with 3: codec 'no-such' not found \(encode\)$"):
        write(tmp_path, Mpv(out=[DREW, 'flac: encoding as 24 bits-per-sample', "codec 'no-such' not found"], code=3),
              LOG)
    with pytest.raises(J.Failed, match='ended with 2: no reason given'):
        write(tmp_path, Mpv(out=[DREW], code=2), LOG.split('[   0.311]')[0])
    assert J.reason(tmp_path / 'no-such.log') == ''                         # no log: no reason, nothing raised
    with pytest.raises(J.Failed, match=r'drawn at \(1920, 804\), not at \(1920, 1080\)'):
        write(tmp_path, Mpv(out=[DREW.replace('The picture 1920x1080', 'The picture 1920x804')]))
    with pytest.raises(J.Failed, match='drawn at None'):                    # the output never said where it drew
        write(tmp_path, Mpv(out=['copy 1.0 20.0 ']))
    capsys.readouterr()
    stopped = Mpv(out=[DREW, 'copy 1.000000 20.000000 ', 'copy 2.000000 20.000000 C:\\s\\one.glsl',
                       'copy 3.000000 20.000000 C:\\s\\one.glsl'])
    with pytest.raises(J.Failed, match=r'a shader stopped while the copy was written: C:\\s\\one.glsl'):
        write(tmp_path, stopped)
    assert stopped.killed and [m['position'] for m in said(capsys)] == [1.0]    # ended at once, nothing more said


def test_a_build_whose_output_does_not_serve_the_property_gives_no_verdict_on_shaders(capsys, tmp_path):
    write(tmp_path, Mpv(out=[DREW, 'copy 1.000000 20.000000 (unavailable)']))
    assert [m['position'] for m in said(capsys)] == [1.0]


def test_the_copy_is_written_beside_its_name_and_only_that_is_removed(tmp_path):
    target = tmp_path / 'film.mkv'
    target.write_bytes(b'the file of that name')
    part = J.part_file(target)
    assert part == tmp_path / 'film.mkv.part'
    part.write_bytes(b'half')
    J.remove(part)
    J.remove(part)                                                          # gone already: nothing to say
    assert not part.exists() and target.read_bytes() == b'the file of that name'


def test_messages_are_one_json_object_a_line(capsys):
    J.say('preparing')
    J.say('failed', why='the video did not open')
    assert said(capsys) == [{'stage': 'preparing'},
                            {'stage': 'failed', 'why': 'the video did not open'}]
