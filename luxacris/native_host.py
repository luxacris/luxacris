# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The browsers' native messaging host (Edge, Chrome, Firefox): framed stdio -> restricted player IPC."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import time
import threading

from . import app_ids
from .browser_protocol import MAX_MESSAGE, validate
from .config import ROOT


def read_exact(stream, count):
    data = bytearray()
    while len(data) < count:
        chunk = stream.read(count - len(data))
        if not chunk:
            if not data:
                return None
            raise ValueError("Truncated native message.")
        data.extend(chunk)
    return bytes(data)


class TooLarge(ValueError):
    """A message over MAX_MESSAGE but under SKIP_LIMIT: read and answered, not acted on."""
    def __init__(self, size, request_id):
        super().__init__(f"The request was too large for the desktop player ({size // 1024} KB, "
                         f"at most {MAX_MESSAGE // 1024} KB).")
        self.request_id = request_id


SKIP_LIMIT = 1024 * 1024   # a larger message ends the host (the extension reconnects)


def read_message(stream):
    header = read_exact(stream, 4)
    if header is None:
        return None
    size = struct.unpack("<I", header)[0]
    if MAX_MESSAGE < size <= SKIP_LIMIT:
        body = read_exact(stream, size)
        try:
            request_id = json.loads(body).get("requestId") if body else None
        except (ValueError, UnicodeError, AttributeError):
            request_id = None
        raise TooLarge(size, request_id if isinstance(request_id, int) else None)
    if not 0 < size <= MAX_MESSAGE:
        raise ValueError("Native message exceeds the size limit.")
    body = read_exact(stream, size)
    if body is None:
        raise ValueError("Missing native message body.")
    return json.loads(body)


def write_message(stream, message):
    body = json.dumps(message, allow_nan=False).encode("utf-8")
    stream.write(struct.pack("<I", len(body)) + body)
    stream.flush()


# The browser executables a host started by each kind of browser looks for among its ancestors.
BROWSER_EXES = {"chromium": ("msedge.exe", "chrome.exe"), "firefox": ("firefox.exe",)}


def caller(argv):
    """Which extension started this host: "chromium" (Edge, Chrome: our extension's origin), "firefox" (our add-on's
    ID, app_ids.FIREFOX_ADDON_ID, as the launcher passes it on), else None. The browsers allow only the extension
    their registration names (allowed_origins, allowed_extensions); this is the host's own check."""
    if len(argv) < 2:
        return None
    if argv[1] == app_ids.FIREFOX_ADDON_ID:
        return "firefox"
    # UTF-8 as Chrome requires; the ANSI code page would misread non-ASCII text.
    manifest = json.loads((ROOT / "edge-extension" / "manifest.json").read_text(encoding="utf-8"))
    import base64
    import hashlib
    digest = hashlib.sha256(base64.b64decode(manifest["key"])).hexdigest()[:32]
    extension_id = "".join(chr(ord("a") + int(char, 16)) for char in digest)
    return "chromium" if argv[1] == f"chrome-extension://{extension_id}/" else None


def browser_process(kind="chromium"):
    """The browser process (BROWSER_EXES[kind]) this host was started by (through the launcher)."""
    if os.name != "nt":
        return None
    import ctypes as C
    from ctypes import wintypes as W

    class Entry(C.Structure):
        _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD),
                    ("th32DefaultHeapID", C.c_size_t), ("th32ModuleID", W.DWORD), ("cntThreads", W.DWORD),
                    ("th32ParentProcessID", W.DWORD), ("pcPriClassBase", C.c_long), ("dwFlags", W.DWORD),
                    ("szExeFile", C.c_wchar * 260)]
    k = C.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = W.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = [W.DWORD, W.DWORD]
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [W.HANDLE, C.POINTER(Entry)]
    k.CloseHandle.argtypes = [W.HANDLE]
    snapshot = k.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == W.HANDLE(-1).value:
        return None
    processes = {}
    try:
        entry = Entry(); entry.dwSize = C.sizeof(Entry)
        ok = k.Process32FirstW(snapshot, C.byref(entry))
        while ok:
            processes[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile.lower())
            ok = k.Process32NextW(snapshot, C.byref(entry))
    finally:
        k.CloseHandle(snapshot)
    pid = os.getpid()
    for _ in range(8):  # host <- launcher <- (cmd.exe) <- browser
        parent = processes.get(pid, (0, ""))[0]
        if parent not in processes or parent == pid:
            return None
        pid = parent
        if processes[pid][1] in BROWSER_EXES[kind]:
            return pid
    return None


# A player that took the request and did not answer in time: it is there (`busy`), so a status keeps the session
# (shared.js, sessionEnds) and the page asks again.
BUSY = {"ok": False, "busy": True,
        "error": "The desktop player is busy and did not respond. Try again in a moment."}


def player_command():
    """The browser player's command: the installed launcher (app_ids.BROWSER_EXE), or this checkout's pythonw."""
    if getattr(sys, "frozen", False):
        return [str(ROOT / app_ids.BROWSER_EXE), "--browser"]
    python = Path(sys.executable).with_name("pythonw.exe") if os.name == "nt" else Path(sys.executable)
    return [str(python), "-m", "luxacris", "--browser"]


# Firefox starts its native host in a Windows job object and ends the job when the connection closes (MDN, Native
# messaging): a process the host starts leaves the job only with CREATE_BREAKAWAY_FROM_JOB.
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def start_player(command, browser="chromium"):
    """Start the player on its own: no console and its own process group; from Firefox, also out of Firefox's job,
    or Firefox would end the player with each connection (the switch turned off, Firefox closed)."""
    options = dict(cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
    if os.name != "nt":
        return subprocess.Popen(command, start_new_session=True, **options)
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    if browser == "firefox":
        try:
            return subprocess.Popen(command, creationflags=flags | CREATE_BREAKAWAY_FROM_JOB, **options)
        except PermissionError:
            # A job that may not be left (one Firefox itself runs in): the player still starts, inside it, and
            # closes with Firefox's connection. Firefox shows a host's stderr in its Browser Console.
            print("Lux Acris: the desktop player could not leave Firefox's job; it closes when the connection does.",
                  file=sys.stderr, flush=True)
    return subprocess.Popen(command, creationflags=flags, **options)


def dispatch(raw, browser="chromium", owner=None):
    """A request of the extension answered: `browser` the kind that started this host (caller), `owner` its process
    (browser_process, worked out once for the host's life: main), None where it is no browser the host knows."""
    message = validate(raw)
    if message['action'] == 'watch':
        raise ValueError('Unsupported browser action.')
    if message['action'] == 'versions':
        return versions(message)        # the host's own answers: the player need not run
    if message['action'] == 'captionStyle':
        from .caption_style import reading
        values = reading()
        return {'ok': True, 'values': values} if values else {'ok': False}
    if message['action'] == 'dismiss':
        from .release_check import dismiss
        return {'ok': dismiss(message['value'])}    # Close on the page's notice: a player's Close, where it was kept
    if message["action"] == "open" and owner:
        message["browser"] = owner
    answer = relay(message, browser)
    if message['action'] == 'status':
        # What the player can do in this browser: lay its picture in the page where the browser that started this host
        # is one whose window it follows (attached_overlay.BROWSERS); the extension plays in a detached window where
        # not, saying why (shared.js, inPageOff). And New versions, read at each status (status_extras).
        answer = {**answer, 'inPage': owner is not None, **status_extras()}
    return answer


def status_extras():
    """What each status adds of New versions, read on this PC at each one: the player's version, which the
    extension compares with its own (shared.js, olderStep), and `release`, the notice the page shows while one is due
    (release_check.notice_due, the players' own rule: an Off, a Close in any player or an install ends it at the next
    status), in words without a version number, as the page is a document the site's scripts read."""
    from . import release_check as rc
    current = rc.running_version()
    found = rc.notice_due(current=current)
    return {'version': current,
            'release': dict(tag=found[0], page=found[1], text=rc.PAGE_NOTICE, tip=rc.DOWNLOAD_TIP) if found else None}


def versions(message):
    """New versions as the local player's Video ▸ New versions page says them (release_check), for the extension's menu,
    after its switch where the request sets it (one setting for both players; where this build cannot check, the
    switch stays off and the request changes nothing), with the player's version, which the menu compares with the
    extension's own. Read from this PC: nothing is asked online."""
    from . import release_check as rc
    from .settings_check import SWITCH_NOT_SAVED
    reason = rc.off_reason()
    kept = True
    if 'value' in message and not reason:
        kept = rc.set_enabled(message['value'])
    on = not reason and rc.enabled()
    current, state = rc.running_version(), rc.read_state()
    found = rc.newer(state, current) if on else None
    return {'ok': True, 'title': rc.TITLE, 'status': rc.status_line(state, current), 'switch': rc.SWITCH,
            'on': on, 'reason': reason, 'warning': '' if kept else SWITCH_NOT_SAVED, 'note': rc.NOTE,
            'download': found[1] if found else None, 'tip': rc.DOWNLOAD_TIP, 'version': current}


def relay(message, browser):
    """A checked request to the player, which an open starts where none runs."""
    from .browser_bridge import CLOSED, REFUSED, NoResponse, request
    from .local_pipes import PipeRefused
    try:
        answer = request(message)
    except PipeRefused:
        # Not this user's player: nothing was sent, and no player is started under a held name.
        return {"ok": False, "error": REFUSED}
    except NoResponse:
        # A running but momentarily busy player: starting a second instance
        # would only leave an orphan window that cannot own the bridge.
        return BUSY
    except ConnectionError:
        if message["action"] != "open" or "follow" in message:
            return dict(CLOSED)
    else:
        # An open the player took as it closed: it starts again, as for a player that is gone.
        if message["action"] != "open" or "follow" in message or answer != CLOSED:
            return answer
    start_player(player_command(), browser)
    delivered = False
    for _ in range(40):
        time.sleep(0.2)
        try:
            if delivered:
                # The open may have reached the player, which answered slowly: it is never sent again (that would
                # restart extraction, or replace another browser's hand-over of the video); its own hand-over in the
                # status confirms it (an open that names it: that one alone), else the status is asked again.
                # in the open's form: one that names the page its menu shows gets that form's reply
                state = request({"action": "status", **({"page": message["page"]} if "page" in message else {})},
                                timeout=200)
                if state.get("video") == message["video"] and message.get("playId") in (None, state.get("playId")):
                    return state
                continue
            return request(message, timeout=200)
        except PipeRefused:
            return {"ok": False, "error": REFUSED}
        except NoResponse:
            delivered = True
        except ConnectionError:
            pass
    # An open the player may have taken and not shown: Busy, which leaves it to the page's late answer (its status).
    return dict(BUSY) if delivered else {"ok": False, "error": "Could not start the desktop player. Open Lux Acris for the browser from the Start menu, or reinstall the players."}


def main():
    # The launcher passes the browser's word on who called: Edge's and Chrome's extension origin, Firefox's
    # add-on ID (caller).
    browser = caller(sys.argv)
    if browser is None:
        return 1
    owner = browser_process(browser)      # the same for every request: the host's ancestors do not change
    if os.name == "nt":
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication([])
    # Requests and playback changes share framed stdout. The reader thread belongs to one open;
    # release, another open or the player closing ends its socket. Browser EOF ends the host.
    from .browser_bridge import watch_playback
    writing = threading.Lock()
    watches = set()

    def send(message):
        with writing:
            write_message(sys.stdout.buffer, message)

    def follow(play_id):
        try:
            watch_playback(play_id, lambda event: send({'playback': event}))
        except (ValueError, OSError):
            pass  # a later status can reconnect to the same playback
        finally:
            watches.discard(play_id)

    while True:
        try:
            raw = read_message(sys.stdin.buffer)
            if raw is None:
                return 0
        except TooLarge as exc:
            send({"ok": False, "error": str(exc), "requestId": exc.request_id})
            continue
        except (ValueError, UnicodeError):
            return 1
        try:
            response = dispatch(raw, browser, owner)
        except (ValueError, TypeError, OSError) as exc:
            response = {"ok": False, "error": str(exc)}
        response["requestId"] = raw.get("requestId") if isinstance(raw, dict) else None
        send(response)
        play_id = response.get('playId')
        if play_id and response.get('ok') and play_id not in watches:
            requested = raw.get('watchPlay')
            if requested == play_id or (raw.get('action') == 'open' and requested is True):
                watches.add(play_id)
                threading.Thread(target=follow, args=(play_id,), daemon=True).start()


if __name__ == "__main__":
    sys.exit(main())
