# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The mpv process's start, its IPC lines and its lifetime (backend.MpvBackend, child_jobs, config.executable).

No mpv runs here: a program that cannot start stands in for a broken mpv, and Python processes for the
player and its children."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
NO_WINDOW = 0x08000000      # CREATE_NO_WINDOW


def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_an_mpv_that_cannot_start_gives_its_reason_once_and_no_wait(tmp_path, monkeypatch):
    """Windows reports a program that cannot start inside QProcess.start(): that reason is the one error,
    no wait for mpv's pipe follows (it would replace the reason with a timeout 10 s later), and the
    log does not say it started."""
    from luxacris.backend import MpvBackend
    broken = tmp_path / 'mpv.exe'
    broken.write_bytes(b'')                 # not a program: CreateProcess refuses it
    monkeypatch.setenv('LUXACRIS_MPV', str(broken))
    app()
    backend = MpvBackend()
    errors, journal = [], []
    backend.error.connect(errors.append)
    backend.journal = type('Journal', (), {'info': lambda self, line: journal.append(line)})()
    backend.start(0)
    assert backend.failed
    assert errors == ['The video renderer (mpv) could not start. Reinstall the players, or restart the PC.']
    assert not backend.retry.isActive()
    assert not any('mpv started' in line for line in journal)


def test_mpv_missing_names_what_to_do_for_the_build_it_is(monkeypatch):
    """An installed player without its mpv says reinstall and runs no other mpv. A source checkout never gets
    here: without its build config.executable raises MissingBuild, which the backend shows as it is
    (tests/test_checkout_mpv.py)."""
    from luxacris import backend as backend_module
    monkeypatch.delenv('LUXACRIS_MPV', raising=False)
    monkeypatch.setattr(backend_module, 'executable', lambda name: None)
    app()
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    backend = backend_module.MpvBackend()
    errors, notes = [], []
    backend.error.connect(errors.append)
    backend.note = notes.append
    backend.start(0)
    assert backend.failed and errors == ['The video renderer (mpv) is missing from this installation. '
                                         'Reinstall the players.']
    assert notes == ['Player: mpv was not found in this installation']


def test_an_installed_player_never_takes_an_mpv_from_path(tmp_path, monkeypatch):
    """Off means off: with the installer's mpv gone, an mpv of the user's own on PATH is another build;
    the installed player finds none (and says so), and a source checkout without its own build neither."""
    from luxacris import config, mpv_updates
    own = tmp_path / 'path' / 'mpv.exe'
    own.parent.mkdir()
    own.write_bytes(b'')
    monkeypatch.delenv('LUXACRIS_MPV', raising=False)
    monkeypatch.setattr(config, 'ROOT', tmp_path / 'install')
    monkeypatch.setattr(config.shutil, 'which', lambda name: str(own) if name == 'mpv' else None)
    monkeypatch.setattr(mpv_updates, 'updated_mpv', lambda: None)
    monkeypatch.setattr(sys, 'executable', str(tmp_path / 'install' / 'LuxAcris.exe'))
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    assert config.executable('mpv') is None
    monkeypatch.delattr(sys, 'frozen')
    config.checkout_mpv.cache_clear()
    with pytest.raises(config.MissingBuild):        # a checkout runs its own build only (config.checkout_mpv)
        config.executable('mpv')
    config.checkout_mpv.cache_clear()


def test_a_failed_field_check_reaches_the_players_log(tmp_path, monkeypatch):
    """Deinterlacing Auto's check fails (here its mpv cannot start): the reason and mpv's last output go
    to the owner's persistent log (its journal), not to a logger no handler reads."""
    from PySide6.QtCore import QObject
    from luxacris import field_check
    monkeypatch.setattr(field_check, 'ENABLED', True)
    monkeypatch.setattr(field_check.FieldCheck, 'CACHE', {})
    video = tmp_path / 'a.mkv'
    video.write_bytes(b'\0' * 64)
    broken = tmp_path / 'mpv.exe'
    broken.write_bytes(b'')
    app()
    owner = QObject()
    lines = []
    owner.journal = type('Journal', (), {'info': lambda self, line: lines.append(line)})()
    check = field_check.FieldCheck(owner, executable=str(broken))
    verdicts = []
    check.finished.connect(lambda key, verdict: verdicts.append(verdict))
    assert check.start(str(video))
    assert verdicts and verdicts[0].progressive is None
    assert lines == ['field check: the check could not start mpv; mpv said: ']


def test_an_ipc_line_that_is_not_utf8_still_counts():
    """mpv passes a file's strings through as they are: a track title in a legacy 8-bit encoding makes
    its JSON line invalid UTF-8. The reply still reaches the player (the byte replaced), and its request
    is answered."""
    from luxacris.backend import MpvBackend
    app()
    backend = MpvBackend()
    events = []
    backend.event.connect(events.append)
    backend.first_track_request = 7
    backend.pending[7] = ('get_property', 'track-list')
    title = 'Café'.encode('cp1252')        # b'Caf\xe9': not UTF-8
    line = b'{"request_id": 7, "error": "success", "data": [{"id": 1, "type": "audio", "title": "' + title + b'"}]}'
    backend.lines.append(line)
    backend.lines.append(b'["not", "a", "message"]')        # valid JSON, not an object: skipped
    backend._dispatch()
    tracks = [e['data'] for e in events if e.get('name') == 'track-list']
    assert tracks == [[{'id': 1, 'type': 'audio', 'title': 'Caf�'}]]
    assert 7 not in backend.pending


def test_live_status_survives_unreadable_preview_metadata(monkeypatch):
    from luxacris.backend import MpvBackend
    from luxacris import storyboards

    app()
    backend = MpvBackend()
    events = []
    backend.event.connect(events.append)
    def unreadable(info):
        raise ValueError('missing preview')
    monkeypatch.setattr(storyboards, 'storyboard', unreadable)
    backend.pending[1] = ('get_property', 'user-data/mpv/ytdl/json-subprocess-result')
    info = {'id': 'live-video', 'live_status': 'is_live'}
    backend.lines.append(json.dumps({'request_id': 1, 'data': {'stdout': json.dumps(info)}}).encode())
    backend._dispatch()
    metadata = next(e['data'] for e in events if e.get('name') == 'storyboard')
    assert metadata == {'video': 'live-video', 'live': True, 'recorded': False}


def test_web_extraction_result_belongs_to_the_loaded_file(monkeypatch):
    from luxacris.backend import MpvBackend

    app()
    backend = MpvBackend()
    def command(*args):
        backend.request_id += 1
        backend.pending[backend.request_id] = args
        return backend.request_id

    monkeypatch.setattr(backend, "command", command)
    extraction = {"status": 0, "stdout": '{"id":"made-up"}'}
    for data, expected in [(extraction, True), (None, False), ({**extraction, "status": 1}, False)]:
        backend.lines.append(b'{"event":"file-loaded"}')
        backend._dispatch()
        assert backend.ytdl_extracted is None
        current = backend.request_id
        prop = ("get_property", "user-data/mpv/ytdl/json-subprocess-result")
        assert backend.pending[current] == prop
        backend.pending[0] = prop  # an answer from a previous file
        backend.lines.append(json.dumps({"request_id": 0, "data": extraction}).encode())
        backend._dispatch()
        assert backend.ytdl_extracted is None
        backend.lines.append(json.dumps({"request_id": current, "data": data}).encode())
        backend._dispatch()
        assert backend.ytdl_extracted is expected


def test_the_backend_puts_its_mpv_in_the_job(tmp_path, monkeypatch):
    """Every mpv the backend starts goes in child_jobs.MPV, so it ends with the player (a crash
    included). A Python that refuses mpv's options stands in for mpv."""
    from luxacris import backend as backend_module, child_jobs
    from PySide6.QtCore import QProcess
    contained = []
    monkeypatch.setattr(child_jobs, 'contain_mpv', lambda pid: contained.append(pid) or True)
    monkeypatch.setattr(backend_module, 'executable', lambda name: sys._base_executable)
    app()
    backend = backend_module.MpvBackend()
    backend.start(0, web=False)
    try:
        assert contained and contained[0] == backend.process.processId() != 0
    finally:
        backend.closing = True
        backend.retry.stop()
        if backend.process.state() != QProcess.ProcessState.NotRunning:
            backend.process.kill()
            backend.process.waitForFinished(3000)


def _alive(pid):
    import ctypes
    k32 = ctypes.WinDLL('kernel32')
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    k32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    k32.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = k32.OpenProcess(0x00100000, False, pid)        # SYNCHRONIZE
    if not handle:
        return False
    try:
        return k32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT: still running
    finally:
        k32.CloseHandle(handle)


CORE = '''
import subprocess, sys, time
sys.path.insert(0, {root!r})
from luxacris import child_jobs
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], creationflags=0x08000000)
print(child.pid, child_jobs.contain_mpv(child.pid), flush=True)
time.sleep(60)
'''


@pytest.mark.skipif(os.name != 'nt', reason='Windows Job objects')
def test_a_contained_child_ends_when_the_player_dies(tmp_path):
    """The player killed (no closeEvent, no atexit: a crash, Task Manager): the mpv it put in the job
    ends with it. The base interpreter, not a venv's launcher: killing a launcher leaves its child."""
    script = tmp_path / 'core.py'
    script.write_text(CORE.format(root=str(ROOT)), encoding='utf-8')
    core = subprocess.Popen([sys._base_executable, '-I', str(script)], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, creationflags=NO_WINDOW)
    child = None
    try:
        pid, contained = core.stdout.readline().decode().split()
        child = int(pid)
        assert contained == 'True' and _alive(child)
        core.kill()
        core.wait(10)
        deadline = time.monotonic() + 10
        while _alive(child) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _alive(child)
    finally:
        if core.poll() is None:
            core.kill()
        if child is not None and _alive(child):
            subprocess.run(['taskkill', '/F', '/PID', str(child)], capture_output=True, creationflags=NO_WINDOW)


@pytest.mark.skipif(os.name != 'nt', reason='Windows Job objects')
def test_a_job_ends_its_own_children_only(tmp_path):
    """Job.terminate ends that job's processes (matrix_cores' probe after its timeout), not another job's."""
    from luxacris import child_jobs
    probe, other = child_jobs.Job(), child_jobs.Job()
    sleeper = [sys._base_executable, '-c', 'import time; time.sleep(60)']
    a = subprocess.Popen(sleeper, creationflags=NO_WINDOW)
    b = subprocess.Popen(sleeper, creationflags=NO_WINDOW)
    try:
        assert probe.assign(int(a._handle)) and other.assign(int(b._handle))
        assert probe.terminate()
        assert a.wait(10) == 1
        assert b.poll() is None
    finally:
        for p in (a, b):
            if p.poll() is None:
                p.kill()
                p.wait(10)
        other.terminate()
