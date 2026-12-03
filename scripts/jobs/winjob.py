# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A Win32 Job object that ends every process in it when its handle closes: the wrappers
(scripts/locked_run.py, scripts/io_guard.py) start their command in one, so a wrapper that is killed takes
the command's whole tree with it, and a process whose parent has exited is still found (pids()) and ended.

Only the standard library at import (Tree imports psutil when it is made): locked_run.py loads this file by
path in any Python."""
import ctypes
import os
import subprocess
from ctypes import wintypes as W

SUSPENDED = 0x00000004      # CREATE_SUSPENDED: assigned to the job before it runs, so what it starts inherits it


class _Basic(ctypes.Structure):
    _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                ('LimitFlags', W.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', W.DWORD),
                ('Affinity', ctypes.c_size_t), ('PriorityClass', W.DWORD), ('SchedulingClass', W.DWORD)]


class _Extended(ctypes.Structure):
    _fields_ = [('BasicLimitInformation', _Basic), ('IoInfo', ctypes.c_uint64 * 6),
                ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]


def process_created(handle, k=None):
    """Creation time of the process behind an open handle, in epoch seconds (psutil's create_time
    scale), or -1."""
    k = k or ctypes.WinDLL('kernel32')
    times = [W.FILETIME() for _ in range(4)]
    k.GetProcessTimes.argtypes = (W.HANDLE,) + (ctypes.POINTER(W.FILETIME),) * 4
    if not k.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
        return -1.0
    ft = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    return ft / 1e7 - 11644473600.0


class Job:
    """A Job object that kills every process in it when its handle closes (the wrapper exiting or
    being killed). handle is None when Windows refused one; the job then runs unguarded (the caller says so)."""
    KILL_ON_JOB_CLOSE = 0x2000

    def __init__(self):
        self.k = ctypes.WinDLL('kernel32', use_last_error=True)
        self.k.CreateJobObjectW.restype = W.HANDLE
        self.k.CreateJobObjectW.argtypes = (ctypes.c_void_p, W.LPCWSTR)
        self.k.SetInformationJobObject.argtypes = (W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD)
        self.k.AssignProcessToJobObject.argtypes = (W.HANDLE, W.HANDLE)
        self.k.QueryInformationJobObject.argtypes = (W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD,
                                                     ctypes.POINTER(W.DWORD))
        self.k.TerminateJobObject.argtypes = (W.HANDLE, ctypes.c_uint)
        self.k.CloseHandle.argtypes = (W.HANDLE,)
        self.handle = self.k.CreateJobObjectW(None, None)
        if self.handle:
            info = _Extended()
            info.BasicLimitInformation.LimitFlags = self.KILL_ON_JOB_CLOSE
            if not self.k.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
                self.close()

    def assign(self, process_handle):
        return bool(self.handle) and bool(self.k.AssignProcessToJobObject(self.handle, process_handle))

    def adopt(self, pid, create_time=None):
        """Put a running process in the job. create_time (psutil's, epoch seconds): assign only if the
        process opened was created then, not a later process that reused the pid. Windows refuses a
        Store (packaged) interpreter such as the python3.12.exe a venv's python.exe starts; that
        launcher's own job ends it."""
        if not self.handle:
            return False
        self.k.OpenProcess.restype = W.HANDLE
        self.k.OpenProcess.argtypes = (W.DWORD, W.BOOL, W.DWORD)
        # PROCESS_SET_QUOTA | PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION
        h = self.k.OpenProcess(0x0100 | 0x0001 | 0x1000, False, pid)
        if not h:
            return False
        try:
            if create_time is not None and abs(process_created(h, self.k) - create_time) > 0.05:
                return False
            return bool(self.k.AssignProcessToJobObject(self.handle, h))
        finally:
            self.k.CloseHandle(h)

    def pids(self):
        """Ids of the processes in the job now (JobObjectBasicProcessIdList), or None."""
        if not self.handle:
            return None
        n = 4096

        class _List(ctypes.Structure):
            _fields_ = [('Assigned', W.DWORD), ('InList', W.DWORD), ('Ids', ctypes.c_size_t * n)]
        out = _List()
        if not self.k.QueryInformationJobObject(self.handle, 3, ctypes.byref(out), ctypes.sizeof(out), None):
            return None
        return [int(out.Ids[i]) for i in range(out.InList)]

    def terminate(self, code=1):
        """End every process in the job now; True when Windows did."""
        return bool(self.handle) and bool(self.k.TerminateJobObject(self.handle, code))

    def close(self):
        if self.handle:
            self.k.CloseHandle(self.handle)
            self.handle = None


def resume(process_handle):
    """Resume a process started suspended (NtResumeProcess); True when it was."""
    nt = ctypes.WinDLL('ntdll')
    nt.NtResumeProcess.argtypes = (ctypes.c_void_p,)
    return nt.NtResumeProcess(ctypes.c_void_p(int(process_handle))) == 0


APPMODEL_ERROR_NO_PACKAGE = 15700


def packaged(pid, k=None):
    """Whether pid is a packaged (Store) app's process: GetPackageFullName finds its package, or its image is
    under a WindowsApps folder. Windows keeps those out of a Job object, and moving one while it starts (the
    interpreter a venv's python.exe starts, in a Job object of its own that ends it with the launcher) makes
    its starter fail ("Unable to create process", exit 101): never adopted. Every other process is."""
    k = k or ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.restype = W.HANDLE
    k.OpenProcess.argtypes = (W.DWORD, W.BOOL, W.DWORD)
    k.GetPackageFullName.argtypes = (W.HANDLE, ctypes.POINTER(ctypes.c_uint32), ctypes.c_wchar_p)
    k.GetPackageFullName.restype = ctypes.c_long
    k.QueryFullProcessImageNameW.argtypes = (W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD))
    k.CloseHandle.argtypes = (W.HANDLE,)
    h = k.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        size = ctypes.c_uint32(0)
        if k.GetPackageFullName(h, ctypes.byref(size), None) != APPMODEL_ERROR_NO_PACKAGE:
            return True                        # ERROR_INSUFFICIENT_BUFFER: it has a package name
        image, n = ctypes.create_unicode_buffer(1024), W.DWORD(1024)
        if k.QueryFullProcessImageNameW(h, 0, image, ctypes.byref(n)):
            return '\\windowsapps\\' in image.value.lower()
        return False
    finally:
        k.CloseHandle(h)


def descendants(psutil, root):
    """root's descendants by parent links, each started no earlier than its parent. A process whose parent has
    exited keeps that parent's pid, and Windows gives the pid to new processes: psutil's children(recursive=True)
    compares each descendant's start with root's alone, so it takes in an older process whose dead parent's pid a
    process of the job now has (a browser started during the job, ended with it). A psutil process's children come
    from psutil's Windows map, taken once (its ppid() takes the whole map on every call); another process object's
    from its children(). Raises psutil.NoSuchProcess when root has exited (its pid may be another process's now)."""
    if not root.is_running():
        raise psutil.NoSuchProcess(root.pid)
    first = root.create_time()
    kids = None
    if isinstance(getattr(psutil, 'Process', None), type) and isinstance(root, psutil.Process):
        try:
            kids = {}
            for pid, ppid in dict(psutil._psplatform.cext.ppid_map()).items():
                if pid != ppid:
                    kids.setdefault(ppid, []).append(pid)
        except Exception:                   # noqa: BLE001 - another platform or psutil: each children()
            kids = None

    def children(parent):
        if kids is None:
            return parent.children()
        out = []
        for pid in kids.get(parent.pid, ()):
            try:
                out.append(psutil.Process(pid))
            except psutil.Error:
                continue
        return out
    out, todo, seen = [], [root], {root.pid}
    while todo:
        parent = todo.pop()
        try:
            born = parent.create_time()
        except psutil.Error:                # its start not readable: root's, children()'s rule
            born = first
        try:
            found = children(parent)
        except psutil.Error:
            if parent is root:              # root gone meanwhile: as children() says it
                raise
            continue
        for child in found:
            if child.pid in seen:
                continue
            try:
                if child.create_time() >= born:
                    seen.add(child.pid)
                    out.append(child)
                    todo.append(child)
            except psutil.Error:
                continue
    return out


class Tree:
    """The processes of a command started with start(): its descendants by parent links, the processes in its Job
    object, and every descendant seen so far that still runs (sweep). Windows keeps a packaged (Store)
    interpreter, such as the python3.12.exe a venv's python.exe starts, out of any Job object, and what such an
    interpreter starts begins outside the job too: the sweep puts every descendant outside the job into it but
    packaged ones (packaged), and remembers every descendant, so one whose parent has exited since it was seen
    is still the command's. Needs psutil."""

    def __init__(self, root_pid, job):
        import psutil
        self.psutil, self.job = psutil, job
        self.root = psutil.Process(root_pid)
        self.seen = {}                      # (pid, create time): psutil.Process, every descendant swept
        self.me = os.getpid()

    def _descendants(self):
        try:
            return [self.root] + descendants(self.psutil, self.root)
        except self.psutil.Error:
            return []

    def sweep(self):
        """Remember the descendants now, and put those outside the job into it."""
        inside = set((self.job.pids() or []) if self.job else [])
        for p in self._descendants():
            try:
                key = (p.pid, p.create_time())
            except self.psutil.Error:
                continue
            if key not in self.seen:
                self.seen[key] = p
                if self.job and p.pid not in inside and not packaged(p.pid):
                    if self.job.adopt(p.pid, key[1]):
                        inside.add(p.pid)      # its children inherit the job, or were placed outside by it

    def procs(self):
        """The command's processes now: root first, then its descendants, the job's, the remembered ones."""
        out = self._descendants()
        have = {p.pid for p in out}
        for pid in ((self.job.pids() or []) if self.job else []):
            if pid not in have and pid != self.me:
                try:
                    out.append(self.psutil.Process(pid))
                    have.add(pid)
                except self.psutil.Error:
                    continue
        for p in list(self.seen.values()):
            try:
                if p.pid not in have and p.is_running() and p.status() != self.psutil.STATUS_ZOMBIE:
                    out.append(p)
                    have.add(p.pid)
            except self.psutil.Error:
                continue
        return out

    def left(self):
        """The processes still running once the command's root has exited, but console hosts (a conhost.exe ends
        with the last process of its console)."""
        out = []
        for p in self.procs():
            try:
                if p.pid != self.root.pid and p.is_running() and p.name().lower() != 'conhost.exe':
                    out.append(p)
            except self.psutil.Error:
                continue
        return out

    def end(self, procs=None):
        """Suspend, then kill, the processes (all of them by default): a suspended process starts nothing
        meanwhile. Returns the processes ended."""
        procs = self.procs() if procs is None else procs
        for p in procs:
            try:
                p.suspend()
            except self.psutil.Error:
                pass
        if self.job:
            self.job.terminate()
        for p in reversed(procs):
            try:
                p.kill()
            except self.psutil.Error:
                pass
        try:
            self.psutil.wait_procs(procs, timeout=10)
        except self.psutil.Error:
            pass
        return procs


def start(cmd, creationflags=0, **popen):
    """Popen(cmd) started suspended inside a new kill-on-close Job, then resumed: (process, job, why), where
    job is None and `why` says why when Windows gave no job (the command then runs outside one)."""
    job = Job()
    flags = creationflags | (SUSPENDED if job.handle else 0)
    child = subprocess.Popen(cmd, creationflags=flags, **popen)
    why = ''
    if not job.handle:
        why = f'no Job object (error {ctypes.get_last_error()})'
        job = None
    elif not job.assign(int(child._handle)):
        why = f'the command could not be put in a Job object (error {ctypes.get_last_error()})'
        job.close()
        job = None
    if flags & SUSPENDED and not resume(child._handle):
        child.kill()
        child.wait()
        if job:
            job.close()
        raise OSError(f'{cmd[0]}: started suspended and could not be resumed')
    return child, job, why
