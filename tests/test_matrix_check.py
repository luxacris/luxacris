# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""luxacris/matrix_check.py without mpv: the rule for "another picture" and "slower", each verdict from a
faked run, what is kept per GPU and driver, and how matrix_cores follows it. The real check on this GPU is
tests/test_matrix_check_mpv.py; the local player's part is in tests/test_gpu_prepare.py."""
import dataclasses
import json
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage

from conftest import styled_app
from luxacris import matrix_check as check
from luxacris import matrix_cores as MC
from luxacris import mpv_probe, plugin_shaders

RTX = MC.Device('NVIDIA GeForce RTX 4070', MC.NVIDIA, 0x2786, True, True, ((16, 16, 16, 0, 0, 1, 1, 3),), 'vulkan', 2400)
RADEON = MC.Device('AMD Radeon RX 9070 XT', MC.AMD, 0x7550, True, True, (), 'vulkan', 9)
MATRIX_SECONDS = {('restore', False): 1.4, ('restore', True): 0.8, ('double', False): 11.0, ('double', True): 6.0}
SMALL = (5, 3)              # the faked windows: the pictures are compared sample by sample
PLUGINS = (('restore', SMALL), ('double', SMALL))
BOTH = {'restore': {'plain_ms': 1.4, 'matrix_ms': 0.8}, 'double': {'plain_ms': 11.0, 'matrix_ms': 6.0}}


def png(path, changes=(), size=(5, 3), value=100):
    """A grey picture of an odd width (its rows are padded in memory) with `changes`: (x, y, value)."""
    image = QImage(size[0], size[1], QImage.Format.Format_RGB888)
    image.fill(QColor(value, value, value))
    for x, y, other in changes:
        image.setPixelColor(x, y, QColor(other, value, value))
    assert image.save(str(path))


class FakeRun:
    """mpv_probe.run in place of mpv. `plan`: (plugin, matrix) -> a list of what each run of it gives in turn
    (the last one again after that): a dict of 'ms', 'changes' (the picture's), 'reason', 'context', 'passes'
    (False: none ran), 'other' (the other variant's passes ran), 'timed' (False: no time for them), 'shot'
    (False: no picture file), 'saved' (what mpv says of the picture), 'picture' (its size, not the window's),
    'at' (where the clip ended), 'exit', 'failed' (with reason 'failed'), 'gpu' (the device mpv's log names;
    'log' False: no log; 'id' False: a log without the device's ID), 'untimed' (one of its passes has no time),
    'named' (False: mpv's result has no pass list), 'set' (an event set during the run)."""

    def __init__(self, plan=None):
        self.plan = plan or {}
        self.calls = []

    def __call__(self, mpv, clip, args, size=None, paused=None, play=None, timeout=None, shot=None, cancel=None,
                 log_file=None):
        shader = Path(next(a for a in args if a.startswith('--glsl-shaders='))[len('--glsl-shaders='):])
        plugin = 'restore' if shader.name.startswith('rca-') else 'double'
        matrix = '-mma-' in shader.name
        runs = self.plan.get((plugin, matrix)) or [{}]
        done = sum(1 for call in self.calls if call['key'] == (plugin, matrix))
        step = runs[min(done, len(runs) - 1)]
        self.calls.append({'key': (plugin, matrix), 'mpv': mpv, 'clip': clip, 'args': list(args), 'size': size,
                           'paused': paused, 'play': play, 'timeout': timeout, 'shot': shot, 'cancel': cancel,
                           'shader': shader.is_file(), 'log': log_file})
        if step.get('set') is not None:
            step['set'].set()
        if step.get('shot', True):
            png(shot, step.get('changes', ()), step.get('picture', size))
        if step.get('log', True):
            gpu = step.get('gpu', RTX)
            Path(log_file).write_text(
                '[   0.011][v][vo/gpu-next] Initializing GPU context\n'
                f'[   0.120][v][vo/gpu-next/libplacebo]     Device Name: {gpu.name}\n'
                + (f'[   0.120][v][vo/gpu-next/libplacebo]     Device ID: {gpu.vendor:x}:{gpu.device_id:x}\n'
                   if step.get('id', True) else '') +
                f'[   0.120][v][vo/gpu-next/libplacebo]     Driver version: {gpu.driver:x}\n'
                '[   0.120][v][vo/gpu-next/libplacebo]     Driver info: 1.2.3\n', encoding='utf-8')
        tag = ' mma' if matrix != bool(step.get('other')) else ''
        name = 'RCA C L0' if plugin == 'restore' else 'DBL L0'
        ms = step.get('ms', MATRIX_SECONDS[(plugin, matrix)]) if step.get('timed', True) else 0
        passes = [] if step.get('passes') is False else [
            {'desc': f'{name}{tag}', 'avg': ms * 0.75e6, 'last': 1, 'peak': 2},
            {'desc': f'{name}b{tag}', 'avg': 0 if step.get('untimed') else ms * 0.25e6, 'last': 1, 'peak': 2},
            {'desc': 'upscaling', 'avg': 9e6}]
        result = {'reason': step.get('reason', 'end'), 'exit': step.get('exit', 0),
                  'shot': step.get('saved', step.get('shot', True)), 'time-pos': step.get('at', 0.958333),
                  'current-gpu-context': step.get('context', 'winvk'),
                  'vo-passes': {'fresh': passes, 'redraw': [{'desc': f'{name}{tag}', 'avg': 50e6}]}}
        if 'failed' in step:
            result['failed'] = step['failed']
        if step.get('named') is False:
            del result['vo-passes']
        return result


@pytest.fixture
def clip(tmp_path):
    path = tmp_path / 'clip.mkv'
    path.write_bytes(b'clip')
    return path


def verdict_of(tmp_path, clip, plan=None, **kwargs):
    run = FakeRun(plan)
    kwargs.setdefault('plugins', PLUGINS)
    return check.check('mpv.exe', clip, tmp_path / 'work', run=run, **kwargs), run


# ---------------------------------------------------------------- the pictures
def test_a_pictures_pixels_are_its_rgb_bytes_row_by_row(tmp_path):
    png(tmp_path / 'a.png', [(0, 0, 7), (4, 2, 9)])
    data, size = check.pixels(tmp_path / 'a.png')
    assert size == (5, 3) and len(data) == 5 * 3 * 3
    assert data[:3] == bytes([7, 100, 100]) and data[-3:] == bytes([9, 100, 100]) and data[3:6] == bytes([100] * 3)
    assert check.pixels(tmp_path / 'missing.png') == (None, (0, 0))


def test_the_difference_is_the_mean_and_the_largest():
    assert check.difference(bytes([10, 20, 30, 40]), bytes([10, 20, 30, 40])) == (0.0, 0)
    assert check.difference(bytes([10, 20, 30, 40]), bytes([12, 20, 25, 40])) == (7 / 4, 5)
    assert check.difference(bytes([10, 20]), bytes([10, 20, 30])) is None       # other sizes
    assert check.difference(None, bytes([1])) is None and check.difference(b'', b'') is None


@pytest.mark.parametrize('found, other', [
    ((0.0, 0), False), ((0.0008, 1), False),            # as measured on a sound GPU
    ((0.0001, check.MAX_CODES), False), ((0.0001, check.MAX_CODES + 1), True),      # one sample too far
    ((check.MEAN_CODES, 1), False), ((check.MEAN_CODES * 1.01, 1), True),           # the whole picture a little off
    ((0.45, check.MAX_CODES), False), ((1.0, 1), True),     # half a code on average: below what 8 bits show
    ((0.038, 23), True),                                # the smallest fault measured
    ((0.0, 4), False), ((0.0, 5), True), ((0.5, 1), False), ((0.51, 1), True),      # the limits as shipped
    (None, True)])
def test_another_picture_is_a_sample_too_far_or_a_mean_too_high(found, other):
    assert check.differs(found) is other


# ---------------------------------------------------------------- one run
def test_a_run_plays_a_second_of_the_clip_on_vulkan_without_a_decoder_of_the_gpu(tmp_path, clip):
    run = FakeRun()
    plain = check.measure('mpv.exe', clip, 'restore', SMALL, False, tmp_path, run=run)
    matrix = check.measure('mpv.exe', clip, 'restore', SMALL, True, tmp_path, run=run)
    assert plain.ran and matrix.ran and plain.size == SMALL and not plain.broke
    assert plain.at == matrix.at == 0.958333    # where the clip ended: its last frame before one second
    # the plugin's own fresh passes, averaged: not mpv's other passes, not a redraw's
    assert plain.ms == pytest.approx(1.4) and matrix.ms == pytest.approx(0.8)
    first, second = run.calls
    for option in ('--vo=gpu-next', '--gpu-api=vulkan', '--hwdec=no', '--dither=no', '--dither-depth=8', '--end=1.0',
                   '--framedrop=no'):
        assert option in first['args'], option
    assert first['key'] == ('restore', False) and second['key'] == ('restore', True)
    assert first['shader'] and second['shader']                 # the shader files were written before the run
    assert (first['size'], first['paused'], first['mpv'], first['clip']) == (SMALL, False, 'mpv.exe', clip)
    assert first['timeout'] == check.TIMEOUT > check.PLAY       # the probe's own limit comes after the play's
    assert first['shot'] != second['shot'] and first['log'] != second['log']
    # ten times the second it plays: a run that takes longer did not get to the clip's end
    assert first['play'] == check.PLAY == 10 * check.SECONDS
    assert check.PLUGINS == (('restore', (1920, 1080)), ('double', (3840, 2160)))


@pytest.mark.parametrize('step, why, broke', [
    ({'reason': 'timeout'}, 'mpv ended with "timeout", exit code 0', True),
    ({'reason': 'played'}, 'mpv ended with "played", exit code 0', True),      # ten seconds were not enough
    ({'reason': 'no result', 'exit': 1}, 'mpv ended with "no result", exit code 1', True),      # killed, or it crashed
    # mpv quits with 0 only as its script tells it to, after the result: that was lost on the way, not the run
    ({'reason': 'no result'}, 'the run left no result', False),
    ({'reason': 'no result', 'exit': None}, 'mpv ended with "no result", exit code None', True),    # no code: not 0
    # mpv_probe's script could not write what it read: nothing is known of the run, so nothing went wrong in it
    ({'reason': 'no result: Permission denied'}, 'the run could not be read (Permission denied)', False),
    ({'exit': 7}, 'mpv ended with "end", exit code 7', True),
    ({'exit': None}, 'mpv ended with "end", exit code None', True),
    ({'reason': 'failed', 'failed': 'no window'}, 'mpv did not start (no window)', False),
    ({'context': 'd3d11'}, 'mpv rendered with d3d11', False),
    ({'context': 'd3d11', 'reason': 'timeout'}, 'mpv rendered with d3d11', False),     # where, before how it ended
    ({'context': None}, 'mpv rendered with no renderer', False),
    ({'context': None, 'reason': 'timeout'}, 'mpv ended with "timeout", exit code 0', True),
    ({'passes': False}, 'its passes did not run', True),
    ({'named': False}, 'mpv did not say which passes ran', False),             # no list is not an empty list
    # a run that did not play the clip says nothing of its passes either: the end comes first
    ({'passes': False, 'at': 0.125}, 'the clip ended early, at 0.125 s', False),
    ({'named': False, 'at': 0.125}, 'the clip ended early, at 0.125 s', False),
    ({'passes': False, 'at': None}, 'mpv did not say where the clip ended', False),
    ({'shot': False, 'at': 0.125}, 'the clip ended early, at 0.125 s', False),
    ({'other': True}, 'the other variant ran', False),
    ({'timed': False}, 'its passes were not all timed', False),
    ({'untimed': True}, 'its passes were not all timed', False),               # one pass of two: the sum looks fast
    ({'at': 0.125}, 'the clip ended early, at 0.125 s', False),                # 'end', but not the clip's
    ({'at': 0.9499}, 'the clip ended early, at 0.950 s', False),
    ({'shot': False}, 'no picture was saved', False),
    ({'saved': False}, 'no picture was saved', False),                         # a file is there, mpv saved none
    ({'saved': None}, 'no picture was saved', False),
    ({'picture': (3, 5)}, "the picture is 3×5, not the window's 5×3", False),  # as many samples, another shape
    ({'at': None}, 'mpv did not say where the clip ended', False),
    ({'at': True}, 'mpv did not say where the clip ended', False)])
@pytest.mark.parametrize('matrix', [False, True])
def test_a_run_that_did_not_show_the_variant_asked_for_is_no_reading(tmp_path, clip, step, why, broke, matrix):
    """What a run must show before it counts; `broke` tells a run that went wrong (mpv did not get to the
    clip's end, the plugin's passes did not run) from one that could not be read."""
    reading = check.measure('mpv.exe', clip, 'restore', SMALL, matrix, tmp_path,
                            run=FakeRun({('restore', matrix): [step]}))
    assert not reading.ran and reading.why == why and reading.picture is None and reading.broke is broke


def test_a_run_with_everything_wrong_at_once_is_no_reading(tmp_path, clip):
    """mpv stopped by the clock an eighth into the clip, left with a code, saved no picture and timed nothing,
    while a readable picture lay where it would have saved one."""
    folder = tmp_path / 'restore-matrix'
    step = {'reason': 'played', 'at': 0.125, 'exit': 7, 'saved': False, 'timed': False}
    reading = check.measure('mpv.exe', clip, 'restore', SMALL, True, tmp_path, run=FakeRun({('restore', True): [step]}))
    assert (folder / 'last.png').is_file() and not reading.ran and reading.broke


@pytest.mark.parametrize('step, where', [
    ({}, None),
    ({'gpu': RADEON}, 'AMD Radeon RX 9070 XT (1002:7550, driver 9 · 1.2.3)'),
    ({'gpu': RADEON, 'reason': 'timeout'}, 'AMD Radeon RX 9070 XT (1002:7550, driver 9 · 1.2.3)'),
    ({'gpu': dataclasses.replace(RTX, driver=2500)}, 'NVIDIA GeForce RTX 4070 (10de:2786, driver 9c4 · 1.2.3)'),
    ({'gpu': dataclasses.replace(RTX, name='NVIDIA GeForce RTX 4090')},
     'NVIDIA GeForce RTX 4090 (10de:2786, driver 960 · 1.2.3)'),
    # a name that only begins like this GPU's, and this name on another device
    ({'gpu': dataclasses.replace(RTX, name='NVIDIA GeForce RTX 4070 Ti')},
     'NVIDIA GeForce RTX 4070 Ti (10de:2786, driver 960 · 1.2.3)'),
    ({'gpu': dataclasses.replace(RTX, device_id=0x2787)}, 'NVIDIA GeForce RTX 4070 (10de:2787, driver 960 · 1.2.3)'),
    ({'gpu': dataclasses.replace(RTX, vendor=MC.AMD)}, 'NVIDIA GeForce RTX 4070 (1002:2786, driver 960 · 1.2.3)'),
    ({'id': False}, 'NVIDIA GeForce RTX 4070 (no ID, driver 960 · 1.2.3)'),
    ({'log': False}, 'a GPU its log does not name')])
def test_a_run_counts_only_on_the_gpu_and_driver_the_verdict_is_for(tmp_path, clip, step, where):
    """mpv picks its Vulkan device itself; its log names it, with its ID and driver. On a PC with two GPUs it
    may be another than the one matrix_cores' probe named: that run says nothing of this one, however it
    ended."""
    reading = check.measure('mpv.exe', clip, 'restore', SMALL, True, tmp_path, run=FakeRun({('restore', True): [step]}),
                            device=RTX)
    if where is None:
        assert reading.ran
        return
    assert not reading.ran and not reading.broke
    assert reading.why == f'mpv rendered on {where}, not on NVIDIA GeForce RTX 4070 (10de:2786, driver 960)'
    # without a device to hold it to (a caller of its own), the run counts
    step = {key: value for key, value in step.items() if key != 'reason'}
    assert check.measure('mpv.exe', clip, 'restore', SMALL, True, tmp_path / 'b',
                         run=FakeRun({('restore', True): [step]})).ran


def test_a_device_id_is_compared_as_a_number(tmp_path, clip):
    """mpv's log writes the ID in hex without leading zeros ('10de:abc'); the store's key has four digits."""
    low = dataclasses.replace(RTX, device_id=0x0abc)
    run = FakeRun({('restore', True): [{'gpu': low}]})
    assert check.measure('mpv.exe', clip, 'restore', SMALL, True, tmp_path, run=run, device=low).ran
    assert ' Device ID: 10de:abc\n' in Path(run.calls[0]['log']).read_text(encoding='utf-8')
    assert check.gpu_key(low) == '10de:0abc'
    other = check.measure('mpv.exe', clip, 'restore', SMALL, True, tmp_path / 'b',
                          run=FakeRun({('restore', True): [{'gpu': low}]}),
                          device=dataclasses.replace(low, device_id=0x1abc))
    assert not other.ran and '(10de:abc, driver 960 · 1.2.3), not on NVIDIA GeForce RTX 4070 (10de:1abc' in other.why


def test_a_second_measurement_never_reads_the_first_ones_picture_or_log(tmp_path, clip):
    run = FakeRun({('restore', False): [{}, {'shot': False}, {'log': False}]})
    assert check.measure('mpv.exe', clip, 'restore', SMALL, False, tmp_path, run=run, device=RTX).ran
    assert not check.measure('mpv.exe', clip, 'restore', SMALL, False, tmp_path, run=run, device=RTX).ran
    third = check.measure('mpv.exe', clip, 'restore', SMALL, False, tmp_path, run=run, device=RTX)
    assert third.why.startswith('mpv rendered on a GPU its log does not name')


# ---------------------------------------------------------------- the verdict
def test_a_sound_gpu_keeps_its_matrix_cores(tmp_path, clip):
    verdict, run = verdict_of(tmp_path, clip, {('restore', True): [{'changes': [(1, 1, 101)]}]})
    assert verdict.state == check.OK and verdict.ok and verdict.decided and verdict.reason() == ''
    assert [call['key'] for call in run.calls] == [('restore', False), ('restore', True), ('double', False),
                                                   ('double', True)]
    assert [call['size'] for call in run.calls] == [SMALL] * 4
    assert verdict.numbers == {'restore': {'plain_ms': 1.4, 'matrix_ms': 0.8, 'mean': round(1 / 45, 5), 'max': 1},
                               'double': {'plain_ms': 11.0, 'matrix_ms': 6.0, 'mean': 0.0, 'max': 0}}
    assert check.summary(verdict) == ('Restore 0.80 ms against 1.40 ms, pictures up to 1 of 255 apart; '
                                      'Double 6.00 ms against 11.00 ms, pictures up to 0 of 255 apart')


@pytest.mark.parametrize('plugin, label', [('restore', 'Restore'), ('double', 'Double')])
def test_a_matrix_picture_that_differs_turns_them_off(tmp_path, clip, plugin, label):
    far = 100 + check.MAX_CODES + 1
    verdict, run = verdict_of(tmp_path, clip, {(plugin, True): [{'changes': [(2, 1, far)]}]})
    assert verdict.state == check.DIFFERS and not verdict.ok and verdict.decided and verdict.plugin == plugin
    assert verdict.reason() == f"in {label} their picture differs from the plain passes'"
    assert verdict.why == f'{label}: up to {check.MAX_CODES + 1} of 255 apart, {(check.MAX_CODES + 1) / 45:.3f} on average'
    # nothing is measured after the verdict: Double not at all when Restore differs
    assert run.calls[-1]['key'] == (plugin, True) and len(run.calls) == (2 if plugin == 'restore' else 4)


def test_matrix_passes_slower_twice_in_a_row_leave_that_plugin_its_plain_passes(tmp_path, clip):
    verdict, run = verdict_of(tmp_path, clip, {('restore', True): [{'ms': 1.9}, {'ms': 2.0}]})
    # the GPU's matrix cores stay: the picture was the plain passes'. Restore's plain passes run.
    assert verdict.state == check.OK and verdict.ok and verdict.reason() == '' and verdict.plugin == ''
    assert verdict.slower == ('restore',)
    assert verdict.slow() == {'restore': 'in Restore they are slower than the plain passes here'}
    assert verdict.why == 'Restore: 2.00 ms against 1.40 ms'
    # and Double is measured all the same: its matrix passes are its own
    assert [call['key'] for call in run.calls] == [('restore', False), ('restore', True)] * 2 + [('double', False),
                                                                                              ('double', True)]
    assert verdict.numbers['restore']['matrix_ms'] == 2.0 and verdict.numbers['double']['matrix_ms'] == 6.0


def test_each_plugin_is_slower_or_not_for_itself(tmp_path, clip):
    verdict, run = verdict_of(tmp_path, clip, {('double', True): [{'ms': 15.0}]})
    assert verdict.ok and verdict.slower == ('double',) and list(verdict.numbers) == ['restore', 'double']
    assert verdict.slow() == {'double': 'in Double they are slower than the plain passes here'}
    assert verdict.why == 'Double: 15.00 ms against 11.00 ms'
    verdict, run = verdict_of(tmp_path / 'b', clip, {('restore', True): [{'ms': 2.0}], ('double', True): [{'ms': 15.0}]})
    assert verdict.ok and verdict.slower == ('restore', 'double') and len(run.calls) == 8
    assert verdict.why == 'Restore: 2.00 ms against 1.40 ms; Double: 15.00 ms against 11.00 ms'
    assert check.labels(verdict.slower) == 'Restore and Double' and check.labels(('double',)) == 'Double'


def test_a_picture_that_differs_in_the_second_plugin_is_the_gpus_verdict_whatever_the_first_ones_time(tmp_path, clip):
    far = 100 + check.MAX_CODES + 1
    verdict, run = verdict_of(tmp_path, clip, {('restore', True): [{'ms': 2.0}],
                                               ('double', True): [{'changes': [(2, 1, far)]}]})
    assert verdict.state == check.DIFFERS and verdict.plugin == 'double' and verdict.slower == ()


def test_slower_once_is_measured_again_and_is_no_verdict(tmp_path, clip):
    verdict, run = verdict_of(tmp_path, clip, {('restore', True): [{'ms': 1.9}, {'ms': 0.9}]})
    assert verdict.ok and verdict.numbers['restore']['matrix_ms'] == 0.9 and verdict.slower == ()
    assert verdict.why == '' and len(run.calls) == 6                  # Restore twice, then Double


@pytest.mark.parametrize('ms, slower', [(1.4, False), (1.8, False), (1.85, True)])
def test_within_three_tenths_of_the_plain_passes_time_is_not_slower(tmp_path, clip, ms, slower):
    """Two runs of the same passes read up to 26 % apart on the GPU measured: a matrix reading within
    SLOWER_BY of the plain one (1.4 ms here: up to 1.82) is no slower GPU path, only noise."""
    assert check.SLOWER_BY == 0.30
    verdict, run = verdict_of(tmp_path, clip, {('restore', True): [{'ms': ms}]})
    assert verdict.ok and verdict.numbers['restore']['matrix_ms'] == ms
    assert (verdict.slower == ('restore',)) is slower and len(run.calls) == (6 if slower else 4)


def test_the_limits_are_the_ones_the_texts_give():
    assert (check.MAX_CODES, check.MEAN_CODES, check.SAME_FRAME, check.END) == (4, 0.5, 0.001, 0.95)
    assert (check.ROUNDS, check.TRIES, check.SECONDS) == (3, 2, 1.0)
    assert check.BAD == ('differs', 'failed')


def test_matrix_passes_that_do_not_run_twice_in_a_row_turn_them_off(tmp_path, clip):
    verdict, run = verdict_of(tmp_path, clip, {('double', True): [{'passes': False}]})
    assert verdict.state == check.FAILED and verdict.reason() == 'in Double they did not get through the check'
    assert verdict.why == "Double's matrix passes: its passes did not run" and verdict.plugin == 'double'
    assert [call['key'] for call in run.calls][2:] == [('double', False), ('double', True)] * 2


def test_matrix_passes_that_did_not_run_once_are_measured_again(tmp_path, clip):
    verdict, run = verdict_of(tmp_path, clip, {('restore', True): [{'reason': 'timeout'}, {}]})
    assert verdict.ok and len(run.calls) == 6


def test_a_failed_run_and_a_slower_one_are_each_measured_once_more(tmp_path, clip):
    verdict, run = verdict_of(tmp_path, clip, {('restore', True): [{'passes': False}, {'ms': 2.0}, {'ms': 2.0}]})
    assert verdict.ok and verdict.slower == ('restore',) and len(run.calls) == 8
    verdict, run = verdict_of(tmp_path / 'b', clip, {('restore', True): [{'ms': 2.0}, {'passes': False},
                                                                        {'passes': False}]})
    assert verdict.state == check.FAILED and len(run.calls) == 6


@pytest.mark.parametrize('steps, why', [
    ([{'passes': False}, {'ms': 2.0}, {'passes': False}], "Restore's matrix passes: its passes did not run"),
    ([{'ms': 2.0}, {'passes': False}, {'ms': 2.0}], 'Restore: 2.00 ms against 1.40 ms'),
    ([{'ms': 2.0}, {'shot': False}, {'ms': 2.0}], 'Restore: 2.00 ms against 1.40 ms'),     # nor around an unread one
    ([{'passes': False}, {'shot': False}, {'passes': False}], "Restore's matrix passes: its passes did not run")])
def test_twice_is_twice_in_a_row_or_the_check_could_not_tell(tmp_path, clip, steps, why):
    """Failed, slower, failed: neither happened twice in a row, and three measurements are the most."""
    verdict, run = verdict_of(tmp_path, clip, {('restore', True): steps})
    assert verdict.state == check.UNKNOWN and not verdict.decided and not verdict.cancelled
    assert verdict.why == f'{why}; 3 measurements, no two in a row that agree'
    assert len(run.calls) == 2 * check.ROUNDS == 6          # and Double is not measured


@pytest.mark.parametrize('step, why', [
    ({'shot': False}, "Restore's matrix passes: no picture was saved"),
    ({'context': 'd3d11'}, "Restore's matrix passes: mpv rendered with d3d11"),
    ({'gpu': RADEON}, "Restore's matrix passes: mpv rendered on AMD Radeon RX 9070 XT (1002:7550, driver 9 · 1.2.3), "
                      "not on NVIDIA GeForce RTX 4070 (10de:2786, driver 960)"),
    # another GPU, and the run did not get to the clip's end there: still nothing about this one
    ({'gpu': RADEON, 'reason': 'timeout'},
     "Restore's matrix passes: mpv rendered on AMD Radeon RX 9070 XT (1002:7550, driver 9 · 1.2.3), "
     "not on NVIDIA GeForce RTX 4070 (10de:2786, driver 960)"),
    # the probe could not write its result: nothing is known of the run
    ({'reason': 'no result: Permission denied'}, "Restore's matrix passes: the run could not be read (Permission denied)"),
    # nor read it: mpv left with 0 and no result; it named no passes; it did not play the clip and named none
    ({'reason': 'no result'}, "Restore's matrix passes: the run left no result"),
    ({'named': False}, "Restore's matrix passes: mpv did not say which passes ran"),
    ({'passes': False, 'at': 0.125}, "Restore's matrix passes: the clip ended early, at 0.125 s"),
    # one of the two passes without a time: their sum would read 0.6 ms
    ({'untimed': True, 'ms': 2.0}, "Restore's matrix passes: its passes were not all timed"),
    ({'at': 0.97, 'changes': [(2, 1, 112)]}, 'Restore: the two runs ended on other frames (0.958 s and 0.970 s)')])
def test_a_matrix_run_that_could_not_be_read_is_no_verdict_on_the_matrix_cores(tmp_path, clip, step, why):
    """No picture, another renderer or GPU, a result that could not be written, a pass without a time, another
    frame of the clip (whose picture differs, as two frames do): nothing was seen of the matrix passes, so they
    are neither failed nor another picture."""
    verdict, run = verdict_of(tmp_path, clip, {('restore', True): [step]}, device=RTX)
    assert verdict.state == check.UNKNOWN and verdict.why == f'{why}; 3 measurements, no two in a row that agree'
    assert verdict.numbers == {} and len(run.calls) == 6
    # once, and read the next time: no verdict of it
    verdict, run = verdict_of(tmp_path / 'b', clip, {('restore', True): [step, {}]}, device=RTX)
    assert verdict.ok and len(run.calls) == 6


def test_a_clip_that_ends_early_is_no_reading_of_either_variant(tmp_path, clip):
    """Both runs at the same early time agree with each other, but it is not the picture the check is of."""
    early = [{'at': 0.125}]
    verdict, run = verdict_of(tmp_path, clip, {('restore', False): early, ('restore', True): early})
    assert verdict.state == check.UNKNOWN and len(run.calls) == 1
    assert verdict.why == "Restore's plain passes: the clip ended early, at 0.125 s"


def test_the_frames_are_the_same_within_a_thousandth_of_a_second(tmp_path, clip):
    verdict, _ = verdict_of(tmp_path, clip, {('restore', True): [{'at': 0.958333 + 0.0009}]})
    assert verdict.ok
    verdict, _ = verdict_of(tmp_path / 'b', clip, {('restore', True): [{'at': 0.958333 - 0.0011}]})
    assert verdict.state == check.UNKNOWN


def test_the_check_holds_every_run_to_the_device(tmp_path, clip):
    verdict, run = verdict_of(tmp_path, clip, {('double', False): [{'gpu': RADEON}]}, device=RTX)
    assert verdict.state == check.UNKNOWN and verdict.why.startswith("Double's plain passes: mpv rendered on AMD")
    assert list(verdict.numbers) == ['restore'] and len(run.calls) == 3


def test_plain_passes_that_do_not_run_are_no_verdict_on_the_matrix_cores(tmp_path, clip):
    verdict, run = verdict_of(tmp_path, clip, {('restore', False): [{'reason': 'no result', 'exit': 1}]})
    assert verdict.state == check.UNKNOWN and not verdict.decided and not verdict.ok and not verdict.cancelled
    assert verdict.why == 'Restore\'s plain passes: mpv ended with "no result", exit code 1' and len(run.calls) == 1
    assert verdict.reason() == ''


def test_without_the_clip_or_mpv_nothing_runs(tmp_path, clip):
    verdict, run = verdict_of(tmp_path, tmp_path / 'missing.mkv')
    assert (verdict.state, verdict.why, run.calls) == (check.UNKNOWN, 'the test clip is missing', [])
    assert check.check('', clip, tmp_path, run=run) == check.Verdict(check.UNKNOWN, 'no mpv')


@pytest.mark.parametrize('during', [('restore', False), ('restore', True), ('double', True)])
def test_a_cancelled_check_stops_at_once_and_decides_nothing(tmp_path, clip, during):
    cancel = threading.Event()
    verdict, run = verdict_of(tmp_path, clip, {during: [{'set': cancel}]}, cancel=cancel)
    assert verdict.cancelled and not verdict.decided and verdict.state == check.UNKNOWN
    assert run.calls[-1]['key'] == during and all(call['cancel'] is cancel for call in run.calls)


def test_a_build_without_doubles_models_checks_restore_alone(tmp_path, clip, monkeypatch):
    monkeypatch.setattr(plugin_shaders, 'available', lambda plugin, preset=None: plugin != 'double')
    verdict, run = verdict_of(tmp_path, clip)
    assert verdict.ok and list(verdict.numbers) == ['restore'] and len(run.calls) == 2
    monkeypatch.setattr(plugin_shaders, 'available', lambda plugin, preset=None: False)
    assert verdict_of(tmp_path, clip)[0].state == check.UNKNOWN


def test_the_check_makes_its_own_folder_and_leaves_none(tmp_path, clip, monkeypatch):
    monkeypatch.setattr(check.tempfile, 'tempdir', str(tmp_path))
    run = FakeRun()
    assert check.check('mpv.exe', clip, run=run).ok
    assert not list(tmp_path.glob('luxacris-matrix-check-*'))
    assert 'luxacris-matrix-check-' in str(run.calls[0]['shot'])


# ---------------------------------------------------------------- what is kept, per GPU and driver
def newer(device, driver=2500):
    return dataclasses.replace(device, driver=driver)


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(check, 'ENABLED', True)


def test_a_gpu_of_the_allow_list_is_due_once_per_driver(tmp_path, enabled):
    store = check.Store(tmp_path)
    assert store.due(RTX)
    store.save(RTX, check.Verdict(check.OK, '', BOTH))
    again = check.Store(tmp_path)
    assert not again.due(RTX) and again.row(RTX)['state'] == check.OK and again.row(RTX)['name'] == RTX.name
    assert again.due(newer(RTX)) and again.row(newer(RTX)) is None          # a new driver: checked again
    again.save(newer(RTX), check.Verdict(check.DIFFERS, 'Restore: …', {}, 'restore'))
    last = check.Store(tmp_path)
    assert last.row(RTX) is None and last.row(newer(RTX))['state'] == check.DIFFERS     # one per GPU: the latest


@pytest.mark.parametrize('device', [
    None, MC.PENDING,
    MC.Device('NVIDIA GeForce RTX 4070', MC.NVIDIA, 0x2786, source='dxgi'),         # the probe found nothing
    MC.Device('NVIDIA GeForce RTX 4070', MC.NVIDIA, 0x2786),                        # no driver named
    MC.Device('Intel(R) Arc(TM) A770 Graphics', MC.INTEL, 0x56A0, driver=7),        # not on by its name
    MC.Device('AMD Radeon RX 6800', MC.AMD, 0x73BF, driver=7)])
def test_nothing_is_due_without_a_named_driver_or_off_the_allow_list(tmp_path, enabled, device):
    assert not check.Store(tmp_path).due(device)


def test_nothing_is_due_or_recalled_while_the_check_is_off(tmp_path, monkeypatch):
    assert check.ENABLED is False                   # the tests' default (conftest)
    assert not check.Store(tmp_path).due(RTX)
    monkeypatch.setattr(check, 'ENABLED', True)
    check.Store(tmp_path).save(RTX, check.Verdict(check.DIFFERS, 'Restore: …', {}, 'restore'))
    assert check.Store(tmp_path).row(RTX)['state'] == check.DIFFERS
    monkeypatch.setattr(check, 'ENABLED', False)
    check.recall(tmp_path)
    assert MC.check_of(RTX) is None


def test_the_check_is_on_as_shipped():
    """The tests turn it off (conftest's no_matrix_check); the module itself says on."""
    assert '\nENABLED = True ' in Path(check.__file__).read_text(encoding='utf-8')


def test_a_check_that_could_not_tell_is_tried_a_few_times_and_a_cancelled_one_leaves_no_trace(tmp_path, enabled):
    store = check.Store(tmp_path)
    store.save(RTX, check.Verdict(check.UNKNOWN, check.CANCELLED))
    assert not (tmp_path / check.STORE_NAME).exists() and store.due(RTX)
    store.save(RTX, check.Verdict(check.OK, '', BOTH))      # then a new driver, whose check cannot tell
    for _ in range(check.TRIES):
        assert check.Store(tmp_path).due(newer(RTX))
        check.Store(tmp_path).save(newer(RTX), check.Verdict(check.UNKNOWN, 'the test clip is missing'))
    assert not check.Store(tmp_path).due(newer(RTX))
    assert check.Store(tmp_path).due(newer(RTX, 2600))      # counted per driver
    check.Store(tmp_path).apply()
    assert MC.check_of(newer(RTX)) is None                  # and it decides nothing


def test_a_verdict_is_for_a_build_of_the_player_too(tmp_path, enabled):
    """The matrix shaders and what compiles them are part of what the check tests: a new version of the player
    or a new mpv checks again, whatever was found, so a fix reaches a GPU that failed. Until that check has
    told, the kept verdict decides."""
    first, second = '1.0.0 · mpv.exe:100:1', '1.0.1 · mpv.exe:100:1'
    check.Store(tmp_path, first).save(RTX, check.Verdict(check.FAILED, "Restore's matrix passes: …", {}, 'restore'))
    assert not check.Store(tmp_path, first).due(RTX)
    new = check.Store(tmp_path, second)
    assert new.due(RTX) and new.row(RTX)['state'] == check.FAILED and new.row(RTX)['build'] == first
    new.apply()
    assert MC.check_of(RTX) == (False, 'in Restore they did not get through the check')
    new.save(RTX, check.Verdict(check.OK, '', BOTH))
    assert not check.Store(tmp_path, second).due(RTX) and check.Store(tmp_path, first).due(RTX)


@pytest.mark.parametrize('kept', [check.Verdict(check.DIFFERS, 'Restore: …', {}, 'restore'),
                                  check.Verdict(check.OK, 'Restore: …', BOTH, slower=('restore',))])
def test_a_check_that_could_not_tell_leaves_what_was_decided_in_place(tmp_path, enabled, kept):
    """A new build checks again. Where that check cannot tell, the verdict kept for this driver goes on
    deciding, a plugin found slower too: matrix cores found wrong do not come back by the GPU's name. It is
    tried TRIES times for the build; the next build tries again."""
    first, second, third = '1.0.0 · mpv.exe:100:1', '1.0.1 · mpv.exe:100:1', '1.0.2 · mpv.exe:100:1'
    check.Store(tmp_path, first).save(RTX, kept)
    check.recall(tmp_path)
    before = MC.check_of(RTX), MC.slower_of(RTX)
    for _ in range(check.TRIES):
        assert check.Store(tmp_path, second).due(RTX)
        check.Store(tmp_path, second).save(RTX, check.Verdict(check.UNKNOWN, 'the test clip is missing'))
        check.recall(tmp_path)
        assert (MC.check_of(RTX), MC.slower_of(RTX)) == before
    assert not check.Store(tmp_path, second).due(RTX) and check.Store(tmp_path, third).due(RTX)


NO_STORE = ['not json', '[]', '{"version": 1}', '{"version": 1, "gpus": []}', '{"version": 1, "gpus": null}',
            '{"version": 1, "gpus": {"x": {"state": "ok", "driver": 1}}}', '{"version": 1, "gpus": {"10de:2786": "ok"}}',
            '{"version": 1, "gpus": {"10de:2786": {"state": "differs", "driver": 2400}}}',
            '{"version": "x", "gpus": {}}', '{"version": 0, "gpus": {}}',
            '{"version": 1, "gpus": {"10de:2786": {"state": "ok", "driver": 2400, "numbers": {}}}}',
            '{"version": 1, "gpus": {"10de:2786": {"state": "ok", "driver": 2400, "build": ""}}}',
            '{"version": 1, "gpus": {"10de:2786": {"state": "unknown", "driver": 2400, "tries": []}}}',
            '{"version": 1, "gpus": {"10de:2786": {"state": "unknown", "driver": 2400, "tries": null}}}',
            '{"version": 1, "gpus": {"10de:2786": {"state": "slower", "driver": 2400, "build": "", "numbers": {}}}}',
            '{"version": 1, "gpus": {"10de:2786": {"state": "unknown", "driver": 1e309}}}']


@pytest.mark.parametrize('kind, text', [('newer', json.dumps({'version': check.VERSION + 1, 'gpus': {}})),
                                        ('denied', json.dumps({'version': check.VERSION, 'gpus': {}})),
                                        *(('no store', text) for text in NO_STORE)])
def test_a_store_file_this_player_cannot_read_as_its_own_is_left_alone(tmp_path, enabled, monkeypatch, kind, text):
    """A newer player's file, or one Windows goes on denying (another player is writing it): nothing is
    checked, recalled or kept beside it, and what this player knew stays. A file of another shape is no store:
    an empty one, which the players start beside and a check writes over."""
    path = tmp_path / check.STORE_NAME
    path.write_text(text, encoding='utf-8')
    if kind == 'denied':
        read = Path.read_text

        def locked(self, *args, **kwargs):
            if self.name == check.STORE_NAME:
                raise PermissionError(13, 'The process cannot access the file')
            return read(self, *args, **kwargs)
        monkeypatch.setattr(Path, 'read_text', locked)
    MC.checked(RTX.vendor, RTX.device_id, RTX.driver, False, 'in Restore their picture differs')
    store = check.Store(tmp_path)
    left = kind != 'no store'
    assert store.due(RTX) is not left
    store.recall()
    assert (MC.check_of(RTX) is not None) is left
    store.save(RTX, check.Verdict(check.OK, '', BOTH))
    assert (path.read_bytes() == text.encode()) is left


def test_a_store_file_denied_for_a_moment_is_read(tmp_path, enabled, monkeypatch):
    """Another player replacing the file denies it for one retry interval: a player that starts then reads the
    kept failure all the same."""
    check.Store(tmp_path).save(RTX, check.Verdict(check.DIFFERS, 'Restore: …', {}, 'restore'))
    read, first = Path.read_text, []

    def replaced(self, *args, **kwargs):
        if self.name == check.STORE_NAME:
            first[:] = first or [time.monotonic()]
            if time.monotonic() - first[0] < check.READ_WAIT_S:
                raise PermissionError(13, 'The process cannot access the file')
        return read(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', replaced)
    check.recall(tmp_path)
    assert MC.check_of(RTX) == (False, "in Restore their picture differs from the plain passes'")


def test_sound_matrix_cores_are_checked_again_for_a_plugin_the_build_gained(tmp_path, enabled, monkeypatch):
    """Restore's passes checked in a build without Double's models: once the build ships them, Double's are
    checked too (TRIES times where that check cannot tell). A verdict that turned the matrix cores off stays."""
    store = check.Store(tmp_path)
    store.save(RTX, check.Verdict(check.OK, '', {'restore': BOTH['restore']}))
    assert check.Store(tmp_path).due(RTX)
    with monkeypatch.context() as patch:
        patch.setattr(plugin_shaders, 'available', lambda plugin, preset=None: plugin != 'double')
        assert not check.Store(tmp_path).due(RTX)
    for _ in range(check.TRIES):
        assert check.Store(tmp_path).due(RTX)
        check.Store(tmp_path).save(RTX, check.Verdict(check.UNKNOWN, "Double's plain passes: no picture was saved"))
    assert not check.Store(tmp_path).due(RTX) and check.Store(tmp_path).row(RTX)['state'] == check.OK
    store.save(RTX, check.Verdict(check.DIFFERS, 'Restore: …', {'restore': BOTH['restore']}, 'restore'))
    assert check.Store(tmp_path).row(RTX)['state'] == check.DIFFERS and not check.Store(tmp_path).due(RTX)


def test_a_folder_that_cannot_be_written_means_checking_again(tmp_path, enabled, monkeypatch):
    def refuse(path, text):
        raise OSError('read-only')
    monkeypatch.setattr(check.atomic_file, 'write_text', refuse)
    check.Store(tmp_path).save(RTX, check.Verdict(check.OK))
    assert check.Store(tmp_path).due(RTX)


def test_matrix_cores_that_failed_the_check_are_not_used_and_the_player_says_why(tmp_path, enabled, monkeypatch):
    monkeypatch.setattr(MC, 'device', lambda: RTX)
    assert MC.decide('winvk') == (True, '')
    check.note(RTX, check.Verdict(check.UNKNOWN, 'the test clip is missing'))
    assert MC.decide('winvk') == (True, '')         # a check that could not tell changes nothing
    check.note(RTX, check.Verdict(check.OK))
    assert MC.decide('winvk') == (True, '') and MC.check_of(RTX) == (True, '')
    # one gate for the GPU: the reason names the plugin whose passes it was, also in the other plugin's line
    for state, why in ((check.DIFFERS, "in Double their picture differs from the plain passes'"),
                       (check.FAILED, 'in Double they did not get through the check')):
        check.note(RTX, check.Verdict(state, 'Double: …', {}, 'double'))
        for plugin in ('', 'restore', 'double'):
            assert MC.decide('winvk', plugin) == (False, f'not used on this GPU: {why}')
        assert MC.decide('d3d11') == (False, '')    # nothing is said on another API
    # another driver was not checked: on again by the name until it is
    monkeypatch.setattr(MC, 'device', lambda: newer(RTX))
    assert MC.decide('winvk') == (True, '') and MC.check_of(newer(RTX)) is None


def test_matrix_passes_found_slower_are_off_for_their_plugin_alone(tmp_path, enabled, monkeypatch):
    """Time is one plugin's fact: Restore's matrix passes slower than its plain ones says nothing of Double's,
    and Double Max has no plain passes to run instead (it asks without a plugin: the GPU's own verdict)."""
    monkeypatch.setattr(MC, 'device', lambda: RTX)
    slow = 'in Restore they are slower than the plain passes here'
    check.note(RTX, check.Verdict(check.OK, 'Restore: 2.00 ms against 1.40 ms', BOTH, slower=('restore',)))
    assert MC.check_of(RTX) == (True, '') and MC.slower_of(RTX) == {'restore': slow}
    assert MC.decide('winvk', 'restore') == (False, f'not used on this GPU: {slow}')
    assert MC.decide('winvk', 'double') == (True, '') and MC.decide('winvk') == (True, '')
    assert MC.decide('d3d11', 'restore') == (False, '')
    # the next verdict replaces it whole
    check.note(RTX, check.Verdict(check.OK, '', BOTH))
    assert MC.slower_of(RTX) == {} and MC.decide('winvk', 'restore') == (True, '')
    # and it is this driver's: another one is not checked yet
    check.note(RTX, check.Verdict(check.OK, 'Restore: …', BOTH, slower=('restore', 'double')))
    assert MC.decide('winvk', 'double')[0] is False
    monkeypatch.setattr(MC, 'device', lambda: newer(RTX))
    assert MC.slower_of(newer(RTX)) == {} and MC.decide('winvk', 'restore') == (True, '')
    assert MC.slower_of(None) == {}


def test_while_the_driver_is_not_known_the_gpus_verdict_decides(monkeypatch):
    """DXGI's names decide while the probe runs, or where it found nothing: they carry no driver."""
    MC.checked(RTX.vendor, RTX.device_id, RTX.driver, True, slower={'restore': 'slower in Restore'})
    by_name = MC.Device(RTX.name, RTX.vendor, RTX.device_id, source='dxgi')
    assert MC.check_of(by_name) == (True, '') and MC.slower_of(by_name) == {'restore': 'slower in Restore'}
    MC.checked(RTX.vendor, RTX.device_id, RTX.driver, False, 'slower than the plain passes here')
    assert MC.check_of(by_name) == (False, 'slower than the plain passes here') and MC.slower_of(by_name) == {}
    monkeypatch.setattr(MC, 'device', lambda: MC.PENDING)
    monkeypatch.setattr(MC, '_dxgi_device', lambda: by_name)
    assert MC.decide('winvk') == (False, 'not used on this GPU: slower than the plain passes here')
    assert MC.check_of(MC.Device('NVIDIA GeForce RTX 4090', MC.NVIDIA, 0x2684, source='dxgi')) is None
    assert MC.check_of(None) is None


def test_a_gpu_off_the_allow_list_keeps_its_own_reason(monkeypatch):
    arc = MC.Device('Intel(R) Arc(TM) A770 Graphics', MC.INTEL, 0x56A0, driver=7)
    MC.checked(arc.vendor, arc.device_id, arc.driver, True)
    monkeypatch.setattr(MC, 'device', lambda: arc)
    assert MC.decide('winvk') == (False, 'not used on this GPU: Intel: untested')


def test_the_stored_verdicts_are_recalled_at_a_start(tmp_path, enabled, monkeypatch):
    import luxacris.backend
    store = check.Store(tmp_path)
    store.save(RTX, check.Verdict(check.OK, 'Restore: …; Double: …', BOTH, slower=('restore', 'double')))
    other = MC.Device('AMD Radeon RX 9070 XT', MC.AMD, 0x7550, True, True, (), 'vulkan', 9)
    store.save(other, check.Verdict(check.DIFFERS, 'Restore: …', {}, 'restore'))
    # beside them a row of another shape, left out alone, and an older player's row of a check that could not
    # tell with a plugin it found slower: no verdict, that plugin keeps its matrix passes
    old = MC.Device('NVIDIA GeForce RTX 4080', MC.NVIDIA, 0x2704, driver=7)
    data = json.loads((tmp_path / check.STORE_NAME).read_text(encoding='utf-8'))
    data['gpus'].update({'10de:2684': None, '10de:2704': {
        'name': old.name, 'driver': 7, 'build': '', 'state': check.UNKNOWN, 'why': '…', 'numbers': {},
        'slower': ['restore'], 'tries': {'': 1}}})
    (tmp_path / check.STORE_NAME).write_text(json.dumps(data), encoding='utf-8')
    check.recall(tmp_path)
    monkeypatch.setattr(MC, 'device', lambda: old)
    assert MC.check_of(old) is None and MC.decide('winvk', 'restore') == (True, '')
    slower = {'restore': 'in Restore they are slower than the plain passes here',
              'double': 'in Double they are slower than the plain passes here'}
    assert MC.check_of(RTX) == (True, '') and MC.slower_of(RTX) == slower
    assert MC.check_of(other) == (False, "in Restore their picture differs from the plain passes'")
    # a player's start reads the folder of mpv's shader cache
    MC._CHECKS.clear()
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path)
    check.recall()
    assert MC.slower_of(RTX) == slower and MC.check_of(other)[0] is False
    # what is kept, and only that: a cleared cache folder leaves no verdict behind in this player
    (tmp_path / check.STORE_NAME).unlink()
    check.recall()
    assert MC._CHECKS == {}


def test_the_vulkan_probe_names_the_driver(monkeypatch):
    import sys
    rows = [{'name': 'NVIDIA GeForce RTX 4070', 'vendor': MC.NVIDIA, 'device_id': 0x2786, 'discrete': True,
             'extension': True, 'shapes': [[16, 16, 16, 0, 0, 1, 1, 3]], 'source': 'vulkan', 'driver': 2400},
            {'name': 'An older child', 'vendor': MC.AMD, 'device_id': 1, 'discrete': False, 'extension': None,
             'shapes': [], 'source': 'vulkan'}]
    monkeypatch.setattr(MC, 'probe_command', lambda: ([sys.executable, '-c', f'print({json.dumps(json.dumps(rows))})'],
                                                      None))
    found = MC.probe_vulkan()
    assert found[0] == RTX and found[0].driver == 2400 and found[1].driver == 0


# ---------------------------------------------------------------- the check on a thread of its own
def test_the_runner_reports_the_verdict_on_the_gui_thread():
    app = styled_app(fusion=False)
    seen, threads = [], []

    def fake(mpv, clip, cancel=None, device=None):
        threads.append(threading.current_thread().name)
        assert device is RTX and (mpv, clip) == ('mpv.exe', 'clip.mkv') and not cancel.is_set()
        return check.Verdict(check.OK, '', {'restore': {'plain_ms': 2.0, 'matrix_ms': 1.0}})
    runner = check.Runner(None, 'mpv.exe', 'clip.mkv', check=fake, device=RTX)
    runner.finished.connect(lambda verdict: seen.append((verdict, threading.current_thread() is threading.main_thread())))
    runner.start()
    runner.thread.join(5)
    assert seen == []                           # not from the check's thread: queued for this one
    app.processEvents()
    assert threads == ['matrix-check'] and seen == [(check.Verdict(check.OK, '', {'restore': {'plain_ms': 2.0, 'matrix_ms': 1.0}}), True)]


def test_cancelling_the_runner_ends_the_check_and_a_check_that_breaks_could_not_tell():
    app = styled_app(fusion=False)
    seen = []

    def waits(mpv, clip, cancel=None, device=None):
        assert cancel.wait(5)
        return check.Verdict(check.UNKNOWN, check.CANCELLED)
    runner = check.Runner(None, 'mpv.exe', 'clip.mkv', check=waits)
    runner.finished.connect(seen.append)
    runner.start()
    join = runner.thread.join
    runner.thread.join = lambda *a: pytest.fail("the interface waited for the matrix worker")
    runner.cancel()
    join(5)
    app.processEvents()
    assert [verdict.cancelled for verdict in seen] == [True]

    def late(mpv, clip, cancel=None, device=None):
        assert cancel.wait(5)           # cancelled after the last run, while the pictures were compared
        return check.Verdict(check.OK, '', BOTH)
    runner = check.Runner(None, 'mpv.exe', 'clip.mkv', check=late)
    runner.finished.connect(seen.append)
    runner.start()
    runner.cancel()
    runner.thread.join(5)
    app.processEvents()
    assert seen[-1] == check.Verdict(check.UNKNOWN, check.CANCELLED) and len(seen) == 2

    def breaks(mpv, clip, cancel=None, device=None):
        raise ValueError('boom')
    runner = check.Runner(None, 'mpv.exe', 'clip.mkv', check=breaks)
    runner.finished.connect(seen.append)
    runner.start()
    runner.thread.join(5)
    app.processEvents()
    assert seen[-1] == check.Verdict(check.UNKNOWN, 'the check failed (ValueError: boom)')


def test_the_matrix_worker_holds_its_renderer_until_the_cancelled_check_returns(tmp_path):
    import threading
    from luxacris.gpu_prepare import Playback
    last_child = threading.Event()
    entered = threading.Event()
    def check_child(mpv, clip, cancel=None, device=None):
        entered.set()
        assert last_child.wait(5)
        return check.Verdict(check.UNKNOWN, check.CANCELLED)
    peer = Playback(tmp_path)
    assert peer.start_renderer()
    runner = check.Runner(None, 'mpv.exe', check=check_child)
    runner.renderer, peer.rendering = peer.rendering, None
    runner.start()
    try:
        assert entered.wait(5)
        runner.cancel()
        assert peer.renderer_busy()
    finally:
        last_child.set()
        runner.thread.join(5)
    assert not peer.renderer_busy()


def test_the_checks_clip_is_fit_to_this_gpus_1080p_sdr_clip():
    """The clip is bundled for Fit to this GPU's first measurement (the installer and its package check carry
    it); the shaders are made for its size and depth."""
    from luxacris import prepare_screen
    assert check.CLIP == prepare_screen.CALIBRATIONS[0].path and check.CLIP.is_file()
    assert (check.SOURCE.width, check.SOURCE.height, check.SOURCE.bits, check.SOURCE.trc) == (1920, 1080, 8, 'sdr')
    import inspect
    assert inspect.signature(check.Runner.__init__).parameters['clip'].default == check.CLIP


def test_the_checks_run_is_the_probes_run():
    """measure() and check() run mpv through mpv_probe.run (the window never shown), with its cancel."""
    import inspect
    assert inspect.signature(check.measure).parameters['run'].default is mpv_probe.run
    assert inspect.signature(check.check).parameters['run'].default is mpv_probe.run
    assert 'cancel' in inspect.signature(mpv_probe.run).parameters
