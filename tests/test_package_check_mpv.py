# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The package check's windows in the real players (LUXACRIS_INTEGRATION=1, Windows): its main() run from the
checkout in a process of its own, where no test fixture parks a window, with the bundle-only part
(check_bundle) left out, since the checkout is no installed copy, and a clipboard of its own in place of the
user's (the guide's copy buttons write to it; the real clipboard is never written). Every window it shows
stays off the desktop, and the test samples the foreground window itself while the check runs: none of the
check's processes may own it. Under scripts/fgwatch.py too the run makes 0 foreground changes (docs/dev/testing.md)."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.name != 'nt', reason='Requires a Windows GPU desktop and mpv')]

ROOT = Path(__file__).resolve().parent.parent
# The check as luxacris-core.exe --package-check runs it (scripts/frozen_entry.py), its bundle part aside, with
# a clipboard of its own (as tests/test_package_check.py's Clipboard): what was copied to it goes to argv[2]. Kept
# off the registry as the conftest keeps a test (keep_release_check_contained): the switches' store (yt-dlp, mpv,
# new versions: Browser setup reads them) a file beside argv[2].
RUNNER = '''
import json
from pathlib import Path
import sys
from PySide6.QtCore import QMimeData, QSettings
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication
from luxacris import app_ids, package_check


class Clipboard:
    def __init__(self):
        self.data, self.texts = QMimeData(), []

    def mimeData(self, *_):
        return self.data

    def setMimeData(self, data, *_):
        self.data = data
        self.texts.append(data.text())

    def setText(self, text, *_):
        data = QMimeData()
        data.setText(text)
        self.setMimeData(data)

    def text(self, *_):
        return self.data.text()

    def clear(self, *_):
        self.setMimeData(QMimeData())


CLIPBOARD = Clipboard()
QGuiApplication.clipboard = QApplication.clipboard = staticmethod(lambda: CLIPBOARD)
package_check.check_bundle = lambda report: report.update(bundle='left out: a checkout')
copies = Path(sys.argv[2])
app_ids.MAINTENANCE_SCOPE = (str(copies.with_name('maintenance.ini')), QSettings.Format.IniFormat)
sys.argv = ['luxacris-core.exe', '--package-check', sys.argv[1]]
code = package_check.main()
copies.write_text(json.dumps(CLIPBOARD.texts), encoding='utf-8')
sys.exit(code)
'''
# The check's mpv compiles into a folder of the tests' own, kept between runs (a cold cache costs seconds).
TEMP = Path(os.environ.get('TEMP') or os.environ.get('TMP') or '.') / 'LuxAcris-tests' / 'package-check'


def foreground_owners(process, every=0.02):
    """Samples the foreground window while `process` runs: -> (its owners' pids in order of change, the pids of
    `process` and every process seen below it)."""
    import psutil
    user32 = ctypes.WinDLL('user32')
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    owners, tree, last = [], {process.pid}, None
    while process.poll() is None:
        try:
            tree.update(child.pid for child in psutil.Process(process.pid).children(recursive=True))
        except psutil.Error:
            pass
        hwnd = user32.GetForegroundWindow()
        if hwnd != last:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            owners.append(pid.value)
            last = hwnd
        time.sleep(every)
    return owners, tree


def test_the_package_checks_windows_stay_off_the_desktop(tmp_path):
    TEMP.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, 'LOCALAPPDATA': str(tmp_path / 'localappdata'), 'TEMP': str(TEMP), 'TMP': str(TEMP),
           'LUXACRIS_GPU_FIT_CACHE': str(tmp_path / 'gpu-fit.json'), 'LUXACRIS_LOG_DIR': str(tmp_path / 'logs'),
           'LUXACRIS_OVERLAY_LOG': str(tmp_path / 'overlay.log'),
           'LUXACRIS_HDR_MARKER': str(tmp_path / 'hdr-restore.json'),
           'LUXACRIS_DISPLAY_MARKER': str(tmp_path / 'display-mode.json'),
           'PYTHONPATH': str(ROOT)}
    for name in ('localappdata', 'logs'):
        (tmp_path / name).mkdir()
    report = tmp_path / 'report.json'
    copies = tmp_path / 'clipboard.json'
    log = tmp_path / 'check.log'
    with log.open('w', encoding='utf-8') as output:
        check = subprocess.Popen([sys.executable, '-c', RUNNER, str(report), str(copies)], cwd=ROOT, env=env, stdout=output,
                                 stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        sampled = {}
        sampler = threading.Thread(target=lambda: sampled.update(zip(('owners', 'tree'), foreground_owners(check))))
        sampler.start()
        try:
            check.wait(timeout=300)
        finally:
            check.kill()
            sampler.join(10)
    result = json.loads(report.read_text(encoding='utf-8'))
    assert check.returncode == 0 and result['ok'], (result, log.read_text(encoding='utf-8')[-2000:])
    taken = [pid for pid in sampled['owners'] if pid in sampled['tree']]
    assert not taken, ('a process of the check took the foreground', sampled)
    assert result['bundle'] == 'left out: a checkout' and result['renderer'] == 'gpu-next'
    assert 'windows off the desktop' in result['checks']
    # The guide and both players were shown, all of them parked before they were shown.
    assert {'ExtensionSetup', 'PlayerWindow', 'LocalPlayerWindow'} <= set(result['windows']), result['windows']
    assert result['windows_moved_back'] == 0, result
    assert (tmp_path / 'setup-edge.png').is_file() and (tmp_path / 'setup-chrome.png').is_file()
    # the guide's copies went to the check's own clipboard, and the check put back what it held (nothing)
    written = json.loads(copies.read_text(encoding='utf-8'))
    assert written[0].endswith('edge-extension') and written[1:3] == ['edge://extensions', 'chrome://extensions'], written
    assert written[3:] == [''], written
