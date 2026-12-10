# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Motion in the player (luxacris.motion): its state and rate polls, video sync, and the audio and
subtitle delays sent with it."""
from dataclasses import dataclass, replace
import functools
import os
from pathlib import Path
import re
import statistics
import time

from PySide6.QtCore import QTimer

from . import motion, motion_rate, picture_status, quality_tiers
from . import sharpen as sharpener
from .config import MOTION_AUTO, MOTION_LEVELS, MOTION_MODES, MOTION_RATE_SETTING, PIPELINE
from .display_mode import CADENCE_TOLERANCE, rate_label
from .picture_status import Reason

# Motion (luxacris.motion): its status before the video and the rendered size are known. Why Motion does not run
# is a Reason, its short form the row's (PlayerWindow._motion_setting).
MOTION_WAITING = "Off · waiting for the picture size"
WAITING = Reason("waiting for the picture size", "…")
# frames faster than the refreshes, neither form fits this GPU: the level's name, then this, as status
FASTER_SLOW = Reason("frames skipped: faster than this GPU", "faster than this GPU")
MOTION_NAMES = {level: name for name, level in MOTION_LEVELS.items()}
STEPPED = ("partial", "smooth")           # the modes with pictures per second (motion_rate)
# The Motion page's Auto tip before there is an answer for this video.
AUTO_HERE = "Auto gives Remove judder where this display shows the video's frames for uneven times, else Off."
AUTO_SWITCH = "Turning Motion on or off, or picking a mode, takes Auto's place; picking Auto brings it back."
MOTION_DEFAULT_TIP = "Auto by default."
NOT_FASTER = "the display is not faster than the video"
NOT_15 = "the display is not 1.5 times the video's rate"
EVEN_ALREADY = "every frame is already shown for the same time"
# Why a mode cannot help for this video, as its greyed choice on the Motion page says it (design 10 R6)
EVEN_DONE = Reason(f"Not needed: {EVEN_ALREADY}", "Frames already even")
DISPLAY_NOT_FASTER = Reason(f"Not needed: {NOT_FASTER}", "Display not faster")
DISPLAY_UNDER_15 = Reason(f"Not needed: {NOT_15}", "Display under 1.5× the video")
OVER_4_FRAMES = Reason("Frames skipped: more than 4 frames a refresh", "Over 4 frames a refresh")
# Frames faster than the refreshes (docs/plugins/motion.md, "Frames faster than the refreshes"): between
# motion.FASTER[0] and [1] video frames a refresh Partial and Smooth show one picture a refresh, every frame used
# (EVERY_FRAME), the lighter form where the full one does not fit this GPU (LIGHTER); in motion.OVER's ranges
# (2 to 4 frames a refresh, short of whole ratios) the lighter form, evened out but with some
# frames never shown (OVER_SHOWN: one in every two refreshes at 2.5, one or two a refresh at 3.5); above them
# frames are skipped (OVER_4).
EVERY_FRAME = "every frame used"
OVER_SHOWN = "evened out, some frames not shown"
LIGHTER = "lighter for this GPU"
OVER_4 = Reason("frames skipped: more than 4 frames a refresh", "over 4 frames a refresh")
NO_NEXT = Reason("frames skipped: this mpv build does not pass every frame to Motion", "not with this mpv build")
OVER_SIZE_OFF = Reason("frames skipped: not above 3840×2160 at over 2 frames a refresh", "not above 3840×2160")
EVERY_FRAME_PATCH = "libplacebo-0021"     # mpv_build.MARKS: the frames ahead rendered through the stages before Motion
# The frames after the picture libplacebo renders and mpv maps at most (PL_MAX_FRAMES_AHEAD): Motion's form's
# (FORM_AHEAD), and after each of them those the stages before Motion read themselves (frames_read_ahead). Where
# they come to more, the frames mpv skips would reach Motion without those stages' frames ahead, so the form is off
# (_motion_faster_blocked), naming the stages (BEFORE_STAGES).
MOST_AHEAD = 3
FORM_AHEAD = {motion.FULL: 1, motion.LIGHTER: 1, motion.OVER2: 2, motion.OVER3: 3}
BEFORE_STAGES = {"denoise": "Denoise", "restore": "Restore", "deband": "Deband", "chroma": "Chroma",
                 "custom": "your shaders", "custom_double": "your shaders", "custom_scaled": "your shaders"}
# The surfaces a hardware decoder with a fixed pool (a native one: not a copy-back decoder, nor Vulkan Video, whose
# pool grows) needs beyond its own, by the frames ahead mpv maps (2 or 3): mpv's own count once Motion's shader is
# loaded, the frames the video output may hold (2 x (1 + the frames ahead) - 1) and 3 in flight. mpv makes the pool
# when decoding starts, before Motion's shader is loaded (6 then), so the player sets hwdec-extra-frames
# (_motion_pool).
POOL = {2: 8, 3: 10}
# The line both forms are judged against (design 11.17, "Frames faster than the refreshes"): the whole frame's
# mean render at or under this share of a refresh, the measured edge (0.94-0.96 of a refresh at 120 Hz, both
# APIs and sizes) less quality_tiers.MOTION_MARGIN; FULL_UP_TO: the largest output the full form starts at
# where Fit to this GPU's cache has no reading of it (on the reference GPU the line falls between 1920x1080
# and 3840x2160 on both APIs).
FASTER_LINE = 0.85
FULL_UP_TO = 1920 * 1080
# libplacebo's line on the time a shader took to compile or translate ("Spent 1976.399 ms translating HLSL to DXBC
# (slow!)"): the render waited meanwhile (MotionMixin._motion_fit_reading).
STALL = re.compile(r"\bSpent [0-9.]+ ms ")
# A shader's binds of the frames after the picture at a plane's stage: NEXT_LUMA (1), NEXT2_CHROMA (2), ...
NEXT_BIND = re.compile(r"^\s*//!BIND\s+NEXT([23]?)_(\w+)\s*$", re.MULTILINE)


AUTO_ON = "Auto gives Remove judder here: {why}, and at {hz} the video's frames show for uneven times."
AUTO_ON_WHY = {'none': "this display has no mode at the video's {fps} or a whole multiple of it",
               'refused': "this display's {mode} mode for the video's {fps} could not be used",
               'left': "this display's mode was set outside the player",
               'held': ("another player window has changed the refresh rate, so this display's {mode} mode for the "
                        "video's {fps} is not used")}
AUTO_OFF = 'Auto gives Off here: {why}.'
AUTO_OFF_WHY = {'fits': "this display has a {mode} mode for the video's {fps}",
                'even': "at {hz} every frame of the video's {fps} already shows for the same time",
                'slower': "at {hz} the display is not faster than the video's {fps}",
                'unread': "this display's modes could not be read",
                'hz': "the rate this display runs at is not known",
                'rate': "the video's frame rate is unknown or variable"}


@dataclass(frozen=True)
class AutoAnswer:
    """Motion's automatic level and the display and video rates that explain it."""
    level: str | None = None
    why: str = ''
    rate: float = 0.0
    hz: int = 0
    mode: int = 0
    exact: float = 0.0

    def line(self, rule, fps):
        """The Motion page's reason for this answer, or the rule while it is pending."""
        values = {'fps': fps, 'hz': rate_label(self.hz, self.exact) if self.hz or self.exact else '',
                  'mode': rate_label(self.mode) if self.mode else ''}
        if self.level == 'even':
            if self.why == 'cadence':
                return (f"Auto gives Remove judder here: at {values['hz']} the frames of this {fps} video "
                        "show for uneven times.")
            return AUTO_ON.format(why=AUTO_ON_WHY[self.why].format(**values), **values)
        if self.level == 'off':
            return AUTO_OFF.format(why=AUTO_OFF_WHY[self.why].format(**values))
        return rule


def auto_answer(rate, hz=None, *, match='cadence', desktop=0, mode=0):
    """Motion's Auto at the playback and display rates. Match supplies its mode and whether it can use it."""
    if not rate:
        return AutoAnswer('off', 'rate')
    if match in ('fits', 'unread'):
        return AutoAnswer('off', match, rate, desktop, mode)
    if not hz:
        return AutoAnswer('off', 'hz', rate)
    if motion.has_new_pictures('even', hz, rate):
        return AutoAnswer('even', match, rate, desktop, mode, hz)
    slower = motion.vsyncs_per_frame(hz, rate) < 1 - CADENCE_TOLERANCE
    return AutoAnswer('off', 'slower' if slower else 'even', rate, desktop, exact=hz)


@dataclass(frozen=True)
class MotionPlan:
    """What Motion does for this video (PlayerWindow.motion_plan): the mode that runs (Remove judder in
    Partial's or Smooth's place when every step was too slow on this GPU), its step (motion_rate.Step,
    Partial and Smooth), why it differs from the choice (`why`), or why it is off (`off`) or not
    needed (`not_needed`). `faster`: frames faster than the refreshes, the form that runs (motion.FULL,
    motion.LIGHTER, motion.OVER2 or motion.OVER3)."""
    level: str
    step: object = None
    why: str = ""
    off: str = ""
    not_needed: str = ""
    faster: int = 0
    matched: bool = False       # at Match the display to the video's mode, Motion off or Remove judder chosen


def faster_shown(plan):
    """The status's and row's start where the frames come faster than the refreshes: 'Smooth · every frame
    used', ', lighter for this GPU' after it for the lighter form, 'Smooth · evened out, some frames not shown'
    in motion.OVER's ranges; at Match's mode (plan.matched) 'Every frame used' ('Evened out, …')."""
    said = OVER_SHOWN if plan.faster in motion.OVER else EVERY_FRAME
    shown = said.capitalize() if plan.matched else f"{MOTION_NAMES[plan.level]} · {said}"
    return shown + (f", {LIGHTER}" if plan.faster == motion.LIGHTER else "")


def motion_offered(hz, fps, speed=1.0):
    """Partial's and Smooth's steps for a video at `fps` and `speed` on a display at `hz` (highest first):
    motion_rate.steps, or where frames come faster than the refreshes (motion.faster_runs: motion.FASTER's and
    motion.OVER's ranges) the display's own rate alone (one picture a refresh)."""
    offered = motion_rate.steps(hz, fps, speed)
    if not offered and hz and fps and motion.faster_runs(hz, fps, speed):
        offered = [motion_rate.Step(float(hz), 1, float(hz) / (float(fps) * max(float(speed), 1e-6)))]
    return offered


def faster_off(params):
    """Why the frames faster than the refreshes cannot reach Motion as the chain renders them for this video
    (`params`, mpv's video-params), else '': libplacebo renders no frame ahead for a picture turned by 90°."""
    params = params if isinstance(params, dict) else {}
    if str(params.get("rotate") or 0) in ("90", "270"):
        return Reason("frames skipped: not for a video turned by 90° yet", "not for a turned video")
    return ""


@functools.lru_cache(maxsize=64)
def _read_ahead(path, stamp):
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    return max((int(n or 1) for n, plane in NEXT_BIND.findall(text) if plane != "OUTPUT"), default=0)


@functools.lru_cache(maxsize=64)
def _reads_output(path, stamp):
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return any(plane == "OUTPUT" for _, plane in NEXT_BIND.findall(text))


def reads_output_ahead(path):
    """Whether the shader at `path` reads frames after the picture at the output stage (its NEXT_OUTPUT to
    NEXT3_OUTPUT): mpv then asks libplacebo for no next frame rendered ahead (mpv 0015), and libplacebo says
    nothing. False for a file that cannot be read."""
    try:
        stat = os.stat(path)
    except OSError:
        return False
    return _reads_output(os.path.normcase(os.path.abspath(path)), (stat.st_mtime_ns, stat.st_size))


def frames_read_ahead(path):
    """How many frames after the picture the shader at `path` reads at a plane's stage (its NEXT_<plane>,
    NEXT2_<plane> or NEXT3_<plane>), 0 for none or a file that cannot be read."""
    try:
        stat = os.stat(path)
    except OSError:
        return 0
    return _read_ahead(os.path.normcase(os.path.abspath(path)), (stat.st_mtime_ns, stat.st_size))


class MotionMixin:
    """Motion in the player. A part of PlayerWindow (app.py)."""

    # ---------------------------------------------------------------- Motion (luxacris.motion)
    MOTION_POLL_MS = 1000
    MOTION_SETTLE_S = 1.5    # mpv enters display sync about 0.5 s after a start, a seek or a sync change
    # Too slow (docs/plugins/motion.md): at MOTION_SLOW_POLLS polls in a row mpv's
    # estimated-display-fps is below MOTION_SLOW_SHARE of display-fps, and vo-delayed-frame-count rose
    # since the poll before or mpv paces the frames by that estimate (vsync-ratio x the video's rate x the
    # speed within MOTION_PACED_MATCH of it: once its last refreshes are steady mpv paces frames by its estimate,
    # vo.c check_estimated_display_fps, and no frame counts as late any more; measured on Vulkan within the match,
    # with sound and without; with sound mpv's catch-up drops follow the estimate in a lasting shortfall too).
    # Without sound mpv paces a stall at the display's rate; with it, its pace comes back through the
    # estimate's band within about one poll, so a stall's run stays short. The estimate counts only once
    # MOTION_VSYNC_SAMPLES refreshes at the display's rate and sync passed since Motion started or anything
    # changed (where mpv shows fewer, the estimate holds older refreshes longer; the measurements include that).
    # Measured (motion.md, Limits): a 1 s stall gives at most 1 such poll in a row, a 4 s one 5, a GPU that
    # cannot keep up 21 or more.
    MOTION_SLOW_SHARE = 0.9
    MOTION_SLOW_POLLS = 8
    MOTION_PACED_MATCH = 0.05
    # A step down that leaves Motion off is checked (motion.md, A GPU that cannot keep up): the median of
    # MOTION_CHECK_POLLS counted polls after it must reach MOTION_SLOW_SHARE of display-fps, or rise by
    # MOTION_GAIN_SHARE of it over the first step's polls; else the shortfall is there without Motion, and the
    # steps are undone. Measured (motion.md, Limits): film at 3840x2160 and 300 or 420 fps on 120 Hz showed
    # 53-56 and 38-39 refreshes a second with Motion off, 55-56 and 39-40 with its forms; MOTION_GAIN_SHARE (6
    # of 120) is twice the widest spread seen with Motion off in one renderer (53-56). The check keeps display
    # sync (motion_sync_mode): mpv's estimate stands still without it. Its reads count once MOTION_VSYNC_SAMPLES
    # refreshes at the share mpv showed before the step have passed, as sooner they still hold Motion's own;
    # MOTION_CHECK_FLOOR of the display's rate at least, which bounds the wait (34.8 s at 120 Hz, the lowest
    # share measured with Motion 39 of 120). The step itself keeps display sync too where a check may follow
    # (_motion_rate_reply), so mpv never gets the viewer's sync between the step and the check.
    MOTION_CHECK_POLLS = 3
    MOTION_CHECK_FLOOR = 0.25
    MOTION_GAIN_SHARE = 0.05
    MOTION_VSYNC_SAMPLES = 1000
    STALL_READS = 2

    def _motion_rate_reset(self):
        """mpv's mean refresh interval holds older history: its reports count after one window, MOTION_VSYNC_SAMPLES
        refreshes shown: at the display's rate, or during the check after a step at the share mpv showed before
        it (MOTION_CHECK_FLOOR at least)."""
        hz = self._motion_rates()[0] or 60.0
        shown = 1.0
        check = self._motion_check
        if check is not None and check[0] in self._motion_from:
            shown = min(max(self._motion_from[check[0]][0], self.MOTION_CHECK_FLOOR), 1.0)
        self._motion_rate_after = time.monotonic() + self.MOTION_SETTLE_S + self.MOTION_VSYNC_SAMPLES / (hz * shown)
        self._motion_late = []
        self._motion_delayed, self._motion_delayed_rose = None, False

    def _init_motion(self):
        """Motion's state on a new window (PlayerWindow.__init__)."""
        # Motion: whether its shader is in glsl-shaders, why it is not, the (width, height, signal)
        # it was made for, a failure, mpv's display-sync-active while Motion asks for display sync
        # (None: not known yet), the options and video-sync last sent, and the seek epoch.
        # motion_runs: the MotionPlan that runs (player_motion), None while Motion does not run.
        # motion_slow: the (width, height, mode, display rate the steps divide (motion_display_hz), lowest
        # rate too slow or 'even': Remove judder too) at which mpv showed the GPU cannot keep up (this
        # file); _motion_late: the polls in a row at which mpv showed too few refreshes, and delayed
        # frames or frames paced by that estimate; _motion_rate_after: when its
        # reports count again; _motion_delayed: mpv's delayed-frame count at the last poll,
        # _motion_delayed_rose: whether it rose since the one before; _motion_ratio: mpv's vsync-ratio at it
        # (the refreshes it paces a frame for).
        # motion_auto: Motion follows Auto (config.MOTION_AUTO), the level in effect the one it gives
        # (motion_default); _motion_defaulting: Auto itself is putting that level in place (_motion_follow_default)
        self.motion_auto = False
        self._motion_defaulting = False
        self.motion_running = False
        self.motion_status = ''
        self.motion_key = None
        self.motion_runs = None
        self.motion_failed = False
        self.motion_slow = None
        # motion_fit: Fit to this GPU's cap on Partial's and Smooth's pictures a second, (width, height, mode,
        # motion_display_hz, rate, the rate found too slow), its own beside Motion's too-slow state
        # (player_fit._tier_motion_down); only while Fit is on Auto
        self.motion_fit = None
        # frames faster than the refreshes: the form for this file by (size, display rate, video rate)
        # (motion.FULL, motion.LIGHTER, 0: off, too slow), from Fit to this GPU's cache and the step-downs, the
        # readings in a row over the line (player_motion.FASTER_LINE), and when mpv last said a shader held the render
        self._motion_forms = {}
        self._motion_over = []
        self._motion_stall_at = float("-inf")
        self._motion_blocked = ""           # why a stage before Motion keeps it from every frame (player_motion)
        self._motion_plane_ahead = 0        # the frames after the picture the stages before Motion read themselves
        self.motion_off = ""                # why Motion is off whatever the display's rate (player_shaders)
        self.motion_skips = False           # neither form for faster frames keeps up here: frames skipped
        self._motion_late = []
        self._motion_rate_after = 0.0
        # The too-slow rule's steps for this file: _motion_from, by _motion_where, the polls' median and the
        # forms and motion_slow before its first step there; _motion_check, while a step left Motion off,
        # (where, the writer of the step's cache entry, the log's function, the name of what ran) and
        # _motion_checked its polls; _motion_shown, by _motion_where, the share of the refreshes mpv showed
        # with Motion off where that was no more than with it (the rule's line is MOTION_SLOW_SHARE of it
        # there, and a step at that line stays unchecked).
        self._motion_from = {}
        self._motion_check = None
        self._motion_checked = []
        self._motion_shown = {}
        self._motion_run = None             # (motion_key, level) while it runs: a change restarts the reads
        self._motion_delayed = None
        self._motion_delayed_rose = False
        self._motion_ratio = None
        self._motion_wants_sync = False
        self.motion_sync_active = None
        self._motion_sync_after = 0.0       # display-sync-active replies before this are not a verdict
        self._sent_video_sync = None
        self._screen_lag_sent = 0.0         # the screen's share in the audio delay last sent (screen_lag)
        self._motion_epoch = 1
        self._motion_timer = QTimer(self)
        self._motion_timer.setInterval(self.MOTION_POLL_MS)
        self._motion_timer.timeout.connect(self._motion_poll)

    def _forget_video_motion(self):
        """A new file, or none (_forget_video): Motion's sync, speed and forms for the last file."""
        self.motion_sync_active, self.motion_slow, self.motion_fit = None, None, None
        self._motion_forms, self._motion_over = {}, []
        self._motion_from, self._motion_check, self._motion_checked, self._motion_shown = {}, None, [], {}
        self._motion_rate_reset()

    def _motion_level(self):
        return MOTION_LEVELS[self.motion.currentText()]

    # -- Auto (config.MOTION_AUTO): the player's default, the level it gives in effect
    def set_motion_choice(self, name):
        """Motion's choice: a level of config.MOTION_LEVELS, in effect as it is, or Auto: the level the player's
        default gives for this video and display (motion_default), followed as they change (motion_default_changed).
        A level chosen anyhow (a menu, a preset, a video's own choices) ends Auto, as any choice is kept (the Local
        Player: during a video for that video, local_film); a mode chosen is the one the switch turns on again, also
        the level Auto had put in effect (the list's signal does not come then). Auto picked while its answer is not
        known yet (nothing playing, a video's rate not settled) puts Off meanwhile: a level chosen before it is none
        of Auto's, so the first video keeps Off until Auto answers; picked again while it is chosen, Auto's own level
        stays meanwhile."""
        picked = name == MOTION_AUTO and not self.motion_auto
        self.motion_auto = name == MOTION_AUTO
        if self.motion_auto:
            if picked and self.motion_default() is None:
                self._motion_put(MOTION_NAMES["off"])
            self._motion_follow_default()
            return
        if name in MOTION_MODES:
            self.motion_mode = name
        self.motion.setCurrentText(name)

    def _motion_chosen(self, _name):
        """The level in effect changed (the Motion list's signal, before anything that follows it): unless Auto put
        it there, it was chosen, and Auto ends."""
        if not self._motion_defaulting:
            self.motion_auto = False

    def _browser_auto_answer(self):
        rate = self.picture_rate()
        if not self.loaded or not rate.settled:
            return AutoAnswer()
        fps = rate.fps if not rate.estimated else None
        return auto_answer(fps * self.speed.value() if fps else None, self.motion_display_hz())

    def motion_default(self):
        """Auto at the rate this window renders, or None until the video rate is known."""
        refresh = self._match_feature()
        return refresh.motion_default() if refresh is not None else self._browser_auto_answer().level

    def motion_default_changed(self):
        """What Auto gives may have changed (the video's rate, the display or its modes): followed once the event
        loop turns, as the caller may be deciding the display's mode."""
        QTimer.singleShot(0, self, self._motion_follow_default)

    def _motion_follow_default(self):
        """While Motion follows Auto, the level in effect is the one it gives; while that is not known (a video's
        rate not settled yet), the level Auto gave last stays, so a queue's next video on the same display shows no
        other one meanwhile (a level chosen before Auto went Off when Auto was picked: set_motion_choice). The
        list's own signal sets the picture again."""
        level = self.motion_default() if self.motion_auto else None
        if level is not None:
            self._motion_put(MOTION_NAMES[level])

    def _motion_put(self, name):
        """Auto's own change of the level in effect (`name`), which is no choice (_motion_chosen)."""
        if name == self.motion.currentText():
            return
        self._motion_defaulting = True
        try:
            self.motion.setCurrentText(name)
        finally:
            self._motion_defaulting = False

    def motion_default_line(self):
        """The Motion page's line on Auto while Motion follows it (with AUTO_SWITCH), beside the line on the display's
        rate (motion_display_note); '' otherwise."""
        if not self.motion_auto:
            return ""
        refresh = self._match_feature()
        if refresh is not None:
            return f"{refresh.motion_default_line()} {AUTO_SWITCH}"
        answer = self._browser_auto_answer()
        pending = "Waiting for the video's frame rate." if self.video_params else AUTO_HERE
        fps = f"{self._rate_text(answer.rate)} fps"
        speed = self.speed.value()
        if answer.rate and speed != 1:
            fps += f" ({self._rate_text(answer.rate / speed)} fps at {speed:g}×)"
        line = answer.line(pending, fps)
        return f"{line} {AUTO_SWITCH}"

    def motion_auto_rule(self):
        """What Auto gives in this player: the tip of the Motion page's Auto row."""
        from .local_refresh import AUTO_RULE
        return AUTO_RULE if self._match_feature() is not None else AUTO_HERE

    def motion_tip(self):
        """Motion's tip with this player's default (the Post-processing row, its page, the hidden list)."""
        from .player_ui import MOTION_TIP
        from .local_refresh import AUTO_TIP
        return f"{MOTION_TIP} {AUTO_TIP if self._match_feature() is not None else MOTION_DEFAULT_TIP}"

    def motion_switch_on(self):
        """Whether the menus' Motion switch is on: it shows the setting (design 10 R2), Auto or a mode; its row's
        value says what runs. Turned off, Auto ends (set_motion_choice)."""
        return self.motion_auto or self._motion_level() != "off"

    # -- pictures per second (luxacris.motion_rate)
    def motion_cap(self):
        """The saved cap of Partial's and Smooth's pictures a second; None: the display's own rate."""
        return motion_rate.read_cap(self.settings.value(MOTION_RATE_SETTING))

    def set_motion_cap(self, cap, apply=True):
        """Save the cap (0 or None: none) and show its step."""
        cap = motion_rate.read_cap(cap)
        if cap == self.motion_cap():
            return
        if cap is None:
            self.settings.remove(MOTION_RATE_SETTING)
        else:
            self.settings.setValue(MOTION_RATE_SETTING, cap)
        if apply:
            self.apply_picture()

    def motion_display_hz(self):
        """The display rate Partial's and Smooth's steps divide: the rate it runs at (the Local Player:
        the one it switches to for them in full screen)."""
        refresh = self._match_feature()
        target = refresh.motion_target_hz() if refresh is not None else None
        return target or self._motion_rates()[0]

    def motion_asks_display(self):
        """Whether Motion's mode may ask the display for a rate (the Local Player's local_refresh): not
        while it is off, follows Auto (which never changes the display), Compare shows the original, or Motion
        is off here whatever the display's rate (motion_off: too slow, failed, linear light, the size, a shader
        that could not be written)."""
        return (self._motion_level() != "off" and not self.motion_auto and not self.compare.isChecked()
                and not self.motion_failed and not self.motion_off)

    def motion_wish(self, speed=None):
        """What Motion asks of the display at `speed` (the Local Player: the speed at the file's start;
        None: the current one): 'highest' (Partial and Smooth, where a step is offered there and the cap
        leaves one), 'multiple' (Remove judder, also in Partial's or Smooth's place when every step was too
        slow on this GPU) or None."""
        if not self.motion_asks_display():
            return None
        _, fps, now = self._motion_rates()
        speed = now if speed is None else speed
        if fps is not None and fps * speed < 2:
            return None                                           # still frames
        if self._motion_level() == "even":
            return "multiple"
        offered = self.motion_steps(speed)
        step = motion_rate.resolve(offered, self.motion_cap())
        if step is None:
            return None
        slow = self.motion_too_slow()
        if slow == "even":
            return None                                           # Remove judder too: Motion is off
        if slow is not None and not [s for s in offered if s.rate <= step.rate and s.rate < slow * (1 - 1e-6)]:
            return "multiple"                                     # Remove judder in its place
        return "highest"

    def motion_matched_hold(self):
        """Match holds the video's mode with Even motion at faster speeds enabled."""
        refresh = self._match_feature()
        return refresh is not None and refresh.holds_video_rate()

    def motion_hold_changed(self):
        """Match's hold on the video's mode started or ended (motion_matched_hold): the picture is set again."""
        QTimer.singleShot(0, self, self.apply_picture)

    def _motion_may_match(self):
        """Whether the frames-faster forms may run at Match's mode (docs/plugins/motion.md, "Display rate"):
        Motion off or Remove judder chosen (Partial and Smooth take the display's highest mode), not Compare,
        and the display held at the video's mode (motion_matched_hold)."""
        return (self._motion_level() in ("off", "even") and not self.compare.isChecked()
                and self.motion_matched_hold())

    def _motion_matched(self):
        """_motion_may_match, with the video at this speed in motion.FASTER's or motion.OVER's frames a refresh
        of the display's rate (a whole ratio or more than 4: mpv's skipping, as without Motion)."""
        if not self._motion_may_match():
            return False
        hz, fps, speed = self._motion_rates()
        return bool(hz and fps) and motion.faster_runs(hz, fps, speed)

    def _motion_matched_plan(self, size, hz, fps, speed):
        """MotionPlan at Match's mode (_motion_matched): the form for frames faster than the refreshes, one
        picture a refresh as Smooth's there, whatever Pictures per second's cap (Partial's and Smooth's)."""
        step = motion_rate.Step(float(hz), 1, float(hz) / (float(fps) * max(float(speed), 1e-6)))
        return replace(self._motion_faster_plan("smooth", step, size, hz, fps, speed), matched=True)

    def _motion_wakes(self):
        """Whether a change of the size, the rates or the sync can change what Motion does: a mode chosen,
        Motion running, or its forms possible at Match's mode."""
        return self._motion_level() != "off" or self.motion_running or self._motion_may_match()

    def motion_steps(self, speed=None):
        """Partial's and Smooth's steps for this video (motion_offered) at `speed` (None: the current one),
        highest first."""
        _, fps, now = self._motion_rates()
        return motion_offered(self.motion_display_hz(), fps, now if speed is None else speed)

    def motion_display_note(self):
        """What the display is doing for Motion."""
        refresh = self._match_feature()
        return refresh.motion_note(self._motion_level()) if refresh is not None else ""

    def motion_menu(self):
        """The Motion pages' state (player_ui.picture_rows): why a mode cannot help for this video
        ({name: reason}; greyed), the Pictures per second row's value and the page's steps."""
        hz, fps, speed = self._motion_rates()
        target = self.motion_display_hz()
        known = bool(self.video_params) and target is not None and fps is not None
        why = {}
        offered = motion_offered(target, fps, speed) if known else []
        if known:
            if hz is not None and not motion.has_new_pictures("even", hz, fps, speed):
                faster = motion.vsyncs_per_frame(hz, fps, speed) > 1.01
                why[MOTION_NAMES["even"]] = EVEN_DONE if faster else DISPLAY_NOT_FASTER
            if not offered:
                faster = motion.vsyncs_per_frame(target, fps, speed) > 1.01
                frames = motion.frames_per_refresh(target, fps, speed)
                over = frames >= motion.FASTER[1] and abs(frames - round(frames)) > 0.02
                why[MOTION_NAMES["partial"]] = why[MOTION_NAMES["smooth"]] = (
                    OVER_4_FRAMES if over else DISPLAY_UNDER_15 if faster else DISPLAY_NOT_FASTER)
        cap = self.motion_cap()
        chosen = motion_rate.resolve(offered, cap)
        slow = self.motion_too_slow()
        steps = []
        for step in offered:
            too_slow = slow == "even" or (slow is not None and step.rate >= slow * (1 - 1e-6))
            steps.append({"title": motion_rate.label(step), "label": motion_rate.rate_text(step.rate),
                          "checked": step == chosen,
                          "rate": step.rate, "enabled": not too_slow,
                          "tip": "Too slow on this GPU at this size" if too_slow else ""})
        plan = self.motion_runs if self.motion_running else None
        if plan is not None and plan.step is not None:
            value = motion_rate.label(plan.step)
        elif chosen is not None:
            value = motion_rate.label(chosen)
        elif offered:
            value = f"Off · capped at {motion_rate.rate_text(cap)} fps"
        else:
            value = motion_rate.cap_text(cap)
        if not known:
            line = "The steps show while a video plays."
        elif not offered:
            line = f"Off · {OVER_4}" if over else "Not needed · " + (NOT_15 if faster else NOT_FASTER)
        elif motion.faster_runs(target, fps, speed):
            made = ("evened out, some frames not shown" if motion.faster_form(target, fps, speed)[0] in motion.OVER
                    else "every frame used")
            line = (f"The video's frames come faster than the display's refreshes: one picture a refresh, {made} "
                    f"({motion_rate.cap_text(cap).lower()}).")
        else:
            line = (f"Each video takes the highest step up to your choice ({motion_rate.cap_text(cap).lower()}); "
                    f"fewer pictures a second take less of the GPU.")
        return {"why": why, "steps": steps, "rateValue": value, "rateLine": line,
                "auto": self.motion_default_line(), "autoTip": self.motion_auto_rule(), "tip": self.motion_tip(),
                "display": self.motion_display_note()}

    def motion_too_slow(self):
        """The lowest rate found too slow on this GPU for this size, mode and the display rate the steps
        divide (motion_display_hz; not the speed) ('even': Remove judder too), or None."""
        size = picture_status.video_rect(self.osd_dimensions)
        slow = self.motion_slow
        if slow is None or size is None or slow[:4] != (*size, self._motion_level(), self.motion_display_hz()):
            return None
        return slow[4]

    def motion_plan(self, level, size, hz, fps, speed):
        """MotionPlan for a mode at these rates: Partial and Smooth take the step the cap gives
        (motion_rate.resolve); a step found too slow on this GPU gives the next one down, then Remove
        judder, then off (motion_slow)."""
        slow = self.motion_slow[4] if self.motion_slow is not None else None
        why = ""
        if level in STEPPED:
            name = MOTION_NAMES[level]
            offered = motion_offered(hz, fps, speed)
            if not offered:
                faster = motion.vsyncs_per_frame(hz, fps, speed) > 1.01
                frames = motion.frames_per_refresh(hz, fps, speed)
                if frames >= motion.FASTER[1] and abs(frames - round(frames)) > 0.02:
                    return MotionPlan(level, off=OVER_4)
                return MotionPlan(level, not_needed=NOT_15 if faster else NOT_FASTER)
            cap = self.motion_cap()
            step = motion_rate.resolve(offered, cap)
            if step is None:
                capped = f"capped at {motion_rate.rate_text(cap)} fps"
                return MotionPlan(level, off=Reason(f"{capped}, below this video's lowest step "
                                                    f"({motion_rate.rate_text(offered[-1].rate)} fps)", capped))
            if motion.faster_runs(hz, fps, speed):
                return self._motion_faster_plan(level, step, size, hz, fps, speed)
            if slow is None:
                return self._motion_fit_plan(level, step, offered)
            lower = [s for s in offered if s.rate <= step.rate and s.rate < slow * (1 - 1e-6)] \
                if slow != "even" else []
            if lower:
                stepped = lower[0] != step
                return self._motion_fit_plan(level, lower[0], offered, f"{motion_rate.rate_text(slow)} fps too slow "
                                             f"on this GPU" if stepped else "")
            level, why = "even", f"{name} too slow on this GPU"
        if not motion.has_new_pictures("even", hz, fps, speed):
            faster = motion.vsyncs_per_frame(hz, fps, speed) > 1.01
            return MotionPlan(level, why=why, not_needed=EVEN_ALREADY if faster else NOT_FASTER)
        return MotionPlan(level, why=why)

    def _motion_fit_plan(self, level, step, offered, why=""):
        """Fit to this GPU's cap (motion_fit, design 11.20 "Motion's rate first") on the step left: the highest
        offered step from `step` down at or below it, else the lowest of them (Fit never changes Motion's mode;
        past the steps it steps the chain)."""
        fit = (self.motion_fit if self.motion_fit is not None and self.motion_fit[2] == level
               and self.gpu_fit_auto() else None)
        if fit is None or step.rate <= fit[4] * (1 + 1e-6):
            return MotionPlan(level, step, why)
        left = [s for s in offered if s.rate <= step.rate]
        under = [s for s in left if s.rate <= fit[4] * (1 + 1e-6)]
        chosen = under[0] if under else left[-1]
        return MotionPlan(level, chosen, why if chosen == step else
                          f"{motion_rate.rate_text(fit[5])} fps too slow on this GPU")

    # -- frames faster than the refreshes
    def _motion_next_frames(self):
        """Whether this mpv passes every frame to Motion's shader as the chain renders it (the player's build,
        mpv_build.MARKS)."""
        from . import mpv_build
        return mpv_build.carries(getattr(self.backend, "mpv_path", None), EVERY_FRAME_PATCH)

    def _motion_pool(self, plan):
        """Where `plan` runs with 2 or 3 frames ahead (its form's, FORM_AHEAD, and the stages' before Motion,
        _motion_plane_ahead; POOL) on a hardware decoder with a fixed pool (hwdec-current), its surfaces made
        larger for the frames ahead: hwdec-extra-frames set, mpv starts decoding again (once per mpv
        process; the Playback log says so). It stays for the files after. True when it was set."""
        need = POOL.get(FORM_AHEAD.get(getattr(plan, "faster", 0) or 0, 0) + self._motion_plane_ahead, 0)
        hw = self.hwdec or ""
        mpv = getattr(self.backend, "generation", 0)        # a new mpv process starts with mpv's own pool
        done = self.__dict__.get("_motion_pool_set", (mpv, 0))
        if (not need or done[0] == mpv and need <= done[1] or not hw or hw == "no"
                or hw.endswith("-copy") or hw.startswith("vulkan")):
            return False
        before = done[1] if done[0] == mpv and done[1] else 6        # mpv's own 6 in a new process
        self._motion_pool_set = (mpv, need)
        self.backend.set("hwdec-extra-frames", need)
        self._player_note(f"Motion: the hardware decoder keeps {need} frames beyond its own for the frames ahead "
                          f"({hw}; {before} before); decoding starts again")
        return True

    @staticmethod
    def _motion_faster_key(size, hz, fps, speed):
        return (int(size[0]), int(size[1]), round(float(hz), 3), round(float(fps) * float(speed), 3))

    def _motion_faster_plan(self, level, step, size, hz, fps, speed):
        """MotionPlan between motion.FASTER's frames a refresh (one picture a refresh, `step`): the form decided for
        this file at this size and rate (_motion_forms: Fit to this GPU's cache, the step-downs), else the full
        form up to FULL_UP_TO pixels and the lighter one above; in motion.OVER's ranges their one form
        (motion.faster_form); off where none fits this GPU, the mpv build does not pass every frame as the chain
        renders it, or for this video (faster_off), chain (_motion_faster_blocked) or a picture above
        motion.SOURCE_MAX in motion.OVER's ranges (OVER_SIZE_OFF) it cannot."""
        forms = motion.faster_form(hz, fps, speed)
        if not self._motion_next_frames():
            return MotionPlan(level, step, off=NO_NEXT)
        why = faster_off(self.video_params)
        if why:
            return MotionPlan(level, step, off=why)
        if self._motion_blocked:
            return MotionPlan(level, step, off=self._motion_blocked)
        if not motion.has_form(size[0], size[1], forms[0]):
            return MotionPlan(level, step, off=OVER_SIZE_OFF)
        form = self._motion_forms.get(self._motion_faster_key(size, hz, fps, speed))
        if form is None and len(forms) == 1:
            form = forms[0]
        if form is None:
            form = motion.FULL if size[0] * size[1] <= FULL_UP_TO else motion.LIGHTER
        if not form:
            return MotionPlan(level, step, off=FASTER_SLOW)
        return MotionPlan(level, step, faster=form)

    def _motion_faster_blocked(self, props):
        """Why the frames faster than the refreshes cannot reach Motion as this chain (`props`, as it is set) renders
        them, else '': the stages before Motion that read frames after the picture themselves read more than
        libplacebo renders beside Motion's form's (MOST_AHEAD; BEFORE_STAGES names them). Only where those frames
        come (Partial or Smooth chosen, in motion.FASTER's or motion.OVER's frames a refresh); apply_picture sets the
        picture again when it changes (_motion_blocked). Sets _motion_plane_ahead, the frames those stages read
        ahead (_motion_pool)."""
        self._motion_plane_ahead = 0
        hz, fps, speed = self._motion_rates()
        if not (self._motion_level() in STEPPED or self._motion_matched()) or not hz or not fps \
                or not motion.faster_runs(hz, fps, speed):
            return ""
        chain = props["glsl-shaders"]
        before = PIPELINE.index("motion")
        reads = [(stage, frames_read_ahead(path)) for path, stage in zip(chain, chain.stages)
                 if PIPELINE.index(stage) < before]
        self._motion_plane_ahead = max((n for _, n in reads), default=0)
        form = FORM_AHEAD[motion.faster_form(hz, fps, speed)[0]]
        if form + self._motion_plane_ahead <= MOST_AHEAD:
            return ""
        names = []
        for stage, n in reads:
            name = BEFORE_STAGES.get(stage, stage.capitalize())
            if n and name not in names:
                names.append(name)
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        return Reason(f"frames skipped: not with {listed} yet", f"not with {listed} yet")

    def _motion_target_matters(self, before, after):
        """Whether the output target changing from `before` to `after` changes Motion's picture: its shader takes
        the output's transfer (motion_key; off on a linear-light output). apply_picture judges again
        (_target_changed)."""
        return self._motion_level() != "off" and sharpener.transfer(before) != sharpener.transfer(after)

    def motion_faster_key(self):
        """(width, height, display rate, video rate) of the form for frames faster than the refreshes that runs,
        or None."""
        plan = self.motion_runs
        if not self.motion_running or plan is None or not plan.faster or self.motion_key is None:
            return None
        hz, fps, speed = self._motion_rates()
        return self._motion_faster_key(self.motion_key[:2], hz, fps, speed) if hz and fps else None

    def _motion_slow_key(self, parts, key):
        """Fit to this GPU's cache key (its parts `parts`, any Motion shader in them replaced by the lighter
        form's, and the display and video rates of motion_faster_key `key`) under which the lighter form found too
        slow is kept, or None."""
        if parts is None or key is None or self.motion_key is None:
            return None
        w, h, trc = self.motion_key
        rest = [s for s in parts.get("shaders") or () if not s.startswith("motion:")]
        lighter = f"motion:{motion.shader_name(w, h, trc, faster=motion.LIGHTER)}"
        return quality_tiers.key({**parts, "shaders": sorted(rest + [lighter]), "motion_too_slow": list(key[2:])})

    def _motion_faster_down(self, what, store=True):
        """The form for frames faster than the refreshes that runs is too slow on this GPU (`what`, for the
        Playback log): the lighter form in the full one's place, then off (frames skipped), for this file at
        this size and rate. A speed or rate change judges again. The lighter form found too slow is also kept in
        Fit to this GPU's cache (with Auto), as a stepped chain's step is: once separate plays found it so
        (quality_tiers.CONFIRM_PLAYS, within quality_tiers.STEPPED_S of each other; a play between where it ran
        without the verdict does not count it afresh), later files at this size and rate start with it off (_motion_cache_judge); one play under a
        load beside the player is not lasting. With `store` False the cache entry waits: the callable returned
        writes it (Motion's too-slow rule, once its check found the shortfall Motion's)."""
        key, plan = self.motion_faster_key(), self.motion_runs
        form = motion.LIGHTER if plan.faster == motion.FULL else 0      # the lighter and the over forms: off
        self._motion_forms[key] = form
        slow = self._motion_slow_key(self._tier_parts, key) if plan.faster == motion.LIGHTER else None

        def keep():
            if slow is not None and self.gpu_fit_auto():
                quality_tiers.cache().put(slow, quality_tiers.Costs(0.0), f"Motion's lighter form too slow at "
                                          f"{key[0]}x{key[1]}, {key[2]:g} Hz, {key[3]:g} fps",
                                          steps=("motion_too_slow",), over=True, play=self._tier_play)
        if store:
            keep()
        self._motion_over = []
        name = "Motion at the video's display mode" if plan.matched else MOTION_NAMES[plan.level]
        said = OVER_SHOWN if plan.faster in motion.OVER else EVERY_FRAME
        ran = name + f" ({said}{', lighter' if plan.faster == motion.LIGHTER else ''})"
        self.apply_picture()
        then = "the lighter form from now" if form else "off at this size and rate: frames skipped"
        self._player_note(f"Motion: {what} with {ran}, {then}")
        return keep

    def _motion_form_reduced(self):
        """Motion's form for frames faster than the refreshes runs below what this size starts with, by this GPU's
        readings (_motion_forms: Fit to this GPU's cache, the step-downs): the lighter form where the full one is
        the default, or none (frames skipped). Fit's step up is not taken beside it (_tier_up_off)."""
        if self.motion_skips:
            return True
        key = self.motion_faster_key()
        return (key is not None and self._motion_forms.get(key) == motion.LIGHTER
                and key[0] * key[1] <= FULL_UP_TO)

    def _motion_fit_reading(self, cost):
        """A reading of the whole frame (Fit to this GPU's, design 11.20) while the full form for frames faster than
        the refreshes runs: SLOW_READINGS in a row whose frame is over FASTER_LINE of a refresh step it to the lighter
        one (_motion_faster_down), the better of them written to Fit's cache. The lighter form is turned off only by
        Motion's too-slow rule (_motion_rate_reply); its readings go on to Fit's own steps. No reading counts within
        STALL_READS times the samples a reading averages of mpv's log saying libplacebo spent time on a shader (the
        render waits for it, and the renders' timers take that time in: measured on Direct3D 11, 148.8 ms a refresh
        against 6.1). True when the picture was set again."""
        key = self.motion_faster_key()
        frame = getattr(cost, "frame", None)
        if (key is None or not frame or not self.gpu_fit_auto() or not self._tier_measurable()
                or self.motion_runs.faster != motion.FULL):
            self._motion_over = []
            return False
        if self._render_stalled(key[2]):
            self._motion_over = []      # the reading's samples may hold the stall
            return False
        line = FASTER_LINE * 1000.0 / key[2]
        if frame <= line:
            self._motion_over = []
            return False
        # readings in a row at this size and rate only (a speed or rate change judges again)
        self._motion_over = [(k, c) for k, c in self._motion_over if k == key] + [(key, cost)]
        if len(self._motion_over) < self.SLOW_READINGS:
            return False
        best = min((c for _, c in self._motion_over), key=lambda c: c.frame)
        self._tier_store(best, again=True)
        self._motion_faster_down(f"the whole frame took {best.frame:.1f} ms a refresh, over {line:.1f} ms "
                                 f"({FASTER_LINE:.0%} of {1000.0 / key[2]:.1f} ms at {key[2]:g} Hz), at "
                                 f"{key[0]}x{key[1]}")
        return True

    def _motion_cache_judge(self, parts):
        """At the start of a form for frames faster than the refreshes (Fit to this GPU's cache key `parts`, its
        Auto): the whole frames measured before on this GPU with each form decide which runs, the full one where it
        is at or under FASTER_LINE of a refresh, else the lighter one (also where the lighter one is over the line
        and the full one not known), or off where separate plays found the lighter one too slow here
        (_motion_faster_down, quality_tiers.Cache.confirmed); without an entry the default by size stays
        (_motion_faster_plan). Once per file, size and rate. True when the form changed (the caller sets the
        picture again)."""
        key, plan = self.motion_faster_key(), self.motion_runs
        if (key is None or parts is None or key in self._motion_forms or not self.gpu_fit_auto()
                or plan.faster in motion.OVER):
            return False                # the over forms: one form there
        shaders = list(parts.get("shaders") or ())
        mine = [s for s in shaders if s.startswith("motion:")]
        if len(mine) != 1:
            return False
        rest = [s for s in shaders if s != mine[0]]
        w, h, trc = self.motion_key
        line = FASTER_LINE * 1000.0 / key[2]
        cache, measured = quality_tiers.cache(), {}
        for form in (motion.FULL, motion.LIGHTER):
            name = f"motion:{motion.shader_name(w, h, trc, faster=form)}"
            cost = cache.get(quality_tiers.key({**parts, "shaders": sorted(rest + [name])}))
            measured[form] = None if cost is None else cost.frame
        fits = {form: None if frame is None else frame <= line for form, frame in measured.items()}
        slow_key = self._motion_slow_key(parts, key)
        slow = (cache.get(slow_key, within=quality_tiers.STEPPED_S) is not None
                and cache.confirmed(slow_key))
        if fits[motion.FULL]:
            form = motion.FULL
        elif slow:
            form = 0
        elif fits[motion.FULL] is False or fits[motion.LIGHTER] is False:
            form = motion.LIGHTER
        else:
            form = plan.faster          # nothing measured before: the default by size
        self._motion_forms[key] = form
        if form == plan.faster:
            return False
        said = ", ".join(f"{'full' if f == motion.FULL else 'lighter'} {ms:.1f} ms" for f, ms in measured.items()
                         if ms is not None)
        if not form:
            self._player_note(f"Motion ({EVERY_FRAME}): off at {key[0]}x{key[1]}, frames skipped (the lighter form "
                             f"was too slow at this size and rate on this GPU before)")
            return True
        then = "the full form" if form == motion.FULL else "the lighter form"
        self._player_note(f"Motion ({EVERY_FRAME}): {then} at {key[0]}x{key[1]} (measured before on this GPU: "
                         f"{said}; the line {line:.1f} ms)")
        return True

    def _motion_log_line(self, line):
        """A line of mpv's output, or the text of one of libplacebo's log messages (player_events): one saying
        libplacebo spent time on a shader (STALL) marks a stall of the render for _render_stalled."""
        if STALL.search(line):
            self._motion_stall_at = time.monotonic()

    def _render_stalled(self, rate):
        """Whether a GPU time reading may take in a stall of the render: mpv said a shader held it (STALL) less
        than STALL_READS readings ago (quality_tiers.SAMPLES renders each, `rate` renders a second). Motion's
        step-down (_motion_fit_reading) and Fit to this GPU's own steps (_tier_reading) take no such reading."""
        return bool(rate) and time.monotonic() - self._motion_stall_at < self.STALL_READS * quality_tiers.SAMPLES / rate

    def _motion_rates(self):
        """(display rate, video rate, speed) Motion works between; None where not known. The video rate is
        the rate of the frames mpv hands the renderer: twice the container's while mpv deinterlaces."""
        hz, fps = self.display_fps, self.filtered_fps()
        hz = hz if isinstance(hz, (int, float)) and not isinstance(hz, bool) and hz > 0 else None
        fps = fps if isinstance(fps, (int, float)) and fps > 0 else None
        return hz, fps, self.speed.value()

    @staticmethod
    def _rate_text(rate):
        return f"{rate:.3f}".rstrip("0").rstrip(".")

    def _motion_value(self):
        """The Post-processing row value: the level that runs, or why it does not; while Motion follows Auto,
        'Auto' before a video and in Compare, 'Auto · …' while what it gives is not known, else 'Auto · ' and that
        value, 'Auto · off' where Auto gives Off (with what the forms for faster frames do at Match's mode: 'Auto ·
        off · every frame used', in the words the row has with Motion off)."""
        value = self._motion_level_value()
        if not self.motion_auto:
            return value
        if not self.video_params or self.compare.isChecked():
            return MOTION_AUTO
        if self.motion_default() is None:
            return f"{MOTION_AUTO} · …"
        if self._motion_level() == "off":
            return f"{MOTION_AUTO} · off" + ("" if value in ("", "Off") else f" · {value[:1].lower()}{value[1:]}")
        return f"{MOTION_AUTO} · {value}"

    def _motion_level_value(self):
        """_motion_value for the level in effect."""
        name = self.motion.currentText()
        if self._motion_level() == "off" and not self._motion_matched():
            return "Off"
        if self.compare.isChecked():
            return name         # the setting, as the other rows show theirs in Compare
        plan = self.motion_runs
        if self.motion_running and plan is not None and plan.faster:
            return faster_shown(plan)
        if self.motion_running and plan is not None:
            shown = MOTION_NAMES[plan.level] + (f" · {motion_rate.rate_text(plan.step.rate)} fps" if plan.step else "")
            return shown + (f" ({plan.why})" if plan.why else "")
        if self.motion_running or not self.video_params:
            return name
        # nothing runs: the row's words the decision gave with its status (_motion_setting); none before it
        return getattr(self.motion_status, "short", "")

    def _motion_follow(self):
        """The rendered size became known or changed: Motion's shader is made for it."""
        size = picture_status.video_rect(self.osd_dimensions)
        if not self._motion_wakes() or size is None:
            return
        if (self.motion_running and tuple(size) != tuple(self.motion_key[:2])) or self.motion_status == MOTION_WAITING:
            self.apply_picture()

    def _motion_rates_changed(self, settle=False):
        """The display rate, the video rate or the speed changed: what Motion can show changes, and mpv's
        refreshes from before were shown at the old rates: the too-slow rule's polls count afresh once its
        window has passed (_motion_rate_reset). A new display rate makes mpv sync to the display afresh: its
        reports wait for it to settle."""
        if settle:
            self._motion_sync_after = time.monotonic() + self.MOTION_SETTLE_S
        self._motion_rate_reset()
        if self.motion_auto and self.motion_default() not in (None, self._motion_level()):
            self.motion_default_changed()       # changing the effective level also applies the picture
        elif self._motion_wakes():
            QTimer.singleShot(0, self, self.apply_picture)
        QTimer.singleShot(0, self, self._tier_rate_changed)      # Fit to this GPU's budget follows them
        QTimer.singleShot(0, self, self._dither_replan)          # and Dither's renders a second (10 bits)

    def motion_lag(self):
        """Seconds the picture trails mpv's clock while Motion runs (sound and subtitles follow): Motion's own
        lag, and at a step of n refreshes a picture (Partial and Smooth) half of its hold, (n - 1) / 2 refreshes,
        so the held pictures do not trail the sound (at 120 Hz: 4.2 ms at 60 pictures a second, 8.3 ms at 40)."""
        if not self.motion_running:
            return 0.0
        plan, hz = self.motion_runs, self._motion_rates()[0]
        held = (plan.step.every - 1) / 2 / hz * self.speed.value() if plan and plan.step and hz else 0.0
        return motion.lag(self.filtered_fps()) + held

    # The refreshes a picture waits to be shown after mpv hands it over while mpv renders one every refresh (display
    # sync): its swapchain-depth, 3 by mpv's default, which the players keep (quality_tiers.MOTION_LEAD).
    SCREEN_QUEUE = 3
    # With mpv's audio clock, the frames at the playback speed within this share of the display's rate come one a
    # refresh (a matched rate): rates equal but for rounding, as measured (a 23.976 fps video on a display reporting
    # 23.975-23.976 Hz). Which way the video's and the display's clocks drift then, which no reported rate shows,
    # decides over a film whether the queue fills (3 refreshes) or drains (about half a refresh); the share takes it
    # full, so it errs late. Rates further apart are not measured: nothing is added there.
    SCREEN_MATCH = 0.00005

    def screen_lag(self):
        """Seconds the picture reaches the screen after mpv takes it as shown, which the sound follows
        (docs/local-player-design.md 10.5): on Vulkan under Windows (mpv's winvk context) mpv is never told when a
        picture is shown and takes the moment it hands it over, and under display sync, where it renders every
        refresh, each picture waits SCREEN_QUEUE refreshes (123.1-124.2 ms at 23.976 Hz, 23.0-23.8 at 120, measured);
        with the audio clock as much where the frames come at the display's rate (_frames_at_display_rate: 2.06-2.98
        refreshes measured at 23.976 Hz, so the sound at most 39 ms after the picture there, never before it); in the
        video's time, as mpv's delays are, so times the playback speed. 0 on Direct3D 11 (mpv reads the wait there),
        with the audio clock at another rate (about half a refresh with 24 frames a second on 120 Hz, measured; not
        followed), where mpv shows no moving picture (an audio-only file, a still picture or frames over 0.5 s) and
        before the display's rate is known. The audio clock is mpv's video-sync off display sync, and what mpv runs
        where it leaves display sync: resampling bitstreamed sound, its own word while Motion asks for sync,
        or confirmed inactive sync under the viewer's Sync to the display (_display_synced)."""
        hz = getattr(self, "display_fps", None)
        if (getattr(self, "gpu_context", "") != "winvk" or not isinstance(hz, (int, float)) or isinstance(hz, bool)
                or hz <= 0 or self._still_picture()):
            return 0.0
        audio_clock = self.audio_clock_pending() or not self._display_synced() or (
            (self.motion_sync_mode() or self.video_sync_choice()) == "display-resample" and self.audio_bitstreamed())
        if audio_clock and not self._frames_at_display_rate(hz):
            return 0.0
        return self.SCREEN_QUEUE / hz * self.playback_speed()

    def _frames_at_display_rate(self, hz):
        """The frames mpv shows a second (the filtered rate at the playback speed) are the display's rate within
        SCREEN_MATCH: one picture a refresh, which fills the swapchain's queue as display sync does. False while the
        rate is not known."""
        fps = self.filtered_fps()
        return bool(fps) and abs(fps * self.playback_speed() / hz - 1) <= self.SCREEN_MATCH

    def _still_picture(self):
        """mpv's track list selects no video (an audio-only file), or the selected video is a picture (cover art,
        an image) or its frames last over 0.5 s at the playback speed: mpv does not sync it to the display (its
        handle_display_sync_frame). A track list not read yet (a file just opened) is not taken as no picture: the
        file starts with the share, as nearly every file has a picture."""
        track = next((t for t in self.media_tracks if t.get("type") == "video" and t.get("selected")), None)
        if track is None:
            return bool(self.media_tracks)
        fps = getattr(self, "video_fps", None)
        return bool(track.get("image") or track.get("albumart")) or (
            isinstance(fps, (int, float)) and not isinstance(fps, bool) and 0 < fps * self.playback_speed() < 2)

    def user_audio_delay(self):
        """The viewer's own audio delay (Audio ▸ Audio delay): the YouTube window's output's
        (youtube_audio.SoundFeature); the Local Player's adds its file's."""
        return self.sound.device_delay() if self.sound is not None else 0.0

    def audio_delay(self):
        """The audio delay mpv plays with: the viewer's own (user_audio_delay), Motion's lag while it runs and the
        screen's (screen_lag)."""
        return round(self.user_audio_delay() + self.motion_lag() + self.screen_lag(), 3)

    def _follow_screen(self):
        """Something the screen's share depends on changed (the display's rate, the GPU API, the sync mode,
        bitstreaming, the speed, the video track, its rate or deinterlacing): send the audio delay when the share
        did."""
        lag = self.screen_lag()
        if lag != self._screen_lag_sent and self.backend.connected:
            self._screen_lag_sent = lag
            self.backend.set("audio-delay", self.audio_delay())

    def sub_timing(self):
        """Seconds the subtitles' own timing needs (the Local Player's stream WebVTT, design 11.31)."""
        return 0.0

    def _send_sub_delay(self):
        self.backend.set("sub-delay", round(self.sub_delay.value() + self.motion_lag() + self.sub_timing(), 3))

    def _send_delays(self):
        self._screen_lag_sent = self.screen_lag()
        self.backend.set("audio-delay", self.audio_delay())
        self._send_sub_delay()

    def video_sync_choice(self):
        """The viewer's saved Sync clock in either window or the page, while Motion has no clock request."""
        refresh = self._refresh_feature()
        return refresh.sync if refresh is not None else "audio"

    def audio_clock_pending(self):
        """Whether the local sound output is still choosing between audio and display timing."""
        return False

    def audio_bitstreamed(self):
        """Whether the sound leaves undecoded (passthrough): the YouTube player never bitstreams."""
        return False

    def display_sync_said_off(self):
        """The viewer asked for Sync and mpv confirmed it is using the audio clock."""
        refresh = self._refresh_feature()
        return bool(self.loaded and refresh and refresh.sync == "display-resample" and refresh.sync_inactive)

    def motion_sync_mode(self):
        """The video-sync Motion asks for while it has pictures to show, and while the too-slow rule's check
        reads mpv with Motion off (mpv's estimate of the refreshes it shows stands still without display sync),
        None otherwise: display resampling, or frame timing without resampling while the sound is bitstreamed."""
        if not self._motion_wants_sync and self._motion_check is None:
            return None
        return "display-vdrop" if self.audio_bitstreamed() else "display-resample"

    def apply_video_sync(self):
        """Send video-sync when the wanted mode changed: Motion's, else the viewer's."""
        mode = self.motion_sync_mode() or self.video_sync_choice()
        if mode != self._sent_video_sync and self.backend.connected:
            self._sent_video_sync = mode
            self.backend.set("video-sync", mode)
            self._motion_restart(seek=False)
            self._dither_replan()       # under display sync the dither runs at every refresh
            QTimer.singleShot(0, self, self._tier_rate_changed)     # and Fit's budget is the lead
        self._follow_screen()           # the sync mode, or bitstreaming under it (callers on an audio change)

    def _motion_live(self):
        """After the picture properties: video-sync, Motion's options, the delays and the
        display-sync poll."""
        self.apply_video_sync()
        lag = self.motion_lag()
        if lag != getattr(self, "_motion_lag_sent", 0.0):
            self._motion_lag_sent = lag
            self._send_delays()
        self._send_motion_opts()
        polling = self.motion_sync_mode() is not None and self.loaded and not self.paused
        if polling and not self._motion_timer.isActive():
            self._motion_timer.start()
        elif not polling:
            self._motion_timer.stop()

    def _send_motion_opts(self):
        plan = self.motion_runs
        if (not self.motion_running or plan is None
                or self._motion_level() not in motion.LEVEL_IDS and not plan.matched):
            opts = {}           # off, or turned off and not applied yet: no level to send
        else:
            hz, fps, speed = self._motion_rates()
            opts = motion.shader_opts(plan.level, hz, fps, speed, self._motion_epoch, self.paused,
                                      step=plan.step.every if plan.step else 1,
                                      faster=bool(plan.faster))
        self._send_shader_opts("motion", opts)

    def _motion_restart(self, seek=True):
        """A seek, a new file, a pause change or a new sync mode: Motion starts afresh after a
        seek, and mpv's display sync is judged again once it settled."""
        if seek:
            self._motion_epoch += 1
        self._motion_sync_after = time.monotonic() + self.MOTION_SETTLE_S
        self._motion_rate_reset()
        if self._motion_wakes():
            self._send_motion_opts()
            self._motion_live()

    def _motion_poll(self):
        checking = self._motion_check is not None
        if self.motion_sync_mode() is None or not self.loaded or self.paused or not self.backend.connected:
            self._motion_timer.stop()
            return
        self.query("display-sync-active", self._motion_sync_reply)
        if self.motion_running or checking:
            self.query("vsync-ratio", self._motion_ratio_reply)
            self.query("vo-delayed-frame-count", self._motion_delayed_reply)
            self.query("estimated-display-fps", self._motion_rate_reply)

    def _motion_ratio_reply(self, value):
        """mpv's vsync-ratio, the refreshes it paces a frame for (asked before estimated-display-fps)."""
        self._motion_ratio = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    def _motion_paced(self, hz):
        """The refreshes a second mpv paces the frames for (vsync-ratio x the video's rate x the speed), as a share
        of the display's rate `hz`; None where not known."""
        _, fps, speed = self._motion_rates()
        if self._motion_ratio is None or fps is None or not hz:
            return None
        return self._motion_ratio * fps * speed / hz

    def _motion_delayed_reply(self, value):
        """mpv's count of frames shown late (asked just before estimated-display-fps)."""
        value = value if isinstance(value, int) and not isinstance(value, bool) else None
        last, self._motion_delayed = self._motion_delayed, value
        self._motion_delayed_rose = value is not None and last is not None and value > last

    def _motion_rate_reply(self, value):
        """mpv's estimate of the refreshes it shows while Motion runs, with the delayed-frame count and vsync-ratio
        just read: too few refreshes, and frames late or paced by them, at MOTION_SLOW_POLLS polls in a row give
        Partial and Smooth their next step down, then Remove judder in their place, then turn Motion off, for this
        size, mode and display rate; the row says so. While Fit to this GPU's step up is in effect and Double Max
        doubles in Double Movie's place, that ends in their place (_tier_up_slow), and the polls count again
        without it."""
        hz = self._motion_rates()[0]
        if self._motion_check is not None:
            self._motion_check_reply(value, hz)
            return
        if not self.motion_running or hz is None:
            self._motion_late = []
            return
        if time.monotonic() < self._motion_rate_after:
            return
        share = value / hz if isinstance(value, (int, float)) and not isinstance(value, bool) else None
        where = self._motion_where()
        line = self.MOTION_SLOW_SHARE * self._motion_shown.get(where, 1.0)
        paced = self._motion_paced(hz)
        behind = "late frames" if self._motion_delayed_rose else (
            "frames paced to them" if share is not None and paced is not None
            and abs(paced - share) <= self.MOTION_PACED_MATCH * share else None)
        if share is None or share >= line or behind is None:
            self._motion_late = []
            return
        self._motion_late.append(share)
        if len(self._motion_late) < self.MOTION_SLOW_POLLS:
            return
        if self.doubler_up and self._doubles_now():
            # Fit to this GPU's step up never costs Motion a step (design 11.20): where Double Max doubles it goes
            # first, and the polls count anew without it (the picture set again is another run of Motion's:
            # PictureMixin's _motion_run). Where it does not (its shader still being written, the picture shown
            # 1:1) the refreshes are the chain's own, and Motion's rule goes on
            late, self._motion_late = len(self._motion_late), []
            self._tier_up_slow(f"mpv showed {value:.1f} of {hz:g} refreshes a second with Motion for {late} s")
            return
        if where is not None and where not in self._motion_from and where not in self._motion_shown:
            self._motion_from[where] = (statistics.median(self._motion_late), dict(self._motion_forms),
                                        self.motion_slow)
        name = self._motion_ran_name(self.motion_runs)
        if where is not None and where in self._motion_from and where not in self._motion_shown:
            # the check that may follow holds display sync through the step (_motion_check_start ends it if
            # Motion still runs)
            self._motion_check, self._motion_checked = (where, None, None, name), []
        if self.motion_faster_key() is not None:
            late, self._motion_late = len(self._motion_late), []
            keep = self._motion_faster_down(f"mpv showed {value:.1f} of {hz:g} refreshes a second and {behind} "
                                            f"at {self.motion_key[0]}x{self.motion_key[1]} for {late} s", store=False)
            self._motion_check_start(where, keep, self._player_note, name)
        else:
            plan, (width, height) = self.motion_runs, self.motion_key[:2]
            floor = plan.step.rate if plan is not None and plan.step is not None else "even"
            self.motion_slow = (width, height, self._motion_level(), self.motion_display_hz(), floor)
            ran = MOTION_NAMES[plan.level] if plan is not None else "Motion"
            if floor != "even":
                ran += f" at {motion_rate.rate_text(floor)} fps"
            late = len(self._motion_late)
            self._motion_late = []
            self.apply_picture()
            plan = self.motion_runs if self.motion_running else None
            then = ("off for this size" if plan is None else
                    f"{motion_rate.rate_text(plan.step.rate)} fps from now" if plan.step is not None else
                    "Remove judder in its place")
            self._diagnostic(f"Motion: mpv showed {value:.1f} of {hz:g} refreshes a second and {behind} "
                             f"at {width}x{height} for {late} s with {ran}, {then}")
            self._motion_check_start(where, None, self._diagnostic, name)

    @staticmethod
    def _motion_ran_name(plan):
        """What ran, for the too-slow rule's log: Match's mode's own name, else the mode's."""
        if plan is None:
            return "Motion"
        return "Motion at the video's display mode" if plan.matched else MOTION_NAMES[plan.level]

    def _motion_where(self):
        """(width, height, mode, display rate, video rate, speed) at which the too-slow rule judges, or None
        without a picture size."""
        size = picture_status.video_rect(self.osd_dimensions)
        return None if size is None else (*size, self._motion_level(), *self._motion_rates())

    def _motion_check_start(self, where, keep, say, name):
        """After a step down of the too-slow rule: where it left Motion off, the next counted polls tell
        whether the shortfall was Motion's (_motion_check_reply); `keep` writes what waits for that verdict,
        `say` logs, `name` is what ran. A step that left Motion running is judged by the rule's next polls as
        before. Where a check already found a shortfall without Motion, the rule's line there is that shortfall's
        (_motion_shown): a step at it is Motion's and stays unchecked, so the steps never come and go."""
        if self.motion_running or where is None:
            if self._motion_check is not None:      # held through a step that left Motion running: none
                self._motion_check, self._motion_checked = None, []
                self._motion_rate_reset()
            return
        if where in self._motion_shown:
            if keep is not None:
                keep()
            return
        if where not in self._motion_from:
            return
        self._motion_check, self._motion_checked = (where, keep, say, name), []
        self._motion_rate_reset()
        self._motion_live()             # mpv is read on, under display sync, while Motion is off

    def _motion_check_end(self):
        self._motion_check, self._motion_checked = None, []
        self._motion_live()             # the viewer's own video-sync again while Motion stays off

    def _motion_check_reply(self, value, hz):
        """A poll while a step down left Motion off: MOTION_CHECK_POLLS counted ones decide. The refreshes mpv
        shows reach MOTION_SLOW_SHARE of the display's rate, or rose by MOTION_GAIN_SHARE of it over the first
        step's polls: the shortfall was Motion's, the steps stay. Else it is there without Motion: the forms
        and motion_slow from before the first step come back, the log says so, and the rule's line there is
        MOTION_SLOW_SHARE of what mpv showed with Motion off (_motion_shown) until the file changes. A change of
        size, mode or rates ends the check, the step stays and its cache entry is written (the rule judges
        there afresh). Polls while Compare is on do not count (the whole chain is bypassed then), and the window
        starts again."""
        where, keep, say, name = self._motion_check
        if where != self._motion_where() or where not in self._motion_from:
            self._motion_from.pop(where, None)
            self._motion_check_end()
            if keep is not None:
                keep()
            return
        if self.compare.isChecked():
            self._motion_checked = []
            self._motion_rate_reset()
            return
        if hz is None or time.monotonic() < self._motion_rate_after:
            return
        share = value / hz if isinstance(value, (int, float)) and not isinstance(value, bool) else None
        if share is None:
            return
        self._motion_checked.append(share)
        if len(self._motion_checked) < self.MOTION_CHECK_POLLS:
            return
        after = statistics.median(self._motion_checked)
        before, forms, slow = self._motion_from.pop(where)
        if after >= self.MOTION_SLOW_SHARE or after >= before + self.MOTION_GAIN_SHARE:
            self._motion_check_end()
            if keep is not None:
                keep()
            return
        self._motion_check, self._motion_checked = None, []
        self._motion_forms, self.motion_slow = forms, slow
        self._motion_shown[where] = after
        self.apply_picture()
        say(f"Motion: mpv showed {before * hz:.1f} of {hz:g} refreshes a second with {name} and {after * hz:.1f} "
            f"with Motion off at {where[0]}x{where[1]}: the shortfall is there without Motion, {name} again")

    def _motion_sync_reply(self, value):
        if self.motion_sync_mode() is None or time.monotonic() < self._motion_sync_after:
            return
        value = value if isinstance(value, bool) else None
        if value != self.motion_sync_active:
            self.motion_sync_active = value
            self.apply_picture()
            QTimer.singleShot(0, self, self._tier_rate_changed)     # Fit's budget: the lead only while synced
