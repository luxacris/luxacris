# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Display modes for refresh-rate matching (design 9.2 WP-A).

Pure part (unit-tested with tables): `Mode`, `choose_mode` (which display
rate suits a video's frame rate), rate labels, and the restore marker.

Win32 part: `ModeApi`, the only code that touches the display mode:
- modes(): EnumDisplaySettingsExW, the modes Windows offers for the monitor;
- current(): ENUM_CURRENT_SETTINGS; exact_rate(): the rational vSync rate of
  the active path from QueryDisplayConfig (23.976 vs 24 is invisible in the
  integer dmDisplayFrequency, which reports 23.976 Hz as 23);
- switch(): ChangeDisplaySettingsExW(..., CDS_TEST), then CDS_FULLSCREEN. A
  CDS_FULLSCREEN change is temporary and never written to the registry, so
- restore(): ChangeDisplaySettingsExW(device, NULL, NULL, 0, NULL) returns the
  monitor to its registry (desktop) mode, whatever happened in between.

The marker (written before every switch) lets someone else undo a switch the
player could not: the C# launcher after the core exits (scripts/app_launcher.cs)
and the next start (restore_stale). It names the process that switched, so a
second player window never undoes the first one's switch while it runs.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import sys
import time

from . import atomic_file

__all__ = ['Mode', 'POLICIES', 'HOLD_SECONDS', 'snap_fps', 'mode_rate', 'candidates', 'usable_modes', 'hz_rate',
           'highest_mode', 'whole_multiple', 'multiple_mode',
           'choose_mode', 'rate_label', 'ModeApi', 'process_started', 'write_marker', 'read_marker',
           'clear_marker', 'owner_running', 'restore_stale', 'process_name', 'window_device', 'marker_path']

# Match the display to the video: Off (the desktop rate) or On (the video's rate, or the nearest whole
# multiple where the display has no exact mode). A saved 'multiple' (Same rate or a multiple) is On.
# choose_mode still takes 'multiple' (the lowest multiple of at least ~48 Hz first).
POLICIES = {
    'off': 'Off',
    'same': 'On',
}
CADENCE_TOLERANCE = 0.02            # refreshes per frame this close to whole: every frame shows as long (motion)
HOLD_SECONDS = (0, 1, 2, 3, 5)      # "Pause while the TV switches"
NTSC = 1000 / 1001
# Frame rates worth matching; anything else (VFR averages, 12.5, 15 ...) is left alone.
NOMINAL = (24 * NTSC, 24.0, 25.0, 30 * NTSC, 30.0, 48 * NTSC, 48.0, 50.0, 60 * NTSC, 60.0, 100.0, 120 * NTSC,
           120.0)
MAX_FPS = 121.0
MULTIPLE_FLOOR = 47.5               # "multiple" prefers rates of at least ~48 Hz
FPS_TOLERANCE = 0.001               # relative; containers round 24000/1001 to 23.976


@dataclass(frozen=True)
class Mode:
    width: int
    height: int
    bits: int
    hz: int                          # Windows' integer rate: 23 means 23.976 Hz
    interlaced: bool = False

    def label(self):
        return f'{self.width}×{self.height} · {rate_label(self.hz)}'


def snap_fps(fps):
    """The nominal rate `fps` is (24000/1001 for 23.976...), or None when it is
    unknown, VFR-looking (not a nominal rate) or above MAX_FPS."""
    try:
        fps = float(fps)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(fps) or not 1.0 <= fps <= MAX_FPS:
        return None
    best = min(NOMINAL, key=lambda rate: abs(rate - fps))
    return best if abs(best - fps) <= best * FPS_TOLERANCE else None


def mode_rate(rate):
    """The integer Windows lists for a refresh rate: 24 → 24, 23.976 → 23,
    119.88 → 119 (fractional NTSC rates are truncated)."""
    nearest = round(rate)
    return int(nearest) if abs(rate - nearest) < 0.01 else int(math.floor(rate))


def candidates(fps, policy, highest=240):
    """Integer display rates to try for a nominal `fps`, best first.
    same: the rate itself, then its multiples (25p → 50 when 25 Hz is missing);
    multiple: the lowest multiple of at least ~48 Hz first (24p → 48, 120),
    then the rate itself."""
    if policy not in ('same', 'multiple') or not fps:
        return []
    multiples = [(k * fps, mode_rate(k * fps)) for k in range(1, int(highest // fps) + 2)
                 if mode_rate(k * fps) <= highest]
    same = mode_rate(fps)
    if policy == 'same':
        order = [same] + [rate for _, rate in multiples[1:]]
    else:
        order = [rate for real, rate in multiples if real >= MULTIPLE_FLOOR] + [same]
    return list(dict.fromkeys(order))


def usable_modes(modes, current):
    """Progressive modes with the current size and colour depth, one per rate."""
    found = {}
    for mode in modes:
        if (mode.width, mode.height, mode.bits) == (current.width, current.height, current.bits) \
                and not mode.interlaced:
            found.setdefault(mode.hz, mode)
    return found


def choose_mode(fps, modes, current, policy='same', vfr=False):
    """The display mode for a video of `fps` frames per second, or None (leave the
    display alone): policy off, VFR, unknown fps or above 121, or no mode fits.
    May return a mode with current's rate (nothing to switch)."""
    if policy not in ('same', 'multiple') or vfr or current is None:
        return None
    nominal = snap_fps(fps)
    if nominal is None:
        return None
    available = usable_modes(modes, current)
    if not available:
        return None
    for hz in candidates(nominal, policy, max(available)):
        if hz in available:
            return available[hz]
    return None


FRACTIONAL = {23: '23.976', 29: '29.97', 47: '47.952', 59: '59.94', 71: '71.928', 95: '95.904', 119: '119.88',
              143: '143.856', 239: '239.76'}


def hz_rate(hz):
    """The rate Windows' integer `hz` stands for: 119 → 119.88."""
    return float(FRACTIONAL.get(int(hz), hz))


def whole_rate(mode):
    """`mode`'s whole rate (Windows' integer), or None where Windows gives none: 0 and 1 stand for "the
    hardware's default rate", not a rate (the renderer's window_rate, Auto and Match read them so)."""
    return mode.hz if mode is not None and mode.hz > 1 else None


def highest_mode(modes, current, refused=()):
    """The usable mode (usable_modes) with the highest rate, leaving out the rates in `refused`; None
    when there is none (Motion's Partial and Smooth take the display there)."""
    if current is None:
        return None
    available = usable_modes(modes, current)
    rates = [hz for hz in available if hz not in refused]
    return available[max(rates)] if rates else None


def whole_multiple(rate, fps):
    """Whether a display at `rate` shows every frame of `fps` for the same number of refreshes."""
    ratio = rate / fps if fps else 0.0
    return ratio >= 1 - CADENCE_TOLERANCE and abs(ratio - round(ratio)) <= CADENCE_TOLERANCE


def multiple_mode(fps, modes, current, refused=()):
    """A mode at a whole multiple of `fps` (Motion's Remove judder): the current one where it is
    one, else the highest, an exact multiple before a near one (119.88 Hz before 120 Hz for 23.976p);
    None where the display has none, the rate is unknown or `current` is."""
    if current is None or not fps:
        return None
    available = usable_modes(modes, current)
    if current.hz in available and whole_multiple(hz_rate(current.hz), fps):
        return available[current.hz]
    rates = [hz for hz in available if hz not in refused and whole_multiple(hz_rate(hz), fps)]

    def exact(hz):
        ratio = hz_rate(hz) / fps
        return abs(ratio - round(ratio)) < 0.001
    return available[max(rates, key=lambda hz: (exact(hz), hz))] if rates else None


def rate_label(hz, exact=None):
    """'23.976 Hz' for Windows' 23; `exact` (the CCD rate) wins when known."""
    if exact:
        text = f'{exact:.3f}'.rstrip('0').rstrip('.')
    else:
        text = FRACTIONAL.get(int(hz), str(int(hz)))
    return f'{text} Hz'


# --- Win32 ---------------------------------------------------------------------------------------

if sys.platform == 'win32':
    import ctypes
    from ctypes import wintypes

    class DEVMODEW(ctypes.Structure):
        # The display variant of DEVMODEW (wingdi.h); 220 bytes.
        _fields_ = [('dmDeviceName', wintypes.WCHAR * 32), ('dmSpecVersion', wintypes.WORD),
                    ('dmDriverVersion', wintypes.WORD), ('dmSize', wintypes.WORD), ('dmDriverExtra', wintypes.WORD),
                    ('dmFields', wintypes.DWORD), ('dmPositionX', wintypes.LONG), ('dmPositionY', wintypes.LONG),
                    ('dmDisplayOrientation', wintypes.DWORD), ('dmDisplayFixedOutput', wintypes.DWORD),
                    ('dmColor', ctypes.c_short), ('dmDuplex', ctypes.c_short), ('dmYResolution', ctypes.c_short),
                    ('dmTTOption', ctypes.c_short), ('dmCollate', ctypes.c_short),
                    ('dmFormName', wintypes.WCHAR * 32), ('dmLogPixels', wintypes.WORD),
                    ('dmBitsPerPel', wintypes.DWORD), ('dmPelsWidth', wintypes.DWORD),
                    ('dmPelsHeight', wintypes.DWORD), ('dmDisplayFlags', wintypes.DWORD),
                    ('dmDisplayFrequency', wintypes.DWORD), ('dmICMMethod', wintypes.DWORD),
                    ('dmICMIntent', wintypes.DWORD), ('dmMediaType', wintypes.DWORD),
                    ('dmDitherType', wintypes.DWORD), ('dmReserved1', wintypes.DWORD),
                    ('dmReserved2', wintypes.DWORD), ('dmPanningWidth', wintypes.DWORD),
                    ('dmPanningHeight', wintypes.DWORD)]

    ENUM_CURRENT_SETTINGS = 0xFFFFFFFF
    DM_INTERLACED = 0x2
    DM_BITSPERPEL, DM_PELSWIDTH, DM_PELSHEIGHT, DM_DISPLAYFREQUENCY = 0x40000, 0x80000, 0x100000, 0x400000
    CDS_FULLSCREEN, CDS_TEST = 0x4, 0x2
    DISP_CHANGE_SUCCESSFUL = 0
    MODE_IDX_INVALID = 0xFFFFFFFF

    def _user32():
        user32 = ctypes.WinDLL('user32')
        user32.EnumDisplaySettingsExW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(DEVMODEW),
                                                   wintypes.DWORD]
        user32.EnumDisplaySettingsExW.restype = wintypes.BOOL
        user32.ChangeDisplaySettingsExW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(DEVMODEW), wintypes.HWND,
                                                     wintypes.DWORD, ctypes.c_void_p]
        user32.ChangeDisplaySettingsExW.restype = ctypes.c_long
        return user32

    def _devmode():
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(DEVMODEW)
        return dm

    def _mode(dm):
        return Mode(int(dm.dmPelsWidth), int(dm.dmPelsHeight), int(dm.dmBitsPerPel), int(dm.dmDisplayFrequency),
                    bool(dm.dmDisplayFlags & DM_INTERLACED))


def window_device(hwnd):
    """GDI name (\\\\.\\DISPLAY1) of the monitor showing the window (the nearest
    one when off-screen; the primary for 0), or ''. Read-only."""
    if sys.platform != 'win32':
        return ''
    from . import display_probe
    try:
        monitor = display_probe._monitor(int(hwnd) if hwnd else None)
        return display_probe._device_name(monitor) if monitor else ''
    except Exception:
        return ''


def window_rate(api, hwnd):
    """The refresh rate of the monitor showing window `hwnd` now, through `api` (a ModeApi): the exact
    (QueryDisplayConfig) rate, else the one Windows' whole rate stands for (119 → 119.88); None when
    neither can be read. Read-only."""
    if api is None:
        return None
    try:
        device = api.device_for_window(hwnd)
        exact = api.exact_rate(device) if device else None
        if exact and exact > 0:
            return float(exact)
        mode = api.current(device) if device else None
    except Exception:
        return None
    hz = whole_rate(mode)
    return hz_rate(hz) if hz else None


class ModeApi:
    """The real display-mode API. Read-only except switch() and restore().
    Tests replace local_refresh.SYSTEM with a fake, and conftest makes this
    class's switch()/restore() raise unless LUXACRIS_REFRESH_TESTS=1; a real switch
    only happens in the player, scripts/probe_refresh_rate.py and the opt-in test."""

    def device_for_window(self, hwnd):
        return window_device(hwnd)

    def modes(self, device):
        user32, found, index = _user32(), [], 0
        dm = _devmode()
        while index < 4096 and user32.EnumDisplaySettingsExW(device, index, ctypes.byref(dm), 0):
            found.append(_mode(dm))
            index += 1
            dm = _devmode()
        return found

    def current(self, device):
        dm = _devmode()
        if not _user32().EnumDisplaySettingsExW(device, ENUM_CURRENT_SETTINGS, ctypes.byref(dm), 0):
            return None
        return _mode(dm)

    def exact_rate(self, device):
        """The active path's vSync rate (e.g. 23.976023...), or None."""
        from . import display_probe as probe
        user32 = ctypes.WinDLL('user32')
        paths, modes = ctypes.c_uint32(), ctypes.c_uint32()
        if user32.GetDisplayConfigBufferSizes(2, ctypes.byref(paths), ctypes.byref(modes)):  # QDC_ONLY_ACTIVE_PATHS
            return None
        path_array = (probe.PATH_INFO * paths.value)()
        mode_array = (probe.MODE_INFO * modes.value)()
        if user32.QueryDisplayConfig(2, ctypes.byref(paths), path_array, ctypes.byref(modes), mode_array, None):
            return None
        for path in path_array[:paths.value]:
            name = probe.SOURCE_NAME()
            name.header = probe.HEADER(1, ctypes.sizeof(name), path.sourceInfo.adapterId, path.sourceInfo.id)
            if user32.DisplayConfigGetDeviceInfo(ctypes.byref(name)) or name.viewGdiDeviceName != device:
                continue
            index = path.targetInfo.modeInfoIdx
            if index != MODE_IDX_INVALID and index < modes.value and mode_array[index].infoType == 2:
                # DISPLAYCONFIG_TARGET_MODE: pixelRate (8), hSyncFreq (8), vSyncFreq num/den.
                num, den = (int.from_bytes(bytes(mode_array[index].data[o:o + 4]), 'little') for o in (16, 20))
                if num and den:
                    return num / den
            target = path.targetInfo
            return target.refreshNum / target.refreshDen if target.refreshNum and target.refreshDen else None
        return None

    def switch(self, device, mode):
        """CDS_TEST, then a temporary CDS_FULLSCREEN change (never saved). True on success."""
        user32 = _user32()
        dm = _devmode()
        dm.dmPelsWidth, dm.dmPelsHeight, dm.dmBitsPerPel = mode.width, mode.height, mode.bits
        dm.dmDisplayFrequency = mode.hz
        dm.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT | DM_BITSPERPEL | DM_DISPLAYFREQUENCY
        if user32.ChangeDisplaySettingsExW(device, ctypes.byref(dm), None, CDS_TEST, None) != DISP_CHANGE_SUCCESSFUL:
            return False
        return user32.ChangeDisplaySettingsExW(device, ctypes.byref(dm), None, CDS_FULLSCREEN,
                                               None) == DISP_CHANGE_SUCCESSFUL

    def restore(self, device):
        """Back to the registry (desktop) mode of `device`. True on success."""
        return _user32().ChangeDisplaySettingsExW(device, None, None, 0, None) == DISP_CHANGE_SUCCESSFUL


# --- marker --------------------------------------------------------------------------------------

def process_started(pid):
    """Creation time (FILETIME, 100 ns since 1601 UTC) of a running process, or
    None when no such process runs. With the pid it identifies a process even
    after its pid is reused (the C# launcher compares the same value)."""
    if sys.platform != 'win32' or not pid:
        return None
    kernel32 = ctypes.WinDLL('kernel32')
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, int(pid))       # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


def process_name(pid):
    """Executable file name of a running process (e.g. 'luxacris-core.exe'), or None."""
    if sys.platform != 'win32' or not pid:
        return None
    kernel32 = ctypes.WinDLL('kernel32')
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, int(pid))       # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        return os.path.basename(buffer.value)
    finally:
        kernel32.CloseHandle(handle)


def marker_path(default):
    """LUXACRIS_DISPLAY_MARKER overrides where the marker lives (tests; the C#
    launcher honours the same variable), else `default`."""
    override = os.environ.get('LUXACRIS_DISPLAY_MARKER')
    return Path(override) if override else Path(default)


def write_marker(path, device, original, pid=None, started=None, extra=None):
    """Record a switch before making it (atomic). ASCII JSON: the launcher reads
    `device`, `pid` and `started` with a regular expression (and `written`, `session` for
    HDR). ``extra``: more fields (local_hdr's logon session)."""
    pid = os.getpid() if pid is None else pid
    data = {'device': device, 'pid': pid, 'started': process_started(pid) if started is None else started,
            'original': asdict(original) if original is not None else None, 'written': round(time.time(), 3),
            'exe': process_name(pid) or os.path.basename(sys.executable), **(extra or {})}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_file.write_text(path, json.dumps(data), encoding='ascii')
    return data


def read_marker(path):
    """The marker's dict, or None when missing or unreadable."""
    try:
        data = json.loads(Path(path).read_text(encoding='ascii'))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get('device'), str) or not data['device']:
        return None
    return data


def clear_marker(path):
    try:
        Path(path).unlink()
    except FileNotFoundError:
        pass


def owner_running(marker, started=process_started, name=process_name):
    """True while the process that wrote the marker still runs: same pid and
    start time. Without a recorded start time, a process with that pid counts
    only if it is the same program (otherwise the pid was reused: stale)."""
    pid = marker.get('pid')
    if not isinstance(pid, int) or isinstance(pid, bool):
        return False
    now = started(pid)
    if now is None:
        return False
    if marker.get('started') is not None:
        return marker['started'] == now
    expected = marker.get('exe') or os.path.basename(sys.executable)
    running = name(pid)
    return running is not None and running.casefold() == str(expected).casefold()


def restore_stale(path, api, started=process_started, name=process_name):
    """Undo a switch whose player died without restoring (crash, kill). Returns
    the device restored, or None: no marker, its player still runs, or the
    restore failed (then the marker stays for the launcher or the next start)."""
    marker = read_marker(path)
    if marker is None:
        if Path(path).exists():
            clear_marker(path)          # unreadable: nothing to restore from
        return None
    if owner_running(marker, started, name):
        return None
    try:
        ok = bool(api.restore(marker['device']))
    except Exception:
        ok = False
    if not ok:
        return None
    clear_marker(path)
    return marker['device']
