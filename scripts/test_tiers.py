# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Run the test tiers with one command (docs/dev/testing.md, "Tiers").

    python scripts/test_tiers.py                                # routine suite (pytest-xdist workers)
    python scripts/test_tiers.py --integration                  # routine, then the real-GPU tier
    python scripts/test_tiers.py --integration --no-routine     # only the real-GPU tier
    python scripts/test_tiers.py --integration --impact main..HEAD   # the GPU files a change needs
    python scripts/test_tiers.py --torch-none --integration --hidden-desktop --impact main..HEAD   # all a change picks
    python scripts/test_tiers.py --hidden-desktop               # also the hidden-desktop tier
    python scripts/test_tiers.py --integration --release        # also the tests marked release (full sets),
                                                                # on the mpv the installer ships
    python scripts/test_tiers.py --integration -- --durations=50     # arguments after -- go to every pytest

The real-GPU tier runs in two passes: the tests that may share the GPU on LUXACRIS_INTEGRATION_WORKERS
pytest-xdist workers (default 3; 0 runs everything in one process), then the tests marked serial
(timing, frame pacing, real locks, a GPU of their own) in one process. The hidden-desktop tier runs
in one process. The script takes its locks itself, per pass: the routine passes wait for the test-suite
lock (one routine suite on the machine at a time, class gate; LUXACRIS_TESTS_LOCK moves it), each GPU and
hidden-desktop pass runs under scripts/locked_run.py as class gate (the GPU lock and the player pause).
Run it under the foreground watcher (docs/dev/testing.md), not under locked_run: there the routine
passes would hold the GPU lock too. --torch-none adds a second routine pass without the
torch Python (LUXACRIS_TORCH_PY=none), in the same turn. --release tests the mpv the installer ships, the
player's own build in the main checkout's .tools/mpv-patched (INSTALLER.md, "The player's mpv build"), unless
LUXACRIS_MPV names another; without that build it stops. Every pass runs the player's build: tests/conftest.py
pins LUXACRIS_MPV to the checkout's .tools/mpv-patched where the caller sets none. A --release run also gives every pass -rs (each skip's reason in the log), then prints the skips of each pass by reason, with
counts, and fails when a test marked release (or a module skipped before its tests were collected) skipped
for a reason that names none of the known opt-ins (OPT_INS; docs/dev/release.md). Exit status: 0 when every
pass passed.
"""
import argparse
from collections import Counter
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import test_impact  # noqa: E402
from jobs import gpulock  # noqa: E402

# Opt-in switches a pass must not inherit from the caller's shell.
TIER_FLAGS = ('LUXACRIS_INTEGRATION', 'LUXACRIS_HIDDEN_DESKTOP_TESTS', 'LUXACRIS_FOREGROUND_TESTS', 'LUXACRIS_GPU_MATRIX',
              'LUXACRIS_REFRESH_TESTS', 'LUXACRIS_SHELL_TESTS', 'LUXACRIS_ONLINE', 'LUXACRIS_ON_HIDDEN_DESKTOP', 'LUXACRIS_RELEASE_TESTS')

# The opt-in switches a --release run does not set (docs/dev/release.md, "Known opt-ins"): a test marked
# release may skip naming one of them. Any other skip of a release test fails the run (release_skips).
OPT_INS = ('LUXACRIS_REFRESH_TESTS', 'LUXACRIS_SHELL_TESTS', 'LUXACRIS_FOREGROUND_TESTS', 'LUXACRIS_GPU_MATRIX',
           'LUXACRIS_ONLINE', 'LUXACRIS_BD_SAMPLE')

# One routine suite at a time on the machine: parallel suites each take many times longer than one
# alone. Shared by every checkout, like the GPU lock.
TESTS_LOCK = gpulock._locked_run().lock_path('tests', create=True)     # where: docs/dev/testing.md, "The locks"


def shipped_mpv(root=ROOT):
    """The mpv.exe the installer ships (scripts/build_installer.py RUNTIMES['mpv']'s folder in the main
    checkout's .tools: another worktree of the clone has none of its own)."""
    common = subprocess.run(['git', '-C', str(root), 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                            capture_output=True, text=True, check=True).stdout.strip()
    return Path(common).parent / '.tools' / 'mpv-patched' / 'mpv.exe'


@contextlib.contextmanager
def routine_turn(name):
    """Hold the test-suite lock (class gate, first come, first served) for the routine passes. They run while a
    player is in front (no GPU work of their own beyond off-screen windows), but not within 10 min of a display-
    driver timeout (wait_reset). Their results do not come from
    the GPU, so a timeout during them is no failure of theirs (reset_fails=False); the GPU passes run under
    locked_run, which stops a pass that was on the GPU at one."""
    with gpulock.gpu_lock(f'routine {name}', poll=2.0, wait_player=False, wait_reset=True, reset_fails=False,
                          lock=TESTS_LOCK, cls='gate'):
        yield


def gpu_guard(name):
    """The command prefix that queues a GPU pass for the GPU lock (locked_run, class gate, with the player
    pause); none when a process this one runs under already holds it (an older gate command)."""
    if gpulock.held_by_ancestor():
        return []
    return [sys.executable, str(ROOT / 'scripts' / 'locked_run.py'), '--class', 'gate',
            'tiers-' + name.replace(' ', '-'), '--']


def run(name, args, env_flags, results, extra, guard=(), empty_ok=False):
    """One pytest pass. empty_ok: a pass that may select nothing (a half of the real-GPU tier: a selection with
    no serial test, or none but serial ones); elsewhere nothing collected (pytest's 5) fails the run."""
    env = {k: v for k, v in os.environ.items() if k not in TIER_FLAGS}
    env.update(env_flags)
    env = {k: v for k, v in env.items() if v is not None}       # None: a switch this pass must not have
    command = [*guard, sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', *args, *extra]
    print(f'== {name}: {" ".join(command[len(guard) + 1:])}', flush=True)
    start = time.monotonic()
    code = subprocess.call(command, cwd=ROOT, env=env)
    code = 0 if code == 5 and empty_ok else code     # 5: nothing collected
    results.append((name, code, time.monotonic() - start))


def read_skips(path):
    """(sessions, skips) tests/conftest.py recorded at ``path`` (LUXACRIS_SKIP_RECORD): how many test sessions
    started there (0 when there is no record), and the skips."""
    try:
        lines = Path(path).read_text(encoding='utf-8').splitlines()
    except FileNotFoundError:
        return 0, []
    entries = [json.loads(line) for line in lines if line.strip()]
    return (sum(1 for entry in entries if 'session' in entry),
            [entry for entry in entries if 'session' not in entry])


def accepted_opt_ins(environ=None):
    """The OPT_INS a pass's skip may name: the ones the passes do not have. TIER_FLAGS never reach them (run);
    a LUXACRIS_BD_SAMPLE the caller set does, and then a skip that names it is no opt-in."""
    environ = os.environ if environ is None else environ
    return tuple(name for name in OPT_INS if name in TIER_FLAGS or not environ.get(name))


def release_skips(records, opt_ins=OPT_INS):
    """(Counter of reasons, the records that fail a --release run): a test marked release, or a module skipped
    while collected (release None: its marks are not known), whose reason names no opt-in."""
    reasons = Counter(record['reason'] for record in records)
    failing = [record for record in records if record['release'] is not False
               and not any(name in record['reason'] for name in opt_ins)]
    return reasons, failing


def report_skips(folder, results, passes):
    """Print each recorded pass's skips by reason (most first), then the release skips that fail the run, and
    remove the records. A pass in ``passes`` whose record holds no session start (the check would pass with
    nothing checked) and the release skips each add a failed result."""
    failing, unrecorded, opt_ins = [], [], accepted_opt_ins()
    for name in passes:
        sessions, records = read_skips(Path(folder) / f'{name}.jsonl')
        if not sessions:
            unrecorded.append(name)
            print(f'== skips in {name}: no record (no test session started there)')
            continue
        reasons, failed = release_skips(records, opt_ins)
        failing += failed
        print(f'== skips in {name}: {len(records)}')
        for reason, count in reasons.most_common():
            print(f'   {count:5d}  {reason}')
    shutil.rmtree(folder, ignore_errors=True)
    if unrecorded:
        results.append(('skip records', 1, 0.0))
    if failing:
        print(f'== {len(failing)} release tests skipped for a reason that is no known opt-in ({", ".join(opt_ins)}):')
        for record in failing:
            print(f"   {record['test']}: {record['reason']}")
        results.append(('release tests that skipped', 1, 0.0))
    elif not unrecorded:
        print('== no release test skipped for a reason other than a known opt-in')


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    extra = argv[argv.index('--') + 1:] if '--' in argv else []
    argv = argv[:argv.index('--')] if '--' in argv else argv
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--integration', action='store_true', help='the real-GPU tier (LUXACRIS_INTEGRATION=1)')
    parser.add_argument('--hidden-desktop', action='store_true', help='the hidden-desktop tier')
    parser.add_argument('--no-routine', action='store_true', help='skip the routine suite')
    parser.add_argument('--torch-none', action='store_true',
                        help='run the routine suite a second time without the torch Python (LUXACRIS_TORCH_PY=none)')
    parser.add_argument('--impact', metavar='RANGE', help='only the GPU test files scripts/test_impact.py picks')
    parser.add_argument('--release', action='store_true',
                        help='also the real-GPU tests marked release (full golden set, full test pack; before a release)')
    args = parser.parse_args(argv)
    gpu = {'LUXACRIS_INTEGRATION': '1', **({'LUXACRIS_RELEASE_TESTS': '1'} if args.release else {})}
    hidden_env = {'LUXACRIS_HIDDEN_DESKTOP_TESTS': '1'}
    skips = Path(tempfile.mkdtemp(prefix='luxacris-skips-')) if args.release else None
    recorded = []
    if args.release:
        extra = ['-rs', *extra]

    def record(name):
        """A --release real-GPU or hidden-desktop pass's skip record (tests/conftest.py, LUXACRIS_SKIP_RECORD);
        nothing otherwise. The routine passes have none: every integration test skips there by design."""
        if not skips:
            return {}
        recorded.append(name.replace(' ', '-'))
        return {'LUXACRIS_SKIP_RECORD': str(skips / f'{recorded[-1]}.jsonl')}
    if args.release and not os.environ.get('LUXACRIS_MPV'):
        mpv = shipped_mpv()
        if not mpv.is_file():
            print(f'--release tests the mpv the installer ships, and {mpv} is missing: build it '
                  '(INSTALLER.md, "The player\'s mpv build") or set LUXACRIS_MPV', file=sys.stderr)
            return 2
        gpu['LUXACRIS_MPV'] = hidden_env['LUXACRIS_MPV'] = str(mpv)
        print(f'== --release: LUXACRIS_MPV={mpv}', flush=True)
    integration, hidden = test_impact.tier_files()
    if args.impact:
        picked, _ = test_impact.select(test_impact.changed(args.impact))
        if picked != 'full':
            integration = [n for n in integration if n in picked]
            hidden = [n for n in hidden if n in picked]
        print(f'== impact {args.impact}: ' + ('full tier' if picked == 'full' else
              ', '.join(sorted(picked)) or 'no GPU test files'), flush=True)
    results = []
    if not args.no_routine:
        with routine_turn(ROOT.name):
            run('routine', ['tests'], {}, results, extra)
            if args.torch_none:
                run('routine without the torch Python', ['tests'], {'LUXACRIS_TORCH_PY': 'none'}, results, extra)
    workers = int(os.environ.get('LUXACRIS_INTEGRATION_WORKERS', '3') or 0)
    if args.integration and integration:
        files = [f'tests/{n}' for n in integration]
        if workers > 0:
            run('integration (parallel)', ['-n', str(workers), '-m', 'integration and not serial', *files],
                {**gpu, **record('integration parallel')}, results, extra, gpu_guard('integration parallel'),
                empty_ok=True)
            run('integration (serial)', ['-n', '0', '-m', 'integration and serial', *files],
                {**gpu, **record('integration serial')}, results, extra, gpu_guard('integration serial'),
                empty_ok=True)
        else:
            run('integration', ['-n', '0', '-m', 'integration', *files], {**gpu, **record('integration')}, results,
                extra, gpu_guard('integration'))
    if args.hidden_desktop and hidden:
        run('hidden desktop', ['-n', '0', *[f'tests/{n}' for n in hidden]],
            {**hidden_env, **record('hidden desktop')}, results, extra, gpu_guard('hidden desktop'))
    if skips:
        report_skips(skips, results, recorded)
    print('== summary')
    for name, code, seconds in results:
        said = 'passed' if code == 0 else 'FAILED (5: no tests ran)' if code == 5 else f'FAILED ({code})'
        print(f'   {name}: {said} in {seconds:.0f} s')
    return 0 if all(code == 0 for _, code, _ in results) else 1


if __name__ == '__main__':
    sys.exit(main())
