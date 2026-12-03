# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Windows HDR on and off for one display (local_hdr's switch).

Reads the display's state with DisplayConfigGetDeviceInfo (ADVANCED_COLOR_INFO_2
on Windows 11 24H2, else ADVANCED_COLOR_INFO, as display_probe does) and turns
HDR on or off with DisplayConfigSetDeviceInfo (SET_HDR_STATE on 24H2, else
SET_ADVANCED_COLOR_STATE): the same switch as Settings > Display > Use HDR, a
real system setting that Windows keeps until it is turned off again. The player
switches only on 24H2: before it, the display's HDR support reads as unknown and
local_hdr refuses every switch, so the older request is never sent from it.

Tests never reach it: tests/conftest.py replaces local_hdr.SYSTEM with a fake
and makes HdrApi.set_hdr fail unless LUXACRIS_REFRESH_TESTS=1.
"""
from dataclasses import dataclass
import ctypes
import logging
import sys
import time

from . import display_mode

log = logging.getLogger(__name__)

GET_COLOR_INFO = 9           # DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO
SET_ADVANCED_COLOR = 10      # DISPLAYCONFIG_DEVICE_INFO_SET_ADVANCED_COLOR_STATE
GET_COLOR_INFO2 = 15         # DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO_2 (24H2)
SET_HDR_STATE = 16           # DISPLAYCONFIG_DEVICE_INFO_SET_HDR_STATE (24H2)


@dataclass(frozen=True)
class HdrState:
    supported: bool | None   # the display has an HDR mode (None: Windows does not say)
    enabled: bool | None     # Windows HDR is on now (None: unknown)


class HdrApi:
    """The Win32 calls, one display (GDI name, \\\\.\\DISPLAY1) at a time."""

    def device_for_window(self, hwnd):
        return display_mode.window_device(hwnd)

    def state(self, device):
        """HdrState of `device`, or None when the display is not found."""
        from . import display_probe as probe
        path = probe._display_path(device)
        if path is None:
            return None
        info2 = probe._device_info(path, GET_COLOR_INFO2, probe.COLOR_INFO2)
        if info2 is not None:
            return HdrState(bool(info2.value & 16), info2.activeColorMode == 2)
        info = probe._device_info(path, GET_COLOR_INFO, probe.COLOR_INFO)
        if info is None:
            return HdrState(None, None)
        # Bit 0 is also set for wide-colour SDR displays: clear means no HDR, set means unknown.
        return HdrState(None if info.value & 1 else False, bool(info.value & 2))

    def set_hdr(self, device, on):
        """Turn Windows HDR on or off on `device`. True when Windows took it. HDR is turned on only
        on Windows 11 24H2 or later (ADVANCED_COLOR_INFO_2 read; before it, False: local_hdr refuses
        there too, since Windows does not say whether the display has HDR), and with SET_HDR_STATE
        alone: a refusal is a refusal, since the older request (SET_ADVANCED_COLOR_STATE) can turn
        on automatic colour management instead of HDR, a state the player would neither report nor
        undo. Turning it off tries SET_HDR_STATE, then the older request (before 24H2 the only one),
        which also serves a restore."""
        from . import display_probe as probe

        class SET_STATE(ctypes.Structure):
            _fields_ = [('header', probe.HEADER), ('value', ctypes.c_uint32)]

        path = probe._display_path(device)
        if path is None:
            return False
        target = path.targetInfo
        newer = probe._device_info(path, GET_COLOR_INFO2, probe.COLOR_INFO2) is not None
        if not newer and on:
            log.info('Windows HDR is not turned on before Windows 11 24H2 (%s)', device)
            return False
        if not newer:
            kinds = (SET_ADVANCED_COLOR,)
        else:
            kinds = (SET_HDR_STATE,) if on else (SET_HDR_STATE, SET_ADVANCED_COLOR)
        for kind in kinds:
            request = SET_STATE()
            request.header = probe.HEADER(kind, ctypes.sizeof(SET_STATE), target.adapterId, target.id)
            request.value = 1 if on else 0
            status = _set_device_info(request)
            if status == 0:
                return True
            log.info('DisplayConfigSetDeviceInfo(%d, %s) returned %d', kind, on, status)
        return False

    def restore(self, device):
        """display_mode.restore_stale's undo: the player only ever turns HDR on (its
        marker says it did), so the restore turns it off."""
        return self.set_hdr(device, False)


def _set_device_info(request):
    """DisplayConfigSetDeviceInfo with one request: its status (0 when Windows took it)."""
    return ctypes.windll.user32.DisplayConfigSetDeviceInfo(ctypes.byref(request))


def boot_time():
    """When Windows last started (time.time() seconds; GetTickCount64 counts from then), or
    None off Windows. A marker written before it is from an earlier boot (local_hdr.this_boot)."""
    if sys.platform != 'win32':
        return None
    tick = ctypes.WinDLL('kernel32').GetTickCount64
    tick.restype = ctypes.c_ulonglong
    return time.time() - tick() / 1000.0


def logon_session():
    """This process's logon session (its token's TokenStatistics.AuthenticationId, as one
    integer), or None off Windows or when it cannot be read. Fast startup keeps the tick count
    across a shutdown (the kernel hibernates) but every logon gets a new session, so a marker
    must match both (local_hdr.this_boot; the launcher reads the same value)."""
    if sys.platform != 'win32':
        return None
    from ctypes import wintypes
    # Own DLL objects: argtypes set here never change what other modules' calls convert.
    advapi, kernel = ctypes.WinDLL('advapi32'), ctypes.WinDLL('kernel32')
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    advapi.OpenProcessToken.argtypes = (ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))
    advapi.GetTokenInformation.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                           ctypes.POINTER(wintypes.DWORD))
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    token = ctypes.c_void_p()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):   # TOKEN_QUERY
        return None
    try:
        statistics = (ctypes.c_ubyte * 56)()       # TOKEN_STATISTICS
        size = wintypes.DWORD()
        if not advapi.GetTokenInformation(token, 10, statistics, ctypes.sizeof(statistics), ctypes.byref(size)):
            return None                             # 10: TokenStatistics
        low, high = (int.from_bytes(bytes(statistics[i:i + 4]), 'little') for i in (8, 12))
        return (high << 32) | low                   # AuthenticationId, after TokenId
    finally:
        kernel.CloseHandle(token)


SYSTEM = HdrApi() if sys.platform == 'win32' else None
