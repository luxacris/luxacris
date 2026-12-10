# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Subtitles, the YouTube player's audio tracks and the track list: captions on and off, the second subtitles, the
subtitle mode, the subtitle delay, the text style, subtitles clear of the console, ASS headers, subtitle files."""
from PySide6.QtCore import QLocale, QTimer
from PySide6.QtWidgets import QFileDialog

from . import subtitle_size, subtitle_text, youtube_audio
from .local_media import SUBTITLE_MODES, choose_subtitle
from .player_ui import AS_ON_YOUTUBE, delay_text, osd_literal
from .subtitles import caption_choice, caption_track, not_offered
from .view_math import (is_image_subtitle, lifted_subtitles, lowest_position, next_choice, secondary_choices,
                        subtitle_kind)

# What the Subtitle mode's row says of a video whose subtitles are still to be started: its tracks not read yet.
WAITING = "waiting for its tracks"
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
        # Subtitles ▸ Text style (a subtitle_text.Style), kept the same way, sent with the size (place_subtitles).
        self.subtitle_text = subtitle_text.DEFAULT
        # Subtitles ▸ Subtitle mode, kept the same way (read in _restore): what starts a video's subtitles where
        # nothing else does (_apply_subtitle_mode), and what it did for the open video, (mode, outcome) for the
        # menus (subtitle_outcome); _auto_subtitle: the open video's subtitles are still to be started.
        self.subtitle_mode = 'auto'
        self.subtitle_outcome = None
        self._auto_subtitle = False
        # The YouTube player's playback sequence (a hand-over with its follows and its page's playlist, or the
        # window's own open with its playlist): the captions chosen in it, which its next videos start with
        # (_apply_subtitle_mode): None (none chosen: the mode decides), 'off', or (code, automatic captions)
        # (subtitles.caption_choice); written by the reading at the viewer's switch (captions_handed_over) and by every
        # pick, cleared by a Subtitle mode picked, ended with the sequence (end_caption_sequence). _handed_over: how
        # YouTube showed the captions of the video being handed over, which starts that video alone, exactly as
        # there, unless a pick for it comes first.
        self.captions_chosen = None
        self._handed_over = None
        # The main subtitles a reload of the video shows again (_tracks): a track's _identity, 'off', None for none.
        self.subtitle_preference = None
        # The second subtitles (Shift+S): the track shown at the top, or 'no' (the local player keeps it per file:
        # local_view); the name (second_name) the YouTube player's reload of its video shows again (_tracks).
        self.secondary_sid = 'no'
        self.secondary_preference = None
        self.external_subtitles = []
        self.restore_subtitle = False
        self.last_sid = None          # the local player's last main track, which its C turns on (local_app)
        # The YouTube player's: the video's last shown main track as mpv reports it (_main_shown), by _identity, which
        # C turns on; own_captions, the codes of the video's own caption tracks, which yt-dlp lists apart from its
        # automatic captions (None: not read).
        self.last_shown = None
        self.own_captions = None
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
        self.sound.track_picked(aid)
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
        """C, also the page's captions button: subtitles off, or on with the video's last shown track, else with the
        sequence's choice, else with the first language the Subtitles/CC page offers: a pick."""
        if self.subtitles.count() < 2:
            self.show_text("No subtitles")
            return
        if self.subtitles.currentData() not in (None, "no"):
            self.select_subtitle("no")
            return
        subs = [t for t in self.media_tracks if t.get("type") == "sub"]
        last = next((t["id"] for t in subs if self._identity(t) == self.last_shown), None)
        chosen = (caption_track(self.media_tracks, self.captions_chosen, own=self.own_captions)
                  if self.captions_chosen else None)
        groups = self.subtitle_menu()
        offered = next((row["id"] for row in groups["primary"] + groups["more"] if row["id"] not in (None, "no")), None)
        listed = [t["id"] for t in subs]
        self.select_subtitle(next((track for track in (last, chosen, offered) if track in listed), "no"))

    def cycle_subtitles(self):
        """S: the next subtitle track, then off: a pick."""
        if self.subtitles.count() > 1:
            self.select_subtitle(self.subtitles.itemData((self.subtitles.currentIndex() + 1) % self.subtitles.count()))
        else:
            self._show_subtitle()

    def select_subtitle(self, track_id, osd=True):
        """The YouTube player's one pick of the main subtitles, `track_id` or 'no' (both menus' rows, the page's,
        its captions button, C, S): shown (set_main), said (`osd`), and the video's and the sequence's choice even
        where it shows already (_subtitle_picked); a reload of the video shows it again."""
        self.set_main(track_id)
        self._subtitle_picked(track_id)
        self.subtitle_preference = self._identity(self._sub_track(track_id))
        if osd:
            self._show_subtitle()

    def set_main(self, track_id):
        """The main subtitles to `track_id` ('no': off), both players, in the order mpv takes: where it is the second
        subtitles' track the two swap, the second slot freed first (mpv refuses a track in two slots), then the old
        main shown second. The menu names mpv's main."""
        old = self.subtitles.currentData()
        swap = track_id not in (None, "no") and track_id == self.secondary_sid
        if swap:
            self.backend.set("secondary-sid", "no")
        self.backend.set("sid", track_id)
        if swap:
            # (the old main unknown where the menu moved first: the Advanced window's list)
            self.secondary_sid = old if old != track_id and self._sub_track(old) is not None else "no"
            if self.secondary_sid != "no":
                self.backend.set("secondary-sid", self.secondary_sid)
        self.subtitles.blockSignals(True)
        self.subtitles.setCurrentIndex(max(0, self.subtitles.findData(track_id)))
        self.subtitles.blockSignals(False)
        self.controls.sync()
        menu = getattr(self, "settings_menu", None)
        if menu is not None:
            menu.refresh_picture()     # an open Subtitles page names the track

    def _subtitle_picked(self, track_id):
        """A pick for the open video (select_subtitle): the mode stays out of it, and it is the sequence's choice for
        its next videos (a track without a language changes nothing there)."""
        self.subtitle_outcome = (self.subtitle_mode, "kept your choice" if self._auto_subtitle else "your choice")
        self._auto_subtitle = False
        self._handed_over = None        # (a pick while the handed-over video opens: that video's)
        choice = caption_choice(self._sub_track(track_id))
        if choice is not None:
            self.captions_chosen = choice

    def _sub_track(self, track_id):
        """The subtitle track `track_id` of the open video, or None ('no', not one of its tracks)."""
        return next((t for t in self.media_tracks if t.get("type") == "sub" and t.get("id") == track_id), None)

    @staticmethod
    def _identity(track):
        """A subtitle track as C and a reload find it again: its language, title and file, never its id (a reload's
        list may give the id another track); 'off' for none."""
        if track is None:
            return "off"
        return track.get("lang") or "", track.get("title") or "", track.get("external-filename") or ""

    def _main_shown(self, track_id):
        """mpv shows `track_id` as the main subtitles (its sid, its track list's main), whatever showed it (a pick, Load
        subtitles…, a reload's restore): the video's last shown track."""
        track = self._sub_track(track_id)
        if track is not None:
            self.last_shown = self._identity(track)

    def _not_offered(self, code):
        """Captions in `code` the open video does not offer here: said; what the Subtitle mode's row says."""
        name = not_offered(self.media_tracks, code)
        self.show_text(f"{osd_literal(name)} subtitles are not offered for this video here.")
        return f"{name} not offered here"

    def new_video_subtitles(self):
        """Another video opens (_new_video): no second subtitles, no last shown track, its own captions not read, and
        its subtitles still to be started once its tracks are read (_apply_subtitle_mode; the Subtitle mode's row says
        so meanwhile), from the window's sequence."""
        self.secondary_sid, self.secondary_preference = "no", None
        self.last_shown = self.own_captions = None
        self._auto_subtitle, self.subtitle_outcome = True, (self.subtitle_mode, WAITING)

    def captions_handed_over(self, captions):
        """A hand-over accepted (browser_bridge), its video still to open: a playback sequence of its own, the old one
        ended; `captions`, how YouTube showed that video's captions at the viewer's switch (None: not read), start it
        (_apply_subtitle_mode) and are the sequence's choice."""
        self.end_caption_sequence()
        self.captions_chosen = self._handed_over = captions

    def end_caption_sequence(self):
        """The playback sequence ends (a new hand-over, the window's own open, a release, a private hand-over's host or
        browser gone): the captions chosen in it, a reading not used yet and its tab's interface language (Windows'
        from here); the next video starts from the mode, or from its own hand-over's reading."""
        self.captions_chosen = self._handed_over = None
        self.account_language = QLocale.system().bcp47Name()

    # ---------------------------------------------------------------- the subtitle mode (both players)
    def set_subtitle_mode(self, mode):
        """Subtitles ▸ Subtitle mode: kept; a new mode applies from the next video (the YouTube player's next videos
        no longer keep the last choice), Off also turns them off now."""
        mode = mode if mode in SUBTITLE_MODES else "auto"
        self.subtitle_mode = mode
        self.settings.setValue("subtitles/mode", mode)
        if mode == "off" and self.loaded:
            self.select_subtitle("no")
            self.subtitle_outcome = (mode, "off for this video")     # the mode's own off, not a pick
        else:
            self.show_text(f"Subtitle mode: {SUBTITLE_MODES[mode]}"
                           + (f" · from the next {self.ITEM_NAME}" if self.loaded else ""))
        self.captions_chosen = None
        menu = getattr(self, "settings_menu", None)
        if menu is not None:
            menu.refresh_picture()     # an open Subtitles or Subtitle mode page shows it

    def _apply_subtitle_mode(self):
        """The open video's subtitles, once its tracks are read (_tracks), unless a pick was made for it: the handed-over
        video as YouTube showed them (exactly: its code and kind), the sequence's next videos with its choice (its
        language and script, a video's own track first), each off and said where the video has no such track; with no
        choice, the Subtitle mode's pick (local_media.choose_subtitle) for the account's language, then English. The
        outcome is recorded for the menus."""
        if (not self._auto_subtitle or not self.loaded or not self.media_tracks
                or self.backend.web and self.backend.ytdl_extracted is None):
            return      # (a web video's own captions come with yt-dlp's answer, read after its tracks: player_events)
        self._auto_subtitle = False
        shown, self._handed_over = self._handed_over, None
        wanted = shown if shown is not None else self.captions_chosen
        if wanted is None or not any(t.get("type") == "sub" for t in self.media_tracks):
            audio = next((t for t in self.media_tracks if t.get("type") == "audio" and t.get("selected")), {})
            choice = choose_subtitle(self.media_tracks, self.subtitle_mode, [self.account_language, "en"],
                                     audio.get("lang"))
            outcome = "no subtitles" if choice is None else "off for this video" if choice == "no" else choice
        else:
            choice = caption_track(self.media_tracks, wanted, exact=shown is not None, own=self.own_captions)
            outcome = AS_ON_YOUTUBE if shown is not None else "kept your choice"
            if choice is None:
                outcome, choice = self._not_offered(wanted[0]), "no"
        self.subtitle_outcome = (self.subtitle_mode, outcome)
        if choice is not None and choice != self.subtitles.currentData():
            self.set_main(choice)
            self.subtitle_preference = self._identity(self._sub_track(choice))   # a reload keeps it

    # ---------------------------------------------------------------- the second subtitles (Shift+S, both players)
    def secondary_tracks(self):
        """The tracks the second subtitles can show (view_math.secondary_choices: never the main one), in the order
        of the Subtitles/CC page (subtitles.subtitle_menu: its languages, then More languages)."""
        groups = self.subtitle_menu()
        order = {row["id"]: n for n, row in enumerate(groups["primary"] + groups["more"])}
        tracks = {t["id"]: t for t in self.media_tracks if t.get("type") == "sub"}
        ids = secondary_choices(self.media_tracks, self.subtitles.currentData())
        return [tracks[i] for i in sorted(ids, key=lambda i: order.get(i, len(order)))]

    def second_track(self):
        """The track the second subtitles show, or None."""
        return self._sub_track(self.secondary_sid)

    def second_name(self, track, short=False):
        """A track of the second subtitles as their page, their row (`short`) and the OSD name it: as the Subtitles/CC
        page does."""
        return self.subtitle_name(track["id"])

    def set_secondary(self, track_id, osd=True):
        """The second subtitles: `track_id` at the top, beside the main subtitles, or 'no'; said (`osd`). False where
        no video is open or it has no such track."""
        track = self._sub_track(track_id)
        if not self.loaded or track is None and track_id != "no":
            return False
        self.secondary_sid = track_id
        self.backend.set("secondary-sid", self.secondary_sid)
        if osd:
            self.show_text(f"Second subtitles: {osd_literal(self.second_name(track))}" if track is not None
                           else "Second subtitles off")
        menu = getattr(self, "settings_menu", None)
        if menu is not None:
            menu.refresh_picture()     # an open Subtitles or Second subtitles page shows it
        return True

    def cycle_secondary(self):
        """Shift+S: the next track of the second subtitles, then off."""
        if not self.loaded:
            return
        choices = [t["id"] for t in self.secondary_tracks()]
        if not choices and self.secondary_sid == "no":
            self.show_text("No other subtitle track")
            return
        self.set_secondary(next_choice(choices, self.secondary_sid))

    # ---------------------------------------------------------------- the text style (both players)
    def change_subtitle_text(self, name):
        """Subtitles ▸ Text style's change `name` (subtitle_text.CHANGES), from both players' menus and the page's
        menu: kept and sent at once; an open Subtitles or Text style page shows it."""
        self.subtitle_text = subtitle_text.change(self.subtitle_text, name)
        subtitle_text.save(self.settings, self.subtitle_text)
        self.place_subtitles()
        menu = getattr(self, "settings_menu", None)
        if menu is not None:
            menu.refresh_picture()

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
        position held here and where the playing subtitles show: quick picks add up. A change of the size says so
        (subtitle_size_chosen: the YouTube player orders YouTube's caption size against it, BrowserBridge)."""
        change = subtitle_size.change(self.subtitle_style, name, self.lowest_position())
        self.set_subtitle_style(**change)
        if 'scale' in change:
            self.subtitle_size_chosen.emit()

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
        """Send the size (the second subtitles' too) and what subtitle_placement() asks for, In black bars
        (sub-ass-force-margins, styled subtitles in the window) and the text style: mpv's own until one is chosen,
        once sent always sent, so a change back resets it (fresh: a new mpv has none of it)."""
        if fresh:
            self._subtitles_sent = {}
        if not self.backend.connected:
            return
        scale, position, in_bars = self.subtitle_style
        props = {"sub-scale": scale, "secondary-sub-scale": scale, **self.subtitle_placement(position, in_bars),
                 "sub-ass-force-margins": in_bars}
        style = subtitle_text.properties(self.subtitle_text)
        if self.subtitle_text != subtitle_text.DEFAULT or style.keys() & self._subtitles_sent.keys():
            props.update(style)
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
        """The Advanced window's Subtitles list changed by the viewer: a pick."""
        track = self.subtitles.currentData()
        if track is not None:
            self.select_subtitle(track)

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
                if track.get("selected") and track.get("main-selection", 0) == 0:   # the main, not the second
                    selected = track["id"]
        self.subtitles.setCurrentIndex(max(0, self.subtitles.findData(selected)))
        self.subtitles.blockSignals(False)
        self._main_shown(selected)
        if self.restore_subtitle and self.subtitle_preference:
            # a reload's: the main track again, by identity, else off and said (a loaded file comes back later)
            wanted = self.subtitle_preference
            track = "no" if wanted == "off" else next(
                (t["id"] for t in tracks if t.get("type") == "sub" and self._identity(t) == wanted), None)
            if track is not None:
                self.restore_subtitle = False
                self.backend.set("sid", track)
            elif not wanted[2]:
                self.restore_subtitle = False
                self.subtitle_outcome = (self.subtitle_mode, self._not_offered(wanted[0]))
        if self.secondary_preference:
            # a reload of the YouTube player's video: its second subtitles again, by their name (the ids may differ)
            track = next((t for t in self.secondary_tracks() if self.second_name(t) == self.secondary_preference), None)
            if track is not None:
                self.secondary_preference = None
                self.set_secondary(track["id"], osd=False)
        # A Dolby Vision profile decides the display filter (profile 5 keeps its RPU).
        self.display.apply()
        self.display_changed()      # the Dolby Vision row names the video's profile
        self._apply_subtitle_mode()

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
