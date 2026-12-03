# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""PyInstaller's PySide6 hook without Mesa's software OpenGL.

The build passes this folder as --additional-hooks-dir, so this hook replaces PyInstaller's own
(the same calls, tests/test_installer_build.py). Its extra Qt binaries on Windows are ANGLE, ICU and
`opengl32sw.dll`, a 20 MB software OpenGL that Qt loads only for an OpenGL context on a machine
without a GPU driver's OpenGL. The player creates none: its widgets are drawn without OpenGL, and
mpv renders in a process of its own. The build stops when the file is in the bundle
(scripts/build_installer.py, left_out).
"""
import os

from PyInstaller.utils.hooks import check_requirement
from PyInstaller.utils.hooks.qt import pyside6_library_info, ensure_single_qt_bindings_package

# Extra Qt binaries (lower-case base names) the freeze never collects.
LEFT_OUT_BINARIES = ('opengl32sw.dll',)

ensure_single_qt_bindings_package("PySide6")

if pyside6_library_info.version is not None:
    hiddenimports = ['shiboken6', 'inspect']
    if check_requirement("PySide6 >= 6.4.0"):
        hiddenimports += ['PySide6.support.deprecated']
    binaries = [(source, target) for source, target in pyside6_library_info.collect_extra_binaries()
                if os.path.basename(source).lower() not in LEFT_OUT_BINARIES]
