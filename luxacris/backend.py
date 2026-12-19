# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Nonblocking mpv JSON IPC via Qt's Windows named-pipe support."""
import json
import os
import re
from pathlib import Path
import sys
import tempfile
import time
import uuid
from collections import deque
from contextlib import contextmanager

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal
from PySide6.QtNetwork import QLocalSocket

from .config import (GPU_SHADER_CACHE, TOGETHER_PATCH, MissingOverride, executable, renderer_arguments,
                     ytdl_raw_options)
from .display_output import OVERLAY_PROPERTIES


BOT_CHECK = ("YouTube blocked the player's video request with a sign-in/bot check. "
             "Continue in YouTube for now.")
# The failures whose own words (ytdlp.REASONS) the YouTube window says as they are: they name no place of the local
# player's menus.
SAID_AS_IS = ('private', 'geo', 'removed', 'drm', 'unsupported', 'network', 'unanswered')
# Browser sign-in's failures and a site that wants an account, which the window says for its own open with its own
# page's place (ytdlp.WINDOW_SIGNIN_PLACE); a video a page handed over runs with that page's sign-in, and keeps the
# window's words.
SIGNIN_FAILURES = ('cookies', 'container', 'profile', 'signin', 'signin_used')


def playback_error(log, file_error='unknown error', started_deno=None, opened_deno=None, names=None, copy=None,
                   signin=None):
    """The YouTube window's banner for an address it could not open: its words for a failure it knows
    (failure_words), else that it could not, the Playback log saying more."""
    return (failure_words(log, started_deno, opened_deno, names, copy, signin)
            or 'Could not open the video: ' + file_error + '. See Playback log for details.')


def failure_words(log, started_deno=None, opened_deno=None, names=None, copy=None, signin=None):
    """The YouTube window's words for a failure it knows, without URLs, credentials or a copy's path, or None: its
    banner's and an entry's of a page's playlist (MpvBackend.failure_reason), which the extension shows in YouTube's
    page. A failure whose own words name no place of the local player's (SAID_AS_IS) is said in them, and Browser
    sign-in's (SIGNIN_FAILURES) for an address the window opened itself, naming the window's own page. What the open
    ran with, recorded as it went to mpv (never the choices at failure time): ``started_deno``, the Deno mpv started
    with (MpvBackend.deno_path); ``opened_deno``, the one found when the video opened (MpvBackend.opened_deno);
    ``names``, whether its options named a Deno found since (MpvBackend.runtime_names); ``copy``, the yt-dlp it ran
    (MpvBackend.opened_copy, None when no open has gone to this mpv yet); ``signin``, the sign-in the address ran
    with (MpvBackend.opened_signin, player_source.OpenSignin: where the video came from and what it used; None
    for a file, or before any address)."""
    text = log.lower()
    from .ytdlp import override_missing
    if 'youtube-dl failed: not found or not enough permissions' in text:
        # mpv's hook found no yt-dlp at the path it was given: the player ships none, the chosen copy is not
        # there, or LUXACRIS_YT_DLP names no file (then its reason: no other yt-dlp runs in its place). Said by the
        # copy's kind, never its path (Copy.unnamed_reason).
        if copy is not None and override_missing(copy):
            return f'This video cannot play here: {copy.unnamed_reason}'
        why = f': {copy.unnamed_reason}' if copy is not None and copy.reason else ''
        return (f'yt-dlp is not installed{why}, so this video cannot play here. Download it or choose another '
                'copy in Browser setup.')
    own = signin is not None and signin.origin == 'own'
    found = youtube_failure(log, started_deno, opened_deno, names, signin.browser if signin is not None else '')
    if found and found[0] == 'runtime_override':
        return found[1]
    if found and found[0] == 'runtime':
        return ('yt-dlp needs a JavaScript runtime for this video and found none: download Deno in Browser '
                'setup, or put your own deno.exe on PATH.')
    if found and found[0] == 'runtime_later':
        return 'yt-dlp needs a JavaScript runtime for this video: Deno is there now; play the video again.'
    if found and found[0] == 'runtime_restart':
        return 'yt-dlp needs a JavaScript runtime for this video: Deno is there now; restart the player.'
    if own and found and found[0] in SIGNIN_FAILURES:
        # the window's own open, YouTube's bot check among them: the local player's words, or that the sign-in a page
        # handed over, which it ran with, did not give access
        from .ytdlp import WINDOW_SIGNIN_PLACE
        return (found[1] if found[0] != 'signin' or not signin.file else
                'The site wants you to sign in, and the sign-in your browser handed over did not give access: sign '
                f'in there, or list the site in Browser sign-in ({WINDOW_SIGNIN_PLACE}).')
    if 'confirm' in text and 'not a bot' in text:
        return BOT_CHECK
    if found and found[0] in SAID_AS_IS:
        return found[1]
    if found and found[0] == 'old':     # (--no-plugin-dirs among what a copy too old does not know)
        return 'yt-dlp may be too old for this video: update it or choose a newer copy in Browser setup.'
    return None


def youtube_failure(log, started_deno=None, opened_deno=None, names=None, browser=''):
    """ytdlp.failure's (kind, text) of an address the YouTube player could not open, by what the open ran with
    (playback_error's arguments; ``browser``: Browser sign-in's), without a copy's path, or None."""
    from .ytdlp import WINDOW_SIGNIN_PLACE, failure
    return failure(log, browser=browser, started_deno=started_deno, opened_deno=opened_deno, names=bool(names),
                   unnamed=True, place=WINDOW_SIGNIN_PLACE)


# Volume 100 is mpv's unity gain: the decoded samples reach the device bit for bit
# (measured); below it mpv applies software gain on its cubic curve (75 is -7.5 dB).
START_VOLUME = 100
PARTIAL_LIMIT = 8192   # bytes of one stderr/stdout line held for its newline (Backend._lines)
# FFmpeg's field matching (film in 3:2 pulldown, player_rate.FILM_LABEL) warns of each frame it leaves combed for its
# deinterlacer, as often as every frame on a noisy picture: only the first such line of a video is logged, the rest
# counted (Backend.still_combed), so they do not push mpv's other lines out of last_log and the Playback log.
STILL_COMBED = re.compile(rb"Parsed_fieldmatch_\d+: Frame #\d+ at \S+ is still interlaced")
# Resampling (any rate the device does not take: in shared mode Windows' mix rate,
# such as 192 kHz on an HDMI TV; and under display sync, where mpv nudges the audio
# speed to follow the display) with a long swresample filter instead of its 16-tap
# default: 512 taps, kaiser_beta=14, interpolated phases. Flat, with images and
# aliases below -134 dB, up to 21.6 kHz at 44.1 kHz in and 23.4 kHz at 48 (soxr is
# as clean there, but 0.8 dB down at 21.6 kHz), where the default droops 9 dB at
# 20 kHz and leaves images at -21 dB (measured). The cutoff acts when downsampling
# and near equal rates (display sync), where it fades the top 0.7 kHz below the
# output's Nyquist (-41 dB at 23.5 kHz at 48 kHz). swresample follows a speed
# change in place; soxr cannot, so mpv rebuilds it at every change, and with long
# audio frames (FLAC's 4608 samples) display sync then drops video frames
# (measured). Equal rates at speed 1 never insert a resampler, so bit-exact paths
# stay bit-exact.
RESAMPLER = ("--audio-swresample-o=filter_size=512,kaiser_beta=14", "--audio-resample-linear=yes",
             "--audio-resample-cutoff=0.97")


# Properties every player observes; start(observe=...) adds app-specific ones.
OBSERVED = ("video-sync", "time-pos", "duration", "pause", "sid", "media-title", "force-media-title",
            "metadata/by-key/title", "video-params",
            "hwdec-current", "paused-for-cache", "eof-reached", "container-fps",
            # Where mpv can seek (PlayerWindow.seek_toward): anywhere, or only within its cache
            "seekable", "partially-seekable",
            # Bitrate signals for Auto debanding and artifact removal:
            # mpv's measured video bitrate and the file size.
            "video-bitrate", "file-size",
            # The renderer's output format (swapchain), for dithering,
            # and its target, which RCA's compiled programs depend on.
            "video-target-params/pixelformat", "video-target-params",
            # Whether scaling runs (picture_status): the rendered video rectangle
            # and the source rectangle after video-crop.
            "osd-dimensions", "video-out-params/crop-w", "video-out-params/crop-h",
            # The transfer after the format filter: a Dolby Vision base layer with the RPU off.
            "video-out-params/gamma",
            # Whether Auto deinterlacing runs for this video, and the format after the filters: a
            # frame has gone through them (the picture rate settles, PlayerWindow.picture_rate).
            "deinterlace-active", "video-out-params/pixelformat",
            # The GPU API mpv renders with (winvk, d3d11, ...): Vulkan by default,
            # Direct3D 11 if Vulkan could not start (gpu_api, shown with its reason).
            # Vulkan also runs Double on matrix cores.
            "current-gpu-context",
            # The HDR output (display_integration, both players): the display's refresh rate
            # for the I overlay, and what mpv uses for SDR video on an HDR output
            # (display_output.SDR_PROPERTIES, which the status reads back), and the colour
            # profile it applies on SDR output (ICC_PROPERTIES: the status names it once read back).
            "display-fps", "hdr-reference-white", "inverse-tone-mapping", "gamut-mapping-mode",
            "icc-profile", "icc-profile-auto",
            # and the subtitles' white and colours it sends (Subtitles ▸ Brightness in HDR), read back
            *OVERLAY_PROPERTIES)


# Commands that move playback: a player keeps mpv's core free around them (vo-passes reads).
SEEKS = ('seek', 'frame-step', 'frame-back-step', 'revert-seek', 'sub-seek')

# The options of mpv's renderer: vo_gpu_next's two option groups (the deband and ICC options inside the first) and the
# video equalizer. The player's build (TOGETHER_PATCH) sets several in one command and its renderer takes them in one
# update, so the ones a picture change writes together go as one command (MpvBackend.picture).
RENDERER_OPTIONS = frozenset("""
    gpu-dumb-mode gamma-factor gamma-auto target-prim target-trc target-peak hdr-reference-white sdr-adjust-gamma
    treat-srgb-as-power22 target-contrast target-gamut tone-mapping tone-mapping-param inverse-tone-mapping
    tone-mapping-max-boost tone-mapping-visualize gamut-mapping-mode hdr-compute-peak hdr-peak-percentile
    hdr-peak-decay-rate hdr-scene-threshold-low hdr-scene-threshold-high hdr-contrast-recovery hdr-contrast-smoothness
    hdr-offsets hdr-trims hdr-scene-black hdr-source-gamut hdr-static-levels hdr-scene-ahead hdr-scene-ahead-time
    opengl-pbo scaler-resizes-only correct-downscaling linear-downscaling linear-upscaling sigmoid-upscaling
    sigmoid-center sigmoid-slope fbo-format dither-depth dither dither-size-fruit temporal-dither temporal-dither-period
    error-diffusion background opengl-rectangle-textures background-color background-tile-color-0
    background-tile-color-1 background-tile-size interpolation interpolation-threshold blend-subtitles glsl-shaders
    glsl-shader-opts deband deband-iterations deband-threshold deband-range deband-grain sharpen gpu-tex-pad-x
    gpu-tex-pad-y use-embedded-icc-profile icc-profile icc-profile-auto icc-cache icc-cache-dir icc-intent
    icc-force-contrast icc-3dlut-size icc-use-luma gpu-shader-cache gpu-shader-cache-dir gpu-hwdec-interop sub-hdr-peak
    sub-ass-color-space image-subs-hdr-peak image-subs-scale image-subs-scale-antiring allow-delayed-peak-detect
    border-background background-blur-radius corner-rounding interpolation-preserve next-frame-ahead lut lut-type
    image-lut image-lut-type target-lut target-colorspace-hint target-colorspace-hint-mode
    target-colorspace-hint-strict libplacebo-opts brightness saturation contrast hue gamma video-output-levels
""".split()) | {f"{scaler}{part}" for scaler in ("scale", "dscale", "cscale", "tscale")
                for part in ("", "-param1", "-param2", "-blur", "-taper", "-wparam", "-wtaper", "-clamp", "-radius",
                             "-antiring", "-window")}


# mpv's output when its GPU device is gone: a display-driver reset (TDR) or a removed GPU.
# libplacebo marks the device failed and mpv keeps running without a picture; it cannot
# create a new device itself. Lower case.
DEVICE_LOST = ('device lost', 'vk_error_device_lost', 'dxgi_error_device_removed',
               'dxgi_error_device_hung', 'dxgi_error_device_reset')
# Only the renderer's own messages count ("[vo/gpu-next/libplacebo] Device lost!"): a file
# name or yt-dlp output can contain the words, and a component that says it is resetting
# ("Direct3D device lost! Resetting.") recovers by itself.
RENDERER_MODULES = re.compile(r'^\[(?:vo|libplacebo)[/\]]', re.I)


def device_lost(line):
    """Whether a line of mpv's output says its GPU device was lost for good."""
    text = line.strip().lower()
    return (bool(RENDERER_MODULES.match(text)) and 'resetting' not in text
            and any(marker in text for marker in DEVICE_LOST))


class MpvBackend(QObject):
    ready = Signal()
    event = Signal(dict)
    # Fatal/playback failures. A rejected individual command (for example a
    # seek while a stream is still opening) is reported via command_error so
    # it can be shown without ending the browser's playback session.
    error = Signal(str)
    command_error = Signal(str)
    seek_sent = Signal(int, str)    # request id and command, including frame steps
    diagnostic = Signal(str)
    # Raw private output is needed only by the window's renderer-failure handler.
    # Its replacement goes straight to the log, outside the renderer-failure parser.
    private_diagnostic = Signal(str)
    apart = Signal(str)
    stopped = Signal()
    # The process has exited after close() or quit_later().
    released = Signal()
    # mpv said its GPU device was lost (DEVICE_LOST); once per process. Its line is the argument.
    renderer_lost = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.session = None
        self.idle_callbacks = []
        self.process = QProcess(self)
        self.socket = QLocalSocket(self)
        self.retry = QTimer(self)
        # Poll quickly for mpv's pipe: connection latency directly delays the
        # first loadfile (and therefore the first frame) after startup.
        self.retry.setInterval(25)
        self.retry.timeout.connect(self._connect)
        self.socket.connected.connect(self._connected)
        self.socket.readyRead.connect(self._read)
        self.process.readyReadStandardError.connect(self._stderr)
        self.process.readyReadStandardOutput.connect(self._stdout)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._process_error)
        self.buffer = bytearray()
        self.lines = deque()
        self.dispatch = QTimer(self)
        self.dispatch.setInterval(0)
        self.dispatch.timeout.connect(self._dispatch)
        self.pending = {}
        self.request_id = 0
        # The renderer's options of the picture change being made (picture, set) and how deep its changes nest; whether
        # this mpv sets them together (TOGETHER_PATCH: set-options), read at start
        self._picture_wanted, self._picture_depth = {}, 0
        self.options_together = False
        self.ytdl_extracted = False      # None while the current web file's extraction result is outstanding
        self.first_track_request = None   # the list requested at file-loaded for the current file
        self.last_seek = 0.0     # time.monotonic() of the last seek or frame step sent to mpv
        self.attempts = 0
        self.closing = False
        self.last_log = ""
        # mpv's lines of the file playing, from its log in order with its events (start-file starts it): what a
        # failure of that file reads (failure_log). mpv's output pipe can run ahead of its events, so last_log
        # can already hold the next entry's lines when an entry of a page's playlist ends.
        self.file_log = ""
        self.still_combed = 0    # field matching's frames left combed this video (STILL_COMBED), the first logged
        self._partial = {}       # stream -> the end of mpv's last read, a line not yet complete
        self.endpoint = ""
        # mpv could not be started or has exited; no later ready() will follow.
        self.failed = False
        # Playlist-entry tracking identifies file-loaded/end-file events that
        # belong to a file replaced by a newer loadfile (fast video switching).
        # After a private load the two untagged terminal pipes can contain that file's
        # bytes for the life of this process. Use its ordered IPC diagnostics instead.
        self.ipc_level = "no"
        self.last_load_private = False
        self.after_idle = None
        self.ipc_diagnostics = False
        self.private_requests = set()
        self.load_request = None
        self.load_entry = None
        self.current_entry = None
        # The entries mpv expanded the loaded address into (a page's playlist, design 11.31): mpv
        # opens them itself, so their events are the loaded file's, not stale ones.
        self.expanded = set()
        self.web = True
        self.observed = OBSERVED
        self.was_ready = False   # this process connected (a later exit is a crash, not a failed start)
        self.mpv_path = None     # the executable of the current process (an mpv security update or the installer's)
        # A source checkout's: which mpv runs and why, as said when it started (mpv_updates.checkout_text); the I
        # overlay reads it, so its line keeps the reason the start had. None in an installed player.
        self.mpv_text = None
        self._lost = False       # renderer_lost was emitted for this process
        self._framed = False     # this process showed its first frame (playback-restart)
        self._update_failed = False   # this process was an mpv security update that failed to start
        # Which mpv process this is: restart() starts the next one. A trigger (a loss line,
        # an exit) is read while its own process is current, so the owner can tell a new
        # process's loss from the one that caused a restart (PlayerWindow._restart_mpv).
        self.generation = 0
        self._restarting = False
        self._restart_start = None
        self._exit_wait = QTimer(self)
        self._exit_wait.setSingleShot(True)
        self._exit_wait.timeout.connect(self._restart_stuck)
        self._start_args = None
        # recover(reason) -> bool: called when a process that was ready exits unexpectedly;
        # True means the owner restarts it, so no error is emitted (PlayerWindow).
        self.recover = None
        # restart_owned() -> bool: the owner has a restart of its own pending (PlayerWindow), so
        # a failed mpv security update does not start a second one (_fall_back).
        self.restart_owned = lambda: False
        # A logging.Logger for the persistent player log (luxacris.player_log), or None.
        self.journal = None
        self.privacy = None   # the owning window’s PlaybackJournal, if there is one

    @property
    def connected(self):
        return self.socket.state() == QLocalSocket.LocalSocketState.ConnectedState

    def start(self, window_id: int, extra=(), web=True, observe=(), ytdl=None, ytdl_path=None):
        """Start mpv in `window_id` with `extra` arguments last. `web` is the
        browser player: yt-dlp extraction and its metadata (storyboards, chapters,
        qualities). `ytdl` (default: `web`) enables yt-dlp extraction alone, for
        web addresses opened in the local player; `ytdl_path` the yt-dlp its hook
        runs (default: the copy both players run, luxacris.ytdlp.chosen; always a path, so the hook never
        searches for another: with none, one that does not exist); `observe` adds
        properties to OBSERVED."""
        ytdl = web if ytdl is None else ytdl
        try:
            renderer = renderer_arguments()
        except ValueError as exc:
            self.failed = True
            self.error.emit(str(exc))
            return
        try:
            mpv = executable("mpv")
        except MissingOverride as exc:      # LUXACRIS_MPV names no file, or a checkout lacks its build (MissingBuild)
            self.failed = True
            self.error.emit(str(exc))
            return
        if not mpv:                         # only an installed player finds none: a checkout raises MissingBuild
            self.failed = True
            self.note("Player: mpv was not found in this installation")
            self.error.emit("The video renderer (mpv) is missing from this installation. Reinstall the players.")
            return
        from .vulkan_loader import problem as loader_problem
        problem = loader_problem(mpv)       # an old or damaged Vulkan loader of Windows': mpv could not start at all
        if problem:
            self.failed = True
            self.note(f"Player: {problem}")
            self.error.emit(problem)
            return
        if not getattr(sys, "frozen", False) and mpv != self.mpv_path:
            # A source checkout runs its own mpv build (luxacris.config.checkout_mpv) or LUXACRIS_MPV's: which, said
            # once (an installed player's line is the I overlay's, mpv_updates)
            from .mpv_updates import checkout_text
            self.mpv_text = checkout_text(mpv)
            self.note(f"Player: {self.mpv_text}")
        self.mpv_path = mpv
        self._framed = self._update_failed = False
        from . import mpv_build
        self.options_together = mpv_build.carries(mpv, TOGETHER_PATCH)
        self.web = web
        self.observed = tuple(dict.fromkeys((*OBSERVED, *observe)))
        self._start_args = (window_id, tuple(extra), web, tuple(observe), ytdl, ytdl_path)
        try:
            # mpv makes only the last folder of --gpu-shader-cache-dir: with its parent missing it kept no
            # program at all and compiled every one again for each new output (Direct3D 11's FXC: seconds
            # each; measured with a cache folder under a missing one).
            GPU_SHADER_CACHE.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass                # mpv runs without its disk cache then, as it would have
        name = f"luxacris-{uuid.uuid4().hex}"
        self.endpoint = (rf"\\.\pipe\{name}" if os.name == "nt"
                         else str(Path(tempfile.gettempdir()) / name))
        args = ["--no-config", "--idle=yes", "--keep-open=yes", "--force-window=yes",
                f"--wid={window_id}", f"--input-ipc-server={self.endpoint}",
                *renderer, "--osc=no",
                "--input-default-bindings=no", "--input-vo-keyboard=no",
                "--input-terminal=no", "--terminal=yes", "--load-scripts=no",
                # mpv's own Windows media session (on by default) would show an
                # "mpv" entry in the media flyout whose buttons do nothing here
                # (input bindings are off); helper mpvs must not register one either.
                "--media-controls=no",
                # The player keeps the display awake while a video plays (PlayerWindow._update_awake,
                # win_window.keep_awake): one owner of the state, which tests can check.
                "--stop-screensaver=no",
                "--audio-pitch-correction=yes", f"--volume={START_VOLUME}", *RESAMPLER, "--sub-auto=fuzzy",
                "--slang=en,eng", "--msg-level=all=warn,ytdl_hook=info",
                # --no-config leaves mpv without a shader cache; generated shaders
                # compile once per GPU and API (RCA: ~1.4 s on Vulkan, ~30 s through
                # FXC on Direct3D 11).
                "--gpu-shader-cache=yes", f"--gpu-shader-cache-dir={GPU_SHADER_CACHE}"]
        env = QProcessEnvironment.systemEnvironment()
        if ytdl:
            args += ["--ytdl=yes", f"--ytdl-raw-options={ytdl_raw_options()}"]
            if ytdl_path is None:
                from .ytdlp import chosen
                ytdl_path = chosen().hook_path
            self.ytdl_path = ytdl_path
            # A separate argument avoids shell quoting and comma-separated list escaping.
            args.append(f"--script-opts-append=ytdl_hook-ytdl_path={ytdl_path}")
            # yt-dlp's JavaScript runtime for sites that need one: a checkout's .tools\deno (the
            # user's own Deno is on the PATH mpv inherits; luxacris.ytdlp.deno_folder).
            from .ytdlp import deno as find_deno, deno_folder
            found = find_deno()
            deno = deno_folder(found)
            # The Deno this mpv has: a later one is named to yt-dlp for each page (ytdlp.runtime_options).
            self.deno_path, self.opened_deno, self.runtime_names, self.opened_copy = found.path, None, None, None
            if deno:
                env.insert("PATH", str(deno) + os.pathsep + env.value("PATH"))
        else:
            self.ytdl_path = None
            self.deno_path, self.opened_deno, self.runtime_names, self.opened_copy = '', None, None, None
            args.append("--ytdl=no")
        args += list(extra)
        self.process.setProcessEnvironment(env)
        generation = self.generation
        self.process.start(mpv, args)
        # On Windows a program that cannot start is reported inside start() (_process_error): its
        # reason is the error, so no wait for a pipe follows, and an mpv security update's fall-back
        # has started the installed mpv by then (a new generation, with its own wait).
        if self.failed or self.generation != generation or (
                self.process.state() == QProcess.ProcessState.NotRunning):
            return
        from . import child_jobs
        child_jobs.contain_mpv(self.process.processId())     # it ends with the player, a crash included
        from .vulkan_loader import note as loader_note
        loader = loader_note(mpv)        # the mpv build's own Vulkan loader, where Windows has none
        self._journal("mpv started: " + " ".join(renderer) + (f" · {loader}" if loader else ""))
        self.retry.start()

    RESTART_EXIT_S = 10     # a process stuck in the driver after a reset: give up after this

    def restart(self, start=None):
        """A new mpv process in the same window: the old one is killed (it may live on without
        a GPU device) and ready() follows again once the new one is connected. `start` starts
        it (the owner rebuilds its arguments, which can have changed since the first start);
        by default the first start's arguments are used again. The owner restores what played
        (PlayerWindow._ready). Never blocks: a process that has not exited yet is waited for
        through finished(), and one that does not exit within RESTART_EXIT_S is an error."""
        if self._start_args is None and start is None:
            return
        self._restart_start = start or (lambda: self.start(*self._start_args))
        self._restarting = True       # the old process's finished() is not an exit to report
        self.retry.stop()
        self.dispatch.stop()
        self.socket.abort()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self._journal("restarting mpv: waiting for the old process to exit")
            self.process.kill()
            self._exit_wait.start(int(self.RESTART_EXIT_S * 1000))
            return                    # _finished() continues with _start_new()
        self._start_new()

    def _start_new(self):
        self._exit_wait.stop()
        self._restarting = False
        start, self._restart_start = self._restart_start, None
        if start is None:
            return
        self.buffer, self.lines, self.pending, self._partial = bytearray(), deque(), {}, {}
        self.attempts, self.failed, self.closing = 0, False, False
        self.ipc_diagnostics = self.last_load_private = False
        self.after_idle = None
        self.private_requests.clear()
        self.load_request = self.load_entry = self.current_entry = None
        self.expanded = set()
        self.was_ready = self._lost = False
        self.last_log = self.file_log = ""
        self.generation += 1
        self._journal("restarting mpv")
        start()

    def _restart_stuck(self):
        if not self._restarting or self._restart_start is None:
            return
        self._restart_start = None
        self._restarting = False
        self.failed = True
        self.closing = True           # its late exit, if any, is not a crash to recover from
        self._journal("the old mpv did not exit; not restarting")
        self.error.emit(f"The video renderer (mpv) did not exit within {self.RESTART_EXIT_S} s, so it "
                        "could not be restarted. Restart the player.")

    def cancel_restart(self):
        """The owner stopped a restart that has not started its new mpv yet."""
        self._restart_start = None
        self._exit_wait.stop()

    def _connect(self):
        self.attempts += 1
        if self.connected:
            self.retry.stop()
        elif self.attempts > 400:
            self.retry.stop()
            if self._fall_back("no answer within 10 seconds"):
                return
            self.failed = True
            self.note("Player: mpv did not answer within 10 seconds")
            self.error.emit("The video renderer did not answer within 10 seconds. Restart the player.")
            self.process.kill()
        elif self.socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            self.socket.connectToServer(self.endpoint)

    def _connected(self):
        self.retry.stop()
        self.was_ready = True
        from . import mpv_updates
        mpv_updates.started(self.mpv_path, "connect")
        for index, prop in enumerate(self.observed):
            self.command("observe_property", index, prop)
        self.ready.emit()

    def command(self, *args):
        return self._send(args)

    def command_now(self, *args):
        """command() written at once, ahead of the commands that wait for the renderer to stop (a GPU preparation)
        or for idle after a private video: an answer mpv waits for, which holds it until it comes (an entry of a page's
        playlist, page_playlist.PagePlaylistFeature), and carries nothing of a private video."""
        return self._send(args, during_load=True, now=True)

    def when_idle(self, callback):
        """Notify after mpv acknowledges the stop, including when it was already idle."""
        if self.socket.state() != QLocalSocket.LocalSocketState.ConnectedState:
            callback()
            return
        self.idle_callbacks.append(callback)
        if len(self.idle_callbacks) == 1:
            self.command('observe_property', len(self.observed) + 1, 'idle-active')

    def _idle_confirmed(self):
        callbacks, self.idle_callbacks = self.idle_callbacks, []
        for callback in callbacks:
            callback()

    def command_async(self, *args):
        """command() that mpv runs without blocking its core (screenshot-to-file,
        slow commands); the reply carries the request id when it has finished."""
        return self._send(args, {"async": True})

    def _send(self, args, extra=None, *, during_load=False, now=False):
        if not self.connected:
            return None
        if self._picture_wanted:
            self._send_picture()        # what a picture change wrote before this reaches mpv before it
        if args[0] == "request_log_messages":
            self.ipc_level = args[1]
        if args[0] == "loadfile" and self.privacy and self.privacy.private_video and self.ipc_level == "warn":
            self.command("request_log_messages", "info")    # yt-dlp's ordinary info lines, too
        self.request_id += 1
        request = self.request_id
        self.pending[request] = args
        if self.privacy and self.privacy.private_video:
            self.private_requests.add(request)
            if args[0] == "loadfile":
                self.ipc_diagnostics = True
        if args[0] in SEEKS:
            self.last_seek = time.monotonic()
            self.seek_sent.emit(self.request_id, args[0])
        if args[0] == "loadfile":
            self.load_request, self.load_entry = request, None
            self.expanded = set()
        payload = json.dumps({"command": args, "request_id": request, **(extra or {})}) + "\n"
        packet = payload.encode("utf-8")
        if self.session is None or during_load:
            self._write_command(request, args[0], packet, now)
        else:
            self.session.packet(request, args, lambda: self._write_command(request, args[0], packet))
        return request

    def _write_command(self, request, command, packet, now=False):
        # Log events have no entry ID. Even a failed file's warnings can arrive after
        # start-file for its successor. At the private-to-ordinary boundary wait for
        # idle and replace mpv's log subscription before sending the ordinary commands.
        # A hook that writes new output after that boundary still supplies no entry ID.
        private = request in self.private_requests
        if self.after_idle is not None and not now:
            if command == "stop":
                self.load_request = None
            self.after_idle.append((request, command, packet))
        elif command == "loadfile" and self.last_load_private and not private:
            self._send(("stop",), during_load=True)
            self.command("observe_property", len(self.observed), "idle-active")
            self.after_idle = [(request, command, packet)]
        else:
            if command == "loadfile":
                self.last_load_private = private
                if self.privacy:
                    self.privacy.crash_span(private or bool(self.privacy.private_video))
            self.socket.write(packet)

    def _idle_after_private(self):
        waiting, self.after_idle = self.after_idle, None
        self.last_load_private = False
        self.command("unobserve_property", len(self.observed))
        level = self.ipc_level
        self.command("request_log_messages", "no")
        self.command("request_log_messages", level)
        for request, command, packet in waiting:
            if command == "loadfile" and request != self.load_request:
                self.pending.pop(request, None)
                self.private_requests.discard(request)
            else:
                self._write_command(request, command, packet)

    def set(self, prop, value):
        """Set a property. One of the renderer's options (RENDERER_OPTIONS) goes with the ones written next to it in
        the picture change it is set in (picture); else, or on a build without set-options (options_together), at
        once."""
        if prop not in RENDERER_OPTIONS or not self.options_together:
            return self.command("set_property", prop, value)
        self._picture_wanted[prop] = value
        if not self._picture_depth:
            self._send_picture()
        return None

    @contextmanager
    def picture(self):
        """A picture change: what it writes, in the changes it makes (nested ones join it), reaches mpv in the order
        written, and the renderer's options it writes with nothing else between them go as one command (_send_picture),
        so the renderer never draws part of them."""
        self._picture_depth += 1
        try:
            yield
        finally:
            self._picture_depth -= 1
            if not self._picture_depth:
                self._send_picture()

    def _send_picture(self):
        """The renderer's options collected (set) as one command: one alone as set_property; several as set-options,
        which mpv sets all or none of and its renderer takes in one update. Nothing goes while closing."""
        options, self._picture_wanted = self._picture_wanted, {}
        if not options or self.closing:
            return
        if len(options) == 1:
            self.command("set_property", *next(iter(options.items())))
        else:
            self.command("set-options", options)

    def _read(self):
        if self.closing:
            self.socket.readAll()   # quitting: nothing it says is acted on
            return
        self.buffer.extend(bytes(self.socket.readAll()))
        # Split once: repeatedly copying the remaining buffer is quadratic for
        # bursts of large track-list messages (caption-rich YouTube videos).
        lines = self.buffer.split(b"\n")
        self.buffer = lines.pop()
        self.lines.extend(lines)
        if self.lines:
            self.dispatch.start()

    def _dispatch(self):
        # Bound work per Qt turn so IPC bursts cannot starve input or repaint.
        properties = {}
        for _ in range(min(32, len(self.lines))):
            line = self.lines.popleft()
            # mpv passes strings through as the file has them (a tag or track title in a legacy
            # 8-bit encoding is not UTF-8): such a byte is replaced, and the message still counts.
            try:
                message = json.loads(bytes(line).decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            if (message.get("event") == "property-change"
                    and message.get("id") == len(self.observed) + 1 and message.get("name") == "idle-active"):
                if self.idle_callbacks and message.get("data") is True:
                    self.command("unobserve_property", len(self.observed) + 1)
                    self._idle_confirmed()
                continue
            if (self.after_idle is not None and message.get("event") == "property-change"
                    and message.get("name") == "idle-active" and message.get("data") is True):
                self._idle_after_private()
                continue
            request = message.get("request_id")
            args = self.pending.pop(request, None)
            private_request = request in self.private_requests
            self.private_requests.discard(request)
            if request is not None and request == self.load_request:
                data = message.get("data")
                self.load_request = None
                self.load_entry = data.get("playlist_entry_id") if isinstance(data, dict) else None
            if message.get("event") == "playback-restart" and not self._framed:
                self._framed = True
                from . import mpv_updates
                mpv_updates.started(self.mpv_path, "frame")
            if message.get("event") == "start-file":
                self.first_track_request = None
                self.file_log = ""      # each file's own lines: an entry of a page's playlist after another's
                self.current_entry = message.get("playlist_entry_id")
                if self.load_request is None and self.current_entry in self.expanded:
                    self.load_entry = self.current_entry     # an entry of the loaded page's playlist
            elif message.get("event") in ("file-loaded", "end-file") and self._stale(message):
                # Belongs to a file that a newer loadfile already replaced.
                # Applying it would mark the new video loaded (or failed) early.
                continue
            if message.get("event") == "log-message":
                self._file_line(message)
            if message.get("event") == "log-message" and self.ipc_diagnostics:
                if self.current_entry is None or self.current_entry != self.load_entry or self.load_request is not None:
                    continue    # a replaced file, or between the request and its entry
                level, prefix = message.get("level"), message.get("prefix")
                if not self.last_load_private and (level in ("warn", "error", "fatal") or
                                                   (level == "info" and prefix == "ytdl_hook")):
                    self._output(f"[{prefix}] {message['text']}".encode("utf-8"))
            if message.get("event") == "end-file" and message.get("reason") == "redirect":
                self._expand(message)
            if message.get("event") == "file-loaded":
                self.first_track_request = self.command("get_property", "track-list")
            elif args and args[0] in ("sub-add", "audio-add", "sub-remove", "audio-remove"):
                self.command("get_property", "track-list")
            if message.get('event') == 'file-loaded' and self.web:
                self.ytdl_extracted = None
                self.command('get_property', 'user-data/mpv/ytdl/json-subprocess-result')
            if args == ('get_property', 'user-data/mpv/ytdl/json-subprocess-result'):
                # Reuse extraction metadata; no second HTTP lookup. Local files
                # and older mpv builds can legitimately lack this property.
                from .subtitles import original_audio_language
                from .storyboards import storyboard
                from .chapters import chapters
                from .config import qualities
                from .rca.auto import declared_video_bitrate
                from . import youtube_audio
                try:
                    result = message.get('data') or {}
                    info = json.loads(result.get('stdout', '{}'))
                    preview = {'video': info.get('id'),
                               'live': info.get('is_live') is True or info.get('live_status') == 'is_live',
                               'recorded': info.get('live_status') in ('not_live', 'was_live', 'post_live')
                               or info.get('is_live') is False and not info.get('live_status')}
                except (ValueError, TypeError, AttributeError):
                    preview = None
                source_language = ''
                if preview is not None:
                    try:
                        source_language = original_audio_language(info)
                        preview.update(storyboard=storyboard(info), chapters=chapters(info),
                                       qualities=qualities(info), bitrate=declared_video_bitrate(info),
                                       audio=youtube_audio.tracks(info),
                                       # its own caption tracks' codes (the rest are its automatic captions)
                                       own_captions=list(info['subtitles']) if isinstance(info.get('subtitles'), dict)
                                       else [])
                    except (ValueError, TypeError, AttributeError):
                        pass
                if self.first_track_request is not None and request >= self.first_track_request:
                    self.ytdl_extracted = preview is not None and bool(info) and result.get('status') == 0
                self.event.emit({'event':'property-change', 'name':'source-language', 'data':source_language})
                self.event.emit({'event':'property-change', 'name':'storyboard', 'data':preview})
                continue
            # This file's lists only: an outgoing file's subtitle add can still have a track-list
            # reply in flight after the next file loads (mpv answers in the order it was asked).
            if (args == ("get_property", "track-list") and "data" in message
                    and self.first_track_request is not None and request >= self.first_track_request):
                self.event.emit({"event": "property-change", "name": "track-list", "data": message["data"]})
            # estimated-vf-fps (Auto artifact removal's frame rate of last resort)
            # is unavailable until frames are timed; the player asks again later.
            if message.get("error", "success") != "success" and args != ("get_property", "estimated-vf-fps"):
                command = args[:1] if private_request else args[:2] if args else 'command'
                if args and args[0] == "set-options":
                    # a picture change mpv refused as a whole (none of it set): the option it named
                    command = (args[0], (message.get("data") or {}).get("refused"))
                if args and args[0] in ('af', 'vf') and len(args) > 2 and str(args[2]).startswith('@'):
                    # a filter of ours, named by its label (no address in it): its owner takes a refusal
                    # (PlayerWindow._error, Feature.filter_refused)
                    command = (*args[:2], str(args[2]).split(':', 1)[0])
                self.command_error.emit(f"mpv: {message['error']} ({command})")
            if message.get("event") == "property-change":
                properties[message.get("name")] = message
            else:
                for update in properties.values():
                    self.event.emit(update)
                properties.clear()
                self.event.emit(message)
        for update in properties.values():
            self.event.emit(update)
        if not self.lines:
            self.dispatch.stop()

    def _expand(self, message):
        """The loaded address (or an entry of it) was replaced by a playlist: mpv's
        playlist_insert_id and playlist_insert_num_entries name the entries it inserted. Pass their ids in order."""
        first, count = message.get("playlist_insert_id"), message.get("playlist_insert_num_entries")
        if isinstance(first, int) and isinstance(count, int) and 0 < count <= 100000:
            inserted = list(range(first, first + count))
            self.expanded.update(inserted)
            message["inserted_ids"] = inserted

    def _stale(self, message):
        # mpv answers loadfile before emitting the new file's events, so an
        # event received while the reply is outstanding predates that loadfile.
        if self.load_request is not None:
            return True
        if self.load_entry is None:
            return False  # Older mpv without entry ids: keep previous behavior.
        entry = message.get("playlist_entry_id") if message.get("event") == "end-file" else self.current_entry
        return entry != self.load_entry

    def note(self, message, *quoted):
        """A line of the player's own in the Playback log (e.g. the GPU API fallback). ``quoted``: what it quotes of
        mpv's or yt-dlp's own words, put in its ``{}``s: they can name a private session's video, so the privacy
        filter, their one owner here, hides them there (<hidden>), as it hides mpv's own lines."""
        if quoted:
            message = message.format(*(self.privacy.text(str(q), '<hidden>') if self.privacy else str(q)
                                       for q in quoted))
        self._log(message.encode('utf-8'), player=True)

    def note_apart(self, message):
        """A line of the player's own in the Playback log and the persistent log (`apart`) that stays out of
        last_log, whose 6000 characters this file's error messages and Save diagnostics' mpv warnings read, and
        out of `diagnostic`, whose listeners read mpv's lines: the drop record, which can be many lines and can
        hold another program's file name."""
        message = str(message).strip()
        if message:
            self._journal(message)
            self.apart.emit(message)

    def _log(self, data, keep=True, *, player=False):
        message = bytes(data).decode("utf-8", errors="replace").strip()
        if message:
            if keep:
                self.last_log = (self.last_log + "\n" + message)[-6000:]
            line = self.privacy.text(message) if self.privacy and not player else message
            self._journal(line)
            if line != message:
                self.private_diagnostic.emit(message)
                self.apart.emit(line)
            else:
                self.diagnostic.emit(message)

    def _journal(self, message):
        if self.journal is not None:
            from .player_log import scrub
            for line in message.splitlines():
                self.journal.info(scrub(line))

    def _lines(self, stream, data, final=False):
        """mpv's output as whole lines: a read can end anywhere, even mid-line (libplacebo
        writes a compile log line by line), so the rest of a line is held until the read that
        completes it, or until mpv is done (final)."""
        data = self._partial.pop(stream, b"") + bytes(data)
        if not final:
            cut = data.rfind(b"\n") + 1
            data, rest = data[:cut], data[cut:]
            if len(rest) > PARTIAL_LIMIT:
                data, rest = data + rest, b""   # no newline coming: don't hold it forever
            if rest:
                self._partial[stream] = rest
        self._output(data, terminal=True)

    def _output(self, data, *, terminal=False):
        if not self._lost and not self.closing and not self._restarting:
            # Only mpv's own output: the player's notes (note()) never count.
            lost = next((line for line in bytes(data).decode("utf-8", errors="replace").splitlines()
                         if device_lost(line)), None)
            if lost is not None:
                self._lost = True
                if not self._framed:
                    # An mpv security update that loses its device before its first frame is
                    # not run again this session (the owner's restart starts the installed one).
                    self._failed_update("its GPU device was lost before the first frame", "frame")
                detail = "GPU device lost" if terminal and self.ipc_diagnostics else lost.strip()
                self.renderer_lost.emit(detail)
        # A private file can use terminal warnings immediately (failure_message drains
        # them before classifying a failed open). A mixed process can never contribute
        # terminal text to an ordinary file, even if a partial line ends much later.
        if not terminal or not self.ipc_diagnostics or (self.last_load_private and self.privacy.private_video):
            self._log(self._combed_left_out(data))

    def _combed_left_out(self, data):
        """mpv's lines without field matching's per-frame warnings (STILL_COMBED) after the video's first."""
        if b"is still interlaced" not in data:
            return data
        kept = []
        for line in bytes(data).splitlines(keepends=True):
            if STILL_COMBED.search(line):
                self.still_combed += 1
                if self.still_combed > 1:
                    continue
            kept.append(line)
        return b"".join(kept)

    def _stderr(self, final=False):
        self._lines("stderr", self.process.readAllStandardError(), final)

    def failure_message(self, file_error='unknown error'):
        return playback_error(self.failure_log(), file_error, getattr(self, 'deno_path', None),
                              getattr(self, 'opened_deno', None), getattr(self, 'runtime_names', None),
                              getattr(self, 'opened_copy', None), getattr(self, 'opened_signin', None))

    def failure_reason(self):
        """Why the file that could not open failed, as a reason the window quotes (an entry of a page's playlist: its
        row and the picture): its words for a failure it knows (failure_words), else yt-dlp's own as the local player
        quotes them (ytdlp.said), which a private session's say nothing of; None when nothing is known."""
        from .ytdlp import said
        log = self.failure_log()
        words = failure_words(log, getattr(self, 'deno_path', None), getattr(self, 'opened_deno', None),
                              getattr(self, 'runtime_names', None), getattr(self, 'opened_copy', None),
                              getattr(self, 'opened_signin', None))
        if words is None:
            words = said(log)
            if words and self.privacy is not None:
                words = self.privacy.text(words, None)
        return words

    def _file_line(self, message):
        """A line of mpv's log (the level the window asked: log_messages_level) for file_log: its warnings and
        errors, and its ytdl hook's lines (yt-dlp's own words among them)."""
        level, prefix = message.get("level"), message.get("prefix")
        if level in ("warn", "error", "fatal") or prefix == "ytdl_hook":
            line = f"[{prefix}] {str(message.get('text') or '').rstrip()}"
            self.file_log = (self.file_log + "\n" + line)[-6000:]

    def failure_log(self):
        """mpv's lines of the file that could not open or play, which its failure reads (playback_error, ytdlp.failure):
        its own from mpv's log, which the window asks for (file_log, empty when mpv said nothing of it), else mpv's
        latest output (last_log)."""
        self._read_output()
        return self.file_log if self.ipc_level != "no" else self.last_log

    def _read_output(self):
        # IPC can deliver end-file before Qt dispatches the process output signal. While mpv
        # still runs (idle after a failed file), a held part line may yet be completed.
        final = self.process.state() == QProcess.ProcessState.NotRunning
        self._stdout(final=final)
        self._stderr(final=final)

    def _stdout(self, final=False):
        self._lines("stdout", self.process.readAllStandardOutput(), final)

    def _process_error(self, error):
        if not self.closing and error == QProcess.ProcessError.FailedToStart:
            self.retry.stop()
            if self._fall_back("it could not be started"):
                return
            self.failed = True
            self.note("Player: mpv could not start: {}", self.process.errorString())
            self.error.emit("The video renderer (mpv) could not start. Reinstall the players, or restart the PC.")

    def _finished(self, code, status):
        self._stdout(final=True)
        self._stderr(final=True)
        crashed = status == QProcess.ExitStatus.CrashExit
        self._journal(f"mpv exited (code {code}{', crashed' if crashed else ''})")
        if self.session is not None:
            self.session.closed()
        self._idle_confirmed()
        if self._restarting:
            if self._restart_start is not None:
                self._start_new()
                return
            self._restarting = False  # cancelled while the old process was exiting: a plain exit
        self.retry.stop()
        self.socket.abort()
        self.pending.clear()
        self.stopped.emit()
        if not self.closing:
            if self.was_ready and not self._framed:
                # Answered, then exited before its first frame: an mpv security update is not
                # run again this session; the owner's recovery restarts the installed mpv.
                if self._failed_update(f"exit code {code} before the first frame", "frame") and (
                        self.recover is None):
                    self._journal("the mpv security update stopped before its first frame; starting the installed mpv")
                    self.restart()
                    return
            if self.was_ready and self.recover is not None and self.recover(
                    f"mpv stopped unexpectedly (exit code {code})"):
                return
            if not self.was_ready and self._fall_back(f"exit code {code} before it answered"):
                return
            self.failed = True
            self.error.emit(f"The video renderer stopped (exit code {code}). Restart the player.")
            return
        if os.name != "nt" and self.endpoint:
            Path(self.endpoint).unlink(missing_ok=True)
        self.released.emit()

    def _fall_back(self, reason):
        """An mpv security update did not start: start the installer's mpv instead (the update
        records the failure and config.executable returns the installed one from now on). When
        this process's GPU device loss already scheduled the owner's restart, that one starts the
        installed mpv; a second restart would only spend the owner's restart budget. True when
        handled; False for the installer's own mpv, whose failure is reported as before."""
        if self.closing or self._start_args is None:
            return False
        if self.restart_owned():
            return self._failed_update(reason, strike=False)
        if not self._failed_update(reason):
            return False
        self._journal(f"the mpv security update did not start ({reason}); starting the installed mpv")
        self.restart()
        return True

    def _failed_update(self, reason, stage="connect", strike=True):
        """True when this process is (or was, before an earlier failure) an mpv security update that
        did not get to its first frame: mpv_updates.failed records it once per process."""
        from . import mpv_updates
        if mpv_updates.failed(self.mpv_path, reason, stage, strike):
            self._update_failed = True
        return self._update_failed

    def close(self):
        self.cancel_restart()
        self.closing = True
        self.retry.stop()
        self.dispatch.stop()
        if self.connected:
            self.command("quit")
            self.socket.flush()
        if not self.process.waitForFinished(1500):
            self.process.kill()
            self.process.waitForFinished(1500)
        self.socket.abort()
        if os.name != "nt" and self.endpoint:
            Path(self.endpoint).unlink(missing_ok=True)

    QUIT_MS = 3000

    def quit_later(self, kill_ms=QUIT_MS):
        """close() without waiting: ask mpv to quit and return at once; released
        follows when the process has exited, and mpv is killed if it has not
        quit within kill_ms. For helper mpvs (the shader warm-up): tearing a
        renderer down takes 0.1-0.2 s, and close() would block the GUI thread
        meanwhile, so the player's keys and controls would stall (an arrow-key
        seek pressed then ran late)."""
        self.cancel_restart()
        self.closing = True
        self.retry.stop()
        self.dispatch.stop()
        if self.process.state() == QProcess.ProcessState.NotRunning:
            self.socket.abort()
            QTimer.singleShot(0, self, self.released.emit)
            return
        if self.connected:
            self.command("quit")
            self.socket.flush()
        else:
            self.process.kill()
        QTimer.singleShot(kill_ms, self, self._kill_if_running)

    def _kill_if_running(self):
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
