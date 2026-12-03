# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""scripts/tool_check.py: the optional check on the tool calls of dv_remux.py and capture_user_guide.py
(LUXACRIS_TOOL_CHECK, docs/dev/testing.md, the switch table)."""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHECKER = """
from pathlib import Path


class Refused(RuntimeError):
    pass


def check(args):
    if any('forbidden' in str(a) for a in args):
        raise Refused('refused: a forbidden input')
    return args


def refused(path):
    return 'forbidden' in Path(path).name
"""


@pytest.fixture
def tc():
    spec = importlib.util.spec_from_file_location('tool_check_test', ROOT / 'scripts' / 'tool_check.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('folder', [None, ''])
def test_without_the_switch_nothing_is_checked(tc, monkeypatch, folder):
    """A clone with neither switch (or the folder's switch left empty) runs its scripts unchecked."""
    monkeypatch.delenv('LUXACRIS_TOOL_CHECK', raising=False)
    if folder is None:
        monkeypatch.delenv('LUXACRIS_PROTECTED_FOLDER', raising=False)
    else:
        monkeypatch.setenv('LUXACRIS_PROTECTED_FOLDER', folder)
    args = ['ffmpeg', '-i', 'forbidden.mkv']
    assert tc.check(args) is args and tc.refused('forbidden.mkv') is False


def test_a_folder_to_refuse_without_the_check_stops_the_script(tc, monkeypatch, tmp_path):
    """LUXACRIS_PROTECTED_FOLDER alone is refused only through the check: without LUXACRIS_TOOL_CHECK the script stops
    and says so, it never reads the folder without a word."""
    monkeypatch.delenv('LUXACRIS_TOOL_CHECK', raising=False)
    monkeypatch.setenv('LUXACRIS_PROTECTED_FOLDER', str(tmp_path))
    for call in (lambda: tc.check(['ffmpeg', '-i', str(tmp_path / 'a.mkv')]), lambda: tc.refused(tmp_path / 'a.mkv')):
        with pytest.raises(SystemExit, match='LUXACRIS_PROTECTED_FOLDER is set but LUXACRIS_TOOL_CHECK is not'):
            call()


def test_the_switchs_check_decides_and_its_refusal_stops_the_call(tc, monkeypatch, tmp_path):
    checker = tmp_path / 'checker.py'
    checker.write_text(CHECKER, encoding='utf-8')
    monkeypatch.setenv('LUXACRIS_TOOL_CHECK', str(checker))
    args = ['ffmpeg', '-i', 'clip.mkv']
    assert tc.check(args) is args and not tc.refused(tmp_path / 'clip.mkv')
    with pytest.raises(RuntimeError, match='forbidden input'):
        tc.check(['ffmpeg', '-i', 'forbidden.mkv'])
    assert tc.refused(tmp_path / 'forbidden.mkv')


@pytest.mark.parametrize('text', [None, 'def check(args):\n    return args\n'])
def test_a_switch_that_names_no_checker_stops_the_script(tc, monkeypatch, tmp_path, text):
    """Off means off: a check that cannot run is never skipped."""
    checker = tmp_path / 'checker.py'
    if text is not None:
        checker.write_text(text, encoding='utf-8')
    monkeypatch.setenv('LUXACRIS_TOOL_CHECK', str(checker))
    with pytest.raises(SystemExit, match='LUXACRIS_TOOL_CHECK'):
        tc.check(['ffmpeg'])


def test_dv_remux_runs_its_ffmpeg_calls_through_the_check(monkeypatch, tmp_path):
    sys.path.insert(0, str(ROOT / 'scripts'))
    import dv_remux
    checker = tmp_path / 'checker.py'
    checker.write_text(CHECKER, encoding='utf-8')
    monkeypatch.setenv('LUXACRIS_TOOL_CHECK', str(checker))
    monkeypatch.setattr(dv_remux, 'FFMPEG', sys.executable)              # a file: the check comes before the run
    monkeypatch.setattr(dv_remux.subprocess, 'run', lambda *a, **k: pytest.fail('the refused call ran'))
    with pytest.raises(RuntimeError, match='forbidden input'):
        dv_remux.ffmpeg('-i', str(tmp_path / 'forbidden.mkv'), str(tmp_path / 'out.ts'))
