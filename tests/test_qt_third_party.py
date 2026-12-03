# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""scripts/qt_third_party.py: Qt's attributions for the third-party code inside the Qt and shiboken6 DLLs and
plugins the build ships, made from the qt_attribution.json files of the archives the source offer keeps."""
import hashlib
import io
import json
import re
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import build_installer as bi  # noqa: E402
import qt_third_party as qt  # noqa: E402


def archive(path, top, files):
    """A .tar.xz holding `files` ({name: text}) under the folder `top`, with a folder member too."""
    with tarfile.open(path, 'w:xz') as tar:
        folder = tarfile.TarInfo(f'{top}/LICENSES')
        folder.type = tarfile.DIRTYPE
        tar.addfile(folder)
        for name, text in files.items():
            data = text.encode('utf-8')
            info = tarfile.TarInfo(f'{top}/{name}')
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


def attribution(**entry):
    return {'Id': 'part', 'Name': 'Part', 'QtUsage': 'Used in Qt GUI.', 'License': 'MIT License',
            'LicenseId': 'MIT', 'Copyright': 'Copyright (C) 2020 Someone', **entry}


def as_json(*entries):
    return json.dumps(list(entries)).encode('utf-8')


FILES = {
    'src/3rdparty/a/qt_attribution.json': as_json(
        attribution(Id='one', Name='One', Version='1.2', LicenseFile='LICENSE'),
        attribution(Id='left', Name='Left out', LicenseFile='LICENSE'),
        attribution(Id='six', Name='Six', Path='deps/x', LicenseFile='LICENSE')),
    'src/3rdparty/a/LICENSE': b'one\'s\r\nlicence\r\n',
    'src/3rdparty/b/qt_attribution.json': as_json(attribution(
        Id='two', Name='Two', LicenseId='CC0-1.0 OR Apache-2.0', Copyright=['Copyright 2001 A', 'Copyright 2002 B']),
        attribution(Id='dup', Name='Dup kept', LicenseFile='../a/LICENSE')),
    'src/3rdparty/c/qt_attribution.json': as_json(
        attribution(Id='three', Name='Three', LicenseFiles=['../a/LICENSE', 'NOTE']),
        attribution(Id='dup', Name='Dup left', LicenseFile='NOTE')),
    'src/3rdparty/c/NOTE': b'a note\n',
    'src/3rdparty/d/qt_attribution.json': as_json(
        attribution(Id='four', Name='Four', LicenseId='GPL-2.0 WITH Exc', License=None, Copyright=None,
                    CopyrightFile='COPYRIGHT.txt')),
    'src/3rdparty/d/COPYRIGHT.txt': b'Copyright 1999 C\r\n\r\nCopyright 2000 D\n',
    'src/3rdparty/e/qt_attribution.json': as_json(attribution(Id='sib', Name='Sib', Path='lib', LicenseFile='code.h')),
    'src/3rdparty/e/code.h': b'// ours\n/*\none\'s\n   licence\n*/\nint x;\n',
    'LICENSES/CC0-1.0.txt': b'CC0 text\n', 'LICENSES/Apache-2.0.txt': b'Apache text\n',
    'LICENSES/GPL-2.0.txt': b'GPL text\n', 'LICENSES/Exc.txt': b'exception text\n',
}
SHIPPED = {'qtbase': ['one', 'two', 'three', 'four', 'six', 'dup@src/3rdparty/b']}
LEFT_OUT = {'qtbase': ['left', 'dup@src/3rdparty/c']}
SAME_AS = {'qtbase': {'sib': 'one'}}


def made(files=None, shipped=SHIPPED, left_out=LEFT_OUT, same_as=SAME_AS):
    return qt.text({'qtbase': dict(FILES if files is None else files)}, '6.0.0', shipped, left_out, same_as)


def test_each_part_with_its_copyright_and_licence_text_and_qts_copy_where_it_has_none():
    text = made()
    assert text.startswith('Qt 6.0.0: the third-party code inside the Qt and shiboken6 DLLs and plugins Lux '
                           'Acris ships\n')
    assert 'qtbase-everywhere-src-6.0.0' in text and 'Left out' not in text and 'Dup left' not in text
    parts = text.split(qt.RULE)
    assert parts[1].strip().split('\n') == [
        'One 1.2', 'In: Qt qtbase, src/3rdparty/a (Id one)',
        'Also in: Qt qtbase, src/3rdparty/e/lib (Id sib), with the same licence and copyright',
        'Used: Used in Qt GUI.', 'Licence: MIT License (MIT)',
        'Copyright: Copyright (C) 2020 Someone', '', 'Licence file: LICENSE', '', "one's", 'licence']
    assert 'Copyright: Copyright 2001 A\nCopyright: Copyright 2002 B\n' in parts[2]
    assert 'Licence file: CC0-1.0.txt\n\nCC0 text\n' in parts[2]
    assert 'Licence file: Apache-2.0.txt\n\nApache text\n' in parts[2]
    assert "Licence file: LICENSE\n\none's\nlicence\n\nLicence file: NOTE\n\na note\n" in parts[3]
    assert parts[4].strip().split('\n') == [
        'Four', 'In: Qt qtbase, src/3rdparty/d (Id four)', 'Used: Used in Qt GUI.', 'Licence: (GPL-2.0 WITH Exc)',
        'Copyright: Copyright 1999 C', 'Copyright: Copyright 2000 D', '', 'Licence file: GPL-2.0.txt', '',
        'GPL text', '', 'Licence file: Exc.txt', '', 'exception text']
    assert 'Six\nIn: Qt qtbase, src/3rdparty/a/deps/x (Id six)\n' in parts[5]
    assert parts[6].startswith('\nDup kept\nIn: Qt qtbase, src/3rdparty/b (Id dup)\n') and len(parts) == 7


def test_a_part_or_licence_not_found_stops():
    with pytest.raises(SystemExit, match='gone'):
        made(shipped={'qtbase': ['one', 'gone']})
    with pytest.raises(SystemExit, match='gone'):
        made(same_as={'qtbase': {'sib': 'one', 'gone': 'one'}})
    files = dict(FILES)
    del files['LICENSES/Apache-2.0.txt']
    with pytest.raises(SystemExit, match='Apache-2.0'):
        made(files)
    del files['src/3rdparty/d/COPYRIGHT.txt']
    with pytest.raises(SystemExit, match='COPYRIGHT.txt'):
        made(files, shipped={'qtbase': ['four']}, same_as={},
             left_out={'qtbase': [k for k in [*SHIPPED['qtbase'], *LEFT_OUT['qtbase'], 'sib'] if k != 'four']})


def test_every_entry_is_shipped_or_left_out():
    with pytest.raises(SystemExit, match=r"\['left'\] neither shipped nor left out"):
        made(left_out={'qtbase': ['dup@src/3rdparty/c']})
    with pytest.raises(SystemExit, match=r"\['one'\] named twice"):
        made(left_out={'qtbase': [*LEFT_OUT['qtbase'], 'one']})
    with pytest.raises(SystemExit, match=r"\['sib'\] named twice"):
        made(left_out={'qtbase': [*LEFT_OUT['qtbase'], 'sib']})
    files = dict(FILES)
    files['src/3rdparty/c/qt_attribution.json'] = as_json(
        attribution(Id='three', Name='Three', LicenseFiles=['../a/LICENSE', 'NOTE']),
        attribution(Id='dup', Name='Dup left', LicenseFile='NOTE'), attribution(Id='dup', Name='Dup again'))
    with pytest.raises(SystemExit, match='repeated'):
        made(files)
    # An Id several entries share is named with its folder.
    with pytest.raises(SystemExit, match=r"\['dup'\]"):
        made(shipped={'qtbase': [*SHIPPED['qtbase'][:-1], 'dup']})


def test_an_entry_under_another_ones_terms_is_checked():
    files = dict(FILES)
    files['src/3rdparty/e/code.h'] = b'/* another licence */'
    with pytest.raises(SystemExit, match="sib's licence or copyright is not"):
        made(files)
    files = dict(FILES)
    files['src/3rdparty/e/qt_attribution.json'] = as_json(attribution(
        Id='sib', Name='Sib', Path='lib', LicenseFile='code.h', Copyright='Copyright 2021 Other'))
    with pytest.raises(SystemExit, match="sib's licence or copyright is not"):
        made(files)
    with pytest.raises(SystemExit, match=r"\['sib'\] under the terms of an entry not shipped"):
        made(same_as={'qtbase': {'sib': 'left'}})


def test_the_archives_are_the_ones_the_source_offer_pins(tmp_path, monkeypatch):
    made_archive = archive(tmp_path / 'qtbase-everywhere-src-6.0.0.tar.xz', 'qtbase-everywhere-src-6.0.0',
                           {'LICENSES/MIT.txt': 'MIT\n'})
    offer = tmp_path / 'offer-sources.json'
    offer.write_text(json.dumps({'versions': {'Qt': '6.0.0'}, 'files': {made_archive.name: {
        'sha256': hashlib.sha256(made_archive.read_bytes()).hexdigest()}}}), encoding='utf-8')
    monkeypatch.setattr(qt, 'OFFER_SOURCES', offer)
    assert qt.archives(tmp_path, {'qtbase': []}) == {'qtbase': made_archive}
    assert qt.members(made_archive) == {'LICENSES/MIT.txt': b'MIT\n'}
    made_archive.write_bytes(made_archive.read_bytes() + b'\0')
    with pytest.raises(SystemExit, match='not the archive'):
        qt.archives(tmp_path, {'qtbase': []})
    made_archive.unlink()
    with pytest.raises(SystemExit, match='missing'):
        qt.archives(tmp_path, {'qtbase': []})


def test_the_kept_text_is_pinned_for_the_qt_the_build_ships():
    path, script, digest = bi.MADE_LICENSES['Qt-third-party.txt']
    assert script == 'scripts/qt_third_party.py' and path == ROOT / 'installer/licenses/Qt-third-party.txt'
    data = path.read_bytes()
    assert bi.sha256(path) == digest and b'\r\n' not in data
    assert data.startswith(f'Qt {bi.QT_VERSION}: '.encode('utf-8'))
    offered = json.loads((ROOT / 'installer/offer-sources.json').read_text(encoding='utf-8'))
    assert offered['versions']['Qt'] == bi.QT_VERSION
    assert set(qt.LEFT_OUT) == set(qt.SHIPPED)
    for module in qt.SHIPPED:
        assert any(name.startswith(f'{module}-everywhere-src-{bi.QT_VERSION}.') for name in offered['files']), module
    # The kept text holds every part SHIPPED names, and only those.
    kept = re.findall(r'^In: Qt (\S+), \S+ \(Id (\S+)\)$', data.decode('utf-8'), re.M)
    assert data.decode('utf-8').count(f'\n{qt.RULE}\n') == len(kept)
    assert sorted(kept) == sorted((module, key.split('@')[0]) for module, keys in qt.SHIPPED.items() for key in keys)
    # A key with its folder names that folder's entry; each SAME_AS entry is named in a kept section.
    lines = data.decode('utf-8').splitlines()
    assert set(qt.SAME_AS) <= set(qt.SHIPPED)
    for module, keys in qt.SHIPPED.items():
        for key in [k for k in keys if '@' in k]:
            assert 'In: Qt {}, {} (Id {})'.format(module, *reversed(key.split('@', 1))) in lines, key
    # Each "Also in" line is a SAME_AS entry's, in the section of the entry it names.
    also = [i for i, line in enumerate(lines) if line.startswith('Also in: ')]
    assert len(also) == sum(len(pairs) for pairs in qt.SAME_AS.values())
    for module, pairs in qt.SAME_AS.items():
        for key, kept in pairs.items():
            ident, folder = key.split('@', 1) if '@' in key else (key, '')
            at = [i for i in also if lines[i].startswith(f'Also in: Qt {module}, {folder}') and f'(Id {ident})' in lines[i]]
            assert len(at) == 1, key
            section = next(line for line in reversed(lines[:at[0]]) if line.startswith('In: '))
            kept_id, kept_folder = kept.split('@', 1) if '@' in kept else (kept, '')
            assert section.startswith(f'In: Qt {module}, {kept_folder}') and section.endswith(f'(Id {kept_id})'), key


def test_the_script_writes_the_text_or_checks_the_kept_one(tmp_path, monkeypatch, capsys):
    made_archive = archive(tmp_path / 'qtbase-everywhere-src-6.0.0.tar.xz', 'qtbase-everywhere-src-6.0.0', {
        'src/3rdparty/a/qt_attribution.json': json.dumps(attribution(Id='one', LicenseFile='LICENSE')),
        'src/3rdparty/a/LICENSE': 'licence\n',
        'src/3rdparty/b/qt_attribution.json': json.dumps(attribution(Id='sib', LicenseFile='COPYING')),
        'src/3rdparty/b/COPYING': 'the\nlicence\n'})
    offer = tmp_path / 'offer-sources.json'
    offer.write_text(json.dumps({'versions': {'Qt': '6.0.0'}, 'files': {made_archive.name: {
        'sha256': hashlib.sha256(made_archive.read_bytes()).hexdigest()}}}), encoding='utf-8')
    monkeypatch.setattr(qt, 'OFFER_SOURCES', offer)
    monkeypatch.setattr(qt, 'SHIPPED', {'qtbase': ['one']})
    monkeypatch.setattr(qt, 'LEFT_OUT', {'qtbase': []})
    monkeypatch.setattr(qt, 'SAME_AS', {'qtbase': {'sib': 'one'}})
    out = tmp_path / 'Qt-third-party.txt'

    def run(*args):
        monkeypatch.setattr(sys, 'argv', ['qt_third_party.py', str(tmp_path), '--out', str(out), *args])
        return qt.main()

    assert run('--check') == 1 and not out.exists()
    assert run() == 0
    data = out.read_bytes()
    assert data.startswith(b'Qt 6.0.0: ') and hashlib.sha256(data).hexdigest() in capsys.readouterr().out
    assert b'\nAlso in: Qt qtbase, src/3rdparty/b (Id sib), with the same licence and copyright\n' in data
    assert run('--check') == 0 and out.read_bytes() == data
    assert 'the same as what the archives make' in capsys.readouterr().out
    out.write_bytes(data + b'edited\n')
    assert run('--check') == 1 and out.read_bytes() == data + b'edited\n'
