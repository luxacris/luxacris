# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The I overlay (Playback info, design 10 R3) and the Advanced stats line: the signal path's
lines, frame counts and GPU times."""
from pathlib import Path
import time

from PySide6.QtCore import QTimer

from . import gpu_api, picture_status, player_log, quality_tiers, win_window, youtube_audio
from .pixel_formats import EL_AFTER, EL_FEL_D3D11_REASON, layer_reason
from . import design_tokens as T
from .player_ui import ON_STYLE, PICTURE_TIPS, osd_literal
from .local_media import NO_LANGUAGE, channel_label, codec_label
from .subtitles import language, language_name


class InfoMixin:
    """The I overlay and the stats line. A part of PlayerWindow (app.py)."""

    # ------------------------------------------------------------ the I overlay (Playback info)
    INFO_INTERVAL_MS = 1000

    def _init_info(self):
        """Playback info's state on a new window (PlayerWindow.__init__)."""
        # The I overlay (Playback info, design 10 R3): on mpv's OSD, refreshed every INFO_INTERVAL_MS.
        self.info_visible = False
        self.info_timer = QTimer(self)
        self.info_timer.setInterval(self.INFO_INTERVAL_MS)
        self.info_timer.timeout.connect(self._show_info)
        # Playback info's live numbers: mpv's frame counters of this file (picture_status.FRAME_COUNTERS,
        # read with each refresh) and the GPU time of a rendered frame (the overlay's vo-passes reads)
        self.frame_counts = {}
        self.info_gpu_ms = None
        self._layer_said = {}            # plugin -> the layer reason said for this file (_layer_notes)
        self._info_font = picture_status.OSD_FONT_SIZE   # the OSD's font size while the overlay shows
        # The Playback log's record of dropped frames (picture_status.DROPS_TEXT): read every DROPS_INTERVAL_MS
        # while a video plays; the counts last read (None: the next read only starts the count again), the
        # count's run (one more with each _drops_restart: a reply asked for in an earlier run counts nothing),
        # the monotonic time until which reads only start it again, the lines written since the file loaded and
        # the latest DROPS_LATEST of them (Save diagnostics: they stay out of backend.last_log)
        self.drops_timer = QTimer(self)
        self.drops_timer.setInterval(self.DROPS_INTERVAL_MS)
        self.drops_timer.timeout.connect(self._query_drops)
        self._drops_seen = None
        self._drops_seen_at = None       # when mpv was asked for the counts last read (time.monotonic())
        self._drops_run = 0
        self._drops_quiet = 0.0
        self._drops_lines = 0
        self.drops_latest = []

    def _forget_video_info(self):
        """A new file, or none (_forget_video): the layer reasons said for the last file, and its drop record
        (it starts again once the next file has loaded: _drops_start)."""
        self._layer_said = {}
        self._drops_seen = None
        self._drops_seen_at = None
        self._drops_quiet = 0.0
        self._drops_lines = 0
        self.drops_latest = []

    # ------------------------------------------------------------ the Playback log's record of dropped frames
    DROPS_INTERVAL_MS = 2000
    DROPS_LATEST = 10
    # After a change of the player's own (a seek, the output made again, the refresh rate, full screen, play after
    # a pause, another audio track) mpv drops frames while it catches up: those are not the picture stuttering. The reads of the next
    # DROPS_SETTLE_S only start the count again (Windows switching the TV's mode takes a few seconds).
    DROPS_SETTLE_S = 5.0
    # A line names the programs that came to the front from DROPS_FRONT_LEAD_S before mpv was asked for the counts
    # the rise is counted from, until it was asked for the counts that show it: the picture is held first, mpv
    # drops frames for it after. Counted from the asking, not from when a reply is handled: a busy GUI thread
    # handles a reply late, and a window that came to the front meanwhile came after those frames.
    DROPS_FRONT_LEAD_S = 1.0

    def _drops_start(self):
        """A file has loaded: its counters are read from now on, after the settling time, and the programs
        that come to the front are noted (win_window.watch_front; once for the process)."""
        self._drops_restart()
        self.drops_timer.start()
        win_window.watch_front()

    def _drops_restart(self):
        """A change of the player's own (DROPS_SETTLE_S): the count starts again once it has settled, from
        counts asked for after the change."""
        self._drops_seen = None
        self._drops_seen_at = None
        self._drops_run += 1
        self._drops_quiet = time.monotonic() + self.DROPS_SETTLE_S

    def _query_drops(self):
        """mpv's counters and the position in one request, while a video plays (paused, the counters stand); no
        file loaded: the reads stop until the next one has loaded."""
        if not self.loaded:
            self.drops_timer.stop()
            return
        if self.paused or not self.backend.connected:
            return
        asked = time.monotonic()
        request = self.backend.command("expand-text", picture_status.DROPS_TEXT)
        if request is not None:
            source, run = self.source, self._drops_run
            self._requests[request] = lambda text: self._drops_read(text, source, asked, run)

    def _drops_read(self, text, source, asked, run):
        """A rise since the last read is one line in the Playback log (picture_status.drops_line). `asked`: when
        mpv was asked for these counts: counts asked for in the settling time only start the count, whenever
        their reply is handled, and counts asked for before the count last started again (`run` is not the
        count's run any more: _drops_restart) count nothing: they hold the frames of before that change. A reply
        that failed leaves the count, and the time it was asked for."""
        if source != self.source or run != self._drops_run or text is None:
            return
        counts, position = picture_status.drops_read(text)
        before, since = self._drops_seen, self._drops_seen_at
        self._drops_seen, self._drops_seen_at = counts, asked
        counting = before is not None and asked >= self._drops_quiet
        self._film_keeping_up(position, asked, counting)     # film in 3:2 pulldown: are its filters keeping up?
        if not counting:
            return                      # the count starts (again) here
        front = win_window.front_changes(since - self.DROPS_FRONT_LEAD_S, asked)
        line = picture_status.drops_line(before, counts, position, front)
        if not line:
            return
        self._drops_lines += 1
        if self._drops_lines <= picture_status.DROPS_LINES:
            self._drops_note(line, picture_status.drops_line(before, counts, position, front, named=False))
        elif self._drops_lines == picture_status.DROPS_LINES + 1:
            self._drops_note(picture_status.DROPS_MORE)

    def _drops_note(self, line, unnamed=None):
        """In the Playback log, not in last_log (backend.note_apart), and among the latest for Save diagnostics:
        there as ``unnamed``, the line without another program's name (the file names no program the user runs)."""
        self.backend.note_apart(line)
        self.drops_latest = (self.drops_latest + [unnamed or line])[-self.DROPS_LATEST:]

    def toggle_info(self):
        self.set_info(not self.info_visible)

    def set_info(self, visible):
        """The I key, the control-bar button, the context menu and the browser's button."""
        if bool(visible) == self.info_visible:
            return
        self.info_visible = bool(visible)
        self.info_button.setStyleSheet(ON_STYLE if self.info_visible else '')
        if self.info_visible:
            self._info_opened()
            self._info_backdrop(True)
            self._show_info()
            self.info_timer.start()
        else:
            self.info_timer.stop()
            self.show_text("", 0)
            self._info_backdrop(False)
            self._info_font_size(picture_status.OSD_FONT_SIZE)

    # The overlay is mpv's OSD text: while it shows, the OSD draws one box fitted to its lines
    # (background-box) in the console's ink (design_tokens.INFO_BACKDROP at INFO_BACKDROP_ALPHA),
    # its padding the shadow offset; mpv's own style (OSD_STYLE) again once it closes.
    INFO_BACKDROP = {"osd-border-style": "background-box",
                     "osd-back-color": T.mpv_colour(T.INFO_BACKDROP, T.INFO_BACKDROP_ALPHA),
                     "osd-shadow-offset": 12}
    OSD_STYLE = {"osd-border-style": "outline-and-shadow",
                 "osd-back-color": T.mpv_colour(T.MPV_OSD_BACK, T.MPV_OSD_BACK_ALPHA), "osd-shadow-offset": 0}

    def _info_backdrop(self, shown):
        if self.backend.connected:
            for name, value in (self.INFO_BACKDROP if shown else self.OSD_STYLE).items():
                self.backend.set(name, value)

    def _info_opened(self):
        """The overlay just opened: the passes read before are not this frame's (fetched again)."""
        self._forget_passes()

    def _show_info(self):
        # The output part is the observed video-target-params (display.target). The
        # rendered frame's passes (libplacebo's tone map with its peaks) are fetched
        # on demand while the overlay shows, once per refresh, never observed.
        if self.info_visible:
            if self.loaded and self.video_params and time.monotonic() >= self._passes_after:
                generation, asked = self._passes_generation, time.monotonic()
                self.query("vo-passes", lambda data: self._info_passes(data, generation, asked))
            if self.loaded and self.video_params:
                self._query_frame_counts()
            self._put_info()

    def _put_info(self):
        """The overlay's lines on the OSD, its font shrunk while they would not fit the window's height."""
        lines, size = picture_status.info_layout(self.info_rows(), self.osd_dimensions)
        self._info_font_size(size)
        self.show_text("\n".join(lines), self.INFO_INTERVAL_MS + 500)

    def _info_font_size(self, size):
        # a smaller size is set again with each refresh: a restarted mpv starts at OSD_FONT_SIZE
        if self.backend.connected and (size != self._info_font or size != picture_status.OSD_FONT_SIZE):
            self.backend.set("osd-font-size", size)
        self._info_font = size

    def _query_frame_counts(self):
        """mpv's dropped and late frame counters in one request: expand-text gives '' for one
        mpv does not have now (a failed get_property would go to the Playback log every second)."""
        request = self.backend.command("expand-text", picture_status.FRAME_COUNT_TEXT)
        if request is not None:
            source = self.source
            self._requests[request] = lambda text: self._frame_counts(text, source)

    def _frame_counts(self, text, source):
        if source == self.source:       # a failed request (None) knows nothing: no counts
            self.frame_counts = picture_status.frame_counts(text) if text is not None else {}

    # A frame rendered after a change: vo-passes describes the last rendered frame, so a
    # read sent right after a change (a new file's first frame, a shader or display
    # setting) could still describe the old picture.
    PASSES_SETTLE_S = 0.3

    def _forget_passes(self, settle=False):
        """Drop the rendered passes and any reply still on its way (a new file:
        the previous film's tone map must not show for this one). `settle`: what
        mpv renders just changed, so the next read waits PASSES_SETTLE_S."""
        self.display.passes = None
        self.display.ahead_state = None  # nor how Measure scenes ahead stood (read with the next passes)
        self.info_gpu_ms = None          # the chain rendered before is not this frame's
        self._passes_generation += 1
        self._tier_since = time.monotonic()     # Fit to this GPU reads only samples rendered after this
        self._redraw_forget()                   # and the redraw list afresh (one renewed before is kept)
        if settle:
            self._passes_after = time.monotonic() + self.PASSES_SETTLE_S
            # read them again as soon as the frame settled, not at the next overlay refresh
            QTimer.singleShot(int(self.PASSES_SETTLE_S * 1000) + 20, self, self._passes_settled)
            self._schedule_passes()

    def _passes_settled(self):
        if self._closing:
            return      # closed while it waited
        if self.info_visible and self.display.passes is None and time.monotonic() >= self._passes_after:
            self._show_info()

    def _info_passes(self, data, generation=None, asked=None):
        if generation is not None and generation != self._passes_generation:
            return      # asked before the file changed
        newest = self._tier_newest(asked, self._tier_counted_at)
        self._cost_from(data, asked)   # the doubler's timing comes with the overlay's passes
        if newest < quality_tiers.MIN_SAMPLES or not self._redraw_unknown():
            self.info_gpu_ms = self._info_gpu_ms(data, asked, newest)
        passes = picture_status.pass_names(data)
        self.display.read_scene_ahead()     # with the passes: whether their frame had its scene's values
        if self._layer_passes(passes):
            return      # Chroma and Denoise followed; the overlay reads the new frame's passes
        if passes != self.display.passes:
            self.display.passes = passes
            if self.info_visible:
                self._put_info()
            if self.SIGNAL_LINES:
                self._update_stats()    # the Advanced stats' and the menus' Tone mapping line

    def _info_gpu_ms(self, passes, asked=None, newest=None):
        """Playback info's GPU time of a frame: Fit to this GPU's measure (_tier_costs: with the output stages'
        renders a new frame pays under display sync), only of frames rendered since what mpv renders last changed
        (_tier_newest, at least MIN_SAMPLES)
        and only while that counts (_tier_measurable: playing, shown, nothing being prepared, Compare
        off). An early poll with valid timers keeps the time already shown. A reply that still lists the
        other matrix-core variant's passes clears it. None: no time shown."""
        fresh = passes.get("fresh") if isinstance(passes, dict) else None
        if any(isinstance(p, dict) and (self._other_variant("double", str(p.get("desc", "")))
                                        or self._other_variant("rca", str(p.get("desc", "")))) for p in fresh or ()):
            return None
        if not self._tier_measurable():
            return None
        if newest is None:
            newest = self._tier_newest(asked, self._tier_counted_at)
        if newest < quality_tiers.MIN_SAMPLES:
            count = max(1, newest)
            if (self.frame_rate() and quality_tiers.output_charges([], fresh, count)
                    and ((not self._motion_reading_rate() and self._output_renders_per_frame() is None)
                         or quality_tiers.output_charges([], passes.get("redraw"), count) is not None)):
                return self.info_gpu_ms
            return None
        reading = self._tier_costs(passes, asked, newest)
        return reading.frame if reading is not None else None

    def selected_video(self):
        return next((t for t in self.media_tracks if t.get("type") == "video" and t.get("selected")), None)

    def info_lines(self):
        """The I overlay as the signal path (design 10 R3), the same in both players: the
        video, then Input, Processing (one line per stage that runs), Output (with the
        display), Renderer (the GPU API and decoder in use) and Audio, then the player's own
        lines (info_tail). Plain OSD text, one line per item, readable from a sofa: a line
        longer than fits the window (picture_status.info_layout) continues, indented, on the next."""
        return picture_status.info_layout(self.info_rows(), self.osd_dimensions)[0]

    def info_rows(self):
        """info_lines' items before they are fitted to the screen, one per item: the title is the
        first alone (Save diagnostics leaves it out, however long it is)."""
        lines = [self.info_title()]
        if self.selected_video() is not None or self.video_params:
            lines += self.display.input_lines()
            lines.append("Processing:")
            tone = self.display.tone_line()
            lines += [picture_status.INDENT + line for line in self.processing_lines(tone, self.display.gamut_line(),
                                                                                     self.display.scene_line(tone))]
            lines += self.display.output_lines()
        renderer = self.renderer_line()     # the GPU API in use (and a fallback's reason)
        if renderer:
            lines.append(renderer)
        frames = picture_status.frames_line(self.frame_counts, self.info_gpu_ms) if self.loaded else ""
        if frames:
            lines.append(frames)
        build = self.mpv_line()
        if build:
            lines.append(osd_literal(build))
        lines.append("Audio: " + osd_literal(self.audio_line()))
        lines += self.info_tail()
        return lines

    def log_heading(self, source):
        """What heads a new file's lines in the Playback log: its name, an address as the log keeps it."""
        if "://" in source:
            return player_log.scrub(source)
        return Path(source).name or source

    def mpv_line(self):
        """'mpv: build 20260928 (installed)' or '... (security update)', with why the installed
        mpv runs when a security update failed to start (luxacris.mpv_updates); None before mpv
        starts and for an mpv without a recorded build. A source checkout's: what its backend said
        at mpv's start (MpvBackend.mpv_text), never looked up again at each refresh."""
        from . import mpv_updates
        backend = self.backend
        return mpv_updates.overlay_line(getattr(backend, "mpv_path", None), getattr(backend, "mpv_text", None))

    def info_title(self):
        """The overlay's first line: what plays."""
        return osd_literal(self.title.text()) if self.loaded or self.loading else "No video"

    def info_tail(self):
        """The player's own lines after Audio (the Local Player's audio delay and chapter)."""
        return []

    def input_container(self):
        """Where the video comes from, for the Input line: 'YouTube', or a file's extension."""
        source = self.source or ""
        if "youtube.com/" in source or "youtu.be/" in source:
            return "YouTube"
        return Path(source).suffix.lstrip(".").upper() if source and "://" not in source else ""

    def refresh_rate_now(self):
        """The display rate held by Match or Motion, if any."""
        refresh = self._refresh_feature()
        return refresh.rate_now() if refresh is not None else None

    def audio_line(self):
        """'English · Opus 2.0 · 48 kHz' of the playing audio stream ('none' without one), named as the Track
        row names a YouTube video's track ('German · Opus 2.0 · 48 kHz')."""
        track = next((t for t in self.media_tracks if t.get("type") == "audio" and t.get("selected")), None)
        if track is None:
            return "none"
        code = str(track.get("lang") or "")
        youtube = youtube_audio.playing(self)
        name = (youtube["name"] if youtube else
                language_name(code) if code and language(code) not in NO_LANGUAGE else "")
        rate = track.get("demux-samplerate")
        khz = f"{rate / 1000:g} kHz" if isinstance(rate, int) and rate > 0 else ""
        stream = " ".join(p for p in (codec_label(track), channel_label(track)) if p)
        return " · ".join(p for p in (name, stream, khz) if p) or "playing"

    def _layer_notes(self, layer, denoise_format=None, deband_format=None, restore_format=None):
        """The Playback log says once per file and plugin when the Dolby Vision layer turns Restore,
        Deband, Double or Denoise off (pixel_formats.layer_reason), as for Chroma. Denoise, Deband and Restore
        are off for the layer only where their form after the layer cannot run either (their formats, from
        video_format: off with the layer's reason, or EL_FEL_D3D11_REASON, said then); where Restore's or
        Deband's form after the layer is applied, _after_layer_note says so (Denoise says its own)."""
        why = layer_reason(layer)
        if not why:
            return
        for name, chosen, fmt in (("Restore", self.artifacts.isChecked(), restore_format),
                                  ("Deband", self.deband.isChecked(), deband_format),
                                  ("Double", self._doubler_chosen(), None),
                                  ("Denoise", self.denoise.isChecked() and denoise_format is not None, denoise_format)):
            if fmt is None:
                note = f"{name} off: {why}"
            elif not fmt.supported and fmt.reason in (why, EL_FEL_D3D11_REASON):
                note = f"{name} off: {fmt.reason}"
            else:
                continue
            if chosen and self._layer_said.get(name) != note:
                self._layer_said[name] = note
                self._player_note(note)

    def _after_layer_note(self, name, shader, fmt):
        """The Playback log says once per file where Restore's or Deband's form after the Dolby Vision full
        enhancement layer (fmt.after) is applied: `shader` the file the picture loads for it (None, or Deband's
        "builtin", where it does not run)."""
        if shader in (None, "builtin") or not getattr(fmt, "after", ""):
            return
        note = f"{name} runs {EL_AFTER} (FEL), on the picture with the layer added"
        if self._layer_said.get(name) != note:
            self._layer_said[name] = note
            self._player_note(note)

    def _update_stats(self):
        """What runs changed (a format, an Auto pick, a bitrate sample): the stats
        and tooltips now, the menu and status bar through the coalescing timer."""
        self._show_stats()
        self._schedule_scaling()

    def _show_stats(self):
        """The Advanced panel's stats and the scaling switches' tooltips."""
        stages = self.picture_stages()
        # what runs now, then each step with its sizes (one line where both say the same: 1:1)
        steps = dict.fromkeys(s for s in (self._scale_status("upscaling"), self._scale_status("downscaling")) if s)
        self.rescale.setToolTip(PICTURE_TIPS["Rescale"] + f"\nNow: {stages['rescale'].value}"
                                + "".join(f"\n{step}" for step in steps))
        now = stages["sharpen"].line
        self.sharpen.setToolTip(PICTURE_TIPS["Sharpening"] + (f"\nNow: {now}" if now else ""))
        fit = self.gpu_fit_line()
        self.gpu_fit.setToolTip(PICTURE_TIPS["Fit to this GPU"] + (f"\nNow: {fit}" if fit else ""))
        data = self.video_params
        if not data:
            return
        dv_profile = self.display.dolby_vision_profile()        # a disc's too, as the I overlay names it
        profile = f" · Dolby Vision profile {dv_profile}" if dv_profile is not None else ""
        scaling = f"\nPicture {self.scale_state.text()}" if self.scale_state else ""
        signal = "".join(f"\n{line}" for line in self.signal_lines() if line)
        # The GPU API mpv renders with, and why when Direct3D 11 stands in for Vulkan.
        api = gpu_api.label(self.gpu_context) or "gpu-next"
        fallback = f" · {self.gpu_fallback}" if self.gpu_fallback else ""
        from .vulkan_loader import note as loader_note
        loader = loader_note(getattr(self.backend, "mpv_path", None))   # when Windows' own is not the one
        fallback += f" · {loader}" if loader else ""
        decoder = gpu_api.decoder_text(self.hwdec)
        notes = self.decoder_notes()
        decoder = f"\nDecoder: {decoder}{' · ' + notes if notes else ''}" if decoder else ""
        self.stats.setText(f"{api}{fallback} · {data.get('w', '?')} × {data.get('h', '?')}\n"
                           f"{data.get('pixelformat', '')} · {data.get('gamma', '')}{profile}{decoder}\n"
                           f"{self.deband_status}\nDither: {self.dither_status}{scaling}{signal}")
