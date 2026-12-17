# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The display and the HDR output (design section 8): the output target, its setup and status,
screen and display-mode changes."""
from ctypes import wintypes
from dataclasses import replace
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QTimer

from . import shader_warmup
from . import sharpen as sharpener
from . import display_mode, local_hdr, local_sdr
from .display_integration import DisplayIntegration
from .display_output import OUTPUT_MODES, output_modes
from .local_tone import curve_in_use, tone_summary

# Reads the refresh rate of the window's monitor (follow_display_rate; read-only). Tests replace it
# (conftest: the rate reads as unknown) unless they give one of their own.
RATES = display_mode.ModeApi() if sys.platform == 'win32' else None


class DisplayChangeFilter(QAbstractNativeEventFilter):
    """Calls `changed` for each WM_DISPLAYCHANGE the application receives (Windows broadcasts
    it to every top-level window, shown or not, when a display's mode changes; Microsoft's HDR
    samples follow an HDR toggle through it too, not measured here: tests change no display)."""
    WM_DISPLAYCHANGE = 0x007E

    def __init__(self, changed):
        super().__init__()
        self.changed = changed

    def nativeEventFilter(self, event_type, message):
        # `message` is a VoidPtr, which tests false whatever its address: compare the address.
        if bytes(event_type) == b"windows_generic_MSG" and int(message):
            if wintypes.MSG.from_address(int(message)).message == self.WM_DISPLAYCHANGE:
                self.changed()
        return False, 0


class DisplayMixin:
    """The display and the HDR output. A part of PlayerWindow (app.py)."""

    # The Page Back of the Input and Output range pages ('display': on HDR output; the Local Player has them on
    # Video).
    RANGES_PARENT = "display"

    def _target_changed(self, params, replay=False):
        """The output target is compiled into RCA's programs: a held Auto artifact
        removal may find them cached for it. (A target mpv reports was already
        rendered, RCA included, so a change the player did not announce through
        rca_job_changing never drops RCA here: its programs exist by now.)
        `replay`: the stored target sent again for a new renderer (_gpu_context_changed),
        no report of mpv's: Room's record is not told (DisplayIntegration.room_reported)."""
        before, self.target_params = self.target_params, params
        with self.display.collect_fit_changes():
            if self._target_key(before) != self._target_key(params):
                self.display.fit_changed()
            self._follow_target(before, params, replay)

    def _follow_target(self, before, params, replay):
        self._display_target(params, replay)
        motion_changes = self._motion_target_matters(before, params) and not self.compare.isChecked()
        if sharpener.limited_output(before) != sharpener.limited_output(params) and self.sharpen.isChecked() \
                and not self.compare.isChecked():
            self.apply_picture()        # Sharpen's stage follows the output's range (_frame_stage)
        elif not self._output_follows(motion_changes) and motion_changes:
            self.apply_picture()        # the frames faster than the refreshes follow the output's colours
        self._room_follows()            # Room is made for the output's signal and its peak
        if self.rca_warmup is None:
            return
        self.rca_warmup.target = shader_warmup.target(params, self.render_api())
        job = self._deband_auto_job()
        if job and self._deband_wait and not self.compare.isChecked() and self.rca_warmup.ready(job):
            self.apply_picture()        # Auto Deband waited, and its programs are cached for this target
        job = self._denoise_job()
        if job and self._denoise_wait and not self.compare.isChecked() and self.rca_warmup.ready(job):
            self.apply_picture()        # Denoise waited, and its programs are cached for this target
        if self._rca_hold is not None:
            if self.rca_warmup.target == shader_warmup.target(self._rca_hold[0], self.render_api()):
                return
            self._release_rca(self._rca_hold)
            return
        job = self._rca_job()
        if job and "rca" not in self.active_shaders and self._rca_auto_on() and self.rca_warmup.ready(job):
            self.apply_picture()
            return
        if self._doubler_chosen() and "double" not in self.active_shaders and self.doubler_off.startswith("being"):
            job = self._doubler_wanted_job()
            if job and self.rca_warmup.ready(job):
                self.apply_picture()

    def output_trc(self):
        """The output's transfer the stages on the picture as shown are made for, from its one owner
        (DisplayIntegration.output_signal): 'sdr', 'pq', 'hlg', 'linear', or None while it is not known."""
        signal = self.display.output_signal()
        return signal[0] if signal else None

    def stage_trc(self):
        """The output's signal as Sharpen's and Motion's units take it (sharpen.transfer's values): None for a
        linear-light output. While it is not known their units stay SDR's: a frame's units on another output change
        the amount of sharpening, not the picture's light, so they do not wait as the levels do."""
        trc = self.output_trc()
        return None if trc == "linear" else trc or "sdr"

    def _output_follows(self, also=False):
        """The output's signal may have changed (mpv's report, the plan sent to mpv): the stages made for it follow
        (Sharpen's units, Motion's, the levels' form), the picture made again where one of them runs, or `also`; the
        levels' options follow its primaries. As Room's (_room_follows): a closing window sets no picture, and while
        the next file is being opened the outgoing video keeps its own (start-file makes the next one's). Whether the
        picture was made again."""
        if self._closing or self.display.leaving():
            return False
        if (self.stage_trc(), self.output_trc()) != self.output_built and (also or (
                (self.sharpen.isChecked() or self.levels_changed()) and not self.compare.isChecked())):
            self.apply_picture()
            return True
        self._levels_follow()
        return False

    def _display_target(self, target, replay=False):
        """video-target-params (observed; mpv reports it per rendered frame) is also the
        output status: a switch settles once the swapchain has changed."""
        if not replay:
            self.display.room_reported(target)
        if target != self.display.target:
            old = self.display.target
            self.display.target_seen(target)
            if (isinstance(target, dict) and isinstance(old, dict)
                    and target.get("gamma") != old.get("gamma")):
                # The output's transfer changed mid-video (SDR <-> PQ): when no switch of ours
                # did it, Windows HDR was toggled. maybe_reprobe reads the monitor again (at most
                # every PROBE_INTERVAL) and changes nothing when what Windows reports is the same.
                # With Auto, mpv's output turning PQ or back by itself means its swapchain follows Windows
                # HDR (follows: SDR is among any surface's formats, and an output that turns PQ has shown
                # that its surface offers HDR10, target_seen above), so Windows already reports it: read
                # now, the new target and settings with it (a re-probe within PROBE_INTERVAL of the last
                # waited for the next: 1.1-1.8 s later; on Vulkan HDR off was read 1.53 s later).
                if self.display.setup.mode == "auto":
                    self.display.reprobe()
                else:
                    self.display.maybe_reprobe()
            if target is not None and self._target_key(target) != self._target_key(self.display.target):
                # Windows HDR toggled, another monitor, Auto switching the output: the tone
                # and gamut steps read before are the old output's. Only the fields they
                # (and the scaling) depend on count: per-scene metadata a dynamic output
                # passes through would otherwise drop them at every scene cut.
                self._forget_passes(settle=True)
            self.display.target = target
            self.display_changed()

    TARGET_KEYS = ("gamma", "primaries", "max-luma", "min-luma", "colorlevels", "w", "h", "dw", "dh")

    @classmethod
    def _target_key(cls, target):
        return tuple((target or {}).get(key) for key in cls.TARGET_KEYS) if isinstance(target, dict) else None

    def _forget_target(self):
        """A file starts or closes: its output target no longer applies, so the
        menus say 'Auto · …' until mpv reports the next one. Only the display
        status forgets it: target_params (RCA's compiled target) and
        rca_job_changing are untouched, so RCA is never held off by this."""
        if self.display.target is not None:
            self.display.target = None
            self.display_changed()

    def target_settled(self):
        """End of an output switch: re-render the status (the switching state ends).
        Paused, mpv redraws for the new output but reports no frames, so the
        observed target would stay stale: read it once. Nothing runs once the window closes, so a
        timer still pending from a switch just before the close cannot turn Windows HDR on (local_hdr)."""
        if self._closing:
            return
        self.display_changed()
        if self.loaded and self.paused:
            self.query("video-target-params",
                       lambda target: self._target_changed(target) if target and self.paused else None)

    def _room_target_read(self, was_hdr=False):
        """The open video's frames turned HDR (`was_hdr` False: video-params, a Dolby Vision base layer's
        transfer), a setting changed (the Dolby Vision metadata turned on) or playback paused (called without
        it). mpv does not order its reports: its target for the first HDR frame may have come before, when no HDR
        frame was decoded, and Room kept none (DisplayIntegration.room_reported). Playing, the next frame's report
        follows; paused, none may: where Room keeps no target of this file's, the target is read, at each such
        call until an answer keeps one (calls before the first answer each ask; every answer is mpv's target
        then, also where the video plays on meanwhile, and none counts once the next file has started). Frames
        that were HDR already (`was_hdr`) read nothing: their turn or the pause read already, or the video plays
        and reports follow."""
        if was_hdr or not self.paused or self.display.source() != "hdr" or self.display.room_reported_here():
            return
        files = self.display.files
        self.query("video-target-params",
                   lambda target: self._target_changed(target) if target and self.display.files == files else None)

    # ------------------------------------------------------------ HDR output (design section 8)
    def display_setup(self):
        return self.display.setup

    def display_info(self):
        return self.display.info

    def display_modes(self):
        """[(key, label, enabled, note)]; Dolby Vision output is listed, disabled, with the reason."""
        return output_modes(self.display.info)

    AUTO_OUTPUT = {"HDR10 · PQ BT.2020": "HDR10", "HDR · P3 in BT.2020": "HDR · P3", "HDR · HLG": "HLG",
                   "HDR · scRGB": "scRGB", "SDR · BT.709": "SDR"}

    def display_status(self):
        """(short, long) of the output. Auto says what it follows to (design 10 R1):
        'Auto · HDR10' from video-target-params while a video plays, 'Auto · HDR'
        from what Windows reports without one, 'Auto · …' until mpv has rendered.
        The refresh rate has its own row (R4)."""
        short, long = self.display.status()
        if self.display.setup.mode != "auto":
            return short, long
        if not self.loaded:
            hdr = self.display.info.hdr_enabled if self.display.info is not None else None
            return ("Auto" if hdr is None else "Auto · HDR" if hdr else "Auto · SDR"), long
        if not self.display.target:
            return ("Auto · …" if self.selected_video() else "Auto"), long
        return f"Auto · {self.AUTO_OUTPUT.get(short, short)}", long

    MIN_PEAK = 10  # mpv rejects target-peak below 10 nits

    def save_display(self, keys):
        fields = self.display.saved_fields(self.display.setup)
        for key in keys:
            name = 'display/' + key
            self.settings.setValue(name, fields[name])
        if keys:
            self.settings.sync()

    def shared_display_keys(self, changes):
        return changes

    def set_display_setup(self, osd=True, save=True, **changes):
        """A display setting changed (either player's gear menu, the browser's in-page
        menu): saved, sent to mpv live, and said on the OSD (``osd``)."""
        if "sync" in changes:
            self._refresh_feature().set_sync("display-resample" if changes.pop("sync") else "audio")
            if not changes:
                return
        if "hdr_switch" in changes:         # Turn on Windows HDR for HDR video (local_hdr), both players' row
            local_hdr.feature_of(self).set_enabled(changes.pop("hdr_switch"))
            if not changes:
                return
        if "peak" in changes:
            peak = changes["peak"]
            peak = int(peak) if isinstance(peak, (int, float)) and not isinstance(peak, bool) else 0
            changes["peak"] = None if peak <= 0 else min(10000, max(self.MIN_PEAK, peak))
        old_mode = self.display.setup.mode
        new = replace(self.display.setup, **changes)
        old = self.display.setup
        self.display.setup = new
        if save:
            self.save_display(self.shared_display_keys(changes))
        if new == old:
            return
        with self.backend.picture():        # the output's options and the picture made for them: one command
            if new.mode != old_mode and self.loaded:
                self.display.switching()
            # Auto artifact removal steps aside before mpv compiles for the new
            # output target or input range (the filter's colorlevels). Tone mapping
            # runs in libplacebo's output pass after the hooks: a curve change never
            # changes what RCA's programs are compiled for.
            def target(setup):
                return self.display.rca_target(self.display.properties(setup), self.display.kind(),
                                               self.display.plugin_white(setup))
            if target(new) != target(old):
                self.rca_job_changing()
            elif new.input_range != old.input_range:
                self.rca_job_changing(target=False)
            with self.display.collect_fit_changes():
                self.display.apply(rca=False, settle=True)
                self._output_follows()              # the output the plan names
                self._room_follows()                # Room's choice, or the peak its shader is made for
                self._room_target_read()            # the Dolby Vision setting may have turned the frames HDR
                if {"scene_ahead", "tone_peak_detect"} & set(changes):
                    self.display.ahead_watch.start()    # how Measure scenes ahead stands now
                if {"enhancement_layer", "dolby_vision"} & set(changes) and self.video_params:
                    self._video_format_changed()    # Chroma and Denoise follow the enhancement layer
        mode = OUTPUT_MODES.get(new.mode, "")
        if osd and "mode" in changes and self.loaded:
            self.show_text(f"HDR output: {mode}")
        elif osd and self.loaded and {"tone_curve", "tone_peak_detect", "tone_contrast"} & set(changes):
            unused = "" if curve_in_use(new, self.display.info) is not False else " · not used: the display tone-maps"
            self.show_text(f"Tone curve: {tone_summary(new)}{unused}")
        if osd and self.loaded and {"sdr_mode", "sdr_white", "sdr_peak", "sdr_wide"} & set(changes):
            self.show_text("SDR video: " + local_sdr.change_text(self.display.sdr_plan(), new))
        if osd and self.loaded and "room" in changes:
            self.show_text("Room: " + self.display.room_value())
        if "mode" in changes:
            self.display_changed()              # local_hdr after the change's own message: SDR output needs no HDR

    def display_changed(self):
        """Refresh every place that shows the display/output state (an open gear-menu page;
        the browser's in-page menu reads it with its next status), and tell the window's features
        (local_hdr: the output format, or Windows HDR read again)."""
        menu = getattr(self, "settings_menu", None)
        if menu is not None:
            menu.refresh_status()
        for feature in getattr(self, "features", ()):     # also called while the window is built
            feature.display_changed()

    def _screen_changed(self, _screen=None):
        """Moved to another monitor (the window, or the browser it sits over): its HDR state,
        peak and primaries apply now. Qt also re-announces the same monitor (after a
        refresh-rate switch): that is no new target, so RCA keeps running (QScreen.name() is
        the friendly name, so the GDI device is compared). Either way the screen's size may differ:
        whether the doubler can double the source here is checked again (_scaling_changed). A
        monitor whose name cannot be read is not known to be another one: it is probed again,
        and followed only when the probe differs (DisplayIntegration.reprobe)."""
        self._schedule_scaling()
        self.follow_display_rate()      # another monitor's rate (or the same one's, read again)
        device = display_mode.window_device(int(self.winId()))
        if not device:
            self.display.reprobe()      # the lookup failed: no known new monitor, read it again only
        elif device != self.display.device:
            with self.backend.picture():    # the output's options and the picture for them: one change
                if self.loaded:
                    self.display.switching()
                # Another monitor is another output target for RCA's programs; mpv may
                # already be rendering there, so this is best effort.
                self.rca_job_changing()
                with self.display.collect_fit_changes():
                    self.display.apply(probe=True, rca=False)
                    self._output_follows()      # another monitor's output
                    self._room_follows()        # another monitor's peak
                    self.display_changed()

    # Windows sends WM_DISPLAYCHANGE to every top-level window when a display's mode changes
    # (DisplayChangeFilter); the monitor is read again once the burst of them has settled
    # (Windows takes about a second to finish an HDR switch, local_refresh.HDR_CHECK_MS).
    DISPLAY_CHANGE_MS = 2000
    display_class = DisplayIntegration      # a player whose display is not the monitor names its own (file_copy_job)

    def _init_display(self):
        """The display's state on a new window (PlayerWindow.__init__): the output target (target_params),
        DisplayIntegration (both players' output modes, tone mapping and SDR video choices, the HDR output's
        status and the I overlay's Input, tone, gamut and Output lines), and the WM_DISPLAYCHANGE filter with
        its settle timer."""
        self.target_params = None   # mpv's video-target-params: the output target
        self.display = self.display_class(self)
        self._display_timer = QTimer(self)
        self._display_timer.setSingleShot(True)
        self._display_timer.setInterval(self.DISPLAY_CHANGE_MS)
        self._display_timer.timeout.connect(self._display_settled)
        self._display_filter = DisplayChangeFilter(self.display_message)
        app, display_filter = QCoreApplication.instance(), self._display_filter
        app.installNativeEventFilter(display_filter)
        # Also when the window is deleted without closeEvent (tests): the filter must not call it.
        self.destroyed.connect(lambda *_: app.removeNativeEventFilter(display_filter))

    def display_message(self):
        """A WM_DISPLAYCHANGE (DisplayChangeFilter; Qt handles it before a window's own
        nativeEvent): re-probe DISPLAY_CHANGE_MS after the last one. Windows HDR toggled while
        the window is not activated (the YouTube player in a page never is) is followed like a
        monitor change; DisplayIntegration.reprobe does nothing else when the probe is the same."""
        self._display_timer.start()

    def _display_settled(self):
        if not self._closing:
            self.display.reprobe()
            self.follow_display_rate()  # the desktop's refresh rate may have changed
            self._schedule_scaling()    # a new resolution: the doubler's reach on this screen

    def follow_display_rate(self, api=None):
        """mpv's display-fps follows the monitor the window is on. mpv reads the rate when it starts, and
        its window, embedded in ours, never gets WM_DISPLAYCHANGE (Windows sends it to top-level windows),
        so a change of the desktop's refresh rate while it runs, or a move to another monitor, left it at
        the old rate: Motion's steps and lines, Dithering, Fit's frame budget and the Refresh rate row with
        it. After each settled display change, a screen change and the end of a refresh-rate switch
        (local_refresh), mpv gets `display-fps-override` with the rate the monitor runs at now
        (display_mode.window_rate through `api`, by default RATES: the exact rate, as mpv reads it at its
        start); while a switch holds, that is the switched rate. Nothing is set while the rate cannot be
        read (both the exact and Windows' whole rate unreadable): the rate given last stays, as mpv's own
        reading is older still. Returns the rate given to mpv, or None."""
        if self._closing or not self.backend.connected:
            return None
        try:
            hwnd = int(self.winId())
        except RuntimeError:        # the window is being destroyed
            return None
        rate = display_mode.window_rate(RATES if api is None else api, hwnd)
        if rate is not None:
            self.backend.set('display-fps-override', rate)
        return rate
