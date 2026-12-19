# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The playback commands: what the keys do and their OSD texts, the wheel over the picture,
volume, mute, Compare, chapters, frame steps, pause, seeking, the speed and the window's size."""
from PySide6.QtCore import Qt

from . import local_speed, subtitle_size
from .local_view import feature_of as view_of
from .player_ui import KEY_TABLE, YOUTUBE_ACTIONS, osd_literal, precise_clock
from .local_features import key_id


class Move:
    """One move of the playing position the viewer asked for, in the order asked (ControlsMixin._moves): a seek
    toward a target its input moves (``step`` 0), or a frame step (``step`` 1 forward, -1 back). Only the first one
    runs: the request mpv runs for it, whether mpv has accepted that and has started it (its seek event); for a seek,
    where that request goes (``toward``: the target and percent it was sent with) and whether it was exact."""
    __slots__ = ('step', 'target', 'percent', 'held', 'request', 'accepted', 'started', 'toward', 'exact', 'checking')

    def __init__(self, step=0):
        self.step = step
        self.target = None      # a seek's time, or None with ``percent``: of a video whose duration is not known
        self.percent = None
        self.held = False       # its input goes on: a held key's repeats
        self.request = self.toward = None
        self.accepted = self.started = self.exact = False
        self.checking = None    # the request of the cached ranges, asked before a seek or back step in such a stream


class ControlsMixin:
    """The playback commands. A part of PlayerWindow (app.py)."""

    # The keys of player_ui.KEY_TABLE this window has (YOUTUBE_ACTIONS), as the Local Player's
    # defaults; these QShortcuts stay theirs: F11, Esc, Ctrl+O, Ctrl+L (_shortcuts).
    SHORTCUT_KEYS = ('F11', 'Esc', 'Ctrl+O', 'Ctrl+L')
    _key_map = None

    def _init_controls(self):
        """The playback commands' state on a new window (PlayerWindow.__init__)."""
        self._chapter_now = -1        # the chapter playing as the menu last heard it (follow_chapter)
        self._moves = []              # the viewer's seeks and frame steps, in the order asked (Move)
        self._key_repeat = False      # the key being handled is a held key's repeat (eventFilter)
        self._mpv_seeking = False     # mpv runs a seek, any (its seek event, no playback-restart since)
        self._stepping = False        # a forward step mpv took has not shown its frame yet

    @classmethod
    def key_map(cls):
        """key_id -> action id of YOUTUBE_ACTIONS' default keys."""
        if cls._key_map is None:
            from .local_keys import parse
            cls._key_map = {parse(text): action for action in YOUTUBE_ACTIONS
                            for text in KEY_TABLE[action][2] if text not in cls.SHORTCUT_KEYS}
        return cls._key_map

    def key_callback(self, action, key):
        """What ``action`` runs here (``key`` picks the digit of seek_percent)."""
        return {'pause': self.toggle_pause,
                'back_5': lambda: self.seek_relative(-5), 'forward_5': lambda: self.seek_relative(5),
                'back_10': lambda: self.seek_relative(-10), 'forward_10': lambda: self.seek_relative(10),
                'back_60': lambda: self.seek_relative(-60), 'forward_60': lambda: self.seek_relative(60),
                'start_over': self.start_over,
                'previous_chapter': lambda: self.step_chapter(-1), 'next_chapter': lambda: self.step_chapter(1),
                'previous_frame': lambda: self.frame_step(False), 'next_frame': lambda: self.frame_step(True),
                'up_next_now': self.play_up_next,
                'speed_down': lambda: self.change_speed(-1), 'speed_up': lambda: self.change_speed(1),
                'speed_reset': lambda: self.change_speed(0),
                'previous_file': lambda: self.play_neighbor(-1), 'next_file': lambda: self.play_neighbor(1),
                'seek_percent': lambda: self.seek_percent((key - Qt.Key.Key_0) * 10),
                'volume_up': lambda: self.change_volume(5), 'volume_down': lambda: self.change_volume(-5),
                'mute': self.toggle_mute, 'next_audio': self.cycle_audio_tracks,
                'audio_later': lambda: self.nudge_audio_delay(10), 'audio_earlier': lambda: self.nudge_audio_delay(-10),
                'captions': self.toggle_captions,
                'next_subtitles': self.cycle_subtitles, 'second_subtitles': self.cycle_secondary,
                'subtitles_earlier': lambda: self.nudge_subtitle_delay(-0.1),
                'subtitles_later': lambda: self.nudge_subtitle_delay(0.1),
                **{f'subtitles_{step}': lambda step=step: self.change_subtitle_style(step)
                   for step in subtitle_size.STEPS},
                'compare': self.toggle_compare,
                'screenshot': lambda: view_of(self).screenshot(True),
                'screenshot_plain': lambda: view_of(self).screenshot(False),
                'screenshot_pair': lambda: view_of(self).screenshot_pair(),
                'picture_size': lambda: view_of(self).cycle_mode(),
                'fullscreen': self.toggle_fullscreen,
                'theater': self.toggle_theater, 'info': self.toggle_info, 'on_top': self.toggle_on_top,
                **{action: lambda scale=scale: self.size_window(scale)
                   for scale, _, action in self.WINDOW_SIZES}}[action]

    def key_action(self, key, modifiers):
        """The callable a player key runs, or None to let Qt handle the key."""
        action = self.key_map().get(key_id(key, modifiers))
        return self.key_callback(action, key) if action else None

    def nudge_audio_delay(self, ms):
        """Ctrl+= / Ctrl+-: the output's delay (a YouTube video has no file of its own to keep one with)."""
        self.sound.nudge_delay(ms)

    def key_text(self, action):
        """The key of a player action as menus name it ('B', a QShortcut's: Esc); '' when it has none."""
        if action not in YOUTUBE_ACTIONS:
            return ""
        return next(iter(KEY_TABLE[action][2]), "")

    def key_hint(self, text, action):
        """A menu entry's text with the key in effect after a tab (the Local Player's hint_menu names only
        its top-level entries)."""
        key = self.key_text(action)
        return f"{text}\t{key}" if key else text

    # ------------------------------------------------------------ what the keys do (the Local Player's OSD texts)
    def start_over(self):
        if self.seek_toward(0.0):
            self.show_text("Start")

    def seek_percent(self, percent):
        """The digit row: to ``percent`` of the video; of a video whose duration mpv does not know, mpv's own
        percent seek (by the file's bytes)."""
        if self.duration > 0:
            self.seek_toward(percent / 100 * self.duration)
        else:
            self.seek_toward(percent=percent)

    def seek_to(self, seconds):
        """To ``seconds``, as the seek bar (the local player's control channel, the page's seek); False where the
        stream cannot seek there."""
        return self.seek_toward(float(seconds))

    # ------------------------------------------------------------ the viewer's seeks and frame steps
    # Every seek the viewer asks for (the keys, the wheel, the buttons, the seek bar, the chapters, the digit row, the
    # control channel, the page) and every frame step is a move of the playing position: mpv runs them one at a time,
    # in the order asked. A move holds the ones after it only while mpv promises its end: a seek or a back step from
    # mpv's answer through its seek event to the next playback-restart (one before that event is not its own); a
    # forward step until mpv's answer, as it has none (mpv pauses after its frame; with no frame to show it changes
    # nothing): only its frame's report waits for the frame, which mpv tells by the pause in play, and from a pause by
    # the picture's time (it sends a property only if its value differs when read: unpaused and paused again in
    # between, it sends no pause). What mpv would take and not run is not sent, and the
    # picture says why: a frame step without a video track, a forward step at the video's end or on a still picture,
    # a seek or back step outside what a stream that seeks only in its cache holds; a back step waits for a seek mpv
    # runs (its own too: a file opened at a position, the A-B loop), as mpv drops one meanwhile. Not held: a step in
    # the first moments of a file, before mpv has said it seeks or what its tracks are; mpv does not answer that it
    # dropped it. A seek while the viewer is paused (a forward step pauses them until they play) and a forward step's
    # frame is still to come pauses mpv first: mpv drops the step at a seek but not the play the step began.
    # Seeks asked one after another are one move: input moves its target, within the video, which the seek bar, the
    # clocks and the page show at once (shown_position) and the next step adds to, and mpv runs one seek at a time
    # toward it. A press alone is one exact seek. A seek whose target moved while it ran is followed by one to the key
    # frame before the newest target while its input goes on (a held key's repeats), a picture there quickly, and by
    # the exact seek once it has ended; one whose target stood still, by the exact seek unless it was exact. Once the
    # input has ended, at most one seek follows the one running. Where the picture is stays mpv's (position, its
    # time-pos): a move that ends, is refused or cannot run leaves it as it is.
    # A stream mpv cannot seek in (seekable false: a web server without byte ranges) or only partly, it seeks within
    # what its cache holds, the ranges it reports (demuxer-cache-state), and nowhere else.
    SEEKS_IN_CACHE = "This stream can only seek within what it has loaded"
    # mpv decodes a frame back from at least this far before the picture (mp_seek's least offset of a very exact seek)
    BACK_STEP_FROM_S = 0.5

    def seek_toward(self, seconds=None, percent=None):
        """The viewer's seek to ``seconds``, or to ``percent`` of a video whose duration mpv does not know (mpv's own
        percent seek; no target is shown). False where nothing plays or mpv cannot seek there (said on the picture,
        the target untouched)."""
        if not self.loaded:
            return False            # mpv rejects seeks while idle or opening; that is not a playback error
        if percent is not None and self._seeks_in_cache():
            self.show_text(self.SEEKS_IN_CACHE)     # a percent is no time to find in the cache
            return False
        move = self._moves[-1] if self._moves and not self._moves[-1].step else None
        if move is None:
            move = Move()
            self._moves.append(move)
        if percent is None:
            move.target, move.percent = max(0.0, min(seconds, self.duration if self.duration > 0 else seconds)), None
        else:
            move.target, move.percent = None, percent
        move.held = self._key_repeat
        self._show_where()
        if move is self._moves[0] and move.request is None and move.checking is None:
            self._seek_next(move)
        return True

    def _seeks_in_cache(self):
        """mpv seeks this stream only within what it has cached (mpv's seekable is true for a partly seekable one)."""
        return self.seekable is False or self.partly_seekable is True

    def shown_position(self):
        """Where the viewer is going, as the seek bar, the clocks, the page and the control channel show it: the seek
        bar's handle while it is dragged, the newest target of the viewer's seeks while they run, else where the
        picture is (position)."""
        if self.seek.isSliderDown() and self.duration > 0:
            return self.seek.value() / 10000 * self.duration
        target = next((move.target for move in reversed(self._moves) if not move.step), None)
        return self.position if target is None else target

    def seek_pending(self):
        """A seek or a frame step of the viewer's runs: the page's clock stands at the position shown."""
        return bool(self._moves)

    def seek_input_ended(self):
        """A held key was let go: the seek it moves lands with the exact seek next."""
        for move in self._moves:
            move.held = False

    def end_seeks(self):
        """The viewer's moves end with the file and the renderer they ran in (a new file or none, the file closed, the
        browser taking its video back, mpv restarted): nothing more is sent for them, and a late answer or restart
        of theirs finds none to end."""
        self._mpv_seeking = self._stepping = False
        if self._moves:
            self._moves.clear()
            self._show_where()

    def _show_where(self):
        self._show_position()
        self._show_clock()

    def _seek_next(self, move):
        """The seek mpv runs next toward ``move``'s target, or none: it has landed exactly where it stood."""
        if move.toward == (move.target, move.percent) and move.exact:
            self._move_ended()
        elif move.target is not None and self._seeks_in_cache():
            self._ask_cache(move)
        else:
            self._seek_send(move)

    def _ask_cache(self, move):
        """The cached ranges first (one request); the move's time and precision are read as they are when they come."""
        move.checking = self.query("demuxer-cache-state", lambda state: self._cache_answer(move, state or {}))
        if move.checking is None:
            self._move_ended()

    def _cache_answer(self, move, state):
        if not self._moves or self._moves[0] is not move:
            return                      # ended meanwhile
        move.checking = None
        if not self._in_cache(state, move.target if not move.step else self.position - self.BACK_STEP_FROM_S):
            self.show_text(self.SEEKS_IN_CACHE)
            self._move_ended()
        elif move.step:
            self._step_send(move, cached=True)
        else:
            self._seek_send(move)

    @staticmethod
    def _in_cache(state, time):
        """mpv's own rule (demux.c, find_cache_seek_range): a cached range takes a time from its first to its last
        timestamp; the one holding the file's start or end, any time before or after it. mpv reports those two for
        the whole cache (bof-cached, eof-cached): they are the earliest and the latest range's."""
        ranges = [(part.get("start", 0.0), part.get("end", -1.0)) for part in state.get("seekable-ranges") or []]
        if not ranges:
            return False
        first, end = min(ranges)[0], max(last for _, last in ranges)
        return any((time >= start or state.get("bof-cached") and start == first) and
                   (time <= last or state.get("eof-cached") and last == end) for start, last in ranges)

    def _seek_send(self, move):
        """The seek to ``move``'s target: exact where the target stood still or its input has ended, else to the key
        frame before it while its input goes on."""
        exact = move.toward == (move.target, move.percent) or not move.held
        if self._stepping and self.viewer_paused:
            self.backend.set("pause", True)     # mpv drops a forward step at a seek but not the play that began it
        self._stepping = False
        if move.percent is not None:
            request, exact = self.backend.command("seek", move.percent, "absolute-percent+exact"), True
        else:
            request = self.backend.command("seek", move.target, "absolute+exact" if exact else "absolute+keyframes")
        if request is None:
            self._move_ended()          # not sent (mpv not connected): nothing runs toward it
            return
        move.request, move.accepted, move.started = request, False, False
        move.toward, move.exact = (move.target, move.percent), exact

    def _seek_event(self, message):
        """mpv's answer to the move it runs and that move's end (the comment above SEEKS_IN_CACHE): a refusal ends it;
        a new file or none ends every move."""
        event, name = message.get("event"), message.get("name")
        if event in ("start-file", "end-file"):
            self.end_seeks()
            return
        if event in ("seek", "playback-restart"):
            self._mpv_seeking = event == "seek"
        elif event == "property-change" and name in ("pause", "eof-reached") and message.get("data") is True:
            if self._stepping and name == "pause":
                self._show_frame()      # the forward step's frame: mpv has paused after it
            self._stepping = False      # paused, or at the end, where none comes
        elif event == "property-change" and name == "time-pos" and self._stepping and self.paused and \
                not self._mpv_seeking:
            self._show_frame()          # from a pause: the picture moved to the step's frame
            self._stepping = False
        move = self._moves[0] if self._moves else None
        if move is None:
            return
        if move.request is None:
            if event == "playback-restart" and move.checking is None:
                self._step_send(move)   # a back step that waited for mpv's seek to end
            return
        if message.get("request_id") == move.request:
            if message.get("error") != "success":
                self._move_ended()
            elif move.step > 0:
                self._stepping = True
                self._move_ended()
            else:
                move.accepted = True
        elif move.accepted and event == "seek":
            move.started = True
        elif move.started and event == "playback-restart":
            move.request = None
            if move.step:
                self._show_frame()      # asked before the next move is sent: mpv answers with this step's frame
                self._move_ended()
            else:
                self._seek_next(move)

    def _move_ended(self):
        """The first move has ended (landed, refused, or it cannot run): the next one runs; with none left the
        position shown is the picture's and the playback session goes on (PlaybackSession.seeks_done)."""
        self._moves.pop(0)
        self._show_where()
        if not self._moves:
            if self._playback is not None:
                self._playback.seeks_done()
        elif self._moves[0].step:
            self._step_send(self._moves[0])
        else:
            self._seek_next(self._moves[0])

    # The wheel over the picture and the volume slider (both players): up and down change the
    # volume by the Up / Down keys' step, left and right seek by mpv's WHEEL_LEFT / WHEEL_RIGHT
    # 10 s. Over the seek bar (``seek``) up and down seek 10 s too, up forward (mpv's WHEEL_UP).
    # A smooth wheel or a touchpad's small steps add up to whole notches (120).
    WHEEL_NOTCH = 120
    WHEEL_VOLUME = 5
    WHEEL_SEEK = 10
    _wheel_rest = (0, 0)      # a smooth wheel's part-notch over the picture and the volume
    _seek_wheel_rest = (0, 0)     # and over the seek bar: one does not add to the other

    def wheel_turned(self, vertical, horizontal, seek=False):
        kept = '_seek_wheel_rest' if seek else '_wheel_rest'
        rest_y, rest_x = getattr(self, kept)
        rest_y, rest_x = rest_y + vertical, rest_x + horizontal
        notches_y, notches_x = int(rest_y / self.WHEEL_NOTCH), int(rest_x / self.WHEEL_NOTCH)
        setattr(self, kept, (rest_y - notches_y * self.WHEEL_NOTCH, rest_x - notches_x * self.WHEEL_NOTCH))
        if notches_y and not seek:
            self.change_volume(self.WHEEL_VOLUME * notches_y)
        elif notches_y:
            self.seek_relative(self.WHEEL_SEEK * notches_y)    # it seeks only while a video is loaded
        if notches_x and self.loaded:
            self.seek_relative(-self.WHEEL_SEEK * notches_x)   # Qt: positive is a tilt to the left

    def change_volume(self, step):
        if not self.volume.isEnabled():
            self.show_text("Volume is controlled by your TV or receiver")
            return
        self.volume.setValue(self.volume.value() + step)
        self.say_volume()

    def toggle_mute(self):
        self.mute.click()
        self.say_mute()

    # What a key's change of the volume, the mute or the speed says on the picture, as the window holds it then: the
    # keys (and the wheel) here, and YouTube's own keys in its page (BrowserBridge: a change the page sends as made by
    # a key). A slider or button moved with the mouse says nothing: it shows the change itself.
    def say_volume(self):
        self.show_text(f"Volume {self.volume.value()} %", 1000)

    def say_mute(self):
        self.show_text("Mute" if self.mute.isChecked() else "Sound on", 1000)

    def say_speed(self):
        self.show_text(f"Speed {local_speed.text(self.speed.value())}×", 1000)

    def toggle_compare(self):
        self.compare.click()
        self.show_text("Original" if self.compare.isChecked() else "Processed")

    CHAPTER_SEEK_THRESHOLD = 5.0    # mpv's chapter-seek-threshold: further in, back is this chapter's start

    def chapter_at(self, position, chapters=None):
        """The index in ``chapters`` (self.chapters: YouTube's, from yt-dlp) of the chapter playing at ``position``,
        -1 before the first."""
        chapters = self.chapters if chapters is None else chapters
        return max((i for i, c in enumerate(chapters) if c["start"] <= position + 0.001), default=-1)

    def chapter_menu(self):
        """The video's chapters as Video ▸ Chapters lists them: [{start, end, title, index, selected}], the one
        playing selected (the local window lists mpv's)."""
        current = self.chapter_at(self.shown_position() or 0.0)
        return [{**c, "index": i, "selected": i == current} for i, c in enumerate(self.chapters)]

    def select_chapter(self, index):
        """The chapter of chapter_menu's ``index`` from its start, with its number and title on the picture."""
        chapters = self.chapter_menu()
        place = next((i for i, c in enumerate(chapters) if c["index"] == index), None)
        if self.loaded and place is not None and self.seek_toward(chapters[place]["start"]):
            self.show_text(f"Chapter {place + 1}/{len(chapters)} · {osd_literal(chapters[place]['title'])}")

    def step_chapter(self, step):
        """PgUp / PgDn over the video's chapters (chapter_menu's), as mpv steps them, from where the viewer is going
        (shown_position). Before the first chapter is the video's start."""
        if not self.loaded:
            return
        chapters = self.chapter_menu()
        if not chapters:
            self.show_text("No chapters")
            return
        position = self.shown_position() or 0.0
        current = self.chapter_at(position, chapters)
        if step < 0 and current >= 0 and position - chapters[current]["start"] > self.CHAPTER_SEEK_THRESHOLD:
            target = current
        else:
            target = current + step
        if target >= len(chapters):
            self.past_last_chapter()
        elif target < 0 and chapters[0]["start"] > 0:
            self.seek_toward(0.0)
        else:
            self.select_chapter(chapters[max(0, target)]["index"])

    def past_last_chapter(self):
        """Next chapter in the last one: a stream keeps playing (mpv would end the video)."""

    def follow_chapter(self):
        """The position moved into another chapter (YouTube's): a page that shows the chapter playing (Video's
        Chapters row, the chapters' tick) is drawn again."""
        current = self.chapter_at(self.shown_position() or 0.0)
        if current != self._chapter_now:
            self._chapter_now = current
            self.settings_menu.refresh_status()

    def show_chapter_marks(self):
        """The seek bar's chapter marks (both windows): each chapter's start after the first, from chapter_menu."""
        self.seek.marks = ([c["start"] / self.duration for c in self.chapter_menu() if c["start"] > 0]
                           if self.duration > 0 else [])
        self.seek.update()

    def change_speed(self, step):
        """[ and ] step the speed along the inline control's steps (0.25-4×, local_speed.STEPS);
        Backspace sets 1×. The speed box stays the one model (design 11.24)."""
        value = self.speed.value()
        speed = 1.0 if not step else local_speed.step_up(value) if step > 0 else local_speed.step_down(value)
        self.speed.setValue(speed)
        self.say_speed()

    # Window size presets: of the video's own size (one video pixel per screen pixel), or as large
    # as the screen allows; never full screen, never larger than the screen's work area.
    WINDOW_SIZES = ((0.5, "50 %", "size_50"), (1.0, "100 %", "size_100"), (2.0, "200 %", "size_200"),
                    (None, "Fit the screen", "size_fit"))

    def _video_size(self):
        """The shown picture's size in device pixels (mpv's dw × dh), or None without a video."""
        params = self.video_params or {}
        width, height = params.get("dw"), params.get("dh")
        if not self.loaded or not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
            return None
        return width, height

    def size_window(self, scale):
        """Resize the window so the picture is ``scale`` × the video (None: as large as the screen's
        work area allows), with the video's shape. Full screen and maximized windows become normal
        first. The window keeps its centre, and a window on the screen stays inside its work area."""
        video = self._video_size()
        if video is None:
            self.show_text("Window size: open a video first")
            return
        if self.isFullScreen():
            self.exit_fullscreen()
        if self.isMaximized():
            self.showNormal()
        screen = self.screen()
        available = screen.availableGeometry()
        frame = self.frameGeometry()
        around = (self.width() - self.video.width(), self.height() - self.video.height())   # inside the window
        border = (frame.width() - self.width(), frame.height() - self.height())             # title bar and edges
        ratio = self.devicePixelRatioF() or 1.0
        picture = (video[0] / ratio, video[1] / ratio)
        room = (available.width() - around[0] - border[0], available.height() - around[1] - border[1])
        fits = min(room[0] / picture[0], room[1] / picture[1])
        # The window's own minimum (the control bar's buttons) sets the smallest picture.
        least = max((self.minimumWidth() - around[0]) / picture[0], (self.minimumHeight() - around[1]) / picture[1], 0)
        shown = fits if scale is None else max(least, min(scale, fits))
        width, height = round(picture[0] * shown) + around[0], round(picture[1] * shown) + around[1]
        on_screen = available.intersects(frame)
        centre = frame.center()
        self.resize(width, height)
        frame = self.frameGeometry()
        frame.moveCenter(centre)
        if on_screen:
            frame.moveLeft(max(available.left(), min(frame.left(), available.right() - frame.width() + 1)))
            frame.moveTop(max(available.top(), min(frame.top(), available.bottom() - frame.height() + 1)))
        self.move(frame.topLeft())
        percent = round(shown * 100)
        if scale is None:
            text = f"Window size: fits the screen ({percent} %)"
        elif shown < scale - 0.005:
            text = f"Window size {percent} % ({round(scale * 100)} % is larger than the screen)"
        elif shown > scale + 0.005:
            text = f"Window size {percent} % (the window is not made smaller than this)"
        else:
            text = f"Window size {percent} %"
        self.show_text(text, 1500)

    def add_window_sizes(self, menu):
        """The right-click menu's Window size submenu (both windows), greyed until a video plays."""
        sizes = menu.addMenu("Window size")
        for scale, name, action in self.WINDOW_SIZES:
            sizes.addAction(self.key_hint(name, action), lambda scale=scale: self.size_window(scale))
        sizes.setEnabled(self._video_size() is not None)

    def frame_step(self, forward=True):
        """. and , : one frame on or back, once the moves asked before it have ended (seek_toward); its frame's number
        once mpv shows it. A held key's repeat adds no step while one of its own waits or a forward step's frame is
        still to come: at most one follows the one running once the key is let go."""
        if not self.loaded:
            return
        step = 1 if forward else -1
        last = self._moves[-1] if self._moves else None
        if self._key_repeat and (forward and self._stepping or
                                 last is not None and last.step == step and last is not self._moves[0]):
            return
        move = Move(step)
        self._moves.append(move)
        if not forward:
            self.show_text("Stepping back…", 1500)  # it decodes from the key frame before (slow on long-GOP UHD HEVC)
        if move is self._moves[0]:
            self._step_send(move)

    def _step_send(self, move, cached=False):
        """The frame step mpv runs next, where it runs one (add_step_frame, cmd_frame_step); ``cached``: its cache
        has been found to hold where a back step decodes from."""
        video = next((t for t in self.media_tracks if t.get("type") == "video" and t.get("selected")), None)
        if self.media_tracks and video is None:
            refused = "No video"            # mpv drops a step without a video track
        elif move.step < 0:
            refused = None
        elif video and video.get("image"):
            refused = "Still picture"       # past the last frame mpv pauses, nothing else
        else:
            refused = "End of video" if self.display.at_end else None
        if refused:
            self.show_text(refused)
            self._move_ended()
            return
        if move.step < 0:
            if self._mpv_seeking:
                return                  # sent at that seek's playback-restart (_seek_event)
            if not cached and self._seeks_in_cache():
                self._ask_cache(move)
                return
            self._stepping = False      # mpv's back step pauses: a forward step's frame is not to come
        move.request = self.backend.command("frame-step" if move.step > 0 else "frame-back-step")
        if move.request is None:
            self._move_ended()
        elif move.step > 0:
            self._pause_request = True  # the viewer pauses with it, whatever mpv shows of its frame

    def _show_frame(self):
        """The frame shown, its number and time asked together: mpv answers both before the next move it is sent."""
        frame = []
        self.query("estimated-frame-number", frame.append)
        self.query("time-pos", lambda pos: self.show_text(
            f"Frame {frame[0] if frame and frame[0] is not None else '?'} · {precise_clock(pos)}"))

    def show_text(self, text, ms=2000):
        """Transient feedback on mpv's OSD (Qt widgets cannot draw over the video)."""
        if self.backend.connected:
            self.backend.command("show-text", text, int(ms))

    def toggle_pause(self):
        if self.loaded:
            self.backend.command("cycle", "pause")

    def seek_relative(self, seconds):
        """Forward (or back) by ``seconds`` from where the viewer is going (shown_position), to that very time: the
        keys, the wheels and the buttons land where they say, never on a key frame up to its interval away."""
        self.seek_toward(self.shown_position() + seconds)

    def _seek(self):
        if self.duration:
            self.seek_toward(self.seek.value() / 10000 * self.duration)
