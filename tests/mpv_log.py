# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Read mpv's log through the complete line printed by a test's print-text command."""


def log_through(path, marker, wait):
    line = f'] {marker}\n'
    text = ''

    def written():
        nonlocal text
        if path.is_file():
            text = path.read_text(encoding='utf-8', errors='replace')
        return line in text

    try:
        wait(written, 10)
    except AssertionError as error:
        raise AssertionError(f'{path}: missing mpv log line {marker!r}') from error
    before, match, _ = text.partition(line)
    return before + match
