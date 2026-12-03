# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Minimal COM and WinRT plumbing over ctypes (no pywin32/winrt dependency).

Used by win_smtc (media controls) and win_jumplist (taskbar jump list). A COM
method is called through its vtable slot; every slot number in those modules
is pinned by tests. Nothing here touches the shell by itself.
"""
import contextlib
import ctypes
from ctypes import wintypes
import functools
import hashlib
import os
import threading
import uuid

HRESULT = ctypes.c_long
S_OK = 0
S_FALSE = 1
E_NOINTERFACE = -0x7FFFBFFE    # 0x80004002
E_POINTER = -0x7FFFBFFD        # 0x80004003
E_FAIL = -0x7FFFBFFB           # 0x80004005
RPC_E_CHANGED_MODE = -0x7FFEFEFA  # 0x80010106: COM already initialized differently (fine)
COINIT_APARTMENTTHREADED = 0x2
CLSCTX_INPROC_SERVER = 0x1
VT_BOOL, VT_LPWSTR = 11, 31

# IUnknown/IInspectable slots: QueryInterface 0, AddRef 1, Release 2; IInspectable
# adds GetIids 3, GetRuntimeClassName 4, GetTrustLevel 5, so WinRT methods start at 6.
UNKNOWN_METHODS = 3
INSPECTABLE_METHODS = 6

# WinRT parameterized interface ids (pinterface): UUIDv5 over this namespace.
PINTERFACE_NAMESPACE = uuid.UUID('11f47ad5-7b73-42c0-abae-878b1e16adee')


class GUID(ctypes.Structure):
    _fields_ = [('Data1', ctypes.c_uint32), ('Data2', ctypes.c_uint16), ('Data3', ctypes.c_uint16),
                ('Data4', ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, text):
        return cls.from_buffer_copy(uuid.UUID(str(text)).bytes_le)

    def __str__(self):
        return str(uuid.UUID(bytes_le=bytes(self)))

    def __eq__(self, other):
        return isinstance(other, GUID) and bytes(self) == bytes(other)

    def __hash__(self):
        return hash(bytes(self))


IID_IUNKNOWN = GUID.of('00000000-0000-0000-c000-000000000046')
IID_IAGILE = GUID.of('94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90')


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [('fmtid', GUID), ('pid', wintypes.DWORD)]

    @classmethod
    def of(cls, fmtid, pid):
        return cls(GUID.of(fmtid), pid)


class PROPVARIANT(ctypes.Structure):
    # vt, three reserved words, then the 16-byte (x64) union; only pointer and
    # VARIANT_BOOL values are used here.
    _fields_ = [('vt', ctypes.c_ushort), ('reserved1', ctypes.c_ushort), ('reserved2', ctypes.c_ushort),
                ('reserved3', ctypes.c_ushort), ('value', ctypes.c_void_p), ('extra', ctypes.c_void_p)]


class ComError(OSError):
    def __init__(self, hresult, what=''):
        self.hresult = hresult
        super().__init__(f'{what or "COM call"} failed: 0x{hresult & 0xFFFFFFFF:08X}')


def check(hresult, what=''):
    if hresult < 0:
        raise ComError(hresult, what)
    return hresult


def pinterface_iid(signature):
    """The IID of a parameterized WinRT interface or delegate from its signature,
    e.g. 'pinterface({9de1c534-…};rc(Windows.Media.X;{iid});rc(…))' (the WinRT
    type system's UUIDv5 over PINTERFACE_NAMESPACE)."""
    digest = bytearray(hashlib.sha1(PINTERFACE_NAMESPACE.bytes + signature.encode('utf-8')).digest()[:16])
    digest[6] = (digest[6] & 0x0F) | 0x50
    digest[8] = (digest[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(digest)))


@functools.lru_cache(maxsize=None)
def _dll(name):
    return ctypes.WinDLL(name, use_last_error=True)


def co_initialize():
    """COM on this thread (Qt's GUI thread already has a single-threaded apartment)."""
    hresult = _dll('ole32').CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    if hresult < 0 and hresult != RPC_E_CHANGED_MODE:
        raise ComError(hresult, 'CoInitializeEx')
    return hresult


@contextlib.contextmanager
def apartment():
    """COM on this thread for a block, balanced: CoUninitialize when this call's
    CoInitializeEx succeeded (S_OK or S_FALSE), not after RPC_E_CHANGED_MODE.
    Release every interface inside the block."""
    hresult = co_initialize()
    try:
        yield
    finally:
        if hresult >= 0:
            _dll('ole32').CoUninitialize()


class ComPtr:
    """An owned interface pointer: ``call(slot, argtypes, *args)`` runs a vtable method."""

    def __init__(self, pointer):
        self.ptr = ctypes.c_void_p(pointer.value if isinstance(pointer, ctypes.c_void_p) else pointer)

    def __bool__(self):
        return bool(self.ptr.value)

    def method(self, slot, *argtypes, restype=HRESULT):
        vtable = ctypes.cast(self.ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[slot])

    def call(self, slot, argtypes, *args, what=''):
        if not self.ptr.value:
            raise ComError(E_POINTER, what)
        return check(self.method(slot, *argtypes)(self.ptr, *args), what or f'slot {slot}')

    def query(self, iid):
        out = ctypes.c_void_p()
        self.call(0, (ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)), ctypes.byref(GUID.of(iid)),
                  ctypes.byref(out), what='QueryInterface')
        return ComPtr(out)

    def add_ref(self):
        return self.method(1, restype=ctypes.c_ulong)(self.ptr)

    def release(self):
        if self.ptr.value:
            pointer, self.ptr = self.ptr, ctypes.c_void_p()
            self.method_of(pointer, 2)(pointer)

    @staticmethod
    def method_of(pointer, slot):
        vtable = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[slot])

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.release()


def co_create(clsid, iid):
    out = ctypes.c_void_p()
    ole32 = _dll('ole32')
    ole32.CoCreateInstance.argtypes = (ctypes.POINTER(GUID), ctypes.c_void_p, wintypes.DWORD,
                                       ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
    ole32.CoCreateInstance.restype = HRESULT
    check(ole32.CoCreateInstance(ctypes.byref(GUID.of(clsid)), None, CLSCTX_INPROC_SERVER,
                                 ctypes.byref(GUID.of(iid)), ctypes.byref(out)), f'CoCreateInstance {clsid}')
    return ComPtr(out)


class HString:
    """A WinRT HSTRING owned for the ``with`` block (``.handle`` is passed by value)."""

    def __init__(self, text):
        self.handle = ctypes.c_void_p()
        text = str(text)
        combase = _dll('combase')
        combase.WindowsCreateString.argtypes = (wintypes.LPCWSTR, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))
        combase.WindowsCreateString.restype = HRESULT
        check(combase.WindowsCreateString(text, len(text.encode('utf-16-le')) // 2, ctypes.byref(self.handle)),
              'WindowsCreateString')

    def close(self):
        if self.handle.value:
            combase = _dll('combase')
            combase.WindowsDeleteString.argtypes = (ctypes.c_void_p,)
            combase.WindowsDeleteString(self.handle)
            self.handle = ctypes.c_void_p()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def hstring_text(handle):
    combase = _dll('combase')
    combase.WindowsGetStringRawBuffer.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
    combase.WindowsGetStringRawBuffer.restype = ctypes.c_void_p
    length = ctypes.c_uint32()
    buffer = combase.WindowsGetStringRawBuffer(handle, ctypes.byref(length))
    return ctypes.wstring_at(buffer, length.value) if buffer else ''


def activation_factory(class_name, iid):
    """RoGetActivationFactory: a runtime class's factory (or an interop interface on it)."""
    combase = _dll('combase')
    combase.RoGetActivationFactory.argtypes = (ctypes.c_void_p, ctypes.POINTER(GUID),
                                               ctypes.POINTER(ctypes.c_void_p))
    combase.RoGetActivationFactory.restype = HRESULT
    out = ctypes.c_void_p()
    with HString(class_name) as name:
        check(combase.RoGetActivationFactory(name.handle, ctypes.byref(GUID.of(iid)), ctypes.byref(out)),
              f'RoGetActivationFactory {class_name}')
    return ComPtr(out)


def string_variant(text):
    """(PROPVARIANT VT_LPWSTR, keep-alive buffer): the buffer must outlive the call."""
    buffer = ctypes.create_unicode_buffer(str(text))
    variant = PROPVARIANT(vt=VT_LPWSTR)
    variant.value = ctypes.cast(buffer, ctypes.c_void_p)
    return variant, buffer


def bool_variant(value):
    variant = PROPVARIANT(vt=VT_BOOL)
    variant.value = 0xFFFF if value else 0  # VARIANT_TRUE is (SHORT)-1
    return variant


def clear_variant(variant):
    """PropVariantClear for a variant a COM method filled in."""
    ole32 = _dll('ole32')
    ole32.PropVariantClear.argtypes = (ctypes.POINTER(PROPVARIANT),)
    ole32.PropVariantClear(ctypes.byref(variant))


# ---------------------------------------------------------------- objects implemented in Python

QUERY = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
COUNT = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
_LIVE = set()  # objects someone still holds a reference to (COM may call from any thread)
_LIVE_LOCK = threading.Lock()


class ComObject:
    """A COM object implemented in Python: IUnknown plus ``methods`` (slots 3…),
    each (restype, argtypes, function(*args) without ``this``). It answers
    QueryInterface for IUnknown, IAgileObject (callable from any thread, so
    WinRT never marshals it) and ``iids``. Created with one reference, owned by
    the creator; it stays alive while anyone holds one."""

    def __init__(self, iids, methods):
        self.iids = {IID_IUNKNOWN, IID_IAGILE, *(GUID.of(i) for i in iids)}
        self.count = 1
        self._callbacks = [QUERY(self._query), COUNT(self._add_ref), COUNT(self._release)]
        for restype, argtypes, function in methods:
            self._callbacks.append(ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(
                self._guard(function, restype)))
        self._vtable = (ctypes.c_void_p * len(self._callbacks))(
            *(ctypes.cast(callback, ctypes.c_void_p) for callback in self._callbacks))
        self._object = (ctypes.c_void_p * 1)(ctypes.cast(self._vtable, ctypes.c_void_p))
        with _LIVE_LOCK:
            _LIVE.add(self)

    @property
    def pointer(self):
        return ctypes.c_void_p(ctypes.addressof(self._object))

    @staticmethod
    def _guard(function, restype):
        def call(this, *args):
            try:
                result = function(*args)
            except Exception:  # never unwind into the caller's (native) frame
                import logging
                logging.getLogger(__name__).exception('COM callback failed')
                return E_FAIL if restype is HRESULT else 0
            return S_OK if result is None else result
        return call

    def _query(self, this, iid, out):
        if not out:
            return E_POINTER
        if iid and iid.contents in self.iids:
            out[0] = this
            self._add_ref(this)
            return S_OK
        out[0] = None
        return E_NOINTERFACE

    def _add_ref(self, this):
        with _LIVE_LOCK:
            self.count += 1
            return self.count

    def _release(self, this):
        with _LIVE_LOCK:
            self.count = max(0, self.count - 1)
            if self.count == 0:
                _LIVE.discard(self)
            return self.count

    def release(self):
        """Drop the creator's reference."""
        self._release(None)


def available():
    return os.name == 'nt'
