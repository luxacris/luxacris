# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The mpv security updater (luxacris/mpv_updates.py, docs/dev/mpv-updates.md): signed manifest,
trusted hosts, staging with digests and a smoke test, activation at the next start only, fallback
after failed starts, pruning, and what the user sees. Every key is a throwaway made here; nothing
contacts a network (download is replaced), and the real smoke test is in test_mpv_updates_mpv.py."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
import urllib.request  # noqa: F401 (updates.urllib.request below: component_updates imports it only to fetch)
import zipfile

import pytest

from luxacris import component_updates as updates
from luxacris import mpv_build
from luxacris import mpv_updates as m

HOST = 'https://updates.example.test/luxacris/mpv-update.json'
ARCHIVE = 'https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/{build}/mpv-x86_64-{build}-git-0123456789.zip'
BUNDLED = '20260928'


def new_key():
    from Cryptodome.PublicKey import ECC
    key = ECC.generate(curve='ed25519')
    return key, key.public_key().export_key(format='raw').hex()


def archive_bytes(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


PLACEBO_DLL = 'libplacebo-372.dll'
UNLISTED = 'doc/manual.pdf'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def marks(kind, without=()):
    return b' '.join(mark.text.encode() for mark in mpv_build.MARKS if mark.file == kind and mark.text not in without)


def own_build(build, without=(), dll=PLACEBO_DLL):
    """The player's own mpv build `build` as build-mpv.sh lays it out: mpv.exe that loads its libplacebo DLL,
    the DLL, another DLL and a licence, each with the patch marks (mpv_build.MARKS) but those in `without`,
    SHA256SUMS of them and luxacris-install.json naming the release and that file's digest."""
    files = {'mpv.exe': f'mpv {build} imports {dll} '.encode() + marks('mpv.exe', without),
             dll: b'libplacebo ' + marks('libplacebo', without), 'avcodec-63.dll': b'ffmpeg ' + marks('avcodec', without),
             'licenses/mpv/LICENSE.GPL': b'GPL', 'vulkan-loader/vulkan-1.dll': b'loader'}
    return with_records(files, build)


def with_records(files, build):
    files = {name: data for name, data in files.items() if name not in (mpv_build.SUMS, mpv_build.RECORD)}
    sums = ''.join(f'{sha(data)}  {name}\n' for name, data in sorted(files.items())).encode()
    return {**files, mpv_build.SUMS: sums,
            mpv_build.RECORD: json.dumps({'release': build, 'digest': 'sha256:' + sha(sums)}).encode()}


def payload(build):
    """An update's archive: the build, and a file outside it that the players never extract."""
    return {**own_build(build), UNLISTED: b'not listed'}


def listed(files):
    return {name: sha(data) for name, data in files.items() if name != UNLISTED}


class Server:
    """The manifest host and the archive host: a dict of URL -> bytes, and the URLs asked for."""

    def __init__(self, monkeypatch):
        self.files, self.calls = {}, []
        monkeypatch.setattr(m, 'download', self.download)

    def download(self, url, limit, manifest_url=None):
        self.calls.append(url)
        if not m.trusted_archive(url, manifest_url):
            raise ValueError('Refusing an untrusted update address')
        if url not in self.files:
            raise ConnectionError('offline')
        data = self.files[url]
        if len(data) > limit:
            raise ValueError('Update is larger than expected')
        return data


@pytest.fixture
def env(tmp_path, monkeypatch):
    """An installed player (build-info.json, .tools/mpv with its provenance) whose mpv updater has
    a manifest host and a throwaway key; `publish` signs and serves a build."""
    key, public = new_key()
    monkeypatch.setattr(m, 'MANIFEST_URL', HOST)
    monkeypatch.setattr(m, 'PUBLIC_KEYS', (public,))
    root = tmp_path / 'app'
    (root / '.tools' / 'mpv').mkdir(parents=True)
    (root / '.tools' / 'mpv' / 'mpv.exe').write_bytes(b'installed mpv')
    (root / '.tools' / 'mpv' / 'luxacris-install.json').write_text(json.dumps({'release': BUNDLED}))
    (root / 'build-info.json').write_text(json.dumps({'version': '0.11.0', 'mpv': {'release': BUNDLED}}))
    from luxacris import config
    monkeypatch.setattr(config, 'ROOT', root)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.delenv('LUXACRIS_MPV', raising=False)
    monkeypatch.setattr(m, 'enabled', lambda: True)
    cache = tmp_path / 'Updates' / 'mpv'
    monkeypatch.setattr(m, 'cache_root', lambda: cache)
    smoke = []
    monkeypatch.setattr(m, 'smoke_test', lambda mpv, version: smoke.append((Path(mpv), version)))
    server = Server(monkeypatch)
    sequence = [1000]

    def publish(build, key=key, contents=None, **changes):
        files = payload(build) if contents is None else contents
        data = archive_bytes(files)
        url = ARCHIVE.format(build=build)
        manifest = {'component': 'mpv', 'build': build, 'mpv_version': f'v0.41.0-{build}', 'urls': [url],
                    'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
                    'files': listed(files),
                    'notice': 'Fixes a demuxer bug', 'sequence': sequence[0],
                    # the checks' clock runs from 0 (WEEK * 3 ...): issued at 1000 s and up, for 90 days
                    'issued': m.stamp(sequence[0]), 'expires': m.stamp(sequence[0] + m.VALIDITY_LIMIT)}
        sequence[0] += 1
        manifest.update(changes)
        server.files[HOST] = m.signed(manifest, key)
        server.files[url] = data
        return manifest

    def check(now=updates.WEEK * 3, version='0.11.0'):
        m.check_for_update(cache, BUNDLED, version, now=now)
        return updates.read_state(cache)

    reset()
    yield SimpleNamespace(root=root, cache=cache, key=key, public=public, server=server, smoke=smoke,
                          publish=publish, check=check, installed=root / '.tools' / 'mpv' / 'mpv.exe')
    reset()


def reset():
    m.selected_mpv.cache_clear()
    m._installed_build.cache_clear()
    m._set_aside.cache_clear()
    m._FALLBACK.clear()
    m._PENDING.clear()
    m._STARTED.clear()
    while m._IN_USE:
        m._IN_USE.pop().close()


def new_session():
    """The next start of a player: a new process selects again (its held files are released)."""
    reset()


# ------------------------------------------------------------------ off until configured

def test_the_placeholder_host_or_a_missing_key_keeps_the_check_off_and_says_why(tmp_path, monkeypatch):
    assert m.MANIFEST_URL == m.MANIFEST_PLACEHOLDER and m.PUBLIC_KEYS == ()
    assert m.off_reason() == 'this version of the player has no update address yet'
    assert m.off_reason(HOST, ()) == 'this version of the player has no update signing key yet'
    assert m.off_reason(HOST, ('00' * 32,)) == ''
    assert m.status_text() == 'mpv security updates are off: this version of the player has no update address yet.'
    monkeypatch.setattr(updates, 'fetch', lambda *a, **k: pytest.fail('no network call while off'))
    m.check_for_update(tmp_path, BUNDLED, '0.11.0', now=updates.WEEK * 3)
    assert not (tmp_path / 'state.json').exists()
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(m.threading, 'Thread', lambda *a, **k: pytest.fail('no check thread while off'))
    m.start_optional_update()
    m.selected_mpv.cache_clear()
    assert m.selected_mpv() is None
    m.selected_mpv.cache_clear()


def test_the_setting_is_on_by_default_and_its_own(monkeypatch):
    asked = []

    class Settings:
        def __init__(self, *args):
            asked.append(args)

        def value(self, key, default, type):
            asked.append(key)
            return default
    from luxacris import settings_check
    monkeypatch.setattr(settings_check, 'open_store', lambda scope: Settings(*scope))
    assert m.enabled() is True
    assert asked == [('LuxAcris', 'Maintenance'), 'updateMpv']      # not yt-dlp's updateExtractor


# ------------------------------------------------------------------ the signed manifest

def test_only_a_manifest_signed_with_the_players_key_is_trusted(env):
    manifest = env.publish('20261015')
    envelope = env.server.files[HOST]
    assert m.verified_manifest(envelope, (env.public,), HOST) == manifest
    other, other_public = new_key()
    with pytest.raises(ValueError, match="not signed with the player's key"):
        m.verified_manifest(m.signed(manifest, other), (env.public,), HOST)
    # a rotated key: either one verifies
    assert m.verified_manifest(m.signed(manifest, other), (env.public, other_public), HOST)['build'] == '20261015'
    tampered = json.loads(envelope)
    tampered['manifest'] = tampered['manifest'].replace('20261015', '20261016')
    with pytest.raises(ValueError, match='not signed'):
        m.verified_manifest(json.dumps(tampered).encode(), (env.public,), HOST)
    for broken in (b'not json', b'[]', json.dumps({**json.loads(envelope), 'format': 2}).encode(),
                   json.dumps({**json.loads(envelope), 'signature': 'ab'}).encode()):
        with pytest.raises(ValueError, match='malformed'):
            m.verified_manifest(broken, (env.public,), HOST)


GOOD = {'component': 'mpv', 'build': '20261015', 'mpv_version': 'v0.41.0-1100-gabcdef', 'size': 10,
        'urls': ['https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/20261015/mpv.7z'],
        'sha256': 'a' * 64, 'files': {'mpv.exe': 'b' * 64, 'mpv.com': 'c' * 64}, 'sequence': 1,
        'issued': '2026-10-21T12:00:00Z', 'expires': '2026-11-20T12:00:00Z'}


@pytest.mark.parametrize('change', [
    {'component': 'yt-dlp'}, {'build': '2026-10-15'}, {'build': '20261340'}, {'mpv_version': ''},
    {'urls': ['http://github.com/mpv.7z']}, {'urls': ['https://evil.example/mpv.7z']},
    {'urls': ['https://github.com:8443/mpv.7z']}, {'urls': ['https://user@github.com/mpv.7z']},
    {'urls': []}, {'urls': 'https://github.com/mpv.7z'}, {'size': 0}, {'size': m.LIMIT + 1}, {'size': '10'},
    {'sha256': 'A' * 64}, {'files': {'mpv.com': 'c' * 64}}, {'files': {'mpv.exe': 'b' * 64, '../x.dll': 'c' * 64}},
    {'files': {'mpv.exe': 'b' * 64, 'C:/x.dll': 'c' * 64}}, {'files': {'mpv.exe': 'short'}},
    {'files': {'mpv.exe': 'b' * 64, 'signed-manifest.json': 'c' * 64}},
    {'min_app': 'latest'}, {'notice': 'x' * (m.NOTICE_LIMIT + 1)},
    {'sequence': 0}, {'sequence': '5'}, {'sequence': True}, {'sequence': 2 ** 60}, {'sequence': None},
    {'issued': '2026-10-21'}, {'issued': '2026-10-21T12:00:00+01:00'}, {'issued': '2026-10-21 12:00:00Z'},
    {'issued': 1792584000}, {'issued': None}, {'issued': '2026-02-30T12:00:00Z'}, {'expires': '2026-11-20'},
    {'expires': None}, {'expires': 1792584000},
    {'issued': '٢٠٢٦-10-21T12:00:00Z'}, {'expires': '2026-11-２０T12:00:00Z'}])   # ASCII digits only
def test_a_manifest_with_unexpected_fields_is_refused(change):
    assert m.manifest_fields(dict(GOOD), HOST) == GOOD
    with pytest.raises(ValueError):
        m.manifest_fields({**GOOD, **change}, HOST)
    with pytest.raises(ValueError):
        m.manifest_fields({key: value for key, value in GOOD.items() if key != 'sha256'}, HOST)


@pytest.mark.parametrize('missing, reason', [('issued', 'has no issue date'), ('expires', 'has no expiry date')])
def test_a_manifest_without_its_dates_is_refused_with_the_reason(missing, reason):
    with pytest.raises(ValueError, match=reason):
        m.manifest_fields({key: value for key, value in GOOD.items() if key != missing}, HOST)


@pytest.mark.parametrize('expires, reason', [
    ('2026-10-21T12:00:00Z', 'expires before it is issued'), ('2026-10-20T12:00:00Z', 'expires before it is issued'),
    ('2027-01-19T12:00:01Z', 'valid for longer than 90 days')])
def test_a_manifest_valid_for_no_time_or_too_long_is_refused(expires, reason):
    assert m.manifest_fields({**GOOD, 'expires': '2027-01-19T12:00:00Z'}, HOST)      # exactly 90 days
    with pytest.raises(ValueError, match=reason):
        m.manifest_fields({**GOOD, 'expires': expires}, HOST)


def test_the_signature_covers_the_dates(env):
    manifest = env.publish('20261015')
    envelope = json.loads(env.server.files[HOST])
    for key, later in (('expires', m.stamp(m.moment(manifest['expires']) + 86400)),
                       ('issued', m.stamp(m.moment(manifest['issued']) + 86400))):
        tampered = dict(envelope, manifest=envelope['manifest'].replace(manifest[key], later))
        assert tampered['manifest'] != envelope['manifest']
        with pytest.raises(ValueError, match='not signed'):
            m.verified_manifest(json.dumps(tampered).encode(), (env.public,), HOST)


def test_fresh_refuses_an_expired_future_or_older_manifest_with_the_reason():
    issued, expires = m.moment(GOOD['issued']), m.moment(GOOD['expires'])
    assert m.fresh(GOOD, issued) is GOOD and m.fresh(GOOD, expires - 1, newest=issued) is GOOD
    assert m.fresh(GOOD, issued - m.CLOCK_SKEW)                                 # a clock an hour behind
    with pytest.raises(ValueError, match=r'^The update manifest expired on 20 Nov 2026 12:00 UTC$'):
        m.fresh(GOOD, expires)
    with pytest.raises(ValueError, match=r"is dated 21 Oct 2026 12:00 UTC, later than this PC's clock"):
        m.fresh(GOOD, issued - m.CLOCK_SKEW - 1)
    with pytest.raises(ValueError, match=r'issued before one already seen \(21 Oct 2026 12:00 UTC\)'):
        m.fresh({**GOOD, 'issued': '2026-10-21T11:59:59Z'}, issued, newest=issued)
    far = {**GOOD, 'issued': '9999-12-31T00:00:00Z', 'expires': '9999-12-31T23:59:59Z'}
    with pytest.raises(ValueError, match=r'is dated 31 Dec 9999 00:00 UTC, later'):
        m.fresh(m.manifest_fields(far, HOST), issued)


@pytest.mark.parametrize('url, trusted', [
    (HOST, True), ('https://updates.example.test/mirror/mpv.7z', True),
    ('https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/20261015/mpv.7z', True),
    ('https://release-assets.githubusercontent.com/github-production-release-asset/1', True),
    ('http://updates.example.test/mpv.7z', False), ('https://updates.example.test.evil.example/mpv.7z', False),
    ('https://evilgithubusercontent.com/mpv.7z', False), ('https://api.github.com/anything', False)])
def test_only_https_on_the_manifest_host_and_github_is_trusted_redirects_included(url, trusted, monkeypatch):
    assert m.trusted_archive(url, HOST) is trusted
    handlers = []
    monkeypatch.setattr(updates.urllib.request, 'build_opener', lambda *given: handlers.extend(given) or SimpleNamespace(
        open=lambda request, timeout: (_ for _ in ()).throw(ConnectionError('offline'))))
    with pytest.raises(ConnectionError):
        m.download(HOST, 10, HOST)
    assert handlers[0].trusted(url) is trusted          # every redirect is checked with the same rule
    with pytest.raises(ValueError, match='untrusted'):
        m.download('https://evil.example/mpv.7z', 10, HOST)


# ------------------------------------------------------------------ staging and activation

def test_a_signed_build_is_staged_verified_smoke_tested_and_activated_at_the_next_start(env):
    env.publish('20261015')
    assert m.selected_mpv() is None                 # this session's choice, made at its start
    state = env.check()
    assert state['status'] == 'mpv build 20261015 (security update) is ready for the next start of the player'
    assert state['pending']['build'] == '20261015' and 'active' not in state
    staged = env.cache / '20261015'
    # the whole build, only the listed files, and the signed manifest they were checked against
    assert sorted(p.relative_to(staged).as_posix() for p in staged.rglob('*') if p.is_file()) == sorted(
        [*listed(payload('20261015')), m.SIGNED_NAME])
    assert (staged / m.SIGNED_NAME).read_bytes() == env.server.files[HOST]
    assert env.smoke == [(env.cache / f'20261015.{os.getpid()}.partial' / 'files' / 'mpv.exe', 'v0.41.0-20261015')]
    assert not list(env.cache.glob('*.partial'))
    # This session keeps the mpv it started with; the next start runs the update.
    from luxacris.config import executable
    assert executable('mpv') == str(env.installed)
    new_session()
    assert executable('mpv') == str(staged / 'mpv.exe')
    state = updates.read_state(env.cache)
    assert state['active']['build'] == '20261015' and 'pending' not in state
    with pytest.raises(PermissionError):             # held for the session: never pruned or swapped
        (staged / 'mpv.exe').unlink()
    # the check is weekly
    env.check(now=updates.WEEK * 3 + 60)
    assert env.server.calls.count(HOST) == 1


def test_a_staged_build_whose_files_changed_is_never_run(env):
    env.publish('20261015')
    env.check()
    (env.cache / '20261015' / 'avcodec-63.dll').write_bytes(b'swapped')
    new_session()
    from luxacris.config import executable
    assert executable('mpv') == str(env.installed)


@pytest.mark.parametrize('failure', ['archive digest', 'file digest', 'smoke', 'offline', 'unsigned', 'untrusted archive'])
def test_a_failed_check_never_replaces_the_working_mpv(env, monkeypatch, failure):
    manifest = env.publish('20261015')
    url = manifest['urls'][0]
    if failure == 'archive digest':
        env.server.files[url] += b'tail'
    elif failure == 'file digest':
        files = payload('20261015')
        env.publish('20261015', contents={**files, 'mpv.exe': b'other'}, files=listed(files))
    elif failure == 'smoke':
        def smoke(mpv, version):
            raise ValueError('The mpv update did not run Deband')
        monkeypatch.setattr(m, 'smoke_test', smoke)
    elif failure == 'offline':
        env.server.files.clear()
    elif failure == 'unsigned':
        env.publish('20261015', key=new_key()[0])
    else:
        env.publish('20261015', urls=['https://mirror.example/mpv.zip'])
    state = env.check()
    assert state['status'].startswith('Update deferred: ')
    assert 'pending' not in state and 'active' not in state
    assert not (env.cache / '20261015').exists() and not list(env.cache.glob('*.partial'))
    assert state['next_check'] == updates.WEEK * 3 + updates.RETRY          # retried after a day
    new_session()
    from luxacris.config import executable
    assert executable('mpv') == str(env.installed)


def test_reasons_are_short_and_say_what_failed(env, monkeypatch):
    def smoke(mpv, version):
        raise ValueError('The mpv update did not run Deband')
    monkeypatch.setattr(m, 'smoke_test', smoke)
    env.publish('20261015')
    assert env.check()['status'] == 'Update deferred: the mpv update did not run Deband'
    env.server.files.clear()
    assert env.check(now=updates.WEEK * 3 + updates.RETRY)['status'] == \
        'Update deferred: the update server could not be reached (offline?)'


def test_a_mirror_is_used_only_when_the_first_address_fails(env):
    manifest = env.publish('20261015')
    mirror = 'https://updates.example.test/mirror/mpv-20261015.zip'
    data = env.server.files.pop(manifest['urls'][0])
    env.publish('20261015', urls=[manifest['urls'][0], mirror])
    env.server.files.pop(manifest['urls'][0])
    env.server.files[mirror] = data
    assert env.check()['pending']['build'] == '20261015'
    assert env.server.calls == [HOST, manifest['urls'][0], mirror]


def test_an_older_newer_rejected_or_other_version_build_downloads_nothing(env):
    env.publish(BUNDLED)
    assert env.check()['status'] == m.UP_TO_DATE
    env.publish('20261015', min_app='0.12.0')
    state = env.check(now=updates.WEEK * 5)
    assert state['status'] == 'mpv build 20261015 needs another version of the player; it comes with the installer'
    env.publish('20261015', max_app='0.10.9')
    assert env.check(now=updates.WEEK * 7)['status'].startswith('mpv build 20261015 needs another version')
    env.publish('20261015')
    updates.save_state(env.cache, {**updates.read_state(env.cache), 'rejected': {'20261015': 'did not start 2 times'}})
    assert env.check(now=updates.WEEK * 9)['status'] == \
        'mpv build 20261015 was set aside (it did not start); the installed mpv runs'
    assert env.server.calls == [HOST] * 4
    assert env.smoke == []


def test_a_newer_installer_wins_and_the_old_cache_is_pruned(env):
    env.publish('20261015')
    env.check()
    new_session()
    from luxacris.config import executable
    assert executable('mpv').endswith(r'20261015\mpv.exe')
    reset()                                           # the player closed; an installer brings 20261020
    (env.root / 'build-info.json').write_text(json.dumps({'version': '0.12.0', 'mpv': {'release': '20261020'}}))
    assert executable('mpv') == str(env.installed)
    m.check_for_update(env.cache, '20261020', '0.12.0', now=updates.WEEK * 5)
    assert not (env.cache / '20261015').exists()


def test_pruning_keeps_the_active_and_the_previous_build(env):
    for build, week in (('20261015', 3), ('20261022', 5), ('20261029', 7)):
        env.publish(build)
        env.check(now=updates.WEEK * week)
        new_session()
        m.selected_mpv()
    reset()
    state = updates.read_state(env.cache)
    assert (state['active']['build'], state['previous']['build']) == ('20261029', '20261022')
    (env.cache / '20261031.999.partial').mkdir()          # an abandoned download
    env.publish('20261029')
    env.check(now=updates.WEEK * 9)
    assert sorted(p.name for p in env.cache.iterdir() if p.is_dir()) == ['20261022', '20261029']


def test_turning_the_setting_off_runs_the_installed_mpv(env, monkeypatch):
    env.publish('20261015')
    env.check()
    monkeypatch.setattr(m, 'enabled', lambda: False)
    new_session()
    from luxacris.config import executable
    assert executable('mpv') == str(env.installed)


def test_a_source_run_never_uses_the_cache(env, monkeypatch):
    env.publish('20261015')
    env.check()
    monkeypatch.setattr(sys, 'frozen', False)
    new_session()
    assert m.selected_mpv() is None


def test_tar_reads_the_names_after_its_options_end(tmp_path, monkeypatch):
    archive, tar, runs = tmp_path / 'mpv.7z', tmp_path / 'tar.exe', []
    archive.write_bytes(m.SEVEN_ZIP + b'rest')
    tar.write_bytes(b'')
    monkeypatch.setattr(m, 'tar_exe', lambda: tar)
    monkeypatch.setattr(m.subprocess, 'run', lambda args, **kw: runs.append(args) or SimpleNamespace(returncode=1))
    with pytest.raises(ValueError, match='could not be unpacked'):
        m.unpack(archive, ['mpv.exe', 'doc/manual.pdf'], tmp_path / 'out')
    (args,) = runs
    assert args[-3:] == ['--', 'mpv.exe', 'doc/manual.pdf']


def test_a_7z_archive_is_unpacked_by_windows_tar(tmp_path):
    if not m.tar_exe().is_file():
        pytest.skip('Windows tar.exe is not available')
    source = tmp_path / 'source'
    source.mkdir()
    files = payload('20261015')
    for name, data in files.items():
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_bytes(data)
    archive = tmp_path / 'mpv.7z'
    subprocess.run([str(m.tar_exe()), '--format', '7zip', '-cf', str(archive), '-C', str(source), *files],
                   check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    assert archive.read_bytes()[:6] == m.SEVEN_ZIP
    build = listed(files)
    m.extract(archive, build, tmp_path / 'out')
    assert sorted(p.relative_to(tmp_path / 'out').as_posix() for p in (tmp_path / 'out').rglob('*')
                  if p.is_file()) == sorted(build)
    mpv_build.own_build(tmp_path / 'out', build, '20261015')
    with pytest.raises(ValueError, match='does not match'):
        m.extract(archive, {**build, 'mpv.exe': '0' * 64}, tmp_path / 'again')
    with pytest.raises(ValueError):
        m.extract(archive, {**build, 'missing.dll': '0' * 64}, tmp_path / 'third')
    (tmp_path / 'other.bin').write_bytes(b'neither format')
    with pytest.raises(ValueError, match='neither'):
        m.extract(tmp_path / 'other.bin', build, tmp_path / 'fourth')


# ------------------------------------------------------------------ failed starts

def staged_update(env):
    """A staged 20261015 selected by a new session: its mpv.exe."""
    env.publish('20261015')
    env.check()
    new_session()
    return m.selected_mpv()


def strikes(env):
    return updates.read_state(env.cache).get('failures', {})


def test_a_failed_start_falls_back_at_once_and_strikes_only_when_the_installed_mpv_starts(env):
    from luxacris.config import executable
    update = staged_update(env)
    installed = str(env.installed)
    assert executable('mpv') == update
    assert m.overlay_line(update) == 'mpv: build 20261015 (security update)'
    assert m.failed(update, 'no answer within 10 seconds') is True
    assert executable('mpv') == installed                    # this session, at once
    assert m.overlay_line(installed) == ('mpv: build 20260928 (installed) · the security update 20261015 did '
                                         'not start (no answer within 10 seconds); tried again at the next start')
    assert m.failed(installed, 'exit code 1') is False       # the installer's own: reported as before
    assert strikes(env) == {}                                # not yet: the PC may be the cause
    m.started(installed, 'connect')                          # the installed mpv gets further: a strike
    assert strikes(env) == {'20261015': 1}
    new_session()                                            # tried again at the next start
    assert executable('mpv') == update
    m.failed(update, 'exit code 3 before it answered')
    new_session()                                            # the installed mpv never started either
    assert strikes(env) == {'20261015': 1} and executable('mpv') == update
    m.failed(update, 'exit code 3 before it answered')
    m.started(installed, 'connect')
    state = updates.read_state(env.cache)
    assert state['rejected'] == {'20261015': 'it did not start 2 times: exit code 3 before it answered'}
    assert state['status'] == 'mpv build 20261015 was set aside (it did not start); the installed mpv runs'
    assert m.running_text(installed).endswith('(exit code 3 before it answered); set aside')
    new_session()
    assert executable('mpv') == installed                    # for good, and the reason stays visible
    assert m.running_text(installed) == ('mpv build 20260928 (installed) · the security update 20261015 was set '
                                         'aside: it did not start 2 times: exit code 3 before it answered')
    assert m.planned_text() == ('The players run mpv build 20260928 (installed); the security update 20261015 was '
                                'set aside: it did not start 2 times: exit code 3 before it answered.')
    env.publish('20261015')                                  # the next check keeps the reason too
    assert env.check(now=updates.WEEK * 5)['status'] == state['status']


def test_a_crash_before_the_first_frame_strikes_only_when_the_installed_mpv_shows_one(env):
    update = staged_update(env)
    installed = str(env.installed)
    assert m.failed(update, 'exit code -1 before the first frame', 'frame') is True
    m.started(installed, 'connect')                          # connecting is not as far as the update got
    assert strikes(env) == {}
    m.started(installed, 'frame')
    assert strikes(env) == {'20261015': 1}


def test_the_first_frame_clears_the_strikes_without_the_lock_when_there_are_none(env, monkeypatch):
    update = staged_update(env)
    m.failed(update, 'no answer within 10 seconds')
    m.started(str(env.installed), 'connect')
    new_session()
    m.started(update, 'connect')
    assert strikes(env) == {'20261015': 1}                   # answering is not a good start yet
    m.started(update, 'frame')
    assert strikes(env) == {}
    new_session()
    assert m.selected_mpv() == update
    monkeypatch.setattr(updates, 'locked', lambda *a, **k: pytest.fail('no lock for a start with nothing to clear'))
    m.started(update, 'frame')


@pytest.fixture
def backend(env, monkeypatch):
    """A player's MpvBackend that started the staged update; restart() and recover are recorded."""
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from luxacris.backend import MpvBackend
    update = staged_update(env)
    backend = MpvBackend()
    backend.errors, backend.restarts, backend.recovered = [], [], []
    backend.error.connect(backend.errors.append)
    monkeypatch.setattr(backend, 'restart', lambda start=None: backend.restarts.append(True))
    backend.mpv_path, backend._start_args = update, (0, (), False, (), False)
    yield backend
    backend.deleteLater()


def test_the_backend_restarts_with_the_installed_mpv_when_the_update_cannot_be_started(backend, env):
    from PySide6.QtCore import QProcess
    backend._process_error(QProcess.ProcessError.FailedToStart)
    assert backend.restarts == [True] and backend.errors == [] and not backend.failed
    backend.mpv_path = str(env.installed)
    backend._update_failed = False
    backend._process_error(QProcess.ProcessError.FailedToStart)
    assert backend.restarts == [True] and len(backend.errors) == 1 and backend.failed   # the installed mpv's failure shows


def test_the_backend_falls_back_when_the_update_does_not_answer(backend, env):
    from luxacris.config import executable
    backend.attempts = 400
    backend._connect()
    assert backend.restarts == [True] and backend.errors == [] and executable('mpv') == str(env.installed)
    assert m._PENDING['reason'] == 'no answer within 10 seconds'


def test_the_backend_falls_back_when_the_update_exits_before_it_answers(backend, env):
    from PySide6.QtCore import QProcess
    backend._finished(3, QProcess.ExitStatus.NormalExit)
    assert backend.restarts == [True] and backend.errors == []
    assert m._PENDING == {'build': '20261015', 'reason': 'exit code 3 before it answered', 'stage': 'connect'}


def test_a_crash_after_answering_but_before_the_first_frame_is_a_failed_start(backend, env):
    from PySide6.QtCore import QProcess
    from luxacris.config import executable
    backend.recover = lambda reason: backend.recovered.append(reason) or True
    backend.was_ready = True
    backend._finished(-1, QProcess.ExitStatus.CrashExit)
    # the owner's recovery restarts and resumes, now with the installed mpv
    assert backend.recovered and backend.restarts == [] and executable('mpv') == str(env.installed)
    assert m._PENDING['stage'] == 'frame'
    # without an owner the backend restarts by itself
    new_session()
    backend._start_args, backend.mpv_path, backend.recover = (0, (), False, (), False), m.selected_mpv(), None
    backend._update_failed = False
    backend._finished(-1, QProcess.ExitStatus.CrashExit)
    assert backend.restarts == [True] and backend.errors == []


def test_a_crash_after_the_first_frame_is_the_owners_recovery_only(backend, env):
    from PySide6.QtCore import QProcess
    from luxacris.config import executable
    backend.recover = lambda reason: backend.recovered.append(reason) or True
    backend.was_ready = True
    backend.lines.append(json.dumps({'event': 'playback-restart'}).encode())
    backend._dispatch()
    backend._finished(-1, QProcess.ExitStatus.CrashExit)
    assert backend.recovered and executable('mpv') == backend.mpv_path and not m._FALLBACK


def test_a_device_loss_before_connecting_does_not_restart_twice(backend, env):
    """The owner's restart (after its delay) starts the installed mpv; the update does not start
    a second one, which would spend the owner's restart budget."""
    from PySide6.QtCore import QProcess
    from luxacris.config import executable
    owner = []
    backend.renderer_lost.connect(owner.append)
    backend.restart_owned = lambda: bool(owner)
    backend._lines('stderr', b'[vo/gpu-next/libplacebo] vk_error_device_lost\n')
    assert owner and executable('mpv') == str(env.installed)
    backend._finished(1, QProcess.ExitStatus.NormalExit)      # the lost process exits before answering
    assert backend.restarts == [] and backend.errors == []
    assert strikes(env) == {}


def test_a_device_loss_during_the_owners_restart_never_counts_on_its_own(backend, env):
    from luxacris.config import executable
    backend.restart_owned = lambda: True                     # the owner's restart is already coming
    assert backend._fall_back('no answer within 10 seconds') is True
    assert backend.restarts == [] and executable('mpv') == str(env.installed) and m._PENDING == {}
    m.started(str(env.installed), 'frame')
    assert strikes(env) == {}


def test_the_player_window_owns_its_restart_only_for_the_process_that_caused_it(monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    try:
        assert not window.backend.restart_owned()
        window._renderer_lost('vk_error_device_lost')
        assert window.backend.restart_owned()
        window.backend.generation += 1                       # the owner's new process
        assert not window.backend.restart_owned()
    finally:
        window._restart_timer.stop()
        window.close()


# ------------------------------------------------------------------ selection

def test_a_busy_update_folder_at_launch_is_not_kept_as_the_choice(env, monkeypatch):
    update = staged_update(env)
    new_session()
    real = updates.locked

    def busy(folder, wait=0):
        raise updates.Busy('another player holds the update lock')
    monkeypatch.setattr(updates, 'locked', busy)
    assert m.selected_mpv(final=False) is None               # the launch's early call
    monkeypatch.setattr(updates, 'locked', real)
    assert m.selected_mpv() == update                        # the first mpv start chooses
    new_session()
    monkeypatch.setattr(updates, 'locked', busy)
    assert m.selected_mpv() is None                          # the first start keeps it, and says why
    assert m.running_text(str(env.installed)) == ('mpv build 20260928 (installed) · the security update could '
                                                  'not be read: the update folder was busy')


def test_a_lock_file_error_is_its_own_reason_not_a_busy_folder(env, monkeypatch):
    """Only Busy (another player holds the lock) reads as a busy folder; the lock file's own error says its
    reason, without the path (which carries the user's name)."""
    staged_update(env)
    new_session()

    def broken(folder, wait=0):
        raise PermissionError(13, 'Access is denied', str(folder / 'update.lock'))
    monkeypatch.setattr(updates, 'locked', broken)
    assert m.selected_mpv() is None
    text = m.running_text(str(env.installed))
    assert text == ('mpv build 20260928 (installed) · the security update could not be read: the update folder '
                    'could not be used (Access is denied)'), text
    assert 'busy' not in text and 'update.lock' not in text


def test_errors_never_show_file_names():
    error = PermissionError(13, 'Permission denied', r'C:\Users\Someone\AppData\Local\LuxAcris\Updates\mpv\x')
    assert m.describe(error) == 'permission denied'
    assert 'Someone' not in m.short(FileNotFoundError(2, 'No such file', r'C:\Users\Someone\x'))


@pytest.mark.parametrize('odd', [
    {'failures': ['20261015']}, {'failures': {'20261015': 'many'}}, {'rejected': 'all'}, {'active': 'path'},
    {'pending': {'build': '20261015'}}, {'sequence': 'x'}, {'issued': 'x'}, {'issued': 5}, {'active': {'build': '../..', 'files': {}}},
    {'pending': {'build': '20261015', 'files': {'mpv.exe': 'b' * 64}, 'app': '0.11.0', 'min_app': 7}}])
def test_odd_state_values_run_the_installed_mpv_and_never_raise(env, odd):
    staged_update(env)
    new_session()
    updates.save_state(env.cache, {**updates.read_state(env.cache), **odd})
    from luxacris.config import executable
    path = executable('mpv')
    assert path in (str(env.installed), str(env.cache / '20261015' / 'mpv.exe'))
    m.started(path, 'frame')
    m.failed(path, 'no answer within 10 seconds')
    m.started(str(env.installed), 'frame')
    assert m.planned_text().startswith('The players run mpv build ')
    env.publish('20261022')
    env.check(now=updates.WEEK * 5)


def test_a_build_staged_by_another_player_version_is_checked_again(env):
    """An app upgrade (its shaders, its min_app/max_app) re-stages the build: downloaded and
    smoke-tested by the new version before it runs."""
    from luxacris.config import executable
    env.publish('20261015', max_app='0.11.9')
    env.check()
    new_session()
    assert executable('mpv').endswith(r'20261015\mpv.exe')
    reset()                                                  # an installer brings 0.12.0, same mpv
    (env.root / 'build-info.json').write_text(json.dumps({'version': '0.12.0', 'mpv': {'release': BUNDLED}}))
    assert executable('mpv') == str(env.installed)           # beyond max_app, and staged by 0.11.0
    assert m.planned_text() == 'The players run mpv build 20260928 (installed).'
    assert env.check(now=updates.WEEK * 5, version='0.12.0')['status'].startswith('mpv build 20261015 needs another')
    env.publish('20261015')                                  # a manifest for every version
    smoked = len(env.smoke)
    state = env.check(now=updates.WEEK * 7, version='0.12.0')
    assert state['pending']['app'] == '0.12.0' and len(env.smoke) == smoked + 1
    new_session()
    assert executable('mpv').endswith(r'20261015\mpv.exe')


def test_an_older_manifest_is_refused(env):
    env.publish('20261015', sequence=5000)
    env.check()
    env.publish('20261022', sequence=4000)                   # an old, validly signed manifest replayed
    state = env.check(now=updates.WEEK * 5)
    assert state['status'] == 'Update deferred: the update manifest is older than one already seen'
    assert state['pending']['build'] == '20261015' and state['sequence'] == 5000
    # refused for its sequence, its later issue date (1001 s) is never remembered
    assert state['issued'] == m.stamp(1000)


def test_the_newest_sequence_and_issue_date_stay_when_another_player_accepted_a_newer_manifest(env):
    """Another player accepts a newer manifest while this one downloads an older one: this check's save
    keeps the newer sequence and issue date, so the older manifest never becomes acceptable again."""
    manifest = env.publish('20261015', sequence=5000, issued=m.stamp(5000))
    download = env.server.download

    def meanwhile(url, limit, manifest_url=None):
        if url == manifest['urls'][0]:                       # the archive: the lock is not held now
            updates.save_state(env.cache, {**updates.read_state(env.cache), 'sequence': 9000,
                                           'issued': m.stamp(9000)})
        return download(url, limit, manifest_url)
    m.download = meanwhile
    state = env.check()
    assert state['pending']['build'] == '20261015'
    assert (state['sequence'], state['issued']) == (9000, m.stamp(9000))
    m.download = download
    env.publish('20261022', sequence=8000, issued=m.stamp(9000))      # issued as the newest, an older sequence
    assert env.check(now=updates.WEEK * 5)['status'] == 'Update deferred: the update manifest is older than one already seen'


def test_an_expired_or_future_dated_manifest_is_refused_with_its_reason_and_downloads_nothing(env):
    now = updates.WEEK * 3
    env.publish('20261015', issued=m.stamp(1000), expires=m.stamp(now))      # expired at the check
    state = env.check(now=now)
    assert state['status'] == 'Update deferred: the update manifest expired on 22 Jan 1970 00:00 UTC'
    assert env.server.calls == [HOST] and not {'pending', 'issued', 'sequence'} & set(state)
    assert state['next_check'] == now + updates.RETRY                        # tried again after a day
    now += updates.RETRY
    env.publish('20261015', issued=m.stamp(now + m.CLOCK_SKEW + 1), expires=m.stamp(now + updates.WEEK * 4))
    state = env.check(now=now)
    assert state['status'] == "Update deferred: the update manifest is dated 23 Jan 1970 01:00 UTC, later than this PC's clock"
    assert env.server.calls == [HOST] * 2 and not {'pending', 'issued', 'sequence'} & set(state)
    assert env.smoke == []
    now += updates.RETRY                                                     # within the skew: taken
    env.publish('20261015', issued=m.stamp(now + m.CLOCK_SKEW), expires=m.stamp(now + updates.WEEK * 4))
    state = env.check(now=now)
    assert state['pending']['build'] == '20261015' and state['issued'] == m.stamp(now + m.CLOCK_SKEW)


def test_the_newest_accepted_issue_date_is_kept_and_an_older_one_refused(env):
    env.publish('20261015', issued=m.stamp(5000))
    assert env.check()['issued'] == '1970-01-01T01:23:20Z'
    env.publish('20261022', issued=m.stamp(4999))            # a newer sequence, but signed earlier: a rollback
    state = env.check(now=updates.WEEK * 5)
    assert state['status'] == ('Update deferred: the update manifest was issued before one already seen '
                               '(01 Jan 1970 01:23 UTC)')
    assert state['pending']['build'] == '20261015' and state['issued'] == '1970-01-01T01:23:20Z'
    assert env.server.calls.count(ARCHIVE.format(build='20261022')) == 0
    env.publish('20261015', issued=m.stamp(5000))            # the same manifest fetched again: taken
    assert env.check(now=updates.WEEK * 7)['status'] == m.UP_TO_DATE
    env.publish('20261022', issued=m.stamp(6000))
    state = env.check(now=updates.WEEK * 9)
    assert state['pending']['build'] == '20261022' and state['issued'] == m.stamp(6000)
    # kept in the player's own update state (state.json in its Updates folder), read again by every check
    assert json.loads((env.cache / 'state.json').read_text())['issued'] == m.stamp(6000)


def test_an_accepted_manifest_is_remembered_even_when_its_download_fails(env):
    manifest = env.publish('20261015', issued=m.stamp(5000), sequence=7000)
    env.server.files.pop(manifest['urls'][0])
    state = env.check()
    assert state['status'] == 'Update deferred: the update server could not be reached (offline?)'
    assert (state['issued'], state['sequence']) == (m.stamp(5000), 7000)


def test_a_staged_build_still_runs_after_its_manifest_expired(env):
    """The dates guard the check; a build staged while its manifest was valid keeps running (the
    selection reads the real clock, decades after these test dates)."""
    from luxacris.config import executable
    env.publish('20261015', issued=m.stamp(1000), expires=m.stamp(updates.WEEK * 3 + 1))
    assert env.check()['pending']['build'] == '20261015'
    new_session()
    assert executable('mpv').endswith(r'20261015\mpv.exe')


def test_the_signed_manifest_is_checked_again_at_selection(env):
    from luxacris.config import executable
    env.publish('20261015')
    env.check()
    signed = env.cache / '20261015' / m.SIGNED_NAME
    original = signed.read_bytes()
    other = env.publish('20261015', mpv_version='v0.41.0-other')
    signed.write_bytes(env.server.files[HOST])               # a validly signed manifest, but not this build's
    new_session()
    assert other and executable('mpv') == str(env.installed)
    signed.write_bytes(m.signed(json.loads(json.loads(original)['manifest']), new_key()[0]))   # another key
    new_session()
    assert executable('mpv') == str(env.installed)
    signed.write_bytes(original)
    new_session()
    assert executable('mpv').endswith(r'20261015\mpv.exe')


def test_the_guide_line_never_hashes(env, monkeypatch):
    env.publish('20261015')
    env.check()
    monkeypatch.setattr(m.hashlib, 'file_digest', lambda *a: pytest.fail('Browser setup hashed a build'))
    assert m.planned_text() == 'The players run mpv build 20261015 (security update) from the next launch.'
    (env.cache / '20261015' / 'mpv.exe').write_bytes(b'mpv 20261015 but longer')
    assert m.planned_text() == 'The players run mpv build 20260928 (installed).'


def test_the_smoke_test_runs_hidden_at_below_normal_priority(monkeypatch, tmp_path):
    from luxacris import mpv_probe
    calls = []
    monkeypatch.setattr(m.subprocess, 'run', lambda *a, **k: SimpleNamespace(returncode=0, stdout='mpv v0.41.0 Copyright'))
    monkeypatch.setattr(m, 'smoke_arguments', lambda folder: [])
    monkeypatch.setattr(mpv_probe, 'run', lambda *a, **k: calls.append(k) or {'reason': 'failed'})
    with pytest.raises(ValueError, match='could not start'):
        m.smoke_test(tmp_path / 'mpv.exe', 'v0.41.0')
    assert calls[0]['priority'] == m.BELOW_NORMAL == 0x4000


# ------------------------------------------------------------------ what the user sees

def test_the_guide_line_reads_the_plan_without_selecting(env):
    env.publish('20261015')
    assert m.planned_text() == 'The players run mpv build 20260928 (installed).'
    env.check()
    assert m.planned_text() == 'The players run mpv build 20261015 (security update) from the next launch.'
    assert 'active' not in updates.read_state(env.cache) and not m._IN_USE       # nothing promoted or held
    new_session()
    m.selected_mpv()
    assert m.planned_text() == 'The players run mpv build 20261015 (security update).'
    assert m.status_text().startswith('Last checked ') and m.status_text().endswith(
        'mpv build 20261015 (security update) is ready for the next start of the player')


def test_the_overlay_names_the_installed_build_and_nothing_for_an_unknown_mpv(env, tmp_path):
    assert m.overlay_line(str(env.installed)) == 'mpv: build 20260928 (installed)'
    elsewhere = tmp_path / 'other' / 'mpv.exe'
    elsewhere.parent.mkdir()
    assert m.overlay_line(str(elsewhere)) is None and m.overlay_line(None) is None


def test_the_player_overlay_shows_the_mpv_line_after_the_renderer(monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    try:
        monkeypatch.setattr(window, 'renderer_line', lambda: 'Renderer: Vulkan · decoder vulkan (zero-copy)')
        monkeypatch.setattr(m, 'overlay_line', lambda path, said=None: f'mpv: build 20260928 (installed) {path}')
        window.backend.mpv_path = 'X'
        lines = window.info_lines()
        assert lines[lines.index('Renderer: Vulkan · decoder vulkan (zero-copy)') + 1] == 'mpv: build 20260928 (installed) X'
    finally:
        window.close()


def test_the_warm_up_is_redone_for_another_mpv(monkeypatch, tmp_path):
    from luxacris import shader_warmup
    one, two = tmp_path / 'a' / 'mpv.exe', tmp_path / 'b' / 'mpv.exe'
    for path, data in ((one, b'installed'), (two, b'security update')):
        path.parent.mkdir()
        path.write_bytes(data)
    identities = []
    for path in (one, two):
        monkeypatch.setattr(shader_warmup, 'executable', lambda name, path=path: str(path))
        identities.append(shader_warmup.RcaWarmup._identity())
    assert identities[0] != identities[1]


# ------------------------------------------------------------------ the scripts

def load_script(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent.parent / 'scripts' / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_key_script_refuses_a_repository_never_overwrites_and_prints_only_the_public_key(tmp_path, capsys):
    script = load_script('mpv_update')
    repository = tmp_path / 'repo'
    (repository / '.git').mkdir(parents=True)
    with pytest.raises(SystemExit, match='inside the repository'):
        script.main(['keygen', '--out', str(repository / 'keys' / 'k.pem'), '--no-passphrase'])
    assert not (repository / 'keys').exists()
    key = tmp_path / 'offline' / 'k.pem'
    assert script.main(['keygen', '--out', str(key), '--no-passphrase']) == 0
    public = capsys.readouterr().out.strip()
    assert len(public) == 64 and int(public, 16) >= 0 and 'PRIVATE' not in public
    text = key.read_text()
    with pytest.raises(SystemExit, match='never overwritten'):
        script.main(['keygen', '--out', str(key), '--no-passphrase'])
    assert key.read_text() == text
    encrypted = tmp_path / 'offline' / 'e.pem'
    script.keygen(encrypted, 'correct horse')
    assert 'ENCRYPTED' in encrypted.read_text()
    assert script.load_key(encrypted, 'correct horse').has_private()


def test_the_signing_script_writes_a_manifest_the_players_accept(tmp_path, capsys, monkeypatch):
    script = load_script('mpv_update')
    key = tmp_path / 'offline' / 'k.pem'
    script.main(['keygen', '--out', str(key), '--no-passphrase'])
    public = capsys.readouterr().out.strip()
    archive = tmp_path / 'mpv-x86_64-20261015.zip'
    archive.write_bytes(archive_bytes(payload('20261015')))
    monkeypatch.setattr(script, 'mpv_version', lambda mpv: 'v0.41.0-1100-gabcdef')
    out = tmp_path / 'dist' / 'mpv-update.json'
    url = ARCHIVE.format(build='20261015')
    assert script.main(['sign', '--key', str(key), '--build', '20261015', '--archive', str(archive), '--url', url,
                        '--min-app', '0.11.0', '--notice', 'Fixes a demuxer bug', '--no-smoke', '--out', str(out)]) == 0
    manifest = m.verified_manifest(out.read_bytes(), (public,), HOST)
    # the whole build, as its SHA256SUMS lists it, with that file and luxacris-install.json; nothing else
    assert manifest['files'] == listed(payload('20261015'))
    assert (manifest['size'], manifest['sha256']) == (archive.stat().st_size, hashlib.sha256(archive.read_bytes()).hexdigest())
    assert (manifest['mpv_version'], manifest['min_app'], manifest['urls']) == ('v0.41.0-1100-gabcdef', '0.11.0', [url])
    assert 'PRIVATE' not in out.read_text() and key.read_text().split('\n')[1] not in out.read_text()
    # dated at signing, valid for VALIDITY_DAYS (30) by default, the dates inside the signed text
    issued, expires = m.moment(manifest['issued']), m.moment(manifest['expires'])
    assert script.VALIDITY_DAYS == 30 and expires - issued == 30 * 86400
    assert abs(issued - time.time()) < 600 and manifest['sequence'] == issued
    assert manifest['expires'] in json.loads(out.read_bytes())['manifest']
    week = tmp_path / 'dist' / 'week.json'
    assert script.main(['sign', '--key', str(key), '--build', '20261015', '--archive', str(archive), '--url', url,
                        '--days', '7', '--no-smoke', '--out', str(week)]) == 0
    dated = m.verified_manifest(week.read_bytes(), (public,), HOST)
    assert m.moment(dated['expires']) - m.moment(dated['issued']) == 7 * 86400
    # a --days players refuse stops before the passphrase and the smoke test, with the reason
    load_key = script.load_key
    monkeypatch.setattr(script, 'load_key', lambda *a: pytest.fail('asked for the key before checking --days'))
    for days in ('91', '90.01', '0', '0.00001', '0.99', '-5', 'nan', 'inf'):
        with pytest.raises(SystemExit, match='must be a number from 1 to 90'):
            script.main(['sign', '--key', str(key), '--build', '20261015', '--archive', str(archive), '--url', url,
                         '--days', days, '--out', str(tmp_path / 'dist' / 'long.json')])
    monkeypatch.setattr(script, 'load_key', load_key)
    assert not (tmp_path / 'dist' / 'long.json').exists()
    assert script.main(['sign', '--key', str(key), '--build', '20261015', '--archive', str(archive), '--url', url,
                        '--days', '1', '--no-smoke', '--out', str(tmp_path / 'dist' / 'day.json')]) == 0
    assert script.main(['sign', '--key', str(key), '--build', '20261015', '--archive', str(archive), '--url', url,
                        '--days', '90', '--no-smoke', '--out', str(tmp_path / 'dist' / 'max.json')]) == 0
    # verify checks the dates as the players do: an expired manifest is refused with the reason
    capsys.readouterr()
    assert script.main(['verify', str(out), '--public-key', public]) == 0
    assert json.loads(capsys.readouterr().out)['expires'] == manifest['expires']
    old = tmp_path / 'dist' / 'old.json'
    old.write_bytes(m.signed(script.manifest_for(archive, '20261015', [url], smoke=False, now=1000), script.load_key(key)))
    with pytest.raises(SystemExit, match='players refuse it: the update manifest expired on 31 Jan 1970 00:16 UTC$'):
        script.main(['verify', str(old), '--public-key', public])


def test_renew_dates_the_published_build_again(tmp_path, capsys, monkeypatch):
    """renew signs the published manifest's fields again with a new issue date, expiry and sequence, without the
    archive or the smoke test; an expired manifest too, one with a field this version does not know, and one
    signed with another key the app lists (a new key). It stops, writing nothing, on a manifest no known key
    signed, a published one dated ahead of this PC's clock or as late as the new one, one with a higher sequence,
    and, before the key, on a --days players refuse, a --sequence out of range and --out naming the published
    file."""
    script = load_script('mpv_update')
    key = tmp_path / 'offline' / 'k.pem'
    script.main(['keygen', '--out', str(key), '--no-passphrase'])
    public = capsys.readouterr().out.strip()
    archive = tmp_path / 'mpv-x86_64-20261015.zip'
    archive.write_bytes(archive_bytes(payload('20261015')))
    monkeypatch.setattr(script, 'mpv_version', lambda mpv: 'v0.41.0-1100-gabcdef')
    url = ARCHIVE.format(build='20261015')
    published = tmp_path / 'published.json'
    first = script.manifest_for(archive, '20261015', [url, url.replace('github.com', 'objects.githubusercontent.com')],
                                min_app='1.0.0', max_app='1.0.99', notice='Fixes a demuxer bug', smoke=False,
                                days=7, now=1000)                   # expired decades ago
    published.write_bytes(m.signed(first, script.load_key(key)))
    archive.unlink()
    monkeypatch.setattr(script.mpv_updates, 'smoke_test', lambda *a: pytest.fail('renew ran the smoke test'))
    monkeypatch.setattr(script, 'mpv_version', lambda mpv: pytest.fail('renew read an mpv'))
    out = tmp_path / 'dist' / 'renewed.json'
    assert script.main(['renew', '--key', str(key), '--previous', str(published), '--out', str(out)]) == 0
    assert 'sequence' in capsys.readouterr().out
    renewed = m.verified_manifest(out.read_bytes(), (public,), HOST)
    m.fresh(renewed, time.time())
    issued = m.moment(renewed['issued'])
    assert abs(issued - time.time()) < 600 and renewed['sequence'] == issued
    assert m.moment(renewed['expires']) - issued == script.VALIDITY_DAYS * 86400
    assert {k: v for k, v in renewed.items() if k not in ('issued', 'expires', 'sequence')} == \
        {k: v for k, v in first.items() if k not in ('issued', 'expires', 'sequence')}
    week = tmp_path / 'dist' / 'week.json'
    assert script.main(['renew', '--key', str(key), '--previous', str(published), '--days', '7',
                        '--sequence', str(renewed['sequence'] + 1), '--out', str(week)]) == 0
    capsys.readouterr()
    dated = m.verified_manifest(week.read_bytes(), (public,), HOST)
    assert (m.moment(dated['expires']) - m.moment(dated['issued']), dated['sequence']) == (7 * 86400, renewed['sequence'] + 1)
    assert script.main(['verify', str(week), '--public-key', public, '--previous', str(published)]) == 0
    capsys.readouterr()
    refused = tmp_path / 'dist' / 'refused.json'
    stranger = tmp_path / 'stranger.json'
    stranger.write_bytes(m.signed(first, new_key()[0]))
    with pytest.raises(SystemExit, match="not signed with the player's key"):
        script.main(['renew', '--key', str(key), '--previous', str(stranger), '--out', str(refused)])
    ahead = tmp_path / 'ahead.json'
    now = int(time.time())
    ahead.write_bytes(m.signed({**first, 'issued': m.stamp(now + 3 * 86400), 'expires': m.stamp(now + 10 * 86400),
                                'sequence': 5}, script.load_key(key)))
    with pytest.raises(SystemExit, match=r"issue date .* is not later than the published one's .*check this PC's clock"):
        script.main(['renew', '--key', str(key), '--previous', str(ahead), '--out', str(refused)])
    higher = tmp_path / 'higher.json'
    higher.write_bytes(m.signed({**first, 'sequence': now + 10 ** 6}, script.load_key(key)))
    with pytest.raises(SystemExit, match=r"sequence \d+ is not higher than the published one's"):
        script.main(['renew', '--key', str(key), '--previous', str(higher), '--out', str(refused)])
    with pytest.raises(SystemExit, match=r"issue date .* is not later than the published one's"):
        script.renewed(published, (public,), sequence=10 ** 9, now=m.moment(first['issued']))
    top = tmp_path / 'dist' / 'top.json'          # the highest sequence players take
    assert script.main(['renew', '--key', str(key), '--previous', str(published), '--sequence',
                        str(m.MAX_SEQUENCE), '--out', str(top)]) == 0
    capsys.readouterr()
    assert m.verified_manifest(top.read_bytes(), (public,), HOST)['sequence'] == m.MAX_SEQUENCE
    extra = tmp_path / 'extra.json'
    extra.write_bytes(m.signed({**first, 'later_field': 'kept'}, script.load_key(key)))
    assert script.renewed(extra, (public,))['later_field'] == 'kept'
    rotated = tmp_path / 'offline' / 'new.pem'
    script.main(['keygen', '--out', str(rotated), '--no-passphrase'])
    new_public = capsys.readouterr().out.strip()
    monkeypatch.setattr(script.mpv_updates, 'PUBLIC_KEYS', (public,))
    turned = tmp_path / 'dist' / 'rotated.json'
    assert script.main(['renew', '--key', str(rotated), '--previous', str(published), '--out', str(turned)]) == 0
    assert 'not in luxacris/mpv_updates.py PUBLIC_KEYS' in capsys.readouterr().err
    assert m.verified_manifest(turned.read_bytes(), (new_public,), HOST)['build'] == '20261015'
    monkeypatch.setattr(script.mpv_updates, 'PUBLIC_KEYS', ())
    with pytest.raises(SystemExit, match="not signed with the player's key"):
        script.main(['renew', '--key', str(rotated), '--previous', str(published), '--out', str(refused)])
    monkeypatch.setattr(script, 'load_key', lambda *a: pytest.fail('asked for the key before checking the options'))
    with pytest.raises(SystemExit, match='must be a number from 1 to 90'):
        script.main(['renew', '--key', str(key), '--previous', str(published), '--days', '91', '--out', str(refused)])
    for sequence in (0, m.MAX_SEQUENCE + 1):
        with pytest.raises(SystemExit, match='--sequence must be a whole number from 1 to'):
            script.main(['renew', '--key', str(key), '--previous', str(published), '--sequence', str(sequence),
                         '--out', str(refused)])
    linked = tmp_path / 'dist' / 'linked.json'
    os.link(published, linked)          # another name of the same file
    for same in (tmp_path / 'dist' / '..' / 'published.json', linked):
        with pytest.raises(SystemExit, match='is the published manifest'):
            script.main(['renew', '--key', str(key), '--previous', str(published), '--out', str(same)])
    assert not refused.exists()
    assert m.verified_manifest(published.read_bytes(), (public,), HOST) == first


def test_previous_refuses_a_manifest_not_later_than_the_published_one(tmp_path, capsys, monkeypatch):
    """sign --previous stops before the smoke test when this PC's clock (the issue date) or --sequence
    is not later than the published manifest's; verify --previous checks the same."""
    script = load_script('mpv_update')
    key = tmp_path / 'offline' / 'k.pem'
    script.main(['keygen', '--out', str(key), '--no-passphrase'])
    public = capsys.readouterr().out.strip()
    archive = tmp_path / 'mpv-x86_64-20261015.zip'
    archive.write_bytes(archive_bytes(payload('20261015')))
    monkeypatch.setattr(script, 'mpv_version', lambda mpv: 'v0.41.0-1100-gabcdef')
    url = ARCHIVE.format(build='20261015')
    now = int(time.time())
    published = tmp_path / 'published.json'
    published.write_bytes(m.signed(script.manifest_for(archive, '20261015', [url], smoke=False, now=now + 3 * 86400),
                                   script.load_key(key)))     # signed on a clock three days ahead
    sign = ['sign', '--key', str(key), '--build', '20261015', '--archive', str(archive), '--url', url,
            '--previous', str(published), '--out', str(tmp_path / 'new.json')]
    monkeypatch.setattr(script.mpv_updates, 'smoke_test', lambda *a: pytest.fail('smoke-tested before --previous'))
    with pytest.raises(SystemExit, match=r"issue date .* is not later than the published one's .*check this PC's clock"):
        script.main(sign)
    # a higher --sequence (what a signer may try next) does not lift it: the issue date is this PC's clock
    with pytest.raises(SystemExit, match=r"issue date .* is not later than the published one's .*check this PC's clock"):
        script.main(sign + ['--sequence', str(now + 10 ** 7)])
    assert not (tmp_path / 'new.json').exists()
    with pytest.raises(SystemExit, match='--sequence must be a whole number from 1 to'):
        script.main(sign + ['--sequence', str(m.MAX_SEQUENCE + 1)])
    with pytest.raises(SystemExit, match='is the published manifest'):
        script.main(sign[:-1] + [str(published)])
    published.write_bytes(m.signed(script.manifest_for(archive, '20261015', [url], smoke=False, now=now - 86400,
                                                       sequence=now + 10 ** 6), script.load_key(key)))
    with pytest.raises(SystemExit, match=r"sequence \d+ is not higher than the published one's"):
        script.main(sign)
    assert script.main(sign + ['--sequence', str(now + 10 ** 6 + 1), '--no-smoke']) == 0
    capsys.readouterr()
    assert script.main(['verify', str(tmp_path / 'new.json'), '--public-key', public, '--previous', str(published)]) == 0
    with pytest.raises(SystemExit, match="not later than the published one's"):
        script.main(['verify', str(published), '--public-key', public, '--previous', str(tmp_path / 'new.json')])
    with pytest.raises(SystemExit, match="not signed with the player's key"):
        script.main(['verify', str(tmp_path / 'new.json'), '--public-key', new_key()[1], '--previous', str(published)])
    with pytest.raises(SystemExit, match='inside the repository'):
        (tmp_path / '.git').mkdir()
        script.load_key(key)


def test_the_runtime_archive_copies_verifies_and_never_overwrites(tmp_path):
    script = load_script('archive_runtime')
    tools = tmp_path / '.tools'
    (tools / 'mpv' / 'doc').mkdir(parents=True)
    (tools / 'downloads').mkdir()
    release = tools / 'downloads' / 'mpv-x86_64-20260928-git-e470f8986e.7z'
    release.write_bytes(b'release archive')
    (tools / 'mpv' / 'mpv.exe').write_bytes(b'mpv')
    (tools / 'mpv' / 'doc' / 'manual.pdf').write_bytes(b'manual')
    (tools / 'mpv' / 'luxacris-install.json').write_text(json.dumps({
        'repository': 'shinchiro/mpv-winbuild-cmake', 'release': '20260928',
        'url': 'https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/20260928/' + release.name,
        'digest': 'sha256:' + hashlib.sha256(b'release archive').hexdigest()}))
    target, entries = script.archive('mpv', tools, tmp_path / 'archive')
    assert target == tmp_path / 'archive' / 'mpv' / '20260928'
    assert sorted(entries) == ['installed/doc/manual.pdf', 'installed/luxacris-install.json', 'installed/mpv.exe',
                               f'release/{release.name}']
    assert (target / 'release' / release.name).read_bytes() == b'release archive'
    sums = (target / 'SHA256SUMS').read_text()
    assert f"{hashlib.sha256(b'mpv').hexdigest()}  installed/mpv.exe\n" in sums
    assert json.loads((target / 'manifest.json').read_text())['release'] == '20260928'
    script.archive('mpv', tools, tmp_path / 'archive')          # again: verifies, changes nothing
    (tools / 'mpv' / 'mpv.exe').write_bytes(b'another build')
    with pytest.raises(SystemExit, match='other contents'):
        script.archive('mpv', tools, tmp_path / 'archive')
    assert (target / 'installed' / 'mpv.exe').read_bytes() == b'mpv'
    release.write_bytes(b'corrupt')
    with pytest.raises(SystemExit, match='not the recorded'):
        script.archive('mpv', tools, tmp_path / 'other')
    assert not (tmp_path / 'other').exists()


def test_the_runtime_archive_keeps_the_players_own_build_with_its_corresponding_source(tmp_path):
    script = load_script('archive_runtime')
    tools = tmp_path / '.tools'
    (tools / 'mpv-patched' / 'licenses' / 'libass').mkdir(parents=True)
    (tools / 'mpv-build' / 'sources').mkdir(parents=True)
    (tools / 'mpv-patched' / 'mpv.exe').write_bytes(b'mpv')
    (tools / 'mpv-patched' / 'licenses' / 'libass' / 'COPYING').write_bytes(b'ISC')
    (tools / 'mpv-patched' / 'luxacris-install.json').write_text(json.dumps(
        {'repository': "The player's mpv build (installer/mpv-patches)", 'release': '20261018',
         'digest': 'sha256:' + '0' * 64}))
    package = tools / 'mpv-build' / 'sources' / 'mingw-w64-libass-0.17.4-1.src.tar.zst'
    package.write_bytes(b'source package')
    (tools / 'mpv-patched' / 'corresponding-source.txt').write_text(
        f"{hashlib.sha256(b'source package').hexdigest()}  {package.name}  "
        f"https://repo.msys2.org/mingw/sources/{package.name}\n")
    target, entries = script.archive('mpv-patched', tools, tmp_path / 'archive')
    assert target == tmp_path / 'archive' / 'mpv-patched' / '20261018'
    assert {'installed/mpv.exe', 'installed/licenses/libass/COPYING', 'installed/corresponding-source.txt',
            f'source/{package.name}', 'source/installer/mpv-patches/build-mpv.sh',
            'source/installer/mpv-patches/0001-vo_gpu_next-add-sub-ass-color-space.patch',
            'source/luxacris/__init__.py', 'source/luxacris/mpv_build.py'} <= set(entries)     # build-mpv.sh's check
    assert (target / 'source' / 'luxacris' / 'mpv_build.py').read_bytes() == (
        Path(__file__).resolve().parents[1] / 'luxacris' / 'mpv_build.py').read_bytes()
    assert (target / 'source' / package.name).read_bytes() == b'source package'
    # build-mpv.sh's root, REPO=$HERE/../.., from its archived folder is source/, where its check is
    script_text = (target / 'source' / 'installer' / 'mpv-patches' / 'build-mpv.sh').read_text()
    assert 'REPO=$(cd "$HERE/../.." && pwd)' in script_text
    assert 'cd "$REPO" && python -m luxacris.mpv_build marks' in script_text
    root = (target / 'source' / 'installer' / 'mpv-patches' / '..' / '..').resolve()
    assert root == (target / 'source').resolve()
    assert (root / 'luxacris' / 'mpv_build.py').is_file() and (root / 'luxacris' / '__init__.py').is_file()
    package.write_bytes(b'another download')
    with pytest.raises(SystemExit, match='not the file corresponding-source.txt records'):
        script.archive('mpv-patched', tools, tmp_path / 'other')
    assert not (tmp_path / 'other').exists()
    # A tree at another build's patches: its patch is not the one the build records
    package.write_bytes(b'source package')
    record = json.loads((tools / 'mpv-patched' / 'luxacris-install.json').read_text())
    patch = '0001-vo_gpu_next-add-sub-ass-color-space.patch'
    record['patches'] = {patch: '0' * 64}
    (tools / 'mpv-patched' / 'luxacris-install.json').write_text(json.dumps(record))
    with pytest.raises(SystemExit, match='not the patch the build records'):
        script.archive('mpv-patched', tools, tmp_path / 'other')
    assert not (tmp_path / 'other').exists()
    # ... or one patch the build records where the tree holds more: a later build's tree
    archived = target / 'source' / 'installer' / 'mpv-patches' / patch
    record['patches'] = {patch: hashlib.sha256(archived.read_bytes()).hexdigest()}
    (tools / 'mpv-patched' / 'luxacris-install.json').write_text(json.dumps(record))
    with pytest.raises(SystemExit, match='patches the build does not record'):
        script.archive('mpv-patched', tools, tmp_path / 'other')
    assert not (tmp_path / 'other').exists()
    folder = Path(__file__).resolve().parents[1] / 'installer' / 'mpv-patches'
    record['patches'] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.glob('*.patch')}
    (tools / 'mpv-patched' / 'luxacris-install.json').write_text(json.dumps(record))
    assert script.archive('mpv-patched', tools, tmp_path / 'other')[0].is_dir()


def test_the_background_check_says_why_it_did_not_finish(monkeypatch):
    """A check that ends on an error says so in the player's log; another player holding the lock
    (it is checking) says nothing."""
    started, lines = [], []
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(m, 'off_reason', lambda *a, **k: '')
    monkeypatch.setattr(m, 'enabled', lambda: True)
    monkeypatch.setattr(m, 'selected_mpv', lambda final=True: None)
    selections = []
    monkeypatch.setattr(m, 'selected_mpv', lambda final=True: selections.append(final))
    monkeypatch.setattr(m, 'build_info', lambda root: {'version': '0.11.0'})
    monkeypatch.setattr(m, 'bundled_build', lambda root: BUNDLED)
    monkeypatch.setattr(m.threading, 'Thread', lambda target, **kw: SimpleNamespace(start=lambda: started.append(target)))
    for error in (PermissionError(13, 'Access is denied', 'state.json'), updates.Busy(13, 'held'),
                  ValueError('The update manifest is older than one already seen')):
        def fail(*args, error=error, **kwargs):
            raise error
        monkeypatch.setattr(m, 'check_for_update', fail)
        m.start_optional_update(delay=0, log=lines.append)
        started.pop()()
    assert selections == [False, False, False]       # each launch selects first (the early call)
    assert lines == ['mpv security update: the check did not finish (Access is denied)',
                     'mpv security update: the check did not finish (the update manifest is older than one already seen)']


@pytest.mark.parametrize('name', ['-P', '--to-stdout', 'mpv/-x', '.hidden', 'mpv/..', 'mpv/.config', 'mpv.exe.',
                                  'doc/x.', 'CON', 'nul.dll', 'mpv/AUX.txt', 'com1', 'LPT9.exe', 'prn'])
def test_a_listed_name_never_reads_as_an_option_or_a_hidden_part(name):
    assert not m.safe_name(name)


@pytest.mark.parametrize('name', ['mpv.exe', 'doc/mpv.com', 'console.dll', 'com10.dll', 'auxiliary/x.txt'])
def test_ordinary_names_are_listed(name):
    assert m.safe_name(name)


def test_tar_is_told_where_the_names_start(tmp_path, monkeypatch):
    """The names follow '--', so tar never reads one as an option."""
    archive = tmp_path / 'build.7z'
    archive.write_bytes(m.SEVEN_ZIP + b'rest')
    calls = []
    monkeypatch.setattr(m, 'tar_exe', lambda: archive)        # any file that exists
    monkeypatch.setattr(m.subprocess, 'run', lambda args, **kwargs: calls.append(args) or SimpleNamespace(returncode=1))
    with pytest.raises(ValueError, match='could not be unpacked'):
        m.unpack(archive, ['mpv.exe'], tmp_path / 'out')
    assert calls[0][-2:] == ['--', 'mpv.exe']


def test_a_zip_name_outside_the_target_is_refused_before_it_is_written(tmp_path):
    archive = tmp_path / 'build.zip'
    with zipfile.ZipFile(archive, 'w') as out:
        out.writestr('../outside.dll', b'x')
    with pytest.raises(ValueError, match='has no'):
        m.unpack(archive, ['../outside.dll'], tmp_path / 'target')
    assert not (tmp_path / 'outside.dll').exists()


# ------------------------------------------------------------------ the player's own builds only

def nothing_staged(env):
    """The working mpv stays: nothing staged, no build folder, the smoke test never ran, the installer's mpv runs."""
    state = updates.read_state(env.cache)
    assert 'pending' not in state and 'active' not in state
    assert not [p for p in env.cache.iterdir() if p.is_dir()]
    assert env.smoke == []
    new_session()
    from luxacris.config import executable
    assert executable('mpv') == str(env.installed)
    return state


def test_a_stock_build_is_refused_before_its_download_and_the_working_mpv_stays(env):
    """A signed manifest that names a stock mpv (shinchiro's: one mpv.exe, libplacebo inside it) is refused with
    the reason, before anything is downloaded; the check is not tried again before a week."""
    stock = {'mpv.exe': b'mpv 20261015 with libplacebo inside', 'd3dcompiler_43.dll': b'd3d'}
    manifest = env.publish('20261015', contents=stock, files=listed(stock))
    state = env.check()
    assert state['status'] == ("mpv build 20261015 was refused: it is not the player's own build: it has no "
                               "luxacris-install.json and no SHA256SUMS; the installed mpv runs")
    assert manifest['urls'][0] not in env.server.calls
    assert state['next_check'] == updates.WEEK * 3 + updates.WEEK
    assert state['sequence'] == manifest['sequence']      # the manifest itself was valid
    nothing_staged(env)


@pytest.mark.parametrize('mark', mpv_build.MARKS, ids=lambda mark: mark.text)
def test_a_build_without_a_patch_mark_is_refused_and_never_runs(env, mark):
    """Every mark of mpv_build.MARKS (the list build-mpv.sh checks) is checked before anything of the update runs."""
    files = {**own_build('20261015', without=(mark.text,)), UNLISTED: b'not listed'}
    env.publish('20261015', contents=files, files=listed(files))
    state = env.check()
    name = mpv_build.FILE_NAMES[mark.file]
    assert state['status'] == (f"mpv build 20261015 was refused: its {name} lacks the player's change for "
                               f"{mark.change}; the installed mpv runs")
    nothing_staged(env)


def mismatched(kind):
    files = own_build('20261015')
    if kind == "another build's mpv.exe":
        files['mpv.exe'] = own_build('20261022')['mpv.exe']        # SHA256SUMS still lists 20261015's
    elif kind == 'a record of another release':
        files[mpv_build.RECORD] = json.dumps({'release': '20261022',
                                              'digest': 'sha256:' + sha(files[mpv_build.SUMS])}).encode()
    elif kind == "a record of another build's SHA256SUMS":
        files[mpv_build.RECORD] = own_build('20261015', without=('frame_px_active',))[mpv_build.RECORD]
    elif kind == 'part of the build':
        files = {name: data for name, data in files.items() if name != 'avcodec-63.dll'}   # SHA256SUMS lists it
    elif kind == 'a file outside the build':
        files['extra.dll'] = b'not in SHA256SUMS'
    elif kind == 'another libplacebo':
        files = with_records({**{n: d for n, d in files.items() if n != PLACEBO_DLL},
                              'libplacebo-373.dll': files[PLACEBO_DLL]}, '20261015')
    elif kind == 'two libplacebos':
        files = with_records({**files, 'libplacebo-373.dll': files[PLACEBO_DLL]}, '20261015')
    return files


MISMATCHES = {
    "another build's mpv.exe": 'its files are not the set its SHA256SUMS lists',
    'a record of another release': 'its luxacris-install.json is for another build',
    "a record of another build's SHA256SUMS": 'its luxacris-install.json is for another build',
    'part of the build': 'its files are not the set its SHA256SUMS lists',
    'a file outside the build': 'its files are not the set its SHA256SUMS lists',
    'another libplacebo': 'its mpv.exe does not load its libplacebo-373.dll',
    'two libplacebos': "it is not the player's own build: it has 2 libplacebo DLLs",
}


@pytest.mark.parametrize('kind', MISMATCHES)
def test_a_mismatched_set_is_refused_so_a_patched_libplacebo_never_runs_with_another_mpv(env, kind):
    """The update replaces the whole runtime: the files the signed manifest lists must be exactly the build its
    SHA256SUMS and luxacris-install.json describe, and its mpv.exe must load its own libplacebo DLL."""
    files = mismatched(kind)
    env.publish('20261015', contents=files, files=listed(files))
    state = env.check()
    assert state['status'] == f'mpv build 20261015 was refused: {MISMATCHES[kind]}; the installed mpv runs'
    nothing_staged(env)


def test_a_staged_stock_build_is_never_selected(env):
    """A record of a build without the player's layout (as an updater that took stock builds staged) never runs,
    even with its signed manifest and digests intact."""
    stock = {'mpv.exe': b'stock mpv', 'mpv.com': b'console'}
    manifest = env.publish('20261015', contents=stock, files=listed(stock))
    folder = env.cache / '20261015'
    folder.mkdir(parents=True)
    for name, data in stock.items():
        (folder / name).write_bytes(data)
    (folder / m.SIGNED_NAME).write_bytes(env.server.files[HOST])
    record = m.record_of(manifest, '0.11.0')
    record['stamps'] = m.stamps(folder, record['files'])
    updates.save_state(env.cache, {'pending': record})
    assert m.validated_path(env.cache, record, BUNDLED) is None
    assert m.validated_path(env.cache, record, BUNDLED, quick=True) is None
    new_session()
    from luxacris.config import executable
    assert executable('mpv') == str(env.installed)


def test_the_signing_script_packs_the_players_own_build_and_refuses_any_other(tmp_path, capsys, monkeypatch):
    script = load_script('mpv_update')
    key = tmp_path / 'offline' / 'k.pem'
    script.main(['keygen', '--out', str(key), '--no-passphrase'])
    public = capsys.readouterr().out.strip()
    monkeypatch.setattr(script, 'mpv_version', lambda mpv: 'v0.41.0-1100-gabcdef')
    url = ARCHIVE.format(build='20261015')

    def folder(name, files):
        path = tmp_path / name
        for file, data in files.items():
            (path / file).parent.mkdir(parents=True, exist_ok=True)
            (path / file).write_bytes(data)
        return path

    build = folder('mpv-patched', own_build('20261015'))
    archive = tmp_path / 'dist' / 'mpv-20261015.zip'
    assert script.main(['pack', '--build-folder', str(build), '--out', str(archive)]) == 0
    with zipfile.ZipFile(archive) as packed:
        assert sorted(packed.namelist()) == sorted(own_build('20261015'))
    with pytest.raises(SystemExit, match='never overwritten'):
        script.pack(build, archive)
    out = tmp_path / 'dist' / 'mpv-update.json'
    assert script.main(['sign', '--key', str(key), '--build', '20261015', '--archive', str(archive), '--url', url,
                        '--no-smoke', '--out', str(out)]) == 0
    assert m.verified_manifest(out.read_bytes(), (public,), HOST)['files'] == listed(own_build('20261015'))
    with pytest.raises(SystemExit, match='luxacris-install.json is for another build'):
        script.main(['sign', '--key', str(key), '--build', '20261022', '--archive', str(archive), '--url', url,
                     '--no-smoke', '--out', str(tmp_path / 'dist' / 'other.json')])
    # a stock archive, a build without a mark: refused at packing and at signing, nothing written
    stock = tmp_path / 'stock.zip'
    stock.write_bytes(archive_bytes({'mpv.exe': b'stock', 'd3dcompiler_43.dll': b'd3d'}))
    with pytest.raises(SystemExit, match="refused, as players would refuse it: it is not the player's own build"):
        script.main(['sign', '--key', str(key), '--build', '20261015', '--archive', str(stock), '--url', url,
                     '--no-smoke', '--out', str(tmp_path / 'dist' / 'stock.json')])
    unmarked = folder('unmarked', own_build('20261015', without=('frame_px_active',)))
    with pytest.raises(SystemExit, match="its libplacebo lacks the player's change for the HDR frame average"):
        script.main(['pack', '--build-folder', str(unmarked), '--out', str(tmp_path / 'dist' / 'unmarked.zip')])
    unmarked_zip = tmp_path / 'unmarked.zip'
    unmarked_zip.write_bytes(archive_bytes(own_build('20261015', without=('frame_px_active',))))
    with pytest.raises(SystemExit, match="its libplacebo lacks the player's change for the HDR frame average"):
        script.main(['sign', '--key', str(key), '--build', '20261015', '--archive', str(unmarked_zip), '--url', url,
                     '--no-smoke', '--out', str(tmp_path / 'dist' / 'unmarked.json')])
    with pytest.raises(SystemExit, match='no readable luxacris-install.json'):
        script.pack(folder('stock', {'mpv.exe': b'stock'}), tmp_path / 'dist' / 'stock.zip')
    assert sorted(p.name for p in (tmp_path / 'dist').iterdir()) == ['mpv-20261015.zip', 'mpv-update.json']


# ------------------------------------------------------------------ staged builds: promotion and read errors

def test_the_start_that_promotes_a_staged_build_hashes_it_once(env, monkeypatch):
    env.publish('20261015')
    env.check()
    new_session()
    calls = []
    real = m.validated_path
    monkeypatch.setattr(m, 'validated_path', lambda *a, **k: calls.append(k) or real(*a, **k))
    assert m.selected_mpv() == str(env.cache / '20261015' / 'mpv.exe')
    assert calls == [{'hold': True}]                 # promoted from its one check, its files held
    assert updates.read_state(env.cache)['active']['build'] == '20261015'
    with pytest.raises(PermissionError):
        (env.cache / '20261015' / 'mpv.exe').unlink()


def test_an_active_build_without_the_players_layout_says_why_it_does_not_run(env):
    stock = {'mpv.exe': b'stock mpv', 'mpv.com': b'console'}
    manifest = env.publish('20261015', contents=stock, files=listed(stock))
    folder = env.cache / '20261015'
    folder.mkdir(parents=True)
    for name, data in stock.items():
        (folder / name).write_bytes(data)
    (folder / m.SIGNED_NAME).write_bytes(env.server.files[HOST])
    updates.save_state(env.cache, {'active': m.record_of(manifest, '0.11.0')})
    new_session()
    assert m.selected_mpv() is None
    assert m.running_text(str(env.installed)) == (
        "mpv build 20260928 (installed) · the security update 20261015 was refused: it is "
        "not the player's own build: it has no luxacris-install.json and no SHA256SUMS")


def test_a_file_that_cannot_be_read_defers_the_update_for_a_day_not_a_week(env, monkeypatch):
    """A read error is no verdict on the build: the check is tried again after a day, as for any failure."""
    import pathlib
    env.publish('20261015')
    real = pathlib.Path.read_bytes

    def locked(self):
        if self.name == 'mpv.exe' and '.partial' in str(self):
            raise PermissionError(13, 'Access is denied')
        return real(self)
    monkeypatch.setattr(pathlib.Path, 'read_bytes', locked)
    now = updates.WEEK * 3
    state = env.check(now=now)
    assert state['status'] == 'Update deferred: access is denied'
    assert state['next_check'] == now + updates.RETRY
    assert 'pending' not in state and env.smoke == []


def test_the_smoke_test_leaves_the_players_path_and_loader_as_they_were(tmp_path, monkeypatch):
    from luxacris import vulkan_loader
    staged = tmp_path / '20261015.1.partial' / 'files'
    (staged / 'vulkan-loader').mkdir(parents=True)
    (staged / 'vulkan-loader' / 'vulkan-1.dll').write_bytes(b'loader')
    bundled = vulkan_loader.Loader('bundled', str(staged / 'vulkan-loader' / 'vulkan-1.dll'))
    monkeypatch.setattr(vulkan_loader, 'choose', lambda mpv, folders=None: bundled)
    monkeypatch.setenv('PATH', r'C:\Windows\System32')
    before = list(vulkan_loader._LAST)
    seen = []

    def run(args, **kwargs):
        seen.append(os.environ['PATH'])            # the staged mpv runs with its own loader
        return SimpleNamespace(returncode=1, stdout='')
    monkeypatch.setattr(m.subprocess, 'run', run)
    with pytest.raises(ValueError, match='does not report the signed version'):
        m.smoke_test(staged / 'mpv.exe', 'v0.41.0-20261015')
    assert seen and seen[0].startswith(str(staged / 'vulkan-loader'))
    assert os.environ['PATH'] == r'C:\Windows\System32'
    assert vulkan_loader._LAST == before and vulkan_loader.chosen(staged / 'mpv.exe') is None
