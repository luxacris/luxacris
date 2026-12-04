# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The players' pipes against a sandbox of this user, and their security as a client reads it:
a low-integrity process that creates the name first is sent nothing, cannot add an instance to a
held name, and the pipe is this user's alone, labelled medium with no read or write from below.
(tests/test_local_pipes.py: other accounts, sessions and sizes.)"""
import ctypes
from ctypes import wintypes as W
import os
import sys
import time
import uuid

import pytest
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from luxacris import local_instance, local_pipes
from luxacris.browser_bridge import request
from luxacris.local_instance import LocalInstance
from luxacris.local_pipes import PipeRefused

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows named pipes')

OPEN = {'action': 'open', 'url': 'https://www.youtube.com/watch?v=aqz-KE-bpKQ', 'video': 'aqz-KE-bpKQ',
        'position': 0, 'speed': 1, 'paused': False, 'mode': 'attached', 'language': 'en',
        'cookies': [{'name': 'SAPISID', 'value': 'secret-value', 'domain': '.youtube.com', 'path': '/',
                     'secure': True, 'expires': 0}]}


def qapp():
    return QApplication.instance() or QApplication([])


def unique(kind):
    return f'luxacris-{kind}-test-{uuid.uuid4().hex[:12]}'


# Run at low integrity, without a window: it creates the pipe owned by this user (argv[2]: as any
# program of this user can; the default owner of an administrator's elevated programs is the
# Administrators group) with its token's default access list (one more instance when the name exists),
# waits for one client and exits with 1000 + the number of bytes
# it was sent (2000 + the error when it could not create the pipe, 3000 when its owner text did not
# convert). Any other exit code is a launch that failed (LowIntegrity.outcome).
SQUATTER = r'''
import ctypes, sys
from ctypes import wintypes as W
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.CreateNamedPipeW.restype = W.HANDLE
k.CreateNamedPipeW.argtypes = [W.LPCWSTR] + [W.DWORD] * 6 + [ctypes.c_void_p]
k.ConnectNamedPipe.argtypes = [W.HANDLE, ctypes.c_void_p]
k.ReadFile.argtypes = [W.HANDLE, ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD), ctypes.c_void_p]
a = ctypes.WinDLL("advapi32")
a.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [W.LPCWSTR, W.DWORD, ctypes.c_void_p,
                                                                   ctypes.c_void_p]
class Attributes(ctypes.Structure):
    _fields_ = [("nLength", W.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", W.BOOL)]
descriptor = ctypes.c_void_p()
if not a.ConvertStringSecurityDescriptorToSecurityDescriptorW("O:" + sys.argv[2], 1, ctypes.byref(descriptor), None):
    sys.exit(3000)
attributes = Attributes(ctypes.sizeof(Attributes), descriptor, False)
h = k.CreateNamedPipeW("\\\\.\\pipe\\" + sys.argv[1], 3, 0, 255, 0, 0, 0, ctypes.byref(attributes))
if h in (None, 0, ctypes.c_void_p(-1).value):
    sys.exit(2000 + min(ctypes.get_last_error(), 999))
k.ConnectNamedPipe(h, None)
got, buf, n = 0, ctypes.create_string_buffer(4096), W.DWORD()
while k.ReadFile(h, buf, 4096, ctypes.byref(n), None) and n.value:
    got += n.value
sys.exit(1000 + min(got, 999))
'''


class Label(ctypes.Structure):
    _fields_ = [('Sid', ctypes.c_void_p), ('Attributes', W.DWORD)]


class StartupInfo(ctypes.Structure):
    _fields_ = [('cb', W.DWORD), ('lpReserved', W.LPWSTR), ('lpDesktop', W.LPWSTR), ('lpTitle', W.LPWSTR),
                *[(f, W.DWORD) for f in ('x', 'y', 'w', 'h', 'cx', 'cy', 'fill', 'dwFlags')],
                ('wShowWindow', W.WORD), ('cbReserved2', W.WORD), ('lpReserved2', ctypes.c_void_p),
                ('hStdInput', W.HANDLE), ('hStdOutput', W.HANDLE), ('hStdError', W.HANDLE)]


class ProcessInformation(ctypes.Structure):
    _fields_ = [('hProcess', W.HANDLE), ('hThread', W.HANDLE), ('dwProcessId', W.DWORD), ('dwThreadId', W.DWORD)]


k = ctypes.WinDLL('kernel32', use_last_error=True)
a = ctypes.WinDLL('advapi32', use_last_error=True)
k.GetCurrentProcess.restype = W.HANDLE
k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
k.GetExitCodeProcess.argtypes = [W.HANDLE, ctypes.POINTER(W.DWORD)]
k.CloseHandle.argtypes = [W.HANDLE]
k.TerminateProcess.argtypes = [W.HANDLE, W.UINT]
k.WaitNamedPipeW.argtypes = [W.LPCWSTR, W.DWORD]
k.LocalFree.argtypes = [ctypes.c_void_p]
a.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, ctypes.POINTER(W.HANDLE)]
a.DuplicateTokenEx.argtypes = [W.HANDLE, W.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(W.HANDLE)]
a.ConvertStringSidToSidW.argtypes = [W.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
a.GetLengthSid.argtypes = [ctypes.c_void_p]
a.SetTokenInformation.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
a.CreateProcessAsUserW.argtypes = [W.HANDLE, W.LPCWSTR, W.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, W.BOOL, W.DWORD,
                                   ctypes.c_void_p, W.LPCWSTR, ctypes.POINTER(StartupInfo),
                                   ctypes.POINTER(ProcessInformation)]
a.GetSecurityInfo.argtypes = [W.HANDLE, ctypes.c_int, W.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                              ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
a.GetSecurityInfo.restype = W.DWORD
a.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
    ctypes.c_void_p, W.DWORD, W.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
a.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [W.LPCWSTR, W.DWORD, ctypes.POINTER(ctypes.c_void_p),
                                                                   ctypes.c_void_p]


class LowIntegrity:
    """SQUATTER run with a duplicate of this token labelled low integrity (S-1-16-4096), by the base
    interpreter: the venv's python.exe is a launcher that starts it, and at low integrity that start fails
    now and then (exit code 101; 15 of 270 launches under 8 parallel loops, none of 270 with the base
    interpreter). The squatter needs only ctypes."""

    def __init__(self, tmp_path, name):
        token, low, sid = W.HANDLE(), W.HANDLE(), ctypes.c_void_p()
        # TOKEN_ASSIGN_PRIMARY | TOKEN_DUPLICATE | TOKEN_QUERY | TOKEN_ADJUST_DEFAULT; a primary token
        assert a.OpenProcessToken(k.GetCurrentProcess(), 0x1 | 0x2 | 0x8 | 0x80, ctypes.byref(token))
        assert a.DuplicateTokenEx(token, 0x02000000, None, 0, 1, ctypes.byref(low)), ctypes.get_last_error()
        assert a.ConvertStringSidToSidW('S-1-16-4096', ctypes.byref(sid))
        label = Label(sid, 0x20)   # SE_GROUP_INTEGRITY
        assert a.SetTokenInformation(low, 25, ctypes.byref(label), ctypes.sizeof(label) + a.GetLengthSid(sid))
        script = tmp_path / 'squatter.py'
        script.write_text(SQUATTER, encoding='utf-8')
        python = getattr(sys, '_base_executable', sys.executable)
        command = ctypes.create_unicode_buffer(f'"{python}" -I "{script}" {name} {local_pipes.identity()[0]}')
        info, self.process = StartupInfo(), ProcessInformation()
        info.cb = ctypes.sizeof(info)
        try:
            assert a.CreateProcessAsUserW(low, None, command, None, None, False, 0x08000000,  # CREATE_NO_WINDOW
                                          None, str(tmp_path), ctypes.byref(info), ctypes.byref(self.process)), \
                ctypes.get_last_error()
        finally:
            for handle in (token, low):
                k.CloseHandle(handle)
            k.LocalFree(sid)
        self.name = name

    def wait_for_pipe(self, seconds=15):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if k.WaitNamedPipeW(local_pipes.PIPE_PREFIX + self.name, 100):
                return True
            if self.exit_code(0) is not None:
                return False
            time.sleep(0.05)
        return False

    def exit_code(self, ms=10000):
        if k.WaitForSingleObject(self.process.hProcess, ms) != 0:
            return None
        code = W.DWORD()
        k.GetExitCodeProcess(self.process.hProcess, ctypes.byref(code))
        return code.value

    def outcome(self, ms=10000):
        """('sent', bytes) or ('error', the error creating the pipe), from the squatter itself; None while it
        runs. Any other exit code is a launch that failed, an error of its own, never the pipe's result."""
        code = self.exit_code(ms)
        if code is None:
            return None
        if 1000 <= code < 2000:
            return 'sent', code - 1000
        if 2000 <= code < 3000:
            return 'error', code - 2000
        raise AssertionError(f'the low-integrity squatter did not run: exit code {code} '
                             '(3000: its owner text did not convert; else its launch failed; the pipe was not tried)')

    def close(self):
        if self.exit_code(0) is None:
            k.TerminateProcess(self.process.hProcess, 1)
        for handle in (self.process.hProcess, self.process.hThread):
            k.CloseHandle(handle)


def test_a_low_integrity_squatter_gets_no_cookie(tmp_path):
    """A sandboxed program of this user that creates the name first passes the owner and the
    session checks; its pipe's low label is refused, and it is sent nothing."""
    qapp()
    squatter = LowIntegrity(tmp_path, unique('browser'))
    try:
        assert squatter.wait_for_pipe(), squatter.outcome(0)
        with pytest.raises(PipeRefused, match='low-integrity'):
            request(OPEN, name=squatter.name, timeout=1500)
        assert squatter.outcome() == ('sent', 0), 'it was reached and sent nothing'
    finally:
        squatter.close()


def test_a_low_integrity_squatter_gets_no_path(tmp_path):
    qapp()
    squatter = LowIntegrity(tmp_path, unique('local'))
    try:
        assert squatter.wait_for_pipe(), squatter.outcome(0)
        launch = LocalInstance(squatter.name)
        assert launch.forward(['C:/Films/private.mkv'], timeout=1500) is False
        assert 'low-integrity' in launch.refusal
        assert squatter.outcome() == ('sent', 0)
    finally:
        squatter.close()


def test_a_low_integrity_process_cannot_add_an_instance_to_a_held_name(tmp_path):
    qapp()
    name = unique('browser')
    held = local_pipes.reserve(name)
    try:
        squatter = LowIntegrity(tmp_path, name)
        try:
            assert squatter.outcome() == ('error', local_pipes.ERROR_ACCESS_DENIED)
        finally:
            squatter.close()
    finally:
        held.close()


def security_text(handle):
    """Owner, access list and label of the pipe behind a client handle; this user reads `me`, as Windows
    writes it: by its SID, or by an alias (the built-in Administrator is LA)."""
    parts = 0x1 | 0x4 | 0x10   # OWNER_, DACL_, LABEL_SECURITY_INFORMATION
    descriptor, text, mine, me = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    assert not a.GetSecurityInfo(handle, 6, parts, None, None, None, None, ctypes.byref(descriptor))
    try:
        assert a.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, parts, ctypes.byref(text), None)
        assert a.ConvertStringSecurityDescriptorToSecurityDescriptorW('O:' + local_pipes.identity()[0], 1,
                                                                      ctypes.byref(mine), None)
        assert a.ConvertSecurityDescriptorToStringSecurityDescriptorW(mine, 1, 0x1, ctypes.byref(me), None)
        return ctypes.wstring_at(text.value).replace(ctypes.wstring_at(me.value)[2:], 'me')   # after 'O:'
    finally:
        for memory in (me, mine, text, descriptor):
            k.LocalFree(memory)


def test_the_pipe_is_this_users_alone_and_closed_to_lower_integrity():
    """On the reserved instance and on the player's Qt instance behind it: this user owns the pipe
    and alone has access, and its medium label lets nothing below medium read or write it."""
    qapp()
    expected = 'O:meD:P(A;;FA;;;me)S:AI(ML;;NWNR;;;ME)'   # AI: Windows marks the label auto-inherited
    name = unique('browser')
    held = local_pipes.reserve(name)
    server = QLocalServer()
    client = QLocalSocket()
    try:
        assert security_text(held.client) == expected
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        assert server.listen(name)
        client.connectToServer(name)
        assert client.waitForConnected(1000)
        # the server sees the connection on its own pipe event, which a busy machine signals later than
        # one round of events after the client's connect returns
        server.waitForNewConnection(5000)
        assert server.hasPendingConnections(), 'the connection reached the Qt instance'
        assert security_text(local_pipes._handle(client)) == expected
        assert local_pipes.server_problem(client) == ''
    finally:
        client.abort()
        server.close()
        held.close()


def test_only_a_name_in_use_is_none_any_other_failure_is_an_error():
    qapp()
    name = unique('browser')
    held = local_pipes.reserve(name)
    try:
        assert local_pipes.reserve(name) is None
    finally:
        held.close()
    with pytest.raises(OSError):
        local_pipes.reserve('')               # no name (ERROR_INVALID_NAME): no "name in use"


def test_the_hand_off_is_utf8_as_it_is():
    message = local_instance.payload(['D:/Фильмы/Ж.mkv'], 'id')
    assert message == '{"id": "id", "open": ["D:/Фильмы/Ж.mkv"]}\n'.encode('utf-8')
    assert len(message) == 49     # 8 Cyrillic letters, 2 bytes each in UTF-8 (6 as \uXXXX)
