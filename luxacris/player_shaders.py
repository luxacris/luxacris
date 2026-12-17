# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Each plugin's shader for this video, and why one is off: Denoise, Restore, Deband, Chroma,
Double, Upscale, Downscale, Motion, Sharpen and Dither; Auto's choices, the shader worker and
the background compiles they wait for."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import logging
import math
from pathlib import Path
import os

from PySide6.QtCore import Qt, QTimer

from . import (chroma, dither, doubler, gpu_api, levels, matrix_cores, motion, motion_rate, downscale,
               picture_status, pmp_deband, quality_tiers, rca, room, shader_forms, shader_names, shader_warmup,
               shader_write, upscale)
from . import sharpen as sharpener
from . import denoise as dnz
from .rca import auto as rca_auto
from .pixel_formats import decoded, layout as pixel_layout
from .config import (CHROMA_PLUGIN, CHROMA_CSCALE, DEBANDERS, DITHERS, DOUBLER_MODELS, PLAIN_SCALER, RESTORERS,
                     COMPACT_HOOKS_PATCH, OUTPUT_FLOAT32_PATCH, PEAK_ON_GPU_PATCH, SHADER_CACHE, SHARPENERS, SUBTITLES_AS_ON_SDR,
                     SUBTITLES_AS_ON_SDR_PATCH, SUBTITLES_AS_ON_SDR_VULKAN_PATCH, subtitles_as_on_sdr_asked, with_dither,
                     IMAGE_SUBS_SCALE_PATCH, CONVERTED_PATCH, GRAIN_AFTER_PATCH, DOVI_COMPOSED_PATCH,
                     with_image_subs_scale, NEXT_FRAME_AHEAD_PATCH, with_next_frame_ahead,
                     with_hook_formats_arguments, with_hook_formats, with_output_float32, with_peak_on_gpu,
                     with_peak_on_gpu_arguments,
                     with_subtitles_as_on_sdr, denoise_mode, with_room, with_surround, SURROUND_PATCH, LEVELS_PATCH,
                     with_libplacebo, ShaderChain)
from .display_output import display_arguments
from .player_motion import FASTER_SLOW, MOTION_NAMES, MOTION_WAITING, WAITING, faster_shown
from .picture_status import Reason
from .player_passes import SCALER_IDLE
from .player_stages import downscale_off

log = logging.getLogger(__name__)

# Why Brightness, Contrast and Saturation do not run on an output whose signal they have no form for
# (luxacris.levels.form; DisplayIntegration.output_signal's transfers; the player itself asks for SDR or PQ)
LEVELS_OFF = {'hlg': 'not on an HLG output', 'linear': 'not on a linear-light output'}
# Why they do not run with an mpv whose renderer lacks them in its conversion to the output (config.LEVELS_PATCH)
LEVELS_UNCARRIED = "this mpv's renderer lacks them"

# Fit to this GPU's Restore steps (design 11.20), as the Artifact removal status says them.
RESTORE_LUMA_ONLY = "luma only for this GPU"
RESTORE_TOO_SLOW = "Restore too slow on this GPU"
# Why Fit to this GPU's Double Stream step is passed over where only Restore's variant beside it cannot be
# written ('Double Stream needs …', the Fit line's 'not available: …' and the Playback log)
STREAM_RESTORE_UNWRITTEN = "needs Restore's shader beside it, which could not be written"
# Fit to this GPU's Double Stream in Double Movie's place (design 11.20): it restores luma itself
RESTORE_BY_STREAM = "luma restored by Double Stream for this GPU"
RESTORE_CHROMA_OFF = "chroma off for this GPU"


def _reason(error):
    """An error as a row or a Playback log line says it: an OSError's own words without its path (paths
    carry the user's name), any other error's text, or a plain phrase for an error with none."""
    return getattr(error, 'strerror', None) or str(error) or 'an unexpected error'


class ShadersMixin:
    """The shaders of the picture chain. A part of PlayerWindow (app.py)."""

    STAGES_FRAMES = 2           # frames rendered after the 32-bit output stages were asked for (_stages_rendered)
    STAGES_SETTLE_MS = 300      # then this long without libplacebo's warning

    def _init_downscale_upscale(self):
        """Downscale's and Upscale's state on a new window (PlayerWindow.__init__)."""
        self.downscale_trc = downscale.transfer(None)
        self.downscale_failed = False
        self.downscale_error = ''         # why Downscale is off: its shader could not be written, or did not run
        self.upscale_failed = False
        self.upscale_error = ''           # why Upscale is off: its shader could not be written, or did not run

    def _upscale_shader(self):
        """Upscale's shader, or None to keep mpv's scale (the status then says why:
        upscale_failed or upscale_error)."""
        self.upscale_error = ''
        if not self._upscale_chosen() or self.upscale_failed:
            return None
        if "upscale" in self.hook_idle:
            self.upscale_error = f"Upscale {SCALER_IDLE}"
            return None
        try:
            api = self._render_api_now()
            return self._cached(('upscale', api), lambda: upscale.shader_file(SHADER_CACHE, api=api))
        except (OSError, ValueError) as error:
            self._player_note(f"Upscale unavailable, using mpv's scale: {_reason(error)}")
            self.upscale_error = "Upscale shader could not be written"
            return None

    def _init_chroma(self):
        """Chroma's state on a new window (PlayerWindow.__init__)."""
        # Chroma (Rescale's chroma choice Chroma · detail, luxacris.chroma): this video's siting or why it
        # cannot run, a GPU failure, why it is off now ('' while it runs or is not chosen) and the reason
        # the Playback log has said for this file.
        self.chroma_siting = chroma.siting(None)
        self.chroma_failed = False
        self.chroma_off = ''
        self.chroma_base_layer = False  # Chroma runs on the Dolby Vision base layer (chroma.on_base_layer)
        # Spline36 is the chain's chroma scaler: Rescale asks for it (chosen, or under Chroma where Chroma does
        # not run) and no Chroma shader is in the chain (_chroma_shader decides it once a picture). The one fact
        # Fit to this GPU's Bilinear step reads: its saving (_tier_costs), the cscale sent, the row and line.
        self.spline36_chroma = False
        self._chroma_said = ''
        self._chroma_warm_jobs = ()     # the warm-up jobs last asked for (shader_warmup.ChromaClass)

    def _chroma_scaler(self):
        """The cscale that runs (config.picture_properties), or CHROMA_PLUGIN while its shader is loaded."""
        if self.compare.isChecked() or not self.rescale.isChecked():
            return PLAIN_SCALER     # Rescale off scales plainly, as Compare original shows it
        if self.rescale_policy.chroma == CHROMA_PLUGIN:
            if "chroma" in self.active_shaders:
                return CHROMA_PLUGIN
            return "bilinear" if self._bilinear_stepped() else CHROMA_CSCALE[CHROMA_PLUGIN]
        return "bilinear" if self._bilinear_stepped() else self.rescale_policy.chroma

    def _bilinear_stepped(self):
        """Fit to this GPU's candidate step Bilinear in place of Spline36 is taken, and Spline36 is the chain's
        chroma scaler (spline36_chroma)."""
        return self._tier_candidate("bilinear") and self.spline36_chroma

    def _chroma_chosen(self):
        """Rescale's chroma choice Chroma · detail applies: Rescale on, Compare off."""
        return (self.rescale.isChecked() and not self.compare.isChecked()
                and self.rescale_policy.chroma == CHROMA_PLUGIN)

    def _chroma_shader(self, bypass, double=None):
        """Chroma's shader for this video, or None. Where it cannot run (chroma_off says why, as do
        the Playback log, the chroma line and the pipeline editor), mpv's cscale under it scales the
        chroma (config.CHROMA_CSCALE). `double`: the doubler's shader in this chain (the Chroma file
        made to run with it is loaded). Video with full-resolution chroma (4:4:4, RGB) has
        none to upscale: nothing is off and nothing is said. Sets spline36_chroma."""
        self.chroma_off = ''
        asked = self.rescale_policy.chroma
        self.spline36_chroma = (not bypass and self.rescale.isChecked()
                                and picture_status.pixel_layout(self._pixelformat())[1] not in (None, "4:4:4")
                                and CHROMA_CSCALE.get(asked, asked) == "spline36")
        if bypass or not self._chroma_chosen():
            return None
        where, why = self.chroma_siting
        if why == chroma.FOR_420:
            bits, layout = picture_status.pixel_layout(self._pixelformat())
            if bits is not None and layout in (None, "4:4:4"):
                return None
        why = self._chroma_problem()
        fmt = self.doubler_format

        def variant(loaded):
            return chroma.Double(fmt.width, fmt.height, self.rescale_policy.double_above) if loaded else None
        if not why:
            # Fit to this GPU's cache key names the file that runs without its steps: the variant for
            # Double where Double would run (_tier_wants, filled by _doubler_shader before this)
            wanted = variant(double or self._tier_wants.get("double"))
            api = self._render_api_now()
            key = ("chroma-name", where, wanted, api)
            if key not in self._shader_files:
                self._shader_files[key] = chroma.shader_path(where, SHADER_CACHE, wanted, api=api).name
            self._tier_wants["chroma"] = self._shader_files[key]
        if not why:
            run = variant(double)
            try:
                shader = self._cached(('chroma', where, run, api),
                                      lambda: chroma.shader_file(where, SHADER_CACHE, run, api=api))
            except (OSError, ValueError) as error:
                self._player_note(f"Chroma shader could not be written: {_reason(error)}")
                why = "shader could not be written"
            else:
                self.spline36_chroma = False     # Chroma scales the chroma (on Dolby Vision's base layer: the
                # enhancement layer's Spline36 passes beside it are not Bilinear's to take)
                self._chroma_warm(where, bool(run))
                if self.chroma_base_layer and self._chroma_said != chroma.BASE_LAYER:
                    self._chroma_said = chroma.BASE_LAYER
                    self._player_note(f"Chroma runs {chroma.BASE_LAYER} (FEL): "
                                      "the enhancement layer is added after it")
                return shader
        self.chroma_off = why
        if why != self._chroma_said and why != chroma.FIRST_FRAME:
            self._chroma_said = why
            # the cscale that runs in Chroma's place (_chroma_scaler): Fit to this GPU may step it to bilinear
            scaler = "bilinear" if self._bilinear_stepped() else CHROMA_CSCALE[CHROMA_PLUGIN]
            self._player_note(f"Chroma off: {why}; {picture_status.SCALER_NAMES[scaler]} scales the chroma")
        return None

    def _chroma_jobs(self, where, double):
        """The warm-up jobs of this video's Chroma: its passes at the picture's size and, with the
        doubler loaded (`double`), those where Double runs (the window's size decides which run)."""
        src = shader_warmup.source(self.hooked_params())
        params = self.video_params or {}
        lay = pixel_layout(decoded(params) or '')
        width, height = int(params.get("w") or 0), int(params.get("h") or 0)
        api = self._render_api_now()
        classes = [shader_warmup.chroma_class(where, width, height, lay[0] if lay else 0, run, api)
                   for run in ((False, True) if double else (False,))]
        return tuple((cls, src) for cls in classes if cls is not None and src)

    def _chroma_warm(self, where, double):
        """Chroma's programs are prepared for this GPU in the background (shader_warmup), behind
        the jobs a picture waits for; nothing waits for them."""
        if self.rca_warmup is None:
            return
        jobs = self._chroma_jobs(where, double)
        if jobs and jobs != self._chroma_warm_jobs:
            self._chroma_warm_jobs = jobs
            self.rca_warmup.request(prewarm=jobs, behind=True)

    def _chroma_problem(self):
        if self.chroma_siting[1]:
            return self.chroma_siting[1]
        if self.chroma_failed:
            return "failed on this GPU"
        if "chroma" in self.hook_idle:
            return self._hook_idle_reason()
        return chroma.CUSTOM if self._custom_on_chroma() else ''

    def _custom_on_chroma(self):
        """One of your shaders that runs works on the chroma planes or resizes the luma plane
        (user_shaders.Shader.chroma_conflict)."""
        return any(state.shader.chroma_conflict() for state in self.your_shaders.running())

    def _pixelformat(self):
        params = self.video_params or {}
        return params.get("hw-pixelformat") or params.get("pixelformat")

    def _dither_fit_step(self):
        """The Fit step for the depth Dither's plan actually uses, including 8 bits on an unknown output."""
        if self._dither_planned is not None:
            method, bits, _ = self._dither_planned[1]
            if method == 'ed':
                return 'dither10' if bits == 10 else 'dither'
        return None

    def _with_dither(self, props, bypass):
        """Output dithering; Compare shows mpv's default (static blue noise)."""
        mode = 'static' if bypass else DITHERS[self.dither.currentText()]
        planned = self._dither_plan(mode)
        self._dither_planned = (mode, planned)      # re-planned when the picture rate changes
        method, bits, self.dither_status = planned
        step = self._dither_fit_step()
        self.dither_stepped = self._tier_apply_candidate(step)
        self._tier_dither = None
        if self.dither_stepped:
            # Fit to this GPU's step (at 10 bits its first; at 8 a candidate): mpv's temporal blue noise in its place,
            # said
            if step == "dither10":
                # the chain's cache key holds Dither as it runs without the step (_tier_cache_parts): its file
                # and whether the 32-bit stages are asked for
                try:
                    name = Path(self._cached(('dither', 10), lambda: dither.shader_file(10, SHADER_CACHE))).name
                except (OSError, ValueError):
                    name = None
                self._tier_dither = (name, self._output_float32_wanted(mode, 'ed', 10))
            method, bits = 'temporal', None
            self.dither_status = "libplacebo temporal blue noise · error diffusion too slow on this GPU"
        shader = None
        if method == 'ed':
            try:
                shader = self._cached(('dither', bits), lambda: dither.shader_file(bits, SHADER_CACHE))
            except (OSError, ValueError) as error:
                self._player_note(f"Error-diffusion dither unavailable, using libplacebo's dither: {_reason(error)}")
                # libplacebo's dither is mpv's own baseline (there is no undithered
                # output); the status says why error diffusion is not running.
                method, bits = 'temporal', None
                self.dither_status = f"libplacebo temporal blue noise · error diffusion unavailable: {_reason(error)}"
        self.dither_method = method
        want = self._output_float32_wanted(mode, method, bits)
        if want and (self._stages_state == 'unchecked' or self._stages_state == 'armed' and not self.output_float32_on):
            # checked by the frames mpv renders after the option is sent (_stages_rendered)
            self._stages_state, self._stages_frames = 'armed', 0
        self.output_float32_on = bool(want)
        # On Vulkan mpv's dither-depth=auto takes the display's depth, not capped by the swapchain's: libplacebo's
        # dither is given the depth that reaches the display (dither.output_depth; on Direct3D 11 auto is that
        # depth already). Compare keeps mpv's default.
        depth = self.output_depth if not bypass and self.render_api() == 'vulkan' else None
        return with_output_float32(with_dither(props, method, bits, shader, depth), want)

    def _init_room(self):
        """Room's state on a new window (PlayerWindow.__init__)."""
        # why Room is off for the session, '' while it is not: its shader "failed on this GPU" (libplacebo
        # keeps a failed shader off as long as the mpv runs) or "its shader could not be written"
        self.room_failed = ""
        self.room_active = None     # (room, peak) of the Room that runs (in the colour mapping or its shader), None

    def _room_wanted(self, chain=None):
        """(room, peak) of the Room the picture should run now with the shaders `chain` (None: the ones sent last),
        None for none (display_output.room_plan says why, in Room's place: room_mapped; none after its shader failed,
        nor before the window has its display settings)."""
        display = getattr(self, "display", None)
        plan = display.room_plan(self.room_mapped(chain)) if display is not None else None
        return (plan.room, plan.peak) if plan is not None and plan.active and not self.room_failed else None

    def _with_room(self, props):
        """Room (the HDR page) where _room_stage puts it: in the renderer's colour mapping, Room's part of
        libplacebo-opts (config.with_surround); else its shader, the last before Dither, at its hook stage, and its
        power 0 in libplacebo-opts (sent wherever it is not in the mapping, on a build that has the options). Compare
        shows the picture without it (DisplayIntegration.effective)."""
        wanted, self.room_active = self._room_wanted(props["glsl-shaders"]), None
        stage = self._room_stage(props["glsl-shaders"]) if wanted is not None else None
        if stage == room.MAPPING:
            self.room_active = wanted
            return with_surround(props, room.exponent(wanted[0]), wanted[1])
        props = with_surround(props, 0 if self._surround_carried() else None)
        if wanted is None:
            return props
        try:
            shader = self._cached(("room", *wanted, stage), lambda: room.shader_file(*wanted, SHADER_CACHE, stage))
        except (OSError, ValueError) as error:
            self.room_failed = "its shader could not be written"
            self._player_note(f"Room is off: its shader could not be written: {_reason(error)}")
            return props
        self.room_active = wanted
        return with_room(props, shader)

    def _room_stage(self, chain):
        """Where Room runs, the one rule for it: in the renderer's colour mapping (room.MAPPING: no pass of its own,
        once per frame, before Sharpen) where this mpv's build has it (config.SURROUND_PATCH) and sets a picture
        change's options together (config.TOGETHER_PATCH: the backend's options_together), and neither Motion's
        pictures nor your shaders at Output are in `chain`; else its shader at a hook stage (room.STAGES), the
        frame's (_frame_stage), once per frame, unless Motion's pictures or your shaders at Output are in `chain`:
        Room comes after them (before them its picture differs visibly), at OUTPUT. The levels, made for the picture
        without Room, come before Room's part in the conversion."""
        after = any(kind in ("motion", "custom_output") for kind in chain.stages)
        if (not after and self._surround_carried()
                and getattr(self.backend, "options_together", False)):
            return room.MAPPING
        return "OUTPUT" if after else self._frame_stage()

    def room_mapped(self, chain=None):
        """Whether Room's place is the renderer's colour mapping with the shaders `chain` (_room_stage; None: the
        ones sent last), which decides before the output does (display_output.room_plan)."""
        if chain is None:
            chain = self._tier_applied[0] if self._tier_applied is not None else ShaderChain()
        return self._room_stage(chain) == room.MAPPING

    def _surround_carried(self):
        from . import mpv_build
        return mpv_build.carries(getattr(self.backend, "mpv_path", None), SURROUND_PATCH)

    def _room_follows(self):
        """Set the picture again where Room's shader is no longer the one it should run: its choice, the
        video's kind, the output's signal or the peak changed. While a file is being opened only Room's
        shader changes in the outgoing video's picture (_room_swap)."""
        if self._closing or self._room_wanted() == self.room_active:
            return
        if self._room_leaving():
            self._room_swap()
        elif self.loaded:
            self.apply_picture()    # (not loaded: no video, or one whose picture start-file set)

    def _room_leaving(self):
        display = getattr(self, "display", None)
        return display is not None and display.leaving()

    def _room_swap(self):
        """While a file is being opened (until its start-file) the picture is the outgoing video's: only Room
        changes in the picture last sent (its shader in the chain, its part of libplacebo-opts), and nothing of the
        incoming video's picture is built or sent before its start-file (apply_picture then). Each swap starts from
        the picture apply_picture sent."""
        if self._tier_applied is None:
            return      # nothing sent, or Compare's picture (no Room in it)
        chain, props = self._tier_applied
        kept = [(path, stage) for path, stage in zip(chain, chain.stages) if stage != "room"]
        props = self._with_room({**props, "glsl-shaders": ShaderChain([path for path, _ in kept],
                                                                      [stage for _, stage in kept])})
        chain = props["glsl-shaders"]
        self._chain_known(chain)
        self.backend.set("glsl-shaders", chain)
        if self._surround_carried():
            self.backend.set("libplacebo-opts", props["libplacebo-opts"])

    def _output_float32_carried(self):
        from . import mpv_build
        return mpv_build.carries(getattr(self.backend, "mpv_path", None), OUTPUT_FLOAT32_PATCH)

    def _init_dither(self):
        """Dither's state on a new window (PlayerWindow.__init__)."""
        self.dither_status = ''
        self.dither_failed = False  # the error-diffusion shader failed on this GPU (session)
        # The output stages in 32-bit float for Dither at 10 bits, in this mpv (ShadersMixin._output_stages):
        # 'unchecked', 'armed' (asked for, counting the frames rendered since), 'settling', 'exact' or 'refused'
        self._stages_state = 'unchecked'
        self._stages_frames = 0
        self._tier_dither = None      # Dither at 10 bits as without Fit's step: (file, 32-bit stages) for the key
        self._stages_token = None
        self._target_seen = False   # this mpv has rendered a frame (it reported its output target)
        self.output_float32_on = False      # the picture asks for 32-bit output stages
        self.dither_method = None        # the applied dither.plan method
        self._dither_planned = None      # (mode, dither.plan) of the last apply_picture
        self.dither_stepped = False      # Fit to this GPU's step: blue noise in error diffusion's place
        # Output depth from mpv's video-target-params (None: unknown, e.g. OpenGL or before the first frame).
        self.swapchain_format = ''
        self.output_depth = None

    def _new_mpv_dither(self):
        """A new mpv (_ready): its output stages in 32-bit float are not checked yet, and it has rendered
        nothing."""
        self._stages_state, self._stages_token, self._target_seen = 'unchecked', None, False

    def _output_stages(self):
        """The output stages in 32-bit float as dither.plan takes them: None where this mpv's build has none,
        EXACT once a frame rendered with them and libplacebo did not refuse them (its warning,
        config.OUTPUT_FLOAT32_REFUSED), REFUSED after that warning, CHECKING before."""
        if not self._output_float32_carried():
            return None
        return {'exact': dither.EXACT, 'refused': dither.REFUSED}.get(self._stages_state, dither.CHECKING)

    def _output_float32_wanted(self, mode, method, bits):
        """Whether the picture asks for the output stages in 32-bit float: where the error diffusion runs at 10
        bits on them (a chosen Error diffusion at 10 bits: until libplacebo refuses them), and, not confirmed yet,
        where Auto would run it with them or before this mpv's first frame (its depth unknown): that frame then
        checks them. None on a build without the option."""
        if not self._output_float32_carried():
            return None
        if mode not in ('auto', 'ed') or self._stages_state == 'refused':
            return False
        if method == 'ed' and bits == 10:
            return True
        if self._stages_state == 'exact':
            return False
        return not self._target_seen or self._dither_plan(mode, stages=dither.EXACT)[:2] == ('ed', 10)

    def _stages_rendered(self, shown=False):
        """mpv rendered a frame (its output target reported, or a new position `shown`). libplacebo checks the
        32-bit stages in pass_init at every render with the option and warns at every one it cannot give them
        (config.OUTPUT_FLOAT32_REFUSED), so a frame rendered with the option and no warning after it means they are
        in effect. The check counts STAGES_FRAMES frames after the option was sent (the first may have been
        rendered before mpv applied it), then waits STAGES_SETTLE_MS for the warning (mpv hands its log lines over
        after its property changes) before it confirms them. mpv reports no render as such; a new position is
        one only while the window can be drawn (_drawn)."""
        if self._stages_state != 'armed' or not self.output_float32_on or shown and not self._drawn():
            return
        self._stages_frames += 1
        if self._stages_frames >= self.STAGES_FRAMES:
            self._stages_state = 'settling'
            token = self._stages_token = object()
            QTimer.singleShot(self.STAGES_SETTLE_MS, self, lambda: self._stages_settled(token))

    def _drawn(self):
        """mpv draws the frames it shows: the window is not minimised nor hidden after a show, and the YouTube
        player's window over the page is not hidden (Win32 ShowWindow, which Qt does not see). Otherwise time-pos
        moves on with no render."""
        hidden = self.testAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide) and not self.isVisible()
        overlay = getattr(self, "attached_overlay", None)
        covered = (overlay is not None and getattr(overlay, "mode", "") == "attached"
                   and not getattr(overlay, "visible", False))
        return not (self.isMinimized() or hidden or covered)

    def _stages_settled(self, token):
        if token is self._stages_token and self._stages_state == 'settling':
            self._stages_state = 'exact'
            self._dither_replan()

    def _target_frame(self):
        """mpv reported its output target: it has rendered a frame (with the picture's options)."""
        self._target_seen = True
        self._stages_rendered()

    def _output_float32_refused(self, line):
        """libplacebo found no 32-bit float format for the output stages (config.OUTPUT_FLOAT32_REFUSED): they
        stay in 16 bits for this mpv, and Auto's error diffusion at 10 bits with them (said)."""
        if self._stages_state == 'refused':
            return
        self._stages_state = 'refused'
        self._player_note(f"Dither: no 32-bit output stages on this GPU, error diffusion not at 10 bits: {line.strip()}")
        if self.output_float32_on:
            self.apply_picture()        # the option off, and the plan without it
        else:
            self._dither_replan()

    def _dither_replan(self):
        """Dithering planned again where its plan changed (the rate, the stages, the display's rate or sync): the
        picture is applied anew."""
        planned = self._dither_planned
        if planned is not None and self._dither_plan(planned[0]) != planned[1]:
            self.apply_picture()

    def _with_hook_formats(self, props):
        """Hook outputs at their declared components where this mpv's build carries the patch for it
        (config.with_hook_formats), with either API."""
        return with_hook_formats(props, self._hook_formats_carried())

    def _render_api_now(self):
        """The API mpv renders with: mpv's once it names its context, before that the one asked for
        (gpu_api.request: Vulkan unless LUXACRIS_GPU_API says otherwise), so mpv's first frame already renders
        as the picture was set for it; a fallback to Direct3D 11 sets the picture again where that changes it
        (_subtitles_as_on_sdr_due). With no API asked for, a Vulkan that fell back to Direct3D 11 at the last
        preparation (_recorded_api) counts as Direct3D 11 until mpv says."""
        api = self.render_api()
        if api is None:
            try:
                request = gpu_api.request()
            except ValueError:          # a wrong LUXACRIS_GPU_API: mpv's start says so
                return None
            api = request.api
            if not request.explicit and api == "vulkan" and self._recorded_api() == "d3d11":
                api = "d3d11"
        return api

    def _recorded_api(self):
        """The API mpv rendered with at the last preparation for this GPU (gpu_prepare.Record's fingerprint in
        mpv's shader cache), read once a window; None without a record."""
        if "_recorded_api_value" not in self.__dict__:
            from . import backend as mpv_backend, gpu_prepare
            fingerprint = gpu_prepare.Record(mpv_backend.GPU_SHADER_CACHE).data.get("fingerprint") or {}
            self._recorded_api_value = fingerprint.get("api")
        return self._recorded_api_value

    def with_hook_formats_arguments(self, args, yours=None):
        """The warm-up's or the preparation's options `args` with the hook formats the player's picture has
        (config.with_hook_formats_arguments): on where the player turns them on, so the programs they compile
        are the ones its mpv loads, and with the peak detection on the GPU where the build carries it
        (config.with_peak_on_gpu_arguments). `yours`: a shader of the user's runs (default: one runs now)."""
        if yours is None:
            yours = bool(self.your_shaders.kinds())
        args = with_hook_formats_arguments(args, self._hook_formats_carried(), yours)
        return with_peak_on_gpu_arguments(args, self._peak_on_gpu_carried())

    def warmup_job_arguments(self):
        """The player's warm-up mpv's options: warmup_arguments with the hook formats and the peak detection on
        the GPU (with_hook_formats_arguments)."""
        return self.with_hook_formats_arguments(self.warmup_arguments())

    def _hook_formats_carried(self):
        from . import mpv_build
        return mpv_build.carries(getattr(self.backend, "mpv_path", None), COMPACT_HOOKS_PATCH)

    def _with_peak_on_gpu(self, props):
        """HDR peak detection's results kept on the GPU where this mpv's build carries the patch for it
        (config.with_peak_on_gpu)."""
        return with_peak_on_gpu(props, self._peak_on_gpu_carried())

    def _peak_on_gpu_carried(self):
        from . import mpv_build
        return mpv_build.carries(getattr(self.backend, "mpv_path", None), PEAK_ON_GPU_PATCH)

    def _grain_after(self):
        """Whether Denoise, Restore and Deband hook the planes before the film grain: where this mpv's build
        carries those stages (config.GRAIN_AFTER_PATCH), so the grain a stream asks for is added after them.
        Another build runs them after the grain."""
        from . import mpv_build
        return mpv_build.carries(getattr(self.backend, "mpv_path", None), GRAIN_AFTER_PATCH)

    def _after_layer_stage(self):
        """Where Restore and Deband run with a Dolby Vision full enhancement layer: "run" where this mpv's build
        carries the stage after the layer (config.DOVI_COMPOSED_PATCH) and renders with Vulkan, so they run there
        in their form after the layer; "d3d11" where it carries the stage but renders with Direct3D 11, where
        they stay off (the warm-up cannot prepare their forms there, and their compile would stop the picture for
        3-97 s); "" without the stage (off for the layer)."""
        from . import mpv_build
        if not mpv_build.carries(getattr(self.backend, "mpv_path", None), DOVI_COMPOSED_PATCH):
            return ""
        return "d3d11" if self._render_api_now() == "d3d11" else "run"

    def _hook_file(self, fmt, make, grain):
        """The file of a plane plugin's shader as it runs (`make(fmt)` writes the plane shader): after a Dolby
        Vision full enhancement layer (fmt.after) its form there, made from the plane shader; otherwise its form
        before the grain where the build has those stages (shader_forms.before_grain_file)."""
        if fmt.after:
            plane = make(replace(fmt, after=""))
            return shader_forms.after_layer_file(plane, fmt.width, fmt.height, fmt.after)
        return shader_forms.before_grain_file(make(fmt), grain)

    def _with_image_subs_scale(self, props):
        """Image subtitles enlarged with Lanczos where this mpv's build carries the patch for it
        (config.with_image_subs_scale); another mpv keeps its one bilinear tap."""
        from . import mpv_build
        return with_image_subs_scale(
            props, mpv_build.carries(getattr(self.backend, "mpv_path", None), IMAGE_SUBS_SCALE_PATCH))

    def _with_next_frame_ahead(self, props):
        """Each new frame's once-per-frame stages rendered in the refreshes before it is shown, under display sync,
        where this mpv's build carries the patch for it (config.with_next_frame_ahead); another mpv renders them
        in the refresh where the frame arrives."""
        from . import mpv_build
        return with_next_frame_ahead(
            props, mpv_build.carries(getattr(self.backend, "mpv_path", None), NEXT_FRAME_AHEAD_PATCH))

    def _with_subtitles_as_on_sdr(self, props):
        """Subtitles on a PQ output blended as on an SDR one unless the switch turns it off, where this mpv's
        build carries the patch (config.with_subtitles_as_on_sdr) and can copy its output with the API mpv
        renders with (_render_api_now: mpv's once it names its context, before that the one asked for):
        Direct3D 11, or Vulkan with SUBTITLES_AS_ON_SDR_VULKAN_PATCH (without it mpv's swapchain images cannot
        be copied); off otherwise (another API too), and the log says why, once for each reason: at warning where
        the switch asks for it (1), else at info."""
        from . import mpv_build
        carried = mpv_build.carries(getattr(self.backend, "mpv_path", None), SUBTITLES_AS_ON_SDR_PATCH)
        self._subtitles_as_on_sdr_api = None
        if not subtitles_as_on_sdr_asked():
            return with_subtitles_as_on_sdr(props, False if carried else None)
        if carried:
            self._subtitles_as_on_sdr_api = self._render_api_now()
            why = self._subtitles_as_on_sdr_why(self._subtitles_as_on_sdr_api)
        else:
            why = "this mpv's build cannot blend subtitles as on an SDR output"
        said = self.__dict__.setdefault("_subtitles_as_on_sdr_said", set())
        if why and why not in said:
            said.add(why)
            level = logging.WARNING if os.environ.get(SUBTITLES_AS_ON_SDR, "").strip() == "1" else logging.INFO
            log.log(level, "Subtitles as on SDR: off, %s", why)
        return with_subtitles_as_on_sdr(props, (why is None) if carried else None)

    def _subtitles_as_on_sdr_why(self, api):
        """Why subtitles as on SDR cannot run with `api` on this mpv's build, or None."""
        from . import mpv_build
        mpv = getattr(self.backend, "mpv_path", None)
        if api == "d3d11":
            return None
        if api != "vulkan":
            return "subtitles are blended as on an SDR output with Direct3D 11 or Vulkan only"
        if not mpv_build.carries(mpv, SUBTITLES_AS_ON_SDR_VULKAN_PATCH):
            return "this mpv's build cannot copy its Vulkan output (Direct3D 11 only)"
        return None

    def _subtitles_as_on_sdr_due(self):
        """Whether the API mpv now renders with turns subtitles as on SDR on or off against the picture's (a
        Vulkan that fell back to Direct3D 11, or mpv naming another API than the one asked for)."""
        api = getattr(self, "_subtitles_as_on_sdr_api", None)
        return (api is not None and subtitles_as_on_sdr_asked()
                and (self._subtitles_as_on_sdr_why(api) is None)
                != (self._subtitles_as_on_sdr_why(self._render_api_now()) is None))

    def _init_sharpen(self):
        """Sharpen's state on a new window (PlayerWindow.__init__)."""
        self.sharpen_failed = False
        self.sharpen_strength = None     # the strength preset in glsl-shaders, None when off
        self.sharpen_hdr = False         # that preset runs with the HDR amount (a PQ source on a PQ output)
        self.sharpen_at = "OUTPUT"       # its hook stage (_frame_stage); OUTPUT while it is off
        self.sharpen_source = False      # the source is PQ (video-params/gamma): it gets the HDR amount
        self.sharpen_status = ''
        self.sharpen_chosen = None       # the choice's (strength, reason) on the chain that runs and without
        #                                  Fit to this GPU's steps, as last applied (_sharpen_due)
        self.sharpen_restored = (False, False)   # Restore runs; the key names it (without Fit's steps; apply_picture)

    def _sharpen_choice(self, hdr, *, unstepped=False):
        mode = SHARPENERS[self.sharpener.currentText()]
        source = self._sharpen_source(hdr, unstepped)
        return sharpener.choose(mode, self.stage_trc(), self._streamed(), source)

    def _sharpen_setting(self, bypass=False):
        """(shader path or None, strength or None, status) for the Sharpening switch and
        strength. Off is no shader at all; a choice that cannot run is off and says why,
        never another sharpener in its place."""
        self.sharpen_hdr = False
        self.sharpen_at = "OUTPUT"
        if bypass or not self.sharpen.isChecked():
            return None, None, "Sharpening off"
        mode = SHARPENERS[self.sharpener.currentText()]
        # A PQ source on a PQ output gets its own, measured amount (sharpen.HDR_SCALE), and says so.
        hdr = sharpener.hdr_amount(self.stage_trc(), (self.video_params or {}).get("gamma"))
        strength, reason = self._sharpen_choice(hdr)
        unstepped, _ = self._sharpen_choice(hdr, unstepped=True)
        self.sharpen_chosen = ((strength, reason), unstepped)
        if strength and self.sharpen_failed:
            strength, reason = None, "shader failed on this GPU"
        if strength and self._tier_apply_candidate("sharpen"):
            return None, None, "Sharpening off · too slow on this GPU"
        stage = self._frame_stage()
        if unstepped and not self.sharpen_failed:
            # the Sharpen the chain runs without Fit to this GPU's steps, in the chain's cache key (_tier_wants)
            try:
                self._tier_wants["sharpen"] = Path(self._sharpen_file(unstepped, hdr, stage)).name
            except (OSError, ValueError):
                pass        # said below where it is the one that runs; the key then names no Sharpen
        auto = "auto · " if mode == "auto" else ""
        if not strength:
            return None, None, f"Sharpening off · {auto}{reason}"
        try:
            shader = self._sharpen_file(strength, hdr, stage)
        except (OSError, ValueError) as error:
            self._player_note(f"Sharpening shader could not be written, sharpening off: {_reason(error)}")
            return None, None, f"Sharpening off · shader could not be written: {_reason(error)}"
        self.sharpen_hdr = hdr
        self.sharpen_at = stage
        signal = {"pq": "PQ", "hlg": "HLG"}.get(self.stage_trc(), "SDR")
        amount = f" · {picture_status.SHARPEN_HDR}" if hdr else ""
        return shader, strength, (f"{strength.capitalize()}{amount} · {auto}{reason + ' · ' if reason else ''}"
                                  f"{signal} output")

    def _levels_plan(self, signal=None):
        """The levels' render for the picture mpv renders now, from the pair that decides it: the output's signal
        (DisplayIntegration.output_signal: the plan's, mpv's report where the plan names none; `signal` for a render
        to another output, shot_picture) and the video's own colours (video_colours: this file's header, then its
        decoded frames): (form, weights, into, white) of luxacris.levels; (None, why) on an output they have no form
        for; (None, '') while either is not known (a stream whose header says nothing, Auto on an HDR display before
        mpv reports): the picture is then the video as mpv shows it, nothing assumed."""
        signal = self.display.output_signal() if signal is None else signal
        colours = self.display.video_colours()
        if signal is not None and levels.form(signal[0]) is None:
            return None, LEVELS_OFF[signal[0]]
        if signal is None or colours is None:
            return None, ""
        primaries, weights, white = levels.working(*colours)
        if signal[1] is None and colours[0] == "sdr":
            into = levels.IDENTITY       # an SDR output in SDR video's own primaries, whichever mpv takes them to be
        elif signal[1] is None or primaries is None:
            return None, ""
        else:
            into = levels.transform(signal[1], primaries)
        if weights is None:
            return None, ""             # the matrix this file's header does not name: its frames will
        form = levels.form(signal[0], into)
        if form == "pq" and white is None:
            sent = self.display.sent.get("hdr-reference-white")
            white = float(sent) if isinstance(sent, (int, float)) and not isinstance(sent, bool) else levels.WHITE
        return form, weights, into, white

    def _levels_carried(self):
        """Whether this mpv's renderer has the levels in its conversion to the output (config.LEVELS_PATCH), the one
        place they run; without it they are off, saying so (LEVELS_UNCARRIED)."""
        from . import mpv_build
        return mpv_build.carries(getattr(self.backend, "mpv_path", None), LEVELS_PATCH)

    def _levels_for(self, signal=None):
        """Brightness, Contrast and Saturation with the values asked for (level_values) in a render to `signal` (None:
        the window's output; _levels_plan): (their options in the renderer's conversion, levels.placebo_options, or
        None where they do not run; why not): no reason at no change and while their form is not known, else why they
        cannot run, and nothing in their place."""
        if not self.levels_changed():
            return None, ""
        if not self._levels_carried():
            return None, LEVELS_UNCARRIED
        plan = self._levels_plan(signal)
        if plan[0] is None:
            return None, plan[1]
        _, weights, into, white = plan
        return levels.placebo_options(**self.level_values(), weights=weights, into=into, white=white), ""

    def _with_levels(self, props, bypass):
        """The window's levels (_levels_for; none in Compare) in its picture (_levels_part)."""
        self.levels_mapped, self.levels_status = (None, "") if bypass else self._levels_for()
        return self._levels_part(props, self.levels_mapped)

    def _levels_part(self, props, mapped):
        """props with the levels' part of libplacebo-opts: their options `mapped`, `levels=no` where they do not run
        (sent: libplacebo keeps a value left out); none for an mpv without them."""
        return with_libplacebo(props, **(mapped or levels.PLACEBO_OFF)) if self._levels_carried() else props

    @staticmethod
    def _without_level_values(props):
        """Picture properties with the levels' values left out of libplacebo-opts, their switch kept: what a value
        leaves as it is, the render and its program (Fit to this GPU's key, the picture's signature)."""
        return with_libplacebo(props, **dict.fromkeys(levels.PLACEBO_VALUES))

    def shot_picture(self, signal, original=False):
        """The picture of a screenshot rendered to another output than the window's, `signal` ((transfer, primaries)
        as DisplayIntegration.output_signal: an SDR copy's sRGB, HDR video's own colours): (the renderer's options it
        differs in from the picture last sent, what it leaves out and why). Room's shader is left out (Room adapts the
        window's picture to its room), and the levels are planned for that output from the values asked for
        (_levels_for), whatever the window runs; where they cannot run there the shot says why. Compare's `original`
        is the video with no effect: nothing to change or leave out."""
        sent = self.picture_sent()
        if original or sent is None:
            return {}, ""
        chain, props = sent
        room = set(chain.paths_of("room"))
        mapped, why = self._levels_for(signal)
        picture = {"glsl-shaders": [path for path in chain if path not in room],
                   "libplacebo-opts": self._levels_part(props, mapped).get("libplacebo-opts")}
        return ({key: value for key, value in picture.items() if value != props.get(key)},
                f"Brightness and colour off · {why}" if why else "")

    def levels_running(self):
        """Whether Brightness, Contrast and Saturation run in the picture sent (in the renderer's conversion)."""
        return self.levels_mapped is not None

    def _levels_follow(self):
        """What the levels' render follows may have changed (a drag's step, this file's frames decoded, the output's
        primaries or SDR white): the picture is made again where they start or stop running; else their part of
        libplacebo-opts follows, alone."""
        mapped, _ = (None, "") if self.compare.isChecked() else self._levels_for()
        if (mapped is None) != (self.levels_mapped is None):
            self.apply_picture()
            return
        if mapped != self.levels_mapped and self._tier_applied is not None:
            # their part of libplacebo-opts in the picture last sent, which keeps it (_room_swap sends that)
            self.levels_mapped = mapped
            chain, props = self._tier_applied
            props = with_libplacebo(props, **mapped)
            self._tier_applied = (chain, props)
            self.backend.set("libplacebo-opts", props["libplacebo-opts"])

    def _sharpen_file(self, strength, hdr, stage):
        trc = self.stage_trc()
        return self._cached(('sharpen', strength, trc, hdr, stage),
                            lambda: sharpener.shader_file(strength, trc, SHADER_CACHE, hdr, stage))

    def _sharpen_source(self, hdr, unstepped=False):
        """What Sharpen's Auto reads for a local file (sharpen.Source): the quality class Restore's Auto reads
        (also while Restore is off or hand-picked), the enlargement now, whether a Double model enlarges this
        picture now (its gate), whether Restore runs (apply_picture decides Sharpen after it), the HDR amount.
        Double and Restore as they run; `unstepped`: as without Fit to this GPU's steps (Upscale in Double's
        place, Restore off), the Sharpen the chain's cache key names."""
        choice = self.rca_choice
        quality = choice.preset or ("high" if choice.reason else "unknown")
        scale = self.scale_state
        ratio = min(shown / size for shown, size in zip(scale.shown, scale.source)) if scale is not None else None
        # without steps: the Double the chain's cache key names (_tier_wants, set by _doubler_shader before this;
        # a Double being prepared or not written is in neither)
        doubled = (bool(self._tier_wants.get("double")) if unstepped else self.doubler_model is not None) \
            and self._doubles_now()
        restored = self.sharpen_restored[unstepped]
        return sharpener.Source(quality, ratio, doubled, restored, hdr)

    def _sharpen_due(self):
        """Sharpen's Auto would choose otherwise now than the picture runs (the size crossed one of its bands,
        or Double's gate): the picture is made again (_scaling_changed)."""
        if (self.compare.isChecked() or not self.sharpen.isChecked() or self._streamed()
                or SHARPENERS[self.sharpener.currentText()] != "auto"):
            return False
        trc = self.stage_trc()
        hdr = sharpener.hdr_amount(trc, (self.video_params or {}).get("gamma"))
        now = (sharpener.choose("auto", trc, False, self._sharpen_source(hdr)),
               sharpener.choose("auto", trc, False, self._sharpen_source(hdr, True))[0])
        return now != self.sharpen_chosen

    def _frame_stage(self):
        """The stage of what depends only on the frame (Sharpen's, sharpen.STAGES; Room's, _room_stage):
        CONVERTED, once per frame, where the build has it, Motion does not run a form for frames faster than the
        refreshes (beside those they stay at OUTPUT, after them; beside the other forms Motion moves the frames
        changed there) and the output is not limited range (OUTPUT reads the signal encoded in its codes,
        CONVERTED before: Sharpen's thresholds would act differently; until mpv reports its output, the range the
        player asks for); else OUTPUT."""
        from . import mpv_build
        limited = (sharpener.limited_output(self.target_params) if self.target_params
                   else self.display_setup().output_range == "limited")
        faster = self.motion_running and getattr(self.motion_runs, "faster", 0)
        if faster or limited or not mpv_build.carries(getattr(self.backend, "mpv_path", None),
                                                      CONVERTED_PATCH):
            return "OUTPUT"
        return "CONVERTED"

    def _sharpen_reason(self):
        """Why sharpening is off for this video, or what Auto saw, for picture_status."""
        if self.sharpen_strength:
            # Auto's reason on the chain that runs (a local file's kind of source, 'stream'); a chosen strength has none
            return self.sharpen_chosen[0][1] if self.sharpen_chosen else ""
        status = self.sharpen_status
        return status.split(" · ", 1)[1].removeprefix("auto · ") if " · " in status else ""

    def _motion_picture_plan(self, level, matched, size, hz, fps, speed):
        plan = None
        if self.motion_failed:
            reason = Reason("Motion failed on this GPU", "failed on this GPU")
        elif self.motion_slow is not None and self.motion_slow[4] == "even":
            # Remove judder too: nothing is left to try
            reason = Reason("too slow on this GPU at this size", "too slow on this GPU")
        elif self.stage_trc() is None:
            reason = Reason("linear-light output")
        elif "motion" in self.hook_idle:
            reason = Reason("did not run at the output size", "did not run")
        elif not self.video_params or size is None:
            return None, MOTION_WAITING
        elif not motion.size_supported(*size):
            reason = Reason("output size not supported")
        elif hz is None:
            reason = Reason("display rate unknown")
        elif fps is None:
            reason = Reason("video rate unknown")
        elif fps * speed < 2:
            reason = Reason("still frames")
        else:
            plan = (self._motion_matched_plan(size, hz, fps, speed) if matched
                    else self.motion_plan(level, size, hz, fps, speed))
            reason = plan.off
        return plan, reason

    def _motion_setting(self, bypass=False):
        """(shader path or None, status) for the Motion level. Off adds no shader; a level that
        cannot run here is off and says why, and nothing takes its place."""
        self.motion_key = None
        self._motion_wants_sync = False      # display sync is asked for only while it runs or may run
        self.motion_runs = None
        self.motion_off = ""                 # why Motion is off whatever the display's rate (motion_asks_display)
        self.motion_skips = False            # frames skipped: neither form for faster frames keeps up (below)
        level = self._motion_level()
        if bypass:
            return None, "Off"
        matched = self._motion_matched()       # the frames-faster forms at Match's mode
        size = picture_status.video_rect(self.osd_dimensions)
        if (not matched and self.motion_slow is not None and size is not None
                and self.motion_slow[:4] != (*size, level, self.motion_display_hz())):
            self.motion_slow = None          # another size, level or display rate: it may keep up there
        if not matched and self.motion_fit is not None:
            # Off releases the cap even before the size is known.
            fit_size = self.motion_fit[:2] if level == "off" and size is None else size
            self._tier_motion_keep(fit_size, level, self.motion_display_hz())
        if level == "off" and not matched:
            return None, "Off"
        hz, fps, speed = self._motion_rates()
        plan, reason = self._motion_picture_plan(level, matched, size, hz, fps, speed)

        def idle(status, why):
            # Nothing of Motion runs: the status, with the row's words in short (design 10 R2): beside its switch on
            # 'Off · <why>'; at Match's mode with Motion off, what the forms for faster frames do, 'Frames skipped ·
            # <why>' (as 'Every frame used' where they run)
            return None, Reason(status, f"{'Frames skipped' if level == 'off' else 'Off'} · {why.short}")

        if reason == MOTION_WAITING:
            self._motion_wants_sync = True
            return idle(MOTION_WAITING, WAITING)
        if plan is not None and plan.off == FASTER_SLOW:
            # neither form fits: frames skipped, said
            self.motion_skips = True
            return idle(f"{'Off' if matched else MOTION_NAMES[level]} · {FASTER_SLOW}", FASTER_SLOW)
        if plan is None or plan.off:
            if reason not in ("display rate unknown", "still frames") and not (plan is not None and plan.off):
                self.motion_off = reason     # the display's rate cannot help: it returns (local_refresh)
            return idle(f"Off · {reason}", reason)
        why = f" ({plan.why})" if plan.why else ""
        if plan.not_needed:
            return None, Reason(f"Not needed · {plan.not_needed}{why}", f"Not needed{why}")
        if self.motion_sync_active is False:
            self._motion_wants_sync = True
            return idle("Off · display sync not active", Reason("display sync not active"))
        stepped = plan.step is not None and plan.step.every > 1
        key = (*size, self.stage_trc())
        try:
            shader = self._cached(("motion", *key, stepped, plan.faster),
                                  lambda: motion.shader_file(*key, SHADER_CACHE, stepped=stepped, faster=plan.faster))
        except (OSError, ValueError) as error:
            self._player_note(f"Motion: shader could not be written, off: {_reason(error)}")
            self.motion_off = "shader could not be written"
            return idle(f"Off · shader could not be written: {_reason(error)}", Reason("shader could not be written"))
        self.motion_key = key
        self.motion_runs = plan
        self._motion_wants_sync = True
        self._motion_pool(plan)
        if plan.faster:
            shown = faster_shown(plan)
        else:
            shown = MOTION_NAMES[plan.level] + (f" · {motion_rate.label(plan.step)}" if plan.step else "")
        return shader, f"{shown} · {self._rate_text(fps * speed)} fps on {self._rate_text(hz)} Hz{why}"

    def _streamed(self):
        return self.source.startswith(("http://", "https://"))

    def _dither_plan(self, mode, rate=None, stages=False):
        """dither.plan at the picture rate (picture_rate: after deinterlacing), or at `rate`, with the output
        stages as they are (_output_stages) or as `stages`, and the pictures mpv renders a second
        (_renders)."""
        rate = self.picture_rate() if rate is None else rate
        renders, synced = self._renders(rate.fps)
        return dither.plan(mode, self.output_depth, self.dither_failed, rate.fps,
                           float_output=dither.float_format(self.swapchain_format), rate_text=rate.text(),
                           stages=self._output_stages() if stages is False else stages, renders=renders,
                           synced=synced)

    def _renders(self, fps):
        """(the pictures mpv renders a second, whether display sync sets them): under display sync (the video-sync
        Motion asks for, else the viewer's) one every refresh of the display (mpv draws a repeated frame anew at
        each); with the audio clock the picture rate `fps` times the playback speed (the rate that counts, as for
        Motion and Fit to this GPU), at most the display's (mpv drops the rest unrendered). None while unknown."""
        mode = self.motion_sync_mode() or self.video_sync_choice()
        hz = getattr(self, "display_fps", None)
        if mode.startswith("display"):
            return (float(hz) if hz else None), True
        if not fps:
            return None, False
        renders = float(fps) * self.playback_speed()
        return (min(renders, float(hz)) if hz else renders), False

    def display_bits(self):
        """The probed monitor's bits per colour (DXGI BitsPerColor; DisplayIntegration.probe
        keeps it current and re-plans dithering); None while the monitor is unknown. Caps the
        swapchain's depth for dithering (dither.output_depth)."""
        return self.display.info.bits_per_color if self.display.info is not None else None

    def _swapchain(self, name):
        """The output format changed (or the display under it): the depth
        dithering quantises to is the format's, capped by the display's."""
        before = (self.output_depth, dither.float_format(self.swapchain_format))
        self.swapchain_format = name
        self.output_depth = dither.output_depth(name, self.display_bits())
        if (self.output_depth, dither.float_format(name)) != before:
            self.apply_picture()

    def _init_deband(self):
        """Deband's state on a new window (PlayerWindow.__init__)."""
        self.video_format = pmp_deband.video_format(None)
        self.deband_choice = pmp_deband.choose(self.video_format, pmp_deband.Source())
        self.deband_status = ''
        self.deband_failed = False
        self.deband_error = ''            # why the Deband shader could not be written ('' when it could)
        self.deband_active = None         # what with_debander applied: None (off), "builtin" or a PMP shader
        self.deband_preset = None         # the preset of that PMP shader
        self._deband_wait = False         # Deband waits for its warm-up (_deband_waiting)
        self._deband_timer = None         # asks for Auto Deband's job once its preset settles

    def _deband_choice_now(self):
        """The selected preset or builtin, and its reason or off status, before Fit."""
        mode = DEBANDERS[self.debander.currentText()]
        if not self.deband.isChecked():
            return None, "Debanding off"
        if mode == "builtin":
            return "builtin", "mpv deband"
        if not self.video_format.supported:
            return None, f"Debanding off · {self.video_format.reason}"
        if self.deband_failed:
            return None, "Debanding off · Deband shader failed on this GPU"
        if "pmp" in self.hook_idle:
            return None, f"Debanding off · Deband {self._hook_idle_reason('pmp')}"
        auto = mode == "auto"
        choice = self.deband_choice if auto else pmp_deband.Choice(mode, self.video_format.describe())
        if not choice.preset:
            return None, f"Debanding off · {'auto · ' if auto else ''}{choice.reason}"
        return choice.preset, choice.reason

    def _debander_setting(self):
        """What with_debander applies ("builtin", a PMP shader path, or None for
        off) and the status saying so. One debander never stands in for another, except Fit to this
        GPU's candidate step, said on the row: a PMP choice that cannot run leaves debanding off and
        says why."""
        self._deband_wait, self.deband_preset, self.deband_error = False, None, ''
        auto = DEBANDERS[self.debander.currentText()] == "auto"
        preset, reason = self._deband_choice_now()
        if preset in (None, "builtin"):
            return preset, reason
        prefix = "auto · " if auto else ""
        if self._tier_apply_candidate("deband"):
            # Fit to this GPU's candidate step (on in the step-down ladder): mpv's built-in in
            # Deband's place, said on the row and in the Playback log
            return "builtin", "mpv deband · Deband too slow on this GPU"
        try:
            grain = self._grain_after()
            shader = self._cached(('pmp', self.video_format, preset, grain),
                                  lambda: self._hook_file(self.video_format, lambda fmt: pmp_deband.shader_file(
                                      fmt, preset, SHADER_CACHE), grain))
        except (OSError, ValueError) as error:
            self._player_note(f"Deband shader could not be written, debanding off: {_reason(error)}")
            self.deband_error = "Deband shader could not be written"
            return None, f"Debanding off · {self.deband_error}: {error}"
        names = {"quality": "detail-preserving", "compressed": "compressed video"}
        name = names[preset]
        # A hand-picked preset waits too on Direct3D 11 (_slow_compile: FXC takes 3-28 s for it)
        waits_for = self._deband_waiting(preset, shader) if auto or self._slow_compile() else ""
        if waits_for and not auto:
            self._deband_wait = True
            return None, f"Debanding off · Deband {name} once {waits_for} is prepared for this GPU (one time)"
        if waits_for:
            self._deband_wait = True
            wait = f"Deband {name} once {waits_for} is prepared for this GPU (one time) · {reason}"
            running = self._deband_running_preset()
            if running:
                # Auto changed its preset: the running one stays until the new one is prepared
                self.deband_preset = running
                return self.deband_active, f"Deband {names[running]} · auto · {wait}"
            return None, f"Debanding off · auto · {wait}"
        self.deband_preset = preset
        return shader, f"Deband {name} · {prefix}{reason}"

    def _deband_running_preset(self):
        """The preset of the Deband shader that runs for this video, or None."""
        if self.deband_active in (None, "builtin"):
            return None
        grain = self._grain_after()
        for preset in pmp_deband.PRESETS:
            try:
                path = self._cached(('pmp', self.video_format, preset, grain),
                                    lambda preset=preset: self._hook_file(self.video_format, lambda fmt: (
                                        pmp_deband.shader_file(fmt, preset, SHADER_CACHE)), grain))
            except (OSError, ValueError):
                continue
            if path == self.deband_active:
                return preset
        return None

    def _deband_restore(self):
        """The compile class of the Restore shader that runs, or will run, before Deband
        (its output is what Deband's programs read), or None."""
        if (not self.artifacts.isChecked() or not self.rca_format.supported or self.rca_failed
                or "rca" in self.hook_idle or "restore" in self.tier_steps):
            return None
        if RESTORERS[self.restorer.currentText()] == "auto" and self.rca_choice.preset is None:
            return None
        job = self._rca_job()
        return job[0] if job else None

    # Auto's first pick of a local file ("bitrate unknown") changes as soon as the bitrate
    # arrives: the warm-up is asked for the job Auto settles on, not for every pick
    DEBAND_REQUEST_MS = 500

    def _deband_request_later(self):
        if self._deband_timer is None:
            self._deband_timer = QTimer(self)
            self._deband_timer.setSingleShot(True)
            self._deband_timer.timeout.connect(self._deband_request)
        if not self._deband_timer.isActive():
            self._deband_timer.start(self.DEBAND_REQUEST_MS)

    def _deband_request(self):
        if self._closing or self.rca_warmup is None:
            return
        job = self._deband_auto_job()
        if job is not None and not self.rca_warmup.ready(job):
            self.rca_warmup.request(job, prewarm=())

    def _deband_job(self, preset):
        """The warm-up job of this video's Deband programs with preset, or None: none for its form after a
        Dolby Vision full enhancement layer, which the warm-up cannot run (it applies at once, on Vulkan)."""
        if self.video_format.after:
            return None
        src = shader_warmup.source(self.hooked_params())
        cls = shader_warmup.deband_class(self.video_format, preset, self._deband_restore())
        return (cls, src) if cls is not None and src else None

    def _deband_auto_job(self):
        """The job Deband waits for with this video, or None (off, mpv's deband, no preset):
        Auto's, or on Direct3D 11 (_slow_compile) that of a hand-picked preset."""
        mode = DEBANDERS[self.debander.currentText()]
        if (self.rca_warmup is None or not self.deband.isChecked() or self.deband_failed
                or mode == "builtin" or "pmp" in self.hook_idle):
            return None
        if mode == "auto":
            return self._deband_job(self.deband_choice.preset)
        return self._deband_job(mode) if self._slow_compile() else None

    def _deband_pending(self):
        """Deband (Auto, or a hand-picked preset on Direct3D 11) waits for this video's programs
        (as the picture was last set)."""
        return self._deband_wait

    def _deband_waiting(self, preset, shader):
        """What Deband waits for, as the status names it ("it": its own GPU programs,
        "Restore": Restore before it, when that waits for the warm-up too), or "" when it
        applies now. It waits while this
        video's programs compile in the background (shader_warmup), so the picture never
        stops for the compile. A chosen preset applies at once, except on Direct3D 11
        (_slow_compile), where it waits the same way. A Deband shader that already
        runs keeps running: when Restore before it changes, the player's own mpv compiles the
        new pair inline, and the background job only serves later plays."""
        if self.rca_warmup is None:
            return ""
        job = self._deband_job(preset)
        if job is None:
            return ""
        ready = self.rca_warmup.ready(job)
        if not ready:
            self._deband_request_later()
        if shader == self.deband_active:
            return ""
        if not ready:
            return "it"
        restore_later = job[0].restore is not None and self._rca_warms() and self._rca_pending()
        return "Restore" if restore_later else ""

    def _source(self):
        streamed = self._streamed()
        # The video track with the Dolby Vision profile a disc's layout names, which track-list does not
        # (Auto's profile 7 rule; design 11.18)
        video = self.display.video_track()
        tracks = [video if t.get("type") == "video" and t.get("selected") and video is not None else t
                  for t in self.media_tracks]
        # A stream's file-size may be its playlist's or manifest's: no bitrate there.
        return pmp_deband.source(tracks, 0 if streamed else self.file_size, self.duration,
                                 self.video_fps, self.stream_bitrate, streamed)

    def _downscale_problem(self):
        """None when Downscale can run. A GPU failure already has its own status."""
        if self.downscale_failed:
            return ''
        if "downscale" in self.hook_idle:
            return f"Downscale {SCALER_IDLE}"
        return downscale_off(self.video_params) if self.downscale_trc is None else None

    def _downscale_shader(self):
        """Downscale for the current transfer, or None to keep mpv's dscale
        (the status then says why: downscale_failed or downscale_error)."""
        problem = self._downscale_problem()
        self.downscale_error = problem or ''
        if problem is not None:
            return None
        try:
            shader = self._cached(('downscale', self.downscale_trc),
                                  lambda: downscale.shader_file(self.downscale_trc, SHADER_CACHE))
            self._tier_wants["downscale"] = Path(shader).name      # in the chain's key
            return shader
        except (OSError, ValueError) as error:
            self._player_note(f"Downscale unavailable, using mpv's dscale: {_reason(error)}")
            self.downscale_error = "Downscale shader could not be written"
            return None

    def _init_denoise(self):
        """Denoise's state on a new window (PlayerWindow.__init__)."""
        self.denoise_format = dnz.video_format(None)
        self.denoise_failed = False
        self.denoise_error = ''          # why the Denoise shader could not be written ('' when it could)
        self.denoise_status = ''
        self._denoise_said = ''          # the Denoise form last said in the Playback log (this file)
        self.denoise_active = None       # the Denoise shader applied once the renderer was known, or None
        self._denoise_small = False      # keep this file's shader when a pending Vulkan probe answers
        self._denoise_wait = False       # Denoise waits for its warm-up (_denoise_waits)
        self._denoise_prewarm_pending = False    # launch jobs for future files await the device probe

    def _denoise_available(self):
        return (self.denoise.isChecked() and self.denoise_format.supported and not self.denoise_failed
                and "denoise" not in self.hook_idle)

    def _denoise_layout(self, strength, prewarm=False):
        api = self.render_api()
        if api is None:
            try:
                api = gpu_api.request().api
            except ValueError:          # mpv's start reports an invalid request
                api = None
        if prewarm:
            return shader_warmup.denoise_layout(api, pending=None, strength=strength)
        return shader_warmup.denoise_layout(api, self._denoise_small, strength=strength)

    def _denoise_class(self, strength):
        return shader_warmup.denoise_class(self.denoise_format, strength, *self._denoise_layout(strength))

    def _denoise_shader(self):
        """Denoise's shader for this video, or None: off, or it cannot run (_denoise_status says why;
        nothing else is substituted)."""
        self.denoise_error = ''
        if not self._denoise_available() or self._tier_apply_candidate("denoise"):
            return None
        cls = self._denoise_class(self._denoise_mode())
        grain = self._grain_after()

        def written(program):
            return self._cached(('denoise', program, grain),
                                lambda: shader_forms.before_grain_file(program.shader_file(SHADER_CACHE), grain))
        try:
            shader = written(cls)
        except (OSError, ValueError) as error:
            self._player_note(f"Denoise shader could not be written, noise reduction off: {_reason(error)}")
            self.denoise_error = "Denoise shader could not be written"
            return None
        self._denoise_small = cls.small
        temporal_stepped = self._tier_candidate("denoise_temporal") and self._denoise_temporal_runs(stepped=False)
        if temporal_stepped:
            # Fit to this GPU's cache key names Denoise with Temporal, as without the step (_tier_wants); where
            # that file cannot be written the chain is keyed by the one that runs, and Denoise still runs
            try:
                desired = denoise_mode(self.denoiser.currentText(), True)
                self._tier_wants["denoise"] = Path(written(self._denoise_class(desired))).name
            except (OSError, ValueError) as error:
                if ("denoise key", _reason(error)) not in self._tier_said:
                    self._tier_said.add(("denoise key", _reason(error)))
                    self._player_note(f"Fit to this GPU: Denoise's chain is cached as it runs, without Temporal "
                                      f"({_reason(error)})")
        self._tier_denoise_keyed(self._tier_wants.get("denoise") or Path(shader).name)
        if self._denoise_waits(shader):
            self._denoise_wait = True
            return None
        if temporal_stepped:
            self._tier_candidates_used.add("denoise_temporal")
        if self.denoise_format.after and self._denoise_said != shader:
            self._denoise_said = shader
            alone = "; Temporal does not run there" if self.denoise_temporal.isChecked() else ""
            self._player_note(f"Denoise runs {dnz.AFTER_LAYER} (FEL), on the picture with the layer added{alone}")
        elif self.denoise_temporal.isChecked() and self._denoise_said != shader and self._denoise_memory_short():
            self._denoise_said = shader
            self._player_note(self._denoise_memory_note())
        return shader

    def _denoise_job(self):
        """The warm-up job of this video's Denoise programs, or None (off, cannot run, no warm-up)."""
        if self.rca_warmup is None or not self._denoise_available():
            return None
        src = shader_warmup.source(self.hooked_params())
        cls = self._denoise_class(self._denoise_mode())
        return (cls, src) if cls is not None and src else None

    def _denoise_pending_job(self):
        job = self._denoise_job()
        return job if job is not None and not self.rca_warmup.ready(job) else None

    def _denoise_waits(self, shader):
        """Denoise waits while this video's programs compile in the background (shader_warmup) on
        Direct3D 11 (_slow_compile), where the first compile would stop the picture for about 24 s;
        on Vulkan (1-4 s) it applies at once. A Denoise shader that already runs keeps running."""
        if not self._slow_compile() or shader == self.denoise_active:
            return False
        job = self._denoise_pending_job()
        if job is None:
            return False
        self.rca_warmup.request(job, prewarm=())
        return True

    def _denoise_status(self, bypass=False):
        if bypass or not self.denoise.isChecked():
            return "Noise reduction off"
        if not self.denoise_format.supported:
            return f"Noise reduction off · {self.denoise_format.reason}"
        if "denoise" in self._tier_candidates_used:
            return "Noise reduction off · Denoise too slow on this GPU"      # Fit to this GPU's candidate step
        if self.denoise_failed:
            return "Noise reduction off · Denoise failed on this GPU"
        if "denoise" in self.hook_idle:
            return f"Noise reduction off · Denoise {self._hook_idle_reason('denoise')}"
        if self.denoise_error:
            return f"Noise reduction off · {self.denoise_error}"
        form = f" · {dnz.AFTER_LAYER}" if self.denoise_format.after else ""
        if self._denoise_wait:
            return (f"Noise reduction off · {self._denoise_label()}{form} "
                    "once it is prepared for this GPU (one time)")
        return f"{self._denoise_label()}{form}{self._denoise_costs()} · {self.denoise_format.describe()}"

    def _restore_choice(self):
        """The preset Restore can run for this picture, independent of shader preparation."""
        if (not self.artifacts.isChecked() or not self.rca_format.supported or self.rca_failed
                or "rca" in self.hook_idle):
            return None
        preset = RESTORERS[self.restorer.currentText()]
        if preset != "auto":
            return rca_auto.Choice(preset, '')
        return self.rca_choice if self.rca_choice.preset else None

    def _restore_has_chroma(self):
        return tuple(self.rca_format.sub) == (2, 2)

    def _rca_shader(self):
        """Generated artifact-removal shader for the current video, or None. On Vulkan it
        is the matrix-core variant until that fails on this GPU (_rca_mma_lost). Sets
        rca_may_idle: True while none of its passes may run (the streaming doubler restores
        luma where it doubles, and a 4:2:2/4:4:4 video has no chroma net or guide pass), so a
        check that its passes ran must not switch it off then."""
        self.rca_error, self.rca_may_idle = '', False
        self.rca_mma = False
        self.rca_tier = None        # Fit to this GPU's step that applies to Restore: 'luma', 'off' or None
        choice = self._restore_choice()
        if choice is None:
            return None
        if (RESTORERS[self.restorer.currentText()] == "auto" or self._slow_compile()) and self._rca_waiting():
            return None     # a hand-picked preset on Direct3D 11 waits too (FXC: 13-42 s)
        preset = choice.preset
        # The streaming doubler restores luma itself where it doubles: RCA's luma net steps aside
        # there (//!WHEN), so luma is restored once; the chroma net still runs.
        unless = doubler.runs_when(self.rescale_policy.double_above) if self.doubler_model == "streamed" else ""
        mma = self._rca_mma()
        # Fit to this GPU (design 11.20): Restore luma only runs the luma net alone (the 4:2:2 shader's
        # passes); Restore off loads nothing. Either way the chain's cache key names the whole shader.
        fmt = self._rca_run_format()
        self.rca_may_idle = bool(unless) and tuple(fmt.sub) != (2, 2)
        grain = self._grain_after()

        def write(matrix, fmt=fmt, unless=unless):
            return self._cached(('rca', fmt, preset, unless, matrix, grain),
                                lambda: self._hook_file(fmt, lambda plane: rca.shader_file(
                                    plane, preset, SHADER_CACHE, unless, matrix), grain))
        beside_movie = False    # Restore as it runs beside Double Movie was written for Double Stream's step
        try:
            # with Fit to this GPU's Double Stream in Double Movie's place, the key names Restore as it runs
            # beside Double Movie (its luma net does not step aside there)
            if fmt != self.rca_format or "restore" in self.tier_steps or self._stream_stepped:
                self._tier_wants["restore"] = write(mma, self.rca_format, "" if self._stream_stepped else unless).name
                beside_movie = self._stream_stepped and bool(unless)
            if "restore" in self.tier_steps:
                self.rca_tier = "off"
                return None
            shader = write(mma)
            self.rca_mma = mma
            self.rca_tier = "luma" if fmt != self.rca_format else None
            self._tier_wants.setdefault("restore", Path(shader).name)
            return shader
        except Exception as error:      # noqa: BLE001 - the matrix variant falls back on any error
            if "restore" in self.tier_steps and (mma or isinstance(error, (OSError, ValueError))):
                # Fit to this GPU took Restore off: no shader of it runs, whichever could not be written (and the
                # matrix cores are not lost for a shader that was never to run).
                self.rca_error = "Restore shader could not be written"
                self.rca_tier = "off"
                return None
            if mma:
                # The plain shader of the same nets takes over, and the line says why; unless
                # it cannot be written either (a full disk): then it is not the matrix cores'.
                try:
                    shader = write(False)
                except Exception as plain_error:      # noqa: BLE001 - reported as the plain one's
                    error = plain_error
                else:
                    self._player_note(f"Artifact removal: the matrix-core shader could not be written: {_reason(error)}")
                    self._rca_mma_lost("its shader could not be written")
                    self.rca_tier = "luma" if fmt != self.rca_format else None
                    self._tier_wants.setdefault("restore", Path(shader).name)
                    return shader
            if not isinstance(error, (OSError, ValueError)):
                raise
            if beside_movie:
                # Only Restore's variant beside Fit to this GPU's Double Stream cannot be written (Restore beside
                # Double Movie can): the step is undone and the Fit line says why Double Stream was passed over
                # (_tier_stream_off); Restore keeps running beside the model asked for.
                self._player_note(f"Artifact removal: its shader beside Double Stream could not be written: {_reason(error)}")
                self._tier_stream_lose(STREAM_RESTORE_UNWRITTEN)
                self._rca_stream_redo = True
                return None
            self._player_note(f"Artifact removal unavailable: {_reason(error)}")
            self.rca_error = "Restore shader could not be written"
            return None

    def _artifact_status(self, restore, bypass=False):
        if bypass or not self.artifacts.isChecked():
            return "Artifact removal off"
        if self.rca_failed:
            return "Artifact removal off · Restore shader failed on this GPU"
        if "rca" in self.hook_idle:
            return f"Artifact removal off · Restore {self._hook_idle_reason('rca')}"
        if self.rca_error and not restore:
            return f"Artifact removal off · {self.rca_error}"
        if not self.rca_format.supported:
            return f"Artifact removal off · {self.rca_format.reason}"
        auto = RESTORERS[self.restorer.currentText()] == "auto"
        if not restore and self.rca_tier == "off":
            return f"Artifact removal off · {RESTORE_TOO_SLOW}"
        if not restore:
            if auto and self.rca_choice.preset and self._rca_waiting():
                name = {"detail": "detail-preserving", "compressed": "compressed video"}[self.rca_choice.preset]
                return (f"Artifact removal off · auto · Restore {name} once it is prepared for this GPU "
                        f"(one time) · {self.rca_choice.reason}")
            if not auto and self._rca_hand_waits():
                name = {"detail": "detail-preserving", "compressed": "compressed video"}[RESTORERS[self.restorer.currentText()]]
                return f"Artifact removal off · Restore {name} once it is prepared for this GPU (one time)"
            if auto:
                return f"Artifact removal off · auto · {self.rca_choice.reason or 'measuring the video bitrate'}"
            return "Artifact removal off · Restore shader could not be written"
        preset = self.rca_choice.preset if auto else RESTORERS[self.restorer.currentText()]
        name = {"detail": "detail-preserving", "compressed": "compressed video"}[preset]
        reason = f"auto · {self.rca_choice.reason} · " if auto else ""
        fused = " · luma restored while doubling" if self.doubler_model == "streamed" else ""
        luma = f"{RESTORE_LUMA_ONLY} · " if self.rca_tier == "luma" else ""
        if self.doubler_model == "streamed" and self._stream_stepped:     # Fit to this GPU's step (design 11.20)
            fused = f" · {RESTORE_BY_STREAM}"
            luma = f"{RESTORE_CHROMA_OFF} · " if self.rca_tier == "luma" else ""
        return f"Restore {name} · {luma}{self._rca_path()}{reason}{self.rca_format.describe()}{fused}"

    def _rca_mma(self):
        """Run Restore's matrix-core variant: on Vulkan on a GPU of the allow-list
        (luxacris.matrix_cores), until it fails on this GPU."""
        return matrix_cores.decide(self._renderer(), "restore")[0] and not self.rca_mma_failed

    def _rca_path(self):
        """How Restore computes, for its status line (with ' · ' after it), as the doubler's
        Rescale row says it: the matrix-core and plain variants are the same nets (fp16
        against fp32 rounding), and a fallback from one to the other is never silent."""
        if self.rca_mma:
            return "matrix cores · "
        usable, why = matrix_cores.decide(self._renderer(), "restore")
        if why or (usable and self.rca_mma_failed):
            return f"without matrix cores ({why or self.rca_mma_failed}) · "
        return ""

    def _rca_mma_lost(self, why):
        """Restore's matrix-core variant failed on this GPU: the plain shader of the same nets
        takes over and the artifact-removal line says why."""
        self.rca_mma_failed = why
        self._player_note(f"Restore: matrix cores unavailable ({why}); running without them")

    def _prewarm_denoise(self):
        """Prepare the common sizes once the launch timer and the GPU probe are both ready."""
        self._denoise_prewarm_pending = False
        if not self.denoise.isChecked():
            return
        strength = self._denoise_mode()
        layout = self._denoise_layout(strength, prewarm=True)
        if layout[0] is None:
            self._denoise_prewarm_pending = True
        else:
            jobs = shader_warmup.denoise_prewarm(strength, *layout)
            self.rca_warmup.request(prewarm=jobs, behind=True)

    def enable_rca_warmup(self, delay_ms=3000):
        """Compile artifact removal for this GPU in the background (shader_warmup),
        starting shortly after launch while it is switched on and the window shows
        (the warm-up renders beneath the picture, for this monitor, and waits
        while the picture is hidden)."""
        self.rca_warmup = shader_warmup.RcaWarmup(self.video, arguments=self.warmup_job_arguments,
                                                  executor=self._shader_worker() if self.SHADER_WORKER else None)
        from . import backend, player_prepare
        self._playback = player_prepare.PlaybackSession(self, backend.GPU_SHADER_CACHE)
        self.backend.session = self._playback
        self.rca_warmup.admit = self._admit_warmup
        self.rca_warmup.target = shader_warmup.target(self.target_params, self.render_api())
        self.rca_warmup.white = self.display.plugin_white()
        self.rca_warmup.done.connect(self._rca_warmed)

        def prewarm():
            if not self._closing and self.rca_warmup is not None and self.isVisible():
                if self.artifacts.isChecked():
                    self._rca_request()
                if self._doubler_chosen() and self._double_offered():
                    model = DOUBLER_MODELS.get(self.rescale_policy.double, 'clean')
                    if model not in doubler.MATRIX_ONLY or self._doubler_mma(model):
                        self.rca_warmup.request(prewarm=shader_warmup.doubler_prewarm(model, self._doubler_mma(model),
                                                                                      self._renderer()))
                mode = DEBANDERS[self.debander.currentText()]
                if self.deband.isChecked() and mode != "builtin":
                    presets = tuple(pmp_deband.PRESETS) if mode == "auto" else (mode,)
                    # After Restore's and Double's launch jobs; with Restore on, the pair the player runs
                    restore = self._rca_mma() if self.artifacts.isChecked() else None
                    self.rca_warmup.request(prewarm=shader_warmup.deband_prewarm(presets, restore), behind=True)
                self._prewarm_denoise()
                if self._chroma_chosen():
                    self.rca_warmup.request(prewarm=shader_warmup.chroma_prewarm(self._render_api_now()), behind=True)
        QTimer.singleShot(delay_ms, prewarm)

    def warmup_arguments(self):
        """The output options of display_arguments (the HDR mode, peak, gamut and
        output range shape the target compiled into RCA's programs). Not the
        format filter: the warm-up converts its clip to hooked_params() itself."""
        display = self.display
        return [arg for arg in display_arguments(display.effective(), display.info, source=display.kind(),
                                                 icc_problem=display.icc_problem)
                if not arg.startswith("--vf")]

    def hooked_params(self):
        """The input-range override (@luxacris-display colorlevels) is what the
        shader hooks see; video-params is the stream before that filter."""
        params = self.video_params
        if params and self.display.setup.input_range in ("limited", "full"):
            return {**params, "colorlevels": self.display.setup.input_range}
        return params

    def _rca_job(self):
        """The warm-up job for this video: compile class and hooked-plane source (Restore luma only:
        the luma-only class, as a 4:2:2 video's). None for its form after a Dolby Vision full enhancement layer,
        which the warm-up cannot run (it applies at once, on Vulkan)."""
        src = shader_warmup.source(self.hooked_params())
        fmt = self._rca_run_format()
        if fmt.after:
            return None
        return (rca.compile_class(fmt, self._rca_mma()), src) if fmt.supported and src else None

    def _rca_run_format(self):
        """The format Restore's shader is made for: the video's, or with Fit to this GPU's Restore
        luma only step its luma-only form (a 4:2:2 layout: the luma net alone, the same programs as a
        4:2:2 video's; design 11.20)."""
        fmt = self.rca_format
        if "restore_chroma" in self.tier_steps and fmt.supported and self._restore_has_chroma():
            return replace(fmt, sub=(2, 1))
        return fmt

    def _rca_request(self, job=None):
        """Warm job, then RCA's common jobs: on Vulkan those of the matrix-core variant."""
        args = (job,) if job else ()
        if self._rca_mma():
            self.rca_warmup.request(*args, prewarm=shader_warmup.rca_prewarm(True))
        else:
            self.rca_warmup.request(*args)

    def _rca_pending(self):
        """This video's RCA programs are still being compiled (or held): no side effects."""
        if self._rca_hold is not None:
            return True
        job = self._rca_job() if self.rca_warmup is not None else None
        return job is not None and not self.rca_warmup.ready(job)

    def _rca_waiting(self):
        """Auto artifact removal waits while this video's GPU programs are compiled
        in the background, so the picture never stops for the compile (about 1.4 s
        on Vulkan, 13-42 s through FXC on Direct3D 11). A chosen preset waits too on
        Direct3D 11 (_slow_compile) and applies at once on Vulkan."""
        if not self._rca_pending():
            return False
        if self._rca_hold is None:
            self._rca_request(self._rca_job())
        return True

    def _slow_compile(self):
        """The renderer compiles slowly enough that a hand-picked plugin waits for the background
        warm-up rather than stop the picture: Direct3D 11, where the first compile takes 3-97 s
        per plugin with FXC, by CPU load (Restore, Deband and Denoise here, Double everywhere;
        measured). Vulkan translates them in 1.4-4 s."""
        return self.rca_warmup is not None and self.render_api() == "d3d11"

    def _rca_hand_waits(self):
        """A hand-picked Restore preset waits for its programs (on Direct3D 11, _slow_compile)."""
        return (self.artifacts.isChecked() and RESTORERS[self.restorer.currentText()] != "auto"
                and self.rca_format.supported and not self.rca_failed and "rca" not in self.hook_idle
                and not self.compare.isChecked() and self._slow_compile() and self._rca_pending())

    def _rca_warms(self):
        """Restore goes through the warm-up: Auto, or a preset picked by hand on Direct3D 11."""
        return (self.artifacts.isChecked() and (RESTORERS[self.restorer.currentText()] == "auto"
                                                or self._slow_compile()))

    def _rca_warmed(self, job, ok, why=""):
        if self._closing:
            return
        if self._stream_rca_out:
            # Restore did not load beside Fit to this GPU's Double Stream: its programs may be there now
            self._stream_rca_out = False
            QTimer.singleShot(0, self, self.apply_picture)
        # A job that could not be cached counts as done: its plugin turns on and the player's
        # own mpv compiles it; the picture says so (_say_preparing)
        if ok:
            self._warm_failed.pop(job, None)
        else:
            self._warm_failed[job] = why or "failed"
        if why == shader_warmup.NO_PASSES:
            self._player_note(f"Shader warm-up: the shader of {self._ahead_name(job[0])} lists none of the passes it waits for; "
                             "not warmed (the player compiles it)")
        elif why == shader_warmup.NO_FILE and getattr(self.rca_warmup, "failure", ""):
            self._player_note(f"Shader warm-up: {self._ahead_name(job[0])} could not be written or read ({self.rca_warmup.failure}); "
                             "not warmed (the player compiles it)")
        elif why in (shader_warmup.NO_OUTPUT, shader_warmup.NOT_PLAYED) and getattr(self.rca_warmup, "failure", ""):
            self._player_note(f"Shader warm-up: {self._ahead_name(job[0])} not warmed: {self.rca_warmup.failure} (the player compiles it)")
        if isinstance(job[0], shader_warmup.AheadClass):
            if ok:
                self._player_note(f"Shader warm-up: {self._ahead_name(job[0].job)} prepared ahead for the HDR output "
                                 "(Windows HDR off now), so turning Windows HDR on will not pause the picture")
            elif why == shader_warmup.OTHER_TARGET:
                self._player_note(f"Shader warm-up: {self._ahead_name(job[0].job)} not prepared for the HDR output: "
                                 f"{self.rca_warmup.failure}")
            return      # nothing waits for them: they serve a later switch of Windows HDR
        if isinstance(job[0], shader_warmup.ChromaClass):
            return      # nothing waits for Chroma's programs: the player compiles what is not cached
        if isinstance(job[0], shader_warmup.DenoiseClass):
            # Ready either way: a job that could not be warmed leaves the player's own mpv to
            # compile it (a shader failure there turns Denoise off, as without the warm-up).
            if self._denoise_wait and job == self._denoise_job():
                self.apply_picture()
            return
        if isinstance(job[0], shader_warmup.DebandClass):
            # Ready either way: a job that could not be warmed leaves the player's own mpv to
            # compile it (a shader failure there turns Deband off, as without the warm-up).
            if self._deband_wait and job == self._deband_auto_job():
                self.apply_picture()
            return
        if self._rca_warms() and job == self._rca_job():
            # As for the doubler below: only a shader failure says the matrix-core programs do
            # not compile here; a warm-up that could not run (mpv, timeout, disk) costs nothing.
            if not ok and job[0].mma and why == shader_warmup.SHADER:
                self._rca_mma_lost("its shader did not compile")
            self.apply_picture()
        elif self._doubler_chosen() and self.tier_up and job == self._doubler_job("max"):
            # Fit to this GPU's step up runs Double Max: a failure of its programs is Double Max's alone
            # (_max_up_broken: the step up ends at this pass, said); Double Movie keeps its matrix cores
            self.apply_picture()
        elif self._doubler_chosen() and job == self._doubler_wanted_job():
            # Only a shader failure says the matrix-core programs do not compile here; a warm-up
            # that could not run (mpv, timeout, disk) leaves the player's own mpv to compile them.
            if not ok and job[0].mma and why == shader_warmup.SHADER:
                self._doubler_mma_lost("its shader did not compile")
            self.apply_picture()

    # ---------------------------------------------------------------- Double (luxacris.doubler)
    def _doubler_chosen(self):
        """Rescale is on and its policy has Double bands (the doubler gates itself by the ratio)."""
        return self.rescale.isChecked() and self.rescale_policy.double_above < math.inf

    def _double_offered(self):
        """This build ships the policy's Double model (Double Stream and Double Max only with their
        weights)."""
        return doubler.shipped(DOUBLER_MODELS.get(self.rescale_policy.double, 'clean'))

    def _doubler_choice(self):
        """Rescale's Double model: Double (DOUBLER), Double Movie, also under Auto (Auto never takes
        Double Stream: opt-in only); Double Stream (DOUBLER_STREAM) at the
        strength of the Restore preset that applies here (Auto's pick, or the one picked by hand),
        else at the detail strength (Restore off); Double Max (DOUBLER_MAX), the max model."""
        mode = DOUBLER_MODELS.get(self.rescale_policy.double, 'clean')
        restore = None
        if mode == 'streamed' and self.artifacts.isChecked():
            preset = RESTORERS[self.restorer.currentText()]
            restore = self.rca_choice if preset == "auto" else rca_auto.Choice(preset, '')
        return doubler.choose(mode, self.doubler_format, restore)

    def _available_doubler(self):
        """The requested model before Fit's steps and shader preparation, or why it cannot run."""
        if not self._double_offered():
            name = picture_status.DOUBLER_NAMES[DOUBLER_MODELS[self.rescale_policy.double]]
            return None, f"off · {name} is not in this build"
        if not self.doubler_format.supported:
            return None, f"off · {self.doubler_format.reason}"
        if self.doubler_failed:
            return None, "failed on this GPU"
        if "double" in self.hook_idle:
            return None, SCALER_IDLE
        choice = self._doubler_choice()
        if choice.model is None:
            return None, "waiting for the source's codec and bitrate"
        if choice.model in doubler.MATRIX_ONLY:
            why = self._matrix_only_off()
            if why:
                return None, why
        return choice, ''

    def _double_write_key(self, choice, mma):
        return ('double', self.doubler_format, choice.model, choice.sigma, self.rescale_policy.double_above,
                self._renderer(), mma)

    def _movie_for_max(self, choice):
        return choice.model == "max" and "max" in self.tier_steps and not self.doubler_slow

    def _matrix_only_off(self):
        """Why a model that runs only on matrix cores (Double Max) is off here, or ''. It is never
        replaced by another model or by its plain variant: Upscale enlarges, and the row says why."""
        if self._doubler_mma("max"):
            return ''
        usable, why = matrix_cores.decide(self._renderer())
        if usable and self.doubler_mma_failed:
            why = f"matrix cores failed: {self.doubler_mma_failed}"
        return f"off · Double Max needs matrix cores ({why or 'Vulkan only'})"

    def _init_doubler(self):
        """Double's state on a new window (PlayerWindow.__init__)."""
        # Double (Rescale's Double bands): the format it sees, the model in
        # glsl-shaders (None when it does not run) and, while its band applies but it is off, why.
        self.doubler_format = doubler.video_format(None)
        self.doubler_model = None
        self.doubler_off = ''
        self.doubler_unwritten = False   # last processed picture, also while Compare shows the original
        self.doubler_stepped = ''     # Fit to this GPU's step in the model ('Double Movie in place of Double Max')
        self.doubler_asked = None     # the model Rescale's policy picks, before Fit to this GPU's step
        self.doubler_up = False       # Fit to this GPU's step up is in effect at the last apply: Double Max doubles
        self._max_up_wait = False     # the step up waits for Double Max's shader file (Double Movie doubles)
        self._max_up_failed = ''      # how Double Max failed in mpv while the step up ran it: not taken again here
        self.doubler_failed = False
        # The doubler can double this source on this display or in this window (_doubler_reachable),
        # as last applied: it is loaded only then, and a change re-applies the picture.
        self._doubler_reach = None
        self._doubler_wanted = None   # the doubler model the picture loads or waits for (_doubler_shader)

    def _doubler_shader(self, bypass=False):
        """The doubler's shader for this video, or None; sets doubler_model and, while it
        is chosen but cannot run, doubler_off (why). It never stands in silently: Upscale
        does the enlarging then, and the Rescale row and stats say so."""
        self.doubler_model, self.doubler_off, self.doubler_mma = None, '', False
        self.doubler_stepped = ''       # Fit to this GPU's step in the model: 'Double Movie in place of Double Max'
        self.doubler_asked = None
        self._doubler_wanted = None     # the model the picture loads or waits for, Fit's steps taken
        self._stream_stepped = False
        self.doubler_up, self._max_up_wait = False, False
        self._doubler_reach = None
        if bypass:
            return None
        self.doubler_unwritten = False
        if not self._doubler_chosen():
            return None
        mine = self.your_shaders.doubler()
        if mine is not None:
            # a doubler of the user's own takes Double's place (Doubler · in place of Double): Double is off, said
            self.doubler_off = f"off · {mine.entry.name}, your doubler, runs in its place"
            return None
        fmt = self.doubler_format
        if not self.video_params:
            return None
        # Not loaded (nor prepared) where it cannot double this source: its buffers follow the source
        # size (a 4K source declares about 1 GB). _scaling_changed loads it once it can.
        self._doubler_reach = self._doubler_reachable()
        if not self._doubler_reach:
            return None
        choice, self.doubler_off = self._available_doubler()
        if choice is None:
            return None
        self.doubler_asked = choice.model
        if self._movie_for_max(choice):
            # Fit to this GPU (design 11.20): Double Movie in Double Max's place, said;
            # the chain's cache key still names Double Max's file (named without generating it)
            self._tier_wants["double"] = doubler.shader_path(fmt, choice.model, SHADER_CACHE, choice.sigma,
                                                             self._doubler_mma(choice.model),
                                                             activate=self.rescale_policy.double_above,
                                                             api=self._renderer()).name
            self.doubler_stepped = quality_tiers.STEP_NAMES["max"]
            choice = doubler.choose("clean", fmt)
        if self.tier_up:
            # Fit to this GPU's step up (design 11.20, "The step up"): Double Max in Double Movie's place, said; the
            # chain's cache key still names Double Movie's file (named without generating it). Where it may no
            # longer be taken it ends here, said; while Double Max's shader is written, Double Movie doubles
            why = self._tier_up_off(chain=False)      # mpv's verdict on the chain: at the lookup, which keys it
            up, why = (None, why) if why else self._max_up_shader(fmt)
            if why:
                self._tier_up_end(why)
            elif up is None:
                self._max_up_wait = True
            else:
                self._tier_wants["double"] = doubler.shader_path(fmt, choice.model, SHADER_CACHE, choice.sigma,
                                                                 self._doubler_mma(choice.model),
                                                                 activate=self.rescale_policy.double_above,
                                                                 api=self._renderer()).name
                self.doubler_stepped = quality_tiers.UP_NAME
                self.doubler_up = True
                choice = doubler.choose("max", fmt)
        restore = self._stream_for_movie(choice.model)
        if restore is not None:
            # Fit to this GPU (design 11.20; a step for slower GPUs): Double Stream in Double
            # Movie's place at the strength of the Restore preset that runs; Restore's luma net steps aside
            # (_rca_shader). Said; the chain's cache key still names the model asked for (named without generating it)
            self._tier_wants.setdefault("double", doubler.shader_path(fmt, choice.model, SHADER_CACHE, choice.sigma,
                                                                      self._doubler_mma(choice.model),
                                                                      activate=self.rescale_policy.double_above,
                                                                      api=self._renderer()).name)
            self.doubler_stepped = f"Double Stream in place of {picture_status.DOUBLER_NAMES[self.doubler_asked]}"
            self._stream_stepped = True
            choice = doubler.choose("streamed", fmt, restore)
        if self.doubler_slow:
            # Fit to this GPU's first step (design 11.20): Upscale in Double's bands, said, and nothing
            # prepared for it. The chain's cache key still names the doubler's file (named without
            # generating it).
            self._tier_wants["double"] = doubler.shader_path(fmt, choice.model, SHADER_CACHE, choice.sigma,
                                                             self._doubler_mma(choice.model),
                                                             activate=self.rescale_policy.double_above,
                                                             api=self._renderer()).name
            self.doubler_off = "too slow on this GPU"
            return None
        self._doubler_wanted = choice.model
        if self._doubler_waiting(choice.model):
            self.doubler_off = "being prepared for this GPU (one time)"
            return None
        mma = self._doubler_mma(choice.model)
        gate = self.rescale_policy.double_above
        api = self._renderer()      # the plain variant's layout (doubler.layout); the same for both variants
        key = self._double_write_key(choice, mma)
        try:
            shader = self._shader_files.get(key)
            if shader is None or not Path(shader).is_file():
                # Named without generating it: a cached file is found at once.
                shader = doubler.shader_path(fmt, choice.model, SHADER_CACHE, choice.sigma, mma, activate=gate, api=api)
                if not shader.is_file():
                    if key in self._shader_errors:
                        raise OSError(self._shader_errors[key])
                    make = lambda: doubler.shader_file(fmt, choice.model, SHADER_CACHE, choice.sigma, mma,  # noqa: E731
                                                       activate=gate, api=api)
                    if self.SHADER_WORKER:
                        self._write_shader_later(key, make)
                        self.doubler_off = "shader being written"
                        return None
                    shader = make()
                self._shader_files[key] = shader
        except Exception as error:      # noqa: BLE001 - the matrix variant falls back on any error
            if not mma and not isinstance(error, (OSError, ValueError)):
                raise
            first = key not in self._shader_errors
            if first:
                self._shader_errors[key] = str(error) or type(error).__name__
            if self._stream_stepped:
                # Fit to this GPU's Double Stream cannot run (either variant): the step is undone, never blamed on
                # the matrix cores (Double Movie and Double Max keep theirs) and never Double off in its place
                self._tier_stream_lose("shader could not be written")
                return self._doubler_shader(bypass)
            if mma:
                return self._doubler_mma_unwritten(key, self._shader_errors[key], bypass)
            if first:
                self._player_note(f"Double unavailable: {_reason(error)}")
            self.doubler_unwritten = True
            self.doubler_off = "shader could not be written"
            return None
        self.doubler_model, self.doubler_mma = choice.model, mma
        self._tier_wants.setdefault("double", Path(shader).name)
        return shader

    def _max_up_shader(self, fmt):
        """Double Max's shader for Fit to this GPU's step up, as (path, why): (path, '') where its file is there
        and its programs are prepared; (None, '') while the worker writes the file (the picture is applied again
        when it is there, and Double Movie doubles meanwhile); (None, why) where the step up cannot run: the
        file could not be written (never blamed on the matrix cores: Double Movie keeps them; not asked for
        again in this file), or the programs are not prepared for this GPU yet (_tier_up_waits: the cache takes
        the step up again once they are). Upscale never stands in for the step up."""
        gate, api = self.rescale_policy.double_above, self._renderer()
        key = ('double', fmt, 'max', None, gate, api, True)     # as _doubler_shader keys Double Max's file
        if key in self._shader_errors:
            return None, self._max_up_lost()
        if self._tier_up_waits():
            return None, "Double Max's programs are not prepared for this GPU yet"
        shader = doubler.shader_path(fmt, 'max', SHADER_CACHE, None, True, activate=gate, api=api)
        if shader.is_file():
            return shader, ''
        make = lambda: doubler.shader_file(fmt, 'max', SHADER_CACHE, None, True, activate=gate, api=api)  # noqa: E731
        if self.SHADER_WORKER:
            self._write_shader_later(key, make)
            return None, ''
        try:
            return make(), ''
        except Exception as error:      # noqa: BLE001 - as _doubler_shader: any error of the generator
            self._shader_errors[key] = str(error) or type(error).__name__
            return None, self._max_up_lost()

    def _max_up_lost(self):
        """Double Max's shader could not be written: the reason, and the step up is not taken again in this file."""
        if self._tier_up_key is not None:
            self._tier_up_tried.add(self._tier_up_key)
        return "Double Max's shader could not be written"

    def _max_up_broken(self):
        """Why Double Max cannot run on this GPU as far as this window knows, '' where nothing says so: it failed
        in mpv while Fit to this GPU's step up ran it (_max_up_fail), the background warm-up found that its
        shader does not compile, or the first-launch preparation did. The step up is not taken then
        (_tier_up_off). The failure is Double Max's alone: Double Movie keeps its matrix cores."""
        if self._max_up_failed:
            return f"Double Max {self._max_up_failed}"
        job = self._doubler_job("max")
        if job is not None and (self._warm_failed.get(job) == shader_warmup.SHADER
                                or self._prepared_job_failed("double", job)):
            return "Double Max's shader does not compile on this GPU"
        return ""

    def _max_up_fail(self, why):
        """Double Max failed in mpv while the step up ran it (`why`, as a row says a failure): the step up ends,
        said, and is not taken again in this window (_max_up_broken); the caller sets the picture again."""
        self._max_up_failed = why
        self._tier_up_end(f"Double Max {why}")

    def _display_pixels(self):
        """(w, h) of the screen this window is on, in physical pixels, or None."""
        screen = self.screen()
        if screen is None:
            return None
        size, ratio = screen.geometry().size(), screen.devicePixelRatio()
        return round(size.width() * ratio), round(size.height() * ratio)

    def _doubler_reachable(self):
        """The doubler can double this source here: the picture is past its gate in this window now
        (zoom included), or would be in a window as large as this screen. A source the screen cannot
        show past the gate (4K at 1:1 on a 4K screen) loads no doubler and prepares none. True while
        the screen or the source is not known."""
        gate = self.rescale_policy.double_above
        # this video's own (scale_state follows SCALING_MS later)
        scale = picture_status.scaling(self.video_params, self.video_crop, self.osd_dimensions)
        if scale is not None and scale.doubles_by(gate):
            return True
        source = scale.source if scale is not None else picture_status.source_rect(self.video_params,
                                                                                   self.video_crop)
        display = self._display_pixels()
        if source is None or display is None:
            return True
        return all(shown > size * gate for shown, size in zip(display, source))

    MMA_UNWRITTEN = "its shader could not be written"

    def _doubler_mma_unwritten(self, key, error, bypass):
        """The doubler's matrix-core shader could not be written: the plain variant takes over
        and the Rescale row says why, as for artifact removal. If the plain one cannot be
        written either (a full disk), that is not the matrix cores' fault: the row then says
        the shader could not be written, without blaming them."""
        self.doubler_mma_failed = self.MMA_UNWRITTEN     # the plain variant's turn
        shader = self._doubler_shader(bypass)
        if shader is None and self.doubler_unwritten:
            self.doubler_mma_failed = ''
        elif shader is None and self.doubler_off == "shader being written":
            self._mma_verdict = (key, error)    # the plain one is on the worker: decided in _shader_ready
        else:
            self._mma_blame(key, error)
        return shader

    def _mma_blame(self, key, error):
        """The matrix variant could not be written but the plain one could: said once per shader."""
        if key not in self._mma_unwritten:
            self._mma_unwritten.add(key)
            self._player_note(f"Doubler: the matrix-core shader could not be written: {_reason(error)}")
            self._doubler_mma_lost(self.MMA_UNWRITTEN)

    def _write_shader_later(self, key, make):
        """Write a missing shader on the worker; the picture is applied again when it is
        there (or the Rescale row says it could not be written)."""
        if key in self._shader_jobs or self._closing:
            return
        self._shader_jobs.add(key)

        def run():
            try:
                path, error = make(), ""
            except Exception as failure:      # reported on the GUI thread, never swallowed
                path, error = None, str(failure) or type(failure).__name__
            if not self._closing:
                self.shader_written.emit(key, path, error)     # queued to the GUI thread
        self._shader_worker().submit(run)

    def _prime_shader_names(self):
        if self._shader_pool is not None and not self._closing:
            self._shader_pool.submit(shader_names.prime)

    def _init_shader_store(self):
        """The shader files' state and their worker on a new window (PlayerWindow.__init__)."""
        self._mma_unwritten = set()   # doubler shader keys whose unwritable matrix variant was reported
        self._mma_verdict = None      # (key, error) of one that waits for its plain variant (the worker)
        self._shader_files = {}       # generator key -> cached shader path
        self._prune_shaders()         # the shader folder kept within its bound, once per process
        self._shader_jobs = set()     # generator keys being written on the worker
        self._shader_errors = {}      # generator key -> why the worker could not write it
        self._shader_pool = None
        if self.SHADER_WORKER:
            # Its thread starts now, before the window shows: a pool's first submit waits until Windows
            # runs the new thread (up to 136 ms on a loaded PC), which at the first video was a GUI stall.
            self._shader_worker().submit(int)
        self.shader_written.connect(self._shader_ready)

    def _shader_worker(self):
        """The one thread that generates shaders (the doubler's, also for the warm-up)."""
        if self._shader_pool is None:
            self._shader_pool = ThreadPoolExecutor(1, thread_name_prefix="luxacris-shaders")
        return self._shader_pool

    def _shader_ready(self, key, path, error):
        self._shader_jobs.discard(key)
        if self._closing:
            return
        pending = self._mma_verdict
        verdict = pending if pending and pending[0][:-1] == key[:-1] and not key[-1] else None
        if verdict:
            self._mma_verdict = None
        if path is not None:
            self._shader_files[key] = path
            if verdict:
                self._mma_blame(*verdict)       # the plain variant is there: the matrix one is to blame
        else:
            self._shader_errors[key] = error
            # the matrix variant's is reported as it falls back (_doubler_mma_unwritten); Double Stream's as Fit
            # to this GPU's step is undone at the next pass (_doubler_shader): Double keeps running
            stepped = self._stream_stepped and key[2] == "streamed"
            if not key[-1] and not stepped:
                self._player_note(f"Double unavailable: {_reason(error)}")
                if self.doubler_mma_failed == self.MMA_UNWRITTEN:
                    self.doubler_mma_failed = ''    # the plain one could not be written either
        self.apply_picture()

    def _renderer(self):
        """mpv's GPU context, or before mpv reports it, the API this player asked for
        (LUXACRIS_GPU_API; unset or 'auto': not known until mpv reports it)."""
        if self.gpu_context:
            return self.gpu_context
        api = os.environ.get("LUXACRIS_GPU_API", "auto")
        return api if api != "auto" else ""

    def _doubler_mma(self, model=""):
        """Run the doubler's matrix-core variant: on Vulkan on a GPU of the allow-list
        (luxacris.matrix_cores, the decision Restore uses), until it fails on this GPU. `model`:
        the Double model asked about. One with plain passes (Double Movie, Double Stream; the
        default) runs them where the check found Double's matrix passes slower; Double Max has
        none and goes by the GPU's verdict alone."""
        plugin = "" if model in doubler.MATRIX_ONLY else "double"
        return matrix_cores.decide(self._renderer(), plugin)[0] and not self.doubler_mma_failed

    def _doubler_layout(self, renderer):
        """The gate layout Double's shader takes on `renderer` (doubler.layout; '' for the matrix-core
        variant, whose text has none), by the GPU's verdict alone: where the check found Double's matrix passes
        slower and its plain ones run, this still says ''. Its one caller compares two renderers' layouts to
        see whether the shader must be written again, and applies the picture either way."""
        return doubler.layout(renderer, matrix_cores.decide(renderer)[0] and not self.doubler_mma_failed)

    def _doubler_path(self):
        """Which model runs and how it computes, for the Rescale row: the matrix-core and
        plain variants are the same network (fp16 against fp32 rounding), said so it never
        changes silently."""
        parts = ["restores luma"] if self.doubler_model == "streamed" else []
        if self.doubler_mma:
            parts.append("matrix cores")
        else:
            usable, why = matrix_cores.decide(self._renderer(), "double")
            if why or (usable and self.doubler_mma_failed):
                parts.append(f"without matrix cores ({why or self.doubler_mma_failed})")
        return " · ".join(parts)

    def _doubler_mma_lost(self, why):
        """The matrix-core variant failed on this GPU: the plain variant of the same
        network takes over (warmed first), and the Rescale row says why."""
        self.doubler_mma_failed = why
        self._player_note(f"Double: matrix cores unavailable ({why}); running without them")

    def _doubler_job(self, model):
        """The warm-up job of this video's doubler programs, or None."""
        src = shader_warmup.source(self.hooked_params())
        cls = (doubler.compile_class(self.doubler_format, model, self._doubler_mma(model), self._renderer())
               if self.doubler_format.supported else None)
        return (cls, src) if cls is not None and src else None

    def _doubler_wanted_job(self):
        """The warm-up job of the doubler model the picture loads or waits for (_doubler_wanted: Fit to
        this GPU's step taken, Double Movie in Double Max's place), or None."""
        return self._doubler_job(self._doubler_wanted) if self._doubler_wanted else None

    def _doubler_pending(self, model):
        if self._rca_hold is not None:
            return True
        job = self._doubler_job(model) if self.rca_warmup is not None else None
        return job is not None and not self.rca_warmup.ready(job)

    def _doubler_waiting(self, model):
        """The doubler waits while its GPU programs compile in the background (FXC on
        Direct3D 11: 24-97 s by CPU load), so the picture never stops for the compile; Upscale
        enlarges meanwhile and the Rescale row says why."""
        if not self._doubler_pending(model):
            return False
        if self._rca_hold is None:
            job = self._doubler_job(model)
            if self._doubles_now():
                self.rca_warmup.request(job, prewarm=())
            else:
                # Rescale loads the doubler wherever this screen can double the source (_doubler_reachable);
                # while this window does not double, its
                # programs are prepared behind what the picture waits for (Restore, Deband), so a
                # later resize finds them ready (_scaling_changed moves them up when it doubles)
                self.rca_warmup.request(prewarm=(job,), behind=True)
        return True

    def _doubles_now(self):
        """The doubler would double this picture (Rescale's gate; False while the size is unknown)."""
        scale = self.scale_state
        return scale is not None and scale.doubles_by(self.rescale_policy.double_above)

    def _rca_auto_on(self):
        """Restore runs or waits through the warm-up: Auto with a pick, or a hand-picked preset
        on Direct3D 11 (_slow_compile)."""
        if self.rca_warmup is None or not self.artifacts.isChecked() or self.rca_failed or "rca" in self.hook_idle:
            return False
        if RESTORERS[self.restorer.currentText()] == "auto":
            return bool(self.rca_choice.preset)
        return self._slow_compile()

    RCA_HOLD_MS = 3000      # an output switch shows within ~1.5 s; release the hold if none does

    def rca_job_changing(self, target=True):
        """Call before this player changes what RCA's programs are compiled for.
        mpv compiles the new programs on its render thread at the next frame, and
        only then reports the new target (video-target-params is set after the
        frame is rendered), so Auto artifact removal must step aside first:
        - target: the output target is about to change (HDR mode, monitor); RCA
          is held off until mpv reports another target (or RCA_HOLD_MS pass),
          then waits for the warm-up as usual;
        - otherwise the job already changed (hooked_params): RCA waits for it.
        A hand-picked preset waits the same way on Direct3D 11 (_slow_compile); on Vulkan it
        keeps applying, compiling in the player if need be."""
        rca_on = "rca" in self.active_shaders and self._rca_auto_on()
        double_on = "double" in self.active_shaders and self.rca_warmup is not None
        if not rca_on and not double_on:
            return
        if target:
            hold = self._rca_hold = [self.target_params]
            QTimer.singleShot(self.RCA_HOLD_MS, self, lambda: self._release_rca(hold))
        else:
            jobs = ([self._rca_job()] if rca_on else []) + ([self._doubler_job(self.doubler_model)] if double_on else [])
            if all(job is None or self.rca_warmup.ready(job) for job in jobs):
                return
        self.apply_picture()

    def _release_rca(self, hold):
        if self._rca_hold is hold:
            self._rca_hold = None
            if not self._closing:
                self.apply_picture()

    def _forget_video_formats(self):
        """A new file, or none (_forget_video): the formats and Auto choices the shaders were made for."""
        self.video_format = pmp_deband.video_format(None)
        self.deband_choice = pmp_deband.choose(self.video_format, pmp_deband.Source())
        self._reset_rca_auto()
        self.rca_format = rca.video_format(None)
        self.chroma_siting, self._chroma_said = chroma.siting(None), ''
        self.chroma_base_layer = False
        self.downscale_trc = downscale.transfer(None)
        self.sharpen_source = False         # video-params is unset until the new file's first frame
        self.denoise_format, self._denoise_said = dnz.video_format(None), ''
        self._denoise_small = False
        self.doubler_format, self._doubler_reach = doubler.video_format(None), None

    def _init_rca(self):
        """Restore's state on a new window (PlayerWindow.__init__)."""
        self.rca_format = rca.video_format(None)
        self.artifact_status = ''
        self.rca_failed = False
        self.rca_error = ''               # why the RCA shader could not be written ('' when it could)
        self.rca_mma = False              # the running RCA shader is the matrix-core variant
        self.rca_mma_failed = ''          # why RCA's matrix-core variant cannot run on this GPU
        self.rca_may_idle = False         # _rca_shader: none of RCA's passes may run (see there)
        self.rca_tier = None              # Fit to this GPU's step for Restore: 'luma', 'off' or None
        self._reset_rca_auto()
        self.rca_warmup = None      # shader_warmup.RcaWarmup once enable_rca_warmup() ran
        self._rca_hold = None       # [target before] while Auto RCA steps aside for a target change

    def _reset_rca_auto(self):
        self.rca_estimate = rca_auto.BitrateEstimate()
        self.rca_choice = rca_auto.Choice(None, '')
        self.rca_final = False
        self.video_codec = self.video_track = None
        self.fps_request = None

    def _rca_decision(self, fmt, source):
        """Auto artifact removal's choice from what is known about the stream. The
        choice made once mpv has measured a few key-frame intervals is final for the
        file, so the picture never flips between presets while it plays (the rate
        it is made on: rca_auto.BitrateEstimate). Nothing is decided before this
        file's track list gives the codec."""
        if self.rca_final:
            return self.rca_choice
        if not self.video_codec:
            return rca_auto.Choice(None, '')
        estimate = self.rca_estimate
        # The whole stream's video rate, as Auto debanding sees it: a statistics
        # tag, the manifest or yt-dlp rate, else (local files) size over duration.
        estimate.declared = source.bitrate or None
        if not self.video_fps and estimate.samples and self.fps_request is None:
            # No container frame rate (e.g. Matroska without default durations):
            # ask once for the rate mpv measures from the frame timestamps.
            self.fps_request = self.backend.command("get_property", "estimated-vf-fps")
        choice = rca_auto.choose(self.video_codec, estimate.value, fmt.width, fmt.height, self.video_fps, fmt.hdr,
                                 rca_auto.source_hint(self.source))
        self.rca_final = estimate.measured and bool(choice.reason)
        return choice

    def _prune_shaders(self):
        """The shader folder kept within its bound (shader_write.prune), once per process, in the
        background: the oldest generated shaders go first, each made again when it is needed."""
        shader_write.prune_once(SHADER_CACHE)

    def _cached(self, key, make):
        """Generating a shader takes 10-20 ms (RCA reads its weights); settings
        changes re-apply the picture often, so reuse the file while it exists."""
        path = self._shader_files.get(key)
        if path is None or not Path(path).is_file():
            path = self._shader_files[key] = make()
        return path
