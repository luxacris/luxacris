# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The IDs from before Lux Acris, for the old-IDs guard (tests/test_old_names.py; docs/dev/names.md, "Old names"):
the installer's old AppId, the extension's old ID and its old key. Nothing here spells one: tests/data/old_names.json
holds their sha256 (the key by its windows' hashes).

Known limits, accepted (each takes deliberate hiding): the old AppId without its dashes and the old extension ID in
upper case are not found."""
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / 'tests/data/old_names.json').read_text(encoding='utf-8'))
_SHA = DATA['sha256']
_GUID = re.compile(r'[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}')
_EXTENSION_ID = re.compile(r'(?<![a-z])[a-p]{32}(?![a-z])')
# The old key is found by any KEY_PIECE characters of its own part (past its first 44, which every 2048-bit RSA
# key shares): the data holds the hashes of its KEY_WINDOW-character windows every KEY_STEP characters, and a
# piece KEY_WINDOW + KEY_STEP long holds one of them whole. A copy is read as its base64 characters joined: across
# whitespace and line breaks (a wrapped copy), backslashes and their \n, \r, \t escapes (JSON's \/ and \n).
KEY_WINDOW, KEY_STEP = 32, 16
KEY_PIECE = KEY_WINDOW + KEY_STEP
_KEY_WINDOWS = frozenset(_SHA['extension_key_windows'])
_KEY_RUN = re.compile(r'[A-Za-z0-9+/](?:(?:\s|\\[nrt]?)*[A-Za-z0-9+/])*')
_KEY_GAP = re.compile(r'\s|\\[nrt]?')


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


def old_ids(line):
    """(span, what) of each old ID on `line`: the installer's AppId and the extension's ID (its key: old_key)."""
    found = [(m.span(), 'the old AppId') for m in _GUID.finditer(line) if sha256(m.group().upper()) == _SHA['app_id']]
    found += [(m.span(), 'the old extension ID') for m in _EXTENSION_ID.finditer(line)
              if sha256(m.group()) == _SHA['extension_id']]
    return found


def old_key(text):
    """The offsets in `text` where a piece of the old extension key starts, one per run of base64 characters."""
    found = []
    for m in _KEY_RUN.finditer(text):
        if m.end() - m.start() < KEY_WINDOW:
            continue
        run = _KEY_GAP.sub('', m.group())
        start = next((i for i in range(len(run) - KEY_WINDOW + 1)
                      if sha256(run[i:i + KEY_WINDOW]) in _KEY_WINDOWS), None)
        if start is not None:
            # back from the joined run to the text: the start'th base64 character of the match
            offsets = [m.start() + gap.start() for gap in re.finditer(r'[A-Za-z0-9+/]', m.group())]
            kept = [offset for offset in offsets if not _is_escape(text, offset)]
            found.append(kept[start])
    return found


def _is_escape(text, offset):
    """Whether the letter at `offset` is the n, r or t of a backslash escape (which the joined run drops)."""
    return text[offset] in 'nrt' and offset > 0 and text[offset - 1] == '\\'


def tracked_text_files():
    """(path, text) of every tracked text file (a NUL in its first 8 KiB makes it binary)."""
    import subprocess
    names = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-z'], capture_output=True, check=True).stdout
    for name in names.decode('utf-8').split('\0'):
        path = ROOT / name
        if not name or not path.is_file():
            continue
        data = path.read_bytes()
        if b'\0' not in data[:8192]:
            yield name, data.decode('utf-8', 'replace')


def hits(name, text):
    """(line number, line, what) of each old ID or piece of the old key in a file's text; none is allowed."""
    found = [(number, line.strip(), what) for number, line in enumerate(text.splitlines(), 1)
             for _, what in old_ids(line)]
    lines = text.splitlines(keepends=True)
    for offset in old_key(text):        # a wrapped copy is found on the line it starts on
        number = next(n for n in range(1, len(lines) + 1) if len(''.join(lines[:n])) > offset)
        found.append((number, lines[number - 1].strip(), 'the old extension key'))
    return found
