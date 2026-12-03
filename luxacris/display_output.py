# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""HDR / Dolby Vision display output for mpv (vo=gpu-next, libplacebo).

Pure mapping from the user's Display settings (DisplaySetup) and, optionally,
what Windows reports for the monitor (display_probe.DisplayInfo) to mpv start
arguments, runtime properties and one labelled `format` video filter, plus
human-readable input/output summaries. No Qt, no mpv process.

Behaviour verified against the bundled mpv 0.41 on Windows 11 with both GPU
contexts the player uses, Vulkan (winvk, the default) and Direct3D 11 (d3d11), and
their sources (vo_gpu_next.c, vulkan/context_win.c, d3d11/context.c,
gpu/d3d11_helpers.c, libplacebo vulkan/swapchain.c and d3d11/swapchain.c).
Both contexts read the window's monitor through the same DXGI helpers
(mp_dxgi_output_desc_from_hwnd, the SDR white level), so everything below holds
for either; measured on the HDR desktop (a window on the monitor, on a hidden
Win32 desktop) both report the same target (PQ, BT.2020, the calibrated peak) for HDR10,
Dolby Vision and SDR sources:

- The context reports the monitor's DXGI_OUTPUT_DESC1 as the target:
  colour space (G2084 = Windows "Use HDR" on), MaxLuminance / MinLuminance
  and primaries. Windows fills those from an MHC2 calibration profile when one
  exists (HDR Calibration app), else driver/EDID. In SDR mode mpv zeroes the
  reported peak. `target-peak=auto` / `target-contrast=auto` therefore already
  use calibrated values whenever the desktop is in HDR mode.
- `target-colorspace-hint=auto` enables the hint only when mpv knows the
  display (MonitorFromWindow(MONITOR_DEFAULTTONULL) + DXGI; an off-screen window
  has no monitor, so auto then stays SDR). With the default hint-mode target it
  follows the display: SDR swapchain on an SDR desktop, HDR10 on an HDR desktop
  (chosen by libplacebo: on Vulkan A2B10G10R10 + VK_COLOR_SPACE_HDR10_ST2084_EXT
  from VK_EXT_swapchain_colorspace, on Direct3D 11 R10G10B10A2 + G2084/BT.2020;
  d3d11-output-format/-csp may stay auto). hint-mode source on an SDR desktop would put PQ on the
  SDR swapchain, so source modes are only used when the output is HDR.
  `yes` + `target-trc=pq` forces a PQ swapchain on Direct3D 11 on any
  desktop; on an SDR desktop Windows clips it, hence the warning in
  output_summary(). The AMD Vulkan driver offers HDR colour spaces only to a
  window on an HDR monitor (measured: an off-screen window lists sRGB formats
  only; an SDR desktop is expected to do the same, not measured), so there
  libplacebo keeps an SDR swapchain and the target says SDR; output_summary()
  then reads "HDR requested · display in SDR" as well.
- hint-mode: target = the player tone-maps to the display (per scene from the
  Dolby Vision L1 or HDR10+, else the measured peak or static HDR10:
  picture_status.tone_metadata); source = pass the source's
  static HDR10 metadata; source-dynamic = HDR10 with per-scene values (mpv:
  experimental, "does not send full HDR10+ or Dolby Vision metadata").
- P3 inside BT.2020: target-prim=bt.2020 + target-gamut=display-p3 (P3-D65;
  mpv's dci-p3 has the DCI white point). video-target-params then reports
  bt.2020 primaries plus prim-* sub-keys of P3-D65.
- target-gamut cannot be reset to its empty default at runtime (mpv rejects '')
  and 'auto' means BT.709. The runtime reset value is therefore the display's
  own primaries (exactly what mpv uses by default) or bt.2020 (no limit).
- A metadata-only `format` filter (colorlevels/dolbyvision/enhancement-layer)
  keeps the hardware decoder (hwdec-current unchanged: vulkan, i.e. Vulkan
  Video, on Vulkan, d3d11va on Direct3D 11, or auto-safe's copy-back pick
  for a codec those cannot decode). Its effect
  shows in video-out-params, not video-params. `vf add @label:...` replaces an
  existing filter with that label.
- All properties used here change live with set_property, the tone-mapping
  ones included (tone-mapping, hdr-compute-peak, hdr-peak-percentile, hdr-contrast-recovery). Those
  shape libplacebo's own output pass, after the shader hooks, so changing them
  never changes what artifact removal is compiled for (TONE_PROPERTIES).

Dolby Vision output is not possible on this stack: libplacebo's Vulkan
swapchain sends VK_EXT_hdr_metadata, static HDR10 metadata, and its d3d11
swapchain only DXGI_HDR_METADATA_TYPE_HDR10; Windows has no API to signal Dolby Vision (neither
TV-led tunnelling nor player-led/LLDV) from an app. The player converts DV to
HDR10/SDR itself. Auto keeps player tone mapping for DV rather than
source-dynamic: Microsoft does not guarantee swap-chain metadata reaches the
display (IDXGISwapChain4::SetHDRMetaData remarks) and recommends tone-mapping
to the reported range, which is what player tone mapping with the RPU does.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
import os

from . import mpv_build
from .picture_status import Reason
from .display_probe import SUBSAMPLED_LINKS
from .room import PEAKS as ROOM_PEAKS

__all__ = ['DisplaySetup', 'OUTPUT_MODES', 'TONE_MAPPERS', 'TONE_CURVES', 'AUTO_CURVES', 'mpv_curve',
           'CONTRAST_RECOVERY', 'TONE_PROPERTIES', 'RANGES', 'FILTER_LABEL', 'MPV_DEFAULTS', 'SDR_MODES', 'SDR_WHITES',
           'SDR_PEAKS', 'SDR_PROPERTIES',
           'INVERSE_CURVES', 'SdrPlan', 'sdr_plan', 'sdr_status', 'expand_reason',
           'SUB_WHITES', 'OVERLAY_PROPERTIES', 'ASS_COLOUR_COMPAT', 'ASS_COLOUR_SPACE', 'ass_matrix_named',
           'ICC_MODES', 'ICC_PROPERTIES', 'IccPlan', 'icc_plan', 'same_path', 'sub_white',
           'display_arguments', 'display_properties', 'video_filter', 'filter_commands', 'input_summary',
           'output_summary', 'display_summary', 'output_modes', 'dolby_vision_output_supported',
           'hdr_output', 'hdr_ahead', 'load_display', 'dump_display', 'ROOMS', 'RoomPlan', 'room_plan']

OUTPUT_MODES = {
    'auto': 'Auto (follow the display)',
    'hdr10': 'HDR10 · PQ, BT.2020',
    'hdr-p3': 'HDR · P3 gamut in BT.2020',
    'sdr': 'SDR (tone-mapped BT.709)',
    'dolby-vision': 'Dolby Vision',
}
TONE_MAPPERS = {
    'player': 'Player (to the display peak)',
    'display': 'Display (HDR10 static metadata)',
    'display-dynamic': 'Display (per-scene metadata)',
}
# The tone curve the player uses whenever it tone-maps (SDR output, or HDR
# output tone-mapped by the player). Keys are mpv's --tone-mapping values.
TONE_CURVES = {
    'auto': 'Auto', 'bt.2390': 'BT.2390', 'spline': 'Spline', 'st2094-40': 'ST 2094-40',
    'st2094-10': 'ST 2094-10', 'bt.2446a': 'BT.2446a', 'hable': 'Hable', 'mobius': 'Mobius', 'clip': 'Clip',
}
# The curve Auto uses for the open video's metadata (tone_source), on an HDR and an SDR output alike (picked
# by eye on both, scene by scene); mpv's auto (Spline) for HLG, SDR video and a video not known yet.
AUTO_CURVES = {'dolby-vision': 'st2094-10', 'hdr10plus': 'st2094-40', 'hdr10': 'bt.2390'}
CONTRAST_RECOVERY = {0.0: 'Off', 0.3: '0.3', 0.5: '0.5'}   # hdr-contrast-recovery
# Room (luxacris.room): the room HDR video is watched in. Dark is the room it is made for: nothing runs
ROOMS = {'dark': 'Dark', 'dim': 'Dim', 'bright': 'Bright'}
ROOM_HDR_OTHER = ('hlg', 'scrgb', 'linear')     # an HDR output's transfer that is not PQ (Room: 'PQ output only')
# Applied after the shader hooks: a change never re-targets artifact removal.
TONE_PROPERTIES = ('tone-mapping', 'hdr-compute-peak', 'hdr-peak-percentile', 'hdr-contrast-recovery')
# The measured peak (hdr-peak-percentile; mpv's default is the brightest pixel, 100): the brightest 0.005 % of a
# frame's pixels may clip, so a few bright pixels do not make the curve darken the whole scene
# (libplacebo's high-quality preset; judged on the picture: the same at 1000 nits, sometimes punchier at 600).
PEAK_PERCENTILE = 99.995
RANGES = {'auto': 'Auto', 'limited': 'Limited (16–235)', 'full': 'Full (0–255)'}
# SDR video while the output is HDR (sdr_plan): the player converts it to PQ itself.
SDR_MODES = {'as-sdr': 'As SDR', 'brighter': 'Brighter SDR', 'expand': 'Expand to HDR'}
SDR_WHITES = (160, 203, 250, 300, 400)      # Brighter SDR: white levels offered, nits
SDR_PEAKS = (400, 600, 1000)                # Expand to HDR: peaks offered; None = the HDR output's peak
SDR_WHITE_RANGE = (80, 1000)                # what a stored white may be (mpv takes 10–10000)
DEFAULT_SDR_WHITE = 203                     # ITU-R BT.2408 reference white
# libplacebo runs only these curves inverse (tone_mapping.c map_inverse: spline,
# bt2446a; clip and linear have one too but do not expand). Auto is Spline.
INVERSE_CURVES = ('auto', 'spline', 'bt.2446a')
# Like TONE_PROPERTIES: libplacebo's output pass only, after the shader hooks.
SDR_PROPERTIES = ('hdr-reference-white', 'inverse-tone-mapping', 'gamut-mapping-mode')
# SDR video's colours on an HDR output. libplacebo's default (auto = perceptual)
# stretches saturated BT.709 colours toward the display's wider primaries
# (measured with the player's own target, target-gamut bt.2020: BT.709 red
# moved 85 % of the way to the display's red; skin
# unchanged). 'clip' sends BT.709 exactly as BT.709 in BT.2020 (red, green and blue all within 0.5 % of the prediction); 'relative'
# pulls BT.709 blue, which is slightly outside the panel's reported gamut,
# visibly inward (182 → 161 nits blue at a 203-nit white), so it is not exact.
SDR_EXACT_GAMUT = 'clip'
SDR_WIDE_GAMUT = 'perceptual'
# Text subtitles on an HDR output (sub-hdr-peak, read by mpv for HDR video only): their white
# in nits. 0 = the Windows SDR white (mpv's auto takes hdr-reference-white).
# 203 is the BT.2408 reference white of HDR video. Image subtitles (PGS) are not a white
# level: mpv takes their colours to be in the video's colour space (PQ for HDR10 video), and
# image-subs-hdr-peak is only the peak it tone-maps them from, so they keep mpv's default
# and show as authored (measured).
SUB_WHITES = (100, 150, 203, 250, 300)
DEFAULT_SUB_WHITE = 203
SUB_WHITE_RANGE = (10, 1000)
# Styled subtitles (ASS) over SDR video keep their colours as written, on every output, as over HDR video
# (design 11.13).
# mpv's VSFilter colour compatibility (`basic`, its default) treats an ASS file without a `YCbCr Matrix`
# header as typeset on BT.601 video and, on BT.709 video, moves its colours by the BT.601 -> BT.709
# difference (sd_ass.c mangle_colors), on any output; over HDR video (BT.2020) it does nothing. So that
# case sends `no`: the colours as written, at the BT.709 primaries as over HDR video: over HD video, and over
# SD video too with the player's own mpv (`srgb` on an HDR output); a stock mpv on an HDR output draws them
# over SD video at its SMPTE 170M primaries (measured, design 11.13; over SD video `basic` moves nothing
# either). The cost: signs typeset under VSFilter to match the video drift from it by the 601/709
# difference. A file whose header names a matrix keeps `basic` (what its author asked for).
ASS_COLOUR_COMPAT = 'sub-ass-vsfilter-color-compat'
# The greys of styled subtitles over SDR video on an HDR output (fixed in the player's own mpv
# build). Stock mpv draws native ASS over SDR video in the video's colour space
# (vo_gpu_next.c libass_overlay_color), so its greys follow the video's 2.4 power where text subtitles
# and ASS over HDR video follow the sRGB curve. The player's mpv carries an option for it
# (installer/mpv-patches): `srgb` draws them as over HDR video. Sent only on an HDR output over SDR
# video, and only to an mpv that has the option (DisplayIntegration.ass_srgb, asked at each start):
# an SDR output keeps the video's colour space, where the codes as written reach the screen.
ASS_COLOUR_SPACE = 'sub-ass-color-space'
# Only the overlays: never part of what RCA's programs are compiled for.
OVERLAY_PROPERTIES = ('sub-hdr-peak', ASS_COLOUR_COMPAT, ASS_COLOUR_SPACE)
# Colour profile (ICC) for SDR output. Auto: the Windows SDR display profile (icc-profile-auto),
# only where Windows does not colour-manage itself; a file: icc-profile. HDR output and SDR with
# Windows' automatic colour management (ACM) use Windows' own calibration (MHC2) instead.
ICC_MODES = {'auto': 'Auto', 'off': 'Off', 'file': 'Profile file'}
ICC_PROPERTIES = ('icc-profile', 'icc-profile-auto')
HINT_MODES = {'player': 'target', 'display': 'source', 'display-dynamic': 'source-dynamic'}
FILTER_LABEL = 'luxacris-display'
PEAK_RANGE = (10, 10000)
# Options of the player's own mpv build, each sent only to an mpv that carries the patch adding it (its file name's
# start, mpv_build.carries; another mpv would refuse the option): the switches below set them.
BUILD_OPTIONS = {'hdr-offsets': '0016-', 'hdr-trims': '0016-', 'hdr-scene-black': '0017-',
                 'hdr-source-gamut': '0017-', 'hdr-static-levels': '0017-', 'hdr-scene-ahead': '0018-'}
# The Dolby Vision levels the switch "Scene black, gamut and light levels" turns on together.
DV_LEVELS = ('hdr-scene-black', 'hdr-source-gamut', 'hdr-static-levels')
# mpv's own defaults: display_properties() always sets every one of these keys,
# so switching back to Auto restores exactly this state at runtime.
MPV_DEFAULTS = {
    'target-colorspace-hint': 'auto', 'target-colorspace-hint-mode': 'target',
    'target-trc': 'auto', 'target-prim': 'auto', 'target-gamut': '',
    'target-peak': 'auto', 'target-contrast': 'auto',
    'video-output-levels': 'auto', 'icc-profile-auto': False, 'icc-profile': '',
    'tone-mapping': 'auto', 'hdr-compute-peak': 'auto', 'hdr-peak-percentile': 100.0, 'hdr-contrast-recovery': 0.0,
    'hdr-reference-white': 'auto', 'inverse-tone-mapping': False, 'gamut-mapping-mode': 'auto',
    'sub-hdr-peak': 'auto', ASS_COLOUR_COMPAT: 'basic', ASS_COLOUR_SPACE: 'video',
}
HDR_MODES = ('hdr10', 'hdr-p3')
P3_D65 = (0.680, 0.320, 0.265, 0.690, 0.150, 0.060, 0.3127, 0.3290)
DV_OUTPUT_REASON = Reason("This PC's graphics output cannot send Dolby Vision; the player converts it to "
                          "HDR10 (or SDR) itself, using the Dolby Vision metadata for tone mapping.",
                          'This PC cannot send it')
SDR_DESKTOP_WARNING = ("HDR output requested, but the display is in SDR mode: turn on "
                       "'Use HDR' in Windows display settings")
NO_HDR_WARNING = "HDR output requested, but this display does not support HDR"
PRIMARIES = {'bt.2020': 'BT.2020', 'bt.709': 'BT.709', 'dci-p3': 'DCI-P3', 'display-p3': 'P3-D65',
             'bt.601-525': 'BT.601', 'bt.601-625': 'BT.601', 'bt.470m': 'BT.470M'}
TRANSFERS = {'pq': 'PQ', 'hlg': 'HLG', 'bt.1886': 'BT.1886', 'srgb': 'sRGB', 'linear': 'linear',
             'scrgb': 'scRGB', 'gamma2.2': 'gamma 2.2', 'gamma2.4': 'gamma 2.4'}


@dataclass(frozen=True)
class DisplaySetup:
    mode: str = 'auto'                  # OUTPUT_MODES
    tone_mapper: str = 'player'         # TONE_MAPPERS
    peak: int | None = None             # target peak in nits; None = auto
    input_range: str = 'auto'           # RANGES; overrides the stream's tag
    output_range: str = 'auto'          # RANGES; video-output-levels
    dolby_vision: bool = True           # apply the RPU; False = base layer only
    enhancement_layer: bool = True      # Dolby Vision profile 7 FEL/MEL
    tone_curve: str = 'auto'            # TONE_CURVES; only used when the player tone-maps
    tone_peak_detect: bool = True       # hdr-compute-peak auto (measure each frame) or no
    tone_contrast: float = 0.0          # CONTRAST_RECOVERY; hdr-contrast-recovery
    scene_ahead: bool = True            # hdr-scene-ahead: each HDR10 scene measured ahead (with peak detection)
    dv_offsets: bool = True             # hdr-offsets: the RPU's offsets to the scene levels (L3)
    dv_trims: bool = True               # hdr-trims: the RPU's trims for the output's peak (L2, L8)
    dv_levels: bool = True              # DV_LEVELS: scene black, source gamut, static light levels (L1 min, L9, L6)
    sdr_mode: str = 'as-sdr'            # SDR_MODES: SDR video on an HDR output
    sdr_white: int = DEFAULT_SDR_WHITE  # Brighter SDR's white level, nits
    sdr_peak: int | None = None         # Expand to HDR's peak, nits; None = the HDR output's peak
    sdr_wide: bool = False              # Wider colours: libplacebo's perceptual gamut stretch for SDR video
    sub_white: int = DEFAULT_SUB_WHITE  # text subtitles' white on an HDR output, nits; 0 = the Windows SDR white
    icc_mode: str = 'auto'              # ICC_MODES: the colour profile for SDR output
    icc_file: str = ''                  # the profile file for icc_mode 'file' (kept while another mode is chosen)
    room: str = 'dark'                  # ROOMS: HDR video on an HDR10 output, for the room it is watched in


# --- capabilities --------------------------------------------------------------------------------

def dolby_vision_output_supported(display=None) -> tuple[bool, str]:
    """(supported, reason). Always unsupported: Windows (DXGI, Vulkan) has no
    Dolby Vision output signalling for apps and libplacebo sends only HDR10
    static metadata. Kept as a function so a future path can be detected here."""
    return False, DV_OUTPUT_REASON


def output_modes(display=None) -> list[tuple[str, str, bool, str]]:
    """[(key, label, enabled, note)] for the Output setting. HDR modes stay
    selectable on an SDR desktop (detection can be wrong), with a note."""
    rows = []
    for key, label in OUTPUT_MODES.items():
        enabled, note = True, ''
        if key == 'dolby-vision':
            enabled, note = dolby_vision_output_supported(display)
        elif key in HDR_MODES and display is not None:
            if display.hdr_supported is False:
                note = "This display does not report HDR support"
            elif display.hdr_enabled is False:
                note = ("Turn on 'Use HDR' in Windows display settings for HDR output" if display.hdr_supported
                        else "Needs an HDR display with 'Use HDR' on in Windows")
        elif key == 'auto' and display is not None and display.hdr_enabled is not None:
            note = 'HDR (Windows HDR is on)' if display.hdr_enabled else 'SDR (Windows HDR is off)'
        rows.append((key, label, enabled, note))
    return rows


def _mode(setup):
    if setup.mode == 'dolby-vision' and not dolby_vision_output_supported()[0]:
        return 'auto'
    return setup.mode if setup.mode in OUTPUT_MODES else 'auto'


def hdr_output(setup, display=None) -> bool | None:
    """Whether the output will be HDR: True/False, or None when Auto and the
    display state is unknown."""
    mode = _mode(setup)
    if mode in HDR_MODES:
        return True
    if mode == 'sdr':
        return False
    return None if display is None else display.hdr_enabled


def display_tone_maps(setup, display=None) -> bool:
    """The display tone-maps (an HDR output the player passes on untouched): what the player measures for its own
    tone mapping is not used then (Measure scenes ahead's second decode would run for nothing)."""
    return setup.tone_mapper != 'player' and not setup.peak and hdr_output(setup, display) is True


# --- SDR video on an HDR output ------------------------------------------------------------------

@dataclass(frozen=True)
class RoomPlan:
    """What Room does (room_plan). `active`: its shader runs, made for the output peak `peak` (nits);
    `reason`: why the choice does nothing now ('' while it runs, and with Dark)."""
    room: str
    active: bool = False
    peak: int | None = None
    reason: str = ''


def room_plan(setup, display=None, source=None, target=None) -> RoomPlan:
    """Room for `source` ('sdr', 'hdr'; None: no video, or its kind not known yet) on mpv's output `target`
    (video-target-params; None or empty before mpv reports it). Off means off: it runs for HDR video on a
    full-range PQ BT.2020 output whose peak is known, `reason` says why not otherwise, and nothing stands in.
    An output chosen as SDR or as limited range decides before mpv's report does: mpv reports a target only
    once a frame was rendered with it, and the shader reads the output's codes as full-range PQ.
    The peak is the one HDR video is fitted to: the chosen Peak brightness; else, while the player tone-maps,
    the output's as mpv reports it (before it does, the display's); while the display tone-maps, the display's
    (the output's peak is then the video's, which may change with every scene)."""
    room = setup.room if setup.room in ROOMS else 'dark'
    if room == 'dark':
        return RoomPlan(room)
    if source != 'hdr':
        return RoomPlan(room, reason='HDR video only' if source == 'sdr' else 'no HDR video yet')
    target = target or {}
    gamma = target.get('gamma')
    if _mode(setup) == 'sdr':
        return RoomPlan(room, reason='SDR output')
    if gamma:
        if gamma != 'pq':
            return RoomPlan(room, reason='PQ output only' if gamma in ROOM_HDR_OTHER else 'SDR output')
    elif not hdr_output(setup, display):
        return RoomPlan(room, reason='display not known' if hdr_output(setup, display) is None else 'SDR output')
    if target.get('primaries') not in (None, 'bt.2020'):
        return RoomPlan(room, reason='BT.2020 output only')
    if setup.output_range == 'limited' or target.get('colorlevels') == 'limited':
        return RoomPlan(room, reason='full-range output only')
    peak = setup.peak
    if not peak:
        shown = display.calibrated_max_nits if display is not None else None
        peak = shown if setup.tone_mapper != 'player' else target.get('max-luma') or shown
    if isinstance(peak, bool) or not isinstance(peak, (int, float)) or not math.isfinite(peak):
        return RoomPlan(room, reason="the output's peak is not known")
    if round(peak) < ROOM_PEAKS[0]:
        return RoomPlan(room, reason=f'the peak is under {ROOM_PEAKS[0]} nits')
    if round(peak) > ROOM_PEAKS[1]:
        return RoomPlan(room, reason=f'the peak is over {ROOM_PEAKS[1]} nits')
    return RoomPlan(room, True, int(round(peak)))


@dataclass(frozen=True)
class SdrPlan:
    """What the player does with SDR video (sdr_plan). `active`: the output is HDR and
    the video SDR, so the conversion runs; `white`: the SDR white in nits sent as
    hdr-reference-white (None: mpv's auto); `expand`: inverse tone mapping on;
    `peak`: its target peak (None: the output's own); `wide`: Wider colours
    (gamut-mapping-mode perceptual, else exact); `reason`: why the setting does
    nothing now, or why expansion cannot run ('' when the choice runs)."""
    mode: str
    active: bool
    white: int | None = None
    windows_white: int | None = None
    expand: bool = False
    peak: int | None = None
    reason: str = ''
    wide: bool = False


def _curve_name(curve):
    return TONE_CURVES.get(curve, curve)


def mpv_curve(setup, metadata=None):
    """The curve mpv is given (its --tone-mapping value): the chosen one, or for Auto the one picked for the
    video's `metadata` ('dolby-vision' while its RPU is applied, 'hdr10plus', 'hdr10', 'hlg', 'sdr'; None: not
    known yet), mpv's auto where that is Spline."""
    if setup.tone_curve in TONE_CURVES and setup.tone_curve != 'auto':
        return setup.tone_curve
    return AUTO_CURVES.get(metadata, 'auto')


def expand_reason(setup) -> str:
    """Why Expand to HDR cannot run with this tone curve ('' when it can): only
    the curves libplacebo can invert expand, whatever video is playing."""
    curve = setup.tone_curve if setup.tone_curve in TONE_CURVES else 'auto'
    if curve in INVERSE_CURVES:
        return ''
    return f'the {_curve_name(curve)} tone curve cannot expand (choose Auto, Spline or BT.2446a)'


def sdr_plan(setup, display=None, source=None) -> SdrPlan:
    """The SDR-in-HDR conversion for `source` ('sdr', 'hdr' or None: no video or
    not known yet). Off means off: nothing expands unless Expand to HDR is chosen,
    and when it cannot run (a tone curve libplacebo cannot invert) expansion stays
    off and `reason` says so; no other processing stands in."""
    mode = setup.sdr_mode if setup.sdr_mode in SDR_MODES else 'as-sdr'
    out_hdr = hdr_output(setup, display)
    raw = display.sdr_white_nits if display is not None else None
    windows = int(round(raw)) if isinstance(raw, (int, float)) and raw > 0 else None
    if out_hdr is False:
        return SdrPlan(mode, False, windows_white=windows, reason='SDR output')
    if out_hdr is None:
        return SdrPlan(mode, False, windows_white=windows, reason='display not known')
    white = int(setup.sdr_white) if mode == 'brighter' else windows
    expand, reason = False, ''
    if mode == 'expand':
        reason = expand_reason(setup)
        expand = not reason
    if source == 'hdr':
        reason = 'HDR video'
    return SdrPlan(mode, source == 'sdr', white, windows, expand, setup.sdr_peak if expand else None, reason,
                   bool(setup.sdr_wide))


def _white_text(white, plan):
    text = f'white {_nits(white)} nits'
    return text + ' (Windows)' if plan.windows_white and round(_num(white)) == plan.windows_white else text


def sdr_status(plan, target_params=None, white=None, inverse=None, tone=None, gamut=None, peak_said=False) -> str:
    """What happens to the SDR video now, from what mpv reports, e.g. 'SDR in HDR ·
    white 160 nits (Windows) · BT.709 · no expansion' or 'SDR expanded to HDR ·
    white 160 → 1000 nits · Spline'. '' unless SDR video goes out as HDR.

    `target_params`: video-target-params (the output, its peak); `white`: mpv's
    hdr-reference-white as read back ('auto' or None: the plan's); `inverse`: mpv's
    inverse-tone-mapping read back (None: the plan's); `tone`: libplacebo's
    tone-map pass of the rendered frame as (curve, from nits, to nits), False when
    the frame had none, None when not known; `gamut`: the gamut mapping that runs,
    from libplacebo's pass ('gamut map (relative)') or mpv's gamut-mapping-mode
    ('' no mapping pass, None not known). libplacebo names the SDR white it maps from in its
    pass, so when a pass runs its numbers are the ones shown. `peak_said`: a line beside it gives
    the output's peak (the I overlay's Output line): it is "the output" here ('white 160 nits → output')."""
    target = target_params or {}
    if not plan.active or target.get('gamma') not in ('pq', 'hlg', 'scrgb', 'linear'):
        return ''
    if white in (None, 'auto') or not _num(white):
        white = plan.white or plan.windows_white
    inverse = plan.expand if inverse is None else bool(inverse)
    peak = _num(target.get('max-luma'))
    wide = plan.wide if gamut is None else gamut in ('perceptual', 'saturation', 'auto')
    colours = 'BT.709 widened (perceptual)' if wide else 'BT.709'
    if plan.wide and gamut == '':
        # Asked for, but libplacebo ran no gamut mapping (nothing to map between
        # the source and this target): say so instead of claiming it.
        colours = 'BT.709 · wider colours not applied: libplacebo ran no gamut mapping'

    def said(nits):     # the output's peak, which a line above gives (`peak_said`)
        return peak_said and peak and abs(_num(nits) - peak) <= 0.5

    def expanded(start, nits):
        return f'white {_nits(start)} nits → output' if said(nits) else f'white {_nits(start)} → {_nits(nits)} nits'

    def above(nits):
        return 'above the output peak' if said(nits) else f'above the {_nits(nits)} nits peak'

    if inverse and tone and tone[2] > tone[1] + 1:
        return (f'SDR expanded to HDR · {expanded(tone[1], tone[2])} · '
                f'{_curve_name(_dotted(tone[0]))} · {colours}')
    if inverse and tone is None and white and peak > _num(white) + 1:
        # No pass to read (the I overlay is closed): expanded only when the
        # output's peak is above the white; otherwise libplacebo cannot expand.
        return f'SDR expanded to HDR · {expanded(white, peak)} · {colours}'
    head = 'SDR in HDR · ' + (_white_text(white, plan) if white else 'white set by mpv')
    if tone and tone[1] > tone[2] + 1:
        return f'{head} · {above(tone[2])}: compressed · {colours}'
    if tone is None and white and peak and _num(white) > peak + 1:
        return f'{head} · {above(peak)}: compressed · {colours}'
    if plan.mode == 'expand' and plan.reason:
        return f'{head} · {colours} · not expanded: {plan.reason}'
    if inverse and tone is not None:
        return f'{head} · {colours} · not expanded: libplacebo found nothing to expand'
    if inverse and white and peak:
        return f'{head} · {colours} · not expanded: the white is at the output peak'
    if inverse:
        return f'{head} · {colours} · expansion on (no pass to read)'
    return f'{head} · {colours} · no expansion'


def _dotted(curve):
    """libplacebo's pass names drop the dot mpv's option values have (bt2446a)."""
    return next((key for key in TONE_CURVES if key.replace('.', '') == curve), curve)


# --- subtitles and the colour profile -------------------------------------------------------------

def sub_white(setup, display=None):
    """The text subtitles' white sent as sub-hdr-peak on an HDR output (nits), or
    None for mpv's auto: the Windows white when it is chosen and not known. mpv
    applies it to text subtitles over HDR video; over SDR video they follow
    hdr-reference-white (the SDR video's own white)."""
    if setup.sub_white:
        return int(min(max(setup.sub_white, SUB_WHITE_RANGE[0]), SUB_WHITE_RANGE[1]))
    raw = display.sdr_white_nits if display is not None else None
    return int(round(raw)) if isinstance(raw, (int, float)) and raw > 0 else None


def ass_matrix_named(header):
    """Whether a styled subtitle track's header (mpv's sub-ass-extradata) names its colour matrix, as
    libass reads it: a `YCbCr Matrix:` line with a value in [Script Info], the last one where there
    are more (an empty value counts as none, libass's default). None for no header: not an ASS track,
    no subtitles, or an ASS track without codec private data, which mpv cannot tell apart from a
    track not open yet (both "unavailable"; such a track keeps mpv's `basic`)."""
    if not isinstance(header, str):
        return None
    section, named = '', False
    for line in header.splitlines():
        line = line.strip()
        if line.startswith('[') and line.endswith(']'):
            section = line.lower()
        elif section == '[script info]' and line.startswith('YCbCr Matrix:'):
            named = bool(line[13:].strip())
    return named


@dataclass(frozen=True)
class IccPlan:
    """The colour profile for this output (icc_plan). `auto`: icc-profile-auto
    (the Windows SDR display profile); `path`: icc-profile; `reason`: why the
    choice does nothing now ('' when it runs, or for Off)."""
    mode: str
    auto: bool = False
    path: str = ''
    reason: str = ''


def same_path(a, b) -> bool:
    """Two spellings of one file path (mpv reads icc-profile back as it was sent)."""
    if not a or not b or not isinstance(a, str) or not isinstance(b, str):
        return False
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def icc_plan(setup, display=None, problem=None) -> IccPlan:
    """Off means off: the profile applies only to SDR output on a display Windows
    does not colour-manage (no ACM); HDR output keeps Windows' calibration (MHC2).
    `problem(path)`: why a profile file cannot be used ('' when it can; the
    caller reads the file: display_probe.icc_file_problem)."""
    mode = setup.icc_mode if setup.icc_mode in ICC_MODES else 'auto'
    if mode == 'off':
        return IccPlan(mode)
    out_hdr = hdr_output(setup, display)
    if out_hdr:
        return IccPlan(mode, reason='HDR output')
    if out_hdr is None or display is None:
        return IccPlan(mode, reason='display not known')
    if display.advanced_color is None:
        return IccPlan(mode, reason='display not known')
    if display.advanced_color:
        return IccPlan(mode, reason='Windows manages colour')
    if mode == 'auto':
        return IccPlan(mode, auto=True) if display.sdr_profile_name else IccPlan(mode, reason='no Windows profile')
    if not setup.icc_file:
        return IccPlan(mode, reason='no file chosen')
    why = problem(setup.icc_file) if problem is not None else ''
    return IccPlan(mode, reason=why) if why else IccPlan(mode, path=setup.icc_file)


# --- mpv mapping ---------------------------------------------------------------------------------

def _gamut(primaries):
    return ','.join(f'{value:.6g}' for value in primaries)


def display_properties(setup, display=None, source=None, icc_problem=None, subtitles=True,
                       ass_matrix=None, ass_srgb=False, options=(), metadata=None) -> dict:
    """Runtime set_property map. Every key of MPV_DEFAULTS is always present,
    so applying it after any earlier setup leaves no stale option behind.
    `source`: 'sdr' / 'hdr' for the open video (None: none or not known yet);
    the SDR-in-HDR choice (sdr_plan) only changes SDR video. `icc_problem`: as in
    icc_plan (None: a chosen profile file is taken as usable). `subtitles`: the
    player offers the subtitles' white (setup.sub_white); without it sub-hdr-peak
    stays mpv's auto (DisplayIntegration passes PlayerWindow.SUBTITLE_WHITE). `ass_matrix`: whether
    the main subtitle track's ASS header names a colour matrix (ass_matrix_named; None: not ASS).
    `ass_srgb`: the mpv has ASS_COLOUR_SPACE (the player's own build); without it the key stays
    mpv's default, never sent. `options`: the BUILD_OPTIONS this mpv has (build_options); only they are set.
    `metadata`: what the open video's tone mapping follows, for Auto's curve (mpv_curve)."""
    mode = _mode(setup)
    forced = mode in HDR_MODES
    out_hdr = hdr_output(setup, display)
    props = dict(MPV_DEFAULTS)
    props['target-colorspace-hint'] = {'auto': 'auto', 'sdr': 'no'}.get(mode, 'yes')
    # Source modes only when the output is known to be HDR: with hint=auto on an
    # SDR desktop mpv would otherwise push the PQ source onto the SDR swapchain.
    props['target-colorspace-hint-mode'] = HINT_MODES[setup.tone_mapper] if out_hdr else 'target'
    if forced:
        props['target-trc'], props['target-prim'] = 'pq', 'bt.2020'
    if mode == 'hdr-p3':
        props['target-gamut'] = 'display-p3'
    elif mode == 'hdr10' or not (display and display.primaries):
        props['target-gamut'] = 'bt.2020'          # no limit inside the container
    else:
        props['target-gamut'] = _gamut(display.primaries)   # equals mpv's default target
    # A peak only makes sense for HDR output; for SDR mpv would treat the
    # display as "HDR in disguise". With the display unknown (Auto) it is sent:
    # mpv may still find the display in HDR mode.
    if setup.peak and out_hdr is not False:
        props['target-peak'] = int(setup.peak)
    sdr_desktop = display is not None and display.hdr_enabled is False
    if forced and setup.tone_mapper == 'player' and sdr_desktop:
        # mpv ignores the reported peak while Windows is in SDR mode; tone-map
        # to the calibrated (else reported) range ourselves.
        peak = display.calibrated_max_nits
        if not setup.peak and peak:
            props['target-peak'] = int(round(min(max(peak, PEAK_RANGE[0]), PEAK_RANGE[1])))
        low = display.calibrated_min_nits
        top = setup.peak or peak
        # A bare 0 from Windows means "unknown", not a true black: only a
        # calibrated 0 makes the contrast infinite.
        known = low is not None and (low > 0 or bool(display.calibration and display.calibration.min_nits == 0))
        if top and known:
            props['target-contrast'] = 'inf' if low <= 0 else int(min(max(round(top / low), 10), 1000000))
    props['video-output-levels'] = setup.output_range if setup.output_range in RANGES else 'auto'
    # Windows colour-manages advanced-colour (HDR/ACM) output itself (MHC2
    # calibration included); an ICC profile is only for classic SDR output.
    icc = icc_plan(setup, display, icc_problem)
    props['icc-profile-auto'] = icc.auto
    props['icc-profile'] = icc.path
    # Always emitted (like the rest): mpv only uses them when it tone-maps.
    props['tone-mapping'] = mpv_curve(setup, metadata)
    props['hdr-compute-peak'] = 'auto' if setup.tone_peak_detect else 'no'
    props['hdr-peak-percentile'] = PEAK_PERCENTILE
    props['hdr-contrast-recovery'] = setup.tone_contrast if setup.tone_contrast in CONTRAST_RECOVERY else 0.0
    wanted = {'hdr-offsets': setup.dv_offsets, 'hdr-trims': setup.dv_trims,
              # it measures with peak detection: off with it (mpv would say so too)
              'hdr-scene-ahead': setup.scene_ahead and setup.tone_peak_detect and not display_tone_maps(setup, display),
              **{key: setup.dv_levels for key in DV_LEVELS}}
    for key in BUILD_OPTIONS:
        if key in options:
            props[key] = 'yes' if wanted[key] else 'no'
    plan = sdr_plan(setup, display, source)
    if out_hdr:
        # The SDR white is always explicit on an HDR output: the Windows value
        # mpv's auto would read (sent so the readback and status name it; the
        # probe re-reads it per file and on activation), or Brighter SDR's for
        # SDR video. For HDR video it only sets
        # the brightness of subtitles and the OSD, so that stays the Windows value.
        white = plan.white if plan.active else plan.windows_white
        if white:
            props['hdr-reference-white'] = int(min(max(white, PEAK_RANGE[0]), PEAK_RANGE[1]))
        # Text subtitles over HDR video: their own white (mpv's auto would take
        # hdr-reference-white, the Windows SDR white). On an SDR output it stays auto.
        subs = sub_white(setup, display) if subtitles else None
        if subs:
            props['sub-hdr-peak'] = subs
        if source == 'sdr' and ass_srgb:
            props[ASS_COLOUR_SPACE] = 'srgb'    # styled subtitles' greys over SDR video as over HDR video
    if source == 'sdr' and ass_matrix is False:
        props[ASS_COLOUR_COMPAT] = 'no'         # styled subtitles' colours as written, on every output
    if plan.active:
        # "Tone mapping by" is for HDR video. With hint-mode source mpv would hand
        # SDR video to Windows on an SDR swapchain (its own white and sRGB curve),
        # so SDR video is always converted by the player, as chosen here.
        props['target-colorspace-hint-mode'] = 'target'
        # Exact BT.709 unless Wider colours is chosen (mpv's auto would stretch them).
        props['gamut-mapping-mode'] = SDR_WIDE_GAMUT if plan.wide else SDR_EXACT_GAMUT
        if plan.expand:
            props['inverse-tone-mapping'] = True
            if plan.peak:
                props['target-peak'] = int(plan.peak)
    return props


def _argument(key, value):
    if isinstance(value, bool):
        value = 'yes' if value else 'no'
    return f'--{key}={value}'


def video_filter(setup, dolby_vision_profile=None) -> str:
    """Labelled `format` filter entry for input range and Dolby Vision options,
    or '' when every option is at its default. Profile 5 has no backward
    compatible base layer, so the RPU is always kept for it."""
    params = []
    if setup.input_range in ('limited', 'full'):
        params.append(f'colorlevels={setup.input_range}')
    if not setup.dolby_vision and dolby_vision_profile != 5:
        params.append('dolbyvision=no')
    if not setup.enhancement_layer:
        params.append('enhancement-layer=no')
    return f'@{FILTER_LABEL}:format:' + ':'.join(params) if params else ''


def filter_commands(setup, dolby_vision_profile=None) -> list[list[str]]:
    """IPC commands applying video_filter() at runtime without touching other
    filters: `vf add` replaces the labelled entry, `vf remove` drops it."""
    entry = video_filter(setup, dolby_vision_profile)
    return [['vf', 'add', entry]] if entry else [['vf', 'remove', '@' + FILTER_LABEL]]


def display_arguments(setup, display=None, dolby_vision_profile=None, source=None, icc_problem=None,
                      subtitles=True) -> list[str]:
    """mpv start arguments: only values that differ from mpv's defaults, plus
    the filter. target-gamut is left at mpv's default outside HDR modes.
    `source`, `subtitles` as in display_properties (the RCA warm-up passes the open
    video's kind, so it compiles for the target that video gets)."""
    props = display_properties(setup, display, source, icc_problem, subtitles)
    args = []
    for key, value in props.items():
        if key == 'target-gamut' and _mode(setup) not in HDR_MODES:
            continue
        if value != MPV_DEFAULTS[key]:
            args.append(_argument(key, value))
    entry = video_filter(setup, dolby_vision_profile)
    if entry:
        args.append(f'--vf-append={entry}')
    return args


def hdr_ahead(setup, display=None, source=None, icc_problem=None, subtitles=True, transfer=None, first_frames=False):
    """The HDR output a display that supports HDR gets once Windows HDR is turned on, while it is off,
    for a warm-up that compiles the video's programs for it ahead (shader_warmup.AheadClass): (the
    warm-up mpv's output options, the target mpv then reports, as video-target-params' fields), or None.

    `source` is the video's kind ('sdr', 'hdr'), `transfer` its gamma (video-params). libplacebo compiles
    into a hook only the part of the output target that the video's own conversion needs (measured,
    GLSL compared, docs/plugins/restore.md "First compile"): a PQ video's hooks are the same programs on
    the SDR and the HDR output, so there is nothing to warm (None). With earlier mpv builds an SDR
    video's changed with the output and with the SDR white on the HDR output (hdr-reference-white), an
    HLG video's with the output but not with the white (measured on Direct3D 11). With build 20261114
    an SDR video's Restore and Deband programs are the same on both outputs, also at the first frames'
    black (measured, GLSL compared): the jobs then load them from the cache, and their record lets the
    plugins join after the switch without warming them again (PlayerWindow._hdr_ahead_jobs).

    With Windows HDR on, mpv takes the target from the monitor's DXGI_OUTPUT_DESC1: PQ, BT.2020, its
    MaxLuminance and MinLuminance, which Windows fills from an MHC2 calibration when there is one
    (measured on a calibrated HDR display: its calibration's peak and black, on Vulkan and Direct3D 11
    alike; DisplayInfo.calibrated_max_nits / calibrated_min_nits). An mpv on the SDR desktop gets the
    same target from target-trc=pq, target-prim=bt.2020, target-peak and target-contrast=inf. With
    target-contrast at auto, mpv takes the black from the monitor's DXGI_OUTPUT_DESC1 as it is with
    Windows HDR off (a black above 0), and with an earlier build an SDR video's hooks then differed
    from the HDR output's (16 of 20 translated again at the switch); inf gives the same programs as the
    1e-06 Windows HDR gives (measured, no program compiled between them), and shader_warmup.target
    counts a black up to 1e-06 as one.

    `first_frames`: the target of the switch's first frames instead. mpv renders them while the
    monitor's DXGI_OUTPUT_DESC1 still has Windows HDR off's black (above 0; the next
    swap-chain hint, 0.22 s later, has 1e-06), and with an earlier build an SDR video's 20 programs
    differed between the two blacks. target-contrast = peak / that black gives the same programs
    (measured key for key against a real switch; the peak, the calibration's or DXGI's, changes none).
    None when that black is not known or is the HDR output's. The rest is the output options the player
    sends for that state (display_arguments with Windows HDR on), with the SDR white it would send:
    Brighter SDR's own, else the one Windows keeps for HDR mode (DisplayInfo.stored_sdr_white_nits; with
    HDR off DisplayConfig reads 80 nits).

    None: Windows HDR on already or not known, a display without HDR, an output mode other than Auto
    (a forced mode does not follow the display), a PQ video, Expand to HDR (not measured), no peak
    known, a black level above 0 (measured only with 0), or, for SDR video, an SDR white not known."""
    if (display is None or not display.hdr_supported or display.hdr_enabled is not False
            or _mode(setup) != 'auto' or source not in ('sdr', 'hdr')):
        return None
    if source == 'hdr' and transfer != 'hlg':
        return None
    peak, black = display.calibrated_max_nits, display.calibrated_min_nits
    if not peak or black is None or black > 0:
        return None
    mode = setup.sdr_mode if setup.sdr_mode in SDR_MODES else 'as-sdr'
    if source == 'sdr' and mode == 'expand':
        return None
    windows = display.stored_sdr_white_nits
    white = setup.sdr_white if mode == 'brighter' else windows
    if source == 'sdr' and not white:
        return None
    peak = int(round(min(max(setup.peak or peak, PEAK_RANGE[0]), PEAK_RANGE[1])))
    on = replace(display, hdr_enabled=True, advanced_color=True, sdr_white_nits=windows or display.sdr_white_nits)
    args = [arg for arg in display_arguments(setup, on, source=source, icc_problem=icc_problem, subtitles=subtitles)
            if not arg.startswith('--vf')]
    contrast, floor = 'inf', 1e-06
    if first_frames:
        stale = display.min_nits
        if not stale or stale <= floor or not 10 <= round(peak / stale) <= 1000000:     # mpv's range
            return None
        contrast = int(round(peak / stale))
        floor = peak / contrast
    args += ['--target-colorspace-hint=yes', '--target-trc=pq', '--target-prim=bt.2020', f'--target-peak={peak}',
             f'--target-contrast={contrast}']
    return args, {'gamma': 'pq', 'primaries': 'bt.2020', 'light': 'auto', 'min-luma': floor, 'max-luma': float(peak)}


# --- summaries -----------------------------------------------------------------------------------

def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _nits(value):
    value = _num(value)
    return f'{value:.0f}' if value >= 10 else f'{value:g}'


def _prim_keys(params):
    keys = ('prim-red-x', 'prim-red-y', 'prim-green-x', 'prim-green-y',
            'prim-blue-x', 'prim-blue-y', 'prim-white-x', 'prim-white-y')
    if not all(key in params for key in keys):
        return None
    return tuple(_num(params[key]) for key in keys)


def _is_p3(primaries, tolerance=0.012):
    return primaries is not None and all(abs(a - b) <= tolerance for a, b in zip(primaries, P3_D65))


def _primaries(params):
    name = PRIMARIES.get(params.get('primaries'), params.get('primaries') or '')
    if name and _is_p3(_prim_keys(params)) and params.get('primaries') != 'display-p3':
        name += ' (P3-D65 mastering)'
    return name


def input_summary(video_params, video_track=None, base_gamma=None) -> str:
    """e.g. 'Dolby Vision 8.1 · HDR10 base · PQ · BT.2020 · limited · MaxCLL 1000 nits'.
    `video_params` is mpv's video-params (the stream as decoded, before our
    filter); `video_track` the selected track-list entry. A frame carrying a Dolby
    Vision RPU is mapped to PQ by mpv (colormatrix=dolbyvision), which hides the base
    layer's transfer: `base_gamma` names it when known (DisplayIntegration.base_gamma:
    the header's signal compatibility), else the label names no base layer."""
    params, track = video_params or {}, video_track or {}
    if not params and not track:
        return 'No video'
    gamma = params.get('gamma')
    profile = track.get('dolby-vision-profile')
    parts = []
    # HDR10+ (ST 2094-40) scene data: mpv lists scene-max-* only when the frame has them,
    # also under a Dolby Vision RPU (a base layer that carries both).
    hdr10plus = any(_num(params.get(key)) for key in ('scene-max-r', 'scene-max-g', 'scene-max-b'))
    if profile is not None:
        hdr10 = 'HDR10+ base' if hdr10plus else 'HDR10 base'
        if base_gamma is None and params.get('colormatrix') != 'dolbyvision':
            base_gamma = gamma
        base = {'pq': ('1', hdr10), 'hlg': ('4', 'HLG base')}.get(base_gamma, ('2', 'SDR base'))
        if profile == 5:
            parts.append('Dolby Vision 5 (IPT)')
        elif profile == 7:
            parts += ['Dolby Vision 7 (enhancement layer)', hdr10]
        elif profile in (8, 10) and base_gamma is None:
            parts.append(f'Dolby Vision {profile}')
        elif profile in (8, 10):
            parts += [f'Dolby Vision {profile}.{base[0]}', base[1]]
        elif profile in (4, 9):
            parts += [f'Dolby Vision {profile}', 'SDR base']
        else:
            parts.append(f'Dolby Vision {profile}')
        if track.get('dolby-vision-level'):
            parts[0] += f" (level {track['dolby-vision-level']})" if profile != 5 else ''
    elif hdr10plus:
        parts.append('HDR10+')
    elif gamma == 'pq':
        parts.append('HDR10')
    elif gamma == 'hlg':
        parts.append('HLG')
    else:
        parts.append('SDR')
    if gamma == 'pq':
        parts.append('PQ')
    prim = _primaries(params)
    if prim:
        parts.append(prim)
    if params.get('colorlevels') in ('limited', 'full') and profile != 5:
        parts.append(params['colorlevels'])
    if gamma in ('pq', 'hlg'):
        mastering = _num(params.get('max-luma'))
        if _num(params.get('max-cll')):
            # The static peaks apart from the scene's (the I overlay's Scene peak line): the
            # mastering display's, when the stream gives one, and the brightest pixel's
            if gamma == 'pq' and 0 < mastering < 10000:
                parts.append(f"mastered at {_nits(mastering)} nits")
            parts.append(f"MaxCLL {_nits(params['max-cll'])} nits")
        elif gamma == 'hlg' and mastering == 1000:
            # mpv fills in HLG's nominal 1000 nits when the stream carries no mastering data
            # (an HLG clip without mastering data: video-params max-luma 1000)
            parts.append('nominal 1000 nits')
        elif gamma == 'pq' and mastering >= 10000:
            # PQ's nominal 10000, filled in by mpv. Mastering primaries without a peak
            # (prim-* listed, '(P3-D65 mastering)' above) are metadata: only the peak is missing.
            parts.append('no peak metadata' if _prim_keys(params) else 'no HDR metadata')
        elif mastering:
            parts.append(f"mastered at {_nits(params['max-luma'])} nits")
    return ' · '.join(parts)


def display_summary(display, peak_said=False) -> str:
    """e.g. 'Display: TV · HDR on · 1000 nits peak · true black · HDR calibration profile'.
    `peak_said`: a line above already gives this peak (the I overlay's Output line): it is left
    out, with 'reported by Windows', which says where it came from. A YCbCr 4:2:2 or 4:2:0 signal
    to the display is named ('YCbCr 4:2:0 link'): it loses colour detail (4:2:2 across, 4:2:0 across
    and down); RGB and 4:4:4 are not."""
    if display is None:
        return 'Display: unknown'
    parts = [display.name or display.device or 'unknown']
    if display.hdr_enabled is not None:
        parts.append('HDR on' if display.hdr_enabled else 'SDR mode')
    if display.link_encoding in SUBSAMPLED_LINKS:
        parts.append(f'{display.link_encoding} link')
    peak, low = display.calibrated_max_nits, display.calibrated_min_nits
    if peak and not peak_said:
        parts.append(f'{_nits(peak)} nits peak')
    if display.calibration and display.calibration.min_nits == 0:
        parts.append('true black')                  # calibrated black level of 0 nits
    elif low:
        parts.append(f'black {low:g} nits')         # a bare 0 from Windows means "unknown"
    if display.calibrated:
        parts.append('HDR calibration profile')
    elif display.profile_name:
        parts.append(f'profile {display.profile_name}')
    elif peak and not peak_said:
        parts.append('reported by Windows')
    return 'Display: ' + ' · '.join(parts)


def output_summary(target_params, setup, display=None, video_params=None, pending=False,
                   sdr_line='') -> tuple[str, str]:
    """(short, long) description of what mpv outputs, from video-target-params.
    Warns when HDR output was requested but the display (or output) is SDR.
    `pending`: the output was just changed (the swapchain switch takes up to
    ~1.5 s), so an SDR target is reported as "Switching output…", not a warning.
    `sdr_line`: what happens to SDR video on an HDR output (sdr_status); it
    replaces the tone-mapping detail, which SDR video does not have."""
    params = target_params or {}
    mode = _mode(setup)
    gamma = params.get('gamma')
    source_gamma = (video_params or {}).get('gamma')
    source_hdr = source_gamma in ('pq', 'hlg')
    source_sdr = bool(source_gamma) and not source_hdr
    if not params:
        short = 'No video'
    elif gamma == 'pq':
        short = ('HDR · P3 in BT.2020' if _is_p3(_prim_keys(params)) and params.get('primaries') == 'bt.2020'
                 else f"HDR10 · PQ {PRIMARIES.get(params.get('primaries'), params.get('primaries') or '')}".rstrip())
    elif gamma == 'hlg':
        short = 'HDR · HLG'
    elif gamma in ('scrgb', 'linear'):
        short = 'HDR · scRGB'
    else:
        short = 'SDR · tone-mapped' if source_hdr else f"SDR · {PRIMARIES.get(params.get('primaries'), 'BT.709')}"
    output_is_hdr = gamma in ('pq', 'hlg', 'scrgb', 'linear')
    lines = [f'Output: {short}']
    if params:
        if output_is_hdr:
            detail = [f"peak {_nits(params.get('max-luma'))} nits"] if _num(params.get('max-luma')) else []
            if source_sdr:
                detail = [sdr_line] if sdr_line else detail
            else:
                detail.append('tone mapping: ' + TONE_MAPPERS[setup.tone_mapper].lower())
            if detail:
                lines.append(' · '.join(detail))
        elif source_hdr:
            lines.append(f"tone-mapped by the player to {_nits(params.get('max-luma') or 203)} nits SDR")
    if display is not None:
        lines.append(display_summary(display))
    requested = mode in HDR_MODES
    if setup.mode == 'dolby-vision':
        lines.append(DV_OUTPUT_REASON)
    sdr_display = display is not None and display.hdr_enabled is False
    if params and requested and pending and not output_is_hdr and not sdr_display:
        short = 'Switching output…'
        lines[0] = f'Output: {short}'
    elif params and requested and display is not None and display.hdr_supported is False:
        short = 'HDR requested · display is SDR'
        lines.append('Warning: ' + NO_HDR_WARNING)
    elif params and requested and (not output_is_hdr or sdr_display):
        short = 'HDR requested · display in SDR'
        lines.append('Warning: ' + SDR_DESKTOP_WARNING)
    elif (mode == 'auto' and source_hdr and sdr_display and display.hdr_supported):
        lines.append("This display supports HDR: turn on 'Use HDR' in Windows display settings for HDR output")
    return short, '\n'.join(lines)


# --- settings ------------------------------------------------------------------------------------

def build_options(mpv) -> frozenset:
    """The BUILD_OPTIONS the mpv at `mpv` carries (mpv_build.carries; none for no path or another mpv)."""
    carried = {prefix: mpv_build.carries(mpv, prefix) for prefix in set(BUILD_OPTIONS.values())}
    return frozenset(key for key, prefix in BUILD_OPTIONS.items() if carried[prefix])


def _flag(value, default):
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    return True if text in ('true', '1', 'yes') else False if text in ('false', '0', 'no') else default


def load_display(values) -> DisplaySetup:
    """DisplaySetup from stored strings (QSettings); unknown values → defaults."""
    values = values or {}
    default = DisplaySetup()

    def choice(key, options, fallback):
        value = values.get(key)
        return value if isinstance(value, str) and value in options else fallback

    mode = choice('mode', OUTPUT_MODES, default.mode)
    if mode == 'dolby-vision' and not dolby_vision_output_supported()[0]:
        mode = default.mode
    peak = values.get('peak')
    try:
        peak = int(float(peak)) if peak not in (None, '', 'auto') and not isinstance(peak, bool) else None
    except (TypeError, ValueError, OverflowError):
        peak = None
    if peak is not None and not PEAK_RANGE[0] <= peak <= PEAK_RANGE[1]:
        peak = None
    try:
        contrast = round(float(values.get('tone_contrast')), 2)
    except (TypeError, ValueError):
        contrast = default.tone_contrast

    def nits(key, low, high, fallback):
        value = values.get(key)
        try:
            value = int(float(value)) if value not in (None, '', 'auto') and not isinstance(value, bool) else None
        except (TypeError, ValueError, OverflowError):
            value = None
        return value if value is not None and low <= value <= high else fallback
    return DisplaySetup(mode=mode, tone_mapper=choice('tone_mapper', TONE_MAPPERS, default.tone_mapper),
                        peak=peak, input_range=choice('input_range', RANGES, default.input_range),
                        output_range=choice('output_range', RANGES, default.output_range),
                        dolby_vision=_flag(values.get('dolby_vision'), default.dolby_vision),
                        enhancement_layer=_flag(values.get('enhancement_layer'), default.enhancement_layer),
                        tone_curve=choice('tone_curve', TONE_CURVES, default.tone_curve),
                        tone_peak_detect=_flag(values.get('tone_peak_detect'), default.tone_peak_detect),
                        tone_contrast=contrast if contrast in CONTRAST_RECOVERY else default.tone_contrast,
                        scene_ahead=_flag(values.get('scene_ahead'), default.scene_ahead),
                        dv_offsets=_flag(values.get('dv_offsets'), default.dv_offsets),
                        dv_trims=_flag(values.get('dv_trims'), default.dv_trims),
                        dv_levels=_flag(values.get('dv_levels'), default.dv_levels),
                        sdr_mode=choice('sdr_mode', SDR_MODES, default.sdr_mode),
                        sdr_white=nits('sdr_white', *SDR_WHITE_RANGE, default.sdr_white),
                        sdr_peak=nits('sdr_peak', *PEAK_RANGE, None),
                        sdr_wide=_flag(values.get('sdr_wide'), default.sdr_wide),
                        sub_white=0 if values.get('sub_white') == 'windows' else
                        nits('sub_white', *SUB_WHITE_RANGE, default.sub_white),
                        icc_mode=choice('icc_mode', ICC_MODES, default.icc_mode),
                        icc_file=values.get('icc_file') if isinstance(values.get('icc_file'), str) else '',
                        room=choice('room', ROOMS, default.room))


def dump_display(setup) -> dict:
    """QSettings-safe strings: 'true'/'false', peak as digits or 'auto'."""
    return {'mode': setup.mode, 'tone_mapper': setup.tone_mapper,
            'peak': str(int(setup.peak)) if setup.peak else 'auto',
            'input_range': setup.input_range, 'output_range': setup.output_range,
            'dolby_vision': 'true' if setup.dolby_vision else 'false',
            'enhancement_layer': 'true' if setup.enhancement_layer else 'false',
            'tone_curve': setup.tone_curve, 'tone_peak_detect': 'true' if setup.tone_peak_detect else 'false',
            'tone_contrast': f'{float(setup.tone_contrast):g}',
            **{key: 'true' if getattr(setup, key) else 'false'
               for key in ('scene_ahead', 'dv_offsets', 'dv_trims', 'dv_levels')},
            'sdr_mode': setup.sdr_mode, 'sdr_white': str(int(setup.sdr_white)),
            'sdr_peak': str(int(setup.sdr_peak)) if setup.sdr_peak else 'auto',
            'sdr_wide': 'true' if setup.sdr_wide else 'false',
            'sub_white': str(int(setup.sub_white)) if setup.sub_white else 'windows',
            'icc_mode': setup.icc_mode, 'icc_file': setup.icc_file, 'room': setup.room}
