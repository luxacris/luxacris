# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""For the declared Python (pyproject.toml, requires-python >= 3.11): every git-tracked .py file is free of four
f-string forms only Python 3.12 and later accept (PEP 701), each inside an f-string's replacement field: a string
that uses the f-string's own quote; a backslash in the expression (an escape in a string, a nested f-string's
text, a line continuation); a comment; and, in a single-quoted f-string, a line break. Other PEP 701 forms are
not checked (format specs nested more than two deep), and a backslash in a format spec (after the field's ':')
is not flagged. The scan reads the tokens the running Python makes (3.12 and later name an f-string's start,
text and end)."""
import io
from pathlib import Path
import subprocess
import sys
import tokenize

import pytest

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(sys.version_info < (3, 12), reason='a Python before 3.12 refuses such a file itself')


def _quote(token_text):
    """The quote a string or f-string token opens with ("'", '"', "'''" or '\"\"\"')."""
    body = token_text.lstrip('rRfFbBuU')
    return body[:3] if body[:3] in ("'''", '"""') else body[:1]


def _clashes(outer, inner):
    """Whether a string opened with `inner` inside an f-string opened with `outer` ends that f-string on 3.11."""
    return inner[0] == outer[0] and (len(outer) == 1 or len(inner) == 3)


def _gap(lines, start, end):
    """The source text between two (line, column) positions."""
    (l0, c0), (l1, c1) = start, end
    if l0 == l1:
        return lines[l0 - 1][c0:c1]
    return lines[l0 - 1][c0:] + ''.join(lines[l0:l1 - 1]) + lines[l1 - 1][:c1]


def three_twelve_only(text):
    """(line, column, what) of each f-string form only Python 3.12 and later read: what is 'quote', 'backslash',
    'comment' or 'line break'."""
    lines = text.splitlines(keepends=True)
    found, stack = [], []       # stack: per open f-string [quote, fields]; a field is [mode, bracket depth]
    previous = (1, 0)
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if stack:
            # In an expression of some enclosing f-string (the open field's mode); a field's spec is text.
            in_expr = any(fields and fields[-1][0] == 'expr' for _, fields in stack)
            if in_expr and token.type == tokenize.COMMENT:
                found.append((*token.start, 'comment'))
            elif in_expr and ('\\' in token.string or '\\' in _gap(lines, previous, token.start)):
                found.append((*token.start, 'backslash'))
            if any(len(quote) == 1 and fields for quote, fields in stack) and (
                    token.start[0] > previous[0] or token.end[0] > token.start[0]):
                found.append((*token.start, 'line break'))
            if token.type in (tokenize.STRING, tokenize.FSTRING_START) and any(
                    fields and _clashes(quote, _quote(token.string)) for quote, fields in stack):
                found.append((*token.start, 'quote'))
        if token.type == tokenize.FSTRING_START:
            stack.append([_quote(token.string), []])
        elif token.type == tokenize.FSTRING_END:
            stack.pop()
        elif token.type == tokenize.OP and stack:
            fields = stack[-1][1]
            if not fields or fields[-1][0] == 'spec':
                if token.string == '{':
                    fields.append(['expr', 0])
                elif token.string == '}' and fields:
                    fields.pop()
            elif token.string in '([{':
                fields[-1][1] += 1
            elif token.string in ')]}':
                if fields[-1][1] == 0:
                    fields.pop()
                else:
                    fields[-1][1] -= 1
            elif token.string == ':' and fields[-1][1] == 0:
                fields[-1][0] = 'spec'
        previous = token.end
    # One finding a place: a token may show two forms (its line break and its backslash).
    return list(dict.fromkeys(found))


def test_the_scan_sees_each_form_only_3_12_reads():
    assert three_twelve_only("x = f'{a or f'b'}'\n") == [(1, 12, 'quote')]
    assert three_twelve_only("x = f'{d['k']}'\n") == [(1, 9, 'quote')]
    assert three_twelve_only("x = f'{\"\\n\".join(a)}'\n") == [(1, 7, 'backslash')]
    assert three_twelve_only("x = f'{f\"a\\tb\"}'\n") == [(1, 9, 'backslash')]
    assert three_twelve_only("x = f'''{a + \\\nb}'''\n") == [(2, 0, 'backslash')]
    assert three_twelve_only("x = f'''{a  # why\n}'''\n") == [(1, 12, 'comment')]
    assert three_twelve_only("x = f'{a\n+ b}'\n") == [(2, 0, 'line break')]
    assert three_twelve_only("x = f\"{\"\"\"a\nb\"\"\"}\"\n") == [(1, 7, 'line break'), (1, 7, 'quote')]
    # What 3.11 reads: other quotes, a backslash in the text or the spec, a line break in a triple-quoted one, a
    # dict and a spec's own field
    for text in ('x = f"{a or f\'b\'}" + f\'\'\'{d[\'k\']}\'\'\'\n', "x = f'a\\n{b}\\t'\n", "x = f'{a:\\n>3}'\n",
                 "x = f'''{a\n+ b}'''\n", "x = f'ab\\\ncd{a}'\n", "x = f'{ {1: 2}[1]:>{w}}' # a comment\n",
                 "x = (f'{a}'\n     f'{b}')\n", "x = f'{a!r:>{w}} {b=}'\n"):
        assert three_twelve_only(text) == [], text


def tracked_python():
    try:
        out = subprocess.run(['git', 'ls-files', '-z', '--', '*.py'], cwd=ROOT, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError) as error:
        pytest.skip(f'no git list of the tracked files ({error})')
    return [ROOT / name for name in out.stdout.decode('utf-8').split('\0') if name and (ROOT / name).is_file()]


def test_no_f_string_needs_3_12():
    files = tracked_python()
    folders = {path.relative_to(ROOT).parts[0] for path in files}
    assert {'luxacris', 'scripts', 'tests', 'installer', 'docs'} <= folders, folders    # every tracked .py file
    found = []
    for path in files:
        found += [f'{path.relative_to(ROOT).as_posix()}:{line}:{column}: {what}'
                  for line, column, what in three_twelve_only(path.read_text(encoding='utf-8'))]
    assert not found, 'f-strings that only Python 3.12 and later read:\n' + '\n'.join(found)
