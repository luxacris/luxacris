# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The player's icons: Material Design Icons 6 glyphs (`mdi6.<name>`) drawn through QtAwesome.

Only that font is loaded, and only into this application (QFontDatabase.addApplicationFontFromData):
QtAwesome's own `qtawesome.icon` loads all twelve fonts it bundles and, on Windows, first copies
them into the user's `%LOCALAPPDATA%\\Microsoft\\Windows\\Fonts` and names them under HKCU's Fonts
key, at every start (and fails without WINDIR). Passing the font's folder to IconicFont skips that
install step. The installer ships only this font (scripts/build_installer.py, QTAWESOME_FONTS).
"""
import os
from pathlib import Path

# (prefix, font file, charmap file) in QtAwesome's fonts folder: the one font the player draws.
MDI6 = ('mdi6', 'materialdesignicons6-webfont-6.9.96.ttf', 'materialdesignicons6-webfont-charmap-6.9.96.json')
# QtAwesome's own switch: set, it skips the load into the application and reads the font from
# Windows' font folder instead (where it is not), so the player builds its font without it.
FORCE_SYSTEM_FONTS = 'QTA_FORCE_SYSTEM_FONTS_LOAD'
_font = None


def fonts_folder():
    """QtAwesome's fonts folder (in the frozen build `_internal/qtawesome/fonts`)."""
    import qtawesome
    return Path(qtawesome.__file__).resolve().parent / 'fonts'


def iconic_font():
    """The IconicFont holding MDI6 alone, made again when a new QApplication lost its font."""
    global _font
    from qtawesome import has_valid_font_ids
    from qtawesome.iconic_font import IconicFont
    if _font is None or MDI6[0] not in _font.fontids or not has_valid_font_ids(_font):
        # Before a QApplication exists IconicFont loads nothing; the next call tries again.
        forced = os.environ.pop(FORCE_SYSTEM_FONTS, None)
        try:
            _font = IconicFont((*MDI6, str(fonts_folder())))
        finally:
            if forced is not None:
                os.environ[FORCE_SYSTEM_FONTS] = forced
    return _font


def icon(*names, **options):
    """A QIcon of `mdi6.<name>` glyphs; takes qtawesome.icon's options (color, color_active, ...)."""
    return iconic_font().icon(*names, **options)
