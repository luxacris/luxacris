# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Single-instance handoff for the local player.

A second launch ("Open with", a double-clicked file, the Start-menu shortcut)
forwards its paths to the running window over a local pipe of this user in this
Windows session and exits; ``--new-window`` bypasses this. The pipe follows
``local_pipes``: the window holds its first instance, and a launch sends nothing
to a pipe that is not this user's own in this session.

Selecting several files and pressing Enter starts one process per file at the
same moment, before any of them listens. A per-user named mutex decides which
one becomes the window; the others keep handing their paths to it until it
answers. Every hand-off carries an id, so a retry after a late acknowledgement
(the window still starting up) is never opened twice.

The same pipe carries the control channel (local_control, docs/dev/control.md):
a line ``{"id": ..., "control": {...}}`` is answered with one JSON line, as many
on one connection as the client sends. It is served only when the window was
started with the switch (``control`` set) and only to a client of this user in
this session on this computer (local_pipes.client_problem); otherwise the answer
says why.
"""
from collections import deque
import json
import os
import time
import uuid

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from . import local_pipes
from .config import ROOT

SERVER = local_pipes.pipe_name('local', ROOT)
# Above what the longest command line Windows passes makes (32 767 UTF-16 units, at most 3
# bytes each in UTF-8, a backslash 2 in JSON). Relative names made absolute can pass it: a
# hand-off that does is not tried, and the launch opens its own window (hand_off).
MAX_MESSAGE = 256 * 1024
ACK = b'ok\n'
HANDOFF_SECONDS = 10.0  # how long a second launch keeps trying a starting or busy window
ERROR_ALREADY_EXISTS = 183


def mutex_name(server=SERVER):
    return 'Local\\' + server


def create_mutex(name):
    """(handle, first): ``first`` is False while another process holds ``name``.
    The handle keeps the name alive until ``close_handle`` or process exit. A mutex
    that cannot be made at all (another account's denies access) gives ``first``:
    this process then opens its own window at once instead of waiting for one."""
    if os.name != 'nt':
        return None, True
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
        handle = kernel32.CreateMutexW(None, False, name)
        existed = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
    except (AttributeError, OSError):
        return None, True
    return handle, not handle or not existed


def close_handle(handle):
    if handle and os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
        except (AttributeError, OSError):
            pass


def allow_foreground(pid):
    """Let the running instance (process ``pid``) take the foreground for the
    forwarded file: Windows only grants that to a process the launching
    (foreground) process allows."""
    if os.name != 'nt' or not pid:
        return
    try:
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(int(pid))
    except (AttributeError, OSError):
        pass


def payload(paths, request):
    """The hand-off message: one JSON line in UTF-8, non-ASCII names as they are."""
    message = {'id': request, 'open': [str(p) for p in paths]}
    return json.dumps(message, ensure_ascii=False).encode('utf-8') + b'\n'


TOO_MANY = 'too many files for one hand-off'


def parse_request(data):
    """(id, paths) of a hand-off, or None for anything malformed or oversized
    (``id`` is '' when the sender gave none)."""
    if len(data) > MAX_MESSAGE:
        return None
    try:
        message = json.loads(bytes(data).decode('utf-8'))
    except (ValueError, UnicodeError):
        return None
    paths = message.get('open') if isinstance(message, dict) else None
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        return None
    request = message.get('id')
    return (request if isinstance(request, str) else ''), paths


def parse_message(data):
    """The forwarded path list, or None for anything malformed or oversized."""
    request = parse_request(data)
    return None if request is None else request[1]


CONTROL_OFF = ('the control channel is off: the player was started without --control '
               '(or LUXACRIS_CONTROL=1)')


def control_request(line):
    """The command of a control line (a dict, maybe malformed inside), or None for any other line
    (a hand-off, or anything unreadable)."""
    if len(line) > MAX_MESSAGE:
        return None
    try:
        message = json.loads(bytes(line).decode('utf-8'))
    except (ValueError, UnicodeError):
        return None
    if not isinstance(message, dict) or 'control' not in message:
        return None
    command = message['control']
    return command if isinstance(command, dict) else {'cmd': None}


def control_answer(answer):
    """One answer line, UTF-8, names as they are."""
    return json.dumps(answer, ensure_ascii=False, allow_nan=False, default=str).encode('utf-8') + b'\n'


class LocalInstance(QObject):
    opened = Signal(list)

    def __init__(self, name=SERVER, parent=None):
        super().__init__(parent)
        self.name = name
        self.server = None
        self.clients = {}
        self.seen = deque(maxlen=64)  # hand-off ids already opened
        self.mutex = None
        self.first = None
        self.reservation = None
        self.refusal = ''  # why the last forward() or listen() was refused ('' when it was not)
        # The control channel's handler (local_control.Control.handle: a command dict to its
        # answer), None while the switch is off: then a control line is answered CONTROL_OFF.
        self.control = None

    def claim(self):
        """True when this process is the first instance (and should serve
        hand-offs); False while another one exists, even one still starting."""
        if self.first is None:
            self.mutex, self.first = create_mutex(mutex_name(self.name))
        return self.first

    def hand_off(self, paths, seconds=HANDOFF_SECONDS, timeout=1500):
        """Forward ``paths`` to the first instance, retrying (with the same id)
        while it does not listen yet or is too busy to acknowledge in time. A
        refusal (a message too long, a pipe that is not this user's own) ends it
        at once: the caller opens the paths itself."""
        request = uuid.uuid4().hex
        deadline = time.monotonic() + seconds
        while True:
            if self.forward(paths, timeout, request):
                return True
            if self.refusal or time.monotonic() >= deadline:
                return False
            time.sleep(0.1)

    def forward(self, paths, timeout=1500, request=None):
        """Hand ``paths`` to a running instance. True once it acknowledged them.
        Nothing is sent to a pipe that is not this user's own in this session:
        then False, with the reason in ``refusal``."""
        self.refusal = ''
        message = payload(paths, request or uuid.uuid4().hex)
        if len(message) > MAX_MESSAGE:
            self.refusal = TOO_MANY
            return False
        socket = QLocalSocket()
        socket.connectToServer(self.name)
        try:
            if not socket.waitForConnected(timeout):
                return False
            problem = local_pipes.server_problem(socket)
            if problem:
                self.refusal = 'the hand-off pipe is not this player\'s: ' + problem
                return False
            allow_foreground(local_pipes.server_pid(socket))
            socket.write(message)
            if not socket.waitForBytesWritten(timeout):
                return False
            reply = bytearray()
            while ACK not in reply:
                if not socket.waitForReadyRead(timeout):
                    return False
                reply += bytes(socket.readAll())
            return True
        finally:
            socket.abort()
            socket.deleteLater()

    def listen(self):
        """Serve forwarded opens. False, with the reason in ``refusal``, while any
        process holds the pipe's name: another window of this player, or another
        program (``local_pipes.reserve``)."""
        if self.server is not None:
            return self.server.isListening()
        try:
            reservation = local_pipes.reserve(self.name)
        except OSError as exc:
            self.refusal = f'the pipe could not be made: {exc.strerror or exc}'
            return False
        if reservation is None:
            self.refusal = local_pipes.HELD_BY[local_pipes.holder(self.name)]
            return False
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._accept)
        if not self.server.listen(self.name):
            QLocalServer.removeServer(self.name)  # a stale Unix socket file
            if not self.server.listen(self.name):
                reservation.close()
                self.refusal = 'the pipe could not be made: ' + self.server.errorString()
                return False
        self.reservation = reservation
        self.refusal = ''
        return True

    def _accept(self):
        while self.server is not None and self.server.hasPendingConnections():
            client = self.server.nextPendingConnection()
            self.clients[client] = bytearray()
            client.readyRead.connect(lambda c=client: self._read(c))
            client.disconnected.connect(lambda c=client: self._drop(c, closed=True))

    def _read(self, client):
        buffer = self.clients.get(client)
        if buffer is None:  # already answered; the sender closes the connection
            client.readAll()
            return
        buffer += bytes(client.readAll())
        while b'\n' in buffer:
            line, rest = bytes(buffer).split(b'\n', 1)
            command = control_request(line)
            if command is None:
                break
            buffer[:] = rest
            client.write(self._answer(client, command))
            client.flush()
            if self.clients.get(client) is not buffer:
                return      # the handler closed the instance, or the client went
        if b'\n' not in buffer:
            if len(buffer) > MAX_MESSAGE:
                self._drop(client)
            return
        parsed = parse_request(bytes(buffer.split(b'\n', 1)[0]))
        if parsed is None:
            self._drop(client)
            return
        request, paths = parsed
        # The sender disconnects after reading the reply: closing the pipe from
        # this side first would discard the unread acknowledgement.
        self.clients[client] = None
        client.write(ACK)
        client.flush()
        if request and request in self.seen:
            return  # a retry of a hand-off whose acknowledgement came too late
        if request:
            self.seen.append(request)
        self.opened.emit(paths)

    def _answer(self, client, command):
        """The answer line to a control command: refused while the switch is off or for a client
        that is not this user's own in this session (nothing of the player is read then)."""
        if self.control is None:
            return control_answer({'ok': False, 'error': CONTROL_OFF})
        problem = local_pipes.client_problem(client)
        if problem:
            return control_answer({'ok': False, 'error': 'the control channel answers only this user in '
                                                         'this Windows session: ' + problem})
        try:
            answer = self.control(command)
        except Exception as exc:      # a command that broke must not take the pipe down with it
            answer = {'ok': False, 'error': f'the command failed: {type(exc).__name__}: {exc}'}
        return control_answer(answer)

    def _drop(self, client, closed=False):
        if client not in self.clients:
            return
        self.clients.pop(client)
        try:
            # The handlers reference this object; left connected, a socket that
            # outlives it (or dies with it) calls back into a destroyed instance.
            client.readyRead.disconnect()
            client.disconnected.disconnect()
            if not closed:  # never abort from inside its own disconnected signal
                client.abort()
            client.deleteLater()
        except (RuntimeError, TypeError):  # already destroyed with the server
            pass

    def close(self):
        """Stop serving. Sockets and the server are released through the event
        loop, never synchronously while one of their signals may be pending."""
        for client in list(self.clients):
            self._drop(client)
        close_handle(self.mutex)
        self.mutex = None
        server, self.server = self.server, None
        if server is not None:
            server.newConnection.disconnect()
            server.close()
            server.deleteLater()
        if self.reservation is not None:
            self.reservation.close()
            self.reservation = None
