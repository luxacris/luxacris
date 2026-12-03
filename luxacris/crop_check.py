# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Picture size's Auto crop: the black bars encoded in the picture, found off the playback path.

FFmpeg's `cropdetect` in the playback chain would break zero-copy decoding (design 9.3), so the player looks
at the file as Deinterlacing Auto's check does (field_check): a helper mpv with no window and no sound
(`--vo=null`, `--audio=no`, software decoding, as fast as it decodes: `--untimed`, below-normal priority)
decodes FRAMES frames from the file's start (the opening) and from each of the SAMPLES places spread over the
file (a playlist of the same file, one start each, each from the keyframe at or before its share: mpv's seek)
through `cropdetect`, with the picture
unturned (`--video-rotate=no`: the bounds and the size are of the coded picture, as playback's video-params
name it), which logs, for every frame, its time and the bounds of what is not black in
the frames since the place's start (mpv logs them at `ffmpeg=v`; each place's `Playing:` line, and the
picture's coded size whenever it changes, `VO: [null] WxH`, at `cplayer=info`). A place whose frames are all
black shows no picture.

A check counts only where it read every place, each its own part of the file, and the picture's size at each:
each place's frames come after the place before's. A file the helper cannot seek in (no duration known to it, a
raw stream), or one with a keyframe for several places, reads one moment many times; nothing is cropped then. A
size named twice within a place (the picture's size changed there) is a size change, as is one between places.
The opening gives only the picture's size at the file's start (Verdict.opening; its bounds and times count for
nothing): mpv draws a file's first frames before the player hears their size, so a crop is kept with a file only
where it starts at the places' size (local_view).

`decide` takes the bounds of each place that shows a picture, against the picture's coded size (every place
read at that size):
- the crop is the union of the places' bounds, the widest picture seen: nothing any place showed is cut;
- top and bottom are cropped where their bars take at least MIN_BARS of the picture's height together, left
  and right where theirs take MIN_BARS of its width: a letterboxed film keeps its width (1:1 still where it
  was), a picture with bars on all four sides is cropped both ways, and thin edges stay;
- the bars must be the same (within TOLERANCE) at AGREE of the places that show a picture: where fewer reach
  the widest picture, its edges vary through the video (a film with IMAX scenes, text in a bar at some places)
  and nothing is cropped. A dark place may show less than the picture there; it counts against the crop;
- where the widest picture has no bars, the video has none where AGREE of those places show none either; where
  fewer do, its edges vary (a film with full-frame IMAX scenes);
- at least MIN_PLACES places must show a picture.
A scene between the places is not seen: a wider one that no place reached is cut, as is one at a place whose
keyframe lies more than FRAMES frames before its share (the place reads from that keyframe). Picture at an edge
as dark as cropdetect's limit (24 of 255 levels) at every place, and a small mark in a bar, are taken for bars.
"""
from dataclasses import dataclass
import math
import re

from . import field_check
from .field_check import HELPER_BASE, HelperCheck, unchecked

# Where the places start, as shares of the duration (before most end credits), and how many frames each decodes.
SAMPLES = (0.06, 0.15, 0.24, 0.33, 0.42, 0.51, 0.60, 0.69, 0.78, 0.87)
# The helper's starts: the opening (the file's start, read for the picture's size there alone), then the places.
STARTS = (0.0, *SAMPLES)
FRAMES = 24
MIN_PLACES = 5             # places that must show a picture
AGREE = 2 / 3              # the share of them whose bars must be the widest picture's
MIN_BARS = 0.01            # bars this share of the height (or width) or more are cropped
TOLERANCE = 0.005          # bars this share of the height (or width) apart are the same, at least TOLERANCE_PX
TOLERANCE_PX = 4
TIMEOUT_MS = 60000         # the helper is given up after this long: nothing is cropped
# Off in tests unless a test enables it (tests/conftest.py): no helper mpv. Off, no file is checked and
# Auto crop crops nothing, as for a stream.
ENABLED = True

# mpv prints errors, FFmpeg's verbose lines (cropdetect's) and the player core's (each place's `Playing:`).
HELPER_ARGUMENTS = (*HELPER_BASE, '--msg-level=all=error,ffmpeg=v,cplayer=info', '--video-rotate=no',
                    '--vf=lavfi=[cropdetect=reset_count=0:round=2]', f'--frames={FRAMES}')

_BOUNDS = re.compile(r'cropdetect\w*: x1:(-?\d+) x2:(-?\d+) y1:(-?\d+) y2:(-?\d+) .*? t:(\S+)')
_SIZE = re.compile(r'VO: \[[^\]]*\] (\d+)x(\d+)')

# Why nothing is cropped (Crop.reason), as the row and the message say it after 'Auto crop · '.
NO_BARS = 'no black bars'
CHANGING = "the picture's edges vary, not cropped"
SIZE_CHANGES = 'the picture size changes, not cropped'
TOO_DARK = 'too dark to tell'
OTHER_SIZE = 'checked at another picture size'
NO_SEEK = 'the check could not seek to separate places in this file'

# read's size of a place whose frames came at more than one picture size (no coded size is 0x0)
MIXED = (0, 0)


@dataclass(frozen=True)
class Crop:
    """`crop`: mpv's `video-crop` ('WxH+X+Y', coded pixels), '' for none; `reason`: why none ('' with a crop)."""
    crop: str = ''
    reason: str = ''


@dataclass(frozen=True)
class Verdict:
    """What the helper saw: `places`, the bounds (x1, x2, y1, y2) of what is not black at each place read,
    None where it was all black; `failure`: why it could not tell ('' for a whole check); `sizes`: the picture's
    coded size (w, h) at each place, MIXED where it changed within one; `opening`: its coded size at the file's
    start (MIXED where it changed within the opening's frames), None where it was not read."""
    places: tuple = ()
    failure: str = ''
    seconds: float = 0.0
    sizes: tuple = ()
    opening: tuple | None = None

    @property
    def size(self):
        """The picture's coded size (w, h) the places were read at, None where it changes through them (or is
        not known)."""
        sizes = set(self.sizes)
        return next(iter(sizes)) if len(sizes) == 1 and MIXED not in sizes else None

    def crop(self, width, height):
        """The Crop for the picture of `width` x `height` coded pixels (decide); none where the check failed, the
        picture's size changes through the places, or they were read at another size."""
        if self.failure:
            return Crop(reason=f'not checked: {self.failure}')
        if self.sizes and self.size is None:
            return Crop(reason=SIZE_CHANGES)
        if self.sizes and self.size != (width, height):
            return Crop(reason=OTHER_SIZE)
        return decide(self.places, width, height)

    def found(self):
        """The Crop at the size the places were read at (the Playback log's, whatever plays meanwhile)."""
        return self.crop(*self.size) if self.size else self.crop(None, None)

    def summary(self):
        """For the player's log: '10 places, 9 with a picture' or why it could not tell."""
        if self.failure:
            return self.failure
        shown = sum(place is not None for place in self.places)
        return f'{len(self.places)} places, {shown} with a picture'


def _time(text):
    """cropdetect's t: (seconds); nan where it is not a number."""
    try:
        return float(text)
    except ValueError:
        return math.nan


def read(text):
    """Each place in mpv's output, in order, as (bounds, first, last, size): a place starts at its `Playing:`
    line; its bounds are its last cropdetect line's (they cover all its frames), None where nothing but black
    was found (cropdetect's x2 before x1 or y2 before y1: a column or a row of what it counts as black may hold
    a small bright object that no row or column average reaches); first and last, its first and last frames'
    times (the file's, in seconds); size, the picture's coded size (w, h) mpv last named by the place's end,
    None before any, MIXED where it named more than one within the place (a change between places shows as places
    of two sizes). A place without a cropdetect line (no frame decoded) is left out."""
    places, current, size, named = [], None, None, set()
    for line in (text or '').splitlines():
        if line.startswith('Playing:'):
            if current is not None:
                places.append((*current, MIXED if len(named) > 1 else size))
            current, named = None, set()
            continue
        shape = _SIZE.match(line)
        if shape:
            size = (int(shape[1]), int(shape[2]))
            named.add(size)
            continue
        match = _BOUNDS.search(line)
        if match:
            x1, x2, y1, y2 = map(int, match.groups()[:4])
            time = _time(match[5])
            bounds = (x1, x2, y1, y2) if x2 >= x1 and y2 >= y1 else None
            current = (bounds, time if current is None else current[1], time)
    if current is not None:
        places.append((*current, MIXED if len(named) > 1 else size))
    return places


def parse(text):
    """Each place's bounds in mpv's output, in order (read)."""
    return [place[0] for place in read(text)]


def reached(places):
    """Whether each place of read() read its own part of the file: its frames' times rise, and its first comes
    after the place before's last (nan, a missing time, fails)."""
    last = -math.inf
    for _, first, end, _ in places:
        if not last < first <= end:
            return False
        last = end
    return True


def _span(low, high, size):
    """[start, end) of the bounds low..high (inclusive) widened to even pixels, within size."""
    start = low // 2 * 2
    end = min(size, (high + 2) // 2 * 2)
    return start, end - start


def decide(places, width, height):
    """The Crop from the places' bounds (the rule in the module's docstring)."""
    shown = [place for place in places if place is not None]
    if len(shown) < MIN_PLACES:
        return Crop(reason=TOO_DARK)
    if not (width and height) or any(x1 < 0 or y1 < 0 or x2 >= width or y2 >= height for x1, x2, y1, y2 in shown):
        return Crop(reason=OTHER_SIZE)

    def bars(x1, x2, y1, y2):
        """Whether bounds leave bars to crop: (top and bottom, left and right)."""
        return y1 + (height - 1 - y2) >= MIN_BARS * height, x1 + (width - 1 - x2) >= MIN_BARS * width
    x1, x2 = min(p[0] for p in shown), max(p[1] for p in shown)
    y1, y2 = min(p[2] for p in shown), max(p[3] for p in shown)
    rows, columns = bars(x1, x2, y1, y2)
    if not (rows or columns):
        plain = sum(not any(bars(*place)) for place in shown)
        return Crop(reason=NO_BARS if plain >= AGREE * len(shown) else CHANGING)
    near_h, near_w = max(TOLERANCE_PX, TOLERANCE * height), max(TOLERANCE_PX, TOLERANCE * width)

    def agrees(place):
        px1, px2, py1, py2 = place
        return ((not rows or (py1 - y1 <= near_h and y2 - py2 <= near_h))
                and (not columns or (px1 - x1 <= near_w and x2 - px2 <= near_w)))
    if sum(map(agrees, shown)) < AGREE * len(shown):
        return Crop(reason=CHANGING)
    y, h = _span(y1, y2, height) if rows else (0, height)
    x, w = _span(x1, x2, width) if columns else (0, width)
    return Crop(f'{w}x{h}+{x}+{y}')


def arguments(path, vid=None, starts=STARTS, edition=None):
    """The helper's command line after the executable."""
    return [*HELPER_ARGUMENTS, *field_check.places(path, vid, starts, edition)]


class CropCheck(HelperCheck):
    """Auto crop's check (the module's docstring): finished(key, Verdict). cancel(): a new file or edition, the
    file closed, Auto crop left, the player closed."""
    NAME = 'crop check'
    TIMEOUT_MS = TIMEOUT_MS
    CACHE = {}

    def arguments(self, path, vid=None, edition=None):
        return arguments(path, vid, edition=edition)

    def verdict(self, text, seconds, failure, exit_code):
        """A Verdict on a whole check only: the opening and every place read, mpv done with exit code 0 (None: it
        crashed or was stopped), each place its own part of the file (reached; the opening's frames may reach
        into the first place's), the picture's size known at each place and at the opening."""
        everything = read(text)
        opening, places = (everything[0], everything[1:]) if everything else (None, [])
        if not failure and len(everything) != len(STARTS):
            failure = (f'the check read {len(everything)} of {len(STARTS)} parts of the file (its start and '
                       f'{len(SAMPLES)} places)' if everything else 'the check decoded no frames')
        if not failure and exit_code != 0:
            failure = 'the check ended with an error' + (f' (mpv exit code {exit_code})'
                                                         if exit_code is not None else '')
        if not failure and not reached(places):
            failure = NO_SEEK
        if not failure and any(place[3] is None for place in everything):
            failure = 'the check could not read the picture size'
        return Verdict(tuple(place[0] for place in places), failure, seconds,
                       tuple(place[3] for place in places), opening[3] if opening else None), failure
