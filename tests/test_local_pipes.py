# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The players' pipes (the browser connection, the local player's hand-off): a name another
process created first is not served, and nothing is sent to a pipe that is not this user's
own in this session, the browser sign-in included.

Another Windows account cannot be made in a test. The squatting pipe here is a real pipe
created first; "another account" is what the client expects (its user SID), so the real
owner and session read from the pipe do not match."""
import json
import os
import subprocess
import sys
import time
import uuid

import pytest
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from luxacris import browser_bridge, local_instance, local_pipes, native_host
from luxacris.config import ROOT
from luxacris.browser_bridge import BRIDGE_HELD_BY, REFUSED, BrowserBridge, request
from luxacris.local_instance import LocalInstance
from luxacris.local_pipes import PipeRefused

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows named pipes')

COOKIES = [{'name': 'SAPISID', 'value': 'secret-value', 'domain': '.youtube.com', 'path': '/',
            'secure': True, 'expires': 0}]
OPEN = {'action': 'open', 'url': 'https://www.youtube.com/watch?v=aqz-KE-bpKQ', 'video': 'aqz-KE-bpKQ',
        'position': 0, 'speed': 1, 'paused': False, 'mode': 'attached', 'language': 'en', 'cookies': COOKIES}


def qapp():
    return QApplication.instance() or QApplication([])


def unique(kind):
    return f'luxacris-{kind}-test-{uuid.uuid4().hex[:12]}'


class Squatter:
    """A pipe server created before the player's, keeping every byte it is sent."""

    def __init__(self, name):
        self.server = QLocalServer()
        self.server.setSocketOptions(QLocalServer.SocketOption.WorldAccessOption)
        assert self.server.listen(name)
        self.received = bytearray()
        self.connections = 0

    def drain(self):
        app = qapp()
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            app.processEvents()
            while self.server.hasPendingConnections():
                client = self.server.nextPendingConnection()
                self.connections += 1
                client.waitForReadyRead(50)
                self.received += bytes(client.readAll())
            time.sleep(0.01)
        return bytes(self.received)

    def close(self):
        self.server.close()


@pytest.fixture(params=['another user', 'Administrators'])
def another_account(request, monkeypatch):
    """The pipe's owner is not the client's own SID: the client is another user, or the pipe's owner reads as
    this user's Administrators group (S-1-5-32-544), the default owner of an elevated administrator's programs
    (a simulated owner)."""
    sid, session = local_pipes.identity()
    if request.param == 'another user':
        other = f"{sid.rsplit('-', 1)[0]}-{int(sid.rsplit('-', 1)[1]) + 1}"      # another account of this computer
        monkeypatch.setattr(local_pipes, 'identity', lambda: (other, session))
    else:
        monkeypatch.setattr(local_pipes, '_sid_text', lambda owner: 'S-1-5-32-544')     # the owner as read


@pytest.fixture
def bridge_window(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    app = qapp()
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'bridge.ini'), QSettings.Format.IniFormat))
    yield window
    if getattr(window, 'browser_bridge', None):
        window.browser_bridge.close()
    window.close()
    app.processEvents()


def test_the_names_hold_the_session_and_differ_for_another_user(monkeypatch):
    sid, session = local_pipes.identity()
    assert sid.startswith('S-1-5-') and isinstance(session, int)
    from luxacris.browser_protocol import SERVER_NAME
    assert SERVER_NAME.startswith(f'luxacris-browser-{session}-')
    assert local_instance.SERVER.startswith(f'luxacris-local-{session}-')
    mine = local_pipes.pipe_name('browser', 'C:/LuxAcris')
    monkeypatch.setattr(local_pipes, 'identity', lambda: ('S-1-5-21-1-2-3-1001', session))
    assert local_pipes.pipe_name('browser', 'C:/LuxAcris') != mine
    monkeypatch.setattr(local_pipes, 'identity', lambda: (sid, session + 1))
    assert local_pipes.pipe_name('browser', 'C:/LuxAcris') != mine


def test_a_server_takes_the_first_instance_and_holds_it():
    qapp()
    name = unique('pipes')
    held = local_pipes.reserve(name)
    try:
        assert held is not None
        assert local_pipes.reserve(name) is None          # anyone else creating the name first fails
        assert local_pipes.holder(name) == 'unknown'      # the reservation takes no connection itself
    finally:
        held.close()
    again = local_pipes.reserve(name)
    assert again is not None
    again.close()


def test_a_squatted_browser_connection_is_not_served_and_says_so(bridge_window, monkeypatch):
    name = unique('browser')
    squatter = Squatter(name)
    try:
        bridge = bridge_window.browser_bridge = BrowserBridge(bridge_window, name=name)
        assert bridge.listening is False and bridge.reservation is None
        assert bridge.refusal == BRIDGE_HELD_BY['own']     # this test's squatter is this user's own
        sid, session = local_pipes.identity()
        monkeypatch.setattr(local_pipes, 'identity', lambda: ('S-1-5-21-1-2-3-1001', session))
        assert local_pipes.holder(name) == 'other'
        assert 'Another program' in BRIDGE_HELD_BY['other']
    finally:
        squatter.close()


def test_a_closing_player_answers_closed_and_stops_listening(bridge_window, monkeypatch):
    """The window starts to close: a request taken and not answered yet gets "closed", and the next
    one finds nothing listening, so the host says "closed" too, never "busy" (NoResponse)."""
    from PySide6.QtNetwork import QLocalSocket
    app = qapp()
    name = unique('browser')
    bridge = bridge_window.browser_bridge = BrowserBridge(bridge_window, name=name)
    assert bridge.listening
    client = QLocalSocket()
    client.connectToServer(name)
    assert client.waitForConnected(2000)
    deadline = time.monotonic() + 2
    while not bridge.clients and time.monotonic() < deadline:
        app.processEvents()
    assert bridge.clients                       # taken; its request not read yet (the player busy)
    client.write(b'{"action": "status"')
    client.flush()
    bridge.closing()
    assert client.waitForReadyRead(2000)
    assert json.loads(bytes(client.readAll()).split(b'\n')[0]) == browser_bridge.CLOSED
    client.abort()
    assert bridge.reservation is None and not bridge.server.isListening()
    with pytest.raises(ConnectionError) as refused:
        request({'action': 'status'}, name=name, timeout=300)
    assert not isinstance(refused.value, browser_bridge.NoResponse)
    monkeypatch.setattr(browser_bridge, 'request', lambda message, name=name, timeout=2000:
                        request(message, name, timeout))
    monkeypatch.setattr(native_host, 'browser_process', lambda kind='chromium': None)
    # with what the host says itself: whether the player follows the window of the browser that started it
    assert native_host.dispatch({'action': 'status'}) == {**browser_bridge.CLOSED, 'inPage': False,
                                                          **native_host.status_extras()}


class Pending:
    """A page's connection as closing() meets it: its write still going, and `waited` run in its wait to hang up,
    `written` in its wait for the answer to leave."""
    def __init__(self, state=QLocalSocket.LocalSocketState.ConnectedState, waited=None, written=None):
        self.calls, self.now, self.waited, self.written = [], state, waited, written

    def state(self):
        return self.now

    def waitForDisconnected(self, msecs):
        self.calls.append(('hang up', msecs))
        if self.waited:
            self.waited()
        return False

    def write(self, data):
        self.calls.append(('write', json.loads(bytes(data))))

    def flush(self):
        pass

    def waitForBytesWritten(self, msecs):
        self.calls.append('wait')
        if self.written:
            self.written()
        return False                    # still going

    def readAll(self):
        return b'{"action": "status"}\n'

    def disconnectFromServer(self):
        self.calls.append('disconnect')  # closing once written: no disconnected() yet

    def abort(self):
        self.calls.append('abort')


def test_closing_waits_for_its_answer_to_leave_and_never_cuts_it(bridge_window, monkeypatch):
    """A pipe writes in the event loop, which stops once the player closes: closing() waits for its
    answer to leave and for a connected page to read it and hang up (CLOSED_READ_MS from the start), and
    a client whose write is still pending is left to finish it (close() aborts the clients it still
    holds). A page already gone is not waited for."""
    monkeypatch.setattr(browser_bridge.time, 'monotonic', lambda: 50.0)
    assert browser_bridge.CLOSED_READ_MS >= 500          # time for a page to read: it is not cut at once
    bridge = bridge_window.browser_bridge = BrowserBridge(bridge_window, name=unique('browser'))
    pending, gone = Pending(), Pending(QLocalSocket.LocalSocketState.UnconnectedState)
    bridge.clients[pending] = bytearray(b'{"action": "status"')
    bridge.clients[gone] = bytearray()
    bridge.closing()
    assert pending.calls == [('write', browser_bridge.CLOSED), 'wait', ('hang up', browser_bridge.CLOSED_READ_MS),
                             'disconnect']
    assert gone.calls == [('write', browser_bridge.CLOSED), 'wait', 'disconnect']
    assert not bridge.clients


def test_a_page_that_connects_or_asks_while_closing_waits_hears_closed_within_one_bound(bridge_window,
                                                                                         monkeypatch):
    """While closing() waits for one page to hang up, another connects: it is taken and answered too, with
    what is left of CLOSED_READ_MS, and a request read meanwhile is not handled but answered CLOSED. Past
    the bound a page is answered without a wait (Qt waits for ever on a negative time), the pages that
    connected during the wait that reached it are answered once more without one, and one that connects
    after that is left to close(): the hang-up waits never hold the player's close longer."""
    clock = [50.0]
    monkeypatch.setattr(browser_bridge.time, 'monotonic', lambda: clock[0])
    bridge = bridge_window.browser_bridge = BrowserBridge(bridge_window, name=unique('browser'))
    handled = []
    monkeypatch.setattr(bridge, 'handle', lambda message: handled.append(message) or {'ok': True})

    class Server:
        """The bridge's server while it closes: `arrivals` connect at its next look."""
        def __init__(self):
            self.arrivals = []

        def waitForNewConnection(self, msecs):
            if not self.arrivals:
                return False, False
            bridge.clients[self.arrivals.pop(0)] = bytearray()
            return True, False

        def close(self):
            pass
    bridge.server.close()
    server = bridge.server = Server()
    after = Pending()
    late = Pending(written=lambda: server.arrivals.append(after))

    def second_waits():
        clock[0] += 1.0                                  # past the bound
        server.arrivals.append(late)

    second, third = Pending(waited=second_waits), Pending()
    asking = Pending()

    def first_waits():
        clock[0] += 0.25
        server.arrivals += [second, third]
        bridge._read(asking)                             # its request arrives during the wait

    first = Pending(waited=first_waits)
    bridge.clients[first] = bytearray()
    bridge.clients[asking] = bytearray()
    bridge.closing()
    left = browser_bridge.CLOSED_READ_MS - 250
    assert handled == []
    assert first.calls[2] == ('hang up', browser_bridge.CLOSED_READ_MS)
    assert asking.calls == [('write', browser_bridge.CLOSED), 'wait', ('hang up', left), 'disconnect']
    assert second.calls == [('write', browser_bridge.CLOSED), 'wait', ('hang up', left), 'disconnect']
    assert third.calls == [('write', browser_bridge.CLOSED), 'wait', 'disconnect']   # the bound passed: no wait
    assert late.calls == [('write', browser_bridge.CLOSED), 'wait', 'disconnect']   # came during the last wait
    assert after.calls == [] and server.arrivals == [after]      # after the last look: close() cuts it


def test_a_request_made_while_the_player_closes_hears_closed(bridge_window):
    """The window's close runs without the event loop: a page's request that connects meanwhile is
    not taken yet when the bridge closes, and hears CLOSED, never nothing (the host's "busy"). The page
    is the host's request() in a process of its own, as the native host is, and the close starts once it
    has connected and checked the pipe's owner, often before it writes: the answer waits for the page to
    read it (CLOSED_READ_MS). Without that wait, runs under load heard "did not respond". Not on a
    thread of this process: Qt's waits there hold the interpreter's lock, so the close could not start
    until the page's write or read gave up."""
    name = unique('browser')
    bridge = bridge_window.browser_bridge = BrowserBridge(bridge_window, name=name)
    assert bridge.listening
    page = run_child("import json; from PySide6.QtCore import QCoreApplication; app = QCoreApplication([]); "
                     "from luxacris import browser_bridge, local_pipes\n"
                     "check = local_pipes.check_server\n"
                     "def checked(socket):\n"
                     "    check(socket)\n"
                     "    print('connected', flush=True)\n"
                     "local_pipes.check_server = checked\n"
                     "try:\n"
                     f"    answer = browser_bridge.request({{'action': 'status'}}, name={name!r}, timeout=5000)\n"
                     "except Exception as exc:\n"
                     "    answer = f'{type(exc).__name__}: {exc}'\n"
                     "print(json.dumps(answer), flush=True)\n")
    try:
        line = page.stdout.readline().strip()
        assert line == b'connected', page.communicate(timeout=30)[1].decode()[-2000:]   # busy closing meanwhile
        assert not bridge.clients
        bridge.closing()
        out, err = page.communicate(timeout=30)
    finally:
        if page.poll() is None:
            page.kill()
    assert json.loads(out.decode().strip().splitlines()[-1]) == browser_bridge.CLOSED, err.decode()[-2000:]


def test_the_window_stops_serving_the_page_once_its_settings_are_written(bridge_window, monkeypatch):
    """closeEvent: the bridge closes once the settings are written and synced (a player the switch
    starts then reads them), before mpv's quit."""
    from luxacris.backend import MpvBackend
    calls = []
    bridge = bridge_window.browser_bridge = BrowserBridge(bridge_window, name=unique('browser'))
    monkeypatch.setattr(BrowserBridge, 'closing', lambda self: calls.append('closing'))
    monkeypatch.setattr(MpvBackend, 'close', lambda self: calls.append('mpv'))
    monkeypatch.setattr(bridge_window.settings, 'setValue', lambda *a: calls.append('settings'))
    monkeypatch.setattr(bridge_window.settings, 'sync', lambda: calls.append('sync'))
    bridge_window.close()
    at = calls.index('closing')
    assert 'settings' in calls[:at] and 'settings' not in calls[at:]
    assert calls[at - 1] == 'sync' and 'mpv' in calls[at:]
    bridge.close()


def test_a_bridge_that_fails_to_close_skips_nothing_else(bridge_window, monkeypatch):
    from luxacris.backend import MpvBackend
    calls = []
    bridge = bridge_window.browser_bridge = BrowserBridge(bridge_window, name=unique('browser'))

    def gone(self):
        raise RuntimeError('Internal C++ object already deleted.')
    monkeypatch.setattr(BrowserBridge, 'closing', gone)
    monkeypatch.setattr(BrowserBridge, 'close', lambda self: calls.append('bridge'))
    monkeypatch.setattr(MpvBackend, 'close', lambda self: calls.append('mpv'))
    bridge_window.close()
    assert calls == ['mpv', 'bridge']
    monkeypatch.undo()
    bridge.close()


def test_an_open_the_closing_player_took_starts_the_player_again(monkeypatch):
    """The switch turned on as the player closes: its "closed" answer starts the player again, as for
    a player that is gone; any other request is answered "closed"."""
    answers, started, sent = [dict(browser_bridge.CLOSED), {'ok': True, 'video': 'aqz-KE-bpKQ'}], [], []

    def fake_request(message, name=None, timeout=2000):
        sent.append(message['action'])
        return answers.pop(0)
    monkeypatch.setattr(browser_bridge, 'request', fake_request)
    monkeypatch.setattr(native_host, 'start_player', lambda command, browser='chromium': started.append(command))
    monkeypatch.setattr(native_host, 'player_command', lambda: ['player'])
    monkeypatch.setattr(native_host, 'browser_process', lambda kind='chromium': None)
    monkeypatch.setattr(native_host.time, 'sleep', lambda seconds: None)
    assert native_host.dispatch(dict(OPEN)) == {'ok': True, 'video': 'aqz-KE-bpKQ'}
    assert started == [['player']] and sent == ['open', 'open']
    answers[:] = [dict(browser_bridge.CLOSED)]
    assert native_host.dispatch({'action': 'status'}) == {**browser_bridge.CLOSED, 'inPage': False,
                                                          **native_host.status_extras()}
    assert started == [['player']]


def test_a_connection_windows_refuses_says_so_in_plain_words(bridge_window, monkeypatch):
    from PySide6.QtNetwork import QLocalServer
    from luxacris import browser_bridge
    journal = []
    monkeypatch.setattr(BrowserBridge, '_journal', lambda self, text: journal.append(text))
    monkeypatch.setattr(QLocalServer, 'listen', lambda self, name: False)
    monkeypatch.setattr(QLocalServer, 'errorString', lambda self: 'QLocalServer::listen: Unknown error 5')
    bridge = bridge_window.browser_bridge = BrowserBridge(bridge_window, name=unique('browser'))
    assert bridge.listening is False and bridge.reservation is None
    # the banner's words are plain; what Windows said is in the Playback log
    assert bridge.refusal == browser_bridge.NOT_MADE and 'QLocalServer' not in bridge.refusal
    assert journal == ['browser connection not made: QLocalServer::listen: Unknown error 5']


def test_no_cookie_reaches_a_squatter(another_account, monkeypatch):
    qapp()
    name = unique('browser')
    squatter = Squatter(name)
    try:
        with pytest.raises(PipeRefused, match='another account owns it'):
            request(OPEN, name=name, timeout=500)
        # Through the host: the extension gets the reason, and no player is started under a held name.
        started = []
        monkeypatch.setattr(browser_bridge, 'request', lambda message, name=name, timeout=2000:
                            request(message, name, timeout))
        monkeypatch.setattr(native_host.subprocess, 'Popen', lambda *a, **k: started.append(a))
        monkeypatch.setattr(native_host, 'browser_process', lambda kind='chromium': None)
        reply = native_host.dispatch(OPEN)
        assert reply == {'ok': False, 'error': REFUSED} and not started
        assert squatter.drain() == b'' and squatter.connections >= 1   # it was reached, and sent nothing
    finally:
        squatter.close()


def test_the_host_hands_its_foreground_right_on_only_for_show_log(monkeypatch):
    """Show log brings the Playback log to the front: Windows lets the player do that only when the host,
    started by the browser the viewer clicked in, allows the player's process (the pipe server's, a stand-in PID
    here: the test's server is its own process); no other request hands the right on. The server holds its name
    as the player's does (reserve: this user owns the pipe, also where an elevated administrator's programs make
    what the Administrators group owns)."""
    qapp()
    name = unique('browser')
    server = QLocalServer()
    held = local_pipes.reserve(name)
    try:
        assert server.listen(name)
        allowed = []
        monkeypatch.setattr(browser_bridge, 'allow_foreground', allowed.append)
        monkeypatch.setattr(local_pipes, 'server_pid', lambda socket: 4242)
        for message in ({'action': 'status'}, {'action': 'log'}, {'action': 'release', 'video': 'aqz-KE-bpKQ'}):
            browser_bridge._send_request(message, name, 500).abort()
        assert allowed == [4242]
    finally:
        server.close()
        held.close()


def test_another_session_is_refused_too(monkeypatch):
    qapp()
    name = unique('browser')
    squatter = Squatter(name)
    try:
        sid, session = local_pipes.identity()
        monkeypatch.setattr(local_pipes, 'identity', lambda: (sid, session + 1))
        with pytest.raises(PipeRefused, match='another Windows session'):
            request(OPEN, name=name, timeout=500)
        assert squatter.drain() == b''
    finally:
        squatter.close()


def run_child(code):
    """A separate process, as the native host and a second launch are."""
    return subprocess.Popen([sys.executable, '-c', code], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def wait_for(child, done=lambda: True, seconds=20):
    app = qapp()
    deadline = time.monotonic() + seconds
    while (child.poll() is None or not done()) and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    if child.poll() is None:
        child.kill()
    return child.wait(5)


def test_the_players_own_bridge_still_answers(bridge_window):
    name = unique('browser')
    bridge = bridge_window.browser_bridge = BrowserBridge(bridge_window, name=name)
    assert bridge.listening and bridge.refusal == ''
    child = run_child("import json; from PySide6.QtCore import QCoreApplication; app = QCoreApplication([]); "
                      "from luxacris.browser_bridge import request; "
                      f"reply = request({{'action': 'status'}}, name={name!r}, timeout=5000); "
                      "print(json.dumps([reply['ok'], reply['protocol']]))")   # small: the pipe is read after exit
    assert wait_for(child) == 0, child.stderr.read().decode(errors='replace')[-1500:]
    assert json.loads(child.stdout.read()) == [True, browser_bridge.PROTOCOL]


def test_a_squatted_hand_off_is_refused_at_once_and_sends_no_path(another_account):
    qapp()
    name = unique('local')
    squatter = Squatter(name)
    try:
        launch = LocalInstance(name)
        start = time.monotonic()
        assert launch.hand_off(['C:/Films/private.mkv'], seconds=10) is False
        assert time.monotonic() - start < 3, 'a refusal is not retried for the whole hand-off time'
        assert 'another account owns it' in launch.refusal
        assert squatter.drain() == b''
    finally:
        squatter.close()


def test_a_window_does_not_serve_a_name_another_process_holds():
    qapp()
    name = unique('local')
    squatter = Squatter(name)
    try:
        window = LocalInstance(name)
        assert window.listen() is False and window.reservation is None
        assert window.refusal == local_pipes.HELD_BY['own']
    finally:
        squatter.close()


def test_many_non_ascii_paths_fit_one_hand_off():
    """150 paths of 84 Cyrillic characters: about 13 000 command-line characters. Escaped as
    \\uXXXX they made 64 KiB too little, and every launch waited 10 s for a second window."""
    app = qapp()
    name = unique('local')
    window = LocalInstance(name)
    received = []
    window.opened.connect(received.append)
    assert window.listen()
    paths = [f'C:/Видео/{i:03d} ' + 'Ж' * 70 + '.mkv' for i in range(150)]
    assert len(json.dumps({'open': paths}).encode()) > 64 * 1024     # the earlier form did not fit
    child = run_child("import sys; from PySide6.QtCore import QCoreApplication; app = QCoreApplication([]); "
                      "from luxacris.local_instance import LocalInstance; "
                      f"sys.exit(0 if LocalInstance({name!r}).hand_off({paths!r}, seconds=10) else 1)")
    try:
        assert wait_for(child, lambda: received) == 0 and received == [paths]
    finally:
        window.close()


def test_a_hand_off_that_can_never_fit_is_not_retried():
    qapp()
    launch = LocalInstance(unique('local'))
    start = time.monotonic()
    assert launch.hand_off(['C:/' + 'x' * 300_000], seconds=10) is False
    assert time.monotonic() - start < 1 and launch.refusal == local_instance.TOO_MANY


def test_a_mutex_that_cannot_be_made_counts_as_the_first_instance():
    handle, first = local_instance.create_mutex('Local\\no\\such\\folder')
    assert not handle and first is True
