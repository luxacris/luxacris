# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""PyInstaller's qtawesome hook with only the icon font the player draws.

The build passes this folder as --additional-hooks-dir, so this hook replaces PyInstaller's own
(`collect_data_files('qtawesome')` alone, tests/test_installer_build.py), which takes all twelve
fonts QtAwesome bundles with their charmaps. The player loads only Material Design Icons 6
(luxacris/icons.py, MDI6; tests check these names against it); the build stops on any other font in
the bundle (scripts/build_installer.py, left_out).
"""
from PyInstaller.utils.hooks import collect_data_files

# QtAwesome's files the freeze takes, relative to its package folder.
SHIPPED = ('fonts/materialdesignicons6-webfont-6.9.96.ttf', 'fonts/materialdesignicons6-webfont-charmap-6.9.96.json')

datas = collect_data_files('qtawesome', includes=list(SHIPPED))
