# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The video's picture rate (PlayerWindow.picture_rate): one rate, after deinterlacing, for Motion,
Dithering and Refresh rate; and Deinterlacing Auto's check of the picture (luxacris.field_check), which
leaves a clearly progressive picture marked interlaced progressive. Routine: no mpv, no helper, a fake
display-mode API (nothing changes the real display)."""
from dataclasses import astuple, replace
import math
import time
import types

import pytest
from PySide6.QtCore import QProcess
from PySide6.QtTest import QTest

from luxacris import field_check, local_refresh, player_rate
from luxacris.field_check import Counts, Verdict, decide, parse
from luxacris.picture_rate import PictureRate, fps_text
from test_local_player import load, make_window, media, no_display_probe, qapp  # noqa: F401
from test_refresh_rate import VIDEO, FakeModes, feature_of

FLAGGED = [{'type': 'video', 'id': 1, 'codec': 'h264', 'selected': True, 'demux-w': 1920, 'demux-h': 1080},
           {'type': 'audio', 'id': 1, 'codec': 'ac3', 'demux-channel-count': 2, 'selected': True}]
PROGRESSIVE = Verdict(True, Counts(0, 0, 363, 3), 6, '', 0.8)
INTERLACED = Verdict(False, Counts(366, 0, 0, 0), 6, '', 0.7)
UNSURE = Verdict(None, Counts(0, 0, 40, 326), 6, 'too little motion to tell', 0.9)


def change(window, name, data):
    window._event({'event': 'property-change', 'name': name, 'data': data})


def settle():
    QTest.qWait(1)          # the picture rate's notice runs on the next turn (coalesced)


def frames(window, fake, fps, active):
    """mpv's real order (as measured): at file-loaded the file's rate, a video-params without a frame
    and deinterlace-active false; a turn later the first frame through the filters
    (video-out-params/pixelformat: the window asks deinterlace-active) and mpv's deinterlacer."""
    loaded(window, fps)
    first_frame(window, fake, active)


def loaded(window, fps):
    change(window, 'container-fps', fps)
    change(window, 'video-params', {'w': 1920, 'h': 1080})       # no frame yet: no pixelformat
    change(window, 'deinterlace-active', False)
    settle()


def first_frame(window, fake, active, reply_first=True):
    change(window, 'video-params', VIDEO)
    change(window, 'video-out-params/pixelformat', 'nv12')
    if reply_first:
        fake.reply(window, 'deinterlace-active', active)
        change(window, 'deinterlace-active', active)
    else:                       # the observed change before the reply
        change(window, 'deinterlace-active', active)
        settle()
        fake.reply(window, 'deinterlace-active', active)
    settle()


@pytest.fixture
def checks(monkeypatch):
    """field_check on, with its helper replaced: start() records the path, the video track and the edition
    (where one is asked for), and waits for the test."""
    started = []
    monkeypatch.setattr(field_check, 'ENABLED', True)
    monkeypatch.setattr(field_check.FieldCheck, 'CACHE', {})

    def start(self, path, vid=None, edition=None):
        self.cancel()
        self.key = (*field_check.file_key(path), vid, edition)
        started.append((str(path), vid) if edition is None else (str(path), vid, edition))
        return True
    monkeypatch.setattr(field_check.FieldCheck, 'start', start)
    return started


def verdict(window, result):
    window.field_check._emit(result)
    settle()


def sent(fake, prop):
    return [value for name, value in fake.sets() if name == prop]


# ------------------------------------------------------------------------------- the check's rule
def test_idet_summaries_are_read_per_place_and_empty_graphs_skipped():
    """Each entry's frame readings and three lines (repeated fields, single-frame and multi-frame detection) make one
    place's Counts; an empty graph's all-zero summary is skipped, and its lines are not read into the next entry."""
    frame = '[ffmpeg] Parsed_metadata_2: lavfi.idet.single.current_frame={}'
    repeat = '[ffmpeg] Parsed_metadata_3: lavfi.idet.repeated.current_frame={}'
    readings = zip(['undetermined', 'tff', 'tff', 'undetermined', 'progressive'] * 3,
                   ['neither', 'top', 'neither', 'bottom', 'neither'] * 3)
    text = '\n'.join([
        '[ffmpeg] Parsed_idet_1: Repeated Fields: Neither:     0 Top:     5 Bottom:     5',
        '[ffmpeg] Parsed_idet_1: Single frame detection: TFF:     3 BFF:     0 Progressive:     0 Undetermined:     0',
        *[frame.format('tff')] * 5, *[repeat.format('top')] * 5,
        '[ffmpeg] Parsed_idet_1: Multi frame detection: TFF:     0 BFF:     0 Progressive:     0 Undetermined:     0',
        '[ffmpeg] Parsed_metadata_2: frame:0    pts:2202000 pts_time:2.202',
        *[line for single, repeated in readings for line in (frame.format(single), repeat.format(repeated))],
        frame.format('bff'),
        '[ffmpeg] Parsed_idet_1: Repeated Fields: Neither:    37 Top:    12 Bottom:    11',
        '[ffmpeg] Parsed_idet_1: Single frame detection: TFF:    48 BFF:     1 Progressive:    12 Undetermined:     0',
        '[ffmpeg] Parsed_idet_1: Multi frame detection: TFF:     2 BFF:     1 Progressive:    57 Undetermined:     1',
        '[ffmpeg] Parsed_idet_1: Multi frame detection: TFF:     0 BFF:     0 Progressive:    61 Undetermined:     0'])
    assert parse(text) == [Counts(2, 1, 57, 1, combed=49, top_repeated=12, bottom_repeated=11, cadence=6,
                                  in_cadence=6), Counts(0, 0, 61, 0)]
    assert parse('') == [] and parse(None) == []


def test_frames_at_uneven_times_are_counted_early_on_the_pulldowns_rate():
    """field_check.early: a frame no later than the one before on an even 29.97 a second from the place's first is one
    the film's filters drop (their rate step gives each frame time one frame); Matroska's millisecond times and a
    missing frame are not; only at the pulldown's rates (29.97 and 30 a second)."""
    step = 1001 / 30000
    even = [round(k * step, 3) for k in range(60)]                  # Matroska's milliseconds
    assert field_check.early(even) == 0 and field_check.early([k / 30 for k in range(60)]) == 0
    assert field_check.early(even[:30] + even[31:]) == 0             # a frame missing leaves its time empty
    assert field_check.early(even[:10] + [even[10] - 0.02] + even[11:]) == 1     # one frame 20 ms early
    # times jittered by up to 18 ms (measured on such a clip from each place's first frame: 1 or 2 a place); the
    # frames' places 2 ms after the grid's (FILM_LEAD, as the film filters time them), the most from any phase's first
    assert field_check.early([round(t + 0.018 * math.sin(2 * math.pi * k / 35), 3) for k, t in enumerate(even)]) == 4
    assert field_check.early([k * step / 2 for k in range(60)]) == 0             # 59.94 a second: another rate
    assert field_check.early([k / 35 for k in range(62)]) == 0                   # 35 a second: another rate
    # two frames before the place of the one before them (times that step back): both dropped
    assert field_check.early([round(k * step, 3) for k in (0, 1, 2, 3, 1, 2, 4, 5, 6, 7, 8, 9, 10)]) == 2
    assert field_check.early([]) == 0 and field_check.early([1.0]) == 0


@pytest.mark.parametrize('late, counted', [(0.0186, 30), (0.0155, 30), (0.0140, 0), (0.0, 0)])
def test_frames_at_times_alternating_around_the_pulldowns_rate_are_counted_early(late, counted):
    """Every other frame of a place at 29.97 late by `late` (its steps alternate, 14.8 and 52 ms at 18.6 ms, its middle
    step none of the pulldown's): the mean step is the rate's, so the place is counted. A frame late by more than half a
    frame's time less FILM_LEAD (14.7 ms) takes the next one's place, so the frame after it is early: the rate step
    would drop it and show the late one twice; late by less, each keeps its place (Matroska's milliseconds)."""
    step = 1001 / 30000
    assert field_check.early([round(k * step + (late if k % 2 else 0), 3) for k in range(62)]) == counted


@pytest.mark.parametrize('late, counted', [(0.016, True), (0.0155, True), (0.015, True), (0.0145, False),
                                           (0.014, False)])
@pytest.mark.parametrize('first', [1, 0], ids=['from-a-late-frame', 'from-an-on-time-frame'])
def test_frames_alternating_around_the_rate_are_counted_early_whatever_frame_the_place_starts_on(late, counted,
                                                                                                  first):
    """Every other frame at 29.97 late by `late` (times to 10 µs), the place starting on a late frame or on one in
    time: the film's filters give each frame time from the first they get, which may be either, so the count is the
    most over the place's phases: from a late first frame the frames in time keep their places, from one in time the
    late ones take the next ones' (MIN_EARLY or more); late by up to half a frame's time less FILM_LEAD, none either
    way."""
    step = 1001 / 30000
    early = field_check.early([round(k * step + (late if k % 2 else 0), 5) for k in range(first, first + 62)])
    assert (early >= field_check.MIN_EARLY) is counted and (early == 0) is (not counted), early


@pytest.mark.parametrize('scale, counted', [(1.019, True), (1.021, False), (0.981, True), (0.979, False)])
def test_a_place_with_frames_at_alternating_times_is_counted_at_a_mean_step_within_2_percent(scale, counted):
    """Times alternating around a step `scale` times the pulldown's (every other frame 18.6 ms late): counted where
    the mean step is within 2 % of the pulldown's, as the middle step is; another rate is not."""
    step = 1001 / 30000 * scale
    early = field_check.early([round(k * step + (0.0186 if k % 2 else 0), 3) for k in range(63)])
    assert (early > 0) is counted, early


def test_each_frames_time_is_read_from_the_line_before_its_reading():
    """metadata=mode=print logs each frame's time before its single-frame reading; a frame without a time (NOPTS)
    counts for nothing."""
    line = ('[ffmpeg] Parsed_metadata_2: frame:{}    pts:{}  pts_time:{}\n'
            '[ffmpeg] Parsed_metadata_2: lavfi.idet.single.current_frame=tff\n'
            '[ffmpeg] Parsed_metadata_3: frame:{}    pts:{}  pts_time:{}\n'
            '[ffmpeg] Parsed_metadata_3: lavfi.idet.repeated.current_frame=neither')
    times = [0.2, 0.234, 0.267, 0.274, 0.334, 0.367]                # the fourth early
    text = '\n'.join([*(line.format(k, int(t * 1e6), t, k, int(t * 1e6), t) for k, t in enumerate(times)),
                      line.format(6, 'NOPTS', 'NOPTS', 6, 'NOPTS', 'NOPTS'),
                      '[ffmpeg] Parsed_idet_1: Multi frame detection: TFF:     7 BFF:     0 Progressive:     0 '
                      'Undetermined:     0'])
    assert field_check._times(text) == times
    assert [place.early for place in parse(text)] == [1]


def test_the_cadence_is_the_most_frames_read_interlaced_on_two_adjacent_frames_of_each_five():
    assert field_check.cadence([]) == 0
    assert field_check.cadence(['undetermined', 'tff', 'tff', 'undetermined', 'undetermined'] * 4) == 8
    assert field_check.cadence(['bff', 'undetermined', 'undetermined', 'undetermined', 'bff'] * 3) == 6   # wraps
    assert field_check.cadence(['tff'] * 10) == 4                       # true interlace: every frame, 2 of 5
    # progressive and undetermined frames count for neither
    assert field_check.cadence(['progressive', 'progressive', 'undetermined', 'bff', 'undetermined'] * 3) == 3


def test_the_repeated_fields_in_the_cadence_allow_one_break():
    """Each field's repeats on two adjacent frames of each five: one of each field per five in live action, a top and
    a bottom side by side with held drawings; the cadence may move once (a cut), not twice; 3:3 repeats on every phase
    in turn."""
    pulldown = ['neither', 'top', 'neither', 'bottom', 'neither'] * 6
    assert field_check.in_cadence(pulldown) == 12 and field_check.in_cadence([]) == 0
    assert field_check.in_cadence(['neither', 'top', 'bottom', 'neither', 'neither'] * 4) == 8
    cut = pulldown[:10] + ['neither', 'neither'] + pulldown[:10]
    assert field_check.in_cadence(cut) == 8
    assert field_check.in_cadence(cut + ['neither', 'neither'] + pulldown[:10]) == 8          # of 12: moved twice
    three = ['top', 'neither', 'neither', 'bottom', 'neither', 'neither'] * 10
    assert field_check.in_cadence(three) < field_check.IN_CADENCE_SHARE * 20


def test_only_clearly_progressive_is_left_progressive():
    # the 'marked-interlaced' span (progressive picture marked interlaced): every place progressive.
    assert decide([Counts(0, 0, 61, 0)] * 6).progressive is True
    # Still pictures read undetermined: they count for neither side.
    assert decide([Counts(0, 0, 0, 61), Counts(0, 0, 60, 1)] * 2).progressive is True
    # True interlaced video, telecine (3:2 pulldown reads interlaced to idet), and a file of which one
    # place of six is interlaced (a film with an interlaced passage): deinterlaced.
    assert decide([Counts(61, 0, 0, 0)] * 6).progressive is False
    assert decide([Counts(57, 0, 4, 0)] * 6).progressive is False
    assert decide([Counts(0, 0, 61, 0)] * 5 + [Counts(49, 0, 12, 0)]).progressive is False
    # More than 1 % of the decided frames interlaced is enough to keep deinterlacing.
    assert decide([Counts(1, 0, 100, 0)]).progressive is True
    assert decide([Counts(2, 0, 100, 0)]).progressive is False
    # Too little to go by, nothing decoded, a failure: cannot tell, so deinterlaced.
    few = decide([Counts(0, 0, 40, 326)])
    assert few.progressive is None and few.reason == 'too little motion to tell'
    assert decide([]).progressive is None
    failed = decide([Counts(0, 0, 61, 0)] * 6, failure='the check took longer than 30 s')
    assert failed.progressive is None and failed.reason == 'the check took longer than 30 s'
    assert PROGRESSIVE.summary() == '366 frames from 6 places: 363 progressive, 0 interlaced, 3 undetermined'


def test_the_helper_decodes_without_a_window_sound_or_hardware_and_samples_the_whole_file(tmp_path):
    args = field_check.arguments(tmp_path / 'film.mkv', vid=2)
    assert {'--vo=null', '--audio=no', '--hwdec=no', '--no-config', '--load-scripts=no', '--untimed',
            '--force-window=no', '--media-controls=no', f'--frames={field_check.FRAMES}'} <= set(args)
    # idet's repeat threshold lowered to 1.5 (at its default 3 the pulldown's repeated fields go unseen in slow
    # motion), and each frame's single-frame reading printed (the pulldown's cadence)
    assert (f'--vf=lavfi=[trim=start_frame={field_check.SKIP},idet=rep_thres=1.5,'
            'metadata=mode=print:key=lavfi.idet.single.current_frame,'
            'metadata=mode=print:key=lavfi.idet.repeated.current_frame]') in args and '--vid=2' in args
    starts = [a for a in args if a.startswith('--start=')]
    assert starts == [f'--start={s * 100:g}%' for s in field_check.SAMPLES] and len(starts) == 6
    assert args.count('--{') == args.count('--}') == 6 and args.count(str(tmp_path / 'film.mkv')) == 6


def test_the_film_checks_second_run_puts_the_same_places_through_field_matching(tmp_path):
    args = field_check.match_arguments(tmp_path / 'film.mkv', 'bff', vid=2, edition=1)
    assert {'--vo=null', '--audio=no', '--hwdec=no', '--no-config', '--load-scripts=no', '--untimed',
            '--force-window=no', f'--frames={field_check.FRAMES}', '--msg-level=all=error,ffmpeg=v', '--vid=2',
            '--edition=1'} <= set(args)
    assert f'--vf=lavfi=[trim=start_frame={field_check.SKIP},idet,fieldmatch=order=bff:combmatch=full]' in args
    assert [a for a in args if a.startswith('--start=')] == [f'--start={s * 100:g}%' for s in field_check.SAMPLES]
    assert args.count(str(tmp_path / 'film.mkv')) == 6


def test_only_a_plain_local_file_is_checked(tmp_path, monkeypatch):
    film = tmp_path / 'film.mkv'
    film.write_bytes(b'x')
    monkeypatch.setattr(field_check, 'ENABLED', True)
    assert field_check.checkable(str(film))
    for source in ('https://example.com/v.mp4', 'bd://1', 'edl://a', str(tmp_path / 'missing.mkv'), ''):
        assert not field_check.checkable(source)
    monkeypatch.setattr(field_check, 'ENABLED', False)        # tests: no helper unless enabled
    assert not field_check.checkable(str(film))


def test_a_network_drive_is_not_checked_and_says_so(tmp_path, monkeypatch):
    film = tmp_path / 'film.mkv'
    film.write_bytes(b'x')
    assert field_check.unchecked(str(film)) == ''
    assert field_check.unchecked(r'\\nas\films\film.mkv') == 'a network drive'
    assert field_check.unchecked('//nas/films/film.mkv') == 'a network drive'
    assert field_check.unchecked('https://example.com/v.mp4') == 'not a file on this PC'
    monkeypatch.setattr(field_check, '_drive_type', lambda path: field_check.DRIVE_REMOTE)   # a mapped share
    assert field_check.unchecked(str(film)) == 'a network drive'


def test_an_edit_list_is_not_checked(tmp_path):
    """mpv's EDL file plays parts of other files: not a plain file the helper may read for it."""
    edl = tmp_path / 'cut.mkv'
    edl.write_bytes(b'# mpv EDL v0\nfilm.mkv,0,60\n')
    assert field_check.unchecked(str(edl)) == 'an edit list'
    edl.write_bytes(b'\xef\xbb\xbf# mpv EDL v0\nfilm.mkv,0,60\n')
    assert field_check.unchecked(str(edl)) == 'an edit list'
    edl.write_bytes(b'# mpv EDL\nfilm.mkv,0,60\n')
    assert field_check.unchecked(str(edl)) == ''


def test_a_progressive_verdict_needs_the_whole_check():
    whole = [Counts(0, 0, 61, 0)] * len(field_check.SAMPLES)
    assert field_check.conclude(whole, exit_code=0).progressive is True
    part = field_check.conclude(whole[:4], exit_code=0)
    assert part.progressive is None and part.reason == 'the check read 4 of 6 places'
    failed = field_check.conclude(whole, exit_code=1)
    assert failed.progressive is None and failed.reason == 'the check ended with an error (mpv exit code 1)'
    crashed = field_check.conclude(whole, exit_code=None)
    assert crashed.progressive is None and crashed.reason == 'the check ended with an error'
    # Interlaced stays interlaced whatever the end: it is deinterlaced either way.
    assert field_check.conclude([Counts(61, 0, 0, 0)] * 2, exit_code=1).progressive is False
    assert field_check.conclude([]).reason == 'the check decoded no frames'


# Measured (the field check's helper, per place: multi-frame tff, bff, progressive, undetermined; frames read combed;
# repeated top and bottom fields; cadence; repeated fields in the 3:2 cadence): FFmpeg's 3:2 telecine of a 23.976 film,
# the same film's motion at the field rate woven into frames (true interlace), telecined animation with held drawings
# (two places nearly still), and the film's telecine as 480 MPEG-2, whose slow place shows no repeated fields, only the
# cadence
TELECINE = [Counts(61, 0, 0, 0, 51, 12, 12, 25, 24), Counts(56, 0, 4, 1, 54, 12, 12, 24, 24),
            Counts(61, 0, 0, 0, 54, 12, 12, 25, 24), Counts(56, 0, 5, 0, 48, 12, 12, 24, 24),
            Counts(61, 0, 0, 0, 49, 12, 12, 25, 24), Counts(56, 0, 5, 0, 48, 12, 12, 24, 24)]
TRUE_INTERLACE = [Counts(61, 0, 0, 0, 61, 0, 0, 25), Counts(60, 0, 0, 1, 25, 0, 0, 11)] + [
    Counts(61, 0, 0, 0, 61, 0, 0, 25)] * 4
ANIMATION = [Counts(61, 0, 0, 0, 22, 7, 7, 14, 14), Counts(0, 0, 0, 61), Counts(56, 0, 5, 0, 24, 8, 8, 16, 16),
             Counts(3, 0, 0, 58, 1, 0, 0, 1), Counts(61, 0, 0, 0, 25, 9, 8, 17, 17),
             Counts(61, 0, 0, 0, 17, 9, 7, 12, 16)]
SLOW_MPEG2 = [Counts(61, 0, 0, 0, 48, 12, 12, 24, 24), Counts(60, 0, 0, 1, 21, 0, 0, 21),
              Counts(61, 0, 0, 0, 39, 8, 9, 24, 17)] + [Counts(61, 0, 0, 0, 49, 12, 12, 25, 24)] * 3
STILL = Counts(0, 0, 0, 61)
# Measured near misses (as above): a 30p part among telecined film, telecine then soft telecine (a 480 MPEG-2 DVD),
# 20 fps pictures in 3:3 pulldown, 25p in 2:2:3:2:3, a cut from top-field-first telecine to bottom-field-first, and
# telecine with 13 cuts in mid-cadence
HYBRID_30P = TELECINE[:3] + [Counts(0, 0, 61, 0)] * 2 + [TELECINE[4]]
HARD_THEN_SOFT = [Counts(61, 0, 0, 0, 48, 12, 9, 24, 21), Counts(60, 0, 0, 1, 21, 0, 0, 21),
                  Counts(61, 0, 0, 0, 40, 8, 5, 24, 13), Counts(0, 0, 61, 0), Counts(0, 0, 61, 0), Counts(0, 0, 42, 0)]
THREE_THREE = [Counts(61, 0, 0, 0, 61, 18, 18, 25, 25), Counts(57, 0, 4, 0, 54, 18, 18, 24, 25),
               Counts(61, 0, 0, 0, 54, 18, 18, 25, 25), Counts(61, 0, 0, 0, 60, 18, 18, 25, 25),
               Counts(61, 0, 0, 0, 61, 20, 21, 25, 26), Counts(39, 0, 0, 0, 15, 6, 9, 6, 10)]
TWO_TWO_THREE = [Counts(56, 0, 5, 0, 38, 10, 9, 16, 12), Counts(57, 0, 4, 0, 40, 10, 11, 18, 12),
                 Counts(57, 0, 4, 0, 40, 10, 11, 18, 12), Counts(61, 0, 0, 0, 40, 10, 11, 18, 12),
                 Counts(61, 0, 0, 0, 39, 9, 10, 19, 12), Counts(40, 0, 0, 0, 26, 6, 6, 11, 8)]
ORDER_CHANGES = [Counts(61, 0, 0, 0, 51, 12, 12, 25, 24), Counts(61, 0, 0, 0, 54, 12, 12, 25, 24),
                 Counts(56, 0, 5, 0, 48, 12, 12, 24, 24), Counts(0, 56, 4, 1, 54, 12, 12, 24, 24),
                 Counts(0, 56, 5, 0, 48, 12, 12, 24, 24), Counts(0, 56, 5, 0, 48, 12, 12, 24, 24)]
ORPHAN_CUTS = [Counts(61, 0, 0, 0, 51, 12, 12, 25, 24), Counts(61, 0, 0, 0, 55, 12, 12, 25, 24),
               Counts(56, 0, 5, 0, 47, 12, 11, 24, 23), Counts(61, 0, 0, 0, 49, 12, 12, 25, 24),
               Counts(57, 0, 4, 0, 48, 12, 12, 24, 24), Counts(56, 0, 5, 0, 48, 12, 12, 24, 24)]


def test_film_in_3_2_pulldown_is_told_from_true_interlace():
    film = decide(TELECINE, 0.4)
    assert film.progressive is False and film.film and film.film_places == 6 and film.field_order == 'tff'
    assert film.summary() == ('366 frames from 6 places: 14 progressive, 351 interlaced, 1 undetermined; '
                              '3:2 pulldown in 6 places')
    bottom_first = decide([Counts(c.bff, c.tff, *astuple(c)[2:]) for c in TELECINE])
    assert bottom_first.film and bottom_first.field_order == 'bff'
    # as many frames read top first as bottom first: top field first, for a place and for the picture
    assert Counts(30, 30).field_order == 'tff' and field_check.Verdict(False, Counts(30, 30)).field_order == 'tff'
    assert Counts(30, 31).field_order == 'bff' and field_check.Verdict(False, Counts(30, 31)).field_order == 'bff'
    animation = decide(ANIMATION)          # held drawings: fewer repeats, and still places show none
    assert animation.film and animation.film_places == 4
    varied = [replace(place, early=k) for k, place in enumerate(TELECINE)]
    assert astuple(sum(varied, Counts())) == tuple(map(sum, zip(*map(astuple, varied))))        # every count summed
    interlaced = decide(TRUE_INTERLACE)
    assert interlaced.progressive is False and not interlaced.film and interlaced.film_places == 0
    assert 'pulldown' not in interlaced.summary()
    # In slow motion the repeated fields go unseen in noise; the frames read interlaced keep the cadence there, and
    # true interlace's slow place does not.
    slow = decide(SLOW_MPEG2)
    assert slow.film and slow.film_places == 6 and SLOW_MPEG2[1].cadenced and not TRUE_INTERLACE[1].cadenced
    # A film with an interlaced passage: one place of six interlaced without the repeated fields, and the whole
    # file is deinterlaced, as on a file with no pulldown; the verdict says why.
    mixed = decide(TELECINE[:5] + [Counts(61, 0, 0, 0, 61)])
    assert mixed.progressive is False and not mixed.film and mixed.film_places == 5
    assert mixed.summary().endswith('; 3:2 pulldown in 5 places, not film: a place is interlaced video')


def test_a_title_reads_as_film_only_where_its_places_hold_3_2_pulldown_and_nothing_else():
    """A progressive or soft-telecine place (or a 30p part in a place that shows the pulldown), fields repeated
    out of the 3:2 cadence, places in different field orders, a place in both or a place with frames at uneven times
    keep the title deinterlaced, and the verdict says why; cuts in mid-cadence do not."""
    hybrid = decide(HYBRID_30P)
    assert hybrid.progressive is False and not hybrid.film and hybrid.film_places == 4
    assert hybrid.summary().endswith('; 3:2 pulldown in 4 places, not film: a place is progressive video')
    soft = decide(HARD_THEN_SOFT)
    assert soft.progressive is False and not soft.film and soft.film_refused == 'a place is progressive video'
    for other in (THREE_THREE, TWO_TWO_THREE):
        verdict = decide(other)
        assert verdict.progressive is False and not verdict.film and verdict.film_places == 0
        assert verdict.summary().endswith(' undetermined; not film: a place repeats fields out of the 3:2 cadence')
    orders = decide(ORDER_CHANGES)
    assert not orders.film and orders.film_places == 6
    assert orders.film_refused == 'the places have different field orders'
    both = decide(TELECINE[:5] + [Counts(30, 31, 0, 0, 51, 12, 12, 25, 24)])
    assert not both.film and both.film_refused == 'a place has both field orders'
    # MIN_OTHER_ORDER frames in the other order (measured: film 0 in every place; a field order changing within each
    # place 10)
    other = field_check.MIN_OTHER_ORDER
    assert decide(TELECINE[:5] + [Counts(61 - other, other, 0, 0, 51, 12, 12, 25, 24)]).film_refused == (
        'a place has both field orders')
    assert decide(TELECINE[:5] + [Counts(62 - other, other - 1, 0, 0, 51, 12, 12, 25, 24)]).film
    assert decide([Counts(51, 10, 0, 0, 51, 12, 12, 25, 24)] * 6).film_refused == 'a place has both field orders'
    # a 30p part in a place that shows the pulldown: MIN_COMBED frames read progressive (measured: film at most 8;
    # 20 frames of 30p in every 60, 22)
    combed = field_check.MIN_COMBED
    burst = Counts(61 - combed, 0, combed, 0, 51, 12, 12, 25, 24)
    assert burst.pulldown and burst.other == 'is progressive video'
    assert decide(TELECINE[:5] + [burst]).film_refused == 'a place is progressive video'
    assert decide(TELECINE[:5] + [Counts(62 - combed, 0, combed - 1, 0, 51, 12, 12, 25, 24)]).film
    assert decide(TELECINE[:5] + [Counts(39, 0, 22, 0, 30, 8, 8, 16, 16)]).film_refused == 'a place is progressive video'
    assert Counts(3, 0, combed, 46).other == 'is progressive video' and Counts(3, 0, combed - 1, 47).other == ''
    # frames at uneven times: MIN_EARLY early on 29.97 a second (field_check.early)
    early = field_check.MIN_EARLY
    assert decide(TELECINE[:5] + [replace(TELECINE[5], early=early)]).film_refused == 'a place has uneven frame times'
    assert decide(TELECINE[:5] + [replace(TELECINE[5], early=early - 1)]).film
    jittered = [replace(place, early=n) for place, n in zip(TELECINE, (2, 2, 2, 2, 1, 1))]      # as measured
    assert decide(jittered).film_refused == 'a place has uneven frame times'
    cuts = decide(ORPHAN_CUTS)
    assert cuts.film and cuts.film_places == 6 and cuts.film_refused == ''
    assert decide(TRUE_INTERLACE).film_refused == ''             # interlaced video says nothing of film


def test_the_pulldown_needs_two_places_both_fields_repeated_and_no_place_interlaced_without_it():
    one = [TELECINE[0]] + [STILL] * 5
    assert decide(one).progressive is False and not decide(one).film
    assert decide(one).film_refused == 'only 1 place shows it'
    assert decide([TELECINE[0], TELECINE[1]] + [STILL] * 4).film
    # the measured bounds (design 11.8): 4 repeated top and 4 bottom fields, 12 frames read interlaced
    repeats, combed = 4, 12
    place = Counts(61, 0, 0, 0, 51, repeats, repeats, 0, 2 * repeats)
    assert place.pulldown and place.other == ''
    for fewer in (Counts(61, 0, 0, 0, 51, repeats - 1, repeats, 0, 2 * repeats - 1),
                  Counts(61, 0, 0, 0, 51, repeats, repeats - 1, 0, 2 * repeats - 1)):
        assert not fewer.pulldown and fewer.other == 'is interlaced video'
        assert not decide(TELECINE[:5] + [fewer]).film
    # at least IN_CADENCE_SHARE of the repeated fields in the 3:2 cadence (measured: 0.85 to 1; 3:3 and 2:2:3:2:3
    # 0.57 to 0.69)
    assert field_check.IN_CADENCE_SHARE * 20 == 16
    assert Counts(61, 0, 0, 0, 51, 10, 10, 0, 16).pulldown
    elsewhere = Counts(61, 0, 0, 0, 51, 10, 10, 0, 15)
    assert not elsewhere.pulldown and elsewhere.other == 'repeats fields out of the 3:2 cadence'
    # A place idet reads combed in fewer than MIN_COMBED frames, with no repeats, says nothing either way.
    assert decide(TELECINE[:5] + [Counts(3, 0, 0, 58, combed - 1)]).film
    assert not decide(TELECINE[:5] + [Counts(3, 0, 0, 58, combed)]).film
    # The cadence: at least CADENCE_SHARE of the frames read interlaced, and at least MIN_COMBED of them.
    share = field_check.CADENCE_SHARE
    assert Counts(60, 0, 0, 1, 20, 0, 0, 18).cadenced and not Counts(60, 0, 0, 1, 20, 0, 0, 17).cadenced
    assert share * 20 == 18
    assert not Counts(60, 0, 0, 1, combed - 1, 0, 0, combed - 1).cadenced
    assert not decide(TELECINE[:5] + [Counts(60, 0, 0, 1, 20, 0, 0, 17)]).film
    assert decide([Counts(60, 0, 0, 1, 20, 0, 0, 18)] * 2 + [STILL] * 4).film
    # Progressive pictures (PsF, soft telecine's flagged frames) never reach the rule.
    psf = decide([Counts(0, 0, 61, 0)] * 6)
    assert psf.progressive is True and not psf.film


STILL_COMBED = '[ffmpeg] Parsed_fieldmatch_2: Frame #{} at {:.3f} is still interlaced'
MULTI = '[ffmpeg] Parsed_idet_1: Multi frame detection: TFF: {:5d} BFF:     0 Progressive:     0 Undetermined:     0'


def matching(left, frames=62, places=6):
    """The second run's output: per place an empty graph's summary, `left` warnings and idet's summary."""
    lines = []
    for _ in range(places):
        lines += [MULTI.format(0), *[STILL_COMBED.format(n, n / 29.97) for n in range(left)], MULTI.format(frames)]
    return '\n'.join(lines)


def test_field_matching_keeps_a_picture_with_interlaced_motion_beside_the_film_from_film():
    """A place with at least MATCH_COMBED_SHARE of its frames left combed by field matching (measured: film at most
    3 %, a 60i strip over film 20 % of the time 23 %, video held for fields 48 %, a 60i ticker over film 98 %) refuses
    film; the second run must be whole."""
    assert field_check.matched(matching(3)) == [(62, 3)] * 6 and field_check.matched('') == []
    bound = math.ceil(field_check.MATCH_COMBED_SHARE * 62)
    assert bound == 10 and field_check.match_refusal([(62, bound - 1)] * 6) == ''
    assert field_check.match_refusal([(62, 0)] * 5 + [(62, bound)]) == (
        'a place has interlaced motion beside the film (field matching left 10 of its 62 frames combed)')
    film = decide(TELECINE, 0.9)
    clean, failure = field_check.matched_verdict(film, matching(2), 5.5)
    assert clean.film and clean.seconds == 5.5 and clean.film_refused == '' and failure == ''
    assert clean.summary() == film.summary()
    ticker, failure = field_check.matched_verdict(film, matching(61), 5.5)
    assert ticker.progressive is False and not ticker.film and failure == ''
    assert ticker.summary().endswith('; 3:2 pulldown in 6 places, not film: a place has interlaced motion beside '
                                     'the film (field matching left 61 of its 62 frames combed)')
    for text, code, given, why in [(matching(0, places=5), 0, '', 'the check read 5 of 6 places'),
                                   (matching(0), 1, '', 'the check ended with an error (mpv exit code 1)'),
                                   (matching(0), None, '', 'the check ended with an error'),
                                   ('', None, 'the check took longer than 30 s', 'the check took longer than 30 s')]:
        verdict, failure = field_check.matched_verdict(film, text, 5.5, given, code)
        assert not verdict.film and verdict.film_refused == f'its field matching could not be checked: {why}'
        assert failure == why


class Helper:
    """A helper mpv that has finished, as HelperCheck reads it: its output and exit code."""

    def __init__(self, text, code=0):
        self.text, self.code = text, code
        for name in ('readyReadStandardOutput', 'finished', 'errorOccurred', 'started'):
            setattr(self, name, types.SimpleNamespace(disconnect=lambda: None))

    def readAllStandardOutput(self):
        text, self.text = self.text, ''
        return text.encode()

    def exitStatus(self):
        return QProcess.ExitStatus.NormalExit

    def exitCode(self):
        return self.code

    def state(self):
        return QProcess.ProcessState.NotRunning

    def deleteLater(self):
        pass


def helper_runs(monkeypatch, outputs, runs=None):
    """HelperCheck._run replaced: each run is recorded in `runs` and finishes with the next of `outputs`."""
    def run(self, arguments):
        if runs is not None:
            runs.append(arguments)
        self._output, self.process = [], Helper(outputs.pop(0))
    monkeypatch.setattr(field_check.FieldCheck, '_run', run)


@pytest.mark.parametrize('first, second, film', [('tff', matching(1), True), ('bff', matching(1), True),
                                                 ('tff', matching(61), False), ('interlaced', None, False)])
def test_the_check_puts_a_film_verdicts_places_through_field_matching_before_it_is_out(tmp_path, monkeypatch, first,
                                                                                      second, film):
    """The first run's film verdict starts the second run, in the field order idet read, of the same track and edition;
    its verdict is the one emitted and kept for the session. A picture that is not film runs once. Only a progressive
    verdict is applied from a file's first frame (remembered), never a film one."""
    qapp()
    path = tmp_path / 'film.mkv'
    path.write_bytes(b'x')
    monkeypatch.setattr(field_check, 'ENABLED', True)
    monkeypatch.setattr(field_check.FieldCheck, 'CACHE', {})
    bff = [Counts(c.bff, c.tff, *astuple(c)[2:]) for c in TELECINE]
    monkeypatch.setattr(field_check, 'parse', lambda text: {'tff': TELECINE, 'bff': bff,
                                                            'interlaced': TRUE_INTERLACE}.get(text, []))
    runs, outputs, found = [], [first, second], []
    helper_runs(monkeypatch, outputs, runs)
    checker = field_check.FieldCheck(executable='mpv.exe')
    checker.finished.connect(lambda key, verdict: found.append(verdict))
    assert checker.start(str(path), 2, 1)
    assert runs == [field_check.arguments(str(path), 2, edition=1)]
    checker._finish()
    if first == 'interlaced':
        assert len(runs) == 1 and len(found) == 1 and not found[0].film
        return
    assert runs[1] == field_check.match_arguments(str(path), first, 2, 1) and found == [] and checker.running
    assert '--edition=1' in runs[1]
    checker._finish()
    assert len(found) == 1 and found[0].film is film and found[0].field_order == first and not checker.running
    key = (*field_check.file_key(str(path)), 2, 1)
    assert field_check.FieldCheck.CACHE[key] == found[0]
    assert field_check.FieldCheck.remembered(str(path)) is None
    # cancelled during the second run: nothing is emitted, and the next start runs the check from its first run
    field_check.FieldCheck.CACHE.clear()
    del runs[:]
    outputs[:] = [first, second]
    assert checker.start(str(path), 2, 1)
    checker._finish()
    checker.cancel()
    assert len(found) == 1 and checker._film is None and not checker.running
    checker.deleteLater()


def test_a_second_run_that_fails_leaves_the_picture_deinterlaced_and_is_not_kept(tmp_path, monkeypatch):
    qapp()
    path = tmp_path / 'film.mkv'
    path.write_bytes(b'x')
    monkeypatch.setattr(field_check.FieldCheck, 'CACHE', {})
    monkeypatch.setattr(field_check, 'parse', lambda text: TELECINE if text == 'tff' else [])
    outputs, found = ['tff', ''], []
    helper_runs(monkeypatch, outputs)
    checker = field_check.FieldCheck(executable='mpv.exe')
    checker.finished.connect(lambda key, verdict: found.append(verdict))
    checker.start(str(path))
    checker._finish()
    checker._timeout()
    assert len(found) == 1 and not found[0].film and found[0].progressive is False
    assert found[0].film_refused == 'its field matching could not be checked: the check took longer than 30 s'
    assert field_check.FieldCheck.CACHE == {}
    checker.deleteLater()


def test_film_needs_the_whole_check():
    assert field_check.conclude(TELECINE, exit_code=0).film
    part = field_check.conclude(TELECINE[:4], exit_code=0)
    assert part.progressive is None and not part.film and part.reason == 'the check read 4 of 6 places'
    failed = field_check.conclude(TELECINE, exit_code=1)
    assert failed.progressive is None and not failed.film
    assert failed.reason == 'the check ended with an error (mpv exit code 1)'


def test_a_missing_mpv_switch_is_the_checks_reason_and_no_other_mpv_runs(tmp_path, monkeypatch):
    """LUXACRIS_MPV naming no file (gone mid-session): the check cannot tell, with the reason that
    names the switch; it starts no other mpv and raises nothing into the Qt slot that started it."""
    qapp()
    film = tmp_path / 'film.mkv'
    film.write_bytes(b'x')
    monkeypatch.setenv('LUXACRIS_MPV', str(tmp_path / 'gone' / 'mpv.exe'))
    monkeypatch.setattr(field_check.FieldCheck, 'CACHE', {})
    checker, found = field_check.FieldCheck(), []
    checker.finished.connect(lambda key, verdict: found.append(verdict))
    assert checker.start(str(film)) is True
    assert checker.process is None
    for _ in range(100):
        if found:
            break
        QTest.qWait(10)
    assert found[0].progressive is None
    assert found[0].reason.startswith('LUXACRIS_MPV names ') and 'no other mpv is used' in found[0].reason
    assert field_check.FieldCheck.CACHE == {}       # not remembered: the next start looks again
    checker.deleteLater()


def test_rate_texts():
    assert fps_text(24000 / 1001) == '23.976' and fps_text(50.0) == '50' and fps_text(60000 / 1001) == '59.94'
    assert fps_text(None) == '?'
    assert PictureRate(50.0, 25.0, True, True).text() == '50 fps video (deinterlaced)'
    assert PictureRate(25.0, 25.0, False, True).text() == '25 fps video'
    assert PictureRate(50.0, 25.0, True, True).log_line() == (
        'picture rate 50 fps: 25 fps video deinterlaced, one picture per field; '
        'Motion, Dithering and Refresh rate use it')


# ------------------------------------------------------------------------------- the accessor
def test_the_picture_rate_is_what_mpv_renders_after_deinterlacing(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        loaded(window, 25.0)
        # mpv's file-loaded video-params (no frame) and deinterlace-active false do not settle it
        assert window.picture_rate().settled is False and window.picture_rate().fps == 25.0
        first_frame(window, fake, True, reply_first=False)         # a stream or no check: deinterlaced
        rate = window.picture_rate()
        assert (rate.fps, rate.video_fps, rate.deinterlaced, rate.settled) == (50.0, 25.0, True, True)
        assert rate.fps == window.filtered_fps() == window._motion_rates()[1]   # Motion reads the same rate
        assert 'Player: picture rate 50 fps: 25 fps video deinterlaced' in window.backend.last_log
        change(window, 'deinterlace-active', False)
        settle()
        assert window.picture_rate().fps == 25.0 and not window.picture_rate().deinterlaced
        window.deinterlace.setCurrentText('Off')
        change(window, 'deinterlace-active', None)
        assert window.picture_rate().settled and window.picture_rate().fps == 25.0   # Off: nothing waits
    finally:
        window.close()


def test_mpvs_estimate_read_while_deinterlacing_counts_each_field_once(tmp_path, monkeypatch, media):
    """A file without a frame rate takes mpv's estimate, measured after its filters: read while mpv deinterlaces
    (one frame per field) half of it is the video's rate, so the picture rate is the estimate, not twice it; read
    before deinterlacing it is the video's rate, which deinterlacing then doubles."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)

    def estimate(fps):
        window.fps_request = 'fps'
        window._event({'request_id': 'fps', 'data': fps})
        settle()
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        loaded(window, None)                                        # no container rate
        first_frame(window, fake, True)
        estimate(50.0)                                              # 25i deinterlaced: mpv's filters give 50
        rate = window.picture_rate()
        assert (rate.fps, rate.video_fps, rate.deinterlaced, rate.estimated) == (50.0, 25.0, True, True)
        assert window.filtered_fps() == window._motion_rates()[1] == 50.0      # Motion reads the same rate
        change(window, 'deinterlace-active', False)                 # left progressive: the video's own rate
        settle()
        assert window.picture_rate().fps == 25.0
        load(window, fake, files['Ep 2.mkv'], tracks=FLAGGED)
        loaded(window, None)
        first_frame(window, fake, False)
        estimate(25.0)                                              # read before deinterlacing: the video's
        assert (window.video_fps, window.filtered_fps()) == (25.0, 25.0)
        change(window, 'deinterlace-active', True)
        settle()
        assert window.picture_rate().fps == 50.0
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        loaded(window, 25.0)                                        # the file's own rate: the estimate unused
        first_frame(window, fake, True)
        estimate(48.0)
        rate = window.picture_rate()
        assert (rate.fps, rate.video_fps, rate.estimated) == (50.0, 25.0, False)
    finally:
        window.close()


def test_mpvs_estimate_before_the_deinterlace_answer_waits_for_it(tmp_path, monkeypatch, media):
    """mpv's estimate may come after a frame went through its filters but before the window's own
    deinterlace-active answer (the observed one says false at file-loaded): it is held and read with that answer,
    so a deinterlaced file's estimate still counts each field once; held for one file, it is not another's."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)

    def frame_then_estimate(fps):
        change(window, 'video-params', VIDEO)
        change(window, 'video-out-params/pixelformat', 'nv12')      # a frame through: the window asks
        window.fps_request = 'fps'
        window._event({'request_id': 'fps', 'data': fps})           # come before the answer
        settle()
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        loaded(window, None)                                        # no container rate
        frame_then_estimate(50.0)
        assert window.video_fps is None                             # held, not read as 50
        fake.reply(window, 'deinterlace-active', True)
        settle()
        rate = window.picture_rate()
        assert (rate.fps, rate.video_fps, rate.deinterlaced, rate.estimated, rate.settled) == (
            50.0, 25.0, True, True, True)
        load(window, fake, files['Ep 2.mkv'], tracks=FLAGGED)
        loaded(window, None)
        frame_then_estimate(25.0)
        fake.reply(window, 'deinterlace-active', False)             # not deinterlaced: the estimate whole
        settle()
        assert (window.video_fps, window.filtered_fps()) == (25.0, 25.0)
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        loaded(window, None)
        frame_then_estimate(50.0)
        load(window, fake, files['Ep 2.mkv'], tracks=FLAGGED)       # another file before the answer
        loaded(window, None)
        change(window, 'video-out-params/pixelformat', 'yuv420p')
        fake.reply(window, 'deinterlace-active', True)
        settle()
        assert window.video_fps is None                             # the last file's estimate is not this one's
    finally:
        window.close()


def test_mpvs_estimate_waits_for_every_frame_asked_about(tmp_path, monkeypatch, media):
    """The estimate waits for the answer about each frame asked: another decoder's first frame (the swap for the
    deinterlacer) after the first one was read, and two frames asked before either answer."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)

    def estimate(fps):
        window.fps_request = 'fps'
        window._event({'request_id': 'fps', 'data': fps})
        settle()

    def answer(index, data):
        request = list(fake.queries('deinterlace-active'))[index]
        window._event({'request_id': request, 'error': 'success', 'data': data})
        settle()
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        loaded(window, None)
        first_frame(window, fake, False)                            # not deinterlaced: the decoder is swapped
        change(window, 'video-out-params/pixelformat', 'yuv420p')   # the copy decoder's first frame: asked again
        estimate(50.0)
        assert window.video_fps is None                             # held for that answer
        fake.reply(window, 'deinterlace-active', True)
        change(window, 'deinterlace-active', True)
        settle()
        rate = window.picture_rate()
        assert (rate.fps, rate.video_fps, rate.settled) == (50.0, 25.0, True)
        load(window, fake, files['Ep 2.mkv'], tracks=FLAGGED)
        loaded(window, None)
        change(window, 'video-params', VIDEO)
        change(window, 'video-out-params/pixelformat', 'nv12')
        change(window, 'video-out-params/pixelformat', 'yuv420p')   # two asks pending
        estimate(50.0)
        first = len(fake.queries('deinterlace-active')) - 2
        answer(first, False)                                        # the earlier frame's answer
        assert window.video_fps is None
        answer(first + 1, True)
        rate = window.picture_rate()
        assert (rate.fps, rate.video_fps, rate.settled) == (50.0, 25.0, True)
    finally:
        window.close()


def test_the_rate_waits_for_the_answer_after_the_first_frame(tmp_path, monkeypatch, media):
    """The observed deinterlace-active may come before or after the frame: the rate settles on the
    window's own ask after video-out-params, not on whichever came first."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        loaded(window, 25.0)
        change(window, 'video-params', VIDEO)
        change(window, 'video-out-params/pixelformat', 'nv12')
        settle()
        assert window.picture_rate().settled is False               # asked, not answered
        fake.reply(window, 'deinterlace-active', True)
        settle()
        rate = window.picture_rate()
        assert rate.settled and rate.fps == 50.0 and window.deinterlace_active is True
        # A reply for the last file is not this one's.
        change(window, 'video-out-params/pixelformat', 'yuv420p')
        load(window, fake, files['Ep 2.mkv'], tracks=FLAGGED)
        fake.reply(window, 'deinterlace-active', True)
        settle()
        assert window.picture_rate().settled is False
    finally:
        window.close()


# ------------------------------------------------------------------------------- Dithering's rule
@pytest.mark.parametrize('fps, active, method, status', [
    (25.0, True, 'temporal', 'libplacebo temporal blue noise · 50 fps video (deinterlaced)'),
    (30000 / 1001, True, 'temporal', 'libplacebo temporal blue noise · 59.94 fps video (deinterlaced)'),
    (25.0, False, 'ed', 'Error diffusion · 8-bit output · 25 fps video'),
    (30000 / 1001, False, 'ed', 'Error diffusion · 8-bit output · 29.97 fps video'),
])
def test_dithering_follows_the_picture_rate(tmp_path, monkeypatch, media, fps, active, method, status):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        change(window, 'video-target-params/pixelformat', 'rgba8')
        frames(window, fake, fps, active)
        assert window.dither_method == method and window.dither_status == status
    finally:
        window.close()


# ------------------------------------------------------------------------------- Refresh rate
def playing(tmp_path, monkeypatch, media, rates=(24, 25, 50, 60), policy='same'):
    folder, files = media
    modes = FakeModes(rates=rates)
    monkeypatch.setattr(local_refresh, 'SYSTEM', modes)
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/refresh_match': policy,
                                                                 'display/refresh_hold': 0})
    refresh = feature_of(window)
    refresh.window_state(True, False)                  # full screen before the file: it waits for the rate
    load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
    return window, fake, refresh, modes


@pytest.mark.parametrize('reply_first', [True, False])
def test_refresh_rate_matches_deinterlaced_video_at_its_field_rate(tmp_path, monkeypatch, media, reply_first):
    """1080i25 full screen with Same rate: one switch, to 50 Hz. mpv's file-loaded video-params and
    deinterlace-active false (no frame yet) never switch it to 25 Hz first."""
    window, fake, refresh, modes = playing(tmp_path, monkeypatch, media)
    try:
        loaded(window, 25.0)
        assert modes.calls == [] and refresh.fps_known is False     # not before the first frame
        first_frame(window, fake, True, reply_first)                # true 1080i25, deinterlaced
        assert modes.calls == [('switch', r'\\.\DISPLAY1', 50)]
        assert refresh.status_line() == 'Now 50 Hz for 50 fps video (deinterlaced) · desktop 60 Hz'
        assert 'Player: refresh rate 50 Hz for 50 fps video (deinterlaced)' in window.backend.last_log
    finally:
        window.close()


def test_refresh_rate_waits_for_auto_check_and_matches_the_progressive_picture(tmp_path, monkeypatch, media,
                                                                                checks):
    window, fake, refresh, modes = playing(tmp_path, monkeypatch, media)
    try:
        frames(window, fake, 25.0, True)                       # marked interlaced: Auto checks, mpv deinterlaces
        assert checks and checks[0][1] == 1 and window.field_check.running
        assert window.picture_rate().settled is False and modes.calls == []     # never 50 Hz first
        assert window._deinterlace_value() == 'Auto · active'
        assert window._deinterlace_status().endswith('· checking the picture…')
        verdict(window, PROGRESSIVE)
        assert sent(fake, 'deinterlace')[-1] == 'no'
        assert window.picture_rate().settled is False and modes.calls == []     # until mpv has applied it
        change(window, 'deinterlace-active', False)
        settle()
        assert modes.calls == [('switch', r'\\.\DISPLAY1', 25)]
        assert refresh.status_line() == 'Now 25 Hz for 25 fps video · desktop 60 Hz'
    finally:
        window.close()


def test_a_rate_change_while_switched_is_followed_once_it_holds(tmp_path, monkeypatch, media):
    monkeypatch.setattr(local_refresh, 'RATE_SETTLE_MS', 30)
    window, fake, refresh, modes = playing(tmp_path, monkeypatch, media)
    try:
        frames(window, fake, 25.0, False)
        assert modes.calls == [('switch', r'\\.\DISPLAY1', 25)]
        change(window, 'deinterlace-active', True)                  # frames marked interlaced from here on
        settle()
        change(window, 'deinterlace-active', False)                 # and back: nothing switches meanwhile
        settle()
        change(window, 'deinterlace-active', True)
        settle()
        assert modes.calls == [('switch', r'\\.\DISPLAY1', 25)]
        QTest.qWait(120)
        assert modes.calls[-1] == ('switch', r'\\.\DISPLAY1', 50) and len(modes.calls) == 2
    finally:
        window.close()


# ------------------------------------------------------------------------------- Deinterlacing Auto
def test_auto_checks_the_edition_playing(tmp_path, monkeypatch, media, checks):
    folder, files = media
    monkeypatch.setattr(player_rate, 'asked_edition', lambda window: 1)    # an edition chosen
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        change(window, 'video-target-params/pixelformat', 'rgba8')
        frames(window, fake, 25.0, True)
        assert checks == [(str(files['Ep 1.mkv']), 1, 1)]
    finally:
        window.close()


def test_auto_leaves_a_progressive_picture_marked_interlaced_progressive(tmp_path, monkeypatch, media, checks):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        change(window, 'video-target-params/pixelformat', 'rgba8')
        frames(window, fake, 25.0, True)
        assert checks == [(str(files['Ep 1.mkv']), 1)]
        verdict(window, PROGRESSIVE)
        change(window, 'deinterlace-active', False)
        settle()
        assert sent(fake, 'deinterlace')[-1] == 'no'
        assert window._deinterlace_value() == 'Auto · progressive picture, not deinterlaced'
        assert window._deinterlace_status() == (
            'Not deinterlaced: the frames are marked interlaced, but the picture is progressive (checked 366 '
            'frames from 6 places: 363 progressive, 0 interlaced, 3 undetermined)')
        assert 'Deinterlacing: Auto · progressive picture, not deinterlaced' in [
            line.strip() for line in window.info_lines()]
        assert ('Player: Deinterlacing Auto: the frames are marked interlaced; the picture is progressive '
                '(366 frames from 6 places: 363 progressive, 0 interlaced, 3 undetermined, 0.8 s): not '
                'deinterlaced') in window.backend.last_log
        assert ('Player: picture rate 25 fps: a progressive picture marked interlaced, not deinterlaced; '
                'Motion, Dithering and Refresh rate use it') in window.backend.last_log
        assert window.picture_rate().fps == 25.0 and window.dither_method == 'ed'      # 25, not 50
        assert 'Deinterlace' not in window.active_stages()
        # The next file starts over: mpv deinterlaces its frames marked interlaced until it is checked.
        load(window, fake, files['Ep 2.mkv'], tracks=FLAGGED)
        assert window.field_verdict is None and sent(fake, 'deinterlace')[-1] == 'auto'
    finally:
        window.close()


@pytest.mark.parametrize('result, status', [
    (INTERLACED, 'Deinterlacing this video: the picture is interlaced (checked 366 frames from 6 places: '
                 '0 progressive, 366 interlaced, 0 undetermined)'),
    (UNSURE, 'Deinterlacing this video (its frames are marked interlaced; the check could not tell: '
             'too little motion to tell)'),
])
def test_auto_keeps_deinterlacing_interlaced_or_uncertain_pictures(tmp_path, monkeypatch, media, checks,
                                                                    result, status):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        frames(window, fake, 25.0, True)
        verdict(window, result)
        assert 'no' not in sent(fake, 'deinterlace') and window._deinterlace_value() == 'Auto · active'
        assert window._deinterlace_status() == status
        assert window.picture_rate().fps == 50.0 and window.picture_rate().settled
    finally:
        window.close()


def test_a_progressive_verdict_on_vulkan_decodes_zero_copy_again(tmp_path, monkeypatch, media, checks):
    """No GPU deinterlacer for Vulkan frames: the decoder went to vulkan-copy for the deinterlacer;
    left progressive, the file decodes zero-copy again and the decoder note goes."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        change(window, 'hwdec-current', 'vulkan')
        loaded(window, 25.0)
        window._deinterlacer_failed()                       # mpv: no deinterlacer for vulkan frames
        assert sent(fake, 'file-local-options/hwdec') == ['vulkan-copy']
        change(window, 'hwdec-current', 'vulkan-copy')
        first_frame(window, fake, True)
        assert 'vulkan-copy' in window.decoder_notes() and len(checks) == 1
        verdict(window, PROGRESSIVE)
        assert sent(fake, 'deinterlace')[-1] == 'no'
        assert sent(fake, 'file-local-options/hwdec') == ['vulkan-copy', 'vulkan']
        assert window.deint_copy == '' and 'deinterlace' not in window.decoder_notes()
        assert ('Player: Deinterlacing Auto: not deinterlaced, so decoding with vulkan again for this video'
                in window.backend.last_log)
        change(window, 'hwdec-current', 'vulkan')
        change(window, 'deinterlace-active', False)
        first_frame(window, fake, False)
        assert window.picture_rate().settled and window.picture_rate().fps == 25.0
    finally:
        window.close()


def test_a_next_file_in_the_same_format_settles_at_its_first_restart(tmp_path, monkeypatch, media):
    """mpv sends video-out-params/pixelformat only when it differs from the value last sent: the next file
    in the same format brings none, and its playback-restart (first frame through the filters) asks."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        frames(window, fake, 25.0, False)
        assert window.picture_rate().settled
        load(window, fake, files['Ep 2.mkv'], tracks=FLAGGED)
        loaded(window, 25.0)
        change(window, 'video-params', VIDEO)
        change(window, 'deinterlace-active', True)
        settle()
        assert not window.picture_rate().settled
        window._event({'event': 'playback-restart'})
        fake.reply(window, 'deinterlace-active', True)
        settle()
        rate = window.picture_rate()
        assert rate.settled and rate.fps == 50.0
        window._event({'event': 'playback-restart'})              # a seek: nothing asked again
        assert not window._frame_asking
        # mpv may send the frame's video-params after the playback-restart event: asked then.
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        loaded(window, 25.0)
        window._event({'event': 'playback-restart'})
        assert not window._frame_asking                         # no frame's video-params yet
        change(window, 'video-params', VIDEO)
        assert window._frame_asking == 1
        fake.reply(window, 'deinterlace-active', False)
        settle()
        assert window.picture_rate().settled and window.picture_rate().fps == 25.0
    finally:
        window.close()


@pytest.mark.parametrize('decoder', ['vulkan-copy', 'no', None])
def test_the_rate_settles_once_the_copy_back_decoder_runs(tmp_path, monkeypatch, media, decoder):
    """Vulkan, true interlaced (measured order): mpv deinterlaces, finds no deinterlacer for Vulkan frames,
    the decoder restarts as vulkan-copy, and the output format stays the same: the rate settles at 50
    when the copy-back decoder is reported, or software decoding instead (hwdec-current "no" or empty)."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        loaded(window, 25.0)
        change(window, 'video-params', VIDEO)
        change(window, 'deinterlace-active', True)
        change(window, 'hwdec-current', 'vulkan')
        window._deinterlacer_failed()
        change(window, 'video-out-params/pixelformat', 'yuv420p')
        fake.reply(window, 'deinterlace-active', True)
        settle()
        assert not window.picture_rate().settled and 'picture rate' not in window.backend.last_log
        change(window, 'hwdec-current', decoder)                    # the decoder restarted
        settle()
        rate = window.picture_rate()
        assert rate.settled and rate.fps == 50.0 and rate.deinterlaced
        assert 'Player: picture rate 50 fps: 25 fps video deinterlaced' in window.backend.last_log   # said: settled
    finally:
        window.close()


def test_a_file_found_progressive_earlier_is_not_deinterlaced_again(tmp_path, monkeypatch, media, checks):
    """Reopened or resumed in the same session: the remembered verdict holds from the first frame, so
    mpv does not deinterlace (nor switch decoder) before a second check."""
    folder, files = media
    film = str(files['Ep 1.mkv'])
    field_check.FieldCheck.CACHE[(*field_check.file_key(film), 1, None)] = PROGRESSIVE
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        assert window.field_verdict is PROGRESSIVE and sent(fake, 'deinterlace')[-1] == 'no'
        frames(window, fake, 25.0, False)
        assert checks == [] and window._deinterlace_value() == 'Auto · progressive picture, not deinterlaced'
        assert window.picture_rate().settled and window.picture_rate().fps == 25.0
        assert ("Player: Deinterlacing Auto: this file's picture was found progressive earlier in this session: "
                "not deinterlaced") in window.backend.last_log
    finally:
        window.close()


def test_a_verdict_remembered_in_one_edition_does_not_hold_in_another(tmp_path, monkeypatch, media, checks):
    """An edition is a timeline of its own: the progressive verdict of one leaves another deinterlaced from its
    first frame; the edition it was found in gets it again."""
    from luxacris import player_events
    folder, files = media
    film = str(files['Ep 1.mkv'])
    field_check.FieldCheck.CACHE[(*field_check.file_key(film), 1, 0)] = PROGRESSIVE
    monkeypatch.setattr(player_events, 'asked_edition', lambda window: 1)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        assert window.field_verdict is None and 'no' not in sent(fake, 'deinterlace')
        window.close_file()
        monkeypatch.setattr(player_events, 'asked_edition', lambda window: 0)
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        assert window.field_verdict is PROGRESSIVE and sent(fake, 'deinterlace')[-1] == 'no'
    finally:
        window.close()


def test_closing_the_file_or_a_failed_file_stops_the_check(tmp_path, monkeypatch, media, checks):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        frames(window, fake, 25.0, True)
        assert window.field_check.running
        window.close_file()
        assert not window.field_check.running
        load(window, fake, files['Ep 2.mkv'], tracks=FLAGGED)
        frames(window, fake, 25.0, True)
        assert window.field_check.running
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'unrecognized file format'})
        assert not window.field_check.running
    finally:
        window.close()


def test_a_file_on_a_network_drive_is_deinterlaced_unchecked(tmp_path, monkeypatch, media, checks):
    folder, files = media
    monkeypatch.setattr(field_check, '_drive_type', lambda path: field_check.DRIVE_REMOTE)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        frames(window, fake, 25.0, True)
        assert checks == [] and window.picture_rate().settled and window.picture_rate().fps == 50.0
        assert window._deinterlace_status() == (
            'Deinterlacing this video (its frames are marked interlaced; not checked: a network drive)')
    finally:
        window.close()


def test_off_means_off_and_progressive_video_is_not_checked(tmp_path, monkeypatch, media, checks):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, settings={'deinterlace': 'Off'})
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        frames(window, fake, 25.0, False)
        assert checks == [] and sent(fake, 'deinterlace')[-1] == 'no' and window._deinterlace_value() == 'Off'
        window.deinterlace.setCurrentText('Auto')
        assert sent(fake, 'deinterlace')[-1] == 'auto'
        change(window, 'deinterlace-active', False)                 # progressive frames: nothing to check
        settle()
        assert checks == [] and window._deinterlace_value() == 'Auto · not interlaced'
        change(window, 'deinterlace-active', True)
        settle()
        assert len(checks) == 1 and window.field_check.running
        window.deinterlace.setCurrentText('Off')                    # Off stops the check
        assert not window.field_check.running and window.field_verdict is None
        assert sent(fake, 'deinterlace')[-1] == 'no'
    finally:
        window.close()


@pytest.mark.parametrize('case', ['film', 'uhd', 'fast', 'vulkan', 'chosen', 'interlaced'])
def test_1080p_film_on_direct3d_11_decodes_with_the_copy_decoder(tmp_path, monkeypatch, media, checks, case):
    """On Direct3D 11 a progressive video up to 1920x1088 at film rates that d3d11va decodes is decoded with
    d3d11va-copy for this file, said once; not at 2160p, not above FILM_COPY_FPS, not on Vulkan, not where
    LUXACRIS_HWDEC chose the decoder, not while mpv deinterlaces; the next file starts again."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    monkeypatch.setattr(window, 'render_api', lambda: 'vulkan' if case == 'vulkan' else 'd3d11')
    if case == 'chosen':
        monkeypatch.setenv('LUXACRIS_HWDEC', 'd3d11va')
    else:
        monkeypatch.delenv('LUXACRIS_HWDEC', raising=False)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        change(window, 'hwdec-current', 'd3d11va')
        loaded(window, 50.0 if case == 'fast' else 23.976)
        if case == 'uhd':
            change(window, 'video-params', dict(VIDEO, w=3840, h=2160))
            change(window, 'video-out-params/pixelformat', 'nv12')
            fake.reply(window, 'deinterlace-active', False)
            settle()
        elif case == 'interlaced':
            first_frame(window, fake, True)
            verdict(window, INTERLACED)
        else:
            first_frame(window, fake, False)
        assert window.picture_rate().settled
        copies = sent(fake, 'file-local-options/hwdec')
        if case == 'film':
            assert copies == ['d3d11va-copy'] and window.film_copy == 'd3d11va-copy'
            assert ('Player: Decoding with d3d11va-copy for this video (1920x1080 at 23.976 fps on Direct3D 11: '
                    "d3d11va's frames wait for the decoder in the frame's time there)") in window.backend.last_log
            change(window, 'hwdec-current', 'd3d11va-copy')
            settle()
            assert 'd3d11va-copy at film rates' in window.decoder_notes()
            assert sent(fake, 'file-local-options/hwdec') == ['d3d11va-copy']      # once
            load(window, fake, files['Ep 2.mkv'], tracks=FLAGGED)
            assert window.film_copy == '' and 'film rates' not in window.decoder_notes()
        else:
            assert copies == [] and window.film_copy == ''
    finally:
        window.close()


# ------------------------------------------------------------------ a verdict's edition
def test_a_file_reopened_in_the_edition_it_played_keeps_its_field_verdict(tmp_path, monkeypatch, media, checks):
    """A file with several editions opened without choosing one is checked in the edition mpv plays (0), which
    the Discs feature stores; reopened asking for 0, its verdict holds from the first frame, no check again."""
    from test_local_disc import editions
    from test_local_player import loadfile
    folder, files = media
    ep1 = files['Ep 1.mkv']
    film = str(ep1)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, ep1, tracks=FLAGGED)
        editions(window, current=0)
        frames(window, fake, 25.0, True)
        assert checks == [(film, 1)], checks
        field_check.FieldCheck.CACHE[window.field_check.key] = PROGRESSIVE
        verdict(window, PROGRESSIVE)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        assert window.library.entry(ep1).extras.get('edition') == 0
        window.close_file()
        load(window, fake, ep1, tracks=FLAGGED)
        assert loadfile(fake)[4].get('edition') == '0' and window.field_verdict is PROGRESSIVE
        editions(window, current=0)
        frames(window, fake, 25.0, True)
        assert checks == [(film, 1)], checks
    finally:
        window.close()


@pytest.mark.parametrize('kept, asked', [(None, 1), (1, None), (0, 1)])
def test_a_field_verdict_holds_only_in_the_edition_it_was_kept_for(tmp_path, monkeypatch, media, checks, kept,
                                                                   asked):
    from luxacris import player_events
    folder, files = media
    film = str(files['Ep 1.mkv'])
    key = (*field_check.file_key(film), 1, kept)
    field_check.FieldCheck.CACHE[key] = PROGRESSIVE
    monkeypatch.setattr(player_events, 'asked_edition', lambda window: asked)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        assert window.field_verdict is None and 'no' not in sent(fake, 'deinterlace')
    finally:
        window.close()
        field_check.FieldCheck.CACHE.pop(key, None)


# ------------------------------------------------------------------ the edition a load asked
def test_a_reload_before_mpv_names_the_editions_keeps_the_edition_and_its_verdict(
        tmp_path, monkeypatch, media, checks):
    """The renderer reopens edition 0 before mpv lists the editions. Its verdict holds from the first frame."""
    from test_local_disc import editions
    from test_local_player import loadfile
    folder, files = media
    ep1 = files['Ep 1.mkv']
    film = str(ep1)
    key = (*field_check.file_key(film), 1, 0)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, ep1, tracks=FLAGGED)
        editions(window, current=0)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        assert window.library.entry(ep1).extras.get('edition') == 0
        window.close_file()
        field_check.FieldCheck.CACHE[key] = PROGRESSIVE
        load(window, fake, ep1, tracks=FLAGGED)
        assert loadfile(fake)[4].get('edition') == '0' and window.field_verdict is PROGRESSIVE
        window.open_source(resume=True)
        assert loadfile(fake)[4]['edition'] == '0'
        load(window, fake, None, open=False, tracks=FLAGGED)
        assert window.field_verdict is PROGRESSIVE and sent(fake, 'deinterlace')[-1] == 'no'
        editions(window, current=0)
        frames(window, fake, 25.0, True)
        assert checks == []
    finally:
        window.close()


def test_a_reload_of_the_edition_playing_keeps_its_verdict(tmp_path, monkeypatch, media, checks):
    """After a renderer restart the file reopens in the edition mpv played. The default edition's verdict
    holds from the first frame."""
    from test_local_disc import editions
    from test_local_player import loadfile
    folder, files = media
    ep1 = files['Ep 1.mkv']
    film = str(ep1)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, ep1, tracks=FLAGGED)
        editions(window, current=0)
        frames(window, fake, 25.0, True)
        assert checks == [(film, 1)], checks
        field_check.FieldCheck.CACHE[window.field_check.key] = PROGRESSIVE
        verdict(window, PROGRESSIVE)
        window.open_source(resume=True)
        assert loadfile(fake)[4].get('edition') == '0'
        load(window, fake, None, open=False, tracks=FLAGGED)
        assert window.field_verdict is PROGRESSIVE
        editions(window, current=0)
        frames(window, fake, 25.0, True)
        assert checks == [(film, 1)], checks
    finally:
        window.close()


def test_a_check_started_before_mpv_named_the_editions_holds_where_the_edition_played_is_asked_for(
        tmp_path, monkeypatch, media, checks):
    """A check of a load that asked for no edition, started before mpv named the editions: its verdict is kept
    under the default's id too, which the Discs feature stores with the file and the next opening asks for."""
    from test_local_disc import editions
    from test_local_player import loadfile
    folder, files = media
    ep1 = files['Ep 1.mkv']
    film = str(ep1)
    none_key, one_key = ((*field_check.file_key(film), 1, edition) for edition in (None, 1))
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, ep1, tracks=FLAGGED)
        frames(window, fake, 25.0, True)
        assert checks == [(film, 1)], checks                   # no edition known yet
        editions(window, current=1)
        field_check.FieldCheck.CACHE[none_key] = PROGRESSIVE    # as _finish keeps it under the started key
        verdict(window, PROGRESSIVE)
        assert field_check.FieldCheck.CACHE.get(one_key) is PROGRESSIVE
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 120.0})
        window._record_current()
        window.close_file()
        load(window, fake, ep1, tracks=FLAGGED)
        assert loadfile(fake)[4].get('edition') == '1' and window.field_verdict is PROGRESSIVE
    finally:
        window.close()


def test_naming_the_default_shares_only_its_verdicts_for_this_file(media, checks):
    film, other = (field_check.file_key(media[1][name]) for name in ('Ep 1.mkv', 'Ep 2.mkv'))
    cache = field_check.FieldCheck.CACHE
    original = {(*film, 1, None): PROGRESSIVE, (*film, 2, 0): INTERLACED, (*film, 3, 1): UNSURE,
                (*film, 4, None): PROGRESSIVE, (*film, 4, 0): INTERLACED,
                (*other, 1, None): INTERLACED, (*other, 2, 0): PROGRESSIVE}
    cache.update(original)
    field_check.FieldCheck.name_default(str(media[1]['Ep 1.mkv']), 0)
    assert cache == {**original, (*film, 1, 0): PROGRESSIVE, (*film, 2, None): INTERLACED}


def test_a_load_that_asked_for_no_edition_is_checked_in_the_one_mpv_plays(tmp_path, monkeypatch, media, checks):
    """No edition asked, and mpv names its default (1): the helper also plays the default."""
    from test_local_disc import editions
    folder, files = media
    film = str(files['Ep 1.mkv'])
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        editions(window, current=1)
        frames(window, fake, 25.0, True)
        assert checks == [(film, 1)]
        field_check.FieldCheck.CACHE[window.field_check.key] = PROGRESSIVE
        verdict(window, PROGRESSIVE)
        assert field_check.FieldCheck.remembered(film) is PROGRESSIVE
        assert field_check.FieldCheck.remembered(film, 1) is PROGRESSIVE
    finally:
        window.close()


@pytest.mark.parametrize('current_first', [True, False], ids=['current-first', 'list-first'])
def test_naming_the_default_after_the_check_keeps_its_verdict(tmp_path, monkeypatch, media, checks, current_first):
    from test_local_disc import EDITIONS
    from test_local_player import loadfile
    path = media[1]['Ep 1.mkv']
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, path, tracks=FLAGGED)
        frames(window, fake, 25.0, True)
        field_check.FieldCheck.CACHE[window.field_check.key] = PROGRESSIVE
        verdict(window, PROGRESSIVE)
        properties = [('current-edition', 1), ('edition-list', EDITIONS)]
        for name, value in properties if current_first else reversed(properties):
            change(window, name, value)
        change(window, 'time-pos', 120.0)
        window.close_file()
        load(window, fake, path, tracks=FLAGGED)
        assert loadfile(fake)[4]['edition'] == '1' and window.field_verdict is PROGRESSIVE
        assert sent(fake, 'deinterlace')[-1] == 'no' and checks == [(str(path), 1)]
    finally:
        window.close()


@pytest.mark.parametrize('named_before_check_ends', [True, False], ids=['before-verdict', 'after-verdict'])
def test_naming_an_explicitly_requested_edition_keeps_its_verdict_separate(
        tmp_path, monkeypatch, media, checks, named_before_check_ends):
    from test_local_disc import editions
    path = media[1]['Ep 1.mkv']
    film = str(path)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.library.record(path, 120, 3000, extras={'edition': 0})
        load(window, fake, path, tracks=FLAGGED)
        frames(window, fake, 25.0, True)
        if named_before_check_ends:
            editions(window, current=0)
        field_check.FieldCheck.CACHE[window.field_check.key] = PROGRESSIVE
        verdict(window, PROGRESSIVE)
        if not named_before_check_ends:
            editions(window, current=0)
        assert checks == [(film, 1, 0)]
        assert field_check.FieldCheck.remembered(film, 0) is PROGRESSIVE
        assert field_check.FieldCheck.remembered(film) is None
    finally:
        window.close()


def test_the_defaults_numbered_verdict_holds_on_the_next_default_open(tmp_path, monkeypatch, media, checks):
    from test_local_disc import editions
    from test_local_player import loadfile
    path = media[1]['Ep 1.mkv']
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        field_check.FieldCheck.CACHE[(*field_check.file_key(path), 1, 1)] = PROGRESSIVE
        load(window, fake, path, tracks=FLAGGED)
        assert window.field_verdict is None
        editions(window, current=1)
        window.close_file()
        window.library.forget(path)
        load(window, fake, path, tracks=FLAGGED)
        assert 'edition' not in loadfile(fake)[4]
        assert window.field_verdict is PROGRESSIVE and sent(fake, 'deinterlace')[-1] == 'no'
    finally:
        window.close()


def test_default_edition_reports_belong_to_the_file_that_started(tmp_path, monkeypatch, media, checks):
    from test_local_disc import editions
    first, second = (media[1][name] for name in ('Ep 1.mkv', 'Ep 2.mkv'))
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        for path in (first, second):
            field_check.FieldCheck.CACHE[(*field_check.file_key(path), 1, None)] = PROGRESSIVE
        load(window, fake, first, tracks=FLAGGED)
        editions(window, current=0)
        assert field_check.FieldCheck.remembered(str(second), 0) is None
        window.open_path(second)
        change(window, 'current-edition', 0)   # a final report before the next start-file
        load(window, fake, None, open=False, tracks=FLAGGED)
        editions(window, current=1)
        assert field_check.FieldCheck.remembered(str(second), 0) is None
        assert field_check.FieldCheck.remembered(str(second), 1) is PROGRESSIVE
        assert field_check.FieldCheck.remembered(str(first), 1) is None
    finally:
        window.close()


# ------------------------------------------------------------------------------- film in 3:2 pulldown
NTSC = 30000 / 1001
FILM = decide([TELECINE[0]] * 6, 0.9)
FILM_SUMMARY = '366 frames from 6 places: 0 progressive, 366 interlaced, 0 undetermined; 3:2 pulldown in 6 places'


def film_times(step):
    """The frames' times before the rate step (player_rate.film_times), at a rate's frame step."""
    return (f"setpts='if(isnan(PREV_INPTS),round(PTS*TB/({step}))*({step})/TB+0.002/TB,"
            f"PREV_OUTPTS+if(lt(PTS-PREV_INPTS,-1/TB),({step})/TB,PTS-PREV_INPTS))'")


FILM_FILTER = (f'@luxacris-film:lavfi=[{film_times("1001/30000")},'
               'fps=30000/1001:eof_action=pass,tpad=stop=1:stop_mode=clone,split[film][match];'
               '[match]format=yuv420p|yuv422p|yuv444p|yuv411p|yuv440p[matched];'
               '[matched][film]fieldmatch=order=tff:ppsrc=1:combmatch=full,bwdif=mode=send_frame:deint=interlaced,'
               'decimate]')
WAITING = ('Deinterlacing this video until its film frames are restored: the picture is film in 3:2 pulldown '
           f'(checked {FILM_SUMMARY})')


def film_at_30():
    """FILM_FILTER for a video at 30 frames a second."""
    return FILM_FILTER.replace(film_times('1001/30000'), film_times('1/30')).replace('fps=30000/1001', 'fps=30')


def unrestored(reason):
    return ('Deinterlacing this video: the picture is film in 3:2 pulldown, but its film frames are not restored: '
            f'{reason} (checked {FILM_SUMMARY})')


def filters(fake):
    return [call[1:] for call in fake.named('vf')]


def test_the_film_filters_give_the_files_last_film_frames():
    """mpv gives a file's last frame no end time, and the rate step passes it (eof_action=pass) only where its time
    lies after its place on the rate's grid; field matching holds back one frame at the end. The frames' times go on
    the grid from the first frame's place, 2 ms after it (field_check.FILM_LEAD), each later one its own step after the
    one before, so the last frame lies after its place whatever the file's times are rounded to, and a copy of it
    follows for field matching (measured on our mpv: without them a telecined clip's last film frames are lost, and
    with Matroska's millisecond times a last frame whose time rounds down is lost; test_picture_rate_mpv.py plays
    films to their end). A time going back more than a second is one frame's step instead."""
    assert player_rate.RateMixin.film_filter('tff', NTSC).startswith(
        f'@luxacris-film:lavfi=[{film_times("1001/30000")},fps=30000/1001:eof_action=pass,'
        'tpad=stop=1:stop_mode=clone,split[film][match];')
    assert player_rate.RateMixin.film_filter('tff', 30.0).startswith(
        f'@luxacris-film:lavfi=[{film_times("1/30")},fps=30:eof_action=pass,tpad=stop=1:stop_mode=clone,')
    assert field_check.FILM_LEAD == 0.002


def restored(window, fake, decoder='no'):
    """A 29.97 file marked interlaced, decoded by `decoder`, found to be film in 3:2 pulldown; mpv stops
    deinterlacing once the film filter is in."""
    change(window, 'video-target-params/pixelformat', 'rgba8')
    change(window, 'hwdec-current', decoder)
    frames(window, fake, NTSC, True)
    verdict(window, FILM)
    change(window, 'deinterlace-active', False)
    settle()


def test_film_in_3_2_pulldown_has_its_film_frames_restored(tmp_path, monkeypatch, media, checks):
    """Software decoding: the film verdict sends deinterlace=no and the film filter (a labelled entry, for the order
    idet read) in one pass; the rate settles at 23.976 once mpv no longer deinterlaces, and Dithering, the row, the
    status, the overlay, the stages and the Playback log go by it; the next file starts without the filter, and a
    file closed takes it out of mpv's chain."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        change(window, 'video-target-params/pixelformat', 'rgba8')
        change(window, 'hwdec-current', 'no')
        frames(window, fake, NTSC, True)
        assert window.picture_rate().fps == pytest.approx(60000 / 1001) and not window.picture_rate().settled
        verdict(window, FILM)
        assert sent(fake, 'deinterlace')[-1] == 'no' and filters(fake) == [('add', FILM_FILTER)]
        assert not window.picture_rate().settled                    # until mpv has stopped deinterlacing
        assert window._deinterlace_status() == WAITING
        assert not window.picture_rate().film and window._deinterlace_value() == 'Auto · active'
        change(window, 'deinterlace-active', False)
        settle()
        rate = window.picture_rate()
        assert rate.settled and rate.film and not rate.deinterlaced and rate.fps == pytest.approx(24000 / 1001)
        assert window.filtered_fps() == pytest.approx(24000 / 1001) and window.video_fps == pytest.approx(NTSC)
        assert window._deinterlace_value() == 'Auto · film frames restored'
        assert window._deinterlace_status() == ('Film frames restored: the picture is film in 3:2 pulldown, shown '
                                                f'at 23.976 fps (checked {FILM_SUMMARY})')
        assert 'Deinterlacing: Auto · film frames restored (3:2 pulldown) · on the CPU' in [
            line.strip() for line in window.info_lines()]
        assert 'Deinterlace' in window.active_stages()
        assert window.dither_method == 'ed'
        assert window.dither_status == 'Error diffusion · 8-bit output · 23.976 fps video (film restored)'
        assert ('Player: Deinterlacing Auto: the frames are marked interlaced; the picture is film in 3:2 pulldown '
                f'({FILM_SUMMARY}, 0.9 s): its film frames are restored') in window.backend.last_log
        assert ('Player: picture rate 23.976 fps: 29.97 fps video in 3:2 pulldown, its film frames restored; '
                'Motion, Dithering and Refresh rate use it') in window.backend.last_log
        load(window, fake, files['Ep 2.mkv'], tracks=FLAGGED)
        assert filters(fake)[-1] == ('remove', '@luxacris-film') and sent(fake, 'deinterlace')[-1] == 'auto'
        assert window._film_sent == '' and window.field_verdict is None
        restored(window, fake)
        assert filters(fake)[-1] == ('add', FILM_FILTER)
        window.close_file()
        assert filters(fake)[-1] == ('remove', '@luxacris-film') and window._film_sent == ''
    finally:
        window.close()


def test_refresh_rate_matches_the_restored_film_once(tmp_path, monkeypatch, media, checks):
    """Full screen with Same rate: never 59.94 Hz for the deinterlaced pictures first, one switch, to 23.976 Hz."""
    window, fake, refresh, modes = playing(tmp_path, monkeypatch, media, rates=(23, 24, 50, 59, 60))
    try:
        frames(window, fake, NTSC, True)
        assert modes.calls == []
        verdict(window, FILM)
        assert modes.calls == []
        change(window, 'deinterlace-active', False)
        settle()
        assert modes.calls == [('switch', r'\\.\DISPLAY1', 23)]
        assert refresh.status_line() == 'Now 23.976 Hz for 23.976 fps video (film restored) · desktop 60 Hz'
    finally:
        window.close()


@pytest.mark.parametrize('api', ['d3d11', 'vulkan', 'vulkan-early'])
def test_film_on_a_zero_copy_decoder_waits_for_its_copy_back_decoder(tmp_path, monkeypatch, media, checks, api):
    """The film's filters run on the CPU. d3d11va deinterlaces its frames on the GPU: the film verdict switches
    this file to d3d11va-copy (Fit counts the new decoder's frames afresh) and mpv deinterlaces until that decoder
    runs; then the filter goes in. On Vulkan the deinterlacer already took vulkan-copy (measured order): the
    filter goes in at once, with no second decoder switch, or, where the verdict comes before mpv reports
    vulkan-copy (measured too), once it does."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        if api == 'vulkan':
            change(window, 'hwdec-current', 'vulkan')
            loaded(window, NTSC)
            window._deinterlacer_failed()                   # mpv: no deinterlacer for vulkan frames
            change(window, 'hwdec-current', 'vulkan-copy')
            first_frame(window, fake, True)
            verdict(window, FILM)
            decoder = 'vulkan-copy'
            note = 'vulkan-copy: film in 3:2 pulldown has its film frames restored on the CPU'
        elif api == 'vulkan-early':
            change(window, 'hwdec-current', 'vulkan')
            loaded(window, NTSC)
            window._deinterlacer_failed()
            first_frame(window, fake, True)
            verdict(window, FILM)                           # mpv has not reported vulkan-copy yet
            assert sent(fake, 'file-local-options/hwdec') == ['vulkan-copy'] and filters(fake) == []
            assert not window.picture_rate().settled
            change(window, 'hwdec-current', 'vulkan-copy')
            settle()
            decoder = 'vulkan-copy'
            note = 'vulkan-copy: film in 3:2 pulldown has its film frames restored on the CPU'
        else:
            renders = []
            monkeypatch.setattr(window, '_tier_rendering_again', lambda: renders.append(window.hwdec))
            change(window, 'hwdec-current', 'd3d11va')
            frames(window, fake, NTSC, True)
            before = len(renders)
            verdict(window, FILM)
            assert sent(fake, 'file-local-options/hwdec') == ['d3d11va-copy'] and renders[before:] == ['d3d11va']
            assert filters(fake) == [] and 'no' not in sent(fake, 'deinterlace')
            window.apply_picture()                          # before mpv reports it: not asked for again
            assert sent(fake, 'file-local-options/hwdec') == ['d3d11va-copy'] and renders[before:] == ['d3d11va']
            assert not window.picture_rate().settled and window._deinterlace_status() == WAITING
            assert ('Player: Deinterlacing Auto: film in 3:2 pulldown, its film frames restored on the CPU: '
                    'decoding with d3d11va-copy for this video') in window.backend.last_log
            change(window, 'hwdec-current', 'd3d11va-copy')
            settle()
            decoder = 'd3d11va-copy'
            note = "d3d11va-copy: chosen to restore this video's film frames (3:2 pulldown) on the CPU"
        assert sent(fake, 'file-local-options/hwdec') == [decoder]
        assert filters(fake) == [('add', FILM_FILTER)] and sent(fake, 'deinterlace')[-1] == 'no'
        change(window, 'deinterlace-active', False)
        settle()
        assert window.picture_rate().settled and window.picture_rate().fps == pytest.approx(24000 / 1001)
        assert note in window.decoder_notes()
        lines = [line.strip() for line in window.info_lines()]      # the overlay wraps the long line at a ' · '
        assert 'Deinterlacing: Auto · film frames restored (3:2 pulldown)' in lines
        assert f'on the CPU (decoder {decoder})' in lines
    finally:
        window.close()


def test_a_film_filter_mpv_disables_leaves_the_file_deinterlaced_and_says_why(tmp_path, monkeypatch, media,
                                                                              checks):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        restored(window, fake)
        assert window.picture_rate().film
        window._event({'event': 'log-message', 'level': 'error', 'prefix': 'vf',
                       'text': 'Disabling filter luxacris-film because it has failed.\n'})
        assert filters(fake)[-1] == ('remove', '@luxacris-film') and sent(fake, 'deinterlace')[-1] == 'auto'
        change(window, 'deinterlace-active', True)
        settle()
        rate = window.picture_rate()
        assert rate.settled and rate.deinterlaced and not rate.film and rate.fps == pytest.approx(60000 / 1001)
        reason = "mpv's filter for it failed (the Playback log has mpv's words)"
        assert window._deinterlace_status() == ('Deinterlacing this video: the picture is film in 3:2 pulldown, but '
                                                f'its film frames are not restored: {reason} (checked {FILM_SUMMARY})')
        assert (f"Player: Deinterlacing Auto: the film's frames could not be restored: {reason}; deinterlaced"
                in window.backend.last_log)
        window.apply_picture()                                      # not tried again for this file
        assert [f for f in filters(fake) if f[0] == 'add'] == [('add', FILM_FILTER)]
    finally:
        window.close()


@pytest.mark.parametrize('fps, reason', [(25.0, "the video plays at 25 fps, not the pulldown's 29.97 or 30"),
                                         (None, "the video's frame rate is not known")])
def test_film_at_another_rate_is_deinterlaced_and_says_why(tmp_path, monkeypatch, media, checks, fps, reason):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        change(window, 'hwdec-current', 'no')
        frames(window, fake, fps, True)
        verdict(window, FILM)
        assert filters(fake) == [] and 'no' not in sent(fake, 'deinterlace')
        assert window._deinterlace_status() == ('Deinterlacing this video: the picture is film in 3:2 pulldown, but '
                                                f'its film frames are not restored: {reason} (checked {FILM_SUMMARY})')
        assert ('the picture is film in 3:2 pulldown (366 frames from 6 places: 0 progressive, 366 interlaced, '
                f'0 undetermined; 3:2 pulldown in 6 places, 0.9 s): deinterlaced, its film frames not restored: '
                f'{reason}') in window.backend.last_log
    finally:
        window.close()


def test_a_rate_known_after_the_check_restores_the_film(tmp_path, monkeypatch, media, checks):
    """A file with no frame rate of its own: mpv's estimate (at the field rate while it deinterlaces) may come
    after the check; the film's frames are restored then, and the estimate read while they are counts 4 of 5."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        change(window, 'hwdec-current', 'no')
        frames(window, fake, None, True)
        verdict(window, FILM)
        assert filters(fake) == []
        window._take_estimate(60000 / 1001)
        settle()
        # the filters are given the rate in the chain itself (fps=30000/1001): for such a file mpv hands lavfi a rate
        # of 0, which decimation refuses (tests/test_picture_rate_mpv.py feeds the real filters that)
        assert window.video_fps == pytest.approx(NTSC) and filters(fake) == [('add', FILM_FILTER)]
        change(window, 'deinterlace-active', False)
        settle()
        assert window.picture_rate().fps == pytest.approx(24000 / 1001)
        assert window._video_rate_of(24000 / 1001) == pytest.approx(NTSC)
    finally:
        window.close()


def test_off_takes_the_film_filter_out_and_auto_puts_it_back(tmp_path, monkeypatch, media, checks):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        restored(window, fake)
        window.deinterlace.setCurrentText('Off')
        assert filters(fake)[-1] == ('remove', '@luxacris-film') and sent(fake, 'deinterlace')[-1] == 'no'
        assert window._deinterlace_value() == 'Off' and not window.picture_rate().film
        assert window.picture_rate().fps == pytest.approx(NTSC)          # Off: mpv's frames as they are
        followed = []
        monkeypatch.setattr(window, '_motion_rates_changed', lambda *a, **k: followed.append('motion'))
        monkeypatch.setattr(window, '_follow_screen', lambda: followed.append('screen'))
        window.deinterlace.setCurrentText('Auto')
        assert filters(fake)[-1] == ('add', FILM_FILTER) and sent(fake, 'deinterlace')[-1] == 'no'
        assert window.picture_rate().film
        assert {'motion', 'screen'} <= set(followed)         # Motion's rate, Fit's budget and the sound's delay
    finally:
        window.close()


def test_field_matchings_line_for_each_combed_frame_is_logged_once_a_video(tmp_path, monkeypatch, media, checks):
    """FFmpeg's field matching warns of each frame it leaves combed: the first line of a video is logged, the rest
    counted and said once at the next video, so mpv's other lines stay in last_log."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        restored(window, fake)
        line = '[ffmpeg] Parsed_fieldmatch_0: Frame #{} at {:.3f} is still interlaced\n'
        burst = ''.join(line.format(n, n / 29.97) for n in range(140, 400)) + '[vo/gpu-next] a line of mpv\n'
        window.backend._lines('stderr', burst.encode())
        assert window.backend.last_log.count('is still interlaced') == 1 and 'Frame #140 at' in window.backend.last_log
        assert window.backend.last_log.endswith('[vo/gpu-next] a line of mpv') and window.backend.still_combed == 260
        window.backend._lines('stderr', line.format(400, 13.35).encode())
        assert window.backend.last_log.count('is still interlaced') == 1
        load(window, fake, files['Ep 2.mkv'], tracks=FLAGGED)
        assert ("Player: film in 3:2 pulldown: mpv's field matching left 261 frames of the last video combed and "
                "deinterlaced each (its line is logged once a video)") in window.backend.last_log
        assert window.backend.still_combed == 0
        window.backend._lines('stderr', line.format(3, 0.1).encode())
        assert 'Frame #3 at 0.100 is still interlaced' in window.backend.last_log
        load(window, fake, files['Ep 10.mkv'], tracks=FLAGGED)          # one frame: its own line says it all
        assert 'left 1 frames' not in window.backend.last_log and window.backend.still_combed == 0
        window.backend._lines('stderr', (line.format(5, 0.2) + line.format(6, 0.23)).encode())
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        assert ("Player: film in 3:2 pulldown: mpv's field matching left 2 frames of the last video combed and "
                "deinterlaced each") in window.backend.last_log
    finally:
        window.close()


@pytest.mark.parametrize('fps, rate', [(29.97003, '30000/1001'), (30.0, '30')])
def test_film_at_mpvs_own_ntsc_rate_or_at_30_is_restored_at_that_rate(tmp_path, monkeypatch, media, checks, fps, rate):
    """mpv reports a Matroska file's 29.97 as 29.97003; telecine at 30 fps is restored to 24. The filters are given the
    nominal rate."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        change(window, 'hwdec-current', 'no')
        frames(window, fake, fps, True)
        verdict(window, FILM)
        assert filters(fake) == [('add', FILM_FILTER if rate == '30000/1001' else film_at_30())]
        change(window, 'deinterlace-active', False)
        settle()
        assert window.picture_rate().film and window.picture_rate().fps == pytest.approx(fps * 4 / 5)
    finally:
        window.close()


@pytest.mark.parametrize('chroma, named', [('mpeg2/4/h264', 'left'), ('uhd', 'topleft'), ('mpeg1/jpeg', 'center'),
                                           ('top', 'top'), ('bottom-left', 'bottomleft'), ('bottom', 'bottom'),
                                           ('unknown', None), (None, None)])
def test_the_film_filters_name_the_decoded_chroma_location_again(tmp_path, monkeypatch, media, checks, chroma, named):
    """FILM_CHROMA: field matching takes a copy-back decoder's frames converted, without their chroma location; the
    chain ends by naming the decoded frames' (mpv's video-params) in FFmpeg's words; an unknown one is left unnamed."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        change(window, 'hwdec-current', 'no')
        frames(window, fake, NTSC, True)
        change(window, 'video-params', {'w': 1920, 'h': 1080, **({'chroma-location': chroma} if chroma else {})})
        verdict(window, FILM)
        tail = f',scale=out_chroma_loc={named}]' if named else ']'
        assert filters(fake) == [('add', FILM_FILTER[:-1] + tail)]
    finally:
        window.close()


@pytest.mark.parametrize('w, h, kept', [(1920, 1088, True), (1440, 1080, True), (1921, 1080, False),
                                        (1920, 1089, False), (3840, 2160, False)])
def test_film_above_the_size_its_cpu_filters_keep_up_with_is_deinterlaced_and_says_why(tmp_path, monkeypatch, media,
                                                                                      checks, w, h, kept):
    """FILM_MAX_SIZE: per 29.97 frame the filters took 12.4 ms of a CPU core at 1080 and 46 ms at 2160, over the
    33.4 ms a frame lasts."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        change(window, 'hwdec-current', 'no')
        frames(window, fake, NTSC, True)
        change(window, 'video-params', {**VIDEO, 'w': w, 'h': h})
        verdict(window, FILM)
        if kept:
            assert filters(fake) == [('add', FILM_FILTER)]
            return
        reason = f'at {w}x{h} the CPU filters it needs cannot keep up (up to 1920x1088)'
        assert filters(fake) == [] and 'no' not in sent(fake, 'deinterlace')
        assert window._deinterlace_status() == unrestored(reason)
        assert f'deinterlaced, its film frames not restored: {reason}' in window.backend.last_log
    finally:
        window.close()


def test_the_film_filter_leaves_mpvs_chain_before_the_next_file_loads(tmp_path, monkeypatch, media, checks):
    """mpv runs commands in order: the filter is out before loadfile, so the next file's frames (zero-copy on Direct3D
    11) never meet it; a failure line of the last file's filter coming after that changes nothing."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        restored(window, fake)
        fake.clear()
        window.open_path(files['Ep 2.mkv'])
        names = [call[0] for call in fake.calls]
        assert fake.calls.index(('vf', 'remove', '@luxacris-film')) < names.index('loadfile')
        assert window._film_sent == ''
        # until the next file starts, the last file's verdict sends nothing (its frames would meet the filter)
        window.apply_picture()
        window._film_decoder_changed()
        assert filters(fake) == [('remove', '@luxacris-film')] and window._film_sent == ''
        load(window, fake, files['Ep 2.mkv'], tracks=FLAGGED, open=False)
        applied = len(sent(fake, 'deinterlace'))
        window._event({'event': 'log-message', 'level': 'error', 'prefix': 'vf',
                       'text': 'Disabling filter luxacris-film because it has failed.\n'})
        assert window.pulldown_off == '' and len(sent(fake, 'deinterlace')) == applied
        assert 'could not be restored' not in window.backend.last_log
        fake.clear()
        window.open_path(files['Ep 10.mkv'])
        assert filters(fake) == []                  # no filter in mpv's chain: nothing taken out
    finally:
        window.close()


def drops(window, asked, position, combed=0):
    """A read of the Playback log's record of dropped frames: no frame dropped, the video at `position`, mpv asked at
    `asked` (time.monotonic()); field matching has left `combed` frames combed in this video so far."""
    window.backend.still_combed = combed
    window._drops_read(f'0/0/0/no/{position}', window.source, asked, window._drops_run)


def film_playing(tmp_path, monkeypatch, media, fps=NTSC):
    """Film in 3:2 pulldown at `fps`, its film frames restored (restored()), the settling time after the change of
    mpv's chain over."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
    change(window, 'video-target-params/pixelformat', 'rgba8')
    change(window, 'hwdec-current', 'no')
    frames(window, fake, fps, True)
    window._drops_quiet = 0.0                       # the file's own settling time over
    verdict(window, FILM)
    assert window._drops_quiet > time.monotonic()   # the film's filters change mpv's chain: a new settling time
    change(window, 'deinterlace-active', False)
    settle()
    assert window._film_running()
    window._drops_quiet = 0.0
    return window, fake


@pytest.mark.parametrize('speed', [1.0, 2.0])
def test_film_whose_filters_fall_behind_is_let_go_and_says_why(tmp_path, monkeypatch, media, checks, speed):
    """FILM_PACE, FILM_SLOW_READS: the video played less than 0.9 of the time (at the playback speed) in three reads
    in a row; a read in time starts the count again, a read in the settling time or a jump back only starts it. The
    reason gives the read's time and the video's progress in it rounded down: never the pace itself (1.8 s in 2.0 s)."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        monkeypatch.setattr(window, 'playback_speed', lambda: speed)
        step = 2 * 0.9 * speed                      # FILM_PACE, as measured
        position, asked = 10.0, 100.0

        def read(played, at=2.0):
            nonlocal position, asked
            position, asked = position + played, asked + at
            drops(window, asked, position)
        read(0)                                     # the count starts
        read(2.25 * speed, 2.5)                     # exactly at the pace (0.9 of 2.5 s, exact in binary): keeping up
        read(2.25 * speed, 2.5)
        read(step + 1e-6)                           # at the pace: keeping up
        read(step - 1e-3)
        read(step - 1e-3)                           # behind twice
        read(2 * speed)                             # in time: the count starts again
        read(step - 1e-3)
        read(step - 1e-3)
        read(-5.0)                                  # looped back: the count starts again
        read(step - 1e-3)
        read(step - 1e-3)
        window._drops_quiet = asked + 10            # the settling time after a change of the player's own
        read(step - 1e-3)
        read(step - 1e-3)
        window._drops_quiet = 0.0
        read(step - 1e-3)
        read(step - 1e-3)                           # behind twice in a row: kept
        assert window._film_running() and window.pulldown_off == '' and filters(fake) == [('add', FILM_FILTER)]
        told = []
        monkeypatch.setattr(window, 'picture_rate_changed', lambda: told.append(window.picture_rate()))
        read(1.83 * speed, 2.04)                    # behind three times in a row, in a read of 2.04 s
        at, asked_for = ('', '') if speed == 1 else (f' at {speed:g}×', f', not {2 * speed:.1f} s')
        # 1.83 s in 2.04 is 1.79 in 2.0 (3.59 at 2×): 1.7 (3.5) rounded down, never the pace (1.8, 3.6)
        reason = (f'the CPU filters it needs fell behind{at} (the video played {"1.7" if speed == 1 else "3.5"} s in '
                  '2.0 s'
                  f'{asked_for})')
        assert window.pulldown_off == reason
        assert filters(fake)[-1] == ('remove', '@luxacris-film') and sent(fake, 'deinterlace')[-1] == 'auto'
        assert (f"Player: Deinterlacing Auto: the film's frames are no longer restored: {reason}; deinterlaced"
                in window.backend.last_log)
        settle()
        assert told and not told[-1].film           # Refresh rate and Dithering hear of it before mpv's next report
        change(window, 'deinterlace-active', True)
        settle()
        assert window._deinterlace_status() == unrestored(reason)
        window.apply_picture()                      # not tried again for this file
        assert [f for f in filters(fake) if f[0] == 'add'] == [('add', FILM_FILTER)]
    finally:
        window.close()


@pytest.mark.parametrize('fps, speed', [(NTSC, 1.0), (30.0, 1.0), (30.0, 2.0)])
def test_film_with_frames_left_combed_by_field_matching_is_let_go_and_says_why(tmp_path, monkeypatch, media, checks,
                                                                               fps, speed):
    """FILM_COMBED_SHARE of the frames (by the video's rate and the time it played: at 2× twice the frames of the
    2 s between reads) left combed in two reads in a row: interlaced motion beside the film the check's places did not
    show (at 30 fps a quarter of 2 s's frames is 15 exactly, which counts)."""
    window, fake = film_playing(tmp_path, monkeypatch, media, fps)
    try:
        monkeypatch.setattr(window, 'playback_speed', lambda: speed)
        bound = math.ceil(window.FILM_COMBED_SHARE * 2 * speed * fps)
        assert bound == 15 * speed
        combed, asked, position = 0, 100.0, 10.0

        def read(left):
            nonlocal combed, asked, position
            combed, asked, position = combed + left, asked + 2.0, position + 2.0 * speed
            drops(window, asked, position, combed)
        read(0)
        read(bound - 1)
        read(bound)
        read(bound - 1)                             # under the share: the count starts again
        read(bound)
        assert window._film_running() and window.pulldown_off == ''
        read(bound)
        reason = (f'the picture has interlaced motion beside the film (field matching left {bound} of '
                  f'{round(2 * speed * fps)} frames combed)')
        assert window.pulldown_off == reason and filters(fake)[-1] == ('remove', '@luxacris-film')
        change(window, 'deinterlace-active', True)
        settle()
        assert window._deinterlace_status() == unrestored(reason)
    finally:
        window.close()


def test_a_shader_that_holds_the_render_is_not_the_film_filters_falling_behind(tmp_path, monkeypatch, media, checks):
    """libplacebo's line on a shader compile (player_motion.STALL) between two reads: the video stood still for the
    renderer, not for the filters, and the count starts again; behind three times in a row after it, the film is let
    go."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        position, asked = 10.0, time.monotonic() - 6.0
        stall = b'[vo/gpu-next/libplacebo] Spent 3618.153 ms translating HLSL to DXBC (slow!)\n'

        def read(played):
            nonlocal position, asked
            position, asked = position + played, asked + 2.0
            drops(window, asked, position)
        read(0)
        read(0.1)
        read(0.1)                                   # behind twice
        window.backend._lines('stderr', stall)      # logged after this read was asked, before the next
        read(0.1)                                   # the stall's read: the count starts again
        read(0.1)
        read(0.1)
        assert window._film_running() and window.pulldown_off == ''
        read(0.1)                                   # behind three times in a row after the stall
        assert window.pulldown_off == 'the CPU filters it needs fell behind (the video played 0.1 s in 2.0 s)'
    finally:
        window.close()


@pytest.fixture
def clock(monkeypatch):
    """time.monotonic() of the pace count and of the stall line (player_rate, player_motion), set by the test:
    clock[0]."""
    from luxacris import player_motion
    now = [1000.0]
    fake = types.SimpleNamespace(**{name: getattr(time, name) for name in dir(time) if not name.startswith('_')})
    fake.monotonic = lambda: now[0]
    monkeypatch.setattr(player_rate, 'time', fake)
    monkeypatch.setattr(player_motion, 'time', fake)
    return now


@pytest.mark.parametrize('spent', [1.5, 3.4, 4.6, 5.5, 9.0])
def test_a_shader_compile_of_any_length_is_not_the_film_filters_falling_behind(tmp_path, monkeypatch, media, checks,
                                                                               clock, spent):
    """A compile from an empty cache holds the video (Direct3D 11: 3.9 to 5.5 s measured), and libplacebo says so only
    once it is done (player_motion.STALL). A read in which the video did not move counts for nothing and the read after
    it only starts the count again, as does the read across the compile's line: no let-go, however long the compile;
    filters behind FILM_SLOW_READS times after it are let go."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        start, position = clock[0], 10.0
        begun, done = start + 2.3, start + 2.3 + spent
        line = f'[vo/gpu-next/libplacebo] Spent {spent * 1000:.3f} ms translating HLSL to DXBC (slow!)\n'.encode()

        def held(a, b):                             # the part of a to b the compile held the video
            return max(0.0, min(b, done) - max(a, begun))
        drops(window, start, position)              # the count starts
        logged = False
        for k in range(1, 9):
            at = start + 2.0 * k
            if not logged and done <= at:
                clock[0] = done
                window.backend._lines('stderr', line)
                logged = True
            position += 2.0 - held(at - 2.0, at)
            clock[0] = at
            drops(window, at, position)
            assert window._film_running() and window.pulldown_off == '', (k, window.pulldown_off)
        for _ in range(window.FILM_SLOW_READS):
            clock[0] += 2.0
            position += 1.0
            drops(window, clock[0], position)
        assert window.pulldown_off == 'the CPU filters it needs fell behind (the video played 1.0 s in 2.0 s)'
    finally:
        window.close()


def test_a_read_in_which_the_video_did_not_move_counts_for_nothing(tmp_path, monkeypatch, media, checks):
    """The video held through a whole read with no line to say why (a compile not yet logged, a hold of another
    kind): the read counts for nothing either way, the count waits, so reads behind on either side of holds are behind
    in a row (filters that move the video only a little between holds are let go, the third read behind); a read in
    time starts the count again."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        position, asked = 10.0, 100.0

        def read(played):
            nonlocal position, asked
            position, asked = position + played, asked + 2.0
            drops(window, asked, position)
        read(0)                                     # the count starts
        read(0.12)                                  # behind once
        read(0)                                     # held: the count waits
        assert window._film_strikes == (1, 0)
        read(2.0)                                   # in time: the count starts again
        assert window._film_strikes == (0, 0)
        read(0)
        read(0.12)                                  # behind once
        read(0)
        read(0)                                     # held twice: the count waits
        assert window._film_running() and window.pulldown_off == '' and window._film_strikes == (1, 0)
        read(0.12)
        read(0)
        assert window._film_running() and window.pulldown_off == '' and window._film_strikes == (2, 0)
        read(0.12)                                  # behind three times in a row, holds between
        assert window.pulldown_off == 'the CPU filters it needs fell behind (the video played 0.1 s in 2.0 s)'
    finally:
        window.close()


@pytest.mark.parametrize('stall, offset', [(0.5, 1.75), (1.0, 1.5), (1.6, 1.0), (2.5, 0.7), (3.0, 0.5), (3.0, 1.5),
                                           (4.6, 0.3)])
def test_mpvs_wait_for_the_files_data_is_not_the_film_filters_falling_behind(tmp_path, monkeypatch, media, checks,
                                                                            clock, stall, offset):
    """mpv waits for the file's data (paused-for-cache: the file is not read fast enough, and the video and the
    sound stop) `stall` s from `offset` s after a read, the filters keeping up before and after it: the reads across
    the wait's start or end start the count again, those during it count for nothing (the video does not move);
    filters behind FILM_SLOW_READS times after it are let go."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        base, position = clock[0], 10.0
        drops(window, base, position)               # the count starts
        begun, done = base + offset, base + offset + stall
        events = [(begun, True), (done, False)]
        for k in range(1, 7):
            at = base + 2.0 * k
            while events and events[0][0] <= at:
                clock[0], waits = events.pop(0)
                change(window, 'paused-for-cache', waits)
            position += 2.0 - max(0.0, min(at, done) - max(at - 2.0, begun))
            clock[0] = at
            drops(window, at, position)
            assert window._film_running() and window.pulldown_off == '', (k, window._film_strikes)
        for _ in range(window.FILM_SLOW_READS):
            clock[0] += 2.0
            position += 1.0
            drops(window, clock[0], position)
        assert window.pulldown_off == 'the CPU filters it needs fell behind (the video played 1.0 s in 2.0 s)'
    finally:
        window.close()


# Speeds changed between two reads (seconds after the read, the new speed), read by read (measured on a real player:
# raised once a second in steps of 0.25, the film was let go at 1.5×)
SPEED_PLANS = {'once a second': [[(0.5, 1.25), (1.5, 1.5)], [(0.5, 1.75), (1.5, 2.0)], [], []],
               'once, late': [[(1.8, 2.0)], [], []],
               'once, early': [[(0.2, 2.0)], [], []]}


@pytest.mark.parametrize('plan', list(SPEED_PLANS))
def test_a_change_of_speed_starts_the_pace_count_again(tmp_path, monkeypatch, media, checks, clock, plan):
    """The filters keep up at every speed: a read across a change of speed (the speed box) compares the video's
    progress with no one speed's, so it only starts the count again; filters behind FILM_SLOW_READS times at the new
    speed are let go, the speed in the reason."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        position = 10.0

        def advance(seconds):
            nonlocal position
            position += seconds * window.playback_speed()
            clock[0] += seconds
        drops(window, clock[0], position)           # the count starts
        for changes in SPEED_PLANS[plan]:
            start = clock[0]
            for at, speed in changes:
                advance(start + at - clock[0])
                window.speed.setValue(speed)
            advance(start + 2.0 - clock[0])
            drops(window, clock[0], position)
            assert window._film_running() and window.pulldown_off == '', window.pulldown_off
        for _ in range(window.FILM_SLOW_READS):     # 3.0 s of the 4.0 at 2×
            clock[0] += 2.0
            position += 3.0
            drops(window, clock[0], position)
        assert window.pulldown_off == ('the CPU filters it needs fell behind at 2× (the video played 3.0 s in 2.0 s, '
                                       'not 4.0 s)')
    finally:
        window.close()


def test_a_read_across_a_change_of_speed_counts_for_nothing(tmp_path, monkeypatch, media, checks, clock):
    """The read that holds the change compares the video's progress with no one speed's: it only starts the count,
    so two reads behind after it are no let-go; behind three times in a row after it, the film is let go."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        position = 10.0

        def play(seconds, played):
            nonlocal position
            clock[0] += seconds
            position += played
        drops(window, clock[0], position)           # the count starts
        play(1.5, 1.5)
        window.speed.setValue(2.0)
        play(0.5, 1.0)
        drops(window, clock[0], position)           # across the change: 2.5 s, under 2×'s pace
        play(2.0, 3.5)
        drops(window, clock[0], position)           # behind once at 2×
        play(2.0, 3.5)
        drops(window, clock[0], position)           # behind twice
        assert window._film_running() and window.pulldown_off == ''
        play(2.0, 3.5)
        drops(window, clock[0], position)           # behind three times in a row
        assert window.pulldown_off == ('the CPU filters it needs fell behind at 2× (the video played 3.5 s in 2.0 s, '
                                       'not 4.0 s)')
    finally:
        window.close()


def test_film_let_go_at_a_speed_is_restored_again_at_a_lower_one(tmp_path, monkeypatch, media, checks, clock):
    """Filters behind at 4× (measured at 1080) are let go, the speed in the status; back at 1× the film's frames are
    restored again (the filter sent once more, the Playback log says so). Let go at a speed, the film is tried again
    only below it; let go for the frames left combed, never."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        position, combed = 10.0, 0

        def read(played, left=0):
            nonlocal position, combed
            clock[0] += 2.0
            position, combed = position + played, combed + left
            drops(window, clock[0], position, combed)

        def running_again():
            change(window, 'deinterlace-active', False)
            settle()
            window._drops_quiet = 0.0
            assert window._film_running()
        window.speed.setValue(4.0)
        read(8.0)                                   # the count starts
        read(5.0)
        read(5.0)
        read(5.0)                                   # behind three times at 4×
        fast = 'the CPU filters it needs fell behind at 4× (the video played 5.0 s in 2.0 s, not 8.0 s)'
        assert window.pulldown_off == fast and filters(fake)[-1] == ('remove', '@luxacris-film')
        change(window, 'deinterlace-active', True)
        settle()
        assert window._deinterlace_status() == unrestored(fast)
        window.speed.setValue(1.0)
        assert window.pulldown_off == '' and filters(fake)[-1] == ('add', FILM_FILTER)
        assert sent(fake, 'deinterlace')[-1] == 'no'
        assert "Player: Deinterlacing Auto: at 1× the film's frames are restored again" in window.backend.last_log
        running_again()
        read(2.0)                                   # the count starts
        read(1.0)
        read(1.0)
        read(1.0)                                   # behind three times at 1×
        slow = 'the CPU filters it needs fell behind (the video played 1.0 s in 2.0 s)'
        assert window.pulldown_off == slow
        for speed in (2.0, 1.0):                    # faster, or the same: nothing is tried
            window.speed.setValue(speed)
            assert window.pulldown_off == slow
        window.speed.setValue(0.5)
        assert window.pulldown_off == ''
        assert "Player: Deinterlacing Auto: at 0.5× the film's frames are restored again" in window.backend.last_log
        running_again()
        read(1.0)                                   # the count starts
        read(1.0, 8)
        read(1.0, 8)                                # a quarter of 30 frames left combed, twice
        assert window.pulldown_off.startswith('the picture has interlaced motion beside the film')
        window.speed.setValue(0.25)
        assert window.pulldown_off.startswith('the picture has interlaced motion beside the film')
    finally:
        window.close()


@pytest.mark.parametrize('stall, offset', [(1.5, 1.0), (1.5, 0.3), (3.2, 1.5), (3.2, 0.2), (5.2, 0.5), (5.2, 1.9)])
def test_one_hold_of_the_video_with_nothing_to_say_why_is_not_the_film_filters_falling_behind(
        tmp_path, monkeypatch, media, checks, clock, stall, offset):
    """The video held `stall` s from `offset` s after a read with no line or wait to say why (mpv's decoding or its
    output held: 1.5 to 5.2 s measured), the filters keeping up before and after it: the reads across the hold's start
    and its end may be behind, those inside it count for nothing, so one hold gives two reads behind at most, and is
    kept (FILM_SLOW_READS); filters behind three times after it are let go."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        base, position = clock[0], 10.0
        drops(window, base, position)               # the count starts
        begun, done = base + offset, base + offset + stall
        for k in range(1, 7):
            at = base + 2.0 * k
            position += 2.0 - max(0.0, min(at, done) - max(at - 2.0, begun))
            clock[0] = at
            drops(window, at, position)
            assert window._film_running() and window.pulldown_off == '', (k, window._film_strikes)
        for _ in range(window.FILM_SLOW_READS):
            clock[0] += 2.0
            position += 1.0
            drops(window, clock[0], position)
        assert window.pulldown_off == 'the CPU filters it needs fell behind (the video played 1.0 s in 2.0 s)'
    finally:
        window.close()


@pytest.mark.parametrize('end', ['start', 'end'])
def test_the_read_across_either_end_of_a_wait_for_the_files_data_starts_the_pace_count_again(
        tmp_path, monkeypatch, media, checks, clock, end):
    """mpv waits for the file's data (paused-for-cache): the read across the wait's start starts the count again,
    filters behind twice before it (`start`: the wait begins 0.5 s after the second read behind and ends 1 s after the
    next read), and so does the read across its end alone (`end`: the wait begins 0.5 s after a read in time, holds the
    video through the next read and ends 1 s before the one after); behind twice in a row after the wait is kept, a
    third time let go."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        position = 10.0
        drops(window, clock[0], position)           # the count starts

        def read(played, waits=None, at=0.0):
            """2 s on, the video `played` s further; mpv began (True) or stopped (False) waiting `at` s into them."""
            nonlocal position
            if waits is not None:
                clock[0] += at
                change(window, 'paused-for-cache', waits)
            clock[0] += 2.0 - at
            position += played
            drops(window, clock[0], position)
        if end == 'start':
            read(1.0)
            read(1.0)                               # behind twice
            read(0.5, True, 0.5)                    # across the wait's start: the count starts again
            assert window._film_running() and window._film_strikes == (0, 0)
            read(1.0, False, 1.0)                   # across its end
        else:
            read(2.0)                               # in time
            read(0.5, True, 0.5)                    # across the wait's start
            read(0.0)                               # the video held by the wait: the count waits
            read(1.0, False, 1.0)                   # across the wait's end: the count starts again
            assert window._film_running() and window._film_strikes == (0, 0)
        read(1.0)
        read(1.0)                                   # behind twice in a row after the wait: kept
        assert window._film_running() and window.pulldown_off == '' and window._film_strikes == (2, 0)
        read(1.0)
        assert window.pulldown_off == 'the CPU filters it needs fell behind (the video played 1.0 s in 2.0 s)'
    finally:
        window.close()


@pytest.mark.parametrize('loading', [True, False], ids=['next-file-loading', 'same-file-playing'])
def test_film_let_go_at_a_speed_is_not_restored_while_the_next_file_loads(tmp_path, monkeypatch, media, checks, clock,
                                                                          loading):
    """Let go at 4×, the next file opened, the speed lowered before it starts (start-file): the let-go is the last
    file's, so nothing is restored and the Playback log says nothing; the next file starts with no let-go. The same
    change while the file plays restores the film (the control)."""
    folder, files = media
    window, fake = film_playing(tmp_path, monkeypatch, media)
    note = "the film's frames are restored again"
    try:
        position = 10.0
        window.speed.setValue(4.0)
        for played in (8.0, 5.0, 5.0, 5.0):         # the count starts; behind three times at 4×
            clock[0] += 2.0
            position += played
            drops(window, clock[0], position)
        fast = 'the CPU filters it needs fell behind at 4× (the video played 5.0 s in 2.0 s, not 8.0 s)'
        assert window.pulldown_off == fast
        if loading:
            window.open_path(files['Ep 2.mkv'])
        window.speed.setValue(1.0)
        settle()
        if not loading:
            assert window.pulldown_off == '' and window._film_off_speed is None
            assert f"Player: Deinterlacing Auto: at 1× {note}" in window.backend.last_log
            return
        assert window.pulldown_off == fast and window._film_off_speed == 4.0 and not window._film_sent
        assert note not in window.backend.last_log
        load(window, fake, files['Ep 2.mkv'], tracks=FLAGGED, open=False)
        assert window.pulldown_off == '' and window._film_off_speed is None
        assert note not in window.backend.last_log
    finally:
        window.close()


def test_a_read_across_a_wait_for_the_files_data_only_starts_the_pace_count(tmp_path, monkeypatch, media, checks,
                                                                            clock):
    """mpv waits for the file's data for 1 s between two reads (the video played 1.0 s of the 2): that read only
    starts the count, so a read behind after it is behind once; behind three times in a row after it, the film is let
    go."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        position = 10.0
        drops(window, clock[0], position)           # the count starts
        clock[0] += 0.5
        change(window, 'paused-for-cache', True)
        clock[0] += 1.0
        change(window, 'paused-for-cache', False)
        clock[0] += 0.5
        position += 1.0
        drops(window, clock[0], position)           # across the wait: the count starts again
        for _ in range(3):
            assert window._film_running() and window.pulldown_off == ''
            clock[0] += 2.0
            position += 1.0
            drops(window, clock[0], position)       # behind once, then twice and three times in a row
        assert window.pulldown_off == 'the CPU filters it needs fell behind (the video played 1.0 s in 2.0 s)'
    finally:
        window.close()


def test_film_let_go_below_1x_names_its_speed_and_is_restored_again_below_it(tmp_path, monkeypatch, media, checks,
                                                                           clock):
    """Filters behind at 0.5× (the CPU busy with another load) are let go, the speed in the reason; at 0.25× the
    film's frames are restored again, the Playback log saying so at that speed."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        position = 10.0
        window.speed.setValue(0.5)
        for played in (1.0, 0.4, 0.4, 0.4):         # the count starts; behind three times at 0.5×
            clock[0] += 2.0
            position += played
            drops(window, clock[0], position)
        assert window.pulldown_off == ('the CPU filters it needs fell behind at 0.5× (the video played 0.4 s in 2.0 s, '
                                       'not 1.0 s)')
        window.speed.setValue(0.25)
        assert window.pulldown_off == '' and filters(fake)[-1] == ('add', FILM_FILTER)
        assert "Player: Deinterlacing Auto: at 0.25× the film's frames are restored again" in window.backend.last_log
    finally:
        window.close()


@pytest.mark.parametrize('auto_at', [4.0, 2.0])
def test_film_let_go_at_a_speed_is_restored_again_only_under_auto(tmp_path, monkeypatch, media, checks, clock,
                                                                  auto_at):
    """Let go at 4×, then Deinterlacing Off: a lower speed restores nothing and says nothing, the reason and its
    speed kept. Auto again at 4× leaves the film let go (it fell behind there) until a lower speed restores it; Auto
    again at 2× restores it at once. Either way once, the Playback log saying so at that speed."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    note = "the film's frames are restored again"
    try:
        position = 10.0
        window.speed.setValue(4.0)
        for played in (8.0, 5.0, 5.0, 5.0):         # the count starts; behind three times at 4×
            clock[0] += 2.0
            position += played
            drops(window, clock[0], position)
        fast = 'the CPU filters it needs fell behind at 4× (the video played 5.0 s in 2.0 s, not 8.0 s)'
        assert window.pulldown_off == fast and filters(fake)[-1] == ('remove', '@luxacris-film')
        window.deinterlace.setCurrentText('Off')
        settle()
        sent_off = filters(fake)
        window.speed.setValue(1.0)
        settle()
        assert window.pulldown_off == fast and window._film_off_speed == 4.0
        assert filters(fake) == sent_off and note not in window.backend.last_log
        window.speed.setValue(auto_at)
        window.deinterlace.setCurrentText('Auto')
        settle()
        if auto_at == 4.0:
            assert window.pulldown_off == fast and note not in window.backend.last_log
            assert ('add', FILM_FILTER) not in filters(fake)[len(sent_off):]
            window.speed.setValue(1.0)
            settle()
        speed = '1' if auto_at == 4.0 else '2'
        assert window.pulldown_off == '' and window._film_off_speed is None
        assert filters(fake)[len(sent_off):].count(('add', FILM_FILTER)) == 1
        assert window.backend.last_log.count(note) == 1
        assert f"Player: Deinterlacing Auto: at {speed}× {note}" in window.backend.last_log
    finally:
        window.close()


def test_film_let_go_at_a_speed_is_not_restored_where_its_filters_cannot_run(tmp_path, monkeypatch, media, checks,
                                                                             clock):
    """Let go at 4×, then the video grows to 3840x2160 (above FILM_MAX_SIZE): a lower speed restores nothing and says
    nothing, the reason for the let-go kept."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        position = 10.0
        window.speed.setValue(4.0)
        for played in (8.0, 5.0, 5.0, 5.0):         # the count starts; behind three times at 4×
            clock[0] += 2.0
            position += played
            drops(window, clock[0], position)
        fast = 'the CPU filters it needs fell behind at 4× (the video played 5.0 s in 2.0 s, not 8.0 s)'
        assert window.pulldown_off == fast
        change(window, 'video-params', {**VIDEO, 'w': 3840, 'h': 2160})
        settle()
        sent_before = filters(fake)
        window.speed.setValue(1.0)
        settle()
        assert window.pulldown_off == fast and window._film_off_speed == 4.0 and filters(fake) == sent_before
        assert "the film's frames are restored again" not in window.backend.last_log
    finally:
        window.close()


def test_the_film_filter_follows_a_change_of_chroma_location_in_a_4_2_2_video(tmp_path, monkeypatch, media, checks):
    """A 4:2:2 video's chroma location changes no format the picture is applied for (Chroma takes 4:2:0 only): the
    film filter is sent again naming the new location (FILM_CHROMA); the same location sends nothing to mpv (no
    picture applied again)."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        change(window, 'hwdec-current', 'no')
        frames(window, fake, NTSC, True)
        four22 = {**VIDEO, 'pixelformat': 'yuv422p'}
        change(window, 'video-params', {**four22, 'chroma-location': 'mpeg2/4/h264'})
        verdict(window, FILM)
        change(window, 'deinterlace-active', False)
        settle()
        assert filters(fake)[-1] == ('add', FILM_FILTER[:-1] + ',scale=out_chroma_loc=left]')
        fake.clear()
        change(window, 'video-params', {**four22, 'chroma-location': 'mpeg2/4/h264'})
        settle()
        assert fake.calls == []
        change(window, 'video-params', {**four22, 'chroma-location': 'mpeg1/jpeg'})
        settle()
        assert filters(fake) and filters(fake)[-1] == ('add', FILM_FILTER[:-1] + ',scale=out_chroma_loc=center]')
        assert window._film_sent == FILM_FILTER[:-1] + ',scale=out_chroma_loc=center]'
    finally:
        window.close()


@pytest.mark.parametrize('dither_follows', [True, False])
def test_a_rate_known_late_gives_mpv_the_filter_at_that_rate(tmp_path, monkeypatch, media, checks, dither_follows):
    """The film restored at 29.97, then mpv's rate is 30: the filter in mpv's chain follows (sent again at 30), as the
    picture rate does (24); also where nothing else the rate decides changes (Dithering's plan the same at both
    rates, so the picture is not applied for it)."""
    window, fake = film_playing(tmp_path, monkeypatch, media)
    try:
        if not dither_follows:
            plan = window._dither_planned[1]
            monkeypatch.setattr(window, '_dither_plan', lambda *args, **kwargs: plan)
        fake.clear()
        change(window, 'container-fps', 30.0)
        settle()
        at_30 = film_at_30()
        assert window.picture_rate().fps == pytest.approx(24.0)
        assert filters(fake) == [('remove', '@luxacris-film'), ('add', at_30)] and window._film_sent == at_30
    finally:
        window.close()


def test_while_deinterlaced_the_reads_let_nothing_go(tmp_path, monkeypatch, media, checks):
    """Before the film's frames are restored (mpv still deinterlaces) the reads count nothing for them."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        change(window, 'hwdec-current', 'no')
        frames(window, fake, NTSC, True)
        verdict(window, FILM)
        window._drops_quiet = 0.0
        for k in range(4):
            drops(window, 100.0 + 2 * k, 10.0 + 0.1 * k, combed=60 * k)
        assert window.pulldown_off == '' and window._film_strikes == (0, 0)
    finally:
        window.close()


def on_vulkan_copy(window, fake, fps):
    """On Vulkan mpv has no deinterlacer for vulkan frames: the deinterlacer takes vulkan-copy first (measured)."""
    change(window, 'hwdec-current', 'vulkan')
    loaded(window, fps)
    window._deinterlacer_failed()
    change(window, 'hwdec-current', 'vulkan-copy')
    first_frame(window, fake, True)


@pytest.mark.parametrize('case', ['25', 'unknown', 'size', 'failed', 'refused', 'interlaced'])
def test_on_vulkan_the_status_gives_the_films_reason_before_the_copy_decoder(tmp_path, monkeypatch, media, checks,
                                                                            case):
    """The copy decoder's reason stays in the renderer line (decoder_notes); the status gives the film's."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        on_vulkan_copy(window, fake, {'25': 25.0, 'unknown': None}.get(case, NTSC))
        if case == 'size':
            change(window, 'video-params', {**VIDEO, 'w': 3840, 'h': 2160})
        verdict(window, {'refused': decide(HYBRID_30P, 0.9), 'interlaced': INTERLACED}.get(case, FILM))
        if case == 'failed':
            change(window, 'deinterlace-active', False)
            settle()
            window._event({'event': 'log-message', 'level': 'error', 'prefix': 'vf',
                           'text': 'Disabling filter luxacris-film because it has failed.\n'})
            change(window, 'deinterlace-active', True)
            settle()
        status = window._deinterlace_status()
        if case == 'refused':
            assert status == ('Deinterlacing this video: the picture is interlaced (checked 366 frames from 6 places: '
                              '126 progressive, 239 interlaced, 1 undetermined; 3:2 pulldown in 4 places, not film: '
                              'a place is progressive video)')
        elif case == 'interlaced':
            assert status.startswith('Deinterlacing this video on the CPU: this mpv has no deinterlacer for vulkan')
        else:
            assert status == unrestored({'25': "the video plays at 25 fps, not the pulldown's 29.97 or 30",
                                         'unknown': "the video's frame rate is not known",
                                         'size': 'at 3840x2160 the CPU filters it needs cannot keep up (up to '
                                                 '1920x1088)',
                                         'failed': "mpv's filter for it failed (the Playback log has mpv's "
                                                   "words)"}[case])
        assert 'vulkan-copy' in window.decoder_notes()
    finally:
        window.close()


def test_a_new_mpv_is_given_the_film_filter_again(tmp_path, monkeypatch, media, checks):
    """mpv restarted (its filters gone with it): every property is sent again, the film filter too."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=FLAGGED)
        restored(window, fake)
        assert filters(fake) == [('add', FILM_FILTER)]
        window._ready()
        window.apply_picture()
        assert filters(fake) == [('add', FILM_FILTER)] * 2 and window._film_sent == FILM_FILTER
    finally:
        window.close()
