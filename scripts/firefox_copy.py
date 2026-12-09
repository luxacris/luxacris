# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Firefox the tests and the release's signature check start: a copy of the installed one that cannot update itself.

A Firefox started from its installed folder applies an update Firefox has staged there, headless too, and starts again
through its updater outside the process that started it, on the user's desktop: nothing of ours starts it. Its folder
is only the copy's source.
"""
import ctypes
import json
import os
from pathlib import Path
import re
import shutil

INSTALLED = (Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Mozilla Firefox' / 'firefox.exe',
             Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Mozilla Firefox' / 'firefox.exe')
POLICY = {'policies': {'DisableAppUpdate': True}}


def installed():
    """The installed Firefox's program, the copy's source (never started), or None."""
    return next((path for path in INSTALLED if path.is_file()), None)


def _whole(folder):
    """A copy taken: its program, and its policy turning updates off."""
    try:
        return (folder / 'firefox.exe').is_file() and \
            json.loads((folder / 'distribution' / 'policies.json').read_text(encoding='utf-8')) == POLICY
    except (OSError, ValueError):
        return False


def _running(pid):
    """Whether a process with this id runs (the copier of a `<version>.<pid>.partial` folder)."""
    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)     # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        return bool(ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def own(root, source=None):
    """`root/.tools/firefox/<version>/firefox.exe`: the folder of the installed Firefox (`source`, its program; by
    default installed()) copied without the folder an update leaves to delete, its updates off by its own policy
    (`distribution/policies.json`); made when first asked for, again when the installed version changes or the copy
    lacks its policy. An older copy, and a copy a stopped copier left half made, go once no Firefox runs from them.
    None where Firefox is not installed."""
    source = source or installed()
    if not source:
        return None
    folder, copies = Path(source).parent, Path(root) / '.tools' / 'firefox'
    version = re.search(r'^Version=(\S+)', (folder / 'application.ini').read_text(encoding='utf-8'), re.M).group(1)
    target = copies / version
    if not _whole(target):
        partial = copies / f'{version}.{os.getpid()}.partial'
        shutil.rmtree(partial, ignore_errors=True)
        shutil.copytree(folder, partial, ignore=shutil.ignore_patterns('tobedeleted'))
        (partial / 'distribution').mkdir(exist_ok=True)
        (partial / 'distribution' / 'policies.json').write_text(json.dumps(POLICY), encoding='utf-8')
        if target.exists() and not _whole(target):
            target.rename(target.with_name(f'{version}.{os.getpid()}.old.partial'))   # refused while it runs
        try:
            partial.rename(target)
        except OSError:                 # another run made it meanwhile
            shutil.rmtree(partial, ignore_errors=True)
    for old in copies.iterdir():
        made = re.fullmatch(r'.+?\.(\d+)(?:\.old)?\.partial', old.name)
        if old == target or made and int(made.group(1)) != os.getpid() and _running(int(made.group(1))):
            continue
        try:
            gone = old.rename(old.with_name(old.name.removesuffix('.partial') + '.gone.partial'))   # refused while held
        except OSError:
            continue
        shutil.rmtree(gone, ignore_errors=True)
    return target / 'firefox.exe'
