# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The playback commands: what the keys do and their OSD texts, the wheel over the picture,
volume, mute, Compare, chapters, frame steps, pause, seeking, the speed and the window's size."""
from PySide6.QtCore import Qt, QTimer

from . import local_speed, subtitle_size
from .local_view import feature_of as view_of
from .player_ui import KEY_TABLE, YOUTUBE_ACTIONS, osd_literal, precise_clock
from .local_features import key_id


class ControlsMixin:
    """The playback commands. A part of PlayerWindow (app.py)."""

    # The keys of player_ui.KEY_TABLE this window has (YOUTUBE_ACTIONS), as the Local Player's
    # defaults; these QShortcuts stay theirs: F11, Esc, Ctrl+O, Ctrl+L (_shortcuts).
    SHORTCUT_KEYS = ('F11', 'Esc', 'Ctrl+O', 'Ctrl+L')
    _key_map = None

    def _init_controls(self):
        """The playback commands' state on a new window (PlayerWindow.__init__)."""
        self._frame_back = False      # a frame-back step waits for mpv's playback-restart
        self._chapter_now = -1        # the chapter playing as the menu last heard it (follow_chapter)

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
        if self.loaded:
            self.backend.command("seek", 0, "absolute+exact")
            self.show_text("Start")

    def seek_percent(self, percent):
        if self.loaded:
            self.backend.command("seek", percent, "absolute-percent+exact")

    def seek_to(self, seconds):
        """An exact seek to ``seconds``, as the seek bar's (the local player's control channel)."""
        if self.loaded:
            self.backend.command("seek", float(seconds), "absolute+exact")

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

    def chapter_at(self, position):
        """The index in self.chapters (YouTube's, from yt-dlp) of the chapter playing at ``position``, -1 before
        the first."""
        return max((i for i, c in enumerate(self.chapters) if c["start"] <= position + 0.001), default=-1)

    def chapter_menu(self):
        """The video's chapters as Video ▸ Chapters lists them: [{start, end, title, index, selected}], the one
        playing selected (the local window lists mpv's)."""
        current = self.chapter_at(self.position or 0.0)
        return [{**c, "index": i, "selected": i == current} for i, c in enumerate(self.chapters)]

    def select_chapter(self, index):
        """Its chapter's start, exactly, with its number and title on the picture."""
        chapters = self.chapters
        if not self.loaded or not 0 <= index < len(chapters):
            return
        self.backend.command("seek", chapters[index]["start"], "absolute+exact")
        self.show_text(f"Chapter {index + 1}/{len(chapters)} · {osd_literal(chapters[index]['title'])}")

    def step_chapter(self, step):
        """PgUp / PgDn over the video's chapters (YouTube's, from yt-dlp), as mpv steps them."""
        if not self.loaded:
            return
        chapters = self.chapters
        if not chapters:
            self.show_text("No chapters")
            return
        position = self.position or 0.0
        current = self.chapter_at(position)
        if step < 0 and current >= 0 and position - chapters[current]["start"] > self.CHAPTER_SEEK_THRESHOLD:
            target = current
        else:
            target = current + step
        if target >= len(chapters):
            return                  # mpv would end the video; a stream keeps playing
        self.select_chapter(max(0, target))

    def follow_chapter(self):
        """The position moved into another chapter (YouTube's): a page that shows the chapter playing (Video's
        Chapters row, the chapters' tick) is drawn again."""
        current = self.chapter_at(self.position or 0.0)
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
        if not self.loaded:
            return
        if forward:
            self.backend.command("frame-step")
            QTimer.singleShot(100, self, self._show_frame)
        else:
            # Stepping back decodes from the previous keyframe (slow on long-GOP
            # UHD HEVC); report the frame once mpv finished (playback-restart).
            self._frame_back = True
            self.show_text("Stepping back…", 1500)
            self.backend.command("frame-back-step")
            QTimer.singleShot(2500, self, lambda: self._show_frame() if self._frame_back else None)

    def _show_frame(self):
        self._frame_back = False
        self.query("estimated-frame-number", lambda frame: self.query(
            "time-pos", lambda pos: self.show_text(f"Frame {frame if frame is not None else '?'} · {precise_clock(pos)}")))

    def show_text(self, text, ms=2000):
        """Transient feedback on mpv's OSD (Qt widgets cannot draw over the video)."""
        if self.backend.connected:
            self.backend.command("show-text", text, int(ms))

    def toggle_pause(self):
        if self.loaded:
            self.backend.command("cycle", "pause")

    def seek_relative(self, seconds):
        """Forward (or back) by ``seconds`` to that very time, as the seek bar and the chapters seek:
        the keys, the wheels and the buttons land where they say, never on a key frame up to its
        interval away (mpv's relative seeks go to key frames unless asked to be exact)."""
        # mpv rejects seeks while idle or opening; that is not a playback error.
        if self.loaded:
            self.backend.command("seek", seconds, "relative+exact")

    def _seek(self):
        if self.duration:
            self.backend.command("seek", self.seek.value() / 10000 * self.duration, "absolute+exact")
