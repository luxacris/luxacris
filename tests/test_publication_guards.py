# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""scripts/publication_guards.py runs every publication guard: each test file that calls itself a guard in its
first line is in GUARDS, and each name there is a test file."""
import ast
import importlib.util
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def _guards():
    spec = importlib.util.spec_from_file_location('publication_guards', ROOT / 'scripts/publication_guards.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# How a guard's test file names itself in its first line: 'The secrets guard:', 'The old names guard:'
GUARD_NAME = re.compile(r'The (?:[\w-]+ ){1,4}guards?:')


def test_the_guard_name_pattern():
    for line in ('The secrets guard: no', 'The clean-text guards: no', 'The old names guard: no'):
        assert GUARD_NAME.match(line), line
    assert not GUARD_NAME.match('The I/O guard (scripts/io_guard.py): it pauses disk jobs')


def test_every_guard_is_run():
    guards = _guards().GUARDS
    assert all((ROOT / name).is_file() for name in guards), guards
    named = set()
    for path in sorted((ROOT / 'tests').glob('test_*.py')):
        doc = ast.get_docstring(ast.parse(path.read_text(encoding='utf-8'))) or ''
        if GUARD_NAME.match(doc):
            named.add(f'tests/{path.name}')
    assert named and named <= set(guards), sorted(named - set(guards))
    assert 'tests/test_licence.py' in guards and 'tests/test_brand.py' in guards


def test_unknown_arguments_stop():
    import pytest
    with pytest.raises(SystemExit):
        _guards().main(['--histroy'])
