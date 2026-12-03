# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Which patches of the player's mpv build the mpv the tests run carries, by the marks the patches leave in its
files (luxacris/mpv_build.py MARKS, the list build-mpv.sh checks)."""
import json
from pathlib import Path

from luxacris import mpv_build

PATCHES = mpv_build.PATCHES


def marks():
    """[(file, text, patch)] of MARKS: file 'mpv.exe', 'libplacebo' (its DLL) or 'avcodec' (FFmpeg's libavcodec DLL)."""
    return [(mark.file, mark.text, mark.patch) for mark in mpv_build.MARKS]


def mark_of(prefix):
    """(file, text, patch) of the patch whose name starts with `prefix`."""
    found = [m for m in marks() if m[2].startswith(prefix)]
    assert len(found) == 1, (prefix, found)
    return found[0]


def mpv_folder():
    from luxacris.config import executable
    return Path(executable('mpv')).parent


def carries(prefix, folder=None):
    """Whether the mpv in `folder` (the tests' mpv by default) carries the patch named `prefix`: its mark is in
    its mpv.exe, its libplacebo DLL or FFmpeg's libavcodec DLL (luxacris/mpv_build.py MARKS names the file of
    each). A folder without one of those files carries none of the patches marked in it."""
    folder = Path(folder) if folder is not None else mpv_folder()
    file, text, patch = mark_of(prefix)
    mark = next(m for m in mpv_build.MARKS if m.patch == patch)
    marked = not mpv_build.lacking(folder, [mark])
    record = folder / mpv_build.RECORD
    if record.is_file():
        listed = patch in json.loads(record.read_text(encoding='utf-8')).get('patches', {})
        assert marked or not listed, f'{folder}: {mpv_build.RECORD} lists {patch}, its {file} lacks the mark'
    return marked
