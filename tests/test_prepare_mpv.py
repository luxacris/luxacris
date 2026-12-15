# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The preparation for this GPU (luxacris.prepare_screen, design 11.22) against real mpv on Vulkan and
Direct3D 11: a fresh shader cache compiles a short list of items with the warm-up's own lanes, the
record says what was done and when to prepare again, and a later launch with the same GPU, driver
and mpv prepares nothing. Run with LUXACRIS_INTEGRATION=1; windows stay off-screen and never take focus.
"""
import time

import pytest
from PySide6.QtCore import QSettings

from conftest import styled_app
from luxacris import gpu_prepare, prepare_screen, quality_tiers

pytestmark = pytest.mark.integration


def wait(app, condition, seconds):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    return condition()


@pytest.mark.serial
def test_the_first_file_launch_settles_the_next_home_screen(tmp_path, monkeypatch):
    from luxacris import backend
    app = styled_app()
    monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')
    monkeypatch.setenv('LUXACRIS_GPU_FIT_CACHE', str(tmp_path / 'fit.json'))
    cache = tmp_path / 'gpu'
    monkeypatch.setattr(backend, 'GPU_SHADER_CACHE', cache)
    plan = gpu_prepare.plan
    monkeypatch.setattr(gpu_prepare, 'plan', lambda ctx: plan(ctx)[:1])
    first = launch(app, tmp_path, screen=False)
    try:
        first.mute.setChecked(True)
        first.open_paths([str(prepare_screen.CALIBRATIONS[0].path)])
        assert wait(app, lambda: first.loaded and first.position > 0.1, 25), first.notes
        assert first.render_api() == 'd3d11' and not first.video_covered
        assert gpu_prepare.Record(cache).data.get('state') == gpu_prepare.BACKGROUND
    finally:
        first.close()
        app.processEvents()
    home = launch(app, tmp_path)
    try:
        assert wait(app, lambda: home.preparation is not None, 25), home.notes
        assert not home.video_covered and not home.preparation.calibrations and not home.calibrating()
    finally:
        home.close()
        app.processEvents()


def one_per_group(api):
    """The first item of each group and each Upscale size (Double only on Vulkan), all on screen."""
    plan = gpu_prepare.plan

    def short(context):
        seen, items = set(), []
        for item in plan(context):
            key = (item.group, item.job[0].window) if item.group == 'upscale' else item.group
            if key in seen or (item.group == 'double' and api != 'vulkan'):
                continue
            seen.add(key)
            items.append(item._replace(screen=True))
        return items
    return short


def launch(app, folder, screen=True):
    from luxacris.local_app import LocalPlayerWindow
    from luxacris.local_library import Library
    settings = QSettings(str(folder / 'local.ini'), QSettings.Format.IniFormat)
    window = LocalPlayerWindow(settings=settings, library=Library(folder / 'library.json'))
    window.notes = []
    window.backend.note = window.notes.append
    window.show()
    window.enable_rca_warmup(delay_ms=10 ** 6)       # the launch jobs are not part of this test
    window.enable_preparation(screen=screen)
    return window


@pytest.mark.serial                       # GPU compile timings beside other real-GPU tests
@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_the_first_launch_prepares_this_gpu_and_the_next_does_not(api, tmp_path, monkeypatch):
    import luxacris.backend
    app = styled_app()
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    monkeypatch.setenv('LUXACRIS_GPU_FIT_CACHE', str(tmp_path / 'gpu-fit.json'))
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    monkeypatch.setattr(gpu_prepare, 'plan', one_per_group(api))
    monkeypatch.setattr(prepare_screen, 'CALIBRATIONS', ())      # measured in first_launch.py
    window = launch(app, tmp_path)
    try:
        assert not window.prepare_overlay.isHidden()            # at once: no record yet
        assert wait(app, lambda: window.preparation is not None, 40), window.notes
        prep = window.preparation
        assert window.render_api() == api and prep.state == 'compiling'
        assert any('preparing for this GPU (first launch)' in note for note in window.notes), window.notes
        groups = {item.group for item in prep.items}
        assert {'picture', 'restore', 'sharpen', 'dither', 'downscale', 'upscale', 'motion'} <= groups
        assert wait(app, lambda: prep.state == gpu_prepare.DONE, 300), (prep.step(), window.notes)
        assert window.prepare_overlay.isHidden()
        assert prep.progress.failures == []
        record = gpu_prepare.Record(tmp_path / 'gpu')
        assert record.data['state'] == gpu_prepare.DONE and record.data['fingerprint']['api'] == api
        assert set(record.done) == {item.key for item in prep.items}
        assert gpu_prepare.cache_objects(tmp_path / 'gpu') > 0
        # every lane's mpv has quit
        assert wait(app, lambda: not prep.lanes, 20)
    finally:
        window.close()
        app.processEvents()

    # The same GPU, driver and mpv: nothing to prepare, no screen
    window = launch(app, tmp_path)
    try:
        assert wait(app, lambda: not window._prepare_timer.isActive(), 40), window.notes
        wait(app, lambda: window.preparation is not None, 3)       # the plan is named on the worker
        assert window.preparation is None and window.prepare_overlay.isHidden()
    finally:
        window.close()
        app.processEvents()

    # Another mpv build: prepared again, on screen
    monkeypatch.setattr(quality_tiers, 'binary', lambda path=None: 'another-build')
    window = launch(app, tmp_path)
    try:
        assert wait(app, lambda: window.preparation is not None, 40), window.notes
        assert any('preparing for this GPU (a new mpv build)' in note for note in window.notes), window.notes
        assert not window.prepare_overlay.isHidden()
        window.skip_preparation()                       # Continue in the background
        assert window.prepare_overlay.isHidden() and window.preparation.state == gpu_prepare.BACKGROUND
        assert len(window.preparation.lanes) <= prepare_screen.BACKGROUND_LANES
    finally:
        window.close()
        app.processEvents()


@pytest.mark.serial                       # GPU timings beside other real-GPU tests
def test_the_first_launch_checks_the_matrix_cores_before_it_plans(tmp_path, monkeypatch):
    """On Vulkan, on a GPU that has the matrix cores on by its name: the real check (an mpv of its own, a
    thread of its own) runs under the screen before anything is planned, its verdict is kept for this GPU
    and driver and the plan follows it; the next launch checks nothing."""
    import luxacris.backend
    from luxacris import matrix_check, matrix_cores
    app = styled_app()
    monkeypatch.setenv('LUXACRIS_GPU_API', 'vulkan')
    monkeypatch.setenv('LUXACRIS_GPU_FIT_CACHE', str(tmp_path / 'gpu-fit.json'))
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    monkeypatch.setattr(gpu_prepare, 'plan', one_per_group('vulkan'))
    monkeypatch.setattr(prepare_screen, 'CALIBRATIONS', ())
    monkeypatch.setattr(matrix_check, 'ENABLED', True)
    window = launch(app, tmp_path)
    try:
        assert wait(app, lambda: window._matrix_runner is not None or window.preparation is not None, 40), window.notes
        device = matrix_cores.device()
        if not matrix_cores.allowed(device)[0]:
            pytest.skip(f'no matrix cores to check here: {matrix_cores.allowed(device)[1]}')
        began = time.monotonic()
        assert window._matrix_runner is not None and window.preparation is None
        assert window.prepare_overlay.step.text() == "Checking this GPU's matrix cores…"
        assert wait(app, lambda: window.preparation is not None, 120), window.notes
        print(f'the check in the player: {time.monotonic() - began:.1f} s; {window.notes}')
        row = matrix_check.Store(tmp_path / 'gpu').row(device)
        assert row is not None and row['state'] == matrix_check.OK and row['driver'] == device.driver, row
        assert row['build'] == window._matrix_store().build and set(row['numbers']) == {'restore', 'double'}, row
        assert any(note.startswith('Player: matrix cores: in use on this GPU (Restore ') for note in window.notes)
        assert matrix_cores.decide('winvk') == (True, '')
        assert any(item.key.split('@')[0] == 'restore-sdr8-1080p-mma' for item in window.preparation.items)
    finally:
        window.close()
        app.processEvents()
    window = launch(app, tmp_path)
    try:
        assert wait(app, lambda: not window._prepare_timer.isActive(), 40), window.notes
        assert window._matrix_runner is None and not any('matrix cores: checking' in note for note in window.notes)
    finally:
        window.close()
        app.processEvents()


@pytest.mark.serial                       # GPU compile timings beside other real-GPU tests
@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_motions_forms_for_frames_faster_than_the_refreshes_are_prepared(api, tmp_path, monkeypatch):
    """Motion's four forms for frames faster than the refreshes compile through the preparation's own lanes on
    both APIs: each job sees its passes run (their frames a refresh set), recorded done, no failure."""
    import luxacris.backend
    app = styled_app()
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    monkeypatch.setenv('LUXACRIS_GPU_FIT_CACHE', str(tmp_path / 'gpu-fit.json'))
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    whole = gpu_prepare.plan
    forms = ('full', 'lighter', 'over2', 'over3')

    def forms_only(context):
        return [item._replace(screen=True) for item in whole(context)
                if item.group == 'motion' and item.kind == 'sdr8' and item.key.split('-')[2] == 'sdr'
                and item.key.split('-')[3] in forms]
    monkeypatch.setattr(gpu_prepare, 'plan', forms_only)
    monkeypatch.setattr(prepare_screen, 'CALIBRATIONS', ())
    window = launch(app, tmp_path)
    try:
        assert wait(app, lambda: window.preparation is not None, 40), window.notes
        prep = window.preparation
        assert sorted(item.key.split('@')[0].split('-')[3] for item in prep.items) == sorted(forms)
        assert wait(app, lambda: prep.state == gpu_prepare.DONE, 300), (prep.step(), window.notes)
        assert prep.progress.failures == []
        assert set(gpu_prepare.Record(tmp_path / 'gpu').done) == {item.key for item in prep.items}
        assert wait(app, lambda: not prep.lanes, 20)
    finally:
        window.close()
        app.processEvents()


@pytest.mark.serial                       # GPU compile timings beside other real-GPU tests
@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_double_stream_is_prepared_like_the_other_models(api, tmp_path, monkeypatch):
    """With b.json in the build, the plan holds Double Stream's buckets (design 11.22), and its items
    compile through the preparation's own lanes on both APIs: recorded done, no failure."""
    import luxacris.backend
    from luxacris import doubler
    if not doubler.shipped('streamed'):
        pytest.skip('Double Stream weights (b.json) are not in this build')
    app = styled_app()
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    monkeypatch.setenv('LUXACRIS_GPU_FIT_CACHE', str(tmp_path / 'gpu-fit.json'))
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    planned = []
    whole = gpu_prepare.plan

    def streamed_only(context):
        items = whole(context)
        planned.extend(item.key for item in items)
        return [item._replace(screen=True) for item in items
                if item.key.startswith(('double-streamed-sdr8-1080p', 'double-streamed-hdr10-1080p'))]
    monkeypatch.setattr(gpu_prepare, 'plan', streamed_only)
    monkeypatch.setattr(prepare_screen, 'CALIBRATIONS', ())
    window = launch(app, tmp_path)
    try:
        assert wait(app, lambda: window.preparation is not None, 40), window.notes
        prep = window.preparation
        assert len([k for k in planned if k.startswith('double-streamed-')]) == 12
        assert {item.key.split('@')[0] for item in prep.items} == {f'double-streamed-{kind}-1080p{"-mma" if api == "vulkan" else ""}'
                                                     for kind in ('sdr8', 'hdr10')}
        assert wait(app, lambda: prep.state == gpu_prepare.DONE, 300), (prep.step(), window.notes)
        assert prep.progress.failures == []
        assert set(gpu_prepare.Record(tmp_path / 'gpu').done) == {item.key for item in prep.items}
        assert wait(app, lambda: not prep.lanes, 20)
    finally:
        window.close()
        app.processEvents()
