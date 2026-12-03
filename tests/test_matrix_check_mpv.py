# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The matrix cores' check (luxacris.matrix_check) with real mpv on this GPU: a GPU that has them on by its
name passes, a fault put into the matrix passes is found, and a cancelled check ends at once. Run with
LUXACRIS_INTEGRATION=1 on Vulkan; mpv renders into mpv_probe's window, never shown and off every display.
"""
import dataclasses
import threading
import time
from pathlib import Path

import pytest

import golden_frames
from luxacris import matrix_check as check
from luxacris import matrix_cores as MC
from luxacris import mpv_probe

pytestmark = [pytest.mark.integration, pytest.mark.serial]      # GPU timings beside other real-GPU tests
CLIP = check.CLIP


@pytest.fixture(scope='module')
def gpu():
    """This PC's Vulkan GPU, where the matrix cores are on by its name; the tests skip elsewhere (they
    validate this GPU, never another vendor's)."""
    device = MC.device()
    ok, why = MC.allowed(device)
    if not ok:
        pytest.skip(f'no matrix cores to check here: {why}')
    return device


def test_this_gpus_matrix_cores_pass_the_check(gpu, tmp_path):
    began = time.monotonic()
    verdict = check.check(golden_frames.mpv_exe(), CLIP, tmp_path, device=gpu)
    print(f'{gpu.name} (driver {gpu.driver}): {verdict.state} in {time.monotonic() - began:.1f} s: '
          f'{check.summary(verdict)} {verdict.numbers}')
    assert verdict.ok, verdict
    assert gpu.driver, 'the probe names the driver the verdict is kept for'
    for plugin, row in verdict.numbers.items():
        assert row['max'] <= check.MAX_CODES and row['mean'] <= check.MEAN_CODES, (plugin, row)
        assert 0 < row['matrix_ms'] <= row['plain_ms'], (plugin, row)
    assert 'restore' in verdict.numbers


def test_the_driver_the_verdict_is_kept_for_is_the_one_mpv_renders_with(gpu, tmp_path):
    """The probe's driver version (Vulkan's driverVersion) is the number libplacebo's log names in hex."""
    log = tmp_path / 'mpv.log'
    result = mpv_probe.run(golden_frames.mpv_exe(), CLIP, ['--vo=gpu-next', '--gpu-api=vulkan', '--hwdec=no',
                                                           '--end=0.2', '--msg-level=all=v'],
                           size=(320, 180), paused=False, play=5, timeout=60, log_file=log)
    assert result['reason'] in ('end', 'played'), result
    device = mpv_probe.rendering_device(log.read_text(encoding='utf-8', errors='replace'))
    assert device is not None and device['name'] == gpu.name, device
    assert device['driver'].split(' · ')[0] == f'{gpu.driver:x}', (device, gpu.driver)


def test_both_variants_end_on_the_same_frame_and_only_this_gpu_counts(gpu, tmp_path):
    """What the comparison rests on: the plain and the matrix run end on the same frame of the clip, the last
    before one second, with a picture of the window's size; and a run is told from one on another GPU or
    driver by mpv's log (the positive controls: a device with another driver number, one with another ID)."""
    mpv = golden_frames.mpv_exe()
    plain = check.measure(mpv, CLIP, 'restore', (1920, 1080), False, tmp_path, device=gpu)
    matrix = check.measure(mpv, CLIP, 'restore', (1920, 1080), True, tmp_path, device=gpu)
    assert plain.ran and matrix.ran, (plain.why, matrix.why)
    print(f'ends at {plain.at:.6f} s and {matrix.at:.6f} s; {plain.ms:.3f} ms and {matrix.ms:.3f} ms')
    assert plain.at == matrix.at and check.END <= plain.at < check.SECONDS
    assert plain.size == matrix.size == (1920, 1080)
    other = check.measure(mpv, CLIP, 'restore', (1920, 1080), False, tmp_path,
                          device=dataclasses.replace(gpu, driver=gpu.driver + 1))
    here = f'mpv rendered on {gpu.name} ({check.gpu_key(gpu)}, driver '
    assert not other.ran and not other.broke and other.why.startswith(here), other.why
    assert other.why.endswith(f'not on {gpu.name} ({check.gpu_key(gpu)}, driver {gpu.driver + 1:x})')
    sibling = dataclasses.replace(gpu, device_id=gpu.device_id + 1)        # the same name and driver
    other = check.measure(mpv, CLIP, 'restore', (1920, 1080), False, tmp_path, device=sibling)
    assert not other.ran and not other.broke and other.why.startswith(here), other.why
    assert other.why.endswith(f'not on {gpu.name} ({check.gpu_key(sibling)}, driver {gpu.driver:x})')


FAULTS = {
    'a matrix read from the wrong place': ('coopMatLoad(A1, sA, o0 + 36u, 2, gl_CooperativeMatrixLayoutRowMajor);',
                                           'coopMatLoad(A1, sA, o0 + 37u, 2, gl_CooperativeMatrixLayoutRowMajor);'),
    'a product of the wrong matrix': ('C0_0 = coopMatMulAdd(A0, B, C0_0);', 'C0_0 = coopMatMulAdd(A1, B, C0_0);'),
    'a sum that drops its running total': ('C1_0 = coopMatMulAdd(A1, B, C1_0);', 'C1_0 = coopMatMulAdd(A1, B, C0_0);'),
}


@pytest.mark.parametrize('fault', FAULTS)
def test_a_fault_in_the_matrix_passes_is_found(gpu, tmp_path, fault):
    """The positive control: Restore's matrix shader with one operation changed, as a driver computing it
    wrongly would give, is another picture."""
    old, new = FAULTS[fault]
    changed = []

    def faulty(mpv, clip, args, **kwargs):
        shader = Path(next(a for a in args if a.startswith('--glsl-shaders='))[len('--glsl-shaders='):])
        if '-mma-' in shader.name:
            text = shader.read_text(encoding='utf-8')
            assert old in text, 'the fault no longer fits the shader: choose another operation'
            shader.write_text(text.replace(old, new, 1), encoding='utf-8', newline='\n')
            changed.append(shader.name)
        return mpv_probe.run(mpv, clip, args, **kwargs)

    verdict = check.check(golden_frames.mpv_exe(), CLIP, tmp_path, run=faulty, plugins=check.PLUGINS[:1], device=gpu)
    print(f'{fault}: {verdict.why}')
    assert changed and verdict.state == check.DIFFERS, verdict
    assert verdict.numbers['restore']['max'] > check.MAX_CODES


def test_the_runner_checks_off_the_gui_thread(gpu):
    """The check as the player runs it: on a thread of its own (the window it renders into is made and
    served there), its verdict delivered to the GUI thread."""
    from conftest import styled_app
    app = styled_app()
    seen = []
    runner = check.Runner(None, golden_frames.mpv_exe(), CLIP, device=gpu)
    runner.finished.connect(seen.append)
    runner.start()
    end = time.monotonic() + 120
    while not seen and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert seen and seen[0].ok, seen
    assert not runner.thread.is_alive()


def test_a_cancelled_check_ends_at_once(gpu, tmp_path):
    cancel = threading.Event()
    threading.Timer(0.7, cancel.set).start()
    began = time.monotonic()
    verdict = check.check(golden_frames.mpv_exe(), CLIP, tmp_path, cancel=cancel)
    assert verdict.cancelled and time.monotonic() - began < 3.0, (verdict, time.monotonic() - began)
