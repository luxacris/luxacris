# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Lux Acris, the local-files player: local media (UHD/Blu-ray remuxes) on the shared mpv/GPU stack.

``LocalPlayerWindow`` is the YouTube player's ``PlayerWindow`` with the local
differences plugged into its hooks; the picture chain (debanding, upscaling,
sharpening, custom shaders, Compare) is inherited unchanged.
"""
import argparse
from dataclasses import replace
import json
import logging
import os
from pathlib import Path
import sys
import threading
import time

from PySide6.QtCore import QEvent, QLocale, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QLineEdit, QStackedWidget

from . import app_ids
from . import (display_probe, local_addresses, local_audio_extras, local_disc, local_film, local_hdr, local_keys,
               local_library, local_previews, local_queue, local_refresh, local_release, local_shell, local_speed,
               local_view, local_volume, local_ytdlp, win_window)
from . import about
from . import (doubler, gpu_api, gpu_prepare, matrix_check, matrix_cores, media_colour, mpv_build, pmp_deband,
               prepare_screen, quality_tiers, shader_warmup)
from . import app_identity, player_log, release_check, shader_names
from .brand import BRAND, LOCAL_PLAYER_NAME, app_icon
from .app import PlayerWindow
from .config import DEBANDERS, DOUBLER_MODELS, MOTION_LEVELS, SHARPEN_CONVERTED_PATCH, SHARPENERS, clock_text
from .local_audio import (PASSTHROUGH, SETUP_KEYS, audio_arguments, audio_properties, audio_status,
                          can_bitstream, delay_for, device_choices, dump_setup, encode_value, encoder_command,
                          is_bitstreaming, load_setup, output_path, path_delays, reload_plan, with_delay)
from .local_audio import ENCODE_NAME, OUTPUT_PATHS, RELEASED, delay_osd
from .local_audio_extras import AudioExtrasFeature
from .local_features import key_id
from . import local_control, local_instance, local_open, local_pipes
from .local_instance import LocalInstance
from .local_library import SUBS_OFF, Library, should_resume
from .local_media import (DISC_IMAGE_EXTENSIONS, SUBTITLE_EXTENSIONS, SUBTITLE_MODES, VIDEO_EXTENSIONS,
                          chapter_marks, media_name, stream_name, stream_url,
                          choose_subtitle, codec_label, mpv_language_list, remember_language,
                          subtitle_options, track_label)
from . import diagnostics
from .display_output import OVERLAY_PROPERTIES
from .local_shell import OPEN_DIALOG
from .local_ui import BLOCK_LIST, OVERFLOW_NAME, HomePage, LocalSettingsMenu, UpNextCard, delay_text
from .player_motion import AUTO_SWITCH
from .player_ui import KEY_TABLE, STYLE, icon_button, osd_literal
from .subtitles import language, language_name

APP_ID = app_identity.LOCAL_APP_ID
log = logging.getLogger(__name__)
# Feature modules (design 9.1 F1), in the order their hooks run and rows appear.
FEATURE_MODULES = (local_refresh, local_hdr, local_audio_extras, local_volume, local_disc, local_queue, local_shell,
                   local_view, local_previews, local_film, local_ytdlp, local_addresses, local_release)
# Discs open from their image, index.bdmv or VIDEO_TS.IFO (or a folder: Open folder…).
DISC_PATTERNS = " ".join(["*" + e for e in sorted(DISC_IMAGE_EXTENSIONS)] + ["index.bdmv", "VIDEO_TS.IFO"])
PLAYLIST_PATTERNS = " ".join("*" + e for e in local_queue.PLAYLIST_EXTENSIONS)
VIDEO_FILTER = ("Video files (" + " ".join("*" + e for e in sorted(VIDEO_EXTENSIONS)) + " " + DISC_PATTERNS
                + f" {PLAYLIST_PATTERNS});;Blu-ray and DVD ({DISC_PATTERNS});;Playlists ({PLAYLIST_PATTERNS})"
                ";;All files (*)")
NO_LANGUAGE = frozenset(('', 'und', 'mis', 'zxx', 'mul'))
# A stream's container in the I overlay, by mpv's file-format (a page yt-dlp resolved is "Stream").
STREAM_FORMATS = {"hls": "HLS", "dash": "DASH"}


def _split(value):
    if isinstance(value, (list, tuple)):
        value = ','.join(str(v) for v in value)
    return [part.strip() for part in str(value or '').split(',') if part.strip()]


def _is_commentary(track):
    title = str(track.get('title') or '').casefold()
    return 'commentary' in title or 'kommentar' in title or bool(track.get('visual-impaired'))


def default_subtitle_languages():
    """The user's language, then English."""
    system = language(QLocale.system().bcp47Name())
    return list(dict.fromkeys(code for code in (system, 'en') if code and code not in NO_LANGUAGE))


def removed_text(name, before, after):
    """What the error banner's Remove says: where `name` was listed (`before`, _listed_in's names)
    and where it still is after the attempt (`after`: a list that could not be saved keeps it)."""
    def kind(place):
        return "playlist" if place == "the playlist" else "history"
    if not before:
        return f"Nothing to remove: {name} is not in the viewing history or the playlist"
    left = {kind(place) for place in after}
    removed = [place for place in before if kind(place) not in left]
    if not after:
        return f"Removed {name} from {' and '.join(removed)}"
    failed = f"could not be removed from {' and '.join(after)}: the list could not be saved"
    return f"Removed {name} from {' and '.join(removed)} · {failed}" if removed else f"{name} {failed}"


def _same_file(a, b):
    """Two local_queue.Routes from the same file (None: no file)."""
    return a is not None and b is not None and local_queue.key(a.path) == local_queue.key(b.path)


class LocalPlayerWindow(PlayerWindow):
    BAR_RIGHT_BUTTON = 40   # the right cluster's button width (Controls.right_button; design 11.23)
    # The captions button (C) is named by what it does, as its key is (Subtitles on/off): never like the
    # Subtitles block button, which opens the menu (CC apart from the Subtitles button).
    CAPTIONS_NAME = KEY_TABLE['captions'][0]
    # The preparation's plan, named on the shader worker (_prepare_decide): (fingerprint, reason, items)
    _prepare_planned = Signal(object, str, object)
    _neighbors_found = Signal(int, object)      # Next and Previous found off the GUI thread (_find_neighbors)
    SETTINGS_SCOPE = app_ids.LOCAL_SCOPE
    LOG_NAME = "local"            # %LOCALAPPDATA%\LuxAcris\Logs\local.log
    WINDOW_TITLE = LOCAL_PLAYER_NAME
    SIGNAL_LINES = False          # the Output and Tone mapping lines: its HDR output page and I overlay
    SUBTITLE_FILTER = "Subtitles (*.srt *.ass *.ssa *.vtt *.sup *.sub *.idx);;All files (*)"
    settings_menu_class = LocalSettingsMenu
    # Local Player only: the text subtitles' white on an HDR output
    # (Subtitles ▸ Brightness in HDR), and the ranges on the Video page.
    SUBTITLE_WHITE = True
    SPEED_DECIMALS = local_speed.DECIMALS   # a typed speed keeps its decimals (design 11.24)
    RANGES_PARENT = "video"
    OBSERVE = ("aid", "audio-params", "audio-out-params", "audio-codec-name", "current-ao",
               "audio-device-list", "chapter", "chapter-list",
               "file-format",   # a stream's HLS / DASH for the I overlay (design 11.15)
               *OVERLAY_PROPERTIES)   # the subtitles' white, read back (display_integration.DisplayIntegration.readback)
    AUDIO_STATE = ("aid", "audio-params", "audio-out-params", "audio-codec-name", "current-ao",
                   "audio-device-list")
    feature_classes = tuple(cls for module in FEATURE_MODULES for cls in module.FEATURES)
    media = None  # local_media.MediaTarget being played: a file, or a disc folder/image (WP-C)
    opened_name = ''  # its name as the open found it (a disc's own name: local_open.Found.name)
    UP_NEXT_SECONDS = 5
    UP_NEXT_TICK_MS = 1000
    SAVE_INTERVAL_MS = 30000

    def __init__(self, source="", settings=None, library=None):
        super().__init__(source, settings)
        # Read DEFAULT_PATH now (not at import) so tests can redirect it.
        self.library = library if library is not None else Library(local_library.DEFAULT_PATH)
        self.home.refresh()
        self.home.focus_list()
        # A quit without closeEvent (session end, app.quit()) still releases
        # what the features hold (display mode, shell registrations).
        QApplication.instance().aboutToQuit.connect(self._close_features)
        self._quit_hooked = True

    # ------------------------------------------------------------ construction hooks
    def _init_local(self):
        """Local state; runs from _build_extra, the first hook of the base __init__."""
        self.library = None
        self.local_path = ''
        self.local_key = None   # local_path's (path, size, time) as its open read it (local_open.Found.key)
        # Preparing for this GPU (design 11.22): the screen, the warm-up host, the calibration clip
        self.prepare_overlay = self.warm_host = self._prepare_record = self._prepare_lock = None
        self._prepare_screen = False
        self._prepare_connected = False
        self._calibration = None         # (Calibration, done, started) while a calibration clip plays
        self._calibration_ending = False
        self._calibration_spent, self._calibration_polled = {}, 0.0
        self._calibration_timer = QTimer(self)
        self._calibration_timer.setInterval(250)
        self._calibration_timer.timeout.connect(self._calibration_poll)
        # A web address being played (design 11.15): Open URL…, Ctrl+L, a dropped link. Never
        # set together with local_path; streams have no history, neighbours or thumbnails.
        self.stream_url = ''
        self.stream_title = ''   # mpv's media-title of the stream (yt-dlp's title for a page)
        self.file_format = ''
        self.last_folder = ''
        self.on_top = False      # Always on top (window/on_top), remembered
        self.audio = load_setup({})
        self.audio_delays = {}
        # The output path the delay is kept for (local_audio.OUTPUT_PATHS): the
        # last one seen, also across sessions, so the next file starts with its
        # delay; PCM before any.
        self.output_path = 'pcm'
        self._path_device = 'auto'   # the device output_path was last followed on this session, at a start the
        # chosen one (path_on_chosen_device)
        self._path_hold = None   # the output state mpv reported before a setup change (_follow_output_path)
        self.audio_langs = []
        self.sub_langs = default_subtitle_languages()
        self.subtitle_mode = 'auto'
        self.autoplay_next = True
        self.audio_state = {}
        self._unlisted_tracks = []    # mpv replaces this list on receipt, even when it reports no tracks
        self._clock_output_current = False  # output reported since the current file or track started
        self._clock_keep_bitstream = False   # a covered track switch on the same device
        self._clock_start = QTimer(self)
        self._clock_start.setSingleShot(True)
        self._clock_start.setInterval(int(self.AUDIO_NO_AO_S * 1000))
        self._clock_start.timeout.connect(self._tier_rate_changed)
        self._clock_start.timeout.connect(self._follow_screen)
        self.chapter_list = []
        self.chapter_index = None
        self.chapter_items = []
        self.intended_aid = None  # the audio track we want (aid is transiently 'no' while reselecting)
        self.unpause_waiting = False  # a feature deferred an unpause and has not finished it
        self._audio_switch_until = 0.0  # a track switch: the output's params are the old track's until then
        self._audio_switch_timer = QTimer(self)     # the switch's deadline (_arm_audio_switch restarts it)
        self._audio_switch_timer.setSingleShot(True)
        self._audio_switch_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._audio_switch_timer.timeout.connect(self._audio_switch_expired)
        self._await_track_decoder = False   # a switch started and the decoder has not reported since (track_has_no_sound)
        self._output_pending = False   # a switch started and this track's output has not reported (audio_output_opening)
        self._audio_switches = 0  # switches started: a reply to an audio query asked before the last is stale
        self._resume_entry = None
        self._resume_toast = 0
        self._keep_tracks = False
        self._keep_aid = self._keep_sid = None
        self._kept_open = None    # the open (_open_count) that reopens this video with its tracks, while it runs
        self._select_external = None
        self._pending_subtitles = []
        self._pending_open = None    # (path, start, title, open) of an open that waits for mpv's ready
        # The window's open, which a tour reads: the newest asked, the viewer's or a client's, or the open held for the
        # renderer once every newer one failed (_count_open, _ready)
        self.asked_open = local_open.Open()
        self.closes = 0              # the viewer's Close files so far
        self._entry_asked = None     # (open, entry id, request id) of a page's entry asked and not started
        self._failed_load = None     # the _open_count of a video that failed while an open was on its way
        self._neighbor_waiting = None  # (token, Route, [then, …]) being found
        self._saver = None             # the saves of the file playing (local_open.Saver), made at the first
        self._neighbor_token = 0
        self._neighbors_found.connect(self._neighbors_done)
        self._auto_subtitle = False  # the subtitle mode still has to pick for this file
        self._subtitle_chosen = None   # (sid, external path) requested for this file, or None to follow the mode
        # (mode, outcome) of the subtitle mode for the open file, for the menus:
        # a sid it picked, 'no subtitles', 'off for this video', 'resumed',
        # 'kept your choice' or 'your choice'; None before it ran.
        self.subtitle_outcome = None
        self._announce_chapter = False
        self._local_closed = False
        self.up_next_target = None
        self.up_next_left = 0
        self.up_next_timer = QTimer(self)
        self.up_next_timer.timeout.connect(self._up_next_tick)
        self.up_next_card = UpNextCard(self, self.play_up_next, self._cancel_up_next)
        self.save_timer = QTimer(self)
        self.save_timer.setInterval(self.SAVE_INTERVAL_MS)
        self.save_timer.timeout.connect(self._record_soon)
        self._init_features()

    def _init_features(self):
        """Create the features (local_features.Feature) and the one key registry
        (local_keys.Keymap: the window's actions, then the features'), with the
        user's keys."""
        self.features = [cls(self) for cls in self.feature_classes]
        self.keymap = local_keys.Keymap(local_keys.window_actions(self)
                                        + [action for feature in self.features for action in feature.actions()])
        self.keymap.load(self.settings)
        self._label_open_button()
        self.shortcuts = None   # the Keyboard shortcuts dialog, made when first shown
        self._diagnostics = None   # diagnostics.PlayerDiagnostics while Save diagnostics… collects
        self._last_message = None  # (text, until) of the last show_text: the home page keeps showing it
        self._features_closed = False
        self._quit_hooked = False

    def _build_extra(self, controls):
        # The base hook for Advanced sections. The Local Player has no Advanced
        # window (design 11.1): every setting is a gear-menu page, its state a
        # plain attribute. The base's hidden model widgets are never shown.
        self._init_local()

    def central_content(self):
        self.stack = QStackedWidget()
        self.home = HomePage(self)
        self.home.openRequested.connect(self.open_path)
        self.home.openDialogRequested.connect(self.open_file)
        self.stack.addWidget(self.home)
        self._label_open_button()
        self.stack.addWidget(self.video)
        self.stack.setCurrentWidget(self.home)
        return self.stack

    def leading_controls(self):
        self.previous_button = icon_button('skip-previous', self.key_tip('Previous file', 'previous_file'),
                                           lambda: self.play_neighbor(-1))
        self.next_button = icon_button('skip-next', self.key_tip('Next file', 'next_file'),
                                       lambda: self.play_neighbor(1))
        return [self.previous_button, self.next_button]

    def menu_buttons(self):
        """The six block buttons in place of the gear, each opening its block, and the overflow
        button they fold into in a narrow bar (local-player-menus.md)."""
        menu = self.settings_menu
        self.menu_block_buttons = {}
        for page, name, glyph in menu.blocks():
            button = icon_button(glyph, name, lambda _=False, page=page: menu.open_block(page))
            button.setProperty('block', page)
            self.menu_block_buttons[page] = button
        self.menu_overflow = icon_button('dots-horizontal', OVERFLOW_NAME, menu.toggle)
        self.menu_overflow.setProperty('block', BLOCK_LIST)
        return [*self.menu_block_buttons.values(), self.menu_overflow]

    def folded_controls(self):
        """Playback info gives way first (it stays on I and in the right-click menu), then the
        block buttons fold into the overflow button."""
        return [([self.info_button], []), (list(self.menu_block_buttons.values()), [self.menu_overflow])]

    def mpv_arguments(self):
        arguments = [*super().mpv_arguments(), "--resume-playback=no", "--cache=yes", "--demuxer-max-bytes=256MiB",
                     "--demuxer-max-back-bytes=64MiB"]
        alang = mpv_language_list(self.audio_langs)
        if alang:
            arguments.append(f"--alang={alang}")
        slang = mpv_language_list(self.sub_langs)
        if slang:
            arguments.append(f"--slang={slang}")
        arguments += audio_arguments(self.audio, self.audio_delay())
        for feature in self.features:
            arguments += feature.arguments()
        return arguments

    def observed_properties(self):
        return tuple(dict.fromkeys(self.OBSERVE + tuple(p for f in self.features for p in f.OBSERVE)))

    def _start_backend(self):
        # yt-dlp resolves a web page opened with Open URL… (only http(s) addresses reach it);
        # no YouTube metadata (storyboards, qualities) as in the YouTube player (web=False). Which
        # yt-dlp, and what it is told for each page, is local_ytdlp's (design 11.30).
        self.backend.start(int(self.video.winId()), extra=self.mpv_arguments(), web=False,
                           observe=self.observed_properties(), ytdl=True,
                           ytdl_path=local_ytdlp.hook_path(self))

    # ------------------------------------------------------------ settings
    def _restore(self):
        super()._restore()
        # mpv's deband threshold and grain follow the strength preset only (11.1): set from it
        # at the start, so no saved pair stays in effect unseen under a preset the menu shows as
        # checked.
        self._strength_changed()
        values = self.settings
        self.audio = load_setup({key: values.value(f"audio/{key}") for key in SETUP_KEYS})
        try:
            delays = json.loads(values.value("audio/delays", "{}") or "{}")
        except (TypeError, ValueError):
            delays = {}
        self.audio_delays = path_delays(delays)
        path = values.value("audio/output_path", "pcm")
        self.output_path = path if path in OUTPUT_PATHS else "pcm"
        self._path_device = self.audio.device
        self.audio_langs = _split(values.value("languages/audio", ""))
        saved_subs = values.value("languages/subtitles")
        self.sub_langs = _split(saved_subs) if saved_subs is not None else default_subtitle_languages()
        mode = values.value("subtitles/mode", "auto")
        self.subtitle_mode = mode if mode in SUBTITLE_MODES else "auto"
        self.autoplay_next = values.value("library/autoplay", True, bool)
        self.last_folder = str(values.value("library/folder", "") or "")
        self.on_top = values.value("window/on_top", False, bool)
        if self.on_top:
            win_window.set_topmost(int(self.winId()), True)
        for feature in self.features:
            feature.restore(values)

    # ------------------------------------------------------------ opening files
    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open file", self.last_folder, VIDEO_FILTER)
        if path:
            self.open_path(path)

    def show_source(self):
        # The YouTube window's Ctrl+L / Open URL… source box is the local player's Open URL… dialog.
        self.open_url()

    @property
    def opened(self):
        """What plays: the local file (or disc) path, or the stream's address; '' for none."""
        return self.local_path or self.stream_url

    def ask_url(self):
        """The Open URL… dialog: the address typed or pasted, None when cancelled. It starts
        with the clipboard's address, if it holds one, and lists Recent addresses while they are
        on (design 11.31). Tests replace it."""
        clip = stream_url(QApplication.clipboard().text()) or ''
        label = local_ytdlp.url_note(self) + "\n\nAddress of a video, an HLS or DASH stream, or a page with a video:"
        items = self.url_choices(clip)
        if len(items) > 1 or (items and items[0] != clip):
            text, ok = QInputDialog.getItem(self, "Open URL", label, items, 0, True)
        else:
            text, ok = QInputDialog.getText(self, "Open URL", label, QLineEdit.EchoMode.Normal, clip)
        return text if ok else None

    def url_choices(self, clip=''):
        """What Open URL… offers: the clipboard's address, then Recent addresses while they are on."""
        streams = local_addresses.streams_of(self)
        recent = streams.recent_addresses() if streams is not None else []
        return list(dict.fromkeys([clip, *recent] if clip else recent))

    def open_url(self):
        """Open URL… (Ctrl+L, both right-click menus)."""
        text = self.ask_url()
        if text is not None and text.strip():
            self.open_stream(text)

    def open_stream(self, text, record=None):
        """Play a web address (design 11.15): an HLS or DASH manifest or a media file
        plays directly; a page goes through yt-dlp. The full picture chain runs, with
        the stream rules of Auto (e.g. Sharpen). No history or resume. ``record``: the
        open it goes on (one held for the renderer: _ready); None counts a new one."""
        url = stream_url(text)
        if url is not None:
            self._preparation_yield()
        if url is None:
            self._error("Use an http or https address of a video or stream.")
            return False
        if self.backend.failed and not self.revive():
            self._error(self.stopped_message() if self.stopped_after_loss else "The video renderer is not running. Restart the player.")
            return False
        record = self._count_open() if record is None else record
        if not self.backend.connected or self.restart_pending:
            if self.restart_pending:
                self.forget_resume()
                self.status.setText("Waiting for the video renderer to restart…")
            self.initial_source = url      # _ready opens it
            self._pending_open = (url, None, None, record)
            return True
        self._record_soon()
        self.media = None
        self._resume_entry = None
        self._resume_toast = 0
        self._subtitle_chosen = None
        self._auto_subtitle = True
        self.subtitle_outcome = None
        self.local_path = ''
        self.stream_url = url
        self.stream_title = self.file_format = ''
        self.url.setText(url)
        self.audio_state.pop("aid", None)
        self.intended_aid = None
        self.last_sid = None
        self._pending_subtitles = []
        self._select_external = None
        self.chapter_list, self.chapter_index, self.chapter_items = [], None, []
        self.seek.marks = []
        self._show_video()
        self.setWindowTitle(f"{stream_name(url)} · {BRAND}")
        streams = local_addresses.streams_of(self)
        token = self._opener.token
        if streams is None:
            self._open_stream_now(url)
        elif streams.before_open(url, lambda: self._open_stream_now(url, token)):
            # An HLS or DASH manifest is read first (Quality, the first frames' kind; design 11.31).
            self.error_banner.hide()
            self.status.setText("Opening video…")
        self._update_neighbor_buttons()
        return True

    def _open_stream_now(self, url, token=None):
        if self.stream_url != url or (token is not None and token != self._opener.token):
            return      # closed, or something else opened, while its manifest was read
        PlayerWindow.open_source(self, start_position=0)

    def _count_open(self):
        """An open asked, the viewer's or a client's (not the player's own next step of one: a folder's first video,
        the open held for the renderer): its record (local_open.Open); everything older on its way ends
        (_end_older)."""
        self.asked_open = local_open.Open()
        self._end_older()
        return self.asked_open

    def _end_older(self):
        """Everything on its way that could still take over the window ends (an open asked, Close file): a file
        looked at, a folder scanned, an address's manifest read, a Next or Previous being found, Up next's
        countdown, an entry of a page's playlist asked. An open held for the renderer stays (_ready)."""
        self._opener.cancel()
        local_queue.cancel_scan(self)
        streams = local_addresses.streams_of(self)
        if streams is not None:
            streams.cancel_read()
        self._neighbor_waiting = None
        self._cancel_up_next(quiet=True)
        self._entry_asked = None

    def open_page_entry(self, entry):
        """An entry of the playing page's playlist (design 11.31) the viewer asks for (Next, Previous, a row of its
        list) or Up next opens: an open of its own, on its way until mpv starts it (the entry before plays until
        then) or refuses it (_event)."""
        record = self._count_open()
        request = local_addresses.streams_of(self).play_entry(entry)
        if request is None:
            self._fail(record, '')      # mpv is away
        else:
            self._entry_asked = (record, entry.id, request)

    def open_on_its_way(self):
        """An open that can still take over the window is on its way: a file looked at, a folder scanned, an
        address's manifest read, an open held for the renderer, an entry of a page's playlist asked and not
        started, a Next or Previous being found (it opens its file once found)."""
        streams = local_addresses.streams_of(self)
        waiting = self._neighbor_waiting
        return bool(self.opening() is not None or local_queue.scanning(self) or self.initial_source
                    or (streams is not None and streams.waiting is not None) or self._entry_asked is not None
                    or (waiting is not None and waiting[2]))

    def _fail(self, record, reason=None):
        """The open ``record`` failed by its own failure, with the player's text for it (by default the error the
        window shows); one that has an outcome keeps it. A video that failed while an open was on its way ends
        when that open fails too, unless a load went since (_video_failed)."""
        if record is not None and not record.outcome:
            record.outcome = 'failed'
            record.reason = reason if reason is not None else (
                self.error_banner.message() if not self.error_banner.isHidden() else '')
        if self._failed_load == self._open_count:
            self._end_video()

    def _video_failed(self):
        """The video in the window cannot play (mpv's error, an address with nothing to play; the window said why).
        It is the newest open asked's, which failed, and it ends (_end_video), unless an open is on its way: then it
        ends only if that one fails too (_fail), and a load sent since leaves it behind."""
        self._failed_load = self._open_count
        if not self.open_on_its_way():
            self._fail(self.asked_open)

    def _end_video(self):
        """The player's own end of a video that cannot play (design 11.15): mpv has stopped it; the window forgets
        it and shows the home page (Close file does more)."""
        self._failed_load = None
        self.local_path = self.stream_url = ''
        self.subtitle_outcome = None
        self.setWindowTitle(self.WINDOW_TITLE)
        self._forget_video()        # a file that failed after its first frames: its statuses go with it
        self._show_home()
        for feature in self.features:
            feature.file_closed()
        self.presets.file_closed()
        self.apply_picture()

    def sub_timing(self):
        streams = local_addresses.streams_of(self)
        return streams.sub_timing() if streams is not None else 0.0

    def _show_clock(self):
        super()._show_clock()
        streams = local_addresses.streams_of(self)
        text = streams.clock_text() if streams is not None and self.stream_url else None
        total = getattr(self, "total", None)
        if text is not None and total is not None:
            total.setText(text)     # a live stream: Live, or how far behind it (design 11.31)

    def open_folder(self):
        """A folder of videos (a playlist with its subfolders), or a Blu-ray/DVD
        folder (its root, BDMV or VIDEO_TS)."""
        folder = QFileDialog.getExistingDirectory(self, "Open folder", self.last_folder)
        if folder:
            self.open_path(folder)

    def resolve_source(self, text):
        # Discs play from bd:// / dvd:// URLs (their device is a loadfile option).
        return text if local_disc.is_disc_url(text) else super().resolve_source(text)

    def _probe_colour(self, source):
        """A Blu-ray folder's or image's title is read from its first clip's header (local_disc.first_clip,
        on the probe's thread; an image through its UDF file system): a UHD disc's Dolby Vision
        enhancement layer comes on a stream of its own, which only that header names (design 11.18)."""
        if self.stream_url and source == self.stream_url:
            # A stream's first frames from its manifest (design 11.31).
            streams = local_addresses.streams_of(self)
            return streams.colour_future(source) if streams is not None else None
        media = self.media
        if media is not None and media.kind == 'bluray' and local_disc.is_disc_url(source):
            try:
                probe = media_colour.probe_async(lambda: local_disc.first_clip(media))
            except Exception:         # a thread that cannot start: no prediction
                return None
            probe.disc = True         # counts whenever it comes; one that cannot be read is said (_colour_late)
            return probe
        return super()._probe_colour(source)

    def open_path(self, path, start=None, title=None, subtitles=None, several=None, record=None):
        """Open a video (a subtitle file is added to the playing video), a folder
        (scanned with its subfolders into the playlist, which opens where the user
        is: local_queue.QueueFeature.open_folder), or a Blu-ray/DVD folder or image
        (``title``: a Blu-ray playlist, else the remembered or main one). Resumes
        where this file (or disc title) was left unless ``start`` is given;
        ``subtitles`` are added once it has loaded; ``several``: open_paths' videos, this one
        first (QueueFeature.verified). What the path is, its resume entry
        and its header are found off the GUI thread (local_open.find); the open goes on
        in _open_found unless something newer was opened meanwhile. ``record``: the open
        it goes on (a folder's first video, one held for the renderer); None counts a new one."""
        path = Path(str(path)).expanduser()
        if path.suffix.lower() in SUBTITLE_EXTENSIONS:
            if self.opening() is not None:
                self.subtitles_after_open().append(os.path.abspath(path))   # for the video being opened
            else:
                self.add_subtitle(str(path))
            return
        self._preparation_yield()
        record = self._count_open() if record is None else record
        queue = local_queue.queue_of(self)
        playing = self.backend.connected and not self.restart_pending and not self.backend.failed
        request = local_open.Request(path, start, title, list(subtitles) if subtitles else None,
                                     queue=queue is not None, discs=local_disc.feature_of(self) is not None,
                                     saved=self._record_soon() if playing else None, budget=self.PROBE_BUDGET,
                                     several=several, changes=queue.changes if queue is not None else 0,
                                     open=record)
        library = self.library
        self._opener.start(media_name(path), lambda: local_open.find(request, library), self._open_found,
                           worker=self.OPEN_WORKER, context=request, path=str(path),
                           failed=lambda: self._open_failed(record))     # the opener said why

    def opening(self):
        """The local_open.Request of the local open being looked at, None when none is."""
        return self._opener.opening()

    def subtitles_after_open(self):
        """Where subtitles for the video opening next go: the open being looked at, else the open file's
        (added once it has loaded)."""
        request = self.opening()
        if request is None:
            return self._pending_subtitles
        if request.subtitles is None:
            request.subtitles = []
        return request.subtitles

    def _open_failed(self, record, why=None):
        """The open ``record`` found nothing to play: the window says ``why`` (when given), and the open failed with
        it (_fail); Next and Previous follow the open file again (while it was looked at they followed it, and its
        open dropped a refresh still running)."""
        if why is not None:
            self._error(why)
        self._fail(record)
        if self.local_path:
            self._update_neighbor_buttons()

    def _open_found(self, found):
        """The GUI thread's part of open_path, with what local_open.find found."""
        request, path, target = found.request, found.path, found.target
        queue = local_queue.queue_of(self)
        if queue is not None and request.several is not None:
            queue.verified(request.several, found.existing or [], found.entry is not None, request.changes,
                           found.kind in (local_open.MEDIA, local_open.PLAYLIST))
        if found.kind == local_open.PLAYLIST:
            queue.open_playlist(path, request.open)     # its videos become the playlist; it opens the first
            return
        if found.kind == local_open.FOLDER:
            queue.open_folder(path, request.subtitles or (), request.open)
            return
        if found.kind == local_open.EMPTY:
            self._open_failed(request.open, f"No video files in {path}")
            return
        if found.kind == local_open.MISSING:
            self._open_failed(request.open, f"File not found: {path}")
            self._offer_remove(str(path))
            return
        if found.kind == local_open.UNREADABLE:
            self._open_failed(request.open, f"Cannot open {path}: {found.error}")
            return
        start, title = request.start, request.title
        if self.backend.failed and not self.revive():
            self._open_failed(request.open, self.stopped_message() if self.stopped_after_loss
                              else "The video renderer is not running. Restart the player.")
            return
        if not self.backend.connected or self.restart_pending:
            # _ready opens it, so a file from the command line resumes too. During a renderer
            # restart the old mpv is still connected but about to go: the new one opens it,
            # with this call's start and title (a disc's URL is built then, not stored).
            if self.restart_pending:
                self.forget_resume()
                self.status.setText("Waiting for the video renderer to restart…")
            self.initial_source = str(path)
            self._pending_open = (str(path), start, title, request.open)
            if request.subtitles:
                self._pending_subtitles = list(request.subtitles)
            return
        self._cancel_up_next(quiet=True)
        entry = found.entry
        if queue is not None:
            queue.history_known(path, entry is not None)
        discs = local_disc.feature_of(self)
        if discs is not None:
            # A disc's title; another title or edition resumes from its own place.
            target, entry = discs.opening(target, entry, title, titles=found.titles)
        elif target.disc:
            target = replace(target, title=local_disc.choose_title(found.titles or [], title))
        if start is None:
            start = entry.position if entry and should_resume(entry.position, entry.duration) else 0
        self.media = target
        self._resume_entry = entry
        self._resume_toast = start
        # A per-file choice (resumed sid, off, or an external file) wins over the mode.
        self._subtitle_chosen = None
        if entry and (entry.sid is not None or entry.sid_external):
            self._subtitle_chosen = (entry.sid, entry.sid_external)
        self._auto_subtitle = not self._subtitle_chosen
        self.subtitle_outcome = (self.subtitle_mode, "resumed") if self._subtitle_chosen else None
        if queue is not None and not target.disc:
            queue.file_opening(path)      # a file not in the playlist brings its folder's videos
        self.local_path = str(path)
        self.local_key = found.key
        self.stream_url = ''
        self.last_folder = str(path.parent)
        self.settings.setValue("library/folder", self.last_folder)
        self.url.setText(local_disc.disc_url(target.kind, target.title) if target.disc else str(path))
        # mpv keeps the audio output when the next file has the same format and
        # then never re-sends current-ao/audio-out-params: keep them, re-query on load.
        self.audio_state.pop("aid", None)
        self.intended_aid = None
        self.last_sid = None
        self._pending_subtitles = []
        self.chapter_list, self.chapter_index, self.chapter_items = [], None, []
        self.seek.marks = []
        self._show_video()
        source = self.url.text() if target.disc else str(path)
        super().open_source(start_position=start, prepared=(source, found.probe))
        # open_source clears external subtitles; restore this file's own.
        self._select_external = None
        if entry:
            # Those still there (found off the GUI thread); a disc title's entry may have left them behind.
            existing = [s for s in found.subtitles if s in entry.external_subs]
            if entry.sid_external and entry.sid_external == found.selected:
                self._select_external = entry.sid_external
            self.external_subtitles.extend(s for s in existing if s != self._select_external)
        if request.subtitles and self.local_path:
            self._pending_subtitles = list(request.subtitles)
        self.opened_name = found.name or path.name     # a disc's own name, read with the open
        self.setWindowTitle(f"{self.opened_name} · {BRAND}")
        self._update_neighbor_buttons()

    def open_source(self, checked=False, *, resume=False, start_position=0, start_paused=False, status=None,
                    prepared=None):
        # A reload at the current position (resume=True) keeps this file's tracks.
        self._keep_tracks = bool(resume and self.opened)
        if self._keep_tracks:
            self._auto_subtitle = False
            self._resume_entry = None
            self._resume_toast = 0
            # The track we want: aid reads 'no' while the device is released or reselecting.
            track = self.current_audio_track()
            self._keep_aid = track["id"] if track else self.audio_state.get("aid")
            self._keep_sid = self.subtitles.currentData()
        before = self._open_count
        try:
            super().open_source(checked, resume=resume, start_position=start_position, start_paused=start_paused,
                                status=status, prepared=prepared)
        finally:
            if self._keep_tracks and self._open_count != before:
                self._kept_open = self._open_count    # a later open (another address) is not this one
            self._keep_tracks = False

    def open_paths(self, paths):
        """Several paths at once (drop, "Open with", command line): the first
        video opens and subtitle files among them are added to it once it has
        loaded. Several videos (folders count with all their videos, subfolders
        included) become the play queue; one folder alone opens as a folder
        playlist (open_path). Folders and playlists among several paths are
        expanded on a worker thread (local_queue.QueueFeature.open_several)."""
        paths = [str(p) for p in paths if str(p)]
        links = [p for p in paths if stream_url(p)]     # a web address on the command line
        paths = [p for p in paths if p not in links]
        subtitles = [p for p in paths if Path(p).suffix.lower() in SUBTITLE_EXTENSIONS]
        videos = [p for p in paths if p not in subtitles]
        if links and not videos:
            return self.open_stream(links[0])
        if links:
            log.warning('%d web addresses opened with files: the files open, the addresses do not', len(links))
        queue = local_queue.queue_of(self)
        if len(videos) > 1 and queue is not None and any(local_queue.needs_walk(v) for v in videos):
            queue.open_several(videos, subtitles, self._count_open())
            return True
        if len(videos) > 1:
            videos = local_queue.expand(videos) or videos
        asked = [os.path.abspath(v) for v in videos]
        if queue is not None:
            # Which exist (discs by their root or image) is found with the open (QueueFeature.verified); one
            # folder alone opens as a folder playlist, and no batch adopts it.
            queue.opened(asked, verify=True)
        if videos:
            self.open_path(videos[0], subtitles=[os.path.abspath(p) for p in subtitles],
                           several=asked if queue is not None else None)
            return bool(self.local_path or self.initial_source or self.opening() is not None
                        or local_queue.scanning(self))
        if subtitles and self.opening() is not None:
            self.subtitles_after_open().extend(os.path.abspath(p) for p in subtitles)   # the video being opened
            return True
        if subtitles and not self.loaded:
            self._error("Open a video before adding subtitles.")
            return False
        for path in subtitles:
            self.add_subtitle(path)
        return bool(subtitles)

    def open_forwarded(self, paths):
        """Paths from a second launch ("Open with"). Explorer starts one process
        per selected file: hand-offs close together join one queue
        (local_queue.QueueFeature.join). OPEN_DIALOG (the jump list's "Open a
        video…") shows the file dialog."""
        paths = [str(p) for p in paths]
        dialog = OPEN_DIALOG in paths
        paths = [p for p in paths if p != OPEN_DIALOG]
        self._bring_to_front()
        if dialog:
            QTimer.singleShot(0, self, self.open_file)  # not inside the socket's signal
        queue = local_queue.queue_of(self)
        if not paths or (queue is not None and (queue.join(paths) or queue.hold_subtitles(paths))):
            return
        self.open_paths(paths)
        if queue is not None:
            queue.begin_batch()

    def _bring_to_front(self):
        if self.isMinimized():      # back as it was: maximized or full screen stays so
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def _neighbor(self, step):
        """Where Next (step > 0) or Previous goes: a page's playlist entry while one plays (design
        11.31), else the queue, the folder, the next season (local_queue.target)."""
        if self.stream_url and not self.local_path:
            streams = local_addresses.streams_of(self)
            return streams.neighbor(step) if streams is not None else None
        return local_queue.target(self, step) if self.local_path else None

    def _open_target(self, target):
        if isinstance(target, local_addresses.PageEntry):
            self.open_page_entry(target)
        else:
            self.open_path(target)

    def play_neighbor(self, step):
        """Next/previous: a page's playlist, the queue, then the folder, then the next season."""
        if self.stream_url and not self.local_path:
            target = self._neighbor(step)
            if target is None:
                self.show_text("No next video" if step > 0 else "No previous video")
                return
            self._cancel_up_next(quiet=True)
            self._open_target(target)
            return
        if not self.local_path:
            return

        def go(found):
            target = found.get(step)
            if target is None:
                self.show_text("No next file" if step > 0 else "No previous file")
                return
            self.open_path(target)
        self._cancel_up_next(quiet=True)    # its video would open over the one asked, while that is found
        self._find_neighbors(go)

    def _find_neighbors(self, then=None, carried=()):
        """Next and Previous of the open file ({-1: path or None, 1: …}), found off the GUI thread (the
        folder, the next season and whether the playlist's files are still there are looked at, each
        time: a file added since counts), then the buttons and `then(found)`. One asked while the same
        route (local_queue.Route: the file, the playlist in its order, Repeat, Shuffle, seasons) is
        being found waits for that answer. A newer route of the same file (its playlist, Repeat or
        Shuffle changed) takes over the waiting `then`s; another file's drops them (a Next pressed
        before the user opened something else never opens over it)."""
        route = local_queue.route(self)
        if route is None:
            return
        waiting = self._neighbor_waiting
        if waiting is not None and waiting[1] == route:          # the same: wait for that answer
            self._neighbor_waiting = (waiting[0], route, [*carried, *waiting[2], *([then] if then else ())])
            return
        kept = waiting[2] if waiting is not None and _same_file(waiting[1], route) else ()
        thens = [*carried, *kept, *([then] if then is not None else ())]
        self._neighbor_token += 1
        token = self._neighbor_token
        self._neighbor_waiting = (token, route, thens)

        def work():
            try:
                return route, {step: route.find(step) for step in (-1, 1)}
            except Exception:
                log.exception('finding Next and Previous failed')
                return route, {-1: None, 1: None}
        if not self.OPEN_WORKER:
            self._neighbors_done(token, work())
            return
        relay = self._neighbors_found

        def run():
            result = work()
            try:
                relay.emit(token, result)
            except RuntimeError:        # the window is gone
                pass
        threading.Thread(target=run, name='luxacris-neighbors', daemon=True).start()

    def _neighbors_done(self, token, result):
        waiting = self._neighbor_waiting
        if waiting is None or waiting[0] != token:
            return
        self._neighbor_waiting = None
        route, found = result
        now = local_queue.route(self)
        if now != route:
            if _same_file(route, now):
                self._find_neighbors(carried=waiting[2])    # its order changed meanwhile: found again
            return                                          # another file opened: its Next is not these
        self._show_neighbors(found)
        thens = list(waiting[2])
        while thens:
            thens.pop(0)(found)
            if thens and local_queue.route(self) != route:
                self._find_neighbors(carried=thens)         # one opened the next file: the rest go on from it
                return

    def _update_neighbor_buttons(self):
        if self.local_path:
            self._find_neighbors()          # the buttons follow once found
            return
        self._show_neighbors({step: self._neighbor(step) for step in (-1, 1)})

    def _show_neighbors(self, found):
        """Previous and Next name where they go; greyed, they say there is none (play_neighbor's
        words: a page's video, else a file)."""
        noun = "video" if self.stream_url and not self.local_path else "file"
        for button, step, text in ((self.previous_button, -1, "Previous"), (self.next_button, 1, "Next")):
            target = found.get(step)
            button.setEnabled(target is not None)
            action = "next_file" if step > 0 else "previous_file"
            name = target.name if isinstance(target, local_addresses.PageEntry) else media_name(target)
            label = (self.key_tip(f"{text}: {name}", action) if target is not None
                     else f"No {text.lower()} {noun}")
            button.setToolTip(label)
            button.setAccessibleName(label)
        shell = next((f for f in self.features if isinstance(f, local_shell.ShellFeature)), None)
        if shell is not None:
            shell.neighbors_changed()  # the media flyout's ⏮ ⏭

    def close_file(self):
        """Ctrl+W: stop and return to the home page (position is kept for resume). The newest open asked, and one
        held for the renderer, end closed (one that failed keeps its failure): nothing of them opens after it, nor
        the video a renderer restart would open again, and everything on its way ends (_end_older)."""
        if self.calibrating() and not self._calibration_ending:
            return self.end_calibration(False)  # closes the file after collecting its last readings
        self.closes += 1
        held = self._pending_open
        for record in (self.asked_open, held[3] if held else None):
            if record is not None and not record.outcome:
                record.outcome = 'closed'
        self.initial_source, self._pending_open = '', None
        self.forget_resume()
        self._end_older()
        self.field_check.cancel()       # Deinterlacing Auto's helper mpv, if it still runs
        self._record_current()
        if self.info_visible:
            self.toggle_info()
        if self.backend.connected and (self.local_path or self.loaded or self.loading):
            self.backend.command("stop")
        self.local_path = self.stream_url = ''
        self.source = ''
        self.loaded = self.loading = False
        self._update_awake()
        self.position = self.duration = 0.0
        self.external_subtitles.clear()
        self._pending_subtitles = []
        self.intended_aid = None
        self._clock_start.stop()
        self._await_track_decoder = False
        self.audio_state = {key: value for key, value in self.audio_state.items() if key == "audio-device-list"}
        self._tracks([])
        self.subtitle_outcome = None
        self._forget_video()    # without a video, Post-processing's rows read as settings only
        self.chapter_list, self.chapter_index, self.chapter_items = [], None, []
        self.seek.marks = []
        self.seek.setValue(0)
        self.seek.setEnabled(False)
        self.play.setEnabled(False)
        self.save_timer.stop()
        self.settings_menu.hide()
        self.setWindowTitle(self.WINDOW_TITLE)
        self._update_neighbor_buttons()
        self._update_audio_status()
        self._show_home()
        for feature in self.features:
            feature.file_closed()
        self.presets.file_closed()      # nothing plays: the preset chosen in the menu is in effect again
        self.apply_picture()            # the statuses, judged again without a video

    def _show_home(self):
        self.home.refresh()
        self.stack.setCurrentWidget(self.home)
        self.home.focus_list()
        release_check.offer(self)       # a newer release, said only while nothing plays
        # A message the picture was still showing stays, on the home page, for the rest of its time.
        text, until = getattr(self, "_last_message", None) or ("", 0.0)
        left = until - time.monotonic()
        if text and left > 0.3:
            self.home.say(text, left * 1000)

    def show_text(self, text, ms=2000):
        """On the video, mpv's OSD; on the home page, where mpv's OSD is not on screen, the
        page's message (HomePage.say), so nothing the player says is lost while nothing plays."""
        literal = str(text).replace("$$", "$")      # osd_literal's escape is for mpv only
        single = bool(text) and "\n" not in literal  # not Playback info's lines
        self._last_message = (literal, time.monotonic() + ms / 1000) if single else None
        if getattr(self, "stack", None) is not None and self.home_visible():
            if single:
                self.home.say(literal, ms)
                return
            if not text:
                self.home.message.hide()     # show_text('') clears a message, here as on the OSD
        super().show_text(text, ms)

    def log_heading(self, source):
        if self.local_path:
            return media_name(self.local_path)
        return super().log_heading(source)

    def _show_video(self):
        self.stack.setCurrentWidget(self.video)
        self.video.setFocus()
        release_check.withdraw(self)

    def home_visible(self):
        return self.stack.currentWidget() is self.home

    def menu_area(self):
        # The home page's Settings: the video page is not laid out while hidden.
        return self.stack.currentWidget()

    def place_subtitles(self, fresh=False):
        """The view feature owns the subtitle size and position (local_view): it sends the
        console's lift with them."""
        from .local_view import ViewFeature
        view = next((f for f in getattr(self, 'features', ()) if isinstance(f, ViewFeature)), None)
        if view is None:
            super().place_subtitles(fresh)
            return
        if fresh:
            view.sent = {}
        view._apply_subtitles()

    def _record_current(self):
        """Save the position and track choices of the open file, and wait for it (the saves before it
        too): closing the file or the window. The saved Entry, or None."""
        saved = self._record_soon()
        return saved[1].result() if saved is not None else None

    def _record_soon(self):
        """Save them on the saving thread (local_open.Saver), in order after the saves before: the GUI
        thread does not wait (the video's file is looked at, maybe on a share). (path, Future), or None
        when nothing is to be saved."""
        record = self._record_args()
        if record is None:
            return None
        args, kwargs = record
        return args[0], self._library_saver().save(self.library, args, kwargs)

    def library_job(self, job):
        """`job()` on the saving thread after the saves before it (it reads or changes what they save):
        a Future of its result."""
        return self._library_saver().run(job)

    def _library_saver(self):
        if self._saver is None or self._saver.inline != (not self.OPEN_WORKER):
            self._saver = local_open.Saver(inline=not self.OPEN_WORKER)
        return self._saver

    def _record_args(self):
        """library.record's (args, kwargs) for the open file's position and track choices, None when
        nothing is to be saved."""
        if not self.local_path or not self.loaded or self.duration <= 0 or self.library is None:
            return None
        aid = self.intended_aid
        sid, sid_external = self._subtitle_chosen or (None, None)
        extras = {}
        for feature in self.features:
            extras.update(feature.entry_state() or {})
        return ((self.local_path, self.position, self.duration),
                dict(aid=aid if isinstance(aid, int) and not isinstance(aid, bool) else None,
                     sid=sid, external_subs=list(self.external_subtitles), sid_external=sid_external,
                     extras=extras))

    # ------------------------------------------------------------ per-file options
    def load_options(self, position, paused):
        self._start_clock_wait()
        options = {"start": str(position), "pause": "yes" if paused else "no"}
        alang = mpv_language_list(self.audio_langs)
        if alang:
            options["alang"] = alang
        options.update(subtitle_options(self.subtitle_mode))
        entry = self._resume_entry
        if entry is not None:
            if entry.aid:
                options["aid"] = str(entry.aid)
            if entry.sid_external:
                pass  # selected after sub-add on file-loaded
            elif entry.sid == SUBS_OFF:
                options["sid"] = "no"
            elif entry.sid:
                options["sid"] = str(entry.sid)
        elif self._keep_tracks:
            # A renderer restart reopens the file with its playing tracks.
            aid, sid = self._keep_aid, self._keep_sid
            if isinstance(aid, int) and not isinstance(aid, bool):
                options["aid"] = str(aid)
            if isinstance(sid, int) and not isinstance(sid, bool):
                options["sid"] = str(sid)
        # A runtime `set aid N` (select/cycle/reselect) stays in mpv's options and
        # would pick track N in the next file with the same layout, ignoring alang.
        # (sid needs nothing: subtitle_options always passes one.)
        options.setdefault("aid", "auto")
        for feature in self.features:
            options.update(feature.load_options(entry))
        if self._calibration is not None:
            # a calibration clip (enable_preparation): looped, no sound or subtitles, playing
            options.update({"loop-file": "inf", "aid": "no", "sid": "no", "pause": "no"})
        return options

    # ------------------------------------------------------------ tracks
    @property
    def waiting_for_tracks(self):
        return self.loaded and self.media_tracks is self._unlisted_tracks

    def _track(self, kind, track_id):
        return next((t for t in self.media_tracks if t.get("type") == kind and t.get("id") == track_id), None)

    def _tracks(self, tracks):
        super()._tracks(tracks)
        sid = self._subtitle_chosen and self._subtitle_chosen[0]
        if sid and self._track("sub", sid) is None:   # the file no longer has the saved embedded track
            self._subtitle_chosen = self._subtitle_entry(self.subtitles.currentData())
        self._apply_subtitle_mode()
        self._update_audio_status()

    def _apply_subtitle_mode(self):
        """The mode's pick (local_media.choose_subtitle), once per file, after it
        loaded: mpv's own sid/slang/fallback options cannot express the modes.
        Never overrides a choice made for this file (by the user or resumed)."""
        if not self._auto_subtitle or not self.loaded or not self.opened or not self.media_tracks:
            return
        self._auto_subtitle = False
        track = self.current_audio_track()
        choice = choose_subtitle(self.media_tracks, self.subtitle_mode, self.sub_langs,
                                 track.get("lang") if track else None)
        # What happened, for the menus (design 10 R1): not recomputed later.
        self.subtitle_outcome = (self.subtitle_mode, "no subtitles" if choice is None else
                                 "off for this video" if choice == "no" else choice)
        if choice is None:
            return
        current = self.subtitles.currentData()
        current = current if isinstance(current, int) and not isinstance(current, bool) else "no"
        if choice != current:
            self._before_sid(choice)
            self.backend.set("sid", choice)
            self._set_subtitle_combo(choice)
        if choice != "no":
            self.last_sid = choice

    def track_label(self, track):
        return track_label(track)

    def current_audio_track(self):
        aid = self.audio_state.get("aid")
        if not (isinstance(aid, int) and not isinstance(aid, bool)):
            # 'no' while the device is released on pause or the track reselected:
            # the track is still this file's choice.
            aid = self.intended_aid
        track = self._track("audio", aid) if isinstance(aid, int) and not isinstance(aid, bool) else None
        if track is None and "aid" not in self.audio_state:
            track = next((t for t in self.media_tracks if t.get("type") == "audio" and t.get("selected")), None)
        return track

    @staticmethod
    def short_track_name(track):
        """Compact main-menu value: "Japanese · TrueHD"."""
        if not track:
            return 'Off'
        code = str(track.get('lang') or '')
        name = language_name(code) if code and language(code) not in NO_LANGUAGE else ''
        codec = codec_label(track).removesuffix(' Atmos')  # the menu row has ~20 characters
        return ' · '.join(p for p in (name, codec) if p) or f"Track {track.get('id')}"

    def audio_menu_tracks(self):
        current = self.current_audio_track()
        return [{"id": t["id"], "name": track_label(t), "selected": current is t}
                for t in self.media_tracks if t.get("type") == "audio"]

    def subtitle_menu_tracks(self):
        sid = self.subtitles.currentData()
        tracks = [{"id": "no", "name": "Off", "selected": sid in (None, "no")}]
        tracks += [{"id": t["id"], "name": track_label(t), "selected": sid == t["id"]}
                   for t in self.media_tracks if t.get("type") == "sub"]
        return tracks

    def subtitle_value(self):
        sid = self.subtitles.currentData()
        track = self._track("sub", sid)
        if not track:
            return "Off"
        name = self.short_track_name(track)
        return name + (" · Forced" if track.get("forced") else "")

    def select_audio(self, track_id, remember=True):
        track = self._track("audio", track_id)
        if track is None:
            return
        if self.audio_extras is not None:
            self.audio_extras.before_track(track)  # night filter out before a bitstream starts
        self.backend.set("aid", track_id)
        if track_id != self.audio_state.get("aid"):
            # mpv keeps the previous track's audio-out-params until the new decoder has
            # started (seconds on a 4K Dolby Vision file): "AC3 5.1 → PCM 7.1" would mix
            # the new track with the old output. Starting… until audio-params comes back:
            # asked, as a track of the same format brings no change for observe to send.
            self._start_audio_switch(track)
            self.refresh_audio_state()
        self.audio_state["aid"] = track_id
        self.intended_aid = track_id
        if remember and not _is_commentary(track):
            langs = remember_language(self.audio_langs, track.get("lang"))
            if langs != self.audio_langs:
                self.audio_langs = langs
                self.settings.setValue("languages/audio", ",".join(langs))
        self._update_audio_status()
        self.show_text("Audio: " + osd_literal(track_label(track)))

    def _subtitle_entry(self, sid):
        """The library's (sid, external path) for a subtitle choice."""
        if not isinstance(sid, int) or isinstance(sid, bool):
            return SUBS_OFF, None
        track = self._track("sub", sid)
        if track and track.get("external-filename"):
            wanted = os.path.normcase(os.path.abspath(track["external-filename"]))
            for path in self.external_subtitles:
                if os.path.normcase(os.path.abspath(path)) == wanted:
                    return None, path
        return sid, None

    def _choose_subtitle(self, choice):
        """A subtitle choice made for this file: the mode stays out of it."""
        self.subtitle_outcome = (self.subtitle_mode, "kept your choice" if self._auto_subtitle else "your choice")
        self._auto_subtitle = False
        self._subtitle_chosen = choice

    def select_subtitle(self, track_id, remember=True):
        self._before_sid(track_id)
        if track_id in (None, False, "no"):
            self._choose_subtitle((SUBS_OFF, None))
            self.backend.set("sid", "no")
            self._set_subtitle_combo("no")
            self.show_text("Subtitles off")
            return
        track = self._track("sub", track_id)
        if track is None:
            return
        self._choose_subtitle(self._subtitle_entry(track_id))
        self.backend.set("sid", track_id)
        self._set_subtitle_combo(track_id)
        self.last_sid = track_id
        if remember:
            self._remember_subtitle(track_id)
        self.show_text("Subtitles: " + osd_literal(track_label(track)))

    def _before_sid(self, track_id):
        """Every main-subtitle change asks the features first (mpv refuses a
        track that is already the second subtitles)."""
        for feature in self.features:
            feature.before_select_subtitle(track_id if track_id not in (None, False) else "no")

    def _subtitle_changed(self):
        # The base's subtitles model changed without select_subtitle (never shown
        # here; kept so no path can skip the features).
        sid = self.subtitles.currentData()
        self._before_sid(sid)
        self._choose_subtitle(self._subtitle_entry(sid))
        super()._subtitle_changed()

    def _set_subtitle_combo(self, track_id):
        self.subtitles.blockSignals(True)
        self.subtitles.setCurrentIndex(max(0, self.subtitles.findData(track_id)))
        self.subtitles.blockSignals(False)
        self.controls.sync()

    def _remember_subtitle(self, track_id):
        track = self._track("sub", track_id)
        if track is None:
            return
        self.last_sid = track_id
        langs = remember_language(self.sub_langs, track.get("lang"))
        if langs != self.sub_langs:
            self.sub_langs = langs
            self.settings.setValue("languages/subtitles", ",".join(langs))

    def cycle_audio(self):
        ids = [t["id"] for t in self.media_tracks if t.get("type") == "audio"]
        if not ids:
            self.show_text("No audio tracks")
            return
        current = self.current_audio_track()
        index = ids.index(current["id"]) if current and current["id"] in ids else -1
        self.select_audio(ids[(index + 1) % len(ids)], remember=False)

    def cycle_subtitles(self):
        ids = ["no"] + [t["id"] for t in self.media_tracks if t.get("type") == "sub"]
        current = self.subtitles.currentData()
        index = ids.index(current) if current in ids else 0
        self.select_subtitle(ids[(index + 1) % len(ids)], remember=False)

    def toggle_captions(self):
        """C: subtitles off, or back on with the last track."""
        current = self.subtitles.currentData()
        subs = [t["id"] for t in self.media_tracks if t.get("type") == "sub"]
        if current not in (None, "no"):
            self.last_sid = current
            self.select_subtitle("no")
        elif subs:
            self.select_subtitle(self.last_sid if self.last_sid in subs else self._preferred_subtitle(),
                                 remember=False)
        else:
            self.show_text("No subtitles")

    def _preferred_subtitle(self):
        """Full subtitles in a preferred language (the Always pick), else the first track."""
        track = self.current_audio_track()
        choice = choose_subtitle(self.media_tracks, "always", self.sub_langs, track.get("lang") if track else None)
        subs = [t["id"] for t in self.media_tracks if t.get("type") == "sub"]
        return choice if choice in subs else subs[0]

    def set_subtitle_mode(self, mode):
        mode = mode if mode in SUBTITLE_MODES else "auto"
        self.subtitle_mode = mode
        self.settings.setValue("subtitles/mode", mode)
        if mode == "off" and self.loaded:
            self.select_subtitle("no")
        else:
            self.show_text(f"Subtitle mode: {SUBTITLE_MODES[mode]}" + (" · from the next file" if self.loaded else ""))

    def add_subtitle(self, path):
        if not self.loaded:
            self._error("Open a video before adding subtitles.")
            return
        path = os.path.abspath(path)
        wanted = os.path.normcase(path)
        if not any(os.path.normcase(p) == wanted for p in self.external_subtitles):
            self.external_subtitles.append(path)
        loaded = next((t for t in self.media_tracks if t.get("type") == "sub" and t.get("external-filename")
                       and os.path.normcase(os.path.abspath(t["external-filename"])) == wanted), None)
        if loaded is not None:
            # Already loaded (dropped twice): select it instead of adding a duplicate.
            self.select_subtitle(loaded["id"], remember=False)
            return
        self._choose_subtitle((None, path))
        self.backend.command("sub-add", path, "select")
        self.show_text("Subtitles: " + osd_literal(Path(path).name))

    def open_subtitle(self):
        if not self.loaded:
            self._error("Open a video before adding subtitles.")
            return
        folder = str(Path(self.local_path).parent) if self.local_path else self.last_folder
        path, _ = QFileDialog.getOpenFileName(self, "Load subtitles", folder, self.SUBTITLE_FILTER)
        if path:
            self.add_subtitle(path)

    def choose_icc_profile(self):
        """Video ▸ Colour profile ▸ Choose file…: an ICC display profile for SDR
        output. A file that is not one is refused with the reason (nothing changes)."""
        from .local_ui import COLOR_FOLDER
        current = self.display.setup.icc_file
        folder = str(Path(current).parent) if current else str(COLOR_FOLDER)
        path, _ = QFileDialog.getOpenFileName(self, "Colour profile", folder,
                                              "ICC profiles (*.icc *.icm);;All files (*)")
        if not path:
            return False
        problem = display_probe.icc_file_problem(path)
        if problem:
            self.show_text(f"Colour profile: {osd_literal(Path(path).name)} · {problem}", 3000)
            return False
        self.set_display_setup(icc_mode="file", icc_file=str(Path(path)))
        plan = self.display.icc_plan()
        self.show_text(f"Colour profile: {osd_literal(Path(path).name)}"
                       + (f" · not used: {plan.reason}" if plan.reason else ""), 3000)
        return True

    # ------------------------------------------------------------ chapters
    def _update_chapters(self):
        self.chapter_items = chapter_marks(self.chapter_list, self.duration)
        self.seek.marks = ([c["start"] / self.duration for c in self.chapter_items if c["start"] > 0]
                           if self.duration > 0 else [])
        self.seek.update()

    def chapter_menu(self):
        return [{**c, "selected": c["index"] == self.chapter_index} for c in self.chapter_items]

    def select_chapter(self, index):
        if not self.loaded or not self.chapter_items:
            return
        self._announce_chapter = True
        self.backend.set("chapter", int(index))

    def step_chapter(self, step):
        if not self.loaded:
            return
        if not self.chapter_items:
            self.show_text("No chapters")
            return
        self._announce_chapter = True
        self.backend.command("add", "chapter", step)

    def _chapter_text(self):
        items = self.chapter_items
        position = next((i for i, c in enumerate(items) if c["index"] == self.chapter_index), None)
        if position is None:
            return ""
        return f"Chapter {position + 1}/{len(items)} · {osd_literal(items[position]['title'])}"

    # ------------------------------------------------------------ audio output
    def audio_setup(self):
        return self.audio

    def audio_devices(self):
        return device_choices(self.audio_state.get("audio-device-list"), self.audio.device)

    def _device_label(self):
        if self.audio.device in ("", "auto"):
            return ""
        return dict(self.audio_devices()).get(self.audio.device, "")

    def track_has_no_sound(self):
        """A switch reached its deadline with no decoder for the selected track (one switched to after its end):
        the device mpv keeps open still describes the output before the switch, so the rows read no sound until
        the decoder reports, another switch or the next file. A switch that ended early had its decoder; at a
        file's start nothing changes; with no device the rows read no output."""
        return bool(self._await_track_decoder and not self._audio_switching() and self.audio_state.get("current-ao"))

    def audio_output_opening(self):
        """The output is opening: a switch (_audio_switching, then _output_pending) or a released track's restore
        (local_audio_extras.restoring_output), until its decoder and output report or the deadline passes; or a
        device open for the track whose output has reported no format yet. Never without a file: a switch or a
        restore the file's close cut short opens nothing."""
        if not self.loaded:
            return False
        extras = self.audio_extras
        if self._audio_switching() or (extras is not None and extras.restoring_output()):
            return True
        # a switch's decoder reported: mpv keeps the output before it until it reports this track's, at most until
        # the switch's deadline (_audio_switch_expired)
        return bool(self.current_audio_track() and self.audio_state.get("current-ao")
                    and (self._output_pending or not self._has_audio_format(self.audio_state.get("audio-out-params")))
                    and not self.track_has_no_sound())

    def audio_output_state(self):
        """mpv's output state as every row reads it (the status, Encode to Dolby Digital, Speaker layout, the
        volume, the output path and the delay page, Night mode, ReplayGain): no output params while the output
        opens (mpv still reports the one before it, or none), with no device, or for a track with no sound."""
        state = {key: self.audio_state.get(key) for key in self.AUDIO_STATE}
        state["track"] = self.current_audio_track() if self.loaded else None
        state["device_label"] = self._device_label()
        state["switching"] = self.audio_output_opening()
        if self.track_has_no_sound():
            state["no_sound"] = True
        if state["switching"] or state.get("no_sound") or not state["current-ao"]:
            state["audio-out-params"] = None
        return state

    def path_on_chosen_device(self):
        """The output path (output_path) was last followed on the device chosen now: the delay page's "Last
        output" is that device's; after another device was chosen it names the device until it reports. Within the
        session: at a start the chosen device is taken as the last path's."""
        return self._path_device == self.audio.device

    def current_output_path(self):
        """The output path open now whose delay is in use (output_path, local_audio.output_path): '' without a
        file, with no output, while it opens, for a track with no sound, and while an encoding or passthrough
        change holds the path until mpv reports (_path_hold: the old output reads as another path)."""
        path = output_path(self.audio_output_state(), self.audio) if self.loaded else ""
        return path if path == self.output_path else ""

    def audio_status(self):
        if self.loaded and self.audio_extras is not None and self.audio_extras.released:
            return RELEASED
        return audio_status(self.audio_output_state(), self.audio)

    def _audio_switching(self):
        return time.monotonic() < self._audio_switch_until

    def _start_audio_switch(self, track=None):
        """A track switch, a new decoder or a reopened device: Starting… until the new
        decoder reports its format and the device is open (_audio_switched), at most
        AUDIO_SWITCH_S. The old track's audio-params are dropped, so an early reply
        cannot pass them off as the new decoder's, and so are the replies to the
        queries asked before (_ask_audio): mpv answers those with the old output."""
        self._clock_keep_bitstream = bool(track and can_bitstream(self.audio, track) and self.audio_bitstreamed())
        self._await_track_decoder = True
        self._output_pending = True
        self.audio_state["audio-params"] = None
        self._audio_switches += 1
        self._clock_output_current = False
        refresh = self._refresh_feature()
        if refresh is not None:
            refresh._discard_sync_polls()
        self._arm_audio_switch(self.AUDIO_SWITCH_S)
        extras = self.audio_extras
        if extras is not None and not (track is not None and track.get("id") == self.intended_aid):
            extras.end_release_clock()      # another track or output: the clock kept for the released one ends

    def _arm_audio_switch(self, seconds):
        self._audio_switch_until = time.monotonic() + seconds
        self._audio_switch_timer.start(round(seconds * 1000))

    def _audio_switch_expired(self):
        """The deadline passed without the new output reporting: show what mpv has
        (a device that refused the format reads 'No audio output', a track with no decoder
        no sound: track_has_no_sound), also while paused. The timer is the deadline's own
        (restarted by each arm): it ends the switch even where time.monotonic's coarser
        clock has not reached the deadline yet. A switch whose decoder reported earlier ends its wait for the
        output here too (_output_pending): the format mpv keeps applies, the one before the switch or none."""
        if self._local_closed:
            return      # closed while it waited
        pending, self._output_pending = self._output_pending, False
        if self._audio_switch_until or pending:
            self._audio_switch_until = 0.0
            if not self._has_audio_format(self.audio_state.get("audio-params")) or not self.audio_state.get("current-ao"):
                self._clock_keep_bitstream = False
            if self.loaded:
                self._ask_audio("audio-out-params")
            self._update_audio_status()

    def _audio_switched(self):
        """After a switch, the decoder reports its format and the device is open again:
        the output's params are the new ones. True when the switch ended now. mpv
        reporting no output while switching shortens the wait to AUDIO_NO_AO_S: a
        reopening device comes back sooner, one that refused the format does not."""
        if not self._audio_switching():
            return False
        decoded = self.audio_state.get("audio-params")
        if self._has_audio_format(decoded) and self.audio_state.get("current-ao"):
            self._audio_switch_until = 0.0
            self.refresh_audio_state()      # a kept output format is not re-sent by observe
            return True
        if "current-ao" in self.audio_state and not self.audio_state.get("current-ao") and (
                self._audio_switch_until > time.monotonic() + self.AUDIO_NO_AO_S):
            self._arm_audio_switch(self.AUDIO_NO_AO_S)
        return False

    def encode_status(self):
        """The 'Encode to Dolby Digital' row value: 'Active · 5.1', 'Not used · stereo source', ''."""
        if self.loaded and self.audio_extras is not None and self.audio_extras.released:
            return ""
        return encode_value(self.audio_output_state(), self.audio)

    def set_passthrough(self, code, enabled):
        codes = set(self.audio.passthrough)
        codes.add(code) if enabled else codes.discard(code)
        self.set_audio_setup(passthrough=tuple(c for c in PASSTHROUGH if c in codes))

    def set_audio_setup(self, **changes):
        """Change the output setup and apply it live (see local_audio.reload_plan)."""
        new = replace(self.audio, **changes)
        new = replace(new, passthrough=tuple(c for c in PASSTHROUGH if c in set(new.passthrough)),
                      device=new.device or "auto")
        old, self.audio = self.audio, new
        if new == old:
            return
        for key, value in dump_setup(new).items():
            self.settings.setValue(f"audio/{key}", value)
        props, action = reload_plan(old, new)
        if (old.encode_ac3, old.passthrough) != (new.encode_ac3, new.passthrough):
            # mpv's output state still describes the old setup until it reports
            # again: read with the new one, it names the wrong path (encoding off
            # over an spdif-ac3 output reads as AC3 passthrough).
            self._path_hold = self._output_snapshot()
        if old.device != new.device:
            self.backend.set("audio-delay", self.audio_delay())
        for key, value in props.items():
            self.backend.set(key, value)
        encoder = encoder_command(old, new)
        if encoder:
            # Also without a file: af is an option, the next file starts with it.
            # A playing track's output reopens in the new format by itself.
            self.backend.command(*encoder)
            self.refresh_audio_state()
        if action == "reselect":
            if any(key in props for key in ("audio-device", "audio-exclusive", "audio-channels")):
                self._reload_output()
            self._reselect_audio()
        elif action == "ao-reload":
            self._reload_output()
        if self.audio_extras is not None:
            self.audio_extras.end_release_clock()   # the clock kept for a released device was this setup's
        self._update_audio_status()
        self.settings_menu.refresh_status()

    def _audio_playing(self):
        aid = self.intended_aid
        return self.loaded and isinstance(aid, int) and not isinstance(aid, bool)

    def _reload_output(self):
        extras = self.audio_extras
        if self._audio_playing() and not (extras is not None and extras.released):   # it opens with them anyway
            self._start_audio_switch()      # the device reopens
            self.backend.command("ao-reload")
            self.refresh_audio_state()

    def _reselect_audio(self):
        """A new passthrough list only takes effect when the decoder is recreated
        (ao-reload keeps a PCM decoder): deselect and reselect the track. While the device is released on pause
        nothing reopens: the restore at Play opens a new decoder with the new list."""
        if self._audio_playing():
            # The intended track, not the property: it reads 'no' between the two sets.
            aid = self.intended_aid
            track = self._track("audio", aid)
            extras = self.audio_extras
            if track is not None and extras is not None:
                extras.before_track(track)  # it may bitstream now: Night mode's filter leaves first
            if extras is not None and extras.released:
                return
            self._start_audio_switch()      # a new decoder
            self.backend.set("aid", "no")
            self.backend.set("aid", aid)
            self.refresh_audio_state()

    def apply_audio(self):
        """Push the whole setup again and restart output (e.g. after the receiver
        was switched on, or another app released the device). While the device is released on pause it waits
        for Play, whose restore opens a new device and decoder: reopening now would take the device back from
        the app it was released for, and hold it for another pause time."""
        for key, value in audio_properties(self.audio).items():
            self.backend.set(key, value)
        self.backend.set("audio-delay", self.audio_delay())
        self._reload_output()
        self._reselect_audio()
        self._update_audio_status()
        extras = self.audio_extras
        released = self.loaded and extras is not None and extras.released
        self.show_text("Audio output restarts at Play" if released else "Restarting audio output")

    AUDIO_QUERY = ("current-ao", "audio-params", "audio-out-params", "audio-codec-name")
    AUDIO_SWITCH_S = 10.0       # at most this long "Starting…" after a track switch
    AUDIO_NO_AO_S = 3.0         # at most this long once mpv reports no output while switching
    AUDIO_QUERY_MS = (250, 1200)

    def refresh_audio_state(self):
        """Query the output state: observed properties are only re-sent on change,
        so a kept output (same format as the previous file, or a reselect that
        ends where it started) would otherwise leave the status stale."""
        def query():
            if self._local_closed or not self.opened or not self.backend.connected:
                return
            for prop in self.AUDIO_QUERY:
                self._ask_audio(prop)
        for delay in self.AUDIO_QUERY_MS:
            QTimer.singleShot(delay, self, query)

    def _ask_audio(self, prop):
        """Query an output property; the reply is tagged with the switches started when it was asked."""
        if prop == "audio-out-params" and self._audio_switching():
            return  # still the previous output; asked again once the new decoder is ready
        asked = self._audio_switches
        decoded = self._has_audio_format(self.audio_state.get("audio-params"))

        def reply(value):
            # A format queried before the new decoder opened can still be the old device's.
            if prop != "audio-out-params" or decoded == self._has_audio_format(self.audio_state.get("audio-params")):
                self._audio_reply(prop, value, asked)

        self.query(prop, reply)

    @staticmethod
    def _has_audio_format(params):
        return isinstance(params, dict) and bool(params.get("format"))

    def _clock_has_output(self):
        return self._clock_output_current and self._has_audio_format(self.audio_state.get("audio-out-params"))

    def _clock_output_reported(self, value):
        """A retained device format belongs to this track only once its decoder has reported."""
        decoded = self._has_audio_format(self.audio_state.get("audio-params"))
        no_device = "current-ao" in self.audio_state and not self.audio_state["current-ao"]
        if no_device:
            current = value is None and self.loaded and (decoded or not self._clock_start.isActive())
        else:
            # a PCM output beside a decoder that reports a bitstream is still the one before it (a late reply)
            stale = is_bitstreaming(self.audio_state.get("audio-params")) and not is_bitstreaming(value)
            current = decoded and self._has_audio_format(value) and not stale
        current = current and not self._audio_switching()
        changed = current != self._clock_output_current
        self._clock_output_current = current
        if current:
            self._output_pending = False
            self._clock_keep_bitstream = False
            extras = self.audio_extras
            if self._has_audio_format(value) and extras is not None and extras.restoring_output():
                extras.output_restored()        # the restored track's decoder and output settle the clock
        return changed

    def forget_output_reports(self):
        """The released device comes back (local_audio_extras): what was reported or asked while it was away
        describes no output, and the restored track's output counts once it reports again."""
        self._audio_switches += 1
        self.audio_state.pop("audio-params", None)
        self._clock_output_current = False
        self.refresh_audio_state()

    def _audio_source_reported(self, prop, value):
        if prop == "audio-params" and self._has_audio_format(value):
            if self.track_has_no_sound() and self.audio_extras is not None:
                self.audio_extras._query_output()   # night mode left the kept output's replies aside: ask again
            self._await_track_decoder = False
        switched = self._audio_switched()
        if self.loaded and not self._clock_has_output():
            if (prop == "audio-params" and self._has_audio_format(value)) or (prop == "current-ao" and value):
                self._ask_audio("audio-out-params")
        return switched

    def _audio_reply(self, prop, value, asked=None):
        if not self.opened:
            return
        if asked is not None and asked != self._audio_switches:
            return      # asked before the switch now under way: it describes the output before it
        changed = prop not in self.audio_state or self.audio_state[prop] != value
        self.audio_state[prop] = value
        if prop == "audio-out-params":
            changed = self._clock_output_reported(value) or changed
        elif prop in ("audio-params", "current-ao"):
            changed = self._audio_source_reported(prop, value) or changed
        if changed:
            self._update_audio_status()

    @property
    def audio_extras(self):
        """The WP-B feature (receiver, release on pause, this file's delay, night mode)."""
        return next((f for f in getattr(self, "features", ()) if isinstance(f, AudioExtrasFeature)), None)

    def device_audio_delay(self):
        """The output's delay, stored per device and output path (a TV takes a
        different time for PCM, a Dolby Digital it decodes, an Atmos bitstream)."""
        return delay_for(self.audio_delays, self.audio.device, self.output_path)

    def file_audio_offset(self):
        """The open file's delay on top of the device's (library extras.audio_offset)."""
        extras = self.audio_extras
        return extras.offset if extras is not None else 0.0

    def user_audio_delay(self):
        """The viewer's delay: the device's plus this file's."""
        return round(self.device_audio_delay() + self.file_audio_offset(), 3)

    def audio_delay(self):
        """The effective delay mpv plays with: the viewer's plus Motion's lag while it runs and the screen's
        (screen_lag)."""
        return round(self.user_audio_delay() + self.motion_lag() + self.screen_lag(), 3)

    def set_audio_delay(self, seconds, osd=True):
        """This output's delay (the device's for its current path; the delay page)."""
        self.audio_delays = with_delay(self.audio_delays, self.audio.device, seconds, self.output_path)
        self.settings.setValue("audio/delays", json.dumps(self.audio_delays))
        self.backend.set("audio-delay", self.audio_delay())
        if osd:
            self.show_text(delay_osd(self.device_audio_delay(), self.file_audio_offset(), path=self.output_path))

    def _follow_output_path(self):
        """The playing track's output path is known: when it differs from the
        last one (passthrough, PCM, Dolby Digital encoding), its own delay applies."""
        if self._path_hold is not None:
            if self._output_snapshot() == self._path_hold:
                return   # nothing new from mpv since the setup changed
            self._path_hold = None
        path = output_path(self.audio_output_state(), self.audio) if self.loaded else ""
        if path:
            self._path_device = self.audio.device
        if not path or path == self.output_path:
            return
        before = self.audio_delay()
        self.output_path = path
        self.settings.setValue("audio/output_path", path)
        if self.audio_delay() != before:
            self.backend.set("audio-delay", self.audio_delay())

    def _output_snapshot(self):
        """The output's own report (a decoder's alone keeps the hold), or a switch started since."""
        state = self.audio_state
        return self.opened, self._audio_switches, state.get("audio-out-params"), state.get("current-ao")

    def set_file_audio_delay(self, seconds, osd=True):
        """This file's offset (±2 s); stored with the file when it is recorded."""
        extras = self.audio_extras
        if extras is None or not self.local_path:
            return
        extras.set_offset(seconds)
        self.backend.set("audio-delay", self.audio_delay())
        if osd:
            self.show_text(delay_osd(self.device_audio_delay(), self.file_audio_offset(), breakdown=True))

    def nudge_audio_delay(self, ms):
        """Ctrl+− / Ctrl+=: the open file's delay (the device's without a file)."""
        if self.local_path and self.audio_extras is not None:
            self.set_file_audio_delay(self.file_audio_offset() + ms / 1000)
        else:
            self.nudge_device_delay(ms)

    def nudge_device_delay(self, ms):
        self.set_audio_delay(self.device_audio_delay() + ms / 1000)

    def _update_audio_status(self):
        self._follow_output_path()
        state = self.audio_output_state()
        locked = self._track_may_bitstream() if state["switching"] else is_bitstreaming(state["audio-out-params"])
        self.volume.setEnabled(not locked)
        self.volume.setToolTip("Volume is controlled by your TV or receiver" if locked else "Volume")
        settled = False
        if self._clock_start.isActive() and self.loaded:
            bitstream = is_bitstreaming(self.audio_state.get("audio-out-params"))
            known = self._clock_output_current and (not bitstream or self.current_audio_track() is not None)
            settled = known or bool(self.media_tracks) and not self._track_may_bitstream()
            if settled:
                self._clock_start.stop()
        refresh = self._refresh_feature()
        if refresh is not None:
            refresh.audio_changed(settled)
        self.apply_video_sync()      # Motion times frames without resampling while bitstreaming
        if self.audio_extras is not None:
            self.audio_extras.follow_output()
            # Exclusive mode or passthrough turned on while paused: the release countdown starts.
            self.audio_extras.ensure_release_timer()
        self.settings_menu.refresh_status()

    def video_sync_choice(self):
        """Sync to the display (local_refresh): the viewer's video-sync."""
        return next((f.sync for f in self.features if isinstance(f, local_refresh.RefreshRateFeature)), "audio")

    def _start_clock_wait(self):
        if can_bitstream(self.audio) and self.video_sync_choice() == "display-resample":
            self._clock_start.start()
        else:
            self._clock_start.stop()

    def _track_may_bitstream(self):
        track = self.current_audio_track()
        return (bool(track) or not self.media_tracks) and can_bitstream(self.audio, track)

    def audio_clock_pending(self):
        """The new file could bitstream, and its negotiated clock can still change the display lead."""
        return (self._clock_start.isActive() and (self.loading or self.loaded)
                and self.video_sync_choice() == "display-resample" and self.motion_sync_mode() is None
                and self._track_may_bitstream())

    def audio_bitstreamed(self):
        return bool(self.loaded and self.current_audio_track() and (self._clock_keep_bitstream or
                    (self._clock_output_current and is_bitstreaming(self.audio_state.get("audio-out-params")))))

    def clock_said_off(self):
        """mpv runs the audio clock under display-resample: bitstreamed output cannot be resampled, other changes
        of clock need a confirming poll. While the device is released on pause, and until the restored track's
        output reports, the clock from before the release (local_audio_extras.kept_said_off)."""
        extras = self.audio_extras
        if extras is not None and extras.kept_said_off is not None:
            return extras.kept_said_off
        refresh = self._refresh_feature()
        return bool(self.audio_bitstreamed() or (refresh is not None and refresh.sync_inactive))

    def display_sync_said_off(self):
        """The viewer's Sync to the display is on and mpv runs the audio clock (clock_said_off). Motion's
        video-sync and the Audio page follow the output itself."""
        refresh = self._refresh_feature()
        return bool(self.loaded and refresh and refresh.sync == "display-resample" and self.clock_said_off())

    def refresh_rate_now(self):
        """The refresh rate matched to the video, None when not switched (local_refresh)."""
        return next((f.rate_now() for f in self.features if isinstance(f, local_refresh.RefreshRateFeature)), None)

    def input_container(self):
        """Blu-ray, DVD, the file's extension, or a stream's HLS / DASH (else Stream), for the Input line."""
        media = self.media
        return ({"bluray": "Blu-ray", "dvd": "DVD"}.get(media.kind, "") if media is not None else "") or (
            Path(self.local_path).suffix.lstrip(".").upper() if self.local_path else
            STREAM_FORMATS.get(self.file_format, "Stream") + (" · live" if local_addresses.is_live(self) else "")
            if self.stream_url else "")

    def _screen_changed(self, _screen=None):
        super()._screen_changed(_screen)
        for feature in self.features:
            feature.screen_changed()

    def display_message(self):
        super().display_message()
        if not self._closing:
            for feature in getattr(self, "features", ()):     # also while the window is built
                feature.display_noticed()

    def _display_settled(self):
        super()._display_settled()
        if not self._closing:
            for feature in self.features:
                feature.display_settled()

    def hdr_switched(self, device, on):
        """Windows took the player's request to turn HDR on or off on `device` (local_hdr): a refresh rate switched
        there may have gone back to the desktop's with it (local_refresh reads the mode again)."""
        for feature in self.features:
            feature.hdr_switched(device, on)

    def display_changed(self):
        super().display_changed()
        for feature in getattr(self, "features", ()):     # also called while the window is built
            feature.display_changed()

    def picture_rate_changed(self):
        for feature in getattr(self, "features", ()):
            feature.picture_rate_changed()

    def apply_picture(self, *args):
        film = local_film.feature_of(self)
        if film is not None:
            film.watch()               # a Post-processing or Rescale choice may have changed (local_film)
        result = super().apply_picture(*args)
        refresh = self._refresh_feature()
        if refresh is not None:
            wish = (self._motion_level(), self.motion_auto, self.compare.isChecked(), self.motion_failed,
                    self.motion_cap(), self.motion_off, self.motion_slow, self.motion_fit)
            if wish != getattr(self, "_motion_wish_sent", None):
                # Motion's mode, Auto, its cap, Compare, or Motion off or slower here: the display follows (never the
                # speed)
                self._motion_wish_sent = wish
                refresh.motion_changed()
        return result

    def _refresh_feature(self):
        return next((f for f in getattr(self, "features", ()) if isinstance(f, local_refresh.RefreshRateFeature)),
                    None)

    def motion_display_note(self):
        refresh = self._refresh_feature()
        return refresh.motion_note(self._motion_level()) if refresh is not None else ""

    def motion_unsaved(self):
        """Motion's choice where nothing is saved: local_refresh.MOTION_DEFAULT (Auto; tests and probes: Off)."""
        return local_refresh.MOTION_DEFAULT

    def motion_default(self):
        """What Motion's Auto gives on this display for this video (local_refresh's motion_default); None while
        that is not known (before the features are made, too)."""
        refresh = self._refresh_feature()
        return refresh.motion_default() if refresh is not None else None

    def motion_default_line(self):
        refresh = self._refresh_feature()
        if not self.motion_auto or refresh is None:
            return ""
        return f"{refresh.motion_default_line()} {AUTO_SWITCH}"

    def motion_auto_rule(self):
        return local_refresh.AUTO_RULE

    def motion_tip(self):
        from .player_ui import MOTION_TIP
        return f"{MOTION_TIP} {local_refresh.AUTO_TIP}"

    def _motion_prepared(self):
        """Whether the preparation counts Motion as on (gpu_prepare.Context.motion: its programs prepared before the
        screen's calibration): a level chosen; following Auto, where Auto gives Remove judder for the calibration
        clips here (their rate at the speed they start from, the player's own, on the display the window is on), as
        the clips then play with it, measured as the films of that rate get it (Fit to this GPU's chain)."""
        if not self.motion_auto:
            return MOTION_LEVELS[self.motion.currentText()] != "off"
        refresh = self._refresh_feature()
        return refresh is not None and any(refresh.auto_answer(clip.fps, self.speed.value()).level == "even"
                                           for clip in prepare_screen.CALIBRATIONS)

    def motion_matched_hold(self):
        """Whether Match the display to the video holds the display at the video's mode, with Every frame at
        faster speeds on (local_refresh.holds_video_rate)."""
        refresh = self._refresh_feature()
        return refresh is not None and refresh.holds_video_rate()

    def motion_display_hz(self):
        """In full screen, the rate Partial and Smooth switch the display to (local_refresh), else the
        display's own."""
        refresh = self._refresh_feature()
        target = refresh.motion_target_hz() if refresh is not None else None
        return target or super().motion_display_hz()

    def preset_working(self):
        """The preset in effect's working state: while a video plays, what it started from (local_film's defaults:
        a change then is the video's own), else the choices in effect."""
        film = local_film.feature_of(self)
        if film is not None and film.defaults is not None:
            return {"post": dict(film.defaults["post"]), "pipeline": dict(film.defaults["pipeline"])}
        return super().preset_working()

    def apply_preset(self, values):
        """While a video plays the preset's values are its base, its own choices on top (local_film.rebase)."""
        film = local_film.feature_of(self)
        if film is None or not film.rebase(values):
            super().apply_preset(values)

    def display_setup_to_save(self):
        """The defaults' source fields while a video's own choices are in effect (local_film)."""
        film = local_film.feature_of(self)
        setup = super().display_setup_to_save()
        return film.setup_to_save(setup) if film is not None else setup

    def set_display_setup(self, **changes):
        film = local_film.feature_of(self)
        if film is not None:
            film.watch()               # before the change's own message: a video's first change is said (local_film)
        super().set_display_setup(**changes)
        if "mode" in changes:          # local_hdr: SDR output needs no Windows HDR
            for feature in self.features:
                feature.display_changed()

    def changeEvent(self, event):
        super().changeEvent(event)     # the HDR re-probe on activation
        if event.type() == QEvent.Type.WindowStateChange:
            fullscreen, minimized = self.isFullScreen(), self.isMinimized()
            if self.on_top:
                win_window.set_topmost(int(self.winId()), True)   # Qt's state changes may reset it
            for feature in self.features:
                feature.window_state(fullscreen, minimized)

    # ------------------------------------------------------------ OSD, info, frames
    def _show_info(self):
        if self.info_visible and self._audio_switching():     # observe may coalesce the switch: ask
            for prop in ("current-ao", "audio-params"):
                self._ask_audio(prop)
        super()._show_info()

    def info_title(self):
        if self.stream_url and not self.local_path:
            return osd_literal(stream_name(self.stream_url, self.stream_title))
        return osd_literal(media_name(self.local_path)) if self.local_path else "No file"

    def info_tail(self):
        """After Audio: the audio delay and the chapter."""
        lines = ["Audio delay: " + delay_text(self.user_audio_delay())] if self.user_audio_delay() else []
        chapter = self._chapter_text()
        if chapter:
            lines.append(chapter)
        return lines

    def audio_line(self):
        """'Japanese · Decoding TrueHD 7.1 → PCM 7.1 · 48 kHz → Speakers': the
        track, decoding or bitstream (whose text names the decoding device), the device."""
        short, long = self.audio_status()
        track = self.current_audio_track() if self.loaded else None
        code = str((track or {}).get("lang") or "")
        name = language_name(code) if code and language(code) not in NO_LANGUAGE else ""
        if short.startswith("PCM"):
            long += f" → {self._device_label() or 'default device'}"
        elif short == ENCODE_NAME and not self._device_label():
            long += " · default device"   # a chosen device is already named
        return f"{name} · {long}" if name and track else long

    def _show_frame(self):
        if self._local_closed:
            self._frame_back = False
            return
        super()._show_frame()

    # ------------------------------------------------------------ up next
    def _start_up_next(self):
        if self.up_next_target or not self.autoplay_next or local_queue.scanning(self):
            return
        if not self.local_path and not self.stream_url:
            return
        if self.local_path:         # the queue, folder, then the next season: found off the GUI thread
            path = self.local_path
            self._find_neighbors(lambda found: self._up_next_found(path, found.get(1)))
            return
        self._up_next_found(None, self._neighbor(1))     # a page's playlist

    def _up_next_found(self, path, target):
        if path is not None and (self.local_path != path or self.up_next_target or not self.autoplay_next):
            return                  # another file, or a countdown already, while it was found
        if target is None or self.open_on_its_way():
            return                  # (an open asked meanwhile, on its way: it goes on)
        self._record_soon()
        self.up_next_target = target
        self.up_next_left = self.UP_NEXT_SECONDS
        self.up_next_card.show_for(target.name, self.up_next_left, self.key_text("up_next_now"),
                                   self.key_text("escape"))
        self.up_next_timer.start(self.UP_NEXT_TICK_MS)
        self._up_next_tick()

    def _up_next_tick(self):
        target = self.up_next_target
        if target is None:
            self.up_next_timer.stop()
            return
        if self.up_next_left <= 0:
            self.up_next_timer.stop()
            self.up_next_target = None
            self.up_next_card.withdraw()
            self._open_target(target)
            return
        self.up_next_card.count(self.up_next_left)     # the card on the picture: Play now, Cancel
        self.up_next_left -= 1

    def up_next_active(self):
        return self.up_next_target is not None

    def undo_offered(self):
        """Undo remove has something to put back: the Playlist page offers its last Remove, or the
        home page's notice shows."""
        queue = local_queue.queue_of(self)
        if queue is not None and queue.undo_offered():
            return True
        return self.home_visible() and self.home.undo_offered()

    def undo_remove(self):
        """Undo remove (Ctrl+Z): the Playlist page's last Remove while that page is open (it lies
        over the home page, whose notice waits behind it), else the home page's last removed entry."""
        queue = local_queue.queue_of(self)
        if queue is not None and queue.undo_offered():
            queue.put_back()
        elif self.home_visible():
            self.home.undo_remove()

    def play_up_next(self):
        if self.up_next_target is not None:
            self.up_next_left = 0
            self._up_next_tick()

    def _cancel_up_next(self, quiet=False):
        if self.up_next_target is None:
            return False
        self.up_next_target = None
        self.up_next_timer.stop()
        self.up_next_card.withdraw()
        # A check of the output left due at the end (a seek back cancels Up next after end_reached ran)
        # runs once nothing waits there any more.
        self.display.resume_check()
        if not quiet:
            self.show_text("Autoplay cancelled")
        return True

    def set_autoplay(self, enabled):
        self.autoplay_next = bool(enabled)
        self.settings.setValue("library/autoplay", self.autoplay_next)
        if not enabled:
            self._cancel_up_next(quiet=True)

    # ------------------------------------------------------------ keyboard
    def _shortcuts(self):
        # Escape stays the base window's fixed QShortcut. F11, Ctrl+O and Ctrl+L
        # (QShortcuts there) are registry keys here, so they can be rebound.
        QShortcut(QKeySequence("Escape"), self).activated.connect(self.escape)
        QApplication.instance().installEventFilter(self)

    def key_action(self, key, modifiers):
        """The callable a key runs (local_keys.Keymap), or None. On the home page
        only home actions act, and its list keeps arrows/Enter/Delete."""
        combo = key_id(key, modifiers)
        home = self.home_visible()
        if home and not combo[1] and key in local_keys.HOME_LIST_KEYS:
            return None
        action = self.keymap.lookup(combo, home or self.calibrating())
        if action is None:
            return None
        if action.id == "seek_percent":   # the fixed digit row
            return lambda: self.seek_percent((key - Qt.Key.Key_0) * 10)
        callback = action.callback
        return getattr(self, callback) if isinstance(callback, str) else callback

    def key_text(self, action):
        """The first key of a local_keys action ('Ctrl+O'), '' when unbound."""
        return self.keymap.text(action)

    def key_tip(self, text, action, key=None):
        """'Mute (M)' with the key in effect; just the text when the action has none."""
        key = self.keymap.text(action)
        return f"{text} ({key})" if key else text

    def keys_changed(self):
        """The editor changed a binding: every hint and tooltip follows at once."""
        for button, text, action in ((self.cc, self.CAPTIONS_NAME, "captions"),
                                     (self.info_button, "Playback info", "info")):
            button.setToolTip(self.key_tip(text, action))
            button.setAccessibleName(self.key_tip(text, action))
        self.controls.label_mute()   # Mute or Unmute
        self.controls.state = None   # play/pause, full screen and Theater re-label (Controls.sync)
        self.controls.sync()
        self.up_next_card.set_keys(self.key_text("up_next_now"), self.key_text("escape"))
        self._update_neighbor_buttons()
        self._label_open_button()

    def _label_open_button(self):
        """The home page's open buttons name the keys in effect in their tooltips (once both exist)."""
        if getattr(self, "home", None) is None or getattr(self, "keymap", None) is None:
            return
        self.home.label_buttons({action: self.key_text(action) for action in ("open_file", "open_folder", "open_url")})
        if self.home.tour is not None:
            self.home.tour.keys_changed()

    def shortcuts_dialog(self):
        """The Keyboard shortcuts editor (one per window; tests drive it unshown)."""
        if self.shortcuts is None:
            self.shortcuts = local_keys.ShortcutsDialog(self.keymap, self.settings, self.keys_changed, self)
        return self.shortcuts

    def show_shortcuts(self):
        """Right-click "Keyboard shortcuts…" (video and home page)."""
        dialog = self.shortcuts_dialog()
        dialog.refresh()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def home_menu(self, menu):
        """The home page's context menu: key hints follow the bindings, and the editor."""
        menu.addSeparator()
        menu.addAction("Playback log", self.show_log)
        menu.addAction("Save diagnostics…", self.save_diagnostics)
        menu.addAction("Keyboard shortcuts…", self.show_shortcuts)
        self.help_actions(menu)
        local_keys.hint_menu(menu, self.keymap)

    def help_actions(self, menu):
        """The User guide and About… (video and home page menus; the brand only in About's title)."""
        menu.addSeparator()
        menu.addAction("User guide", self.show_guide)
        menu.addAction("About…", self.show_about)

    def show_guide(self):
        """F1 and right-click "User guide": the guide shipped with this copy."""
        about.show_guide(self)

    def show_about(self):
        about.show_about(self, "Lux Acris")

    def key_hint(self, text, action):
        """A submenu entry's text with the key in effect after a tab (hint_menu names only the
        top-level entries)."""
        key = self.key_text(action)
        return f"{text}\t{key}" if key else text

    def hint_blocks(self, sub):
        """The Settings submenu's blocks name their keys (Ctrl+1 … Ctrl+6)."""
        for entry, (page, name, _) in zip(sub.actions(), self.settings_menu.blocks()):
            entry.setText(self.key_hint(name, f"menu_{page}"))
        return sub

    def add_on_top(self, menu):
        entry = menu.addAction(self.key_hint("Always on top", "on_top"), self.toggle_on_top)
        entry.setCheckable(True)
        entry.setChecked(self.on_top)
        return entry

    # ------------------------------------------------------------ keys and the window
    def change_speed(self, step):
        """[ and ] step the speed along the inline control's steps (0.25-4×, local_speed.STEPS);
        Backspace sets 1×. The speed box stays the one model (design 11.24)."""
        value = self.speed.value()
        speed = 1.0 if not step else local_speed.step_up(value) if step > 0 else local_speed.step_down(value)
        self.speed.setValue(speed)
        self.show_text(f"Speed {local_speed.text(self.speed.value())}×", 1000)

    def toggle_block(self, page):
        """Ctrl+1 … Ctrl+6: open a block's menu, or close it when that block is open."""
        menu = self.settings_menu
        if page not in {block for block, _, _ in menu.blocks()}:
            return
        if menu.isVisible() and menu.block_of(menu.page) == page:
            menu.hide()
        else:
            menu.open_block(page)

    def toggle_on_top(self):
        self.set_on_top(not self.on_top)

    def set_on_top(self, on):
        """Always on top (Shift+T, the right-click menus), remembered for the next start."""
        on = bool(on)
        if not win_window.set_topmost(int(self.winId()), on) and on:
            self.show_text("Always on top is not available: Windows refused it", 3000)
            return
        self.on_top = on
        self.settings.setValue("window/on_top", on)
        self.show_text("Always on top" if on else "Always on top: off", 1500)

    # Window size presets: of the video's own size (one video pixel per screen pixel), or as large
    # as the screen allows; never full screen, never larger than the screen's work area.
    WINDOW_SIZES = ((0.5, "50 %", "size_50"), (1.0, "100 %", "size_100"), (2.0, "200 %", "size_200"),
                    (None, "Fit the screen", "size_fit"))

    def _video_size(self):
        """The shown picture's size in device pixels (mpv's dw × dh), or None without a video."""
        params = self.video_params or {}
        width, height = params.get("dw"), params.get("dh")
        if not self.loaded or not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
            return None
        return width, height

    def size_window(self, scale):
        """Resize the window so the picture is ``scale`` × the video (None: as large as the screen's
        work area allows), with the video's shape. Full screen and maximized windows become normal
        first. The window keeps its centre, and a window on the screen stays inside its work area."""
        video = self._video_size()
        if video is None:
            self.show_text("Window size: open a video first")
            return
        if self.isFullScreen():
            self.exit_fullscreen()
        if self.isMaximized():
            self.showNormal()
        screen = self.screen()
        available = screen.availableGeometry()
        frame = self.frameGeometry()
        around = (self.width() - self.video.width(), self.height() - self.video.height())   # inside the window
        border = (frame.width() - self.width(), frame.height() - self.height())             # title bar and edges
        ratio = self.devicePixelRatioF() or 1.0
        picture = (video[0] / ratio, video[1] / ratio)
        room = (available.width() - around[0] - border[0], available.height() - around[1] - border[1])
        fits = min(room[0] / picture[0], room[1] / picture[1])
        # The window's own minimum (the control bar's buttons) sets the smallest picture.
        least = max((self.minimumWidth() - around[0]) / picture[0], (self.minimumHeight() - around[1]) / picture[1], 0)
        shown = fits if scale is None else max(least, min(scale, fits))
        width, height = round(picture[0] * shown) + around[0], round(picture[1] * shown) + around[1]
        on_screen = available.intersects(frame)
        centre = frame.center()
        self.resize(width, height)
        frame = self.frameGeometry()
        frame.moveCenter(centre)
        if on_screen:
            frame.moveLeft(max(available.left(), min(frame.left(), available.right() - frame.width() + 1)))
            frame.moveTop(max(available.top(), min(frame.top(), available.bottom() - frame.height() + 1)))
        self.move(frame.topLeft())
        percent = round(shown * 100)
        if scale is None:
            text = f"Window size: fits the screen ({percent} %)"
        elif shown < scale - 0.005:
            text = f"Window size {percent} % ({round(scale * 100)} % is larger than the screen)"
        elif shown > scale + 0.005:
            text = f"Window size {percent} % (the window is not made smaller than this)"
        else:
            text = f"Window size {percent} %"
        self.show_text(text, 1500)

    # ------------------------------------------------------------ Save diagnostics…
    def diagnostics_path(self):
        """Where right-click "Save diagnostics…" writes its file ('' when cancelled)."""
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        path, _ = QFileDialog.getSaveFileName(self, "Save diagnostics", str(Path(folder) / diagnostics.default_name()),
                                              "Text files (*.txt)")
        return path

    def save_diagnostics(self):
        """Right-click "Save diagnostics…" (video and home page): a text file to attach to a problem
        report, with what the I overlay shows, the decoder, dropped frames, the GPU passes and their
        times, the display, the settings and mpv's recent warnings; no file or folder names
        (diagnostics.INCLUDED says what is in it)."""
        if self._diagnostics is not None:
            self.show_text("Already saving diagnostics…")
            return
        path = self.diagnostics_path()
        if not path:
            return
        self.show_text("Saving diagnostics…")

        def done(text):
            self._diagnostics = None
            try:
                Path(path).write_text(text, encoding="utf-8")
            except OSError as error:
                self.show_text(f"Diagnostics not saved: {error.strerror or error}")
                return
            self.show_text(f"Diagnostics saved · {Path(path).name}")
        self._diagnostics = diagnostics.PlayerDiagnostics(self, done)

    def toggle_pause(self):
        # Space/K, the play button, a click on the video, media play/pause.
        if not self.loaded:
            return
        if not self.paused or self.unpause_waiting:
            # Playing, or pressed again while a feature still prepares the
            # unpause (it looks paused): both mean pause.
            self.request_pause()
        elif not self._unpause_deferred():
            super().toggle_pause()

    def _set_pause(self, paused):
        # MediaPlay / MediaPause (keyboard, media session): not toggles, so a
        # second Play while an unpause is prepared keeps waiting for it.
        if not self.loaded:
            return
        if paused:
            self.request_pause()
        elif not self.unpause_waiting and not (self.paused and self._unpause_deferred()):
            self.backend.set("pause", False)

    def request_pause(self):
        """Every pause path: features first drop what they planned
        (Feature.before_pause, e.g. a deferred unpause), then mpv pauses."""
        if not self.loaded:
            return
        self.unpause_waiting = False
        for feature in self.features:
            feature.before_pause()
        self.backend.set("pause", True)

    def unpause(self):
        """Unpause without asking the features (one finishing a deferred unpause)."""
        self.unpause_waiting = False
        if self.loaded:
            self.backend.set("pause", False)

    def _unpause_deferred(self):
        """True when a feature takes this unpause over (Feature.before_unpause);
        until it calls unpause() (or a pause or another file), the window waits."""
        self.unpause_waiting = any(feature.before_unpause() for feature in self.features)
        return self.unpause_waiting

    def escape(self):
        """Esc continues the preparation for this GPU in the background, cancels the Up-next
        countdown, then leaves fullscreen."""
        if self.video_covered:
            self.skip_preparation()
            return
        if self._cancel_up_next():
            return
        self.exit_fullscreen()

    # ------------------------------------------------------------ preparing for this GPU (design 11.22)
    PREPARE_WAIT_S = 30.0       # the renderer and its GPU must be known by then, or nothing is prepared
    CALIBRATION_IDLE_S = 8.0    # a calibration clip whose chain runs neither Double nor Restore ends then

    def enable_preparation(self, screen=True):
        """Prepare this GPU (prepare_screen, design 11.22) once mpv names its renderer: on screen at the
        first launch and after a new GPU, driver, mpv build or renderer (on Direct3D 11, shader compiler);
        in the background when a
        video is opened at launch (`screen` False) or meanwhile, and for what an earlier preparation
        left. Needs the warm-up (enable_rca_warmup)."""
        if self.rca_warmup is None or self.prepare_overlay is not None:
            return
        self._prepare_screen = bool(screen)
        self.warm_host = prepare_screen.WarmHost(self.stack)
        self.prepare_overlay = prepare_screen.PrepareOverlay(self.stack)
        self.prepare_overlay.skipRequested.connect(self.skip_preparation)
        self.prepare_overlay.openRequested.connect(self.open_file)
        self.stack.currentChanged.connect(self._pages_changed)
        if not self._prepare_connected:
            self._prepare_planned.connect(self._prepare_start)
            self._prepare_connected = True
        self._prepare_record = gpu_prepare.Record(self.rca_warmup.cache)
        # One preparation per shader cache: a second window (--new-window) leaves it to the first
        self._prepare_lock = self._prepare_lock or gpu_prepare.Lock(self.rca_warmup.cache)
        if not self._prepare_lock.acquire():
            self._prepare_screen = False
        elif self._prepare_screen and not self._prepare_record.data:
            # No record of an earlier preparation: the first launch (or a cleared cache), on screen at once
            self._show_overlay()
            self.prepare_overlay.step.setText('Starting…')
        self._prepare_since = time.monotonic()
        self._prepare_timer = QTimer(self)
        self._prepare_timer.setInterval(250)
        self._prepare_timer.timeout.connect(self._prepare_decide)
        self._prepare_timer.start()

    @property
    def video_covered(self):
        """The preparation screen covers the pages (the console stays hidden: player_ui.Controls)."""
        return self.prepare_overlay is not None and not self.prepare_overlay.isHidden()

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
        screen = self.screen() or QApplication.primaryScreen()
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
            mpv_build.carries(getattr(self.backend, "mpv_path", None), SHARPEN_CONVERTED_PATCH)
            and self.display_setup().output_range != "limited", plain)

    def _prepare_decide(self):
        """Once the renderer is known: what did not compile at an earlier preparation stays off, then the
        matrix cores are checked where that is due (_matrix_check_begin), then the plan (_prepare_plan)."""
        fingerprint, unsupported = self._prepare_fingerprint()
        if fingerprint is None:
            if unsupported or time.monotonic() - self._prepare_since > self.PREPARE_WAIT_S or self.backend.failed:
                self._prepare_timer.stop()
                self._hide_overlay()
                self.backend.note(f"Player: preparing for this GPU: {unsupported or 'the renderer or its GPU is not known'}; "
                                  "nothing is prepared this session")
            elif not self._prepare_timer.isActive():
                self._prepare_timer.start()     # asked again after the matrix cores' check (_matrix_check_done)
            return
        self._prepare_timer.stop()
        record = self._prepare_record
        # What did not compile for this fingerprint stays off, however its preparation ended
        if not gpu_prepare.changed(record.data.get("fingerprint"), fingerprint):
            for signature, why in record.failed.items():
                self._prepared_failed.setdefault(signature, why or "its shader")
        if not self._prepare_lock.acquire():
            self._hide_overlay()
            self.backend.note("Player: preparing for this GPU: another player window prepares it")
            return
        if self._matrix_check_begin(fingerprint):
            return              # _matrix_check_done goes on with the plan
        self._prepare_plan(fingerprint)

    def _matrix_check_begin(self, fingerprint):
        """Before the plan, once per GPU, driver and build (luxacris.matrix_check): the matrix cores' picture and
        time against the plain passes', on Vulkan, for a GPU that has them on by its name. Only while no video
        is open or being opened: one opened at launch leaves the check to a later launch, and one opened
        meanwhile ends it (_preparation_yield). True while the check runs: _matrix_check_done asks again,
        and the plan is made for the renderer as it is then."""
        if self._matrix_checking:
            return True
        if fingerprint["api"] != "vulkan" or self._matrix_checking is not None:
            return False
        device = matrix_cores.device()
        # Until a check has told, what is kept decides: also a verdict another player kept since this one
        # started. Read once, for what is known and for whether a check is due (a file that cannot be read now
        # changes neither)
        was = self._matrix_cores_used(device)
        store = self._matrix_store()
        store.recall()
        if self.loaded and was != self._matrix_cores_used(device):
            self.apply_picture()        # a video opened at launch: its picture with the passes that run now
        if not store.due(device) or not self.preparation_may_run() or self.opening() is not None:
            return False
        self._matrix_checking = device, store.build     # the build the check begins with: its verdict's
        self._matrix_runner = matrix_check.Runner(self, getattr(self.backend, "mpv_path", None), device=device)
        self._matrix_runner.finished.connect(self._matrix_check_done)
        if (self._prepare_screen and not self.video_covered
                and self._prepare_record.reason(fingerprint, gpu_prepare.cache_objects(self.rca_warmup.cache))):
            self._show_overlay()        # the screen this preparation shows (a new GPU or driver): now, not after the check
        if self.video_covered:
            self.prepare_overlay.step.setText("Checking this GPU's matrix cores…")
        self.backend.note("Player: matrix cores: checking their picture and time against the plain passes'")
        self._matrix_runner.start()
        return True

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
        checking, self._matrix_checking = self._matrix_checking, False      # once a session
        self._matrix_runner = None
        if self._local_closed or not checking:
            return
        device, build = checking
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
                items = []
            try:
                self._prepare_planned.emit(fingerprint, reason, items)
            except RuntimeError:
                pass            # the window is gone
        if self.SHADER_WORKER:
            try:
                self._shader_worker().submit(plan)
            except RuntimeError:        # the player is closing
                pass
            return
        plan()

    def _prepare_start(self, fingerprint, reason, items):
        if self._local_closed or self.preparation is not None:
            return
        record = self._prepare_record
        for item in items:
            self.rca_warmup.named(item.job[0], item.name)
        items = [item for item in items if item.key not in record.done]
        if not items:
            self._hide_overlay()
            if reason:      # an interrupted preparation that had done everything: no screen next time
                record.finish(gpu_prepare.DONE, objects=gpu_prepare.cache_objects(self.rca_warmup.cache))
            self._prepare_lock.release()
            return
        busy = bool(self.local_path or self.stream_url or self.loading or self.loaded)
        screen = bool(reason) and self._prepare_screen and not busy
        api = fingerprint["api"]
        self.preparation = prepare_screen.Preparation(
            self, items, prepare_screen.CALIBRATIONS if screen else (), record, host=self.warm_host,
            lanes=prepare_screen.lanes(api))
        self.preparation.changed.connect(self._preparation_changed)
        self.preparation.screen_ended.connect(self._preparation_screen_ended)
        self.preparation.finished.connect(self._preparation_finished)
        on_screen = sum(item.screen for item in items) if screen else 0
        why = gpu_prepare.REASONS.get(reason, "what an earlier preparation left")
        self.backend.note(f"Player: preparing for this GPU ({why}): {len(items)} items, {on_screen} on screen")
        if screen:
            self._show_overlay()
        else:
            self._hide_overlay()
        self.preparation.start(screen=screen)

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

    def _pages_changed(self, _index):
        # the video surface is a native window shown above its siblings: the screen stays on top,
        # the warm-up host beneath
        if self.prepare_overlay is not None and not self.prepare_overlay.isHidden():
            self.prepare_overlay.cover()
        if self.warm_host is not None:
            self.warm_host.lower()
        if self.preparation is not None and self.home_visible():
            self.preparation.resume()

    def _preparation_changed(self):
        if self.prepare_overlay is not None and self.preparation is not None and self.preparation.active:
            self.prepare_overlay.show_progress(self.preparation)

    def _preparation_screen_ended(self, state):
        self._hide_overlay()
        done = self.preparation
        if done is not None:
            failures = done.progress.failures
            self.backend.note(f"Player: preparing for this GPU: {'done' if state == gpu_prepare.DONE else 'continues in the background'}"
                              f" ({done.progress.done} of {len(done.progress.items)} on screen"
                              f"{', ' + str(len(failures)) + ' failed' if failures else ''}; "
                              f"{len(done.measured)} measured)")

    def _preparation_finished(self):
        self.backend.note("Player: preparing for this GPU: everything is prepared")
        if self._prepare_lock is not None:
            self._prepare_lock.release()

    def skip_preparation(self):
        """Continue in the background (the screen's button, Esc, a video opened): nothing stops."""
        if self.preparation is not None and self.preparation.active:
            self.preparation.skip()
        elif self.preparation is None and self.prepare_overlay is not None:
            # Not decided yet (the renderer is still starting, or the plan is being named): decided
            # then, in the background
            self._prepare_screen = False
            self._hide_overlay()

    def _preparation_yield(self):
        """A video opens: the screen goes (what it prepares goes on in the background) and the
        background lane steps aside while the video plays."""
        self.skip_preparation()      # a calibration clip playing ends first (Preparation.skip)
        if self._matrix_runner is not None:
            self._matrix_runner.cancel()    # the matrix cores' check never shares the GPU with a video
        if self.preparation is not None:
            self.preparation.pause()

    def preparation_may_run(self):
        """The background lane runs only while no video is open (home page)."""
        return not (self.local_path or self.stream_url or self.loading or self.loaded or self._calibration)

    # ------------------------------------------------------------ Fit to this GPU's calibration
    def can_calibrate(self):
        missing = [c.path.name for c in prepare_screen.CALIBRATIONS if not c.path.is_file()]
        if missing:
            # an install without them: Fit to this GPU measures the first real files instead
            self.backend.note(f"Player: Fit to this GPU: the calibration clips are missing ({', '.join(missing)}); "
                              "the first videos played are measured instead")
            return False
        return (self.backend.connected and not self.backend.failed and not self.restart_pending
                and not (self.local_path or self.stream_url or self.loading or self.loaded))

    def calibrating(self):
        """A calibration clip is open: the preparation's own video beneath its screen, not the viewer's.
        Turn on Windows HDR for HDR video and Match the display to the video are not applied to it."""
        return self._calibration is not None

    def calibrate(self, calibration, done):
        """Play a calibration clip beneath the screen, at the full screen's size (the size films
        are watched at), until Fit to this GPU has its whole chain's cost (with steps taken, also the
        stepped chain's; design 11.20) or finds nothing to measure; then done(ok). No history,
        resume or title."""
        self._calibration = (calibration, done, time.monotonic())
        self._calibration_ending = False
        # how the clip's time went (_calibration_poll): the reason Fit to this GPU took no reading, or measurable
        self._calibration_spent, self._calibration_polled = {}, time.monotonic()
        self.local_path = self.stream_url = ""
        self._resume_entry, self._resume_toast = None, 0
        self.url.setText(str(calibration.path))
        self._show_video()
        self._full_screen_surface(True)
        if self.prepare_overlay is not None:
            self.prepare_overlay.cover()
        self.open_source()
        self._calibration_timer.start()

    def _full_screen_surface(self, full):
        """The video surface's native window at the full screen's device size (calibration), or back
        at its own: Fit to this GPU's key holds the shown size."""
        screen = self.screen() or QApplication.primaryScreen()
        if full and screen is not None:
            ratio = screen.devicePixelRatio()
            shader_warmup.device_size(self.video, round(screen.size().width() * ratio),
                                       round(screen.size().height() * ratio))
        else:
            ratio = self.video.devicePixelRatio()
            shader_warmup.device_size(self.video, round(self.video.width() * ratio), round(self.video.height() * ratio))

    def _calibration_poll(self):
        if self._calibration is None:
            self._calibration_timer.stop()
            return
        _, _, began = self._calibration
        self._calibration_count()
        if not self.loaded:
            return
        stepped, cache = self._tier_step_key, quality_tiers.cache()
        # with steps in effect, also the chain as it runs with them (its own entry: design 11.20, "Stepped
        # chains"), so the first film goes straight to where they led; only while that chain can be measured
        # (nothing waits for its preparation: Double Stream's programs may not be among the screen's), and the
        # screen's CALIBRATION_S bounds the wait
        waits = bool(self.preparing() or getattr(self.rca_warmup, "busy", False)
                     or getattr(self.preparation, "busy", False) or self.doubler_off == "shader being written")
        # and, while the step up is undecided (FitMixin._tier_up_open: the chain's readings may still try it, it
        # is in effect or its shader is being written, and the chain with Double Max has no entry of its own),
        # until it is decided, so the first film usually starts with the doubler it keeps; not while something is
        # prepared (no reading is taken then, and that wait is not the clip's)
        up = not waits and self._tier_up_open()
        if self.calibration_measured() and not up and (not self.tier_steps or stepped is None or waits
                                            or cache.get(stepped, quality_tiers.STEPPED_S,
                                                         renders=self._tier_renders()) is not None):
            self.end_calibration(True)
        elif (time.monotonic() - began > self.CALIBRATION_IDLE_S and not self.preparing()
              and not self._tier_tracked()):
            self.end_calibration(False)      # this chain runs no stage Fit to this GPU can step

    def _calibration_count(self):
        """The time since the last count, to what kept Fit to this GPU from reading the chain's cost (_tier_held),
        what kept a reading from counting (_calibration_unknown), "the clip loading", or "measurable"
        (end_calibration says them)."""
        now = time.monotonic()
        spent = ((self._tier_held() or self._calibration_unknown()) if self.loaded else "the clip loading") or "measurable"
        self._calibration_spent[spent] = self._calibration_spent.get(spent, 0.0) + now - self._calibration_polled
        self._calibration_polled = now

    def _calibration_unknown(self):
        """What keeps a reading from counting while nothing holds Fit to this GPU: under display sync the frames'
        or the display's rate not known (FitMixin._output_renders_unknown: no cached cost counts then), or whether
        mpv renders the output stages again not known yet (_redraw_unknown: no reading is taken); '' otherwise."""
        if self._output_renders_unknown():
            return "the frame rate or the display's rate not known"
        if self._redraw_unknown():
            return "the repeated renders not known yet"
        return ""

    def calibration_measured(self):
        """The calibration clip's whole chain is in Fit to this GPU's cache (its first measurement is done), at
        the output stages' renders a new frame pays now (FitMixin._tier_renders)."""
        key = self._tier_key
        return key is not None and quality_tiers.cache().get(key, renders=self._tier_renders()) is not None

    def end_calibration(self, ok):
        """Stop the calibration clip and go back to the home page (the screen still covers it)."""
        if self._calibration is None or self._calibration_ending:
            return
        self._calibration_ending = True
        self._calibration_timer.stop()
        self._calibration_count()      # the last stretch too (the screen's 45 s limit, a video opened)
        calibration, done, _ = self._calibration
        # what became of the clip's readings, most first (closing the file forgets them; a new mpv during the clip
        # starts them again with its file, so they are the readings since then)
        readings = sorted(getattr(self, "_tier_outcomes", {}).items(), key=lambda item: -item[1])
        self.close_file()
        self._full_screen_surface(False)
        self.url.setText("")
        self._calibration = None
        self._calibration_ending = False
        # e.g. "nothing measured (the warm-up rendering 40.1 s, measurable 4.4 s)": the clip's time, longest first
        spent = ", ".join(f"{what} {seconds:.1f} s" for what, seconds
                          in sorted(self._calibration_spent.items(), key=lambda item: -item[1]))
        # and the readings Fit to this GPU took meanwhile, e.g. "readings: 40 while a shader held the render, 2 over
        # the frame budget"
        said = "; ".join((spent, "readings: " + ", ".join(f"{n} {what}" for what, n in readings)
                          if readings else "no readings"))
        self.backend.note(f"Player: Fit to this GPU · {calibration.step}: "
                          f"{'measured' if ok else 'nothing measured'} ({said})")
        done(ok)

    # ------------------------------------------------------------ mpv events
    def _gpu_context_changed(self, context):
        if context:
            self._renderer_awaited = False      # this mpv's own word (the preparation waits for it: _prepare_fingerprint)
        super()._gpu_context_changed(context)

    def _ready(self):
        pending, self.initial_source = self.initial_source, ""
        # open_path's start and title and its open, if it stored this path; else another caller's source (an
        # address after its manifest read, a Quality reload: the newest open asked's)
        held, self._pending_open = self._pending_open, None
        start, title, record = held[1:] if held and held[0] == pending else (None, None, self.asked_open)
        resuming = self._resume is not None     # mpv was restarted (_restart_mpv): it says so
        # A restarted mpv has connected and not yet named its renderer: the one known is the old mpv's
        self._renderer_awaited = bool(self.restart_pending)
        asked, self._entry_asked = self._entry_asked, None
        if asked is not None:       # an entry of a page asked of the old mpv: the new one does not start it
            self._fail(asked[0], self.renderer_notice[1] if self.renderer_notice else '')
        super()._ready()
        if not resuming:
            self.status.setText("Ready · open a video file")
        if not pending or self.open_on_its_way():
            return      # an open asked after the held one, still on its way, takes the window
        self.asked_open = record    # every open asked after it failed: the window's open is the held one again
        if stream_url(pending):
            self.open_stream(pending, record=record)    # Open URL… while mpv was starting or restarting
        else:
            self.open_path(pending, start=start, title=title, subtitles=self._pending_subtitles, record=record)

    def _restart_failed(self, message):
        """The renderer stopped for good (backend.error): the opens it held fail with its message, unless they
        ended before (_fail): the open held for it and the newest open asked (the video it plays or was to open
        again, an entry of a page asked of it, an open still on its way, which cannot play either); nothing
        opens."""
        super()._restart_failed(message)
        held = self._pending_open
        self.initial_source, self._pending_open, self._entry_asked = '', None, None
        for record in (held[3] if held else None, self.asked_open):
            self._fail(record, message)

    def _event(self, message):
        if message.get("request_id") in self._requests:
            super()._event(message)     # a query() reply: the base hands it to its callback
            return
        event = message.get("event")
        if self._entry_asked is not None:
            # A page's entry asked is no longer on its way once mpv starts or ends it (a file mpv starts for an
            # earlier command is not it, whenever it comes), or refuses it (its open failed: command_error said why)
            record, entry, request = self._entry_asked
            if message.get("request_id") == request and message.get("error", "success") != "success":
                self._entry_asked = None
                self._fail(record)
            elif message.get("playlist_entry_id") == entry and event in ("start-file", "end-file"):
                self._entry_asked = None
        opened = self.opened or self._calibration is not None     # a calibration clip has no path of its own
        if event == "file-loaded" and not opened:
            return  # closed (Ctrl+W) while it was still opening
        if (event == "property-change" and not opened
                and message.get("name") in ("track-list", "aid", "sid", "video-params")):
            # a late reply for a closed file must not repopulate the tracks, nor bring its picture back
            # (video-params: the size, the kind and every status Post-processing says for a video)
            return
        ended = event == "end-file" and message.get("reason") == "error" and self._calibration is None
        failed = self.local_path if ended else ''
        streams = local_addresses.streams_of(self)
        if (event == "end-file" and message.get("reason") == "error" and self.stream_url
                and streams is not None and streams.entry_goes_on(message)):
            # An entry of a page's playlist failed and the next in play order opens (design 11.31): the
            # window stays on the video; local_ytdlp says why it failed.
            super()._event({**message, "reason": "entry-error"})
            for feature in self.features:
                feature.event(message)
            streams.open_after_failure(message)
            return
        if event == "start-file":
            self._await_track_decoder = self._output_pending = False
            self._audio_switches += 1      # ignore output replies requested for the previous file
            self._audio_switch_until = 0.0
            self._clock_output_current = False
            self._clock_keep_bitstream = False
            self.audio_state.pop("audio-params", None)
            if not self.audio_state.get("current-ao"):
                self.audio_state.pop("current-ao", None)  # absence must be confirmed for this file
            self._start_clock_wait()
        super()._event(message)
        if event == "start-file":
            self._frame_back = False
            self.unpause_waiting = False  # a new file drops any deferred unpause
        elif event == "file-loaded":
            self._file_loaded()
        elif event in ("seek", "playback-restart") and self.loaded and self.current_audio_track():
            if not self._clock_has_output():
                self.refresh_audio_state()
        elif event == "end-file" and message.get("reason") == "error" and self._calibration is not None:
            self.end_calibration(False)
        elif ended and self.stream_url and streams is not None:
            streams.end_after_failure(message)      # mpv does not open the page's next entry itself
        elif event == "property-change":
            self._property(message.get("name"), message.get("data"))
        for feature in self.features:
            feature.event(message)
        if ended:
            self._video_failed()        # once the features said why
        if failed and not self.error_banner.isHidden():
            self._offer_remove(failed)

    # ------------------------------------------------------------ a file that failed to open
    def _offer_remove(self, path):
        """The error banner's Remove, where the file that failed is listed: its stored entry (named
        Continue watching where the home page lists it, else the viewing history: a gone, finished
        or older file) and the playlist."""
        places = self._listed_in(path)
        if places:
            self.error_banner.offer_remove(lambda: self.remove_entry(path),
                                           f"Remove {media_name(path)} from {' and '.join(places)}")

    def _listed_in(self, path):
        places = []
        if self.library is not None and self.library.knows(path):
            shown = local_queue.key(path) in {local_queue.key(member) for members in self.home.members.values()
                                               for member in members}
            places.append("Continue watching" if shown else "the viewing history")
        queue = local_queue.queue_of(self)
        if queue is not None and queue.queue.index(path) is not None:
            places.append("the playlist")
        return places

    def remove_entry(self, path):
        """Take `path` out of Continue watching (its position and track choices are forgotten, as
        the home page's Remove from list does) and out of the playlist."""
        places = self._listed_in(path)
        if self.library is not None:
            self.library.forget(path)
        queue = local_queue.queue_of(self)
        if queue is not None and queue.queue.index(path) is not None:
            queue.remove(path)
        if self.home_visible():
            self.home.refresh()
        self.show_text(removed_text(osd_literal(media_name(path)), places, self._listed_in(path)))

    def refocus_content(self):
        if self.home_visible():
            self.home.focus_list()
        else:
            super().refocus_content()

    def _file_loaded(self):
        self.media_tracks = self._unlisted_tracks
        if self._select_external:
            path, self._select_external = self._select_external, None
            if path not in self.external_subtitles:
                self.external_subtitles.append(path)
            self.backend.command("sub-add", path, "select")
        pending, self._pending_subtitles = self._pending_subtitles, []
        for path in pending:
            self.add_subtitle(path)
        # What features say about this video (local_film: its own picture choices) joins the resume message.
        notes = " · ".join(note for note in (feature.opening_note() for feature in self.features) if note)
        if self._resume_toast:
            key = self.key_text("start_over")
            self.show_text(f"Resumed at {clock_text(self._resume_toast)}" + (f" · {key}: start over" if key else "")
                           + (f" · {notes}" if notes else ""), 4000)
            self._resume_toast = 0
        elif notes:
            self.show_text(notes, 4000)
        self._resume_entry = None
        self._apply_subtitle_mode()
        self.save_timer.start()
        # loadfile carried the delay as a per-file option, which mpv applies at
        # the start of the file: a change made while it was opening was undone.
        extras = self.audio_extras
        if extras is not None and extras.loaded_delay not in (None, local_audio_extras._seconds(self.audio_delay())):
            self.backend.set("audio-delay", self.audio_delay())
        self._update_audio_status()
        self.refresh_audio_state()
        if self.stream_url:
            url, entry = self.stream_url, self.backend.current_entry    # this play's address and mpv's entry
            self.query("track-list", lambda tracks: self._stream_playable(url, entry, tracks))
        for feature in self.features:
            feature.file_loaded()

    def _stream_playable(self, url, entry, tracks):
        """An address that loads without a video or audio track (an encrypted stream yt-dlp did
        not flag, e.g. a DRM-protected player page) would show nothing: mpv stops it, the window
        says why, and the video failed (_video_failed: home, design 11.15). The reply is the
        play's that asked it: the same address and the same entry of mpv's (mpv may have gone
        on to another entry of a page's playlist meanwhile)."""
        if tracks is None or self.stream_url != url or self.backend.current_entry != entry:
            return      # closed, or another play since, or the query failed (then nothing is known)
        if any(track.get("type") in ("video", "audio") for track in tracks):
            return
        self.backend.command("stop")
        self.loaded = self.loading = False
        self._update_awake()
        self._error("Nothing to play at this address: it has no video or audio that can be decoded. "
                    "Video protected by DRM cannot play here.")
        self.forget_resume()        # a new renderer would open it again
        self._video_failed()

    def _property(self, name, data):
        if name in self.AUDIO_STATE:
            self.audio_state[name] = data
            if name == "audio-out-params":
                self._clock_output_reported(data)
            if name in ("audio-params", "current-ao"):
                self._audio_source_reported(name, data)
            if name == "current-ao":
                self._drops_restart()       # another sound output: mpv resyncs (ao-reload's seek restarts too)
            if name == "aid":
                if isinstance(data, int) and not isinstance(data, bool):
                    if data != self.intended_aid and self.audio_extras is not None:
                        self.audio_extras.end_release_clock()
                    self.intended_aid = data
                self._drops_restart()       # another audio track: mpv resyncs it without a seek
            if name in ("audio-device-list", "current-ao", "audio-out-params"):
                self.settings_menu.audio_changed()
            self._update_audio_status()
        elif name == "chapter-list":
            self.chapter_list = data if isinstance(data, list) else []
            self._update_chapters()
        elif name == "duration":
            self._update_chapters()
        elif name == "chapter":
            self.chapter_index = data if isinstance(data, int) and not isinstance(data, bool) else None
            if self._announce_chapter:
                self._announce_chapter = False
                text = self._chapter_text()
                if text:
                    self.show_text(text)
        elif name == "pause" and not data:
            self.unpause_waiting = False  # playing: nothing is waiting any more
        elif name == "pause" and data and self.loaded:
            self._record_soon()
        elif name == "eof-reached":
            if data and self.loaded:
                self._record_soon()
                self._start_up_next()
            elif not data:
                self._cancel_up_next(quiet=True)
        elif name == "file-format":
            self.file_format = data if isinstance(data, str) else ''
        elif name == "media-title" and data and self.stream_url:
            # A stream is named by its title once mpv (or yt-dlp) knows it.
            self.stream_title = data
            self.setWindowTitle(f"{stream_name(self.stream_url, data)} · {BRAND}")
        elif name == "sid":
            if isinstance(data, int) and not isinstance(data, bool):
                self.last_sid = data
            self.settings_menu.refresh_status()     # the subtitle mode's outcome
        for feature in self.features:
            feature.property(name, data)
        if name in ('edition-list', 'current-edition'):
            self._edition_named()

    # ------------------------------------------------------------ window
    def context_actions(self, menu):
        menu.addAction("Open file…\tCtrl+O", self.open_file)
        menu.addAction("Open folder…", self.open_folder)
        menu.addAction("Open URL…", self.open_url)
        close = menu.addAction("Close file\tCtrl+W", self.close_file)
        close.setEnabled(bool(self.opened))
        menu.addSeparator()
        self.hint_blocks(self.settings_menu.add_settings_menu(menu))
        sizes = menu.addMenu("Window size")
        for scale, name, action in self.WINDOW_SIZES:
            sizes.addAction(self.key_hint(name, action), lambda scale=scale: self.size_window(scale))
        sizes.setEnabled(self._video_size() is not None)
        self.add_on_top(menu)
        info = menu.addAction("Playback info\tI", self.toggle_info)
        info.setCheckable(True)
        info.setChecked(self.info_visible)
        menu.addAction("Playback log", self.show_log)
        menu.addAction("Save diagnostics…", self.save_diagnostics)
        menu.addAction("Keyboard shortcuts…", self.show_shortcuts)
        for feature in self.features:
            feature.context_actions(menu)
        self.help_actions(menu)
        local_keys.hint_menu(menu, self.keymap)   # entries named like an action show its key in effect

    def dropEvent(self, event):
        mime = event.mimeData()
        paths = [url.toLocalFile() for url in mime.urls() if url.isLocalFile()]
        if not paths:
            # A link dragged from a browser (its address bar or a video link) plays as a stream.
            # toEncoded: toString() decodes percent-escapes (%20 becomes a space, which no address has).
            links = (stream_url(bytes(url.toEncoded()).decode('ascii', 'replace')) for url in mime.urls())
            link = next((link for link in links if link), None)
            link = link or (stream_url(mime.text()) if mime.hasText() else None)
            if link:
                self.open_stream(link)
                event.acceptProposedAction()
                return
        if not paths and mime.hasText():
            text = mime.text().strip().strip('"')
            paths = [text] if text and os.path.exists(text) else []
        if not paths:
            event.ignore()
            return
        self.open_paths(paths)
        event.acceptProposedAction()

    def _close_features(self):
        """Feature.close(), once: from closeEvent or aboutToQuit, whichever is first.
        Guarded per feature: one failing must not keep the next from restoring
        the display mode or leaving the shell."""
        if self._features_closed:
            return
        self._features_closed = True
        if self._quit_hooked:
            self._quit_hooked = False
            QApplication.instance().aboutToQuit.disconnect(self._close_features)
        for feature in self.features:
            try:
                feature.close()
            except Exception:
                log.exception("%s.close() failed", type(feature).__name__)

    def closeEvent(self, event):
        first = not self._local_closed
        # Whatever a step raises, the base's teardown (mpv's quit) runs and the preparation's lock goes.
        try:
            if first:
                self._local_closed = True
                self._opener.cancel()       # an open still being looked at is dropped
                self._neighbor_waiting = None   # and a Next still being found
                self._cancel_up_next(quiet=True)
                # Before the features close: the jump list commits what was just watched.
                self._record_current()
            self._close_features()
            if first:
                for timer in (self.save_timer, self.info_timer, self.up_next_timer):
                    timer.stop()
                # Settings were saved by their setters: writing them all now would
                # overwrite what another window changed meanwhile.
                instance = getattr(self, "instance", None)
                if instance is not None:
                    instance.close()
        finally:
            try:
                super().closeEvent(event)
                film = local_film.feature_of(self)
                if first and film is not None:
                    film.save_defaults()        # over what the base wrote: a video's own choices stay its own
            finally:
                if first and self._prepare_lock is not None:
                    self._prepare_lock.release()        # after the preparation stopped (the base's closeEvent)


def set_app_id(app_id=APP_ID):
    """Separate taskbar grouping/pinning from the YouTube player (same executable)."""
    app_identity.set_process_app_id(app_id)


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser(prog=Path(app_ids.LOCAL_EXE).stem, description=LOCAL_PLAYER_NAME)
    parser.add_argument("paths", nargs="*", help="video files or folders")
    parser.add_argument("--new-window", action="store_true", help="do not hand the files to a running player")
    parser.add_argument(OPEN_DIALOG, action="store_true", help="show the file dialog (the jump list's task)")
    # Hidden (docs/dev/control.md): the control channel, and a tour on the player.
    parser.add_argument(local_control.ARGUMENT, action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--tour", metavar="FILE", help=argparse.SUPPRESS)
    parser.add_argument("--tour-results", metavar="FILE", help=argparse.SUPPRESS)
    return parser.parse_args(sys.argv[1:] if argv is None else argv)


def resolve_paths(paths, cwd=None):
    """Absolute paths; a web address (stream_url) stays as it is. The launchers start the
    app in its own folder and pass the caller's folder in LUXACRIS_LAUNCH_CWD, so relative
    paths resolve against that. Only a bare ``~`` or ``~\\`` stands for the user's folder
    (``~film.mkv`` is a file name)."""
    base = cwd or os.environ.get("LUXACRIS_LAUNCH_CWD") or os.getcwd()

    def resolve(text):
        if stream_url(text):
            return text
        if text == "~" or text[:2] in ("~\\", "~/"):
            text = os.path.expanduser(text)
        return os.path.abspath(os.path.join(base, text))
    return [resolve(str(p)) for p in paths]


def hand_off_message(paths, sent_refusal='', served_refusal=''):
    """What a new window says once, as (text, kind), when its launch could not hand its files to
    the open window (`sent_refusal`) or this first window cannot take later ones (`served_refusal`):
    plain words for LocalInstance.refusal, whose own text goes to the Playback log. ('', '') for
    neither."""
    if sent_refusal:
        opened = ('This video opened in a new window' if len(paths) == 1 else
                  'These videos opened in a new window' if paths else 'The player opened a new window')
        if sent_refusal == local_instance.TOO_MANY:
            why = 'there were too many files to pass to the player already open'
        elif sent_refusal.endswith('could not be read'):
            why = 'the connection to the player already open could not be checked'
        else:
            why = 'another program holds the connection to the player already open'
        return f'{opened}: {why}.', 'warning'
    if served_refusal == local_pipes.HELD_BY['own']:
        return 'Videos opened later open in the other window of this player.', 'info'
    if served_refusal.startswith('the pipe could not be made'):
        return "Videos opened later each open a new window: this player's connection could not be made.", 'warning'
    if served_refusal:
        return "Videos opened later each open a new window: another program holds this player's connection.", 'warning'
    return '', ''


def control_refusal(instance):
    """Why this window does not serve --control ('' when it does): its pipe is not this window's (a
    tour's window, or --new-window, beside another window of this player)."""
    if instance.server is not None and instance.server.isListening():
        return ''
    return instance.refusal or 'this window does not serve the pipe'


def main(argv=None):
    args = parse_arguments(argv)
    set_app_id()
    shader_names.install()      # shader names kept across launches (as app.main)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setWindowIcon(app_icon())
    paths = resolve_paths(args.paths)
    instance = LocalInstance()
    # A tour runs on its own window: its card and keys belong to the window it starts.
    if not args.new_window and not args.tour and not instance.claim():
        # Another instance exists (possibly still starting, e.g. several files
        # opened at once): it opens these; retry until it answers. The jump
        # list's "Open a video…" asks it for its file dialog.
        if instance.hand_off(paths + ([OPEN_DIALOG] if args.open_dialog else [])):
            return 0
    handoff_refusal = instance.refusal   # why this launch opens its own window ('' after a timeout)
    from .config import prefetch_mpv
    prefetch_mpv()              # a checkout's mpv build checked while the window is built (config.checkout_mpv)
    # Serve hand-offs before building the window (which takes a moment); what
    # arrives meanwhile is opened once the window exists.
    queued = []
    target = {"window": None}
    def opened(forwarded):
        if target["window"] is None:
            queued.append(forwarded)
        else:
            target["window"].open_forwarded(forwarded)
    instance.opened.connect(opened)
    journal = player_log.get(LocalPlayerWindow.LOG_NAME).info
    not_served = ''
    if handoff_refusal:
        journal(f'Player: hand-off not sent: {handoff_refusal}')
    if not instance.listen() and instance.first:
        # The first window cannot serve: later launches open their own windows.
        not_served = instance.refusal
        journal(f'Player: hand-offs not served: {not_served}')
    # Shown once in the new window, in plain words beside the log line.
    message, kind = hand_off_message(paths, handoff_refusal, not_served)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    from . import component_updates, mpv_updates
    # installed builds only: this session's mpv, then a weekly check; the yt-dlp the player downloaded and
    # its Deno, weekly, as the browser player does (the log says why a check did not finish)
    mpv_updates.start_optional_update(log=journal)
    component_updates.start_optional_update(log=journal)
    window = LocalPlayerWindow()
    release_check.start(window)             # installed builds only: new versions, once a day
    window._quit_on_close = True
    window.instance = instance
    control = local_control.switched_on(args.control)
    why = control_refusal(instance) if control else ''
    if why:
        journal(f'Player: control channel not served: {why}')
        message = ' '.join(part for part in (message, f'The control channel is not served here: {why}.') if part)
        kind = kind or 'warning'
        control = False
    if message:
        window.message_banner.show_message(message, kind)
    # RCA's programs compile in the background; the warm-up waits while the
    # home page hides the picture (it renders beneath it, for its monitor).
    window.enable_rca_warmup()
    # The first launch, and after a new GPU, driver, mpv build or renderer: the preparation screen
    # (prepare_screen); a video opened now is not kept waiting (it is prepared in the background).
    window.enable_preparation(screen=not paths and not args.open_dialog and not args.tour)
    window.open_paths(paths)
    target["window"] = window
    if control:
        instance.control = local_control.Control(window).handle
    # Run from source: a pinned taskbar button starts this checkout's player, not python.
    app_identity.attach(window, APP_ID, local=True)
    window.show()
    # Hand-offs from the other files of a multi-selection were queued while the
    # window was built, or are read once the event loop runs: until then they
    # still join these files' queue.
    queue = local_queue.queue_of(window)
    if queue is not None and paths:
        queue.begin_batch()
    for forwarded in queued:
        window.open_forwarded(forwarded)
    if queue is not None and paths:
        QTimer.singleShot(0, queue.hold_batch)
    if args.open_dialog:
        QTimer.singleShot(0, window.open_file)
    if args.tour:
        from . import local_tour
        window.tour = local_tour.start(window, args.tour, args.tour_results)
    return app.exec()
