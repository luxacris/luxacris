# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""SDR video on an HDR output: As SDR, Brighter SDR or Expand to HDR.

The values live in display_output.DisplaySetup (sdr_mode, sdr_white, sdr_peak,
sdr_wide) and reach mpv through display_properties() with the rest of the
display output, live (hdr-reference-white, inverse-tone-mapping, target-peak,
gamut-mapping-mode; measured, docs/local-player-design.md
11.13). The settings pages (HDR output ▸ SDR
video ▸ White level / Expansion peak) are display_menu's, in both players. What runs is decided by
display_output.sdr_plan; what mpv then does is read back by
DisplayIntegration.sdr_line (the status note, the I overlay).
"""
from .display_output import INVERSE_CURVES, SDR_MODES, SDR_PEAKS, SDR_WHITES, TONE_CURVES, expand_reason
from .local_tone import not_used

NOTE = ('How SDR video looks while the output is HDR. The player converts it itself: BT.709 colours stay '
        'BT.709 inside BT.2020 (unless Wider colours is on) and the BT.1886 (gamma 2.4) curve is kept; '
        'only the white level and, with Expand to HDR, the highlights change. HDR video is not affected.')
SDR_OUTPUT_NOTE = ('The output is SDR now, so SDR video is shown as it is and this setting has no effect. '
                   "It applies when the output is HDR (Windows 'Use HDR' on, or an HDR output format).")
UNKNOWN_NOTE = "The display's HDR state is not known yet; this applies once the output is HDR."
MODE_TIPS = {
    'as-sdr': "Exactly the SDR picture, at the white level Windows uses for SDR content.",
    'brighter': 'The same picture with a brighter white (everything scales with it). No highlights are added.',
    'expand': ('Inverse tone mapping: the brightest parts of the picture are stretched toward the peak, '
               'midtones and shadows stay close to SDR. An effect, not the original picture.'),
}
WIDE_TIP = ('Stretches saturated BT.709 colours toward the wider colours of the display (libplacebo '
            'perceptual gamut mapping). Skin and other soft colours stay put; pure red moves most of the way to '
            "the display's own red. An effect, not the original picture.")
INVERSE_NAMES = ', '.join(TONE_CURVES[key] for key in INVERSE_CURVES)


def _nits(value):
    return f'{value:.0f} nits'


def expand_peak(setup, display=None, target=None):
    """The peak Expand to HDR stretches to: its own choice, else the output's
    (a manual Peak brightness, mpv's video-target-params, the display's)."""
    if setup.sdr_peak:
        return setup.sdr_peak
    if setup.peak:
        return setup.peak
    target = target or {}
    if target.get('gamma') == 'pq' and isinstance(target.get('max-luma'), (int, float)) and target['max-luma'] > 0:
        return target['max-luma']
    return display.calibrated_max_nits if display is not None else None


def row_value(plan, setup, display=None, target=None):
    """The SDR video row of the HDR output page: 'As SDR · 160 nits',
    'Brighter · 300 nits', 'Expand · to 1000 nits', 'Not used · SDR output'."""
    if plan.reason == 'SDR output':
        return not_used('SDR output')
    if plan.mode == 'brighter':
        return f'Brighter · {_nits(setup.sdr_white)}' + (' · wide' if plan.wide else '')
    if plan.mode == 'expand':
        # The curve decides, whatever is playing (sdr_plan's reason is 'HDR video'
        # during HDR video and would hide it).
        if expand_reason(setup):
            curve = TONE_CURVES.get(setup.tone_curve, setup.tone_curve)
            return f'Expand · not with {curve}'
        peak = expand_peak(setup, display, target)
        text = f'Expand · to {_nits(peak)}' if peak else 'Expand to HDR'
        return text + ' · wide' if plan.wide else text
    text = f'As SDR · {_nits(plan.windows_white)}' if plan.windows_white else 'As SDR'
    return text + ' · wide' if plan.wide else text


def change_text(plan, setup):
    """The message on a change: 'Brighter SDR · white 300 nits', with why it
    does nothing now when it does not."""
    name = SDR_MODES.get(plan.mode, 'As SDR')
    if plan.mode == 'brighter':
        text = f'{name} · white {_nits(setup.sdr_white)}'
    elif plan.mode == 'expand':
        text = f'{name} · peak {_nits(setup.sdr_peak)}' if setup.sdr_peak else f'{name} · output peak'
    else:
        text = f'{name} · white {_nits(plan.windows_white)} (Windows)' if plan.windows_white else name
    if setup.sdr_wide:
        text += ' · wider colours'
    if plan.reason == 'SDR output':
        return text + ' · not used: the output is SDR'
    if plan.mode == 'expand' and expand_reason(setup):
        return text + ' · not possible: ' + expand_reason(setup)
    if plan.reason == 'HDR video':
        return text + ' · applies to SDR video'
    return text
