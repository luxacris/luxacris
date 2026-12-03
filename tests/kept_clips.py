# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The tests' kept clips: a clip a test makes from its own code is made once per machine, in TEST_CLIPS, and every
later run, worker and checkout reads that file.
- `y4m(name, recipe, *args)`: a Y4M whose `recipe(*args)` gives (header, the number of frames, frame(k) -> the
  bytes after frame k's FRAME line).
- `encoded(name, tool, arguments)`: FFmpeg's (`tool`) output of `arguments`, in which OUTPUT stands for the clip.

A clip's file is `<name>-<16 hex>.kept.<suffix>`, the digest of the arguments, the text of the recipe's file (an
encode: the tool's size and modification time) and of this module, line endings aside: an edit of a test file makes
its clips again, once. Each use marks the clip used (its modification time). Making a clip removes the files of its
name no run used for UNUSED_S (an earlier version's clip, a killed run's part). A clip is made in a part of its
maker's and moved into place whole. TEST_CLIPS is the tests' own: it may be cleared whenever no tests run."""
import contextlib
import hashlib
import os
from pathlib import Path
import re
import subprocess
import time

# LUXACRIS_TEST_CLIPS moves it
TEST_CLIPS = os.environ.get('LUXACRIS_TEST_CLIPS') or os.path.join(
    os.environ.get('TEMP') or os.environ.get('TMP') or '.', 'LuxAcris-tests', 'Clips')
UNUSED_S = 30 * 24 * 3600       # another file of a clip's name unused this long goes when the clip is made


class _Output:
    def __repr__(self):
        return 'OUTPUT'


OUTPUT = _Output()          # in `encoded`'s arguments: the clip


def y4m(name, recipe, *args):
    """The path of the Y4M clip `recipe(*args)` gives, made in TEST_CLIPS unless it is there."""
    def write(part):
        header, count, frame = recipe(*args)
        with open(part, 'wb') as output:
            output.write(header.encode())
            for k in range(count):
                output.write(b'FRAME\n' + frame(k))
    return _kept(name, '.y4m', Path(recipe.__code__.co_filename).read_text(encoding='utf-8'), args, write)


def encoded(name, tool, arguments, timeout=300):
    """The path of the clip FFmpeg (`tool`) makes from `arguments`, made in TEST_CLIPS unless it is there; `name`
    ends in the clip's suffix."""
    def encode(part):
        subprocess.run([tool, *(str(part) if a is OUTPUT else a for a in arguments)], check=True,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=timeout)
    stem, suffix = os.path.splitext(name)
    build = os.stat(tool)           # through a link too: the same in every checkout, and nothing read
    return _kept(stem, suffix, (build.st_size, build.st_mtime_ns), arguments, encode)


def _kept(name, suffix, source, args, make):
    digest = hashlib.sha256(repr((args, source, Path(__file__).read_text(encoding='utf-8'))).encode())
    path = Path(TEST_CLIPS) / f'{name}-{digest.hexdigest()[:16]}.kept{suffix}'
    with contextlib.suppress(FileNotFoundError):
        os.utime(path)              # a use
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f'{path.stem}.{os.getpid()}.part{suffix}')     # FFmpeg reads the format from the suffix
    try:
        make(part)
        os.replace(part, path)
    except OSError:
        if not path.exists():       # else another maker's clip, which on Windows cannot be replaced while it plays
            raise
    finally:
        with contextlib.suppress(OSError):
            os.unlink(part)
    same_name, unused = re.compile(re.escape(name) + r'-[0-9a-f]{16}\.kept\..+'), time.time() - UNUSED_S
    for other in path.parent.iterdir():
        with contextlib.suppress(OSError):      # gone, or open in another process
            if same_name.fullmatch(other.name) and other.stat().st_mtime < unused:
                other.unlink()
    return path
