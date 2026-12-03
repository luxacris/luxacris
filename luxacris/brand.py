# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The product's names and its Breakout logo, in one place.

The brand appears at most once per screen (docs/brand/design-code.md, "Once per
screen"): window titles, the YouTube player's header mark, the local player's home
page lockup, the installer and the extension popup. Rows, statuses, menus, tooltips, the I overlay
and log lines use bare plugin names or "the player".

The logo is drawn from the SVGs in luxacris/assets (copies of docs/brand/svg, kept
equal by tests/test_brand.py). Every launcher, window and the installer use the
same standard Breakout mark; the folder variant is never used.
"""
from pathlib import Path

BRAND = 'Lux Acris'   # always two words in text a user reads; LuxAcris only in IDs and file names
# The names (docs/dev/names.md).
PLAYER_NAME = 'Lux Acris for the browser'   # the browser's player (LuxAcris-Browser.exe) and the extension
LOCAL_PLAYER_NAME = BRAND                   # the local-files player (LuxAcris.exe): just "Lux Acris"
# The browser connection (native-host.exe): its manifests' description and its FileDescription, which Task
# Manager shows while a browser runs it; messages say "the browser connection" (docs/dev/names.md).
HOST_DESCRIPTION = f'{BRAND} browser connection'

ASSETS = Path(__file__).resolve().parent / 'assets'
# Icon sizes every ICO holds and the window icon offers: Windows' small (16 px), taskbar and
# Start (24, 32), large (32, 48) and Explorer view sizes (64-256) at 100-250 % display scale.
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
# The drawing each size is rendered from: 16, 24 and 32 px have their own hinted drawing
# (snapped to whole pixels, details removed); 20 is the 24 px drawing and everything from
# 40 up the full one (design-code.md section 6: never scale the 256 px drawing down to 16).
HINTED = {16: 'breakout-16.svg', 20: 'breakout-24.svg', 24: 'breakout-24.svg', 32: 'breakout-32.svg'}
FULL = 'breakout.svg'
LOCKUP = 'breakout-lockup-dark.svg'   # mark + wordmark for dark surfaces (light wordmark)
LOCKUP_RATIO = 345.69 / 96            # the lockup's viewBox, width / height


def flat_lockup(svg):
    """docs/brand/svg's lockup with its nested <svg> (the 256-unit mark placed at 96 units)
    turned into a scaled group: Qt's SVG renderer (SVG Tiny 1.2) skips nested <svg> elements
    and would draw the wordmark alone. luxacris/assets/breakout-lockup-dark.svg is this of
    docs/brand/svg's lockup."""
    import re
    inner = re.search(r'<svg x="0" y="0" xmlns="http://www\.w3\.org/2000/svg" viewBox="0 0 256 256" '
                      r'width="96" height="96">', svg)
    if not inner or not svg.endswith('</svg></svg>'):
        raise ValueError("not the layout of docs/brand/svg's lockup")
    return svg[:inner.start()] + '<g transform="scale(0.375)">' + svg[inner.end():-len('</svg></svg>')] + '</g></svg>'


def mark_drawing(size):
    """The SVG file a mark of this pixel size is drawn from."""
    return ASSETS / HINTED.get(size, FULL)


def render_svg(path, width, height=None):
    """A QImage of an SVG at exactly width x height device pixels, transparent around it."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    height = height or width
    renderer = QSvgRenderer(str(path))
    if not renderer.isValid():
        raise ValueError(f'not a valid SVG: {path}')
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    renderer.render(painter, QRectF(0, 0, width, height))
    painter.end()
    return image


def render_mark(size):
    """The Breakout mark at one icon size, from that size's drawing."""
    return render_svg(mark_drawing(size), size)


def app_icon():
    """The window and taskbar icon of both players: every ICON_SIZES rendering."""
    from PySide6.QtGui import QIcon, QPixmap
    icon = QIcon()
    for size in ICON_SIZES:
        icon.addPixmap(QPixmap.fromImage(render_mark(size)))
    return icon


def screen_scale(widget):
    """The device pixel ratio of the screen ``widget`` is on (the primary one before it is shown), at least 1."""
    from PySide6.QtGui import QGuiApplication
    screen = widget.screen() or QGuiApplication.primaryScreen()
    return max(1.0, screen.devicePixelRatio() if screen else 1.0)


def _brand_label(width, height, draw, parent):
    """A QLabel `width` x `height` logical pixels whose picture ``draw(pixel_width, pixel_height)``
    (a QImage) is drawn at the label's own screen scale, and again when the window moves to a
    screen of another scale."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QLabel

    class BrandLabel(QLabel):
        def _draw(self):
            scale = screen_scale(self)
            if getattr(self, 'scale', None) == scale:
                return
            self.scale = scale
            pixmap = QPixmap.fromImage(draw(round(width * scale), round(height * scale)))
            pixmap.setDevicePixelRatio(scale)
            self.drawn = pixmap          # the picture at this scale (pixmap() gives it at the widget's)
            self.setPixmap(pixmap)

        def event(self, event):
            if event.type() in (QEvent.Type.DevicePixelRatioChange, QEvent.Type.Show):
                self._draw()
            return super().event(event)

    label = BrandLabel(parent)
    label._draw()
    label.setFixedSize(width, height)
    label.setAccessibleName(BRAND)
    label.setObjectName('brand')
    return label


def mark_label(size=28, parent=None):
    """A QLabel holding the Breakout mark alone, `size` logical pixels square, sharp at its
    screen's scale (the YouTube player's header: the name is in the window title)."""
    return _brand_label(size, size, lambda w, h: render_svg(mark_drawing(w), w), parent)


def lockup_label(height=28, parent=None):
    """A QLabel holding the lockup (mark + wordmark), `height` logical pixels tall, sharp at its
    screen's scale. The wordmark is outlines, never retyped in a font (design-code.md section 4);
    the label's accessible name says the brand for screen readers."""
    width = round(height * LOCKUP_RATIO)
    return _brand_label(width, height, lambda w, h: render_svg(ASSETS / LOCKUP, w, h), parent)
