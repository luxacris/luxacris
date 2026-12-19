# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""mpv's events: property changes, the video format, the renderer and decoder lines, the end of a
file, and the restart after a lost GPU device or an mpv crash."""
from dataclasses import replace
import re
import time

from PySide6.QtCore import QTimer

from . import chroma, doubler, gpu_api, matrix_cores, downscale, player_log, pmp_deband, rca
from . import denoise as dnz
from .config import DEBANDERS, DEINTERLACERS, OUTPUT_FLOAT32_REFUSED, RESTORERS, SHARPENERS, clock_text
from .display_output import ICC_PROPERTIES, OVERLAY_PROPERTIES, SDR_PROPERTIES
from . import field_check
from .local_disc import asked_edition
from .pixel_formats import EL_COMPOSED, EL_FEL_D3D11_REASON, EL_FEL_REASON

# mpv's warning when a hardware decoder fails during play and it moves on to its next method (vd_lavc.c
# force_fallback): FFmpeg 0001 fails the pictures after a flush whose decoder renewal failed, so this follows
HWDEC_FAILED = re.compile(r'Attempting next decoding method after failure of ([^\s.]+)')
# The levels of mpv's log messages the player reads (app.py asks for verbose for libplacebo's compile times)
WARN_LEVELS = ("fatal", "error", "warn")



def on_api(fmt, stage):
    """A plane plugin's format with a full enhancement layer where mpv has the stage after it but renders with
    Direct3D 11 (stage "d3d11"): off with that reason rather than the layer's alone."""
    if stage == "d3d11" and fmt.reason == EL_FEL_REASON:
        return replace(fmt, reason=EL_FEL_D3D11_REASON)
    return fmt

class EventsMixin:
    """mpv's events and restarts. A part of PlayerWindow (app.py)."""

    # A lost GPU device (a display-driver reset) or an mpv crash restarts mpv once, at the same
    # position with the same settings, and says so; a second loss within RESTART_WINDOW_S stops
    # instead, since restarting into a GPU that keeps resetting can hang the PC.
    RESTART_WINDOW_S = 600
    RESTART_DELAY_MS = 1500       # a driver reset takes about 2 s; give it time before a new device

    def render_api(self):
        """The API mpv renders with ('vulkan', 'd3d11', 'opengl'), None until known."""
        return gpu_api.context_api(self.gpu_context)

    def renderer_line(self):
        """'Renderer: Vulkan · decoder vulkan (zero-copy)', with the fallback's
        reason when Direct3D 11 stands in for Vulkan, and the Vulkan loader when the
        mpv build's own stands in for Windows' ('' before mpv has a GPU)."""
        from .vulkan_loader import note as loader_note
        notes = [self.decoder_notes(), loader_note(getattr(self.backend, "mpv_path", None))]
        return gpu_api.renderer_line(self.gpu_context, self.hwdec, self.gpu_fallback,
                                     " · ".join(note for note in notes if note))

    def decoder_notes(self):
        """Why the decoder in use is not the one asked for ('' when it is)."""
        track = next((t for t in self.media_tracks if t.get("type") == "video" and t.get("selected")), None) or {}
        pixelformat = (self.video_params or {}).get("pixelformat") or ""
        notes = [gpu_api.decoder_note(api=gpu_api.context_api(self.gpu_context)),
                 gpu_api.vulkan_video_missing(self.gpu_context, self.hwdec, track.get("codec") or "",
                                              "" if pixelformat in ("vulkan", "d3d11") else pixelformat,
                                              image=bool(track.get("image") or track.get("albumart")))]
        if self.pulldown_copy:      # stays for this file (Deinterlacing Off too, as the deinterlacer's copy)
            notes.append(f"{self.pulldown_copy}: chosen to restore this video's film frames (3:2 pulldown) on the CPU")
        elif self._film_sent and self.deint_copy:
            notes.append(f"{self.deint_copy}: film in 3:2 pulldown has its film frames restored on the CPU")
        elif self.deint_copy:
            notes.append(f"{self.deint_copy}: this mpv cannot deinterlace "
                         f"{self.deint_copy.removesuffix('-copy')} frames on the GPU")
        if self.film_copy:
            notes.append(f"{self.film_copy} at film rates: d3d11va's frames wait for the decoder here")
        return " · ".join(note for note in notes if note)

    def _deinterlacer_failed(self):
        """mpv could not create its deinterlacer for these frames (Vulkan Video's
        bwdif_vulkan is missing from the bundled FFmpeg). A zero-copy decoder
        switches to its copy-back variant for this video, so mpv deinterlaces on
        the CPU; a failure after that (or with frames already in memory) says so."""
        if not self.hwdec:
            self._deint_pending = True      # mpv reports the decoder after the first frame
            return
        self._deint_pending = False
        if self.deint_copy:
            if self.hwdec == self.deint_copy:
                self.deint_failed = True
        elif self.hwdec in gpu_api.ZERO_COPY:
            self.deint_copy = f"{self.hwdec}-copy"
            self.backend.note(f"Player: no deinterlacer for {self.hwdec} frames in this mpv; "
                              f"decoding with {self.deint_copy} for this video")
            # A file-local option: mpv returns to the decoders asked for with the next file.
            self.backend.set("file-local-options/hwdec", self.deint_copy)
        else:
            self.deint_failed = True
        self._update_stats()

    def _gpu_context_changed(self, context):
        """mpv created its GPU context. Not the API asked for (Vulkan could not
        start, Direct3D 11 stands in): say so, with the reason, in the stats,
        the I overlay and the Playback log. Compiled shaders are per API, so the
        warm-up's target names it."""
        context = context or ''
        if not context or context == self.gpu_context:
            return
        self.gpu_context = context
        api = self.render_api()
        if self.rca_warmup is not None and api:
            self.rca_warmup.retarget_renderer(api)
        self._follow_screen()           # mpv on Vulkan is not told when a picture is shown (screen_lag)
        try:
            reason = gpu_api.fallback_reason(context)
        except ValueError:
            reason = ''
        if reason and reason != self.gpu_fallback:
            self.backend.note(f"Player: rendering with {gpu_api.label(context)} · {reason}")
        # Decoder swaps follow the API that started: on the Direct3D 11 fallback an
        # LUXACRIS_HWDEC list is re-sent for Direct3D 11 (gpu_api.hwdec_for_context).
        hwdec = gpu_api.hwdec_for_context(context)
        if hwdec:
            self.backend.set("hwdec", hwdec)
        note = gpu_api.decoder_note(api=api)
        if note:
            self.backend.note(f"Player: {note}")
        self.gpu_fallback = reason
        self.stats.setToolTip(self.renderer_line())
        if self.rca_warmup is not None and self.target_params:
            self._target_changed(self.target_params, replay=True)
        self._show_stats()
        self.your_shaders.renderer_known()      # their verdicts are per renderer; checks wait for it
        if self.display.enhancement_layer() == EL_COMPOSED:
            self._video_format_changed()        # Restore and Deband after the layer only on Vulkan

    def _video_format_changed(self, force=False):
        """Re-evaluate the decoded format and the source signals behind Auto.
        video-params also carries per-frame HDR/peak metadata and the bitrate is
        sampled continuously; re-applying every picture property each time floods
        mpv (and a changed shader list can cost RCA a recompile), so the picture
        is only reapplied when a format or an effective preset changes."""
        # Every plane stage (Deband, Restore, Double, Chroma, Denoise): the Dolby Vision
        # enhancement layer as rendered, not its profile (design 11.18)
        layer = self.display.enhancement_layer()
        # Restore and Deband run after a full layer where mpv has the stage and renders with Vulkan
        stage = self._after_layer_stage() if layer == EL_COMPOSED else ""
        fmt = on_api(pmp_deband.video_format(self.video_params, layer, stage == "run"), stage)
        source = self._source()
        choice = pmp_deband.choose(fmt, source)
        trc = downscale.transfer(self.video_params)
        rfmt = on_api(rca.video_format(self.video_params, layer, stage == "run"), stage)
        dfmt = doubler.video_format(self.video_params, layer)
        nfmt = dnz.video_format(self.video_params, layer)
        siting = chroma.siting(self.video_params, layer)
        restore = self._rca_decision(rfmt, source)
        self._layer_notes(layer, nfmt, fmt, rfmt)
        # An Auto preset only matters while that Auto is chosen.
        deband_auto = DEBANDERS[self.debander.currentText()] == "auto"
        restore_auto = RESTORERS[self.restorer.currentText()] == "auto"
        # Sharpen's Auto reads the class Restore's Auto reads, whatever Restore's own setting (_sharpen_source)
        sharpen_auto = self.sharpen.isChecked() and SHARPENERS[self.sharpener.currentText()] == "auto"
        # Sharpen's amount follows the source's transfer too (a PQ source gets the HDR amount).
        ssrc = str((self.video_params or {}).get("gamma") or "").lower() == "pq"
        base = chroma.on_base_layer(layer)
        changed = force or (fmt, trc, rfmt, dfmt, nfmt, siting, base) != (self.video_format, self.downscale_trc,
                                                                        self.rca_format, self.doubler_format,
                                                                        self.denoise_format, self.chroma_siting,
                                                                        self.chroma_base_layer) or (
            self.sharpen.isChecked() and ssrc != self.sharpen_source) or (
            deband_auto and choice.preset != self.deband_choice.preset) or (
            restore_auto and restore.preset != self.rca_choice.preset) or (
            sharpen_auto and (restore.preset, bool(restore.reason)) != (self.rca_choice.preset,
                                                                        bool(self.rca_choice.reason)))
        self.video_format, self.deband_choice, self.downscale_trc = fmt, choice, trc
        self.rca_format, self.rca_choice = rfmt, restore
        self.doubler_format = dfmt
        self.denoise_format = nfmt
        self.chroma_siting = siting
        self.chroma_base_layer = base
        self.sharpen_source = ssrc
        if changed:
            self.apply_picture()
            return
        if not self.compare.isChecked():    # only an Auto reason changed, e.g. the bitrate
            self.deband_status = self._debander_setting()[1]
            self.artifact_status = self._artifact_status(self._rca_shader())
            if self._rca_stream_redo:
                # Restore's variant beside Fit to this GPU's Double Stream could not be written here: the step
                # is undone (_tier_stream_lose), so the whole pass is made again without it
                self._rca_stream_redo = False
                self.apply_picture()
                return
            self.deband.setToolTip(self.deband_status)
            self.artifacts.setToolTip(self.artifact_status)
        self._levels_follow()               # the levels work in the video's own colours, now decoded
        self._update_stats()

    def _forget_video(self):
        """Forget what the last video was (its frames, its passes, what ran for it): at a new file, and
        when a file is closed, so that without a video the rows read as settings only. Each part's own
        state is forgotten by that part (`_forget_video_<part>`, or its `_init_` part run again: `_init_video`);
        the display status last, as it reads them."""
        self.end_seeks()
        self._init_video()
        self.display.el_composed = False   # this file's passes have not been read yet
        self.display.hdr10plus_seen = False   # nor its frames' HDR10+
        # each part forgets its own state; no part's reset depends on what another resets
        self._forget_video_rate()
        self._forget_video_formats()
        self._forget_video_failures()
        self._forget_video_hooks()
        self._forget_video_motion()
        self._player_ends_drag()        # a drag shows its step on this file only
        self._forget_video_info()
        self._tier_reset()
        self.scale_state = None     # the next video's size is not known yet
        self._forget_passes()       # the previous video's tone map must not show for this one
        self._passes_first = True
        self._forget_target()

    def start_file_picture(self):
        self.presets.file_changed()

    def _event(self, message):
        """An mpv message, handled as one change of the picture: the renderer's options its handling sets go to mpv
        together (backend.picture)."""
        with self.backend.picture():
            self._mpv_message(message)

    def _mpv_message(self, message):
        if self.youtube_resume and self.youtube_resume.pending_seek is not None:
            self.youtube_resume.seek_event(message)
        self._seek_event(message)
        request = message.get("request_id")
        if request is not None and request in self._requests:
            callback = self._requests.pop(request)
            callback(message.get("data") if message.get("error") == "success" else None)
            return
        event = message.get("event")
        if event == "playback-restart":
            self._motion_restart()
            self._frame_restarted()
            self._drops_restart()
        if self.fps_request is not None and message.get("request_id") == self.fps_request:
            if message.get("data"):
                self._take_estimate(message["data"])
            else:
                self.fps_request = None   # not measured yet: ask again with the next bitrate sample
            return
        if event == "log-message":
            if message.get("level") not in WARN_LEVELS:
                # asked at verbose for libplacebo's compile times (the stall guard, _motion_log_line) only
                if str(message.get("prefix") or "").endswith("libplacebo"):
                    self._motion_log_line(message.get("text") or "")
                    self._tier_ahead_line(message.get("text") or "")
                return
            if "creating deinterlacer failed" in (message.get("text") or ""):
                self._deinterlacer_failed()
            if self.FILM_FAILED in (message.get("text") or ""):
                self._film_failed()
            if OUTPUT_FLOAT32_REFUSED in (message.get("text") or ""):
                self._output_float32_refused(message.get("text") or "")
            failed = HWDEC_FAILED.search(message.get("text") or "")
            if failed:
                self.backend.note("Player: hardware decoding ({}) failed during play; "
                                  "mpv decodes with its next method from here", failed.group(1))
            self.display.log_message(message)     # a colour profile mpv cannot open
            return
        if self._hook_request is not None and message.get("request_id") == self._hook_request:
            self._hook_request = None
            self._hooks_ran(message.get("data") if message.get("error") == "success" else None, self._hook_asked)
            return
        if self._cost_request is not None and message.get("request_id") == self._cost_request:
            self._cost_request = None
            request, generation, asked = self._cost_asked
            if request != message.get("request_id"):
                self._cost_from(message.get("data"))
            elif generation == self._passes_generation:     # not asked before what mpv renders changed
                self._cost_from(message.get("data"), asked)
            return
        if event == 'start-file':
            self.source_titles.clear()
            if self.youtube_source():
                self.title.setText('Video')
            self.display.file_started()
            self._forget_video()
            # A file checked earlier this session (reopened, resumed, the playlist again) is not
            # deinterlaced first: its verdict holds from the first frame, in the edition this load asked for
            # (None for mpv's default, also kept under its id once mpv names it).
            self.field_verdict = field_check.FieldCheck.remembered(self.source, asked_edition(self))
            if self.field_verdict is not None and DEINTERLACERS[self.deinterlace.currentText()] == "auto":
                self._player_note("Deinterlacing Auto: this file's picture was found progressive earlier in this "
                                  "session: not deinterlaced")
            self.your_shaders.file_changed()
            self.start_file_picture()
            self.apply_picture()
        elif event == "file-loaded":
            self.loaded = True
            if getattr(self, "signin_leftovers", None):
                self.remove_signin_leftovers()      # yt-dlp's run for the last video has ended
            self.loading = False
            if self.paused == self._pause_request:
                self._pause_request = None
            self._update_awake()
            self._drops_start()                 # the Playback log's record of dropped frames
            self.play.setEnabled(True)
            self.seek.setEnabled(self.duration > 0)
            self.status.setText("Playing · GPU processing active" if not self.compare.isChecked() else "Playing · original picture")
            self.backend.set("speed", self.speed.value())
            if self.rca_warmup is not None:
                self.rca_warmup.drop_ahead()    # the last video's: never while this one starts
            self.apply_picture()
            self._hdr_ahead_later(restart=True)
            if self.youtube_resume:
                self.youtube_resume.file_loaded()
            if self._notice_osd:
                # The restart is said on the picture too: the window may be hidden behind the browser.
                notice, self._notice_osd = self._notice_osd, None
                self.status.setText(notice)
                self.backend.command("show-text", notice, 8000)
            for path in self.external_subtitles:
                self.backend.command("sub-add", path, "auto")
            self.display.apply(probe=True)     # the monitor may have changed (or Windows HDR) since
        elif event == "end-file" and message.get("reason") == "error":
            self.loading = False
            self.loaded = False
            self.field_check.cancel()           # nothing plays: Deinterlacing Auto's check has no file
            self._update_awake()
            self._error(self.backend.failure_message(message.get("file_error", "unknown error")))
        elif event == "property-change":
            prop, data = message.get("name"), message.get("data")
            if prop == "time-pos":
                # While a stream is replaced, mpv reports the old file's
                # position and then none at all. Keep the requested start so a
                # quality change or return to the browser does not jump to 0.
                if self.loading:
                    return
                if self.youtube_resume:
                    self.youtube_resume.observe(data)
                self.position = float(data or 0)    # where the picture is (the time shown: shown_position)
                self._stages_rendered(shown=True)   # a new frame shown: the 32-bit output stages' check counts it
                self._show_position()
            elif prop == "duration":
                if self.loading and data is None:
                    return
                self.duration = float(data or 0)
                self.show_chapter_marks()
                self.seek.setEnabled(self.duration > 0 and not self.loading)
                self._show_position()
                self._video_format_changed()    # file size / duration is Auto's bitrate of last resort
            elif prop == "seekable":
                self.seekable = data
            elif prop == "partially-seekable":
                self.partly_seekable = data
            elif prop == "pause":
                if self.paused and not data:
                    self._tier_rendering_again()
                self.paused = bool(data)
                refresh = self._refresh_feature()
                if not self.loading and self.paused == self._pause_request and not (refresh and refresh.held):
                    self._pause_request = None
                if self.paused and self.youtube_resume:
                    self.youtube_resume.save()
                if not self.paused:
                    self.display.playing_again()    # a check of the output left due while paused
                    self._drops_restart()           # mpv catches up with the sound
                else:
                    self._room_target_read()        # a target that came before the frames were HDR (Room)
                self._update_awake()
                self.controls.sync()
                self._motion_restart()
            elif prop == "track-list":
                self._tracks(data or [])
                self._follow_screen()           # a still picture is not synced to the display (screen_lag)
                self.place_subtitles()          # the selected subtitle's codec
                self.read_subtitle_header()
            elif prop == 'source-language':
                self.original_language = data or ''
            elif prop == 'storyboard':
                from .browser_protocol import youtube_id
                try:
                    # what plays: the source, or the entry of its page's playlist (playing_source)
                    if data and data.get('video') == youtube_id(self.playing_source(), direct=True):
                        self.page_stream = 'live' if data.get('live') else 'recorded' if data.get('recorded') else ''
                        resume = self.youtube_resume
                        if resume and resume.video and self.loaded:
                            # the video opened (each time its entry of the playlist plays, the others none)
                            if data.get('video') == resume.video and self.page_stream == 'recorded':
                                resume.timer.start()
                            else:
                                resume.timer.stop()
                        self.set_storyboard(data.get('storyboard'))
                        self.chapters = data.get('chapters', [])
                        self.show_chapter_marks()
                        self.set_qualities(*data.get('qualities') or (None,))
                        self.set_audio_tracks(data.get('audio') or [])
                        self.own_captions = frozenset(data.get('own_captions') or ())
                        # The selected format's video bitrate, for both Auto choices. It
                        # arrives with this video's id: mpv keeps the last yt-dlp
                        # result while a local file plays.
                        self.stream_bitrate = data.get('bitrate') or 0.0
                        self._video_format_changed()
                except ValueError:
                    pass
                self._apply_subtitle_mode()     # yt-dlp's answer read: a web video's subtitles start (its own captions)
            elif prop == "sid":
                self.subtitles.blockSignals(True)
                self.subtitles.setCurrentIndex(max(0, self.subtitles.findData(data if data else "no")))
                self.subtitles.blockSignals(False)
                self._main_shown(data)
                self.place_subtitles()          # text, styled and image subtitles rise differently
                self.read_subtitle_header()
            elif prop in ('force-media-title', 'metadata/by-key/title'):
                self.source_titles[prop] = data
                if self.youtube_source():
                    self.title.setText(self.source_title())
            elif prop == "media-title" and data and not self.youtube_source():
                self.title.setText(data)
            elif prop == "video-params":
                hdr = self.display.source() == "hdr"
                if data:
                    self.video_params = data
                    self._frame_after_restart()   # a restart that came before this frame's video-params
                    if self._passes_first:      # the new file's first frame: read its own passes
                        self._passes_first = False
                        self._passes_after = time.monotonic() + self.PASSES_SETTLE_S
                    self._video_format_changed()
                    self._film_chroma_follows()     # film in 3:2 pulldown: its filter names the chroma location
                    self._schedule_scaling()
                    self._schedule_passes()
                self.display.source_changed()
                self._room_follows()        # Room runs for HDR video only
                self._room_target_read(hdr)
                # video-params arrives with every HDR frame (per-scene max-cll, max-pq-y…): only
                # a change in what the HDR output pages show refreshes them.
                shown = self.shown_params(data)
                if shown != self._shown_params:
                    self._shown_params = shown
                    self.display_changed()
            elif prop in SDR_PROPERTIES or prop in ICC_PROPERTIES or prop in OVERLAY_PROPERTIES:
                if self.display.readback.get(prop) != data:
                    self.display.readback[prop] = data
                    self._levels_follow()           # on a PQ output the levels follow the SDR white
                    self.display_changed()
            elif prop == "osd-dimensions":
                self.osd_dimensions = data
                self._schedule_scaling()
                self.place_subtitles()          # the black bars the subtitles may sit in
            elif prop == "video-out-params/gamma":
                if (data or None) != self.video_out_gamma:
                    hdr = self.display.source() == "hdr"
                    self.video_out_gamma = data or None
                    self.display.source_changed()     # a Dolby Vision base layer with the RPU off
                    self._room_follows()
                    self._room_target_read(hdr)
            elif prop in ("video-out-params/crop-w", "video-out-params/crop-h"):
                self.video_crop[prop.endswith("h")] = data
                self._schedule_scaling()
            elif prop == "display-fps":
                self.display_fps = data
                self._follow_screen()       # the sound waits for the screen by refreshes (screen_lag)
                self._drops_restart()       # the refresh rate changed (Match): frames drop while the display switches
                self._motion_rates_changed(settle=True)
                self._dither_replan()       # under display sync the dither runs at every refresh
            elif prop == "deinterlace-active":
                self._deinterlace_now(None if data is None else bool(data))
                self._update_stats()
            elif prop == "video-out-params/pixelformat":
                self._frame_through(data)
            elif prop == "video-target-params/pixelformat" and data:
                self._target_frame()        # a frame rendered (the 32-bit output stages are checked by it)
                self._swapchain(data)       # unset between files: keep the last known output
            elif prop == "video-target-params" and data:
                self._target_changed(data)
            elif prop == "container-fps":
                self._video_format_changed(force=self._set_fps(data or self.video_fps))
            elif prop == "file-size":
                self.file_size = data or 0
                self._video_format_changed()
            elif prop == "video-bitrate":
                self.rca_estimate.add_sample(data)
                self._video_format_changed()
            elif prop == "current-gpu-context":
                old, known = self._renderer(), self.render_api()
                self._gpu_context_changed(data)
                if (self._doubler_chosen() or self.artifacts.isChecked()) and (
                        matrix_cores.decide(old)[0] != matrix_cores.decide(self._renderer())[0]):
                    self.apply_picture()
                elif self._doubler_chosen() and self._doubler_layout(old) != self._doubler_layout(self._renderer()):
                    self.apply_picture()        # Double's plain variant has another gate layout on this API
                elif known is None and self.denoise.isChecked() and self._slow_compile():
                    self.apply_picture()        # Denoise, applied before the renderer was known, waits now
                elif self._subtitles_as_on_sdr_due():
                    self.apply_picture()        # subtitles as on SDR run where the API's output can be copied
            elif prop == "hwdec-current":
                if self.deint_copy and (data or '') != self.hwdec:
                    self._frame_out = None      # the copy-back decoder's first frame is read anew
                self.hwdec = data or ''
                if self.motion_runs is not None and self.motion_running:
                    self._motion_pool(self.motion_runs)     # the over forms' frames ahead on a fixed pool
                self.stats.setToolTip(self.renderer_line() or f"Hardware decoder: {data or 'software'}")
                if self._deint_pending and self.hwdec:
                    self._deinterlacer_failed()
                self._film_decoder_changed()    # the copy-back decoder the film's filters wait for
                self._picture_rate_changed()    # a decoder swap for the deinterlacer may have ended
                self._update_stats()
            elif prop == "paused-for-cache" and self.loaded:
                self.status.setText("Buffering…" if data else "Ready · Space: pause / B: compare / F: full screen")
                self._film_cache_changed()          # the film's pace count starts again (player_rate)
            elif prop == "eof-reached":
                self.display.end_reached(bool(data))   # no new video output at the end (end_reached)
                if data:
                    if self.youtube_resume:
                        self.youtube_resume.save(finished=self.page_end() == 'finished')
                    self.status.setText("End of video · seek backward to replay")
                    if self.loaded:
                        self._start_up_next()       # what plays next counts down (player_next)
                else:
                    self._cancel_up_next(quiet=True)    # the video plays again: nothing comes next yet
            self.presets.fields_known()     # a field a rule asks about, known late: the rules choose again
            self._show_clock()

    def _show_position(self):
        """The seek bar and the chapter playing where the viewer is going (shown_position); a dragged handle stays
        under the pointer."""
        self.follow_chapter()
        if not self.seek.isSliderDown():
            self.seek.setValue(int(self.shown_position() / self.duration * 10000) if self.duration else 0)

    def _show_clock(self):
        """The console's two clocks, either side of the seek bar: elapsed (where the viewer is going: shown_position),
        then the duration. Both are as wide as the longer of the two, so the seek bar holds still."""
        shown = self.shown_position()
        self.time.setText(clock_text(shown))
        total = getattr(self, "total", None)
        if total is not None:
            total.setText(clock_text(self.duration))
            self.controls.fit_clocks(clock_text(max(self.duration or 0, shown or 0)))

    def _init_video(self):
        """The video's own facts, as mpv reports them: none on a new window (PlayerWindow.__init__) and
        for each new file or none (_forget_video)."""
        self.video_params = None
        self.dv_profile = None
        # The transfer after the format filter (video-out-params/gamma): a Dolby Vision
        # picture with its RPU off is its base layer there (DisplayIntegration.source).
        self.video_out_gamma = None
        # Source signals for Auto debanding and artifact removal (besides
        # media_tracks, duration and video_fps)
        self.file_size = 0
        self.stream_bitrate = 0.0     # the selected yt-dlp format's video bitrate
        # Whether mpv can seek it anywhere, or only within what its cache holds (seek_toward); None until mpv says
        self.seekable = self.partly_seekable = None

    def _init_renderer(self):
        """The renderer's facts on a new window (PlayerWindow.__init__): as the window's mpv last reported them,
        not one file's."""
        self.hwdec = ''                  # hwdec-current
        self.gpu_context = ''            # current-gpu-context: winvk (Vulkan), d3d11, ...
        self.gpu_fallback = ''           # 'Vulkan could not start: …' while Direct3D 11 stands in
        self.display_fps = None          # display-fps: the display's rate as mpv measures it

    def _init_restart(self):
        """An mpv restart's state on a new window (PlayerWindow.__init__)."""
        self._restarts = []            # time.monotonic() of each automatic mpv restart
        # From a restart's trigger until its new mpv is ready: further triggers (the same loss
        # seen again in the exit's last output, then the exit itself) are part of this restart.
        self.restart_pending = False
        self._restart_generation = None   # backend.generation of the process that caused it
        self._restart_timer = QTimer(self)
        self._restart_timer.setSingleShot(True)
        self._restart_timer.timeout.connect(self._restart_backend)
        self._resume = None            # what played when mpv was restarted: restored in _ready
        # The browser took playback back (BrowserBridge release): the hidden player keeps the
        # paused file, but a restart then must not load it again.
        self._parked = False
        self.stopped_after_loss = False   # a second loss stopped mpv (_stop_after_loss)
        self._stop_what = ""              # what happened again then ("The display driver reset")
        # The last automatic restart, for the browser's in-page note: (serial, text) or None.
        self.renderer_notice = None
        self._notice_base = ""         # renderer_notice's text without the resume clause
        self._notice_osd = None        # shown on the video once the resumed file has loaded

    def _renderer_lost(self, line):
        """mpv lost its GPU device: libplacebo cannot make a new one, so the picture would stay
        frozen or black while mpv runs on. Restart mpv (once per RESTART_WINDOW_S)."""
        self._restart_mpv(self.DRIVER_RESET, line)

    def _mpv_stopped(self, reason):
        """MpvBackend.recover: a ready mpv exited by itself (a crash). A shader of yours first tried in
        it is off first, so the restart's picture runs without it (YourShaders.mpv_stopped)."""
        self.your_shaders.mpv_stopped()
        return self._restart_mpv("The mpv renderer stopped unexpectedly", reason)

    def forget_resume(self):
        """The browser opened another video or took playback back during a restart (or the
        user opened another file): the new mpv must not resume the old one, and nothing may
        say it did."""
        self._resume = None
        self._notice_osd = None
        if self.renderer_notice and self._notice_base:
            self.renderer_notice = (self.renderer_notice[0], self._notice_base)

    def park(self):
        """BrowserBridge release: the browser plays again; this hidden player keeps the paused
        file, which a renderer restart must not reload (network, the restart budget)."""
        self._parked = True
        self.forget_resume()
        self.end_seeks()

    DRIVER_RESET = "The display driver reset"   # _restart_mpv's `what` for a GPU device loss

    def _restart_mpv(self, what, detail):
        if self._closing:
            return False
        detail = self.journal.text(detail)
        if self.restart_pending and self.backend.generation == self._restart_generation:
            # The process that caused the restart (its loss line, then its exit).
            self.journal.event(player_log.scrub(f"{what} while restarting (same restart): {detail}"))
            return True
        # Otherwise a new process: one that loses its device before it even connects (a reset
        # still going on, or a second one) is a second loss, within the window by definition.
        now = time.monotonic()
        self.journal.event(player_log.scrub(f"{what}: {detail}"))
        if self._restarts and now - self._restarts[-1] < self.RESTART_WINDOW_S:
            self._stop_after_loss(what, detail, now - self._restarts[-1])
            return True
        self._restarts.append(now)
        self.restart_pending = True
        self._restart_generation = self.backend.generation
        resume = bool(self.source) and (self.loaded or self.loading) and not self._parked
        self._resume = ({"source": self.reopened_source(), "position": self.shown_position(),
                         "paused": self.viewer_paused} if resume else None)
        self.end_seeks()                # they ran in the mpv that is replaced
        self.cancel_switch_hold()
        serial = (self.renderer_notice[0] + 1) if self.renderer_notice else 1
        self._notice_base = f"{what} at {time.strftime('%H:%M')}. The player restarted its video renderer."
        text = (self._notice_base[:-1] + f" and is resuming at {clock_text(self._resume['position'])}; "
                "frames in between are not shown.") if resume else self._notice_base
        self.renderer_notice = (serial, text)
        self._notice_osd = text if resume else None
        self.backend.note(text + f" ({detail})")
        if resume:
            self.loading, self.loaded = True, False   # the browser waits (state "loading") meanwhile
            self._update_awake()
        self.status.setText(f"{what} · restarting the video renderer…")
        self._restart_timer.start(self.RESTART_DELAY_MS)
        return True

    def _stop_after_loss(self, what, detail, ago):
        """A second loss within RESTART_WINDOW_S: stop, and say why."""
        self._restart_timer.stop()
        self.backend.cancel_restart()
        self.restart_pending = False
        self._resume = self._notice_osd = None
        since = f"{max(1, round(ago))} s" if ago < 60 else f"{round(ago / 60)} min"
        again = f"playing a video {self.RESTART_WINDOW_S // 60} minutes after the last restart starts the video renderer again."
        if what == self.DRIVER_RESET:
            why = ("The player does not restart again so soon, because a GPU that keeps resetting can hang the PC. "
                   f"Close other GPU programs; {again}")
        else:       # mpv itself stopped: nothing says the GPU did
            why = f"The player does not restart it again so soon: {again}"
        message = f"Playback stopped: {what[0].lower() + what[1:]} again, {since} after the last restart. {why}"
        self.journal.event("not restarting: " + player_log.scrub(f"{message} ({detail})"))
        self.backend.note(f"Player: not restarting the video renderer: {detail}")
        self.stopped_after_loss = True
        self._stop_what = what
        self.backend.failed = True
        if self.backend.process.state() != self.backend.process.ProcessState.NotRunning:
            self.backend.closing = True
            self.backend.process.kill()
        self.loading = self.loaded = False
        self._update_awake()
        # As a fatal backend error: the browser bridge returns playback to the page.
        self.backend.error.emit(message)

    def stopped_message(self):
        wait = self.RESTART_WINDOW_S - (time.monotonic() - self._restarts[-1])
        what = self._stop_what[0].lower() + self._stop_what[1:]
        why = " (a GPU that keeps resetting can hang the PC)" if self._stop_what == self.DRIVER_RESET else ""
        return (f"The video renderer is stopped: {what} again soon after a restart. It starts again for a "
                f"video played in {max(1, round(wait / 60))} min{why}.")

    def revive(self):
        """After a stop (a second loss), playing a video RESTART_WINDOW_S after the last restart
        starts a new mpv; the caller's open waits for its ready(). False while it is too soon,
        when mpv failed for another reason, or when the new mpv could not start."""
        if (not self.stopped_after_loss or self._closing or
                time.monotonic() - self._restarts[-1] < self.RESTART_WINDOW_S):
            return False
        self.stopped_after_loss = False
        self._restarts.append(time.monotonic())
        self.restart_pending = True
        self._restart_generation = self.backend.generation
        self.journal.event("starting the renderer again after the stop")
        self.backend.restart(self._start_backend)
        return not self.backend.failed

    def _restart_backend(self):
        if self._closing or not self.restart_pending:
            return
        # The owner's start: arguments rebuilt from the current settings (the local player's
        # audio output, languages and display mode can have changed since the first start).
        self.backend.restart(self._start_backend)

    def _restart_failed(self, _message):
        """A fatal backend error (the new mpv could not start or connect) ends a restart: nothing loads or
        plays then (_restart_mpv set loading for the resume)."""
        if self.restart_pending:
            self._restart_timer.stop()
            self.restart_pending = False
            self._resume = self._notice_osd = None
            self.loading = self.loaded = False
            self._update_awake()
