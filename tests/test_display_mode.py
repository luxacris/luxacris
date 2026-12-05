# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Refresh-rate matching: the pure mode choice, the restore marker and the
launcher's restore watchdog (design 9.2, Display). Nothing here changes the display."""
import json
import os
from pathlib import Path
import re
import sys

import pytest

from luxacris import display_mode
from luxacris.display_mode import (Mode, candidates, choose_mode, clear_marker, mode_rate, owner_running, rate_label,
                                read_marker, restore_stale, snap_fps, usable_modes, write_marker)

UHD = (3840, 2160, 32)
# A typical HDMI TV at 2160p: no 25 Hz, no 48 Hz, an interlaced 50 Hz.
TV = [Mode(*UHD, hz) for hz in (23, 24, 29, 30, 50, 59, 60, 100, 119, 120)] + [
    Mode(*UHD, 25, interlaced=True), Mode(1920, 1080, 32, 25), Mode(3840, 2160, 16, 25),
    Mode(1920, 1080, 32, 48)]
DESKTOP = Mode(*UHD, 60)


@pytest.mark.parametrize('fps, policy, hz', [
    (24000 / 1001, 'same', 23), (23.976, 'same', 23), (23.976024, 'multiple', 119),
    (24.0, 'same', 24), (24.0, 'multiple', 120),
    (25.0, 'same', 50), (25.0, 'multiple', 50),         # no progressive 25 Hz at this size
    (29.97, 'same', 29), (29.97, 'multiple', 59), (30.0, 'same', 30), (30.0, 'multiple', 60),
    (50.0, 'same', 50), (59.94, 'same', 59), (59.94, 'multiple', 59), (60.0, 'same', 60),
    (100.0, 'same', 100), (100.0, 'multiple', 100), (119.88, 'same', 119), (120.0, 'same', 120),
    (120.0, 'multiple', 120),
])
def test_choose_mode_table(fps, policy, hz):
    mode = choose_mode(fps, TV, DESKTOP, policy)
    assert mode is not None and mode.hz == hz and (mode.width, mode.height, mode.bits) == UHD
    assert not mode.interlaced


def test_choose_mode_prefers_48_when_offered():
    modes = TV + [Mode(*UHD, 48), Mode(*UHD, 47)]
    assert choose_mode(24.0, modes, DESKTOP, 'multiple').hz == 48
    assert choose_mode(24.0, modes, DESKTOP, 'same').hz == 24
    assert choose_mode(23.976, modes, DESKTOP, 'multiple').hz == 47


@pytest.mark.parametrize('fps', [None, 'n/a', 0, -24, float('nan'), float('inf'), 144.0, 240.0, 61.5, 90.0,
                                 15.0, 12.5, 29.87, 23.5, 18.0])
def test_unknown_vfr_or_fast_video_keeps_the_display(fps):
    assert choose_mode(fps, TV, DESKTOP, 'same') is None
    assert choose_mode(fps, TV, DESKTOP, 'multiple') is None


def test_off_vfr_and_nothing_usable_keep_the_display():
    assert choose_mode(24.0, TV, DESKTOP, 'off') is None
    assert choose_mode(24.0, TV, DESKTOP, 'same', vfr=True) is None
    assert choose_mode(24.0, TV, None, 'same') is None
    # Only interlaced or other-size modes at the video's rate.
    assert choose_mode(25.0, [Mode(*UHD, 25, True), Mode(1920, 1080, 32, 25), DESKTOP], DESKTOP, 'same') is None
    assert choose_mode(24.0, [], DESKTOP, 'same') is None
    # 100 fps on a display without 100 Hz (or 200 Hz): no fit.
    assert choose_mode(100.0, [m for m in TV if m.hz != 100], DESKTOP, 'same') is None


def test_the_modes_motion_asks_for():
    """Partial and Smooth: the highest usable mode; Remove judder: a whole multiple of the video's rate, the
    current one where it is one, else the highest exact one (design 11.17)."""
    from luxacris.display_mode import POLICIES, highest_mode, multiple_mode, whole_multiple
    assert POLICIES == {'off': 'Off', 'same': 'On'}
    assert highest_mode(TV, DESKTOP).hz == 120 and highest_mode(TV, DESKTOP, refused={120}).hz == 119
    assert highest_mode([], DESKTOP) is None and highest_mode(TV, None) is None
    assert whole_multiple(120.0, 24.0) and whole_multiple(119.88, 24000 / 1001) and whole_multiple(120.0, 23.976)
    assert not whole_multiple(60.0, 23.976) and not whole_multiple(24.0, 25.0) and not whole_multiple(12.0, 24.0)
    assert multiple_mode(24000 / 1001, TV, DESKTOP).hz == 119          # exact before near (120)
    assert multiple_mode(24.0, TV, DESKTOP).hz == 120
    assert multiple_mode(25.0, TV, DESKTOP).hz == 100
    assert multiple_mode(30.0, TV, DESKTOP).hz == 60                   # the current rate is one already
    assert multiple_mode(24.0, TV, Mode(*UHD, 120)).hz == 120
    assert multiple_mode(24.0, [DESKTOP], DESKTOP) is None and multiple_mode(None, TV, DESKTOP) is None
    assert multiple_mode(24.0, TV, DESKTOP, refused={120, 96}).hz == 24


def test_rates_and_candidates():
    assert [mode_rate(r) for r in (24.0, 24000 / 1001, 48000 / 1001, 60000 / 1001, 5 * 24000 / 1001, 50.0)] == [
        24, 23, 47, 59, 119, 50]
    assert snap_fps(23.976) == pytest.approx(24000 / 1001) and snap_fps(24.0) == 24.0
    assert snap_fps(25.02) == 25.0 and snap_fps(25.1) is None
    assert candidates(24.0, 'same', 120) == [24, 48, 72, 96, 120]
    assert candidates(24.0, 'multiple', 120) == [48, 72, 96, 120, 24]
    assert candidates(24000 / 1001, 'multiple', 120) == [47, 71, 95, 119, 23]
    assert candidates(59.94, 'multiple', 120) == [59, 119]
    assert candidates(25.0, 'off') == []
    assert sorted(usable_modes(TV, DESKTOP)) == [23, 24, 29, 30, 50, 59, 60, 100, 119, 120]


def test_rate_labels():
    assert rate_label(23) == '23.976 Hz' and rate_label(24) == '24 Hz' and rate_label(59) == '59.94 Hz'
    assert rate_label(119) == '119.88 Hz' and rate_label(60) == '60 Hz'
    assert rate_label(24, exact=24000 / 1001) == '23.976 Hz' and rate_label(60, exact=60.0) == '60 Hz'
    assert Mode(*UHD, 23).label() == '3840×2160 · 23.976 Hz'


class RateApi:
    """What window_rate reads: the window's monitor, its exact rate and its mode."""

    def __init__(self, device=r'\\.\DISPLAY1', exact=None, hz=60, error=None):
        self.device, self.exact, self.hz, self.error = device, exact, hz, error

    def device_for_window(self, hwnd):
        if self.error == 'device':
            raise OSError('MonitorFromWindow failed')
        return self.device

    def exact_rate(self, device):
        if self.error == 'exact':
            raise OSError('QueryDisplayConfig failed')
        return self.exact

    def current(self, device):
        return Mode(*UHD, self.hz) if self.hz is not None else None


@pytest.mark.parametrize('api, rate', [
    (RateApi(exact=60000 / 1001, hz=59), 60000 / 1001),      # the exact rate first
    (RateApi(exact=None, hz=119), 119.88),                    # else the rate Windows' 119 stands for
    (RateApi(exact=0.0, hz=50), 50.0),
    (RateApi(exact=120, hz=120), 120.0),                      # a whole exact rate is a float too
    (RateApi(exact=None, hz=1), None),                        # 0 and 1: the hardware's default, no rate
    (RateApi(exact=None, hz=0), None),
    (RateApi(exact=None, hz=None), None),
    (RateApi(device='', exact=120.0), None),                  # no monitor found
    (RateApi(exact=120.0, error='device'), None),
    (RateApi(exact=120.0, error='exact'), None),
    (None, None),
])
def test_the_rate_of_the_windows_monitor(api, rate):
    got = display_mode.window_rate(api, 0)
    assert got == (pytest.approx(rate) if rate else None) and (got is None or type(got) is float)


@pytest.mark.parametrize('hz, rate', [(0, None), (1, None), (23, 23), (24, 24), (60, 60), (None, None)])
def test_windows_hardware_default_is_no_whole_rate(hz, rate):
    """Windows' 0 and 1 stand for the hardware's default rate: whole_rate gives None for both, not a falsy 0,
    as every reader takes None for no rate (Match's display notice compares the rate read with the one before:
    0 against None would be a new rate); a whole rate above 1 is itself (the control), and no mode is none."""
    got = display_mode.whole_rate(Mode(*UHD, hz) if hz is not None else None)
    assert got == rate and type(got) is type(rate)


class FakeApi:
    def __init__(self):
        self.calls = []

    def restore(self, device):
        self.calls.append(('restore', device))
        return True


def test_marker_round_trip_and_stale_restore(tmp_path):
    marker = tmp_path / 'Local' / 'display-restore.json'
    data = write_marker(marker, r'\\.\DISPLAY2', DESKTOP, pid=4242, started=99)
    text = marker.read_text(encoding='ascii')
    assert json.loads(text) == data and data['original'] == {'width': 3840, 'height': 2160, 'bits': 32, 'hz': 60,
                                                             'interlaced': False}
    assert read_marker(marker)['device'] == r'\\.\DISPLAY2'
    assert not list(marker.parent.glob('*.tmp'))
    api = FakeApi()
    # The owner still runs (same pid and start time): not ours to restore.
    assert restore_stale(marker, api, started=lambda pid: 99) is None and api.calls == [] and marker.exists()
    assert owner_running(read_marker(marker), started=lambda pid: 99)
    # Its pid now belongs to another process (other start time), or nothing runs: stale.
    assert not owner_running(read_marker(marker), started=lambda pid: 100)
    assert restore_stale(marker, api, started=lambda pid: None) == r'\\.\DISPLAY2'
    assert api.calls == [('restore', r'\\.\DISPLAY2')] and not marker.exists()
    assert restore_stale(marker, api) is None and len(api.calls) == 1
    clear_marker(marker)            # missing: fine


def test_unreadable_marker_is_dropped_without_a_restore(tmp_path):
    marker = tmp_path / 'display-restore.json'
    marker.write_text('{broken', encoding='ascii')
    api = FakeApi()
    assert read_marker(marker) is None and restore_stale(marker, api) is None
    assert api.calls == [] and not marker.exists()


@pytest.mark.skipif(sys.platform != 'win32', reason='Win32 API')
def test_win32_structures_and_this_process(tmp_path):
    import ctypes
    assert ctypes.sizeof(display_mode.DEVMODEW) == 220
    started = display_mode.process_started(os.getpid())
    assert started and display_mode.process_started(os.getpid()) == started
    assert display_mode.process_started(0) is None
    data = write_marker(tmp_path / 'marker.json', r'\\.\DISPLAY1', DESKTOP)
    assert data['pid'] == os.getpid() and data['started'] == started and owner_running(data)


@pytest.mark.skipif(sys.platform != 'win32', reason='Win32 API')
def test_display_reads_leave_the_shared_ctypes_functions_alone(monkeypatch):
    """The display modules declare argtypes on their own DLL objects: what other modules' calls through
    ctypes.windll convert does not depend on which module ran first (read-only calls only)."""
    import ctypes
    from luxacris import display_hdr, display_probe
    shared = [ctypes.windll.kernel32.OpenProcess, ctypes.windll.kernel32.CloseHandle,
              ctypes.windll.kernel32.GetTickCount64, ctypes.windll.user32.EnumDisplaySettingsExW,
              ctypes.windll.user32.ChangeDisplaySettingsExW, ctypes.windll.user32.MonitorFromWindow,
              ctypes.windll.user32.MonitorFromPoint, ctypes.windll.user32.GetMonitorInfoW,
              ctypes.windll.dxgi.CreateDXGIFactory1, ctypes.windll.mscms.ColorProfileGetDisplayDefault,
              ctypes.windll.mscms.ColorProfileGetDisplayUserScope]
    for function in shared:
        monkeypatch.setattr(function, 'restype', ctypes.c_int)
        monkeypatch.setattr(function, 'argtypes', None)
    assert display_mode.process_started(os.getpid()) and display_mode.process_name(os.getpid())
    display_mode.ModeApi().current(None)
    display_hdr.boot_time()
    display_probe._device_name(display_probe._monitor(None))
    display_probe._dxgi_outputs()
    display_probe.display_info()
    assert [(f.restype, f.argtypes) for f in shared] == [(ctypes.c_int, None)] * len(shared)


LAUNCHER = Path(__file__).parents[1] / 'scripts/app_launcher.cs'


def test_launcher_restores_the_display_after_the_core_exits():
    source = LAUNCHER.read_text(encoding='utf-8')
    main = source[source.index('private static int Main'):]
    waited = main.index('child.WaitForExit();')
    restore = main.index('RestoreDisplayMode(core);')
    # After the core exited, before the error box (a crash dialog waits for a click).
    assert waited < restore < main.index('MessageBox.Show(problem')
    assert main.index('int core = child.Id;') < waited
    assert '#if' not in main[waited:restore]
    assert restore < main.index('#if LOCAL_PLAYER', restore) < main.index('RestoreHdr(core);')
    # Windows HDR (local_hdr) right after the mode: a mode reset may change HDR by itself.
    assert restore < main.index('RestoreHdr(core);') < main.index('#endif', restore)
    body = source[source.index('private static string MarkerPath'):source.index('private static string Quote')]
    # The same marker local_refresh writes; registry mode (NULL DEVMODE), no CDS flags.
    assert 'Organization, "Local", name' in body
    assert 'MarkerPath("LUXACRIS_DISPLAY_MARKER", "display-restore.json")' in body
    assert 'StaleMarker(marker, core, false)' in body          # a mode switch does not outlive a restart
    assert 'ChangeDisplaySettingsExW(device, IntPtr.Zero, IntPtr.Zero, 0, IntPtr.Zero) == 0' in body
    assert 'return Regex.Unescape(device.Groups[1].Value);' in body
    assert body.count('File.Delete(marker)') == 2 and body.count('catch (Exception) {}') >= 2
    # Another running player's switch is left alone (pid + start time).
    assert '!= core' in body and 'StartTime.ToFileTimeUtc()' in body


def test_launcher_regexes_read_the_python_marker(tmp_path):
    """The C# expressions (verbatim strings) match what write_marker writes."""
    source = LAUNCHER.read_text(encoding='utf-8')
    patterns = [p.replace('""', '"') for p in re.findall(r'Regex\.Match\(text, @"((?:[^"]|"")*)"\)', source)]
    assert len(patterns) == 6
    marker = tmp_path / 'm.json'
    data = write_marker(marker, r'\\.\DISPLAY12', DESKTOP, pid=321, started=133000000000000000,
                        extra={'session': 8662158})
    text = marker.read_text(encoding='ascii')
    device, pid, started, exe, written, session = (re.search(p, text) for p in patterns)
    assert float(written.group(1)) == data['written']        # the boot check reads it (Windows HDR)
    assert session.group(1) == '8662158'                      # and the logon session
    # Regex.Unescape turns the JSON escapes back into the device name.
    assert re.sub(r'\\(.)', r'\1', device.group(1)) == r'\\.\DISPLAY12'
    assert pid.group(1) == '321' and started.group(1) == '133000000000000000'
    assert exe.group(1) == data['exe'] and data['exe'].lower().endswith('.exe')
    # Without a start time the launcher compares the program name instead.
    write_marker(marker, r'\\.\DISPLAY12', DESKTOP, pid=0x7FFFFFF0, started=None)
    assert re.search(patterns[2], marker.read_text(encoding='ascii')) is None


def test_launcher_honours_the_marker_override():
    source = LAUNCHER.read_text(encoding='utf-8')
    body = source[source.index('private static string MarkerPath'):source.index('private static string Quote')]
    assert 'string marker = Environment.GetEnvironmentVariable(variable);' in body
    assert 'ProcessName + ".exe"' in body and 'exe.Success' in body


def test_launcher_turns_off_windows_hdr_a_dead_core_left_on():
    """local_hdr's markers (one per display): the launcher turns Windows HDR off on that display
    (SET_HDR_STATE, then SET_ADVANCED_COLOR_STATE), only when the core that wrote it is gone and
    the marker is from this boot (HDR is kept across restarts, the user's by then)."""
    from luxacris import local_hdr
    source = LAUNCHER.read_text(encoding='utf-8')
    body = source[source.index('private static void RestoreHdr'):source.index('private static string Quote')]
    assert 'MarkerPath("LUXACRIS_HDR_MARKER", "hdr-restore.json")' in body
    assert 'Path.GetFileNameWithoutExtension(basePath) + "-*" + Path.GetExtension(basePath)' in body
    assert 'StaleMarker(marker, core, true)' in body
    assert local_hdr.MARKER.name == 'hdr-restore.json'
    assert local_hdr.marker_for(r'\\.\DISPLAY1').name == 'hdr-restore-DISPLAY1.json'
    stale = source[source.index('private static string StaleMarker'):source.index('private static void RestoreDisplayMode')]
    assert 'if (thisBoot) {' in stale and 'GetTickCount64() / 1000.0' in stale and '< boot - 5) return null;' in stale
    # Fast startup keeps the tick count: the logon session must match too (display_hdr.logon_session).
    assert 'long mine = LogonSession();' in stale and 'long.Parse(session.Groups[1].Value) != mine' in stale
    assert 'if (mine < 0 || !session.Success' in stale      # unreadable: not this session (the safe way)
    logon = source[source.index('private static long LogonSession'):source.index('private static string StaleMarker')]
    assert 'GetTokenInformation(token, 10, statistics' in logon and 'ToUInt32(statistics, 8)' in logon
    assert 'ToUInt32(statistics, 12) << 32' in logon and 'ToInt32' not in logon
    assert local_hdr.BOOT_SLACK == 5.0
    assert 'new uint[] { 16, 10 }' in body and 'Value = 0' in body and 'Value = 1' not in body
    assert 'Adapter = paths[i].TargetAdapter, Id = paths[i].TargetId' in body
    assert 'if (SetDeviceState(ref request) == 0) { File.Delete(marker); return; }' in body


def test_marker_path_override(monkeypatch, tmp_path):
    default = tmp_path / 'default.json'
    monkeypatch.delenv('LUXACRIS_DISPLAY_MARKER', raising=False)
    assert display_mode.marker_path(default) == default
    monkeypatch.setenv('LUXACRIS_DISPLAY_MARKER', str(tmp_path / 'other.json'))
    assert display_mode.marker_path(default) == tmp_path / 'other.json'


def test_tests_cannot_reach_the_real_mode_api(tmp_path):
    """conftest: the marker lives in a temp folder (for launchers started by
    tests too), and the real switch/restore raise unless LUXACRIS_REFRESH_TESTS=1."""
    from luxacris import local_refresh
    from conftest import REFRESH_TESTS
    marker = Path(os.environ['LUXACRIS_DISPLAY_MARKER'])
    assert marker == local_refresh.MARKER and str(marker).startswith(str(tmp_path.parent))
    if REFRESH_TESTS:
        pytest.skip('LUXACRIS_REFRESH_TESTS=1 allows the real API')
    with pytest.raises(AssertionError, match='LUXACRIS_REFRESH_TESTS'):
        display_mode.ModeApi().switch(r'\\.\DISPLAY1', DESKTOP)
    with pytest.raises(AssertionError, match='LUXACRIS_REFRESH_TESTS'):
        display_mode.ModeApi().restore(r'\\.\DISPLAY1')


def test_tests_never_read_the_monitors_rate():
    """conftest: the window's monitor's rate reads as unknown (player_display.follow_display_rate), in every
    tier; the opt-in test of a real change sets the real reader itself."""
    from luxacris import player_display
    from conftest import UnknownRate
    assert type(player_display.RATES) is UnknownRate
    assert display_mode.window_rate(player_display.RATES, 0) is None


class FailingApi(FakeApi):
    def __init__(self, error=False):
        super().__init__()
        self.error = error

    def restore(self, device):
        self.calls.append(('restore', device))
        if self.error:
            raise OSError('ChangeDisplaySettingsExW failed')
        return False


@pytest.mark.parametrize('error', [False, True])
def test_a_failed_stale_restore_keeps_the_marker(tmp_path, error):
    marker = tmp_path / 'display-restore.json'
    write_marker(marker, r'\\.\DISPLAY2', DESKTOP, pid=4242, started=99)
    api = FailingApi(error)
    assert restore_stale(marker, api, started=lambda pid: None) is None
    assert api.calls == [('restore', r'\\.\DISPLAY2')] and marker.exists()     # for the launcher or the next start
    assert restore_stale(marker, FakeApi(), started=lambda pid: None) == r'\\.\DISPLAY2' and not marker.exists()


def test_without_a_start_time_the_program_name_decides(tmp_path):
    marker = tmp_path / 'display-restore.json'
    data = write_marker(marker, r'\\.\DISPLAY2', DESKTOP, pid=0x7FFFFFF0, started=None)
    assert data['started'] is None and data['exe']
    alive = lambda pid: 7                                       # a process with that pid runs
    assert owner_running(data, started=alive, name=lambda pid: data['exe'].upper())
    assert not owner_running(data, started=alive, name=lambda pid: 'notepad.exe')    # pid reused: stale
    assert not owner_running(data, started=alive, name=lambda pid: None)
    assert not owner_running(data, started=lambda pid: None, name=lambda pid: data['exe'])
    api = FakeApi()
    assert restore_stale(marker, api, started=alive, name=lambda pid: data['exe']) is None and marker.exists()
    assert restore_stale(marker, api, started=alive, name=lambda pid: 'notepad.exe') == r'\\.\DISPLAY2'
    assert not marker.exists()
