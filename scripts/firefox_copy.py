# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Firefox the tests and the release's signature check start: a copy of the installed one that cannot update itself.

A Firefox started from its installed folder applies an update Firefox has staged there, headless too, and starts again
through its updater outside the process that started it, on the user's desktop: nothing of ours starts it.
"""
import json
import os
from pathlib import Path
import re
import shutil


def own(root, installed):
    """`root/.tools/firefox/<version>/firefox.exe`: the folder of the installed Firefox (`installed`, its firefox.exe)
    copied without the folder an update leaves to delete, its updates off by its own policy
    (`distribution/policies.json`); made when first asked for and again when the installed version changes; an older
    copy goes once no Firefox runs from it. None where Firefox is not installed (`installed` None)."""
    if not installed:
        return None
    source, copies = Path(installed).parent, Path(root) / '.tools' / 'firefox'
    version = re.search(r'^Version=(\S+)', (source / 'application.ini').read_text(encoding='utf-8'), re.M).group(1)
    target = copies / version
    if not (target / 'firefox.exe').is_file():
        partial = copies / f'{version}.{os.getpid()}.partial'
        shutil.rmtree(partial, ignore_errors=True)
        shutil.copytree(source, partial, ignore=shutil.ignore_patterns('tobedeleted'))
        (partial / 'distribution').mkdir(exist_ok=True)
        (partial / 'distribution' / 'policies.json').write_text(
            json.dumps({'policies': {'DisableAppUpdate': True}}), encoding='utf-8')
        try:
            partial.rename(target)
        except OSError:                 # another run made it meanwhile
            shutil.rmtree(partial, ignore_errors=True)
        for old in [p for p in copies.iterdir() if p != target and not p.name.endswith('.partial')]:
            try:
                gone = old.rename(old.with_name(old.name + '.old.partial'))   # refused while a Firefox runs from it
            except OSError:
                continue
            shutil.rmtree(gone, ignore_errors=True)
    return target / 'firefox.exe'
