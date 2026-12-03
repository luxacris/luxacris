# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""scripts/test_tiers.py: which switches each pass gets (docs/dev/testing.md, Tiers)."""
import contextlib
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1] / 'scripts'))   # after tests/: scripts/ has a golden_frames.py too
import test_tiers  # noqa: E402
from jobs import gpulock  # noqa: E402,F401  (test_tiers imports it lazily)


def passes(monkeypatch, *argv, held=False):
    runs, turn = [], []

    @contextlib.contextmanager
    def routine_turn(name):
        turn.append(True)
        yield
        turn.pop()

    monkeypatch.setattr(test_tiers.test_impact, 'tier_files', lambda: (['test_a_mpv.py'], ['test_b_desktop.py']))
    monkeypatch.setattr(test_tiers, 'routine_turn', routine_turn)
    # --release: no skip folder of its own (the passes do not run), no report
    monkeypatch.setattr(test_tiers.tempfile, 'mkdtemp', lambda prefix='': 'unused')
    monkeypatch.setattr(test_tiers, 'report_skips', lambda folder, results, passes: None)
    monkeypatch.setattr(test_tiers.gpulock, 'held_by_ancestor', lambda lock=None: held)
    monkeypatch.setattr(test_tiers, 'run', lambda name, args, env, results, extra, guard=(), empty_ok=False:
                        runs.append((name, {**env, 'turn': bool(turn), 'guard': list(guard), 'empty_ok': empty_ok})))
    test_tiers.main(list(argv))
    return dict(runs)


def test_release_adds_the_full_matrices_to_the_real_gpu_passes(monkeypatch, tmp_path):
    shipped = tmp_path / 'mpv-patched' / 'mpv.exe'
    shipped.parent.mkdir()
    shipped.write_bytes(b'')
    monkeypatch.setattr(test_tiers, 'shipped_mpv', lambda root=None: shipped)
    monkeypatch.delenv('LUXACRIS_MPV', raising=False)
    runs = passes(monkeypatch, '--integration', '--hidden-desktop', '--release')
    gpu = ('integration (parallel)', 'integration (serial)')
    assert set(runs) == {'routine', *gpu, 'hidden desktop'}
    assert all(runs[name].get('LUXACRIS_RELEASE_TESTS') == '1' for name in gpu), runs
    # the release tests run on the mpv the installer ships, not the checkout's stock build
    assert all(runs[name].get('LUXACRIS_MPV') == str(shipped) for name in (*gpu, 'hidden desktop')), runs
    assert 'LUXACRIS_MPV' not in runs['routine']


def test_release_keeps_an_mpv_named_by_hand_and_stops_without_the_shipped_one(monkeypatch, tmp_path):
    monkeypatch.setattr(test_tiers, 'shipped_mpv', lambda root=None: tmp_path / 'missing' / 'mpv.exe')
    monkeypatch.setenv('LUXACRIS_MPV', str(tmp_path / 'other' / 'mpv.exe'))
    runs = passes(monkeypatch, '--integration', '--release')
    assert 'LUXACRIS_MPV' not in runs['integration (parallel)']     # the caller's own, inherited by run()
    monkeypatch.delenv('LUXACRIS_MPV')
    assert passes(monkeypatch, '--integration', '--release') == {}


def test_without_release_no_pass_gets_the_full_matrices(monkeypatch):
    runs = passes(monkeypatch, '--integration', '--hidden-desktop')
    assert not any('LUXACRIS_RELEASE_TESTS' in env for env in runs.values()), runs
    assert 'LUXACRIS_RELEASE_TESTS' in test_tiers.TIER_FLAGS     # nor from the caller's shell (run drops it)


def test_routine_passes_wait_for_the_test_suite_lock_and_gpu_passes_for_the_gpu_lock(monkeypatch):
    runs = passes(monkeypatch, '--torch-none', '--integration', '--hidden-desktop')
    routine = ('routine', 'routine without the torch Python')
    assert all(runs[name]['turn'] and runs[name]['guard'] == [] for name in routine), runs
    assert runs['routine without the torch Python'].get('LUXACRIS_TORCH_PY') == 'none'
    assert 'LUXACRIS_TORCH_PY' not in runs['routine']
    for name in ('integration (parallel)', 'integration (serial)', 'hidden desktop'):
        assert not runs[name]['turn'], name
        guard = runs[name]['guard']
        assert guard[1].endswith('locked_run.py') and guard[2:4] == ['--class', 'gate'] and guard[-1] == '--', guard


def test_under_a_gpu_lock_holder_the_gpu_passes_take_no_second_lock(monkeypatch):
    runs = passes(monkeypatch, '--no-routine', '--integration', held=True)
    assert all(env['guard'] == [] for env in runs.values()), runs


def test_without_torch_none_the_routine_suite_runs_once(monkeypatch):
    assert set(passes(monkeypatch)) == {'routine'}



def test_release_passes_list_each_skip_and_record_it_and_other_runs_do_not(monkeypatch, tmp_path):
    """--release: every pass gets -rs; each real-GPU and hidden-desktop pass a skip record of its own, the routine
    passes none (every integration test skips there by design); without --release neither."""
    monkeypatch.setenv('LUXACRIS_MPV', str(tmp_path / 'mpv.exe'))
    monkeypatch.setattr(test_tiers.tempfile, 'mkdtemp', lambda prefix='': str(tmp_path / 'skips'))
    seen = {}
    monkeypatch.setattr(test_tiers, 'report_skips',
                        lambda folder, results, passes: seen.setdefault('report', (folder, list(passes))))

    @contextlib.contextmanager
    def routine_turn(name):
        yield

    def run(name, args, env, results, extra, guard=(), empty_ok=False):
        seen[name] = (env.get('LUXACRIS_SKIP_RECORD'), list(extra))
    monkeypatch.setattr(test_tiers, 'run', run)
    monkeypatch.setattr(test_tiers, 'routine_turn', routine_turn)
    monkeypatch.setattr(test_tiers.test_impact, 'tier_files', lambda: (['test_a_mpv.py'], ['test_b_desktop.py']))
    monkeypatch.setattr(test_tiers.gpulock, 'held_by_ancestor', lambda lock=None: True)
    test_tiers.main(['--integration', '--hidden-desktop', '--release', '--torch-none', '--', '-x'])
    slugs = ['integration-parallel', 'integration-serial', 'hidden-desktop']
    assert seen['report'] == (tmp_path / 'skips', slugs)
    assert seen['routine'] == seen['routine without the torch Python'] == (None, ['-rs', '-x'])
    for name, slug in zip(('integration (parallel)', 'integration (serial)', 'hidden desktop'), slugs):
        assert seen[name] == (str(tmp_path / 'skips' / f'{slug}.jsonl'), ['-rs', '-x']), name
    seen.clear()
    test_tiers.main(['--integration', '--no-routine'])
    assert 'report' not in seen and seen['integration (serial)'] == (None, [])


def test_the_documented_release_command_with_the_routine_pass_checks_only_the_gpu_and_desktop_records(
        monkeypatch, tmp_path, capsys):
    """main(['--integration', '--release']) with the routine pass, the passes run as conftest records them: the
    routine pass's integration skips (release ones too) are no failure, the GPU passes' records are checked."""
    import json
    monkeypatch.setenv('LUXACRIS_MPV', str(tmp_path / 'mpv.exe'))
    monkeypatch.setattr(test_tiers.tempfile, 'mkdtemp', lambda prefix='': str(tmp_path / 'skips'))
    (tmp_path / 'skips').mkdir()

    @contextlib.contextmanager
    def routine_turn(name):
        yield

    def run(name, args, env, results, extra, guard=(), empty_ok=False):
        path = env.get('LUXACRIS_SKIP_RECORD')
        if name == 'routine':
            assert path is None
        else:
            lines = [{'session': 1}, {'test': f'{name}::t', 'reason': 'needs LUXACRIS_REFRESH_TESTS=1', 'release': True}]
            Path(path).write_text(''.join(json.dumps(line) + '\n' for line in lines), encoding='utf-8')
        results.append((name, 0, 0.0))
    monkeypatch.setattr(test_tiers, 'run', run)
    monkeypatch.setattr(test_tiers, 'routine_turn', routine_turn)
    monkeypatch.setattr(test_tiers.test_impact, 'tier_files', lambda: (['test_a_mpv.py'], []))
    monkeypatch.setattr(test_tiers.gpulock, 'held_by_ancestor', lambda lock=None: True)
    assert test_tiers.main(['--integration', '--release']) == 0
    out = capsys.readouterr().out
    assert 'no release test skipped' in out and 'skips in routine' not in out
    assert not (tmp_path / 'skips').exists()            # the records are removed after the report


def write_record(path, *entries, session=True):
    import json
    lines = ([{'session': 1}] if session else []) + list(entries)
    path.write_text(''.join(json.dumps(line) + '\n' for line in lines), encoding='utf-8')


def test_a_release_test_skipped_for_no_opt_in_fails_the_run_and_every_skip_is_counted(tmp_path, capsys, monkeypatch):
    """The summary counts each pass's skips by reason; a release test (or a module skipped while collected,
    whose marks are not known) that skipped naming no known opt-in fails the run with its name."""
    monkeypatch.delenv('LUXACRIS_BD_SAMPLE', raising=False)
    folder = tmp_path / 'skips'
    folder.mkdir()
    records = [{'test': 't.py::a', 'reason': 'needs LUXACRIS_REFRESH_TESTS=1', 'release': True},
               {'test': 't.py::b', 'reason': 'no test media index', 'release': False},
               {'test': 't.py::c', 'reason': 'no test media index', 'release': False},
               {'test': 't.py::d', 'reason': 'no test media index', 'release': True},
               {'test': 'u.py', 'reason': 'no ReShade', 'release': None}]
    write_record(folder / 'integration-serial.jsonl', *records)
    reasons, failing = test_tiers.release_skips(records)
    assert reasons == {'no test media index': 3, 'needs LUXACRIS_REFRESH_TESTS=1': 1, 'no ReShade': 1}
    assert [r['test'] for r in failing] == ['t.py::d', 'u.py']
    results = []
    test_tiers.report_skips(folder, results, ['integration-serial'])
    out = capsys.readouterr().out
    assert '== skips in integration-serial: 5' in out and '      3  no test media index' in out
    assert 't.py::d: no test media index' in out and 'u.py: no ReShade' in out and 't.py::a' not in out
    assert results == [('release tests that skipped', 1, 0.0)] and not folder.exists()
    folder.mkdir()
    write_record(folder / 'integration-serial.jsonl', records[0])
    results = []
    test_tiers.report_skips(folder, results, ['integration-serial'])
    assert results == [] and 'no release test skipped' in capsys.readouterr().out
    assert test_tiers.read_skips(folder / 'none.jsonl') == (0, [])


def test_a_pass_that_left_no_session_line_fails_the_check(tmp_path, capsys):
    """The guard cannot pass with nothing checked: a pass whose record is missing, or holds no session start,
    fails the run."""
    folder = tmp_path / 'skips'
    folder.mkdir()
    write_record(folder / 'integration-parallel.jsonl')                  # a session, no skips: fine
    write_record(folder / 'integration-serial.jsonl', session=False)     # no session line
    results = []
    test_tiers.report_skips(folder, results, ['integration-parallel', 'integration-serial', 'hidden-desktop'])
    out = capsys.readouterr().out
    assert '== skips in integration-parallel: 0' in out
    assert 'integration-serial: no record' in out and 'hidden-desktop: no record' in out
    assert results == [('skip records', 1, 0.0)] and 'no release test skipped' not in out


def test_a_bd_sample_the_passes_have_is_no_opt_in(monkeypatch):
    """LUXACRIS_BD_SAMPLE reaches the passes (it is no tier switch): set, a skip that names it is not accepted;
    the tier switches never reach them, so theirs always are."""
    record = {'test': 't.py::disc', 'reason': 'Set LUXACRIS_BD_SAMPLE to a Blu-ray folder or .iso', 'release': True}
    assert 'LUXACRIS_BD_SAMPLE' in test_tiers.accepted_opt_ins({})
    assert test_tiers.release_skips([record], test_tiers.accepted_opt_ins({}))[1] == []
    opt_ins = test_tiers.accepted_opt_ins({'LUXACRIS_BD_SAMPLE': 'D:/disc', 'LUXACRIS_REFRESH_TESTS': '1'})
    assert 'LUXACRIS_BD_SAMPLE' not in opt_ins and 'LUXACRIS_REFRESH_TESTS' in opt_ins
    assert test_tiers.release_skips([record], opt_ins)[1] == [record]


def test_a_release_run_renders_the_golden_frames_on_the_players_build_only(monkeypatch, tmp_path):
    """The players run their own build only, so the golden frames render once, in the real-GPU passes: no pass of
    their own on another mpv."""
    monkeypatch.setenv('LUXACRIS_MPV', str(tmp_path / 'mpv.exe'))
    monkeypatch.setattr(test_tiers.tempfile, 'mkdtemp', lambda prefix='': str(tmp_path / 'skips'))
    monkeypatch.setattr(test_tiers, 'report_skips', lambda folder, results, passes: None)
    golden = 'test_golden_frames.py'
    monkeypatch.setattr(test_tiers.test_impact, 'tier_files', lambda: (['test_a_mpv.py', golden], []))
    monkeypatch.setattr(test_tiers.gpulock, 'held_by_ancestor', lambda lock=None: True)
    seen = {}
    monkeypatch.setattr(test_tiers, 'run', lambda name, args, env, results, extra, guard=(), empty_ok=False:
                        seen.__setitem__(name, (args, env)))
    for release in (['--release'], []):
        seen.clear()
        test_tiers.main(['--integration', '--no-routine', *release])
        assert set(seen) == {'integration (parallel)', 'integration (serial)'}, seen
        assert f'tests/{golden}' in seen['integration (parallel)'][0]
        assert 'LUXACRIS_MPV' not in seen['integration (parallel)'][1]     # the caller's, inherited by run()


def test_a_pass_that_ran_no_tests_fails_except_a_half_of_the_real_gpu_tier(monkeypatch, capsys):
    """pytest exits 5 when it collects nothing: `-- -k typo` must not read as passed. Only a half of the real-GPU
    tier (no serial test in the selection, or only serial ones) may be empty."""
    monkeypatch.setattr(test_tiers.subprocess, 'call', lambda *a, **k: 5)
    results = []
    test_tiers.run('routine', ['tests'], {}, results, ['-k', 'typo'])
    test_tiers.run('integration (serial)', ['-m', 'integration and serial'], {}, results, [], empty_ok=True)
    assert [(name, code) for name, code, _ in results] == [('routine', 5), ('integration (serial)', 0)]
    runs = passes(monkeypatch, '--integration')
    assert runs['integration (parallel)']['empty_ok'] and runs['integration (serial)']['empty_ok']
    assert not runs['routine']['empty_ok']
