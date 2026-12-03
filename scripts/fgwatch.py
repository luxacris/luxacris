# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Run a command and record every change of the foreground window while it runs.

Usage: fgwatch.py -- <command...>
Reports every foreground change (with owning process) and exits with the
command's status, or VIOLATION (97) when the command's own process tree took the
foreground. Expected result for all fixtures: no changes.

Changes are recorded as Windows reports them (SetWinEventHook, EVENT_SYSTEM_FOREGROUND,
set before the command starts), so a window that takes the foreground and gives it back
within milliseconds is seen too; where the hook cannot be set, GetForegroundWindow is
sampled every 50 ms (said). A window gone by the time it is read is traced through the
thread that brought it in front; one whose thread is gone too is counted ("TEST?").

The test tree is tracked by (pid, creation time): Windows hands an exited
process's pid to the next process, so a window the user opens later (a Task
Manager, an editor) may own a pid the tests once had. A process counts as the
test's only while its pid still has the creation time recorded for it, and a
recorded pid whose process cannot be read when its window is seen (access denied)
is another process's (the tests' own can be read; one that has exited still counts).
Every process of the tree ever seen is remembered (refreshed every second) and held
open until it has exited, which keeps Windows from giving its pid to another
process. The parent of every process started during the run is recorded about every
100 ms, so a window whose ancestors lead to the tree through processes that have
exited since (a launcher that returned) is the tests' when each of them was still
running at a look after it started the next one. A parent pid alone proves nothing
(it may name a process that exited long ago, its pid since given to a test process,
or a test process's pid since given to another): it leads to the tree only for a
child started while that pid was held as a tree process's, and a link through a
process whose age cannot be read (access denied, or exited before any look) ends the
chain.

Each window counted as the tests' ("TEST") is listed with the chain behind the
verdict ("via": pid, exe and creation time of each link, up to the process of the
tree, marked "tree"). A window of a process started during the run whose chain does
not reach the tree is listed apart ("UNATTRIBUTED?") with its chain as far as it
goes, and not counted: its chain ended at a process running before the run (a
service that starts programs for others: a command that runs WSL makes a Windows
service start WSLg's msrdc.exe, "Remote Desktop"; WMI; the shell), or at an
intermediate that exited within about 100 ms of starting the next process (a
`cmd /c start` usually does), so it may be the tests' or another program's: look at
each. A Windows Terminal window has no parent link to the console program it shows,
and nothing tells a console of the tests' from one of the user's (a Win+R cmd), nor a
new terminal from a tab in a running one: such a window is listed apart
("TERMINAL?") and not counted. Other windows are the user's: those of processes
running before the run, including one that such a process opens for the tests (a
URL handed to a running browser, a file opened through the shell in a running app).
"""
import ctypes as C
from ctypes import wintypes as W
import subprocess
import sys
import threading
import time

user = C.WinDLL('user32')                           # own instances: argtypes set here stay here
kernel = C.WinDLL('kernel32', use_last_error=True)
user.GetForegroundWindow.restype = W.HWND
user.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
kernel.OpenProcess.restype = W.HANDLE
kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
kernel.CloseHandle.argtypes = [W.HANDLE]
kernel.GetProcessTimes.argtypes = [W.HANDLE] + [C.POINTER(W.FILETIME)] * 4
kernel.GetExitCodeProcess.argtypes = [W.HANDLE, C.POINTER(W.DWORD)]
kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
kernel.CreateToolhelp32Snapshot.restype = W.HANDLE
kernel.CreateToolhelp32Snapshot.argtypes = [W.DWORD, W.DWORD]
kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [W.HANDLE, C.c_void_p]
kernel.OpenThread.restype = W.HANDLE
kernel.OpenThread.argtypes = [W.DWORD, W.BOOL, W.DWORD]
kernel.GetProcessIdOfThread.restype = W.DWORD
kernel.GetProcessIdOfThread.argtypes = [W.HANDLE]
kernel.GetSystemTimePreciseAsFileTime.argtypes = [C.POINTER(W.FILETIME)]

GONE = -1                       # created(): no process has this pid now
ERROR_INVALID_PARAMETER = 87    # OpenProcess on a pid no process has


def describe(hwnd, pid=None):
    if pid is None:
        found = W.DWORD()
        user.GetWindowThreadProcessId(hwnd, C.byref(found))
        pid = found.value
    title = C.create_unicode_buffer(256)
    user.GetWindowTextW(hwnd, title, 256)
    return f'hwnd={hwnd} pid={pid} exe={exe_of(pid) if pid else ""} title={title.value[:60]!r}'


class PROCESSENTRY32W(C.Structure):
    _fields_ = [('dwSize', W.DWORD), ('cntUsage', W.DWORD), ('th32ProcessID', W.DWORD),
                ('th32DefaultHeapID', C.c_size_t), ('th32ModuleID', W.DWORD), ('cntThreads', W.DWORD),
                ('th32ParentProcessID', W.DWORD), ('pcPriClassBase', C.c_long), ('dwFlags', W.DWORD),
                ('szExeFile', C.c_wchar * 260)]


def created(pid):
    """The process's creation time (FILETIME as an int); None when it exists but cannot be opened
    (access denied); GONE when no process has this pid. Windows reuses a pid once its process
    exits, so a pid alone does not name a process."""
    h = kernel.OpenProcess(0x1000, False, pid)     # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return GONE if C.get_last_error() == ERROR_INVALID_PARAMETER else None
    times = [W.FILETIME() for _ in range(4)]
    ok = kernel.GetProcessTimes(h, *[C.byref(t) for t in times])
    code = W.DWORD()
    running = kernel.GetExitCodeProcess(h, C.byref(code)) and code.value == 259     # STILL_ACTIVE
    kernel.CloseHandle(h)
    if not running:
        return GONE             # exited; its handle is still open somewhere (a zombie), not a live process
    return (times[0].dwHighDateTime << 32 | times[0].dwLowDateTime) if ok else None


def is_ours(pid, ours, created=created):
    """True if pid is still the process the test tree started, not a later process that reused its pid.
    A process recorded unreadable (None) counts only while its pid is still unreadable."""
    if pid not in ours:
        return False
    now = created(pid)
    return now != GONE and now == ours[pid]


def parents():
    """{pid: parent pid} of every process now."""
    snap = kernel.CreateToolhelp32Snapshot(2, 0)
    e = PROCESSENTRY32W(); e.dwSize = C.sizeof(e)
    parent = {}
    ok = kernel.Process32FirstW(snap, C.byref(e))
    while ok:
        parent[e.th32ProcessID] = e.th32ParentProcessID
        ok = kernel.Process32NextW(snap, C.byref(e))
    kernel.CloseHandle(snap)
    return parent


def descendants(root, parent=None, created=created, root_created=None):
    """{pid: creation time} of root and its live descendants. A process older than its recorded
    parent is not its child (that parent's pid was reused); one that has exited is left out, so
    its pid can never be mistaken for the tests' later."""
    parent = parents() if parent is None else parent
    t = created(root) if root_created is None else root_created
    out = {root: t} if t != GONE else {}
    grew = bool(out)
    while grew:
        grew = False
        for p, pp in parent.items():
            if pp in out and p not in out:
                t = created(p)
                if t == GONE:
                    continue
                if t is not None and out[pp] is not None and t < out[pp]:
                    continue                        # older than its recorded parent: that parent pid was reused
                out[p] = t; grew = True
    return out


def belongs(pid, t, ours, parent, created=created, lives=None):
    """Whether the foreground window's process (pid, created at t, both read the moment the window
    was seen) is in the tests' tree: recorded in `ours` (even if it has exited since: a test window
    whose process ends within milliseconds is still the tests'), or a descendant of a recorded
    process through `parent`, a snapshot taken at the same moment (a child started since the last
    refresh). A recorded pid whose process is not the one that was recorded is not ours, nor one whose
    process cannot be read now (access denied: the tests' own processes can be read, so another
    process has that pid; one that has exited still counts). Each link
    up the chain holds only when the child is no older than the process that has its parent's pid
    now: a link through a process whose time cannot be read (exited, or access denied) ends the
    chain, except to a recorded process that has exited since, which counts when `lives` shows the
    pid was still that process's when the child started (a parent pid may name a process that
    exited long ago, and Windows gives pids again)."""
    if pid in ours:
        recorded = ours[pid]
        return t == GONE or recorded is None or recorded == t
    for _ in range(64):                         # a parent chain, never a loop
        if t in (GONE, None):
            return False                        # its age cannot be compared with its parent's
        up = parent.get(pid)
        if up in (None, 0):
            return False
        up_t = created(up)
        if up in ours:
            recorded = ours[up]
            if recorded is None:
                return up_t is None             # recorded unreadable: only while its pid still is
            if up_t == recorded:
                return recorded <= t            # older than the child: its parent
            return up_t == GONE and recorded <= t and lives is not None and lives.covers(up, t)
        if up_t in (GONE, None) or t < up_t:
            return False                        # unknown, or older than its 'parent': that pid was reused
        pid, t = up, up_t
    return False


def refresh(ours, root, root_created, created=created, parent=None, ever=None, lives=None):
    """Forget the processes that have exited (or whose pid now names another process), then add
    the live tree. `ever` ({pid: creation time}) keeps every process of the tree ever seen; `lives`
    (Lifetimes) holds each one open until it has exited."""
    for pid, t in list(ours.items()):
        now = created(pid)
        if now == GONE or now != t:
            del ours[pid]
    ours.update(descendants(root, parent, created, root_created))
    if ever is not None:
        for pid, t in ours.items():
            if t is not None and ever.get(pid) != t:
                ever[pid] = t
    if lives is not None:
        lives.update(ours)


def lineage(pid, t, parent, ever, run_start, created=created, born=None, lives=None):
    """Whether a process that is not in the live tree (pid, created at t, read the moment its window was seen)
    comes from the tests' tree: 'ours' when its ancestors lead to a process of the tree seen earlier (`ever`, which
    may have exited since: its children keep its pid as their parent's), '' otherwise (the user's). The links are
    the ones recorded while the processes ran (`born`, Births: {(pid, creation time): (parent pid, its creation
    time or None)}), so a chain through a process that has exited since (a `cmd /c start`, a launcher that
    returned) is followed; else the snapshot of the moment (`parent`). A parent pid whose process has exited
    leads to the tree only when `lives` (Lifetimes) shows that pid was a tree process's when the child started:
    a pid the tree once had may have gone to any process since. A process that was running before the run,
    or an exited parent nothing recorded, ends the chain: not the tests'."""
    born = born or {}
    for _ in range(64):                          # a parent chain, never a loop
        if t in (GONE, None):
            return ''
        if (pid, t) in born:
            up, up_t = born[(pid, t)]
        else:
            up = parent.get(pid)
            up_t = None if up in (None, 0) else created(up)
            if up_t == GONE or (up_t is not None and up_t > t):
                up_t = None                      # exited (its pid gone, or another process's now): not recorded
        if up in (None, 0):
            return ''
        if up in ever and ever[up] == up_t:
            return 'ours'                        # the recorded process
        if up_t is None and lives is not None and lives.covers(up, t):
            return 'ours'                        # a tree process had that pid when the child started
        if up_t is None or up_t <= run_start:
            return ''                            # unknown, or running before the run
        pid, t = up, up_t
    return ''


class Lifetimes:
    """The span of each process of the tree in which its pid was its own: from its creation until it is let go.
    Each one is held open from when the tree is seen until it has exited (a handle keeps Windows from giving its
    pid to another process), so a parent pid of the tree's names a tree process exactly within those spans."""

    def __init__(self):
        self.spans = {}                          # (pid, creation time): the time it was let go, None while held
        self.handles = {}                        # (pid, creation time): its handle

    def update(self, ours):
        """Let go of the processes that have exited (their spans end now), then hold the new ones."""
        for key, h in list(self.handles.items()):
            code = W.DWORD()
            if kernel.GetExitCodeProcess(h, C.byref(code)) and code.value == 259:      # STILL_ACTIVE
                continue
            self.spans[key] = filetime_now()
            kernel.CloseHandle(h)
            del self.handles[key]
        for pid, t in ours.items():
            if t in (GONE, None) or (pid, t) in self.spans:
                continue
            h = kernel.OpenProcess(0x00101000, False, pid)     # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                continue
            times = [W.FILETIME() for _ in range(4)]
            ok = kernel.GetProcessTimes(h, *[C.byref(x) for x in times])
            if not ok or (times[0].dwHighDateTime << 32 | times[0].dwLowDateTime) != t:
                kernel.CloseHandle(h)            # the pid is another process's now
                continue
            self.spans[(pid, t)] = None
            self.handles[(pid, t)] = h

    def covers(self, pid, t):
        """Whether pid was a tree process's at time t."""
        return any(p == pid and start <= t and (end is None or t <= end)
                   for (p, start), end in self.spans.items())

    def close(self):
        for h in self.handles.values():
            kernel.CloseHandle(h)
        self.handles.clear()


class Births:
    """The parent links of every process started during the run, recorded while they run: look() reads all
    processes (a snapshot about every 100 ms), so a process that is still running at the first look after it
    started a child links it, though it exits soon after. One that exits within about 100 ms of starting the
    child (a `cmd /c start` usually does) may be gone before any look sees the child: that link is not recorded."""

    def __init__(self, run_start, created=created):
        self.run_start, self.created = run_start, created
        self.known = {}                          # pid: creation time, of the processes at the last look
        self.born = {}                           # (pid, creation time): (parent pid, its creation time or None)

    def look(self, parent=None):
        snap = parents() if parent is None else parent
        for pid in [p for p in self.known if p not in snap]:
            del self.known[pid]
        new = [p for p in snap if p not in self.known]
        for pid in new:
            self.known[pid] = self.created(pid)
        for pid in new:
            t, up = self.known[pid], snap[pid]
            if t not in (GONE, None) and t > self.run_start:
                # the parent's time read now, not the one known from an earlier look: its pid may have gone to
                # another process in between. One alive now and no newer than the child is its parent.
                up_t = self.known[up] if up in new else self.created(up)
                self.born[(pid, t)] = (up, None if up_t == GONE or (up_t is not None and up_t > t) else up_t)


TERMINALS = {'windowsterminal.exe', 'openconsole.exe'}  # a console program's window, of the tests' or the user's
WINDOW_GONE = 'unknown'


def filetime_now():
    ft = W.FILETIME()
    kernel.GetSystemTimePreciseAsFileTime(C.byref(ft))     # as precise as the processes' creation times
    return ft.dwHighDateTime << 32 | ft.dwLowDateTime


def clock(t):
    """A creation time (FILETIME) as local time with milliseconds; what is known when it cannot be read."""
    if t == GONE:
        return 'exited'
    if t is None:
        return 'time not known'
    seconds = t / 1e7 - 11644473600
    try:
        return time.strftime('%H:%M:%S', time.localtime(seconds)) + f'.{int(seconds * 1000) % 1000:03d}'
    except (OSError, OverflowError, ValueError):
        return f'time {t}'                       # before 1970 or past what the C library reads


def ancestry(pid, t, snapshot, born, ours, ever, created=created, lives=None, exe=None, depth=8):
    """The ancestors behind a window judged the tests': each link's pid, exe (of the process that has the pid
    now) and creation time, from the window's process up to the first process of the tree (marked "tree"),
    through the recorded links (`born`) or the snapshot of the moment, so a verdict can be checked in the log."""
    exe = exe or exe_of
    links, child_t = [], None
    for _ in range(depth):
        if t not in (GONE, None):
            tree = ours.get(pid) == t or ever.get(pid) == t or (lives is not None and lives.covers(pid, t))
        else:                                    # a pid the tree had when the child started
            tree = child_t is not None and lives is not None and lives.covers(pid, child_t)
        links.append(f'{pid} {exe(pid) or "?"} {clock(t)}' + (' tree' if tree else ''))
        if tree:
            break
        if (pid, t) in born:
            up, up_t = born[(pid, t)]
        else:
            up = snapshot.get(pid)
            up_t = None if up in (None, 0) else created(up)
        if up in (None, 0):
            break
        pid, t, child_t = up, up_t, t
    return ' <- '.join(links)


def exe_of(pid):
    name, size = C.create_unicode_buffer(512), W.DWORD(512)
    h = kernel.OpenProcess(0x1000, False, pid)
    if not h:
        return ''
    kernel.QueryFullProcessImageNameW(h, 0, name, C.byref(size))
    kernel.CloseHandle(h)
    return name.value.split(chr(92))[-1]


def thread_process(tid):
    """The pid of the process a thread belongs to, or 0 (the thread has exited)."""
    if not tid:
        return 0
    h = kernel.OpenThread(0x0800, False, tid)     # THREAD_QUERY_LIMITED_INFORMATION
    if not h:
        return 0
    try:
        return kernel.GetProcessIdOfThread(h)
    finally:
        kernel.CloseHandle(h)


def window_process(hwnd, tid=0):
    """The pid of a window's process; when the window is gone, the process of the thread that brought it to
    the foreground (the event's); 0 when neither can be read."""
    pid = W.DWORD()
    user.GetWindowThreadProcessId(hwnd, C.byref(pid))
    return pid.value or thread_process(tid)


def judge(pid, t, exe, ours, snapshot, ever, run_start, born, created=created, lives=None):
    """'ours', 'terminal', 'started', 'unknown' or '' (the user's) for a foreground window's process (pid, created
    at t, with this exe; snapshot: the parent links of the moment; born: Births'; lives: Lifetimes). 'terminal': a
    Windows Terminal window not traced to the tests, listed and not counted. Windows Terminal shows a console
    program's window with no parent link to it, whether it started for the tests' console or the user's (Win+R
    cmd), or opened a tab in one that was running; the test suite starts console hosts all the time (hidden ones),
    so neither the hosts nor the times tell them apart. 'started': a process started during the run whose chain
    does not lead to the tests (it ends at a process running before the run, such as a service that starts
    programs for others, or at a link not recorded), listed apart and not counted: it may be the tests' own
    through such a broker (a command that runs WSL makes a Windows service start WSLg's msrdc.exe, 'Remote
    Desktop') or another program's."""
    if not pid:
        return WINDOW_GONE
    if (belongs(pid, t, ours, snapshot, created, lives)
            or lineage(pid, t, snapshot, ever, run_start, created, born, lives)):
        return 'ours'
    if exe.lower() in TERMINALS:
        return 'terminal'
    if t not in (GONE, None) and t > run_start:
        return 'started'
    return ''


VIOLATION = 97                  # exit code when the command's tree took the foreground (not a code tools use)
EVENT_SYSTEM_FOREGROUND, WINEVENT_OUTOFCONTEXT, WINEVENT_SKIPOWNPROCESS, WM_QUIT = 0x0003, 0x0000, 0x0002, 0x0012
WinEventProc = C.WINFUNCTYPE(None, W.HANDLE, W.DWORD, W.HWND, W.LONG, W.LONG, W.DWORD, W.DWORD)
user.SetWinEventHook.restype = W.HANDLE
user.SetWinEventHook.argtypes = [W.DWORD, W.DWORD, W.HMODULE, WinEventProc, W.DWORD, W.DWORD, W.DWORD]
user.UnhookWinEvent.argtypes = [W.HANDLE]
user.GetMessageW.argtypes = [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT]
user.TranslateMessage.argtypes = user.DispatchMessageW.argtypes = [C.POINTER(W.MSG)]
user.PostThreadMessageW.argtypes = [W.DWORD, W.UINT, W.WPARAM, W.LPARAM]


def hook_thread(seen, ready):
    """A thread that hears every foreground change (SetWinEventHook, out of context) and hands its window to
    seen(hwnd, thread id) until it is sent WM_QUIT. ready: set once the hook is in place or has failed; ready.tid is the
    thread id, ready.ok whether the hook was set."""
    def run():
        ready.tid = kernel.GetCurrentThreadId()
        proc = WinEventProc(lambda hook, event, hwnd, obj, child, thread, ms: seen(hwnd, thread))
        hook = user.SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None, proc, 0, 0,
                                    WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS)
        ready.ok = bool(hook)
        ready.set()
        if not hook:
            return
        msg = W.MSG()
        while user.GetMessageW(C.byref(msg), None, 0, 0) > 0:
            user.TranslateMessage(C.byref(msg))
            user.DispatchMessageW(C.byref(msg))
        user.UnhookWinEvent(hook)
    ready.ok, ready.tid = False, 0
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def main(argv=None):
    argv = sys.argv if argv is None else argv
    if '--' not in argv or not argv[argv.index('--') + 1:]:
        print('usage: fgwatch.py -- <command...>', file=sys.stderr)
        return 2
    # window titles can be in any script (a non-Latin title); a cp1252 console must not crash the report
    sys.stdout.reconfigure(errors='replace')
    cmd = argv[argv.index('--') + 1:]
    start = user.GetForegroundWindow()
    changes, last = [], [start]
    done = threading.Event()
    lock = threading.Lock()
    run_start = filetime_now()
    births = Births(run_start, created=created)
    births.look()
    lives = Lifetimes()
    state = {'proc': None, 'ours': {}, 'ever': {}, 'root_created': None}

    def seen(cur, tid=0):
        """A window came to the foreground: judged at once (its process may exit any moment)."""
        if not cur or state['proc'] is None:
            return                                   # no window in front for a moment, or before the command
        with lock:
            if cur == last[0]:
                return
            last[0] = cur
        pid = window_process(cur, tid)
        t, snapshot, exe = (created(pid), parents(), exe_of(pid)) if pid else (None, {}, '')
        text = describe(cur, pid)
        with lock:
            # judged against the tree as it was (the process may have exited since), then against the
            # refreshed one (a child started since the last refresh), then by the recorded parent links
            births.look(snapshot)
            how = judge(pid, t, exe, state['ours'], snapshot, state['ever'], run_start,
                        births.born, created=created, lives=lives)
            if how != 'ours':
                refresh(state['ours'], state['proc'].pid, state['root_created'], ever=state['ever'],
                        lives=lives)
                how = judge(pid, t, exe, state['ours'], snapshot, state['ever'], run_start,
                            births.born, created=created, lives=lives)
            if how in ('ours', 'started'):
                try:
                    text += '; via ' + ancestry(pid, t, snapshot, births.born, state['ours'], state['ever'],
                                                created=created, lives=lives)
                except Exception:                # the change counts all the same
                    text += '; via ?'
        changes.append((time.time(), how, text))

    def keep_tree():
        n = 0
        while not done.wait(0.1):
            with lock:
                births.look()
                n += 1
                if n % 10 == 0:
                    refresh(state['ours'], state['proc'].pid, state['root_created'], ever=state['ever'],
                        lives=lives)

    def poll():
        while not done.is_set():
            seen(user.GetForegroundWindow())
            time.sleep(.05)

    ready = threading.Event()
    hooked = hook_thread(seen, ready)                # set before the command starts: it hears its first window
    ready.wait(5)
    proc = subprocess.Popen(cmd)
    root_created = created(proc.pid)
    with lock:
        state.update(proc=proc, root_created=root_created, ours={proc.pid: root_created},
                     ever={proc.pid: root_created} if root_created not in (GONE, None) else {})
    threads = [threading.Thread(target=keep_tree, daemon=True)]
    if not ready.ok:
        print('[fgwatch] the foreground hook (SetWinEventHook) could not be set: sampling every 50 ms, which '
              'misses a window that is in front for less than that', flush=True)
        threads.append(threading.Thread(target=poll, daemon=True))
    for th in threads:
        th.start()
    code = proc.wait()
    time.sleep(0.2)                                  # changes Windows has queued for the hook
    done.set()
    if ready.ok:
        user.PostThreadMessageW(ready.tid, WM_QUIT, 0, 0)
        hooked.join(5)
    for th in threads:
        th.join(5)
    lives.close()
    return report(start, changes, code)


LABELS = {'ours': 'TEST ', 'terminal': "TERMINAL? (a console program's, the tests' or the user's: not counted) ",
          'started': 'UNATTRIBUTED? (started during the run, not traced to the tests: not counted) ',
          WINDOW_GONE: 'TEST? (the window and its thread were gone: counted) ', '': 'user '}


def report(start, changes, code):
    """Print the changes; the exit code: the command's, or VIOLATION when its tree took the foreground (a window
    whose process cannot be found counts too: a test window that vanished at once). Terminal windows not traced to
    the tree, and windows of processes started during the run and not traced to it, are listed and said, not
    counted."""
    violations = [c for c in changes if c[1] not in ('', 'terminal', 'started')]
    terminals = [c for c in changes if c[1] == 'terminal']
    started = [c for c in changes if c[1] == 'started']
    print(f'[fgwatch] initial: {describe(start)}')
    print(f'[fgwatch] foreground changes: {len(changes)} total, {len(violations)} caused by the test process tree'
          + (f', {len(terminals)} terminal windows not traced (not counted: see TERMINAL?)' if terminals else '')
          + (f', {len(started)} windows of processes started during the run and not traced (not counted: see '
             'UNATTRIBUTED?)' if started else ''))
    for t, how, d in changes:
        print(f'[fgwatch]   {time.strftime("%H:%M:%S", time.localtime(t))} {LABELS[how]}{d}')
    if violations:
        print(f"[fgwatch] exit {VIOLATION}: the command's process tree took the foreground (the command exited {code})")
    return code if not violations else VIOLATION


if __name__ == '__main__':
    sys.exit(main())
