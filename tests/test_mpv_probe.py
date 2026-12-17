# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""luxacris/mpv_probe.py without mpv: the command line every probe run uses (no audio output, muted,
rendering into a window that is never shown), that window's styles, and failures that must not
escape as tracebacks. The real runs are in the integration tier (test_diagnostics, test_test_pack,
test_golden_frames)."""
import ctypes
import io
import json
import os
from pathlib import Path
import re
import struct

import pytest

from luxacris import mpv_probe
# tests/golden_frames.py, imported while pytest has tests/ first on sys.path: a bare import inside a test, run
# after a test file that put scripts/ first, would load scripts/golden_frames.py under its name
import golden_frames

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='the probe renders into a Win32 window')

GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_VISIBLE, WS_POPUP = 0x10000000, 0x80000000
WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = 0x08000000, 0x80, 0x40000


def window_state(hwnd):
    user32 = ctypes.WinDLL('user32')
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    rect = (ctypes.c_long * 4)()
    user32.GetWindowRect(hwnd, rect)
    return {'visible': bool(user32.IsWindowVisible(hwnd)), 'style': user32.GetWindowLongW(hwnd, GWL_STYLE) & 0xFFFFFFFF,
            'exstyle': user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF, 'rect': tuple(rect),
            'foreground': user32.GetForegroundWindow()}


class FakeMpv:
    """subprocess.Popen in place of mpv: records the command and the window it was given, and
    writes the result file the probe's Lua script would write."""

    def __init__(self, result):
        self.result, self.calls = result, []

    def __call__(self, command, **kwargs):
        script = Path(next(a for a in command if a.startswith('--script='))[len('--script='):])
        config = json.loads(re.search(r'\[==\[(.*)\]==\]', script.read_text(encoding='utf-8'), re.S).group(1))
        hwnd = int(next(a for a in command if a.startswith('--wid='))[len('--wid='):])
        self.calls.append({'command': command, 'kwargs': kwargs, 'config': config, 'window': window_state(hwnd)})
        Path(config['out']).write_text(json.dumps(self.result), encoding='utf-8')
        self.returncode = 0
        self.stdout = io.BytesIO(b'')
        return self

    def poll(self):
        return 0

    def kill(self):
        pass

    def wait(self):
        return 0


def test_mpv_runs_muted_without_audio_output_into_a_window_that_is_never_shown(monkeypatch, tmp_path):
    before = ctypes.WinDLL('user32').GetForegroundWindow()
    fake = FakeMpv({'reason': 'end', 'current-gpu-context': 'd3d11'})
    monkeypatch.setattr(mpv_probe.subprocess, 'Popen', fake)
    result = mpv_probe.run('mpv.exe', tmp_path / 'clip.mkv', ['--vo=gpu-next', '--gpu-api=d3d11'], size=(320, 180),
                           paused=False, play=1, timeout=5, log_file=tmp_path / 'mpv.log')
    assert result['reason'] == 'end' and result['exit'] == 0
    call, = fake.calls
    command = call['command']
    for option in ('--no-config', '--load-scripts=no', '--force-render=yes', '--ao=null', '--mute=yes',
                   '--osd-level=0', '--input-default-bindings=no', f"--log-file={tmp_path / 'mpv.log'}"):
        assert option in command, option
    assert '--pause' not in command
    # the caller's options come after the probe's own, then the source, last
    assert command[-4:] == ['--vo=gpu-next', '--gpu-api=d3d11', '--', str(tmp_path / 'clip.mkv')]
    assert call['kwargs']['creationflags'] & getattr(mpv_probe.subprocess, 'CREATE_NO_WINDOW', 0x08000000)
    assert call['kwargs']['stdin'] == mpv_probe.subprocess.DEVNULL
    assert call['config']['paused'] is False and call['config']['play'] == 1.0
    window = call['window']
    assert not window['visible'] and not window['style'] & WS_VISIBLE and window['style'] & WS_POPUP
    assert window['exstyle'] & WS_EX_NOACTIVATE and window['exstyle'] & WS_EX_TOOLWINDOW
    assert not window['exstyle'] & WS_EX_APPWINDOW
    assert window['rect'][2] < 0 and window['rect'][3] < 0      # off every display (-10000, -10000; DPI-scaled here)
    assert window['foreground'] == before


def test_a_paused_run_asks_mpv_to_pause_and_names_the_wanted_passes(monkeypatch, tmp_path):
    fake = FakeMpv({'reason': 'passes', 'passes-seen': True})
    monkeypatch.setattr(mpv_probe.subprocess, 'Popen', fake)
    mpv_probe.run('mpv.exe', tmp_path / 'a.y4m', passes=('RCA',), shot=tmp_path / 's.png', paused=True)
    call, = fake.calls
    assert '--pause' in call['command'] and not any(a.startswith('--log-file') for a in call['command'])
    assert call['config']['passes'] == ['RCA'] and call['config']['shot'] == str(tmp_path / 's.png')


def test_mpv_that_cannot_start_is_a_result_not_a_traceback(monkeypatch, tmp_path):
    def missing(command, **kwargs):
        raise FileNotFoundError(2, 'The system cannot find the file specified', command[0])
    monkeypatch.setattr(mpv_probe.subprocess, 'Popen', missing)
    result = mpv_probe.run('missing-mpv.exe', tmp_path / 'clip.mkv')
    assert result['reason'] == 'failed' and 'cannot find the file' in result['failed']
    assert result['output'] == [f"failed: {result['failed']}"]


def test_a_window_that_cannot_be_made_is_a_result_too(monkeypatch, tmp_path):
    def broken(self):
        raise OSError('CreateWindowExW failed (1400)')
    monkeypatch.setattr(mpv_probe.HiddenWindow, '__enter__', broken)
    result = mpv_probe.run('mpv.exe', tmp_path / 'clip.mkv')
    assert result == {'reason': 'failed', 'failed': 'CreateWindowExW failed (1400)', 'exit': None,
                      'output': ['failed: CreateWindowExW failed (1400)']}


def test_the_playback_check_and_the_test_pack_report_it(monkeypatch, tmp_path):
    from luxacris import diagnostics, test_pack
    failed = {'reason': 'failed', 'failed': 'CreateWindowExW failed (1400)', 'exit': None,
              'output': ['failed: CreateWindowExW failed (1400)']}
    monkeypatch.setattr(mpv_probe, 'run', lambda *a, **k: dict(failed))
    monkeypatch.setattr(diagnostics, 'make_check_clip', lambda mpv, path: '')
    check = diagnostics.playback_check('mpv.exe', ['--vo=gpu-next'])
    assert diagnostics.check_lines(check) == ['failed: failed: CreateWindowExW failed (1400)']
    row = test_pack.decode_run('mpv.exe', 'd3d11', 'no', tmp_path / 'h264.mkv', tmp_path, tmp_path)
    assert test_pack.stopped(row) == ' · stopped: failed (CreateWindowExW failed (1400))'


def test_the_probe_leaves_the_displays_sleep_to_windows():
    """mpv keeps the display awake while it plays (stop-screensaver): not for a window nobody sees. The
    caller's options come after the probe's own."""
    line = mpv_probe.command_line('mpv.exe', 'clip.mkv', ['--end=1'], 'probe.lua', 77, False, None)
    assert '--stop-screensaver=no' in line and line.index('--stop-screensaver=no') < line.index('--end=1')
    assert line[-2:] == ['--', 'clip.mkv'] and '--wid=77' in line


def test_a_cancelled_run_kills_mpv_and_says_so(monkeypatch, tmp_path):
    """run(cancel=event): once the event is set mpv is killed, whatever it was doing, and the result's
    reason is 'cancelled' (not the timeout's 'no result'); an event never set changes nothing."""
    import threading

    class Hangs(FakeMpv):
        killed = 0

        def __call__(self, command, **kwargs):
            super().__call__(command, **kwargs)
            self.returncode = None
            return self

        def poll(self):
            return self.returncode

        def kill(self):
            Hangs.killed += 1
            self.returncode = 1

    cancel = threading.Event()
    fake = Hangs({'reason': 'end'})
    monkeypatch.setattr(mpv_probe.subprocess, 'Popen', fake)
    threading.Timer(0.2, cancel.set).start()
    result = mpv_probe.run('mpv.exe', tmp_path / 'clip.mkv', timeout=30, cancel=cancel)
    assert result['reason'] == 'cancelled' and result['exit'] == 1 and Hangs.killed == 1
    # not set: the run ends as without it
    monkeypatch.setattr(mpv_probe.subprocess, 'Popen', FakeMpv({'reason': 'end'}))
    assert mpv_probe.run('mpv.exe', tmp_path / 'clip.mkv', cancel=threading.Event())['reason'] == 'end'


def test_the_device_mpv_rendered_on_comes_from_its_log():
    vulkan = '\n'.join(['[   0.159][v][vo/gpu-next/libplacebo] Vulkan device properties:',
                        '[   0.159][v][vo/gpu-next/libplacebo]     Device Name: Example GPU',
                        '[   0.160][v][vo/gpu-next/libplacebo]     Driver version: 1a2b3c',
                        '[   0.160][v][vo/gpu-next/libplacebo]     Driver info: 1.0.0 (example)',
                        '[   0.160][d][vo/gpu-next/libplacebo] Queue families supported by device:',
                        '[   0.160][v][vo/gpu-next/libplacebo]     Device Name: another'])
    assert mpv_probe.rendering_device(vulkan) == {'name': 'Example GPU', 'driver': '1a2b3c · 1.0.0 (example)'}
    d3d11 = '\n'.join(['[   0.108][v][vo/gpu-next/libplacebo] Direct3D 11 device properties:',
                       '[   0.108][v][vo/gpu-next/libplacebo]     Device Name: Example GPU',
                       '[   0.109][v][vo/gpu-next/libplacebo]     Driver version: 1.0.0.1'])
    assert mpv_probe.rendering_device(d3d11) == {'name': 'Example GPU', 'driver': '1.0.0.1'}
    assert mpv_probe.rendering_device('[cplayer] nothing') is None
    # the device's ID is read apart (golden_frames keeps the name and driver as they are)
    with_id = vulkan.replace('Driver version', 'Device ID: 10DE:2786\n[   0.160][v][vo/gpu-next/libplacebo]     '
                                               'Driver version', 1)
    assert mpv_probe.device_id(with_id) == '10de:2786' and mpv_probe.device_id(vulkan) == ''
    assert mpv_probe.device_id(d3d11) == '' and mpv_probe.device_id('') == '' and mpv_probe.device_id(None) == ''
    late = vulkan + '\n[   0.170][v][vo/gpu-next/libplacebo]     Device ID: 1002:7550'     # another device's, later
    assert mpv_probe.device_id(late) == ''
    assert mpv_probe.rendering_device(with_id) == {'name': 'Example GPU', 'driver': '1a2b3c · 1.0.0 (example)'}


def test_a_paused_run_carries_its_frame_steps_and_settle_time(monkeypatch, tmp_path):
    fake = FakeMpv({'reason': 'passes', 'passes-seen': True})
    monkeypatch.setattr(mpv_probe.subprocess, 'Popen', fake)
    mpv_probe.run('mpv.exe', tmp_path / 'a.y4m', paused=True)
    mpv_probe.run('mpv.exe', tmp_path / 'a.y4m', paused=True, steps=3, settle=0.05)
    assert [(c['config']['steps'], c['config']['settle']) for c in fake.calls] == [(0, 0.3), (3, 0.05)]


def test_several_shots_are_saved_one_after_another_beside_the_first(monkeypatch, tmp_path):
    fake = FakeMpv({'reason': 'passes', 'passes-seen': True})
    monkeypatch.setattr(mpv_probe.subprocess, 'Popen', fake)
    mpv_probe.run('mpv.exe', tmp_path / 'a.y4m', shot=tmp_path / 's.png')
    mpv_probe.run('mpv.exe', tmp_path / 'a.y4m', shot=tmp_path / 's.png', shots=3)
    assert [c['config']['shots'] for c in fake.calls] == [1, 3]
    more = fake.calls[1]['config']['more']
    assert [Path(more + f'{i}.png') for i in (2, 3)] == mpv_probe.shot_paths(tmp_path / 's.png', 3)[1:]
    assert mpv_probe.shot_paths(tmp_path / 's.png') == [tmp_path / 's.png']
    assert "for i = 2, cfg.shots do" in mpv_probe.SCRIPT and "r['shots-saved'] = saved" in mpv_probe.SCRIPT


def test_the_screenshot_mode_reaches_both_forms_of_the_scripts_shot(monkeypatch, tmp_path):
    """The window's picture by default, the video's when asked: the run's mode goes to the script, whose shots
    with and without options of their own both take it."""
    fake = FakeMpv({'reason': 'passes', 'passes-seen': True})
    monkeypatch.setattr(mpv_probe.subprocess, 'Popen', fake)
    mpv_probe.run('mpv.exe', tmp_path / 'a.y4m', shot=tmp_path / 's.png')
    mpv_probe.run('mpv.exe', tmp_path / 'a.y4m', shot=tmp_path / 's.png', mode='video')
    assert [c['config']['mode'] for c in fake.calls] == ['window', 'video']
    assert "flags = cfg.mode," in mpv_probe.SCRIPT and "path, cfg.mode)" in mpv_probe.SCRIPT


@pytest.mark.integration
def test_the_screenshot_mode_saves_the_windows_picture_or_the_videos(tmp_path):
    """The real script on our mpv (gpu-next): a 64x36 clip in a 320x180 window saves the window's picture at the
    window's size by default and the video's at its own size with mode='video', also with render options of its
    own (mpv 0023 takes them in either mode)."""
    clip = tmp_path / 'small.y4m'
    golden_frames.write_y4m(clip, golden_frames.scene(64, 36, 235), frames=6)
    sizes = {}
    for name, kw in (('window', {}), ('video', {'mode': 'video'}),
                     ('video-own', {'mode': 'video', 'shot_options': {'target-prim': 'bt.709'}})):
        shot = tmp_path / f'{name}.png'
        result = mpv_probe.run(golden_frames.mpv_exe(), clip, ['--vo=gpu-next'], size=(320, 180), shot=shot,
                               timeout=30, **kw)
        assert result.get('shot'), (name, result.get('shot-error'))
        sizes[name] = struct.unpack('>II', shot.read_bytes()[16:24])
    assert sizes == {'window': (320, 180), 'video': (64, 36), 'video-own': (64, 36)}


@pytest.mark.integration
def test_the_steps_move_the_paused_picture_that_many_frames_on(tmp_path):
    """The real script, without a GPU (`--vo=null`): a paused run stays on the first frame; with `steps`
    it is that many frames on when it finishes, each frame given `settle` seconds."""
    clip = tmp_path / 'six.y4m'
    golden_frames.write_y4m(clip, golden_frames.scene(64, 36, 235), frames=6)
    props = ('estimated-frame-number', 'time-pos')
    still = mpv_probe.run(golden_frames.mpv_exe(), clip, ['--vo=null'], size=(64, 36), paused=True, properties=props, timeout=30)
    moved = mpv_probe.run(golden_frames.mpv_exe(), clip, ['--vo=null'], size=(64, 36), paused=True, properties=props, timeout=30,
                          steps=3, settle=0.2)
    assert (still['reason'], moved['reason']) == ('passes', 'passes'), (still, moved)
    assert (still['estimated-frame-number'], moved['estimated-frame-number']) == (0, 3)
    assert moved['elapsed'] - still['elapsed'] >= 3 * 0.2
