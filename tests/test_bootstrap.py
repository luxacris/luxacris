# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""scripts/bootstrap.py installs the player's own mpv build, taken only when it is the build the repository pins,
and pinned runtimes, each a fixed release checked against its pinned SHA-256 (no network here: the download is a
stand-in)."""
import hashlib
import io
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import bootstrap  # noqa: E402
import build_installer  # noqa: E402
from luxacris import config, deno_runtime, mpv_build, release_check  # noqa: E402
from test_mpv_build import folder  # noqa: E402
from test_mpv_updates import own_build, with_records  # noqa: E402


def zipped(name, data):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        z.writestr(name, data)
    return out.getvalue()


def test_the_pins_are_the_products():
    """Deno is the release the players download (one source); mpv is only the player's own build, the one the
    installer ships, from this version's release."""
    assert bootstrap.PINS['deno'][1:4] == (f'v{deno_runtime.DENO_VERSION}', deno_runtime.DENO_ASSET,
                                           deno_runtime.DENO_ZIP_SHA256)
    assert list(bootstrap.PINS) == ['deno']                         # no other mpv is fetched
    assert bootstrap.MPV_RELEASE == build_installer.MPV_RELEASE
    assert bootstrap.SUMS == ROOT / 'installer/mpv-patches/SHA256SUMS'
    import tomllib
    assert bootstrap.app_version() == tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']['version']
    for pin in bootstrap.PINS.values():
        assert re.fullmatch(r'[0-9a-f]{64}', pin[3]), pin


def built(tmp_path, release='20261015', files=None):
    """An archive of the player's own mpv build `release` (as scripts/mpv_update.py packs it) and the
    SHA256SUMS that pins it."""
    files = own_build(release) if files is None else files
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as z:
        for name, content in files.items():
            z.writestr(name, content)
    sums = tmp_path / 'SHA256SUMS'
    sums.write_bytes(own_build(release)['SHA256SUMS'])
    return data.getvalue(), sums


def test_the_players_mpv_build_comes_from_this_versions_release(tmp_path, monkeypatch):
    data, sums = built(tmp_path)
    urls = []
    monkeypatch.setattr(bootstrap, 'request', lambda url: urls.append(url) or io.BytesIO(data))
    tools = tmp_path / 'tools'
    assert bootstrap.install_mpv(tools, '20261015', '1.2.3', sums) is True
    assert urls == [f'https://github.com/{release_check.REPOSITORY}/releases/download/v1.2.3/LuxAcris-mpv-20261015.zip']
    target = tools / config.CHECKOUT_MPV
    assert {p.relative_to(target).as_posix() for p in target.rglob('*') if p.is_file()} == set(own_build('20261015'))
    assert sorted(p.name for p in tools.iterdir()) == ['downloads', config.CHECKOUT_MPV]     # nothing staged left
    assert bootstrap.install_mpv(tools, '20261015', '1.2.3', sums) is True      # there: nothing to do
    assert len(urls) == 1
    shutil.rmtree(target)
    assert bootstrap.install_mpv(tools, '20261015', '1.2.3', sums) is True      # the kept archive: no download
    assert len(urls) == 1


def test_an_archive_that_is_not_the_pinned_build_installs_nothing(tmp_path, monkeypatch):
    """Another build, one lacking a patch mark, or files other than SHA256SUMS lists: refused, nothing installed."""
    _, sums = built(tmp_path)
    for number, files in enumerate((own_build('20261016'), own_build('20261015', without=(mpv_build.MARKS[-1].text,)),
                                    {**own_build('20261015'), 'extra.dll': b'x'}, {'mpv.exe': b'MZ stock'})):
        tools = tmp_path / f'tools-{number}'
        data = _zip(files)
        monkeypatch.setattr(bootstrap, 'request', lambda url, data=data: io.BytesIO(data))
        with pytest.raises(RuntimeError, match="not the player's mpv build 20261015"):
            bootstrap.install_mpv(tools, '20261015', '1.2.3', sums)
        assert not (tools / config.CHECKOUT_MPV).exists()
        assert sorted(p.name for p in tools.iterdir()) == ['downloads']
        assert not any((tools / 'downloads').iterdir())            # the refused download is not kept
    tools = tmp_path / 'by-hand'                                   # one put there by hand is
    (tools / 'downloads').mkdir(parents=True)
    (tools / 'downloads' / 'LuxAcris-mpv-20261015.zip').write_bytes(b'not a zip')
    monkeypatch.setattr(bootstrap, 'request', lambda url: pytest.fail('downloaded over an archive put there'))
    with pytest.raises(RuntimeError, match='cannot be unpacked.*remove it to download it from the release'):
        bootstrap.install_mpv(tools, '20261015', '1.2.3', sums)
    assert (tools / 'downloads' / 'LuxAcris-mpv-20261015.zip').read_bytes() == b'not a zip'


def test_the_archive_scripts_mpv_update_packs_is_the_one_installed(tmp_path, monkeypatch):
    """build_release's archive (mpv_update.py pack) installs as it is; a larger one than an mpv build may be, or
    one with a file the pinned build does not have, writes nothing; a killed run's staging folder is swept, the
    other folders in .tools are left."""
    import mpv_update
    _, sums = built(tmp_path)
    folder(tmp_path / 'build', own_build('20261015'))
    mpv_update.pack(tmp_path / 'build', tmp_path / 'packed.zip')
    with zipfile.ZipFile(tmp_path / 'packed.zip', 'a') as z:          # the release's archive carries its offer
        z.writestr(bootstrap.OFFER, 'Source code offer')
    data = (tmp_path / 'packed.zip').read_bytes()
    monkeypatch.setattr(bootstrap, 'request', lambda url: io.BytesIO(data))
    tools = tmp_path / 'tools'
    (tools / f'{bootstrap.STAGING}killed' / config.CHECKOUT_MPV).mkdir(parents=True)
    (tools / f'{config.CHECKOUT_MPV}-20261112').mkdir()                  # a trial build beside it: kept
    assert bootstrap.install_mpv(tools, '20261015', '1.2.3', sums) is True
    assert sorted(p.name for p in tools.iterdir()) == ['downloads', config.CHECKOUT_MPV, f'{config.CHECKOUT_MPV}-20261112']
    assert not (tools / config.CHECKOUT_MPV / bootstrap.OFFER).exists()   # not installed
    monkeypatch.setattr(bootstrap.mpv_updates, 'LIMIT', len(data) - 1)
    with pytest.raises(RuntimeError, match='larger than an mpv build may be'):
        bootstrap.install_mpv(tmp_path / 'small', '20261015', '1.2.3', sums)
    assert sorted(p.name for p in (tmp_path / 'small').iterdir()) == ['downloads']
    monkeypatch.undo()
    big = _zip({**own_build('20261015'), 'filler.bin': b'x' * 1000})
    monkeypatch.setattr(bootstrap, 'request', lambda url: io.BytesIO(big))
    written = []
    monkeypatch.setattr(bootstrap.mpv_updates, 'unpack', lambda *a: written.append(a))
    with pytest.raises(RuntimeError, match='files the pinned build does not have: filler.bin'):
        bootstrap.install_mpv(tmp_path / 'extra', '20261015', '1.2.3', sums)
    assert written == []


def test_a_held_file_is_waited_for_before_the_move(tmp_path, monkeypatch):
    staged, target, calls = tmp_path / 'staged', tmp_path / 'target', []
    staged.mkdir()
    real = Path.rename

    def rename(self, to):
        calls.append(to)
        if len(calls) < 3:
            raise PermissionError('in use')
        return real(self, to)
    monkeypatch.setattr(Path, 'rename', rename)
    bootstrap.move(staged, target, wait_s=0)
    assert target.is_dir() and len(calls) == 3
    staged.mkdir()
    calls.clear()
    monkeypatch.setattr(Path, 'rename', lambda self, to: (_ for _ in ()).throw(PermissionError('in use')))
    with pytest.raises(PermissionError):
        bootstrap.move(staged, tmp_path / 'other', tries=2, wait_s=0)


def test_each_runtime_installs_on_its_own(monkeypatch, capsys):
    """mpv's step stopping (no release yet) still installs Deno, says why and ends with 1."""
    import urllib.error
    done = []

    def no_release():
        raise SystemExit('The release v1.0.0 has no LuxAcris-mpv-20261112.zip')
    monkeypatch.setattr(bootstrap, 'install_mpv', no_release)
    monkeypatch.setattr(bootstrap, 'install', lambda name: done.append(name) or True)
    assert bootstrap.main() == 1 and done == list(bootstrap.PINS)
    assert 'has no LuxAcris-mpv-20261112.zip' in capsys.readouterr().err
    monkeypatch.setattr(bootstrap, 'install_mpv', lambda: True)
    assert bootstrap.main() == 0

    def busy():
        raise urllib.error.HTTPError('https://github.com', 503, 'Busy', {}, None)
    monkeypatch.setattr(bootstrap, 'install_mpv', busy)
    done.clear()
    assert bootstrap.main() == 1 and done == list(bootstrap.PINS)      # a network error too


def test_a_build_the_repository_does_not_pin_is_refused(tmp_path, monkeypatch):
    """The player's own build 20261015, but not the files this repository's SHA256SUMS lists (a rebuild)."""
    _, sums = built(tmp_path)
    rebuilt = with_records({**own_build('20261015'), 'licenses/mpv/LICENSE.GPL': b'GPL, again'}, '20261015')
    monkeypatch.setattr(bootstrap, 'request', lambda url: io.BytesIO(_zip(rebuilt)))
    with pytest.raises(RuntimeError, match='not the ones installer/mpv-patches/SHA256SUMS lists'):
        bootstrap.install_mpv(tmp_path / 'tools', '20261015', '1.2.3', sums)


def _zip(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as z:
        for name, content in files.items():
            z.writestr(name, content)
    return data.getvalue()


def test_a_build_already_there_is_kept_unless_it_is_the_pinned_one(tmp_path, monkeypatch, capsys):
    _, sums = built(tmp_path)
    monkeypatch.setattr(bootstrap, 'request', lambda url: pytest.fail('downloaded over a kept build'))
    tools = tmp_path / 'tools'
    folder(tools / config.CHECKOUT_MPV, own_build('20261014'))         # an older build of the player's
    assert bootstrap.install_mpv(tools, '20261015', '1.2.3', sums) is False
    assert 'is not the player\'s mpv build 20261015' in capsys.readouterr().err
    assert (tools / config.CHECKOUT_MPV / 'mpv.exe').read_bytes().startswith(b'mpv 20261014')
    stock = tmp_path / 'stock-tools'
    folder(stock / config.CHECKOUT_MPV, {'mpv.exe': b'MZ stock'})     # a stock mpv put there
    assert bootstrap.install_mpv(stock, '20261015', '1.2.3', sums) is False
    assert "not the player's own build" in capsys.readouterr().err
    assert (stock / config.CHECKOUT_MPV / 'mpv.exe').read_bytes() == b'MZ stock'


def test_a_release_without_the_build_stops_with_how_to_get_it(tmp_path, monkeypatch):
    """A version not released yet (or a build newer than its release's): the 404 says to build it or where to put
    the archive."""
    import urllib.error
    _, sums = built(tmp_path)

    def gone(url):
        raise urllib.error.HTTPError(url, 404, 'Not Found', {}, None)
    monkeypatch.setattr(bootstrap, 'request', gone)
    with pytest.raises(SystemExit) as stop:
        bootstrap.install_mpv(tmp_path / 'tools', '20261015', '1.2.3', sums)
    message = str(stop.value)
    assert 'v1.2.3 has no LuxAcris-mpv-20261015.zip' in message and 'build-mpv.sh' in message
    assert str(tmp_path / 'tools' / 'downloads' / 'LuxAcris-mpv-20261015.zip') in message
    assert not (tmp_path / 'tools' / config.CHECKOUT_MPV).exists()

    def busy(url):
        raise urllib.error.HTTPError(url, 503, 'Busy', {}, None)
    monkeypatch.setattr(bootstrap, 'request', busy)
    with pytest.raises(urllib.error.HTTPError):                # anything else is not taken for a missing build
        bootstrap.install_mpv(tmp_path / 'tools', '20261015', '1.2.3', sums)


def test_a_pinned_download_is_installed_and_recorded(tmp_path, monkeypatch):
    data = zipped('deno.exe', b'MZ')
    urls = []
    monkeypatch.setitem(bootstrap.PINS, 'deno', ('denoland/deno', 'v9.9.9', 'deno.zip',
                                                 hashlib.sha256(data).hexdigest(), 'deno.exe'))
    monkeypatch.setattr(bootstrap, 'request', lambda url: urls.append(url) or io.BytesIO(data))
    bootstrap.install('deno', tools=tmp_path)
    assert urls == ['https://github.com/denoland/deno/releases/download/v9.9.9/deno.zip']
    assert (tmp_path / 'deno/deno.exe').read_bytes() == b'MZ'
    record = json.loads((tmp_path / 'deno/luxacris-install.json').read_text(encoding='utf-8'))
    assert record == {'repository': 'denoland/deno', 'release': 'v9.9.9', 'url': urls[0],
                      'digest': 'sha256:' + hashlib.sha256(data).hexdigest()}
    assert bootstrap.install('deno', tools=tmp_path)    # the pinned file is there: nothing to do
    (tmp_path / 'deno/deno.exe').unlink()
    bootstrap.install('deno', tools=tmp_path)           # the cached archive: no second download
    assert len(urls) == 1


def test_another_build_already_there_is_reported_and_kept(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(bootstrap.PINS, 'deno', ('denoland/deno', 'v9.9.9', 'deno.zip', '1' * 64, 'deno.exe'))
    monkeypatch.setattr(bootstrap, 'request', lambda url: pytest.fail('downloaded over a kept build'))
    (tmp_path / 'deno').mkdir()
    (tmp_path / 'deno/deno.exe').write_bytes(b'MZ old')
    assert bootstrap.install('deno', tools=tmp_path) is False         # no record: an older, unpinned install
    assert 'no install record' in capsys.readouterr().err
    (tmp_path / 'deno/luxacris-install.json').write_text(json.dumps({'digest': 'sha256:' + '2' * 64}))
    assert bootstrap.install('deno', tools=tmp_path) is False
    assert '2' * 64 in capsys.readouterr().err and (tmp_path / 'deno/deno.exe').read_bytes() == b'MZ old'
    (tmp_path / 'deno/luxacris-install.json').write_text(json.dumps({'digest': 'sha256:' + '1' * 64}))
    assert bootstrap.install('deno', tools=tmp_path) is True


def test_a_pinned_file_gone_from_github_stops_with_where_to_get_it(tmp_path, monkeypatch):
    """A pinned file's 404 says where the same file can come from."""
    import urllib.error

    def gone(url):
        raise urllib.error.HTTPError(url, 404, 'Not Found', {}, None)
    monkeypatch.setattr(bootstrap, 'request', gone)
    with pytest.raises(SystemExit) as stop:
        bootstrap.install('deno', tools=tmp_path)
    message = str(stop.value)
    assert 'gone from GitHub' in message and bootstrap.PINS['deno'][3] in message
    assert str(tmp_path / 'downloads' / bootstrap.PINS['deno'][2]) in message
    assert not (tmp_path / 'deno').exists()

    def busy(url):
        raise urllib.error.HTTPError(url, 503, 'Busy', {}, None)
    monkeypatch.setattr(bootstrap, 'request', busy)
    with pytest.raises(urllib.error.HTTPError):                # anything else is not taken for a gone file
        bootstrap.install('deno', tools=tmp_path)


def test_another_file_than_the_pinned_one_is_refused(tmp_path, monkeypatch):
    monkeypatch.setitem(bootstrap.PINS, 'deno', ('denoland/deno', 'v9.9.9', 'deno.zip', '0' * 64, 'deno.exe'))
    monkeypatch.setattr(bootstrap, 'request', lambda url: io.BytesIO(zipped('deno.exe', b'MZ')))
    with pytest.raises(RuntimeError, match='Checksum mismatch'):
        bootstrap.install('deno', tools=tmp_path)
    assert not (tmp_path / 'deno').exists()
