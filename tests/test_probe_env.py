# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""scripts/probe_env.py and the tests' window helpers outside pytest (tests/isolation.py): a probe that makes
a player window without the isolation variables is refused, naming them; isolate() sets them under the
probe's scratch folder and points the paths without a variable there."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest

from isolation import probe_env

ROOT = Path(__file__).resolve().parent.parent
PROBE = '''
import sys
sys.path[:0] = [{root!r}, {tests!r}]
from test_youtube_parity import make_youtube
try:
    make_youtube(None, None)
except RuntimeError as error:
    print('REFUSED', error)
'''


def outside_pytest(tmp_path, **extra):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith('PYTEST_') and k not in probe_env().VARIABLES and k != 'LUXACRIS_PROBE_SCRATCH'}
    env.update(QT_QPA_PLATFORM='offscreen', **extra)
    script = tmp_path / 'probe.py'
    script.write_text(PROBE.format(root=str(ROOT), tests=str(ROOT / 'tests')), encoding='utf-8')
    return subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True, timeout=120,
                          cwd=str(tmp_path), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def test_a_window_helper_outside_pytest_is_refused_naming_the_variables(tmp_path):
    result = outside_pytest(tmp_path)
    assert 'REFUSED test_youtube_parity.make_youtube outside pytest writes the user\'s own files: set ' \
           'LUXACRIS_GPU_FIT_CACHE, LUXACRIS_LOG_DIR, LUXACRIS_OVERLAY_LOG, LUXACRIS_TEST_GPU_CACHE' in result.stdout, result.stderr
    result = outside_pytest(tmp_path, LUXACRIS_GPU_FIT_CACHE=str(tmp_path / 'fit.json'))
    assert 'set LUXACRIS_LOG_DIR, LUXACRIS_OVERLAY_LOG, LUXACRIS_TEST_GPU_CACHE' in result.stdout, result.stderr


DEFAULTS = '''
import sys
sys.path[:0] = [{root!r}, {tests!r}, {scripts!r}]
{first}
from luxacris import local_hdr, local_refresh
print('DEFAULTS', local_refresh.MATCH_DEFAULT, local_hdr.DEFAULT, local_refresh.MOTION_DEFAULT)
'''


def defaults_in_a_child(tmp_path, first, wrapped):
    """What a process outside pytest reads as the two display switches' defaults after `first`; wrapped: run
    through `probe_env.py <scratch> -- <command>`."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith('PYTEST_') and k not in probe_env().VARIABLES and k != 'LUXACRIS_PROBE_SCRATCH'}
    script = tmp_path / 'child.py'
    script.write_text(DEFAULTS.format(root=str(ROOT), tests=str(ROOT / 'tests'), scripts=str(ROOT / 'scripts'),
                                      first=first.format(scratch=str(tmp_path / 'scratch'))), encoding='utf-8')
    command = [sys.executable, str(script)]
    if wrapped:
        command = [sys.executable, str(ROOT / 'scripts' / 'probe_env.py'), str(tmp_path / 'scratch'), '--', *command]
    result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120, cwd=str(tmp_path),
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    lines = [line for line in result.stdout.splitlines() if line.startswith('DEFAULTS')]
    assert result.returncode == 0 and len(lines) == 1, result.stderr[-2000:]
    return lines[0]


@pytest.mark.parametrize('first, wrapped, defaults', [
    ('import probe_env; probe_env.isolate({scratch!r})', False, 'off off Off'),     # a probe that isolates itself
    ("from isolation import require_isolated; require_isolated('a window helper')", True, 'off off Off'),
    ('', True, 'same on Auto'),     # the wrapper sets the variables and nothing else: this command's own to set
])
def test_the_display_switches_of_a_probe_outside_pytest(tmp_path, first, wrapped, defaults):
    """docs/dev/testing.md, The display switches: off once the probe's own process is isolated (isolate, or a
    test's window helper); the wrapper alone does not reach the command's process."""
    pytest.importorskip('PySide6')
    assert defaults_in_a_child(tmp_path, first, wrapped) == f'DEFAULTS {defaults}'


def test_patch_modules_starts_a_probes_player_with_the_display_switches_off(tmp_path, monkeypatch,
                                                                           shipped_display_defaults):
    """A probe's local player changes neither the display's mode nor Windows HDR where the probe saved nothing:
    the two switches' defaults (shipped on) read off once the probe is isolated."""
    pytest.importorskip('PySide6')
    import importlib
    from luxacris import backend, local_hdr, local_refresh, preset_player, user_shader_player
    module = probe_env()
    modules = [importlib.import_module(f'luxacris.{name}') for name in module.SHADER_CACHE_USERS]
    for target, name in [*((m, 'SHADER_CACHE') for m in modules), (backend, 'GPU_SHADER_CACHE'),
                         (preset_player, 'SHARED_FILE'), (user_shader_player, 'SHARED_FILE'),
                         (user_shader_player, 'FOLDER')]:
        monkeypatch.setattr(target, name, getattr(target, name))       # restored after the test
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path / 'temp'))
    assert (local_refresh.MATCH_DEFAULT, local_hdr.DEFAULT, local_refresh.MOTION_DEFAULT) == ('same', 'on', 'Auto')
    module.patch_modules(tmp_path / 'scratch')
    assert (local_refresh.MATCH_DEFAULT, local_hdr.DEFAULT, local_refresh.MOTION_DEFAULT) == ('off', 'off', 'Off')


def test_patch_modules_points_the_generated_shaders_at_the_probes_folder(tmp_path, monkeypatch):
    """A probe's generated shaders and warm-up clips go to the probes' folder under its TEMP, kept between
    probes (a warm start stays warm), never the user's: config.SHADER_CACHE and every imported module's copy."""
    pytest.importorskip('PySide6')
    import importlib
    module = probe_env()
    modules = [importlib.import_module(f'luxacris.{name}') for name in module.SHADER_CACHE_USERS]
    from luxacris import backend, preset_player, user_shader_player
    for target, name in [*((m, 'SHADER_CACHE') for m in modules), (backend, 'GPU_SHADER_CACHE'),
                         (preset_player, 'SHARED_FILE'), (user_shader_player, 'SHARED_FILE'),
                         (user_shader_player, 'FOLDER')]:
        monkeypatch.setattr(target, name, getattr(target, name))       # restored after the test
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path / 'temp'))     # the probe's TEMP
    module.patch_modules(tmp_path / 'scratch')
    folder = tmp_path / 'temp' / 'LuxAcris-probes' / 'Shaders'
    assert {m.__name__: m.SHADER_CACHE for m in modules} == {m.__name__: folder for m in modules}


def test_isolate_sets_every_variable_under_the_scratch_folder_and_keeps_those_set():
    env = {'LUXACRIS_LOG_DIR': r'C:\elsewhere\logs'}
    module = probe_env()
    values = module.isolate(Path(os.environ['LUXACRIS_LOG_DIR']).parent / 'probe-scratch', environ=env)
    assert set(values) == set(module.VARIABLES) and not module.missing(env)
    assert env['LUXACRIS_LOG_DIR'] == r'C:\elsewhere\logs'
    scratch = Path(env['LUXACRIS_PROBE_SCRATCH'])
    assert all(Path(env[name]).parent == scratch for name in module.VARIABLES if name != 'LUXACRIS_LOG_DIR')
    forced = module.isolate(scratch, force=True, environ=env)
    assert Path(forced['LUXACRIS_LOG_DIR']) == scratch / 'logs'
