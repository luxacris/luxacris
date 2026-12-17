# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The HDR output warmed ahead, and the preparation for this GPU (design 11.22) as the player
starts it and reports its failures."""
import logging
from pathlib import Path
import time
from weakref import WeakValueDictionary

from PySide6.QtCore import QTimer

from PySide6.QtGui import QGuiApplication

from . import (doubler, gpu_api, gpu_prepare, matrix_check, matrix_cores, mpv_build, pmp_deband,
               prepare_screen, quality_tiers, release_check, shader_warmup)
from .config import (DEBANDERS, DOUBLER_MODELS, RESCALE_SCALER, CONVERTED_PATCH,
                     SHARPENERS, picture_properties)
from .display_output import display_arguments, hdr_ahead
from .player_passes import STAGE_KINDS


log = logging.getLogger(__name__)


class PlaybackSession(gpu_prepare.Playback):
    """The viewer's render commands and the renderer acknowledgements that retire them."""

    # The longest observed exit of a killed preparation child was 358.5 ms.
    RENDERER_STOP_MS = 359

    def __init__(self, player, cache):
        super().__init__(cache)
        self.player = player
        self.phase = 'idle'
        self.observed_pause = None
        self.commands = []
        self.frame_request = None
        self.awaiting_file = False
        self.seeks = []
        self.wait = QTimer(player)
        self.wait.setInterval(10)
        self.wait.timeout.connect(self.grant)
        self.deadline = 0.0

    def ask(self, phase):
        prior = self.phase
        self.phase = phase
        if self.wait.isActive() or self.playing is not None and prior not in ('idle', 'stopping'):
            return
        self.announce()
        self.deadline = time.monotonic() + self.RENDERER_STOP_MS / 1000
        owner = self.player._gpu_owners.get(self.folder)
        if owner is not None:
            owner._interrupt_preparation()
        if self.renderer_busy():
            self.wait.start()

    def grant(self):
        if self.renderer_busy():
            if time.monotonic() < self.deadline:
                return
            self.player.backend.note("Player: GPU preparation did not stop in time. Playback is starting.")
        self.wait.stop()
        commands, self.commands = self.commands, []
        for request, args, send in commands:
            self._send(request, args, send)

    def packet(self, request, args, send):
        from .backend import SEEKS
        name = args[0]
        if self.player.calibrating() or self.player._parked:
            send()
            return
        if name in ('stop', 'quit'):
            self.cancel_commands(keep_settings=name != 'quit')
            self.phase = 'stopping'
            send()
            if name == 'stop':
                self.player.backend.when_idle(self.stopped)
            return
        if name in ('loadfile', 'playlist-play-index'):
            self.ask('opening')
        elif name in SEEKS:
            self.ask('seeking')
        elif args[:2] == ('set_property', 'pause') and not args[2]:
            self.ask('playing')
        if self.wait.isActive():
            self.commands.append((request, args, send))
        else:
            self._send(request, args, send)

    def _send(self, request, args, send):
        from .backend import SEEKS
        if args[0] in ('loadfile', 'playlist-play-index'):
            self._discard_seeks()
            self.frame_request = request
            self.awaiting_file = True
        elif args[0] in SEEKS:
            if self.frame_request is not None:
                # A restart has no request id. Only one seek at a time can own its frame.
                self.seeks.append((request, args, send))
                return
            self.frame_request = request
        if args[:2] == ('set_property', 'pause') and not args[2]:
            self.observed_pause = None
        send()

    def _forget(self, request):
        self.player.backend.pending.pop(request, None)
        self.player.backend.private_requests.discard(request)
        self.player._requests.pop(request, None)

    def _discard_seeks(self):
        for request, _, _ in self.seeks:
            self._forget(request)
        self.seeks.clear()
        self.frame_request = None
        self.awaiting_file = False

    def cancel_commands(self, *, keep_settings=True):
        """The commands held for a preparation (and the seeks waiting for a frame) dropped. The settings among them
        (a property but pause, a picture change's options) are the picture's state, not the file's: sent, but at
        quit (`keep_settings` False)."""
        self.wait.stop()
        for request, args, send in self.commands:
            if keep_settings and (args[0] == 'set-options' or args[0] == 'set_property' and args[1] != 'pause'):
                send()
            else:
                self._forget(request)
        self.commands.clear()
        self._discard_seeks()

    def stopped(self):
        if self.phase == 'stopping':
            self.rest()

    def rest(self):
        self.phase = 'idle'
        self.player._stop_warmups()
        self.paused()
        self.player._playback_state_changed()

    def observe(self, event):
        if self.player.calibrating() or self.player._parked:
            return
        kind = event.get('event')
        if kind == 'property-change' and event.get('name') == 'pause':
            self.observed_pause = event.get('data')
        elif kind == 'file-loaded':
            self.awaiting_file = False
        elif self.frame_request is not None and (
                kind == 'playback-restart' and not self.awaiting_file or
                event.get('request_id') == self.frame_request and event.get('error', 'success') != 'success'):
            if self.awaiting_file:
                self.cancel_commands()
                self.phase = 'stopping'
                self.player.backend.when_idle(self.stopped)
                return
            self.frame_request = None
            if self.seeks:
                self._send(*self.seeks.pop(0))
                return
            if self.phase in ('opening', 'seeking'):
                self.phase = 'playing'
        elif kind == 'end-file' and event.get('reason') in ('eof', 'error'):
            self.cancel_commands()
            self.phase = 'stopping'
            self.player.backend.when_idle(self.stopped)
            return
        self.viewer_pause()

    def viewer_pause(self):
        if (self.phase == 'playing' and self.frame_request is None and not self.wait.isActive()
                and self.observed_pause is True and self.player._prepare_pause):
            self.rest()

    def closed(self):
        self.cancel_commands()
        self.phase = 'idle'
        self.observed_pause = None
        self.paused()


class PrepareMixin:
    """The HDR output warmed ahead and the preparation for this GPU. A part of PlayerWindow (app.py)."""

    # ---------------------------------------------------------------- the HDR output, warmed ahead
    HDR_AHEAD_MS = 30000        # after a video's start (file-loaded): never while a film starts
    HDR_AHEAD_RETRY_MS = 10000  # again while other warm-ups, the preparation or Fit to this GPU's readings run
    HDR_AHEAD_FIT_MS = 60000    # Fit's first reading is waited for at most this long (it may not come: no budget)

    _gpu_owners = WeakValueDictionary()  # windows in this process can stop one another directly

    def _init_prepare(self):
        """The preparation's, the warm-ups' and the HDR output ahead's state on a new window
        (PlayerWindow.__init__)."""
        self.preparation = None
        self.prepare_overlay = self.warm_host = self._prepare_record = self._prepare_lock = self._prepare_timer = None
        self._prepare_screen = self._prepare_waiting_idle = False
        self._playback = self._work_watch = None
        self._draining = set()
        self._running_renderers = set()
        self._release_pending = self._close_after_workers = False
        self._prepare_waiting_peer = self._prepare_pause = False
        self._failed_fingerprint = None
        self._prepared_failed = {}  # gpu_prepare.signature -> step: what did not compile in the preparation
        self._preparing = []        # what preparing() said at the last apply_picture (_say_preparing)
        self._warm_failed = {}      # warm-up job -> why it could not be cached (_rca_warmed, _say_preparing)
        self._hdr_ahead_timer = None    # _hdr_ahead_later: the HDR output's programs, warmed ahead (Direct3D 11)
        self._hdr_ahead_fit_since = None    # when _hdr_ahead first waited for Fit's reading of this video
        self._matrix_runner = None  # matrix_check.Runner while the player checks this GPU's matrix cores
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
                                             icc_problem=display.icc_problem,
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
                                                 icc_problem=display.icc_problem)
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

    PREPARE_WAIT_S = 30.0

    def enable_preparation(self):
        """Begin the YouTube player's background preparation once mpv names its renderer."""
        if self.rca_warmup is not None and self._prepare_timer is None:
            self.warm_host = self.video
            self._watch_preparation()

    def _watch_preparation(self):
        self._prepare_lock = self._prepare_lock or gpu_prepare.Lock(self.rca_warmup.cache)
        self._playback = self.backend.session = self._playback or PlaybackSession(self, self.rca_warmup.cache)
        self._playback_state_changed()
        if (self._prepare_screen and self.preparation_may_run() and self._prepare_lock.acquire()
                and not gpu_prepare.Record(self.rca_warmup.cache).data):
            self._show_overlay()
            self.prepare_overlay.step.setText('Starting…')
        self._prepare_since = time.monotonic()
        self._prepare_timer = QTimer(self)
        self._prepare_timer.setInterval(250)
        self._prepare_timer.timeout.connect(self._prepare_decide)
        self._prepare_timer.start()

    def _motion_prepared(self):
        """Whether the preparation counts Motion as on (gpu_prepare.Context.motion: its programs prepared before the
        screen's calibration): a level chosen; following Auto, where Auto gives Remove judder for the calibration
        clips here (their rate at the speed they start from, the player's own, on the display the window is on), as
        the clips then play with it, measured as the films of that rate get it (Fit to this GPU's chain)."""
        if not self.motion_auto:
            return self._motion_level() != "off"
        refresh = self._refresh_feature()
        return refresh is not None and any(refresh.auto_answer(clip.fps, self.speed.value()).level == "even"
                                           for clip in prepare_screen.CALIBRATIONS)

    def _prepare_fingerprint(self):
        """(gpu_prepare.fingerprint of what mpv renders with now, why nothing can be prepared):
        (None, '') while the renderer or the Vulkan device probe is not known yet; (None, why) for
        a renderer the preparation does not cover (only Vulkan and Direct3D 11), no Vulkan device,
        or an unknown GPU or mpv build."""
        if self.restart_pending or self._renderer_awaited:
            return None, ""         # mpv is being started again: its renderer is the one it reports then
        api = self.render_api()
        if api is None:
            return None, ""
        if api not in ("vulkan", "d3d11"):
            return None, f"mpv renders with {api}, which is not prepared"
        device = matrix_cores.device() if api == "vulkan" else None
        if device is matrix_cores.PENDING:
            return None, ""
        if api == "vulkan" and device is None:
            return None, "no Vulkan device was found"
        adapter = quality_tiers.rendering_adapter(api, device)
        if adapter is None:
            return None, "the GPU is not known"
        build = quality_tiers.binary(getattr(self.backend, "mpv_path", None))
        if not build:
            return None, "the mpv build is not known"
        return gpu_prepare.fingerprint(api, adapter, build, gpu_api.shader_compiler() if api == "d3d11" else ""), ""

    def _prepare_context(self, fingerprint):
        screen = self.screen() or QGuiApplication.primaryScreen()
        ratio = screen.devicePixelRatio() if screen is not None else 1.0
        size = screen.size() if screen is not None else None
        display = (round(size.width() * ratio), round(size.height() * ratio)) if size is not None else (1920, 1080)
        # the matrix-core variants that run: Restore's, Double's, Double Max's (the check may have found one
        # plugin's slower than its plain passes: matrix_cores.decide)
        restore_mma, double_mma, max_mma = (bool(self._rca_mma()), bool(self._doubler_mma()),
                                            bool(self._doubler_mma("max")))
        mma = restore_mma or double_mma or max_mma
        plain = tuple(plugin for plugin, runs in (("restore", restore_mma), ("double", double_mma))
                      if mma and not runs)
        # every Double model this build ships and this GPU runs (Double Stream, opt-in, too: a viewer
        # who picks it finds it prepared); the screen takes the chosen model's 1080p bucket
        models = tuple(model for model in ("clean", "streamed", "max")
                       if doubler.shipped(model) and (model not in doubler.MATRIX_ONLY or max_mma))
        chosen = ""
        if self._doubler_chosen() and self._double_offered():
            chosen = DOUBLER_MODELS.get(self.rescale_policy.double, "clean")
        mode = DEBANDERS[self.debander.currentText()]
        presets = ()
        if self.deband.isChecked() and mode != "builtin":
            presets = tuple(pmp_deband.PRESETS) if mode == "auto" else (mode,)
        sharpen = SHARPENERS[self.sharpener.currentText()] if self.sharpen.isChecked() else ""
        info = self.display.info
        return gpu_prepare.Context(
            fingerprint["api"], display, bool(getattr(info, "hdr_enabled", False)), mma, models,
            self.artifacts.isChecked(), chosen, presets, self._denoise_mode() if self.denoise.isChecked() else "",
            bool(self._chroma_chosen()), "" if sharpen == "auto" else sharpen,
            self._motion_prepared(), self.rescale.isChecked(),
            mpv_build.carries(getattr(self.backend, "mpv_path", None), CONVERTED_PATCH)
            and self.display_setup().output_range != "limited", plain)

    def _prepare_decide(self):
        """Once the renderer is known: what did not compile at an earlier preparation stays off, then the
        matrix cores are checked where that is due (_matrix_check_begin), then the plan (_prepare_plan)."""
        if self._closing:
            return
        background = self.prepare_overlay is not None and self._screen_skipped
        if self._prepare_waiting_peer and not background and (not self._playback.idle() or self._playback.renderer_busy()):
            return
        busy = not self._can_prepare_here()
        peer = (background or not busy) and (not self._prepare_lock.acquire() or
                                             not background and not self._playback.idle())
        if peer:
            self._wait_for_peer()
        elif self._prepare_waiting_peer:
            self._prepare_since = time.monotonic()       # start a fresh renderer wait
            self._prepare_waiting_peer = False
        record = gpu_prepare.Record(self.rca_warmup.cache)   # after taking the checkpoint lock
        if not (busy or peer):
            self._prepare_record = record
        matrix_saved = (self.rca_warmup.cache / matrix_check.STORE_NAME).is_file()
        if (busy or peer) and not (background or record.failed or self._prepared_failed or matrix_saved):
            if busy:
                self._wait_for_idle()
            return
        fingerprint, unsupported = self._prepare_fingerprint()
        if fingerprint is None:
            if peer:
                return
            if unsupported or time.monotonic() - self._prepare_since > self.PREPARE_WAIT_S or self.backend.failed:
                self._prepare_timer.stop()
                self._hide_overlay()
                self._release_preparation()
                why = unsupported or 'the renderer or its GPU is not known'
                self.backend.note(f"Player: preparing for this GPU: {why}; nothing is prepared this session")
            else:
                self._prepare_timer.start(250)
            return
        if background and not peer:
            if gpu_prepare.changed(record.data.get('fingerprint'), fingerprint):
                record.start(fingerprint)
            record.finish(gpu_prepare.BACKGROUND)
            self._screen_skipped = False
        failed = self._prepared_failed.copy() if self._failed_fingerprint == fingerprint else {}
        self._failed_fingerprint = fingerprint
        if not gpu_prepare.changed(record.data.get("fingerprint"), fingerprint):
            failed.update(record.failed)
        if self._prepared_failed != failed:
            self._prepared_failed = failed
            if self.loaded:
                self.apply_picture()
        if busy or peer:
            if matrix_saved and fingerprint["api"] == "vulkan":
                self._recall_matrix(matrix_cores.device())
            if busy and not peer:
                self._wait_for_idle()
            return
        self._prepare_timer.stop()
        self._prepare_waiting_idle = False
        if self._matrix_check_begin(fingerprint):
            return              # _matrix_check_done goes on with the plan
        self._prepare_plan(fingerprint)

    def _matrix_check_begin(self, fingerprint):
        """Before the plan, once per GPU, driver and build (luxacris.matrix_check): the matrix cores' picture and
        time against the plain passes', on Vulkan, for a GPU that has them on by its name. The local
        player checks on its home page, the browser player when idle or paused. Playback cancels the check.
        True while the check runs: _matrix_check_done asks again,
        and the plan is made for the renderer as it is then."""
        if self._matrix_checking:
            return True
        if fingerprint["api"] != "vulkan" or self._matrix_checking is not None:
            return False
        device = matrix_cores.device()
        # Until a check has told, what is kept decides: also a verdict another player kept since this one
        # started. Read once, for what is known and for whether a check is due (a file that cannot be read now
        # changes neither)
        store = self._recall_matrix(device)
        if not store.due(device) or not self.preparation_may_run():
            return False
        self._stop_warmups()
        if self._draining:
            self._prepare_timer.start(250)
            return True
        if not self._begin_gpu_work():
            self._wait_for_peer()
            return True
        self._matrix_checking = device, store.build     # the build the check begins with: its verdict's
        self._matrix_runner = matrix_check.Runner(self, getattr(self.backend, "mpv_path", None), device=device)
        self._matrix_runner.renderer, self._playback.rendering = self._playback.rendering, None
        self._matrix_runner.finished.connect(self._matrix_check_done)
        if (self._prepare_screen and not self.video_covered and
                (gpu_prepare.changed(self._prepare_record.data.get('fingerprint'), fingerprint)
                 or self._prepare_record.data.get('state') not in (gpu_prepare.DONE, gpu_prepare.BACKGROUND))):
            self._show_overlay()        # the screen this preparation shows (a new GPU or driver): now, not after the check
        if self.video_covered:
            self.prepare_overlay.step.setText("Checking this GPU's matrix cores…")
        self.backend.note("Player: matrix cores: checking their picture and time against the plain passes'")
        self._matrix_runner.start()
        return True

    def _recall_matrix(self, device):
        was = self._matrix_cores_used(device)
        store = self._matrix_store()
        store.recall()
        if self.loaded and was != self._matrix_cores_used(device):
            self.apply_picture()
        return store

    def _matrix_store(self, build=None):
        """The kept verdicts, for this build of the player: its version and its mpv (the matrix shaders and
        what compiles them are part of what the check tests). `build`: the one a check began with."""
        if build is None:
            build = (f'{release_check.running_version()} · '
                     f'{quality_tiers.binary(getattr(self.backend, "mpv_path", None))}')
        return matrix_check.Store(self.rca_warmup.cache, build)

    @staticmethod
    def _matrix_cores_used(device):
        """What the kept check leaves in use on `device`: (the GPU's matrix cores, the plugins whose plain
        passes run all the same)."""
        found = matrix_cores.check_of(device)
        return found is None or found[0], tuple(sorted(matrix_cores.slower_of(device)))

    def _matrix_check_done(self, verdict):
        """The check's verdict: kept for this GPU and driver (matrix_check.Store), followed from now on
        (matrix_cores.decide) and said in the Playback log; then the plan, for the variants that will run and
        the renderer as it is now (_prepare_decide)."""
        if self._matrix_runner is None:
            return
        checking, self._matrix_checking = self._matrix_checking, False      # once a session
        self._matrix_runner = None
        if not checking:
            self._matrix_checking = None
            self._drain_finished('matrix')
            return
        if self._closing:
            return
        device, build = checking
        if verdict.cancelled:
            self._matrix_checking = None       # try again at the next pause
        was = self._matrix_cores_used(device)
        self._matrix_store(build).save(device, verdict)     # for the build the check began with
        matrix_check.note(device, verdict)
        if self.video_covered:
            self.prepare_overlay.step.setText("Starting…")
        if verdict.ok:
            slower = (f", but not in {matrix_check.labels(verdict.slower)}, where they are slower than the plain "
                      "passes" if verdict.slower else "")
            self.backend.note(f"Player: matrix cores: in use on this GPU{slower} ({matrix_check.summary(verdict)})")
        elif verdict.decided:
            self.backend.note(f"Player: matrix cores: not used on this GPU: {verdict.reason()} ({verdict.why})")
        else:
            self.backend.note(f"Player: matrix cores: not checked ({verdict.why})")
        if self.loaded and was != self._matrix_cores_used(device):
            self.apply_picture()
        self._prepare_since = time.monotonic()      # the wait for the renderer counts from here, not from the launch
        self._prepare_decide()

    def _prepare_plan(self, fingerprint):
        """What changed since the last preparation (gpu_prepare.Record), and what to prepare now, on screen
        or in the background. The plan's items are named (their shaders' digests: gpu_prepare.named) on the
        shader worker, then _prepare_start goes on."""
        record = self._prepare_record
        folder = self.rca_warmup.cache
        reason = record.reason(fingerprint, gpu_prepare.cache_objects(folder))
        if reason:
            record.start(fingerprint, fresh=reason == "cache")
        context = self._prepare_context(fingerprint)
        warmup = self.rca_warmup

        def plan():
            try:
                items = gpu_prepare.named(gpu_prepare.plan(context), warmup.name)
            except Exception:       # noqa: BLE001 -- a plan that cannot be made: nothing prepared
                log.exception("preparing for this GPU: the plan failed")
                items = None
            try:
                self._prepare_planned.emit(record, reason, items)
            except RuntimeError:
                pass            # the window is gone
        if self.SHADER_WORKER:
            try:
                self._shader_worker().submit(plan)
            except RuntimeError:        # the player is closing
                pass
            return
        plan()

    def _prepare_start(self, record, reason, items):
        if self._closing or self.preparation is not None or record is not self._prepare_record:
            return                      # an interrupted worker cannot deliver a plan to a new owner
        fingerprint = record.data["fingerprint"]
        if items is None:
            self._hide_overlay()
            self._release_preparation()
            return
        if not self.preparation_may_run():
            self._interrupt_preparation()   # playback started while the worker named the plan
            return
        for item in items:
            self.rca_warmup.named(item.job[0], item.name)
        items = [item for item in items if item.key not in record.done]
        local = self.prepare_overlay is not None
        screen = self._prepare_screen and not self.loaded and record.data.get("state") not in (
            gpu_prepare.DONE, gpu_prepare.BACKGROUND)
        calibrations = prepare_screen.CALIBRATIONS if screen else ()
        if not items and not calibrations:
            self._hide_overlay()
            if reason:
                record.finish(gpu_prepare.DONE if screen else None,
                              objects=gpu_prepare.cache_objects(self.rca_warmup.cache))
            self._release_preparation()
            return
        if self._playback.rendering is None and self._playback.renderer_busy():
            self._wait_for_peer()
            return
        self._watch_playback()
        api = fingerprint["api"]
        self.preparation = prepare_screen.Preparation(
            self, items, calibrations if screen else (), record, host=self.warm_host,
            lanes=prepare_screen.lanes(api), local=local)
        if self.prepare_overlay is not None:
            self.preparation.changed.connect(self._preparation_changed)
            self.preparation.screen_ended.connect(self._preparation_screen_ended)
        self.preparation.finished.connect(self._preparation_finished)
        on_screen = sum(item.screen for item in items) if screen else 0
        why = gpu_prepare.REASONS.get(reason, "what an earlier preparation left")
        where = f", {on_screen} on screen" if screen else " in the background"
        self.backend.note(f"Player: preparing for this GPU ({why}): {len(items)} items{where}")
        if screen:
            self._show_overlay()
        else:
            self._hide_overlay()
        self.preparation.start(screen=screen)

    @property
    def video_covered(self):
        """The preparation screen covers the pages (the console stays hidden: player_ui.Controls)."""
        return self.prepare_overlay is not None and not self.prepare_overlay.isHidden()

    def _show_overlay(self):
        overlay = self.prepare_overlay
        if overlay is None:
            return
        overlay.cover()
        overlay.show()
        overlay.skip_button.setFocus()

    def _hide_overlay(self):
        if self.prepare_overlay is not None and not self.prepare_overlay.isHidden():
            self.prepare_overlay.hide()
            if self.home_visible():
                self.home.focus_list()

    def _preparation_finished(self):
        self.backend.note("Player: preparing for this GPU: everything is prepared")
        self._watch_children(self.preparation.interrupt())
        self._release_preparation()

    def _can_prepare_here(self):
        if (self._parked or self.initial_source or self.loading
                or self._opener.pending is not None
                or getattr(getattr(self, 'browser_bridge', None), 'pending_open', None)):
            return False
        if self.loaded:
            return self.paused and self._prepare_pause and self.viewer_paused and not self.display.at_end
        return True

    def preparation_may_run(self):
        return not self.restart_pending and self._can_prepare_here() and (self._playback is None or self._playback.idle())

    def _warm_for_video(self):
        return (not self._parked and not self.calibrating() and not self.display.at_end
                and not self._prepare_pause and (self.loaded and not self.paused or self.loading))

    def _admit_warmup(self, renderer=None):
        if self._closing or self._matrix_runner is not None or self._draining:
            return False
        if self._warm_for_video():
            return self._playback.phase != 'idle' and not self._playback.wait.isActive()
        if not self._can_prepare_here() or self.restart_pending:
            return False
        if renderer is None:
            return self._playback.idle()
        if not self._begin_gpu_work():
            return False
        self._running_renderers.add(renderer)
        renderer.released.connect(lambda: self._renderer_finished(renderer))
        return True

    def _renderer_finished(self, renderer):
        self._running_renderers.discard(renderer)
        if not self._running_renderers and not self._draining and not self.calibrating():
            self._playback.end()

    def _begin_gpu_work(self):
        activity = self._playback
        if self._draining or not activity.start_renderer():
            return False
        self._gpu_owners[activity.folder] = self
        self._watch_playback()
        return True

    def _watch_playback(self):
        if self._work_watch is None:
            self._work_watch = QTimer(self)
            self._work_watch.timeout.connect(self._check_playback)
        self._work_watch.start(50)

    def _check_playback(self):
        if not self._can_prepare_here() or not self._playback.idle():
            self._interrupt_preparation()
        elif self._prepare_record is None and self.rca_warmup.current is None and not self.rca_warmup.retiring:
            self._release_preparation()

    def _watch_children(self, children):
        for backend in children:
            if backend not in self._draining:
                self._draining.add(backend)
                backend.released.connect(lambda b=backend: self._drain_finished(b))

    def _stop_warmups(self):
        self._watch_children(self.rca_warmup.yield_to_playback())

    def _drain_finished(self, child):
        self._draining.discard(child)
        if self._close_after_workers:
            from .backend import MpvBackend
            if not any(isinstance(worker, MpvBackend) for worker in self._draining):
                self._close_after_workers = False
                QTimer.singleShot(0, self, self.close)
        if self._draining:
            return
        if self._release_pending:
            self._release_preparation()
        elif self._playback is not None and not self._running_renderers and not self.calibrating():
            self._playback.end()
        session = self._playback
        if session is not None and session.wait.isActive():
            session.grant()

    def _release_preparation(self):
        if self._playback is not None and not self._closing:
            if self._playback.rendering is not None:
                self._stop_warmups()
            if self._draining:
                self._release_pending = True
                return
        self._release_pending = False
        if self._work_watch is not None:
            self._work_watch.stop()
        if self._playback is not None and self._gpu_owners.get(self._playback.folder) is self:
            self._gpu_owners.pop(self._playback.folder, None)
            self._playback.end()
        self._prepare_record = None
        if self._prepare_lock is not None:
            self._prepare_lock.release()

    def _wait_for_peer(self):
        self._release_preparation()
        self._hide_overlay()
        if self._playback.error:
            self._prepare_timer.stop()
            self.backend.note(f"Player: cannot coordinate GPU preparation: {self._playback.error}")
            return
        if not self._prepare_waiting_peer and self._playback.idle():
            self.backend.note("Player: preparing for this GPU: waiting for another player window")
        self._prepare_waiting_peer = True
        self._prepare_timer.start(250)

    def _wait_for_idle(self):
        self._prepare_waiting_idle = True
        self._prepare_timer.stop()
        self._release_preparation()

    def _playback_state_changed(self, *, starting=False):
        if self._closing or self._parked or self._playback is None:
            return
        session = self._playback
        if starting or self.initial_source or self._opener.pending is not None or self.loading:
            if not self.calibrating() and session.phase == 'idle':
                session.ask('opening')
        elif session.phase == 'opening' and session.frame_request is None and not session.commands and not self.loaded:
            session.cancel_commands()
            session.rest()
        if self._prepare_waiting_idle and self._prepare_timer is not None and self._can_prepare_here():
            self._prepare_waiting_idle = False
            self._prepare_since = time.monotonic()
            self._prepare_timer.start(0)

    def _interrupt_preparation(self):
        self._prepare_record = None
        if self._release_pending:
            return
        if self._matrix_runner is not None and self._matrix_checking:
            self._matrix_checking = None
            self._draining.add('matrix')
            self._matrix_runner.cancel()
        if self.preparation is not None and self.preparation.state != 'done':
            prep, self.preparation = self.preparation, None
            self._watch_children(prep.interrupt())
            if self.calibrating():
                self.end_calibration(False)
            # Retired lanes own their widgets until mpv exits.
            prep.deleteLater()
        self._hide_overlay()
        if self._prepare_timer is None:       # only the launch warm-up was enabled
            self._release_preparation()
            return
        self._wait_for_idle()
        if self._can_prepare_here():
            self._prepare_waiting_peer = True
            self._prepare_timer.start(250)    # another process will not send this window a pause event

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
        for stage in ("sharpen", "levels", "dither", "downscale", "upscale", "motion"):
            if stage in kinds and any(gpu_prepare.signature(stage, None, params, Path(path).name) in failed
                                      for path in chain.paths_of(stage)):
                return stage
        return None
