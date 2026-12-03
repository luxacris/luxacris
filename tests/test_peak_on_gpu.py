# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""HDR peak detection's results kept on the GPU (installer/mpv-patches/libplacebo-0010-*.patch): the player turns
the option on for an mpv whose libplacebo carries the patch's mark, in its picture and in the warm-up's and the
preparation's options alike (config.with_peak_on_gpu)."""
import pytest

from luxacris import mpv_build
from luxacris.config import (PEAK_ON_GPU_OPTION, PEAK_ON_GPU_PATCH, with_peak_on_gpu,
                             with_peak_on_gpu_arguments)

PATCH = 'libplacebo-0010-shaders-colorspace-peak-smoothing-on-the-gpu.patch'


def test_the_option_joins_the_others_on_a_build_that_carries_the_patch():
    assert PATCH.startswith(PEAK_ON_GPU_PATCH) and any(m.patch == PATCH for m in mpv_build.MARKS)
    props = {'libplacebo-opts': 'dither_temporal=yes'}
    assert with_peak_on_gpu(props, True)['libplacebo-opts'] == f'dither_temporal=yes,{PEAK_ON_GPU_OPTION}'
    assert with_peak_on_gpu({}, True)['libplacebo-opts'] == PEAK_ON_GPU_OPTION
    assert with_peak_on_gpu(props, False) == props                  # any other mpv: the option does not exist
    once = with_peak_on_gpu(props, True)
    assert with_peak_on_gpu(once, True) == once                     # never twice
    assert props == {'libplacebo-opts': 'dither_temporal=yes'}      # not changed in place


def test_a_warm_up_gets_the_option_in_its_one_libplacebo_opts():
    option = f'--libplacebo-opts={PEAK_ON_GPU_OPTION}'
    assert with_peak_on_gpu_arguments(['--a=1'], True) == ['--a=1', option]
    assert with_peak_on_gpu_arguments(['--libplacebo-opts=x=1', '--b'], True) == [
        f'--libplacebo-opts=x=1,{PEAK_ON_GPU_OPTION}', '--b']
    args = ['--libplacebo-opts=x=1']
    assert with_peak_on_gpu_arguments(args, False) == args and args == ['--libplacebo-opts=x=1']


def marked_build(folder, marked=True):
    """An mpv.exe with a libplacebo DLL beside it that has the patch's mark, or not."""
    folder.mkdir(exist_ok=True)
    mark = next(m for m in mpv_build.MARKS if m.patch == PATCH)
    (folder / 'mpv.exe').write_bytes(b'MZ libplacebo-372.dll')
    (folder / 'libplacebo-372.dll').write_bytes(b'MZ ' + (mark.text.encode('ascii') if marked else b''))
    mpv_build._lacking_at.cache_clear()
    return folder / 'mpv.exe'


@pytest.fixture
def window(tmp_path, monkeypatch):
    """A player playing a 1080p video (no mpv)."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    window.props = props
    window._recorded_api_value = None
    window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
    yield window
    window.close()


@pytest.mark.parametrize('marked', [True, False])
def test_the_picture_the_warm_up_and_the_preparation_have_it_alike(window, tmp_path, marked):
    """The option changes the programs libplacebo compiles: the warm-up and the preparation get it exactly where
    the player's picture has it, else the player's mpv compiles again what they compiled."""
    def has(args):
        opts = [arg for arg in args if arg.startswith('--libplacebo-opts=')]
        assert len(opts) <= 1, opts
        return bool(opts) and PEAK_ON_GPU_OPTION in opts[0].split('=', 1)[1].split(',')

    window.backend.mpv_path = str(marked_build(tmp_path / 'mpv', marked))
    window.apply_picture()
    assert (PEAK_ON_GPU_OPTION in (window.props.get('libplacebo-opts') or '').split(',')) is marked
    assert has(window.warmup_job_arguments()) is marked
    assert has(window.preparation_arguments('sdr')) is marked
    assert has(window.preparation_arguments('hdr')) is marked
