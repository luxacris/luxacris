# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Subtitles, the YouTube player's audio tracks and the track list: captions on and off, the subtitle delay,
subtitles clear of the console, ASS headers, subtitle files."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog

import time

from . import subtitle_size, youtube_audio
from .player_ui import delay_text, osd_literal
from .view_math import is_image_subtitle, lifted_subtitles, lowest_position, subtitle_kind

# Subtitle codecs that are ASS as written, with a header of their own (read_subtitle_header): every other
# track (plain text mpv converts, WebVTT, images) has none, and mpv answers "unavailable" for it
ASS_SUBTITLES = frozenset({"ass", "ssa"})


class SubtitlesMixin:
    """Subtitles and tracks. A part of PlayerWindow (app.py)."""

    def _init_subtitles(self):
        """The subtitles' state on a new window (PlayerWindow.__init__)."""
        # The console's height over the bottom of the picture while it shows (0 hidden): the
        # main subtitles rise clear of it (place_subtitles, local-player-design 11.19).
        self.console_lift = 0
        self._subtitles_sent = {}
        # Subtitles ▸ Size and position (a subtitle_size.Style), kept in the player's settings for all its videos
        # (read in _restore); the local player's view feature sends it with its text style (place_subtitles).
        self.subtitle_style = subtitle_size.DEFAULT
        # Beside the size: when it was last chosen (ms; in the player, or a YouTube size taken: when YouTube saved
        # it; 0 before any) and the YouTube step taken last (None before any), which order a YouTube size against
        # the player's own (take_youtube_size); kept with the size (read in _restore).
        self.size_chosen, self.youtube_step = 0, None
        self.subtitle_preference = None
        self.external_subtitles = []
        self.restore_subtitle = False
        self.last_sid = None          # C turns subtitles back on with this track
        # The YouTube player's audio tracks of the video (youtube_audio.tracks; None until yt-dlp's answer is
        # read), and the one asked for it (a KEY: the page's at the hand-off, a pick; None: YouTube's default),
        # which a reload of the video asks yt-dlp for (load_options).
        self.audio_tracks = None
        self.audio_language = None

    def subtitle_name(self, track_id):
        """A subtitle track as the gear menu names it (subtitles.subtitle_menu: 'English',
        'English · Original'), else as the Advanced list does."""
        groups = self.subtitle_menu()
        name = next((t["name"] for t in groups["primary"] + groups["more"] if t["id"] == track_id), None)
        if name:
            return name
        index = self.subtitles.findData(track_id)
        return self.subtitles.itemText(index) if index >= 0 else f"Subtitle {track_id}"

    def set_audio_tracks(self, tracks):
        """The video's audio tracks, read from yt-dlp's answer: an open Audio page shows them (a new track list
        re-renders it through display_changed)."""
        self.audio_tracks = tracks
        menu = getattr(self, "settings_menu", None)
        if menu is not None:
            menu.refresh_picture()      # an open Audio or Track page

    def select_audio_track(self, key):
        """The Track page's pick and A: the audio track `key` of the video plays from here on. mpv switches to
        the track of its best format, with no reload (the picture, the time and the quality go on), the track
        list is read again for the menus, and a reload of the video asks yt-dlp for it. False where the video
        has no such track, or mpv lists none of its formats."""
        track = next((t for t in self.audio_tracks or () if t["key"] == key), None)
        aid = youtube_audio.mpv_id(track, self.media_tracks) if track is not None else None
        if aid is None:
            return False
        self.audio_language = key or None
        self.backend.set("aid", aid)
        self._drops_restart()       # another audio track: mpv resyncs it without a seek
        self.backend.command("get_property", "track-list")
        self.show_text("Audio: " + osd_literal(youtube_audio.name(track)))
        return True

    def cycle_audio_tracks(self):
        """A: the next audio track of the video; with none to pick, what plays."""
        tracks = self.audio_tracks or []
        if not tracks:
            current = youtube_audio.value(self)
            self.show_text(youtube_audio.NO_TRACKS if current == "None" else "Audio: " + osd_literal(current))
            return
        now = youtube_audio.playing(self)
        index = tracks.index(now) if now in tracks else -1
        self.select_audio_track(tracks[(index + 1) % len(tracks)]["key"])

    def _show_subtitle(self):
        track = self.subtitles.currentData()
        self.show_text("Subtitles off" if track in (None, "no")
                       else "Subtitles: " + osd_literal(self.subtitle_name(track)))

    def toggle_captions(self):
        """C: subtitles off, or back on with the last track."""
        if self.subtitles.count() < 2:
            self.show_text("No subtitles")
            return
        current = self.subtitles.currentData()
        if current not in (None, "no"):
            self.last_sid = current
            self.subtitles.setCurrentIndex(0)
        else:
            self.subtitles.setCurrentIndex(max(1, self.subtitles.findData(self.last_sid)))
        self._show_subtitle()

    def cycle_subtitles(self):
        """S: the next subtitle track, then off."""
        if self.subtitles.count() > 1:
            self.subtitles.setCurrentIndex((self.subtitles.currentIndex() + 1) % self.subtitles.count())
        self._show_subtitle()

    def subtitle_delay(self):
        """Seconds; the sub_delay model sends it to mpv."""
        return round(self.sub_delay.value(), 1)

    def set_subtitle_delay(self, seconds, osd=True):
        """The Subtitle delay page (gear menus, the browser's menu) and Z / X; it stays for
        the next files this session."""
        self.sub_delay.setValue(round(seconds, 1))
        if osd:
            self.show_text(f"Subtitle delay {delay_text(self.subtitle_delay())}")
        menu = getattr(self, "settings_menu", None)
        if menu is not None:
            menu.refresh_picture()     # an open Subtitles or Subtitle delay page shows it

    def nudge_subtitle_delay(self, seconds):
        self.set_subtitle_delay(self.subtitle_delay() + seconds)

    # ---------------------------------------------------------------- subtitles clear of the console
    def console_covers(self, height):
        """The console now covers ``height`` px of the picture's bottom (0: hidden): the main
        subtitles rise above it, as YouTube raises its captions, and come back down when it
        hides (player_ui.Controls reports every show, hide and resize)."""
        if height != self.console_lift:
            self.console_lift = height
            self.place_subtitles()

    def subtitle_track(self):
        """The main subtitle track: the one the subtitle menu names (chosen, mpv may not have
        said so yet), else the one mpv's track-list shows (selected, not the second subtitles):
        the menu reads Off for a moment while a track mpv already shows is being added."""
        subs = [t for t in self.media_tracks if t.get("type") == "sub"]
        chosen = self.subtitles.currentData()
        return (next((t for t in subs if t.get("id") == chosen), None)
                or next((t for t in subs if t.get("selected") and t.get("main-selection", 0) == 0), None))

    def set_subtitle_style(self, osd=True, **change):
        """Subtitles ▸ Size and position (subtitle_size.styled: scale, position, in_bars), both players, from the
        keys, the gear menus and the page's menu: kept, placed at once and said; an open Subtitles or Size and
        position page shows it."""
        self.subtitle_style, text, ms = subtitle_size.styled(self.subtitle_style, self.lowest_position(), **change)
        subtitle_size.save(self.settings, self.subtitle_style)
        self.place_subtitles()
        if osd:
            self.show_text(text, *(() if ms is None else (ms,)))
        menu = getattr(self, "settings_menu", None)
        if menu is not None:
            menu.refresh_picture()

    def lowest_position(self):
        """The lowest position the playing subtitles show at, by their kind (view_math.lowest_position)."""
        return lowest_position(is_image_subtitle(self.subtitle_track()))

    def change_subtitle_style(self, name):
        """A key's or a row's change of Size and position by its name (subtitle_size.CHANGES), from the size and
        position held here and where the playing subtitles show: quick picks add up. A new size is chosen now."""
        change = subtitle_size.change(self.subtitle_style, name, self.lowest_position())
        if 'scale' in change:
            self._size_chosen(int(time.time() * 1000), self.youtube_step)
        self.set_subtitle_style(**change)

    def take_youtube_size(self, step, written):
        """The caption size chosen in YouTube's caption options, read by the page at a handoff: its step
        (subtitle_size.YOUTUBE_SIZES) and when YouTube last saved its caption options, both or neither (None: none
        read, nothing changes). A step other than the one taken last, saved after the size here was last chosen,
        becomes the size, within the player's range; any other leaves it: another caption option changed (the same
        step), a choice older than the size here, another browser's older one."""
        if step is None or step == self.youtube_step or written <= self.size_chosen:
            return
        self._size_chosen(written, step)
        self.set_subtitle_style(osd=False, scale=subtitle_size.youtube_scale(step))

    def _size_chosen(self, when, step):
        self.size_chosen, self.youtube_step = when, step
        self.settings.setValue(subtitle_size.CHOSEN_KEY, when)
        if step is not None:
            self.settings.setValue(subtitle_size.YOUTUBE_KEY, step)

    def subtitle_placement(self, position, in_bars):
        """sub-pos and sub-margin-y: the viewer's position (and In black bars), lifted clear of
        the console while it shows (view_math.lifted_subtitles)."""
        dims = self.osd_dimensions or {}
        height = self.video.height()
        ratio = dims["h"] / height if dims.get("h") and height else 1.0   # osd-dimensions are device px
        return lifted_subtitles(position, in_bars, subtitle_kind(self.subtitle_track()), self.console_lift, height,
                                (dims.get("mt") or 0) / ratio, (dims.get("mb") or 0) / ratio)

    HEADER_RETRY_MS = 250   # an ASS track whose header mpv cannot give yet is read again this much later
    HEADER_TRIES = 12

    def read_subtitle_header(self, tries=None):
        """The main subtitle track's ASS header (sub-ass-extradata), read on every change of track or
        track list for its colours over SDR video (DisplayIntegration.subtitle_header, design 11.13); an
        answer to an older read is dropped. Only an ASS track (ASS_SUBTITLES) has a header: for no track or
        any other nothing is asked (mpv would answer "unavailable"). mpv answers "unavailable" while the track it lists is
        not open (a track list that arrives before the selection): an ASS track is read again,
        HEADER_TRIES times at most, HEADER_RETRY_MS apart."""
        if tries is None:
            self._header_reads = getattr(self, "_header_reads", 0) + 1
            tries = self.HEADER_TRIES
        serial = self._header_reads
        track = self.subtitle_track()
        if track is None or str(track.get("codec") or "").lower() not in ASS_SUBTITLES:
            # no subtitles, or not ASS: no header to read (mpv answers "unavailable")
            self.display.subtitle_header(None)
            return
        if self.backend.connected and not self._closing:
            self.query("sub-ass-extradata", lambda header: self._subtitle_header(header, serial, tries))

    def _subtitle_header(self, header, serial, tries):
        if serial != self._header_reads:
            return
        track = self.subtitle_track()
        if (header is None and tries > 1 and track is not None
                and str(track.get("codec") or "").lower() in ASS_SUBTITLES):
            QTimer.singleShot(self.HEADER_RETRY_MS, self,
                              lambda: serial == self._header_reads and self.read_subtitle_header(tries - 1))
            return
        self.display.subtitle_header(header)

    def place_subtitles(self, fresh=False):
        """Send the size and what subtitle_placement() asks for, and In black bars (sub-ass-force-margins, styled
        subtitles in the window), as the local player's view feature does (fresh: a new mpv has none of it)."""
        if fresh:
            self._subtitles_sent = {}
        if not self.backend.connected:
            return
        scale, position, in_bars = self.subtitle_style
        props = {"sub-scale": scale, **self.subtitle_placement(position, in_bars), "sub-ass-force-margins": in_bars}
        for key, value in props.items():
            if self._subtitles_sent.get(key) != value:
                self.backend.set(key, value)
                self._subtitles_sent[key] = value

    def open_subtitle(self):
        if not self.loaded:
            self._error("Open a video before adding subtitles.")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Load subtitles", "", self.SUBTITLE_FILTER)
        if path:
            if path not in self.external_subtitles:
                self.external_subtitles.append(path)
            self.backend.command("sub-add", path, "select")

    def _subtitle_changed(self):
        track = self.subtitles.currentData()
        if track is not None:
            self.subtitle_preference = (self.subtitles.currentText(), track == "no")
            self.backend.set("sid", track)

    def _tracks(self, tracks):
        self.media_tracks = tracks
        video = next((t for t in tracks if t.get("type") == "video" and t.get("selected")), {})
        self.dv_profile = video.get("dolby-vision-profile")
        dither_changed = False
        if video:
            if self.video_codec and (video.get("codec"), video.get("id")) != (self.video_codec, self.video_track):
                self._reset_rca_auto()   # another video track: its bitrate is another stream's
            self.video_codec, self.video_track = video.get("codec"), video.get("id")
            dither_changed = self._set_fps(video.get("demux-fps") or self.video_fps)
        # codec, bitrate tags and DV profile feed both Auto choices
        self._video_format_changed(force=dither_changed)
        self.subtitles.blockSignals(True)
        self.subtitles.clear()
        self.subtitles.addItem("Off", "no")
        selected = "no"
        for track in tracks:
            if track.get("type") == "sub":
                self.subtitles.addItem(self.track_label(track), track["id"])
                if track.get("selected"):
                    selected = track["id"]
        self.subtitles.setCurrentIndex(max(0, self.subtitles.findData(selected)))
        self.subtitles.blockSignals(False)
        if self.restore_subtitle and self.subtitle_preference:
            name, off = self.subtitle_preference
            index = 0 if off else self.subtitles.findText(name)
            if index >= 0:
                self.restore_subtitle = False
                self.backend.set("sid", self.subtitles.itemData(index))
        # A Dolby Vision profile decides the display filter (profile 5 keeps its RPU).
        self.display.apply()
        self.display_changed()      # the Dolby Vision row names the video's profile

    def track_label(self, track):
        text = " · ".join(str(x) for x in (track.get("lang"), track.get("title")) if x)
        return text or f"Subtitle {track['id']}"

    def subtitle_menu(self):
        """The Subtitles/CC rows (subtitles.subtitle_menu). "No subtitles for this video" is said only of
        a loaded video whose tracks have been read (a file always lists its video or audio track):
        while it opens (a YouTube video being read), before mpv's track list follows its load, and with
        no video, the rows say nothing of the kind. The same rows are the same object (the browser
        bridge tells a change by identity); a load and a new track list make new ones."""
        from .subtitles import NO_SUBTITLES, subtitle_menu
        cached = getattr(self, '_subtitle_menu_cache', None)
        key = (self.account_language, self.original_language, bool(self.loaded))
        if not cached or cached[0] is not self.media_tracks or cached[1] != key:
            groups = subtitle_menu(self.media_tracks, *key[:2])
            if not (self.loaded and self.media_tracks):
                groups = {**groups, 'primary': [row for row in groups['primary'] if row['name'] != NO_SUBTITLES]}
            self._subtitle_menu_cache = (self.media_tracks, key, groups)
        return self._subtitle_menu_cache[2]
