# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""scripts/check_site_downloads.py stops a publication that would hand out a missing or an older file. Offline: a
small site and answers made up here."""
import json

import pytest

from scripts import check_site_downloads as check

LATEST = check.RELEASES + 'latest'
SETUP = check.RELEASES + 'download/v1.2.3/LuxAcris-Setup-1.2.3-x64.exe'
SHADERS = check.RELEASES + 'download/v1.2.3/LuxAcris-Shader-Pack-1.2.3.zip'
ADD_ON = check.RELEASES + 'download/v1.0.0/LuxAcris-Firefox-1.0.0.xpi'


@pytest.fixture
def answers(tmp_path, monkeypatch):
    """Where GitHub sends a browser from each address (None: nowhere)."""
    data = json.dumps({'mainEntity': {'softwareVersion': '1.2.3', 'downloadUrl': SETUP}})
    (tmp_path / 'index.html').write_text(
        f'<script type="application/ld+json">{data}</script><a href="{SETUP}">Download</a>', encoding='utf-8')
    (tmp_path / 'shaders.html').write_text(f'<a class="file" href="{SHADERS}">Shaders</a>', encoding='utf-8')
    (tmp_path / 'llms.txt').write_text(f'- [Setup]({SETUP})\n- [Add-on]({ADD_ON})\n', encoding='utf-8')
    given = {LATEST: check.RELEASES + 'tag/v1.2.3',
             **dict.fromkeys((SETUP, SHADERS, ADD_ON), 'https://release-assets.example.com/file')}
    asked = []
    monkeypatch.setattr(check, 'SITE', tmp_path)
    monkeypatch.setattr(check, 'ask', lambda address: (asked.append(address), given[address])[1])
    monkeypatch.setattr(check, 'newest_firefox', lambda: ADD_ON)
    yield given
    assert sorted(asked) == sorted(given)                          # each file once, whichever page links it


def test_a_site_whose_files_are_all_there_passes(answers, capsys):
    assert check.main() == 0 and capsys.readouterr().out == 'every file the site hands out is there\n'


@pytest.mark.parametrize('address', [SETUP, SHADERS, ADD_ON])
def test_a_file_that_is_not_there_stops_it_wherever_it_is_linked(answers, capsys, address):
    answers[address] = None
    assert check.main() == 1 and capsys.readouterr().out == f'{address} is not there\n'


def test_a_site_that_names_another_version_than_the_latest_release_stops(answers, capsys):
    answers[LATEST] = check.RELEASES + 'tag/v1.3.0'
    assert check.main() == 1
    assert capsys.readouterr().out == ('the site names version 1.2.3, the latest release is '
                                       f'{check.RELEASES}tag/v1.3.0\n')


def test_an_older_firefox_add_on_than_firefox_updates_to_stops_it(answers, capsys, monkeypatch):
    monkeypatch.setattr(check, 'newest_firefox', lambda: ADD_ON.replace('1.0.0', '1.2.3'))
    assert check.main() == 1
    assert capsys.readouterr().out == (f'{ADD_ON} is not the newest signed add-on, '
                                       f"{ADD_ON.replace('1.0.0', '1.2.3')}\n")


def test_no_answer_stops_it(answers, capsys, monkeypatch):
    def unreachable():
        raise OSError('no route')
    monkeypatch.setattr(check, 'newest_firefox', unreachable)
    assert check.main() == 1 and capsys.readouterr().out == 'GitHub does not answer: no route\n'
