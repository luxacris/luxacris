# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The old-IDs guard: no tracked text file of this tree holds an ID from before Lux Acris (the installer's old
AppId, the extension's old ID or any piece of its old key), with no exception. SVG files are text and are
scanned. The IDs come from tests/data/old_names.json by their hashes and are never spelled here
(docs/dev/names.md, "Old names")."""
import shutil

import pytest

import old_names as on

pytestmark = pytest.mark.skipif(shutil.which('git') is None or not (on.ROOT / '.git').exists(),
                                reason='the guard reads the tracked files from git')


def test_no_old_id_in_any_tracked_file():
    found = [f'{name}:{number}: {what}: {line[:160]}' for name, text in on.tracked_text_files()
             for number, line, what in on.hits(name, text)]
    assert not found, '\n'.join([f'{len(found)} old IDs (docs/dev/names.md, "Old names"):', *found[:200]])


def test_the_guard_sees_every_form(monkeypatch):
    """The hashed IDs whole, in any case for the AppId, and nothing else."""
    guid, extension = '0' * 8 + '-1111-2222-3333-' + '4' * 12, 'abcdefghijklmnopabcdefghijklmnop'
    monkeypatch.setattr(on, '_SHA', {'app_id': on.sha256(guid), 'extension_id': on.sha256(extension)})
    assert [what for _, _, what in on.hits('x.iss', f'AppId={{{{{guid.lower()}}}')] == ['the old AppId']
    assert [what for _, _, what in on.hits('x.py', f"ID = '{extension}'")] == ['the old extension ID']
    assert not on.hits('x.py', 'bcdefghijklmnopabcdefghijklmnopa')
    assert not on.hits('x.md', 'Lux Acris, luxacris-core.exe, LUXACRIS_INTEGRATION, mpv.exe')


def _old_key(monkeypatch):
    """A stand-in for the old extension key, with the guard's window hashes made from it as the data's are
    (the old key itself is never written in a tracked file): a 2048-bit RSA public key's form, the 44
    characters every such key starts with, 342 of its own and the shared end."""
    import base64
    import random
    import string
    rng = random.Random(20261022)
    head = base64.b64encode(bytes.fromhex('30820122300d06092a864886f70d01010105000382010f003082010a0282010100'))
    own = ''.join(rng.choice(string.ascii_letters + string.digits + '+/') for _ in range(342))
    key = head.decode() + own + 'IDAQAB'
    assert len(key) == 392 and key.startswith('MIIBIjAN')
    windows = frozenset(on.sha256(key[i:i + on.KEY_WINDOW])
                        for i in range(44, len(key) - 6 - on.KEY_WINDOW + 1, on.KEY_STEP))
    assert len(windows) == len(on._KEY_WINDOWS)     # the old key's form: as many windows as the data holds
    monkeypatch.setattr(on, '_KEY_WINDOWS', windows)
    return key


def _key_hits(tmp_path, name, text):
    """The guard's hits in a file written in `tmp_path` (a copy of the key is never written in the tree)."""
    path = tmp_path / name
    path.write_text(text, encoding='utf-8')
    return [what for _, _, what in on.hits(name, path.read_text(encoding='utf-8'))]


def test_the_guard_finds_any_piece_of_the_old_key(tmp_path, monkeypatch):
    """Its head, its tail and its middle; wrapped at 76 or 64 columns; in JSON with escaped slashes; and any
    KEY_PIECE characters past the 44 every 2048-bit RSA key shares."""
    import json
    import textwrap
    key = _old_key(monkeypatch)
    assert on.sha256(key[44:44 + on.KEY_WINDOW]) in on._KEY_WINDOWS
    found = ['the old extension key']
    assert _key_hits(tmp_path, 'head.txt', f'key: {key[:44 + on.KEY_PIECE]}') == found
    assert _key_hits(tmp_path, 'tail.txt', key[-on.KEY_PIECE - 6:]) == found
    assert _key_hits(tmp_path, 'whole.json', json.dumps({'key': key})) == found
    assert '\\/' in json.dumps({'key': key}).replace('/', '\\/')
    assert _key_hits(tmp_path, 'escaped.json', json.dumps({'key': key}).replace('/', '\\/')) == found
    assert _key_hits(tmp_path, 'newlines.json', json.dumps({'key': '\n'.join(textwrap.wrap(key, 64))})) == found
    for width in (76, 64, 40):
        wrapped = '-----BEGIN PUBLIC KEY-----\n' + '\n'.join(textwrap.wrap(key, width)) + '\n-----END PUBLIC KEY-----\n'
        assert _key_hits(tmp_path, f'k{width}.pem', wrapped) == found, width
        # found where its first 32 characters of its own start: past the 44 shared ones
        assert [number for number, _, _ in on.hits('k.pem', wrapped)] == [2 + 44 // width], width
    misses = [a for a in range(44, len(key) - 6 - on.KEY_PIECE + 1) if not on.old_key(key[a:a + on.KEY_PIECE])]
    assert not misses, misses
    assert not _key_hits(tmp_path, 'common.txt', key[:44] + key[-6:])


def test_the_new_key_is_not_the_old_one(tmp_path):
    """The extension's key now (its ID hngamgidfblpfhbdfbmfajahnjcmamhf) is not flagged, whole or in pieces."""
    import json
    key = json.loads((on.ROOT / 'edge-extension/manifest.json').read_text(encoding='utf-8'))['key']
    text = (on.ROOT / 'edge-extension/manifest.json').read_text(encoding='utf-8')
    assert not on.old_key(text) and not on.hits('edge-extension/manifest.json', text)
    assert not _key_hits(tmp_path, 'new.json', json.dumps({'key': key}).replace('/', '\\/'))


def test_the_data_holds_hashes_only():
    """The data file holds the three IDs' hashes and nothing else (no word, no allowed line)."""
    assert set(on.DATA) == {'about', 'sha256'} and set(on._SHA) == {'app_id', 'extension_id', 'extension_key_windows'}
