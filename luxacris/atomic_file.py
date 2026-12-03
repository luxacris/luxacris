# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""A file written whole: the content goes to a temporary file beside it, which then replaces it in one
step. A reader sees the old file or the new one, never a part; a write that fails (an error, an
interrupt) leaves the old file as it was and removes its temporary file. A killed process leaves its
temporary file behind (`*.tmp`, beside the file), as does a write whose temporary file another program
holds open when it is removed; the file's first write in a process with the default temporary file
removes those of its own name (`temporary`) older than STALE_S (a writer that old is taken for dead:
one held that long before its replace, a machine asleep in between, then loses its write with an error).
Once per file and process: leftovers come only from processes before, and a folder of many files is
read once.

The one routine for it in the tree (tests/test_atomic_file.py refuses a hand-rolled copy). What the
writers differ in is a parameter:
- `encoding`, `newline`: as `Path.write_text` (`newline=None` writes the platform's line ends);
- `fsync`: the data reaches the disk before the replace (a store that must survive a power cut: after
  one it is the old file or the new one, whole; the replace itself is not flushed);
- `tries`, `wait_s`: on Windows a file another process has open cannot be replaced (PermissionError)
  until it is closed: the replace is tried `tries` times, `wait_s` apart, then the error stands;
- `temp`: a temporary file of the writer's choosing, where something else cleans up by its name
  (the default is the writer's own: pid and a random part, so two writers never share one).
Creating the folder, giving up quietly and losing a race to another writer are the callers' own."""
import os
from pathlib import Path
import re
import time
import uuid

# A default temporary file this old was left by a killed write: no write takes this long
STALE_S = 600.0
_OWN = re.compile(r'\.\d+-[0-9a-f]{8}\.tmp')
_SWEPT = set()          # the files whose leftovers this process removed (_sweep)


def temporary(path):
    """The default temporary file for `path`: beside it, of this process and this write."""
    path = Path(path)
    return path.with_name(f'{path.name}.{os.getpid()}-{uuid.uuid4().hex[:8]}.tmp')


def _sweep(path):
    """Remove the default temporary files of `path` (`temporary`'s names) older than STALE_S: a killed
    write's. Once per file and process; best effort: one another program holds stays."""
    key = os.path.normcase(os.path.abspath(path))
    if key in _SWEPT:
        return
    _SWEPT.add(key)
    try:
        now = time.time()
        for item in path.parent.glob(f'{_glob_escape(path.name)}.*.tmp'):
            if _OWN.fullmatch(item.name[len(path.name):]) and now - item.stat().st_mtime > STALE_S:
                item.unlink(missing_ok=True)
    except OSError:
        pass


def _glob_escape(name):
    """`name` with glob's special characters taken literally."""
    return re.sub(r'([*?\[])', r'[\1]', name)


def write_text(path, text, *, encoding='utf-8', newline=None, fsync=False, temp=None, tries=1, wait_s=0.05):
    """Write `text` to `path` whole (the module's docstring)."""
    def write(temp):
        if not fsync:
            temp.write_text(text, encoding=encoding, newline=newline)
            return
        with open(temp, 'w', encoding=encoding, newline=newline) as stream:
            stream.write(text)
            _sync(stream)
    _write(path, write, temp, tries, wait_s)


def write_bytes(path, data, *, fsync=False, temp=None, tries=1, wait_s=0.05):
    """Write `data` to `path` whole (the module's docstring)."""
    def write(temp):
        if not fsync:
            temp.write_bytes(data)
            return
        with open(temp, 'wb') as stream:
            stream.write(data)
            _sync(stream)
    _write(path, write, temp, tries, wait_s)


def _sync(stream):
    stream.flush()
    os.fsync(stream.fileno())


def _write(path, write, temp, tries, wait_s):
    path = Path(path)
    own = temp is None
    temp = temporary(path) if own else Path(temp)
    try:
        write(temp)
        for attempt in range(max(1, tries)):
            try:
                temp.replace(path)
                break
            except PermissionError:
                if attempt >= tries - 1:
                    raise
                time.sleep(wait_s)
    except BaseException:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    if own:
        _sweep(path)
