# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""conftest.keep_test_players_offscreen: the test players' mpv renders and is muted in every tier, the
desktop-focus tier (LUXACRIS_FOREGROUND_TESTS=1) too: no test plays sound.
conftest.ON_HIDDEN_DESKTOP: true only on a desktop other than the user's, whatever the environment says."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

import conftest
import hidden_desktop

pytestmark = pytest.mark.skipif(not conftest.QT, reason='needs PySide6')


def test_the_tests_generated_shaders_never_go_to_the_users_folder(tmp_path):
    """Generated shaders and warm-up clips: TEST_SHADERS in config and in every module holding a copy, and a
    warm-up made without a folder takes it when made, never the user's %TEMP%\\LuxAcris\\Shaders."""
    import importlib
    from luxacris import app_ids, shader_warmup
    folder, user = Path(conftest.TEST_SHADERS), app_ids.temp_data() / 'Shaders'
    assert folder != user and user not in folder.parents
    for name in conftest.SHADER_CACHE_USERS:
        assert importlib.import_module(f'luxacris.{name}').SHADER_CACHE == folder, name
    assert shader_warmup.RcaWarmup(cache=tmp_path / 'cache').shaders == folder


def test_a_user_shader_folder_test_points_every_imported_module_at_the_users_folder(monkeypatch, tmp_path):
    """tests_shader_folder: a module of SHADER_CACHE_USERS first imported during an earlier test kept the tests'
    folder; a test marked user_shader_folder points it, and every other imported copy, at config's own folder
    (the user's) for its run, and an unmarked one at the tests' folder."""
    import types
    from luxacris import config, player_shaders, user_shader_check
    user, tests_folder = tmp_path / 'user', Path(conftest.TEST_SHADERS)
    monkeypatch.setattr(config, 'SHADER_CACHE', user)                           # the user's, as at import
    monkeypatch.setattr(user_shader_check, 'SHADER_CACHE', tests_folder)       # first imported in an earlier test
    monkeypatch.setattr(player_shaders, 'SHADER_CACHE', tests_folder)

    def request(marker):
        return types.SimpleNamespace(node=types.SimpleNamespace(get_closest_marker=lambda name: name == marker))
    conftest.tests_shader_folder.__wrapped__(request('user_shader_folder'), monkeypatch)
    assert (config.SHADER_CACHE, user_shader_check.SHADER_CACHE, player_shaders.SHADER_CACHE) == (user, user, user)
    conftest.tests_shader_folder.__wrapped__(request(None), monkeypatch)
    assert {config.SHADER_CACHE, user_shader_check.SHADER_CACHE, player_shaders.SHADER_CACHE} == {tests_folder}


# Paths made from config.SHADER_CACHE at import that tests and probes point away on their own: mpv's
# compiled-shader cache (TEST_GPU_CACHE) and Your shaders' folder (keep_your_shaders_private); probe_env both.
OWN_PATHS = {('config', 'GPU_SHADER_CACHE'), ('user_shader_player', 'FOLDER')}


def import_time(tree):
    """The nodes Python evaluates when the module is imported: all but the bodies of functions and lambdas
    (their defaults and decorators are evaluated then)."""
    import ast
    todo = list(tree.body)
    while todo:
        node = todo.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            todo += [*getattr(node, 'decorator_list', ()), *node.args.defaults,
                     *(d for d in node.args.kw_defaults if d is not None)]
        else:
            todo += list(ast.iter_child_nodes(node))


def test_every_module_holding_the_shader_folder_is_pointed_away_from_the_users():
    """Each luxacris module (subpackages too) that binds config.SHADER_CACHE when it is imported, at its top
    level or in a block there, is in conftest's and probe_env's SHADER_CACHE_USERS; none keeps a path made from
    it then (but OWN_PATHS, pointed away on their own) or takes it as a function's default (bound once, before
    any test points it); and no test or public script binds it when imported. It reads the name SHADER_CACHE:
    an alias (`from .config import SHADER_CACHE as S`, then a path made from S) or a getattr with a built name
    gets past it, by design (contrived; a reviewer reads those)."""
    import ast
    from isolation import probe_env
    root = Path(conftest.__file__).resolve().parents[1]

    def reads(node):
        return (isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load)
                and getattr(node, 'id', getattr(node, 'attr', None)) == 'SHADER_CACHE')

    binds, copies, defaults = {'config'}, [], []
    for path in sorted((root / 'luxacris').rglob('*.py')):
        parts = path.relative_to(root / 'luxacris').with_suffix('').parts
        name = '.'.join(parts[:-1] if parts[-1] == '__init__' else parts)
        tree = ast.parse(path.read_text(encoding='utf-8'))
        own = {node.lineno for node in tree.body if isinstance(node, ast.Assign)
               and any((name, getattr(target, 'id', None)) in OWN_PATHS for target in node.targets)}
        for node in import_time(tree):
            if isinstance(node, ast.ImportFrom) and any(alias.name == 'SHADER_CACHE' for alias in node.names):
                binds.add(name)
            elif reads(node) and node.lineno not in own:
                copies.append(f'{name}:{node.lineno}')
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                given = [*node.args.defaults, *(d for d in node.args.kw_defaults if d is not None)]
                if any(reads(n) for d in given for n in ast.walk(d)):
                    defaults.append(f'{name}:{node.lineno}')
    assert binds == set(conftest.SHADER_CACHE_USERS) == set(probe_env().SHADER_CACHE_USERS)
    assert copies == [] and defaults == []
    outside = []
    for path in sorted([*(root / 'tests').glob('*.py'), *(root / 'scripts').glob('*.py')]):
        for node in import_time(ast.parse(path.read_text(encoding='utf-8'))):
            if (isinstance(node, ast.ImportFrom) and 'config' in (node.module or '')
                    and any(alias.name == 'SHADER_CACHE' for alias in node.names)) or reads(node):
                outside.append(f'{path.parent.name}/{path.name}:{node.lineno}')
    assert outside == []


def test_a_tests_player_starts_with_the_display_switches_off():
    """keep_local_features_contained: where a test saved nothing, neither switch acts on the display, and Motion
    is Off, not Auto (which reads the display's modes)."""
    from luxacris import config, local_hdr, local_refresh
    assert (local_refresh.MATCH_DEFAULT, local_hdr.DEFAULT, config.DEFAULT_MOTION) == ('off', 'off', 'Off')
    assert conftest.SHIPPED_DISPLAY_DEFAULTS == {'match': 'same', 'hdr': 'on', 'motion': 'Auto'}


@pytest.mark.parametrize('turn', [1, 2])
def test_one_tests_rate_change_is_not_just_now_for_the_next(turn):
    """keep_local_features_contained: each test starts with no refresh rate changed lately."""
    import time
    from luxacris import local_refresh
    assert not local_refresh.mode_changed_recently()
    local_refresh._CHANGED[0] = time.monotonic()
    assert local_refresh.mode_changed_recently()


@pytest.mark.parametrize('turn', [1, 2])
def test_one_tests_matrix_verdict_is_not_the_next_tests_and_no_check_runs(turn):
    """no_matrix_check: the matrix cores' check is off for the tests' players (no mpv of its, no kept
    verdict read), and a verdict given to matrix_cores in one test is gone in the next."""
    from luxacris import matrix_check, matrix_cores
    assert matrix_check.ENABLED is False and matrix_cores._CHECKS == {}
    matrix_cores.checked(0x10DE, 0x2786, 2400, False, 'slower than the plain passes here')
    assert matrix_cores._CHECKS


def test_the_shipped_display_defaults_come_back_for_the_tests_that_ask(shipped_display_defaults):
    from luxacris import config, local_hdr, local_refresh
    assert shipped_display_defaults == {'match': 'same', 'hdr': 'on', 'motion': 'Auto'}
    assert (local_refresh.MATCH_DEFAULT, local_hdr.DEFAULT, config.DEFAULT_MOTION) == ('same', 'on', 'Auto')


@pytest.mark.parametrize('foreground', [False, True], ids=['routine', 'desktop focus'])
def test_the_test_players_are_muted_in_every_tier(monkeypatch, foreground):
    from luxacris import backend, config
    with monkeypatch.context() as m:
        m.setattr(conftest, 'FOREGROUND', foreground)
        m.setattr(backend, 'renderer_arguments', config.renderer_arguments)    # as before this test's own fixture
        conftest.keep_test_players_offscreen.__wrapped__(m)
        arguments = backend.renderer_arguments()
    assert arguments == [*config.renderer_arguments(), '--force-render=yes', '--mute=yes'], arguments


@pytest.mark.parametrize('names, hidden', [(('Default', 'Default'), False),
                                           (('luxacris-hidden-7', 'Default'), True),
                                           (('luxacris-hidden-7', None), False),
                                           ((None, 'Default'), False)])
def test_only_another_desktop_counts_as_hidden(monkeypatch, names, hidden):
    monkeypatch.setattr(hidden_desktop, 'desktop_names', lambda: names)
    assert hidden_desktop.off_the_input_desktop() is hidden


@pytest.mark.skipif(os.name != 'nt', reason='Windows desktops')
def test_this_process_is_on_the_input_desktop():
    """The routine suite runs on the desktop the user sees: its tests never count as hidden, even with
    LUXACRIS_ON_HIDDEN_DESKTOP=1 set."""
    own, shown = hidden_desktop.desktop_names()
    if conftest.ON_HIDDEN_DESKTOP or shown is None:
        pytest.skip('this process runs on a hidden desktop, or the input desktop cannot be read')
    assert own == shown and not hidden_desktop.off_the_input_desktop()


@pytest.mark.skipif(os.name != 'nt', reason='Windows desktops')
def test_conftest_on_the_input_desktop_is_not_hidden_whatever_the_environment_says():
    """conftest, imported in a process on the user's desktop with LUXACRIS_ON_HIDDEN_DESKTOP=1 set:
    ON_HIDDEN_DESKTOP is False, so the tests that run only on a hidden desktop stay skipped there."""
    own, shown = hidden_desktop.desktop_names()
    if shown is None or own != shown:
        pytest.skip('this process runs on a hidden desktop, or the input desktop cannot be read')
    tests = Path(__file__).resolve().parent
    code = (f'import sys; sys.path.insert(0, {str(tests)!r}); import conftest; '
            'print("ON_HIDDEN_DESKTOP", conftest.ON_HIDDEN_DESKTOP)')
    child = subprocess.run([sys.executable, '-c', code], cwd=tests.parent, capture_output=True, text=True,
                           env={**os.environ, 'LUXACRIS_ON_HIDDEN_DESKTOP': '1'}, timeout=120,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    assert child.returncode == 0, child.stderr[-2000:]
    assert child.stdout.split()[-2:] == ['ON_HIDDEN_DESKTOP', 'False'], child.stdout[-500:]


def _ended(pid, wait_s=5):
    """Whether the process with this id has ended (waited for up to `wait_s`)."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x00100000, False, pid)      # SYNCHRONIZE
    if not handle:
        return True                                             # gone (its id is not reused this soon)
    try:
        return kernel32.WaitForSingleObject(handle, int(wait_s * 1000)) == 0
    finally:
        kernel32.CloseHandle(handle)


@pytest.mark.skipif(os.name != 'nt', reason='Windows desktops and Job objects')
@pytest.mark.parametrize('sleep, timeout, grace, ends', [
    (0, 60, 30, 'exits'), (600, 5, 30, 'times out'), (600, 20, -15, 'wrapper ended')])
def test_nothing_a_hidden_desktop_run_starts_outlives_it(monkeypatch, tmp_path, sleep, timeout, grace, ends):
    """The command starts a process of its own that would sleep for ten minutes, then exits, times out in
    the wrapper, or outlasts the wrapper's own limit (GRACE_S made short). In each case neither the command
    nor what it started still runs when run() returns, and the run's log file is gone. No window is made,
    on any desktop."""
    monkeypatch.setattr(hidden_desktop, 'GRACE_S', grace)
    temp = tmp_path / 'temp'
    temp.mkdir()
    monkeypatch.setattr(hidden_desktop.tempfile, 'tempdir', str(temp))
    pids = tmp_path / 'pids.txt'
    script = tmp_path / 'spawn.py'
    script.write_text('import os, subprocess, sys, time\n'
                      'child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])\n'
                      f'open({str(pids)!r}, "w").write(f"{{os.getpid()}} {{child.pid}}")\n'
                      'time.sleep(float(sys.argv[1]))\n', encoding='utf-8')
    status, output = hidden_desktop.run([sys.executable, str(script), str(sleep)], timeout=timeout)
    command, grandchild = (int(pid) for pid in pids.read_text().split())
    assert _ended(command) and _ended(grandchild), (ends, output)
    assert status == (0 if ends == 'exits' else 1), (status, output)
    assert ('timed out after' in output) is (ends == 'times out'), output
    assert not list(temp.iterdir()), 'the log file is removed'


CLOSED_PLAYER = """\
import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QTimer

import test_local_player
from luxacris import app

SEEN = Path(os.environ['LUXACRIS_SEEN'])


def closed_player(tmp_path, monkeypatch, call):
    window, _ = test_local_player.make_window(tmp_path, monkeypatch)
    window.close()
    QTimer.singleShot(0, lambda: call(window))
"""

POSTED_CALLS = CLOSED_PLAYER + """

def test_a_posted_call_meets_the_tests_stand_in(tmp_path, monkeypatch):
    monkeypatch.setattr(app, 'STAND_IN', 'patched', raising=False)
    closed_player(tmp_path, monkeypatch, lambda window: SEEN.write_text(getattr(app, 'STAND_IN', 'unpatched')))


def test_a_posted_call_reaches_the_open_url_dialog(tmp_path, monkeypatch):
    closed_player(tmp_path, monkeypatch, lambda window: window.ask_url())


def polls():
    while True:
        time.sleep(0.05)


def test_a_posted_call_leaves_a_thread_running(tmp_path, monkeypatch):
    closed_player(tmp_path, monkeypatch, lambda window: threading.Thread(target=polls, daemon=True).start())
"""


def test_a_closed_players_posted_calls_run_before_the_tests_stand_ins_and_checks_end(tmp_path):
    """conftest.delete_closed_players delivers the calls a player the test closed left posted (a start of mpv
    queued when the window was made, a settings write) while the stand-ins the test's monkeypatch made still
    hold, and before the fixtures' checks of what a test reached (a real dialog, a thread left running), so
    those checks see what the calls did. A pytest run of its own, with these tests' conftest: each test makes
    a player, closes it and posts a call."""
    tests = Path(__file__).resolve().parent
    inner = tmp_path / 'inner'
    inner.mkdir()
    (inner / 'test_posted.py').write_text(POSTED_CALLS, encoding='utf-8')
    seen = tmp_path / 'seen.txt'
    env = {key: value for key, value in os.environ.items()
           if key not in ('PYTEST_XDIST_WORKER', 'PYTEST_XDIST_WORKER_COUNT', 'PYTEST_XDIST_TESTRUNUID',
                          'PYTEST_CURRENT_TEST', 'PYTEST_ADDOPTS')}
    env.update(LUXACRIS_SEEN=str(seen), PYTHONPATH=os.pathsep.join([str(tests), str(tests.parent)]),
               PYTHONIOENCODING='utf-8')
    run = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-rE', '-p', 'no:cacheprovider', '-p', 'conftest',
                          '--rootdir', str(inner), '--basetemp', str(tmp_path / 'inner-temp'),
                          str(inner / 'test_posted.py')], cwd=tests.parent, env=env, capture_output=True,
                         text=True, encoding='utf-8', errors='replace', timeout=300,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    output = run.stdout + run.stderr
    assert seen.read_text() == 'patched', output[-2000:]
    assert '3 passed, 2 errors' in output, output[-2000:]
    errors = dict(re.findall(r'_+ ERROR at teardown of (\w+) _+\n(.*?)(?=\n_+ ERROR at teardown |\n=+ short test)',
                             output, re.S))
    assert sorted(errors) == ['test_a_posted_call_leaves_a_thread_running',
                              'test_a_posted_call_reaches_the_open_url_dialog'], output[-2000:]
    assert 'a test reached the real Open URL dialog' in errors['test_a_posted_call_reaches_the_open_url_dialog']
    assert 'the test left threads running' in errors['test_a_posted_call_leaves_a_thread_running']
