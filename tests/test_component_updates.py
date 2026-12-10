# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
from contextlib import contextmanager
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import threading
from types import SimpleNamespace
import urllib.error
import urllib.request

import pytest

from luxacris import component_updates as updates
from luxacris import openpgp
from openpgp_keys import signing_key


@pytest.fixture(autouse=True)
def pinned_test_key(monkeypatch):
    """yt-dlp's checksums are signed here with a test key, pinned in place of yt-dlp's."""
    key = signing_key()
    monkeypatch.setattr(updates, 'pinned_keys', lambda: openpgp.keys(key.public()))
    return key


def checksums(data=b'extractor'):
    return (f'{hashlib.sha256(b"linux").hexdigest()}  yt-dlp_linux\n'
            f'{hashlib.sha256(data).hexdigest()}  yt-dlp.exe\n').encode()


def signed(fetch, data=b'extractor', sums=None, signature=None):
    """``fetch`` that also serves the release's SHA2-256SUMS (listing ``data``) and its signature
    by the pinned test key."""
    sums = checksums(data) if sums is None else sums
    signature = signing_key().sign(sums) if signature is None else signature
    def serve(url, limit):
        if url.endswith('/' + updates.SUMS):
            return sums
        if url.endswith('/' + updates.SUMS_SIGNATURE):
            return signature
        return fetch(url, limit)
    return serve


def test_updates_default_on_and_respect_explicit_opt_out(monkeypatch):
    """The opt-out lives under one key (a new key would lose a user's opt-out), read as a bool that defaults
    to on."""
    from PySide6 import QtCore
    from luxacris import app_ids
    stored, reads = {}, []
    saved = QtCore.QSettings.Status.NoError
    class Settings:
        def __init__(self, *scope):
            assert scope == app_ids.MAINTENANCE_SCOPE
        def value(self, key, default, type):
            reads.append((key, default, type))
            return stored.get(key, default)
        def setValue(self, key, value):
            stored[key] = value
        def sync(self): pass
        # what the settings check reads after the write (luxacris.settings_check): saved
        def isWritable(self): return True
        def status(self): return saved
    from luxacris import settings_check
    monkeypatch.setattr(settings_check, 'open_store', lambda scope: Settings(*scope))
    assert updates.enabled() is True
    updates.set_enabled(False)
    assert updates.enabled() is False
    assert reads == [('updateExtractor', True, bool)] * 2 and stored == {'updateExtractor': False}


def release(data=b'extractor', **changes):
    value = dict(tag_name='2026.09.29', draft=False, prerelease=False,
                 assets=[dict(name='yt-dlp.exe', size=len(data),
                              browser_download_url='https://github.com/yt-dlp/yt-dlp/releases/download/2026.09.29/yt-dlp.exe',
                              digest='sha256:' + hashlib.sha256(data).hexdigest()),
                         dict(name='SHA2-256SUMS'), dict(name='SHA2-256SUMS.sig')])
    value.update(changes)
    return value


@pytest.mark.parametrize('tag', ['../../evil', 'nightly', '2026.13.40', '2026.09.29/evil', '2026.9.29.exe'])
def test_only_stable_date_versions(tag):
    with pytest.raises(ValueError):
        updates.version(tag)


def test_release_rejects_untrusted_url_missing_digest_and_prerelease():
    for change in ('url', 'digest', 'prerelease'):
        value = release()
        if change == 'url':
            value['assets'][0]['browser_download_url'] = 'https://example.org/yt-dlp.exe'
        elif change == 'digest':
            del value['assets'][0]['digest']
        else:
            value['prerelease'] = True
        with pytest.raises(ValueError):
            updates.release_asset(value)


def test_a_requested_download_is_staged_verified_and_activated_next_launch(tmp_path, monkeypatch):
    payload = b'verified extractor'
    calls = []
    def fetch(url, limit):
        calls.append(url)
        return json.dumps(release(payload)).encode() if url == updates.API else payload
    monkeypatch.setattr(updates, 'fetch', signed(fetch, payload))
    monkeypatch.setattr(updates.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=0, stdout='2026.09.29\n'))
    updates.check_for_update(tmp_path, now=updates.WEEK * 2, force=True)       # the user's Download
    state = updates.read_state(tmp_path)
    assert 'pending' in state and 'active' not in state and state['pending']['requested'] is True
    # The release, its checksums and their signature, then the download.
    assert calls == [updates.API, f'{updates.RELEASES}/2026.09.29/yt-dlp.exe']
    assert updates.validated_path(tmp_path, state['pending']).read_bytes() == payload
    updates.check_for_update(tmp_path, now=updates.WEEK * 2 + 1)                 # the weekly check: not due
    assert len(calls) == 2
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'enabled', lambda: True)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    updates.selected_extractor.cache_clear()
    try:
        assert Path(updates.selected_extractor()).read_bytes() == payload
        assert 'active' in updates.read_state(tmp_path)
        assert 'pending' not in updates.read_state(tmp_path)
        assert updates.downloaded_record()['version'] == '2026.09.29'
        # The updates switch is about checks: the copy the user asked for runs with it off too.
        monkeypatch.setattr(updates, 'enabled', lambda: False)
        updates.selected_extractor.cache_clear()
        assert Path(updates.selected_extractor()).read_bytes() == payload
    finally:
        updates.selected_extractor.cache_clear()


def test_a_busy_update_folder_is_read_again_at_the_next_selection(tmp_path, monkeypatch):
    """Another player holding the lock past the wait (or a file error) finds no copy this time, and is
    not kept: the next call, with state.json unchanged, selects the copy."""
    updates.save_state(tmp_path, {'active': stage(tmp_path, '2026.09.29')})
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    real, busy = updates.locked, [True]

    def locked(folder, wait=0):
        if busy.pop() if busy else False:
            raise updates.Busy('another player holds the update lock')
        return real(folder, wait=wait)
    monkeypatch.setattr(updates, 'locked', locked)
    updates.selected_extractor.cache_clear()
    try:
        assert updates.selected_extractor() is None
        assert updates.selected_extractor() == str(tmp_path / '2026.09.29' / 'yt-dlp.exe')
    finally:
        updates.selected_extractor.cache_clear()


def test_nothing_is_downloaded_or_used_that_the_user_did_not_ask_for(tmp_path, monkeypatch, release_handles):
    """The weekly check runs only for a copy the user asked for; an earlier version's own update
    (no ``requested``) is never used, and a check without a copy creates nothing."""
    calls = []
    monkeypatch.setattr(updates, 'fetch', lambda url, limit: calls.append(url) or pytest.fail('no network'))
    empty = tmp_path / 'empty'
    assert updates.check_for_update(empty, now=updates.WEEK * 2) is None and not empty.exists()
    old = stage(tmp_path, '2026.09.29')
    old.pop('requested')
    updates.save_state(tmp_path, {'active': old, 'last_check': 0})
    assert updates.validated_path(tmp_path, old) is None
    assert updates.check_for_update(tmp_path, now=updates.WEEK * 2) is None and not calls
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'enabled', lambda: True)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    started = []
    monkeypatch.setattr(updates, 'threading', SimpleNamespace(Thread=lambda *a, **kw: started.append(kw) or pytest.fail('no check')))
    updates.selected_extractor.cache_clear()
    try:
        assert updates.selected_extractor() is None and updates.downloaded_record() == {}
        updates.start_optional_update()         # a player's start: no copy, no check
        assert not started
    finally:
        updates.selected_extractor.cache_clear()


@pytest.mark.parametrize('failure', ['network', 'checksum', 'startup'])
def test_failed_updates_never_replace_working_extractor(tmp_path, monkeypatch, failure):
    def fetch(url, limit):
        if failure == 'network':
            raise OSError('offline')
        if url == updates.API:
            return json.dumps(release()).encode()
        return b'tampered' if failure == 'checksum' else b'extractor'
    monkeypatch.setattr(updates, 'fetch', signed(fetch))
    monkeypatch.setattr(updates.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=1, stdout=''))
    updates.check_for_update(tmp_path, now=updates.WEEK * 2, force=True)
    state = updates.read_state(tmp_path)
    assert 'pending' not in state and 'active' not in state
    assert state['status'].startswith('Update deferred:')


@pytest.fixture
def release_handles():
    yield
    while updates._IN_USE:
        updates._IN_USE.pop().close()


@contextmanager
def held(path):
    """Another program holding ``path`` (a Windows byte-range lock): every read of it fails until it lets go."""
    import msvcrt
    size = path.stat().st_size
    with open(path, 'r+b') as stream:
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, size)
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, size)


def stage(folder, tag, data=b'extractor'):
    """A verified copy the user asked for, as a record."""
    (folder / tag).mkdir(parents=True, exist_ok=True)
    (folder / tag / 'yt-dlp.exe').write_bytes(data)
    return {'version': tag, 'sha256': hashlib.sha256(data).hexdigest(), 'requested': True}


@pytest.mark.parametrize('url, trusted', [
    ('https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest', True),
    ('https://github.com/yt-dlp/yt-dlp/releases/download/2026.09.29/yt-dlp.exe', True),
    ('https://release-assets.githubusercontent.com/github-production-release-asset/1', True),
    ('http://github.com/yt-dlp/yt-dlp/releases/download/2026.09.29/yt-dlp.exe', False),
    ('https://github.com.evil.example/yt-dlp.exe', False),
    ('https://evilgithubusercontent.com/yt-dlp.exe', False),
    ('ftp://github.com/yt-dlp.exe', False)])
def test_only_https_github_addresses_are_trusted(url, trusted):
    assert updates.trusted_url(url) is trusted
    request = urllib.request.Request('https://github.com/yt-dlp/yt-dlp/releases/download/2026.09.29/yt-dlp.exe')
    handler = updates.TrustedRedirects()
    response = io.BytesIO()
    if trusted:
        assert handler.redirect_request(request, response, 302, 'Found', {}, url).full_url == url
    else:
        with pytest.raises(ValueError, match='untrusted'):
            handler.redirect_request(request, response, 302, 'Found', {}, url)
        assert response.closed


class Response(io.BytesIO):
    def __init__(self, data, url, length=None):
        super().__init__(data)
        self.url = url
        self.headers = {} if length is None else {'Content-Length': str(length)}

    def geturl(self):
        return self.url


def test_a_redirect_handler_set_on_the_module_is_the_one_fetch_uses(monkeypatch):
    """TrustedRedirects is defined at the first fetch (no urllib.request at the player's start); one set
    on the module, as a test patches it, is still the one used."""
    made = []

    class Redirects(updates.TrustedRedirects):
        def __init__(self, trusted):
            made.append(trusted)
            super().__init__(trusted)
    monkeypatch.setattr(updates, 'TrustedRedirects', Redirects)
    monkeypatch.setattr(updates.urllib.request, 'build_opener',
                        lambda *handlers: SimpleNamespace(handlers=handlers, open=lambda request, timeout: (
                            pytest.fail('not ours') if not isinstance(handlers[0], Redirects) else
                            Response(b'ok', updates.API))))
    assert updates.fetch(updates.API, 1000) == b'ok' and made == [updates.trusted_url]


def test_a_busy_update_folder_is_read_again_and_says_why(monkeypatch, tmp_path):
    """Another player holding the folder's lock: no copy for now, the reason says so, and the
    next call reads the folder again (a busy moment is not kept for the session)."""
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    (tmp_path / 'state.json').write_text('{}', encoding='utf-8')
    updates.selected_extractor.cache_clear()

    def busy(folder, wait=0):
        raise updates.Busy('another player holds the update lock')
    monkeypatch.setattr(updates, 'locked', busy)
    try:
        assert updates.selected_extractor() is None
        assert updates.selected_why() == 'another update is running; try again in a moment'
        monkeypatch.setattr(updates, '_select', lambda folder: 'C:/updates/yt-dlp.exe')
        assert updates.selected_extractor() == 'C:/updates/yt-dlp.exe' and updates.selected_why() == ''
    finally:
        updates.selected_extractor.cache_clear()


def test_fetch_rejects_plain_http_untrusted_final_address_and_oversized_bodies(monkeypatch):
    responses = []
    monkeypatch.setattr(updates.urllib.request, 'build_opener',
                        lambda *handlers: SimpleNamespace(open=lambda request, timeout: responses.pop(0)))
    with pytest.raises(ValueError, match='untrusted'):
        updates.fetch('http://api.github.com/', 10)
    responses.append(Response(b'data', 'https://attacker.example/yt-dlp.exe'))
    with pytest.raises(ValueError, match='untrusted'):
        updates.fetch(updates.API, 10)
    # A missing or false Content-Length does not bypass the streaming limit.
    responses.append(Response(b'x' * 11, updates.API))
    with pytest.raises(ValueError, match='larger'):
        updates.fetch(updates.API, 10)
    responses.append(Response(b'x', updates.API, length=11))
    with pytest.raises(ValueError, match='larger'):
        updates.fetch(updates.API, 10)
    responses.append(Response(b'x' * 10, updates.API))
    assert updates.fetch(updates.API, 10) == b'x' * 10


def test_a_trickling_server_is_given_up_at_the_deadline(monkeypatch):
    """A byte every 10 s keeps each receive inside the socket timeout: the download stops at its
    deadline, not once the whole body has trickled in."""
    clock = [0.0]

    class Trickle(Response):
        def read(self, size=-1):             # waits for all `size` bytes
            data = super().read(size)
            clock[0] += 10.0 * len(data)
            return data

        def read1(self, size=-1):            # one receive: one byte
            data = super().read1(1)
            clock[0] += 10.0 * len(data)
            return data
    monkeypatch.setattr(updates, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(updates.urllib.request, 'build_opener', lambda *handlers: SimpleNamespace(
        open=lambda request, timeout: Trickle(b'x' * 1000, updates.API)))
    with pytest.raises(TimeoutError):
        updates.fetch(updates.API, 10_000, deadline=60)
    assert clock[0] <= 70


def test_download_does_not_hold_the_lock_and_leaves_no_partial_files(tmp_path, monkeypatch):
    payload = b'verified extractor'
    def fetch(url, limit):
        # Another launch can select its extractor while this download runs.
        with updates.locked(tmp_path):
            pass
        return json.dumps(release(payload)).encode() if url == updates.API else payload
    monkeypatch.setattr(updates, 'fetch', signed(fetch, payload))
    monkeypatch.setattr(updates.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=1, stdout=''))
    updates.check_for_update(tmp_path, now=updates.WEEK * 2, force=True)
    state = updates.read_state(tmp_path)
    assert state['status'] == 'Update deferred: updated extractor did not pass its startup check'
    assert not (tmp_path / '2026.09.29').exists()
    assert not list(tmp_path.rglob('*.exe'))


def test_failed_or_interrupted_checks_retry_after_a_day(tmp_path, monkeypatch, release_handles):
    updates.save_state(tmp_path, {'active': stage(tmp_path, '2026.08.19')})
    calls = []
    def fetch(url, limit):
        calls.append(url)
        raise urllib.error.URLError('getaddrinfo failed')
    monkeypatch.setattr(updates, 'fetch', fetch)
    start = updates.WEEK * 2
    updates.check_for_update(tmp_path, now=start)
    assert updates.read_state(tmp_path)['status'] == 'Update deferred: GitHub could not be reached (offline?)'
    updates.check_for_update(tmp_path, now=start + updates.RETRY - 1)
    assert len(calls) == 1
    updates.check_for_update(tmp_path, now=start + updates.RETRY)
    assert len(calls) == 2


@pytest.mark.parametrize('state', [{'last_check': 'garbage'}, {'next_check': None},
                                   {'last_check': 4e9}, {'next_check': 4e9}])
def test_corrupt_or_future_check_times_do_not_disable_updates(tmp_path, monkeypatch, state):
    tmp_path.joinpath('state.json').write_text(json.dumps({**state, 'active': stage(tmp_path, '2026.10.01')}))
    calls = []
    monkeypatch.setattr(updates, 'fetch', lambda url, limit: calls.append(url) or json.dumps(release()).encode())
    updates.check_for_update(tmp_path, now=1.7e9)
    assert calls == [updates.API]
    assert updates.read_state(tmp_path)['status'] == updates.UP_TO_DATE


def test_superseded_versions_are_pruned_unless_another_instance_uses_them(tmp_path, monkeypatch, release_handles):
    in_use = stage(tmp_path, '2026.07.01', b'old but running')
    stale = stage(tmp_path, '2026.08.01', b'stale')
    active = stage(tmp_path, '2026.09.29')
    (tmp_path / '2026.09.29' / 'yt-dlp.4242.pending.exe').write_bytes(b'abandoned')
    assert updates.validated_path(tmp_path, in_use, hold=True)
    updates.save_state(tmp_path, {'active': active, 'last_check': 0})
    monkeypatch.setattr(updates, 'fetch', lambda url, limit: json.dumps(release()).encode())
    updates.check_for_update(tmp_path, now=updates.WEEK * 2)
    assert (tmp_path / '2026.09.29' / 'yt-dlp.exe').is_file()
    assert not (tmp_path / '2026.09.29' / 'yt-dlp.4242.pending.exe').exists()
    assert not (tmp_path / '2026.08.01').exists()
    assert updates.validated_path(tmp_path, stale) is None
    # Windows refuses to delete the extractor a running session holds open.
    assert (tmp_path / '2026.07.01' / 'yt-dlp.exe').read_bytes() == b'old but running'


def test_remove_deletes_the_downloaded_copy_with_its_records_and_leaves_deno(tmp_path, monkeypatch, release_handles):
    """Remove downloaded yt-dlp: this player lets go of its copy, the active and the staged version go with their
    records and the check's dates (the next Download starts afresh), and the report names both; Deno's copy and
    the state's other keys stay. Nothing downloaded: nothing to do, nothing created."""
    active, pending = stage(tmp_path, '2026.08.01', b'active'), stage(tmp_path, '2026.09.29', b'staged')
    deno = tmp_path / 'deno' / '2.9.7' / 'deno.exe'
    deno.parent.mkdir(parents=True)
    deno.write_bytes(b'deno')
    updates.save_state(tmp_path, {'active': active, 'pending': pending, 'status': 'ready', 'last_check': 1,
                                  'next_check': 2, 'checking_since': 3})
    assert updates.validated_path(tmp_path, active, hold=True)              # this player runs it
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    try:
        assert updates.remove(tmp_path) == (['2026.08.01', '2026.09.29'], '', '')
        assert updates.read_state(tmp_path) == {}
        assert not list(tmp_path.rglob('yt-dlp*')) and not updates._IN_USE
        assert sorted(p.name for p in tmp_path.iterdir()) == ['deno', 'state.json', 'update.lock']
        assert deno.read_bytes() == b'deno'
        assert updates.selected_extractor() is None and not updates.downloaded_record()
    finally:
        updates.selected_extractor.cache_clear()
    assert updates.remove(tmp_path / 'never') == ([], '', '') and not (tmp_path / 'never').exists()
    # A record that names no version is dropped, and nothing outside the folder is deleted.
    outside = tmp_path / 'outside' / 'yt-dlp.exe'
    outside.parent.mkdir()
    outside.write_bytes(b'not ours')
    (tmp_path / 'odd').mkdir()
    updates.save_state(tmp_path / 'odd', {'active': {'version': '../outside'}, 'pending': ['no record']})
    assert updates.remove(tmp_path / 'odd') == ([], '', '') and updates.read_state(tmp_path / 'odd') == {}
    assert outside.read_bytes() == b'not ours'
    # A record whose copy is already gone is dropped too.
    gone = stage(tmp_path / 'gone', '2026.09.29')
    (tmp_path / 'gone' / '2026.09.29' / 'yt-dlp.exe').unlink()
    updates.save_state(tmp_path / 'gone', {'active': gone, 'status': 'ready'})
    assert updates.remove(tmp_path / 'gone') == (['2026.09.29'], '', '') and updates.read_state(tmp_path / 'gone') == {}


def test_remove_keeps_a_copy_another_player_runs_and_holds_it_again(tmp_path, monkeypatch, release_handles):
    """Windows refuses to delete a copy another player (or a page opening there) runs: nothing changes (an update
    staged meanwhile and the check's record stay too), this player holds its copy again and keeps it (the staged
    update is not promoted), and the report says the copy stays and why; once that player is closed, Remove removes
    both."""
    active, pending = stage(tmp_path, '2026.09.29'), stage(tmp_path, '2026.10.06', b'staged')
    updates.save_state(tmp_path, {'active': active})
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    updates.selected_extractor.cache_clear()
    try:
        path = Path(updates.selected_extractor())                           # this player's hold
        state = {'active': active, 'pending': pending, 'status': 'ready', 'last_check': 1, 'next_check': 2}
        updates.save_state(tmp_path, state)                                 # a check staged an update since
        other = path.open('rb')                                             # another player's
        try:
            assert updates.remove(tmp_path) == ([], '2026.09.29', updates.IN_USE_ELSEWHERE)
        finally:
            other.close()
        assert updates.read_state(tmp_path) == state and path.is_file()
        assert (tmp_path / '2026.10.06' / 'yt-dlp.exe').read_bytes() == b'staged'
        assert len(updates._IN_USE) == 1 and Path(updates.selected_extractor()) == path
        with pytest.raises(PermissionError):
            path.unlink()
        assert updates.remove(tmp_path) == (['2026.09.29', '2026.10.06'], '', '')
        assert not path.exists() and updates.read_state(tmp_path) == {}
        assert not list(tmp_path.rglob('yt-dlp*'))
        assert updates.selected_extractor() is None             # the copy this player had chosen is gone
    finally:
        updates.selected_extractor.cache_clear()


def test_a_busy_remove_changes_nothing_and_this_player_keeps_its_copy(tmp_path, monkeypatch, release_handles):
    """Another player holding the update folder's lock: Remove gives up (Busy) before it changes anything, and this
    player keeps its copy, held (an update staged meanwhile is not promoted)."""
    active, pending = stage(tmp_path, '2026.09.29'), stage(tmp_path, '2026.10.06', b'staged')
    updates.save_state(tmp_path, {'active': active})
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    updates.selected_extractor.cache_clear()
    try:
        path = Path(updates.selected_extractor())
        state = {'active': active, 'pending': pending}
        updates.save_state(tmp_path, state)
        with updates.locked(tmp_path):                                      # another player's
            with pytest.raises(updates.Busy):
                updates.remove(tmp_path)
        assert updates.read_state(tmp_path) == state and Path(updates.selected_extractor()) == path
        assert len(updates._IN_USE) == 1
    finally:
        updates.selected_extractor.cache_clear()


def test_a_removal_stopped_at_the_staged_update_lets_go_of_the_deleted_copy(tmp_path, monkeypatch, release_handles):
    """The copy this player ran is deleted, then the staged update cannot be: its record stays with the check's
    dates, the report names both, and this player no longer gives the deleted file (the next lookup takes the
    staged update)."""
    active, pending = stage(tmp_path, '2026.09.29'), stage(tmp_path, '2026.10.06', b'staged')
    updates.save_state(tmp_path, {'active': active})
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    updates.selected_extractor.cache_clear()
    try:
        path = Path(updates.selected_extractor())
        dates = {'status': 'ready', 'last_check': 1, 'next_check': 2}
        updates.save_state(tmp_path, {'active': active, 'pending': pending, **dates})
        staged = tmp_path / '2026.10.06' / 'yt-dlp.exe'
        other = staged.open('rb')
        try:
            assert updates.remove(tmp_path) == (['2026.09.29'], '2026.10.06', updates.IN_USE_ELSEWHERE)
        finally:
            other.close()
        assert not path.exists() and updates.read_state(tmp_path) == {'pending': pending, **dates}
        assert Path(updates.selected_extractor()) == staged
    finally:
        updates.selected_extractor.cache_clear()


def test_a_stop_keeps_its_reason_where_the_state_cannot_be_saved_either(tmp_path, monkeypatch, release_handles):
    """A removal stopped at the staged update whose state then cannot be saved reports the stop's reason: that is
    why the staged update stays."""
    active, pending = stage(tmp_path, '2026.09.29'), stage(tmp_path, '2026.10.06', b'staged')
    updates.save_state(tmp_path, {'active': active, 'pending': pending})

    def save_state(folder, state):
        raise PermissionError(13, 'Access is denied', str(folder / 'state.json'))
    monkeypatch.setattr(updates, 'save_state', save_state)
    try:
        with (tmp_path / '2026.10.06' / 'yt-dlp.exe').open('rb'):         # another player's
            assert updates.remove(tmp_path) == (['2026.09.29'], '2026.10.06', updates.IN_USE_ELSEWHERE)
    finally:
        updates.selected_extractor.cache_clear()


def test_remove_says_a_file_error_and_lets_go_of_a_copy_it_deleted(tmp_path, monkeypatch, release_handles):
    """A delete refused for another reason gives that file error, nothing changed. A removal that deleted the copy
    but could not save its record reports the deletion and why, and this player no longer gives the deleted file;
    Remove again drops the record of a copy already gone."""
    active = stage(tmp_path, '2026.09.29')
    updates.save_state(tmp_path, {'active': active, 'status': 'ready'})
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    updates.selected_extractor.cache_clear()
    deleting, saving = Path.unlink, updates.save_state

    def unlink(path, *args, **kwargs):
        raise OSError(21, 'The device is not ready', str(path))
    try:
        path = Path(updates.selected_extractor())
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(Path, 'unlink', unlink)
            assert updates.remove(tmp_path) == ([], '2026.09.29', 'The device is not ready')
        assert updates.read_state(tmp_path) == {'active': active, 'status': 'ready'} and path.is_file()

        def save_state(folder, state):
            raise PermissionError(13, 'Access is denied', str(folder / 'state.json'))
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(updates, 'save_state', save_state)
            assert updates.remove(tmp_path) == (['2026.09.29'], '', updates.FOLDER_ERROR.format('Access is denied'))
        assert not path.exists() and updates.selected_extractor() is None
        assert deleting is Path.unlink and saving is updates.save_state
        assert updates.remove(tmp_path) == (['2026.09.29'], '', '') and updates.read_state(tmp_path) == {}
    finally:
        updates.selected_extractor.cache_clear()


def test_a_removed_copy_another_player_ran_goes_at_the_next_start_after_it(tmp_path, monkeypatch, release_handles):
    """Remove leaves an older version another player still runs (it has no record any more); the next start
    with no copy recorded removes it once that player has closed."""
    stage(tmp_path, '2026.08.01', b'old')
    active = stage(tmp_path, '2026.09.29')
    updates.save_state(tmp_path, {'active': active})
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    updates.selected_extractor.cache_clear()
    try:
        other = (tmp_path / '2026.08.01' / 'yt-dlp.exe').open('rb')        # another player's older copy
        try:
            assert updates.remove(tmp_path) == (['2026.09.29'], '', '')
            assert (tmp_path / '2026.08.01' / 'yt-dlp.exe').is_file()
        finally:
            other.close()
        updates.selected_extractor.cache_clear()                            # the next start
        assert updates.selected_extractor() is None
        assert sorted(p.name for p in tmp_path.iterdir()) == ['state.json', 'update.lock']
    finally:
        updates.selected_extractor.cache_clear()


def test_a_weekly_check_stages_nothing_for_a_copy_removed_while_it_ran(tmp_path, monkeypatch):
    """The user removes the downloaded copy while a player's weekly check fetches a newer one: the
    check stages and records nothing, so the removed copy does not come back."""
    payload = b'verified extractor'
    updates.save_state(tmp_path, {'active': stage(tmp_path, '2026.08.01', b'old'), 'last_check': 0})

    def fetch(url, limit):
        if url == updates.API:
            assert updates.remove(tmp_path) == (['2026.08.01'], '', '')
            return json.dumps(release(payload)).encode()
        return payload
    monkeypatch.setattr(updates, 'fetch', signed(fetch, payload))
    monkeypatch.setattr(updates.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=0, stdout='2026.09.29\n'))
    assert updates.check_for_update(tmp_path, now=updates.WEEK * 2) is None
    assert updates.read_state(tmp_path) == {}
    assert sorted(p.name for p in tmp_path.iterdir()) == ['state.json', 'update.lock']


@pytest.mark.skipif(os.name != 'nt', reason='Windows process ids')
def test_an_id_windows_opens_as_another_process_is_no_download_in_progress(tmp_path):
    """Windows opens a process id it never gives (4242, not a multiple of 4) as the process whose id it rounds
    down to (4240): a partial download named so is abandoned even while a player of this program has that id."""
    from luxacris import child_jobs
    alias = os.getpid() + 2
    assert child_jobs.running(os.getpid()) and not child_jobs.running(alias)
    assert child_jobs.program(alias) is None and child_jobs.program(os.getpid())
    # one Windows will not open (the system's, id 4): it exists, and the ids rounded down to it do not
    assert child_jobs.running(4) and not any(child_jobs.running(pid) for pid in (5, 6, 7))
    partial = tmp_path / '2026.09.29' / f'yt-dlp.{alias}.pending.exe'
    partial.parent.mkdir()
    partial.write_bytes(b'abandoned')
    assert not updates._downloading(partial)


def test_selection_waits_briefly_for_another_instance_and_holds_its_extractor(tmp_path, monkeypatch, release_handles):
    record = stage(tmp_path, '2026.09.29')
    updates.save_state(tmp_path, {'pending': record})
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'enabled', lambda: True)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    holding, release_lock = threading.Event(), threading.Event()
    def other_instance():
        with updates.locked(tmp_path):
            holding.set()
            release_lock.wait(5)
    thread = threading.Thread(target=other_instance)
    thread.start()
    holding.wait(5)
    timer = threading.Timer(.3, release_lock.set)
    timer.start()
    updates.selected_extractor.cache_clear()
    try:
        selected = Path(updates.selected_extractor())
        assert selected == tmp_path / '2026.09.29' / 'yt-dlp.exe'
        assert updates.read_state(tmp_path)['active'] == record
        with pytest.raises(PermissionError):
            selected.unlink()
    finally:
        timer.cancel()
        release_lock.set()
        thread.join()
        timer.join()
        updates.selected_extractor.cache_clear()


def test_a_corrupt_state_selects_nothing_instead_of_crashing(tmp_path, monkeypatch):
    (tmp_path / 'state.json').write_text(json.dumps({'active': ['not', 'a', 'dict']}))
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'enabled', lambda: True)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    updates.selected_extractor.cache_clear()
    try:
        assert updates.selected_extractor() is None
    finally:
        updates.selected_extractor.cache_clear()


def test_a_state_being_read_is_replaced_once_the_read_is_done(tmp_path):
    """read_state takes no lock: on Windows a state.json open for reading (another thread's
    read_state, a page's status line) cannot be replaced until it is closed. The save waits for
    it instead of losing a check's result (release_check.check raised PermissionError)."""
    updates.save_state(tmp_path, {'latest': 'v1.0.0'})
    reading, closed = threading.Event(), threading.Event()

    def reader():
        with (tmp_path / 'state.json').open('rb'):
            reading.set()
            closed.wait(5)
    thread = threading.Thread(target=reader)
    timer = threading.Timer(0.15, closed.set)
    thread.start()
    try:
        assert reading.wait(5)
        timer.start()
        updates.save_state(tmp_path, {'latest': 'v1.0.1'})
    finally:
        timer.cancel()
        closed.set()
        thread.join(5)
        if timer.ident is not None:
            timer.join()
    assert updates.read_state(tmp_path) == {'latest': 'v1.0.1'}


def test_a_state_held_open_too_long_is_not_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, 'REPLACE_TRIES', 3)
    monkeypatch.setattr(updates, 'REPLACE_WAIT_S', 0.001)
    updates.save_state(tmp_path, {'latest': 'v1.0.0'})
    with (tmp_path / 'state.json').open('rb'):
        with pytest.raises(PermissionError):
            updates.save_state(tmp_path, {'latest': 'v1.0.1'})
    assert updates.read_state(tmp_path) == {'latest': 'v1.0.0'}


def test_release_without_windows_asset_or_with_wrong_size_is_rejected():
    with pytest.raises(ValueError, match='no Windows extractor'):
        updates.release_asset(release(assets=[]))
    value = release()
    value['assets'][0]['size'] = '9'
    with pytest.raises(ValueError, match='Unexpected'):
        updates.release_asset(value)


def test_status_text_is_dated_and_reports_interrupted_checks():
    assert updates.status_text({}) is None
    checked = datetime(2026, 9, 30, 12).timestamp()
    assert updates.status_text({'status': updates.UP_TO_DATE, 'last_check': checked}) == \
        'Last checked 30 Sep 2026: yt-dlp is up to date'
    running = {'status': updates.CHECKING, 'checking_since': checked}
    assert updates.status_text(running, now=checked + 60) == updates.CHECKING
    assert 'did not finish' in updates.status_text(running, now=checked + 7200)
    assert updates.status_text({'status': 'Legacy', 'last_check': 'x'}) == 'Legacy'


@pytest.fixture
def russian_months():
    """LC_TIME set to Russian (Windows' locale name), whose month names are not English; put back afterwards."""
    import locale
    old = locale.setlocale(locale.LC_TIME)
    try:
        locale.setlocale(locale.LC_TIME, 'Russian_Russia.1251')     # a name Python's locale module reads back too
    except locale.Error:
        pytest.skip('no Russian locale on this PC')
    try:
        assert datetime(2026, 11, 8).strftime('%b') != 'Nov'          # strftime's %b follows it
        yield
    finally:
        locale.setlocale(locale.LC_TIME, old)


def test_dates_shown_have_english_month_names_under_any_locale(russian_months, monkeypatch):
    """The update rows, the yt-dlp page, the release check and the mpv update manifest's messages name the month
    in English, as the rest of the player's text, whatever the time locale (LC_TIME)."""
    from luxacris import local_ytdlp, mpv_updates, release_check
    assert [updates.shown_date(datetime(2026, month, 1)) for month in range(1, 13)] == [
        f'01 {name} 2026' for name in 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()]
    when = datetime(2026, 11, 8, 12).timestamp()
    assert updates.status_text({'status': updates.UP_TO_DATE, 'last_check': when}) == \
        'Last checked 08 Nov 2026: yt-dlp is up to date'
    assert local_ytdlp._date(when) == '08 Nov 2026'
    monkeypatch.setattr(release_check, 'off_reason', lambda **k: '')
    assert release_check.status_line({'last_check': when, 'error': '', 'latest': 'v0.11.0'}, '0.11.0', on=True) == \
        'Version 0.11.0 is up to date (checked 08 Nov 2026).'
    assert mpv_updates.shown(mpv_updates.moment('2026-11-20T14:05:00Z')) == '20 Nov 2026 14:05 UTC'


@pytest.mark.parametrize('body', [b'<html>busy</html>', b'\xff\xfe', b'[]', b'{}', b'{"tag_name": "2026.10.10"}',
                                  b'{"tag_name": "2026.10.10", "assets": [{"size": 1}]}'])
def test_an_unreadable_release_answer_says_so_in_words(monkeypatch, body):
    monkeypatch.setattr(updates, 'fetch', lambda url, limit: body)
    with pytest.raises(ValueError) as caught:
        updates.latest_release()
    assert updates.describe(caught.value) == "GitHub's answer could not be read"


def test_user_facing_failure_reasons():
    assert updates.describe(urllib.error.HTTPError(updates.API, 403, 'rate limit', {}, None)) == \
        'GitHub is limiting update checks right now'
    assert updates.describe(TimeoutError('timed out')) == 'the update server or extractor check timed out'
    assert updates.describe(urllib.error.URLError('[Errno 11001] getaddrinfo failed')) == \
        'GitHub could not be reached (offline?)'


def test_a_file_error_says_its_reason_never_its_path():
    """The status the user sees ('Update deferred: …', kept in state.json) and the reasons said where the user
    asked carry a file error's reason alone: its path holds the Windows user name."""
    path = r'C:\Users\Somebody\AppData\Local\LuxAcris\Updates\2026.10.10\yt-dlp.123.pending.exe'
    error = PermissionError(13, 'Access is denied', path)
    assert 'Somebody' in str(error)                                # Python's own text names the file
    assert updates.describe(error) == 'access is denied'
    assert updates.reason(error, 'yt-dlp') == 'the update folder could not be used (Access is denied)'
    assert updates.unfinished('yt-dlp', error) == 'yt-dlp: the check did not finish (Access is denied)'
    assert updates.describe(OSError(path)) == 'a file could not be read or written'   # no reason: no path either


def test_a_corrupt_or_unrequested_cache_entry_is_not_used(tmp_path):
    record = stage(tmp_path, '2026.09.29')
    assert updates.validated_path(tmp_path, record) is not None
    assert updates.validated_path(tmp_path, {**record, 'requested': 'yes'}) is None
    (tmp_path / '2026.09.29' / 'yt-dlp.exe').write_bytes(b'changed')
    assert updates.validated_path(tmp_path, record) is None


@pytest.mark.parametrize('case, reason', [
    ('other key', "The checksums are not signed by yt-dlp's release key: not signed by the pinned key"),
    ('altered sums', "The checksums are not signed by yt-dlp's release key: the signature does not match the data"),
    ('not listed', "yt-dlp's signed checksums do not list yt-dlp.exe"),
    ('other digest', "The release's checksum differs from yt-dlp's signed checksums"),
    ('no sums', 'The official release has no signed checksums'),
])
def test_an_update_the_signed_checksums_do_not_vouch_for_is_refused(tmp_path, monkeypatch, case, reason):
    """Off means off: nothing is staged or downloaded, the reason is saved, the copy in use stays."""
    payload, calls = b'extractor', []

    def fetch(url, limit):
        calls.append(url)
        if url != updates.API:
            return payload
        value = release(payload)
        if case == 'no sums':
            value['assets'] = value['assets'][:1]
        return json.dumps(value).encode()
    sums = checksums(payload)
    options = {}
    if case == 'other key':
        options['signature'] = signing_key('other').sign(sums)
    elif case == 'altered sums':
        options.update(signature=signing_key().sign(sums), sums=sums.replace(b'yt-dlp_linux', b'yt-dlp_evil'))
    elif case == 'not listed':
        options['sums'] = sums.replace(b'yt-dlp.exe', b'yt-dlp_x86.exe')
    elif case == 'other digest':
        options['sums'] = checksums(b'another build')
    monkeypatch.setattr(updates, 'fetch', signed(fetch, payload, **options))
    monkeypatch.setattr(updates.subprocess, 'run', lambda *a, **kw: pytest.fail('nothing to start'))
    result = updates.check_for_update(tmp_path, now=updates.WEEK * 2, force=True)
    state = updates.read_state(tmp_path)
    assert result['status'] == state['status'] == f'Update deferred: {reason[:1].lower()}{reason[1:]}'
    assert 'pending' not in state and not list(tmp_path.rglob('*.exe'))
    assert calls == [updates.API]          # the 17 MB download never started


def test_download_and_update_run_only_when_asked(tmp_path, monkeypatch, release_handles):
    payload = b'downloaded extractor'
    calls = []

    def fetch(url, limit):
        calls.append(url)
        return json.dumps(release(payload)).encode() if url == updates.API else payload
    monkeypatch.setattr(updates, 'fetch', signed(fetch, payload))
    monkeypatch.setattr(updates.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=0, stdout='2026.09.29\n'))
    now = updates.WEEK * 2
    updates.save_state(tmp_path, {'last_check': now - 60, 'next_check': now + updates.WEEK})
    assert updates.check_for_update(tmp_path, now=now) is None and not calls      # not asked, no copy
    result = updates.check_for_update(tmp_path, now=now, force=True)               # Download / Update
    assert result['pending'] == {'version': '2026.09.29', 'sha256': hashlib.sha256(payload).hexdigest(),
                                 'staged': now, 'requested': True}
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'enabled', lambda: False)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    try:
        assert Path(updates.activate()).read_bytes() == payload
        state = updates.read_state(tmp_path)
        assert state['active']['version'] == '2026.09.29' and state['status'] == 'yt-dlp 2026.09.29 is in use'
    finally:
        updates.selected_extractor.cache_clear()


def test_a_copy_another_process_downloads_reaches_a_running_player(tmp_path, monkeypatch, release_handles):
    """None is not kept for the process: Browser setup (another process) downloads a copy, and this
    player's next address finds it; a found copy stays this process's until activate()."""
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    updates.selected_extractor.cache_clear()
    try:
        assert updates.selected_extractor() is None
        old = stage(tmp_path, '2026.09.01', b'old')
        old.pop('requested')
        updates.save_state(tmp_path, {'active': old})
        assert updates.selected_extractor() is None
        record = stage(tmp_path, '2026.09.29', b'new')
        updates.save_state(tmp_path, {'active': record})
        found = updates.selected_extractor()
        assert found and Path(found).read_bytes() == b'new'
        updates.save_state(tmp_path, {'active': stage(tmp_path, '2026.10.06', b'newer')})
        assert updates.selected_extractor() == found            # an active session keeps its copy
        assert Path(updates.activate()).read_bytes() == b'newer'
    finally:
        updates.selected_extractor.cache_clear()


def test_an_update_the_viewer_asks_for_elsewhere_reaches_this_players_next_address(tmp_path, monkeypatch,
                                                                                     release_handles):
    """A copy found stays this process's, a weekly update waiting for the next start; the viewer's Update or
    Download in another process (Browser setup, the other player: activate, marked in the shared state) is this
    player's from its next address on, the copy it ran staying held."""
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    updates.selected_extractor.cache_clear()
    try:
        updates.save_state(tmp_path, {'active': stage(tmp_path, '2026.09.01', b'old')})
        here = updates.selected_extractor()
        ours = dict(updates._SELECTED)          # this player's selection
        state = updates.read_state(tmp_path)
        updates.save_state(tmp_path, {**state, 'pending': stage(tmp_path, '2026.09.15', b'weekly')})
        assert updates.selected_extractor() == here             # a weekly update: from the next start
        updates._SELECTED.clear()               # Browser setup's process: Update
        state = updates.read_state(tmp_path)
        updates.save_state(tmp_path, {**state, 'pending': stage(tmp_path, '2026.09.29', b'new')})
        assert Path(updates.activate()).read_bytes() == b'new'
        updates._SELECTED.clear()
        updates._SELECTED.update(ours)          # back in this player
        select = updates._select

        def busy(folder):
            raise updates.Busy('another player holds the update lock')
        monkeypatch.setattr(updates, '_select', busy)
        assert updates.selected_extractor() == here             # the folder busy: the copy in use stays
        monkeypatch.setattr(updates, '_select', select)
        new = updates.selected_extractor()
        assert Path(new).read_bytes() == b'new'
        assert Path(here) in [Path(stream.name) for stream in updates._IN_USE]   # what it ran stays held
        read = updates.read_state
        monkeypatch.setattr(updates, 'read_state', lambda folder: {})        # being replaced: not readable now
        assert updates.selected_extractor() == new
        monkeypatch.setattr(updates, 'read_state', read)
        ours = dict(updates._SELECTED)
        updates._SELECTED.clear()               # Browser setup again: another Update
        state = updates.read_state(tmp_path)
        updates.save_state(tmp_path, {**state, 'pending': stage(tmp_path, '2026.10.06', b'newer')})
        updates.activate()
        updates._SELECTED.clear()
        updates._SELECTED.update(ours)
        assert Path(updates.selected_extractor()).read_bytes() == b'newer'
    finally:
        updates.selected_extractor.cache_clear()


def test_a_state_another_program_holds_is_no_reading(tmp_path, monkeypatch, release_handles):
    """A state file that cannot be read now (another program holds it) is no reading, never an empty state: a player
    looking for the copy Browser setup downloaded meanwhile selects nothing, prunes nothing (the new copy stays on
    disk) and writes nothing, and its next look reads again and finds it; the viewer's Update or Download there
    raises (the page says the update folder could not be used) and writes nothing. No state file is nothing
    recorded."""
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    updates.selected_extractor.cache_clear()
    try:
        assert updates.read_recorded(tmp_path) == {}
        updates.save_state(tmp_path, {'status': 'Not checked yet'})
        assert updates.selected_extractor() is None             # this player: no copy yet
        ours = dict(updates._SELECTED)
        updates._SELECTED.clear()               # Browser setup's process: Download, then it closes
        updates.save_state(tmp_path, {'pending': stage(tmp_path, '2026.09.29', b'new')})
        new = Path(updates.activate())
        for stream in [s for s in updates._IN_USE if Path(s.name) == new]:
            updates._IN_USE.remove(stream)
            stream.close()
        updates._SELECTED.clear()
        updates._SELECTED.update(ours)          # back in this player
        before = (tmp_path / 'state.json').read_bytes()
        with held(tmp_path / 'state.json'):
            with pytest.raises(PermissionError):
                updates.read_recorded(tmp_path)
            assert updates.read_state(tmp_path) == {}           # what is only shown: nothing
            assert updates.selected_extractor() is None
            assert updates.selected_why().startswith('the update folder could not be used (')
            assert new.is_file()                                # nothing pruned
            with pytest.raises(OSError):
                updates.activate()
            assert updates.mark_chosen('yt-dlp') is None        # no mark written over it
            with pytest.raises(OSError):
                updates.remove(tmp_path)                        # Remove downloaded yt-dlp: nothing deleted
            assert new.is_file()
        assert (tmp_path / 'state.json').read_bytes() == before     # nothing written
        assert Path(updates.selected_extractor()) == new        # read again
    finally:
        updates.selected_extractor.cache_clear()


def test_the_weekly_check_asks_the_switch_before_each_request(tmp_path, monkeypatch, release_handles):
    """Use updates turned off while a weekly check runs, after any of its requests (the release, its checksums, their
    signature): it asks nothing more, and its status says why. The viewer's own Update asks whatever the switch
    says."""
    payload, on, calls, asked = b'verified extractor', [True], [], ['latest', 'SHA2-256SUMS', 'SHA2-256SUMS.sig',
                                                                     'yt-dlp.exe']
    serve = signed(lambda url, limit: json.dumps(release(payload)).encode() if url == updates.API else payload,
                   payload)

    def fetch(url, limit):
        calls.append(url.rsplit('/', 1)[-1])
        if len(calls) == off_after:
            on.append(False)                    # turned off as this answer comes
        return serve(url, limit)
    monkeypatch.setattr(updates, 'fetch', fetch)
    monkeypatch.setattr(updates, 'enabled', lambda: on[-1])
    monkeypatch.setattr(updates.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=0,
                                                                                     stdout='2026.09.29\n'))
    for off_after in (1, 2, 3):
        on[:], calls[:] = [True], []
        updates.save_state(tmp_path, {'active': stage(tmp_path, '2026.09.01', b'old'), 'last_check': 0})
        result = updates.check_for_update(tmp_path, now=updates.WEEK * 2)
        assert calls == asked[:off_after] and result['status'] == 'Update deferred: updates were turned off'
        assert 'pending' not in updates.read_state(tmp_path)
    calls.clear()
    off_after = 1
    updates.check_for_update(tmp_path, now=updates.WEEK * 3, force=True)       # the viewer's Update
    assert calls == asked
    assert updates.read_state(tmp_path)['pending']['version'] == '2026.09.29'


def failing_read(monkeypatch, at):
    """read_recorded failing at its ``at``-th read (another program holding the state for that moment), the file
    writable all along."""
    read, reads = updates.read_recorded, []

    def recorded(folder):
        reads.append(folder)
        if len(reads) == at:
            raise PermissionError(13, 'Access is denied', str(folder / 'state.json'))
        return read(folder)
    monkeypatch.setattr(updates, 'read_recorded', recorded)


def test_a_mark_that_cannot_read_the_state_writes_nothing(tmp_path, monkeypatch, release_handles):
    """The viewer's Update marked for the other players: a state that cannot be read at that moment gets no mark
    written over it (its records stay)."""
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path)
    updates.save_state(tmp_path, {'active': stage(tmp_path, '2026.09.29', b'new')})
    before = (tmp_path / 'state.json').read_bytes()
    failing_read(monkeypatch, 1)
    assert updates.mark_chosen('yt-dlp') is None
    assert (tmp_path / 'state.json').read_bytes() == before
    assert updates.mark_chosen('yt-dlp') == 1


@pytest.mark.parametrize('fails', ['as it starts', 'as it saves'])
def test_a_check_that_cannot_read_the_state_writes_nothing(tmp_path, monkeypatch, release_handles, fails):
    """A weekly check whose read of the state fails (another program holds it), as it claims the check or as it
    saves what it found, writes nothing and keeps the copy on disk: no reading is no state."""
    payload = b'verified extractor'
    monkeypatch.setattr(updates, 'fetch', signed(
        lambda url, limit: json.dumps(release(payload)).encode() if url == updates.API else payload, payload))
    monkeypatch.setattr(updates.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=0,
                                                                                     stdout='2026.09.29\n'))
    monkeypatch.setattr(updates, 'enabled', lambda: True)
    old = stage(tmp_path, '2026.09.01', b'old')
    updates.save_state(tmp_path, {'active': old, 'last_check': 0})
    read, reads = updates.read_recorded, []

    def recorded(folder):
        reads.append(folder)
        if len(reads) == (1 if fails == 'as it starts' else 2):
            raise PermissionError(13, 'Access is denied', str(folder / 'state.json'))
        return read(folder)
    monkeypatch.setattr(updates, 'read_recorded', recorded)
    before = (tmp_path / 'state.json').read_bytes() if fails == 'as it starts' else None
    with pytest.raises(OSError):
        updates.check_for_update(tmp_path, now=updates.WEEK * 2)
    assert (tmp_path / '2026.09.01' / 'yt-dlp.exe').is_file()
    state = updates.read_state(tmp_path)
    assert state.get('active') == old and 'pending' not in state
    if before is not None:
        assert (tmp_path / 'state.json').read_bytes() == before


def test_a_check_that_did_not_finish_is_one_line_without_a_path():
    denied = PermissionError(13, 'Access is denied', r'C:\Users\someone\AppData\Local\state.tmp')
    assert updates.unfinished('yt-dlp update', denied) == 'yt-dlp update: the check did not finish (Access is denied)'
    busy = updates.Busy('another player holds the update lock')
    busy.waited = True
    assert updates.unfinished('x', busy) == 'x: the check did not finish (another update was running)'
    # where the user asked: another player updating, or the folder's error by its reason alone
    assert updates.reason(busy, 'yt-dlp') == 'another update is running; try again in a moment'
    assert updates.reason(denied, 'Deno') == 'the update folder could not be used (Access is denied)'
    assert updates.reason(urllib.error.URLError('down'), 'Deno') == 'GitHub could not be reached (offline?)'
    assert updates.quiet(updates.Busy('held')) and not updates.quiet(busy) and not updates.quiet(denied)
    assert updates.unfinished('x', ValueError('The release has no checksum')) == \
        'x: the check did not finish (the release has no checksum)'
    assert updates.unfinished('x', urllib.error.URLError('down')) == \
        'x: the check did not finish (GitHub could not be reached (offline?))'
    assert updates.unfinished('x', OSError()) == 'x: the check did not finish (OSError)'
    lines = []
    updates.say(lines.append, 'a line')
    updates.say(None, 'nowhere')
    updates.say(lambda line: 1 / 0, 'a log that fails')        # never raises
    assert lines == ['a line']


def test_a_lock_another_player_holds_is_busy(tmp_path):
    held, release = threading.Event(), threading.Event()

    def other():
        with updates.locked(tmp_path):
            held.set()
            release.wait(5)
    thread = threading.Thread(target=other)
    thread.start()
    try:
        assert held.wait(5)
        with pytest.raises(updates.Busy) as raised:
            with updates.locked(tmp_path):
                pass
        assert isinstance(raised.value, OSError) and not raised.value.waited
        with pytest.raises(updates.Busy) as raised:
            with updates.locked(tmp_path, wait=0.1):
                pass
        assert raised.value.waited and 'Errno' not in str(raised.value)
    finally:
        release.set()
        thread.join(5)


def test_the_background_check_says_why_it_did_not_finish(tmp_path, monkeypatch):
    """A player's start: a check that ends on an error says so in the player's log, once;
    another player holding the lock (it is checking) says nothing; Deno's update says why it failed."""
    from luxacris import deno_runtime
    started, lines = [], []
    monkeypatch.setattr(updates, 'threading', SimpleNamespace(
        Thread=lambda target, **kw: SimpleNamespace(start=lambda: started.append(target))))
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'enabled', lambda: True)
    monkeypatch.setattr(updates, 'selected_extractor', lambda: 'yt-dlp.exe')
    monkeypatch.setattr(deno_runtime, 'update_due', lambda: True)
    offline = urllib.error.URLError('down')
    monkeypatch.setattr(deno_runtime, 'download', lambda update=False: {'status': 'Deno not downloaded: …', 'error': offline})
    lost = updates.Busy('another player holds the update lock')
    lost.waited = True          # the check's result waited for the lock to be saved
    for error in (PermissionError(13, 'Access is denied', 'state.json'), updates.Busy('held'), lost):
        def fail(folder, error=error):
            raise error
        monkeypatch.setattr(updates, 'check_for_update', fail)
        updates.start_optional_update(log=lines.append, delay=0)
        started.pop()()
    deno = 'Deno update: the check did not finish (GitHub could not be reached (offline?))'
    assert lines == ['yt-dlp update: the check did not finish (Access is denied)', deno,
                     deno,
                     'yt-dlp update: the check did not finish (another update was running)', deno]


def test_the_start_s_check_waits_until_the_player_has_started(monkeypatch):
    """A player's check (its network modules, maybe a download) begins START_DELAY seconds after
    its launch, on its own thread: nothing of it runs beside the start-up's work."""
    from luxacris import deno_runtime
    started, order = [], []
    monkeypatch.setattr(updates, 'threading', SimpleNamespace(
        Thread=lambda target, **kw: SimpleNamespace(start=lambda: started.append(target))))
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'enabled', lambda: True)
    monkeypatch.setattr(updates, 'selected_extractor', lambda: 'yt-dlp.exe')
    monkeypatch.setattr(deno_runtime, 'update_due', lambda: True)
    monkeypatch.setattr(updates, 'check_for_update', lambda folder: order.append('check'))
    monkeypatch.setattr(deno_runtime, 'download', lambda update=False: order.append('deno') or {})
    monkeypatch.setattr(updates.time, 'sleep', lambda s: order.append(s))
    updates.start_optional_update()
    assert order == [] and len(started) == 1
    started[0]()
    assert updates.START_DELAY >= 10 and order == [updates.START_DELAY, 'check', 'deno']


def test_the_starts_check_reads_the_switch_again_after_its_delay(monkeypatch):
    """Use updates turned off while a player's start waits (in either player or Browser setup): its check and its
    Deno update reach nothing."""
    from luxacris import deno_runtime
    started, order, on = [], [], [True]
    monkeypatch.setattr(updates, 'threading', SimpleNamespace(
        Thread=lambda target, **kw: SimpleNamespace(start=lambda: started.append(target))))
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'enabled', lambda: on[-1])
    monkeypatch.setattr(updates, 'selected_extractor', lambda: 'yt-dlp.exe')
    monkeypatch.setattr(deno_runtime, 'update_due', lambda: True)
    monkeypatch.setattr(updates, 'check_for_update', lambda folder: order.append('check'))
    monkeypatch.setattr(deno_runtime, 'download', lambda update=False: order.append('deno') or {})
    monkeypatch.setattr(updates.time, 'sleep', lambda s: on.append(False))      # Off within the delay
    updates.start_optional_update()
    started[0]()
    assert order == []


def test_use_updates_turned_off_during_the_yt_dlp_step_starts_no_deno_update(monkeypatch):
    """Off while the start's yt-dlp check runs: the Deno update after it never starts."""
    from luxacris import deno_runtime
    started, order, on = [], [], [True]
    monkeypatch.setattr(updates, 'threading', SimpleNamespace(
        Thread=lambda target, **kw: SimpleNamespace(start=lambda: started.append(target))))
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, 'enabled', lambda: on[-1])
    monkeypatch.setattr(updates, 'selected_extractor', lambda: 'yt-dlp.exe')
    monkeypatch.setattr(deno_runtime, 'update_due', lambda: True)
    monkeypatch.setattr(updates, 'check_for_update', lambda folder: order.append('check') or on.append(False))
    monkeypatch.setattr(deno_runtime, 'download', lambda update=False: order.append('deno') or {})
    monkeypatch.setattr(updates.time, 'sleep', lambda s: None)
    updates.start_optional_update()
    started[0]()
    assert order == ['check']


def on_a_thread(call):
    """call() on a thread of its own: (the thread, [its result or its error once it returns])."""
    out = []

    def body():
        try:
            out.append(call())
        except Exception as error:
            out.append(error)
    thread = threading.Thread(target=body, daemon=True)
    thread.start()
    return thread, out


def test_one_check_at_a_time_in_a_player(tmp_path, monkeypatch):
    """A player's start-up check and the user's Update or Download would write the same pending file (named by
    the process id): the user's, while another runs, says another update is running at once and changes
    nothing; the weekly check waits for the other to end; a check that ended, also on an error, lets the next
    one run."""
    monkeypatch.setattr(updates, '_TURN', threading.Lock())     # the test's own: a fault here holds no other test
    def offline(*args, **kwargs):
        raise urllib.error.URLError('down')
    monkeypatch.setattr(updates, 'fetch', offline)
    with updates.turn(updates._TURN, wait=False):
        user, said = on_a_thread(lambda: updates.check_for_update(tmp_path, force=True))
        user.join(2)
        assert not user.is_alive() and isinstance(said[0], updates.Busy)
        assert updates.reason(said[0], 'yt-dlp') == 'another update is running; try again in a moment'
        assert list(tmp_path.iterdir()) == []
        weekly, done = on_a_thread(lambda: updates.check_for_update(tmp_path))
        weekly.join(0.3)
        assert weekly.is_alive() and done == []
    weekly.join(5)
    assert done == [None]                   # no copy asked for: nothing to check
    assert updates.check_for_update(tmp_path, force=True)['status'].startswith('Update deferred')
    assert updates._TURN.acquire(blocking=False)
    updates._TURN.release()


def test_another_players_download_in_progress_is_not_pruned(tmp_path, monkeypatch):
    """Its partial file (the process id in its name) and its version's folder stay while that
    player runs; an abandoned one goes."""
    for name in ('2026.08.01', '2026.09.29'):
        (tmp_path / name).mkdir()
    (tmp_path / '2026.08.01' / 'yt-dlp.4244.pending.exe').write_bytes(b'downloading')
    (tmp_path / '2026.09.29' / 'yt-dlp.4244.pending.exe').write_bytes(b'downloading')
    (tmp_path / '2026.09.29' / 'yt-dlp.4248.pending.exe').write_bytes(b'abandoned')
    (tmp_path / '2026.09.29' / 'yt-dlp.4252.pending.exe').write_bytes(b'its id is a service now')
    monkeypatch.setattr(updates, 'running', lambda pid: pid in (4244, 4252))
    monkeypatch.setattr(updates, 'same_program', lambda pid: pid == 4244)
    updates.prune(tmp_path, {'active': {'version': '2026.09.29'}})
    assert (tmp_path / '2026.08.01' / 'yt-dlp.4244.pending.exe').exists()
    assert (tmp_path / '2026.09.29' / 'yt-dlp.4244.pending.exe').exists()
    assert not (tmp_path / '2026.09.29' / 'yt-dlp.4248.pending.exe').exists()
    assert not (tmp_path / '2026.09.29' / 'yt-dlp.4252.pending.exe').exists()

