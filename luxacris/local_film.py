# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Picture choices remembered per video (design 11.29).

A picture choice changed while a video plays is for that video: the Post-processing choices
(set_picture's keys), the Rescale pipeline, and the HDR and Video choices about the source
(FILM_DISPLAY: input range, tone curve, SDR video, Dolby Vision). They are kept in the video's
library entry (``extras['picture']``, only what differs from the defaults) and come back when it
opens again. Without a video the menus change the preset in effect (preset_player:
its ` · changed`); the next video starts from the preset in effect plus its own choices. The output's
own settings (output format, tone mapping by, peak, output range, colour profile, subtitle
brightness) stay global.

The defaults here are what was in effect when a video opened from the home page: the preset in
effect's working state (with the HDR source choices); when the selection rules choose another
preset for the video, or one is chosen while it plays, they become that preset's (rebase) and the
video's own choices stay on top. The settings keep the HDR defaults while a video's own choices are
in effect (LocalPlayerWindow.shared_display_keys); the presets keep the
rest. The menus show it (Post-processing and HDR: This video's choices, with Save to preset and Back
to the preset), the resume message says it, and the Playback log lists the choices. The first choice
changed during a video says it is for this video only (its message ends ` · this video only`; the
Playback log says how to save it to the preset).
A choice the user set for a video is kept for it even where it equals the defaults, so a later
change of the defaults does not change that video. Off means off: a remembered choice this build no longer offers is not
used, its default runs and the page and the log say why; a choice that cannot run for this
video says so on its own row, as a default would.
"""
from PySide6.QtCore import QTimer

from . import config, rescale_pipeline
from .browser_protocol import validate_display, validate_picture
from .display_output import CONTRAST_RECOVERY, RANGES, SDR_MODES, TONE_CURVES
from .local_features import Feature
from .player_ui import osd_literal
from .preset_player import NAMES as POST_NAMES, PIPELINE_NAMES
# set_picture key -> (the window's widget, how it is read); the settings name of each
from .preset_player import WIDGETS, picture_values
# DisplaySetup fields about the source, not the display.
FILM_DISPLAY = ('input_range', 'tone_curve', 'tone_peak_detect', 'tone_contrast', 'sdr_mode', 'sdr_white',
                'sdr_peak', 'sdr_wide', 'dolby_vision', 'enhancement_layer')
# What the page, the log and a problem call each (the rows' titles): the Post-processing
# choices as the presets name them, then the rest.
NAMES = {**POST_NAMES, 'strength': 'Debanding threshold', 'grain': 'Debanding grain', 'pipeline': 'Rescale pipeline', 'input_range': 'Input range', 'tone_curve': 'Tone curve',
         'tone_peak_detect': 'Tone curve · dynamic peak detection', 'tone_contrast': 'Tone curve · contrast recovery',
         'sdr_mode': 'SDR video', 'sdr_white': 'SDR video · white level', 'sdr_peak': 'SDR video · expansion peak',
         'sdr_wide': 'SDR video · wider colours', 'dolby_vision': 'Dolby Vision metadata',
         'enhancement_layer': 'Dolby Vision · enhancement layer'}
PAGES = {'film': "This video's choices", 'film_hdr': "This video's choices"}
ROW = "This video's choices"
ONLY = ' · this video only'
POINTER = ("Player: picture choices changed while a video plays are for that video; Post-processing or HDR ▸ "
           "This video's choices ▸ Save to preset saves them to the preset in effect")
EXTRAS_KEY = 'picture'


def snapshot(window):
    """The post, pipeline, fine and HDR fields currently in effect."""
    setup = window.display.setup
    return {'post': picture_values(window), 'pipeline': config.rescale_data(window.rescale_policy),
            'fine': {'strength': window.strength.value(), 'grain': window.grain.value()},
            'hdr': {field: getattr(setup, field) for field in FILM_DISPLAY}}


def difference(now, base):
    """{part: {key: value}} of ``now`` where it differs from ``base`` (parts without one left out)."""
    found = {}
    for part, values in now.items():
        changed = {key: value for key, value in values.items() if base.get(part, {}).get(key) != value}
        if changed:
            found[part] = changed
    return found


def _shown(value):
    if isinstance(value, bool):
        return 'On' if value else 'Off'
    if value is None:
        return 'Auto'
    if isinstance(value, float):
        return f'{value:g}'
    return str(value)


# HDR source choices stored as mpv's or the settings' values -> their rows' labels.
HDR_LABELS = {'tone_curve': TONE_CURVES, 'input_range': RANGES, 'sdr_mode': SDR_MODES}


def _label(part, key, value):
    """A stored choice as its row names it: 'Chroma', 'Double Movie', 'Spline', 'Limited (16–235)', '203 nits'
    (never the stored value: 'chroma', 'double-movie', 'spline')."""
    if part == 'post' and key in config.LEVELS and type(value) is int:
        return config.level_text(key, value)
    if part == 'pipeline' and key == 'chroma' and isinstance(value, str):
        return rescale_pipeline.short(config.CHROMA_SCALERS.get(value, value))
    if part == 'pipeline' and key == 'double' and isinstance(value, str):
        return rescale_pipeline.double_name(value)
    if part == 'hdr' and isinstance(value, str) and key in HDR_LABELS:
        return HDR_LABELS[key].get(value, value)
    if part == 'hdr' and key == 'tone_contrast' and value in CONTRAST_RECOVERY:
        return CONTRAST_RECOVERY[value]
    if (part == 'hdr' and key in ('sdr_white', 'sdr_peak') and isinstance(value, (int, float))
            and not isinstance(value, bool)):
        return f'{value:g} nits'
    return _shown(value)


def _raw(value):
    """A stored value as it was stored, for a problem line (never turned into On / Auto)."""
    return config.said_value(value)


def read_own(stored, defaults):
    """(choices, problems): the stored choices this build can run, over ``defaults``, and a
    sentence for each one it cannot (dropped: its default runs)."""
    choices, problems = {}, []
    if not isinstance(stored, dict):
        return choices, ([] if stored is None else ['the remembered choices could not be read'])
    # text choices are stored by their keys (config.stored_choice): back to the labels the menus use
    post = config.shown_post(stored.get('post')) if isinstance(stored.get('post'), dict) else {}
    for key, value in post.items():
        if key not in WIDGETS:
            problems.append(f'{config.said_value(key)}: a setting this version does not have')
            continue
        try:
            valid = validate_picture({key: value})
        except ValueError:
            problems.append(f'{NAMES[key]}: {_raw(value)} is no longer offered')
            continue
        choices.setdefault('post', {}).update(valid)
    hdr = stored.get('hdr') if isinstance(stored.get('hdr'), dict) else {}
    for key, value in hdr.items():
        if key not in FILM_DISPLAY:
            problems.append(f'{config.said_value(key)}: a setting this version does not have')
            continue
        try:
            choices.setdefault('hdr', {}).update(validate_display({key: value}))
        except ValueError:
            problems.append(f'{NAMES[key]}: {_raw(value)} is no longer offered')
    pipeline = stored.get('pipeline')
    if isinstance(pipeline, dict) and pipeline:
        policy, said = config.read_rescale_policy({**defaults['pipeline'], **pipeline})
        problems.extend(f'{NAMES["pipeline"]}: {text}' for text in said)
        read = config.rescale_data(policy)
        kept = {k: read[k] for k in pipeline if k in read
                and (read[k] == pipeline[k] or read[k] != defaults['pipeline'].get(k))}
        if kept:
            choices['pipeline'] = kept
    fine = stored.get('fine')
    if isinstance(fine, dict):
        for key, limit in (('strength', 128), ('grain', 32)):
            if type(fine.get(key)) is int and 0 <= fine[key] <= limit:
                choices.setdefault('fine', {})[key] = fine[key]
    return choices, problems


class FilmChoicesFeature(Feature):
    PAGES = PAGES
    PARENTS = {'film': 'post', 'film_hdr': 'display'}

    def __init__(self, window):
        super().__init__(window)
        self.defaults = None     # snapshot() of the defaults while a video plays, else None
        self.opened = ''         # the video they are for (a local path or a stream's address)
        self.problems = []       # remembered choices of this video that could not be used
        self.restored = {}       # this video's own choices put in place when it opened
        self.announce = False    # the opening message names them (opening_note)
        self.log = []            # Playback log lines for when the video has opened
        self.explicit = {}       # {part: {key, …}} the user set for this video (kept even at the default)
        self.seen = None         # snapshot() last looked at: a change since is the user's (_check)
        self.applying = False    # _apply is putting choices in place: not the user's
        self.told = False        # this video's first change said ` · this video only`
        self.pending = None      # a _check waiting for the event loop: the message shown before the change

    # ------------------------------------------------------------ the video's choices
    def own(self):
        """This video's choices ({} without a video): what differs from the defaults, and what the
        user set for it (or it was remembered with) even where it equals the defaults now."""
        if self.defaults is None:
            return {}
        now = snapshot(self.window)
        own = self.difference(now, self.defaults)
        for part, keys in self.explicit.items():
            for key in keys:
                if key in now.get(part, {}):
                    own.setdefault(part, {})[key] = now[part][key]
        if own.get('fine'):
            own.setdefault('post', {})['debandStrength'] = now['post']['debandStrength']
        return own

    def difference(self, now, base):
        level = now['post']['debandStrength']
        if level != base['post']['debandStrength']:
            base = {**base, 'fine': dict(zip(('strength', 'grain'), self.window.deband_fine(level)))}
        return difference(now, base)

    def target(self, own):
        result = {part: {**values, **own.get(part, {})} for part, values in self.defaults.items()}
        level = result['post']['debandStrength']
        if level != self.defaults['post']['debandStrength']:
            result['fine'] = {**dict(zip(('strength', 'grain'), self.window.deband_fine(level))), **own.get('fine', {})}
        return result

    # ------------------------------------------------------------ changes during a video
    def watch(self):
        """A picture or HDR choice may change now (LocalPlayerWindow.apply_picture,
        set_display_setup): looked at once the change and its own message are done."""
        if self.defaults is None or self.applying or self.pending is not None:
            return
        self.pending = (getattr(self.window, '_last_message', None),)
        QTimer.singleShot(0, self.window, self._check)

    def _check(self, notify=True):
        """What changed since ``seen`` is the user's choice for this video; the first one is said."""
        pending, self.pending = self.pending, None
        if self.defaults is None or self.applying or self.seen is None:
            return
        now = snapshot(self.window)
        changed = self.difference(now, self.seen)
        if now['post']['debandStrength'] != self.seen['post']['debandStrength']:
            self.explicit.pop('fine', None)
        self.seen = now
        if not changed:
            return
        for part, values in changed.items():
            self.explicit.setdefault(part, set()).update(values)
        if self.told or not notify:
            return
        self.told = True
        window = self.window
        message = getattr(window, '_last_message', None)
        if pending is not None and message is not None and message is not pending[0]:
            text = osd_literal(message[0])     # the change's own message, still on the picture
        else:
            text = osd_literal(self.describe(changed, defaults=False))
        window.show_text(text + ONLY, 3000)
        self.backend.note(POINTER)

    def load_options(self, entry):
        window = self.window
        opened = window.local_path or getattr(window, 'stream_url', '')
        if not opened or opened == self.opened:
            return {}           # a reload of the same video keeps what is in effect
        self.defaults = None       # the previous file’s overrides have already been recorded
        window.presets.file_changed()
        self.defaults = snapshot(window)
        self.opened = opened
        extras = (entry.extras if entry is not None else None) or {}
        stored = extras.get(EXTRAS_KEY) if window.local_path else None    # streams are not remembered
        choices, self.problems = read_own(stored, self.defaults)
        target = self.target(choices)
        self.explicit = {part: set(values) for part, values in choices.items()}
        self.told = False
        self._apply(target)
        self.restored = {part: dict(values) for part, values in choices.items()}
        self.announce = bool(self.restored)
        # Logged once the video has opened (opening_note): its Playback log section starts at loadfile.
        self.log = ([f'Player: this video\'s own picture choices: {self.describe(self.restored)}'] if self.restored
                    else []) + [f'Player: a remembered picture choice was not used, the default runs: {problem}'
                                for problem in self.problems]
        return {}

    def entry_state(self):
        if self.defaults is not None:
            self._check(notify=False)       # a change not looked at yet is kept too
        own = self.own() if self.window.local_path else {}
        if isinstance(own.get('post'), dict):
            own = {**own, 'post': config.stored_post(own['post'])}     # text choices by their stored keys
        return {EXTRAS_KEY: own} if own else {}

    def whole(self):
        """Every picture choice in effect now, in the form entry_state keeps this video's own ({} without a local
        video): for a player that must show this video as it shows here whatever preset is in effect there (a
        processed copy's: its rules choose for the file's display, and a preset chosen by hand holds for this
        session's video only)."""
        if self.defaults is None or not self.window.local_path:
            return {}
        now = snapshot(self.window)
        return {EXTRAS_KEY: {**now, 'post': config.stored_post(now['post'])}}

    def file_closed(self):
        if self.defaults is not None:
            self._apply(self.defaults)
        self.defaults, self.opened, self.problems, self.restored, self.announce = None, '', [], {}, False
        self.log, self.explicit, self.seen, self.told = [], {}, None, False

    def opening_note(self):
        """For the opening message (LocalPlayerWindow._file_loaded): once per video; the
        Playback log gets the choices and the ones not used at the same time."""
        for line in self.log:
            self.backend.note(line)
        self.log = []
        if not self.announce:
            return ''
        self.announce = False
        return ROW

    def _apply(self, target):
        """Put ``target`` (a snapshot) in place: the Post-processing choices and the pipeline
        in one re-apply, then the HDR fields; Compare stays as it is."""
        window = self.window
        now = snapshot(window)
        post = {key: value for key, value in target['post'].items() if now['post'].get(key) != value}
        pipeline = target['pipeline'] != now['pipeline']
        self.applying = True
        try:
            if pipeline:
                policy, _ = config.read_rescale_policy(target['pipeline'])
                window._set_rescale_policy(policy, apply=False)
            if post:
                window.set_picture(post, end_compare=False, save=False)
            elif pipeline:
                window.apply_picture()
            window.apply_fine(target['fine']['strength'], target['fine']['grain'])
            hdr = {key: value for key, value in target['hdr'].items() if now['hdr'].get(key) != value}
            if hdr:
                window.set_display_setup(osd=False, **hdr)
        finally:
            self.applying = False
        self.seen = snapshot(window)

    def save_to_preset(self):
        """This video's choices are saved to the preset in effect (an explicit save: design 11.20 Presets), and
        its HDR source choices become the shared HDR defaults."""
        if self.defaults is None:
            return
        self._check(notify=False)
        own = self.own()
        presets = self.window.presets
        pipeline = own.get('pipeline', {})
        if 'bands' in pipeline:
            # A file owns its entire band table. Compare its controls with the preset used as this file's defaults.
            base = config.read_rescale_policy(self.defaults['pipeline'])[0]
            before = rescale_pipeline.controls(base)
            current = rescale_pipeline.controls(self.window.rescale_policy)
            del pipeline['bands']
            pipeline.update({k: current[k] for k in ('double_from', 'shrink', 'enlarge') if current[k] != before[k]})
        values = presets.save_file_choices(own)
        if values is None:
            return
        self.defaults = snapshot(self.window)
        self.defaults['post'] = values['post']
        self.defaults['fine'] = dict(zip(('strength', 'grain'), self.window.deband_fine(values['post']['debandStrength'])))
        self.defaults['pipeline'] = values['pipeline']
        self.restored, self.problems, self.explicit = {}, [], {}
        self._apply(self.defaults)
        self.window.show_text(f'These picture choices are now the preset {presets.name()}')

    def back_to_defaults(self):
        if self.defaults is None:
            return
        self._apply(self.defaults)
        self.restored, self.problems, self.explicit = {}, [], {}
        self.window.show_text(f'Picture choices: back to the preset {self.window.presets.name()}')

    def rebase(self, values):
        """Another preset is in effect while a video plays (the selection rules chose it, or it was chosen): its
        values ({'post', 'pipeline'}) are the video's base from now on, and the video's own choices stay on top.
        False without a video."""
        if self.defaults is None:
            return False
        self._check(notify=False)
        own = self.own()
        self.defaults = {**self.defaults, 'post': {**self.defaults['post'], **(values.get('post') or {})},
                         'pipeline': values['pipeline'],
                         'fine': dict(zip(('strength', 'grain'), self.window.deband_fine(values['post']['debandStrength'])))}
        self._apply(self.target(own))
        return True

    # ------------------------------------------------------------ settings
    # ------------------------------------------------------------ the menus
    def describe(self, own=None, defaults=True):
        """'Debanding: Off (default On); Tone curve: Spline (default Auto)': each choice by its row's label."""
        own = self.own() if own is None else own
        parts = []
        for part in ('post', 'pipeline', 'fine', 'hdr'):
            for key, value in own.get(part, {}).items():
                base = (self.defaults or {}).get(part, {}).get(key)
                default = f' (default {_label(part, key, base)})' if defaults and self.defaults else ''
                if part == 'pipeline':
                    parts.append(PIPELINE_NAMES.get(key, NAMES['pipeline'])
                                 + ('' if key == 'bands' else f': {_label(part, key, value)}{default}'))
                    continue
                # a level that does not run says why, as its row does
                off = (self.window.levels_status if part == 'post' and key in config.LEVELS
                       and value != config.LEVELS[key][3] and self.window.levels_status else '')
                parts.append(f'{NAMES[key]}: {_label(part, key, value)}' + (f' · {off}' if off else '')
                             + (default if defaults else ''))
        return '; '.join(dict.fromkeys(parts))

    def short_value(self):
        """The row's value: the names of what differs ('Debanding, Tone curve')."""
        own = self.own()
        names = [NAMES['pipeline'] if part == 'pipeline' else NAMES[key].split(' · ')[0]
                 for part in ('post', 'pipeline', 'fine', 'hdr') for key in own.get(part, {})]
        names = list(dict.fromkeys(names))
        if not names:
            return 'Not used' if self.problems else ''
        return ', '.join(names) if len(names) <= 2 else f'{len(names)} choices'

    def shown(self):
        """The row shows while a video plays with its own choices or a remembered one not used."""
        return self.defaults is not None and bool(self.own() or self.problems)

    def motion_way_back(self):
        """The Motion page's note while this video has its own Motion choice and the preset's mode is
        greyed for it (not needed here), so the page cannot pick it again; '' otherwise."""
        if 'motion' not in self.own().get('post', {}):
            return ''
        preset = self.defaults.get('post', {}).get('motion')
        if not preset or not self.window.motion_menu()['why'].get(preset):
            return ''
        return (f'{preset}, the preset\'s mode, is not needed for this video, so it cannot be picked here. '
                f'Back to it: {ROW} ▸ Back to the preset (every choice of this video goes back). '
                'Motion\'s switch on Post-processing turns Motion off.')

    def fill(self, menu, page):
        if page == 'motion':
            way_back = self.motion_way_back()
            if way_back:
                menu.note(way_back)
            return False        # the page's own rows follow
        if page in ('post', 'display'):
            if self.shown():
                target = 'film' if page == 'post' else 'film_hdr'
                menu.row(ROW, self.short_value(), 'movie-cog-outline', lambda: menu.options(target), arrow=True)
            return False        # the page's own rows follow
        if page not in PAGES:
            return False
        own = self.own()
        menu.note('Picture choices changed while this video plays are kept for it and come back when it opens '
                  f'again. Without a video, the menus change the preset in effect ({self.window.presets.name()}).')
        if own:
            for line in self.describe(own).split('; '):
                menu.note(line)
        for problem in self.problems:
            menu.note(f'Not used, the default runs: {problem}', 'muted')
        back = 'post' if page == 'film' else 'display'
        if own:
            name = self.window.presets.name()
            menu.row('Save to preset', name, callback=lambda: (self.save_to_preset(), menu.options(back)))
            menu.row('Back to the preset', name, callback=lambda: (self.back_to_defaults(), menu.options(back)))
        return True


def feature_of(window):
    return next((f for f in getattr(window, 'features', ()) if isinstance(f, FilmChoicesFeature)), None)


FEATURES = (FilmChoicesFeature,)
