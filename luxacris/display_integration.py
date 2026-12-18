# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""HDR / Dolby Vision output of both players (design section 8; display_output + display_probe).

``DisplayIntegration`` belongs to ``app.PlayerWindow``, so Lux Acris and Lux Acris for the browser
have the same output modes, tone mapping, SDR-video choices, status and I overlay sections
(docs/local-player-design.md 11.13). Both read the shared HDR output choices. The window supplies two small hooks: ``input_container()`` (the Input line's source)
and ``refresh_rate_now()`` (a matched refresh rate, the Local Player's).
"""
from contextlib import contextmanager
from dataclasses import replace
import logging
import os
from pathlib import Path
import re
import time

from PySide6.QtCore import QTimer

from . import display_mode, display_probe, enhancement_layer, gpu_api, mpv_build, picture_status
from .display_output import (ASS_COLOUR_COMPAT, ASS_COLOUR_SPACE, OUTPUT_MODES, OVERLAY_PROPERTIES, ROOMS,
                             SDR_PROPERTIES,
                             TONE_CURVES, TONE_PROPERTIES, DisplaySetup, ass_matrix_named, build_options,
                             display_arguments, display_properties, display_summary, display_tone_maps,
                             dump_display, filter_commands, icc_plan, input_summary, load_display, output_summary,
                             mpv_curve, room_plan, same_path, sdr_plan, sdr_status, video_filter, hdr_output)
from .local_media import codec_label
from .media_colour import HDR_TRANSFERS, MPV_MATRICES, MPV_PRIMARIES, RPU_CODECS, Colour
from .local_tone import AUTO_CURVE, contrast_label, curve_in_use
from .picture_status import INDENT

log = logging.getLogger(__name__)
# The Output format row's short values.
MODE_SHORT = {'auto': 'Auto', 'hdr10': 'HDR10', 'hdr-p3': 'HDR · P3', 'sdr': 'SDR', 'dolby-vision': 'Dolby Vision'}
# FFmpeg's codec profiles too long for the Input line, shortened rather than dropped.
PROFILE_SHORT = {"High 4:4:4 Predictive": "High 4:4:4"}
# The primaries libplacebo keeps for an SDR output given none (its others are wide gamut: BT.709 there).
NARROW_PRIMARIES = ('bt.601-525', 'bt.601-625', 'bt.709', 'bt.470m', 'ebu3213')
# The properties sent to mpv that its choice of output follows (vo_gpu_next's target and colour-space hint)
OUTPUT_CHOICE = ('target-trc', 'target-prim', 'target-colorspace-hint', 'target-colorspace-hint-mode',
                 'inverse-tone-mapping', 'icc-profile', 'icc-profile-auto')


def _signal(target):
    """(transfer, primaries) of mpv's video-target-params: 'pq', 'hlg', 'linear' (linear light, scRGB included) or
    'sdr' (BT.1886, sRGB, a gamma)."""
    gamma = str(target.get('gamma') or '').lower()
    transfer = gamma if gamma in ('pq', 'hlg') else 'linear' if gamma in ('linear', 'scrgb') else 'sdr'
    return transfer, target.get('primaries') or None


class DisplayIntegration:
    """HDR / Dolby Vision output (display_output + display_probe, design section 8).

    Owns the DisplaySetup, the probed monitor and the last state sent to mpv:
    start arguments, then runtime properties plus the labelled format filter
    (never `vf` wholesale), re-applied on setting changes, a new Dolby Vision
    profile, a monitor change and Windows HDR toggles, without re-sending
    unchanged values.
    """
    PROBE_INTERVAL = 2.0  # seconds between activation-triggered re-probes
    PENDING_SECONDS = 2.0  # an SDR reading right after a switch is "Switching output…"
    AHEAD_POLL_MS = 2000      # Measure scenes ahead read again this often while it starts or waits for a cut
    HDR_POLL_MS = 3000     # Windows HDR read again while mpv runs (poll_hdr)
    RENEW_CHECK_MS = 2500  # mpv's output read again after it was made anew (check_renewal)
    RENEW_RETRIES = 2      # made anew again at most this often when it still shows the old state
    RENEW_GAP_S = 1.5      # at most one renewal in this time: the rest waits for its end (renew_timer)

    def __init__(self, window):
        self.window = window
        self._fit_pending = None     # nested display changes finish before Fit judges the chain
        self.setup = DisplaySetup()
        self.info = None          # display_probe.DisplayInfo of the window's monitor
        self.target = None        # last video-target-params (observed)
        self.sent = {}            # properties last sent (or passed at start)
        self.sent_white = None    # the plugins' SDR white when they were (plugin_white)
        self.sent_kind = None     # the video kind sent_white was sent for
        self.filter = ''          # labelled format filter entry currently in mpv
        self.probed_at = 0.0
        self.pending_until = 0.0  # the output was just switched (swapchain change in progress)
        self.device = ''          # GDI name of the window's monitor at the last probe
        self.vo_hdr = None        # Windows HDR on the display mpv made its swapchain for (follow_swapchain)
        self.vo_pq = False        # mpv's video output has shown PQ with Auto: its surface offered HDR10 (follows)
        self.renewals = 0         # video outputs made anew since mpv started (renew_output)
        self.renew_retries = 0    # of the last follow_swapchain (check_renewal)
        self.renewed_at = float('-inf')
        self.at_end = False       # mpv sits at the end of the video (eof-reached): no renewal there (end_reached)
        self.renew_timer = QTimer(window)
        self.renew_timer.setSingleShot(True)
        self.renew_timer.timeout.connect(self._renew_due)
        # The check after a change (check_renewal): one timer, so a newer change replaces the older check,
        # and a serial, so an answer to an older one's query is dropped.
        self.check_timer = QTimer(window)
        self.check_timer.setSingleShot(True)
        self.check_timer.timeout.connect(self.check_renewal)
        self.check_serial = 0
        self.check_due = False    # a check that could not read a drawn frame yet (paused, at the end, loading)
        self.hdr_watch = QTimer(window)
        self.hdr_watch.setInterval(self.HDR_POLL_MS)
        self.hdr_watch.timeout.connect(self.poll_hdr)
        self.passes = None        # vo-passes names while the I overlay shows (picture_status.pass_names)
        self.readback = {}        # mpv's SDR, overlay and ICC properties as it reports them (observed)
        self.ass_matrix = None    # the main subtitle track's ASS header names a colour matrix (subtitle_header)
        self.ass_srgb = False     # this mpv has ASS_COLOUR_SPACE (the player's own build; read_ass_colour_space)
        self.build_notice = ""    # the HDR output pages' Warning: this mpv's libplacebo lacks a patch (read_build_marks)
        self.builds_noted = set()  # the mpv executables the Playback log named so (once each)
        self.options = frozenset()  # display_output.BUILD_OPTIONS this mpv has (read_build_marks)
        self.ahead_state = None   # mpv's hdr-scene-ahead-state ('in use', 'off: <why>', ...; read_scene_ahead)
        self.ahead_watch = QTimer(window)     # read again while it starts or waits for a cut
        self.ahead_watch.setSingleShot(True)
        self.ahead_watch.setInterval(self.AHEAD_POLL_MS)
        self.ahead_watch.timeout.connect(self.read_scene_ahead)
        self.icc_error = ""       # mpv could not use the colour profile (its log), until it changes
        self.icc_watch_until = 0.0   # mpv loads the profile now: its ICC failures count until then
        self.icc_source = None    # the profile mpv's verdict is about (icc_identity)
        self.icc_checked = {}     # chosen profile path -> icc_file_problem, read by check_icc only
        self.source_kind = None   # state() as last applied
        self.last_kind = None     # 'sdr' / 'hdr' of the last video whose transfer was known
        self.last_tone_source = None   # its tone_source, held as its kind is (tone_source)
        self.expected = None      # media_colour.Colour the opened file's header declares (expect)
        self.header_unread = False  # a disc's header could not be read at all (unread; expect clears it)
        self.el_composed = False  # a rendered frame of this file added its enhancement layer (passes_seen;
                                  # PlayerWindow clears it at start-file)
        self.hdr10plus_seen = False  # a decoded frame of this file carried HDR10+ (tone_source; cleared with it)
        self.files = 0            # start-file events seen (file_started): which file a report of mpv's is of
        self.room_report = None   # (target, file, key) of mpv's last report for a frame of HDR video (room_target)
        self.signal_report = None   # (target, key) of mpv's last report of its output (output_signal)
        self.starting = False     # a file was opened and its start-file has not come (opening)
        self.leaving_kind = None  # Room's kind for the outgoing video's picture meanwhile (room_kind)
        self.leaving_source = None  # its decoded frames' kind (source) when the next file was opened (room_reported)
        self._changing = False

    @staticmethod
    def read_setup(settings):
        return load_display({key: settings.value(f"display/{key}")
                                   for key in dump_display(DisplaySetup())})

    def restore(self, settings):
        self.setup = self.read_setup(settings)

    @staticmethod
    def saved_fields(setup):
        return {f"display/{key}": value for key, value in dump_display(setup).items()}

    def probe(self):
        """Re-read the monitor under the video (never raises; None when unknown)."""
        self.probed_at = time.monotonic()
        try:
            self.info = display_probe.display_info(int(self.window.video.winId()))
        except Exception:  # the probe is guarded; a broken one must never stop playback
            self.info = None
        self.device = display_mode.window_device(int(self.window.winId())) or self.device
        window = self.window
        if getattr(window, "swapchain_format", ""):
            window._swapchain(window.swapchain_format)   # an 8- or 10-bit display caps the dither depth
        return self.info

    def reprobe(self):
        """The display changed by itself (a refresh-rate switch toggled HDR): when
        the probe differs, follow it like a monitor change (switching status, RCA
        steps aside, new target to mpv), as one change of the picture (backend.picture). True when it did."""
        with self.window.backend.picture(), self.collect_fit_changes():
            before = self.info
            self.probe()
            if self.info == before:
                self.window.display_changed()
                return False
            if self.window.loaded:
                self.switching()
            self.window.rca_job_changing()
            self.apply(rca=False)
            self._probed()
            self.fit_changed()
            self.window.display_changed()
            return True

    def dolby_vision_profile(self):
        """The selected video track's Dolby Vision profile (PlayerWindow._tracks), else the one
        a disc's layout names: there the enhancement layer and its RPU come on a stream of their own
        that mpv joins to the base layer, and track-list names no profile (separate_layer), or a
        rendered frame added an enhancement layer (profile 7's; a file whose header could not be read)."""
        profile = self.window.dv_profile
        if isinstance(profile, int) and not isinstance(profile, bool):
            return profile
        if self.separate_layer():
            return self.expected.dolby_vision.profile
        return 7 if self.el_composed else None

    def separate_layer(self):
        """The open video's header says the disc's layout: the enhancement layer and its RPU on a
        transport stream of their own (media_colour.DolbyVision.separate)."""
        dolby_vision = self.expected.dolby_vision if self.expected is not None else None
        return bool(dolby_vision is not None and dolby_vision.separate)

    def video_track(self):
        """The selected track-list entry, with the Dolby Vision profile named where only the disc's
        layout or the rendered frames say it (dolby_vision_profile)."""
        track = self.window.selected_video()
        profile = self.dolby_vision_profile()
        if track is None or profile is None or track.get("dolby-vision-profile") is not None:
            return track
        return dict(track, **{"dolby-vision-profile": profile})

    def check_icc(self):
        """Read the chosen profile's header again (start, apply, choose): the only
        file I/O of the Colour profile setting, never done on a menu refresh."""
        path = self.setup.icc_file
        self.icc_checked = {path: display_probe.icc_file_problem(path)} if path else {}

    def icc_problem(self, path):
        """icc_plan's problem lookup: what check_icc read for `path`."""
        if path not in self.icc_checked:
            self.icc_checked[path] = display_probe.icc_file_problem(path)   # first use of a path
        return self.icc_checked[path]

    def arguments(self):
        self.probe()
        self.vo_hdr = self.info.hdr_enabled if self.info is not None else None   # a new mpv: its swapchain's
        self.vo_pq = False
        self.renewals = 0
        self.hdr_watch.start()
        self.check_icc()
        self.ass_matrix = None      # a new mpv has no subtitle track yet
        self.ass_srgb = False       # and is asked for its option once it is ready (read_ass_colour_space)
        self.options = frozenset()  # and for its build's options, never started with them (read_build_marks)
        self.ahead_state = None
        self.sent = display_properties(self.setup, self.info, icc_problem=self.icc_problem)
        self.sent_white = None      # a new mpv: rca_target reads its start's white from `sent`
        self.sent_kind = None       # its start knows no video yet
        self.filter = video_filter(self.setup, None)
        self.icc_follow(new_mpv=True)
        return display_arguments(self.setup, self.info, None, icc_problem=self.icc_problem)

    @contextmanager
    def collect_fit_changes(self):
        """A target or menu change can also change shaders. Judge the chain once both are settled."""
        if self._fit_pending is not None:
            yield
            return
        generation = self.window._passes_generation
        self._fit_pending = False
        try:
            yield
        finally:
            pending, self._fit_pending = self._fit_pending, None
        if pending:
            self.window._tier_display_changed(generation)

    def fit_changed(self):
        if self._fit_pending is None:
            self.window._tier_display_changed()
        else:
            self._fit_pending = True

    def apply(self, probe=False, rca=True, settle=False):
        """Send what changed; True when anything was sent. With `rca`, a change
        of what RCA's programs are compiled for (per file: target-peak, hint
        mode) lets Auto RCA step aside first; callers that already did pass False.
        The output's options and a picture made again for them go as one command (backend.picture)."""
        with self.window.backend.picture():
            return self._apply(probe, rca, settle)

    def _apply(self, probe, rca, settle):
        backend = self.window.backend
        if probe:
            self.probe()
        if not backend.connected:
            if probe:
                self.window.display_changed()
            return False
        measured = self.source()
        if measured:
            self.last_kind = measured
            self.last_tone_source = self.tone_source()
        self.source_kind = self.state()
        self.check_icc()
        props = self.properties()
        kind, white = self.kind(), self.plugin_white()
        # The white counts only within one kind: a new kind gives RCA a new job anyway (nothing to hold off)
        same = kind == self.sent_kind
        if (rca and self.sent and not self._changing
                and self.rca_target(props, kind if same else None, white)
                != self.rca_target(self.sent, kind if same else None, self.sent_white)):
            self._changing = True   # rca_job_changing re-runs apply_picture, which calls back here
            try:
                self.window.rca_job_changing()
            finally:
                self._changing = False
        changed = {key: value for key, value in props.items() if self.sent.get(key, object()) != value
                   and (key != ASS_COLOUR_SPACE or self.ass_srgb)}     # a stock mpv has no such property
        for key, value in changed.items():
            backend.set(key, value)
        self.sent, self.sent_white, self.sent_kind = props, white, kind
        if "hdr-scene-ahead" in changed:
            # mpv starts or stops measuring ahead (also where the display took over the tone mapping or gave it
            # back): what it said before no longer holds
            self.ahead_state = None
            if changed["hdr-scene-ahead"] == "yes":
                self.ahead_watch.start()
        warm = getattr(self.window, "rca_warmup", None)
        if warm is not None:
            warm.white = white      # an SDR job's programs are compiled with it (with_white)
        self.icc_follow()
        profile = self.dolby_vision_profile()
        entry = video_filter(self.setup, profile)
        filter_changed = entry != self.filter
        if filter_changed:
            for command in filter_commands(self.setup, profile):
                backend.command(*command)
            self.filter = entry
        renewed = self.follow_swapchain()
        if probe:
            self.window.display_changed()
        video_changed = changed.keys() - OVERLAY_PROPERTIES or filter_changed or renewed
        if settle and video_changed:
            self.window._forget_passes(settle=True)
        if video_changed or probe:
            self.fit_changed()
        return bool(changed or filter_changed or renewed)

    def follow_swapchain(self):
        """mpv's swapchain follows Windows HDR. On Vulkan libplacebo lists the colour spaces the window's
        surface offers once, when mpv makes its video output, and the AMD driver offers HDR10 only while
        Windows HDR is on: started on an SDR desktop, mpv kept its SDR swapchain after Windows HDR came on
        (the player's own switch, Settings, Win+Alt+B) and tone-mapped HDR video to SDR inside the HDR
        signal until a restart. So when the probe's HDR state differs from the one the
        output was made for, mpv makes it anew (renew_output); not for SDR output, which any swapchain
        shows: a later Auto or HDR choice does it then. Not where the swapchain follows by itself with Auto
        (follows: Direct3D 11 both ways; Vulkan off, and on for an output that has shown PQ): its target is
        only checked (check_renewal). True when it renewed."""
        info = self.info
        hdr = info.hdr_enabled if info is not None else None
        self.resume_check()             # a new file loaded, say: a check left due reads its frames now
        if hdr is None:
            return False
        if self.vo_hdr is None:
            self.vo_hdr = hdr       # the first known state: mpv read the display itself when it started
            return False
        if hdr == self.vo_hdr or self.setup.mode == "sdr":
            return False
        if self.follows(hdr):
            log.info("Windows HDR turned %s: mpv's swapchain follows it, nothing made anew", 'on' if hdr else 'off')
            self.vo_hdr = hdr
            self.renew_retries = 0
            forget = getattr(self.window, "_forget_passes", None)
            if forget is not None:
                forget(settle=True)     # what mpv renders changes with the target: Fit reads it anew
            self.schedule_check()
            return False
        wait = self.renewed_at + self.RENEW_GAP_S - time.monotonic()
        if wait > 0:
            # A window dragged to and fro between displays in either state: one renewal now and then,
            # for the state it ends in (_renew_due reads it again).
            if not self.renew_timer.isActive():
                self.renew_timer.start(int(wait * 1000) + 20)
            return False
        if not self.renew_output(f"Windows HDR turned {'on' if hdr else 'off'}"):
            return False
        self.vo_hdr = hdr
        self.renew_retries = 0
        self.schedule_check()
        return True

    def follows_alone(self):
        """mpv renders with Direct3D 11 (its current-gpu-context, else the API asked for) and the output
        format is Auto: there libplacebo takes mpv's colour-space hint at every frame (CheckColorSpaceSupport,
        then the swapchain's format and colour space set anew), and with `target-colorspace-hint=auto` mpv's
        hint follows the display's DXGI colour space, so the swapchain follows Windows HDR without a new
        output. On a measured HDR display it had switched to PQ or back before the player's renewal in
        3 of 4 changes; the renewal made a new device that compiled its programs again and held the last
        frame up to 19 s. Off-screen the target never follows (no monitor), so the harness cannot show it.
        Not for the HDR formats: they force a PQ target (target-trc=pq), which mpv then reports whatever the
        swapchain did, so check_renewal could not see one that did not follow; those renew as on Vulkan.
        Before mpv reports its context with no API asked for, the API is not known: renewed as on Vulkan."""
        if self.setup.mode != "auto":
            return False
        window = self.window
        api = window.render_api() if hasattr(window, "render_api") else None
        if api is None:
            try:
                asked = gpu_api.request()
            except ValueError:
                return False
            api = asked.api if asked.explicit else None
        return api == "d3d11"

    def follows(self, hdr):
        """mpv's swapchain follows Windows HDR turning on (`hdr`) or off by itself, with the Auto format: on
        Direct3D 11 both ways (follows_alone); on Vulkan off, as libplacebo takes mpv's colour-space hint
        (`target-colorspace-hint=auto`) and SDR is among the formats any surface offers, and on for an output that
        has shown PQ (vo_pq), as libplacebo picks from the formats the surface offered when mpv made the output.
        Measured on screen (Vulkan, the AMD driver): SDR 0.2 s after Windows HDR went off and PQ 0.2 s after it
        came on again, nothing made anew. An output that never showed PQ (made on an SDR desktop, or while the
        display was still switching) may have no HDR10 to pick: made anew (follow_swapchain). The HDR formats
        force a PQ target and SDR output wants none: neither is Auto."""
        if self.setup.mode != "auto":
            return False
        return not hdr or self.vo_pq or self.follows_alone()

    def target_seen(self, target):
        """mpv reported its output's target (video-target-params, or the renewal check's read): PQ with Auto
        shows the surface offered HDR10 when mpv made the output (follows). The HDR formats report PQ whatever
        the swapchain did, so only Auto counts."""
        if isinstance(target, dict) and target.get("gamma") == "pq" and self.setup.mode == "auto":
            self.vo_pq = True
        if isinstance(target, dict) and target.get("gamma"):
            self.signal_report = (target, self._signal_key())

    def _signal_key(self):
        """What mpv's choice of output follows: the display, what is sent to mpv for it (OUTPUT_CHOICE), the API,
        and the video's transfer where mpv's output follows the video's (the display maps it: the colour-space
        hint's mode is the source's)."""
        follows = self.sent.get("target-colorspace-hint-mode", "target") != "target"
        api = getattr(self.window, "render_api", None)
        return (self.info, tuple(self.sent.get(key) for key in OUTPUT_CHOICE), api() if api is not None else None,
                self._decoded().get("gamma") if follows else None)

    def output_signal(self):
        """The output's signal, which the stages that work on the picture as shown are made for (the levels, Sharpen's
        form): (transfer, primaries), transfer 'sdr', 'pq', 'hlg' or 'linear' and the primaries mpv's name (None
        where not known), or None while the transfer is not known. The output the plan names first (_planned_signal);
        mpv's report for this video gives its primaries where it describes the renderer that plan made (the same
        transfer), and does not replace the plan where it does not (mpv's start, an output switch in progress). Where
        mpv chooses (Auto on an HDR display, or a display not known yet): its report for this video, else its last
        report for the same choice (_signal_key), else None: the first video after the choice changed, until mpv
        reports its output."""
        same = self.signal_report is not None and self.signal_report[1] == self._signal_key()
        reported = (_signal(self.target) if same and isinstance(self.target, dict) and self.target.get("gamma")
                    else None)
        planned = self._planned_signal()
        if planned is None:
            return reported or (_signal(self.signal_report[0]) if same else None)
        return reported if reported is not None and reported[0] == planned[0] and reported[1] else planned

    def _planned_signal(self):
        """(transfer, primaries) of the output the plan sent to mpv names, None where mpv chooses: the HDR formats'
        PQ target (`target-trc` pq), or an SDR output (the SDR format, or Auto while Windows HDR is off) in the video's
        own primaries (video_colours; None while not known), BT.709 for a wide-gamut video, as libplacebo takes
        them where mpv is given none."""
        if self.sent.get("target-trc") == "pq":
            return "pq", self.sent.get("target-prim") or "bt.2020"
        if hdr_output(self.setup, self.info) is False:
            colours = self.video_colours()
            primaries = colours[1] if colours else None
            return "sdr", (primaries if primaries in NARROW_PRIMARIES else "bt.709") if primaries else None
        return None

    def video_colours(self):
        """The open video's colours, which the stages that work in them take (the levels): (kind, primaries, colour
        matrix), the last two by mpv's names, None where not known; or None while its kind is not known. Its decoded
        frames' (source, video-params); before them this file's own header's (expected: its kind, and the primaries
        and matrix it names), from start-file on; never another video's: a stream or a disc whose header says
        nothing has none until its first frame is decoded."""
        kind = self.source()
        if kind is not None:
            params = self._decoded()
            return kind, params.get("primaries"), params.get("colormatrix")
        window = self.window
        kind = self.predicted() if getattr(window, "loaded", False) or getattr(window, "loading", False) else None
        if kind is None:
            return None
        header = self.expected or Colour('')        # a Dolby Vision track's profile alone: HDR, nothing named
        return kind, MPV_PRIMARIES.get(header.primaries), MPV_MATRICES.get(header.matrix)

    def renewal_due(self):
        """The probe's HDR state is not the one mpv's output was made for (follow_swapchain would renew)."""
        hdr = self.info.hdr_enabled if self.info is not None else None
        return hdr is not None and self.vo_hdr is not None and hdr != self.vo_hdr and self.setup.mode != "sdr"

    def at_the_end(self):
        """mpv sits at the end of the video (eof-reached), or Up next counts down there."""
        return self.at_end or getattr(self.window, "up_next_target", None) is not None

    def end_reached(self, at_end):
        """eof-reached (PlayerWindow._property). mpv makes its output anew with an exact seek to where it
        is, and that seek clears eof-reached: at the end of a video it undid the end (the Windows HDR switch
        turned HDR on again for a video that had ended, Up next was cancelled). So no
        renewal happens there; leaving the end by a seek back, one still due follows (RENEW_GAP_S later:
        a switch the video's playing again sets off comes first); a new file's start applies anew anyway."""
        was, self.at_end = self.at_end, bool(at_end)
        if was and not self.at_end and self.renewal_due() and not self.renew_timer.isActive():
            self.renew_timer.start(int(self.RENEW_GAP_S * 1000))
        if was and not self.at_end:
            self.resume_check()

    def playing_again(self):
        """pause turned off (PlayerWindow._property): a check left due while paused reads frames again."""
        self.resume_check()

    def schedule_check(self, ms=None):
        """check_renewal in `ms` (RENEW_CHECK_MS); it replaces a check still waiting, and an answer to an
        older check's query is dropped (check_serial)."""
        self.check_serial += 1
        self.check_due = False
        self.check_timer.start(self.RENEW_CHECK_MS if ms is None else int(ms))

    def resume_check(self):
        """A check left due (check_due) runs once mpv draws frames again: loaded, playing, not at the end."""
        window = self.window
        if (self.check_due and getattr(window, "loaded", False) and not getattr(window, "paused", False)
                and not self.at_the_end() and not getattr(window, "_closing", False)):
            self.schedule_check()

    def file_started(self):
        """start-file: the new file is not at its end (its playback start applies with a probe), and the picture is
        set for it from here on (opening)."""
        self.at_end = False
        self.files += 1
        self.starting = False

    def opening(self):
        """A file is about to be opened (before loadfile): until its start-file the picture is the outgoing
        video's, so Room's kind stays the one that picture was set for (room_kind). Opened again before that
        start-file, the picture is still the same outgoing video's: what was taken of it stays."""
        if not self.leaving():
            self.leaving_kind = self.room_kind()
            self.leaving_source = self.source()
        self.starting = True

    def renderer_started(self):
        """A new mpv (the player started its renderer again): it shows none of the outgoing video's frames, so
        nothing is leaving (opening); a file opened again from here takes what it finds."""
        self.starting = False

    def _renew_due(self):
        if getattr(self.window, "_closing", False):
            return
        if not self.reprobe():      # a changed probe applies, and follow_swapchain renews with it
            self.follow_swapchain()

    def renew_output(self, why):
        """mpv makes its video output (window surface, swapchain, programs from the shader cache) anew;
        it keeps the file, its position, pause and every option. A moment of black, and the exact seek
        mpv makes to where it is gives a short gap in the sound (a bitstream to the receiver or TV too)
        and, on a stream, refills its buffer. Never while closing or at the end of the video
        (end_reached). True when asked."""
        window = self.window
        if getattr(window, "_closing", False) or not window.backend.connected or self.at_the_end():
            return False
        self.renewals += 1
        self.renewed_at = time.monotonic()
        info = self.info
        self.vo_pq = False          # the new output's formats show once it is PQ
        name = (info.name if info is not None and info.name else "") or self.device.removeprefix("\\\\.\\")
        where = f" ({name})" if name else ""
        log.info("mpv's video output made again for %s%s", why, where)
        window.backend.note(f"Player: the video output was made again for {why}{where}")
        # A spelling never used before: mpv does nothing when `vo` is set to the value it has.
        window.backend.set("vo", gpu_api.renewed_output(self.renewals))
        forget = getattr(window, "_forget_passes", None)
        if forget is not None:
            forget(settle=True)     # a new output: Fit to this GPU reads only what it renders
        if window.loaded:
            self.switching()
        return True

    def check_renewal(self):
        """RENEW_CHECK_MS after follow_swapchain: mpv's output is PQ while Windows HDR is on (any format
        but SDR) and not PQ while it is off (Auto). Else the driver did not offer the new colour space
        yet when mpv asked (a display still switching): made anew again, RENEW_RETRIES times at most.
        Where the swapchain follows by itself (follows) nothing was made anew: this check makes it anew only
        when it did not; paused or at the end no frame is drawn, and while the next file loads
        there is none to read, so the check stays due (check_due) until frames come (resume_check)."""
        window = self.window
        if getattr(window, "_closing", False) or not window.backend.connected:
            return
        if not window.loaded:
            self.check_due = True       # the next file's playback start (follow_swapchain) reads it
            return
        serial = self.check_serial
        window.query("video-target-params", lambda target: self._renewed_target(target, serial))

    def _renewed_target(self, target, serial=None):
        info = self.info
        if serial is not None and serial != self.check_serial:
            return      # a newer change has a check of its own
        self.target_seen(target)
        if not isinstance(target, dict) or info is None or info.hdr_enabled is None or info.hdr_enabled != self.vo_hdr:
            return      # nothing to read, or the state changed again meanwhile (follow_swapchain has it)
        mode = self.setup.mode
        want = True if info.hdr_enabled and mode != "sdr" else False if mode == "auto" else None
        if want is None or (target.get("gamma") == "pq") == want or self.renew_retries >= self.RENEW_RETRIES:
            return
        if self.reprobe() and (self.info is None or self.info.hdr_enabled != info.hdr_enabled):
            # Windows HDR changed again since the probe last read it (Direct3D 11: off, then on again within
            # this check's wait, paused or before a re-probe): the new state is followed, nothing made anew.
            # Another change (the peak, the SDR white, ...) is followed and the check goes on. (No reading at all
            # now, self.info None: nothing to compare, nothing made anew.)
            return
        window = self.window
        if self.follows(info.hdr_enabled) and (getattr(window, "paused", False) or self.at_the_end()):
            # The swapchain takes the new colour space with the next frame mpv draws: read again then.
            self.check_due = True
            return
        if self.at_the_end():
            # No renewal at the end (end_reached): it stays due, for a seek back or the next file.
            self.vo_hdr = not info.hdr_enabled
            return
        wait = self.renewed_at + self.RENEW_GAP_S - time.monotonic()
        if wait > 0:
            self.schedule_check(wait * 1000 + 20)     # at most one renewal per RENEW_GAP_S, as above
            return
        self.renew_retries += 1
        if self.renew_output(f"Windows HDR turned {'on' if info.hdr_enabled else 'off'}, the output still "
                             f"{'SDR' if want else 'PQ'}"):
            self.schedule_check()

    def poll_hdr(self):
        """Every HDR_POLL_MS while mpv runs, on the GUI thread: the window's display read again with
        the full display_info probe (DXGI, the display configuration, the monitor registry data and
        the colour profiles, the HDR one read from disk), so the interval stays long; a change of
        Windows HDR is followed like a monitor change (reprobe). Windows HDR toggled with no message
        reaching the player (Win+Alt+B while it plays in front) is followed too."""
        window = self.window
        if getattr(window, "_closing", False):
            self.hdr_watch.stop()
            return
        info = self.info
        if not window.backend.connected or info is None or info.hdr_enabled is None:
            return
        try:
            now = display_probe.display_info(int(window.video.winId()))
        except Exception:  # the probe is guarded; a broken one must never stop playback
            return
        if now is not None and now.hdr_enabled is not None and now.hdr_enabled != info.hdr_enabled:
            self.reprobe()

    # -- the open video's kind and its Dolby Vision metadata (design 11.13)
    def expect(self, colour):
        """The video about to be opened declares `colour` in its header (media_colour.probe;
        None when that is not known: a stream, a disc, a container it cannot read). Until
        its first frame is decoded, its kind is predicted from it (predicted)."""
        self.expected = colour
        self.header_unread = False

    def unread(self):
        """The open disc's header could not be read at all (a slow or damaged file system, a clip that does
        not parse): whether its frames carry a Dolby Vision enhancement layer is not known, so a decoded
        HEVC PQ picture (what a UHD disc's profile 7 base layer decodes as) counts as one not identified
        (enhancement_layer: UNREAD), and the plane-hook plugins stay off with the reason."""
        self.header_unread = True

    def enhancement_layer(self):
        """The open video's Dolby Vision enhancement layer (enhancement_layer.state): what the
        file's first RPU says about its residual, the "Enhancement layer" and RPU options, and
        whether a rendered frame showed the residual added (passes_seen)."""
        colour = self.expected
        dolby_vision = colour.dolby_vision if colour is not None else None
        profile = self.dolby_vision_profile()
        if profile is None and self._could_be_layered():
            return enhancement_layer.state(7, layer_on=self.setup.enhancement_layer,
                                           rpu_applied=self.rpu_wanted(7), unread=True)
        residual = dolby_vision.residual if dolby_vision is not None and dolby_vision.profile == profile else None
        return enhancement_layer.state(profile, layer_on=self.setup.enhancement_layer,
                                       rpu_applied=self.rpu_applied(), residual=residual,
                                       composed_seen=self.el_composed)

    def _could_be_layered(self):
        """A disc whose header could not be read (unread) decodes as HEVC PQ: it may be profile 7."""
        params = self._decoded()
        return bool(self.header_unread and params.get("gamma") == "pq"
                    and str(self._video_codec() or "").lower() == "hevc")

    def passes_seen(self, passes):
        """A rendered frame's pass descriptions: True when they show, for the first time for this
        video, the enhancement layer added (libplacebo's "enhancement layer" pass)."""
        if self.el_composed or not enhancement_layer.composed_in(passes):
            return False
        self.el_composed = True
        return True

    def rpu_wanted(self, profile=None):
        """The RPU is to be applied: "Apply Dolby Vision metadata" is on, or profile 5,
        which has no base layer of its own (video_filter keeps it)."""
        profile = self.dolby_vision_profile() if profile is None else profile
        return bool(self.setup.dolby_vision or profile == 5)

    def _decoded(self):
        window = self.window
        params = (window.video_params or {}) if window.loaded else {}
        return params if params.get("gamma") else {}

    def rpu(self):
        """What happens to the open video's Dolby Vision metadata (RPU): None (no Dolby
        Vision), 'applied', 'off' (Base layer chosen), 'missing' (a Dolby Vision track
        whose decoded frames carry no RPU: removed from the stream, or a decoder that does
        not map it, such as FFmpeg's H.264 one for profile 9; rpu_reason says which),
        'pending' (no frame yet). mpv maps a frame's RPU before the format filter:
        video-params says colormatrix=dolbyvision exactly when the decoded frames carry one
        (measured on software, d3d11va, d3d11va-copy and Vulkan Video decoding)."""
        profile = self.dolby_vision_profile()
        params = self._decoded()
        if not params:
            return "pending" if profile is not None else None
        if params.get("colormatrix") != "dolbyvision" and not self._rpu_beside():
            return "missing" if profile is not None else None
        return "applied" if self.rpu_wanted(profile) else "off"

    def _rpu_beside(self):
        """The RPU reaches the renderer beside the frames' own colours, which never say dolbyvision:
        the disc's layout (separate_layer: mpv applies the RPU of the enhancement layer's stream and
        composes the layer, while video-params say bt.2020-ncl; measured), or a frame
        rendered with the layer added (which needs the RPU)."""
        return self.separate_layer() or self.el_composed

    def rpu_reason(self):
        """Why the decoded frames of a Dolby Vision track carry no RPU ('missing'), as the
        I overlay and the Dolby Vision row say it: only what is known. The first frame of
        the file had none (Matroska HEVC, searched): "no RPU in the stream"; a codec whose
        RPU FFmpeg does not map: "RPU not supported for H.264"; else "RPU not applied"."""
        colour = self.expected
        dolby_vision = colour.dolby_vision if colour is not None else None
        if dolby_vision is not None and dolby_vision.in_stream is False:
            return "no RPU in the stream"
        codec = self._video_codec()
        if codec and codec not in RPU_CODECS:
            return f"RPU not supported for {codec_label({'codec': codec}) or codec}"
        return "RPU not applied"

    def _video_codec(self):
        track = self.window.selected_video() or {}
        if track.get("codec"):
            return str(track["codec"])
        return self.expected.codec if self.expected is not None else None

    def rpu_applied(self):
        """The RPU reaches libplacebo (before the first frame: it is expected to)."""
        state = self.rpu()
        return state == "applied" or (state == "pending" and self._rpu_expected())

    def _rpu_expected(self):
        """Before the first frame: the RPU will be applied (the header's record says an RPU
        is present in a codec FFmpeg maps it for, and the first frame, where it was looked at,
        carries one; without a record, track-list's profile and codec)."""
        colour = self.expected
        if colour is not None and colour.dolby_vision is not None:
            dolby_vision = colour.dolby_vision
            return bool(dolby_vision.rpu and dolby_vision.in_stream is not False
                        and colour.codec in RPU_CODECS and self.rpu_wanted(dolby_vision.profile))
        profile = self.dolby_vision_profile()
        codec = self._video_codec()
        return profile is not None and (not codec or codec in RPU_CODECS) and self.rpu_wanted(profile)

    def base_gamma(self):
        """The Dolby Vision base layer's transfer when the frames do not show it ('pq',
        'hlg', 'bt.1886'), from the header's signal compatibility or, with the RPU off, the
        format filter's output (video-out-params); None when not known. Frames without an
        RPU are the base layer: their own video-params gamma says it."""
        params = self._decoded()
        if params.get("colormatrix") != "dolbyvision":
            return params.get("gamma")
        out = getattr(self.window, "video_out_gamma", None)
        if out and not self.rpu_wanted():
            return out
        dolby_vision = self.expected.dolby_vision if self.expected is not None else None
        base = {1: "pq", 2: "bt.1886", 4: "hlg", 6: "pq"}.get(dolby_vision.compatibility) if dolby_vision else None
        return base

    def source(self):
        """'sdr' / 'hdr' of the picture the renderer gets, from the decoded frames; None
        before the first one. A frame carrying a Dolby Vision RPU is mapped by mpv to PQ
        BT.2020: HDR while the RPU is applied; with the RPU off the format filter restores
        the base layer, which decides (profile 8.2 and 9 are SDR, 8.4 HLG). A Dolby Vision
        track whose frames carry no RPU is its base layer (rpu: 'missing')."""
        params = self._decoded()
        if not params:
            return None
        gamma = params["gamma"]
        if params.get("colormatrix") == "dolbyvision" and not self.rpu_wanted():
            gamma = self.base_gamma()
            if not gamma:
                return None
        return "hdr" if gamma in ("pq", "hlg") else "sdr"

    def predicted(self):
        """The kind of the video being opened, before its first frame: from its header
        (expect: the bitstream's or container's transfer, and an RPU that FFmpeg maps for
        this codec while it is applied), else from its Dolby Vision profile in track-list
        (an RPU is assumed, as most Dolby Vision streams carry one), else None."""
        if self._rpu_expected():
            return "hdr"
        return self.expected.kind if self.expected is not None else None

    def kind(self):
        """The open video's kind: the decoded frames' (source), before them the
        prediction from the file's header (predicted, sent before mpv decodes: the first
        frame gets the right set), else the last known kind (start-file clears
        video-params): a playlist of one kind sends nothing between files, Expand
        included, and RCA is never held off. Without a prediction (a stream, a disc, a
        container media_colour does not read) an HDR10/HLG video after an SDR one gets
        the SDR set until its first frame is decoded, once per change of kind."""
        return self.source() or self.predicted() or self.last_kind

    def bypass(self):
        """Compare (B) shows the original: SDR video as As SDR."""
        compare = getattr(self.window, "compare", None)
        return bool(compare is not None and compare.isChecked())

    def effective(self, setup=None):
        """The setup in force: the SDR choices and Room step aside while Compare is on."""
        setup = self.setup if setup is None else setup
        if self.bypass():
            return replace(setup, sdr_mode="as-sdr", sdr_wide=False, room="dark")
        return setup

    def room_kind(self):
        """The open video's kind as Room takes it: the decoded frames' (source), before them the prediction
        from the file's header (predicted); never the last file's (kind's last_kind). Room changes the
        picture, so a video whose kind is not known yet, and no video, get none: an HDR video without a
        prediction (a stream, a disc) has Room from its first decoded frame's video-params on. A closed
        file's header is still kept (expected), so whether a video is open is asked first. While a file is
        being opened and its start-file has not come, the outgoing video still plays with its picture: the
        kind that picture was set for (leaving), so the row, the Processing line and a change meanwhile
        (_room_swap) go by the Room that runs."""
        if self.leaving():
            return self.leaving_kind
        window = self.window
        if not (getattr(window, "loaded", False) or getattr(window, "loading", False)):
            return None
        return self.source() or self.predicted()

    def leaving(self):
        """A file is being opened and its start-file has not come: the outgoing video still plays with the
        picture set for it (opening). A file closed meanwhile ends it: nothing plays then."""
        window = self.window
        return self.starting and bool(getattr(window, "loaded", False) or getattr(window, "loading", False))

    def room_reported(self, target):
        """mpv reported its output's target (every video-target-params). Room keeps the last one made for a
        frame of HDR video (room_target): this file's once its frames are decoded as HDR, and while the next file
        is being opened the outgoing video's, whose frames were decoded as HDR (it plays on until start-file).
        Otherwise a target may be another frame's, and none is kept: the outgoing video's drawn again when the
        picture's options change at start-file, an SDR frame's (on a PQ output mpv's 10000 nits, no peak of the
        display's), a new renderer's idle frame's (it has decoded nothing). mpv does not order its reports: one
        that comes once the frames are HDR is kept, also an SDR frame's that comes late (the next report replaces
        it), and one that came before is not (player_display._room_target_read reads it again)."""
        if not isinstance(target, dict) or not target:
            return
        if self.source() == "hdr" or (self.leaving() and self.leaving_source == "hdr"):
            self.room_report = (target, self.files, self._room_key())

    def room_reported_here(self):
        """Room keeps a target reported for this file's frames (room_reported)."""
        return self.room_report is not None and self.room_report[1] == self.files

    def _room_key(self):
        """What mpv's target for HDR video follows besides the video: the display, its settings and the API."""
        api = getattr(self.window, "render_api", None)
        return self.info, replace(self.setup, room="dark"), api() if api is not None else None

    def room_target(self):
        """The output target Room is made for (room_plan): mpv's last report for a frame of HDR video, this
        file's; else an earlier video's while the display, its settings and the API are the same (the next
        HDR video gets that target too, so Room stays through a change of video); else none (the display's
        peak, before mpv reports one)."""
        if self.room_report is None:
            return {}
        target, file, key = self.room_report
        if file == self.files or key == self._room_key():
            return target
        return {}

    def room_plan(self, mapped=None):
        """Room for the open video on the output as it is (display_output.room_plan), in its place: the renderer's
        colour mapping where `mapped`; None: the window's place for the shaders it sent last (room_mapped)."""
        return room_plan(self.effective(), self.info, self.room_kind(), self.room_target(), self._room_mapped(mapped))

    def _room_mapped(self, mapped=None):
        if mapped is None:
            place = getattr(self.window, "room_mapped", None)
            mapped = place is not None and place()
        return mapped

    def _room_failed(self, mapped):
        """Why Room's pass is off for the session, where the pass is Room's place (not `mapped`); '' elsewhere:
        the failure is the pass's (the window's room_failed)."""
        return "" if mapped else getattr(self.window, "room_failed", "")

    def room_value(self):
        """The Room row's value: the chosen room, and where it does nothing now, why."""
        mapped = self._room_mapped()
        plan = room_plan(self.setup, self.info, self.room_kind(), self.room_target(), mapped)
        name = ROOMS[plan.room]
        if plan.room == "dark":
            return name
        failed = self._room_failed(mapped)
        if failed:
            return f"{name} · {failed}"
        if plan.reason:
            return f"{name} · {plan.reason}"
        return f"{name} · Compare shows the original" if self.bypass() else name

    def _probed(self):
        """The probe gave another display: Room's shader is made for its peak, and while the display
        tone-maps mpv's target says nothing of it."""
        follow = getattr(self.window, "_room_follows", None)
        if follow is not None:
            follow()

    def room_line(self):
        """'Room: Bright · dark and middle tones raised, up to the 1000 nits peak' for the Processing
        section; 'Room: off · failed on this GPU' where its pass is its place and failed (or could not be written);
        '' while it does not run for another reason (the row says which)."""
        mapped = self._room_mapped()
        plan = self.room_plan(mapped)
        if not plan.active:
            return ""
        failed = self._room_failed(mapped)
        if failed:
            return f"Room: off · {failed}"
        return f"Room: {ROOMS[plan.room]} · dark and middle tones raised, up to the {plan.peak} nits peak"

    def tone_source(self):
        """What the open video's tone mapping follows, the metadata Auto's curve is picked for
        (display_output.mpv_curve): 'dolby-vision' while its RPU is applied (before the first frame: expected
        to be), 'hdr10plus' once a decoded frame of this file carried HDR10+ scene data (kept for the file:
        a frame without it does not change the curve back), 'hlg', 'hdr10' (any other PQ video), 'sdr', or
        None while the kind is not known. With neither a decoded frame nor a header, the last video's (as kind()
        keeps its kind): a playlist of one kind sends nothing between files."""
        kind = self.kind()
        if kind is None:
            return None
        if kind == "sdr":
            return "sdr"
        if self.rpu_applied():
            return "dolby-vision"
        params = self._decoded()
        if picture_status.has_hdr10plus(params):
            self.hdr10plus_seen = True
        if self.hdr10plus_seen:
            return "hdr10plus"
        if params:
            gamma = self.base_gamma()
        elif self.expected is not None:   # before the first frame: the header's transfer
            gamma = HDR_TRANSFERS.get(self.expected.transfer)
        else:   # neither a frame nor a header: the last video's, as kind() keeps its kind
            return self.last_tone_source
        return "hlg" if gamma == "hlg" else "hdr10"

    def state(self):
        return self.kind(), self.bypass(), self.tone_source()

    def properties(self, setup=None):
        """What apply() sends now (or would, for `setup`)."""
        return display_properties(self.effective(setup), self.info, self.kind(), self.icc_problem,
                                  self.ass_matrix, self.ass_srgb, self.options, self.tone_source())

    def subtitle_header(self, header):
        """The main subtitle track's ASS header (mpv's sub-ass-extradata; None: not ASS, or none
        selected), read by the window on every change of track: styled subtitles without a
        `YCbCr Matrix` over SDR video get mpv's VSFilter colour compatibility off, on every output
        (display_output.ASS_COLOUR_COMPAT); sent at once when that changes."""
        self.ass_matrix = ass_matrix_named(header)
        self._send_subtitle_colours()

    def read_ass_colour_space(self):
        """Ask a new mpv, once it is ready, whether it has display_output.ASS_COLOUR_SPACE (the
        player's own mpv build, installer/mpv-patches): only then do styled subtitles over SDR video
        on an HDR output get their greys as over HDR video. An mpv without it keeps them in the
        video's colour space, and the Playback log says so once per mpv."""
        query = getattr(self.window, "query", None)
        if query is not None and self.window.backend.connected:
            query(ASS_COLOUR_SPACE, self._ass_colour_space)

    def read_build_marks(self):
        """At each mpv start: whether its libplacebo carries every patch mark of the player's own build
        (mpv_build.MARKS; a read of its libplacebo DLL, once per file). Without them the HDR output pages
        carry a Warning saying what differs (display_menu), and the Playback log says so once per mpv."""
        path = getattr(self.window.backend, "mpv_path", None)
        self.build_notice = mpv_build.hdr_notice(path)
        if self.build_notice and path not in self.builds_noted:
            self.builds_noted.add(path)
            self.window.backend.note("Player: " + self.build_notice[0].lower() + self.build_notice[1:])
        options = build_options(path)
        if options != self.options:
            self.options = options
            self.apply(rca=False)   # the switches of this build's options, which the start left out

    def read_scene_ahead(self):
        """Ask mpv how Measure scenes ahead stands (hdr-scene-ahead-state), while it is on for this mpv: with each
        read of the passes, so the Tone curve row and the Tone mapping line follow it."""
        query = getattr(self.window, "query", None)
        if query is not None and self.window.backend.connected and self.scene_ahead_wanted():
            query("hdr-scene-ahead-state", self._scene_ahead_state)

    def scene_ahead_wanted(self):
        return (self.setup.scene_ahead and self.setup.tone_peak_detect and "hdr-scene-ahead" in self.options
                and not display_tone_maps(self.setup, self.info))

    def _scene_ahead_state(self, value):
        value = value if isinstance(value, str) and self.scene_ahead_wanted() else None
        if value in ("starting", "waiting for a cut"):
            self.ahead_watch.start()
        if value != self.ahead_state:
            self.ahead_state = value
            self.window.display_changed()

    def scene_ahead_used(self):
        """The frames shown carry their scene's values measured ahead (mpv: 'in use')."""
        return self.scene_ahead_wanted() and self.ahead_state == "in use"

    def _ass_colour_space(self, value):
        self.ass_srgb = isinstance(value, str)
        if not self.ass_srgb:
            self.window.backend.note("Player: styled subtitles over SDR video on an HDR output keep the "
                                     "video's greys: this mpv has no sub-ass-color-space")
        self._send_subtitle_colours()

    def _send_subtitle_colours(self):
        """Send the styled subtitles' colour keys that changed (between applies: a new track, a new mpv)."""
        backend = self.window.backend
        props = self.properties()
        for key in (ASS_COLOUR_COMPAT, ASS_COLOUR_SPACE) if self.ass_srgb else (ASS_COLOUR_COMPAT,):
            if backend.connected and self.sent and self.sent.get(key) != props[key]:
                backend.set(key, props[key])
                self.sent[key] = props[key]

    @staticmethod
    def rca_target(props, kind=None, white=None):
        """The part of the display properties RCA's programs are compiled for (`kind`: the video's,
        'sdr' / 'hdr'): tone mapping and the other SDR choices run in libplacebo's output pass, the
        subtitles' white only in its overlays. The SDR white is compiled into an SDR video's hooks on
        an HDR output (an SDR clip's Restore and Deband programs at 80 and 160 nits differ on Direct3D 11;
        shader_warmup.with_white), not into a PQ or HLG video's: `white` (plugin_white,
        else props' hdr-reference-white), so Compare, which sends the Windows white with the plugins
        off, never counts as a change of their programs."""
        target = {key: value for key, value in props.items()
                  if key not in TONE_PROPERTIES and key not in OVERLAY_PROPERTIES and key not in SDR_PROPERTIES}
        if kind == 'sdr':
            target['hdr-reference-white'] = props.get('hdr-reference-white') if white is None else white
        return target

    def plugin_white(self, setup=None):
        """The SDR white (hdr-reference-white, nits) the plugins' programs are compiled with: what apply()
        sends with Compare off (for `setup`, else the one in force), None while mpv's auto is. Compare
        shows SDR video As SDR (the Windows white) with the plugins off; when it ends, apply_picture
        decides them before apply() sends the white again, so the warm-up must know their white
        throughout (shader_warmup.with_white)."""
        white = display_properties(self.setup if setup is None else setup, self.info, self.kind(),
                                   self.icc_problem).get('hdr-reference-white')
        return float(white) if isinstance(white, (int, float)) and not isinstance(white, bool) else None

    def source_changed(self):
        """video-params changed: re-apply when the video's kind, what its tone mapping follows (tone_source)
        or Compare changed. A change of the RCA target (target-peak, hint mode) lets Auto RCA
        step aside first (apply)."""
        measured = self.source()
        if measured:
            self.last_kind = measured   # also when the prediction was right and nothing is sent
            self.last_tone_source = self.tone_source()
        if self.state() == self.source_kind or self._changing:
            return
        self.apply()
        self.window.display_changed()

    def sdr_plan(self):
        return sdr_plan(self.effective(), self.info, self.kind())

    def sdr_line(self, peak_said=False):
        """What happens to the SDR video now ('' unless SDR video goes out as HDR):
        mpv's own hdr-reference-white and inverse-tone-mapping (observed), the
        output's peak (video-target-params) and, while the I overlay shows,
        libplacebo's passes, whose tone-map pass names the white it expands from.
        `peak_said`: beside the Output line, which gives the output's peak (sdr_status)."""
        if not self.window.loaded or self.source() is None:
            return ""
        running = picture_status.tone_pass(self.passes)
        tone = (running.curve, running.source, running.target) if running else (
            False if self.passes is not None else None)
        # libplacebo's pass names the gamut mapping that runs ('gamut map (relative)');
        # without the passes, mpv's own gamut-mapping-mode.
        if self.passes is not None:
            found = (re.search(r"gamut map \((\w+)\)", name) for name in self.passes)
            gamut = next((match[1] for match in found if match), "")
        else:
            gamut = self.readback.get("gamut-mapping-mode")
        return sdr_status(self.sdr_plan(), self.target, self.readback.get("hdr-reference-white"),
                          self.readback.get("inverse-tone-mapping"), tone, gamut, peak_said)

    def maybe_reprobe(self):
        """Cheap check for a Windows HDR toggle or new calibration (on activation)."""
        if time.monotonic() - self.probed_at < self.PROBE_INTERVAL:
            return False
        before = self.info
        self.probe()
        if self.info != before:
            with self.window.backend.picture():     # the output's options and Room's for it: one change
                self.apply()
                self._probed()
            self.window.display_changed()
            # mpv has switched by itself; its target shows once it is rendered.
            QTimer.singleShot(int(self.PENDING_SECONDS * 1000) + 100, self.window, self.window.target_settled)
            return True
        return False

    def status(self):
        """(short, long) of the actual output (video-target-params), with warnings."""
        if not self.window.loaded:
            short = MODE_SHORT.get(self.setup.mode, "Auto")
            lines = [f"Output: {OUTPUT_MODES.get(self.setup.mode, OUTPUT_MODES['auto'])}"]
            if self.info is not None:
                lines.append(display_summary(self.info))
            return short, "\n".join(lines)
        short, long = output_summary(self.target, self.setup, self.info, self.window.video_params,
                                     pending=self.pending(), sdr_line=self.sdr_line())
        return short, long + self.colour_management()

    def colour_management(self):
        """'\nColour management: ICC profile …' while mpv applies a profile: the
        Windows SDR display profile (icc-profile-auto) or the chosen file
        (icc-profile), named once mpv reads it back ('· …' before), else ''."""
        if self.icc_error:
            return "\nColour management: none · the ICC profile cannot be read"
        path = self.sent.get("icc-profile")
        if path:
            if not same_path(self.readback.get("icc-profile"), path):
                return f"\nColour management: ICC profile {Path(path).name} · …"     # mpv has not confirmed it
            return f"\nColour management: ICC profile {Path(path).name} (chosen file)"
        if not self.sent.get("icc-profile-auto") or self.info is None or not self.info.sdr_profile_name:
            return ""
        if self.readback.get("icc-profile-auto") is not True:
            return f"\nColour management: ICC profile {self.info.sdr_profile_name} · …"
        return f"\nColour management: ICC profile {self.info.sdr_profile_name} (Windows SDR display profile)"

    def icc_plan(self):
        """What the Colour profile setting does on this output (display_output.icc_plan),
        and 'profile cannot be read' after mpv said so (log_message)."""
        plan = icc_plan(self.effective(), self.info, self.icc_problem)
        if self.icc_error and (plan.auto or plan.path):
            return replace(plan, auto=False, path="", reason="profile cannot be read")
        return plan

    # libplacebo's words when a profile cannot be opened ("lcms2: [2] Too many tags",
    # "Failed opening ICC profile"), from the renderer only.
    ICC_FAILURE = re.compile(r"^lcms2?:|\bfailed\b.*\bicc profile\b|\bicc profile\b.*\b(failed|invalid|corrupt)",
                             re.IGNORECASE)
    ICC_WATCH_S = 8.0         # how long after a file starts or the profile changes mpv's failures count

    @classmethod
    def icc_failure(cls, message):
        """A renderer warning or error saying a colour profile could not be opened."""
        return (message.get("level") in ("fatal", "error", "warn")
                and str(message.get("prefix") or "").startswith("vo/")
                and bool(cls.ICC_FAILURE.search(str(message.get("text") or "").strip())))

    def watch_icc(self):
        """mpv (re)loads the display profile now: its ICC failures until ICC_WATCH_S
        later are about that profile, not about an ICC profile embedded in a video,
        which it loads per frame."""
        self.icc_watch_until = time.monotonic() + self.ICC_WATCH_S

    def icc_identity(self):
        """The display profile mpv uses as sent: the chosen file, or Auto on this
        monitor with its Windows profile; None without one."""
        path = self.sent.get("icc-profile")
        if path:
            return ("file", os.path.normcase(os.path.normpath(path)))
        if self.sent.get("icc-profile-auto"):
            return ("auto", self.device, self.info.sdr_profile_name if self.info is not None else None)
        return None

    def icc_follow(self, new_mpv=False):
        """mpv reads the display profile only when it starts, when the chosen path
        changes, and for Auto when the monitor's profile changes; a new file keeps
        the profile it has (vo_gpu_next, measured: no new log). So its verdict
        stands until one of those, and then it is watched for again."""
        identity = self.icc_identity()
        if not new_mpv and identity == self.icc_source:
            return
        self.icc_source = identity
        if self.icc_error:
            self.icc_error = ""       # another profile (or none, or a new mpv): the old verdict is void
            self.window.display_changed()
        if identity is not None:
            self.watch_icc()

    def log_message(self, message):
        """mpv's warnings and errors: a colour profile it cannot load leaves the
        picture without one, so the status (and the Local Player's row) must say so."""
        if not (self.sent.get("icc-profile") or self.sent.get("icc-profile-auto")):
            return
        if self.icc_error or time.monotonic() > self.icc_watch_until or not self.icc_failure(message):
            return
        text = str(message.get("text") or "").strip()
        log.warning("colour profile not used: %s", text)
        self.icc_error = text
        self.window.display_changed()

    def pending(self):
        return time.monotonic() < self.pending_until

    def switching(self):
        """The output mode (or monitor) just changed: report a transitional SDR
        target as switching, then re-render the status when that window ends."""
        self.pending_until = time.monotonic() + self.PENDING_SECONDS
        QTimer.singleShot(int(self.PENDING_SECONDS * 1000) + 100, self.window, self.window.target_settled)

    # -- the I overlay's Input and Output sections and its tone-mapping stage (design 10 R3)
    def info_lines(self):
        return self.input_lines() + self.output_lines()

    def input_lines(self):
        """'Input: container · codec · size · fps · depth/chroma · decoder', then
        the HDR format, metadata and range (with what the player reads them as)."""
        window = self.window
        params, track = window.video_params, window.selected_video()
        if not params and not track:
            return []
        codec = codec_label(track or {})
        profile = str((track or {}).get("codec-profile") or "")
        profile = PROFILE_SHORT.get(profile, profile)
        if codec and profile and len(profile) <= 20:
            codec += f" {profile}"
        text = input_summary(params, self.video_track(), self.base_gamma())
        profile = self.dolby_vision_profile()
        state = self.rpu()
        if profile == 7 and not self.setup.enhancement_layer:
            text += " · enhancement layer off"
        if state == "missing":
            # Off means off: "Apply Dolby Vision metadata" cannot run without one.
            text += f" · {self.rpu_reason()} (base layer)"
        elif profile not in (None, 5) and not self.setup.dolby_vision:
            text += " · RPU off (base layer)"
        if self.setup.input_range != "auto":
            text += f" · read as {picture_status.RANGE_NAMES[self.setup.input_range]}"
        return [picture_status.input_line(params, track, codec, window.input_container(), window.hwdec),
                INDENT + text]

    def tone_line(self):
        """The tone-mapping stage for the Processing section; for SDR video on an
        HDR output, what the SDR-to-HDR conversion does ('' for SDR output)."""
        if self.source() == "sdr":
            return self.sdr_line(peak_said=True)
        target = self.output_target()
        mapper = self.tone_mapper()
        dv = self.rpu_applied()     # local_tone.rpu_applied
        key = self.setup.tone_curve if self.setup.tone_curve in TONE_CURVES else "auto"
        running = picture_status.tone_pass(self.passes)
        if running is not None:     # libplacebo's pass names the curve it runs
            name = next((label for k, label in TONE_CURVES.items() if k.replace(".", "") == running.curve),
                        running.curve)
            used = running.curve
        else:                       # before vo-passes answers: the curve Auto uses, as the Tone curve row says it
            used = mpv_curve(self.setup, self.tone_source())
            used = AUTO_CURVE if used == "auto" else used
            name = TONE_CURVES[used]
        # What the curve is fitted to: Dolby Vision L1, HDR10+, the measured peak or static HDR10.
        parts = [f"Auto · {name}" if key == "auto" else name,
                 picture_status.tone_metadata(self.window.video_params, self.passes, used, dv,
                                              self.setup.tone_peak_detect, self.scene_ahead_used())]
        if self.setup.tone_contrast:
            parts.append(f"contrast recovery {contrast_label(self.setup.tone_contrast)}")
        curve = " · ".join(p for p in parts if p)
        return picture_status.tone_line(self.window.video_params, target, mapper, curve, dv, self.passes)

    def scene_line(self, tone=None):
        """The current scene's Dolby Vision L1 peak, whether and to what it is tone mapped, and the trim,
        under the Tone mapping line of the I overlay ('' unless the RPU of a decoded frame is applied: not before the
        first frame, and not with Base layer, where the decoder still reports the L1). `tone`: the Tone mapping
        line it goes under (None: tone_line's); where that names the L1 this line does not again."""
        if self.source() == "sdr" or self.rpu() != "applied":
            return ""
        return picture_status.scene_line(self.window.video_params, self.output_target(), self.tone_mapper(), True,
                                         self.passes, self.tone_line() if tone is None else tone)

    def output_target(self):
        """The target the Output line describes (output_lines: only while a file is loaded; a target kept
        after the renderer was lost is not shown there), which the Processing lines name as "the output"."""
        return (self.target or {}) if self.window.loaded else {}

    def tone_mapper(self):
        """Who maps HDR video: 'player' (to the target peak), else the HDR output's
        Tone mapping by ('display', 'display-dynamic'); a manual peak is the player's."""
        target = self.target or {}
        if target:
            out_hdr = target.get("gamma") in picture_status.OUTPUT_HDR
        else:
            out_hdr = curve_in_use(self.setup, self.info) is False
        return self.setup.tone_mapper if out_hdr and not self.setup.peak else "player"

    def gamut_line(self):
        """The gamut step for the Processing section ('' when the primaries match).
        SDR video on an HDR output: the SDR line already says how its colours go
        into the wider container."""
        if not self.window.loaded or not self.target:
            return ""
        if self.source() == "sdr" and self.target.get("gamma") in picture_status.OUTPUT_HDR:
            return ""
        return picture_status.gamut_line(self.window.video_params, self.target, self.passes)

    def output_line(self):
        """'Output: HDR10 · PQ BT.2020 · 1000 nits · 10-bit' ('' before mpv reports a target); the depth is
        the display's when it has fewer bits than the swapchain (picture_status.depth_label)."""
        if not self.window.loaded or not self.target:
            return ""
        return picture_status.output_line(self.status()[0], self.target, self.window.swapchain_format,
                                          self.window.output_depth)

    def output_lines(self):
        """'Output: …' (target, swapchain, range), the display with its refresh
        rate, then any warning output_summary raises."""
        short, long = self.status()
        hz = picture_status.refresh_text(self.window.display_fps, self.window.refresh_rate_now())
        loaded = self.window.loaded
        # The display's peak where the Output line gives the same one (the target's): said once
        said = bool(loaded and self.info is not None and self.info.calibrated_max_nits
                    and picture_status.output_names(self.target, self.info.calibrated_max_nits))
        display = display_summary(self.info, said) if self.info is not None else "Display: unknown"
        display = display.replace("HDR calibration profile", "calibrated")   # fits a TV line
        lines = [picture_status.output_line(short, self.target if loaded else None,
                                            self.window.swapchain_format if loaded else "",
                                            self.window.output_depth if loaded else None),
                 INDENT + display + (f" · {hz}" if hz else "")]
        # The tone-mapping detail moved to Processing; the display line is above.
        lines += [INDENT + line for line in long.split("\n")[1:]
                  if not line.startswith(("peak ", "tone mapping:", "tone-mapped by", "Display:", "SDR in HDR",
                                          "SDR expanded"))]
        return lines
