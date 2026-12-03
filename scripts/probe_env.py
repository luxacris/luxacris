# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Isolation for ad-hoc probes and scripts that make player windows or start mpv outside pytest.

Inside pytest, tests/conftest.py's autouse fixtures keep every test's files private. A script run on its own
has none of them: a PlayerWindow it makes writes the user's real Playback log (%LOCALAPPDATA%\\LuxAcris\\Logs),
Fit to this GPU's cache, the overlay log, the shared presets and Your shaders settings. Call ``isolate``
first (docs/dev/testing.md, "Probes outside pytest")::

    sys.path.insert(0, 'scripts'); import probe_env
    probe_env.isolate(os.path.join(tempfile.gettempdir(), 'my-probe'))      # before any luxacris import that makes a window

It sets the variables below to files under `scratch` (only those not set already, unless `force`) and, once
luxacris is importable, points the module-level paths that have no variable (the shared presets and Your
shaders files, Your shaders' folder, mpv's compiled-shader cache) there too. A probe's local player also
starts with its two display switches off (Match the display to the video, Turn on Windows HDR for HDR video;
the shipped player has them on), and Motion Off (the shipped player's Auto reads the display's modes): it changes
neither the display's mode nor Windows HDR unless the probe saves them on in the settings it gives the player.
That holds in the process that called ``isolate`` with
luxacris importable (or a test's window helper, which does the same): a process that imports luxacris only
later, or a command run through the wrapper below that makes its player itself, calls ``isolate`` (or
``patch_modules``) once luxacris imports, or saves both switches off in its player's settings
(``display/refresh_match`` and ``display/hdr_switch``, ``off``). The tests' window helpers
(make_youtube, make_local, film_window, the Player harness, tests/isolation.py) refuse to run outside pytest
until the variables are set, naming the missing ones. The player's generated shaders and the warm-up's clips
(config.SHADER_CACHE, %TEMP%\\LuxAcris\\Shaders) go to the probes' own folder, %TEMP%\\LuxAcris-probes\\Shaders,
kept between probes as the player's is between launches, so a warm start stays warm (tests/conftest.py
SHADER_CACHE_USERS); a probe that gives its child its own TEMP gives it its own folder.

Usage as a wrapper: ``probe_env.py <scratch> -- <command…>`` runs the command with the variables set, and
nothing else: the paths without a variable and the display switches are the command's own to set (above).
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile

# variable -> its file or folder under the scratch folder
VARIABLES = {
    'LUXACRIS_GPU_FIT_CACHE': 'gpu-fit.json',          # Fit to this GPU's measured costs (quality_tiers.CACHE_ENV)
    'LUXACRIS_LOG_DIR': 'logs',                        # the Playback log (player_log)
    'LUXACRIS_OVERLAY_LOG': 'overlay.log',             # the attached overlay's state log
    'LUXACRIS_TEST_GPU_CACHE': 'gpu-shaders',          # mpv's compiled programs (tests/conftest.py TEST_GPU_CACHE)
    'LUXACRIS_DISPLAY_MARKER': 'display-restore.json',  # the display mode to restore (display_mode)
    'LUXACRIS_HDR_MARKER': 'hdr-restore.json',          # Windows HDR to restore (local_hdr)
}
REQUIRED = ('LUXACRIS_GPU_FIT_CACHE', 'LUXACRIS_LOG_DIR', 'LUXACRIS_OVERLAY_LOG', 'LUXACRIS_TEST_GPU_CACHE')


def missing(environ=None):
    """The REQUIRED variables not set in `environ` (os.environ)."""
    environ = os.environ if environ is None else environ
    return [name for name in REQUIRED if not environ.get(name)]


def isolate(scratch, force=False, environ=None):
    """Set VARIABLES to paths under `scratch` (made) in `environ` (os.environ), and point the module paths
    without a variable there (patch_modules). Returns {variable: value} as set."""
    environ = os.environ if environ is None else environ
    base = Path(scratch).resolve()
    base.mkdir(parents=True, exist_ok=True)
    for name, leaf in VARIABLES.items():
        if force or not environ.get(name):
            environ[name] = str(base / leaf)
    environ['LUXACRIS_PROBE_SCRATCH'] = str(base)          # the paths without a variable (patch_modules)
    if environ is os.environ:
        patch_modules(base)
    return {name: environ[name] for name in VARIABLES}


# Every luxacris module that binds config.SHADER_CACHE when it is imported (tests/conftest.py's list, held
# equal by tests/test_safety_fixtures.py).
SHADER_CACHE_USERS = ('config', 'player_shaders', 'shader_warmup', 'user_shader_check', 'user_shader_player')


def probe_shaders():
    """The probes' generated shaders: %TEMP%\\LuxAcris-probes\\Shaders, beside the player's, kept between probes."""
    return Path(tempfile.gettempdir()) / 'LuxAcris-probes' / 'Shaders'


def patch_modules(base):
    """The paths without a variable and the display switches' defaults (off), when luxacris imports here
    (else nothing to do: a child process that imports it is a probe of its own and calls isolate itself)."""
    base = Path(base)
    try:
        from luxacris import backend, config, preset_player, user_shader_player
    except Exception:       # noqa: BLE001 - no Qt or luxacris here: nothing that writes them is imported either
        return
    # The generated shaders' folder: config and every module already holding its copy (a module imported
    # later binds config's).
    for name in SHADER_CACHE_USERS:
        module = sys.modules.get(f'luxacris.{name}')
        if module is not None:
            module.SHADER_CACHE = probe_shaders()
    preset_player.SHARED_FILE = base / 'presets-shared.ini'
    user_shader_player.SHARED_FILE = base / 'your-shaders-shared.ini'
    user_shader_player.FOLDER = base / 'your-shaders'
    backend.GPU_SHADER_CACHE = Path(os.environ.get('LUXACRIS_TEST_GPU_CACHE') or base / 'gpu-shaders')
    # The local player's display switches where the probe saved nothing: off, and Motion Off, not Auto, which reads
    # the display's modes (tests/conftest.py does the same).
    try:
        from luxacris import local_hdr, local_refresh
    except ImportError:     # a player without them has no such switches
        return
    local_refresh.MATCH_DEFAULT = 'off'
    local_hdr.DEFAULT = 'off'
    local_refresh.MOTION_DEFAULT = 'Off'


def main(argv):
    if len(argv) < 3 or argv[1] != '--':
        print(__doc__)
        print('usage: probe_env.py <scratch> -- <command…>')
        return 2
    env = dict(os.environ)
    isolate(argv[0], environ=env)
    return subprocess.call(argv[2:], env=env)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
