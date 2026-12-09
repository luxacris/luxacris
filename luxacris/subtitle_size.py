# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Subtitles ▸ Size and position, one definition for both desktop players and the browser's in-page menu.

Each desktop player keeps its own size, position and In black bars in its own settings (SETTINGS), for all its
videos: the window's subtitle_style (player_subtitles), which the local player's view feature reads and sends with
its text style (local_view). Here are the page's rows, the row's value, the changes and their bounds, the OSD
texts, and how a player reads and keeps them. A key or a row names its change (CHANGES); the window applies it to
the style it holds (change), so quick picks add up wherever they come from. The YouTube player also takes the
caption size the viewer chose on YouTube (YOUTUBE_SIZES)."""
from typing import NamedTuple

from .view_math import POSITION_MAX, POSITION_MIN, POSITION_STEP, SCALE_MAX, SCALE_MIN, SCALE_STEP, clamp

PAGE, TITLE, PARENT, GLYPH = 'sub_style', 'Size and position', 'subtitles', 'format-size'
SETTINGS = {'scale': 'subtitles/scale', 'position': 'subtitles/position', 'in_bars': 'subtitles/position_bars'}
# Measured on the bundled mpv (tests/test_subtitles_console_mpv.py): plain text sits from the window's bottom, in
# its bars; In black bars (sub-ass-force-margins) moves styled subtitles there, and image subtitles by sub-pos.
NOTE = ("For text and image (PGS) subtitles. Plain text subtitles (SRT, WebVTT, YouTube's captions) sit at the "
        'bottom of the window, in its black bars where it has them. In black bars puts styled subtitles (ASS) '
        'there too and moves image subtitles down by a tenth of the picture. Lower takes text and styled subtitles '
        "down to their own place (100 %); past it only image subtitles go on, down to the picture's edge.")
STEPS = ('larger', 'smaller', 'higher', 'lower')    # the keys' changes; a key's action is 'subtitles_<step>'
CHANGES = (*STEPS, 'in_bars', 'reset')               # the rows' (change): the steps, the switch, Reset
# YouTube's caption Font size, by the step its player keeps for it (getSubtitlesUserSettings' fontSizeIncrement),
# as the player's scale: read off YouTube's own caption options on the real page, signed out
# (tests/youtube_caption_handoff.py). Past the player's largest (SCALE_MAX) it takes that.
YOUTUBE_SIZES = {-2: 0.5, -1: 0.75, 0: 1.0, 1: 1.5, 2: 2.0, 3: 3.0, 4: 4.0}
# What the YouTube player orders a YouTube size by (BrowserBridge.take_youtube_size): when its own size was last
# set (by the viewer, or taken from YouTube: when YouTube saved it), in ms since 1970 as the browser counts them,
# and the step YouTube last showed at a handoff.
CHOSEN_KEY, YOUTUBE_KEY = 'subtitles/size_chosen', 'subtitles/youtube_size'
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


def size_order(settings):
    """(when the size was last set, the step YouTube last showed), as kept in `settings` (CHOSEN_KEY,
    YOUTUBE_KEY): 0, before any, and None where none is kept or it cannot be read."""
    def whole(key):
        try:
            return int(settings.value(key))
        except (TypeError, ValueError):
            return None
    step = whole(YOUTUBE_KEY)
    return whole(CHOSEN_KEY) or 0, step if step in YOUTUBE_SIZES else None


def youtube_scale(step):
    """The player's scale for YouTube's step (YOUTUBE_SIZES), within the player's bounds."""
    return _scale(YOUTUBE_SIZES[step])


def save(settings, style):
    """Keep `style` in `settings`, as restored() reads it."""
    for key, value in style._asdict().items():
        settings.setValue(SETTINGS[key], value)


def shown(style, lowest):
    """The position the playing subtitles show at: the kept one, no lower than their kind's lowest
    (view_math.lowest_position)."""
    return min(style.position, lowest)


def styled(style, lowest, scale=None, position=None, in_bars=None):
    """`style` with the given values (within the bounds: change() and youtube_scale() give them so), and
    the OSD's message for the change with its time in ms (None: the player's usual): the switch's where it changed,
    else the position's (where the playing subtitles show, `lowest` their kind's lowest), else the size's."""
    new = Style(style.scale if scale is None else scale, style.position if position is None else position,
                style.in_bars if in_bars is None else in_bars)
    if in_bars is not None:
        return new, 'Subtitles in black bars' if new.in_bars else 'Subtitles in the picture', None
    if position is not None:
        at = shown(new, lowest)
        return new, f'Subtitle position {at} %' + (' (default)' if at == 100 else ''), OSD_MS
    return new, f'Subtitle size {round(new.scale * 100)} %', OSD_MS


def change(style, name, lowest):
    """What the change `name` (CHANGES) sets from `style`, the values styled() takes: a step within the bounds
    (one past a bound sets the bound again), the switch turned, Reset's size and position. Higher and Lower step
    from where the playing subtitles show (`lowest`: their kind's lowest, view_math.lowest_position), so each step
    moves them; Lower there keeps the position kept (a lower one an image track shows)."""
    at = shown(style, lowest)
    return {'larger': {'scale': _scale(style.scale + SCALE_STEP)},
            'smaller': {'scale': _scale(style.scale - SCALE_STEP)},
            'higher': {'position': _position(at - POSITION_STEP)},
            'lower': {'position': min(at + POSITION_STEP, lowest) if at < lowest else style.position},
            'in_bars': {'in_bars': not style.in_bars},
            'reset': {'scale': DEFAULT.scale, 'position': DEFAULT.position}}[name]


def value(style):
    """The Subtitles page's row: '100 %', '110 % · in bars'."""
    return f'{round(style.scale * 100)} %' + (' · in bars' if style.in_bars else '')


def rows(style, lowest):
    """The page below its back row, as data: the note, then Larger and Smaller (the size their value), Higher and
    Lower (where the playing subtitles show, `lowest` their kind's lowest), the switch In black bars, and Reset while
    the size or the position is not the default. Every row has its glyph and names its change (CHANGES); a pick stays
    on the page ('stay')."""
    def choice(title, glyph, name, shown=''):
        return {'kind': 'choice', 'title': title, 'value': shown, 'glyph': glyph, 'change': name, 'stay': True}
    out = [{'kind': 'note', 'text': NOTE},
           choice('Larger', 'format-font-size-increase', 'larger', f'{round(style.scale * 100)} %'),
           choice('Smaller', 'format-font-size-decrease', 'smaller'),
           choice('Higher', 'arrow-up', 'higher', f'{shown(style, lowest)} %'),
           choice('Lower', 'arrow-down', 'lower'),
           {'kind': 'toggle', 'title': 'In black bars', 'value': '', 'checked': style.in_bars,
            'glyph': 'arrow-collapse-down', 'change': 'in_bars'}]
    if (style.scale, style.position) != (DEFAULT.scale, DEFAULT.position):
        out.append(choice('Reset', 'refresh', 'reset'))
    return out


def page(style, lowest):
    """The page for the browser's in-page menu: {title, parent, action, value, glyph, rows}; 'action' is the
    browser action a row's change goes with, 'value' and 'glyph' its row on the Subtitles page."""
    return {'title': TITLE, 'parent': PARENT, 'action': 'subtitleStyle', 'value': value(style), 'glyph': GLYPH,
            'rows': rows(style, lowest)}
