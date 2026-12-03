# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A source checkout's mpv (luxacris.config.checkout_mpv): with LUXACRIS_MPV unset, the player started from a
checkout runs the checkout's own build of the player's mpv (.tools/mpv-patched, the one the installer ships), checked
whole once per process; without it, or with a broken one, no mpv runs and the player says why and how to get it.
LUXACRIS_MPV overrides it, and an installed player keeps its own. The tests run the same build (conftest.TEST_MPV)."""
import json
import os
from pathlib import Path
import sys
import threading

import pytest

from luxacris import config, mpv_build, mpv_updates
from test_mpv_build import folder
from test_mpv_updates import own_build

ROOT = Path(__file__).resolve().parents[1]
GET = ('Get it with scripts/bootstrap.py (this version\'s release holds it), build it with '
       'installer/mpv-patches/build-mpv.sh (INSTALLER.md, "The player\'s mpv build") or set LUXACRIS_MPV; no '
       'other mpv is used in its place.')


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A source checkout at tmp_path: a stock .tools/mpv (shinchiro's record), on PATH too, and no .tools/mpv-patched
    yet; each test's lookups are its own (checkout_mpv checks once per process)."""
    monkeypatch.delenv('LUXACRIS_MPV', raising=False)
    monkeypatch.delattr(sys, 'frozen', raising=False)
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    monkeypatch.setattr('luxacris.vulkan_loader.prepare', lambda path: None)
    stock = folder(tmp_path / '.tools' / 'mpv', {'mpv.exe': b'stock', 'luxacris-install.json': json.dumps(
        {'repository': 'shinchiro/mpv-winbuild-cmake', 'release': '20260928'}).encode()})
    monkeypatch.setattr(config.shutil, 'which', lambda name: str(stock / 'mpv.exe'))
    clear = config.checkout_mpv.cache_clear         # (a test may stand in for checkout_mpv itself)
    clear()
    yield tmp_path
    clear()


def built(root, release='20261029', **change):
    files = {**own_build(release), **change}
    return folder(root / '.tools' / 'mpv-patched', files) / 'mpv.exe'


def refused(why):
    """config.executable('mpv')'s refusal: MissingBuild, a MissingOverride, with `why`."""
    with pytest.raises(config.MissingBuild) as caught:
        config.executable('mpv')
    assert isinstance(caught.value, config.MissingOverride)
    assert str(caught.value) == why and config.checkout_mpv() == (None, why)
    return why


def test_a_checkout_runs_its_own_whole_build(checkout):
    own = built(checkout)
    assert config.executable('mpv') == str(own) and config.checkout_mpv() == (str(own), '')
    assert mpv_updates.running_text(str(own)) == "mpv build 20261029 (this checkout's own build)"
    assert mpv_updates.overlay_line(str(own)) == "mpv: build 20261029 (this checkout's own build)"
    assert mpv_updates.planned_text() == "The players run mpv build 20261029 (this checkout's own build)."


def test_without_its_own_build_no_mpv_runs_and_the_player_says_how_to_get_it(checkout):
    """Never the stock .tools/mpv or PATH's in its place."""
    why = refused(f"The player's mpv build is not in this checkout: there is no .tools\\mpv-patched. {GET}")
    assert mpv_updates.planned_text() == why            # Browser setup's line says it too


def test_an_empty_build_folder_is_broken(checkout):
    (checkout / '.tools' / 'mpv-patched').mkdir()       # a build that stopped before writing anything
    refused("The player's mpv build in .tools\\mpv-patched is broken: it is not the player's own build: it has no "
            f"mpv.exe and no luxacris-install.json and no SHA256SUMS. {GET}")


@pytest.mark.parametrize('change,why', [
    ({'avcodec-63.dll': b'other'}, 'its files are not the set its SHA256SUMS lists'),
    ({'extra.dll': b'not listed'}, 'its files are not the set its SHA256SUMS lists'),
    ({mpv_build.RECORD: json.dumps({'release': '20261029', 'digest': 'sha256:' + '0' * 64}).encode()},
     'its luxacris-install.json is for another build'),
    ({mpv_build.SUMS: b''}, 'its files are not the set its SHA256SUMS lists'),
], ids=['changed-file', 'unlisted-file', 'record-for-other-sums', 'empty-sums'])
def test_a_broken_build_is_named_and_nothing_runs_in_its_place(checkout, change, why):
    built(checkout, **change)
    refused(f"The player's mpv build in .tools\\mpv-patched is broken: {why}. {GET}")


def test_a_record_without_a_release_tag_is_broken(checkout):
    files = own_build('20261029')
    record = json.loads(files[mpv_build.RECORD])
    folder(checkout / '.tools' / 'mpv-patched', {**files, mpv_build.RECORD: json.dumps(
        {**record, 'release': 'latest'}).encode()})
    refused(f"The player's mpv build in .tools\\mpv-patched is broken: its luxacris-install.json names no build. {GET}")


def test_a_build_that_cannot_be_read_is_said(checkout, monkeypatch):
    built(checkout)

    def unreadable(folder):
        raise PermissionError(13, 'Access is denied')
    monkeypatch.setattr(mpv_build, 'checked_build', unreadable)
    refused(f"The player's mpv build in .tools\\mpv-patched cannot be read (Access is denied). {GET}")


def test_the_build_is_checked_once_per_process(checkout, monkeypatch):
    """Hashed once (prefetch_mpv starts it at launch); later lookups take that answer, a later change unseen."""
    own = built(checkout)
    checks = []
    real = mpv_build.checked_build
    monkeypatch.setattr(mpv_build, 'checked_build', lambda folder: checks.append(folder) or real(folder))
    assert config.executable('mpv') == str(own)
    (checkout / '.tools' / 'mpv-patched' / 'vulkan-loader' / 'vulkan-1.dll').unlink()
    assert config.executable('mpv') == str(own) and len(checks) == 1


def test_a_build_made_after_the_message_is_found(checkout):
    """Only a whole build's answer is kept: a missing (or broken) one is looked at again, so a developer who builds
    after reading the message gets it at the next lookup (the single-instance player keeps its process)."""
    refused(f"The player's mpv build is not in this checkout: there is no .tools\\mpv-patched. {GET}")
    built(checkout, **{'avcodec-63.dll': b'half written'})
    refused(f"The player's mpv build in .tools\\mpv-patched is broken: its files are not the set its SHA256SUMS "
            f"lists. {GET}")
    own = built(checkout)
    assert config.executable('mpv') == str(own) and config.checkout_mpv() == (str(own), '')


def test_the_launch_checks_the_build_on_a_worker_thread(checkout, monkeypatch):
    own = built(checkout)
    started = []
    real = threading.Thread

    def thread(*args, **kwargs):
        started.append(kwargs.get('name'))
        return real(*args, **kwargs)
    monkeypatch.setattr(config.threading, 'Thread', thread)
    config.prefetch_mpv()
    assert started == ['checkout-mpv']
    assert config.checkout_mpv() == (str(own), '')          # waits for the worker's answer, or makes it
    monkeypatch.setenv('LUXACRIS_MPV', str(own))
    config.prefetch_mpv()
    monkeypatch.delenv('LUXACRIS_MPV')
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    config.prefetch_mpv()
    assert started == ['checkout-mpv']                      # nothing to check with the switch or installed


def test_a_build_older_than_the_marks_still_runs(checkout):
    """Its marks are not asked for: an older build lacks a newer patch's, and what needs one says so."""
    without = [mark.text for mark in mpv_build.MARKS if mark.patch.startswith('libplacebo-0008')]
    own = folder(checkout / '.tools' / 'mpv-patched', own_build('20261024', without=without)) / 'mpv.exe'
    assert config.executable('mpv') == str(own)
    assert any(mark.patch.startswith('libplacebo-0008') for mark in mpv_build.running_lacks(str(own)))


def test_the_checkouts_build_runs_whatever_release_its_record_names(checkout):
    """The build the checkout has, not the one the installer pins: named by its own record."""
    for release in ('20261024', '20261231'):
        config.checkout_mpv.cache_clear()
        own = built(checkout, release)
        assert config.executable('mpv') == str(own)
        assert mpv_updates.running_text(str(own)) == f"mpv build {release} (this checkout's own build)"


def test_luxacris_mpv_overrides_the_checkouts_build(checkout, monkeypatch, tmp_path):
    built(checkout)
    other = folder(tmp_path / 'other', {'mpv.exe': b'other', 'luxacris-install.json': b'{"release": "20261024"}'})
    monkeypatch.setenv('LUXACRIS_MPV', str(other / 'mpv.exe'))
    assert config.executable('mpv') == str((other / 'mpv.exe').resolve())
    assert mpv_updates.running_text(str(other / 'mpv.exe')) == 'mpv build 20261024 (LUXACRIS_MPV)'
    monkeypatch.setenv('LUXACRIS_MPV', str(tmp_path / 'gone' / 'mpv.exe'))
    with pytest.raises(config.MissingOverride) as caught:
        config.executable('mpv')                    # never the checkout's build in its place
    assert not isinstance(caught.value, config.MissingBuild)
    assert mpv_updates.planned_text() is None       # Browser setup: the players say so when they start


def test_an_installed_player_keeps_its_bundled_mpv(checkout, monkeypatch):
    """A frozen bundle has no .tools/mpv-patched; were one there, its .tools/mpv still runs."""
    built(checkout)
    monkeypatch.setattr(mpv_updates, 'updated_mpv', lambda: None)
    monkeypatch.setattr(sys, 'executable', str(checkout / 'LuxAcris.exe'))
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    assert config.executable('mpv') == str(checkout / '.tools' / 'mpv' / 'mpv.exe')


def backend_on(monkeypatch, path):
    from luxacris import backend as backend_module
    from luxacris.backend import MpvBackend
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(backend_module, 'executable', lambda name: str(path))
    monkeypatch.setattr('luxacris.vulkan_loader.problem', lambda path: '')
    backend = MpvBackend()
    notes, errors = [], []
    backend.note = notes.append
    backend.error.connect(errors.append)
    monkeypatch.setattr(backend.process, 'start', lambda *args: None)
    return backend, notes, errors


def test_the_backend_notes_which_mpv_runs_and_the_overlay_keeps_it(checkout, monkeypatch):
    """The Playback log names the mpv a checkout's player starts, once per executable; the I overlay's line is what
    the backend said then (MpvBackend.mpv_text), never looked up again at a refresh."""
    from luxacris.player_info import InfoMixin
    own = built(checkout)
    backend, notes, _ = backend_on(monkeypatch, own)
    backend.start(0)
    backend.start(0)
    assert notes == ["Player: mpv build 20261029 (this checkout's own build)"]
    window = type('Window', (), {'backend': backend, 'mpv_line': InfoMixin.mpv_line})()
    looked_up = []
    monkeypatch.setattr(mpv_updates, 'running_text', lambda path: looked_up.append(path))
    monkeypatch.setattr(config, 'checkout_mpv', lambda root=None: looked_up.append(root))
    assert window.mpv_line() == "mpv: build 20261029 (this checkout's own build)" and looked_up == []


def test_the_backend_stops_without_the_build_and_says_why(checkout, monkeypatch):
    from luxacris import backend as backend_module
    backend, notes, errors = backend_on(monkeypatch, None)
    monkeypatch.setattr(backend_module, 'executable', config.executable)
    backend.start(0)
    assert backend.failed and backend.mpv_path is None and notes == []
    assert errors == [f"The player's mpv build is not in this checkout: there is no .tools\\mpv-patched. {GET}"]


def test_the_diagnostics_name_the_mpv_build(checkout, monkeypatch):
    from luxacris import diagnostics
    monkeypatch.setattr(diagnostics, 'collect', lambda parts, limit=None: ({}, {}))
    monkeypatch.setattr('luxacris.vulkan_loader.describe', lambda path: "Windows' own")
    monkeypatch.setattr('luxacris.vulkan_loader.problem', lambda path: '')
    info = diagnostics.report(check=False)
    why = f"The player's mpv build is not in this checkout: there is no .tools\\mpv-patched. {GET}"
    assert 'mpv' not in info and info['mpv_version'] == {'ok': False, 'output': why}
    assert f'mpv: {why}' in diagnostics.system_lines(info)
    config.checkout_mpv.cache_clear()
    own = built(checkout)
    info = diagnostics.report(check=False)
    assert info['mpv'] == "mpv build 20261029 (this checkout's own build)"
    assert "mpv build: 20261029 (this checkout's own build)" in diagnostics.system_lines(info)
    assert f'mpv build: none recorded · ({own})' in diagnostics.system_lines({'mpv': f'mpv ({own})'})


def test_the_tests_run_the_players_build():
    """conftest pins LUXACRIS_MPV to the checkout's .tools/mpv-patched where the caller set none: the tests' own mpv
    starts and the players they start run one build, the one the players run."""
    import conftest
    assert Path(conftest.TEST_MPV) == ROOT / '.tools' / 'mpv-patched' / 'mpv.exe'
    if not Path(conftest.TEST_MPV).is_file():
        pytest.skip("no .tools/mpv-patched in this checkout")
    assert os.environ.get('LUXACRIS_MPV')
