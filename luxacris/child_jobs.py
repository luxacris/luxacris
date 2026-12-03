# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Child processes that end with the player, whatever way it exits (Windows Job objects).

A Job made with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE ends every process in it when its last handle
closes. The player holds the handle until it exits, so a crash or a kill from Task Manager ends its
children too. A child's own children (yt-dlp started by mpv) are in the job with it.

- ``MPV``: the job every mpv the player starts is put in, the main one and the helpers
  (backend.MpvBackend, field_check, crop_check, mpv_probe).
- A module with children of its own that it may have to end together (matrix_cores' probe) makes its
  own ``Job``: ``terminate()`` ends that job's processes only.

Only the processes put in a job are in it: the player itself is not, so what it opens through the
shell (Explorer's ``/select``, the browser) never ends with it. Elsewhere than Windows, or when a call
fails, nothing is contained: the orderly exits (closeEvent, MpvBackend.close) still end the children.

``running`` and ``program`` tell whether a process id is alive and which program it runs (Windows
reuses ids): the sign-in files and the update downloads named by their player's id.
"""
from __future__ import annotations

import os
import threading

KILL_ON_JOB_CLOSE = 0x2000                  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
EXTENDED_LIMITS = 9                         # JobObjectExtendedLimitInformation
# OpenProcess rights AssignProcessToJobObject needs
PROCESS_SET_QUOTA, PROCESS_TERMINATE = 0x0100, 0x0001


def _kernel32():
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)    # an instance of our own: argtypes stay here
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    k32.SetInformationJobObject.restype = wintypes.BOOL
    k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    k32.AssignProcessToJobObject.restype = wintypes.BOOL
    k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    k32.TerminateJobObject.restype = wintypes.BOOL
    k32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.CloseHandle.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    return k32


class Job:
    """A kill-on-close Job object, made at its first ``assign``; its handle is held until the process
    exits (closing it ends the children)."""

    def __init__(self):
        self._handle = None
        self._lock = threading.Lock()

    def _job(self, k32):
        import ctypes
        from ctypes import wintypes
        if self._handle is None:
            class Basic(ctypes.Structure):
                _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                            ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                            ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                            ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD),
                            ('SchedulingClass', wintypes.DWORD)]

            class Extended(ctypes.Structure):
                _fields_ = [('BasicLimitInformation', Basic), ('IoInfo', ctypes.c_uint64 * 6),
                            ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                            ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return None
            info = Extended()
            info.BasicLimitInformation.LimitFlags = KILL_ON_JOB_CLOSE
            if not k32.SetInformationJobObject(job, EXTENDED_LIMITS, ctypes.byref(info), ctypes.sizeof(info)):
                k32.CloseHandle(job)
                return None
            self._handle = job
        return self._handle

    def assign(self, process_handle) -> bool:
        """Put the process with this handle in the job (True when it is in it)."""
        if os.name != 'nt' or not process_handle:
            return False
        try:
            k32 = _kernel32()
            with self._lock:
                job = self._job(k32)
                return bool(job) and bool(k32.AssignProcessToJobObject(job, int(process_handle)))
        except (OSError, AttributeError, ValueError, TypeError):
            return False

    def assign_pid(self, pid) -> bool:
        """``assign`` for a process known by its id (a QProcess's processId())."""
        if os.name != 'nt' or not pid:
            return False
        try:
            k32 = _kernel32()
            handle = k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, int(pid))
        except (OSError, AttributeError, ValueError, TypeError):
            return False
        if not handle:
            return False
        try:
            return self.assign(handle)
        finally:
            k32.CloseHandle(handle)

    def terminate(self) -> bool:
        """End every process in this job now (the job stays usable for later children)."""
        if os.name != 'nt' or self._handle is None:
            return False
        try:
            with self._lock:
                return bool(_kernel32().TerminateJobObject(self._handle, 1))
        except (OSError, AttributeError, ValueError, TypeError):
            return False


MPV = Job()


def contain_mpv(pid) -> bool:
    """Put an mpv the player started (by its process id) in ``MPV``: it ends with the player."""
    return MPV.assign_pid(pid)


def running(pid):
    """Whether a process with this id exists (Windows: without touching it). Windows opens an id it never gives
    (one not a multiple of 4) as the process whose id it rounds down to: that is not a process with this id."""
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetProcessId.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            # access denied: a process has this id, unless Windows rounded it down to another's
            return ctypes.get_last_error() == 5 and pid % 4 == 0
        code = ctypes.c_ulong()
        try:
            return (kernel.GetProcessId(handle) == pid
                    and bool(kernel.GetExitCodeProcess(wintypes.HANDLE(handle), ctypes.byref(code)))
                    and code.value == 259)                # STILL_ACTIVE
        finally:
            kernel.CloseHandle(wintypes.HANDLE(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def program(pid):
    """The full path of the program process `pid` runs, or None when it cannot be told (also for an id that
    Windows opens as another process's, running)."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessId.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        if kernel.GetProcessId(handle) != pid:
            return None
        size = wintypes.DWORD(32768)
        name = ctypes.create_unicode_buffer(size.value)
        ok = kernel.QueryFullProcessImageNameW(wintypes.HANDLE(handle), 0, name, ctypes.byref(size))
        return name.value if ok else None
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def _identity(path):
    """A program's folder and name, case-folded; pythonw<version> as python<version> (both run the player)."""
    import re
    folder, name = os.path.split(os.path.normcase(path))
    stem = os.path.splitext(name)[0]
    python = re.fullmatch(r'python(w?)([\d.]*)', stem)
    return folder, f'python{python.group(2)}' if python else stem


def same_program(pid):
    """False when process `pid` runs another program than this one (Windows reuses process ids: a dead
    player's id may be a service's now); True when it is this program, or when it cannot be told."""
    if pid == os.getpid():
        return True
    theirs, mine = program(pid), program(os.getpid())
    return theirs is None or mine is None or _identity(theirs) == _identity(mine)

