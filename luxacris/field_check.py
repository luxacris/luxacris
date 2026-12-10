# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Deinterlacing Auto's look at the picture: are frames marked interlaced really interlaced?

mpv's `deinterlace=auto` goes by the frames' flag. Films on 1080i25 Blu-rays (progressive pictures
carried as fields, "PsF") and some encodes are marked interlaced while every picture is progressive;
deinterlacing them makes two near-identical pictures of each frame (50 a second for 25). So once mpv
reports that it deinterlaces a file under Auto, the player checks the picture itself:

- a helper mpv with no window and no sound (`--vo=null`, `--audio=no`, software decoding, as fast as
  it decodes: `--untimed`, below-normal priority) decodes FRAMES frames from each of the SAMPLES
  positions spread over the file (a playlist of the same file, one start each) through FFmpeg's
  `idet` filter, whose summary per entry (its multi-frame detection: TFF, BFF, progressive,
  undetermined) mpv logs at `ffmpeg=v`;
- `decide` sums the entries: clearly progressive when at least MIN_PROGRESSIVE frames were found
  progressive and no more than INTERLACED_SHARE of the decided frames interlaced; interlaced when more
  were; otherwise (too little motion to tell, the helper failed or took too long) it cannot tell.
- An interlaced picture is film in 3:2 pulldown (23.976 film frames carried as 29.97 interlaced
  frames, `Verdict.film`) when at least MIN_FILM_PLACES places show the pulldown, in one field order,
  and every other place is too still to tell (`Counts.other`). A place shows the pulldown by its
  repeated fields (`idet` at REPEAT_THRESHOLD, each frame's reading logged: at least MIN_REPEATS
  repeated top fields and as many bottom ones, at least IN_CADENCE_SHARE of them in the 3:2 cadence:
  each field's repeats on two adjacent frames of each five, one break allowed, a cut) or, in slow
  motion, where noise hides them, by its cadence: at least CADENCE_SHARE of its frames read interlaced
  by idet's single-frame detection (and at least MIN_COMBED) fall on two adjacent frames of each five,
  the pulldown's two frames that mix two film frames' fields. A place that reads at least MIN_COMBED frames
  progressive (progressive video or soft telecine beside the film, or a 30p part within it), a place that shows the
  pulldown in both field orders (MIN_OTHER_ORDER frames in the other), a place whose frames come at uneven times
  (MIN_EARLY frames early on 29.97 a second: the player's film filters would drop them), or a place that does not
  show it and reads at least MIN_COMBED frames interlaced (interlaced video, or fields repeated out of the 3:2
  cadence: 3:3, 2:2:3:2:3, or 3:2 broken by cuts every few frames) keeps the picture from film
  (`Verdict.film_refused` says why).
- idet reads whole frames, so interlaced motion in part of the picture beside the film (a 60i ticker over it,
  video held for fields in the 3:2 cadence) reads as film to it. A picture its places read as film is checked
  once more (`match_arguments`): the same places through FFmpeg's field matching, in the field order idet read,
  which warns of each frame it leaves combed; a place with at least MATCH_COMBED_SHARE of its frames left combed
  keeps the picture from film too (`matched_verdict`). The player then restores its film frames (player_rate).

Only a clearly progressive picture is left progressive; anything else stays deinterlaced (the
player's `deinterlace=auto`), but for film in 3:2 pulldown. Undetermined frames (still or nearly still
pictures) count for neither. A file of which any sampled part is interlaced without the pulldown (a film
with interlaced passages) is deinterlaced whole; a part between the samples is not seen.
"""
from dataclasses import dataclass, field, replace
import logging
import os
import re
import time

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

log = logging.getLogger(__name__)

# Where the samples start, as shares of the duration, and how many frames each decodes.
SAMPLES = (0.05, 0.23, 0.41, 0.59, 0.77, 0.95)
FRAMES = 60
SKIP = 6                     # frames left out at each start: idet misreads the first ones after a seek
MIN_PROGRESSIVE = 100        # frames found progressive before a picture counts as progressive
INTERLACED_SHARE = 0.01      # at most this share of the decided frames may read interlaced
# 3:2 pulldown: idet's repeat threshold (its default 3 misses the repeated fields in slow motion), the repeated
# top and bottom fields a place needs to show the pulldown (of about 12 each in 60 frames), the frames idet reads
# interlaced in a place that shows no pulldown before it counts as interlaced (and progressive in any place before
# it counts as progressive), and the places that must show it
REPEAT_THRESHOLD = 1.5
MIN_REPEATS = 4
MIN_COMBED = 12
MIN_FILM_PLACES = 2
# Of a place that shows the pulldown, the frames idet's multi-frame detection reads in the other field order before
# the place has both (measured: film 0 in every place; a field order changing within each place 10); and of any
# place, the frames early on 29.97 a second before its frame times are uneven (measured: film 0 in every place;
# times jittered by up to 18 ms 1 or 2 a place)
MIN_OTHER_ORDER = 4
MIN_EARLY = 2
PULLDOWN_STEPS = (1001 / 30000, 1 / 30)     # a frame's time at the pulldown's rates, 29.97 and 30 a second
# The film filters time the first frame this much after its place on the rate's grid, and each later frame its own
# step after it (player_rate.film_times): a frame up to half a frame's time early, or this much less late, keeps its
# place, and the file's last frame is passed by the rate step
FILM_LEAD = 0.002
CADENCE_SHARE = 0.9          # of a place's frames read interlaced, on the pulldown's two mixed frames of each five
IN_CADENCE_SHARE = 0.8       # of a place's repeated fields, in the 3:2 cadence (measured: 0.85 to 1, other cadences
#                              0.57 to 0.69)
# Of a place's frames, the share field matching may leave combed in a picture that is film (measured on the check's
# places of 62 frames: film at most 3 %, with grain at 480 lines; a 60i strip shown over film 20 % of the time 19 to
# 23 %, 30 % of the time 32 %; video held for fields in the 3:2 cadence 48 %; 60i tickers over film 98 to 100 %)
MATCH_COMBED_SHARE = 0.15
TIMEOUT_MS = 30000           # the helper is given up after this long (each run): Auto keeps deinterlacing
BELOW_NORMAL_PRIORITY_CLASS = 0x4000
# Off in tests unless a test enables it (tests/conftest.py): no helper mpv. Off, no file is checked
# and Auto deinterlaces whatever mpv finds marked interlaced, as for a stream.
ENABLED = True

# The helper decodes and analyses only: no window, no sound, no subtitles, no scripts, no
# config, no OSD, nothing of the user's (crop_check's helper too).
HELPER_BASE = (
    '--no-config', '--load-scripts=no', '--osc=no', '--ytdl=no', '--idle=no', '--force-window=no',
    '--vo=null', '--audio=no', '--sid=no', '--sub-auto=no', '--audio-file-auto=no', '--cover-art-auto=no',
    '--hwdec=no', '--untimed', '--hr-seek=no', '--cache=no', '--demuxer-readahead-secs=0',
    '--input-default-bindings=no', '--input-terminal=no', '--media-controls=no', '--stop-screensaver=no',
    '--terminal=yes')
# mpv prints errors and FFmpeg's verbose lines (idet's summary, and each frame's single-frame and repeated-field
# readings).
HELPER_ARGUMENTS = (*HELPER_BASE, '--msg-level=all=error,ffmpeg=v',
                    f'--vf=lavfi=[trim=start_frame={SKIP},idet=rep_thres={REPEAT_THRESHOLD:g},'
                    'metadata=mode=print:key=lavfi.idet.single.current_frame,'
                    'metadata=mode=print:key=lavfi.idet.repeated.current_frame]', f'--frames={FRAMES}')

# The film check's second run (match_arguments): field matching's warnings (one per frame it leaves combed), and
# idet's summary, which ends each entry's lines
MATCH_ARGUMENTS = (*HELPER_BASE, '--msg-level=all=error,ffmpeg=v', f'--frames={FRAMES}')
_STILL_COMBED = re.compile(r'Frame #\d+ at \S+ is still interlaced')

# idet's summary of an entry: its repeated fields, single-frame and multi-frame detection, in that order
_REPEATED = re.compile(r'Repeated Fields: Neither:\s*(\d+)\s+Top:\s*(\d+)\s+Bottom:\s*(\d+)')
_SINGLE = re.compile(r'Single frame detection: TFF:\s*(\d+)\s+BFF:\s*(\d+)\s+Progressive:\s*(\d+)\s+'
                     r'Undetermined:\s*(\d+)')
_SUMMARY = re.compile(r'Multi frame detection: TFF:\s*(\d+)\s+BFF:\s*(\d+)\s+Progressive:\s*(\d+)\s+'
                      r'Undetermined:\s*(\d+)')
# each frame's single-frame reading (tff, bff, progressive, undetermined) and repeated-field reading (neither, top,
# bottom), before its entry's summary
_FRAME = re.compile(r'lavfi\.idet\.single\.current_frame=(\w+)')
_FRAME_REPEATED = re.compile(r'lavfi\.idet\.repeated\.current_frame=(\w+)')
# each frame's time, on the line before its single-frame reading
_FRAME_TIME = re.compile(r'pts_time:(\S+)\s*\n[^\n]*lavfi\.idet\.single\.current_frame=')


def cadence(readings):
    """Of the frames read interlaced (`readings`: each frame's single-frame reading, in order), the most that fall on
    two adjacent frames of each five."""
    per = [0] * 5
    for index, reading in enumerate(readings):
        if reading in ('tff', 'bff'):
            per[index % 5] += 1
    return max(per[r] + per[(r + 1) % 5] for r in range(5))


def in_cadence(readings):
    """Of the repeated fields (`readings`: each frame's repeated-field reading, in order), the most that sit in the 3:2
    cadence: each field's repeats on two adjacent frames of each five (one in live action; held drawings repeat a
    field next to it), before and after one break (a cut in mid-cadence)."""
    marks = [(index, reading) for index, reading in enumerate(readings) if reading in ('top', 'bottom')]

    def run(part):
        total = 0
        for field in ('top', 'bottom'):
            per = [0] * 5
            for index, reading in part:
                if reading == field:
                    per[index % 5] += 1
            total += max(per[r] + per[(r + 1) % 5] for r in range(5))
        return total
    return max(run(marks[:split]) + run(marks[split:]) for split in range(len(marks) + 1))


def early(times):
    """Of a place's frames (`times`: their times in seconds, in order), those that come no later than the frame
    before on an even 29.97 a second from a frame of the place, FILM_LEAD after it: the frames the player's film filters
    drop, as they give each frame time one frame from the first they get (player_rate.film_filter), which may be any
    frame (the file's first, the first after a seek). The most from the first frame of each of the place's phases on
    the grid (a frame within FILM_LEAD of a phase tried counts the same but for its time's rounding). Counted at the
    pulldown's rates only: the middle step or the mean one within 2 % of one of PULLDOWN_STEPS (times that alternate
    around the rate, as 14 and 52 ms, have a middle step of neither); a missing frame leaves a frame time empty, and
    counts for nothing."""
    steps = sorted(b - a for a, b in zip(times, times[1:]))
    if not steps:
        return 0
    middle, mean = steps[len(steps) // 2], (times[-1] - times[0]) / len(steps)
    if not any(abs(value / step - 1) < 0.02 for value in (middle, mean) for step in PULLDOWN_STEPS):
        return 0
    most, phases = 0, []
    for start in times:
        phase = (start - times[0]) % PULLDOWN_STEPS[0]
        if any(min(abs(phase - p), PULLDOWN_STEPS[0] - abs(phase - p)) < FILM_LEAD for p in phases):
            continue
        phases.append(phase)
        count, slot = 0, round((times[0] - start + FILM_LEAD) / PULLDOWN_STEPS[0])
        for time_ in times[1:]:
            this = round((time_ - start + FILM_LEAD) / PULLDOWN_STEPS[0])
            if this <= slot:
                count += 1
            slot = max(slot, this)
        most = max(most, count)
    return most


def _times(text):
    times = []
    for value in _FRAME_TIME.findall(text):
        try:
            times.append(float(value))
        except ValueError:          # NOPTS: a frame without a time
            pass
    return times


# Counts.other of fields repeated, top and bottom, out of the 3:2 cadence (3:3, 2:2:3:2:3, 3:2 broken by cuts every
# few frames)
OTHER_CADENCE = 'repeats fields out of the 3:2 cadence'


@dataclass(frozen=True)
class Counts:
    """idet's counts for a place (or summed): its multi-frame detection (tff, bff, progressive, undetermined), the
    frames its single-frame detection read interlaced (`combed`), the repeated top and bottom fields, the most of
    the frames read interlaced on two adjacent frames of each five (`cadence`), of the repeated fields in the 3:2
    cadence (`in_cadence`), and the frames early on 29.97 a second (`early`)."""
    tff: int = 0
    bff: int = 0
    progressive: int = 0
    undetermined: int = 0
    combed: int = 0
    top_repeated: int = 0
    bottom_repeated: int = 0
    cadence: int = 0
    in_cadence: int = 0
    early: int = 0

    @property
    def interlaced(self):
        return self.tff + self.bff

    @property
    def frames(self):
        return self.interlaced + self.progressive + self.undetermined

    @property
    def pulldown(self):
        """The place shows 3:2 pulldown: its repeated fields, top and bottom, in the cadence, or its cadence."""
        repeats = self.top_repeated + self.bottom_repeated
        return ((self.top_repeated >= MIN_REPEATS and self.bottom_repeated >= MIN_REPEATS
                 and self.in_cadence >= IN_CADENCE_SHARE * repeats) or self.cadenced)

    @property
    def cadenced(self):
        """The frames read interlaced fall on the pulldown's two mixed frames of each five (slow motion)."""
        return self.combed >= MIN_COMBED and self.cadence >= CADENCE_SHARE * self.combed

    @property
    def other(self):
        """What else than 3:2 pulldown the place shows ('' when it shows the pulldown, in one field order, or is
        too still to tell): for the status, why the picture is not film ('is progressive video')."""
        if self.progressive >= MIN_COMBED:
            return 'is progressive video'
        if self.early >= MIN_EARLY:
            return 'has uneven frame times'
        if self.pulldown:
            return 'has both field orders' if min(self.tff, self.bff) >= MIN_OTHER_ORDER else ''
        if self.combed < MIN_COMBED:
            return ''
        if min(self.top_repeated, self.bottom_repeated) >= MIN_REPEATS:
            return OTHER_CADENCE
        return 'is interlaced video'

    @property
    def field_order(self):
        return 'bff' if self.bff > self.tff else 'tff'

    def __add__(self, other):
        return Counts(self.tff + other.tff, self.bff + other.bff, self.progressive + other.progressive,
                      self.undetermined + other.undetermined, self.combed + other.combed,
                      self.top_repeated + other.top_repeated, self.bottom_repeated + other.bottom_repeated,
                      self.cadence + other.cadence, self.in_cadence + other.in_cadence, self.early + other.early)


@dataclass(frozen=True)
class Verdict:
    """progressive: True (clearly progressive: leave it), False (interlaced), None (cannot tell); film: an interlaced
    picture that is film in 3:2 pulldown (film_places: the places that showed the pulldown; film_refused: why a
    picture whose places showed it is not film)."""
    progressive: bool | None
    counts: Counts
    samples: int = 0
    reason: str = ''         # why it cannot tell (progressive None)
    seconds: float = 0.0
    film: bool = False
    film_places: int = 0
    film_refused: str = ''

    @property
    def field_order(self):
        """'tff' or 'bff': the order idet read most (its multi-frame detection), for the film's field matching."""
        return 'bff' if self.counts.bff > self.counts.tff else 'tff'

    def summary(self):
        """For the Playback log: '360 frames from 6 places: 352 progressive, 0 interlaced, 8 undetermined'; for film
        in 3:2 pulldown '…, 1 undetermined; 3:2 pulldown in 6 places'; where places showed it but the picture is not
        film '…; 3:2 pulldown in 4 places, not film: a place is progressive video'; where fields repeat out of the
        3:2 cadence only '…; not film: a place repeats fields out of the 3:2 cadence'."""
        c = self.counts
        if not self.samples:
            return self.reason or 'nothing was checked'
        places = f'{self.film_places} place{"s" if self.film_places != 1 else ""}'
        shown = f'3:2 pulldown in {places}, ' if self.film_places else ''
        return (f'{c.frames} frames from {self.samples} places: {c.progressive} progressive, '
                f'{c.interlaced} interlaced, {c.undetermined} undetermined'
                + (f'; 3:2 pulldown in {places}' if self.film else '')
                + (f'; {shown}not film: {self.film_refused}' if self.film_refused else ''))


def _last(pattern, text):
    match = None
    for match in pattern.finditer(text):
        pass
    return tuple(map(int, match.groups())) if match else None


def parse(text):
    """idet's summaries in mpv's output, one Counts per playlist entry that decoded frames, in order (mpv also
    builds and drops an empty filter graph per entry: its summary is all 0). An entry's frame readings (each after
    the frame's time), then its repeated-field and single-frame lines come before its multi-frame line."""
    text, counts, start = text or '', [], 0
    for match in _SUMMARY.finditer(text):
        before = text[start:match.start()]
        start = match.end()
        multi = Counts(*map(int, match.groups()))
        if not multi.frames:
            continue
        repeated, single = _last(_REPEATED, before), _last(_SINGLE, before)
        counts.append(Counts(multi.tff, multi.bff, multi.progressive, multi.undetermined,
                             combed=single[0] + single[1] if single else 0,
                             top_repeated=repeated[1] if repeated else 0,
                             bottom_repeated=repeated[2] if repeated else 0,
                             cadence=cadence(_FRAME.findall(before)),
                             in_cadence=in_cadence(_FRAME_REPEATED.findall(before)),
                             early=early(_times(before))))
    return counts


def film_refusal(samples):
    """Why places that show 3:2 pulldown do not make the picture film ('' when they do): a place that shows something
    else, the places' field orders, or too few places. Where none shows it, a place that repeats fields out of the
    3:2 cadence ('' for plain interlaced video)."""
    shown = [place for place in samples if place.pulldown]
    if not shown:
        return f'a place {OTHER_CADENCE}' if any(place.other == OTHER_CADENCE for place in samples) else ''
    other = next((place.other for place in samples if place.other), '')
    if other:
        return f'a place {other}'
    if len({place.field_order for place in shown}) > 1:
        return 'the places have different field orders'
    if len(shown) < MIN_FILM_PLACES:
        return 'only 1 place shows it'
    return ''


def decide(samples, seconds=0.0, failure=''):
    """The verdict from the per-sample counts (the rule in the module docstring)."""
    if failure:
        return Verdict(None, sum(samples, Counts()), len(samples), failure, seconds)
    total = sum(samples, Counts())
    if not samples or not total.frames:
        return Verdict(None, total, len(samples), 'no frames were checked', seconds)
    decided = total.progressive + total.interlaced
    if total.interlaced > INTERLACED_SHARE * decided:
        places = sum(1 for place in samples if place.pulldown)
        refused = film_refusal(samples)
        return Verdict(False, total, len(samples), '', seconds, places > 0 and not refused, places, refused)
    if total.progressive >= MIN_PROGRESSIVE:
        return Verdict(True, total, len(samples), '', seconds)
    return Verdict(None, total, len(samples), 'too little motion to tell', seconds)


def conclude(samples, seconds=0.0, failure='', exit_code=0):
    """The helper's verdict: decide(), but a picture is left progressive, or found to be film in 3:2 pulldown,
    only on a whole check, every place read and mpv done with exit code 0 (None: it crashed or was stopped); else
    it cannot tell."""
    if not failure and not samples:
        failure = 'the check decoded no frames'
    verdict = decide(samples, seconds, failure)
    if not (verdict.progressive is True or verdict.film):
        return verdict
    if len(samples) != len(SAMPLES):
        return decide(samples, seconds, f'the check read {len(samples)} of {len(SAMPLES)} places')
    if exit_code != 0:
        return decide(samples, seconds, 'the check ended with an error'
                      + (f' (mpv exit code {exit_code})' if exit_code is not None else ''))
    return verdict


def match_arguments(path, order, vid=None, edition=None):
    """The second run's command line after the executable, for a picture its places read as film: the same places
    through field matching in the field order `order` ('tff' or 'bff'), with idet only to end each entry's lines."""
    return [*MATCH_ARGUMENTS, f'--vf=lavfi=[trim=start_frame={SKIP},idet,fieldmatch=order={order}:combmatch=full]',
            *places(path, vid, SAMPLES, edition)]


def matched(text):
    """(frames, frames left combed) per playlist entry of the second run that decoded frames, in order."""
    text, read, start = text or '', [], 0
    for match in _SUMMARY.finditer(text):
        before = text[start:match.start()]
        start = match.end()
        frames = Counts(*map(int, match.groups())).frames
        if frames:
            read.append((frames, len(_STILL_COMBED.findall(before))))
    return read


def match_refusal(read):
    """Why field matching keeps the picture from film ('' when it does not): a place with at least
    MATCH_COMBED_SHARE of its frames left combed."""
    for frames, left in read:
        if left >= MATCH_COMBED_SHARE * frames:
            return (f'a place has interlaced motion beside the film (field matching left {left} of its {frames} '
                    'frames combed)')
    return ''


def matched_verdict(film, text, seconds, failure='', exit_code=0):
    """(verdict, failure) of the second run for the film verdict `film`: still film on a whole run (every place read,
    mpv done with exit code 0) where no place has MATCH_COMBED_SHARE of its frames left combed; else not film,
    film_refused saying why. The failure ('' when the verdict holds for the session) goes to the player's log."""
    read = matched(text)
    if not failure and len(read) != len(SAMPLES):
        failure = f'the check read {len(read)} of {len(SAMPLES)} places'
    if not failure and exit_code != 0:
        failure = 'the check ended with an error' + (f' (mpv exit code {exit_code})' if exit_code is not None else '')
    refused = f'its field matching could not be checked: {failure}' if failure else match_refusal(read)
    return replace(film, seconds=seconds, film=not refused, film_refused=refused), failure


def _whole(value):
    return isinstance(value, int) and not isinstance(value, bool)


def places(path, vid=None, starts=SAMPLES, edition=None):
    """The helper's playlist: one entry per sample start (shares of the duration), of the video track `vid` and
    the edition `edition` (mpv's ids; None: mpv's default)."""
    entries = [f'--vid={int(vid)}'] if _whole(vid) else []
    entries += [f'--edition={int(edition)}'] if _whole(edition) else []
    for share in starts:
        entries += ['--{', f'--start={share * 100:g}%', str(path), '--}']
    return entries


def arguments(path, vid=None, starts=SAMPLES, edition=None):
    """The helper's command line after the executable."""
    return [*HELPER_ARGUMENTS, *places(path, vid, starts, edition)]


DRIVE_REMOTE = 4
EDL_HEADER = b'# mpv EDL v0'


def _drive_type(path):
    """GetDriveTypeW of the path's root (DRIVE_REMOTE for a network share), 0 when unknown."""
    if os.name != 'nt':
        return 0
    import ctypes
    root = os.path.splitdrive(os.path.abspath(path))[0]
    if not root:
        return 0
    root = root if root.endswith('\\') else root + '\\'
    try:
        return int(ctypes.windll.kernel32.GetDriveTypeW(root))
    except (OSError, AttributeError, ValueError):
        return 0


def unchecked_address(source):
    """Why `source` is not checked, as its address alone tells ('' where only the disk can: unchecked): not a
    plain local file path (a stream, an edit list's or a lavf address), or a file on a share."""
    if not source or '://' in source or source.startswith(('edl:', 'av:', 'lavf:')):
        return 'not a file on this PC'
    # A share first: asking whether the file is there would already go over the network.
    return 'a network drive' if str(source).startswith(('\\\\', '//')) else ''


def unchecked(source):
    """Why `source` is not checked ('' when it is): only a plain local file mpv plays itself, on this
    PC's own drives (a network share would be read twice over the network while it plays); not an edit list
    (mpv's EDL file, parts of other files). Its address first (unchecked_address), then the disk."""
    reason = unchecked_address(source)
    if reason:
        return reason
    if _drive_type(source) == DRIVE_REMOTE:
        return 'a network drive'
    try:
        if not os.path.isfile(source):
            return 'not a file on this PC'
        with open(source, 'rb') as file:
            if file.read(len(EDL_HEADER) + 3).lstrip(b'\xef\xbb\xbf').startswith(EDL_HEADER):
                return 'an edit list'
    except (OSError, ValueError):
        return 'not a file on this PC'
    return ''


def checkable(source):
    """The check runs for `source` (field_check on and nothing in unchecked's way)."""
    return ENABLED and not unchecked(source)


def file_key(path):
    """(path, size, mtime) of a file, None if it cannot be read: a verdict holds for one file's content."""
    try:
        stat = os.stat(path)
    except (OSError, ValueError):
        return None
    return (os.path.normcase(os.path.abspath(path)), stat.st_size, stat.st_mtime_ns)


@dataclass
class Video:
    """A video as the window's open decides it (player_source.opened_video; an entry of a page's playlist:
    page_playlist): the picture size and the shots of local_view's session are its own. ``key``, what two opens of one
    video share: a file's (path, size, time) as its open read it (written since, it is another video), a YouTube
    video's id, another address as it is. ``auto_cannot``: why Auto crop's check cannot look at it ('' where it can)."""
    key: object
    auto_cannot: str = field(default='', compare=False)


def file_video(path, disc=False):
    """A local file's or a disc's Video, read from the disk: on an open's own thread only (design 11.34). A disc, or a
    file whose size cannot be read, by its path alone."""
    path = os.fspath(path)
    key = None if disc else file_key(path)
    return Video(key or (os.path.normcase(os.path.abspath(path)), None, None), 'a disc' if disc else unchecked(path))


class HelperCheck(QObject):
    """A helper mpv's look at a file off the playback path, one check at a time: start(path) runs the
    helper; finished(key, verdict) when it is done. cancel() stops it (a new file, the file closed, the
    choice that asked for it changed): nothing is emitted then. Each check gives NAME (its lines in the
    player's log), TIMEOUT_MS, CACHE (its verdicts of this session, by file_key, video track and edition: the
    same file opened again is not decoded again), arguments(path, vid, edition) (the helper's command line after
    the executable) and verdict(text, seconds, failure, exit_code): (the verdict from mpv's output, why it could
    not tell or '' for a verdict kept for the session). follow_up(verdict): the command line of another run of the
    same check before the verdict is out (None: it is out); verdict() then reads that run's output. FieldCheck and
    crop_check.CropCheck."""
    finished = Signal(object, object)
    NAME = 'helper check'
    TIMEOUT_MS = TIMEOUT_MS
    CACHE = {}

    def __init__(self, parent=None, executable=None):
        super().__init__(parent)
        self.executable = executable
        self.process = None
        self.key = None
        self._executable = None
        self.asked = None        # (path, vid, edition) of the check under way
        self._started = 0.0
        self._output = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._timeout)

    @property
    def running(self):
        """A check was started and its verdict is not out yet (a remembered one comes on the next turn)."""
        return self.key is not None

    def start(self, path, vid=None, edition=None):
        """Check `path` (its video track `vid` and edition `edition`, mpv's ids; None: mpv's default); a verdict
        this session already has is emitted on the next turn without decoding again."""
        self.cancel()
        key = file_key(path)
        key = None if key is None else (*key, vid, edition)
        if key is None:
            return False
        self.key = key
        known = self.CACHE.get(key)
        if known is not None:
            QTimer.singleShot(0, self, lambda: self.key == key and self._emit(known))
            return True
        executable, failure = self.executable, 'mpv was not found for the check'
        if not executable:
            from .config import MissingOverride, executable as find
            try:
                executable = find('mpv')
            except MissingOverride as exc:      # LUXACRIS_MPV names no file: no other mpv in its place
                executable, failure = None, str(exc)
        if not executable:
            QTimer.singleShot(0, self, lambda: self.key == key and self._emit(self.verdict('', 0.0, failure, None)[0]))
            return True
        self._executable, self.asked = executable, (path, vid, edition)
        self._started = time.monotonic()
        self._run(self.arguments(path, vid, edition))
        return True

    def follow_up(self, verdict):
        return None

    def _run(self, arguments):
        """The helper mpv with `arguments`: its output gathered, given up after TIMEOUT_MS."""
        process = self.process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._done)
        process.errorOccurred.connect(self._error)
        process.started.connect(self._lower_priority)
        self._output = []
        process.start(self._executable, arguments)
        self._timer.start(self.TIMEOUT_MS)

    def cancel(self):
        self.key = None
        self._stop_process()

    def _stop_process(self):
        self._timer.stop()
        process, self.process = self.process, None
        if process is not None:
            for signal in (process.readyReadStandardOutput, process.finished, process.errorOccurred,
                           process.started):
                try:
                    signal.disconnect()
                except (RuntimeError, TypeError):
                    pass
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
                process.waitForFinished(1000)
            process.deleteLater()

    def _lower_priority(self):
        """The check must never take time from the playing video, nor outlive the player (child_jobs)."""
        if os.name != 'nt' or self.process is None:
            return
        from . import child_jobs
        child_jobs.contain_mpv(self.process.processId())
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x0200, False, int(self.process.processId()))   # PROCESS_SET_INFORMATION
        if handle:
            kernel.SetPriorityClass(handle, BELOW_NORMAL_PRIORITY_CLASS)
            kernel.CloseHandle(handle)

    def _read(self):
        if self.process is not None:
            self._output.append(bytes(self.process.readAllStandardOutput()).decode('utf-8', 'replace'))

    def _finish(self, failure=''):
        self._read()
        key, text = self.key, ''.join(self._output)
        seconds = time.monotonic() - self._started
        process = self.process
        normal = process is not None and process.exitStatus() == QProcess.ExitStatus.NormalExit
        verdict, failure = self.verdict(text, seconds, failure, process.exitCode() if normal else None)
        follow = None if failure else self.follow_up(verdict)
        if follow is not None:
            self._stop_process()
            self._run(follow)
            return
        self.cancel()
        if not failure:
            self.CACHE[key] = verdict
        if failure:
            # Into the owner's persistent log (the player's journal; luxacris.player_log), where a
            # failed check's evidence is looked for; a module logger of its own reaches no file.
            journal = getattr(self.parent(), 'journal', None)
            if journal is not None:
                from .player_log import scrub
                journal.info(scrub(f'{self.NAME}: {failure}; mpv said: {text[-400:]}'))
            else:
                log.info('%s: %s; mpv said: %s', self.NAME, failure, text[-400:])
        self.key = key
        self._emit(verdict)

    def arguments(self, path, vid=None, edition=None):
        raise NotImplementedError

    def verdict(self, text, seconds, failure, exit_code):
        raise NotImplementedError

    def _emit(self, verdict):
        key, self.key = self.key, None
        self.finished.emit(key, verdict)

    def _done(self, *_):
        if self.process is not None:
            self._finish()

    def _error(self, error):
        if self.process is not None and error == QProcess.ProcessError.FailedToStart:
            self._finish('the check could not start mpv')

    def _timeout(self):
        if self.process is not None:
            self._finish(f'the check took longer than {self.TIMEOUT_MS // 1000} s')


class FieldCheck(HelperCheck):
    """Deinterlacing Auto's check (the module's docstring): finished(key, Verdict). cancel(): a new file,
    the file closed, Deinterlacing Off. Verdicts follow the edition the load asked for. Once mpv names its
    default, name_default makes that edition's verdicts available under both names."""
    NAME = 'field check'
    CACHE = {}

    def __init__(self, parent=None, executable=None):
        super().__init__(parent, executable)
        self._film = None        # the first run's film verdict while its field matching is checked

    def cancel(self):
        super().cancel()
        self._film = None

    def arguments(self, path, vid=None, edition=None):
        return arguments(path, vid, edition=edition)

    def follow_up(self, verdict):
        """A picture its places read as film: the same places through field matching (match_arguments)."""
        if not verdict.film or self._film is not None:
            return None
        self._film = verdict
        path, vid, edition = self.asked
        return match_arguments(path, verdict.field_order, vid, edition)

    def verdict(self, text, seconds, failure, exit_code):
        if self._film is not None:
            return matched_verdict(self._film, text, seconds, failure, exit_code)
        verdict = conclude(parse(text), seconds, failure, exit_code)
        return verdict, (verdict.reason if verdict.progressive is None else '')

    @classmethod
    def remembered(cls, path, edition=None):
        """The file's progressive verdict for the edition the load asked for (None for mpv's default).
        At least one video track must have been checked there and all checked tracks must be progressive."""
        key = file_key(path) if path and checkable(path) else None
        if key is None:
            return None
        verdicts = [v for k, v in cls.CACHE.items() if k[:3] == key and k[4:] == (edition,)]
        return verdicts[0] if verdicts and all(v.progressive is True for v in verdicts) else None

    @classmethod
    def name_default(cls, path, edition):
        """Keep each track's verdict for mpv's default under both None and the id mpv reported for it."""
        key = file_key(path) if path and checkable(path) else None
        if key is None:
            return
        for track, verdict in list(cls.CACHE.items()):
            if track[:3] != key:
                continue
            if track[-1] is None:
                cls.CACHE.setdefault((*track[:-1], edition), verdict)
            elif track[-1] == edition:
                cls.CACHE.setdefault((*track[:-1], None), verdict)
