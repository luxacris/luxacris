# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Current-user local IPC server between the native host and the Qt player."""
import json
import os
import random
import time

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .browser_protocol import MAX_MESSAGE, SERVER_NAME, validate, youtube_id
from . import local_pipes, preset_menu
from .player_ui import YOUTUBE_ACTIONS, key_bindings, menu_pages

# New capabilities are additive keys (an extension tests for them), never a new number: an
# extension refuses a host whose protocol differs (background.js), so a bump would lock out every
# installed extension. The status also carries 'menu' (the Post-processing pages).
PROTOCOL = 7

# The player's message when it cannot serve the browser (local_pipes.holder's answers): a Note for
# 'own' (a normal state), a Warning for the others (app.main).
BRIDGE_HELD_BY = {'own': ('Another window of this player has the browser connection, '
                          'so videos from the browser play there'),
                  'other': 'Another program holds the browser connection, so the browser cannot reach this player',
                  'unknown': 'The browser connection is in use, so the browser cannot reach this player'}
# ... and when Windows refused to make it (what Windows said goes to the Playback log).
NOT_MADE = 'The browser connection could not be made, so the browser cannot reach this player'
# The reply to a request the player failed on (the traceback goes to the Playback log).
FAILED = 'The desktop player could not do that (see its Playback log).'
# What the extension shows when the host reached a pipe that is not this user's player.
REFUSED = ("Another program holds the desktop player's connection, so nothing was sent to it. "
           "Restart the PC if this stays.")
# The reply once the player is closed (the host's, with nothing listening) or closing (closing()).
CLOSED = {"ok": False, "error": "The desktop player is closed. Turn on the switch to start it again."}
# How long closing() waits, for all the pages it answers together, for each to read the answer and hang up
# (at once when it does; each answer is also given up to 200 ms to leave): a page still writing its request when
# its connection closes can lose the answer, and says the player did not respond.
CLOSED_READ_MS = 1000


class BrowserWatch:
    """The wait for a browser process to exit, and its cancel event. The waiting thread closes both handles when
    the wait ends; cancel() signals the event only while it is open, never a handle value Windows may have given
    to another object since (the browser exited and the thread closed it before the GUI thread cancelled)."""

    def __init__(self, kernel, process, event):
        import threading
        self.kernel, self.process, self.event = kernel, process, event
        self.lock, self.open = threading.Lock(), True

    def wait(self):
        """Wait for the process or the cancel; True when the process exited."""
        import ctypes as C
        handles = (C.c_void_p * 2)(self.process, self.event)
        try:
            return self.kernel.WaitForMultipleObjects(2, handles, False, 0xFFFFFFFF) == 0
        finally:
            with self.lock:
                self.open = False
                self.kernel.CloseHandle(self.process)
                self.kernel.CloseHandle(self.event)

    def cancel(self):
        """Wake the waiting thread; False when the wait has already ended (nothing signalled)."""
        with self.lock:
            if self.open:
                self.kernel.SetEvent(self.event)
            return self.open


class BrowserBridge(QObject):
    browser_gone = Signal(int)

    def __init__(self, window, name=SERVER_NAME):
        super().__init__(window)
        self.window = window
        self.browser_pid = self._browser_cancel = None
        self.browser_gone.connect(self.browser_exited)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._accept)
        self.clients = {}
        self._closing = False                # closing() runs: a request read meanwhile hears CLOSED from it
        self.reservation = None
        self.refusal = self._listen(name)    # why this player does not serve the browser ('' when it does)
        self.listening = not self.refusal
        window.backend.error.connect(self._error)
        self.last_error = ""
        self.signin_error = None
        self.pending_open = None
        self.opening = None
        # Random start: a restarted player must not reuse a revision number an
        # extension still holds for the previous process's metadata.
        self.meta_revision = random.randrange(1, 2 ** 30)
        self._meta = None
        # The same for the menu pages and keys (status keys 'menu' and 'keys'): their own
        # revision, so a status that has not changed them leaves them out.
        self.menu_revision = random.randrange(1, 2 ** 30)
        self._menu = None
        from .attached_overlay import AttachedOverlay
        self.overlay = AttachedOverlay(window)
        window.attached_overlay = self.overlay
        window.backend.ready.connect(self._ready)
        window.backend.event.connect(self._event)
        self.buffering = False      # mpv waits for the network (paused-for-cache): the page clock stops
        # (target, time.monotonic(), playback restarted) of the last page seek, until mpv reports it.
        self.seeking = None

    SEEK_HOLD_S = 5

    def _listen(self, name):
        """Serve `name`, holding the pipe's first instance, this user's alone (local_pipes):
        while any other process holds the name, nothing is served. '' or why not."""
        try:
            reservation = local_pipes.reserve(name)
        except OSError as exc:
            self._journal(f'browser connection not made: {exc.strerror or exc}')
            return NOT_MADE
        if reservation is None:
            return BRIDGE_HELD_BY[local_pipes.holder(name)]
        if not self.server.listen(name):
            reservation.close()
            self._journal('browser connection not made: ' + self.server.errorString())
            return NOT_MADE
        self.reservation = reservation
        return ''

    def _event(self, event):
        name = event.get("event")
        if name == "property-change" and event.get("name") == "paused-for-cache":
            self.buffering = bool(event.get("data"))
        elif name in ("start-file", "end-file"):
            self.buffering, self.seeking = False, None
        elif name == "playback-restart" and self.seeking:
            self.seeking = (*self.seeking[:2], True)
        if event.get("event") == "file-loaded":
            self.opening = None
        if event.get("event") == "end-file" and event.get("reason") == "error":
            self.last_error = self.window.backend.failure_message(event.get("file_error", "unknown error"))

    def _error(self, message):
        self.last_error = message[-1000:]
        self._journal("playback error, returned to the browser: " + message.splitlines()[0][:300] if message else "")

    def _journal(self, text):
        from .player_log import scrub
        journal = getattr(self.window, "journal", None)
        if journal is not None and text:
            journal.info(scrub(text))

    def _ready(self):
        if self.pending_open:
            message, self.pending_open = self.pending_open, None
            self._open(message)

    def _accept(self):
        while self.server.hasPendingConnections():
            client = self.server.nextPendingConnection()
            self.clients[client] = bytearray()
            client.readyRead.connect(lambda c=client: self._read(c))
            client.disconnected.connect(lambda c=client: self._remove(c))

    def _remove(self, client):
        self.clients.pop(client, None)
        client.deleteLater()

    def _read(self, client):
        data = self.clients.get(client)
        if data is None or self._closing:    # answered, or closing() answers it: not handled any more
            return
        data.extend(bytes(client.readAll()))
        if len(data) > MAX_MESSAGE:
            client.abort()
            return
        if b"\n" not in data:
            return
        line, _, _tail = data.partition(b"\n")
        data.clear()
        try:
            response = self.handle(json.loads(line))
        except (ValueError, TypeError, KeyError, OSError) as exc:
            # OSError: Windows refused an overlay style/placement change. Always
            # answer, or the host waits for its timeout with no explanation.
            response = {"ok": False, "error": str(exc)}
        except Exception as exc:  # a fault in the player: answered, and the traceback journalled
            import traceback
            self._journal("browser request failed: " + "".join(traceback.format_exception(exc))[-2000:])
            response = {"ok": False, "error": FAILED}
        client.write((json.dumps(response, allow_nan=False) + "\n").encode())
        client.flush()
        self.clients.pop(client, None)   # answered: closing() answers only the others
        client.disconnectFromServer()

    HEAVY = ("storyboard", "chapters", "subtitleMenu")

    MENU = ("menu", "keys")

    def _source_video(self):
        try:
            return youtube_id(self.window.source)
        except ValueError:
            return None

    def _playback_state(self):
        """Current playback and settings, including the requested timeline while a video opens."""
        w = self.window
        state = {"ok": True, "protocol": PROTOCOL, "video": self._source_video(), "loaded": w.loaded, "loading": w.loading or bool(self.pending_open),
                "position": w.position, "duration": w.duration, "paused": w.paused,
                "speed": w.speed.value(), "error": self.last_error or self.overlay.error,
                "mode": self.overlay.mode, "overlayVisible": self.overlay.visible,
                "picture": w.picture_state(), "pictureSummary": w.picture_summary(),
                "subtitleDelay": w.subtitle_delay(),
                # The I overlay (Playback info) on the player's picture; the extension shows
                # its button only for a host that sends this.
                "info": w.info_visible,
                "compare": w.compare.isChecked(), "fullscreen": w.isFullScreen(),
                "quality": w.quality.currentData(), "qualities": w.quality_choices(),
                "videoHeight": w.playing_height(), "signedIn": w.signin_file is not None,
                "signinError": self.signin_error,
                "subtitle": w.subtitles.currentData(),
                "volume": w.volume.value(), "muted": w.mute.isChecked(),
                "ready": w.backend.connected,
                # The last automatic mpv restart (a display-driver reset or an mpv crash): the page
                # shows a new id once. Additive; older extensions ignore it.
                "notice": ({"id": w.renderer_notice[0], "text": w.renderer_notice[1]}
                           if w.renderer_notice else None),
                # Settings that are not being saved: the window's Warning ('' while they are), which the
                # page's note shows. Additive, as above: an older extension's page ignores it.
                "settingsWarning": w.settings_unsaved}
        if self.opening and state["loading"]:
            # mpv emits old/empty time-pos values while replacing a stream.
            # A return during extraction must use the requested new timeline.
            state.update(video=self.opening["video"], position=self.opening["position"],
                         duration=0, paused=self.opening["paused"], speed=self.opening["speed"])
        if self.overlay.recovery_paused is not None:
            state['paused'] = self.overlay.recovery_paused
        state["buffering"] = self.buffering and not state["loading"]
        state["seeking"] = False
        if self.seeking:
            # mpv reports the old position until an exact seek has rendered its frame (hundreds of
            # ms with heavy shaders); a status meanwhile would snap the page clock back. Hold the
            # target until mpv has restarted playback near it.
            target, since, restarted = self.seeking
            if (restarted and abs(w.position - target) < 3) or time.monotonic() - since > self.SEEK_HOLD_S:
                self.seeking = None
            else:
                # The target stands still in the page (LuxAcris.livePosition) until mpv is there.
                state["position"], state["seeking"] = target, True
        return state

    def state(self, known_revision=None, known_menu=None):
        """Full player status, omitting metadata and menu pages the caller already holds."""
        w = self.window
        state = self._playback_state()
        state.update(storyboard=None, chapters=[], subtitleMenu={**w.subtitle_menu(), "more": []})
        # The app replaces (never mutates) these objects when metadata changes,
        # so identity is a cheap change test. Holding the references keeps
        # their ids from being reused by later objects.
        signature = (state["video"], w.subtitle_menu(), w.storyboard, w.chapters)
        if (self._meta is None or signature[0] != self._meta[0]
                or any(a is not b for a, b in zip(signature[1:], self._meta[1:]))):
            self._meta = signature
            self.meta_revision = (self.meta_revision + 1) % 2 ** 31
        state["metaRevision"] = self.meta_revision
        # The Post-processing, Subtitle delay and HDR output pages as the gear menus render
        # them (player_ui.menu_pages; an older extension ignores them and builds its own), and
        # the player's keys (player_ui.KEY_TABLE as the window binds them: the in-page keyboard
        # reads them, the 'key' action runs those the page forwards).
        menu = {"menu": menu_pages(w), "keys": key_bindings(YOUTUBE_ACTIONS, w.SHORTCUT_KEYS)}
        menu_text = json.dumps(menu, allow_nan=False)
        if menu_text != self._menu:
            self._menu = menu_text
            self.menu_revision = (self.menu_revision + 1) % 2 ** 31
        held_menu = known_menu == self.menu_revision
        if held_menu:
            state["menuRevision"] = self.menu_revision
        if known_revision == self.meta_revision:
            for key in self.HEAVY:
                del state[key]
            # Whole or not at all, within the 64 KiB reply (left out, it comes with a later status).
            if not held_menu and (len(json.dumps(state, allow_nan=False).encode()) + len(menu_text.encode()) + 32
                                  <= MAX_MESSAGE - 512):
                state.update(menu, menuRevision=self.menu_revision)
            return state
        # Everything shares the 64 KiB response; an oversized reply makes the
        # host fail the request and the extension abandon playback. Add the
        # optional lists in priority order, each only as far as it fits.
        remaining = MAX_MESSAGE - 512 - len(json.dumps(state, allow_nan=False).encode())

        def fit(items, target):
            nonlocal remaining
            for item in items:
                size = len(json.dumps(item).encode()) + 2
                if size > remaining:
                    break
                target.append(item)
                remaining -= size

        fit(w.subtitle_menu()["more"], state["subtitleMenu"]["more"])
        if w.storyboard:
            size = len(json.dumps(w.storyboard).encode())
            if size <= remaining:
                state["storyboard"] = w.storyboard
                remaining -= size
        fit(w.chapters, state["chapters"])
        # The menu and keys last, whole or not at all: the metadata goes out once per change and
        # keeps the room it had before the menu grew. Left out (with its menuRevision), the menu
        # comes with the next status, which no longer carries the metadata the extension holds.
        if not held_menu and len(menu_text.encode()) + 32 <= remaining:
            state.update(menu, menuRevision=self.menu_revision)
        return state

    def overlay_state(self):
        """Compact reply for the ~5 Hz geometry heartbeat; the page ignores it
        except for errors, so the full status (up to 64 KiB) is not rebuilt."""
        video = self._source_video()
        if self.opening and (self.window.loading or self.pending_open):
            video = self.opening["video"]
        return {"ok": True, "protocol": PROTOCOL, "video": video, "mode": self.overlay.mode,
                "overlayVisible": self.overlay.visible, "error": self.last_error or self.overlay.error}

    def handle(self, raw):
        message = validate(raw)
        action = message["action"]
        page = None
        if action == "open":
            if self.window.backend.failed and not self.window.revive():
                # No ready() will follow; a pending open would load forever.
                if self.window.stopped_after_loss:
                    raise ValueError(self.window.stopped_message())
                raise ValueError(self.last_error or "The video renderer is not running. Restart the desktop player.")
            self.window.account_language = message['language']
            if message['mode'] == 'attached':
                self.overlay.attach()
                self.overlay.reset()
            else:
                self.overlay.detach()
                if not self.window.isVisible():
                    self.window.show()  # A browser-launched player starts hidden.
            self.watch_browser(message.get("browser"))
            # This log records the handoff without the address or video id.
            self._journal(f"browser open at {message['position']:.1f} s, "
                          f"{message['mode']}, {'paused' if message['paused'] else 'playing'}")
            self.last_error = ""
            self.signin_error = self.window.set_signin(message.pop("cookies"))
            self.window.initial_source = ""
            message["position"], message["viewing"] = self.window.youtube_resume.choose(
                message["url"], message["position"], message["history"])
            self.opening = message
            self.window.forget_resume()
            self._sound(message)
            # During a renderer restart the old mpv may still be connected, but it is about to be
            # replaced: the open waits for the new one's ready(), like a first start.
            if not self.window.backend.connected or self.window.restart_pending:
                self.pending_open = message
                self.window.source = message["url"]
                self.window.position = message["position"]
                self.window.duration = 0
                self.window.paused = message["paused"]
                self.window.speed.setValue(message["speed"])
            else:
                self._open(message)
        elif action == "release":
            if message["video"] != self.overlay_state()["video"]:
                raise ValueError("This browser video is no longer playing in the desktop player.")
            if self.pending_open:
                self.signin_error = self.window.set_signin(None)
            state = self.state()
            if self.window.browser_refresh.held and not state["loading"]:
                state["paused"] = False     # only paused for the TV to switch
            self._journal(f"browser release at {state['position']:.1f} s")
            self.pending_open = None
            self.opening = None
            self.window.youtube_resume.stop()
            self.window.park()
            self.overlay.detach(False)
            self.window.settings_menu.hide()
            self.window.controls.hide()
            self.window.hide()
            if state["loading"]:
                self.window.backend.command("stop")
                self.window.loading = False
                self.window.loaded = False
            else:
                self.window.backend.set("pause", True)
            # Return the original pause state, before silencing native playback.
            return state
        elif action in ('overlay', 'mode'):
            if message['video'] != self.overlay_state()['video']:
                raise ValueError('This browser video is no longer playing in the desktop player.')
            if action == 'overlay':
                self.overlay.update(message['value'])
                return self.overlay_state()
            elif message['value'] == 'attached':
                self.overlay.attach()
            else:
                self.overlay.detach()
        elif action == "signin":
            if message["value"] is not None and message["video"] != self._source_video():
                raise ValueError("This browser video is no longer playing in the desktop player.")
            self.signin_error = self.window.set_signin(message["value"], reload=not self.pending_open)
        elif action != "status":
            if message["video"] != self.overlay_state()["video"]:
                raise ValueError("This browser video is no longer playing in the desktop player.")
            if self.pending_open or not self.window.loaded:
                state = self._playback_state()
                reply = {"ok": False, "loading": not bool(state["error"]),
                         "error": state["error"] or "Playback is not ready yet. Try again when the video opens."}
                # Only this setting needs to be restored in the page.
                setting = {"pause": "paused", "seek": "position", "mute": "muted"}.get(action, action)
                if setting in state:
                    reply[setting] = state[setting]
                return reply
            if action == "pause":
                if message["value"]:
                    self.window.request_pause()
                else:
                    self.window.browser_refresh.before_unpause()
                    self.window.unpause()
            elif action == "seek":
                self.window.seek_to(message["value"])
                self.seeking = (message["value"], time.monotonic(), False)
            elif action == "speed":
                self.window.speed.setValue(message["value"])
            elif action == "compare":
                if self.window.compare.isChecked() != message["value"]:
                    self.window.compare.click()
            elif action == "fullscreen":
                if self.overlay.mode == 'attached':
                    raise ValueError('Use YouTube fullscreen in attached mode.')
                if self.window.isFullScreen() != message["value"]:
                    self.window.toggle_fullscreen()
            elif action == "picture":
                self.window.set_picture(message["value"])
            elif action == "display":
                self.window.set_display_setup(**message["value"])
            elif action == "preset":
                # a presets page's command; the reply carries the page shown after it (fetched, not in 'menu')
                self.window.presets.command(message["value"]["change"])
                page = message["value"]["page"]
            elif action == "page":
                page = message["value"]
            elif action == "key":
                if message["value"] == "start_over":     # the page clock waits for the frame at 0
                    self.seeking = (0.0, time.monotonic(), False)
                self.window.key_callback(message["value"], None)()
            elif action in ("quality", "subtitle"):
                w = self.window
                combo = {"quality": w.quality, "subtitle": w.subtitles}[action]
                index = combo.findData(message["value"])
                if index < 0:
                    raise ValueError("That setting is no longer available.")
                combo.setCurrentIndex(index)
            elif action == "volume":
                self.window.volume.setValue(round(message["value"]))
            elif action == "subtitleDelay":
                self.window.set_subtitle_delay(message["value"])
            elif action == "info":
                self.window.set_info(message["value"])
            elif action == "mute":
                self.window.mute.setChecked(message["value"])
                self.window.backend.set("mute", message["value"])
        reply = self.state(message.get("metaRevision"), message.get("menuRevision"))
        if page is not None:
            # the presets pages are fetched when shown (preset_menu): they stay out of the status's menu
            self.window.presets.sync()
            reply["pages"] = {page: preset_menu.page_model(self.window.presets, page)}
            if not self.fits(reply) and "menu" in reply:
                for key in (*self.MENU, "menuRevision"):    # the menu comes with a later status
                    reply.pop(key, None)
            if not self.fits(reply):
                raise ValueError("This presets page is too large to show here.")
        return reply

    @staticmethod
    def fits(reply):
        """True when `reply` fits the 64 KiB a reply may take (with room for the host's request id)."""
        return len(json.dumps(reply, allow_nan=False).encode()) + 64 <= MAX_MESSAGE

    def _sound(self, message):
        """The page's volume and mute, when the handoff carries them. An mpv still starting gets
        both when it is ready (the slider's volume, the mute button's state)."""
        w = self.window
        if "volume" in message:
            w.volume.setValue(round(message["volume"]))
        if "muted" in message:
            w.mute.setChecked(message["muted"])
            w.backend.set("mute", message["muted"])

    def _open(self, message):
        w = self.window
        w.url.setText(message["url"])
        w.speed.setValue(message["speed"])
        w.open_source(start_position=message["position"], start_paused=message["paused"], viewing=message["viewing"])
        if self.overlay.mode == 'attached':
            return
        if w.isMinimized():
            w.showNormal()
        # Keep browser focus and the user's chosen player screen/fullscreen mode.
        w.show()

    def watch_browser(self, pid):
        """Wait (without polling) for the owning browser process to exit."""
        if not pid or pid == self.browser_pid or os.name != "nt":
            return
        import ctypes as C
        import threading
        k = C.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = k.CreateEventW.restype = C.c_void_p
        k.OpenProcess.argtypes = [C.c_ulong, C.c_int, C.c_ulong]
        k.CreateEventW.argtypes = [C.c_void_p, C.c_int, C.c_int, C.c_void_p]
        k.WaitForMultipleObjects.argtypes = [C.c_ulong, C.c_void_p, C.c_int, C.c_ulong]
        k.SetEvent.argtypes = k.CloseHandle.argtypes = [C.c_void_p]
        process = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not process:
            return
        self._unwatch_browser()
        watch = BrowserWatch(k, process, k.CreateEventW(None, True, False, None))
        self.browser_pid, self._browser_cancel = pid, watch

        def wait():
            # (QWinEventNotifier's binding rejects HANDLE values.)
            if watch.wait():
                self.browser_gone.emit(pid)  # queued to the GUI thread
        threading.Thread(target=wait, name="luxacris-browser-watch", daemon=True).start()

    def _unwatch_browser(self):
        if self._browser_cancel:
            self._browser_cancel.cancel()
        self._browser_cancel = self.browser_pid = None

    def browser_exited(self, pid):
        if pid != self.browser_pid:
            return  # a browser replaced by a later handoff
        self._unwatch_browser()
        self._journal(f"browser exited (pid {pid})")
        # Attached or released playback has nothing left to show without its
        # browser; a visible separate window keeps playing until the user closes it.
        if self.overlay.mode == "attached" or not self.window.isVisible():
            self.window.close()

    def closing(self):
        """The player closes (its window's closeEvent, once the settings are written, before mpv's
        quit): a request taken and not answered yet gets CLOSED, and the connection closes now, so
        the page hears "closed" from here on, never "busy" while the player quits. A connection
        made while the close ran (the event loop stops for it, so it was not taken yet) is taken
        first and answered too, and so is one made while closing() waits; a request read meanwhile is
        not handled. The answered pages are given what is left of CLOSED_READ_MS from the start to read
        the answer and hang up before their connections close (each answer also up to 200 ms to
        leave): a page still writing its request when its connection closes can lose the answer (the
        pipe writes in the event loop, which stops here). Once that time is up, the pages that
        connected meanwhile are answered without a wait, and close() cuts any later one."""
        self._closing = True
        reply = (json.dumps(CLOSED) + "\n").encode()
        deadline = time.monotonic() + CLOSED_READ_MS / 1000
        last = False
        while True:
            while self.server.waitForNewConnection(0)[0]:   # each one emits newConnection: _accept takes it
                pass
            if not self.clients:
                break
            for client in list(self.clients):
                self.clients.pop(client, None)
                client.write(reply)
                client.flush()
                client.waitForBytesWritten(200)
                left = int((deadline - time.monotonic()) * 1000)
                if left > 0 and client.state() == QLocalSocket.LocalSocketState.ConnectedState:
                    client.waitForDisconnected(left)
                client.disconnectFromServer()
            if last:
                break
            last = time.monotonic() >= deadline     # once more, then: the pages that came during the waits
        self.close()

    def close(self):
        self._unwatch_browser()
        self.overlay.close()
        for client in list(self.clients):
            client.abort()
        self.server.close()
        if self.reservation is not None:
            self.reservation.close()
            self.reservation = None


class NoResponse(ConnectionError):
    """The player accepted the request but did not answer in time. It may still
    act on it, so the caller must neither resend it blindly nor start another player."""


def request(message, name=SERVER_NAME, timeout=2000):
    """Synchronous client, used only by the separate host/startup process.

    `timeout` bounds connecting; a freshly started player's first event-loop
    turns can take longer than a short connect probe, so replies get >= 2 s.
    Nothing is written to a pipe that is not this user's own player in this
    session (it may carry the browser sign-in): local_pipes.PipeRefused."""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(timeout):
        raise ConnectionError("The desktop player is not running.")
    local_pipes.check_server(socket)
    reply_timeout = max(timeout, 2000)
    socket.write((json.dumps(message, allow_nan=False) + "\n").encode())
    socket.waitForBytesWritten(reply_timeout)
    data = bytearray()
    while b"\n" not in data:
        if not socket.bytesAvailable() and not socket.waitForReadyRead(reply_timeout):
            socket.abort()
            raise NoResponse("The desktop player did not respond.")
        data.extend(bytes(socket.readAll()))
        if len(data) > MAX_MESSAGE:
            raise ValueError("Player response is too large.")
    socket.abort()
    return json.loads(data.split(b"\n", 1)[0])
