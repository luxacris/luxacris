# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Run a command on a separate, never-shown Win32 desktop.

Windows there are real: popups grab the mouse, windows activate and take focus,
mpv renders. None of it reaches the user's desktop, whose foreground window
never changes (docs/dev/testing.md). Used by opt-in tests (LUXACRIS_HIDDEN_DESKTOP_TESTS=1)
that need real activation.

    python tests/hidden_desktop.py [--timeout S] -- <command...>

prints the command's output and exits with its status.

Nothing it starts outlives it: the wrapper starts suspended inside a kill-on-close Job object, so the
command and every process the command starts are in the job, and the job ends them all when the run
returns, after a timeout (the command's, or the wrapper's own GRACE_S later) and after a normal exit
alike. An mpv or browser left behind would otherwise keep rendering on the GPU unseen.
"""
import ctypes
from ctypes import wintypes
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


class STARTUPINFO(ctypes.Structure):
    _fields_ = [('cb', wintypes.DWORD), ('lpReserved', wintypes.LPWSTR), ('lpDesktop', wintypes.LPWSTR),
                ('lpTitle', wintypes.LPWSTR), ('dwX', wintypes.DWORD), ('dwY', wintypes.DWORD),
                ('dwXSize', wintypes.DWORD), ('dwYSize', wintypes.DWORD), ('dwXCountChars', wintypes.DWORD),
                ('dwYCountChars', wintypes.DWORD), ('dwFillAttribute', wintypes.DWORD), ('dwFlags', wintypes.DWORD),
                ('wShowWindow', wintypes.WORD), ('cbReserved2', wintypes.WORD), ('lpReserved2', ctypes.c_void_p),
                ('hStdInput', wintypes.HANDLE), ('hStdOutput', wintypes.HANDLE), ('hStdError', wintypes.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [('hProcess', wintypes.HANDLE), ('hThread', wintypes.HANDLE),
                ('dwProcessId', wintypes.DWORD), ('dwThreadId', wintypes.DWORD)]


class JOB_LIMITS(ctypes.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION, its basic part inline (the same layout)."""
    _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD),
                ('IoInfo', ctypes.c_uint64 * 6), ('ProcessMemoryLimit', ctypes.c_size_t),
                ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t),
                ('PeakJobMemoryUsed', ctypes.c_size_t)]


GENERIC_ALL = 0x10000000
CREATE_NO_WINDOW = 0x08000000
CREATE_UNICODE_ENVIRONMENT = 0x00000400
CREATE_SUSPENDED = 0x00000004
KILL_ON_JOB_CLOSE = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
EXTENDED_LIMITS = 9                 # JobObjectExtendedLimitInformation
WAIT_TIMEOUT = 0x102
# How long past the command's timeout the wrapper may take before the job ends it with the command.
GRACE_S = 30
# How long run() retries removing its log while the processes it ended still hold it open (their handles
# close after TerminateJobObject returns).
REMOVE_S = 10


def run(command, env=None, cwd=None, timeout=600):
    """Run `command` (a list) on a fresh hidden desktop; returns (status, output)."""
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                      wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    kernel32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                        wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                                        ctypes.POINTER(STARTUPINFO), ctypes.POINTER(PROCESS_INFORMATION)]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.ResumeThread.restype = wintypes.DWORD
    kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = JOB_LIMITS(LimitFlags=KILL_ON_JOB_CLOSE)
    if not kernel32.SetInformationJobObject(job, EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)):
        error = ctypes.get_last_error()
        kernel32.CloseHandle(job)
        raise ctypes.WinError(error)
    log = None
    try:
        handle, name = tempfile.mkstemp(prefix='luxacris-hidden-', suffix='.log', dir=(env or {}).get('TEMP'))
        log = Path(name)
        os.close(handle)                        # the wrapper writes it; open here, it could not be removed after
        return _run_in_job(command, env, cwd, timeout, job, user32, kernel32, log)
    finally:
        kernel32.TerminateJobObject(job, 1)         # whatever the command left running
        kernel32.CloseHandle(job)
        if log is not None:
            _remove(log)                            # once nothing in the job can still be writing it


def _run_in_job(command, env, cwd, timeout, job, user32, kernel32, log):
    name = f'luxacris-hidden-{os.getpid()}'
    desktop = user32.CreateDesktopW(name, None, None, 0, GENERIC_ALL, None)
    if not desktop:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = STARTUPINFO()
        info.cb = ctypes.sizeof(info)
        info.lpDesktop = f'WinSta0\\{name}'
        process = PROCESS_INFORMATION()
        # The wrapper (this file, --child) writes the command's output to `log`;
        # it also enforces the timeout on the command it starts.
        line = subprocess.list2cmdline([sys.executable, str(Path(__file__).resolve()), '--child', str(log),
                                        '--timeout', str(timeout), '--', *command])
        environment = None
        if env is not None:
            block = ''.join(f'{key}={value}\0' for key, value in env.items()) + '\0'
            environment = ctypes.create_unicode_buffer(block, len(block))
        # Suspended until it is in the job, so that nothing it starts can be outside it.
        if not kernel32.CreateProcessW(None, ctypes.create_unicode_buffer(line), None, None, False,
                                       CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | CREATE_SUSPENDED, environment,
                                       str(cwd) if cwd else None, ctypes.byref(info), ctypes.byref(process)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not kernel32.AssignProcessToJobObject(job, process.hProcess):
                error = ctypes.get_last_error()
                kernel32.TerminateProcess(process.hProcess, 1)
                raise ctypes.WinError(error)
            if kernel32.ResumeThread(process.hThread) == 0xFFFFFFFF:
                error = ctypes.get_last_error()
                kernel32.TerminateProcess(process.hProcess, 1)
                raise ctypes.WinError(error)
            if kernel32.WaitForSingleObject(process.hProcess, int((timeout + GRACE_S) * 1000)) == WAIT_TIMEOUT:
                kernel32.TerminateJobObject(job, 1)      # the wrapper, the command and all they started
                kernel32.WaitForSingleObject(process.hProcess, 5000)
            status = wintypes.DWORD()
            kernel32.GetExitCodeProcess(process.hProcess, ctypes.byref(status))
        finally:
            kernel32.CloseHandle(process.hProcess)
            kernel32.CloseHandle(process.hThread)
        kernel32.TerminateJobObject(job, 1)              # before the log is read: nothing writes to it after
        return status.value, log.read_text(encoding='utf-8', errors='replace')
    finally:
        user32.CloseDesktop(desktop)


def _remove(path, wait_s=REMOVE_S):
    """Remove `path`, retrying while an ended process's handle to it is still being closed (up to `wait_s`)."""
    deadline = time.monotonic() + wait_s
    while True:
        try:
            path.unlink(missing_ok=True)
            return
        except OSError:
            if time.monotonic() > deadline:
                return
            time.sleep(0.05)


def desktop_names():
    """(this thread's desktop, the input desktop): their names, the second None where Windows lets this
    process not read it."""
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    user32.GetThreadDesktop.restype = wintypes.HANDLE
    user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
    user32.OpenInputDesktop.restype = wintypes.HANDLE
    user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                 ctypes.POINTER(wintypes.DWORD)]
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]

    def name(handle):
        buffer, needed = ctypes.create_unicode_buffer(256), wintypes.DWORD()
        ok = user32.GetUserObjectInformationW(handle, 2, buffer, ctypes.sizeof(buffer), ctypes.byref(needed))
        return buffer.value if ok else None          # 2: UOI_NAME

    own = name(user32.GetThreadDesktop(kernel32.GetCurrentThreadId()))
    handle = user32.OpenInputDesktop(0, False, 0x0001)   # DESKTOP_READOBJECTS
    if not handle:
        return own, None
    try:
        return own, name(handle)
    finally:
        user32.CloseDesktop(handle)


def off_the_input_desktop():
    """Whether this process runs on a desktop other than the one the user sees and types on: what the tests
    behind LUXACRIS_ON_HIDDEN_DESKTOP=1 check before they activate windows for real. False where either
    name cannot be read (a locked session, say): those tests then skip."""
    own, shown = desktop_names()
    return own is not None and shown is not None and own != shown


def _child(argv):
    log, timeout = argv[0], float(argv[argv.index('--timeout') + 1])
    command = argv[argv.index('--') + 1:]
    with open(log, 'w', encoding='utf-8') as output:
        child = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            return child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            child.kill()        # the processes it started end with the job (run)
            output.write(f'\nhidden_desktop: timed out after {timeout:g} s\n')
            return 1


def main(argv):
    if argv and argv[0] == '--child':
        return _child(argv[1:])
    timeout = float(argv[argv.index('--timeout') + 1]) if '--timeout' in argv[:argv.index('--')] else 600
    status, output = run(argv[argv.index('--') + 1:], timeout=timeout)
    sys.stdout.write(output)
    return status


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
