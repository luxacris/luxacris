# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Named pipes that only this user's own players in this Windows session serve.

Windows has one pipe namespace for the whole machine, and any account can create a name first.
So the players' pipes (the browser connection and the local player's hand-off) follow three rules:

- the name holds the Windows session and a hash of the user's SID and the install folder;
- a server takes the pipe's first instance itself, owned by this user, open to this user alone
  and labelled medium integrity with no read or write from below (so a low-integrity or
  AppContainer process of this user, a sandbox, can neither connect nor add an instance), and
  holds it while it serves: while anyone else holds the name, it does not serve and says so;
- a client sends nothing until the pipe it reached is owned by this user, labelled at least
  medium integrity and served from this session (`check_server`); otherwise it stops with
  `PipeRefused`.

What this does not tell apart: another program of this user at medium integrity or above (a
restricted token included) that takes the name first. Such a program already has this user's
access to the files and cookies the pipes carry.
"""
import functools
import hashlib
import os

PIPE_PREFIX = '\\\\.\\pipe\\'
ERROR_ACCESS_DENIED = 5
ERROR_PIPE_BUSY = 231
ERROR_PIPE_LOCAL = 229
PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
MEDIUM_INTEGRITY = 0x2000
# Owner and the only access entry: this user (P: none inherited); the label: medium integrity,
# no write up and no read up (a process below medium can neither open nor add to the pipe).
SDDL = 'O:{sid}D:P(A;;GA;;;{sid})S:(ML;;NWNR;;;ME)'


class PipeRefused(ConnectionError):
    """The pipe reached is not served by this user's own player in this session: nothing was sent."""


_identity = None


def identity():
    """(user SID, Windows session id) of this process. Elsewhere: (the login name, 0)."""
    global _identity
    if _identity is None:
        _identity = _windows_identity() if os.name == 'nt' else (_login_name(), 0)
    return _identity


def _login_name():
    import getpass
    try:
        return getpass.getuser()
    except Exception:  # getpass raises OSError/KeyError without a login name
        return os.environ.get('USER', 'user')


def pipe_name(kind, root):
    """`luxacris-<kind>-<session>-<hash>`: the same in every process of this user in this
    session for the install folder `root`, and different for another user or session."""
    sid, session = identity()
    digest = hashlib.sha256(f'{sid}\n{root}'.encode('utf-8')).hexdigest()[:20]
    return f'luxacris-{kind}-{session}-{digest}'


@functools.cache
def _api():
    import ctypes
    from ctypes import wintypes as W
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    a = ctypes.WinDLL('advapi32', use_last_error=True)
    k.GetCurrentProcess.restype = W.HANDLE
    k.CloseHandle.argtypes = [W.HANDLE]
    k.LocalFree.argtypes = [ctypes.c_void_p]
    k.LocalFree.restype = ctypes.c_void_p
    k.ProcessIdToSessionId.argtypes = [W.DWORD, ctypes.POINTER(W.DWORD)]
    k.CreateNamedPipeW.restype = W.HANDLE
    k.CreateNamedPipeW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, W.DWORD, W.DWORD, W.DWORD, W.DWORD,
                                   ctypes.c_void_p]
    k.CreateFileW.restype = W.HANDLE
    k.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
    k.GetNamedPipeServerSessionId.argtypes = [W.HANDLE, ctypes.POINTER(W.ULONG)]
    k.GetNamedPipeServerProcessId.argtypes = [W.HANDLE, ctypes.POINTER(W.ULONG)]
    k.GetNamedPipeClientSessionId.argtypes = [W.HANDLE, ctypes.POINTER(W.ULONG)]
    k.GetNamedPipeClientProcessId.argtypes = [W.HANDLE, ctypes.POINTER(W.ULONG)]
    k.GetNamedPipeClientComputerNameW.argtypes = [W.HANDLE, W.LPWSTR, W.ULONG]
    k.OpenProcess.restype = W.HANDLE
    k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    a.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, ctypes.POINTER(W.HANDLE)]
    a.GetTokenInformation.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD)]
    a.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    a.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        W.LPCWSTR, W.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    a.GetAce.argtypes = [ctypes.c_void_p, W.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    a.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    a.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    a.GetSidSubAuthority.argtypes = [ctypes.c_void_p, W.DWORD]
    a.GetSidSubAuthority.restype = ctypes.POINTER(W.DWORD)
    a.GetSecurityInfo.restype = W.DWORD
    a.GetSecurityInfo.argtypes = [W.HANDLE, ctypes.c_int, W.DWORD, ctypes.POINTER(ctypes.c_void_p),
                                  ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.POINTER(ctypes.c_void_p)]
    return ctypes, W, k, a


def _sid_text(sid):
    ctypes, _W, k, a = _api()
    text = ctypes.c_void_p()
    if not a.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.wstring_at(text.value)
    finally:
        k.LocalFree(text)


def _windows_identity():
    ctypes, W, k, a = _api()
    token = W.HANDLE()
    if not a.OpenProcessToken(k.GetCurrentProcess(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = W.DWORD()
        a.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
        buffer = ctypes.create_string_buffer(size.value)
        if not a.GetTokenInformation(token, 1, buffer, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        sid = ctypes.c_void_p.from_buffer(buffer).value  # TOKEN_USER starts with the SID's pointer
        user = _sid_text(sid)
    finally:
        k.CloseHandle(token)
    session = W.DWORD()
    if not k.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)):
        raise ctypes.WinError(ctypes.get_last_error())
    return user, int(session.value)


class Reservation:
    """The pipe's first instance, held while this process serves the name.

    Its own client end is connected to it, so it never takes a connection meant for the
    server; it only keeps the name, its owner and its access list this process's."""

    def __init__(self, server, client):
        self.server, self.client = server, client

    def close(self):
        if os.name == 'nt':
            _ctypes, _W, k, _a = _api()
            for handle in (self.client, self.server):
                if handle:
                    k.CloseHandle(handle)
        self.server = self.client = None


def reserve(name):
    """A `Reservation` of `name`, or None while any process holds a pipe of that name; OSError
    when Windows refuses to make it. Not on Windows: an empty reservation unless a server
    answers on `name` (the local socket's file is in the user's own folder)."""
    if os.name != 'nt':
        return None if holder(name) != 'unknown' else Reservation(None, None)
    ctypes, W, k, a = _api()
    sid, _session = identity()
    descriptor = ctypes.c_void_p()
    if not a.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            SDDL.format(sid=sid), 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())

    class Attributes(ctypes.Structure):
        _fields_ = [('nLength', W.DWORD), ('lpSecurityDescriptor', ctypes.c_void_p), ('bInheritHandle', W.BOOL)]

    attributes = Attributes(ctypes.sizeof(Attributes), descriptor, False)
    path = PIPE_PREFIX + name
    invalid = (None, 0, ctypes.c_void_p(-1).value)
    try:
        for _ in range(3):
            # As QLocalServer creates its instances (duplex, overlapped, byte mode, unlimited),
            # plus FILE_FLAG_FIRST_PIPE_INSTANCE: it fails while the name exists; and no client of
            # another computer on this instance (QLocalServer makes the others without the flag: on the control
            # channel client_problem refuses such a client; a hand-off from one only opens a path).
            server = k.CreateNamedPipeW(path, 0x00000003 | 0x40000000 | 0x00080000, PIPE_REJECT_REMOTE_CLIENTS,
                                        255, 0, 0, 0,
                                        ctypes.byref(attributes))
            if server in invalid:
                error = ctypes.get_last_error()
                if error in (ERROR_ACCESS_DENIED, ERROR_PIPE_BUSY):   # the name exists
                    return None
                raise ctypes.WinError(error)
            # GENERIC_READ | GENERIC_WRITE, OPEN_EXISTING, SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION
            client = k.CreateFileW(path, 0x80000000 | 0x40000000, 0, None, 3, 0x00100000 | 0x00010000, None)
            if client not in invalid:
                return Reservation(server, client)
            # One of this user's clients reached the new instance first: closing it ends that
            # connection (the client tries again), and the name is taken anew.
            error = ctypes.get_last_error()
            k.CloseHandle(server)
        raise ctypes.WinError(error)
    finally:
        k.LocalFree(descriptor)


def _handle(socket):
    descriptor = socket.socketDescriptor()
    return int(descriptor) if descriptor not in (None, -1) else None


def server_problem(socket):
    """Why the server of the connected QLocalSocket `socket` is not this user's own in this
    session ('' when it is)."""
    if os.name != 'nt':
        return ''
    handle = _handle(socket)
    if handle is None:
        return 'the connection has no pipe handle'
    return handle_problem(handle)


def _integrity(acl):
    """The mandatory label's integrity level in the SACL `acl` (only labels are read); no label
    is medium, as Windows treats it."""
    ctypes, W, _k, a = _api()
    if not acl:
        return MEDIUM_INTEGRITY
    count = ctypes.c_ushort.from_address(acl + 4).value   # ACL: revision, padding, size, AceCount
    for index in range(count):
        ace = ctypes.c_void_p()
        if not a.GetAce(acl, index, ctypes.byref(ace)):
            continue
        if ctypes.c_ubyte.from_address(ace.value).value == 0x11:   # SYSTEM_MANDATORY_LABEL_ACE_TYPE
            sid = ace.value + 8                                    # after the header and the mask
            last = a.GetSidSubAuthorityCount(sid).contents.value - 1
            return a.GetSidSubAuthority(sid, last).contents.value
    return MEDIUM_INTEGRITY


def handle_problem(handle):
    """`server_problem` for a pipe handle of the client's end."""
    ctypes, W, k, a = _api()
    sid, session = identity()
    served = W.ULONG()
    if not k.GetNamedPipeServerSessionId(handle, ctypes.byref(served)):
        return 'its Windows session could not be read'
    if served.value != session:
        return 'it is served from another Windows session'
    owner, label, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    # SE_KERNEL_OBJECT; OWNER_ and LABEL_SECURITY_INFORMATION (both need only READ_CONTROL)
    if a.GetSecurityInfo(handle, 6, 0x00000001 | 0x00000010, ctypes.byref(owner), None, None,
                         ctypes.byref(label), ctypes.byref(descriptor)):
        return 'its owner could not be read'
    try:
        if _sid_text(owner) != sid:
            return 'another account owns it'
        if _integrity(label.value) < MEDIUM_INTEGRITY:
            return 'a low-integrity (sandboxed) program serves it'
    finally:
        k.LocalFree(descriptor)
    return ''


def _token_of(process):
    """(user SID, integrity level) of the process handle `process`'s token; None when it cannot be
    read."""
    ctypes, W, k, a = _api()
    token = W.HANDLE()
    if not a.OpenProcessToken(process, 0x0008, ctypes.byref(token)):   # TOKEN_QUERY
        return None
    try:
        found = []
        for kind in (1, 25):        # TokenUser, TokenIntegrityLevel: each starts with a SID pointer
            size = W.DWORD()
            a.GetTokenInformation(token, kind, None, 0, ctypes.byref(size))
            if not size.value:
                return None
            buffer = ctypes.create_string_buffer(size.value)
            if not a.GetTokenInformation(token, kind, buffer, size, ctypes.byref(size)):
                return None
            found.append(ctypes.c_void_p.from_buffer(buffer).value)
            if kind == 1:
                found[-1] = _sid_text(found[-1])
            else:
                sid = found[-1]
                last = a.GetSidSubAuthorityCount(sid).contents.value - 1
                found[-1] = a.GetSidSubAuthority(sid, last).contents.value
        return found[0], found[1]
    finally:
        k.CloseHandle(token)


def _computer_problem(ctypes, W, k, handle):
    """Why the pipe client on `handle` is not on this computer ('' when it is): Windows names the
    computer of a remote client and answers ERROR_PIPE_LOCAL for a local one."""
    name = ctypes.create_unicode_buffer(256)
    if k.GetNamedPipeClientComputerNameW(handle, name, ctypes.sizeof(name)):
        return 'it comes from another computer' + (f' ({name.value})' if name.value else '')
    error = ctypes.get_last_error()
    if error != ERROR_PIPE_LOCAL:
        return f'where it comes from could not be read (error {error})'
    return ''


def client_problem(socket):
    """Why the client of the server-side QLocalSocket `socket` is not this user's own program in
    this session at medium integrity or above ('' when it is). The pipe's access list already keeps
    other accounts and sandboxes out; this also turns away a client on another computer and this
    user's programs in another Windows session (the control channel answers its own session only:
    local_control)."""
    if os.name != 'nt':
        return ''
    handle = _handle(socket)
    if handle is None:
        return 'the connection has no pipe handle'
    ctypes, W, k, _a = _api()
    remote = _computer_problem(ctypes, W, k, handle)
    if remote:
        return remote
    sid, session = identity()
    value = W.ULONG()
    if not k.GetNamedPipeClientSessionId(handle, ctypes.byref(value)):
        return 'its Windows session could not be read'
    if value.value != session:
        return 'it comes from another Windows session'
    if not k.GetNamedPipeClientProcessId(handle, ctypes.byref(value)):
        return 'its program could not be read'
    process = k.OpenProcess(0x1000, False, value.value)     # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return 'its program could not be read'
    try:
        token = _token_of(process)
    finally:
        k.CloseHandle(process)
    if token is None:
        return 'its program could not be read'
    if token[0] != sid:
        return 'another account sent it'
    if token[1] < MEDIUM_INTEGRITY:
        return 'a low-integrity (sandboxed) program sent it'
    return ''


def check_server(socket):
    """Raise PipeRefused unless the connected `socket`'s server is this user's own in this session."""
    problem = server_problem(socket)
    if problem:
        socket.abort()
        raise PipeRefused(problem)


def server_pid(socket):
    """The process id of the connected `socket`'s server, or None."""
    if os.name != 'nt':
        return None
    handle = _handle(socket)
    if handle is None:
        return None
    ctypes, W, k, _a = _api()
    pid = W.ULONG()
    return int(pid.value) if k.GetNamedPipeServerProcessId(handle, ctypes.byref(pid)) else None


HELD_BY = {'own': 'another window of this player serves it',
           'other': 'another program holds its name',
           'unknown': 'its name is in use'}


def holder(name, timeout=200):
    """Who holds `name` when `reserve` refused it (a key of HELD_BY): 'own' (this user's player
    in this session), 'other' (a server that is not this user's own), or 'unknown' (no answer)."""
    from PySide6.QtNetwork import QLocalSocket
    probe = QLocalSocket()
    probe.connectToServer(name)
    try:
        if not probe.waitForConnected(timeout):
            return 'unknown'
        return 'other' if server_problem(probe) else 'own'
    finally:
        probe.abort()
        probe.deleteLater()
