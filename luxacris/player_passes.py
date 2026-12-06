# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The pass check (design 10 R1-R5): which shaders really ran, read from mpv's vo-passes, and the
Output, Tone mapping and Processing lines read from the same passes."""
import os
import time

from PySide6.QtCore import QTimer

from . import gpu_api, picture_status
from . import denoise as dnz
from .plugin_shaders import SHADER_NAMES
from .config import DEINTERLACERS, MOTION_LEVELS
from .player_ui import levels_value, osd_literal
from .player_failures import DISABLED_SHADERS

# Our shaders by the config.PIPELINE stage they are added at (never by file name: the
# user's own shaders are stage "custom", whatever they are called); how libplacebo errors
# name each kind's passes and textures is plugin_shaders.SHADER_NAMES.
STAGE_KINDS = {"denoise": "denoise", "restore": "rca", "deband": "pmp", "chroma": "chroma", "double": "double", "upscale": "upscale", "downscale": "downscale",
               "motion": "motion", "levels": "levels", "sharpen": "sharpen", "room": "room", "dither": "dither"}
# The phase of a frame each kind's passes are listed in, in render order: a pass listed from a
# later phase proves that every pass of an earlier one was listed too.
RENDER_PHASE = {"denoise": 0, "rca": 0, "pmp": 0, "chroma": 0, "double": 0, "upscale": 1, "downscale": 1,
                "levels": 1.5, "motion": 2,
                "sharpen": 3, "room": 4, "dither": 5}
# Sharpen at CONVERTED renders after the scalers and before Motion (OUTPUT), in the once-a-frame passes
CONVERTED_PHASE = 1.5
# Rescale's plugins run only at some picture sizes: the run-time check (_hooks_ran) expects their
# passes only at a size where the player says they run (_scaler_expected), and judges them again
# at each new size.
SCALER_KINDS = {"double": "Double", "upscale": "Upscale", "downscale": "Downscale"}
PLANE_NAMES = {"denoise": "Denoise", "rca": "Restore", "pmp": "Deband", "chroma": "Chroma"}
# Why one of them is off for the rest of the file after its passes never ran where expected.
SCALER_IDLE = "did not run"


class PassesMixin:
    """The pass check and the lines it feeds. A part of PlayerWindow (app.py)."""

    # The YouTube player's Post-processing page, Advanced stats and status keys 'output' / 'tone'
    # also show the Output and Tone mapping lines (signal_lines); the Local Player shows them on
    # its HDR output page and in the I overlay only.
    SIGNAL_LINES = True
    PASSES_MS = 1000
    HOOK_CHECK_MS = 2500     # a vo-passes read this long after a shader was applied (or the picture size changed)
    HOOK_CHECK_TRIES = 2     # misses (each on a newly rendered frame) before a shader counts as idle
    HOOK_FULL_READS = 4      # full pass lists (each a new frame) that cut a stage off before it stays unverified
    VO_PASSES_MAX = picture_status.VO_PASSES_MAX     # mpv's VO_PASS_PERF_MAX: passes listed per frame
    SEEK_QUIET_S = 1.5       # no vo-passes read this soon after a seek (it holds mpv's core)

    def _init_passes(self):
        """The vo-passes reads' state (the Tone mapping line), the video-params the HDR output pages show and the
        shader files' HOOK stages (_sigmoid), on a new window (PlayerWindow.__init__)."""
        self._passes_generation = 0     # vo-passes replies of an earlier file are dropped
        self._passes_after = 0.0        # no vo-passes read before this (monotonic): a change settles
        self._passes_first = False      # the next video-params is a new file's first frame
        self._shown_params = None       # the video-params fields the HDR output pages show (SHOWN_PARAMS)
        # The YouTube player's signal lines (SIGNAL_LINES) name libplacebo's tone map for an HDR
        # video: its passes are read PASSES_MS after a change, also while the I overlay is closed.
        self._passes_timer = QTimer(self)
        self._passes_timer.setSingleShot(True)
        self._passes_timer.setInterval(self.PASSES_MS)
        self._passes_timer.timeout.connect(self._query_signal_passes)
        self._hook_stages = {}           # shader path -> ((mtime, size), its stages: picture_status.shader_hooks)

    def _init_hooks(self):
        """The pass check's state on a new window (PlayerWindow.__init__)."""
        # RCA and PMP gate their passes on the decoded plane size (luxacris.hook_gate). Once
        # applied, libplacebo's passes (vo-passes) must show them: a shader whose passes
        # never run is switched off and says so (hook_idle), never left silently idle.
        self.hook_idle = set()           # 'rca' / 'pmp' applied whose passes did not run (this file)
        self._hook_seen = set()          # their shader files seen running (this file)
        self._hook_misses = 0
        self._hook_from = 0.0            # time-pos when the check started
        self._hook_request = None
        self._hook_sig = None            # the last read's fresh-pass timings: a new frame changes them
        self._hook_scale = None          # the picture size when vo-passes was asked (the scalers' verdict)
        self._hook_generation = self._hook_asked = 0     # _hook_reset's count, and its value at the read asked
        self._hook_full = 0              # new frames' full lists that cut a pending stage off (this chain and size)
        self._hook_unverified = set()    # (file, size) of stages HOOK_FULL_READS full lists cut off at that size
        self._hook_chain = None          # the chain the check counts for (a new one: _hook_reset)
        self._hook_timer = QTimer(self)
        self._hook_timer.setSingleShot(True)
        self._hook_timer.setInterval(self.HOOK_CHECK_MS)
        self._hook_timer.timeout.connect(self._check_hooks)
        self._hook_paths = {}            # kind -> applied shader file

    def _forget_video_hooks(self):
        """A new file, or none (_forget_video): which stages ran for the last file, and a check still due."""
        self.hook_idle, self._hook_seen, self._hook_paths = set(), set(), {}
        self._hook_unverified = set()
        self._hook_timer.stop()
        self._hook_request = None

    def signal_lines(self):
        """(output, tone): 'Output: HDR10 · PQ BT.2020 · 1000 nits · 10-bit' and the
        tone-mapping stage (DisplayIntegration), '' for what is not known or not run. The
        HDR output page and the I overlay show them; the status keeps them under the
        picture keys 'output' and 'tone' for extensions without the HDR output page, and
        the Advanced stats show them."""
        if not self.SIGNAL_LINES or not self.loaded or not self.display.target:
            return "", ""
        return self.display.output_line(), self.display.tone_line()

    def _schedule_passes(self):
        """Read libplacebo's passes PASSES_MS after an HDR video's format, the output or the
        picture changed (not restarted: at most once per interval), so the Tone mapping line
        names the curve and the peaks it maps while the I overlay is closed too."""
        if (self.SIGNAL_LINES and (self.video_params or {}).get("gamma") in picture_status.HDR_GAMMAS
                and not self._passes_timer.isActive()):
            self._passes_timer.start()

    def _query_signal_passes(self):
        if not self.loaded or self._closing or self.info_visible:
            return      # the open I overlay reads them once per refresh itself
        if time.monotonic() < self._passes_after:
            self._passes_timer.start()      # a change is still settling
            return
        generation, asked = self._passes_generation, time.monotonic()
        self.query("vo-passes", lambda data: self._info_passes(data, generation, asked))

    # The video-params fields the HDR output pages show (range, aspect, transfer; whether CIE Y
    # brightness and HDR10+ are present): only a change in them refreshes an open page.
    SHOWN_PARAMS = ('gamma', 'primaries', 'colorlevels', 'w', 'h', 'dw', 'dh')

    @classmethod
    def shown_params(cls, params):
        params = params if isinstance(params, dict) else {}
        return tuple(params.get(key) for key in cls.SHOWN_PARAMS) + (bool(params.get('avg-pq-y')),
                                                                      picture_status.has_hdr10plus(params))

    def _hook_pending(self):
        """{kind: shader file} of the applied shaders not yet seen running: Denoise, Restore, Deband,
        Chroma and Motion; Double, Upscale and Downscale only where this picture size runs
        them, and seen at this size (SCALER_KINDS)."""
        return {kind: path for kind, path in self._hook_paths.items()
                if self._hook_key(kind, path) not in self._hook_seen
                and (path, self.scale_state) not in self._hook_unverified
                and (kind not in SCALER_KINDS or self._scaler_expected(kind))}

    def _hook_key(self, kind, path):
        """What _hook_seen holds for kind's shader: its file, and for a scaler the size it ran at."""
        return (path, self.scale_state) if kind in SCALER_KINDS else path

    def _scaler_expected(self, kind):
        """A scaler of Rescale runs at this picture size, as the rows say (and as _shader_culprit
        blames): Double where it doubles, Upscale where it enlarges the picture or the doubled one,
        Downscale where either shrinks into its range."""
        scale = self.scale_state
        if scale is None or kind not in self.active_shaders:
            return False
        if kind == "double":
            return self._after_doubler(scale) is not scale
        if kind == "upscale":
            return self._upscale_enlarges()
        return self._after_doubler(scale).downscale_range

    def _hook_reset(self):
        """What the pass check counted belongs to another chain or picture size: misses and the last
        read's timings start again, and a read asked before now gives no verdict."""
        self._hook_generation += 1
        self._hook_misses, self._hook_sig, self._hook_full = 0, None, 0

    def _watch_hooks(self):
        if self._hook_pending() and self.loaded and not self._hook_timer.isActive() and self._hook_request is None:
            self._hook_misses = 0
            self._hook_sig = None
            self._hook_from = self.position
            self._hook_timer.start()

    def _check_hooks(self):
        """Read the rendered passes once a second of video has played since the
        shaders were applied (a paused picture, one waiting while its shaders
        compile, or a minimised window renders no new frame to judge)."""
        if not self.loaded or self._closing or not self._hook_pending():
            return
        if (self.paused or abs(self.position - self._hook_from) < 1 or self.isMinimized() or not self.isVisible()
                or time.monotonic() - self.backend.last_seek < self.SEEK_QUIET_S):
            self._hook_timer.start()        # nothing new to judge, or the user is seeking
            return
        self._hook_scale, self._hook_asked = self.scale_state, self._hook_generation
        self._hook_request = self.backend.command("get_property", "vo-passes")

    def _hooks_ran(self, data, asked=None):
        """A vo-passes reply to the pass check, asked at _hook_reset's count `asked` (None: now)."""
        pending = self._hook_pending()
        if asked is not None and asked != self._hook_generation:
            # asked before the chain or the picture size changed: its frames may be either's, so no
            # verdict; it is read again
            if pending:
                self._hook_from = self.position
                self._hook_timer.start()
            return
        lists = {key: [p for p in ((data or {}).get(key) or [] if isinstance(data, dict) else []) if isinstance(p, dict)]
                 for key in ("fresh", "redraw")}
        names = [p.get("desc") or "" for passes in lists.values() for p in passes]
        if self._layer_passes(names):
            return      # the picture was applied again (_video_format_changed), which watches its hooks anew
        if not pending or not names:
            return      # nothing to check, or no passes reported (not known: no verdict)
        # A frame rendered since the last read changes the fresh passes' timings. An
        # unchanged list (occluded, so mpv skips rendering while audio plays on) proves nothing.
        sig = tuple((p.get("desc"), tuple(p.get("samples") or ()), p.get("last"), p.get("count"))
                    for p in lists["fresh"])
        new_frame = self._hook_sig is not None and sig != self._hook_sig
        self._hook_sig = sig
        idle, cut = [], []
        # mpv lists at most VO_PASSES_MAX passes of a frame: with every stage on, the last stages'
        # passes can be cut off a full list, which then proves nothing about them, unless a pass
        # that renders after all of theirs is listed.
        full = [passes for passes in lists.values()
                if len(passes) >= self.VO_PASSES_MAX or len(passes) == picture_status.STOCK_PASSES_MAX]
        order = (dict(RENDER_PHASE, sharpen=CONVERTED_PHASE) if getattr(self, "sharpen_at", "OUTPUT") == "CONVERTED"
                 else RENDER_PHASE)
        phases = [{order[kind] for kind in order for p in passes
                   if SHADER_NAMES[kind].search(p.get("desc") or "")} for passes in full]
        for kind, path in pending.items():
            if any(SHADER_NAMES[kind].search(name) and not self._other_variant(kind, name) for name in names):
                self._hook_seen.add(self._hook_key(kind, path))
            elif all(any(phase > order[kind] for phase in listed) for listed in phases):
                idle.append(kind)
            else:
                cut.append(kind)
        if "double" in idle:
            # Upscale and Downscale after the doubler see the doubled picture: without it they are
            # judged again under the chain applied next, not now
            idle = [kind for kind in idle if kind not in ("upscale", "downscale")]
        if cut and new_frame:
            # the same full list every frame (Double's passes with every stage on) would keep this
            # check reading for the whole film: after HOOK_FULL_READS such frames the stages it
            # cuts off stay unverified at this size, each kind (a plane stage too) checked again at
            # the next picture size (design 11.10)
            self._hook_full += 1
            if self._hook_full >= self.HOOK_FULL_READS:
                self._hook_unverified.update((pending[kind], self.scale_state) for kind in cut)
                cut = []
        if not idle:
            self._hook_misses = 0           # a clean read: misses count only in a row
            if cut:
                self._hook_from = self.position
                self._hook_timer.start()    # judged by a later frame
            return
        if not new_frame:
            self._hook_from = self.position
            self._hook_timer.start()        # no verdict without a newly rendered frame
            return
        self._hook_misses += 1
        if self._hook_misses < self.HOOK_CHECK_TRIES:
            self._hook_from = self.position
            self._hook_timer.start()
            return
        if self.disabled_listed:
            # the player's own mpv names the shaders libplacebo disabled: one of them did not run because it
            # failed (libplacebo keeps a failed shader off for the rest of the mpv, so the same text applied
            # again for another file never runs and logs nothing), not because its stage was idle
            generation = self._hook_generation
            if self.query(DISABLED_SHADERS, lambda value: self._idle_or_failed(idle, value, generation)) is not None:
                return
        self._hooks_idle(idle)

    def _idle_or_failed(self, idle, value, generation):
        """The pass check's idle kinds once DISABLED_SHADERS answered: those it lists failed
        (FailuresMixin._culprit_failed), the others did not run (_hooks_idle)."""
        if generation != self._hook_generation:
            return          # the chain or the picture size changed meanwhile: judged again
        failed = set(map(self._culprit_of_path, value)) if isinstance(value, list) else set()
        for kind in idle:
            if kind in failed:
                self._culprit_failed(kind, "its shader was disabled after it failed")
        idle = [kind for kind in idle if kind not in failed]
        if idle:
            self._hooks_idle(idle)

    def _hooks_idle(self, idle):
        """Kinds whose passes never ran where expected: off for this video, each with its reason."""
        self.hook_idle.update(idle)
        after_layer = [kind for kind in ("denoise", "rca", "pmp") if kind in idle and self._after_layer_form(kind)]
        for kind in after_layer:
            self.backend.note(f"Player: {PLANE_NAMES[kind]} {self._hook_idle_reason(kind)}; "
                              "switched off for this video.")
        planes = [kind for kind in ("denoise", "rca", "pmp", "chroma") if kind in idle and kind not in after_layer]
        if planes:
            names = " and ".join(PLANE_NAMES[kind] for kind in planes)
            self.backend.note(f"Player: {names} did not run on the decoded frames (decoder {self._decoder_name()}); "
                              "switched off for this video.")
        scalers = [name for kind, name in SCALER_KINDS.items() if kind in idle]
        if scalers:
            self.backend.note(f"Player: {' and '.join(scalers)} {SCALER_IDLE} at this picture size "
                              f"({self._hook_scale.text()}); switched off for this video.")
        if "motion" in idle:
            self.backend.note("Player: Motion did not run at the output size; switched off for this video.")
        self.apply_picture()

    def _layer_passes(self, names):
        """Rendered passes that show, for the first time in this file, a Dolby Vision enhancement
        layer added to the picture (FEL) although the file's first RPU did not say so: Chroma
        and Denoise, which work before that addition, follow (enhancement_layer). True when they did
        (the picture was applied again); False when nothing changed, also when the RPU said FEL."""
        before = self.display.enhancement_layer()
        if not self.display.passes_seen(names) or self.display.enhancement_layer() == before:
            return False
        self._forget_passes(settle=True)
        self._video_format_changed()
        return True

    def _hook_idle_reason(self, kind=None):
        """Why a plane stage whose passes never ran is off. The forms after the Dolby Vision enhancement
        layer (Denoise's, Restore's, Deband's) work on the picture after that layer, not on the decoded planes."""
        if self._after_layer_form(kind):
            return f"did not run {dnz.AFTER_LAYER}"
        return f"did not run on the decoded frames (decoder {self._decoder_name()})"

    def _after_layer_form(self, kind):
        """Whether `kind` (denoise, rca, pmp) runs in its form after the Dolby Vision enhancement layer."""
        fmt = {"denoise": "denoise_format", "rca": "rca_format", "pmp": "video_format"}.get(kind)
        return bool(fmt and getattr(getattr(self, fmt, None), "after", ""))

    def _decoder_name(self):
        return gpu_api.decoder_text(self.hwdec) or "software"

    def processing_lines(self, tone=None, gamut=None, scene=None):
        """The Processing section of the signal path (design 10 R3): one line per
        stage that runs, in signal order, with the reason when Auto decided.
        `tone`: the tone-mapping line of a player that knows its display output;
        `gamut`: its gamut step (picture_status.gamut_line), in the same libplacebo pass;
        `scene`: the current scene's peak (picture_status.scene_line), indented under `tone`."""
        bypass = self.compare.isChecked()
        lines = ["Compare: original picture, effects off"] if bypass else []
        waiting = [] if bypass else self.preparing()
        if waiting:
            lines.append(f"Preparing for this GPU (one time): {', '.join(waiting)} · off until ready")
        if not bypass and (self._tier_in_effect() or self.tier_drops or self.doubler_up):
            # Fit to this GPU (design 11.20): every step it took, down or up, and frames that drop
            lines.append("Fit to this GPU: " + self.gpu_fit_line())
        if self._left_progressive() and self.video_params:
            lines.append("Deinterlacing: Auto · progressive picture, not deinterlaced")
        elif self._film_running() and self.video_params:
            decoder = self.pulldown_copy or self.deint_copy
            lines.append("Deinterlacing: Auto · film frames restored (3:2 pulldown) · on the CPU"
                         + (f" (decoder {decoder})" if decoder else ""))
        elif self.deinterlace_active and DEINTERLACERS[self.deinterlace.currentText()] != "no":
            lines.append("Deinterlacing: " + ("failed · see the Playback log" if self.deint_failed else
                                              "Auto · frames marked interlaced"
                                              + (f" · on the CPU (decoder {self.deint_copy})" if self.deint_copy else "")))
        if "denoise" in self.active_shaders:
            lines.append("Noise reduction: " + self.denoise_status.removesuffix(" · " + self.denoise_format.describe()))
        elif "denoise" in self.hook_idle and self.denoise_status.endswith(self._hook_idle_reason("denoise")):
            lines.append("Noise reduction: off · Denoise " + self._hook_idle_reason("denoise"))
        if "rca" in self.active_shaders:
            lines.append("Artifact removal: " + self.artifact_status.removesuffix(" · " + self.rca_format.describe()))
        elif "rca" in self.hook_idle and self.artifact_status.endswith(self._hook_idle_reason("rca")):
            lines.append("Artifact removal: off · Restore " + self._hook_idle_reason("rca"))
        if "pmp" in self.hook_idle and self.deband_status.endswith(self._hook_idle_reason("pmp")):
            lines.append("Debanding: off · Deband " + self._hook_idle_reason("pmp"))
        elif self.deband_active is not None:
            builtin = self.deband_active == "builtin"
            lines.append("Debanding: " + self.deband_status
                         + (f" · {self.deband_strength.currentText()}" if builtin else ""))
        chroma = self._chroma_line()
        if chroma:
            lines.append("Chroma upscaling: " + chroma)
        stages = self.picture_stages()
        scale = self.scale_state
        if scale is not None:
            hdr = (self.video_params or {}).get("gamma") in picture_status.HDR_GAMMAS
            sigmoid = self._sigmoid()
            ups = self._upscale_state()
            light = picture_status.scaling_light(scale, hdr, sigmoid)
            # no light note while Upscale enlarges
            light = f" · {light}" if light and not picture_status.upscale_runs(scale, ups) else ""
            after = self._after_doubler(scale)
            if scale.up and after is not scale:
                # Double's own step (source → 2×; it works on the coded luma, so no
                # light), then the step to the window: Upscale (or Lanczos, with why) below it,
                # Downscaling above
                lines.append("Upscaling: " + stages["upscaling"].line)
                then = picture_status.after_doubler(after, ups)
                if then:
                    light = ("" if picture_status.upscale_runs(after, ups)
                             else picture_status.scaling_light(after, hdr, sigmoid))
                    lines.append("Upscaling: " + then + (f" · {light}" if light else ""))
            elif scale.up:
                lines.append("Upscaling: " + stages["upscaling"].line + light)
            if after.down:
                # no light note while Downscale runs (as for Upscale)
                light = "" if stages["downscaling"].active else picture_status.scaling_light(after, hdr)
                lines.append("Downscaling: " + stages["downscaling"].line + (f" · {light}" if light else ""))
            if scale.none:
                lines.append("Scaling: none · " + scale.text())
        if tone:
            lines.append(tone)
            if scene:
                lines.append(picture_status.INDENT + scene)
        if gamut:
            lines.append(gamut)
        # Brightness, Contrast and Saturation on the displayed picture (CONVERTED), before Motion and the sharpener
        if "levels" in self.active_shaders:
            lines.append("Brightness and colour: " + levels_value(self.level_values(), ""))
        # Motion runs before the sharpener: shown whenever a level is chosen, running or
        # off with its reason, and with Motion off where its forms run at Match's mode (or say why not).
        if (MOTION_LEVELS[self.motion.currentText()] != "off" or self.motion_status != "Off") and not bypass:
            lines.append("Motion: " + self.motion_status)
        # The sharpener hooks OUTPUT or CONVERTED (luxacris.sharpen): the displayed signal, after tone mapping.
        if stages["sharpen"].active:
            lines.append("Sharpening: " + stages["sharpen"].line)
        room = self.display.room_line()         # none in Compare: Room steps aside there
        if room:
            lines.append(room)
        if self.dither_status:
            lines.append("Dithering: " + self.dither_status)
        # Your shaders (design 11.32): those that run with their placement, those on but off with why
        yours = self.your_shaders.info_line()
        if yours:
            lines.append(osd_literal(yours))
        return lines

    def picture_changed(self):
        """What mpv renders changed (scalers, shaders, Compare): pass names read before
        it describe the old picture."""
        self._forget_passes(settle=True)

    def overlay_passes(self):
        """The passes the I overlay fetched for this frame (None: not known yet)."""
        return self.display.passes

    def _sigmoid(self):
        """Whether libplacebo sigmoidizes an SDR upscale (picture_status.sigmoid_upscaling):
        the rendered passes when they prove it, otherwise its rule from the scalers sent
        and the HOOK stages of the shaders actually loaded."""
        scale, cscale, paths, deband = self._sigmoid_inputs
        subsampled = picture_status.pixel_layout(self._pixelformat())[1] not in (None, "4:4:4")
        return picture_status.sigmoid_upscaling(self.overlay_passes(), scale, cscale, subsampled,
                                                self._shader_hooks(paths), deband, getattr(self, "video_codec", None) == "av1")

    def _shader_hooks(self, paths):
        """The stages of the loaded shaders (picture_status.shader_hooks). A file is read
        again when its modification time or size changes (an edited user shader)."""
        stages = set()
        for path in paths:
            try:
                info = os.stat(path)
                key = (info.st_mtime_ns, info.st_size)
            except OSError:
                key = None      # mpv cannot load it either
            cached = self._hook_stages.get(path)
            if cached is None or cached[0] != key:
                try:
                    with open(path, encoding="utf-8", errors="replace") as source:
                        found = frozenset(picture_status.shader_hooks(source.read()))
                except OSError:
                    found = frozenset()
                cached = self._hook_stages[path] = (key, found)
            stages |= cached[1]
        return frozenset(stages)
