# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import argparse
import gc
import os
from ctypes import wintypes
import sys
import time

from PySide6.QtCore import Qt, QTimer, QEvent, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractButton, QAbstractSlider, QApplication, QCheckBox, QComboBox, QDoubleSpinBox,
                               QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QPushButton, QScrollArea, QSlider,
                               QSpinBox, QSplitter, QPlainTextEdit, QVBoxLayout, QWidget)

from . import (app_ids, config, local_hdr, local_refresh, local_speed, local_view, local_volume, subtitle_size,
               subtitle_text, youtube_audio)
from .page_playlist import PagePlaylistFeature, page_playlist_of
from .local_media import SUBTITLE_MODES
from .playback_log import PlaybackLog
from . import (matrix_check, matrix_cores, picture_status, player_log, preset_player,
               quality_tiers, release_check, settings_check, shader_names, signin, user_shader_player)
from .backend import START_VOLUME, MpvBackend
from .brand import PLAYER_NAME, app_icon, mark_label
from .config import (DEBAND_STRENGTHS, DEBANDERS, DEFAULT_DEBANDER, DEFAULT_DENOISER, DEFAULT_DENOISE_TEMPORAL,
                     DENOISERS, DEFAULT_MOTION_MODE, DEFAULT_DEINTERLACER, DEFAULT_DITHER,
                     DEFAULT_GPU_FIT, DEFAULT_RESTORER, DEFAULT_SHARPENER, DEINTERLACERS, DITHERS, GPU_FIT,
                     LOG_LEVEL_PATCH, MOTION_CHOICES, MOTION_LEVELS, MOTION_MODE_SETTING, MOTION_MODES, PREMIUM, RESTORERS,
                     SHARPENERS, rescale_policy, shown_choice, stored_choice)
from . import win_window
from . import design_tokens as T
from .player_ui import (DENOISE_TEMPORAL_TIP, MENU_KEYS, MenuRow, PICTURE_TIPS, STYLE, ErrorBanner,
                        VolumeSlider, default_context_actions, icon_button, install, time_font)
from .local_features import digit_row, typed_key
from .player_controls import ControlsMixin
from .player_next import NextMixin
from .player_info import InfoMixin
from .player_subtitles import SubtitlesMixin
from .player_source import SourceMixin, YoutubeResume
from .player_picture import PictureMixin
from .player_stages import StagesMixin
from .player_passes import PassesMixin
from .player_motion import MotionMixin
from .player_shaders import ShadersMixin
from .player_prepare import PrepareMixin
from .player_fit import FitMixin
from .player_rate import RateMixin
from .player_display import DisplayMixin
from .player_events import EventsMixin
from .player_failures import FailuresMixin

# Read from app by tests (test_no_silent_fallbacks patches their shader files there)
from . import dither, motion
from .plugin_shaders import SHADER_NAMES
from . import display_mode
from .player_motion import MOTION_WAITING
from .player_stages import PREPARING
from .player_passes import RENDER_PHASE, STAGE_KINDS
from .player_shaders import STREAM_RESTORE_UNWRITTEN
from .player_failures import _variant_named

# Why mpv's own deband threshold and grain do nothing now (the Advanced window), beside each and as its tooltip
# (design 10 R6)
MPV_DEBAND_OFF = picture_status.Reason("Used only with Debanding → mpv built-in: Auto and the Deband shaders turn "
                                       "mpv's deband off.", "needs mpv built-in")


def label(text, kind=None):
    widget = QLabel(text)
    if kind:
        widget.setObjectName(kind)
    return widget


def collect_on_gui_thread():
    """Python's cyclic collector runs on the GUI thread only, from the first player window on. A collection
    frees the Qt objects it finds in the thread it runs in, and the automatic collector runs in whichever
    thread allocates: in a thread of ours it destroyed a window's objects there, holding a Qt lock and waiting
    for the GIL, while the GUI thread held the GIL and waited for that lock, and the player hung. So the
    automatic collector is off for the process, and a timer on the GUI thread makes the collections it would."""
    if not gc.isenabled():
        return
    gc.disable()
    timer = QTimer(QApplication.instance())
    timer.timeout.connect(_collect_due)
    timer.start(100)


def _collect_due():
    """The oldest generation over its threshold, as the automatic collector picks it (without its rule that
    the oldest waits until a quarter of its objects are new to it)."""
    counts, thresholds = gc.get_count(), gc.get_threshold()
    if counts[0] > thresholds[0]:
        gc.collect(max(generation for generation in range(3) if counts[generation] > thresholds[generation]))


class VideoSurface(QFrame):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.setStyleSheet(f"background: {T.SURFACE_VIDEO};")
        self.setMinimumSize(320, 180)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def mouseDoubleClickEvent(self, event):
        self.owner.toggle_fullscreen()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.owner.toggle_pause()

    def wheelEvent(self, event):
        # mpv's embedded child window is disabled, so the wheel over the picture comes here.
        self.owner.wheel_turned(event.angleDelta().y(), event.angleDelta().x())
        event.accept()


class PlayerWindow(ControlsMixin, NextMixin, InfoMixin, SubtitlesMixin, SourceMixin, PictureMixin, StagesMixin,
                   PassesMixin, MotionMixin, ShadersMixin, PrepareMixin, FitMixin, RateMixin, DisplayMixin,
                   EventsMixin, FailuresMixin, QMainWindow):
    # Subclasses (the local-file player) override these and the hook methods
    # below; the base values are the YouTube player's.
    browser_preview = None
    browser_refresh = None
    sound = None                      # the YouTube window's Night mode, Output device and Audio delay (_build_extra)
    features = ()
    _clock_keep_bitstream = False     # only the local audio output can retain a bitstream clock
    SETTINGS_SCOPE = app_ids.BROWSER_SCOPE
    WINDOW_TITLE = PLAYER_NAME
    SUBTITLE_FILTER = "Subtitles (*.srt *.ass *.ssa *.vtt);;All files (*)"
    CAPTIONS_NAME = "Subtitles/closed captions"   # the captions button's tooltip and accessible name
    ITEM_NAME = "video"     # what a Subtitle mode applies from the next of ("from the next video")
    # The Subtitle mode page's own words for the YouTube player's videos (player_ui.subtitle_mode_rows)
    MODE_NOTE = ("A video moved here from YouTube's page with the switch starts with the captions YouTube showed for "
                 "it, whatever the mode, or off with the reason where they are not offered here; where the switch read "
                 "none, the mode starts it. The videos that follow it keep the captions you last chose, until you pick "
                 "a mode here.")
    settings_menu_class = None  # install() falls back to player_ui.SettingsMenu
    # A missing doubler shader is generated (25-50 ms of Python) on a worker thread, off the
    # GUI thread; Upscale enlarges meanwhile, and the Rescale row says so.
    SHADER_WORKER = True
    # A local file is looked at (and its header read) on a thread of the open's own (player_source.Opener);
    # routine tests run it inline (tests/conftest.py).
    OPEN_WORKER = True
    shader_written = Signal(object, object, str)     # generator key, path or None, error
    _prepare_planned = Signal(object, str, object)
    matrix_cores_known = Signal()                     # the Vulkan device probe has answered
    subtitle_size_chosen = Signal()                   # the viewer set the subtitles' size here (change_subtitle_style)
    LOG_NAME = "youtube"          # the persistent player log: %LOCALAPPDATA%\LuxAcris\Logs\youtube.log
    # Decimals the speed box keeps: both players' typed speeds keep three (local_speed.DECIMALS), so 1.35 or 1.125
    # reach mpv as typed.
    SPEED_DECIMALS = local_speed.DECIMALS

    def __init__(self, source="", settings=None):
        super().__init__()
        collect_on_gui_thread()             # before the window's threads start
        self.backend = MpvBackend(self)
        self.journal = player_log.PlaybackJournal(self.LOG_NAME)
        self.backend.journal = self.journal.logger
        self.backend.privacy = self.journal
        # Whether the settings are saved (settings_check): this store from the start and after each write,
        # the shared ones (presets, Your shaders) when made. The Warning while they are not, '' while they are.
        self.settings_unsaved = ''
        self.settings_check = settings_check.SettingsCheck(self._player_note, self.settings_not_saved, self)
        self.settings = settings_check.PlayerSettings(self.SETTINGS_SCOPE, self.settings_check.watch, settings)
        self.backend.recover = self._mpv_stopped
        # A restart this process caused is still coming (its timer), so a failed mpv security
        # update does not start a second one (MpvBackend._fall_back).
        self.backend.restart_owned = lambda: (self.restart_pending
                                              and self.backend.generation == self._restart_generation)
        # a shader of yours first tried when the GPU reset: tried again after the restart (twice: off)
        self.backend.renderer_lost.connect(lambda *_: self.your_shaders.renderer_reset())
        self.backend.renderer_lost.connect(self._renderer_lost)
        self.backend.error.connect(self._restart_failed)
        self._init_restart()                # an mpv restart's state (player_events)
        self._init_playback()               # what plays: nothing yet (player_source)
        self.youtube_resume = YoutubeResume(self) if self.SETTINGS_SCOPE == app_ids.BROWSER_SCOPE else None
        self.initial_source = source
        self._closing = False
        self.on_top = False                 # Always on top (window/on_top in this window's store): _restore
        # Your shaders (design 11.32): the user's own mpv shaders, their placements, checks and states
        self.your_shaders = user_shader_player.YourShaders(self)
        # Presets (design 11.20): the presets, selection rules and step-down ladder
        self.presets = preset_player.Presets(self)
        self._init_picture()                # the chain applied's state (player_picture)
        self._init_info()                   # Playback info's state (player_info)
        self._init_source()                 # the source's state (player_source)
        self._init_video()                  # the video's own facts (player_events)
        self._init_deband()                 # Deband's state (player_shaders)
        self._init_downscale_upscale()      # Downscale's and Upscale's state (player_shaders)
        self._init_chroma()                 # Chroma's state (player_shaders)
        self._init_sharpen()                # Sharpen's state (player_shaders)
        self._init_denoise()                # Denoise's state (player_shaders)
        self._init_motion()                 # Motion's state (player_motion)
        self._init_failures()               # the shader failures' state (player_failures)
        self._init_shader_store()           # the shader files' state and worker (player_shaders)
        self._init_dither()                 # Dither's state (player_shaders)
        self._init_room()                   # Room's state (player_shaders)
        self._init_rca()                    # Restore's state (player_shaders)
        self._init_prepare()                # the preparation's and the warm-ups' state (player_prepare)
        self._prepare_planned.connect(self._prepare_start)
        self._init_doubler()                # Double's state (player_shaders)
        self._init_fit()                    # Fit to this GPU's state (player_fit)
        self._init_cost()                   # the cost reading's state (player_fit)
        self._init_rate()                   # the picture rate's and Auto deinterlacing's state (player_rate)
        self._init_display()                # the display and HDR output (player_display)
        self._init_power()                  # the power source's messages (player_fit)
        self._init_passes()                 # the passes' reads' state (player_passes)
        self._init_scaling()                # what the renderer does with the video's size (player_stages)
        self._init_subtitles()              # the subtitles' state (player_subtitles)
        self._init_renderer()               # the renderer's facts (player_events)
        # The Vulkan device probe (a child process) runs in the background; decisions meanwhile
        # go by the DXGI adapter names, and the picture is applied again once it has answered.
        self.matrix_cores_known.connect(self._matrix_cores_known)
        self._probe_listener = self.matrix_cores_known.emit
        # The probe loads the Vulkan loader mpv will: choose it first (config.executable, luxacris.vulkan_loader)
        from .config import MissingOverride, executable
        try:
            executable('mpv')
        except MissingOverride:
            pass                         # the backend's start says so
        # What the matrix cores' check found on this GPU at an earlier launch (luxacris.matrix_check) decides
        # from the start
        matrix_check.recall()
        matrix_cores.prefetch(self._probe_listener)
        self._init_hooks()                  # the pass check's state (player_passes)
        self._requests = {}           # query(): request id -> callback
        self._init_controls()               # the playback commands' state (player_controls)
        self._init_next()                   # Up next's state (player_next)
        # The Playback log (live, this session's lines): made now, so it holds what came before it opens
        self.log_window = PlaybackLog(self)
        self.setWindowTitle(self.WINDOW_TITLE)
        self.resize(1280, 800)
        self.setMinimumSize(900, 580)
        self.setAcceptDrops(True)
        self._build()
        install(self)
        if self.youtube_resume is not None:
            from .window_previews import StoryboardPreview
            self.browser_preview = StoryboardPreview(self)
        self.presets.shipped = preset_player.window_values(self)
        # The widget shows an effective Motion level. Its shipped choice can be Auto.
        self.presets.shipped['post']['motion'] = config.DEFAULT_MOTION
        self._restore()
        self.presets.connect_edits()
        geometry = self.settings.value("windowGeometry")
        if geometry:
            self.restoreGeometry(geometry)
        self.backend.ready.connect(self._ready)
        self.backend.event.connect(self._event)
        self.backend.error.connect(self._error)
        self.backend.error.connect(self.your_shaders.mpv_stopped)       # a shader first tried in it
        self.backend.command_error.connect(self._error)
        self.backend.diagnostic.connect(self._diagnostic)
        self.backend.private_diagnostic.connect(self._inspect_diagnostic)
        self.backend.apart.connect(self.log_window.add)
        self.backend.stopped.connect(lambda: self.play.setEnabled(False))
        self._shortcuts()
        QTimer.singleShot(0, lambda: None if self._closing else self._start_backend())
        # What the first names and Restore's classes read (shader_names.prime), found on the worker
        # while mpv starts, not while the window is built and shown (they would share the GIL).
        QTimer.singleShot(0, self._prime_shader_names)

    def mpv_arguments(self):
        """mpv arguments of this player, after the backend's own. The OSD size is the one
        picture_status.fit wraps the I overlay for (mpv's default is 30); then the HDR
        output (DisplayIntegration.arguments, design section 8)."""
        arguments = [f"--osd-font-size={picture_status.OSD_FONT_SIZE}", *self.display.arguments()]
        if self.browser_refresh:        # the YouTube window's features (the local window adds its own)
            from .local_ytdlp import SCRIPT     # the yt-dlp options of a page's entries (player_source)
            for feature in self.features:
                arguments += feature.arguments()
            arguments.append(f"--script={SCRIPT}")
        return arguments

    def observed_properties(self):
        """What the features observe besides the backend's own (a page's playlist: page_playlist)."""
        return tuple(dict.fromkeys(p for f in self.features for p in f.OBSERVE))

    def _start_backend(self):
        # positional: tests patch start(*_)
        self.backend.start(int(self.video.winId()), self.mpv_arguments(), True, self.observed_properties())

    def _button(self, text, callback, primary=False):
        button = QPushButton(text)
        button.clicked.connect(callback)
        if primary:
            button.setObjectName("primary")
        return button

    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(22, 18, 22, 12)
        outer.setSpacing(14)
        self.header = QWidget()
        header = QHBoxLayout(self.header)
        header.setContentsMargins(0, 0, 0, 0)
        header.addWidget(mark_label(28))   # the mark alone: the name is in the window title
        header.addSpacing(16)
        self.url = QLineEdit()
        self.url.setPlaceholderText("Paste a video URL…")
        self.url.returnPressed.connect(self.open_source)
        header.addWidget(self.url, 1)
        self.open_button = self._button("Open video", self.open_source, True)
        self.open_button.setEnabled(False)
        header.addWidget(self.open_button)
        header.addWidget(self._button("Local file…", self.open_file))
        outer.addWidget(self.header)

        # "Error: " + an icon on the rose surface, with Show log, Remove (where offered) and Close
        self.error_banner = ErrorBanner(self.show_log, lambda: self.refocus_content())
        self.error_banner.hide()
        outer.addWidget(self.error_banner)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(splitter, 1)
        main = QWidget()
        stack = QVBoxLayout(main)
        stack.setContentsMargins(0, 0, 18, 0)
        stack.setSpacing(10)
        self.title = label("Your video. Your picture.", "title")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(True)
        stack.addWidget(self.title)
        self.video = VideoSurface(self)
        stack.addWidget(self.video, 1)
        timeline = QHBoxLayout()
        stack.addLayout(timeline)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.setObjectName("seek")   # the orange-to-yellow beam on an opaque track
        self.seek.setRange(0, 10000)
        self.seek.setEnabled(False)
        self.seek.sliderReleased.connect(self._seek)
        timeline.addWidget(self.seek, 1)
        transport = QHBoxLayout()
        stack.addLayout(transport)
        self.play = self._button("Play", self.toggle_pause)
        self.play.setEnabled(False)
        transport.addWidget(self.play)
        transport.addWidget(self._button("−10 s", lambda: self.seek_relative(-10)))
        transport.addWidget(self._button("+10 s", lambda: self.seek_relative(10)))
        transport.addStretch()
        self.mute = self._button("Mute", lambda checked: self.backend.set("mute", checked))
        self.mute.setCheckable(True)
        transport.addWidget(self.mute)
        self.volume = VolumeSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(START_VOLUME)
        self.volume.setFixedWidth(95)
        self.volume.setToolTip("Volume")
        self.volume.valueChanged.connect(lambda v: self.backend.set("volume", v))
        transport.addWidget(self.volume)
        transport.addWidget(self._button("Full screen", self.toggle_fullscreen))
        self.status = label("Starting the video renderer…", "status")
        self.status.setWordWrap(True)
        stack.addWidget(self.status)
        splitter.addWidget(main)

        self.sidebar = QScrollArea()
        self.sidebar.setWidgetResizable(True)
        self.sidebar.setMinimumWidth(285)
        panel = QWidget()
        controls = QVBoxLayout(panel)
        controls.setContentsMargins(18, 0, 0, 0)
        controls.setSpacing(10)
        # What no gear menu has (the Advanced window): mpv's deband threshold
        # and grain, the stats line. The YouTube window's Advanced window shows
        # only this panel (player_ui.install); the sidebar's other widgets are hidden models that
        # the gear menus set.
        self.advanced_panel = QWidget()
        kept = QVBoxLayout(self.advanced_panel)
        kept.setContentsMargins(0, 0, 0, 0)
        kept.setSpacing(10)
        kept.addWidget(label("MPV DEBAND", "section"))
        controls.addWidget(label("PLAYBACK", "section"))
        # Quality is the source stream (input) resolution; the output always
        # fills the window through the upscaler. Only the source's own
        # resolutions are offered, once extraction has listed them.
        self.quality = QComboBox()
        self.quality_preference = 0
        self.quality_limits = {}
        self.quality.setToolTip("Source stream resolution. Changing this reloads at your current position.")
        self.quality.currentIndexChanged.connect(self._quality_changed)
        self.quality_caption = self._field(controls, "Quality", self.quality)
        self.speed = QDoubleSpinBox()
        self.speed.setDecimals(self.SPEED_DECIMALS)
        self.speed.setRange(0.25, 4.0)
        self.speed.setSingleStep(0.25)
        self.speed.setSuffix("×")
        self.speed.setValue(1.0)
        self.speed.valueChanged.connect(lambda v: (self.backend.set("speed", v), self._motion_rates_changed(),
                                                   self._follow_screen(), self._film_speed_changed()))
        self._field(controls, "Speed · pitch corrected", self.speed)
        self.subtitles = QComboBox()
        self.subtitles.addItem("Off", "no")
        self.subtitles.currentIndexChanged.connect(self._subtitle_changed)
        self._field(controls, "Subtitles", self.subtitles)
        subrow = QHBoxLayout()
        controls.addLayout(subrow)
        self.sub_delay = QDoubleSpinBox()
        self.sub_delay.setRange(-60, 60)
        self.sub_delay.setSingleStep(0.1)
        self.sub_delay.setSuffix(" s")
        self.sub_delay.setToolTip("Subtitle delay. Positive values show subtitles later.")
        self.sub_delay.valueChanged.connect(lambda _: self._send_sub_delay())
        subrow.addWidget(self.sub_delay)
        subrow.addWidget(self._button("Load .srt…", self.open_subtitle))
        controls.addSpacing(10)
        controls.addWidget(label("POST-PROCESSING", "section"))
        self.compare = self._button("Compare original   [B]", self.apply_picture)
        self.compare.setCheckable(True)
        self.compare.setToolTip(PICTURE_TIPS["Compare original"])
        controls.addWidget(self.compare)
        self.deband = QCheckBox("Debanding")
        self.deband.setChecked(True)
        self.deband.toggled.connect(self.apply_picture)
        controls.addWidget(self.deband)
        self.debander = QComboBox()
        self.debander.addItems(DEBANDERS)
        self.debander.setCurrentText(DEFAULT_DEBANDER)
        # The gear menus' tooltip (player_ui.PICTURE_TIPS), then what Auto picks.
        self.debander.setToolTip(PICTURE_TIPS["Debanding"] + "\n"
                                 "Auto: off for reference-grade sources (UHD Blu-ray remuxes, Dolby Vision "
                                 "profile 7), detail-preserving for Blu-ray-grade and compressed for "
                                 "streaming-grade bitrates.")
        self.debander.currentTextChanged.connect(self.apply_picture)
        self._field(controls, "Debanding method", self.debander)
        self.deband_strength = QComboBox()
        self.deband_strength.addItems(DEBAND_STRENGTHS)
        self.deband_strength.setCurrentText("Balanced")
        self.deband_strength.currentTextChanged.connect(self._strength_changed)
        self._field(controls, "mpv deband strength", self.deband_strength)
        self.strength = QSpinBox()
        self.strength.setFont(time_font())
        self.strength.setRange(0, 128)
        self.strength.setValue(32)
        self.strength.valueChanged.connect(self.apply_picture)
        self.grain = QSpinBox()
        self.grain.setFont(time_font())
        self.grain.setRange(0, 32)
        self.grain.setValue(4)
        self.grain.valueChanged.connect(self.apply_picture)
        # Each with its caption and tooltip, while mpv's deband runs (mpv_deband_runs)
        self.mpv_deband_fields = (
            (self.strength, self._field(kept, "mpv deband threshold", self.strength), "mpv deband threshold",
             "How much mpv's built-in deband smooths. Its strength in the gear menu (Debanding → mpv built-in) sets "
             "it; this fine-tunes it."),
            (self.grain, self._field(kept, "Grain · masks remaining bands", self.grain),
             "Grain · masks remaining bands",
             "Noise mpv's built-in deband adds to hide what bands remain. Its strength in the gear menu (Debanding → "
             "mpv built-in) sets it; this fine-tunes it."))
        self.mpv_deband_runs(False)
        self.deinterlace = QComboBox()
        self.deinterlace.addItems(DEINTERLACERS)
        self.deinterlace.setCurrentText(DEFAULT_DEINTERLACER)
        self.deinterlace.setToolTip(PICTURE_TIPS["Deinterlacing"])
        self.deinterlace.currentTextChanged.connect(self._deinterlace_changed)
        self.deinterlace.currentTextChanged.connect(self.apply_picture)
        self._field(controls, "Deinterlacing", self.deinterlace)
        self.denoise = QCheckBox("Noise reduction")
        self.denoise.setChecked(False)
        self.denoise.toggled.connect(self.apply_picture)
        controls.addWidget(self.denoise)
        self.denoiser = QComboBox()
        self.denoiser.addItems(DENOISERS)
        self.denoiser.setCurrentText(DEFAULT_DENOISER)
        self.denoiser.setToolTip(PICTURE_TIPS["Noise reduction"])
        self.denoiser.currentTextChanged.connect(self.apply_picture)
        self._field(controls, "Noise reduction level", self.denoiser)
        self.denoise_temporal = QCheckBox("Temporal noise reduction")
        self.denoise_temporal.setChecked(DEFAULT_DENOISE_TEMPORAL)
        self.denoise_temporal.setToolTip(DENOISE_TEMPORAL_TIP)
        self.denoise_temporal.toggled.connect(self.apply_picture)
        controls.addWidget(self.denoise_temporal)
        self.artifacts = QCheckBox("Artifact removal")
        self.artifacts.setChecked(True)   # Auto leaves good sources alone
        self.artifacts.toggled.connect(self.apply_picture)
        controls.addWidget(self.artifacts)
        self.restorer = QComboBox()
        self.restorer.addItems(RESTORERS)
        self.restorer.setCurrentText(DEFAULT_RESTORER)
        self.restorer.setToolTip(PICTURE_TIPS["Artifact removal"] + "\n"
                                 "Auto: off for good sources (Blu-ray remuxes, 4K web video), detail-preserving "
                                 "for average compressed video (typical YouTube, poor encodes), compressed video for "
                                 "very poor sources (camera recordings, very low-bitrate encodes).\n"
                                 "The first use on a GPU compiles the shader once: a few seconds on Vulkan, longer on "
                                 "Direct3D 11, where it is prepared in the background and Restore turns on when it is "
                                 "ready. Later videos start with it at once.")
        self.restorer.currentTextChanged.connect(self.apply_picture)
        self._field(controls, "Artifact removal method", self.restorer)
        # Brightness, Contrast and Saturation (config.LEVELS; luxacris.levels)
        self.brightness = self._level_box(controls, "brightness", "Brightness")
        self.contrast = self._level_box(controls, "contrast", "Contrast")
        self.saturation = self._level_box(controls, "saturation", "Saturation")
        # Rescale: one switch for Double, Upscale and Downscale, by the policy
        # in rescale_policy (config.RescalePolicy: the bands, the chroma upscaler and the Double
        # model), which the Rescale pipeline editor changes (rescale_pipeline, change_rescale).
        self.rescale = QCheckBox("Rescale")
        self.rescale.setChecked(True)
        self.rescale.toggled.connect(self.apply_picture)
        controls.addWidget(self.rescale)
        self.rescale_policy = rescale_policy()
        self.rescale_notes = []     # saved choices that gave way (_rescale_problem), for the editor
        self.motion = QComboBox()
        self.motion.addItems(MOTION_LEVELS)
        self.motion.setCurrentText("Off")      # the effective level until the saved choice is restored
        self.motion.setToolTip(self.motion_tip())
        # The mode the menus' Motion switch turns on (player_ui.picture_rows): the last one in effect, kept while off.
        self.motion_mode = DEFAULT_MOTION_MODE
        self.motion.currentTextChanged.connect(self._motion_chosen)      # first: a level chosen ends Auto
        self.motion.currentTextChanged.connect(self._keep_motion_mode)
        self.motion.currentTextChanged.connect(self.apply_picture)
        self._field(controls, "Motion", self.motion)
        self.sharpen = QCheckBox("Sharpening")
        self.sharpen.setChecked(True)
        self.sharpen.toggled.connect(self.apply_picture)
        controls.addWidget(self.sharpen)
        self.sharpener = QComboBox()
        self.sharpener.addItems(SHARPENERS)
        self.sharpener.setCurrentText(DEFAULT_SHARPENER)
        self.sharpener.currentTextChanged.connect(self.apply_picture)
        self._field(controls, "Sharpening strength", self.sharpener)
        self.dither = QComboBox()
        self.dither.addItems(DITHERS)
        self.dither.setCurrentText(DEFAULT_DITHER)
        self.dither.currentTextChanged.connect(self.apply_picture)
        self._field(controls, "Dithering", self.dither)
        # Fit to this GPU (design 11.20): Auto steps down, measured and said, when the frame would
        # not fit; Keep my choices never does (frames may drop, said).
        self.gpu_fit = QComboBox()
        self.gpu_fit.addItems(GPU_FIT)
        self.gpu_fit.setCurrentText(DEFAULT_GPU_FIT)
        self.gpu_fit.setToolTip(PICTURE_TIPS["Fit to this GPU"])
        self.gpu_fit.currentTextChanged.connect(self._gpu_fit_changed)
        self._field(controls, "Fit to this GPU", self.gpu_fit)
        # Your shaders are in the gear menu (Post-processing ▸ Your shaders, design 11.32): said here, beside
        # the other picture choices
        self.shaders_hint = label("Your own mpv shaders: Post-processing ▸ Your shaders in the gear menu.", "muted")
        self.shaders_hint.setWordWrap(True)
        kept.addWidget(self.shaders_hint)
        hint = label("Every other setting is in the gear menu. Changes apply while playing.", "muted")
        hint.setWordWrap(True)
        kept.addWidget(hint)
        self._build_extra(kept)
        controls.addSpacing(10)
        controls.addWidget(self.advanced_panel)
        controls.addStretch()
        self.stats = label("gpu-next · waiting for video", "muted")
        self.stats.setFont(time_font())
        self.stats.setWordWrap(True)
        kept.addSpacing(10)
        kept.addWidget(self.stats)
        kept.addWidget(self._button("Playback log", self.show_log))
        self.sidebar.setWidget(panel)
        splitter.addWidget(self.sidebar)
        splitter.setSizes([930, 300])
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)

    def mpv_deband_runs(self, runs):
        """mpv's deband threshold and grain do something only while mpv's deband runs (Debanding → mpv built-in, or
        Fit to this GPU's step in Deband's place: apply_picture); greyed otherwise, each says why in its caption
        and its tooltip (design 10 R6). Off means off: Auto and the Deband shaders turn mpv's deband off."""
        for widget, caption, title, tip in self.mpv_deband_fields:
            widget.setEnabled(runs)
            caption.setText(title if runs else f"{title} · {MPV_DEBAND_OFF.short}")
            widget.setToolTip(tip if runs else MPV_DEBAND_OFF)

    def _build_extra(self, controls):
        """The YouTube window's features: the refresh controls, the Windows HDR switch (local_hdr), Maximum volume
        (local_volume), the other sound choices (youtube_audio.SoundFeature), and Picture size and Screenshots
        (local_view.WindowViewFeature) and Browser sign-in (local_ytdlp.WindowSigninFeature). The local window builds
        its feature list here."""
        from .local_ytdlp import WindowSigninFeature
        self.browser_refresh = local_refresh.BrowserRefreshRate(self)
        self.sound = youtube_audio.SoundFeature(self)
        self.features = (self.browser_refresh, local_hdr.HdrSwitchFeature(self), PagePlaylistFeature(self),
                         local_volume.VolumeFeature(self), self.sound, local_view.WindowViewFeature(self),
                         WindowSigninFeature(self))
        for feature in self.features:
            feature.restore(self.settings)
        QApplication.instance().aboutToQuit.connect(self._close_browser_features)

    def _close_browser_features(self):
        """Feature.close() of the YouTube window's features, once: from closeEvent or aboutToQuit."""
        refresh = self.browser_refresh
        if refresh is not None and not refresh.closed:
            QApplication.instance().aboutToQuit.disconnect(self._close_browser_features)
            for feature in self.features:
                feature.close()


    @staticmethod
    def _field(layout, text, widget):
        caption = label(text, "muted")
        layout.addWidget(caption)
        layout.addWidget(widget)
        return caption

    def _level_box(self, layout, key, title):
        """A level's model (config.LEVELS): its whole numbers, at no change first."""
        low, high, _step, neutral = config.LEVELS[key]
        box = QSpinBox()
        box.setRange(low, high)
        box.setValue(neutral)
        box.valueChanged.connect(self.apply_picture)
        self._field(layout, title, box)
        return box

    def _shortcuts(self):
        for key, callback in (("F11", self.toggle_fullscreen),
                              ("Escape", self.escape),
                              ("Ctrl+O", self.open_file), ("Ctrl+L", self.show_source)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(callback)
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.KeyRelease and not event.isAutoRepeat():
            self.seek_input_ended()     # a held key let go (Qt marks a held key's repeats)
        if kind != QEvent.Type.KeyPress:
            # Only keys are ours: every other event of the application passes at once (a menu page's
            # widgets send about 1300 while it is built), but for a window being shown (rare): its
            # title bar is dark, it is named when it has no title, and the player's own window comes
            # up with its title bar on the screen; and a press, which may bring the keys home.
            if kind == QEvent.Type.Show:
                self._dark_title_bar(watched)
                self._window_title(watched)
                if watched is self:
                    QTimer.singleShot(0, self, self._title_bar_on_screen)
            elif kind == QEvent.Type.MouseButtonPress:
                self._keys_home(watched)
            return False
        popup = QApplication.activePopupWidget()
        menu = getattr(self, "settings_menu", None)
        if popup is not None and (popup is not menu or event.key() in MENU_KEYS):
            # An open popup owns its keys: a context menu all of them, the
            # settings menu arrows/Enter/Space/Escape/Tab. The player's other
            # keys still act while the settings menu is open (K, M, F, J, L…).
            return False
        active = QApplication.activeWindow()
        if active is not None and active in (self, self.controls, menu):
            focus = QApplication.focusWidget()
            if isinstance(focus, (QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit)):
                return False
            # The open menu's own focus child, which QApplication may not report yet (the popup
            # is not always activated): a field there (the local player's Playback speed) types
            # its keys, and a slider there keeps the keys a focused slider keeps below.
            held = menu.focusWidget() if menu is not None and menu.isVisible() else None
            if isinstance(held, QLineEdit) or (isinstance(held, MenuRow) and held.row_key(event)):
                return False   # a row's own keys (the Playlist page's Delete, Alt+Up / Alt+Down)
            key, modifiers = typed_key(event), event.modifiers()      # Ctrl + "+" on German is "+"
            # Keypad keys (NumLock off: arrows/Home/End/PgUp/PgDn) still belong
            # to a focused slider.
            if modifiers & ~Qt.KeyboardModifier.KeypadModifier == Qt.KeyboardModifier.NoModifier:
                # Space presses a focused button (keyboard users, dialogs, the
                # home page), never one of the control bar's: they are mouse
                # targets, and a button focused by a click there (info, full
                # screen) took Space from play/pause.
                if (isinstance(focus, QAbstractButton) and key == Qt.Key.Key_Space
                        and focus.window() is not self.controls):
                    return False
                if (isinstance(focus, QAbstractSlider) or isinstance(held, QAbstractSlider)) and key in (
                        Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down,
                        Qt.Key.Key_Home, Qt.Key.Key_End, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
                    return False
            action = self.key_action(key, modifiers)
            if action is None and (digit := digit_row(event)) is not None:
                action = self.key_action(digit, modifiers)     # AZERTY's "&" is the 1 key: 10 %
            if action:
                self._key_repeat = event.isAutoRepeat()      # a held key's repeat: its input goes on (seek_toward)
                try:
                    action()
                finally:
                    self._key_repeat = False
                return True
        # This application-wide filter only consumes our shortcuts. Returning
        # False lets Qt dispatch every other event without re-entering the
        # binding's base filter during native-window teardown/reparenting.
        return False

    def _keys_home(self, watched):
        """A press on a window of the player that never takes activation (the console, the tour card) leaves
        Windows' activation where it was: with another application active, the click acted but every key
        went to that application until a click on the video. The player window takes the activation then
        (the pressed window still never does), unless no window of the player may (_may_activate)."""
        window = watched.window() if isinstance(watched, QWidget) else None
        if (window is None or window is self or window.parentWidget() is not self
                or not window.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus):
            return
        if QApplication.activeWindow() is None and self._may_activate():
            self.activateWindow()

    def _may_activate(self):
        """False while the player shows without activation (attached to the browser, which keeps the keys)
        or cannot take focus."""
        return not (self.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
                    or self.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)

    def query(self, prop, callback):
        """get_property with the reply delivered to ``callback`` (None on failure)."""
        request = self.backend.command("get_property", prop)
        if request is not None:
            self._requests[request] = callback
        return request

    def _dark_title_bar(self, widget):
        """A dark title bar (DWMWA_USE_IMMERSIVE_DARK_MODE) on each of the player's top-level windows
        and dialogs as it is first shown: this window, the Playback log, Keyboard shortcuts, Open URL,
        the questions. Popups and tooltips have none."""
        if not isinstance(widget, QWidget) or not widget.isWindow() or widget.property("darkTitleBar"):
            return
        if widget.windowType() not in (Qt.WindowType.Window, Qt.WindowType.Dialog):
            return
        widget.setProperty("darkTitleBar", True)
        win_window.dark_title_bar(int(widget.winId()))

    def _title_bar_on_screen(self):
        """A window shown in its normal state comes up with its title bar on the screen: Windows can
        place a new window, or one put back, with its top a few pixels above the work area. The browser
        player's surface attached to the page is the page's to place: it never moves."""
        bridge = getattr(self, 'browser_bridge', None)
        if bridge is not None and bridge.overlay.mode == 'attached':
            return
        if self.isVisible() and not self.windowState() & (Qt.WindowState.WindowMaximized
                                                          | Qt.WindowState.WindowFullScreen
                                                          | Qt.WindowState.WindowMinimized):
            win_window.title_bar_on_screen(int(self.winId()))

    def _window_title(self, widget):
        """Each of the player's top-level windows without a title of its own (the control bar, Up next,
        the tour's card, the seek preview, a question) carries the player's name where Windows lists
        it (Alt+Tab, the taskbar, a screen reader), never the program file's ("pythonw")."""
        if not isinstance(widget, QWidget) or widget.windowTitle():
            return
        if widget.windowType() in (Qt.WindowType.Window, Qt.WindowType.Dialog, Qt.WindowType.Tool):
            widget.setWindowTitle(self.WINDOW_TITLE)    # never a popup or a child (Widget)

    def _update_awake(self):
        """The display and the PC stay awake while a video plays (loaded, not paused; at the end of a
        file mpv pauses, keep-open) and may sleep again on pause, at the end, on close and when mpv
        goes. The player holds it (win_window.keep_awake on the GUI thread), not mpv
        (--stop-screensaver=no), so one owner decides and tests can check it."""
        awake = bool(self.loaded and not self.paused and not getattr(self, "_closing", False))
        if hasattr(self, "_playback"):
            self._playback_state_changed()
        if awake != getattr(self, "_awake", False):
            self._awake = awake
            win_window.keep_awake(awake)

    def settings_not_saved(self, text):
        """A notice of the settings check (settings_check) joins the window's Warning."""
        self.settings_unsaved = f'{self.settings_unsaved} {text}'.lstrip()
        self.show_settings_unsaved()

    def show_settings_unsaved(self):
        """The settings banner (its own: a later message takes no notice's place) shows the window's Warning,
        except attached to the browser's page, where it would sit over the page and the page's note says it
        (browser_bridge); the window back from the page shows it again (AttachedOverlay._restore_window)."""
        bridge = getattr(self, 'browser_bridge', None)
        if self.settings_unsaved and (bridge is None or bridge.overlay.mode != 'attached'):
            self.settings_banner.show_message(self.settings_unsaved, 'warning')

    def refocus_content(self):
        """The keyboard back where it works after the error banner's Close or Remove (keyboard)."""
        self.video.setFocus()

    def key_tip(self, text, action, key):
        """A control's tooltip naming its key as the menus write it: 'Mute (M)'. The Local Player names
        the key bound to ``action`` instead (its keys are configurable)."""
        return f"{text} ({key.upper() if len(key) == 1 else key})"

    def menu_area(self):
        """The widget the gear menu is placed over (bottom right)."""
        return self.video

    def context_actions(self, menu):
        default_context_actions(self, menu)

    def central_content(self):
        """The widget filling the window below the error banner."""
        return self.video

    def trailing_controls(self):
        """Control-bar widgets placed right before the captions button: Playback info,
        underlined like the captions button while the overlay shows."""
        self.info_button = icon_button('information-outline', self.key_tip('Playback info', 'info', 'i'),
                                       self.toggle_info)
        return [self.info_button]

    def menu_buttons(self):
        """Control-bar buttons that open the settings menu, after the captions button: the gear
        (the Local Player's seven block buttons and their overflow button, local-player-menus.md)."""
        self.gear = icon_button('cog', 'Settings', self.settings_menu.toggle)
        return [self.gear]

    def folded_controls(self):
        """[(full, folded)]: control-bar buttons that fold into others in a narrow bar, in
        order, before Playback info gives way (player_ui.Controls.fit_width). None here."""
        return []

    def _restore(self):
        saved = str(self.settings.value("height", 0))
        self.quality_preference = PREMIUM if saved == PREMIUM else int(saved) if saved.isdigit() else 0
        self.set_qualities(None)
        self.deband_strength.setCurrentText(self._saved_choice("deband_strength", "debandStrength",
                                                               DEBAND_STRENGTHS, "Balanced"))
        self._strength_changed()
        self.speed.setValue(self.settings.value("speed", 1.0, float))
        self.volume.setValue(self.settings.value("volume", START_VOLUME, int))
        self.deband.setChecked(self.settings.value("deband", self.deband.isChecked(), bool))
        self.artifacts.setChecked(self.settings.value("artifacts", self.artifacts.isChecked(), bool))
        self.restorer.setCurrentText(self._saved_choice("restorer", "restorer", RESTORERS, DEFAULT_RESTORER))
        self.debander.setCurrentText(self._saved_choice("debander", "debander", DEBANDERS, DEFAULT_DEBANDER))
        self.rescale.setChecked(self.settings.value("rescale", True, bool))
        if not self.settings.contains(preset_player.DEFAULTS_KEY):
            self.rescale_policy = self._saved_rescale_policy()
        self.deinterlace.setCurrentText(self._saved_choice("deinterlace", "deinterlace", DEINTERLACERS,
                                                           DEFAULT_DEINTERLACER))
        self.denoise.setChecked(self.settings.value("denoise", False, bool))
        self.denoiser.setCurrentText(self._saved_choice("denoiser", "denoiser", DENOISERS, DEFAULT_DENOISER))
        self.denoise_temporal.setChecked(self.settings.value("denoiseTemporal", DEFAULT_DENOISE_TEMPORAL, bool))
        self.sharpen.setChecked(self.settings.value("sharpen", self.sharpen.isChecked(), bool))
        self.sharpener.setCurrentText(self._saved_choice("sharpener", "sharpener", SHARPENERS, DEFAULT_SHARPENER))
        self.set_motion_choice(self._saved_choice("motion", "motion", MOTION_CHOICES, config.DEFAULT_MOTION))
        self.restore_motion_mode()
        self.dither.setCurrentText(self._saved_choice("dither", "dither", DITHERS, DEFAULT_DITHER))
        self.gpu_fit.setCurrentText(self._saved_choice("gpuFit", "gpuFit", GPU_FIT, DEFAULT_GPU_FIT))
        self.display.restore(self.settings)
        self._restore_next(self.settings)
        self.subtitle_style = subtitle_size.restored(self.settings)
        self.subtitle_text = subtitle_text.restored(self.settings)
        mode = self.settings.value("subtitles/mode", "auto")
        self.subtitle_mode = mode if mode in SUBTITLE_MODES else "auto"
        self.your_shaders.restore()
        self.presets.restore()      # after the saved choices: the first start makes them the Defaults preset
        self.on_top = self.settings.value("window/on_top", False, bool)
        self._keep_on_top()

    def restore_motion_mode(self):
        if self.motion.currentText() not in MOTION_MODES:
            # Off: the mode kept for the switch. Nothing runs from it until the switch is turned on, so a saved
            # value this build does not offer (none is ever written) gives the default without a note.
            kept = shown_choice("motion", self.settings.value(MOTION_MODE_SETTING))
            self.motion_mode = kept if kept in MOTION_MODES else DEFAULT_MOTION_MODE

    def _keep_motion_mode(self, name):
        """A Motion mode put in effect, from any menu, a preset or a video's own choices, is the one the
        switch turns on again after Off; not the one Auto puts there (the viewer's own stays)."""
        if name in MOTION_MODES and not self._motion_defaulting:
            self.motion_mode = name

    def remember_motion_mode(self, name):
        if name in MOTION_MODES and not self._motion_defaulting:
            self.settings.setValue(MOTION_MODE_SETTING, stored_choice('motion', name))

    def _saved_choice(self, setting, key, labels, default):
        """The label of a text choice saved under `setting` (its stored key: config.stored_choice), else
        `default`; a saved value this build does not offer is said, and the default runs."""
        saved = self.settings.value(setting)
        if saved is None:
            return default
        label = shown_choice(key, saved)
        if isinstance(label, str) and label in labels:
            return label
        from .preset_player import NAMES
        from .config import said_value
        self._player_note(f"{NAMES.get(key, key)}: the saved choice {said_value(saved)} is not offered, "
                          f"{default} runs")
        return default

    def _gpu_context_changed(self, context):
        if context:
            self._renderer_awaited = False      # this mpv's own word (the preparation waits for it: _prepare_fingerprint)
        super()._gpu_context_changed(context)
        if self.prepare_overlay is not None and self._screen_skipped and self._prepare_timer is not None:
            self._prepare_decide()

    def _ready(self):
        # A new mpv has none of the last one's playlist: a page's playlist of the last one has ended
        page = page_playlist_of(self)
        if page is not None:
            page.reset()
        # A restarted mpv has connected and not yet named its renderer: the one known is the old mpv's
        self._renderer_awaited = bool(self.restart_pending)
        self.restart_pending = False
        # Queries a previous mpv never answered (it died): query() callbacks get their failure reply
        # (None), and the player's own queries are asked of the new one afresh.
        stale, self._requests = self._requests, {}
        for callback in stale.values():
            callback(None)
        self._cost_request = self._hook_request = self.fps_request = None
        self.open_button.setEnabled(True)
        self.status.setText("Ready · paste a link or drop a video file")
        self.backend.set("speed", self.speed.value())
        self.backend.set("volume", self.volume.value())
        # Repeat ▸ This video for what mpv opens itself (a page's entries); an open gives its own (load_options)
        self.backend.set("loop-file", "inf" if self.repeat == "one" else "no")
        self._sent_video_sync = self._shader_opts_sent = None    # a new mpv: nothing of ours is set yet
        self._new_mpv_dither()              # nor checked (player_shaders)
        if self.info_visible:
            self._info_backdrop(True)       # the overlay's backdrop is mpv's: a new mpv has none
        self._send_delays()
        self.apply_video_sync()
        if self.mute.isChecked():
            self.backend.set("mute", True)
        self._sent_deinterlace = None       # a new mpv: send every property
        self._film_sent = ''                # and it has none of our filters for the film's frames
        self.place_subtitles(fresh=True)
        self.display.read_ass_colour_space()    # the player's own mpv build draws ASS greys as over HDR video
        self.read_disabled_shaders()            # and names the shaders libplacebo disabled
        self.display.read_build_marks()         # and carries its libplacebo patches (else the HDR pages say so)
        # mpv's warnings as IPC events, in order with start-file (stderr can overtake
        # them): the deinterlacer failure below is matched to the right file. At mpv's
        # verbose level, for libplacebo's compile times only, where the build's libplacebo log
        # follows mpv's level (LOG_LEVEL_PATCH): it says each compile over 10 ms below warn
        # (measured: 10-130 ms on a cold cache, both APIs; about 600 verbose lines in the first
        # 16-23 s), and the render waits for it (player_events: everything else below warn is dropped).
        self.backend.command("request_log_messages", self.log_messages_level())
        self._tier_ahead = False        # this mpv's libplacebo says it anew (player_fit._tier_ahead_line)
        self.display.renderer_started()     # it shows nothing of a video that was leaving (Room)
        self.apply_picture()
        if self._resume is not None:
            resume, self._resume = self._resume, None
            # The same file at the same place, paused or not; the subtitle choice and the
            # picture settings (Compare included) are the window's and are sent again.
            self.position = resume["position"]
            self.set_load_pause(resume["paused"])
            self.url.setText(resume["source"])
            self.open_source(resume=True)
            self.status.setText(self.renderer_notice[1] if self.renderer_notice else "")
            return
        if self.initial_source:
            self.url.setText(self.initial_source)
            self.initial_source = ""
            self.open_source()

    def log_messages_level(self):
        """The level the player asks mpv's log messages at: "v" where its mpv build's libplacebo log follows mpv's
        level (LOG_LEVEL_PATCH), else "warn" (another mpv's libplacebo says nothing more at "v")."""
        from . import mpv_build
        verbose = mpv_build.carries(getattr(self.backend, "mpv_path", None), LOG_LEVEL_PATCH)
        return "v" if verbose else "warn"

    def _refresh_feature(self):
        return self.browser_refresh

    def _match_feature(self):
        """Only the player's own window may switch the display."""
        overlay = getattr(self, 'attached_overlay', None)
        if self._parked or overlay is not None and overlay.mode == 'attached':
            return None
        return self._refresh_feature()

    def location_changed(self):
        """The picture moved between this window and the browser's page (AttachedOverlay): what only the own
        window does follows, Always on top and the display's refresh rate."""
        self._keep_on_top()
        refresh = self.browser_refresh
        if refresh.closed:
            return
        refresh.window_state(bool(self._match_feature()) and self.isFullScreen() and self.isVisible(), self.isMinimized())
        self._motion_follow_default()

    def _refresh_window_state(self):
        if self.browser_refresh is not None and not self._closing and self._match_feature():
            self.browser_refresh.window_state(self.isFullScreen() and self.isVisible(), self.isMinimized())

    def _mpv_message(self, message):
        if self._playback is not None:
            self._playback.observe(message)
        page = page_playlist_of(self)
        if self.browser_refresh is not None and page is not None and page.entry_failure(message):
            # An entry of a page's playlist failed and the next one opens (design 11.31): the page said why, and the
            # window stays on the video (the local window asks its page itself: LocalPlayerWindow._mpv_message)
            message = {**message, 'reason': 'entry-error'}
        event = message.get('event')
        super()._mpv_message(message)
        if self.browser_preview is not None and message.get('name') in ('storyboard', 'duration'):
            self.browser_preview.refresh()
        if self.browser_refresh is not None:       # the YouTube window's features (the local window hands out its own)
            for feature in self.features:
                if event == 'file-loaded':
                    feature.file_loaded()
                elif event == 'property-change':
                    feature.property(message.get('name'), message.get('data'))
                elif event == 'end-file' and message.get('reason') == 'error':
                    feature.file_closed()
                else:
                    feature.event(message)

    def _restart_failed(self, message):
        super()._restart_failed(message)
        if self.browser_refresh is not None and self.backend.failed:
            for feature in self.features:
                feature.file_closed()

    def picture_rate_changed(self):
        self.browser_refresh.picture_rate_changed()
        super().picture_rate_changed()

    def park(self):
        super().park()
        self.browser_preview.cancel_pending()
        if self._playback is not None:
            self._playback.closed()
            self._stop_warmups()
            self._interrupt_preparation()
        for feature in self.features:      # the page plays the video again: no display switch is kept for it
            feature.file_closed()

    def request_pause(self):
        self.browser_refresh.before_pause()
        self.set_playback_pause(True)

    def unpause(self):
        if self.loaded:
            self.browser_refresh.cancel_hold()
            self.set_playback_pause(False)

    def toggle_pause(self):
        if self.browser_refresh is not None:
            self.browser_refresh.before_unpause()
        if self._pause_request is not None:
            self._pause_request = not self.paused
        if self.loaded:
            self._prepare_pause = not self.paused
            if self.paused and self._playback is not None:
                self._playback.observed_pause = None
                self._playback.ask('playing')
        super().toggle_pause()

    def set_playback_pause(self, paused, *, for_switch=False):
        if not for_switch:
            self._prepare_pause = paused
            if self._playback is not None and paused:
                self._playback.viewer_pause()
        if not paused and self.loaded and not self.calibrating():
            self._playback_state_changed(starting=True)
        super().set_playback_pause(paused, for_switch=for_switch)

    def set_load_pause(self, paused):
        self._prepare_pause = paused
        super().set_load_pause(paused)

    def calibrating(self):
        return False

    @property
    def opened(self):
        """What plays: the video's address or file (`source`); '' for none."""
        return self.source

    def plays_next(self):
        """Something plays after this video (local_hdr's end keeps a held switch for it): Up next counts down or an
        open is on its way (an entry of a page's playlist asked), or the video YouTube plays next, as the page says
        (BrowserBridge.youtube_follows). The local window's is its Up next or an open on its way."""
        if self.up_next_target is not None or self.open_on_its_way():
            return True
        bridge = getattr(self, 'browser_bridge', None)
        return bridge is not None and bridge.youtube_follows()

    def up_next_changed(self):
        """What plays next changed (plays_next): the page said whether YouTube plays a video next or stopped watching
        (BrowserBridge); in the local window, Up next's finder answered or its countdown was cancelled. The features
        follow."""
        for feature in self.features:
            feature.up_next_changed()

    def picture_placed(self):
        """Whether the window shows the picture where it is: the own window, or the surface over the page once placed
        there (AttachedOverlay.placed). Until then it sits where the detached window was, maybe on another display."""
        overlay = getattr(self, 'attached_overlay', None)
        return overlay is None or overlay.mode != 'attached' or overlay.placed

    def can_warn(self):
        """Whether the viewer sees the window's messages now: its own window shown, not the page's surface (whose
        banners are hidden: the page's note speaks there)."""
        overlay = getattr(self, 'attached_overlay', None)
        return self.isVisible() and (overlay is None or overlay.mode != 'attached')

    def warn(self, text):
        """A Warning the viewer must see though nothing plays (local_hdr: Windows HDR may have been left on), where
        can_warn says the viewer sees it: the message banner."""
        self.message_banner.show_message(text, 'warning')

    def apply_picture(self, *args):
        result = super().apply_picture(*args)
        refresh = self._match_feature()
        if refresh is not None:
            wish = (self._motion_level(), self.motion_auto, self.compare.isChecked(), self.motion_failed,
                    self.motion_cap(), self.motion_off, self.motion_slow, self.motion_fit)
            if wish != getattr(self, "_motion_wish_sent", None):
                # Motion's mode, Auto, its cap, Compare, or Motion off or slower here: the display follows (never the
                # speed)
                self._motion_wish_sent = wish
                refresh.motion_changed()
        return result

    def _screen_changed(self, _screen=None):
        super()._screen_changed(_screen)
        for feature in self.features:
            feature.screen_changed()

    def hdr_switched(self, device, on):
        """Windows took the player's request to turn HDR on or off on `device` (local_hdr): a refresh rate switched
        there may have gone back to the desktop's with it (local_refresh reads the mode again)."""
        for feature in self.features:
            feature.hdr_switched(device, on)

    def display_message(self):
        super().display_message()
        if not self._closing:
            for feature in self.features:
                feature.display_noticed()

    def _display_settled(self):
        super()._display_settled()
        if not self._closing:
            for feature in self.features:
                feature.display_settled()

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_window_state()
        self._tier_rendering_again()
        for feature in self.features:
            feature.window_shown()          # (shown where the viewer sees it: Feature.window_shown asks can_warn)
        handle = self.windowHandle()
        if handle is not None and not getattr(self, "_screen_hooked", False):
            self._screen_hooked = True
            handle.screenChanged.connect(self._screen_changed)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._keep_on_top()         # Qt's state changes may undo it
            self._refresh_window_state()
            if not self.isMinimized():
                self._tier_rendering_again()
                self._drops_restart()   # the swapchain changes
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            # Windows HDR may have been toggled (or calibrated) meanwhile; a newer release closed or turned off
            # elsewhere (the other player, the browser) meanwhile.
            self.display.maybe_reprobe()
            release_check.offer(self)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._refresh_window_state()

    def add_on_top(self, menu):
        """Always on top in a right-click menu, ticked while on."""
        entry = menu.addAction(self.key_hint("Always on top", "on_top"), self.toggle_on_top)
        entry.setCheckable(True)
        entry.setChecked(self.on_top)
        return entry

    def toggle_on_top(self):
        self.set_on_top(not self.on_top)

    def set_on_top(self, on):
        """Always on top (Shift+T, the right-click menus), remembered for the next start."""
        was, self.on_top = self.on_top, bool(on)
        if not self._apply_on_top() and self.on_top:
            self.on_top = was
            self.show_text("Always on top is not available: Windows refused it", 3000)
            return
        self.settings.setValue("window/on_top", self.on_top)
        self.show_text("Always on top" if self.on_top else "Always on top: off", 1500)

    def _keep_on_top(self):
        """Always on top again where something may have moved the window (the start, a window state change, the
        picture going between the browser's page and this window); nothing to keep while it is off."""
        if self.on_top:
            self._apply_on_top()

    def _apply_on_top(self):
        """The one writer of the window's place above the others: there while Always on top is on and the picture
        is in this window, among them otherwise (attached, the page keeps the browser's place). False when Windows
        refused it."""
        overlay = getattr(self, 'attached_overlay', None)
        return win_window.set_topmost(int(self.winId()),
                                      self.on_top and (overlay is None or overlay.mode != 'attached'))

    def show_log(self):
        """The Playback log (right-click, the error banner's Show log, the Advanced window, Show log on the
        browser page's note)."""
        self.log_window.present()

    def show_source(self):
        self.source_dialog.show()
        self.source_dialog.raise_()
        self.url.setFocus()
        self.url.selectAll()

    def toggle_theater(self):
        """T: maximise the window or restore it; in full screen, leave it for the maximised window
        (Exit full screen and F go back to the window as it was)."""
        if self.isFullScreen():
            self._was_maximized = True
            self.exit_fullscreen()
        elif self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def toggle_fullscreen(self):
        self.settings_menu.hide()
        if self.isFullScreen():
            self.exit_fullscreen()
        else:
            self._was_maximized = self.isMaximized()
            self.showFullScreen()
        self.controls.last_move = time.monotonic()

    def escape(self):
        """The Escape shortcut: cancels Up next's countdown, then leaves full screen (subclasses may give it more
        to cancel first)."""
        if self._cancel_up_next():
            return
        self.exit_fullscreen()

    def home_visible(self):
        """The YouTube player has no home page (the local player's shows while nothing is loaded)."""
        return False

    def page_playlist_changed(self):
        """What a page's playlist shows changed (page_playlist): an open menu page that shows it is drawn again, and
        Previous and Next follow it."""
        self.settings_menu.refresh_picture()
        self._update_neighbor_buttons()

    def exit_fullscreen(self):
        if self.isFullScreen():
            if getattr(self, "_was_maximized", False):
                # Windows/Qt can otherwise process the fullscreen restore's
                # WM_SIZE after showMaximized and silently lose maximization.
                self.showNormal()
                self.showMaximized()
            else:
                self.showNormal()
        self.settings_menu.hide()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls:
            source = urls[0].toLocalFile() if urls[0].isLocalFile() else urls[0].toString()
        else:
            source = event.mimeData().text()
        self.url.setText(source)
        self.open_source()
        event.acceptProposedAction()

    def _matrix_cores_known(self):
        """The device probe answered: the matrix-core decisions may differ from the DXGI names', and on
        Direct3D 11 Temporal's memory check may (an integrated GPU by Vulkan's device type)."""
        if self._closing:
            return
        if matrix_cores.vulkan_context(self._renderer()) or self.render_api() == "d3d11":
            self.apply_picture()
        if self._denoise_prewarm_pending:
            self._prewarm_denoise()

    VANISH_AT = -32000      # a window's place off every display (Windows' own for a minimised one)

    def _vanish(self):
        """Take the window off every display at once as it closes (its geometry is saved first): mpv
        and the warm-up then quit in 0.2-0.3 s (backend.close), during which the window showed and
        answered nothing. It is moved, not hidden: mpv's surface stays as it was until mpv has quit,
        as off-screen windows render (the tests' own). Never activated, never raised."""
        if os.name != "nt" or not self.isVisible():
            return
        import ctypes
        user32 = ctypes.WinDLL("user32")        # an instance of our own: argtypes set here stay here
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, wintypes.UINT]
        # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
        user32.SetWindowPos(int(self.winId()), None, self.VANISH_AT, self.VANISH_AT, 0, 0, 0x0001 | 0x0004 | 0x0010)

    def closeEvent(self, event):
        self.end_seeks()        # the viewer's seeks and frame steps end with the window
        if self._playback is not None:
            self._closing = True
            if self.preparation is not None:
                self._watch_children(self.preparation.interrupt())
            self._stop_warmups()
            if any(isinstance(child, MpvBackend) for child in self._draining):
                self._close_after_workers = True
                event.ignore()
                return
        try:
            if self.youtube_resume:
                self.youtube_resume.stop()
            self._closing = True
            if self._prepare_timer is not None:
                self._prepare_timer.stop()
            self._close_browser_features()
            self._opener.cancel()             # a file still being looked at does not open
            self._withdraw_up_next()          # nor what Up next counted down to: the countdown and its card go
            self._update_awake()              # the display may sleep again
            self._restart_timer.stop()
            self._parse_timer.stop()          # a pending parse failure: no fallback after the window is gone
            self._parse_log = None
            self.field_check.cancel()         # Deinterlacing Auto's helper mpv, if it still runs
            if hasattr(self, 'attached_overlay'):
                self.attached_overlay.close()
            # Its place is saved while it is still there; then it leaves every display before anything
            # below waits (the shader worker, a matrix-core probe, mpv's quit)
            self.settings.setValue("windowGeometry", self.saveGeometry())
            self._vanish()
            matrix_cores.forget(self._probe_listener)
            matrix_cores.shutdown()           # a probe child still running (a hung Vulkan layer)
            if self._shader_pool is not None:     # at most one generation (tens of ms) still running
                self._shader_pool.shutdown(wait=True, cancel_futures=True)
            self.controls.timer.stop()
            self.controls.close()
            self.settings_menu.close()
            self.source_dialog.close()
            if self.advanced is not None:   # None in the Local Player (no Advanced window)
                self.advanced.close()
            self.pipeline_editor.close()    # a threshold still settling is applied by its setter
            self.shader_editor.close()
            self.your_shaders.stop()        # a check cut short: its shader is checked again at the next start
            QApplication.instance().removeEventFilter(self)
            QApplication.instance().removeNativeEventFilter(self._display_filter)
            QApplication.instance().removeNativeEventFilter(self._power_filter)
            self._power_timer.stop()
            for handle in self._power_notify_held:
                quality_tiers.stop_notify(handle)
            self._power_notify_held.clear()
            self._display_timer.stop()
            for name, value in (("height", self.quality_preference), ("speed", self.speed.value()),
                                ("volume", self.volume.value())):
                self.settings.setValue(name, value)
        finally:
            try:
                if self._matrix_runner is not None:
                    self._matrix_runner.cancel()
                if self.preparation is not None:
                    self.preparation.stop()
                if self.rca_warmup is not None:
                    self.rca_warmup.stop()
            finally:
                # Whatever a step above raised: the page hears "closed" from here on, not "busy" (after the
                # settings are written: a player the switch starts now reads them), mpv quits, the sign-in
                # files go, the bridge closes.
                self.settings.sync()
                if hasattr(self, "browser_bridge"):
                    try:
                        self.browser_bridge.closing()
                    except RuntimeError:        # its sockets already gone: close() below still stops it
                        pass
                self.backend.close()
                self._release_preparation()
                if self._playback is not None:
                    self._playback.closed()
                # After mpv: a yt-dlp run that ends while closing rewrites its cookie file.
                for path in [self.signin_file, *self.signin_leftovers]:
                    signin.remove(path)
                self.signin_file, self.signin_leftovers = None, []
                if hasattr(self, "browser_bridge"):
                    self.browser_bridge.close()
                self.log_window.close()
        event.accept()

        # A browser handoff can leave the main window hidden. Closing an already
        # hidden Qt window does not emit lastWindowClosed, so explicitly quit the
        # standalone app (test/embedded PlayerWindow instances keep their loop).
        if getattr(self, '_quit_on_close', False):
            QApplication.instance().quit()


def parse_arguments(argv=None):
    """The command line: a video URL or local file, and --browser. A file whose name starts with '-'
    (a relative ``-clip.mkv``) is still the source, and an option the player does not know is left
    out: argparse would stop the player with its message on a console that pythonw does not have."""
    parser = argparse.ArgumentParser(description="Lux Acris for the browser: mpv + yt-dlp + GPU picture controls")
    parser.add_argument("source", nargs="?", default="", help="video URL or local file")
    # Launched by the native host: the first bridge message decides between
    # attached and window playback, so a framed window must not flash first.
    parser.add_argument("--browser", action="store_true", help=argparse.SUPPRESS)
    args, unknown = parser.parse_known_args(argv)
    if not args.source:
        args.source = next((a for a in unknown if a.startswith(("http://", "https://")) or os.path.isfile(a)), "")
    return args


def main():
    args = parse_arguments()
    from .config import prefetch_mpv
    prefetch_mpv()              # a checkout's mpv build checked while Qt starts (config.checkout_mpv)
    # Restore's, Deband's, Downscale's and Upscale's names kept across launches: a later launch finds a
    # shader generated before without its text (15-45 ms of Python each on the GUI thread).
    # Here, not at import: a probe importing the player never writes them
    shader_names.install()
    # Its own taskbar button, pins and name, apart from the local player in the same executable.
    from . import app_identity
    app_identity.set_process_app_id(app_identity.PLAYER_APP_ID)
    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setWindowIcon(app_icon())
    from .component_updates import start_optional_update
    journal = player_log.get(PlayerWindow.LOG_NAME).info     # why a background check did not finish
    start_optional_update(log=journal)
    from . import mpv_updates
    mpv_updates.start_optional_update(log=journal)
    window = PlayerWindow(args.source)
    window._quit_on_close = True
    release_check.start(window)     # installed builds only: new versions, once a day
    # Run from source: a pinned taskbar button starts this checkout's player, not python.
    app_identity.attach(window, app_identity.PLAYER_APP_ID, local=False)
    from .browser_bridge import BRIDGE_HELD_BY, BrowserBridge
    window.browser_bridge = BrowserBridge(window)
    window.enable_rca_warmup()
    window.enable_preparation()
    if not window.browser_bridge.listening:
        # An existing instance owns the browser connection (manual extra windows are allowed,
        # but the extension always controls that first instance), or another program holds
        # its name: a Note says another window has it (a normal state), a Warning anything else.
        refusal = window.browser_bridge.refusal
        window.message_banner.show_message(refusal, 'info' if refusal == BRIDGE_HELD_BY['own'] else 'warning')
    if args.browser and window.browser_bridge.listening:
        QTimer.singleShot(5000, lambda: None if window.isVisible() or window.browser_bridge.overlay.mode == 'attached'
                          else window.show())
    else:
        window.show()
    if not args.source and not args.browser:
        QTimer.singleShot(400, lambda: window.show_source() if not window.source and not window.loading else None)
    sys.exit(app.exec())
