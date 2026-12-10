# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The HDR output pages as data: one definition for both players' gear menus and the browser's
in-page menu (docs/local-player-design.md, sections 8 and 11.13).

``display_rows(p, page)`` returns the rows of an HDR output page below its back row; the Qt
gear menus render them (``player_ui.SettingsMenu.fill_display``) and the browser bridge sends
them in the status key ``menu`` (``display_menu``). The values say what is in effect now
(design 10 R1/R2): what Auto resolved to, or why a setting does nothing ("Not used · …").
``p`` is a ``PlayerWindow``: its ``display`` (DisplayIntegration), ``display_setup()``,
``display_info()``, ``display_status()`` and ``display_modes()``; the HDR output page ends in the
rows of its ``features`` (``Feature.display_rows``: the Windows HDR switch, local_hdr).

Each row is a dict with 'kind':
- 'status': the page's live status line (text);
- 'note': explanatory text (text, tone: None, 'muted', 'info' or 'warning');
- 'section': a heading (text);
- 'link': opens `page` (title, value, glyph, tip);
- 'choice': a radio row (title, value, checked, change, next, glyph, enabled, tip);
- 'toggle': a switch (title, value, checked, change, next, tip; a window's own switch also glyph, and enabled
  False where it cannot act);
- 'slider': a short list of steps as one inline slider (title, value, glyph, tip, steps: lowest first, each
  label, title, checked, enabled, tip, change; repick: the step in effect is sent too; a pick stays on the
  page: step_slider).
`change` is a set_display_setup() dict (browser_protocol.DISPLAY allowlists every key and
value), None for a row that only shows a value; `next` is the page shown after the change, and
the row keeps the focus when that is its own page.
"""
from dataclasses import replace

from .picture_status import switch_value
from .display_output import (CONTRAST_RECOVERY, DEFAULT_SUB_WHITE, INVERSE_CURVES, RANGES, ROOMS, SDR_MODES, SDR_PEAKS,
                             SDR_WHITES, SUB_WHITES, TONE_CURVES, TONE_MAPPERS, hdr_output, sub_white)
from .local_sdr import (INVERSE_NAMES, MODE_TIPS, NOTE as SDR_NOTE, SDR_OUTPUT_NOTE, UNKNOWN_NOTE, WIDE_TIP,
                        expand_peak, row_value as sdr_row_value)
from .local_tone import (CURVE_NOTES, PEAK_DETECT_TIPS, auto_name, contrast_label, curve_in_use, curve_value,
                         hdr10plus_missing, not_used, peak_detect_value, rpu_applied, tone_unused)

TONE_SHORT = {'player': 'Player', 'display': 'Display', 'display-dynamic': 'Display · dynamic'}
RANGE_SHORT = {'auto': 'Auto', 'limited': 'Limited', 'full': 'Full'}
PEAK_PRESETS = (400, 600, 800, 1000, 1500, 2000, 4000)
LEVELS = {'limited': 'Limited', 'full': 'Full'}       # video-params / video-target-params colorlevels
HDR_GAMMAS = ('pq', 'hlg', 'scrgb', 'linear')         # an HDR output transfer
DISPLAY_TITLES = {'display': 'HDR output', 'display_mode': 'Output format', 'tone': 'Tone mapping by',
                  'tone_curve': 'Tone curve', 'sdr_hdr': 'SDR video', 'input_range': 'Input range',
                  'output_range': 'Output range', 'dolby_vision': 'Dolby Vision'}
# Sub-page -> the page Back returns to ('display' itself returns to the main page).
DISPLAY_PARENTS = {'display_mode': 'display', 'tone': 'display', 'tone_curve': 'display', 'sdr_hdr': 'display',
                   'input_range': 'display', 'output_range': 'display', 'dolby_vision': 'display'}
DISPLAY_PAGES = tuple(DISPLAY_TITLES)
SDR_PAGES = ('sdr_hdr',)
CONTRAST_TIP = ('Brings back fine detail that tone mapping flattens in bright areas. Higher values look sharper '
                'but can show noise.')
# The switches for options of the player's own mpv build (display_output.BUILD_OPTIONS), on by default.
AHEAD_TIP = ("Measures each scene of an HDR10 video a few seconds before it shows, so the tone curve fits the whole "
             "scene from its first frame. Uses a second hardware decode and about half a GB of video memory at 4K.")
# Why mpv's measuring ahead is off (hdr-scene-ahead-state "off: <why>"), as the row says it; another reason
# (a failure) shows as mpv gives it, after "could not run: "
AHEAD_OFF = {
    '--vo is not gpu-next': 'not with this video renderer',
    '--hdr-compute-peak=no': 'needs Dynamic peak detection',
    'playing backward': 'not while playing backward',
    'the video comes from --lavfi-complex': "not with this video's filter graph",
    'the video is not a file on a local disk': 'files on this PC only',
    'the video is streamed': 'not for a stream',
    'the video is a timeline (ordered chapters, EDL)': 'not for a video made of parts (ordered chapters, EDL)',
    'no Direct3D 11 in this build': 'not in this mpv',
    'the video is not PQ (HDR10)': 'HDR10 (PQ) video only',
    'the video carries Dolby Vision metadata of its own': 'the video has Dolby Vision metadata',
    'the video carries HDR10+ metadata of its own': 'the video has HDR10+ metadata',
    'no Direct3D 11 device for decoding ahead': 'no hardware decoder for this video',
    'no Direct3D 11 decoder for the video': 'no hardware decoder for this video',
    'no Direct3D 11 video decoder': 'no hardware decoder for this video',
    'no Direct3D 11 video decoder for this video': 'no hardware decoder for this video',
    'the decoded frames cannot be measured (not 4:2:0, 8 or 10 bits)': '4:2:0 video at 8 or 10 bits only',
    'decoding ahead cannot keep up with playback': 'decoding ahead could not keep up',
    'the frame times do not match the measured ones': "the frames' times did not match",
}
DV_EXTRAS = (   # (title, DisplaySetup field, the mpv option that says whether this mpv has it, tip)
    ('Scene offsets', 'dv_offsets', 'hdr-offsets',
     "The metadata's corrections to each scene's peak and average (level 3)."),
    ('Trims for this display', 'dv_trims', 'hdr-trims',
     "The grade's own adjustments for displays near this one's peak (levels 2 and 8), blended for it."),
    ('Scene black, gamut and light levels', 'dv_levels', 'hdr-scene-black',
     "Each scene's black level, the mastering display's gamut and the title's light levels (levels 1, 9 and 6)."),
)
NOT_IN_BUILD = 'Not in this mpv'
DISPLAY_MAPS = 'the display tone-maps'      # the switches' values while the player passes HDR on untouched
MAIN_ROW = 'HDR output'
ROOM_TIP = ('HDR video is made for a dark room. For a brighter room its dark and middle tones are raised; '
            'the brightest stay as they are. For HDR video on a full-range HDR10 output.')
ROOM_TIPS = {'dark': 'The room HDR video is made for: the picture as it is',
             'dim': 'A lit room in the evening', 'bright': 'A room by day'}
MAIN_GLYPH = 'hdr'
# Glyphs of the rows (MDI names): the browser ships them as icons/<name>.png. 'monitor-shimmer' is the Windows HDR
# switch's (local_hdr).
GLYPHS = ('hdr', 'tune-variant', 'chart-bell-curve-cumulative', 'brightness-6', 'television', 'import', 'export',
          'movie-open-outline', 'contrast-circle', 'palette', 'brightness-5', 'brightness-7', 'monitor-shimmer')


def ranges_parent(p):
    """The page the Input and Output range pages belong to: 'display' (HDR output), or
    'video' in the Local Player, which has them on its Video page (PlayerWindow.RANGES_PARENT)."""
    return getattr(p, 'RANGES_PARENT', 'display')


def _nits(value):
    return f'{value:.0f} nits'


def auto_detail(value):
    """What an 'Auto · X' row value resolved to (X), for the Auto row of its page;
    a 'Not used · …' value as it is."""
    if value.startswith('Not used · '):
        return value
    return value[len('Auto · '):] if value.startswith('Auto · ') else ''


# -- what Auto and the defaults resolve to (design 10 R1/R2), from mpv and Windows
def video_params(p):
    """video-params of the open video ({} without one): the stream as decoded."""
    return (getattr(p, 'video_params', None) or {}) if p.loaded else {}


def target(p):
    """video-target-params: what mpv renders for ({} until it has)."""
    display = getattr(p, 'display', None)
    return (display.target or {}) if p.loaded and display is not None else {}


def waiting(p):
    """'Auto · …' while a video is open but mpv has not reported yet, else 'Auto'."""
    return 'Auto · …' if p.loaded and p.selected_video() else 'Auto'


def output_hdr(p):
    """True/False: the output is HDR (mpv's target, else what Auto follows); None unknown."""
    now = target(p)
    if now.get('gamma'):
        return now['gamma'] in HDR_GAMMAS
    return hdr_output(p.display_setup(), p.display_info())


def mode_auto_value(p):
    """The Auto row of the Output format page: the output Auto gives now
    ('HDR10', 'SDR · tone-mapped'), else what Windows runs ('HDR'/'SDR')."""
    if p.display_setup().mode == 'auto':
        return auto_detail(p.display_status()[0])
    info = p.display_info()
    hdr = info.hdr_enabled if info is not None else None
    return '' if hdr is None else 'HDR' if hdr else 'SDR'


def tone_mapper_value(p):
    """Who tone-maps: for SDR output the player always does ('Player · SDR output')."""
    setup = p.display_setup()
    if setup.tone_mapper != 'player' and output_hdr(p) is False:
        return 'Player · SDR output'
    return TONE_SHORT.get(setup.tone_mapper, '')


def sdr_value(p):
    """The SDR video row (local_sdr): 'As SDR · 160 nits', 'Not used · SDR output'."""
    return sdr_row_value(p.display.sdr_plan(), p.display_setup(), p.display_info(), target(p))


def room_value(p):
    """The Room row's value (DisplayIntegration.room_value): 'Dark', 'Bright', 'Bright · HDR video only'."""
    return p.display.room_value()


def tone_source(p):
    """What the open video's tone mapping follows (DisplayIntegration.tone_source), None without a video."""
    display = getattr(p, 'display', None)
    return display.tone_source() if p.loaded and display is not None else None


def tone_curve_value(p):
    return curve_value(p.display_setup(), p.display_info(), video_params(p), tone_source(p))


def peak_value(p, auto=False):
    """'Auto · 1000 nits': the peak mpv renders HDR for (video-target-params),
    else Windows' (calibrated or reported); a peak does nothing for SDR output.
    `auto`: what Auto would use while a manual peak is set (the Auto row)."""
    setup, info = p.display_setup(), p.display_info()
    hdr = output_hdr(p)
    if hdr is False:
        return not_used('SDR output')
    if setup.peak and not auto:
        return f'{setup.peak} nits'
    if curve_in_use(replace(setup, peak=None), info) is False:
        return not_used('display tone-maps')    # the source's peak goes to the display
    now = target(p) if not setup.peak else {}   # a manual peak is the target's
    nits = now.get('max-luma') if now.get('gamma') else info.calibrated_max_nits if info else None
    if isinstance(nits, (int, float)) and nits > 0:
        return f'Auto · {nits:.0f} nits'
    return 'Auto' if setup.peak else waiting(p)


def input_range_value(p):
    """'Auto · Limited' from the stream (video-params colorlevels); an override
    that differs from the file says so: 'Full · file Limited'."""
    setup = p.display_setup()
    stream = LEVELS.get(video_params(p).get('colorlevels'))
    if setup.input_range not in LEVELS:
        return f'Auto · {stream}' if stream else waiting(p)
    name = RANGE_SHORT[setup.input_range]
    return f'{name} · file {stream}' if stream and stream != name else name


def output_range_value(p):
    """'Auto · Full': the range mpv outputs (video-target-params colorlevels,
    verified to follow video-output-levels in mpv 0.41)."""
    setup = p.display_setup()
    if setup.output_range in LEVELS:
        return RANGE_SHORT[setup.output_range]
    levels = LEVELS.get(target(p).get('colorlevels'))
    return f'Auto · {levels}' if levels else waiting(p)


def dolby_vision_value(p):
    """Metadata / Base layer, and whether this video has Dolby Vision (R2)."""
    setup = p.display_setup()
    name = 'Metadata' if setup.dolby_vision else 'Base layer'
    if not p.loaded or not p.selected_video():
        return name
    profile = p.display.dolby_vision_profile()
    if profile is None:
        return 'Not used · none in video'
    if p.display.rpu() == 'missing':
        # A Dolby Vision track whose frames carry no RPU: it plays as its base layer.
        return f'Not used · {p.display.rpu_reason()} (profile {profile})'
    if profile == 5 and not setup.dolby_vision:
        return 'Metadata · profile 5'     # no base layer: the RPU is always applied
    return f'{name} · profile {profile}'


def build_options(p):
    """The options of the player's own build that this mpv has (DisplayIntegration.options)."""
    return getattr(getattr(p, 'display', None), 'options', None) or frozenset()


def scene_ahead_value(p):
    """Measure scenes ahead (design 10 R2): what mpv says of it for this video (hdr-scene-ahead-state)."""
    setup = p.display_setup()
    if 'hdr-scene-ahead' not in build_options(p):
        return NOT_IN_BUILD
    if not setup.scene_ahead:
        return ''
    if curve_in_use(setup, p.display_info()) is False:
        return 'On · ' + DISPLAY_MAPS
    if not setup.tone_peak_detect:
        return 'On · needs Dynamic peak detection'
    state = getattr(p.display, 'ahead_state', None) if p.loaded else None
    if not state:
        return 'On'
    if state.startswith('off: '):
        why = state.removeprefix('off: ')
        return 'On · ' + AHEAD_OFF.get(why, 'could not run: ' + why)
    return {'in use': 'On · in use', 'waiting for a cut': 'On · from the next scene',
            'starting': 'On · starting'}.get(state, 'On · ' + state)


def dv_extra_value(p, field, option):
    """A Dolby Vision metadata switch's value (design 10 R2): whether this video's metadata is applied."""
    if option not in build_options(p):
        return NOT_IN_BUILD
    setup = p.display_setup()
    if not getattr(setup, field):
        return ''
    if curve_in_use(setup, p.display_info()) is False:
        return 'On · ' + DISPLAY_MAPS
    if not p.loaded or not p.selected_video():
        return 'On'
    if p.display.dolby_vision_profile() is None:
        return 'On · none in video'
    return 'On' if rpu_applied(p) else 'On · metadata not applied'


def peak_detect(p):
    return peak_detect_value(p.display_setup(), p.display_info(), video_params(p), p.loaded, rpu_applied(p))


def contrast_value(p):
    setup = p.display_setup()
    unused = tone_unused(setup, p.display_info(), video_params(p)) if setup.tone_contrast else ''
    return not_used(unused) if unused else contrast_label(setup.tone_contrast)


def build_notice(p):
    """The Warning for an mpv whose libplacebo lacks a patch of the player's own build
    (display_integration.read_build_marks), or ''."""
    return getattr(getattr(p, 'display', None), 'build_notice', '') or ''


def status_text(p, page):
    """The live status line of an HDR output page (None for a page without one)."""
    if page in SDR_PAGES:
        line = p.display.sdr_line()
        if line:
            return 'Now: ' + line
        plan = p.display.sdr_plan()
        if plan.reason == 'SDR output':
            return 'Now: SDR output · SDR video is shown as it is'
        if plan.reason == 'HDR video':
            return 'Now: HDR video · this applies to SDR video'
        return 'Now: No SDR video playing'
    if page in DISPLAY_PAGES:
        return p.display_status()[1]
    return None


def live_values(p):
    """Everything the HDR output pages show that mpv or Windows can change by itself."""
    return (p.display_status(), mode_auto_value(p), tone_mapper_value(p), tone_curve_value(p), tone_source(p),
            peak_value(p), input_range_value(p), output_range_value(p), dolby_vision_value(p), peak_detect(p),
            contrast_value(p), sdr_value(p), p.display.sdr_line(), build_notice(p), room_value(p))


def main_row(p):
    """The main page's HDR output row as (name, value, glyph, page)."""
    return MAIN_ROW, p.display_status()[0], MAIN_GLYPH, 'display'


# -- Subtitles ▸ Brightness in HDR (both players' Subtitles pages and the browser's in-page menu)
SUB_WHITE_TITLE = 'Brightness in HDR'
SUB_WHITE_TIP = ('How bright the white of text subtitles is in HDR video on an HDR output. 203 nits is the reference '
                 "white of HDR video; Windows uses the SDR content brightness from Windows' HDR settings. In SDR video "
                 "subtitles follow the video's own white. Image subtitles (PGS on a disc) keep the brightness they "
                 'were made with.')


def sub_white_value(p):
    """The subtitles' white on an HDR output (sub-hdr-peak as mpv reads it back):
    '203 nits', 'Windows · 160 nits'; 'Not used · SDR output'; over SDR video
    they follow the video's white: 'Not used · SDR video'."""
    setup, info = p.display_setup(), p.display_info()
    if output_hdr(p) is False:
        return not_used('SDR output')
    display = p.display
    if p.loaded and display.source() == 'sdr':
        return not_used('SDR video')
    # mpv names 203 'sdr', and 'auto' takes hdr-reference-white: the Windows white.
    back = display.readback.get('sub-hdr-peak')
    back = DEFAULT_SUB_WHITE if back == 'sdr' else back
    if back == 'auto':
        return 'Windows'
    nits = back if isinstance(back, (int, float)) and not isinstance(back, bool) else sub_white(setup, info)
    if not setup.sub_white:
        return f'Windows · {nits:g} nits' if nits else 'Windows'
    return f'{nits:g} nits' if nits else f'{setup.sub_white} nits'


def sub_white_slider(p):
    """Brightness in HDR as a row of kind 'slider' (step_slider): how bright text subtitles are on an HDR output
    (display_output.sub_white), from the Windows SDR white up; each step's change is the display setting's."""
    setup, info = p.display_setup(), p.display_info()
    windows = info.sdr_white_nits if info is not None else None
    windows = f'{windows:.0f} nits' if isinstance(windows, (int, float)) and windows > 0 else ''
    kept = setup.sub_white if setup.sub_white and setup.sub_white not in SUB_WHITES else None
    steps = [{'label': 'Windows', 'title': 'Windows SDR white', 'checked': not setup.sub_white, 'enabled': True,
              'tip': windows, 'change': {'sub_white': 0}}]
    steps += [{'label': str(nits), 'title': f'{nits} nits', 'checked': setup.sub_white == nits, 'enabled': True,
               'tip': 'Default' if nits == DEFAULT_SUB_WHITE else 'Custom' if nits == kept else '',
               'change': {'sub_white': nits}}
              for nits in sorted({*SUB_WHITES, *((kept,) if kept else ())})]
    return {'kind': 'slider', 'title': SUB_WHITE_TITLE, 'value': sub_white_value(p), 'glyph': 'brightness-5',
            'tip': SUB_WHITE_TIP, 'steps': steps}


# -- the pages
def display_rows(p, page):
    """The rows of HDR output page `page` below its back row (module docstring)."""
    setup, info = p.display_setup(), p.display_info()
    rows = []

    def status():
        rows.append({'kind': 'status', 'text': status_text(p, page)})

    def note(text, tone=None):
        rows.append({'kind': 'note', 'text': text, 'tone': tone})

    def section(text):
        rows.append({'kind': 'section', 'text': text})

    def link(title, value, glyph, to, tip=''):
        rows.append({'kind': 'link', 'title': title, 'value': value, 'glyph': glyph, 'page': to, 'tip': tip})

    def choice(title, value='', checked=False, change=None, next=None, glyph=None, tip='', reason=None):
        # `reason`: why it cannot be taken now (picture_status.Reason): greyed, saying it (design 10 R6)
        rows.append({'kind': 'choice', 'title': title, 'value': value, 'checked': bool(checked), 'change': change,
                     'next': next or page, 'glyph': glyph, 'enabled': True, 'tip': tip,
                     **(reason.row() if reason else {})})

    def toggle(title, value, checked, change, tip=''):
        rows.append({'kind': 'toggle', 'title': title, 'value': switch_value(checked, value), 'checked': bool(checked),
                     'change': change, 'next': page, 'tip': tip})

    def slider(title, value, glyph, steps, tip='', repick=False):
        rows.append({'kind': 'slider', 'title': title, 'value': value, 'glyph': glyph, 'tip': tip, 'steps': steps,
                     **({'repick': True} if repick else {})})

    def step(label, title, checked, change, tip=''):
        return {'label': label, 'title': title, 'checked': bool(checked), 'enabled': True, 'tip': tip,
                'change': change}

    def levels(values, kept):
        """The offered levels with a kept one that is not among them (Custom), in order."""
        return sorted(set(values) | ({kept} if kept else set()))

    if page == 'display':
        status()
        if build_notice(p):     # a fidelity difference, not an option: said where HDR is set up
            note(build_notice(p), 'warning')
        link('Output format', p.display_status()[0], 'hdr', 'display_mode')
        link('Tone mapping by', tone_mapper_value(p), 'tune-variant', 'tone',
             'Your choice applies to HDR output; for SDR output the player always tone-maps.'
             if setup.tone_mapper != 'player' else '')
        # Only matters while the player tone-maps (the row says when it does not).
        link('Tone curve', tone_curve_value(p), 'chart-bell-curve-cumulative', 'tone_curve')
        source = 'its HDR calibration profile' if info is not None and info.calibrated else 'reported by Windows'
        slider('Peak brightness', peak_value(p), 'brightness-6',
               [step('Auto', 'Auto', not setup.peak, {'peak': None}, auto_detail(peak_value(p, auto=True)))]
               + [step(str(nits), _nits(nits), setup.peak == nits, {'peak': nits},
                       '' if nits in PEAK_PRESETS else 'Custom') for nits in levels(PEAK_PRESETS, setup.peak)],
               f"Brightest highlight for HDR output. Auto uses the display's peak ({source}).")
        slider('Room', room_value(p), 'brightness-7',
               [step(name, name, setup.room == key or key == 'dark' and setup.room not in ROOMS, {'room': key},
                     ROOM_TIPS[key]) for key, name in ROOMS.items()], ROOM_TIP)
        link('SDR video', sdr_value(p), 'television', 'sdr_hdr')
        if ranges_parent(p) == 'display':      # else on the player's Video page
            link('Input range', input_range_value(p), 'import', 'input_range')
            link('Output range', output_range_value(p), 'export', 'output_range')
        link('Dolby Vision', dolby_vision_value(p), 'movie-open-outline', 'dolby_vision')
        for feature in getattr(p, 'features', ()):     # the window's own rows last: Windows HDR (local_hdr)
            rows += feature.display_rows()
    elif page == 'display_mode':
        status()
        for key, name, enabled, why in p.display_modes():
            value = ''
            if key == 'auto':
                value = mode_auto_value(p)
            elif key in ('hdr10', 'hdr-p3') and why:
                value = 'Windows SDR' if info is not None and info.hdr_enabled is False else 'Not reported'
            # A pick stays on this page: the status line says what it gave. A mode that cannot be picked says why.
            choice(name, value, setup.mode == key, {'mode': key} if enabled else None, tip=why,
                   reason=None if enabled else why)
    elif page == 'tone':
        note('Used for HDR output. Player: fits highlights to your display with the Tone '
             "curve you pick, per scene from the file's Dolby Vision or HDR10+ metadata, else "
             'from the measured peak (the I overlay says which). Display: the TV tone-maps, from the HDR10 '
             'static metadata or, with Display (per-scene metadata), from the per-scene metadata.')
        for key, name in TONE_MAPPERS.items():
            choice(name, checked=setup.tone_mapper == key, change={'tone_mapper': key}, next='display')
    elif page == 'tone_curve':
        used = curve_in_use(setup, info)
        text = ('Used whenever the player tone-maps HDR: SDR output, or HDR output with '
                '"Tone mapping by: Player".')
        if used is False:
            text += ' Now your display tone-maps, so this has no effect.'
        note(text, 'info' if used is False else None)
        if build_notice(p):
            note(build_notice(p), 'warning')
        for key, name in TONE_CURVES.items():
            # Auto always names its pick (design 10 R1); a chosen curve shows its note.
            value = (auto_name(tone_source(p)) if key == 'auto' else
                     CURVE_NOTES[key] if key == setup.tone_curve else '')
            if key == setup.tone_curve and hdr10plus_missing(setup, video_params(p)):
                value = 'No HDR10+ in this file'    # never implies a curve that cannot apply
            choice(name, value, setup.tone_curve == key, {'tone_curve': key}, tip=CURVE_NOTES[key])
        section('Fitting')
        detect = peak_detect(p)
        toggle('Dynamic peak detection', detect, setup.tone_peak_detect,
               {'tone_peak_detect': not setup.tone_peak_detect}, PEAK_DETECT_TIPS.get(detect, ''))
        toggle('Measure scenes ahead', scene_ahead_value(p), setup.scene_ahead,
               {'scene_ahead': not setup.scene_ahead}, AHEAD_TIP)
        slider('Contrast recovery', contrast_value(p), 'contrast-circle',
               [step(name, name, setup.tone_contrast == value, {'tone_contrast': value})
                for value, name in CONTRAST_RECOVERY.items()], CONTRAST_TIP)
    elif page in ('input_range', 'output_range'):
        note("Auto reads the video's own flag; override only for a wrongly tagged file."
             if page == 'input_range' else
             'Auto suits PCs and monitors. Choose Limited only when a TV shows washed-out or '
             'crushed blacks.')
        if page == 'output_range':
            note("Auto shows the range of mpv's RGB output, not the HDMI signal: the graphics "
                 'driver sets that.', 'muted')
        # Auto carries what it reads now: the stream's flag, or the range mpv outputs.
        if page == 'input_range':
            now = LEVELS.get(video_params(p).get('colorlevels'), '')
        else:
            now = LEVELS.get(target(p).get('colorlevels'), '') if setup.output_range == 'auto' else ''
        for value, name in RANGES.items():
            choice(name, now if value == 'auto' else '', getattr(setup, page) == value, {page: value},
                   next=ranges_parent(p))
    elif page == 'dolby_vision':
        note('The player converts Dolby Vision itself (this PC cannot send Dolby Vision to a display). '
             'The metadata (RPU) drives tone mapping; profile 5 always uses it. The enhancement '
             'layer is profile 7 (FEL/MEL) only.')
        toggle('Apply Dolby Vision metadata', '', setup.dolby_vision, {'dolby_vision': not setup.dolby_vision})
        toggle('Enhancement layer', '', setup.enhancement_layer, {'enhancement_layer': not setup.enhancement_layer})
        section('More of the metadata')
        for title, field, option, tip in DV_EXTRAS:
            on = getattr(setup, field)
            toggle(title, dv_extra_value(p, field, option), on, {field: not on}, tip)
    elif page in SDR_PAGES:
        plan, now = p.display.sdr_plan(), target(p)
        if page == 'sdr_hdr':
            status()
            note(SDR_NOTE)
            if plan.reason == 'SDR output':
                note(SDR_OUTPUT_NOTE, 'info')
            elif plan.reason == 'display not known':
                note(UNKNOWN_NOTE, 'info')
            windows = f'{_nits(plan.windows_white)} · Windows' if plan.windows_white else 'Windows white'
            peak = expand_peak(setup, info, now)
            expand = f'to {_nits(peak)}' if peak else ''
            curve = TONE_CURVES.get(setup.tone_curve, setup.tone_curve)
            if setup.tone_curve not in INVERSE_CURVES:
                expand = f'Not with {curve}'
            values = {'as-sdr': windows, 'brighter': _nits(setup.sdr_white), 'expand': expand}
            for key, name in SDR_MODES.items():
                choice(name, values[key], plan.mode == key, {'sdr_mode': key}, tip=MODE_TIPS[key])
            if plan.mode == 'expand' and setup.tone_curve not in INVERSE_CURVES:
                note(f'Expansion is off: the {curve} tone curve cannot run in reverse. '
                     f'Choose {INVERSE_NAMES} under Tone curve.', 'warning')
            section('Levels')
            note('Moving White level picks Brighter SDR; moving Expansion peak picks Expand to HDR.')
            # The levels kept, whichever mode is on; a pick, the level kept too, also picks the mode that uses it.
            windows_note = f' Windows uses {_nits(plan.windows_white)} for SDR content.' if plan.windows_white else ''
            slider('White level', _nits(setup.sdr_white), 'brightness-5',
                   [step(str(nits), _nits(nits), setup.sdr_white == nits, {'sdr_mode': 'brighter', 'sdr_white': nits},
                         'Windows' if nits == plan.windows_white else '' if nits in SDR_WHITES else 'Custom')
                    for nits in levels(SDR_WHITES, setup.sdr_white)],
                   'Used by Brighter SDR, and picking one turns it on: the white level of SDR video. Everything else '
                   'scales with it.' + windows_note + ' (Windows: Settings ▸ Display ▸ HDR ▸ SDR content brightness.)',
                   repick=plan.mode != 'brighter')        # the level kept, picked again, turns Brighter SDR on
            auto = expand_peak(replace(setup, sdr_peak=None), info, now)
            slider('Expansion peak', _nits(setup.sdr_peak) if setup.sdr_peak else
                   (f'Auto · {_nits(peak)}' if peak else 'Auto'), 'brightness-7',
                   [step('Auto', 'Auto', not setup.sdr_peak, {'sdr_mode': 'expand', 'sdr_peak': None},
                         _nits(auto) if auto else '')]
                   + [step(str(nits), _nits(nits), setup.sdr_peak == nits, {'sdr_mode': 'expand', 'sdr_peak': nits},
                           '' if nits in SDR_PEAKS else 'Custom') for nits in levels(SDR_PEAKS, setup.sdr_peak)],
                   'Used by Expand to HDR, and picking one turns it on: the brightest highlight SDR video is '
                   'stretched to. Auto: the peak of the HDR output.', repick=plan.mode != 'expand')
            section('Colours')
            toggle('Wider colours', 'Perceptual' if setup.sdr_wide else 'BT.709', setup.sdr_wide,
                   {'sdr_wide': not setup.sdr_wide}, WIDE_TIP)
    return rows


def display_page(p, page):
    """HDR output page `page` for the browser's in-page menu: {title, parent, action, rows}; 'action'
    is the browser action a row's `change` is sent with. The HDR output page also carries its
    main-page row ('value', 'glyph')."""
    model = {'title': DISPLAY_TITLES[page], 'parent': DISPLAY_PARENTS.get(page, 'main'), 'action': 'display',
             'rows': display_rows(p, page)}
    if page == 'display':
        model.update(value=p.display_status()[0], glyph=MAIN_GLYPH)
    return model
