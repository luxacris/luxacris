# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Fit to this GPU (luxacris.quality_tiers, design 11.20): the decision table at each step from fake pass
times, the cache (hits, a new GPU or driver), Keep my choices, and the texts in the rows, the page and
the I overlay. Real GPU runs: tests/test_quality_tiers_mpv.py."""
import itertools
import json
import random
import sys
import time
from pathlib import Path

import pytest

from conftest import use_your_shaders

from luxacris import doubler, quality_tiers as qt, shader_warmup
from luxacris.picture_status import RenderCost, Scaling

NOTIFY_SAVER = qt.notify_saver     # as Windows offers it (the tests' conftest pins it after import)

QT = pytest.importorskip('PySide6')

HD = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
UP2 = Scaling((1920, 1080), (3840, 2160))
GPU = (('Example GPU', 0x1234, 0x5678, '1.0.0.1'),)


def passes(dbl=0.0, ry=0.0, rc=0.0, rest=1.0, mma='', best=0.0, down=0.0):
    """A vo-passes reply: Double's passes, Restore's luma net, its chroma net and guide copy,
    Chroma's passes, Downscale's (two of each here, as a plugin's passes add up), the rest."""
    fresh = [{'desc': 'other passes', 'avg': rest * 1e6}]
    if down:
        fresh += [{'desc': f'luxacris downscale {n}', 'avg': down * 0.5e6} for n in (1, 2)]
    if best:
        fresh += [{'desc': f'luxacris chroma {n}', 'avg': best * 0.5e6} for n in (1, 2)]
    if dbl:
        fresh += [{'desc': f'DBL L0{mma}', 'avg': dbl * 0.6e6}, {'desc': f'DBL L1{mma}', 'avg': dbl * 0.4e6}]
    if ry:
        fresh.append({'desc': f'RCA Y L0{mma}', 'avg': ry * 1e6})
    if rc:
        fresh += [{'desc': f'RCA Y guide{mma}', 'avg': rc * 0.2e6}, {'desc': f'RCA C L0{mma}', 'avg': rc * 0.8e6}]
    return {'fresh': fresh}


# ---------------------------------------------------------------- pure: readings, budget, decision
def test_chromas_cost_is_all_of_its_passes():
    """Fit times Chroma by its pass names: every pass chroma.passes() names counts, alone and with Double."""
    from luxacris import chroma
    for double in (False, True):
        names = chroma.passes(double)
        fresh = [{'desc': 'color decoding', 'avg': 1e6}]
        fresh += [{'desc': name, 'avg': 0.1e6 * (n + 1)} for n, name in enumerate(names)]
        assert qt.costs({'fresh': fresh}).chroma == pytest.approx(0.1 * sum(range(1, len(names) + 1))), double
        recent = [dict(p, avg=9e6, samples=[9e6] * 8 + [p['avg']] * qt.MIN_SAMPLES) for p in fresh]
        read = qt.costs({'fresh': recent}, newest=qt.MIN_SAMPLES)    # the newest samples, not the average
        assert read.chroma == pytest.approx(0.1 * sum(range(1, len(names) + 1))), double


def test_chromas_loss_is_the_midpoint_of_the_range_its_page_states():
    """LOSS_DB['chroma'] is the midpoint of the gain over Spline36 that docs/plugins/chroma.md states
    ("Measured against"); design 11.20's first step, the Fit page's step and the step's note give that range."""
    import re
    from luxacris import preset_menu
    docs = Path(qt.__file__).resolve().parents[1] / 'docs'
    page = (docs / 'plugins' / 'chroma.md').read_text(encoding='utf-8')
    low, high = re.search(r'On the chroma planes about \+([\d.]+) to \+([\d.]+) dB on natural video', page).groups()
    assert qt.LOSS_DB['chroma'] == pytest.approx((float(low) + float(high)) / 2, abs=0.005)
    assert qt.loss('chroma') == qt.LOSS_DB['chroma']
    said = f'about +{low} to +{high} dB on'
    design = (docs / 'local-player-design.md').read_text(encoding='utf-8')
    step = design[design.index('1. **Spline36 in place of Chroma** gives up'):].split('\n', 1)[0]
    assert said in step and f'midpoint {qt.LOSS_DB["chroma"]:.2f}' in step
    step2 = design[design.index('2. **Denoise without Temporal**'):].split('\n', 1)[0]
    assert f'({qt.LOSS_DB["denoise_temporal"]:.2f} against {qt.LOSS_DB["chroma"]:.2f};' in step2
    flow = (docs / 'dev' / 'fit-to-gpu-flow.html').read_text(encoding='utf-8')
    loss, text = re.search(r"name:'Spline36 in place of Chroma'.*?loss:\(\)=>([\d.]+), lossText:'([^']*)'", flow,
                           re.S).groups()
    assert float(loss) == qt.LOSS_DB['chroma'] and said in text and f'{float(loss):.2f} = midpoint' in text
    assert f'about {float(low):.1f} to {float(high):.1f} dB on natural video' in preset_menu.STEP_NOTES['chroma']


def test_denoise_points_in_the_flow_page_use_measured_times_for_each_setting():
    import re
    docs = Path(qt.__file__).resolve().parents[1] / 'docs'
    cost = (docs / 'plugins' / 'denoise.md').read_text(encoding='utf-8').split('\n## Cost\n', 1)[1]
    flow = (docs / 'dev' / 'fit-to-gpu-flow.html').read_text(encoding='utf-8')
    films = {'720p SDR': 'P720', '1080p SDR': 'P1080', '2160p PQ': 'P2160'}
    apis = {'Vulkan': 'VK', 'Direct3D 11': 'DX'}
    measurements = {}
    for line in cost.splitlines():
        if line.startswith('| '):
            api, film, *values = line[2:-2].split(' | ')
            if api in apis and film in films and len(values) == 4:
                key = apis[api], films[film]
                assert key not in measurements
                measurements[key] = values
    assert set(measurements) == set(itertools.product(apis.values(), films.values()))
    derived = flow.split('const DERIVED = ', 1)[1].split('\n', 1)[0]
    assert 'Fit estimates the fraction saved from the renderer and level.' in flow
    for setting, i in (('medium', 0), ('strong', 1), ('medium_t', 2), ('strong_t', 3), ('light', 0), ('light_t', 2)):
        name = 'denoise_' + setting
        assert name not in derived
        points = flow.split(name + ": { basis:'src', pts:[", 1)[1].split(']}', 1)[0]
        rows = re.findall(r"api:(\w+), src:(\w+), ms:([0-9.]+), range:'([^']+)'", points)
        assert len(rows) == len(measurements)
        assert {(api, size) for api, size, _, _ in rows} == set(measurements)
        for api, size, ms, span in rows:
            assert span == measurements[api, size][i]
            assert ms == span.split('–')[1]


def test_chromas_note_and_estimates_match_its_measured_cost():
    """Rebuild the six player readings from Cost. Compare only the part above colour conversion.
    Noise in Double changes the whole frame even if the chroma passes take the same time.
    """
    from luxacris import preset_menu
    page = (Path(qt.__file__).resolve().parents[1] / 'docs' / 'plugins' / 'chroma.md').read_text(encoding='utf-8')
    cost = page.split('\n## Cost\n', 1)[1].split('\n## ', 1)[0].splitlines()
    header, _, *rows = [ln for ln in cost if ln.startswith('|')]
    assert header == ('| Case | Renderer | Chroma, ms | Colour conversion, ms | Spline36 extra, ms | '
                      'Frame over Spline36, ms |')
    expected = {(case, api) for case in ('1080p', '2160p', '1080p → 2160p with Double')
                for api in ('Vulkan', 'Direct3D 11')}
    slower = set()
    for line in rows:
        case, api, *cells = [part.strip() for part in line.strip('|').split('|')]
        expected.remove((case, api))
        own, decoder, extra, frame_over = map(float, cells)
        assert own > 0 and decoder > 0 and extra > 0
        name = 'color decoding, reshaping' if case == '2160p' else 'color decoding'
        passes = [('luxacris chroma 1', own), (name, decoder)]
        if case.endswith('with Double'):
            passes += [('DBL first', 3)]
        reading = qt.costs({'fresh': [{'desc': d, 'avg': v * 1e6} for d, v in passes]})
        assert reading.chroma_back + 0.00005 >= extra     # cells rounded to five places
        assert qt.saving('chroma', reading) <= max(0, own - extra) + 0.00005
        if extra > own:
            assert qt.saving('chroma', reading) == 0
            if frame_over < 0:
                slower.add(api)
    assert not expected and slower
    note = preset_menu.STEP_NOTES['chroma']
    assert 'Spline36 can take longer on the reference GPU.' in note
    assert "Fit estimates the saving from this video's timings." in note
    assert 'Saves about' not in note


def test_costs_are_read_per_plugin_from_the_pass_names():
    cost = qt.costs(passes(dbl=2.0, ry=1.0, rc=0.5, rest=3.0, mma=' mma'))
    # passes=None on both sides in this file: pytest.approx compares the times and takes no tuple inside
    assert cost._replace(passes=None) == pytest.approx(qt.Costs(6.5, 2.0, 1.5, 0.5, passes=None))
    assert qt.costs({'fresh': [{'desc': 'x', 'avg': 2 ** 56}]}) is None      # a D3D11 timer not answered yet
    assert qt.costs(None) is None and qt.costs({'fresh': []}) is None
    assert qt.costs(passes(dbl=2.0, best=0.4, rest=3.0))._replace(passes=None) == pytest.approx(qt.Costs(5.4, 2.0, chroma=0.4, passes=None))


def test_restores_chroma_passes_are_named_in_its_form_after_the_dolby_vision_layer_too(tmp_path):
    """Restore luma only saves what Restore's chroma costs: every pass its 4:2:0 shader has beyond the luma-only
    one (the 4:2:2 layout) counts as chroma (RESTORE_CHROMA_PASSES), also in the form after a Dolby Vision full
    enhancement layer (shader_forms.after_layer), whose own chroma pass is one of them."""
    import re
    from luxacris import rca, shader_forms
    names = {}
    for sub in ((2, 2), (2, 1)):
        plane = rca.shader_file(rca.VideoFormat(3840, 2160, 10, sub, True), 'detail', tmp_path / str(sub[1]))
        text = shader_forms.after_layer(plane.read_text(encoding='utf-8'), 3840, 2160, 'top-left')
        names[sub] = set(re.findall(r'^//!DESC (.+)$', text, re.M))
    chroma = names[(2, 2)] - names[(2, 1)]
    assert 'RCA after the layer 2' in chroma
    assert all(name.startswith(qt.RESTORE_CHROMA_PASSES) for name in chroma), chroma
    assert not any(name.startswith(qt.RESTORE_CHROMA_PASSES) for name in names[(2, 1)]), names[(2, 1)]


def test_a_reading_takes_only_the_samples_rendered_since_the_change():
    # mpv keeps a pass's 256 samples when what it runs changes: the old chain's are first
    reply = {'fresh': [{'desc': 'DBL L0', 'avg': 5.5e6, 'samples': [9e6] * 6 + [2e6] * 10},
                       {'desc': 'color decoding', 'avg': 1e6, 'samples': [1e6] * 16}]}
    assert qt.costs(reply, newest=10)._replace(passes=None) == pytest.approx(qt.Costs(3.0, 2.0, passes=None))
    assert qt.costs(reply, newest=qt.MIN_SAMPLES - 1) is None          # too few since the change: no reading
    assert qt.costs(reply)._replace(passes=None) == pytest.approx(qt.Costs(6.5, 5.5, passes=None))      # no change known: mpv's averages
    assert qt.near(qt.Costs(9.0), 8.0) and not qt.near(qt.Costs(9.7), 8.0) and not qt.near(qt.Costs(7.9), 8.0)


def test_the_budget_is_a_video_frame_or_a_slower_displays_refresh():
    assert qt.budget(60) == pytest.approx(16.667, abs=1e-3)
    assert qt.budget(120, 60) == pytest.approx(16.667, abs=1e-3)       # mpv renders per refresh, drops the rest
    assert qt.budget(24, 120) == pytest.approx(41.667, abs=1e-3)       # faster display: per frame
    assert qt.budget(None) is None and qt.budget(0) is None
    # display sync: the frame repeated, rendered ahead by the lead (2 refreshes with the margin)
    assert qt.budget(24, 120, sync=True) == pytest.approx(16.667, abs=1e-3)
    assert qt.budget(24, 60, sync=True) == pytest.approx(33.333, abs=1e-3)
    assert qt.budget(50, 60, sync=True) == pytest.approx(20.0, abs=1e-3)       # the frame's time is less
    assert qt.budget(60, 60, sync=True) == pytest.approx(16.667, abs=1e-3)     # no repeats: one refresh


@pytest.mark.parametrize('cost, steps, fits', [
    (qt.Costs(4.0, 2.0, 1.0, 0.5), (), True),                                   # fits as it is: nothing given up
    (qt.Costs(8.6, 3.0, 1.0, 0.4), ('restore_chroma',), True),                 # Restore's chroma net is enough
    (qt.Costs(8.9, 3.0, 1.0, 0.4), ('restore_chroma', 'restore'), True),       # then Restore off, Double kept
    (qt.Costs(9.9, 7.0, 1.4, 0.6), ('double',), True),                         # Double alone, Restore kept
    (qt.Costs(10.5, 2.0, 2.0, 1.0), ('restore_chroma', 'double'), True),       # then Restore luma only too
    (qt.Costs(11.5, 2.0, 2.5, 1.0), ('restore_chroma', 'restore', 'double'), True),   # then Restore off too
    (qt.Costs(13.5, 2.0, 2.5, 1.0), (), False),                                # no step makes it fit: none taken
    (qt.Costs(9.5, 0.0, 2.0, 0.0), ('restore',), True),                        # 4:2:2, no Double: Restore off
    # Spline36 in place of Chroma: it saves Chroma's time less Spline36's
    (qt.Costs(8.6, 3.0, 1.0, 0.4, chroma=1.5), ('chroma',), True),             # first: the least fidelity lost
    (qt.Costs(8.9, 3.0, 1.0, 0.4, chroma=0.8), ('restore_chroma', 'chroma'), True),   # then with Restore luma only
    (qt.Costs(9.5, 3.0, 1.0, 0.4, chroma=1.0), ('restore_chroma', 'restore', 'chroma'), True),
    (qt.Costs(10.0, 7.0, 0.0, 0.0, chroma=2.0), ('double',), True),            # a large overrun: Double alone
    (qt.Costs(8.9, 3.0, 0.0, 0.0, chroma=0.0), ('double',), True),             # Chroma not running: nothing to save
])
def test_the_decision_takes_the_first_ranked_combination_that_fits(cost, steps, fits):
    decision = qt.decide(cost, 1000 / 120, UP2)
    assert decision.steps == steps and decision.fits is fits
    if steps:                           # it fits, and every combination ranked before it does not
        assert decision.frame <= 1000 / 120
        effective = [qt.ordered(tuple(s for s in c if qt.saving(s, cost, UP2) > 0)) for c in qt.RANKED]
        assert all(qt.predict(cost, c, UP2) > 1000 / 120 for c in qt.RANKED[1:effective.index(steps)])



def test_upscale_in_place_of_double_stream_counts_restores_luma_net_coming_back():
    """Where Double Stream doubles, Restore's luma net does not run (no reading); Upscale in its place
    gives it back: luma_back, an estimate from Double Stream's measured time (RESTORE_LUMA_SHARE),
    is in the prediction, and Restore off taken with it saves it again."""
    assert qt.restore_luma_estimate(2.0) == pytest.approx(0.42) and qt.restore_luma_estimate(0.0) == 0.0
    plain = qt.Costs(10.0, 4.0, 0.5, 0.5)                       # Restore's chroma part only runs beside it
    fused = plain._replace(luma_back=qt.restore_luma_estimate(4.0))
    up = qt.upscale_estimate(4.0, UP2)
    assert qt.saving('double', fused, UP2) == pytest.approx(4.0 - up - 0.84)
    assert qt.predict(fused, ('double',), UP2) == pytest.approx(10.0 - 4.0 + up + 0.84)
    assert qt.predict(fused, ('restore_chroma', 'restore', 'double'), UP2) == pytest.approx(10.0 - 4.0 + up - 0.5)
    assert qt.predict(fused, ('restore_chroma', 'restore'), UP2) == pytest.approx(10.0 - 0.5)   # Double kept
    # a budget the plain prediction meets but the luma net coming back does not: one step further
    budget = 10.0 - 4.0 + up + 0.05
    assert qt.decide(plain, budget, UP2).steps == ('double',)
    assert qt.decide(fused, budget, UP2).steps == ('restore_chroma', 'restore', 'double')
    # the cache keeps it, and an entry written before it existed reads as 0
    assert qt._costs({**fused._asdict()}) == fused
    assert qt._costs({k: v for k, v in fused._asdict().items() if k != 'luma_back'}) == plain
    assert qt._costs({'double': 1.0}) is None


def test_steps_already_taken_are_not_taken_again_and_upscale_is_estimated():
    cost = qt.Costs(10.5, 2.0, 2.0, 1.0)
    assert qt.saving('double', cost, UP2) == pytest.approx(2.0 - 0.22)       # UPSCALE_SHARE 0.11 of Double's time
    # 720p → 4K: the doubled 1440p picture is 2.25× smaller than the shown one, and so is Upscale's share
    assert qt.saving('double', cost, Scaling((1280, 720), (3840, 2160))) == pytest.approx(2.0 - 0.22 * 2.25)
    after = qt.Costs(8.8, 0.0, 2.0, 1.0)        # read again after the Double step: Upscale's real time is in it
    assert qt.decide(after, 1000 / 120, UP2, taken=('double',)).steps == ('restore_chroma',)
    assert qt.ordered(('double', 'restore')) == ('restore', 'double')


def _chains(seed, count):
    """Random chains for decide(): costs (some stages 0; a third whole ms with a whole-ms budget, so frames land
    on the budget and tie), budgets, scales, plans (every mode; the ladder's order or a shuffled one; nothing or
    most), the steps taken (a third of the time from the whole ladder, allowed or not), whole or not, Motion or
    not."""
    rng = random.Random(seed)
    fields = [f for f in qt.Costs._fields if f != 'frame']
    scales = (None, UP2, Scaling((1280, 720), (3840, 2160)), Scaling((3840, 2160), (1920, 1080)))
    for _ in range(count):
        whole_ms = rng.random() < 1 / 3
        parts = {f: (float(rng.randint(1, 4)) if whole_ms else round(rng.uniform(0.1, 4.0), 1))
                 if rng.random() < 0.7 else 0.0 for f in fields}
        cost = qt.Costs(float(rng.randint(4, 30)) if whole_ms else round(rng.uniform(4.0, 30.0), 1), **parts)
        budget = float(rng.randint(2, 20)) if whole_ms else round(rng.uniform(2.0, 20.0), 2)
        allowed = frozenset(rng.sample(qt.LADDER, rng.randint(1, 10)))
        order = tuple(rng.sample(qt.LADDER, len(qt.LADDER))) if rng.random() < 0.5 else qt.LADDER
        plan = qt.Plan(order=order, allowed=allowed, mode=rng.choice(qt.MODES),
                       nothing=rng.choice(('nothing', 'most')))
        pool = sorted(qt.LADDER) if rng.random() < 1 / 3 else sorted(allowed)
        taken = tuple(rng.sample(pool, rng.randint(0, min(2, len(pool)))))
        yield (cost, budget, rng.choice(scales), taken, rng.random() < 0.5, plan, rng.random() < 0.5)


def _decide_reading_everything(cost, budget_ms, scale, taken, whole, plan, motion):
    """decide() as it was before it read each saving once: every combination of the mode judged with saving() on
    all its steps, in the mode's order (the tie in 'least' to the first)."""
    now = qt.predict(cost, taken, scale) if whole else cost.frame
    if now <= budget_ms:
        return qt.Decision((), True, now)
    taken = tuple(taken)
    allowed = set(plan.allowed) | set(taken)

    def held(step, combination):
        return any(step in qt.IMPLIES.get(other, ()) for other in combination if other in allowed)

    def contributes(step, combination):
        if step == 'chroma' and cost.chroma and not cost.spline36 and 'bilinear' in combination:
            # Neither change can be made alone. Compare complete frames with and without the pair.
            other = tuple(s for s in combination if s not in ('chroma', 'bilinear'))
            return qt.predict(cost, combination, scale) < qt.predict(cost, other, scale)
        return qt.saving(step, cost, scale, combination) > 0

    def usable(combination):
        if not set(taken) <= set(combination):
            return None
        if any(step not in allowed and not held(step, combination) for step in combination):
            return None
        return tuple(s for s in combination if s not in taken and contributes(s, combination))

    def frame_of(steps):
        return qt.predict(cost, tuple(steps) + (taken if whole else ()), scale)

    if plan.mode in ('cumulative', 'prune'):
        return qt._in_order(plan, taken, allowed, frame_of, contributes, budget_ms, now)
    if plan.mode == 'least':
        free = [s for s in plan.order if s in allowed and s not in taken]
        best = None
        for mask in range(1, 1 << len(free)):
            chosen = {s for i, s in enumerate(free) if mask >> i & 1}
            if any(t in free and t not in chosen for s in chosen for t in qt.IMPLIES.get(s, ())):
                continue        # not a set that holds what its steps hold: another set's combination
            steps = usable(qt.closure(list(chosen) + list(taken)))
            if not steps:
                continue
            frame = frame_of(steps)
            if frame > budget_ms:
                continue
            losses = [qt.loss(s, scale) for s in steps]
            rank = (sum(x is None for x in losses), sum(x for x in losses if x is not None), len(steps))
            if best is None or rank < best[0]:
                best = (rank, steps, frame)
        if best is not None:
            return qt.Decision(qt.ordered(best[1]), True, best[2])
    else:
        for combination in qt.combinations(plan, motion):
            steps = usable(combination)
            if steps and frame_of(steps) <= budget_ms:
                return qt.Decision(qt.ordered(steps), True, frame_of(steps))
    every = qt.closure([s for s in plan.order if s in allowed] + list(taken))
    return qt._most(plan, tuple(s for s in every if s not in taken and contributes(s, every)),
                    frame_of, now)


def test_decide_reads_each_saving_once_and_decides_as_reading_every_one():
    """decide() reads a step's saving once per set of the steps saving() reads with it (SAVING_READS), judges a
    set of steps once, and keeps each mode's combinations between calls: on random chains it gives what reading
    every saving of every combination gives, frame and ties included."""
    for case in _chains(20261108, 600):
        assert qt.decide(*case[:2], case[2], case[3], case[4], case[5], case[6]) == _decide_reading_everything(*case)


def test_least_takes_a_frame_exactly_on_the_budget():
    """A frame equal to the budget fits: the least-loss mode takes Restore's chroma alone (9.0 ms of 9.0), not
    with Restore off as well (8.0)."""
    cost = qt.Costs(10.0, restore=2.0, restore_chroma=1.0, chroma=2.0)
    decision = qt.decide(cost, 9.0, UP2, plan=qt.Plan(mode='least'))
    assert decision == qt.Decision(('restore_chroma',), True, 9.0)


@pytest.mark.parametrize('mode', ['ranked', 'cumulative', 'prune'])
def test_restore_off_counts_its_remaining_chroma_passes(mode):
    cost = qt.costs(passes(dbl=10, rc=3, rest=6))  # Double Stream doubles and Restore runs chroma only.
    plan = qt.Plan(allowed=frozenset({'restore'}), mode=mode)
    assert qt.decide(cost, 1000 / 60, plan=plan) == qt.Decision(('restore_chroma',), True, 16)



@pytest.mark.parametrize('mode', ['cumulative', 'prune'])
@pytest.mark.parametrize('first', ['stream', 'double'])
def test_in_order_reconsiders_a_step_after_the_next_one_changes_its_saving(mode, first):
    order = list(qt.LADDER)
    if first == 'stream':
        order.insert(order.index('stream') - 3, order.pop(order.index('stream')))
        cost = qt.Costs(23.6, double=7.08, restore=0.97, restore_chroma=0.32, stream=qt.stream_estimate(7.08, 'd3d11'))
    else:
        for stage in ('restore', 'restore_chroma'):
            index = order.index(stage)
            order.insert(index + 3, order.pop(index))
        cost = qt.Costs(39.5, double=8, restore=17, restore_chroma=5, stream=qt.stream_estimate(8, 'd3d11'))
    decision = qt.decide(cost, 1000 / 60, UP2, plan=qt.Plan(order=tuple(order), mode=mode))
    assert decision.fits and {'restore', 'double'} <= set(decision.steps)
    assert decision.frame == pytest.approx(qt.predict(cost, decision.steps, UP2))
    if first == 'double':
        # A cached whole frame revisited with the earlier steps already in effect.
        taken = ('restore_chroma', 'stream')
        again = qt.decide(cost, 1000 / 60, UP2, taken, whole=True, plan=qt.Plan(order=tuple(order), mode=mode))
        assert again.fits and set(again.steps) == {'restore', 'double'}


@pytest.mark.parametrize('mode', ['cumulative', 'prune'])
def test_in_order_keeps_double_stream_when_upscale_would_cost_more(mode):
    cost = qt.Costs(30, double=10, restore=7, restore_chroma=1, stream=4.5)
    plan = qt.Plan(mode=mode, allowed=frozenset({'double', 'stream'}), nothing='most')
    assert qt.decide(cost, 17, UP2, plan=plan) == qt.Decision(('stream',), False, 18.5)


def test_dither_counts_its_repeated_passes_under_display_sync():
    reply = passes(rest=6)
    row = {'desc': 'luxacris dither 8-bit', 'avg': 2e6}
    reply['fresh'].append(row)
    reply['redraw'] = [row]
    cost = qt.costs(reply, per_frame=1.5, direct=True)
    assert (cost.frame, cost.dither) == (9, 3)


def test_motion_uses_the_dither_depth_and_cost_of_the_new_frame_when_present():
    reply = passes(rest=6)
    reply['fresh'].append({'desc': 'luxacris dither 8-bit', 'avg': 2e6})
    reply['redraw'] = [{'desc': 'luxacris dither 10-bit', 'avg': 1e6, 'samples': [1e6] * 24}]
    cost = qt.costs(reply, refreshes=24)
    assert (cost.frame, cost.dither, cost.dither10) == (8, 2, 0)


def test_only_current_measurements_of_dither_under_motion_are_used(tmp_path):
    path = tmp_path / 'gpu-fit.json'
    cache = qt.Cache(path, GPU)
    assert cache.put('motion', qt.Costs(18, dither=1, between=2))
    assert qt.Cache(path, GPU).get('motion').dither == 1
    old = json.loads(path.read_text(encoding='utf-8'))
    old['version'] = 2
    old['entries']['motion']['dither'] = 0
    path.write_text(json.dumps(old), encoding='utf-8')
    assert qt.Cache(path, GPU).get('motion') is None


def test_in_order_counts_the_steps_taken_only_in_a_whole_frame_and_prunes_to_the_budget():
    """In order: a frame read before the steps taken (whole off) counts only the new step's saving (Restore off:
    10 - 2 = 8, not less Spline36's taken saving too), and stops at a frame exactly on the budget (Restore off:
    9.0 of 9.0, no Downscale after it). Then drop steps no longer needed gives back an earlier step when the frame
    lands exactly on the budget (Restore off alone: 9.0 of 9.0)."""
    cost = qt.Costs(10.0, restore=2.0, chroma=2.0)
    assert qt.decide(cost, 9.0, UP2, taken=('chroma',), plan=qt.Plan(mode='cumulative')) == \
        qt.Decision(('restore',), True, 8.0)
    assert qt.decide(qt.Costs(10.0, restore=1.0, downscale=2.0), 9.0, UP2, plan=qt.Plan(mode='cumulative')) == \
        qt.Decision(('restore',), True, 9.0)
    plan = qt.Plan(allowed=frozenset({'restore', 'chroma'}), mode='prune')
    assert qt.decide(qt.Costs(10.0, restore=1.0, chroma=2.0), 9.0, UP2, plan=plan) == \
        qt.Decision(('restore',), True, 9.0)


def test_least_judges_each_set_that_holds_what_its_steps_hold_once():
    """The least-loss mode judges each non-empty set of the free steps that holds what its steps hold (IMPLIES),
    once, in the order of the free steps' mask (the first step of the ladder its lowest bit), with the steps taken;
    5759 of the 16383 sets with the whole ladder on (7 steps alone, 2 ** 7, times Restore off's, Denoise off's and
    Upscale's groups, 3, 3 and 5 sets each, less the empty one)."""
    def closed_sets(free, taken):
        out = []
        for mask in range(1, 1 << len(free)):
            chosen = [s for i, s in enumerate(free) if mask >> i & 1]
            if all(t in chosen for s in chosen for t in qt.IMPLIES.get(s, ()) if t in free):
                out.append(qt.closure(chosen + list(taken)))
        return out
    allowed = frozenset(qt.LADDER) - {'dither10', 'dither', 'sharpen', 'deband'}
    plan = qt.Plan(allowed=allowed, mode='least')
    for taken in ((), ('double',), ('restore_chroma', 'chroma')):
        free = [s for s in plan.order if s in allowed and s not in taken]
        judged = qt._judged(plan, allowed, taken, False)
        expected = closed_sets(free, taken)
        assert [open_ for _, open_ in judged] == [tuple(s for s in c if s not in taken) for c in expected]
        assert [reads for reads, _ in judged] == [qt.SAVING_READS.intersection(c) for c in expected]
    whole = frozenset(qt.LADDER)
    assert len(qt._judged(qt.Plan(allowed=whole, mode='least'), whole, (), False)) == 2 ** 7 * 3 * 3 * 5 - 1


def test_saving_reads_only_the_steps_it_names():
    """What a step saves depends, among the steps taken with it, only on SAVING_READS: any other step taken with
    it changes nothing (decide() reads each saving with SAVING_READS alone)."""
    others = [s for s in qt.ALL_STEPS if s not in qt.SAVING_READS]
    for cost, _, scale, *_ in _chains(7, 40):
        for step in qt.ALL_STEPS:
            for n in range(len(qt.SAVING_READS) + 1):
                for reads in itertools.combinations(sorted(qt.SAVING_READS), n):
                    alone = qt.saving(step, cost, scale, reads)
                    assert all(qt.saving(step, cost, scale, reads + (o,)) == alone for o in others)
                    assert qt.saving(step, cost, scale, reads + tuple(others)) == alone


def test_decide_reads_each_saving_once_per_set_it_reads(monkeypatch):
    """With the whole ladder allowed and every stage measured, a least-loss decision reads saving() at most once
    per step and set of SAVING_READS, not once per step of each of its thousands of combinations."""
    calls = []
    real = qt.saving
    monkeypatch.setattr(qt, 'saving', lambda *a: calls.append(a) or real(*a))
    cost = qt.Costs(30.0, **{f: 1.0 for f in qt.Costs._fields if f != 'frame'})
    plan = qt.Plan(allowed=frozenset(qt.LADDER), mode='least')
    assert qt.decide(cost, 5.0, UP2, plan=plan).steps == ()
    assert len(calls) <= len(qt.ALL_STEPS) * 2 ** len(qt.SAVING_READS) + len(qt.ALL_STEPS)


def test_fit_uses_the_measured_colour_decode_to_estimate_spline36():
    """The reading times the separate decoder. Switching combines it with Spline36's work."""
    def measure(desc, amount, own=0.1):
        fresh = [{'desc': 'luxacris chroma 1', 'avg': own * 1e6}, {'desc': desc, 'avg': amount * 1e6}]
        return qt.costs({'fresh': fresh})
    plain = measure('color decoding', 0.018)
    assert plain.chroma_back == pytest.approx(0.0828)
    assert plain.chroma_decode == pytest.approx(0.018)
    assert qt._costs(plain._asdict()) == plain
    old = qt._costs({'frame': 1.2, 'chroma': 0.1})
    assert old.chroma_back == old.chroma_decode == 0.0
    assert qt.saving('chroma', plain) == pytest.approx(0.0172)
    # When each step is useful, the pair still pays for Bilinear once.
    assert qt.predict(plain, ('chroma', 'bilinear')) == pytest.approx((0.018 + 0.0828) * 0.36)
    assert qt.saving('chroma', plain._replace(double=1.0)) == pytest.approx(0.0172)
    assert qt.saving('chroma', measure('color decoding', 0.009)) == pytest.approx(0.026)
    assert qt.saving('chroma', measure('color decoding, reshaping', 0.048)) == pytest.approx(0.0088)
    assert qt.saving('chroma', measure('color decoding, reshaping', 0.10)) == 0.0
    assert measure('color decoding, color encoding', 0.02).chroma_back == pytest.approx(0.084)
    assert measure('overlay, color decoding, color encoding', 0.02).chroma_back == 0.0
    assert measure('other', 10).chroma_back == 0.0
    assert measure('color decoding', 0.1, 0).chroma_back == 0.0
    assert measure('color decoding, color encoding', 0.02).chroma_decode == 0.02
    assert measure('overlay, color decoding', 0.1).chroma_decode == 0.0
    assert measure('color decoding', 0.1, 0).chroma_decode == 0.0


@pytest.mark.parametrize('mode', ['cumulative', 'prune', 'least', 'ranked'])
def test_fit_prices_the_same_bilinear_frame_from_chroma_and_spline36(mode):
    # Direct3D 11 2160p rates. Give Spline36 exactly the time Fit estimates, including conversion.
    def reading(*passes):
        work = [('color mapping', 8.14), *passes]
        return qt.costs({'fresh': [{'desc': desc, 'avg': round(ms * 1e6)} for desc, ms in work]})

    chroma = reading(('luxacris chroma 1', 0.18530), ('color decoding, reshaping', 0.14971))
    spline = reading(('ortho (vert) upscaling (spline36)', 0.111),
                     ('ortho (horiz) upscaling (spline36), color decoding, reshaping', 0.323159))
    budget = qt.budget(60, 120, speed=2.0, api='d3d11')
    pair = ('chroma', 'bilinear')
    plan = qt.Plan(order=pair, allowed=frozenset(pair), mode=mode)
    for cost, steps in [(chroma, pair), (spline, ('bilinear',))]:
        pick = qt.decide(cost, budget, plan=plan)
        assert pick.fits and pick.steps == steps
        assert pick.frame == pytest.approx(8.14 + 0.36 * (0.111 + 0.323159))
    for step in pair:
        one = plan._replace(allowed=frozenset([step]))
        assert not qt.decide(chroma, budget, plan=one).steps


@pytest.mark.parametrize('mode', ['cumulative', 'prune', 'least', 'ranked'])
def test_fast_chroma_stays_on_unless_both_steps_are_allowed_and_help(mode):
    # Spline36 would cost 0.20 ms. Bilinear would cost 0.072, saving 0.028 from Chroma's 0.1.
    cost = qt.Costs(10, chroma=0.1, chroma_back=0.2)
    both = ('chroma', 'bilinear')
    def plan(allowed):
        return qt.Plan(order=both, allowed=frozenset(allowed), mode=mode)
    assert qt.saving('chroma', cost) == 0
    assert qt.saving('bilinear', cost) == 0
    assert qt.predict(cost, both) == pytest.approx(9.972)
    for allowed in [('chroma',), ('bilinear',)]:
        assert qt.decide(cost, 9.99, plan=plan(allowed)) == qt.Decision((), False, 10)
    pick = qt.decide(cost, 9.99, plan=plan(both))
    assert pick.steps == both and pick.fits and pick.frame == pytest.approx(9.972)
    assert qt.decide(cost, 9.96, plan=plan(both)) == qt.Decision((), False, 10)
    unhelpful = cost._replace(chroma_back=0.4)
    assert qt.predict(unhelpful, both) == unhelpful.frame
    for fallback in ('nothing', 'most'):
        assert qt.decide(unhelpful, 9.99, plan=plan(both)._replace(nothing=fallback)) == qt.Decision((), False, 10)
    # Once Spline36 actually runs only the measured Spline36 time remains.
    stepped = cost._replace(chroma=0, chroma_back=0, spline36=0.2)
    pick = qt.decide(stepped, 9.9, plan=plan(both), taken=('chroma',))
    assert pick.steps == ('bilinear',) and pick.fits and pick.frame == pytest.approx(9.872)


@pytest.mark.parametrize('mode', ['cumulative', 'prune'])
@pytest.mark.parametrize('order', [('chroma', 'bilinear'), ('bilinear', 'chroma')])
def test_fast_chroma_pair_respects_the_ladder(mode, order):
    cost = qt.Costs(10, chroma=0.1, chroma_back=0.2, sharpen=0.1)

    def choose(steps):
        plan = qt.Plan(order=steps, allowed=frozenset(steps), mode=mode)
        return qt.decide(cost, 9.99, plan=plan).steps

    assert choose((*order, 'sharpen')) == ('chroma', 'bilinear')
    assert choose((order[0], 'sharpen', order[1])) == ('sharpen',)
    # Once the cheaper choice is Spline36 itself, keep its extra detail over Bilinear.
    cost = cost._replace(chroma_back=0.08)
    assert choose((*order, 'sharpen')) == ('chroma',)


def test_spline36_in_place_of_chroma_saves_its_time_less_spline36s():
    """Without a separate colour conversion timer, use the earlier shares as estimates.
    Where Upscale replaces Double, use the share at the picture's size."""
    cost = qt.Costs(8.6, 0.0, 1.0, 0.4, chroma=1.5)
    assert qt.SPLINE36_SHARE == 0.74 and qt.saving('chroma', cost) == pytest.approx(1.5 * 0.26)
    doubled = cost._replace(double=3.0)
    assert qt.SPLINE36_DOUBLED_SHARE == 0.42 and qt.saving('chroma', doubled) == pytest.approx(1.5 * 0.58)
    assert qt.saving('chroma', doubled, UP2, ('chroma', 'double')) == pytest.approx(1.5 * 0.26)
    assert qt.saving('chroma', qt.Costs(8.6)) == 0.0
    assert qt.STEPS == ('denoise_temporal', 'restore_chroma', 'restore', 'chroma', 'max', 'stream', 'double', 'downscale',
                        'dither10')
    # Dither's error diffusion at 10 bits first, then each combination without it and with it
    assert qt.RANKED[:6] == ((), ('dither10',), ('chroma',), ('chroma', 'dither10'), ('denoise_temporal',),
                             ('denoise_temporal', 'dither10'))
    assert qt.RANKED[-1] == ('chroma', 'denoise_temporal', 'restore_chroma', 'restore', 'max', 'stream', 'double',
                             'downscale', 'dither10')
    # every combination once, each lighter one (Chroma, Denoise's Temporal, Restore's chroma, Restore) before the
    # same with Double Movie for Double Max, then with Double Stream for Double Movie (only with Restore running: 8
    # lighter ones), then with Upscale for Double, then each of those with Mitchell for Downscale; each without and
    # with the 10-bit step
    assert len(set(qt.RANKED)) == len(qt.RANKED) == 2 * 2 * (12 + 12 + 8 + 8 + 12) == 208
    assert qt.STEP_NAMES['chroma'] == 'Spline36 in place of Chroma'
    assert qt.line(True, ('chroma',), False) == 'Spline36 in place of Chroma'
    assert qt.ordered(('double', 'chroma', 'restore_chroma')) == ('restore_chroma', 'chroma', 'double')
    # a cache entry written before the step existed reads as Chroma not measured (0)
    assert qt._costs({k: v for k, v in cost._asdict().items() if k != 'chroma'}) == cost._replace(chroma=0.0)
    assert qt._costs(cost._asdict()) == cost


def test_status_texts():
    when = qt.timing(14.04, 16.683, 59.94)
    assert when == '14.0 of 16.7 ms per frame at 59.94 fps'
    cost = qt.Costs(14.04)
    assert qt.value(True, (), False) == 'Auto' and qt.value(True, (), False, measuring=True) == 'Auto · measuring…'
    assert qt.value(True, ('double',), False) == 'Auto · 1 step down'
    assert qt.value(True, ('restore_chroma', 'double'), True) == 'Auto · 2 steps down · frames drop'
    assert qt.value(True, (), True) == 'Auto · frames drop'
    assert qt.value(False, (), True) == 'Keep my choices · frames drop' and qt.value(False, (), False) == 'Keep my choices'
    assert qt.line(True, ('double', 'restore_chroma'), False, cost, 16.683, 59.94) == (
        f'Restore luma only · Upscale in place of Double · {when}')
    assert qt.line(True, ('double',), False, cost, 16.683, 59.94, cached=True) == (
        f'Upscale in place of Double (measured before on this GPU) · {when}')
    assert qt.line(True, (), True, cost, 16.683, 59.94) == (
        f'Frames drop · {when} · no lighter step makes the frame fit, so nothing is given up')
    assert qt.line(False, (), True, cost, 16.683, 59.94) == f'Keep my choices · frames drop · {when}'
    assert qt.line(True, (), False, cost, 16.683, 59.94) == f'Everything runs · {when}'
    assert qt.line(True, (), False, measuring=True) == 'Measuring this GPU…' and qt.line(True, (), False) == ''
    for text in (qt.line(True, qt.STEPS, True, cost, 16.683, 59.94), *qt.STEP_NAMES.values()):
        assert 'Lux Acris' not in text


# ---------------------------------------------------------------- the cache
def test_the_cache_round_trips_and_a_new_gpu_or_driver_empties_it(tmp_path):
    path = tmp_path / 'gpu-fit.json'
    cache = qt.Cache(path, GPU)
    assert cache.get('k') is None
    assert cache.put('k', qt.Costs(9.0, 7.0, 0.0, 0.0), 'd3d11 · 1920×1080 → 3840×2160')
    assert qt.Cache(path, GPU).get('k') == qt.Costs(9.0, 7.0, 0.0, 0.0)
    data = json.loads(path.read_text(encoding='utf-8'))
    assert data['version'] == qt.VERSION and data['gpu'] == [list(GPU[0])] and data['entries']['k']['what']
    driver = qt.Cache(path, (('Example GPU', 0x1234, 0x5678, '1.0.0.2'),))
    assert driver.get('k') is None and driver.invalidated            # a new driver measures afresh
    other = qt.Cache(path, (('NVIDIA GeForce RTX 4060', 0x10DE, 0x2882, '1.0'),))
    assert other.get('k') is None and other.invalidated
    other.put('j', qt.Costs(5.0))                                    # rewritten for the new GPU: the old one's gone
    assert 'k' not in json.loads(path.read_text(encoding='utf-8'))['entries']
    path.write_text('{not json', encoding='utf-8')
    assert qt.Cache(path, GPU).get('k') is None


def test_the_cache_keeps_the_most_recent_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(qt, 'MAX_ENTRIES', 2)
    cache = qt.Cache(tmp_path / 'c.json', GPU)
    for i, stamp in enumerate(('2026-01-01', '2026-01-03', '2026-01-02')):
        monkeypatch.setattr(qt.time, 'strftime', lambda *_, s=stamp: s)
        cache.put(f'k{i}', qt.Costs(float(i)))
    assert set(qt.Cache(tmp_path / 'c.json', GPU).load()) == {'k1', 'k2'}


def test_a_stepped_chain_has_its_own_key_and_its_entry_expires(tmp_path, monkeypatch):
    parts = {'gpu': list(GPU[0]), 'api': 'd3d11', 'shaders': ['double:double-clean-x.glsl']}
    running = ['double:double-streamed-y.glsl', 'restore:rca-c-z.glsl']
    k = qt.stepped_key(parts, ('stream',), running)
    assert k != qt.key(parts)                                                   # never read as the whole chain
    assert k == qt.stepped_key(parts, ('stream',), running[::-1])               # the order of the shaders
    assert k != qt.stepped_key(parts, ('stream',), ['double:double-streamed-new.glsl', running[1]])   # a new file
    assert k != qt.stepped_key(parts, ('stream', 'chroma'), running)            # other steps
    assert k != qt.stepped_key({**parts, 'api': 'vulkan'}, ('stream',), running)    # the whole chain's parts
    path = tmp_path / 'gpu-fit.json'
    cache = qt.Cache(path, GPU)
    assert cache.get(k, within=qt.STEPPED_S) is None                            # a miss
    cache.put(k, qt.Costs(10.9, 4.6, 0.25, 0.25), 'stepped', ('stream',))
    fresh = qt.Cache(path, GPU)
    assert fresh.get(k, within=qt.STEPPED_S) == qt.Costs(10.9, 4.6, 0.25, 0.25)    # a hit
    assert fresh.load()[k]['stepped'] == ['stream']
    real = time.time
    now = real()
    monkeypatch.setattr(qt.time, 'time', lambda: now + qt.STEPPED_S + 60)
    assert fresh.get(k, within=qt.STEPPED_S) is None                            # measured again after a week
    assert fresh.get(k) is not None                                             # (a whole chain's never expires)
    monkeypatch.setattr(qt.time, 'time', lambda: now - 3600)
    assert fresh.get(k, within=qt.STEPPED_S) is None                            # stamped later than now: too old
    monkeypatch.setattr(qt.time, 'time', real)
    # the age is the entry's epoch seconds: a local-time stamp moved by a clock or time-zone change does not count
    entry = fresh.load()[k]
    assert entry['epoch'] == pytest.approx(now, abs=5)
    entry['measured'] = '2099-01-01 00:00:00'
    assert fresh.get(k, within=qt.STEPPED_S) is not None
    entry['measured'] = time.strftime('%Y-%m-%d %H:%M:%S')
    entry.pop('epoch')                                                          # no epoch: too old, whatever
    assert fresh.get(k, within=qt.STEPPED_S) is None                            # the stamp says
    # a new GPU or driver empties the stepped entries with the rest
    assert qt.Cache(path, (('Example GPU', 0x1234, 0x5678, '1.0.0.2'),)).get(k, qt.STEPPED_S) is None


def test_a_stepped_entry_is_confirmed_by_two_separate_plays_over_the_budget(tmp_path, monkeypatch):
    cache = qt.Cache(tmp_path / 'gpu-fit.json', GPU)
    over = qt.Costs(9.4, 4.6, 0.25, 0.25)
    cache.put('s', over, 'stepped', ('stream',), over=True, play='a')
    assert not cache.confirmed('s') and cache.load()['s']['over'] == 1
    cache.put('s', over, 'stepped', ('stream',), over=True, play='a')        # the same play again: not counted
    assert not cache.confirmed('s')
    # play b fits at first, then is over the budget and steps: an over play all the same
    cache.put('s', qt.Costs(8.0), 'stepped', ('stream',), over=False, play='b')
    assert cache.load()['s']['over'] == 1 and cache.load()['s']['frame'] == 8.0 and not cache.confirmed('s')
    cache.put('s', over, 'stepped', ('stream',), over=True, play='b')
    assert cache.confirmed('s') and qt.Cache(cache.path, GPU).confirmed('s')        # written to the file
    # over, a play that fits, over: the fit between showed the over readings were noise, the count starts again
    cache.put('n', over, 'stepped', ('stream',), over=True, play='a')
    cache.put('n', qt.Costs(8.0), 'stepped', ('stream',), over=False, play='b')
    cache.put('n', over, 'stepped', ('stream',), over=True, play='c')
    assert not cache.confirmed('n') and cache.load()['n']['over'] == 1
    cache.put('n', over, 'stepped', ('stream',), over=True, play='d')
    assert cache.confirmed('n')
    # a count that is not a number (a file edited by hand) counts as none, in put and in confirmed
    data = json.loads(cache.path.read_text(encoding='utf-8'))
    data['entries']['n']['over'] = 'x'
    cache.path.write_text(json.dumps(data), encoding='utf-8')
    cache = qt.Cache(cache.path, GPU)
    assert not cache.confirmed('n')
    cache.put('n', over, 'stepped', ('stream',), over=True, play='e')
    assert cache.load()['n']['over'] == 1
    # counted only within a week of the first: later, the count starts again
    now = time.time()
    monkeypatch.setattr(qt.time, 'time', lambda: now + qt.STEPPED_S + 60)
    cache.put('s', over, 'stepped', ('stream',), over=True, play='c')
    assert not cache.confirmed('s') and cache.load()['s']['over'] == 1
    # a whole chain's entry never counts
    cache.put('k', over, 'whole', over=True, play='c')
    assert 'over' not in cache.load()['k'] and not cache.confirmed('k')
    assert not cache.confirmed('missing')


def test_a_stepped_entrys_plays_over_the_budget_count_at_one_count_of_the_output_renders(tmp_path):
    """A play over the budget at another count of the output stages' renders (Costs.renders beyond
    RENDERS_SAME: 1.0 and then 1.5) counts afresh: the entry is read only at its own count (Cache.get); within
    it (1.5 and 1.5 x 1.019) the plays add up."""
    cache = qt.Cache(tmp_path / 'gpu-fit.json', GPU)
    cache.put('s', qt.Costs(9.4, renders=1.0), 'stepped', ('stream',), over=True, play='a')
    cache.put('s', qt.Costs(9.6, renders=1.5), 'stepped', ('stream',), over=True, play='b')
    assert not cache.confirmed('s') and cache.load()['s']['over'] == 1
    cache.put('s', qt.Costs(9.6, renders=1.5 * 1.019), 'stepped', ('stream',), over=True, play='c')
    assert cache.confirmed('s') and cache.load()['s']['over'] == 2


def test_a_frames_time_shown_is_mpvs_resampled_refreshes():
    """quality_tiers.shown_ms: a whole number of refreshes where mpv resamples the video to it (within
    SYNC_RESAMPLE), else the frame's own time."""
    assert qt.shown_ms(59.5, 120) == pytest.approx(2000 / 120)
    assert qt.shown_ms(60, 120) == 2000 / 120 == 1000 / 60
    assert qt.shown_ms(23.976, 120) == pytest.approx(5000 / 120)
    assert qt.shown_ms(59.0, 120) == pytest.approx(1000 / 59)
    assert qt.shown_ms(59.403, 120) == pytest.approx(1000 / 59.403)    # mpv's factor 1.01005: not resampled
    assert qt.shown_ms(120 / 2.0199, 120) == pytest.approx(2000 / 120)  # 1.00995: resampled
    assert qt.shown_ms(80, 120) == pytest.approx(12.5)
    assert qt.shown_ms(130, 120) == pytest.approx(1000 / 130)


def test_the_newer_entry_is_the_one_measured_later_within_one_second(tmp_path, monkeypatch):
    """Two players write in the same second (the local-time stamps are equal): the epoch says which is newer."""
    monkeypatch.setattr(qt.time, 'strftime', lambda *_: '2026-10-18 12:00:00')
    now = time.time()
    first, second = qt.Cache(tmp_path / 'gpu-fit.json', GPU), qt.Cache(tmp_path / 'gpu-fit.json', GPU)
    monkeypatch.setattr(qt.time, 'time', lambda: now)
    first.put('s', qt.Costs(9.0), 'first', ('stream',), over=True, play='a')
    monkeypatch.setattr(qt.time, 'time', lambda: now + 0.4)
    second.load()
    second.put('s', qt.Costs(7.0), 'second', ('stream',), over=False, play='b')
    monkeypatch.setattr(qt.time, 'time', lambda: now + 0.8)
    first.put('k', qt.Costs(5.0), 'whole')        # the first player writes again: the second's 's' is newer
    assert qt.Cache(tmp_path / 'gpu-fit.json', GPU).get('s').frame == 7.0
    # and the oldest by epoch goes first at the limit, whatever its stamp says
    monkeypatch.setattr(qt, 'MAX_ENTRIES', 2)
    monkeypatch.setattr(qt.time, 'time', lambda: now + 1.2)
    first.put('j', qt.Costs(6.0), 'whole')
    assert set(qt.Cache(tmp_path / 'gpu-fit.json', GPU).load()) == {'k', 'j'}


def test_a_verdict_of_too_few_refreshes_keeps_the_fewest_frames_a_second_found(tmp_path, monkeypatch):
    """Two players find the verdict on one chain and display rate: the entry keeps the fewer frames a second
    (a verdict bars its own and more), unless the one before is older than a week."""
    path, chain, now = tmp_path / 'gpu-fit.json', qt.late_key('up', 120), time.time()
    monkeypatch.setattr(qt.time, 'time', lambda: now)
    first, second = qt.Cache(path, GPU), qt.Cache(path, GPU)
    assert first.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=30)
    assert first.late_fps(chain, qt.STEPPED_S) == 30
    second.load()                                       # read before the first player's next verdict
    monkeypatch.setattr(qt.time, 'time', lambda: now + 1)
    first.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=24)
    assert first.late_fps(chain, qt.STEPPED_S) == 24
    monkeypatch.setattr(qt.time, 'time', lambda: now + 2)
    second.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=30)
    assert second.late_fps(chain, qt.STEPPED_S) == 24 and qt.Cache(path, GPU).late_fps(chain, qt.STEPPED_S) == 24
    later = now + qt.STEPPED_S + 60                     # a week on, the old one holds nothing
    monkeypatch.setattr(qt.time, 'time', lambda: later)
    assert second.late_fps(chain, qt.STEPPED_S) is None
    second.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=30)
    assert second.late_fps(chain, qt.STEPPED_S) == 30


@pytest.mark.parametrize('kept', [None, '24', True, 24.0, 0, -1])
def test_a_verdicts_frames_a_second_are_read_only_as_a_whole_number_above_0(tmp_path, kept):
    """Any other value in the file (hand-edited, damaged) holds no verdict, and the next verdict on its chain is
    kept as found."""
    path, chain = tmp_path / 'gpu-fit.json', qt.late_key('up', 120)
    assert qt.Cache(path, GPU).put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=24)
    assert qt.Cache(path, GPU).late_fps(chain, qt.STEPPED_S) == 24
    data = json.loads(path.read_text(encoding='utf-8'))
    if kept is None:
        del data['entries'][chain]['fps']
    else:
        data['entries'][chain]['fps'] = kept
    path.write_text(json.dumps(data), encoding='utf-8')
    cache = qt.Cache(path, GPU)
    assert cache.late_fps(chain, qt.STEPPED_S) is None
    assert cache.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=30)
    assert cache.late_fps(chain, qt.STEPPED_S) == 30 and qt.Cache(path, GPU).late_fps(chain, qt.STEPPED_S) == 30


@pytest.mark.parametrize('kept', [None, '24', True, 24.0, 0, -1])
@pytest.mark.parametrize('next_write', ['its chain', 'another chain'])
def test_a_newer_entry_with_no_verdict_leaves_the_verdict_of_the_week_as_it_was(tmp_path, monkeypatch, kept,
                                                                                next_write):
    """The file's entry of a chain's verdict, newer than this player's, holds no verdict (hand-edited, damaged):
    this player's next write, of that chain or another, keeps its own verdict (24); at a write of another chain
    with its own stamp, so its week is not renewed."""
    path, chain, now = tmp_path / 'gpu-fit.json', qt.late_key('up', 120), [int(time.time()) + 0.0002]
    monkeypatch.setattr(qt.time, 'time', lambda: now[0])
    cache = qt.Cache(path, GPU)
    assert cache.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=24)
    stamp = cache.load()[chain]['epoch']
    now[0] += 1
    data = json.loads(path.read_text(encoding='utf-8'))
    damaged = data['entries'][chain]
    damaged['epoch'] = now[0]
    if kept is None:
        del damaged['fps']
    else:
        damaged['fps'] = kept
    path.write_text(json.dumps(data), encoding='utf-8')
    assert qt.Cache(path, GPU).late_fps(chain, qt.STEPPED_S) is None and cache.late_fps(chain, qt.STEPPED_S) == 24
    now[0] += 1
    if next_write == 'its chain':
        assert cache.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=30)
    else:
        assert cache.put('another chain', qt.Costs(1.0))
        assert cache.load()[chain]['epoch'] == qt.Cache(path, GPU).load()[chain]['epoch'] == stamp
    assert cache.late_fps(chain, qt.STEPPED_S) == qt.Cache(path, GPU).late_fps(chain, qt.STEPPED_S) == 24


@pytest.mark.parametrize('fps', [0, -1, 24.0, True, '24'])
def test_a_verdict_put_with_no_whole_number_writes_nothing(tmp_path, monkeypatch, fps):
    """put reads its own frames a second as late_fps reads them: a value that is no whole number above 0 is no
    verdict, and nothing is written: the one held (24) stays as it was, its week counted from its own stamp (six
    days on, it still bars; eight days on, it is gone), and a chain with none held gets no entry."""
    path, chain, now = tmp_path / 'gpu-fit.json', qt.late_key('up', 120), [time.time()]
    monkeypatch.setattr(qt.time, 'time', lambda: now[0])
    cache = qt.Cache(path, GPU)
    assert cache.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=24)
    held = qt.Cache(path, GPU).load()[chain]
    now[0] += 6 * 24 * 3600
    assert not cache.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=fps)
    assert qt.Cache(path, GPU).load()[chain] == held and cache.load()[chain]['epoch'] == held['epoch']
    assert cache.late_fps(chain, qt.STEPPED_S) == qt.Cache(path, GPU).late_fps(chain, qt.STEPPED_S) == 24
    other = qt.late_key('up', 60)
    assert not cache.put(other, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=fps)
    assert other not in cache.load() and other not in qt.Cache(path, GPU).load()
    now[0] += 2 * 24 * 3600
    assert cache.late_fps(chain, qt.STEPPED_S) is None and qt.Cache(path, GPU).late_fps(chain, qt.STEPPED_S) is None


def test_of_two_costs_as_new_the_files_are_kept_at_a_write_of_another_chain(tmp_path, monkeypatch):
    """Two players measure one chain within one millisecond, as new as each other: the first player's next write
    of another chain keeps the file's costs (of two as new, the file's)."""
    path, chain, now = tmp_path / 'gpu-fit.json', 'chain', [int(time.time()) + 0.0002]
    monkeypatch.setattr(qt.time, 'time', lambda: now[0])
    first, second = qt.Cache(path, GPU), qt.Cache(path, GPU)
    assert first.put(chain, qt.Costs(5.0))
    now[0] += 0.0001
    assert second.put(chain, qt.Costs(7.0))
    now[0] += 60
    assert first.put('another chain', qt.Costs(1.0))
    assert first.get(chain) == qt.Cache(path, GPU).get(chain) == qt.Costs(7.0)


@pytest.mark.parametrize('next_write', ['its chain', 'another chain'])
def test_of_two_entries_as_new_the_files_is_kept(tmp_path, monkeypatch, next_write):
    """Two players write one chain's verdict within one millisecond, as new as each other: the first player's
    next write, of that chain or another, keeps the file's (here the fewer frames a second)."""
    path, chain, now = tmp_path / 'gpu-fit.json', qt.late_key('up', 120), [int(time.time()) + 0.0002]
    monkeypatch.setattr(qt.time, 'time', lambda: now[0])
    first, second = qt.Cache(path, GPU), qt.Cache(path, GPU)
    assert first.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=30)
    now[0] += 0.0001
    assert second.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=24)
    assert first.load()[chain]['epoch'] == first._read()[chain]['epoch'] and first.late_fps(chain, qt.STEPPED_S) == 30
    now[0] += 60
    if next_write == 'its chain':
        assert first.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=30)
    else:
        assert first.put('another chain', qt.Costs(1.0))
    assert qt.Cache(path, GPU).late_fps(chain, qt.STEPPED_S) == 24


@pytest.mark.parametrize('gap', [0.0001, 1.0], ids=['one millisecond', 'a second apart'])
@pytest.mark.parametrize('next_write', ['its chain', 'another chain'])
def test_where_two_players_writes_of_a_verdict_cross_the_fewer_comes_back(tmp_path, monkeypatch, gap, next_write):
    """The second player reads the file before the first writes its verdict (24) and writes its own (30) after
    it: the file holds 30, the first player 24. The first player's next write, of that chain or another, puts the
    fewer back."""
    path, chain, now = tmp_path / 'gpu-fit.json', qt.late_key('up', 120), [int(time.time()) + 0.0002]
    monkeypatch.setattr(qt.time, 'time', lambda: now[0])
    first, second = qt.Cache(path, GPU), qt.Cache(path, GPU)
    assert first.put('seed', qt.Costs(1.0))
    second.load()
    before = second._read()                             # the second player's read, before the first's write
    assert first.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=24)
    now[0] += gap
    monkeypatch.setattr(second, '_read', lambda: before)
    assert second.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=30)
    assert qt.Cache(path, GPU).late_fps(chain, qt.STEPPED_S) == 30 and first.late_fps(chain, qt.STEPPED_S) == 24
    now[0] += 60
    if next_write == 'its chain':
        assert first.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=30)
    else:
        assert first.put('another chain', qt.Costs(1.0))
    assert first.late_fps(chain, qt.STEPPED_S) == 24 and qt.Cache(path, GPU).late_fps(chain, qt.STEPPED_S) == 24


def test_a_fewer_verdict_written_last_with_an_older_stamp_is_kept(tmp_path, monkeypatch):
    """The second player stamps its verdict (24) and writes it only after the first has written its own (30),
    stamped later from a file without the 24: the file holds the older 24. The first player's next write, of
    another chain, keeps the 24, though its own entry is the newer."""
    path, chain, now = tmp_path / 'gpu-fit.json', qt.late_key('up', 120), [int(time.time()) + 0.0002]
    monkeypatch.setattr(qt.time, 'time', lambda: now[0])
    first, second = qt.Cache(path, GPU), qt.Cache(path, GPU)
    write, held = qt.atomic_file.write_text, []
    with monkeypatch.context() as late:
        late.setattr(qt.atomic_file, 'write_text', lambda *args: held.append(args))
        assert second.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=24)
    now[0] += 1
    assert first.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=30)
    write(*held.pop())                                  # the second player's write lands now
    assert first.late_fps(chain, qt.STEPPED_S) == 30 and qt.Cache(path, GPU).late_fps(chain, qt.STEPPED_S) == 24
    now[0] += 60
    assert first.put('another chain', qt.Costs(1.0))
    assert first.late_fps(chain, qt.STEPPED_S) == 24 and qt.Cache(path, GPU).late_fps(chain, qt.STEPPED_S) == 24


def test_a_verdict_older_than_a_week_is_not_put_back_over_a_newer_one(tmp_path, monkeypatch):
    """The first player's verdict (24) is a week old when another player's newer one (30) is in the file: the
    first player's next write, of another chain, keeps the file's 30."""
    path, chain, now = tmp_path / 'gpu-fit.json', qt.late_key('up', 120), time.time()
    monkeypatch.setattr(qt.time, 'time', lambda: now)
    first = qt.Cache(path, GPU)
    assert first.put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=24)
    later = now + qt.STEPPED_S + 60
    monkeypatch.setattr(qt.time, 'time', lambda: later)
    assert qt.Cache(path, GPU).put(chain, qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=30)
    assert first.put('another chain', qt.Costs(1.0))
    assert first.late_fps(chain, qt.STEPPED_S) == 30 and qt.Cache(path, GPU).late_fps(chain, qt.STEPPED_S) == 30


def test_stepped_entries_older_than_a_week_never_push_whole_chains_out(tmp_path, monkeypatch):
    monkeypatch.setattr(qt, 'MAX_ENTRIES', 3)
    cache = qt.Cache(tmp_path / 'gpu-fit.json', GPU)
    now = time.time()
    monkeypatch.setattr(qt.time, 'time', lambda: now - qt.STEPPED_S - 3600)
    for name in ('old1', 'old2'):
        cache.put(name, qt.Costs(9.0), 'stepped', ('stream',))
    monkeypatch.setattr(qt.time, 'time', lambda: now)
    for name in ('w1', 'w2', 'w3'):
        cache.put(name, qt.Costs(5.0), 'whole')
    # the stale stepped entries went first, every whole chain stayed (the limit counts stepped entries too)
    assert set(qt.Cache(cache.path, GPU).load()) == {'w1', 'w2', 'w3'}
    cache.put('s', qt.Costs(9.0), 'stepped', ('stream',))
    assert len(qt.Cache(cache.path, GPU).load()) == 3


def test_a_whole_chain_entry_with_only_some_stages_loads(tmp_path):
    path = tmp_path / 'gpu-fit.json'
    old = {'frame': 10.1, 'double': 7.0, 'restore': 0.5, 'restore_chroma': 0.25, 'luma_back': 0.0,
           'what': 'd3d11 · 1920×1080 → 3840×2160 · 5 shaders', 'epoch': 1.0}
    path.write_text(json.dumps({'version': qt.VERSION, 'gpu': [list(GPU[0])], 'entries': {'k': old}}),
                    encoding='utf-8')
    cache = qt.Cache(path, GPU)
    assert cache.get('k') == qt.Costs(10.1, 7.0, 0.5, 0.25) and not cache.invalidated
    cache.put('s', qt.Costs(9.0), 'stepped', ('stream',))                         # a new entry beside the old one
    entries = json.loads(path.read_text(encoding='utf-8'))['entries']
    assert 'stepped' not in entries['k'] and entries['s']['stepped'] == ['stream']
    assert qt.Cache(path, GPU).get('k') == qt.Costs(10.1, 7.0, 0.5, 0.25)


def test_the_cache_path_moves_with_the_variable(tmp_path, monkeypatch):
    monkeypatch.setenv(qt.CACHE_ENV, str(tmp_path / 'x.json'))
    assert qt.cache_path() == tmp_path / 'x.json' and qt.cache().path == tmp_path / 'x.json'
    monkeypatch.delenv(qt.CACHE_ENV)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    assert qt.cache_path() == tmp_path / 'LuxAcris' / 'gpu-fit.json'


# ---------------------------------------------------------------- in the player
@pytest.fixture
def player(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    settings.setValue('display/refresh_sync', 'audio')    # the video rate sets the frame budget
    window = PlayerWindow(settings=settings)
    props, notes = {}, []
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    monkeypatch.setattr(window.backend, 'note', notes.append)
    window.props, window.notes = props, notes
    yield window
    import shiboken6
    if shiboken6.isValid(window):       # a test may have deleted it
        window.settings_menu.hide()
        window.close()


def test_vulkan_dithers_to_the_depth_that_reaches_the_display(player, monkeypatch):
    """libplacebo's dither on Vulkan quantises to the output depth (mpv's auto would take the display's,
    not capped by the swapchain's); Direct3D 11 keeps auto."""
    from luxacris import dither
    monkeypatch.setattr(dither, 'plan', lambda *args, **kwargs: ('temporal', None, 'temporal'))
    play(player)
    assert player.props['dither-depth'] == 'auto'
    player.gpu_context, player.output_depth = 'winvk', 8
    player.apply_picture()
    assert player.props['dither-depth'] == 8


def play(window, fps=120.0, params=HD, shown=(3840, 2160)):
    """A 1080p video doubled into a 4K window on Direct3D 11, Double and Restore (a preset picked by
    hand, so it runs at once) on."""
    window.gpu_context = 'd3d11'
    window.restorer.setCurrentText('Restore · compressed video')
    window.set_picture({'rescale': True, 'artifacts': True})
    window.video_params = dict(params)
    window._video_format_changed(force=True)
    window.scale_state = Scaling((params['w'], params['h']), shown)
    window.loaded, window.video_fps = True, fps
    window.apply_picture()


def read(window, reply):
    """A reply read long after the picture last changed (all its samples are of this chain)."""
    window._tier_since = time.monotonic() - 60
    window._cost_from(reply)


def single_stage(player, **choices):
    play(player, fps=60, shown=(1920, 1080))
    player.output_depth = 8
    player.set_picture({'rescale': False, 'artifacts': False, 'deband': False, 'denoise': False,
                        'sharpen': False, 'dither': 'Blue noise · static', **choices})


@pytest.mark.parametrize(('step', 'choices', 'desc', 'rest'), [
    ('sharpen', {'sharpen': True, 'sharpener': 'Medium'}, 'luxacris sharpen (medium)', 15.0),
    ('deband', {'deband': True, 'debander': 'Deband · detail-preserving'}, 'PMP 1', 13.73),
    ('denoise', {'denoise': True}, 'luxacris denoise 1', 15.0),
    ('denoise_temporal', {'denoise': True, 'denoiseTemporal': True}, 'luxacris denoise 1', 13.8),
    ('dither', {'dither': 'Error diffusion'}, 'luxacris dither 8-bit', 15.0),
    ('bilinear', {'rescale': True, 'rescaleDoubleFrom': None, 'chroma': 'spline36'}, 'chroma upscaling (spline36)', 15.0),
], ids=['Sharpen', 'Deband', 'Denoise', 'Temporal', 'Dither', 'Bilinear'])
def test_fit_measures_and_steps_the_only_stage(player, step, choices, desc, rest):
    single_stage(player, **choices)
    if step == 'deband':
        player.gpu_context = 'winvk'       # mpv built-in saves time here
    if step not in qt.ON_AS_SHIPPED:
        player.presets.command({'op': 'step', 'id': step, 'on': True})
    player.apply_picture()
    slow = passes(rest=rest)
    slow['fresh'].append({'desc': desc, 'avg': 3e6})
    read(player, slow)
    first = (player._cost_timer.isActive(), player.tier_cost and player.tier_cost.frame, player.tier_steps)
    read(player, slow)
    assert (first, player.tier_steps) == ((True, pytest.approx(rest + 3), ()), (step,))
    assert not player.tier_cached
    assert player.picture_values()['gpuFit'] == 'Auto · 1 step down'
    assert qt.STEP_NAMES[step] in player.gpu_fit_line()
    # The new chain has its own live reading, including when its only step was taken.
    read(player, passes(rest=12))
    assert player._cost_timer.isActive() and player.tier_cost.frame == 12
    if step in qt.CANDIDATES:
        assert player._tier_key is None and player._tier_step_key is None


def test_fit_skips_a_chain_with_no_stage_to_step(player):
    single_stage(player)
    read(player, passes(rest=18))
    assert player.tier_cost is None and not player._cost_timer.isActive()


def test_fit_follows_a_ladder_change_while_sharpen_runs_alone(player):
    single_stage(player, sharpen=True, sharpener='Medium')
    read(player, passes(rest=24))
    read(player, passes(rest=24))
    assert player.tier_drops
    player.presets.command({'op': 'step', 'id': 'sharpen', 'on': False})
    read(player, passes(rest=18))
    assert player.tier_cost is None and not player._cost_timer.isActive()
    assert not player.tier_drops and player.gpu_fit_line() == ''
    player.presets.command({'op': 'step', 'id': 'sharpen', 'on': True})
    assert player._cost_timer.isActive()


def without_stream(window):
    """The chain as one where Double Stream cannot take Double Movie's place (the tests of Upscale's step
    and of the budget, whose made-up times would otherwise take Double Stream first)."""
    window._tier_stream_off = lambda asked=True: None


def restore_shader(window):
    paths = window.props['glsl-shaders'].paths_of('restore')
    return Path(paths[0]).name if paths else None


needs_double = pytest.mark.skipif(not doubler.shipped('clean'), reason='Double Movie weights are not in this build')


def only_ladder_steps(player, *allowed):
    for step in qt.LADDER:
        if player.presets.ladder().steps[step].on != (step in allowed):
            player.presets.command({'op': 'step', 'id': step, 'on': step in allowed})


@pytest.mark.parametrize(('fit', 'restriction'), [
    ('Keep my choices', 'Double locked'), ('Auto', 'Double locked'),
    ('Auto', 'all locked'), ('Auto', 'ladder off'), ('Auto', 'condition'),
])
@needs_double
def test_double_still_reports_the_frame_with_steps_held(player, fit, restriction):
    from conftest import use_your_shaders
    play(player, fps=60)
    player.set_picture({'gpuFit': fit, 'artifacts': restriction == 'all locked', 'chroma': 'bilinear',
                        'deband': False, 'sharpen': False, 'dither': 'Blue noise · static'})
    if restriction == 'ladder off':
        only_ladder_steps(player)
    elif restriction == 'condition':
        only_ladder_steps(player, 'double')
        player.presets.command({'op': 'when', 'id': 'double', 'condition': 'uhd'})
    else:
        stages = ('double',) if restriction == 'Double locked' else {s for group in qt.STEP_STAGES.values() for s in group}
        for stage in stages:
            player.presets.command({'op': 'lock', 'stage': stage, 'on': True})
    use_your_shaders(player, Path(__file__).parent / 'fixtures' / 'user_shaders' / 'output_tint.glsl')
    slow = passes(dbl=12, rest=10)
    slow['fresh'].append({'desc': 'test output tint', 'avg': 1e6})
    read(player, slow)
    read(player, slow)
    values = player.picture_values()
    assert values['gpuFit'] == f'{fit} · frames drop' and not player.tier_steps
    assert values['rescale'] == 'On · Double (frames drop)' and player.doubler_cost.frame == 23
    assert '23.0 of 16.7 ms' in player.gpu_fit_line() and 'your shaders 1.0 ms' in player.gpu_fit_line()
    assert 'Fit to this GPU: ' + player.gpu_fit_line() in player.processing_lines()
    reason = player.presets.held('double') if fit == 'Auto' else 'keeps your choices'
    assert any(note.startswith('Player: Frames drop') and reason in note for note in player.notes)
    assert player._cost_timer.isActive()


@pytest.mark.parametrize(('stage', 'shown', 'api'), [
    ('Restore', (1920, 1080), 'd3d11'), ('Chroma', (1920, 1080), 'd3d11'),
    ('Downscale', (1280, 720), 'winvk'), ('Dither', (1920, 1080), 'd3d11'),
])
def test_running_stage_reports_drops_with_the_ladder_off(player, stage, shown, api):
    single_stage(player)
    player.scale_state = Scaling((1920, 1080), shown)
    player.gpu_context, player.output_depth = api, 10
    only_ladder_steps(player)
    choices = {'Restore': {'artifacts': True}, 'Chroma': {'rescale': True},
               'Downscale': {'rescale': True, 'chroma': 'bilinear'},
               'Dither': {'dither': 'Error diffusion'}}
    player.set_picture(choices[stage])
    read(player, passes(rest=23))
    read(player, passes(rest=23))
    assert player._cost_timer.isActive() and player.tier_drops and not player.tier_steps


def test_compare_keeps_the_last_verdict_and_resumes_probes(player):
    single_stage(player, sharpen=True, sharpener='Medium')
    read(player, passes(rest=24))
    read(player, passes(rest=24))
    player.compare.setChecked(True)
    player.apply_picture()
    read(player, passes(rest=3))
    assert not player._cost_timer.isActive() and player.gpu_fit_line() == ''
    assert player.tier_drops and player.tier_cost.frame == 24
    player.compare.setChecked(False)
    player.apply_picture()
    assert player._cost_timer.isActive() and player._cost_samples == 0
    read(player, passes(rest=3))
    read(player, passes(rest=3))
    assert not player.tier_drops and player.tier_cost.frame == 3


@pytest.mark.parametrize(('choices', 'pixel', 'step'), [
    ({'rescale': True, 'chroma': 'spline36'}, 'yuv444p', 'bilinear'),
    ({'rescale': True, 'chroma': 'bilinear'}, 'yuv420p', 'bilinear'),
    ({'denoise': True, 'denoiseTemporal': False}, 'yuv420p', 'denoise_temporal'),
    ({'deband': True, 'debander': 'Deband · detail-preserving'}, 'yuv420p', 'deband'),
    ({'dither': 'Error diffusion'}, 'yuv420p', 'dither10'),
    ({'rescale': True, 'chroma': 'bilinear'}, 'yuv420p', 'double'),
    ({'rescale': True, 'chroma': 'bilinear'}, 'yuv420p', 'downscale'),
], ids=['full chroma', 'other scaler', 'Temporal off', 'Deband without a saving', 'other depth',
        'Double at native size', 'Downscale at native size'])
def test_fit_skips_a_step_that_cannot_change_the_picture(player, choices, pixel, step):
    single_stage(player)
    player.video_params['pixelformat'] = pixel
    player._video_format_changed(force=True)
    only_ladder_steps(player, step)
    player.set_picture(choices)
    read(player, passes(rest=22))
    assert not player._cost_timer.isActive() and player.tier_cost is None


def test_compare_suspends_readings_after_fit_takes_a_step(player):
    single_stage(player, sharpen=True, sharpener='Medium')
    slow = passes(rest=15)
    slow['fresh'].append({'desc': 'luxacris sharpen (medium)', 'avg': 3e6})
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('sharpen',)
    player.compare.setChecked(True)
    player.apply_picture()
    assert not player._cost_timer.isActive() and not player._tier_tracked()


def test_chroma_runs_in_place_of_the_scaler_bilinear_would_replace(player):
    single_stage(player, rescale=True)
    only_ladder_steps(player, 'bilinear')
    assert 'chroma' in player.active_shaders and not player._tier_step_runs('bilinear')
    read(player, passes(best=3, rest=15))
    read(player, passes(best=3, rest=15))
    assert player.tier_drops and not player.tier_steps


def test_fit_reads_dither_at_its_running_depth_when_the_display_depth_is_unknown(player):
    single_stage(player)
    player.output_depth = None
    player.set_picture({'dither': 'Error diffusion'})
    only_ladder_steps(player, 'dither')
    slow = passes(rest=15)
    slow['fresh'].append({'desc': 'luxacris dither (error diffusion, 8-bit)', 'avg': 3e6})
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('dither',) and player.dither_stepped


@pytest.mark.parametrize('allow_ten', [False, True])
def test_the_display_depth_change_needs_its_own_dither_readings(player, monkeypatch, allow_ten):
    from luxacris import display_probe
    single_stage(player, dither='Error diffusion')
    only_ladder_steps(player, 'dither')
    player.presets.command({'op': 'step', 'id': 'dither10', 'on': allow_ten})
    display = [8]
    monkeypatch.setattr(display_probe, 'display_info', lambda *args: display_probe.DisplayInfo(bits_per_color=display[0]))
    player.swapchain_format = 'rgb10a2'
    player.display.probe()
    slow = passes(rest=15)
    slow['fresh'].append({'desc': 'luxacris dither (error diffusion, 8-bit)', 'avg': 3e6})
    read(player, slow)
    read(player, slow)
    assert player.output_depth == 8 and player.dither_stepped
    display[0] = 10
    player.display.probe()
    assert player.output_depth == 10 and player.dither_method == 'ed' and not player.dither_stepped
    assert qt.STEP_NAMES['dither'] not in player.gpu_fit_line()
    assert not any(line.startswith('Fit to this GPU:') for line in player.processing_lines())
    slow['fresh'][-1]['desc'] = 'luxacris dither (error diffusion, 10-bit)'
    read(player, slow)
    assert not player.dither_stepped
    read(player, slow)
    assert player.dither_stepped == allow_ten and player.tier_drops == (not allow_ten)
    assert player._tier_in_effect() == (('dither10',) if allow_ten else ())



@pytest.mark.parametrize('bits, other', [(8, 10), (10, 8)])
def test_a_dither_step_stays_with_its_output_depth(player, monkeypatch, bits, other):
    single_stage(player, dither='Error diffusion')
    monkeypatch.setattr(player, 'display_bits', lambda: 10)
    formats = {8: 'rgba8', 10: 'rgb10a2'}
    only_ladder_steps(player, 'dither', 'dither10')
    player._swapchain(formats[bits])
    slow = passes(rest=15)
    slow['fresh'].append({'desc': f'luxacris dither {bits}-bit', 'avg': 3e6})
    read(player, slow)
    read(player, slow)
    taken = player.tier_steps
    assert taken and player.dither_stepped
    read(player, passes(rest=24))
    player._swapchain(formats[other])
    assert player.dither_method == 'ed' and player._tier_in_effect() == ()
    assert player._tier_misses == 0 and player.tier_cost is None
    # No step changes this depth. It can store a fitting reading, then start a fresh pair.
    read(player, passes(rest=12))
    other_key = player._tier_key
    assert qt.cache().get(other_key).frame == 12
    slow['fresh'][-1]['desc'] = f'luxacris dither {other}-bit'
    read(player, slow)
    assert player.tier_steps == taken and player._tier_misses == 1 and '18.0 of' in player.gpu_fit_line()
    player._swapchain(formats[bits])
    assert player._tier_in_effect() == taken and player._tier_misses == 0
    assert player.tier_cost is None and '18.0 of' not in player.gpu_fit_line()
    # Return to an output with a decisive cached reading. It can step before its first new frame.
    other_step = 'dither10' if other == 10 else 'dither'
    assert qt.cache().put(other_key, qt.Costs(22, **{other_step: 7}))
    player._swapchain(formats[other])
    assert player.tier_cached and player._tier_in_effect() == (other_step,)
    # The cached decision added only the other depth. This depth still uses its live choice.
    player._swapchain(formats[bits])
    assert player._tier_in_effect() == taken and 'measured before on this GPU' not in player.gpu_fit_line()


@pytest.mark.parametrize('first, second', [(8, 10), (10, 8)])
@pytest.mark.parametrize('with_chroma', [False, True], ids=['Dither', 'Dither and Chroma'])
def test_giving_back_the_other_depth_keeps_the_cached_dither_choice(player, monkeypatch, first, second, with_chroma):
    single_stage(player, rescale=True, chroma='chroma', dither='Error diffusion')
    monkeypatch.setattr(player, 'display_bits', lambda: 10)
    only_ladder_steps(player, 'dither', 'dither10', 'chroma')
    formats = {8: 'rgba8', 10: 'rgb10a2'}
    steps = {8: 'dither', 10: 'dither10'}
    player._swapchain(formats[first])
    slow = passes(rest=15)
    slow['fresh'].append({'desc': f'luxacris dither {first}-bit', 'avg': 3e6})
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == (steps[first],) and not player.tier_cached

    player._swapchain(formats[second])
    costs = {steps[second]: 7, 'chroma': 20 if with_chroma else 0}
    frame = (30 if second == 10 else 26) if with_chroma else 22
    assert qt.cache().put(player._tier_key, qt.Costs(frame, **costs))
    player._swapchain(formats[first])
    player._swapchain(formats[second])
    added = {steps[second], 'chroma'} if with_chroma else {steps[second]}
    assert set(player._tier_in_effect()) == added and player.tier_cached
    picture = player._tier_applied
    player.presets.command({'op': 'step', 'id': steps[first], 'on': False})
    assert player._tier_applied == picture and set(player.tier_steps) == added
    assert 'measured before on this GPU' in player.gpu_fit_line()
    player._swapchain(formats[first])
    assert player.tier_cached is with_chroma


@pytest.mark.parametrize('both_inherited', [False, True], ids=['own depth given back', 'both depths inherited'])
def test_giving_back_a_depth_drops_the_chroma_label_unless_the_choice_added_the_other_depth(player, both_inherited):
    play(player, fps=60)
    player.set_picture({'chroma': 'chroma', 'dither': 'Error diffusion'})
    only_ladder_steps(player, 'chroma', 'dither', 'dither10')
    player._swapchain('rgba8')
    player._tier_take(('dither',), 16, 22, cached=False)
    player.apply_picture()
    player._swapchain('rgb10a2')
    if both_inherited:
        player._tier_take(('dither10',), 16, 22, cached=False)
        player.apply_picture()
    player._tier_take(('chroma',) if both_inherited else ('chroma', 'dither10'), 16, 22, cached=True)
    player.apply_picture()
    assert player.tier_cached
    lost = 'dither' if both_inherited else 'dither10'
    player.presets.command({'op': 'step', 'id': lost, 'on': False})
    assert 'chroma' in player._tier_in_effect() and not player.tier_cached


def test_the_fit_line_waits_for_the_rate_with_a_dither_step_at_another_depth(player, monkeypatch):
    single_stage(player, dither='Error diffusion')
    only_ladder_steps(player, 'dither')
    monkeypatch.setattr(player, 'display_bits', lambda: 10)
    player._swapchain('rgba8')
    slow = passes(rest=15)
    slow['fresh'].append({'desc': 'luxacris dither 8-bit', 'avg': 3e6})
    read(player, slow)
    read(player, slow)
    player.video_fps = None
    player._swapchain('rgb10a2')
    assert player.tier_steps == ('dither',) and not player._tier_in_effect()
    assert player.gpu_fit_line() == 'Not measured: the frame rate is not known yet'


def test_resizing_after_sharpen_off_starts_new_readings(player):
    single_stage(player, sharpen=True, sharpener='Medium')
    slow = passes(rest=15)
    slow['fresh'].append({'desc': 'luxacris sharpen (medium)', 'avg': 3e6})
    read(player, slow)
    read(player, slow)
    read(player, passes(rest=15))
    assert player.tier_steps == ('sharpen',) and '15.0 of' in player.gpu_fit_line()
    player.scale_state = Scaling((1920, 1080), (1280, 720))
    player._tier_rescaled()
    assert player.tier_cost is None and '15.0 of' not in player.gpu_fit_line()
    assert player.tier_steps == ('sharpen',) and player._tier_key is None
    player.set_picture({'sharpen': False})
    assert not player._tier_in_effect() and player._tier_key is not None
    player.set_picture({'sharpen': True})
    assert player._tier_in_effect() == ('sharpen',) and player._tier_key is None


@pytest.mark.parametrize('hold', ['lock', 'step off'])
@pytest.mark.parametrize('doubling', [False, True], ids=['native', 'doubled'])
def test_frames_drop_names_double_only_when_it_doubles(player, hold, doubling):
    play(player, fps=60, shown=(3840, 2160) if doubling else (1920, 1080))
    player.set_picture({'sharpen': True, 'sharpener': 'Medium'})
    if hold == 'lock':
        player.presets.command({'op': 'lock', 'stage': 'double', 'on': True})
    else:
        only_ladder_steps(player, 'sharpen')
    slow = passes(dbl=1 if doubling else 0, rest=22)
    slow['fresh'].append({'desc': 'luxacris sharpen (medium)', 'avg': 0.2e6})
    read(player, slow)
    read(player, slow)
    note = next(line for line in player.notes if 'Frames drop (' in line or 'Frames drop with' in line)
    if doubling:
        assert ('Double locked' if hold == 'lock' else 'off in the step-down ladder') in note
    else:
        assert 'no lighter step' in note and 'Double' not in note


@pytest.mark.parametrize('mode', ['ranked', 'cumulative', 'prune', 'least'])
@pytest.mark.parametrize('change', ['move', 'deband', 'lock', 'preset', 'remove'])
def test_restore_luma_only_follows_the_steps_the_plan_allows(player, mode, change):
    play(player, fps=60)
    player.set_picture({'rescaleDouble': 'double-stream', 'artifacts': True, 'chroma': 'bilinear'})
    if change in ('preset', 'lock'):
        only_ladder_steps(player, 'restore', 'deband')
    else:
        only_ladder_steps(player, 'restore')
    player.presets.command({'op': 'mode', 'mode': mode})
    if change == 'preset':
        # Two presets with different plans. Neither holds Restore.
        player.presets.command({'op': 'save'})
        player.presets.command({'op': 'new'})
        player.presets.command({'op': 'lock', 'stage': 'deband', 'on': True})
        player.presets.command({'op': 'save'})
    read(player, passes(dbl=4, rc=3, rest=12))
    read(player, passes(dbl=4, rc=3, rest=12))
    assert player.tier_steps == ('restore_chroma',)
    before = len(player.notes)
    commands = {'move': {'op': 'move', 'id': 'sharpen', 'by': -1},
                'deband': {'op': 'step', 'id': 'deband', 'on': True},
                'lock': {'op': 'lock', 'stage': 'deband', 'on': True},
                'preset': {'op': 'choose', 'id': 'defaults'},
                'remove': {'op': 'step', 'id': 'restore', 'on': False}}
    player.presets.command(commands[change])
    assert player.tier_steps == (() if change == 'remove' else ('restore_chroma',))
    assert any('no longer allows it' in note for note in player.notes[before:]) == (change == 'remove')



@pytest.mark.parametrize('mode', ['ranked', 'least', 'prune', 'cumulative'])
@pytest.mark.parametrize('step', ['max', 'stream', 'restore_chroma'])
def test_switching_off_a_standalone_step_undoes_it(player, mode, step):
    play(player, fps=60)
    player.presets.command({'op': 'mode', 'mode': mode})
    player._tier_take((step,), 1000 / 60, 18, cached=False)
    player.presets.command({'op': 'step', 'id': step, 'on': False})
    assert not player.tier_steps
    assert any(f'{qt.STEP_NAMES[step]} undone' in note for note in player.notes)



@pytest.mark.parametrize('parent_first', [False, True], ids=['luma only first', 'Restore off first'])
def test_restore_luma_only_remembers_the_entry_that_took_it(player, parent_first):
    play(player, fps=60)
    player.set_picture({'rescaleDouble': 'double-stream', 'artifacts': True, 'chroma': 'bilinear'})
    only_ladder_steps(player, 'restore', 'restore_chroma')
    player.presets.command({'op': 'mode', 'mode': 'cumulative'})
    if parent_first:
        player.presets.command({'op': 'move', 'id': 'restore', 'by': -1})
    slow = passes(dbl=4, rc=3, rest=12)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('restore_chroma',)
    player.presets.command({'op': 'step', 'id': 'restore_chroma', 'on': False})
    assert player.tier_steps == (('restore_chroma',) if parent_first else ())


@pytest.mark.parametrize('mode', ['ranked', 'least', 'prune', 'cumulative'])
@pytest.mark.parametrize('hold', ['lock Restore', 'turn off Stream'])
def test_holding_double_stream_restores_double_movie(player, hold, mode):
    play(player, fps=60)
    player.set_picture({'chroma': 'bilinear', 'artifacts': True})
    if mode != 'ranked':
        only_ladder_steps(player, 'stream', 'double')
    player.presets.command({'op': 'mode', 'mode': mode})
    # At least total loss, leave enough Restore work that only Stream makes this picture fit.
    slow = passes(dbl=6, ry=8, rc=0.3, rest=10) if mode == 'least' else passes(dbl=6, ry=0.6, rc=0.3, rest=11)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('stream',) and player.doubler_model == 'streamed'
    if hold == 'lock Restore':
        player.presets.command({'op': 'lock', 'stage': 'restore', 'on': True})
    else:
        player.presets.command({'op': 'step', 'id': 'stream', 'on': False})
    assert 'double' in player.presets.plan().allowed
    assert not player.tier_steps and player.doubler_model == 'clean'


@pytest.mark.parametrize('fps, step, times', [
    (24, 'restore_chroma', dict(dbl=6, ry=1, rc=2, rest=4)),
    (23.976, 'double', dict(dbl=12, ry=0.25, rc=0.25, rest=3)),
])
def test_the_step_keeps_the_motion_budget_that_prompted_it(player, monkeypatch, fps, step, times):
    motion_on(player, monkeypatch, fps=fps, hz=120)
    only_ladder_steps(player, step)
    reply = with_pictures(passes(**times), 2.2, 4.1, 0.2)
    read(player, reply)
    budget = player.frame_budget()
    read(player, reply)
    assert player.tier_steps == (step,) and player.frame_budget() == pytest.approx(budget)
    line = player.gpu_fit_line()
    assert f'of {budget:.1f} ms per new frame' in line and 'Motion 2.2 of 8.3 ms' in line


def test_the_step_keeps_the_budget_of_the_frame_rendered_ahead(player, monkeypatch):
    ahead_player(player, monkeypatch)
    only_ladder_steps(player, 'restore_chroma')
    player._tier_ahead = True
    shares = (0.125,) * 8
    budget = player.frame_budget((1.0, 1.2), shares)
    cost = qt.Costs(budget + 1, restore=4, restore_chroma=3, between=1.0, arrival=1.2, passes=shares)
    player._tier_reading(cost)
    player._tier_reading(cost)
    assert player.tier_steps == ('restore_chroma',)
    assert player.frame_budget() == pytest.approx(budget)
    assert f'of {budget:.1f} ms' in player.gpu_fit_line()


@pytest.mark.parametrize('doubled', [False, True], ids=['native', 'doubled'])
@pytest.mark.parametrize('source', ['live', 'whole cache', 'stepped cache'])
def test_keeping_denoise_explains_sharpen_off_in_the_log_and_banner(player, monkeypatch, source, doubled):
    play(player, fps=60, shown=(3840, 2160) if doubled else (1920, 1080))
    player.set_picture({'denoise': True, 'sharpen': True, 'sharpener': 'Medium'})
    banners = []
    monkeypatch.setattr(player.message_banner, 'show_message', lambda text, *args: banners.append(text))
    if source == 'stepped cache':
        # First read the chain with Restore luma only. A later play can decide from that entry too.
        slow = passes(ry=1, rc=4, rest=14)
        read(player, slow)
        read(player, slow)
        assert player.tier_steps == ('restore_chroma',)
    reply = passes(dbl=2 if doubled else 0, rest=9 if doubled else 11)
    reply['fresh'] += [{'desc': 'luxacris ' + stage, 'avg': 5e6} for stage in ('denoise 1', 'sharpen (medium)')]
    if source == 'live':
        read(player, reply)
        read(player, reply)
    else:
        key = player._tier_step_key if source == 'stepped cache' else player._tier_key
        assert key and qt.cache().put(key, qt.costs(reply))
        player._tier_judged = None
        player.apply_picture()
    assert 'sharpen' in player._tier_in_effect()
    assert player.tier_cached == (source != 'live')
    message = 'Noise reduction costs Sharpen on this GPU'
    assert any(message in note for note in player.notes) and any(message in banner for banner in banners)
    player.apply_picture()
    assert sum(message in note for note in player.notes) == 1
    assert sum(message in banner for banner in banners) == 1


def test_denoise_reports_the_format_after_a_video_track_change(player):
    single_stage(player, denoise=True)
    only_ladder_steps(player, 'denoise')
    slow = passes(rest=15)
    slow['fresh'].append({'desc': 'luxacris denoise 1', 'avg': 3e6})
    read(player, slow)
    read(player, slow)
    assert player._tier_in_effect() == ('denoise',)
    player._event({'event': 'property-change', 'name': 'video-params', 'data': {**HD, 'pixelformat': 'gbrp'}})
    assert player.tier_steps == ('denoise',) and not player._tier_in_effect()
    assert player.denoise_format.reason in player.denoise_status
    assert player._denoise_value() == f'Off · {player.denoise_format.reason}'


def test_static_dither_keeps_each_output_depths_reading(player):
    play(player, fps=60)
    player.set_picture({'dither': 'Blue noise · static'})
    keys = []
    for depth in (8, 10):
        player.output_depth = depth
        player.apply_picture()
        assert player.tier_cost is None
        keys.append(player._tier_key)
        read(player, passes(dbl=1, rest=depth))
    assert [qt.cache().get(key).frame for key in keys] == [9, 11]


def test_a_bilinear_step_waits_on_a_full_chroma_track(player):
    single_stage(player, rescale=True, chroma='spline36')
    only_ladder_steps(player, 'bilinear')
    slow = passes(rest=15)
    slow['fresh'].append({'desc': 'chroma upscaling (spline36)', 'avg': 3e6})
    read(player, slow)
    read(player, slow)
    assert player._tier_in_effect() == ('bilinear',)
    player._event({'event': 'property-change', 'name': 'video-params', 'data': {**HD, 'pixelformat': 'yuv444p'}})
    assert not player._tier_in_effect() and player._tier_key
    assert 'too slow' not in player._chroma_line()



def test_chroma_names_the_scaler_in_use_after_a_bilinear_step(player):
    single_stage(player, rescale=True, chroma='spline36')
    player._tier_take(('bilinear',), 1000 / 60, 18, cached=False)
    player.apply_picture()
    assert player._chroma_line().endswith('Spline36 too slow on this GPU')
    player.set_picture({'chroma': 'chroma'})
    assert 'chroma' in player.active_shaders
    assert player._chroma_scaler() == 'chroma' and 'too slow' not in player._chroma_line()


def test_temporal_shows_its_memory_requirement_after_a_fit_step(player, monkeypatch):
    single_stage(player, denoise=True, denoiseTemporal=True)
    player._tier_take(('denoise_temporal',), 1000 / 60, 18, cached=False)
    player.apply_picture()
    assert 'temporal too slow' in player._denoise_value()
    monkeypatch.setattr(player, '_denoise_memory_short', lambda: True)
    player.apply_picture()
    assert 'temporal needs more video memory' in player._denoise_value()
    assert 'temporal needs more video memory' in player.denoise_status


def test_unplugging_starts_a_new_reading_with_sharpen_off(player, monkeypatch):
    monkeypatch.setattr(qt, 'power_source', lambda: '')
    single_stage(player, sharpen=True, sharpener='Medium')
    slow = passes(rest=15)
    slow['fresh'].append({'desc': 'luxacris sharpen (medium)', 'avg': 3e6})
    read(player, slow)
    read(player, slow)
    read(player, passes(rest=15))
    assert player.tier_cost.frame == 15 and player._tier_key is None
    monkeypatch.setattr(qt, 'power_source', lambda: 'battery')
    player.power_message()
    assert player.tier_cost is None and player._tier_in_effect() == ('sharpen',)


def test_sharpen_off_counts_only_while_auto_would_sharpen(player):
    play(player, fps=60, shown=(3456, 1944))
    player.source = 'film.mkv'
    player.set_picture({'rescaleDoubleFrom': 1.8, 'sharpener': 'Auto', 'sharpen': True, 'artifacts': False})
    assert player.sharpen_strength == 'low'
    slow = passes(rest=15)
    slow['fresh'].append({'desc': 'luxacris sharpen (low)', 'avg': 3e6})
    read(player, slow)
    read(player, slow)
    assert player._tier_in_effect() == ('sharpen',)
    player.scale_state = UP2
    player.apply_picture()
    assert 'enlarged by Double' in player.sharpen_status
    assert not player._tier_in_effect() and player._tier_key


def test_only_small_vulkan_sources_budget_a_saving_with_mpvs_deband():
    size = 1920 * 1080
    assert qt.BUILTIN_DEBAND_SHARE == {'Mild': 0.96, 'Balanced': 0.96, 'Strong': 1.00}
    for strength in ('Mild', 'Balanced', 'Strong', 'unknown'):
        ratio = qt.BUILTIN_DEBAND_SHARE.get(strength, 1)
        for api in ('vulkan', 'd3d11', 'opengl', None):
            for pixels in (0, 1280 * 720, size, size + 1, 3840 * 2160):
                expected = ratio if api == 'vulkan' and 0 < pixels <= size else 1
                builtin = qt.builtin_deband_estimate(.25, api, pixels, strength)
                assert builtin == pytest.approx(.25 * expected)
                cost = qt.Costs(12, deband=.25, builtin=builtin)
                assert qt.saving('deband', cost) == pytest.approx(.25 - builtin)
                assert qt.builtin_deband_estimate(0, api, pixels, strength) == 0


def test_fit_estimates_the_actual_builtin_strength_when_substituting_for_deband(player):
    single_stage(player, deband=True, debander='Deband · compressed video')
    player.gpu_context = 'winvk'
    for strength in ('Strong', 'Balanced', 'Mild'):
        player.set_picture({'debandStrength': strength})
        player.apply_picture()
        share = qt.BUILTIN_DEBAND_SHARE[strength]
        assert player._with_estimates(qt.Costs(9, deband=2, builtin=.01)).builtin == pytest.approx(2 * share)
        assert player._tier_step_runs('deband') == (share < 1)


@pytest.mark.parametrize('preset', ['Deband · detail-preserving', 'Deband · compressed video'])
def test_deband_estimates_follow_the_source_and_release_the_step_on_a_larger_track(player, preset):
    single_stage(player, deband=True, debander=preset)
    player.gpu_context = 'winvk'
    player.scale_state = UP2
    player.apply_picture()
    cost = qt.Costs(17, deband=3, builtin=.01)
    assert player._tier_step_runs('deband')
    assert player._with_estimates(cost).builtin == pytest.approx(3 * qt.BUILTIN_DEBAND_SHARE['Balanced'])
    player._tier_take(('deband',), 1000 / 60, 17, cached=True)
    player.apply_picture()
    assert player.deband_active == 'builtin' and player._tier_in_effect() == ('deband',)
    # The window is now smaller than the source. Account for the new decoded size
    # even when Fit holds the step from the previous track.
    player.scale_state = Scaling((3840, 2160), (1920, 1080))
    player.video_params = dict(HD, w=3840, h=2160, dw=3840, dh=2160, pixelformat='yuv420p10')
    player._video_format_changed(force=True)
    assert not player._tier_in_effect() and 'pmp' in player.active_shaders and not player._tier_step_runs('deband')
    for whole in (True, False):
        assert player._with_estimates(cost, whole=whole).builtin == cost.deband
    assert 'too slow' not in player.deband_status
    player.set_picture({'debander': 'mpv built-in'})
    assert player.deband_active == 'builtin' and not player._tier_in_effect()


def test_vulkan_does_not_time_a_4k_deband_as_a_possible_last_step(player):
    single_stage(player, deband=True, debander='Deband · compressed video')
    player.gpu_context = 'winvk'
    player.video_params = dict(HD, w=3840, h=2160, dw=3840, dh=2160)
    player._video_format_changed(force=True)
    assert 'pmp' in player.active_shaders
    read(player, passes(rest=18))
    assert player.tier_cost is None and not player._cost_timer.isActive()


def test_fit_does_not_count_the_old_forty_percent_when_mpvs_deband_cannot_close_the_gap(player):
    single_stage(player, deband=True, debander='Deband · detail-preserving', debandStrength='Balanced')
    player.gpu_context = 'winvk'
    player.apply_picture()
    # With a 16.67 ms budget and 3 ms of Deband, the old saving would have sufficed.
    slow = passes(rest=14.5)
    slow['fresh'].append({'desc': 'PMP 1', 'avg': 3e6})
    read(player, slow)
    read(player, slow)
    assert player.tier_cost.frame == pytest.approx(17.5)
    assert player.tier_drops and not player.tier_steps and 'pmp' in player.active_shaders


def test_held_deband_step_requires_the_running_renderer_to_save_time(player):
    single_stage(player, deband=True, debander='Deband · compressed video')
    player.gpu_context = 'winvk'
    player.apply_picture()
    player._tier_take(('deband',), 1000 / 60, 17, cached=False)
    player.apply_picture()
    assert player.deband_active == 'builtin' and player._tier_in_effect() == ('deband',)
    player.gpu_context = 'd3d11'
    player.apply_picture()
    assert not player._tier_in_effect() and 'pmp' in player.active_shaders
    assert not player._tier_step_runs('deband')


def test_deband_waits_for_an_auto_choice_after_its_step(player):
    from luxacris import pmp_deband
    single_stage(player, deband=True, debander='Deband · detail-preserving')
    player.gpu_context = 'winvk'
    player._tier_take(('deband',), 1000 / 60, 18, cached=False)
    player.apply_picture()
    assert player._tier_in_effect() == ('deband',)
    player.deband_choice = pmp_deband.Choice(None, 'high quality source')
    player.set_picture({'debander': 'Auto'})
    assert not player._tier_in_effect() and player._tier_key


def test_turning_off_noise_reduction_releases_its_fit_step(player):
    single_stage(player, denoise=True)
    player._tier_take(('denoise',), 1000 / 60, 18, cached=False)
    player.apply_picture()
    assert player._tier_in_effect() == ('denoise',)
    player.set_picture({'denoise': False})
    assert not player._tier_in_effect() and player._tier_key


@needs_double
def test_auto_steps_down_in_order_and_says_each_step(player):
    without_stream(player)
    play(player)
    assert {'double', 'rca'} <= player.active_shaders and '-22-' in restore_shader(player)
    assert player.picture_values()['gpuFit'] == 'Auto · measuring…'
    # Double 2.0, Restore luma 1.0, chroma 1.0, the rest 6.5 ms at 120 fps (8.3 ms): Restore luma only
    # leaves 9.5 ms, Restore off 8.5, Upscale in Double's place 8.7; with Restore luma only 7.7 ms fits
    slow = passes(dbl=2.0, ry=1.0, rc=1.0, rest=6.5)
    read(player, slow)
    assert player.tier_steps == () and 'double' in player.active_shaders        # one reading decides nothing
    read(player, slow)
    assert player.tier_steps == ('restore_chroma', 'double') and not player.tier_cached
    assert 'double' not in player.active_shaders and 'upscale' in player.active_shaders
    assert '-21-' in restore_shader(player)          # the luma net alone: a 4:2:2 shader's passes
    values = player.picture_values()
    assert values['rescale'] == 'On · Upscale (Double too slow on this GPU)'
    assert values['artifacts'] == 'Restore · compressed · luma only'
    assert values['gpuFit'] == 'Auto · 2 steps down'
    assert player.artifact_status.startswith('Restore compressed video · luma only for this GPU · ')
    assert player.artifact_status.endswith('1920×1080 8-bit 4:2:0 SDR')
    line = 'Restore luma only · Upscale in place of Double · 10.5 of 8.3 ms per frame at 120 fps'
    assert player.gpu_fit_line() == line
    assert f'Fit to this GPU: {line}' in player.processing_lines()
    assert any(n.startswith('Player: Fit to this GPU: Restore luma only, Upscale in place of Double (measured: '
                            'whole frame 10.5 of 8.3 ms') for n in player.notes)
    from luxacris.player_ui import picture_rows
    page = picture_rows(player, 'gpufit')
    assert [r['title'] for r in page if r['kind'] == 'choice'] == ['Auto', 'Keep my choices']
    assert page[-1] == {'kind': 'section', 'text': line}
    post = {r.get('title'): r for r in picture_rows(player, 'post')}
    assert post['Fit to this GPU']['value'] == 'Auto · 2 steps down' and post['Fit to this GPU']['page'] == 'gpufit'
    # the stepped chain still does not fit (Upscale cost more than estimated): Restore off is next
    read(player, passes(ry=1.0, rest=8.0))
    read(player, passes(ry=1.0, rest=8.0))
    assert player.tier_steps == ('restore_chroma', 'restore', 'double')
    assert 'rca' not in player.active_shaders and restore_shader(player) is None
    assert player.artifact_status == 'Artifact removal off · Restore too slow on this GPU'
    assert player.picture_values()['artifacts'] == 'Off · too slow on this GPU'
    # the next file starts again from the user's choices (and the cache)
    player._event({'event': 'start-file'})
    assert player.tier_steps == () and not player.tier_drops


def test_a_reading_takes_only_frames_since_the_last_counted_one(player, monkeypatch):
    """_tier_newest: half the frames since the chain changed, and none from before `counted`."""
    from luxacris.app import PlayerWindow
    newest = PlayerWindow.TIER_NEWEST.__get__(player)
    monkeypatch.setattr(qt, 'budget', lambda *a, **k: 40.0)
    player._tier_since = 100.0
    settle = player.PASSES_SETTLE_S
    assert newest(100.0 + settle + 4.02) == 50                     # 4 s of 25 fps, half
    assert newest(100.0 + settle + 4.02, counted=100.0 + settle + 2.0) == 25   # only the 2 s since the last
    assert newest(100.0 + settle + 60.0) == qt.SAMPLES


@needs_double
def test_frames_that_drop_whatever_is_given_up_keep_every_choice(player):
    play(player)
    hopeless = passes(dbl=2.0, ry=1.0, rc=1.0, rest=9.0)        # 9.2 ms even with every step: none taken
    for _ in range(4):
        read(player, hopeless)
    assert player.tier_steps == () and player.tier_drops and 'double' in player.active_shaders
    assert player.picture_values()['rescale'] == 'On · Double (frames drop)'
    assert player.picture_values()['gpuFit'] == 'Auto · frames drop'
    assert player.gpu_fit_line().startswith('Frames drop · 13.0 of 8.3 ms per frame at 120 fps · no lighter step')
    read(player, passes(dbl=2.0, ry=1.0, rc=1.0, rest=1.0))      # it fits again: said after two readings
    assert player.tier_drops
    read(player, passes(dbl=2.0, ry=1.0, rc=1.0, rest=1.0))
    assert not player.tier_drops and player.picture_values()['gpuFit'] == 'Auto'


@needs_double
def test_a_measured_chain_is_cached_and_decides_before_the_first_frame(player):
    without_stream(player)
    play(player)
    key = player._tier_key
    assert key is not None and qt.cache().get(key) is None
    slow = passes(dbl=7.0, ry=0.25, rc=0.25, rest=2.6)        # Restore off would leave 9.85 ms: Double goes
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('double',)
    assert qt.cache().get(key)._replace(passes=None) == pytest.approx(qt.Costs(10.1, 7.0, 0.5, 0.25, passes=None))
    # a later file of the same chain: the costs measured before decide at once, before any reading
    player._event({'event': 'start-file'})
    play(player)
    assert player._tier_key == key and player.tier_steps == ('double',) and player.tier_cached
    assert 'double' not in player.active_shaders
    assert player.gpu_fit_line().startswith('Upscale in place of Double (measured before on this GPU)')
    assert any('measured before on this GPU: whole frame 10.1 ms' in n for n in player.notes)
    # at 24 fps the same costs fit: nothing is given up
    player._event({'event': 'start-file'})
    play(player, fps=24.0)
    assert player.tier_steps == () and 'double' in player.active_shaders
    # another output size is another chain: measured afresh
    player._event({'event': 'start-file'})
    play(player, shown=(2560, 1440))
    assert player._tier_key != key and player.tier_steps == ()


@needs_double
def test_a_resize_is_another_chain_without_a_new_picture(player):
    play(player)
    key = player._tier_key
    for _ in range(2):
        read(player, passes(dbl=7.0, rest=3.5))
    assert player.tier_steps == ('double',) and qt.cache().get(key) is not None
    player._event({'event': 'start-file'})
    play(player, shown=(1920, 1080))            # 1:1: no Double, another chain
    assert player._tier_key != key and player.tier_steps == ()
    # the window grows to 4K: mpv's osd-dimensions alone say so (no picture is set by the player)
    player.osd_dimensions = {'w': 3840, 'h': 2160, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
    player._scaling_changed()
    assert player.scale_state.shown == (3840, 2160)
    assert player._tier_key == key and player.tier_steps == ('double',) and player.tier_cached


def ten_bit_error_diffusion(window):
    """A 10-bit output whose 32-bit output stages were checked: Auto runs Dither's error diffusion at 10 bits."""
    window._event({'event': 'property-change', 'name': 'video-target-params/pixelformat', 'data': 'rgb10a2'})
    for _ in range(5):
        if window._stages_state != 'armed':
            break
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': (window.position or 0) + 0.042})
    window._stages_settled(window._stages_token)
    assert window.dither_method == 'ed' and window.output_depth == 10, (window.dither_status, window._stages_state)


def read_over_budget_dither10(player):
    ed10 = [{'desc': 'luxacris dither calibration', 'avg': 0.002e6},
            {'desc': 'luxacris dither (error diffusion, 10-bit)', 'avg': 1.5e6}]
    slow = passes(dbl=3.0, ry=0.6, rc=0.4, best=1.5, rest=36.5)
    slow['fresh'] += ed10                                           # the audio clock: 43.5 ms at 24 fps
    read(player, slow)
    read(player, slow)


@needs_double
def test_the_10_bit_error_diffusions_step_keeps_the_chains_key(player, monkeypatch):
    """Fit's first step changes mpv's dither options and drops Dither's shader; the chain's key is of the chain
    without the steps, so it stays, and so do the readings (as for the other shipped steps)."""
    monkeypatch.setattr(type(player), '_output_float32_carried', lambda self: True)    # the build has the stages
    play(player, fps=24.0)
    ten_bit_error_diffusion(player)
    key = player._tier_key
    assert key is not None and 'dither' in player.active_shaders
    assert 'output_fbos_float32=yes' in player.props['libplacebo-opts'].split(',')
    read_over_budget_dither10(player)
    assert player.tier_steps == ('dither10',) and player._tier_key == key
    assert 'output_fbos_float32=no' in player.props['libplacebo-opts'].split(',')
    assert player.dither_method == 'temporal' and 'dither' not in player.active_shaders
    assert player._tier_parts == player._tier_cache_parts(player.props['glsl-shaders'], player.props)


@needs_double
@pytest.mark.parametrize('precision_in_key', [False, True], ids=['old-entry', 'matching-entry'])
def test_the_dither_step_uses_only_costs_for_its_output_precision(player, monkeypatch, precision_in_key):
    monkeypatch.setattr(type(player), '_output_float32_carried', lambda self: True)
    play(player, fps=24.0)
    without_stream(player)
    ten_bit_error_diffusion(player)

    # Stepping Dither alone leaves these shaders running. Both entries hold the same confirmed cost.
    chain = player.props['glsl-shaders']
    running = [f'{stage}:{Path(path).name}' for stage in ('double', 'restore', 'chroma', 'downscale', 'sharpen')
               for path in chain.paths_of(stage)]
    parts = player._tier_parts
    if precision_in_key:
        parts = {**parts, 'stepped_precision': 'no'}
    key = qt.stepped_key(parts, ('dither10',), running)
    budget = 1000 / 24
    prior = qt.costs(passes(dbl=3.0, ry=0.6, rc=0.4, best=1.5, rest=budget + 0.05 - 5.5))
    cache = qt.cache()
    for play_id in ('first', 'second'):
        cache.put(key, prior, steps=('dither10',), over=True, play=play_id)
    assert cache.confirmed(key)

    read_over_budget_dither10(player)
    if precision_in_key:
        assert player.tier_steps == ('chroma', 'dither10') and player.tier_cached
    else:
        assert player.tier_steps == ('dither10',)
        current = passes(dbl=3.0, ry=0.6, rc=0.4, best=1.5, rest=budget - 0.02 - 5.5)
        read(player, current)
        read(player, current)
        assert cache.get(player._tier_step_key).frame == pytest.approx(budget - 0.02)
        assert player.tier_steps == ('dither10',)


def test_the_output_stages_renders_a_new_frame_pays(player, monkeypatch):
    """Under display sync mpv renders the output stages at every refresh: the refreshes per new frame (at the
    playback speed); 1 where the lead is the budget (only the new frame's refresh counts against it), and where each
    frame is shown at one refresh (at the display's rate within mpv's resampling, or faster: once, from the cache
    with the frame ahead, whole without it, `direct`); none with the audio clock, also where mpv says it does not
    sync though asked to. Where frames are shown at one refresh and at two after mpv's resampling, without the
    frame ahead, the ones shown once are rendered whole (_output_direct)."""
    player.video_fps, player.display_fps = 24.0, 60.0
    assert player._output_renders() is None                         # the audio clock
    monkeypatch.setattr(type(player), 'video_sync_choice', lambda self: 'display-resample')
    monkeypatch.setattr(player, 'display_sync_said_off', lambda: True)
    assert player._output_renders() is None and not player._output_direct()    # bitstreamed: the audio clock
    monkeypatch.setattr(player, 'display_sync_said_off', lambda: False)
    assert player._output_renders() == 1.0 and not player._output_direct()     # the lead, 33.3 ms, under 41.7
    player.video_fps = 40.0
    assert player._output_renders() == pytest.approx(1.5)           # the frame's 25 ms under the lead
    assert player._output_direct()
    player._tier_ahead = True                                       # the next frame rendered ahead: none whole
    assert player._output_renders() == pytest.approx(1.5) and not player._output_direct()
    player._tier_ahead = False
    player.video_fps = 24.0
    player.speed.setValue(2.0)
    assert player._output_renders() == pytest.approx(1.25)
    player.speed.setValue(2.45)                                     # 58.8 frames a second: shown once or twice
    assert player._output_renders() == pytest.approx(60 / 58.8) and player._output_direct()
    player.speed.setValue(2.48)                                     # 59.52: within mpv's 1 %, each shown once
    assert player._output_renders() == 1.0 and player._output_direct()
    player.speed.setValue(4.0)
    assert player._output_renders() == 1.0 and player._output_direct()          # faster than the display
    player._tier_ahead = True                                       # rendered ahead: each from the cache once
    assert player._output_renders() == 1.0 and player._output_direct()
    player._tier_ahead = False
    player.speed.setValue(1.0)
    player.video_fps, player.display_fps = 60.0, 120.0              # two refreshes each: the lead does not bind
    assert player._output_renders() == pytest.approx(2.0) and not player._output_direct()
    player.display_fps = 119.88                                     # 1.998: mpv resamples to two each
    assert player._output_renders() == pytest.approx(1.998) and not player._output_direct()
    player.video_fps, player.display_fps = 59.5, 120.0              # resampled to 60: two each, within the lead
    assert player._output_renders() == pytest.approx(120 / 59.5) and not player._output_direct()
    player.video_fps = 59.0                                         # 1.7 % off: not resampled, over the lead
    assert player._output_renders() == 1.0
    player.video_fps, player.display_fps = 29.8, 60.0               # resampled to 30: two each
    assert player._output_renders() == pytest.approx(60 / 29.8)
    player.video_fps, player.display_fps = 61.0, 120.0              # 1.967: some shown once
    assert player._output_direct()
    player.video_fps = 60.603                                       # 1.9801: mpv's factor 0.990, two each
    assert player._output_renders() == pytest.approx(120 / 60.603) and not player._output_direct()
    player.video_fps, player.display_fps = 40.0, 60.0
    assert player._output_renders() == pytest.approx(1.5)
    monkeypatch.setattr(player, '_motion_asked', lambda: True)
    assert player._output_renders() is None                         # Motion's rule: its refreshes' pictures


def test_the_redraw_list_counts_only_while_mpv_renews_it(player, monkeypatch):
    """mpv renews vo-passes' redraw list only at a render of the output stages from the frame mixer's cache, and
    keeps it as it was otherwise (a removed or renamed hook's passes too): the output stages' renders are charged
    only while it changes from reply to reply; a list the same two refreshes or more after it was first seen is
    not charged, one seen again sooner keeps what was said, and the first reply is no reading; the cache is asked
    for the renders charged once it is renewed, from the first reply on (_tier_renders). 40 fps on 60 Hz without
    the frame ahead: a pass the fresh list does not name counts every render, 1.5."""
    t0 = time.monotonic()                                           # after the fixture's own load
    player.video_fps, player.display_fps = 40.0, 60.0
    monkeypatch.setattr(type(player), 'video_sync_choice', lambda self: 'display-resample')

    def reply(ms):
        return {'fresh': [{'desc': 'main', 'avg': 5e6, 'samples': [5e6] * 40}],
                'redraw': [{'desc': 'my output shader', 'avg': ms * 1e6, 'samples': [ms * 1e6] * 40}]}
    player._redraw_read(reply(0.2), t0 + 10.0)
    assert player._redraw_live is None and player._output_renders_per_frame() is None  # no reply before it
    assert player._redraw_unknown() and player._tier_costs(reply(0.2), t0 + 10.0, 40) is None
    assert player._tier_renders() == pytest.approx(1.5)
    player._redraw_read(reply(0.21), t0 + 11.0)
    assert player._redraw_live and player._output_renders_per_frame() == pytest.approx(1.5)
    assert player._tier_costs(reply(0.21), t0 + 11.0, 40).frame == pytest.approx(5.0 + 1.5 * 0.21)
    assert player._tier_renders() == pytest.approx(1.5)
    player._redraw_read(reply(0.21), t0 + 11.02)                         # the same within two refreshes (33 ms)
    assert player._redraw_live
    player._redraw_read(reply(0.21), t0 + 11.04)                         # the same two refreshes after: not renewed
    known = player._tier_costs(reply(0.21), t0 + 11.04, 40)
    assert player._redraw_live is False and known.frame == pytest.approx(5.0) and known.renders == 1.0
    assert not player._tier_charged_now(known)                     # one render where 1.5 are due
    player._redraw_read(reply(0.22), t0 + 12.0)
    assert player._redraw_live


def test_a_reading_where_mpv_renders_each_frame_whole_is_complete(player, monkeypatch):
    """At one refresh a frame without the frame ahead mpv renders each frame whole, its output stages in the new
    frame's render, and never renews the redraw list: once that is known (the same list two refreshes after it
    was first seen) a reading is complete at one render and stored; only the window's first reply, not known
    yet, is no reading."""
    t0 = time.monotonic()                                           # after the fixture's own load
    player.video_fps, player.display_fps = 119.0, 120.0
    monkeypatch.setattr(type(player), 'video_sync_choice', lambda self: 'display-resample')

    def reply():
        return {'fresh': [{'desc': 'main', 'avg': 5e6, 'samples': [5e6] * 40},
                          {'desc': 'my output shader', 'avg': 0.6e6, 'samples': [0.6e6] * 40}],
                'redraw': [{'desc': 'my output shader', 'avg': 0.5e6, 'samples': [0.5e6] * 40}]}
    player._redraw_read(reply(), t0 + 10.0)
    assert player._redraw_live is None and player._tier_costs(reply(), t0 + 10.0, 40) is None
    player._redraw_read(reply(), t0 + 11.0)
    whole = player._tier_costs(reply(), t0 + 11.0, 40)
    assert player._redraw_live is False and whole.frame == pytest.approx(5.6) and whole.renders == 1.0
    assert player._tier_charged_now(whole)


@pytest.mark.parametrize('read_paused', [False, True])
@pytest.mark.parametrize('change', ['rendering again', 'a new chain'])
def test_a_redraw_list_renewed_before_a_change_is_not_read_as_renewed_after_it(player, monkeypatch, change,
                                                                               read_paused):
    """mpv renews the redraw list at a pause's renders (a seek, the OSD) and keeps it afterwards, for the chain
    it rendered then: when frames render again and after a change of the chain the list is read afresh, so the
    one kept from before is not charged as renewed, neither by a reading before the next reply (the overlay's)
    nor at that reply (no reading), and once it stays the same
    two refreshes the new chain's reading is complete without it. 120 fps on 120 Hz without the frame ahead;
    the pause renewed the old shader's list (`read_paused`: a reply read it then), the reply after the change
    names the new shader in the fresh list."""
    t0 = time.monotonic()                                           # after the fixture's own load
    player.video_fps, player.display_fps = 120.0, 120.0
    monkeypatch.setattr(type(player), 'video_sync_choice', lambda self: 'display-resample')

    def reply(redraw, shader):
        return {'fresh': [{'desc': 'main', 'avg': 5e6, 'samples': [5e6] * 40},
                          {'desc': shader, 'avg': 0.6e6, 'samples': [0.6e6] * 40}],
                'redraw': redraw}
    before = [{'desc': 'old shader', 'avg': 0.4e6, 'samples': [0.4e6] * 40}]
    paused = [{'desc': 'old shader', 'avg': 0.5e6, 'samples': [0.5e6] * 40}]   # renewed at the pause's renders
    player._redraw_read(reply(before, 'old shader'), t0 + 10.0)
    player._redraw_read(reply(before, 'old shader'), t0 + 11.0)
    assert player._redraw_live is False                              # not renewed while playing
    if read_paused:
        player._redraw_read(reply(paused, 'old shader'), t0 + 12.0)
        assert player._redraw_live
    with monkeypatch.context() as m:
        m.setattr(time, 'monotonic', lambda: t0 + 15.0)
        if change == 'rendering again':
            player._tier_rendering_again()
        else:
            player._forget_passes()
    assert player._redraw_live is None and player._output_renders_per_frame() is None
    player._redraw_read(reply(paused, 'new shader'), t0 + 20.0)
    assert player._redraw_live is None and player._tier_costs(reply(paused, 'new shader'), t0 + 20.0, 40) is None
    player._redraw_read(reply(paused, 'new shader'), t0 + 21.0)
    after = player._tier_costs(reply(paused, 'new shader'), t0 + 21.0, 40)
    assert player._redraw_live is False and after.frame == pytest.approx(5.6) and after.renders == 1.0
    assert player._tier_charged_now(after)
    player._redraw_read(reply(before, 'old shader'), t0 + 22.0)          # a list that changes is renewed again
    assert player._redraw_live


@pytest.mark.parametrize('change', ['rendering again', 'a new chain'])
def test_a_reply_asked_before_the_redraw_list_was_forgotten_is_not_read(player, monkeypatch, change):
    """A vo-passes reply asked before frames render again or before a change of the chain, and delivered after
    it, holds the list from before (renewed at a pause's renders, kept since): it is not read, so the next reply,
    asked after the change, is the first seen and its list is not taken as renewed against the old one. 120 fps
    on 120 Hz without the frame ahead, where mpv renders each frame whole."""
    t0 = time.monotonic()                                           # after the fixture's own load
    player.video_fps, player.display_fps = 120.0, 120.0
    monkeypatch.setattr(type(player), 'video_sync_choice', lambda self: 'display-resample')

    def reply(old_ms):
        return {'fresh': [{'desc': 'main', 'avg': 5e6, 'samples': [5e6] * 40},
                          {'desc': 'new shader', 'avg': 0.6e6, 'samples': [0.6e6] * 40}],
                'redraw': [{'desc': 'old shader', 'avg': old_ms * 1e6, 'samples': [old_ms * 1e6] * 40}]}
    player._redraw_read(reply(0.4), t0 + 10.0)
    player._redraw_read(reply(0.4), t0 + 11.0)
    with monkeypatch.context() as m:
        m.setattr(time, 'monotonic', lambda: t0 + 15.0)
        if change == 'rendering again':
            player._tier_rendering_again()
        else:
            player._forget_passes()
    player._redraw_read(reply(0.4), t0 + 14.9)                           # asked before the change, read after it
    assert player._redraw_live is None and player._redraw_seen[0] is None
    player._redraw_read(reply(0.5), t0 + 16.0)                           # the list renewed at the pause, kept since
    assert player._redraw_live is None and player._tier_costs(reply(0.5), t0 + 16.0, 40) is None
    player._redraw_read(reply(0.5), t0 + 17.0)
    after = player._tier_costs(reply(0.5), t0 + 17.0, 40)
    assert player._redraw_live is False and after.frame == pytest.approx(5.6) and player._tier_charged_now(after)


@pytest.mark.parametrize('change', ['rendering again', 'a new chain'])
def test_no_reading_is_judged_while_the_redraw_list_is_not_known_where_renders_are_due(player, monkeypatch, change):
    """24 fps on 120 Hz under display sync (the lead: one render of the output stages a new frame), mpv renewing
    the redraw list at every refresh: the new frame 15.5 ms and the output stages 1.5 ms, 17.0 ms over the 16.7 ms
    lead. The first reply after frames render again or after a change of the chain, not known yet to be renewed,
    is no reading: the reading over the budget before it is not cleared by one of the new frame alone, and the
    next reply is charged again."""
    without_stream(player)
    play(player, fps=24.0)
    player.display_fps, player._sent_video_sync = 120.0, 'display-resample'
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    monkeypatch.setattr(player, 'display_sync_said_off', lambda: False)
    player.apply_picture()
    assert player.frame_budget() == pytest.approx(qt.sync_lead(120.0)) and player._output_renders() == 1.0

    def reply(n):                                                   # each reply's samples differ: renewed
        out = (1.5 + 0.001 * n) * 1e6
        return {'fresh': [{'desc': 'main', 'avg': 15.5e6, 'samples': [15.5e6] * 40}],
                'redraw': [{'desc': 'my output shader', 'avg': out, 'samples': [out] * 40}]}

    def step(n, at):
        player._tier_since = at - 2.0
        player._redraw_read(reply(n), at)
        cost = player._tier_costs(reply(n), at, 40)
        player._tier_reading(cost)
        return cost
    base = time.monotonic() + 100.0
    assert step(0, base) is None                                    # the window's first reply
    assert step(1, base + 3.0).frame == pytest.approx(17.001)
    misses = player._tier_misses
    assert misses >= 1
    with monkeypatch.context() as m:
        m.setattr(time, 'monotonic', lambda: base + 5.0)
        if change == 'rendering again':
            player._tier_rendering_again()
        else:
            player._forget_passes()
    assert step(2, base + 6.0) is None and player._tier_misses == misses
    assert step(3, base + 9.0).frame == pytest.approx(17.003)


def test_a_reading_while_the_output_renders_are_not_known_is_not_stored(player, monkeypatch):
    """Display sync asked and the display's rate not known (mpv keeps syncing on its measured interval where it
    lost the rate): the output stages' renders a new frame pays are not known, so a reading is of none of them
    (Costs.renders 0), never stored; where mpv says it does not sync, or the rate is known, it counts."""
    t0 = time.monotonic()                                           # after the fixture's own load
    player.video_fps, player.display_fps = 24.0, None
    monkeypatch.setattr(type(player), 'video_sync_choice', lambda self: 'display-resample')
    monkeypatch.setattr(player, 'display_sync_said_off', lambda: False)

    def reply(ms):
        return {'fresh': [{'desc': 'main', 'avg': 5e6, 'samples': [5e6] * 40}],
                'redraw': [{'desc': 'my output shader', 'avg': ms * 1e6, 'samples': [ms * 1e6] * 40}]}
    player._redraw_read(reply(0.2), t0 + 10.0)
    player._redraw_read(reply(0.3), t0 + 11.0)                          # renewed
    unknown = player._tier_costs(reply(0.3), t0 + 11.0, 40)
    assert player._redraw_live and unknown.renders == 0.0 and not player._tier_charged_now(unknown)
    assert player._tier_renders() == 0.0
    monkeypatch.setattr(player, 'display_sync_said_off', lambda: True)     # the audio clock: each frame whole
    audio = player._tier_costs(reply(0.3), t0 + 11.0, 40)
    assert audio.renders == 1.0 and player._tier_charged_now(audio)
    monkeypatch.setattr(player, 'display_sync_said_off', lambda: False)
    player.display_fps = 60.0                                       # known: under the lead, one render
    known = player._tier_costs(reply(0.3), t0 + 11.0, 40)
    assert known.renders == 1.0 and known.frame == pytest.approx(5.3) and player._tier_charged_now(known)


def test_no_cached_reading_is_read_while_the_output_renders_are_not_known(player, monkeypatch):
    """Display sync asked, 80 fps known and the display's rate not known (mpv keeps syncing on its measured
    interval where it lost the rate): the output stages' renders a new frame pays are not known, so no cached
    entry is the chain's cost, neither one charged one render nor one charged 1.5 (120 Hz); once the rate is
    known, the one charged its count is read."""
    player.video_fps, player.display_fps = 80.0, None
    monkeypatch.setattr(type(player), 'video_sync_choice', lambda self: 'display-resample')
    monkeypatch.setattr(player, 'display_sync_said_off', lambda: False)
    cache = qt.cache()
    cache.put('one', qt.Costs(19.0, renders=1.0))
    cache.put('due', qt.Costs(19.0, renders=1.5))
    assert player._output_renders_unknown() and player._tier_renders() == 0.0
    assert cache.get('one', renders=player._tier_renders()) is None
    assert cache.get('due', renders=player._tier_renders()) is None
    player.display_fps = 120.0
    assert cache.get('due', renders=player._tier_renders()).frame == 19.0


def test_a_display_rate_change_that_changes_the_output_renders_judges_again(player, monkeypatch):
    """80 fps from 120 to 144 Hz: the budget stays (12.5 ms), the output stages' renders a new frame pays go
    from 1.5 to 1.8: the rate key changes, so the cache is asked again at the new count."""
    player.video_fps, player.display_fps = 80.0, 120.0
    monkeypatch.setattr(type(player), 'video_sync_choice', lambda self: 'display-resample')
    key, budget = player._tier_rate_key(), player.frame_budget()
    assert player._output_renders() == pytest.approx(1.5)
    player.display_fps = 144.0
    assert player.frame_budget() == pytest.approx(budget) and player._output_renders() == pytest.approx(1.8)
    assert player._tier_rate_key() != key


def test_every_cached_reading_fit_reads_asks_for_the_output_renders_now():
    """Each read of a chain's measured costs from the cache (quality_tiers.Cache.get) in Fit to this GPU names the
    output stages' renders a new frame pays now (_tier_renders): an entry charged another count is not read; so
    does the calibration clip's (local_app), which ends once its chain is in the cache."""
    import ast
    from luxacris import local_app, player_fit
    for module, count in ((player_fit, 5), (local_app, 2)):
        tree = ast.parse(Path(module.__file__).read_text(encoding='utf-8'))
        gets = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'get' and ast.unparse(node.func.value) in ('quality_tiers.cache()', 'cache')]
        costs = [node for node in gets if not ast.unparse(node.args[0]).startswith('quality_tiers.late_key(')]
        assert len(costs) == count, [ast.unparse(n) for n in gets]
        assert all(any(k.arg == 'renders' and ast.unparse(k.value) == 'self._tier_renders()' for k in node.keywords)
                   for node in costs), [ast.unparse(n) for n in costs]


def test_a_cached_reading_is_read_only_at_the_output_renders_it_was_charged(tmp_path):
    """Cache.get's `renders`: an entry charged another count of the output stages' renders (Costs.renders) than
    now's, by more than RENDERS_SAME, is not the chain's cost now; one charged none counts one (the audio clock);
    at 0 (the count not known) none is read; version 1's entries lack the charge and are discarded."""
    cache = qt.Cache(tmp_path / 'fit.json', GPU)
    cache.put('k', qt.Costs(8.0, renders=2.0))
    assert cache.get('k', renders=2.0).frame == 8.0
    assert cache.get('k', renders=2.0 * 1.019).frame == 8.0         # within 2 %
    assert cache.get('k', renders=2.0 * 1.03) is None
    assert cache.get('k', renders=1.0) is None
    assert cache.get('k').frame == 8.0                              # not asked
    assert qt.Cache(tmp_path / 'fit.json', GPU).get('k', renders=2.0).renders == 2.0   # kept in the file
    cache.put('none', qt.Costs(8.0))
    assert cache.get('none', renders=1.0).frame == 8.0 and cache.get('none', renders=1.5) is None
    assert cache.get('k', renders=0.0) is None and cache.get('none', renders=0.0) is None
    old = tmp_path / 'v1.json'
    old.write_text(json.dumps({'version': 1, 'gpu': [list(GPU[0])], 'entries': {'k': qt.Costs(8.0)._asdict()}}),
                   encoding='utf-8')
    assert qt.Cache(old, GPU).get('k') is None


@needs_double
def test_the_info_overlays_gpu_time_and_the_rescale_rows_whole_frame_are_fits(player, monkeypatch):
    """Under display sync the output stages' renders a new frame pays count in Playback info's GPU time and in the
    Rescale row's whole frame as in Fit's reading, once mpv is seen to renew the redraw list. A reading charged
    another count than a new frame pays now (the first reply's) is not stored in the cache; one charged it is,
    with its count (40 fps on 60 Hz without the frame ahead: the shader only in the redraw list, 1.5)."""
    play(player, fps=40.0)
    player.display_fps = 60.0
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')

    def reply(ms):
        out = passes(dbl=3.0, rest=2.0)
        out['redraw'] = [{'desc': 'my output shader', 'avg': ms * 1e6, 'samples': [ms * 1e6] * 40}]
        return out
    read(player, reply(0.2))                                        # the first reply: not known to be renewed
    assert player.doubler_cost is None and player._tier_key is not None
    assert qt.cache().get(player._tier_key) is None                 # charged none of the 1.5: not stored
    read(player, reply(0.3))
    assert player._redraw_live and player.doubler_cost.frame == pytest.approx(5.0 + 1.5 * 0.3)
    stored = qt.cache().get(player._tier_key)
    assert stored.frame == pytest.approx(5.45) and stored.renders == pytest.approx(1.5)
    monkeypatch.setattr(player, '_tier_measurable', lambda: True)
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0.0: 40)
    assert player._info_gpu_ms(reply(0.3)) == pytest.approx(5.0 + 1.5 * 0.3)
    player._info_passes(reply(0.31))
    assert player.info_gpu_ms == pytest.approx(5.0 + 1.5 * 0.31)
    player._tier_outcomes.clear()
    player._tier_rendering_again()                                  # frames render again: not known yet
    player._info_passes(reply(0.5))
    assert player._redraw_live is None and player._tier_outcomes == {'with the repeated renders not known yet': 1}
    assert player.info_gpu_ms == pytest.approx(5.0 + 1.5 * 0.31)    # what they showed
    assert player.doubler_cost.frame == pytest.approx(5.0 + 1.5 * 0.31)


@needs_double
def test_spline36_takes_chromas_place_when_it_is_enough_and_says_so(player):
    """Chroma is the default: a small overrun gives up its gain first. Its file stays
    in the chain's key (the chain without the steps), and the cache keeps Chroma's part of the frame."""
    play(player)
    assert 'chroma' in player.active_shaders and player._tier_key is not None
    key = player._tier_key
    # 8.6 ms at 120 fps (8.3 ms): Spline36 in Chroma's place saves 0.39 ms (1.5 ms × 0.26) and fits
    slow = passes(dbl=3.0, ry=0.6, rc=0.4, best=1.5, rest=3.1)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('chroma',) and player._tier_key == key
    assert 'chroma' not in player.active_shaders and {'double', 'rca'} <= player.active_shaders
    assert player.chroma_off == 'too slow on this GPU' and player.props['cscale'] == 'spline36'
    assert player.picture_values()['chroma'] == 'Spline36 · Chroma off'
    assert player.picture_values()['gpuFit'] == 'Auto · 1 step down'
    assert player.gpu_fit_line() == 'Spline36 in place of Chroma · 8.6 of 8.3 ms per frame at 120 fps'
    assert 'Chroma upscaling: 4:2:0 → 4:4:4 · Spline36 · Chroma off: too slow on this GPU' in player.processing_lines()
    assert 'Player: Chroma off: too slow on this GPU; Spline36 scales the chroma' in player.notes
    assert any(n.startswith('Player: Fit to this GPU: Spline36 in place of Chroma (measured: ') for n in player.notes)
    assert qt.cache().get(key)._replace(passes=None) == pytest.approx(qt.Costs(8.6, 3.0, 1.0, 0.4, chroma=1.5, passes=None))
    # a larger overrun of the same chain, cached: decided before the first frame of the next file
    qt.cache().put(key, qt.Costs(10.5, 3.0, 1.0, 0.4, chroma=9.0))
    player._event({'event': 'start-file'})
    play(player)
    assert player._tier_key == key and player.tier_steps == ('chroma',) and player.tier_cached
    assert 'chroma' not in player.active_shaders
    assert player.gpu_fit_line().startswith('Spline36 in place of Chroma (measured before on this GPU)')
    # Keep my choices undoes it at once
    player.set_picture({'gpuFit': 'Keep my choices'})
    assert player.tier_steps == () and 'chroma' in player.active_shaders and player.chroma_off == ''


@needs_double
def test_a_new_driver_measures_afresh(player, monkeypatch):
    play(player)
    for _ in range(2):
        read(player, passes(dbl=7.0, rest=3.5))
    assert player.tier_steps == ('double',)
    monkeypatch.setattr(qt, '_IDENTITY', [((*qt._IDENTITY[0][0][:3], '9.9.9.9'),)])     # the same GPU
    monkeypatch.setattr(qt, '_CACHES', {})
    player._event({'event': 'start-file'})
    play(player)
    assert player.tier_steps == () and 'double' in player.active_shaders
    assert any('the GPU or its driver changed' in n for n in player.notes)


def test_on_a_laptops_battery_the_chain_is_another_one(player, monkeypatch):
    """A laptop's GPU may run slower on its battery: the power source is part of the chain's key where it is not
    mains power with the energy saver off (so a desktop's keys are as before), and a change of it re-keys the
    playing chain as a resize does, said once. The readings of each source decide for it; steps already taken
    stay for the file."""
    play(player)
    on_mains = player._tier_key
    assert 'power' not in player._tier_parts
    for _ in range(2):
        read(player, passes(dbl=7.0, rest=3.5))
    assert player.tier_steps == ('double',) and qt.cache().get(on_mains) is not None
    player.power_message()                          # a status change that is not another source: nothing
    assert player._tier_key == on_mains and not any(' now: ' in n for n in player.notes)
    monkeypatch.setattr(qt, 'power_source', lambda: 'battery')
    for _ in range(3):                              # Windows sends one every few percent of the battery
        player.power_message()
    on_battery = player._tier_key
    assert on_battery not in (None, on_mains) and player._tier_parts['power'] == 'battery'
    assert player.tier_steps == ('double',)         # taken for this file
    said = [n for n in player.notes if ' now: ' in n]
    assert said == ["Player: Fit to this GPU: on the battery now: this chain's costs for it are looked up or measured"]
    player._event({'event': 'start-file'})
    play(player)                                    # nothing measured on the battery yet: Double runs
    assert player._tier_key == on_battery and player.tier_steps == () and 'double' in player.active_shaders
    monkeypatch.setattr(qt, 'power_source', lambda: '')
    player._event({'event': 'start-file'})
    play(player)                                    # plugged in again: mains power's readings decide
    assert player._tier_key == on_mains and player.tier_steps == ('double',) and player.tier_cached


def test_a_power_change_with_no_chain_keyed_is_kept_for_the_next_key(player, monkeypatch):
    """Between files, during Compare, or with a step that keeps the chain out of the cache, a new source is kept
    at once and said by no note: repeated messages do nothing, and the next key has it."""
    play(player)
    player.loaded = False
    monkeypatch.setattr(qt, 'power_source', lambda: 'battery, energy saver')
    for _ in range(3):
        player.power_message()
    assert player._tier_power == 'battery, energy saver' and not any(' now: ' in n for n in player.notes)
    player.loaded = True
    player.apply_picture()
    assert player._tier_parts['power'] == 'battery, energy saver'


def test_a_power_status_change_reaches_the_player(player, monkeypatch):
    """Windows sends WM_POWERBROADCAST when the PC goes on or off its battery (and every few percent of it), at
    a resume from sleep, and for a power setting a window asked for (the energy saver's: quality_tiers.
    notify_saver, asked at the first key); the player's filter passes these on to power_message, no other."""
    import ctypes
    from ctypes import wintypes
    from PySide6.QtCore import QByteArray
    assert player._power_filter.changed == player._power_timer.start      # power_message after the message
    assert player._power_timer.interval() == 0 and player._power_timer.isSingleShot()
    calls = []
    monkeypatch.setattr(player._power_filter, 'changed', lambda: calls.append(1))
    msg = wintypes.MSG()
    msg.message = 0x0218
    kind = QByteArray(b'windows_generic_MSG')
    for event in (0x000A, 0x0012, 0x8013):          # status change, resume, a power setting
        msg.wParam = event
        assert player._power_filter.nativeEventFilter(kind, ctypes.addressof(msg)) == (False, 0)
    msg.wParam = 0x0004                             # PBT_APMSUSPEND: going to sleep, not a source change
    player._power_filter.nativeEventFilter(kind, ctypes.addressof(msg))
    assert calls == [1, 1, 1]
    assert qt.system_power() in ('', 'battery', 'energy saver', 'battery, energy saver')


def test_the_energy_savers_notification_is_asked_for_and_given_up(player, monkeypatch):
    """The energy saver's changes come by a notification the window asks for (RegisterPowerSettingNotification,
    GUID_POWER_SAVING_STATUS) at its first key; the handle is given up once, when the window closes."""
    handle = NOTIFY_SAVER(int(player.winId()))
    assert handle and qt.stop_notify(handle) and not qt.stop_notify(handle)
    assert NOTIFY_SAVER(0) is None
    asked, given = [], []
    monkeypatch.setattr(qt, 'notify_saver', lambda hwnd: asked.append(hwnd) or 1234)
    monkeypatch.setattr(qt, 'stop_notify', lambda h: given.append(h) or True)
    play(player)
    player.apply_picture()
    player.apply_picture()
    assert asked == [int(player.winId())]
    player.settings_menu.hide()
    player.close()
    assert given == [1234]
    player._power_notify_held.append(5678)      # one asked for after the close: given up when the window goes
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    player.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert given == [1234, 5678]


@needs_double
def test_keep_my_choices_never_steps_down_and_says_frames_drop(player):
    play(player)
    for _ in range(2):
        read(player, passes(dbl=7.0, rest=3.5))
    assert player.tier_steps == ('double',)
    player.set_picture({'gpuFit': 'Keep my choices'})            # the browser's key, as the menus send it
    assert player.tier_steps == () and 'double' in player.active_shaders      # undone at once
    for _ in range(3):
        read(player, passes(dbl=7.0, rest=3.5))
    assert player.tier_steps == () and player.tier_drops
    assert player.picture_values()['gpuFit'] == 'Keep my choices · frames drop'
    assert player.picture_values()['rescale'] == 'On · Double (frames drop)'
    assert player.gpu_fit_line() == 'Keep my choices · frames drop · 10.5 of 8.3 ms per frame at 120 fps'
    assert 'Fit to this GPU: Keep my choices · frames drop · 10.5 of 8.3 ms per frame at 120 fps' in (
        player.processing_lines())
    # Auto again: the costs measured before step down at once
    player.set_picture({'gpuFit': 'Auto'})
    assert player.tier_steps == ('double',) and player.tier_cached
    from luxacris import browser_protocol
    assert browser_protocol.PICTURE['gpuFit'] == ('Auto', 'Keep my choices')


def test_the_choice_is_saved(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    settings = QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat)
    window = PlayerWindow(settings=settings)
    window.set_picture({'gpuFit': 'Keep my choices'})
    window.close()
    assert settings.value('gpuFit') == 'keep'          # saved by its key, never its label
    again = PlayerWindow(settings=QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat))
    assert again.gpu_fit.currentText() == 'Keep my choices' and not again.gpu_fit_auto()
    again.close()


@needs_double
def test_readings_count_only_for_the_chain_that_will_play(player):
    play(player)
    slow = passes(dbl=7.0, rest=3.5)

    class Busy:
        busy = True
    player.rca_warmup = Busy()          # the background warm-up renders in a second mpv: it shares the GPU
    for _ in range(3):
        read(player, slow)
    assert player.tier_steps == () and player.tier_cost is None
    player.rca_warmup = None
    player.compare.setChecked(True)     # Compare shows the original: nothing of the chain runs
    for _ in range(3):
        read(player, slow)
    assert player.tier_steps == ()
    player.compare.setChecked(False)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('double',)


def test_both_players_offer_it(tmp_path, monkeypatch):
    from test_youtube_parity import make_local
    local = make_local(tmp_path, monkeypatch)
    try:
        from luxacris.player_ui import picture_rows
        assert 'Fit to this GPU' in [r['title'] for r in picture_rows(local, 'post')]
        assert [r['title'] for r in picture_rows(local, 'gpufit') if r['kind'] == 'choice'] == ['Auto', 'Keep my choices']
    finally:
        local.close()


# ---------------------------------------------------------------- the cache, the readings and the samples
def test_the_cache_merges_with_another_player_and_skips_an_unknown_gpu(tmp_path):
    path = tmp_path / 'gpu-fit.json'
    one, two = qt.Cache(path, GPU), qt.Cache(path, GPU)
    one.load(), two.load()
    assert one.put('a', qt.Costs(1.0)) and two.put('b', qt.Costs(2.0))        # two players, one file
    assert set(qt.Cache(path, GPU).load()) == {'a', 'b'}
    pair = (('Intel Arc', 0x8086, 0x56A0, '1'), GPU[0])
    assert qt.Cache(path, pair).gpu == qt.Cache(path, pair[::-1]).gpu        # DXGI's order does not matter
    driver = qt.Cache(path, (('Example GPU', 0x1234, 0x5678, '1.0.0.2'),))
    assert driver.get('a') is None and driver.invalidated
    assert driver.put('c', qt.Costs(3.0)) and not driver.invalidated
    unknown = qt.Cache(tmp_path / 'none.json', ())                           # DXGI could not say
    assert not unknown.put('a', qt.Costs(1.0)) and unknown.get('a') is None
    assert not (tmp_path / 'none.json').exists() and not list(tmp_path.glob('*.tmp'))


def test_steps_already_taken_still_save_their_part_of_a_cached_whole_chain():
    cost = qt.Costs(10.0, 2.0, 2.0, 1.0)
    # luma only taken: 9.0 ms left; Restore off as well fits (8.0), where a reading of the stepped
    # chain (not whole) would have to give up Double
    assert qt.decide(cost, 1000 / 120, UP2, taken=('restore_chroma',), whole=True).steps == ('restore',)
    assert qt.decide(cost, 1000 / 120, UP2, taken=('restore_chroma',)).steps == ('double',)
    assert qt.decide(qt.Costs(8.0, 2.0, 2.0, 1.0), 1000 / 120, UP2, taken=('restore_chroma',), whole=True).steps == ()


def test_the_budget_follows_motion_and_display_sync(player, monkeypatch):
    assert qt.budget(24, 120, motion=True) == pytest.approx(8.333, abs=1e-3)
    assert qt.budget(24, None, motion=True) is None
    play(player, fps=24.0)
    player.display_fps, player._sent_video_sync = 120.0, 'display-resample'
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'audio')
    assert player.frame_budget() == pytest.approx(41.667, abs=1e-3)     # the sound's clock: one video frame
    assert player.frame_rate() == pytest.approx(24.0)
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    assert player.frame_budget() == pytest.approx(16.667, abs=1e-3)     # repeated frames: the lead
    assert player.frame_rate() == pytest.approx(24.0)                   # the frames' own rate still
    assert player._tier_timing(12.0, 16.667) == '12.0 of 16.7 ms per frame at 24 fps, 2 refreshes ahead'
    assert player._output_renders() == 1.0                               # only the new frame's refresh
    player._motion_wants_sync, player.motion_sync_active = True, False  # mpv said Motion's sync is not active
    assert player.frame_budget() == pytest.approx(41.667, abs=1e-3)
    player._motion_wants_sync, player.motion_sync_active = False, None
    player.motion_running = True                                        # a picture every refresh
    assert player.frame_budget() == pytest.approx(8.333, abs=1e-3)


@pytest.mark.parametrize('initial, final', [('audio', 'display-resample'), ('display-resample', 'audio')])
def test_changing_sync_to_the_display_clears_the_previous_drop_warning(tmp_path, monkeypatch, initial, final):
    from PySide6.QtWidgets import QApplication
    from luxacris.local_refresh import RefreshRateFeature
    from test_local_player import make_window

    player, _ = make_window(tmp_path, monkeypatch)
    try:
        refresh = next(feature for feature in player.features if isinstance(feature, RefreshRateFeature))
        play(player, fps=24)
        resize(player, 3840, 2160)
        player.display_fps = 120
        player.gpu_fit.setCurrentText('Keep my choices')
        refresh.set_sync(initial)
        QApplication.processEvents()
        budget = player.frame_budget()
        player._tier_reading(qt.Costs(50))
        player._tier_reading(qt.Costs(50))
        assert player.tier_drops and player._tier_misses == 2
        chain = player._tier_read_chain
        refresh.set_sync(final)
        QApplication.processEvents()
        assert player._tier_read_chain == chain and player.frame_budget() != budget
        assert player._gpu_fit_value() == 'Keep my choices'
        assert player._tier_misses == 0 and player.tier_cost is None
    finally:
        player.close()


def test_a_step_taken_under_display_sync_is_undone_when_sync_is_turned_off(player, monkeypatch):
    """The lead (16.7 ms at 24p on 120 Hz) is tighter than the film frame: a step taken under it is undone where
    the frame fits the whole frame's 41.7 ms once Sync to the display is off (_tier_rate_changed)."""
    from PySide6.QtWidgets import QApplication
    play(player, fps=24.0)
    player.display_fps = 120.0
    sync = ['display-resample']
    monkeypatch.setattr(player, 'video_sync_choice', lambda: sync[0])
    player._tier_rate_changed()
    assert player.frame_budget() == pytest.approx(16.667, abs=1e-3)
    undone = []
    monkeypatch.setattr(player, '_tier_undo', lambda budget: undone.append(budget) or False)
    monkeypatch.setattr(type(player.backend), 'connected', property(lambda self: True))
    monkeypatch.setattr(player.backend, 'set', lambda *a, **k: None)
    sync[0] = 'audio'
    player.apply_video_sync()                   # the viewer turns Sync to the display off: queued re-judge
    QApplication.processEvents()
    assert undone == [pytest.approx(41.667, abs=1e-3)]
    player.motion_sync_active = False           # left from Motion's sync, which no longer asks for it
    sync[0] = 'display-resample'
    assert player.frame_budget() == pytest.approx(16.667, abs=1e-3)


@needs_double
def test_a_restore_step_is_read_again_at_once(player):
    play(player)
    before = player._cost_chain
    for _ in range(2):
        read(player, passes(dbl=2.0, ry=1.0, rc=1.0, rest=4.8))       # 8.8 ms; without the chroma net 7.8
    assert player.tier_steps == ('restore_chroma',) and 'double' in player.active_shaders
    assert player._cost_samples == 0 and player._cost_chain != before


@needs_double
def test_a_reply_asked_before_a_change_and_old_samples_do_not_count(player, monkeypatch):
    from luxacris.app import PlayerWindow
    play(player)
    monkeypatch.setattr(player.backend, 'command', lambda *args: 9)
    player._cost_samples, player._cost_last = 0, 0.0
    player._query_cost()
    assert player._cost_request == 9
    player.picture_changed()                     # what mpv renders changed while the reply was on its way
    player._event({'request_id': 9, 'data': passes(dbl=7.0, rest=3.5)})
    assert player.tier_cost is None and player._tier_misses == 0
    # the samples rendered since a change: half of the frames the video would have rendered after it
    player.video_fps = 60.0
    newest = PlayerWindow.TIER_NEWEST
    assert newest(player, player._tier_since + 1.0) == int((1.0 - player.PASSES_SETTLE_S) * 60 * 0.5)
    assert newest(player, player._tier_since + 0.2) == 0 and newest(player, player._tier_since + 60) == qt.SAMPLES
    before = player._tier_since = player._tier_since - 5
    player.osd_dimensions = {'w': 2560, 'h': 1440, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
    player._scaling_changed()                    # a resize: the new size's samples only
    assert player._tier_since > before and newest(player, time.monotonic()) == 0


@needs_double
def test_frames_drop_is_said_after_two_readings_and_no_rate_is_said(player):
    play(player)
    read(player, passes(dbl=2.0, ry=1.0, rc=1.0, rest=9.0))
    assert not player.tier_drops                 # one reading says nothing yet
    read(player, passes(dbl=2.0, ry=1.0, rc=1.0, rest=9.0))
    assert player.tier_drops
    player._event({'event': 'start-file'})
    play(player)
    player.video_fps = None
    assert player.picture_values()['gpuFit'] == 'Auto'
    assert player.gpu_fit_line() == 'Not measured: the frame rate is not known yet'


@needs_double
def test_a_shader_compile_holds_fits_readings_back(player):
    """mpv's log saying libplacebo spent time on a shader (the render waited; player_motion.STALL): the readings of
    the next STALL_READS x SAMPLES renders take no step and say no drops (measured on Direct3D 11 during a resize:
    193.3 ms a frame against 8.3, which kept Double); later ones count as before."""
    play(player)
    player._diagnostic('[vo/gpu-next/libplacebo] Spent 2279.936 ms translating HLSL to DXBC (slow!)')
    for _ in range(3):
        read(player, passes(dbl=2.0, ry=1.0, rc=1.0, rest=190.0))
    assert not player.tier_drops and player.tier_steps == () and player.tier_cost is None
    player._motion_stall_at -= player.STALL_READS * qt.SAMPLES / 120 + 0.01
    read(player, passes(dbl=2.0, ry=1.0, rc=1.0, rest=9.0))
    read(player, passes(dbl=2.0, ry=1.0, rc=1.0, rest=9.0))
    assert player.tier_cost is not None and (player.tier_drops or player.tier_steps)


def test_a_compile_said_below_warn_holds_fits_readings_back_too(player):
    """libplacebo says each compile over 10 ms at mpv's verbose level only (measured on both APIs): the player
    asks for verbose log messages and takes libplacebo's compile times from them, nothing else below warn."""
    play(player)
    before = player._motion_stall_at
    failed = []
    player._deinterlacer_failed = lambda: failed.append(True)
    player._event({'event': 'log-message', 'prefix': 'cplayer', 'level': 'v',
                   'text': 'creating deinterlacer failed'})          # below warn: not read
    assert not failed
    player._event({'event': 'log-message', 'prefix': 'vo/gpu-next', 'level': 'v',
                   'text': 'Spent 527.560 ms translating HLSL to DXBC (slow!)'})     # not libplacebo's: not read
    assert player._motion_stall_at == before
    player._event({'event': 'log-message', 'prefix': 'vo/gpu-next/libplacebo', 'level': 'v',
                   'text': 'Spent 527.560 ms translating HLSL to DXBC (slow!)'})
    assert player._motion_stall_at > before and player._render_stalled(120.0)
    player._event({'event': 'log-message', 'prefix': 'cplayer', 'level': 'warn',
                   'text': 'creating deinterlacer failed'})          # at warn: read
    assert failed


def test_verbose_log_messages_only_where_the_build_carries_the_log_level_patch(player, tmp_path):
    """The player asks mpv's log messages at "v" only where its mpv build's libplacebo log follows mpv's level
    (LOG_LEVEL_PATCH): another mpv's libplacebo says nothing more there, and mpv's own lines would only cost."""
    from luxacris import mpv_build
    from luxacris.config import LOG_LEVEL_PATCH

    def build(folder, marked):
        folder.mkdir()
        mark = next(m for m in mpv_build.MARKS if m.patch.startswith(LOG_LEVEL_PATCH))
        (folder / 'mpv.exe').write_bytes(b'MZ libplacebo-372.dll ' + (mark.text.encode('ascii') if marked else b''))
        (folder / 'libplacebo-372.dll').write_bytes(b'MZ')
        mpv_build._lacking_at.cache_clear()
        return str(folder / 'mpv.exe')
    player.backend.mpv_path = build(tmp_path / 'new', True)
    assert player.log_messages_level() == 'v'
    player.backend.mpv_path = build(tmp_path / 'old', False)
    assert player.log_messages_level() == 'warn'
    player.backend.mpv_path = None
    assert player.log_messages_level() == 'warn'


@needs_double
def test_a_cached_frame_within_a_timings_noise_is_measured_again(player):
    play(player)
    key = player._tier_key
    qt.cache().put(key, qt.Costs(9.0, 7.0, 0.0, 0.0))              # 9.0 of 8.3 ms: within 20 %
    player._event({'event': 'start-file'})
    play(player)
    assert player.tier_steps == () and 'double' in player.active_shaders
    assert any('measuring again' in n and 'within 20%' in n for n in player.notes)


@needs_double
def test_each_reading_is_counted_by_what_became_of_it(player, monkeypatch):
    """What became of each reading of the chain taken while Fit to this GPU could measure, counted for the file
    (the calibration's Playback log line says them)."""
    from luxacris.app import PlayerWindow
    monkeypatch.setattr(PlayerWindow, '_tier_newest', PlayerWindow.TIER_NEWEST)      # the real window
    without_stream(player)
    play(player, fps=60.0)                           # 16.7 ms a frame

    def reply(double):
        return {'fresh': [{'desc': 'DBL L0', 'avg': double * 1e6, 'samples': [double * 1e6] * 256},
                          {'desc': 'color decoding', 'avg': 3.5e6, 'samples': [3.5e6] * 256}]}
    player.picture_changed()
    since = player._tier_since
    with monkeypatch.context() as m:                                  # the frame rate not known yet
        m.setattr(player, 'filtered_fps', lambda: None)
        player._cost_from(reply(7.0), since + 6.0)
    assert player._tier_outcomes == {'with no frame budget yet': 1}
    player._tier_outcomes.clear()
    player._cost_from(reply(7.0), since + 0.5)                        # too few samples since the change
    player._cost_from({'fresh': [{'desc': 'DBL L0', 'avg': 2 ** 56, 'samples': [2 ** 56] * 256}]},
                      since + 3.0)                                    # a Direct3D 11 timer not answered
    player._cost_from(reply(7.0), since + 6.0)
    assert player._tier_outcomes == {'with too few new frames': 1, 'with no GPU time from mpv': 1,
                                     'within the frame budget': 1}
    player._motion_stall_at = time.monotonic()                       # mpv said a shader held the render
    player._cost_from(reply(7.0), since + 9.0)
    player._motion_stall_at = float('-inf')
    with monkeypatch.context() as m:
        m.setattr(player, 'frame_budget', lambda *args, **kwargs: None)
        player._cost_from(reply(7.0), since + 12.0)
    player.paused = True                                             # not measurable: the time account says it
    player._cost_from(reply(7.0), since + 15.0)
    unanswered = {'fresh': [{'desc': 'DBL L0', 'avg': 2 ** 56, 'samples': [2 ** 56] * 256}]}
    player._cost_from(unanswered, since + 15.0)
    player.paused = False
    with monkeypatch.context() as m:                                  # no stage Fit to this GPU can step runs
        m.setattr(player, '_tier_tracked', lambda: False)
        player._cost_from(unanswered, since + 15.0)
    player._tier_since = since
    for at in (18.0, 21.0):                                          # two over the budget: a step down
        player._cost_from(reply(15.0), since + at)
    assert player.tier_steps
    assert player._tier_outcomes == {'with too few new frames': 1, 'with no GPU time from mpv': 1,
                                     'within the frame budget': 1, 'while a shader held the render': 1,
                                     'with no frame budget yet': 1, 'over the frame budget': 2}
    player._event({'event': 'start-file'})                           # a new file counts afresh
    assert player._tier_outcomes == {}


@needs_double
def test_samples_count_only_from_playing_time_and_probes_back_off(player, monkeypatch):
    from luxacris.app import PlayerWindow
    monkeypatch.setattr(PlayerWindow, '_tier_newest', PlayerWindow.TIER_NEWEST)      # the real window
    play(player, fps=60.0)
    sent = []
    monkeypatch.setattr(player.backend, 'command', lambda *args: sent.append(args) or len(sent))
    reply = {'fresh': [{'desc': 'DBL L0', 'avg': 7e6, 'samples': [7e6] * 256},
                       {'desc': 'color decoding', 'avg': 3.5e6, 'samples': [3.5e6] * 256}]}
    player.picture_changed()
    player._cost_from(reply, player._tier_since + 0.5)           # 0.5 s after: too few samples since
    assert player.tier_cost is None and player._cost_skipped == 1
    player._cost_from(reply, player._tier_since + 3.0)          # 3 s of play: 81 samples since the change
    assert player.tier_cost is not None and player._cost_skipped == 0
    # paused: nothing renders, nothing counts; playing again counts from then on
    player.paused = True
    player._cost_from(reply, player._tier_since + 30.0)
    assert player._cost_skipped == 1
    before = player._tier_since = player._tier_since - 5
    player._event({'event': 'property-change', 'name': 'pause', 'data': False})
    assert not player.paused and player._tier_since > before
    # five replies in a row that cannot count: the first probes slow down
    player.tier_steps, player._cost_samples, player._cost_last = (), 0, 0.0
    player._cost_request = None
    for _ in range(player.COST_SKIPS):
        player._cost_from(reply, player._tier_since)            # 0 s after a change: never counts
    sent.clear()
    player._query_cost()
    assert len(sent) == 1                                       # the back-off's first probe
    player._cost_request = None
    player._query_cost()
    assert len(sent) == 1                                       # then one per COST_BACKOFF_S
    player._cost_last -= player.COST_BACKOFF_S
    player._query_cost()
    assert len(sent) == 2


@needs_double
def test_the_key_keeps_deinterlace_when_it_is_not_sent(player):
    play(player)
    key = player._tier_key
    player.apply_picture()                      # deinterlace unchanged: not sent this time
    assert player._tier_key == key


@needs_double
def test_without_a_vulkan_device_nothing_is_cached(player, monkeypatch):
    from luxacris import matrix_cores
    play(player)
    assert player._tier_key is not None
    monkeypatch.setattr(matrix_cores, 'device', lambda: None)
    player.gpu_context = 'winvk'
    player._event({'event': 'start-file'})
    play(player)
    player.gpu_context = 'winvk'
    player.apply_picture()
    assert player._tier_key is None


# ---------------------------------------------------------------- the budget by speed and display rate, and its steps
UHD = {'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
needs_max = pytest.mark.skipif(not doubler.shipped('max'), reason='Double Max weights are not in this build')


def test_the_budget_takes_the_speed_and_the_display_rate_caps_it():
    assert qt.budget(29.97 * 2) == pytest.approx(16.683, abs=1e-3)                 # one frame per field
    assert qt.budget(24, speed=2.0) == pytest.approx(20.833, abs=1e-3)              # frames come twice as often
    assert qt.budget(24, speed=0.5) == pytest.approx(83.333, abs=1e-3)
    assert qt.budget(59.94, 120, speed=2.0) == pytest.approx(8.342, abs=1e-3)       # still per frame
    assert qt.budget(59.94, 60, speed=2.0) == pytest.approx(16.667, abs=1e-3)       # one per refresh
    assert qt.budget(24, 120, motion=True, speed=2.0) == pytest.approx(8.333, abs=1e-3)
    assert qt.budget(24, speed=0) == pytest.approx(41.667, abs=1e-3) and qt.budget(None, speed=2.0) is None


def test_double_movie_takes_double_maxs_place_before_upscale():
    """A Double Max that does not fit steps to Double Movie first (its time an
    estimate from Double Max's, MOVIE_SHARE), then to Upscale if that still does not fit."""
    assert qt.MOVIE_SHARE == 0.26 and qt.movie_estimate(10.0) == pytest.approx(2.6) and qt.movie_estimate(0) == 0.0
    budget = 1000 / 120
    big = qt.Costs(12.5, 12.0, movie=qt.movie_estimate(12.0))
    assert qt.saving('max', big, UP2) == pytest.approx(12.0 * 0.74)
    decision = qt.decide(big, budget, UP2)
    assert decision.steps == ('max',) and decision.fits and decision.frame == pytest.approx(12.5 - 12.0 * 0.74)
    # Restore's steps lose less than Double Max's lead: taken first where they are enough
    assert qt.decide(qt.Costs(8.6, 12.0, 1.0, 0.5, movie=3.12), budget, UP2).steps == ('restore_chroma',)
    # Double Movie in its place is not enough: Upscale replaces Double Max (Upscale estimated from Double
    # Movie's time), and the Double Movie step saves nothing more beside it
    huge = qt.Costs(18.0, 12.0, movie=3.12)
    assert qt.saving('max', huge, UP2, ('max', 'double')) == 0.0
    assert qt.saving('double', huge, UP2) == pytest.approx(12.0 - qt.upscale_estimate(3.12, UP2))
    assert qt.decide(huge, budget, UP2).steps == ('double',)
    # taken earlier, it is kept and Upscale follows (a reading of Double Movie running: no estimate in it)
    assert qt.decide(qt.Costs(10.0, 3.2), budget, UP2, taken=('max',)).steps == ('double',)
    # no Double Max (no estimate): the step never shows
    assert qt.saving('max', qt.Costs(12.5, 12.0), UP2) == 0.0
    assert qt.STEP_NAMES['max'] == 'Double Movie in place of Double Max'
    assert qt.line(True, ('max',), False) == 'Double Movie in place of Double Max'


def test_mitchell_takes_downscales_place_last():
    """Mitchell in place of Downscale comes after every other step (its error is 1.7-2.5 times
    Downscale's); it saves Downscale's time less Mitchell's (MITCHELL_SHARE, the largest measured)."""
    assert qt.MITCHELL_SHARE == 0.80
    down = Scaling((3840, 2160), (2560, 1440))
    cost = qt.costs(passes(ry=0.5, rc=0.2, down=1.0, rest=7.5))
    assert cost._replace(passes=None) == pytest.approx(qt.Costs(9.2, 0.0, 0.7, 0.2, downscale=1.0, passes=None))
    assert qt.saving('downscale', cost, down) == pytest.approx(0.2)
    assert qt.decide(cost, 1000 / 120, down).steps == ('restore_chroma', 'restore', 'downscale')
    assert qt.decide(cost._replace(frame=8.8), 1000 / 120, down).steps == ('restore_chroma', 'restore')
    # after Double, Downscale shrinks the doubled picture: Upscale in Double's place takes both away
    doubled = qt.Costs(9.0, 3.0, downscale=0.5)
    up = Scaling((1920, 1080), (3456, 1944))
    assert qt.saving('double', doubled, up) == pytest.approx(3.5 - qt.upscale_estimate(3.0, up))
    assert qt.saving('downscale', doubled, up, ('double', 'downscale')) == 0.0
    assert qt.saving('downscale', doubled, up) == pytest.approx(0.1)
    assert qt.STEP_NAMES['downscale'] == 'Mitchell in place of Downscale'
    assert qt.ordered(('downscale', 'double', 'max', 'chroma')) == ('chroma', 'max', 'double', 'downscale')
    assert qt._costs({'frame': 1.0}) == qt.Costs(1.0)        # entries from before read as 0


def test_the_direct3d_11_adapter_is_the_one_mpv_is_told(monkeypatch):
    """Several adapters: mpv is told DXGI's first by name (--d3d11-adapter), so the cache key and the GPU
    named are the ones mpv renders on; an ambiguous name is not passed and nothing is cached."""
    from luxacris import gpu_api
    igpu = ('Example Graphics', 0x1234, 0x0001, '1.0.1')
    dgpu = ('Example Laptop GPU', 0x4321, 0x0002, '1.0.15')
    assert qt.d3d11_adapter((dgpu,)) is None and qt.d3d11_adapter(()) is None      # one: mpv's default
    assert qt.d3d11_adapter((dgpu, igpu)) == dgpu[0] and qt.d3d11_adapter((igpu, dgpu)) == igpu[0]
    twin = ('Example Graphics 2', 0x1234, 0x0003, '1.0.1')
    assert qt.d3d11_adapter((igpu, twin)) is None                                    # a prefix of another's
    assert qt.d3d11_adapter((igpu, igpu)) == igpu[0]                                 # two of one model
    assert gpu_api.adapter_arguments((dgpu, igpu)) == [f'--d3d11-adapter={dgpu[0]}']
    assert gpu_api.adapter_arguments((dgpu,)) == []
    monkeypatch.setattr(qt, '_IDENTITY', [(dgpu, igpu)])
    assert gpu_api.arguments({'LUXACRIS_GPU_API': 'd3d11', 'LUXACRIS_HWDEC': 'no'}) == [
        '--vo=gpu-next', '--gpu-api=d3d11', f'--d3d11-adapter={dgpu[0]}', '--hwdec=no']
    assert qt.rendering_adapter('d3d11') == dgpu
    monkeypatch.setattr(qt, '_IDENTITY', [(igpu, twin)])
    assert qt.rendering_adapter('d3d11') is None and gpu_api.adapter_arguments() == []


@needs_double
def test_the_budget_follows_deinterlacing_and_the_speed(player):
    play(player, fps=29.97)
    assert player.frame_budget() == pytest.approx(33.367, abs=1e-3)
    player._event({'event': 'property-change', 'name': 'deinterlace-active', 'data': True})
    assert player.filtered_fps() == pytest.approx(59.94) and player.frame_budget() == pytest.approx(16.683, abs=1e-3)
    player.speed.setValue(2.0)
    assert player.frame_budget() == pytest.approx(8.342, abs=1e-3) and player.frame_rate() == pytest.approx(119.88)
    player.display_fps, player._sent_video_sync = 60.0, 'audio'      # one frame per refresh, the rest dropped
    assert player.frame_budget() == pytest.approx(16.667, abs=1e-3)


@needs_double
def test_steps_for_a_faster_speed_are_undone_at_a_slower_one_and_not_cached(player):
    without_stream(player)
    play(player, fps=60.0)
    key = player._tier_key
    player.speed.setValue(2.0)                          # 8.3 ms a frame
    player._tier_rate_changed()
    slow = passes(dbl=7.0, ry=0.25, rc=0.25, rest=2.6)  # 10.1 ms: Upscale in Double's place
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('double',)
    assert qt.cache().get(key) is None                  # measured at 2x: this file decides with it, later ones do not
    player.speed.setValue(1.0)                          # 16.7 ms again: what did not fit at 2x has time now
    player._tier_rate_changed()
    assert player.tier_steps == () and 'double' in player.active_shaders
    assert any('Upscale in place of Double undone (the frame may take 16.7 ms now)' in n for n in player.notes)
    read(player, slow)
    assert player.tier_steps == () and qt.cache().get(key)._replace(passes=None) == pytest.approx(qt.Costs(10.1, 7.0, 0.5, 0.25, passes=None))
    # cached at 1x, the costs decide at once when the speed rises again, and the step goes when it falls
    player.speed.setValue(2.0)
    player._tier_rate_changed()
    assert player.tier_steps == ('double',) and player.tier_cached
    player.speed.setValue(1.0)
    player._tier_rate_changed()
    assert player.tier_steps == ()


@needs_double
def test_a_step_is_undone_only_where_the_frame_it_was_taken_on_fits_clearly(player):
    without_stream(player)
    play(player, fps=60.0)
    player.speed.setValue(2.0)                          # 8.3 ms a frame
    player._tier_rate_changed()
    slow = passes(dbl=7.0, ry=0.25, rc=0.25, rest=2.6)  # 10.1 ms: Upscale in Double's place
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('double',)
    shaders = player.props['glsl-shaders']
    for speed in (1.9, 1.8):                            # 8.8, 9.3 ms: 10.1 ms does not fit, nor 8.3 ms + 20 %
        player.speed.setValue(speed)
        player._tier_rate_changed()
        assert player.tier_steps == ('double',) and player.props['glsl-shaders'] == shaders, speed
    assert not any('undone' in n for n in player.notes)
    since = player._tier_since = time.monotonic() - 30
    player.speed.setValue(1.5)                          # 11.1 ms: 10.1 ms fits, the budget grew by over 20 %
    player._tier_rate_changed()
    assert player.tier_steps == () and 'double' in player.active_shaders
    assert player._tier_since > since                   # the samples count from the new rate
    assert any('Upscale in place of Double undone (the frame may take 11.1 ms now)' in n for n in player.notes)


@needs_double
def test_a_step_from_a_faster_speed_is_undone_back_at_1x_with_a_frame_near_the_budget(player):
    play(player, fps=60.0)                              # 16.7 ms a frame
    ok = passes(dbl=11.0, ry=0.25, rc=0.25, rest=3.5)   # 15.0 ms: fits, not by 20 %
    read(player, ok)
    assert player.tier_steps == ()
    player.speed.setValue(2.0)                          # 8.3 ms
    player._tier_rate_changed()
    read(player, ok)
    read(player, ok)
    assert player.tier_steps
    player.speed.setValue(1.0)
    player._tier_rate_changed()
    assert player.tier_steps == () and 'double' in player.active_shaders
    assert any('undone (the frame may take 16.7 ms now)' in n for n in player.notes)


@needs_double
def test_steps_taken_under_motion_stay_while_it_waits_for_its_shader(player, monkeypatch):
    import luxacris.app as app
    without_stream(player)
    state = {'shader': 'motion.glsl'}
    monkeypatch.setattr('luxacris.player_picture.with_motion', lambda props, moving: props)
    monkeypatch.setattr(player, '_motion_setting',
                        lambda bypass: (state['shader'], 'On') if state['shader'] else (None, app.MOTION_WAITING))
    monkeypatch.setattr(player, '_motion_level', lambda: 'smooth')     # the level it runs at (Off runs none)
    play(player, fps=24.0)
    player.display_fps = 120.0
    player.apply_picture()
    assert player.motion_running and player.frame_budget() == pytest.approx(8.333, abs=1e-3)
    slow = passes(dbl=7.0, ry=0.25, rc=0.25, rest=2.6)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('double',)
    state['shader'] = None                              # a resize: Motion waits for its shader at the new size
    player.apply_picture()
    qt_app = __import__('PySide6.QtWidgets', fromlist=['QApplication']).QApplication.instance()
    qt_app.processEvents()
    assert player.tier_steps == ('double',) and player.frame_budget() == pytest.approx(8.333, abs=1e-3)
    state['shader'] = 'motion.glsl'
    player.apply_picture()
    qt_app.processEvents()
    assert player.tier_steps == ('double',) and not any('undone' in n for n in player.notes)
    state['shader'] = None                              # Motion turned off: 41.7 ms a frame, and the step goes
    monkeypatch.setattr(player, '_motion_setting', lambda bypass: (None, 'Off'))
    player.apply_picture()
    qt_app.processEvents()
    assert player.tier_steps == () and any('Upscale in place of Double undone' in n for n in player.notes)


def test_the_fit_line_says_only_what_runs():
    assert qt.line(True, ('max', 'double'), False) == 'Upscale in place of Double'
    assert qt.value(True, ('max', 'double'), False) == 'Auto · 1 step down'
    assert qt.line(True, ('max',), False, preparing=('max',)) == 'Double Movie in place of Double Max (being prepared)'


@needs_double
def test_undoing_a_later_step_keeps_the_cached_ones_said(player):
    play(player, fps=60.0)
    player._tier_take(('chroma',), 15.0, 17.0, cached=True)
    player._tier_take(('double',), 8.0, 12.0, cached=False)
    assert player.tier_steps == ('chroma', 'double') and not player.tier_cached
    assert player._tier_undo(16.667)                   # 12 ms + 20 % fits 16.7 ms; 17 ms does not
    assert player.tier_steps == ('chroma',) and player.tier_cached


@needs_double
def test_readings_while_the_attached_overlay_is_hidden_do_not_count(player, monkeypatch):
    import luxacris.attached_overlay as ao
    play(player)

    class Overlay:
        mode, visible = 'attached', False
    player.attached_overlay = Overlay()                 # the browser's page hid it (Win32 ShowWindow)
    assert not player._tier_measurable()
    slow = passes(dbl=7.0, rest=3.5)
    for _ in range(3):
        read(player, slow)
    assert player.tier_steps == () and player.tier_cost is None
    assert player.gpu_fit_line() == 'Measuring once the picture shows over the page again'
    player.attached_overlay.visible = True
    assert player._tier_measurable()
    player.attached_overlay.mode = 'detached'           # a window of its own: Qt knows when it is hidden
    player.attached_overlay.visible = False
    assert player._tier_measurable()
    del player.attached_overlay

    # shown again over the page: the samples count from then
    class Surface:
        def place(self, *args):
            pass

        def viewport(self, frame):
            return 2, (0, 0, 100, 100)
    overlay = ao.AttachedOverlay.__new__(ao.AttachedOverlay)
    overlay.player, overlay.visible, overlay.surface, overlay.hwnd = player, False, Surface(), 1
    overlay.mode, overlay.error, overlay.frame, overlay.refreshing = 'attached', '', {'visible': True}, False
    overlay.placed = True                               # placed over the page before it was hidden
    overlay.last_seen, overlay.clock, overlay.missing_since = 0, lambda: 0, None
    overlay.trace = lambda state, moving=False: None
    monkeypatch.setattr(ao, 'layout', lambda frame, viewport: ((0, 0, 100, 100), (0, 0, 100, 100), ()))
    before = player._tier_since = time.monotonic() - 30
    overlay.track()
    assert overlay.visible and player._tier_since > before


class _Warmup:
    """The warm-up's interface: nothing is ready until a test says so; requests are kept."""
    def __init__(self):
        self.warm, self.requests, self.target = set(), [], None

    def ready(self, job):
        return job in self.warm

    def request(self, job=None, prewarm=(), behind=False):
        self.requests.append(job)

    def drop_ahead(self):
        pass

    def stop(self):
        pass


@needs_double
@needs_max
def test_double_movie_in_double_maxs_place_waits_for_its_own_warm_up(player):
    """Fit to this GPU's step Double Movie in Double Max's place: the picture waits for Double Movie's
    programs (not Double Max's, the model asked for), and the end of that warm-up turns it on."""
    from luxacris import config
    player._set_rescale_policy(config.rescale_policy({'double': config.DOUBLER_MAX}), apply=False)
    play(player)
    player.gpu_context = 'winvk'
    warm = player.rca_warmup = _Warmup()
    player.tier_steps = ('max',)
    player.apply_picture()
    job = player._doubler_job('clean')
    assert player.doubler_off == 'being prepared for this GPU (one time)' and player._doubler_wanted == 'clean'
    assert job != player._doubler_job('max') and job in warm.requests and player._preparing_job('Double') == job
    warm.warm.add(job)
    player._rca_warmed(job, True)
    assert player.doubler_model == 'clean' and 'double' in player.active_shaders, player.doubler_off


@needs_double
@needs_max
def test_a_new_output_finds_double_movies_programs_where_it_waits_in_double_maxs_place(player):
    """A display change (a new output target) while Double Movie waits in Double Max's place: Double Movie's
    programs being cached for the new target turn it on; Double Max's alone do not."""
    from luxacris import config
    player._set_rescale_policy(config.rescale_policy({'double': config.DOUBLER_MAX}), apply=False)
    play(player)
    player.gpu_context = 'winvk'
    warm = player.rca_warmup = _Warmup()
    player.tier_steps = ('max',)
    player.apply_picture()
    assert player.doubler_off.startswith('being') and player._doubler_wanted == 'clean'
    target = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'light': 'display', 'min-luma': 0.2, 'max-luma': 203.0}
    warm.warm.add(player._doubler_job('max'))
    player._target_changed(target)
    assert 'double' not in player.active_shaders                # the model asked for is not the one waited for
    warm.warm = {player._doubler_job('clean')}                  # Double Movie's alone
    player._target_changed({**target, 'max-luma': 400.0})
    assert player.doubler_model == 'clean' and 'double' in player.active_shaders, player.doubler_off


@needs_double
@needs_max
def test_double_max_steps_to_double_movie_and_says_so(player):
    from luxacris import config
    player.set_picture({'rescaleDouble': config.DOUBLER_MAX})
    play(player)
    player.gpu_context = 'winvk'                        # Double Max runs only on Vulkan matrix cores
    player.apply_picture()
    assert player.doubler_model == 'max', player.doubler_off
    said = []
    player._diagnostic = said.append
    key = player._tier_key
    slow = passes(dbl=12.0, rest=0.5, mma=' mma')       # 12.5 ms at 120 fps; Double Movie's estimate 3.12
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('max',) and player.doubler_model == 'clean' and player._tier_key == key
    assert qt.cache().get(key)._replace(passes=None) == pytest.approx(qt.Costs(12.5, 12.0, passes=None))       # the estimate is never written
    values = player.picture_values()
    assert values['rescale'] == 'On · Double (Double Movie in place of Double Max)'
    assert values['gpuFit'] == 'Auto · 1 step down'
    assert player.gpu_fit_line() == 'Double Movie in place of Double Max · 12.5 of 8.3 ms per frame at 120 fps'
    assert any('Double Movie 2× · in place of Double Max (too slow on this GPU)' in line
               for line in player.processing_lines())
    assert any(n.startswith('Player: Fit to this GPU: Double Movie in place of Double Max (measured: ')
               for n in player.notes)
    assert any('Player: Double Max too slow on this GPU (12.0 ms per frame' in n for n in player.notes)
    # Double Movie still does not fit: Upscale next
    read(player, passes(dbl=9.0, rest=0.5, mma=' mma'))
    read(player, passes(dbl=9.0, rest=0.5, mma=' mma'))
    assert player.tier_steps == ('max', 'double') and 'double' not in player.active_shaders
    assert player.picture_values()['rescale'] == 'On · Upscale (Double too slow on this GPU)'
    # the next file: the cached Double Max costs decide before the first frame
    player._event({'event': 'start-file'})
    play(player)
    player.gpu_context = 'winvk'
    player.apply_picture()
    assert player.tier_steps == ('max',) and player.tier_cached and player.doubler_model == 'clean'


@needs_double
@needs_max
def test_a_cache_entry_from_before_double_movies_step_still_takes_it(player):
    """An entry written before Costs had `movie` (0: nothing to save) is estimated as a reading is:
    a Double Max chain stored at 24 fps and played at 60 fps 2.25x takes Double Movie, not Upscale."""
    from luxacris import config
    player.set_picture({'rescaleDouble': config.DOUBLER_MAX})
    play(player, fps=24.0)
    player.gpu_context = 'winvk'
    player.apply_picture()
    assert player.doubler_model == 'max', player.doubler_off
    key = player._tier_key
    qt.cache().put(key, qt.Costs(12.5, 12.0))           # fits 41.7 ms at 24 fps
    entry = qt.cache().entries[key]
    del entry['movie'], entry['downscale']              # as read from an older file
    player._event({'event': 'start-file'})
    play(player, fps=60.0)
    player.speed.setValue(2.25)                         # 7.4 ms a frame
    player.gpu_context = 'winvk'
    player.apply_picture()
    assert player.tier_steps == ('max',) and player.doubler_model == 'clean', player.notes[-2:]


@needs_double
def test_mitchell_takes_downscales_place_and_says_so(player):
    play(player, params=UHD, shown=(2560, 1440))
    assert 'downscale' in player.active_shaders and 'double' not in player.active_shaders
    assert player._tier_tracked()
    said = []
    player._diagnostic = said.append
    key = player._tier_key
    slow = passes(ry=0.5, rc=0.2, down=1.0, rest=7.5)          # 9.2 ms at 120 fps
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('restore_chroma', 'restore', 'downscale') and player._tier_key == key
    assert 'downscale' not in player.active_shaders
    assert player.picture_values()['rescale'] == 'On · Mitchell (Downscale too slow on this GPU)'
    assert player.gpu_fit_line().startswith('Restore off · Mitchell in place of Downscale · ')
    assert any(line.startswith('Downscaling: 3840×2160 → 2560×1440 · Mitchell · Downscale too slow on this GPU')
               for line in player.processing_lines())
    assert any(n.startswith('Player: Fit to this GPU: Restore luma only, Restore off, Mitchell in place of Downscale')
               for n in player.notes)
    assert any('Player: Downscale too slow on this GPU (1.00 ms per frame' in n for n in player.notes)


def test_on_vulkan_mitchell_saves_nothing_measurable_and_is_not_a_step(player):
    """Measured by the whole frame in the player: on Vulkan, Mitchell in Downscale's place
    saved 0.00-0.03 ms (MITCHELL_SHARE_VULKAN 1.0), on Direct3D 11 0.05-0.20 ms (MITCHELL_SHARE). The
    estimate follows the API mpv renders with, and is never written to the cache."""
    assert qt.MITCHELL_SHARE_VULKAN == 1.0
    assert qt.mitchell_estimate(1.0, 'vulkan') == 1.0 and qt.mitchell_estimate(1.0, 'd3d11') == pytest.approx(0.8)
    assert qt.mitchell_estimate(1.0, None) == pytest.approx(0.8) and qt.mitchell_estimate(0.0, 'vulkan') == 0.0
    down = Scaling((3840, 2160), (2560, 1440))
    cost = qt.Costs(9.2, 0.0, 0.7, 0.2, downscale=1.0)
    assert qt.saving('downscale', cost._replace(mitchell=1.0), down) == 0.0
    assert qt.saving('downscale', cost, down) == pytest.approx(0.2)        # no estimate: Direct3D 11's share
    play(player, params=UHD, shown=(2560, 1440))
    player.gpu_context = 'winvk'
    key = player._tier_key
    slow = passes(ry=0.5, rc=0.2, down=1.0, rest=7.5)          # 9.2 ms at 120 fps: only Mitchell would fit
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == () and player.tier_drops and 'downscale' in player.active_shaders
    assert qt.cache().get(key)._replace(passes=None) == pytest.approx(cost._replace(passes=None))          # without the estimate


# ---------------------------------------------------------------- Double Stream as a step
needs_stream = pytest.mark.skipif(not doubler.shipped('streamed'), reason='Double Stream weights are not in this build')


def test_double_stream_saves_double_movie_less_its_estimate_and_restores_luma_net():
    """Double Stream in Double Movie's place saves Double Movie's time less Double Stream's (an estimate,
    stream_share of Double Movie's on the renderer) and Restore's luma net, which steps aside; only where that
    net runs, never with Restore off, and with Double Max only after Double Movie took its place."""
    share = qt.stream_share('d3d11')
    cost = qt.Costs(10.1, 7.0, 0.5, 0.25, stream=qt.stream_estimate(7.0, 'd3d11'))
    assert qt.stream_estimate(7.0, 'd3d11') == pytest.approx(7.0 * share) and qt.stream_estimate(0, 'd3d11') == 0.0
    assert qt.saving('stream', cost, UP2) == pytest.approx(7.0 - 7.0 * share + 0.25)
    assert qt.saving('stream', cost._replace(restore=0.0, restore_chroma=0.0), UP2) == 0.0     # Restore off
    assert qt.saving('stream', cost, UP2, ('restore_chroma', 'restore', 'stream')) == 0.0
    assert qt.saving('stream', cost, UP2, ('stream', 'double')) == 0.0                      # Upscale replaces it
    assert qt.saving('stream', cost._replace(stream=0.0), UP2) == 0.0                       # it cannot run here
    # Restore luma only taken with it: the luma net still steps aside, the chroma net is saved by its own step
    luma_only = qt.predict(cost, ('restore_chroma', 'stream'), UP2)
    assert luma_only == pytest.approx(10.1 - 0.25 - (7.0 - 7.0 * share + 0.25))
    # Double Max: only after Double Movie took its place, from Double Movie's estimated time
    maxed = qt.Costs(17.8, 12.0, 0.5, 0.25, movie=12.0 * qt.MOVIE_SHARE,
                     stream=qt.stream_estimate(12.0 * qt.MOVIE_SHARE, 'vulkan', True))
    assert qt.saving('stream', maxed, UP2) == 0.0
    assert qt.saving('stream', maxed, UP2, ('max', 'stream')) == pytest.approx(
        12.0 * qt.MOVIE_SHARE * (1 - qt.stream_share('vulkan', True)) + 0.25)
    # ranked after Restore off and Double Max's step, before Upscale
    assert qt.decide(cost, 1000 / 120, UP2).steps == ('stream',)
    assert qt.decide(cost._replace(stream=0.0), 1000 / 120, UP2).steps == ('double',)
    assert qt.decide(qt.Costs(8.5, 7.0, 0.5, 0.25, stream=qt.stream_estimate(7.0, 'd3d11')), 1000 / 120, UP2).steps == (
        'restore_chroma',)
    assert qt.decide(maxed, 1000 / 120, UP2).steps == ('max', 'stream')
    # after it, Upscale with Restore's luma net back (luma_back), as for a chosen Double Stream
    stepped = qt.Costs(7.5, 4.62, 0.25, 0.25, luma_back=qt.restore_luma_estimate(4.62))
    assert qt.decide(stepped, 6.0, UP2, taken=('stream',)).steps == ('double',)
    assert qt.shown(('stream', 'double')) == ('double',) and qt.shown(('max', 'stream')) == ('max', 'stream')
    assert qt.STEP_NAMES['stream'] == 'Double Stream in place of Double Movie'
    assert qt.line(True, ('double',), False, stream_off='Double Stream is not in this build') == (
        'Upscale in place of Double · Double Stream in place of Double Movie not available: '
        'Double Stream is not in this build')
    assert qt.line(False, (), True, stream_off='x') == 'Keep my choices · frames drop'      # never with Keep my choices


@needs_double
@needs_stream
def test_double_stream_takes_double_movies_place_before_upscale_and_says_so(player):
    play(player)
    said = []
    player._diagnostic = said.append
    key, beside_movie = player._tier_key, restore_shader(player)
    # 10.1 ms at 120 fps (8.3 ms): Restore off leaves 9.6; Double Stream in Double Movie's place
    # 10.1 - (7.0 - 4.62 + 0.25) = 7.5 ms fits, before Upscale
    slow = passes(dbl=7.0, ry=0.25, rc=0.25, rest=2.6)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('stream',) and player._tier_key == key and not player.tier_cached
    assert player.doubler_model == 'streamed' and {'double', 'rca'} <= player.active_shaders
    assert qt.cache().get(key)._replace(passes=None) == pytest.approx(qt.Costs(10.1, 7.0, 0.5, 0.25, passes=None))     # without the estimate
    values = player.picture_values()
    assert values['rescale'] == 'On · Double (Double Stream in place of Double Movie)'
    assert values['artifacts'] == 'Restore · compressed · luma by Double Stream'
    assert values['gpuFit'] == 'Auto · 1 step down'
    assert ' · luma restored by Double Stream for this GPU' in player.artifact_status
    line = 'Double Stream in place of Double Movie · 10.1 of 8.3 ms per frame at 120 fps'
    assert player.gpu_fit_line() == line and f'Fit to this GPU: {line}' in player.processing_lines()
    assert any('Double Stream 2× · in place of Double Movie (too slow on this GPU)' in text
               for text in player.processing_lines())
    assert any(n.startswith('Player: Fit to this GPU: Double Stream in place of Double Movie (measured: whole frame 10.1')
               for n in player.notes)
    assert any(n.startswith('Player: Double Movie too slow on this GPU (7.0 ms per frame') and 'Double Stream doubles' in n
               for n in player.notes)
    # Restore's luma net steps aside where it doubles; the key still names Restore as it runs beside Double Movie
    assert restore_shader(player) != beside_movie and player._tier_wants['restore'] == beside_movie
    # the stepped chain still does not fit: Upscale next, with Restore's luma net back (and whole again)
    stepped = passes(dbl=4.62, rc=0.25, rest=4.0)
    read(player, stepped)
    read(player, stepped)
    assert player.tier_steps == ('stream', 'double') and 'double' not in player.active_shaders
    assert player.doubler_model is None and restore_shader(player) == beside_movie
    assert player.picture_values()['rescale'] == 'On · Upscale (Double too slow on this GPU)'
    assert player.gpu_fit_line().startswith('Upscale in place of Double · ')
    assert 'Double Stream' not in player.artifact_status
    # the next file: the cached costs decide before the first frame
    player._event({'event': 'start-file'})
    play(player)
    assert player.tier_steps == ('stream',) and player.tier_cached and player.doubler_model == 'streamed'
    assert player.gpu_fit_line().startswith('Double Stream in place of Double Movie (measured before on this GPU)')
    # Keep my choices undoes it at once
    player.set_picture({'gpuFit': 'Keep my choices'})
    assert player.tier_steps == () and player.doubler_model == 'clean' and restore_shader(player) == beside_movie


def detour(window, rest=5.2, first=True):
    """A play of a chain on a GPU too slow for Double Stream's step: two readings of Double Movie over the budget
    take Double Stream (`first`; else the cache already took it), two of Double Stream's chain over it (by default
    more than 20 %) take Upscale. The stepped chain's key."""
    play(window)
    if first:
        slow = passes(dbl=7.0, ry=0.25, rc=0.25, rest=2.6)      # 10.1 of 8.3 ms
        read(window, slow)
        read(window, slow)
    assert window.tier_steps == ('stream',) and window.doubler_model == 'streamed'
    stepped = window._tier_step_key
    assert stepped is not None and stepped != window._tier_key
    over = passes(dbl=4.62, rc=0.25, rest=rest)                 # 5.2: 10.07 ms, more than 20 % over 8.33
    read(window, over)
    read(window, over)
    assert window.tier_steps == ('stream', 'double') and window.doubler_model is None
    return stepped


def sent_doublers(window):
    """The doubler shaders of each shader list the player sends mpv from now on, by file name."""
    sent, set_ = [], window.backend.set

    def record(key, value):
        if key == 'glsl-shaders':
            sent.append(tuple(Path(p).name for p in value.paths_of('double')))
        set_(key, value)
    window.backend.set = record
    return sent


@needs_double
@needs_stream
def test_a_double_stream_too_slow_here_goes_straight_to_upscale_at_the_next_play(player):
    stepped = detour(player)
    entry = qt.cache().load()[stepped]
    assert entry['stepped'] == ['stream'] and entry['frame'] == pytest.approx(10.07)
    assert entry['luma_back'] == 0.0 and entry['movie'] == 0.0             # estimates never written
    # the next play of the chain: Upscale before the first frame, Double Stream never sent to mpv
    player._event({'event': 'start-file'})
    sent = sent_doublers(player)
    player.notes.clear()
    play(player)
    assert player.tier_steps == ('stream', 'double') and player.tier_cached
    assert player.doubler_model is None and 'double' not in player.active_shaders
    assert sent and not any('streamed' in name for names in sent for name in names)
    # said as after the detour, and that it was measured before
    assert player.picture_values()['rescale'] == 'On · Upscale (Double too slow on this GPU)'
    assert player.gpu_fit_line().startswith('Upscale in place of Double (measured before on this GPU)')
    assert any('Fit to this GPU: Double Stream in place of Double Movie (measured before on this GPU' in n
               for n in player.notes)
    assert any('Fit to this GPU: Upscale in place of Double (measured before on this GPU with Double Stream in '
               'place of Double Movie: whole frame 10.1 ms' in n for n in player.notes)
    # Keep my choices undoes both at once
    player.set_picture({'gpuFit': 'Keep my choices'})
    assert player.tier_steps == () and player.doubler_model == 'clean'


@needs_double
@needs_stream
def test_a_stepped_chains_readings_are_measured_again_after_a_week(player):
    stepped = detour(player)
    # a week later: Double Stream plays and is measured again; now it fits (the load beside the player is gone)
    qt.cache().load()[stepped]['epoch'] = time.time() - qt.STEPPED_S - 60
    player._event({'event': 'start-file'})
    play(player)
    assert player.tier_steps == ('stream',) and player.doubler_model == 'streamed'
    assert player._tier_step_key == stepped
    read(player, passes(dbl=4.62, rc=0.25, rest=2.0))          # 6.87 of 8.3 ms
    assert qt.cache().get(stepped, within=qt.STEPPED_S).frame == pytest.approx(6.87)
    # its fitting readings decide from then on: Double Stream stays
    player._event({'event': 'start-file'})
    play(player)
    assert player.tier_steps == ('stream',) and player.doubler_model == 'streamed'


NEAR = 4.5      # Double Stream's chain at 9.37 ms: over the 8.33 ms budget by less than 20 %


@needs_double
@needs_stream
def test_near_the_budget_a_stepped_chain_decides_once_two_plays_measured_it_over(player):
    # the first play detours, as outside the zone
    stepped = detour(player, NEAR)
    assert qt.cache().load()[stepped]['over'] == 1 and not qt.cache().confirmed(stepped)
    # the second play detours too, and says why; its pair confirms the entry
    player._event({'event': 'start-file'})
    player.notes.clear()
    assert detour(player, NEAR, first=False) == stepped
    assert any('Fit to this GPU: measuring again (the frame measured before on this GPU with Double Stream in place '
               'of Double Movie, 9.4 ms, is within 20% of 8.3 ms, and not yet over it in 2 plays)' in n
               for n in player.notes)
    assert qt.cache().load()[stepped]['over'] == 2 and qt.cache().confirmed(stepped)
    # the third goes straight to Upscale: Double Stream never reaches mpv
    player._event({'event': 'start-file'})
    sent = sent_doublers(player)
    player.notes.clear()
    play(player)
    assert player.tier_steps == ('stream', 'double') and player.tier_cached and player.doubler_model is None
    assert sent and not any('streamed' in name for names in sent for name in names)
    assert player.gpu_fit_line().startswith('Upscale in place of Double (measured before on this GPU)')
    assert any('Fit to this GPU: Upscale in place of Double (measured before on this GPU with Double Stream in '
               'place of Double Movie, over the budget in 2 plays: whole frame 9.4 ms' in n for n in player.notes)
    assert not any('measuring again' in n for n in player.notes)


@needs_double
@needs_stream
def test_a_near_stepped_chain_that_later_fits_keeps_double_stream(player):
    stepped = detour(player, NEAR)
    player._event({'event': 'start-file'})
    play(player)
    assert player.tier_steps == ('stream',)
    fits = passes(dbl=4.62, rc=0.25, rest=2.0)                 # 6.87 of 8.3 ms
    read(player, fits)
    read(player, fits)
    assert player.tier_steps == ('stream',) and qt.cache().get(stepped, qt.STEPPED_S).frame == pytest.approx(6.87)
    player._event({'event': 'start-file'})
    play(player)
    assert player.tier_steps == ('stream',) and player.doubler_model == 'streamed'


def test_the_players_own_reopen_of_the_file_is_the_same_play(player, tmp_path):
    play(player)
    first = player._tier_play
    clip = tmp_path / 'clip.mkv'
    clip.write_bytes(b'')
    player.url.setText(str(clip))
    player.open_source(resume=True)             # a device-loss restart, another stream quality
    player._event({'event': 'start-file'})
    assert player._tier_play == first
    player.open_source()                        # a file opened by the viewer (or the next in a playlist)
    player._event({'event': 'start-file'})
    assert player._tier_play != first
    second = player._tier_play
    player._event({'event': 'start-file'})      # a start without the player's reopen: a new play too
    assert player._tier_play != second


@needs_double
@needs_stream
def test_while_double_streams_programs_are_prepared_its_stepped_chain_cannot_be_measured(player, monkeypatch):
    """What the first-launch calibration must not wait for (tests/test_gpu_prepare.py): the screen prepares only
    its own models, so Double Stream's step may wait for its programs; its stepped key is set meanwhile."""
    real = player._doubler_pending
    monkeypatch.setattr(player, '_doubler_pending', lambda model: model == 'streamed' or real(model))
    monkeypatch.setattr(player, '_doubler_waiting', lambda model: model == 'streamed')
    play(player)
    slow = passes(dbl=7.0, ry=0.25, rc=0.25, rest=2.6)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('stream',) and player._tier_step_key is not None
    assert not player._tier_measurable() and 'Double' in player.preparing()


@needs_double
@needs_stream
def test_a_stepped_entry_without_motions_pictures_is_measured_again_and_said(player, monkeypatch):
    stepped = detour(player)
    # the whole chain's entry has Motion's pictures (so it decides), the stepped chain's has none
    qt.cache().load()[player._tier_key].update(between=1.0, arrival=1.0)
    player._event({'event': 'start-file'})
    # Motion's rule applies (the look-ups ask with pictures of their own); nothing else changes in this test
    monkeypatch.setattr(player, '_tier_motion_rate', lambda between=None: 24.0 if between == (1.0, 1.0) else None)
    player.notes.clear()
    play(player)
    assert player._tier_step_key == stepped and player.tier_steps == ('stream',)
    said = [n for n in player.notes if 'with Double Stream in place of Double Movie have no time for Motion' in n]
    assert len(said) == 1


@needs_double
@needs_stream
def test_a_stepped_entry_never_decides_where_its_step_is_not_in_effect(player, monkeypatch):
    stepped = detour(player)
    # Double Stream cannot run in the next file (not in this build): its stepped entry is never read for Double
    # Movie's chain, and the step's reason is said as before (off means off)
    monkeypatch.setattr(doubler, 'shipped', lambda model: model != 'streamed')
    player._event({'event': 'start-file'})
    player.notes.clear()
    play(player)
    assert player.tier_steps == ('double',) and player._tier_step_key != stepped
    assert any('Double Stream in place of Double Movie is not a step here: Double Stream is not in this build' in n
               for n in player.notes)


@needs_double
@needs_stream
def test_double_stream_is_never_a_step_where_restore_does_not_run_or_it_was_chosen(player):
    from luxacris import config
    play(player)
    player.set_picture({'artifacts': False})                # Restore off: no luma net for it to take over
    slow = passes(dbl=7.0, rest=3.1)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('double',) and 'not available' not in player.gpu_fit_line()
    assert not any('is not a step here' in n for n in player.notes)
    # the viewer's own Double Stream: nothing to step to (Upscale is next)
    player._event({'event': 'start-file'})
    player._set_rescale_policy(config.rescale_policy({'double': config.DOUBLER_STREAM}), apply=False)
    play(player)
    assert player.doubler_model == 'streamed', player.doubler_off
    read(player, passes(dbl=4.6, rc=0.25, rest=4.5))
    read(player, passes(dbl=4.6, rc=0.25, rest=4.5))
    assert player.tier_steps == ('double',)


@needs_double
@needs_stream
def test_double_stream_that_cannot_run_is_said_and_never_taken_as_something_else(player, monkeypatch):
    play(player)
    slow = passes(dbl=7.0, ry=0.25, rc=0.25, rest=2.6)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('stream',)
    # it fails on this GPU: the step is undone and never taken again for this file (never Double off in its
    # place); the costs measured before then take the next step at once, Upscale in Double's place
    player._fail_kind('double')
    assert ('Player: Fit to this GPU: Double Stream in place of Double Movie undone (Double Stream failed on this '
            'GPU); Double Movie doubles again') in player.notes
    assert player.tier_steps == ('double',) and player.tier_cached and not player.doubler_failed
    line = player.gpu_fit_line()
    assert line.endswith(' · Double Stream in place of Double Movie not available: Double Stream failed on this GPU')
    assert ('Player: Fit to this GPU: Double Stream in place of Double Movie is not a step here: Double Stream '
            'failed on this GPU') in player.notes
    # a build without its weights: said the same way
    shipped = doubler.shipped
    monkeypatch.setattr(doubler, 'shipped', lambda model: model != 'streamed' and shipped(model))
    player._event({'event': 'start-file'})
    qt.cache().entries.clear()
    play(player)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('double',)
    assert player.gpu_fit_line().endswith('not available: Double Stream is not in this build')


@needs_double
@needs_stream
def test_a_failing_double_stream_step_is_never_blamed_on_the_matrix_cores(player, monkeypatch, tmp_path):
    """While Double Stream runs as Fit to this GPU's step, a failure of its shader (either variant, its
    passes or its file) undoes the step and never the matrix cores: Double Movie and Double Max keep them
    for the session."""
    from luxacris import matrix_cores
    monkeypatch.setattr(matrix_cores, 'decide',
                        lambda context, plugin='': (matrix_cores.vulkan_context(context), ''))
    slow = passes(dbl=7.0, ry=0.25, rc=0.25, rest=2.6, mma=' mma')

    def stepped():
        play(player)
        player.gpu_context = 'winvk'
        player.apply_picture()
        assert player.doubler_model == 'clean' and player.doubler_mma, player.doubler_off
        read(player, slow)
        read(player, slow)
        assert player.tier_steps == ('stream',) and player.doubler_model == 'streamed' and player.doubler_mma
    stepped()
    player._fail_kind('double')                             # its passes failed on this GPU
    assert 'stream' not in player.tier_steps and not player.doubler_mma_failed and player._doubler_mma()
    assert any('undone (Double Stream failed on this GPU)' in n for n in player.notes)
    # the next file: its matrix-core shader cannot be written
    player._event({'event': 'start-file'})
    qt.cache().entries.clear()
    stepped()
    real_path, real_file = doubler.shader_path, doubler.shader_file
    monkeypatch.setattr(doubler, 'shader_path', lambda fmt, model, *a, **k: (
        tmp_path / 'missing.glsl' if model == 'streamed' else real_path(fmt, model, *a, **k)))

    def unwritable(fmt, model, *a, **k):
        if model == 'streamed':
            raise OSError('disk full')
        return real_file(fmt, model, *a, **k)
    monkeypatch.setattr(doubler, 'shader_file', unwritable)
    player._shader_files.clear()
    player.apply_picture()
    assert 'stream' not in player.tier_steps and not player.doubler_mma_failed and player._doubler_mma()
    assert not player.rca_mma_failed
    assert any('undone (Double Stream shader could not be written)' in n for n in player.notes)


@needs_double
@needs_stream
def test_double_stream_steps_in_only_where_restore_loads_in_the_same_pass(player, monkeypatch):
    """Restore is decided after the doubler: where it does not load (its shader not written, or waiting
    for its programs), Double Stream does not take Double Movie's place, and the rows never say it does.
    It is tried again once Restore's programs are prepared, the step is taken again, or a new file plays."""
    from luxacris import rca
    play(player)
    slow = passes(dbl=7.0, ry=0.25, rc=0.25, rest=2.6)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('stream',) and player.doubler_model == 'streamed'
    real = rca.shader_file

    def unwritable(*_a, **_k):
        raise OSError('disk full')
    monkeypatch.setattr(rca, 'shader_file', unwritable)
    player._shader_files.clear()
    player.apply_picture()
    assert player.artifact_status.endswith('Restore shader could not be written')
    assert 'rca' not in player.active_shaders
    assert player.doubler_model == 'clean' and 'double' in player.active_shaders
    assert 'Double Stream' not in player.picture_values()['rescale']
    assert not player.gpu_fit_line().startswith('Double Stream')
    monkeypatch.setattr(rca, 'shader_file', real)
    player.apply_picture()
    assert player.doubler_model == 'clean' and 'rca' in player.active_shaders      # no flip back and forth
    # the next file: the costs measured before take the step, and Restore loads beside it
    player._event({'event': 'start-file'})
    play(player)
    assert player.tier_steps == ('stream',) and player.tier_cached and player.doubler_model == 'streamed'
    assert player.picture_values()['rescale'] == 'On · Double (Double Stream in place of Double Movie)'
    # Restore waits for its programs beside Double Stream (a preset picked by hand on Direct3D 11)
    monkeypatch.setattr(player, '_slow_compile', lambda: True)
    monkeypatch.setattr(player, '_rca_waiting', lambda: True)
    player.apply_picture()
    assert player.doubler_model == 'clean' and 'Double Stream' not in player.picture_values()['rescale']
    # they are prepared: the step is in effect again
    monkeypatch.setattr(player, '_rca_waiting', lambda: False)
    player._rca_warmed((object(),), True)
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    assert player.doubler_model == 'streamed' and {'double', 'rca'} <= player.active_shaders


@needs_double
@needs_stream
def test_double_stream_passed_over_where_only_restores_variant_beside_it_cannot_be_written(player, monkeypatch):
    """Restore's shader beside Double Stream (its luma net stepping aside) cannot be written, Restore's beside
    Double Movie can: the step is undone for this file, Restore runs beside Double Movie, and the Fit line and
    the Playback log say why Double Stream was passed over (off means off: never silent)."""
    from luxacris import app as app_module, rca
    play(player)
    slow = passes(dbl=7.0, ry=0.25, rc=0.25, rest=2.6)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('stream',) and player.doubler_model == 'streamed'
    real = rca.shader_file

    def beside_stream_unwritable(fmt, preset, directory, luma_unless='', mma=None):
        if luma_unless:
            raise OSError('disk full')
        return real(fmt, preset, directory, luma_unless, mma)
    monkeypatch.setattr(rca, 'shader_file', beside_stream_unwritable)
    player._shader_files.clear()
    player.apply_picture()
    assert player._tier_stream_lost == app_module.STREAM_RESTORE_UNWRITTEN and not player._stream_stepped
    assert 'stream' not in player.tier_steps
    assert 'rca' in player.active_shaders and not player.rca_error    # Restore runs beside the model asked for
    assert any("undone (Double Stream needs Restore's shader beside it" in n for n in player.notes), player.notes
    # the costs measured before then give Double up for Upscale: the Fit line and the log say why Double Stream
    # was not the step
    assert 'double' in player.tier_steps, player.tier_steps
    assert ("not available: Double Stream needs Restore's shader beside it, which could not be written"
            in player.gpu_fit_line()), player.gpu_fit_line()
    assert any('Double Movie is not a step here: Double Stream needs' in n for n in player.notes), player.notes


@needs_double
@needs_stream
def test_double_stream_steps_in_again_once_restore_heals_without_a_warm_up(player, monkeypatch):
    """Restore loads again with no warm-up of its programs (its shader written after an error, a preset whose
    programs are prepared): the next reading takes Double Stream's step up again before it decides, and Fit to
    this GPU never gives Double up for Upscale while Double Stream with Restore fits."""
    from luxacris import rca
    play(player)
    slow = passes(dbl=7.0, ry=0.25, rc=0.25, rest=2.6)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('stream',) and player.doubler_model == 'streamed'
    real = rca.shader_file

    def unwritable(*_a, **_k):
        raise OSError('disk full')
    monkeypatch.setattr(rca, 'shader_file', unwritable)
    player._shader_files.clear()
    player.apply_picture()
    assert player.doubler_model == 'clean'
    monkeypatch.setattr(rca, 'shader_file', real)
    player.apply_picture()
    assert player.doubler_model == 'clean' and 'rca' in player.active_shaders
    # Double Movie's readings, too slow: the first takes the step up again instead of deciding
    read(player, slow)
    assert player.doubler_model == 'streamed' and {'double', 'rca'} <= player.active_shaders
    assert player.tier_steps == ('stream',)       # not Upscale in Double's place
    fits = passes(dbl=4.0, rc=0.25, rest=2.6)
    read(player, fits)
    read(player, fits)
    assert player.tier_steps == ('stream',) and player.doubler_model == 'streamed'
    # Restore beside Double Stream waits for its programs; it loads later with no warm-up (Restore beside
    # Double Movie loads meanwhile)
    monkeypatch.setattr(player, '_slow_compile', lambda: True)
    waiting = [True]
    monkeypatch.setattr(player, '_rca_waiting', lambda: waiting[0])
    player.apply_picture()
    assert player.doubler_model == 'clean'
    waiting[0] = False
    player.apply_picture()
    assert player.doubler_model == 'clean' and 'rca' in player.active_shaders
    read(player, slow)
    assert player.doubler_model == 'streamed' and {'double', 'rca'} <= player.active_shaders
    assert 'double' not in player.tier_steps


@needs_double
@needs_stream
def test_a_double_stream_step_written_too_late_never_says_double_is_unavailable(player, monkeypatch, tmp_path):
    """Double Stream's shader, written by the shader worker as Fit to this GPU's step, fails: the step is
    undone and Double keeps running, so the Playback log never says Double is unavailable."""
    play(player)
    slow = passes(dbl=7.0, ry=0.25, rc=0.25, rest=2.6)
    read(player, slow)
    read(player, slow)
    assert player._stream_stepped and player.doubler_model == 'streamed'
    said = []
    player._diagnostic = said.append
    key = next(key for key in player._shader_files if key[0] == 'double' and key[2] == 'streamed')
    player._shader_files.pop(key)
    named = doubler.shader_path
    monkeypatch.setattr(doubler, 'shader_path', lambda fmt, model, *a, **k: (
        tmp_path / 'not-written.glsl' if model == 'streamed' else named(fmt, model, *a, **k)))
    player._shader_ready(key, None, 'disk full')
    assert not any(line.startswith('Double unavailable') for line in said), said
    # the step is undone and said (the costs measured before then decide: here Upscale in Double's place)
    assert player._tier_stream_lost == 'shader could not be written' and not player._stream_stepped
    assert 'stream' not in player.tier_steps


@needs_double
@needs_stream
def test_estimates_are_never_cached_and_an_old_entrys_are_made_again(player, monkeypatch):
    """luma_back, movie, stream and mitchell are estimates of the chain as it is: never written to the cache,
    and an entry written with them (an older share) is estimated again when it decides."""
    from luxacris import config
    decided = []
    decide = qt.decide
    monkeypatch.setattr(qt, 'decide', lambda cost, *a, **k: decided.append(cost) or decide(cost, *a, **k))
    player.set_picture({'rescaleDouble': config.DOUBLER_STREAM})
    play(player)
    assert player.doubler_model == 'streamed', player.doubler_off
    key = player._tier_key
    reading = passes(dbl=4.0, rc=0.25, rest=1.0)            # fits: written to the cache
    read(player, reading)
    read(player, reading)
    stored = qt.cache().entries[key]
    assert stored['luma_back'] == 0.0 and stored['movie'] == 0.0 and stored['stream'] == 0.0
    # an entry written with the old share (0.15 of Double Stream's time)
    qt.cache().put(key, qt.Costs(12.0, 4.0, 0.25, 0.25, luma_back=0.6))
    qt.cache().entries[key]['luma_back'] = 0.6
    player._event({'event': 'start-file'})
    play(player)
    assert decided and decided[-1].luma_back == pytest.approx(qt.restore_luma_estimate(4.0))


def test_upscale_in_place_of_a_stepped_double_stream_is_estimated_from_double_movies_time():
    """A reading while Double Stream runs as the step: Upscale's estimate is from Double Movie's time
    (movie_from_stream), not Double Stream's."""
    assert qt.movie_from_stream(0.0, 'vulkan', True) == 0.0
    movie = qt.movie_from_stream(2.0, 'vulkan', True)
    assert movie == pytest.approx(2.0 / qt.STREAM_SHARE_MMA)
    for api, mma in (('d3d11', False), ('vulkan', False), ('vulkan', True), ('opengl', False)):
        assert qt.movie_from_stream(qt.stream_estimate(5.0, api, mma), api, mma) == pytest.approx(5.0)
    reading = qt.Costs(6.0, 2.0, 0.25, 0.25, movie=movie, luma_back=qt.restore_luma_estimate(2.0))
    assert qt.saving('double', reading, UP2, ('stream', 'double')) == pytest.approx(
        2.0 - qt.upscale_estimate(movie, UP2) - qt.restore_luma_estimate(2.0))
    assert qt.saving('max', reading, UP2, ('stream', 'double')) == 0.0      # Double Max does not run


@needs_double
@needs_max
@needs_stream
def test_double_max_steps_to_double_movie_then_double_stream(player):
    from luxacris import config
    player._set_rescale_policy(config.rescale_policy({'double': config.DOUBLER_MAX}), apply=False)
    play(player)
    player.gpu_context = 'winvk'                        # Double Max runs only on Vulkan matrix cores
    player.apply_picture()
    assert player.doubler_model == 'max', player.doubler_off
    # 17.8 ms at 120 fps: Double Movie in Double Max's place with Restore off leaves 8.4 ms; with Double Stream
    # in Double Movie's place as well 7.6 ms fits
    slow = passes(dbl=12.0, ry=0.25, rc=0.25, rest=5.3, mma=' mma')
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('max', 'stream') and player.doubler_model == 'streamed'
    assert player.picture_values()['rescale'] == 'On · Double (Double Stream in place of Double Max)'
    assert player.gpu_fit_line().startswith('Double Movie in place of Double Max · Double Stream in place of Double Movie · ')


# ---------------------------------------------------------------- a slower GPU
# mpv's pass timers in the player on the reference machine's RX 9070 XT (its recording): a 1080p SDR clip at
# 23.976 fps shown at 3840x2160, Restore compressed video with Double Movie ('base') and Double Stream in Double
# Movie's place ('stream'). A GPU `slower` times as slow is the reference GPU's every pass taking `slower` times as long.
MEASURED = json.loads((Path(__file__).parent / 'data' / 'fit_to_gpu' / 'rx9070xt-1080p-2160p.json')
                      .read_text(encoding='utf-8'))['apis']


RENDER = {'d3d11': ('d3d11', False), 'vulkan-plain': ('vulkan', False), 'vulkan': ('vulkan', True)}


def test_double_streams_share_is_the_renderers_own():
    """Double Stream's estimated share of Double Movie's time is the renderer's own, the largest measured in the
    player, rounded up: Direct3D 11 0.45 (0.42-0.44 at 113-120 fps, 0.331-0.344 at 23.976), plain Vulkan 0.36,
    Vulkan's matrix-core programs 0.63; another API takes the largest."""
    assert qt.stream_share('d3d11') == qt.STREAM_SHARE_D3D11 == 0.45
    assert qt.stream_share('d3d11', True) == qt.STREAM_SHARE_D3D11            # no matrix-core programs there
    assert qt.stream_share('vulkan') == qt.STREAM_SHARE_VULKAN == 0.36
    assert qt.stream_share('vulkan', True) == qt.STREAM_SHARE_MMA == 0.63
    assert qt.stream_share('opengl') == qt.stream_share('') == 0.63
    for api, a in MEASURED.items():            # each at least the largest share this GPU measured
        share = max(qt.costs(measured(api, 'stream')).double / qt.costs(measured(api, 'base')).double,
                    FULL_LOAD.get(api, 0.0))
        assert share <= qt.stream_share(*RENDER[api]) < share + 0.05, (api, share)


def test_double_streams_estimate_is_of_the_passes_double_stream_would_run(player, monkeypatch):
    """Double Stream in Double Movie's place runs its plain passes where the check found Double's matrix passes
    slower, whatever Double Max goes by (the GPU's verdict alone): the estimate takes that renderer's share."""
    from luxacris import matrix_cores
    slow = []
    monkeypatch.setattr(matrix_cores, 'decide',
                        lambda context, plugin='': (matrix_cores.vulkan_context(context) and plugin not in slow, ''))
    play(player)
    player.gpu_context = 'winvk'
    player.apply_picture()
    monkeypatch.setattr(player, '_tier_stream_off', lambda asked=True: '')
    cost = qt.Costs(20.0, double=10.0)
    assert player._with_estimates(cost).stream == pytest.approx(10.0 * qt.STREAM_SHARE_MMA)
    slow.append('double')
    assert player._doubler_mma('max') and not player._doubler_mma()
    assert player._with_estimates(cost).stream == pytest.approx(10.0 * qt.STREAM_SHARE_VULKAN)


def measured(api, visit, slower=1.0, share=None):
    """A vo-passes reply of the chain as recorded on the reference GPU on `api`, every pass `slower` times as long;
    `share` (the 'stream' visit): Double Stream's passes scaled to that share of Double Movie's measured time."""
    passes = dict(MEASURED[api][visit]['passes_ms'])
    if share is not None:
        movie = sum(ms for desc, ms in MEASURED[api]['base']['passes_ms'].items() if desc.startswith(qt.DOUBLE_PASSES))
        stream = sum(ms for desc, ms in passes.items() if desc.startswith(qt.DOUBLE_PASSES))
        passes = {desc: ms * share * movie / stream if desc.startswith(qt.DOUBLE_PASSES) else ms
                  for desc, ms in passes.items()}
    return {'fresh': [{'desc': desc, 'avg': ms * slower * 1e6} for desc, ms in passes.items()]}


# Double Stream's share of Double Movie's time under full load on Direct3D 11: the player read 0.42-0.44 at
# 113-120 fps (tests/test_quality_tiers_mpv.py), against 0.338 in the fixture's run at 23.976 fps. Vulkan has no
# full-load reading yet: its fixture's share stands for both
FULL_LOAD = {'d3d11': 0.44}


def steps_on(api, slower, stream=True):
    """Fit to this GPU's decision for the measured chain on a GPU `slower` times as slow (Double Stream's
    time an estimate, as the player predicts it before it runs)."""
    cost = qt.costs(measured(api, 'base', slower))
    cost = cost._replace(stream=qt.stream_estimate(cost.double, *RENDER[api]) if stream else 0.0)
    got = qt.decide(cost, 1000 / MEASURED[api]['fps'], UP2)
    return got.steps if got else ()


def test_the_measured_chains_take_double_streams_step_only_on_a_slower_gpu():
    """The saved 1080p → 2160p passes on the RX 9070 XT include an earlier Chroma. Scale all times
    together at 23.976 fps. Bound both ends of Double Stream alone (first to last, in 0.01 steps),
    then the first Upscale decision. The measured Double Stream chain fits throughout its band.
    A full-load measurement is available on Direct3D 11. Vulkan uses the recorded film-rate share.
    """
    bands = {'d3d11': (277, 500, 544, (2.85, 4.0, 4.95)),
             'vulkan-plain': (475, 1030, 1098, (4.95, 7.5, 10.2)),
             'vulkan': (972, 1284, 1353, (10.5, 11.6, 12.8))}
    for api, (first, last, upscale, inside) in bands.items():
        below = (first - 1) / 100
        band = (first / 100, *inside, last / 100)
        above = upscale / 100
        assert steps_on(api, (last + 1) / 100) != ('stream',), api
        assert 'double' not in steps_on(api, (upscale - 1) / 100), api
        assert steps_on(api, 1.0) == (), api                                        # this GPU keeps everything
        assert 'stream' not in steps_on(api, below) and 'restore' in qt.closure(steps_on(api, below)), api
        for slower in band:
            assert steps_on(api, slower) == ('stream',), (api, slower)
            assert steps_on(api, slower, stream=False) == ('double',), (api, slower)     # without it: Upscale
            # Double Stream measured in its place fits that GPU's budget, Restore's chroma net still running
            ran = qt.costs(measured(api, 'stream', slower))
            assert ran.frame <= 1000 / MEASURED[api]['fps'] and ran.restore_chroma > 0 and ran.double > 0, (api, slower)
        assert 'double' in steps_on(api, above), api
        # wherever Double Stream's chain fits that GPU's budget at full load, Fit does not give Double up for
        # Upscale: the chain as measured, and on Direct3D 11 also its Double Stream passes at the full-load share
        budget = 1000 / MEASURED[api]['fps']
        fits = budget / max(qt.costs(measured(api, 'stream')).frame,
                            qt.costs(measured(api, 'stream', share=FULL_LOAD.get(api))).frame)
        for slower in [1 + i / 20 for i in range(int((fits - 1) * 20) + 1)]:
            assert 'double' not in steps_on(api, slower), (api, slower, fits)
            ran = qt.costs(measured(api, 'stream', slower, share=FULL_LOAD.get(api)))
            assert ran.frame <= budget, (api, slower)
    # what erring towards Upscale costs at the fixture's own share on Direct3D 11 (23.976 fps): 5.62-6.20
    fits = 1000 / MEASURED['d3d11']['fps'] / qt.costs(measured('d3d11', 'stream')).frame
    assert 6.1 < fits < 6.3 and 'double' in steps_on('d3d11', 5.65), fits


@needs_double
@needs_stream
@pytest.mark.parametrize('api, slower', [('d3d11', 3.3), ('vulkan-plain', 5.6)])
def test_on_a_slower_gpu_fit_to_this_gpu_takes_double_stream_and_says_why(player, monkeypatch, tmp_path, api, slower):
    """The player's own path: the measured passes read through its measurement (vo-passes, two readings),
    first as on this GPU, then as on a GPU `slower` times as slow; then the Double Stream chain as measured
    there; and a build without b.json, where the step is off and said so, never Double Stream nor another model
    quietly in its place."""
    from luxacris import matrix_cores
    fps = MEASURED[api]['fps']
    # a GPU without matrix cores (most): Vulkan runs the plain programs, as measured
    monkeypatch.setattr(matrix_cores, 'decide',
                        lambda context, plugin='': (False, 'not used on this GPU: none'
                                                    if matrix_cores.vulkan_context(context) else ''))

    def start():
        player._event({'event': 'start-file'})
        if qt.cache().entries:
            qt.cache().entries.clear()                # another GPU: nothing measured on it yet
        play(player, fps=fps)
        if api != 'd3d11':
            player.gpu_context = 'winvk'
            player.apply_picture()
        assert player.doubler_model == 'clean' and not player.doubler_mma, player.doubler_off
    start()
    for _ in range(2):
        read(player, measured(api, 'base'))
    assert player.tier_steps == () and player.gpu_fit_line().startswith('Everything runs · ')    # the reference GPU
    start()
    for _ in range(2):
        read(player, measured(api, 'base', slower))
    frame = qt.costs(measured(api, 'base', slower)).frame
    assert player.tier_steps == ('stream',) and player.doubler_model == 'streamed', (player.tier_steps, player.doubler_off)
    assert {'double', 'rca'} <= player.active_shaders
    values = player.picture_values()
    assert values['rescale'] == 'On · Double (Double Stream in place of Double Movie)'
    assert values['artifacts'] == 'Restore · compressed · luma by Double Stream'
    assert values['gpuFit'] == 'Auto · 1 step down'
    line = f'Double Stream in place of Double Movie · {frame:.1f} of {1000 / fps:.1f} ms per frame at {fps:g} fps'
    assert player.gpu_fit_line() == line and f'Fit to this GPU: {line}' in player.processing_lines()
    assert any('Double Stream 2× · in place of Double Movie (too slow on this GPU)' in text
               for text in player.processing_lines())
    assert ' · luma restored by Double Stream for this GPU' in player.artifact_status
    # the chain that now runs, as measured with Double Stream in Double Movie's place: it fits, so it stays
    for _ in range(2):
        read(player, measured(api, 'stream', slower))
    assert player.tier_steps == ('stream',) and player.doubler_model == 'streamed'
    assert player.gpu_fit_line().startswith('Double Stream in place of Double Movie · ')
    # a build without b.json: Double Stream is not a step; Upscale is, and the line says why not Double Stream
    weights = tmp_path / 'weights'
    weights.mkdir()
    for model in ('clean', 'max'):
        if doubler.shipped(model):
            name = f'{doubler.MODELS[model]}.json'
            (weights / name).write_bytes((doubler.WEIGHTS / name).read_bytes())
    monkeypatch.setattr(doubler, 'WEIGHTS', weights)
    assert not doubler.shipped('streamed') and doubler.shipped('clean')
    start()
    for _ in range(2):
        read(player, measured(api, 'base', slower))
    assert player.tier_steps == ('double',) and player.doubler_model != 'streamed'
    assert 'double' not in player.active_shaders and 'upscale' in player.active_shaders
    assert player.picture_values()['rescale'] == 'On · Upscale (Double too slow on this GPU)'
    assert player.gpu_fit_line().endswith(
        ' · Double Stream in place of Double Movie not available: Double Stream is not in this build')


# ---------------------------------------------------------------- the budget with Motion
def pictures(mean, arrival, share, n=240, rest=0.05):
    """Pass timings while Motion runs: `arrival` ms at the refreshes where a new frame arrives (`share` of
    them), the others making the `mean`."""
    every = round(1 / share)
    middle = (mean - arrival / every) / (1 - 1 / every)
    renders = [arrival if i % every == every - 1 else middle for i in range(n)]
    motion = [(v - rest) * 1e6 for v in renders]
    return [{'desc': 'luxacris motion', 'avg': sum(motion) / n, 'samples': motion},
            {'desc': 'output', 'avg': rest * 1e6, 'samples': [rest * 1e6] * n}]


def with_pictures(reply, mean, arrival, share):
    return {**reply, 'redraw': pictures(mean, arrival, share)}


def test_with_motion_a_new_frame_is_judged_against_the_frames_time():
    refresh = 1000 / 120
    assert qt.budget(23.976, 120, motion=True) == pytest.approx(refresh)        # the pictures not read yet: a refresh
    got = qt.budget(23.976, 120, motion=True, between=(2.2, 4.1))
    assert got == pytest.approx(qt.motion_budget(23.976, 120, 2.2, 4.1))
    # the refresh where the frame arrives (its render and its picture) within MOTION_LEAD refreshes, and a film
    # frame's time holding the new frame and every refresh's picture, both with a timing's noise to spare
    margin = 1 + qt.MOTION_MARGIN
    assert got == pytest.approx(qt.MOTION_LEAD / margin * refresh - 4.1)
    assert got == pytest.approx(12.57, abs=0.01)
    assert got < qt.MOTION_PACE * 1000 / 23.976 / margin - 120 / 23.976 * 2.2
    assert refresh < got < 2 * refresh
    # at 60 Hz more time a frame, and the refresh where it arrives may take MOTION_LEAD of the longer refreshes
    at60 = qt.budget(23.976, 60, motion=True, between=(2.2, 4.1))
    assert at60 == pytest.approx(qt.motion_budget(23.976, 60, 2.2, 4.1))
    assert at60 <= min(qt.MOTION_LEAD / margin * 1000 / 60 - 4.1,
                       qt.MOTION_PACE * 1000 / 23.976 / margin - 60 / 23.976 * 2.2) + 1e-9
    assert at60 > 1000 / 60
    # a number: every refresh's picture the same
    assert qt.budget(25, 120, motion=True, between=2.0) == pytest.approx(qt.motion_budget(25, 120, 2.0, 2.0))
    # Motion off: one film frame, the pictures play no part
    assert qt.budget(23.976, 120, motion=False, between=(2.2, 4.1)) == pytest.approx(1000 / 23.976)
    # the frames at or above the display's rate: one refresh, every refresh a new frame
    for fps, hz in ((120, 120), (144, 120), (60, 60), (59.94 * 2, 60)):
        assert qt.budget(fps, hz, motion=True, between=(2.0, 3.0)) == pytest.approx(1000 / hz)
    assert qt.budget(30, 60, motion=True, speed=2.0, between=(2.0, 3.0)) == pytest.approx(1000 / 60)
    # at 2x a 24 fps film comes as 48 new frames a second
    assert qt.budget(24, 120, motion=True, speed=2.0, between=(2.0, 3.0)) == pytest.approx(
        qt.motion_budget(48, 120, 2.0, 3.0))
    # the refreshes' pictures alone take a refresh: nothing a step gives up fits (Motion's own rule acts)
    assert qt.budget(24, 120, motion=True, between=(8.5, 8.5)) == qt.MIN_BUDGET_MS
    assert qt.motion_new_frames(23.976, 120, True, between=(2.2, 4.1)) == pytest.approx(23.976)
    assert qt.motion_new_frames(23.976, 120, True) is None and qt.motion_new_frames(120, 120, True, between=2) is None


def test_the_motion_budget_counts_runs_of_refreshes_with_two_new_frames():
    """50 fps on 120 Hz: new frames 2 and 3 refreshes apart, so two of them can fall within three refreshes."""
    refresh, mean, arrival, share = 1000 / 120, 2.65, 5.2, 50 / 120
    middle = (mean - share * arrival) / (1 - share)
    got, lead = qt.motion_budget(50, 120, mean, arrival), qt.MOTION_LEAD / (1 + qt.MOTION_MARGIN)
    one = lead * refresh - arrival                                             # one refresh's render alone
    two = ((2 + lead) * refresh - 2 * arrival - middle) / 2                    # new, between, new
    pace = qt.MOTION_PACE * 20 / (1 + qt.MOTION_MARGIN) - 120 / 50 * mean
    assert got == pytest.approx(min(one, two, pace))
    assert two < one                                                           # the run of three decides here


@pytest.mark.parametrize('fps', [25, 50])
def test_direct3d_11_at_2160p_with_motion_keeps_its_chain(fps):
    """Measured (docs/plugins/motion.md): Direct3D 11 at 2160p with Motion at 25 and 50 fps, the new frame's
    render 0.4 ms, a refresh's picture 3.3 ms and 8.8-9.0 ms at the refreshes where a new frame arrives (more
    than one refresh), and mpv showed none late. The pictures' mean is within a refresh, the refresh with a new
    frame within MOTION_LEAD: nothing to give up, no frames said to drop."""
    budget = qt.budget(fps, 120, motion=True, between=(3.3, 9.0))
    assert budget > 1.0 and qt.decide(qt.Costs(0.42), budget).steps == ()
    assert 3.3 < 1000 / 120 < 9.0


def test_the_refreshes_pictures_are_read_per_render():
    redraw = pictures(2.2, 4.1, 0.2)
    mean, arrival = qt.refresh_pictures(redraw, share=0.2)
    assert mean == pytest.approx(2.2) and arrival == pytest.approx(4.1)
    assert qt.refresh_pictures(redraw) == pytest.approx((2.2, 2.2))            # no share: the mean
    assert qt.refresh_pictures(redraw, count=5, share=0.2) == pytest.approx((2.2, 2.2))   # too few renders
    assert qt.refresh_pictures(None) == (0.0, 0.0)
    assert qt.refresh_pictures([{'desc': 'x', 'avg': 2 ** 56}]) == (0.0, 0.0)  # a timer not answered
    reply = with_pictures(passes(dbl=2.0, rest=3.0), 2.2, 4.1, 0.2)
    cost = qt.costs(reply, refreshes=240, share=0.2)
    assert cost.frame == pytest.approx(5.0) and (cost.between, cost.arrival) == pytest.approx((2.2, 4.1))
    assert qt.costs(passes(dbl=2.0, rest=3.0)).between == 0.0


def test_the_timing_says_the_new_frame_and_motions_pictures():
    assert qt.timing(9.5, 10.9, 23.976, 2.2, 120) == (
        '9.5 of 10.9 ms per new frame at 23.976 fps · Motion 2.2 of 8.3 ms a refresh at 120 Hz')
    assert qt.timing(14.0, 16.7, 59.94) == '14.0 of 16.7 ms per frame at 59.94 fps'
    assert qt.line(True, (), False, qt.Costs(9.5), 10.9, 23.976, motion=(2.2, 120)) == (
        'Everything runs · 9.5 of 10.9 ms per new frame at 23.976 fps · Motion 2.2 of 8.3 ms a refresh at 120 Hz')


def test_the_frame_ahead_is_issued_as_libplacebo_issues_it():
    """libplacebo 0023's issue loop: whole passes while a refresh has issued less than what is left over the
    refreshes left; a pass of no time goes with the one before it; the last refresh issues the rest."""
    assert qt.ahead_issue((0.125,) * 8, 5) == pytest.approx([0.25, 0.25, 0.25, 0.125, 0.125])
    assert qt.ahead_issue((1.0,), 5) == pytest.approx([1.0, 0.0, 0.0, 0.0, 0.0])
    assert qt.ahead_issue((0.5, 0.0, 0.5), 2) == pytest.approx([0.5, 0.5])
    # a refresh issues more than its part where a long pass comes after a short one
    assert qt.ahead_issue((0.16, 0.0, 0.39, 0.08, 0.37), 6)[:2] == pytest.approx([0.55, 0.45])
    assert sum(qt.ahead_issue((0.3, 0.1, 0.2, 0.4), 3)) == pytest.approx(1.0)


def test_the_frame_aheads_queue_meets_the_measured_edges():
    """Measured at 24p on 120 Hz with Motion and the frame ahead: late from 27-30 ms with 8 equal passes, 18-24 ms with
    one. The queue without the margin, with a picture of 3 ms, gives 27.0 and 20.7 ms; with it (the lead 2.2
    refreshes kept 10 % under) 26.9 and 19.0 ms."""
    margin = qt.MOTION_MARGIN
    try:
        qt.MOTION_MARGIN = 0.0
        qt._ahead_edge.cache_clear()
        assert qt._ahead_edge(23.976, 120.0, 3.0, 3.0, (0.125,) * 8) == pytest.approx(27.0, abs=0.3)
        assert qt._ahead_edge(23.976, 120.0, 3.0, 3.0, (1.0,)) == pytest.approx(20.7, abs=0.3)
    finally:
        qt.MOTION_MARGIN = margin
        qt._ahead_edge.cache_clear()
    assert qt._ahead_edge(23.976, 120.0, 3.0, 3.0, (0.125,) * 8) == pytest.approx(26.9, abs=0.3)
    assert qt._ahead_edge(23.976, 120.0, 3.0, 3.0, (1.0,)) == pytest.approx(19.0, abs=0.3)
    # a frame shown fewer than two refreshes gives nothing; nor do no passes
    assert qt.ahead_budget(60, 60, 1.0, 1.0, (0.5, 0.5)) is None
    assert qt.ahead_budget(50, 60, 1.0, 1.0, (0.5, 0.5)) is None
    assert qt.ahead_budget(23.976, 120, 1.0, 1.0, ()) is None


def test_the_frame_ahead_bound_holds_the_issue_loop_with_any_passes():
    """Counter-cases to a closed bound: the queue plays the real loop, so at its budget no picture
    is late, and a little over it one is (the lead and keeping pace as motion_budget's)."""
    for passes, n in (((0.5, 0.5, 0.0, 0.0), 2), ((0.16, 0.0, 0.39, 0.08, 0.37), 6), ((0.7, 0.1, 0.1, 0.1), 5)):
        rate = 120.0 / n
        edge = qt._ahead_edge(rate, 120.0, 1.0, 1.5, passes)
        assert edge is not None and 0 < edge <= 1000 / rate
        refresh, lead = 1000 / 120, qt.MOTION_LEAD / (1 + qt.MOTION_MARGIN) * 1000 / 120
        shares = qt.ahead_issue(passes, n)

        def worst(frame):
            gpu = t = 0.0
            late = 0.0
            for f in range(qt.AHEAD_FRAMES):
                for c, share in enumerate(shares):
                    gpu = max(gpu, t) + (1.5 if c == 0 else 1.0)
                    if f >= qt.AHEAD_SETTLED:
                        late = max(late, gpu - t - lead)
                    gpu += share * frame
                    t += refresh
            return late
        assert worst(edge) <= 1e-6
        if edge < 1000 / rate - 0.1:
            assert worst(edge + 0.1) > 0


def test_a_frame_rendered_ahead_spreads_its_chain_over_the_refreshes_before_it():
    """24p on 120 Hz with Motion: rendered ahead, a chain of many passes is issued over the frame's five refreshes
    and keeping pace decides; one pass is issued in one refresh, which the queue still lets run past the next
    picture; never below the budget without it; no passes read: as without it."""
    mean, arrival = 2.0, 2.5
    before = qt.motion_budget(23.976, 120, mean, arrival)
    pace = qt.MOTION_PACE_AHEAD * 1000 / 23.976 / (1 + qt.MOTION_MARGIN) - 120 / 23.976 * mean
    assert qt.motion_budget(23.976, 120, mean, arrival, ahead=(0.125,) * 8) == pytest.approx(pace)
    assert pace == pytest.approx(26.01, abs=0.01)                       # MOTION_PACE_AHEAD 0.95, measured
    assert pace > before + 8
    one = qt.motion_budget(23.976, 120, mean, arrival, ahead=(1.0,))
    assert one == pytest.approx(qt.ahead_budget(23.976, 120, mean, arrival, (1.0,))) and before < one < pace
    assert qt.motion_budget(23.976, 120, mean, arrival, ahead=()) == pytest.approx(before)
    assert qt.budget(23.976, 120, motion=True, between=(mean, arrival), ahead=(0.125,) * 8) == pytest.approx(pace)
    assert qt.budget(23.976, 120, motion=True, between=(mean, arrival)) == pytest.approx(before)
    # Motion's form for frames faster than the refreshes: no refresh between them, nothing spread
    assert qt.motion_budget(50, 60, mean, arrival, ahead=(0.125,) * 8) == pytest.approx(qt.motion_budget(50, 60, mean, arrival))


def test_under_display_sync_without_motion_the_frame_ahead_spreads_up_to_what_was_measured():
    """Without Motion the refreshes between new frames render the output stages only: rendered ahead, the chain
    spreads over them with their renders (`between`) as its pictures, up to SYNC_AHEAD_SEEN of the film frame on
    the render API (no frame late there, its edge not reached; another API: the lowest); never below the lead;
    without passes or those renders read, or a frame shown fewer than two refreshes, the lead."""
    eight, seen = (0.125,) * 8, (0.12, 0.12)                            # the renders measured with no shader there
    vulkan = qt.budget(23.976, 120, sync=True, between=seen, ahead=eight, api='vulkan')
    assert vulkan == pytest.approx(31.28, abs=0.01)                     # 0.75 of the frame: Vulkan's 31.5 ms seen
    for api in ('d3d11', 'opengl', None):                               # Direct3D 11's 27.2 ms; others the lowest
        assert qt.budget(23.976, 120, sync=True, between=seen, ahead=eight, api=api) == pytest.approx(27.11, abs=0.01)
    assert qt.ahead_budget(23.976, 120, *seen, eight) > vulkan > qt.sync_lead(120)
    heavy = qt.budget(23.976, 120, sync=True, between=(1.0, 1.2), ahead=eight, api='vulkan')
    assert heavy == pytest.approx(qt.ahead_budget(23.976, 120, 1.0, 1.2, eight)) and heavy < vulkan   # renders count
    one = qt.budget(23.976, 120, sync=True, between=seen, ahead=(1.0,), api='vulkan')    # one pass: the queue's edge
    assert one == pytest.approx(qt.ahead_budget(23.976, 120, *seen, (1.0,))) and qt.sync_lead(120) < one < vulkan
    assert one == pytest.approx(24.76, abs=0.01)
    for between in (None, 0.0, (0.0, 0.0)):                             # the renders not read: the lead
        assert qt.budget(23.976, 120, sync=True, between=between, ahead=eight, api='vulkan') == pytest.approx(
            qt.sync_lead(120))
    assert qt.budget(23.976, 120, sync=True) == pytest.approx(qt.sync_lead(120))
    assert qt.budget(59.94, 120, sync=True, between=seen, ahead=eight) == pytest.approx(qt.sync_lead(120))
    assert qt.budget(60, 60, sync=True, between=seen, ahead=eight) == pytest.approx(1000 / 60)


def test_a_reading_carries_its_passes_in_order(tmp_path, monkeypatch):
    reading = passes(dbl=2.0, best=0.4, rest=3.0)
    cost = qt.costs(reading)
    times = [p['avg'] for p in reading['fresh']]
    assert cost.passes == qt.pass_shares(times) and sum(cost.passes) == pytest.approx(1.0, abs=1e-3)
    assert len(cost.passes) == len(times) and max(cost.passes) == pytest.approx(3.0 / 5.4, abs=1e-4)
    assert qt.pass_shares([]) == () and qt.pass_shares([0, 0]) == ()
    assert qt._costs({**qt.Costs(5.0)._asdict(), 'passes': [0.25, 0.75]}).passes == (0.25, 0.75)    # the cache's JSON
    assert qt._costs({'frame': 5.0}).passes == ()                     # an entry from before they were kept
    assert qt.timing(20.0, 23.0, 23.976, 2.0, 120, ahead=True) == (
        '20.0 of 23.0 ms per new frame at 23.976 fps, rendered ahead · Motion 2.0 of 8.3 ms a refresh at 120 Hz')
    assert qt.timing(20.0, 33.0, 23.976, synced=True, ahead=True) == (
        '20.0 of 33.0 ms per frame at 23.976 fps, rendered ahead')


def ahead_player(player, monkeypatch):
    play(player, fps=24.0)
    player.display_fps, player._sent_video_sync = 120.0, 'display-resample'
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    player._tier_between = (1.0, 1.2)


def repeated_frames(player, monkeypatch, ahead):
    play(player, fps=24)
    player.display_fps = 120
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    only_ladder_steps(player, 'restore_chroma')
    if ahead:
        player._tier_ahead_line(qt.AHEAD_ON)
        settled(player)


def repeated_reading(player, fresh, redraw=2.1):
    # Eight equal passes. Half of the fresh work can be saved by Restore luma only.
    reply = {'fresh': [{'desc': 'RCA C 0' if i < 4 else 'video', 'avg': fresh * 1e6 / 8}
                       for i in range(8)], 'redraw': [{'desc': 'output', 'avg': redraw * 1e6}]}
    read(player, reply)


def test_a_repeated_frame_rendered_ahead_uses_the_time_before_it_is_shown(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    for redraw in (2, 2.11, 2.1, 2.101):
        repeated_reading(player, 24, redraw)
    assert player.frame_budget() == pytest.approx(25.48, abs=.02)
    assert player.gpu_fit_line().endswith('24.0 of 25.5 ms per frame at 24 fps, rendered ahead')


def test_a_repeated_frame_without_the_frame_ahead_keeps_the_lead(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=False)
    repeated_reading(player, 10, 2)
    repeated_reading(player, 10)
    assert player.frame_budget() == pytest.approx(1000 / 60)
    assert player.tier_cost.frame == pytest.approx(12.1)
    assert 'rendered ahead' not in player.gpu_fit_line()


@pytest.mark.parametrize(('fresh', 'expected'), [(25, ()), (26, ('restore_chroma',))])
def test_fit_keeps_the_picture_until_the_frame_rendered_ahead_runs_late(player, monkeypatch, fresh, expected):
    repeated_frames(player, monkeypatch, ahead=True)
    for redraw in (2, 2.11, 2.1, 2.101, 2.1):
        repeated_reading(player, fresh, redraw)
        if player.tier_steps:
            break
    assert player.tier_steps == expected
    assert not player.tier_drops


@pytest.mark.parametrize('stepped', [False, True], ids=['whole picture', 'after a step'])
@pytest.mark.parametrize('ahead', [True, False], ids=['rendered ahead', 'under the lead'])
def test_a_saved_frame_pays_for_its_refresh_once_when_the_budget_changes(player, monkeypatch, ahead, stepped):
    repeated_frames(player, monkeypatch, ahead=ahead)
    for redraw in (2, 2.11, 2.1, 2.101):
        repeated_reading(player, 10, redraw)
    key = player._tier_key
    saved = qt.cache().get(key)
    assert saved and saved.between == pytest.approx(2.1, abs=.02)
    assert saved.arrival == saved.between
    assert saved.frame == pytest.approx(10 if ahead else 10 + saved.between)
    player._tier_reset()
    player._tier_ahead = not ahead
    seen = []
    decide = player._tier_decide

    def judge(cost, budget, **kwargs):
        seen.append((cost.frame, budget))
        return decide(cost, budget, **kwargs)

    monkeypatch.setattr(player, '_tier_decide', judge)
    if stepped:
        player._tier_step_key = key
        player._tier_judge_stepped(player.frame_budget(), player._tier_rate_key())
    else:
        player._tier_judge_cached(key, player.frame_budget())
    assert seen == [pytest.approx((10 + saved.between, 1000 / 60) if ahead else
                                  (10, player.frame_budget((saved.between, saved.arrival), saved.passes)))]
    if not ahead:
        assert seen[0][1] > 25


@pytest.mark.parametrize('ahead', [False, True], ids=['starts', 'stops'])
def test_the_fit_line_follows_a_change_in_rendering_ahead(player, monkeypatch, ahead):
    repeated_frames(player, monkeypatch, ahead=ahead)
    for redraw in (2, 2.11, 2.1, 2.101):
        repeated_reading(player, 10, redraw)
    player._tier_ahead_line('Next frame ahead: off (a frame mixer)' if ahead else qt.AHEAD_ON)
    line = player.gpu_fit_line()
    if ahead:
        assert '12.1 of 16.7 ms' in line and 'rendered ahead' not in line
    else:
        assert '10.0 of 25.5 ms' in line and line.endswith(', rendered ahead')


def test_a_costly_refresh_keeps_the_frame_under_the_lead_even_when_rendered_ahead(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    for redraw in (5.0, 4.9, 5.1, 5.0):
        repeated_reading(player, 8, redraw)
    assert player.frame_budget() == pytest.approx(1000 / 60)
    assert player.tier_cost.frame == pytest.approx(13)
    assert 'rendered ahead' not in player.gpu_fit_line()


def test_a_frame_stops_counting_as_rendered_ahead_when_display_sync_stops(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    for redraw in (2, 2.11, 2.1, 2.101):
        repeated_reading(player, 10, redraw)
    assert player.frame_budget() > 25
    monkeypatch.setattr(player, 'display_sync_said_off', lambda: True)
    assert not player._tier_ahead_counts()


def test_the_whole_frame_and_its_output_time_use_the_same_reading(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    reply = {'fresh': [{'desc': 'video', 'avg': 1e6}] * 8,
             'redraw': [{'desc': 'output', 'avg': 2.1e6, 'samples': [1e6] * 20}]}
    player._redraw_read({'redraw': []})
    player._redraw_read(reply)
    whole = player._tier_output_cost(reply)
    assert whole.frame == pytest.approx(8) and whole.frame_with_output == pytest.approx(10.1)


def test_an_older_measurement_without_separate_output_times_is_measured_again(tmp_path):
    path = tmp_path / 'gpu-fit.json'
    cache = qt.Cache(path, GPU)
    cache.put('repeated', qt.Costs(25, passes=(.125,) * 8, frame_with_output=27, between=2, arrival=2))
    saved = json.loads(path.read_text(encoding='utf-8'))
    saved['version'] = 4
    for field in ('output_budgeted', 'redraw_sharpen', 'redraw_dither'):
        del saved['entries']['repeated'][field]
    path.write_text(json.dumps(saved), encoding='utf-8')
    assert qt.Cache(path, GPU).get('repeated') is None


def test_motion_keeps_the_time_of_its_pictures_separate_from_the_new_frame(player, monkeypatch):
    motion_on(player, monkeypatch, fps=24, hz=120)
    repeated = with_pictures(passes(dbl=2, rest=3), 2, 4, .2)
    read(player, repeated)
    assert player.tier_cost.frame == pytest.approx(5)
    assert (player.tier_cost.between, player.tier_cost.arrival) == pytest.approx((2, 4))
    assert player.frame_budget() == pytest.approx(qt.motion_budget(24, 120, 2, 4))


def test_a_repeated_frame_uses_the_lead_when_the_refresh_reading_stops_changing(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    for redraw in (2, 2.11, 2.1, 2.101):
        repeated_reading(player, 10, redraw)
    assert player.frame_budget() > 25
    player._redraw_seen = (player._redraw_seen[0], time.monotonic() - 1)
    repeated_reading(player, 10, 2.101)
    assert player.tier_cost.between == 0 and player.frame_budget() == pytest.approx(1000 / 60)


@pytest.mark.parametrize(('redraw', 'budget'), [(3.7, 17.484848), (4.2, 14.984848)])
def test_fit_keeps_a_frame_that_fits_in_the_time_left_before_it_is_shown(player, monkeypatch, redraw, budget):
    repeated_frames(player, monkeypatch, ahead=True)
    for ms in (redraw, redraw + .01, redraw, redraw + .001, redraw):
        repeated_reading(player, 14, ms)
    assert player.tier_steps == ()
    assert player.tier_cost.frame == pytest.approx(14)
    assert player.frame_budget() == pytest.approx(budget)
    assert player.gpu_fit_line().endswith(', rendered ahead')


@pytest.mark.parametrize(('first', 'second', 'frame', 'limit', 'ahead'), [
    ((15, 5.05), (32, .3), 20.05, 1000 / 60, False),
    ((17, 5.05), (29, .3), 29, 27.083333, True),
    ((12.05, 4.8), (12.15, 4.9), 12.05, 11.984848, True),
])
def test_two_late_frames_use_the_reading_closer_to_fitting(player, monkeypatch, first, second, frame, limit, ahead):
    repeated_frames(player, monkeypatch, ahead=True)
    for ms in (5.1, 5.0, 5.1, 5.0):
        repeated_reading(player, 8, ms)
    repeated_reading(player, *first)
    assert player._tier_misses == 1
    repeated_reading(player, *second)
    assert player.tier_steps == ('restore_chroma',)
    line = player.gpu_fit_line()
    assert f'{frame:.1f} of {limit:.1f} ms' in line
    assert ('rendered ahead' in line) is ahead


@pytest.mark.parametrize(('fresh', 'redraw', 'expected'), [(27.5, .7, ()), (24, 2.9, ('dither10',))])
def test_fit_reduces_dither_only_when_the_cheaper_refresh_makes_the_frame_fit(player, monkeypatch,
                                                                              fresh, redraw, expected):
    repeated_frames(player, monkeypatch, ahead=True)
    only_ladder_steps(player, 'dither10', 'restore_chroma')
    reply = {'fresh': [{'desc': 'video', 'avg': fresh * 1e6 / 8}] * 8,
             'redraw': [{'desc': 'output', 'avg': (redraw - .6) * 1e6},
                        {'desc': 'luxacris dither (error diffusion, 10-bit)', 'avg': .6e6}]}
    player._redraw_read({'redraw': []})
    player._redraw_read(reply)
    cost = player._tier_costs(reply, newest=40)
    budget = player.frame_budget((cost.between, cost.arrival), cost.passes)
    decision, _ = player._tier_decide(cost, budget)
    assert decision.steps == expected
    assert decision.fits is bool(expected)
    if expected:
        after = player.frame_budget((redraw - .6 * 1.85,) * 2, cost.passes)
        assert decision.frame == pytest.approx(fresh - (after - budget))


def test_fit_keeps_sharpen_when_removing_it_gives_the_frame_no_more_time(player, monkeypatch):
    play(player, fps=24)
    player.gpu_context = 'winvk'
    player.display_fps = 120
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    player.set_picture({'sharpen': True, 'sharpener': 'Medium', 'motion': 'Off'})
    player.set_display_setup(output_range='limited')
    only_ladder_steps(player, 'sharpen')
    player._tier_ahead_line(qt.AHEAD_ON)
    settled(player)
    fresh = [{'desc': 'video', 'avg': 31.5e6 / 8}] * 8
    for ms in (.29, .30, .31, .30, .31):
        reply = {'fresh': fresh, 'redraw': [
            {'desc': 'luxacris sharpen (medium)', 'avg': ms * 1e6},
            {'desc': 'frame mixing', 'avg': .20e6},
        ]}
        read(player, reply)
        if player.tier_steps:
            break
    budget_without_sharpen = qt.budget(24, 120, between=.2, sync=True, ahead=(.125,) * 8, api='vulkan')
    assert budget_without_sharpen == pytest.approx(31.25)
    step_message = next((line for line in player.notes if 'Sharpen off (measured:' in line), None)
    assert not player.tier_steps, (player.tier_steps, step_message)


def test_two_cheaper_output_stages_share_the_time_available_before_the_frame(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    reply = {'fresh': [{'desc': 'video', 'avg': 3e6}] * 8,
             'redraw': [{'desc': 'luxacris sharpen (medium)', 'avg': .9e6},
                        {'desc': 'luxacris dither (error diffusion, 10-bit)', 'avg': .8e6},
                        {'desc': 'output', 'avg': 1.1e6}]}
    player._tier_wants['sharpen'] = 'sharpen.glsl'
    player._redraw_read({'redraw': []})
    player._redraw_read(reply)
    cost = player._tier_costs(reply, newest=40)
    stages, output = player._tier_projection(cost)
    before = player.frame_budget((cost.between, cost.arrival), cost.passes)
    # Either saving gives more time, but together the two reach the same 27.08 ms ceiling.
    one = qt.predict(stages, ('sharpen',), output=output)
    other = qt.predict(stages, ('dither10',), output=output)
    both = qt.predict(stages, ('sharpen', 'dither10'), output=output)
    assert both == pytest.approx(24 - (27.083333 - before))
    assert both > one + other - 24


def test_a_cache_step_for_the_lead_gives_back_picture_when_its_fresh_work_fits(player, monkeypatch):
    play(player, fps=24)
    player.gpu_context = 'winvk'
    player.display_fps = 120
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    only_ladder_steps(player, 'restore_chroma')
    player.apply_picture()
    # A new mpv's cache lookup runs before libplacebo reports that it renders ahead.
    fresh = [{'desc': 'RCA C 0' if i < 4 else 'video', 'avg': 30.9e6 / 8}
             for i in range(8)]
    reply = {'fresh': fresh, 'redraw': [{'desc': 'frame mixing', 'avg': .5e6}]}
    player._redraw_read({'redraw': []})
    player._redraw_read(reply)
    cost = player._tier_costs(reply, newest=80)
    assert cost.frame == pytest.approx(31.4)
    assert qt.cache().put(player._tier_key, cost)
    assert player._tier_judge_cached(player._tier_key, player.frame_budget())
    player.apply_picture()
    assert player.tier_steps == ('restore_chroma',)
    player._tier_ahead_line(qt.AHEAD_ON)
    settled(player)
    for ms in (.47, .48, .5, .51, .5):
        # Ample remaining pass layout on this chain even after the step.
        read(player, {'fresh': [{'desc': 'video', 'avg': 14e6 / 8}] * 8,
                      'redraw': [{'desc': 'frame mixing', 'avg': ms * 1e6}]})
    assert player.frame_budget() == pytest.approx(31.25)
    assert not player.tier_steps, (player.tier_steps, player._tier_taken, player.notes[-8:])


def refresh_with_double(ms, output_name='frame mixing'):
    return {'fresh': [{'desc': 'DBL L0' if i < 2 else 'video', 'avg': 1e6} for i in range(8)],
            'redraw': [{'desc': output_name, 'avg': ms * 1e6}]}


@needs_double
def test_rescale_and_playback_info_show_the_same_frame_time(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    for ms in (1.6, 1.7, 1.8, 1.9):
        read(player, refresh_with_double(ms))
    assert player.frame_budget() > qt.sync_lead(120)
    assert player.tier_cost.frame == pytest.approx(8)
    monkeypatch.setattr(player, '_tier_measurable', lambda: True)
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0.0: 40)
    player._info_passes(refresh_with_double(2.0))
    assert player.info_gpu_ms == pytest.approx(8)
    assert player.doubler_cost.frame == pytest.approx(8)


def test_the_fit_line_omits_your_shaders_when_only_the_refresh_uses_them(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    use_your_shaders(player, Path(__file__).parent / 'fixtures/user_shaders/output_tint.glsl',
                     placement='output')
    running, = player.your_shaders.running()
    name, = running.shader.descriptions()
    for ms in (1.6, 1.7, 1.8, 1.9):
        read(player, refresh_with_double(ms, name))
    assert player.frame_budget() > qt.sync_lead(120)
    assert player.your_shaders.cost_ms == 0.0
    assert "your shaders" not in player.gpu_fit_line()


def test_an_early_reply_keeps_the_output_shader_share(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    use_your_shaders(player, Path(__file__).parent / 'fixtures/user_shaders/output_tint.glsl', placement='output')
    running, = player.your_shaders.running()
    name, = running.shader.descriptions()
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 8)
    for ms in (1.6, 1.7, 1.8, 1.9):
        player._info_passes(refresh_with_double(ms, name))
    assert player.tier_cost.output_budgeted and player.your_shaders.cost_ms == 0
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 1)
    player._info_passes(refresh_with_double(2, name))
    assert player.your_shaders.cost_ms == 0, player.gpu_fit_line()



def test_undo_after_whole_chain_cache_uses_steps_that_were_already_taken(player, monkeypatch):
    play(player, fps=24)
    player.gpu_context = 'winvk'
    player.display_fps = 120
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    only_ladder_steps(player, 'restore_chroma', 'restore')
    player.apply_picture()
    player.tier_steps = ('restore_chroma',)
    full = qt.Costs(38.5, restore=26, restore_chroma=8, between=.5, arrival=.5,
                    frame_with_output=38.5, passes=(.125,) * 8)
    assert qt.cache().put(player._tier_key, full)
    assert player._tier_judge_cached(player._tier_key, player.frame_budget())
    assert set(player.tier_steps) == {'restore_chroma', 'restore'}
    player._tier_ahead = True
    assert player._tier_undo(31.25), (player._tier_taken, player.notes[-5:])
    assert player.tier_steps == ('restore_chroma',)


def test_step_up_ranks_each_late_reading_with_the_margin(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    monkeypatch.setattr(player, '_tier_up_store', lambda cost, again: None)
    monkeypatch.setattr(player, 'apply_picture', lambda: None)
    failures = []
    monkeypatch.setattr(player, '_tier_up_end', failures.append)
    first = qt.Costs(20)
    second = qt.Costs(22)
    # Without margin, the second overrun is smaller (-3.8 v -3.5). With the 20% margin
    # the first is nearer the limit (0.5 v 0.6).
    assert not player._tier_up_measured(first, 23.5)
    assert player._tier_up_measured(second, 25.8)
    assert len(failures) == 1 and '20.0 of 23.5 ms' in failures[0], failures


@needs_double
def test_rescale_reports_double_from_the_same_samples_as_its_whole_frame(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 8)
    for ms in (1.5, 1.6, 1.7, 1.8):
        reply = refresh_with_double(ms)
        for entry in reply['fresh'][:2]:
            entry['samples'] = [8e6] * 248 + [1e6] * 8
            entry['avg'] = sum(entry['samples']) / len(entry['samples'])
        player._info_passes(reply)
    assert player.info_gpu_ms == player.doubler_cost.frame == pytest.approx(8)
    assert player.tier_cost.double == pytest.approx(2)
    assert player.doubler_cost.doubler == pytest.approx(2), player.doubler_cost


def test_undo_uses_the_new_output_render_count(player, monkeypatch):
    play(player, fps=40)
    player.gpu_context = 'winvk'
    player.display_fps = 120
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    only_ladder_steps(player, 'restore_chroma')
    player.apply_picture()
    player._tier_ahead = True
    full = qt.Costs(24.3, restore=12, restore_chroma=10, between=2, arrival=2,
                    frame_with_output=24.3, passes=(.125,) * 8)
    assert qt.cache().put(player._tier_key, full)
    assert player._tier_judge_cached(player._tier_key, player.frame_budget())
    assert player.tier_steps == ('restore_chroma',)
    # A move to the 60 Hz display. At 40 fps, a new frame now pays 1.5 output renders.
    player.display_fps = 60
    assert player.frame_budget() == 25.0 and player._output_renders() == pytest.approx(1.5)
    assert not player._output_direct()

    passes = {'fresh': [{'desc': 'RCA C 0', 'avg': 10e6}, {'desc': 'video', 'avg': 12.3e6}],
              'redraw': [{'desc': 'output', 'avg': 2e6}]}
    expected = qt.costs(passes, per_frame=player._output_renders())
    assert expected.frame == pytest.approx(25.3)
    assert not player._tier_undo(player.frame_budget()), (expected.frame, player.tier_steps, player.notes[-4:])


@pytest.mark.parametrize(('fps', 'speed'), [(24, .5), (24, 1), (15, 1), (18, 1)])
def test_playback_info_keeps_gpu_time_between_one_second_readings(player, monkeypatch, fps, speed):
    from luxacris.app import PlayerWindow
    monkeypatch.setattr(PlayerWindow, '_tier_newest', PlayerWindow.TIER_NEWEST)
    play(player, fps=fps)
    monkeypatch.setattr(player, 'playback_speed', lambda: speed)
    player.info_visible = True
    start = time.monotonic() - 20
    player._tier_since = start - 60
    for second in range(5):
        player._info_passes(passes(dbl=4, ry=1, rc=1, rest=2), asked=start + second)
        assert player.info_gpu_ms == pytest.approx(8)


def test_playback_info_clears_gpu_time_when_a_poll_has_no_timers(player, monkeypatch):
    play(player, fps=24)
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 8)
    player._info_passes(passes(dbl=4, rest=2))
    assert player.info_gpu_ms == pytest.approx(6)
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 1)
    player._info_passes({})
    assert player.info_gpu_ms is None


@needs_double
@pytest.mark.parametrize(('fps', 'ahead', 'fresh', 'limit'), [
    (24, False, 18, 16.7), (24, True, 30, 25.9), (42, False, 15.3, 16.7)])
def test_upscaling_shows_the_limit_that_made_the_frame_late(player, monkeypatch, fps, ahead, fresh, limit):
    play(player, fps=fps)
    player.display_fps = 120
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    player.gpu_fit.setCurrentText('Keep my choices')
    if ahead:
        player._tier_ahead_line(qt.AHEAD_ON)
        settled(player)
    for ms in (2, 2.01, 2, 2.01, 2, 2.01):
        reply = refresh_with_double(ms)
        for part in reply['fresh']:
            part['avg'] = fresh * 1e6 / 8
        read(player, reply)
    stages = player.picture_stages()
    line = stages['upscaling'].line
    assert 'frames drop' in stages['rescale'].value
    assert f'of {limit:.1f} ms' in player.gpu_fit_line()
    assert f'whole frame {player.tier_cost.frame:.1f} of {limit:.1f} ms' in line
    assert (', rendered ahead' in line) is ahead
    assert 'frames drop' in line


@needs_double
def test_upscaling_shows_new_frames_while_motion_runs(player, monkeypatch):
    motion_on(player, monkeypatch, fps=24, hz=120)
    for ms in (2, 2.01, 2, 2.01):
        read(player, with_pictures(passes(dbl=4, rest=2), ms, 4, .2))
    assert f'of {player.frame_budget():.1f} ms per new frame at 24 fps' in player.picture_stages()['upscaling'].line


def test_undo_waits_when_the_displays_rate_is_unknown(player, monkeypatch):
    play(player, fps=40)
    player.display_fps = 120
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    only_ladder_steps(player, 'restore_chroma')
    player.apply_picture()
    measured = qt.Costs(23.5, restore=12, restore_chroma=10, between=2, arrival=2,
                        frame_with_output=23.5, passes=(.125,) * 8)
    assert qt.cache().put(player._tier_key, measured)
    assert player._tier_judge_cached(player._tier_key, player.frame_budget())
    player.display_fps = None
    assert player._output_renders() is None
    assert not player._tier_undo(player.frame_budget())
    assert player.tier_steps == ('restore_chroma',)


def test_a_small_gain_over_the_lead_gives_back_a_step_when_the_frame_fits(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=False)
    player.apply_picture()
    measured = qt.Costs(20.3, restore=12, restore_chroma=8, between=3.8, arrival=3.8,
                        frame_with_output=20.3, passes=(.125,) * 8)
    assert qt.cache().put(player._tier_key, measured)
    assert player._tier_judge_cached(player._tier_key, player.frame_budget())
    assert player.tier_steps == ('restore_chroma',)
    player._tier_ahead = True
    assert player._tier_undo(16.984848)
    assert player.tier_steps == ()


def test_fit_keeps_a_shader_with_sharpens_pass_name_when_sharpen_is_off(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    only_ladder_steps(player, 'sharpen')
    reply = {'fresh': [{'desc': 'video', 'avg': 24e6 / 8}] * 8,
             'redraw': [{'desc': 'output', 'avg': 1.3e6},
                        {'desc': 'luxacris sharpen (medium)', 'avg': 1.6e6}]}
    player._redraw_read({'redraw': []})
    player._redraw_read(reply)
    cost = player._tier_costs(reply, newest=40)
    limit = player.frame_budget((cost.between, cost.arrival), cost.passes)
    assert not player._tier_wants.get('sharpen') and limit < cost.frame
    assert cost.sharpen == 0 and cost.redraw_sharpen == pytest.approx(1.6)
    decision, _ = player._tier_decide(cost, limit)
    assert not decision.fits and not decision.steps


def test_without_rendering_ahead_dither_saves_one_output_render(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=False)
    only_ladder_steps(player, 'dither10')
    reply = {'fresh': [{'desc': 'video', 'avg': 16.2e6 / 8}] * 8,
             'redraw': [{'desc': 'output', 'avg': .1e6},
                        {'desc': 'luxacris dither (error diffusion, 10-bit)', 'avg': .6e6}]}
    player._redraw_read({'redraw': []})
    player._redraw_read(reply)
    cost = player._tier_costs(reply, newest=40)
    decision, _ = player._tier_decide(cost, player.frame_budget())
    assert decision.steps == ('dither10',) and decision.fits
    assert decision.frame == pytest.approx(16.9 - .7 * 0.80)


def test_your_shader_share_counts_only_frames_in_the_current_fit_reading(player, monkeypatch):
    from luxacris.app import PlayerWindow
    monkeypatch.setattr(PlayerWindow, '_tier_newest', PlayerWindow.TIER_NEWEST)
    repeated_frames(player, monkeypatch, ahead=True)
    use_your_shaders(player, Path(__file__).parent / 'fixtures/user_shaders/tint.glsl', placement='source')
    running, = player.your_shaders.running()
    name, = running.shader.descriptions()
    start = time.monotonic() + 2
    player._tier_since = start - 60
    for i, ms in enumerate((1.5, 1.6, 1.7, 1.8)):
        reply = refresh_with_double(ms)
        player._info_passes(reply, asked=start + i)
    assert player.tier_cost.output_budgeted
    asked = start + 4.1
    newest = player._tier_newest(asked, player._tier_counted_at)
    assert qt.MIN_SAMPLES <= newest < player._tier_newest(asked, player.your_shaders.counted_at)
    samples = [4e6] * (qt.SAMPLES - newest) + [1e6] * newest
    reply = refresh_with_double(1.9)
    reply['fresh'][-1] = dict(desc=name, avg=sum(samples) / len(samples), samples=samples)
    player._info_passes(reply, asked=asked)
    assert player.your_shaders.cost_ms == pytest.approx(1)


@needs_double
def test_rescale_keeps_the_last_whole_frame_between_readings(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 8)
    for ms in (1.5, 1.6, 1.7, 1.8):
        player._info_passes(refresh_with_double(ms))
    assert player.doubler_cost.frame == pytest.approx(8)
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 1)
    early = refresh_with_double(2)
    early['fresh'][0]['avg'] = 20e6
    player._info_passes(early)
    assert player.doubler_cost.frame == pytest.approx(8)


def test_shader_share_uses_the_same_recent_output_as_fit(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    use_your_shaders(player, Path(__file__).parent / 'fixtures/user_shaders/output_tint.glsl',
                     placement='output')
    running, = player.your_shaders.running()
    name, = running.shader.descriptions()
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 8)

    for recent_ms in (.21, .22, .23, .24):
        samples = [5e6] * 248 + [recent_ms * 1e6] * 8
        data = refresh_with_double(sum(samples) / len(samples) / 1e6, name)
        data['redraw'][0]['samples'] = samples
        player._info_passes(data)
    assert player.tier_cost.frame == pytest.approx(8)
    assert player.frame_budget() > qt.sync_lead(120)
    assert player.info_gpu_ms == pytest.approx(8)
    assert player.your_shaders.cost_ms == 0.0, (player.your_shaders.cost_ms, player.gpu_fit_line())


def settled(player):
    """The frame-ahead state has held AHEAD_SETTLE_MS: its timer fires."""
    timer = player._tier_ahead_timer
    assert timer.isActive() and timer.isSingleShot() and timer.interval() == qt.AHEAD_SETTLE_MS
    assert qt.AHEAD_SETTLE_MS >= 2 * 94          # over twice the longest flip measured on screen (0.094 s)
    timer.stop()
    timer.timeout.emit()


def test_the_first_frame_ahead_reading_starts_a_new_count(player, monkeypatch):
    ahead_player(player, monkeypatch)
    player.gpu_fit.setCurrentText('Keep my choices')
    player._tier_ahead_line('Next frame ahead: on')
    settled(player)
    player._tier_reading(qt.Costs(20, between=.12, arrival=.12))
    assert player._tier_misses == 1 and player.frame_budget() < 20

    slow = qt.Costs(29, between=.12, arrival=.12, passes=(.125,) * 8)
    player._tier_reading(slow)
    assert 20 < player.frame_budget() < slow.frame
    assert player._tier_misses == 0 and player.tier_cost is None
    player._tier_reading(slow)
    assert not player.tier_drops and player._tier_misses == 1
    first_budget = player.frame_budget()
    player._tier_reading(slow._replace(passes=(.95, .05)))
    assert player.frame_budget() != first_budget
    assert player.tier_drops and player._tier_misses == 2


@pytest.mark.parametrize('passless_first', [False, True], ids=['passes known', 'fallback first'])
def test_the_first_frame_ahead_reading_without_sharpen_keeps_the_live_drop_warning(player, monkeypatch, passless_first):
    ahead_player(player, monkeypatch)
    player.set_picture({'rescale': False, 'sharpen': True, 'sharpener': 'Medium'})
    only_ladder_steps(player, 'sharpen')
    player.presets.command({'op': 'nothing', 'nothing': 'most'})
    player._tier_ahead_line('Next frame ahead: on')
    settled(player)
    slow = qt.Costs(38, sharpen=6, between=.12, arrival=.12, passes=(.125,) * 8)
    player._tier_reading(slow)     # the first known layout establishes the budget
    player._tier_reading(slow)
    player._tier_reading(slow)
    assert player.tier_steps == ('sharpen',) and not player.tier_cached and player.tier_drops
    assert player._tier_ahead_passes() == ()
    lighter = qt.Costs(32, between=.12, arrival=.12, passes=(.25,) * 4)
    player._tier_reading(lighter._replace(passes=()) if passless_first else lighter)
    assert player._tier_misses == 1
    assert player.tier_drops and 'frames drop' in player._gpu_fit_value()
    if passless_first:
        assert player.frame_budget() < 20
        player._tier_reading(lighter)
        assert 20 < player.frame_budget() < lighter.frame
        assert player._tier_misses == 1 and not player.tier_drops
        player._tier_reading(lighter)
        assert player.tier_drops


def test_stopping_the_frame_ahead_starts_a_new_count_before_its_passes_are_known(player, monkeypatch):
    ahead_player(player, monkeypatch)
    player.gpu_fit.setCurrentText('Keep my choices')
    player._tier_ahead_line('Next frame ahead: on')
    settled(player)
    slow = qt.Costs(29, between=.12, arrival=.12)
    player._tier_reading(slow)
    player._tier_reading(slow)
    assert player.tier_drops
    player._tier_ahead_line('Next frame ahead: off (a frame mixer)')
    settled(player)
    assert not player.tier_drops and player._tier_misses == 0 and player.tier_cost is None


def test_libplacebos_line_turns_the_frame_ahead_on_and_off(player, monkeypatch):
    """libplacebo says when it starts and stops rendering the next frame ahead; the reasons that hold for a moment
    (a pause, the file's end) keep the state, others turn it off ("missing or not plain" too: for good with a
    hardware-decoded file and a plane hook reading the next frame); it counts only under display sync and once
    the passes are read; a change of the budget's kind judges the rate again once it has held."""
    ahead_player(player, monkeypatch)
    player._tier_rate_budget = player._tier_rate_key()
    restarts = []
    monkeypatch.setattr(player, '_tier_rendering_again', lambda: restarts.append(player._tier_ahead))
    player._tier_ahead_line('Next frame ahead: on')
    assert player._tier_ahead and player._tier_ahead_passes() == ()
    assert restarts == [] and player._tier_rate_budget == player._tier_rate_key()     # no passes read yet
    player._tier_passes = (0.125,) * 8
    assert player._tier_ahead_passes() == (0.125,) * 8
    assert player.frame_budget() == pytest.approx(27.08, abs=0.01)     # without Motion: spread, as far as seen
    monkeypatch.setattr(player, 'render_api', lambda: 'vulkan')
    assert player.frame_budget() == pytest.approx(30.98, abs=0.01)     # keeping pace with 1.0 ms refreshes
    assert player._tier_ahead_counts() and not player._sync_lead_binds()
    assert player._tier_timing(20.0, player.frame_budget()) == '20.0 of 31.0 ms per frame at 24 fps, rendered ahead'
    assert player._output_renders() == 1.0 and not player._output_direct()     # the budget counts them itself
    for held in ('Next frame ahead: off (not asked)', 'Next frame ahead: off (no next frame linked)',
                 'Shader compile took 12 ms'):
        player._tier_ahead_line(held)
        assert player._tier_ahead
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'audio')         # only under display sync
    assert player._tier_ahead_passes() is None
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    player._tier_rate_budget = player._tier_rate_key()
    player._tier_ahead_line('Next frame ahead: off (a frame the hooks read after it is missing or not plain)')
    assert not player._tier_ahead and restarts == []                        # the budget follows at once
    settled(player)
    assert restarts == [False]                                               # the readings once it has held
    player._tier_ahead_line('Next frame ahead: off (a frame mixer)')
    assert restarts == [False] and not player._tier_ahead_timer.isActive()  # no change, no restart
    player._tier_ahead_line('Next frame ahead: on')
    player._tier_output_ahead = True        # a shader of the chain reads frames ahead at the output stage
    assert player._tier_ahead_passes() is None


def test_a_frame_ahead_flip_that_comes_back_restarts_no_reading(player, monkeypatch):
    """At each seam of a looped clip (the first measurement's) libplacebo says the frame ahead is off (a frame
    without a signature) and on again within 0.1 s (on screen, Sync to the display on the Windows HDR desktop): restarting
    Fit's readings there would keep two readings over the frame budget from ever coming in a row. The readings start again once a change has held AHEAD_SETTLE_MS; a reading
    meanwhile is not judged (at the budget without the frame ahead it would count over)."""
    ahead_player(player, monkeypatch)
    monkeypatch.setattr(player, '_tier_measurable', lambda: True)
    player._tier_ahead, player._tier_passes = True, (0.125,) * 8
    player._tier_rate_budget = player._tier_rate_key()
    restarts, stored = [], []
    monkeypatch.setattr(player, '_tier_rendering_again', lambda: restarts.append(player._tier_ahead))
    monkeypatch.setattr(player, '_tier_store', lambda cost, again=False: stored.append(again))
    budget = player.frame_budget()
    over = qt.Costs(budget + 1.0, between=1.0, arrival=1.2, passes=(0.125,) * 8)
    assert player._tier_reading(over) is False and player._tier_misses == 1
    player._tier_ahead_line('Next frame ahead: off (no next frame linked)')        # the clip's end: held
    player._tier_ahead_line('Next frame ahead: off (a frame without a signature)')  # its start again
    assert not player._tier_ahead and player.frame_budget() < budget             # the budget follows at once
    assert player._tier_reading(over) is False                                   # meanwhile: not judged
    assert player._tier_misses == 1 and player._tier_outcomes.get('as the frame budget changed') == 1
    player._tier_ahead_line('Next frame ahead: on')                               # 0.06 s later (on screen)
    assert player._tier_ahead_timer.isActive() and player.frame_budget() == budget
    player._tier_reading(over)                       # the second over the budget in a row: the whole chain stored
    assert stored == [True] and player._tier_outcomes.get('over the frame budget') == 2
    settled(player)
    assert restarts == []                                                        # nothing changed: no restart

    class Timer:
        starts, active = 0, False

        def start(self):
            self.starts, self.active = self.starts + 1, True

        def isActive(self):
            return self.active
    timer = Timer()
    monkeypatch.setattr(player, '_tier_ahead_timer', timer)
    for line in ('off (a frame mixer)', 'on', 'off (a frame mixer)'):            # within the settle time
        player._tier_ahead_line(f'Next frame ahead: {line}')
    assert timer.starts == 3                       # each change holds from itself: the last is judged once it has


def test_a_shader_reading_frames_ahead_at_the_output_stage_is_found(player, tmp_path):
    """mpv asks for no frame rendered ahead where a shader reads NEXT_OUTPUT to NEXT3_OUTPUT, and libplacebo
    says nothing then: the player finds it in the chain it sends."""
    from luxacris import player_motion
    plane = tmp_path / 'plane.glsl'
    plane.write_text('//!HOOK LUMA\n//!BIND HOOKED\n//!BIND NEXT_LUMA\n', encoding='utf-8')
    output = tmp_path / 'output.glsl'
    output.write_text('//!HOOK OUTPUT\n//!BIND HOOKED\n//!BIND NEXT2_OUTPUT\n', encoding='utf-8')
    assert not player_motion.reads_output_ahead(str(plane))
    assert player_motion.reads_output_ahead(str(output))
    assert not player_motion.reads_output_ahead(str(tmp_path / 'none.glsl'))


def test_with_motion_the_frame_ahead_sets_the_budget_and_the_line(player, monkeypatch):
    """With Motion asked, rendered ahead with the passes read: the frame ahead's budget and ', rendered ahead'."""
    ahead_player(player, monkeypatch)
    monkeypatch.setattr(player, '_motion_asked', lambda: True)
    player._tier_between = (2.0, 2.5)
    before = player.frame_budget()
    player._tier_ahead, player._tier_passes = True, (0.125,) * 8
    pace = qt.MOTION_PACE_AHEAD * 1000 / 24 / (1 + qt.MOTION_MARGIN) - 5 * 2.0
    assert player.frame_budget() == pytest.approx(pace) and pace > before + 8
    assert player._tier_ahead_counts() and not player._sync_lead_binds()
    assert ', rendered ahead' in player._tier_timing(20.0, pace, (2.0, 2.5))


def test_libplacebos_log_line_reaches_the_budget(player, monkeypatch):
    """player_events hands libplacebo's lines below warn to _tier_ahead_line; a new mpv says it anew."""
    seen = []
    monkeypatch.setattr(player, '_tier_ahead_line', seen.append)
    player._event({'event': 'log-message', 'prefix': 'libplacebo', 'level': 'info',
                              'text': 'Next frame ahead: on\n'})
    assert seen and seen[0].startswith(qt.AHEAD_ON)


def test_the_first_reading_of_the_passes_judges_the_rate_again(player, monkeypatch):
    """Rendered ahead, the budget by the passes is known only with the first reading: the rate is judged again
    (steps taken for the budget without it may be undone); later readings do not."""
    ahead_player(player, monkeypatch)
    player._tier_ahead = True
    player._tier_rate_budget = player._tier_rate_key()
    restarts = []
    monkeypatch.setattr(player, '_tier_rate_changed', lambda: restarts.append(player._tier_passes))
    monkeypatch.setattr(player, '_tier_measurable', lambda: True)
    cost = qt.Costs(20.0, passes=(0.5, 0.5))
    assert player._tier_reading(cost) is False and restarts == [(0.5, 0.5)]
    player._tier_rate_budget = player._tier_rate_key()
    player._tier_reading(cost._replace(passes=(0.4, 0.6)))
    assert restarts == [(0.5, 0.5)] and player._tier_passes == (0.4, 0.6)


def test_a_cached_reading_gives_its_passes_until_this_files_are_read(player, monkeypatch):
    ahead_player(player, monkeypatch)
    cached = qt.Costs(20.0, passes=(0.5, 0.5))
    assert player._cached_passes(cached) is None                             # not rendered ahead
    player._tier_ahead = True
    assert player._cached_passes(cached) == (0.5, 0.5)
    assert player._cached_passes(qt.Costs(20.0)) is None                      # an entry from before they were kept
    player._tier_passes = (0.25, 0.75)
    assert player._cached_passes(cached) is None                             # this file's reading decides


def motion_on(player, monkeypatch, fps=23.976, hz=120.0):
    """Motion runs for this file (its shader kept out: the chain's other stages are what Fit to this GPU steps)."""
    import luxacris.app as app
    without_stream(player)
    monkeypatch.setattr('luxacris.player_picture.with_motion', lambda props, moving: props)
    state = {'status': 'On'}
    monkeypatch.setattr(player, '_motion_setting', lambda bypass: (
        ('motion.glsl', 'On') if state['status'] == 'On' else (None, state['status'])))
    monkeypatch.setattr(player, '_motion_level', lambda: 'smooth')     # the level it runs at (Off runs none)
    play(player, fps=fps)
    player.display_fps = hz
    player.apply_picture()
    assert player.motion_running
    return state


@needs_double
def test_a_new_frame_longer_than_a_refresh_keeps_the_chain_with_motion(player, monkeypatch):
    """With Motion a 9.5 ms new frame at 120 Hz keeps Double: the new frame has the film frame's time, the
    refreshes' pictures in it, and the refresh where it arrives may take MOTION_LEAD refreshes (12.6 ms here)."""
    motion_on(player, monkeypatch)
    reply = with_pictures(passes(dbl=6.0, ry=0.25, rc=0.25, rest=3.0), 2.2, 4.1, 0.2)
    for _ in range(3):
        read(player, reply)
    budget = qt.motion_budget(23.976, 120, 2.2, 4.1)
    assert 9.5 < budget, budget
    assert player.tier_steps == () and not player.tier_drops
    assert player._tier_between == pytest.approx((2.2, 4.1), abs=0.01)
    assert player.frame_budget() == pytest.approx(budget, abs=0.01) and player.frame_rate() == pytest.approx(23.976)
    line = player.gpu_fit_line()
    assert line.startswith('Everything runs · 9.5 of ') and line.endswith(
        ' ms per new frame at 23.976 fps · Motion 2.2 of 8.3 ms a refresh at 120 Hz'), line
    # a frame over it steps down, said with the same timing
    slow = with_pictures(passes(dbl=12.0, ry=0.25, rc=0.25, rest=3.0), 2.2, 4.1, 0.2)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('double',)
    assert any('per new frame at 23.976 fps · Motion' in n for n in player.notes), player.notes


def stepped_motion(player, monkeypatch, level='smooth', fps=23.976, hz=120.0):
    """Motion's Partial or Smooth runs with its pictures-a-second steps (PlayerWindow.motion_plan), its shader kept
    out; the shader's name says whether it is stepped, as the real one's does (the step itself is an option)."""
    def setting(bypass=False):
        plan = player.motion_plan(level, (3840, 2160), player.display_fps, player.filtered_fps(), 1.0)
        player.motion_key, player.motion_runs = (3840, 2160, 'sdr'), plan
        if plan.off:
            player.motion_runs = None
            return None, plan.off
        stepped = plan.step is not None and plan.step.every > 1
        return ('motion-stepped.glsl' if stepped else 'motion.glsl'), 'On'
    motion_on(player, monkeypatch, fps=fps, hz=hz)
    monkeypatch.setattr(player, '_motion_level', lambda: level)
    monkeypatch.setattr(player, '_motion_setting', setting)
    player.apply_picture()


SLOW = with_pictures(passes(dbl=12.0, ry=0.25, rc=0.25, rest=3.0), 2.2, 4.1, 0.2)


@needs_double
@pytest.mark.parametrize('level', ['smooth', 'partial'])
def test_fit_lowers_motions_rate_first_down_to_36_fps_then_steps_the_chain(player, monkeypatch, level):
    """While Partial or Smooth runs, a frame over the budget lowers Motion's pictures a second first (120, 60,
    40 on 120 Hz for 23.976 fps: the steps at or above MOTION_FLOOR), each said with the timing and measured again
    from three new probes; only at the lowest does Fit step the chain."""
    stepped_motion(player, monkeypatch, level)
    name = {'smooth': 'Smooth', 'partial': 'Partial'}[level]
    assert player.motion_runs.step.rate == pytest.approx(120.0)
    for rate, then in ((120.0, 60.0), (60.0, 40.0)):
        player._cost_samples = 5
        read(player, SLOW)
        read(player, SLOW)
        assert player.tier_steps == () and player.motion_fit[4] == pytest.approx(then) and player.motion_slow is None
        assert player.motion_runs.step.rate == pytest.approx(then)
        assert any(f'Fit to this GPU: {name} at {then:g} fps in place of {rate:g} fps (measured: whole frame '
                   in n and 'per new frame at 23.976 fps · Motion' in n for n in player.notes), player.notes
        # the readings start again: three probes, samples from now (60 to 40 keeps the shader file)
        assert player._tier_misses == 0 and player._tier_between is None and player._cost_samples == 0
    read(player, SLOW)
    read(player, SLOW)
    assert player.tier_steps == ('double',) and player.motion_runs.step.rate == pytest.approx(40.0)


def test_motion_alone_lowers_its_rate_and_keeps_measuring_at_its_lowest(player, monkeypatch):
    stepped_motion(player, monkeypatch)
    player.set_picture({'rescale': False, 'artifacts': False, 'sharpen': False, 'deband': False,
                        'dither': 'Blue noise · static'})
    slow = with_pictures(passes(rest=21), 2.2, 4.1, 0.2)
    for rate in (60, 40):
        read(player, slow)
        read(player, slow)
        assert player.motion_runs.step.rate == rate and player._cost_timer.isActive()
    read(player, slow)
    read(player, slow)
    assert player.tier_drops and not player.tier_steps


def test_dither_in_motions_redraws_counts_once_for_its_step():
    reply = with_pictures(passes(rest=6), 0.5, 1.0, 0.2)
    for desc, ms in [('calibration', 0.002), ('(error diffusion, 8-bit)', 0.994)]:
        reply['redraw'].append({'desc': 'luxacris dither ' + desc, 'avg': ms * 1e6, 'samples': [ms * 1e6] * 40})
    cost = qt.costs(reply, newest=8, refreshes=40, share=0.2)
    assert cost.dither == pytest.approx(0.996) and cost.dither10 == 0
    assert cost.frame == 6 and cost.between == pytest.approx(1.496)
    # A calibration pass in fresh still leaves the depth and full cost in the redraw.
    reply['fresh'].append(reply['redraw'][-2])
    both = qt.costs(reply, newest=8, refreshes=40, share=0.2)
    assert both.frame == pytest.approx(6.002) and both.dither == pytest.approx(0.996)


def test_partial_steps_eight_bit_dither_after_lowering_its_rate(player, monkeypatch):
    stepped_motion(player, monkeypatch, 'partial')
    player.output_depth = 8
    player.set_picture({'rescale': False, 'artifacts': False, 'deband': False, 'sharpen': False, 'dither': 'Auto'})
    only_ladder_steps(player, 'dither')
    slow = with_pictures(passes(rest=6), 0.5, 1.0, 0.2)
    slow['redraw'].append({'desc': 'luxacris dither (error diffusion, 8-bit)', 'avg': 5e6, 'samples': [5e6] * 240})
    for rate in (60, 40):
        read(player, slow)
        read(player, slow)
        assert not player.tier_steps and player.motion_runs.step.rate == rate
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('dither',) and player.dither_stepped and not player.tier_drops


def test_with_motion_doubles_steps_come_first():
    """With Motion, Double's steps come first (Double Max, Double Movie, Double Stream), then Upscale only, before
    the lighter ones; every combination of RANKED is still there."""
    assert qt.MOTION_RANKED[:5] == ((), ('max',), ('stream',), ('max', 'stream'), ('max', 'stream', 'double'))
    assert set(qt.MOTION_RANKED) == set(qt.RANKED) and len(qt.MOTION_RANKED) == len(qt.RANKED)
    cost = qt.costs(passes(dbl=4.0, ry=0.4, rc=0.9, rest=3.0))
    budget = cost.frame - 0.5               # Restore's chroma net alone would do
    assert qt.decide(cost, budget, UP2).steps == ('restore_chroma',)
    assert 'double' in qt.decide(cost, budget, UP2, motion=True).steps


@needs_double
def test_the_cache_lowers_motions_rate_at_a_files_start_each_step_its_own_entry(player, monkeypatch):
    """The over-budget readings at 120 are cached under Motion's own step: the next play of the file steps Motion
    down from the cache before a frame of it, and 60 is measured under its own key."""
    stepped_motion(player, monkeypatch)
    key120 = player._tier_key
    read(player, SLOW)
    read(player, SLOW)
    assert player.motion_runs.step.rate == pytest.approx(60.0) and player._tier_key != key120
    assert qt.cache().get(key120) is not None and qt.cache().get(player._tier_key) is None
    player._tier_reset()
    player.motion_fit = None
    player.apply_picture()
    assert player.motion_runs.step.rate == pytest.approx(60.0)
    assert any('Smooth at 60 fps in place of 120 fps (measured before on this GPU' in n for n in player.notes)
    assert player.tier_steps == ()


@needs_double
@pytest.mark.parametrize('cap, hz, steps', [(60.0, 120.0, (60.0, 40.0)), (30.0, 120.0, None),
                                            (None, 144.0, (144.0, 72.0, 48.0, 36.0))])
def test_motions_steps_follow_the_cap_and_the_display(player, monkeypatch, cap, hz, steps):
    """A cap of 60: only 40 below it; a cap below the lowest step: Motion is off and nothing steps; 144 Hz: down
    to 36 (MOTION_FLOOR within motion_rate.TOLERANCE)."""
    player.set_motion_cap(cap, apply=False)
    stepped_motion(player, monkeypatch, hz=hz)
    if steps is None:
        assert player.motion_runs is None
        assert not player._tier_motion_down(12.0, 8.0, 'measured')
        return
    seen = [player.motion_runs.step.rate]
    while player._tier_motion_down(12.0, 8.0, 'measured'):
        player.apply_picture()
        seen.append(player.motion_runs.step.rate)
    assert seen == pytest.approx(list(steps))


@needs_double
def test_fit_keeps_motions_rate_with_keep_my_choices_without_steps_and_for_remove_judder(player, monkeypatch):
    stepped_motion(player, monkeypatch)
    monkeypatch.setattr(player, 'gpu_fit_auto', lambda: False)
    assert not player._tier_motion_down(12.0, 8.0, 'measured') and player.motion_fit is None
    monkeypatch.setattr(player, 'gpu_fit_auto', lambda: True)
    player.motion_runs = player.motion_runs.__class__('even')            # Remove judder: no step
    assert not player._tier_motion_down(12.0, 8.0, 'measured')
    player.apply_picture()
    player.motion_runs = player.motion_runs.__class__('smooth', player.motion_runs.step, faster=1)   # a faster form
    assert not player._tier_motion_down(12.0, 8.0, 'measured')
    player.motion_runs = None                                            # Motion does not run
    assert not player._tier_motion_down(12.0, 8.0, 'measured') and player.motion_fit is None


@needs_double
def test_motions_rate_comes_back_last_at_a_slower_speed_only(player, monkeypatch):
    """Taken at 1x, Motion's cap stays at a faster speed (its budget reads larger at the lower rate, so the
    budget is no measure) and comes back at a slower one, once every chain step taken after it is
    undone."""
    stepped_motion(player, monkeypatch)
    assert player._tier_motion_down(9.0, 8.0, 'measured') and player.motion_fit[4] == pytest.approx(60.0)
    player._tier_take(('double',), 8.0, 8.5, cached=False)
    monkeypatch.setattr(player, 'playback_speed', lambda: 1.1)
    player._tier_undo(40.0)                                 # the chain step goes, Motion's cap stays
    assert player.tier_steps == () and player.motion_fit[4] == pytest.approx(60.0)
    assert not any("Motion's pictures a second undone" in n for n in player.notes)
    monkeypatch.setattr(player, 'playback_speed', lambda: 0.5)
    assert player._tier_undo(40.0)
    assert player.motion_fit is None and player._tier_motion_taken == []
    assert any("Motion's pictures a second undone" in n for n in player.notes)


@needs_double
def test_a_faster_speed_keeps_motions_mode_under_fits_cap(player, monkeypatch):
    """Fit's cap never turns Motion into Remove judder: at 2x only 120 is offered on 120 Hz, so Smooth runs at
    120 there, and past its steps Fit steps the chain."""
    stepped_motion(player, monkeypatch)
    assert player._tier_motion_down(12.0, 8.0, 'measured')
    player.apply_picture()
    assert player._tier_motion_down(12.0, 8.0, 'measured')       # 120, 60, 40
    plan = player.motion_plan('smooth', (3840, 2160), 120.0, 23.976, 2.0)
    assert plan.level == 'smooth' and plan.step.rate == pytest.approx(120.0)
    plan = player.motion_plan('smooth', (3840, 2160), 120.0, 23.976, 1.25)
    assert plan.level == 'smooth' and plan.step.rate == pytest.approx(60.0)       # the lowest offered there
    assert player.motion_plan('partial', (3840, 2160), 120.0, 23.976, 1.0).step.rate == pytest.approx(120.0)


@needs_double
def test_fits_cap_leaves_motions_own_too_slow_rule_alone(player, monkeypatch):
    """Motion's own rule finding a lower step too slow after Fit's cap is not overwritten when the cap comes
    back."""
    stepped_motion(player, monkeypatch)
    assert player._tier_motion_down(12.0, 8.0, 'measured')         # Fit: 60
    width, height = player.motion_key[:2]
    player.motion_slow = (width, height, 'smooth', player.motion_display_hz(), 60.0)   # Motion's rule: 60 late
    player.apply_picture()
    assert player.motion_runs.step.rate == pytest.approx(40.0)
    monkeypatch.setattr(player, 'playback_speed', lambda: 0.5)
    assert player._tier_undo(40.0)
    assert player.motion_fit is None and player.motion_slow[4] == pytest.approx(60.0)
    assert player.motion_plan('smooth', (3840, 2160), 120.0, 23.976, 1.0).step.rate == pytest.approx(40.0)


@needs_double
def test_keep_my_choices_gives_motions_rate_back(player, monkeypatch):
    """Keep my choices undoes this file's steps at once, Motion's pictures a second too."""
    stepped_motion(player, monkeypatch)
    assert player._tier_motion_down(12.0, 8.0, 'measured')
    player.apply_picture()
    assert player.motion_runs.step.rate == pytest.approx(60.0)
    player.set_picture({'gpuFit': 'Keep my choices'})
    assert player.motion_fit is None and player._tier_motion_taken == []
    assert player.motion_runs.step.rate == pytest.approx(120.0) and not player.motion_runs.why


@needs_double
def test_the_chain_steps_after_motions_cap_go_with_it_at_another_size(player, monkeypatch):
    """Motion's rate first: a resize that drops Fit's cap drops the chain steps taken after it too, and keeps
    those taken before it."""
    stepped_motion(player, monkeypatch)
    player._tier_take(('stream',), 8.0, 8.5, cached=False)          # before Motion's step (Smooth turned on later)
    assert player._tier_motion_down(12.0, 8.0, 'measured')
    player._tier_take(('double',), 8.0, 8.5, cached=False)          # after it
    fit = player.motion_fit
    player._tier_motion_keep((1920, 1080), fit[2], fit[3])
    assert player.motion_fit is None and player._tier_motion_taken == []
    assert player.tier_steps == ('stream',) and len(player._tier_taken) == 1
    assert any('undone with Motion' in n for n in player.notes), player.notes


@needs_double
def test_a_resize_sends_the_chain_without_the_steps_undone_with_motions_cap(player, monkeypatch):
    """The pass in which a resize drops Fit's cap (in Motion's setting, after the chain is built) is made again,
    so mpv gets the chain without the steps undone with it."""
    stepped_motion(player, monkeypatch)
    whole = player.props.get('glsl-shaders')
    assert player._tier_motion_down(12.0, 8.0, 'measured')
    player._tier_take(('double',), 8.0, 8.5, cached=False)
    player.apply_picture()
    assert player.props.get('glsl-shaders') != whole
    setting = player._motion_setting

    def resized(bypass=False):
        fit = player.motion_fit
        if fit is not None:
            player._tier_motion_keep((1920, 1080), fit[2], fit[3])
        return setting(bypass)
    monkeypatch.setattr(player, '_motion_setting', resized)
    player.apply_picture()
    assert player.tier_steps == ()
    assert player.props.get('glsl-shaders') == whole


@needs_double
def test_the_row_names_the_rate_fit_found_too_slow(player, monkeypatch):
    """With the user's cap at 60 Fit lowers 60 to 40; the cap raised to 120 after, the row still names 60, the
    rate that ran too slow."""
    player.set_motion_cap(60.0, apply=False)
    stepped_motion(player, monkeypatch)
    assert player._tier_motion_down(12.0, 8.0, 'measured')
    player.set_motion_cap(120.0, apply=False)
    plan = player.motion_plan('smooth', (3840, 2160), 120.0, 23.976, 1.0)
    assert plan.step.rate == pytest.approx(40.0) and plan.why == '60 fps too slow on this GPU'


@needs_double
def test_motions_rate_comes_back_past_a_chain_step_taken_before_it(player, monkeypatch):
    """A chain step taken before Motion's (Smooth turned on mid-file) and still needed does not hold Motion's
    rate at a slower speed: only the steps taken after it do."""
    stepped_motion(player, monkeypatch)
    player._tier_take(('stream',), 8.0, 30.0, cached=False)          # never clears
    assert player._tier_motion_down(12.0, 8.0, 'measured')
    monkeypatch.setattr(player, 'playback_speed', lambda: 0.5)
    assert player._tier_undo(16.0)
    assert player.motion_fit is None and player.tier_steps == ('stream',)


@needs_double
def test_fits_cap_goes_at_another_size_mode_or_display_rate(player, monkeypatch):
    stepped_motion(player, monkeypatch)
    assert player._tier_motion_down(12.0, 8.0, 'measured')
    fit = player.motion_fit
    player._tier_motion_keep(fit[:2], fit[2], fit[3])                 # the same: kept
    assert player.motion_fit == fit and len(player._tier_motion_taken) == 1
    player._tier_motion_keep((1920, 1080), fit[2], fit[3])             # a resize
    assert player.motion_fit is None and player._tier_motion_taken == []


@needs_double
def test_motion_off_and_even_frames_keep_one_film_frame(player, monkeypatch):
    """Motion off, or not needed (Remove judder where every frame already shows for the same time: 29.97 fps on
    60 Hz): the budget is one film frame, whatever pictures were read before."""
    state = motion_on(player, monkeypatch, fps=29.97, hz=60.0)
    read(player, with_pictures(passes(dbl=2.0, rest=3.0), 2.2, 4.1, 0.5))
    assert player.frame_budget() == pytest.approx(qt.motion_budget(29.97, 60, 2.2, 4.1), abs=0.01)
    state['status'] = 'Not needed · every frame is already shown for the same time'
    player.apply_picture()
    __import__('PySide6.QtWidgets', fromlist=['QApplication']).QApplication.instance().processEvents()
    assert not player.motion_running and player.frame_budget() == pytest.approx(1000 / 29.97)
    assert player.frame_rate() == pytest.approx(29.97)
    player.scale_state = UP2                    # mpv reports the picture again (no mpv here)
    read(player, with_pictures(passes(dbl=2.0, rest=3.0), 2.2, 4.1, 0.5))
    assert player.tier_cost.between == 0.0      # pictures read while Motion does not run do not count


@needs_double
def test_motion_waiting_for_its_shader_is_not_measured(player, monkeypatch):
    import luxacris.app as app
    state = motion_on(player, monkeypatch)
    state['status'] = app.MOTION_WAITING
    player.apply_picture()
    assert not player._tier_measurable()
    for _ in range(3):
        read(player, with_pictures(passes(dbl=12.0, rest=3.0), 2.2, 4.1, 0.2))
    assert player.tier_steps == () and player.tier_cost is None


@needs_double
def test_new_readings_of_motions_pictures_do_not_consult_the_cache_again(player, monkeypatch):
    motion_on(player, monkeypatch)
    calls = []
    original = player._tier_judge_cached
    monkeypatch.setattr(player, '_tier_judge_cached', lambda key, budget: calls.append(budget) or original(key, budget))
    for mean in (2.2, 2.3, 2.1):
        read(player, with_pictures(passes(dbl=2.0, rest=3.0), mean, 4.1, 0.2))
    assert len(calls) <= 1


@needs_double
def test_a_cached_chain_with_motion_decides_with_the_pictures_it_was_measured_with(player, monkeypatch):
    motion_on(player, monkeypatch)
    read(player, with_pictures(passes(dbl=7.0, ry=0.25, rc=0.25, rest=3.0), 2.2, 4.1, 0.2))
    key = player._tier_key
    cached = qt.cache().get(key)
    assert cached is not None and (cached.between, cached.arrival) == pytest.approx((2.2, 4.1), abs=0.01)
    # the next play of it: the pictures are not read yet; the cache decides with its own (10.5 ms fits, where
    # one refresh, 8.3 ms, would step: beyond its 20 % of noise)
    budget = player.frame_budget((cached.between, cached.arrival))
    assert budget > 10.5 > 1000 / 120 * (1 + qt.NOISE)
    player._tier_reset()
    player.apply_picture()
    assert player._tier_between is None and player.tier_steps == ()


@needs_double
def test_a_cached_motion_chain_without_pictures_is_measured_again(player, monkeypatch):
    """An entry written before the refreshes' pictures were read (no `between` field) does not
    decide while Motion's rule applies: against one refresh its 10.5 ms would step, and a step from the cache
    is never measured again. The chain is measured instead."""
    motion_on(player, monkeypatch)
    read(player, with_pictures(passes(dbl=7.0, ry=0.25, rc=0.25, rest=3.0), 2.2, 4.1, 0.2))
    key, cache = player._tier_key, qt.cache()
    entries = cache.load()
    for field in ('between', 'arrival'):
        entries[key].pop(field, None)
    assert cache.get(key).between == 0.0
    player._tier_reset()
    player.apply_picture()
    assert player.tier_steps == () and not player.tier_drops
    assert any("no time for Motion's pictures" in n for n in player.notes), player.notes
    # measured again: the reading decides with its pictures
    for _ in range(2):
        read(player, with_pictures(passes(dbl=7.0, ry=0.25, rc=0.25, rest=3.0), 2.2, 4.1, 0.2))
    assert player.tier_steps == () and qt.cache().get(key).between > 0


@needs_double
def test_a_cached_motion_chain_decides_with_its_pictures_while_motion_waits(player, monkeypatch):
    import luxacris.app as app
    state = motion_on(player, monkeypatch)
    read(player, with_pictures(passes(dbl=7.0, ry=0.25, rc=0.25, rest=3.0), 2.2, 4.1, 0.2))
    player._tier_reset()
    state['status'] = app.MOTION_WAITING
    player.apply_picture()
    assert player.tier_steps == ()
    state['status'] = 'On'
    player.apply_picture()
    assert player.tier_steps == ()


def test_choosing_auto_starts_the_probes_again(player):
    play(player)
    player._cost_samples, player._cost_last = 3, time.monotonic()
    player.gpu_fit.setCurrentText('Keep my choices')
    player.gpu_fit.setCurrentText('Auto')
    assert player._cost_samples == 0 and player._cost_last == 0.0

@pytest.mark.parametrize('depth', ['dither', 'dither10'])
def test_repricing_the_cached_frame_scales_redraw_savings_together(depth):
    one = qt.Costs(18, between=1.5, redraw_total=1.5, frame_with_output=19.5,
                   sharpen=1, redraw_sharpen=1, redraw_dither=0.4, **{depth: 0.4})
    more = qt.with_repeated_output(one, 1.5)
    assert more.frame == 20.25 and more.redraw_total == 2.25 and more.renders == 1.5
    assert more.sharpen == more.redraw_sharpen == 1.5
    assert more.redraw_dither == getattr(more, depth) == pytest.approx(0.6)
    assert qt.saving(depth, more) == pytest.approx(0.6)
    assert qt.predict(more, ('sharpen', depth)) == pytest.approx(20.25 - 1.5 - 0.6)
    # A display-sync frame can also pay for a fractional refresh directly.
    # Here only that fraction has to fit in the redraw estimate.
    label = '10-bit' if depth == 'dither10' else '8-bit'
    passes = [{'desc': 'color encoding', 'avg': 100000}, {'desc': 'luxacris dither ' + label, 'avg': 400000}]
    direct = qt.costs(dict(fresh=passes, redraw=passes), per_frame=1.5, direct=True)._replace(between=0)
    assert direct.redraw_total == pytest.approx(0.25)
    fresh = 0.4 * (1.35 if depth == 'dither10' else 1.15)
    assert qt.saving(depth, direct) == pytest.approx(fresh + 0.25 * 0.80)


def test_fit_includes_output_work_removed_with_error_diffusion():
    # 8-bit Vulkan and 10-bit Direct3D 11 redraws measured at 2160p. Add just enough
    # fresh work to put the frame over budget, with blue noise still under it.
    eight = qt.Costs(frame=9.5 + 0.44798, between=0.44798, dither=0.22244, redraw_dither=0.22244)
    assert 9.5 + 0.05546 < 9.7 < eight.frame
    assert not qt.decide(eight, 9.7).steps
    plan = qt.Plan(allowed=frozenset(('dither',)))
    assert qt.decide(eight, 9.7, plan=plan).steps == ('dither',)
    assert not qt.decide(eight, 9.5, plan=plan).fits
    direct = eight._replace(redraw_dither=0, between=0)
    assert qt.decide(direct, 9.7, plan=plan).steps == ('dither',)

    budget = 1000 / 60
    ten = qt.Costs(frame=budget + 0.7, chroma=1.5, between=1.0389, dither10=0.4889, redraw_dither=0.4889)
    assert ten.frame - ten.between + 0.0951 < budget
    assert qt.decide(ten, budget).steps == ('dither10',)
    # Under the lead the same saving is extra capacity, credited once. With the
    # frame-ahead cap already binding the saving cannot increase capacity.
    direct, gains = qt.output_projection(ten, 24, 120, 'd3d11')
    assert direct.dither10 == direct.redraw_dither == 0
    assert gains.dither == pytest.approx(qt.saving('dither10', ten))
    assert qt.decide(direct, budget, output=gains).steps == ('dither10',)
    _, capped = qt.output_projection(ten._replace(passes=(0.125,) * 8), 24, 120, 'd3d11')
    assert capped.dither == pytest.approx(0)

    # Manual 10-bit diffusion on 16-bit stages saves no precision switch.
    half = qt.Costs(frame=10, between=0.4589, dither10=0.2823, redraw_dither=0.2823)
    assert qt.saving('dither10', half) == pytest.approx(0.4589 * 0.80)
    assert qt.saving('dither10', half) <= 0.3744
    with_sharpen = half._replace(between=1.4589, sharpen=1, redraw_sharpen=1)
    assert qt.saving('dither10', with_sharpen) == pytest.approx(qt.saving('dither10', half))
    # If the steps are taken together, only Sharpen gets credit for its own time.
    _, gains = qt.output_projection(with_sharpen, 24, 120, 'd3d11')
    assert gains.both == pytest.approx(1 + 0.4589 * 0.80)


def test_dithers_10_bit_error_diffusion_is_the_first_step_and_saves_its_passes_with_the_32_bit_stages():
    """Dither's error diffusion at 10 bits goes first (before Chroma). Its passes are read where they run: the
    fresh list with the audio clock, the redraw list under display sync (the output stages' renders a new frame
    pays, which the frame counts whole). It saves them with the 32-bit stages, less libplacebo's blue noise in
    their place. At 8 bits the candidate step also saves the work around error diffusion."""
    assert qt.LADDER[0] == 'dither10' and 'dither10' in qt.SHIPPED
    assert qt.STEP_NAMES['dither10'] == 'Blue noise in place of error diffusion at 10 bits'
    cost = qt.Costs(9.0, chroma=1.0, dither10=1.5)
    assert qt.saving('dither10', cost) == pytest.approx(1.5 * 1.35)
    assert qt.saving('dither10', qt.Costs(9.0, dither=0.8)) == 0.0          # 8 bits: the candidate's
    # a small overrun: the 10-bit diffusion first, Chroma kept
    assert qt.decide(cost, 1000 / 120, UP2).steps == ('dither10',)
    # a larger one: Chroma too
    assert qt.decide(cost._replace(frame=10.5), 1000 / 120, UP2).steps == ('chroma', 'dither10')

    def passes(*rows):
        return [{'desc': d, 'avg': ms * 1e6, 'samples': [ms * 1e6] * 40} for d, ms in rows]
    ed10 = ('luxacris dither calibration', 0.002), ('luxacris dither (error diffusion, 10-bit)', 1.5)
    # the audio clock: in the fresh render; a redraw (the OSD) is not read
    audio = qt.costs({'fresh': passes(('main', 5.0), *ed10), 'redraw': passes(('main', 0.1), *ed10)})
    assert audio.dither10 == pytest.approx(1.502) and audio.dither == 0.0 and audio.frame == pytest.approx(6.502)
    assert audio.renders == 1.0
    # display sync: in the redraw only; the new frame's refresh pays the output stages' render whole
    mixing = ('frame mixing (1 frame), color encoding', 0.3)       # libplacebo's own: at 32 bits with it
    synced = qt.costs({'fresh': passes(('main', 5.0)), 'redraw': passes(mixing, *ed10)}, per_frame=1.0)
    assert synced.dither10 == pytest.approx(1.502) and synced.frame == pytest.approx(5.0 + 0.3 + 1.502)
    # 40 fps on 60 Hz pays them one and a half times a new frame, and the step saves all of them
    more = qt.costs({'fresh': passes(('main', 5.0)), 'redraw': passes(mixing, *ed10)}, per_frame=1.5)
    assert more.dither10 == pytest.approx(1.502 * 1.5) and more.renders == 1.5
    assert more.frame == pytest.approx(5.0 + 1.5 * (0.3 + 1.502))
    assert qt.saving('dither10', more) == pytest.approx(1.802 * 1.5 * 0.80)
    # the audio clock: once a frame, whatever per_frame says
    assert qt.costs({'fresh': passes(('main', 5.0), *ed10)}, per_frame=1.5).dither10 == pytest.approx(1.502)
    # a redraw list not read (not renewed): neither charged nor taken for a step
    stale = qt.costs({'fresh': passes(('main', 5.0)), 'redraw': passes(mixing, *ed10)})
    assert stale.dither10 == 0.0 and stale.frame == pytest.approx(5.0)
    # while Motion's rule applies the refreshes' pictures hold it (motion_budget): not in the frame again
    motion = qt.costs({'fresh': passes(('main', 5.0)), 'redraw': passes(mixing, *ed10)}, 40, 200, 0.2,
                      per_frame=5.0)
    assert motion.dither10 == pytest.approx(1.502) and motion.frame == pytest.approx(5.0) and motion.renders == 1.0
    assert motion.between == pytest.approx(1.802)
    # 8 bits: the candidate step's figure, in the fresh render
    eight = qt.costs({'fresh': passes(('main', 5.0), ('luxacris dither (error diffusion, 8-bit)', 0.7))})
    assert eight.dither == pytest.approx(0.7) and eight.dither10 == 0.0
    # and under display sync in the output stages' renders: charged at each, saved less blue noise
    ed8 = ('luxacris dither calibration', 0.002), ('luxacris dither (error diffusion, 8-bit)', 0.65)
    eight = qt.costs({'fresh': passes(('main', 5.0)), 'redraw': passes(mixing, *ed8)}, per_frame=1.5)
    assert eight.dither == pytest.approx(0.652 * 1.5) and eight.dither10 == 0.0
    assert eight.frame == pytest.approx(5.0 + 1.5 * (0.3 + 0.652))
    assert qt.saving('dither', eight) == pytest.approx(0.952 * 1.5 * 0.80)
    mixed = eight._replace(dither=eight.dither + 0.7, between=1.25, redraw_total=1.5 * 1.25)
    assert qt.saving('dither', mixed) == pytest.approx(0.7 * 1.15 + 0.652 * 1.5 * 1.30)
    assert qt.saving('dither10', mixed) == 0.0
    eight = qt.costs({'fresh': passes(('main', 5.0)), 'redraw': passes(mixing, *ed8)}, 40, 200, 0.2, per_frame=1.5)
    assert eight.dither == pytest.approx(0.652) and eight.frame == pytest.approx(5.0)  # once for the saving


def test_under_display_sync_the_output_stages_render_is_charged_at_every_refresh():
    """quality_tiers.costs and output_charges: under display sync mpv renders the output stages at every refresh
    from the frame mixer's cache (vo-passes' redraw list); a new frame pays per_frame of those renders, each whole:
    libplacebo's own passes and the hooks (Room, Sharpen at Output, the user's Output shaders) alike, by any name,
    one also of a pass in the new frame's render too. Where frames shown at one refresh are rendered whole
    (`direct`) a pass named in the fresh list too counts there once and per_frame - 1 times from the redraw list.
    With the audio clock (per_frame None) and while Motion's rule applies the redraw list is not read. Sharpen's
    step saves its part. A pass without samples, or whose timer has not answered, is no reading."""
    def passes(*rows):
        return [{'desc': d, 'avg': ms * 1e6, 'samples': [ms * 1e6] * 40} for d, ms in rows]
    own = [('frame mixing (1 frame), color encoding', 0.3), ('dithering (10 bits)', 0.05),
           ('overlay, color decoding, color encoding', 0.02), ('(unknown shader)', 0.01)]
    hooks = [('luxacris room (bright, 1000 nits)', 0.4), ('my output shader', 0.2), ('luxacris sharpen (medium)', 0.1),
             ('overlay detail', 0.03), ('color encoding, dithering (10 bits)', 0.02)]
    fresh = passes(('main', 5.0))
    redraw = passes(*own, *hooks)
    whole = 0.38 + 0.75
    assert sum(ms for _, ms in qt.output_charges(fresh, redraw)) == pytest.approx(whole)
    assert qt.output_charges(fresh, None) == []
    one = qt.costs({'fresh': fresh, 'redraw': redraw}, per_frame=1.0)
    assert one.frame == pytest.approx(5.0 + whole) and one.sharpen == pytest.approx(0.1) and one.renders == 1.0
    # 40 fps on 60 Hz: one and a half renders a new frame; Sharpen's step saves its part of them
    more = qt.costs({'fresh': fresh, 'redraw': redraw}, per_frame=1.5)
    assert more.frame == pytest.approx(5.0 + 1.5 * whole) and more.sharpen == pytest.approx(0.15)
    assert qt.saving('sharpen', more) == pytest.approx(0.15)
    # a hook named as a pass of the new frame's own stages (one //!DESC at MAIN and at OUTPUT): all its renders
    named = {'fresh': passes(('main', 5.0), ('repeat label', 1.0)), 'redraw': passes(('repeat label', 1.0))}
    assert qt.costs(named, per_frame=2.5).frame == pytest.approx(8.5)
    # frames shown at one refresh rendered whole (80 fps on 120 Hz, not rendered ahead): the hooks in the fresh
    # list are that render's; they count per_frame - 1 times more from the redraw list; a pass the fresh list does
    # not name counts every render (frame mixing, run only at the frames shown twice, a little over)
    direct = {'fresh': passes(('main', 5.0), *hooks), 'redraw': redraw}
    assert qt.costs(direct, per_frame=1.5, direct=True).frame == pytest.approx(5.75 + 1.5 * 0.38 + 0.5 * 0.75)
    # after a frame from the cache the fresh list names no hook: each counts its every render
    assert qt.costs({'fresh': fresh, 'redraw': redraw}, per_frame=1.5, direct=True).frame == pytest.approx(
        5.0 + 1.5 * whole)
    assert qt.costs(direct, per_frame=1.5).frame == pytest.approx(5.75 + 1.5 * whole)
    near = qt.output_charges(direct['fresh'], redraw, renders=120 / 118, direct=True)     # 118 fps on 120 Hz
    assert dict(near)['frame mixing (1 frame), color encoding'] == pytest.approx(0.3 * 120 / 118)
    # one refresh a frame: from the cache once each (the frame ahead), or whole (its hooks in the fresh list)
    assert qt.costs({'fresh': fresh, 'redraw': redraw}, per_frame=1.0, direct=True).frame == pytest.approx(
        5.0 + whole)
    assert qt.costs(direct, per_frame=1.0, direct=True).frame == pytest.approx(5.75 + 0.38)
    # the audio clock: the hooks are in the new frame's render, the redraw list (the OSD) is not read
    audio = qt.costs({'fresh': passes(('main', 5.0), *hooks), 'redraw': redraw})
    assert audio.frame == pytest.approx(5.75) and audio.sharpen == pytest.approx(0.1) and audio.renders == 1.0
    # while Motion's rule applies the refreshes' pictures hold them (motion_budget): not in the frame again
    motion = qt.costs({'fresh': fresh, 'redraw': redraw}, 40, 200, 0.2, per_frame=5.0)
    assert motion.frame == pytest.approx(5.0) and motion.sharpen == 0.0
    # each pass by its samples since the picture changed (`newest`), as the fresh passes
    changed = [{'desc': 'luxacris room (bright, 1000 nits)', 'avg': 0.25e6, 'samples': [0.1e6] * 30 + [0.4e6] * 10}]
    assert qt.output_charges(fresh, changed, 10) == [('luxacris room (bright, 1000 nits)', pytest.approx(0.4))]
    assert qt.output_charges(fresh, changed) == [('luxacris room (bright, 1000 nits)', pytest.approx(0.25))]
    assert qt.costs({'fresh': fresh, 'redraw': changed}, 10, per_frame=1.0).frame == pytest.approx(5.4)
    # a pass whose timer has not answered, or without samples (libplacebo's for a pass with no timings): no reading
    lost = [{'desc': 'my output shader', 'avg': 2.0 ** 56, 'samples': [2.0 ** 56] * 40}]
    assert qt.output_charges(fresh, lost) is None
    assert qt.costs({'fresh': fresh, 'redraw': lost}, per_frame=1.0) is None
    assert qt.costs({'fresh': fresh, 'redraw': lost}) is not None                   # not read
    assert qt.costs({'fresh': fresh, 'redraw': lost}, 40, 200, 0.2) is not None     # Motion's: not read here
    none = [{'desc': 'luxacris sharpen (medium)', 'avg': 0, 'samples': []}]
    assert qt.output_charges(fresh, none, 10) is None
    assert qt.costs({'fresh': fresh, 'redraw': none}, 10, per_frame=1.0) is None
    assert qt.costs({'fresh': fresh + none}, 10) is None
    assert qt.costs({'fresh': fresh + none}).frame == pytest.approx(5.0)            # averages: mpv's 0
    # Dither's error diffusion at 10 bits by its recent samples too: a timer that answers again counts once the
    # old reading has left them, though its average still holds it
    back = [{'desc': 'luxacris dither 10-bit', 'avg': 2.0 ** 56 / 4,
             'samples': [2.0 ** 56] * 30 + [0.652e6] * 10}]
    assert qt.costs({'fresh': fresh, 'redraw': back}, 10, 10, 0.2).dither10 == pytest.approx(0.652)
    assert qt.costs({'fresh': fresh, 'redraw': back}, 10, 40, 0.2).dither10 == 0
    ten = qt.costs({'fresh': fresh, 'redraw': back}, 10, per_frame=1.0)
    assert ten.dither10 == pytest.approx(0.652) and ten.dither == 0.0


def test_sharpens_share_is_only_the_built_in_sharpens(player):
    """A shader of the user's whose passes are named as Sharpen's (a copy of its file) counts in the frame, never
    in Sharpen's step: where the chain runs no built-in Sharpen (_tier_wants) its share is 0, so no step turns
    Sharpen off for it; where it runs, its passes are Sharpen's."""
    player.video_fps, player.display_fps = 24.0, 60.0
    reply = {'fresh': [{'desc': 'main', 'avg': 10e6, 'samples': [10e6] * 40},
                       {'desc': 'luxacris sharpen user look', 'avg': 3e6, 'samples': [3e6] * 40}]}
    player._tier_wants.pop('sharpen', None)
    cost = player._tier_costs(reply, 10.0, 40)
    assert cost.frame == pytest.approx(13.0) and cost.sharpen == 0.0
    assert qt.saving('sharpen', cost) == 0.0
    player._tier_wants['sharpen'] = 'sharpen.glsl'
    assert player._tier_costs(reply, 10.0, 40).sharpen == pytest.approx(3.0)


def test_a_reading_charged_another_count_is_not_stored(player, monkeypatch):
    """_tier_store and _tier_up_store keep a reading only where it was charged the output stages' renders a new
    frame pays now (_tier_renders, within RENDERS_SAME): one charged none of them, before mpv's redraw list is
    known to be renewed, would be read at a count it was not charged; the next one charged it is stored."""
    play(player, fps=40.0)
    player.display_fps = 60.0
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    player._tier_up_key = 'up'
    for store, key in ((player._tier_store, player._tier_key), (player._tier_up_store, 'up')):
        store(qt.Costs(5.0, renders=1.0))
        assert qt.cache().get(key) is None
        store(qt.Costs(5.45, renders=1.5 * 1.019))
        assert qt.cache().get(key).renders == pytest.approx(1.5 * 1.019)


def test_a_reading_charged_none_of_the_renders_due_is_not_stored(player, monkeypatch):
    """Where a new frame pays one render of the output stages (under the lead: 24 fps on 60 Hz), a reading
    charged none of it (Costs.renders 0) is not stored; before mpv's redraw list is known to be renewed there is
    no reading; the next one, charged, is stored. With the audio clock none is due: its reading counts 1."""
    t0 = time.monotonic()                                           # after the fixture's own load
    play(player, fps=24.0)
    player.display_fps = 60.0

    def reply(ms):
        return {'fresh': [{'desc': 'main', 'avg': 5e6, 'samples': [5e6] * 40}],
                'redraw': [{'desc': 'my output shader', 'avg': ms * 1e6, 'samples': [ms * 1e6] * 40}]}
    player._redraw_read(reply(0.2), t0 + 10.0)
    assert player._tier_costs(reply(0.2), t0 + 10.0, 40).renders == 1.0      # the audio clock: none due
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    assert player._tier_renders() == 1.0
    assert player._tier_costs(reply(0.2), t0 + 10.0, 40) is None          # not known yet: no reading
    player._tier_store(qt.Costs(5.0, renders=0.0))
    assert qt.cache().get(player._tier_key) is None
    player._redraw_read(reply(0.21), t0 + 11.0)
    second = player._tier_costs(reply(0.21), t0 + 11.0, 40)
    assert second.frame == pytest.approx(5.21) and second.renders == 1.0
    player._tier_store(second)
    assert qt.cache().get(player._tier_key, renders=1.0).frame == pytest.approx(5.21)


def test_a_speed_change_at_the_same_budget_judges_again(player, monkeypatch):
    """24 fps on 120 Hz under display sync: at 1x and at 2.5x the budget is the lead (16.67 ms), but a new
    frame pays one output render at 1x and two at 2.5x: the rate key changes, so the cache is asked again."""
    player.video_fps, player.display_fps = 24.0, 120.0
    monkeypatch.setattr(type(player), 'video_sync_choice', lambda self: 'display-resample')
    before, budget, renders = player._tier_rate_key(), player.frame_budget(), player._tier_renders()
    player.speed.setValue(2.5)
    assert player.frame_budget() == pytest.approx(budget) == pytest.approx(1000 / 60)
    assert (renders, player._tier_renders()) == (1.0, 2.0)
    assert player._tier_rate_key() != before
    player.speed.setValue(1.0)
    assert player._tier_rate_key() == before


def test_motions_pass_names_are_its_own():
    """quality_tiers.MOTION_PASSES names Motion's passes as motion.PREFIX does."""
    from luxacris import motion
    assert qt.MOTION_PASSES == (motion.PREFIX,)


def test_an_integrated_gpu_counts_its_shared_memory(monkeypatch):
    """quality_tiers.video_memory: integrated by Vulkan's device type where the Vulkan probe knows the GPU, on
    either renderer (an APU's carve-out may be several GiB), else by DXGI's dedicated memory up to
    INTEGRATED_UP_TO."""
    from dataclasses import replace
    from luxacris import matrix_cores as MC
    gpu = (0x1002, 0x1681)
    monkeypatch.setattr(qt, 'rendering_adapter', lambda api, device=None: ('AMD Radeon 780M', *gpu, ''))
    for dedicated, integrated in ((512 << 20, True), (513 << 20, False)):
        monkeypatch.setattr(qt, '_MEMORY', [{gpu: (dedicated, 8 << 30)}])
        assert qt.video_memory('d3d11') == ((dedicated + (8 << 30), True) if integrated else (dedicated, False))
    apu = MC.Device('AMD Radeon 780M', *gpu, False)
    monkeypatch.setattr(qt, '_MEMORY', [{gpu: (4 << 30, 8 << 30)}])
    assert qt.video_memory('vulkan', apu) == (12 << 30, True)
    assert qt.video_memory('vulkan', replace(apu, discrete=True)) == (4 << 30, False)
    assert qt.video_memory('vulkan', replace(apu, source='dxgi')) == (4 << 30, False)
    # Direct3D 11: the probe's answer where it is this adapter (matrix_cores.answered), else DXGI's memory
    assert qt.video_memory('d3d11', apu) == (12 << 30, True)
    assert qt.video_memory('d3d11', replace(apu, device_id=0x15bf)) == (4 << 30, False)
    assert qt.video_memory('d3d11') == (4 << 30, False)


# ---------------------------------------------------------------- Denoise
def test_denoise_without_temporal_ships_after_chroma_and_before_restores_chroma():
    """Denoise without Temporal is a shipped step (design 11.20), ranked by Temporal's measured gain (midpoints
    0.32-0.50 dB) after Spline36 in place of Chroma (0.38) and before Restore luma only (0.56); it saves only where
    Temporal runs (cost.temporal, temporal_estimate)."""
    rank = qt.RANKED.index
    assert rank(('chroma',)) < rank(('denoise_temporal',)) < rank(('restore_chroma',))
    assert 'denoise_temporal' in qt.SHIPPED and 'denoise_temporal' not in qt.CANDIDATES
    assert qt.LADDER[:4] == ('dither10', 'chroma', 'denoise_temporal', 'restore_chroma')
    assert qt.LOSS_DB['chroma'] < qt.LOSS_DB['denoise_temporal'] < qt.LOSS_DB['restore_chroma']
    # 8.9 ms at 120 fps: Spline36 in Chroma's place saves 0.13 ms, not enough; Temporal's 0.8 ms is
    cost = qt.Costs(8.9, restore=1.0, restore_chroma=0.9, chroma=0.5, denoise=6.0, temporal=0.8)
    assert qt.decide(cost, 1000 / 120, UP2) == qt.Decision(('denoise_temporal',), True, pytest.approx(8.1))
    # Temporal not running: Restore's chroma
    assert qt.decide(cost._replace(temporal=0.0), 1000 / 120, UP2).steps == ('restore_chroma',)
    assert qt.line(True, ('denoise_temporal',), False) == 'Denoise without Temporal'
    # its predicted saving per renderer and level: at most Temporal's least part measured with any one reading left
    # out, and no more than a hundredth below it (a share too small passes the step over for a costlier one);
    # Denoise timings from films with one of the six readings omitted, by renderer and level.
    least = {('vulkan', 'medium'): 0.0862958, ('vulkan', 'strong'): 0.0801546, ('d3d11', 'medium'): 0.1218318,
             ('d3d11', 'strong'): 0.1213294}
    for (api, level), part in least.items():
        assert part - 0.01 <= qt.temporal_estimate(1.0, api, level) <= part, (api, level)
    # Direct3D 11, Removes grain, 1080p SDR. The predicted saving must fit in the measured step.
    assert qt.temporal_estimate(1.321408, 'd3d11', 'strong') <= 0.235200
    # Separate 1080p film on Direct3D 11, first at native speed and then at 2.5 times that rate.
    assert qt.temporal_estimate(1.401243, 'd3d11', 'medium') <= 0.176450
    assert qt.temporal_estimate(1.401524, 'd3d11', 'strong') <= 0.170745
    assert qt.temporal_estimate(1.399817, 'd3d11', 'medium') <= 0.172951
    assert qt.temporal_estimate(1.407354, 'd3d11', 'strong') <= 0.172380
    assert qt.temporal_estimate(1.0, 'opengl', 'medium') == qt.temporal_estimate(1.0, 'vulkan', None) == 0.08
    assert qt.temporal_estimate(0.0, 'vulkan', 'medium') == 0.0
    # Denoise off (a candidate) holds it: each combination of the ladder with it on comes once
    on = qt.combinations(qt.Plan(allowed=qt.SHIPPED | {'denoise'}))
    assert len(on) == len({frozenset(c) for c in on}) and all(len(c) == len(set(c)) for c in on)


def test_denoise_is_named_where_fit_gives_something_up_for_it():
    """Denoise is never stepped down as shipped, so on a slower GPU Fit gives up the other stages to make room for
    it: denoise_cause says so where the frame without Denoise's passes would need less (design 11.20), and the Fit
    line, the Noise reduction row and the player's note say what it costs."""
    budget = 1000 / 59.94
    cost = qt.Costs(20.0, double=9.0, denoise=6.0)
    decision = qt.decide(cost, budget, UP2)
    assert decision.steps == ('double',)
    cause = qt.denoise_cause(cost, budget, decision, UP2)
    assert cause == qt.Cause(6.0, (), False)
    assert qt.line(True, decision.steps, False, cost, budget, 59.94, denoise=cause) == (
        'Upscale in place of Double · 20.0 of 16.7 ms per frame at 59.94 fps · '
        'without Denoise (6.0 ms) the frame would fit with nothing given up')
    assert qt.denoise_costs(cause, decision.steps) == ' · costs Double on this GPU'
    assert qt.denoise_note(cause, decision.steps, budget) == (
        'Noise reduction costs Double on this GPU: Denoise takes 6.0 ms of each 16.7 ms frame. Without it, the frame '
        'would fit with nothing given up.')
    # without Denoise, Restore luma only would have been enough
    cost = qt.Costs(20.0, double=9.0, restore=2.0, restore_chroma=1.5, denoise=3.0)
    decision = qt.decide(cost, budget, UP2)
    cause = qt.denoise_cause(cost, budget, decision, UP2)
    assert decision.steps == ('double',) and cause == qt.Cause(3.0, ('restore_chroma',), False)
    assert qt.denoise_without(cause, decision.steps) == (
        'without Denoise (3.0 ms) the frame would fit with Restore luma only')
    assert qt.denoise_given(cause, decision.steps) == ('double',)
    # frames drop with Denoise, and would not without it
    cost = qt.Costs(25.0, denoise=10.0)
    decision = qt.decide(cost, budget, UP2)
    cause = qt.denoise_cause(cost, budget, decision, UP2)
    assert not decision.fits and cause == qt.Cause(10.0, (), True)
    assert qt.line(True, (), True, cost, budget, 59.94, denoise=cause).endswith(
        'so nothing is given up · without Denoise (10.0 ms) the frame would fit')
    assert qt.denoise_costs(cause, ()) == ' · frames drop with it'
    assert qt.denoise_note(cause, (), budget) == (
        'Frames drop with Noise reduction on this GPU: Denoise takes 10.0 ms of each 16.7 ms frame. Without it, the '
        'frame would fit.')
    # not why: the same steps without it, frames that would drop without it too, Denoise not running, Fit turning
    # Denoise off itself (its own row says so), and Denoise's own Temporal step
    cost = qt.Costs(30.0, double=20.0, denoise=0.5)
    assert qt.denoise_cause(cost, budget, qt.decide(cost, budget, UP2), UP2) is None
    cost = qt.Costs(40.0, denoise=5.0)
    assert qt.denoise_cause(cost, budget, qt.decide(cost, budget, UP2), UP2) is None
    cost = qt.Costs(20.0, double=9.0)
    assert qt.denoise_cause(cost, budget, qt.decide(cost, budget, UP2), UP2) is None
    assert qt.denoise_cause(qt.Costs(20.0, denoise=6.0), budget, qt.Decision(('denoise',), True, 14.0), UP2) is None
    cost = qt.Costs(17.0, denoise=6.0, temporal=0.8)
    decision = qt.decide(cost, budget, UP2)
    assert decision.steps == ('denoise_temporal',) and qt.denoise_cause(cost, budget, decision, UP2) is None
    assert qt.denoise_costs(None, ()) == ''
    # an earlier take of Denoise's own step is not named as what the frame would need without Denoise
    cause = qt.Cause(7.2, ('denoise_temporal',), False)
    assert qt.denoise_without(cause, ('denoise_temporal', 'double')) == (
        'without Denoise (7.2 ms) the frame would fit with nothing given up')
    assert qt.denoise_note(cause, ('denoise_temporal', 'double'), budget).endswith('would fit with nothing given up.')


def denoise_passes(reply, ms):
    reply['fresh'].append({'desc': 'luxacris denoise 1', 'avg': ms * 1e6})
    return reply


def test_the_player_says_where_denoise_costs_another_stage_or_drops_frames(player):
    """On a slower GPU at 4K Denoise can take more of the frame than the stages Fit gives up: the Noise reduction row
    and status, the Fit line and the Playback log say so, and the player's note once a launch (design 11.20); the
    next file starts afresh."""
    play(player)
    player.set_picture({'denoise': True})
    without_stream(player)
    assert player.denoise_active
    # 10 ms at 120 fps (8.3 ms): all of Restore makes it fit; without Denoise's 3 ms nothing would be needed
    slow = denoise_passes(passes(ry=1.0, rc=1.0, rest=5.0), 3.0)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('restore_chroma', 'restore')
    assert player.picture_values()['denoise'].endswith(' · costs Restore on this GPU')
    assert ' · costs Restore on this GPU · ' in player.denoise_status
    assert player.gpu_fit_line().endswith('without Denoise (3.0 ms) the frame would fit with nothing given up')
    note = ('Noise reduction costs Restore on this GPU: Denoise takes 3.0 ms of each 8.3 ms frame. Without it, the '
            'frame would fit with nothing given up.')
    assert player.message_banner.message() == note and player.message_banner.isVisibleTo(player)
    assert f'Player: Fit to this GPU: {note}' in player.notes
    player.compare.setChecked(True)
    assert player._tier_denoise_cause() is None
    player.compare.setChecked(False)
    # a take for another reason forgets what an undone take found under the same steps
    found = player._tier_denoise[player.tier_steps]
    player._tier_denoise[('double',)] = found
    taken, player.tier_steps = player.tier_steps, ()
    player._tier_take(('double',), 8.3, 10.0, cached=False)
    assert ('double',) not in player._tier_denoise
    player.tier_steps = taken
    # another Denoise (Temporal turned on): what the earlier one was found to take is not its own
    player.set_picture({'denoiseTemporal': True})
    assert player._tier_denoise == {} and player._tier_denoise_cause() is None
    # the next file: frames drop with Denoise (12 ms, Restore saves 2), and Restore luma only would do without it
    player._event({'event': 'start-file'})
    play(player)
    player.message_banner.hide()
    assert player._tier_denoise_cause() is None and not player.picture_values()['denoise'].endswith('on this GPU')
    slow = denoise_passes(passes(ry=1.0, rc=1.0, rest=7.0), 3.0)
    read(player, slow)
    read(player, slow)
    assert player.tier_drops and player.tier_steps == ()
    assert player.picture_values()['denoise'].endswith(' · frames drop with it')
    assert player.gpu_fit_line().endswith('without Denoise (3.0 ms) the frame would fit with Restore luma only')
    assert not player.message_banner.isVisibleTo(player)            # once a launch
    assert player.notes[-2].startswith('Player: Frames drop')
    assert player.notes[-1].startswith('Player: Fit to this GPU: Frames drop with Noise reduction')
    # Keep my choices: said where the frame would fit without Denoise (12 ms with 4 ms of it), not where it would
    # not (12 ms with 3 ms of it)
    player.set_picture({'gpuFit': 'Keep my choices'})
    read(player, slow)
    read(player, slow)
    assert player.tier_drops and 'without Denoise' not in player.gpu_fit_line()
    slow = denoise_passes(passes(ry=1.0, rc=1.0, rest=6.0), 4.0)
    read(player, slow)
    read(player, slow)
    assert player.gpu_fit_line() == ('Keep my choices · frames drop · 12.0 of 8.3 ms per frame at 120 fps · '
                                     'without Denoise (4.0 ms) the frame would fit')


@needs_double
def test_denoise_without_temporal_keeps_the_chains_key(player):
    """Denoise without Temporal is a shipped step: the chain's key names Denoise with Temporal, as without the
    step, so the chain is looked up and cached as the other steps' are."""
    play(player)
    player.set_picture({'denoise': True, 'denoiseTemporal': True})
    key = player._tier_key
    assert key is not None and 'temporal' in Path(player.denoise_active).name
    player.tier_steps = ('denoise_temporal',)
    player.apply_picture()
    assert 'temporal' not in Path(player.denoise_active).name and player._tier_key == key
    assert player.picture_values()['denoise'].endswith(' · temporal too slow')
    assert not any('not cached' in n for n in player.notes)
    # the cache's whole chain runs Temporal: judged again with the step taken, its saving still counts, and no
    # other step is taken for it (a reading taken with the step has no Temporal)
    cost = qt.Costs(42.0, denoise=10.0)
    whole = player._with_estimates(cost, whole=True)
    assert whole.temporal > 0 and player._with_estimates(cost).temporal == 0
    # the renderer's share at the level chosen (keeps grain, then removes grain)
    api = player.render_api()
    assert api in ('vulkan', 'd3d11')
    assert whole.temporal == pytest.approx(10.0 * qt.TEMPORAL_SHARE[(api, 'medium')])
    player.denoiser.setCurrentText("Denoise · removes grain")
    assert player._with_estimates(cost, whole=True).temporal == pytest.approx(10.0 * qt.TEMPORAL_SHARE[(api, 'strong')])
    player.denoiser.setCurrentText("Denoise · keeps grain")
    # before the step, with Temporal running (its mode named with Temporal): the saving Fit predicts for the step
    player.tier_steps = ()
    player.apply_picture()
    assert 'temporal' in Path(player.denoise_active).name
    assert player._with_estimates(cost).temporal == pytest.approx(10.0 * qt.TEMPORAL_SHARE[(api, 'medium')])
    player.tier_steps = ('denoise_temporal',)
    player.apply_picture()
    budget = whole.frame - whole.temporal / 2
    assert qt.decide(whole, budget, player.scale_state, player.tier_steps, whole=True).steps == ()


# ---------------------------------------------------------------- the step up: Double Max in Double Movie's place
MOVIE = dict(dbl=3.0, rest=1.5, mma=' mma')      # the default chain: 4.5 ms a frame; Double Max estimated 13.6 ms
MAX = dict(dbl=12.0, rest=1.5, mma=' mma')       # the chain with Double Max: 13.5 ms


def play_vulkan(window, fps=24.0):
    """The default chain (Double is Double Movie) on Vulkan matrix cores, at 24 fps: 41.7 ms a frame."""
    play(window, fps=fps)
    window.gpu_context = 'winvk'
    window.apply_picture()
    assert window.doubler_model == 'clean', window.doubler_off


@needs_double
@needs_max
def test_double_max_can_run_after_the_output_depth_changes(player, monkeypatch):
    play_vulkan(player, fps=60)
    monkeypatch.setattr(player, 'display_bits', lambda: 10)
    player._swapchain('rgba8')
    player.set_picture({'dither': 'Error diffusion', 'artifacts': False, 'chroma': 'bilinear'})
    only_ladder_steps(player, 'dither')
    slow = passes(dbl=1, rest=14, mma=' mma')
    slow['fresh'].append({'desc': 'luxacris dither 8-bit', 'avg': 3e6})
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('dither',)
    player._swapchain('rgb10a2')
    fast = passes(dbl=1, rest=2.1, mma=' mma')
    read(player, fast)
    read(player, fast)
    assert player.doubler_up and player._tier_in_effect() == ()
    player._swapchain('rgba8')
    assert player._tier_in_effect() == ('dither',) and not player.doubler_up


@pytest.mark.parametrize('first,later', [('restore_chroma', 'restore'), ('max', 'double')])
def test_a_later_step_keeps_what_it_turns_off(player, first, later):
    from luxacris import config
    if first == 'max':
        player._set_rescale_policy(config.rescale_policy({'double': config.DOUBLER_MAX}), apply=False)
    play(player, fps=120)
    if first == 'max':
        player.gpu_context = 'winvk'
        player.apply_picture()
        assert player.doubler_model == 'max'
        replies = [passes(dbl=12, rest=0.5, mma=' mma'), passes(dbl=6, rest=4, mma=' mma')]
    else:
        replies = [passes(ry=1, rc=1, rest=7), passes(ry=2, rest=7)]
    only_ladder_steps(player, first, later)
    for reply, expected in zip(replies, [(first,), (first, later)]):
        read(player, reply)
        read(player, reply)
        assert player.tier_steps == expected
    read(player, passes(rest=7))
    line = player.gpu_fit_line()
    before = len(player.notes)
    player.presets.command({'op': 'step', 'id': first, 'on': False})
    assert player.tier_steps == (first, later) and player.gpu_fit_line() == line
    assert not any('undone' in note for note in player.notes[before:])


@pytest.mark.parametrize('mode', ['prune', 'cumulative'])
def test_restore_off_keeps_its_chroma_saving_and_sharpen(player, mode):
    play(player, fps=60)
    player.set_picture({'artifacts': True, 'chroma': 'bilinear', 'sharpen': True, 'sharpener': 'Medium'})
    only_ladder_steps(player, 'restore_chroma', 'restore', 'sharpen')
    player.presets.command({'op': 'mode', 'mode': mode})
    reply = passes(dbl=6, ry=5, rc=4, rest=10.3)
    reply['fresh'].append({'desc': 'luxacris sharpen (medium)', 'avg': 0.2e6})
    read(player, reply)
    read(player, reply)
    assert player.tier_steps == ('restore_chroma', 'restore')
    read(player, passes(dbl=6, rest=10.5))
    signature, line = player._picture_signature, player.gpu_fit_line()
    notes = len(player.notes)
    player.presets.command({'op': 'step', 'id': 'restore_chroma', 'on': False})
    assert player.sharpen_strength == 'medium' and player._picture_signature == signature
    assert '16.5 of' in line and player.gpu_fit_line() == line
    assert qt.predict(qt.cache().get(player._tier_key), player.tier_steps, player.scale_state) == pytest.approx(16.5)
    assert not any('undone' in note for note in player.notes[notes:])


@pytest.mark.parametrize('mode', ['cumulative', 'prune'])
def test_a_kept_step_remembers_its_original_entry_when_it_returns(player, mode):
    play(player, fps=60)
    player.set_picture({'rescaleDouble': 'double-stream', 'artifacts': True, 'chroma': 'bilinear'})
    only_ladder_steps(player, 'restore', 'restore_chroma')
    player.presets.command({'op': 'mode', 'mode': mode})
    player.presets.command({'op': 'move', 'id': 'restore', 'by': -1})
    read(player, passes(dbl=4, rc=3, rest=12))
    read(player, passes(dbl=4, rc=3, rest=12))
    for step, on in [('restore', False), ('restore', True), ('restore_chroma', False)]:
        player.presets.command({'op': 'step', 'id': step, 'on': on})
        assert player.tier_steps == ('restore_chroma',)
    player.presets.command({'op': 'step', 'id': 'restore', 'on': False})
    assert not player.tier_steps


@pytest.mark.parametrize('api', ['d3d11', 'winvk'])
@pytest.mark.parametrize('choice', ['denoiseTemporal', 'denoise'])
def test_the_temporal_step_follows_the_picture_switches(player, api, choice):
    play(player, fps=60)
    player.gpu_context = api
    player.set_picture({'artifacts': False, 'chroma': 'bilinear', 'denoise': True, 'denoiseTemporal': True})
    reply = passes(dbl=1, rest=12.8, mma=' mma' if player.doubler_mma else '')
    reply['fresh'].append({'desc': 'luxacris denoise 1', 'avg': 3e6})
    read(player, reply)
    read(player, reply)
    assert player.tier_steps == ('denoise_temporal',)
    assert player.picture_values()['gpuFit'] == 'Auto · 1 step down'
    player.set_picture({choice: False})
    for _ in range(2):
        assert 'Denoise without Temporal' not in player.gpu_fit_line()
        assert 'step down' not in player.picture_values()['gpuFit']
        assert 'too slow' not in player._denoise_value()
        read(player, passes(dbl=1, rest=10, mma=' mma' if player.doubler_mma else ''))
    assert player.tier_steps == ('denoise_temporal',)
    player.set_picture({choice: True})
    assert player.picture_values()['gpuFit'] == 'Auto · 1 step down'
    assert 'Denoise without Temporal' in player.gpu_fit_line() and 'temporal too slow' in player._denoise_value()


def test_a_cached_picture_with_dither_stepped_uses_its_own_motion_budget(player, monkeypatch):
    stepped_motion(player, monkeypatch, 'partial', fps=24)
    player.set_motion_cap(40, apply=False)
    player.set_picture({'chroma': 'bilinear', 'artifacts': False, 'dither': 'Error diffusion'})
    monkeypatch.setattr(type(player), '_output_float32_carried', lambda self: True)
    ten_bit_error_diffusion(player)
    only_ladder_steps(player, 'dither10', 'double')
    player.presets.command({'op': 'mode', 'mode': 'cumulative'})
    # Measure the cacheable stepped picture's key, then return to the full picture.
    player._tier_take(('dither10',), 3, 3.8, cached=False)
    player.apply_picture()
    stepped = player._tier_step_key
    player._tier_reset()
    player.apply_picture()
    whole = qt.Costs(3.8, double=2.5, dither10=1.05, between=5.99, arrival=5.99)
    after = qt.Costs(3.8, double=2.5, between=5.35, arrival=5.35)
    before = player.frame_budget((whole.between, whole.arrival))
    assert before < whole.frame == after.frame < player.frame_budget((after.between, after.arrival))
    assert stepped and qt.cache().put(stepped, after, steps=('dither10',))
    player._tier_reading(whole)
    player._tier_reading(whole)
    assert player._tier_step_key == stepped and player.tier_steps == ('dither10',)
    assert player.doubler_model == 'clean' and player.motion_runs.step.rate == 40


@pytest.mark.parametrize('stepped', [False, True], ids=['whole', 'stepped'])
def test_cached_restore_steps_remember_the_ladder_entry(player, stepped):
    play(player, fps=60)
    player.set_picture({'rescaleDouble': 'double-stream', 'artifacts': True, 'chroma': 'chroma'})
    only_ladder_steps(player, 'chroma', 'restore')
    if stepped:
        player._tier_take(('chroma',), 1000 / 60, 20, cached=False)
        player.apply_picture()
    key = player._tier_step_key if stepped else player._tier_key
    assert key and qt.cache().put(key, qt.Costs(22, restore=6, restore_chroma=6))
    player._tier_judged = None
    player.apply_picture()
    assert player.tier_cached and 'restore_chroma' in player.tier_steps
    notes = len(player.notes)
    player.presets.command({'op': 'step', 'id': 'deband', 'on': True})
    assert 'restore_chroma' in player.tier_steps
    assert not any('undone' in note for note in player.notes[notes:])


def test_a_batched_picture_says_what_denoise_costs_when_applied(player, monkeypatch):
    single_stage(player, denoise=True, sharpen=True, sharpener='Medium')
    banners = []
    monkeypatch.setattr(player.message_banner, 'show_message', lambda text, *args: banners.append(text))
    reply = passes(rest=11)
    reply['fresh'] += [{'desc': 'luxacris ' + stage, 'avg': 5e6} for stage in ('sharpen (medium)', 'denoise 1')]
    player._picture_batch = True
    read(player, reply)
    read(player, reply)
    reason = 'Noise reduction costs Sharpen'
    assert player.tier_steps == ('sharpen',) and not any(reason in note for note in player.notes)
    player._picture_batch = False
    player.apply_picture()
    assert sum(reason in note for note in player.notes) == sum(reason in banner for banner in banners) == 1


def test_restore_luma_only_taken_again_follows_its_new_entry(player):
    play(player, fps=60)
    only_ladder_steps(player, 'restore', 'restore_chroma')
    player._tier_take(('restore_chroma',), 16, 19, cached=False, parents={'restore_chroma': 'restore'})
    assert player._tier_undo(42) and not player.tier_steps
    player._tier_take(('restore_chroma',), 16, 19, cached=False)
    player.presets.command({'op': 'step', 'id': 'restore_chroma', 'on': False})
    assert not player.tier_steps


@pytest.mark.parametrize('mode', ['least', 'ranked'])
def test_taking_every_helpful_step_remembers_which_entry_allowed_it(mode):
    parents = {}
    plan = qt.Plan(mode=mode, nothing='most', allowed=frozenset({'restore'}))
    result = qt.decide(qt.Costs(23, restore=3, restore_chroma=3), 16, plan=plan, parents=parents)
    assert result == qt.Decision(('restore_chroma',), False, 20)
    assert parents == {'restore_chroma': 'restore'}


def test_another_step_with_sharpen_off_waits_for_a_fresh_reading(player):
    play(player, fps=60)
    player.set_picture({'sharpen': True, 'sharpener': 'Medium', 'artifacts': True})
    player._tier_take(('sharpen',), 16, 19, cached=False)
    player.apply_picture()
    read(player, passes(ry=2, rc=3, rest=15))
    read(player, passes(ry=2, rc=3, rest=15))
    assert 'restore' in player.tier_steps and 'sharpen' in player.tier_steps
    assert player.tier_cost is None and '20.0 of' not in player.gpu_fit_line()


def test_temporal_names_the_enhancement_layer_after_a_fit_step(player, monkeypatch):
    from dataclasses import replace
    single_stage(player, denoise=True, denoiseTemporal=True)
    player._tier_take(('denoise_temporal',), 16, 18, cached=False)
    player.apply_picture()
    player.denoise_format = replace(player.denoise_format, after='EL')
    monkeypatch.setattr(player, '_denoise_memory_short', lambda: True)
    assert player._denoise_label().endswith('temporal not with the enhancement layer')


@pytest.mark.parametrize('mode', ['cumulative', 'prune'])
def test_a_cached_new_track_can_add_chroma_to_restore_off(mode):
    # Restore off was taken on a track with luma passes only. The new track's whole-chain entry
    # also includes chroma. Its 6 ms can be saved through the Restore off already taken.
    parents = {}
    plan = qt.Plan(mode=mode, allowed=frozenset({'restore', 'sharpen'}))
    first = qt.decide(qt.Costs(19, restore=4), 16, plan=plan)
    assert first.steps == ('restore',)
    result = qt.decide(qt.Costs(24, restore=9, restore_chroma=6), 16, taken=first.steps, whole=True,
                       plan=plan, parents=parents)
    assert result == qt.Decision(('restore_chroma',), True, 15)
    assert parents == {'restore_chroma': 'restore'}


@pytest.mark.parametrize('child,holder', [('restore_chroma', 'restore'), ('stream', 'double')])
@pytest.mark.parametrize('ease', ['budget', 'speed'])
def test_giving_back_a_holder_rechecks_the_remaining_step(player, child, holder, ease):
    play(player, fps=60)
    player.set_picture({'artifacts': True, 'chroma': 'bilinear'})
    only_ladder_steps(player, child, holder)
    if child == 'stream':
        first, second = passes(dbl=10, ry=.6, rc=.4, rest=11.7), passes(dbl=5, rc=.4, rest=13.4)
    else:
        first, second = passes(dbl=5, ry=4, rc=4.3, rest=7.6), passes(dbl=7, ry=4, rest=7.9)
    for reply, steps in [(first, (child,)), (second, (child, holder))]:
        read(player, reply)
        read(player, reply)
        assert player.tier_steps == steps
    if child == 'stream':
        player.presets.command({'op': 'lock', 'stage': 'restore', 'on': True})
    else:
        player.presets.command({'op': 'step', 'id': child, 'on': False})
    assert player.tier_steps == (child, holder)
    notes = len(player.notes)
    if ease == 'speed':
        player.speed.setValue(0.8)
        player._tier_rate_changed()
    else:
        assert player._tier_undo(1000 / 48)
        player.apply_picture()
    assert not player.tier_steps and player.doubler_model == 'clean'
    assert any(qt.STEP_NAMES[child] + ' undone' in n and 'no longer allows' in n for n in player.notes[notes:])


def test_changing_motion_gives_back_the_step_its_later_decision_held(player):
    play(player, fps=60)
    player._tier_take(('restore_chroma',), 16, 23, cached=False)
    player._tier_motion_taken.append((None, 60, len(player._tier_taken)))
    player._tier_take(('restore',), 10, 16, cached=False)
    player.apply_picture()
    player.presets.command({'op': 'step', 'id': 'restore_chroma', 'on': False})
    assert player.tier_steps == ('restore_chroma', 'restore')
    player.motion_fit = (3840, 2160, 'partial', 120, 60, 120)
    player._tier_motion_keep((1920, 1080), 'partial', 120)
    assert not player.tier_steps
    assert any('Restore luma only undone' in n and 'no longer allows' in n for n in player.notes)


def test_losing_double_stream_checks_the_current_preset(player, monkeypatch):
    play(player, fps=60)
    player.set_picture({'chroma': 'spline36'})
    only_ladder_steps(player, 'bilinear', 'stream')
    player.presets.command({'op': 'when', 'id': 'bilinear', 'condition': 'hfr'})
    player._tier_take(('bilinear', 'stream'), 16, 21, cached=False)
    player.apply_picture()
    assert player.props['cscale'] == 'bilinear'

    # The rate condition changes before the shader is built. The new picture must also update its scaler.
    player.video_fps = 24
    assert 'bilinear' not in player.presets.plan().allowed
    double = player._doubler_shader

    def lose_stream(bypass):
        if 'stream' in player.tier_steps:
            player._tier_stream_lose('failed on this GPU')
        return double(bypass)

    monkeypatch.setattr(player, '_doubler_shader', lose_stream)
    player.apply_picture()
    assert not player.tier_steps and player.props['cscale'] == 'spline36'
    assert any(qt.STEP_NAMES['bilinear'] + ' undone' in n and 'no longer allows' in n for n in player.notes)


def test_a_locked_restore_step_cannot_hold_its_chroma_step(player):
    play(player, fps=60)
    player._tier_take(('restore_chroma', 'restore'), 16, 21, cached=False)
    player.presets.command({'op': 'lock', 'stage': 'restore', 'on': True})
    assert not player.tier_steps


def switch_track_with_restore_off(player, mode, sharpen):
    play(player, fps=60)
    player.set_picture({'chroma': 'bilinear', 'sharpen': True, 'sharpener': 'Medium'})
    only_ladder_steps(player, 'restore', 'sharpen')
    player.presets.command({'op': 'mode', 'mode': mode})
    key = player._tier_key

    def track(params):
        player._event({'event': 'property-change', 'name': 'video-params', 'data': params})

    track({**HD, 'pixelformat': 'yuv422p'})
    assert key != player._tier_key
    slow = passes(dbl=4, ry=4, rest=11)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('restore',)
    assert qt.cache().put(key, qt.Costs(25.5, restore=9, restore_chroma=6, sharpen=sharpen))
    track(HD)
    return key


@pytest.mark.parametrize('mode', ['prune', 'cumulative'])
@pytest.mark.parametrize('sharpen', [0.2, 0.0])
def test_restore_off_on_a_new_track_keeps_sharpen_when_the_frame_fits(player, mode, sharpen):
    switch_track_with_restore_off(player, mode, sharpen)
    assert player.sharpen_strength == 'medium'
    assert 'Restore off' in player.gpu_fit_line() and 'Restore luma only' not in player.gpu_fit_line()
    assert player.picture_values()['gpuFit'] == 'Auto · 1 step down'


@pytest.mark.parametrize('mode', ['prune', 'cumulative'])
def test_the_new_tracks_chroma_step_remembers_its_entry_through_ladder_edits(player, mode):
    key = switch_track_with_restore_off(player, mode, 0.2)
    # Give the whole picture room. An edit can now give back Restore off while keeping its chroma step.
    assert qt.cache().put(key, qt.Costs(12))
    for step, on in [('restore_chroma', True), ('restore', False), ('restore', True), ('restore_chroma', False)]:
        player.presets.command({'op': 'step', 'id': step, 'on': on})
    assert player.tier_steps == ('restore_chroma',) and 'Restore luma only' in player.gpu_fit_line()


def test_a_stepped_picture_without_redraws_keeps_double_with_the_frames_rendered_ahead(player, monkeypatch):
    ahead_player(player, monkeypatch)
    player._tier_ahead = True
    player.set_picture({'chroma': 'bilinear', 'artifacts': True})
    only_ladder_steps(player, 'restore_chroma', 'double')
    player.presets.command({'op': 'mode', 'mode': 'cumulative'})
    player._tier_take(('restore_chroma',), 40, 45, cached=False)
    player.apply_picture()
    key = player._tier_step_key
    player._tier_reset()
    player.apply_picture()
    shares = (0.5, 0.3, 0.2)
    assert key and qt.cache().put(key, qt.Costs(25, double=12, restore=2, passes=shares), steps=('restore_chroma',))
    whole = qt.Costs(33, double=12, restore=2, restore_chroma=8, between=.12, arrival=.12, passes=shares)
    assert player.frame_budget((.12, .12), shares) == pytest.approx(27.08, abs=.01)
    player._tier_reading(whole)
    player._tier_reading(whole)
    assert player.tier_steps == ('restore_chroma',) and player.doubler_model == 'clean'


@pytest.mark.parametrize('fresh', [0, 40])
def test_a_stepped_picture_uses_its_recorded_passes_when_the_frame_is_rendered_ahead(player, monkeypatch, fresh):
    ahead_player(player, monkeypatch)
    player._tier_ahead = True
    player._tier_take(('restore_chroma',), 16, 30, cached=False)
    player.apply_picture()
    player._tier_between, player._tier_passes = (.12, .12), (.5, .3, .2)
    # A zero fresh timer with a timed output pass still makes a positive reading, with no fresh pass shares.
    reply = {'fresh': [{'desc': 'video', 'avg': fresh * 1e6}],
             'redraw': [{'desc': 'output', 'avg': (40 - fresh) * 1e6}]}
    cost = qt.costs(reply, per_frame=1)._replace(between=0, arrival=0)
    assert cost.frame == 40 and cost.passes == ((1.0,) if fresh else ())
    monkeypatch.setattr(player, '_tier_renders', lambda: 1)
    player._tier_store(cost, again=True)
    assert qt.cache().get(player._tier_step_key).passes == cost.passes
    budgets = []
    decide = player._tier_decide

    def judged(cost, budget, whole=False):
        budgets.append(budget)
        return decide(cost, budget, whole=whole)

    monkeypatch.setattr(player, '_tier_decide', judged)
    player._tier_step_judged = None
    player._tier_judge_stepped(player.frame_budget(), player._tier_rate_key())
    assert budgets == [pytest.approx(player.frame_budget(None, cost.passes))]
    assert budgets[0] < player.frame_budget()


def test_the_motion_step_from_a_saved_picture_reports_its_refresh_time(player, monkeypatch):
    stepped_motion(player, monkeypatch, 'partial', fps=24)
    player._tier_take(('restore_chroma',), 8, 12, cached=False)
    player.apply_picture()
    key = player._tier_step_key
    assert key and qt.cache().put(key, qt.Costs(40, between=3.1, arrival=3.2), steps=('restore_chroma',))
    player._tier_between = (1.2, 1.2)
    player._tier_step_judged = None
    assert player._tier_judge_stepped(player.frame_budget(), player._tier_rate_key())
    assert any('measured before on this GPU' in n and 'Motion 3.1 of' in n for n in player.notes)


def test_a_waiting_denoise_shader_only_shows_its_temporal_step_when_ready(player, monkeypatch):
    single_stage(player, denoise=True, denoiseTemporal=True)
    player._tier_take(('denoise_temporal',), 16, 18, cached=False)
    monkeypatch.setattr(player, '_denoise_waits', lambda shader: True)
    player.apply_picture()
    assert player._denoise_wait and 'Denoise without Temporal' not in player.gpu_fit_line()
    monkeypatch.setattr(player, '_denoise_waits', lambda shader: False)
    player.apply_picture()
    assert 'Denoise without Temporal' in player.gpu_fit_line()


@pytest.mark.parametrize('undo', ['speed', 'motion'])
@pytest.mark.parametrize('keep_chroma_step', [False, True])
def test_the_fit_line_names_the_source_of_the_steps_left_after_an_undo(player, undo, keep_chroma_step):
    play(player, fps=60)
    player.set_picture({'artifacts': True, 'chroma': 'best'})
    only_ladder_steps(player, 'chroma', 'restore_chroma', 'restore')

    def measure(reply):
        read(player, reply)
        read(player, reply)

    # The first play measures the picture with Spline36, including Restore's chroma passes.
    whole = passes(dbl=4, ry=3, rc=.5, best=6, rest=6.5)
    measure(whole)
    assert player.tier_steps == ('chroma',)
    key = player._tier_step_key
    measure(passes(dbl=4, ry=2, rc=7, rest=9))
    assert qt.cache().get(key).frame == 22

    player._tier_reset()
    player.apply_picture()
    assert not player.tier_steps
    measure(whole)
    assert set(player.tier_steps) == {'chroma', 'restore_chroma'} and player.tier_cached
    if undo == 'motion':
        player._tier_motion_taken.append((None, 60, len(player._tier_taken)))
    measure(passes(dbl=7, ry=4, rest=7.9))
    assert 'restore' in player.tier_steps and not player.tier_cached
    if undo == 'motion':
        # A rebuild at the same speed can consult the entry for Spline36 again.
        # Give that chain room so a second decision cannot take Restore luma only straight back.
        assert qt.cache().put(key, qt.Costs(12), steps=('chroma',))
    if not keep_chroma_step:
        player.presets.command({'op': 'step', 'id': 'restore_chroma', 'on': False})
    if undo == 'speed':
        player.speed.setValue(.8)
        player._tier_rate_changed()
    else:
        player.motion_fit = (3840, 2160, 'partial', 120, 60, 120)
        player.apply_picture()
    assert set(player.tier_steps) == ({'chroma', 'restore_chroma'} if keep_chroma_step else {'chroma'})
    assert ('measured before on this GPU' in player.gpu_fit_line()) is keep_chroma_step


def test_part_of_a_cached_decision_keeps_the_same_label_after_another_step_is_given_back(player):
    play(player, fps=30)
    player.set_picture({'sharpen': True, 'sharpener': 'Medium', 'denoise': True})
    only_ladder_steps(player, 'restore_chroma', 'restore', 'sharpen', 'denoise')
    player._tier_take(('restore_chroma', 'restore', 'sharpen'), 33, 40, cached=True,
                      parents={'restore_chroma': 'restore'})
    player.apply_picture()
    player.presets.command({'op': 'step', 'id': 'restore', 'on': False})
    kept = player.tier_steps
    assert set(kept) == {'restore_chroma', 'sharpen'} and 'measured before' not in player.gpu_fit_line()
    player._tier_take(('denoise',), 16, 20, cached=False)
    player.apply_picture()
    assert player._tier_undo(33)
    player.apply_picture()
    assert player.tier_steps == kept and 'measured before' not in player.gpu_fit_line()


@pytest.mark.parametrize('first_cached', [True, False])
def test_losing_double_stream_keeps_the_source_of_the_remaining_step(player, first_cached):
    play(player, fps=60)
    player.set_picture({'chroma': 'chroma'})
    player._tier_take(('chroma',), 16, 22, cached=first_cached)
    player._tier_take(('stream',), 16, 19, cached=not first_cached)
    player.apply_picture()
    assert player._stream_stepped
    player._tier_stream_lose('failed on this GPU')
    player.apply_picture()
    assert player.tier_steps == ('chroma',)
    assert ('measured before on this GPU' in player.gpu_fit_line()) is first_cached


def test_a_step_taken_live_after_a_lock_does_not_recover_its_old_cached_label(player):
    play(player, fps=60)
    player._tier_take(('restore',), 16, 20, cached=True)
    player.apply_picture()
    assert 'measured before on this GPU' in player.gpu_fit_line()
    for lock in (True, False):
        player.presets.command({'op': 'lock', 'stage': 'restore', 'on': lock})
        assert not player.tier_steps
    player._tier_take(('restore',), 16, 21, cached=False)
    player.apply_picture()
    assert 'Restore off' in player.gpu_fit_line() and 'measured before' not in player.gpu_fit_line()


def test_a_lock_then_unlock_does_not_restore_an_old_step_when_playback_slows(player):
    play(player, fps=30)
    player.set_picture({'sharpen': True, 'sharpener': 'Medium'})
    player._tier_take(('restore',), 1000 / 30, 40, cached=False)
    player.speed.setValue(2)
    player._tier_take(('sharpen',), 1000 / 60, 20, cached=False)
    player.apply_picture()
    for lock in (True, False):
        player.presets.command({'op': 'lock', 'stage': 'restore', 'on': lock})
        assert player.tier_steps == ('sharpen',)
    player.speed.setValue(1)
    player._tier_rate_changed()
    # Sharpen's stored time was measured with Restore off.
    assert player.tier_steps == ('sharpen',) and 'rca' in player.active_shaders


def test_giving_sharpen_back_discards_the_dropping_pictures_readings(player):
    play(player, fps=60)
    player.set_picture({'sharpen': True, 'sharpener': 'Medium'})
    only_ladder_steps(player, 'sharpen')
    player._tier_take(('sharpen',), 16, 21, cached=False)
    player.apply_picture()
    for _ in range(3):
        read(player, passes(rest=21))
    assert player.tier_drops and player.tier_cost.frame == 21 and player._tier_misses
    player.presets.command({'op': 'step', 'id': 'sharpen', 'on': False})
    assert player.sharpen_strength == 'medium'
    assert (player.tier_cost, player.tier_drops, player._tier_misses, player._tier_last) == (None, False, 0, None)


def test_giving_back_double_stream_and_motions_cap_sends_the_deinterlace_change_once(player, monkeypatch):
    play(player, fps=60)
    player.set_picture({'deinterlace': 'Off'})
    player.set_picture({'deinterlace': 'Auto', 'sharpen': True, 'sharpener': 'Medium'})
    player._tier_take(('stream',), 16, 21, cached=False)
    player._tier_motion_taken.append((None, 60, len(player._tier_taken)))
    player._tier_take(('sharpen',), 12, 16, cached=False)
    player.apply_picture()
    assert player.props['deinterlace'] == 'auto' and player._stream_stepped and player.sharpen_strength is None
    player.motion_fit = (3840, 2160, 'partial', 120, 60, 120)
    double = player._doubler_shader
    send = player.backend.set
    sent = []

    def lose_stream(bypass):
        if 'stream' in player.tier_steps:
            player._tier_stream_lose('failed on this GPU')
        return double(bypass)

    def record(key, value):
        sent.append((key, value))
        return send(key, value)

    monkeypatch.setattr(player, '_doubler_shader', lose_stream)
    monkeypatch.setattr(player.backend, 'set', record)
    player.set_picture({'deinterlace': 'Off'})
    assert not player.tier_steps and player.motion_fit is None and player.sharpen_strength == 'medium'
    assert [v for k, v in sent if k == 'deinterlace'] == ['no']
    assert sum(k == 'glsl-shaders' for k, _ in sent) == 1


@needs_double
@needs_stream
@pytest.mark.parametrize('mode', ['ranked', 'cumulative', 'prune'])
def test_upscale_chosen_from_an_earlier_play_keeps_its_label_with_double_stream_hidden(player, mode):
    play(player, fps=60)
    player.set_picture({'artifacts': False, 'chroma': 'bilinear'})
    player.presets.command({'op': 'mode', 'mode': mode})
    if mode != 'ranked':
        only_ladder_steps(player, 'stream', 'double')
    key = player._tier_key
    slow = passes(dbl=12, rest=10)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('double',) and qt.cache().get(key).frame == 22

    player._tier_reset()
    player.set_picture({'artifacts': True})
    slow = passes(dbl=10, ry=.6, rc=.4, rest=11.7)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('stream',) and player.doubler_model == 'streamed'
    player.set_picture({'artifacts': False})
    assert player._tier_key == key and 'upscale' in player.active_shaders
    assert player.gpu_fit_line().startswith('Upscale in place of Double (measured before on this GPU)')


@pytest.mark.parametrize('temporal', [True, False])
def test_denoise_off_chosen_from_an_earlier_measurement_is_labelled(player, temporal):
    single_stage(player, denoise=True, denoiseTemporal=temporal)
    only_ladder_steps(player, 'denoise', 'denoise_temporal')
    assert qt.cache().put(player._tier_key, qt.Costs(22, denoise=8, temporal=3 if temporal else 0))
    player._tier_judged = None
    player.apply_picture()
    assert ('denoise_temporal' in player.tier_steps) is temporal
    assert player._tier_in_effect() == ('denoise',)
    line = player.gpu_fit_line()
    assert 'measured before on this GPU' in line
    player.set_picture({'denoiseTemporal': not temporal})
    assert player.gpu_fit_line() == line


def test_losing_a_hidden_double_stream_step_keeps_upscales_cached_label(player):
    play(player, fps=60)
    player._tier_take(('stream',), 16, 24, cached=False)
    player.apply_picture()
    assert player._stream_stepped
    player._tier_take(('double',), 16, 22, cached=True)
    player.apply_picture()
    line = player.gpu_fit_line()
    assert line.startswith('Upscale in place of Double (measured before on this GPU)')
    # Upscale covers Stream whether its shader was ready or waiting.
    player._stream_stepped = not player._stream_stepped
    assert player.gpu_fit_line() == line
    player._tier_stream_lose('failed on this GPU')
    player.apply_picture()
    assert player.tier_steps == ('double',) and player.gpu_fit_line().startswith(line)
    assert 'Double Stream failed on this GPU' in player.gpu_fit_line()


def test_a_hidden_live_step_leaves_the_cached_chroma_choice_labelled(player):
    play(player, fps=60)
    player.set_picture({'chroma': 'chroma', 'sharpen': False, 'sharpener': 'Medium'})
    player._tier_take(('chroma',), 16, 22, cached=True)
    player.apply_picture()
    player._tier_take(('sharpen',), 16, 20, cached=False)
    player.apply_picture()
    assert player._tier_in_effect() == ('chroma',) and 'measured before on this GPU' in player.gpu_fit_line()
    player.set_picture({'sharpen': True})
    assert player._tier_in_effect() == ('chroma', 'sharpen') and 'measured before' not in player.gpu_fit_line()
    player.set_picture({'sharpen': False})
    assert 'measured before on this GPU' in player.gpu_fit_line()


def test_cached_chroma_keeps_its_label_when_the_viewer_turns_sharpen_off(player):
    play(player, fps=60)
    player.set_picture({'chroma': 'chroma', 'sharpen': True, 'sharpener': 'Medium'})
    player._tier_take(('chroma', 'sharpen'), 16, 22, cached=True)
    player.apply_picture()
    assert player._tier_in_effect() == ('chroma', 'sharpen') and player.tier_cached
    player.set_picture({'sharpen': False})
    assert player._tier_in_effect() == ('chroma',) and 'measured before on this GPU' in player.gpu_fit_line()
    player.set_picture({'sharpen': True})
    assert 'measured before on this GPU' in player.gpu_fit_line()


@pytest.mark.parametrize('first,second', [(True, False), (False, True), (True, True)])
def test_undoing_the_later_choice_restores_the_first_choices_label(player, first, second):
    play(player, fps=30)
    player.set_picture({'chroma': 'chroma', 'sharpen': True, 'sharpener': 'Medium'})
    player._tier_take(('chroma',), 33, 40, cached=first)
    player.apply_picture()
    player._tier_take(('sharpen',), 16, 21, cached=second)
    player.apply_picture()
    assert ('measured before on this GPU' in player.gpu_fit_line()) is second
    assert player._tier_undo(33)
    player.apply_picture()
    assert player.tier_steps == ('chroma',) and ('measured before on this GPU' in player.gpu_fit_line()) is first


def test_giving_back_the_first_of_two_cached_choices_removes_the_label(player):
    play(player, fps=60)
    player.set_picture({'chroma': 'chroma', 'sharpen': True, 'sharpener': 'Medium'})
    for step in ('chroma', 'sharpen'):
        player._tier_take((step,), 16, 22, cached=True)
        player.apply_picture()
        assert player.tier_cached
    player.presets.command({'op': 'step', 'id': 'chroma', 'on': False})
    assert player._tier_in_effect() == ('sharpen',) and 'measured before' not in player.gpu_fit_line()


def test_keep_my_choices_clears_the_label_before_restore_steps_down_live(player):
    play(player, fps=60)
    only_ladder_steps(player, 'restore_chroma')
    key = player._tier_key
    assert qt.cache().put(key, qt.Costs(22, restore=10, restore_chroma=8))
    player._tier_judged = None
    player.apply_picture()
    assert player.tier_steps == ('restore_chroma',) and player.tier_cached
    assert qt.cache().put(key, qt.Costs(12))
    player.set_picture({'gpuFit': 'Keep my choices'})
    player.set_picture({'gpuFit': 'Auto'})
    assert not player.tier_steps
    slow = passes(dbl=4, ry=2, rc=8, rest=8)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('restore_chroma',) and 'measured before' not in player.gpu_fit_line()


def test_slowing_playback_cannot_bring_a_failed_double_stream_back(player):
    play(player, fps=30)
    player.set_picture({'chroma': 'chroma'})
    player._tier_take(('stream',), 1000 / 30, 40, cached=False)
    player.apply_picture()
    assert player._stream_stepped
    player.speed.setValue(2)
    player._tier_take(('chroma',), 1000 / 60, 22, cached=False)
    player.apply_picture()
    player._tier_stream_lose('failed on this GPU')
    player.apply_picture()
    assert player.tier_steps == ('chroma',)
    player.speed.setValue(1)
    player._tier_rate_changed()
    # Chroma's stored time was measured with Double Stream.
    assert player.tier_steps == ('chroma',) and player.doubler_model == 'clean'


def test_giving_back_hidden_sharpen_drops_the_label_for_a_cached_pair(player):
    play(player, fps=60)
    player.set_picture({'chroma': 'chroma', 'sharpen': False, 'sharpener': 'Medium'})
    only_ladder_steps(player, 'chroma', 'sharpen')
    player._tier_take(('chroma', 'sharpen'), 16, 22, cached=True)
    player.apply_picture()
    assert player._tier_in_effect() == ('chroma',) and 'measured before on this GPU' in player.gpu_fit_line()
    player.set_picture({'sharpen': True})
    assert player.tier_cached
    player.set_picture({'sharpen': False})
    player.presets.command({'op': 'step', 'id': 'sharpen', 'on': False})
    assert player.tier_steps == ('chroma',) and 'measured before' not in player.gpu_fit_line()


def test_the_cached_sharpen_choice_is_labelled_only_while_it_changes_the_picture(player):
    play(player, fps=60)
    player.set_picture({'chroma': 'chroma', 'sharpen': False, 'sharpener': 'Medium'})
    player._tier_take(('chroma',), 16, 22, cached=False)
    player.apply_picture()
    player._tier_take(('sharpen',), 12, 18, cached=True)
    player.apply_picture()
    assert player._tier_in_effect() == ('chroma',) and 'measured before' not in player.gpu_fit_line()
    player.set_picture({'sharpen': True})
    assert player._tier_in_effect() == ('chroma', 'sharpen') and 'measured before on this GPU' in player.gpu_fit_line()


@needs_double
@needs_stream
def test_cached_double_stream_keeps_its_label_as_restore_becomes_ready(player, monkeypatch):
    from PySide6.QtWidgets import QApplication

    play(player, fps=30)
    player.output_depth = 8
    player.set_picture({'artifacts': True, 'chroma': 'bilinear', 'sharpen': True, 'sharpener': 'Medium',
                        'deband': False, 'denoise': False, 'dither': 'Blue noise · static'})
    assert player.presets.plan().mode == 'ranked' and player.presets.plan().allowed == qt.ON_AS_SHIPPED
    reply = passes(dbl=10, ry=.6, rc=1.4, rest=12)
    reply['fresh'].append({'desc': 'luxacris sharpen (medium)', 'avg': 4.5e6})
    read(player, reply)
    read(player, reply)
    assert qt.cache().get(player._tier_key).frame == pytest.approx(28.5)
    player._tier_reset()
    player.video_fps = 60
    resize(player, 3840, 2160)   # the queued scaling refresh after preparation still sees the doubling window
    jobs = []
    monkeypatch.setattr(player, '_slow_compile', lambda: True)
    monkeypatch.setattr(player, '_rca_pending', lambda: player._rca_job()[0].sub == (2, 1))
    monkeypatch.setattr(player, '_rca_request', jobs.append)
    player.apply_picture()
    assert player.tier_steps == ('restore_chroma', 'stream', 'sharpen')
    assert player._tier_in_effect() == ('restore_chroma', 'sharpen') and player.tier_cached
    assert jobs[-1][0].sub == (2, 1)
    monkeypatch.setattr(player, '_rca_pending', lambda: False)
    player._rca_warmed(jobs[-1], True)
    QApplication.processEvents()
    assert player.doubler_model == 'streamed' and player._tier_in_effect() == player.tier_steps
    assert 'measured before on this GPU' in player.gpu_fit_line()


def test_cached_temporal_and_sharpen_choices_keep_the_label_as_denoise_becomes_ready(player, monkeypatch):
    single_stage(player, denoise=True, denoiseTemporal=True, sharpen=True, sharpener='Medium')
    only_ladder_steps(player, 'denoise_temporal', 'sharpen')
    monkeypatch.setattr(player, '_denoise_waits', lambda shader: 'denoise_temporal' in player.tier_steps)
    assert qt.cache().put(player._tier_key, qt.Costs(20.5, denoise=8, temporal=3, sharpen=3))
    player._tier_judged = None
    player.apply_picture()
    assert set(player.tier_steps) == {'denoise_temporal', 'sharpen'}
    assert player._tier_in_effect() == ('sharpen',) and player.tier_cached
    monkeypatch.setattr(player, '_denoise_waits', lambda shader: False)
    player.apply_picture()
    assert player._tier_in_effect() == player.tier_steps
    assert 'measured before on this GPU' in player.gpu_fit_line()


def compare_held(window):
    assert window._gpu_fit_value() == 'Auto · held while Compare original is on'
    assert not window.gpu_fit_line() and not window.tier_cached and not window._tier_up_off()


def resume_picture(window, monkeypatch):
    """Record the steps at the submission to mpv, including any intermediate shader list."""
    sent = []
    send = window.backend.set

    def record(name, value):
        if name == 'glsl-shaders':
            sent.append((window.tier_steps, tuple(value)))
        return send(name, value)

    with monkeypatch.context() as patch:
        patch.setattr(window.backend, 'set', record)
        window.toggle_compare()
    assert sent == [(window.tier_steps, tuple(window.props['glsl-shaders']))]


SDR_CHANGES = {
    'Wider colours': {'sdr_wide': True},
    'Brighter SDR': {'sdr_mode': 'brighter', 'sdr_white': 250},
    'Expand to HDR': {'sdr_mode': 'expand'},
}


@pytest.fixture
def display_picture(player, monkeypatch):
    from dataclasses import replace
    from test_sdr_to_hdr import HDR, PQ, SDR, SDR_OUT

    def start(*, restore=False, hdr_video=False, hdr_output=True, fps=60):
        signal = {'gamma': 'pq', 'primaries': 'bt.2020', 'sig-peak': 10.0} if hdr_video else {'primaries': 'bt.709'}
        play(player, fps=fps, params={**HD, **signal})
        player.set_picture({'rescale': False, 'artifacts': restore, 'deband': False, 'denoise': False,
                            'sharpen': not restore, 'sharpener': 'Medium', 'dither': 'Blue noise · static'})
        player.target_params = dict(PQ if hdr_output else SDR_OUT)
        player.display.info = HDR if hdr_output else SDR
        player.display.setup = replace(player.display.setup, mode='hdr10' if hdr_output else 'sdr')
        player.display.apply()
        player.apply_picture()
        assert player._tier_key
        return player

    with monkeypatch.context() as patch:
        patch.setattr(type(player.backend), 'connected', property(lambda _: True))
        patch.setattr(player.display, 'follow_swapchain', lambda: False)
        yield start


def display_reading(frame, restore=False, sharpen=2):
    if restore:
        return passes(ry=2, rc=1, rest=frame - 3)
    timing = passes(rest=frame - sharpen)
    timing['fresh'].append({'desc': 'luxacris sharpen (medium)', 'avg': sharpen * 1e6})
    return timing


@pytest.mark.parametrize('compare', [False, True], ids=['processed', 'Compare'])
@pytest.mark.parametrize('restore, measured, later', [(False, 8.3, 8.4), (True, 8.3, 8.4), (False, None, 14)],
                         ids=['Sharpen', 'Restore', 'first Wider colours reading'])
def test_wider_colours_readings_stay_with_their_display_on_the_next_play(display_picture, monkeypatch,
                                                                        compare, restore, measured, later):
    player = display_picture(restore=restore)
    normal = player._tier_key
    read(player, display_reading(8, restore))
    player._tier_reset()
    player.set_display_setup(osd=False, sdr_wide=True)
    player.apply_picture()
    wide = player._tier_key
    assert wide and wide != normal
    if measured is not None:
        read(player, display_reading(measured, restore))
    if compare:
        player.toggle_compare()
        resume_picture(player, monkeypatch)
    else:
        player.apply_picture()
    read(player, display_reading(later, restore, sharpen=6 if measured is None else 2))
    cache = qt.cache()
    disk = qt.Cache(cache.path, cache.gpu)
    monkeypatch.setattr(qt, 'cache', lambda: disk)
    player._tier_reset()
    player.video_fps = player.display_fps = 120
    player.set_display_setup(osd=False, sdr_wide=False)
    player.apply_picture()
    assert player._tier_key == normal and not player.tier_steps
    assert disk.get(normal).frame == 8
    assert disk.get(wide).frame == pytest.approx(later if measured is None else measured)


@pytest.mark.parametrize('compare', [False, True], ids=['processed', 'Compare'])
@pytest.mark.parametrize('speed', [1, 2])
def test_first_processed_picture_keeps_sharpen_from_the_wider_colours_reading(display_picture, monkeypatch, compare, speed):
    player = display_picture(fps=60 / speed)
    assert qt.cache().put(player._tier_key, qt.Costs(24, sharpen=9))
    player.set_display_setup(osd=False, sdr_wide=True)
    player.apply_picture()
    wide = player._tier_key
    assert qt.cache().put(wide, qt.Costs(14, sharpen=5))
    if compare:
        player.toggle_compare()
        assert player.display.sent['gamut-mapping-mode'] == 'clip'
    player.speed.setValue(speed)
    player._tier_rate_changed()
    if compare:
        resume_picture(player, monkeypatch)
    else:
        player.apply_picture()
    assert player.display.sent['gamut-mapping-mode'] == 'perceptual' and player._tier_key == wide
    assert not player.tier_steps and player.sharpen_strength == 'medium'


@pytest.mark.parametrize('hdr_video, hdr_output, changes', [
    (False, True, {}), *((False, True, choice) for choice in SDR_CHANGES.values()),
    (True, True, {'room': 'dark'}), (True, True, {'room': 'dim'}), (False, False, {'sdr_wide': True}),
], ids=['As SDR', *SDR_CHANGES, 'HDR Dark', 'HDR Dim', 'SDR output'])
def test_the_display_in_the_key_matches_the_processed_output_before_and_after_compare(
        display_picture, monkeypatch, hdr_video, hdr_output, changes):
    from luxacris.display_output import OVERLAY_PROPERTIES
    player = display_picture(hdr_video=hdr_video, hdr_output=hdr_output)
    player.display.ass_srgb = True
    player.display.apply()
    player.set_display_setup(osd=False, **changes)
    player.apply_picture()
    assert player.display.sent == player.display.properties()
    sent = {k: str(v) for k, v in player.display.sent.items() if k not in OVERLAY_PROPERTIES}
    assert player._tier_parts['display'] == sent
    processed = player._tier_key
    player.toggle_compare()
    resume_picture(player, monkeypatch)
    assert player._tier_key == processed and player._tier_parts['display'] == sent


@pytest.mark.parametrize('event', ['Windows notification', 'monitor move', 'reprobe', 'apply with probe'])
@pytest.mark.parametrize('stage', ['Sharpen', 'Restore', 'saved Restore choice'])
def test_fit_follows_the_monitors_sdr_white_at_the_same_size(display_picture, monkeypatch, event, stage):
    from dataclasses import replace
    from luxacris import display_mode, display_probe

    restore, cached = stage != 'Sharpen', stage == 'saved Restore choice'
    player = display_picture(restore=restore)
    old = player._tier_key
    assert player.display.sent['hdr-reference-white'] == 160
    original = player.display.info
    brighter = replace(original, sdr_white_nits=230)
    player.display.info = brighter
    player.display.apply()
    player.apply_picture()
    new = player._tier_key
    assert new != old
    player.display.info = original
    player.display.apply()
    player.apply_picture()
    if cached:
        assert qt.cache().put(new, qt.Costs(23, restore=9, restore_chroma=8))
    submitted = record_shaders(player, monkeypatch)
    player.display.device = 'first'
    monkeypatch.setattr(display_probe, 'display_info', lambda *_: brighter)
    monkeypatch.setattr(display_mode, 'window_device', lambda *_: 'second' if event == 'monitor move' else 'first')
    monkeypatch.setattr(player, 'follow_display_rate', lambda: None)

    def notify():
        if event == 'monitor move':
            player._screen_changed()
        elif event == 'Windows notification':
            player._display_settled()
        elif event == 'reprobe':
            player.display.reprobe()
        else:
            player.display.apply(probe=True)

    notify()
    assert player.display.sent['hdr-reference-white'] == 230 and player._tier_key == new
    assert player.tier_steps == (('restore_chroma',) if cached else ())
    assert submitted == ([tuple(player.props['glsl-shaders'])] if cached else [])
    if not cached:
        read(player, display_reading(8.4, restore))
        cache = qt.cache()
        disk = qt.Cache(cache.path, cache.gpu)
        assert disk.get(old) is None and disk.get(new).frame == pytest.approx(8.4)
    timing, lists = player.tier_cost, submitted.copy()
    notify()
    assert player._tier_key == new and player.tier_cost is timing and submitted == lists


@pytest.mark.parametrize('event', ['Windows HDR off', 'Windows HDR poll', 'output mode'])
def test_fit_follows_mpvs_report_of_the_new_output(display_picture, monkeypatch, event):
    from test_sdr_to_hdr import SDR, SDR_OUT
    player = display_picture(restore=True)
    player.display.target_seen({'gamma': 'pq', 'primaries': 'bt.2020'})
    player.display.target = player.display.signal_report[0]  # mpv reported a PQ output
    hdr = player._tier_key
    submitted = record_shaders(player, monkeypatch)
    if event == 'Windows HDR poll':
        from luxacris import display_probe
        monkeypatch.setattr(display_probe, 'display_info', lambda *_: SDR)
        player.display.poll_hdr()
    elif event == 'Windows HDR off':
        def probe():
            player.display.info = SDR
            return SDR
        monkeypatch.setattr(player.display, 'probe', probe)
        player.display.reprobe()
    else:
        player.set_display_setup(osd=False, mode='sdr')
    intermediate = player._tier_key
    assert intermediate != hdr and player._tier_parts['output'][0] == 'pq'
    player._target_changed(dict(SDR_OUT))
    output = player._tier_key
    assert output != intermediate and player._tier_parts['output'][:2] == [SDR_OUT['gamma'], SDR_OUT['primaries']]
    read(player, display_reading(8.4, restore=True))
    cost = player.tier_cost
    player._target_changed(dict(SDR_OUT))
    assert player._tier_key == output and player.tier_cost is cost and not submitted
    cache = qt.cache()
    disk = qt.Cache(cache.path, cache.gpu)
    assert disk.get(intermediate) is None and disk.get(output).frame == pytest.approx(8.4)


@pytest.mark.parametrize('event', ['reprobe', 'monitor move'])
def test_fit_follows_the_renderer_on_a_monitor_with_the_same_output(display_picture, monkeypatch, event):
    from dataclasses import replace
    from luxacris import display_mode, display_probe

    player = display_picture(restore=True)
    old = player._tier_key
    settings = dict(player.display.sent)
    new_monitor = replace(player.display.info, name='Second display')
    monkeypatch.setattr(display_probe, 'display_info', lambda *_: new_monitor)
    monkeypatch.setattr(display_mode, 'window_device', lambda *_: 'second')
    monkeypatch.setattr(qt, 'rendering_adapter', lambda *_: ('other adapter', 'other driver'))
    monkeypatch.setattr(player, 'follow_display_rate', lambda: None)
    submitted = record_shaders(player, monkeypatch)
    if event == 'reprobe':
        player.display.reprobe()
    else:
        player._screen_changed()
    assert player.display.sent == settings and player._tier_key != old and not submitted
    assert player._tier_parts['gpu'] == ['other adapter', 'other driver']
    read(player, display_reading(8.4, restore=True))
    cost = player.tier_cost
    player.display.reprobe()
    assert player.tier_cost is cost and not submitted


@pytest.mark.parametrize('mode', ['Auto', 'Keep my choices'])
def test_a_new_playback_speed_starts_a_new_streak_even_at_the_same_frame_budget(display_picture, mode):
    player = display_picture(restore=True)
    only_ladder_steps(player)
    player.gpu_fit.setCurrentText(mode)
    player.display_fps = 60
    player._tier_rate_changed()
    slow = display_reading(19, restore=True)
    read(player, slow)
    assert player._tier_misses == 1 and not player.tier_drops
    budget = player.frame_budget()
    player.toggle_compare()
    player.speed.setValue(2)
    player.toggle_compare()
    assert player.frame_budget() == budget and player.tier_cost is None
    read(player, slow)
    assert not player.tier_drops
    read(player, slow)
    assert player.tier_drops


@pytest.mark.parametrize('notification', [True, False], ids=['rate notification', 'first reply at the new rate'])
def test_a_change_of_display_rate_starts_a_new_run_of_fitting_frames(display_picture, notification):
    player = display_picture(restore=True)
    player.gpu_fit.setCurrentText('Keep my choices')
    fast = display_reading(8, restore=True)
    read(player, fast)
    assert player._tier_fits == 1
    player.display_fps = 120
    if notification:
        player._tier_rate_changed()
        assert player._tier_fits == 0 and player.tier_cost is None
    read(player, fast)
    assert player._tier_fits == 1


def test_a_new_video_rate_clears_the_warning_for_the_same_picture(display_picture):
    player = display_picture(restore=True, fps=24)
    player.display_fps = 120
    player.gpu_fit.setCurrentText('Keep my choices')
    player._tier_rate_changed()
    slow = display_reading(50, restore=True)
    read(player, slow)
    read(player, slow)
    assert player.tier_drops
    chain = player._tier_read_chain
    player._set_fps(25)
    player._tier_rate_changed()
    assert player._tier_read_chain == chain and not player.tier_drops
    assert player._tier_misses == 0 and player.tier_cost is None


def test_a_step_keeps_its_timing_only_at_the_rate_it_was_chosen_for(display_picture):
    player = display_picture(restore=True)
    only_ladder_steps(player, 'restore_chroma')
    player._tier_take(('restore_chroma',), player.frame_budget(), 28, cached=True, reading=qt.Costs(28))
    player.display_fps = 120      # reported between the choice and the picture that uses it
    player.apply_picture()
    assert player._tier_in_effect() == ('restore_chroma',)
    assert 'Restore luma only' in player.gpu_fit_line() and '28.0' not in player.gpu_fit_line()


def test_a_partly_undone_choice_does_not_explain_the_remaining_step(display_picture):
    player = display_picture(restore=True)
    player.set_picture({'sharpen': True, 'sharpener': 'Medium'})
    only_ladder_steps(player, 'restore_chroma', 'sharpen')
    player._tier_take(('restore_chroma', 'sharpen'), player.frame_budget(), 28, cached=True, reading=qt.Costs(28))
    player.presets.command({'op': 'step', 'id': 'sharpen', 'on': False})
    assert player._tier_in_effect() == ('restore_chroma',)
    assert 'Restore luma only' in player.gpu_fit_line() and '28.0' not in player.gpu_fit_line()


def test_a_new_file_starts_without_the_previous_files_drop_warning(display_picture):
    player = display_picture(restore=True)
    player.gpu_fit.setCurrentText('Keep my choices')
    slow = display_reading(22, restore=True)
    read(player, slow)
    read(player, slow)
    assert player.tier_drops
    player._tier_reset()
    assert not player.tier_drops and player.tier_cost is None and player._tier_misses == 0


@pytest.mark.parametrize('compare', [False, True], ids=['playing', 'Compare'])
@pytest.mark.parametrize('mode', ['Auto', 'Keep my choices'])
def test_a_saved_restore_choice_starts_without_the_previous_drop_warning(display_picture, mode, compare):
    player = display_picture(restore=True)
    only_ladder_steps(player)
    player.gpu_fit.setCurrentText(mode)
    slow = passes(ry=9, rc=6.2, rest=7)
    read(player, slow)
    read(player, slow)
    assert player.tier_drops and qt.cache().get(player._tier_key).frame == pytest.approx(22.2)
    if compare:
        player.toggle_compare()
    player.gpu_fit.setCurrentText('Auto')
    player.presets.command({'op': 'step', 'id': 'restore_chroma', 'on': True})
    if compare:
        player.toggle_compare()
    assert player.tier_cached and player.tier_steps == ('restore_chroma',)
    assert not player.tier_drops and 'frames drop' not in player._gpu_fit_value()
    read(player, passes(ry=9, rest=7))
    assert player.tier_cost.frame == 16 and not player.tier_drops


@pytest.mark.parametrize('mode', ['Auto', 'Keep my choices'])
@pytest.mark.parametrize('change', ['size', 'Sharpen', 'SDR target', 'SDR target with Sharpen', 'Wider colours'])
def test_the_new_picture_starts_without_the_old_pictures_drop_warning(display_picture, mode, change):
    from test_sdr_to_hdr import SDR_OUT
    player = display_picture(restore=True)
    if change == 'SDR target with Sharpen':
        player.set_picture({'sharpen': True, 'sharpener': 'Medium'})
    only_ladder_steps(player)
    player.gpu_fit.setCurrentText(mode)
    slow = display_reading(22, restore=True)
    read(player, slow)
    read(player, slow)
    assert player.tier_drops
    old = player._tier_read_chain
    if change == 'size':
        resize(player, 2560, 1440)
    elif change == 'Sharpen':
        player.set_picture({'sharpen': True, 'sharpener': 'Medium'})
    elif change.startswith('SDR target'):
        player._target_changed(dict(SDR_OUT))
    else:
        player.set_display_setup(osd=False, sdr_wide=True)
    assert player._tier_read_chain != old and not player.tier_drops and player.tier_cost is None
    read(player, slow)
    assert not player.tier_drops
    read(player, slow)
    assert player.tier_drops


def test_a_measured_restore_step_reports_that_the_lighter_picture_still_drops_frames(display_picture):
    player = display_picture(restore=True)
    only_ladder_steps(player, 'restore_chroma')
    player.presets.command({'op': 'nothing', 'nothing': 'most'})
    slow = passes(ry=12, rc=2, rest=9)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('restore_chroma',) and not player.tier_cached
    assert player.tier_drops and 'frames drop' in player._gpu_fit_value()
    assert player.tier_cost.frame == 23 and player._tier_misses == 0
    read(player, passes(ry=9, rest=7))
    assert player.tier_drops
    read(player, passes(ry=9, rest=7))
    assert not player.tier_drops


@pytest.mark.parametrize('mode', ['Auto', 'Keep my choices'])
@pytest.mark.parametrize('setting', ['styled track', 'subtitle white'])
@pytest.mark.parametrize('slow_count', [1, 2], ids=['one slow frame', 'frames drop'])
def test_subtitles_keep_the_video_reading_and_its_drop_warning(display_picture, monkeypatch, mode, setting, slow_count):
    player = display_picture(restore=True)
    player.set_display_setup(osd=False, sub_white=203)
    player.display.apply()
    only_ladder_steps(player)
    player.gpu_fit.setCurrentText(mode)
    slow = display_reading(22, restore=True)
    for _ in range(slow_count):
        read(player, slow)
    old = player._tier_key, player._passes_generation, player.tier_cost
    assert player.tier_drops == (slow_count == 2)
    submitted = record_shaders(player, monkeypatch)
    if setting == 'styled track':
        player.display.subtitle_header('[Script Info]\nScriptType: v4.00+\n\n[V4+ Styles]\n')
        assert player.display.sent['sub-ass-vsfilter-color-compat'] == 'no'
    else:
        player.set_display_setup(osd=False, sub_white=250)
        assert str(player.display.sent['sub-hdr-peak']) == '250'
    assert (player._tier_key, player._passes_generation, player.tier_cost) == old and not submitted
    assert player._tier_misses == slow_count and player.tier_drops == (slow_count == 2)
    read(player, slow)
    assert player.tier_drops


def test_motion_keeps_consecutive_slow_readings_while_its_refresh_time_varies(player, monkeypatch):
    stepped_motion(player, monkeypatch, fps=24, hz=120)
    player.gpu_fit.setCurrentText('Keep my choices')
    budgets = []
    for between in (2.2, 2.21):
        read(player, with_pictures(passes(dbl=19, ry=3, rest=4), between, between, .25))
        budgets.append(player.frame_budget())
    assert budgets[0] != budgets[1] and player.tier_drops and player._tier_misses == 2


def test_a_target_report_after_disconnection_keeps_the_last_reading(display_picture, monkeypatch):
    from test_sdr_to_hdr import SDR_OUT
    player = display_picture(restore=True)
    key = player._tier_key
    with monkeypatch.context() as disconnected:
        disconnected.setattr(type(player.backend), 'connected', property(lambda _: False))
        player._target_changed(dict(SDR_OUT))
        assert player._tier_key == key


@pytest.mark.parametrize('event', ['menu', 'Windows white'])
def test_a_display_change_discards_older_pass_replies_once(display_picture, monkeypatch, event):
    from dataclasses import replace
    player = display_picture(restore=True)
    key, generation = player._tier_key, player._passes_generation
    if event == 'menu':
        player.set_display_setup(osd=False, sdr_wide=True)
    else:
        def probe():
            player.display.info = replace(player.display.info, sdr_white_nits=230)
            return player.display.info
        monkeypatch.setattr(player.display, 'probe', probe)
        player.display.reprobe()
    assert player._tier_key != key and player._passes_generation == generation + 1


def test_changing_the_tone_curve_during_compare_discards_the_old_pass_reading(display_picture):
    player = display_picture(restore=True, hdr_video=True)
    player.toggle_compare()
    player.display.passes = {'fresh': [{'desc': 'output', 'avg': 1000000}]}
    generation = player._passes_generation
    assert player.display.sent['tone-mapping'] != 'hable'
    player.set_display_setup(osd=False, tone_curve='hable')
    assert player.display.sent['tone-mapping'] == 'hable'
    assert player.display.passes is None and player._passes_generation == generation + 1


def test_a_move_to_another_monitor_judges_rooms_new_picture_once(display_picture, monkeypatch):
    from dataclasses import replace
    from luxacris import display_mode, display_probe
    player = display_picture(restore=True, hdr_video=True)
    player.set_display_setup(osd=False, room='dim')
    before = player.room_active
    assert before
    other = replace(player.display.info, max_nits=600.0, sdr_white_nits=240)
    monkeypatch.setattr(display_probe, 'display_info', lambda *_: other)
    monkeypatch.setattr(display_mode, 'window_device', lambda *_: 'second')
    monkeypatch.setattr(player, 'follow_display_rate', lambda: None)
    calls = []
    lookup = player._tier_lookup
    def record(*args, **kwargs):
        calls.append(player.room_active)
        return lookup(*args, **kwargs)
    monkeypatch.setattr(player, '_tier_lookup', record)
    submitted = record_shaders(player, monkeypatch)
    player._screen_changed()
    assert player.room_active != before and calls == [player.room_active]
    assert submitted == [tuple(player.props['glsl-shaders'])]


@pytest.mark.parametrize('display_first', [True, False])
def test_changing_display_settings_and_unplugging_reports_the_power_source_once(display_picture, monkeypatch, display_first):
    monkeypatch.setattr(qt, 'power_source', lambda: '')
    player = display_picture(restore=True)
    pos = len(player.notes)
    monkeypatch.setattr(qt, 'power_source', lambda: 'battery')
    if display_first:
        player.set_display_setup(osd=False, sdr_wide=True)
    generation = player._passes_generation
    player.power_message()
    assert player._passes_generation - generation == int(not display_first)
    if not display_first:
        player.set_display_setup(osd=False, sdr_wide=True)
    player.power_message()
    assert player._tier_parts['power'] == 'battery'
    assert sum('on the battery now' in line for line in player.notes[pos:]) == 1


def test_wider_colours_starts_a_new_reading_with_sharpen_stepped_off(display_picture, monkeypatch):
    player = display_picture(restore=True)
    player.set_picture({'sharpen': True, 'sharpener': 'Medium'})
    player._tier_take(('sharpen',), 16, 21, cached=False)
    player.apply_picture()
    read(player, display_reading(8, restore=True))
    assert player.tier_cost.frame == 8 and player._tier_parts is None
    before = player._tier_read_chain
    submitted = record_shaders(player, monkeypatch)
    player.set_display_setup(osd=False, sdr_wide=True)
    assert player._tier_read_chain != before and player.tier_cost is None and not submitted
    assert player._tier_read_chain[0]['display']['gamut-mapping-mode'] == 'perceptual'
    read(player, display_reading(8.4, restore=True))
    cost = player.tier_cost
    player.set_display_setup(osd=False, sdr_peak=900)
    assert player.tier_cost is cost and not submitted


def test_a_display_change_after_the_file_ends_leaves_its_saved_choice_alone(display_picture, monkeypatch):
    player = display_picture(restore=True)
    old = player._tier_key
    player.set_display_setup(osd=False, sdr_wide=True)
    assert qt.cache().put(player._tier_key, qt.Costs(23, restore=9, restore_chroma=8))
    player.set_display_setup(osd=False, sdr_wide=False)
    player.loaded = False
    submitted = record_shaders(player, monkeypatch)
    player.set_display_setup(osd=False, sdr_wide=True)
    assert player._tier_key == old and not player.tier_steps and not submitted


@pytest.mark.parametrize('mode', ['Auto', 'Keep my choices'])
@pytest.mark.parametrize('change', ['same picture', 'display', 'speed', 'speed back'])
def test_compare_restores_the_verdict_for_the_same_picture_and_budget(display_picture, mode, change):
    player = display_picture(restore=True)
    only_ladder_steps(player)
    player.gpu_fit.setCurrentText(mode)
    player.set_display_setup(osd=False, sdr_wide=True)
    read(player, display_reading(16, restore=True))
    player.set_display_setup(osd=False, sdr_wide=False)
    slow = display_reading(19, restore=True)
    read(player, slow)
    read(player, slow)
    old = player.tier_cost
    assert player.tier_drops
    if change == 'display':
        player.set_display_setup(osd=False, sdr_wide=True)
        assert not player.tier_drops and player.tier_cost is None
        player.set_display_setup(osd=False, sdr_wide=False)
        read(player, slow)
        read(player, slow)
        assert player.tier_drops
    player.toggle_compare()
    if change == 'display':
        player.set_display_setup(osd=False, sdr_wide=True)
    elif change.startswith('speed'):
        player.speed.setValue(.75)
        if change == 'speed back':
            player.speed.setValue(1)
    assert player._gpu_fit_value() == f'{mode} · held while Compare original is on'
    player.toggle_compare()
    if change in ('same picture', 'speed back'):
        assert player.tier_drops and player.tier_cost is old and 'frames drop' in player._gpu_fit_value()
    else:
        assert not player.tier_drops and player.tier_cost is None and 'frames drop' not in player._gpu_fit_value()
        read(player, display_reading(16, restore=True))
        assert player.tier_cost.frame == 16 and not player.tier_drops


def record_shaders(player, monkeypatch):
    submitted = []
    send = player.backend.set

    def record(name, value):
        if name == 'glsl-shaders':
            submitted.append(tuple(value))
        return send(name, value)

    monkeypatch.setattr(player.backend, 'set', record)
    return submitted


@pytest.mark.parametrize('choice', SDR_CHANGES)
@pytest.mark.parametrize('restore', [False, True], ids=['Sharpen', 'Restore'])
def test_display_menu_puts_the_next_reading_under_the_new_setting(display_picture, monkeypatch, choice, restore):
    player = display_picture(restore=restore)
    original = player._tier_key
    generation = player._passes_generation
    submitted = record_shaders(player, monkeypatch)
    player.set_display_setup(osd=False, **SDR_CHANGES[choice])
    new = player._tier_key
    assert new and new != original and player._passes_generation > generation and not submitted
    read(player, display_reading(8.4, restore))
    cache = qt.cache()
    disk = qt.Cache(cache.path, cache.gpu)
    assert disk.get(original) is None and disk.get(new).frame == pytest.approx(8.4)


def test_an_inactive_display_peak_keeps_the_current_reading(display_picture, monkeypatch):
    player = display_picture(restore=True)
    read(player, display_reading(8, restore=True))
    key, cost, generation = player._tier_key, player.tier_cost, player._passes_generation
    lookups = []
    lookup = player._tier_lookup

    def record(*args, **kwargs):
        lookups.append(player.display.sent['gamut-mapping-mode'])
        return lookup(*args, **kwargs)

    monkeypatch.setattr(player, '_tier_lookup', record)
    player.set_display_setup(osd=False, sdr_peak=900)
    assert player.display.setup.sdr_peak == 900 and not lookups
    assert (player._tier_key, player.tier_cost, player._passes_generation) == (key, cost, generation)
    player.set_display_setup(osd=False, sdr_wide=True)
    assert lookups == ['perceptual'] and player.tier_cost is None and player._tier_key != key


@pytest.mark.parametrize('compare', [False, True], ids=['menu', 'menu during Compare'])
def test_the_display_menus_saved_restore_choice_sends_one_shader_list(display_picture, monkeypatch, compare):
    player = display_picture(restore=True)
    normal = player._tier_key
    player.set_display_setup(osd=False, sdr_wide=True)
    player.apply_picture()
    wide = player._tier_key
    player.set_display_setup(osd=False, sdr_wide=False)
    player.apply_picture()
    assert player._tier_key == normal != wide and not player.tier_steps
    assert qt.cache().put(wide, qt.Costs(23, restore=9, restore_chroma=8))
    if compare:
        player.toggle_compare()
    submitted = record_shaders(player, monkeypatch)
    player.set_display_setup(osd=False, sdr_wide=True)
    if compare:
        assert player._tier_key == normal and not player.tier_steps and not submitted
        player.toggle_compare()
    assert player._tier_key == wide and player.tier_cached and player.tier_steps == ('restore_chroma',)
    assert submitted == [tuple(player.props['glsl-shaders'])]


def test_a_display_edit_as_compare_starts_waits_for_the_processed_picture(display_picture, monkeypatch):
    player = display_picture(restore=True)
    normal = player._tier_key
    player.set_display_setup(osd=False, sdr_wide=True)
    wide = player._tier_key
    assert wide != normal and qt.cache().put(normal, qt.Costs(23, restore=9, restore_chroma=8))
    lookups = []
    lookup = player._tier_lookup

    def record(*args, **kwargs):
        lookups.append(player.compare.isChecked())
        return lookup(*args, **kwargs)

    monkeypatch.setattr(player, '_tier_lookup', record)
    # A display edit delivered when Compare toggles, before its clicked handler submits the original.
    player.compare.toggled.connect(lambda on: player.set_display_setup(osd=False, sdr_peak=900) if on else None)
    player.toggle_compare()
    assert not lookups and not player.tier_steps and player._tier_key == wide
    player.toggle_compare()
    assert lookups == [False] and not player.tier_steps and player._tier_key == wide


@pytest.mark.parametrize('mode', ['Keep my choices', 'Auto'])
def test_keep_my_choices_resumes_its_reading_of_the_same_picture_after_compare(player, mode):
    from luxacris.player_ui import picture_rows
    play(player, fps=60)
    only_ladder_steps(player)
    player.gpu_fit.setCurrentText(mode)
    slow = passes(dbl=19, ry=3, rc=2, rest=4)
    read(player, slow)
    read(player, slow)
    assert player._gpu_fit_value() == f'{mode} · frames drop'
    player.toggle_compare()
    player.gpu_fit.setCurrentText('Keep my choices')
    row = next(r for r in picture_rows(player, 'post') if r.get('title') == 'Fit to this GPU')
    assert row['value'] == 'Keep my choices · held while Compare original is on' and player.gpu_fit_line() == ''
    player.toggle_compare()
    assert player._gpu_fit_value() == 'Keep my choices · frames drop' and player.tier_cost.frame == 28


def test_switching_from_keep_my_choices_to_auto_resumes_the_same_picture(player):
    play(player, fps=60)
    only_ladder_steps(player)
    player.gpu_fit.setCurrentText('Keep my choices')
    for _ in range(2):
        read(player, passes(dbl=19, ry=3, rc=2, rest=4))
    assert player.tier_drops
    player.toggle_compare()
    player.gpu_fit.setCurrentText('Auto')
    notes = len(player.notes)
    player.toggle_compare()
    assert player.tier_drops and player._gpu_fit_value() == 'Auto · frames drop'
    assert any(n.endswith('Fit to this GPU: Auto') for n in player.notes[notes:])


@needs_double
@needs_max
def test_the_power_watcher_waits_for_compare_to_end_before_checking_double_max(player, monkeypatch):
    play_vulkan(player)
    step_up(player)
    assert player.tier_up
    player.toggle_compare()
    checks = []
    reason = player._tier_up_off

    def checked(*args, **kwargs):
        checks.append(player.compare.isChecked())
        return reason(*args, **kwargs)

    monkeypatch.setattr(player, '_tier_up_off', checked)
    monkeypatch.setattr(qt, 'power_source', lambda: 'battery')
    player.power_message()
    assert player.tier_up and not checks
    resume_picture(player, monkeypatch)
    assert not player.tier_up and player.doubler_model == 'clean' and checks and not any(checks)


def test_unchanged_auto_resumes_without_another_mode_note_or_cache_decision(player, monkeypatch):
    saved_chroma_picture(player)
    read(player, passes(rc=6, rest=16))
    assert player._tier_misses == 1
    judged, notes = player._tier_judged, len(player.notes)
    player.toggle_compare()
    resume_picture(player, monkeypatch)
    assert player.tier_steps == ('chroma',) and player._tier_judged == judged
    assert not player.notes[notes:] and player._tier_misses == 1 and player.tier_cost.frame == 22


def test_slowing_down_during_compare_submits_motion_at_its_restored_rate(player, monkeypatch):
    stepped_motion(player, monkeypatch)
    assert player._tier_motion_down(12, 8, 'measured')
    player.apply_picture()
    assert not player.tier_steps and player.motion_runs.step.rate == pytest.approx(60)
    player.toggle_compare()
    player.speed.setValue(.5)
    player._tier_rate_changed()
    assert player.motion_fit is not None
    resume_picture(player, monkeypatch)
    assert player.motion_fit is None and player.motion_runs.step.rate == pytest.approx(120)


def test_a_step_allowed_during_compare_rechecks_the_same_pictures_saved_reading(player, monkeypatch):
    single_stage(player, sharpen=True, sharpener='Medium')
    only_ladder_steps(player)
    key = player._tier_key
    assert qt.cache().put(key, qt.Costs(24, sharpen=9))
    player._tier_judged = None
    player.apply_picture()
    assert not player.tier_steps and player._tier_judged[0] == key
    player.toggle_compare()
    player.presets.command({'op': 'step', 'id': 'sharpen', 'on': True})
    assert not player.tier_steps
    resume_picture(player, monkeypatch)
    assert player.tier_steps == ('sharpen',) and player.tier_cached


def saved_chroma_picture(window):
    play(window, fps=60)
    window.set_picture({'chroma': 'chroma', 'rescaleDouble': 'double-stream', 'artifacts': True,
                        'sharpen': False, 'deband': False, 'denoise': False})
    only_ladder_steps(window, 'chroma', 'restore')
    window._tier_take(('chroma',), 1000 / 60, 20, cached=False)
    window.apply_picture()
    assert qt.cache().put(window._tier_step_key, qt.Costs(12, restore=6, restore_chroma=6), steps=('chroma',))
    window._tier_rate_changed()
    assert window.tier_steps == ('chroma',)


@pytest.mark.parametrize('final_speed', [2, 1.5])
def test_compare_judges_the_stepped_picture_once_at_the_final_speed(player, monkeypatch, final_speed):
    saved_chroma_picture(player)
    player.toggle_compare()
    notes = len(player.notes)
    for speed in (2, final_speed):
        player.speed.setValue(speed)
        player._tier_rate_changed()
        assert player.tier_steps == ('chroma',)
    assert not any('measured before on this GPU' in n for n in player.notes[notes:])
    resume_picture(player, monkeypatch)
    if final_speed == 2:
        assert set(player.tier_steps) == {'chroma', 'restore_chroma'} and player.tier_cached
        assert any('Restore luma only' in n and 'measured before' in n for n in player.notes[notes:])
    else:
        assert player.tier_steps == ('chroma',) and not player.tier_cached


def test_compare_gives_back_the_faster_speeds_step_on_the_first_processed_picture(player, monkeypatch):
    saved_chroma_picture(player)
    player.speed.setValue(2)
    player._tier_rate_changed()
    first = player.tier_steps
    assert set(first) == {'restore_chroma', 'chroma'}
    player.toggle_compare()
    notes = len(player.notes)
    player.speed.setValue(1)
    player._tier_rate_changed()
    assert player.tier_steps == first and not any('undone' in n for n in player.notes[notes:])
    resume_picture(player, monkeypatch)
    assert player.tier_steps == ('chroma',) and any('undone' in n for n in player.notes[notes:])


@pytest.mark.parametrize('edit', ['ladder', 'lock', 'Keep my choices'])
def test_compare_applies_the_final_plan_before_the_processed_picture(player, monkeypatch, edit):
    saved_chroma_picture(player)
    player.toggle_compare()
    if edit == 'ladder':
        player.presets.command({'op': 'step', 'id': 'chroma', 'on': False})
    elif edit == 'lock':
        player.presets.command({'op': 'lock', 'stage': 'chroma', 'on': True})
    else:
        player.gpu_fit.setCurrentText(edit)
        assert player._gpu_fit_value() == f"{edit} · held while Compare original is on"
    assert player.tier_steps == ('chroma',)
    resume_picture(player, monkeypatch)
    assert not player.tier_steps and 'chroma' in player.active_shaders


@pytest.mark.parametrize('compare', [False, True], ids=['processed', 'Compare'])
def test_the_new_presets_own_reading_keeps_sharpen_at_double_speed(player, compare):
    play(player, fps=30)
    player.set_picture({'chroma': 'bilinear', 'denoise': False, 'deband': False, 'artifacts': False,
                        'sharpen': True, 'sharpener': 'Medium', 'dither': 'Blue noise · static'})
    large = player.presets.new_preset(player.presets.working(), 'Double and Sharpen')
    player.set_picture({'rescale': False})
    small = player.presets.new_preset(player.presets.working(), 'Sharpen alone')
    assert qt.cache().put(player._tier_key, qt.Costs(15.5, sharpen=7))
    player.presets.command({'op': 'choose', 'id': large})
    assert qt.cache().put(player._tier_key, qt.Costs(29, double=13.5, sharpen=7))
    if compare:
        player.toggle_compare()
    player.presets.command({'op': 'choose', 'id': small})
    player.speed.setValue(2)
    player._tier_rate_changed()
    assert not player.tier_steps
    if compare:
        player.toggle_compare()
    assert not player.tier_steps and not player.tier_cached and player.sharpen_strength == 'medium'


@pytest.mark.parametrize('compare', [False, True], ids=['processed', 'Compare'])
def test_a_rate_change_reads_the_picture_without_the_viewers_shader(player, tmp_path, compare):
    from conftest import use_your_shaders
    play(player, fps=30)
    player.set_picture({'chroma': 'bilinear', 'deband': False, 'denoise': False, 'sharpen': False,
                        'dither': 'Blue noise · static'})
    player._tier_take(('restore_chroma',), 20, 30, cached=False)
    player.apply_picture()
    clean = player._tier_step_key
    assert qt.cache().put(clean, qt.Costs(14, double=10), steps=player.tier_steps)
    grade = tmp_path / 'grade.glsl'
    grade.write_text('//!HOOK OUTPUT\n//!BIND HOOKED\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n', encoding='utf8')
    use_your_shaders(player, grade, placement='output')
    assert player._tier_step_key != clean
    assert qt.cache().put(player._tier_step_key, qt.Costs(23, double=10), steps=player.tier_steps)
    if compare:
        player.toggle_compare()
    player.your_shaders.set_on(0, False)
    player.apply_picture()
    player._event({'event': 'property-change', 'name': 'container-fps', 'data': 60})
    player._tier_rate_changed()
    assert player.tier_steps == ('restore_chroma',)
    if compare:
        player.toggle_compare()
    assert player._tier_step_key == clean and player.tier_steps == ('restore_chroma',)
    assert not player.tier_cached and player.doubler_model == 'clean'


@needs_double
@needs_max
def test_compare_waits_to_choose_double_max_from_its_saved_reading(player, monkeypatch):
    play_vulkan(player, fps=60)
    assert qt.cache().put(player._tier_up_key, qt.Costs(5), steps=qt.UP_STEPS)
    player.toggle_compare()
    player.speed.setValue(.8)
    player._tier_rate_changed()
    assert not player.tier_up
    resume_picture(player, monkeypatch)
    assert player.tier_up and player.doubler_model == 'max'


def faster_speeds_during_compare(player, ranked):
    play(player, fps=30)
    player.output_depth = 8
    player.set_picture({'rescale': True, 'rescaleDoubleFrom': None if ranked else 1.6, 'artifacts': True, 'chroma': 'chroma',
                        'sharpen': True, 'sharpener': 'Medium', 'deband': False,
                        'denoise': False, 'dither': 'Blue noise · static'})
    if ranked:
        reply = passes(ry=1, rc=4, best=8, rest=10.5)
        sharpen, faster = 6.5, 1.9
    else:
        only_ladder_steps(player, 'restore_chroma', 'chroma', 'sharpen')
        player.presets.command({'op': 'mode', 'mode': 'cumulative'})
        order = player.presets.plan().order
        for _ in range(order.index('sharpen') - order.index('chroma')):
            player.presets.command({'op': 'move', 'id': 'chroma', 'by': 1})
        reply = passes(dbl=7, ry=.6, rc=5, best=8, rest=4.4)
        sharpen, faster = 5, 2.1
    reply['fresh'].append({'desc': 'luxacris sharpen (medium)', 'avg': sharpen * 1e6})
    read(player, reply)
    read(player, reply)
    assert qt.cache().get(player._tier_key).frame == pytest.approx(30) and not player.tier_steps
    player.compare.setChecked(True)
    player.apply_picture()
    player.speed.setValue(1.5)
    player._tier_rate_changed()
    assert not player.tier_steps
    player.speed.setValue(faster)
    player._tier_rate_changed()
    assert not player.tier_steps and not player._tier_taken
    compare_held(player)


@pytest.mark.parametrize('ranked', [True, False], ids=['Ranked', 'In order'])
def test_only_the_final_speed_adds_a_cached_choice_after_compare(player, ranked):
    faster_speeds_during_compare(player, ranked)
    player.toggle_compare()
    assert set(player.tier_steps) == {'chroma', 'restore_chroma', 'sharpen'}
    assert len(player._tier_taken) == 1 and player.tier_cached


@pytest.mark.parametrize('preparing', [True, False], ids=['preparing', 'ready'])
def test_giving_back_sharpen_drops_the_cached_temporal_label(player, monkeypatch, preparing):
    single_stage(player, denoise=True, denoiseTemporal=True, sharpen=True, sharpener='Medium')
    only_ladder_steps(player, 'denoise_temporal', 'sharpen')
    player._tier_take(('sharpen',), 16, 22, cached=False)
    player.apply_picture()
    monkeypatch.setattr(player, '_denoise_waits', lambda shader: preparing and 'denoise_temporal' in player.tier_steps)
    player._tier_take(('denoise_temporal',), 16, 19, cached=True)
    player.apply_picture()
    expected = {'sharpen'} if preparing else {'denoise_temporal', 'sharpen'}
    assert set(player._tier_in_effect()) == expected and player.tier_cached is (not preparing)
    player.presets.command({'op': 'step', 'id': 'sharpen', 'on': False})
    assert player.tier_steps == ('denoise_temporal',) and not player.tier_cached
    monkeypatch.setattr(player, '_denoise_waits', lambda shader: False)
    player.apply_picture()
    assert player._tier_in_effect() == ('denoise_temporal',)
    assert 'measured before' not in player.gpu_fit_line()


def test_giving_back_a_cached_hidden_step_leaves_live_chroma_unlabelled(player):
    play(player, fps=60)
    player.set_picture({'chroma': 'chroma', 'sharpen': False, 'sharpener': 'Medium'})
    only_ladder_steps(player, 'chroma', 'sharpen')
    player._tier_take(('chroma',), 16, 22, cached=False)
    player.apply_picture()
    player._tier_take(('sharpen',), 16, 20, cached=True)
    player.apply_picture()
    assert player._tier_in_effect() == ('chroma',) and not player.tier_cached
    player.presets.command({'op': 'step', 'id': 'sharpen', 'on': False})
    assert player.tier_steps == ('chroma',)
    assert 'measured before' not in player.gpu_fit_line()


def test_a_cached_choice_includes_sharpen_taken_earlier_while_hidden(player):
    play(player, fps=60)
    player.set_picture({'chroma': 'chroma', 'sharpen': False, 'sharpener': 'Medium'})
    player._tier_take(('sharpen',), 16, 22, cached=False)
    player.apply_picture()
    player._tier_take(('chroma',), 16, 20, cached=True)
    player.apply_picture()
    assert player._tier_in_effect() == ('chroma',) and player.tier_cached
    player.set_picture({'sharpen': True})
    assert player._tier_in_effect() == ('chroma', 'sharpen') and player.tier_cached


def test_a_step_covered_by_cached_upscale_leaves_its_label_alone(player):
    play(player, fps=60)
    player._tier_take(('double',), 16, 24, cached=True)
    player.apply_picture()
    player._tier_take(('stream',), 16, 22, cached=False)
    player.apply_picture()
    assert player._tier_in_effect() == ('stream', 'double')
    assert player.gpu_fit_line().startswith('Upscale in place of Double (measured before on this GPU)')


def test_a_cached_choice_with_an_extra_visible_step_cannot_label_this_picture(player):
    play(player, fps=60)
    player._tier_take(('chroma', 'restore_chroma'), 16, 24, cached=True)
    player.apply_picture()
    assert player.tier_cached
    # Compare the two pictures directly: the earlier one also changed Restore.
    player.tier_steps = ('chroma',)
    assert not player.tier_cached


@pytest.mark.parametrize('step', ['restore_chroma', 'restore'])
@pytest.mark.parametrize('cached', [True, False], ids=['cached', 'live'])
def test_fit_shows_the_restore_step_only_while_artifact_removal_is_on(player, step, cached):
    play(player, fps=30)
    player.set_picture({'chroma': 'bilinear', 'sharpen': False})
    only_ladder_steps(player, 'restore_chroma', 'restore')
    timing = passes(dbl=4, ry=2, rc=8, rest=10) if step == 'restore_chroma' else passes(dbl=4, ry=6, rc=4, rest=10)
    if cached:
        read(player, timing)
        assert qt.cache().get(player._tier_key).frame == 24
        player._tier_reset()
    player.video_fps = 60
    player.apply_picture()
    if not cached:
        read(player, timing)
        read(player, timing)
    assert qt.shown(player.tier_steps) == (step,) and player.tier_cached is cached
    check_fit_stage_switch(player, {'artifacts': False}, {'artifacts': True}, cached)


def check_fit_stage_switch(player, off, on, cached=True):
    taken, running, key = player.tier_steps, player._tier_in_effect(), player._tier_step_key
    row = player._gpu_fit_value()
    assert running and row.endswith(' down') and player.tier_cached is cached
    player.set_picture(off)
    assert player.tier_steps == taken and not player._tier_in_effect()
    assert all(qt.STEP_NAMES[s] not in player.gpu_fit_line() for s in running)
    assert 'down' not in player._gpu_fit_value() and not player.tier_cached and player._tier_step_key is None
    assert player._tier_up_off() != 'the frame has no room'
    player.set_picture(on)
    assert player.tier_steps == taken and player._tier_in_effect() == running
    assert player._gpu_fit_value() == row and player.tier_cached is cached and player._tier_step_key == key


@pytest.mark.parametrize('step, on, off', [
    ('chroma', {'chroma': 'chroma'}, {'chroma': 'bilinear'}),
    ('chroma', {'rescale': True, 'chroma': 'chroma'}, {'rescale': False}),
    ('bilinear', {'chroma': 'chroma'}, {'chroma': 'bilinear'}),
    ('max', {'rescaleDouble': 'double-max'}, {'rescaleDouble': 'double-movie'}),
    ('max', {'rescaleDouble': 'double-max', 'rescale': True}, {'rescale': False}),
    ('stream', {'rescaleDouble': 'double-movie'}, {'rescaleDouble': 'double-stream'}),
    ('double', {'rescale': True}, {'rescale': False}),
    ('double', {'rescaleDoubleFrom': 1.6}, {'rescaleDoubleFrom': None}),
    ('downscale', {'rescaleDoubleFrom': 2.0, 'rescaleShrink': 'downscale'}, {'rescaleShrink': 'plain'}),
    ('downscale', {'rescale': True}, {'rescale': False}),
], ids=['Chroma choice', 'Chroma off', 'Bilinear', 'Double Max choice', 'Double Max off', 'Double Stream',
        'Double off', 'no Double band', 'Downscale choice', 'Downscale off'])
def test_fit_changes_follow_the_viewers_rescale_choices(player, step, on, off):
    play(player, fps=60, shown=(1280, 720) if step == 'downscale' else (3840, 2160))
    if step == 'max':
        player.gpu_context = 'winvk'
    player.set_picture(on)
    taken = ('chroma', 'bilinear') if step == 'bilinear' else (step,)
    player._tier_take(taken, 16, 22, cached=True)
    player.apply_picture()
    check_fit_stage_switch(player, off, on)


@pytest.mark.parametrize('off', [{'rescaleDouble': 'double-stream'}, {'artifacts': False}],
                         ids=['Double Stream chosen', 'Artifact removal off'])
def test_covered_stream_follows_the_viewers_double_and_restore_choices(player, off):
    play(player, fps=60)
    player._tier_take(('stream',), 16, 22, cached=False)
    player.apply_picture()
    player._tier_take(('double',), 16, 19, cached=True)
    player.apply_picture()
    assert player._tier_in_effect() == ('stream', 'double')
    player.set_picture(off)
    assert player.tier_steps == ('stream', 'double') and player._tier_in_effect() == ('double',)
    assert player.tier_cached and 'Upscale in place of Double' in player.gpu_fit_line()
    player.set_picture({'artifacts': True, 'rescaleDouble': 'double-movie'})
    assert player._tier_in_effect() == ('stream', 'double')


def test_fit_hides_upscale_while_a_doubler_of_the_viewers_own_has_doubles_place(player, tmp_path):
    from conftest import use_your_shaders
    play(player, fps=60)
    player._tier_take(('double',), 16, 22, cached=True)
    player.apply_picture()
    assert player._tier_in_effect() == ('double',) and player.tier_cached
    shader = tmp_path / 'my-double.glsl'
    shader.write_text('//!HOOK LUMA\n//!BIND HOOKED\n//!WIDTH HOOKED.w 2 *\n//!HEIGHT HOOKED.h 2 *\n'
                      'vec4 hook() { return HOOKED_tex(HOOKED_pos); }\n', encoding='utf-8')
    use_your_shaders(player, shader, placement='doubler')
    assert player.your_shaders.doubler() is not None
    for compare in (False, True, False):
        player.compare.setChecked(compare)
        player.apply_picture()
        assert player.tier_steps == ('double',) and not player._tier_in_effect() and not player.tier_cached
    use_your_shaders(player)
    assert player._tier_in_effect() == ('double',) and player.tier_cached


@needs_double
@needs_max
def test_hidden_restore_leaves_room_to_try_double_max(player):
    play_vulkan(player)
    player._tier_take(('restore_chroma',), 16, 22, cached=True)
    player.apply_picture()
    assert player._tier_up_off() == 'the frame has no room'
    player.set_picture({'artifacts': False})
    step_up(player)
    assert player.doubler_up and player.tier_steps == ('restore_chroma',)
    player.set_picture({'artifacts': True})
    assert not player.doubler_up and player._tier_in_effect() == ('restore_chroma',)


def test_bilinear_keeps_replacing_spline36_when_the_viewer_selects_it_directly(player):
    play(player, fps=60)
    player.set_picture({'chroma': 'chroma'})
    player._tier_take(('chroma', 'bilinear'), 16, 22, cached=True)
    player.apply_picture()
    assert player._tier_in_effect() == ('chroma', 'bilinear')
    player.set_picture({'chroma': 'spline36'})
    assert player._tier_in_effect() == ('bilinear',) and player.tier_cached
    assert player._chroma_scaler() == 'bilinear'


def assert_fit_context(player, taken, step=None):
    assert player.tier_steps == taken
    if step is None:
        assert not player._tier_in_effect() and not player.tier_cached and player._tier_step_key is None
        assert 'down' not in player._gpu_fit_value()
        assert not any(qt.STEP_NAMES[s] in player.gpu_fit_line() for s in taken)
        assert player._tier_up_off() != 'the frame has no room'
    else:
        assert qt.shown(player._tier_in_effect()) == (step,) and player.tier_cached
        assert player._gpu_fit_value() == 'Auto · 1 step down'
        assert qt.STEP_NAMES[step] in player.gpu_fit_line() and 'measured before on this GPU' in player.gpu_fit_line()
        assert player._tier_step_key is not None


@pytest.mark.parametrize('step, pixel', [('restore_chroma', 'yuv422p'), ('restore_chroma', 'rgb24'), ('restore', 'rgb24')])
def test_fit_counts_restore_only_on_a_track_with_the_pass_it_replaced(player, step, pixel):
    play(player, fps=60)
    taken = qt.ordered(qt.closure((step,)))
    player._tier_take(taken, 16, 24, cached=True)
    player.apply_picture()
    key = player._tier_step_key
    assert_fit_context(player, taken, step)
    for fmt in (pixel, HD['pixelformat']):
        player._event({'event': 'property-change', 'name': 'video-params', 'data': {**HD, 'pixelformat': fmt}})
        assert_fit_context(player, taken, step if fmt == HD['pixelformat'] else None)
    assert player._tier_step_key == key


@pytest.mark.parametrize('step', ['restore_chroma', 'restore'])
def test_fit_hides_restore_steps_while_restore_has_failed(player, step):
    play(player, fps=60)
    taken = qt.ordered(qt.closure((step,)))
    player._tier_take(taken, 16, 24, cached=True)
    player.apply_picture()
    assert_fit_context(player, taken, step)
    key = player._tier_step_key
    if step == 'restore_chroma':
        player._diagnostic('[vo/gpu-next/libplacebo] shader compilation failed: RCA Y L0')
    else:
        # Restore off loads no shader that could fail in this picture.
        player.rca_failed = True
        player.apply_picture()
    assert player.rca_failed
    assert_fit_context(player, taken)
    player.rca_failed = False
    player.apply_picture()
    assert_fit_context(player, taken, step)
    assert player._tier_step_key == key


def test_restore_off_counts_the_luma_pass_only_where_double_stream_leaves_it_running(player):
    play(player, fps=60, params={**HD, 'pixelformat': 'yuv422p'})
    player.set_picture({'rescaleDouble': 'double-stream'})
    player._tier_take(('restore',), 16, 24, cached=True)
    player.apply_picture()
    assert_fit_context(player, ('restore',))
    resize(player, 1920, 1080)
    assert_fit_context(player, ('restore',), 'restore')
    resize(player, 3840, 2160)
    assert_fit_context(player, ('restore',))


def test_fit_hides_chroma_while_a_source_shader_replaces_it(player, tmp_path):
    from conftest import use_your_shaders
    play(player, fps=60)
    player.set_picture({'chroma': 'chroma'})
    player._tier_take(('chroma',), 16, 22, cached=True)
    player.apply_picture()
    assert_fit_context(player, ('chroma',), 'chroma')
    key = player._tier_step_key
    path = tmp_path / 'my-chroma.glsl'
    path.write_text('//!HOOK CHROMA\n//!BIND HOOKED\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n', encoding='utf-8')
    use_your_shaders(player, path, placement='source')
    assert player._custom_on_chroma()
    assert_fit_context(player, ('chroma',))
    player.compare.setChecked(True)
    player.apply_picture()
    assert not player._tier_in_effect()
    player.compare.setChecked(False)
    use_your_shaders(player)
    assert_fit_context(player, ('chroma',), 'chroma')
    assert player._tier_step_key == key


@pytest.mark.parametrize('step, smaller', [(s, size) for s in ('double', 'max', 'stream')
                                           for size in ((1920, 1080), (2560, 1440))])
def test_fit_counts_double_only_where_the_picture_doubles(player, step, smaller):
    play_vulkan(player, fps=60)
    if step == 'max':
        player.set_picture({'rescaleDouble': 'double-max'})
    player._tier_take((step,), 16, 22, cached=True)
    player.apply_picture()
    assert_fit_context(player, (step,), step)
    key = player._tier_step_key
    resize(player, *smaller)
    assert_fit_context(player, (step,))
    resize(player, 3840, 2160)
    assert_fit_context(player, (step,), step)
    assert player._tier_step_key == key


@pytest.mark.parametrize('larger', [(2560, 1440), (3840, 2160)])
def test_fit_counts_mitchell_only_where_the_picture_shrinks(player, larger):
    play(player, fps=60, shown=(1280, 720))
    player._tier_take(('downscale',), 16, 22, cached=True)
    player.apply_picture()
    key = player._tier_step_key
    assert_fit_context(player, ('downscale',), 'downscale')
    resize(player, *larger)
    assert_fit_context(player, ('downscale',))
    resize(player, 1280, 720)
    assert_fit_context(player, ('downscale',), 'downscale')
    assert player._tier_step_key == key
    # Between Double's gate and exactly 2×, the doubled picture still needs shrinking.
    resize(player, 3456, 1944)
    assert_fit_context(player, ('downscale',), 'downscale')


@needs_max
@needs_double
@pytest.mark.parametrize('pixel', ['yuv420p', 'yuv422p'])
def test_double_max_can_use_the_room_on_a_track_without_restores_chroma_pass(player, pixel):
    play_vulkan(player, fps=30)
    only_ladder_steps(player, 'restore_chroma')
    slow = passes(dbl=4, ry=2, rc=8, rest=10, mma=' mma')
    read(player, slow)
    player._tier_reset()
    player.video_fps = 60
    player.apply_picture()
    assert_fit_context(player, ('restore_chroma',), 'restore_chroma')
    player._event({'event': 'property-change', 'name': 'video-params', 'data': {**HD, 'pixelformat': pixel}})
    cheap = passes(dbl=2, ry=.5, rest=1, mma=' mma')
    read(player, cheap)
    read(player, cheap)
    assert player.tier_steps == ('restore_chroma',) and player.doubler_up is (pixel == 'yuv422p')


@pytest.mark.parametrize('steps, double, rest, sharpen', [
    (('stream',), 10, 11.7, 0), (('double',), 13, 13.5, 0),
    (('sharpen',), 0, 16, 6), (('double', 'sharpen'), 8.5, 15, 5.5),
])
def test_the_fit_menu_shows_the_hold_until_the_cached_picture_returns(player, steps, double, rest, sharpen):
    from PySide6.QtWidgets import QPushButton
    from luxacris.player_ui import ValueLabel

    play(player, fps=30)
    player.output_depth = 8
    player.set_picture({'chroma': 'bilinear', 'dither': 'Blue noise · static', 'sharpen': bool(sharpen), 'sharpener': 'Medium',
                        'rescale': bool(double), 'artifacts': not sharpen,
                        'denoise': False, 'deband': False})
    timing = passes(dbl=double, ry=0 if sharpen else .6, rc=0 if sharpen else .4, rest=rest)
    if sharpen:
        timing['fresh'].append({'desc': 'luxacris sharpen (medium)', 'avg': sharpen * 1e6})
    read(player, timing)
    read(player, timing)
    player._tier_reset()
    player.video_fps = 60
    player.apply_picture()
    before = player._tier_in_effect()
    assert set(qt.shown(before)) == set(steps)
    row = 'Auto · 1 step down' if len(steps) == 1 else 'Auto · 2 steps down'
    key = player._tier_step_key
    menu = player.settings_menu
    menu.options('post')

    def button(title):
        return next(b for b in menu.page_widgets(QPushButton) if b.property('title') == title)

    for compare in (False, True, False):
        if player.compare.isChecked() != compare:
            button('Compare original').click()
        assert player.compare.isChecked() is compare
        if compare:
            compare_held(player)
        else:
            assert player._tier_in_effect() == before and player.tier_cached and player._tier_step_key == key
            assert player._tier_up_off() == 'the frame has no room' and player.gpu_fit_line()
        assert button('Fit to this GPU').findChild(ValueLabel).full_text == player._gpu_fit_value()
        assert compare or player._gpu_fit_value() == row


@pytest.mark.parametrize('beside_double', [False, True], ids=['alone', 'with Upscale'])
@pytest.mark.parametrize('step, picture', [
    ('sharpen', {'sharpen': True, 'sharpener': 'Medium'}),
    ('deband', {'deband': True, 'debander': 'Deband · detail-preserving'}),
    ('denoise', {'denoise': True}), ('denoise_temporal', {'denoise': True, 'denoiseTemporal': True}),
    ('dither', {'dither': 'Error diffusion'}), ('dither10', {'dither': 'Error diffusion'}),
    ('bilinear', {'chroma': 'spline36'}), ('bilinear', {'chroma': 'chroma'}),
], ids=['Sharpen', 'Deband', 'Denoise', 'Temporal', '8-bit Dither', '10-bit Dither', 'Spline36', 'Chroma'])
def test_compare_holds_changes_inside_a_stage_alone_and_beside_upscale(player, step, picture, beside_double):
    play(player, fps=60)
    if step == 'deband':
        player.gpu_context = 'winvk'
    player.set_picture(picture)
    player._swapchain('rgb10a2' if step == 'dither10' else 'rgba8')
    steps = [step]
    if picture.get('chroma') == 'chroma':
        steps.append('chroma')
    if beside_double:
        steps.append('double')
    only_ladder_steps(player, *steps)
    player._tier_take(qt.ordered(qt.closure(steps)), 16, 22, cached=True)
    player.apply_picture()
    before = player._tier_in_effect()
    assert set(qt.shown(before)) == set(steps)
    row, key, line = player._gpu_fit_value(), player._tier_step_key, player.gpu_fit_line()
    assert 'measured before on this GPU' in line
    for compare in (True, False):
        player.compare.setChecked(compare)
        player.apply_picture()
        if compare:
            compare_held(player)
            assert not player.props['glsl-shaders']
        else:
            assert player._tier_in_effect() == before and player._gpu_fit_value() == row
            assert player.tier_cached and player._tier_step_key == key
            assert player.gpu_fit_line() == line


@pytest.mark.parametrize('step', ['restore_chroma', 'max'], ids=['Restore', 'Double'])
def test_fit_counts_the_step_again_after_its_shader_can_be_written(player, monkeypatch, tmp_path, step):
    from luxacris import doubler, player_shaders, rca
    if step == 'max':
        # Fail Movie's own write, independent of the matrix variant's fallback.
        monkeypatch.setattr(player, '_doubler_mma', lambda model=None: model == 'max')
        play_vulkan(player, fps=60)
        player.set_picture({'rescaleDouble': 'double-max'})
    else:
        play(player, fps=60)
    player._tier_take((step,), 16, 22, cached=True)
    player.apply_picture()
    assert_fit_context(player, (step,), step)

    def full_disk(*args, **kwargs):
        raise OSError('disk full')

    monkeypatch.setattr(player_shaders, 'SHADER_CACHE', tmp_path)
    with monkeypatch.context() as patch:
        player._shader_files.clear()
        if step == 'max':
            patch.setattr(doubler, 'shader_file', full_disk)
        else:
            patch.setattr(rca, 'shader_file', full_disk)
        player.apply_picture()
        reason = player.doubler_off if step == 'max' else player.artifact_status
        assert 'could not be written' in reason
        assert_fit_context(player, (step,))
        player.compare.setChecked(True)
        player.apply_picture()
        assert not player._tier_in_effect()
    if step == 'max':
        # Preparation writes the missing file; the next build can load it at the same path.
        assert doubler.shader_file(player.doubler_format, 'clean', tmp_path, activate=player.rescale_policy.double_above,
                                   api=player._renderer()).is_file()
    player.compare.setChecked(False)
    player.apply_picture()
    assert ('double' if step == 'max' else 'rca') in player.active_shaders
    assert_fit_context(player, (step,), step)


def test_mitchell_stops_counting_when_upscale_enlarges_the_picture(player):
    play(player, fps=60, shown=(3456, 1944))
    player._tier_take(('downscale',), 16, 22, cached=True)
    player.apply_picture()
    assert_fit_context(player, ('downscale',), 'downscale')
    player._tier_take(('double',), 16, 22, cached=True)
    player.apply_picture()
    assert 'downscale' in player.tier_steps and 'downscale' not in player._tier_in_effect()


def test_restore_off_counts_when_upscale_leaves_the_luma_to_restore(player):
    play(player, fps=60, params={**HD, 'pixelformat': 'yuv422p'})
    player.set_picture({'rescaleDouble': 'double-stream'})
    player._tier_take(('restore', 'double'), 16, 22, cached=True)
    player.apply_picture()
    assert 'restore' in player._tier_in_effect() and player.rca_tier == 'off'


def test_mitchell_counts_only_for_a_transfer_downscale_can_use(player):
    play(player, fps=60, shown=(1280, 720))
    player._tier_take(('downscale',), 16, 22, cached=True)
    player.apply_picture()
    assert_fit_context(player, ('downscale',), 'downscale')
    player._event({'event': 'property-change', 'name': 'video-params', 'data': {**HD, 'gamma': 'unknown'}})
    assert_fit_context(player, ('downscale',))


def test_mitchell_counts_the_picture_enlarged_by_your_doubler(player, tmp_path):
    from conftest import use_your_shaders
    play(player, fps=60, shown=(3456, 1944))
    shader = tmp_path / 'double.glsl'
    shader.write_text('//!HOOK LUMA\n//!BIND HOOKED\n//!WIDTH HOOKED.w 2 *\n//!HEIGHT HOOKED.h 2 *\n'
                      'vec4 hook() { return HOOKED_tex(HOOKED_pos); }\n', encoding='utf-8')
    use_your_shaders(player, shader, placement='doubler')
    player._tier_take(('downscale',), 16, 22, cached=True)
    player.apply_picture()
    assert player.your_shaders.doubler() and player._tier_in_effect() == ('downscale',)


def test_double_movie_stops_counting_when_double_fails(player):
    play_vulkan(player, fps=60)
    player.set_picture({'rescaleDouble': 'double-max'})
    player._tier_take(('max',), 16, 22, cached=True)
    player.apply_picture()
    assert_fit_context(player, ('max',), 'max')
    player._fail_kind('double')
    player.apply_picture()
    assert player.doubler_model is None
    assert_fit_context(player, ('max',))


@pytest.mark.parametrize('state', ['failed', 'waiting'])
def test_an_unavailable_source_shader_leaves_chroma_available_to_fit(player, tmp_path, monkeypatch, state):
    from conftest import use_your_shaders
    play(player, fps=60)
    player.set_picture({'chroma': 'chroma'})
    shader = tmp_path / 'chroma.glsl'
    shader.write_text('//!HOOK CHROMA\n//!BIND HOOKED\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n', encoding='utf-8')
    use_your_shaders(player, shader, placement='source')
    player._tier_take(('chroma',), 16, 22, cached=True)
    player.apply_picture()
    assert_fit_context(player, ('chroma',))
    if state == 'failed':
        player.your_shaders.fail('yours:' + player.your_shaders.entries[0].path)
    else:
        monkeypatch.setattr(player.your_shaders, '_schedule_checks', lambda: None)
        player.your_shaders.verdicts.clear()
    player.apply_picture()
    source, = player.your_shaders.states
    assert not source.runs and source.waiting is (state == 'waiting')
    assert player._tier_in_effect() == ('chroma',) and player.tier_cached


def test_restore_luma_only_stops_counting_when_restore_does_no_work(player):
    play(player, fps=60)
    player._tier_take(('restore_chroma',), 16, 22, cached=True)
    player.apply_picture()
    assert_fit_context(player, ('restore_chroma',), 'restore_chroma')
    player.hook_idle.add('rca')
    player.apply_picture()
    assert_fit_context(player, ('restore_chroma',))


@pytest.mark.parametrize('step, enabled, disabled', [
    ('sharpen', {'sharpen': True, 'sharpener': 'Auto'}, {'sharpen': False}),
    ('deband', {'deband': True, 'debander': 'Deband · detail-preserving'}, {'deband': False}),
    ('denoise', {'denoise': True}, {'denoise': False}),
    ('denoise_temporal', {'denoise': True, 'denoiseTemporal': True}, {'denoiseTemporal': False}),
    ('dither', {'dither': 'Error diffusion'}, {'dither': 'Blue noise · static'}),
    ('dither10', {'dither': 'Error diffusion'}, {'dither': 'Blue noise · static'}),
    ('bilinear', {'rescale': True, 'chroma': 'spline36'}, {'rescale': False}),
])
@pytest.mark.parametrize('change', ['option', 'preset', 'size', 'depth', 'track'])
def test_fit_waits_for_compare_to_end_after_a_picture_change(player, step, enabled, disabled, change):
    play(player, fps=60)
    if step == 'deband':
        player.gpu_context = 'winvk'
    resize(player, 3840, 2160)
    player.set_picture({'rescaleDoubleFrom': None, 'artifacts': False, **enabled})
    depth = 'rgb10a2' if step == 'dither10' else 'rgba8'
    player._swapchain(depth)
    if change == 'preset':
        on = player.presets.new_preset(player.presets.working(), 'With the stage')
        player.set_picture(disabled)
        off = player.presets.new_preset(player.presets.working(), 'Without the stage')
        player.presets.command({'op': 'choose', 'id': on})
    player._tier_take((step,), 16, 22, cached=True)
    player.apply_picture()
    assert player._tier_in_effect() == (step,) and player.tier_cached

    for back in (False, True):
        player.toggle_compare()
        if change == 'option':
            player.set_picture(enabled if back else disabled, end_compare=False)
        elif change == 'preset':
            player.presets.command({'op': 'choose', 'id': on if back else off})
        elif change == 'size':
            resize(player, *((3840, 2160) if back else (1920, 1080)))
        elif change == 'depth':
            other = 'rgba8' if step == 'dither10' else 'rgb10a2'
            player._swapchain(depth if back else other)
        else:
            fmt = 'yuv420p' if back else 'yuv444p'
            player._event({'event': 'property-change', 'name': 'video-params', 'data': {**HD, 'pixelformat': fmt}})
        compare_held(player)
        assert player.compare.isChecked() and not player.props['glsl-shaders']
        player.toggle_compare()
        assert player.tier_steps == (step,)
        if back or change in ('option', 'preset'):
            assert bool(player._tier_in_effect()) is back


def test_opening_a_file_in_compare_holds_fit_for_that_file(player):
    play(player, fps=60)
    player.toggle_compare()
    player._event({'event': 'start-file'})
    player._event({'event': 'property-change', 'name': 'video-params', 'data': dict(HD)})
    player.set_picture({'sharpen': True, 'sharpener': 'Medium'}, end_compare=False)
    compare_held(player)
    assert not player.tier_steps and not player.props['glsl-shaders']
    player.toggle_compare()
    assert player.sharpen_strength == 'medium'


def test_compare_holds_the_selected_presets_count_for_upscale_and_sharpen(player):
    play(player, fps=30)
    settings = {'sharpen': True, 'sharpener': 'Medium', 'rescale': True, 'chroma': 'bilinear',
                'denoise': False, 'artifacts': False, 'deband': False, 'dither': 'Blue noise · static'}
    player.set_picture({**settings, 'rescale': False, 'sharpen': False})
    off = player.presets.new_preset(player.presets.working(), 'Original size')
    player.set_picture(settings)
    on = player.presets.new_preset(player.presets.working(), 'Larger picture')
    timing = passes(dbl=8.5, rest=15)
    timing['fresh'].append({'desc': 'luxacris sharpen (medium)', 'avg': 5.5e6})
    read(player, timing)
    read(player, timing)
    player._tier_reset()
    player.video_fps = 60
    player.apply_picture()
    assert qt.shown(player.tier_steps) == ('double', 'sharpen') and player.tier_cached
    for preset, expected in [(off, ()), (on, ('double', 'sharpen'))]:
        player.toggle_compare()
        player.presets.command({'op': 'choose', 'id': preset})
        compare_held(player)
        player.toggle_compare()
        assert qt.shown(player._tier_in_effect()) == expected and player.tier_cached is bool(expected)


@pytest.mark.parametrize('step, options, status', [
    ('denoise_temporal', {'denoise': True, 'denoiseTemporal': True}, '_denoise_value'),
    ('bilinear', {'chroma': 'spline36'}, '_chroma_line'),
])
def test_the_drawn_picture_has_no_fit_substitution_in_compare(player, step, options, status):
    play(player, fps=60)
    player.set_picture(options)
    player._tier_take((step,), 16, 22, cached=True)
    player.apply_picture()
    assert 'too slow' in getattr(player, status)()
    player.toggle_compare()
    assert step in player.tier_steps and 'too slow' not in (getattr(player, status)() or '')
    assert not player._tier_candidates_used


def test_restore_off_shows_the_write_failure_then_returns_after_a_good_write(player, monkeypatch, tmp_path):
    from luxacris import player_shaders, rca
    play(player, fps=60)
    steps = qt.ordered(qt.closure(('restore',)))
    player._tier_take(steps, 16, 22, cached=True)
    player.apply_picture()
    assert_fit_context(player, steps, 'restore')
    monkeypatch.setattr(player_shaders, 'SHADER_CACHE', tmp_path)
    player._shader_files.clear()

    def full_disk(*args, **kwargs):
        raise OSError('disk full')

    with monkeypatch.context() as patch:
        patch.setattr(rca, 'shader_file', full_disk)
        player.apply_picture()
        assert 'could not be written' in player.artifact_status and 'too slow' not in player.artifact_status
        assert_fit_context(player, steps)
    player.apply_picture()
    assert_fit_context(player, steps, 'restore')


def test_fit_waits_for_compare_to_end_when_double_finishes_writing(player, monkeypatch, tmp_path):
    from luxacris import player_shaders
    monkeypatch.setattr(player, '_doubler_mma', lambda model=None: model == 'max')
    play_vulkan(player, fps=60)
    player.set_picture({'rescaleDouble': 'double-max'})
    player._tier_take(('max',), 16, 22, cached=True)
    player.apply_picture()
    requests = []
    monkeypatch.setattr(player_shaders, 'SHADER_CACHE', tmp_path)
    monkeypatch.setattr(player, 'SHADER_WORKER', True)
    monkeypatch.setattr(player, '_write_shader_later', lambda key, make: requests.append((key, make)))
    player._shader_files.clear()
    player.apply_picture()
    key, write = requests[-1]
    assert key[2] == 'clean' and not key[-1]
    player.toggle_compare()
    player._shader_ready(key, None, 'disk full')
    compare_held(player)
    assert player.tier_steps == ('max',) and not player.props['glsl-shaders']
    player._shader_ready(key, write(), '')
    compare_held(player)
    player.toggle_compare()
    assert player.doubler_model == 'clean' and player._tier_in_effect() == ('max',)


def test_the_processed_picture_gets_its_output_depths_key_after_compare(player):
    play(player, fps=60)
    player.set_picture({'dither': 'Error diffusion'})
    player._swapchain('rgb10a2')
    player._tier_take(('dither10',), 16, 22, cached=True)
    player.apply_picture()
    key = player._tier_step_key
    assert key is not None
    player.toggle_compare()
    assert player._tier_step_key == key
    player._swapchain('rgba8')
    compare_held(player)
    player.toggle_compare()
    assert player._tier_step_key is None


def test_auto_dither_resumes_at_the_processed_pictures_refresh_rate(player, monkeypatch):
    from luxacris import dither
    play(player, fps=24)
    resize(player, 3840, 2160)
    player.display_fps = 120
    monkeypatch.setattr(player, '_output_stages', lambda: dither.EXACT)
    player.set_picture({'dither': 'Auto', 'motion': 'Off'})
    player._swapchain('rgb10a2')
    player._tier_take(('dither10',), 16, 22, cached=True)
    player.apply_picture()
    assert player._tier_in_effect() == ('dither10',)
    player.toggle_compare()
    player.set_picture({'motion': 'Partial'}, end_compare=False)
    compare_held(player)
    player.toggle_compare()
    assert player.motion_running and not player._tier_in_effect()


def test_a_cached_stepped_reading_names_only_the_changes_that_ran(player):
    play(player, fps=60)
    player.set_picture({'sharpen': False, 'chroma': 'bilinear'})
    player._tier_take(('sharpen', 'restore_chroma'), 16, 22, cached=False)
    player.apply_picture()
    assert player._tier_in_effect() == ('restore_chroma',)
    assert qt.cache().put(player._tier_step_key, qt.Costs(28, double=15), steps=('restore_chroma',))
    player._tier_step_judged = None
    player.apply_picture()
    assert any('measured before on this GPU with Restore luma only: whole frame 28.0 ms' in n for n in player.notes)


def test_disallowing_sharpen_during_compare_limits_the_final_cached_choice(player):
    faster_speeds_during_compare(player, ranked=False)
    player.presets.command({'op': 'step', 'id': 'sharpen', 'on': False})
    player.compare.setChecked(False)
    player.apply_picture()
    # Without Sharpen no allowed combination fits the final budget in this mode.
    assert not player.tier_steps and not player.tier_cached and player.sharpen_strength == 'medium'


@pytest.mark.parametrize('denoise_off', [False, True], ids=['Temporal running', 'Denoise off'])
def test_locking_denoise_clears_the_label_of_restore_chosen_without_temporal(player, denoise_off):
    play(player, fps=60)
    player.output_depth = 8
    player.set_picture({'chroma': 'bilinear', 'denoise': True, 'denoiseTemporal': True, 'sharpen': False,
                        'deband': False, 'dither': 'Blue noise · static'})
    only_ladder_steps(player, 'denoise_temporal', 'denoise', 'restore_chroma')
    slow = passes(dbl=3, ry=.7, rc=.2, rest=4.8)
    slow['fresh'].append({'desc': 'luxacris denoise 1', 'avg': 9e6})
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('denoise_temporal',) and not player.tier_cached

    cost = qt.Costs(24, double=3, restore=10, restore_chroma=8, denoise=3)
    assert qt.cache().put(player._tier_step_key, cost, steps=player.tier_steps)
    player._tier_step_judged = None
    player.apply_picture()
    assert player._tier_in_effect() == ('denoise_temporal', 'restore_chroma') and player.tier_cached
    if denoise_off:
        slow = passes(dbl=4, ry=1, rest=10)
        slow['fresh'].append({'desc': 'luxacris denoise 1', 'avg': 7e6})
        read(player, slow)
        read(player, slow)
        assert player._tier_in_effect() == ('denoise', 'restore_chroma') and not player.tier_cached

    player.presets.command({'op': 'lock', 'stage': 'denoise', 'on': True})
    assert player._tier_in_effect() == ('restore_chroma',) and 'temporal' in Path(player.denoise_active).name
    assert 'measured before on this GPU' not in player.gpu_fit_line()


def cached_restore_after_live_sharpen(player):
    play(player, fps=30)
    player.output_depth = 8
    player.set_picture({'chroma': 'bilinear', 'sharpen': False, 'denoise': False, 'deband': False,
                        'dither': 'Blue noise · static'})
    assert player.presets.plan().mode == 'ranked' and player.presets.plan().allowed == qt.ON_AS_SHIPPED
    key = player._tier_key
    slow = passes(dbl=4, ry=2, rc=8, rest=10)
    read(player, slow)
    read(player, slow)
    assert qt.cache().get(key).frame == 24 and not player.tier_steps
    player._tier_reset()
    player.video_fps = 60
    player.set_picture({'sharpen': True, 'sharpener': 'Medium'})
    slow = passes(dbl=3, ry=1, rc=.2, rest=11.8)
    slow['fresh'].append({'desc': 'luxacris sharpen (medium)', 'avg': 6e6})
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('sharpen',) and not player.tier_cached
    player.set_picture({'sharpen': False})
    assert player._tier_key == key and player.tier_steps == ('restore_chroma', 'sharpen')
    assert player._tier_in_effect() == ('restore_chroma',) and player.tier_cached


@pytest.mark.parametrize('compare', [True, False], ids=['Compare', 'processed'])
def test_disallowing_sharpen_removes_the_cached_restore_label_even_during_compare(player, compare):
    cached_restore_after_live_sharpen(player)
    player.set_picture({'sharpen': True})
    assert player._tier_in_effect() == ('restore_chroma', 'sharpen') and player.tier_cached
    player.compare.setChecked(compare)
    player.apply_picture()
    player.presets.command({'op': 'step', 'id': 'sharpen', 'on': False})
    player.compare.setChecked(False)
    player.apply_picture()
    assert player._tier_in_effect() == ('restore_chroma',) and player.sharpen_strength == 'medium'
    assert 'measured before on this GPU' not in player.gpu_fit_line()


def test_disallowing_inherited_sharpen_drops_the_label_even_if_the_viewer_had_switched_it_off(player):
    cached_restore_after_live_sharpen(player)
    picture = player._tier_applied
    player.presets.command({'op': 'step', 'id': 'sharpen', 'on': False})
    assert player._tier_applied == picture and player._tier_in_effect() == ('restore_chroma',)
    assert 'measured before on this GPU' not in player.gpu_fit_line()


@pytest.mark.parametrize('preparing', [True, False], ids=['preparing', 'ready'])
def test_giving_back_temporal_clears_the_chroma_label_whether_denoise_was_preparing_or_ready(player, monkeypatch, preparing):
    single_stage(player, rescale=True, denoise=True, denoiseTemporal=True, chroma='chroma')
    only_ladder_steps(player, 'denoise_temporal', 'chroma')
    monkeypatch.setattr(player, '_denoise_waits', lambda shader: preparing and 'denoise_temporal' in player.tier_steps)
    player._tier_take(('denoise_temporal',), 16, 22, cached=True)
    player.apply_picture()
    player._tier_take(('chroma',), 14, 19, cached=True)
    player.apply_picture()
    assert ('denoise_temporal' in player._tier_in_effect()) is not preparing
    assert player.tier_cached
    player.presets.command({'op': 'step', 'id': 'denoise_temporal', 'on': False})
    monkeypatch.setattr(player, '_denoise_waits', lambda shader: False)
    player.apply_picture()
    assert player._tier_in_effect() == ('chroma',)
    assert 'measured before on this GPU' not in player.gpu_fit_line()


def test_only_the_cached_sharpen_choice_labels_live_chroma_at_a_faster_speed(player):
    play(player, fps=30)
    player.output_depth = 8
    player.set_picture({'rescale': True, 'rescaleDoubleFrom': None, 'artifacts': False, 'chroma': 'chroma',
                        'sharpen': True, 'sharpener': 'Medium', 'denoise': False, 'deband': False, 'dither': 'Blue noise · static'})
    slow = passes(best=8, rest=19)
    slow['fresh'].append({'desc': 'luxacris sharpen (medium)', 'avg': 8e6})
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('chroma',) and not player.tier_cached
    player.speed.setValue(1.3)
    player._tier_rate_changed()
    assert player._tier_in_effect() == ('chroma', 'sharpen') and player.tier_cached
    player.set_picture({'sharpen': False})
    assert player._tier_in_effect() == ('chroma',) and 'measured before' not in player.gpu_fit_line()
    player.set_picture({'sharpen': True})
    assert 'measured before on this GPU' in player.gpu_fit_line()


def test_a_later_restore_off_cannot_keep_the_label_when_restore_is_locked(player):
    play(player, fps=60)
    player.output_depth = 8
    player.set_picture({'chroma': 'chroma', 'sharpen': False, 'denoise': False, 'deband': False,
                        'dither': 'Blue noise · static'})
    only_ladder_steps(player, 'restore_chroma', 'restore', 'chroma')
    slow = passes(dbl=2, ry=3, rc=8, rest=11)
    read(player, slow)
    read(player, slow)
    assert player.tier_steps == ('restore_chroma',) and not player.tier_cached
    cost = qt.Costs(24, double=2, restore=3, chroma=15)
    assert qt.cache().put(player._tier_step_key, cost, steps=player.tier_steps)
    player._tier_step_judged = None
    player.apply_picture()
    assert player.tier_steps == ('restore_chroma', 'chroma') and player.tier_cached
    slow = passes(dbl=4, ry=7, rest=11)
    read(player, slow)
    read(player, slow)
    assert qt.shown(player._tier_in_effect()) == ('restore', 'chroma') and not player.tier_cached
    player.presets.command({'op': 'lock', 'stage': 'restore', 'on': True})
    assert player._tier_in_effect() == ('chroma',)
    assert 'measured before on this GPU' not in player.gpu_fit_line()


@pytest.mark.parametrize('cached,failed', [(False, True), (True, True), (False, False)],
                         ids=['live Stream fails', 'cached Stream fails', 'Stream disallowed'])
def test_losing_double_stream_clears_the_label_of_chroma_chosen_with_it(player, cached, failed):
    play(player, fps=60)
    player.set_picture({'chroma': 'chroma'})
    player._tier_take(('stream',), 16, 22, cached=cached)
    player.apply_picture()
    player._tier_take(('chroma',), 16, 19, cached=True)
    player.apply_picture()
    assert player._stream_stepped and player.tier_cached
    if failed:
        player._tier_stream_lose('failed on this GPU')
        player.apply_picture()
    else:
        player.presets.command({'op': 'step', 'id': 'stream', 'on': False})
    assert player.tier_steps == ('chroma',)
    assert 'measured before on this GPU' not in player.gpu_fit_line()


def step_up(window):
    """Two readings of the default chain that fit: the step up is tried."""
    read(window, passes(**MOVIE))
    read(window, passes(**MOVIE))


@needs_double
@needs_max
@pytest.mark.parametrize('only_fast', [False, True], ids=['steps off', 'only above 30 fps'])
def test_a_fitting_frame_recovers_the_step_up_with_steps_held(player, only_fast):
    play_vulkan(player)
    player.set_picture({'artifacts': False, 'chroma': 'bilinear', 'sharpen': False, 'deband': False,
                        'dither': 'Blue noise · static'})
    if only_fast:
        for step in player.presets.plan().allowed:
            player.presets.command({'op': 'when', 'id': step, 'condition': 'hfr'})
    else:
        only_ladder_steps(player)
    assert not player.presets.plan().allowed
    for _ in range(2):
        read(player, passes(dbl=40, rest=5, mma=' mma'))
    assert player.tier_drops
    player.apply_picture()
    assert player.tier_drops and player._cost_timer.isActive()
    step_up(player)
    assert not player.tier_drops and player.doubler_up


@needs_double
@needs_max
def test_double_movie_is_measured_after_the_step_back_with_all_steps_off(player):
    play_vulkan(player)
    player.set_picture({'artifacts': False, 'chroma': 'bilinear', 'deband': False, 'sharpen': False,
                        'dither': 'Blue noise · static'})
    only_ladder_steps(player)
    step_up(player)
    assert player.doubler_up
    for _ in range(2):
        read(player, passes(dbl=45, rest=5, mma=' mma'))
    assert not player.tier_up and player.doubler_model == 'clean'
    for _ in range(2):
        read(player, passes(dbl=40, rest=5, mma=' mma'))
    assert player.tier_drops and player._cost_timer.isActive() and player.tier_cost.frame == 45


def age(key, seconds):
    """A cache entry measured `seconds` earlier, in the file too (a later put reads the file again and keeps the
    newer entry of a chain)."""
    cache = qt.cache()
    data = json.loads(cache.path.read_text(encoding='utf-8'))
    data['entries'][key]['epoch'] -= seconds
    cache.path.write_text(json.dumps(data), encoding='utf-8')
    cache.load()[key]['epoch'] -= seconds


def test_double_maxs_time_is_estimated_from_double_movies_at_the_largest_measured():
    assert qt.MAX_SHARE < 0.228 < qt.MOVIE_SHARE         # below every measured share: the estimate errs high
    assert qt.max_estimate(3.0) == pytest.approx(3.0 / 0.22) and qt.max_estimate(0.0) == 0.0
    assert qt.max_estimate(qt.movie_estimate(12.0)) > 12.0
    assert qt.up_frame(qt.Costs(4.5, 3.0)) == pytest.approx(1.5 + 3.0 / 0.22)
    assert qt.up_frame(qt.Costs(4.5)) is None           # Double's passes not timed: no estimate
    assert qt.room(10.0, 12.0) and not qt.room(10.0, 11.9) and not qt.room(None, 12.0) and not qt.room(1.0, None)
    assert qt.room(10.0, 10.0 * (1 + qt.NOISE)) and not qt.room(10.0, 0)


def test_the_step_ups_cache_key_is_no_other_chains():
    parts = {'api': 'vulkan', 'shaders': ['double:a.glsl']}
    assert len({qt.key(parts), qt.up_key(parts), qt.stepped_key(parts, ('max',), ['double:a.glsl']),
                qt.stepped_key(parts, (), [])}) == 4
    assert qt.up_key(parts) == qt.up_key(dict(parts)) != qt.up_key({**parts, 'power': 'battery'})


def test_the_row_and_the_line_say_the_step_up():
    assert qt.value(True, (), False, up=True) == 'Auto · 1 step up'
    assert qt.value(True, (), False, measuring=True, up=True) == 'Auto · 1 step up'
    assert qt.value(True, ('double',), False, up=True) == 'Auto · 1 step down'      # never both: steps come first
    assert qt.value(False, (), False, up=True) == 'Keep my choices'
    cost = qt.Costs(13.5, 12.0)
    assert qt.line(True, (), False, cost, 41.7, 24.0, up=True) == (
        'Double Max in place of Double Movie · 13.5 of 41.7 ms per frame at 24 fps')
    assert qt.line(True, (), False, cost, 41.7, 24.0, cached=True, up=True).startswith(
        'Double Max in place of Double Movie (measured before on this GPU) · 13.5 of')
    assert qt.line(True, (), False, None, 41.7, 24.0, measuring=True, up=True) == 'Double Max in place of Double Movie'
    assert qt.line(True, (), False, cost, 41.7, 24.0) == 'Everything runs · 13.5 of 41.7 ms per frame at 24 fps'


@needs_double
@needs_max
def test_auto_takes_double_max_where_the_frame_has_room_and_says_so(player):
    play_vulkan(player)
    key = player._tier_key
    read(player, passes(**MOVIE))
    assert not player.tier_up and player.doubler_model == 'clean'        # one reading decides nothing
    read(player, passes(**MOVIE))
    assert player.tier_up and player.doubler_up and player.doubler_model == 'max' and player.doubler_asked == 'clean'
    assert player.tier_steps == () and player._tier_key == key           # the chain is still the chain
    assert any(n == 'Player: Fit to this GPU: Double Max in place of Double Movie (15.1 ms expected of 41.7 ms, '
               "from Double Movie's measured 3.0 ms: measuring)" for n in player.notes), player.notes[-3:]
    values = player.picture_values()
    assert values['rescale'] == 'On · Double (Double Max in place of Double Movie)'
    assert values['gpuFit'] == 'Auto · 1 step up'
    assert player.gpu_fit_line() == 'Double Max in place of Double Movie'       # nothing read with it yet
    assert 'Fit to this GPU: Double Max in place of Double Movie' in player.processing_lines()    # the I overlay
    assert any('Double Max 2× · in place of Double Movie (this GPU has room)' in line
               for line in player.processing_lines())
    up = qt.up_key(player._tier_parts)
    assert player._tier_up_key == up != key and qt.cache().get(up) is None
    read(player, passes(**MAX))
    assert player.tier_up and player.doubler_model == 'max'
    assert player.gpu_fit_line() == 'Double Max in place of Double Movie · 13.5 of 41.7 ms per frame at 24 fps'
    # each chain has its own entry: the chain's is Double Movie's reading, never Double Max's
    assert qt.cache().get(key)._replace(passes=None) == pytest.approx(qt.Costs(4.5, 3.0, passes=None))
    assert qt.cache().get(up)._replace(passes=None) == pytest.approx(qt.Costs(13.5, 12.0, passes=None))
    entry = qt.cache().entries[up]
    assert entry['stepped'] == ['up'] and 'Double Max in place of Double Movie' in entry['what']
    # the next file: the cache decides before the first frame
    player._event({'event': 'start-file'})
    assert not player.tier_up
    play_max = player.notes[:]
    play(player, fps=24.0)
    player.gpu_context = 'winvk'
    player.apply_picture()
    assert player.tier_up and player.doubler_model == 'max' and player._tier_up_cached
    assert any(n == 'Player: Fit to this GPU: Double Max in place of Double Movie (measured before on this GPU: '
               'whole frame 13.5 ms of 41.7 ms)' for n in player.notes[len(play_max):]), player.notes[len(play_max):]
    assert player.gpu_fit_line() == 'Double Max in place of Double Movie (measured before on this GPU)'


@needs_double
@needs_max
def test_no_step_up_where_the_estimate_leaves_no_room(player):
    """At 60 fps (16.7 ms) Double Max's estimated frame, 15.1 ms, fits but leaves no room: Double Movie stays."""
    play_vulkan(player, fps=60.0)
    for _ in range(4):
        read(player, passes(**MOVIE))
    assert not player.tier_up and player.doubler_model == 'clean' and player.tier_steps == ()
    assert not any('Double Max' in n for n in player.notes)
    assert player.picture_values()['gpuFit'] == 'Auto'
    assert qt.cache().get(player._tier_up_key) is None


@needs_double
@needs_max
def test_double_max_needs_two_slow_readings_of_the_same_picture_to_go_back(player):
    play_vulkan(player)
    step_up(player)
    assert player.doubler_model == 'max'
    slow = passes(dbl=35, rest=1.5, mma=' mma')        # 36.5 ms of 41.7: within the budget, without room
    read(player, slow)
    assert player._tier_up_misses == 1
    key = player._tier_up_key
    resize(player, 3760, 2120)
    assert player._tier_up_key != key
    assert player.tier_up and player.doubler_model == 'max'
    read(player, slow)
    assert player.tier_up and player._tier_up_misses == 1
    read(player, slow)
    assert not player.tier_up


@needs_double
@needs_max
def test_a_step_up_whose_readings_leave_no_room_goes_back_and_steps_nothing_down(player):
    """Double Max's own readings decide: two in a row without room (here even over the budget) and Double Movie
    doubles again, with nothing stepped down and no frames said to drop; the chain's entry stays Double Movie's.
    Not tried again in this file, nor in the next (the cache holds the reading), until that reading is a week old."""
    play_vulkan(player)
    step_up(player)
    assert player.doubler_model == 'max'
    key, up = player._tier_key, player._tier_up_key
    read(player, passes(**MAX))                          # with room: the chain with Double Max has its entry
    assert qt.cache().get(up).frame == pytest.approx(13.5)
    slow = passes(dbl=45.0, rest=1.5, mma=' mma')        # 46.5 ms of 41.7
    read(player, slow)
    assert player.tier_up and player.doubler_model == 'max'              # one reading decides nothing
    read(player, passes(dbl=48.0, rest=1.5, mma=' mma'))                 # the better of the two decides, and is kept
    assert not player.tier_up and player.doubler_model == 'clean' and not player.doubler_up
    assert player.tier_steps == () and not player.tier_drops
    assert any(n.startswith('Player: Fit to this GPU: Double Max in place of Double Movie undone (measured: whole '
                            'frame 46.5 of 41.7 ms') and n.endswith('leaves no room)')
               for n in player.notes), player.notes[-2:]
    assert player.picture_values()['rescale'] == 'On · Double'
    assert player.picture_values()['gpuFit'] == 'Auto · measuring…'      # Double Movie's chain is read again
    assert qt.cache().get(key)._replace(passes=None) == pytest.approx(qt.Costs(4.5, 3.0, passes=None))
    assert qt.cache().get(up)._replace(passes=None) == pytest.approx(qt.Costs(46.5, 45.0, passes=None))
    step_up(player)
    step_up(player)
    assert not player.tier_up and player.doubler_model == 'clean'        # not again in this file
    player._event({'event': 'start-file'})
    play_vulkan(player)
    step_up(player)
    assert not player.tier_up and player.doubler_model == 'clean'        # nor in the next: the cache says no room
    # a week later that reading no longer decides: tried again
    age(up, qt.STEPPED_S + 60)
    player._event({'event': 'start-file'})
    play_vulkan(player)
    assert not player.tier_up
    step_up(player)
    assert player.tier_up and player.doubler_model == 'max'


@needs_double
@needs_max
def test_a_step_up_that_fits_without_room_goes_back_too(player):
    """The step up is kept only with room: 36 ms of 41.7 fits, and still Double Movie doubles again."""
    play_vulkan(player)
    step_up(player)
    tight = passes(dbl=34.5, rest=1.5, mma=' mma')
    read(player, tight)
    read(player, passes(**MAX))                         # a reading with room between: counted afresh
    read(player, tight)
    assert player.tier_up
    read(player, tight)
    assert not player.tier_up and player.doubler_model == 'clean' and player.tier_steps == ()


def _battery(player, monkeypatch):
    monkeypatch.setattr(qt, 'power_source', lambda: 'battery')


def _saver(player, monkeypatch):
    monkeypatch.setattr(qt, 'power_source', lambda: 'energy saver')


def _keep(player, monkeypatch):
    player.gpu_fit.setCurrentText('Keep my choices')


def _smooth(player, monkeypatch):
    player._motion_level = lambda: 'smooth'


def _direct3d(player, monkeypatch):
    player.gpu_context = 'd3d11'


def _not_shipped(player, monkeypatch):
    shipped = doubler.shipped
    monkeypatch.setattr(doubler, 'shipped', lambda model: model != 'max' and shipped(model))


def _locked(player, monkeypatch):
    monkeypatch.setattr(player.presets, 'locks', lambda: frozenset({'double'}))


def _failed_check(player, monkeypatch):
    from luxacris import matrix_cores
    monkeypatch.setattr(matrix_cores, 'decide', lambda context, plugin='': (False, 'the check found a wrong picture'))


def _pending(player, monkeypatch):
    player._doubler_pending = lambda model: model == 'max'


def _none(player, monkeypatch):
    pass


@needs_double
@needs_max
@pytest.mark.parametrize('held, why', [
    (_none, ''), (_battery, 'on the battery'), (_saver, 'energy saver on'), (_keep, 'Keep my choices'),
    (_smooth, "Motion's Smooth is chosen"), (_direct3d, 'Double Max needs matrix cores'),
    (_not_shipped, 'Double Max is not in this build'), (_locked, 'Double locked in the preset Defaults'),
    (_failed_check, 'Double Max needs matrix cores'), (_pending, '')], ids=lambda v: getattr(v, '__name__', None))
def test_the_step_up_is_taken_only_where_it_may_be(player, monkeypatch, held, why):
    """Each condition alone keeps Double Movie doubling, with readings that would have room; the control (none
    of them) takes the step up. While Double Max's programs are not prepared it is not taken either, and Upscale
    never stands in."""
    play_vulkan(player)
    held(player, monkeypatch)
    player.apply_picture()
    assert player._tier_up_off() == why
    for _ in range(3):
        read(player, passes(**MOVIE))
    taken = held is _none
    assert player.tier_up == taken and player.doubler_up == taken
    if held is not _direct3d and held is not _failed_check:
        assert player.doubler_model == ('max' if taken else 'clean'), player.doubler_off
    assert ('double' in player.active_shaders) and player.tier_steps == ()
    assert any('Double Max in place of Double Movie' in n for n in player.notes) == taken


@needs_double
@needs_max
@pytest.mark.parametrize('choice', ['DOUBLER_STREAM', 'DOUBLER_MAX'])
def test_no_step_up_from_a_model_the_viewer_chose(player, choice):
    """Only the policy's default, Double Movie, steps up: a chosen Double Stream stays, and a chosen Double Max
    is Double Max already (its own rules step it down)."""
    from luxacris import config
    if not doubler.shipped(config.DOUBLER_MODELS[getattr(config, choice)]):
        pytest.skip('not in this build')
    player._set_rescale_policy(config.rescale_policy({'double': getattr(config, choice)}), apply=False)
    play(player, fps=24.0)
    player.gpu_context = 'winvk'
    player.apply_picture()
    assert player._tier_up_off() == 'Double Movie is not the model asked for'
    for _ in range(3):
        read(player, passes(**MOVIE))
    assert not player.tier_up and not player.doubler_up
    assert not any('Double Max in place of Double Movie' in n for n in player.notes)


@needs_double
@needs_max
def test_on_the_battery_the_step_up_ends_at_once_and_mains_power_brings_it_back(player, monkeypatch):
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    assert player.tier_up and player.doubler_model == 'max'
    monkeypatch.setattr(qt, 'power_source', lambda: 'battery')
    player.power_message()
    assert not player.tier_up and player.doubler_model == 'clean' and not player.doubler_up
    assert any(n == 'Player: Fit to this GPU: Double Max in place of Double Movie undone (on the battery)'
               for n in player.notes), player.notes[-3:]
    step_up(player)
    assert not player.tier_up                           # readings with room change nothing on the battery
    monkeypatch.setattr(qt, 'power_source', lambda: '')
    player.power_message()
    assert player.tier_up and player.doubler_model == 'max' and player._tier_up_cached     # by the cache, at once


@needs_double
@needs_max
def test_choosing_smooth_ends_the_step_up(player):
    play_vulkan(player)
    step_up(player)
    assert player.doubler_model == 'max'
    player._motion_level = lambda: 'smooth'
    player.apply_picture()
    assert not player.tier_up and player.doubler_model == 'clean'
    assert any("undone (Motion's Smooth is chosen)" in n for n in player.notes)


@needs_double
@needs_max
def test_a_tighter_budget_ends_the_step_up_by_the_cache_and_the_old_one_brings_it_back(player):
    """At 3× the frame may take 13.9 ms: Double Max's cached 13.5 ms leaves no room, so Double Movie doubles
    before a frame drops, with nothing stepped down (the chain's own 4.5 ms fits); back at 1× the cache takes
    the step up again."""
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    player.speed.setValue(3.0)
    player._tier_rate_changed()
    assert not player.tier_up and player.doubler_model == 'clean' and player.tier_steps == ()
    assert any('undone (measured before on this GPU: whole frame 13.5 ms leaves no room in 13.9 ms)' in n
               for n in player.notes), player.notes[-3:]
    step_up(player)
    assert not player.tier_up                           # another speed's readings try nothing
    player.speed.setValue(1.0)
    player._tier_rate_changed()
    assert player.tier_up and player.doubler_model == 'max'


@needs_double
@needs_max
def test_a_step_down_ends_the_step_up(player):
    """The chain's own cached cost no longer fits a tighter budget: the step down is taken, and Double Max is not
    kept beside it."""
    without_stream(player)
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    qt.cache().put(player._tier_key, qt.Costs(20.0, 15.0))    # the chain measured slower meanwhile
    player.speed.setValue(3.0)                           # 13.9 ms a frame: 20 ms needs a step
    player._tier_rate_changed()
    assert player.tier_steps == ('double',) and not player.tier_up and not player.doubler_up
    assert player.doubler_model is None and 'upscale' in player.active_shaders
    assert any('undone (the frame has no room)' in n for n in player.notes), player.notes[-4:]


@needs_double
@needs_max
def test_compare_shows_the_chain_without_the_step_up_and_gives_it_back(player):
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    player.compare.setChecked(True)
    player.apply_picture()
    assert 'double' not in player.active_shaders and not player.doubler_up
    player.compare.setChecked(False)
    player.apply_picture()
    assert player.doubler_model == 'max' and player.doubler_up


@needs_double
@needs_max
def test_double_movie_doubles_while_double_maxs_shader_is_written(player, monkeypatch, tmp_path):
    """The step up never waits with Upscale in Double's place: while the worker writes Double Max's file, Double
    Movie doubles and no reading counts; the file's arrival takes the step up."""
    play_vulkan(player)
    written = []
    files = player._shader_files
    with monkeypatch.context() as held:              # the test's own stand-ins alone end here, not the fixtures'
        held.setattr(type(player), 'SHADER_WORKER', True)
        held.setattr(player, '_write_shader_later', lambda key, make: written.append((key, make)))
        held.setattr(doubler, 'shader_path', _missing_max(doubler.shader_path, tmp_path))
        step_up(player)
        assert player.tier_up and player._max_up_wait and not player.doubler_up
        assert player.doubler_model == 'clean' and 'double' in player.active_shaders
        assert player.picture_values()['rescale'] == 'On · Double'
        assert player._tier_held() == "Double Max's shader being written"
        (key, make), = written[:1]
        assert key[2] == 'max' and key[-1] is True
        cost = player.tier_cost
        read(player, passes(**MAX))
        assert player.tier_cost is cost and qt.cache().get(player._tier_up_key) is None      # not a reading
    files[key] = make()
    player._shader_ready(key, files[key], '')
    assert player.doubler_up and player.doubler_model == 'max' and not player._max_up_wait


def _missing_max(real, folder, missing='max'):
    """doubler.shader_path as where Double Max's file is not written yet: in `folder`, the test's own (a name in
    the shared shader folder could be written by another run)."""
    def path(fmt, model, *args, **kwargs):
        found = real(fmt, model, *args, **kwargs)
        return folder / found.name if model == missing else found
    return path


@needs_double
def test_no_reading_counts_while_the_doublers_own_shader_is_written(player, monkeypatch, tmp_path):
    """The doubler's file not written yet: another picture runs meanwhile, and the player says which shader it
    waits for (double_awaited: Fit to this GPU takes no reading, and a copy of the picture waits too)."""
    play_vulkan(player)
    assert player.double_awaited() == ''
    monkeypatch.setattr(type(player), 'SHADER_WORKER', True)
    monkeypatch.setattr(player, '_write_shader_later', lambda key, make: None)
    monkeypatch.setattr(doubler, 'shader_path', _missing_max(doubler.shader_path, tmp_path, 'clean'))
    player._shader_files.clear()
    player.apply_picture()
    assert player.doubler_off == 'shader being written' and 'double' not in player.active_shaders
    assert player.double_awaited() == "Double Movie's shader being written" == player._tier_held()


@needs_double
@needs_max
def test_a_double_max_shader_that_cannot_be_written_ends_the_step_up_and_blames_no_matrix_cores(player, monkeypatch,
                                                                                                tmp_path):
    play_vulkan(player)
    monkeypatch.setattr(doubler, 'shader_path', _missing_max(doubler.shader_path, tmp_path))

    asked = []

    def fail(fmt, model, *args, **kwargs):
        asked.append(model)
        raise OSError('disk full')
    monkeypatch.setattr(doubler, 'shader_file', fail)
    step_up(player)
    assert not player.tier_up and not player.doubler_up and player.doubler_model == 'clean'
    assert asked == ['max']
    assert player.doubler_mma and not player.doubler_mma_failed         # Double Movie keeps its matrix cores
    assert any("undone (Double Max's shader could not be written)" in n for n in player.notes), player.notes[-3:]
    assert not any('matrix' in n.lower() for n in player.notes)
    for _ in range(3):                  # said once: not tried again in this file
        read(player, passes(**MOVIE))
    assert sum('Double Max in place of Double Movie (' in n for n in player.notes) == 1, player.notes
    assert not player.tier_up and not player._tier_up_open()
    read(player, passes(dbl=45.0, rest=1.5, mma=' mma'))        # one reading over the budget: the fits start again
    assert player._tier_fits == 0 and player.tier_steps == () and not player._tier_up_open()
    again(player)                       # the next file: the error is remembered, the file not asked for again
    step_up(player)
    assert asked == ['max'] and not player.tier_up and player.doubler_model == 'clean'
    assert sum("undone (Double Max's shader could not be written)" in n for n in player.notes) == 2, player.notes


@needs_double
@needs_max
def test_the_step_up_is_undecided_until_readings_or_the_cache_decide_it(player, monkeypatch):
    """What the first-launch measurement waits for (_tier_up_open): from the chain's first frame until its
    readings took no step up, or the chain with Double Max has its own reading."""
    play_vulkan(player, fps=60.0)                    # 16.7 ms: Double Max's estimate leaves no room
    assert player._tier_up_open()
    read(player, passes(**MOVIE))
    assert not player.tier_up and not player._tier_up_open()        # a reading without room for it: not tried
    player._event({'event': 'start-file'})
    play_vulkan(player)                              # 41.7 ms: room
    assert player._tier_up_open()
    read(player, passes(**MOVIE))
    assert not player.tier_up and player._tier_up_open()            # one reading with room decides nothing
    player._event({'event': 'start-file'})
    play_vulkan(player)                              # 41.7 ms: room
    assert player._tier_up_open()
    step_up(player)
    assert player.doubler_up and player._tier_up_open()             # taken, not read yet
    read(player, passes(**MAX))
    assert player.doubler_up and not player._tier_up_open()         # read: decided
    player._event({'event': 'start-file'})
    monkeypatch.setattr(qt, 'power_source', lambda: 'battery')
    play_vulkan(player)
    assert not player._tier_up_open()                # on the battery it is not taken: nothing to wait for


@needs_double
@needs_max
def test_the_step_up_is_not_undecided_where_nothing_could_try_it(player):
    play_vulkan(player)
    assert player._tier_up_open()
    player._doubler_pending = lambda model: model == 'max'
    assert not player._tier_up_open()                # nor for Double Max's programs
    del player._doubler_pending
    assert player._tier_up_open()
    player.set_picture({'rescale': False})
    assert player.doubler_model is None and player._tier_up_off() == ''
    assert not player._tier_up_open()                # nothing doubles: nothing to try


def again(window, fps=24.0):
    """The next file of the same kind on Vulkan matrix cores: the cache decides at its first pass."""
    window._event({'event': 'start-file'})
    play(window, fps=fps)
    window.gpu_context = 'winvk'
    window.apply_picture()


@needs_double
@needs_max
def test_an_entry_of_the_step_up_older_than_a_week_decides_nothing(player):
    """Within a week the entry of the chain with Double Max takes the step up at the file's first pass; older, it
    decides nothing and the chain's readings try the step up again."""
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    up = player._tier_up_key
    again(player)
    assert player.tier_up and player._tier_up_cached and player.doubler_model == 'max'      # the control
    age(up, qt.STEPPED_S + 60)
    said = len(player.notes)
    again(player)
    assert not player.tier_up and player.doubler_model == 'clean'
    assert not any('Double Max' in n for n in player.notes[said:]), player.notes[said:]
    step_up(player)
    assert player.tier_up and not player._tier_up_cached and player.doubler_model == 'max'


@needs_double
@needs_max
def test_frames_that_drop_are_no_room_for_the_step_up(player):
    play_vulkan(player)
    assert player._tier_up_off() == ''
    player.tier_drops = True
    assert player._tier_up_off() == 'the frame has no room'


@needs_double
@needs_max
def test_the_cache_takes_no_step_up_where_it_may_not_be_taken(player, monkeypatch):
    """The same chain with its entry, and a preset that locks Double meanwhile: nothing is taken, and nothing said."""
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    up = player._tier_up_key
    _locked(player, monkeypatch)
    said = len(player.notes)
    again(player)
    assert player._tier_up_key == up and qt.cache().get(up) is not None
    assert not player.tier_up and player.doubler_model == 'clean'
    assert not any('Double Max' in n for n in player.notes[said:]), player.notes[said:]


@needs_double
@needs_max
def test_the_cache_takes_the_step_up_once_double_maxs_programs_are_prepared(player):
    """The entry has room and Double Max's programs are not prepared for this GPU yet: Double Movie doubles, nothing
    is said, and the entry is asked again at each reading until they are."""
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    pending = [True]
    player._doubler_pending = lambda model: model == 'max' and pending[0]
    said = len(player.notes)
    again(player)
    assert not player.tier_up and player.doubler_model == 'clean' and 'double' in player.active_shaders
    read(player, passes(**MOVIE))
    assert not player.tier_up and not any('Double Max' in n for n in player.notes[said:]), player.notes[said:]
    pending[0] = False
    read(player, passes(**MOVIE))
    assert player.tier_up and player._tier_up_cached and player.doubler_model == 'max'
    assert any('Double Max in place of Double Movie (measured before on this GPU' in n for n in player.notes[said:])


@needs_double
@needs_max
def test_a_step_up_whose_programs_are_no_longer_prepared_ends_until_they_are(player):
    """Double Max's programs stop being ready while the step up is in effect (the warm-up holds the plugins): the
    step up ends, said, Double Movie doubles and Upscale does not stand in; it is taken again from its entry once
    they are prepared, in the same file."""
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    pending = [True]
    player._doubler_pending = lambda model: model == 'max' and pending[0]
    player.apply_picture()
    assert not player.tier_up and not player.doubler_up and player.doubler_model == 'clean'
    assert 'double' in player.active_shaders and player.picture_values()['rescale'] == 'On · Double'
    assert sum("undone (Double Max's programs are not prepared for this GPU yet)" in n for n in player.notes) == 1
    read(player, passes(**MOVIE))
    assert not player.tier_up
    assert sum("undone (Double Max's programs are not prepared for this GPU yet)" in n for n in player.notes) == 1
    pending[0] = False
    read(player, passes(**MOVIE))
    assert player.tier_up and player.doubler_model == 'max'


@needs_double
@needs_max
def test_the_step_up_asks_for_double_maxs_programs_behind_the_picture(player, monkeypatch):
    """While Double Max's programs are not prepared the step up is not taken, and the background warm-up is asked
    for them behind what the picture waits for."""
    play_vulkan(player)
    asked = []

    class Warmup:
        def request(self, **kwargs):
            asked.append(kwargs)

        def stop(self):         # the window closes while the stand-in is still set
            pass
    monkeypatch.setattr(player, '_doubler_pending', lambda model: model == 'max')
    monkeypatch.setattr(player, '_doubler_job', lambda model: 'job-' + model)
    monkeypatch.setattr(player, 'rca_warmup', Warmup())
    assert player._tier_up_waits()
    assert asked == [{'prewarm': ('job-max',), 'behind': True}]
    monkeypatch.setattr(player, '_doubler_pending', lambda model: False)
    assert not player._tier_up_waits() and len(asked) == 1


@needs_double
@needs_max
def test_the_step_up_is_not_tried_at_another_speed(player):
    """Readings at another speed are not cached, so a step up tried there could not be decided: it waits for 1×."""
    play_vulkan(player)
    player.speed.setValue(1.25)                      # 33.3 ms a frame: the estimate, 15.1 ms, would have room
    player._tier_rate_changed()
    for _ in range(3):
        read(player, passes(**MOVIE))
    assert not player.tier_up and not any('Double Max' in n for n in player.notes)
    player.speed.setValue(1.0)
    player._tier_rate_changed()
    step_up(player)
    assert player.tier_up and player.doubler_model == 'max'


@needs_double
@needs_max
def test_readings_that_end_the_step_up_at_another_speed_end_it_for_the_file(player):
    """At 1.25× (33.3 ms) the entry read at 1× still has room, so the step up stays; its readings there leave none:
    it ends, nothing is stored at that speed (the entry stays the reading at 1×), and neither that entry nor the
    chain's readings take it again in this file."""
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    up = player._tier_up_key
    player.speed.setValue(1.25)
    player._tier_rate_changed()
    assert player.tier_up and player.doubler_up
    slow = passes(dbl=30.0, rest=1.5, mma=' mma')        # 31.5 of 33.3 ms: it fits, without room
    read(player, slow)
    read(player, slow)
    assert not player.tier_up and player.doubler_model == 'clean' and player.tier_steps == ()
    assert qt.cache().get(up).frame == pytest.approx(13.5)
    said = len(player.notes)
    for _ in range(3):
        read(player, passes(**MOVIE))
    assert not player.tier_up and not any('Double Max' in n for n in player.notes[said:]), player.notes[said:]


@needs_double
@needs_max
def test_a_double_max_shader_the_worker_cannot_write_is_asked_for_once(player, monkeypatch, tmp_path):
    play_vulkan(player)
    written = []
    monkeypatch.setattr(type(player), 'SHADER_WORKER', True)
    monkeypatch.setattr(player, '_write_shader_later', lambda key, make: written.append(key))
    monkeypatch.setattr(doubler, 'shader_path', _missing_max(doubler.shader_path, tmp_path))
    step_up(player)
    assert player._max_up_wait and len(written) == 1
    player._shader_ready(written[0], None, 'disk full')
    assert not player.tier_up and not player._max_up_wait and player.doubler_model == 'clean'
    for _ in range(3):
        read(player, passes(**MOVIE))
    assert len(written) == 1 and not player.tier_up
    assert sum("undone (Double Max's shader could not be written)" in n for n in player.notes) == 1, player.notes
    assert player.doubler_mma and not player.doubler_mma_failed


# ---- the step up: what its readings may touch, and where it is not taken

def resize(window, w, h):
    """mpv's osd-dimensions alone say the window's new size (no picture is set by the player)."""
    window.osd_dimensions = {'w': w, 'h': h, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
    window._scaling_changed()


def up_entry(key):
    return qt.cache().get(key, within=qt.STEPPED_S) if key is not None else None


def faster_partial(window, monkeypatch, fps=60.0, hz=50.0):
    """Motion's Partial with its form for frames faster than the refreshes (60 fps on 50 Hz), the step up
    allowed (not Smooth); Motion's shader kept out of the chain, as motion_on does."""
    from luxacris import motion
    from luxacris.player_motion import MotionPlan
    without_stream(window)
    monkeypatch.setattr('luxacris.player_picture.with_motion', lambda props, moving: props)

    def setting(bypass=False):
        forms = set(window._motion_forms.values())
        window.motion_key = (1920, 1080, 'sdr')
        window.motion_runs = MotionPlan('partial', None, faster=motion.LIGHTER if motion.LIGHTER in forms
                                        else motion.FULL)
        return ('motion.glsl', 'On')
    monkeypatch.setattr(window, '_motion_setting', setting)
    monkeypatch.setattr(window, '_motion_level', lambda: 'partial')
    play(window, fps=fps)
    window.display_fps = hz
    window.gpu_context = 'winvk'
    window.apply_picture()
    assert window.motion_running and window.motion_faster_key() is not None
    assert window.doubler_model == 'clean', window.doubler_off


@needs_double
@needs_max
def test_double_maxs_readings_never_reach_motions_rule_for_faster_frames(player, monkeypatch):
    """The chain with Double Max is judged by the step up's own rule alone: readings over Motion's line for
    frames faster than the refreshes end the step up, Motion's form stays as it was, and the chain's entry stays
    Double Movie's reading."""
    faster_partial(player, monkeypatch)
    key, forms = player._tier_key, dict(player._motion_forms)
    step_up(player)                         # Double Movie 4.5 ms: Double Max estimated 15.1 ms, room in 20 ms
    assert player.tier_up and player.doubler_up and player.doubler_model == 'max', player.notes[-3:]
    assert qt.cache().get(key).frame == pytest.approx(4.5)
    slow = passes(dbl=17.0, rest=1.5, mma=' mma')         # 18.5 of 20 ms: no room, and over Motion's line
    read(player, slow)
    read(player, slow)
    assert not player.tier_up and player.doubler_model == 'clean'
    assert qt.cache().get(key).frame == pytest.approx(4.5)
    assert player._motion_forms == forms and player._motion_over == []
    assert not any('Motion: the whole frame took' in n for n in player.notes), player.notes[-4:]


@needs_double
@needs_max
@pytest.mark.parametrize('reason', ['smooth', 'lock'])
def test_a_reason_that_passes_within_the_file_lets_the_cache_take_the_step_up(player, monkeypatch, reason):
    """A file starts while the step up may not be taken (Smooth chosen, a preset that locks Double); the reason
    passes with the same chain and rates: the entry with room takes the step up at the next reading, and that
    reading, Double Movie's, is not the chain with Double Max's."""
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    up = player._tier_up_key
    held = {'on': True}
    if reason == 'smooth':
        level = player._motion_level
        monkeypatch.setattr(player, '_motion_level', lambda: 'smooth' if held['on'] else level())
    else:
        locks = player.presets.locks
        monkeypatch.setattr(player.presets, 'locks', lambda: frozenset({'double'}) if held['on'] else locks())
    again(player)
    assert player._tier_up_key == up and not player.tier_up and player._tier_up_off()
    read(player, passes(**MOVIE))
    assert not player.tier_up and (player.tier_cost is not None or reason == 'smooth')
    held['on'] = False
    assert player._tier_up_off() == ''
    player.apply_picture()                  # the viewer's change sets the picture again
    assert player.tier_up and player._tier_up_cached and player.doubler_model == 'max'
    assert player.tier_cost is None and player._tier_misses == 0


@needs_double
@needs_max
def test_a_step_up_that_a_reason_ended_needs_a_new_run_of_readings(player, monkeypatch):
    """Taken from the estimate and ended by a preset's lock before Double Max was read: once the lock is gone,
    one reading that fits takes nothing; the second does."""
    play_vulkan(player)
    step_up(player)
    assert player.tier_up and up_entry(player._tier_up_key) is None
    locks, held = player.presets.locks, {'on': True}
    monkeypatch.setattr(player.presets, 'locks', lambda: frozenset({'double'}) if held['on'] else locks())
    read(player, passes(**MAX))
    assert not player.tier_up and player.doubler_model == 'clean' and player._tier_fits == 0
    assert up_entry(player._tier_up_key) is None
    held['on'] = False
    read(player, passes(**MOVIE))
    assert not player.tier_up
    read(player, passes(**MOVIE))
    assert player.tier_up and player.doubler_model == 'max'


@needs_double
@needs_max
def test_a_resize_keeps_the_step_up_and_its_own_readings_decide_there(player):
    """Another shown size is another chain: the step up stays (Double Max's time goes by the source, and the
    doubler does not change at every resize), and two readings there that leave no room end it."""
    play_vulkan(player)
    step_up(player)
    old = player._tier_up_key
    resize(player, 3520, 1980)
    new = player._tier_up_key
    assert new != old and up_entry(new) is None
    assert player.tier_up and player.doubler_model == 'max'
    slow = passes(dbl=34.0, rest=1.5, mma=' mma')        # 35.5 of 41.7 ms: no room
    read(player, slow)
    assert player.tier_up
    read(player, slow)
    assert not player.tier_up and player.doubler_model == 'clean' and new in player._tier_up_tried


@needs_double
@needs_max
def test_a_reading_in_which_double_did_not_run_is_none_of_double_maxs(player):
    """Shown 1:1 nothing doubles: the frame is not written under the key of the chain with Double Max, and is
    not counted for or against the step up."""
    play_vulkan(player)
    step_up(player)
    resize(player, 1920, 1080)
    assert not player._doubles_now()
    up = player._tier_up_key
    player._tier_up_misses = 1
    read(player, passes(rest=1.5))
    assert up_entry(up) is None and player._tier_up_misses == 1
    read(player, passes(rest=50.0))                      # nor a slow one: no Double pass, no verdict on Double Max
    assert up_entry(up) is None and up not in player._tier_up_tried


@needs_double
@needs_max
def test_a_resize_back_to_the_chain_this_files_readings_ended_ends_the_step_up(player):
    """At another speed the readings end the step up on the 4K chain; a smaller size, whose entry has room,
    takes it from the cache; back at the 4K chain it ends again at once, said."""
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    big = player._tier_up_key
    resize(player, 3520, 1980)
    read(player, passes(**MAX))
    small = player._tier_up_key
    assert small != big and up_entry(small) is not None
    resize(player, 3840, 2160)
    player.speed.setValue(1.25)                          # 33.3 ms: the entries (13.5 ms) still have room
    player._tier_rate_changed()
    slow = passes(dbl=30.0, rest=1.5, mma=' mma')        # 31.5 of 33.3 ms: no room
    read(player, slow)
    read(player, slow)
    assert not player.tier_up and big in player._tier_up_tried
    resize(player, 3520, 1980)
    assert player.tier_up and player._tier_up_key == small
    resize(player, 3840, 2160)
    assert player._tier_up_key == big and not player.tier_up and player.doubler_model == 'clean'
    assert "undone (this file's readings left no room on this chain)" in player.notes[-1], player.notes[-2:]


FIT_MOTION = with_pictures(passes(dbl=1.0, ry=0.25, rc=0.25, rest=1.0, mma=' mma'), 2.2, 4.1, 0.2)
SLOW_MOTION = with_pictures(passes(dbl=12.0, ry=0.25, rc=0.25, rest=3.0, mma=' mma'), 2.2, 4.1, 0.2)


@needs_double
@needs_max
def test_the_step_up_is_not_taken_while_fit_holds_motions_pictures_a_second_down(player, monkeypatch):
    """Fit lowered Partial's pictures a second for this file: readings that then fit are no room for Double
    Max (the step up never takes the room a step down freed)."""
    stepped_motion(player, monkeypatch, 'partial')       # 23.976 fps on 120 Hz, Partial at 120 fps
    player.gpu_context = 'winvk'
    player.apply_picture()
    assert player.doubler_model == 'clean' and player._tier_up_off() == ''
    read(player, SLOW_MOTION)
    read(player, SLOW_MOTION)
    assert player.motion_fit is not None and player.tier_steps == ()
    assert player._tier_up_off() == 'the frame has no room'
    for _ in range(3):
        read(player, FIT_MOTION)
    assert not player.tier_up and not any('Double Max' in n for n in player.notes), player.notes[-3:]


@needs_double
@needs_max
def test_the_step_up_is_not_taken_beside_a_lesser_form_for_frames_faster_than_the_refreshes(player, monkeypatch):
    """Where this GPU's readings stepped Motion's form for faster frames down (the lighter one at a size that
    starts with the full one, or none), the frame has no room for Double Max."""
    from luxacris import motion, player_motion
    faster_partial(player, monkeypatch)
    assert player._tier_up_off() == ''
    key = player.motion_faster_key()
    assert key[0] * key[1] <= player_motion.FULL_UP_TO
    player._motion_forms[key] = motion.LIGHTER
    assert player._tier_up_off() == 'the frame has no room'
    step_up(player)
    assert not player.tier_up
    del player._motion_forms[key]
    assert player._tier_up_off() == ''


class _Power:
    """quality_tiers' ctypes with GetSystemPowerStatus answering `ac` (ACLineStatus), or failing (None)."""
    def __init__(self, ac):
        import ctypes
        import types
        self._real = ctypes

        def status(ref):
            if ac is None:
                return 0
            ref._obj.ac, ref._obj.saver = ac, 0
            return 1
        self.windll = types.SimpleNamespace(kernel32=types.SimpleNamespace(GetSystemPowerStatus=status))

    def __getattr__(self, name):
        return getattr(self._real, name)


@pytest.mark.parametrize('ac, mains, source', [(1, True, ''), (0, False, 'battery'), (255, False, ''), (None, False, '')])
def test_mains_power_is_only_what_windows_says_it_is(monkeypatch, ac, mains, source):
    """The cache's key takes "Windows cannot say" as mains power; what must not run on a battery does not."""
    if sys.platform != 'win32':
        pytest.skip('Windows only')
    monkeypatch.setattr(qt, 'ctypes', _Power(ac))
    assert qt.system_mains() is mains and qt.system_power() == source


@needs_double
@needs_max
def test_the_step_up_is_not_taken_where_windows_cannot_say_the_pc_is_on_mains_power(player, monkeypatch):
    monkeypatch.setattr(qt, 'mains_power', lambda: False)
    play_vulkan(player)
    assert player._tier_up_off() == 'Windows does not say the PC is on mains power'
    assert not player._tier_up_open()
    step_up(player)
    assert not player.tier_up and player.doubler_model == 'clean'
    monkeypatch.setattr(qt, 'mains_power', lambda: True)
    step_up(player)
    assert player.tier_up


@needs_double
@needs_max
def test_the_battery_ends_the_step_up_while_no_chain_is_keyed(player, monkeypatch):
    """Minimised, the chain has no key and a power change looks nothing up: the step up ends all the same."""
    play_vulkan(player)
    step_up(player)
    assert player.tier_up and player.doubler_model == 'max' and player._tier_power == ''
    resize(player, 0, 0)
    assert player._tier_parts is None and player.tier_up
    monkeypatch.setattr(qt, 'power_source', lambda: 'battery')
    player.power_message()
    assert not player.tier_up and player.doubler_model == 'clean'
    assert sum('undone (on the battery)' in n for n in player.notes) == 1, player.notes[-3:]
    player.power_message()                               # a repeated message does nothing
    assert sum('undone' in n for n in player.notes) == 1


@needs_double
@needs_max
def test_an_entry_read_without_motions_pictures_decides_once_this_files_are_read(player, monkeypatch):
    """Under Motion the budget needs the refreshes' pictures: an entry of the chain with Double Max that has
    none is asked again at each reading, and takes the step up once this file's pictures are read."""
    stepped_motion(player, monkeypatch, 'partial', hz=60.0)
    player.gpu_context = 'winvk'
    player.apply_picture()
    up = player._tier_up_key
    qt.cache().put(up, qt.Costs(8.0, double=6.5), 'test', qt.UP_STEPS, play=player._tier_play)
    assert up_entry(up).between == 0
    player._event({'event': 'start-file'})
    play(player, fps=23.976)
    player.gpu_context = 'winvk'
    player.apply_picture()
    assert player._tier_up_key == up and not player.tier_up and player._tier_up_judged is None
    read(player, FIT_MOTION)
    assert qt.room(8.0, player.frame_budget())
    assert player.tier_up and player._tier_up_cached and player.doubler_model == 'max', player.notes[-3:]


@needs_double
@needs_max
def test_the_cache_judges_the_step_up_by_motions_budget_from_the_entrys_pictures(player, monkeypatch):
    """Before this file's pictures are read, an entry that has them is judged by the budget they give (not by a
    refresh, the budget without them)."""
    stepped_motion(player, monkeypatch, 'partial', hz=60.0)
    player.gpu_context = 'winvk'
    player.apply_picture()
    up = player._tier_up_key
    bare, mine = player.frame_budget(), player.frame_budget((2.2, 4.1))
    low, high = sorted((bare, mine))
    assert low < high
    frame = next(f / 10 for f in range(1, 2000) if qt.room(f / 10, high) and not qt.room(f / 10, low))
    qt.cache().put(up, qt.Costs(frame, double=frame / 2, between=2.2, arrival=4.1), 'test', qt.UP_STEPS,
                   play=player._tier_play)
    player._event({'event': 'start-file'})
    play(player, fps=23.976)
    player.gpu_context = 'winvk'
    player.apply_picture()
    assert player._tier_up_key == up and player._tier_between is None
    assert player.tier_up is qt.room(frame, mine) and player.tier_up is not qt.room(frame, bare)


@needs_double
@needs_max
def test_the_cache_judges_the_step_up_by_the_budget_of_a_frame_rendered_ahead(player, monkeypatch):
    """Rendered ahead under display sync, the budget goes by the new frame's passes: before this file's are
    read, by the entry's."""
    play_vulkan(player)
    player.display_fps, player._sent_video_sync = 120.0, 'display-resample'
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    reply = {'fresh': [{'desc': 'DBL L0', 'avg': 21e6 / 8}] * 8,
             'redraw': [{'desc': 'output', 'avg': 2.1e6}]}
    player._redraw_read({'redraw': []})
    player._redraw_read(reply)
    cost = player._tier_costs(reply, newest=40)
    assert cost.frame == pytest.approx(23.1)
    qt.cache().put(player._tier_up_key, cost, 'test', qt.UP_STEPS, play=player._tier_play)
    player._tier_ahead = True
    assert not player._tier_passes and player._tier_between is None
    budget = player.frame_budget((cost.between, cost.arrival), cost.passes)
    assert qt.room(21, budget) and not qt.room(cost.frame, budget)
    player._tier_up_judged = None
    assert player._tier_up_judge(player.frame_budget(), player._tier_rate_key())
    assert player.tier_up and player._tier_up_cached


@needs_double
@needs_max
def test_a_step_up_in_effect_with_room_is_not_taken_again_by_the_cache(player):
    """Another speed asks the cache again: the entry still has room, so nothing changes and nothing is said."""
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    said = len(player.notes)
    player.speed.setValue(1.25)
    player._tier_rate_changed()
    assert player.tier_up and not player._tier_up_cached and player.notes[said:] == [], player.notes[said:]


@needs_double
@needs_max
def test_double_max_is_not_taken_after_its_warm_up_found_its_shader_not_to_compile(player):
    play_vulkan(player)
    warm = player.rca_warmup = _Warmup()
    movie, top = player._doubler_job('clean'), player._doubler_job('max')
    assert movie != top and top[0].mma
    warm.warm.add(movie)
    warm.warm.update(job for job in [player._rca_job()] if job)
    player.apply_picture()
    assert player.doubler_model == 'clean', player.doubler_off
    step_up(player)                                      # Double Max's programs not prepared: asked for behind
    assert not player.tier_up and player._doubler_pending('max')
    warm.warm.add(top)
    player._rca_warmed(top, False, shader_warmup.SHADER)
    assert player._tier_up_off() == "Double Max's shader does not compile on this GPU"
    step_up(player)
    assert not player.tier_up and player.doubler_model == 'clean'
    assert player.doubler_mma and not player.doubler_mma_failed
    player._rca_warmed(top, False, shader_warmup.NO_OUTPUT)          # a warm-up that could not run says nothing
    assert player._tier_up_off() == ''


@needs_double
@needs_max
def test_a_warm_up_failure_of_double_max_while_the_step_up_runs_is_double_maxs_alone(player):
    """Its programs fail to compile in the background while the step up is in effect: the step up ends, said,
    and Double Movie keeps its matrix cores."""
    play_vulkan(player)
    step_up(player)
    assert player.doubler_up
    top = player._doubler_job('max')
    player._rca_warmed(top, False, shader_warmup.SHADER)
    assert not player.tier_up and player.doubler_model == 'clean'
    assert player.doubler_mma and not player.doubler_mma_failed
    assert "undone (Double Max's shader does not compile on this GPU)" in player.notes[-1], player.notes[-2:]


@needs_double
@needs_max
def test_double_max_failing_in_mpv_ends_the_step_up_and_costs_double_movie_nothing(player):
    """A shader failure while the step up runs Double Max: the step up ends and is not taken again in this
    window; Double Movie, on matrix cores before, stays on them, in this file and the next."""
    play_vulkan(player)
    step_up(player)
    assert player.doubler_model == 'max' and player.doubler_mma
    player._fail_kind('double')
    assert not player.tier_up and player.doubler_model == 'clean'
    assert player.doubler_mma and not player.doubler_mma_failed and not player.doubler_failed
    assert player._tier_up_off() == 'Double Max failed on this GPU'
    step_up(player)
    assert not player.tier_up
    again(player)
    assert player.doubler_mma and not player.tier_up and player.doubler_model == 'clean'
    player._fail_kind('double')                          # Double Movie's own failure is its own, as before
    assert player.doubler_mma_failed or player.doubler_failed


@needs_double
@needs_max
def test_double_max_the_preparation_found_not_to_compile_is_not_taken(player):
    from luxacris import gpu_prepare
    play_vulkan(player)
    player._prepared_name = lambda cls: f'stem-{cls!r}'      # each compile class its own job name (the warm-up's)
    assert player._tier_up_off() == ''
    job = player._doubler_job('max')
    player._prepared_failed = {gpu_prepare.signature('double', job[0], job[1], player._prepared_name(job[0])): 'x'}
    assert player._tier_up_off() == "Double Max's shader does not compile on this GPU"
    step_up(player)
    assert not player.tier_up and player.doubler_mma and not player.doubler_mma_failed
    movie = player._doubler_job('clean')
    player._prepared_failed = {gpu_prepare.signature('double', movie[0], movie[1], player._prepared_name(movie[0])): 'x'}
    assert player._tier_up_off() == ''                       # Double Movie's verdict is not Double Max's


@needs_double
@needs_max
def test_readings_that_fit_on_another_chain_or_rate_do_not_count_for_the_step_up(player):
    """The two readings in a row are of one chain at one rate: a resize or another speed between them starts
    the run again."""
    play_vulkan(player)
    read(player, passes(**MOVIE))
    assert player._tier_fits == 1
    resize(player, 3520, 1980)
    assert player._tier_fits == 0
    read(player, passes(**MOVIE))
    assert not player.tier_up
    player.speed.setValue(1.25)
    player._tier_rate_changed()
    player.speed.setValue(1.0)
    player._tier_rate_changed()
    assert player._tier_fits == 0
    read(player, passes(**MOVIE))
    assert not player.tier_up
    read(player, passes(**MOVIE))
    assert player.tier_up


@needs_double
@needs_max
def test_the_fit_line_says_the_step_up_while_something_is_being_prepared(player, monkeypatch):
    """What Fit waits for (another plugin's programs) does not hide a step up in effect."""
    play_vulkan(player)
    with monkeypatch.context() as held:
        held.setattr(player, '_tier_waiting', lambda: 'waits for Restore')
        assert player.gpu_fit_line() == 'waits for Restore'                  # the control: nothing stepped
    step_up(player)
    read(player, passes(**MAX))
    line = player.gpu_fit_line()
    assert qt.UP_NAME in line or 'step up' in line, line
    monkeypatch.setattr(player, '_tier_waiting', lambda: 'waits for Restore')
    assert player.gpu_fit_line() == line


@needs_double
@needs_max
def test_readings_around_the_budget_keep_no_step_up_open(player):
    """A chain near its budget (fits, over, fits, over) never has two readings in a row that fit: the first
    reading whose estimate leaves Double Max no room says the step up is not tried, so the first-launch clip
    does not wait for it."""
    play_vulkan(player)                                 # 41.7 ms a frame
    assert player._tier_up_open()
    fit = passes(dbl=3.0, rest=37.0, mma=' mma')        # 40 ms: fits; Double Max estimated 50.6 ms
    over = passes(dbl=3.0, rest=40.0, mma=' mma')       # 43 ms: over
    read(player, fit)
    assert not player._tier_up_open()
    for _ in range(3):
        read(player, over)
        read(player, fit)
        assert not player._tier_up_open() and not player.tier_up and player.tier_steps == ()
    resize(player, 3520, 1980)                           # another chain is open again
    assert player._tier_up_open()


@needs_double
@needs_max
def test_an_entry_of_the_step_up_older_than_a_week_leaves_it_open(player):
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    up = player._tier_up_key
    again(player)
    assert not player._tier_up_open()
    age(up, qt.STEPPED_S + 60)
    again(player)
    assert not player.tier_up and player._tier_up_open()


@needs_double
@needs_max
def test_no_estimate_of_double_max_from_double_movies_plain_passes(player, monkeypatch):
    """Where the check found Double's matrix passes slower, Double Movie runs its plain passes and Double Max
    would still run on matrix cores: MAX_SHARE is of the two models' matrix passes, so nothing is estimated and
    the step up is not tried."""
    from luxacris import matrix_cores
    monkeypatch.setattr(matrix_cores, 'decide',
                        lambda context, plugin='': (matrix_cores.vulkan_context(context) and plugin != 'double', ''))
    play_vulkan(player)
    assert not player.doubler_mma and player._doubler_mma('max') and player._tier_up_off() == ''
    for _ in range(3):
        read(player, passes(dbl=3.0, rest=1.5))
    assert not player.tier_up and not any('Double Max' in n for n in player.notes)


@needs_double
@needs_max
def test_the_row_and_the_overlay_say_the_step_up_only_while_double_max_runs(player, monkeypatch, tmp_path):
    """While Double Max's shader is written Double Movie doubles: nothing is stepped up yet."""
    play_vulkan(player)
    monkeypatch.setattr(type(player), 'SHADER_WORKER', True)
    monkeypatch.setattr(player, '_write_shader_later', lambda key, make: None)
    monkeypatch.setattr(doubler, 'shader_path', _missing_max(doubler.shader_path, tmp_path))
    step_up(player)
    assert player.tier_up and player._max_up_wait and not player.doubler_up
    assert player.picture_values()['gpuFit'] != 'Auto · 1 step up'
    assert qt.UP_NAME not in player.gpu_fit_line(), player.gpu_fit_line()
    assert not any(line.startswith('Fit to this GPU') for line in player.processing_lines())


@needs_double
@needs_max
def test_the_step_up_at_another_speed_while_motions_form_for_faster_frames_runs(player, monkeypatch):
    """With that form running the readings at another speed are cached (the chain's too), so the step up is
    tried there and its reading kept."""
    faster_partial(player, monkeypatch)
    player.speed.setValue(1.25)
    player._tier_rate_changed()
    assert player.motion_faster_key() is not None
    step_up(player)
    assert player.tier_up and player.doubler_model == 'max', player.notes[-3:]
    read(player, passes(**MAX))                          # 13.5 of 20 ms: room
    assert player.tier_up and up_entry(player._tier_up_key).frame == pytest.approx(13.5)


@needs_double
@needs_max
def test_double_maxs_programs_are_not_asked_for_while_the_warm_up_is_held(player, monkeypatch):
    """While the picture holds the warm-up (_rca_hold) nothing is added behind it; the step up waits all the
    same."""
    play_vulkan(player)
    asked = []

    class Warmup:
        def request(self, **kwargs):
            asked.append(kwargs)

        def stop(self):
            pass
    monkeypatch.setattr(player, '_doubler_pending', lambda model: model == 'max')
    monkeypatch.setattr(player, '_doubler_job', lambda model: 'job-' + model)
    monkeypatch.setattr(player, 'rca_warmup', Warmup())
    monkeypatch.setattr(player, '_rca_hold', object())
    assert player._tier_up_waits() and asked == []
    monkeypatch.setattr(player, '_rca_hold', None)
    assert player._tier_up_waits() and len(asked) == 1


# ---- the step up beside Motion's own rule, below Double's gate, and at Windows' power messages

RESTORE_SLOW = passes(ry=45.0, rc=5.0, rest=1.0, mma=' mma')    # 51 ms, and no pass of Double: nothing doubles
RESTORE_FITS = passes(ry=2.0, rc=1.0, rest=1.0, mma=' mma')     # 4 ms


def partial_on_vulkan(window, monkeypatch, hz=120.0):
    """Partial at 23.976 fps on a 120 Hz display, Double Movie doubling on matrix cores."""
    stepped_motion(window, monkeypatch, 'partial', hz=hz)
    window.gpu_context = 'winvk'
    window.apply_picture()
    assert window.doubler_model == 'clean' and window.motion_running and window._tier_up_off() == ''


SLOW_WHY = 'mpv showed too few refreshes with Motion on this chain'
MAX_MOTION = with_pictures(passes(dbl=4.0, ry=0.25, rc=0.25, rest=1.0, mma=' mma'), 2.2, 4.1, 0.2)


def motion_too_slow(window):
    """Motion's own rule: mpv shows too few refreshes, with late frames, at MOTION_SLOW_POLLS polls in a row."""
    from test_motion import too_slow
    too_slow(window)


def faster_partial_real(window, monkeypatch, source=(1280, 720), shown=(1920, 1080)):
    """Partial at 30 fps on 24 Hz through the player's own Motion plan and setting: a form for frames faster than
    the refreshes runs, and Double Movie doubles."""
    monkeypatch.setattr(window, '_motion_next_frames', lambda: True)
    window.display_fps = 24.0
    window.osd_dimensions = {'w': shown[0], 'h': shown[1], 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
    window.set_picture({'motion': 'Partial'})
    play(window, fps=30.0, params={**HD, 'w': source[0], 'h': source[1], 'dw': source[0], 'dh': source[1]},
         shown=shown)
    window.gpu_context = 'winvk'
    window.apply_picture()
    assert window.motion_running and window.motion_runs.faster
    assert window._doubles_now() and window.doubler_model == 'clean' and window.doubler_mma


@needs_double
@needs_max
def test_the_step_up_is_not_taken_where_motion_stepped_itself_down(player, monkeypatch):
    """Motion's own step down (mpv showed too few refreshes: Partial at fewer pictures a second) freed the room
    the readings then find: the step up does not take it."""
    partial_on_vulkan(player, monkeypatch)
    motion_too_slow(player)
    assert player.motion_slow is not None and player.motion_fit is None and player.tier_steps == ()
    assert player._tier_up_off() == 'the frame has no room'
    for _ in range(3):
        player._cost_samples = 5
        read(player, FIT_MOTION)
    assert not player.tier_up and not any('Double Max' in n for n in player.notes), player.notes[-3:]


@needs_double
@needs_max
def test_too_few_refreshes_end_the_step_up_and_motion_keeps_its_pictures(player, monkeypatch):
    """With the step up in effect, mpv's too few refreshes end it in Motion's place: Motion keeps its pictures a
    second, the step up is not taken on that chain at that display rate again, and Motion's rule counts on
    without it."""
    partial_on_vulkan(player, monkeypatch)
    for _ in range(2):
        player._cost_samples = 5
        read(player, FIT_MOTION)
    assert player.tier_up and player.doubler_up
    key, rate = player._tier_up_key, player.motion_runs.step.rate
    motion_too_slow(player)
    assert not player.tier_up and player.doubler_model == 'clean'
    assert player.motion_slow is None and player.motion_running and player.motion_runs.step.rate == rate
    undone = [n for n in player.notes if 'Double Max in place of Double Movie undone' in n]
    assert undone[-1].endswith(f'refreshes a second with Motion for {player.MOTION_SLOW_POLLS} s)'), undone
    assert 'undone (mpv showed ' in undone[-1] and player._motion_late == []
    case = player._tier_up_case()
    assert case == (key, round(player.display_fps), 24) and key not in player._tier_up_tried
    assert qt.cache().late_fps(qt.late_key(*case[:2]), within=qt.STEPPED_S) == 24
    assert player._tier_up_late == {}                   # the cache keeps it: the window need not
    assert player._tier_up_off() == SLOW_WHY
    for _ in range(3):
        player._cost_samples = 5
        read(player, FIT_MOTION)
    assert not player.tier_up
    motion_too_slow(player)                             # without Double Max the rule is Motion's own again
    assert player.motion_slow is not None


@needs_double
@needs_max
def test_too_few_refreshes_end_the_step_up_before_motions_form_for_faster_frames(player, monkeypatch):
    faster_partial(player, monkeypatch)
    forms = dict(player._motion_forms)
    step_up(player)
    assert player.tier_up and player.doubler_up and player.doubler_model == 'max'
    motion_too_slow(player)
    assert dict(player._motion_forms) == forms and not player._motion_form_reduced()
    assert not player.tier_up and player.doubler_model == 'clean'
    assert any('undone (mpv showed ' in n for n in player.notes)


@needs_double
@needs_max
@pytest.mark.parametrize('source, shown', [((960, 540), (1920, 1080)), ((1920, 1080), (3840, 2160))])
def test_the_step_up_is_not_taken_where_motion_skips_frames(player, monkeypatch, source, shown):
    """Motion's forms for frames faster than the refreshes both too slow on this GPU (the row says frames are
    skipped), through Motion's own setting: the frame has no room for Double Max."""
    faster_partial_real(player, monkeypatch, source, shown)
    assert not player.motion_skips
    for _ in range(3):
        if player.motion_running:
            player._motion_faster_down('too slow, for the test')
    assert not player.motion_running and 'frames skipped' in player.motion_status
    assert player.motion_skips and player._motion_form_reduced()
    assert player._tier_up_off() == 'the frame has no room'
    step_up(player)
    assert not player.tier_up and not any('Double Max' in n for n in player.notes), player.notes[-3:]
    player.set_picture({'motion': 'Off'})               # Motion off: no frame is skipped any more
    assert not player.motion_skips and player._tier_up_off() == ''


@needs_double
@needs_max
def test_the_lighter_form_a_large_picture_starts_with_is_no_step_down(player, monkeypatch):
    """Above FULL_UP_TO the lighter form is what Motion starts with: nothing was stepped down, the step up may come."""
    from luxacris import motion, player_motion
    faster_partial_real(player, monkeypatch, shown=(2560, 1440))
    key = player.motion_faster_key()
    assert key[0] * key[1] > player_motion.FULL_UP_TO
    assert player.motion_runs.faster == motion.LIGHTER and player._motion_forms[key] == motion.LIGHTER
    assert not player._motion_form_reduced() and player._tier_up_off() == ''
    step_up(player)
    assert player.doubler_up


@needs_double
@needs_max
def test_fits_cap_on_motion_goes_when_motion_is_turned_off(player, monkeypatch):
    """Motion turned off is another mode: Fit's cap on its pictures a second goes, and the step up may be taken."""
    from luxacris.app import PlayerWindow
    partial_on_vulkan(player, monkeypatch)
    for _ in range(2):
        player._cost_samples = 5
        read(player, SLOW_MOTION)
    assert player.motion_fit is not None and player._tier_up_off() == 'the frame has no room'
    monkeypatch.setattr(player, '_motion_setting', PlayerWindow._motion_setting.__get__(player))
    monkeypatch.setattr(player, '_motion_level', lambda: 'off')
    player.apply_picture()
    assert not player.motion_running and player.motion_fit is None and player._tier_up_off() == ''
    for _ in range(3):
        player._cost_samples = 5
        read(player, passes(dbl=1.0, ry=0.25, rc=0.25, rest=1.0, mma=' mma'))
    assert player.tier_up


@needs_double
@needs_max
def test_compare_keeps_fits_cap_on_motion(player, monkeypatch):
    """Compare shows the picture without Motion, but the mode is the same: the cap stays for the picture after it."""
    from luxacris.app import PlayerWindow
    partial_on_vulkan(player, monkeypatch)
    for _ in range(2):
        player._cost_samples = 5
        read(player, SLOW_MOTION)
    cap = player.motion_fit
    assert cap is not None
    assert PlayerWindow._motion_setting(player, bypass=True) == (None, 'Off') and player.motion_fit == cap
    monkeypatch.setattr(player, 'motion_display_hz', lambda: cap[3] + 26.0)
    # another display rate while comparing: nothing is decided there, the picture after Compare decides
    assert PlayerWindow._motion_setting(player, bypass=True) == (None, 'Off') and player.motion_fit == cap


@needs_double
@needs_max
@pytest.mark.parametrize('path', ['resized', 'another screen', 'rescale off'])
def test_below_doubles_gate_the_readings_are_the_chains_own(player, monkeypatch, path):
    """With the step up in effect and the picture shown 1:1, nothing doubles, whether Double Max stays loaded (the
    window resized) or not (a smaller screen, Rescale off): the readings are the chain's own, kept under its key
    and judged by the rules that step down; nothing of them goes under the step up's key."""
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    assert player.doubler_up and player.doubler_model == 'max'
    if path == 'resized':
        resize(player, 1920, 1080)
    elif path == 'another screen':
        monkeypatch.setattr(player, '_display_pixels', lambda: (1920, 1080))
        resize(player, 1920, 1080)
    else:
        player.set_picture({'rescale': False})
    assert player.tier_up and player.doubler_up == (path == 'resized')
    assert path == 'rescale off' or not player._doubles_now()
    key, up = player._tier_key, player._tier_up_key
    read(player, RESTORE_FITS)
    assert qt.cache().get(key).frame == pytest.approx(4.0) and up_entry(up) is None
    assert player.tier_up and player.tier_steps == ()
    read(player, RESTORE_SLOW)
    read(player, RESTORE_SLOW)
    assert player.tier_steps or player.tier_drops, player.notes[-3:]
    assert up_entry(up) is None


@needs_double
@needs_max
@pytest.mark.parametrize('paused', [True, False])
def test_mains_no_longer_confirmed_ends_the_step_up_at_the_power_message(player, monkeypatch, paused):
    """Windows no longer saying the PC is on mains power is no other power source (the cache's key keeps ''): the
    step up is asked at the message itself, playing or paused."""
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    assert player.doubler_up and player._tier_power == ''
    monkeypatch.setattr(qt, 'mains_power', lambda: False)
    assert qt.power_source() == ''
    player.paused = paused
    player.power_message()
    assert not player.tier_up and player.doubler_model == 'clean' and player._tier_power == ''
    assert player.notes[-1].endswith('undone (Windows does not say the PC is on mains power)'), player.notes[-2:]
    count = len(player.notes)
    player.power_message()                              # Windows repeats the message: nothing more
    assert len(player.notes) == count


@needs_double
@needs_max
def test_the_battery_ends_the_step_up_where_the_frames_budget_is_not_known(player, monkeypatch):
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    player.video_fps = None
    assert player._tier_parts is not None and player.frame_budget() is None and player.doubler_up
    monkeypatch.setattr(qt, 'power_source', lambda: 'battery')
    looked = []
    monkeypatch.setattr(player, '_tier_rescaled', lambda: looked.append(player._tier_power))
    player.power_message()
    assert not player.tier_up and player.doubler_model == 'clean' and player._tier_power == 'battery'
    assert looked == []             # the picture set again keys the chain for the battery: no second lookup
    assert any(n.endswith('undone (on the battery)') for n in player.notes[-3:]), player.notes[-3:]


@needs_double
@needs_max
def test_a_power_message_with_no_file_loaded_sets_no_picture(player, monkeypatch):
    """After the file ended nothing plays: the message keeps the source, and the next file decides anew."""
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    player.loaded = False
    monkeypatch.setattr(qt, 'power_source', lambda: 'battery')
    said, set_again = len(player.notes), []
    monkeypatch.setattr(player, 'apply_picture', lambda *a, **k: set_again.append(a))
    player.power_message()
    assert player._tier_power == 'battery' and set_again == [] and player.notes[said:] == []


@needs_double
@needs_max
def test_a_power_change_that_keeps_the_step_up_looks_the_chain_up_again(player, monkeypatch):
    """A message with nothing against the step up changes nothing of it; another source is another chain."""
    play_vulkan(player)
    step_up(player)
    read(player, passes(**MAX))
    looked = []
    monkeypatch.setattr(player, '_tier_rescaled', lambda: looked.append(player._tier_power))
    player.power_message()
    assert player.doubler_up and looked == []
    monkeypatch.setattr(qt, 'power_source', lambda: 'battery')
    monkeypatch.setattr(player, '_tier_up_off', lambda: '')
    player.power_message()
    assert player.tier_up and looked == ['battery']


@needs_double
@needs_max
def test_the_first_launch_clip_does_not_wait_where_double_movie_runs_its_plain_passes(player, monkeypatch):
    """No estimate is made from Double Movie's plain passes (_tier_up_try): the step up is not open there."""
    from luxacris import matrix_cores
    decide = matrix_cores.decide
    monkeypatch.setattr(matrix_cores, 'decide', lambda api, plugin='':
                        (False, 'Double Movie matrix passes slower') if plugin == 'double' else decide(api, plugin))
    play_vulkan(player)
    assert not player.doubler_mma and player._doubler_mma('max') and player._tier_up_off() == ''
    assert not player._tier_up_open()
    read(player, passes(dbl=3.0, rest=1.5))
    assert qt.cache().get(player._tier_key).frame == pytest.approx(4.5) and up_entry(player._tier_up_key) is None
    assert not player._tier_up_open()


@needs_double
@needs_max
def test_a_failure_while_double_maxs_shader_is_written_is_double_movies(player, monkeypatch, tmp_path):
    """Until Double Max's shader is in the chain, the Double that runs, and fails, is Double Movie."""
    play_vulkan(player)
    with monkeypatch.context() as held:
        held.setattr(type(player), 'SHADER_WORKER', True)
        held.setattr(player, '_write_shader_later', lambda key, make: None)
        held.setattr(doubler, 'shader_path', _missing_max(doubler.shader_path, tmp_path))
        step_up(player)
        assert player.tier_up and player._max_up_wait and not player.doubler_up and player.doubler_mma
        player._fail_kind('double')
        assert not player._max_up_failed and player.doubler_mma_failed == 'its shader failed'


@needs_double
@needs_max
def test_a_reading_of_double_max_forgets_motions_readings_from_before_it(player, monkeypatch):
    """Motion's form steps down on SLOW_READINGS readings in a row: one from before the step up is none of that row
    after it."""
    faster_partial(player, monkeypatch)
    step_up(player)
    assert player.doubler_up
    player._motion_over = [(player.motion_faster_key(), player.tier_cost)]      # read before the step up came
    read(player, passes(**MAX))
    assert player._motion_over == []


@needs_double
@needs_max
def test_below_doubles_gate_motions_form_goes_by_the_chains_readings(player, monkeypatch):
    """With Double Max loaded and nothing doubled, a reading is the chain's own for Motion's rule too: the full
    form for frames faster than the refreshes steps down on readings over its line, as with Double Movie loaded."""
    from luxacris import motion
    faster_partial(player, monkeypatch)
    step_up(player)
    read(player, passes(**MAX))
    assert player.doubler_up
    resize(player, 1920, 1080)
    assert player.doubler_up and not player._doubles_now() and player.motion_runs.faster == motion.FULL
    key = player.motion_faster_key()
    read(player, RESTORE_SLOW)
    read(player, RESTORE_SLOW)
    assert player._motion_forms.get(key) == motion.LIGHTER, player.notes[-3:]


def slow_with_double_max(window, monkeypatch):
    """Partial with the step up taken and read (its entry has room), then mpv's too few refreshes end it."""
    partial_on_vulkan(window, monkeypatch)
    for _ in range(2):
        window._cost_samples = 5
        read(window, FIT_MOTION)
    window._cost_samples = 5
    read(window, MAX_MOTION)
    key = window._tier_up_key
    assert window.doubler_up and qt.cache().get(key, within=qt.STEPPED_S) is not None
    motion_too_slow(window)
    assert not window.tier_up and window._tier_up_key == key
    return key


@needs_double
@needs_max
def test_the_verdict_of_too_few_refreshes_is_kept_a_week_for_the_chain_at_that_display_rate(player, monkeypatch):
    """A new window finds the verdict in the cache: Double Max's entry with room is not taken there, before a
    frame or after readings (one reading of Double Max would renew that entry), nor on more frames a second (a
    faster video or speed costs Double Max more); at another display rate, on fewer frames a second, and after a
    week, it is no verdict."""
    key = slow_with_double_max(player, monkeypatch)
    hz = round(player.display_fps)
    case = player._tier_up_case()
    assert player._tier_up_late == {}                   # a new window has nothing of this one's but the cache
    player._tier_reset()
    player.apply_picture()
    assert player._tier_up_key == key and not player.tier_up and player._tier_up_off() == SLOW_WHY
    for _ in range(3):
        player._cost_samples = 5
        read(player, FIT_MOTION)
    assert not player.tier_up and not player._tier_up_open()
    assert key not in player._tier_up_tried             # the reason is mpv's refreshes, not this file's readings
    player.display_fps = hz + 24.0                      # another display rate: another case
    assert not barred(player)
    player.display_fps = hz - 0.12                      # 119.88 and 120 are one
    assert barred(player)
    player.display_fps = float(hz)
    fps = player.video_fps
    player.video_fps = 20.0                             # fewer frames a second: no verdict
    assert not barred(player)
    player.video_fps = 23.4                             # 23, one fewer
    assert not barred(player)
    player.video_fps = 23.976                           # 23.976 and 24 are one
    assert barred(player)
    player.video_fps = 30.0                             # more: barred too
    assert barred(player)
    player.video_fps = fps
    with monkeypatch.context() as speed:                # at 1.25x the frames a second are 30: barred
        speed.setattr(player.speed, 'value', lambda: 1.25)
        assert player._tier_up_case()[2] == 30 and barred(player)
        speed.setattr(player.speed, 'value', lambda: 0.75)
        assert player._tier_up_case()[2] == 18 and not barred(player)
    assert barred(player)
    age(qt.late_key(*case[:2]), qt.STEPPED_S + 60)
    assert not barred(player) and player._tier_up_off() == ''
    qt.cache().put('another chain', qt.Costs(1.0))      # the old verdict goes as a stepped chain's entry does
    assert qt.late_key(*case[:2]) not in qt.cache().load() and key in qt.cache().load()


@needs_double
@needs_max
def test_the_verdict_holds_in_the_window_where_the_cache_takes_it_but_cannot_write_its_file(player, monkeypatch):
    """A verdict the cache takes in but cannot write to its file (a disk that refuses) is kept by the window too:
    the cache read again from its file (another player's write, the next window's process) has none."""
    partial_on_vulkan(player, monkeypatch)
    for _ in range(2):
        player._cost_samples = 5
        read(player, FIT_MOTION)

    def refuse(*args, **kwargs):
        raise OSError('the disk refuses')
    monkeypatch.setattr(qt.atomic_file, 'write_text', refuse)
    motion_too_slow(player)
    case = player._tier_up_case()
    assert not player.tier_up and list(player._tier_up_late) == [case]
    monkeypatch.setattr(qt, '_CACHES', {})              # the cache read again from its file: no verdict there
    assert qt.cache().late_fps(qt.late_key(*case[:2]), qt.STEPPED_S) is None
    assert barred(player) and player._tier_up_off() == SLOW_WHY


@needs_double
@needs_max
@pytest.mark.parametrize('fps', [None, 0.3], ids=['rate unknown', 'under 1 frame a second'])
def test_no_verdict_is_kept_where_its_frames_a_second_are_none(player, monkeypatch, fps):
    """Frames a second that are no whole number above 0 (quality_tiers.verdict_fps) are no verdict: neither the
    cache nor the window keeps one, and the chain is barred at no rate."""
    partial_on_vulkan(player, monkeypatch)
    for _ in range(2):
        player._cost_samples = 5
        read(player, FIT_MOTION)
    real = player._motion_rates
    monkeypatch.setattr(player, '_motion_rates', lambda: (real()[0], fps, 1.0))
    case = player._tier_up_case()
    assert case[2] == 0
    player._tier_up_slow('test')
    assert player._tier_up_late == {}
    assert qt.cache().late_fps(qt.late_key(*case[:2]), qt.STEPPED_S) is None


@needs_double
@needs_max
def test_the_verdict_of_too_few_refreshes_holds_in_the_window_where_the_cache_cannot_be_written(player, monkeypatch):
    partial_on_vulkan(player, monkeypatch)
    for _ in range(2):
        player._cost_samples = 5
        read(player, FIT_MOTION)
    key = player._tier_up_key
    monkeypatch.setattr(qt.Cache, 'put', lambda *args, **kwargs: False)
    motion_too_slow(player)
    hz = round(player.display_fps)
    case = player._tier_up_case()
    assert not player.tier_up and qt.cache().get(qt.late_key(*case[:2])) is None
    assert list(player._tier_up_late) == [case]
    assert barred(player) and player._tier_up_off() == SLOW_WHY
    player._tier_reset()                                # the window's next file
    player.apply_picture()
    assert player._tier_up_key == key and player._tier_up_off() == SLOW_WHY
    assert key not in player._tier_up_tried             # mpv's refreshes are no reading of this file's
    player.display_fps = hz + 24.0                      # another display rate: another case
    assert not barred(player) and player._tier_up_off() == ''
    player.display_fps = hz - 0.12                      # 119.88 and 120 are one
    assert barred(player)
    player.video_fps = 23.4                             # fewer frames a second: no verdict
    assert not barred(player)
    player.video_fps = 30.0                             # more: barred too
    assert barred(player)
    player.video_fps, player.display_fps = case[2], float(hz)
    now = time.time()
    monkeypatch.setattr(qt.time, 'time', lambda: now + qt.STEPPED_S + 60)
    assert not barred(player)                 # the window keeps it as long as the cache would


@needs_double
@needs_max
@pytest.mark.parametrize('before', [0, 7], ids=['no-polls-before', 'seven-polls-at-a-faster-speed'])
def test_a_speed_change_starts_motions_polls_afresh(player, monkeypatch, before):
    """Polls of too few refreshes at one speed are no reading of another, also where Motion's plan stays: the run
    starts afresh once mpv's window has passed, so one late poll at 1x after seven at 1.25x is no verdict."""
    from test_motion import counting, poll
    player.display_fps = 120.0
    player.osd_dimensions = {'w': 3840, 'h': 2160, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
    player.set_picture({'motion': 'Remove judder'})
    play(player, fps=25.0)
    player.gpu_context = 'winvk'
    player.apply_picture()
    assert player.motion_running and player.motion_runs.step is None
    for _ in range(2):
        player._cost_samples = 5
        read(player, FIT_MOTION)
    assert player.doubler_up
    standard = player._tier_up_case()
    player.speed.setValue(1.25)
    player.apply_picture()                              # the speed control queues both
    player._tier_rate_changed()
    plan = player.motion_runs
    assert player._tier_up_case() == (standard[0], 120, 31) and player.doubler_up
    counting(player)
    for _ in range(before):
        poll(player, 0.75 * player.display_fps)
    assert player.doubler_up and len(player._motion_late) == before
    player.speed.setValue(1.0)
    player.apply_picture()
    player._tier_rate_changed()
    assert player._tier_up_case() == standard and player.motion_runs == plan and player.doubler_up
    assert player._motion_late == [] and player._motion_rate_after > time.monotonic()
    counting(player)
    poll(player, 0.75 * player.display_fps)
    assert player.doubler_up and len(player._motion_late) == 1
    assert qt.cache().late_fps(qt.late_key(*standard[:2]), within=qt.STEPPED_S) is None


def remove_judder_up(window, fps=25.0):
    """Remove judder at `fps` on a 120 Hz display, Vulkan: the step up taken from two readings, and read once
    (the chain with Double Max has room in the cache)."""
    window.display_fps = 120.0
    window.osd_dimensions = {'w': 3840, 'h': 2160, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
    window.set_picture({'motion': 'Remove judder'})
    play(window, fps=fps)
    window.gpu_context = 'winvk'
    window.apply_picture()
    assert window.motion_running and window.motion_runs.step is None
    for _ in range(2):
        window._cost_samples = 5
        read(window, FIT_MOTION)
    assert window.doubler_up
    window._cost_samples = 5
    read(window, MAX_MOTION)
    assert window.doubler_up and qt.cache().get(window._tier_up_key, within=qt.STEPPED_S) is not None


def at_speed(window, value):
    window.speed.setValue(value)
    window.apply_picture()                              # the speed control queues both
    window._tier_rate_changed()


def barred(window):
    """The bar as Fit's lookup judges it with the rates now (it keys the case: _tier_up_keyed)."""
    window._tier_up_keyed = window._tier_up_case()
    return window._tier_up_barred()


@needs_double
@needs_max
def test_a_video_rate_change_starts_motions_polls_afresh(player, monkeypatch):
    """The video's own rate changing (the container's, at a new segment) starts Motion's polls afresh as the
    speed does: seven late polls before it are no reading of the new rate."""
    from test_motion import counting, poll
    remove_judder_up(player)
    plan = player.motion_runs
    counting(player)
    for _ in range(7):
        poll(player, 0.75 * player.display_fps)
    assert player.doubler_up and len(player._motion_late) == 7
    player._event({'event': 'property-change', 'name': 'container-fps', 'data': 26.0})
    player.apply_picture()
    player._tier_rate_changed()
    assert player.video_fps == 26.0 and player.motion_runs == plan and player.doubler_up
    assert player._motion_late == [] and player._motion_rate_after > time.monotonic()


@needs_double
@needs_max
def test_a_speed_change_to_another_chain_is_judged_by_that_chains_verdict(player, monkeypatch):
    """The bar is judged on the chain the picture is built for: a verdict on Remove judder's chain at 25 frames a
    second; at 0.75x (19) the step up is taken again from the cache; at 1.2x (30 frames a second, 4 refreshes
    each on 120 Hz) Motion stops: another chain, with no verdict, and the step up stays; back at 1x, on Remove
    judder's chain, it ends with the verdict's reason."""
    remove_judder_up(player)
    key = player._tier_up_key
    motion_too_slow(player)
    assert not player.tier_up and player._tier_up_barred()
    at_speed(player, 0.75)
    assert player.tier_up and player.doubler_up and player._tier_up_key == key
    notes = len(player.notes)
    at_speed(player, 1.2)
    assert not player.motion_running and player._tier_up_key != key and not player._tier_up_barred()
    assert player.tier_up and player.doubler_up
    for _ in range(2):
        player._cost_samples = 5
        read(player, MAX_MOTION)
    assert player.tier_up and player.doubler_up
    assert not [note for note in player.notes[notes:] if qt.UP_NAME in note]
    at_speed(player, 1.0)
    assert player.motion_running and player._tier_up_key == key
    assert not player.tier_up and not player.doubler_up
    assert player.notes[-1].endswith(f'{qt.UP_NAME} undone ({SLOW_WHY})')


@needs_double
@needs_max
def test_a_chain_keyed_again_before_a_speed_changes_picture_is_keyed_at_the_rates_it_was_built_for(player):
    """A resize or crop, or another power source, keys the chain last sent again (_tier_rescaled), and may run
    between a change of speed and the picture built for it: the chain is keyed at the rates it was built for. A
    verdict on Remove judder's chain at 25 frames a second; at 0.75x (19) Double Max is taken again; the speed set
    to 1.2x and the chain keyed again before its picture: still 19, and Double Max stays; 1.2x's picture (Motion
    off: another chain, no verdict) keeps it too."""
    remove_judder_up(player)
    key = player._tier_up_key
    motion_too_slow(player)
    at_speed(player, 0.75)
    assert player.doubler_up and player._tier_up_keyed == (key, 120, 19)
    notes = len(player.notes)
    player.speed.setValue(1.2)                          # its picture is queued: run below
    player._tier_rescaled()
    assert player._tier_up_keyed == (key, 120, 19) and player.tier_up and player.doubler_up
    player.apply_picture()
    player._tier_rate_changed()
    assert not player.motion_running and player._tier_up_key != key and player.tier_up and player.doubler_up
    assert not [note for note in player.notes[notes:] if qt.UP_NAME in note]


@needs_double
@needs_max
def test_a_chain_keyed_again_before_a_display_rates_picture_is_keyed_at_the_display_rate_it_was_built_for(player):
    """The display's rate as the speed: Remove judder's chain has a verdict at 60 Hz at 19 frames a second and
    none at 120 Hz at 19 (its verdict there is at 25); at 0.75x on 120 Hz Double Max is taken again. The display's
    rate changes to 60 Hz (its picture queued) and the chain is keyed again before that picture: the case is the
    one it was built for, at 120 Hz, and Double Max stays, nothing said; the picture for 60 Hz keys 60 Hz."""
    key = verdict_then_three_quarters(player)
    assert qt.cache().put(qt.late_key(key, 60), qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=19)
    notes = len(player.notes)
    player._event({'event': 'property-change', 'name': 'display-fps', 'data': 60.0})
    assert player.display_fps == 60.0 and player._tier_up_keyed == (key, 120, 19)
    player._tier_rescaled()
    assert player._tier_up_keyed == (key, 120, 19) and player.tier_up and player.doubler_up
    assert not [note for note in player.notes[notes:] if qt.UP_NAME in note]
    player.apply_picture()
    player._tier_rate_changed()
    assert player._tier_up_rates == (60, 19)


@needs_double
@needs_max
def test_a_window_at_no_size_keeps_the_rates_the_chain_last_sent_was_built_for(player, monkeypatch):
    """A window at no size (minimised) keys no chain, and the chain last sent stays, Motion's included (Sharpen
    off: its Auto choice would set the picture again there). A speed change while it is minimised queues its
    picture, and the window back to its size before it keys that chain at the rates it was built for: the verdict
    on Remove judder's chain at 25 frames a second does not judge it at 1.2x's 30, and Double Max stays, nothing
    said; 1.2x's picture (Motion off: another chain, no verdict) keeps it too."""
    monkeypatch.setattr(player, '_display_pixels', lambda: (3840, 2160))
    player.set_picture({'sharpen': False})
    key = verdict_then_three_quarters(player)
    assert player._tier_up_keyed == (key, 120, 19) and player.motion_running
    w, h = player.osd_dimensions['w'], player.osd_dimensions['h']
    resize(player, 0, 0)
    player._tier_rescaled()                             # the minimise's scaling: no size, no chain keyed
    assert player._tier_up_keyed is None and player._tier_up_rates == (120, 19)
    assert player._tier_applied is not None and player.motion_running and player.doubler_up
    notes = len(player.notes)
    player.speed.setValue(1.2)                          # its picture is queued: run below
    resize(player, w, h)
    player._tier_rescaled()                             # the restore's scaling runs first
    assert player._tier_up_keyed == (key, 120, 19) and player.tier_up and player.doubler_up
    player.apply_picture()
    player._tier_rate_changed()
    assert not player.motion_running and player._tier_up_key != key and player.tier_up and player.doubler_up
    assert not [note for note in player.notes[notes:] if qt.UP_NAME in note]


def verdict_then_three_quarters(window):
    """Remove judder's verdict at 25 frames a second, then at 0.75x (19) the step up taken again from the cache;
    Remove judder's up key."""
    remove_judder_up(window)
    key = window._tier_up_key
    motion_too_slow(window)
    assert not window.doubler_up and window._tier_up_barred()
    at_speed(window, 0.75)
    assert window.doubler_up and window._tier_up_key == key and not window._tier_up_barred()
    return key


@needs_double
@needs_max
@pytest.mark.parametrize('pending', ['none', 'fit', 'power'])
def test_an_update_before_the_picture_for_a_new_speed_judges_the_chain_at_its_own_rates(player, pending):
    """The speed control queues the picture's build; an update already queued may run first (a Fit update from
    Motion's sync reply, a power message saying mains power again). At 1.2x Motion stops, so the picture built
    for it has another chain, with no verdict: the update judges Remove judder's chain at 0.75x's 19 frames a
    second, as keyed, not at 1.2x's 30, which the verdict at 25 would bar, and Double Max stays."""
    key = verdict_then_three_quarters(player)
    assert player._tier_power == '' and qt.mains_power()
    notes = len(player.notes)
    player.speed.setValue(1.2)
    assert player.playback_speed() == 1.2 and player._tier_up_key == key and player.motion_running
    if pending != 'none':
        (player._tier_rate_changed if pending == 'fit' else player.power_message)()
    assert player.tier_up and player.doubler_up
    player.apply_picture()
    player._tier_rate_changed()
    assert not player.motion_running and player._tier_up_key != key and not player._tier_up_barred()
    assert player.tier_up and player.doubler_up
    assert not [note for note in player.notes[notes:] if qt.UP_NAME in note]


@needs_double
@needs_max
@pytest.mark.parametrize('kept', ['cache', 'window'])
def test_the_bar_ends_double_max_before_its_shader_list_is_sent(player, monkeypatch, kept):
    """Back at 1x on Remove judder's chain, with the step up in effect from 1.2x: Fit's lookup judges the verdict
    (the cache's, or the window's where the cache could not keep it) before anything is sent, so mpv gets the
    shader list once, with Double Movie."""
    if kept == 'window':
        save = qt.cache().put

        def refuse_the_verdict(*args, **kwargs):
            return False if 'fps' in kwargs else save(*args, **kwargs)
        monkeypatch.setattr(qt.cache(), 'put', refuse_the_verdict)
    key = verdict_then_three_quarters(player)
    assert (player._tier_up_late != {}) == (kept == 'window')
    at_speed(player, 1.2)
    assert player.tier_up and player.doubler_up and not player.motion_running and player._tier_up_key != key
    sent, send = [], player.backend.set

    def capture(prop, value):
        if prop == 'glsl-shaders':
            sent.append((player.doubler_model, player._tier_up_key))
        send(prop, value)
    monkeypatch.setattr(player.backend, 'set', capture)
    at_speed(player, 1.0)
    assert sent == [('clean', key)]
    assert player.motion_running and not player.tier_up and player.notes[-1].endswith(f'({SLOW_WHY})')


@needs_double
@needs_max
def test_the_verdict_bars_the_estimate_and_the_first_launch_measurement(player, monkeypatch):
    """With no reading of the chain with Double Max, the step up may come from the estimate (_tier_up_try), and
    the first-launch measurement plays on for it (_tier_up_open): a verdict on the chain bars both, another
    chain's bars neither."""
    partial_on_vulkan(player, monkeypatch)
    up, hz, fps = player._tier_up_case()
    assert qt.cache().put(qt.late_key('another chain', hz), qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=15)
    assert qt.cache().get(up) is None and player._tier_up_open()
    assert qt.cache().put(qt.late_key(up, hz), qt.Costs(0.0), 'verdict', qt.UP_STEPS, fps=fps - 1)
    assert player._tier_up_off() == SLOW_WHY and not player._tier_up_open()
    for _ in range(3):
        player._cost_samples = 5
        read(player, FIT_MOTION)
    assert player.doubler_model == 'clean' and not player.doubler_up
    assert not any(qt.UP_NAME in note for note in player.notes)


@needs_double
@needs_max
def test_refreshes_shown_before_double_max_doubled_are_no_verdict_on_it(player, monkeypatch):
    """mpv's too few refreshes with Double Movie doubling, then the step up taken: Double Max starting to double
    is a new run of Motion's polls, which wait for mpv's estimate to settle; a poll then ends nothing and
    writes no verdict. When the step up ends, Motion's polls start anew the same way."""
    from test_motion import counting, poll
    partial_on_vulkan(player, monkeypatch)
    counting(player)
    for _ in range(player.MOTION_SLOW_POLLS - 1):
        poll(player, 0.76 * player.display_fps)
    assert len(player._motion_late) == player.MOTION_SLOW_POLLS - 1 and not player.tier_up
    for _ in range(2):
        player._cost_samples = 5
        read(player, FIT_MOTION)
    assert player.doubler_up and player._motion_late == [] and player._motion_rate_after > time.monotonic()
    poll(player, 0.76 * player.display_fps)             # within the wait: not counted
    assert player.doubler_up and player._motion_late == [] and not player._tier_up_barred()
    counting(player)
    poll(player, 0.76 * player.display_fps)             # the first that counts: one of Double Max's own
    assert player.doubler_up and len(player._motion_late) == 1 and not player._tier_up_barred()
    motion_too_slow(player)
    assert not player.tier_up and player._tier_up_barred()
    assert player._motion_late == [] and player._motion_rate_after > time.monotonic()


@needs_double
@needs_max
def test_too_few_refreshes_are_motions_own_while_double_maxs_shader_is_written(player, monkeypatch, tmp_path):
    """The step up taken, its shader still being written: Double Movie doubles, so mpv's too few refreshes are
    that chain's. Motion's own rule acts at once, nothing is held against Double Max, and the step up, which
    never stays beside a step down, ends."""
    partial_on_vulkan(player, monkeypatch)
    with monkeypatch.context() as held:
        held.setattr(type(player), 'SHADER_WORKER', True)
        held.setattr(player, '_write_shader_later', lambda key, make: None)
        held.setattr(doubler, 'shader_path', _missing_max(doubler.shader_path, tmp_path))
        for _ in range(2):
            player._cost_samples = 5
            read(player, FIT_MOTION)
        assert player.tier_up and player._max_up_wait and not player.doubler_up
        motion_too_slow(player)
        assert player.motion_slow is not None and player._tier_up_late == {} and not player._tier_up_barred()
        assert player._tier_up_off() == 'the frame has no room'
        player._cost_samples = 5
        read(player, FIT_MOTION)
        assert not player.tier_up


@needs_double
@needs_max
def test_too_few_refreshes_are_motions_own_where_double_max_is_loaded_and_nothing_doubles(player, monkeypatch):
    """Below Double's gate (the picture 1:1) Double Max is loaded and idle: Motion's rule gives its form for
    faster frames the lighter one, as with Double Movie loaded, and nothing is held against Double Max."""
    from luxacris import motion
    faster_partial_real(player, monkeypatch, source=(960, 540))
    step_up(player)
    assert player.doubler_up
    resize(player, 960, 540)
    assert player.tier_up and player.doubler_up and not player._doubles_now()
    form = player.motion_faster_key()
    assert player.motion_running and player.motion_runs.faster == motion.FULL
    motion_too_slow(player)
    assert player._motion_forms[form] == motion.LIGHTER
    assert player._tier_up_late == {} and not player._tier_up_barred()


@needs_double
@needs_max
def test_motions_own_step_down_is_no_reason_once_motion_is_turned_off(player, monkeypatch):
    """Motion stepped itself down, then Motion is turned off: its step down is kept for its return (the same
    size and rate would be too slow again) but frees no room now, and the step up may be taken; with Motion on
    again it ends."""
    from luxacris.app import PlayerWindow
    partial_on_vulkan(player, monkeypatch)
    motion_too_slow(player)
    slow = player.motion_slow
    assert slow is not None and player._tier_up_off() == 'the frame has no room'
    monkeypatch.setattr(player, '_motion_setting', PlayerWindow._motion_setting.__get__(player))
    level = ['off']
    monkeypatch.setattr(player, '_motion_level', lambda: level[0])
    player.apply_picture()
    assert not player.motion_running and player.motion_slow == slow and player._tier_up_off() == ''
    for _ in range(3):
        player._cost_samples = 5
        read(player, passes(dbl=1.0, ry=0.25, rc=0.25, rest=1.0, mma=' mma'))
    assert player.tier_up
    level[0] = 'partial'
    assert player._tier_up_off() == 'the frame has no room'


@needs_double
@needs_max
def test_a_late_reply_with_a_double_pass_is_never_double_maxs_while_it_does_not_double(player, monkeypatch, tmp_path):
    """The step up taken from the cache, its shader still being written, then Rescale turned off: a vo-passes
    reply that still describes the last frame Double Movie doubled is not a reading of Double Max."""
    play_vulkan(player)
    up = player._tier_up_key
    qt.cache().put(up, qt.Costs(13.5, 12.0), 'before', qt.UP_STEPS)
    monkeypatch.setattr(type(player), 'SHADER_WORKER', True)
    monkeypatch.setattr(player, '_write_shader_later', lambda *_: None)
    monkeypatch.setattr(doubler, 'shader_path', _missing_max(doubler.shader_path, tmp_path))
    player._tier_up_judged = None
    player.apply_picture()
    assert player.tier_up and not player.doubler_up and player._max_up_wait
    player.set_picture({'rescale': False})
    assert player.tier_up and not player.doubler_up and player._tier_measurable(), player._tier_held()
    now_up = player._tier_up_key
    assert now_up != up and qt.cache().get(now_up) is None
    command = player.backend.command
    monkeypatch.setattr(player.backend, 'command', lambda *args:
                        8451 if args == ('get_property', 'vo-passes') else command(*args))
    player._query_cost()
    assert player._cost_request == 8451
    player._event({'request_id': 8451, 'error': 'success', 'data': passes(dbl=2.0, rest=3.0)})
    assert qt.cache().get(now_up) is None


@needs_double
@needs_max
def test_refreshes_shown_while_double_maxs_shader_was_written_are_no_verdict_on_it(player, monkeypatch, tmp_path):
    """The step up taken and Double Movie still doubling while Double Max's file is written: mpv's too few
    refreshes then are Double Movie's. The file's arrival, with which Double Max doubles, is a new run of
    Motion's polls: the next late poll ends nothing and writes no verdict."""
    from test_motion import counting, poll
    partial_on_vulkan(player, monkeypatch)
    written = []
    files = player._shader_files
    with monkeypatch.context() as held:
        held.setattr(type(player), 'SHADER_WORKER', True)
        held.setattr(player, '_write_shader_later', lambda key, make: written.append((key, make)))
        held.setattr(doubler, 'shader_path', _missing_max(doubler.shader_path, tmp_path))
        for _ in range(2):
            player._cost_samples = 5
            read(player, FIT_MOTION)
        assert player.tier_up and player._max_up_wait and not player.doubler_up
        counting(player)
        for _ in range(player.MOTION_SLOW_POLLS - 1):
            poll(player, 0.76 * player.display_fps)
        assert len(player._motion_late) == player.MOTION_SLOW_POLLS - 1 and player.motion_slow is None
        (key, make), = written[:1]
    files[key] = make()
    player._shader_ready(key, files[key], '')
    assert player.doubler_up and player.doubler_model == 'max'
    assert player._motion_late == [] and player._motion_rate_after > time.monotonic()
    counting(player)
    poll(player, 0.76 * player.display_fps)
    assert player.doubler_up and not player._tier_up_barred() and len(player._motion_late) == 1


@pytest.mark.parametrize('clock', ['audio', 'inactive', 'one-refresh'])
def test_a_whole_frame_that_fits_gives_restore_back(player, monkeypatch, clock):
    repeated_frames(player, monkeypatch, ahead=False)
    for redraw in (1, 1.001, 1.002, 1.003):
        repeated_reading(player, 22, redraw)
    assert player.tier_steps == ('restore_chroma',)
    if clock == 'audio':
        monkeypatch.setattr(player, 'video_sync_choice', lambda: 'audio')
    elif clock == 'inactive':
        monkeypatch.setattr(player, 'display_sync_said_off', lambda: True)
    else:
        player.display_fps = 24
    player._tier_rate_changed()
    assert player.frame_budget() == pytest.approx(1000 / 24)
    assert player.tier_steps == ()


def test_a_step_removed_from_the_ladder_no_longer_makes_a_cached_frame_fit(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=False)
    player.gpu_context = 'winvk'
    only_ladder_steps(player, 'restore_chroma', 'denoise')
    player.apply_picture()
    key = player._tier_key
    full = qt.Costs(23, restore=8, restore_chroma=8, between=.5, arrival=.5,
                    frame_with_output=23, passes=(.125,) * 8)
    assert qt.cache().put(key, full)
    assert player._tier_judge_cached(key, player.frame_budget())
    assert player.tier_steps == ('restore_chroma',)
    assert qt.cache().put(key, full._replace(frame=38.5, frame_with_output=38.5, denoise=16))
    assert player._tier_judge_cached(key, player.frame_budget())
    player.presets.command({'op': 'step', 'id': 'restore_chroma', 'on': False})
    player._tier_ahead = True
    assert not player._tier_undo(31.25)
    assert player.tier_steps == ('denoise',)


@pytest.mark.parametrize('clock', ['audio', 'display'])
def test_denoise_stays_when_the_earlier_reading_had_chroma_off(player, monkeypatch, clock):
    repeated_frames(player, monkeypatch, ahead=False)
    if clock == 'audio':
        monkeypatch.setattr(player, 'video_sync_choice', lambda: 'audio')
        player.speed.setValue(2.5)
    only_ladder_steps(player, 'restore_chroma', 'denoise')
    player.set_picture({'denoise': True})
    for ms in (1, 1.001, 1.002, 1.003):
        read(player, {**passes(rest=10, rc=12), 'redraw': [{'desc': 'output', 'avg': ms * 1e6}]})
    assert player.tier_steps == ('restore_chroma',)
    for ms in (1, 1.001, 1.002, 1.003):
        read(player, {'fresh': [{'desc': 'video', 'avg': 13e6}, {'desc': 'luxacris denoise 1', 'avg': 8e6}],
                      'redraw': [{'desc': 'output', 'avg': ms * 1e6}]})
    assert set(player.tier_steps) == {'restore_chroma', 'denoise'}
    player.presets.command({'op': 'step', 'id': 'restore_chroma', 'on': False})
    if clock == 'display':
        player.display_fps = 60
    else:
        player.speed.setValue(1.25)
    player._tier_rate_changed()
    assert player.tier_steps == ('denoise',)


def test_a_change_to_an_unused_step_keeps_the_saved_timing(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=False)
    only_ladder_steps(player, 'restore_chroma', 'denoise')
    for ms in (1, 1.001, 1.002, 1.003):
        repeated_reading(player, 22, ms)
    assert player.tier_steps == ('restore_chroma',)
    player.presets.command({'op': 'step', 'id': 'denoise', 'on': False})
    player.display_fps = 60
    player._tier_rate_changed()
    assert player.tier_steps == ()


def test_fit_and_upscaling_follow_the_audio_clock_when_display_sync_is_inactive(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    monkeypatch.setattr(player, 'display_sync_said_off', lambda: True)
    for ms in (1, 1.01, 1.02, 1.03):
        reply = refresh_with_double(ms)
        reply['fresh'].append({'desc': 'RCA C 0', 'avg': 12e6})
        read(player, reply)
    assert not player.tier_steps and not player.tier_drops
    assert '20.0 of 41.7 ms' in player.gpu_fit_line()
    assert '20.0 of 41.7 ms' in player.picture_stages()['upscaling'].line


@needs_double
def test_upscaling_waits_for_confirmed_drops_and_recovery(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=False)
    player.gpu_fit.setCurrentText('Keep my choices')
    for ms, fresh, expected in ((1, 22, False), (1.01, 22, False), (1.02, 22, True),
                                (1.03, 11, True), (1.04, 11, False)):
        reply = refresh_with_double(ms)
        for part in reply['fresh']:
            part['avg'] = fresh * 1e6 / 8
        read(player, reply)
        assert player.tier_drops is expected
        stages = player.picture_stages()
        assert ('frames drop' in stages['upscaling'].line) is expected
        assert ('frames drop' in stages['rescale'].value) is expected


@needs_double
def test_upscaling_keeps_the_timing_after_a_step_without_warning(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=False)
    for ms in (1, 1.001, 1.002):
        reply = refresh_with_double(ms)
        reply['fresh'].append({'desc': 'RCA C 0', 'avg': 14e6})
        read(player, reply)
    assert player.tier_steps == ('restore_chroma',)
    line = player.picture_stages()['upscaling'].line
    assert '23.0 of 16.7 ms at 24 fps' in line and 'frames drop' not in line


def test_upscaling_names_the_frame_interval_under_the_lead_before_a_full_reading(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=False)
    player.doubler_cost = RenderCost(2, 18)
    assert player._doubler_reading is None
    assert 'whole frame 18.0 of 16.7 ms at 24 fps' in player.picture_stages()['upscaling'].line


@pytest.mark.parametrize(('step', 'price', 'shares'), [
    ('sharpen', 25.3, {'sharpen': 1, 'redraw_sharpen': 1}),
    ('dither10', 25.65, {'dither10': 1, 'redraw_dither': 1}),
])
@pytest.mark.parametrize('ahead', [False, True], ids=['some-frames-shown-once', 'rendered-ahead'])
def test_a_step_already_taken_saves_its_output_time_at_each_refresh(player, monkeypatch, step, price, shares, ahead):
    play(player, fps=40)
    player.display_fps = 120
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    only_ladder_steps(player, 'restore_chroma', step)
    player.apply_picture()
    player.tier_steps = (step,)
    full = qt.Costs(price, restore=12, restore_chroma=12, between=2, arrival=2,
                    frame_with_output=price, passes=(.125,) * 8, **shares)
    assert qt.cache().put(player._tier_key, full)
    assert player._tier_judge_cached(player._tier_key, player.frame_budget())
    assert 'restore_chroma' in player.tier_steps
    player.display_fps = 60
    player._tier_ahead = ahead
    assert player._output_direct() is (not ahead)
    assert player._tier_undo(player.frame_budget())
    assert player.tier_steps == (step,)


def test_restore_stays_when_the_extra_refresh_leaves_too_little_margin(player, monkeypatch):
    play(player, fps=40)
    player.display_fps = 96
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    only_ladder_steps(player, 'restore_chroma')
    player.apply_picture()
    for ms in (4, 4.001, 4.002, 4.003):
        repeated_reading(player, 18, ms)
    assert player.tier_steps == ('restore_chroma',)
    player.display_fps = 60
    player._tier_ahead = True
    # The 24 ms whole frame fits 25 ms. Its 18 ms of fresh work has only 19 ms,
    # up from 16.83 ms at 96 Hz. Neither margin clears the readings' noise.
    assert not player._tier_undo(player.frame_budget())
    assert player.tier_steps == ('restore_chroma',)


@pytest.mark.parametrize('change', ['unanswered-redraw', 'new-speed'])
def test_playback_info_clears_a_gpu_time_that_no_longer_applies(player, monkeypatch, change):
    repeated_frames(player, monkeypatch, ahead=True)
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 8)
    for ms in (1.6, 1.7, 1.8, 1.9):
        player._info_passes(refresh_with_double(ms))
    assert player.info_gpu_ms == pytest.approx(8)
    if change == 'unanswered-redraw':
        monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 4)
        player._info_passes(refresh_with_double(2**56 / 1e6))
    else:
        player.speed.setValue(3.5)
        player._tier_rate_changed()
    assert player.info_gpu_ms is None


@needs_double
@pytest.mark.parametrize('motion', [False, True], ids=['audio-clock', 'motion'])
def test_upscaling_keeps_fits_warning_until_the_next_reading(player, monkeypatch, motion):
    if motion:
        motion_on(player, monkeypatch, fps=24, hz=120)
    else:
        play(player, fps=24)
    player.tier_drops = True
    player.doubler_cost = RenderCost(2, 8)
    stages = player.picture_stages()
    assert 'frames drop' in stages['upscaling'].line and 'frames drop' in stages['rescale'].value


@needs_double
def test_upscaling_counts_the_whole_saved_frame_when_the_audio_clock_takes_over(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=True)
    for ms in (1.9, 1.99, 2.001, 2.0):
        read(player, refresh_with_double(ms))
    assert 'rendered ahead' in player.picture_stages()['upscaling'].line
    monkeypatch.setattr(player, 'display_sync_said_off', lambda: True)
    assert 'whole frame 10.0 of 41.7 ms at 24 fps' in player.picture_stages()['upscaling'].line


@pytest.mark.parametrize(('fps', 'old_hz', 'fits'), [(40, 144, True), (40, 120, True), (50, 144, True),
                                                     (40, 120, False)])
def test_fit_counts_the_extra_output_on_frames_shown_once_or_twice(player, monkeypatch, fps, old_hz, fits):
    play(player, fps=fps)
    player.display_fps = old_hz
    monkeypatch.setattr(player, 'video_sync_choice', lambda: 'display-resample')
    only_ladder_steps(player, 'restore_chroma')
    player.apply_picture()
    lead = player.frame_budget()
    whole = lead * 1.25 if fits else 24.9
    measured = qt.Costs(whole, restore=whole - 6, restore_chroma=whole - 10, between=.5, arrival=.5,
                        frame_with_output=whole, passes=(.125,) * 8)
    assert qt.cache().put(player._tier_key, measured)
    assert player._tier_judge_cached(player._tier_key, lead)
    assert player.tier_steps == ('restore_chroma',)
    player.display_fps = 60
    assert player._output_direct() and player._output_renders() == pytest.approx(60 / fps)
    assert player._tier_undo(player.frame_budget()) is fits
    assert player.tier_steps == (() if fits else ('restore_chroma',))


def test_a_reading_without_motion_cannot_give_restore_back_while_motion_needs_its_pictures(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=False)
    for ms in (1, 1.01, 1.02, 1.03):
        repeated_reading(player, 22, ms)
    assert player.tier_steps == ('restore_chroma',)
    monkeypatch.setattr(player, '_motion_asked', lambda: True)
    monkeypatch.setattr(player, 'motion_sync_mode', lambda: 'display-resample')
    player.motion_sync_active = False
    player.display_fps = 30
    assert not player._display_synced() and player._output_renders() is None
    assert not player._tier_undo(player.frame_budget())
    assert player.tier_steps == ('restore_chroma',)


def test_the_audio_clock_timing_names_no_display_lead(player, monkeypatch):
    repeated_frames(player, monkeypatch, ahead=False)
    monkeypatch.setattr(player, 'display_sync_said_off', lambda: True)
    timing = player._tier_timing(20, player.frame_budget(), ahead=False)
    assert timing == '20.0 of 41.7 ms per frame at 24 fps'


def test_an_unused_redraw_keeps_the_gpu_time_on_the_audio_clock(player, monkeypatch):
    play(player, fps=24)
    reply = refresh_with_double(2**56 / 1e6)
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 8)
    player._info_passes(reply)
    assert player.info_gpu_ms == pytest.approx(8)
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 4)
    player._info_passes(reply)
    assert player.info_gpu_ms == pytest.approx(8)


def test_motion_needs_working_redraw_timers_to_keep_the_last_gpu_time(player, monkeypatch):
    motion_on(player, monkeypatch, fps=24, hz=120)
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 8)
    player._info_passes(refresh_with_double(2))
    assert player.info_gpu_ms is not None
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 4)
    player._info_passes(refresh_with_double(2**56 / 1e6))
    assert player.info_gpu_ms is None


def test_motion_keeps_gpu_time_when_the_video_already_fills_the_refreshes(player, monkeypatch):
    motion_on(player, monkeypatch, fps=60, hz=100)
    monkeypatch.setattr(player, 'playback_speed', lambda: 2.0)
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 8)
    reply = refresh_with_double(2**56 / 1e6)
    player._info_passes(reply)
    measured = player.info_gpu_ms
    assert measured is not None
    monkeypatch.setattr(player, '_tier_newest', lambda asked=None, counted=0: 4)
    player._info_passes(reply)
    assert player.info_gpu_ms == measured
