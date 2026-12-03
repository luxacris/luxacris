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
