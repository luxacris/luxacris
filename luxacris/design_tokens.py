# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Lux Acris design tokens: the palette and type the UI is drawn with.

Pure constants. luxacris/*.py style sheets and painters take their colours from
here (no hard-coded hex in the UI modules; tests/test_design_tokens.py checks
it). See docs/brand/design-code.md for the roles and the measured contrast
table, which tests/test_design_tokens.py keeps in sync with these values.

All colours are sRGB hex. On the user's Windows HDR desktop they are mapped
to the SDR white level like any other UI colour.
"""

# --- Palette -----------------------------------------------------------------
# The brand's full scales (design-code.md section 1): not every step is used by the UI.

# Ink: the black base ramp, neutral with a hint of cool.
INK_950 = '#0a0a0b'
INK_900 = '#0f0f10'
INK_850 = '#151517'
INK_800 = '#1c1c1f'
INK_700 = '#26262a'
INK_600 = '#333338'
INK_500 = '#5a5a62'
INK_400 = '#7a7a84'
INK_300 = '#a3a3ad'
INK_200 = '#c8c8d0'
INK_100 = '#e6e6ea'
INK_50 = '#f5f5f7'

# Beam yellow: the brand and UI accent. A cool lemon-gold, deliberately
# away from Plex's amber (#e5a00d / #ebaf00).
YELLOW_200 = '#fff0a0'
YELLOW_300 = '#ffe14d'
YELLOW_400 = '#ffd60a'  # brand yellow
YELLOW_500 = '#f2bd00'
YELLOW_700 = '#8a6a00'

# Breach orange: the second brand colour. A red-leaning orange, away from
# VLC's #ff8800. Used in the logo and the seek bar's beam gradient only,
# never for text or status.
ORANGE_300 = '#ff9a5c'
ORANGE_500 = '#ff6b1a'  # brand orange
ORANGE_600 = '#e8550c'
ORANGE_800 = '#7a2a00'

# Status hues, chosen to stay clear of yellow and orange: rose-magenta for
# errors, violet for warnings, blue for information, green for success.
# Each status is always shown with its icon and a word, never by colour alone.
ROSE_400 = '#ff5f9e'
ROSE_900 = '#3a1222'
VIOLET_300 = '#c2a6ff'
VIOLET_900 = '#261a40'
BLUE_300 = '#7cc0ff'
BLUE_900 = '#0f2638'
GREEN_300 = '#5fdc93'
GREEN_900 = '#0f2a1c'

WHITE = '#ffffff'
BLACK = '#000000'

# --- Roles -------------------------------------------------------------------

# Surfaces, from the video's own black up to menus.
SURFACE_VIDEO = BLACK  # letterbox / behind the picture
SURFACE_BASE = INK_900  # home page, dialogs
SURFACE_RAISED = INK_800  # settings menu, post-processing panel
SURFACE_OVERLAY = INK_700  # menus and tooltips on top of panels
SURFACE_HOVER = INK_600  # row hover on raised surfaces
SEPARATOR = INK_600  # hairlines between groups (decorative, no contrast target)
BORDER_CONTROL = INK_400  # outline of inputs and key caps (>= 3:1 on surfaces)

# Text.
TEXT_PRIMARY = INK_50
TEXT_SECONDARY = INK_300  # values, captions, hints
TEXT_DISABLED = INK_500  # exempt from WCAG contrast; never the only cue
TEXT_ON_ACCENT = INK_900  # labels on yellow buttons and on the toggle

# Accent (yellow) and its states.
ACCENT = YELLOW_400  # toggles on, primary button, slider handle, selected tab
ACCENT_HOVER = YELLOW_300
ACCENT_PRESSED = YELLOW_500
ACCENT_TEXT = YELLOW_400  # links / active labels on dark surfaces
ACCENT_MUTED = '#605419'  # toggle "on but unavailable" track: yellow at 30 % over SURFACE_RAISED
SELECTION = '#403a1c'  # selected row: yellow at 16 % over SURFACE_RAISED
FOCUS_RING = WHITE  # 2 px, 2 px outside the control, so it never touches yellow
# Toggle off: a track >= 3:1 on the surfaces it sits on, and a knob >= 3:1 on the track (a
# disabled toggle that is off uses TEXT_DISABLED, exempt).
SWITCH_TRACK_OFF = '#6a6a72'
SWITCH_KNOB_OFF = INK_200

# Seek bar: the played part is the beam, orange to yellow; the handle is yellow.
SEEK_PLAYED_START = ORANGE_500
SEEK_PLAYED_END = YELLOW_400
SEEK_HANDLE = YELLOW_400
# The unplayed groove. It sits on the console (CONSOLE_*, below), which is at its lightest over a
# white picture: this grey keeps 3:1 there.
SEEK_TRACK = '#76767e'
# The beam's gradient spans the played part, so where played meets unplayed (at the handle) it
# is always SEEK_PLAYED_END: that is the boundary pair. The orange start only touches the track
# at position 0, under the handle, and the track cannot be >= 3:1 on both video black and orange.
LOOP_MARKER = BLUE_300
# Text subtitles' colours (Subtitles > Text style, design 11.29; White is WHITE): the classic
# subtitle yellow and a light grey, drawn by mpv over the picture with SUBTITLE_EDGE.
SUBTITLE_YELLOW = '#ffe600'
SUBTITLE_GREY = '#c8c8c8'
# The shadow and the box behind text subtitles: black at these alphas (0-255).
SUBTITLE_EDGE = BLACK
SUBTITLE_SHADOW_ALPHA = 0xA0
SUBTITLE_BOX_ALPHA = 0xB0
# The volume slider's groove, on the console beside the seek bar: the seek groove's grey (a translucent
# white would blend to about 2.4:1 on the lightest console). Its fill and handle are
# TEXT_PRIMARY.
VOLUME_TRACK = SEEK_TRACK

# The console (design-code 9): SURFACE_BASE at CONSOLE_ALPHA over the picture. Over a white picture
# it is at its lightest, CONSOLE_LIGHTEST (the blend, checked by tests/test_player_layout.py); the
# console's pairs are measured against that.
CONSOLE_ALPHA = 230
CONSOLE_LIGHTEST = '#272727'
# Playback info (the I overlay, mpv's OSD text) sits on the console's surface: one box fitted to
# its lines (mpv's osd-border-style=background-box), SURFACE_BASE at CONSOLE_ALPHA, so its text
# pairs are the console's whatever the picture.
INFO_BACKDROP = SURFACE_BASE
INFO_BACKDROP_ALPHA = CONSOLE_ALPHA


# mpv's own osd-back-color (#AF000000), set again when Playback info closes
MPV_OSD_BACK = '#000000'
MPV_OSD_BACK_ALPHA = 0xAF


def mpv_colour(hex_colour, alpha=255):
    """'#rrggbb' with an alpha (0-255) as mpv's '#AARRGGBB'."""
    return f'#{alpha:02X}{hex_colour.lstrip("#").upper()}'


# Tints: TINT (white) or SHADE (black) at an alpha (0-255) over whatever is beneath.
TINT = WHITE
SHADE = BLACK
TINT_HOVER = 25             # a hovered or keyboard-focused flat button; the speed slider's focus
TINT_TRACK_DISABLED = 30    # the volume groove while there is no audio
TINT_PLAY = (14, 30, 46)    # inside the play ring: at rest, hovered, pressed
TINT_PROGRESS_TRACK = 40    # the unwatched part of the line under a home page entry
TINT_LIST_HOVER = 18        # a home page list row hovered
TINT_LIST_SELECTED = 34     # a home page list row selected
SHADE_SEEK_MARK = 200       # the marks on the seek bar (chapters)


def rgb(hex_colour):
    """'#rrggbb' as (r, g, b), 0-255 each."""
    return tuple(int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))


def rgba(hex_colour, alpha):
    """'#rrggbb' at an alpha (0-255) as a style sheet's 'rgba(r,g,b,a)'."""
    return 'rgba({},{},{},{})'.format(*rgb(hex_colour), alpha)


# Status: hue + icon + word. Icons are QtAwesome Material Design glyphs.
ERROR = ROSE_400
ERROR_SURFACE = ROSE_900
ERROR_ICON = 'mdi6.alert-octagon'
WARNING = VIOLET_300
WARNING_SURFACE = VIOLET_900
WARNING_ICON = 'mdi6.alert'
INFO = BLUE_300
INFO_SURFACE = BLUE_900
INFO_ICON = 'mdi6.information-outline'
SUCCESS = GREEN_300
SUCCESS_SURFACE = GREEN_900
SUCCESS_ICON = 'mdi6.check-circle-outline'

# Edge extension: sits next to YouTube's red (#ff0000 / #ff0033). Its switch
# uses the same yellow track and an ink knob, so it never reads as YouTube's.
EXT_SWITCH_ON = YELLOW_400
EXT_SWITCH_KNOB_ON = INK_900
EXT_MENU_SURFACE = 'rgba(20,20,22,.94)'

# --- Typography ----------------------------------------------------------------

FONT_FAMILY = 'Segoe UI Variable Text'
FONT_FAMILY_DISPLAY = 'Segoe UI Variable Display'
FONT_FALLBACK = 'Segoe UI'
# (pixel size, weight) per Windows 11 type ramp role.
TYPE_CAPTION = (12, 400)
TYPE_BODY = (14, 400)
TYPE_BODY_STRONG = (14, 600)
TYPE_SUBTITLE = (20, 600)
TYPE_TITLE = (28, 600)

# --- Icon grid -----------------------------------------------------------------

ICON_SIZES = (16, 20, 24)  # px; 24 in the player bar, 20 in menus, 16 inline
ICON_TOUCH_TARGET = 40  # px, minimum hit area around a 24 px glyph
LOGO_MIN_ICON_PX = 16
LOGO_MIN_LOCKUP_PX = 20  # lockup height on screen
LOGO_CLEAR_SPACE = 0.25  # of the icon's height, on every side

# --- Contrast pairs ------------------------------------------------------------

# (foreground name, background name, target) measured in design-code.md.
# Targets: 4.5 body text, 3.0 large text / UI glyphs and control boundaries,
# 0 = exempt, listed for information (disabled, or never a boundary: SEEK_TRACK above).
CONTRAST_PAIRS = (
    ('TEXT_PRIMARY', 'SURFACE_VIDEO', 4.5),
    ('TEXT_PRIMARY', 'SURFACE_BASE', 4.5),
    ('TEXT_PRIMARY', 'SURFACE_RAISED', 4.5),
    ('TEXT_PRIMARY', 'SURFACE_OVERLAY', 4.5),
    ('TEXT_PRIMARY', 'SELECTION', 4.5),
    ('TEXT_SECONDARY', 'SURFACE_BASE', 4.5),
    ('TEXT_SECONDARY', 'SURFACE_RAISED', 4.5),
    ('TEXT_SECONDARY', 'SURFACE_OVERLAY', 4.5),
    ('TEXT_SECONDARY', 'SELECTION', 4.5),
    ('TEXT_DISABLED', 'SURFACE_RAISED', 0),
    ('TEXT_ON_ACCENT', 'ACCENT', 4.5),
    ('TEXT_ON_ACCENT', 'ACCENT_HOVER', 4.5),
    ('TEXT_ON_ACCENT', 'ACCENT_PRESSED', 4.5),
    ('ACCENT_TEXT', 'SURFACE_BASE', 4.5),
    ('ACCENT_TEXT', 'SURFACE_RAISED', 4.5),
    ('ACCENT_TEXT', 'SURFACE_OVERLAY', 4.5),
    ('ACCENT', 'SURFACE_RAISED', 3.0),
    ('ACCENT', 'SURFACE_VIDEO', 3.0),
    ('SEEK_PLAYED_START', 'SURFACE_VIDEO', 3.0),
    ('SEEK_TRACK', 'SURFACE_VIDEO', 3.0),
    ('SEEK_PLAYED_END', 'SEEK_TRACK', 3.0),
    ('SEEK_HANDLE', 'SEEK_TRACK', 3.0),
    ('SEEK_PLAYED_START', 'SEEK_TRACK', 0),
    ('SWITCH_TRACK_OFF', 'SURFACE_RAISED', 3.0),
    ('SWITCH_TRACK_OFF', 'SURFACE_BASE', 3.0),
    ('SWITCH_KNOB_OFF', 'SWITCH_TRACK_OFF', 3.0),
    ('BORDER_CONTROL', 'SURFACE_BASE', 3.0),
    ('BORDER_CONTROL', 'SURFACE_RAISED', 3.0),
    ('FOCUS_RING', 'SURFACE_BASE', 3.0),
    ('FOCUS_RING', 'SURFACE_RAISED', 3.0),
    ('FOCUS_RING', 'SURFACE_OVERLAY', 3.0),
    ('ERROR', 'SURFACE_RAISED', 4.5),
    ('ERROR', 'ERROR_SURFACE', 4.5),
    ('TEXT_PRIMARY', 'ERROR_SURFACE', 4.5),
    ('WARNING', 'SURFACE_RAISED', 4.5),
    ('WARNING', 'SURFACE_BASE', 4.5),
    ('WARNING', 'WARNING_SURFACE', 4.5),
    ('INFO', 'SURFACE_RAISED', 4.5),
    ('INFO', 'INFO_SURFACE', 4.5),
    ('SUCCESS', 'SURFACE_RAISED', 4.5),
    ('SUCCESS', 'SUCCESS_SURFACE', 4.5),
    ('LOOP_MARKER', 'SURFACE_VIDEO', 3.0),
    ('TEXT_PRIMARY', 'CONSOLE_LIGHTEST', 4.5),
    ('TEXT_SECONDARY', 'CONSOLE_LIGHTEST', 4.5),
    ('ACCENT', 'CONSOLE_LIGHTEST', 3.0),
    ('SEEK_TRACK', 'CONSOLE_LIGHTEST', 3.0),
    ('SEEK_HANDLE', 'CONSOLE_LIGHTEST', 3.0),
    ('VOLUME_TRACK', 'CONSOLE_LIGHTEST', 3.0),
    ('VOLUME_TRACK', 'SURFACE_BASE', 3.0),
    ('TEXT_PRIMARY', 'VOLUME_TRACK', 3.0),
    # the preparation screen's progress bar (prepare_screen): its groove on the page, the fill on it
    ('SEEK_TRACK', 'SURFACE_BASE', 3.0),
    ('ACCENT', 'SEEK_TRACK', 3.0),
)


def relative_luminance(hex_colour):
    """WCAG 2.x relative luminance of an sRGB '#rrggbb' colour."""
    value = hex_colour.lstrip('#')
    channels = []
    for i in (0, 2, 4):
        c = int(value[i:i + 2], 16) / 255
        channels.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    r, g, b = channels
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(foreground, background):
    """WCAG 2.x contrast ratio between two '#rrggbb' colours (1.0 to 21.0)."""
    a, b = relative_luminance(foreground), relative_luminance(background)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def contrast_table():
    """[(fg name, fg hex, bg name, bg hex, ratio rounded to 2 dp, target)]."""
    tokens = globals()
    return [(fg, tokens[fg], bg, tokens[bg], round(contrast_ratio(tokens[fg], tokens[bg]), 2), target)
            for fg, bg, target in CONTRAST_PAIRS]
