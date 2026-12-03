# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Minimal COM calls through vtable slots (ctypes), for the off-screen Direct3D test program."""
import ctypes
import uuid
from ctypes import wintypes as W

vp = ctypes.c_void_p
HRESULT = ctypes.c_long
_PROTOS = {}


class HRError(OSError):
    def __init__(self, what, hr):
        super().__init__(f'{what} failed: 0x{hr & 0xFFFFFFFF:08X}')
        self.hr = hr & 0xFFFFFFFF


def proto(restype, *args):
    key = (restype, args)
    if key not in _PROTOS:
        _PROTOS[key] = ctypes.WINFUNCTYPE(restype, vp, *args)
    return _PROTOS[key]


def call(obj, slot, restype, argtypes, *args):
    """obj->vtbl[slot](obj, *args)."""
    ptr = obj.value if isinstance(obj, vp) else obj
    vt = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(vp))).contents
    return proto(restype, *argtypes)(vt[slot])(ptr, *args)


def check(what, hr):
    if hr < 0:
        raise HRError(what, hr)
    return hr


def hcall(what, obj, slot, argtypes, *args):
    return check(what, call(obj, slot, HRESULT, argtypes, *args))


def release(obj):
    if obj:
        ptr = obj.value if isinstance(obj, vp) else obj
        if ptr:
            call(ptr, 2, ctypes.c_ulong, ())


def guid(s):
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(s).bytes_le)


def qi(obj, iid):
    out, g = vp(), guid(iid)
    hcall('QueryInterface', obj, 0, (vp, ctypes.POINTER(vp)), ctypes.addressof(g), ctypes.byref(out))
    return out


class Com:
    """Owns a COM pointer; release() on close."""

    def __init__(self, ptr):
        self.p = ptr if isinstance(ptr, vp) else vp(ptr)

    def __bool__(self):
        return bool(self.p.value)

    def close(self):
        release(self.p)
        self.p = vp()


__all__ = ['vp', 'HRESULT', 'W', 'HRError', 'call', 'hcall', 'check', 'release', 'guid', 'qi', 'Com']
