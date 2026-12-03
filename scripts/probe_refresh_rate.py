# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Manual probe for refresh-rate matching (design 9.4).

THIS CHANGES THE DISPLAY MODE when given --rate, and shows a full-screen
window. It refuses to run unless LUXACRIS_REFRESH_PROBE=1.

This probe goes full screen (showFullScreen) and changes the display mode on
purpose; every other probe and test stays off-screen and leaves the display
alone (docs/dev/testing.md).

    set LUXACRIS_REFRESH_PROBE=1
    .venv\\Scripts\\python.exe scripts\\probe_refresh_rate.py                 (list modes only)
    .venv\\Scripts\\python.exe scripts\\probe_refresh_rate.py --rate 24 --seconds 8
    .venv\\Scripts\\python.exe scripts\\probe_refresh_rate.py --rate 23 --leave   (simulate a crash)

What it settles:
- the modes Windows offers (EnumDisplaySettingsExW) and the exact rate of the
  active path (QueryDisplayConfig): 23 Hz is 23.976 on most TVs, 24 is 24.000;
- `display-fps` of an mpv embedded (--wid) in a full-screen Qt window, before
  the switch, after it, with `display-fps-override` set, and after restoring:
  whether the embedded child follows WM_DISPLAYCHANGE by itself;
- whether Windows HDR is still on after the switch (display_probe);
- the restore paths: --leave switches, writes the marker and exits without
  restoring, as a crash would. Then start and close LuxAcris (the launcher
  restores after its core exits; a dev start restores a stale marker at
  startup), or run this probe again with --restore-stale.

Safety: the restore marker (the player's own, %LOCALAPPDATA%\\LuxAcris\\Local\\
display-restore.json) is written before the switch, and the switch is a
CDS_FULLSCREEN one (never saved to the registry). The mode is restored in
`finally`, so also on Ctrl+C. If the console window is closed instead, the
marker stays and the next player start (or --restore-stale) restores it.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from luxacris import display_probe, local_refresh  # noqa: E402
from luxacris.config import executable  # noqa: E402
from luxacris.display_mode import (ModeApi, clear_marker, rate_label, read_marker, restore_stale,  # noqa: E402
                                usable_modes, window_device, write_marker)

PIPE = r'\\.\pipe\luxacris-refresh-probe-' + str(os.getpid())
CLIP = 'av://lavfi:testsrc2=size=1280x720:rate=24000/1001'


class EmbeddedMpv:
    """mpv in a full-screen Qt window on the probed display, read over IPC."""

    def __init__(self, device):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QWidget
        self.app = QApplication.instance() or QApplication([])
        self.window = QWidget()
        self.window.setStyleSheet('background: black;')
        self.window.setWindowTitle('Refresh-rate probe')
        self.video = QWidget(self.window)
        self.video.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        # QScreen.name() is the monitor's friendly name: find the screen whose
        # GDI device is the probed one by placing the window on each.
        for screen in self.app.screens():
            self.window.setGeometry(screen.geometry())
            if window_device(int(self.window.winId())) == device:
                break
        self.window.showFullScreen()
        self.video.setGeometry(self.window.rect())
        self.video.show()
        self.pump(0.5)
        self.process = subprocess.Popen(
            [executable('mpv'), '--no-config', f'--wid={int(self.video.winId())}', '--ao=null', '--mute=yes',
             '--loop-file=inf', '--osd-level=0', '--vo=gpu-next', f'--input-ipc-server={PIPE}', CLIP],
            creationflags=subprocess.CREATE_NO_WINDOW, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 10
        self.pipe = None
        while self.pipe is None and time.monotonic() < deadline:
            try:
                self.pipe = open(PIPE, 'r+b', buffering=0)
            except OSError:
                self.pump(0.1)
        if self.pipe is None:
            self.process.kill()             # it would loop on (--loop-file=inf) after the probe has gone
            self.process.wait()
            self.window.close()
            raise RuntimeError('mpv did not start')
        self.pump(2.0)       # a few hundred frames, so the estimate settles

    def pump(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.02)

    def command(self, *args):
        self.pipe.write((json.dumps({'command': list(args)}) + '\n').encode())
        while True:
            line = b''
            while not line.endswith(b'\n'):
                chunk = self.pipe.read(1)
                if not chunk:
                    return None
                line += chunk
            message = json.loads(line)
            if 'event' not in message:
                return message.get('data') if message.get('error') == 'success' else None

    def report(self):
        return {name: self.command('get_property', name)
                for name in ('display-fps', 'estimated-display-fps', 'display-fps-override', 'container-fps')}

    def close(self):
        try:
            self.command('quit')
            self.process.wait(5)
        except Exception:
            self.process.kill()
        self.window.close()
        self.pump(0.2)


def hdr_state(device):
    """Windows HDR on `device` (display_probe at its desktop origin, physical pixels)."""
    import ctypes
    from luxacris import display_mode
    dm = display_mode._devmode()
    point = None
    if display_mode._user32().EnumDisplaySettingsExW(device, display_mode.ENUM_CURRENT_SETTINGS,
                                                     ctypes.byref(dm), 0):
        point = (dm.dmPositionX + 1, dm.dmPositionY + 1)
    info = display_probe.display_info(point)
    return None if info is None else info.hdr_enabled


def show(label, api, device, player):
    mode = api.current(device)
    exact = api.exact_rate(device)
    print(f'[{label}] mode {mode.label() if mode else "?"} · exact {exact} Hz · HDR {hdr_state(device)}')
    if player is not None:
        print(f'[{label}] mpv {player.report()}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--display', help=r'GDI device name, e.g. \\.\DISPLAY1 (default: primary)')
    parser.add_argument('--rate', type=int, help="switch to this integer rate (Windows' 23 = 23.976 Hz)")
    parser.add_argument('--seconds', type=float, default=6.0, help='stay switched this long')
    parser.add_argument('--no-window', action='store_true', help='no full-screen mpv (just switch)')
    parser.add_argument('--leave', action='store_true', help='exit switched, as a crash would (marker kept)')
    parser.add_argument('--restore-stale', action='store_true', help='restore a marker left behind, then exit')
    args = parser.parse_args(argv)
    if os.environ.get('LUXACRIS_REFRESH_PROBE') != '1':
        print('Refusing: this probe changes the display mode. Set LUXACRIS_REFRESH_PROBE=1 to run it.')
        return 2
    api = ModeApi()
    marker = local_refresh.MARKER
    if args.restore_stale:
        print('marker:', read_marker(marker))
        print('restored:', restore_stale(marker, api))
        return 0
    device = args.display or api.device_for_window(0)
    current = api.current(device)
    print(f'{device}: {current.label()} · exact {api.exact_rate(device)} Hz · HDR {hdr_state(device)}')
    usable = usable_modes(api.modes(device), current)
    print('rates at this size:', ', '.join(rate_label(hz) for hz in sorted(usable)))
    if args.rate is None:
        return 0
    if args.rate not in usable:
        print(f'{args.rate} Hz is not offered at {current.width}×{current.height}')
        return 1
    existing = read_marker(marker)
    if existing is not None:
        print('A restore marker already exists (another switch is active or stale):', existing)
        return 1
    player = None if args.no_window else EmbeddedMpv(device)
    switched = False
    try:
        show('before', api, device, player)
        write_marker(marker, device, current)           # first: a crash must find it
        switched = api.switch(device, usable[args.rate])
        print('switch accepted:', switched)
        if args.leave and switched:
            print('Leaving the display switched (simulated crash). Marker:', marker, flush=True)
            os._exit(0)     # drops what is buffered
        if player is not None:
            player.pump(3.0)
        else:
            time.sleep(3.0)
        show('switched', api, device, player)
        if player is not None and switched:
            exact = api.exact_rate(device)
            player.command('set_property', 'display-fps-override', exact or float(args.rate))
            player.pump(1.0)
            show('override', api, device, player)
        rest = max(0.0, args.seconds - 4.0)
        if player is not None:
            player.pump(rest)
        else:
            time.sleep(rest)
    finally:
        if switched:
            # Same rule as the player: reset to the registry (the user's) mode, and
            # only while the display still runs ours; never switch back by hand.
            now = api.current(device)
            if now is not None and now != usable[args.rate]:
                print('the mode was changed meanwhile (', now, '): left alone')
                ok = True
            else:
                ok = api.restore(device)
            print('restored:', ok)
        if not switched or ok:
            clear_marker(marker)
        if player is not None:
            try:                            # a dead mpv must not hide the restore's result
                player.command('set_property', 'display-fps-override', 0)
                player.pump(2.0)
                show('restored', api, device, player)
            except (OSError, ValueError) as e:
                print('mpv did not answer after the restore:', repr(e))
            finally:
                player.close()
        else:
            show('restored', api, device, None)
    return 0


if __name__ == '__main__':
    sys.exit(main())
