# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The HDR output warmed ahead, and the preparation for this GPU (design 11.22) as the player
starts it and reports its failures."""
from pathlib import Path
import time

from PySide6.QtCore import QTimer

from . import doubler, gpu_prepare, shader_warmup
from .config import DEBANDERS, RESCALE_SCALER, picture_properties
from .display_output import display_arguments, hdr_ahead
from .player_passes import STAGE_KINDS


class PrepareMixin:
    """The HDR output warmed ahead and the preparation for this GPU. A part of PlayerWindow (app.py)."""

    # ---------------------------------------------------------------- the HDR output, warmed ahead
    HDR_AHEAD_MS = 30000        # after a video's start (file-loaded): never while a film starts
    HDR_AHEAD_RETRY_MS = 10000  # again while other warm-ups, the preparation or Fit to this GPU's readings run
    HDR_AHEAD_FIT_MS = 60000    # Fit's first reading is waited for at most this long (it may not come: no budget)

    def _init_prepare(self):
        """The preparation's, the warm-ups' and the HDR output ahead's state on a new window
        (PlayerWindow.__init__)."""
        self.preparation = None     # prepare_screen.Preparation: the local player's preparation for this GPU
        self._prepared_failed = {}  # gpu_prepare.signature -> step: what did not compile in the preparation
        self._preparing = []        # what preparing() said at the last apply_picture (_say_preparing)
        self._warm_failed = {}      # warm-up job -> why it could not be cached (_rca_warmed, _say_preparing)
        self._hdr_ahead_timer = None    # _hdr_ahead_later: the HDR output's programs, warmed ahead (Direct3D 11)
        self._hdr_ahead_fit_since = None    # when _hdr_ahead first waited for Fit's reading of this video
        self._matrix_runner = None  # matrix_check.Runner while the local player checks this GPU's matrix cores
        self._matrix_checking = None    # the matrix_cores.Device of that check; False once it ran this session
        self._renderer_awaited = False  # mpv was started again and has not named its renderer yet (_ready)

    def _hdr_ahead_later(self, restart=False, delay=None):
        """Warm this video's programs for the HDR output ahead, `delay` (HDR_AHEAD_MS) from now (restart: a
        new video started; else only if no check is due already). Only where it helps (_hdr_ahead_jobs)."""
        if self.rca_warmup is None or self._closing or self.render_api() != "d3d11":
            return
        if self._hdr_ahead_timer is None:
            self._hdr_ahead_timer = QTimer(self)
            self._hdr_ahead_timer.setSingleShot(True)
            self._hdr_ahead_timer.timeout.connect(self._hdr_ahead)
        if restart and delay is None:
            self._hdr_ahead_fit_since = None    # a new video: Fit's first reading is waited for afresh
        if restart or not self._hdr_ahead_timer.isActive():
            self._hdr_ahead_timer.start(self.HDR_AHEAD_MS if delay is None else delay)

    def _hdr_ahead_jobs(self):
        """The warm-up jobs (shader_warmup.AheadClass) of the plugins this video runs, for the HDR output
        Windows HDR would give (display_output.hdr_ahead). With Windows HDR off on a display that supports
        it, turning it on changes the output target. Where a video's programs change with it, the player's
        mpv would translate Restore's (and Deband's, Denoise's, Double's, Chroma's) again, HLSL to DXBC
        on Direct3D 11, holding the picture meanwhile: an SDR or HLG video's did with earlier mpv builds (an
        SDR clip's 10 Restore and 10 Deband programs: 23.5 s, measured). Where they do not, as an SDR
        video's Restore and Deband programs with build 20261114 (measured), the jobs load them from the
        cache, and their record lets the plugins join after the switch without warming them again. A PQ
        video's hooks do not change. The jobs have the player's hook formats, part of each program
        (with_hook_formats_arguments, as its own warm-ups). Only on Direct3D 11: Vulkan translates them in
        about a second. Nothing while Compare shows the original. Jobs whose programs are cached already
        are left out by the warm-up."""
        if (self.rca_warmup is None or self._closing or not self.loaded or self.compare.isChecked()
                or self.render_api() != "d3d11"):
            return ()
        display = self.display
        # The HDR output's target, then its first frames' (mpv renders them with the monitor's black of
        # Windows HDR off: display_output.hdr_ahead, first_frames)
        plans = [plan for plan in (hdr_ahead(display.effective(), display.info, source=display.kind(),
                                             icc_problem=display.icc_problem, subtitles=display.subtitles(),
                                             transfer=(self.video_params or {}).get("gamma"), first_frames=first)
                                   for first in (False, True)) if plan is not None]
        if not plans:
            return ()
        # the hook formats the player's picture has: without them the jobs compiled programs its mpv never
        # loads (each differing in an image's format)
        plans = [(self.with_hook_formats_arguments(arguments), params) for arguments, params in plans]
        running = self.active_shaders
        jobs = [self._rca_job() if "rca" in running else None,
                self._deband_auto_job() if "pmp" in running else None,
                self._denoise_job() if "denoise" in running else None,
                self._doubler_job(self.doubler_model) if "double" in running and self.doubler_model else None,
                *(self._chroma_warm_jobs if "chroma" in running else ())]
        return tuple((shader_warmup.AheadClass(job[0], tuple(arguments), shader_warmup.with_white(
                          shader_warmup.target(params, "d3d11"), job[1], shader_warmup.white_of(arguments))), job[1])
                     for arguments, params in plans for job in jobs if job is not None)

    def _hdr_ahead_drop_stale(self):
        """At a picture change: ahead jobs asked for (queued or running) that are not this picture's leave
        the warm-up unrecorded (RcaWarmup.drop_ahead), and _hdr_ahead asks for this picture's later. They
        wait behind every other job, so another plugin, video or Compare, or a shader of the user's turned on
        or off (the hook formats, part of each program) may come first; their record is keyed without the
        hook formats, so a job of the others would count as warm for the HDR output."""
        warm = self.rca_warmup
        if warm is None:
            return
        asked = [job for job in (getattr(warm, "current", None), *getattr(warm, "queue", ()))
                 if job is not None and isinstance(job[0], shader_warmup.AheadClass)]
        if asked and not set(asked) <= set(self._hdr_ahead_jobs()):
            warm.drop_ahead()

    def _hdr_ahead(self):
        """Queue the HDR output's jobs behind every other job (a job a picture waits for goes first and
        takes a running one's place, shader_warmup.RcaWarmup.request), at idle priority. Later while
        other warm-ups or the preparation for this GPU run, or, for up to HDR_AHEAD_FIT_MS, while Fit to this
        GPU waits for its first reading of this video (a warm-up mpv shares the GPU, so Fit takes no reading
        while one renders; a reading that cannot come, with no frame budget known, holds it no longer)."""
        if self.rca_warmup is None or self._closing or not self.loaded:
            return
        warm = self.rca_warmup
        if warm.busy or warm.queue or getattr(self.preparation, "busy", False):
            self._hdr_ahead_later(restart=True, delay=self.HDR_AHEAD_RETRY_MS)
            return
        if self.gpu_fit_auto() and self.tier_cost is None and self._tier_tracked():
            now = time.monotonic()
            if self._hdr_ahead_fit_since is None:
                self._hdr_ahead_fit_since = now
            if now - self._hdr_ahead_fit_since < self.HDR_AHEAD_FIT_MS / 1000:
                self._hdr_ahead_later(restart=True, delay=self.HDR_AHEAD_RETRY_MS)
                return
        jobs = tuple(job for job in self._hdr_ahead_jobs() if not warm.ready(job))
        if jobs:
            warm.request(prewarm=jobs, behind=True)

    @staticmethod
    def _ahead_name(cls):
        """The plugin a warm-up job is of (an AheadClass job: its own job's), for the Playback log."""
        if isinstance(cls, shader_warmup.AheadClass):
            cls = cls.job
        if isinstance(cls, shader_warmup.PluginClass):
            return cls.plugin.capitalize() if cls.plugin else "Picture"
        return {shader_warmup.DebandClass: "Deband", shader_warmup.DenoiseClass: "Denoise",
                shader_warmup.ChromaClass: "Chroma", doubler.WarmClass: "Double"}.get(type(cls), "Restore")

    # ---------------------------------------------------------------- preparation for this GPU (design 11.22)
    def preparation_arguments(self, kind):
        """The warm-up mpv options of a preparation item whose source is of `kind` (gpu_prepare.SOURCES):
        the output options that kind of video gets (display_arguments; the target is compiled into the
        programs) and the player's own scaling options (libplacebo's own passes follow them). Not the
        format filter: the warm-up converts its clip itself."""
        display = self.display
        source = "hdr" if kind in ("hdr10", "hlg") else "sdr"
        args = [arg for arg in display_arguments(display.effective(), display.info, source=source,
                                                 icc_problem=display.icc_problem, subtitles=display.subtitles())
                if not arg.startswith("--vf")]
        builtin = self.deband.isChecked() and DEBANDERS[self.debander.currentText()] == "builtin"
        props = picture_properties(builtin, self.deband_strength.currentText(),
                                   RESCALE_SCALER if self.rescale.isChecked() else None, False,
                                   self.rescale_policy.chroma, "no")
        for key, value in props.items():
            if key in ("glsl-shaders", "deinterlace") or (key.startswith("deband-") and not props["deband"]):
                continue
            args.append(f"--{key}={'yes' if value is True else 'no' if value is False else value}")
        # the hook formats the player's picture will have (ShadersMixin.with_hook_formats_arguments): with a
        # shader of the user's turned on, the player's own shaders run without them
        return self.with_hook_formats_arguments(args, yours=any(e.on and not e.off for e in self.your_shaders.entries))

    def preparation_may_run(self):
        """The preparation's background lane may start a job now (the local player: no video open)."""
        return True

    def can_calibrate(self):
        """The player can play the preparation's calibration clips (only the local player does)."""
        return False

    def prepared_failure(self, signature, step):
        """A shader did not compile in the preparation for this GPU (prepare_screen): the player keeps
        it off wherever it would run (_prepared_culprit), and the Playback log says so."""
        if not signature or signature in self._prepared_failed:
            return
        self._prepared_failed[signature] = step
        self._diagnostic(f"Preparing for this GPU: {step} did not compile; it stays off where it would run")
        if self.loaded:
            self.apply_picture()

    def _prepared_name(self, cls):
        """The warm-up job's name of a compile class (shader_warmup.RcaWarmup.stem), or None."""
        if self.rca_warmup is None:
            return None
        try:
            return self.rca_warmup.stem(cls)
        except (OSError, ValueError):
            return None

    def _prepared_job_failed(self, group, job):
        """The preparation found the warm-up job's shader not to compile on this GPU (prepared_failure), for this
        video's source: by the job's name, a digest of this build's shader (another build's verdict keeps
        nothing off)."""
        return bool(job) and bool(self._prepared_failed) and gpu_prepare.signature(
            group, job[0], job[1], self._prepared_name(job[0])) in self._prepared_failed

    def _prepared_culprit(self, chain):
        """The kind (as _shader_culprit's) of a shader in `chain` the preparation found not to compile
        on this GPU, for this video's source, or None."""
        if not self._prepared_failed:
            return None
        failed = self._prepared_failed
        params = self.video_params or {}
        kinds = {STAGE_KINDS[stage] for stage in chain.stages if stage in STAGE_KINDS}

        def any_failed(group, jobs):
            return any(self._prepared_job_failed(group, job) for job in jobs)
        if "rca" in kinds and any_failed("restore", [self._rca_job()]):
            return "rca"
        if "double" in kinds and self.doubler_model and any_failed("double", [self._doubler_job(self.doubler_model)]):
            return "double"
        if "denoise" in kinds and any_failed("denoise", [self._denoise_job()]):
            return "denoise"
        if "pmp" in kinds and self.deband_preset and any_failed("deband", [self._deband_job(self.deband_preset)]):
            return "pmp"
        where = self.chroma_siting[0]       # chroma.siting's (siting, why): the siting, None where it cannot run
        if "chroma" in kinds and where and any_failed("chroma", self._chroma_jobs(where, "double" in kinds)):
            return "chroma"
        for stage in ("sharpen", "dither", "downscale", "upscale", "motion"):
            if stage in kinds and any(gpu_prepare.signature(stage, None, params, Path(path).name) in failed
                                      for path in chain.paths_of(stage)):
                return stage
        return None
