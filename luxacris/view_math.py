# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Picture size, subtitle placement, screenshot names and the A-B loop as plain values (design 9.2 WP-E).

Pure: local_view turns these into mpv properties. Verified against the bundled
mpv 0.41 (gpu-next): ``video-crop`` is applied by the renderer to the source
rectangle, so the decoder stays zero-copy and the shader hooks (PMP, RCA) still
see the whole coded planes; ``video-params`` keeps the coded size while a crop
is set, so the crop is always computed from the uncropped picture.
"""
import math
import os
from pathlib import Path

# W cycles these; crops remove black bars that UHD remuxes encode in a 16:9 frame: a shape's, or Auto crop the
# ones the file has (crop_check). Auto crop is last: passing it on the way to another sets nothing for the next
# videos (only a stop at it does, local_view).
MODES = {'fit': 'Fit', 'fill': 'Fill', 'crop-2.39': 'Crop 2.39:1', 'crop-1.85': 'Crop 1.85:1', 'auto': 'Auto crop'}
CROP_RATIOS = {'crop-2.39': 2.39, 'crop-1.85': 1.85}
# video-aspect-override values; 'no' follows the file.
ASPECTS = {'no': 'Auto', '4:3': '4:3', '16:9': '16:9', '1.85:1': '1.85:1', '2.39:1': '2.39:1'}
# Video ▸ Picture size's pages (local_view.PictureSize), both players' and the browser's in-page menu's;
# Screenshots' page (local_view.Screenshots), the players', and the in-page menu's page of the three shots.
SIZE_PAGES = {'view': 'Picture size', 'aspect': 'Aspect ratio'}
SHOT_PAGES = {'screenshots': 'Screenshots'}
PAGE_SHOTS = 'shots'
ZOOM_STEP, ZOOM_MIN, ZOOM_MAX = 0.1, -1.0, 1.0   # video-zoom is log2: 0.1 ≈ 7 %
SCALE_STEP, SCALE_MIN, SCALE_MAX = 0.1, 0.5, 2.0
# The viewer's subtitle position (mpv's sub-pos), kept as chosen; subtitle_position resolves it for each kind.
POSITION_STEP, POSITION_MIN, POSITION_MAX = 2, 50, 120
# Text and styled subtitles go no lower than their own place: libass cuts them off placed lower, at the window's or
# the picture's edge, and the console's lift counts from there (lifted_subtitles; measured:
# tests/test_subtitles_console_mpv.py). Image subtitles take the whole range: mpv keeps a bitmap inside the picture.
TEXT_LOWEST = 100
# Image subtitles move into the black bars by this much sub-pos (10 % of the
# picture height); text subtitles get there through margins instead.
BARS_OFFSET = 10
IMAGE_SUBTITLES = frozenset({'hdmv_pgs_subtitle', 'pgssub', 'dvd_subtitle', 'dvdsub', 'dvb_subtitle',
                             'dvbsub', 'xsub', 'vobsub'})
HDR_TRANSFERS = frozenset({'pq', 'hlg'})


def parse_ratio(text):
    """'4:3' / '2.39:1' / '1.85' → float, None for 'no' or anything unusable."""
    try:
        if isinstance(text, str) and ':' in text:
            num, den = text.split(':', 1)
            value = float(num) / float(den)
        else:
            value = float(text)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def display_aspect(params, aspect=None):
    """The picture's display aspect: the override, else video-params dw/dh (anamorphic aware)."""
    forced = parse_ratio(aspect) if aspect not in (None, 'no') else None
    if forced:
        return forced
    params = params or {}
    for w, h in ((params.get('dw'), params.get('dh')), (params.get('w'), params.get('h'))):
        if isinstance(w, (int, float)) and isinstance(h, (int, float)) and w > 0 and h > 0:
            return w / h
    return None


def _even(value):
    return max(2, int(round(value / 2)) * 2)


def crop_for_ratio(width, height, ratio, aspect=None):
    """``video-crop`` ("WxH+X+Y", coded pixels, centred) showing ``ratio`` of a
    ``width``×``height`` picture whose display aspect is ``aspect`` (default
    square pixels); None when the picture already has that shape (±1 %)."""
    if not (width and height and ratio):
        return None
    aspect = aspect or width / height
    if abs(ratio / aspect - 1) < 0.01:
        return None
    if ratio > aspect:   # wider than the picture: the bars are top and bottom
        h = min(height, _even(height * aspect / ratio))
        w, x, y = width, 0, (height - h) // 2
    else:                # narrower: pillarbox bars left and right
        w = min(width, _even(width * ratio / aspect))
        h, x, y = height, (width - w) // 2, 0
    return f'{w}x{h}+{x}+{y}'


def crop_ratio(crop, params, aspect=None):
    """The display shape of what ``crop`` ("WxH+X+Y", coded pixels) shows of the picture of these
    video-params (the aspect override's, else anamorphic aware; a quarter turn's rotation turns it); None when
    either is not known."""
    parts = (crop or '').replace('+', 'x').split('x')
    params = params or {}
    whole, width, height = display_aspect(params, aspect), params.get('w'), params.get('h')
    try:
        w, h = int(parts[0]), int(parts[1])
    except (IndexError, ValueError):
        return None
    if not (whole and width and height and w > 0 and h > 0):
        return None
    ratio = w / h * whole / (width / height)
    return 1 / ratio if params.get('rotate') in (90, 270) else ratio      # video-params are as coded


def crop_for_mode(mode, params, aspect=None):
    """The crop string for a view mode on these video-params ('' = no crop)."""
    ratio = CROP_RATIOS.get(mode)
    params = params or {}
    if ratio is None or not params.get('w') or not params.get('h'):
        return ''
    return crop_for_ratio(params['w'], params['h'], ratio, display_aspect(params, aspect)) or ''


def clamp(value, low, high):
    return max(low, min(high, value))


def zoom_percent(zoom):
    return round(100 * 2 ** zoom)


def view_properties(mode='fit', zoom=0.0, aspect='no', crop=''):
    """mpv properties for a view, every key present (loadfile options are strings)."""
    return {'video-crop': crop or '', 'panscan': '1' if mode == 'fill' else '0',
            'video-zoom': f'{zoom:g}', 'video-aspect-override': aspect if aspect in ASPECTS else 'no'}


def view_text(mode, zoom=0.0, aspect='no'):
    """"Crop 2.39:1 · 120 % · 4:3" (the parts that are not default)."""
    parts = [MODES.get(mode, 'Fit')]
    if abs(zoom) > 1e-6:
        parts.append(f'{zoom_percent(zoom)} %')
    if aspect not in (None, 'no'):
        parts.append(aspect)
    return ' · '.join(parts)


def is_image_subtitle(track):
    return bool(track) and str(track.get('codec') or '').lower() in IMAGE_SUBTITLES


def lowest_position(image):
    """The lowest position subtitles of a kind show at, and Lower reaches while they play: image subtitles the
    whole range (mpv keeps a bitmap inside the picture), text and styled ones their own place (TEXT_LOWEST)."""
    return POSITION_MAX if image else TEXT_LOWEST


def subtitle_position(position, in_bars, image):
    """Effective sub-pos: the viewer's position, no lower than the kind's lowest (lowest_position), plus
    BARS_OFFSET for an image subtitle when "In black bars" is on (mpv shifts bitmaps by sub-pos; libass cuts text
    and styled subtitles off below their place, so In black bars uses margins for them instead)."""
    return clamp(min(position, lowest_position(image)) + (BARS_OFFSET if in_bars and image else 0), 0, 150)


SUB_MARGIN_Y = 34     # mpv's default sub-margin-y: scaled px of a 720 px tall window
ASS_SUBTITLES = frozenset({'ass', 'ssa'})
# libass moves a styled (ASS) subtitle by sub-pos % of its frame less the style's vertical
# margin (measured: 70-71 px per 10 % of a 720 px frame, one line or three); the lift below
# counts on 90 % of the frame, so a margin up to a tenth of it still clears the console.
ASS_SHIFT = 0.9


def subtitle_kind(track):
    """'image' (PGS, VobSub: bitmaps on the picture), 'ass' (styled: placed by the script) or
    'text' (plain: placed by mpv's own margin), for the chrome's lift (lifted_subtitles)."""
    if is_image_subtitle(track):
        return 'image'
    return 'ass' if str((track or {}).get('codec') or '').lower() in ASS_SUBTITLES else 'text'


def lifted_subtitles(position, in_bars, kind, lift, height, top=0.0, bottom=0.0):
    """mpv's sub-pos and sub-margin-y for the main subtitles: the viewer's position (subtitle_position), moved up
    clear of ``lift`` px of chrome along the bottom of a window ``height`` px tall whose
    picture leaves ``top`` and ``bottom`` px of black bars (osd-dimensions' margins), all in
    the same pixels. Measured on the bundled mpv (local-player-design 11.19):
    - plain text sits sub-margin-y above the window's bottom (sub-use-margins, mpv's
      default), in scaled px of a 720 px window: the margin grows by the lift;
    - styled (ASS) subtitles sit in the picture, or in the window with In black bars
      (sub-ass-force-margins), and move by sub-pos (ASS_SHIFT);
    - image subtitles move by sub-pos % of the picture's height, In black bars puts them
      BARS_OFFSET % lower, but mpv keeps a bitmap inside the picture: one can reach the
      picture's bottom edge, never the bar below it. Chrome within that bar changes nothing;
      chrome over the picture raises them by its part over the picture, from 100 (an offset
      or a position past 100 would only push them against the edge, into the chrome).
    Nothing moves while the chrome is hidden (lift 0)."""
    base = subtitle_position(position, in_bars, kind == 'image')
    margin = SUB_MARGIN_Y
    if lift <= 0 or height <= 0:
        return {'sub-pos': base, 'sub-margin-y': margin}
    picture = max(1.0, height - top - bottom)
    if kind == 'text':
        margin = SUB_MARGIN_Y + math.ceil(lift * 720 / height)
        return {'sub-pos': base, 'sub-margin-y': margin}
    if kind == 'ass':
        frame, gap = (height, 0.0) if in_bars else (picture, bottom)
        over, span = lift - gap, ASS_SHIFT * frame
    else:
        over, span = lift - bottom, picture
        if over > 0:
            base = min(base, 100)
    raise_by = math.ceil(100 * over / span) if over > 0 else 0
    return {'sub-pos': clamp(base - raise_by, 0, 150), 'sub-margin-y': margin}


def secondary_choices(tracks, primary=None):
    """Subtitle track ids for the second subtitles: text first, then image tracks; mpv
    draws both at the top (secondary-sub-pos 0 moves a bitmap up to the picture's top edge
    whatever its authored place: tests/test_subtitles_console_mpv.py); never the primary (mpv
    refuses a track that is already shown)."""
    subs = [t for t in tracks or () if t.get('type') == 'sub' and t.get('id') != primary]
    return [t['id'] for t in subs if not is_image_subtitle(t)] + [t['id'] for t in subs if is_image_subtitle(t)]


def next_choice(choices, current):
    """Off → each choice → Off."""
    cycle = ['no', *choices]
    index = cycle.index(current) if current in cycle else 0
    return cycle[(index + 1) % len(cycle)]


def is_hdr(params, dolby_vision_profile=None):
    return bool(dolby_vision_profile) or str((params or {}).get('gamma') or '') in HDR_TRANSFERS


def timestamp(seconds):
    """1-02-03.456 (no colons: the name must be valid on Windows)."""
    millis = max(0, int(round((seconds or 0) * 1000)))
    hours, rest = divmod(millis, 3600_000)
    minutes, rest = divmod(rest, 60_000)
    return f'{hours}-{minutes:02d}-{rest // 1000:02d}.{rest % 1000:03d}'


def precise(seconds):
    """0:12.345 / 1:02:03.456 for the OSD."""
    millis = max(0, int(round((seconds or 0) * 1000)))
    hours, rest = divmod(millis, 3600_000)
    minutes, rest = divmod(rest, 60_000)
    clock = f'{hours}:{minutes:02d}' if hours else f'{minutes}'
    return f'{clock}:{rest // 1000:02d}.{rest % 1000:03d}'


STEM_LIMIT = 120   # characters of the video's name kept in a screenshot name
PATH_LIMIT = 259   # MAX_PATH without the terminator: long paths are off by default


def screenshot_path(folder, source, seconds, extension='jpg', taken=(), name=None, kinds=('',)):
    """<folder>/<stem> h-mm-ss.mmm.<ext>, numbered when that name exists or is
    ``taken`` (shots still being written: mpv saves them asynchronously). The
    stem is cut so the name stays short and the path within MAX_PATH. ``name``
    replaces the source's stem (a stream's file-safe name, local_media.stream_name).
    ``kinds``: one name per kind, the kind after the time (PAIR_KINDS), numbered together
    so the names of a pair keep one base; the path for the single default kind, else a tuple.
    None when the folder's path leaves no room for a name within MAX_PATH."""
    folder = Path(folder)
    taken = {os.path.normcase(str(p)) for p in taken}
    source = Path(str(source)) if source else None
    # A disc folder keeps its whole name (dots are part of it, not an extension).
    whole = name or ((source.name if source.is_dir() else source.stem) if source else 'Screenshot')
    longest = max(len(kind) for kind in kinds)

    def named(number):
        """The paths numbered ``number``, the stem cut to the room that number leaves; None for no room."""
        suffix = '' if number == 1 else f' ({number})'
        room = min(STEM_LIMIT,
                   PATH_LIMIT - len(str(folder)) - 1 - len(f' {timestamp(seconds)}{suffix}{"x" * longest}.{extension}'))
        if room < 1:
            return None
        numbered = f'{whole[:room].rstrip() or "Screenshot"[:room]} {timestamp(seconds)}{suffix}'
        return tuple(folder / f'{numbered}{kind}.{extension}' for kind in kinds)

    number = 1
    paths = named(number)
    while paths is not None and any(path.exists() or os.path.normcase(str(path)) in taken for path in paths):
        number += 1
        paths = named(number)
    if paths is None:
        return None
    return paths[0] if tuple(kinds) == ('',) else paths


# The original/processed pair (local_view.ViewFeature.screenshot_pair): one base, the kind last.
PAIR_KINDS = (' original', ' processed')


def screenshot_pair_paths(folder, source, seconds, extension='png', taken=(), name=None):
    """(original, processed): '<stem> h-mm-ss.mmm original.png' and '… processed.png'; None as
    screenshot_path."""
    return screenshot_path(folder, source, seconds, extension, taken, name, PAIR_KINDS)


def loop_range(a, b, duration):
    """Seek-bar fractions of the A-B loop: (a, b), or a thin mark at A while B is unset."""
    if not duration or duration <= 0 or a is None:
        return None
    start = clamp(a / duration, 0.0, 1.0)
    end = clamp(b / duration, 0.0, 1.0) if b is not None else min(1.0, start + 0.004)
    return (min(start, end), max(start, end))
