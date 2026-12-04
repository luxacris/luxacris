# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The picture rate: the frame rate through the filters, the field check under Deinterlacing
Auto, film restored from 3:2 pulldown, and the playback speed (picture_rate, field_check)."""
import os
import time

from PySide6.QtCore import QTimer

from .config import DEINTERLACERS, DITHERS
from . import field_check, gpu_api
from .display_mode import snap_fps
from .local_disc import asked_edition, playing_edition
from .picture_rate import PictureRate, fps_text


class RateMixin:
    """The picture rate. A part of PlayerWindow (app.py)."""

    # mpv's deinterlacer under Deinterlacing Auto hands the VO one frame per field: measured on a 1080i
    # 29.97 clip, estimated-vf-fps 59.94 against container-fps 29.97 on Vulkan (bwdif after vulkan-copy)
    # and on Direct3D 11 (d3d11vpp after d3d11va); tests/test_quality_tiers_mpv.py checks it (design 11.20)
    FIELD_RATE = 2
    # The copy decoder at film rates on Direct3D 11 (design 11.10, "The copy decoder at film rates"): d3d11va's frames
    # map with a wait for the decoder in the frame's GPU time at 1080p film rates (5.7-9.5 ms against 0.04-0.7 ms at
    # 120 frames a second), and d3d11va-copy has none. Up to this size and rate, progressive.
    FILM_COPY_SIZE = (1920, 1088)
    FILM_COPY_FPS = 30.5
    # Film in 3:2 pulldown (field_check's film verdict, design 11.8): FFmpeg's field matching puts each film frame's
    # two fields back together, a deinterlacer takes only the frames it leaves combed, and decimation drops the
    # repeated frame of each five, so mpv renders 4 frames of every 5: 23.976 a second for 29.97. CPU filters, so
    # the frames must be in memory (software decoding or a copy-back decoder); only at the pulldown's rates
    # (FILM_RATES, the rate each is given to the filters as), and up to FILM_MAX_SIZE: per 29.97 frame the filters
    # took 1.7 ms of one CPU core at 480 lines, 12.4 ms at 1080 and 46 ms at 2160, over the 33.4 ms a frame lasts
    # (an AMD Ryzen 9 7900X; mpv's own deinterlacer 0.24, 1.9 and 9.9 ms).
    FILM_LABEL = "luxacris-film"
    FILM_RATE = 4 / 5
    FILM_RATES = {30000 / 1001: "30000/1001", 30.0: "30"}
    FILM_STEPS = {30000 / 1001: "1001/30000", 30.0: "1/30"}      # a frame's time at each rate, for film_times
    FILM_BACK_S = 1                 # a frame time this much before the last is the file's clock starting again
    FILM_MAX_SIZE = (1920, 1088)
    FILM_FAILED = f"Disabling filter {FILM_LABEL} because it has failed"
    # The formats field matching reads its fields' match from (8 bits); the fields it puts together come from the
    # frame as decoded, so 10 bits, 4:2:2, the chroma location and HDR's metadata stay as they are.
    FILM_MATCH_FORMATS = "yuv420p|yuv422p|yuv444p|yuv411p|yuv440p"
    # A copy-back decoder's frames (nv12, p010) are converted for field matching, which drops their chroma location:
    # the chain ends by naming it again (scale's out_chroma_loc: measured, the frames unchanged, as decoded in
    # software), by mpv's name of it (video-params) -> FFmpeg's. An unknown location is left unnamed.
    FILM_CHROMA = {"mpeg2/4/h264": "left", "mpeg1/jpeg": "center", "uhd": "topleft", "top": "top",
                   "bottom-left": "bottomleft", "bottom": "bottom"}
    # While the film's frames are restored, they are let go (pulldown_off: deinterlaced, as where mpv's filter fails)
    # where the filters prove wrong for the video, in reads in a row of the Playback log's record of dropped frames
    # (_drops_read: every DROPS_INTERVAL_MS while a video plays, not in its settling time):
    # - the video falls behind, FILM_SLOW_READS reads in a row: it played less than FILM_PACE of the time at the
    #   playback speed. mpv runs its filters in its core, so frames they hold up hold up the video while the sound runs
    #   ahead (measured: 1.00 at 1080 on an AMD Ryzen 9 7900X; 0.25 to 0.35 at 2160, above FILM_MAX_SIZE, the sound
    #   11 s ahead after 16 s). Filters that fell behind at a speed are tried again at a lower one. A read in which
    #   the video did not move at all counts for nothing (the count waits), so one hold of the video that mpv does not
    #   report (its decoding or its output held: 1.5 to 5.2 s measured) is behind in two reads at most, those across
    #   its start and its end; a read across a shader compile, a change of speed or mpv's wait for the file
    #   (paused-for-cache) starts the count again;
    # - field matching left at least FILM_COMBED_SHARE of the frames combed, FILM_READS reads in a row: interlaced
    #   motion beside the film where the check's places had none (measured: 98 to 100 % with 60i tickers over film,
    #   38 to 48 % on video held for fields, film at most 13 %, with grain at 480 lines).
    FILM_PACE = 0.9
    FILM_SLOW_READS = 3
    FILM_READS = 2
    FILM_COMBED_SHARE = 0.25

    @classmethod
    def film_filter(cls, order, rate, chroma=None):
        """The labelled `vf` entry that restores the film's frames, for the field order idet read, the video's rate
        (a FILM_RATES key) and its chroma location as mpv names it (FILM_CHROMA). The rate comes first: decimation
        times its frames at a fixed step from its first, so where frames are missing (a gap in the file, a frame lost,
        those an exact seek decodes past) the frame before is held in their place, and each film frame keeps its own
        time against the sound; it also gives the filters the rate where the file names none (mpv then passes 0,
        which decimation refuses). Before it, the frames' times (film_times) are put on the rate's grid from the
        first frame's place on it, field_check.FILM_LEAD after it: the rate step gives each frame its own place
        whatever the file's times are rounded to and wherever its first frame falls, and passes the file's last
        frame (eof_action=pass, which drops a last frame at or before its place); field matching holds back one
        frame at the end, which takes a copy of the last (tpad). The last complete film frame comes out; where a
        file's last frames end a group of five partway, it can be shown once more at the very end (one picture, 42 ms:
        in 4 of 29 cases made with the field check's helper)."""
        location = cls.FILM_CHROMA.get(chroma)
        return (f"@{cls.FILM_LABEL}:lavfi=[{cls.film_times(rate)},"
                f"fps={cls.FILM_RATES[rate]}:eof_action=pass,tpad=stop=1:stop_mode=clone,"
                "split[film][match];"
                f"[match]format={cls.FILM_MATCH_FORMATS}[matched];"
                f"[matched][film]fieldmatch=order={order}:ppsrc=1:combmatch=full,"
                "bwdif=mode=send_frame:deint=interlaced,decimate"
                + (f",scale=out_chroma_loc={location}" if location else "") + "]")

    @classmethod
    def film_times(cls, rate):
        """The setpts in front of the rate step: the first frame (and the first after a frame without a time) on its
        nearest place of the rate's grid, field_check.FILM_LEAD after it, and each later frame its own step after the
        one before. A time that goes back more than FILM_BACK_S without a seek (a recording whose clock starts again,
        played without sound: mpv starts its playback again at the sound's) is taken as one frame's step instead, so
        the rate step does not drop the rest of the file. Quoted: the expression holds commas."""
        step = cls.FILM_STEPS[rate]
        return (f"setpts='if(isnan(PREV_INPTS),round(PTS*TB/({step}))*({step})/TB+{field_check.FILM_LEAD}/TB,"
                f"PREV_OUTPTS+if(lt(PTS-PREV_INPTS,-{cls.FILM_BACK_S}/TB),({step})/TB,PTS-PREV_INPTS))'")

    def _init_rate(self):
        """The picture rate's, Auto deinterlacing's and the decoder copy's state on a new window
        (PlayerWindow.__init__)."""
        self.deinterlace_active = None   # mpv's deinterlace-active (None: no frame yet)
        # Deinterlacing Auto's check of the picture (field_check): its verdict for this file, None
        # before one; a clearly progressive picture is not deinterlaced.
        self.field_check = field_check.FieldCheck(self)
        self.field_check.finished.connect(self._fields_checked)
        self.field_verdict = None
        self.field_unchecked = ''        # why Auto's check does not run for this file ('' when it may)
        self._picture_rate_said = None   # the settled rate the Playback log last named
        self._picture_rate_queued = False
        # A frame has gone through mpv's filters (video-out-params/pixelformat, then deinterlace-active
        # asked): at file-loaded mpv reports a video-params without a frame and deinterlace-active
        # false, and the deinterlacer's true only 15-190 ms later.
        self._frame_out = None           # video-out-params/pixelformat as last seen
        self._frame_read = False         # deinterlace-active was read after a frame went through
        self._frame_asking = 0           # deinterlace-active asks not answered yet
        self._frame_restart = False      # the file's playback-restart has come (_frame_restarted)
        self._file_serial = 0            # start-file count: a reply for an earlier file is dropped
        self.video_fps = None
        self.video_fps_estimated = False    # video_fps is mpv's estimate from frame timestamps
        self._estimate_held = None       # mpv's estimate, come before the window's deinterlace-active answer
        # A zero-copy decoder whose frames this mpv cannot deinterlace (Vulkan Video:
        # no bwdif_vulkan in the bundled FFmpeg) is swapped for its copy-back variant
        # for that video, and the player says so; deint_failed when even that failed.
        self.deint_copy = ''
        self.deint_failed = False
        self._deint_pending = False      # failed before hwdec-current was known
        self.film_copy = ''              # the copy decoder this file decodes with at film rates (_film_copy_check)
        # Film in 3:2 pulldown (FILM_LABEL): the copy-back decoder this file went to for it, why its frames were let go
        # ('' when they were not: mpv's filter failed, or FILM_PACE, FILM_READS; a rate or size it cannot run at is
        # _film_blocked), and the filter as mpv has it
        self.pulldown_copy = ''
        self.pulldown_off = ''
        self._film_sent = ''             # the film filter's vf entry as mpv has it ('' when it has none)
        self._film_loading = False       # another file is loading: nothing is sent for the film until it starts
        # the last drop-record read's (time asked, position, frames left combed) that counted or waited
        self._film_last = None
        self._film_strikes = (0, 0)      # reads in a row with the video behind, with the frames left combed
        self._film_off_speed = None      # the playback speed its filters fell behind at (None: not let go for that)
        self._film_speed_at = float("-inf")     # when the playback speed last changed (time.monotonic)
        self._film_cache_at = float("-inf")     # when mpv last started or stopped waiting for the file's data

    def _forget_video_rate(self):
        """A new file, or none (_forget_video): the last file's rate, field check and decoder copy (its film filter
        leaves mpv's chain in the apply_picture each caller runs next, with no verdict: _send_film)."""
        self.video_fps, self.video_fps_estimated, self._estimate_held = None, False, None
        self.field_check.cancel()           # the last file's check (and verdict) says nothing of this one
        self.field_verdict = None
        self.field_unchecked = ''
        self._picture_rate_said = None
        self._file_serial += 1              # a deinterlace-active reply for the last file is dropped
        self._frame_out, self._frame_read, self._frame_asking, self._frame_restart = None, False, 0, False
        self.deint_copy, self.deint_failed, self._deint_pending = '', False, False
        self.film_copy = ''
        self.pulldown_copy, self.pulldown_off = '', ''
        self._film_loading = False
        self._film_last, self._film_strikes, self._film_off_speed = None, (0, 0), None
        combed, self.backend.still_combed = getattr(self.backend, "still_combed", 0), 0
        if combed > 1:
            self.backend.note(f"Player: film in 3:2 pulldown: mpv's field matching left {combed} frames of the last "
                              "video combed and deinterlaced each (its line is logged once a video)")
        self.deinterlace_active = None

    def _video_rate_of(self, estimate):
        """The video's own rate from mpv's estimated-vf-fps, which mpv measures after its filters: while it
        deinterlaces, one frame per field (FIELD_RATE), so the video's rate is the estimate over FIELD_RATE
        (filtered_fps doubles it again while deinterlacing lasts); while the film's frames are restored, 4 of 5
        (FILM_RATE)."""
        if self.deinterlace_active:
            return estimate / self.FIELD_RATE
        return estimate / self.FILM_RATE if self._film_running() else estimate

    def _take_estimate(self, estimate):
        """mpv's estimated-vf-fps for a file without a frame rate of its own. Read once the window's own
        deinterlace-active answer is in, for every frame asked about (picture_rate's frame: the file's first, or
        the first from another decoder): the observed one says false at file-loaded and true only later, so an
        estimate come before it is held until then (_frame_deinterlace)."""
        if not self.video_fps and not (self._frame_read and not self._frame_asking):
            self._estimate_held = estimate
            return
        self._estimate_held = None
        self._video_format_changed(force=self._set_fps(self.video_fps or self._video_rate_of(estimate),
                                                       estimated=not self.video_fps))

    def filtered_fps(self):
        """The frames per second mpv's filters hand the VO at 1x: the video's rate, twice it while mpv
        deinterlaces (deinterlace-active: one frame per field), 4 of 5 while the film's frames are restored from
        3:2 pulldown (FILM_RATE). None while the rate is unknown.
        The picture rate's fps (picture_rate), which Motion and Fit to this GPU read."""
        if not self.video_fps:
            return None
        if self.deinterlace_active:
            return self.video_fps * self.FIELD_RATE
        return self.video_fps * (self.FILM_RATE if self._film_running() else 1)

    def picture_rate(self):
        """The video's picture rate (picture_rate.PictureRate): what mpv renders a second after
        deinterlacing, for Motion, Fit to this GPU, Dithering and Refresh rate alike. Settled once the
        first frame went through mpv's filters (video-out-params/pixelformat) and deinterlace-active,
        asked then, has answered (the file's own frame rate is known by then, if it has one), Deinterlacing
        Auto's check is done and mpv has applied its verdict, and no decoder swap for the deinterlacer, or for
        the film restored from 3:2 pulldown, is under way."""
        auto = DEINTERLACERS[self.deinterlace.currentText()] == "auto"
        active = self.deinterlace_active
        if not auto and active is None:
            active = False              # Off: mpv deinterlaces nothing
        has_video = bool(self.selected_video()) if self.media_tracks else True
        checking = auto and bool(active) and self.field_check.running
        # deinterlace=no sent, not applied yet
        applying = bool(active) and (self._left_progressive() or bool(self._film_sent))
        # A decoder swapped for its copy-back variant for the deinterlacer (11.10) or the film's frames: its frames
        # come next. Over once mpv reports that decoder, or software decoding instead (hwdec-current empty or "no").
        switching = auto and (self._deint_pending or (bool(self.deint_copy) and not self.deint_failed
                                                      and self.hwdec not in (self.deint_copy, "", "no")))
        switching = switching or self._film_switching()
        frame = self._frame_read and not self._frame_asking
        settled = (not has_video) or (frame and active is not None and not checking and not applying
                                      and not switching)
        return PictureRate(self.filtered_fps(), self.video_fps, bool(active) and bool(self.video_fps), settled,
                           self.video_fps_estimated, self._left_progressive() and not active,
                           self._film_running() and bool(self.video_fps))

    def _picture_rate_changed(self):
        """The picture rate (or whether it is settled) may have changed: Dithering re-plans, the
        Playback log names a new settled rate, and picture_rate_changed tells the rest (once per turn)."""
        if self._picture_rate_queued:
            return
        self._picture_rate_queued = True
        QTimer.singleShot(0, self, self._picture_rate_now)

    def _picture_rate_now(self):
        self._picture_rate_queued = False
        rate = self.picture_rate()
        if rate.settled and rate.fps and self.loaded:
            said = (rate.fps, rate.deinterlaced, rate.estimated, rate.kept_progressive)
            if said != self._picture_rate_said:
                self._picture_rate_said = said
                self._player_note(rate.log_line())
            self._film_copy_check(rate)
        planned = self._dither_planned
        if planned is not None and self._dither_plan(planned[0]) != planned[1]:
            self.apply_picture()        # Dithering's rate rule (and its status) at the new rate
        self.picture_rate_changed()

    def picture_rate_changed(self):
        """The picture rate changed or settled. Follow Motion's Auto at that rate."""
        self._motion_follow_default()

    def _frame_through(self, data):
        """video-out-params/pixelformat: a frame has gone through mpv's filters (a new file's first, or
        the first from another decoder). Whether mpv deinterlaces it is asked now: the observed
        deinterlace-active may come after it."""
        if not data or data == self._frame_out:
            return
        self._frame_out = data
        self._ask_deinterlace()

    def _frame_restarted(self):
        """playback-restart: the file's first frame has gone through mpv's filters. A file in the same
        output format as the last one may bring no new video-out-params/pixelformat (mpv sends a property
        only when it differs from the value it last sent), so deinterlace-active is asked once both this
        and the frame's video-params have come (mpv may send the property change after the event)."""
        self._frame_restart = True
        self._frame_after_restart()

    def _frame_after_restart(self):
        if (not self._frame_restart or self._frame_read or self._frame_asking
                or not (self.video_params or {}).get("pixelformat")):
            return                      # no restart yet, read already, being asked, or no video frame
        self._ask_deinterlace()

    def _ask_deinterlace(self):
        self._frame_asking += 1
        serial = self._file_serial
        self.query("deinterlace-active", lambda value: self._frame_deinterlace(serial, value))

    def _frame_deinterlace(self, serial, value):
        if serial != self._file_serial:
            return                      # asked for an earlier file
        self._frame_asking = max(0, self._frame_asking - 1)
        self._frame_read = True
        self._deinterlace_now(None if value is None else bool(value))
        if self._estimate_held:
            self._take_estimate(self._estimate_held)    # held again while another ask is pending
        self._picture_rate_changed()

    def _deinterlace_now(self, active):
        """mpv's deinterlace-active, observed or asked."""
        if active == self.deinterlace_active:
            return
        self.deinterlace_active = active
        self._motion_rates_changed()     # one frame per field: Motion's rate doubles, the budget halves
        self._follow_screen()            # and the frames may now come at the display's rate (screen_lag)
        self._picture_rate_changed()     # and Dithering's and Refresh rate's
        self._check_fields()             # Auto: is the picture really interlaced?
        self._update_stats()

    def _check_fields(self):
        """Deinterlacing Auto: mpv deinterlaces this file's frames (marked interlaced). Check the picture
        once per file (field_check), of the video track and edition playing, a plain local file only; meanwhile
        mpv deinterlaces."""
        if (self.field_verdict is not None or self.field_check.running or not self.deinterlace_active
                or DEINTERLACERS[self.deinterlace.currentText()] != "auto" or not field_check.ENABLED):
            return
        self.field_unchecked = field_check.unchecked(self.source)
        if self.field_unchecked:
            return
        video = self.selected_video() or {}
        # With no edition requested, the helper plays mpv's default just as the player does.
        self.field_check.start(self.source, video.get("id"), asked_edition(self))

    def _edition_named(self):
        """The verdict and mpv's name for its default can arrive in either order."""
        if asked_edition(self) is None:
            edition = playing_edition(self)
            if edition is not None:
                field_check.FieldCheck.name_default(self.source, edition)

    def _fields_checked(self, key, verdict):
        self.field_verdict = verdict
        self._edition_named()
        took = f", {verdict.seconds:.1f} s" if verdict.seconds else ""
        if verdict.progressive is True:
            outcome = f"the picture is progressive ({verdict.summary()}{took}): not deinterlaced"
        elif verdict.film:
            blocked = self._film_blocked()
            outcome = (f"the picture is film in 3:2 pulldown ({verdict.summary()}{took}): "
                       + (f"deinterlaced, its film frames not restored: {blocked}" if blocked
                          else "its film frames are restored"))
        elif verdict.progressive is False:
            outcome = f"the picture is interlaced ({verdict.summary()}{took}): deinterlaced"
        else:
            outcome = f"the check could not tell ({verdict.summary()}{took}): deinterlaced"
        self._player_note(f"Deinterlacing Auto: the frames are marked interlaced; {outcome}")
        if verdict.progressive is True and DEINTERLACERS[self.deinterlace.currentText()] == "auto":
            self.apply_picture()        # sends deinterlace=no
            self._zero_copy_again()
        elif self._film_wanted():
            self.apply_picture()        # the copy-back decoder, or deinterlace=no and the film filter (_send_film)
        self._picture_rate_changed()
        self._update_stats()

    # ------------------------------------------------------------------ film restored from 3:2 pulldown
    def _film_blocked(self):
        """Why the film's frames of a picture found to be film in 3:2 pulldown cannot be restored ('' when they can):
        only at the pulldown's own rates (FILM_RATES) and up to FILM_MAX_SIZE. Read anew as the rate becomes known
        (_set_fps: mpv's estimate may come after the check)."""
        if not self.video_fps:
            return "the video's frame rate is not known"
        if snap_fps(self.video_fps) not in self.FILM_RATES:
            return f"the video plays at {fps_text(self.video_fps)} fps, not the pulldown's 29.97 or 30"
        params = self.video_params or {}
        width, height = params.get("w") or 0, params.get("h") or 0
        if width > self.FILM_MAX_SIZE[0] or height > self.FILM_MAX_SIZE[1]:
            return (f"at {width}x{height} the CPU filters it needs cannot keep up (up to "
                    f"{self.FILM_MAX_SIZE[0]}x{self.FILM_MAX_SIZE[1]})")
        return ""

    def _film_wanted(self):
        """Deinterlacing Auto found this picture to be film in 3:2 pulldown and its film frames can be restored."""
        verdict = self.field_verdict
        return (DEINTERLACERS[self.deinterlace.currentText()] == "auto" and verdict is not None and verdict.film
                and not self.pulldown_off and not self._film_blocked())

    def _film_unrestored(self):
        """Why the film's frames of this picture, found to be film in 3:2 pulldown, are not restored ('' when they
        are, or can be)."""
        return self.pulldown_off or self._film_blocked()

    def _film_ready(self):
        """The film filter can run: wanted, and the decoder in use hands mpv's filters frames in memory (software
        decoding or a copy-back decoder)."""
        return self._film_wanted() and self.hwdec not in gpu_api.ZERO_COPY

    def _film_running(self):
        """mpv has the film filter and no longer deinterlaces: it renders the film's frames."""
        return bool(self._film_sent) and not self.deinterlace_active

    def _film_switching(self):
        """The decoder is on its way to the copy-back variant the film's filters need (over once mpv reports it, or
        software decoding instead)."""
        return (self._film_wanted() and bool(self.pulldown_copy) and not self._film_sent
                and self.hwdec not in (self.pulldown_copy, "", "no"))

    def _film_chroma_follows(self):
        """video-params: the film filter sent names the decoded chroma location again where it changed (a 4:2:2
        video's location changes no format the picture is applied for)."""
        if self._film_sent and self._film_ready() and self._film_sent != self._film_entry():
            QTimer.singleShot(0, self, self.apply_picture)

    def _film_cache_changed(self):
        """paused-for-cache: mpv started or stopped waiting for the file's data (the video and the sound stop while it
        waits): the read across either starts the pace count again (_film_keeping_up)."""
        self._film_cache_at = time.monotonic()

    def _film_entry(self):
        """The film filter's vf entry for this video as it plays now (film_filter: its field order, rate and chroma
        location)."""
        return self.film_filter(self.field_verdict.field_order, snap_fps(self.video_fps),
                                (self.video_params or {}).get("chroma-location"))

    def _send_film(self):
        """The film filter into mpv's chain, or out of it, where that changed (apply_picture): a labelled entry, so
        the display's filter stays (`vf add` replaces the entry of the same label). The filters run on the CPU, so a
        zero-copy decoder first goes to its copy-back variant for this file (one decoder restart, as the
        deinterlacer's swap, or none where the deinterlacer's swap to it is under way); the filter follows once mpv
        reports it (hwdec-current: _film_decoder_changed). A new entry (another rate) replaces the one sent. Nothing
        while another file loads (_film_before_load)."""
        if self._film_loading:
            return
        if (self._film_wanted() and self.hwdec in gpu_api.ZERO_COPY and not self.pulldown_copy
                and self.deint_copy != f"{self.hwdec}-copy"):
            self.pulldown_copy = f"{self.hwdec}-copy"
            self.backend.note(f"Player: Deinterlacing Auto: film in 3:2 pulldown, its film frames restored on the "
                              f"CPU: decoding with {self.pulldown_copy} for this video")
            # A file-local option: mpv returns to the decoders asked for with the next file.
            self.backend.set("file-local-options/hwdec", self.pulldown_copy)
            self._tier_rendering_again()     # Fit to this GPU counts the frames of the new decoder only
        entry = self._film_entry() if self._film_ready() else ""
        if entry == self._film_sent:
            return
        if self._film_sent:
            self.backend.command("vf", "remove", "@" + self.FILM_LABEL)
        if entry:
            self.backend.command("vf", "add", entry)
        self._film_sent = entry
        self._film_last, self._film_strikes = None, (0, 0)
        self._drops_restart()               # mpv's chain is made again: the frames it drops meanwhile are no stutter
        self._motion_rates_changed()        # 4 frames of 5: Motion's rate and the budget follow (the sound's
        self._picture_rate_changed()        # delay in apply_picture's _motion_live, which comes next)

    def _film_before_load(self):
        """Another file is about to load (loadfile): the film filter leaves mpv's chain first, as mpv runs commands in
        order, so the next file's frames never meet it (zero-copy frames, which it cannot take, would fail it); until
        that file starts (start-file: _forget_video_rate), the last file's verdict sends nothing."""
        if self._film_sent:
            self.backend.command("vf", "remove", "@" + self.FILM_LABEL)
            self._film_sent = ''
        self._film_loading = True

    def _film_decoder_changed(self):
        """hwdec-current: the copy-back decoder (or software decoding) the film filter waited for is in use."""
        if self._film_ready() and not self._film_sent:
            self.apply_picture()

    def _film_failed(self):
        """mpv disabled the film filter (FILM_FAILED): this file is deinterlaced instead, and the player says why."""
        if not self._film_sent:
            return
        self._film_let_go("mpv's filter for it failed (the Playback log has mpv's words)",
                          "the film's frames could not be restored")

    def _film_keeping_up(self, position, asked, counting):
        """A read of the drop record (_drops_read: the video's position, when mpv was asked, and whether the read counts
        or only starts the count again): the film's frames are let go where the video falls behind, FILM_SLOW_READS
        reads in a row, or field matching leaves its frames combed, FILM_READS reads in a row. The count starts again
        at a read across a shader that held mpv's render (player_motion.STALL: a compile from an empty cache stops the
        video for seconds on Direct3D 11, and libplacebo says so once it is done), across a change of the playback speed
        (_film_speed_changed), and across the start or the end of mpv's wait for the file's data (_film_cache_changed:
        a file that cannot be read fast enough stops the video and the sound): none of them is the filters falling
        behind.
        A read in which the video did not move at all counts for nothing either way (a compile not yet logged, a hold
        of another kind): the count waits, so reads behind on either side of such reads still count in a row."""
        last = self._film_last
        self._film_last = (asked, position, getattr(self.backend, "still_combed", 0))
        if not (counting and last and self._film_running() and self.video_fps and position is not None
                and last[1] is not None and self._motion_stall_at < last[0] and self._film_speed_at < last[0]
                and self._film_cache_at < last[0]):
            self._film_strikes = (0, 0)
            return
        seconds, played = asked - last[0], position - last[1]
        if played == 0:                     # the video did not move at all: the count waits
            return
        if seconds <= 0 or played < 0:      # the video went back (looped): the count starts again
            self._film_strikes = (0, 0)
            return
        speed = self.playback_speed()
        frames, combed = played * self.video_fps, self._film_last[2] - last[2]
        behind = played < self.FILM_PACE * seconds * speed
        mixed = frames > 0 and combed >= self.FILM_COMBED_SHARE * frames
        slow, combs = self._film_strikes
        self._film_strikes = (slow + 1 if behind else 0, combs + 1 if mixed else 0)
        if self._film_strikes[0] >= self.FILM_SLOW_READS:
            self._film_off_speed = speed
            # the read's time as said, and the video's progress in it rounded down (past a difference's float
            # noise: 10.3 - 10.2 is 0.0999...): never FILM_PACE itself
            shown = round(seconds, 1)
            down = int(round(played * shown / seconds * 10, 6)) / 10
            at, asked_for = ((f" at {round(speed, 3):g}×", f", not {shown * speed:.1f} s") if speed != 1
                             else ("", ""))
            self._film_let_go(f"the CPU filters it needs fell behind{at} (the video played {down:.1f} s in "
                              f"{shown:.1f} s{asked_for})")
        elif self._film_strikes[1] >= self.FILM_READS:
            self._film_let_go(f"the picture has interlaced motion beside the film (field matching left {combed} of "
                              f"{round(frames)} frames combed)")

    def _film_speed_changed(self):
        """The playback speed changed (app.py's speed box): the pace count starts again, so that a read compares the
        video's progress with one speed's; film frames let go where their filters fell behind at a higher speed are
        restored again at this one (_film_try_again)."""
        self._film_speed_at = time.monotonic()      # the next read, across the change, starts the count again
        if self._film_try_again():
            self.apply_picture()            # the filter into the chain again (_send_film)
            self._update_stats()

    def _film_try_again(self):
        """Film frames let go where their filters fell behind at a speed are restored again below that speed, once,
        and the Playback log says so: at a change of speed, or Deinterlacing set to Auto again (_deinterlace_changed,
        whose apply_picture follows). Only where they would be restored but for the let-go (Deinterlacing Auto, a rate
        and size the filters run at; the verdict is film: the speed is kept only for this file's film): while Off, or
        blocked, nothing is restored and the reason and its speed stay, so that Auto again at that speed or a higher
        one leaves the film let go. Nothing while another file loads (_film_before_load): the let-go is the last
        file's, which that file's start forgets. True when restored (the caller applies the picture)."""
        speed = self.playback_speed()
        if (self._film_off_speed is None or speed >= self._film_off_speed or not self.pulldown_off
                or DEINTERLACERS[self.deinterlace.currentText()] != "auto" or self._film_blocked()
                or self._film_loading):
            return False
        self._film_off_speed, self.pulldown_off = None, ''
        self._player_note(f"Deinterlacing Auto: at {round(speed, 3):g}× the film's frames are restored again")
        return True

    def _film_let_go(self, why, note="the film's frames are no longer restored"):
        """This file's film frames are not restored any more (`why`, in the status and the Playback log): deinterlaced
        instead."""
        self.pulldown_off = why
        self._player_note(f"Deinterlacing Auto: {note}: {why}; deinterlaced")
        self.apply_picture()                # deinterlace=auto again, and the filter out of the chain
        self._update_stats()

    def _film_copy_check(self, rate):
        """Once the picture rate settles: on Direct3D 11 a progressive video up to FILM_COPY_SIZE at up to
        FILM_COPY_FPS that d3d11va decodes is decoded with d3d11va-copy for this file (one decoder restart, as
        the deinterlacer's swap; the Playback log and the renderer line say so). Not where LUXACRIS_HWDEC chose
        the decoder."""
        params = self.video_params or {}
        width, height = params.get("w") or 0, params.get("h") or 0
        if (self.film_copy or self.deint_copy or self.hwdec != "d3d11va" or self.render_api() != "d3d11"
                or rate.deinterlaced or not rate.fps or rate.fps > self.FILM_COPY_FPS
                or not 0 < width <= self.FILM_COPY_SIZE[0] or not 0 < height <= self.FILM_COPY_SIZE[1]
                or (os.environ.get("LUXACRIS_HWDEC") or "").strip()):
            return
        self.film_copy = "d3d11va-copy"
        self._player_note(f"Decoding with d3d11va-copy for this video ({width}x{height} at {rate.fps:g} fps on "
                          f"Direct3D 11: d3d11va's frames wait for the decoder in the frame's time there)")
        # A file-local option: mpv returns to the decoders asked for with the next file.
        self.backend.set("file-local-options/hwdec", self.film_copy)
        self._tier_rendering_again()     # Fit to this GPU counts the frames of the new decoder only

    def _zero_copy_again(self):
        """The decoder went to its copy-back variant only for the deinterlacer (11.10): with the picture
        left progressive, this file decodes zero-copy again (one decoder restart, as the switch was)."""
        if not self.deint_copy or self.deint_failed:
            return
        zero_copy = self.deint_copy.removesuffix("-copy")
        self.backend.note(f"Player: Deinterlacing Auto: not deinterlaced, so decoding with {zero_copy} "
                          f"again for this video")
        self.deint_copy = ''
        self.backend.set("file-local-options/hwdec", zero_copy)

    def playback_speed(self):
        """mpv's speed as the player sets it (1.0 without a speed control)."""
        speed = getattr(self, "speed", None)
        try:
            value = float(speed.value()) if speed is not None else 1.0
        except (TypeError, ValueError, RuntimeError):
            return 1.0
        return value if value > 0 else 1.0

    def _set_fps(self, fps, estimated=False):
        """The frame rate (container, else the track's demuxer rate, else mpv's
        estimate from frame timestamps) for Auto debanding and artifact removal, and
        under the picture rate (picture_rate). True when the dithering plan changed."""
        fps = float(fps) if fps else None
        if fps == self.video_fps:
            return False
        mode = DITHERS[self.dither.currentText()]
        old = self._dither_plan(mode)
        self.video_fps = fps
        self.video_fps_estimated = bool(fps) and estimated
        self._motion_rates_changed()
        self._follow_screen()       # frames over 0.5 s are not synced to the display (screen_lag)
        self._picture_rate_changed()
        wanted = self._film_wanted()
        if wanted != bool(self._film_sent) or (wanted and self._film_sent != self._film_entry()):
            QTimer.singleShot(0, self, self.apply_picture)     # film in 3:2 pulldown: its filter follows the rate
        return self._dither_plan(mode) != old
