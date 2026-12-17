# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Post-processing settings: their changes, the Rescale policy and its editor, presets, and
the picture chain applied to mpv (apply_picture) with its preparing state."""
import json
import os

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog, QInputDialog

from . import matrix_cores, preset_player, rescale_pipeline, settings_check, shader_warmup, shader_write
from .config import (CHROMA_SCALERS, DEBAND_STRENGTHS, DEBANDERS, DENOISERS, DEINTERLACERS, DOUBLER_MAX,
                     GPU_FIT, LEVELS, MOTION_CHOICES, MOTION_LEVELS, PLAIN_SCALER, RESCALE_SCALER, RESTORERS, SCALERS,
                     SHARPENERS, picture_properties, read_rescale_policy, rescale_policy, said_value, stored_choice,
                     with_chroma, with_debander, with_denoiser, with_doubler, with_downscaler, with_levels,
                     with_motion, with_restorer, with_upscaler, with_sharpener)
from .player_ui import PICTURE_TIPS
from .player_motion import reads_output_ahead
from .player_passes import STAGE_KINDS

# Why a background preparation could not cache a plugin's programs (shader_warmup's reasons):
# the plugin then turns on and the player's own mpv compiles it, and the picture says so
WARM_FAILURES = {shader_warmup.TIMED_OUT: "timed out", shader_warmup.NO_MPV: "its mpv could not start",
                 shader_warmup.NO_FILE: "a file could not be written or read", shader_warmup.SHADER: "the shader failed there",
                 shader_warmup.NO_PASSES: "the shader names none of its passes",
                 shader_warmup.NO_OUTPUT: "its video output could not start",
                 shader_warmup.NOT_PLAYED: "its mpv played nothing"}


def listed(names):
    """Plugin names in a line: 'Restore', 'Restore and Deband', 'Denoise, Restore and Deband'."""
    return ' and '.join(names) if len(names) < 3 else f"{', '.join(names[:-1])} and {names[-1]}"


class PictureMixin:
    """The Post-processing settings and the chain applied. A part of PlayerWindow (app.py)."""

    def _init_picture(self):
        """The chain applied's state on a new window (PlayerWindow.__init__)."""
        self._picture_signature = None   # the picture properties last sent (apply_picture)
        # (scale, cscale, loaded shader paths, mpv deband) last sent: sigmoid_rule's inputs
        self._sigmoid_inputs = (PLAIN_SCALER, PLAIN_SCALER, (), False)
        self._picture_batch = False
        self._chain_kinds = {}           # each of our applied files (normcase) -> its kind
        self.active_shaders = set()      # our shaders in mpv's glsl-shaders (STAGE_KINDS values)
        self._sent_deinterlace = None    # the deinterlace value mpv has (set only on a change)
        self._drag = None                # the level drag the picture shows: (owner, step, ended) (preview_picture)
        self.output_built = None         # (stage_trc, output_trc) the chain was last made for (_output_follows)
        self.levels_status = ""          # why Brightness, Contrast and Saturation do not run ('' where they do)
        self.levels_failed = False       # their shader failed on this GPU (for this file)
        self.levels_shader = None        # their shader in mpv's chain (apply_picture), None where none runs
        # glsl-shader-opts, one property for every shader's options: each owner's (Motion's, the levels'), and the
        # whole last sent (_send_shader_opts; None: a new mpv has none of ours)
        self._shader_opts = {}
        self._shader_opts_sent = None

    def deband_fine(self, level):
        """Use the stored fine pair only for the strength it belongs to."""
        _, threshold, _, grain = DEBAND_STRENGTHS.get(level, DEBAND_STRENGTHS["Balanced"])
        prefix = settings_check.working_key(self.presets.effect, "fine/" + stored_choice("debandStrength", level))
        return self.settings.value(prefix + "/strength", threshold, int), self.settings.value(prefix + "/grain", grain, int)

    def _strength_changed(self, *_, named=False):
        """A video's strength can temporarily put another pair of values in effect."""
        level = self.deband_strength.currentText()
        if named:
            _, threshold, _, grain = DEBAND_STRENGTHS[level]
        else:
            threshold, grain = self.deband_fine(level)
        self.apply_fine(threshold, grain)

    def apply_fine(self, threshold, grain):
        if (self.strength.value(), self.grain.value()) == (threshold, grain):
            return
        for widget, value in ((self.strength, threshold), (self.grain, grain)):
            widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(False)
        self.apply_picture()

    def _saved_rescale_policy(self, pid=None, base=None, *, report=True):
        """Read the independent editor fields over the preset's pipeline."""
        from .presets import DEFAULTS
        pid = DEFAULTS if pid is None else pid
        policy = rescale_policy() if base is None else base
        edits = {k: self.settings.value(path) for k in rescale_pipeline.Fields._fields
                 if self.settings.contains(path := settings_check.working_key(pid, 'pipeline/' + k))}
        if report:
            self.rescale_notes.clear()
        saved = self.settings.value(settings_check.working_key(pid, 'rescalePolicy'), '')
        if saved:
            try:
                data = json.loads(saved)
                if not isinstance(data, dict):
                    raise ValueError
                for key in edits.keys() & {'chroma', 'double'}:
                    data.pop(key, None)
                policy, problems = read_rescale_policy(data)
                if report:
                    for problem in problems:
                        self._rescale_problem(problem)
            except (TypeError, ValueError):
                if report:
                    self._player_note("Rescale settings could not be used, the defaults run: the saved pipeline "
                                      "could not be read")
        if edits:
            policy, problems = rescale_pipeline.from_controls(policy, edits)
            if report:
                for problem in problems:
                    self._rescale_problem(problem)
        return policy

    def _player_note(self, text):
        """A line of the player's own in the Playback log (kept in its journal too)."""
        self.backend.note(f"Player: {text}")

    def _rescale_problem(self, problem):
        """A saved Rescale field that gave way to its default: the Playback log says so, and a chroma
        choice that cannot run is also said in the pipeline editor (rescale_notes)."""
        self._player_note(f"Rescale settings: {problem}")
        if problem.startswith("the chroma upscaler"):
            self.rescale_notes.append(problem[0].upper() + problem[1:])

    # ---------------------------------------------------------------- the Rescale pipeline editor (design 11.18)
    def pipeline_to_edit(self):
        self.presets.sync()
        base, _ = self.presets.runnable(self.presets.effect)
        return self._saved_rescale_policy(self.presets.effect, read_rescale_policy(base['pipeline'])[0], report=False)

    def change_rescale(self, key, value=None, apply=True, *, policy=None):
        """One change from the Rescale pipeline editor (rescale_pipeline.change: 'double_from',
        'shrink', 'enlarge', 'chroma', 'double', 'reset'), applied live. A change that cannot run is
        refused with its reason (ValueError), and nothing else is changed in its place."""
        try:
            policy = rescale_pipeline.change(self.pipeline_to_edit() if policy is None else policy, key, value)
        except ValueError as error:
            self._player_note(f"Rescale pipeline: {rescale_pipeline.CHANGE_NAMES.get(key, key)} "
                              f"{said_value(value)} not applied: {error}")
            raise
        said = bool(self.rescale_notes) and key in ("chroma", "reset")
        if said:        # a chroma chosen now, the same one included: the note on the one that gave way has been read
            self.rescale_notes.clear()
        if apply and self.compare.isChecked():
            # a change ends Compare, so its result is visible: as from the gear menus and the browser
            # (set_picture, which applies once for all its changes: apply=False)
            self._picture_batch = True
            try:
                self.compare.setChecked(False)
            finally:
                self._picture_batch = False
            if policy == self.rescale_policy:
                self.apply_picture()
        self._set_rescale_policy(policy, apply)
        fields = rescale_pipeline.Fields._fields if key == 'reset' else (key,)
        if apply:
            self.picture_edited(pipeline=fields)
        if said:
            self._pipeline_changed()
        return fields

    def _set_rescale_policy(self, policy, apply=True):
        """Run `policy` from now on, through the same re-apply path as every Post-processing change
        (apply_picture), and refresh every view of it."""
        if policy == self.rescale_policy:
            return
        self.rescale_policy = policy
        self._player_note(f"Rescale pipeline: {rescale_pipeline.summary(policy)}")
        if apply:
            self.apply_picture()
        self._pipeline_changed()

    def _pipeline_changed(self):
        """What the pipeline shows may have changed: the open gear menu page and the editor window."""
        menu = getattr(self, "settings_menu", None)
        if menu is not None:
            menu.refresh_picture()
        editor = getattr(self, "pipeline_editor", None)
        if editor is not None:
            editor.refresh()

    def show_pipeline_editor(self):
        """The Rescale pipeline editor window (pipeline_editor.PipelineEditor), from the Rescale row's
        chevron in both desktop players' gear menus."""
        editor = getattr(self, "pipeline_editor", None)
        if editor is not None:
            editor.refresh()
            editor.show()

    def show_shader_editor(self):
        """The Your shaders window (user_shader_editor.ShaderEditor), from Post-processing ▸ Your shaders in
        both desktop players' gear menus."""
        editor = getattr(self, "shader_editor", None)
        if editor is not None:
            editor.refresh()
            editor.show()

    def _double_max_note(self):
        """Why Double Max, offered in this build, cannot run on this GPU ('' where it can): it stays a
        choice, and the Rescale row then says why Upscale enlarges in its place."""
        if DOUBLER_MAX not in SCALERS:
            return ''
        usable, why = matrix_cores.decide(self._renderer())
        if usable and self.doubler_mma_failed:
            usable, why = False, f"matrix cores failed: {self.doubler_mma_failed}"
        return '' if usable else f"Needs matrix cores ({why or 'Vulkan only'}): Upscale enlarges in its place here"

    def pipeline_state(self, rescale_value=None):
        """The editor's state, JSON-safe (the browser's pages get it too): its summary value, the live
        line from the Rescale row's value, the band this video is in, why Double Max cannot run here,
        and saved choices that gave way."""
        policy = self.rescale_policy
        if rescale_value is None:
            rescale_value = self.picture_stages()["rescale"].value
        scale = self.scale_state if self.video_params else None
        on = self.rescale.isChecked() and not self.compare.isChecked()
        off = self._chroma_off_now()
        return {"summary": rescale_pipeline.summary(policy),
                "video": rescale_pipeline.this_video(scale, rescale_value, bool(self.video_params),
                                                     self.compare.isChecked()),
                "band": rescale_pipeline.current_band(policy, scale) if on else None,
                "doubleMax": self._double_max_note(), "notes": list(self.rescale_notes),
                # why Chroma, chosen, is off for this video: only while it is (the status is shared)
                **({"chromaOff": off} if off else {})}

    def picture_state(self):
        """Post-processing settings as the browser menu sees them."""
        return {"denoise": self.denoise.isChecked(), "denoiser": self.denoiser.currentText(),
                "denoisers": list(DENOISERS), "denoiseTemporal": self.denoise_temporal.isChecked(),
                "denoiseStatus": self.denoise_status,
                "deband": self.deband.isChecked(), "debander": self.debander.currentText(),
                "debanders": list(DEBANDERS),
                "artifacts": self.artifacts.isChecked(), "restorer": self.restorer.currentText(),
                "restorers": list(RESTORERS),
                "artifactStatus": self.artifact_status,
                "debandStrength": self.deband_strength.currentText(), "debandStatus": self.deband_status,
                "rescale": self.rescale.isChecked(), "sharpen": self.sharpen.isChecked(),
                "sharpener": self.sharpener.currentText(), "sharpeners": list(SHARPENERS),
                "sharpenStatus": self.sharpen_status,
                "motion": self.motion.currentText(), "motions": list(MOTION_CHOICES), "motionMode": self.motion_mode,
                "motionAuto": self.motion_auto, "motionOn": self.motion_switch_on(),
                "motionStatus": self.motion_status, "motionMenu": self.motion_menu(),
                "dither": self.dither.currentText(), "ditherStatus": self.dither_status,
                # Brightness, Contrast and Saturation, and why they do not apply to this video ('' where they do)
                **{key: getattr(self, key).value() for key in LEVELS}, "levelsOff": self.levels_status,
                # Fit to this GPU (design 11.20): the choice, and what it did for this video.
                "gpuFit": self.gpu_fit.currentText(), "gpuFits": list(GPU_FIT), "gpuFitStatus": self.gpu_fit_line(),
                "compare": self.compare.isChecked(),
                "chroma": self.rescale_policy.chroma, "chromas": [[k, v] for k, v in CHROMA_SCALERS.items()],
                # The Rescale pipeline editor (rescale_pipeline): its value, the live line and notes.
                "pipeline": self.pipeline_state(),
                # Your shaders (design 11.32): the browser's page lists them; they are edited in this window
                "shaders": self.your_shaders.page_rows(),
                "chromaStatus": self._chroma_status(),
                "deinterlace": self.deinterlace.currentText(), "deinterlacers": list(DEINTERLACERS),
                "deinterlaceStatus": self._deinterlace_status(),
                # The GPU API and decoder in use, with why either is not the one asked for.
                "renderer": self.renderer_line(),
                # The YouTube player's output and tone mapping ('' in the Local Player, which
                # has its own pages for them): what runs, no choices (design 11.8).
                **dict(zip(("output", "tone"), self.signal_lines())),
                # Additive (design 10): what is in effect for this video.
                "values": self.picture_values(), "active": self.active_stages(),
                "scaling": f"Picture {self.scale_state.text()}" if self.scale_state else ""}

    def picture_summary(self):
        """The Post-processing summary: the stages that run for this video (design
        10 R2); without a video, the switches that are on."""
        if self.compare.isChecked():
            return "Original · comparison"
        if not self.video_params:
            names = [name for name, on in (("Denoise", self.denoise.isChecked()),
                                           ("Restore", self.artifacts.isChecked()), ("Deband", self.deband.isChecked()),
                                           ("Rescale", self.rescale.isChecked()),   # no picture: no plugin named
                                           # Auto gives nothing before a video: a mode chosen
                                           ("Motion", not self.motion_auto and self._motion_level() != "off"),
                                           ("Sharpen", self.sharpen.isChecked())) if on]
            return " · ".join(names) or "Off"
        return " · ".join(self.active_stages()) or "Nothing needed for this video"

    def widget_edited(self, key):
        if self._picture_batch or (key == 'motion' and self._motion_defaulting):
            return
        if key == 'debandStrength':
            self._strength_changed(named=True)
        if key == 'motion':
            self.remember_motion_mode(self.motion.currentText())
        self.picture_edited((key,))

    def picture_edited(self, post=(), pipeline=(), fine=()):
        if post or pipeline or fine:
            self.presets.edit(post, pipeline, fine)

    def set_picture(self, changes, end_compare=True, *, save=True):
        """Apply several Post-processing changes at once. Choosing an effect ends
        Compare, so the result is visible (``end_compare``; not when the Local Player puts a
        video's own choices in place, local_film)."""
        pipeline = set()
        if changes.keys() & LEVELS.keys():
            self._drag = None               # a pick ends the drag: only a pick saves
        self._picture_batch = True
        try:
            if end_compare:
                self.compare.setChecked(False)
            for key, value in changes.items():
                if key in ("denoise", "deband", "artifacts", "rescale", "sharpen"):
                    getattr(self, key).setChecked(value)
                elif key == "denoiser":
                    self.denoiser.setCurrentText(value)
                elif key == "denoiseTemporal":
                    self.denoise_temporal.setChecked(value)
                elif key == "debander":
                    self.debander.setCurrentText(value)
                elif key == "restorer":
                    self.restorer.setCurrentText(value)
                elif key == "debandStrength":
                    self.deband_strength.setCurrentText(value)
                    if save:
                        self._strength_changed(named=True)
                elif key == "dither":
                    self.dither.setCurrentText(value)
                elif key == "sharpener":
                    self.sharpener.setCurrentText(value)
                elif key == "motion":
                    self.set_motion_choice(value)
                    self.remember_motion_mode(value)
                elif key == "motionRate":
                    self.set_motion_cap(value, apply=False)
                elif key == "gpuFit":
                    self.gpu_fit.setCurrentText(value)
                elif key in rescale_pipeline.PICTURE_KEYS and (key != "chroma" or value in CHROMA_SCALERS):
                    try:
                        base = self.rescale_policy if pipeline or not save else None
                        pipeline.update(self.change_rescale(rescale_pipeline.PICTURE_KEYS[key], value, apply=False, policy=base))
                    except ValueError:
                        pass        # said in the Playback log; nothing else is changed in its place
                elif key == "deinterlace":
                    self.deinterlace.setCurrentText(value)
                elif key in LEVELS:
                    getattr(self, key).setValue(value)
        finally:
            self._picture_batch = False
        if save:
            self.picture_edited(changes.keys() & preset_player.WIDGETS.keys(), pipeline)
        self.apply_picture()

    # ------------------------------------------------------------------ presets (preset_player.Presets)
    def preset_working(self):
        """The preset in effect's working state: the choices in effect (this player keeps no per-video choices,
        so every change is the preset's, its · changed)."""
        return preset_player.window_values(self)

    def apply_preset(self, values):
        """Put a preset's values ({'post', 'pipeline'}) in effect in one re-apply; Compare stays as it is."""
        self._put_choices(values)

    def _put_choices(self, values):
        now = preset_player.picture_values(self)
        post = {key: value for key, value in (values.get("post") or {}).items() if now.get(key) != value}
        pipeline = values.get("pipeline")
        policy = read_rescale_policy(pipeline)[0] if pipeline is not None else self.rescale_policy
        if policy != self.rescale_policy:
            self._set_rescale_policy(policy, apply=False)
            if not post:
                self.apply_picture()
        if post:
            self.set_picture(post, end_compare=False, save=False)
        self._strength_changed()

    def preset_dialog(self, name):
        """The presets page's Rename… and Import presets from a file… (desktop menus only; the file is the
        export of docs/dev/fit-to-gpu-flow.html)."""
        presets = self.presets
        if name == "rename":
            text, ok = QInputDialog.getText(self, "Rename preset", "Name", text=presets.name())
            if ok:
                presets.command({"op": "rename", "id": presets.effect, "name": text})
        elif name == "import":
            path, _ = QFileDialog.getOpenFileName(self, "Import presets", "",
                                                  "Presets (*.json)")
            if not path:
                return
            try:
                count, problems, replaced = presets.import_flow(path)
            except Exception as error:      # noqa: BLE001 - any malformed file is said, never a crash
                if isinstance(error, OSError):
                    why, detail = "it could not be read", error.strerror or "error"     # no path (the user's name)
                elif isinstance(error, json.JSONDecodeError):
                    why, detail = "it is not a JSON file", f"line {error.lineno}: {error.msg}"
                elif isinstance(error, ValueError):
                    why = detail = str(error) or "its contents could not be read"
                else:
                    why, detail = "its contents could not be read", str(error) or "an unexpected error"
                self._player_note(f"Presets: the file could not be imported: {why}"
                                  + (f" ({detail})" if detail != why else ""))
                self.show_text(f"The file could not be imported: {why}", 4000)
                return
            # What the file's rules or ladder took the place of is said: the user's own are gone.
            self.show_text(f"Imported {count} preset{'' if count == 1 else 's'}"
                           + (f" · {' and '.join(replaced)} replaced" if replaced else "")
                           + (f" · {len(problems)} left out (Playback log)" if problems else ""), 3000)

    def presets_changed(self):
        """What the presets show changed: the open gear menu page, the browser's menu (its status); Fit to this
        GPU follows the plan of the preset in effect (_tier_replan)."""
        self._tier_replan()
        menu = getattr(self, "settings_menu", None)
        if menu is not None:
            menu.refresh_picture()
        self._update_stats()

    def _chain_known(self, chain):
        """What the player keeps of the shader list it sends (apply_picture; Room's alone while a file is being
        opened, _room_swap): the kinds that run, each of our files by its kind, the hooks the check counts."""
        self.active_shaders = {STAGE_KINDS[stage] for stage in chain.stages if stage in STAGE_KINDS}
        # each of our files by the kind it was added as (FailuresMixin._culprit_of_path)
        self._chain_kinds = {os.path.normcase(path): STAGE_KINDS[stage] for path, stage in zip(chain, chain.stages)
                             if stage in STAGE_KINDS}
        self._hook_paths = {kind: chain.paths_of(stage)[0] for stage, kind in (("denoise", "denoise"),
                                                                               ("restore", "rca"), ("deband", "pmp"),
                                                                               ("chroma", "chroma"),
                                                                               ("double", "double"),
                                                                               ("upscale", "upscale"),
                                                                               ("downscale", "downscale"),
                                                                               ("motion", "motion"))
                            if kind in self.active_shaders and not (kind == "rca" and self.rca_may_idle)}
        if tuple(chain) != self._hook_chain:
            self._hook_chain = tuple(chain)
            self._hook_reset()
            for path in chain:
                shader_write.mark_used(path)    # the newest for the shader folder's bound (prune)
        self._watch_hooks()

    def apply_picture(self, *_):
        """Make the picture and send it: the renderer's options it sets, the display's too, go to mpv as one command
        (backend.picture); Deinterlacing, mpv's filter chain and no option of the renderer, after them."""
        with self.backend.picture():
            self._apply_picture()

    def _apply_picture(self):
        if self._picture_batch:
            return
        self.output_built = (self.stage_trc(), self.output_trc())    # the output's signal the chain is made for
        bypass = self.compare.isChecked()
        if bypass and self._tier_compare_mode is None:
            self._tier_compare_mode = self.gpu_fit_auto()
        steps_before = self.tier_steps
        self._tier_candidates_used.clear()
        self._tier_wants = {}       # by _doubler_shader, _rca_shader, _chroma_shader (Fit to this GPU's cache key)
        props = picture_properties(self.deband.isChecked(), self.deband_strength.currentText(),
                                   RESCALE_SCALER if self.rescale.isChecked() else None, bypass,
                                   self.rescale_policy.chroma, self._deinterlace_mode())
        # Setting deinterlace rebuilds mpv's filter chain (a visible hitch): only a change is sent.
        sent_deinterlace = self._sent_deinterlace     # as mpv has it, should this pass start over
        deinterlace = props["deinterlace"]
        if deinterlace == self._sent_deinterlace:
            del props["deinterlace"]
        else:
            self._sent_deinterlace = deinterlace
        if not bypass:
            props.update({"deband-threshold": self.strength.value(), "deband-grain": self.grain.value()})
            debander, self.deband_status = self._debander_setting()
            self._after_layer_note("Deband", debander, self.video_format)
            props = with_debander(props, debander)
        # Your shaders at their placements (user_shader_player; Compare turns them off, said)
        props = self.your_shaders.with_shaders(props, bypass)
        double = self._doubler_shader(bypass)
        props = with_doubler(props, double)
        props = with_chroma(props, self._chroma_shader(bypass, double))
        if self._bilinear_stepped():     # read once Chroma's shader is decided (spline36_chroma)
            props["cscale"] = "bilinear"
            self._tier_candidates_used.add("bilinear")
        props = with_upscaler(props, None if bypass else self._upscale_shader())
        if not bypass and self.rescale.isChecked() and self.rescale_policy.downscales:
            props = with_downscaler(props, self._downscale_shader())
        moving, self.motion_status = self._motion_setting(bypass)
        if self.tier_steps != steps_before:
            # Losing Double Stream or changing Motion's cap can undo steps used earlier in this picture.
            self._sent_deinterlace = sent_deinterlace
            return self.apply_picture()
        # with Double Max doubling in Double Movie's place (Fit to this GPU's step up) or without it: the
        # refreshes mpv showed with the one are no verdict on the other
        run = ((self.motion_key, self._motion_level(), self.motion_runs, self.doubler_up and self._doubles_now())
               if moving else None)
        if run != self._motion_run:
            self._motion_run = run           # Motion started, stopped, or runs another size, level or doubler:
            self._motion_rate_reset()        # mpv's refresh history from before does not count
        self.motion_running = bool(moving)
        if self._motion_asked() != self._tier_motion_asked:
            self._tier_motion_asked = self._motion_asked()      # Fit to this GPU's budget: one refresh with Motion
            QTimer.singleShot(0, self, self._tier_rate_changed)
        props = with_motion(props, moving)
        restore = None if bypass else self._rca_shader()
        self._after_layer_note("Restore", restore, self.rca_format)
        if self._rca_stream_redo:
            # only Restore's variant beside Double Stream could not be written: Fit to this GPU's step is undone
            # (_tier_stream_lose) and the pass is made again with the model asked for
            self._rca_stream_redo = False
            self._sent_deinterlace = sent_deinterlace
            return self.apply_picture()
        if restore is None and self._stream_stepped and not self._stream_rca_out:
            # Fit to this GPU's Double Stream in Double Movie's place only where Restore runs beside it: Restore
            # is decided after the doubler, so where it does not load (waiting for its programs, its shader not
            # written) the pass is made again without the step (_stream_restore). It is tried again once
            # Restore's programs are prepared (_rca_warmed), Restore loads again at a reading or a decision from
            # the cache (_tier_stream_heal), the step is taken again, or a new file plays. The discarded first
            # pass may already have asked for Double Stream's warm-up: harmless (it is prepared for later).
            self._stream_rca_out = True
            self._sent_deinterlace = sent_deinterlace     # nothing was sent: the next pass sends it
            return self.apply_picture()
        props = with_restorer(props, restore)
        # Sharpen after Restore: its Auto reads whether Restore runs, and whether the chain's cache key names it
        # (Restore without Fit's steps, _tier_wants; _sharpen_source)
        self.sharpen_restored = (restore is not None, bool(self._tier_wants.get("restore")))
        sharpen, self.sharpen_strength, self.sharpen_status = self._sharpen_setting(bypass)
        props = with_sharpener(props, sharpen)
        levels_shader, self.levels_status = self._levels_setting(bypass)
        self.levels_shader = levels_shader
        props = with_levels(props, levels_shader)
        self._denoise_wait = False
        denoise = None if bypass else self._denoise_shader()
        props = with_denoiser(props, denoise)
        # frames faster than the refreshes use every frame only where the stages before Motion read few enough
        # frames ahead themselves (player_motion): the chain is complete only now, so a change of either sets the
        # picture again
        ahead = self._motion_plane_ahead
        if bypass:
            self._motion_plane_ahead = 0
        blocked = "" if bypass else self._motion_faster_blocked(props)
        if blocked != self._motion_blocked or self._motion_plane_ahead != ahead:
            self._motion_blocked = blocked
            self._sent_deinterlace = sent_deinterlace     # nothing was sent: the next pass sends it
            return self.apply_picture()
        # applied before mpv named its renderer, it may not have compiled yet: it is judged again then
        self.denoise_active = denoise if self.render_api() else None
        self.denoise_status = self._denoise_status(bypass)
        props = self._with_room(props)
        props = self._with_dither(props, bypass)
        props = self._with_hook_formats(props)
        props = self._with_peak_on_gpu(props)
        props = self._with_subtitles_as_on_sdr(props)
        props = self._with_image_subs_scale(props)
        props = self._with_next_frame_ahead(props)
        if bypass:
            debander, self.deband_status = None, "Debanding off"
        self.deband_active = debander
        self.artifact_status = self._artifact_status(restore, bypass)
        # Ours by the stage each shader was added at, never by file name: a user shader named
        # rca-*.glsl or double-*.glsl is "custom" and is never taken for Restore or Double.
        chain = props["glsl-shaders"]
        # a shader that reads frames ahead at the output stage (Motion's faster forms, a user's): mpv then renders
        # no next frame ahead, silently (Fit's budget, _tier_ahead_passes; before the cache judges it)
        self._tier_output_ahead = any(reads_output_ahead(path) for path in chain)
        # A shader the preparation for this GPU found not to compile (design 11.22) is off, with its
        # reason, as after a failure in the player's own mpv; nothing stands in for it.
        culprit = None if bypass else self._prepared_culprit(chain)
        if culprit:
            self._sent_deinterlace = sent_deinterlace     # nothing was sent: the next pass sends it
            self._fail_kind(culprit, apply=False)
            return self.apply_picture()
        # Fit to this GPU (design 11.20): costs measured before for this chain on this GPU decide
        # its steps now, before a frame is shown; the picture is then set with them.
        if not bypass:
            if self._tier_lookup(chain, props):
                self._sent_deinterlace = sent_deinterlace     # nothing was sent: the next pass sends it
                return self.apply_picture()
        self._tier_applied = None if bypass else (chain, props)
        self._chain_known(chain)
        self._track_cost(chain.paths_of("double"))
        self._send_levels_opts()        # before the shader list, so the levels' first frame has them
        for key, value in props.items():
            if key != "deinterlace":
                self.backend.set(key, value)
        if "deinterlace" in props:      # no option of the renderer: after them, so they go as one command
            self.backend.set("deinterlace", props["deinterlace"])
        self._send_film()       # film in 3:2 pulldown: its filter with deinterlace=no, or out of mpv's chain
        if self._tier_note_budget is not None:
            budget, self._tier_note_budget = self._tier_note_budget, None
            self._tier_denoise_said(budget)     # which stages this picture actually gave up
        self._motion_live()
        self._sigmoid_inputs = (props["scale"], props["cscale"], tuple(chain), bool(props.get("deband")))
        # The whole picture state, deinterlace included whether or not it was sent this time.
        signature = repr(sorted((key, str(value)) for key, value in {**props, "deinterlace": deinterlace}.items()))
        if signature != self._picture_signature:
            self._picture_signature = signature
            self.picture_changed()
        self.compare.setText("Showing the original   [B]" if bypass else "Compare original   [B]")
        if self.loaded:
            self.status.setText("Showing the original · B shows the processed picture" if bypass
                                else self._picture_status_text())
        for widget in (self.denoise, self.deband, self.artifacts, self.rescale, self.sharpen, self.brightness,
                       self.contrast, self.saturation):
            widget.setEnabled(not bypass)
        self.denoiser.setEnabled(not bypass and self.denoise.isChecked())
        self.denoise_temporal.setEnabled(not bypass)
        self.denoise.setToolTip(PICTURE_TIPS["Noise reduction"] + f"\nNow: {self.denoise_status}")
        self.debander.setEnabled(not bypass and self.deband.isChecked())
        self.restorer.setEnabled(not bypass and self.artifacts.isChecked())
        self.artifacts.setToolTip(self.artifact_status)
        self.sharpener.setEnabled(not bypass and self.sharpen.isChecked())
        self.motion.setEnabled(not bypass)
        self.motion.setToolTip(self.motion_tip() + (f"\nNow: {self.motion_status}"
                                                    if MOTION_LEVELS[self.motion.currentText()] != "off"
                                                    or self.motion_status != "Off" else ""))
        self.dither.setEnabled(not bypass)
        self.dither.setToolTip(PICTURE_TIPS["Dithering"] + f"\nNow: {self.dither_status}")
        self.deband_strength.setEnabled(debander == "builtin")
        self.mpv_deband_runs(debander == "builtin")
        self.deband.setText('Debanding')   # what runs (the Deband shader or mpv's) is in the tooltip
        self.deband.setToolTip(self.deband_status)
        self._say_preparing()
        self._update_stats()
        self._hdr_ahead_drop_stale()    # asked for another picture: they leave
        self._hdr_ahead_later()         # what runs now, for the HDR output too (Direct3D 11)
        # Compare (B) also turns the SDR-video choices off (As SDR), so the original is the original.
        if self.display.source_kind is not None:
            self.display.source_changed()

    def picture_sent(self):
        """(the chain, the properties) of the picture last sent to mpv: the config.ShaderChain, each shader at its
        stage, and every property set with it; None before the first, and while Compare shows the original."""
        return self._tier_applied

    def level_values(self):
        """Brightness, Contrast and Saturation in effect: the chosen ones, a dragged slider's step over them."""
        step = self._drag[1] if self._drag else {}
        return {key: step.get(key, getattr(self, key).value()) for key in LEVELS}

    def levels_changed(self):
        """Whether a level in effect is away from no change (only then their shader runs)."""
        return any(value != LEVELS[key][3] for key, value in self.level_values().items())

    def preview_picture(self, changes, owner, ended=None):
        """A level slider's step while its handle is dragged: the picture shows it at once, nothing is saved. Each
        drag has one owner (`owner`: a menu's slider; the bridge, for the in-page menu's) and ends without saving:
        by its owner ({}, end_drag: its handle let go without a pick, Escape and any close of its menu, its source
        gone) or by the player (a new file: _player_ends_drag, which calls `ended`, so a menu's slider lets go of
        its handle and its release picks nothing). Only a pick saves (set_picture, which ends it too)."""
        step = {key: value for key, value in changes.items() if key in LEVELS}
        if not step:
            self.end_drag(owner)
            return
        if self._drag is not None and self._drag[0] is not owner:
            self._player_ends_drag()            # another owner's drag ends
        self._show_drag((owner, step, ended))

    def end_drag(self, owner):
        """`owner`'s drag ends without saving: the picture shows the levels chosen again."""
        if self._drag is not None and self._drag[0] is owner:
            self._show_drag(None)

    def _player_ends_drag(self):
        """The player ends the drag shown without saving, and tells its owner: a new file, or none (_forget_video),
        or another owner's drag. What follows makes the picture again (start-file, the other drag's step)."""
        drag, self._drag = self._drag, None
        if drag is not None and drag[2] is not None:
            drag[2]()

    def _show_drag(self, drag):
        before = self._drag[1] if self._drag else None
        self._drag = drag
        if before != (drag[1] if drag else None):
            self._levels_follow()

    def _send_shader_opts(self, owner, opts):
        """glsl-shader-opts holds every shader's options: `owner`'s ('motion', 'levels') are kept with the
        others', and all of them are sent when they changed."""
        self._shader_opts[owner] = opts
        merged = {key: value for part in self._shader_opts.values() for key, value in part.items()}
        if merged != self._shader_opts_sent and (merged or self._shader_opts_sent):
            self._shader_opts_sent = merged
            self.backend.set("glsl-shader-opts", merged)

    def preparing(self):
        """The plugins that wait while their GPU programs are compiled in the background (one
        time per GPU and display): Denoise, Restore, Deband, Double, in signal order. Each is off
        meanwhile, and its row says so."""
        names = []
        if self.compare.isChecked():
            return names
        if self._denoise_wait and "denoise" not in self.active_shaders:
            names.append("Denoise")
        # An output switch (rca_job_changing) holds Restore and Double off for a moment: not a
        # preparation, so not named (they wait for the warm-up after it if the new target needs one)
        held = self._rca_hold is not None
        if (not held and "rca" not in self.active_shaders
                and "once it is prepared for this GPU" in self.artifact_status):
            names.append("Restore")
        if self._deband_wait and "pmp" not in self.active_shaders:
            names.append("Deband")
        # Double only while it would double this picture: Rescale loads it for any window, and a
        # preparation it would not run in (a 1:1 window) is not news
        scale = self.scale_state
        if (not held and self.doubler_off.startswith("being prepared") and scale is not None
                and scale.doubles_by(self.rescale_policy.double_above)):
            names.append("Double")
        return names

    PREPARING_OSD_MS = 5000

    def _say_preparing(self):
        """Say on the picture when a plugin starts waiting for its one-time preparation, and when
        it turns on: the picture changes then, and never silently."""
        now = self.preparing()
        before = self._preparing
        # What an output-switch hold leaves out is still being prepared: not announced again after it
        kept = [name for name in before if name in ("Restore", "Double") and name not in now
                and self._rca_hold is not None]
        self._preparing = now + kept
        if not self.loaded or self.compare.isChecked():
            return
        started = [name for name in now if name not in before]
        kinds = {"Denoise": "denoise", "Restore": "rca", "Deband": "pmp", "Double": "double"}
        ready = [name for name in before if name not in self._preparing and kinds[name] in self.active_shaders]
        if started:
            self.show_text(f"Preparing {listed(started)} for this GPU (one time) · "
                           f"{'they turn' if len(started) > 1 else 'it turns'} on when ready", self.PREPARING_OSD_MS)
        elif ready:
            failed = {name: self._warm_failed.get(self._preparing_job(name)) for name in ready}
            prepared = [name for name in ready if not failed[name]]
            inline = [name for name in ready if failed[name]]
            def are(names):
                return f"{listed(names)} {'are' if len(names) > 1 else 'is'}"
            parts = [f"{are(prepared)} ready and on"] if prepared else []
            if inline:
                reasons = ", ".join(dict.fromkeys(WARM_FAILURES.get(failed[name], failed[name]) for name in inline))
                parts.append(f"{are(inline)} on, prepared by the player itself "
                             f"(background preparation failed: {reasons})")
            self.show_text(" · ".join(parts), self.PREPARING_OSD_MS if inline else 3000)

    def _preparing_job(self, name):
        """The warm-up job a plugin preparing() named waits for, or None."""
        if self.rca_warmup is None:
            return None
        if name == "Denoise":
            return self._denoise_job()
        if name == "Restore":
            return self._rca_job()
        if name == "Deband":
            return self._deband_auto_job()
        return self._doubler_wanted_job() if self._doubler_chosen() else None
