# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Read-only probe of the Windows display a window is on (ctypes, no dependencies).

`display_info(target)` returns what Windows reports for the monitor under a
window handle, a screen point, or the primary monitor:

- DXGI (`IDXGIOutput6::GetDesc1`): HDR on/off (ColorSpace G2084 = Windows
  "Use HDR"), peak / min / full-frame luminance and primaries. Windows fills
  these from the most trusted source: an MHC2 calibration profile (Windows HDR
  Calibration app) overrides driver and EDID values, so they are the calibrated
  numbers when a calibration exists. mpv's GPU contexts (Vulkan's winvk and
  d3d11 alike) read the same struct for `--target-peak=auto` /
  `--target-contrast=auto` / display primaries.
- DisplayConfig: friendly monitor name, Advanced Color state (HDR or auto color
  management) and the SDR white level ("SDR content brightness"). With Windows
  HDR off that reads 80 nits; the slider's value is kept in the registry
  (`MonitorDataStore`, below), read for the HDR output a switch would give.
- mscms `ColorProfileGetDisplayDefault`: the default profile associated with
  the display for HDR (EXTENDED) and SDR (STANDARD) use; a profile containing an
  'MHC2' tag is a hardware calibration (the HDR Calibration app writes one).

Nothing is changed and no window is created. Every step is guarded: on failure
(or off Windows) fields stay None and the function never raises. Cost is a DXGI
factory plus a few registry-backed queries (a few ms), cheap enough to call when
the window moves to another monitor.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import struct
import sys

__all__ = ['Calibration', 'DisplayInfo', 'display_info', 'read_calibration', 'icc_header_problem', 'icc_file_problem']


@dataclass(frozen=True)
class Calibration:
    """ST.2086 values of an MHC2 profile (Windows HDR Calibration app)."""
    max_nits: float | None = None
    min_nits: float | None = None
    max_full_frame_nits: float | None = None
    matrix: bool = False          # the tag points to a matrix (every valid MHC2 tag does, identity too)
    lut: bool = False             # carries 1D calibration LUTs


@dataclass(frozen=True)
class DisplayInfo:
    name: str = ''                            # friendly monitor name
    device: str = ''                          # GDI name, e.g. \\.\DISPLAY1
    hdr_enabled: bool | None = None           # Windows "Use HDR" is on
    hdr_supported: bool | None = None         # the display can run in HDR mode (None: unknown)
    advanced_color: bool | None = None        # HDR or auto colour management active
    max_nits: float | None = None             # peak (small window) luminance
    min_nits: float | None = None
    max_full_frame_nits: float | None = None
    primaries: tuple | None = None            # (Rx, Ry, Gx, Gy, Bx, By, Wx, Wy)
    sdr_white_nits: float | None = None       # SDR content brightness in HDR mode
    bits_per_color: int | None = None
    link_encoding: str | None = None          # the signal's colour format (LINK_ENCODINGS); None: unknown
    calibrated: bool = False                  # the HDR profile is an MHC2 calibration
    profile_name: str | None = None           # default HDR (EXTENDED) profile, e.g. from HDR Calibration
    calibration: Calibration | None = None    # its ST.2086 values
    sdr_profile_name: str | None = None       # default SDR (STANDARD) profile, e.g. a classic ICC
    stored_sdr_white_nits: float | None = None  # the SDR content brightness Windows keeps for HDR mode

    @property
    def calibrated_max_nits(self):
        """Peak for HDR output: the calibration's value, else what Windows reports."""
        return (self.calibration and self.calibration.max_nits) or self.max_nits

    @property
    def calibrated_min_nits(self):
        if self.calibration and self.calibration.min_nits is not None:
            return self.calibration.min_nits
        return self.min_nits


# --- ICC parsing (pure, unit-tested) -------------------------------------------------------------

def _s15(data, offset):
    return round(struct.unpack_from(">i", data, offset)[0] / 65536.0, 4)


def read_calibration(data: bytes) -> Calibration | None:
    """Calibration from ICC profile bytes when it has an 'MHC2' tag, else None.
    Layout: learn.microsoft.com/windows/win32/wcs/display-calibration-mhc."""
    try:
        if len(data) < 132:
            return None
        count = struct.unpack_from('>I', data, 128)[0]
        tags = {}
        for index in range(min(count, 1000)):
            sig, offset, size = struct.unpack_from('>4sII', data, 132 + 12 * index)
            tags[sig] = (offset, size)
        if b'MHC2' not in tags:
            return None
        base, size = tags[b'MHC2']
        body = data[base:base + size]
        if len(body) < 36 or body[:4] != b'MHC2':
            return Calibration()
        entries = struct.unpack_from('>I', body, 8)[0]
        min_nits, max_nits = _s15(body, 12), _s15(body, 16)     # 0 is a valid minimum
        matrix = struct.unpack_from('>I', body, 20)[0] != 0
        full = None
        if b'lumi' in tags:
            offset, _ = tags[b'lumi']
            if data[offset:offset + 4] == b'XYZ ':
                full = _s15(data, offset + 12)       # Y of the XYZ number
        return Calibration(max_nits or None, min_nits, full or None, matrix, entries > 0)
    except (struct.error, ValueError, TypeError):
        return None


ICC_DISPLAY_CLASSES = (b'mntr', b'spac')    # display and colour-space profiles (sRGB, AdobeRGB…)


def icc_header_problem(data: bytes) -> str:
    """Why these bytes are not an RGB display profile mpv can apply ('' when they are):
    the ICC header's 'acsp' signature, device class and data colour space."""
    if len(data) < 128 or data[36:40] != b'acsp':
        return 'not an ICC profile'
    if data[16:20] != b'RGB ' or data[12:16] not in ICC_DISPLAY_CLASSES:
        return 'not an RGB display profile'
    return ''


def icc_file_problem(path) -> str:
    """Why the profile file cannot be used ('' when it can). Reads its header only.
    File I/O (a profile on an offline share can block): the Local Player asks only
    when a profile is chosen, at start and when the output is applied
    (display_integration.DisplayIntegration.check_icc), never on a menu refresh."""
    try:
        with open(path, 'rb') as handle:
            return icc_header_problem(handle.read(128))
    except FileNotFoundError:
        return 'file not found'
    except OSError:
        return 'file cannot be read'


# --- Windows plumbing ----------------------------------------------------------------------------

if sys.platform == 'win32':
    import ctypes
    from ctypes import wintypes

    class LUID(ctypes.Structure):
        _fields_ = [('LowPart', wintypes.DWORD), ('HighPart', wintypes.LONG)]

    class GUID(ctypes.Structure):
        _fields_ = [('Data1', wintypes.DWORD), ('Data2', wintypes.WORD), ('Data3', wintypes.WORD),
                    ('Data4', ctypes.c_ubyte * 8)]

    def _guid(text):
        a, b, c, d, e = text.split('-')
        tail = bytes.fromhex(d + e)
        return GUID(int(a, 16), int(b, 16), int(c, 16), (ctypes.c_ubyte * 8)(*tail))

    class DXGI_OUTPUT_DESC1(ctypes.Structure):
        _fields_ = [('DeviceName', wintypes.WCHAR * 32), ('DesktopCoordinates', wintypes.RECT),
                    ('AttachedToDesktop', wintypes.BOOL), ('Rotation', wintypes.UINT),
                    ('Monitor', wintypes.HMONITOR), ('BitsPerColor', wintypes.UINT),
                    ('ColorSpace', wintypes.UINT), ('RedPrimary', ctypes.c_float * 2),
                    ('GreenPrimary', ctypes.c_float * 2), ('BluePrimary', ctypes.c_float * 2),
                    ('WhitePoint', ctypes.c_float * 2), ('MinLuminance', ctypes.c_float),
                    ('MaxLuminance', ctypes.c_float), ('MaxFullFrameLuminance', ctypes.c_float)]

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT), ('rcWork', wintypes.RECT),
                    ('dwFlags', wintypes.DWORD), ('szDevice', wintypes.WCHAR * 32)]

    class PATH_SOURCE(ctypes.Structure):
        _fields_ = [('adapterId', LUID), ('id', ctypes.c_uint32), ('modeInfoIdx', ctypes.c_uint32),
                    ('statusFlags', ctypes.c_uint32)]

    class PATH_TARGET(ctypes.Structure):
        _fields_ = [('adapterId', LUID), ('id', ctypes.c_uint32), ('modeInfoIdx', ctypes.c_uint32),
                    ('outputTechnology', ctypes.c_uint32), ('rotation', ctypes.c_uint32),
                    ('scaling', ctypes.c_uint32), ('refreshNum', ctypes.c_uint32), ('refreshDen', ctypes.c_uint32),
                    ('scanLineOrdering', ctypes.c_uint32), ('targetAvailable', wintypes.BOOL),
                    ('statusFlags', ctypes.c_uint32)]

    class PATH_INFO(ctypes.Structure):
        _fields_ = [('sourceInfo', PATH_SOURCE), ('targetInfo', PATH_TARGET), ('flags', ctypes.c_uint32)]

    class MODE_INFO(ctypes.Structure):
        _fields_ = [('infoType', ctypes.c_uint32), ('id', ctypes.c_uint32), ('adapterId', LUID),
                    ('data', ctypes.c_ubyte * 48)]

    class HEADER(ctypes.Structure):
        _fields_ = [('type', ctypes.c_uint32), ('size', ctypes.c_uint32), ('adapterId', LUID),
                    ('id', ctypes.c_uint32)]

    class SOURCE_NAME(ctypes.Structure):
        _fields_ = [('header', HEADER), ('viewGdiDeviceName', wintypes.WCHAR * 32)]

    class TARGET_NAME(ctypes.Structure):
        _fields_ = [('header', HEADER), ('flags', ctypes.c_uint32), ('outputTechnology', ctypes.c_uint32),
                    ('edidManufactureId', ctypes.c_uint16), ('edidProductCodeId', ctypes.c_uint16),
                    ('connectorInstance', ctypes.c_uint32), ('monitorFriendlyDeviceName', wintypes.WCHAR * 64),
                    ('monitorDevicePath', wintypes.WCHAR * 128)]

    class COLOR_INFO(ctypes.Structure):
        # DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO (9): bit 0 supported, bit 1 enabled.
        _fields_ = [('header', HEADER), ('value', ctypes.c_uint32), ('colorEncoding', ctypes.c_uint32),
                    ('bitsPerColorChannel', ctypes.c_uint32)]

    class COLOR_INFO2(ctypes.Structure):
        # DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO_2 (15, Windows 11 24H2): bit 1
        # active, bit 4 HDR supported; activeColorMode 0 SDR, 1 WCG, 2 HDR.
        _fields_ = [('header', HEADER), ('value', ctypes.c_uint32), ('colorEncoding', ctypes.c_uint32),
                    ('bitsPerColorChannel', ctypes.c_uint32), ('activeColorMode', ctypes.c_uint32)]

    class WHITE_LEVEL(ctypes.Structure):
        _fields_ = [('header', HEADER), ('SDRWhiteLevel', ctypes.c_ulong)]

    G2084_P2020 = 12            # DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020
    IID_FACTORY1 = '770aae78-f26f-4dba-a829-253c83d1b387'
    IID_OUTPUT6 = '068346e8-aaec-4b84-add7-137f513f77a1'
    HRESULT = ctypes.c_long

    def _method(obj, index, restype, *argtypes):
        vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])

    def _release(obj):
        if obj:
            _method(obj, 2, ctypes.c_ulong)(obj)

    def _dxgi_outputs():
        """DXGI_OUTPUT_DESC1 of every output on every adapter."""
        found = []
        factory = ctypes.c_void_p()
        create = ctypes.WinDLL('dxgi').CreateDXGIFactory1
        create.argtypes = [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
        create.restype = HRESULT
        if create(ctypes.byref(_guid(IID_FACTORY1)), ctypes.byref(factory)) < 0 or not factory:
            return found
        try:
            enum_adapters = _method(factory, 12, HRESULT, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))
            for a in range(16):
                adapter = ctypes.c_void_p()
                if enum_adapters(factory, a, ctypes.byref(adapter)) < 0 or not adapter:
                    break
                try:
                    enum_outputs = _method(adapter, 7, HRESULT, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))
                    for o in range(16):
                        output = ctypes.c_void_p()
                        if enum_outputs(adapter, o, ctypes.byref(output)) < 0 or not output:
                            break
                        output6 = ctypes.c_void_p()
                        try:
                            query = _method(output, 0, HRESULT, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
                            if query(output, ctypes.byref(_guid(IID_OUTPUT6)), ctypes.byref(output6)) >= 0 and output6:
                                desc = DXGI_OUTPUT_DESC1()
                                if _method(output6, 27, HRESULT, ctypes.POINTER(DXGI_OUTPUT_DESC1))(
                                        output6, ctypes.byref(desc)) >= 0:
                                    found.append(desc)
                        finally:
                            _release(output6)
                            _release(output)
                finally:
                    _release(adapter)
        finally:
            _release(factory)
        return found

    def _monitor(target):
        user32 = ctypes.WinDLL('user32')
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        if isinstance(target, (tuple, list)) and len(target) == 2:
            return user32.MonitorFromPoint(wintypes.POINT(int(target[0]), int(target[1])), 2)
        if target:
            return user32.MonitorFromWindow(int(target), 2)       # MONITOR_DEFAULTTONEAREST
        return user32.MonitorFromPoint(wintypes.POINT(0, 0), 1)   # MONITOR_DEFAULTTOPRIMARY

    def _device_name(monitor):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(info)
        user32 = ctypes.WinDLL('user32')
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
        return info.szDevice if user32.GetMonitorInfoW(monitor, ctypes.byref(info)) else ''

    def _display_path(device):
        """The active DisplayConfig path whose source is `device`."""
        user32 = ctypes.WinDLL('user32')
        paths, modes = ctypes.c_uint32(), ctypes.c_uint32()
        if user32.GetDisplayConfigBufferSizes(2, ctypes.byref(paths), ctypes.byref(modes)):  # QDC_ONLY_ACTIVE_PATHS
            return None
        path_array = (PATH_INFO * paths.value)()
        mode_array = (MODE_INFO * modes.value)()
        if user32.QueryDisplayConfig(2, ctypes.byref(paths), path_array, ctypes.byref(modes), mode_array, None):
            return None
        for path in path_array[:paths.value]:
            name = SOURCE_NAME()
            name.header = HEADER(1, ctypes.sizeof(name), path.sourceInfo.adapterId, path.sourceInfo.id)
            if not user32.DisplayConfigGetDeviceInfo(ctypes.byref(name)) and name.viewGdiDeviceName == device:
                return path
        return None

    def _device_info(path, kind, cls, source=False):
        info = cls()
        where = path.sourceInfo if source else path.targetInfo
        info.header = HEADER(kind, ctypes.sizeof(cls), where.adapterId, where.id)
        return info if not ctypes.WinDLL('user32').DisplayConfigGetDeviceInfo(ctypes.byref(info)) else None

    def _profile(path, extended):
        """(name, bytes) of the display's default profile for SDR (STANDARD) or
    HDR (EXTENDED) use. Read-only: ColorProfileGetDisplayUserScope/-Default."""
        mscms = ctypes.WinDLL('mscms')
        luid, source = path.sourceInfo.adapterId, path.sourceInfo.id
        scope = ctypes.c_int(0)
        get_scope = mscms.ColorProfileGetDisplayUserScope
        get_scope.argtypes = [LUID, ctypes.c_uint32, ctypes.POINTER(ctypes.c_int)]
        get_scope.restype = HRESULT
        if get_scope(luid, source, ctypes.byref(scope)) < 0:
            scope = ctypes.c_int(0)
        get_default = mscms.ColorProfileGetDisplayDefault
        get_default.argtypes = [ctypes.c_int, LUID, ctypes.c_uint32, ctypes.c_int, ctypes.c_int,
                                ctypes.POINTER(ctypes.c_wchar_p)]
        get_default.restype = HRESULT
        name = ctypes.c_wchar_p()
        # CPT_ICC = 0; CPST_STANDARD_DISPLAY_COLOR_MODE = 7, CPST_EXTENDED_DISPLAY_COLOR_MODE = 8
        if get_default(scope.value, luid, source, 0, 8 if extended else 7, ctypes.byref(name)) < 0 or not name.value:
            return None, b''
        text = name.value
        ctypes.WinDLL('kernel32').LocalFree(ctypes.cast(name, ctypes.c_void_p))
        size = wintypes.DWORD(520)
        folder = ctypes.create_unicode_buffer(260)
        if not mscms.GetColorDirectoryW(None, folder, ctypes.byref(size)):
            return text, b''
        file = Path(folder.value) / text
        try:
            data = file.read_bytes() if file.is_file() and file.stat().st_size < 4 << 20 else b''
        except OSError:
            data = b''
        return text, data


MONITOR_DATA_STORE = r'SYSTEM\CurrentControlSet\Control\GraphicsDrivers\MonitorDataStore'


def stored_sdr_white(device_path, store=MONITOR_DATA_STORE):
    r"""The SDR content brightness Windows keeps for the monitor at `device_path` (DisplayConfig's
    monitorDevicePath, e.g. \\?\DISPLAY#ABC1234#...), in nits, or None. Windows keeps the slider's value
    per monitor in HKLM `MonitorDataStore\<EDID id>_...\SDRWhiteLevel` (the units of
    DISPLAYCONFIG_SDR_WHITE_LEVEL: 1000 = 80 nits); DisplayConfig reads 80 nits while Windows HDR is off,
    this value once it is on (measured on an HDR TV: 2000, 160 nits, the HDR state's
    white). Not documented by Microsoft, so read only: None unless the monitor's EDID id (manufacturer
    and product) names keys that all hold one value."""
    parts = (device_path or '').split('#')
    if len(parts) < 2 or not parts[1]:
        return None
    import winreg
    ident, values = parts[1].upper(), set()
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, store) as root:
        index = 0
        while True:
            try:
                name = winreg.EnumKey(root, index)
            except OSError:
                break
            index += 1
            if not name.upper().startswith(ident):
                continue
            try:
                with winreg.OpenKey(root, name) as key:
                    value, kind = winreg.QueryValueEx(key, 'SDRWhiteLevel')
            except OSError:
                continue
            if kind == winreg.REG_DWORD and value > 0:
                values.add(value)
    return round(values.pop() / 1000 * 80, 1) if len(values) == 1 else None


# DISPLAYCONFIG_COLOR_ENCODING, as Windows reports the signal sent to the display: a YCbCr 4:2:2 or
# 4:2:0 link (an HDMI bandwidth limit, or the GPU driver's colour format setting) loses colour detail
# of whatever the player renders, 4:2:2 across, 4:2:0 across and down. Any other value: unknown (None).
LINK_ENCODINGS = {0: 'RGB', 1: 'YCbCr 4:4:4', 2: 'YCbCr 4:2:2', 3: 'YCbCr 4:2:0'}
SUBSAMPLED_LINKS = ('YCbCr 4:2:2', 'YCbCr 4:2:0')


def _step(function, *args):
    try:
        return function(*args)
    except Exception:           # a probe must never break the player
        return None


def display_info(target=None) -> DisplayInfo | None:
    """DisplayInfo for the monitor containing `target`: a window handle (int),
    an (x, y) screen point, or None for the primary monitor. None off Windows
    or when the monitor can't be resolved at all; individual unknown values
    stay None."""
    if sys.platform != 'win32' or os.environ.get('LUXACRIS_DISPLAY_PROBE') == '0':
        return None
    try:
        monitor = _monitor(target)
        device = _device_name(monitor) if monitor else ''
    except Exception:
        return None
    if not device:
        return None
    fields = {'device': device}
    for desc in _step(_dxgi_outputs) or []:
        if desc.DeviceName == device:
            fields.update(
                hdr_enabled=desc.ColorSpace == G2084_P2020,
                max_nits=round(desc.MaxLuminance, 3) or None,
                min_nits=round(desc.MinLuminance, 5) if desc.MaxLuminance else None,   # 0 is valid
                max_full_frame_nits=round(desc.MaxFullFrameLuminance, 3) or None,
                bits_per_color=desc.BitsPerColor or None,
                primaries=tuple(round(v, 6) for v in (*desc.RedPrimary, *desc.GreenPrimary,
                                                       *desc.BluePrimary, *desc.WhitePoint)))
            if not any(fields['primaries']):
                fields['primaries'] = None
            break
    path = _step(_display_path, device)
    if path is not None:
        target_name = _step(_device_info, path, 2, TARGET_NAME)
        if target_name is not None and target_name.monitorFriendlyDeviceName:
            fields['name'] = target_name.monitorFriendlyDeviceName
        if target_name is not None:
            fields['stored_sdr_white_nits'] = _step(stored_sdr_white, target_name.monitorDevicePath)
        color2 = _step(_device_info, path, 15, COLOR_INFO2)       # Windows 11 24H2+
        if color2 is not None:
            fields['advanced_color'] = bool(color2.value & 2)
            fields['hdr_supported'] = bool(color2.value & 16)
            fields.setdefault('hdr_enabled', color2.activeColorMode == 2)
            fields['link_encoding'] = LINK_ENCODINGS.get(color2.colorEncoding)
        else:
            color = _step(_device_info, path, 9, COLOR_INFO)
            if color is not None:
                fields['advanced_color'] = bool(color.value & 2)
                # Bit 0 (advancedColorSupported) is also set for wide-colour/ACM
                # SDR displays: clear means no HDR, set means unknown.
                fields['hdr_supported'] = None if color.value & 1 else False
                fields['link_encoding'] = LINK_ENCODINGS.get(color.colorEncoding)
        white = _step(_device_info, path, 11, WHITE_LEVEL)
        if white is not None and white.SDRWhiteLevel:
            fields['sdr_white_nits'] = round(white.SDRWhiteLevel / 1000 * 80, 1)
        hdr_profile = _step(_profile, path, True)
        if hdr_profile and hdr_profile[0]:
            fields['profile_name'] = hdr_profile[0]
            calibration = read_calibration(hdr_profile[1])
            fields['calibration'] = calibration
            fields['calibrated'] = calibration is not None
        sdr_profile = _step(_profile, path, False)
        if sdr_profile and sdr_profile[0]:
            fields['sdr_profile_name'] = sdr_profile[0]
    if 'hdr_enabled' in fields and fields['hdr_enabled'] and fields.get('hdr_supported') is None:
        fields['hdr_supported'] = True
    fields.setdefault('name', device)
    return DisplayInfo(**fields)
