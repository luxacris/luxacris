# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Windows launcher: no console subsystem, intact framing, clean EOF shutdown."""
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import queue
import threading
import uuid

import pytest

from luxacris.native_host import read_message, write_message

pytestmark = [pytest.mark.integration, pytest.mark.skipif(os.name != 'nt', reason='Windows native launcher')]


@pytest.fixture(scope='module')
def launcher():
    from scripts.build_native_host import build
    # A browser can hold the registered host open. Test a separate binary in the
    # same .tools directory so the launcher still resolves the development root.
    target = Path(__file__).parents[1] / '.tools' / f'native-host-test-{uuid.uuid4().hex}.exe'
    result = build(target)
    yield result
    target.unlink(missing_ok=True)


def test_console_free_launcher_preserves_framing_and_exits_on_eof(launcher):
    data = Path(launcher).read_bytes()
    pe = struct.unpack_from('<I', data, 0x3c)[0]
    assert struct.unpack_from('<H', data, pe + 24 + 68)[0] == 2  # Windows GUI subsystem
    payload = io.BytesIO()
    for request in (41, 42):
        write_message(payload, {'action':'invalid', 'requestId':request})
    run = subprocess.run([str(launcher), 'chrome-extension://hngamgidfblpfhbdfbmfajahnjcmamhf/'],
        input=payload.getvalue(), capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    assert run.returncode == 0, run.stderr
    result = io.BytesIO(run.stdout)
    for request in (41, 42):
        response = read_message(result)
        assert response['requestId'] == request and response['ok'] is False
    assert read_message(result) is None
    assert subprocess.run([str(launcher), 'invalid-origin'], timeout=10,
                          creationflags=subprocess.CREATE_NO_WINDOW).returncode == 1
    # The origin must match exactly, without a trailing newline.
    assert subprocess.run([str(launcher), 'chrome-extension://hngamgidfblpfhbdfbmfajahnjcmamhf/\n'],
                          timeout=10, creationflags=subprocess.CREATE_NO_WINDOW).returncode == 1


def test_launcher_takes_firefox_s_arguments_and_only_our_add_on(launcher):
    """Firefox passes the host manifest's path, then the add-on's ID (MDN, Native messaging): only our ID, exactly,
    starts the host; an origin first is Chromium's, whatever follows it."""
    from luxacris.app_ids import FIREFOX_ADDON_ID as addon
    manifest = r'C:\Users\x\firefox-native-host.json'
    origin = 'chrome-extension://hngamgidfblpfhbdfbmfajahnjcmamhf/'
    payload = io.BytesIO()
    write_message(payload, {'action': 'invalid', 'requestId': 5})

    def run(*args):
        return subprocess.run([str(launcher), *args], input=payload.getvalue(), capture_output=True, timeout=15,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    for args in ((manifest, addon), (manifest, addon, 'extra'), (origin, addon), (origin, '--parent-window=0')):
        answer = run(*args)
        assert answer.returncode == 0, (args, answer.stderr)
        assert read_message(io.BytesIO(answer.stdout))['requestId'] == 5, args
    for args in ((), (manifest,), (manifest, 'other@example.com'), (manifest, addon + '\n'), (manifest, addon + ' x'),
                 (manifest, addon.upper()), (manifest, '{0e9b3e6c-1f0b-4c8e-9d5f-3a1b2c3d4e5f}')):
        assert run(*args).returncode == 1, args


def test_launcher_carries_messages_at_the_size_limit(launcher):
    from luxacris.browser_protocol import MAX_MESSAGE
    payload = io.BytesIO()
    request = {'action': 'invalid', 'requestId': 7, 'pad': ''}
    request['pad'] = 'x' * (MAX_MESSAGE - len(json.dumps(request)))
    write_message(payload, request)
    assert len(payload.getvalue()) == MAX_MESSAGE + 4
    run = subprocess.run([str(launcher), 'chrome-extension://hngamgidfblpfhbdfbmfajahnjcmamhf/'],
        input=payload.getvalue(), capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    assert run.returncode == 0, run.stderr
    response = read_message(io.BytesIO(run.stdout))
    assert response['requestId'] == 7 and response['ok'] is False


def test_launcher_reports_a_missing_runtime_on_stderr_only(tmp_path):
    from scripts.build_native_host import build
    lone = build(tmp_path / 'Папка с пробелом' / '.tools' / 'native-host.exe')
    run = subprocess.run([str(lone), 'chrome-extension://hngamgidfblpfhbdfbmfajahnjcmamhf/'], input=b'',
        capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    assert run.returncode == 1 and run.stdout == b''
    assert b'not found' in run.stderr and b'python.exe' in run.stderr


def test_launcher_replies_before_browser_closes_input(launcher):
    """EOF-only tests miss buffering that deadlocks a persistent browser port."""
    process = subprocess.Popen([str(launcher), 'chrome-extension://hngamgidfblpfhbdfbmfajahnjcmamhf/'],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW)
    responses = queue.Queue()

    def receive():
        while (message := read_message(process.stdout)) is not None:
            responses.put(message)

    reader = threading.Thread(target=receive, daemon=True)
    reader.start()
    try:
        for request in (101, 102, 103):
            # A real browser keeps this pipe open for the whole playback session.
            write_message(process.stdin, {'action':'invalid', 'requestId':request})
            response = responses.get(timeout=5)
            assert response['requestId'] == request and response['ok'] is False
            assert process.poll() is None
        process.stdin.close()
        assert process.wait(timeout=5) == 0
    finally:
        if not process.stdin.closed:
            process.stdin.close()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        reader.join(timeout=2)
        process.stdout.close()
        process.stderr.close()
