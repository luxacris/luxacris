# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""tests/media.py: the GPU tests' film spans by neutral name, read from the test media index; a missing
index, name or file skips the test and says why."""
import json

import pytest

import media


def index(tmp_path, monkeypatch, spans=None, missing=None):
    path = tmp_path / 'test-media.json'
    path.write_text(json.dumps({'spans': spans or {}, 'missing': missing or {}}), encoding='utf-8')
    monkeypatch.setenv('LUXACRIS_TEST_MEDIA', str(path))
    return path


def skipped(name, root=media.ROOT):
    with pytest.raises(pytest.skip.Exception) as e:
        media.span(name, root)
    return str(e.value)


def test_a_span_is_its_file_and_start(tmp_path, monkeypatch):
    clip = tmp_path / 'a.mkv'
    clip.write_bytes(b'')
    index(tmp_path, monkeypatch, {'dolby-vision-8.1': {'file': clip.as_posix(), 'start': 20.992}})
    assert media.span('dolby-vision-8.1') == (str(clip), 20.992)


def test_without_the_index_name_or_file_the_test_skips_and_says_why(tmp_path, monkeypatch):
    monkeypatch.setenv('LUXACRIS_TEST_MEDIA', str(tmp_path / 'none.json'))
    assert 'no test media index here' in skipped('x')
    index(tmp_path, monkeypatch, {'gone': {'file': (tmp_path / 'gone.mkv').as_posix(), 'start': 0}},
          {'absent': 'not prepared here (no segment)'})
    assert skipped('absent') == 'absent: not prepared here (no segment)'
    assert 'not in the test media index' in skipped('other')
    assert 'gone.mkv is missing' in skipped('gone')
    (tmp_path / 'test-media.json').write_text('{', encoding='utf-8')
    assert 'cannot be read' in skipped('x')


def test_a_linked_worktree_reads_its_main_checkouts_index(tmp_path, monkeypatch):
    monkeypatch.delenv('LUXACRIS_TEST_MEDIA', raising=False)
    main, tree = tmp_path / 'main', tmp_path / 'main' / 'trees' / 'w'
    gitdir = main / '.git' / 'worktrees' / 'w'
    gitdir.mkdir(parents=True)
    tree.mkdir(parents=True)
    (gitdir / 'commondir').write_text('../..\n', encoding='utf-8')
    (tree / '.git').write_text(f'gitdir: {gitdir.as_posix()}\n', encoding='utf-8')
    assert media.checkout(tree) == main.resolve()
    assert media.index_path(tree) == main.resolve() / '.cache' / 'test-media.json'
    assert media.checkout(main) == main                                  # the main checkout itself
    assert media.index_path(tmp_path / 'export') == tmp_path / 'export' / '.cache' / 'test-media.json'
