# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Current-user local IPC server between the native host and the Qt player."""
import json
import os
import random
import time
import uuid

from PySide6.QtCore import QEventLoop, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .browser_protocol import MAX_MESSAGE, SERVER_NAME, validate, youtube_id
from . import local_pipes, local_shell, local_volume, preset_menu, subtitle_size, youtube_audio
from .local_instance import allow_foreground
from .player_ui import LATER_PAGES, PAGE_ACTIONS, key_bindings, menu_pages, menu_rows, view_of

# New capabilities are additive keys (an extension tests for them), never a new number: an
# extension refuses a host whose protocol differs (background.js), so a bump would lock out every
# installed extension. So are the request's: a request that names the page its menu shows ('page')
# gets that page, every page's revision and the rows that lead to the pages; one that names none
# (an older extension's) gets every page but the presets' in 'menu' (state).
PROTOCOL = 7

END_NOTES = {
    'early': 'Playback stopped before the end of the video.',
    'live': 'The live stream has stopped.',
    'unknown': 'The player could not confirm the end of this video.',
}
# The page's lines (edge-extension/shared.js, FOLLOW_NOTES), shown in the detached window too.
FOLLOW_NOTES = {
    'ad': 'YouTube is playing an ad in the browser.',
    'unavailable': 'YouTube cannot play the video in the browser.',
    'blocked': 'Open the YouTube tab or turn off the switch to continue.',
    'prompt': 'YouTube is waiting for you in the browser.',
}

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
# The reply to a page whose hand-over the window's own open ended: its session ends (LuxAcris.sessionEnds) and its
# video stays as it is in the page (released: nothing of the window's playback is its to take back).
OPENED_HERE = {"ok": False, "released": True,
               "error": "Another video was opened in the desktop player. Turn on the switch to play this one there."}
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

    @staticmethod
    def start(pid, exited):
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
        watch = BrowserWatch(k, process, k.CreateEventW(None, True, False, None))

        def wait():
            # (QWinEventNotifier's binding rejects HANDLE values.)
            if watch.wait():
                exited(pid)  # queued to the GUI thread
        threading.Thread(target=wait, name="luxacris-browser-watch", daemon=True).start()
        return watch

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
    host_gone = Signal(int)

    def __init__(self, window, name=SERVER_NAME):
        super().__init__(window)
        self.window = window
        self.browser_pid = self._browser_cancel = None
        self.browser_gone.connect(self.browser_exited)
        self.host_pid = self.host_watch = None
        self.host_hold = False
        self.host_gone.connect(self.host_exited)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._accept)
        self.clients = {}
        self.play_id = self.page_video = self.watcher = self.last_end = None
        self.ended_play = None          # the hand-over the window's own open ended last (window_opens)
        # Whether YouTube plays a video after the finished one, as the page's statuses say (None: not known yet), and
        # whether this playback's page says it (its open's upNext): youtube_follows
        self.up_next = None
        self.tells_next = False
        self.transport = None
        self.transport_state = None
        self.track_buttons = None  # a connected tab owns the controls until it hands them over
        self.media_filter = None
        self.media_presses = {}
        self.media_failed = False
        self._closing = False                # closing() runs: a request read meanwhile hears CLOSED from it
        self.reservation = None
        self.refusal = self._listen(name)    # why this player does not serve the browser ('' when it does)
        self.listening = not self.refusal
        window.backend.error.connect(self._error)
        self.last_error = ""
        self.signin_error = None
        # Whose browser sign-in the player holds (its file, or its failed write): the signer the extension sent with
        # it (one per browser profile and kind of window; None from an older extension: anyone's). _sign sets both.
        self.signer = None
        self.pending_open = None
        self.opening = None
        # What orders the caption size set in YouTube's caption options against the player's own (take_youtube_size),
        # kept in the player's settings: when its size was last set (ms; by the viewer here, or taken from YouTube:
        # when YouTube saved it; 0 before any).
        self.size_chosen = subtitle_size.size_chosen(window.settings)
        window.subtitle_size_chosen.connect(self._size_chosen_here)
        # Random start: a restarted player must not reuse a revision number an
        # extension still holds for the previous process's metadata.
        self.meta_revision = random.randrange(1, 2 ** 30)
        self._meta = None
        # The same for an older extension's menu pages and keys (status keys 'menu' and 'keys'):
        # their own revision, so a status that has not changed them leaves them out.
        self.menu_revision = random.randrange(1, 2 ** 30)
        self._menu = None
        # The revisions of the in-page menu's pages (status key 'pageRevisions', a sent page's
        # 'revision'): one counter, started at random as meta_revision, advanced for a page whose
        # model differs from the one built before. A revision never names two models in this
        # process, and a copy from another process has another number.
        self.page_revision = random.randrange(1, 2 ** 30)
        self._built = {}        # page -> (its model as JSON, its revision)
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
        if name == 'property-change' and event.get('name') == 'pause' and event.get('data') is False:
            self.host_hold = False
        if name == 'start-file':
            self._drop_transport()
        if name in ('start-file', 'file-loaded', 'end-file') or (
                name == 'property-change' and event.get('name') in ('force-media-title', 'metadata/by-key/title', 'pause', 'eof-reached')):
            self._sync_transport()
        if event.get("event") == "file-loaded":
            self.opening = None
        if event.get("event") == "end-file" and event.get("reason") == "error":
            reason = event.get("file_error", "unknown error")
            self.last_error = self.window.backend.failure_message(reason)
            journal = self.window.journal
            if journal.private_video:
                from .backend import BOT_CHECK
                from .ytdlp import failure
                cause = failure(self.window.backend.failure_log())
                kind = cause[0].replace('_', ' ') if cause and cause[0] != 'other' else reason
                if self.last_error == BOT_CHECK:
                    kind = "sign-in/bot check"
                elif kind == "removed":
                    kind = "video unavailable"
                summary = f"YouTube video <hidden> could not open ({kind})"
                journal.event(summary)
                self.window.log_window.add(summary)

        if name in ('file-loaded', 'start-file', 'end-file', 'playback-restart') or (
                name == 'property-change' and event.get('name') in ('eof-reached', 'time-pos', 'duration', 'storyboard')):
            if self.watcher and (self.last_end or self.window.display.at_end):
                self._send_end()

    def _media_title(self):
        return self.window.journal.text(self.window.source_title(), 'Private video')

    def _owns_transport(self):
        w = self.window
        return (w.loaded and not w.loading and not w._parked and not w._closing and not self._closing
                and not w.backend.failed and not self.pending_open
                and (not self.play_id or self.page_video != self._source_video() or self.track_buttons is not None))

    def _drop_transport(self):
        if self.transport is not None:
            self.transport.buttonPressed.disconnect(self._media_button)
            self.transport.close()
            self.transport = self.transport_state = None
            self.media_presses.clear()

    def _media_paused(self):
        return self.host_hold or self.window.viewer_paused or self.window.display.at_end

    def _sync_transport(self):
        if not self._owns_transport():
            self._drop_transport()
            self.media_failed = False
            return
        if not local_shell.media_controls_enabled() or self.media_failed:
            return
        w = self.window
        title = self._media_title()
        if self.watcher and self.page_video == self._source_video():
            buttons = self.track_buttons or ()      # the page's, which plays what comes next there
        else:       # the window's own page playlist's (player_next)
            buttons = tuple(name for name, step in (('previous', -1), ('next', 1)) if w._neighbor(step) is not None)
        status = 'paused' if self._media_paused() else 'playing'
        state = (title, status, 'previous' in buttons, 'next' in buttons)
        if state == self.transport_state:
            return
        try:
            if self.transport is None:
                self.transport = local_shell.open_media_controls(int(w.winId()))
                if self.transport is None:
                    self.media_failed = True
                    return
                self.transport.buttonPressed.connect(self._media_button)
            self.transport.set_title(title)
            self.transport.set_buttons(*state[2:])
            self.transport.set_status(status)
            if self.transport_state is None:
                self.transport.set_enabled(True)
                if self.media_filter is None:
                    from PySide6.QtWidgets import QApplication
                    self.media_filter = local_shell.MediaKeyFilter(self)
                    QApplication.instance().installEventFilter(self.media_filter)
            self.transport_state = state
        except OSError as exc:
            self._drop_transport()
            local_shell.log.warning('media controls: %s', exc)

    def qt_media_key(self, kind, event):
        from PySide6.QtWidgets import QApplication
        w = self.window
        if not self.transport or QApplication.activeWindow() not in (w, w.controls, w.settings_menu):
            return False
        button = next((name for name, value in local_shell.BUTTON_KEYS.items() if value == event.key()), None)
        self._media_button(button or ('play' if self._media_paused() else 'pause'), 'qt')
        return True

    def _media_button(self, button, source='smtc'):
        key = local_shell.BUTTON_KEYS.get(button)
        if not self.transport or not self._owns_transport() or key is None:
            return
        if local_shell.duplicate_media_key(self.media_presses, local_shell.KEY_KINDS[key], source):
            return
        if button == 'play':
            self._play()
        elif button == 'pause':
            self.window.request_pause()
        elif button in ('next', 'previous'):
            self.window.play_neighbor(1 if button == 'next' else -1)   # the window's playlist, or the page's

    def page_track(self, button):
        """Next or Previous ('next', 'previous') of the YouTube page that owns the video playing, which plays what
        comes next there (PlayerWindow.play_neighbor): told to it, True; False when no page owns it, or it has none."""
        if self.watcher and self.page_video == self._source_video() and button in (self.track_buttons or ()):
            self._notify_page({'track': button})
            return True
        return False

    def neighbors_changed(self):
        """The window's Next and Previous changed (its page playlist, Shuffle, Repeat): the media flyout follows."""
        self._sync_transport()

    def window_opens(self):
        """The window opens something of its own (an address, a file): the hand-over ends, the open on its way, the
        page's watch, its play and the video it named, so nothing the tab sends reaches what the window opened
        (_handed_over); a private window's hand-over takes its sign-in with it, an ordinary one's stays until the
        viewer turns it off or the player closes (PRIVACY.md)."""
        if self.window.journal.private_video:      # (the hand-over's protection, before the open chooses its own)
            self._sign(None)
        self.ended_play = self.play_id or self.ended_play
        self.opening = self.pending_open = None
        self._end_watch()

    def _handed_over(self, message):
        """A tab's command reaches only the playback it handed over, playing or opening here (page_video, which its
        open records and the window's own open ends), never what the window opened itself; one that names its
        hand-over (playId: a release, a sign-in) only that one, never another browser's of the same video."""
        if (self.page_video is None or message['video'] != self.page_video
                or message.get('playId', self.play_id) != self.play_id):
            raise ValueError("This browser video is no longer playing in the desktop player.")

    def _sign(self, cookies, signer=None, reload=False):
        """Use the browser sign-in `cookies` that `signer` gave (None: end the one held), the file and whose it is
        together; `reload` as set_signin."""
        self.signin_error = self.window.set_signin(cookies, reload=reload)
        self.signer = signer

    def _signs(self, signer):
        """Whether the sign-in held is `signer`'s: an older extension's (None) and an unsigned one are anyone's."""
        return signer is None or self.signer in (None, signer)

    def _end_signin(self):
        """End the sign-in held: a video fetched with it that plays reloads without it; one still to open (a renderer
        starting) opens without it, as the browser asked."""
        self._sign(None, reload=not self.pending_open)

    def _private_ends(self):
        """A private window's hand-over ends with the extension's connection or the browser that made it: its sign-in,
        and the captions chosen in its playback."""
        self._end_signin()
        self.window.end_caption_sequence()

    def _play(self):
        if self.window.page_end() == 'finished':
            self.window.backend.command("seek", 0, "absolute+exact")
        self.window.unpause()

    def _seek_target(self):
        if self.seeking:
            target, since, restarted = self.seeking
            if (restarted and abs(self.window.position - target) < 3) or time.monotonic() - since > self.SEEK_HOLD_S:
                self.seeking = None
            else:
                return target
        return None

    def _send_end(self):
        if self._seek_target() is not None:
            return  # the old frame still shows while an exact seek is rendering
        end = self.window.page_end() if self.page_video == self._source_video() and not self.pending_open else ''
        if end in END_NOTES and end != self.last_end and self.overlay.mode == 'detached':
            self.window.status.setText(END_NOTES[end])
            self.window.show_text(END_NOTES[end], 5000)
        if end == self.last_end:
            return
        self.last_end = end
        if end != 'finished':
            self.up_next = None     # left the end: the page answers again at the next one
        self._notify_page({'end': end, 'endNote': END_NOTES.get(end, ''), 'position': self.window.position})

    def _notify_page(self, payload):
        event = {'playId': self.play_id, 'video': self.page_video, **payload}
        self.watcher.write((json.dumps(event) + "\n").encode())
        self.watcher.flush()

    def _end_watch(self):
        if self.watcher:
            client, self.watcher = self.watcher, None
            client.disconnectFromServer()
        if self.host_watch:
            self.host_watch.cancel()
        self.host_pid = self.host_watch = None
        self.host_hold = False
        self.play_id = self.page_video = self.last_end = self.track_buttons = self.up_next = None

    def youtube_follows(self):
        """Whether YouTube plays a video after the one that ended (PlayerWindow.plays_next): only for a page
        that says it (tells_next) and watches this video at its finished end, from that end until the page says
        YouTube stops (YouTube decides only after the end it is told of: its countdown, its next video); and
        while the page's next video opens (opening), until its own frames decide."""
        return self.opening is not None or (
            self.tells_next and self.watcher is not None and self.page_video == self._source_video()
            and self.window.page_end() == 'finished' and self.up_next is not False)

    def _error(self, message):
        self.last_error = message[-1000:]
        if self.window.backend.failed:
            self._drop_transport()
        if message:
            from .player_log import scrub
            journal = self.window.journal
            summary = journal.text(message.splitlines()[0][:300], "The video renderer stopped." if
                                   self.window.backend.was_ready else "The video renderer could not start.")
            journal.event("playback error, returned to the browser: " + scrub(summary))
            if journal.private_video:
                self.window.log_window.add(summary)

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
        if self.watcher is client:
            self.watcher = None
            self.window.up_next_changed()       # no page to say what YouTube plays next
            # This socket carries notifications. The tab sends media commands on the
            # request channel and still owns its published session until it yields it.
            if self.track_buttons is not None:
                self.track_buttons = []
            self._sync_transport()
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
        incoming = detail = None
        try:
            incoming = validate(json.loads(line))
            if incoming['action'] == 'watch':
                if incoming['playId'] != self.play_id:
                    raise ValueError('This playback is no longer connected.')
                if self.watcher and self.watcher is not client:
                    self.watcher.disconnectFromServer()
                pid = incoming.get('hostPid')
                if pid and pid != self.host_pid and os.name == 'nt' and local_shell.media_controls_enabled():
                    watch = BrowserWatch.start(pid, self.host_gone.emit)
                    if watch:
                        if self.host_watch:
                            self.host_watch.cancel()
                        self.host_pid, self.host_watch = pid, watch
                self._continue_host_playback()
                self.watcher, self.last_end = client, None
                self.clients.pop(client)
                self._send_end()
                self._sync_transport()
                return
            response = self._handle(incoming)
        except (ValueError, TypeError, KeyError, OSError) as exc:
            # OSError: Windows refused an overlay style/placement change. Always
            # answer, or the host waits for its timeout with no explanation.
            response = {"ok": False, "error": str(exc)}
            if isinstance(exc, CannotPlay):
                response["cannotPlay"] = True
            if incoming and incoming['action'] == 'open':
                detail = "browser request failed: " + str(exc)
        except Exception as exc:  # a fault in the player: answered, and the traceback journalled
            import traceback
            detail = "browser request failed: " + "".join(traceback.format_exception(exc))[-2000:]
            response = {"ok": False, "error": FAILED}
        if detail:
            from .player_log import scrub
            hidden = "Browser request failed for YouTube video <hidden>"
            if incoming and incoming.get("history") == "off":
                self.window.journal.event(hidden)
            else:
                self.window.journal.info(scrub(detail), hidden=hidden)
        client.write((json.dumps(response, allow_nan=False) + "\n").encode())
        client.flush()
        self.clients.pop(client, None)   # answered: closing() answers only the others
        client.disconnectFromServer()

    HEAVY = ("storyboard", "chapters", "subtitleMenu")

    def _source_video(self):
        """The YouTube video that plays: the source, or the entry of its page's playlist that plays (an address that
        names a video names it for every entry)."""
        try:
            return youtube_id(self.window.playing_source())
        except ValueError:
            return None

    def _playback_state(self):
        """Current playback and settings, including the requested timeline while a video opens."""
        w = self.window
        error = self.last_error or self.overlay.error
        state = {"ok": True, "protocol": PROTOCOL, "video": self._source_video(), "loaded": w.loaded, "loading": w.loading or bool(self.pending_open),
                "position": w.position, "duration": w.duration, "paused": w.viewer_paused,
                "mediaControls": local_shell.media_controls_enabled(), "mediaTitle": self._media_title(),
                "mediaButtons": self.track_buttons, "mediaWatching": self.watcher is not None,
                "speed": w.speed.value(), "error": error,
                "mode": self.overlay.mode, "overlayVisible": self.overlay.visible,
                "picture": w.picture_state(), "pictureSummary": w.picture_summary(),
                "subtitleDelay": w.subtitle_delay(),
                # The I overlay (Playback info) on the player's picture; the extension shows
                # its button only for a host that sends this.
                "info": w.info_visible,
                # The error is the player's own report that it cannot play the video (CannotPlay): the page keeps
                # it as an error, with Show log, only for a host that says so. Additive, as above.
                "cannotPlay": bool(error),
                "compare": w.compare.isChecked(), "fullscreen": w.isFullScreen(),
                "quality": w.quality.currentData(), "qualities": w.quality_choices(),
                "videoHeight": w.playing_height(), "signedIn": w.signin_file is not None,
                # This player keeps whose sign-in it holds: a request's `signer` reads its own (_handle).
                "signers": True,
                "signinError": self.signin_error,
                "subtitle": w.subtitles.currentData(),
                # The audio track playing (youtube_audio.KEY, '' for a video's one unnamed track): the page's
                # player takes it back when the video returns there.
                "audio": track["key"] if (track := youtube_audio.playing(w)) else None,
                "volume": w.volume.value(), "muted": w.mute.isChecked(),
                "ready": w.backend.connected,
                # The last automatic mpv restart (a display-driver reset or an mpv crash): the page
                # shows a new id once. Additive; older extensions ignore it.
                "notice": ({"id": w.renderer_notice[0], "text": w.renderer_notice[1]}
                           if w.renderer_notice else None),
                # The picture found no place over the page and the video plays on in the player's own window
                # (AttachedOverlay.unplace): the page shows a new id once, as the notice above.
                "unplaced": ({"id": self.overlay.unplaced[0], "text": self.overlay.unplaced[1]}
                             if self.overlay.unplaced else None),
                # Settings that are not being saved: the window's Warning ('' while they are), which the
                # page's note shows. Additive, as above: an older extension's page ignores it.
                "settingsWarning": w.settings_unsaved}
        if self.opening and state["loading"]:
            # mpv emits old/empty time-pos values while replacing a stream.
            # A return during extraction must use the requested new timeline.
            # Nor is the outgoing file's track this video's: none is heard yet.
            state.update(video=self.opening["video"], position=self.opening["position"],
                         duration=0, speed=self.opening["speed"], audio=None)
        if self.overlay.recovery_paused is not None:
            state['paused'] = self.overlay.recovery_paused
        state["buffering"] = self.buffering and not state["loading"]
        state["end"] = '' if state["loading"] else w.page_end()
        state['endNote'] = END_NOTES.get(state['end'], '')
        if self.page_video == state['video'] and self.play_id:
            state['playId'] = self.play_id
        # Hold an exact seek's target until mpv restarts near it. An old EOF meanwhile belongs
        # to the frame we left, just as on the playback change sent to the tab.
        target = self._seek_target()
        state["seeking"] = target is not None
        if target is not None:
            state.update(position=target, end='', endNote='')
        return state

    def state(self, known_revision=None, known_menu=None, page=None, page_revision=None, older=False):
        """Full player status, omitting the metadata the caller already holds (known_revision), with
        the in-page menu's part: every page's revision ('pageRevisions', so the extension draws a
        copy it holds only while it is the player's), page `page` (player_ui.menu_page) in 'pages'
        with its 'revision' unless the caller holds that one (page_revision), the rows that lead to
        the player's pages ('menuRows') and the player's keys. For an older extension (`older`: its
        requests name no page) every page but the presets' in 'menu' with the keys instead, unless
        it holds them (known_menu), and `page` only where it asked for a presets page."""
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
        # The player's keys (player_ui.KEY_TABLE as the window binds them, but its own Always on top: the
        # in-page keyboard reads them, the 'key' action runs those the page forwards).
        keys = key_bindings(PAGE_ACTIONS, w.SHORTCUT_KEYS)
        if page in preset_menu.PAGES:
            w.presets.sync()        # the other player's edits, before a presets page shows (as the gear menu)
        models = menu_pages(w)
        revisions = self._page_revisions(models)
        sent = ({"pages": {page: {**models[page], "revision": revisions[page]}}}
                if page is not None and revisions[page] != page_revision else {})
        # After the metadata, in this order, each whole or not at all: this extension's rows, keys and
        # revisions, then the page; an older extension's page, then its menu.
        last = ([sent, self._older_menu(state, models, keys, known_menu)] if older else
                [{"menuRows": menu_rows(w), "keys": keys, "pageRevisions": revisions}, sent])
        held_meta = known_revision == self.meta_revision
        if held_meta:
            for key in self.HEAVY:
                del state[key]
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

        if not held_meta:
            fit(w.subtitle_menu()["more"], state["subtitleMenu"]["more"])
            if w.storyboard:
                size = len(json.dumps(w.storyboard).encode())
                if size <= remaining:
                    state["storyboard"] = w.storyboard
                    remaining -= size
            fit(w.chapters, state["chapters"])
        # The menu last: the metadata goes out once per change and keeps its room. Left out, it
        # comes with a later reply, which no longer carries the metadata the extension holds; this
        # extension meanwhile keeps its rows and keys and counts no page it holds as current.
        for extra in last:
            size = len(json.dumps(extra, allow_nan=False).encode()) + 32
            if size <= remaining:
                state.update(extra)
                remaining -= size
        return state

    def _page_revisions(self, models):
        """Each page's revision: the counter's value when its model last differed from the one built
        before."""
        for page, model in models.items():
            text = json.dumps(model, allow_nan=False)
            if self._built.get(page, (None,))[0] != text:
                self.page_revision = (self.page_revision + 1) % 2 ** 31
                self._built[page] = (text, self.page_revision)
        return {page: self._built[page][1] for page in models}

    def _older_menu(self, state, models, keys, known_menu):
        """An older extension's menu: every page but the presets' and those it has no row for (LATER_PAGES), and
        the keys, under their own revision; {} (and that revision in `state`) while it holds them."""
        menu = {"menu": {page: model for page, model in models.items()
                          if page not in (*preset_menu.PAGES, *LATER_PAGES)},
                "keys": keys}
        text = json.dumps(menu, allow_nan=False)
        if text != self._menu:
            self._menu = text
            self.menu_revision = (self.menu_revision + 1) % 2 ** 31
        if known_menu == self.menu_revision:
            state["menuRevision"] = self.menu_revision
            return {}
        return {**menu, "menuRevision": self.menu_revision}

    def overlay_state(self):
        """Compact reply for the ~5 Hz geometry heartbeat; the page ignores it
        except for errors, so the full status (up to 64 KiB) is not rebuilt."""
        video = self._source_video()
        if self.opening and (self.window.loading or self.pending_open):
            video = self.opening["video"]
        return {"ok": True, "protocol": PROTOCOL, "video": video, "mode": self.overlay.mode,
                "overlayVisible": self.overlay.visible, "error": self.last_error or self.overlay.error}

    def handle(self, raw):
        return self._handle(validate(raw))

    def _handle(self, message):
        action = message["action"]
        # The player's page the extension's menu shows, or shows after this request (the reply
        # carries it). An older extension names none: it asks for a presets page by the 'page'
        # action or a 'preset' command's, and gets the other pages in 'menu'.
        older = "page" not in message
        page = message.get("page")
        if self.ended_play is not None and self.ended_play in (message.get('watchPlay'), message.get('follow'),
                                                               message.get('playId')):
            return dict(OPENED_HERE)        # the hand-over the window's own open ended: its page's session ends with it
        if action == "open":
            if 'follow' in message and (message['follow'] != self.play_id or self.page_video != self._source_video()):
                raise ValueError('This playback is no longer connected.')
            if self.window.backend.failed and not self.window.revive():
                # No ready() will follow; a pending open would load forever.
                if self.window.stopped_after_loss:
                    raise CannotPlay(self.window.stopped_message())
                raise CannotPlay(self.last_error or "The video renderer is not running. Restart the desktop player.")
            self.window.cancel_switch_hold()     # a new load owns its own pause
            self._end_watch()
            self._drop_transport()
            self.window.source_titles.clear()
            # The hand-over's id: the extension's for this open (a late answer is known as its own by it), else new.
            self.play_id, self.page_video = message.get('playId') or uuid.uuid4().hex, message['video']
            shown = message.pop('captions', None)      # the window holds them from here, a pick made meanwhile too
            if 'follow' not in message:     # a new hand-over: its own captions, as YouTube showed them, or the mode
                self.window.captions_handed_over(
                    shown if shown in (None, 'off') else (shown['language'], shown['generated']))
            self.tells_next = message.get('upNext', False)
            # From here the page's video opens (the window may show, or its surface attach, before it loads)
            self.opening = message
            self.window.account_language = message['language']
            if message['mode'] == 'attached':
                self.overlay.attach()
                self.overlay.reset()
                local_volume.feature_of(self.window).into_page()     # a video that follows keeps the player's sound
            else:
                self.overlay.detach()
                if 'follow' not in message and self.window.isMinimized():
                    self.window.showNormal()
                elif not self.window.isVisible():
                    self.window.show()
            self.watch_browser(message.get("browser"))
            # This log records the handoff without the address or video id.
            self.window.journal.event(f"browser open at {message['position']:.1f} s, "
                          f"{message['mode']}, {'paused' if message['paused'] else 'playing'}")
            self.last_error = ""
            self._sign(message.pop("cookies"), message.get("signer"))
            self.window.initial_source = ""
            message["position"], message["viewing"] = self.window.youtube_resume.choose(
                message["url"], message["position"], message["history"])
            self.window.url.setText(message["url"])
            self.window.forget_resume()
            self._sound(message)
            # The caption size chosen on YouTube, taken now: a change in the player while a restart queues the open
            # comes after it, and the new mpv is sent the size as it is then (place_subtitles).
            self.take_youtube_size(message.get("captionSize"), message.get("captionWritten"))
            # During a renderer restart the old mpv may still be connected, but it is about to be
            # replaced: the open waits for the new one's ready(), like a first start.
            if not self.window.backend.connected or self.window.restart_pending:
                self.pending_open = message
                self.window.seek.setEnabled(False)
                self.window.set_storyboard(None)
                self.window.loaded, self.window.loading = False, True
                self.window._update_awake()
                self.window.source = message["url"]
                self.window.position = message["position"]
                self.window.duration = 0
                self.window.set_load_pause(message["paused"])
                self.window.speed.setValue(message["speed"])
            else:
                self._open(message)
        elif action == "release":
            self._handed_over(message)
            state = self.state()
            self._end_watch()
            self.window.end_caption_sequence()
            self.window.journal.event(f"browser release at {state['position']:.1f} s")
            self.pending_open = None
            self.opening = None
            self.window.youtube_resume.stop()
            self.window.park()
            self._drop_transport()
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
        elif action == 'transport':
            if message['playId'] != self.play_id or message['video'] != self.page_video:
                raise ValueError('This playback is no longer connected.')
            self._continue_host_playback()
            self.track_buttons = message['value']
            self._sync_transport()
            return {'ok': True}
        elif action == 'status':
            said = message.get('upNext')
            if said is not None and said['playId'] == self.play_id and said['value'] != self.up_next:
                self.up_next = said['value']
                self.window.up_next_changed()
        elif action == 'followNote':
            if message['video'] != self.page_video or self.page_video != self._source_video():
                raise ValueError('This playback is no longer connected.')
            if self.overlay.mode == 'detached':
                self.window.show_text(FOLLOW_NOTES[message['value']], 5000)
            return {'ok': True}
        elif action == 'log':
            # Show log on the page's error note: the playback it was about has ended.
            self.window.show_log()
            return {'ok': True}
        elif action in ('devices', 'device'):
            # The extension's own menu, which YouTube's page cannot read: the Output device page, by name.
            if action == 'device' and not youtube_audio.change(self.window, {'device': message['value']}):
                raise ValueError("That setting is no longer available.")
            return {'ok': True, 'rows': youtube_audio.rows(self.window, 'device', fresh=True)}
        elif action in ('overlay', 'mode'):
            self._handed_over(message)
            if action == 'overlay':
                self.overlay.update(message['value'])
                # Firefox: a report the player did not take (the window moved meanwhile): the page reads it again
                return {**self.overlay_state(), 'readAgain': self.overlay.read_again}
            elif message['value'] == 'attached':
                self.overlay.attach()
                local_volume.feature_of(self.window).into_page()
            else:
                self.overlay.detach()
        elif action == "signin":
            if message["value"] is not None:     # On: for the tab's own hand-over
                self._handed_over(message)
                self._sign(message["value"], message.get("signer"), reload=not self.pending_open)
            elif self._signs(message.get("signer")):     # Off: its browser's sign-in, whatever plays and from any tab
                self._end_signin()
        elif action != "status":
            self._handed_over(message)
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
                    self._play()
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
            elif action == "preview":       # the in-page menu's drag: the bridge owns it on the player
                self.window.preview_picture(message["value"], self)
            elif action == "display":
                self.window.set_display_setup(**message["value"])
            elif action == "view":
                view_of(self.window).change_view(message["value"])
            elif action == "preset":
                self.window.presets.command(message["value"]["change"])
                if older:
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
                if action == "subtitle":
                    w.select_subtitle(message["value"], osd=False)     # a pick, also of the track shown
                else:
                    combo.setCurrentIndex(index)
            elif action == "audio":         # a track, or a sound choice (youtube_audio.change)
                if not youtube_audio.change(self.window, message["value"]):
                    raise ValueError("That setting is no longer available.")
            elif action == "volume":
                self.window.volume.setValue(round(message["value"]))
            elif action == "subtitleDelay":
                self.window.set_subtitle_delay(message["value"])
            elif action == "subtitleStyle":
                self.window.change_subtitle_style(message["value"])
            elif action == "subtitleText":
                self.window.change_subtitle_text(message["value"])
            elif action == "subtitleMode":
                self.window.set_subtitle_mode(message["value"])
            elif action == "secondSubtitles":
                if not self.window.set_secondary(message["value"], osd=False):
                    raise ValueError("That setting is no longer available.")
            elif action == "info":
                self.window.set_info(message["value"])
            elif action == "mute":
                self.window.mute.setChecked(message["value"])
                self.window.backend.set("mute", message["value"])
            if message.get("byKey"):    # a key left it in the page: the message the window's own key shows
                {"volume": self.window.say_volume, "mute": self.window.say_mute,
                 "speed": self.window.say_speed}[action]()
        reply = self.state(message.get("metaRevision"), message.get("menuRevision"), page,
                           message.get("pageRevision"), older)
        if "signer" in message and not self._signs(message["signer"]):     # another browser's sign-in: not its own
            reply.update(signedIn=False, signinError=None)
        return reply

    def _sound(self, message):
        """The page's volume and mute, when the handoff carries them. An mpv still
        starting gets both when it is ready (the slider's volume, the mute button's state)."""
        w = self.window
        if "volume" in message:
            w.volume.setValue(round(message["volume"]))
        if "muted" in message:
            w.mute.setChecked(message["muted"])
            w.backend.set("mute", message["muted"])

    def take_youtube_size(self, step, written):
        """The caption size set in YouTube's caption options, sent by the extension only where it changed in that
        browser profile since the extension last read it there (YouTube's Reset as 100 %): its step
        (subtitle_size.YOUTUBE_SIZES) and when YouTube saved it, both or neither (None: nothing changes). Saved after
        the player's size was last set, it becomes the size, within its range; else the player's size stays."""
        if step is None or written <= self.size_chosen:
            return
        self._size_chosen(written)
        self.window.set_subtitle_style(osd=False, scale=subtitle_size.youtube_scale(step))

    def _size_chosen_here(self):
        self._size_chosen(int(time.time() * 1000))

    def _size_chosen(self, when):
        self.size_chosen = when
        self.window.settings.setValue(subtitle_size.CHOSEN_KEY, when)

    def _open(self, message):
        w = self.window
        w.url.setText(message["url"])
        w.speed.setValue(message["speed"])
        w.open_source(start_position=message["position"], start_paused=message["paused"], viewing=message["viewing"],
                      audio=message.get("audio"))

    def watch_browser(self, pid):
        """Wait (without polling) for the owning browser process to exit."""
        if not pid or pid == self.browser_pid or os.name != "nt":
            return
        watch = BrowserWatch.start(pid, self.browser_gone.emit)
        if watch:
            self._unwatch_browser()
            self.browser_pid, self._browser_cancel = pid, watch

    def host_exited(self, pid):
        if pid != self.host_pid:
            return
        self.host_pid = self.host_watch = None
        self.window.end_drag(self)          # the page's drag lost its connection: nothing saved
        w = self.window
        if self.play_id and self.track_buttons is None and self.page_video == self._source_video() and not w.viewer_paused:
            # The tab may be returning to YouTube after its extension disappeared.
            # Keep the viewer's play intent for a replacement host or the surviving window.
            self.host_hold = True
            w.set_playback_pause(True, for_switch=True)
        self.track_buttons = []
        self._sync_transport()
        # A private window's hand-over ends with the extension's connection that made it (the extension turned off or
        # removed, the browser gone): every other end of it has asked the sign-in's Off before.
        if self.window.journal.private_video:
            self._private_ends()

    def _continue_host_playback(self):
        if self.host_hold:
            self.host_hold = False
            if not self.window.viewer_paused and not self.window.display.at_end:
                self.window.unpause()

    def _unwatch_browser(self):
        if self._browser_cancel:
            self._browser_cancel.cancel()
        self._browser_cancel = self.browser_pid = None

    def browser_exited(self, pid):
        if pid != self.browser_pid:
            return  # a browser replaced by a later handoff
        self._unwatch_browser()
        self.window.end_drag(self)          # the page's drag went with its browser: nothing saved
        if self.overlay.mode == 'detached' and self.window.isVisible():
            self._continue_host_playback()
        self._end_watch()
        self.window.up_next_changed()           # no page to say what YouTube plays next
        self._journal(f"browser exited (pid {pid})")
        # Attached or released playback has nothing left to show without its
        # browser; a visible separate window keeps playing until the user closes it.
        if self.overlay.mode == "attached" or not self.window.isVisible():
            self.window.close()
        else:
            if self.window.journal.private_video:   # a private window's hand-over ends with its browser
                self._private_ends()
            self._sync_transport()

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
        self._drop_transport()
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
        self._closing = True
        self._drop_transport()
        if self.media_filter is not None:
            from PySide6.QtWidgets import QApplication
            QApplication.instance().removeEventFilter(self.media_filter)
            self.media_filter = None
        self._end_watch()
        self._unwatch_browser()
        self.overlay.close()
        for client in list(self.clients):
            client.abort()
        self.server.close()
        if self.reservation is not None:
            self.reservation.close()
            self.reservation = None


class CannotPlay(ValueError):
    """The player's own report that it cannot play the video: an open its renderer cannot take (stopped or not
    running) is refused with it, as a playback's error ends one (the status's 'error'); either reply says so with
    'cannotPlay', and the page keeps it as an error, with Show log."""


class NoResponse(ConnectionError):
    """The player accepted the request but did not answer in time. It may still
    act on it, so the caller must neither resend it blindly nor start another player."""


def request(message, name=SERVER_NAME, timeout=2000):
    """Synchronous client, used only by the separate host/startup process.

    `timeout` bounds connecting; a freshly started player's first event-loop
    turns can take longer than a short connect probe, so replies get >= 2 s.
    Nothing is written to a pipe that is not this user's own player in this
    session (it may carry the browser sign-in): local_pipes.PipeRefused."""
    socket = _send_request(message, name, timeout)
    reply_timeout = max(timeout, 2000)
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


def watch_playback(play_id, receive, name=SERVER_NAME):
    """The host's reader for one open. Replacing or releasing it closes this socket."""
    socket = _send_request({'action': 'watch', 'playId': play_id, 'hostPid': os.getpid()}, name, 2000)
    # Qt's event loop leaves the native host's request thread free to read its next command.
    wake = QEventLoop()
    socket.readyRead.connect(wake.quit)
    socket.disconnected.connect(wake.quit)
    socket.setReadBufferSize(MAX_MESSAGE + 1)
    while True:
        if not socket.canReadLine():
            if socket.bytesAvailable() >= MAX_MESSAGE or socket.state() != QLocalSocket.ConnectedState:
                return
            wake.exec()
            continue
        line = bytes(socket.readLine(MAX_MESSAGE + 1))
        if not line.endswith(b'\n'):
            return
        event = json.loads(line)
        if event.get('playId') != play_id:
            return
        receive(event)


def _send_request(message, name, timeout):
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(timeout):
        raise ConnectionError("The desktop player is not running.")
    local_pipes.check_server(socket)
    if message.get('action') == 'log':
        # The Playback log comes to the front: Windows lets the player do that only when this host, started
        # by the browser the viewer clicked in, hands its right on.
        allow_foreground(local_pipes.server_pid(socket))
    reply_timeout = max(timeout, 2000)
    socket.write((json.dumps(message, allow_nan=False) + "\n").encode())
    socket.waitForBytesWritten(reply_timeout)
    return socket
