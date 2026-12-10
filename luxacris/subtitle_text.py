# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Subtitles ▸ Text style (design 11.29), one definition for both desktop players and the browser's in-page menu.

Each desktop player keeps its own colour, edge, outline and Apply to styled subtitles (ASS) in its own settings
(SETTINGS), for all its videos, as it keeps Size and position (subtitle_size): the window's subtitle_text
(player_subtitles), which it sends with the size and position (place_subtitles). Here are the page's rows, the row's
value, the changes, mpv's properties, and how a player reads and keeps them. A row names its change
(CHANGES); the window applies it to the style it holds (change).

Text subtitles take the style (sub-color, sub-outline-size, sub-border-style, sub-shadow-offset, sub-back-color);
styled (ASS) subtitles keep their own unless the switch forces it (sub-ass-override=force; mpv's default scale
otherwise), image subtitles never take it."""
from typing import NamedTuple

from . import design_tokens as T

PAGE, TITLE, PARENT, GLYPH = 'sub_text', 'Text style', 'subtitles', 'format-color-text'
COLOURS = {'white': ('White', T.WHITE), 'yellow': ('Yellow', T.SUBTITLE_YELLOW), 'grey': ('Light grey', T.SUBTITLE_GREY)}
EDGES = {'outline': 'Outline', 'shadow': 'Outline and shadow', 'box': 'Box'}
EDGE_SHORT = {'outline': 'outline', 'shadow': 'shadow', 'box': 'box'}
# Outline sizes in mpv's scaled pixels (at a 720-line window); 1.65 is mpv's own.
OUTLINES = {'thin': ('Thin', 1.0), 'normal': ('Normal', 1.65), 'thick': ('Thick', 3.0)}
SETTINGS = {'colour': 'subtitles/text_colour', 'edge': 'subtitles/text_edge', 'outline': 'subtitles/text_outline',
            'ass': 'subtitles/text_ass'}
ASS_SWITCH = 'Apply to styled subtitles (ASS)'
NOTE = ('For text subtitles (SRT, WebVTT and other plain text). Styled subtitles (ASS) keep their own look unless '
        f'{ASS_SWITCH} is on; image subtitles (PGS) are pictures and keep theirs.')
ASS_NOTE = 'On, styled subtitles take this colour, edge and outline too; signs and karaoke may look wrong.'
# A row's change (change()): a colour, an edge or an outline by its key, the switch, Reset.
CHANGES = (*COLOURS, *EDGES, *OUTLINES, 'ass', 'reset')


class Style(NamedTuple):
    colour: str = 'white'
    edge: str = 'outline'
    outline: str = 'normal'
    ass: bool = False


DEFAULT = Style()


def mpv_colour(colour, alpha=0xFF):
    """mpv's '#AARRGGBB' from a token's '#rrggbb'."""
    return f'#{alpha:02X}{colour[1:].upper()}'


SHADOW = (2.0, mpv_colour(T.SUBTITLE_EDGE, T.SUBTITLE_SHADOW_ALPHA))   # offset (scaled px), colour: a soft shadow
BOX = (6.0, mpv_colour(T.SUBTITLE_EDGE, T.SUBTITLE_BOX_ALPHA))         # the box's margin (mpv uses the shadow offset)
NO_EDGE = (0.0, mpv_colour(T.SUBTITLE_EDGE, 0))


def properties(style):
    """mpv's properties for the text style (always every key, so a change back resets)."""
    offset, back = SHADOW if style.edge == 'shadow' else BOX if style.edge == 'box' else NO_EDGE
    return {'sub-color': COLOURS.get(style.colour, COLOURS['white'])[1].upper(),
            'sub-outline-size': OUTLINES.get(style.outline, OUTLINES['normal'])[1],
            'sub-border-style': 'background-box' if style.edge == 'box' else 'outline-and-shadow',
            'sub-shadow-offset': offset, 'sub-back-color': back,
            'sub-ass-override': 'force' if style.ass else 'scale'}


def restored(settings):
    """The Style kept in `settings` (SETTINGS): a value that cannot be read is the default."""
    colour, edge, outline = (settings.value(SETTINGS[key], getattr(DEFAULT, key)) for key in ('colour', 'edge', 'outline'))
    ass = settings.value(SETTINGS['ass'], False)
    return Style(colour if colour in COLOURS else DEFAULT.colour, edge if edge in EDGES else DEFAULT.edge,
                 outline if outline in OUTLINES else DEFAULT.outline, ass is True or str(ass).lower() in ('true', '1', 'yes'))


def save(settings, style):
    """Keep `style` in `settings`, as restored() reads it."""
    for key, value in style._asdict().items():
        settings.setValue(SETTINGS[key], value)


def change(style, name):
    """`style` after the change `name` (CHANGES): a colour, an edge or an outline by its key, the switch turned,
    Reset's default."""
    if name == 'reset':
        return DEFAULT
    if name == 'ass':
        return style._replace(ass=not style.ass)
    field = 'colour' if name in COLOURS else 'edge' if name in EDGES else 'outline'
    return style._replace(**{field: name})


def value(style):
    """The Subtitles page's row: 'White · outline', 'White · thin outline', 'Yellow · box · styled too'."""
    thickness = '' if style.outline == 'normal' else OUTLINES[style.outline][0].lower()
    if style.edge == 'outline':
        edge = f'{thickness} outline' if thickness else 'outline'
    else:
        edge = EDGE_SHORT[style.edge] + (f' · {thickness} outline' if thickness else '')
    return f'{COLOURS[style.colour][0]} · {edge}' + (' · styled too' if style.ass else '')


def rows(style):
    """The page below its back row, as data: the note, Colour, Edge and Outline with their choices (the one in effect
    checked), the switch with its muted note, and Reset while the style is not the default. Every row names its
    change (CHANGES); a pick stays on the page ('stay')."""
    def choice(title, name, checked):
        return {'kind': 'choice', 'title': title, 'value': '', 'checked': checked, 'change': name, 'stay': True}
    out = [{'kind': 'note', 'text': NOTE}, {'kind': 'section', 'text': 'Colour'}]
    out += [choice(name, key, style.colour == key) for key, (name, _) in COLOURS.items()]
    out.append({'kind': 'section', 'text': 'Edge'})
    out += [choice(name, key, style.edge == key) for key, name in EDGES.items()]
    out.append({'kind': 'section', 'text': 'Outline'})
    out += [choice(name, key, style.outline == key) for key, (name, _) in OUTLINES.items()]
    out += [{'kind': 'toggle', 'title': ASS_SWITCH, 'value': '', 'checked': style.ass, 'change': 'ass'},
            {'kind': 'note', 'text': ASS_NOTE, 'tone': 'muted'}]
    if style != DEFAULT:
        out.append(choice('Reset', 'reset', False))
    return out


def page(style):
    """The page for the browser's in-page menu: {title, parent, action, value, glyph, rows}; 'action' is the
    browser action a row's change goes with, 'value' and 'glyph' its row on the Subtitles page."""
    return {'title': TITLE, 'parent': PARENT, 'action': 'subtitleText', 'value': value(style), 'glyph': GLYPH,
            'rows': rows(style)}
