# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""What runs (design 10, picture_status): the stages in effect, and each stage's menu value and
status line."""
from PySide6.QtCore import QTimer

from . import chroma, dither, downscale, picture_status
from .config import CHROMA_SCALERS, DEBANDERS, denoise_mode, DEINTERLACERS, DITHERS, RESTORERS, SHARPENERS
from .picture_rate import fps_text
from .player_ui import DEBANDER_NAMES, RESTORER_NAMES

# A plugin picked by hand while its GPU programs are compiled in the background (Direct3D 11,
# PlayerWindow._slow_compile); Auto reads "Auto · preparing…"
PREPARING = "Preparing for this GPU…"


# What an Auto dithering choice picked (dither.plan methods), as menu values say it.
DITHER_PICKS = {"ed": "error diffusion", "temporal": "blue noise", "static": "static blue noise"}
# Denoise's row and status where Temporal is on but Denoise runs after the Dolby Vision enhancement layer, and
# where the GPU has too little video memory for it
DENOISE_NO_TEMPORAL = " · temporal not with the enhancement layer"
DENOISE_TEMPORAL_MEMORY = " · temporal needs more video memory"


def downscale_off(video_params):
    """Why Downscale is off for this video's transfer, or '': downscale.transfer is the video's own where
    Downscale takes it, 'bt.1886' with no video yet (nothing is shrunk), else None, and then mpv's
    Mitchell shrinks, said. Downscale never runs as another transfer than the video's."""
    if downscale.transfer(video_params) is not None:
        return ''
    name = video_params.get('gamma')
    if name in (None, '', 'auto', 'unknown'):
        return "transfer not known"
    return f'{name} not supported'


class StagesMixin:
    """What runs, as the menus and status lines say it. A part of PlayerWindow (app.py)."""

    # ---------------------------------------------------------------- what runs (design 10, picture_status)
    SCALING_MS = 150

    def _init_scaling(self):
        """The scaling's state on a new window (PlayerWindow.__init__)."""
        # What the renderer does with this video (picture_status, design 10 R2): the
        # rendered video rectangle (osd-dimensions) against the source rectangle
        # after video-crop, re-evaluated at most every SCALING_MS (osd-dimensions
        # changes on every resize step, video-params on per-frame HDR metadata).
        self.osd_dimensions = None
        self.video_crop = [None, None]   # video-out-params crop-w, crop-h
        self.scale_state = None          # picture_status.Scaling; None while unknown
        self._scaling_timer = QTimer(self)
        self._scaling_timer.setSingleShot(True)
        self._scaling_timer.setInterval(self.SCALING_MS)
        self._scaling_timer.timeout.connect(self._scaling_changed)

    def picture_stages(self):
        """picture_status Stages of Rescale (its row), its enlarging and shrinking steps (the I
        overlay's lines) and sharpening for this video."""
        bypass, video = self.compare.isChecked(), bool(self.video_params)
        scale = self.scale_state if video else None
        on = self.rescale.isChecked() and not bypass
        downscaling = picture_status.downscaling(self._after_doubler(scale), on,
                                                 "downscale" in self.active_shaders,
                                                 self.downscale_failed or self.downscale_error)
        gate = self.rescale_policy.double_above
        mine = self.your_shaders.doubler() if self._user_doubling() else None
        # a doubler of the user's own in Double's place is named where Double would be
        name = f"{mine.entry.name} (your doubler)" if mine is not None else None
        off = "" if mine is not None else self.doubler_off
        cost = None if mine else self.doubler_cost
        budget, ahead = None, None
        if cost is not None:
            if self._tier_motion_rate():
                budget = self.frame_budget()
            elif not self._motion_asked():
                if self._display_synced():
                    budget, ahead = self.frame_budget(), False
                if self._doubler_reading is not None:
                    reading, budget = self._judged_frame(self._doubler_reading, budget)
                    cost = cost._replace(frame=reading.frame)
                    ahead = reading.output_budgeted
        # Compare shows the setting (On or Off), as the other rows do
        return {"rescale": picture_status.rescale(None if bypass else scale, self.rescale.isChecked(),
                                                  self._upscale_state(),
                                                  self._after_doubler(scale) is not scale, off, gate,
                                                  "downscale" in self.active_shaders,
                                                  self.downscale_failed or self.downscale_error,
                                                  self.doubler_drops and mine is None, self.doubler_stepped, name=name),
                "upscaling": picture_status.upscaling(scale, on, off, cost, self.frame_rate(),
                                                      "" if mine else self._doubler_path(), self.doubler_model,
                                                      self._upscale_state(), gate, "" if mine else self.doubler_stepped,
                                                      name=name, room=self.doubler_up,
                                                      budget=budget, ahead=ahead, drops=self.doubler_drops and mine is None),
                "downscaling": downscaling,
                "sharpen": picture_status.sharpening(self.sharpen.isChecked() and not bypass, video,
                                                     self.sharpen_strength, self._sharpen_reason(),
                                                     SHARPENERS[self.sharpener.currentText()] == "auto",
                                                     self.sharpen_trc, self.sharpen_hdr)}

    def _upscale_state(self):
        """picture_status.enlarger's `upscale`: '' while Upscale's shader is loaded, why it is not
        (a failure, an unwritable file), None while Rescale is off (or Compare is on)."""
        if not self._upscale_chosen():
            return None
        if "upscale" in self.active_shaders:
            return ''
        if self.upscale_failed:
            return "Upscale failed on this GPU"
        return self.upscale_error or None

    def _upscale_chosen(self):
        """Rescale runs Upscale: it is on, its policy has Upscale and Compare is off (Upscale
        enlarges at or below the doubler's gate, and after the doubler above 2×)."""
        return self.rescale.isChecked() and not self.compare.isChecked() and self.rescale_policy.upscales

    def _upscale_enlarges(self):
        """Upscale enlarges now: the picture itself, or the doubled picture while the doubler runs
        (the picture it is given)."""
        return picture_status.upscale_runs(self._after_doubler(self.scale_state), self._upscale_state())

    def _after_doubler(self, scale):
        """The scaling libplacebo does after Double while it runs (the doubled
        picture to the window: a 1440p window downscales the 2160p doubled picture), else
        scale itself."""
        if (scale is not None and ("double" in self.active_shaders or self._user_doubling())
                and scale.doubles_by(self.rescale_policy.double_above)):
            return picture_status.doubled(scale)
        return scale

    def _user_doubling(self):
        """A doubler of the user's own runs in Double's place (gated as Double is: user_shaders.gated_text)."""
        return self.your_shaders.doubler() is not None and not self.compare.isChecked()

    def active_stages(self):
        """Names of our stages that run for this video, in the summary's order."""
        if self.compare.isChecked() or not self.video_params:
            return []
        stages = self.picture_stages()
        deinterlace = ((bool(self.deinterlace_active) or self._film_running())
                       and DEINTERLACERS[self.deinterlace.currentText()] != "no")
        # Rescale's plugins by name while they run, as a chain while the doubler runs ("Double →
        # Upscale", "Double → Downscale"); mpv's own scalers under Rescale on (a failure, one axis) as
        # "Rescale".
        doubling = self._after_doubler(self.scale_state) is not self.scale_state
        upscale, downscale = self._upscale_enlarges(), stages["downscaling"].active
        # what doubles: Double, or a doubler of the user's own in its place (named as picture_stages does)
        mine = self.your_shaders.doubler() if self._user_doubling() else None
        doubler = f"{mine.entry.name} (your doubler)" if mine is not None else "Double"
        steps = ([doubler] if doubling else []) + (["Upscale"] if upscale else ["Downscale"] if downscale else [])
        scales = bool(stages["upscaling"].active or downscale)
        rescale = " → ".join(steps) or "Rescale"
        # mpv's own deband is named as its row names it, not as the plugin
        deband = "mpv deband" if self.deband_active == "builtin" else "Deband"
        return [name for name, on in (("Deinterlace", deinterlace), ("Denoise", "denoise" in self.active_shaders),
                                      ("Restore", "rca" in self.active_shaders), (deband, self.deband_active is not None),
                                      (rescale, scales), ("Brightness and colour", "levels" in self.active_shaders),
                                      ("Motion", self.motion_running),
                                      ("Sharpen", stages["sharpen"].active)) if on]

    def picture_values(self):
        """Post-processing row values as in effect now (design 10 R1/R2): an Auto
        choice shows its pick, a switch that is on says whether it runs, one that is off says Off."""
        stages = self.picture_stages()
        return {"denoise": self._denoise_value(), "deband": self._deband_value(), "artifacts": self._artifact_value(),
                "rescale": stages["rescale"].value,
                # without a video (or in Compare) the choice, as Debanding's row says its own
                "sharpen": ((stages["sharpen"].value or self.sharpener.currentText()) if self.sharpen.isChecked()
                            else "Off"),
                "motion": self._motion_value(),
                "dither": self._dither_value(), "gpuFit": self._gpu_fit_value(),
                "chroma": self._chroma_value(), "deinterlace": self._deinterlace_value(),
                "shaders": self.your_shaders.value()}

    def _chroma_value(self):
        name = CHROMA_SCALERS[self.rescale_policy.chroma]
        if self.compare.isChecked() or not self.video_params:
            return name.split(" · ")[0]
        return picture_status.chroma_value(self._pixelformat(), self.rescale_policy.chroma,
                                           self._chroma_scaler(), self._chroma_off_now()) or name.split(" · ")[0]

    def _chroma_off_now(self):
        """Why Chroma, chosen, is off for this video ('' while it runs or is not chosen)."""
        return self.chroma_off if self._chroma_chosen() and self.video_params else ''

    def _chroma_line(self):
        """The chroma line (picture_status.chroma_line), with where Chroma runs on a Dolby Vision FEL video."""
        form = chroma.BASE_LAYER if self.chroma_base_layer else ""
        line = picture_status.chroma_line(self._pixelformat(), self._chroma_scaler(), self._chroma_off_now(), form)
        return f"{line} · Spline36 too slow on this GPU" if line and "bilinear" in self._tier_candidates_used else line

    def _chroma_status(self):
        line = self._chroma_line() if self.video_params else ""
        if line:
            return "Now " + line
        value = self._chroma_value() if self.video_params else ""
        return f"{value} · this video's colour is full resolution" if value.startswith("Not needed") else ""

    def _deinterlace_changed(self, *_):
        """Deinterlacing Off stops Auto's check (Off means off); Auto again restores film frames let go at a higher
        speed (player_rate._film_try_again; apply_picture follows this); either way the picture rate follows."""
        if DEINTERLACERS[self.deinterlace.currentText()] != "auto":
            self.field_check.cancel()
        else:
            self._film_try_again()
        self._picture_rate_changed()

    def _deinterlace_mode(self):
        """mpv's deinterlace for the choice: Auto's `auto`, but `no` once Auto's check found the
        picture progressive (field_check), or film in 3:2 pulldown whose film frames mpv's filters restore
        (player_rate._send_film, sent in the same pass); Off's `no`."""
        mode = DEINTERLACERS[self.deinterlace.currentText()]
        return "no" if mode == "auto" and (self._left_progressive() or self._film_ready()) else mode

    def _left_progressive(self):
        verdict = self.field_verdict
        return (DEINTERLACERS[self.deinterlace.currentText()] == "auto" and verdict is not None
                and verdict.progressive is True)

    def _deinterlace_value(self):
        name = self.deinterlace.currentText()
        if DEINTERLACERS[name] == "no" or not self.video_params:
            return name
        if self._left_progressive():
            return "Auto · progressive picture, not deinterlaced"
        if self._film_running():
            return "Auto · film frames restored"
        if self.deinterlace_active is None:
            return name
        if self.deinterlace_active and self.deint_failed:
            return "Auto · failed"
        if self.deinterlace_active and self.deint_copy:
            return "Auto · active (CPU)"
        return "Auto · active" if self.deinterlace_active else "Auto · not interlaced"

    def _deinterlace_status(self):
        if DEINTERLACERS[self.deinterlace.currentText()] == "no":
            return "Deinterlacing off · interlaced video shows combing"
        if not self.video_params or self.deinterlace_active is None:
            return ""
        if self.deinterlace_active and self.deint_failed:
            return "Deinterlacing failed for this video's frames · see the Playback log"
        if self.deinterlace_active and self._film_wanted():
            return ("Deinterlacing this video until its film frames are restored: the picture is film in 3:2 "
                    f"pulldown (checked {self.field_verdict.summary()})")
        verdict = self.field_verdict
        if self.deinterlace_active and verdict is not None and verdict.film:
            return ("Deinterlacing this video: the picture is film in 3:2 pulldown, but its film frames are not "
                    f"restored: {self._film_unrestored()} (checked {verdict.summary()})")
        if self.deinterlace_active and verdict is not None and verdict.film_refused:
            return f"Deinterlacing this video: the picture is interlaced (checked {verdict.summary()})"
        if self.deinterlace_active and self.deint_copy:
            return (f"Deinterlacing this video on the CPU: this mpv has no deinterlacer for "
                    f"{self.deint_copy.removesuffix('-copy')} frames, so it decodes with {self.deint_copy}")
        if self._left_progressive():
            return ("Not deinterlaced: the frames are marked interlaced, but the picture is progressive "
                    f"(checked {self.field_verdict.summary()})")
        if self._film_running():
            return (f"Film frames restored: the picture is film in 3:2 pulldown, shown at "
                    f"{fps_text(self.filtered_fps())} fps (checked {self.field_verdict.summary()})")
        if not self.deinterlace_active:
            return "Not needed · this video is progressive"
        if self.field_check.running:
            return "Deinterlacing this video (its frames are marked interlaced) · checking the picture…"
        if verdict is not None and verdict.progressive is False:
            return f"Deinterlacing this video: the picture is interlaced (checked {verdict.summary()})"
        if verdict is not None:
            return ("Deinterlacing this video (its frames are marked interlaced; the check could not tell: "
                    f"{verdict.reason})")
        if self.field_unchecked:
            return f"Deinterlacing this video (its frames are marked interlaced; not checked: {self.field_unchecked})"
        return "Deinterlacing this video (its frames are marked interlaced)"

    def _deband_value(self):
        name = self.debander.currentText()
        short = DEBANDER_NAMES.get(name, name)
        if not self.deband.isChecked():
            return "Off"
        if self.compare.isChecked() or not self.video_params:
            return short    # without a video the pick is not known: no guess
        auto = DEBANDERS[name] == "auto"
        if self.deband_active not in (None, "builtin"):
            preset = (self.deband_preset or self.deband_choice.preset) if auto else DEBANDERS[name]
            return picture_status.deband_auto_value(preset) if auto else short
        if self.deband_active == "builtin":
            return "mpv built-in · too slow on this GPU" if DEBANDERS[name] != "builtin" else short
        if self.deband_error:
            return "Off · shader could not be written"      # not Auto's decision
        if "pmp" in self.hook_idle:
            return "Off · did not run"
        if self.deband_failed:
            return "Off · failed on this GPU"
        if not self.video_format.supported:
            return f"Off · {self.video_format.reason}"      # Auto never judged it: no Auto · off (R1)
        if auto and self._deband_pending():
            return "Auto · preparing…"      # waits for its GPU programs (_deband_waiting)
        if not auto and self._deband_pending():
            return PREPARING                # a hand-picked preset on Direct3D 11 (_deband_waiting)
        return "Auto · off" if auto else "Off for this video"

    def _denoise_label(self):
        """The chosen strength's label, with ' · temporal' when Temporal is on (' · temporal too slow' while Fit
        to this GPU's step turns it off, DENOISE_NO_TEMPORAL where Denoise runs after the Dolby Vision
        enhancement layer, where Temporal cannot run, DENOISE_TEMPORAL_MEMORY where the GPU has too little video
        memory for it: _denoise_memory_short)."""
        if not self.denoise_temporal.isChecked():
            return self.denoiser.currentText()
        if self.denoise_format.after:
            return self.denoiser.currentText() + DENOISE_NO_TEMPORAL
        if self._denoise_memory_short():
            return self.denoiser.currentText() + DENOISE_TEMPORAL_MEMORY
        if "denoise_temporal" in self._tier_candidates_used:
            return self.denoiser.currentText() + " · temporal too slow"
        return self.denoiser.currentText() + " · temporal"

    def _denoise_memory_short(self):
        """The GPU mpv renders on has less video memory than Temporal needs at this video's size
        (denoise.temporal_memory; quality_tiers.video_memory: dedicated memory, or an integrated GPU's dedicated
        and shared memory together; on Direct3D 11 too, the Vulkan probe's answer says whether it is integrated
        where it has one, and until it answers DXGI's dedicated memory does). False while the GPU or its memory is
        not known."""
        from . import denoise, matrix_cores, quality_tiers
        api = self.render_api()
        if api not in ("vulkan", "d3d11") or not self.denoise_format.width:
            return False
        device = matrix_cores.device() if api == "vulkan" else matrix_cores.answered()
        if device is matrix_cores.PENDING:
            if api == "vulkan":
                return False    # the probe's answer re-applies the picture (_matrix_cores_known)
            device = None       # Direct3D 11: the 512 MiB rule until the answer re-applies the picture
        self._denoise_memory = quality_tiers.video_memory(api, device)
        if self._denoise_memory is None:
            return False
        return self._denoise_memory[0] < denoise.temporal_memory(self.denoise_format.width, self.denoise_format.height,
                                                                 api)

    def _denoise_memory_note(self):
        """The Playback log's line where Temporal does not run for want of video memory (_denoise_memory_short)."""
        from . import denoise
        have, integrated = self._denoise_memory
        w, h = self.denoise_format.width, self.denoise_format.height
        kind = "dedicated and shared video memory (integrated GPU)" if integrated else "dedicated video memory"
        return (f"Denoise runs without Temporal: the GPU has {have >> 20} MiB of {kind}, Temporal needs "
                f"{denoise.temporal_memory(w, h, self.render_api()) >> 20} MiB at {w}×{h}")

    def _denoise_temporal_runs(self, stepped=True):
        """Temporal is on and can run: not turned off by Fit to this GPU's step (`stepped` False: as without it),
        nor after the Dolby Vision enhancement layer (it cannot run at that stage), nor on a GPU with too little
        video memory for it (_denoise_memory_short)."""
        return (self.denoise_temporal.isChecked() and not (stepped and self._tier_candidate("denoise_temporal"))
                and not self.denoise_format.after and not self._denoise_memory_short())

    def _denoise_mode(self):
        """The luxacris.denoise strength the settings choose (config.denoise_mode: strength and Temporal), without
        Temporal where it does not run (_denoise_temporal_runs)."""
        return denoise_mode(self.denoiser.currentText(), self._denoise_temporal_runs())

    def _denoise_value(self):
        if not self.denoise.isChecked():
            return "Off"
        name = self._denoise_label()
        if self.compare.isChecked() or not self.video_params:
            return name
        if "denoise" in self.active_shaders:
            # where Fit to this GPU gives something up for Denoise, or frames drop with it: ' · costs Double on
            # this GPU' (design 11.20)
            return name + self._denoise_costs()
        if not self.denoise_format.supported:
            return f"Off · {self.denoise_format.reason}"
        if "denoise" in self._tier_candidates_used:
            return "Off · too slow on this GPU"
        if self._denoise_wait:
            return PREPARING                # on Direct3D 11 (_denoise_waits)
        if self.denoise_error:
            return "Off · shader could not be written"
        if "denoise" in self.hook_idle:
            return "Off · did not run"
        if self.denoise_failed:
            return "Off · failed on this GPU"
        return "Off for this video"

    def _artifact_value(self):
        name = self.restorer.currentText()
        short = RESTORER_NAMES.get(name, name)
        if not self.artifacts.isChecked():
            return "Off"
        if self.compare.isChecked() or not self.video_params:
            return short
        auto = RESTORERS[name] == "auto"
        if "rca" in self.active_shaders:
            preset = self.rca_choice.preset if auto else RESTORERS[name]
            luma = " · luma only" if self.rca_tier == "luma" else ""     # Fit to this GPU (design 11.20)
            if self.doubler_model == "streamed" and self._stream_stepped:
                luma = " · no chroma · luma by Double Stream" if luma else " · luma by Double Stream"
            return (picture_status.restore_auto_value(preset) if auto else short) + luma
        if self.rca_tier == "off":
            return "Off · too slow on this GPU"                 # Fit to this GPU's step, not Auto's decision
        if self.rca_error:
            return "Off · shader could not be written"   # not Auto's decision (R1)
        if "rca" in self.hook_idle:
            return "Off · did not run"                    # not Auto's decision either
        if self.rca_failed:
            return "Off · failed on this GPU"
        if not self.rca_format.supported:
            return f"Off · {self.rca_format.reason}"      # Auto never judged it: no Auto · off (R1)
        if not auto and self._rca_hand_waits():
            return PREPARING                    # a hand-picked preset on Direct3D 11 (_rca_shader)
        if auto:
            if self.rca_choice.preset and self._rca_pending():
                return "Auto · preparing…"      # waits for its GPU programs (_rca_waiting)
            if not self.rca_choice.reason:
                return "Auto · …"               # not decided yet (codec or bitrate unknown)
        return "Auto · off" if auto else "Off for this video"

    def _dither_value(self):
        name = self.dither.currentText()
        method = self.dither_method
        if not self.video_params or method is None or self.compare.isChecked():
            return name
        if self.dither_stepped:
            return "Blue noise · too slow on this GPU"
        if DITHERS[name] == "auto":
            if self.output_depth is None and not dither.float_format(self.swapchain_format):
                return "Auto · …"               # the output depth decides; mpv reports it after a frame
            return f"Auto · {DITHER_PICKS[method]}"
        if DITHERS[name] == method:
            return name
        pick = DITHER_PICKS[method]     # e.g. error diffusion on a floating-point output
        return f"{pick[:1].upper()}{pick[1:]} · {DITHER_PICKS.get(DITHERS[name], name)} cannot run here"

    def _scale_status(self, key):
        """'Active · 1920×1080 → 3840×2160 · Lanczos', 'Not needed · 3840×2160 shown 1:1', or ''."""
        scale, stage = self.scale_state, self.picture_stages()[key]
        if scale is None or stage.active is None:
            return ""
        if stage.line:
            after = self._after_doubler(scale)
            then = (picture_status.after_doubler(after, self._upscale_state())
                    if key == "upscaling" and after is not scale else "")
            return ("Active · " if stage.active else "Now ") + stage.line + (f" · then {then}" if then else "")
        # one axis shrinks, one grows: dscale enlarges too (the Downscaling line has the sizes)
        return f"{stage.value if scale.mixed else 'Not needed'} · {scale.text()}"

    def _schedule_scaling(self):
        # Not restarted: a stream of changes (a resize drag, per-frame video-params)
        # is evaluated every SCALING_MS, the last one included.
        if self.scale_state != picture_status.scaling(self.video_params, self.video_crop, self.osd_dimensions):
            self._hook_reset()     # frames from now on may be the new size's, before scale_state says so
        if not self._scaling_timer.isActive():
            self._scaling_timer.start()

    def _scaling_changed(self):
        """SCALING_MS after a change of the window, the video or what runs: the
        scale, then every view of what runs (the stats, an open menu page, the
        status bar), each re-rendered only when what it shows changed."""
        scale = picture_status.scaling(self.video_params, self.video_crop, self.osd_dimensions)
        self._motion_follow()
        if scale != self.scale_state:
            self.scale_state = scale
            self._hook_reset()
            self._show_stats()
            if (self.doubler_off.startswith("being prepared") and self._doubles_now()
                    and self.rca_warmup is not None and self._doubler_wanted):
                self._doubler_waiting(self._doubler_wanted)    # now the picture waits for it
            if self._held_failure is not None and scale is not None:
                held, self._held_failure = self._held_failure, None
                self._shader_failed(held)       # the size says which scaler ran
            self._tier_rescaled()
            self._watch_hooks()                 # a scaler that runs at this size is checked at it
            if scale is not None:
                self.presets.video_known()      # the selection rules choose this video's preset
        if self._doubler_reach is not None and self._doubler_reachable() != self._doubler_reach:
            self.apply_picture()        # a zoom, a crop or another screen: the doubler can (or no longer can) double
        elif self.loaded and self._sharpen_due():
            self.apply_picture()        # Sharpen's Auto chooses otherwise at this size (its bands, Double's gate)
        if self.loaded and not self.compare.isChecked() and self.status.text().startswith("Picture: "):
            text = self._picture_status_text()
            if text != self.status.text():
                self.status.setText(text)
        menu = getattr(self, "settings_menu", None)
        if menu is not None:
            menu.refresh_picture()
            if hasattr(menu, "refresh_status"):
                menu.refresh_status()      # the Local Player's main page (its Post-processing row)

    def _picture_status_text(self):
        return f"Picture: {self.picture_summary()} · Space: pause / B: compare / F: full screen"
