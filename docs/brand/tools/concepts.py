# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Lux Acris mark, Breakout: a ray through a wall.

The mark draws into a mark box inside a tile, for an n x n icon. Sizes up
to 32 px are hinted: coordinates snap to whole pixels and details drop out
(small=True below 32). Sizes 48 and up use the full drawing.
"""
from PySide6.QtCore import Qt

from geometry import Art, poly, polyline, rect, rounded, stroke, union, wedge
from luxacris import design_tokens as T

TILE = '#111113'
RIM = '#3c3c43'
Y, Y_HI, O = T.YELLOW_400, T.YELLOW_200, T.ORANGE_500

# Tile inset, corner radius, rim width and folder-tab height per icon size.
TILES = {16: (0, 3, 1, 3), 24: (1, 4, 1, 4), 32: (1, 6, 1, 5), 48: (2, 9, 1.5, 7), 256: (8, 50, 5, 34)}


def tile_spec(n):
    if n in TILES:
        return TILES[n]
    k = n / 256
    return (8 * k, 50 * k, max(1, 5 * k), 34 * k)


class Grid:
    """Maps unit coordinates of the mark box to pixels, snapping small sizes."""

    def __init__(self, n, box, local):
        self.n, self.box, self.local = n, box, local
        self.small = n <= 24
        self.hinted = n <= 32

    def s(self, v):
        return round(v) if self.hinted else v

    def x(self, u):
        x0, _, x1, _ = self.box
        return self.s(x0 + u * (x1 - x0))

    def y(self, v):
        _, y0, _, y1 = self.box
        return self.s(y0 + v * (y1 - y0))

    def p(self, u, v):
        return (self.x(u), self.y(v))

    def w(self, f, minimum=1.0):
        """A length as a fraction of the box width, at least `minimum` px."""
        x0, _, x1, _ = self.box
        v = f * (x1 - x0)
        return max(minimum, round(v) if self.hinted else v)


def tile_path(n, local, inset=0.0):
    m, r, _, tab = tile_spec(n)
    x0, y0, x1, y1 = m + inset, m + inset, n - m - inset, n - m - inset
    r = max(0.5, r - inset)
    if not local:
        return rounded(x0, y0, x1, y1, r), (m, m, n - m, n - m), None
    body = rounded(x0, y0 + tab, x1, y1, r)
    tw = round((n - 2 * m) * 0.44) if n <= 32 else (n - 2 * m) * 0.44
    tr = max(0.5, min(r, tab) * 0.6)
    tab_shape = rounded(x0, y0, m + tw - inset, y0 + tab + r, tr)
    slant = poly([(m + tw - inset - tr, y0), (m + tw - inset - tr + tab, y0 + tab + 0.01),
                  (m + tw - inset - tr, y0 + tab + r)]) if n > 24 else rect(0, 0, 0, 0)
    shape = union(body, tab_shape, slant)
    return shape, (m, m + tab, n - m, n - m), rect(0, 0, n, m + tab)


# --- The mark: returns (walls, lights, cut) ---------------------------------------
# walls: grey layers inside the tile (dropped in monochrome);
# lights: yellow/orange layers (knocked out of the tile in monochrome);
# cut: a region removed from the tile itself (or None).


def breakout(g, art):
    """A ray enters the wall low on the left and bursts out of its broken corner."""
    n = g.n
    if g.small:
        cut = poly([g.p(0.47, -0.2), g.p(0.47, 0), g.p(0.62, 0.2), g.p(0.80, 0.26), g.p(1.0, 0.53),
                    g.p(1.2, 0.53), g.p(1.2, -0.2)])
    else:
        cut = poly([g.p(0.46, -0.2), g.p(0.47, 0), g.p(0.58, 0.13), g.p(0.66, 0.11), g.p(0.73, 0.24),
                    g.p(0.84, 0.22), g.p(0.87, 0.35), g.p(1.0, 0.50), g.p(1.2, 0.5), g.p(1.2, -0.2)])
    c = g.p(0.40, 0.60)
    ray_w = g.w(0.075, 1.5 if n <= 16 else 2)
    head = (n + n * 0.02, -n * 0.02)
    lights = []
    if g.small:
        lights.append((wedge(g.p(-0.1, 1.1), c, ray_w, ray_w), O))
        lights.append((wedge(c, head, ray_w, g.w(0.36)), Y))
    else:
        grad = art.gradient('beam', c[0], c[1], n * 0.8, n * 0.2, [(0, Y), (1, Y_HI)])
        lights.append((wedge(g.p(-0.1, 1.1), c, ray_w, ray_w), O))
        lights.append((wedge(c, head, ray_w, g.w(0.36)), grad))
        rim = stroke(polyline([g.p(0.47, 0), g.p(0.58, 0.13), g.p(0.66, 0.11), g.p(0.73, 0.24),
                               g.p(0.84, 0.22), g.p(0.87, 0.35), g.p(1.0, 0.50)]), g.w(0.05))
        lights.append((rim, O, 'glow'))
        for pts in ([(0.62, 0.02), (0.68, 0.0), (0.66, 0.06)], [(0.93, 0.32), (0.99, 0.36), (0.95, 0.40)],
                    [(0.55, -0.02), (0.58, 0.03), (0.54, 0.04)]):
            lights.append((poly([g.p(*p) for p in pts]), O))
    return [], lights, cut


CONCEPTS = [
    ('breakout', 'Breakout', breakout,
     'A ray enters the dark wall low on the left and bursts out through its broken corner. '
     'The broken corner gives the tile its own silhouette, even at 16 px.'),
]


def icon(key, n, local=False, mono=None):
    """An Art for the mark `key` at n px. mono: None (colour) or a fill colour."""
    fn = {k: f for k, _, f, _ in CONCEPTS}[key]
    art = Art(n)
    tile, box, tab_region = tile_path(n, local)
    g = Grid(n, box, local)
    walls, lights, cut = fn(g, art)
    canvas = rect(0, 0, n, n)
    if cut is not None:
        tile = tile.subtracted(cut)
    lights = [(item[0].intersected(canvas), item[1], item[2] if len(item) > 2 else '') for item in lights]
    if mono:
        light = union(*[p for p, _, kind in lights if kind != 'glow'])
        shape = tile.subtracted(light).united(light.subtracted(tile)).simplified()
        art.add(shape, mono)
        return art
    _, _, rim_w, _ = tile_spec(n)
    inner = tile.subtracted(stroke(tile, 2 * rim_w, join=Qt.PenJoinStyle.RoundJoin))
    art.add(tile, RIM)
    art.add(inner, TILE)
    if tab_region is not None:
        art.add(tile.intersected(tab_region), O)
    for p, f in walls:
        art.add(p.intersected(inner), f)
    for p, f, _ in lights:
        art.add(p, f)
    return art
