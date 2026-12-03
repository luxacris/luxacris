# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Regenerate the golden-frame references (this machine's sets: tests/golden_frames.py, DATA), deliberately.

    scripts/locked_run.py golden -- python scripts/golden_frames.py [--runs 10] [--inputs [NAME ...]]
    scripts/locked_run.py golden -- python scripts/golden_frames.py --check

Renders every case of tests/golden_frames.py on Vulkan and Direct3D 11 `--runs` times, each in its
own mpv (the runs are interleaved: run 1 of every case, then run 2, ...). The first run is the
reference. Its tolerance is the largest difference of any later run from it (max and mean, in
8-bit codes): 0 when every run was bit-identical. Its effect is the difference the shader makes
(the same frame without it). references.json records both, with the adapter, its driver and the
mpv build. --inputs remakes the stored inputs first (Restore's H.264 and 10-bit HEVC; or only those
named). A case whose plugin is not shipped in this build is left out, said. --check compares one render of
each case with the stored references and writes nothing.

The references are kept per mpv build and GPU driver (tests/golden_frames.py, references_for), a build being
its version line and the digest of its files (golden_frames.files_digest): each run first renders one frame on
each API to learn the GPU and driver (this_gpu), then reads and writes the set of the build it renders with
(LUXACRIS_MPV, else the player's build in .tools/mpv-patched) made on them: references.json when that names them, else
references-<set tag>.json and its pictures, which a first run makes (in parts: --case and --api). The set of
another build (also one with the same version line) or another driver is left as it is: the new one is made
beside it. Each set records the build's versions and the digest of its files (versions;
golden_frames.mpv_versions) and which other sets have the same mpv, FFmpeg and libplacebo versions
(same_versions_as). --record-build rewrites only those in this build's set for this GPU and driver. --check
compares one render of each case with that set; a build or driver without one stops, naming the stored sets.

Run it only after a deliberate change (a shader, the bundled mpv, the driver), under the GPU lock,
and say in the commit why the references changed. docs/dev/testing.md, "Golden frames".
"""
import argparse
import json
import re
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

import golden_frames as G  # noqa: E402

RULE = ('tolerance = the largest difference (max channel and mean, 8-bit codes) of any repeat run from the '
        'reference, measured over `runs` runs in separate mpv processes; 0 when every run was bit-identical')


def held():
    sys.path.insert(0, str(ROOT / 'scripts'))
    try:
        from jobs import gpulock
        return gpulock.held_by_ancestor()
    except Exception:
        return False


DEVICES = {}       # api -> the GPU mpv rendered on ({'name', 'driver'}), from every render's log


def this_gpu(folder):
    """{api: {'name', 'driver'}}: the GPU and driver mpv renders on with each API, from one frame of the
    upscale case without its shader on each (a few seconds). They pick the reference set (references_for), and
    every later render must be on them (render_crops)."""
    for api in G.APIS:
        _, result = G.render(G.CASES['upscale'], api, folder, shader=False, tag='-gpu')
        if result.get('device') is None:
            raise SystemExit(f'{api}: mpv did not say which GPU it rendered on ({result.get("reason")})')
        DEVICES[api] = result['device']
    return dict(DEVICES)


def render_crops(spec, api, folder, shader=True, tag=''):
    # no shader cache, as the tests render: with one, Dither's later runs showed another frame's pattern
    shot, result = G.render(spec, api, folder, shader=shader, tag=tag)
    if shader and not result.get('passes-seen'):
        fresh = [p.get('desc', '') for p in (result.get('vo-passes') or {}).get('fresh', [])]
        raise SystemExit(f'{api}/{spec.name}: {"+".join(spec.plugins)} did not run ({result.get("reason")}): {fresh}')
    device = result.get('device')
    if device is None or DEVICES.setdefault(api, device) != device:
        raise SystemExit(f'{api}/{spec.name}: rendered on {device}, earlier renders on {DEVICES.get(api)}')
    data = G.crops(spec, shot)
    if data is None:
        raise SystemExit(f'{api}/{spec.name}: no picture ({result.get("reason")}, {result.get("output")})')
    return data


def stored_set(build, devices, files):
    """(json, pictures' folder) of the stored set of ``build`` (files digest ``files``) made on ``devices``; stops
    when there is none, naming the stored sets of its version line (their build's digest and devices)."""
    path, pictures = G.references_for(build, devices, files)
    if not path.is_file():
        made = [((references.get('versions') or {}).get('files'), references.get('devices'))
                for _, _, references in G.build_sets(build)]
        raise SystemExit(f'No references of {build} (files digest {files}) on {devices} ({path.name}; the stored '
                         f'sets of this version line were made with {made or "nothing"}): make them first '
                         '(scripts/golden_frames.py)')
    return path, pictures


def same_versions(versions, path):
    """The other stored sets whose mpv version (without its git suffix), FFmpeg and libplacebo are ``versions``'."""
    def key(found):
        return (re.sub(r'-\d+-g[0-9a-f]+$', '', str(found.get('mpv', ''))), found.get('ffmpeg'), found.get('libplacebo'))
    return [other.name for other, _ in G.reference_sets()
            if other != path and other.is_file() and key(G.load_references(other).get('versions') or {}) == key(versions)
            and key(versions)[1:] != (None, None)]


def record_build(path, refs):
    """``refs`` with this build's versions (golden_frames.mpv_versions) and the sets of the same versions. Stops
    when ``refs`` records another digest of the build's files: its pictures are another build's, and a new build
    gets a set of its own (references_for), never another build's."""
    versions = G.mpv_versions()
    stored = (refs.get('versions') or {}).get('files')
    if stored and stored != versions['files']:
        raise SystemExit(f'{path.name} was made with another build of {versions["mpv"]}:\n'
                         f'  stored files digest  {stored}\n  this build\'s digest  {versions["files"]}\n'
                         "Regenerate: this build's references are made beside that set, never in it.")
    refs['versions'] = versions
    refs['same_versions_as'] = same_versions(refs['versions'], path)
    return refs


def check(keys):
    build = G.mpv_version()
    worst = 0
    with tempfile.TemporaryDirectory(prefix='luxacris-golden-') as folder:
        path, pictures = stored_set(build, this_gpu(folder), G.files_digest())
        refs = G.load_references(path)
        print(f'comparing with {path} ({refs["mpv"]}, {refs.get("devices")})', flush=True)
        keys, left_out, missing = G.checked_keys(refs, keys)
        for api, name in left_out:
            print(f'{api:<7}{name:<12} left out, made before the case was added')
        for api, name in missing:
            print(f'{api:<7}{name:<12} FAIL missing: a set made in parts and not finished')
            worst = 1
        for api, name in keys:
            spec, entry = G.CASES[name], refs['cases'][f'{api}/{name}']
            diff = G.difference(render_crops(spec, api, folder),
                                G.from_png(G.reference_path(api, name, pictures), spec.depth), spec.depth)
            ok = diff['max'] <= entry['tolerance']['max'] and diff['mean'] <= entry['tolerance']['mean']
            worst |= not ok
            print(f"{api:<7}{name:<12} {'ok  ' if ok else 'FAIL'} {diff} tolerance {entry['tolerance']}")
    return 1 if worst else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--runs', type=int, default=10)
    parser.add_argument('--inputs', nargs='*', choices=sorted(G.STORED), help='remake the stored inputs first (all, or these)')
    parser.add_argument('--case', action='append', choices=sorted(G.CASES), help='only these cases')
    parser.add_argument('--api', action='append', choices=G.APIS, help='only these APIs')
    parser.add_argument('--check', action='store_true', help='compare with the stored references, write nothing')
    parser.add_argument('--record-build', action='store_true',
                        help="rewrite only the build's versions and the sets of the same versions in its stored set "
                             '(one frame on each API to learn the GPU and driver)')
    parser.add_argument('--no-lock', action='store_true', help='run without the GPU lock (not on the shared PC)')
    args = parser.parse_args()
    if args.runs < 2 and not (args.check or args.record_build):     # before anything renders
        parser.error('--runs must be 2 or more: the tolerances are the spread of the repeat runs')
    if not args.no_lock and not held():
        raise SystemExit('Run this under the GPU lock: scripts/locked_run.py golden -- python scripts/golden_frames.py')
    cases, apis = args.case or list(G.CASES), args.api or list(G.APIS)
    keys = [(api, case) for api, case in G.KEYS if api in apis and case in cases]
    for api, case in list(keys):
        why = G.CASES[case].unavailable()
        if why:                             # off means off: never a reference of something else
            print(f'{api}/{case}: left out, {why}')
            keys.remove((api, case))
    if args.check:
        return check(keys)
    if args.record_build:
        with tempfile.TemporaryDirectory(prefix='luxacris-golden-') as folder:
            path, _ = stored_set(G.mpv_version(), this_gpu(folder), G.files_digest())
        refs = record_build(path, G.load_references(path))
        path.write_text(json.dumps(refs, indent=1) + '\n', encoding='utf-8')
        print(f"wrote the build of {path}: {refs['versions']}, same versions as "
              f"{refs['same_versions_as'] or 'no other set'}")
        return 0
    if args.inputs is not None:
        G.INPUTS.mkdir(parents=True, exist_ok=True)
        for name in args.inputs or sorted(G.STORED):
            G.STORED[name](G.INPUTS / name)
            print(f'remade {name}', flush=True)
    build = G.mpv_version()
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='luxacris-golden-') as folder:
        # The set of this build (version line and files digest) on this GPU and driver: a set of another build or
        # driver is never written, a new build's or driver's set is made beside it (references_for).
        path, pictures = G.references_for(build, this_gpu(folder), G.files_digest())
        # A partial run (--case, --api) adds to (or redoes part of) this build's and driver's set; the first part
        # of a new set starts it. A full run starts the set again: a case left out as unavailable keeps no stale
        # reference.
        partial = bool(args.case or args.api)
        refs = G.load_references(path) if path.is_file() and partial else {'cases': {}}
        if partial and path.is_file() and refs.get('runs') != args.runs:
            raise SystemExit('A partial run must use the --runs of the stored references; regenerate them all')
        print(f'writing {path} ({build}, {DEVICES})', flush=True)
        runs = {}
        for i in range(args.runs):
            for api, case in keys:
                runs.setdefault((api, case), []).append(render_crops(G.CASES[case], api, folder, tag=f'-{i}'))
            print(f'run {i + 1}/{args.runs} done after {time.monotonic() - started:.0f} s', flush=True)
        for api, case in keys:
            spec, results = G.CASES[case], runs[(api, case)]
            reference = results[0]
            diffs = [G.difference(r, reference, spec.depth) for r in results[1:]]
            spread = {'max': max(d['max'] for d in diffs), 'mean': max(d['mean'] for d in diffs),
                      'runs': len(results), 'identical': sum(1 for d in diffs if not d['pixels']) + 1}
            effect = G.difference(reference, render_crops(spec, api, folder, shader=False), spec.depth)
            G.reference_path(api, case, pictures).parent.mkdir(parents=True, exist_ok=True)
            G.to_png(spec, reference, G.reference_path(api, case, pictures))
            assert G.from_png(G.reference_path(api, case, pictures), spec.depth) == reference
            refs['cases'][f'{api}/{case}'] = {
                'tolerance': {'max': spread['max'], 'mean': spread['mean']}, 'spread': spread,
                'effect': {'max': effect['max'], 'mean': effect['mean']}, 'digest': G.digest(reference),
                'window': f'{spec.window[0]}x{spec.window[1]}', 'source': f'{spec.source[0]}x{spec.source[1]}',
                'crops': [list(c) for c in spec.crops]}
            print(f"{api:<7}{case:<12} spread {spread} effect {effect}")
        for case in cases:          # how far the two APIs' references are apart (tested: their pictures, effects)
            if f'd3d11/{case}' in refs['cases'] and f'vulkan/{case}' in refs['cases']:
                depth = G.CASES[case].depth
                refs['cases'][f'd3d11/{case}']['vulkan_difference'] = G.difference(
                    G.from_png(G.reference_path('d3d11', case, pictures), depth),
                    G.from_png(G.reference_path('vulkan', case, pictures), depth), depth)
    refs.pop('adapter', None)
    refs.pop('driver', None)
    refs.update(made=G.set_day(refs, time.strftime('%Y-%m-%d')), devices={**refs.get('devices', {}), **DEVICES},
                mpv=build, runs=args.runs, rule=RULE)
    refs['cases'] = dict(sorted(refs['cases'].items()))
    record_build(path, refs)
    path.write_text(json.dumps(refs, indent=1) + '\n', encoding='utf-8')
    print(f'wrote {path} in {time.monotonic() - started:.0f} s')
    return 0


if __name__ == '__main__':
    sys.exit(main())
