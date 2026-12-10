# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Deno downloaded at the user's request: the pinned release, verified by the
SHA-256 of its archive and of deno.exe, a startup check, kept only with ``requested``, and its folder
on mpv's PATH only then. Offline: the download is a fake, nothing runs."""
import hashlib
import io
from pathlib import Path
import threading
from types import SimpleNamespace
import zipfile

import pytest

from luxacris import component_updates as updates
from luxacris import deno_runtime, ytdlp

EXE = b'MZ fake deno'


def archive(files=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as made:
        for name, data in (files or {'deno.exe': EXE}).items():
            made.writestr(name, data)
    return buffer.getvalue()


@pytest.fixture
def release(monkeypatch, tmp_path):
    """The pinned release is the test's archive; ``calls`` records the addresses fetched and runs."""
    data = archive()
    state = {'data': data, 'version': f'deno {deno_runtime.DENO_VERSION} (stable, release, x86_64-pc-windows-msvc)',
             'calls': [], 'runs': []}
    monkeypatch.setattr(deno_runtime, 'DENO_ZIP_SHA256', hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(deno_runtime, 'DENO_EXE_SHA256', hashlib.sha256(EXE).hexdigest())

    def fetch(url, limit, *args, **kwargs):
        state['calls'].append(url)
        assert updates.trusted_url(url)
        return state['data']
    monkeypatch.setattr(updates, 'fetch', fetch)

    def run(args, **kwargs):
        state['runs'].append(args)
        assert kwargs['creationflags'] == deno_runtime.subprocess.CREATE_NO_WINDOW
        return SimpleNamespace(returncode=0, stdout=state['version'] + '\nv8 14.0\ntypescript 5.9\n')
    monkeypatch.setattr(deno_runtime.subprocess, 'run', run)
    monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path / 'Updates')
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.delenv('LUXACRIS_DENO', raising=False)
    monkeypatch.setattr(ytdlp, 'on_path', lambda name='yt-dlp.exe', path=None: None)
    deno_runtime.selected_deno.cache_clear()
    yield state
    deno_runtime.selected_deno.cache_clear()
    while deno_runtime._IN_USE:
        deno_runtime._IN_USE.pop().close()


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


def test_one_deno_download_at_a_time_in_a_player(tmp_path, monkeypatch):
    """The user's Download Deno or Update Deno while the player's start-up update downloads (the same pending
    file, named by the process id) says another update is running at once and changes nothing; the start-up
    update waits for the user's to end."""
    monkeypatch.setattr(deno_runtime, '_TURN', threading.Lock())    # the test's own: a fault holds no other test
    with updates.turn(deno_runtime._TURN, wait=False):
        user, said = on_a_thread(lambda: deno_runtime.download(root=tmp_path))
        user.join(2)
        assert not user.is_alive()
        assert said[0]['status'] == 'Deno not downloaded: another update is running; try again in a moment'
        assert isinstance(said[0]['error'], updates.Busy) and list(tmp_path.iterdir()) == []
        start_up, done = on_a_thread(lambda: deno_runtime.download(root=tmp_path, update=True))
        start_up.join(0.3)
        assert start_up.is_alive() and done == []
    start_up.join(5)
    assert done == [{'status': deno_runtime.NOTHING_TO_UPDATE}]     # none recorded: nothing fetched
    assert deno_runtime._TURN.acquire(blocking=False)
    deno_runtime._TURN.release()


def test_the_pinned_release_is_deno_s_official_windows_archive():
    assert deno_runtime.DENO_URL == ('https://github.com/denoland/deno/releases/download/'
                                     f'v{deno_runtime.DENO_VERSION}/deno-x86_64-pc-windows-msvc.zip')
    assert updates.trusted_url(deno_runtime.DENO_URL)
    for digest in (deno_runtime.DENO_ZIP_SHA256, deno_runtime.DENO_EXE_SHA256):
        assert len(digest) == 64 and int(digest, 16) >= 0


def test_a_requested_download_is_verified_kept_and_put_on_mpvs_path(release, tmp_path, monkeypatch):
    root = tmp_path / 'Updates'
    monkeypatch.setattr(ytdlp, 'installed', lambda: True)
    assert ytdlp.deno().path == '' and ytdlp.deno().reason == ytdlp.DENO_NOT_FOUND and ytdlp.deno_folder() is None
    result = deno_runtime.download(now=1.8e9)
    assert release['calls'] == [deno_runtime.DENO_URL]
    assert result['deno'] == {'version': deno_runtime.DENO_VERSION, 'sha256': hashlib.sha256(EXE).hexdigest(),
                              'staged': 1.8e9, 'requested': True}
    path = root / 'deno' / deno_runtime.DENO_VERSION / 'deno.exe'
    assert path.read_bytes() == EXE and updates.read_state(root)['deno'] == result['deno']
    assert release['runs'][0][1:] == ['--version'] and release['runs'][0][0].endswith('.pending.exe')
    assert not list(path.parent.glob('*.pending.exe'))
    # A copy found before the download is not kept as "none": this process finds it now.
    found = ytdlp.deno()
    assert (found.path, found.origin, found.version) == (str(path), 'downloaded', deno_runtime.DENO_VERSION)
    assert ytdlp.deno_folder() == path.parent
    # Asked again: nothing is fetched.
    assert deno_runtime.download() == {'status': deno_runtime.UP_TO_DATE} and len(release['calls']) == 1


@pytest.mark.parametrize('case, reason', [
    ('archive', "Deno's download does not match the checksum this player pins"),
    ('exe', 'deno.exe does not match the checksum this player pins'),
    ('missing', 'There is no item named'),
    ('startup', 'did not pass its startup check'),
    ('version', 'did not pass its startup check'),
])
def test_a_download_that_does_not_verify_is_never_used(release, tmp_path, monkeypatch, case, reason):
    root = tmp_path / 'Updates'
    if case == 'archive':
        release['data'] = archive() + b'x'
    elif case == 'exe':
        release['data'] = archive({'deno.exe': b'other'})
        monkeypatch.setattr(deno_runtime, 'DENO_ZIP_SHA256', hashlib.sha256(release['data']).hexdigest())
    elif case == 'missing':
        release['data'] = archive({'README.md': b'x'})
        monkeypatch.setattr(deno_runtime, 'DENO_ZIP_SHA256', hashlib.sha256(release['data']).hexdigest())
    elif case == 'startup':
        monkeypatch.setattr(deno_runtime.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=1, stdout=''))
    else:
        release['version'] = 'deno 2.0.0'
    result = deno_runtime.download()
    assert 'deno' not in result and result['status'].startswith('Deno not downloaded: ') and reason in result['status']
    assert 'deno' not in updates.read_state(root)
    assert not [path for path in root.rglob('*.exe')]
    monkeypatch.setattr(ytdlp, 'installed', lambda: True)
    assert ytdlp.deno().path == '' and ytdlp.deno_folder() is None


def test_a_record_the_user_did_not_ask_for_or_a_changed_file_is_never_used(release, tmp_path, monkeypatch):
    root = tmp_path / 'Updates'
    deno_runtime.download()
    record = updates.read_state(root)['deno']
    path = root / 'deno' / record['version'] / 'deno.exe'
    assert deno_runtime.validated_path(root, record) == path
    assert deno_runtime.validated_path(root, {**record, 'requested': False}) is None
    assert deno_runtime.validated_path(root, {**record, 'version': '../../x'}) is None
    path.write_bytes(b'changed')
    assert deno_runtime.validated_path(root, record) is None
    deno_runtime.selected_deno.cache_clear()
    assert deno_runtime.selected_deno() is None


def test_nothing_is_downloaded_in_a_checkout(release, monkeypatch):
    monkeypatch.setattr(updates.sys, 'frozen', False, raising=False)
    deno_runtime.selected_deno.cache_clear()
    assert deno_runtime.selected_deno() is None and not deno_runtime.update_due()


def test_only_the_downloaded_copy_is_updated_to_the_pinned_one(release, tmp_path, monkeypatch):
    """Updates come with the player: a newer player pins a newer Deno, and a player's start
    (updates switch on) or Update Deno replaces the downloaded copy. Without one, nothing runs."""
    root = tmp_path / 'Updates'
    started = []
    monkeypatch.setattr(updates, 'threading', SimpleNamespace(
        Thread=lambda target, **kw: SimpleNamespace(start=lambda: started.append(target))))
    monkeypatch.setattr(updates, 'enabled', lambda: True)
    updates.selected_extractor.cache_clear()
    updates.start_optional_update(delay=0)
    assert started == [] and release['calls'] == []
    old = root / 'deno' / '2.9.6'
    old.mkdir(parents=True)
    (old / 'deno.exe').write_bytes(b'old deno')
    updates.save_state(root, {'deno': {'version': '2.9.6', 'sha256': hashlib.sha256(b'old deno').hexdigest(),
                                       'requested': True}})
    deno_runtime.selected_deno.cache_clear()
    assert deno_runtime.update_due()
    updates.start_optional_update(delay=0)
    assert len(started) == 1
    started[0]()
    assert release['calls'] == [deno_runtime.DENO_URL]
    assert updates.read_state(root)['deno']['version'] == deno_runtime.DENO_VERSION
    deno_runtime.selected_deno.cache_clear()
    deno_runtime._IN_USE.pop().close()          # the old copy this process held
    deno_runtime.prune(root, deno_runtime.DENO_VERSION)
    assert sorted(child.name for child in (root / 'deno').iterdir()) == [deno_runtime.DENO_VERSION]
    # The switch off: no update at the start.
    monkeypatch.setattr(updates, 'enabled', lambda: False)
    started.clear()
    updates.start_optional_update(delay=0)
    assert started == []
    updates.selected_extractor.cache_clear()


def test_a_deno_found_after_a_page_started_says_try_again(release, monkeypatch):
    log = ('[ytdl_hook] WARNING: [youtube] No supported JavaScript runtime could be found. Only deno is '
           'enabled by default')
    copy = ytdlp.Copy('auto', 'C:/u/yt-dlp.exe', 'downloaded', '2026.10.26')
    monkeypatch.setattr(ytdlp, 'installed', lambda: True)
    assert ytdlp.failure(log, copy, started_deno='')[0] == 'runtime'
    assert 'Download Deno' in ytdlp.failure(log, copy, started_deno='')[1]
    deno_runtime.download()
    kind, text = ytdlp.failure(log, copy, started_deno='', names=True)
    assert kind == 'runtime_later' and text.endswith('Deno is there now; try again.')
    assert ytdlp.failure(log, copy, started_deno='')[1].endswith('Deno is there now, and the player uses it from '
                                                                 'its next start.')
    # The browser player, by what its open recorded: its yt-dlp the one the player downloaded (a Deno named), or
    # another (mpv's next start).
    from luxacris.backend import playback_error
    assert playback_error(log, started_deno='', names=True).endswith('Deno is there now; play the video again.')
    now = ytdlp.deno().path
    assert 'download Deno in Browser setup' in playback_error(log, started_deno='', opened_deno=now, names=True)
    assert playback_error(log, started_deno='', names=False).endswith('Deno is there now; restart the player.')
    # mpv started with this Deno and still found none: never "try again" (it would repeat forever), and
    # without what mpv started with, nothing is promised either.
    assert ytdlp.failure(log, copy, started_deno=now, names=True)[0] == 'runtime'
    assert ytdlp.failure(log, copy, names=True)[0] == 'runtime'
    assert 'download Deno in Browser setup' in playback_error(log, started_deno=now)


def test_the_browser_player_says_how_to_get_a_runtime(monkeypatch):
    from luxacris.backend import playback_error
    monkeypatch.setattr(ytdlp, 'deno', lambda: ytdlp.Copy('deno', reason=ytdlp.DENO_NOT_FOUND))
    log = ('[ytdl_hook] WARNING: [youtube] No supported JavaScript runtime could be found.\n'
           '[ytdl_hook] ERROR: [youtube] abc: Requested format is not available')
    assert playback_error(log) == ('yt-dlp needs a JavaScript runtime for this video and found none: download '
                                   'Deno in Browser setup, or put your own deno.exe on PATH.')


def test_the_confirmation_says_what_it_fetches_and_how_it_is_checked():
    text = ytdlp.DENO_QUESTION.format(version=deno_runtime.DENO_VERSION)
    for part in ('keeps this copy up to date', 'update of the player names a newer Deno',
                 'separate open-source JavaScript runtime', 'yt-dlp needs for some sites', 'does not include it',
                 f'Deno {deno_runtime.DENO_VERSION}', "Deno's official release on GitHub", 'SHA-256',
                 'Download Deno now?'):
        assert part in text, part


def _deno_worker(monkeypatch):
    """A player's start with only Deno's update due; its worker and the log lines it wrote."""
    started, lines = [], []
    monkeypatch.setattr(updates, 'threading', SimpleNamespace(
        Thread=lambda target, **kw: SimpleNamespace(start=lambda: started.append(target))))
    monkeypatch.setattr(updates, 'enabled', lambda: True)
    monkeypatch.setattr(updates, 'selected_extractor', lambda: None)
    monkeypatch.setattr(deno_runtime, 'update_due', lambda: True)
    updates.start_optional_update(log=lines.append, delay=0)
    assert len(started) == 1
    return started[0], lines


def test_deno_s_update_says_nothing_while_another_player_holds_the_lock(release, monkeypatch):
    """A real lock held by another thread: that player is updating, and nothing is lost or said."""
    import threading
    root = updates.cache_root()
    held, release_lock = threading.Event(), threading.Event()

    def other():
        with updates.locked(root):
            held.set()
            release_lock.wait(5)
    thread = threading.Thread(target=other)
    thread.start()
    try:
        assert held.wait(5)
        result = deno_runtime.download()
        assert result['status'] == 'Deno not downloaded: another update is running; try again in a moment'
        assert isinstance(result['error'], updates.Busy) and release['calls'] == []
        work, lines = _deno_worker(monkeypatch)
        work()
        assert lines == []
    finally:
        release_lock.set()
        thread.join(5)


def test_deno_s_update_says_a_file_error_without_its_path(release, monkeypatch):
    def denied(folder):
        raise PermissionError(13, 'Access is denied', str(folder / 'state.json'))
    monkeypatch.setattr(updates, 'read_recorded', denied)
    result = deno_runtime.download()
    assert result['status'] == 'Deno not downloaded: the update folder could not be used (Access is denied)'
    work, lines = _deno_worker(monkeypatch)
    work()
    assert lines == ['Deno update: the check did not finish (Access is denied)']
    assert not [line for line in lines if 'state.json' in line or 'Errno' in line]


def test_deno_up_to_date_is_not_a_failure(release, monkeypatch):
    """Another player installed the pinned Deno first: up to date, nothing fetched, nothing said."""
    root = updates.cache_root()
    current = root / 'deno' / deno_runtime.DENO_VERSION / 'deno.exe'
    current.parent.mkdir(parents=True)
    current.write_bytes(EXE)
    updates.save_state(root, {'deno': {'version': deno_runtime.DENO_VERSION, 'sha256': hashlib.sha256(EXE).hexdigest(),
                                       'requested': True}})
    assert deno_runtime.validated_path(root, updates.read_state(root)['deno']) == current
    result = deno_runtime.download()
    assert result == {'status': deno_runtime.UP_TO_DATE} and release['calls'] == []
    work, lines = _deno_worker(monkeypatch)
    work()
    assert lines == []


def test_prune_leaves_another_players_pending_copy_and_removes_an_old_one(tmp_path):
    import os
    import time
    folder = tmp_path / 'deno' / deno_runtime.DENO_VERSION
    folder.mkdir(parents=True)
    fresh, old = folder / 'deno.111.pending.exe', folder / 'deno.222.pending.exe'
    fresh.write_bytes(b'downloading')
    old.write_bytes(b'left over')
    stale = time.time() - deno_runtime.PENDING_STALE_S - 60
    os.utime(old, (stale, stale))
    # Another version: its copy goes, but not the download of it another player is making; one with none goes whole.
    other = tmp_path / 'deno' / '2.9.6'
    other.mkdir()
    (other / 'deno.exe').write_bytes(b'an older copy')
    making = other / 'deno.333.pending.exe'
    making.write_bytes(b'another player downloading 2.9.6')
    gone = tmp_path / 'deno' / '2.9.5'
    gone.mkdir()
    (gone / 'deno.exe').write_bytes(b'old')
    starting = tmp_path / 'deno' / '2.9.4'              # just made by another player's download, not written yet
    starting.mkdir()
    failed = tmp_path / 'deno' / '2.9.3'                # left empty by a download long ago
    failed.mkdir()
    os.utime(failed, (stale, stale))
    abandoned = tmp_path / 'deno' / '2.9.2'             # only a download abandoned long ago: emptied, then goes
    abandoned.mkdir()
    (abandoned / 'deno.555.pending.exe').write_bytes(b'abandoned')
    os.utime(abandoned / 'deno.555.pending.exe', (stale, stale))
    os.utime(abandoned, (stale, stale))
    deno_runtime.prune(tmp_path, deno_runtime.DENO_VERSION)
    assert fresh.exists() and not old.exists()
    assert making.exists() and not (other / 'deno.exe').exists() and not gone.exists()
    assert starting.is_dir() and not failed.exists() and not abandoned.exists()


def recorded(root, tag='2.9.6', data=b'old deno'):
    """A downloaded Deno the user asked for, with its record (an earlier player's pinned version by default)."""
    (root / 'deno' / tag).mkdir(parents=True, exist_ok=True)
    (root / 'deno' / tag / 'deno.exe').write_bytes(data)
    record = {'version': tag, 'sha256': hashlib.sha256(data).hexdigest(), 'requested': True}
    updates.save_state(root, {**updates.read_state(root), 'deno': record})
    return root / 'deno' / tag / 'deno.exe'


def test_a_deno_the_viewer_updates_elsewhere_reaches_this_players_next_page(release, tmp_path, monkeypatch):
    """The Deno found stays this process's, a player's start update (unasked) waiting for the next start; the
    viewer's Download or Update Deno in another process (activate: marked in the shared state) is this player's
    from its next page on."""
    root = tmp_path / 'Updates'
    here = recorded(root, '2.9.6', b'old deno')
    assert deno_runtime.selected_deno() == str(here)
    ours = dict(deno_runtime._SELECTED)         # this player's selection
    recorded(root, '2.9.7', b'started')         # another player's start updated it: not for this session
    assert deno_runtime.selected_deno() == str(here)
    deno_runtime._SELECTED.clear()              # Browser setup's process: Update Deno
    newer = recorded(root, '2.9.8', b'new deno')
    assert deno_runtime.activate() == str(newer)
    deno_runtime._SELECTED.clear()
    deno_runtime._SELECTED.update(ours)         # back in this player
    assert deno_runtime.selected_deno() == str(newer)
    monkeypatch.setattr(updates, 'read_state', lambda folder: {})     # the state being replaced: not readable now
    assert deno_runtime.selected_deno() == str(newer)


def test_a_state_another_program_holds_is_no_reading_for_deno(release, tmp_path):
    """Deno's state file held by another program: a player looking for the Deno Browser setup downloaded meanwhile
    selects nothing, tidies nothing away (the new copy stays on disk) and writes nothing, and its next look reads
    again and finds it; Download or Update Deno there says the update folder could not be used."""
    from test_component_updates import held
    root = tmp_path / 'Updates'
    root.mkdir()
    updates.save_state(root, {'status': 'Not checked yet'})
    assert deno_runtime.selected_deno() is None             # this player: no Deno yet
    ours = dict(deno_runtime._SELECTED)
    deno_runtime._SELECTED.clear()              # Browser setup's process: Download Deno, then it closes
    new = recorded(root, '2.9.8', b'new deno')
    assert deno_runtime.activate() == str(new)
    for stream in [s for s in deno_runtime._IN_USE if Path(s.name) == new]:
        deno_runtime._IN_USE.remove(stream)
        stream.close()
    deno_runtime._SELECTED.clear()
    deno_runtime._SELECTED.update(ours)         # back in this player
    before = (root / 'state.json').read_bytes()
    with held(root / 'state.json'):
        assert deno_runtime.selected_deno() is None
        assert new.is_file()                                 # nothing tidied away
        with pytest.raises(OSError):
            deno_runtime.activate()
        assert deno_runtime.download()['status'].startswith(
            'Deno not downloaded: the update folder could not be used (')
        with pytest.raises(OSError):
            deno_runtime.remove(root)                        # Remove downloaded Deno: nothing deleted
        assert new.is_file()
    assert (root / 'state.json').read_bytes() == before
    assert deno_runtime.selected_deno() == str(new)          # read again


@pytest.mark.parametrize('case', ['a look again', 'Remove downloaded Deno', 'copies left behind'])
def test_a_deno_state_read_that_fails_for_a_moment_changes_nothing(release, tmp_path, monkeypatch, case):
    """A read of the state that fails for a moment (another program holding it, the file writable): a look the other
    player's Update Deno called for keeps the Deno this player holds; Remove downloaded Deno deletes nothing and
    writes nothing; a look that finds no Deno recorded leaves the copies on disk where its confirming read fails."""
    from test_component_updates import failing_read
    root = tmp_path / 'Updates'
    if case == 'copies left behind':
        recorded(root, '2.9.6', b'old deno')
        state = updates.read_state(root)
        state.pop('deno')
        updates.save_state(root, state)         # removed by the other player, its copy left
        failing_read(monkeypatch, 2)            # the record's read, then the check before the copies go
        assert deno_runtime.selected_deno() is None
        assert (root / 'deno' / '2.9.6' / 'deno.exe').is_file()
        return
    here = recorded(root, '2.9.6', b'old deno')
    assert deno_runtime.selected_deno() == str(here)
    if case == 'a look again':
        ours = dict(deno_runtime._SELECTED)
        deno_runtime._SELECTED.clear()          # Browser setup's process: Update Deno
        recorded(root, '2.9.8', b'new deno')
        deno_runtime.activate()
        deno_runtime._SELECTED.clear()
        deno_runtime._SELECTED.update(ours)
        failing_read(monkeypatch, 2)            # the mark's read, then the record's
        assert deno_runtime.selected_deno() == str(here)
        return
    before = (root / 'state.json').read_bytes()
    failing_read(monkeypatch, 1)
    with pytest.raises(OSError):
        deno_runtime.remove(root)
    assert here.is_file() and (root / 'state.json').read_bytes() == before
    assert deno_runtime.selected_deno() == str(here)


def test_remove_deletes_the_downloaded_deno_with_its_record_and_leaves_yt_dlp(release, tmp_path, monkeypatch):
    """Remove downloaded Deno: this player lets go of its copy, the copy, its record and older versions go;
    yt-dlp's copy and record, and a download another player is making, stay. Pages then find no Deno."""
    root = tmp_path / 'Updates'
    monkeypatch.setattr(ytdlp, 'installed', lambda: True)
    deno_runtime.download()
    path = root / 'deno' / deno_runtime.DENO_VERSION / 'deno.exe'
    older = root / 'deno' / '2.9.6' / 'deno.exe'
    older.parent.mkdir()
    older.write_bytes(b"an earlier player's")
    making = path.with_name('deno.4242.pending.exe')
    making.write_bytes(b'another player downloading')
    (root / '2026.08.19').mkdir()
    (root / '2026.08.19' / 'yt-dlp.exe').write_bytes(b'yt-dlp')
    active = {'version': '2026.08.19', 'sha256': hashlib.sha256(b'yt-dlp').hexdigest(), 'requested': True}
    updates.save_state(root, {**updates.read_state(root), 'active': active})
    assert ytdlp.deno().path == str(path) and len(deno_runtime._IN_USE) == 1      # this player holds it
    assert ytdlp.deno(downloaded=False).path == ''                  # what the question names: none left
    assert deno_runtime.remove(root) == ''
    assert updates.read_state(root) == {'active': active} and not deno_runtime._IN_USE
    assert not path.exists() and not older.parent.exists()
    assert making.read_bytes() == b'another player downloading'
    assert (root / '2026.08.19' / 'yt-dlp.exe').read_bytes() == b'yt-dlp'
    assert ytdlp.deno().path == '' and ytdlp.deno_folder() is None
    making.unlink()
    deno_runtime.download()                                         # downloaded again, then removed again
    assert deno_runtime.remove(root) == '' and sorted(p.name for p in root.iterdir()) == [
        '2026.08.19', 'deno', 'state.json', 'update.lock'] and not list((root / 'deno').iterdir())
    assert deno_runtime.remove(tmp_path / 'never') == '' and not (tmp_path / 'never').exists()
    # A record that names no version is dropped, and nothing outside the folder is deleted.
    outside = tmp_path / 'outside' / 'deno.exe'
    outside.parent.mkdir()
    outside.write_bytes(b'not ours')
    (tmp_path / 'odd').mkdir()
    updates.save_state(tmp_path / 'odd', {'deno': {'version': '../../outside'}})
    assert deno_runtime.remove(tmp_path / 'odd') == '' and updates.read_state(tmp_path / 'odd') == {}
    assert outside.read_bytes() == b'not ours'
    updates.save_state(tmp_path / 'odd', {'deno': {'version': deno_runtime.DENO_VERSION + '/../../../outside'}})
    assert deno_runtime.remove(tmp_path / 'odd') == '' and updates.read_state(tmp_path / 'odd') == {}
    assert outside.read_bytes() == b'not ours'
    # A record whose copy is already gone is dropped too.
    recorded(tmp_path / 'gone').unlink()
    assert deno_runtime.remove(tmp_path / 'gone') == '' and updates.read_state(tmp_path / 'gone') == {}


def test_remove_keeps_a_deno_another_player_runs_and_holds_it_again(release, tmp_path, monkeypatch):
    """Windows refuses to delete a Deno another player (or a page opening there) runs: nothing changes, this
    player holds its copy again and keeps it, and the reason is returned; once that is closed, Remove removes it."""
    root = tmp_path / 'Updates'
    monkeypatch.setattr(ytdlp, 'installed', lambda: True)
    deno_runtime.download()
    state = updates.read_state(root)
    path = Path(ytdlp.deno().path)
    other = path.open('rb')                                         # another player's
    try:
        assert deno_runtime.remove(root) == updates.IN_USE_ELSEWHERE
    finally:
        other.close()
    assert updates.read_state(root) == state and len(deno_runtime._IN_USE) == 1
    assert ytdlp.deno().path == str(path) and len(deno_runtime._IN_USE) == 1      # kept as checked: held once
    with pytest.raises(PermissionError):
        path.unlink()
    assert deno_runtime.remove(root) == '' and not path.exists() and ytdlp.deno().path == ''


def test_remove_lets_go_of_every_copy_this_player_holds(release, tmp_path, monkeypatch):
    """After an update in this session the player holds the old copy and the new one: Remove lets go of both, and
    both go. With the state file gone after the player chose its copy, Remove still lets go of it and deletes it."""
    root = tmp_path / 'Updates'
    monkeypatch.setattr(ytdlp, 'installed', lambda: True)
    old = recorded(root)
    assert ytdlp.deno().path == str(old)
    deno_runtime.download()
    deno_runtime.activate()
    new = root / 'deno' / deno_runtime.DENO_VERSION / 'deno.exe'
    assert ytdlp.deno().path == str(new) and len(deno_runtime._IN_USE) == 2 and old.exists()
    assert deno_runtime.remove(root) == ''
    assert not deno_runtime._IN_USE and not old.parent.exists() and not new.parent.exists()
    deno_runtime.download()
    assert ytdlp.deno().path == str(new) and len(deno_runtime._IN_USE) == 1
    (root / 'state.json').unlink()
    assert deno_runtime.remove(root) == ''
    assert not deno_runtime._IN_USE and not new.exists() and ytdlp.deno().path == ''


def test_a_removed_copy_another_player_ran_goes_once_nothing_runs_it(release, tmp_path, monkeypatch):
    """A copy another player still ran when its record went stays; with no Deno recorded, the next look (the state
    file changed) removes it once nothing runs it, and leaves a download another player is making. Not while
    another player holds the update lock, and never beside a recorded copy."""
    root = tmp_path / 'Updates'
    monkeypatch.setattr(ytdlp, 'installed', lambda: True)
    left = root / 'deno' / '2.9.6' / 'deno.exe'
    left.parent.mkdir(parents=True)
    left.write_bytes(b'removed; another player ran it')
    making = root / 'deno' / deno_runtime.DENO_VERSION / 'deno.4242.pending.exe'
    making.parent.mkdir()
    making.write_bytes(b'another player downloading')
    updates.save_state(root, {})
    other = left.open('rb')                                         # that player
    try:
        assert ytdlp.deno().path == '' and left.exists()
    finally:
        other.close()
    with updates.locked(root):                                      # another player's
        updates.save_state(root, {'status': 'checking'})
        assert ytdlp.deno().path == '' and left.exists()
    updates.save_state(root, {})
    assert ytdlp.deno().path == '' and not left.parent.exists() and making.exists()
    making.unlink()
    path = Path(recorded(root, deno_runtime.DENO_VERSION, EXE))     # recorded: the others stay
    left.parent.mkdir()
    left.write_bytes(b'an older copy')
    assert ytdlp.deno().path == str(path) and left.exists()
    deno_runtime._tidy(root)            # a Deno another player recorded after this one looked: the others stay
    assert left.exists() and path.exists()


def test_a_busy_remove_changes_nothing_and_this_player_keeps_its_deno(release, tmp_path, monkeypatch):
    root = tmp_path / 'Updates'
    monkeypatch.setattr(ytdlp, 'installed', lambda: True)
    deno_runtime.download()
    state, path = updates.read_state(root), ytdlp.deno().path
    with updates.locked(root):                                      # another player's
        with pytest.raises(updates.Busy):
            deno_runtime.remove(root)
    assert updates.read_state(root) == state and ytdlp.deno().path == path and len(deno_runtime._IN_USE) == 1


def test_remove_says_a_file_error_and_lets_go_of_a_deno_it_deleted(release, tmp_path, monkeypatch):
    """A delete refused for another reason gives that file error, nothing changed. A removal that deleted the copy
    but could not save its record raises, and this player no longer gives the deleted file; Remove again drops the
    record of a copy already gone."""
    root = tmp_path / 'Updates'
    monkeypatch.setattr(ytdlp, 'installed', lambda: True)
    deno_runtime.download()
    state, path = updates.read_state(root), Path(ytdlp.deno().path)
    deleting, saving = Path.unlink, updates.save_state

    def unlink(self, *args, **kwargs):
        raise OSError(21, 'The device is not ready', str(self))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, 'unlink', unlink)
        assert deno_runtime.remove(root) == 'The device is not ready'
    assert updates.read_state(root) == state and path.is_file() and ytdlp.deno().path == str(path)

    def save_state(folder, state):
        raise PermissionError(13, 'Access is denied', str(folder / 'state.json'))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(updates, 'save_state', save_state)
        with pytest.raises(PermissionError):
            deno_runtime.remove(root)
    assert not path.exists() and ytdlp.deno().path == ''
    assert deleting is Path.unlink and saving is updates.save_state
    assert deno_runtime.remove(root) == '' and updates.read_state(root) == {}


def test_the_browser_players_update_never_brings_back_a_removed_deno(release, tmp_path, monkeypatch):
    """The update at a player's start replaces only a copy still recorded: one removed before it runs is
    not fetched, one removed while it downloads is not kept; with the copy there it installs the pinned one."""
    root = tmp_path / 'Updates'
    work, lines = _deno_worker(monkeypatch)                         # due when the player started, removed since
    work()
    assert release['calls'] == [] and lines == [] and not (root / 'state.json').exists()
    assert deno_runtime.download(update=True) == {'status': deno_runtime.NOTHING_TO_UPDATE}
    recorded(root)
    fetch = updates.fetch

    def removed_meanwhile(url, limit):
        assert deno_runtime.remove(root) == ''                      # Remove downloaded Deno in another player
        return fetch(url, limit)
    monkeypatch.setattr(updates, 'fetch', removed_meanwhile)
    assert deno_runtime.download(update=True) == {'status': deno_runtime.NOTHING_TO_UPDATE}
    assert release['calls'] == [deno_runtime.DENO_URL] and updates.read_state(root) == {}
    assert not list(root.rglob('*.exe'))
    monkeypatch.setattr(updates, 'fetch', fetch)
    recorded(root)
    assert deno_runtime.download(update=True)['deno']['version'] == deno_runtime.DENO_VERSION
