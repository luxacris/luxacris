# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The tests' window helpers outside pytest (an ad-hoc probe importing them): refused until the isolation
variables are set (scripts/probe_env.py), so a probe never writes the user's Playback log, Fit to this GPU's
cache or overlay log. Inside pytest, conftest.py's autouse fixtures isolate every test and this does nothing."""
import importlib.util
import os
from pathlib import Path

_PROBE_ENV = Path(__file__).resolve().parent.parent / 'scripts' / 'probe_env.py'


def probe_env():
    spec = importlib.util.spec_from_file_location('probe_env', _PROBE_ENV)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def in_pytest():
    return bool(os.environ.get('PYTEST_VERSION') or os.environ.get('PYTEST_CURRENT_TEST'))     # (set for the session)


def require_isolated(helper):
    """Raise RuntimeError naming the missing variables when `helper` runs outside pytest without them;
    with them, the paths without a variable go to the probe's scratch folder too (probe_env.patch_modules)."""
    if in_pytest():
        return
    env = probe_env()
    gone = env.missing()
    if gone:
        raise RuntimeError(f'{helper} outside pytest writes the user\'s own files: set {", ".join(gone)} '
                           '(scripts/probe_env.py: isolate(scratch), or probe_env.py <scratch> -- <command>)')
    env.patch_modules(os.environ.get('LUXACRIS_PROBE_SCRATCH') or Path(os.environ['LUXACRIS_LOG_DIR']).parent)
