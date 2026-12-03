# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The licence terms of the Microsoft Visual C++ 2015 - 2022 Runtime as plain text:
installer/licenses/Microsoft-VC-Runtime-2015-2022-License.txt, made from the Word document Microsoft publishes them
in, kept beside it byte for byte as downloaded (installer/licenses/SOURCES.json, "originals").

Microsoft's words unchanged: each paragraph of the document in its order, a blank line between two, a numbered one
with its number (a counter per list and level, in that level's format) and a bulleted one with its bullet (Symbol's
dot as "•"); a tab is a space, and none is kept at a paragraph's ends; a paragraph that shows nothing is
left out.

    python scripts/microsoft_runtime_terms.py

then set SOURCES.json's "made" entry to the SHA-256 it prints. --check compares instead: it writes nothing and
fails when the kept text differs from what the document makes."""
import argparse
import hashlib
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

LICENCE_DIR = Path(__file__).resolve().parents[1] / 'installer/licenses'
DOCUMENT = LICENCE_DIR / 'Visual-C-Runtime-2015-2022-License-1.docx'
OUT = LICENCE_DIR / 'Microsoft-VC-Runtime-2015-2022-License.txt'
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
NUMBERS = {'decimal': str, 'lowerLetter': lambda n: 'abcdefghijklmnopqrstuvwxyz'[n - 1]}


def value(parent, path):
    element = parent.find(path) if parent is not None else None
    return element.get(W + 'val') if element is not None else None


def text(document=DOCUMENT):
    with zipfile.ZipFile(document) as archive:
        body, styles, numbering = (ET.fromstring(archive.read(f'word/{part}.xml'))
                                   for part in ('document', 'styles', 'numbering'))
    style_lists = {style.get(W + 'styleId'): style.find(f'{W}pPr/{W}numPr') for style in styles.iter(W + 'style')}
    definitions = {item.get(W + 'abstractNumId'): {level.get(W + 'ilvl'): level for level in item.iter(W + 'lvl')}
                   for item in numbering.iter(W + 'abstractNum')}
    lists = {item.get(W + 'numId'): definitions[value(item, W + 'abstractNumId')] for item in numbering.iter(W + 'num')}
    counters, out = {}, []
    for paragraph in body.iter(W + 'p'):
        own = paragraph.find(f'{W}pPr/{W}numPr')
        styled = style_lists.get(value(paragraph, f'{W}pPr/{W}pStyle'))
        num = value(own, W + 'numId') or value(styled, W + 'numId')
        label = ''
        if num and num != '0':
            ilvl = value(own, W + 'ilvl') or value(styled, W + 'ilvl') or '0'
            level = lists[num][ilvl]
            counters[num, ilvl] = counters.get((num, ilvl), 0) + 1
            fmt, label = value(level, W + 'numFmt'), value(level, W + 'lvlText')
            label = label.replace('\uf0b7', '•') if fmt == 'bullet' else label.replace(
                f'%{int(ilvl) + 1}', NUMBERS[fmt](counters[num, ilvl]))
        words = ''.join(' ' if child.tag == W + 'tab' else child.text
                        for run in paragraph.iter(W + 'r') for child in run if child.tag in (W + 't', W + 'tab'))
        shown = f'{label} {words}'.strip()
        if shown:
            out.append(shown)
    return '\n\n'.join(out) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true', help='compare with the kept text; write nothing')
    args = parser.parse_args(argv)
    data = text().encode('utf-8')
    if args.check:
        same = OUT.is_file() and OUT.read_bytes() == data
        print(f"{OUT}: {'the same as' if same else 'differs from'} what the document makes")
        return 0 if same else 1
    OUT.write_bytes(data)
    print(f'{OUT}: {len(data)} bytes, SHA-256 {hashlib.sha256(data).hexdigest()}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
