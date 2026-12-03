# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""A minimal Direct3D 12 test program (ctypes): a device, a direct queue, a flip-model swapchain on
an off-screen window, uploads into its back buffers and readback of the presented one.

Used by hooked.py with ReShade loaded into the same process; nothing here draws or computes, so
the only shader work on the frame is the add-on's.
"""
import ctypes
import os
from ctypes import wintypes as W

from .com import HRESULT, call, check, guid, hcall, qi, release, vp

P = ctypes.POINTER
U = ctypes.c_uint
IID_FACTORY2 = '50c83a1c-e072-4c48-87b0-3630fa36a6d0'
IID_FACTORY4 = '1bc6ea02-ef36-464f-bf0c-21ca39e5168a'
IID_ADAPTER = '2411e7e1-12ac-4ccf-bd14-9798e8534dc0'
IID_SWAPCHAIN3 = '94d99bdb-f1f8-4ab0-b236-7da0170edab1'
IID_DEVICE = '189819f1-1db6-4b57-be54-1821339b85f7'
IID_QUEUE = '0ec870a6-5d7e-4c22-8cfc-5baae07616ed'
IID_ALLOCATOR = '6102dee4-af59-4b09-b999-b44d73f09b24'
IID_LIST = '5b160d0f-ac1b-4185-8ba8-b3ae42a5a455'
IID_FENCE = '0a753dcf-c4d8-4b91-adf6-be5a60d95a76'
IID_RESOURCE = '696442be-a72e-4059-bc79-5b5c98040fad'
PRESENT, COPY_DEST, COPY_SOURCE, GENERIC_READ = 0, 0x400, 0x800, 0xAC3
PITCH_ALIGN = 256


class HEAP(ctypes.Structure):
    _fields_ = [('Type', U), ('CPUPageProperty', U), ('MemoryPoolPreference', U), ('CreationNodeMask', U),
                ('VisibleNodeMask', U)]


class RESDESC(ctypes.Structure):
    _fields_ = [('Dimension', U), ('Alignment', ctypes.c_uint64), ('Width', ctypes.c_uint64), ('Height', U),
                ('DepthOrArraySize', ctypes.c_uint16), ('MipLevels', ctypes.c_uint16), ('Format', U),
                ('Count', U), ('Quality', U), ('Layout', U), ('Flags', U)]


class FOOTPRINT(ctypes.Structure):
    _fields_ = [('Offset', ctypes.c_uint64), ('Format', U), ('Width', U), ('Height', U), ('Depth', U),
                ('RowPitch', U)]


class COPYLOC(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [('Placed', FOOTPRINT), ('Index', U)]
    _fields_ = [('pResource', vp), ('Type', U), ('u', _U)]


class BARRIER(ctypes.Structure):
    _fields_ = [('Type', U), ('Flags', U), ('pResource', vp), ('Subresource', U), ('Before', U), ('After', U)]


class SWAPDESC1(ctypes.Structure):
    _fields_ = [('Width', U), ('Height', U), ('Format', U), ('Stereo', W.BOOL), ('Count', U), ('Quality', U),
                ('BufferUsage', U), ('BufferCount', U), ('Scaling', U), ('SwapEffect', U), ('AlphaMode', U),
                ('Flags', U)]


BYTES = {28: 4, 87: 4, 24: 4, 10: 8, 26: 4, 29: 4}


class Device:
    def __init__(self):
        dxgi, d3d = ctypes.WinDLL('dxgi.dll'), ctypes.WinDLL('d3d12.dll')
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
        self.dev = vp()
        fn = d3d.D3D12CreateDevice
        fn.restype = HRESULT
        fn.argtypes = [vp, U, vp, P(vp)]
        gd = guid(IID_DEVICE)
        check('D3D12CreateDevice', fn(self.adapter, 0xb000, ctypes.addressof(gd), ctypes.byref(self.dev)))
        qd = (U * 4)(0, 0, 0, 0)
        self.queue = self._create(8, (vp,), ctypes.cast(qd, vp), iid=IID_QUEUE)
        self.alloc = self._create(9, (U,), 0, iid=IID_ALLOCATOR)
        self.list = self._create(12, (U, U, vp, vp), 0, 0, self.alloc, None, iid=IID_LIST)
        hcall('Close', self.list, 9, ())
        self.fence = self._create(36, (ctypes.c_uint64, U), 0, 0, iid=IID_FENCE)
        self.value = 0
        k = ctypes.WinDLL('kernel32')
        k.CreateEventW.restype = W.HANDLE
        self.event = k.CreateEventW(None, False, False, None)
        self.k = k

    def _create(self, slot, types, *args, iid):
        out, g = vp(), guid(iid)
        hcall(f'device slot {slot}', self.dev, slot, (*types, vp, P(vp)), *args, ctypes.addressof(g), ctypes.byref(out))
        return out

    def buffer(self, size, heap):
        hp = HEAP(heap, 0, 0, 0, 0)
        d = RESDESC(1, 0, size, 1, 1, 1, 0, 1, 0, 1, 0)
        out, g = vp(), guid(IID_RESOURCE)
        state = GENERIC_READ if heap == 2 else COPY_DEST
        hcall('CreateCommittedResource', self.dev, 27, (P(HEAP), U, P(RESDESC), U, vp, vp, P(vp)),
              ctypes.byref(hp), 0, ctypes.byref(d), state, None, ctypes.addressof(g), ctypes.byref(out))
        return out

    def begin(self):
        hcall('Reset', self.alloc, 8, ())
        hcall('Reset', self.list, 10, (vp, vp), self.alloc, None)

    def submit(self):
        hcall('Close', self.list, 9, ())
        lists = (vp * 1)(self.list)
        call(self.queue, 10, None, (U, vp), 1, ctypes.cast(lists, vp))
        self.wait_idle()

    def wait_idle(self):
        self.value += 1
        hcall('Signal', self.queue, 14, (vp, ctypes.c_uint64), self.fence, self.value)
        if call(self.fence, 8, ctypes.c_uint64, ()) < self.value:
            hcall('SetEventOnCompletion', self.fence, 9, (ctypes.c_uint64, W.HANDLE), self.value, self.event)
            if self.k.WaitForSingleObject(self.event, 10000) != 0:     # WAIT_OBJECT_0
                raise TimeoutError('the GPU did not finish within 10 s')

    def barrier(self, res, before, after):
        b = BARRIER(0, 0, res, 0xFFFFFFFF, before, after)
        call(self.list, 26, None, (U, P(BARRIER)), 1, ctypes.byref(b))

    def copy_texture(self, dst, src):
        call(self.list, 16, None, (P(COPYLOC), U, U, U, P(COPYLOC), vp), ctypes.byref(dst), 0, 0, 0,
             ctypes.byref(src), None)

    def swapchain(self, hwnd, w, h, fmt):
        return Swapchain(self, hwnd, w, h, fmt)

    def close(self):
        self.wait_idle()
        for p in (self.fence, self.list, self.alloc, self.queue, self.dev, self.adapter, self.factory):
            release(p)
        self.k.CloseHandle(self.event)


class Swapchain:
    """FLIP_SEQUENTIAL, two buffers; `load` stages a picture, `upload` writes it into the current
    back buffer, `read_presented` returns the pixels of the buffer presented last."""

    def __init__(self, d, hwnd, w, h, fmt):
        self.d, self.w, self.h, self.fmt = d, w, h, fmt
        desc = SWAPDESC1(w, h, fmt, 0, 1, 0, 0x20, 2, 0, 3, 0, 0)
        out = vp()
        hcall('CreateSwapChainForHwnd', d.factory, 15, (vp, W.HWND, P(SWAPDESC1), vp, vp, P(vp)), d.queue, hwnd,
              ctypes.byref(desc), None, None, ctypes.byref(out))
        try:
            self.sc = qi(out, IID_SWAPCHAIN3)
        finally:
            release(out)
        self.buffers = []
        for i in range(2):
            b, g = vp(), guid(IID_RESOURCE)
            hcall('GetBuffer', self.sc, 9, (U, vp, P(vp)), i, ctypes.addressof(g), ctypes.byref(b))
            self.buffers.append(b)
        self.row = w * BYTES[fmt]
        self.pitch = -(-self.row // PITCH_ALIGN) * PITCH_ALIGN
        self.up = d.buffer(self.pitch * h, 2)
        self.down = d.buffer(self.pitch * h, 3)
        self.last = None

    def set_color_space(self, cs):
        flags = U()
        hcall('CheckColorSpaceSupport', self.sc, 37, (U, P(U)), cs, ctypes.byref(flags))
        if not flags.value & 1:
            return False
        hcall('SetColorSpace1', self.sc, 38, (U,), cs)
        return True

    def _map(self, res, read):
        p = vp()
        rng = (ctypes.c_size_t * 2)(0, self.pitch * self.h if read else 0)
        hcall('Map', res, 8, (U, vp, P(vp)), 0, ctypes.cast(rng, vp), ctypes.byref(p))
        return p.value

    def load(self, data):
        p = self._map(self.up, False)
        for y in range(self.h):
            ctypes.memmove(p + y * self.pitch, data[y * self.row:(y + 1) * self.row], self.row)
        call(self.up, 9, None, (U, vp), 0, None)

    def _loc_buffer(self, res):
        return COPYLOC(res, 1, COPYLOC._U(Placed=FOOTPRINT(0, self.fmt, self.w, self.h, 1, self.pitch)))

    def _loc_texture(self, res):
        return COPYLOC(res, 0, COPYLOC._U(Index=0))

    def index(self):
        return call(self.sc, 36, U, ())

    def upload(self):
        bb = self.buffers[self.index()]
        d = self.d
        d.begin()
        d.barrier(bb, PRESENT, COPY_DEST)
        d.copy_texture(self._loc_texture(bb), self._loc_buffer(self.up))
        d.barrier(bb, COPY_DEST, PRESENT)
        d.submit()

    def present(self):
        self.last = self.index()
        check('Present', call(self.sc, 8, HRESULT, (U, U), 0, 0))

    def wait_idle(self):
        self.d.wait_idle()

    def read_presented(self):
        bb = self.buffers[self.last]
        d = self.d
        d.begin()
        d.barrier(bb, PRESENT, COPY_SOURCE)
        d.copy_texture(self._loc_buffer(self.down), self._loc_texture(bb))
        d.barrier(bb, COPY_SOURCE, PRESENT)
        d.submit()
        p = self._map(self.down, True)
        raw = ctypes.string_at(p, self.pitch * self.h)
        call(self.down, 9, None, (U, vp), 0, None)
        return b''.join(raw[y * self.pitch:y * self.pitch + self.row] for y in range(self.h))

    def close(self):
        self.d.wait_idle()
        for p in (*self.buffers, self.up, self.down, self.sc):
            release(p)


__all__ = ['Device', 'Swapchain']
