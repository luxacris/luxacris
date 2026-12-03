# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Golden frames: each plugin's shader (Denoise, Restore, Deband, Chroma, Double, Upscale, Downscale,
Motion, Sharpen, Dither) in its presets and forms, and chains of them (HDR10, HLG, an odd-sized source), on
Vulkan and Direct3D 11, and Restore's and Double's matrix-core variants on Vulkan, render their
references within the tolerance measured for each. A case whose plugin is not shipped in this build skips.

The references, their tolerances and how they were measured are this machine's sets (tests/golden_frames.py,
DATA: never in the repository). After a deliberate change to a shader, the bundled mpv or the driver,
regenerate them: `scripts/locked_run.py golden -- python scripts/golden_frames.py`
(docs/dev/testing.md, "Golden frames"). The routine tests here check the stored references only, every
set of them: one per mpv build and GPU driver (references_for), each render compared with the set of its own
build and driver.
"""
import functools
import json
import re
import time

import pytest

import golden_frames
from golden_frames import (CASES, CROP, DATA, INPUTS, KEYS, ROOT, STORED, build_sets, build_tag, crops, difference, digest,
                           driver_tag, files_digest, from_png, load_references, mpv_version, reference_path,
                           reference_sets, references_for, render, same_build, same_gpu, same_setup, set_tag)
from luxacris import config, plugin_shaders

REGENERATE = ('regenerate its references: scripts/locked_run.py golden -- python scripts/golden_frames.py '
              '(docs/dev/testing.md, "Golden frames")')
# Another build with the same version line: it gets a set of its own, beside the stored build's.
ANOTHER_BUILD = "; this build's set is made beside the stored build's, never in it"
# The real-GPU tier renders one case of each shader, on both APIs and with the matrix-core variants the
# player uses here, Sharpen's HDR amount (a PQ source on a PQ output) on both APIs, Downscale on HLG on
# Direct3D 11, and the odd-sized chain;
# the other cases are marked release (scripts/test_tiers.py --release).
TIER = {('vulkan', 'restore-mma'), ('vulkan', 'double-mma'), ('vulkan', 'deband'), ('vulkan', 'dither'),
        ('d3d11', 'downscale'), ('d3d11', 'downscale-hlg'), ('d3d11', 'sharpen'), ('vulkan', 'sharpen-pq'), ('d3d11', 'sharpen-pq'),
        ('vulkan', 'upscale'), ('vulkan', 'denoise'),
        ('vulkan', 'denoise-strong'), ('d3d11', 'chroma'), ('vulkan', 'motion'), ('vulkan', 'chain-odd')}
RENDERED = [key if key in TIER else pytest.param(*key, marks=pytest.mark.release) for key in KEYS]


SETS = reference_sets()


@functools.cache
def stored(path):
    return load_references(path)


def set_keys(path):
    """The cases a set holds when whole (golden_frames.keys_of); none for a set that does not load, which its
    own test_the_references_say_where_they_were_measured then reports, not the whole module's collection."""
    try:
        return golden_frames.keys_of(stored(path))
    except (OSError, ValueError, KeyError):
        return []


SET_KEYS = [(path, folder, api, case) for path, folder in SETS for api, case in set_keys(path)]


@pytest.mark.parametrize('refs_path,folder,api,case', SET_KEYS, ids=[f'{p.name}-{a}-{c}' for p, _, a, c in SET_KEYS])
def test_every_reference_is_stored_with_a_measured_tolerance(api, case, refs_path, folder):
    """Each reference of each set has its picture, a tolerance from repeat runs and an effect larger than it:
    a test that passes with the shader switched off guards nothing."""
    references = stored(refs_path)
    assert f'{api}/{case}' in references['cases'], f'{refs_path.name} has no {api}/{case}, a set made in parts ' \
                                                   f'(--case, --api) and not finished: {REGENERATE}'
    entry, spec = references['cases'][f'{api}/{case}'], CASES[case]
    data = from_png(reference_path(api, case, folder), spec.depth)
    assert len(data) == 2 * CROP * CROP * 3 * spec.depth // 8 and digest(data) == entry['digest']
    tolerance, spread, effect = entry['tolerance'], entry['spread'], entry['effect']
    assert spread['runs'] == references['runs'] >= 5
    assert tolerance['max'] >= spread['max'] and tolerance['mean'] >= spread['mean']
    assert effect['mean'] > tolerance['mean'] and effect['max'] > tolerance['max'], entry


BOTH_APIS = [(path, folder, case) for path, folder in SETS for api, case in set_keys(path)
             if api == 'd3d11' and ('vulkan', case) in set_keys(path)]


@pytest.mark.parametrize('refs_path,folder,case', BOTH_APIS, ids=[f'{p.name}-{c}' for p, _, c in BOTH_APIS])
def test_the_two_apis_references_differ_by_less_than_the_shaders_effect(refs_path, folder, case):
    """The difference between the two APIs' references that the set records is the one its pictures give, and its
    mean is below the shader's own effect on either API: a reference made without the shader's work on one API
    fails. (One made with another preset of the same shader may not: their difference can be smaller.)"""
    references = stored(refs_path)
    lacking = [key for key in (f'd3d11/{case}', f'vulkan/{case}') if key not in references['cases']]
    if lacking:     # test_every_reference_is_stored_with_a_measured_tolerance reports it
        pytest.skip(f'{refs_path.name} has no {", ".join(lacking)}, a set made in parts')
    entry, depth = references['cases'][f'd3d11/{case}'], CASES[case].depth
    apart = difference(from_png(reference_path('d3d11', case, folder), depth),
                       from_png(reference_path('vulkan', case, folder), depth), depth)
    assert entry.get('vulkan_difference') == apart, \
        f'{refs_path.name}: {case} records no or another difference between the APIs: {REGENERATE}'
    effects = {api: references['cases'][f'{api}/{case}']['effect']['mean'] for api in ('d3d11', 'vulkan')}
    assert apart['mean'] < min(effects.values()), (
        f'{refs_path.name}: {case}: the APIs\' references differ by {apart}, at least as much as the shader changes the '
        f'picture on one API ({effects}): compare the two pictures; one may lack the shader\'s work')


@pytest.mark.parametrize('refs_path,folder', SETS, ids=[path.name for path, _ in SETS])
def test_the_references_say_where_they_were_measured(refs_path, folder):
    """Each set names its build (its versions and a digest of its files), the GPU and driver, and is the one
    references_for picks for that build and driver, its pictures in its own folder."""
    references = stored(refs_path)
    for key in ('made', 'devices', 'mpv', 'runs', 'rule', 'versions'):
        assert references[key], key
    versions = references['versions']
    assert versions['mpv'] == references['mpv'] and len(versions['files']) == 64, versions
    assert isinstance(references['same_versions_as'], list)
    files = versions['files']
    assert references_for(references['mpv'], references['devices'], files) == (refs_path, folder)
    for api in references['devices']:
        assert references_for(references['mpv'], {api: references['devices'][api]}, files) == (refs_path, folder), api
    if refs_path.name != 'references.json':
        tag = build_tag(references['mpv'])
        assert refs_path.name == f'references-{folder.name}.json'
        assert folder.name == tag or folder.name.startswith(f"{tag}-{driver_tag(references['devices'])}"), folder
    for api in {api for api, _ in KEYS}:
        assert references['devices'][api]['name'] and references['devices'][api]['driver'], api
    assert golden_frames.set_problems(references) == ([], [])


def test_a_set_may_hold_cases_of_newer_code_but_not_lack_its_own():
    """A set shared with a checkout of newer code holds cases this code does not know: left alone. One that lacks
    a case of its day, or holds a known case where this code expects none, is reported."""
    made = max(spec.since for spec in CASES.values())
    whole = {f'{api}/{case}': {} for api, case in KEYS}
    assert golden_frames.set_problems({'made': made, 'cases': whole}) == ([], [])
    newer = {**whole, 'vulkan/a-case-of-newer-code': {}}
    assert golden_frames.set_problems({'made': made, 'cases': newer}) == ([], [])
    first = next(iter(whole))
    lacking = {key: value for key, value in whole.items() if key != first}
    assert golden_frames.set_problems({'made': made, 'cases': lacking}) == ([first], [])
    api, case = next((api, case) for case in CASES for api in golden_frames.APIS if (api, case) not in KEYS)
    stray = {**whole, f'{api}/{case}': {}}
    assert golden_frames.set_problems({'made': made, 'cases': stray}) == ([], [f'{api}/{case}'])


def test_a_set_made_before_a_case_was_added_holds_none_of_it():
    """A set holds the cases of the day it was made (Case.since): one made before a case was added is whole
    without it; one made that day or later needs it."""
    added = {name: spec.since for name, spec in CASES.items() if spec.since}
    assert added and all(len(day) == 10 and day[4] == day[7] == '-' for day in added.values()), added
    first = min(added.values())
    before = set(golden_frames.keys_of({'made': '2026-11-02'}))
    assert first > '2026-11-02' and {case for _, case in set(KEYS) - before} == set(added)
    assert set(golden_frames.keys_of({'made': max(added.values())})) == set(KEYS)
    new = sorted(set(KEYS) - before)
    one = {f'{new[0][0]}/{new[0][1]}': {}}
    assert set(golden_frames.keys_of({'made': '2026-11-02', 'cases': one})) == before | {new[0]}
    assert set(golden_frames.keys_of({})) == {(api, case) for api, case in KEYS if not CASES[case].since}


def test_a_run_dates_a_set_anew_only_when_it_holds_every_case_of_the_day():
    """A --case run on an older set keeps the set's day unless the set then holds every case of today: redoing
    one old case, or adding one new case of several, must not make the set ask for the others."""
    today = max(spec.since for spec in CASES.values())
    old = {f'{api}/{case}': {} for api, case in golden_frames.keys_of({'made': '2026-11-02'})}
    new = [key for key in KEYS if f'{key[0]}/{key[1]}' not in old]
    assert golden_frames.set_day({'made': '2026-11-02', 'cases': dict(old)}, today) == '2026-11-02'
    partly = {**old, f'{new[0][0]}/{new[0][1]}': {}}
    assert golden_frames.set_day({'made': '2026-11-02', 'cases': partly}, today) == '2026-11-02'
    whole = {**old, **{f'{api}/{case}': {} for api, case in new}}
    assert golden_frames.set_day({'made': '2026-11-02', 'cases': whole}, today) == today
    assert golden_frames.set_day({'cases': partly}, today) == today       # a new set made in parts


def test_a_check_leaves_out_the_cases_a_set_was_made_before_and_fails_a_missing_one():
    """scripts/golden_frames.py --check on an older set compares the cases of its day, says the newer ones are
    left out, and fails one it should hold but does not, instead of stopping at the first."""
    old = {f'{api}/{case}': {} for api, case in golden_frames.keys_of({'made': '2026-11-02'})}
    new = [key for key in KEYS if f'{key[0]}/{key[1]}' not in old]
    gone = next(key for key in KEYS if key not in new)
    cases = {k: v for k, v in old.items() if k != f'{gone[0]}/{gone[1]}'}
    compared, left_out, missing = golden_frames.checked_keys({'made': '2026-11-02', 'cases': cases}, list(KEYS))
    assert left_out == new and missing == [gone]
    assert set(compared) == set(KEYS) - set(new) - {gone}


def test_the_stored_inputs_are_in_the_repository():
    for name in STORED:
        assert (INPUTS / name).is_file(), name


def test_another_gpu_driver_or_mpv_build_is_told_to_regenerate():
    refs = {'mpv': 'mpv v1', 'versions': {'mpv': 'mpv v1', 'files': 'a' * 64},
            'devices': {'vulkan': {'name': 'GPU A', 'driver': '1 · 1.8.1'}}}
    gpu = {'name': 'GPU A', 'driver': '1 · 1.8.1'}
    assert same_setup(refs, 'vulkan', gpu, 'mpv v1', 'a' * 64) == ''
    assert 'mpv v2' in same_setup(refs, 'vulkan', gpu, 'mpv v2', 'a' * 64)
    assert '26.9.0' in same_setup(refs, 'vulkan', {'name': 'GPU A', 'driver': '1 · 26.9.0'}, 'mpv v1', 'a' * 64)
    assert 'GPU B' in same_setup(refs, 'vulkan', {'name': 'GPU B', 'driver': '1 · 1.8.1'}, 'mpv v1', 'a' * 64)
    assert same_setup(refs, 'vulkan', None, 'mpv v1', 'a' * 64)


def test_a_rebuild_with_the_same_version_line_is_another_build():
    """The same version line with other files (a rebuild against other libraries) is another build, said with
    both digests, not a shader that differs from its reference; a set that records no digest matches none."""
    refs = {'mpv': 'mpv v1', 'versions': {'mpv': 'mpv v1', 'files': 'a' * 64},
            'devices': {'vulkan': {'name': 'GPU A', 'driver': '1 · 1.8.1'}}}
    why = same_setup(refs, 'vulkan', {'name': 'GPU A', 'driver': '1 · 1.8.1'}, 'mpv v1', 'b' * 64)
    assert why.startswith('another build') and 'a' * 64 in why and 'b' * 64 in why, why
    assert same_build(refs, 'mpv v1', 'b' * 64) == why
    assert same_build(refs, 'mpv v1', 'a' * 64) == ''
    assert 'not recorded' in same_build({'mpv': 'mpv v1'}, 'mpv v1', 'a' * 64)


def test_another_builds_skip_names_the_command_and_fails_a_release_run():
    """The skip names the regeneration command, and a --release run's skip guard (scripts/test_tiers.py,
    release_skips) takes it for no opt-in: the run fails instead of passing with the golden frames unchecked. So
    do the skips of a driver with no set and of a render that named no GPU (the_set_of)."""
    test_tiers = script('test_tiers')
    refs = {'mpv': 'mpv v1', 'versions': {'mpv': 'mpv v1', 'files': 'a' * 64}}
    reason = build_skip(refs, 'mpv v1', 'b' * 64)
    assert 'scripts/locked_run.py golden -- python scripts/golden_frames.py' in reason and 'beside' in reason
    record = {'test': 'tests/test_golden_frames.py::test_the_shader_renders_its_reference[vulkan-chroma]',
              'reason': reason, 'release': True}
    assert test_tiers.release_skips([record], test_tiers.accepted_opt_ins({}))[1] == [record]
    assert build_skip(refs, 'mpv v1', 'a' * 64) == ''
    assert 'beside' not in build_skip(refs, 'mpv v2', 'a' * 64)
    for why in (the_set_of([(None, 'a', {'mpv': 'mpv v1', 'devices': GPU_A})], 'vulkan', GPU_B['vulkan'])[1],
                the_set_of([], 'vulkan', None)[1]):
        record = {**record, 'reason': why}
        assert why and test_tiers.release_skips([record], test_tiers.accepted_opt_ins({}))[1] == [record], why


GPU_A = {'vulkan': {'name': 'GPU A', 'driver': '1 · 1.8.1 (LLPC)'}, 'd3d11': {'name': 'GPU A', 'driver': '9.0.1.1'}}
GPU_B = {'vulkan': {'name': 'GPU A', 'driver': '2 · 1.10.1 (LLPC)'}, 'd3d11': {'name': 'GPU A', 'driver': '9.0.2.2'}}


def test_each_build_and_driver_has_a_set_of_its_own():
    """references_for: a stored set by the build and the GPU and driver it names; another build gets a file and
    folder of its own, and so does another driver of a stored build, beside its sets (never one of them)."""
    for path, folder in SETS:
        refs = stored(path)
        assert references_for(refs['mpv'], refs['devices'], refs['versions']['files']) == (path, folder)
    assert build_tag('mpv v0.41.0-1088-g3608701ec') == 'v0.41.0-1088-g3608701ec'
    assert references_for('mpv v9.9.9-1-gabc', GPU_A, 'a' * 64) == (DATA / 'references-v9.9.9-1-gabc.json',
                                                                    DATA / 'v9.9.9-1-gabc')
    for path, folder in SETS:
        refs = stored(path)
        build, tag = refs['mpv'], build_tag(refs['mpv'])
        driver = {api: {**GPU_B[api], 'name': device['name']} for api, device in refs['devices'].items()}
        new, pictures = references_for(build, driver, refs['versions']['files'])   # its GPU, another driver
        assert not new.exists() and not pictures.exists(), new
        assert (new.name, pictures.name) == (f'references-{tag}-9.0.2.2.json', f'{tag}-9.0.2.2')
        new, pictures = references_for(build, refs['devices'], 'c' * 64)        # another build of the version line
        assert not new.exists() and not pictures.exists() and new.name.startswith(f'references-{tag}-'), new


def shared_devices(sets):
    """The pairs of sets (their json) of one build (version line and files digest) that share one API's GPU and
    driver but not all: a render on that API would be compared with whichever comes first."""
    def build(references):
        return references.get('mpv'), (references.get('versions') or {}).get('files')
    return [(a, b) for i, a in enumerate(sets) for b in sets[i + 1:]
            if build(a) == build(b) and (a.get('devices') or {}) != (b.get('devices') or {})
            and any(device and (b.get('devices') or {}).get(api) == device
                    for api, device in (a.get('devices') or {}).items())]


def test_no_two_sets_are_of_one_build_and_driver():
    """Nor do two sets of one build share one API's driver and not the other's (a driver package that changes
    only one of them gets a set of its own, which a render on the other API could not tell apart)."""
    made = [(stored(path)['mpv'], stored(path)['versions']['files'], json.dumps(stored(path)['devices'], sort_keys=True))
            for path, _ in SETS]
    assert len(made) == len(set(made)), made
    assert shared_devices([stored(path) for path, _ in SETS]) == []
    one = {'mpv': 'mpv v1', 'versions': {'files': 'b' * 64}, 'devices': GPU_A}
    half = {**one, 'devices': {'vulkan': GPU_A['vulkan'], 'd3d11': GPU_B['d3d11']}}
    assert shared_devices([one, half]) == [(one, half)]
    assert shared_devices([one, {**one, 'devices': GPU_B}]) == []
    assert shared_devices([one, {**half, 'versions': {'files': 'c' * 64}}]) == []


def test_a_driver_tag_names_the_windows_driver_and_a_taken_name_is_not_reused():
    assert driver_tag(GPU_B) == '9.0.2.2'
    assert driver_tag({'vulkan': GPU_B['vulkan']}) == '2-1.10.1-LLPC'
    assert driver_tag({}) == 'unknown'
    files = 'c' * 64
    assert set_tag('mpv v1', GPU_B, files, taken=()) == 'v1'
    assert set_tag('mpv v1', GPU_B, files, taken={'v1'}) == 'v1-9.0.2.2'
    assert set_tag('mpv v1', GPU_B, files, taken={'v1', 'v1-9.0.2.2'}) == 'v1-9.0.2.2-cccccccc'
    assert set_tag('mpv v1', GPU_B, files, taken={'v1', 'v1-9.0.2.2', 'v1-9.0.2.2-cccccccc',
                                                  'v1-9.0.2.2-cccccccc-2'}) == 'v1-9.0.2.2-cccccccc-3'
    # a second GPU on a driver version a stored set of the version line has: its name, not a rebuild's digest
    other = {api: {**device, 'name': 'GPU C'} for api, device in GPU_B.items()}
    assert set_tag('mpv v1', other, files, taken={'v1', 'v1-9.0.2.2'}, gpus={'GPU A'}) == 'v1-GPU-C-9.0.2.2'
    assert set_tag('mpv v1', GPU_B, files, taken={'v1', 'v1-9.0.2.2'}, gpus={'GPU A'}) == 'v1-9.0.2.2-cccccccc'
    assert same_gpu({'devices': GPU_A}, {'vulkan': GPU_A['vulkan']}) and same_gpu({'devices': GPU_A}, GPU_A)
    assert not same_gpu({'devices': GPU_A}, {'vulkan': GPU_B['vulkan']}) and not same_gpu({'devices': GPU_A}, {})


def golden_tree(monkeypatch, tmp_path):
    """The sets' folder in tmp_path, with one set of 'mpv v1' (files digest 'b' * 64) made on GPU_A
    (references.json, a deband picture on each API): (json, the bytes of every file of the set)."""
    monkeypatch.setattr(golden_frames, 'DATA', tmp_path)
    monkeypatch.setattr(golden_frames, 'REFERENCES', tmp_path / 'references.json')
    spec = CASES['deband']
    for api in ('vulkan', 'd3d11'):
        golden_frames.to_png(spec, bytes([7]) * (2 * CROP * CROP * 3), reference_path(api, 'deband', tmp_path))
    path = tmp_path / 'references.json'
    path.write_text(json.dumps({'mpv': 'mpv v1', 'versions': {'mpv': 'mpv v1', 'files': 'b' * 64}, 'devices': GPU_A,
                                'runs': 2, 'cases': {}}), encoding='utf-8')
    return path, {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}


def test_a_stored_build_and_driver_find_their_set_and_a_new_one_goes_beside(monkeypatch, tmp_path):
    path, _ = golden_tree(monkeypatch, tmp_path)
    b, c = 'b' * 64, 'c' * 64
    assert references_for('mpv v1', GPU_A, b) == (path, tmp_path)
    assert references_for('mpv v1', {'d3d11': GPU_A['d3d11']}, b) == (path, tmp_path)
    assert references_for('mpv v1', GPU_B, b) == (tmp_path / 'references-v1-9.0.2.2.json', tmp_path / 'v1-9.0.2.2')
    assert references_for('mpv v1', GPU_A, c) == (tmp_path / 'references-v1-9.0.1.1.json', tmp_path / 'v1-9.0.1.1')
    assert references_for('mpv v2', GPU_B, b) == (tmp_path / 'references-v2.json', tmp_path / 'v2')
    other = {api: {**device, 'name': 'GPU C'} for api, device in GPU_A.items()}     # GPU A's driver versions
    assert references_for('mpv v1', other, b) == (tmp_path / 'references-v1-GPU-C-9.0.1.1.json',
                                                  tmp_path / 'v1-GPU-C-9.0.1.1')
    assert [p for p, _, _ in build_sets('mpv v1')] == [path] and build_sets('mpv v2') == []
    assert [p for p, _, _ in build_sets('mpv v1', b)] == [path] and build_sets('mpv v1', c) == []


@functools.cache
def script(name):
    """scripts/<name>.py as a module of its own name (tests/ has a golden_frames.py of its own)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(f'{name}_script', ROOT / 'scripts' / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def regenerator():
    return script('golden_frames')


def record_build_run(monkeypatch, tmp_path, stored_files, *flags):
    """scripts/golden_frames.py --record-build --no-lock [flags] on a set in tmp_path that records ``stored_files``,
    with a build of the same version line whose digest is 'b' * 64 (mpv is not run): (exit code or SystemExit
    text, the set as written)."""
    script = regenerator()
    path = tmp_path / 'references.json'
    refs = {'mpv': 'mpv v1', 'cases': {}, 'versions': {'mpv': 'mpv v1', **({'files': stored_files} if stored_files else {})}}
    path.write_text(json.dumps(refs), encoding='utf-8')
    monkeypatch.setattr(script.G, 'mpv_version', lambda: 'mpv v1')
    monkeypatch.setattr(script.G, 'mpv_versions', lambda: {'mpv': 'mpv v1', 'ffmpeg': 'N-1', 'files': 'b' * 64})
    monkeypatch.setattr(script.G, 'files_digest', lambda exe=None: 'b' * 64)
    monkeypatch.setattr(script.G, 'references_for', lambda build, devices, files: (path, tmp_path))
    monkeypatch.setattr(script, 'this_gpu', lambda folder: GPU_A)
    monkeypatch.setattr(script.G, 'reference_sets', lambda: [(path, tmp_path)])
    monkeypatch.setattr(script, 'ROOT', tmp_path)
    monkeypatch.setattr('sys.argv', ['golden_frames.py', '--record-build', '--no-lock', *flags])
    try:
        outcome = script.main()
    except SystemExit as stop:
        outcome = str(stop.code)
    return outcome, json.loads(path.read_text(encoding='utf-8'))


def golden_script_run(monkeypatch, tmp_path, refs, *flags):
    """scripts/golden_frames.py --no-lock [flags] on the set ``refs`` in tmp_path, every case available, the
    pictures kept in memory, every render with the shader the same picture and every one without it another (mpv is
    not run): (exit code, the set as written, the (api, case) rendered with the shader)."""
    script = regenerator()
    path = tmp_path / 'references.json'
    path.write_text(json.dumps(refs), encoding='utf-8')
    pictures, rendered = {}, []

    def render_crops(spec, api, folder, shader=True, tag=''):
        if shader:
            rendered.append((api, spec.name))
        return bytes([200 if shader else 0]) * 12
    monkeypatch.setattr(script.G.Case, 'unavailable', lambda self: '')
    monkeypatch.setattr(script, 'render_crops', render_crops)
    monkeypatch.setattr(script, 'this_gpu', lambda folder: GPU_A)
    monkeypatch.setattr(script, 'stored_set', lambda build, devices, files: (path, tmp_path))
    monkeypatch.setattr(script.G, 'references_for', lambda build, devices, files: (path, tmp_path))
    monkeypatch.setattr(script.G, 'mpv_version', lambda: 'mpv v1')
    monkeypatch.setattr(script.G, 'mpv_versions', lambda: {'mpv': 'mpv v1', 'ffmpeg': 'N-1', 'files': 'b' * 64})
    monkeypatch.setattr(script.G, 'files_digest', lambda exe=None: 'b' * 64)
    monkeypatch.setattr(script.G, 'reference_sets', lambda: [(path, tmp_path)])
    monkeypatch.setattr(script.G, 'to_png', lambda case, data, where: pictures.__setitem__(where, data))
    monkeypatch.setattr(script.G, 'from_png', lambda where, depth=8: pictures.get(where, bytes([200]) * 12))
    monkeypatch.setattr('sys.argv', ['golden_frames.py', '--no-lock', *flags])
    outcome = script.main()
    return outcome, json.loads(path.read_text(encoding='utf-8')), rendered


def test_the_check_of_an_older_set_leaves_out_the_newer_cases_and_fails_a_missing_one(monkeypatch, tmp_path,
                                                                                         capsys):
    """--check on a set made before cases were added renders only the cases it holds, says the newer ones are left
    out, and fails (exit 1) on one of its day it lacks."""
    old = golden_frames.keys_of({'made': '2026-11-02'})
    cases = {f'{api}/{case}': {'tolerance': {'max': 0, 'mean': 0}} for api, case in old[1:]}
    outcome, _, rendered = golden_script_run(monkeypatch, tmp_path, {'made': '2026-11-02', 'mpv': 'mpv v1',
                                                                     'cases': cases}, '--check')
    out = capsys.readouterr().out
    assert outcome == 1 and rendered == old[1:]
    for api, case in set(KEYS) - set(old):
        assert re.search(rf'^{api} +{re.escape(case)} +left out, made before the case was added$', out, re.M), case
    assert re.search(rf'^{old[0][0]} +{re.escape(old[0][1])} +FAIL missing', out, re.M), out


def test_a_partial_run_keeps_an_older_sets_day_until_it_holds_every_case_of_today(monkeypatch, tmp_path):
    """--case on a set made before cases were added keeps its day, so it still asks only for its own cases; a run
    that adds every newer case dates it to today."""
    old = golden_frames.keys_of({'made': '2026-11-02'})
    entry = {'tolerance': {'max': 0, 'mean': 0}, 'spread': {'max': 0, 'mean': 0, 'runs': 2, 'identical': 2},
             'effect': {'max': 1, 'mean': 1}, 'digest': ''}
    refs = {'made': '2026-11-02', 'mpv': 'mpv v1', 'runs': 2, 'versions': {'mpv': 'mpv v1', 'files': 'b' * 64},
            'cases': {f'{api}/{case}': dict(entry) for api, case in old}}
    outcome, written, rendered = golden_script_run(monkeypatch, tmp_path, refs, '--case', 'deband', '--runs', '2')
    assert outcome == 0 and written['made'] == '2026-11-02' and {case for _, case in rendered} == {'deband'}
    assert set(golden_frames.keys_of(written)) == set(old)
    newer = sorted({case for _, case in set(KEYS) - set(old)})
    outcome, written, _ = golden_script_run(monkeypatch, tmp_path, written,
                                            *[flag for case in newer for flag in ('--case', case)], '--runs', '2')
    assert outcome == 0 and written['made'] == time.strftime('%Y-%m-%d')
    assert set(golden_frames.keys_of(written)) == set(KEYS)


def test_record_build_refuses_another_builds_digest(monkeypatch, tmp_path, capsys):
    """--record-build never writes this build's digest into another build's set: it stops and prints both; the
    set is left as it was."""
    outcome, refs = record_build_run(monkeypatch, tmp_path, 'a' * 64)
    assert 'a' * 64 in outcome and 'b' * 64 in outcome and 'beside' in outcome, outcome
    assert refs['versions'] == {'mpv': 'mpv v1', 'files': 'a' * 64}


@pytest.mark.parametrize('stored_files', ['b' * 64, None], ids=['same digest', 'none recorded'])
def test_record_build_writes_the_same_or_a_first_digest(monkeypatch, tmp_path, stored_files):
    outcome, refs = record_build_run(monkeypatch, tmp_path, stored_files)
    assert outcome == 0 and refs['versions'] == {'mpv': 'mpv v1', 'ffmpeg': 'N-1', 'files': 'b' * 64}


def test_no_option_writes_another_builds_digest_into_a_set(monkeypatch):
    """A new build gets a set of its own: the option that wrote its digest into another build's set is gone."""
    monkeypatch.setattr('sys.argv', ['golden_frames.py', '--record-build', '--force-digest', '--no-lock'])
    with pytest.raises(SystemExit) as stop:
        regenerator().main()
    assert stop.value.code == 2


@pytest.mark.parametrize('runs', ['1', '0'])
def test_a_regeneration_needs_two_runs_and_says_so_before_rendering(monkeypatch, runs):
    """The tolerances are the spread of the repeat runs: --runs 1 stops before rendering anything."""
    script = regenerator()
    monkeypatch.setattr(script, 'render_crops', lambda *a, **k: pytest.fail('rendered'))
    monkeypatch.setattr(script.G, 'mpv_version', lambda: pytest.fail('mpv asked'))
    monkeypatch.setattr('sys.argv', ['golden_frames.py', '--runs', runs, '--no-lock'])
    with pytest.raises(SystemExit) as stop:
        script.main()
    assert stop.value.code == 2


def test_a_full_regeneration_with_a_case_left_out_is_not_a_partial_run(monkeypatch, tmp_path):
    """A case that cannot run on this build is left out (off means off); the run is still a full one: it is not
    held to the stored set's run count and build, and starts the set again (no stale reference stays)."""
    script = regenerator()
    path = tmp_path / 'references.json'
    path.write_text(json.dumps({'mpv': 'mpv v1', 'runs': 5, 'cases': {'d3d11/stale': {}}}), encoding='utf-8')
    left = next(iter(CASES))
    monkeypatch.setattr(script.G, 'mpv_version', lambda: 'mpv v1')
    monkeypatch.setattr(script.G, 'references_for', lambda build, devices, files: (path, tmp_path))
    monkeypatch.setattr(script, 'this_gpu', lambda folder: GPU_A)
    monkeypatch.setattr(script.G, 'files_digest', lambda exe=None: 'b' * 64)
    monkeypatch.setattr(script, 'ROOT', tmp_path)
    monkeypatch.setattr(type(CASES[left]), 'unavailable', lambda self: 'not in this build' if self.name == left else '')

    class Rendering(Exception):
        pass

    def render(*a, **k):
        raise Rendering
    monkeypatch.setattr(script, 'render_crops', render)
    monkeypatch.setattr('sys.argv', ['golden_frames.py', '--runs', '3', '--no-lock'])
    with pytest.raises(Rendering):                   # past the partial run's checks, into the render
        script.main()


def regenerate_on(monkeypatch, tmp_path, devices, *flags, files='b' * 64):
    """scripts/golden_frames.py --no-lock --runs 2 [flags] for the deband case on both APIs, with a build of 'mpv v1'
    whose files digest is ``files``, on the GPU and driver ``devices``, with a stored set of 'mpv v1' ('b' * 64)
    made on GPU_A (golden_tree) and renders made up (mpv is not run): (the stored set's json, its files' bytes
    before the run)."""
    script = regenerator()
    path, before = golden_tree(monkeypatch, tmp_path)
    monkeypatch.setattr(golden_frames, 'KEYS', [('vulkan', 'deband'), ('d3d11', 'deband')])
    monkeypatch.setattr(golden_frames, 'mpv_version', lambda: 'mpv v1')
    monkeypatch.setattr(golden_frames, 'files_digest', lambda exe=None: files)
    monkeypatch.setattr(golden_frames, 'mpv_versions', lambda: {'mpv': 'mpv v1', 'files': files})
    monkeypatch.setattr(script, 'ROOT', tmp_path)
    monkeypatch.setattr(script, 'DEVICES', {})
    monkeypatch.setattr(script, 'this_gpu', lambda folder: script.DEVICES.update(devices) or dict(devices))
    monkeypatch.setattr(script, 'render_crops', lambda spec, api, folder, shader=True, tag='':
                        bytes([9 if shader else 1]) * (2 * CROP * CROP * 3))
    monkeypatch.setattr('sys.argv', ['golden_frames.py', '--runs', '2', '--no-lock', *flags])
    assert script.main() == 0
    return path, before


@pytest.mark.parametrize('flags', [(), ('--api', 'vulkan')], ids=['full', 'partial'])
def test_a_new_driver_is_recorded_beside_the_stored_set_never_over_it(monkeypatch, tmp_path, flags):
    """A regeneration on another driver writes a set of its own (references-<build>-<driver>.json and its
    pictures) and leaves the stored driver's json and pictures byte for byte as they were."""
    path, before = regenerate_on(monkeypatch, tmp_path, GPU_B, *flags)
    assert {p: p.read_bytes() for p in before} == before
    new = tmp_path / 'references-v1-9.0.2.2.json'
    refs = json.loads(new.read_text(encoding='utf-8'))
    assert refs['mpv'] == 'mpv v1' and refs['devices'] == GPU_B
    apis = ('vulkan',) if flags else ('vulkan', 'd3d11')
    assert sorted(refs['cases']) == sorted(f'{api}/deband' for api in apis)
    for api in apis:
        assert from_png(reference_path(api, 'deband', tmp_path / 'v1-9.0.2.2')) == bytes([9]) * (2 * CROP * CROP * 3)
    assert references_for('mpv v1', GPU_B, 'b' * 64) == (new, tmp_path / 'v1-9.0.2.2')
    assert references_for('mpv v1', GPU_A, 'b' * 64) == (path, tmp_path)


@pytest.mark.parametrize('flags', [(), ('--api', 'vulkan')], ids=['full', 'partial'])
def test_a_new_build_with_the_same_version_line_is_recorded_beside_never_over(monkeypatch, tmp_path, flags):
    """Another build with the stored build's version line and driver (other files: a rebuild) writes a set of its
    own and leaves the stored build's json and pictures byte for byte as they were; each build then finds its
    own set."""
    path, before = regenerate_on(monkeypatch, tmp_path, GPU_A, *flags, files='c' * 64)
    assert {p: p.read_bytes() for p in before} == before
    new, pictures = tmp_path / 'references-v1-9.0.1.1.json', tmp_path / 'v1-9.0.1.1'
    refs = json.loads(new.read_text(encoding='utf-8'))
    assert refs['mpv'] == 'mpv v1' and refs['versions']['files'] == 'c' * 64 and refs['devices'] == GPU_A
    assert from_png(reference_path('vulkan', 'deband', pictures)) == bytes([9]) * (2 * CROP * CROP * 3)
    assert references_for('mpv v1', GPU_A, 'c' * 64) == (new, pictures)
    assert references_for('mpv v1', GPU_A, 'b' * 64) == (path, tmp_path)
    assert sorted(p.name for p, _, _ in build_sets('mpv v1')) == ['references-v1-9.0.1.1.json', 'references.json']


def test_a_regeneration_of_the_stored_build_and_driver_rewrites_its_own_set(monkeypatch, tmp_path):
    path, before = regenerate_on(monkeypatch, tmp_path, GPU_A)
    refs = json.loads(path.read_text(encoding='utf-8'))
    assert refs['devices'] == GPU_A and sorted(refs['cases']) == ['d3d11/deband', 'vulkan/deband']
    assert from_png(reference_path('vulkan', 'deband', tmp_path)) == bytes([9]) * (2 * CROP * CROP * 3)
    assert not list(tmp_path.glob('references-*.json'))


def build_skip(references, build, files):
    """The reason to skip a render with the mpv build ``build`` (files digest ``files``) against
    ``references``, naming the regeneration command; '' when they are its."""
    why = same_build(references, build, files)
    return f'{why}: {REGENERATE}{ANOTHER_BUILD if why.startswith("another build") else ""}' if why else ''


@pytest.fixture(scope='module')
def mpv_build():
    """The bundled mpv's build with its reference sets, one per GPU driver ([(json, pictures' folder,
    references)]), and its files digest; a build without one, also another build with a stored build's version
    line (same_build), skips the module before it renders: with a tolerance of 0, a build that rounds
    differently would fail every case."""
    build, files = mpv_version(), files_digest()
    sets = build_sets(build)
    if not sets:
        pytest.skip(f'no references were made with {build} ({references_for(build, {}, files)[0].name}): {REGENERATE}')
    ours = build_sets(build, files)
    if not ours:
        pytest.skip(build_skip(sets[0][2], build, files))
    return build, ours, files


def the_set_of(sets, api, device):
    """(references, pictures' folder) of the set in ``sets`` (mpv_build's) made on ``device`` with ``api``, or
    the reason to skip: no set was made on this GPU and driver (the stored ones' named)."""
    if device is None:
        return None, f'mpv did not say which GPU it rendered on: {REGENERATE}'
    for _, folder, references in sets:
        if same_gpu(references, {api: device}):
            return (references, folder), ''
    made = [(references.get('devices') or {}).get(api) for _, _, references in sets]
    return None, (f"the references were made on {' and '.join(map(str, made))}, this rendered on {device}: "
                  f'{REGENERATE}')


def test_a_render_is_compared_with_the_set_of_its_driver():
    old = {'mpv': 'mpv v1', 'devices': GPU_A}
    new = {'mpv': 'mpv v1', 'devices': GPU_B}
    sets = [(None, 'a', old), (None, 'b', new)]
    assert the_set_of(sets, 'vulkan', GPU_B['vulkan']) == ((new, 'b'), '')
    assert the_set_of(sets, 'd3d11', GPU_A['d3d11']) == ((old, 'a'), '')
    found, why = the_set_of(sets[:1], 'd3d11', GPU_B['d3d11'])
    assert found is None and '9.0.1.1' in why and '9.0.2.2' in why and 'scripts/golden_frames.py' in why, why
    assert the_set_of(sets, 'vulkan', None)[0] is None


def test_the_tier_renders_every_shader_on_both_apis():
    assert TIER <= set(KEYS)
    assert {p for _, case in TIER for p in CASES[case].plugins} == {p for _, case in KEYS for p in CASES[case].plugins}
    assert {api for api, _ in TIER} == {api for api, _ in KEYS}


def test_every_plugin_has_a_golden_frame_of_its_own():
    assert {CASES[case].plugin for _, case in KEYS} - {'chain'} == set(plugin_shaders.PLUGINS)


@pytest.mark.parametrize('case', [name for name, spec in CASES.items() if spec.chain])
def test_a_chain_runs_its_plugins_in_the_players_order(case):
    """config.PIPELINE's order, each plugin once; on Vulkan with the matrix-core variants the player runs
    there (Restore and Double), on Direct3D 11 without."""
    spec = CASES[case]
    order = [config.PIPELINE.index(p) for p in spec.plugins]
    assert order == sorted(set(order)), spec.plugins
    for api in spec.apis:
        cores = {s.plugin for s in spec.stages(api) if s.mma}
        assert cores == ({'restore', 'double'} & set(spec.plugins) if api == 'vulkan' else set()), (api, cores)


def test_the_listed_cases_are_covered():
    """The golden frames: each one's case and form."""
    forms = {name: spec for name, spec in CASES.items()}
    assert forms['chroma'].plugin == 'chroma' and forms['chain-pq'].chain[2].doubled
    assert {forms[n].preset for n in ('double-stream', 'double-stream-mma', 'double-max-mma')} == {'streamed', 'max'}
    assert forms['double-stream-compressed'].preset == 'streamed:compressed'
    assert forms['double-stream-pq'].preset == 'streamed:detail' and forms['double-stream-pq'].trc == 'pq'
    assert forms['chain-pq-dither'].chain[-1] == golden_frames.Stage('dither', '10') and forms['chain-pq-dither'].depth == 16
    assert forms['restore-pq'].trc == 'pq' and forms['restore-pq'].bits == 10 and forms['restore-luma'].luma_only
    assert {forms[n].trc for n in ('downscale-pq', 'downscale-hlg')} == {'pq', 'hlg'}
    assert {forms[n].trc for n in ('chain-pq', 'chain-hlg')} == {'pq', 'hlg'}
    w, h = forms['chain-odd'].source
    assert w % 2 and h % 2 and len(forms['chain-odd'].chain) >= 8
    assert forms['motion'].steps and forms['denoise-after'].after
    assert all(forms[f'denoise-{s}-temporal'].steps for s in ('medium', 'strong'))
    assert forms['deband-compressed'].preset == 'compressed' and forms['deband-10bit'].bits == 10
    assert forms['dither-10bit'].preset == '10' and forms['dither-10bit'].depth == 16
    # 32-bit float output stages exactly where Dither runs at 10 bits, as the player sets them
    assert {n for n, c in CASES.items() if c.float32} == {
        n for n, c in CASES.items() if any(s.plugin == 'dither' and s.preset == '10' for s in c.stages())}
    assert forms['sharpen-sdr-pq'].output == 'pq' and forms['sharpen-sdr-pq'].trc == 'sdr'


def test_a_difference_of_crops_of_another_size_says_so():
    assert difference(bytes([10, 20, 30]), bytes([10, 25, 30])) == {'max': 5, 'mean': 1.6667, 'pixels': 1}
    for a, b in ((b'', b''), (bytes(3), bytes(6))):
        with pytest.raises(ValueError, match='the crops differ in size'):
            difference(a, b)


@pytest.mark.integration
@pytest.mark.parametrize('api,case', RENDERED)
def test_the_shader_renders_its_reference(api, case, mpv_build, tmp_path):
    build, sets, files = mpv_build
    spec = CASES[case]
    why = spec.unavailable()
    if why:                 # off means off: nothing else is compared in its place
        pytest.skip(why)
    shot, result = render(spec, api, tmp_path)
    found, why = the_set_of(sets, api, result.get('device'))
    if why:
        pytest.skip(why)
    references, folder = found
    why = same_setup(references, api, result.get('device'), build, files)
    if why:
        pytest.skip(f'{why}: {REGENERATE}')
    entry = references['cases'].get(f'{api}/{case}')
    if entry is None:       # a set made before the case was added (Case.since), or in parts and not yet whole
        older = spec.since > (references.get('made') or '')
        pytest.skip(f'the set holds no reference for {api}/{case}{" (made before the case was added)" if older else ""}'
                    f': {REGENERATE}')
    seen = [p.get('desc', '') for stage in ('fresh', 'redraw') for p in (result.get('vo-passes') or {}).get(stage, [])]
    assert result.get('passes-seen'), f"{'+'.join(spec.plugins)} did not run ({result.get('reason')}): {seen}"
    for plugin in spec.plugins:
        assert any(plugin_shaders.is_pass(plugin, d) for d in seen), (plugin, seen)
    context = result.get('current-gpu-context') or ''
    assert ('vk' in context) == (api == 'vulkan'), context
    assert result.get('reason') == 'passes' and result.get('shot'), (
        f"no picture: {result.get('reason')}, {result.get('shot-error')}, first frame {result.get('first-frame')}")
    now = crops(spec, shot)
    assert now is not None, result
    diff = difference(now, from_png(reference_path(api, case, folder), spec.depth), spec.depth)
    tolerance = entry['tolerance']
    assert diff['max'] <= tolerance['max'] and diff['mean'] <= tolerance['mean'], (
        f'{api}/{case} differs from its reference by {diff} (tolerance {tolerance}, '
        f"the shader's own effect {entry['effect']}) on the references' GPU, driver and mpv build. "
        f'If the change is meant, {REGENERATE}')


def dither_pictures(api, folder, starts=1, shots=2, phase=golden_frames.DITHER_PHASE):
    """[[digest of the crops of each picture] a start]: the dither case, `shots` pictures a start (each rendered
    again), `starts` starts, Dither's pattern at `phase` (None: as shipped)."""
    from luxacris import mpv_probe
    spec, out = CASES['dither'], []
    for start in range(starts):
        (folder / f'start-{start}').mkdir()
        shot, result = render(spec, api, folder / f'start-{start}', shots=shots, phase=phase)
        assert result.get('reason') == 'passes' and result.get('shot'), (
            f"no picture: {result.get('reason')}, {result.get('shot-error')}")
        assert result.get('shots-saved') == shots, (result.get('shots-saved'), result.get('shots-errors'))
        out.append([digest(crops(spec, path)) for path in mpv_probe.shot_paths(shot, shots)])
    return out


@pytest.mark.integration
@pytest.mark.parametrize('api', ['vulkan', pytest.param('d3d11', marks=pytest.mark.release)])
def test_dither_gives_one_picture_from_start_to_start_at_a_fixed_phase(api, tmp_path):
    """With its pattern at one orientation Dither's picture is the same in every start and every render: three
    starts, two pictures each, one picture. Its golden frames alternated by the phase alone (a redraw more
    before the screenshot turns the pattern on); anything else that changed between starts (a calibration read
    before it is written, memory another start left) would show here."""
    pictures = dither_pictures(api, tmp_path, starts=3, shots=2)
    assert len({d for start in pictures for d in start}) == 1, pictures


@pytest.mark.integration
@pytest.mark.parametrize('api', ['vulkan', pytest.param('d3d11', marks=pytest.mark.release)])
def test_dither_as_shipped_turns_its_pattern_with_every_render(api, tmp_path):
    """As shipped (no fixed phase) the pattern turns with every render of the paused frame, a screenshot's too:
    each picture differs from the one before it, and eight in a row take more than four of the 8 orientations
    (libplacebo's `frame` counts the passes the file runs, two a render, the calibration's and the diffusion's:
    read whole it gave four). A redraw of mpv's own between two screenshots skips one."""
    pictures, = dither_pictures(api, tmp_path, shots=8, phase=None)
    assert all(a != b for a, b in zip(pictures, pictures[1:])), pictures
    assert 4 < len(set(pictures)) <= 8, pictures
