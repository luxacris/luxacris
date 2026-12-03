# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""How the pan tests (test_motion_mpv) read the real refreshes and judge the pan, without mpv: reads of a window on a
120 Hz display, each waiting for the next refresh, made up here. A step counts only between two pictures shown on
consecutive refreshes, also when the reading process is held up; a picture held or skipped is a fault, and one frozen
where reads in a row show it fails however long they take; pictures reads in a row show held beyond 1 in 100 of the
refreshes read fail however few are known; reads that know too few refreshes, measure too few steps, have too few
samples, could miss a frozen picture or, with Motion off, do not keep the cadence of mpv's skipping judge nothing, and
the pan is read again."""
import math
import types
import random

import pytest

from luxacris import motion
import test_motion_mpv as T

HZ = 120.0
REFRESH = 1000.0 / HZ           # ms
STEP = 10                       # pixels the pan moves a refresh (2.5 frames a refresh)
HELD_UP = 10.0                  # ms a held-up read ends late


def shown(n, skip=None, hold=None):
    """The pan's place on refreshes 0..n-1 (pixels, modulo its period); `skip`: from that refresh on one picture
    further on (one never shown), `hold`: that refresh shows the one before again, and the pan goes on from there."""
    return pan(n, lambda k: k + (skip is not None and k >= skip) - (hold is not None and k >= hold))


def pan(n, picture=lambda k: k, step=STEP):
    """The places of refreshes 0..n-1 where refresh k shows the picture meant for refresh picture(k)."""
    return [(picture(k) * step) % T.PERIOD for k in range(n)]


def skipping(n, frames=STEP / T.PAN):
    """The places of refreshes 0..n-1 where mpv's skipping shows the frame each refresh's time reached, `frames`
    frames a refresh (2.5: steps of 2 and 3 frames in turn)."""
    return [(math.floor(k * frames) * T.PAN) % T.PERIOD for k in range(n)]


def later(samples, refreshes=1):
    """The samples with the last read's end that many refreshes later."""
    (place, start), end = samples[-1]
    return samples[:-1] + [((place, start), end + refreshes * REFRESH / 1000)]


def freeze(at, length):
    """Refreshes at..at+length-1 show the picture of refresh at-1; the pan goes on where it would be."""
    return lambda k: at - 1 if at <= k < at + length else k


def stalls(every, lagging=False):
    """Every `every`th refresh shows the picture before again: caught up on the next, or `lagging` from there on."""
    if lagging:
        return lambda k: k - (k + 1) // every
    return lambda k: k - 1 if k % every == every - 1 else k


def reads(places, held_up=(), late=(), before=(), copy=1.5, gap=2.5, hold=HELD_UP, of=None, held_at=None):
    """The samples RealRefreshes.sample makes through T.timed: ((place, start), end), in seconds, the first of
    refresh 0. Each read waits for the next refresh, ends `copy` ms after it and the next starts `gap` ms later.
    `held_up`: reads whose end comes `hold` ms late (the process off the CPU after the read's picture); `late`: reads
    that start that late; `before`: reads held up that long between their start and their wait (`hold` a number or a
    function of the read). `held_at`: ms the read of refresh k is held up after its picture, by k. `of`: a list to get
    each read's refresh."""
    samples, t, i = [], copy + gap - REFRESH, 0     # as if a read had just ended at refresh -1
    while True:
        h = hold(i) if callable(hold) else hold
        t += h if i in late else 0
        k = math.floor((t + (h if i in before else 0)) / REFRESH) + 1
        if k >= len(places):
            return samples
        end = k * REFRESH + copy + (h if i in held_up else 0) + (held_at(k) if held_at else 0)
        samples.append(((places[k], t / 1000), end / 1000))
        if of is not None:
            of.append(k)
        t, i = end + gap, i + 1


def captures(refreshes, picture=lambda k: k, step=STEP):
    """Reads of these refreshes of an even pan of `step` pixels a refresh (refresh k showing picture(k)), each from
    2 ms before its refresh to 1.5 ms after."""
    return [((pan(k + 1, picture, step)[k], (k * REFRESH - 2) / 1000), (k * REFRESH + 1.5) / 1000) for k in refreshes]


def verdict(samples, step=STEP):
    return T.pan_verdict(samples, REFRESH, step)


def test_a_read_held_up_after_its_picture_gives_no_step_of_two_refreshes():
    """The next read misses a refresh and ends about one refresh after the held-up one: by its ends alone the pair
    looks one refresh apart (a step of two). Both pairs around a held-up read are left out; the others count."""
    held_up = set(range(29, 330, 30))
    samples = reads(shown(360), held_up=held_up)
    steps = T.pan_steps(samples, REFRESH)
    assert steps == [STEP] * (len(samples) - 1 - 2 * len(held_up))
    assert T.uneven(steps) == 0
    assert verdict(samples) == ('', 0, len(samples) - 1 - len(held_up), 360)


def test_a_read_that_starts_late_leaves_its_refresh_out():
    samples = reads(shown(360), late=set(range(29, 330, 30)))
    steps = T.pan_steps(samples, REFRESH)
    assert steps == [STEP] * (len(samples) - 1 - 11)
    assert verdict(samples)[:2] == ('', 0)


def test_a_read_that_starts_a_refresh_after_the_last_one_ended_is_at_least_two_refreshes_on():
    """The refresh between them no read showed: a picture held there and shown again on the late read's refresh is
    a fault, though one refresh's step would fit by the reads' ends alone."""
    seen = []
    samples = reads(pan(360, lambda k: k - (k >= 101)), late={100}, of=seen)
    assert seen[99:101] == [99, 101]
    assert T.refreshes_between(samples, 99, 100, REFRESH) == (2, 2)
    assert verdict(samples)[:2] == ('', 1)


def test_a_read_held_up_before_its_picture_is_no_fault():
    """Its picture is a refresh later than the one after its start: neither pair around it is a refresh pair."""
    samples = reads(shown(360), before=set(range(29, 330, 30)))
    assert T.pan_steps(samples, REFRESH) == [STEP] * (len(samples) - 1 - 2 * 11)
    assert verdict(samples)[:2] == ('', 0)


def test_a_picture_the_display_skipped_is_a_step_of_two_and_a_fault():
    """The positive control: read as usual, a picture never shown is the one step of two."""
    samples = reads(shown(360, skip=200))
    steps = T.pan_steps(samples, REFRESH)
    assert len(steps) == len(samples) - 1
    assert sorted(set(steps)) == [STEP, 2 * STEP] and steps.count(2 * STEP) == 1
    assert T.uneven(steps) > 0
    assert verdict(samples)[:2] == ('', 1)


def test_a_picture_held_over_two_refreshes_is_a_fault_and_the_steps_go_on():
    samples = reads(shown(360, hold=200))
    assert T.pan_steps(samples, REFRESH) == [STEP] * (len(samples) - 2)
    assert verdict(samples)[:3] == ('', 1, len(samples) - 1)


def test_a_timed_read_starts_its_time_before_the_read(monkeypatch):
    clock = [5.0]

    def read(hwnd):
        clock[0] += 0.006
        return 12.5 if hwnd == 7 else None
    monkeypatch.setattr(T.time, 'perf_counter', lambda: clock[0])
    assert T.timed(read)(7) == (12.5, 5.0)
    assert T.timed(read)(8) is None


HOLD_UPS = {'none': {}, 'every read 19 ms': dict(held_up=set(range(400)), hold=19.0),
            **{f'the frozen ones {h:g} ms': dict(held_at=lambda k, h=h: h if 99 <= k < 280 else 0.0)
               for h in (19.0, 100.0, 140.0, 184.0, 270.0, 550.0)},
            'from the 60th read, starting 270 ms late': dict(late=set(range(60, 160)), hold=270.0),
            'from the 60th read, 140 ms before their picture': dict(before=set(range(60, 160)), hold=140.0)}


@pytest.mark.parametrize('step', [5, 10, 14])
@pytest.mark.parametrize('held', HOLD_UPS)
def test_a_picture_frozen_where_reads_in_a_row_show_it_fails_however_long_they_take(step, held):
    """1.5 s of one picture: each pair of reads in a row that shows it is a fault weighing the refreshes between them,
    or the pan could be back at that place by then and the reads cannot judge it (read again, then the test fails)."""
    samples = reads(pan(360, freeze(100, 180), step), **HOLD_UPS[held])
    frozen = [k for k in range(len(samples) - 1) if samples[k][0][0] == samples[k + 1][0][0]]
    fits = [k for k in frozen if T.frozen_fits(samples, k, REFRESH, step)]
    problem, faults, known, refreshes = verdict(samples, step)
    assert frozen, held
    if fits:
        assert problem in ('faults', 'cannot judge'), (problem, faults, known, refreshes)
    else:
        weight = sum(T.refreshes_between(samples, k, k + 1, REFRESH)[1] for k in frozen)
        assert problem == 'faults' and faults >= weight >= len(frozen), (faults, weight, known, refreshes)


@pytest.mark.parametrize('step', [5, 10, 14])
def test_reads_held_up_while_a_picture_is_frozen_cannot_judge_it_where_the_pan_could_be_back(step):
    """The picture of refresh 199 to the end, each read of it held up 184 ms after it: two of them may be a whole turn
    of a pan of 10 or 14 pixels a refresh (32 refreshes) apart, where it is back at its place, so the frozen picture
    fits each pair of them, and the reads cannot judge it; the pan up to it is read as usual (known and steps enough,
    one fault, within the limit of the known refreshes). A pan of 5 pixels is back only after 64 refreshes: there
    each pair of them is a fault."""
    samples = reads(pan(360, lambda k: min(k, 199), step), held_at=lambda k: 184.0 if k >= 199 else 0.0)
    frozen = [k for k in range(len(samples) - 1) if samples[k][0][0] == samples[k + 1][0][0]]
    problem, faults, known, refreshes = verdict(samples, step)
    assert len(frozen) == 6 and len(T.pan_steps(samples, REFRESH)) > T.STEPS and known >= T.JUDGED * refreshes
    if step == 5:
        assert not any(T.even_refreshes(samples, k, k + 1, REFRESH, step) for k in frozen)
        assert problem == 'faults' and faults > 6 * 40
    else:
        assert all(T.even_refreshes(samples, k, k + 1, REFRESH, step) == [32] for k in frozen)
        assert all(T.frozen_fits(samples, k, REFRESH, step) for k in frozen)
        assert (problem, faults) == ('cannot judge', 1) and faults <= T.FAULTS * known


@pytest.mark.parametrize('step, judged', [(5, True), (10, False), (14, False)])
def test_an_even_pan_with_a_read_held_up_a_turn_of_the_pan_cannot_be_judged(step, judged):
    """One read held up 280 ms after its picture: the pair after it may span 32 refreshes, where a pan of 10 or 14
    pixels a refresh is back at its place (one of 5 pixels only after 64)."""
    samples = reads(pan(360, step=step), held_up={150}, hold=280.0)
    assert any(T.frozen_fits(samples, k, REFRESH, step) for k in range(len(samples) - 1)) is not judged
    assert verdict(samples, step)[:2] == ('' if judged else 'cannot judge', 0)


def test_reads_a_turn_of_the_pan_apart_cannot_tell_a_frozen_picture_from_the_pan():
    """Every refresh read up to 199, then every 32nd, the picture frozen from 199: each such pair is exactly 32
    refreshes apart, where a pan of 10 pixels a refresh is back at its place, so its reads show what the pan's would.
    One fault (held on refresh 200), within the limit: no read could clear the rest."""
    samples = captures(list(range(200)) + list(range(200, 360, 32)), lambda k: min(k, 199))
    assert [T.refreshes_between(samples, k, k + 1, REFRESH) for k in range(200, 204)] == [(32, 32)] * 4
    assert all(T.even_refreshes(samples, k, k + 1, REFRESH, STEP) == [32] for k in range(200, len(samples) - 1))
    assert verdict(samples) == ('cannot judge', 1, 200, 328)


def test_a_fault_only_a_run_of_reads_shows_weighs_one_also_where_its_ends_show_one_picture():
    """Refresh 0's picture, then (read on refresh 1, the read held up 125 ms) one 16 refreshes on, then on refresh 17
    refresh 0's again: each pair fits 16 refreshes (half the pan's turn of 32 either way), the three reads fit none.
    The picture changed between them: one fault, of weight one, not the 17 refreshes a frozen picture would weigh."""
    samples = [((0.0, -0.002), 0.0015), (((16 * STEP) % T.PERIOD, 0.004), (REFRESH + 1.5 + 125) / 1000),
               ((0.0, (REFRESH + 1.5 + 125 + 2.5) / 1000), (17 * REFRESH + 1.5) / 1000)]
    assert [T.refreshes_between(samples, i, j, REFRESH) for i, j in ((0, 1), (1, 2), (0, 2))] == [(1, 16), (1, 16),
                                                                                                    (17, 17)]
    assert T.even_refreshes(samples, 0, 1, REFRESH, STEP) == T.even_refreshes(samples, 1, 2, REFRESH, STEP) == [16]
    assert T.pan_faults(samples, REFRESH, STEP) == (1, 0)


def test_a_picture_frozen_between_two_reads_far_apart_weighs_the_refreshes_between_them():
    """A pan of 5 pixels a refresh frozen 91 refreshes, read on two of them, 40 refreshes apart: three faults (held
    on the first, frozen between the two, and the pan lagging after), which as counts are within one in twenty
    refreshes read; the frozen pair weighs its 40."""
    refreshes = list(range(100)) + [100, 140] + list(range(191, 360))
    samples = captures(refreshes, lambda k: k if k < 100 else 99 if k < 191 else k - 91, step=5)
    assert T.refreshes_between(samples, 100, 101, REFRESH) == (40, 40)
    assert not any(T.frozen_fits(samples, k, REFRESH, 5) for k in range(len(samples) - 1))
    assert verdict(samples, 5) == ('faults', 1 + 40 + 1, 270, 359)


@pytest.mark.parametrize('step', [5, 10, 14])
@pytest.mark.parametrize('lagging', [False, True])
@pytest.mark.parametrize('held_up', [(), set(range(3, 400, 4))])
def test_a_stall_every_sixth_refresh_fails(step, lagging, held_up):
    """Every sixth refresh the picture before again, caught up on the next or the pan lagging from there, read
    as usual or with every fourth read held up."""
    samples = reads(pan(360, stalls(6, lagging), step), held_up=held_up)
    assert verdict(samples, step)[0] == 'faults'


@pytest.mark.parametrize('step', [5, 10, 14])
@pytest.mark.parametrize('seed', range(5))
@pytest.mark.parametrize('mix', [(0.3, 0, 0), (0.2, 0.05, 0.05)])
def test_an_even_pan_read_by_a_held_up_reader_passes(step, seed, mix):
    """Reads held up 5 to 25 ms: after their picture (`mix` a share of them), before it and at their start."""
    rng = random.Random(seed)
    after, before, late = (set(i for i in range(400) if rng.random() < p) for p in mix)
    holds = [rng.uniform(5, 25) for _ in range(400)]
    samples = reads(pan(360, step=step), held_up=after, before=before, late=late, hold=lambda i: holds[i])
    problem, faults, known, refreshes = verdict(samples, step)
    assert (problem, faults) == ('', 0) and known < 0.6 * refreshes, (known, refreshes)


def test_reads_that_miss_most_refreshes_cannot_judge_the_pan():
    """A reader that takes longer than a refresh reads every other refresh: no two pictures it reads are on
    consecutive refreshes, so a held picture could hide between any two."""
    samples = reads(pan(360), copy=6.0, gap=3.0)
    assert T.refresh_pairs(samples, REFRESH) == []
    assert verdict(samples)[:3] == ('cannot judge', 0, 0)
    assert verdict(samples, None) == ('cannot judge', 0, 0, 360)     # mpv's skipping: no step to measure


def slow_reads(first):
    """Reads of refreshes 0 to first - 1 as captures has them, then of every later refresh by reads that each take
    nearly a refresh (from 0.2 ms after the last ended to 8 ms after their refresh): their pairs may span two
    refreshes, so they are no refresh pairs, but the pan's places tell one."""
    samples = captures(range(first))
    t = samples[-1][1] * 1000 + 0.2
    for k in range(first, 360):
        end = k * REFRESH + 8.0
        samples.append(((pan(k + 1)[k], t / 1000), end / 1000))
        t = end + 0.2
    return samples


@pytest.mark.parametrize('steps', [40, 41])
def test_reads_with_forty_steps_or_fewer_cannot_judge_the_pan(steps):
    """Steps (refresh pairs) are what the tests measure the pan by: 40 or fewer, also with Motion where its places
    tell nearly every refresh; mpv's skipping's every other refresh after them."""
    judged = '' if steps > 40 else 'cannot judge'
    samples = slow_reads(steps + 1)
    assert T.refreshes_between(samples, steps + 5, steps + 6, REFRESH) == (1, 2)
    assert len(T.pan_steps(samples, REFRESH)) == steps
    assert verdict(samples) == (judged, 0, 359, 360)
    skipping = captures(list(range(steps + 1)) + list(range(steps + 2, 360, 2)))
    assert verdict(skipping, None)[:3] == (judged, 0, steps)


def test_a_third_of_the_refreshes_known_judges_the_pan():
    """Reads of every refresh up to some refresh, then of every other: those up to it are what is known."""
    tail = list(range(201, 360, 2))
    assert verdict(captures(list(range(121)) + tail)) == ('', 0, 120, 359)          # 120 >= 359 / 3
    assert verdict(captures(list(range(120)) + tail))[0] == 'cannot judge'          # 119
    assert verdict(later(captures(list(range(121)) + tail))) == ('', 0, 120, 360)   # a third exactly


def held(count, refreshes=(*range(201), *range(202, 360, 2)), every=15):
    """Reads of `refreshes` where pictures are held one refresh each, from refresh 10 on every `every`th refresh,
    the pan lagging from there."""
    holds = list(range(10, 10 + every * count, every))
    return captures(refreshes, lambda k: k - sum(h <= k for h in holds))


def test_faults_up_to_one_in_a_hundred_known_refreshes_pass():
    """Among 200 known refreshes of 358, and among all of 359. The real Motion runs read up to 2 in 341."""
    assert verdict(held(2)) == ('', 2, 200, 358)
    assert verdict(held(3)) == ('faults', 3, 200, 358)
    assert verdict(held(3, range(360)))[:2] == ('', 3)                               # 3 of 359: under 1 in 100
    assert verdict(held(4, range(360)))[:2] == ('faults', 4)


SPARSE = list(range(101)) + list(range(101, 360, 2))     # reads of every refresh up to 100, then of every other


def skipped(count, refreshes=SPARSE, every=5):
    """Reads of `refreshes` where a picture is skipped (the pan one picture on), from refresh 10 on every `every`th
    refresh, the pan ahead from there."""
    skips = list(range(10, 10 + every * count, every))
    return captures(refreshes, lambda k: k + sum(s <= k for s in skips))


def test_reads_that_know_too_few_refreshes_fail_at_once_beyond_faults_of_one_in_twenty_refreshes_read():
    """Reads of every refresh up to 100, then of every other, the last ending a refresh later: 101 of exactly 360
    known, too few to judge. Up to 18 skipped pictures (1 in 20 of the refreshes read) they are read again, as one
    run's reads of a Vulkan window with six pictures 3 refreshes off were (16 faults in 360); 19 fail."""
    assert verdict(later(skipped(18))) == ('cannot judge', 18, 101, 360)
    assert verdict(later(skipped(19))) == ('faults', 19, 101, 360)


def sparse_holds(count, length=360):
    """Reads of every other refresh of `length` but around `count` held pictures (from refresh 20 on every 40th the
    picture before again, caught up on the next), which they read: each hold a picture two reads in a row show and a
    skip after."""
    holds = set(range(20, 20 + 40 * count, 40))
    seen = sorted(set(range(0, length, 2)) | {k + d for k in holds for d in (-1, 1)})
    return captures(seen, lambda k: k - (k in holds))


def test_pictures_two_reads_in_a_row_show_fail_reads_that_know_too_few_refreshes_at_once():
    """Eight held pictures read: 16 faults of 358 refreshes, under 1 in 20, and 32 known, too few to judge; but the
    eight refreshes the held pictures surely lasted are over 1 in 100 of those read, and no further read, which could
    miss them, clears what was seen: the reads fail at once. Three such holds are read again, four fail; four of 400
    refreshes read, 1 in 100 exactly, are read again."""
    assert verdict(sparse_holds(8)) == ('faults', 16, 32, 358)
    assert verdict(sparse_holds(3))[:2] == ('cannot judge', 6)
    assert verdict(sparse_holds(4))[:2] == ('faults', 8)
    assert verdict(sparse_holds(4, 402))[::3] == ('cannot judge', 400)
    retry = captures([k for k in range(360) if k not in range(20, 340, 40)], lambda k: k - (k in range(20, 340, 40)))
    assert verdict(retry)[0] == ''                          # a further read of the same pan that misses the holds
    run = Run(sparse_holds(8), retry)
    assert T.read_pan(run, {}, [], 300, None, STEP)[1][0] == 'faults' and run.calls == 1


def test_a_picture_two_reads_show_counts_the_refreshes_it_surely_lasted_where_reads_know_too_few():
    """Among sparse reads, a read 3 refreshes ahead of its refresh (as reads of a Vulkan window give) and the next
    read, 1 to 4 refreshes later by their times, of the refresh that picture was meant for: the two show one picture,
    a fault of weight 4 (as long as it may have lasted), surely held 1 refresh only, under 1 in 100 of the refreshes
    read: the reads, which know too few, are read again."""
    seen = [k for k in SPARSE if k != 205]
    samples = captures(seen)
    i, j = seen.index(201), seen.index(203)
    samples[i] = ((pan(205)[204], 200.9 * REFRESH / 1000), 202.0 * REFRESH / 1000)
    samples[j] = ((pan(205)[204], 202.6 * REFRESH / 1000), 204.9 * REFRESH / 1000)
    assert T.refreshes_between(samples, i, j, REFRESH) == (1, 4)
    assert [run for run in T.fault_runs(samples, REFRESH, STEP) if run[3]] == [(i, j, 4, True)]
    assert verdict(samples) == ('cannot judge', 5, 103, 359)


def test_pictures_3_refreshes_off_seen_by_reads_that_know_too_few_refreshes_are_read_again():
    """Eight reads of a picture 3 refreshes ahead among sparse reads: 16 faults, none a picture two reads show, under
    1 in 20 of the refreshes read: read again, and a further read without them passes. Reads of a Vulkan window give
    such pictures now and then; a display showing one for a refresh would pass the same way where the reads that see
    it know too few refreshes."""
    ahead = range(20, 100, 10)
    sparse = captures(SPARSE, lambda k: k + 3 if k in ahead else k)
    assert verdict(sparse) == ('cannot judge', 16, 101, 359)
    assert not any(held for *_, held in T.fault_runs(sparse, REFRESH, STEP))
    run = Run(sparse, captures(range(360)))
    assert T.read_pan(run, {}, [], 300, None, STEP)[1] == ('', 0, 359, 359) and run.calls == 2


@pytest.mark.parametrize('off', [3, -3])
def test_a_read_of_a_picture_3_refreshes_off_is_two_faults(off):
    """A read showing the picture 3 refreshes ahead of its refresh's or behind it, as reads of a Vulkan window now
    and then do: the pan seems to jump there and back, two faults; five such reads in 359 refreshes fail."""
    def odd(count):
        return captures(range(360), lambda k: k + off if k in range(100, 100 + 20 * count, 20) else k)
    assert verdict(odd(1)) == ('', 2, 359, 359)
    assert verdict(odd(5)) == ('faults', 10, 359, 359)


def test_a_skip_two_runs_of_reads_show_is_one_fault():
    """Reads held up 2 ms after their picture around a skipped picture: the pair across it may span two refreshes and
    fits it, the two runs of three reads around that pair fit no number of refreshes, one skip in both; ten such
    skips are ten faults."""
    samples = reads(shown(360, skip=102), held_up={99, 102}, hold=2.0)
    assert T.refreshes_between(samples, 101, 102, REFRESH) == (1, 2)
    assert T.even_refreshes(samples, 101, 102, REFRESH, STEP) == [2]
    assert not T.even_refreshes(samples, 100, 102, REFRESH, STEP)
    assert not T.even_refreshes(samples, 101, 103, REFRESH, STEP)
    assert verdict(samples)[:2] == ('', 1)
    seen, skips = [], range(30, 330, 30)
    reads(shown(360), of=seen)
    held_up = {i for k in skips for i in (seen.index(k) - 3, seen.index(k))}
    samples = reads(pan(360, lambda k: k + sum(k >= s for s in skips)), held_up=held_up, hold=2.0)
    assert T.pan_faults(samples, REFRESH, STEP)[0] == 10


@pytest.mark.parametrize('held_up, gaps', [({97, 99}, 3), ({97, 99, 100}, 4)])
def test_a_skip_only_a_longer_run_of_reads_shows_is_a_fault(held_up, gaps):
    """Reads held up 5 ms after their picture around a skipped picture: no run of fewer than `gaps` gaps between
    consecutive reads tells it, one of `gaps` does (up to FAULT_GAPS, 4)."""
    samples = reads(shown(360, skip=100), held_up=held_up, hold=5.0)
    shorter = [(i, i + g) for g in range(1, gaps) for i in range(90, 105)]
    assert all(T.even_refreshes(samples, i, j, REFRESH, STEP) for i, j in shorter)
    assert any(not T.even_refreshes(samples, i, i + gaps, REFRESH, STEP) for i in range(90, 105))
    assert T.pan_faults(samples, REFRESH, STEP)[0] == 1


def test_a_skip_beside_a_held_up_read_shows_where_the_reads_around_it_tell_the_refreshes():
    """A read held up a little after its picture: the next one still reads the next refresh, but the pair before
    the held-up read may span two refreshes, and a picture skipped there fits it. The reads on either side of it tell
    two refreshes passed while the pan moved three."""
    samples = reads(shown(360, skip=100), held_up={100}, hold=3.0)
    assert [k for k in range(len(samples) - 1) if T.refreshes_between(samples, k, k + 1, REFRESH) != (1, 1)] == [99]
    assert T.even_refreshes(samples, 99, 100, REFRESH, STEP) == [2]          # the pair alone lets the skip pass
    assert T.refreshes_between(samples, 99, 101, REFRESH) == (2, 2)
    assert verdict(samples)[:2] == ('', 1)


def test_a_picture_held_where_no_read_shows_it_and_caught_up_does_not_show():
    """What a pair of reads that misses a refresh hides: a picture held on that refresh and caught up on the next.
    Only the share of refreshes known bounds how much of the pan goes unseen."""
    seen = []
    samples = reads(shown(360), held_up={99}, of=seen)
    assert seen[98:102] == [98, 99, 101, 102]
    held = reads(pan(360, lambda k: k - 1 if k == 100 else k), held_up={99})
    assert [v for (v, _), _ in held] == [v for (v, _), _ in samples]
    assert verdict(held)[:2] == ('', 0)


def test_a_read_that_starts_just_before_a_refresh_and_one_held_up_before_its_picture_are_no_refresh_pair():
    """Each read starts 0.1 ms before a refresh; one held up 2 ms after its start reads the refresh after that: from
    the read before it the pair spans 2.2 refreshes and its pictures are two refreshes apart. No step of two."""
    held_up = set(range(29, 330, 30))
    samples = reads(pan(360), before=held_up, hold=2.0, gap=REFRESH - 1.5 - 0.1)
    start, end = samples[28][0][1], samples[29][1]
    assert 2 * REFRESH < (end - start) * 1000 < 2.5 * REFRESH
    assert T.refreshes_between(samples, 28, 29, REFRESH) == (1, 2)
    assert T.refreshes_between(samples, 27, 28, REFRESH) == (1, 1)       # 1.2 refreshes: a refresh pair
    steps = T.pan_steps(samples, REFRESH)
    assert steps == [STEP] * (len(samples) - 1 - 2 * len(held_up))
    assert verdict(samples)[:2] == ('', 0)


def test_a_pair_that_could_span_two_refreshes_at_the_timing_margin_is_no_refresh_pair():
    """Times exact in binary: from the first read's start to the second's end, two refreshes less the margin."""
    refresh = 8.0625                                              # 2 * refresh - T.TIMING_MS = 15.625 ms = 1/64 s
    first = ((0.0, 0.5), 0.50390625)
    assert T.refreshes_between([first, ((2 * STEP, 0.5078125), 0.515625)], 0, 1, refresh) == (1, 2)
    assert T.refreshes_between([first, ((STEP, 0.5078125), 0.5146484375)], 0, 1, refresh) == (1, 1)


def test_reads_a_refresh_and_the_margin_apart_may_be_on_consecutive_refreshes():
    """From the first read's end to the second's start one refresh and the timing margin: one refresh may lie
    between their pictures, and an even pan's step there is no fault."""
    refresh = 7.3125                                              # refresh + T.TIMING_MS = 7.8125 ms = 1/128 s
    samples = [((0.0, 0.49609375), 0.5), ((STEP, 0.5078125), 0.51171875)]
    assert T.refreshes_between(samples, 0, 1, refresh)[0] == 1
    assert T.pan_faults(samples, refresh, STEP) == (0, 1)


def test_an_even_pan_read_a_little_off_has_no_fault():
    rng = random.Random(1)
    noisy = [(p + rng.uniform(-0.2, 0.2)) % T.PERIOD for p in pan(360)]
    assert verdict(reads(noisy)) == ('', 0, 359, 360)


@pytest.mark.parametrize('off, faults', [(0.24, 0), (0.26, 359)])
def test_reads_off_the_pan_by_up_to_a_quarter_pixel_either_way_have_no_fault(off, faults):
    """Each read `off` pixels before or after the pan, in turn: a pair's places are twice that off one refresh's
    step, within PAN_PX up to a quarter pixel each. The real places lie on the pan (0.000 off)."""
    places = [(p + (off if k % 2 else -off)) % T.PERIOD for k, p in enumerate(pan(360))]
    assert verdict(reads(places))[:2] == ('' if not faults else 'faults', faults)


@pytest.mark.parametrize('off', [-0.45, 0.45])
@pytest.mark.parametrize('place', [20.0, T.PERIOD - 0.1])
def test_a_held_picture_read_a_little_off_is_held(off, place):
    """Up to PAN_PX off, also across the period's end: no step, and a fault."""
    samples = [((place, 0.0), 0.004), (((place + off) % T.PERIOD, 0.007), 0.012),
               (((place + off + STEP) % T.PERIOD, 0.016), 0.020)]
    assert T.pan_steps(samples, REFRESH) == [pytest.approx(STEP)]
    assert T.pan_faults(samples, REFRESH, STEP) == (1, 2)


def test_a_picture_more_than_pan_px_off_is_a_step():
    samples = [((20.0, 0.0), 0.004), ((20.55, 0.007), 0.012)]
    assert T.pan_steps(samples, REFRESH) == [pytest.approx(0.55)]


class Run:
    """A stand-in for RealRefreshes: each sample() gives the next of `reads`."""
    hz = HZ

    def __init__(self, *reads):
        self.reads, self.calls = list(reads), 0

    def sample(self, opts, shaders, fps, seconds, clip, read, fewest=T.SAMPLES):
        self.calls += 1
        return self.reads.pop(0)


def test_two_reads_of_one_refresh_count_as_a_refresh_apart():
    """Each read's picture on a refresh after the last read's: two reads within one refresh (which PrintWindow's
    wait rules out) are one refresh apart, the picture held, never none."""
    samples = [((20.0, 0.0101), 0.0115), ((20.0, 0.0120), 0.0135)]
    assert T.refreshes_between(samples, 0, 1, REFRESH) == (1, 1)
    assert T.refresh_pairs(samples, REFRESH) == [(20.0, 20.0)] and T.pan_steps(samples, REFRESH) == []


@pytest.mark.parametrize('step', [None, STEP])
def test_read_pan_reads_again_where_too_few_steps_and_fails_with_what_was_read(step):
    """With Motion off (no step) as with Motion: a read with no steps (a reader that misses every other refresh, or
    one whose every read takes nearly a refresh) is read again; three such fail, saying what each read had."""
    busy = reads(pan(360), copy=6.0, gap=3.0) if step is None else slow_reads(1)
    fine = reads(pan(360) if step else skipping(360))
    run = Run(busy, fine)
    assert T.read_pan(run, {}, [], 300, None, step) == (fine, ('', 0, 359, 360)) and run.calls == 2
    run = Run(busy, busy, busy, fine)
    with pytest.raises(AssertionError, match='could not judge') as failed:
        T.read_pan(run, {}, [], 300, None, step)
    told = ', 0 steps' if step is None else ', 0 steps, 0 pairs a frozen picture fits'
    assert run.calls == 3 and str(failed.value).count(f"{told}'") == 3


def test_read_pan_reads_again_until_its_reads_can_judge():
    busy, fine = reads(pan(360), copy=6.0, gap=3.0), reads(pan(360))
    run = Run(busy, fine)
    assert T.read_pan(run, {}, [], 300, None, STEP) == (fine, ('', 0, 359, 360)) and run.calls == 2
    run = Run(busy, busy, busy, fine)
    with pytest.raises(AssertionError, match='could not judge'):
        T.read_pan(run, {}, [], 300, None, STEP)
    assert run.calls == T.PAN_TRIES == 3
    frozen = reads(pan(360, freeze(100, 180)), copy=6.0, gap=3.0)          # its faults tell without known refreshes
    run = Run(frozen, fine)
    assert T.read_pan(run, {}, [], 300, None, STEP)[1][0] == 'faults' and run.calls == 1


@pytest.mark.parametrize('step', [None, STEP])
def test_a_read_of_too_few_samples_is_read_again(step):
    """A read of 50 samples or fewer (its process held up most of the time) judges nothing, though its 49 steps (an
    even pan, or mpv's skipping in its cadence) would judge it: the pan is read again, and the reasons say how many
    samples it had. A read of 51 judges."""
    fine = reads(pan(360) if step else skipping(360))
    short = fine[:50]
    assert len(T.pan_steps(short, REFRESH)) == 49 and T.pan_verdict(short, REFRESH, step, 2.5)[0] == ''
    run = Run(short, fine)
    assert T.read_pan(run, {}, [], 300, None, step) == (fine, ('', 0, 359, 360)) and run.calls == 2
    with pytest.raises(AssertionError, match="'50 samples, 0 of 50 refreshes known, 49 steps"):
        T.read_pan(Run(short, short, short), {}, [], 300, None, step)
    run = Run(fine[:51])
    assert T.read_pan(run, {}, [], 300, None, step)[1][0] == '' and run.calls == 1


class Window:
    """RealRefreshes.sample itself on a stand-in player: a clock each read moves on by its visit's `took` seconds,
    the window an even pan of STEP pixels a refresh at HZ (the picture of the refresh the read ends on)."""
    hz, hwnd, COUNTERS, sample = HZ, 1, T.RealRefreshes.COUNTERS, T.RealRefreshes.sample

    def __init__(self, monkeypatch, took):
        self.clock, self.took, self.events, self.loads = 10.0, list(took), [], 0
        self.app = types.SimpleNamespace(processEvents=lambda: None)
        self.foreground = types.SimpleNamespace(sample=lambda: None)
        self.backend = types.SimpleNamespace(command=self.load)
        monkeypatch.setattr(T, 'time', types.SimpleNamespace(monotonic=self.now, perf_counter=self.now,
                                                             sleep=self.pause))
        monkeypatch.setattr(T, 'window_pan', self.read)

    def now(self):
        return self.clock

    def pause(self, seconds):
        self.clock += seconds

    def load(self, *args):
        self.loads += 1
        self.events.append('playback-restart')

    def reply(self, *args):
        pass

    def query(self, name):
        return name == 'display-sync-active' or 0

    def wait(self, predicate, timeout=20):
        while not predicate():
            self.clock += 0.01

    def read(self, hwnd):
        self.clock += self.took[self.loads - 1] - 0.002
        return (math.floor(self.clock * HZ) * STEP) % T.PERIOD


def test_the_real_sampler_gives_read_pan_a_read_of_too_few_samples_to_read_again(monkeypatch, tmp_path):
    """The first visit's reads take 66 ms each (46 in its 3 s), the next one's a refresh: RealRefreshes.sample
    fails a read of 50 samples or fewer for other callers, but leaves read_pan's to read_pan, which cannot judge the
    short one and reads again."""
    window = Window(monkeypatch, [0.066, 1 / HZ])
    samples, judged = T.read_pan(window, {}, [], 300, tmp_path / 'pan.y4m', STEP)
    assert window.loads == 2 and len(samples) > 300 and judged[:2] == ('', 0)
    with pytest.raises(AssertionError, match=r'^46\n'):
        Window(monkeypatch, [0.066]).sample({}, [], 300, seconds=T.PAN_SECONDS, clip=tmp_path / 'pan.y4m',
                                             read=T.timed(T.window_pan))


def test_a_frozen_picture_only_the_last_pair_of_reads_could_miss_cannot_be_judged():
    """A pan of 10 pixels frozen from refresh 324, read on every refresh to it, then once more, that read held up
    280 ms before its picture of refresh 359: only the last pair may be a whole turn of the pan (32 refreshes) apart,
    where the frozen picture fits it."""
    samples = captures(list(range(325)) + [359], lambda k: min(k, 324))
    (place, start), end = samples[-1]
    samples[-1] = ((place, start - 0.280), end)
    assert [k for k in range(len(samples) - 1) if T.frozen_fits(samples, k, REFRESH, STEP)] == [324]
    assert T.even_refreshes(samples, 324, 325, REFRESH, STEP) == [32]
    assert verdict(samples) == ('cannot judge', 0, 324, 359)


@pytest.mark.parametrize('shown, judged', [(8, ''), (9, 'cannot judge'), (10, 'cannot judge')])
def test_steps_not_refresh_pairs_are_what_mpvs_skipping_is_measured_by(shown, judged):
    """Every frame shown on `shown` refreshes, each refresh read: 359 refresh pairs, but 44, 39 and 35 steps."""
    samples = captures(range(360), lambda k: k // shown, step=T.PAN)
    assert len(T.refresh_pairs(samples, REFRESH)) == 359
    assert verdict(samples, None) == (judged, 0, 359, 359)


def test_a_pan_step_of_a_fraction_of_a_pixel_more_is_not_back_where_a_whole_one_is():
    """300 frames a second on 119.81 Hz: 10.016 pixels a refresh, half a pixel more than 10 after 32 refreshes, so
    two reads 32 refreshes apart are not a turn of the pan apart, as they would be for 10."""
    refresh, step = 1000 / 119.81, T.PAN * 300 / 119.81
    samples = [((0, -0.002), 0.0015), ((0, 32 * refresh / 1000 - 0.002), 32 * refresh / 1000 + 0.0015)]
    assert T.refreshes_between(samples, 0, 1, refresh) == (32, 32) and T.moved(0, 32 * step) > T.PAN_PX
    assert not T.frozen_fits(samples, 0, refresh, step) and T.frozen_fits(samples, 0, refresh, 10)


@pytest.mark.parametrize('frames, longer, kept', [(1.25, 15, False), (1.25, 16, True), (1.25, 48, True),
                                                  (1.25, 49, False), (2.5, 31, False), (2.5, 32, True),
                                                  (2.5, 96, True), (2.5, 97, False), (1.75, 79, False),
                                                  (1.75, 80, True), (1.75, 112, True), (1.75, 113, False),
                                                  (2.0, 0, True)])
def test_mpvs_skipping_is_measured_only_where_its_reads_keep_its_cadence(frames, longer, kept):
    """128 steps of mpv's two frame steps at `frames` frames a refresh, `longer` of them the longer: its share within
    half the rarer step's share of its own (at 1.25 a quarter, so 16 to 48; at 2.5 a half, so 32 to 96; at 1.75 three
    quarters, the shorter step the rarer, so 80 to 112). A step of a dropped frame is left out; at a whole number of
    frames a refresh there is one step; steps of dropped frames alone keep nothing."""
    shorter = math.floor(frames)
    steps = [(shorter + 1) * T.PAN] * longer + [shorter * T.PAN] * (128 - longer) + [(shorter + 3) * T.PAN] * 9
    assert T.skipping_kept(steps, frames) is kept
    assert T.skipping_kept([(shorter + 3) * T.PAN] * 50, frames) is (longer == 0)


@pytest.mark.parametrize('ratio', [1.25, 2.5, 3.5])
def test_reads_that_keep_one_phase_of_mpvs_skipping_are_read_again(monkeypatch, tmp_path, ratio):
    """A reader held up two refreshes in every four reads mpv's skipping on refreshes 4n and 4n + 1 only: 90 steps,
    every one the same, which would read the skipping as even. The pan tests read it again and pass."""
    sparse = captures([k for k in range(360) if k % 4 < 2], lambda k: math.floor(k * ratio), step=T.PAN)
    steps = T.pan_steps(sparse, REFRESH)
    assert len(steps) == 90 and T.uneven(steps) == 0 and T.pan_verdict(sparse, REFRESH)[0] == ''
    assert T.pan_verdict(sparse, REFRESH, None, ratio)[0] == 'cannot judge'
    run = Refreshes(skipping=[sparse])
    pan_test(monkeypatch, tmp_path, ratio, run)
    assert [call[1] for call in run.calls if call[0] == 'sample'][:2] == [0, 0] and not run.skipping


class Refreshes:
    """A stand-in for RealRefreshes in the pan tests themselves: mpv's skipping (no shader) shows on refresh k the
    frames its time reached, Motion's forms `picture(k)`'s place of the even pan; `skipping`: Motion off's first reads
    (then the frames). Every call kept."""
    hz = HZ

    def __init__(self, picture=lambda k: k, skipping=()):
        self.picture, self.skipping, self.calls, self.counted = picture, list(skipping), [], {}

    def __call__(self, api, extra=()):
        self.calls.append(('open', api, tuple(extra)))
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def sample(self, opts, shaders, fps, seconds, clip, read, fewest=T.SAMPLES):
        self.calls.append(('sample', len(shaders), bool(opts), fps, seconds, clip.name, read.__qualname__))
        self.counted = {'frame-drop-count': 5, 'vo-delayed-frame-count': 0, 'mistimed-frame-count': 0}
        if shaders:
            return reads(pan(360, self.picture, T.PAN * fps / self.hz))
        if self.skipping:
            return self.skipping.pop(0)
        return reads(skipping(360, fps / self.hz))

    def query(self, name):
        self.calls.append(('query', name))
        return {'fresh': [{'desc': 'luxacris motion'}]} if name == 'vo-passes' else None


def pan_test(monkeypatch, tmp_path, ratio, run):
    """The pan test for `ratio` frames a refresh, its clip asked of the kept clips and not made, on `run`: the calls
    it made."""
    def y4m(name, recipe, *args):
        run.calls.append(('clip', name, recipe, *args))
        return tmp_path / f'{name}.y4m'
    monkeypatch.setattr(T, 'RealRefreshes', run)
    monkeypatch.setattr(T, 'kept_clips', types.SimpleNamespace(y4m=y4m))
    if ratio == 1.25:
        T.test_frames_faster_than_the_refreshes_move_evenly('d3d11', tmp_path)
    else:
        T.test_between_2_and_4_frames_a_refresh_the_pan_moves_evenly('d3d11', ratio, motion.faster_form(HZ, round(
            HZ * ratio))[0], tmp_path)
    return run.calls


@pytest.mark.parametrize('ratio', [1.25, 2.5, 3.5])
def test_the_pan_tests_pass_an_even_pan_and_read_skipping_again_where_it_had_too_few_steps(monkeypatch, tmp_path,
                                                                                            ratio):
    fps = round(HZ * ratio)
    forms = (motion.LIGHTER, motion.FULL) if ratio == 1.25 else motion.faster_form(HZ, fps)
    run = Refreshes(skipping=[reads(pan(360), copy=6.0, gap=3.0)])
    extra = ('open', 'd3d11', ('--vf=format=nv12',))
    sample = lambda shaders, opts: ('sample', shaders, opts, fps, T.PAN_SECONDS, f'pan-{fps}.y4m',
                                    'timed.<locals>.reading')
    assert pan_test(monkeypatch, tmp_path, ratio, run) == [
        extra, ('clip', f'pan-{fps}', T.pan_clip, fps, fps * 6), sample(0, False), sample(0, False),
        *[call for _ in forms for call in (sample(1, True), ('query', 'vo-passes'), ('query', 'vo-passes'))]]


@pytest.mark.parametrize('ratio', [1.25, 2.5, 3.5])
def test_the_pan_tests_fail_a_picture_frozen_with_steps_even_around_it(monkeypatch, tmp_path, ratio):
    """60 refreshes of one picture, the pan lagging from there: every step read is the pan's (uneven 0), only the
    faults tell it."""
    run = Refreshes(picture=lambda k: k if k < 150 else 149 if k < 210 else k - 60)
    with pytest.raises(AssertionError, match="'faults', 6[01], 359"):
        pan_test(monkeypatch, tmp_path, ratio, run)
    assert [call[1] for call in run.calls if call[0] == 'sample'] == [0, 1]
    samples = reads(pan(360, run.picture, T.PAN * round(HZ * ratio) / HZ))
    steps = T.pan_steps(samples, REFRESH)
    assert len(steps) > T.STEPS and T.uneven(steps) == pytest.approx(0, abs=1e-9)
