# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Shared geometry for the Lux Acris brand sheet: Qt paths in, SVG out.

Everything is drawn into images on the offscreen Qt platform: no window is
created and nothing takes focus (docs/dev/testing.md).
"""
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QPainterPath, QPainterPathStroker, QPolygonF  # noqa: E402

_app = None


def app():
    """The offscreen QApplication (created once)."""
    global _app
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None:
        import os
        # The offscreen platform has no font database of its own on Windows.
        os.environ.setdefault('QT_QPA_FONTDIR', os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts'))
        _app = QApplication(['luxacris-brand', '-platform', 'offscreen'])
    return QApplication.instance()


def num(v):
    s = f'{v:.2f}'.rstrip('0').rstrip('.')
    return '0' if s in ('-0', '') else s


def svg_d(path):
    """SVG path data of a QPainterPath (lines and cubic curves)."""
    out = []
    i, count = 0, path.elementCount()
    T = QPainterPath.ElementType
    while i < count:
        e = path.elementAt(i)
        if e.type == T.MoveToElement:
            out.append(f'M{num(e.x)} {num(e.y)}')
        elif e.type == T.LineToElement:
            out.append(f'L{num(e.x)} {num(e.y)}')
        elif e.type == T.CurveToElement:
            c2, end = path.elementAt(i + 1), path.elementAt(i + 2)
            out.append(f'C{num(e.x)} {num(e.y)} {num(c2.x)} {num(c2.y)} {num(end.x)} {num(end.y)}')
            i += 2
        i += 1
    return ''.join(out)


def poly(points):
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
    path.closeSubpath()
    return path


def rect(x0, y0, x1, y1):
    path = QPainterPath()
    path.addRect(QRectF(x0, y0, x1 - x0, y1 - y0))
    return path


def rounded(x0, y0, x1, y1, r):
    path = QPainterPath()
    path.addRoundedRect(QRectF(x0, y0, x1 - x0, y1 - y0), r, r)
    return path


def ellipse(cx, cy, rx, ry):
    path = QPainterPath()
    path.addEllipse(QPointF(cx, cy), rx, ry)
    return path


def stroke(path, width, cap=Qt.PenCapStyle.FlatCap, join=Qt.PenJoinStyle.MiterJoin):
    s = QPainterPathStroker()
    s.setWidth(width)
    s.setCapStyle(cap)
    s.setJoinStyle(join)
    s.setMiterLimit(8)
    return s.createStroke(path).simplified()


def polyline(points):
    path = QPainterPath(QPointF(*points[0]))
    for p in points[1:]:
        path.lineTo(QPointF(*p))
    return path


def union(*paths):
    result = QPainterPath()
    for p in paths:
        result = result.united(p)
    return result.simplified()


def wedge(a, b, wa, wb):
    """A beam polygon from point a (width wa) to point b (width wb)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    px, py = -dy / length, dx / length
    return poly([(a[0] + px * wa / 2, a[1] + py * wa / 2), (b[0] + px * wb / 2, b[1] + py * wb / 2),
                 (b[0] - px * wb / 2, b[1] - py * wb / 2), (a[0] - px * wa / 2, a[1] - py * wa / 2)])


class Art:
    """Layers of (QPainterPath, fill) in an n x n canvas, written as SVG."""

    def __init__(self, width, height=None):
        self.width, self.height = width, height or width
        self.layers, self.gradients = [], {}

    def add(self, path, fill):
        if not path.isEmpty():
            self.layers.append((path, fill))

    def gradient(self, gid, x1, y1, x2, y2, stops):
        self.gradients[gid] = (x1, y1, x2, y2, stops)
        return ('grad', gid)

    def svg(self, prefix='g', title=None, extra=''):
        defs = []
        for gid, (x1, y1, x2, y2, stops) in self.gradients.items():
            st = ''.join(f'<stop offset="{num(s[0])}" stop-color="{s[1]}"' + (f' stop-opacity="{num(s[2])}"' if len(s) > 2 else '') + '/>' for s in stops)
            defs.append(f'<linearGradient id="{prefix}{gid}" gradientUnits="userSpaceOnUse" '
                        f'x1="{num(x1)}" y1="{num(y1)}" x2="{num(x2)}" y2="{num(y2)}">{st}</linearGradient>')
        body = []
        for path, fill in self.layers:
            f = f'url(#{prefix}{fill[1]})' if isinstance(fill, tuple) else fill
            rule = 'nonzero' if path.fillRule() == Qt.FillRule.WindingFill else 'evenodd'
            body.append(f'<path fill="{f}" fill-rule="{rule}" d="{svg_d(path)}"/>')
        t = f'<title>{title}</title>' if title else ''
        d = f'<defs>{"".join(defs)}</defs>' if defs else ''
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {num(self.width)} {num(self.height)}" '
                f'width="{num(self.width)}" height="{num(self.height)}">{t}{d}{"".join(body)}{extra}</svg>')


def render_svg(svg, width, height=None):
    """A QImage of an SVG rendered by QtSvg at exactly width x height pixels (png_bytes encodes one)."""
    app()
    from PySide6.QtCore import QByteArray
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    height = height or width
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    assert renderer.isValid(), svg[:200]
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, width, height))
    painter.end()
    return image


def png_bytes(image):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, 'PNG', 9)
    buffer.close()
    return bytes(data)
