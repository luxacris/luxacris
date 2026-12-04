# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Refresh-rate matching while fullscreen (design 9.2 WP-A).

Match the display to the video (on by default, MATCH_DEFAULT): while a video plays full
screen, the display runs at the video's rate (23.976p → 23.976 Hz, or the nearest
whole multiple), so no frame is held longer than another (judder). Motion asks for
the display too, whatever Match is (window.motion_wish, design 11.17): Partial and
Smooth run it at its highest mode, Remove judder at a whole multiple of the video's
rate (the rate it runs at when that is one, else the highest) where Match is off;
picking the mode is the consent, and a one-line notice says so. Motion's Auto, the
choice where nothing is saved (MOTION_DEFAULT), reads the display and never asks for
it: Remove judder where no mode fits the video, else Off (motion_default). The display comes
back (to the desktop rate, or Match's) when Motion is off. Match is not applied to the
preparation's calibration clips, which are not the viewer's video (_match); Motion's
ask is. It changes a real system setting, so:

- only CDS_FULLSCREEN switches (display_mode.ModeApi), never saved to the
  registry: resetting to the registry mode always brings the desktop back;
- only while full screen and not minimized, and undone on leaving full screen,
  minimize, close-file, a monitor change, close and aboutToQuit (Feature.close),
  and atexit;
- the marker (MARKER, written before the first switch) lets the C# launcher
  undo it after the core exits (crash, kill) and the next start restore a
  stale one (restore() → display_mode.restore_stale);
- one window at a time: a marker of another running player blocks a switch;
- HDR: re-probed after a switch; when Windows dropped HDR at the new rate the
  switch is undone and that rate is not tried again this session;
- Windows HDR turned on or off by the player while switched (local_hdr) can put
  the mode back to the desktop's (seen turning HDR on at 23.976 Hz on a TV), so
  the mode is read again after each such change (hdr_switched, and at the next
  settled display change): where it went back to the desktop's mode, with
  Windows HDR as the player set it (or unreadable just then), the switch is let
  go and the mode chosen again, at once or once the next file's rate has
  settled (once the video has ended, only if it plays on); any other change is
  one made outside the player.

The rate matched is the video's picture rate (PlayerWindow.picture_rate), the one
Motion and Dithering use: the pictures a second mpv renders after deinterlacing,
so 1080i25 deinterlaced counts as 50 and a progressive picture marked interlaced,
which Deinterlacing Auto leaves alone, as 25. A file with no frame rate of its own
(mpv's estimate from frame timestamps) counts as unknown. Nothing switches before
the rate is settled: after the first frame has gone through mpv's filters and
Deinterlacing Auto's check of the picture (field_check, about a second) is done.
A change while switched (Deinterlacing turned on or off mid-file) is followed once
it has held for RATE_SETTLE_MS.

mpv gets `display-fps-override` with the exact (QueryDisplayConfig) rate while
switched, and the rate the display runs at once the switch is undone
(PlayerWindow.follow_display_rate; 0, mpv's own reading, when that cannot be
read): its embedded child window does not see WM_DISPLAYCHANGE (top-level
windows get it), and display-fps feeds video-sync, Motion and the stats.
After each settled display change the display is read again (display_settled):
a mode set outside the player while switched ends the switch without a mode
change, and nothing is switched on that display again until the Refresh rate
choice changes (`left`).

Sync to the display (`display/refresh_sync`, on by default: SYNC_DEFAULT): mpv's
`video-sync=display-resample`, windowed or full screen. mpv times each frame to
whole vsyncs and plays the video (and resamples the audio) up to 1 % faster or
slower to fit the display's rate. mpv drops it by itself while the sound is
bitstreamed (passthrough or Dolby Digital encoding: it cannot be resampled),
while the video is not visible, without a known display rate, and for frames
longer than 0.5 s; the row reads mpv's `display-sync-active` and says which.
mpv (0.41) never sends observe updates for `display-sync-active` (one `false` at
the start, then nothing while it changes), and `video-speed-correction` changes
every frame: both are polled (SYNC_POLL_MS) while sync is on and a file plays,
and once more shortly after a restart, a pause change, an audio output change
or a window-state change. Outside a seek, a changed clock needs the same answer to a new poll
at least SYNC_SETTLE_MS later. Bitstreamed output under display resampling identifies the audio clock at once.
"""
import atexit
from dataclasses import dataclass, replace
from functools import partial
import logging
import os
from pathlib import Path
import sys
import time

from PySide6.QtCore import Qt, QTimer

from . import display_mode, display_probe, motion
from .config import MOTION_AUTO
from .picture_status import Reason
from .local_tone import not_used
from .display_mode import (FRACTIONAL, HOLD_SECONDS, POLICIES, Mode, choose_mode, clear_marker, highest_mode, hz_rate,
                           multiple_mode, owner_running,
                           rate_label, read_marker, restore_stale, snap_fps, whole_rate, write_marker)
from .local_features import LOCAL_DATA, Feature

log = logging.getLogger(__name__)

# The Win32 display-mode API (EnumDisplaySettingsExW/ChangeDisplaySettingsExW).
# Tests replace it with a fake that refuses a real switch (tests/conftest.py),
# so no test ever changes the display mode unless it opts in.
SYSTEM = display_mode.ModeApi() if sys.platform == 'win32' else None
# Written before a switch so the launcher (and the next start) can restore it.
# LUXACRIS_DISPLAY_MARKER moves it (the launcher reads the same variable).
MARKER = display_mode.marker_path(LOCAL_DATA / 'display-restore.json')
HDR_CHECK_MS = 2000          # Windows re-enables HDR (or not) within ~1 s of a mode change
POLICY_SHORT = {'off': 'Off', 'same': 'On'}
# On where nothing is saved (a saved Off stays Off): every video in full screen, also one whose frames the
# desktop rate already shows evenly (24p on 120 Hz goes to 24 Hz).
MATCH_DEFAULT = 'same'
MATCH_TITLE = 'Match the display to the video'
EVERY_FRAME_TITLE = 'Even motion at faster speeds'
NEEDS_MATCH = Reason(f"Even motion at faster speeds works while {MATCH_TITLE} is on: then the display keeps the "
                     "video's rate.", 'Needs Match on')
# video-sync choices: mpv's default (the audio clock) and display-resample.
SYNC_MODES = {'audio': 'Off', 'display-resample': 'On'}
# On by default (design, WP-A Display): with the audio clock at the video's own rate mpv drops a frame now and
# then to keep up with the sound, a whole picture held twice on a 24 Hz display; synced to the display it does not.
SYNC_DEFAULT = 'display-resample'
SYNC_PROPERTIES = ('video-sync',)                                  # observed: mpv reports it
SYNC_POLLED = ('display-sync-active', 'video-speed-correction')      # asked: mpv never reports them
SYNC_POLL_MS = 1000          # while sync is on and the video plays
SYNC_SETTLE_MS = 700         # after a change: mpv enters display sync from about 0.5 s on
SYNC_TRIGGERS = ('pause', 'audio-out-params', 'current-ao')   # properties after which mpv may change its mind
RATE_SETTLE_MS = 2000        # a picture rate changed while switched counts once it has held this long
# Motion's choice where nothing is saved (LocalPlayerWindow.motion_unsaved): Auto, Remove judder where the display has
# no mode that fits the video, else Off (RefreshRateFeature.motion_default). Tests, probes and the user guide's
# captures start from Off, as from the display switches off (tests/conftest.py, scripts/probe_env.py).
MOTION_DEFAULT = MOTION_AUTO
# The Motion page's line on Auto while it is chosen (motion_default_line; the window adds player_motion.AUTO_SWITCH):
# what Auto gives for this video and why, else its rule (AUTO_RULE, also the tip of the page's Auto row). It says what
# Auto gives, not what runs: the page's status line says that (off means off: Remove judder not needed at another
# speed, too slow, or off for this output). {fps}: the video's rate at the file's start speed, {hz}: the rate the
# display runs at, {mode}: Match's mode for the video. AUTO_TIP: this player's default, after player_ui.MOTION_TIP.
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
AUTO_RULE = ("Auto gives Remove judder where the display has no mode at the video's rate or a whole multiple of it "
             "and shows the video's frames for uneven times, else Off. It never changes the display's mode.")
AUTO_TIP = ("Auto by default: Remove judder where the display has no mode for the video and shows its frames for uneven "
            "times, else Off.")

_ACTIVE = {}                 # id(feature) -> feature holding a switch (for atexit)
# time.monotonic() of the last mode switch or restore: Windows drops HDR for a rate the display cannot run
# in HDR and turns it back on when the rate is restored (_check_hdr), so an HDR read off soon after one
# is Windows' own (local_hdr reads it again, mode_changed_recently)
_CHANGED = [float('-inf')]
SETTLE_S = 2 * HDR_CHECK_MS / 1000 + 1
# The display's HDR reading (display_probe, what _check_hdr reads) follows a Windows HDR request late: a TV takes
# 1-5 s (local_hdr's re-probes; one TV measured read it within 0.7 s). After the player's own HDR on, a reading off
# counts as a drop only once this long has passed.
HDR_READ_S = 5.0


def mode_changed_recently():
    """A refresh rate was switched or restored within SETTLE_S."""
    return time.monotonic() - _CHANGED[0] < SETTLE_S


def _windows_hdr(device):
    """Windows HDR on `device` as Windows reads it (local_hdr's reading, which follows a request as it returns, not
    the display's later one), or None where it cannot be read (an error included)."""
    from . import local_hdr     # local_hdr imports this module
    try:
        state = local_hdr.SYSTEM.state(device)
    except Exception:
        log.exception('reading the Windows HDR state failed')
        return None
    return None if state is None else state.enabled


_EXIT_HOOKED = False


@dataclass(frozen=True)
class Switch:
    api: object
    marker: Path
    device: str
    original: Mode           # the desktop mode before the first switch
    mode: Mode               # the mode now (as asked for)
    exact: float | None      # QueryDisplayConfig rate after the switch
    hdr_before: bool | None  # Windows HDR before the switch, or as the player set it since (hdr_switched)
    applied: Mode | None = None     # the mode Windows reports after the switch (a driver may round it)


def undo(switch):
    """Back to the desktop mode (api + marker only: safe at exit, no Qt). True on
    success, or when there was nothing of ours left to undo.

    The registry mode is the user's mode: a reset to it is all a restore does
    (never a switch back to `original`, which would override a rate the user
    chose in Windows Settings meanwhile and leave our temporary mode with no
    marker). When the display no longer runs our mode, someone else changed it
    since: it is theirs, so only the marker goes."""
    api = switch.api
    try:
        now = api.current(switch.device)
        if now is not None and now != switch.mode and now != switch.applied:
            log.info('display mode changed by someone else (%s); not restoring', now)
            ok = True
        else:
            ok = bool(api.restore(switch.device))
    except Exception:
        log.exception('restoring the display mode failed')
        ok = False
    marker = read_marker(switch.marker)
    if ok and marker is not None and marker.get('pid') == os.getpid():
        clear_marker(switch.marker)
    return ok


def restore_all():
    """atexit: undo what an unclosed window still holds."""
    for feature in list(_ACTIVE.values()):
        switch, feature.switched = feature.switched, None
        if switch is not None:
            undo(switch)
        feature.pending = [held for held in feature.pending if not undo(held)]
    _ACTIVE.clear()


def _hook_exit():
    global _EXIT_HOOKED
    if not _EXIT_HOOKED:
        _EXIT_HOOKED = True
        atexit.register(restore_all)


@dataclass(frozen=True)
class AutoAnswer:
    """What Motion's Auto gives here (RefreshRateFeature.motion_default): `level` 'even' (Remove judder), 'off', or
    None while it is not known; `why` (AUTO_ON_WHY's or AUTO_OFF_WHY's key); the video's rate at the file's start
    speed, the rate the display runs at and Match's mode for the video (Windows' integers), and the rate the display
    runs at as the renderer reads it (`exact`), where read."""
    level: object = None
    why: str = ''
    rate: float = 0.0
    hz: int = 0
    mode: int = 0
    exact: float = 0.0


def fps_label(fps):
    nominal = snap_fps(fps)
    if nominal is None:
        return f'{fps:g}' if isinstance(fps, (int, float)) else '?'
    return f'{nominal:.3f}'.rstrip('0').rstrip('.')


class RefreshRateFeature(Feature):
    PAGES = {'refresh': 'Refresh rate'}
    # Its own row (design 10 R4: a rate change is not an HDR setting), on the Video page (11.1).
    PARENTS = {'refresh': 'video'}
    OBSERVE = SYNC_PROPERTIES

    def __init__(self, window):
        super().__init__(window)
        self.policy = 'off'
        self.pending = []          # switches whose restore failed: tried again at close and at exit
        self.sync = 'audio'        # SYNC_MODES: mpv's video-sync
        self.sync_readback = {}    # mpv's video-sync (observed) and display-sync-active (polled)
        self.sync_speed = None     # mpv's video-speed-correction while display sync runs (polled)
        self._sync_timer = None    # the poll (QTimer), made on first use
        self.sync_inactive = False  # Fit's clock, confirmed separately from the Sync row
        self._sync_seeking = False
        self._bitstream = False
        self._sync_generation = 0
        self._sync_check = None    # one changed clock, until its confirmation answers
        self.hold = 2
        self.fps = None
        self.fps_known = False     # fps was read for the current file (the window's settled picture rate)
        self.rate_text = ''        # the rate as statuses name it: '25 fps video', '50 fps video (deinterlaced)'
        self._rate_timer = None    # RATE_SETTLE_MS after a change while switched (a QTimer, made on first use)
        self.fullscreen = self.minimized = False
        self.switched = None       # Switch while the display runs at another rate
        self.refused = set()       # (device, hz) that failed or dropped HDR (this session)
        self.left = {}             # device: why, where a mode was set outside the player while switched
        self.reason = ''           # why nothing is switched (status line)
        self.why = ''              # the same, short, for the row ('no 23.976 mode')
        self.display_hz = None     # the display's rate when last evaluated (not switched; None: none known)
        self.held = False          # playback paused by us while the TV switches
        self._hold_token = 0
        self.for_motion = False    # the switch (or the one asked for) is Motion's (motion_wish)
        self.highest = None        # (device, the display's highest usable rate or None) as last read
        self.start_speed = 1.0     # the playback speed at the file's start: the display mode is picked at it
        self.every_frame = True    # Even motion at faster speeds: Motion's frames-faster forms at Match's mode
        self._held = False         # holds_video_rate as Motion last heard it
        self._hdr_request = None   # (device, on, time.monotonic()): the player's last Windows HDR change while switched
        self._reset_open = False   # no reset of the temporary mode was taken for that change yet (one per change)
        self._seen = None          # (mode, time.monotonic()): when Windows first reported it since that change
        self._unread = None        # time.monotonic(): the first notice since the last mode read that could not read one
        self.ended = False         # at the video's end (eof-reached), until it plays on or another file loads
        self._replay_choice = False    # a switch let go at the end: chosen again if the video plays on
        self._switch_serial = 0    # one more for each switch made: an HDR check is for the switch it was set for
        self.closed = False        # close() ran: nothing is switched any more (no choice or picture rate after it)
        self.default = AutoAnswer()  # what Motion's Auto gives here, as last read (motion_default)
        self._default_stale = True   # an input of it may have changed since (_default_follow)
        self._auto_unread = False    # Auto's last reading of the display's modes failed (logged once until one works)

    # -- settings
    def restore(self, settings):
        policy = settings.value('display/refresh_match', MATCH_DEFAULT)
        if policy == 'multiple':       # the saved "Same rate or a multiple" is On
            policy = 'same'
            settings.setValue('display/refresh_match', policy)
        # (a value of another type, a list from a hand-edited file, is not a choice either)
        self.policy = policy if isinstance(policy, str) and policy in POLICIES else MATCH_DEFAULT
        try:
            hold = int(settings.value('display/refresh_hold', 2))
        except (TypeError, ValueError):
            hold = 2
        self.hold = hold if hold in HOLD_SECONDS else 2
        self.every_frame = str(settings.value('display/refresh_every_frame', 'true')).lower() not in ('false', '0')
        sync = settings.value('display/refresh_sync', SYNC_DEFAULT)
        self.sync = sync if isinstance(sync, str) and sync in SYNC_MODES else SYNC_DEFAULT
        # A player that crashed (or was killed) while switched left its marker.
        if Path(MARKER).exists():
            try:
                device = restore_stale(MARKER, SYSTEM)
                if device:
                    log.warning('restored the display mode of %s left by an earlier session', device)
            except Exception:
                log.exception('restoring a stale display mode failed')

    def set_policy(self, policy):
        if policy not in POLICIES or policy == self.policy:
            return
        self.policy = policy
        self.settings.setValue('display/refresh_match', policy)
        self.refused.clear()
        self.left.clear()
        if policy != 'off' and not self.fps_known:
            self._take_rate(evaluate=False)
        self.evaluate()

    def set_every_frame(self, on):
        if on == self.every_frame:
            return
        self.every_frame = on
        self.settings.setValue('display/refresh_every_frame', on)
        self._held = self.holds_video_rate()
        self.window.apply_picture()         # Motion's forms at Match's mode start or stop (never the display)
        self._refresh_menu()

    def holds_video_rate(self):
        """Whether Match the display to the video holds the display at the video's mode in full screen
        (switched for it, not for Motion, or the display already at it) with Even motion at faster speeds on:
        there Motion's frames-faster forms run where a faster speed puts the video above the display's rate
        (window.motion_matched_hold; docs/plugins/motion.md, "Display rate")."""
        if not self.every_frame or self._match() == 'off' or not self.fps_known or not self._applies():
            return False                     # (a new file: not on the last one's mode before its own rate is known)
        if self.switched is not None:
            return not self.for_motion
        return self.why == 'already'

    def arguments(self):
        return [f'--video-sync={self.sync}'] if self.sync != 'audio' else []

    def set_sync(self, mode):
        if mode not in SYNC_MODES or mode == self.sync:
            return
        self.sync = mode
        self.settings.setValue('display/refresh_sync', mode)
        self._forget_sync()
        self.window.apply_video_sync()      # Motion's sync mode, while it asks for one, else this
        self._sync_changed()
        self._refresh_menu()

    def property(self, name, data):
        if name == 'eof-reached':
            # this feature hears it before local_hdr, so a Windows HDR off at the end (nothing up next) finds it set
            self.ended = bool(data) and self.window.loaded
            if not self.ended and self._replay_choice:
                # the video plays on after a switch let go at its end: chosen again once local_hdr, which hears
                # this next, has turned Windows HDR on again for it (HDR first, then the rate); _choose_again
                # uses the choice up only when it makes it
                QTimer.singleShot(0, self.window, self._choose_again)
        if name in SYNC_TRIGGERS:
            self._sync_changed()
        if name == 'display-fps' and self.default.why == 'hz':
            # mpv renders at a rate now (it reports it once its display is read): Auto, answered without the
            # rate the display runs at, reads it again (the exact rate may read now; Off until then)
            self._default_follow()
        if name == 'pause':
            self._refresh_menu()        # Sync to the display says paused while paused (sync_value)
        if name not in SYNC_PROPERTIES:
            return
        if self.sync_readback.get(name) != data:
            self._discard_sync_polls()
        self.sync_readback[name] = data
        self._refresh_menu()

    def event(self, message):
        event = message.get('event')
        if event == 'start-file':
            self._forget_sync()
        elif event in ('seek', 'playback-restart'):
            self._discard_sync_polls()
            self._sync_seeking = event == 'seek'
        if event == 'playback-restart':     # a seek, a new file or a track change
            self._sync_changed()

    # -- the display-sync poll
    def _cancel_sync_check(self):
        if self._sync_check is not None:
            self._sync_check.stop()
            self._sync_check.deleteLater()
            self._sync_check = None

    def _discard_sync_polls(self):
        self._sync_generation += 1
        self._cancel_sync_check()

    def _forget_sync(self):
        self._discard_sync_polls()
        self.sync_inactive = False
        self._sync_seeking = False
        self.sync_readback.pop('display-sync-active', None)
        self.sync_speed = None

    def audio_changed(self, settled=False):
        """A change of negotiated output ends any clock evidence from the previous output."""
        bitstream = self.window.audio_bitstreamed()
        if self._bitstream != bitstream:
            self._bitstream = bitstream
            self._discard_sync_polls()
            self.sync_inactive = False
            self.sync_readback.pop('display-sync-active', None)
            self.sync_speed = None
            self._refresh_menu()
        elif not settled:
            return
        if self.sync == 'display-resample':
            self.window._tier_rate_changed()

    def _polling(self):
        window = self.window
        return (self.sync == 'display-resample' and window.loaded and not window.paused
                and self.backend.connected)

    def _sync_changed(self):
        """Something mpv's display sync depends on changed: ask again soon, and keep
        the poll running exactly while it can tell something new."""
        timer = self._sync_timer
        if self._polling():
            if timer is None:
                timer = self._sync_timer = QTimer(self.window)
                timer.setInterval(SYNC_POLL_MS)
                timer.timeout.connect(self.poll_sync)
            if not timer.isActive():
                timer.start()
        elif timer is not None:
            timer.stop()
        if self.sync == 'display-resample' and self.window.loaded:
            generation = self._sync_generation

            def settled_poll():
                if generation == self._sync_generation:
                    self.poll_sync()

            QTimer.singleShot(SYNC_SETTLE_MS, self.window, settled_poll)   # paused: once

    def poll_sync(self, check=None):
        if self.sync != 'display-resample' or not self.window.loaded or not self.backend.connected:
            if check is self._sync_check:
                self._cancel_sync_check()
            return
        generation = self._sync_generation

        def reply(value):
            if (generation == self._sync_generation and self.sync == 'display-resample' and self.window.loaded
                    and (check is None or check is self._sync_check)):
                self._active_reply(value, check is not None)

        request = self.window.query('display-sync-active', reply)
        if request is None and check is self._sync_check:
            self._cancel_sync_check()

    def _active_reply(self, value, confirming):
        value = value if isinstance(value, bool) else None
        changed = self.sync_readback.get('display-sync-active') != value
        self.sync_readback['display-sync-active'] = value
        inactive = value is False
        # With bitstreamed sound Motion polls display-vdrop for itself. Its answers do not
        # price display-resample, and audio_changed discards outstanding replies when the output changes.
        release_kept = (value is True and self.window._clock_keep_bitstream and not self.window.paused
                        and self.sync_readback.get('video-sync') == 'display-resample'
                        and self.window.motion_sync_mode() is None)
        changed_clock = release_kept or (not self.window.audio_bitstreamed() and inactive != self.sync_inactive)
        if self._sync_seeking or value is None or not changed_clock:
            self._cancel_sync_check()
        elif confirming:
            self._cancel_sync_check()
            if release_kept:
                self.window._clock_keep_bitstream = False
                self.window._update_audio_status()
                self.sync_readback['display-sync-active'] = value
            else:
                self.sync_inactive = inactive
                self.window._follow_screen()
                self.window._tier_rate_changed()
        elif self._sync_check is None:
            # Only a poll requested after the interval can confirm the new clock.
            timer = self._sync_check = QTimer(self.window)
            timer.setSingleShot(True)
            timer.setTimerType(Qt.TimerType.PreciseTimer)
            timer.timeout.connect(lambda: self.poll_sync(timer))
            timer.start(SYNC_SETTLE_MS)
        if value:
            generation = self._sync_generation
            self.window.query('video-speed-correction', lambda speed: self._speed_reply(speed, generation))
        elif self.sync_speed is not None:
            self.sync_speed, changed = None, True
        if changed:
            self._refresh_menu()

    def _speed_reply(self, value, generation):
        if generation != self._sync_generation:
            return
        if not (isinstance(value, (int, float)) and not isinstance(value, bool)):
            return
        if not self.sync_readback.get('display-sync-active') or not self.window.loaded:
            return
        before = self.sync_speed
        self.sync_speed = value
        if before is None or abs(before - value) >= 0.00005:     # the row shows 0.01 % steps
            self._refresh_menu()

    def sync_value(self):
        """The Sync to the display row: 'Off', 'On', 'On · speed +0.10 %', 'On ·
        speed unchanged', 'Not used · bitstreaming' (from mpv's display-sync-active; the
        reasons are where mpv itself leaves display sync)."""
        name = SYNC_MODES[self.sync]
        window = self.window
        mode = self.sync_readback.get('video-sync')
        motion = window.motion_sync_mode()
        if motion is not None:
            # Motion syncs to the display while it has pictures to show, and while it reads mpv after a step
            # that left it off (its own status says more)
            return 'On · for Motion' + (', no resampling (bitstreaming)' if motion == 'display-vdrop' else '')
        if self.sync == 'audio':
            return name if mode in (None, 'audio') else f'{name} · …'
        if mode != self.sync:
            return f'{name} · …'
        if not window.loaded or not window.selected_video():
            return name
        if window.audio_bitstreamed():
            return not_used('bitstreaming')
        active = self.sync_readback.get('display-sync-active')
        # mpv keeps display-sync-active while paused: no speed is applied then
        if active and window.paused:
            return f'{name} · paused'
        if active:
            speed = self.sync_speed
            if not isinstance(speed, (int, float)):
                return f'{name} · active'
            change = (speed - 1) * 100
            return (f'{name} · speed unchanged' if abs(change) < 0.005
                    else f'{name} · speed {change:+.2f} %'.replace('-', '−'))
        if window.paused:
            return f'{name} · paused'
        hz = getattr(window, 'display_fps', None)
        if not isinstance(hz, (int, float)) or hz <= 0:
            return not_used('display rate unknown')
        if self.minimized:
            return not_used('minimized')
        fps = getattr(window, 'video_fps', None)
        if isinstance(fps, (int, float)) and 0 < fps < 2:
            return not_used('still frames')        # mpv syncs only frames up to 0.5 s long
        # Running, but mpv has not reported (yet) that it syncs: none of its reasons applies.
        return f'{name} · …' if active is None else f'{name} · not active'

    def set_hold(self, seconds):
        if seconds not in HOLD_SECONDS:
            return
        self.hold = seconds
        self.settings.setValue('display/refresh_hold', seconds)

    # -- hooks
    def file_loaded(self):
        self.ended = self._replay_choice = False
        self._sync_changed()
        # The display mode is picked at the speed the file starts at: a speed change during play never
        # switches it (each switch blanks the TV for seconds).
        self.start_speed = self.window.speed.value()
        # The switch (if any) stays for the last file until this one's picture rate is settled.
        self._forget_rate()
        self._take_rate()
        self._hold_check()              # the last file's hold ends until this one's rate is known
        self._default_follow()          # Auto: not known until this file's rate is

    def _forget_rate(self):
        self.fps, self.fps_known, self.rate_text = None, False, ''
        if self._rate_timer is not None:
            self._rate_timer.stop()

    def picture_rate_changed(self):
        """The window's picture rate changed or settled (PlayerWindow.picture_rate)."""
        if not self.window.loaded:
            return
        if self.fps_known and self.switched is not None:
            # Mid-file while switched: followed once the new rate has held (no switching back and forth).
            if self._rate_timer is None:
                self._rate_timer = QTimer(self.window)
                self._rate_timer.setSingleShot(True)
                self._rate_timer.setInterval(RATE_SETTLE_MS)
                self._rate_timer.timeout.connect(self._take_rate)
            self._rate_timer.start()
            return
        self._take_rate()

    def _take_rate(self, evaluate=True):
        """Read the window's picture rate once it is settled; evaluate when it is new. Nothing once closed (the
        window's event loop can outlive the feature: a rate reported after the close)."""
        window = self.window
        if self.closed or not window.loaded:
            return
        rate = window.picture_rate()
        if not rate.settled:
            return                  # evaluated when it settles (picture_rate_changed)
        fps = None if rate.estimated else rate.fps
        text = rate.text() if fps else ''
        if self.fps_known and (fps, text) == (self.fps, self.rate_text):
            return
        self.fps, self.rate_text, self.fps_known = fps, text, True
        if evaluate:
            self.evaluate()
            self._refresh_menu()

    def file_closed(self):
        self.ended = self._replay_choice = False
        self._forget_sync()
        if self._sync_timer is not None:
            self._sync_timer.stop()
        self._forget_rate()
        self.restore_mode(quiet=True)
        self._hold_check()
        self._default_follow()

    def window_state(self, fullscreen, minimized):
        self.fullscreen, self.minimized = fullscreen, minimized
        self._sync_changed()
        self.evaluate()
        self._refresh_menu()            # the row says whether full screen applies

    def screen_changed(self):
        self.highest = None             # another monitor has its own modes
        if self.switched is not None:
            # A mode switch can make Qt re-announce the same screen; only another
            # monitor counts (else this would undo every switch it causes).
            if self._device() == self.switched.device:
                return
            self.restore_mode(quiet=True)
        self.evaluate()             # the new monitor has its own modes

    def display_noticed(self):
        """Windows reported a display change (each WM_DISPLAYCHANGE, before it settles). While a Windows HDR change of
        the player's may still put the switch's mode back (one per change, `_reset_open`), the mode is read: the
        settle then times the mode it reads by the notice that first reported it (when Windows reported that
        change), not by another notice of the same settle. A notice that cannot read the mode (the display still
        changing) may be that first report: its time goes to the next mode a notice reads, where that one is new,
        or else, with no mode read after it, to the mode the settle reads."""
        switch, request = self.switched, self._hdr_request
        if switch is None or not self._reset_open or request is None or request[0] != switch.device:
            return
        try:
            now = switch.api.current(switch.device)
        except Exception:
            log.exception('reading the display mode failed')
            now = None
        at = time.monotonic()
        if now is None:
            if self._unread is None:
                self._unread = at
            return
        if self._seen is None or self._seen[0] != now:
            self._seen = (now, at if self._unread is None else self._unread)
        self._unread = None

    def display_settled(self):
        """A display's mode change settled (_display_settled), and Motion's Auto reads the display again."""
        try:
            self._display_settled()
        finally:
            self._default_follow()

    def _display_settled(self):
        """A display's mode change settled: the player's own switch, Windows' settings or another program.
        What was read of the display is read again: its highest rate (Partial's and Smooth's steps; another
        resolution has its own) and, in full screen with nothing switched, the rate it runs at; where that
        is another rate than the one last read, Match's or Motion's choice is made again. A switch whose
        mode was set outside the player is theirs (undo's rule): it is let go without a mode change, and
        nothing is switched on that display again, for Match or Motion, until the Refresh rate choice
        changes (`left`), so the two never take turns."""
        self.highest = None
        switch = self.switched
        if switch is None:
            if self._applies() and (self.policy != 'off' or self.window.motion_asks_display()):
                before = self.display_hz
                self._read_display_rate()
                if self.display_hz != before:
                    self.evaluate()
                self._refresh_menu()
            return
        try:
            now = switch.api.current(switch.device)
        except Exception:
            log.exception('reading the display mode failed')
            return
        if now is None or now in (switch.mode, switch.applied):
            return                      # still the player's mode (its own switch, or another monitor's change)
        request, seen, unread = self._hdr_request, self._seen, self._unread
        # Windows reported this mode (the notice that first read it since the player's HDR change there, else one
        # that could not read the mode with none read after it, else now) within SETTLE_S of that change, and it is
        # that change's reset: read only once settled. Windows HDR that cannot be read now is no sign of the
        # player's: a change of it outside the player since is not ruled out.
        if seen is not None and seen[0] == now:
            reported = seen[1]
        elif unread is not None:
            reported = unread
        else:
            reported = time.monotonic()
        if (request is not None and request[0] == switch.device and reported - request[2] < SETTLE_S
                and self._players_reset(switch, now, request[1])):
            self._put_back(switch, now, request[1])
            return
        rate = rate_label(switch.mode.hz, switch.exact)
        # first: anything the restore sets off (Motion's hold, a turn later) sees the display left as it is
        self.left[switch.device] = f'The refresh rate was changed outside the player (from {rate}), so it is left as it is'
        self.restore_mode(quiet=True)   # undo leaves their mode; only the marker goes
        self.reason, self.why = self.left[switch.device], 'set outside the player'
        self.for_motion = False
        self._read_display_rate()
        self.window.show_text('Refresh rate changed outside the player · left as it is', 4000)
        self.backend.note(f'Player: the refresh rate was changed outside the player (from {rate}); it is not '
                          f'switched again until the Refresh rate choice changes')
        self._refresh_menu()

    def hdr_switched(self, device, on):
        """The player turned Windows HDR on or off (`on`) on `device` (local_hdr). Windows may put a temporary mode
        back to the desktop's with it (turning HDR on at 23.976 Hz did on a TV: its desktop 120 Hz again as the
        request returned), so a switch held there is read again: where its mode went back the switch no longer runs
        (_put_back); where it holds, HDR as now set is what the switch runs with (_check_hdr reads a drop against
        it, not against HDR before the player changed it). A mode that goes back only later is caught when the
        display has settled (display_settled, reported within SETTLE_S of this change). Another mode than the
        desktop's is no reset of this change: display_settled takes it for a change made outside the player, and
        until then the switch expects HDR as the player set it (no earlier expectation is carried on)."""
        switch = self.switched
        if switch is None or switch.device != device:
            return
        self._hdr_request, self._reset_open, self._seen = (device, on, time.monotonic()), True, None
        self._unread = None
        try:
            now = switch.api.current(device)
        except Exception:
            log.exception('reading the display mode failed')
            now = None
        if now is None or now in (switch.mode, switch.applied):
            self.switched = replace(switch, hdr_before=on)
            return
        if self._players_reset(switch, now, on, unread=True):
            self._put_back(switch, now, on)
        else:
            self.switched = replace(switch, hdr_before=on)

    def _players_reset(self, switch, now, on, unread=False):
        """Whether `now`, read on the switch's display after the player's Windows HDR change `on`, is Windows'
        reset of the temporary mode for that change: the desktop's mode (the reset goes to the registry mode, the
        switch's original), with Windows HDR as the player set it, and the first since that change. `unread`: read
        as the request returns, where Windows HDR that cannot be read counts as set by the player (Windows has just
        taken the request); later (the settle, up to SETTLE_S on) it does not, as HDR may have changed outside the
        player since. Anything else (another mode, HDR changed again outside the player, a second change) is a
        change made outside the player. The desktop's own mode set outside the player, HDR untouched, before that
        first reset cannot be told from it."""
        hdr = _windows_hdr(switch.device)
        return self._reset_open and now == switch.original and (hdr is on or (unread and hdr is None))

    def _put_back(self, switch, now, on):
        """A Windows HDR change of the player's (`on`) put the display back to `now`, the desktop's mode: the switch
        no longer runs. It is let go without a mode change (its marker goes) and Match's or Motion's choice is made
        again at once: switched again where the video's rate is known, else once it has settled (the next file in a
        queue then gets its own switch, the only one where the mode went back as the request returned); mpv gets the
        rate the display runs at meanwhile. A switch that cannot be made again says why, as any refused switch
        does. Once the video has ended nothing is switched again (with nothing next closing it would undo that at
        once; a next file's own choice starts from the desktop's mode): the choice is made again if it plays on."""
        self._reset_open = False        # one reset per HDR change: a later change is made outside the player
        self.switched = None
        marker = read_marker(switch.marker)
        if marker is not None and marker.get('pid') == os.getpid():
            clear_marker(switch.marker)
        if not self.pending:
            _ACTIVE.pop(id(self), None)
        # `now` is the switch's original here (_players_reset): the desktop's rate
        self.backend.note(f'Player: the display went back to {rate_label(now.hz)} as Windows HDR was turned '
                          f'{"on" if on else "off"} (from {rate_label(switch.mode.hz, switch.exact)}); '
                          + ('the video has ended, so it is not switched again' if self.ended
                             else 'the refresh rate is chosen again'))
        if self.ended:
            self._replay_choice, self.for_motion = True, False
            self._hold_check()
        else:
            self.evaluate()
        if self.switched is not None:
            self.switched = replace(self.switched, hdr_before=on)    # as the player set it, however late it reads
        else:
            try:
                if self.backend.connected and self.window.follow_display_rate(switch.api) is None:
                    self.backend.set('display-fps-override', 0)
            except RuntimeError:        # the window is being destroyed
                pass
        self._refresh_menu()

    def _choose_again(self):
        """The video plays on after a switch let go at its end (queued at eof-reached False): Match's or Motion's
        choice is made again. Nothing once the window has closed; at the end again by now (eof-reached True since,
        in the same turn), the choice is kept for when it plays on."""
        if self.closed or not self._replay_choice or self.ended:
            return
        self._replay_choice = False
        if self.window.loaded and self.switched is None:
            self.evaluate()
            self._refresh_menu()

    def before_unpause(self):
        # The user unpauses during the TV's switch: theirs wins.
        self._cancel_hold()
        return False

    def before_pause(self):
        # The user pauses during the TV's switch: the hold must not resume it.
        self._cancel_hold()

    def close(self):
        self.closed = True              # first: a choice queued before the close switches nothing
        if self._rate_timer is not None:
            self._rate_timer.stop()     # a picture rate changed just before the close is not followed
        self._discard_sync_polls()
        self._sync_seeking = False
        if self._sync_timer is not None:
            self._sync_timer.stop()
        self.restore_mode(quiet=True)
        self.pending = [switch for switch in self.pending if not undo(switch)]
        if not self.pending and self.switched is None:
            _ACTIVE.pop(id(self), None)

    # -- matching
    def _device(self):
        try:
            return SYSTEM.device_for_window(int(self.window.winId()))
        except Exception:
            log.exception('finding the display failed')
            return ''

    def _applies(self):
        return self.fullscreen and not self.minimized and self.window.loaded

    def _match(self):
        """Match's choice for what plays now, as the display's mode is decided (_evaluate, _target) and as
        Motion is told of Match's hold (holds_video_rate): off for a calibration clip, whatever is chosen
        (the preparation's own video, not the viewer's). A Motion mode's own ask for the display stays: Fit
        to this GPU measures Motion at the rate it will run at."""
        return 'off' if self.window.calibrating() else self.policy

    def motion_target_hz(self):
        """The rate Motion's Partial and Smooth switch the display to here (its highest usable mode, in
        full screen), whatever Motion's mode and the current switch, or None: windowed, not known, that
        rate refused or dropped HDR, or the display left as it is (`left`)."""
        if not self._applies():
            return None
        device, hz = self._highest()
        if hz is None or (device, hz) in self.refused or device in self.left:
            return None
        if self.switched is not None and self.switched.mode.hz == hz and self.switched.exact:
            return self.switched.exact
        return hz_rate(hz)

    def _highest(self):
        """(device, the display's highest usable rate or None), read once per monitor (read-only): what
        Partial's and Smooth's steps divide in full screen, before and while anything is switched."""
        switch = self.switched
        device = switch.device if switch is not None else self._device()
        if self.highest is not None and self.highest[0] == device:
            return self.highest
        api = switch.api if switch is not None else SYSTEM
        try:
            original = switch.original if switch is not None else api.current(device) if device else None
            mode = highest_mode(api.modes(device), original) if device else None
        except Exception:
            log.exception('reading the display modes failed')
            mode = None
        self.highest = (device, mode.hz if mode is not None else None)
        return self.highest

    def start_rate(self):
        """The video's rate at the speed the file started at (what the display mode is picked for), or
        None while it is not known."""
        return self.fps * self.start_speed if self.fps else None

    def skipped(self):
        """'Frames skipped: 30 fps on a 24 Hz display' while the video's rate at the current speed is
        above the display's (a speed change keeps the mode), else '' (also while Motion makes its pictures with
        every frame: docs/plugins/motion.md, "Frames faster than the refreshes")."""
        window = self.window
        fps = self.fps
        if not window.loaded or not fps or window.motion_faster_key() is not None:
            return ''
        if self.switched is not None:
            hz = self.switched.exact or hz_rate(self.switched.mode.hz)
        else:
            shown = window.display_fps
            hz = shown if isinstance(shown, (int, float)) and not isinstance(shown, bool) and shown > 0 \
                else hz_rate(self.display_hz) if self.display_hz else None
        rate = fps * window.speed.value()
        if hz is None or rate <= hz * (1 + display_mode.CADENCE_TOLERANCE):
            return ''
        return f'Frames skipped: {fps_label(rate)} fps on a {rate_label(hz)} display'

    def motion_note(self, level):
        """The Motion page's line on the display for a mode (`level`, config.MOTION_LEVELS' values)."""
        switch = self.switched
        if switch is not None and self.for_motion:
            back = "the video's rate" if self.policy != 'off' else rate_label(switch.original.hz)
            return (f'The display runs at {rate_label(switch.mode.hz, switch.exact)} for Motion; {back} again '
                    f'when Motion is off.')
        if self.window.motion_auto:
            return ''       # Auto asks the display nothing; its own line says why it gives what it does
        if level in ('partial', 'smooth', 'even') and self.left and self._device() in self.left:
            return 'The refresh rate was changed outside the player: Motion uses the rate the display runs at.'
        if level in ('partial', 'smooth'):
            return 'In full screen the display runs at its highest rate while Partial or Smooth is on.'
        if level == 'even' and self.policy == 'off':
            return ("In full screen the display first runs at a whole multiple of the video's rate where it has "
                    'one; Remove judder then has nothing to do.')
        return ''

    def motion_changed(self):
        """What Motion asks of the display may have changed (the Motion mode, its cap, the video)."""
        self.evaluate()
        self._refresh_menu()

    def _target(self, modes, original, device, wish):
        """(the mode to run at or None, whether it is Motion's): Partial and Smooth take the highest
        mode, Remove judder a whole multiple where Match is off; else Match's choice."""
        refused = {hz for dev, hz in self.refused if dev == device}
        if wish == 'highest':
            mode = highest_mode(modes, original, refused)
            if mode is not None:
                return mode, True
        if wish == 'multiple' and self._match() == 'off':
            return multiple_mode(self.start_rate(), modes, original, refused), True
        if self._match() == 'off':
            return None, False
        return choose_mode(self.start_rate(), modes, original, self._match()), False

    def evaluate(self):
        """Switch, re-switch or restore for the current state: Match's choice, or Motion's
        (window.motion_wish: Partial and Smooth take the highest mode, Remove judder a whole multiple).
        Where that starts or ends Match's hold on the video's mode, Motion's picture is set again. Nothing once
        closed: a motion, screen or window change the event loop still delivers after the close switches nothing."""
        if self.closed:
            return
        self._evaluate()
        self._hold_check()
        self._default_follow()

    def motion_default(self):
        """What Motion's Auto gives on this display for the video playing (AutoAnswer.level), read again only once
        an input may have changed (_default_follow): 'even' (Remove judder) where Match the display to the video would
        find no mode for it here that the player may use (none at its rate or a whole multiple of it, that mode
        refused this session, the display's mode set outside the player: `left`, or another player window holding a
        switch, which keeps Match from it: `held`) and the rate the display runs at (as the renderer reads it) shows
        its frames for uneven times (motion.has_new_pictures, at the file's start speed); else 'off', also where the
        file has no frame rate of its own (Match's reading: a stated rate is taken as it is), the display's modes
        cannot be read, or the rate it runs at is not known (as for the renderer); None while the video's rate is
        not settled, or nothing plays. The same in a window and in full screen, with Match on or off; it reads the
        display (the desktop's mode while switched) and never changes it (PlayerWindow.motion_asks_display)."""
        if self._default_stale:
            self.default, self._default_stale = self._read_default(), False
        return self.default.level

    def _default_follow(self):
        """An input of Motion's Auto may have changed (the video's rate, the display, its modes, a refusal): read again
        at once where Motion follows Auto, the window told where the level changed and an open Motion page drawn
        again where the answer did (its reason, its rates); else when it next asks."""
        self._default_stale = True
        if self.closed or not self.window.motion_auto:
            return
        before = self.default
        if self.motion_default() != before.level:
            self.window.motion_default_changed()
        if self.default != before:
            menu = getattr(self.window, 'settings_menu', None)
            if menu is not None:
                menu.refresh_picture()      # deferred; a page whose rows did not change is left as it is

    def _read_default(self):
        """motion_default's AutoAnswer, read now."""
        if self.closed or not self.window.loaded or not self.fps_known:
            return AutoAnswer()
        return self.auto_answer(self.fps, self.start_speed)

    def auto_answer(self, fps, speed=1.0):
        """Auto's AutoAnswer (motion_default's condition) for a video at `fps` (None: no rate of its own) played from
        `speed`, on the display the window is on now; also for the preparation's calibration clips
        (LocalPlayerWindow._prepare_context). Reads the display only."""
        if not fps:
            return AutoAnswer('off', 'rate')
        rate = fps * speed
        switch = self.switched
        api = switch.api if switch is not None else SYSTEM
        try:
            device = switch.device if switch is not None else self._device()
            original = switch.original if switch is not None else api.current(device) if device else None
            modes = api.modes(device) if device else []
        except Exception:
            if not self._auto_unread:
                log.exception('reading the display modes failed')
            self._auto_unread = True
            return AutoAnswer('off', 'unread', rate)
        self._auto_unread = False
        if original is None or not modes:
            return AutoAnswer('off', 'unread', rate)
        mode = None if device in self.left else choose_mode(rate, modes, original, 'same')
        refused = mode is not None and (device, mode.hz) in self.refused
        # another player window's switch keeps Match from any switch (_switch): a mode that needs one is not used
        held = mode is not None and not refused and mode.hz != original.hz and self._held_elsewhere()
        if mode is not None and not refused and not held:
            return AutoAnswer('off', 'fits', rate, original.hz, mode.hz)
        hz = self._desktop_rate(api, device, original)
        if hz is None:
            return AutoAnswer('off', 'hz', rate)
        if not motion.has_new_pictures('even', hz, fps, speed):
            slower = motion.vsyncs_per_frame(hz, fps, speed) < 1 - display_mode.CADENCE_TOLERANCE
            return AutoAnswer('off', 'slower' if slower else 'even', rate, original.hz, exact=hz)
        why = 'left' if device in self.left else 'none' if mode is None else 'refused' if refused else 'held'
        return AutoAnswer('even', why, rate, original.hz, mode.hz if mode is not None else 0, hz)

    def _desktop_rate(self, api, device, original):
        """The rate the display runs at, as the renderer reads it (display_mode.window_rate: the exact rate, else the
        one Windows' whole rate stands for, 59 -> 59.94); while switched, the desktop mode's (its exact rate is not
        read then). None where it is not known: Windows' 0 or 1 is the hardware's default, no rate (whole_rate),
        and no exact rate stands in (the renderer then gets none either)."""
        if self.switched is None:
            try:
                exact = api.exact_rate(device)
            except Exception:
                exact = None
            if exact and exact > 0:
                return float(exact)
        hz = whole_rate(original)
        return hz_rate(hz) if hz else None

    def _held_elsewhere(self):
        """Another running player window holds a display switch (its marker): Match switches nothing meanwhile."""
        marker = read_marker(MARKER)
        return marker is not None and marker.get('pid') != os.getpid() and owner_running(marker)

    def motion_default_line(self):
        """The Motion page's line on Auto (AUTO_ON, AUTO_OFF, AUTO_RULE)."""
        level = self.motion_default()
        answer = self.default
        values = {'fps': f'{fps_label(answer.rate)} fps{self._from_speed()}' if answer.rate else '',
                  'hz': rate_label(answer.hz, answer.exact or None) if answer.hz or answer.exact else '',
                  'mode': rate_label(answer.mode) if answer.mode else ''}
        if level == 'even':
            return AUTO_ON.format(why=AUTO_ON_WHY[answer.why].format(**values), **values)
        if level == 'off':
            return AUTO_OFF.format(why=AUTO_OFF_WHY[answer.why].format(**values))
        return AUTO_RULE

    def _hold_check(self):
        """Match's hold on the video's mode started or ended: Motion's picture is set again."""
        if self.holds_video_rate() != self._held:
            self._held = not self._held
            self.window.motion_hold_changed()

    def _evaluate(self):
        window = self.window
        asks = self._applies() and window.motion_asks_display()
        wish = window.motion_wish(self.start_speed) if asks else None
        if (self._match() == 'off' and wish is None) or not self._applies():
            self.reason = self.why = ''
            self.for_motion = False
            self.restore_mode()
            return
        if self.switched is None and self.left:
            device = self._device()
            if device in self.left:     # its mode was set outside the player while switched (display_settled)
                self.reason, self.why = self.left[device], 'set outside the player'
                self.for_motion = False
                self._read_display_rate()
                return
        if not self.fps_known:
            return                  # evaluated again once the picture rate is settled
        if self.fps is None and wish != 'highest':
            self.reason = 'Frame rate unknown or variable: the display keeps its rate'
            self.why = 'variable fps'
            self.for_motion = False
            self.restore_mode()
            self._read_display_rate()
            return
        api = self.switched.api if self.switched else SYSTEM
        try:
            device = self.switched.device if self.switched else self._device()
            original = self.switched.original if self.switched else api.current(device)
            modes = api.modes(device) if device else []
            mode, self.for_motion = self._target(modes, original, device, wish) if device else (None, False)
        except Exception:
            log.exception('reading the display modes failed')
            return
        if original is not None:
            self.display_hz = whole_rate(original)     # the desktop's rate (what a restore returns to)
        rate = self.start_rate()
        if mode is None and wish == 'multiple' and self._match() == 'off':
            self.reason = (f'No whole multiple of {fps_label(rate)} fps on this display{self._from_speed()}: '
                           f'Remove judder evens out the frames')
            self.why = f'no multiple of {fps_label(rate)}'
            self.for_motion = False
            self.restore_mode()
            return
        if mode is None and rate is None:
            # Partial or Smooth found no mode for a video whose rate is unknown
            self.reason, self.why = 'Frame rate unknown or variable: the display keeps its rate', 'variable fps'
            self.for_motion = False
            self.restore_mode()
            return
        if mode is None or (device, mode.hz) in self.refused:
            # the rate is known here: a rate without a mode says so, whatever it is (whether frames are
            # skipped follows the current speed: skipped)
            self.reason = (f'No {fps_label(rate)} fps mode on this display{self._deinterlaced()}{self._from_speed()}'
                           if mode is None
                           else f'{rate_label(mode.hz)} is not used on this display (see the last message)')
            self.why = f'no {fps_label(rate)} mode' if mode is None else f'{rate_label(mode.hz)} refused'
            self.restore_mode()
            return
        self.reason = self.why = ''
        if self.switched is not None:
            if mode.hz == self.switched.mode.hz:
                return
            if mode.hz == original.hz:
                self.restore_mode()
                return
        elif original is None or mode.hz == original.hz:
            self.reason = f'The display already runs at {rate_label(mode.hz)}'
            self.why = 'already'
            return
        self._switch(api, device, original, mode)

    def _hdr(self):
        try:
            info = display_probe.display_info(int(self.window.winId()))
        except Exception:
            return None
        return None if info is None else info.hdr_enabled

    def _switch(self, api, device, original, mode):
        if self._held_elsewhere():
            self.reason = 'Another player window has changed the refresh rate'
            self.why = 'another window'
            return
        first = self.switched is None
        hdr_before = self._hdr() if first else self.switched.hdr_before
        if first:
            write_marker(MARKER, device, original)        # before the switch: a crash must find it
        try:
            ok = api.switch(device, mode)
        except Exception:
            log.exception('switching the display mode failed')
            ok = False
        if not ok:
            self.refused.add((device, mode.hz))
            if first:
                clear_marker(MARKER)
            else:
                # Still at the previous file's rate, which is wrong for this one.
                self.restore_mode(quiet=True)
            self.reason = f'The display refused {rate_label(mode.hz)}'
            self.why = f'{rate_label(mode.hz)} refused'
            self.window.show_text(f'Refresh rate: the display refused {rate_label(mode.hz)}', 3000)
            self._refresh_menu()
            return
        try:
            exact = api.exact_rate(device)
        except Exception:
            exact = None
        try:
            applied = api.current(device)
        except Exception:
            applied = None
        self.switched = Switch(api, Path(MARKER), device, original, mode, exact, hdr_before, applied)
        self._switch_serial += 1
        _CHANGED[0] = time.monotonic()
        _ACTIVE[id(self)] = self
        _hook_exit()
        rate = exact or float(FRACTIONAL.get(mode.hz, mode.hz))
        if self.backend.connected:
            self.backend.set('display-fps-override', rate)
        self._hold_playback()
        if self.for_motion:
            # picking the mode was the consent: one line says what changed and when it comes back
            back = "the video's rate" if self.policy != 'off' else rate_label(original.hz)
            self.window.show_text(f'Refresh rate {rate_label(mode.hz, exact)} for Motion · {back} again when '
                                  f'Motion is off', 4000)
            self.backend.note(f'Player: refresh rate {rate_label(mode.hz, exact)} for Motion '
                              f'({self.window.motion.currentText()}, {self._rate_words()})')
        else:
            self.window.show_text(f'Refresh rate {rate_label(mode.hz, exact)} · {self._rate_words()}', 3000)
            self.backend.note(f'Player: refresh rate {rate_label(mode.hz, exact)} for {self._rate_words()}')
        QTimer.singleShot(HDR_CHECK_MS, self.window, partial(self._check_hdr, self._switch_serial))
        self._refresh_menu()

    def _check_hdr(self, serial=None):
        """Whether the switch held keeps Windows HDR (HDR_CHECK_MS after it): HDR on before it (or as the player set
        it since) and read off now is a drop at that rate, which is then refused. `serial`: the switch the check was
        set for; one that runs once another switch is held (the next file's, Motion's) does nothing, as that switch
        has a check of its own. Where the display no longer runs the switch's mode (Windows put the desktop's back,
        or a mode was set outside the player) HDR off is no drop at that rate: display_settled reads the change. A
        mode that cannot be read counts as the switch's, and HDR off there is refused: nothing shows the display
        left that mode, and a switch kept with HDR dropped would show HDR video without HDR."""
        switch = self.switched
        if switch is None or (serial is not None and serial != self._switch_serial):
            return
        hdr = self._hdr()
        if switch.hdr_before is True and hdr is False:
            try:
                mode = switch.api.current(switch.device)
            except Exception:
                log.exception('reading the display mode failed')
                mode = None
            if mode is not None and mode not in (switch.mode, switch.applied):
                self._follow_display()
                return
            request = self._hdr_request
            if request is not None and request[0] == switch.device and request[1] is True:
                late = request[2] + HDR_READ_S - time.monotonic()
                if late > 0:
                    # the player turned HDR on here: the display's reading may not follow yet (HDR_READ_S), so it
                    # counts as a drop only if it still reads off then
                    QTimer.singleShot(int(late * 1000) + 1, self.window, partial(self._check_hdr,
                                                                                 self._switch_serial))
                    self._follow_display()
                    return
            self.refused.add((switch.device, switch.mode.hz))
            self.restore_mode(quiet=True)
            self._default_follow()
            self.reason = f'HDR turned off at {rate_label(switch.mode.hz)}, so that rate is not used'
            self.why = f'{rate_label(switch.mode.hz)} drops HDR'
            self.window.show_text(f'HDR turned off at {rate_label(switch.mode.hz)} · refresh rate restored', 4000)
            self._refresh_menu()
            # Windows is still turning HDR back on now: follow the output once it has.
            QTimer.singleShot(HDR_CHECK_MS, self.window, self._follow_display)
        self._follow_display()

    def _follow_display(self):
        """The output (HDR on/off, peak) follows the mode like a monitor change:
        RCA steps aside and mpv gets the new target (DisplayIntegration.reprobe). Nothing once closed (a follow-up
        queued after an HDR drop)."""
        if not self.closed:
            self.window.display.reprobe()

    def restore_mode(self, quiet=False):
        """Undo the switch (if any). True when one was undone."""
        switch = self.switched
        if switch is None:
            return False
        self.switched = None
        ok = undo(switch)
        _CHANGED[0] = time.monotonic()
        if not ok:
            self.pending.append(switch)     # tried again when the player closes, and at exit
        if not self.pending:
            _ACTIVE.pop(id(self), None)
        self._cancel_hold(resume=True)
        try:
            # mpv gets the rate the display runs at now (the desktop's, or another program's change since);
            # unreadable: mpv's own reading again
            if self.backend.connected and self.window.follow_display_rate(switch.api) is None:
                self.backend.set('display-fps-override', 0)
        except RuntimeError:        # the window is being destroyed
            pass
        if not ok:
            self.window.show_text('Could not restore the refresh rate · it returns when the player closes', 4000)
        elif not quiet and self.window.loaded:
            self.window.show_text(f'Refresh rate restored · {rate_label(switch.original.hz)}', 2000)
        self._hold_check()
        self._refresh_menu()
        return True

    # -- pause while the TV switches
    def _hold_playback(self):
        window = self.window
        if not self.hold or not window.loaded or window.paused or self.held:
            return
        self.window.request_pause()        # before held: our own before_pause would cancel it
        self.held = True
        self._hold_token += 1
        token = self._hold_token
        QTimer.singleShot(self.hold * 1000, window, lambda: self._release_hold(token))

    def _release_hold(self, token):
        if token == self._hold_token and self.held:
            self.held = False
            self.window.unpause()

    def _cancel_hold(self, resume=False):
        if self.held:
            self.held = False
            self._hold_token += 1
            if resume:
                self.window.unpause()

    # -- UI
    def status_line(self):
        switch = self.switched
        skipped = self.skipped()
        if switch is not None:
            what = f'Motion ({self.window.motion.currentText()})' if self.for_motion else self._rate_words()
            now = skipped or f'Now {rate_label(switch.mode.hz, switch.exact)} for {what}'
            return f'{now} · desktop {rate_label(switch.original.hz)}'
        if skipped:
            return skipped
        if self.reason:
            return self.reason
        if self.policy == 'off':
            return 'Off · the display keeps its rate'
        return 'Switches when a video plays in full screen'

    def _rate_words(self):
        words = self.rate_text or f'{fps_label(self.fps)} fps video'
        return words if self.start_speed == 1 else f'{words} at {self.start_speed:g}×'

    def _from_speed(self):
        """' (24 fps at 1.1×)': the rate a start speed other than 1× came from, else ''."""
        return '' if self.start_speed == 1 else f' ({fps_label(self.fps)} fps at {self.start_speed:g}×)'

    def _deinterlaced(self):
        return ' (deinterlaced video)' if self.rate_text.endswith('(deinterlaced)') else ''

    def rate_now(self):
        """'23.976 Hz' while switched, else None."""
        return rate_label(self.switched.mode.hz, self.switched.exact) if self.switched is not None else None

    def _read_display_rate(self):
        """The display's own rate (read-only), for a row that says why it is kept."""
        try:
            device = self._device()
            mode = SYSTEM.current(device) if device else None
        except Exception:
            log.exception('reading the display mode failed')
            mode = None
        if mode is not None:
            self.display_hz = whole_rate(mode)

    def row_value(self):
        """The main-page Refresh rate row (design 10 R4): Match and what it does now,
        short: 'On · 23.976 Hz' while switched ('Off · 120 Hz for Motion' while Motion
        has the display), else the rate kept and why ('120 Hz · no 23.976 mode'), or
        'On · in full screen' while windowed. The page's status line has the long form."""
        policy = POLICY_SHORT[self.policy]
        rate = self.rate_now()
        skipped = ' · frames skipped' if self.skipped() else ''     # as the status line says
        if rate:
            return f'{policy} · {rate}' + (' for Motion' if self.for_motion else '') + skipped
        if skipped:
            return policy + skipped
        if self.policy == 'off':
            return policy
        if not self.window.loaded:
            return policy
        if not self.fullscreen or self.minimized:
            return f'{policy} · in full screen'
        if not self.fps_known:
            return f'{policy} · …'
        kept = rate_label(self.display_hz) if self.display_hz else ''
        if self.why == 'already':
            return f'{policy} · {kept}' if kept else policy
        if self.why:
            return f'{kept} · {self.why}' if kept else f'{policy} · {self.why}'
        return f'{policy} · {kept}' if kept else policy

    def main_rows(self):
        # the Video page's row names Sync to the display only where the viewer turned it from its default
        value = self.row_value() + (' · display sync off' if self.sync != SYNC_DEFAULT else '')
        return [('video', ('Refresh rate', value, 'sine-wave', 'refresh'))]

    def status_text(self, page):
        return self.status_line() if page in self.PAGES else None

    def live_value(self):
        """What the menu re-renders on (LocalSettingsMenu.live_values)."""
        return self.sync_value()

    def fill(self, menu, page):
        if page not in self.PAGES:
            return False
        if page == 'refresh':
            menu.status_note = menu.note(self.status_line())
            matching = self.policy != 'off'
            menu.toggle_row(MATCH_TITLE, '', matching,
                            menu._stay(page, lambda: self.set_policy('off' if matching else 'same'), MATCH_TITLE))
            menu.note("On, the display runs at the video's rate (24p → 24 Hz), or at the nearest whole "
                      'multiple where it has no such mode (25p → 50 Hz). Motion\'s Partial and Smooth run the '
                      'display at its highest rate while they are on, and Remove judder at a whole multiple, '
                      'whatever is chosen here.', 'muted')
            every = self.every_frame
            menu.toggle_row(EVERY_FRAME_TITLE, '', every,
                            menu._stay(page, lambda: self.set_every_frame(not every), EVERY_FRAME_TITLE),
                            reason=None if matching else NEEDS_MATCH)
            menu.note("With Match on, a faster speed that puts the video above the display's rate (24p at 1.5× on "
                      '24 Hz) shows one picture a refresh, where frames would be skipped: every frame used below '
                      '2 frames a refresh, evened out with some frames not shown below 4; the display keeps its '
                      'rate. While Motion is off or on Remove judder; the Motion row says what runs, or why it '
                      'cannot.', 'muted')
            hold_title = 'Pause while the TV switches'      # a slider over the steps
            menu.step_slider({'title': hold_title, 'value': 'Off' if not self.hold else f'{self.hold} s',
                              'glyph': 'timer-pause-outline',
                              'tip': 'Many TVs show a black screen for a few seconds while they switch. Playback '
                                     'waits this long, so you miss nothing.',
                              'steps': [{'label': 'Off' if not seconds else str(seconds),
                                         'title': 'Off' if not seconds else f'{seconds} s',
                                         'checked': self.hold == seconds, 'enabled': True, 'tip': '',
                                         'change': seconds} for seconds in HOLD_SECONDS]},
                             lambda step: (self.set_hold(step['change']), menu.options(page, hold_title)))
            menu.note('Only in full screen: the desktop rate comes back when you leave full screen, close '
                      'the file or quit. Not needed with VRR (G-Sync/FreeSync) when your TV keeps it on '
                      'for video.', 'muted')
            menu.section('Sync to the display')
            on = self.sync == 'display-resample'
            value = self.sync_value()        # the switch says On / Off: the row names only the detail
            detail = value.partition(' · ')[2] if value.startswith(('On', 'Off')) else value
            menu.toggle_row('Sync video to the display', detail, on,
                            menu._stay(page, lambda: self.set_sync('audio' if on else 'display-resample'),
                                       'Sync video to the display'))
            menu.note('Shows each frame for whole refreshes of the display and plays up to 1 % faster or '
                      'slower to fit its rate (the sound is resampled to match), so no frame is dropped or '
                      'repeated to keep up with the sound. Not with bitstreamed sound (passthrough or Dolby '
                      'Digital encoding).', 'muted')
        return True

    def _refresh_menu(self):
        menu = getattr(self.window, 'settings_menu', None)
        if menu is not None:
            menu.refresh_status()


FEATURES = (RefreshRateFeature,)
