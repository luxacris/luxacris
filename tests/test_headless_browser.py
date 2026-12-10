# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The tests' headless browser leaves nothing behind when it fails to start: no process keeps
running and no profile folder stays (`with` never calls __exit__ when __enter__ raises)."""
import subprocess
import sys

import pytest

import headless_browser as hb


def test_a_browser_that_exits_at_start_is_reported_and_its_profile_removed():
    browser = hb.Browser(sys.executable)      # it refuses the browser's flags and exits at once
    with pytest.raises(RuntimeError, match='exited at start'):
        with browser:
            pass
    assert browser.process.poll() is not None and not browser.profile.exists()


def test_a_browser_that_never_opens_devtools_is_ended_and_its_profile_removed(monkeypatch):
    real = subprocess.Popen
    # A process that runs but never writes DevToolsActivePort, started with the real flags.
    monkeypatch.setattr(hb.subprocess, 'Popen', lambda args, **kw: real(
        [sys.executable, '-c', 'import time; time.sleep(60)'] if args[0] == sys.executable else args, **kw))
    monkeypatch.setattr(hb, 'START_SECONDS', 0.5)
    browser = hb.Browser(sys.executable)
    with pytest.raises(RuntimeError, match='did not open DevTools within 0.5 s'):
        with browser:
            pass
    assert browser.process.poll() is not None and not browser.profile.exists()


def test_the_tests_firefox_is_a_copy_of_the_installed_one_that_cannot_update(tmp_path, monkeypatch):
    """firefox_copy.own: the installed folder copied once per installed version (without the folder an update leaves
    to delete), updates off by its own policy; a new installed version makes a new copy and the old one goes, unless a
    Firefox still holds it. A test's Firefox is that copy, never the installed one."""
    import json
    installed = tmp_path / 'Mozilla Firefox'
    (installed / 'tobedeleted').mkdir(parents=True)
    (installed / 'firefox.exe').write_bytes(b'exe')
    monkeypatch.setattr(hb.firefox_copy, 'INSTALLED', (tmp_path / 'other' / 'firefox.exe', installed / 'firefox.exe'))
    monkeypatch.setattr(hb, 'ROOT', tmp_path)
    copies = tmp_path / '.tools' / 'firefox'
    for version in ('161.0.1', '162.0'):
        (installed / 'application.ini').write_text(f'[App]\nVendor=Mozilla\nVersion={version}\nBuildID=1\n')
        own = hb.own_firefox()
        assert own == copies / version / 'firefox.exe' and own.read_bytes() == b'exe'
        assert json.loads((own.parent / 'distribution' / 'policies.json').read_text()) == \
            {'policies': {'DisableAppUpdate': True}}
        assert not (own.parent / 'tobedeleted').exists()
        assert sorted(p.name for p in copies.iterdir()) == [version]
        assert hb.executable('firefox') == own and hb.Firefox().path == own      # never the installed one
    with open(own, 'rb'):                       # a Firefox runs from the copy: it stays, whole
        (installed / 'application.ini').write_text('[App]\nVersion=163.0\n')
        assert hb.own_firefox().parent.name == '163.0'
        assert sorted(p.name for p in copies.iterdir()) == ['162.0', '163.0']
        assert (own.parent / 'distribution' / 'policies.json').is_file()
    monkeypatch.setattr(hb.firefox_copy, 'INSTALLED', (tmp_path / 'none' / 'firefox.exe',))
    assert hb.own_firefox() is None and hb.executable('firefox') is None


def test_the_tests_firefox_is_taken_only_with_its_policy_and_a_half_made_copy_goes(tmp_path, monkeypatch):
    """A copy without its policy is made again; a half-made copy whose copier stopped goes, one another copier still
    makes stays."""
    import json
    import os
    import subprocess
    installed = tmp_path / 'Mozilla Firefox'
    installed.mkdir()
    (installed / 'firefox.exe').write_bytes(b'exe')
    (installed / 'application.ini').write_text('[App]\nVersion=162.0\n')
    copies = tmp_path / '.tools' / 'firefox'
    (copies / '162.0').mkdir(parents=True)
    (copies / '162.0' / 'firefox.exe').write_bytes(b'old')           # a copy without its policy
    stopped = subprocess.Popen([sys.executable, '-c', 'pass'])
    stopped.wait()
    for pid in (stopped.pid, os.getppid()):
        (copies / f'162.0.{pid}.partial').mkdir()
    own = hb.firefox_copy.own(tmp_path, installed / 'firefox.exe')
    assert own.read_bytes() == b'exe'
    assert json.loads((own.parent / 'distribution' / 'policies.json').read_text()) == \
        {'policies': {'DisableAppUpdate': True}}
    assert sorted(p.name for p in copies.iterdir()) == ['162.0', f'162.0.{os.getppid()}.partial']


def test_a_chromium_browser_is_never_firefox():
    """Browser drives Edge and Chrome; a Firefox program given by its path is no browser it starts."""
    with pytest.raises(ValueError, match='Firefox runs through Firefox'):
        hb.Browser('firefox')
    assert hb.executable(str(hb.firefox_copy.INSTALLED[0])) is None
