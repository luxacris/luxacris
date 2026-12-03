# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Subtitles on a PQ output blended as on an SDR one (installer/mpv-patches/libplacebo-0014-*.patch): on unless
LUXACRIS_SUBTITLES_AS_ON_SDR=0 turns it off, and then only on an mpv whose libplacebo carries the patch's mark
(config.with_subtitles_as_on_sdr), rendering with Direct3D 11, or with Vulkan where libplacebo also carries 0020
(without it mpv's Vulkan output cannot be copied); where it cannot run, it stays off and the log says why."""
import logging

import pytest

from luxacris import mpv_build
from luxacris.config import (SUBTITLES_AS_ON_SDR, SUBTITLES_AS_ON_SDR_OPTION, SUBTITLES_AS_ON_SDR_PATCH,
                             SUBTITLES_AS_ON_SDR_VULKAN_PATCH, subtitles_as_on_sdr_asked, with_subtitles_as_on_sdr)
from test_peak_on_gpu import window  # noqa: F401  (the fixture)

PATCH = 'libplacebo-0014-renderer-overlays-blended-as-on-sdr.patch'
VULKAN = 'libplacebo-0020-vulkan-swapchain-images-can-be-copied.patch'


def test_on_unless_the_switch_is_0():
    assert SUBTITLES_AS_ON_SDR == 'LUXACRIS_SUBTITLES_AS_ON_SDR'
    assert subtitles_as_on_sdr_asked({})
    assert subtitles_as_on_sdr_asked({SUBTITLES_AS_ON_SDR: '1'})
    assert not subtitles_as_on_sdr_asked({SUBTITLES_AS_ON_SDR: ' 0 '})


def test_the_option_joins_the_others_where_it_is_on():
    assert PATCH.startswith(SUBTITLES_AS_ON_SDR_PATCH) and any(m.patch == PATCH for m in mpv_build.MARKS)
    assert VULKAN.startswith(SUBTITLES_AS_ON_SDR_VULKAN_PATCH) and any(m.patch == VULKAN for m in mpv_build.MARKS)
    props = {'libplacebo-opts': 'peak_gpu_smoothing=yes'}
    on = with_subtitles_as_on_sdr(props, True)
    assert on['libplacebo-opts'] == f'peak_gpu_smoothing=yes,{SUBTITLES_AS_ON_SDR_OPTION}'
    assert with_subtitles_as_on_sdr(on, True) == on                       # never twice
    assert with_subtitles_as_on_sdr(on, False)['libplacebo-opts'] == 'peak_gpu_smoothing=yes,overlays_sdr_blend=no'
    assert with_subtitles_as_on_sdr({}, True)['libplacebo-opts'] == SUBTITLES_AS_ON_SDR_OPTION
    assert props == {'libplacebo-opts': 'peak_gpu_smoothing=yes'}         # not changed in place


def marked_build(folder, marked=True, vulkan=False):
    """An mpv.exe with a libplacebo DLL beside it that has the patch's mark, or not, and 0020's where `vulkan`."""
    folder.mkdir(exist_ok=True)
    marks = [m.text.encode('ascii') for m in mpv_build.MARKS
             if m.patch == PATCH and marked or m.patch == VULKAN and vulkan]
    (folder / 'mpv.exe').write_bytes(b'MZ libplacebo-372.dll')
    (folder / 'libplacebo-372.dll').write_bytes(b'MZ ' + b' '.join(marks))
    mpv_build._lacking_at.cache_clear()
    return folder / 'mpv.exe'


@pytest.mark.parametrize('asked, marked, vulkan, api', [
    (False, True, True, 'd3d11'), (True, True, False, 'd3d11'), (True, False, False, 'd3d11'),
    (True, True, False, 'vulkan'), (True, True, True, 'vulkan'), (False, True, True, 'vulkan'),
    (True, True, True, 'opengl')])
def test_the_picture_has_it_unless_off_where_the_build_can_copy_the_output(window, tmp_path, monkeypatch,  # noqa: F811
                                                                            caplog, asked, marked, vulkan, api):
    if asked:
        monkeypatch.delenv(SUBTITLES_AS_ON_SDR, raising=False)
    else:
        monkeypatch.setenv(SUBTITLES_AS_ON_SDR, '0')
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    window.backend.mpv_path = str(marked_build(tmp_path / 'mpv', marked, vulkan))
    window.__dict__.pop('_subtitles_as_on_sdr_said', None)     # the window's first picture said it already
    with caplog.at_level(logging.INFO, logger='luxacris.player_shaders'):
        window.apply_picture()
        window.apply_picture()
    opts = (window.props.get('libplacebo-opts') or '').split(',')
    on = asked and marked and (api == 'd3d11' or api == 'vulkan' and vulkan)
    assert (SUBTITLES_AS_ON_SDR_OPTION in opts) is on
    assert ('overlays_sdr_blend=no' in opts) is (marked and not on)
    said = [r.getMessage() for r in caplog.records if 'Subtitles as on SDR' in r.getMessage()]
    assert len(said) == (1 if asked and not on else 0), said             # off, and why, once
    if said:
        assert ('cannot blend' in said[0]) is not marked, said
        assert ('Direct3D 11 or Vulkan only' in said[0]) is (marked and api == 'opengl'), said
        assert all(r.levelno == logging.INFO for r in caplog.records if 'Subtitles as on SDR' in r.getMessage())


def test_the_reason_is_a_warning_where_the_switch_asks_for_it(window, tmp_path, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setenv(SUBTITLES_AS_ON_SDR, '1')
    monkeypatch.setenv('LUXACRIS_GPU_API', 'vulkan')
    window.backend.mpv_path = str(marked_build(tmp_path / 'mpv'))
    window.__dict__.pop('_subtitles_as_on_sdr_said', None)
    with caplog.at_level(logging.INFO, logger='luxacris.player_shaders'):
        window.apply_picture()
    said = [r for r in caplog.records if 'Subtitles as on SDR' in r.getMessage()]
    assert [r.levelno for r in said] == [logging.WARNING], said


@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_the_warm_up_compiles_no_program_with_it(window, tmp_path, monkeypatch, api):  # noqa: F811
    """Where the picture has it, the warm-up's programs do not (it runs only where subtitles are shown on a PQ
    output)."""
    monkeypatch.delenv(SUBTITLES_AS_ON_SDR, raising=False)
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    window.backend.mpv_path = str(marked_build(tmp_path / 'mpv', vulkan=True))
    window.apply_picture()
    assert SUBTITLES_AS_ON_SDR_OPTION in window.props['libplacebo-opts'].split(',')
    warm = [a for a in window.warmup_job_arguments() if a.startswith('--libplacebo-opts=')]
    assert all(SUBTITLES_AS_ON_SDR_OPTION not in a for a in warm)


def test_a_vulkan_that_fell_back_last_time_starts_as_direct3d_11(window, tmp_path, monkeypatch):  # noqa: F811
    """With no API asked for, the last preparation's API (its record in mpv's shader cache) stands in until mpv
    names its context: after Vulkan fell back to Direct3D 11 there, the first picture has it; an API asked for
    is taken as it is."""
    from luxacris import backend as mpv_backend, gpu_prepare
    monkeypatch.delenv(SUBTITLES_AS_ON_SDR, raising=False)
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    monkeypatch.setattr(mpv_backend, 'GPU_SHADER_CACHE', tmp_path / 'cache')
    (tmp_path / 'cache').mkdir()
    gpu_prepare.Record(tmp_path / 'cache').start(gpu_prepare.fingerprint('d3d11', ['GPU', 1, 2, '1.0'], 'build'))
    window.backend.mpv_path = str(marked_build(tmp_path / 'mpv'))
    window.gpu_context = None
    window.__dict__.pop('_recorded_api_value', None)
    window.apply_picture()
    assert window._recorded_api() == 'd3d11'
    assert SUBTITLES_AS_ON_SDR_OPTION in window.props['libplacebo-opts'].split(',')
    window.gpu_context = 'winvk'                        # mpv says Vulkan after all
    assert window._subtitles_as_on_sdr_due()
    window.gpu_context = None
    monkeypatch.setenv('LUXACRIS_GPU_API', 'vulkan')    # asked for: no fallback, the record does not count
    window.apply_picture()
    assert SUBTITLES_AS_ON_SDR_OPTION not in (window.props.get('libplacebo-opts') or '')


def test_it_follows_the_api_mpv_renders_with(window, tmp_path, monkeypatch):  # noqa: F811
    """On a build without 0020 it is off with Vulkan (the default API); when mpv renders with Direct3D 11 instead
    (a fallback) the picture is set again with it, and the other way round."""
    monkeypatch.delenv(SUBTITLES_AS_ON_SDR, raising=False)
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    window.backend.mpv_path = str(marked_build(tmp_path / 'mpv'))
    window.gpu_context = None
    window.apply_picture()
    assert SUBTITLES_AS_ON_SDR_OPTION not in (window.props.get('libplacebo-opts') or '')
    assert not window._subtitles_as_on_sdr_due()
    window.gpu_context = 'd3d11'
    assert window._subtitles_as_on_sdr_due()
    window.apply_picture()
    assert SUBTITLES_AS_ON_SDR_OPTION in window.props['libplacebo-opts'].split(',')
    assert not window._subtitles_as_on_sdr_due()
    window.gpu_context = 'winvk'
    assert window._subtitles_as_on_sdr_due()


def test_with_0020_vulkan_and_direct3d_11_both_have_it(window, tmp_path, monkeypatch):  # noqa: F811
    """With 0020 a change of API does not change it: no picture set again for it."""
    monkeypatch.delenv(SUBTITLES_AS_ON_SDR, raising=False)
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    window.backend.mpv_path = str(marked_build(tmp_path / 'mpv', vulkan=True))
    window.gpu_context = None
    window.apply_picture()
    assert SUBTITLES_AS_ON_SDR_OPTION in window.props['libplacebo-opts'].split(',')
    window.gpu_context = 'd3d11'
    assert not window._subtitles_as_on_sdr_due()
