# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Presets in both desktop players (design 11.20 "Presets", luxacris.presets).

``Presets`` is a component of PlayerWindow, as Your shaders is: it keeps the presets, the selection rules
and the step-down ladder, says which preset is in effect, and runs the menus' commands (``command``).

- **The preset in effect** is the one the selection rules choose for the video playing (once its source and
  output are known: ``video_known``), else the one chosen in the menu (``chosen``).
- **Changed only as presets**: the choices in effect are the preset's values with the
  changes made since (``changed``: its ``· changed``). An ordinary change of a setting is kept as such a change,
  never written into the preset: with nothing playing, and in the YouTube player whenever it is made (it has no
  per-video memory). In the local player a change while a video plays is that video's (local_film, design
  11.29), so the preset's working state is the one the video started from (``window.preset_working``). Save to
  preset and Back to preset act on the preset in effect. Each preset keeps its own changes: the chosen one's are
  the player's saved choices, the others' are kept apart
  (``presets/changes``) and come back when the preset is in effect again.
- **Saved data**: both players share Defaults, the chosen preset and the other presets' working changes.
  The named presets, rules and ladder are in the shared preset library, merged on save.
- **Off means off**: a value a preset holds that this build does not offer is not used (its Defaults value
  runs) and the Playback log says which and why.
"""
from __future__ import annotations

from functools import wraps
import json
from pathlib import Path
import re
import time

from PySide6.QtCore import QLockFile, QSettings, QStandardPaths

from . import app_ids
from . import config, picture_status
from . import presets as ps
from . import quality_tiers, settings_check

SHARED_SCOPE = app_ids.PRESETS_SCOPE
RECHECK_S = 0.25                    # fields_known: how often the fields are looked at
SIZE_SETTLE_S = 0.5                 # a step's size condition is judged once the size held this long
SIZE_FIELDS = frozenset({'outH', 'ratio'})     # the conditions' fields that follow the window's size
SHARED_INI = 'presets.ini'          # beside a player's ini file (injected settings)
SHARED_FILE = None                  # with native player settings: None is SHARED_SCOPE (tests: a file)
LIBRARY_KEY = 'library'
DEFAULTS_KEY = 'presets/defaults'
CHOSEN_KEY = 'presets/chosen'
CHANGES_KEY = 'presets/changes'

# set_picture key -> (the window's widget, how it is read): the Post-processing choices a preset holds
WIDGETS = {'deinterlace': ('deinterlace', 'text'), 'denoise': ('denoise', 'check'), 'denoiser': ('denoiser', 'text'),
           'denoiseTemporal': ('denoise_temporal', 'check'), 'artifacts': ('artifacts', 'check'),
           'restorer': ('restorer', 'text'), 'deband': ('deband', 'check'), 'debander': ('debander', 'text'),
           'debandStrength': ('deband_strength', 'text'), 'rescale': ('rescale', 'check'),
           'motion': ('motion', 'text'), 'sharpen': ('sharpen', 'check'), 'sharpener': ('sharpener', 'text'),
           'dither': ('dither', 'text'), 'gpuFit': ('gpu_fit', 'text')}
assert tuple(WIDGETS) == tuple(k for k in ps.POST_KEYS if k in WIDGETS) and set(WIDGETS) == set(ps.POST_KEYS)
# What the page and the log call each choice (the rows' titles).
NAMES = {'deinterlace': 'Deinterlacing', 'denoise': 'Noise reduction', 'denoiser': 'Noise reduction',
         'denoiseTemporal': 'Noise reduction · Temporal', 'artifacts': 'Artifact removal',
         'restorer': 'Artifact removal', 'deband': 'Debanding', 'debander': 'Debanding',
         'debandStrength': 'Debanding · mpv strength', 'rescale': 'Rescale', 'motion': 'Motion',
         'sharpen': 'Sharpening', 'sharpener': 'Sharpening', 'dither': 'Dithering', 'gpuFit': 'Fit to this GPU'}
PIPELINE_NAMES = {'bands': 'Rescale pipeline · its steps', 'chroma': 'Rescale pipeline · chroma upscaler',
                  'double': 'Rescale pipeline · Double model'}


def picture_values(window):
    """The Post-processing choices in effect, as set_picture keys."""
    values = {}
    for key, (name, kind) in WIDGETS.items():
        widget = getattr(window, name)
        values[key] = bool(widget.isChecked()) if kind == 'check' else widget.currentText()
    if getattr(window, 'motion_auto', False):
        values['motion'] = config.MOTION_AUTO      # the choice, not the level it gives now (PlayerWindow.motion_default)
    return values


def window_values(window):
    """The choices in effect as a preset's values."""
    return ps.values_of(picture_values(window), config.rescale_data(window.rescale_policy))


def _stored_values(values):
    """A preset's values (or its changes) as saved: text choices by their stored keys (config.stored_choice)."""
    post = values.get('post')
    return {**values, 'post': config.stored_post(post)} if isinstance(post, dict) else values


def _shown_values(values):
    """Saved values (or changes) back to the labels the menus use (config.shown_choice)."""
    post = values.get('post')
    return {**values, 'post': config.shown_post(post)} if isinstance(post, dict) else values


def stored_choices(values):
    """The chosen preset's working values as settings, including a reset Rescale pipeline."""
    choices = {settings_check.POST_SETTING_NAMES.get(k, k): config.stored_choice(k, v)
               for k, v in (values.get('post') or {}).items()}
    if 'pipeline' in values:
        policy, _ = config.read_rescale_policy(values['pipeline'])
        overrides = config.rescale_overrides(policy)
        choices['rescalePolicy'] = json.dumps(overrides) if overrides else None
    return choices


def _shown(value):
    if isinstance(value, bool):
        return 'On' if value else 'Off'
    return str(value)


def describe(changes, base=None):
    """'Debanding: Off (preset On); Rescale pipeline · Double model: double-max'."""
    parts = []
    for key, value in (changes.get('post') or {}).items():
        was = (base or {}).get('post', {}).get(key)
        parts.append(f'{NAMES.get(key, key)}: {_shown(value)}' + (f' (preset {_shown(was)})' if base is not None
                                                                  and was is not None else ''))
    for key in (changes.get('pipeline') or {}):
        parts.append(PIPELINE_NAMES.get(key, 'Rescale pipeline'))
    return '; '.join(dict.fromkeys(parts))


def short(changes):
    """The names of what differs ('Debanding, Motion' or '3 choices')."""
    names = [NAMES.get(key, key).split(' · ')[0] for key in (changes.get('post') or {})]
    names += ['Rescale pipeline'] * bool(changes.get('pipeline'))
    names = list(dict.fromkeys(names))
    return ', '.join(names) if len(names) <= 2 else f'{len(names)} choices'


def read_values(values, fallback):
    """(values, problems): a preset's stored values this build can run, over `fallback` (the Defaults
    values), and a sentence for each it cannot (its Defaults value runs: off means off)."""
    from .browser_protocol import validate_picture
    out = {'post': dict(fallback.get('post') or {}), 'pipeline': dict(fallback.get('pipeline') or {})}
    problems = []
    for key, value in (values.get('post') or {}).items():
        try:
            out['post'].update(validate_picture({key: value}))
        except ValueError:
            problems.append(f'{NAMES.get(key, key)}: {config.said_value(value)} is no longer offered')
    pipeline = values.get('pipeline')
    if pipeline:
        try:
            policy, said = config.read_rescale_policy({**out['pipeline'], **pipeline})
        except Exception:       # noqa: BLE001 (stored data, any shape)
            problems.append('Rescale pipeline: the saved pipeline could not be read')
        else:
            problems.extend(f'Rescale pipeline: {text}' for text in said)
            out['pipeline'] = config.rescale_data(policy)
    return out, problems


def context(window):
    """What the conditions ask about the video playing (presets.FIELDS): None where it is not known."""
    params = window.video_params or {}
    scale = window.scale_state
    fps = window.filtered_fps()
    rate = fps * window.playback_speed() if fps else None
    gamma = params.get('gamma')
    rng = None
    if getattr(window, 'dv_profile', None):
        rng = 'dv'
    elif gamma:
        rng = gamma if gamma in ('pq', 'hlg') else 'sdr'
    bits, layout = picture_status.pixel_layout(window._pixelformat())
    target = (window.target_params or {}).get('gamma')
    api = window.render_api()
    if api == 'vulkan':
        # the GPU's matrix cores, as Double Max goes by them: a plugin that runs its plain passes because its
        # matrix passes are slower here does not change the renderer's name
        api = 'vk_mc' if window._doubler_mma('max') else 'vk'
    elif api != 'd3d11':
        api = None
    local = getattr(window, 'local_path', None)
    if local is None:
        source = str(getattr(window, 'source', '') or '')
        local = bool(source) and not re.match(r'^[a-z][a-z0-9+.-]*://', source, re.I)
    display = getattr(window, 'display_fps', None)
    return {'srcH': params.get('h'), 'fps': rate, 'outH': scale.shown[1] if scale else None,
            'refresh': display, 'rf': display / rate if display and rate else None,
            'ratio': scale.shown[1] / scale.source[1] if scale and scale.source[1] else None,
            'range': rng, 'hdr': None if rng is None else ('no' if rng == 'sdr' else 'yes'),
            'bits': str(bits) if bits in (8, 10, 12) else None,
            'chroma': {'4:2:0': '420', '4:2:2': '422', '4:4:4': '444'}.get(layout),
            'out': None if not target else ('hdr' if target in ('pq', 'hlg') else 'sdr'), 'api': api,
            'kind': 'local' if local else 'stream'}


def picture_write(method):
    """Two processes can edit different fields of the same JSON record at the same time."""
    @wraps(method)
    def write(self, *args, **kwargs):
        store = self.settings.picture
        if store.format() == QSettings.Format.IniFormat:
            path = store.fileName() + '.edits.lock'
        else:
            folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
            path = str(Path(folder) / (app_ids.ORGANIZATION + '-picture-edits.lock'))
        lock = QLockFile(path)
        lock.setStaleLockTime(0)     # a suspended process still owns its edit
        if not lock.lock():
            self.window.settings_check.write_failed(store)
            return
        try:
            return method(self, *args, **kwargs)
        finally:
            lock.unlock()
    return write


class Presets:
    def __init__(self, window):
        self.window = window
        self._shared = None
        self.defaults = ps.Preset(ps.DEFAULTS, ps.DEFAULTS_NAME)
        self.library = ps.Library(ladder=ps.default_ladder(quality_tiers.LADDER, quality_tiers.ON_AS_SHIPPED))
        self._base = self.library      # the shared library as this window last read or wrote it (merge)
        self.chosen = ps.DEFAULTS      # the menu's choice: in effect where no rule chooses
        self.effect = ps.DEFAULTS      # in effect now
        self.rule = None               # the rule that chose it for this video (None: the menu's choice)
        self.decided = False           # the rules have chosen for the video playing
        self.unknown = frozenset()     # the fields the rules ask about that were not known when they chose
        self.manual = False            # a preset chosen by hand while this video plays: it holds for the video
        self._checked = 0.0
        self._size, self._size_since = None, 0.0     # the shown size and since when (SIZE_SETTLE_S)
        self.migrated = False          # the Defaults preset was made from the saved choices at this start
        self.problems = []             # said once in the Playback log

    # ---------------------------------------------------------------------------------- saved state
    @property
    def settings(self):
        return self.window.settings

    @property
    def shared(self):
        """The settings both desktop players share."""
        if self._shared is None:
            self._shared = settings_check.open_store(SHARED_SCOPE, player=self.settings,
                                                     sibling=SHARED_INI, file=SHARED_FILE)
            self.window.settings_check.watch(self._shared, settings_check.PRESETS)     # saved?
        return self._shared

    def _load_shared(self):
        shared = self.shared
        shared.sync()
        library, problems = ps.read_library(shared.value(LIBRARY_KEY, '') or '', quality_tiers.LADDER,
                                            quality_tiers.ON_AS_SHIPPED, config.shown_post)
        return library, problems

    def restore(self):
        """Read the presets (PlayerWindow._restore, after the saved choices). The first start makes the
        Defaults preset from the saved choices, unchanged (written at once)."""
        own = self.settings
        defaults = ps.read_defaults(own.value(DEFAULTS_KEY, '') or '', config.shown_post)
        if defaults is None:
            defaults = ps.Preset(ps.DEFAULTS, ps.DEFAULTS_NAME, window_values(self.window))
            own.setValue(DEFAULTS_KEY, ps.dump_defaults(defaults, config.stored_post))
            self.migrated = True
        self.defaults = defaults
        self.library, problems = self._load_shared()
        self._base = self.library
        self.problems = list(problems)
        chosen = str(own.value(CHOSEN_KEY, ps.DEFAULTS) or ps.DEFAULTS)
        if self.get(chosen) is None:
            self.problems.append(f'the preset chosen before is no longer there: {ps.DEFAULTS_NAME} is chosen')
            chosen = ps.DEFAULTS
        self.chosen = self.effect = chosen
        for problem in self.problems:
            self.window._player_note(f'Presets: {problem}')
        if self.migrated:
            self.window._player_note(f'Presets: your picture choices are the {ps.DEFAULTS_NAME} preset')

    @property
    def changes(self):
        return {pid: _shown_values(values) for pid, values in self._record(CHANGES_KEY).items()
                if isinstance(values, dict)}

    def _record(self, key):
        try:
            values = json.loads(self.settings.value(key, '') or '{}')
        except (TypeError, ValueError):
            return {}
        return values if isinstance(values, dict) else {}

    def _chosen(self):
        return self.settings.value(CHOSEN_KEY, ps.DEFAULTS) or ps.DEFAULTS

    def saved_working(self, pid):
        """Read the selected preset's ordinary keys or another preset's saved working edits."""
        base, _ = self.runnable(pid)
        if pid != self._chosen():
            return ps.over(base, self.changes.get(pid, {}))
        post = {}
        for key, (_, kind) in WIDGETS.items():
            name = settings_check.POST_SETTING_NAMES.get(key, key)
            if self.settings.contains(name):
                post[key] = (self.settings.value(name, False, bool) if kind == 'check'
                             else config.shown_choice(key, self.settings.value(name)))
        pipeline = config.rescale_data(config.read_rescale_policy(self._record('rescalePolicy'))[0])
        return read_values(ps.over(base, {'post': post, 'pipeline': pipeline}), self.defaults.values)[0]

    def _keep_changes(self, pid, changes):
        records = self._record(CHANGES_KEY)
        if changes:
            records[pid] = _stored_values(changes)
        else:
            records.pop(pid, None)
        if records:
            self.settings.setValue(CHANGES_KEY, json.dumps(records))
        else:
            self.settings.remove(CHANGES_KEY)

    def connect_edits(self):
        """After restore, the controls also save direct edits made in the desktop window."""
        w = self.window
        for key, (name, kind) in WIDGETS.items():
            widget = getattr(w, name)
            signal = widget.toggled if kind == 'check' else widget.currentTextChanged
            signal.connect(lambda _, k=key: w.widget_edited(k))
        for key in ('strength', 'grain'):
            getattr(w, key).valueChanged.connect(lambda _, k=key: w.picture_edited(fine=(k,)))

    @picture_write
    def edit(self, post, pipeline, fine):
        """Write just the fields the viewer chose, under the preset this window is editing."""
        self.settings.sync()
        w = self.window
        edits = {'post': {k: v for k, v in picture_values(w).items() if k in post},
                 'pipeline': {k: v for k, v in config.rescale_data(w.rescale_policy).items() if k in pipeline}}
        if self.effect != self._chosen():
            self.sync()
            base, _ = self.runnable(self.effect)
            working = ps.over(ps.over(base, self.changes.get(self.effect, {})), edits)
            self._keep_changes(self.effect, ps.difference(working, base))
        else:
            for key, value in stored_choices({'post': edits['post']}).items():
                self.settings.setValue(key, value)
            if pipeline:
                record = self._record('rescalePolicy')
                overrides = config.rescale_overrides(w.rescale_policy)
                for key in pipeline:
                    if key in overrides:
                        record[key] = overrides[key]
                    else:
                        record.pop(key, None)
                if record:
                    self.settings.setValue('rescalePolicy', json.dumps(record))
                else:
                    self.settings.remove('rescalePolicy')
        if 'debandStrength' in post and self.effect == self._chosen():
            fine = ('strength', 'grain')
        for key in fine:
            self.settings.setValue(key, getattr(w, key).value())
        self.settings.sync()

    def _write_selected(self, values):
        threshold, grain = self.window.deband_fine(values['post'].get('debandStrength'))
        for key, value in stored_choices(values).items():
            if value is None:
                self.settings.remove(key)
            else:
                self.settings.setValue(key, value)
        self.settings.setValue('strength', threshold)
        self.settings.setValue('grain', grain)

    def select(self, pid, values, *, discard=None):
        previous = self._chosen()
        if previous != pid and previous != discard and self.get(previous) is not None:
            base, _ = self.runnable(previous)
            self._keep_changes(previous, ps.difference(self.saved_working(previous), base))
        if discard is not None:
            self._keep_changes(discard, {})
        self._keep_changes(pid, {})
        self.settings.setValue(CHOSEN_KEY, pid)
        self._write_selected(values)
        self.settings.sync()

    def save_shared(self):
        """Write this window's changes into the shared library as saved now (the other player's stay). True when
        the other player's changes came in."""
        theirs, _ = self._load_shared()
        merged = ps.merge(self._base, self.library, theirs)
        came = merged != self.library
        self.library = merged
        shared = self.shared
        shared.setValue(LIBRARY_KEY, ps.dump_library(self.library, config.stored_post))
        shared.sync()
        self._base = self.library
        return came

    def sync(self):
        """The other player's edits, taken in (a video opens, the presets page shows). True when some came in."""
        self.settings.sync()
        defaults = ps.read_defaults(self.settings.value(DEFAULTS_KEY, '') or '', config.shown_post)
        if defaults is not None:
            self.defaults = defaults
        theirs, _ = self._load_shared()
        if theirs == self._base:
            return False
        merged = ps.merge(self._base, self.library, theirs)
        self._base = theirs
        came = merged != self.library
        self.library = merged
        if self.get(self.chosen) is None:
            self.chosen = ps.DEFAULTS
        if self.get(self.effect) is None:
            self._gone(self.effect)
        return came

    # ---------------------------------------------------------------------------------- the presets
    def all(self):
        return (self.defaults, *self.library.presets)

    def get(self, pid):
        return next((p for p in self.all() if p.id == pid), None)

    def name(self, pid=None):
        preset = self.get(self.effect if pid is None else pid)
        return preset.name if preset is not None else ps.DEFAULTS_NAME

    def full(self, pid):
        """A preset's values over the Defaults' (a preset saved by an older build may lack a choice)."""
        preset = self.get(pid) or self.defaults
        if preset.id == ps.DEFAULTS:
            return ps.over({}, preset.values)
        return ps.over(self.defaults.values, preset.values)

    def runnable(self, pid):
        """(values, problems) of a preset as this build can run them."""
        return read_values(self.full(pid), self.defaults.values)

    def working(self):
        """The preset in effect's working state: its values with the changes made since."""
        return self.window.preset_working()

    def changed(self, pid=None):
        """The changes of a preset since it was saved ({} when none): live for the one in effect."""
        pid = self.effect if pid is None else pid
        if pid == self.effect:
            values, _ = self.runnable(pid)
            return ps.difference(self.working(), values)
        return dict(self.changes.get(pid) or {})

    def locks(self):
        """The stages the preset in effect locks."""
        preset = self.get(self.effect)
        return preset.locks if preset is not None else frozenset()

    def ladder(self):
        return self.library.ladder or ps.default_ladder(quality_tiers.LADDER, quality_tiers.ON_AS_SHIPPED)

    # ---------------------------------------------------------------------------------- in effect
    def switch(self, pid, rule=None, why='', *, force=False):
        """Put preset `pid` in effect (its values with the changes it has), keeping the unsaved changes of the one
        it replaces. Said in the Playback log."""
        self.rule = rule
        if pid == self.effect and not force:
            return False
        self.effect = pid
        _, problems = self.runnable(pid)
        target = self.saved_working(pid)
        self.window.apply_preset(target)
        for problem in problems:
            self.window._player_note(f'Presets: {self.name(pid)}: not used, the default runs: {problem}')
        self.window._player_note(f'Presets: {self.name(pid)}' + (f' ({why})' if why else ''))
        if self.window.video_params:
            self.window.show_text(f'Preset: {self.name(pid)}', 2000)     # the picture changes: said on it too
        self.window.presets_changed()
        return True

    def video_known(self):
        """The video's source and output are known: the selection rules choose its preset, once per video, and
        again when a field a rule asks about becomes known later (fields_known). A preset chosen by hand while
        the video plays holds for it: the rules do not choose over it (until a rule is edited, or the next video)."""
        if self.decided:
            return
        self.decided = True
        if not self.manual:
            self._decide()

    def fields_known(self):
        """After any property of the video or the output changed, at most every RECHECK_S: where a field a rule
        asks about was not known when the rules chose (the output's signal, Dolby Vision, the GPU interface, the
        display's rate…) and is known now, the rules choose again; and where a step of the ladder has a
        condition, Fit to this GPU's plan is checked again (a resize, another output or rate: a step whose
        condition no longer holds is undone, _tier_replan). Nothing to do without either."""
        conditions = [s.when for s in self.ladder().steps.values() if s.on and s.when]
        late = self.decided and self.unknown and not self.manual
        if not late and not conditions:
            return
        now = time.monotonic()
        scale = self.window.scale_state
        if scale != self._size:
            self._size, self._size_since = scale, now
        if now - self._checked < RECHECK_S:
            return
        self._checked = now
        if late:
            ctx = context(self.window)
            if any(ctx.get(name) is not None for name in self.unknown):
                self._decide()          # (presets_changed: the plan too)
                return
        if conditions:
            sized = any(clause[0] in SIZE_FIELDS for when in conditions for clause in when)
            if sized and now - self._size_since < SIZE_SETTLE_S:
                return      # the window is being resized: judged once the size holds (no re-apply per step)
            self.window._tier_replan()

    def _decide(self):
        ctx = context(self.window)
        self.unknown = frozenset(clause[0] for rule in self.library.rules if rule.on for clause in rule.when
                                 if ctx.get(clause[0]) is None)
        rule = ps.choose(self.library.rules, {p.id for p in self.all()}, ctx)
        if rule is not None:
            self.switch(rule.preset, rule, f'rule: {ps.condition_text(rule.when)}')
        else:
            self.switch(self.chosen, None, '' if self.effect == self.chosen else 'chosen in the menu')
        self.window.presets_changed()

    def file_changed(self):
        """Another video starts: the rules choose again once it is known."""
        self.decided = False
        self.manual = False
        self.sync()

    def file_closed(self):
        """Nothing plays (the local player's home page): the menu's preset is in effect again."""
        self.decided = False
        self.switch(self.chosen)
        self.rule = None

    def _gone(self, pid):
        """The preset in effect was deleted (here or by the other player): Defaults (or the chosen) instead."""
        target = self.chosen if self.get(self.chosen) is not None else ps.DEFAULTS
        self.effect = target
        self.rule = None
        self.window.apply_preset(self.saved_working(target))
        self.window._player_note(f'Presets: the preset in effect was deleted: {self.name(target)}')

    # ---------------------------------------------------------------------------------- texts
    def row_value(self):
        """The Post-processing row: 'Defaults', 'Defaults · changed', 'Anime · by rule'."""
        parts = [self.name()]
        if self.rule is not None:
            parts.append('by rule')
        if self.changed():
            parts.append('changed')
        return ' · '.join(parts)

    def status(self):
        """The Preset page's first line."""
        text = f'In effect: {self.name()}'
        if self.rule is not None:
            text += f', chosen by the rule {ps.condition_text(self.rule.when)}'
        elif self.effect != ps.DEFAULTS or self.library.presets:
            text += ', chosen here'
        live = self.changed()
        if live:
            values, _ = self.runnable(self.effect)
            text += f' · changed: {describe(live, values)}'
        return text

    # ---------------------------------------------------------------------------------- commands
    def _store(self, preset):
        """Write Defaults to the picture settings or a named preset to the shared library."""
        if preset.id == ps.DEFAULTS:
            self.defaults = preset
            self.settings.setValue(DEFAULTS_KEY, ps.dump_defaults(preset, config.stored_post))
            return
        self.library = ps.replace(self.library, presets=tuple(preset if p.id == preset.id else p
                                                              for p in self.library.presets))
        self.save_shared()

    def save_values(self, values, pid=None):
        """Save `values` into preset `pid` (the one in effect): an explicit save to a preset."""
        pid = self.effect if pid is None else pid
        preset = self.get(pid)
        self._store(ps.replace(preset, values=values))
        self._keep_changes(pid, {})
        if pid == self._chosen():
            self._write_selected(values)
        self.settings.sync()
        self.window._player_note(f'Presets: saved to {preset.name}')
        self.window.presets_changed()

    @picture_write
    def save_file_choices(self, own):
        self.sync()
        values = self.saved_working(self.effect)
        for part in ('post', 'pipeline'):
            values[part].update(own.get(part, {}))
        self.save_values(values)
        return values

    @picture_write
    def command(self, change):
        """A menu command (preset_menu rows' `change`; validated for the browser by browser_protocol)."""
        op = change.get('op')
        w = self.window
        self.sync()
        if op == 'choose':
            pid = change['id']
            if self.get(pid) is None:
                return
            self.chosen = pid
            if w.video_params:
                self.manual, self.unknown = True, frozenset()       # holds for this video (no late re-decide)
            if not self.switch(pid, None, 'chosen in the menu', force=True) or not w.video_params:
                w.show_text(f'Preset: {self.name(pid)}', 2000)      # (switch says it while a video plays)
            self.select(pid, self.working())
        elif op == 'save':
            values = self.saved_working(self.effect)
            self.save_values(values)
            w.apply_preset(values)
            w.show_text(f'Saved to the preset {self.name()}', 2500)
        elif op == 'back':
            values, _ = self.runnable(self.effect)
            w.apply_preset(values)
            self._keep_changes(self.effect, {})
            if self.effect == self._chosen():
                self._write_selected(values)
            self.settings.sync()
            w.show_text(f'Picture choices: back to the preset {self.name()}', 2500)
        elif op == 'new':
            self.new_preset(self.saved_working(self.effect))
        elif op == 'delete':
            pid = change['id']
            if pid == ps.DEFAULTS or self.get(pid) is None:
                return
            name = self.name(pid)
            self.library = ps.replace(self.library, presets=tuple(p for p in self.library.presets if p.id != pid),
                                      rules=tuple(r for r in self.library.rules if r.preset != pid))
            self._keep_changes(pid, {})
            selected = self._chosen() == pid
            if selected:
                self.chosen = ps.DEFAULTS
            self.save_shared()
            if self.effect == pid:
                self._gone(pid)
            if selected:
                self.select(ps.DEFAULTS, self.saved_working(ps.DEFAULTS), discard=pid)
            w._player_note(f'Presets: {name} deleted')
            w.show_text(f'Preset deleted: {name}', 2500)
        elif op == 'rename':
            name = ps.clean_name(change.get('name'))
            preset = self.get(change.get('id'))
            if not name or preset is None or preset.id == ps.DEFAULTS:
                return
            self._store(ps.replace(preset, name=name))
        elif op == 'lock':
            preset = self.get(self.effect)
            stage = change['stage']
            locks = preset.locks | {stage} if change['on'] else preset.locks - {stage}
            self._store(ps.replace(preset, locks=frozenset(locks)))
            w._player_note(f'Presets: {preset.name}: Fit to this GPU ' + ('never steps ' if change['on'] else 'may step ')
                           + f'{ps.STAGE_NAMES[stage]} down')
        elif op == 'rule':
            preset = change.get('preset')
            if preset is not None and self.get(preset) is None:
                return
            self.library = ps.replace(self.library, rules=ps.set_rule(self.library.rules, change['condition'], preset))
            self.save_shared()
            if w.video_params:
                self.manual = False
                self._decide()          # the rules choose again for the video playing
        elif op == 'unrule':
            # the rule as the page showed it (its conditions and preset), never by place: another player's edit
            # may have changed the list since
            when, preset = ps.read_when(change.get('when'))[0], change.get('preset')
            gone = next((r for r in self.library.rules if r.when == when and r.preset == preset), None)
            if gone is not None:
                self.library = ps.replace(self.library, rules=tuple(r for r in self.library.rules if r is not gone))
                self.save_shared()
                if w.video_params:
                    self.manual = False
                    self._decide()
        elif op in ('mode', 'nothing', 'step', 'when', 'move', 'ladder_reset'):
            self._ladder(op, change)
        w.presets_changed()

    def new_preset(self, values, name=None):
        """A new preset of `values` (the locks of the one in effect), chosen and in effect: the changes of the one
        it came from are in it, so that one is back to its saved values."""
        if len(self.library.presets) >= ps.MAX_PRESETS - 1:
            self.window.show_text(f'At most {ps.MAX_PRESETS} presets', 2500)
            return None
        pid = ps.new_id(self.library)
        name = ps.clean_name(name) or ps.new_name({p.name for p in self.all()})
        preset = ps.Preset(pid, name, values, self.locks())
        self.library = ps.replace(self.library, presets=(*self.library.presets, preset))
        self.save_shared()
        previous = self.effect
        self.effect = self.chosen = pid
        self.rule = None
        self.select(pid, values, discard=previous)
        self.window.apply_preset(values)
        self.window._player_note(f'Presets: {name} made from the choices in effect')
        self.window.show_text(f'New preset: {name}', 2500)
        self.window.presets_changed()
        return pid

    def _ladder(self, op, change):
        ladder = self.ladder()
        if op == 'mode':
            ladder = ps.replace(ladder, mode=change['mode'])
        elif op == 'nothing':
            ladder = ps.replace(ladder, nothing=change['nothing'])
        elif op == 'step':
            step = change['id']
            ladder = ps.replace(ladder, steps={**ladder.steps, step: ps.replace(ladder.steps[step], on=change['on'])})
        elif op == 'when':
            step, key = change['id'], change['condition']
            when = ps.CONDITIONS[key][1] if key else ()
            ladder = ps.replace(ladder, steps={**ladder.steps, step: ps.replace(ladder.steps[step], when=when)})
        elif op == 'move':
            order = list(ladder.order)
            i = order.index(change['id'])
            j = max(0, min(len(order) - 1, i + change['by']))
            order.insert(j, order.pop(i))
            ladder = ps.replace(ladder, order=tuple(order))
        else:
            ladder = ps.default_ladder(quality_tiers.LADDER, quality_tiers.ON_AS_SHIPPED)
        self.library = ps.replace(self.library, ladder=ladder)
        self.save_shared()
        self.window._player_note(f'Fit to this GPU: the step-down ladder changed ({ps.MODES[ladder.mode]})')

    def import_flow(self, path):
        """The flow page's export (docs/dev/fit-to-gpu-flow.html, Export presets) as presets, rules and the ladder:
        added to the presets (named as on the page), its rules and ladder in place of these; a file without
        rules or without a ladder keeps the player's own. Returns (count, problems, replaced): replaced
        names what the file's took the place of, in the toast's words ('rules', 'step-down ladder')."""
        data = json.loads(Path(path).read_text(encoding='utf-8'))

        def pipeline_of(gate, model, above, below, chroma):
            return flow_pipeline(self.defaults.values.get('pipeline') or {}, gate, model, above, below, chroma)
        presets, rules, ladder, problems = ps.import_flow(data, self.defaults.values, quality_tiers.LADDER,
                                                         quality_tiers.ON_AS_SHIPPED, pipeline_of, self.ladder())
        names = {p.name for p in self.all()}
        library = self.library
        ids = {}
        for preset in presets:
            if len(library.presets) >= ps.MAX_PRESETS - 1:
                problems.append(f'{preset.name}: left out (at most {ps.MAX_PRESETS} presets)')
                continue
            pid = ps.new_id(library)
            name = preset.name if preset.name not in names else ps.new_name(names)
            names.add(name)
            ids[preset.id] = pid
            library = ps.replace(library, presets=(*library.presets, ps.replace(preset, id=pid, name=name)))
        replaced = []
        if rules is not None:
            rules = tuple(ps.replace(r, preset=ids[r.preset]) for r in rules if r.preset in ids)
            library = ps.replace(library, rules=rules)
            replaced.append('rules')
        if ladder is not None:
            library = ps.replace(library, ladder=ladder)
            replaced.append('step-down ladder')
        self.library = library
        self.save_shared()
        for problem in problems:
            self.window._player_note(f'Presets: imported: {problem}')
        self.window._player_note(
            f'Presets: imported {len(ids)} presets · '
            + (f'selection rules replaced ({len(rules)} from the file)' if rules is not None else 'selection rules kept')
            + ' · step-down ladder ' + ('replaced' if ladder is not None else 'kept'))
        if self.window.video_params and rules is not None:
            self.manual = False         # the imported rules are the newest choice
            self._decide()
        self.window.presets_changed()
        return len(ids), problems, tuple(replaced)

    # ---------------------------------------------------------------------------------- Fit to this GPU
    def plan(self):
        """Fit to this GPU's plan for the preset in effect now (quality_tiers.Plan): the steps on in the ladder
        whose condition holds now and whose stages the preset does not lock."""
        ladder = self.ladder()
        ctx = context(self.window)
        locks = self.locks()
        allowed = frozenset(step for step in ladder.order
                            if ladder.steps[step].on and ps.holds(ladder.steps[step].when, ctx)
                            and not set(quality_tiers.STEP_STAGES[step]) & locks)
        return quality_tiers.Plan(ladder.order, allowed, ladder.mode, ladder.nothing)

    def held(self, step):
        """Why Fit to this GPU may not take `step` now ('' when it may): off in the ladder, its condition does not
        hold, or the preset in effect locks its stage."""
        ladder = self.ladder()
        setting = ladder.steps.get(step)
        if setting is None or not setting.on:
            return 'off in the step-down ladder'
        locked = [ps.STAGE_NAMES[s] for s in quality_tiers.STEP_STAGES[step] if s in self.locks()]
        if locked:
            return f'{" and ".join(locked)} locked in the preset {self.name()}'
        if not ps.holds(setting.when, context(self.window)):
            return f'only when {ps.condition_text(setting.when)}'
        return ''


def flow_pipeline(base, gate, model, above, below, chroma):
    """The flow page's Rescale fields as rescale_data over `base` (the Defaults' pipeline): Double from (a
    threshold or off), the Double model, the chain from 1x (Upscale or Lanczos) and below 1x (Downscale or
    Mitchell), the chroma upscaler."""
    policy, _ = config.read_rescale_policy(dict(base))
    if chroma is not None:
        name = {'chroma': config.CHROMA_PLUGIN, 'spline36': 'spline36', 'bilinear': 'bilinear'}.get(chroma)
        if name is None:
            raise ValueError(f'chroma {chroma!r}')
        policy = policy._replace(chroma=name)
    if model is not None:
        name = {'movie': config.DOUBLER, 'max': config.DOUBLER_MAX, 'stream': config.DOUBLER_STREAM}.get(model)
        if name is None:
            raise ValueError(f'model {model!r}')
        policy = policy._replace(double=name)
    if gate is not None or above is not None or below is not None:
        threshold = policy.double_above
        if gate is not None:
            threshold = float('inf') if gate == 'off' else float(gate)
        upscale = (above or 'upscale') == 'upscale'
        downscale = (below or 'downscale') == 'downscale'
        if above not in (None, 'upscale', 'lanczos') or below not in (None, 'downscale', 'mitchell'):
            raise ValueError('a scaling step the players do not offer')
        policy = policy._replace(bands=config.rescale_bands(config.snap_gate(threshold) if threshold != float('inf')
                                                            else threshold, downscale, upscale))
    return config.rescale_data(policy)


__all__ = ['Presets', 'SHARED_SCOPE', 'WIDGETS', 'context', 'describe', 'picture_values', 'read_values', 'short',
           'window_values', 'stored_choices']
