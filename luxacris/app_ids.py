# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The IDs Windows and the user's profile know the players by, one source each.

ORGANIZATION is QSettings' organization, so the registry root HKCU\\Software\\LuxAcris, and the
folder the players keep their data in under %LOCALAPPDATA% (history, logs, updates, Fit to this
GPU) and under %TEMP% (shader caches, the sign-in folder). The launchers' and the core's file
names are the bundle's (scripts/build_installer.py); installer/luxacris.iss defines the same
names, the registry root, ProgID and verb, and tests/test_installer_build.py holds them equal.
The AppUserModelIDs are app_identity's, the browser host's name browser_protocol's.
"""
import os
from pathlib import Path
import tempfile

ORGANIZATION = 'LuxAcris'

# QSettings scopes, HKCU\Software\LuxAcris\<name>.
BROWSER_SCOPE = (ORGANIZATION, 'BrowserPlayer')     # the browser player
PICTURE_SCOPE = (ORGANIZATION, 'Picture')           # the choices both players share: the picture's, the sound's
LOCAL_SCOPE = (ORGANIZATION, 'LocalPlayer')         # the local-files player, and the yt-dlp copy both run
MAINTENANCE_SCOPE = (ORGANIZATION, 'Maintenance')   # the yt-dlp and mpv update switches
PRESETS_SCOPE = (ORGANIZATION, 'Presets')           # the presets both desktop players share
YOUR_SHADERS_SCOPE = (ORGANIZATION, 'YourShaders')  # your shaders, both desktop players

# The Firefox add-on's ID (its manifest's browser_specific_settings.gecko.id: scripts/build_firefox_extension.py),
# which Firefox gives the native host; Edge's and Chrome's ID comes from edge-extension/manifest.json's key.
REPOSITORY = 'luxacris/luxacris'
RELEASES = f'https://github.com/{REPOSITORY}/releases'
FIREFOX_ADDON_ID = 'browser@luxacris.com'

BROWSER_EXE = 'LuxAcris-Browser.exe'    # the browser player's launcher
LOCAL_EXE = 'LuxAcris.exe'              # the local-files player's launcher
CORE_EXE = 'luxacris-core.exe'          # the frozen core both launchers start


def local_data():
    """%LOCALAPPDATA%\\LuxAcris (the temporary folder where there is no LOCALAPPDATA)."""
    return Path(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir()) / ORGANIZATION


def temp_data():
    """%TEMP%\\LuxAcris."""
    return Path(tempfile.gettempdir()) / ORGANIZATION
