# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The invisible-characters guard: no text file of this tree (tracked, or new and not ignored) holds a character
that reads as nothing or as a plain space but is not one, or that reorders the text around it:
- zero-width characters (U+200B-U+200D, U+2060-U+2064, U+180E) and a BOM (U+FEFF) anywhere, the file's start too;
- bidirectional controls (U+061C, U+200E-U+200F, U+202A-U+202E, U+2066-U+2069);
- spaces other than U+0020: no-break (U+00A0, U+202F), the typographic ones (U+2000-U+200A), U+205F, U+3000,
  the line and paragraph separators (U+2028, U+2029);
- the soft hyphen (U+00AD), the combining grapheme joiner (U+034F), the Hangul fillers (U+115F, U+1160, U+3164,
  U+FFA0), the Khmer inherent vowels (U+17B4, U+17B5), variation selectors (U+FE00-U+FE0F; the supplement too),
  the interlinear annotation and invisible math characters (U+FFF9-U+FFFB), and tag characters (U+E0000-U+E007F);
- control characters other than tab, line feed and carriage return: C0 (U+0000-U+001F), DEL (U+007F) and C1
  (U+0080-U+009F; a decoder leaves one for a byte Windows-1252 does not define, such as 0x81);
- mojibake: UTF-8 read as Windows-1252 and saved again, which turns a character into a lead letter (Â-Å, Ð, Ñ;
  à-ï; ð-ô) followed by what Windows-1252 makes of its next one, two or three bytes ('\\u2026' becomes
  '\\u00e2\\u20ac\\u00a6'; a script's three-byte character alone unless both its tails read as dashes or
  quotes, as an accented letter before them does; MOJIBAKE);
- a text file that is not UTF-8. A file with a text suffix or name, or with a UTF-16 byte-order mark, is read even
  with a NUL in it (UTF-16 text has them); any other file with a NUL in its first 8 KiB is binary and not read.
Source code writes such a character as an escape ('\\ufeff'), which the guard leaves alone. ALLOWED says where
one stays, and why."""
import shutil
import subprocess
import unicodedata
from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which('git') is None or not (ROOT / '.git').exists(),
                                reason='the guard reads the file list from git')

INVISIBLE = re.compile(
    '[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f'
    '\u00a0\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u2000-\u200f\u2028-\u202f\u205f-\u2064\u2066-\u2069'
    '\u3000\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb\U000e0000-\U000e007f\U000e0100-\U000e01ef]')



def cp1252(data):
    """Bytes read as Windows-1252, a byte it does not define (0x81, 0x8D, 0x8F, 0x90, 0x9D) as its C1 control,
    as editors and Python's latin-1 fallback leave it."""
    return ''.join(bytes([b]).decode('cp1252', 'ignore') or chr(b) for b in data)


# What Windows-1252 makes of the bytes 0x80-0xBF, the second byte of every two-byte UTF-8 character it misreads
_CP1252_TAIL = cp1252(bytes(range(0x80, 0xC0)))
# The lead byte of a two-byte character of Latin-1, Latin Extended-A or Cyrillic text (0xC2-0xC5, 0xD0, 0xD1)
# misread before its second byte; of a three-byte one (0xE0-0xEF: punctuation, arrows, symbols, CJK) before its
# two; of a four-byte one (0xF0-0xF4: emoji) before its three. A three-byte one of a script (0xE0, 0xE3-0xEE: Indic,
# CJK, Hangul, private-use icons) counts alone unless both its tails read as dashes, quotes or an ellipsis, and in a
# run of two: a word such as 'caf\u00e9' before a dash and a quote reads like one alone.
_TAIL = '[' + re.escape(_CP1252_TAIL) + ']'
_PUNCT = '[' + re.escape(cp1252(bytes([0x82, 0x84, 0x85, 0x8B, *range(0x91, 0x98), 0x9B, 0xAB, 0xBB]))) + ']'
_THREE = '[\u00e0-\u00ef]' + _TAIL + '{2}'
MOJIBAKE = re.compile('[\u00c2-\u00c5\u00d0\u00d1]' + _TAIL + '|[\u00e1\u00e2\u00ef]' + _TAIL + '{2}'
                      '|[\u00e0\u00e3-\u00ee](?!' + _PUNCT + '{2})' + _TAIL + '{2}'
                      '|(?:' + _THREE + '){2,}|[\u00f0-\u00f4]' + _TAIL + '{3}')

# (path, character, why): a file that needs one of them as it is
ALLOWED = [('LICENSES/LGPL-2.1-or-later.txt', '\x0c', "the official text's page breaks, kept as published")]

# Text in any encoding: a NUL in such a file means it is not UTF-8 (UTF-16, most likely), not that it is binary
TEXT_SUFFIXES = {'.py', '.pyw', '.md', '.txt', '.rst', '.js', '.cjs', '.mjs', '.json', '.html', '.htm', '.css',
                 '.svg', '.xml', '.toml', '.cfg', '.ini', '.yml', '.yaml', '.iss', '.isl', '.cs', '.ps1', '.psm1',
                 '.bat', '.cmd', '.sh', '.lua', '.conf', '.csv', '.glsl', '.hook', '.wgsl', '.hlsl', '.fx', '.fxh',
                 '.c', '.h', '.cpp', '.hpp', '.patch', '.diff', '.in', '.manifest', '.rc', '.reg'}
TEXT_NAMES = {'LICENSE', 'NOTICE', 'COPYING', 'README', 'SHA256SUMS', '.gitignore', '.gitattributes', '.editorconfig'}
UTF16_BOMS = (b'\xff\xfe', b'\xfe\xff')


def _allowed(path, char):
    return any(path == p and char == c for p, c, _ in ALLOWED)


def name(char):
    return f'U+{ord(char):04X} {unicodedata.name(char, "")}'.strip()


def hits(path, data):
    """(line number, what) of each invisible character in a file's bytes that no entry allows; (0, ...) when the
    file is not UTF-8 (NUL bytes too: UTF-16 without a byte-order mark decodes as UTF-8)."""
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError as error:
        return [(0, f'not UTF-8 ({error.reason} at byte {error.start})')]
    if '\0' in text:
        return [(0, f'not UTF-8 (NUL at byte {data.index(0)}: UTF-16?)')]
    lines = list(enumerate(text.split('\n'), 1))
    return sorted([(number, name(m.group())) for number, line in lines
                   for m in INVISIBLE.finditer(line) if not _allowed(path, m.group())]
                  + [(number, f'mojibake {m.group().encode("unicode_escape").decode()} (UTF-8 read as Windows-1252)')
                     for number, line in lines for m in MOJIBAKE.finditer(line)])


def is_text(name_, data):
    """A file the guard reads: no NUL in its first 8 KiB, or a text suffix or name, or a UTF-16 byte-order mark."""
    path = Path(name_)
    return (b'\0' not in data[:8192] or path.suffix.lower() in TEXT_SUFFIXES or path.name in TEXT_NAMES
            or data.startswith(UTF16_BOMS))


def text_files():
    """(path, bytes) of every tracked file and every new one git does not ignore that `is_text`."""
    names = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                           capture_output=True, check=True).stdout.decode('utf-8').split('\0')
    for name_ in sorted(set(names)):
        path = ROOT / name_
        if not name_ or not path.is_file():
            continue
        data = path.read_bytes()
        if is_text(name_, data):
            yield name_, data


def test_no_invisible_character_in_any_text_file():
    found = [f'{path}:{number}: {what}' for path, data in text_files() for number, what in hits(path, data)]
    assert not found, '\n'.join([f'{len(found)} invisible characters (tests/test_invisible_chars.py):', *found[:100]])


def test_every_allowed_entry_still_allows_something():
    files = dict(text_files())
    stale = [(p, name(c)) for p, c, _ in ALLOWED if p not in files or c not in files[p].decode('utf-8', 'replace')]
    assert not stale, stale


@pytest.mark.parametrize('char', ['\u200b', '\u200c', '\u200d', '\u2060', '\ufeff', '\u202e', '\u2066', '\u2069',
                                  '\u061c', '\u200f', '\u00a0', '\u202f', '\u2009', '\u3000', '\u2028', '\u00ad',
                                  '\u034f', '\u3164', '\ufe0f', '\U000e0041', '\x80', '\x81', '\x9f', '\x01',
                                  '\x1b', '\x0c', '\x7f'])
def test_the_guard_sees_each_character(char):
    assert hits('docs/x.md', f'a{char}b\n'.encode()) == [(1, name(char))]


def test_a_bom_at_the_start_and_a_file_not_utf8():
    assert hits('x.py', '\ufeff# x\n'.encode()) == [(1, 'U+FEFF ZERO WIDTH NO-BREAK SPACE')]
    assert hits('x.txt', 'Caf\u00e9\n'.encode('cp1252'))[0][0] == 0


@pytest.mark.parametrize('name_, data', [('docs/x.md', 'Caf\u00e9\n'.encode('utf-16')),
                                         ('scripts/x.ps1', 'Write-Host x\n'.encode('utf-16-le')),
                                         ('notes', 'x\n'.encode('utf-16'))])
def test_a_utf16_text_file_is_read_and_reported(name_, data):
    assert is_text(name_, data) and hits(name_, data)[0][0] == 0


@pytest.mark.parametrize('text', ['…', 'café', '·', 'с', 'Папка', '—', '“quoted”', '→', '▸', '€', 'ł', 'č',
                                  'ő', '日本', '中', '\ue8b8', '\U0001f7e1'])
def test_the_guard_sees_mojibake(text):
    """UTF-8 read as Windows-1252 and written back ('…' to three characters) is found; the text itself is not."""
    misread = cp1252(text.encode('utf-8'))
    assert any('mojibake' in what for _, what in hits('docs/x.md', f'a {misread} b\n'.encode()))
    assert not hits('docs/x.md', f'a {text} b\n'.encode())


def test_a_binary_file_is_not_read_and_a_page_break_only_where_allowed():
    assert not is_text('docs/x.png', b'\x89PNG\r\n\x1a\n\0\0\0\rIHDR')
    assert is_text('docs/x.png', b'no NUL here')            # read: then it must be UTF-8 like any text
    assert hits('LICENSES/LGPL-2.1-or-later.txt', b'a\x0cb\n') == []
    assert hits('LICENSES/other.txt', b'a\x0cb\n') == [(1, 'U+000C')]


@pytest.mark.parametrize('text', ['Lux Acris \u00b7 Double \u2192 Upscale', 'Caf\u00e9 (2019).mkv', '\u2014 \u2013 \u2026',
                                  'Rescale pipeline \u25b8 Double from', '\u2705 \u26a0 \U0001f7e1', "lstrip('\\ufeff')",
                                  '\u0410\u0440\u0442 \u65e5\u672c', 'caf\u00e9\u2014\u201cquoted\u201d',
                                  'pi\u00e8\u2019\u2018'])
def test_the_guard_leaves_visible_text(text):
    assert not hits('docs/x.md', text.encode())
