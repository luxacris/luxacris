# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The launchers (scripts/app_launcher.cs) with a core that fails. In check_installer's check modes,
--package-check and --self-check, the error goes to stderr and the exit status, never the error box, and no
startup-error log is written; a user's start still shows the box and writes the log. Both launchers are
built with csc beside a stub core that fails, and run on a hidden Win32 desktop
(LUXACRIS_HIDDEN_DESKTOP_TESTS=1), so a box never reaches the user's desktop. Their log folder is the test's
own (LUXACRIS_LOG_DIR) and so are the local launcher's display and HDR markers: the module first checks
that the source honours the override and that the user's real log folder is not written, and stops
before any launcher runs otherwise."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import build_native_host  # noqa: E402

HIDDEN_DESKTOP = os.environ.get('LUXACRIS_HIDDEN_DESKTOP_TESTS') == '1'
ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt',
                                reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')

STUB = '''internal static class Stub {
    private static int Main(string[] args) {
        System.Console.Error.Write("stub core failed: " + string.Join(" ", args));
        return 3;
    }
}
'''


def known_local_app_data():
    """%LOCALAPPDATA% as the launcher finds it: the known folder (SHGetKnownFolderPath), not the variable."""
    class GUID(ctypes.Structure):
        _fields_ = [('a', wintypes.DWORD), ('b', wintypes.WORD), ('c', wintypes.WORD), ('d', ctypes.c_ubyte * 8)]
    folder_id = GUID(0xF1B32785, 0x6FBA, 0x4FCF, (ctypes.c_ubyte * 8)(0x9D, 0x55, 0x7B, 0x8E, 0x7F, 0x15, 0x70, 0x91))
    path = ctypes.c_wchar_p()
    shell = ctypes.WinDLL('shell32')
    shell.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                                           ctypes.POINTER(ctypes.c_wchar_p)]
    assert shell.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(path)) == 0
    try:
        return Path(path.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(path)


def user_logs():
    """The user's real startup-error logs: {name: modification time}."""
    folder = known_local_app_data() / 'LuxAcris' / 'Logs'
    return {p.name: p.stat().st_mtime_ns for p in folder.glob('startup-error*.txt')} if folder.is_dir() else {}


@pytest.fixture(scope='module')
def launchers(tmp_path_factory):
    # Before any launcher runs: the source takes its log folder from LUXACRIS_LOG_DIR, and keeps the box
    # for a user's start only. Otherwise stop here: a run could write the user's real log.
    source = (ROOT / 'scripts/app_launcher.cs').read_text(encoding='utf-8')
    body = source[source.index('private static string LogFolder()'):source.index('private static string SaveLog')]
    assert 'Environment.GetEnvironmentVariable("LUXACRIS_LOG_DIR")' in body and 'return folder;' in body
    save = source[source.index('private static string SaveLog'):source.index('[STAThread]')]
    assert 'string folder = LogFolder();' in save
    folder = tmp_path_factory.mktemp('launchers')
    stub = folder / 'stub.cs'
    stub.write_text(STUB, encoding='utf-8')
    build_native_host.build(folder / 'luxacris-core.exe', stub)
    build_native_host.build(folder / 'LuxAcris-Browser.exe', ROOT / 'scripts/app_launcher.cs')
    build_native_host.build(folder / 'LuxAcris.exe', ROOT / 'scripts/app_launcher.cs', defines=('LOCAL_PLAYER',))
    return folder


@pytest.fixture
def real_logs_untouched():
    before = user_logs()
    yield
    assert user_logs() == before, "the user's real startup-error log was written"


def launch(folder, tmp_path, *args, timeout=60):
    """-> (status, output, the names in the test's own log folder)."""
    from hidden_desktop import run
    logs = tmp_path / 'logs'
    env = dict(os.environ, LUXACRIS_LOG_DIR=str(logs), LUXACRIS_DISPLAY_MARKER=str(tmp_path / 'display-restore.json'),
               LUXACRIS_HDR_MARKER=str(tmp_path / 'hdr-restore.json'))
    status, output = run([str(folder / args[0]), *args[1:]], env=env, cwd=tmp_path, timeout=timeout)
    return status, output, sorted(p.name for p in logs.glob('*')) if logs.is_dir() else []


@pytest.mark.parametrize('launcher, mode, core_args', [
    ('LuxAcris-Browser.exe', '--package-check', '--package-check report.json'),
    ('LuxAcris.exe', '--self-check', '--local --self-check report.json')])
def test_a_check_mode_reports_a_failing_core_on_stderr_without_a_box(launchers, tmp_path, real_logs_untouched,
                                                                    launcher, mode, core_args):
    status, output, logs = launch(launchers, tmp_path, launcher, mode, 'report.json')
    assert status == 3, output[-2000:]
    assert 'could not start' in output and 'Exit status 3' in output, output
    assert f'stub core failed: {core_args}' in output, output
    assert 'timed out' not in output, 'no box waited for a click'
    assert logs == [], 'no startup-error log in a check mode'


def test_a_users_start_still_shows_the_box_and_writes_the_log(launchers, tmp_path, real_logs_untouched):
    """The same failure from a user's start: the log is written (in the test's folder) and the box waits for
    a click, here until the timeout ends it."""
    status, output, logs = launch(launchers, tmp_path, 'LuxAcris-Browser.exe', timeout=8)
    assert 'timed out after 8 s' in output, output
    assert logs == ['startup-error.txt']
    assert 'stub core failed:' in (tmp_path / 'logs' / 'startup-error.txt').read_text(encoding='utf-8')
