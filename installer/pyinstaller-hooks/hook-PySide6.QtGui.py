# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""PyInstaller's PySide6.QtGui hook without Qt Virtual Keyboard and Qt PDF.

The build passes this folder as --additional-hooks-dir, so this hook replaces PyInstaller's own
(user hooks take precedence; PyInstaller's is `add_qt6_dependencies(__file__)` alone,
tests/test_installer_build.py). QtGui's plugin types include platforminputcontexts, whose only
plugin in the PySide6 wheels is Qt Virtual Keyboard's: GPL-3.0-only, not under the LGPL, and of no
use to the player. It would pull in Qt6VirtualKeyboard.dll and, through it, Qt Quick, Qml and
OpenGL. Leaving the plugin out leaves them out; the build checks that none of its files ships
(scripts/build_installer.py, left_out). The imageformats plugin `qpdf.dll` reads PDF pages as
images through `Qt6Pdf.dll` (PDFium inside); the player opens no PDF and reads its own images by
their suffix (SVG, ICO, the seek thumbnails' JPEG), so both stay out too.
"""
import os

from PyInstaller.utils.hooks.qt import add_qt6_dependencies

# Plugin files (lower-case base names) the freeze never collects.
LEFT_OUT_PLUGINS = ('qtvirtualkeyboardplugin.dll', 'qpdf.dll')

hiddenimports, binaries, datas = add_qt6_dependencies(__file__)
binaries = [(source, target) for source, target in binaries
            if os.path.basename(source).lower() not in LEFT_OUT_PLUGINS]
