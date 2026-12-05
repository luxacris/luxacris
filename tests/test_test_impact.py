# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""scripts/test_impact.py: which real-GPU and hidden-desktop test files a change picks (docs/dev/testing.md,
"Impact selection")."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import test_impact  # noqa: E402


def test_the_hidden_desktop_tier_is_every_file_that_runs_on_a_hidden_desktop():
    """Found by what the files do (they call tests/hidden_desktop.py's run), not kept by hand, so no file that runs on a
    hidden desktop is left out of --hidden-desktop. test_safety_fixtures.py calls the
    runner only to check it, with commands that make no window (routine, no switch): it stays a routine file."""
    hidden = test_impact.tier_files()[1]
    assert 'test_player_messages_desktop.py' in hidden and 'test_gear_toggle.py' in hidden
    assert test_impact.HIDDEN_RUN.search((ROOT / 'tests' / 'test_safety_fixtures.py').read_text(encoding='utf-8'))
    assert 'test_safety_fixtures.py' not in hidden, 'kept out by name (ROUTINE_RUNNERS), not by its text'
    for name in hidden:
        assert test_impact.HIDDEN_RUN.search((ROOT / 'tests' / name).read_text(encoding='utf-8')), name
    # and the tiers table of docs/dev/testing.md lists the same files
    row = next(line for line in (ROOT / 'docs' / 'dev' / 'testing.md').read_text(encoding='utf-8').splitlines()
               if line.startswith('| Hidden desktop |'))
    assert set(re.findall(r'`(test_\w+\.py)`', row)) == set(hidden)


def test_a_file_runs_on_a_hidden_desktop_when_it_calls_the_runner_not_when_it_imports_a_helper():
    runs = ['from hidden_desktop import run\n', 'from hidden_desktop import desktop_names, run  # x\n',
            'from hidden_desktop import (\n    desktop_names,\n    run,\n)\n',
            'import hidden_desktop\n\nhidden_desktop.run([sys.executable], env=env)\n']
    helpers = ['import hidden_desktop\n\nhidden_desktop.desktop_names()\nhidden_desktop.off_the_input_desktop()\n',
               'from hidden_desktop import desktop_names, off_the_input_desktop\nrun(x)\n',
               'from hidden_desktop import (\n    desktop_names,\n)\nrun(x)\n']
    assert all(test_impact.HIDDEN_RUN.search(text) for text in runs)
    assert not any(test_impact.HIDDEN_RUN.search(text) for text in helpers)


def test_test_data_picks_the_files_that_read_it_and_unknown_data_the_whole_tier():
    picked, why = test_impact.select(['tests/data/golden/inputs/restore.mkv'])
    assert picked != 'full' and 'test_golden_frames.py' in picked, why
    picked, why = test_impact.select(['tests/doubler_nets/dw.json'])
    assert picked != 'full' and 'test_doubler_player.py' in picked, why
    picked, why = test_impact.select(['tests/fixtures/chroma_edges.json'])
    assert picked != 'full' and 'test_chroma_gpu.py' in picked, why
    unread = '/'.join(['tests', 'data', 'unread-' + 'by-any-test.bin'])        # named by no test file, not even this
    assert test_impact.select([unread])[0] == 'full'                              # never a free pass
    assert test_impact.select(['tests/data/old_names.json'])[0] == set()              # a routine test's data


def test_launchers_pick_the_files_that_name_them_and_docs_nothing():
    picked, _ = test_impact.select(['LuxAcris.cmd'])
    assert 'test_launcher_scripts.py' in picked
    assert test_impact.select(['docs/dev/testing.md'])[0] == set()
    assert test_impact.select(['README.md'])[0] == set()


def test_product_modules_keep_their_own_rules(monkeypatch):
    """A product module is no "other file": an unmapped one that no tier file imports picks the whole tier, a
    mapped one its MAP entry and importers, and none of them only the files that happen to name it."""
    import functools
    monkeypatch.setattr(test_impact, 'test_deps', functools.lru_cache(None)(test_impact.test_deps))
    monkeypatch.setattr(test_impact, 'tier_files', functools.lru_cache(None)(test_impact.tier_files))
    assert test_impact.select(['luxacris/no_such_module_yet.py'])[0] == 'full'
    mapped = next(k for k in test_impact.MAP if '*' not in k and (ROOT / k).is_file())
    picked, why = test_impact.select([mapped])
    assert picked != 'full' and set(test_impact.MAP[mapped]) & set(picked), why
    every = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / 'luxacris').glob('*.py'))
    none = [m for m in every if test_impact.select([m])[0] == set()]
    assert not none, f'product modules that pick no real-GPU test: {none[:5]}'


def test_a_base_commit_counts_new_files_not_yet_added(monkeypatch):
    calls = []

    def run(args, **kw):
        calls.append(args)
        out = {'diff': 'luxacris/a.py\n', 'ls-files': 'luxacris/new.py\nluxacris/a.py\n'}[args[1]]
        return type('R', (), {'stdout': out})()
    monkeypatch.setattr(test_impact.subprocess, 'run', run)
    assert test_impact.changed('main') == ['luxacris/a.py', 'luxacris/new.py']
    calls.clear()
    assert test_impact.changed('main..HEAD') == ['luxacris/a.py']       # a range: commits only
    assert [c[1] for c in calls] == ['diff']


def test_extension_changes_pick_the_runnable_local_page_checks():
    assert test_impact.select(['edge-extension/background.js'])[0] == {'test_extension_pages.py'}
    assert test_impact.select(['edge-extension/content.js'])[0] == set()
