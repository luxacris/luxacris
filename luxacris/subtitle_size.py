# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Subtitles ▸ Size and position, one definition for both desktop players and the browser's in-page menu.

Each desktop player keeps its own size, position and In black bars in its own settings (SETTINGS), for all its
videos: the window's subtitle_style (player_subtitles), which the local player's view feature reads and sends with
its text style (local_view). Here are the page's rows, the row's value, the steps and their bounds, the OSD texts,
and how a player reads and keeps them.
A row's ``change`` is what a pick sets ({'scale': 1.1}, {'position': 98}, {'in_bars': True}; Reset both size
and position), the values a player gives ``styled``."""
from typing import NamedTuple

from .view_math import POSITION_MAX, POSITION_MIN, POSITION_STEP, SCALE_MAX, SCALE_MIN, SCALE_STEP, clamp

PAGE, TITLE, PARENT, GLYPH = 'sub_style', 'Size and position', 'subtitles', 'format-size'
SETTINGS = {'scale': 'subtitles/scale', 'position': 'subtitles/position', 'in_bars': 'subtitles/position_bars'}
# Measured on the bundled mpv (tests/test_subtitles_console_mpv.py): plain text sits from the window's bottom, in
# its bars; In black bars (sub-ass-force-margins) moves styled subtitles there, and image subtitles by sub-pos.
NOTE = ("For text and image (PGS) subtitles. Plain text subtitles (SRT, WebVTT, YouTube's captions) sit at the "
        'bottom of the window, in its black bars where it has them. In black bars puts styled subtitles (ASS) '
        'there too and moves image subtitles down by a tenth of the picture.')
STEPS = ('larger', 'smaller', 'higher', 'lower')    # the keys' and the rows' steps (steps)
OSD_MS = 1500       # the size's and the position's message; In black bars' shows as long as any other


class Style(NamedTuple):
    scale: float = 1.0      # mpv's sub-scale
    position: int = 100     # mpv's sub-pos before the black bars and the console move it (view_math)
    in_bars: bool = False


DEFAULT = Style()


def _scale(value):
    return round(clamp(value, SCALE_MIN, SCALE_MAX), 2)


def _position(value):
    return int(clamp(value, POSITION_MIN, POSITION_MAX))


def restored(settings):
    """The Style kept in `settings` (SETTINGS): a value that cannot be read is the default, a number out of
    range the nearest in range."""
    def number(key, default, kind):
        value = settings.value(SETTINGS[key])
        try:
            return kind(value) if value not in (None, '') else default
        except (TypeError, ValueError):
            return default
    bars = settings.value(SETTINGS['in_bars'], False)
    return Style(_scale(number('scale', 1.0, float)), _position(number('position', 100, int)),
                 bars is True or str(bars).lower() in ('true', '1', 'yes'))


def save(settings, style):
    """Keep `style` in `settings`, as restored() reads it."""
    for key, value in style._asdict().items():
        settings.setValue(SETTINGS[key], value)


def styled(style, scale=None, position=None, in_bars=None):
    """`style` with the given values (within the bounds: steps(), Reset's and the browser's check give them so), and
    the OSD's message for the change with its time in ms (None: the player's usual): the switch's where it changed,
    else the position's, else the size's."""
    new = Style(style.scale if scale is None else scale, style.position if position is None else position,
                style.in_bars if in_bars is None else in_bars)
    if in_bars is not None:
        return new, 'Subtitles in black bars' if new.in_bars else 'Subtitles in the picture', None
    if position is not None:
        return new, f'Subtitle position {new.position} %' + (' (default)' if new.position == 100 else ''), OSD_MS
    return new, f'Subtitle size {round(new.scale * 100)} %', OSD_MS


def steps(style):
    """The keys' and the rows' changes: {step of STEPS: change}, each within the bounds (a step past one sets it
    again, as the browser's in-page menu sends it); a key's action is 'subtitles_<step>'."""
    return {'larger': {'scale': _scale(style.scale + SCALE_STEP)},
            'smaller': {'scale': _scale(style.scale - SCALE_STEP)},
            'higher': {'position': _position(style.position - POSITION_STEP)},
            'lower': {'position': _position(style.position + POSITION_STEP)}}


def value(style):
    """The Subtitles page's row: '100 %', '110 % · in bars'."""
    return f'{round(style.scale * 100)} %' + (' · in bars' if style.in_bars else '')


def rows(style):
    """The page below its back row, as data: the note, then Larger and Smaller (the size their value), Higher and
    Lower (the position), the switch In black bars, and Reset while the size or the position is not the default.
    Every row has its glyph; a pick stays on the page ('stay')."""
    step = steps(style)

    def choice(title, glyph, change, shown=''):
        return {'kind': 'choice', 'title': title, 'value': shown, 'glyph': glyph, 'change': change, 'stay': True}
    out = [{'kind': 'note', 'text': NOTE},
           choice('Larger', 'format-font-size-increase', step['larger'], f'{round(style.scale * 100)} %'),
           choice('Smaller', 'format-font-size-decrease', step['smaller']),
           choice('Higher', 'arrow-up', step['higher'], f'{style.position} %'),
           choice('Lower', 'arrow-down', step['lower']),
           {'kind': 'toggle', 'title': 'In black bars', 'value': '', 'checked': style.in_bars,
            'glyph': 'arrow-collapse-down', 'change': {'in_bars': not style.in_bars}}]
    if (style.scale, style.position) != (DEFAULT.scale, DEFAULT.position):
        out.append(choice('Reset', 'refresh', {'scale': DEFAULT.scale, 'position': DEFAULT.position}))
    return out


def page(style):
    """The page for the browser's in-page menu: {title, parent, action, value, glyph, rows}; 'action' is the
    browser action a row's change goes with, 'value' and 'glyph' its row on the Subtitles page."""
    return {'title': TITLE, 'parent': PARENT, 'action': 'subtitleStyle', 'value': value(style), 'glyph': GLYPH,
            'rows': rows(style)}
