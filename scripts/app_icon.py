# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Launcher, installer and extension icons, rendered at build time from the Breakout SVGs.

One icon for every launcher: LuxAcris-Browser.exe, LuxAcris.exe
(also the local player's "Open with" DefaultIcon = LuxAcris.exe,0), the installer and
the uninstall entry all show the standard Breakout mark; the folder variant is never used.
Every .ico holds luxacris.brand.ICON_SIZES (16, 20, 24, 32, 40, 48, 64, 96, 128 and 256 px).
Each size comes from its own drawing (luxacris.brand.HINTED): 16, 24 and 32 px are hinted, 20
uses the 24 px drawing and 40 px up the full one. Rendered with QtSvg; run as a script, on Qt's
offscreen platform (no window and no desktop access); imported, in the process's own Qt application.

  python scripts/app_icon.py [folder]          launcher .ico files (default build/icons)
  python scripts/app_icon.py --assets          luxacris/assets/breakout.ico (runs from source:
                                               taskbar relaunch icon, jump list; kept current
                                               by tests/test_app_identity.py)
  python scripts/app_icon.py --extension       edge-extension/icons/app-*.png
  python scripts/app_icon.py --wizard [folder] installer wizard images (default build/wizard)
"""
import os
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from luxacris import brand  # noqa: E402

LAUNCHERS = ('LuxAcris-Browser.exe', 'LuxAcris.exe')
SIZES = brand.ICON_SIZES
# The extension's manifest icons (Chromium: 16 toolbar, 32 Windows, 48 extensions page,
# 128 install dialog and store).
EXTENSION_SIZES = (16, 32, 48, 128)
EXTENSION_ICONS = ROOT / 'edge-extension' / 'icons'
SOURCE_ICON = brand.ASSETS / 'breakout.ico'
# Inno Setup 6.7's wizard image areas at 100, 125, 150, 175, 200, 225 and 250 % scale (ISetup.chm,
# WizardImageFile / WizardSmallImageFile): Setup picks the best match of each list.
WIZARD_SIZES = ((202, 386), (269, 515), (336, 643), (403, 772), (430, 824), (498, 953), (534, 1022))
WIZARD_SMALL_SIZES = (58, 77, 97, 116, 124, 143, 159)
_app = None


def ico(images):
    """An ICO container of PNG-compressed images [(size, png bytes)] (Windows Vista+)."""
    header = struct.pack('<HHH', 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, data = b'', b''
    for size, png in images:
        if not (0 < size <= 256 and png.startswith(b'\x89PNG')):
            raise ValueError(f'an icon image must be a PNG of 1 to 256 px, not {size} px')
        # Width/height 0 means 256 in an ICONDIRENTRY.
        entries += struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    return header + entries + data


def _application():
    global _app
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None:
        _app = QApplication(['luxacris-icons'])     # the platform is the launch's (QT_QPA_PLATFORM)


def png(image):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, 'PNG'):            # the save itself, never inside an assert (python -O)
        raise RuntimeError('Qt could not write the image as PNG')
    buffer.close()
    return bytes(data)


def render(size):
    """One PNG of the Breakout mark at `size` px, from that size's drawing."""
    _application()
    return png(brand.render_mark(size))


def icon_file():
    """The Breakout .ico: every SIZES rendering, each from its own drawing."""
    return ico([(size, render(size)) for size in SIZES])


def write_source_icon(path=SOURCE_ICON):
    """The .ico a run from source shows (luxacris.app_identity.ICON)."""
    path = Path(path)
    path.write_bytes(icon_file())
    return path


def write_icons(folder):
    """{launcher name: .ico path}: the same Breakout icon for every launcher."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    data = icon_file()
    result = {}
    for launcher in LAUNCHERS:
        path = folder / (Path(launcher).stem + '.ico')
        path.write_bytes(data)
        result[launcher] = path
    return result


def wizard_image(width, height):
    """The Welcome / Finished page image: the mark on the ink surface, centred a little above
    the middle (the page's text names the product; the image carries the brand)."""
    _application()
    from PySide6.QtGui import QColor, QImage, QPainter
    from luxacris import design_tokens
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(design_tokens.SURFACE_BASE))
    size = round(width * 0.56)
    painter = QPainter(image)
    painter.drawImage((width - size) // 2, round(height * 0.38) - size // 2, brand.render_mark(size))
    painter.end()
    return image


def write_wizard_images(folder):
    """([large image paths], [small image paths]) for every scale Inno Setup offers: the large
    one opaque, the small one the mark alone on transparency (it sits on the page header)."""
    _application()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    large, small = [], []
    for width, height in WIZARD_SIZES:
        path = folder / f'wizard-{width}x{height}.png'
        path.write_bytes(png(wizard_image(width, height)))
        large.append(path)
    for size in WIZARD_SMALL_SIZES:
        path = folder / f'wizard-small-{size}.png'
        path.write_bytes(render(size))
        small.append(path)
    return large, small


def write_extension_icons(folder=EXTENSION_ICONS):
    """{size: path} of the extension's manifest icons, app-<size>.png."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    result = {}
    for size in EXTENSION_SIZES:
        path = folder / f'app-{size}.png'
        path.write_bytes(render(size))
        result[size] = path
    return result


if __name__ == '__main__':
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')     # drawing into images only
    if sys.argv[1:] == ['--extension']:
        print(write_extension_icons())
    elif sys.argv[1:] == ['--assets']:
        print(write_source_icon())
    elif sys.argv[1:2] == ['--wizard']:
        print(write_wizard_images(sys.argv[2] if len(sys.argv) > 2 else ROOT / 'build/wizard'))
    else:
        print(write_icons(sys.argv[1] if len(sys.argv) > 1 else ROOT / 'build/icons'))
