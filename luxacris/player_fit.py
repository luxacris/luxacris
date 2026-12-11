# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Fit to this GPU in the player (design 11.20): the cost read from vo-passes, the tiers' steps,
their verdicts, undo and cache; quality_tiers holds the Qt-free rules."""
from ctypes import wintypes
from pathlib import Path
import sys
import time
import uuid

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, Qt, QTimer

from . import dither, doubler, matrix_cores, motion_rate, picture_status, quality_tiers
from .display_output import OVERLAY_PROPERTIES
from .player_passes import STAGE_KINDS
from .config import CHROMA_PLUGIN, DOUBLER, GPU_FIT, with_output_float32
from .player_motion import MOTION_NAMES, MOTION_WAITING, STEPPED, motion_offered


class PowerChangeFilter(QAbstractNativeEventFilter):
    """Calls `changed` for each WM_POWERBROADCAST that may come with another power source: a power status change
    (PBT_APMPOWERSTATUSCHANGE: on or off the battery, and every few percent of it), a resume from sleep, and a
    power setting the window asked for (PBT_POWERSETTINGCHANGE: the energy saver, quality_tiers.notify_saver).
    `changed` compares the source itself."""
    WM_POWERBROADCAST = 0x0218
    PBT_APMPOWERSTATUSCHANGE = 0x000A
    PBT_APMRESUMEAUTOMATIC = 0x0012
    PBT_POWERSETTINGCHANGE = 0x8013
    EVENTS = (PBT_APMPOWERSTATUSCHANGE, PBT_APMRESUMEAUTOMATIC, PBT_POWERSETTINGCHANGE)

    def __init__(self, changed):
        super().__init__()
        self.changed = changed

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) == b"windows_generic_MSG" and int(message):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == self.WM_POWERBROADCAST and msg.wParam in self.EVENTS:
                self.changed()
        return False, 0


def power_said(source):
    """A power source (quality_tiers.system_power) as the Playback log says it."""
    if not source:
        return "On mains power"
    return {"battery": "On the battery", "energy saver": "Energy saver on",
            "battery, energy saver": "On the battery, energy saver on"}.get(source, source)


class FitMixin:
    """Fit to this GPU. A part of PlayerWindow (app.py)."""

    def _init_fit(self):
        """Fit to this GPU's state on a new window (PlayerWindow.__init__)."""
        # Fit to this GPU (luxacris.quality_tiers, design 11.20): the steps taken for this file, in
        # quality_tiers.STEPS order ('restore_chroma': Restore luma only; 'restore': Restore off;
        # 'chroma': Spline36 in place of Chroma, "too slow on this GPU"; 'max': Double Movie in
        # Double Max's place; 'stream': Double Stream in Double Movie's place where Restore runs beside it;
        # 'double': Rescale's Double bands use Upscale, "Double too slow on this GPU";
        # 'downscale': Mitchell in place of Downscale, "Downscale too slow on this GPU"). tier_drops:
        # frames drop and no step not taken would make them fit (or Keep my choices): the chain
        # stays, and the rows say "frames drop".
        self.tier_steps = ()
        # Each decision keeps the previous steps for undo, its budget and frame time, and the whole
        # set it chose if it came from the cache (None for a live decision).
        self._tier_taken = []
        self._tier_parents = {}           # step -> ladder entry through which it was taken
        # [(motion_fit before, new frames a second, chain steps taken before (len(_tier_taken)))] of each time Fit
        # lowered Motion's pictures a second (_tier_motion_down)
        self._tier_motion_taken = []
        self._tier_rate_budget = None     # the rates _tier_rate_changed last saw (_tier_rate_key)
        self._tier_motion_asked = False   # Motion runs or waits for its shader (_motion_asked)
        # (mean, at a new frame's refresh) time of a refresh's picture: Motion's picture, or the output
        # render under display sync. None until measured.
        self._tier_between = None
        # libplacebo renders the next frame ahead (its last AHEAD_ON / AHEAD_OFF line, _tier_ahead_line), and the
        # new frame's passes last read for this chain (quality_tiers.Costs.passes; (): not read)
        self._tier_ahead = False
        self._tier_passes = ()
        self._tier_output_ahead = False   # the chain sent reads frames ahead at the output stage (player_picture)
        self.tier_drops = False
        self.tier_cost = None             # quality_tiers.Costs of the last reading of the chain
        self._tier_candidates_used = set()  # in-place substitutions made while building this picture
        self._tier_read_chain = None      # identifies live readings even while no costs can be cached
        self._tier_key = None             # the chain's cache key at the last apply_picture (or None)
        self._tier_parts = None           # what the key is made of (for the cache's "what")
        self._tier_judged = None          # (key, rates) the cache was last consulted for
        self._tier_step_key = None        # the stepped cache key of the last processed picture
        self._tier_read_budget = None
        self._tier_fallback_read = False   # a frame on this picture was judged before its ahead passes were known
        self._tier_decision = None         # timing and any live verdict for the steps about to be submitted
        self._tier_step_timing = None      # explains a regular step until its own first reading
        self._tier_compare_mode = None    # Auto or Keep at the start of Compare, until the next processed build
        self._tier_step_judged = None     # (that key, rates) the cache was last consulted for
        self._tier_step_rca = False       # Restore runs in that chain (its estimates, _reading_estimates)
        self._tier_play = uuid.uuid4().hex[:12]     # this file's play, for the stepped entries' confirmation
        self._tier_reopen = False         # the player reopens the playing file (resume=True): the same play
        self._tier_wants = {}             # stage -> shader file name it runs without a step
        self._tier_misses = 0             # readings in a row whose frame did not fit
        self._tier_fits = 0               # and that fit (frames drop is cleared after SLOW_READINGS)
        self._tier_last = None            # preceding late (cost, budget), compared by time over its limit
        self._tier_said = set()           # Playback-log notes said once per file
        self._tier_outcomes = {}          # what became of this file's readings (_tier_outcome)
        self._tier_applied = None         # (chain, props) last sent: a resize re-keys it (_tier_rescaled)
        self._tier_plan_seen = None       # the plan Fit to this GPU last followed (_tier_replan)
        self._tier_power = None           # initial source, then the last change acknowledged by power_message
        self._power_notify = None         # the energy saver's notification handle (0: not offered), at the first key
        self._tier_stream_lost = ''       # why Double Stream, taken as a step, could not run (for this file)
        # Denoise is why steps were taken (quality_tiers.Cause, its steps all the frame would need without Denoise),
        # by the steps in effect after each take (an undo finds the earlier one), and why frames drop (or None)
        self._tier_denoise = {}
        self._tier_note_budget = None     # a step's Denoise explanation waits for the picture actually sent
        self._tier_denoise_drops = None
        self._denoise_noted = False       # the note that Denoise is why was shown (once a launch)
        self._tier_denoise_key = None     # Denoise's file in the chain's cache key, while those causes were found
        self._stream_rca_out = False      # Restore did not load at the last apply: Double Stream's step waits for it
        self._rca_stream_redo = False     # Double Stream's step undone at Restore (_rca_shader): the pass again
        self._stream_stepped = False      # the 'stream' step is in effect at the last apply (_doubler_shader)
        # The step up (design 11.20, "The step up"): Double Max in Double Movie's place for this file's chain,
        # while its frame fits with room (quality_tiers.room). The chain's key stays the chain's with Double
        # Movie; its readings with Double Max have a key of their own (_tier_up_key)
        self.tier_up = False
        self._tier_up_key = None          # the cache key of the chain with the step up (or None)
        self._tier_up_keyed = None        # its case at the rates it was keyed at, which the bar judges
        self._tier_up_rates = None        # those rates, kept also where no case is keyed (a window at no size)
        self._tier_up_judged = None       # (that key, rates) the cache was last consulted for
        self._tier_up_tried = set()       # the keys whose readings ended the step up in this file: not taken again
        # the verdicts of too few refreshes the cache could not keep (_tier_up_slow): the case (_tier_up_case)
        # and when, kept by this window as long as the cache would (each bars its frames a second and more)
        self._tier_up_late = {}
        self._tier_up_closed = None       # the up key a reading of the chain left no room for (_tier_up_open)
        self._tier_up_misses = 0          # readings in a row with the step up that left no room
        self._tier_up_last = None         # preceding (cost, budget) that left too little room
        self._tier_up_cached = False      # the cache decided the step up (the line says so)

    def _tier_candidate(self, step):
        """Fit to this GPU took step `step` of a stage it changes in place (a candidate step, quality_tiers.CANDIDATES,
        or Denoise without Temporal) for this file. Only the processed picture applies it."""
        return step in self.tier_steps and not self.compare.isChecked()

    def _tier_apply_candidate(self, step):
        """Record the substitution only at the point where the picture would otherwise run that stage."""
        if not self._tier_candidate(step):
            return False
        self._tier_candidates_used.add(step)
        return True

    def _tier_replan(self):
        """The plan Fit to this GPU follows changed (another preset, a lock, the ladder): the steps taken that it
        no longer allows are undone, with the steps that build on them (quality_tiers.BUILDS_ON), said; the other
        steps stay (also in the history the budget's undo walks back), and the cache decides again."""
        if self._tier_compare_mode is not None or self.compare.isChecked():
            return
        plan = self.presets.plan()
        if plan == self._tier_plan_seen:
            return
        gone = self._tier_update_plan(plan)
        if self.loaded and (gone or self._tier_judge()):
            self.apply_picture()
        elif self.loaded and self._tier_applied is not None:
            chain, _ = self._tier_applied
            self._track_cost(chain.paths_of("double"))

    def _tier_update_plan(self, plan):
        self._tier_plan_seen = plan
        self._tier_judged = None
        return self._tier_keep_steps(self.tier_steps, plan)

    def _tier_built_on(self, step):
        """The steps taken step `step` acted on here (quality_tiers.BUILDS_ON): Double Stream on Double Max's
        Double Movie only where Double Max is the model asked for, Bilinear on Chroma's Spline36 only where Chroma
        is the chroma choice (a chosen Spline36 or Double Movie needs no other step)."""
        if step == "stream" and self.doubler_asked != "max":
            return ()
        if step == "bilinear" and self.rescale_policy.chroma != CHROMA_PLUGIN:
            return ()
        return quality_tiers.BUILDS_ON.get(step, ())

    # A vo-passes read that waits for the VO thread holds mpv's core for tens of ms with the
    # doubler's 27 passes (about 50 KB of JSON), which a seek pressed meanwhile waits for. Our
    # build answers a read within 5 s of the one before from the last frame's copy, without that
    # wait (mpv 0013, COPY_WINDOW_S). So the cost is read while something shows it (COST_MS), PROBE
    # times after the doubler starts (enough to say "too slow"), then every COST_IDLE_S (every second
    # tick, 4 s, inside the window); never within SEEK_QUIET_S of a seek. A reading takes only the
    # frames rendered since the reading before it counted (_tier_newest), so two slow readings in a row
    # are of different frames.
    COST_MS = 2000
    COST_PROBES = 3
    COST_IDLE_S = 3.5
    COPY_WINDOW_S = 5.0     # mpv 0013's PERF_COPY_FOR
    # After COST_SKIPS replies in a row that could not count (the warm-up renders, a plugin is being
    # prepared, no frame rate yet), the probes slow to one per COST_BACKOFF_S until one counts.
    COST_SKIPS = 5
    COST_BACKOFF_S = 10.0

    def _init_cost(self):
        """The cost reading's state on a new window (PlayerWindow.__init__)."""
        self.doubler_mma = False          # the running doubler is the matrix-core variant
        self.doubler_mma_failed = ''      # why the matrix-core variant cannot run on this GPU
        self._doubler_reading = None       # the Fit reading that supplied the displayed whole frame
        self.doubler_cost = None          # picture_status.RenderCost while the doubler runs (vo-passes)
        self._cost_request = None
        self._cost_asked = (None, 0, 0.0)  # (request id, _passes_generation, time.monotonic()) of the last query
        self._cost_samples = 0            # vo-passes replies counted since the chain (re)started
        self._cost_skipped = 0            # replies in a row that could not count (_cost_from; COST_SKIPS)
        self._tier_since = 0.0            # time.monotonic() what mpv renders last changed (_forget_passes)
        self._cost_last = 0.0             # time.monotonic() of the last vo-passes query
        self._tier_counted_at = 0.0       # and of the query of the last reading that counted (_tier_newest)
        # the redraw list of the last vo-passes reply and when it was first seen (repr, time.monotonic()), and
        # whether mpv renews it (_redraw_read; None: not known yet, the window's first reply)
        self._redraw_seen = (None, 0.0)
        self._redraw_live = None
        self._cost_shader = None          # the doubler shader the samples belong to
        self._cost_chain = None           # and the chain (Fit to this GPU's cache key)
        self._cost_timer = QTimer(self)
        self._cost_timer.setInterval(self.COST_MS)
        self._cost_timer.timeout.connect(self._query_cost)
        # a change of libplacebo's frame-ahead state (_tier_ahead) starts the readings again once it has held
        # quality_tiers.AHEAD_SETTLE_MS (_tier_ahead_line)
        self._tier_ahead_timer = QTimer(self)
        self._tier_ahead_timer.setSingleShot(True)
        self._tier_ahead_timer.setInterval(quality_tiers.AHEAD_SETTLE_MS)
        self._tier_ahead_timer.timeout.connect(lambda: self._tier_rate_changed())

    def _track_cost(self, doubler_shaders=()):
        """While Fit tracks this chain, its GPU time (vo-passes) says in the Rescale row,
        the Artifact removal status, Fit to this GPU and the I overlay whether the frame keeps up
        (design 11.20). `doubler_shaders`: the chain's "double" stage."""
        shader = next(iter(doubler_shaders), None)
        if self._tier_tracked() and not self._closing:
            # a step taken (Restore luma only keeps the doubler's shader and the chain's key) is
            # another chain to read: the first probes start again
            chain = self._tier_read_chain
            if shader != self._cost_shader or chain != self._cost_chain:
                if shader != self._cost_shader:
                    self.doubler_cost = None        # another doubler (Double Movie in Double Max's place)
                self._cost_shader, self._cost_samples, self._cost_last = shader, 0, 0.0
                self._cost_chain, self._cost_skipped = chain, 0
            if not self._cost_timer.isActive():
                self._cost_timer.start()
        else:
            self._cost_timer.stop()
            self._cost_chain = None
            if not self.compare.isChecked():
                self._tier_set_reading(self._tier_read_chain, tracked=False)
            self._cost_shader = None
            self.doubler_cost = None
        if "double" not in self.active_shaders:
            self.doubler_cost = None

    def _cost_shown(self):
        """The timing is on screen: the settings menu (the Upscaling status), the Advanced
        window or the browser's overlay."""
        menu = getattr(self, "settings_menu", None)
        overlay = getattr(self, "attached_overlay", None)
        return bool((menu is not None and menu.isVisible())
                    or (self.advanced is not None and self.advanced.isVisible())
                    or (overlay is not None and getattr(overlay, "visible", False)))

    def _cost_fed(self):
        """While the I overlay shows, its vo-passes queries carry the doubler's timing too."""
        return self.info_visible

    def _query_cost(self):
        if not self.loaded or self._cost_request is not None or self._closing or self._cost_fed():
            return
        now = time.monotonic()
        if now - self.backend.last_seek < self.SEEK_QUIET_S:     # the user is seeking (a loop is not)
            return
        probing = self._cost_samples < self.COST_PROBES and (
            self._cost_skipped < self.COST_SKIPS or now - self._cost_last >= self.COST_BACKOFF_S)
        if probing or self._cost_shown() or now - self._cost_last >= self.COST_IDLE_S:
            self._cost_last = now
            self._cost_request = self.backend.command("get_property", "vo-passes")
            self._cost_asked = (self._cost_request, self._passes_generation, now)

    def _cost_from(self, passes, asked=None):
        """The doubler's and the chain's cost from a vo-passes reply asked at `asked`
        (time.monotonic(); None: now)."""
        # their share, and a doubler too slow: from frames since its own last counted reading, none while
        # frames do not render (_tier_measurable)
        self._redraw_read(passes, asked)
        unknown = self._redraw_unknown()     # no reading: your shaders, the Rescale row and Fit keep theirs
        cost = picture_status.render_cost(passes)
        measurable = self._tier_measurable()
        newest = self._tier_newest(asked, self._tier_counted_at) if measurable and cost is not None else None
        reading = self._tier_costs(passes, asked, newest) if newest is not None else None
        # A poll between accepted readings keeps the displayed costs of that frame together.
        keep_costs = unknown or (measurable and reading is None and not self._motion_asked()
                                 and self.tier_cost is not None and self.tier_cost.frame_with_output > 0)
        whole = None
        if not self.motion_running and not keep_costs and cost is not None:
            whole = reading or self._tier_output_cost(passes)
            if whole is not None:
                cost = picture_status.RenderCost(whole.double if cost.doubler is not None else None, whole.frame)
        if not keep_costs:
            yours = self._tier_newest(asked, self.your_shaders.counted_at) if measurable else 0
            renders = 0.0 if whole and whole.output_budgeted else self._output_renders_per_frame()
            shader_budget = self.frame_budget()
            if whole and whole.frame_with_output:
                _, shader_budget = self._judged_frame(whole, shader_budget)
                if newest is not None:
                    yours = min(yours, newest)
            self.your_shaders.reading(passes, shader_budget, newest=yours,
                                      asked=time.monotonic() if asked is None else asked,
                                      renders=renders, direct=self._output_direct())
        fresh = passes.get("fresh") if isinstance(passes, dict) else None
        if any(isinstance(p, dict) and (self._other_variant("double", str(p.get("desc", "")))
                                        or self._other_variant("rca", str(p.get("desc", "")))) for p in fresh or ()):
            if self._tier_measurable():
                self._tier_outcome("of an earlier Double or Restore variant")
            return      # asked before a matrix-to-plain switch: the old variant's timing
        if not self._tier_tracked():
            return
        if cost is None:
            if self._tier_measurable():
                self._tier_outcome("with no GPU time from mpv")
            return
        if reading is None and measurable:
            # the frame rate not known yet (nor the budget), too few frames rendered since what mpv renders last
            # changed, not known yet whether mpv renders the output stages again (_redraw_unknown), else a timer
            # that has not answered (quality_tiers.costs; defensive: render_cost above reads such a timer first, as
            # mpv's average is of the same samples)
            if not quality_tiers.budget(self.filtered_fps(), self.display_fps, speed=self.playback_speed()):
                what = "with no frame budget yet"
            elif self._tier_newest(asked, self._tier_counted_at) < quality_tiers.MIN_SAMPLES:
                what = "with too few new frames"
            elif unknown:
                what = "with the repeated renders not known yet"
            else:
                what = "with no GPU time from mpv"
            self._tier_outcome(what)
        if reading is not None:
            reading = self._reading_estimates(reading, "rca" in self.active_shaders)
        if reading is not None:          # the first probes go on until they read the chain that plays
            self._tier_counted_at = time.monotonic() if asked is None else asked
            self._cost_samples, self._cost_skipped = self._cost_samples + 1, 0
        else:
            self._cost_skipped += 1
        old = self.doubler_cost
        if "double" in self.active_shaders and not keep_costs:     # the whole frame with the output stages' renders
            self.doubler_cost = cost
            self._doubler_reading = whole
        if self.doubler_up and not (reading is not None and not reading.double):
            # the chain with Double Max is judged by the step up's own rule alone (_tier_up_measured): its readings
            # never step Motion's form down, and none is written under the chain's key (Double Movie's). A
            # reading in which nothing doubled (the picture shown 1:1) is the chain's own
            self._motion_over = []
        elif self._motion_fit_reading(reading):
            self._tier_outcome("taken by Motion's step down")
            return
        if self._tier_reading(reading):
            return
        new = self.doubler_cost
        if new is not None and (old is None or abs(new.frame - old.frame) > 0.05 * old.frame
                                or (new.doubler is None) != (old.doubler is None) or (
                new.doubler is not None and abs(new.doubler - old.doubler) > 0.05 * max(old.doubler, 0.1))):
            self._update_stats()

    # ---------------------------------------------------------------- Fit to this GPU (design 11.20)
    SLOW_READINGS = quality_tiers.SLOW_READINGS

    @property
    def doubler_slow(self):
        """Rescale's Double bands use Upscale for this file (Fit to this GPU's first step): the row
        says "Double too slow on this GPU"."""
        return "double" in self.tier_steps

    @property
    def doubler_drops(self):
        """Frames drop while the doubler runs and no step would make the frame fit (or Keep my
        choices): the chain stays, and the Rescale row says "(frames drop)"."""
        return self.tier_drops

    def gpu_fit_auto(self):
        return GPU_FIT.get(self.gpu_fit.currentText(), "auto") == "auto"

    def _gpu_fit_changed(self, *_):
        """Auto or Keep my choices, from any view. Keep my choices undoes this file's steps at once;
        Auto measures and decides again (frames that drop were measured with every choice running)."""
        if self._tier_compare_mode is not None or self.compare.isChecked():
            return
        self._tier_update_mode()
        self.apply_picture()

    def _tier_update_mode(self):
        if self.loaded:
            self._player_note(f"Fit to this GPU: {self.gpu_fit.currentText()}")
        if not self.gpu_fit_auto():
            self.tier_steps, self._tier_taken = (), []
            self._tier_parents.clear()
            self.motion_fit, self._tier_motion_taken = None, []
        self._tier_judged = None
        # the first probes again: the chain may be the one read before (Keep my choices read it too), and Auto
        # would otherwise wait for the next idle probe (COST_IDLE_S) before it judges
        self._cost_samples, self._cost_skipped, self._cost_last = 0, 0, 0.0

    def _tier_reset(self):
        """A new file: nothing stepped down, nothing measured yet (the cache may decide at once)."""
        self.tier_steps = ()
        self._tier_taken = []
        self._tier_parents.clear()
        self._tier_note_budget = None
        self._tier_motion_taken = []
        self._tier_key, self._tier_parts, self._tier_judged = None, None, None
        self._tier_decision = None
        self._tier_set_reading(None)
        self._tier_step_key, self._tier_step_judged, self._tier_step_rca = None, None, False
        if not self._tier_reopen:
            self._tier_play = uuid.uuid4().hex[:12]     # a new play (a reopen by the player keeps it)
        self._tier_reopen = False
        self._tier_said = set()
        self._tier_applied = None
        self._tier_stream_lost = ''
        self._stream_rca_out = False
        self._tier_denoise = {}
        self.tier_up, self._tier_up_key, self._tier_up_judged, self._tier_up_cached = False, None, None, False
        self._tier_up_tried = set()
        self._tier_up_closed = None
        self._tier_outcomes = {}        # what became of this file's readings (_tier_outcome)

    def frame_rate(self):
        """The frames per second the measured whole frame must keep up with (quality_tiers.budget): the
        video's, or the display's where it is slower (mpv renders one per refresh); while Motion's rule for
        the new frame applies (quality_tiers.motion_budget), the new frames a second. None while unknown."""
        rate = self._tier_motion_rate()
        if rate:
            return round(rate, 3)
        budget = quality_tiers.budget(self.filtered_fps(), self.display_fps, speed=self.playback_speed())
        return round(1000.0 / budget, 3) if budget else None

    def frame_budget(self, between=None, passes=None):
        """The ms the measured whole frame (one new frame's render) may take (quality_tiers.budget), or None:
        at the rate after mpv's filters (filtered_fps) and the playback speed; while Motion runs, with the
        refreshes' pictures as last read (`between`, else _tier_between) in each film frame's time; under
        display sync without it, the lead a repeated frame is rendered by (quality_tiers.sync_lead). Where
        libplacebo renders the next frame ahead, spread over the refreshes before it by its passes (`passes`,
        Costs.passes, else _tier_passes: _tier_ahead_passes), with each refresh's render (`between`), as far as
        was measured on the render API."""
        return quality_tiers.budget(self.filtered_fps(), self.display_fps, self._motion_asked(),
                                    self.playback_speed(), between or self._tier_between, self._display_synced(),
                                    self._tier_ahead_passes(passes) or (), self.render_api())

    def _tier_ahead_passes(self, passes=None):
        """quality_tiers.budget's `ahead`: the new frame's passes (`passes`, else the last reading's; (): not
        read) while libplacebo renders the next frame ahead, which it does only under display sync and where no
        shader of the chain reads frames ahead at the output stage (mpv then does not ask, and libplacebo says
        nothing); None otherwise."""
        if not self._tier_ahead or not self._display_synced() or self._tier_output_ahead:
            return None
        return self._tier_passes if passes is None else passes

    def _tier_ahead_line(self, text):
        """One of libplacebo's log lines (player_events): it says when it starts or stops rendering the next frame
        ahead (quality_tiers.AHEAD_ON, AHEAD_OFF), which changes the budget once its passes are read. The reasons
        that hold for a moment (quality_tiers.AHEAD_HOLDS: a pause, the file's end, mpv not syncing to the display,
        which _tier_ahead_passes asks itself) keep the state. The budget follows a change at once; the readings
        start again once it has held quality_tiers.AHEAD_SETTLE_MS (_tier_rate_changed: at a looped clip's seam it
        says off and on again within 0.1 s), and a reading taken while a change has not held is not judged
        (_tier_reading; one after the state came back is)."""
        if text.startswith(quality_tiers.AHEAD_ON):
            ahead = True
        elif text.startswith(quality_tiers.AHEAD_OFF) and not any(why in text for why in quality_tiers.AHEAD_HOLDS):
            ahead = False
        else:
            return
        if ahead != self._tier_ahead:
            self._tier_ahead = ahead
            self._tier_ahead_timer.start()

    def _tier_motion_rate(self, between=None):
        """The new frames a second the budget is of while Motion's rule applies, else None."""
        return quality_tiers.motion_new_frames(self.filtered_fps(), self.display_fps, self._motion_asked(),
                                               self.playback_speed(), between or self._tier_between)

    def _tier_rate_key(self):
        """What the budget depends on besides the refreshes' pictures, the frames' rate at the playback speed and
        the display's rate (the output stages' renders a new frame pays follow them where the budget stays: 24 fps
        at 1x and 2.5x on 120 Hz, the lead both, one render and two; 80 fps on 120 and 144 Hz, 1.5 and 1.8): a
        change re-judges (_tier_rate_changed)."""
        fps, display, motion, speed = self.filtered_fps(), self.display_fps, self._motion_asked(), self.playback_speed()
        sync = self._display_synced()
        return (quality_tiers.budget(fps, display, motion, speed, sync=sync),
                quality_tiers.motion_new_frames(fps, display, motion, speed, between=1.0),
                bool(self._tier_ahead_passes()), float(fps) * (speed or 1.0) if fps else None, display, sync,
                self.audio_clock_pending())

    def _tier_timing(self, frame, budget, between=None, ahead=None):
        """The timing for the Fit line and the Playback log: 'x of y ms per frame at z fps', and while Motion's
        rule applies '… per new frame at z fps · Motion b of r ms a refresh at h Hz' (`between`: the refreshes'
        pictures read with this frame, else _tier_between)."""
        between = between if between and between[0] else self._tier_between
        rate = self._tier_motion_rate(between)
        return quality_tiers.timing(frame, budget, round(rate, 3) if rate else self.frame_rate(),
                                    between[0] if rate else None, self.display_fps if rate else None,
                                    synced=not rate and (self._sync_lead_binds() if ahead is None else not ahead and self._display_synced()),
                                    ahead=self._tier_ahead_counts() if ahead is None else ahead)

    def _reading_estimates(self, reading, rca):
        """A reading of the chain as it runs (live, or a stepped chain's from the cache) with the estimates of
        what it does not run (`rca`: Restore runs in it), as of the doubler this pass chose."""
        if self.doubler_model == "streamed" and rca:
            # Double Stream restores luma where it doubles, so Restore's luma net does not run there and has
            # no reading; Upscale in its place gives that net back (quality_tiers.RESTORE_LUMA_SHARE)
            reading = reading._replace(luma_back=quality_tiers.restore_luma_estimate(reading.double))
        if self.doubler_model == "max":
            # what Double Movie would take in Double Max's place (quality_tiers.MOVIE_SHARE)
            reading = reading._replace(movie=quality_tiers.movie_estimate(reading.double))
        if self.doubler_model == "streamed" and self._stream_stepped:
            # Fit to this GPU's Double Stream in Double Movie's place: Upscale in its place is estimated from
            # Double Movie's time (quality_tiers.movie_from_stream), not Double Stream's
            reading = reading._replace(movie=quality_tiers.movie_from_stream(reading.double, self.render_api(),
                                                                           self.doubler_mma))
        return self._with_estimates(reading)

    def _motion_reading_rate(self):
        return quality_tiers.motion_new_frames(self.filtered_fps(), self.display_fps, self.motion_running,
                                               self.playback_speed(), between=1.0)

    def _tier_costs(self, passes, asked=None, newest=None):
        """A reading of the chain (quality_tiers.costs) from a vo-passes reply asked at `asked`: the samples
        since what mpv renders last changed (`newest`; None: since the last reading that counted); under display
        sync the output stages' renders a new frame pays (_output_renders_per_frame); while Motion runs, the
        refreshes' pictures over the same time (one a refresh), and the share of them where a new frame arrives
        (the frames' rate over the display's). Sharpen's part only where the chain runs the built-in Sharpen
        (_tier_wants). None while the output stages' renders are due and it is not known yet whether mpv renews
        the redraw list (_redraw_unknown): a reading of the new frame alone would be judged short. A reading taken
        while their count is not known (_output_renders_unknown) is of none of them, Costs.renders 0, never stored
        (_tier_charged_now)."""
        newest = self._tier_newest(asked, self._tier_counted_at) if newest is None else newest
        rate = self._motion_reading_rate()
        if not rate:
            if self._redraw_unknown():
                return None
            cost = self._tier_output_cost(passes, newest)
            if cost is not None and self._output_renders_unknown():
                # their count is not known: a reading of none of them, never stored nor read as the chain's cost
                cost = cost._replace(renders=0.0)
        else:
            cost = quality_tiers.costs(passes, newest, int(newest * self.display_fps / rate), rate / self.display_fps)
        if cost is not None and not self._tier_wants.get("sharpen"):
            # a shader of the user's named as Sharpen's passes is not the built-in Sharpen: no step turns it off
            cost = cost._replace(sharpen=0.0)
        return cost

    def _tier_output_cost(self, passes, newest=None):
        """Measure the new frame and its output renders on the same samples, then charge the chosen budget."""
        renders = self._output_renders_per_frame()
        direct = self._output_direct()
        cost = quality_tiers.costs(passes, newest, per_frame=renders, direct=direct)
        if cost is None or self.motion_running:
            return cost
        if renders != 1.0 or direct or not cost.between:
            return cost._replace(between=0.0, arrival=0.0)
        # The measured frame includes one full output render. Keep that total so the same
        # reading can be judged again under the lead or with every refresh already budgeted.
        cost = cost._replace(frame_with_output=cost.frame)
        return self._judged_frame(cost, None)[0]

    def _judged_frame(self, cost, budget):
        """Pair the measured frame with the limit that gives its own fresh work the most time."""
        if not cost.frame_with_output:
            return cost, budget
        choice = self._repeated_budget((cost.between, cost.arrival), cost.passes)
        if choice is None:
            return cost._replace(frame=cost.frame_with_output, output_budgeted=False), budget
        frame = cost.frame_with_output - cost.between if choice.ahead else cost.frame_with_output
        if cost.frame != frame or cost.output_budgeted != choice.ahead:
            cost = cost._replace(frame=frame, output_budgeted=choice.ahead)
        return cost, choice.ms

    def _repeated_budget(self, between, passes):
        fps, hz = self.filtered_fps(), self.display_fps
        rate = fps and fps * self.playback_speed()
        if not rate or not hz or rate >= hz or self._motion_asked() or not self._display_synced():
            return None
        mean, arrival = quality_tiers.pictures(between)
        return quality_tiers.repeated_budget(rate, hz, mean, arrival,
                                             self._tier_ahead_passes(passes) if mean else (), self.render_api())

    def _display_synced(self):
        """mpv's video-sync is one of the display's (Motion's, or the viewer's Sync to the display), unless mpv
        says display sync is inactive for that mode."""
        mode = self.motion_sync_mode()
        if mode is not None:
            return mode.startswith("display") and self.motion_sync_active is not False
        return self.video_sync_choice().startswith("display") and not self.display_sync_said_off()

    def _tier_ahead_counts(self):
        """The budget is the frame ahead's (quality_tiers.ahead_budget gave more than without it)."""
        passes = self._tier_ahead_passes()
        if not passes:
            return False
        if not self._motion_asked():
            choice = self._repeated_budget(self._tier_between, passes)
            return bool(choice and choice.ahead)
        fps, speed = self.filtered_fps(), self.playback_speed()
        return self.frame_budget() != quality_tiers.budget(fps, self.display_fps, self._motion_asked(), speed,
                                                           self._tier_between, self._display_synced())

    def _sync_lead_binds(self):
        """Under display sync without Motion the lead is the budget (quality_tiers.sync_lead), not the frame's time
        after mpv's resampling (quality_tiers.shown_ms: 59.5 fps on 120 Hz is two refreshes, within the lead);
        not where the next frame is rendered ahead (its budget spreads over the frame's refreshes)."""
        fps, hz = self.filtered_fps(), self.display_fps
        if self._motion_asked() or not self._display_synced() or not fps or not hz or self._tier_ahead_counts():
            return False
        rate = float(fps) * (self.playback_speed() or 1.0)
        return rate < hz and quality_tiers.sync_lead(hz) < quality_tiers.shown_ms(rate, hz)

    def _output_renders(self):
        """The output stages' renders a new frame pays (quality_tiers.output_charges): under display sync mpv
        renders them at every refresh, from the frame mixer's cache. The refreshes per new frame; 1 where only the
        new frame's refresh counts: under the lead, where the frame ahead's budget counts each refresh's render
        itself (_tier_ahead_counts), and where each frame is shown at one refresh (_one_refresh_a_frame: mpv
        renders its output stages once, from the cache where it caches the frame, as it does with the frame
        ahead; `direct` tells the frames it renders whole). None where they are not charged: the audio clock (mpv
        renders each frame whole, its output stages with it), mpv saying it does not sync to the display though
        asked to (display_sync_said_off: bitstreamed sound, a rate it cannot follow), a rate unknown, and Motion's
        rule (asked: its refreshes' pictures hold them)."""
        fps, hz = self.filtered_fps(), self.display_fps
        if self._motion_asked() or not self._display_synced() or not fps or not hz:
            return None
        if self._one_refresh_a_frame() or self._sync_lead_binds() or self._tier_ahead_counts():
            return 1.0      # only the new frame's refresh counts (its own render)
        return float(hz) / (float(fps) * (self.playback_speed() or 1.0))

    def _output_renders_unknown(self):
        """Display sync asked, mpv not saying it is off, no Motion, and the display's or the frames' rate not
        known: the output stages' renders a new frame pays are not known (mpv syncs only with the display's
        rate known, but keeps syncing on its measured interval where it loses the rate later)."""
        fps, hz = self.filtered_fps(), self.display_fps
        return not (fps and hz) and not self._motion_asked() and self._display_synced()

    def _one_refresh_a_frame(self):
        """Each frame is shown at one refresh: its rate at the playback speed is the display's within mpv's
        resampling (quality_tiers.SYNC_RESAMPLE), or faster."""
        fps, hz = self.filtered_fps(), self.display_fps
        return bool(fps and hz) and float(fps) * (self.playback_speed() or 1.0) * (
            1 + quality_tiers.SYNC_RESAMPLE) >= float(hz)

    def _output_renders_per_frame(self):
        """quality_tiers.costs' `per_frame`: _output_renders while mpv renews the redraw list (_redraw_live), else
        None: a list it no longer renews keeps what it held, a removed or renamed hook's passes too."""
        return self._output_renders() if self._redraw_live else None

    def _redraw_unknown(self):
        """The output stages' renders are due (_output_renders) and it is not known yet whether mpv renews the
        redraw list (_redraw_live None: the window's first reply, the first after what mpv renders changed or
        frames render again): no reading is taken (_tier_costs), and the I overlay's GPU time, your shaders' and
        the Rescale row's whole frame keep what they showed (_cost_from, _info_passes)."""
        return self._redraw_live is None and self._output_renders() is not None

    def _output_direct(self):
        """quality_tiers.costs' `direct`: frames shown at one refresh, which mpv renders whole where it does not
        cache them, their output stages in the fresh list (it caches a frame only where it shows it again,
        skip_caching_single_frame, or renders the next one ahead): under display sync at one refresh a frame
        (_one_refresh_a_frame: whole, or each from the cache once, as the lists show), and with fewer than 2
        refreshes a frame after mpv's resampling (quality_tiers.SYNC_RESAMPLE of mpv's speed factor, the
        refreshes a frame over 2: 60 fps on 119.88 Hz is 2 each, from 1.98)
        where libplacebo does not render the next frame ahead."""
        renders = self._output_renders()
        if renders is None:
            return False
        if self._one_refresh_a_frame():
            return True
        return (1.0 < renders < 2.0 * (1 - quality_tiers.SYNC_RESAMPLE)
                and self._tier_ahead_passes() is None)

    def _tier_renders(self):
        """The output stages' renders a reading is charged now (Costs.renders; 1 where none), whether or not mpv
        is known yet to renew the redraw list (a window's first reply, a file after one whose list it did not
        renew): the cache's entries charged another count are not read (quality_tiers.Cache.get), and a reading
        charged another count is not stored (_tier_charged_now). 0 while their count is not known
        (_output_renders_unknown): no entry is read, none stored."""
        if self._output_renders_unknown():
            return 0.0
        return self._output_renders() or 1.0

    def _tier_charged_now(self, cost):
        """The reading was charged the output stages' renders a new frame pays now (_tier_renders, within
        quality_tiers.RENDERS_SAME): one charged another count (before mpv's redraw list is known to be renewed)
        is not stored, so the chain's entry is never one read at a count it was not charged; none while their
        count is not known (_tier_renders 0)."""
        renders = self._tier_renders()
        return renders > 0 and abs(cost.renders - renders) <= quality_tiers.RENDERS_SAME * renders

    def _redraw_read(self, passes, asked=None):
        """Whether mpv renews the reply's redraw list (_redraw_live): it renews it only at a render of the output
        stages from the frame mixer's cache (under display sync, at each refresh of a frame shown again; elsewhere
        a pause, a still, the OSD), and keeps the list as it was otherwise, a removed or renamed hook's passes too.
        Renewed where it changed since the reply before (each render's samples too); not where it is the same two
        refreshes or more after it was first seen (at one refresh a frame without the frame ahead mpv renders
        each frame whole and never renews it); nearer than that, as it was; None at the window's first reply. A
        reply asked before the list was last forgotten (_redraw_forget) is not read: it may hold the list renewed
        before."""
        redraw = passes.get("redraw") if isinstance(passes, dict) else None
        seen, since = self._redraw_seen
        now = time.monotonic() if asked is None else asked
        if seen is None and now < since:
            return
        text = repr(redraw)
        if text != seen:
            self._redraw_live = True if seen is not None else None
            self._redraw_seen = (text, now)
        elif now - since >= 2.0 / (self.display_fps or 60.0):
            self._redraw_live = False

    def _redraw_forget(self):
        """What mpv renders changed (_forget_passes) or frames render again (_tier_rendering_again): the next
        reply's redraw list may be one mpv renewed before and keeps (at a pause's renders, a seek's, for the chain
        before), so whether it renews the list is not known until the replies after it say (_redraw_read: None
        at the next reply, as at a window's first); a reply asked before now is not read."""
        self._redraw_seen = (None, time.monotonic())
        self._redraw_live = None

    def _motion_asked(self):
        """Motion runs, or waits for its shader at a new size (a resize, full screen): the budget stays one
        refresh meanwhile, so steps taken under Motion are not undone for the moment it waits."""
        return bool(self.motion_running) or self.motion_status == MOTION_WAITING

    def _tier_rate_changed(self):
        """The frame rate, the playback speed, deinterlacing, Motion (asked for) or the display's rate
        changed, so the budget may have: readings start again (three probes at the new rate, samples
        counted from now), steps taken for a tighter budget are undone where the frame they were taken on
        now fits clearly (_tier_undo), and the cache decides again for the new budget. Re-applies of the
        picture (a resize, Motion waiting for its shader) never undo steps."""
        if not self.loaded or self._closing or self.compare.isChecked() or self._tier_compare_mode is not None:
            return
        rates = self._tier_rate_key()
        self._tier_set_reading(self._tier_read_chain)
        if rates == self._tier_rate_budget:
            return
        undone = self._tier_update_budget(rates)
        if self._tier_judge() or undone:
            self.apply_picture()
        else:
            self._update_stats()

    def _tier_update_budget(self, rates):
        self._tier_rate_budget = rates
        self.info_gpu_ms = None
        budget = self.frame_budget()
        self._cost_samples, self._cost_skipped = 0, 0
        self._tier_rendering_again()        # what rendered before was timed to the old rate
        undone = budget is not None and self.gpu_fit_auto() and self._tier_undo(budget)
        if undone:
            self._tier_judged = None
        return undone

    def _tier_undo(self, budget):
        """Steps taken while the budget was tighter than `budget` (a faster speed, Motion running, a faster
        rate) are undone, the last taken first, where the whole frame they were taken on (with the steps
        before them) fits `budget` beyond the readings' noise (quality_tiers.NOISE), or fits it and the
        budget grew by more than that noise since (2x back to 1x: the readings then decide again). 2.0x to
        1.9x keeps steps a 2x frame needed, so each speed press does not reload shaders. Otherwise they stay
        and the readings go on at the new budget. True when steps were undone (the picture is set again)."""
        noise = 1 + quality_tiers.NOISE

        def clears(at, frame):
            limit = budget
            if isinstance(frame, tuple):
                measured, taken = frame
                renders = self._output_renders()
                if renders is None:
                    if self._motion_asked() or self._display_synced():
                        return False
                    renders = 1.0    # the audio clock renders each frame whole
                if renders == 1:
                    current, limit = self._judged_frame(measured, budget)
                    stages, output = self._tier_projection(current)
                    charge = 0.0 if current.output_budgeted else current.between
                else:
                    # Charge every extra refresh, also where some frames render whole. This bounds
                    # their cost from above. Scale the earlier steps' redraw savings with the charge.
                    extra = renders - 1
                    depth = 'dither10' if measured.dither10 else 'dither'
                    stages = measured._replace(frame=measured.frame_with_output + extra * measured.between,
                                               sharpen=measured.sharpen + extra * measured.built_in_redraw_sharpen,
                                               **{depth: getattr(measured, depth) + extra * measured.redraw_dither})
                    charge, output = renders * measured.between, None
                frame = quality_tiers.predict(stages, taken, self.scale_state, output)
                if not measured.output_budgeted:
                    at -= measured.between
                frame -= charge
                limit -= charge
            fits = frame is not None and (frame * noise <= limit or (frame <= limit and limit >= at * noise))
            return at * (1 + 1e-6) < limit and fits

        before = None
        while self._tier_taken:
            steps, at, frame, _ = self._tier_taken[-1]
            if not clears(at, frame):
                break
            self._tier_taken.pop()
            before = steps
        # Motion's pictures a second, lowered first, come back last: once every chain step taken after them is
        # undone, where the video's new frames a second fell clearly below those it was lowered at (a slower
        # speed): Motion's own pictures between them make the budget no measure of that
        given = False
        rate = self._tier_new_frames()
        while (self._tier_motion_taken and len(self._tier_taken) <= self._tier_motion_taken[-1][2] and rate
               and rate * noise < (self._tier_motion_taken[-1][1] or 0.0)):
            self.motion_fit, given = self._tier_motion_taken.pop()[0], True
        if given:
            self._player_note(f"Fit to this GPU: Motion's pictures a second undone (the frame may take {budget:.1f} ms "
                              f"now)")
            # the readings start again at the restored rate, as after the step down
            self._cost_samples, self._cost_skipped = 0, 0
            self._forget_passes(settle=True)
        if before is None:
            return given
        undone = [step for step in self.tier_steps if step not in before]
        self._tier_keep_steps(before)
        if undone:
            self._player_note(f"Fit to this GPU: {', '.join(quality_tiers.STEP_NAMES[s] for s in undone)} undone "
                              f"(the frame may take {budget:.1f} ms now)")
        return True

    def _tier_keep_steps(self, steps, plan=None):
        """Recheck the steps remaining after an undo or a plan change, including their recorded entries."""
        plan = plan if plan is not None else self.presets.plan()
        held = quality_tiers.closure(set(steps).intersection(plan.allowed))
        through = {step for step, parent in self._tier_parents.items() if parent in plan.allowed}
        gone = set(steps).difference(held, through)
        more = True
        while more:
            more = False
            for step in steps:
                if step not in gone and set(self._tier_built_on(step)) & gone:
                    gone.add(step)
                    more = True
        if gone:
            names = ', '.join(quality_tiers.STEP_NAMES[s] for s in steps if s in gone)
            self._player_note(f"Fit to this GPU: {names} undone (the preset in effect or the step-down ladder no "
                              "longer allows it)")
            steps = tuple(step for step in steps if step not in gone)
            self._tier_forget_steps(gone)
            if "stream" in gone:
                self._stream_stepped = False
        self.tier_steps = steps
        self._tier_parents = {step: parent for step, parent in self._tier_parents.items() if step in steps}
        return gone

    def _tier_forget_steps(self, gone):
        """Forget lost steps using only what each saved decision took and covered."""
        history = []
        for before, at, frame, result in self._tier_taken:
            lost = gone.intersection(result or ())
            if lost:
                # Losing an own step always invalidates the choice. An inherited step can go
                # if this choice covered it or chose Dither at the other output depth.
                own = set(result).difference(before)
                # A reading that chose Dither at one depth had no time for the other depth.
                exposed = lost.intersection(quality_tiers.shown(result))
                depths = {"dither", "dither10"}
                if own & depths:
                    exposed -= depths
                if lost.intersection(own) or exposed:
                    result = None
                else:
                    result = tuple(step for step in result if step not in lost)
            removed = gone.intersection(before)
            if removed:
                if isinstance(frame, tuple) and removed.issubset(frame[1]):
                    reading, taken = frame
                    frame = reading, tuple(step for step in taken if step not in removed)
                else:
                    # The earlier steps were already applied when this frame was timed.
                    # It cannot tell what the restored stages now cost.
                    frame = None
            history.append((tuple(step for step in before if step not in gone), at, frame, result))
        self._tier_taken = history

    def _tier_picture_steps(self, steps):
        """Changes this set of steps shows on the current picture, counting covered steps once."""
        return quality_tiers.shown(self._tier_in_effect(steps))

    @property
    def tier_cached(self):
        """A cached decision matches this picture and contributed a change that shows."""
        visible = self._tier_picture_steps(self.tier_steps)
        showing = set(visible)
        return any(self._tier_picture_steps(result) == visible
                   for before, _, _, result in self._tier_taken
                   if result is not None and not showing.issubset(before))

    def _tier_projection(self, cost):
        """Stage times paid by the fresh frame and the extra time a cheaper refresh would allow it."""
        if cost.frame_with_output and not self._motion_asked() and self._tier_ahead_passes(cost.passes):
            fps = self.filtered_fps()
            rate = fps and fps * self.playback_speed()
            if rate and self.display_fps and rate < self.display_fps:
                return quality_tiers.output_projection(cost, rate, self.display_fps, self.render_api())
        return cost, None

    def _tier_decide(self, cost, budget, whole=False, audio_clock=False):
        parents = {}
        cost, output = (cost, None) if audio_clock else self._tier_projection(cost)
        decision = quality_tiers.decide(cost, budget, self.scale_state, self.tier_steps, whole=whole,
                                        plan=self.presets.plan(), motion=self._tier_motion_order(), parents=parents, output=output)
        return decision, parents

    def _tier_take(self, steps, budget, frame, cached, cause=None, parents=None, reading=None, whole=False):
        """Steps are taken (added to those taken) at this budget, on this whole frame (with the steps
        taken before), measured or (`cached`) predicted from the cache. `cause`: Denoise is why
        (quality_tiers.denoise_cause), kept for the steps now in effect (_tier_denoise_cause)."""
        before = self.tier_steps
        self._tier_parents.update(parents or {})
        steps = tuple(steps)
        self.tier_steps = quality_tiers.ordered(before + steps)
        verdict = None if cached else (self.tier_drops, self._tier_denoise_drops)
        self._tier_decision = (self.tier_steps, (reading, budget), verdict) if reading is not None else None
        result = self.tier_steps if cached else None
        # To undo a step, compare the same fresh work at the new rates. A whole-chain
        # cache decision must still allow for the steps already taken when it was made.
        measured = (reading, before if whole else ()) if reading and reading.frame_with_output else frame
        self._tier_taken.append((before, budget, measured, result))
        self._tier_note_budget = budget
        if "stream" in steps:
            self._stream_rca_out = False        # Double Stream's step tries Restore beside it afresh
        earlier = self._tier_denoise.get(before)
        if cause is not None or earlier is not None:
            # without Denoise: what the earlier takes would have needed, and what this one would
            ms = cause.ms if cause is not None else earlier.ms
            would = cause.steps if cause is not None else tuple(steps)
            self._tier_denoise[self.tier_steps] = quality_tiers.Cause(
                ms, quality_tiers.ordered((earlier.steps if earlier is not None else before) + would), False)
        else:
            self._tier_denoise.pop(self.tier_steps, None)     # from a take undone since, for another reason

    def _tier_cause(self, cost, budget, decision, whole=False):
        """Denoise's part in `decision`, made on cost at this budget (quality_tiers.denoise_cause); with Keep my
        choices, where frames drop, whether the frame would fit without Denoise's passes."""
        if not self.gpu_fit_auto():
            fits = 0 < cost.denoise and cost.frame - cost.denoise <= budget
            return quality_tiers.Cause(cost.denoise, (), True) if fits else None
        cost, output = self._tier_projection(cost)
        return quality_tiers.denoise_cause(cost, budget, decision, self.scale_state, self.tier_steps, whole,
                                           self.presets.plan(), self._tier_motion_order(), output)

    def _tier_denoise_cause(self):
        """Denoise is why frames drop or why steps in effect were taken (a quality_tiers.Cause whose steps are all
        the frame would need without it), or None. Compare shows the original: none then."""
        if self.compare.isChecked() or not self.denoise_active:
            return None
        if self.tier_drops:
            return self._tier_denoise_drops
        cause = self._tier_denoise.get(self.tier_steps) if self.gpu_fit_auto() else None
        return cause if cause is not None and quality_tiers.denoise_given(cause, self._tier_in_effect()) else None

    def _tier_denoise_keyed(self, keyed):
        """Denoise's file in the chain's cache key is `keyed`: at another (another level, Temporal or format) what
        Denoise was found to take is not this one's, and is forgotten."""
        if keyed != self._tier_denoise_key:
            self._tier_denoise_key, self._tier_denoise = keyed, {}

    def _denoise_costs(self):
        """The Noise reduction row's and status's ending where Denoise is why (quality_tiers.denoise_costs)."""
        return quality_tiers.denoise_costs(self._tier_denoise_cause(), self._tier_in_effect())

    def _tier_denoise_said(self, budget):
        """Denoise is why: the Playback log says so once per file (what was given up for it, and that frames drop,
        each once), and the player's note once a launch."""
        cause = self._tier_denoise_cause()
        if cause is None or budget is None:
            return
        note = quality_tiers.denoise_note(cause, self._tier_in_effect(), budget)
        said = ("denoise cause", bool(quality_tiers.denoise_given(cause, self._tier_in_effect())))
        if said not in self._tier_said:
            self._tier_said.add(said)
            self._player_note(f"Fit to this GPU: {note}")
        if not self._denoise_noted:
            self._denoise_noted = True
            self.message_banner.show_message(note, 'info')

    def _tier_motion_order(self):
        """Motion's Partial or Smooth runs: Double's steps come first among the chain's (quality_tiers.MOTION_RANKED)."""
        plan = self.motion_runs if self.motion_running else None
        return plan is not None and plan.level in STEPPED

    def _tier_motion_keep(self, size, level, target):
        """Fit to this GPU's cap on Motion's pictures a second holds for its size, mode and display rate: at
        another (a resize, full screen, another mode or display rate) it goes, with its history, and the
        readings decide again there."""
        if self.motion_fit is None or size is None or self.motion_fit[:4] == (*size, level, target):
            return
        # the chain steps taken after it go too (Motion's rate first: none stays without it)
        after = self._tier_motion_taken[0][2] if self._tier_motion_taken else len(self._tier_taken)
        if len(self._tier_taken) > after:
            before = self._tier_taken[after][0]
            undone = [step for step in self.tier_steps if step not in before]
            self._tier_keep_steps(before)
            self._tier_taken = self._tier_taken[:after]
            if undone:
                self._player_note(f"Fit to this GPU: {', '.join(quality_tiers.STEP_NAMES[s] for s in undone)} undone "
                                  f"with Motion's pictures a second (another size, mode or display rate)")
        self.motion_fit, self._tier_motion_taken = None, []

    def _tier_new_frames(self):
        """The video's new frames a second (after mpv's filters, at the playback speed), or None."""
        fps = self.filtered_fps()
        return float(fps) * (self.playback_speed() or 1.0) if fps else None

    def _tier_motion_lower(self):
        """The next Motion rate Fit could measure for on this chain."""
        plan = self.motion_runs if self.motion_running else None
        if (plan is None or plan.level not in STEPPED or plan.step is None
                or getattr(plan, "faster", 0) or self.motion_key is None):
            return None
        return next((s for s in motion_offered(*self._motion_rates()) if s.rate < plan.step.rate * (1 - 1e-6)
                     and s.rate >= quality_tiers.MOTION_FLOOR * (1 - motion_rate.TOLERANCE)), None)

    def _tier_motion_down(self, frame, budget, measured, between=None):
        """Fit to this GPU's first step while Motion's Partial or Smooth runs (design 11.20, "Motion's rate
        first"): the next lower pictures-a-second step at or above quality_tiers.MOTION_FLOOR, before any step
        of the chain's. It is Fit's own cap (motion_fit: this file, size, mode and display rate), beside Motion's
        too-slow state; the row says why as when Motion's rule steps it. The readings start again at the new
        rate. True when the rate was lowered (the caller sets the picture again)."""
        plan = self.motion_runs
        lower = self._tier_motion_lower()
        if not self.gpu_fit_auto() or lower is None:
            return False
        width, height = self.motion_key[:2]
        when = self._tier_timing(frame, budget, between)
        self._tier_motion_taken.append((self.motion_fit, self._tier_new_frames(), len(self._tier_taken)))
        self.motion_fit = (width, height, self._motion_level(), self.motion_display_hz(), lower.rate,
                           plan.step.rate)
        # the readings start again at the new rate (a step that keeps Motion's shader file changes only its options,
        # which no picture change marks): three probes, samples from now
        self._cost_samples, self._cost_skipped = 0, 0
        self._forget_passes(settle=True)
        self._player_note(f"Fit to this GPU: {MOTION_NAMES[plan.level]} at {motion_rate.rate_text(lower.rate)} fps "
                          f"in place of {motion_rate.rate_text(plan.step.rate)} fps ({measured}: whole frame {when})")
        return True

    def _tier_stream_heal(self):
        """Restore loads again while Fit to this GPU's Double Stream step waits for it (_stream_rca_out) without a
        warm-up of its programs: its shader written after an error, turned off and on, a preset whose programs
        are prepared. The step is tried again (True: the caller sets the picture again). Where Restore beside
        Double Stream still does not load, that pass waits again before anything reaches mpv."""
        if not (self._stream_rca_out and "stream" in self.tier_steps and "rca" in self.active_shaders):
            return False
        self._stream_rca_out = False
        return True

    def _tier_in_effect(self, steps=None):
        """Which retained steps apply to this picture, for readings and saved choices alike."""
        if self.compare.isChecked():
            return ()
        if steps is None:
            steps = self.tier_steps
        return tuple(step for step in steps if self._tier_step_applies(step, steps))

    def _tier_step_applies(self, step, steps):
        if step in (*quality_tiers.CANDIDATES, "dither10", "denoise_temporal"):
            return step in self._tier_candidates_used
        if step in ("restore_chroma", "restore"):
            if self.rca_error or self._restore_choice() is None:
                return False
            if self._restore_has_chroma():
                return True
            # Without a chroma net, Restore off saves only the luma that Double Stream would not handle.
            return step == "restore" and (self.doubler_slow or self._fit_double_model() != "streamed")
        if step == "chroma":
            return (self.rescale.isChecked() and self.rescale_policy.chroma == CHROMA_PLUGIN
                    and not self._chroma_problem())
        if step == "downscale":
            scale = self.scale_state
            if not (scale and self.rescale.isChecked() and self.rescale_policy.downscales
                    and self._downscale_problem() is None):
                return False
            model = self._fit_double_model()
            if model == "custom" or (model is not None and not self.doubler_slow):
                scale = picture_status.doubled(scale)
            return scale.downscale_range
        model = self._fit_double_model()
        if model in (None, "custom"):
            return False
        if step == "max":
            return model == "max"
        if step == "stream":
            if model == "streamed" or self._restore_choice() is None:
                return False
            if model == "max" and "max" in self.tier_steps:
                model = "clean"
            return "double" in steps or self._stream_for_movie(model) is not None
        return True

    def _fit_double_model(self):
        """The requested doubler at the current size, before Fit substitutes a model."""
        if not self._doubler_chosen() or not self._doubles_now():
            return None
        if self.your_shaders.doubler() is not None:
            return "custom"
        if self.doubler_unwritten:
            return None
        choice, _ = self._available_doubler()
        return choice.model if choice is not None else None

    def _stream_for_movie(self, model):
        """The Restore preset for a retained Double Stream replacing the current Double Movie."""
        if model == "clean" and "stream" in self.tier_steps and not self.doubler_slow:
            return self._stream_restore()
        return None

    def _stream_restore(self):
        """The Restore choice Double Stream runs at as Fit to this GPU's step in Double Movie's place, or None
        where the step cannot be in effect: Restore does not run (off, its Auto finds nothing to restore or has
        not decided, failed, not for this format, or Fit's own Restore off) or Double Stream cannot run here
        (_tier_stream_off). Its strength is that of the Restore preset that runs (as when it is chosen)."""
        if self._tier_stream_off(asked=False) != "" or "restore" in self.tier_steps:
            return None
        if self._stream_rca_out:
            return None     # Restore did not load at the last pass (waiting, not written)
        return self._restore_choice()

    def _tier_stream_off(self, asked=True):
        """Whether Fit to this GPU's step 'Double Stream in place of Double Movie' can be taken on this chain:
        None where it does not apply (`asked`: Double Movie or Double Max is not the model asked for here, or
        Restore's shader is not in the chain: its luma net is what Double Stream takes over); '' where it can;
        otherwise why not, said and never replaced by another step (off means off)."""
        if asked and (self.doubler_asked not in ("clean", "max") or not self._tier_wants.get("restore")):
            return None
        if not doubler.shipped("streamed"):
            return "Double Stream is not in this build"
        if self._tier_stream_lost:
            return f"Double Stream {self._tier_stream_lost}"
        return ""

    def _with_estimates(self, cost, whole=False):
        """cost with the estimates that depend on this chain as it is now, never what the cache held: Double
        Stream's time in Double Movie's place (quality_tiers.stream_estimate) where the step can be taken
        here, else 0; Mitchell's in Downscale's place on the API mpv renders with (mitchell_estimate).
        `whole`: cost is of the whole chain, without steps (the cache's)."""
        cost = cost._replace(mitchell=quality_tiers.mitchell_estimate(cost.downscale, self.render_api()))
        # Denoise's Temporal part where it runs (the step Denoise without Temporal saves it: a reading taken with
        # the step has none, the whole chain has it); not after the Dolby Vision enhancement layer, nor on a GPU
        # with too little video memory, where it does not run
        temporal = (self.denoise_active and self.denoise_temporal.isChecked()
                    and (whole or "denoise_temporal" not in self.tier_steps) and not self.denoise_format.after
                    and not self._denoise_memory_short())
        level = self._denoise_mode().partition("-")[0] if temporal else None
        cost = cost._replace(temporal=quality_tiers.temporal_estimate(cost.denoise, self.render_api(), level)
                             if temporal else 0.0,
                             builtin=quality_tiers.builtin_deband_estimate(cost.deband, self.render_api()))
        if self._tier_stream_off() != "":       # None: the user's own Double Stream, or nothing it could replace
            return cost._replace(stream=0.0)
        # the variant Double Stream would run here (the doubler may not run now: Upscale in its place)
        return cost._replace(stream=quality_tiers.stream_estimate(cost.movie or cost.double, self.render_api(),
                                                                self._doubler_mma()))

    def _tier_say_stream_off(self, steps, drops):
        """Where Double Stream could have taken Double Movie's place but cannot run (_tier_stream_off), and Fit to
        this GPU gives up more than it would have (Upscale in Double's place) or frames drop: the Playback log
        says why, once per file."""
        why = self._tier_stream_off()
        if why and ("double" in steps or drops) and ("stream off", why) not in self._tier_said:
            self._tier_said.add(("stream off", why))
            self._player_note(f"Fit to this GPU: {quality_tiers.STEP_NAMES['stream']} is not a step here: {why}")

    def _tier_stream_lose(self, why):
        """Double Stream, taken by Fit to this GPU in Double Movie's place, cannot run (`why`): the step is undone
        and not taken again for this file, the model asked for doubles again and the readings decide (Upscale in
        Double's place, or frames drop). Said in the Playback log, never silent."""
        self._tier_stream_lost = why
        self._tier_forget_steps({"stream"})
        self._tier_keep_steps(tuple(step for step in self.tier_steps if step != "stream"))
        self._stream_stepped = False
        self._tier_judged = None
        model = picture_status.DOUBLER_NAMES.get(self.doubler_asked or "clean", "Double Movie")
        self._player_note(f"Fit to this GPU: {quality_tiers.STEP_NAMES['stream']} undone (Double Stream {why}); "
                          f"{model} doubles again")

    def _tier_tracked(self):
        """Keep reporting the running stages' frame time even when the preset holds every step.
        Also read a chain for a candidate the ladder allows, and check the picture after a step."""
        if self.compare.isChecked():
            return False
        active = self.active_shaders
        if (self.tier_steps or self._user_doubling() or self.motion_faster_key() is not None
                or self.motion_fit is not None or self._tier_motion_lower() is not None):
            return True
        if ({"rca", "chroma"} & active or self._scaler_expected("double") or self._scaler_expected("downscale")
                or ("dither" in active and self._dither_fit_step() == "dither10")):
            return True
        candidates = self.presets.plan().allowed.intersection((*quality_tiers.CANDIDATES, "denoise_temporal"))
        return any(self._tier_step_runs(step) for step in candidates)

    def _tier_step_runs(self, step):
        """Does this candidate (or Denoise without Temporal) change the running picture?"""
        if step == "bilinear":
            return (self._chroma_scaler() == "spline36"
                    and picture_status.pixel_layout(self._pixelformat())[1] not in (None, "4:4:4"))
        if not all(STAGE_KINDS[stage] in self.active_shaders for stage in quality_tiers.STEP_STAGES[step]):
            return False
        if step == "denoise_temporal":
            return self._denoise_temporal_runs()
        if step == "deband":
            return quality_tiers.builtin_deband_estimate(1, self.render_api()) < 1
        return True

    def _tier_newest(self, asked=None, counted=0.0):
        """How many of each pass's samples were rendered since what mpv renders last changed, at
        the time a vo-passes read was asked: half the frames the video (or a slower display under
        display sync) would have rendered after PASSES_SETTLE_S (quality_tiers.costs). The time
        counts only while frames render: a pause, a minimised or hidden window restart it when
        they end (_tier_rendering_again), and no reading counts meanwhile (_tier_measurable). Half
        keeps older samples out while up to half the frames drop; beyond that some may count.
        `counted`: nor any rendered before that time, when the reader's last reading that counted was
        asked (Fit's _tier_counted_at, your shaders' counted_at), so no frame is in two of its readings.
        0 while the rate is unknown."""
        per_frame = quality_tiers.budget(self.filtered_fps(), self.display_fps, speed=self.playback_speed())
        if not per_frame:
            return 0
        now = time.monotonic() if asked is None else asked
        elapsed = now - self._tier_since - self.PASSES_SETTLE_S
        if counted:
            elapsed = min(elapsed, now - counted)
        return max(0, min(quality_tiers.SAMPLES, int(elapsed * 1000.0 / per_frame * 0.5)))

    def _tier_rendering_again(self):
        """Frames render again (play after a pause, the window shown or restored): the samples since
        the last change are counted from now (what was rendered before may be of the old chain), and the
        redraw list is read afresh (_redraw_forget)."""
        self._tier_since = time.monotonic()
        self._redraw_forget()

    def _tier_waiting(self):
        """Why Auto has not measured this chain yet, for its page ('' when it measures or has)."""
        if not self.gpu_fit_auto() or not self.loaded or self.tier_cost is not None:
            return ""
        if not self._tier_tracked():
            return ""
        if self.frame_budget() is None:
            return "Not measured: the frame rate is not known yet"
        if getattr(self.rca_warmup, "busy", False) or getattr(self.preparation, "busy", False):
            return "Measuring once the background preparation for this GPU is done"
        overlay = getattr(self, "attached_overlay", None)
        if (overlay is not None and getattr(overlay, "mode", "") == "attached"
                and not getattr(overlay, "visible", False)):
            return "Measuring once the picture shows over the page again"
        return ""

    def _tier_measurable(self):
        """The readings are of the chain that will play: frames render (playing, the window shown
        and not minimised), nothing is waiting for its one-time preparation, no shader is being
        written, Compare is off, and neither the background warm-up nor a processed copy renders in a
        second mpv (it shares the GPU)."""
        return not self._tier_held()

    def _tier_held(self):
        """Why Fit to this GPU takes no reading now (_tier_measurable), for the Playback log; '' when it can."""
        if self.compare.isChecked():
            return "Compare on"
        if getattr(getattr(self, "copy_job", None), "busy", False):
            return "a processed copy being written"     # its mpv shares the GPU (local_copy)
        if not self.video_params or self.scale_state is None:
            return "no picture yet"
        if self.paused:
            return "paused"
        hidden = self.testAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide) and not self.isVisible()
        if self.isMinimized() or hidden:      # hidden after a show (one never shown is a routine test's)
            return "the window hidden"
        overlay = getattr(self, "attached_overlay", None)
        if (overlay is not None and getattr(overlay, "mode", "") == "attached"
                and not getattr(overlay, "visible", False)):
            return "the picture hidden"     # over the browser's page, hidden with Win32 ShowWindow (Qt still thinks it shown)
        preparing = self.preparing()
        if preparing:
            return f"{', '.join(preparing)} being prepared for this GPU"
        doubling = self.double_awaited()
        if doubling:
            return doubling
        if self.motion_status == MOTION_WAITING:
            return "Motion's shader being written"      # Motion joins the chain once its shader for this size is written
        if getattr(self.rca_warmup, "busy", False):
            return "the warm-up rendering"
        if getattr(self.preparation, "busy", False):
            return "the preparation for this GPU"
        return ""

    def double_awaited(self):
        """The doubler whose shader is being written, as "<name>'s shader being written" ('' when none). Another
        picture runs meanwhile (Upscale for Double, Double Movie for Double Max), so a reading of the chain waits,
        and so does a copy of it (file_copy_job)."""
        if self.doubler_off == "shader being written":       # the model written: Fit to this GPU's steps taken
            model = picture_status.DOUBLER_NAMES.get(getattr(self, "_doubler_wanted", None), "Double")
            return f"{model}'s shader being written"
        if getattr(self, "_max_up_wait", False):
            return "Double Max's shader being written"      # the step up: Double Movie doubles meanwhile
        return ""

    def _tier_cache_parts(self, chain, props, display=None):
        """What the chain's cost depends on, as the cache key's parts: the GPU and driver, the API
        and decoder, the source format, the output size and signal, mpv's scalers, and every shader
        the chain runs without Fit to this GPU's steps, by file name (the names carry a digest of
        their generator, weights and options). An unknown renderer still identifies live readings by the
        remaining parts. It cannot identify a persistent cache entry."""
        params, scale, api = self.video_params or {}, self.scale_state, self.render_api()
        if not params.get("pixelformat") or scale is None or not api:
            return None
        stepped = {stage: self._tier_wants.get(stage) for stage in ("double", "restore", "chroma", "downscale",
                                                                    "sharpen")}
        unstepped_dither = self._tier_dither
        if unstepped_dither is not None:
            stepped["dither"] = unstepped_dither[0]     # Dither's error diffusion at 10 bits, as without the step
        shaders = []
        for stage in chain.stages:
            if stage in stepped:
                continue
            if stage == "denoise" and self._tier_wants.get("denoise"):
                # Denoise with Temporal, as without Fit's step, in its place: the key of the chain without steps
                shaders.append(f"denoise:{self._tier_wants['denoise']}")
                continue
            shaders += [f"{stage}:{Path(path).name}" for path in chain.paths_of(stage)]
        shaders += [f"{stage}:{name}" for stage, name in stepped.items() if name]
        target = self.target_params or {}
        vulkan = matrix_cores.device() if api == "vulkan" else None
        renderer = None if vulkan is matrix_cores.PENDING else quality_tiers.rendering_adapter(api, vulkan)
        options = {k: str(v) for k, v in props.items() if k not in ("glsl-shaders", "deinterlace")}
        options["deinterlace"] = str(self._sent_deinterlace)     # sent only when it changes
        if unstepped_dither is not None:
            # its mpv options as without the step: libplacebo's dither off, the depth, no temporal blue noise, and
            # the 32-bit stages as that picture sends them (with_output_float32, as _with_dither does)
            opts = options.get("libplacebo-opts", "").split(",")
            options["libplacebo-opts"] = ",".join(o for o in opts if o != dither.TEMPORAL_OPTION)
            options = with_output_float32(options, unstepped_dither[1])
            options.update({"dither": "no", "dither-depth": "10"})
        # At Compare's end the display restores these properties after this picture has been built.
        if display is None:
            display = self.display.properties() if self.display.sent else {}
        display = {k: str(v) for k, v in display.items() if k not in OVERLAY_PROPERTIES}
        source = quality_tiers.power_source()
        if self._tier_power is None:
            self._tier_power = source       # subsequent changes are acknowledged by power_message
        if self._power_notify is None and sys.platform == "win32":
            self._power_notify = quality_tiers.notify_saver(int(self.winId())) or 0     # the energy saver's changes
            if self._power_notify:
                self._power_notify_held.append(self._power_notify)
        power = {"power": source} if source else {}     # on mains power: the key as before
        # Motion's mode, step and form: its options are not in props (glsl-shader-opts), and each step costs its own
        plan = self.motion_runs if self.motion_running else None
        if plan is not None:
            power["motion"] = [plan.level, plan.step.every if plan.step is not None else 0, plan.faster]
        return {**power, "gpu": list(renderer) if renderer else None, "api": api, "hwdec": str(self.hwdec or ""),
                "mpv": quality_tiers.binary(getattr(self.backend, "mpv_path", None)),
                "source": [params.get("w"), params.get("h"), self._pixelformat(), params.get("gamma")],
                "shown": list(scale.shown), "output": [target.get("gamma"), target.get("primaries"), self.output_depth],
                "options": options, "display": display, "shaders": sorted(shaders)}

    def _init_power(self):
        """The power source's messages on a new window (PlayerWindow.__init__): the WM_POWERBROADCAST filter, the
        timer that runs power_message after it, and the energy saver's notification handles to give up."""
        # power_message after the message (Windows sends it, and may inside any wait that pumps messages), once
        # for the copies each top-level window gets
        self._power_timer = QTimer(self)
        self._power_timer.setSingleShot(True)
        self._power_timer.setInterval(0)
        self._power_timer.timeout.connect(self.power_message)
        self._power_filter = power_filter = PowerChangeFilter(self._power_timer.start)
        app = QCoreApplication.instance()
        app.installNativeEventFilter(power_filter)
        self.destroyed.connect(lambda *_: app.removeNativeEventFilter(power_filter))
        notify = self._power_notify_held = []      # its handle, given up with the window (closeEvent or deleted)
        self.destroyed.connect(lambda *_: [quality_tiers.stop_notify(h) for h in notify])

    def power_message(self):
        """A WM_POWERBROADCAST (PowerChangeFilter): where the power source changed (a laptop unplugged or plugged
        in, the energy saver on or off), the playing chain is another one, as at a resize: decided from the
        readings of that source or measured afresh. Steps already taken stay for the file. The source is kept at
        once, so a repeated message (Windows sends one every few percent of the battery) does nothing. A
        live-only chain is measured afresh too. Without a picture the next chain uses the new source. The
        step up is asked at every message and ends at once where it may not stay (_tier_up_off: the battery, the
        energy saver, mains no longer confirmed, which is no other source), with a chain keyed or not and the
        frame's budget known or not: nothing else judges it before the next reading."""
        if self._tier_power is None or self._closing:
            return
        now = quality_tiers.power_source()
        why = self._tier_up_off() if self.tier_up and self.loaded and not self.compare.isChecked() else ""
        if why:
            self._tier_up_end(why)
        reading = self._tier_applied is not None and self.loaded and not self.compare.isChecked()
        if now != self._tier_power:
            self._tier_power = now
            if reading and self.scale_state is not None:
                self._player_note(f"Fit to this GPU: {power_said(now).lower()} now: this chain's costs for it are "
                                  "looked up or measured")
                parts = self._tier_read_chain and self._tier_read_chain[0]
                if not why and (parts is None or parts.get("power", "") != now):
                    self._tier_rescaled()
        if why:
            self.apply_picture()        # Double Movie doubles again; a keyed chain is looked up there

    def _tier_rescaled(self):
        """The shown size and the power source are part of the chain's key: a resize (or a crop, another screen)
        or another power source that sets no new picture is another chain all the same, measured afresh or
        decided from the cache. The chain last sent is keyed at the rates it was built for (_tier_up_rates, kept
        also where a window at no size keyed no case): a change of the speed, the video's rate or the display's
        has queued a picture of its own, which keys the new ones."""
        if self._tier_applied is None or not self.loaded or self.compare.isChecked():
            return
        self._forget_passes(settle=True)
        self._tier_rekey_applied()

    def _tier_display_changed(self, generation=None):
        """Use the settings just sent unless another picture already accounted for them."""
        if self.compare.isChecked() or not self.loaded or self._tier_applied is None or not self.backend.connected:
            return
        previous = self._tier_read_chain
        parts = self._tier_cache_parts(*self._tier_applied, display=self.display.sent)
        if previous is not None and previous[0] != parts:
            if generation is None or generation == self._passes_generation:
                self._forget_passes(settle=True)
            self._tier_rekey_applied(parts)

    def _tier_rekey_applied(self, parts=None):
        chain, props = self._tier_applied
        if self._tier_lookup(chain, props, rates=self._tier_up_rates, parts=parts):
            self.apply_picture()
        else:
            self._track_cost(chain.paths_of("double"))

    def _tier_set_reading(self, read_chain, timing=None, verdict=None, tracked=True):
        """Install the picture and playback settings that own the live verdict and consecutive readings.
        Only the live decision taking a step supplies a verdict for its new picture."""
        context, ahead = None, None
        if tracked and read_chain is not None:
            motion = self.motion_runs if self.motion_running else None
            ahead = self._tier_ahead_passes()      # None when off, empty until the first pass layout
            context = (self.filtered_fps(), self.display_fps, self.playback_speed(), self._display_synced(),
                       ahead is not None,
                       self._motion_asked(), motion.step.rate if motion and motion.step else None)
        same_budget = context == self._tier_read_budget and not (self._tier_fallback_read and ahead)
        if read_chain is not None and read_chain == self._tier_read_chain and same_budget:
            return
        previous = self._tier_read_chain
        # A regular step keeps the frame and refresh times that prompted it until its own first reading.
        adding = (previous is not None and read_chain is not None and same_budget
                  and previous[0] == read_chain[0] and set(previous[1]) < set(read_chain[1])
                  and not set(read_chain[1]).intersection(quality_tiers.CANDIDATES))
        self._tier_step_timing = timing if adding else None
        if not adding:
            self.tier_cost = None
            if previous != read_chain or read_chain is None:
                self._tier_between, self._tier_passes = None, ()
        self._tier_read_chain, self._tier_read_budget = read_chain, context
        self._tier_fallback_read = False
        self.tier_drops, self._tier_denoise_drops = verdict if verdict is not None else (False, None)
        self._tier_misses, self._tier_last, self._tier_fits = 0, None, 0
        self._tier_up_misses, self._tier_up_last = 0, None

    def _tier_resume(self):
        """Resume once for the final mode, plan and budget before judging this processed picture's keys.
        If an undo changed its stages the caller rebuilds before submitting anything to mpv."""
        mode, self._tier_compare_mode = self._tier_compare_mode, None
        before = self.tier_steps, self.motion_fit
        auto = self.gpu_fit_auto()
        if mode != auto:
            self._tier_update_mode()
        plan = self.presets.plan()
        if plan != self._tier_plan_seen:
            self._tier_update_plan(plan)
        rates = self._tier_rate_key()
        if self.loaded and rates != self._tier_rate_budget:
            self._tier_update_budget(rates)
        return before != (self.tier_steps, self.motion_fit)

    def _tier_lookup(self, chain, props, rates=None, parts=None):
        """At each re-apply: the chain's cache key, and with Auto a decision from the costs measured
        before on this GPU (the cache), before a frame is shown. True when that took steps (the
        picture is set again with them). `rates`: the step up's case at those rates (_tier_up_case); None:
        Motion's now. Either is kept (_tier_up_rates), also where no case is keyed."""
        if self._tier_compare_mode is not None and self._tier_resume():
            return True
        if parts is None:
            parts = self._tier_cache_parts(chain, props)
        steps = self._tier_in_effect()
        # A candidate changes the options or shaders in place. Read that picture live, including after a resize.
        candidates = tuple(step for step in steps if step in quality_tiers.CANDIDATES)
        if candidates and ("uncached", candidates) not in self._tier_said:
            self._tier_said.add(("uncached", candidates))
            self._player_note("Fit to this GPU: the costs measured before on this GPU are not used while "
                              f"{', '.join(quality_tiers.STEP_NAMES[s] for s in candidates)} is taken: "
                              "this chain is measured as it plays, and not cached")
        read_chain = (parts, steps, tuple(chain))
        pending, self._tier_decision = self._tier_decision, None
        timing, verdict = pending[1:] if pending is not None and pending[0] == self.tier_steps else (None, None)
        self._tier_set_reading(read_chain, timing, verdict)
        # the chain as it runs with the steps in effect (Double Stream's file in Double Movie's place, Restore's
        # variant beside it): its readings are cached under their own key and decide again (_tier_judge_stepped)
        if candidates or (parts is not None and parts["gpu"] is None):
            parts = None
        key = quality_tiers.key(parts) if parts is not None else None
        if key != self._tier_key:
            self._tier_key, self._tier_parts, self._tier_judged = key, parts, None
        running = [f"{stage}:{Path(path).name}" for stage in chain.stages
                   if stage in ("double", "restore", "chroma", "downscale", "sharpen")
                   for path in chain.paths_of(stage)]
        step_parts = parts
        if parts is not None and "dither10" in steps:
            # The whole chain's options describe error diffusion. The stepped picture has its own precision.
            options = props.get("libplacebo-opts", "").split(",")
            precision = next((o.removeprefix("output_fbos_float32=") for o in options
                              if o.startswith("output_fbos_float32=")), None)
            step_parts = {**parts, "stepped_precision": precision}
        self._tier_step_key = (quality_tiers.stepped_key(step_parts, steps, running)
                               if step_parts is not None and steps else None)
        self._tier_step_rca = "restore" in chain.stages
        self._tier_up_key = quality_tiers.up_key(parts) if parts is not None else None
        self._tier_up_rates = rates if rates is not None else self._tier_up_rates_now()
        self._tier_up_keyed = self._tier_up_case(self._tier_up_rates)   # the chain as built, at its rates (_tier_up_barred)
        if self.tier_up and steps:
            self._tier_up_end("the frame has no room")
            return True
        if self._motion_cache_judge(parts):
            return True     # Motion's form for frames faster than the refreshes, from the cache: set again
        return self._tier_judge()

    def _tier_judge(self):
        """Consult the cache once per chain and rates (both may arrive in any order; the refreshes' pictures
        read while Motion runs are not a new rate). The cached costs are of the whole chain, so the decision is
        made afresh and added to the steps taken."""
        key, budget, rates = self._tier_key, self.frame_budget(), self._tier_rate_key()
        if key is None or budget is None or not self.gpu_fit_auto():
            return False
        if self._tier_judged != (key, rates):
            self._tier_judged = (key, rates)
            self._tier_step_judged = None           # the stepped chain's readings are consulted again too
            healed = self._tier_stream_heal()       # the caller sets the picture again with the step
            if self._tier_judge_cached(key, budget) or healed:
                return True
        return self._tier_judge_stepped(budget, rates) or self._tier_up_judge(budget, rates)

    def _tier_up_off(self, chain=True):
        """Why Fit to this GPU's step up (Double Max in Double Movie's place; design 11.20, "The step up") is not
        taken on this chain, or '' where it may be. Auto only; Double Movie is the model asked for (the policy's
        default) and the preset in effect does not lock Double; nothing is stepped down and no frame drops, Motion
        included (Fit's cap on its pictures a second, Motion's own step down where mpv showed too few refreshes, while
        Motion is on, a lesser form for frames faster than the refreshes, or none: the step up never takes the room
        a step down freed); mpv has not shown too few refreshes with it and Motion on this chain (_tier_up_barred;
        with `chain` False, while the picture is built, left out: the chain it keys is known only at Fit's lookup,
        which judges it before anything is sent, _tier_up_judge);
        the build ships Double Max and this GPU runs it (matrix cores
        the check has not failed; nothing here found Double Max itself failing: _max_up_broken); Windows says the
        PC is on mains power, with the energy saver off (the step costs GPU power; where Windows cannot say, it
        is not taken); Motion's Smooth is not chosen (never beside it; Partial and Remove judder go by the frame's
        budget). Compare holds Fit and shows no step-up reason. The first processed picture checks again."""
        if self.compare.isChecked():
            return ""
        if not self.gpu_fit_auto():
            return "Keep my choices"
        if self.rescale_policy.double != DOUBLER:
            return "Double Movie is not the model asked for"
        if "double" in self.presets.locks():
            return f"Double locked in the preset {self.presets.name()}"
        slowed = self.motion_slow is not None and self._motion_level() != "off"    # kept for Motion's return
        if self._tier_in_effect() or self.tier_drops or self.motion_fit is not None or slowed or self._motion_form_reduced():
            return "the frame has no room"
        if chain and self._tier_up_barred():
            return "mpv showed too few refreshes with Motion on this chain"
        if not doubler.shipped("max"):
            return "Double Max is not in this build"
        if not self._doubler_mma("max"):
            return "Double Max needs matrix cores"
        broken = self._max_up_broken()
        if broken:
            return broken
        source = quality_tiers.power_source()
        if source:
            return power_said(source).lower()
        if not quality_tiers.mains_power():
            return "Windows does not say the PC is on mains power"
        if self._motion_level() == "smooth":
            return "Motion's Smooth is chosen"
        return ""

    def _tier_up_end(self, why):
        """The step up ends for this chain, said in the Playback log: Double Movie doubles again from the next
        pass (the caller sets the picture again, or is that pass), unless a step down puts something in its
        place. The cache may decide it again (a reason that passes: the battery, a faster speed, programs being
        prepared), but not where its own readings ended it or its shader cannot be written (_tier_up_tried). From an
        estimate it is tried again only after a new run of readings that fit."""
        if not self.tier_up:
            return
        self.tier_up, self._tier_up_judged = False, None
        self._player_note(f"Fit to this GPU: {quality_tiers.UP_NAME} undone ({why})")

    def _tier_up_case(self, rates=None):
        """What a verdict of too few refreshes is found in: the chain with the step up, the display's rate and the
        frames a second Motion works from (the video's rate times the speed), the rates in whole numbers; None
        where the chain or the display's rate is not known. Another size or another mode of Motion is another
        chain. The verdict holds for its chain and display rate at its frames a second and more (_tier_up_barred,
        which judges the case as Fit's lookup keyed it: _tier_up_keyed). `rates`: (display rate, frames a second)
        as the chain last sent was keyed at (_tier_rescaled); else Motion's now."""
        key = self._tier_up_key
        if rates is None:
            rates = self._tier_up_rates_now()
        if key is None or rates is None:
            return None
        return (key, *rates)

    def _tier_up_rates_now(self):
        """(display rate, frames a second) Motion works between now, in whole numbers (_tier_up_case); None where
        the display's rate is not known."""
        hz, fps, speed = self._motion_rates()
        return None if hz is None else (int(round(hz)), int(round((fps or 0.0) * speed)))

    def _tier_up_slow(self, why):
        """Motion's too-slow rule (MotionMixin._motion_rate_reply: mpv shows too few refreshes) while Double Max
        doubles: the step up ends in Motion's place, which keeps its pictures a second and its form, and is not
        taken on this chain at this display rate, at these frames a second or more (_tier_up_case), again for a
        week (_tier_up_barred). The costs read had room, so no costs hold the verdict: the cache keeps it under a
        key of its own (quality_tiers.late_key) with its frames a second; where the cache cannot keep it, this
        window does, as long. Frames a second that are no whole number above 0 (quality_tiers.verdict_fps) are no
        verdict: none is kept."""
        case = self._tier_up_case()
        if case is not None and quality_tiers.verdict_fps(case[2]) is not None:
            text = f"too few refreshes at {case[1]} Hz with Double Max and Motion"     # its frames a second: fps
            if not quality_tiers.cache().put(quality_tiers.late_key(*case[:2]), quality_tiers.Costs(0.0), text,
                                             quality_tiers.UP_STEPS, fps=case[2]):
                self._tier_up_late[case] = time.time()
        self._tier_up_end(why)
        self.apply_picture()

    def _tier_up_barred(self):
        """mpv showed too few refreshes with Double Max and Motion on this chain at this display rate within a
        week, at as many frames a second as now or fewer (_tier_up_case: more frames a second cost Double Max
        more, so they would not keep up either), by the cache or, where the cache could not keep it, by this
        window (_tier_up_slow). The case is the chain's at the rates Fit's lookup keyed it at (_tier_up_keyed):
        a new speed or display rate is judged with the picture built for it, so an update that comes between
        the change and that picture (a Fit update from Motion's sync reply, a power message) judges the chain in
        effect at its own rates, never the chain before at the new ones. A chain keyed before the display's rate
        was known has no case: Motion, which every verdict needs, runs only at a known display rate."""
        case = self._tier_up_keyed
        if case is None:
            return False
        now = time.time()
        if any(kept[:2] == case[:2] and kept[2] <= case[2] and 0 <= now - at <= quality_tiers.STEPPED_S
               for kept, at in self._tier_up_late.items()):
            return True
        found = quality_tiers.cache().late_fps(quality_tiers.late_key(*case[:2]), within=quality_tiers.STEPPED_S)
        return found is not None and found <= case[2]

    def _tier_up_open(self):
        """The step up is not decided on this chain yet: the chain with Double Max has no reading on this GPU
        within a week, and either the step up is in effect (or waits for Double Max's shader), or the chain's own
        readings have not said yet whether it is tried (_tier_up_try: SLOW_READINGS that fit; never while
        Double Max's programs are being prepared, nor where Double Movie runs its plain passes: the step up is
        not taken then). A reading of the chain that
        leaves Double Max no room by the estimate, or does not fit itself, has said so (_tier_up_closed): readings
        that alternate around the budget keep nothing open. The first-launch measurement plays its clip on while
        this holds and nothing is being prepared (local_app._calibration_poll), so the first film mostly starts
        with the doubler it keeps; where the clip's readings left the estimate no room, a later reading with room
        still takes the step up (the estimate errs high at the clip's light load)."""
        key = self._tier_up_key
        if key is None or key in self._tier_up_tried:
            return False
        if quality_tiers.cache().get(key, within=quality_tiers.STEPPED_S, renders=self._tier_renders()) is not None:
            return False
        if self.doubler_up or self._max_up_wait:
            return True
        return (key != self._tier_up_closed and self._tier_fits < self.SLOW_READINGS
                and self.doubler_model == "clean" and self.doubler_mma and not self._tier_up_off()
                and not self._doubler_pending("max"))

    def _tier_up_waits(self):
        """Double Max's programs are not prepared for this GPU yet: the step up is not taken (Double Movie goes on
        doubling, never Upscale in its place). They are prepared behind what the picture waits for, so a later
        file finds them."""
        if not self._doubler_pending("max"):
            return False
        job = self._doubler_job("max")
        if self._rca_hold is None and job is not None and self.rca_warmup is not None:
            self.rca_warmup.request(prewarm=(job,), behind=True)
        return True

    def _tier_up_judge(self, budget, rates):
        """The step up by the cache, once per chain and rates, before a frame is shown: the chain with Double Max
        was read on this GPU within quality_tiers.STEPPED_S. Its frame fits `budget` with room: taken. It does
        not: not taken, nor tried from an estimate (_tier_up_try), until that reading is a week old; one in
        effect ends. A step up in effect also ends here where it may no longer be taken (_tier_up_off: the
        battery, Keep my choices, mpv's too few refreshes on the chain this pass keys), and on a chain this
        file's readings ended it on (a resize back to that size).
        Where the entry cannot decide yet, it is asked again at the next reading: a reason of _tier_up_off that
        may pass within the file (a preset's lock), an entry read without Motion's pictures before this file's
        are read, Double Max's programs being prepared. True when the step up changed (the caller sets the
        picture again)."""
        key = self._tier_up_key
        if self.tier_up:
            why = self._tier_up_off()
            if not why and key in self._tier_up_tried:
                why = "this file's readings left no room on this chain"
            if why:
                self._tier_up_end(why)
                return True
        if key is None or self._tier_up_judged == (key, rates):
            return False
        self._tier_up_judged = (key, rates)
        cost = quality_tiers.cache().get(key, within=quality_tiers.STEPPED_S, renders=self._tier_renders())
        if cost is None:
            return False        # not read: the chain's own readings may try it (_tier_up_try)
        if self._tier_between is None and self._tier_motion_rate((1.0, 1.0)) is not None:
            if cost.between <= 0:
                # Motion's rule needs the refreshes' pictures: asked again once this file's readings have them
                self._tier_up_judged = None
                return False
            budget = self.frame_budget((cost.between, cost.arrival), self._cached_passes(cost))
        elif self._cached_passes(cost) is not None:
            budget = self.frame_budget((cost.between, cost.arrival) if cost.between > 0 else None,
                                       self._cached_passes(cost))
        cost, budget = self._judged_frame(cost, budget)
        fits = quality_tiers.room(cost.frame, budget)
        if self.audio_clock_pending():
            audio, limit = self._audio_clock_frame(cost)
            if audio is None or fits != quality_tiers.room(audio.frame, limit):
                return False
        if self.tier_up:
            if fits:
                return False
            self._tier_up_end(f"measured before on this GPU: whole frame {cost.frame:.1f} ms leaves no room in "
                              f"{budget:.1f} ms")
            return True
        if not fits or key in self._tier_up_tried:
            return False
        if self._tier_up_off():
            self._tier_up_judged = None     # the reason may pass within the file: asked again at the next reading
            return False
        if self._tier_up_waits():
            self._tier_up_judged = None     # Double Max's programs are being prepared: asked again at the next reading
            return False
        self.tier_up, self._tier_up_cached = True, True
        self._player_note(f"Fit to this GPU: {quality_tiers.UP_NAME} (measured before on this GPU: whole frame "
                          f"{cost.frame:.1f} ms of {budget:.1f} ms)")
        return True

    def _tier_up_try(self, cost, budget):
        """A reading of the chain that fits, with Double Movie doubling and nothing stepped down, where the chain
        with Double Max was not read on this GPU within a week (else the cache decided: _tier_up_judge): where
        Double Max's time estimated from Double Movie's (quality_tiers.up_frame) leaves room, the step up is
        taken, and its own readings decide (_tier_up_measured). After SLOW_READINGS readings in a row that fit; at
        the normal speed, or at any speed while Motion's form for frames faster than the refreshes runs (as the
        readings that are cached: _tier_store); only where Double Movie runs on matrix cores (MAX_SHARE is of the
        two models' matrix passes: Double Movie's plain passes, where the check found its matrix ones slower, say
        nothing of Double Max's time); and not again in a file whose readings ended it. True when the picture
        was set again."""
        key = self._tier_up_key
        if self._tier_fits < self.SLOW_READINGS:     # one reading decides nothing
            return False
        if (key is None or key in self._tier_up_tried or self.tier_up or not self.doubler_mma
                or self._tier_up_off()
                or (abs(self.playback_speed() - 1.0) > 1e-6 and self.motion_faster_key() is None)):
            return False
        if quality_tiers.cache().get(key, within=quality_tiers.STEPPED_S, renders=self._tier_renders()) is not None:
            return False
        frame = quality_tiers.up_frame(cost)
        if not quality_tiers.room(frame, budget) or self._tier_up_waits():
            return False
        self.tier_up, self._tier_up_cached = True, False
        self._player_note(f"Fit to this GPU: {quality_tiers.UP_NAME} ({frame:.1f} ms expected of {budget:.1f} ms, "
                          f"from Double Movie's measured {cost.double:.1f} ms: measuring)")
        self.apply_picture()
        return True

    def _tier_up_measured(self, cost, budget):
        """A reading of the chain with the step up in effect: written to the cache under its own key (never the
        chain's, which is the chain with Double Movie) and never judged by the rules that step down. SLOW_READINGS
        readings in a row that leave no room (the better of the two decides) end the step up for this file: Double
        Movie doubles again, before any step down is considered. A reading in which Double did not run (the
        picture shown 1:1 in a window, Double Max loaded and nothing doubled) does not come here: it is the
        chain's own, kept under the chain's key and judged by the rules that step down. True when the picture was
        set again."""
        self._tier_misses, self._tier_last = 0, None
        if quality_tiers.room(cost.frame, budget):
            self._tier_up_misses, self._tier_up_last = 0, None
            self._tier_up_store(cost)
            return False
        current = (cost, budget)
        pair, budget = quality_tiers.better(self._tier_up_last, current, 1 + quality_tiers.NOISE)
        self._tier_up_last = current
        self._tier_up_misses += 1
        if self._tier_up_misses < self.SLOW_READINGS:
            return False
        self._tier_up_store(pair, again=True)
        if self._tier_up_key is not None:
            self._tier_up_tried.add(self._tier_up_key)
        when = self._tier_timing(pair.frame, budget, (pair.between, pair.arrival),
                                    pair.output_budgeted if pair.frame_with_output else None)
        self._tier_up_end(f"measured: whole frame {when} leaves no room")
        self.apply_picture()
        return True

    def _tier_up_store(self, cost, again=False):
        """Write the costs of the chain with the step up to the cache under its own key: once per chain and file,
        and `again` for the readings that ended it. As the chain's own (_tier_store), not at another speed."""
        key = self._tier_up_key
        if key is None or (("stored", key) in self._tier_said and not again):
            return
        if abs(self.playback_speed() - 1.0) > 1e-6 and self.motion_faster_key() is None:
            return
        if not self._tier_charged_now(cost):
            return
        self._tier_said.add(("stored", key))
        quality_tiers.cache().put(key, cost._replace(luma_back=0.0, movie=0.0, stream=0.0, mitchell=0.0,
                                                     temporal=0.0, builtin=0.0),
                                  f"{self._tier_what()} · {quality_tiers.UP_NAME}", quality_tiers.UP_STEPS,
                                  play=self._tier_play)

    def _tier_what(self):
        """The chain in words, for its cache entry's `what` (a reader of the file, not the player, reads it)."""
        parts = self._tier_parts or {}
        return (f"{parts.get('api')} · {'×'.join(map(str, parts.get('source', [])[:2]))} → "
                f"{'×'.join(map(str, parts.get('shown', [])))} · {len(parts.get('shaders', []))} shaders")

    def _audio_clock_frame(self, cost):
        """This cached reading on the audio clock, which charges one render and gives the frame its time."""
        if abs(cost.renders - 1) > quality_tiers.RENDERS_SAME:
            return None, None
        frame = cost._replace(frame=cost.frame_with_output or cost.frame, output_budgeted=False)
        budget = quality_tiers.budget(self.filtered_fps(), self.display_fps, speed=self.playback_speed())
        return frame, budget

    def _tier_cached_decide(self, cost, budget, key, whole=False):
        """While the sound output negotiates, take only the steps both clocks would choose."""
        decision, parents = self._tier_decide(cost, budget, whole=whole)
        if not decision.steps or not self.audio_clock_pending():
            return decision, parents
        audio, limit = self._audio_clock_frame(cost)
        if not limit:
            return None, {}
        frame = quality_tiers.predict(audio, self.tier_steps, self.scale_state) if whole else audio.frame
        if quality_tiers.near(audio._replace(frame=frame), limit) and (whole or not quality_tiers.cache().confirmed(key)):
            return None, {}
        other, _ = self._tier_decide(audio, limit, whole=whole, audio_clock=True)
        shared = tuple(step for step in decision.steps if step in other.steps)
        if shared == decision.steps:
            return decision, parents
        if not shared:
            return None, {}
        stages, output = self._tier_projection(cost)
        steps = self.tier_steps + shared if whole else shared
        frame = quality_tiers.predict(stages, steps, self.scale_state, output)
        return quality_tiers.Decision(shared, frame <= budget, frame), {s: p for s, p in parents.items() if s in shared}

    def _tier_judge_stepped(self, budget, rates):
        """The chain as it runs with the steps in effect was measured before on this GPU (within
        quality_tiers.STEPPED_S): its readings decide the next steps now, as they did when it was read, before a
        frame of it is shown (a Double Stream too slow here goes straight on to Upscale). Within 20 % over the
        budget it decides only once confirmed (quality_tiers.CONFIRM_PLAYS separate plays stored it over the
        budget); until then it runs and is measured again. True when that took steps."""
        key = self._tier_step_key
        if key is None or self._tier_step_judged == (key, rates):
            return False
        self._tier_step_judged = (key, rates)
        cost = quality_tiers.cache().get(key, within=quality_tiers.STEPPED_S, renders=self._tier_renders())
        if cost is None:
            return False
        steps = self._tier_in_effect()
        names = ", ".join(quality_tiers.STEP_NAMES[s] for s in steps)
        motion = self._tier_motion_rate((1.0, 1.0)) is not None
        if motion and cost.between <= 0:
            if ("no pictures", key) not in self._tier_said:
                self._tier_said.add(("no pictures", key))
                self._player_note(f"Fit to this GPU: measuring again (the costs measured before on this GPU "
                                  f"with {names} have no time for Motion's pictures)")
            return False
        between = (cost.between, cost.arrival)
        if motion or self._tier_ahead_passes() is not None:
            budget = self.frame_budget(between if motion or cost.between > 0 else None, cost.passes)
        cost, budget = self._judged_frame(cost, budget)
        near = quality_tiers.near(cost, budget)
        if near and not quality_tiers.cache().confirmed(key):
            if ("near", key) not in self._tier_said:
                self._tier_said.add(("near", key))
                self._player_note(f"Fit to this GPU: measuring again (the frame measured before on this GPU with "
                                  f"{names}, {cost.frame:.1f} ms, is within {quality_tiers.NOISE:.0%} of "
                                  f"{budget:.1f} ms, and not yet over it in {quality_tiers.CONFIRM_PLAYS} plays)")
            return False
        cost = self._reading_estimates(cost, self._tier_step_rca)     # of the chain as it is now, never the cache's
        decision, parents = self._tier_cached_decide(cost, budget, key)
        if decision is None:
            return False
        measured = f"measured before on this GPU with {names}"
        if (decision.steps or not decision.fits) and self._tier_motion_down(cost.frame, budget, measured, between):
            return True
        self._tier_say_stream_off(decision.steps, not decision.fits)
        if not decision.steps or quality_tiers.ordered(self.tier_steps + decision.steps) == self.tier_steps:
            return False
        cause = self._tier_cause(cost, budget, decision)
        self._tier_take(decision.steps, budget, cost.frame, cached=True, cause=cause, parents=parents, reading=cost)
        self._player_note(f"Fit to this GPU: {', '.join(quality_tiers.STEP_NAMES[s] for s in decision.steps)} "
                          f"(measured before on this GPU with {names}"
                          f"{f', over the budget in {quality_tiers.CONFIRM_PLAYS} plays' if near else ''}: "
                          f"whole frame {cost.frame:.1f} ms, {decision.frame:.1f} ms expected, of {budget:.1f} ms)")
        return True

    def _cached_passes(self, cost):
        """The new frame's passes from a reading measured before (the cache), while this file's are not read yet
        and the frame is rendered ahead; else None (frame_budget takes this file's). An entry from before they
        were kept has none: the budget without the frame ahead."""
        if self._tier_passes or self._tier_ahead_passes() is None or not cost.passes:
            return None
        return cost.passes

    def _tier_judge_cached(self, key, budget):
        cache = quality_tiers.cache()
        cost = cache.get(key, renders=self._tier_renders())
        motion_rule = self._tier_between is None and self._tier_motion_rate((1.0, 1.0)) is not None
        if cost is not None and motion_rule and cost.between > 0:
            # not read yet in this file (also while Motion waits for its shader): the new frame's budget with
            # the refreshes' pictures measured before
            budget = self.frame_budget((cost.between, cost.arrival), self._cached_passes(cost))
        elif cost is not None and self._cached_passes(cost) is not None:
            budget = self.frame_budget((cost.between, cost.arrival) if cost.between > 0 else None,
                                       self._cached_passes(cost))
        if cache.invalidated and "invalidated" not in self._tier_said:
            self._tier_said.add("invalidated")
            self._player_note("Fit to this GPU: the GPU or its driver changed since the last measurements; "
                              "measuring again")
        if cost is None:
            return False
        if motion_rule and cost.between <= 0:
            # Motion's rule judges the new frame with the refreshes' pictures, and this entry has none (mpv's
            # timers did not answer): it does not decide, the chain is measured again (and written with them)
            if ("no pictures", key) not in self._tier_said:
                self._tier_said.add(("no pictures", key))
                self._player_note("Fit to this GPU: measuring again (the costs measured before on this GPU "
                                  "have no time for Motion's pictures)")
            return False
        # the estimates are of the chain as it is now, never the cache's (a share measured again applies at
        # once): the chain as cached is the one asked for, without steps
        cost, budget = self._judged_frame(cost, budget)
        restored = self.doubler_asked == "streamed" and bool(self._tier_wants.get("restore"))
        cost = cost._replace(
            movie=quality_tiers.movie_estimate(cost.double) if self.doubler_asked == "max" else 0.0,
            luma_back=quality_tiers.restore_luma_estimate(cost.double) if restored else 0.0)
        cost = self._with_estimates(cost, whole=True)   # whether Double Stream can step in is of this chain now
        stages, output = self._tier_projection(cost)
        frame = quality_tiers.predict(stages, self.tier_steps, self.scale_state, output)
        if quality_tiers.near(cost._replace(frame=frame), budget):
            if ("near", key) not in self._tier_said:
                self._tier_said.add(("near", key))
                self._player_note(f"Fit to this GPU: measuring again (the frame measured before on this GPU, "
                                  f"{cost.frame:.1f} ms, is within {quality_tiers.NOISE:.0%} of {budget:.1f} ms)")
            return False
        decision, parents = self._tier_cached_decide(cost, budget, key, whole=True)
        if decision is None:
            return False
        if (decision.steps or not decision.fits) and self._tier_motion_down(frame, budget, "measured before on this GPU"):
            return True
        self._tier_say_stream_off(decision.steps, not decision.fits)
        if not decision.steps:
            return False
        steps = quality_tiers.ordered(self.tier_steps + decision.steps)
        if steps == self.tier_steps:
            return False
        cause = self._tier_cause(cost, budget, decision, whole=True)
        self._tier_take(decision.steps, budget, frame, cached=True, cause=cause, parents=parents, reading=cost, whole=True)
        self._player_note(f"Fit to this GPU: {', '.join(quality_tiers.STEP_NAMES[s] for s in decision.steps)} "
                          f"(measured before on this GPU: whole frame {cost.frame:.1f} ms, "
                          f"{decision.frame:.1f} ms expected, of {budget:.1f} ms)")
        return True

    def _tier_reading(self, cost):
        """One reading of the chain's GPU time (design 11.20). After SLOW_READINGS readings in a row
        that do not fit the frame budget, Auto takes the steps of the first ranked combination
        (quality_tiers.decide) that holds those taken and makes the better of the two fit, says it and
        sets the picture again. Steps only add up within a file. When none fits, nothing is given
        up and the rows say frames drop. Keep my choices only says that frames drop. A reading of the
        whole chain (no step taken) is written to the cache. True when the picture was set again."""
        if cost is None or not self._tier_measurable():
            return False
        if cost.between > 0:
            self._tier_between = (cost.between, cost.arrival)
        elif not self.motion_running:
            self._tier_between = None
        if cost.passes:
            known, self._tier_passes = bool(self._tier_passes), cost.passes
            if not known and self._tier_rate_budget is not None and self._tier_rate_key() != self._tier_rate_budget:
                # rendered ahead: the budget by its passes is known only now (steps taken for the budget without
                # it may be undone; the readings start again)
                self._tier_rate_changed()
                self._tier_outcome("as the frame budget changed")
                return False
        if self._tier_ahead_timer.isActive() and self._tier_rate_key() != self._tier_rate_budget:
            # the frame ahead turned on or off a moment ago: judged once the change holds (_tier_ahead_line)
            self._tier_outcome("as the frame budget changed")
            return False
        self._tier_set_reading(self._tier_read_chain)
        budget = self.frame_budget()
        if budget is None:
            self._tier_outcome("with no frame budget yet")
            return False
        if self._tier_stream_heal():
            # this reading is of Double Movie in Double Stream's place: the step is in effect now
            self.apply_picture()
            if self._stream_stepped:
                self._tier_outcome("as Double Stream's step took effect")
                return True
        if self._tier_judge():          # the budget or the chain became known only now
            self.apply_picture()
            self._tier_outcome("decided by earlier measurements")
            return True
        if self.audio_clock_pending():
            self._tier_outcome("while waiting for the sound output")
            return False
        fresh = (self.filtered_fps() or 0) * self.playback_speed()       # new frames a second: the renders read
        if self._render_stalled(min(fresh, self.display_fps or fresh)):
            self._tier_outcome("while a shader held the render")
            return False                # a shader compile held the render: the reading takes the wait in
        cost, budget = self._judged_frame(cost, budget)
        self.tier_cost, self._tier_step_timing = cost, None
        self._tier_fallback_read = self._tier_ahead_passes() == ()
        self._tier_outcome("within the frame budget" if cost.frame <= budget else "over the frame budget")
        if self.doubler_up and cost.double:
            return self._tier_up_measured(cost, budget)     # the chain with Double Max: its own rule and entry
        if not quality_tiers.room(quality_tiers.up_frame(cost), budget):
            self._tier_up_closed = self._tier_up_key        # no room for Double Max by this reading (_tier_up_open)
        # the whole chain's readings, or the chain's as it runs with the steps in effect (its own key)
        if cost.frame <= budget:
            self._tier_misses, self._tier_last = 0, None
            self._tier_fits += 1
            self._tier_store(cost)
            if self._tier_fits >= self.SLOW_READINGS:       # frames drop until two readings in a row fit
                self._tier_set_drops(False)
            return self._tier_up_try(cost, budget)
        self._tier_fits = 0
        current = (cost, budget)
        pair, budget = quality_tiers.better(self._tier_last, current)
        self._tier_last = current
        self._tier_misses += 1
        if self._tier_misses < self.SLOW_READINGS:
            return False
        if self._tier_motion_down(pair.frame, budget, "measured", (pair.between, pair.arrival)):
            self._tier_store(pair, again=True)
            self.apply_picture()
            return True
        decision, parents = self._tier_decide(pair, budget)
        drops = not self.gpu_fit_auto() or not decision.fits
        if self.gpu_fit_auto():
            self._tier_say_stream_off(decision.steps, not decision.fits)
        cause = self._tier_cause(pair, budget, decision)
        if drops:
            # without Denoise: the steps in effect (or what they would have been), and what the frame would need
            earlier = self._tier_denoise.get(self.tier_steps)
            self._tier_denoise_drops = cause and cause._replace(steps=quality_tiers.ordered(
                (earlier.steps if earlier is not None else self.tier_steps) + cause.steps))
        self._tier_set_drops(drops, pair, budget)
        if self._tier_misses == self.SLOW_READINGS:
            self._tier_store(pair, again=True)     # what the decision was made on: the better of two
        if drops and not (self.gpu_fit_auto() and decision.steps):
            return False        # (the ladder's 'most': every step that saves is taken, frames still drop)
        self._tier_take(decision.steps, budget, pair.frame, cached=False, cause=None if drops else cause,
                        parents=parents, reading=pair)
        when = self._tier_timing(pair.frame, budget, (pair.between, pair.arrival),
                                    pair.output_budgeted if pair.frame_with_output else None)
        self._player_note(f"Fit to this GPU: {', '.join(quality_tiers.STEP_NAMES[s] for s in decision.steps)} "
                          f"(measured: whole frame {when}; {decision.frame:.1f} ms expected)")
        if "double" in decision.steps:
            self._player_note(f"Double too slow on this GPU ({pair.double:.1f} ms per frame, whole frame {when}): "
                             "Upscale enlarges for this file")
        elif "stream" in decision.steps:
            model = picture_status.DOUBLER_NAMES[self.doubler_asked] if "max" not in decision.steps else "Double Max"
            self._player_note(f"{model} too slow on this GPU ({pair.double:.1f} ms per frame, whole frame {when}): "
                             "Double Stream doubles and restores luma for this file")
        elif "max" in decision.steps:
            self._player_note(f"Double Max too slow on this GPU ({pair.double:.1f} ms per frame, whole frame {when}): "
                             "Double Movie doubles for this file")
        if "downscale" in decision.steps:
            self._player_note(f"Downscale too slow on this GPU ({pair.downscale:.2f} ms per frame, whole frame "
                             f"{when}): Mitchell shrinks for this file")
        for step in decision.steps:
            if step in quality_tiers.CANDIDATES:
                self._player_note(f"Fit to this GPU's candidate step for this file (whole frame {when}): "
                                 f"{quality_tiers.STEP_NAMES[step]}")
        self.apply_picture()
        return True

    def _tier_outcome(self, what):
        """What became of a reading of the chain taken while Fit to this GPU could measure (_tier_measurable), counted
        for this file: the calibration's Playback log line says them (LocalPlayerWindow.end_calibration)."""
        self._tier_outcomes[what] = self._tier_outcomes.get(what, 0) + 1

    def _tier_set_drops(self, drops, cost=None, budget=None):
        if not drops:
            self._tier_denoise_drops = None
        if drops == self.tier_drops:
            if drops:
                self._tier_denoise_said(budget)       # a cause found while frames drop already (once per file)
            return
        self.tier_drops = drops
        if drops and "drops" not in self._tier_said:
            self._tier_said.add("drops")
            when = self._tier_timing(cost.frame, budget, (cost.between, cost.arrival),
                                    cost.output_budgeted if cost.frame_with_output else None)
            if not self.gpu_fit_auto():
                self._player_note(f"Frames drop ({when}): Fit to this GPU keeps your choices")
            elif cost.double and (held := self.presets.held("double")):
                self._player_note(f"Frames drop with Double ({when}): {held}")
            elif cost.double:
                self._player_note(f"Frames drop with Double ({when}), and would without it too "
                                 "(Upscale estimated from measured costs): Double stays")
            elif self.presets.ladder().nothing == "most":
                self._player_note(f"Frames drop ({when}) even with every step the step-down ladder allows")
            else:
                self._player_note(f"Frames drop ({when}): no lighter step makes the frame fit, so nothing is given up")
        if drops:
            self._tier_denoise_said(budget)       # after the line it explains
        self._update_stats()

    def _tier_store(self, cost, again=False):
        """Write the chain's measured costs to the cache: once per chain and file, and `again` for the
        readings a decision was made on. The whole chain's under its key; with steps in effect, the
        chain's as it runs with them under its own (_tier_step_key)."""
        steps = self._tier_in_effect()
        key = self._tier_step_key if steps else self._tier_key
        if key is None or (("stored", key) in self._tier_said and not again):
            return
        if abs(self.playback_speed() - 1.0) > 1e-6 and self.motion_faster_key() is None:
            # per-frame costs at another speed are of another load (the GPU clocks to it): this file
            # decides with them, later files do not (design 11.20). Motion's form for frames faster than the
            # refreshes renders one frame a refresh at any speed: its readings are kept
            return
        if not self._tier_charged_now(cost):
            return
        self._tier_said.add(("stored", key))
        what = self._tier_what()
        if steps:
            what += f" · {', '.join(quality_tiers.STEP_NAMES[s] for s in steps)}"
        # the estimates are of the chain as it is now (_with_estimates), never written
        quality_tiers.cache().put(key, cost._replace(luma_back=0.0, movie=0.0, stream=0.0, mitchell=0.0,
                                                     temporal=0.0, builtin=0.0), what, steps,
                                  over=again, play=self._tier_play)

    def _gpu_fit_value(self):
        """The Fit to this GPU row: 'Auto', 'Auto · 1 step down', 'Keep my choices · frames drop'."""
        if self.compare.isChecked():
            return f"{self.gpu_fit.currentText()} · held while Compare original is on"
        measuring = (self.gpu_fit_auto() and self.loaded and self.tier_cost is None and not self._tier_waiting()
                     and self._tier_tracked())
        return quality_tiers.value(self.gpu_fit_auto(), self._tier_in_effect(), self.tier_drops, measuring,
                                   up=self.doubler_up)

    def gpu_fit_line(self):
        """What Fit to this GPU did for this video (its page, the I overlay, the tooltip)."""
        if not self.video_params or self.compare.isChecked():
            return ""
        waiting = self._tier_waiting()
        steps = self._tier_in_effect()
        if waiting and not steps and not self.doubler_up:
            return waiting
        measuring = (self.gpu_fit_auto() and self.loaded and self.tier_cost is None and not waiting
                     and self._tier_tracked())
        waits = self.doubler_off in ("being prepared for this GPU (one time)", "shader being written")
        preparing = (("stream",) if self._stream_stepped else ("max",) if "max" in self.tier_steps else ()) if waits else ()
        off = self._tier_stream_off() if "double" in steps or self.tier_drops else ''
        cost, budget = self._tier_step_timing or (self.tier_cost, self.frame_budget())
        if cost is not None and self._tier_step_timing is None:
            cost, budget = self._judged_frame(cost, budget)
        between = (cost.between, cost.arrival) if cost and cost.between else self._tier_between
        motion = (between[0], self.display_fps) if self._tier_motion_rate(between) else None
        line = quality_tiers.line(self.gpu_fit_auto(), steps, self.tier_drops, cost,
                                  budget, self.frame_rate(),
                                  self._tier_up_cached if self.doubler_up else self.tier_cached, measuring, preparing,
                                  stream_off=off or '', motion=motion, denoise=self._tier_denoise_cause(),
                                  up=self.doubler_up, ahead=bool(cost and cost.output_budgeted))
        # Fit to this GPU never steps a shader of the user's: it says their share of the frame
        mine = self.your_shaders.cost_ms if self.your_shaders.running() else None
        return f"{line} · your shaders {mine:.1f} ms of it" if line and mine else line
