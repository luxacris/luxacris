# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Local test media for the GPU tests, by neutral name: span('dolby-vision-8.1') -> (path, start in seconds).

The media are spans of your own videos, kept outside the repository. An index maps each name to its file
and the start in it: LUXACRIS_TEST_MEDIA names the index, else it is .cache/test-media.json in the repo's
main checkout (a linked worktree reads its main checkout's). Make the index by hand in the format below; it
lists spans of your own videos. Without the index, the name or the file, the test skips and says why.

The index: {"spans": {name: {"file": path, "start": seconds}}, "missing": {name: why it is not there}}.
"""
import json
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def checkout(root=ROOT):
    """The repo's main checkout: root itself, or the one a linked worktree's .git file leads to (its git dir's
    commondir is the main checkout's .git)."""
    git = Path(root) / '.git'
    if git.is_file():
        m = re.match(r'gitdir:\s*(.+)', git.read_text(encoding='utf-8').strip())
        if m:
            gitdir = (Path(root) / m[1].strip()).resolve()
            common = gitdir / 'commondir'
            if common.is_file():
                return (gitdir / common.read_text(encoding='utf-8').strip()).resolve().parent
    return Path(root)


def index_path(root=ROOT):
    return Path(os.environ.get('LUXACRIS_TEST_MEDIA') or checkout(root) / '.cache' / 'test-media.json')


def span(name, root=ROOT):
    """(path, start) of the named span; skips the test when the index, the name or the file is missing."""
    index = index_path(root)
    try:
        data = json.loads(index.read_text(encoding='utf-8'))
    except FileNotFoundError:
        pytest.skip(f'{name}: no test media index here ({index})')
    except (OSError, ValueError) as e:
        pytest.skip(f'{name}: the test media index {index} cannot be read ({e})')
    entry = data.get('spans', {}).get(name)
    if entry is None:
        pytest.skip(f'{name}: ' + data.get('missing', {}).get(name, f'not in the test media index ({index})'))
    path = Path(entry['file'])
    if not path.is_file():
        pytest.skip(f'{name}: {path} is missing (the test media index {index})')
    return str(path), float(entry['start'])
