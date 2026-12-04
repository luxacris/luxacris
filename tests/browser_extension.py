# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Shared inputs for installed Chromium extension tests."""
import os
from pathlib import Path
import shutil
import time
import tomllib
import zipfile

import pytest

import headless_browser as hb


@pytest.fixture(params=['chrome', 'edge'])
def browser_name(request):
    if os.name != 'nt':
        pytest.skip('the Chromium extension checks use Windows DevTools pipes')
    if not hb.executable(request.param):
        pytest.skip(f'{request.param} is not installed')
    pytest.importorskip('websockets.sync.client', reason='Chromium DevTools needs websockets.sync.client')
    return request.param


def version():
    with (hb.ROOT / 'pyproject.toml').open('rb') as project:
        return tomllib.load(project)['project']['version']


@pytest.fixture(scope='module')
def extension(tmp_path_factory):
    dest = tmp_path_factory.mktemp('unpacked')
    archive = os.environ.get('LUXACRIS_EXTENSION_ZIP')
    if not archive:
        return shutil.copytree(hb.ROOT / 'edge-extension', dest / 'extension')
    path = Path(archive)
    assert path.name == f'LuxAcris-Extension-{version()}.zip', path
    with zipfile.ZipFile(path) as source:
        source.extractall(dest)
    folder = dest / path.stem
    readme = (folder / 'README.txt').read_text(encoding='utf-8')
    assert 'the folder named extension' in ' '.join(readme.split())
    assert (folder / 'extension' / 'manifest.json').is_file()
    return folder / 'extension'


def until(read, matches, seconds=15):
    deadline = time.monotonic() + seconds
    while True:
        value = read()
        if matches(value):
            return value
        if time.monotonic() >= deadline:
            raise AssertionError(f'last observed value: {value!r}')
        time.sleep(0.1)
