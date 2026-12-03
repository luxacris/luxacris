# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The taskbar jump list (ICustomDestinationList) over ctypes.

No Windows SDK is needed: the vtable slots below
follow the documented interface order in ShObjIdl_core.h / PropSys.h
(IUnknown's three methods first) and are pinned by tests: the in-memory
objects (IShellLinkW, IPropertyStore, IObjectCollection) are exercised
round-trip in routine tests; the destination list itself only behind
LUXACRIS_SHELL_TESTS with a throw-away AppID. SHAddToRecentDocs is never used:
Windows' own Recent list must not fill with our files.
"""
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import re

from .win_com import GUID, HRESULT, PROPERTYKEY, PROPVARIANT, ComPtr, co_create, co_initialize, string_variant

CLSID_DESTINATION_LIST = '77f10cf0-3db5-4966-b520-b7c54fd35ed6'
CLSID_OBJECT_COLLECTION = '2d3468c1-36a7-43b6-ac24-d3f02fd9607a'  # EnumerableObjectCollection
CLSID_SHELL_LINK = '00021401-0000-0000-c000-000000000046'
IID_DESTINATION_LIST = '6332debf-87b5-4670-90c0-5e57b408a49e'
IID_OBJECT_ARRAY = '92ca9dcd-5622-4bba-a805-5e9f541bd8c9'
IID_OBJECT_COLLECTION = '5632b1a4-e38a-400a-928a-d4cd63230295'
IID_SHELL_LINK = '000214f9-0000-0000-c000-000000000046'   # IShellLinkW
IID_PROPERTY_STORE = '886d8eeb-8cf2-4446-8d02-cdba1dbdcf99'  # also in HKCR\Interface (NumMethods 8)
PKEY_TITLE = ('f29f85e0-4ff9-1068-ab91-08002b27b3d9', 2)    # System.Title: the item's text

DESTINATION_LIST = {'SetAppID': 3, 'BeginList': 4, 'AppendCategory': 5, 'AppendKnownCategory': 6,
                    'AddUserTasks': 7, 'CommitList': 8, 'GetRemovedDestinations': 9, 'DeleteList': 10,
                    'AbortList': 11}
OBJECT_ARRAY = {'GetCount': 3, 'GetAt': 4}
OBJECT_COLLECTION = {**OBJECT_ARRAY, 'AddObject': 5, 'AddFromArray': 6, 'RemoveObjectAt': 7, 'Clear': 8}
SHELL_LINK = {'GetPath': 3, 'GetIDList': 4, 'SetIDList': 5, 'GetDescription': 6, 'SetDescription': 7,
              'GetWorkingDirectory': 8, 'SetWorkingDirectory': 9, 'GetArguments': 10, 'SetArguments': 11,
              'GetHotkey': 12, 'SetHotkey': 13, 'GetShowCmd': 14, 'SetShowCmd': 15, 'GetIconLocation': 16,
              'SetIconLocation': 17, 'SetRelativePath': 18, 'Resolve': 19, 'SetPath': 20}
PROPERTY_STORE = {'GetCount': 3, 'GetAt': 4, 'GetValue': 5, 'SetValue': 6, 'Commit': 7}

TEXT = 32768
W, P, U = wintypes.LPCWSTR, ctypes.POINTER, ctypes.c_uint


@dataclass(frozen=True)
class Link:
    """One jump-list entry: a shortcut to ``target arguments``, shown as ``title``."""
    target: str
    arguments: str = ''
    title: str = ''
    description: str = ''
    icon: str = ''
    icon_index: int = 0
    workdir: str = ''


def _text(pointer, slot, what, *extra):
    buffer = ctypes.create_unicode_buffer(TEXT)
    argtypes = (wintypes.LPWSTR, ctypes.c_int) + tuple(type_ for type_, _ in extra)
    pointer.call(slot, argtypes, buffer, TEXT, *(value for _, value in extra), what=what)
    return buffer.value


def make_link(link):
    """An IShellLinkW for ``link`` (owned by the caller)."""
    shell_link = co_create(CLSID_SHELL_LINK, IID_SHELL_LINK)
    try:
        shell_link.call(SHELL_LINK['SetPath'], (W,), link.target, what='SetPath')
        shell_link.call(SHELL_LINK['SetArguments'], (W,), link.arguments, what='SetArguments')
        if link.description:
            shell_link.call(SHELL_LINK['SetDescription'], (W,), link.description[:1023], what='SetDescription')
        if link.workdir:
            shell_link.call(SHELL_LINK['SetWorkingDirectory'], (W,), link.workdir, what='SetWorkingDirectory')
        if link.icon:
            shell_link.call(SHELL_LINK['SetIconLocation'], (W, ctypes.c_int), link.icon, link.icon_index,
                            what='SetIconLocation')
        if link.title:
            with shell_link.query(IID_PROPERTY_STORE) as store:
                set_property(store, PKEY_TITLE, link.title)
                store.call(PROPERTY_STORE['Commit'], (), what='Commit')
    except Exception:
        shell_link.release()
        raise
    return shell_link


def read_link(shell_link):
    """(target, arguments, description, workdir, (icon, index)) of an IShellLinkW."""
    index = ctypes.c_int()
    icon = _text(shell_link, SHELL_LINK['GetIconLocation'], 'GetIconLocation', (P(ctypes.c_int), ctypes.byref(index)))
    return (_text(shell_link, SHELL_LINK['GetPath'], 'GetPath', (ctypes.c_void_p, None), (wintypes.DWORD, 0)),
            _text(shell_link, SHELL_LINK['GetArguments'], 'GetArguments'),
            _text(shell_link, SHELL_LINK['GetDescription'], 'GetDescription'),
            _text(shell_link, SHELL_LINK['GetWorkingDirectory'], 'GetWorkingDirectory'),
            (icon, index.value))


def set_property(store, key, text):
    variant, keep = string_variant(text)
    store.call(PROPERTY_STORE['SetValue'], (P(PROPERTYKEY), P(PROPVARIANT)),
               ctypes.byref(PROPERTYKEY.of(*key)), ctypes.byref(variant), what='SetValue')
    del keep


def get_property(store, key):
    """A string property (None when unset or not a string)."""
    from .win_com import VT_LPWSTR, clear_variant
    variant = PROPVARIANT()
    store.call(PROPERTY_STORE['GetValue'], (P(PROPERTYKEY), P(PROPVARIANT)),
               ctypes.byref(PROPERTYKEY.of(*key)), ctypes.byref(variant), what='GetValue')
    try:
        return ctypes.wstring_at(variant.value) if variant.vt == VT_LPWSTR and variant.value else None
    finally:
        clear_variant(variant)


def collection(links):
    """An IObjectCollection holding a shell link per Link (owned by the caller)."""
    objects = co_create(CLSID_OBJECT_COLLECTION, IID_OBJECT_COLLECTION)
    try:
        for link in links:
            with make_link(link) as shell_link:
                objects.call(OBJECT_COLLECTION['AddObject'], (ctypes.c_void_p,), shell_link.ptr, what='AddObject')
    except Exception:
        objects.release()
        raise
    return objects


def count(array):
    value = U()
    array.call(OBJECT_ARRAY['GetCount'], (P(U),), ctypes.byref(value), what='GetCount')
    return value.value


def links_in(array):
    """read_link() of every shell link in an IObjectArray."""
    found = []
    for index in range(count(array)):
        out = ctypes.c_void_p()
        try:
            array.call(OBJECT_ARRAY['GetAt'], (U, P(GUID), P(ctypes.c_void_p)), index,
                       ctypes.byref(GUID.of(IID_SHELL_LINK)), ctypes.byref(out), what='GetAt')
        except OSError:
            continue  # a removed IShellItem (a file destination), not one of our links
        with ComPtr(out) as shell_link:
            found.append(read_link(shell_link))
    return found


_QUOTED_TAIL = re.compile(r'"([^"]*)"\s*$')


def argument_path(arguments):
    """The file a "Continue watching" link opens: its last, quoted argument."""
    match = _QUOTED_TAIL.search(arguments or '')
    return match.group(1) if match else None


def _destinations(app_id):
    co_initialize()
    destinations = co_create(CLSID_DESTINATION_LIST, IID_DESTINATION_LIST)
    try:
        destinations.call(DESTINATION_LIST['SetAppID'], (W,), app_id, what='SetAppID')
    except Exception:
        destinations.release()
        raise
    return destinations


def commit(app_id, category, items, tasks):
    """Replace ``app_id``'s jump list: ``items`` (Links) under ``category``, then
    ``tasks``. Returns the arguments of links the user removed from the list
    since the last commit: Windows rejects them, so they are left out here and
    the caller must not offer them again."""
    with _destinations(app_id) as destinations:
        slots, removed = U(), ctypes.c_void_p()
        destinations.call(DESTINATION_LIST['BeginList'], (P(U), P(GUID), P(ctypes.c_void_p)), ctypes.byref(slots),
                          ctypes.byref(GUID.of(IID_OBJECT_ARRAY)), ctypes.byref(removed), what='BeginList')
        try:
            with ComPtr(removed) as array:
                gone = [link[1] for link in links_in(array)] if array else []
            items = [item for item in items if item.arguments not in gone][:max(0, slots.value)]
            if items:
                with collection(items) as objects, objects.query(IID_OBJECT_ARRAY) as array:
                    destinations.call(DESTINATION_LIST['AppendCategory'], (W, ctypes.c_void_p), category, array.ptr,
                                      what='AppendCategory')
            if tasks:
                with collection(tasks) as objects, objects.query(IID_OBJECT_ARRAY) as array:
                    destinations.call(DESTINATION_LIST['AddUserTasks'], (ctypes.c_void_p,), array.ptr,
                                      what='AddUserTasks')
            destinations.call(DESTINATION_LIST['CommitList'], (), what='CommitList')
        except Exception:
            try:
                destinations.call(DESTINATION_LIST['AbortList'], (), what='AbortList')
            except OSError:
                pass  # the original error is the one worth reporting
            raise
    return gone


def delete(app_id):
    """Remove ``app_id``'s jump list entirely (tests clean up with this)."""
    with _destinations(app_id) as destinations:
        destinations.call(DESTINATION_LIST['DeleteList'], (W,), app_id, what='DeleteList')
