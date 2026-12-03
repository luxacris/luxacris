# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The player reads what the programs it starts print (mpv's, yt-dlp's and Deno's --version) in the encoding
they write, UTF-8, with any byte it cannot read replaced: never in Windows' ANSI code page, which shows mpv's
© as two characters and stops at a byte it has no character for (the Cyrillic En of a user's folder, D0 9D)."""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STARTERS = {'run', 'Popen', 'check_output', 'check_call', 'call'}
TEXT_ONLY = {'getoutput', 'getstatusoutput'}                     # these always decode


def _off(node):
    """A keyword's value that leaves text mode off: a constant False, None, 0 or ''."""
    return isinstance(node, ast.Constant) and not node.value


def _text(name, value):
    return isinstance(value, ast.Constant) and isinstance(value.value, str) and (
        value.value.lower().replace('_', '').replace('-', '') == 'utf8' if name == 'encoding'
        else value.value != 'strict')


def text_reads(tree):
    """[(line, what is wrong)] of the subprocess calls in ``tree`` that hand over the child's output as text
    (text or universal_newlines not off, encoding or errors given, getoutput) without encoding='utf-8' and an
    errors handler other than 'strict'."""
    modules = {alias.asname or alias.name for node in ast.walk(tree) if isinstance(node, ast.Import)
               for alias in node.names if alias.name == 'subprocess'}
    imported = {alias.asname or alias.name: alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                and node.module == 'subprocess' for alias in node.names if alias.name in STARTERS | TEXT_ONLY}
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in modules:
            starter = func.attr
        elif isinstance(func, ast.Name):
            starter = imported.get(func.id)
        else:
            continue
        if starter not in STARTERS | TEXT_ONLY:
            continue
        keywords = {keyword.arg: keyword.value for keyword in node.keywords if keyword.arg}
        text = (starter in TEXT_ONLY or 'encoding' in keywords or 'errors' in keywords
                or any(name in keywords and not _off(keywords[name]) for name in ('text', 'universal_newlines')))
        wrong = [name for name in ('encoding', 'errors') if not _text(name, keywords.get(name))]
        if text and wrong:
            found.append((node.lineno, ' and '.join(wrong)))
    return found


def test_every_childs_output_the_player_reads_as_text_names_its_encoding():
    places = [f"{path.relative_to(ROOT)}:{line}: {what} (encoding='utf-8', errors not 'strict')"
              for path in sorted((ROOT / 'luxacris').rglob('*.py'))
              for line, what in text_reads(ast.parse(path.read_text(encoding='utf-8'), str(path)))]
    assert not places, places


@pytest.mark.parametrize('source, found', [
    ("import subprocess\nsubprocess.run(['x'], capture_output=True, text=True)", [(2, 'encoding and errors')]),
    ("import subprocess\nsubprocess.Popen(['x'], universal_newlines=True, encoding='utf-8')", [(2, 'errors')]),
    ("from subprocess import check_output as out\nout(['x'], text=True, errors='replace')", [(2, 'encoding')]),
    ("import subprocess\ndef f():\n    if True:\n        subprocess.check_output(['x'], text=True)",
     [(4, 'encoding and errors')]),
    ("import subprocess as sp\nsp.run(['x'], text=True)", [(2, 'encoding and errors')]),
    ("import subprocess\nsubprocess.run(['x'], text=1)", [(2, 'encoding and errors')]),
    ("import subprocess\nsubprocess.run(['x'], text=wanted)", [(2, 'encoding and errors')]),
    ("import subprocess\nsubprocess.run(['x'], capture_output=True, errors='replace')", [(2, 'encoding')]),
    ("import subprocess\nsubprocess.run(['x'], encoding='utf-8')", [(2, 'errors')]),
    ("import subprocess\nsubprocess.run(['x'], encoding=None, errors='replace')", [(2, 'encoding')]),
    ("import subprocess\nsubprocess.run(['x'], encoding='cp1252', errors='replace')", [(2, 'encoding')]),
    ("import subprocess\nsubprocess.run(['x'], encoding='utf-8', errors='strict')", [(2, 'errors')]),
    ("import subprocess\nsubprocess.getoutput('x')", [(2, 'encoding and errors')]),
    ("from subprocess import getstatusoutput\ngetstatusoutput('x')", [(2, 'encoding and errors')]),
    ("import subprocess\nsubprocess.run(['x'], text=True, encoding='utf-8', errors='replace')", []),
    ("import subprocess\nsubprocess.run(['x'], text=True, encoding='UTF8', errors='backslashreplace')", []),
    ("import subprocess\nsubprocess.run(['x'], capture_output=True)", []),          # bytes: nothing decoded
    ("import subprocess\nsubprocess.run(['x'], text=False)", []),
    ("import subprocess\nsubprocess.run(['x'], universal_newlines=None)", []),
    ("import other as subprocess\nsubprocess.run(['x'], text=True)", []),            # not the subprocess module
])
def test_the_guard_sees_each_form(source, found):
    assert text_reads(ast.parse(source)) == found
