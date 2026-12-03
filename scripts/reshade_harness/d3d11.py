# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Direct3D 11 for the off-screen test program: a device, textures, compute passes, timestamps and
DXGI flip-model swapchains on an off-screen, never-activated window (docs/dev/testing.md)."""
import ctypes
import os
import struct
from ctypes import wintypes as W

from .com import HRESULT, call, check, guid, hcall, qi, release, vp

# DXGI formats
R32G32B32A32_FLOAT, R16G16B16A16_FLOAT, R16G16B16A16_UNORM = 2, 10, 11
R10G10B10A2_UNORM, R11G11B10_FLOAT = 24, 26
R8G8B8A8_TYPELESS, R8G8B8A8_UNORM, R8G8B8A8_UNORM_SRGB = 27, 28, 29
R16_UNORM, B8G8R8A8_UNORM = 56, 87
BYTES = {R32G32B32A32_FLOAT: 16, R16G16B16A16_FLOAT: 8, R16G16B16A16_UNORM: 8, R10G10B10A2_UNORM: 4,
         R11G11B10_FLOAT: 4, R8G8B8A8_UNORM: 4, R8G8B8A8_UNORM_SRGB: 4, B8G8R8A8_UNORM: 4, R16_UNORM: 2}
# colour spaces (DXGI_COLOR_SPACE_TYPE)
CS_SRGB, CS_SCRGB, CS_HDR10 = 0, 1, 12

BIND_CB, BIND_SRV, BIND_RTV, BIND_UAV = 0x4, 0x8, 0x20, 0x80
STAGING, DEFAULT = 3, 0
CPU_READ, CPU_WRITE = 0x20000, 0x10000
STRUCTURED = 0x40
IID_TEXTURE2D = '6f15aaf2-d208-4e89-9ab4-489535d34f9c'
IID_FACTORY2 = '50c83a1c-e072-4c48-87b0-3630fa36a6d0'
IID_FACTORY4 = '1bc6ea02-ef36-464f-bf0c-21ca39e5168a'
IID_ADAPTER = '2411e7e1-12ac-4ccf-bd14-9798e8534dc0'
IID_SWAPCHAIN3 = '94d99bdb-f1f8-4ab0-b236-7da0170edab1'
IID_DXGIDEVICE = '54ec77fa-1377-44e6-8c32-88fd5f44c84c'

P = ctypes.POINTER
U = ctypes.c_uint


class TEX2D(ctypes.Structure):
    _fields_ = [(n, U) for n in ('Width', 'Height', 'MipLevels', 'ArraySize', 'Format', 'Count', 'Quality',
                                  'Usage', 'BindFlags', 'CPUAccessFlags', 'MiscFlags')]


class BUF(ctypes.Structure):
    _fields_ = [(n, U) for n in ('ByteWidth', 'Usage', 'BindFlags', 'CPUAccessFlags', 'MiscFlags', 'StructureByteStride')]


class INIT(ctypes.Structure):
    _fields_ = [('pSysMem', vp), ('SysMemPitch', U), ('SysMemSlicePitch', U)]


class MAPPED(ctypes.Structure):
    _fields_ = [('pData', vp), ('RowPitch', U), ('DepthPitch', U)]


class VIEW(ctypes.Structure):          # SRV (24 bytes) / UAV (20 bytes) descriptions of a 2D texture
    _fields_ = [('Format', U), ('Dimension', U), ('a', U), ('b', U), ('c', U), ('d', U)]


class SWAPDESC1(ctypes.Structure):
    _fields_ = [('Width', U), ('Height', U), ('Format', U), ('Stereo', W.BOOL), ('Count', U), ('Quality', U),
                ('BufferUsage', U), ('BufferCount', U), ('Scaling', U), ('SwapEffect', U), ('AlphaMode', U),
                ('Flags', U)]


def _dll(name):
    return ctypes.WinDLL(name)


class Device:
    """A hardware D3D11 device on the first adapter (feature level 11.0+)."""

    def __init__(self):
        dxgi = _dll('dxgi.dll')
        d3d = _dll('d3d11.dll')
        self.factory = vp()
        g = guid(IID_FACTORY2)
        check('CreateDXGIFactory1', dxgi.CreateDXGIFactory1(ctypes.byref(g), ctypes.byref(self.factory)))
        self.adapter = vp()
        if os.environ.get('LUXACRIS_D3D_WARP') == '1':   # Windows' software rasteriser: debugging on the CPU
            f4 = qi(self.factory, IID_FACTORY4)
            ga = guid(IID_ADAPTER)
            try:
                hcall('EnumWarpAdapter', f4, 27, (vp, P(vp)), ctypes.addressof(ga), ctypes.byref(self.adapter))
            finally:
                release(f4)
        else:
            hcall('EnumAdapters1', self.factory, 12, (U, P(vp)), 0, ctypes.byref(self.adapter))
        self.dev, self.ctx = vp(), vp()
        fl = (U * 1)(0xb000)
        got = U()
        fn = d3d.D3D11CreateDevice
        fn.restype = HRESULT
        fn.argtypes = [vp, U, vp, U, vp, U, U, P(vp), P(U), P(vp)]
        check('D3D11CreateDevice', fn(self.adapter, 0, None, 0, fl, 1, 7, ctypes.byref(self.dev), ctypes.byref(got),
                                      ctypes.byref(self.ctx)))

    # ---------------------------------------------------------------- resources
    def texture(self, w, h, fmt, bind=BIND_SRV, data=None, pitch=0, usage=DEFAULT, cpu=0):
        d = TEX2D(w, h, 1, 1, fmt, 1, 0, usage, bind, cpu, 0)
        out = vp()
        init = None
        if data is not None:
            buf = ctypes.create_string_buffer(bytes(data), len(data))
            init = INIT(ctypes.cast(buf, vp), pitch or w * BYTES[fmt], 0)
        hcall('CreateTexture2D', self.dev, 5, (P(TEX2D), P(INIT), P(vp)), ctypes.byref(d),
              ctypes.byref(init) if init else None, ctypes.byref(out))
        return out

    def buffer(self, size, bind, stride=0, data=None, usage=DEFAULT, cpu=0):
        d = BUF(size, usage, bind, cpu, STRUCTURED if stride else 0, stride)
        out = vp()
        init = None
        if data is not None:
            b = ctypes.create_string_buffer(bytes(data), len(data))
            init = INIT(ctypes.cast(b, vp), 0, 0)
        hcall('CreateBuffer', self.dev, 3, (P(BUF), P(INIT), P(vp)), ctypes.byref(d),
              ctypes.byref(init) if init else None, ctypes.byref(out))
        return out

    def srv(self, res, fmt=None):
        out = vp()
        d = VIEW(fmt, 4, 0, 1, 0, 0) if fmt is not None else None
        hcall('CreateShaderResourceView', self.dev, 7, (vp, P(VIEW), P(vp)), res, ctypes.byref(d) if d else None,
              ctypes.byref(out))
        return out

    def uav(self, res, fmt=None):
        out = vp()
        d = VIEW(fmt, 4, 0, 0, 0, 0) if fmt is not None else None
        hcall('CreateUnorderedAccessView', self.dev, 8, (vp, P(VIEW), P(vp)), res, ctypes.byref(d) if d else None,
              ctypes.byref(out))
        return out

    def rtv(self, res):
        out = vp()
        hcall('CreateRenderTargetView', self.dev, 9, (vp, vp, P(vp)), res, None, ctypes.byref(out))
        return out

    def compute_shader(self, code):
        out = vp()
        hcall('CreateComputeShader', self.dev, 18, (ctypes.c_char_p, ctypes.c_size_t, vp, P(vp)), code, len(code),
              None, ctypes.byref(out))
        return out

    def query(self, kind):
        d = (U * 2)(kind, 0)
        out = vp()
        hcall('CreateQuery', self.dev, 24, (vp, P(vp)), ctypes.cast(d, vp), ctypes.byref(out))
        return out

    # ---------------------------------------------------------------- context
    def cs(self, shader, srvs=(), uavs=(), cbs=()):
        c = self.ctx
        srvs, uavs, cbs = ([getattr(x, 'value', x) for x in v] for v in (srvs, uavs, cbs))
        call(c, 69, None, (vp, vp, U), shader, None, 0)
        if srvs:
            a = (vp * len(srvs))(*srvs)
            call(c, 67, None, (U, U, vp), 0, len(srvs), ctypes.cast(a, vp))
        if uavs:
            a = (vp * len(uavs))(*uavs)
            call(c, 68, None, (U, U, vp, vp), 0, len(uavs), ctypes.cast(a, vp), None)
        if cbs:
            a = (vp * len(cbs))(*cbs)
            call(c, 71, None, (U, U, vp), 0, len(cbs), ctypes.cast(a, vp))

    def unbind_cs(self, n=4):
        z = (vp * 8)()
        call(self.ctx, 67, None, (U, U, vp), 0, n, ctypes.cast(z, vp))
        call(self.ctx, 68, None, (U, U, vp, vp), 0, n, ctypes.cast(z, vp), None)

    def dispatch(self, x, y, z=1):
        call(self.ctx, 41, None, (U, U, U), x, y, z)

    def copy(self, dst, src):
        call(self.ctx, 47, None, (vp, vp), dst, src)

    def update(self, res, data, pitch=0):
        b = ctypes.create_string_buffer(bytes(data), len(data))
        call(self.ctx, 48, None, (vp, U, vp, vp, U, U), res, 0, None, ctypes.cast(b, vp), pitch, 0)

    def begin(self, q):
        call(self.ctx, 27, None, (vp,), q)

    def end(self, q):
        call(self.ctx, 28, None, (vp,), q)

    def data(self, q, size, flags=0):
        b = ctypes.create_string_buffer(size)
        while True:
            hr = call(self.ctx, 29, HRESULT, (vp, vp, U, U), q, ctypes.cast(b, vp), size, flags)
            check('GetData', hr)
            if hr == 0:
                return b.raw

    def flush(self):
        call(self.ctx, 111, None, ())

    def clear_uav_float(self, uav, v=(0., 0., 0., 0.)):
        f = (ctypes.c_float * 4)(*v)
        call(self.ctx, 52, None, (vp, vp), uav, ctypes.cast(f, vp))

    def read(self, tex, w, h, fmt):
        """The texture's pixels as bytes (rows packed)."""
        st = self.texture(w, h, fmt, bind=0, usage=STAGING, cpu=CPU_READ)
        try:
            self.copy(st, tex)
            m = MAPPED()
            hcall('Map', self.ctx, 14, (vp, U, U, U, P(MAPPED)), st, 0, 1, 0, ctypes.byref(m))
            row = w * BYTES[fmt]
            raw = ctypes.string_at(m.pData, m.RowPitch * h)
            call(self.ctx, 15, None, (vp, U), st, 0)
            return b''.join(raw[y * m.RowPitch:y * m.RowPitch + row] for y in range(h))
        finally:
            release(st)

    def close(self):
        for p in (self.ctx, self.dev, self.adapter, self.factory):
            release(p)


class Timer:
    """GPU time between two points of the immediate context (timestamp queries)."""

    def __init__(self, dev):
        self.d = dev
        self.dj, self.a, self.b = dev.query(1), dev.query(2), dev.query(2)

    def start(self):
        self.d.begin(self.dj)
        self.d.end(self.a)

    def stop(self):
        self.d.end(self.b)
        self.d.end(self.dj)

    def ms(self):
        freq, disjoint = struct.unpack('<QI4x', self.d.data(self.dj, 16))
        a = struct.unpack('<Q', self.d.data(self.a, 8))[0]
        b = struct.unpack('<Q', self.d.data(self.b, 8))[0]
        return None if disjoint else (b - a) * 1000.0 / freq

    def close(self):
        for q in (self.dj, self.a, self.b):
            release(q)


def swapchain(dev, hwnd, w, h, fmt, count=2, sequential=True, effect=None):
    """A flip-model swapchain (FLIP_SEQUENTIAL keeps each buffer's contents after Present);
    effect: another DXGI_SWAP_EFFECT (0 DISCARD, the blt model, allows sRGB formats)."""
    d = SWAPDESC1(w, h, fmt, 0, 1, 0, 0x20, count, 0, effect if effect is not None else (3 if sequential else 4), 0, 0)
    out = vp()
    hcall('CreateSwapChainForHwnd', dev.factory, 15, (vp, W.HWND, P(SWAPDESC1), vp, vp, P(vp)), dev.dev, hwnd,
          ctypes.byref(d), None, None, ctypes.byref(out))
    try:
        sc3 = qi(out, IID_SWAPCHAIN3)
    finally:
        release(out)
    return sc3


def set_color_space(sc3, cs):
    flags = U()
    hcall('CheckColorSpaceSupport', sc3, 37, (U, P(U)), cs, ctypes.byref(flags))
    if not flags.value & 1:
        return False
    hcall('SetColorSpace1', sc3, 38, (U,), cs)
    return True


def back_buffer(sc3, index=0):
    out, g = vp(), guid(IID_TEXTURE2D)
    hcall('GetBuffer', sc3, 9, (U, vp, P(vp)), index, ctypes.addressof(g), ctypes.byref(out))
    return out


def present(sc3, interval=0, flags=0):
    return check('Present', call(sc3, 8, HRESULT, (U, U), interval, flags))
