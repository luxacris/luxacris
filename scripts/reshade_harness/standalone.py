# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""The add-on's passes run directly on Direct3D 11, without ReShade: for checking the compiled
shaders against the player's rendition and for timing them.

`Runner(dev, signal, preset, store)` compiles (or loads from a cache folder) the passes of
luxacris.game_deband and runs them on a texture: `run(src_srv, out_uav, w, h)`.
"""
import ctypes
import struct
from pathlib import Path

from luxacris import game_deband as G

from . import d3d11 as D
from .com import release

NOISE = Path(G.__file__).parent / 'shaders' / 'luxacris-bluenoise128.r16'


def compiled(p, cache=None):
    """Pass -> DXBC, through the build's cache (luxacris.game_deband.cached_cs) when one is given."""
    return G.cached_cs(p.hlsl, cache) if cache else G.compile_cs(p.hlsl)


class Runner:
    def __init__(self, dev, signal='sdr', preset='quality', store='float', f16in=False, cache=None):
        self.d = dev
        self.store = store
        self.shaders = [dev.compute_shader(compiled(p, cache)) for p in G.passes(signal, preset, store, f16in)]
        self.pre = dev.compute_shader(compiled(G.prepass(), cache)) if store == 'scrgb' else None
        self.size = None
        self.noise = dev.texture(G.NOISE, G.NOISE, D.R16_UNORM, data=NOISE.read_bytes())
        self.noise_srv = dev.srv(self.noise)
        self.cb = dev.buffer(16 * (-(-len(G.CONSTANTS) // 4)), D.BIND_CB)
        self.bufs = []

    def _alloc(self, w, h):
        for b in self.bufs:
            release(b)
        n1, n2 = G.buffer_sizes(w, h)
        self.s1 = self.d.buffer(n1 * 16, D.BIND_UAV, stride=16)
        self.s2 = self.d.buffer(n2 * 16, D.BIND_UAV, stride=16)
        self.u1, self.u2 = self.d.uav(self.s1), self.d.uav(self.s2)
        self.bufs = [self.u1, self.u2, self.s1, self.s2]
        if self.pre:
            self.c3 = self.d.texture(w, h, D.R16G16B16A16_UNORM, bind=D.BIND_SRV | D.BIND_UAV)
            self.c_srv, self.c_uav = self.d.srv(self.c3), self.d.uav(self.c3)
            self.bufs += [self.c_srv, self.c_uav, self.c3]
        self.size = (w, h)

    def run(self, src_srv, out_uav, w, h, levels=255, dither=0, frame=0):
        if self.size != (w, h):
            self._alloc(w, h)
        consts, dispatch = G.layout(w, h, levels, dither, frame)
        data = struct.pack(f'<{len(consts)}i', *consts)
        data += b'\0' * (-len(data) % 16)
        self.d.update(self.cb, data)
        work, orig = src_srv, None
        if self.pre:
            self.d.cs(self.pre, [None, src_srv], [self.c_uav], [self.cb])
            self.d.dispatch(-(-w // 8), -(-h // 8))
            self.d.unbind_cs()
            work, orig = self.c_srv, src_srv
        for sh, (gx, gy) in zip(self.shaders, dispatch):
            self.d.cs(sh, [work, orig, self.noise_srv], [out_uav, self.u1, self.u2], [self.cb])
            self.d.dispatch(gx, gy)
        self.d.unbind_cs()

    def close(self):
        for p in [*self.shaders, self.pre, self.noise_srv, self.noise, self.cb, *self.bufs]:
            release(p)
