# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Rescale pipeline editor's model (docs/local-player-design.md 11.18): what the editor shows and
offers for a config.RescalePolicy, and the policy each change makes. One definition, no Qt: the
editor window of both desktop players (pipeline_editor.PipelineEditor) and the browser's in-page
pages (player_ui.pipeline_rows) read it.

What can be edited is what today's shaders run (config.rescale_bands): Double's threshold (from 1.05x
to 4x in steps of 0.05x, or Off), and in the bands without Double, a Lux Acris step or mpv's own scaler (Mitchell to
shrink, Lanczos to enlarge). The 2x line is Double's own factor: below it the doubled picture is
shrunk to the window, above it enlarged, so it is not a setting. A choice that cannot run is offered
with its reason and never made: off means off, nothing else is changed in its place."""
import math
from typing import NamedTuple

from .config import (CHROMA_PLUGIN, CHROMA_CSCALE, CHROMA_SCALERS, DOUBLER, DOUBLER_MAX, DOUBLER_STREAM, DOUBLERS, RESCALE_GATE_RANGE,
                     RESCALE_GATE_STEP, SCALERS, RescalePolicy, read_rescale_policy, rescale_bands, rescale_data,
                     said_value, snap_gate)
from .picture_status import Reason

__all__ = ['CHAIN_NAMES', 'KEYS', 'PICTURE_KEYS', 'current_band', 'DOUBLE_NAMES', 'ENLARGE', 'Fields', 'GATE_PRESETS', 'Option', 'Segment', 'SHRINK',
           'band_title', 'change', 'chain_name', 'chroma_off_lines', 'explanations', 'OFF', 'fields', 'gate_text', 'options', 'ratio_text', 'segments',
           'summary', 'this_video']

GATE_MIN, GATE_MAX = RESCALE_GATE_RANGE
GATE_STEP = RESCALE_GATE_STEP
# Double's threshold as menu choices (the browser's pages), then Off; the editor window takes any step.
# The default is 1.6.
GATE_PRESETS = (1.2, 1.4, 1.6, 1.8, 2.0, 2.5, 3.0)
# Double's threshold when Double is off, in every view: "Double from: Off" (a summary says "Double off").
OFF = 'Off'
# What runs in the band below 1x and in the band from 1x up to Double's threshold.
SHRINK = {'downscale': 'Downscale', 'plain': "Mitchell · mpv's scaler"}
ENLARGE = {'upscale': 'Upscale', 'plain': "Lanczos · mpv's scaler"}
# A band's chain as the editor and the Rescale row name it (picture_status.rescale).
CHAIN_NAMES = {('downscale',): 'Downscale', ('upscale',): 'Upscale', ('double', 'downscale'): 'Double → Downscale',
               ('double', 'upscale'): 'Double → Upscale'}
# The Double models (config.DOUBLERS) by name.
DOUBLE_NAMES = {DOUBLER: 'Double Movie', DOUBLER_STREAM: 'Double Stream', DOUBLER_MAX: 'Double Max'}
# Double Stream's choice says what it trades (opt-in only): its label, and its note with the
# measured limits (their owner: docs/plugins/double.md, "What ships").
STREAM_LABEL = 'Double Stream · faster, less faithful'
STREAM_NOTE = ('With Restore, about 40 % less GPU time than Double Movie; on clean video 1.7 dB below it '
               '(PSNR), with more flicker')
NOT_IN_BUILD = 'Double Max is not in this build'
# The browser's in-page pages offer the models it can be asked for: not Double Stream (opt-in in the
# desktop players' editor window only; browser_protocol allowlists the same)
BROWSER_DOUBLERS = tuple(d for d in DOUBLERS if d != DOUBLER_STREAM)


def not_in_build(double):
    """'Double Max is not in this build' (a Reason) for a Double model this build lacks, else ''."""
    if double in DOUBLERS and double not in (DOUBLER, *SCALERS):
        return Reason(f'{DOUBLE_NAMES[double]} is not in this build', 'Not in this build')
    return ''


def double_name(double):
    """The policy's Double model as the editor names it."""
    missing = not_in_build(double)
    return f'Double off · {missing}' if missing else DOUBLE_NAMES.get(double, double)


class Fields(NamedTuple):
    """The policy as the editor shows it."""
    double_from: float      # Double's threshold; math.inf: never
    shrink: str             # SHRINK key: below 1x
    enlarge: str            # ENLARGE key: from 1x up to the threshold
    chroma: str             # CHROMA_SCALERS key
    double: str             # DOUBLERS key


class Option(NamedTuple):
    value: object
    label: str
    reason: str = ''        # why it cannot be chosen now ('' when it can)
    note: str = ''          # what it does here, when that is not what its name says


class Segment(NamedTuple):
    """One band for the band picture: ratios from `low` to `high` (math.inf: open), its chain's name."""
    low: float
    high: float
    title: str
    chain: str


def fields(policy):
    bands = policy.bands
    return Fields(policy.double_above, 'downscale' if 'downscale' in bands[0].chain else 'plain',
                  'upscale' if len(bands) < 2 or 'upscale' in bands[1].chain else 'plain',
                  policy.chroma, policy.double)


def controls(policy):
    """The five independent editor choices, suitable for settings and a video's library entry."""
    values = fields(policy)._asdict()
    if values['double_from'] == math.inf:
        values['double_from'] = 'off'
    return values


def from_controls(base, edits):
    """Build bands at the reader. Keep unavailable choices visible through the usual policy diagnostics."""
    values = {**controls(base), **edits}
    gate = values['double_from']
    data = rescale_data(base)
    problems = []
    try:
        gate = math.inf if gate == 'off' else _gate(float(gate))
        shape = fields(base)._replace(double_from=gate, shrink=values['shrink'], enlarge=values['enlarge'])
        data['bands'] = rescale_data(_policy(shape))['bands']
    except (TypeError, ValueError) as error:
        problems.append(f'bands: {error}')
    data.update(chroma=values['chroma'], double=values['double'])
    policy, other = read_rescale_policy(data)
    return policy, problems + other


def _gate(value):
    """Double's threshold from an editor or browser value: None (or inf) for Off, else a number from
    GATE_MIN to GATE_MAX, snapped to GATE_STEP; ValueError for anything else."""
    if value is None or value == math.inf:
        return math.inf
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Double's threshold is a number")
    gate = snap_gate(float(value))
    if not GATE_MIN <= gate <= GATE_MAX:
        raise ValueError(f"Double's threshold is from {gate_text(GATE_MIN)} to {gate_text(GATE_MAX)}")
    return gate


# Why a combination cannot run, as the editor says it, for a viewer (config.rescale_bands has the code's
# own words), whole and in short (picture_status.Reason: the choice it greys says the short one beside it). Double from,
# which has no row per threshold, says each reason once under the control, whatever the thresholds it blocks.
NEEDS_DOWNSCALE = Reason('Double can start below 2× only with Downscale below 1×: Downscale also shrinks the doubled '
                         'picture', 'Needs Downscale below 1×')
NEEDS_UPSCALE = Reason('Double can be on only with Upscale from 1×: Upscale also enlarges the doubled picture',
                       'Needs Upscale from 1×')
NEEDS_GATE_2 = Reason('Mitchell can be chosen only when Double starts at 2× or more, or with Double off: Downscale '
                      'also shrinks the doubled picture', 'Needs Double from 2× or more, or off')
NEEDS_NO_DOUBLE = Reason('Lanczos can be chosen only with Double off: Upscale also enlarges the doubled picture',
                         'Needs Double off')


def lower_first(text):
    return text[:1].lower() + text[1:]


def _policy(f):
    """The RescalePolicy for Fields `f`, or ValueError saying why it cannot run. A Double model this
    build lacks is kept (a saved Double Max: Double then stays off and says why); change() refuses
    to choose one."""
    if f.shrink not in SHRINK or f.enlarge not in ENLARGE:
        raise ValueError('a step this version does not have')
    if f.chroma not in CHROMA_SCALERS:
        raise ValueError(f'the chroma upscaler {said_value(f.chroma)} is not known')
    if f.double not in DOUBLERS:
        raise ValueError(f'the Double model {said_value(f.double)} is not known')
    if f.shrink == 'plain' and f.double_from < 2.0:
        raise ValueError(NEEDS_GATE_2)
    if f.enlarge == 'plain' and f.double_from < math.inf:
        raise ValueError(NEEDS_NO_DOUBLE)
    return RescalePolicy(rescale_bands(f.double_from, f.shrink == 'downscale', f.enlarge == 'upscale'),
                         f.chroma, f.double)


KEYS = ('double_from', 'shrink', 'enlarge', 'chroma', 'double', 'reset')
# The set_picture keys of these changes (the browser's in-page pages send them; browser_protocol
# allowlists their values).
PICTURE_KEYS = {'rescaleDoubleFrom': 'double_from', 'rescaleShrink': 'shrink', 'rescaleEnlarge': 'enlarge',
                'chroma': 'chroma', 'rescaleDouble': 'double', 'rescaleReset': 'reset'}


def change(policy, key, value=None):
    """The policy after one editor change (`key` of KEYS), or ValueError with the reason it cannot run.
    Nothing but that field changes: a choice that needs another first is refused, never made by
    changing the other one."""
    if key == 'reset':
        return RescalePolicy()
    f = fields(policy)
    if key == 'double_from':
        f = f._replace(double_from=_gate(value))
        reason = (NEEDS_DOWNSCALE if f.shrink == 'plain' and f.double_from < 2.0 else
                  NEEDS_UPSCALE if f.enlarge == 'plain' and f.double_from < math.inf else '')
        if reason:
            raise ValueError(reason)
    elif key in ('shrink', 'enlarge', 'chroma', 'double'):
        if not isinstance(value, str):
            raise ValueError(f'unknown {key} {value!r}')
        if key == 'double' and not_in_build(value):
            raise ValueError(not_in_build(value))
        f = f._replace(**{key: value})
    else:
        raise ValueError(f'unknown pipeline setting {key!r}')
    return _policy(f)


def _option(policy, key, value, label, note=''):
    try:
        change(policy, key, value)
    except ValueError as error:
        return Option(value, label, error.args[0], note)       # its Reason
    return Option(value, label, '', note)


def options(policy, key, matrix_off='', doublers=DOUBLERS):
    """The choices for one field, each with why it cannot be chosen now. 'double_from': GATE_PRESETS,
    the current threshold when it is another value, and never (None). `matrix_off`: why Double Max
    cannot run on this GPU ('' when it can): it stays a choice, with that note (the row then says
    why Upscale enlarges in its place). `doublers`: the Double models this view offers (the browser's
    pages: BROWSER_DOUBLERS); a saved one it does not offer is shown, checked, but cannot be chosen."""
    if key == 'double_from':
        gate = policy.double_above
        values = sorted({*GATE_PRESETS, *([gate] if gate != math.inf else [])})
        return [_option(policy, key, value, gate_text(value)) for value in values] + [
            _option(policy, key, None, OFF)]
    if key == 'shrink':
        return [_option(policy, key, value, label) for value, label in SHRINK.items()]
    if key == 'enlarge':
        return [_option(policy, key, value, label) for value, label in ENLARGE.items()]
    if key == 'chroma':
        return [_option(policy, key, value, label) for value, label in CHROMA_SCALERS.items()]
    if key == 'double':
        # Double Stream and Double Max are offered only in a build that ships their weights; another
        # build names one only in the reason, and only for a saved policy that asks for it
        # (docs/dev/names.md). Double Stream is opt-in: its label and note say what it trades.
        out = [_option(policy, key, DOUBLER, DOUBLE_NAMES[DOUBLER])]
        for value, label, note in ((DOUBLER_STREAM, STREAM_LABEL, STREAM_NOTE),
                                   (DOUBLER_MAX, DOUBLE_NAMES[DOUBLER_MAX], matrix_off)):
            if not_in_build(value):
                if policy.double == value:
                    out.append(Option(value, DOUBLE_NAMES[value], not_in_build(value)))
            elif value in doublers:
                out.append(_option(policy, key, value, label, note))
            elif policy.double == value:
                out.append(Option(value, label, Reason(f'{DOUBLE_NAMES[value]} is chosen in the desktop player',
                                                       'Chosen in the desktop player')))
        return out
    raise ValueError(f'unknown pipeline setting {key!r}')


def gate_text(value):
    """'1.6×', '2×', 'Off'."""
    if value is None or value == math.inf:
        return OFF
    return f'{round(value, 2):g}×'


def band_title(low, high):
    """'Below 1×', '1× to 1.6×', 'Above 2×'."""
    if low <= 0:
        return f'Below {gate_text(high)}'
    if high == math.inf:
        return f'Above {gate_text(low)}'
    return f'{gate_text(low)} to {gate_text(high)}'


def chain_name(chain, shrinking=False):
    """A band's chain by name; mpv's own scaler where the band has no step."""
    if not chain:
        return 'Mitchell' if shrinking else 'Lanczos'
    return CHAIN_NAMES.get(tuple(chain), ' → '.join(step.title() for step in chain))


def segments(policy):
    """The bands as Segments, lowest first."""
    out, low = [], 0.0
    for band in policy.bands:
        out.append(Segment(low, band.bound, band_title(low, band.bound), chain_name(band.chain, low <= 0)))
        low = band.bound
    return out


def summary(policy):
    """The Rescale pipeline in one value: 'Defaults', or what differs from them."""
    if policy == RescalePolicy():
        return 'Defaults'
    f, default = fields(policy), fields(RescalePolicy())
    parts = []
    if f.double_from != default.double_from:
        parts.append('Double off' if f.double_from == math.inf else f'Double from {gate_text(f.double_from)}')
    if f.shrink != default.shrink:
        parts.append('Mitchell below 1×')
    if f.enlarge != default.enlarge:
        parts.append('Lanczos from 1×')
    if f.chroma != default.chroma:
        parts.append(f'chroma {CHROMA_SCALERS[f.chroma].split(" · ")[0]}')
    if f.double != default.double:
        parts.append(double_name(f.double))
    return 'Custom · ' + ', '.join(parts)


def ratio_text(scale):
    """The enlargement of `scale` (picture_status.Scaling) per axis: '1.8×', or '1.33× by 1×' where the
    axes differ."""
    ratios = [shown / size for shown, size in zip(scale.shown, scale.source)]
    texts = [f'{r:.2f}'.rstrip('0').rstrip('.') + '×' for r in ratios]
    return texts[0] if texts[0] == texts[1] else f'{texts[0]} by {texts[1]}'


def current_band(policy, scale):
    """The index of the band this picture is in (both axes), or None (no size, or one axis shrinks
    while the other grows)."""
    if scale is None or scale.mixed:
        return None
    ratio = min(shown / size for shown, size in zip(scale.shown, scale.source))
    for index, band in enumerate(policy.bands):
        if band.holds(ratio):
            return index
    return None


def this_video(scale, row_value, video=True, compare=False):
    """The live line: 'This video: 1.8× → Double, then Downscale', from the Rescale row's value (what
    runs now, with why a step of the policy does not, in parentheses)."""
    if not video:
        return 'No video open'
    if scale is None:
        return 'This video: size not known yet'
    if scale.none:
        return 'This video: shown 1:1, nothing to scale'
    if compare:
        return f'This video: {ratio_text(scale)} → Compare shows the original (scaled plainly)'
    if not row_value.startswith('On'):
        return f'This video: {ratio_text(scale)} → Rescale is off (scaled plainly)'
    chain = row_value.partition(' · ')[2]
    if not chain:
        return f'This video: {ratio_text(scale)} → {row_value}'
    steps, paren, why = chain.partition(' (')
    return f'This video: {ratio_text(scale)} → {steps.replace(" → ", ", then ")}' + (f' ({why}' if paren else '')


# ---------------------------------------------------------------- the browser's in-page pages
# The editor as menu pages, for the browser's in-page menu (player_ui.menu_page):
# the desktop players' gear menus open the editor window instead (pipeline_editor), from the same
# model. Each choice's change is a set_picture() dict (PICTURE_KEYS) and returns to 'pipeline' ('next');
# one that cannot run now is a disabled row ('enabled' False), and the page says each reason once, in a
# line below the choices. Rows leave out what is empty, since the menu shares the 64 KiB status.
PAGES = ('pipeline', 'pipeline_shrink', 'pipeline_enlarge', 'pipeline_chroma', 'pipeline_double')
# change()'s keys by the rows that make them (the Playback log names a refused change so)
CHANGE_NAMES = {'double_from': 'Double from', 'shrink': 'Below 1×', 'enlarge': 'From 1×',
                'chroma': 'Chroma upscaler', 'double': 'Double model', 'reset': 'Reset to defaults'}
PAGE_TITLES = {'pipeline': 'Rescale pipeline', 'pipeline_shrink': 'Below 1×',
               'pipeline_enlarge': 'From 1×', 'pipeline_chroma': 'Chroma upscaler', 'pipeline_double': 'Double model'}
PAGE_PARENTS = {page: 'pipeline' for page in PAGES[1:]} | {'pipeline': 'post'}
_PAGE_FIELDS = {'pipeline_shrink': ('shrink', 'rescaleShrink'),
                'pipeline_enlarge': ('enlarge', 'rescaleEnlarge'), 'pipeline_chroma': ('chroma', 'chroma'),
                'pipeline_double': ('double', 'rescaleDouble')}
# Said under the 2x line (the editor window and the browser's page).
FACTOR_NOTE = ("2× is Double's own factor: below it the doubled picture is shrunk to the window, "
               'above it enlarged')


def chroma_off_lines(state):
    """Why Chroma, chosen, is off for this video (PlayerWindow.pipeline_state 'chromaOff'), as the
    lines under the chroma choice; none while it runs or is not chosen."""
    off = state.get('chromaOff', '')
    under = short(CHROMA_SCALERS[CHROMA_CSCALE[CHROMA_PLUGIN]])
    return [f'Chroma is off for this video: {off}. {under} scales the chroma.'] if off else []


def short(label):
    """'Mitchell · mpv's scaler' -> 'Mitchell'."""
    return label.split(' · ')[0]


def current_value(policy, key):
    """A field's value as its row shows it."""
    f = fields(policy)
    if key == 'double_from':
        return gate_text(f.double_from)
    if key == 'double':
        return double_name(f.double)
    labels = {'shrink': SHRINK, 'enlarge': ENLARGE, 'chroma': CHROMA_SCALERS}[key]
    return short(labels.get(getattr(f, key), getattr(f, key)))


def band_picture(policy, state):
    """The band picture's data: each band (its upper bound, None for the open one; its title and
    chain) and the band this video is in (the live line follows it as a status row)."""
    return {'kind': 'bands', 'bands': [{'high': None if s.high == math.inf else s.high, 'title': s.title,
                                        'chain': s.chain} for s in segments(policy)],
            'current': state.get('band')}


def menu_rows(policy, state, page):
    """The rows of pipeline page `page` (player_ui.picture_rows' row dicts). `state`:
    PlayerWindow.pipeline_state()."""
    rows = []

    def section(text):
        if text:
            rows.append({'kind': 'section', 'text': text})

    def note(text, tone='info'):
        if text:
            rows.append({'kind': 'note', 'tone': tone, 'text': text})

    def link(title, key, target):
        rows.append({'kind': 'link', 'title': title, 'value': current_value(policy, key), 'page': target})

    f = fields(policy)
    if page == 'pipeline':
        rows.append(band_picture(policy, state))
        rows.append({'kind': 'status', 'text': state.get('video', '')})
        section('Bands')
        double_from_slider(policy, state, rows)
        bands = segments(policy)
        link(bands[0].title, 'shrink', 'pipeline_shrink')
        link(bands[1].title, 'enlarge', 'pipeline_enlarge')
        for band in bands[2:]:
            section(f'{band.title}: {band.chain}')
        if f.double_from != math.inf:
            section(FACTOR_NOTE)
        section('Chroma and Double')
        link('Chroma upscaler', 'chroma', 'pipeline_chroma')
        link('Double model', 'double', 'pipeline_double')
        rows.append({'kind': 'choice', 'title': 'Reset to defaults', 'change': {'rescaleReset': True},
                     'next': 'pipeline', 'enabled': policy != RescalePolicy()})
        for text in state.get('notes', ()):
            note(text)
        for text in chroma_off_lines(state):
            note(text, 'warning')
        if f.double in (DOUBLER_STREAM, DOUBLER_MAX):
            note(not_in_build(f.double) or (state.get('doubleMax', '') if f.double == DOUBLER_MAX else ''), 'warning')
        return rows
    key, picture_key = _PAGE_FIELDS[page]
    default = getattr(fields(RescalePolicy()), key)
    current = getattr(f, key)
    choices = options(policy, key, state.get('doubleMax', ''), BROWSER_DOUBLERS)
    for option in choices:
        value = math.inf if key == 'double_from' and option.value is None else option.value
        row = {'kind': 'choice', 'title': option.label, 'change': {picture_key: option.value}, 'next': 'pipeline'}
        if value == default:        # what is empty or false is left out (the in-page menu reads it so)
            row['value'] = 'Default'
        if value == current:
            row['checked'] = True
        if option.reason:
            row.update(option.reason.row())
        rows.append(row)
    for text in explanations(choices)[1] + (chroma_off_lines(state) if key == 'chroma' else []):
        note(text, 'warning')
    return rows


def double_from_slider(policy, state, rows):
    """Double from on the pipeline page: a slider over GATE_PRESETS (with a threshold saved between them), Off at
    its high end; a step that cannot be chosen now is greyed, its reason as its tip and once below. The
    editor window keeps its spin box (any step from GATE_MIN to GATE_MAX)."""
    current, default = fields(policy).double_from, fields(RescalePolicy()).double_from
    choices = options(policy, 'double_from', state.get('doubleMax', ''), BROWSER_DOUBLERS)
    steps = []
    for option in choices:
        value = math.inf if option.value is None else option.value
        step = {'label': option.label.removesuffix('×'), 'title': option.label,
                'change': {'rescaleDoubleFrom': option.value}}
        if value == current:        # what is empty or false is left out (the in-page menu reads it so)
            step['checked'] = True
        if option.reason:
            step['enabled'] = False
        if option.reason or value == default:
            step['tip'] = option.reason or 'Default'
        steps.append(step)
    rows.append({'kind': 'slider', 'title': 'Double from', 'value': current_value(policy, 'double_from'),
                 'steps': steps})
    for text in explanations(choices)[0]:
        rows.append({'kind': 'section', 'text': text})


def explanations(choices):
    """(each reason that blocks one of `choices`, once: the lines under Double from, in the window and on
    the browser's page; each choice's note, with its name: the lines below the other choices)."""
    reasons = []
    for option in choices:
        if option.reason and option.reason not in reasons:
            reasons.append(option.reason)
    return reasons, [f'{short(option.label)}: {lower_first(option.note)}' for option in choices
                     if option.note and not option.reason]
