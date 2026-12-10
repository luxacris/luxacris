# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""mpv's errors: the banner and the log, and a shader's parse or compile failure with the plugin
it is put down to."""
import os
import re
import time

from PySide6.QtCore import QTimer

from .plugin_shaders import SHADER_NAMES
from .config import SHADER_FAILURE

# mpv's refusal of a filter of ours, as the backend names it: "mpv: <error> (('af', 'pre', '@luxacris-night'))"
REFUSED_FILTER = re.compile(r"mpv: .* \(\('[av]f', '[\w-]+', '(@luxacris-[\w-]+)'\)\)$")

# A pass of a shader with a matrix-core variant, and whether it is that variant's: its pass
# names end in ' mma' (luxacris.rca.shader.MMA_TAG, luxacris.doubler.shader.MMA_TAG).
VARIANT_PASS = {"rca": re.compile(r"\bRCA [YC] \w+( mma)?(?!\w)"), "double": re.compile(r"\bDBL \w+( mma)?(?!\w)")}


def _variant_named(kind, text):
    """True when text names a pass of kind's matrix-core variant, False for its plain
    variant, None when it names no pass of either (or kind has no matrix variant). A
    compile log names no pass, but a matrix pass's source shows its cooperative matrices."""
    if kind not in VARIANT_PASS:
        return None
    match = VARIANT_PASS[kind].search(text)
    if match is not None:
        return bool(match.group(1))
    return True if "GL_KHR_cooperative_matrix" in text else None


# libplacebo's compile log of a failing pass: "compute shader source:", then the source line by
# line (the shader's texture names and, for a matrix pass, its cooperative matrices); after it,
# a failure that names no shader ("Failed executing hook, disabling"), which closes it.
COMPILE_LOG = "shader source:"
COMPILE_LOG_S = 2.0      # the failure follows its compile log within this many seconds
GLSL_ERROR = re.compile(r"\binput:\d+: error: |\(\d+(?:,\d+)?\): error X\d+: ")   # shaderc's, FXC's error line
# libplacebo's (and older mpv's) report of a user shader it could not read (a buffer it could not create
# included), and the numbered source lines libplacebo prints after it
PARSE_FAILURE = ('failed to parse user shader', 'failed parsing user shader')
PARSE_DUMP = re.compile(r'\]\s+\[\s*\d+\] ')
PARSE_WAIT_MS = 250     # a parse failure's source lines still to come in a later read of mpv's output
# The glsl-shaders entries libplacebo disabled after they failed to compile or run, as the player's own mpv build
# lists them (installer/mpv-patches/0003-vo_gpu_next-add-glsl-shaders-disabled.patch); a stock mpv has no such
# property
DISABLED_SHADERS = "glsl-shaders-disabled"


class FailuresMixin:
    """mpv's errors and shader failures. A part of PlayerWindow (app.py)."""

    # Requests whose failure is expected or Playback info's own: the log, never the banner.
    LOG_ONLY_REQUESTS = ("'get_property'", "('expand-text', ", "('set_property', 'osd-")

    def _init_failures(self):
        """The shader failures' state on a new window (PlayerWindow.__init__)."""
        self._fallback_at = 0.0       # when a shader failure last turned an effect off
        self._compile_log = None      # the compile log being read: {"kinds", "matrix", "at"} (_compile_log_line)
        self._glsl_error = ("", 0.0)  # the compiler's last error line and when (a failing shader of yours says it)
        # An unnamed shader failure before the picture size is known: blamed once it is (_shader_culprit)
        self._held_failure = None
        self._parse_log = None        # a parse failure whose source lines are being read (_diagnostic)
        # Its source lines may come in a later read of mpv's output: the failure is blamed at the first
        # other line, or when no more lines came for PARSE_WAIT_MS
        self._parse_timer = QTimer(self)
        self._parse_timer.setSingleShot(True)
        self._parse_timer.setInterval(PARSE_WAIT_MS)
        self._parse_timer.timeout.connect(self._parse_failed)
        self.disabled_listed = False   # this mpv lists the shaders libplacebo disabled (read_disabled_shaders)

    def _forget_video_failures(self):
        """A new file, or none (_forget_video): the last file's failures say nothing about this one's."""
        self.deband_failed = self.rca_failed = self.chroma_failed = False
        self.downscale_failed = self.upscale_failed = False
        self.sharpen_failed = self.motion_failed = self.levels_failed = False
        self.denoise_failed = self.doubler_failed = False
        self._held_failure = None
        self._compile_log = None
        # a parse failure still waiting for its source lines was the last file's: dropped with it
        self._parse_timer.stop()
        self._parse_log = None

    def _error(self, message):
        # A filter of ours mpv refused (its label named: backend._dispatch): the feature that owns it says why in the
        # player's words, its row and a message; mpv's own words go to the Playback log.
        refused = REFUSED_FILTER.match(message)
        if refused and any(feature.filter_refused(refused.group(1)) for feature in self.features):
            self._diagnostic(self.journal.text(message))
            return
        # Failed on-demand queries (query(): a frame number a live stream cannot give, the
        # Local Player's video-target-params before the first frame) are expected; they
        # belong in the log, not the error banner; so do Playback info's own requests (its frame
        # counters, its backdrop's OSD style).
        if message.startswith("mpv: ") and any(mark in message for mark in self.LOG_ONLY_REQUESTS):
            self._diagnostic(self.journal.text(message))
            return
        self.error_banner.show_error(message[-1600:])
        self.status.setText("Playback needs attention · see message above")
        self._diagnostic(self.journal.text(message))

    def _diagnostic(self, message):
        self._inspect_diagnostic(message)
        self.log_window.add(message)

    def _inspect_diagnostic(self, message):
        # A GPU that cannot compile a generated shader drops it for the rest of
        # this file instead of showing a broken picture: the error-diffusion
        # dither falls back to libplacebo's dither, the downscaler to mpv's
        # dscale, RCA to no restoration, PMP to no debanding (never mpv's deband
        # in its place). Read line by line, in order: one read of mpv's output can hold
        # part of a compile log, or several logs and failures (two shaders failing in one frame).
        if self._closing:
            # mpv's last output as the window closes (backend.close waits for it): logged only, no
            # shader is blamed or turned off and the picture is not applied again on a closed window.
            return
        for line in message.splitlines():
            self._motion_log_line(line)
            if self._parse_log is not None:
                if PARSE_DUMP.search(line):     # the source lines libplacebo prints after a parse failure
                    self._parse_log["kinds"] += [kind for kind in self._kinds_named(line)
                                                 if kind not in self._parse_log["kinds"]]
                    self._parse_timer.start()
                    continue
                self._parse_failed()
            if any(marker in line.lower() for marker in PARSE_FAILURE):
                # glsl-shaders is read whatever the picture size: blamed once its source lines name it,
                # which may be in the next read of mpv's output (_parse_timer)
                self._parse_log = {"line": line, "kinds": []}
                self._parse_timer.start()
            elif any(marker in line.lower() for marker in SHADER_FAILURE):
                self._shader_failed(line)
            else:
                self._compile_log_line(line)

    def _parse_failed(self):
        """A parse failure read with the source lines after it (_diagnostic): blame it now."""
        self._parse_timer.stop()
        log, self._parse_log = self._parse_log, None
        if log is not None:
            self._shader_failed(log["line"], log["kinds"])

    def read_disabled_shaders(self):
        """Ask a new mpv whether it lists the shaders libplacebo disabled (DISABLED_SHADERS: the player's own
        build, installer/mpv-patches/0003-*). With it, a failure is put down to exactly the shaders it lists
        (_disabled_reply), not guessed from the log text; a stock mpv keeps the guess (_shader_culprit)."""
        self.disabled_listed = False
        if self.backend.connected:
            self.query("property-list", self._property_list)

    def _property_list(self, names):
        self.disabled_listed = isinstance(names, list) and DISABLED_SHADERS in names

    def _shader_failed(self, line, parsed=None):
        if self.disabled_listed and parsed is None and not any(m in line.lower() for m in PARSE_FAILURE):
            # a shader that failed to compile or run is disabled by libplacebo, and mpv names it: the
            # failure goes to the shaders it names (a parse failure disables nothing: the shader never loads)
            self._compile_log = None
            detail = self.journal.text(line)
            if self.query(DISABLED_SHADERS, lambda value: self._disabled_reply(value, detail)) is not None:
                return
        culprit = self._shader_culprit(line, parsed)
        self._culprit_failed(culprit, line)

    def _disabled_reply(self, value, line):
        """DISABLED_SHADERS' answer after a failure line: each listed shader of the current chain fails
        (ours by the stage it was added at, yours by its copy); one no longer in the chain (a variant
        already replaced, a shader turned off) or none at all (a failure of libplacebo's own passes, an
        echo of one already handled) turns nothing off. No answer: the log text decides, as on a stock mpv."""
        if not isinstance(value, list):
            self._culprit_failed(self._shader_culprit(line), line)
            return
        for culprit in dict.fromkeys(c for c in map(self._culprit_of_path, value) if c):
            self._culprit_failed(culprit, line)

    def _culprit_of_path(self, path):
        """The kind ('rca', …, or 'yours:<file>') whose shader mpv loads from `path` in the current chain, if
        it still runs; None otherwise."""
        key = os.path.normcase(str(path))
        kind = self._chain_kinds.get(key)
        if kind is not None:
            return kind if kind in self.active_shaders else None
        culprit = self.your_shaders.culprit_of(path)
        return culprit if culprit in self.your_shaders.kinds() else None

    def _culprit_failed(self, culprit, line):
        if not culprit:
            return
        if culprit.startswith("yours:"):
            # one of your shaders: off with the compiler's error just before (its line in the pass's
            # source), else the line mpv printed, kept until its file changes or it is turned on again
            # (user_shader_player.YourShaders.fail); nothing of the player's is turned off
            error, at = self._glsl_error
            recent = error and time.monotonic() - at < COMPILE_LOG_S
            self.your_shaders.fail(culprit, error if recent else self.journal.text(line))
            self._glsl_error = ("", 0.0)
            self._fallback_at = time.monotonic()
            self.apply_picture()
            return
        self._fail_kind(culprit)

    def _kinds_named(self, line):
        """The shaders a line of mpv's output names: one of your shaders that runs by its own source line
        (as libplacebo prints a pass's source) or its names, then the player's own by theirs."""
        mine = self.your_shaders.named(line)
        theirs = [kind for kind, pattern in SHADER_NAMES.items() if pattern.search(line)]
        # a line that names both says nothing of which failed: neither is blamed for it
        return [] if mine and theirs else mine + theirs

    def _running_kinds(self):
        """The kinds a failure may be blamed on: the player's shaders in glsl-shaders and your shaders that run."""
        return self.active_shaders | self.your_shaders.kinds()

    def _fail_kind(self, culprit, apply=True):
        """Turn the shader of kind `culprit` off for this file (its row says it failed on this GPU)."""
        if culprit == "dither":
            self.dither_failed = True
        elif culprit == "room":
            self.room_failed = "failed on this GPU"
        elif culprit == "downscale":
            self.downscale_failed = True
        elif culprit == "upscale":
            self.upscale_failed = True
        elif culprit == "chroma":
            self.chroma_failed = True
        elif culprit == "sharpen":
            self.sharpen_failed = True
        elif culprit == "levels":
            self.levels_failed = True
        elif culprit == "denoise":
            self.denoise_failed = True
        elif culprit == "motion":
            self.motion_failed = True
        elif culprit == "rca" and self.rca_mma:
            self._rca_mma_lost("its shader failed")
        elif culprit == "rca":
            self.rca_failed = True
        elif culprit == "double" and self.doubler_up:
            # Fit to this GPU's step up undone, Double Movie kept: Double Max's failure is never blamed on the
            # matrix cores Double Movie runs on, and Double Max is not taken again in this window
            self._max_up_fail("failed on this GPU")
        elif culprit == "double" and self._stream_stepped and self.doubler_model == "streamed":
            # Fit to this GPU's step undone, Double kept: never blamed on the matrix cores (either variant)
            self._tier_stream_lose("failed on this GPU")
        elif culprit == "double" and self.doubler_mma:
            self._doubler_mma_lost("its shader failed")
        elif culprit == "double":
            self.doubler_failed = True
        else:
            self.deband_failed = True
        self._fallback_at = time.monotonic()
        if apply and culprit == "room" and self._room_leaving():
            self._room_swap()       # a file is being opened: Room's shader alone leaves the outgoing picture
        elif apply:
            self.apply_picture()

    def _shader_culprit(self, message, parsed=None):
        """The running generated shader a failure message belongs to, or None.
        An error names its shader by pass or texture; one naming a shader that
        no longer runs (it already fell back, or was switched off) changes
        nothing. A parse failure (`parsed`: the kinds its source lines name) is
        read when glsl-shaders is set, whatever the picture size: the shader its
        source names, else the first one loaded in the order below, Double included
        at any size. An error naming none is blamed on Restore (the largest shader), then
        Double (only while it doubles), Denoise, Deband, Upscale (only while it enlarges), the downscaler,
        Chroma (the smallest, on by default), Motion, Sharpen, Room and Dither (error diffusion: last in the
        chain, small and stable); before the picture size is known, blame that may fall on a
        scaler waits for the size (_held_failure). All this only if
        one of them runs, no custom shader could be the
        cause, and it is not an echo of a failure just handled (libplacebo
        repeats it for frames already queued)."""
        named = self._kinds_named(message)
        named += [kind for kind in parsed or () if kind not in named]
        if named:
            self._compile_log = None
            return next((kind for kind in named if kind in self._running_kinds()
                         and not self._other_variant(kind, message)), None)
        log, self._compile_log = self._compile_log, None
        if log is not None and log["kinds"] and time.monotonic() - log["at"] < COMPILE_LOG_S:
            # the compile log just before it names the shader (libplacebo disables the hook
            # after this one failure: it is the only report there will be)
            return next((kind for kind in log["kinds"] if kind in self._running_kinds()
                         and not self._stale(kind, log["matrix"])), None)
        if self.your_shaders.running() or time.monotonic() - self._fallback_at < 5:
            return None
        order = [kind for kind in ("rca", "double", "denoise", "pmp", "upscale", "downscale", "chroma", "motion", "levels",
                                   "sharpen", "room", "dither")
                 if kind in self.active_shaders]
        if parsed is not None or any(marker in message.lower() for marker in PARSE_FAILURE):
            # read when glsl-shaders is set, whatever the picture size: every loaded shader is a suspect
            return next(iter(order), None)
        scale = self.scale_state
        if scale is None:
            # Which scalers ran is not known before the picture size: blame waits for it (_scaling_changed)
            for kind in order:
                if kind in ("double", "upscale", "downscale"):
                    self._held_failure = message
                    return None
                return kind
            return None
        # Double only while it doubles this picture, Upscale only while it enlarges this picture or
        # the doubled one, Downscale only while it shrinks either: with mpv's scaler
        # chosen for a band (the Rescale pipeline), the plugin loaded for the other band is not to blame
        after = self._after_doubler(scale)
        gated = {"double": after is not scale, "upscale": self._upscale_enlarges(),
                 "downscale": after is not None and after.downscale_range}
        return next((kind for kind in order if gated.get(kind, True)), None)

    def _other_variant(self, kind, text):
        """text (a failure, a vo-passes name) names a pass of the variant of kind's shader that
        is not applied: after a matrix-to-plain fallback, libplacebo repeats the matrix
        variant's failure for frames already queued, and a vo-passes reply asked before the
        switch still lists its passes. Neither says anything about the plain variant, whose
        own pass names lack the ' mma' tag (VARIANT_PASS)."""
        return self._stale(kind, _variant_named(kind, text))

    def _stale(self, kind, matrix):
        """A report from kind's matrix-core variant (matrix True) or plain one (False) while
        the other is applied; None (variant not known) is never stale."""
        applied = self.rca_mma if kind == "rca" else self.doubler_mma if kind == "double" else None
        return matrix is not None and applied is not None and matrix != applied

    def _compile_log_line(self, line):
        """Follow libplacebo's compile log, a line at a time: "... shader source:" opens it,
        its source lines name the generated shaders (their textures) and show whether it is
        a matrix-core pass, and the failure after it (_shader_culprit) is attributed to it
        and closes it. Lines more than COMPILE_LOG_S after it opened are not its own."""
        now = time.monotonic()
        if GLSL_ERROR.search(line):         # the compiler's own line, printed before the source
            self._glsl_error = (self.journal.text(line), now)
        if COMPILE_LOG in line:
            self._compile_log = {"kinds": [], "matrix": None, "at": now}
        log = self._compile_log
        if log is None or now - log["at"] >= COMPILE_LOG_S:
            return
        log["kinds"] += [kind for kind in self._kinds_named(line) if kind not in log["kinds"]]
        if "GL_KHR_cooperative_matrix" in line:
            log["matrix"] = True
