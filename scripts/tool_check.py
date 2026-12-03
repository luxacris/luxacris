# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""An optional check on the tool calls of the scripts that run FFmpeg on files (scripts/dv_remux.py,
scripts/capture_user_guide.py), for a site with files the scripts must never read (docs/dev/testing.md, the switch
table). LUXACRIS_TOOL_CHECK names a Python file with two functions: check(args), which returns the command to run
or raises to refuse it, and refused(path), true for an input the scripts must not read. Without the switch nothing is
checked; a switch that names no such file stops the script, it is never skipped. LUXACRIS_PROTECTED_FOLDER (a folder
such a check refuses) set without the switch stops the script too: that folder is refused only through the switch's check, so a setup that names the
folder alone would read it without a word.
"""
import importlib.util
import os
from pathlib import Path

SWITCH = 'LUXACRIS_TOOL_CHECK'
FOLDER = 'LUXACRIS_PROTECTED_FOLDER'
_LOADED = {}                # the switch's value: its module


def _hook():
    """The switch's module, or None without the switch."""
    value = os.environ.get(SWITCH)
    if not value:
        if os.environ.get(FOLDER):
            raise SystemExit(f'{FOLDER} is set but {SWITCH} is not: the folder is refused only through the check '
                             f'{SWITCH} names. Set {SWITCH}, or unset {FOLDER}.')
        return None
    if value not in _LOADED:
        path = Path(value)
        if not path.is_file():
            raise SystemExit(f'{SWITCH} names no file: {value}')
        spec = importlib.util.spec_from_file_location('luxacris_tool_check', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        missing = [name for name in ('check', 'refused') if not callable(getattr(module, name, None))]
        if missing:
            raise SystemExit(f'{SWITCH} ({value}) has no {" or ".join(missing)}()')
        _LOADED[value] = module
    return _LOADED[value]


def check(args):
    """The command to run: args as the switch's check returns them (it raises to refuse the call); args itself
    without the switch."""
    hook = _hook()
    return args if hook is None else hook.check(args)


def refused(path):
    """The switch's refused(path); False without the switch."""
    hook = _hook()
    return False if hook is None else bool(hook.refused(path))
