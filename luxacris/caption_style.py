# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Windows' caption style (Settings > Accessibility > Captions), as Chrome and Edge read it for a video's subtitles: the
values of Windows' ClosedCaptionProperties, each 0 where Windows gives its default. The browser connection answers the
extension with them (native_host, the 'captionStyle' action), and the extension maps them as the browser does
(edge-extension/processing/logic.js, captionStyle) to draw a site's subtitles over the processed picture."""
import ctypes
import sys

# ClosedCaptionProperties' getters of the values, in IClosedCaptionPropertiesStatics, after IInspectable's six.
FIELDS = {'fontColor': 6, 'fontOpacity': 8, 'fontSize': 9, 'fontStyle': 10, 'fontEffect': 11, 'backgroundColor': 12,
          'backgroundOpacity': 14, 'regionColor': 15, 'regionOpacity': 17}
CLASS = 'Windows.Media.ClosedCaptioning.ClosedCaptionProperties'
STATICS = '{10AA1F84-CC30-4141-B503-5272289E0C20}'


class _Guid(ctypes.Structure):
    _fields_ = [('data1', ctypes.c_uint32), ('data2', ctypes.c_uint16), ('data3', ctypes.c_uint16),
                ('data4', ctypes.c_ubyte * 8)]


def reading():
    """{field: value} as Windows gives them, or None where it gives none (not Windows, or the API refused)."""
    if sys.platform != 'win32':
        return None
    combase = ctypes.WinDLL('combase')
    started = combase.RoInitialize(1) in (0, 1)     # S_OK, S_FALSE; a thread already in another mode serves too
    try:
        name = ctypes.c_void_p()
        if combase.WindowsCreateString(ctypes.c_wchar_p(CLASS), len(CLASS), ctypes.byref(name)) < 0:
            return None
        iid = _Guid()
        ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p(STATICS), ctypes.byref(iid))
        statics = ctypes.c_void_p()
        found = combase.RoGetActivationFactory(name, ctypes.byref(iid), ctypes.byref(statics))
        combase.WindowsDeleteString(name)
        if found < 0:
            return None
        table = ctypes.cast(ctypes.cast(statics, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        try:
            values = {}
            for field, slot in FIELDS.items():
                getter = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int32))(table[slot])
                value = ctypes.c_int32()
                if getter(statics, ctypes.byref(value)) < 0:
                    return None
                values[field] = value.value
            return values
        finally:
            ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(statics)     # Release
    finally:
        if started:
            combase.RoUninitialize()
