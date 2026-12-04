# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Run a command holding the shared GPU lock (never taken from a live owner), at
below-normal priority, in queue order: by class (gate, then probe; --class, else gate for
test_tiers.py and pytest, probe for anything else), first come first served within a class, and a
probe that has waited long ranks with the gates (the queue section below; a wrapper may add classes:
its extension point). GPU work never runs while video plays in front: the lock is
taken only while no video player is the foreground window (player_in_front: also a browser in front
that plays media, or that one of our players plays over, as Lux Acris for the browser does) and no window of our
players (or another mpv with an IPC pipe) plays on a monitor behind other windows (player_on_screen; a window
of the job's own processes never counts: _own_pids), and while the command runs its whole process tree is suspended whenever that changes (resumed once the player has been
away, or paused, for RESUME_AFTER seconds). The same holds for RESET_HOLD after a display-driver
timeout (gpu_reset_hold), but a job that was on the GPU at the timeout is stopped, not resumed (exit
RESET_STOP). With --limit S the job's whole tree is ended once this wrapper has seen it run S seconds: time it
waits for the lock, is suspended (this wrapper too) or has given the lock up does not count (exit LIMIT_STOP).
Pauses are logged to stderr. A browser is known by its exe name
(BROWSERS), not by a page title; an app in front that plays through its own media session (its exe or its
packaged app ID names the session's app) counts as a player. The sessions are read at most every
APP_SESSIONS_MAX_AGE seconds per machine (a shared file beside the lock). The command runs in a kill-on-close
Job object (jobs/winjob.py): what it starts, also a process that left the job or was started outside it by a
Store Python, is ended with it. The lock folder must be on this machine: an owner is alive by its local pid.
Usage: locked_run.py [--class gate|probe] [--limit S] <name> -- <command...>
       locked_run.py --status        (the holder and the queue, with classes and waiting times)"""
import collections
import ctypes
import itertools
import json
import os
import re
import stat
import subprocess
import sys
import time
from ctypes import wintypes as W
from pathlib import Path

try:
    import psutil
except ImportError:     # a Python without psutil: other scripts running there import this module for
    psutil = None       # player_in_front / browser_playing, which work without it; run() needs it

# One copy per process. Player detection keeps state (_SEEN: a window of ours seen playing that has hidden
# itself since; the IPC caches; say_once), so a second copy in the same process would decide differently: one
# that never saw the attached player on screen lets the job run while it plays hidden. Loaders by path
# (jobs/gpulock.py, other scripts) take sys.modules[SHARED] when it is there and register theirs under it;
# run as a script or imported by name, this copy registers itself, or the import returns the copy already there.
SHARED = 'luxacris_locked_run'
if __name__ != SHARED and sys.modules.get(__name__) is not None:
    if SHARED in sys.modules and __name__ != '__main__':
        sys.modules[__name__] = sys.modules[SHARED]     # the import returns the shared copy; this one is dropped
    else:
        sys.modules.setdefault(SHARED, sys.modules[__name__])

# Where the locks are: one owner (lock_path) for all their users (this script, scripts/jobs/gpulock.py,
# scripts/test_tiers.py), so every checkout on a machine meets in the same queue. In order: the lock's own switch
# (LUXACRIS_GPU_LOCK, LUXACRIS_TESTS_LOCK; e.g. a test's lock), then LUXACRIS_LOCK_DIR (the folder of both), then
# the per-user folder %LOCALAPPDATA%\LuxAcris\locks (created when it is used).
LOCKS = {'gpu': ('LUXACRIS_GPU_LOCK', 'gpu-bench.lock'), 'tests': ('LUXACRIS_TESTS_LOCK', 'test-suite.lock')}
LOCK_DIR = 'LUXACRIS_LOCK_DIR'


def _env_value(env, name):
    """`name` in `env`, in any case (a process's environment as psutil reads it keeps the case it was set in)."""
    return next((value for key, value in env.items() if key.upper() == name), '')


def user_lock_dir(env=None):
    """The per-user folder of the locks: %LOCALAPPDATA%\\LuxAcris\\locks (of `env`, else of this process)."""
    base = _env_value(env or {}, 'LOCALAPPDATA') or os.environ.get('LOCALAPPDATA')
    return (Path(base) if base else Path.home() / 'AppData' / 'Local') / 'LuxAcris' / 'locks'


def lock_path(kind='gpu', env=None, create=False):
    """The lock `kind` ('gpu' or 'tests') of a process with environment `env` (default: this one's). `create`:
    make the folder when it is LUXACRIS_LOCK_DIR's or the per-user one (a lock's own switch names a lock whose
    folder its setter owns)."""
    env = os.environ if env is None else env
    switch, name = LOCKS[kind]
    own = _env_value(env, switch)
    if own:
        return Path(own)
    chosen = _env_value(env, LOCK_DIR)
    folder = Path(chosen or user_lock_dir(env))
    if create:
        folder.mkdir(parents=True, exist_ok=True)
        if not chosen:
            _warn_if_redirected(folder)
    return folder / name


_WARNED = set()


def _warn_if_redirected(folder):
    """A Microsoft Store Python sees %LOCALAPPDATA% redirected into its package's LocalCache: its locks are then
    not the other Pythons' and the two queue apart. Said once per folder (docs/dev/testing.md, "The locks")."""
    real = os.path.realpath(folder)
    if os.path.normcase(real) != os.path.normcase(os.path.abspath(folder)) and str(folder) not in _WARNED:
        _WARNED.add(str(folder))
        print(f'locked_run: the lock folder {folder} is redirected to {real} for this Python (a Microsoft Store '
              f'Python), so other Pythons do not queue with it; set {LOCK_DIR} to one folder for every Python',
              file=sys.stderr)


def _make_folder(lock):
    """Make the lock's folder when it is the shared one (LUXACRIS_LOCK_DIR's or the per-user folder), at its
    first use, not on import: a script that only asks player_in_front never writes into the profile. A lock's
    own switch names a lock whose folder its setter owns."""
    folder = Path(lock).parent
    chosen = _env_value(os.environ, LOCK_DIR)
    if os.path.normcase(os.path.abspath(folder)) == os.path.normcase(os.path.abspath(chosen or user_lock_dir())):
        folder.mkdir(parents=True, exist_ok=True)
        if not chosen:
            _warn_if_redirected(folder)


# The GPU lock without its own switch, and the one this process takes.
DEFAULT_LOCK = str(lock_path('gpu', {k: v for k, v in os.environ.items() if k.upper() != LOCKS['gpu'][0]}))
LOCK = lock_path('gpu')
POLL, RESUME_AFTER = 1.0, 5.0
UNKNOWN_AFTER = 1800.0      # s: a lock without a readable owner is cleared after this
# Its own DLL instances: ctypes.windll's are one object per process, so prototypes set there by another module
# (or another copy of this one, with its own RECT) would replace these, and these calls would raise ArgumentError.
k32, u32 = ctypes.WinDLL('kernel32'), ctypes.WinDLL('user32')
u32.GetForegroundWindow.restype = W.HWND
u32.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]

# By part of the process name: 'luxacris' is our core and launchers (luxacris-core.exe, LuxAcris.exe,
# LuxAcris-Browser.exe); 'mpv' also matches an older build's mpv-named core and launchers.
PLAYER_EXES = ('potplayer', 'mpv', 'vlc', 'mpc-hc', 'mpc-be', 'kodi', 'luxacris')   # common video players
# A video file's name, or one of our players' windows, idle or playing (a development run is
# pythonw.exe, so only its title tells). The local player titles a window 'Lux Acris', and
# '<file or disc> · Lux Acris' while it plays (a disc title has no extension); the browser player
# 'Lux Acris for the browser' whatever it plays (luxacris/brand.py; tests/test_launcher_scripts.py).
VIDEO_TITLE = re.compile(r'\.(mkv|mp4|m2ts|ts|webm|avi|mov|iso)\b'
                         r'|· Lux Acris$|^Lux Acris( for the browser)?$', re.I)
# Processes whose window titles never mean a player: Explorer titles a window after its folder,
# so a folder named 'Lux Acris' (Pictures\Lux Acris) or 'film.mkv' is not video; editors and terminals title
# theirs after a file or a command ('content.ts - Visual Studio Code', 'ffmpeg -i film.mkv').
NOT_PLAYER_EXES = ('explorer.exe', 'code.exe', 'cursor.exe', 'devenv.exe', 'notepad.exe', 'notepad++.exe',
                   'sublime_text.exe', 'windowsterminal.exe', 'openconsole.exe', 'conhost.exe', 'cmd.exe',
                   'powershell.exe', 'pwsh.exe', 'mintty.exe', 'bash.exe')


def player_title(exe, titles):
    """One of the titles of process exe's windows is a video's or one of our players' (VIDEO_TITLE),
    and exe is not a process whose titles are folder or file names (NOT_PLAYER_EXES), nor a browser: its
    titles are its pages' ('app.config.ts at main', a search for 'film.mkv'), and whether it plays is
    browser_playing's to say."""
    exe = (exe or '').lower()
    return exe not in NOT_PLAYER_EXES and not _is_browser(exe) and any(VIDEO_TITLE.search(t) for t in titles)


def alive(pid):
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    code = ctypes.c_ulong()
    k32.GetExitCodeProcess(h, ctypes.byref(code))
    k32.CloseHandle(h)
    return code.value == 259


def _titles(pid):
    """Titles of the visible top-level windows of a process."""
    out = []
    proc = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    def cb(hwnd, _):
        p = W.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and u32.IsWindowVisible(hwnd):
            t = ctypes.create_unicode_buffer(512)
            u32.GetWindowTextW(hwnd, t, 512)
            out.append(t.value)
        return True
    u32.EnumWindows(proc(cb), 0)
    return out


# ---- browsers: a browser in front counts as a player only while Windows reports a playing
# media session for it (GlobalSystemMediaTransportControlsSessionManager). An ordinary page about
# a film does not count; a paused video does not matter. If the media-session API cannot be read,
# a browser counts only when its window covers the whole monitor (fullscreen video).
# By image name (exactly: 'archiver.exe' is no Arc), with the parts of their media sessions' app IDs
# ('MSEdge', 'Microsoft.MicrosoftEdge...', Firefox's '308046B0AF4A39CB', 'ChromeBeta': _app_is).
BROWSERS = {'msedge.exe': ('msedge', 'microsoftedge'), 'chrome.exe': ('chrome',),
            'firefox.exe': ('firefox', '308046b0af4a39cb'), 'brave.exe': ('brave',), 'opera.exe': ('opera',),
            'vivaldi.exe': ('vivaldi',), 'arc.exe': ('arc', 'thebrowsercompany')}


def _app_is(app, names):
    """A media session's app ID belongs to one of `names`: one of its parts (split at every character that is
    not a letter or digit) is the name, or, for names of five letters or more, begins with it ('ChromeBeta',
    'MSEdgeDev'). So 'arc' is not 'search', nor 'vlc' 'vlcx'. A name with other characters ('mpc-hc64') is
    looked for in the ID without them."""
    app = (app or '').lower()
    parts = [p for p in re.split(r'[^a-z0-9]+', app) if p]
    for n in names:
        n = n.lower()
        if re.fullmatch(r'[a-z0-9]+', n):
            if any(p == n or (len(n) >= 5 and p.startswith(n)) for p in parts):
                return True
        elif len(re.sub(r'[^a-z0-9]', '', n)) >= 5 and re.sub(r'[^a-z0-9]', '', n) in re.sub(r'[^a-z0-9]', '', app):
            return True
    return False
MEDIA_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
$op = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()
$task = $asTask.MakeGenericMethod([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]).Invoke($null, @($op))
$null = $task.Wait(3000)
foreach ($s in $task.Result.GetSessions()) { "$($s.SourceAppUserModelId)|$($s.GetPlaybackInfo().PlaybackStatus)" }
'ok'
"""
_MEDIA_CACHE = [0.0, None]


def media_sessions(max_age=3.0):
    """[(app user model id, playback status)] of Windows' media sessions, or None when the API
    cannot be read. Cached for max_age seconds (one PowerShell call takes about 0.3 s), in this process and for
    every guard of the machine (SESSIONS_FILE beside the GPU lock, when its folder exists), so several waiting
    jobs make one call between them."""
    now = time.monotonic()
    if now - _MEDIA_CACHE[0] < max_age:
        return _MEDIA_CACHE[1]
    shared = _read_shared_sessions(max_age)
    if shared is not False:
        sessions, age = shared
        _MEDIA_CACHE[:] = [now - age, sessions]          # as old as the reading it is: no older than max_age
        return sessions
    try:
        out = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', MEDIA_PS], capture_output=True,
                             text=True, timeout=10, creationflags=0x08000000).stdout.splitlines()
        result = [tuple(line.rsplit('|', 1)) for line in out if '|' in line] if 'ok' in out else None
    except (OSError, subprocess.SubprocessError):
        result = None
    _MEDIA_CACHE[:] = [now, result]
    _write_shared_sessions(result)
    return result


SESSIONS_FILE = 'media-sessions.json'


def _shared_sessions_path():
    return Path(LOCK).parent / SESSIONS_FILE


def _read_shared_sessions(max_age):
    """(sessions, age in s) another guard read less than max_age s ago (sessions: a list, or None: unreadable
    then), or False when there are none that fresh."""
    try:
        data = json.loads(_shared_sessions_path().read_text(encoding='utf-8'))
        age = time.time() - float(data['at'])
        sessions = data['sessions']
        if not 0 <= age < max_age:
            return False
        return (None if sessions is None else [(str(a), str(s)) for a, s in sessions]), age
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _write_shared_sessions(sessions):
    path = _shared_sessions_path()
    if not path.parent.is_dir():
        return
    try:
        _atomic_file().write_text(path, json.dumps({'at': time.time(), 'sessions': sessions}))
    except OSError:
        pass


class RECT(ctypes.Structure):
    _fields_ = [('l', ctypes.c_long), ('t', ctypes.c_long), ('r', ctypes.c_long), ('b', ctypes.c_long)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [('cbSize', W.DWORD), ('rcMonitor', RECT), ('rcWork', RECT), ('dwFlags', W.DWORD)]


u32.MonitorFromWindow.restype = ctypes.c_void_p
u32.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
u32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
u32.GetWindowRect.argtypes = [W.HWND, ctypes.POINTER(RECT)]
u32.GetWindowRgnBox.argtypes = [W.HWND, ctypes.POINTER(RECT)]


def _monitor_rect(hwnd):
    """(left, top, right, bottom) of the monitor a window is on (the nearest one), or None."""
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    mon = u32.MonitorFromWindow(hwnd, 2)                            # MONITOR_DEFAULTTONEAREST
    if not (mon and u32.GetMonitorInfoW(mon, ctypes.byref(mi))):
        return None
    m = mi.rcMonitor
    return m.l, m.t, m.r, m.b


def _fullscreen(hwnd):
    """The window covers its whole monitor."""
    w, m = RECT(), _monitor_rect(hwnd)
    if not (u32.GetWindowRect(hwnd, ctypes.byref(w)) and m):
        return False
    return w.l <= m[0] and w.t <= m[1] and w.r >= m[2] and w.b >= m[3]


_SAID = set()


def say_once(key, text):
    """A notice on stderr, once per process (a fallback is never silent)."""
    if key not in _SAID:
        _SAID.add(key)
        if sys.stderr is not None:
            print(text, file=sys.stderr, flush=True)


def browser_playing(exe, hwnd, sessions=None, windows=None):
    """exe (lower-case image name) is a browser that Windows reports as playing media (without the
    media-session API, a fullscreen browser window, said once on stderr), or one of our players is
    playing on the browser's monitor (player_over_browser: Lux Acris for the browser plays a page's video
    in its own window over the page and pauses the page's video, so the browser itself plays nothing)."""
    names = BROWSERS.get((exe or '').lower())
    if names is None:
        return False
    sessions = media_sessions() if sessions is None else sessions
    if sessions is None:
        say_once('media', '[locked_run] Windows media sessions cannot be read (PowerShell / WinRT): a browser counts '
                          'as a video player only while its window is fullscreen or one of our players plays over it')
        if _fullscreen(hwnd):
            return True
    elif any(status == 'Playing' and _app_is(app, names) for app, status in sessions):
        return True
    return player_over_browser(hwnd, sessions, windows)


# ---- other apps in front that play: a player app no name or title tells (Plex, a store app such as Netflix
# or Movies & TV, which run inside ApplicationFrameHost.exe's window) counts while Windows reports a Playing
# media session of its own: the session's app ID is the process's (a packaged app's model ID) or names its
# image ('Plex.exe', 'tv.plex.desktop'). An app that plays music in front counts too (a session does not
# always say what it plays). Editors and terminals never count (NOT_PLAYER_EXES); browsers: browser_playing.
APP_SESSIONS_MAX_AGE = 10.0     # s: how old the media sessions may be for this check (browsers: 3 s)
FRAME_HOST = 'applicationframehost.exe'
k32.GetApplicationUserModelId.argtypes = [W.HANDLE, ctypes.POINTER(ctypes.c_uint32), W.LPWSTR]
k32.GetApplicationUserModelId.restype = ctypes.c_long


def _app_model_id(pid):
    """A packaged app's model ID ('4DF9E0F8.Netflix_...!Netflix.App') of process pid, or ''."""
    h = k32.OpenProcess(0x1000, False, pid)                         # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ''
    try:
        size = ctypes.c_uint32(256)
        buf = ctypes.create_unicode_buffer(size.value)
        return buf.value if k32.GetApplicationUserModelId(h, ctypes.byref(size), buf) == 0 else ''
    finally:
        k32.CloseHandle(h)


def app_playing(exe, pid, hwnd, sessions=None):
    """The app in front, neither a browser nor an editor or terminal, has a Playing media session of its own:
    one whose app ID is its process's model ID, or whose ID names its image (_app_is). For a store app's frame
    (ApplicationFrameHost.exe), the processes of its child windows are the app."""
    exe = (exe or '').lower()
    if not exe or exe in NOT_PLAYER_EXES or _is_browser(exe):
        return False
    pids = {pid}
    if exe == FRAME_HOST:
        pids |= {p for _, p in _window_pids(hwnd) if p and p != pid}
    stems = {e.rsplit('.', 1)[0] for e in [exe if exe != FRAME_HOST else ''] + [_exe_name(p) for p in pids - {pid}]
             if e}
    ids = {a.lower() for a in map(_app_model_id, pids) if a}
    sessions = media_sessions(max_age=APP_SESSIONS_MAX_AGE) if sessions is None else sessions
    if sessions is None:
        say_once('media-apps', '[locked_run] Windows media sessions cannot be read (PowerShell / WinRT): an app in '
                               'front counts as a video player only by its name or a window title')
        return False
    return any(status == 'Playing' and (app.lower() in ids or _app_is(app, stems)) for app, status in sessions)


# ---- players over a browser. Lux Acris for the browser (edge-extension/content.js) pauses and mutes the
# page's own <video> and plays it in the desktop player, a borderless click-through window placed over the
# page (luxacris/attached_overlay.py) that never becomes the foreground window. Its mpv runs with
# --media-controls=no (luxacris/backend.py), so Windows reports no media session for it either: the player's
# state is read from its mpv over mpv's JSON IPC pipe (--input-ipc-server on mpv's command line).
# Our test and benchmark players never count: they sit off-screen at (-10000, -10000) or are never shown.
Win = collections.namedtuple('Win', 'hwnd pid exe title rect')     # rect: what the window shows on screen
IPC_MAX_AGE = 1.0           # s: an mpv's playback state is read at most this often
IPC_TIMEOUT = 0.5           # s: an mpv that has not answered by then is unreadable
_EXE_CACHE, _IPC_PIPE_CACHE, _IPC_CACHE = {}, {}, {}
dwm = ctypes.WinDLL('dwmapi')
# The pipe calls get a kernel32 instance of their own, so their prototypes stay apart from k32's.
_pipe = ctypes.WinDLL('kernel32')
_pipe.CreateFileW.restype = W.HANDLE
_pipe.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
_pipe.PeekNamedPipe.argtypes = [W.HANDLE, ctypes.c_void_p, W.DWORD, ctypes.c_void_p, ctypes.POINTER(W.DWORD),
                                ctypes.c_void_p]
_pipe.ReadFile.argtypes = [W.HANDLE, ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD), ctypes.c_void_p]
_pipe.WriteFile.argtypes = [W.HANDLE, ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD), ctypes.c_void_p]
_pipe.CloseHandle.argtypes = [W.HANDLE]


def _shown_rect(hwnd):
    """(left, top, right, bottom) of what a top-level window shows, its window region applied; None
    when it shows nothing: hidden, minimized, cloaked (another virtual desktop) or an empty region."""
    if not u32.IsWindowVisible(hwnd) or u32.IsIconic(hwnd):
        return None
    cloaked = W.DWORD()
    if dwm.DwmGetWindowAttribute(W.HWND(hwnd), 14, ctypes.byref(cloaked), 4) == 0 and cloaked.value:
        return None                                                 # DWMWA_CLOAKED
    r, box = RECT(), RECT()
    if not u32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    kind = u32.GetWindowRgnBox(hwnd, ctypes.byref(box))             # 0 no region, 1 empty, 2/3 a region
    if kind == 1:
        return None
    if kind in (2, 3):
        return max(r.l, r.l + box.l), max(r.t, r.t + box.t), min(r.r, r.l + box.r), min(r.b, r.t + box.b)
    return r.l, r.t, r.r, r.b


def _windows():
    """[Win] of the top-level windows of this desktop that show something (_shown_rect)."""
    out, proc = [], ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    def cb(hwnd, _):
        rect = _shown_rect(hwnd)
        if rect:
            pid = W.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            key = hwnd, pid.value               # a live (window, process) pair keeps its image name
            if key not in _EXE_CACHE:
                if len(_EXE_CACHE) > 512:
                    _EXE_CACHE.clear()
                _EXE_CACHE[key] = _exe_name(pid.value)
            title = ctypes.create_unicode_buffer(512)
            u32.GetWindowTextW(hwnd, title, 512)
            out.append(Win(hwnd, pid.value, _EXE_CACHE[key], title.value, rect))
        return True
    u32.EnumWindows(proc(cb), 0)
    return out


def _window_pids(hwnd):
    """{(child window, pid)} of the windows inside a top-level window: mpv draws into a child window
    of our player's window (--wid), from its own process."""
    out, proc = set(), ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    def cb(child, _):
        pid = W.DWORD()
        u32.GetWindowThreadProcessId(child, ctypes.byref(pid))
        out.add((child, pid.value))
        return True
    u32.EnumChildWindows(hwnd, proc(cb), 0)
    return out


class UNICODE_STRING(ctypes.Structure):
    _fields_ = [('Length', ctypes.c_ushort), ('MaximumLength', ctypes.c_ushort), ('Buffer', ctypes.c_void_p)]


def _cmdline(pid):
    """Process pid's command line as one string ('' if unknown): psutil's, or ntdll's
    ProcessCommandLineInformation where psutil is missing (an interpreter without it)."""
    if psutil is not None:
        try:
            return subprocess.list2cmdline(psutil.Process(pid).cmdline())
        except (psutil.Error, ValueError, OSError):
            return ''
    h = k32.OpenProcess(0x1000, False, pid)                         # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ''
    try:
        nt, size = ctypes.windll.ntdll.NtQueryInformationProcess, W.ULONG(0)
        nt(W.HANDLE(h), 60, None, 0, ctypes.byref(size))
        if not size.value:
            return ''
        buf = ctypes.create_string_buffer(size.value)
        if nt(W.HANDLE(h), 60, buf, size, ctypes.byref(size)) != 0:
            return ''
        s = UNICODE_STRING.from_buffer(buf)
        return ctypes.wstring_at(s.Buffer, s.Length // 2) if s.Buffer else ''
    finally:
        k32.CloseHandle(h)


IPC_ARG = re.compile(r'--input-ipc-server=("?)([^"\s]+)\1')


def _ipc_pipes(hwnd, pid):
    """mpv IPC pipes of the processes drawing in window hwnd (its own process pid, and the processes
    of its child windows): the --input-ipc-server value of each command line. Cached per
    (window, process) pair, whose command line cannot change."""
    pipes = []
    for key in sorted({(hwnd, pid)} | _window_pids(hwnd), key=lambda k: k[1]):
        if key not in _IPC_PIPE_CACHE:
            if len(_IPC_PIPE_CACHE) > 512:
                _IPC_PIPE_CACHE.clear()
            m = IPC_ARG.search(_cmdline(key[1]))
            _IPC_PIPE_CACHE[key] = m.group(2) if m else None
        if _IPC_PIPE_CACHE[key] and _IPC_PIPE_CACHE[key] not in pipes:
            pipes.append(_IPC_PIPE_CACHE[key])
    return pipes


def _child_area(hwnd):
    """Pixels a window shows (0 when hidden): which child is the player's picture."""
    r = RECT()
    if not u32.IsWindowVisible(hwnd) or not u32.GetWindowRect(hwnd, ctypes.byref(r)):
        return 0
    return max(0, r.r - r.l) * max(0, r.b - r.t)


def _main_pipes(hwnd, pid):
    """[the IPC pipe of the mpv that shows the window's picture], or []: of the processes drawing in window hwnd
    (_ipc_pipes), the one whose window is largest; none when every such window shows nothing (the video surface
    hidden: which mpv is the main one cannot be told). A shader warm-up runs its own mpv, playing and unpaused, in
    a 16x16 child of the player's video surface (luxacris/shader_warmup.py); it is not the user's video."""
    keys = sorted({(hwnd, pid)} | _window_pids(hwnd), key=lambda k: k[1])
    _ipc_pipes(hwnd, pid)                                           # fills _IPC_PIPE_CACHE for these keys
    found = [(_child_area(k[0]), _IPC_PIPE_CACHE.get(k)) for k in keys if _IPC_PIPE_CACHE.get(k)]
    best = max(found, key=lambda f: f[0]) if found else None
    return [best[1]] if best and best[0] > 0 else []


def _mpv_query(pipe, timeout=None):
    """{'pause': …, 'idle-active': …} from the mpv whose JSON IPC server is the named pipe `pipe`, or
    None when it cannot be read within timeout (default IPC_TIMEOUT). mpv serves every client on its own
    pipe instance, so this extra client does not disturb the player's connection; it never blocks for
    long: replies are polled with PeekNamedPipe."""
    timeout = IPC_TIMEOUT if timeout is None else timeout
    h = _pipe.CreateFileW(pipe, 0xC0000000, 0, None, 3, 0, None)     # GENERIC_READ | GENERIC_WRITE, OPEN_EXISTING
    if not h or h == W.HANDLE(-1).value:
        return None
    want = {7101: 'pause', 7102: 'idle-active'}
    got, data = {}, b''
    try:
        req = b''.join(b'{"command": ["get_property", "%s"], "request_id": %d}\n' % (v.encode(), k)
                       for k, v in want.items())
        done = W.DWORD()
        if not _pipe.WriteFile(h, req, len(req), ctypes.byref(done), None) or done.value != len(req):
            return None
        end = time.monotonic() + timeout
        while len(got) < len(want) and time.monotonic() < end:
            avail = W.DWORD()
            if not _pipe.PeekNamedPipe(h, None, 0, None, ctypes.byref(avail), None):
                return None
            if not avail.value:
                time.sleep(0.005)
                continue
            buf = ctypes.create_string_buffer(min(avail.value, 65536))
            if not _pipe.ReadFile(h, buf, len(buf), ctypes.byref(done), None):
                return None
            data += buf.raw[:done.value]
            *lines, data = data.split(b'\n')
            for line in lines:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get('request_id') in want and msg.get('error') == 'success':
                    got[want[msg['request_id']]] = msg.get('data')
    finally:
        _pipe.CloseHandle(h)
    return got if len(got) == len(want) else None


def mpv_playing(pipe, max_age=None):
    """The mpv behind IPC pipe `pipe` is playing (a file loaded, not paused): True / False, or None when
    it cannot be read. Cached for max_age seconds (default IPC_MAX_AGE)."""
    now, max_age = time.monotonic(), IPC_MAX_AGE if max_age is None else max_age
    hit = _IPC_CACHE.get(pipe)
    if hit and now - hit[0] < max_age:
        return hit[1]
    state = _mpv_query(pipe)
    result = None if state is None else (state['pause'] is False and state['idle-active'] is False)
    if len(_IPC_CACHE) > 64:
        _IPC_CACHE.clear()
    _IPC_CACHE[pipe] = (now, result)
    return result


OUR_TITLE = re.compile(r'Lux Acris', re.I)     # within VIDEO_TITLE: one of our players' windows


def _overlap(a, b):
    return a is not None and b is not None and min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def _is_player(win):
    return (any(name in win.exe for name in PLAYER_EXES) or player_title(win.exe, [win.title])) \
        and win.exe not in NOT_PLAYER_EXES


def player_over_browser(hwnd, sessions=None, windows=None):
    """One of the players (PLAYER_EXES, or a window titled as a video or one of ours: player_title)
    shows a window on the monitor of the browser window hwnd, and plays. A window counts only while it
    shows something on that monitor: never hidden, minimized, cloaked or off-screen ones (our tests
    and benchmarks park theirs at -10000). Whether it plays: its mpv's IPC (mpv_playing: our players;
    the window's own process and the processes of its child windows); else a media session of its
    process (sessions: media_sessions(), read only when needed). A window of ours (titled 'Lux Acris …')
    whose state cannot be read counts as playing, said once; another player's does not."""
    try:
        return _player_over_browser(hwnd, sessions, windows)
    except (OSError, ValueError, ctypes.ArgumentError) as e:     # never stops the guard; said, not hidden
        say_once('overlay', f'[locked_run] players over the browser cannot be checked ({e!r}): only the browser media '
                            'session counts')
        return False


def _player_over_browser(hwnd, sessions, windows=None):
    monitor = _monitor_rect(hwnd)
    if not monitor:
        return False
    return _players_playing(monitor, hwnd, sessions, windows)


def _monitor_rects():
    """[(left, top, right, bottom)] of every monitor (EnumDisplayMonitors)."""
    out, proc = [], ctypes.WINFUNCTYPE(W.BOOL, W.HMONITOR, W.HDC, ctypes.POINTER(RECT), W.LPARAM)

    def cb(mon, dc, rect, _):
        r = rect.contents
        out.append((r.l, r.t, r.r, r.b))
        return True
    u32.EnumDisplayMonitors(None, None, proc(cb), 0)
    return out


def _on_monitor(rect, monitors):
    """The rectangle shows on one of the monitors (not only inside their bounding box: an L-shaped layout has
    an empty corner, and tests park their windows at (-10000, -10000))."""
    return any(_overlap(rect, m) for m in monitors)


def _is_browser(exe):
    return (exe or '').lower() in BROWSERS


def _own_pids():
    """The processes whose windows are the job's own, never the user's player: this process, its descendants and
    the processes of the job it runs (run()'s Tree, io_guard's: also those whose parent has exited). A test that
    plays a clip in a window of its own must not pause itself: its suspended tree would hold the GPU lock for
    ever, its window frozen in front of the user."""
    pids = {os.getpid()}
    try:
        pids.update(p.pid for p in _winjob().descendants(psutil, psutil.Process(os.getpid())))
    except Exception:                            # noqa: BLE001 - no psutil, or a process gone meanwhile
        pass
    tree = _TREE[0]
    if tree is not None:
        try:
            pids.update(p.pid for p in tree.procs())
        except Exception:                        # noqa: BLE001 - the tree's processes are read again next time
            pass
    return pids


def player_on_screen(sessions=None, windows=None, own=None):
    """A window of our players, or another window with a playing mpv that has an IPC pipe, plays on one of
    the monitors, whatever window is in front: a video may play while another window has the focus, which the
    foreground rule alone misses. Playing is read from the mpv that shows the window's picture (_main_pipes); a window
    of ours whose mpv does not answer counts, one with no mpv (exited, never started) does not; a window of ours
    seen playing keeps counting while hidden (_hidden_player), never while minimized.
    Not counted here: a browser behind other windows (its Playing media
    session cannot tell video from music in a background tab), and other players without an IPC pipe (their
    media session is read only while they or a browser are in front)."""
    try:
        monitors = _monitor_rects()
        return bool(monitors) and _players_playing(monitors, None, sessions, windows, anywhere=True, own=own)
    except Exception as e:                       # noqa: BLE001 - never stops the guard; said, not hidden
        say_once('onscreen', f'[locked_run] players on screen cannot be checked ({e!r}): only the window in front counts')
        return False


def _players_playing(monitor, hwnd, sessions, windows=None, anywhere=False, own=None):
    """monitor: the browser's monitor rect, or (anywhere) the list of all monitor rects. own: the job's own
    processes (_own_pids), whose windows never count."""
    now, shown = time.monotonic(), set()
    own = _own_pids() if own is None else own
    for win in (_windows() if windows is None else windows):
        shown.add(win.hwnd)
        if win.hwnd == hwnd or win.pid in own or not _is_player(win):
            continue
        if anywhere:
            if _is_browser(win.exe) or not _on_monitor(win.rect, monitor):
                continue
        elif not _overlap(win.rect, monitor):
            continue
        ours = bool(VIDEO_TITLE.search(win.title) and OUR_TITLE.search(win.title))
        pipes = _main_pipes(win.hwnd, win.pid)
        states = [mpv_playing(p) for p in pipes]
        if any(states):
            _SEEN[win.hwnd] = Seen(win.pid, tuple(pipes), None if anywhere else monitor, now)
            return True
        if False in states:
            continue
        if pipes:                                # an mpv that does not answer
            if ours:
                say_once(('state', win.title), f'[locked_run] cannot read whether {win.title!r} ({win.exe}) is playing: '
                                               f'it counts as playing while it is on screen')
                _SEEN[win.hwnd] = Seen(win.pid, tuple(pipes), None if anywhere else monitor, now)
                return True
            continue
        if ours or anywhere:
            continue        # ours without an mpv (it exited or never started) never counts; others: in front only
        stem = win.exe.rsplit('.', 1)[0]
        sessions = media_sessions() if sessions is None else sessions
        mine = [status for app, status in (sessions or ()) if stem and _app_is(app, (stem,))]
        if 'Playing' in mine:
            return True
    return _hidden_player(None if anywhere else monitor, shown, now)


# A window of ours that played over the browser keeps counting while its overlay is hidden. The attached
# player hides itself whenever the page reports it is not visible, sends no frame for 2 s, reloads or changes
# full screen (luxacris/attached_overlay.py:track), while its mpv plays on: so jobs stay paused, since GPU work
# beside playback can end in display-driver timeouts. Test players
# never count: they are never shown on the browser's monitor, so they are never seen here.
Seen = collections.namedtuple('Seen', 'pid pipes monitor at')     # at: when it last counted while shown
UNREADABLE_HIDDEN = 60.0    # s: a hidden window of ours whose state cannot be read counts this long after it was shown
_SEEN = {}


def _window_pid(hwnd):
    """pid of the process owning top-level window hwnd, 0 when the window is gone."""
    if not u32.IsWindow(W.HWND(hwnd)):
        return 0
    pid = W.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _windows_or_none():
    """_windows(), or None when it fails (each check then reads it itself and says its own error)."""
    try:
        return _windows()
    except Exception:                            # noqa: BLE001
        return None


def _minimized(hwnd):
    return bool(u32.IsIconic(hwnd))


def _hidden_player(monitor, shown, now):
    """A window of ours that counted as playing (_SEEN) and shows nothing now (the attached overlay hides itself)
    still counts while it exists (same process) and its mpv plays; while its state cannot be read, for
    UNREADABLE_HIDDEN seconds after it last counted on screen. Paused, idle, closed, minimized (the user put it
    away: a minimized window never counts, seen before or not), or shown again without counting: forgotten.
    monitor: the browser's monitor (over the browser: a window seen there), or None (player_on_screen)."""
    for hwnd, seen in list(_SEEN.items()):
        if hwnd in shown or _window_pid(hwnd) != seen.pid or _minimized(hwnd):
            del _SEEN[hwnd]                     # on screen it is judged above; gone or put away is gone
            continue
        if monitor is not None and seen.monitor is not None and not _overlap(seen.monitor, monitor):
            continue                            # the browser in front is on another monitor
        states = [mpv_playing(p) for p in seen.pipes]
        if any(states):
            return True
        if False in states:
            del _SEEN[hwnd]                     # paused or idle: the jobs resume (RESUME_AFTER)
            continue
        if now - seen.at < UNREADABLE_HIDDEN:
            return True
        del _SEEN[hwnd]
    return False


# ---- after a display-driver reset. A GPU timeout (TDR) leaves a live dump that Windows Error Reporting reports
# in the Application log (event 1001: ...\LiveKernelReports\WATCHDOG\WATCHDOG-<yyyymmdd>-<hhmm>.dmp, and AMD's
# AMD_WATCHDOG-...). Timeouts come in runs: GPU work started again at once after one makes the next one likely,
# and a few in a row can lose the display or hang the PC. GPU work waits RESET_HOLD after the newest one. WER
# also re-sends old reports, so the dump's own time counts, not the event's.
RESET_HOLD = 600.0          # s after the minute of the newest display-driver timeout
RESET_MAX_AGE = 15.0        # s: the Application log is read at most this often (about 0.1 s per read)
LIVEDUMP = re.compile(r'LiveKernelReports\\(?:WATCHDOG|AMD_WATCHDOG)\\\w+-(\d{8}-\d{4})\.dmp', re.I)
_RESET_CACHE = [float('-inf'), None]


def _local_minute(stamp):
    """Epoch seconds of a dump's local 'yyyymmdd-hhmm'. In the hour that repeats when daylight-saving time ends
    the name fits two instants: the later one, which holds GPU work longer."""
    fields = time.strptime(stamp, '%Y%m%d-%H%M')
    fits = []
    for dst in (0, 1):
        t = time.mktime(fields[:8] + (dst,))
        if time.localtime(t)[:5] == fields[:5]:
            fits.append(t)
    return max(fits) if fits else time.mktime(fields)


def _reset_dumps(span):
    """Epoch seconds of the minutes of the display-driver timeout dumps that Windows Error Reporting logged in the
    last `span` seconds (event 1001). Raises OSError when the log cannot be read."""
    query = ("*[System[Provider[@Name='Windows Error Reporting'] and (EventID=1001) "
             f"and TimeCreated[timediff(@SystemTime) <= {int(span * 1000)}]] and EventData[Data='LiveKernelEvent']]")
    count = 200 if span <= RESET_HOLD + 300 else 20000          # every live-kernel report since t0, not the newest 200
    # WER re-sends old reports, so a long span can hold thousands of events (seconds to read); the timeout grows
    # with the span, and a timeout is said by the caller (an unreadable log)
    timeout = 10 + min(110, 2 * span / 86400)
    try:
        out = subprocess.run(['wevtutil', 'qe', 'Application', f'/q:{query}', '/f:text', '/rd:true', f'/c:{count}'],
                             capture_output=True, text=True, errors='replace', timeout=timeout, creationflags=0x08000000)
    except subprocess.SubprocessError as e:
        raise OSError(f'wevtutil: {e}') from e
    if out.returncode != 0:
        raise OSError(f'wevtutil exit {out.returncode}: {out.stderr.strip()[:200]}')
    return [_local_minute(s) for s in LIVEDUMP.findall(out.stdout)]


def last_gpu_reset(max_age=None):
    """Epoch seconds of the minute of the newest display-driver timeout within RESET_HOLD (plus a minute), 0 when
    there is none, None when the log cannot be read (said once). Cached for max_age s (default RESET_MAX_AGE)."""
    now, max_age = time.monotonic(), RESET_MAX_AGE if max_age is None else max_age
    if now - _RESET_CACHE[0] < max_age:
        return _RESET_CACHE[1]
    try:
        horizon = time.time() - RESET_HOLD - 60
        result = max((t for t in _reset_dumps(RESET_HOLD + 300) if t >= horizon), default=0)
    except (OSError, ValueError) as e:
        say_once('reset-hold', f'[locked_run] display-driver resets cannot be read from the Application log ({e}): '
                               'GPU work does not wait after a GPU timeout, and a job on the GPU at one is not '
                               'stopped')
        result = None
    _RESET_CACHE[:] = [now, result]
    return result


RESETS_UNREAD = 'a job that died is not restarted for a lost GPU context'      # gpu_resets_since's default `then`


def gpu_resets_since(t0, then=RESETS_UNREAD):
    """Minutes (epoch seconds) of the display-driver timeouts from t0 on (the dump names the minute only, so a
    timeout in t0's minute counts), oldest first; None when the log cannot be read (said once per `then`: what
    the caller does without them). A job that died across one lost its GPU context: restartable from its
    checkpoint, not a dead job. Not cached."""
    try:
        floor = t0 - t0 % 60
        return sorted({t for t in _reset_dumps(max(0.0, time.time() - t0) + 300) if t >= floor})
    except (OSError, ValueError) as e:
        say_once(f'reset-since {then}', f'[locked_run] display-driver resets cannot be read from the Application '
                                        f'log ({e}): {then}')
        return None


def gpu_reset_hold():
    """Why GPU work must wait now ('' when it need not): a display-driver timeout less than RESET_HOLD ago."""
    return _hold_text(last_gpu_reset())


def _hold_text(t):
    """gpu_reset_hold's text for t, the minute of the newest timeout (last_gpu_reset: 0 none, None unreadable)."""
    if not t:
        return ''
    until = t + 60 + RESET_HOLD             # the dump's name has the minute only: count from that minute's end
    if time.time() >= until:
        return ''
    clock = lambda s: time.strftime('%H:%M', time.localtime(s))     # noqa: E731
    return f'display driver reset (GPU timeout) at {clock(t)}: GPU work waits until {clock(until)}'


def _exe_name(pid):
    """Lower-case image name of process pid ('' if unknown): psutil's, or Win32's where psutil is missing."""
    if psutil is not None:
        try:
            return psutil.Process(pid).name().lower()
        except (psutil.Error, ValueError):
            return ''
    buf, size = ctypes.create_unicode_buffer(512), W.DWORD(512)
    h = k32.OpenProcess(0x1000, False, pid)                         # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ''
    try:
        ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
    finally:
        k32.CloseHandle(h)
    return buf.value.rsplit('\\', 1)[-1].lower() if ok else ''


def player_in_front():
    """A video player is the foreground window: a known player process, or a foreground
    process with a window titled after a video or as one of our players (player_title: our
    players title theirs '<file or disc> · Lux Acris' or 'Lux Acris …'; their control overlays
    have no title of their own; never an Explorer folder window, never a browser's page title), or a browser
    that is playing media or has one of our players playing over it (browser_playing, player_over_browser:
    Lux Acris for the browser), or another app with a Playing media session of its own (app_playing).
    Despite the name, also a player playing in a window on any monitor while another window is in front
    (player_on_screen). A window of the job's own processes (_own_pids) is never a player here: the job's own
    test player in front or on screen does not pause it."""
    hwnd = u32.GetForegroundWindow()
    pid = W.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    own = _own_pids()
    if pid.value in own:
        return player_on_screen()                # its own players never count there either
    exe = _exe_name(pid.value)
    if any(name in exe for name in PLAYER_EXES):
        return True
    windows = _windows_or_none() if _is_browser(exe) else None     # one window list for both checks below
    if browser_playing(exe, hwnd, windows=windows):
        return True
    title = ctypes.create_unicode_buffer(512)
    u32.GetWindowTextW(hwnd, title, 512)
    return (player_title(exe, [title.value] + _titles(pid.value)) or app_playing(exe, pid.value, hwnd)
            or player_on_screen(windows=windows))


def _runs_locked_run(name, cmd):
    """A Python process running this script: locked_run.py is its first or second argument."""
    return 'python' in (name or '').lower() and any(Path(c).name == 'locked_run.py' for c in (cmd or [])[1:3])


def _ppid_map():
    """{pid: parent pid} of every process from one system call (psutil's own Windows map), or None where it is
    not there (another platform or psutil, a stand-in in tests): callers then ask psutil per process.
    psutil's Process.parent() takes this whole map on every call, so one look at the queue (a parent walk for
    each running locked_run) costs about a second of CPU on a loaded machine with dozens of them; one
    map per look makes that one call."""
    try:
        return dict(psutil._psplatform.cext.ppid_map())
    except Exception:                       # noqa: BLE001 - the per-process way still works
        return None


def _parent(p, ppids=None):
    """p.parent(): p's parent, or None when it has none or its pid now belongs to a process younger than p
    (psutil's rule); from the map when there is one (_ppid_map)."""
    if ppids is None:
        return p.parent()
    ppid = ppids.get(p.pid)
    if ppid is None or ppid == p.pid or p.pid == 0:
        return None
    try:
        parent = psutil.Process(ppid)
        return parent if parent.create_time() <= p.create_time() else None
    except psutil.NoSuchProcess:
        return None


def _ancestors(p, ppids=None):
    """pids of p's ancestors (p.parents())."""
    if ppids is None:
        return {q.pid for q in p.parents()}
    out, q = set(), _parent(p, ppids)
    while q is not None and q.pid not in out:
        out.add(q.pid)
        q = _parent(q, ppids)
    return out


def _descendants(p, ppids=None):
    """pids of p's descendants, each started no earlier than its parent (winjob.descendants); from the map when
    there is one."""
    if ppids is None:
        return {q.pid for q in _winjob().descendants(psutil, p)}
    kids = collections.defaultdict(list)
    for pid, ppid in ppids.items():
        if pid != ppid:
            kids[ppid].append(pid)
    out, todo = set(), [p]
    while todo:
        parent = todo.pop()
        for pid in kids.get(parent.pid, ()):
            if pid in out:
                continue
            try:
                child = psutil.Process(pid)
                if parent.create_time() <= child.create_time():
                    out.add(pid)
                    todo.append(child)
            except psutil.NoSuchProcess:
                continue
    return out


def _chain_top(p, ppids=None):
    """The topmost process of p's locked_run chain: p's ancestors while they run locked_run.py too.
    A venv's python.exe is a launcher that runs the real interpreter (python3.12.exe) as its child
    with the same command line, so one locked_run is two processes, and the launcher is the top."""
    top, seen = p, {p.pid}
    while True:
        try:
            parent = _parent(top, ppids)   # None when the parent pid now belongs to a younger process
            if parent is None or parent.pid in seen or not _runs_locked_run(parent.name(), parent.cmdline()):
                return top
        except psutil.Error:
            return top
        seen.add(parent.pid)
        top = parent


# ---- the queue: priority classes. In strict first-come order, a test run that takes minutes can wait far longer
# behind a row of short jobs. Each waiter has a class:
#   gate   test_tiers.py and pytest runs (a change's tests), inferred from the command;
#   probe  short jobs, the default.
# A waiter goes before another when its class ranks higher; first come, first served within a class. Fairness:
# a probe that has waited AGE_LIMIT['probe'] ranks with the gates, by its waiting time, so a stream of gates
# delays it but never starves it.
# There is no queue process: each waiter writes a ticket, <lock>.queue/<pid>.json (class, waiting since, state),
# and decides from the tickets by the same rule, so every waiter computes the same order. A waiter whose ticket
# cannot be written decides by its class all the same, unseen by the others (said). Tests: tests/test_gpu_queue.py.
#
# The extension point. A wrapper of this script for the same lock (a script that runs this file's code in a module
# of its own and then replaces some of its names) may add classes and act on its job while it runs. It replaces:
#   CLASSES, RANK, AGE_LIMIT   the classes (a higher RANK waits longer) and their waiting limits;
#   Entry, entry_of, make_ticket, ticket_taken, order_key   a waiter, its ticket and its place in the order
#                              (order_key sees every waiter of the look: `pool`);
#   _enter_queue, _leave_queue  this locked_run's ticket as it enters and leaves the queue;
#   during_run, after_run      called with run()'s RunState at each poll, and when run() ends while its command
#                              still runs (an interruption);
#   keep_at_timeout            the pids of the job's processes that live on at a display-driver timeout (the
#                              others are ended and the job is held; none: the whole job is stopped);
#   holder_note, waiter_note   what status says of a holder's and a waiter's class.
# A ticket of a class this copy does not know (a wrapper's) ranks after every class it knows: its waiters never
# wait for one, and status lists it.
CLASSES = ('gate', 'probe')
RANK = {'gate': 0, 'probe': 1}
AGE_LIMIT = {'probe': 20 * 60.0}   # s of waiting after which a waiter ranks with the gates
CLASS = 'probe'             # this locked_run's class: main() sets it (--class, else infer_class)
Entry = collections.namedtuple('Entry', 'pid cls since fifo name kind')
# kind: 'locked_run' (this script's ticket) or 'in-process' (jobs/gpulock.py's)
_ME = {}                    # this locked_run's ticket while it waits or holds the lock
_UNSAVED = []               # [True] while the last write of _ME failed (written again each poll)


def infer_class(cmd):
    """The class of a command run without --class: 'gate' for scripts/test_tiers.py and pytest (a change's
    tests and test files), else 'probe'."""
    cmd = [str(c) for c in cmd or []]
    for i, c in enumerate(cmd):             # also behind a wrapper: fgwatch.py -- python scripts/test_tiers.py
        base, before = Path(c).name.lower(), cmd[i - 1] if i else '--'
        if base == 'test_tiers.py' or (c == 'pytest' and before == '-m') \
                or (base in ('pytest', 'pytest.exe', 'py.test', 'py.test.exe') and before == '--'):
            return 'gate'
    return 'probe'


def _split_args(args):
    """({option: value}, [name ...], command) of locked_run's arguments: <name> -- <command>, with --class C and
    --limit S before or after the name (also as --class=C); --status is the first argument alone."""
    args = list(args)
    cut = args.index('--') if '--' in args else len(args)
    head, cmd, opts, rest = args[:cut], args[cut + 1:], {}, []
    i = 0
    while i < len(head):
        a = head[i]
        key, eq, value = a.partition('=')
        if a in ('--class', '--limit') and i + 1 < len(head):
            opts[a], i = head[i + 1], i + 2
            continue
        if eq and key in ('--class', '--limit'):
            opts[key] = value
        else:
            rest.append(a)
        i += 1
    return opts, rest, cmd


def _rank(e, now):
    """0 gate, 1 probe (RANK; a class not known here ranks after every known one); 0 once it has waited its class's
    AGE_LIMIT."""
    limit = AGE_LIMIT.get(e.cls)
    if limit is not None and now - e.since >= limit:
        return 0                                            # waited long enough: ranks with the gates
    return RANK.get(e.cls, max(RANK.values()) + 1)


def order_key(e, now, pool=()):
    """A strict total order of the waiters: rank, then waiting since, start, pid. pool: every waiter of the look
    (the extension point's; unused here)."""
    return _rank(e, now), e.since, e.fifo, e.pid


def ahead_of(me, others, now, ctx=()):
    """[the waiters of `others` that go before `me`] (others: every other waiter for the lock, never the owner), by
    order_key. ctx: every waiting ticket of the lock, also those `others` leaves out (the asker's own process tree),
    so that order_key's pool is the same in every waiter's view."""
    pool = list(others) + [me] + list(ctx)
    mine = order_key(me, now, pool)
    return [e for e in others if order_key(e, now, pool) < mine]


def queue_order(entries, now, ctx=()):
    """[(entry, races)] in the order the waiters will take the lock if nothing changes: each step, of the waiters
    that wait for nobody left (ahead_of from their own view), the first by order_key. races: more than one waited
    for nobody at the first step (they race for the lock). ctx: waiting tickets left out of entries (ahead_of)."""
    left, out = list(entries), []
    ctx = [c for c in ctx if c.pid not in {e.pid for e in entries}]
    while left:
        free = [e for e in left if not ahead_of(e, [o for o in left if o is not e], now, ctx)]
        pool = left + ctx
        if not free:                                        # never expected: say it rather than loop
            out += [(e, None) for e in sorted(left, key=lambda e: order_key(e, now, pool))]
            break
        nxt = min(free, key=lambda e: order_key(e, now, pool))
        out.append((nxt, len(free) > 1 and not out))
        left.remove(nxt)
    return out


def queue_dir(lock=None):
    """Where the waiters' tickets live: <lock>.queue beside the lock (LUXACRIS_GPU_LOCK moves both)."""
    lock = Path(lock or LOCK)
    return lock.parent / (lock.name + '.queue')


def make_ticket(name, cls, kind, pid, create, since, fifo, owner_pid=None):
    return {'v': 2, 'pid': pid, 'create': create, 'owner_pid': owner_pid or pid, 'kind': kind, 'name': name,
            'cls': cls, 'since': since, 'fifo': fifo, 'state': 'waiting', 'held_since': None}


def ticket_taken(t, now=None):
    """The ticket once its waiter holds the lock."""
    now = time.time() if now is None else now
    return dict(t, state='holding', held_since=now)


def _ticket_alive(t):
    """The ticket's process still runs: its pid, created when the ticket says (not a reused pid). A process
    whose start cannot be read (access denied) counts as alive: its ticket is never pruned on a guess."""
    try:
        return abs(psutil.Process(int(t['pid'])).create_time() - float(t['create'])) < 1.0
    except Exception as e:                  # noqa: BLE001 - gone, or a malformed ticket: not alive
        return isinstance(e, getattr(psutil, 'AccessDenied', ()))


def _read_json(path, tries=5):
    for _ in range(tries):
        try:
            return json.loads(path.read_text())
        except FileNotFoundError:
            return None
        except (OSError, ValueError):       # being replaced (a sharing violation) or half read: look again
            time.sleep(0.01)
    return None


def read_tickets(lock=None, alive=True):
    """{pid: ticket} of the lock's queue (only those whose process still runs, with alive)."""
    out = {}
    try:
        paths = list(queue_dir(lock).glob('*.json'))
    except OSError:
        return out
    for path in paths:
        t = _read_json(path)
        if isinstance(t, dict) and t.get('v') == 2 and isinstance(t.get('cls'), str) and (
                not alive or _ticket_alive(t)):
            out[int(t['pid'])] = t
    return out


def write_ticket(t, lock=None):
    """Write ticket t (atomically: a temporary file, then a rename); True when written. Tickets of processes that
    have exited are removed on the way (a job killed before it could remove its own)."""
    q = queue_dir(lock)
    path = q / f"{t['pid']}.json"
    try:
        _make_folder(q)
        q.mkdir(exist_ok=True)
        # A reader has it open for a moment: tried 20 times. The temporary file by the pid alone, which
        # _prune removes with the ticket.
        _atomic_file().write_text(path, json.dumps(t), temp=q / f"{t['pid']}.json.tmp", tries=20, wait_s=0.05)
    except OSError:
        return False
    _prune(q, keep=t['pid'])
    return True


def _prune(q, keep):
    """Remove the tickets of processes that have exited, and any other file of the queue folder named after a pid
    (<pid>.<suffix>: a temporary ticket, or a wrapper's) once it is 10 min old and its process has exited."""
    for path in q.glob('*'):
        try:
            if path.suffix == '.json':
                t = _read_json(path)
                if isinstance(t, dict) and int(t.get('pid', -1)) != keep and not _ticket_alive(t):
                    path.unlink()
            elif time.time() - path.stat().st_mtime > 600:
                pid = int(path.name.split('.')[0])
                if not psutil.pid_exists(pid):
                    path.unlink()
        except (OSError, ValueError, TypeError, psutil.Error):
            continue


def remove_ticket(pid, lock=None):
    for name in (f'{pid}.json', f'{pid}.json.tmp'):
        try:
            (queue_dir(lock) / name).unlink()
        except OSError:
            pass


def _owner_pid(lock=None):
    return parse_owner(read_owner(lock))[0]


def _owner_skip(lock, ppids=None):
    """pids of the lock's owner, its process tree and its ancestors: no waiters."""
    pid = _owner_pid(lock)
    if pid is None:
        return set()
    try:
        owner = psutil.Process(pid)
        return _descendants(owner, ppids) | _ancestors(owner, ppids) | {pid}
    except (OSError, psutil.Error):
        return set()


def waiters(lock=None, skip=(), tickets=None, ppids=None):
    """[Entry] of the processes waiting for the lock (their tickets), leaving out the pids in skip (the owner's
    tree, the asker). tickets: as read before (else read now)."""
    return ticket_entries(read_tickets(lock or LOCK) if tickets is None else tickets, skip)


def entry_of(t):
    """The Entry of a waiting ticket."""
    return Entry(int(t['pid']), t['cls'], float(t['since']), float(t['fifo']), str(t.get('name', '')), t['kind'])


def ticket_entries(tickets, skip=()):
    """[Entry] of the waiting tickets, leaving out those of the pids in skip (as pid or owner_pid)."""
    return [entry_of(t) for t in tickets.values()
            if t.get('state') == 'waiting' and t.get('kind') in ('locked_run', 'in-process')
            and t['pid'] not in skip and t.get('owner_pid') not in skip]


def waiters_ahead(since=None, lock=None, now=None, cls=None):
    """[the waiters that go before this one] (ahead_of): this locked_run (its chain), or with `since` an
    in-process taker (jobs/gpulock.py) that began to wait at `since`. Its own ticket gives its class and place;
    without one (it could not be written) it takes its place by its class (`cls`, else CLASS: this locked_run's)
    and its start (`since`), unseen by the others."""
    lock = lock or LOCK
    me, ppids = psutil.Process(), _ppid_map()
    if since is None:
        top = _chain_top(me, ppids)
        my_pid, my_fifo, kind = top.pid, top.create_time(), 'locked_run'
    else:
        my_pid, my_fifo, kind = me.pid, since, 'in-process'
    skip = {me.pid} | _ancestors(me, ppids) | _owner_skip(lock, ppids)
    tickets = read_tickets(lock)
    others = ticket_entries(tickets, skip)
    t = tickets.get(my_pid)
    if t is not None and t.get('state') == 'waiting' and t.get('kind') == ('locked_run' if since is None else 'in-process'):
        mine = entry_of(t)
    else:
        mine = Entry(my_pid, cls or CLASS, my_fifo, my_fifo, '', kind)
    return ahead_of(mine, others, time.time() if now is None else now, ticket_entries(tickets))


def _older_waiter(since=None, lock=None, cls=None):
    """Someone waits before this waiter (waiters_ahead): the queue's classes, then first come, first served
    (jobs/gpulock.py asks this). Each locked_run counts once, as its chain (launcher and real interpreter,
    _chain_top: its ticket is the chain top's), ordered by (waiting since, creation time, pid): a strict total
    order. A locked_run for another lock (LUXACRIS_GPU_LOCK, as tests use) is no competitor: its ticket is in
    that lock's queue. `cls`: an in-process taker's class (waiters_ahead)."""
    return bool(waiters_ahead(since=since, lock=lock, cls=cls))


def holder_ticket(lock=None, tickets=None):
    """The ticket of the lock's owner (a locked_run's or an in-process taker's), or None (free, or an owner
    without one)."""
    pid = _owner_pid(lock)
    if pid is None:
        return None
    tickets = read_tickets(lock) if tickets is None else tickets
    return next((t for t in tickets.values() if t.get('owner_pid') == pid and t.get('state') == 'holding'), None)


OWNER_PID = re.compile(r'pid (\d+) since\b')
NAME_PID = re.compile(r'pid (?=\d)')


def owner_line(name):
    """owner.txt: 'name pid N since <local time> epoch <seconds>'. The epoch is unambiguous across a
    daylight-saving change; older writers stop after the local time, and readers accept both. A name that
    itself reads 'pid <digits>' ('rapid 4k') is written 'pid-<digits>' ('rapid-4k'), on one line: readers
    that take the line's first 'pid N' (other checkouts' copies) then still read this process's pid."""
    now = time.time()
    name = NAME_PID.sub('pid-', ' '.join(str(name).split()))
    return f'{name} pid {os.getpid()} since {time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))} epoch {now:.0f}\n'


def parse_owner(text):
    """(pid, since as epoch seconds) of owner.txt's text, each None when it is not there. The pid is the last
    one followed by ' since' (the name before it is free text); a line without ' since' gives its last
    'pid N'. since: the epoch, else an older writer's local time read as the latest moment it can name (an
    hour on: the hour the clocks go back repeats), so a live owner is never taken for a newer process."""
    text = text or ''
    found = OWNER_PID.findall(text) or re.findall(r'pid (\d+)', text)
    pid = int(found[-1]) if found else None
    epochs = re.findall(r'epoch (\d+)', text)
    if epochs:
        return pid, float(epochs[-1])
    local = re.findall(r'since (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)', text)
    try:
        return pid, (time.mktime(time.strptime(local[-1], '%Y-%m-%d %H:%M:%S')) + 3600 if local else None)
    except (ValueError, OverflowError):
        return pid, None


CLOCK_STEP = 60.0      # s: a process started up to this long after the lock's time still counts as its owner


def owner_alive(pid, since=None):
    """The lock's owner still runs: process pid exists and was created no later than `since` (when the lock
    was taken; a pid Windows has given to a process created later is not the owner). The one rule of both
    takers, this script and jobs/gpulock.py. CLOCK_STEP allows for the clock being set back between the start
    and the lock (a time sync)."""
    if psutil is None:
        return alive(pid)
    try:
        p = psutil.Process(pid)
        if p.status() == psutil.STATUS_ZOMBIE:
            return False
        return since is None or p.create_time() <= since + CLOCK_STEP
    except (psutil.Error, ValueError, OverflowError):
        return False


def read_owner(lock=None):
    """owner.txt's text, or None when it is missing or unreadable."""
    try:
        return ((lock or LOCK) / 'owner.txt').read_text(errors='replace')
    except OSError:
        return None


def _mtime(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _born(path):
    """Creation time of a file or directory (its identity here: creating a file inside a directory
    changes the directory's mtime, not this)."""
    try:
        st = path.stat()
    except OSError:
        return None
    return getattr(st, 'st_birthtime', st.st_ctime)


CLAIM = 'claim'
NOT_A_LOCK_AFTER = 60.0     # s: a file (not a directory, not a link) at the lock path is removed after this
LOCK_FILES = ('owner.txt', CLAIM)   # all that a lock directory ever holds (try_take, claim_stale)
REPARSE_POINT = 0x400               # FILE_ATTRIBUTE_REPARSE_POINT: a link or a junction


class NotALock(RuntimeError):
    """The lock path holds a link or a folder no taker made (foreign): nothing is removed, the taker stops."""

    def __init__(self, lock, why):
        super().__init__(f'{lock} is no lock ({why}): left as it is; check {" or ".join(_switches_naming(lock))} '
                         f'and {LOCK_DIR}')


def _switches_naming(lock):
    """The lock switches (LOCKS) whose lock is `lock` in this process, or all of them when none is."""
    def same(kind):
        try:
            return os.path.normcase(os.path.abspath(lock_path(kind))) == os.path.normcase(os.path.abspath(lock))
        except Exception:                        # noqa: BLE001 - a message never fails
            return False
    return [LOCKS[k][0] for k in LOCKS if same(k)] or [switch for switch, _ in LOCKS.values()]


def foreign(lock):
    """Why what is at the lock path is no lock directory a taker made, or '': a link or a junction, or a folder
    holding anything but owner.txt and the claim (a lock switch naming a data folder by mistake). Such a path is
    never cleared (claim_stale, remove_lock: their deletes would take its files) and a taker stops on it
    (NotALock). Only what is seen counts: a path that is gone, a file (not_a_lock's case) or a folder that cannot
    be listed (a lock being deleted) is ''. Collects at most four unexpected names (pollers look often)."""
    lock = Path(lock)
    try:
        st = os.lstat(lock)
    except OSError:
        return ''
    if stat.S_ISLNK(st.st_mode) or getattr(st, 'st_file_attributes', 0) & REPARSE_POINT:
        return 'a link or a junction'
    if not stat.S_ISDIR(st.st_mode):
        return ''
    try:
        other = sorted(itertools.islice((f.name for f in lock.iterdir() if f.name not in LOCK_FILES), 4))
    except OSError:
        return ''
    if not other:
        return ''
    return 'a folder holding ' + ', '.join(other[:3]) + (' and more' if len(other) > 3 else '')


def not_a_lock(lock):
    """Something at the lock path that no taker makes: a lock is a directory (os.mkdir), so a file there (an
    open(..., 'a') of the path) is no one's lock. A link is left alone."""
    lock = Path(lock)
    return os.path.lexists(lock) and not lock.is_symlink() and not lock.is_dir()


def clear_not_a_lock(lock, mtime=None, now=None):
    """Remove a file at the lock path once it is NOT_A_LOCK_AFTER s old (by mtime; `mtime` as already looked at,
    so a file replaced meanwhile is not removed); said on stderr. True when this process removed it. A lock
    taken meanwhile is a directory, which unlink never removes."""
    lock = Path(lock)
    seen = _mtime(lock)
    if not not_a_lock(lock) or seen is None or (mtime is not None and seen != mtime):
        return False
    if (now or time.time()) - seen <= NOT_A_LOCK_AFTER:
        return False
    try:
        lock.unlink()
    except OSError:                        # another waiter removed it, or it is a directory now
        return False
    print(f'[locked_run] {time.strftime("%H:%M:%S")} removed a file at the lock path {lock}: a file, not a lock '
          f'(a lock is a directory), {((now or time.time()) - seen) / 60:.0f} min old', file=sys.stderr, flush=True)
    return True


def claim_stale(lock, seen, mtime):
    """Remove a lock judged stale while its owner.txt read `seen` (None: no owner file) and its
    directory's mtime was `mtime`, so that of several waiters that judged it stale exactly one
    removes it, and never a lock taken meanwhile. Each waiter looks again (owner, mtime), then
    creates lock/claim exclusively (CREATE_NEW: one waiter wins), looks once more (owner, and the
    directory's creation time), and only the winner deletes the lock. A rename is no claim on
    Windows: measured, eight threads renaming the same directory to eight names all succeeded (a
    rename follows the handle each opened). A claim left by a waiter that died is removed after
    60 s. True when this process removed the lock. A file at the lock path (not_a_lock) is removed by
    clear_not_a_lock instead: no claim can be made inside it."""
    if foreign(lock):                # no claim file is made in someone's folder, nor a link (dangling too) removed
        return False
    if not_a_lock(lock):
        return clear_not_a_lock(lock, mtime)
    born, claim = _born(lock), lock / CLAIM          # before the look: identity of what was looked at
    if read_owner(lock) != seen or _mtime(lock) != mtime:
        return False
    try:
        os.close(os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        # a claim expires by its mtime: a claim file re-created under the same name keeps the old one's
        # creation time on NTFS (file tunnelling), so its creation time says nothing
        left = _mtime(claim)
        if left is not None and time.time() - left > 60:
            try:
                claim.unlink()
            except OSError:
                pass
        return False
    except OSError:                        # the lock is gone, or being deleted
        return False
    if read_owner(lock) != seen or _born(lock) != born:          # it changed hands meanwhile
        try:
            claim.unlink()
        except OSError:
            pass
        return False
    if read_owner(lock) != seen:           # one more look right before owner.txt goes
        try:
            claim.unlink()
        except OSError:
            pass
        return False
    return remove_lock(lock, last=CLAIM)     # False when not all of it went: the waiter looks again after its poll


def remove_lock(lock, last=None, tries=20, wait=0.05):
    """Delete the lock directory and its files; never raises. A reader may hold owner.txt open for a
    moment (PermissionError): retried for about a second, then left. `last`: a file deleted after
    the others (the claim, so that no other waiter claims the half-deleted lock). A link or a folder holding
    other files (foreign) is left as it is: False."""
    if foreign(lock):
        return False
    for _ in range(tries):
        try:
            for f in lock.glob('*'):
                if f.name != last:
                    f.unlink(missing_ok=True)
            if last:
                (lock / last).unlink(missing_ok=True)
            lock.rmdir()
            return True
        except FileNotFoundError:
            return True
        except OSError:
            time.sleep(wait)
    return False


def try_take(name, lock=None):
    """mkdir the lock and write its owner; True when this process now owns it. A lock directory
    being deleted refuses mkdir with PermissionError: busy. If owner.txt cannot be written, the
    directory just made is removed again and the error raised."""
    lock = lock or LOCK
    try:
        _make_folder(lock)
    except OSError:
        pass                                # said by mkdir below (FileNotFoundError), with its path
    try:
        lock.mkdir(parents=False)
    except (FileExistsError, PermissionError):
        return False
    try:
        (lock / 'owner.txt').write_text(owner_line(name))
    except OSError:
        for f in lock.glob('*'):
            f.unlink(missing_ok=True)
        try:
            lock.rmdir()
        except OSError:
            pass
        raise
    return True


def wait(seconds):
    """take()'s pause between looks. Tests stand in for this, never for time.sleep: that is every
    thread's sleep, and a thread left by an earlier test sleeping meanwhile counts as a wait here."""
    time.sleep(seconds)


def _enter_queue(name, since=None):
    """Write this locked_run's ticket (waiting, at CLASS); without it, it waits unseen by the others (said)."""
    me = psutil.Process()
    top = _chain_top(me)
    created = top.create_time()
    t = make_ticket(name, CLASS, 'locked_run', top.pid, created, created if since is None else since, created,
                    owner_pid=me.pid)
    _ME.clear()
    _ME.update(t)
    _write_mine()


def _write_mine():
    _UNSAVED.clear()
    if _ME and not write_ticket(_ME):
        _UNSAVED.append(True)
        say_once('ticket', f'[locked_run] the queue ticket cannot be written in {queue_dir()}: this job waits at '
                           f'its class ({CLASS}), unseen by the other waiters')


def _leave_queue():
    if _ME:
        remove_ticket(_ME['pid'])
        _ME.clear()


def _take_once(name, state):
    """One look at the lock: True when this process took it, None to look again at once (it was released or
    cleared meanwhile), False to wait. state: what has been said (the hold) between looks."""
    hold = gpu_reset_hold()
    if hold and hold != state.get('said'):
        print(f'[locked_run {name}] {time.strftime("%H:%M:%S")} {hold}', file=sys.stderr, flush=True)
    state['said'] = hold
    if _ME and not (queue_dir() / f"{_ME['pid']}.json").exists():
        _write_mine()                                   # removed by someone: write it again
    if hold or player_in_front() or _older_waiter():
        return False
    if try_take(name):
        if _ME:
            _ME.update(ticket_taken(_ME))
            _write_mine()
        return True
    seen, mtime = read_owner(), _mtime(LOCK)
    why = foreign(LOCK)                  # before the mtime: a dangling link has none, and would be looked at again
    if why:
        raise NotALock(LOCK, why)
    if mtime is None:
        return None
    (pid, since), age = parse_owner(seen), time.time() - mtime
    if not_a_lock(LOCK) and clear_not_a_lock(LOCK, mtime):            # a file there: no one's lock
        return None
    if pid is not None and not owner_alive(pid, since) and age > 60 and claim_stale(LOCK, seen, mtime):
        return None
    if pid is None and age > UNKNOWN_AFTER and claim_stale(LOCK, seen, mtime):    # no readable owner
        return None
    return False


def take(name):
    """Wait for the lock and take it: no GPU-reset hold, no video player, nobody ahead in the queue (CLASS)."""
    if not _ME:
        try:
            _enter_queue(name)
        except (OSError, psutil.Error) as e:
            say_once('ticket', f'[locked_run] no queue ticket ({e!r}): this job waits unseen by the other waiters')
    state = {}
    while True:
        got = _take_once(name, state)
        if got:
            return
        if got is None:
            continue
        wait(2)


_TREE = [None]              # run()'s job (jobs/winjob.Tree: its Job object and every process seen), while it runs


def _atomic_file():
    """luxacris/atomic_file.py, loaded by path (this script runs without the package on sys.path)."""
    module = sys.modules.get('luxacris_atomic_file')
    if module is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'luxacris_atomic_file', Path(__file__).resolve().parent.parent / 'luxacris' / 'atomic_file.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module = sys.modules.setdefault('luxacris_atomic_file', module)
    return module


def _winjob():
    """scripts/jobs/winjob.py, loaded by path (this script runs without the jobs package on sys.path)."""
    module = sys.modules.get('luxacris_winjob')
    if module is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location('luxacris_winjob',
                                                      Path(__file__).resolve().parent / 'jobs' / 'winjob.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module = sys.modules.setdefault('luxacris_winjob', module)
    return module


def _tree(root):
    """root and its descendants; for run()'s job also the processes of its Job object and those seen in its tree
    that still run (winjob.Tree): a worker whose parent has exited has no parent link to root."""
    tree = _TREE[0]
    if tree is not None and tree.root.pid == root.pid:
        return tree.procs()
    try:
        return [root] + _winjob().descendants(psutil, root)
    except psutil.Error:
        return []


def _adopt(root):
    """run()'s sweep: remember the job's processes, and put those outside its Job object into it."""
    tree = _TREE[0]
    if tree is not None and tree.root.pid == root.pid:
        tree.sweep()


def run(cmd, name, limit=None):
    """Run cmd (in a kill-on-close Job object: if this locked_run is killed, its job goes with it) and return
    its exit code, or LIMIT_STOP once it has been seen running `limit` seconds (_run's clock: its whole tree is
    ended). What the job leaves running when it exits is ended before the lock is released (said)."""
    started = time.time()
    child, job, why = _winjob().start(cmd, creationflags=0x00004000)     # BELOW_NORMAL_PRIORITY_CLASS
    if why:
        print(f'[locked_run {name}] {why}: its processes are found by parent links only', file=sys.stderr, flush=True)
    tree = _winjob().Tree(child.pid, job)
    _TREE[0] = tree
    try:
        return _run(child, name, started, limit)
    finally:
        _TREE[0] = None
        _end_left_behind(tree, name)
        if job is not None:
            job.close()


def _end_left_behind(tree, name):
    """End the processes of the job still running after its command has exited (they would run on the GPU
    unlocked), said with their names."""
    left = tree.left()
    if not left:
        return
    names = []
    for p in left:
        try:
            names.append(f'{p.name()} ({p.pid})')
        except psutil.Error:
            names.append(str(p.pid))
    tree.end(left)
    print(f'[locked_run {name}] {time.strftime("%H:%M:%S")} ended {len(left)} processes the job left running: '
          f'{", ".join(names[:8])}{" ..." if len(names) > 8 else ""}', file=sys.stderr, flush=True)


def _set_suspended(procs, suspend):
    for p in procs:
        try:
            p.suspend() if suspend else p.resume()
        except psutil.Error:
            pass


# ---- a job on the GPU at a display-driver timeout. A job that caused a timeout and is resumed after the hold
# often causes the next one, and a few timeouts in a row can hang the PC. So a job that was on the
# GPU at a timeout (running, or paused for a player: its processes and their GPU contexts live on either way) is
# not resumed to run on: its whole tree is ended. An extension may keep some of its processes (keep_at_timeout):
# the others are ended, the job is held as before, and a second timeout once its GPU work runs again ends the whole
# tree.
RESET_STOP = 76             # locked_run's exit code when it stopped its job at a display-driver timeout
LIMIT_STOP = 124            # ... and at the job's time limit (--limit): the exit code of timeout(1)


def _freeze(root, have=(), skip=()):
    """Suspend the processes of root's tree that are not in `have` (already suspended) or `skip` (pids), and look
    again until a look finds none new: a suspended process starts nothing. Returns the processes it suspended."""
    got = []
    for _ in range(50):
        new = [p for p in _tree(root) if p not in have and p not in got and p.pid not in skip]
        if not new:
            break
        _set_suspended(new, True)
        got += new
    return got


def _end_tree(root, keep=()):
    """End root's tree but the pids in keep (all suspended first, by _freeze, so none started meanwhile escapes).
    Returns the processes ended."""
    gone = _freeze(root, skip=keep)
    for p in reversed(gone):
        try:
            p.kill()
        except psutil.Error:
            pass
    try:
        psutil.wait_procs(gone, timeout=10)
    except psutil.Error:
        pass
    return gone


class OnGpu:
    """The timeouts a job under run() was on the GPU at. started: when it started (epoch s). A dump names only the
    minute, so a timeout in the job's start minute counts as one it was on the GPU at, even if it came just before
    (the lock is not taken during the hold, so only the detection lag of up to RESET_MAX_AGE s, and a log that WER
    writes late, let a job start there)."""

    def __init__(self, started):
        self.started, self.seen = started, set()
        self.ended = None           # when the processes keep_at_timeout did not keep were ended at a timeout
        self.again = None           # when the job ran again after that (its pause resumed)

    def timeout(self, t):
        """'' when t (last_gpu_reset: the newest timeout's minute) asks nothing of the job: none, unreadable, seen
        already, or before the job started (then it is only held). Else 'stop' (the whole tree) or 'spare' (the
        processes keep_at_timeout keeps live on; the caller decides 'stop' when it keeps none)."""
        if not t or t in self.seen or t + 60 <= self.started:
            return ''
        self.seen.add(t)
        return 'stop' if self.again is not None and t + 60 > self.again else 'spare'

    def resumed(self, now):
        if self.ended is not None and self.again is None:
            self.again = now


def _clock(t):
    return time.strftime('%H:%M', time.localtime(t))


class RunState:
    """run()'s job as the extension point sees it: its name, its command (child: the Popen) and that command's
    psutil process (root). lock_given_up: set by an extension while its job runs without the lock (this
    locked_run's ticket is then the extension's to write)."""

    def __init__(self, name, child, root):
        self.name, self.child, self.root, self.lock_given_up = name, child, root, False


def during_run(job):
    """The extension point's poll (each POLL s while run()'s job runs); nothing here."""


def after_run(job):
    """The extension point's end: run() ends (interrupted, or an error) while job's command still runs; nothing
    here."""


def keep_at_timeout(job, tree):
    """The extension point's choice at a display-driver timeout: the pids of tree (the job's processes) that live
    on, held; none here (the whole job is stopped). Returns (pids, what they are, for the log)."""
    return set(), ''


def _run(child, name, started, limit=None):
    root = psutil.Process(child.pid)
    paused, away_since, frozen = False, None, []
    # the job's running time: the waits between polls it was seen running through (not paused, holding the lock),
    # each at most POLL: a longer wait is time this wrapper did not run either. seen: when such a wait began
    ran, seen = 0.0, time.monotonic()
    job = RunState(name, child, root)
    gpu = OnGpu(started)
    try:
        while child.poll() is None:
            if seen is not None:
                ran += min(time.monotonic() - seen, POLL)
            _adopt(root)
            t = last_gpu_reset()                             # cached RESET_MAX_AGE s: one log read per 15 s
            act = gpu.timeout(t)
            if act:
                tree = _tree(root)
                keep, kept = keep_at_timeout(job, tree) if act == 'spare' else (set(), '')
                if not keep:
                    gone = _end_tree(root)
                    child.wait()
                    again = ' again, after the processes it kept had gone on' if gpu.ended else ''
                    print(f'[locked_run {name}] {time.strftime("%H:%M:%S")} display driver reset (GPU timeout) at '
                          f'{_clock(t)} while this job was on the GPU{again}: stopped, not resumed ({len(gone)} '
                          f'processes ended; exit {RESET_STOP})', file=sys.stderr, flush=True)
                    return RESET_STOP
                if not paused:
                    paused, away_since = True, None
                    print(f'[locked_run {name}] {time.strftime("%H:%M:%S")} {_hold_text(t)}: paused', file=sys.stderr,
                          flush=True)
                frozen += _freeze(root, have=frozen)
                gone = _end_tree(root, keep)
                gpu.ended = time.time()
                print(f'[locked_run {name}] {time.strftime("%H:%M:%S")} display driver reset (GPU timeout) at '
                      f'{_clock(t)} while this job was on the GPU: ended {len(gone)} of its processes and kept '
                      f'{kept or len(keep)}, held until the hold has passed; a second timeout once they run again '
                      f'stops the job', file=sys.stderr, flush=True)
            if limit is not None and ran >= limit:          # after the timeout's stop: a reset seen now is said
                gone = _end_tree(root)
                print(f'[locked_run {name}] {time.strftime("%H:%M:%S")} time limit {limit:g} s: seen running '
                      f'{ran:.1f} s, its pauses not counted: stopped ({len(gone)} processes ended; exit {LIMIT_STOP})',
                      file=sys.stderr, flush=True)
                return LIMIT_STOP
            why = 'video player in front' if player_in_front() else _hold_text(t)
            front = bool(why)
            if front and not paused:
                frozen = _tree(root)
                _set_suspended(frozen, True)
                paused, away_since = True, None
                print(f'[locked_run {name}] {time.strftime("%H:%M:%S")} {why}: '
                      f'paused {len(frozen)} processes', file=sys.stderr, flush=True)
            elif paused and not front:
                away_since = away_since or time.monotonic()
                if time.monotonic() - away_since >= RESUME_AFTER:
                    _set_suspended(frozen, False)            # exactly the processes this pause suspended
                    paused, frozen = False, []
                    gpu.resumed(time.time())
                    print(f'[locked_run {name}] {time.strftime("%H:%M:%S")} resumed', file=sys.stderr, flush=True)
            elif paused:
                away_since = None
                # started meanwhile; NtSuspendProcess counts, so each process is suspended once only
                # (suspended again every poll, a child would stay frozen after the single resume)
                new = [p for p in _tree(root) if p not in frozen]
                _set_suspended(new, True)
                frozen += new
            if _ME and not job.lock_given_up and (_UNSAVED or not (queue_dir() / f"{_ME['pid']}.json").exists()):
                _write_mine()                                # removed by someone, or not written: again
            during_run(job)
            seen = None if paused or job.lock_given_up else time.monotonic()
            time.sleep(POLL)
        return child.returncode
    finally:
        if paused:
            _set_suspended(frozen, False)
        if child.poll() is None:
            after_run(job)
        if child.poll() is None:
            try:
                child.wait()
            except KeyboardInterrupt:                # a second Ctrl+C while the job stops: it must not run on
                print(f'[locked_run {name}] {time.strftime("%H:%M:%S")} interrupted again: ending the job before '
                      f'the GPU lock is released', file=sys.stderr, flush=True)
                _end_tree(root)
                child.wait()
                raise


def release(tries=5, wait=0.2):
    """Remove the lock if this process still owns it. A lock another job holds now (a waiter clears a
    lock whose owner.txt it cannot read for 30 minutes) is left to that job, and so is one
    whose owner.txt stays missing or unreadable for a second (someone else's, being written).
    Never raises: the job's exit code must survive a waiter holding owner.txt open."""
    text = None
    for _ in range(tries):
        text = read_owner()
        if text is not None or not LOCK.exists():
            break
        time.sleep(wait)
    if text is None or parse_owner(text)[0] != os.getpid():
        return
    if not remove_lock(LOCK, tries=100):
        print(f'[locked_run] {time.strftime("%H:%M:%S")} the GPU lock {LOCK} could not be removed (a file in it '
              f'stays open): the next taker clears it once this process has exited', file=sys.stderr, flush=True)


def _ago(seconds):
    seconds = max(0.0, seconds)
    if seconds < 90:
        return f'{seconds:.0f} s'
    if seconds < 5400:
        return f'{seconds / 60:.0f} min'
    return f'{seconds / 3600:.1f} h'


KIND_SAID = {'locked_run': 'locked_run', 'in-process': 'in-process lock'}


def holder_note(ticket, now):
    """What status adds to the holder's class (the extension point's; nothing here)."""
    return ''


def waiter_note(e, now, pool):
    """What status adds to a waiter's line: that it ranks with the gates (waited past its limit)."""
    return ' ranks with the gates (waited past its limit)' if e.cls != 'gate' and _rank(e, now) == 0 else ''


def status(lock=None, now=None):
    """The lock's holder and its queue, in the order the waiters will take it (queue_order), as text lines."""
    lock = lock or LOCK
    now = time.time() if now is None else now
    tickets = read_tickets(lock)
    lines = [f'GPU lock {lock}']
    text, why = read_owner(lock), foreign(lock)
    if why:                                       # first: a dangling link is no free lock either
        lines.append(f'holder: none: not a lock ({why}); takers stop on it and nothing in it is removed')
    elif not lock.exists():
        lines.append('holder: none (the lock is free)')
    elif not_a_lock(lock):
        age = now - (_mtime(lock) or now)
        lines.append(f'holder: none: a file, not a lock, at the lock path ({_ago(age)} old; the next taker removes it '
                     f'once it is {NOT_A_LOCK_AFTER:.0f} s old)')
    else:
        pid = _owner_pid(lock)
        e = re.search(r'epoch (\d+)', text or '')
        since = float(e.group(1)) if e else _mtime(lock)
        held = holder_ticket(lock, tickets)
        cls = held['cls'] + holder_note(held, now) if held is not None else '? (no ticket)'
        name = (text or '').split(' pid ')[0].strip() or '?'
        lines.append(f'holder: {name}, pid {pid}, class {cls}, held {_ago(now - since) if since else "?"}')
    why = gpu_reset_hold() or ('a video player is in front' if player_in_front() else '')
    if why:
        lines.append(f'GPU work waits: {why}')
    me, ppids = psutil.Process(), _ppid_map()
    skip = _owner_skip(lock, ppids) | {me.pid} | _ancestors(me, ppids)
    order = queue_order(waiters(lock, skip, tickets, ppids), now, ticket_entries(tickets))
    if not order:
        lines.append('queue: empty')
    else:
        lines.append('queue (the order they take the lock in if nothing changes):')
    pool = [e for e, _ in order]
    for i, (e, races) in enumerate(order, 1):
        note = ' (races the others for the lock)' if races else ' (order unknown: they wait for each other)' \
            if races is None else ''
        lines.append(f'{i:>3}. {e.cls:<5} {e.name}, pid {e.pid}, waiting {_ago(now - e.since)}'
                     f'{waiter_note(e, now, pool)}; {KIND_SAID.get(e.kind, e.kind)}{note}')
    return lines


def main():
    if psutil is None:
        sys.exit('locked_run.py needs psutil: run it with the Python of the checkout\'s .venv (pip install -e .[dev])')
    global CLASS
    if sys.argv[1:2] == ['--status']:
        print('\n'.join(status()))
        return 0
    opts, rest, cmd = _split_args(sys.argv[1:])
    cls, limit = opts.get('--class'), opts.get('--limit')
    if limit is not None:                       # seconds, a positive number: no sign, exponent, nan or inf
        limit = float(limit) if re.fullmatch(r'\d*\.?\d+', limit) else 0.0
    # one name: an option given without its value is left among the names
    if '--' not in sys.argv or len(rest) != 1 or limit is not None and limit <= 0:
        sys.exit(__doc__.rsplit('Usage:', 1)[-1].strip())
    if cls is not None and cls not in CLASSES:
        sys.exit('locked_run.py: --class must be one of ' + ', '.join(CLASSES))
    name, CLASS = rest[0], cls or infer_class(cmd)
    try:
        take(name)
        return run(cmd, name, limit)
    except NotALock as e:
        print(f'[locked_run {name}] {e}', file=sys.stderr, flush=True)
        return 1
    finally:
        release()
        _leave_queue()


if __name__ == '__main__':
    sys.exit(main())
