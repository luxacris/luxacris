# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
r"""Start a player from this checkout without a console or a working folder.

The taskbar relaunch command of a run from source (luxacris/app_identity.py): a pinned
taskbar button runs `pythonw.exe <checkout>\scripts\run_from_source.py [--local]`,
which starts this checkout's player as `python -m luxacris` does from LuxAcris-Browser.cmd and
LuxAcris.cmd. Arguments are passed on (`--local` for the local-files player).
"""
import os
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
# This checkout's luxacris, never an installed copy; scripts/ itself stays off the path.
if sys.path and Path(sys.path[0] or '.').resolve() == Path(__file__).resolve().parent:
    sys.path[0] = str(ROOT)
else:
    sys.path.insert(0, str(ROOT))

if __name__ == '__main__':
    os.chdir(ROOT)     # as LuxAcris-Browser.cmd does
    runpy.run_module('luxacris', run_name='__main__', alter_sys=True)
