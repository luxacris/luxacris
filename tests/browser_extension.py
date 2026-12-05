# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Shared inputs for installed Chromium extension tests."""
from contextlib import contextmanager
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import sys
import time
import tomllib
import uuid
import zipfile

import pytest

import headless_browser as hb


@pytest.fixture(scope='session')
def browser_build(pytestconfig):
    archive = os.environ.get('LUXACRIS_EXTENSION_ZIP')
    bundle = os.environ.get('LUXACRIS_PLAYER_BUNDLE')
    if archive is None and bundle is None:
        description = 'checkout extension and player'
    else:
        if archive is None or bundle is None:
            missing = 'LUXACRIS_EXTENSION_ZIP' if archive is None else 'LUXACRIS_PLAYER_BUNDLE'
            pytest.fail(f'Set {missing} to use the release extension and player together.')
        archive, bundle = Path(archive), Path(bundle)
        expected = f'LuxAcris-Extension-{version()}.zip'
        assert archive.is_file() and archive.name == expected, f'LUXACRIS_EXTENSION_ZIP={archive}'
        info = json.loads((bundle / 'build-info.json').read_text(encoding='utf-8'))
        commit = info['source_commit']
        checkout = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=hb.ROOT, text=True).strip()
        remedy = (f'Bundle commit {commit}, checkout commit {checkout}. '
                  'Rebuild the release pair with scripts/build_release.py.')
        if commit != checkout:
            pytest.fail(remedy)
        # A core from before private settings would silently use the viewer's registry.
        sys.path.insert(0, str(hb.ROOT / 'scripts'))
        try:
            from build_installer import core_inputs, reusable_core
        finally:
            sys.path.pop(0)
        try:
            reusable_core(info['frozen_core'], version(), core_inputs())
        except SystemExit:
            pytest.fail(f'The frozen core differs from the checkout. {remedy}')
        description = f'{archive.name}, frozen player from {commit}'
    reporter = pytestconfig.pluginmanager.getplugin('terminalreporter')
    if reporter is not None:
        reporter.write_line(f'Browser check inputs: {description}')
    return archive, bundle


@pytest.fixture(params=['chrome', 'edge'])
def browser_name(request, browser_build):
    if os.name != 'nt':
        pytest.skip('the Chromium extension checks use Windows DevTools pipes')
    if not hb.executable(request.param):
        pytest.skip(f'{request.param} is not installed')
    pytest.importorskip('websockets.sync.client', reason='Chromium DevTools needs websockets.sync.client')
    return request.param


def version():
    with (hb.ROOT / 'pyproject.toml').open('rb') as project:
        return tomllib.load(project)['project']['version']


def host_registration(root, browser):
    from scripts import register_browser
    name = f'com.luxacris.test_{root.name}'
    key = str(PureWindowsPath(register_browser.KEYS[browser]).with_name(name))
    return name, key, root / 'app' / f'{browser}-native-host.json'


def discard(root):
    from scripts import register_browser
    for browser in ('edge', 'chrome'):
        _, key, manifest = host_registration(root, browser)
        if manifest.is_file():
            register_browser.unregister(key, manifest)
    if not hb.remove_profile(root):
        raise OSError(f'Could not remove browser scratch folder {root}')


@contextmanager
def session_folder(base):
    """The sibling claim disappears when Windows closes the owner's handle, even on termination."""
    base.mkdir(exist_ok=True, parents=True)
    flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_TEMPORARY
    for stale in base.iterdir():
        if not re.fullmatch('[0-9a-f]{16}', stale.name):
            continue
        try:
            claim = os.open(stale.with_suffix('.lock'), flags)
        except FileExistsError:
            continue
        try:
            if stale.is_dir() and not (stale.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                discard(stale)
        finally:
            os.close(claim)
    root = base / uuid.uuid4().hex[:16]
    claim = os.open(root.with_suffix('.lock'), flags)
    try:
        root.mkdir()
        try:
            yield root
        finally:
            discard(root)
    finally:
        os.close(claim)


@pytest.fixture
def browser_root(browser_name):
    # A direct child of the per-user local data folder, independent of TEMP, TMP and pytest's basetemp.
    with session_folder(Path(os.environ['LOCALAPPDATA']).resolve() / 'LuxAcris-browser-tests') as root:
        yield root


@pytest.fixture
def extension(browser_root, browser_build):
    dest = browser_root
    path, _ = browser_build
    if path is None:
        return shutil.copytree(hb.ROOT / 'edge-extension', dest / 'extension')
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
