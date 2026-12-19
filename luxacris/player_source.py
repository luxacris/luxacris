# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Opening a source: the link or file, the colour probe ahead of playback, yt-dlp's options and
path, the sign-in and the quality list."""
import logging
import os
import re
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit
import threading
import time

from PySide6.QtCore import QLocale, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QFileDialog

from . import local_library, signin
from .field_check import file_video
from .page_playlist import address_video, page_playlist_of
from .config import PREMIUM, format_selector, media_source, ytdl_raw_options
from . import media_colour
from . import release_check
from .player_ui import osd_literal

log = logging.getLogger(__name__)

OPENING_MS = 300        # "Opening <name>…" only when finding the file takes longer than this
# A YouTube player's video starts with no subtitles, the second ones too: the window starts them once it has read
# their tracks (SubtitlesMixin._apply_subtitle_mode), so mpv's own pick never shows first. Its file-local options,
# loadfile's (load_options) and those of the entries of a page's playlist (mpv_scripts/ytdlp_addresses.lua).
SUBTITLES_START = {'sid': 'no', 'secondary-sid': 'no'}


class OpenSignin(NamedTuple):
    """The sign-in a web address of the YouTube window runs with, as its load decided it (SourceMixin._signin_for):
    where the video came from (``origin``: 'own', the window's own open, or 'page', handed over by a page) and at most
    one of the cookie file a page handed over (``file``, its path) and Browser sign-in's browser (``browser``,
    local_ytdlp.SigninPage.cookie_source)."""
    origin: str
    file: object = None
    browser: str = ''


class YoutubeResume:
    """The browser player's current viewing. Only a confirmed recording can contribute a position."""
    def __init__(self, window):
        self.window = window
        self.library = local_library.Library(local_library.DEFAULT_PATH)
        self.timer = QTimer(window)
        self.timer.setInterval(local_library.SAVE_INTERVAL_MS)
        self.timer.timeout.connect(self.save)
        self.video = None
        self.resumed = 0
        self.sample = None
        self.clock = None   # mpv's last time-pos (the window shows a seek's target meanwhile: seek_toward)
        self.pending_seek = None  # (outstanding request ID, command, mpv's position before the seek)
        window.backend.seek_sent.connect(self.seek_sent)

    def choose(self, source, position, history):
        from .browser_protocol import youtube_address, youtube_id
        self.stop()
        try:
            video = youtube_id(source, direct=True)
        except ValueError:
            video = None
        journal = self.window.journal
        parts = urlsplit(source)
        window_address = history == 'window' and youtube_address(parts)
        private_video = video if history == 'off' else None
        if window_address and video in (None, journal.private_video):
            private_video = journal.private_video
        journal.select(private_video)
        if private_video:
            video = None    # no position to read or save for this playback
        if window_address:
            query = parse_qs(parts.query)
            stamp = (query.get('t') or query.get('start') or [''])[0]
            if re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', stamp):
                return min(604800, float(stamp)), (video, 0)
            match = re.fullmatch(r'(?=\d)(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?', stamp)
            if match:
                h, m, s = (int(part or 0) for part in match.groups())
                return min(604800, h * 3600 + m * 60 + s), (video, 0)
        if not video:
            return position, (None, 0)
        kept = self.library.youtube_position(video) if history != 'page' else 0
        return max(position, kept), (video, kept if kept > position else 0)

    def file_loaded(self):
        """The open's first file loaded: where it resumed is said, if it is the video resumed (a playlist's address
        may start another): an entry of the playlist mpv expanded the address into by its own address, not said while
        mpv has not named it."""
        if self.resumed:
            from .browser_protocol import youtube_id
            from .config import clock_text
            key = self.window.key_text('start_over')
            page = page_playlist_of(self.window)
            playing = page.playing_address() if page is not None and page.ids else self.window.source
            try:
                started = youtube_id(playing, direct=True)
            except ValueError:
                started = None
            if started == self.video:
                self.window.show_text(f'Resumed at {clock_text(self.resumed)}' + (f' · {key}: start over' if key else ''))
            self.resumed = 0

    def seek_sent(self, request, command):
        if self.video and self.window.loaded:
            self.pending_seek = (request, command, self.clock)

    def seek_event(self, message):
        request, command, origin = self.pending_seek
        if request is not None:
            if request != message.get('request_id'):
                return
            if message.get('error') != 'success':
                self.pending_seek = None
                return
            if command != 'time-pos':
                self.pending_seek = (None, command, origin)  # mpv accepted this seek
                return
            seconds = message.get('data')
        elif command == 'frame-step':
            # A forward step advances one frame without a playback-restart.
            if message.get('event') != 'property-change' or message.get('name') != 'time-pos':
                return
            seconds = message.get('data')
            if seconds is None or seconds == origin:
                return
        elif message.get('event') == 'playback-restart':
            # mpv can deliver the final time-pos either side of this event. Read the frame it reached.
            clock = self.window.backend.command('get_property', 'time-pos')
            self.pending_seek = (clock, 'time-pos', origin) if clock is not None else None
            return
        else:
            return
        self.pending_seek = None
        if seconds is not None and seconds != origin and self.window.loaded:
            self.sample = seconds
            if self.window.paused:
                self.save()

    def observe(self, seconds):
        if seconds == self.clock:
            return
        self.clock = seconds
        if self.video and seconds is not None and self.window.loaded and not self.window.paused:
            self.sample = seconds

    def save(self, *, finished=False):
        position = self.window.duration if finished else self.sample
        if self.timer.isActive() and position is not None and self.window.duration > 0:
            self.library.record_youtube(self.video, position, self.window.duration)
        self.sample = None

    def hold(self):
        """Another file of the playlist mpv expanded the address into starts: what the video opened played is saved,
        and nothing more is until yt-dlp names the file's video as the one opened (its storyboard, EventsMixin):
        the video keeps its identity while the playlist plays."""
        self.save()
        self.timer.stop()
        self.pending_seek = None

    def stop(self):
        self.save()
        self.timer.stop()
        self.video = None
        self.resumed = 0
        self.pending_seek = None


class SourceMixin:
    """Opening a source. A part of PlayerWindow (app.py)."""

    def source_title(self):
        title = self.source_titles.get('force-media-title') or self.source_titles.get('metadata/by-key/title')
        if not self.source or self.youtube_source():
            return title or 'Video'
        if self.source.startswith(('https://', 'http://')):
            from .local_media import stream_name
            return stream_name(self.source, title)
        return Path(self.source).stem

    def playlist_video(self, source, video=None):
        """A YouTube address that names a video of its playlist (watch?v=…&list=…, youtu.be/…?list=…; YouTube plays
        the video, then the playlist on from it): (the address mpv opens, watch?v=…&list=… with the address's other
        parameters, whose v= its ytdl hook starts the listed playlist at; that video's ID), else None. ``video``: the playlist's video to start at instead
        (the one playing when it is opened again: its start is the open's own, so not the address's t= or start=),
        also for a playlist's own address. (The local player opens an address as it is: its own options decide a
        playlist, local_ytdlp.)"""
        from .browser_protocol import youtube_address, youtube_id
        parts = urlsplit(source)
        playlist = parse_qs(parts.query).get('list')
        if not playlist or not youtube_address(parts):
            return None
        dropped = ('v=',) if video is None else ('v=', 't=', 'start=')
        if video is None:
            try:
                video = youtube_id(source, direct=True)
            except ValueError:
                return None             # the playlist's own address: from its first video
        rest = '&'.join(part for part in parts.query.split('&') if not part.startswith(dropped))
        return f'https://www.youtube.com/watch?v={video}&{rest}', video

    def reopened_source(self):
        """What opening the video that plays again opens (a renderer restart): the source, or a YouTube playlist's
        address from the video of it that plays, which starts again at its own time (playlist_video)."""
        named = self.playlist_video(self.source, self.youtube_source())
        return named[0] if named else self.source

    def youtube_source(self):
        """The YouTube video's id of what plays (playing_source), or None."""
        from .browser_protocol import youtube_id
        try:
            return youtube_id(self.playing_source(), direct=True)
        except ValueError:
            return None

    def playing_source(self):
        """The address or file of the video that plays: the entry of a page's playlist that plays or opens
        (page_playlist), else the source opened."""
        page = page_playlist_of(self)
        return (page.playing_address() if page is not None else '') or self.source

    def playing_video(self):
        """The video that plays or opens (field_check.Video), as the view's session is of it: the entry of a page's
        playlist that plays or opens (page_playlist owns it), else what the window opened."""
        page = page_playlist_of(self)
        return (page.playing_video() if page is not None else None) or self.opened_video

    def open_on_its_way(self):
        """An open that can still take over the window is on its way: a local file asked for being looked at, an entry
        of a page's playlist asked for and not started (the local player has more)."""
        page = page_playlist_of(self)
        return self._opener.pending is not None or (page is not None and page.asked is not None)

    def entry_failure_words(self, message):
        """Why an entry of a page's playlist could not open (its row, the picture: PagePlaylistFeature): the window's
        words for a failure it knows, else yt-dlp's (MpvBackend.failure_reason), else, as the local player says, that
        it could not be loaded."""
        return self.backend.failure_reason() or 'it could not be loaded'

    def entry_opens(self):
        """An entry of a page's playlist starts as another video (PagePlaylistFeature): what the window knew of the
        last one goes, and its YouTube position is kept only if it is the video the viewer opened (YoutubeResume.hold:
        yt-dlp's answer names it)."""
        if self.youtube_resume:
            self.youtube_resume.hold()      # (what the last one played, with its duration)
        self._new_video()
        self.position = 0.0

    def entry_refused(self, record):
        """mpv refused an entry asked for: its error said why (command_error); nothing else to end here."""

    def _init_playback(self):
        """What plays, on a new window (PlayerWindow.__init__): nothing yet. open_source() sets them for a
        source, mpv's events as it plays."""
        self.source = ""
        self.opened_video = None       # what the source is (field_check.Video): open_source sets it before loadfile
        self.source_titles = {}
        self.position = 0.0
        self.duration = 0.0
        self.paused = False            # observed renderer state, including the TV's temporary pause
        self._pause_request = None     # viewer choice while the renderer is held or acknowledging a request
        self.loaded = False
        self.loading = False

    @property
    def viewer_paused(self):
        return self.paused if self._pause_request is None else self._pause_request

    def set_playback_pause(self, paused, *, for_switch=False):
        if for_switch:
            self._pause_request = self.viewer_paused
        else:
            # mpv only reports a property change when the requested state differs.
            self._pause_request = None if paused == self.paused else paused
        self.backend.set('pause', paused)

    def set_load_pause(self, paused):
        """A new load takes its starting pause from its caller, including a renderer restart."""
        self.cancel_switch_hold()
        self.paused = self._pause_request = paused

    def cancel_switch_hold(self):
        refresh = self._refresh_feature()
        if refresh is not None:
            refresh.cancel_hold()

    def _init_source(self):
        """The source's state on a new window (PlayerWindow.__init__); the sign-in files a past session left
        are removed."""
        self.signin_file = None  # opt-in YouTube sign-in cookies for yt-dlp (signin.py)
        self.signin_leftovers = []
        # Where the video playing or opening came from: 'own' (the window's own open) or 'page' (a page handed it over).
        # Each open sets it (open_source); its reloads and the entries of its page's playlist keep it.
        self.opened_from = 'own'
        signin.prune()
        self.media_tracks = []
        # the browser's (browser_bridge, with each open); subtitle_menu reads it
        self.account_language = QLocale.system().bcp47Name()
        self.original_language = ''
        self.page_stream = ''
        self.storyboard = None
        self.chapters = []
        self._open_count = 0          # open_source calls: a late header read belongs to one
        self._opener = Opener(self)   # the open of a local file being looked at, off the GUI thread

    def page_end(self):
        """What the page may follow. mpv also reaches EOF on a broken segment or an ended broadcast."""
        if not self.loaded or self.loading or not self.display.at_end:
            return ''
        if self.page_stream == 'live':
            return 'live'
        if self.page_stream != 'recorded' or not self.duration:
            return 'unknown'
        # The watch position and declared duration can differ by a fractional last second.
        # The library also treats skipped credits as watched; those seconds never reached the page.
        finished = local_library.is_finished(self.position, self.duration) and self.duration - self.position < 1
        return 'finished' if finished else 'early'

    def set_storyboard(self, board):
        self.storyboard = board
        if self.browser_preview is not None:
            self.browser_preview.keep_sheets(board)

    def resolve_source(self, text):
        """What loadfile plays for the source box's text (the local player adds disc URLs)."""
        return media_source(text)

    def open_source(self, checked=False, *, resume=False, start_position=0, start_paused=False, status=None,
                    prepared=None, viewing=None, audio=None):
        """Open the source box's text; `resume` reopens the playing file where it is, `status` says why
        (the status line; by default "Opening video…", or "Reopening the video…" with `resume`).
        A local file is looked at off the GUI thread first (`_open_local`); `prepared` is what that
        found: (the source, its header read or None, its field_check.Video), the wait for the header already spent; an
        address's Video is its own (page_playlist.address_video), a reopen of the same source keeps its. `audio`: the
        YouTube audio track asked for a new video (youtube_audio.KEY; None: YouTube's default); a reopen
        keeps the one asked for the video. A new video's subtitles start from the window's playback sequence (a
        hand-over's: captions_handed_over); the window's own open (no `viewing`) is a sequence of its own
        (end_caption_sequence)."""
        if prepared is None and not resume:
            self._opener.cancel()       # a newer open: one still being looked at is dropped
            if self._open_local(start_position, start_paused, status):
                return
        # The player's own reopen of the playing file (a device-loss restart, another stream quality, a sign-in)
        # is the same play for Fit to this GPU's stepped entries (_tier_play); a file opened otherwise is a new one
        self._tier_reopen = bool(resume)
        if prepared is not None:
            source, probe, video = prepared
        else:
            try:
                source = self.resolve_source(self.url.text())
            except (ValueError, OSError) as exc:
                self._not_opened(str(exc))
                return
        if self.backend.failed and not self.revive():
            self._not_opened(self.stopped_message() if self.stopped_after_loss
                             else "The video renderer is not running. Restart the player.")
            return
        if not resume:
            self._withdraw_up_next()    # this open takes the window
            self.opened_from = 'own' if viewing is None else 'page'
        bridge = getattr(self, 'browser_bridge', None)
        if not resume and viewing is None:
            self.end_caption_sequence()     # the window's own open: none of a hand-over's captions
            if bridge:
                bridge.window_opens()       # nor its hand-off, nor its sign-in
        if self.restart_pending:
            # The old mpv is still connected but about to be replaced: open in the new one.
            if not resume:            # (a reload of the playing file is what the restart does anyway)
                self.forget_resume()
                self.initial_source = source
                self.status.setText("Waiting for the video renderer to restart…")
            return
        if not self.backend.connected:
            self.initial_source = source
            self.status.setText("Waiting for mpv…")
            return
        self._parked = False
        position = self.shown_position() if resume else start_position     # where the viewer is going
        if self.youtube_resume:
            self.youtube_resume.pending_seek = None
            if not resume:
                if viewing is None:
                    position, viewing = self.youtube_resume.choose(source, position, 'window')
                self.youtube_resume.video, self.youtube_resume.resumed = viewing
        paused = self.viewer_paused if resume else start_paused
        page = page_playlist_of(self)
        if not resume:
            self._new_video(audio)
            if page is not None:
                page.reset()                # the last page's playlist is not this address's
        self.restore_subtitle = resume and self.subtitle_preference is not None
        self.source_titles.clear()
        if prepared is not None:
            self.opened_video = video
        elif not resume or source != self.source:
            self.opened_video = address_video(source)
        self.source = source
        self.position = position
        self.set_load_pause(paused)
        self.source_dialog.hide()
        self.error_banner.hide()
        release_check.withdraw(self)   # the notice of a newer release waits until nothing plays
        self.display.opening()         # Room's state is the outgoing video's until start-file
        self.loading = True
        self.loaded = False
        self._update_awake()
        self.play.setEnabled(False)
        self.seek.setEnabled(False)
        self.status.setText(status or ("Opening video…" if not resume else "Reopening the video…"))
        options = self.load_options(position, paused)
        # The new video's kind from its header (media_colour), read before mpv opens it; its
        # display settings follow loadfile at once (design 11.21). The read runs on its own
        # thread and is waited for PROBE_BUDGET at most (a network drive may not answer); a
        # later answer still counts until the first frame is decoded (_colour_late). A
        # stream or a disc has no header: the last kind stays.
        self._open_count += 1
        if prepared is None:
            probe = self._probe_colour(source)
            colour = self._colour_within(probe, self.PROBE_BUDGET)
        else:
            colour = self._colour_within(probe, 0)      # waited for on the open's thread
        if not resume:
            self.dv_profile = None          # the last video's track: not this one's
        self.backend.last_log = ''
        if not resume:
            heading = self.journal.text(self.log_heading(source), 'YouTube video <hidden>')
            self.log_window.heading(heading)
            self.frame_counts = {}          # mpv counts each file's dropped and late frames anew
        self._film_before_load()            # the last file's film filter, out of mpv's chain first
        # (a new open forgot the page's rows above: an entry plays here only for a reopen)
        entry = self.backend.current_entry if page is not None and page.playing_address() else None
        if entry is not None:
            # An entry of a page's playlist (design 11.31) opens again where it is, not the page from its first
            # entry: mpv_scripts/ytdlp_addresses.lua gives it its place once, and this open's format where the
            # window chooses one for each open (the YouTube player's: its Quality and audio track).
            self.backend.set('user-data/luxacris/ytdlp-resume',
                             {'entry': entry, 'start': position, 'format': options.get('ytdl-format')})
            page.play_again(entry, self.status.text())
        else:
            named = self.playlist_video(source)
            self.backend.command("loadfile", named[0] if named else source, "replace", -1, options)
        self.display.expect(colour)
        self.display.apply()
        if probe is not None and colour is None:
            # The timed wait failed (or the file is unreadable): a read that finishes now,
            # even between the timeout and this line, is still looked at. A disc's header (its
            # title's clip, through a folder or an image's file system) counts for the whole open.
            disc = getattr(probe, "disc", False)
            self._colour_late(probe, self._open_count, None if disc else time.monotonic() + self.PROBE_LATE)
        self.video.setFocus()
        self.controls.last_move = time.monotonic()

    def _new_video(self, audio=None):
        """What the window knows of a video, forgotten for another one (an open, an entry of a page's playlist
        mpv opens): its subtitle choice and files, tracks, storyboard, chapters, qualities, audio tracks and
        duration; ``audio``: the YouTube audio track asked for it (youtube_audio.KEY; None: YouTube's default)."""
        self.subtitle_preference = None
        self.new_video_subtitles()
        self.external_subtitles.clear()
        self.media_tracks = []
        self.original_language = ''
        self.page_stream = ''
        self.set_storyboard(None)
        self.chapters = []
        self.last_sid = None
        self.set_qualities(None)
        self.audio_tracks, self.audio_language = None, audio
        self.duration = 0
        self.show_chapter_marks()

    PROBE_BUDGET = 0.1      # s an open waits for media_colour before loadfile
    PROBE_LATE = 5.0        # s after which a late header read no longer counts (not a disc's)

    def _open_local(self, start_position, start_paused, status):
        """The source box's text names a local file: it is looked at (media_source), its header read
        and what it is read (field_check.file_video) on the open's thread, the window meanwhile says it is
        opening, and the open goes on when all are done (True). A web address or a disc's address opens at once
        (False)."""
        text = self.url.text().strip().strip('"')
        if not text or "://" in text:
            return False
        budget = self.PROBE_BUDGET

        def work():
            try:
                source = media_source(text)
            except (ValueError, OSError) as exc:
                return exc
            probe = SourceMixin._probe_colour(source)      # a file's own header (no window state)
            SourceMixin._colour_within(probe, budget)
            return source, probe, file_video(source)

        def deliver(result):
            if isinstance(result, Exception):
                self._not_opened(str(result))
                return
            self.open_source(start_position=start_position, start_paused=start_paused, status=status,
                             prepared=result)
        self._withdraw_up_next()        # the file's open takes the window while it is looked at
        self.status.setText(status or "Opening video…")
        self._opener.start(os.path.basename(text.rstrip('\\/')) or text, work, deliver, worker=self.OPEN_WORKER,
                           path=text, failed=self._not_opened)
        self._playback_state_changed()
        return True

    def _not_opened(self, reason=None):
        """An open asked did not take the window (a mistyped address, a file not there, no renderer): the window says
        why (None: the opener said it), and what plays next is read again, nothing of the open being on its way
        (up_next_changed)."""
        if reason is not None:
            self._error(reason)
        self._playback_state_changed()
        self.up_next_changed()

    @staticmethod
    def _probe_colour(source):
        """media_colour.probe_async for a local path (not a URL, disc or stream), else None."""
        if not isinstance(source, str) or "://" in source:
            return None
        try:
            return media_colour.probe_async(source)
        except Exception:             # a thread that cannot start: no prediction
            return None

    @staticmethod
    def _colour_within(probe, seconds):
        if probe is None:
            return None
        try:
            return probe.result(timeout=seconds)
        except Exception:             # not done in time (TimeoutError), or failed
            return None

    def _colour_late(self, probe, count, deadline):
        """A header read that missed PROBE_BUDGET, for the same open: when it finishes,
        its Colour is kept (expect: the RPU reason, the base layer), and its kind's set is
        sent only while no frame has been decoded (after that the frames decide). A disc's
        (deadline None) counts whenever it comes; one that cannot be read at all is said in the
        Playback log, and its layer is then not identified (DisplayIntegration.unread)."""
        if count != self._open_count or (deadline is not None and time.monotonic() > deadline):
            return
        if not probe.done():
            QTimer.singleShot(20, self, lambda: self._colour_late(probe, count, deadline))
            return
        colour = self._colour_within(probe, 0)
        if colour is None:
            if getattr(probe, "disc", False):
                self.display.unread()
                self._player_note("the disc's header could not be read: its Dolby Vision layer is not identified, "
                                  "and Restore, Deband, Double, Chroma and Denoise stay off on an HDR (PQ) "
                                  "HEVC picture")
                if self.video_params:
                    self._video_format_changed()
            return
        self.display.expect(colour)
        with self.backend.picture():        # its output, Room and the picture for it: one change
            if self.display.source() is None:
                self.display.apply()
                self._room_follows()        # a header that says HDR, once the file is loaded: Room
                                            # before the first frame
            if self.video_params:
                self._video_format_changed()    # the enhancement layer its RPU names (Chroma, Denoise)

    def load_options(self, position, paused):
        """Per-file loadfile options. The file's audio track is the format choice's (audio_language): mpv takes
        the track the format choice marks default (aid auto), never the number a pick in another file left. Its
        subtitles start off (SUBTITLES_START); a reload's second subtitles come back by their name (_tracks)."""
        from .youtube_audio import selector
        second = self.second_track()
        if second is not None:
            self.secondary_preference = self.second_name(second)
        self.secondary_sid = 'no'
        raw = self._ytdl_ready(self.source)
        named = self.playlist_video(self.source)
        if named is not None:
            # A YouTube address the viewer gave that names a video of a playlist: the video, then the playlist on from
            # it, as YouTube plays it (yt-dlp lists it, mpv's hook starts at the video). A hand-over names the video
            # alone. The open's start (the address's t=, the video's YouTube position, where a reopen was) is the
            # video's: mpv opens it as an entry, which loadfile's options never reach (mpv_scripts/ytdlp_addresses.lua
            # starts it there, once).
            raw += ',yes-playlist='
            self.backend.set('user-data/luxacris/ytdlp-resume', {'video': named[1], 'start': position})
        # a video opened here plays once: Repeat is its page playlist's (the entries, NextMixin.set_repeat). Its
        # subtitles start off: the window starts them once their tracks are read (_apply_subtitle_mode, _tracks).
        return {"ytdl-format": format_selector(self.quality_preference, self.quality_limits,
                                               selector(self.audio_language)),
                "ytdl-raw-options": raw, "aid": "auto", **SUBTITLES_START, "loop-file": "no",
                "start": str(position), "pause": "yes" if paused else "no"}

    def _ytdl_ready(self, address):
        """Before mpv opens ``address``, a video the window opens or opens again: its yt-dlp options as decided now
        (_yt_dlp_for), yt-dlp's path to mpv's hook, and what it runs with kept at once (_ran_with)."""
        raw, record = self._yt_dlp_for(address)
        self._send_ytdlp_path(record[0])
        self._ran_with(record)
        return raw

    def _yt_dlp_for(self, address):
        """(ytdl-raw-options, record) of ``address``, decided now: the yt-dlp both players run, the Deno found, Use my
        yt-dlp config and plugins and the sign-in (_signin_for). The record (the Copy, the Deno found, whether a Deno
        found since mpv started is named, the sign-in), once kept (_ran_with), is what its failure's words read
        (MpvBackend.failure_message) and a page's sign-in that ends (set_signin), never the choices of then."""
        from .local_ytdlp import config_chosen
        from .ytdlp import chosen, deno, names_runtime
        copy, found = chosen(), deno()
        user_config, used = config_chosen(self.settings), self._signin_for(address)
        raw = ytdl_raw_options(used, getattr(self.backend, "deno_path", None), copy, found, user_config)
        return raw, (copy, found.path, names_runtime(copy, user_config), used)

    def _ran_with(self, record):
        backend = self.backend
        backend.opened_copy, backend.opened_deno, backend.runtime_names, backend.opened_signin = record

    def _signin_for(self, address):
        """The sign-in a web ``address`` opened here runs with (OpenSignin; None for a file: yt-dlp does not run),
        decided as it loads, from where the video came from (opened_from) and the choices of now. A page's video runs
        with the sign-in that page handed over, if the player holds it. The window's own open runs with Browser
        sign-in where it is on and lists the address's site, else with an ordinary window's handed-over sign-in, if
        held (a private window's ended as the open began: BrowserBridge.window_opens). Never both: yt-dlp would write
        the browser's cookies, every site's, into the handed-over file."""
        if not address.startswith(("https://", "http://")):
            return None
        from .local_ytdlp import signin_of
        signin = signin_of(self)
        browser = signin.browser_for(address) if self.opened_from == 'own' and signin is not None else ''
        return OpenSignin(self.opened_from, None if browser else self.signin_file, browser)

    def entry_options(self, address):
        """The options of ``address``, an entry of the page's playlist of the load in force, as mpv starts it
        (page_playlist.PagePlaylistFeature: loadfile's options never reach it): decided now as an open's
        (_yt_dlp_for), with a new video's format (Quality's choice, YouTube's default audio track) and no subtitles
        until the window starts them, and yt-dlp's path for mpv's hook; with the record entry_applied keeps."""
        from .youtube_audio import selector
        raw, record = self._yt_dlp_for(address)
        options = {'ytdl-format': format_selector(self.quality_preference, None, selector(None)),
                   'ytdl-raw-options': raw, 'aid': 'auto', **SUBTITLES_START}
        managed = getattr(self.backend, 'ytdl_path', None) is not None
        return {'options': options, 'path': record[0].hook_path if managed else None}, record

    def entry_applied(self, address, record):
        """mpv took the options entry_options gave ``address``: what it runs with is kept, its path mpv's hook's."""
        if getattr(self.backend, 'ytdl_path', None) is not None:
            self.backend.ytdl_path = record[0].hook_path
        self._ran_with(record)

    def _send_ytdlp_path(self, copy):
        """``copy``, the yt-dlp the next video runs (the one both players run), to mpv's hook when it changed since
        mpv started: another copy chosen, or one downloaded or removed meanwhile (Browser setup, the local player),
        as the local player does for its addresses."""
        sent = getattr(self.backend, 'ytdl_path', None)
        if sent is None or not self.backend.connected:
            return
        path = copy.hook_path
        if path != sent:
            self.backend.ytdl_path = path
            self.backend.command('change-list', 'script-opts', 'append', f'ytdl_hook-ytdl_path={path}')

    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open video", "", "Media files (*.*)")
        if path:
            self.url.setText(path)
            self.open_source()

    def set_signin(self, cookies, reload=False):
        """Use (or stop using) the browser's YouTube sign-in. `reload` reopens the
        current video so its quality list reflects the account. Return the write failure, if any."""
        reason = None
        had_file = self.signin_file
        if had_file:
            # Removed now and kept listed: a yt-dlp run still going writes its file back when it ends
            # (removed again once the next video has loaded, and when the player closes).
            signin.remove(self.signin_file)
            self.signin_leftovers.append(self.signin_file)
        self.signin_file = None
        if signin.signed_in(cookies):
            try:
                self.signin_file = signin.write(cookies)
            except OSError as error:
                reason = ("Your sign-in is not used: its file could not be written "
                          f"({error.strerror or 'an unexpected error'})")
                self.message_banner.show_message(reason)
        # (a parked video, the browser's again, stays as it is; a sign-in that ends reloads only what ran with it)
        used = getattr(self.backend, 'opened_signin', None)
        if (reload and (self.loaded or self.loading) and not self._parked
                and self.source.startswith(("https://", "http://"))
                and (self.signin_file or (had_file and used is not None and used.file == had_file
                                          and (self.loading or self.backend.ytdl_extracted is not False)))):
            self.url.setText(self.source)
            self.open_source(resume=True, status="Reloading with your sign-in…" if self.signin_file
                             else "Reloading without your sign-in…")
        return reason

    def remove_signin_leftovers(self):
        """Remove the sign-in files no longer in use; one still held stays listed (tried again at the
        next video, and when the player closes)."""
        self.signin_leftovers = [path for path in self.signin_leftovers if not signin.remove(path)]

    def quality_label(self, value):
        return "Auto" if not value else "Premium" if value == PREMIUM else f"{value}p"

    def playing_height(self):
        """Picture height label of the decoded video (the short side for vertical video)."""
        data = self.video_params or {}
        sizes = [v for v in (data.get("w"), data.get("h")) if isinstance(v, int) and v > 0]
        return min(sizes) if sizes else None

    def set_qualities(self, choices, limits=None):
        """Offer the source's own resolutions. The saved preference is kept even
        when this source lacks it; the row that will actually play is checked."""
        choices = choices or [{"value": 0, "label": "Auto"}] + (
            [{"value": self.quality_preference, "label": self.quality_label(self.quality_preference)}]
            if self.quality_preference else [])
        self.quality_limits = dict(limits or {})
        values = [c["value"] for c in choices]
        pref = self.quality_preference
        if pref in values:
            current = pref
        elif isinstance(pref, int) and pref:
            current = max((v for v in values if isinstance(v, int) and 0 < v <= pref), default=0)
        else:
            current = 0
        self.quality.blockSignals(True)
        self.quality.clear()
        for choice in choices:
            self.quality.addItem(choice["label"], choice["value"])
        self.quality.setCurrentIndex(max(0, values.index(current)))
        self.quality.blockSignals(False)

    def quality_choices(self):
        return [{"value": self.quality.itemData(i), "label": self.quality.itemText(i)} for i in range(self.quality.count())]

    def _quality_changed(self, index=None):
        self.quality_preference = self.quality.currentData() or 0
        if self.source.startswith(("https://", "http://")):
            self.url.setText(self.source)
            self.open_source(resume=True, status="Changing resolution…")


class Opener(QObject):
    """A window's opens: each runs its work on a thread of its own (inline when `worker` is False, as
    routine tests run) and hands the result to `deliver` on the GUI thread, unless a newer open or a
    cancel came meanwhile. While one is pending the cursor is busy, and after OPENING_MS the window
    says `Opening <name>…`. Both desktop players have one (`PlayerWindow._opener`)."""
    found = Signal(int, object)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.token = 0
        self.pending = None             # (name, deliver, context) of the open being found
        self.shown = False
        self.found.connect(self._found, Qt.ConnectionType.QueuedConnection)

    def start(self, name, work, deliver, worker=True, context=None, path=None, failed=None):
        """Run `work()` for the open of `name` (what the window says), then `deliver(result)` on the GUI
        thread. `context`: the caller's own record of the open (`opening`). A `work` that raises is
        logged and its reason shown: `Cannot open <path>: <why>` (`path`: `name` when not given), then
        `failed()`."""
        self.cancel()
        self.token += 1
        token, self.pending = self.token, (name, deliver, context, path or name, failed)
        self.window.setCursor(Qt.CursorShape.BusyCursor)
        QTimer.singleShot(OPENING_MS, self, lambda: self._say(token))
        if not worker:
            self._found(token, self._run(work))
            return
        relay = self.found

        def run():
            result = self._run(work)
            try:
                relay.emit(token, result)
            except RuntimeError:        # the window is gone
                pass
        threading.Thread(target=run, name='luxacris-open', daemon=True).start()

    @staticmethod
    def _run(work):
        try:
            return work()
        except Exception as exc:
            log.exception('looking at a file to open failed')
            return _Failed(exc)

    def opening(self):
        """The context of the open being found, None when none is."""
        return self.pending[2] if self.pending is not None else None

    def cancel(self):
        """Drop the open being found (a newer open, a stream, the file or the window closing)."""
        self.token += 1
        if self.pending is not None:
            self.pending = None
            self._idle()

    def _idle(self):
        self.window.unsetCursor()
        if self.shown:
            self.shown = False
            self.window.show_text('', 1)        # clears "Opening <name>…"

    def _say(self, token):
        if token == self.token and self.pending is not None:
            self.shown = True
            self.window.show_text(f'Opening {osd_literal(self.pending[0])}…', 60000)

    def _found(self, token, result):
        if token != self.token or self.pending is None:
            return                      # a newer open, or cancelled: its answer is dropped
        (_, deliver, _, path, failed), self.pending = self.pending, None
        self._idle()
        if isinstance(result, _Failed):
            self.window._error(f'Cannot open {path}: {result.error}')
            if failed is not None:
                failed()
            return
        deliver(result)


class _Failed:
    """An open's work that raised (Opener._run): its exception."""

    def __init__(self, error):
        self.error = error
