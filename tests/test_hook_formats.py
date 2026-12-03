# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Hook outputs at the components their shaders declare (installer/mpv-patches/libplacebo-0007-*.patch): the
player turns the option on for an mpv whose libplacebo carries the patch's mark, with either API, and not while a
shader of the user's runs (config.with_hook_formats)."""
import pytest

from luxacris import mpv_build
from luxacris.config import (COMPACT_HOOKS_OPTION, COMPACT_HOOKS_PATCH, ShaderChain, with_hook_formats,
                             with_hook_formats_arguments)

PATCH = 'libplacebo-0007-renderer-hook-outputs-with-declared-components.patch'


def chain(*stages):
    out = ShaderChain()
    for i, stage in enumerate(stages):
        out = out.add(stage, f'C:/shaders/{stage}-{i}.glsl')
    assert list(out.stages) == list(stages)
    return out


def test_the_option_joins_the_dither_options_on_a_build_that_carries_the_patch():
    props = {'glsl-shaders': chain('restore', 'deband', 'chroma'), 'libplacebo-opts': 'dither_temporal=yes'}
    on = with_hook_formats(props, True)
    assert on['libplacebo-opts'] == f'dither_temporal=yes,{COMPACT_HOOKS_OPTION}'
    assert with_hook_formats({**props, 'libplacebo-opts': ''}, True)['libplacebo-opts'] == COMPACT_HOOKS_OPTION
    assert with_hook_formats(props, False) == props                   # any other mpv: the option does not exist
    assert props['libplacebo-opts'] == 'dither_temporal=yes'          # not changed in place


def test_a_shader_of_the_users_runs_as_upstream_mpv_runs_it():
    for stage in ('custom', 'custom_double', 'custom_scaled', 'custom_output'):
        props = {'glsl-shaders': chain('restore', stage), 'libplacebo-opts': ''}
        assert with_hook_formats(props, True)['libplacebo-opts'] == 'compact_hook_fbos=no', stage


def test_a_warm_up_gets_the_option_in_its_one_libplacebo_opts():
    """mpv keeps the last --libplacebo-opts whole: the option joins it, never a second one beside it."""
    option = f'--libplacebo-opts={COMPACT_HOOKS_OPTION}'
    assert with_hook_formats_arguments(['--a=1'], True) == ['--a=1', option]
    assert with_hook_formats_arguments(['--libplacebo-opts=', '--b'], True) == [option, '--b']
    joined = with_hook_formats_arguments(['--libplacebo-opts=x=1', '--libplacebo-opts=dither_temporal=yes'], True)
    assert joined == ['--libplacebo-opts=x=1', f'--libplacebo-opts=dither_temporal=yes,{COMPACT_HOOKS_OPTION}']
    args = ['--libplacebo-opts=dither_temporal=yes']
    for off in ((False, False), (True, True)):
        assert with_hook_formats_arguments(args, *off) == args, off
    assert args == ['--libplacebo-opts=dither_temporal=yes']                # not changed in place


def marked_build(folder, marked=True):
    """An mpv.exe with a libplacebo DLL beside it that has the patch's mark, or not."""
    mark = next(m for m in mpv_build.MARKS if m.patch == PATCH)
    (folder / 'mpv.exe').write_bytes(b'MZ libplacebo-372.dll')
    (folder / 'libplacebo-372.dll').write_bytes(b'MZ ' + (mark.text.encode('ascii') if marked else b''))
    mpv_build._lacking_at.cache_clear()
    return folder / 'mpv.exe'


def test_the_libplacebo_dll_says_whether_the_mpv_carries_the_patch(tmp_path):
    (tmp_path / 'stock').mkdir()
    (tmp_path / 'stock' / 'mpv.exe').write_bytes(b'MZ one static mpv.exe')
    assert not mpv_build.carries(str(tmp_path / 'stock' / 'mpv.exe'), COMPACT_HOOKS_PATCH)   # no DLL: stock
    (tmp_path / 'old').mkdir()
    assert not mpv_build.carries(str(marked_build(tmp_path / 'old', marked=False)), COMPACT_HOOKS_PATCH)
    (tmp_path / 'new').mkdir()
    assert mpv_build.carries(str(marked_build(tmp_path / 'new')), COMPACT_HOOKS_PATCH)
    assert not mpv_build.carries(None, COMPACT_HOOKS_PATCH)
    assert PATCH.startswith(COMPACT_HOOKS_PATCH)


@pytest.fixture
def window(tmp_path, monkeypatch):
    """A player on a build that carries the patch, playing a 1080p video with Restore (no mpv)."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    mpv = marked_build(tmp_path)
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    window.props = props
    window.backend.mpv_path = str(mpv)
    window.set_picture({'artifacts': True, 'restorer': 'Restore · compressed video'})
    window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
    window._video_format_changed()
    yield window
    window.close()


def on(window):
    return COMPACT_HOOKS_OPTION in (window.props.get('libplacebo-opts') or '')


def context(window, name):
    window._event({'event': 'property-change', 'name': 'current-gpu-context', 'data': name})


def test_the_picture_has_them_with_either_api(window, tmp_path, monkeypatch):
    """Direct3D 11 and Vulkan alike, asked for or named by mpv, so a fallback changes nothing here; never on
    another mpv."""
    window._recorded_api_value = None                   # no preparation recorded
    window.apply_picture()
    assert on(window)
    for name in ('d3d11', 'winvk', 'd3d11'):
        context(window, name)
        assert on(window), name
    window.gpu_context = None
    for api in ('d3d11', 'vulkan'):
        monkeypatch.setenv('LUXACRIS_GPU_API', api)
        window.apply_picture()
        assert on(window), api
    window.backend.mpv_path = str(tmp_path / 'other' / 'mpv.exe')           # not one of ours
    window.apply_picture()
    assert not on(window)


def test_the_warm_up_and_the_preparation_compile_with_the_players_option(window):
    """The hook formats are part of each program: the warm-up mpv and the preparation's get the option exactly
    where the player's picture has it, else the player's mpv compiles again what they compiled."""
    def has(args):
        opts = [arg for arg in args if arg.startswith('--libplacebo-opts=')]
        assert len(opts) <= 1, opts                             # one value: a second would replace the first
        return bool(opts) and COMPACT_HOOKS_OPTION in opts[0].split('=', 1)[1].split(',')

    window._recorded_api_value = None                   # no preparation recorded

    def same():
        window.apply_picture()
        warm, prepared = window.warmup_job_arguments(), window.preparation_arguments('sdr')
        assert has(warm) is on(window) and has(prepared) is on(window)
        assert not has(window.warmup_arguments())               # a check of the user's shaders: never
        return on(window)

    assert same()                               # Vulkan asked for
    context(window, 'winvk')
    assert same()
    context(window, 'd3d11')
    assert same()
    assert window.rca_warmup is None or window.rca_warmup.arguments == window.warmup_job_arguments
    window.enable_rca_warmup(delay_ms=10 ** 6)
    assert has(window.rca_warmup.arguments())
    window.rca_warmup.stop()
