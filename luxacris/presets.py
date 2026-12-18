# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Presets of the picture chain (design 11.20 "Presets").

Pure: no Qt, no mpv. Both desktop players use it through ``preset_player.Presets``; the browser's
in-page menu shows the YouTube player's.

- **A preset** is a named set of picture choices (the Post-processing choices, ``POST_KEYS``, and the
  Rescale pipeline, ``config.rescale_data``) with a lock per stage (``STAGES``): Fit to this GPU never
  steps a locked stage down while the preset is in effect.
- **Defaults** is made from the saved picture choices at first start. Both players share it, the other
  presets, the selection rules and the step-down ladder
  (``Library``), merged on save so two open players never undo each other's edits (``merge``).
- **Selection rules** choose the preset of a video from its source and output (``choose``): the first
  rule that is on and whose conditions all hold, else the preset chosen in the menu.
- **The step-down ladder** (``Ladder``): Fit to this GPU's steps in their order, each on or off and with
  a condition, and how the ladder runs (``MODES``) and what it does when no step makes the frame fit
  (``NOTHING``). quality_tiers.decide takes it as a ``quality_tiers.Plan``.
- **Changed only as presets**: an ordinary change of a setting is remembered
  but never modifies the preset in effect (``difference`` against the preset is its ``· changed``);
  Save to preset and Back to preset are explicit.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import json
import math
import random
import re

DEFAULTS = 'defaults'
DEFAULTS_NAME = 'Defaults'
VERSION = 1
# The step-down ladder's own version (Ladder.to_json; the flow page's `ladderVersion`), and the steps that became
# shipped steps at each: a ladder written before holds such a step as a candidate, off at the candidates' place, which
# was its default then (promoted). Version 3: Sharpen off, then mpv built-in in place of Deband, on as shipped at the
# ladder's end (quality_tiers.ON_AS_SHIPPED).
LADDER_VERSION = 3
PROMOTED = {2: ('denoise_temporal',), 3: ('sharpen', 'deband')}
# The steps the players no longer offer, by their id and the page's: a saved ladder (read_ladder) or an export of
# the page (import_flow) from before holds them, and leaves them out without a word, as the page's upgrade() does.
RETIRED = {'chroma': 'chroma_plugin', 'downscale': 'downscale_mitchell'}
MAX_PRESETS = 24            # a storage bound for the menus, not a target
NAME_LIMIT = 40
# The Post-processing choices a preset holds: set_picture's keys (local_film.WIDGETS reads them).
POST_KEYS = ('deinterlace', 'denoise', 'denoiser', 'denoiseTemporal', 'artifacts', 'restorer', 'deband',
             'debander', 'debandStrength', 'brightness', 'contrast', 'saturation', 'rescale', 'motion', 'sharpen',
             'sharpener', 'dither', 'gpuFit')
# The stages a preset can lock against Fit to this GPU, in pipeline order (config.PIPELINE), and their names.
STAGES = ('denoise', 'restore', 'deband', 'chroma', 'double', 'downscale', 'sharpen', 'dither')
STAGE_NAMES = {'denoise': 'Denoise', 'restore': 'Restore', 'deband': 'Deband', 'chroma': 'Chroma', 'double': 'Double',
               'downscale': 'Downscale', 'motion': 'Motion', 'sharpen': 'Sharpen', 'dither': 'Dither'}

# ------------------------------------------------------------------------------------------ conditions
# What a condition can ask about the video (the context the player builds when the video's source and
# output are known: preset_player.context). A field whose value is not known never matches.
FIELDS = {
    'srcH': ('Source height', 'num'),
    'fps': ('Video frame rate', 'num'),             # after deinterlacing, times the playback speed
    'outH': ('Shown height', 'num'),                # the picture as shown (scaled to the window)
    'refresh': ('Display refresh', 'num'),
    'rf': ('Display refresh ÷ video frame rate', 'num'),
    'ratio': ('Scale', 'num'),                      # shown height / source height
    'range': ('Dynamic range', {'sdr': 'SDR', 'pq': 'HDR10 (PQ)', 'hlg': 'HLG', 'dv': 'Dolby Vision'}),
    'hdr': ('HDR source', {'yes': 'yes', 'no': 'no'}),
    'bits': ('Bit depth', {'8': '8', '10': '10', '12': '12'}),
    'chroma': ('Chroma', {'420': '4:2:0', '422': '4:2:2', '444': '4:4:4'}),
    'out': ('Output signal', {'sdr': 'SDR', 'hdr': 'HDR'}),
    'api': ('Renderer', {'vk_mc': 'Vulkan · matrix cores', 'vk': 'Vulkan', 'd3d11': 'Direct3D 11'}),
    'kind': ('Source kind', {'local': 'local file', 'stream': 'stream'}),
}
NUM_OPS = {'>=': '≥', '<=': '≤', '>': '>', '<': '<', '=': '='}
ENUM_OPS = {'is': 'is', 'not': 'is not'}

# The conditions the menus offer (selection rules and ladder steps): one row each, in this order. A rule
# or step condition made elsewhere (imported from docs/dev/fit-to-gpu-flow.html) is kept and shown as text.
CONDITIONS = {
    'sd': ('Source 576p or less', (('srcH', '<=', 576),)),
    'below1080': ('Source below 1080p', (('srcH', '<', 1080),)),
    'uhd': ('Source 2160p', (('srcH', '>=', 2160),)),
    'hdr': ('HDR source', (('hdr', 'is', 'yes'),)),
    'sdr': ('SDR source', (('hdr', 'is', 'no'),)),
    'hfr': ('Video above 30 fps', (('fps', '>', 30),)),
    'fast': ('Display twice the video rate or more', (('rf', '>=', 2),)),
    'shown2160': ('Shown at 2160p or more', (('outH', '>=', 2160),)),
    'shown_below2160': ('Shown below 2160p', (('outH', '<', 2160),)),
    'hdr_out': ('HDR output', (('out', 'is', 'hdr'),)),
    'stream': ('Streams', (('kind', 'is', 'stream'),)),
    'vulkan': ('Vulkan', (('api', 'not', 'd3d11'),)),
    'd3d11': ('Direct3D 11', (('api', 'is', 'd3d11'),)),
}
ALWAYS = 'Always'


def clause_valid(clause):
    """A clause (field, op, value) as stored: a known field, an operator of its kind, a value it takes."""
    if not isinstance(clause, (list, tuple)) or len(clause) != 3:
        return False
    name, op, value = clause
    if not isinstance(name, str) or not isinstance(op, str):
        return False
    spec = FIELDS.get(name)
    if spec is None:
        return False
    if spec[1] == 'num':
        return (op in NUM_OPS and not isinstance(value, bool) and isinstance(value, (int, float))
                and math.isfinite(value))
    return op in ENUM_OPS and value in spec[1]


def clause_ok(clause, context):
    name, op, value = clause
    have = context.get(name)
    if have is None:
        return False            # not known: no condition on it holds
    if FIELDS[name][1] == 'num':
        try:
            have = float(have)
        except (TypeError, ValueError):
            return False
        return {'>=': have >= value - 1e-9, '<=': have <= value + 1e-9, '>': have > value + 1e-9,
                '<': have < value - 1e-9, '=': abs(have - value) < 1e-6}[op]
    return (have != value) if op == 'not' else (have == value)


def holds(when, context):
    """Every clause holds (an empty condition always does)."""
    return all(clause_ok(clause, context) for clause in when)


def clause_text(clause):
    name, op, value = clause
    label, kind = FIELDS[name]
    if kind == 'num':
        return f'{label} {NUM_OPS[op]} {value:g}'
    return f'{label} {ENUM_OPS[op]} {kind[value]}'


def condition_id(when):
    """The catalogue id of a condition ('' for Always, None for one the menus do not offer)."""
    when = tuple(tuple(c) for c in when)
    if not when:
        return ''
    return next((key for key, (_, clauses) in CONDITIONS.items() if clauses == when), None)


def condition_text(when):
    """'Always', a catalogue label ('Shown at 2160p or more'), or the clauses joined by 'and'."""
    key = condition_id(when)
    if key == '':
        return ALWAYS
    if key is not None:
        return CONDITIONS[key][0]
    return ' and '.join(clause_text(c) for c in when)


def read_when(data):
    """A stored condition: its valid clauses (and whether any was dropped)."""
    if not isinstance(data, (list, tuple)):
        return (), data is not None
    clauses = tuple((c[0], c[1], c[2]) for c in data if clause_valid(c))
    return clauses, len(clauses) != len(data)


# ------------------------------------------------------------------------------------------ presets
@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    values: dict = field(default_factory=dict)     # {'post': {key: value}, 'pipeline': rescale_data}
    locks: frozenset = frozenset()

    def to_json(self, stored=None):
        return {'id': self.id, 'name': self.name, 'values': _stored_values(self.values, stored),
                'locks': sorted(self.locks)}


def values_of(post, pipeline):
    """A preset's values from the choices in effect (set_picture keys, rescale_data)."""
    return {'post': {key: post[key] for key in POST_KEYS if key in post}, 'pipeline': dict(pipeline)}


def difference(now, base):
    """{part: {key: value}} of `now` where it differs from `base` (parts without one left out)."""
    found = {}
    for part, values in now.items():
        changed = {key: value for key, value in values.items() if (base.get(part) or {}).get(key) != value}
        if changed:
            found[part] = changed
    return found


def over(base, changes):
    """`base` with `changes` over it, part by part."""
    return {part: {**(base.get(part) or {}), **(changes.get(part) or {})} for part in {*base, *changes}}


def _stored_values(values, stored=None):
    """A preset's values as saved: `stored` (config.stored_post) turns its post-processing choices into
    their stored keys, so a menu label's wording is not part of the saved data."""
    if stored is None or not isinstance(values.get('post'), dict):
        return values
    return {**values, 'post': stored(values['post'])}


def _read_values(data, shown=None):
    """Values as saved, back to the choices in effect: `shown` (config.shown_post) turns stored keys into
    the labels the menus use; a value it does not know stays as saved (preset_player.read_values says so)."""
    if not isinstance(data, dict):
        return {}
    out = {}
    post = data.get('post')
    if isinstance(post, dict):
        out['post'] = {k: v for k, v in post.items() if k in POST_KEYS}
        if shown is not None:
            out['post'] = shown(out['post'])
    pipeline = data.get('pipeline')
    if isinstance(pipeline, dict):
        out['pipeline'] = dict(pipeline)
    return out


def _read_locks(data):
    return frozenset(s for s in (data or ()) if s in STAGES) if isinstance(data, (list, tuple)) else frozenset()


def read_preset(data, problems=None, shown=None):
    """A Preset from stored data, or None (said in problems); `shown` as in _read_values."""
    if not isinstance(data, dict) or not isinstance(data.get('id'), str) or not data['id']:
        if problems is not None:
            problems.append('a preset could not be read')
        return None
    name = data.get('name') if isinstance(data.get('name'), str) and data.get('name').strip() else data['id']
    return Preset(data['id'], name.strip()[:NAME_LIMIT], _read_values(data.get('values'), shown),
                  _read_locks(data.get('locks')))


def read_defaults(text, shown=None):
    """This player's Defaults preset as saved (presets/defaults), or None when it was never written."""
    if not text:
        return None
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return Preset(DEFAULTS, DEFAULTS_NAME, _read_values(data.get('values'), shown), _read_locks(data.get('locks')))


def dump_defaults(preset, stored=None):
    return json.dumps({'values': _stored_values(preset.values, stored), 'locks': sorted(preset.locks)})


@dataclass(frozen=True)
class Rule:
    when: tuple            # ((field, op, value), ...): all hold
    preset: str            # the preset id it chooses
    on: bool = True

    def to_json(self):
        return {'when': [list(c) for c in self.when], 'preset': self.preset, 'on': self.on}


def choose(rules, presets, context):
    """The first rule that is on, names a preset that exists and whose condition holds, or None."""
    for rule in rules:
        if rule.on and rule.preset in presets and rule.when and holds(rule.when, context):
            return rule
    return None


# ------------------------------------------------------------------------------------------ the ladder
MODES = {'ranked': 'Least quality lost first',
         'prune': 'In order, then drop steps no longer needed',
         'cumulative': 'In order until the frame fits',
         'least': 'Least total loss'}
MODE_TIPS = {'ranked': 'The default: tries the combinations of the steps that are on, early ladder steps first, and '
                       'takes the first that fits.',
             'prune': 'Takes the steps one after another in the ladder order until the frame fits, then gives '
                      'back each earlier step the frame no longer needs.',
             'cumulative': 'Takes the steps one after another in the ladder order until the frame fits.',
             'least': 'Every combination of the steps that are on: the one that fits with the least total '
                      'quality lost, from measured figures; steps without a measured figure only when '
                      'nothing with one fits.'}
NOTHING = {'nothing': 'Give up nothing; say frames drop', 'most': 'Take every step that helps; frames still drop'}


@dataclass(frozen=True)
class StepSetting:
    on: bool
    when: tuple = ()


@dataclass(frozen=True)
class Ladder:
    order: tuple                      # step ids, in the ladder's order
    steps: dict                       # step id -> StepSetting
    mode: str = 'ranked'
    nothing: str = 'nothing'

    def to_json(self):
        return {'version': LADDER_VERSION, 'order': list(self.order), 'mode': self.mode, 'nothing': self.nothing,
                'steps': {k: {'on': s.on, 'when': [list(c) for c in s.when]} for k, s in self.steps.items()}}


def default_ladder(order, shipped):
    """The shipped ladder: every step in `order`, the `shipped` ones on (the players' steps), the others
    (the candidate steps) off, no conditions, the players' order."""
    return Ladder(tuple(order), {step: StepSetting(step in shipped) for step in order})


def with_new_steps(stored, order):
    """A stored or imported step order with the steps it lacks put in at their shipped place (`order`): each right
    after the nearest step before it in `order` that is there, or first. A stored ladder holds every step the
    players had when it was written, and the planning page exports its
    whole ladder, so a step one lacks is newer than it, and no user can have moved it. Steps not in `order` are
    dropped."""
    seq = list(dict.fromkeys(s for s in stored if s in order))
    for i, step in enumerate(order):
        if step not in seq:
            before = [s for s in order[:i] if s in seq]
            seq.insert(seq.index(before[-1]) + 1 if before else 0, step)
    return tuple(seq)


def promoted(version, settings, shipped):
    """The steps that became shipped since a ladder of `version` was written (PROMOTED) and that it still holds as
    it held them by default, off (`settings`: step id -> whether it is on; a step it lacks is new to it anyway): they
    take their shipped place and setting. One the viewer had turned on keeps its place."""
    version = version if isinstance(version, int) and not isinstance(version, bool) else 1
    return {step for v, steps in PROMOTED.items() if version < v for step in steps
            if step in shipped and step in settings and not settings[step]}


def read_ladder(data, order, shipped, problems=None):
    """The ladder as stored, over the shipped one: unknown steps dropped, new steps put in at their shipped
    place (with_new_steps) with their shipped setting, and so are the steps that became shipped since it was
    written that it holds off (promoted)."""
    base = default_ladder(order, shipped)
    if not isinstance(data, dict):
        return base
    raw = data.get('steps') if isinstance(data.get('steps'), dict) else {}
    moved = promoted(data.get('version'), {k: bool(v.get('on')) for k, v in raw.items() if isinstance(v, dict)},
                     shipped)
    stored = ([s for s in data.get('order') or () if s in base.steps and s not in moved]
              if isinstance(data.get('order'), list) else [])
    seq = with_new_steps(stored, order)
    steps = dict(base.steps)
    for key, value in raw.items():
        if key not in steps or not isinstance(value, dict):
            continue
        when, dropped = read_when(value.get('when'))
        if dropped and problems is not None:
            problems.append(f'a condition of the step {key} could not be read')
        steps[key] = StepSetting(steps[key].on if key in moved else bool(value.get('on', steps[key].on)), when)
    mode = data.get('mode') if data.get('mode') in MODES else base.mode
    nothing = data.get('nothing') if data.get('nothing') in NOTHING else base.nothing
    return Ladder(seq, steps, mode, nothing)


# ------------------------------------------------------------------------------------------ the shared library
@dataclass(frozen=True)
class Library:
    presets: tuple = ()               # Preset, the shared ones (Defaults is each player's own)
    rules: tuple = ()                 # Rule, in order
    ladder: Ladder | None = None

    def to_json(self, stored=None):
        return {'version': VERSION, 'presets': [p.to_json(stored) for p in self.presets],
                'rules': [r.to_json() for r in self.rules], 'ladder': self.ladder.to_json() if self.ladder else None}


def read_library(text, order, shipped, shown=None):
    """(Library, problems) from the shared settings' text ('' or None: the shipped ladder, no presets);
    `shown` as in _read_values."""
    problems = []
    data = {}
    if text:
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            problems.append('the saved presets could not be read')
            data = {}
        if not isinstance(data, dict):
            problems.append('the saved presets could not be read')
            data = {}
    presets, seen = [], set()
    for item in data.get('presets') or () if isinstance(data.get('presets'), list) else ():
        preset = read_preset(item, problems, shown)
        if preset is None or preset.id in seen or preset.id == DEFAULTS:
            continue
        seen.add(preset.id)
        presets.append(preset)
    rules = []
    for item in data.get('rules') or () if isinstance(data.get('rules'), list) else ():
        if not isinstance(item, dict) or not isinstance(item.get('preset'), str):
            problems.append('a selection rule could not be read')
            continue
        when, dropped = read_when(item.get('when'))
        if dropped or not when:
            problems.append('a selection rule could not be read')
            continue
        rules.append(Rule(when, item['preset'], bool(item.get('on', True))))
    ladder = read_ladder(data.get('ladder'), order, shipped, problems)
    return Library(tuple(presets), tuple(rules), ladder), problems


def dump_library(library, stored=None):
    return json.dumps(library.to_json(stored), ensure_ascii=False)


def _merge_fields(base, mine, theirs, fields):
    """Each field: mine where this side changed it since base, else theirs."""
    return {f: (getattr(mine, f) if base is None or getattr(mine, f) != getattr(base, f) else getattr(theirs, f))
            for f in fields}


def merge(base, mine, theirs):
    """The shared library after this player's changes (made on `base`, the library as it last read or wrote
    it, giving `mine`) are applied to `theirs` (as saved now, perhaps changed by the other player). Presets
    matched by id: one removed on either side stays removed, one added on either side is kept, each field
    (name, values, locks) is this side's where it changed it, else theirs. The rules are this side's list
    where it changed it, else theirs, without rules for presets removed. The ladder: the order, the mode and
    the 'nothing fits' choice, and each step's setting, this side's where it changed them, else theirs."""
    b, m, t = ({p.id: p for p in side.presets} for side in (base, mine, theirs))

    def kept(pid):
        return (pid in m and pid in t) if pid in b else True

    order = [p for p in t if kept(p)] + [p for p in m if p not in b and p not in t]
    presets = []
    for pid in order:
        if pid in m and pid in t:
            presets.append(Preset(pid, **_merge_fields(b.get(pid), m[pid], t[pid], ('name', 'values', 'locks'))))
        else:
            presets.append(m.get(pid) or t[pid])
    ids = {p.id for p in presets} | {DEFAULTS}
    rules = mine.rules if mine.rules != base.rules else theirs.rules
    rules = tuple(r for r in rules if r.preset in ids)
    bl, ml, tl = base.ladder, mine.ladder, theirs.ladder
    if ml is None or tl is None or bl is None:
        ladder = ml or tl
    else:
        steps = {key: (ml.steps.get(key) if ml.steps.get(key) != bl.steps.get(key) else tl.steps.get(key))
                 or ml.steps.get(key) or tl.steps[key] for key in {*ml.steps, *tl.steps}}
        ladder = Ladder(ml.order if ml.order != bl.order else tl.order, steps,
                        ml.mode if ml.mode != bl.mode else tl.mode, ml.nothing if ml.nothing != bl.nothing else tl.nothing)
    return Library(tuple(presets), rules, ladder)


def new_id(library, pick=None):
    """A preset id not in use, p1000 to p9999 picked at random (`pick`: a randrange): two players that each add
    a preset before the other saves almost never pick the same one, so merge keeps both."""
    pick = pick or random.randrange
    used = {p.id for p in library.presets}
    while True:
        pid = f'p{pick(1000, 10000)}'
        if pid not in used:
            return pid


def new_name(names):
    """'Preset 1', 'Preset 2', …: the first not in use."""
    n = 1
    while f'Preset {n}' in names:
        n += 1
    return f'Preset {n}'


def clean_name(text):
    """A name as typed: one line, trimmed, at most NAME_LIMIT characters ('' when nothing is left)."""
    return re.sub(r'\s+', ' ', str(text or '')).strip()[:NAME_LIMIT]


def set_rule(rules, condition, preset):
    """The rules with the menu's rule for catalogue `condition` choosing `preset` (None: removed). Rules the
    menus do not offer (imported) keep their place first; the menu's follow in catalogue order."""
    when = CONDITIONS[condition][1]
    others = [r for r in rules if r.when != when]
    if preset is not None:
        others.append(Rule(when, preset))
    imported = [r for r in others if condition_id(r.when) is None]
    offered = sorted((r for r in others if condition_id(r.when) is not None),
                     key=lambda r: list(CONDITIONS).index(condition_id(r.when)))
    return tuple(imported + offered)


def rule_for(rules, condition):
    when = CONDITIONS[condition][1]
    return next((r for r in rules if r.when == when), None)


# ------------------------------------------------------------------------------------------ the flow page
# docs/dev/fit-to-gpu-flow.html "Export presets" ({kind: 'luxacris-fit-flow', version 1}): its presets, rules and
# ladder in the player's terms. What the page models that the players do not offer is left out and said.
FLOW_KIND = 'luxacris-fit-flow'
# The page's Post-processing keys -> the players' choices as saved (config.STORED_CHOICES), read as saved choices
# are (import_flow's `shown`): bns, the page's static blue noise before it left the menus, is the saved static.
FLOW_POST = {
    'denoise': {'off': {'denoise': False}, 'medium': {'denoise': True, 'denoiser': 'medium'},
                'strong': {'denoise': True, 'denoiser': 'strong'}},
    'denoiseT': {'off': {'denoiseTemporal': False}, 'on': {'denoiseTemporal': True}},
    'restore': {'auto': {'artifacts': True, 'restorer': 'auto'}, 'detail': {'artifacts': True, 'restorer': 'detail'},
                'compressed': {'artifacts': True, 'restorer': 'compressed'}, 'off': {'artifacts': False}},
    'deband': {'auto': {'deband': True, 'debander': 'auto'}, 'detail': {'deband': True, 'debander': 'quality'},
               'compressed': {'deband': True, 'debander': 'compressed'},
               'builtin': {'deband': True, 'debander': 'builtin'}, 'off': {'deband': False}},
    'rescale': {'on': {'rescale': True}, 'off': {'rescale': False}},
    'motion': {'off': {'motion': 'off'}, 'even': {'motion': 'even'}, 'partial': {'motion': 'partial'},
               'smooth': {'motion': 'smooth'}},
    'sharpen': {'auto': {'sharpen': True, 'sharpener': 'auto'}, 'off': {'sharpen': False},
                'low': {'sharpen': True, 'sharpener': 'low'}, 'medium': {'sharpen': True, 'sharpener': 'medium'},
                'high': {'sharpen': True, 'sharpener': 'high'}},
    'dither': {'auto': {'dither': 'auto'}, 'ed': {'dither': 'ed'}, 'bnt': {'dither': 'temporal'},
               'bns': {'dither': 'static'}},
    'fit': {'auto': {'gpuFit': 'auto'}, 'keep': {'gpuFit': 'keep'}},
}
# What the players call each of the page's Post-processing keys (the row title of the setting it sets,
# preset_player.NAMES), for the import's problems.
FLOW_NAMES = {'denoise': 'Noise reduction', 'denoiseT': 'Noise reduction · Temporal', 'restore': 'Artifact removal',
              'deband': 'Debanding', 'rescale': 'Rescale', 'motion': 'Motion', 'sharpen': 'Sharpening',
              'dither': 'Dithering', 'fit': 'Fit to this GPU'}
# the page's step ids -> the players' (quality_tiers.LADDER)
FLOW_STEPS = {'restore_luma': 'restore_chroma', 'restore_off': 'restore',
              'double_max_movie': 'max', 'double_stream': 'stream', 'double_upscale': 'double',
              'deband_builtin': 'deband', 'chroma_bilinear': 'bilinear',
              'dither_bn': 'dither', 'dither_bn10': 'dither10', 'denoise_temporal_off': 'denoise_temporal', 'denoise_off': 'denoise',
              'sharpen_off': 'sharpen', 'motion_even': 'motion_even', 'motion_off': 'motion'}
FLOW_FIELDS = {'srcH', 'fps', 'outH', 'refresh', 'rf', 'ratio', 'range', 'hdr', 'bits', 'chroma', 'out', 'api',
               'kind'}


def _flow_pipeline(item, pipeline_of):
    """The page's Rescale fields (rescale, gate, model, above, below, chroma) as rescale_data, through the
    player's own reading (pipeline_of(gate, model, above, below, chroma) -> data, or raises ValueError)."""
    return pipeline_of(item.get('gate'), item.get('model'), item.get('above'), item.get('below'), item.get('chroma'))


def said_value(value):
    """A saved value as it was saved, for a sentence the user reads (a text as it is, anything else as
    JSON): never Python's quoting. (In the core for the import's problems; config.said_value is this.)"""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def import_flow(data, defaults, ladder_order, shipped, pipeline_of, current=None, shown=None):
    """(presets, rules, ladder, problems) from the flow page's export: its presets over `defaults` (the
    importing player's Defaults values), named as on the page, their choices read by `shown` (config.shown_post)
    as the players read saved choices; its rules for them, in order, without the
    catch-all (the menu's chosen preset is that); its ladder. `pipeline_of` reads its Rescale fields.
    rules is None when the file has no list of rules, and ladder None when it has no list of steps and
    no step-down settings (mode, noneFits): the player keeps its own. Step-down settings without a list of
    steps apply to `current` (the player's ladder) when given. Raises ValueError when `data` is not such
    an export."""
    if not isinstance(data, dict) or data.get('kind') != FLOW_KIND or data.get('version') != 1:
        raise ValueError('not a presets file')
    problems = []
    presets, ids = [], {}
    for n, item in enumerate(_flow_list(data, 'presets', problems)):
        if not isinstance(item, dict):
            problems.append(f'preset {n + 1} is not a preset: left out')
            continue
        post, chosen = dict((defaults.get('post') or {})), {}
        for key, table in FLOW_POST.items():
            value = item.get(key)
            if value is None or (key, value) == ('restore', 'luma'):    # luma: said below, Auto used
                continue
            if not isinstance(value, str) or value not in table:
                name = FLOW_NAMES[key]
                problems.append(f'{said_value(item.get("name") or f"preset {n + 1}")}: {name} {said_value(value)} is not a choice '
                                'of the players')
                continue
            chosen.update(table[value])
        if item.get('restore') == 'luma':
            problems.append(f'{said_value(item.get("name") or f"preset {n + 1}")}: Restore luma only is a step of Fit to this GPU, not a choice; '
                            'Auto is used')
            chosen.update(FLOW_POST['restore']['auto'])
        post.update(shown(chosen) if shown is not None else chosen)
        try:
            pipeline = _flow_pipeline(item, pipeline_of)
        except (ValueError, TypeError, KeyError) as error:
            problems.append(f'{said_value(item.get("name") or f"preset {n + 1}")}: the Rescale choices were not used ({error})')
            pipeline = dict(defaults.get('pipeline') or {})
        name = clean_name(item.get('name')) or f'Preset {n + 1}'
        locks = _flow_locks(item.get('locks'), name, problems)
        pid = f'p{n + 1}'
        if isinstance(item.get('id'), str):
            ids[item['id']] = pid
        else:
            problems.append(f'{name}: no id, so no rule can choose it')
        presets.append(Preset(pid, name, {'post': post, 'pipeline': pipeline}, locks))
    settings = data.get('settings') if isinstance(data.get('settings'), dict) else {}
    has_rules = isinstance(data.get('rules'), list)
    has_ladder = isinstance(data.get('ladder'), list) or 'mode' in settings or 'noneFits' in settings
    rules = []
    for item in _flow_list(data, 'rules', problems):
        if not isinstance(item, dict) or not isinstance(item.get('preset'), str) or item['preset'] not in ids:
            problems.append('a rule for no preset of the file: left out')
            continue
        clauses = []
        bad = not isinstance(item.get('when') or [], list)
        for cl in item.get('when') or () if not bad else ():
            clause = _flow_clause(cl)
            if clause is None:
                bad = True
                break
            clauses.append(clause)
        if bad:
            problems.append(f'a rule for {said_value(item.get("preset"))} has a condition the players cannot read: '
                            'left out')
            continue
        if not clauses:
            continue        # the catch-all: the menu's chosen preset is the players' catch-all
        rules.append(Rule(tuple(clauses), ids[item['preset']], bool(item.get('enabled', True))))
    steps = {}
    seq = []
    for item in _flow_list(data, 'ladder', problems):
        if isinstance(item, dict) and item.get('id') in RETIRED.values():
            continue
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or item['id'] not in FLOW_STEPS:
            problems.append('a step the players do not know: left out')
            continue
        if item['id'] in seq or FLOW_STEPS[item['id']] in seq:
            continue
        step = FLOW_STEPS[item['id']]
        if step not in ladder_order:
            problems.append(f'the step {said_value(item["id"])} is not one the players offer: left out')
            continue
        when = []
        for cl in item.get('when') if isinstance(item.get('when'), list) else ():
            clause = _flow_clause(cl)
            if clause is None:
                problems.append(f'a condition of the step {said_value(item["id"])} could not be read: left out')
                continue
            when.append(clause)
        steps[step] = StepSetting(bool(item.get('enabled')), tuple(when))
        seq.append(step)
    base = default_ladder(ladder_order, shipped)
    # an export from before a step shipped holds it off at the candidates' place: its shipped place and setting
    moved = promoted(data.get('ladderVersion'), {step: setting.on for step, setting in steps.items()}, shipped)
    seq = [step for step in seq if step not in moved]
    steps = {step: replace(setting, on=base.steps[step].on) if step in moved else setting
             for step, setting in steps.items()}
    mode = settings.get('mode')
    mode = mode if isinstance(mode, str) or mode is None else said_value(mode)     # a value of another type: said
    if mode is not None and mode not in MODES:
        problems.append(f'the step-down order {mode} is not one the players offer: {MODES["ranked"]} is used')
    none_fits = settings.get('noneFits')
    if none_fits not in (None, 'keep', 'nothing'):
        problems.append(f'where no step makes the frame fit, {said_value(none_fits)} is not a choice of the players: '
                        'nothing is given up')
    ladder = Ladder(with_new_steps(seq, ladder_order), {**base.steps, **steps},
                    mode if mode in MODES else 'ranked', 'most' if none_fits == 'keep' else 'nothing')
    if settings.get('margin'):
        problems.append('the margin on readings is the page\'s own: the players keep theirs')
    if has_ladder and current is not None and not isinstance(data.get('ladder'), list):
        # Step-down settings without steps: they apply to the player's own steps and order.
        ladder = replace(current, **({'mode': ladder.mode} if 'mode' in settings else {}),
                         **({'nothing': ladder.nothing} if 'noneFits' in settings else {}))
    return presets, rules if has_rules else None, ladder if has_ladder else None, problems


def _flow_list(data, key, problems):
    """data[key] as a list (missing: empty); anything else is said and left out."""
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        problems.append(f'{key}: not a list, left out')
        return []
    return value


def _flow_locks(data, name, problems):
    """A preset's locks: {stage: true} as the page writes them, or a list of stages; anything else is said."""
    if data is None:
        return frozenset()
    if isinstance(data, dict):
        stages = [s for s, on in data.items() if on is True]
    elif isinstance(data, list):
        stages = list(data)
    else:
        problems.append(f'{name}: its locks could not be read: none used')
        return frozenset()
    unknown = [s for s in stages if not isinstance(s, str) or s not in STAGES]
    if unknown:
        problems.append(f'{name}: locks the players do not offer were left out ({", ".join(map(str, unknown))})')
    return frozenset(s for s in stages if isinstance(s, str) and s in STAGES)


def _flow_clause(cl):
    if not isinstance(cl, dict) or not isinstance(cl.get('field'), str) or cl['field'] not in FLOW_FIELDS:
        return None
    name, op, value = cl['field'], cl.get('op'), cl.get('value')
    if FIELDS[name][1] == 'num':
        try:
            value = float(value)
        except (TypeError, ValueError):
            return None
        value = int(value) if value.is_integer() else value
    clause = (name, op, value)
    return clause if clause_valid(clause) else None


__all__ = ['ALWAYS', 'CONDITIONS', 'DEFAULTS', 'DEFAULTS_NAME', 'FIELDS', 'Ladder', 'Library', 'MODES', 'NOTHING',
           'POST_KEYS', 'Preset', 'Rule', 'STAGES', 'STAGE_NAMES', 'StepSetting', 'choose', 'condition_id',
           'condition_text', 'default_ladder', 'difference', 'dump_defaults', 'dump_library', 'holds',
           'import_flow', 'merge', 'new_id', 'new_name', 'over', 'read_defaults', 'read_ladder', 'read_library',
           'replace', 'rule_for', 'said_value', 'set_rule', 'values_of']
