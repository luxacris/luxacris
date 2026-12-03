# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The "Lux Acris" wordmark: drawn letter by letter as monoline strokes, then
outlined into filled paths. No font is involved, so there is no font licence
to track; the outlines belong to the project.

Units: baseline at y=80, x-height line at y=24, cap/ascender line at y=0;
stroke 12. Bowls are circles of centre-line radius 22. Stroke ends are cut flat
(square to the stroke, or level with the line they meet). The name has no
descenders, so the wordmark is 80 units tall.
"""
import math

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QPainterPath, QTransform

from geometry import ellipse, poly, rect, stroke, union

W = 12.0  # stroke
BASE, XH, CAP, DESC = 80.0, 24.0, 0.0, 104.0
R = (BASE - XH - W) / 2  # 22, bowl centre-line radius
CY = BASE - W / 2 - R  # 52, bowl centre
NAME = 'Lux Acris'
TRACK = 11.0  # space between letters' outer bounds
# Optical spacing after a letter, where TRACK is not right: L's foot and A's legs leave room above
# them, c and r are open on the right, x is open on both sides.
KERN = {('L', 'u'): 7.0, ('u', 'x'): 9.0, ('A', 'c'): 5.0, ('c', 'r'): 8.0, ('r', 'i'): 6.0, ('i', 's'): 10.0}
WORD_SPACE = 30.0  # between x and A's outer bounds: about three letter gaps, clear at 20 px


def _arc(path, cx, cy, rx, ry, start, sweep):
    box = QRectF(cx - rx, cy - ry, 2 * rx, 2 * ry)
    path.arcMoveTo(box, start)
    path.arcTo(box, start, sweep)


def _line(a, b):
    p = QPainterPath(QPointF(*a))
    p.lineTo(QPointF(*b))
    return p


def _s(top, bottom, width):
    """A geometric S between centre lines top..bottom: two stacked ellipses."""
    h = bottom - top
    ry_top, ry_bot = h * 0.235, h * 0.265
    mid = top + 2 * ry_top
    rx_top, rx_bot = width / 2 - 1.5, width / 2
    cx = width / 2
    p = QPainterPath()
    _arc(p, cx, top + ry_top, rx_top, ry_top, 28, 242)
    box = QRectF(cx - rx_bot, mid, 2 * rx_bot, 2 * ry_bot)
    p.arcTo(box, 90, -248)
    return stroke(p, W)


def _inset(rise, span, ends):
    """How far a diagonal's centre line sits in from its outer edge, measured level: half the
    stroke over the sine of its angle. The centre line travels `span` less the inset at each of
    its `ends` that meets an outer bound over `rise`; it depends on the inset itself, so this
    iterates (it converges in a few steps)."""
    inset = W / 2
    for _ in range(30):
        inset = (W / 2) / math.sin(math.atan2(rise, span - ends * inset))
    return inset


def _diagonal(a, b, clip):
    """A stroke along a -> b, run on past both ends and cut flat by the clip rectangle."""
    (x0, y0), (x1, y1) = a, b
    dx, dy = x1 - x0, y1 - y0
    k = 40 / math.hypot(dx, dy)
    return stroke(_line((x0 - dx * k, y0 - dy * k), (x1 + dx * k, y1 + dy * k)), W).intersected(clip)


def _L():
    stem = stroke(_line((W / 2, CAP), (W / 2, BASE)), W)
    foot = stroke(_line((0, BASE - W / 2), (40, BASE - W / 2)), W)
    return union(stem, foot)


def _u():
    """n turned over: a bowl that runs up into the left stem, and a full right stem."""
    u = QPainterPath(QPointF(W / 2, XH))
    u.lineTo(QPointF(W / 2, CY))
    u.arcTo(QRectF(W / 2, CY - R, 2 * R, 2 * R), 180, 180)
    return union(stroke(u, W), stroke(_line((W / 2 + 2 * R, XH), (W / 2 + 2 * R, BASE)), W))


def _x(width=46.0):
    """Two diagonals across the x-height band, their ends cut level with its lines."""
    band = rect(0, XH, width, BASE)
    i = _inset(BASE - XH, width, 2)
    return union(_diagonal((i, XH), (width - i, BASE), band), _diagonal((width - i, XH), (i, BASE), band))


def _A(width=60.0, bar=55.0):
    """Two legs from a flat-cut apex, and a crossbar (centre line at `bar`) low enough to keep the
    counter above it open at the lockup's minimum size."""
    clip = rect(0, CAP, width, BASE)
    i = _inset(BASE - CAP, width / 2, 1)   # the apex: both centre lines meet on the cap line
    apex = (width / 2, CAP)
    left = _diagonal(apex, (i, BASE), clip)
    right = _diagonal(apex, (width - i, BASE), clip)
    # The bar runs between the legs' outer edges (the hull), so it ends flush with them.
    half = (W / 2) / math.sin(math.atan2(BASE - CAP, width / 2 - i))
    hull = poly([(0, BASE), (width / 2 - half, CAP), (width / 2 + half, CAP), (width, BASE)])
    crossbar = stroke(_line((0, bar), (width, bar)), W).intersected(hull)
    return union(left, right, crossbar)


def _c(opening=48.0):
    """A bowl open on the right, its ends cut square to the stroke `opening` degrees above and
    below the centre line."""
    c = QPainterPath()
    _arc(c, W / 2 + R, CY, R, R, opening, 360 - 2 * opening)
    return stroke(c, W)


def _r():
    """Stem + shoulder arc."""
    r = QPainterPath()
    _arc(r, W / 2 + R, CY, R, R, 180, -122)
    return union(stroke(_line((W / 2, XH), (W / 2, BASE)), W), stroke(r, W))


def _i():
    """Stem + a round dot a little wider than the stroke, its top on the cap line."""
    dot = (W + 1) / 2
    return union(stroke(_line((dot, XH), (dot, BASE)), W), ellipse(dot, CAP + dot, dot, dot))


GLYPHS = {'L': _L, 'u': _u, 'x': _x, 'A': _A, 'c': _c, 'r': _r, 'i': _i,
          's': lambda: _s(XH + W / 2, BASE - W / 2, 36.0)}


def letters():
    """[(letter, outline path)] for the name, the word space left out."""
    return [(ch, GLYPHS[ch]()) for ch in NAME if ch != ' ']


def wordmark():
    """(outline path of the whole name, width, height) in wordmark units."""
    x = 0.0
    result = QPainterPath()
    previous = None
    for ch in NAME:
        if ch == ' ':
            x += WORD_SPACE - TRACK
            continue
        path = GLYPHS[ch]()
        box = path.boundingRect()
        if previous:
            x += KERN.get((previous, ch), TRACK)
        result.addPath(QTransform.fromTranslate(x - box.left(), 0).map(path))
        x += box.width()
        previous = ch
    bottom = result.boundingRect().bottom()
    return result, x, (BASE if bottom <= BASE + 0.01 else DESC)


def placed(x, y, cap_height):
    """The wordmark path scaled so its cap height is cap_height, top-left at (x, y)."""
    path, width, height = wordmark()
    k = cap_height / (BASE - CAP)
    t = QTransform()
    t.translate(x, y)
    t.scale(k, k)
    return t.map(path), width * k, height * k
