# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Diagnostics: what a playback problem report needs, read-only and local.

`python -m luxacris.diagnostics` prints a JSON report: Windows, the graphics adapters and their
drivers, the displays (`display_lines`), mpv, the GPU API asked for, and a short playback check
in a window that is never shown (`playback_check`: the API and decoder mpv really uses, dropped
frames and the time of each GPU pass). `--text` prints it as the text file below, `--save FILE`
writes that file.

The local player's right-click "Save diagnostics…" (`PlayerDiagnostics`) writes the same text
file with the open video's state instead of the playback check: the I overlay's signal path,
the decoder, dropped frames, the GPU passes with their times, the window's display, the
settings in effect and mpv's recent warnings.

Privacy (`INCLUDED`, the first lines of the file): no file or folder names in any section (the
video is described by its format; the playing file's path, its folder and its name become
`<file>`; every other path or file name, such as a subtitle, an external audio file, a playlist or
a shader in mpv's warnings, becomes `<file .srt>` with only its type, or `<path>`: `hide_paths`;
the user's own shaders are `user shader 1 (.glsl)`: `shader_names`), no web addresses, no
searches, no video IDs and no user name (`scrub`, `player_log.scrub`). What can remain: the
playing file's name without its extension where it stands alone (`private_names`), a bare name
of a type not in KNOWN_TYPES and a track's own title. Display, graphics card and audio device
names stay.

Each part of the report is collected on its own with its own time limit (`PART_TIMEOUTS`): a part
that fails or takes too long is reported as such (`errors`) and the others are still there. The
player's Save diagnostics collects the system part in a child process (`system_report`), so a
broken Vulkan layer or driver cannot take the player down.
"""
import argparse
import bisect
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import gpu_api, mpv_probe, player_log
from .config import ROOT, MissingOverride, executable, renderer_arguments

INCLUDED = ("This file helps find a playback problem. It contains Windows' version, the graphics adapters "
            "and drivers, the displays (name, resolution, refresh rate, HDR state and brightness), the mpv "
            "build, the GPU interface and decoder in use, what the player processes and how long each GPU "
            "pass takes, dropped frames, the player's settings and mpv's recent warnings. It leaves out "
            "file and folder names (the video is described by its format, another file by its type, "
            "your own shaders as user shader 1, 2…), the video's and its chapter's titles, the site "
            "Browser sign-in is used for, web addresses, searches and video IDs, and your user name. "
            "What can remain: the video's file name without its extension where it stands alone, a "
            "bare file name of a type the player does not know, and a track's own title. The names of "
            "the displays, graphics cards and audio devices stay.")
# The playback check's clip: two seconds of 1080p24 H.264, made by the bundled mpv.
CHECK_SOURCE = 'av://lavfi:testsrc2=size=1920x1080:rate=24:duration=2'
CHECK_WINDOW = (1280, 720)
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
WARNING_LINES = 40


def capture(command, timeout=15):
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=timeout, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        return {"ok": result.returncode == 0, "output": (result.stdout + result.stderr).strip()}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "output": str(exc)}


def app_version():
    """The player's version: the extension manifest's, which every build carries and which must
    equal pyproject's (INSTALLER.md)."""
    try:
        return json.loads((ROOT / 'edge-extension' / 'manifest.json').read_text(encoding='utf-8'))['version']
    except (OSError, ValueError, KeyError):
        return 'unknown'


def powershell():
    """Windows PowerShell by its full path in the Windows folder: a bare name would also be looked for
    in the current folder and the app's own."""
    root = os.environ.get('SystemRoot') or r'C:\Windows'
    return os.path.join(root, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')


def adapters():
    """[{'name', 'driver', 'date'}] of the graphics adapters (Windows' Win32_VideoController)."""
    if platform.system() != 'Windows':
        return []
    result = capture([powershell(), '-NoProfile', '-NonInteractive', '-Command',
                      'Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion,'
                      '@{n="DriverDate";e={$_.DriverDate.ToString("yyyy-MM-dd")}} | ConvertTo-Json -Compress'], 30)
    try:
        rows = json.loads(result['output'])
    except ValueError:
        return [{'name': 'unknown', 'driver': '', 'date': '', 'error': result['output'][:300]}]
    rows = rows if isinstance(rows, list) else [rows]
    return [{'name': r.get('Name') or '', 'driver': r.get('DriverVersion') or '', 'date': r.get('DriverDate') or ''}
            for r in rows]


def _monitors():
    """[(left, top, right, bottom, primary)] of the monitors on the desktop."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32')

    class MONITORINFO(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT), ('rcWork', wintypes.RECT),
                    ('dwFlags', wintypes.DWORD)]

    found = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                              wintypes.LPARAM)

    def each(monitor, _dc, _rect, _data):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            r = info.rcMonitor
            found.append((r.left, r.top, r.right, r.bottom, bool(info.dwFlags & 1)))
        return True
    callback = proc(each)
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, proc, wintypes.LPARAM]
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
    user32.EnumDisplayMonitors(None, None, callback, 0)
    return found


def display(target=None, primary=None):
    """What Windows reports for the monitor under `target` (a window handle, an (x, y) point,
    None: the primary): a dict, or None off Windows."""
    if platform.system() != 'Windows':
        return None
    from . import display_mode, display_probe
    info = display_probe.display_info(target)
    if info is None:
        return None
    api = display_mode.ModeApi()
    mode = exact = None
    try:
        mode = api.current(info.device)
        exact = api.exact_rate(info.device)
    except Exception:       # a probe never breaks a report
        pass
    row = {'device': info.device.removeprefix('\\\\.\\'), 'name': info.name, 'primary': primary,
           'hdr': info.hdr_enabled, 'hdr_supported': info.hdr_supported, 'peak_nits': info.max_nits,
           'full_frame_nits': info.max_full_frame_nits, 'min_nits': info.min_nits,
           'sdr_white_nits': info.sdr_white_nits, 'bits_per_color': info.bits_per_color,
           'link_encoding': info.link_encoding,
           'calibrated': info.calibrated, 'calibrated_peak_nits': info.calibrated_max_nits if info.calibrated else None}
    if mode is not None:
        row.update(width=mode.width, height=mode.height, hz=round(exact, 3) if exact else mode.hz,
                   interlaced=mode.interlaced)
    return row


def displays():
    """Every monitor on the desktop (display())."""
    if platform.system() != 'Windows':
        return []
    rows = []
    try:
        monitors = _monitors()
    except Exception as error:
        return [{'error': repr(error)}]
    for left, top, right, bottom, primary in monitors:
        row = display(((left + right) // 2, (top + bottom) // 2), primary)
        if row is not None:
            rows.append(row)
    return rows


def display_line(row):
    """'DISPLAY1 · TV · 3840×2160 · 119.88 Hz · HDR on · peak 1100 nits · full frame 600 nits ·
    SDR white 240 nits · black 0.005 nits · 10-bit RGB · primary': the bits per colour and the
    signal's colour format (RGB, YCbCr 4:4:4, 4:2:2 or 4:2:0), each where Windows reports it."""
    if 'error' in row:
        return f"unknown ({row['error']})"
    parts = [row.get('device') or '?', row.get('name') or 'unnamed']
    if row.get('width'):
        parts.append(f"{row['width']}×{row['height']}{'i' if row.get('interlaced') else ''}")
    if row.get('hz'):
        parts.append(f"{row['hz']:g} Hz")
    hdr = row.get('hdr')
    if hdr is None:
        parts.append('HDR unknown')
    else:
        parts.append('HDR on' if hdr else 'HDR off' + (' (supported)' if row.get('hdr_supported') else ''))
    for key, label in (('peak_nits', 'peak'), ('full_frame_nits', 'full frame'), ('sdr_white_nits', 'SDR white')):
        if row.get(key):
            parts.append(f"{label} {row[key]:g} nits")
    if row.get('min_nits') is not None:
        parts.append(f"black {row['min_nits']:g} nits")
    if row.get('calibrated'):
        parts.append(f"calibrated (peak {row.get('calibrated_peak_nits') or '?'} nits)")
    signal = ' '.join(([f"{row['bits_per_color']}-bit"] if row.get('bits_per_color') else [])
                      + ([row['link_encoding']] if row.get('link_encoding') else []))
    if signal:
        parts.append(signal)
    if row.get('primary'):
        parts.append('primary')
    return ' · '.join(str(p) for p in parts)


def frames_text(counts):
    """'Frames: …' of frames(); a counter mpv does not keep reads 'n/a' (it counts mistimed
    frames only with display-synced video)."""
    return 'Frames: ' + ' · '.join(f"{k} {'n/a' if v is None else v}" for k, v in counts.items())


def frames(props):
    """The dropped and late frame counters of mpv's properties."""
    return {'dropped by the renderer': props.get('frame-drop-count'),
            'dropped by the decoder': props.get('decoder-frame-drop-count'),
            'delayed': props.get('vo-delayed-frame-count'),
            'mistimed': props.get('mistimed-frame-count')}


def pass_lines(vo_passes):
    """'fresh   0.412 ms avg · 0.398 last · 0.522 peak · luxacris sharpen (medium)' per GPU pass."""
    rows = mpv_probe.pass_times(vo_passes)
    lines = [f"{stage:<6} {avg:7.3f} ms avg · {last:.3f} last · {peak:.3f} peak · {desc}"
             for stage, desc, last, avg, peak in rows]
    totals = {}
    for stage, _desc, _last, avg, _peak in rows:
        totals[stage] = totals.get(stage, 0.0) + avg
    lines += [f"{stage:<6} {total:7.3f} ms avg in all" for stage, total in totals.items()]
    return lines


def make_check_clip(mpv, path):
    """Encode CHECK_SOURCE to H.264 at `path` with the bundled mpv; '' or the error."""
    result = capture([mpv, '--no-config', '--really-quiet', CHECK_SOURCE, f'--o={path}', '--ovc=libx264',
                      '--ovcopts=preset=veryfast,crf=20', '--of=matroska'], 120)
    return '' if result['ok'] and Path(path).is_file() else (result['output'] or 'mpv could not encode the clip')


def playback_check(mpv, renderer):
    """Play two seconds of 1080p H.264 with the player's renderer options and decoder list into a
    1280×720 window that is never shown (nothing appears, nothing takes focus, no sound): the GPU
    API mpv really uses (and, for the default, whether Direct3D 11 stood in for Vulkan and why),
    the decoder, dropped frames and the GPU passes with their times."""
    if os.name != 'nt':
        return {'ok': False, 'output': 'only checked on Windows'}
    with tempfile.TemporaryDirectory(prefix='luxacris-diagnostics-') as folder:
        clip = Path(folder) / 'check.mkv'
        problem = make_check_clip(mpv, clip)
        if problem:
            return {'ok': False, 'output': problem}
        result = mpv_probe.run(mpv, clip, [*renderer, '--ytdl=no'], size=CHECK_WINDOW, paused=False, play=2.5,
                               timeout=45)
    context = result.get('current-gpu-context') or ''
    if not context:
        return {'ok': False, 'output': '\n'.join(result.get('output') or []) or 'mpv started no renderer'}
    return {'ok': True, 'context': context, 'api': gpu_api.label(context),
            'fallback': gpu_api.fallback_reason(context), 'decoder': result.get('hwdec-current') or '',
            'decoders_asked': ','.join(result.get('hwdec') or []) if isinstance(result.get('hwdec'), list)
            else str(result.get('hwdec') or ''),
            'video': f"{result.get('video-format') or ''} 1920×1080 24 fps → {CHECK_WINDOW[0]}×{CHECK_WINDOW[1]}",
            'played_seconds': round(result.get('time-pos') or 0, 2), 'frames': frames(result),
            'passes': pass_lines(result.get('vo-passes')), 'warnings': result.get('output') or []}


# Each part's time limit in seconds (report(): the parts run side by side).
PART_TIMEOUTS = {'vulkan': 20, 'display_adapters': 35, 'displays': 15, 'mpv_version': 20,
                 'compiled_gpu_backends': 20, 'playback_check': 120}


def collect(parts, limit=None):
    """Run each of `parts` ({key: function}) in its own thread, each with its own time limit
    (PART_TIMEOUTS, at most `limit`): ({key: result}, {key: why it is missing})."""
    results, errors, threads = {}, {}, {}

    def one(key, function):
        try:
            results[key] = function()
        except Exception as error:      # noqa: BLE001 (a probe never breaks a report)
            errors[key] = f'failed: {error!r}'
    started = time.monotonic()
    for key, function in parts.items():
        threads[key] = threading.Thread(target=one, args=(key, function), daemon=True, name=f'diagnostics-{key}')
        threads[key].start()
    for key, thread in threads.items():
        allowed = min(PART_TIMEOUTS.get(key, 30), limit or 1e9)
        thread.join(max(0.0, allowed - (time.monotonic() - started)))
        if thread.is_alive():
            errors[key] = f'timed out after {allowed:g} s'
            results.pop(key, None)
    return results, errors


def report(check=True, limit=None):
    """The report as a dict. Parts that failed or took longer than their limit are named in
    'errors' (and missing)."""
    info = {"luxacris": app_version(), "system": platform.system(), "windows": platform.platform(),
            "architecture": platform.machine(), "python": platform.python_version(),
            "app_support": "Windows x64 tested" if platform.system() == "Windows" else "Not validated; see COMPATIBILITY.md"}
    renderer = None
    try:
        renderer = info['renderer_options'] = renderer_arguments()
        wanted = gpu_api.request()
        info['gpu_api'] = (f"{gpu_api.NAMES.get(wanted.api, wanted.api)} (LUXACRIS_GPU_API)" if wanted.explicit
                           else 'Vulkan (default; Direct3D 11 only if Vulkan cannot start)')
    except ValueError as exc:
        info['configuration_error'] = str(exc)

    def vulkan():
        problem, summary = gpu_api.probe_vulkan()
        return {'ok': not problem, 'output': problem or summary}
    parts = {'vulkan': vulkan, 'display_adapters': adapters, 'displays': displays}
    try:
        mpv, missing = executable('mpv'), "mpv not found"
    except MissingOverride as exc:
        mpv, missing = None, str(exc)
    if mpv:
        from .mpv_updates import running_text
        from .vulkan_loader import describe, problem
        info['mpv'] = running_text(mpv) or mpv     # which build runs (mpv_updates.running_text)
        info['vulkan_loader'] = describe(mpv)       # the vulkan-1.dll mpv loads (luxacris.vulkan_loader)
        problem = problem(mpv)
    if mpv and problem:
        # A loader that would stop mpv from starting at all: no mpv is started, the reason stands for each run
        for name in ('mpv_version', 'compiled_gpu_backends', 'playback_check'):
            info[name] = {"ok": False, "output": problem}
    elif mpv:
        parts['mpv_version'] = lambda: capture([mpv, '--no-config', '--version'])
        parts['compiled_gpu_backends'] = lambda: capture([mpv, '--no-config', '--gpu-api=help'])
        if renderer and check:
            parts['playback_check'] = lambda: playback_check(mpv, renderer)
    else:
        info['mpv_version'] = {"ok": False, "output": missing}
    results, errors = collect(parts, limit)
    info.update(results)
    if errors:
        info['errors'] = errors
    info['note'] = 'Compiled APIs are not a hardware test. Run the test pack (python -m luxacris.test_pack) on each GPU.'
    return info


def child_command():
    """The command that writes report(check=False) as JSON in a child process: the frozen core's
    --diagnostics mode, or this module under the running Python (python.exe for pythonw.exe)."""
    exe = Path(sys.executable)
    options = ['--no-check', '--report-json']
    if getattr(sys, 'frozen', False):
        return [str(exe), '--diagnostics', *options], str(exe.parent)
    if exe.name.lower() == 'pythonw.exe' and exe.with_name('python.exe').is_file():
        exe = exe.with_name('python.exe')
    return [str(exe), '-m', 'luxacris.diagnostics', *options], str(Path(__file__).resolve().parent.parent)


def system_report(limit=12.0):
    """report(check=False) from a child process (child_command), so a driver that crashes while
    it is probed takes only the child down; {'error': why} when the child fails."""
    command, cwd = child_command()
    command += ['--limit', f'{max(1.0, limit - 2):g}']
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                timeout=limit, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return {'error': f'the system part took longer than {limit:g} s'}
    except OSError as error:
        return {'error': f'the system part could not start: {error}'}
    try:
        return json.loads(result.stdout)
    except ValueError:
        tail = (result.stderr or result.stdout or '').strip().splitlines()[-3:]
        return {'error': f'the system part ended with exit code {result.returncode}' + (f": {' / '.join(tail)}"
                                                                                         if tail else '')}


# ------------------------------------------------------------------ the text file

def _section(title, lines):
    return [title, *[f'  {line}' for line in lines if line is not None], '']


# The parts system_lines() shows itself when they are missing; others are listed as not collected.
SHOWN_PARTS = ('display_adapters', 'mpv_version', 'vulkan', 'displays', 'playback_check')


def system_lines(info):
    errors = info.get('errors') or {}
    lines = []
    if info.get('error'):
        lines.append(f"Not collected: {info['error']}")
    lines += [f"Lux Acris {info.get('luxacris', 'unknown')}",
              f"{info.get('windows', '')} · {info.get('architecture', '')}"]
    for row in info.get('display_adapters') or []:
        lines.append(f"Adapter: {row.get('name')} · driver {row.get('driver') or '?'}"
                     + (f" ({row['date']})" if row.get('date') else ''))
    if 'display_adapters' in errors:
        lines.append(f"Adapters: unknown ({errors['display_adapters']})")
    if 'mpv_version' in info:
        first = ((info['mpv_version'] or {}).get('output') or '').splitlines()
        lines.append(f"mpv: {first[0].split(' Copyright')[0] if first else 'not found'}")
        lines += [f"  {line.strip()}" for line in first[1:]
                  if line.strip().startswith(('FFmpeg version', 'libplacebo'))]
    else:
        lines.append(f"mpv: unknown ({errors.get('mpv_version') or info.get('error') or 'not collected'})")
    if info.get('mpv'):
        said = info['mpv']          # mpv_updates.running_text: which build runs
        lines.append('mpv build: ' + (said.removeprefix('mpv build ') if said.startswith('mpv build ') else
                                      f"none recorded · {said.removeprefix('mpv ')}"))
    if 'vulkan' in info:
        vulkan = info['vulkan'] or {}
        lines.append(f"Vulkan: {'available' if vulkan.get('ok') else 'not usable'} · {vulkan.get('output', '')}")
    else:
        lines.append(f"Vulkan: unknown ({errors.get('vulkan') or info.get('error') or 'not collected'})")
    if info.get('vulkan_loader'):
        lines.append(f"Vulkan loader: {info['vulkan_loader']}")
    lines += [f"Not collected: {key} ({why})" for key, why in errors.items() if key not in SHOWN_PARTS]
    if info.get('gpu_api'):
        lines.append(f"GPU interface asked for: {info['gpu_api']}")
    if info.get('configuration_error'):
        lines.append(f"Configuration error: {info['configuration_error']}")
    return lines


def check_lines(check):
    if not check:
        return []
    if not check.get('ok'):
        return [f"failed: {check.get('output', '')}"]
    lines = [f"GPU interface: {check['api']} ({check['context']})"
             + (f" · Direct3D 11 stood in for Vulkan: {check['fallback']}" if check.get('fallback') else ''),
             f"Decoder: {check['decoder']} (asked for {check.get('decoders_asked') or '?'})",
             f"Video: {check['video']} · played {check['played_seconds']} s",
             frames_text(check['frames']),
             'GPU passes:', *[f'  {p}' for p in check['passes']]]
    lines += [f"mpv: {w}" for w in check.get('warnings') or []]
    return lines


def text(info, player=None):
    """The diagnostics file: INCLUDED, then System, Displays, the playback check (CLI) or the
    open video (`player`, from PlayerDiagnostics), scrubbed (player_log.scrub)."""
    lines = ['Player diagnostics', time.strftime('Saved %Y-%m-%d %H:%M:%S'), '', INCLUDED, '']
    lines += _section('System', system_lines(info))
    errors = info.get('errors') or {}
    missing = errors.get('displays') or ('' if 'displays' in info else info.get('error'))
    lines += _section('Displays', [display_line(row) for row in info.get('displays') or []]
                      or [f'unknown ({missing})' if missing else 'none found'])
    check = info.get('playback_check') or ({'ok': False, 'output': errors['playback_check']}
                                           if 'playback_check' in errors else None)
    if check:
        lines += _section('Playback check (two seconds of 1080p H.264 in a hidden window)', check_lines(check))
    for title, body in (player or []):
        lines += _section(title, body)
    return scrub('\n'.join(lines).rstrip() + '\n', getattr(player, 'private', ()))


def scrub(text, private=()):
    """No web addresses and no video IDs (`<url>`, `[youtube] <id>:`), no user name (player_log.scrub:
    the profile folder in its long and short
    form), each of `private` (the playing file's path, folder, name) as `<file>`, the temporary
    folder (either form) as `<temp>`, a file:// address as the path it names, and then no path or
    file name at all (`hide_paths`)."""
    for value in sorted({str(v) for v in private if v and len(str(v)) > 2}, key=len, reverse=True):
        text = re.sub(re.escape(value).replace(r'\\', r'[\\/]+'), '<file>', text, flags=re.I)
    text = player_log.replace_folder(text, tempfile.gettempdir(), '<temp>')
    text = _FILE_URL.sub(lambda m: m.group(1) or '//', text)
    text = _VIDEO_TOKEN.sub('<url>', player_log.scrub(text))
    return hide_paths('\n'.join(_ELEVEN_ID.sub(_no_video_id, player_log.ids_to_colon(line, _EXTRACTOR_AT, '<id>'))
                                 for line in text.split('\n')))


# A video's ID names what was watched, so the file has none: an address is `<url>` whole (the
# persistent log's `<youtube ID>`, player_log._url, is not kept), and a yt-dlp line keeps its
# extractor and message, not the ID: "[youtube] <id>: Sign in to confirm your age". Such a line comes
# after mpv's [ytdl_hook] or a colon ("ERROR: "), or starts a line with an extractor of yt-dlp's (one
# with a colon, as youtube:tab, or a common one) or with an 11-character ID. There the ID runs to its
# ": ", spaces and colons all (a generic page's name, "10:30"), except yt-dlp's "Extracting URL: <url>"
# (`_EXTRACTOR_AT`, then player_log.ids_to_colon, one pass however many extractors a line holds). Not
# in mpv's own "[ffmpeg] [tls] error:", which follows another module; a line-start mpv word of 11
# characters ("[ffmpeg] AVIOContext:") is blanked too, rather than an ID kept (`_ELEVEN_ID`).
_VIDEO_TOKEN = re.compile(r'<youtube [\w-]+>')
_EXTRACTOR_AT = re.compile(r'(?:(?<=\[ytdl_hook\] )|(?<=:) ?)\[[A-Za-z][A-Za-z0-9:_.-]*\] +'
                           r'|^\s*\[(?:[A-Za-z][A-Za-z0-9_.-]*:[A-Za-z0-9:_.-]*'
                           r'|(?i:youtube|generic|instagram|tiktok|vimeo|bilibili|twitter|twitch|dailymotion'
                           r'|facebook|reddit|soundcloud|info))\] +')
_ELEVEN_ID = re.compile(r'^\s*\[[A-Za-z][A-Za-z0-9:_.-]*\] [A-Za-z0-9_-]{11}: ')


def _no_video_id(match):
    text = match.group(0)
    return text[:text.index('] ') + 2] + '<id>: '


# file:///D:/x (a drive) and file://host/share/x (a share): the path, which may hold spaces, so the
# address scrub (to the first space) would leave the rest of it.
_FILE_URL = re.compile(r'\bfile:(?:///?([A-Za-z]:[\\/])|//(?=[^/\s]))', re.I)
# A path's start: a drive, a UNC (\\ or, once addresses are gone, //) or \\?\ prefix, mpv's ~~/ (its
# config folder) or ~/, a folder already written as %USERPROFILE%, <temp> or <file>.
_PATH_START = re.compile(r'(?<![\w.])[A-Za-z]:[\\/]|\\\\[?.]\\|\\\\|(?<![\w:/])//(?=[^/\s])|(?<![\w~])~~?[\\/]'
                         r'|%\w+%[\\/]|<(?:temp|file)>[\\/]')
# Another path's drive in the same run ("D:\a.mkv, D:\b"): where the first one ends at the latest.
_DRIVE = re.compile(r'(?<![\w.])[A-Za-z]:[\\/]')
# Where a path's characters stop: a line break, a character Windows forbids in a name, a colon other
# than a drive's (as in \\?\D:\).
_STOP = re.compile(r'[\r\n"<>|*?]|(?<![A-Za-z]):|:(?![\\/])')
# Where a quote closes a path that followed it: not at an apostrophe inside a word (Anna's).
_CLOSING = {'"': re.compile(r'"(?!\w)'), "'": re.compile(r"'(?!\w)")}
# A file type: a dot and up to six letters or digits, with at least one letter (1.5 is no type),
# where the name ends (a space, a quote, punctuation, the end).
_END = r'(?=$|[\s\'",;:)\]}>|]|\.(?:\s|$))'
_TYPE_AT = re.compile(r'\.(?=[0-9]*[A-Za-z])([A-Za-z0-9]{1,6})' + _END)
# Where a typeless path may end, if no path follows: before an error's note (" (error 5)",
# " (code 2)", " (0x80070005)"), not before a folder's own words (" (Lucy's 80th)", " (1999)", ", Jane").
_TAIL = re.compile(r' \((?:error \d|code \d|0x[0-9a-f]+\))', re.I)
# A relative path: a word with a slash or backslash that ends in a type (shaders/My.glsl), or a word
# with a backslash (Home\Grandma: mpv's own names use slashes; a JSON \n or \" is no path).
_WORD = re.compile(r'[^\s\'"<>|*?:=,;(\[{}\]]+')
_WORD_TYPE = re.compile(r'\.(?=[0-9]*[A-Za-z])([A-Za-z0-9]{1,6})\.?$')
_BACKSLASH_PATH = re.compile(r'[^\\\s]\\(?![nrtu"\\])[^\\\s]')
# A slash between names, not numbers (Home Videos/Grandma, not 23.976/1.001).
_SLASH_PATH = re.compile(r'[^\W\d]/[^\W\d]')
# The file types a name is recognised by, without a path: videos, audio, subtitles and fonts,
# playlists and discs, shaders, pictures, configs and text. Also those of a path whose last part
# has more words after the type ("D:\a.mkv failed"); another type ends a path only at its end.
KNOWN_TYPES = ('mkv', 'mk3d', 'mp4', 'm4v', 'avi', 'mov', 'webm', 'wmv', 'asf', 'flv', 'rmvb', 'ts', 'm2t',
               'm2ts', 'mts', 'mpg', 'mpeg', 'vob', 'iso', 'ogv', '3gp', 'y4m', 'mpls',
               'mka', 'mp3', 'mp2', 'flac', 'aac', 'ac3', 'eac3', 'dts', 'thd', 'm4a', 'm4b', 'ogg', 'opus', 'wav',
               'wv', 'wma', 'aiff', 'ape', 'dsf', 'tta',
               'srt', 'ass', 'ssa', 'sub', 'idx', 'sup', 'vtt', 'smi', 'mks', 'ttml', 'lrc', 'pgs', 'scc', 'rt',
               'dfxp', 'usf', 'jss', 'utf', 'utf8', 'ttf', 'otf',
               'm3u', 'm3u8', 'pls', 'cue', 'xspf', 'edl',
               'glsl', 'hook', 'png', 'jpg', 'jpeg', 'bmp', 'webp', 'gif', 'lua', 'js', 'conf', 'ini', 'txt',
               'log', 'json', 'nfo')
_KNOWN = re.compile(r'\.(' + '|'.join(KNOWN_TYPES) + r')' + _END, re.I)
# mpv's own scripts (also as its Lua errors write them, @stats.lua) and a shader's entry point, which
# its messages name: no name of the user's.
MPV_NAMES = frozenset({'osc.lua', 'stats.lua', 'console.lua', 'ytdl_hook.lua', 'auto_profiles.lua',
                       'select.lua', 'positioning.lua', 'commands.lua', 'main.hook'})
# A quoted name or path: "Wedding: Part 1.mkv", 'Home Videos/Grandma' (an apostrophe inside a word is
# no quote).
_QUOTED = re.compile(r'"([^"\r\n<>]+)"|(?<!\w)\'([^\'\r\n<>]+)\'(?!\w)')
# Where a bare name with spaces ("Film Name.en.srt") starts: after one of these, after a bracket it
# does not close ("(Film Name.mkv"), after mpv's [module] at the line's start (lowercase, with a
# letter: a leading [Jane] or [2019] tag is the name's), or at the line's
# start. Brackets that balance are part of the name ("Film (2019) [1080p].mkv"); an apostrophe after
# a letter or digit and before a letter too (Lucy's Party.mkv, 1990's Party.mkv).
_NAME_DELIMITERS = '\'"=,;|:<>\t·'
_OPENING, _CLOSING_BRACKETS = '([{', ')]}'
_MPV_PREFIX = re.compile(r'\s*\[(?=[a-z0-9_/.-]*[a-z])[a-z0-9_/.-]+\] ')


def _file(kind):
    return f'<file .{kind.lower()}>'


def _first(positions, at):
    """The first of the sorted `positions` at or after `at`, or None."""
    index = bisect.bisect_left(positions, at)
    return positions[index] if index < len(positions) else None


class _Marks:
    """Where, in one line, paths stop (_STOP), quotes close (_CLOSING) and drives start (_DRIVE):
    found once per line, so each path's end is a lookup and many paths on a line cost no more
    than one long path."""

    def __init__(self, line):
        self.stops = [m.start() for m in _STOP.finditer(line)]
        self.closing = {quote: [m.start() for m in pattern.finditer(line)] for quote, pattern in _CLOSING.items()}
        self.drives = [m.start() for m in _DRIVE.finditer(line)]


def _path_end(line, start, quote, marks):
    """Where the path at `start` ends in `line`: the end of its last type, or of the folder."""
    stop = _first(marks.stops, start.end())
    end = len(line) if stop is None else stop
    if quote:       # a path that follows a quote ends at that quote, not at an apostrophe (Anna's)
        closing = _first(marks.closing[quote], start.end())
        end = min(end, len(line) if closing is None else closing)
    following = _first(marks.drives, start.end() + 1)      # not the drive of a \\?\ path
    if following is not None and following + 3 <= end:
        end = following
    body = _unclosed(line[start.start():end], len(start.group(0)))
    separator = max(body.rfind('\\'), body.rfind('/'))
    last = max(separator, len(start.group(0)) - 1)
    segment = body[last + 1:]
    known = list(_KNOWN.finditer(segment))
    kind = known[-1] if known else None
    if kind is None:
        other = list(_TYPE_AT.finditer(segment))
        # an unknown type only at the path's very end ('amdvlk64.dll'), not 'Jane.Doe Family'
        if other and not segment[other[-1].end():].rstrip(' .,;)'):
            kind = other[-1]
    if kind is not None:
        return start.start() + last + 1 + kind.end(), _file(kind.group(1))
    # A folder, or a file without a type: up to the end of the run, but not over an error's note
    # after its last part (" (error 5)").
    tail = _TAIL.search(body, max(len(start.group(0)), separator + 1))
    if tail:
        body = body[:tail.start()]
    body = body.rstrip(' .,;')
    return start.start() + max(len(body), len(start.group(0))), '<path>'


def _unclosed(body, start):
    """`body` up to the first bracket after `start` that it does not open: a path ends there
    ("(see D:\\x (2019)) and more"); a folder's own "(1999)" is the folder's."""
    depth = 0
    for index in range(start, len(body)):
        if body[index] in _OPENING:
            depth += 1
        elif body[index] in _CLOSING_BRACKETS:
            depth -= 1
            if depth < 0:
                return body[:index]
    return body


def _absolute(line):
    out, at, marks = [], 0, None
    while True:
        start = _PATH_START.search(line, at)
        if not start:
            return ''.join(out) + line[at:]
        marks = marks or _Marks(line)
        before = line[start.start() - 1] if start.start() else ''
        end, token = _path_end(line, start, before if before in '\'"' else '', marks)
        out += [line[at:start.start()], token]
        at = end


def _relative(match):
    word = match.group(0)
    if '/' not in word and '\\' not in word:
        return word
    kind = _WORD_TYPE.search(word)
    if kind:
        return _file(kind.group(1)) + ('.' if word.endswith('.') else '')
    return '<path>' if _BACKSLASH_PATH.search(word) else word


def _quoted(match):
    quote = '"' if match.group(1) is not None else "'"
    content = match.group(1) if match.group(1) is not None else match.group(2)
    kind = _KNOWN.search(content)
    if kind and kind.end() == len(content.rstrip('.')) and content.lower().lstrip('@') not in MPV_NAMES:
        return quote + _file(kind.group(1)) + quote
    if (_SLASH_PATH.search(content) or _BACKSLASH_PATH.search(content)) and ' ' in content.strip():
        return quote + '<path>' + quote
    return match.group(0)


def _in_word(line, i):
    """An apostrophe inside a word (Lucy's, 1990's): no delimiter."""
    return 0 < i < len(line) - 1 and (line[i - 1].isalpha() or line[i - 1].isdecimal()) and line[i + 1].isalpha()


def _bare(line):
    out, at = [], 0
    # A sweep along the line to each type: the openings not closed since the last delimiter.
    prefix = _MPV_PREFIX.match(line)
    position = prefix.end() if prefix else 0
    opened, after = [], position - 1
    for match in _KNOWN.finditer(line):
        if match.start() < at or not match.start() or line[match.start() - 1] in ' <>':
            continue
        while position < match.start():
            c = line[position]
            if c in _OPENING:
                opened.append(position)
            elif c in _CLOSING_BRACKETS:
                if opened:
                    opened.pop()
            elif c in _NAME_DELIMITERS and not (c == "'" and _in_word(line, position)):
                opened, after = [], position
            position += 1
        begin = max(at, (opened[-1] if opened else after) + 1)
        while begin < match.start() and line[begin] == ' ':
            begin += 1
        if begin >= match.start():      # a type alone, as in 'user shader 1 (.glsl)': no name
            continue
        if line[begin:match.end()].rsplit(None, 1)[-1].lower().lstrip('@') in MPV_NAMES:
            continue
        out += [line[at:begin], _file(match.group(1))]
        at = match.end()
    return ''.join(out) + line[at:]


def hide_paths(text):
    """`text` with every path and file name hidden. An absolute path (a drive, a share, ~~/, a folder
    the scrub already wrote as %USERPROFILE%, <temp> or <file>) becomes `<file .ext>` by its last
    part's type, or `<path>` (a folder, a file without a type: not over a tail such as " (error 5)");
    a relative path, a quoted name and a bare name of a known type (KNOWN_TYPES) become
    `<file .ext>` or `<path>`. What diagnosis needs stays: the message and the file's type, and the
    names of mpv's own scripts (MPV_NAMES). A bare name with spaces is taken from the last
    delimiter before it (a colon, a bracket, a quote, the line's start), so no word of it is left."""
    lines = []
    for line in text.split('\n'):
        line = _absolute(line)
        line = _WORD.sub(_relative, line)
        line = _QUOTED.sub(_quoted, line)
        lines.append(_bare(line))
    return '\n'.join(lines)


def shader_names(paths):
    """The Shaders line's names: the player's own shaders (in config.SHADER_CACHE, outside the copies
    of the user's, 'yours-…') by name without the type; every other one, the user's own, as
    `user shader N (.glsl)`, in order: its name is the user's."""
    from .config import SHADER_CACHE

    def own(path):
        try:
            folder = SHADER_CACHE.resolve()
            return (path.resolve().is_relative_to(folder) and not path.name.startswith('yours-')
                    and 'yours' not in path.resolve().relative_to(folder).parts[:-1])
        except (OSError, ValueError):
            return False
    names, n = [], 0
    for value in paths or []:
        path = Path(str(value))
        if own(path):
            names.append(path.stem)
        else:
            n += 1
            names.append(f'user shader {n} ({path.suffix.lower() or "no type"})')
    return names


# ------------------------------------------------------------------ the player's "Save diagnostics…"

def private_names(source):
    """What the file hides as `<file>` for the playing `source`: its path, its folder and its name
    with the extension. A bare stem or title could be a common word ('HDR') and would blank it
    everywhere; the overlay's title line is left out instead. Web addresses: () (scrub removes them)."""
    if not source or '://' in source:
        return ()
    path = Path(source)
    return (str(path), str(path.parent), path.name)


# A chapter's title (the I overlay's "Chapter 2/12 · <title>") and the site Browser sign-in is used
# for (the player's note "Browser sign-in: Firefox for <site>"): the user's, not needed to diagnose.
_CHAPTER = re.compile(r'^(\s*Chapter \d+/\d+) · .*$')
_SIGNIN_SITE = re.compile(r'(Browser sign-in: [^·\n]*? for )[^\s·,;]+')


def personal_rows(rows):
    """`rows` without a chapter's title and Browser sign-in's site (`<site>`)."""
    return [_SIGNIN_SITE.sub(r'\1<site>', _CHAPTER.sub(r'\1', str(row))) for row in rows]


class Sections(list):
    """[(title, [lines])] of the open video, with `private`: the strings to hide (file names)."""
    private = ()


# mpv properties the player's file adds (vo-passes is read once, here only: it holds mpv's core).
PLAYER_PROPERTIES = ('mpv-version', 'ffmpeg-version', 'libass-version', 'current-gpu-context', 'hwdec',
                     'hwdec-current', 'video-codec', 'video-params', 'video-target-params', 'container-fps',
                     'estimated-vf-fps', 'display-fps', 'frame-drop-count', 'decoder-frame-drop-count',
                     'vo-delayed-frame-count', 'mistimed-frame-count', 'glsl-shaders', 'vo-passes')


class PlayerDiagnostics:
    """Collects the open player's state for the text file: mpv's properties through the window's
    `query` (asynchronous, on the GUI thread) and the system part on a worker thread, then calls
    `done(text)` on the GUI thread. `window`: an app.PlayerWindow."""

    TIMEOUT_S = 15.0

    def __init__(self, window, done, system=None):
        from PySide6.QtCore import QTimer
        self.window, self.done = window, done
        self.props, self.waiting = {}, set()
        self.info = None
        self.started = time.monotonic()
        # the system part in a child process: a Vulkan layer that crashes takes only the child down
        self._system = system or (lambda: system_report(max(1.0, self.TIMEOUT_S - 1)))
        threading.Thread(target=self._read_system, daemon=True).start()
        for name in PLAYER_PROPERTIES:
            request = window.query(name, lambda value, name=name: self._reply(name, value))
            if request is not None:
                self.waiting.add(name)
        self.timer = QTimer(window)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._poll)
        self.timer.start()

    def _read_system(self):
        try:
            self.info = self._system()
        except Exception as error:      # the file still says what failed
            self.info = {'error': repr(error)}

    def _reply(self, name, value):
        self.props[name] = value
        self.waiting.discard(name)

    def _poll(self):
        late = time.monotonic() - self.started > self.TIMEOUT_S
        if self.info is None and not late or self.waiting and not late:
            return
        self.timer.stop()
        self.done(text(self.info or {'error': f'the system part took longer than {self.TIMEOUT_S:g} s'},
                       self.sections()))

    def sections(self):
        w, p = self.window, self.props
        out = Sections()
        out.private = private_names(getattr(w, 'local_path', '') or getattr(w, 'source', '') or '')
        try:
            # Unwrapped (info_rows): the title is the first row however long it is, and goes; a
            # chapter keeps its number, not its title (personal_rows)
            overlay = personal_rows(w.info_rows()[1:])
        except Exception as error:
            overlay = [f'unavailable: {error!r}']
        out.append(('Playback (the I overlay)', [line.rstrip() for line in overlay] if w.loaded else
                    ['No video open']))
        mpv = [f"mpv {p.get('mpv-version') or '?'} · FFmpeg {p.get('ffmpeg-version') or '?'}",
               f"GPU interface: {gpu_api.label(p.get('current-gpu-context') or '') or '?'} "
               f"({p.get('current-gpu-context') or '?'})",
               f"Decoder: {p.get('hwdec-current') or '?'} (asked for "
               f"{','.join(p['hwdec']) if isinstance(p.get('hwdec'), list) else p.get('hwdec') or '?'})",
               f"Codec: {p.get('video-codec') or '?'}"]
        params = p.get('video-params') or {}
        if params:
            mpv.append('Video: ' + ' · '.join(str(params.get(k)) for k in ('w', 'h', 'pixelformat', 'hw-pixelformat',
                                                                          'colormatrix', 'colorlevels', 'primaries',
                                                                          'gamma') if params.get(k)))
        target = p.get('video-target-params') or {}
        if target:
            mpv.append('Output: ' + ' · '.join(str(target.get(k)) for k in ('pixelformat', 'primaries', 'gamma',
                                                                           'max-luma', 'colorlevels') if target.get(k)))
        mpv.append(f"Frame rate: video {p.get('container-fps') or '?'} · estimated {p.get('estimated-vf-fps') or '?'}"
                   f" · display {p.get('display-fps') or '?'}")
        mpv.append(frames_text(frames(p)))
        shaders = shader_names(p.get('glsl-shaders'))
        mpv.append('Shaders: ' + (', '.join(shaders) if shaders else 'none'))
        out.append(('Renderer', mpv))
        out.append(('GPU passes (ms)', pass_lines(p.get('vo-passes')) or ['none reported yet']))
        hwnd = None
        try:
            hwnd = int(w.winId())
        except Exception:
            pass
        here = display(hwnd) if hwnd else None
        out.append(("This window's display", [display_line(here)] if here else ['unknown']))
        out.append(('Settings', self.settings()))
        log = personal_rows((getattr(w.backend, 'last_log', '') or '').splitlines()[-WARNING_LINES:])
        out.append(('Recent mpv warnings', log or ['none']))
        drops = list(getattr(w, 'drops_latest', None) or [])     # the Playback log's drop record (InfoMixin)
        if drops:
            out.append(('Dropped frames (the latest)', drops))
        return out

    def settings(self):
        w = self.window
        lines = []
        menu = getattr(w, 'settings_menu', None)
        for row in (menu.main_rows() if hasattr(menu, 'main_rows') else []):
            lines.append(f'{row[0]}: {row[1]}')
        try:
            labels = {'deinterlace': 'Deinterlacing', 'artifacts': 'Artifact removal', 'deband': 'Debanding',
                      'chroma': 'Chroma upscaling', 'rescale': 'Rescale',
                      'sharpen': 'Sharpening', 'dither': 'Dithering',
                      'gpuFit': 'Fit to this GPU'}
            values = w.picture_values()
            lines += [f'{labels.get(k, k)}: {values[k]}' for k in labels if k in values]
        except Exception as error:
            lines.append(f'Post-processing: unavailable ({error!r})')
        for name in ('display_status', 'audio_status'):
            if hasattr(w, name):
                try:
                    lines.append(f"{'HDR output' if name == 'display_status' else 'Audio output'} (full): "
                                 f"{getattr(w, name)()[1]}")
                except Exception:
                    pass
        return lines or ['none']


def default_name():
    return time.strftime('Player diagnostics %Y-%m-%d %H%M.txt')


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m luxacris.diagnostics', description=__doc__.splitlines()[0])
    parser.add_argument('--text', action='store_true', help='print the text file instead of JSON')
    parser.add_argument('--save', metavar='FILE', help='write the text file')
    parser.add_argument('--no-check', action='store_true', help='skip the playback check')
    parser.add_argument('--report-json', action='store_true', help=argparse.SUPPRESS)  # for system_report
    parser.add_argument('--limit', type=float, help=argparse.SUPPRESS)                  # each part's longest
    args = parser.parse_args(argv)
    info = report(check=not args.no_check, limit=args.limit)
    if args.report_json:
        sys.stdout.reconfigure(encoding='utf-8')
        print(json.dumps(info, ensure_ascii=False), flush=True)
        return 0
    if args.save:
        Path(args.save).write_text(text(info), encoding='utf-8')
    if args.text:
        sys.stdout.reconfigure(errors='replace')
        print(text(info), end='')
    elif not args.save:
        print(scrub(json.dumps(info, indent=2, ensure_ascii=False)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
