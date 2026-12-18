# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Run mpv once in a window that is never shown, and read what it did.

Used by `python -m luxacris.diagnostics` (the render check), the test pack (`luxacris.test_pack`) and
the golden-frame tests (`tests/golden_frames.py`). mpv renders into a native window created
off every display (-10000, -10000), never shown, WS_EX_NOACTIVATE: nothing appears and nothing
takes the foreground (docs/dev/testing.md). `--force-render=yes` makes mpv render all the same,
there is no audio output at all (`--ao=null`), and the display's sleep is left to Windows
(`--stop-screensaver=no`: nothing is watched).

A small Lua script (`SCRIPT`) does the timing inside mpv, so no IPC is needed:
- paused (golden frames): wait until libplacebo's passes (`vo-passes`) name every wanted pass,
  step `steps` frames forward (`frame-step`, each shown and given `settle` seconds) and then save
  a picture (`screenshot-to-file` in the run's `mode`: the window's picture by default, or the video's at its
  own size; `shots` of them in a row, each a render of its own);
- playing (the test pack): play for `play` seconds or to the end (`--keep-open`), then save the
  last picture;
and in both cases write mpv's properties (`PROPERTIES`, `vo-passes`) as JSON and quit.

The window's size is in physical pixels: it is created by a per-monitor DPI-aware thread.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

PROPERTIES = ('current-vo', 'current-gpu-context', 'hwdec', 'hwdec-current', 'video-codec', 'video-format',
              'video-params', 'video-out-params', 'video-target-params', 'osd-dimensions', 'container-fps',
              'estimated-vf-fps', 'display-fps', 'frame-drop-count', 'decoder-frame-drop-count',
              'vo-delayed-frame-count', 'mistimed-frame-count', 'time-pos', 'glsl-shaders')

SCRIPT = r'''local utils = require 'mp.utils'
local cfg = utils.parse_json([==[@CONFIG@]==])
local done = false
local started = mp.get_time()
local first_frame = nil

local function descs()
  local out = {}
  local vp = mp.get_property_native('vo-passes') or {}
  -- a paused frame's OUTPUT hooks run in the redraw from the frame cache, not in the fresh render
  for _, p in ipairs(vp.fresh or {}) do out[#out + 1] = p.desc or '' end
  for _, p in ipairs(vp.redraw or {}) do out[#out + 1] = p.desc or '' end
  return out
end

local function seen(list)
  for _, want in ipairs(cfg.passes) do
    local ok = false
    for _, d in ipairs(list) do
      if d:find(want, 1, true) then ok = true end
    end
    if not ok then return false end
  end
  return true
end

-- a picture in the screenshot mode `cfg.mode`, rendered with `options` of its own where given
local function shoot(path, options)
  if options then
    local _, err = mp.command_native({name = 'screenshot-to-file', filename = path, flags = cfg.mode,
                                      options = options})
    return err == nil, err
  end
  return mp.commandv('screenshot-to-file', path, cfg.mode)
end

local function finish(reason)
  if done then return end
  done = true
  local r = {reason = reason, elapsed = mp.get_time() - started, ['first-frame'] = first_frame}
  for _, name in ipairs(cfg.properties) do r[name] = mp.get_property_native(name) end
  r['vo-passes'] = mp.get_property_native('vo-passes')
  r['passes-seen'] = seen(descs())
  if cfg.shot ~= '' and reason ~= 'timeout' and reason ~= 'error' then
    local ok, err = shoot(cfg.shot, cfg.options)
    r.shot = ok and true or false
    r['shot-error'] = err
    local saved, errors = ok and 1 or 0, {}
    for i = 2, cfg.shots do
      local more_ok, more_err = shoot(cfg.more .. i .. '.png')
      if more_ok then saved = saved + 1 else errors[#errors + 1] = tostring(more_err) end
    end
    r['shots-saved'] = saved
    if #errors > 0 then r['shots-errors'] = errors end
  end
  local f, err = io.open(cfg.out, 'w')
  if f then
    f:write(utils.format_json(r))
    f:close()
  else
    mp.msg.error('result not written: ' .. tostring(err))
  end
  mp.command('quit')
end

mp.add_timeout(cfg.timeout, function() finish('timeout') end)
mp.register_event('end-file', function(e)
  if e.reason == 'error' then finish('error') end
end)

local restarted = false
mp.register_event('playback-restart', function()
  if restarted then return end
  restarted = true
  first_frame = mp.get_time() - started   -- includes compiling the shaders (no shader cache here)
  if cfg.paused then
    -- the first frame compiles the shaders: wait until their passes have run, then step `steps`
    -- frames (each shown and rendered before the next) and wait for the passes again
    local function passes_then(next_step)
      local timer
      timer = mp.add_periodic_timer(0.05, function()
        if seen(descs()) or mp.get_time() - started > cfg.timeout - 2 then
          timer:kill()
          next_step()
        end
      end)
    end
    local function step(k)
      if k >= cfg.steps then
        finish('passes')
        return
      end
      local before = mp.get_property_number('estimated-frame-number', -1)
      mp.command('frame-step')
      local timer
      timer = mp.add_periodic_timer(0.02, function()
        if mp.get_property_number('estimated-frame-number', -1) ~= before then
          timer:kill()
          mp.add_timeout(cfg.settle, function() passes_then(function() step(k + 1) end) end)
        end
      end)
    end
    passes_then(function() step(0) end)
  else
    mp.add_timeout(cfg.play, function() finish('played') end)
    mp.observe_property('eof-reached', 'bool', function(_, eof)
      if eof then mp.add_timeout(0.2, function() finish('end') end) end
    end)
  end
end)
'''


class HiddenWindow:
    """A native window of `width` x `height` physical pixels, off every display and never shown."""

    def __init__(self, width, height):
        self.size = (int(width), int(height))
        self.hwnd = None

    def __enter__(self):
        if os.name != 'nt':
            raise OSError('mpv_probe renders into a Win32 window')
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        self._user32 = user32
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                           ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                           wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        previous = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))   # per-monitor aware v2
        try:
            # WS_POPUP, never shown; WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW; off every display.
            self.hwnd = user32.CreateWindowExW(0x08000000 | 0x80, 'STATIC', 'Render check', 0x80000000,
                                               -10000, -10000, self.size[0], self.size[1], None, None, None, None)
        finally:
            if previous:
                user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(previous))
        if not self.hwnd:
            raise OSError(f'CreateWindowExW failed ({ctypes.get_last_error()})')
        return self

    def pump(self):
        """Dispatch this thread's window messages (mpv's child window sends some to its parent)."""
        import ctypes
        from ctypes import wintypes
        msg = wintypes.MSG()
        while self._user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            self._user32.TranslateMessage(ctypes.byref(msg))
            self._user32.DispatchMessageW(ctypes.byref(msg))

    def __exit__(self, *exc):
        if self.hwnd:
            self._user32.DestroyWindow(self.hwnd)
            self.hwnd = None


def script_text(config):
    return SCRIPT.replace('@CONFIG@', json.dumps(config))


def run(mpv, source, args=(), size=(640, 360), passes=(), shot=None, paused=True, play=2.0, timeout=60.0,
        log_file=None, properties=PROPERTIES, priority=0, steps=0, settle=0.3, shots=1, cancel=None,
        shot_options=None, mode='window'):
    """Play `source` once with `args` in a hidden window of `size` and return mpv's properties
    as a dict, plus 'exit' (mpv's exit code), 'reason' ('passes', 'played', 'end', 'timeout',
    'error', 'no result', or 'failed' with 'failed': why, when the window or mpv could not be
    created: an OSError never escapes), 'passes-seen' and 'first-frame' (seconds from start to the first
    shown frame, shader compilation included: `--no-config` means no shader cache). `shot`: where to save the picture (PNG);
    `mode`: the screenshot's mode (screenshot-to-file's flags): 'window', the window's picture, or 'video', the
    video at its own size; mpv's answer says where it takes none ('shot-error').
    `priority`: a Windows priority class for mpv (0: the caller's). `steps` (paused): frames to step
    forward after the first one before the picture is saved, `settle` seconds after each is shown.
    `shots`: pictures saved one after another (`shot`, then shot_paths' others), each rendered again: what
    a shader that changes with every render (Dither's pattern) gives from one render to the next; the result's
    'shots-saved' counts those saved, 'shots-errors' lists mpv's errors for the ones after the first.
    `shot_options`: {mpv option: value} the first picture is rendered with, of its own (screenshot-to-file's
    `options`: our build's, in either mode); the window's options stay, and the other pictures (`shots`) render with them.
    `cancel`: a threading.Event; once set, mpv is killed and the result's reason is 'cancelled'."""
    config = {'out': '', 'shot': str(shot) if shot else '', 'passes': list(passes), 'paused': bool(paused),
              'shots': int(shots), 'more': str(Path(shot).with_suffix('')) + '-' if shot else '',
              'play': float(play), 'timeout': float(timeout), 'properties': list(properties),
              'steps': int(steps), 'settle': float(settle), 'options': dict(shot_options) if shot_options else None,
              'mode': str(mode)}
    try:
        return _run(mpv, source, args, size, config, timeout, log_file, priority, cancel)
    except OSError as error:
        return {'reason': 'failed', 'failed': str(error), 'exit': None, 'output': [f'failed: {error}']}


def shot_paths(shot, shots=1):
    """The pictures run(shot=shot, shots=shots) saves: `shot`, then `<stem>-2.png`, `<stem>-3.png`, ..."""
    shot = Path(shot)
    return [shot] + [shot.with_name(f'{shot.stem}-{i}.png') for i in range(2, int(shots) + 1)]


def command_line(mpv, source, args, script, hwnd, paused, log_file):
    """mpv's command line: no config or user scripts, rendering into `hwnd` (never shown), no
    audio output at all, muted, no OSD or key bindings, then the caller's `args`."""
    return [str(mpv), '--no-config', '--load-scripts=no', '--osc=no', f'--script={script}',
            f'--wid={hwnd}', '--force-render=yes', '--ao=null', '--mute=yes', '--osd-level=0',
            '--keep-open=yes', '--idle=no', '--input-default-bindings=no', '--msg-level=all=warn',
            '--stop-screensaver=no',
            '--screenshot-format=png', '--screenshot-high-bit-depth=no', '--screenshot-tag-colorspace=no',
            *(['--pause'] if paused else []), *([f'--log-file={log_file}'] if log_file else []),
            *args, '--', str(source)]


def _run(mpv, source, args, size, config, timeout, log_file, priority=0, cancel=None):
    with HiddenWindow(*size) as window, tempfile.TemporaryDirectory(prefix='luxacris-probe-') as folder:
        out = Path(folder) / 'result.json'
        config['out'] = str(out)
        script = Path(folder) / 'luxacris_probe.lua'
        script.write_text(script_text(config), encoding='utf-8')
        command = command_line(mpv, source, args, script, window.hwnd, config['paused'], log_file)
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | priority
        deadline = time.monotonic() + timeout + 15
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, creationflags=flags)
        from . import child_jobs
        child_jobs.MPV.assign(int(getattr(proc, '_handle', 0) or 0))     # it ends with the player
        output = []
        reader = threading.Thread(target=lambda: output.extend(proc.stdout.read().decode('utf-8', 'replace')
                                                               .splitlines()), daemon=True)
        reader.start()
        cancelled = False
        while proc.poll() is None and time.monotonic() < deadline:
            if cancel is not None and cancel.is_set():
                cancelled = True
                break
            window.pump()
            time.sleep(0.01)
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        reader.join(5)
        if cancelled:
            return {'reason': 'cancelled', 'exit': proc.returncode, 'output': output[-40:]}
        try:
            result = json.loads(out.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            unwritten = next((line for line in output if 'result not written: ' in line), '')
            result = {'reason': 'no result' + (': ' + unwritten.split('result not written: ', 1)[1]
                                               if unwritten else '')}
        result['exit'] = proc.returncode
        result['output'] = output[-40:]
        return result


def rendering_device(log_text):
    """{'name', 'driver'} of the GPU mpv rendered on, from its log file (libplacebo's 'Vulkan
    device properties' / 'Direct3D 11 device properties': Device Name, Driver version and, on
    Vulkan, Driver info), or None when the log does not say."""
    found = {}
    for line in (log_text or '').splitlines():
        if '[vo/gpu-next/libplacebo]' not in line:
            continue
        text = line.split('[vo/gpu-next/libplacebo]', 1)[1].strip()
        for key, label in (('name', 'Device Name:'), ('driver', 'Driver version:'), ('info', 'Driver info:')):
            if text.startswith(label) and key not in found:
                found[key] = text[len(label):].strip()
        if 'GPU information:' in text or 'Queue families' in text:
            break                               # the device's properties come first
    if 'name' not in found:
        return None
    driver = ' · '.join(v for v in (found.get('driver'), found.get('info')) if v)
    return {'name': found['name'], 'driver': driver}


def device_id(log_text):
    """'vvvv:dddd', the vendor and device ID of the GPU mpv rendered on as its log file writes them
    (libplacebo's device properties: Device ID, in hex without leading zeros), or '' where the log does not
    say."""
    for line in (log_text or '').splitlines():
        if '[vo/gpu-next/libplacebo]' not in line:
            continue
        text = line.split('[vo/gpu-next/libplacebo]', 1)[1].strip()
        if text.startswith('Device ID:'):
            return (text[len('Device ID:'):].split() or [''])[0].lower()
        if 'GPU information:' in text or 'Queue families' in text:
            break                               # the device's properties come first
    return ''


def pass_times(vo_passes):
    """[(stage, description, last ms, average ms, peak ms)] from mpv's vo-passes (times in ns)."""
    rows = []
    for stage in ('fresh', 'redraw'):
        for p in (vo_passes or {}).get(stage) or []:
            rows.append((stage, str(p.get('desc') or ''), (p.get('last') or 0) / 1e6, (p.get('avg') or 0) / 1e6,
                         (p.get('peak') or 0) / 1e6))
    return rows
