# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The playback commands: what the keys do and their OSD texts, the wheel over the picture,
volume, mute, Compare, chapters, frame steps, pause and seeking."""
from PySide6.QtCore import Qt, QTimer

from . import subtitle_size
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
                'compare': self.toggle_compare, 'fullscreen': self.toggle_fullscreen,
                'theater': self.toggle_theater, 'info': self.toggle_info, 'on_top': self.toggle_on_top}[action]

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
        self.show_text(f"Volume {self.volume.value()} %", 1000)

    def toggle_mute(self):
        self.mute.click()
        self.show_text("Mute" if self.mute.isChecked() else "Sound on", 1000)

    def toggle_compare(self):
        self.compare.click()
        self.show_text("Original" if self.compare.isChecked() else "Processed")

    CHAPTER_SEEK_THRESHOLD = 5.0    # mpv's chapter-seek-threshold: further in, back is this chapter's start

    def step_chapter(self, step):
        """PgUp / PgDn over the video's chapters (YouTube's, from yt-dlp), as mpv steps them."""
        if not self.loaded:
            return
        chapters = self.chapters
        if not chapters:
            self.show_text("No chapters")
            return
        position = self.position or 0.0
        current = max((i for i, c in enumerate(chapters) if c["start"] <= position + 0.001), default=-1)
        if step < 0 and current >= 0 and position - chapters[current]["start"] > self.CHAPTER_SEEK_THRESHOLD:
            target = current
        else:
            target = current + step
        if target >= len(chapters):
            return                  # mpv would end the video; a stream keeps playing
        target = max(0, target)
        self.backend.command("seek", chapters[target]["start"], "absolute+exact")
        self.show_text(f"Chapter {target + 1}/{len(chapters)} · {osd_literal(chapters[target]['title'])}")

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
