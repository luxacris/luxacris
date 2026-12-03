# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The presets' menu pages (design 11.20 "Presets"): one definition, as player_ui.picture_rows is,
for both desktop players' gear menus and the browser's in-page menu.

Rows are dicts as picture_rows' ('section', 'note', 'choice', 'toggle', 'link'); a row's `change` is a
preset_player.Presets.command dict (the browser sends it as the 'preset' action, browser_protocol.validate_preset)
and `next` the page shown after it. Rows of kind 'command' (Rename…, Import…) open a dialog: the desktop players
only. The browser fetches these pages when it shows them (the 'page' action), so they add nothing to the
status's menu (its size budget, tests/test_youtube_parity.py).
"""
from __future__ import annotations

from . import presets as ps
from . import quality_tiers
from .picture_status import Reason

RULE_PAGES = tuple(f'preset_rule_{key}' for key in ps.CONDITIONS)
STEP_PAGES = tuple(f'fit_step_{step}' for step in quality_tiers.LADDER)
PAGES = ('presets', 'preset_locks', 'preset_rules', 'preset_delete', 'fit_ladder', 'fit_mode', *RULE_PAGES,
         *STEP_PAGES)
TITLES = {'presets': 'Preset', 'preset_locks': 'Never step down', 'preset_rules': 'Selection rules',
          'preset_delete': 'Delete preset', 'fit_ladder': 'Step-down ladder', 'fit_mode': 'Order',
          **{f'preset_rule_{key}': label for key, (label, _) in ps.CONDITIONS.items()},
          **{f'fit_step_{step}': quality_tiers.STEP_NAMES[step] for step in quality_tiers.LADDER}}
PARENTS = {'presets': 'post', 'preset_locks': 'presets', 'preset_rules': 'presets', 'preset_delete': 'presets',
           'fit_ladder': 'presets', 'fit_mode': 'fit_ladder', **{page: 'preset_rules' for page in RULE_PAGES},
           **{page: 'fit_ladder' for page in STEP_PAGES}}
ACTION = 'preset'       # the browser action of these pages' changes
ROW = 'Preset'          # the Post-processing row
ROW_TIP = ('The preset in effect: a set of picture choices, chosen here or by a selection rule for the video. '
           'A change you make is kept as a change of the preset (· changed) until you save it to the preset '
           'or go back to the preset.')
PAGE_NOTE = ('A change of a setting never changes a preset: it is kept as a change of the preset in effect '
             '(· changed) until you save it to the preset or go back to it. In the Local Player a change while a '
             'video plays is that video\'s own (This video\'s choices).')
LOCKS_NOTE = ('Fit to this GPU never steps a locked stage down while this preset is in effect; where frames drop '
              'then, the Fit to this GPU row says so. Keep my choices locks every stage.')
RULES_NOTE = ('When a video\'s source and output are known, the first rule that holds chooses its preset; '
              'without one, the preset chosen on the Preset page is used. A rule changed while a video plays '
              'chooses again for it.')
LADDER_NOTE = ('The steps Fit to this GPU may take where frames would drop, in order. The shipped steps are '
               'ranked by the picture quality each gives up, as measured. Sharpen off, then mpv\'s built-in in '
               'place of Deband, are on as shipped and come last in this order. The other candidate steps are '
               'never ranked by themselves (none has a measured quality cost to rank it by) and are off until you '
               'turn them on; on, they come after the shipped steps, unless you move them.')
MOTION_ROW = Reason(f'Motion steps first: fewer pictures a second, down to {quality_tiers.MOTION_FLOOR:g} fps; its '
                    'own rule: Remove judder, then off.', 'Steps first, no lock')  # 11.17
NOT_RANKED = 'Not ranked by itself: no measured quality cost to rank it by.'
# What each step gives up and saves, shown on its page: plain words, no metric names, dates or GPU models
# (docs/dev/names.md). The figures and their sources: design 11.20 (the shipped steps' table, and "Presets" for
# the candidates, measured in the player).
STEP_NOTES = {
    'dither10': 'Taken first. Error diffusion at 10 bits halves the error of blue noise on fine HDR texture, but '
                'that is about a hundredth of a just-noticeable difference (its own error measure, not in dB). '
                'Saves about 2 ms a picture at 2160p on the reference GPU.',
    # Chroma's figures: docs/plugins/chroma.md, Cost: the whole frame's time over Spline36, what the step saves,
    # at the picture's size (measured outside the player on 1080p video) and with Double (in the player)
    'chroma': 'Gives up Chroma\'s extra colour detail over Spline36: about 0.2 to 0.6 dB on natural video '
              'without compression, far less on compressed video. Saves about 0.05-0.07 ms for 1080p video shown at '
              '1080p and about 0.4-0.6 ms shown at 2160p with Double, on the reference GPU.',
    'restore_chroma': 'Gives up Restore\'s cleanup of the colour: 0.3 to 0.8 dB on the colour. Saves about '
                      '0.2-0.3 ms at 2160p with Double, on the reference GPU.',
    'restore': 'Gives up Restore\'s cleanup of the brightness as well: 0.15 to 0.4 dB. Saves about 0.5-1 ms '
               'at 2160p with Double, on the reference GPU.',
    'max': 'Gives up Double Max\'s lead over Double Movie, about 0.75 dB. Saves about 10 ms at 1080p → 2160p, '
           'on the reference GPU.',
    'stream': 'Only where Restore runs. On compressed video Double Stream is about 1 dB ahead of Restore with '
              'mpv\'s scaler; on clean video it is 1.7 dB behind Double Movie, with more flicker. Saves about '
              '1.5-9.5 ms at 1080p → 2160p, on the reference GPU. Taken before Upscale.',
    'double': 'Gives up Double\'s lead over Upscale: about 1.4 dB at 2×. Saves about 3.5-13.5 ms at 1080p → '
              '2160p, on the reference GPU.',
    'downscale': 'Mitchell\'s error is 1.7 to 2.5 times Downscale\'s, on a measure of its own (not in dB). '
                 'Saves about 0.16 ms on Direct3D 11 and nothing measurable on Vulkan, where it is not taken.',
    'deband': 'Taken last. Deband\'s gain is measured on banding, not in dB. mpv\'s built-in takes about a third to '
              'three fifths of Deband\'s time on Vulkan (Deband: 0.25-0.47 ms at 2160p); on Direct3D 11 it can '
              'take more than Deband, and then saves nothing.',
    'bilinear': 'Bilinear\'s loss against Spline36 has no figure measured here. Saves about two thirds of '
                'Spline36\'s time (0.15-0.36 ms at 2160p, on the reference GPU).',
    'dither': 'Error diffusion\'s gain is measured on its own error measure, not in dB. Blue noise takes about a '
              'tenth of its time (error diffusion: 0.8 ms at 2160p, on the reference GPU).',
    'denoise_temporal': 'Only where Temporal is on. Gives up Temporal\'s gain over the level alone: about 0.1 to 0.9 dB '
                        'on noisy test material. Saves a tenth to a quarter of Denoise\'s time (Denoise: 2-8 ms at '
                        '2160p, on the reference GPU).',
    'denoise': 'What Denoise gives depends on the video\'s noise. Saves its time: 2-8 ms at 2160p, on the '
               'reference GPU.',
    'sharpen': 'Last but one in the players\' order, before Deband\'s. What Sharpen gives depends on the video: '
               'its Auto sharpens compressed sources, at a strength that adds no more codec artifacts than '
               'streams get, and a high-quality SDR one enlarged about 2× where Double does not run. Least total '
               'loss counts it as 0.28 dB, what Low gives such a master. Saves its time: 0.1-0.2 ms at 2160p, on '
               'the reference GPU.',
}


def is_page(page):
    return page in TITLES


def _choice(title, change, checked=False, value='', nxt=None, tip=''):
    row = {'kind': 'choice', 'title': title, 'checked': bool(checked), 'change': change, 'value': value}
    if nxt:
        row['next'] = nxt
    if tip:
        row['tip'] = tip
    return row


def _link(title, value, page, tip=''):
    row = {'kind': 'link', 'title': title, 'value': value, 'page': page}
    if tip:
        row['tip'] = tip
    return row


def _toggle(title, value, checked, change, page=None, nxt=None, tip=''):
    row = {'kind': 'toggle', 'title': title, 'value': value, 'checked': bool(checked), 'change': change, 'page': page}
    if nxt:
        row['next'] = nxt
    if tip:
        row['tip'] = tip
    return row


def _section(text):
    return {'kind': 'section', 'text': text}


def _note(text):
    return {'kind': 'note', 'text': text}


def step_value(ladder, step):
    setting = ladder.steps[step]
    return ps.condition_text(setting.when) if setting.on else 'Off'


def rows(presets, page, desktop=True):
    """The rows of a presets page below its back row (presets: a preset_player.Presets)."""
    out = []
    effect = presets.effect
    name = presets.name()
    ladder = presets.ladder()
    if page == 'presets':
        out.append(_section(presets.status()))
        changed = presets.changed()
        for preset in presets.all():
            value = ''
            if preset.id == effect:
                value = ' · '.join((['by rule'] if presets.rule is not None else [])
                                   + (['changed'] if changed else []))
            elif presets.changes.get(preset.id):
                value = 'changed'
            out.append(_choice(preset.name, {'op': 'choose', 'id': preset.id}, preset.id == effect, value, 'presets'))
        if changed:
            out.append(_choice('Save to preset', {'op': 'save'}, value=name, nxt='presets',
                               tip=f'Your changes become the preset {name}.'))
            out.append(_choice('Back to preset', {'op': 'back'}, value=name, nxt='presets',
                               tip=f'Your changes are dropped: the preset {name} as saved.'))
        out.append(_choice('Save as a new preset', {'op': 'new'}, nxt='presets',
                           tip='The choices in effect become a new preset, chosen here.'))
        if desktop and effect != ps.DEFAULTS:
            out.append({'kind': 'command', 'title': 'Rename…', 'command': 'rename', 'value': name})
        if effect != ps.DEFAULTS:
            out.append(_link('Delete preset', name, 'preset_delete'))
        locks = presets.locks()
        out.append(_link('Never step down', ', '.join(ps.STAGE_NAMES[s] for s in ps.STAGES if s in locks) or 'None',
                         'preset_locks'))
        count = len(presets.library.rules)
        out.append(_link('Selection rules', f'{count} rule{"s" * (count != 1)}' if count else 'None', 'preset_rules'))
        default = ladder == ps.default_ladder(quality_tiers.LADDER, quality_tiers.ON_AS_SHIPPED)
        out.append(_link('Step-down ladder', 'As shipped' if default else ps.MODES[ladder.mode], 'fit_ladder'))
        if desktop:
            out.append({'kind': 'command', 'title': 'Import presets from a file…', 'command': 'import', 'value': ''})
        out.append(_note(PAGE_NOTE))
    elif page == 'preset_delete':
        if effect == ps.DEFAULTS:
            out.append(_note(f'{ps.DEFAULTS_NAME} cannot be deleted.'))
        else:
            out.append(_note(f'The preset {name} and the selection rules that choose it are deleted; '
                             f'{presets.name(ps.DEFAULTS if presets.chosen == effect else presets.chosen)} is in '
                             'effect instead.'))
            out.append(_choice(f'Delete {name}', {'op': 'delete', 'id': effect}, nxt='presets'))
    elif page == 'preset_locks':
        out.append(_note(LOCKS_NOTE))
        out.append(_section(f'Locked in {name}'))
        locks = presets.locks()
        for stage in ps.STAGES:
            on = stage in locks
            out.append(_toggle(ps.STAGE_NAMES[stage], 'Locked' if on else 'May step down', on,
                               {'op': 'lock', 'stage': stage, 'on': not on}, nxt='preset_locks'))
        out.append({**_choice('Motion', None), **MOTION_ROW.row()})      # no lock: greyed, saying why
    elif page == 'preset_rules':
        out.append(_note(RULES_NOTE))
        names = {p.id: p.name for p in presets.all()}
        imported = [r for r in presets.library.rules if ps.condition_id(r.when) is None]
        if imported:
            out.append(_section('Imported rules (first)'))
            for rule in imported:
                out.append(_choice(f'Remove: {ps.condition_text(rule.when)} → {names.get(rule.preset, "?")}',
                                   {'op': 'unrule', 'when': [list(c) for c in rule.when], 'preset': rule.preset},
                                   nxt='preset_rules'))
        out.append(_section('When'))
        for key, (label, _) in ps.CONDITIONS.items():
            rule = ps.rule_for(presets.library.rules, key)
            out.append(_link(label, names.get(rule.preset, '?') if rule else 'Not used', f'preset_rule_{key}'))
    elif page in RULE_PAGES:
        key = page[len('preset_rule_'):]
        rule = ps.rule_for(presets.library.rules, key)
        out.append(_note(f'Videos where this holds ({ps.CONDITIONS[key][0]}) play with:'))
        out.append(_choice('Not used', {'op': 'rule', 'condition': key, 'preset': None}, rule is None,
                           nxt='preset_rules'))
        for preset in presets.all():
            out.append(_choice(preset.name, {'op': 'rule', 'condition': key, 'preset': preset.id},
                               rule is not None and rule.preset == preset.id, nxt='preset_rules'))
    elif page == 'fit_ladder':
        out.append(_note(LADDER_NOTE))
        out.append(_link('Order', ps.MODES[ladder.mode], 'fit_mode', ps.MODE_TIPS[ladder.mode]))
        out.append(_section('Steps, in order'))
        for step in ladder.order:
            on = ladder.steps[step].on
            out.append(_toggle(quality_tiers.STEP_NAMES[step], step_value(ladder, step), on,
                               {'op': 'step', 'id': step, 'on': not on}, f'fit_step_{step}', 'fit_ladder'))
        out.append(_choice('Back to the shipped ladder', {'op': 'ladder_reset'}, nxt='fit_ladder'))
    elif page == 'fit_mode':
        for mode, label in ps.MODES.items():
            out.append(_choice(label, {'op': 'mode', 'mode': mode}, ladder.mode == mode, nxt='fit_mode',
                               tip=ps.MODE_TIPS[mode]))
        out.append(_section('When no step makes the frame fit'))
        for key, label in ps.NOTHING.items():
            out.append(_choice(label, {'op': 'nothing', 'nothing': key}, ladder.nothing == key, nxt='fit_mode'))
    elif page in STEP_PAGES:
        step = page[len('fit_step_'):]
        setting = ladder.steps[step]
        ranked = step in quality_tiers.SHIPPED or quality_tiers.LOSS_DB.get(step) is not None
        out.append(_note(STEP_NOTES[step] + ('' if ranked else ' ' + NOT_RANKED)))
        held = presets.held(step) if setting.on else ''
        if held:
            out.append(_section(f'Not taken now: {held}'))
        out.append(_toggle('On', 'On' if setting.on else 'Off', setting.on,
                           {'op': 'step', 'id': step, 'on': not setting.on}, nxt=page))
        out.append(_section('Only when'))
        current = ps.condition_id(setting.when)
        if current is None:
            out.append(_choice(ps.condition_text(setting.when), None, True))
        out.append(_choice(ps.ALWAYS, {'op': 'when', 'id': step, 'condition': ''}, current == '', nxt=page))
        for key, (label, _) in ps.CONDITIONS.items():
            out.append(_choice(label, {'op': 'when', 'id': step, 'condition': key}, current == key, nxt=page))
        out.append(_section('Place in the ladder'))
        i = ladder.order.index(step)
        if i > 0:
            out.append(_choice('Move earlier', {'op': 'move', 'id': step, 'by': -1}, nxt=page))
        if i < len(ladder.order) - 1:
            out.append(_choice('Move later', {'op': 'move', 'id': step, 'by': 1}, nxt=page))
    return out


def page_model(presets, page):
    """A page for the browser's in-page menu ({title, parent, action, rows}), without the desktop-only rows."""
    return {'title': TITLES[page], 'parent': PARENTS[page], 'action': ACTION,
            'rows': [row for row in rows(presets, page, desktop=False) if row['kind'] != 'command']}
