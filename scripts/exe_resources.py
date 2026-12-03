# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Read an executable's version strings and icon sizes (Windows, ctypes; nothing is run).

The build checks its executables with these (scripts/build_installer.py check_identity),
and tests/test_app_identity.py reads a PE stamped the way the build stamps luxacris-core.exe.

  python scripts/exe_resources.py <exe>       prints the version strings and icon sizes
"""
import ctypes
import os
from ctypes import wintypes
import struct
import sys

VERSION_FIELDS = ('CompanyName', 'FileDescription', 'FileVersion', 'InternalName', 'OriginalFilename',
                  'ProductName', 'ProductVersion')
RT_ICON, RT_GROUP_ICON = 3, 14
LOAD_LIBRARY_AS_DATAFILE, LOAD_LIBRARY_AS_IMAGE_RESOURCE = 0x2, 0x20


def _version_block(path):
    """(VerQueryValueW, the file's version resource) or (None, None) without one."""
    version = ctypes.WinDLL('version', use_last_error=True)
    version.GetFileVersionInfoSizeW.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD))
    version.GetFileVersionInfoW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p)
    version.VerQueryValueW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(wintypes.UINT))
    path = os.path.abspath(path)       # GetFileVersionInfoW searches for a relative path too
    size = version.GetFileVersionInfoSizeW(path, None)
    if not size:
        return None, None
    data = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(path, 0, size, data):
        raise ctypes.WinError(ctypes.get_last_error())

    def query(name):
        pointer, length = ctypes.c_void_p(), wintypes.UINT()
        if version.VerQueryValueW(data, name, ctypes.byref(pointer), ctypes.byref(length)) and length.value:
            return pointer, length.value
        return None, 0
    return query, data


def version_strings(path):
    """{field: text} of the first language in the file's version resource ({} without one)."""
    query, _data = _version_block(path)
    if query is None:
        return {}
    pointer, length = query(r'\VarFileInfo\Translation')
    if length < 4:
        return {}
    language, codepage = struct.unpack('<HH', ctypes.string_at(pointer, 4))
    result = {}
    for field in VERSION_FIELDS:
        pointer, length = query(rf'\StringFileInfo\{language:04x}{codepage:04x}\{field}')
        if length:
            result[field] = ctypes.wstring_at(pointer, length).rstrip('\0')
    return result


def fixed_version(path):
    """(file version, product version) of the fixed part, each a 4-tuple, or None."""
    query, _data = _version_block(path)
    if query is None:
        return None
    pointer, length = query('\\')
    if length < 52:
        return None
    # VS_FIXEDFILEINFO: signature, struct version, then file MS/LS and product MS/LS.
    signature, _, file_ms, file_ls, product_ms, product_ls = struct.unpack('<6I', ctypes.string_at(pointer, 24))
    if signature != 0xFEEF04BD:
        raise ValueError(f'not a version resource (signature {signature:#x})')
    split = lambda ms, ls: (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)
    return split(file_ms, file_ls), split(product_ms, product_ls)


def icon_groups(path):
    """[[sizes of one icon group]] in resource order: the first is the file's icon."""
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.LoadLibraryExW.argtypes = (wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD)
    kernel32.LoadLibraryExW.restype = wintypes.HMODULE
    kernel32.FreeLibrary.argtypes = (wintypes.HMODULE,)
    kernel32.FindResourceW.argtypes = (wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p)
    kernel32.FindResourceW.restype = ctypes.c_void_p
    kernel32.LoadResource.argtypes = (wintypes.HMODULE, ctypes.c_void_p)
    kernel32.LoadResource.restype = ctypes.c_void_p
    kernel32.LockResource.argtypes = (ctypes.c_void_p,)
    kernel32.LockResource.restype = ctypes.c_void_p
    kernel32.SizeofResource.argtypes = (wintypes.HMODULE, ctypes.c_void_p)
    kernel32.SizeofResource.restype = wintypes.DWORD
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_void_p)
    kernel32.EnumResourceNamesW.argtypes = (wintypes.HMODULE, ctypes.c_void_p, callback, ctypes.c_void_p)
    # An absolute path: LoadLibraryExW searches for a relative one.
    module = kernel32.LoadLibraryExW(os.path.abspath(path), None, LOAD_LIBRARY_AS_DATAFILE | LOAD_LIBRARY_AS_IMAGE_RESOURCE)
    if not module:
        raise ctypes.WinError(ctypes.get_last_error())
    groups = []
    try:
        names = []

        def found(_module, _kind, name, _param):
            # An integer id (IS_INTRESOURCE) or a string name, copied before the call returns.
            names.append(name if name >> 16 == 0 else ctypes.wstring_at(name))
            return True

        kernel32.EnumResourceNamesW(module, RT_GROUP_ICON, callback(found), None)
        for name in names:
            key = ctypes.c_void_p(name) if isinstance(name, int) else ctypes.c_wchar_p(name)
            resource = kernel32.FindResourceW(module, key, RT_GROUP_ICON)
            data = ctypes.string_at(kernel32.LockResource(kernel32.LoadResource(module, resource)),
                                    kernel32.SizeofResource(module, resource))
            # GRPICONDIR: reserved, type 1, count; then 14-byte entries, width 0 meaning 256.
            _, kind, count = struct.unpack_from('<HHH', data)
            if kind != 1:
                raise ValueError(f'not an icon group (type {kind})')
            groups.append([struct.unpack_from('<B', data, 6 + 14 * i)[0] or 256 for i in range(count)])
    finally:
        kernel32.FreeLibrary(module)
    return groups


def icon_sizes(path):
    """Sizes of the file's icon (its first icon group), sorted; [] without one."""
    groups = icon_groups(path)
    return sorted(groups[0]) if groups else []


if __name__ == '__main__':
    for exe in sys.argv[1:]:
        print(exe, version_strings(exe), fixed_version(exe), icon_groups(exe))
