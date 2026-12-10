# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The copy of yt-dlp the player downloads when the user asks for it, and its updates.

The player ships no yt-dlp. It downloads one only when the user asks
(Download yt-dlp in the local player, or in Browser setup, after a confirmation): the latest stable
release of yt-dlp, a separate open-source project, from its official GitHub release, into the
user's %LOCALAPPDATA%\\LuxAcris\\Updates. Its records carry ``requested``; a record without it is
never used. Updates of that copy, and only of it,
are checked weekly by each player while it runs and the user's updates switch is on (``enabled``), and
when the user presses Update; activated at the next launch (the local player's Update and Download
at once, ``activate``). Nothing is downloaded while there is no copy the user asked for.

A download is used only when yt-dlp's published SHA2-256SUMS, signed with its release key (pinned
here: PUBLIC_KEY, its fingerprint KEY_FINGERPRINT), lists the same SHA-256 for yt-dlp.exe as the
release does, and the downloaded bytes have it (design 11.30). The only other component that
updates itself is mpv, from builds Lux Acris signs (luxacris.mpv_updates, which reuses this module's
lock and download).
"""
from contextlib import contextmanager, suppress
from datetime import date, datetime
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
from urllib.parse import urlsplit

from . import app_ids, atomic_file
from .child_jobs import running, same_program

WEEK = 7 * 24 * 3600
# Offline, failed or interrupted checks retry after a day, not at every launch.
RETRY = 24 * 3600
LIMIT = 100 * 1024 * 1024
DEADLINE = 10 * 60
# A player's check starts this long after its launch: the player starts first (a check loads
# urllib, http.client, email and ssl, and may download, on its own thread but beside the start-up's work).
START_DELAY = 30
API = 'https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest'
TRUSTED_HOSTS = ('api.github.com', 'github.com')
# GitHub serves release assets through redirects to its own asset CDN.
TRUSTED_SUFFIX = '.githubusercontent.com'
VERSION = r'\d{4}\.\d{1,2}\.\d{1,2}'
CHECKING = 'Checking official yt-dlp releases'
UP_TO_DATE = 'yt-dlp is up to date'
RELEASES = 'https://github.com/yt-dlp/yt-dlp/releases/download'
# The checksums yt-dlp publishes with each release, and their detached OpenPGP signature.
SUMS, SUMS_SIGNATURE = 'SHA2-256SUMS', 'SHA2-256SUMS.sig'
SUMS_LIMIT, SIGNATURE_LIMIT = 256 * 1024, 64 * 1024
# yt-dlp's release signing key, as published in its repository (the README's "public key that can
# be used to verify the GPG signatures"): https://github.com/yt-dlp/yt-dlp/blob/master/public.key,
# fetched from https://raw.githubusercontent.com/yt-dlp/yt-dlp/master/public.key.
# RSA 4096, created 2023-02-26, user id "Simon Sawicki (yt-dlp signing key) <contact@grub4k.xyz>";
# GnuPG's --show-keys and luxacris.openpgp agree on the fingerprint, and the key's own
# self-signature verifies (tests/test_ytdlp_signature.py). A new key from yt-dlp is pinned by
# replacing both, after checking it the same way.
KEY_FINGERPRINT = 'AC0CBBE6848D6A873464AF4E57CF65933B5A7581'
PUBLIC_KEY = """\
-----BEGIN PGP PUBLIC KEY BLOCK-----

mQINBGP78C4BEAD0rF9zjGPAt0thlt5C1ebzccAVX7Nb1v+eqQjk+WEZdTETVCg3
WAM5ngArlHdm/fZqzUgO+pAYrB60GKeg7ffUDf+S0XFKEZdeRLYeAaqqKhSibVal
DjvOBOztu3W607HLETQAqA7wTPuIt2WqmpL60NIcyr27LxqmgdN3mNvZ2iLO+bP0
nKR/C+PgE9H4ytywDa12zMx6PmZCnVOOOu6XZEFmdUxxdQ9fFDqd9LcBKY2LDOcS
Yo1saY0YWiZWHtzVoZu1kOzjnS5Fjq/yBHJLImDH7pNxHm7s/PnaurpmQFtDFruk
t+2lhDnpKUmGr/I/3IHqH/X+9nPoS4uiqQ5HpblB8BK+4WfpaiEg75LnvuOPfZIP
KYyXa/0A7QojMwgOrD88ozT+VCkKkkJ+ijXZ7gHNjmcBaUdKK7fDIEOYI63Lyc6Q
WkGQTigFffSUXWHDCO9aXNhP3ejqFWgGMtCUsrbkcJkWuWY7q5ARy/05HbSM3K4D
U9eqtnxmiV1WQ8nXuI9JgJQRvh5PTkny5LtxqzcmqvWO9TjHBbrs14BPEO9fcXxK
L/CFBbzXDSvvAgArdqqlMoncQ/yicTlfL6qzJ8EKFiqW14QMTdAn6SuuZTodXCTi
InwoT7WjjuFPKKdvfH1GP4bnqdzTnzLxCSDIEtfyfPsIX+9GI7Jkk/zZjQARAQAB
tDdTaW1vbiBTYXdpY2tpICh5dC1kbHAgc2lnbmluZyBrZXkpIDxjb250YWN0QGdy
dWI0ay54eXo+iQJOBBMBCgA4FiEErAy75oSNaoc0ZK9OV89lkztadYEFAmP78C4C
GwMFCwkIBwIGFQoJCAsCBBYCAwECHgECF4AACgkQV89lkztadYEVqQ//cW7TxhXg
7Xbh2EZQzXml0egn6j8QaV9KzGragMiShrlvTO2zXfLXqyizrFP4AspgjSn/4NrI
8mluom+Yi+qr7DXT4BjQqIM9y3AjwZPdywe912Lxcw52NNoPZCm24I9T7ySc8lmR
FQvZC0w4H/VTNj/2lgJ1dwMflpwvNRiWa5YzcFGlCUeDIPskLx9++AJE+xwU3LYm
jQQsPBqpHHiTBEJzMLl+rfd9Fg4N+QNzpFkTDW3EPerLuvJniSBBwZthqxeAtw4M
UiAXh6JvCc2hJkKCoygRfM281MeolvmsGNyQm+axlB0vyldiPP6BnaRgZlx+l6MU
cPqgHblb7RW5j9lfr6OYL7SceBIHNv0CFrt1OnkGo/tVMwcs8LH3Ae4a7UJlIceL
V54aRxSsZU7w4iX+PB79BWkEsQzwKrUuJVOeL4UDwWajp75OFaUqbS/slDDVXvK5
OIeuth3mA/adjdvgjPxhRQjA3l69rRWIJDrqBSHldmRsnX6cvXTDy8wSXZgy51lP
m4IVLHnCy9m4SaGGoAsfTZS0cC9FgjUIyTyrq9M67wOMpUxnuB0aRZgJE1DsI23E
qdvcSNVlO+39xM/KPWUEh6b83wMn88QeW+DCVGWACQq5N3YdPnAJa50617fGbY6I
gXIoRHXkDqe23PZ/jURYCv0sjVtjPoVC+bg=
=bJkn
-----END PGP PUBLIC KEY BLOCK-----
"""
# Open handles of the extractor this process selected: Windows then refuses to
# delete or replace it while the session may still launch it.
_IN_USE = []


def cache_root():
    return app_ids.local_data() / 'Updates'


def enabled():
    from .settings_check import open_store
    return open_store(app_ids.MAINTENANCE_SCOPE).value('updateExtractor', True, type=bool)


def set_enabled(value, check=None):
    """True when the change was saved; `check`, a player's, says one that was not (settings_check.wrote)."""
    from . import settings_check
    settings = settings_check.open_store(app_ids.MAINTENANCE_SCOPE)
    settings.setValue('updateExtractor', bool(value))
    settings.sync()
    return settings_check.wrote(settings, check)


def version(value):
    if not re.fullmatch(VERSION, str(value)):
        raise ValueError('Not a stable yt-dlp date version')
    parts = tuple(map(int, value.split('.')))
    date(*parts)
    return parts


def read_recorded(folder):
    """The update state as recorded: {} where nothing is (no state file, or one that holds no state). Raises OSError
    when the file is there but cannot be read now (another program holds it, a file error): no reading, which what
    selects, prunes or writes never takes for an empty state (the copy held stays, nothing is pruned or written over
    it, and the next look reads again)."""
    try:
        state = json.loads((folder / 'state.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except ValueError:          # not a state (cut short, not UTF-8): nothing recorded
        return {}
    return state if isinstance(state, dict) else {}


def read_state(folder):
    """The update state for what is only shown (a status line) and for the components that keep their own state
    file here (mpv's updates, new versions): {} also where the file cannot be read now (read_recorded)."""
    try:
        return read_recorded(folder)
    except OSError:
        return {}


MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


def shown_date(moment):
    """A date for the user, '08 Nov 2026': English month names whatever the C library's time locale (LC_TIME,
    which strftime's %b follows; the player never sets it, a library might)."""
    return f'{moment.day:02d} {MONTHS[moment.month - 1]} {moment.year}'


def status_text(state, now=None, checking=CHECKING):
    """User-facing summary of the last check, or None before the first check. `checking`: the
    status a check in progress saves (the mpv updater's own)."""
    status = state.get('status')
    if not status:
        return None
    now = time.time() if now is None else now
    try:
        started = float(state.get('checking_since', 0))
    except (TypeError, ValueError):
        started = 0
    if status == checking and not 0 <= now - started < 3600:
        return 'The last update check did not finish. The player retries after a day.'
    try:
        checked = shown_date(datetime.fromtimestamp(float(state['last_check'])))
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return str(status)
    return f'Last checked {checked}: {status}'


REPLACE_TRIES = 40     # state.json's replace is retried this many times, REPLACE_WAIT_S apart
REPLACE_WAIT_S = 0.025


def save_state(folder, state):
    """Write the state whole (a temporary file, then a replace). read_state takes no lock, and on
    Windows a file another thread or player is reading cannot be replaced (PermissionError, access
    denied) until the read is done: the replace is tried again for up to a second, so a check's
    result is not lost to a page that read the state at that moment."""
    atomic_file.write_text(folder / 'state.json', json.dumps(state, indent=2), tries=REPLACE_TRIES,
                           wait_s=REPLACE_WAIT_S)


class Busy(OSError):
    """locked() did not get the update folder's lock: another update holds it (another player's, or this
    player's own), or turn() found another of this player's updates running. `waited`: the lock was
    waited for (wait > 0), where a check already made has its result to save, and it is lost; without
    waiting (a check's first lock) the other is the one checking, and nothing is lost."""
    waited = False


_TURN = threading.Lock()        # yt-dlp's update in this process (check_for_update)


@contextmanager
def turn(lock, wait):
    """This process's turn (`lock`) to update one component (yt-dlp, Deno): a player's start-up update and
    one the user asks for on its page would write the same pending file, named by the process id. With
    `wait` (the start-up update) it waits for the other to end; without (the user's), Busy while one runs."""
    if not lock.acquire(blocking=wait):
        raise Busy('another update of this player runs')
    try:
        yield
    finally:
        lock.release()


@contextmanager
def locked(folder, wait=0):
    import msvcrt
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / 'update.lock').open('a+b') as stream:
        if stream.tell() == 0:
            stream.write(b'0')
            stream.flush()
        stream.seek(0)
        deadline = time.monotonic() + wait
        while True:
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError as error:
                if time.monotonic() >= deadline:
                    busy = Busy('another player holds the update lock')
                    busy.waited = wait > 0
                    raise busy from error
                time.sleep(.05)
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def validated_path(folder, record, hold=False):
    """The verified copy of ``record``, or None for a stale, corrupt or redirected cache entry, and
    for one the user did not ask for (no ``requested``).

    With hold, the verified file stays open for this process, so the checked
    bytes cannot be pruned or swapped for the rest of the session.
    """
    try:
        if record.get('requested') is not True:
            return None
        tag = record['version']
        version(tag)
        expected = record['sha256']
        if not re.fullmatch('[0-9a-f]{64}', expected):
            return None
        path = folder / tag / 'yt-dlp.exe'
        if not path.resolve().is_relative_to(folder.resolve()):
            return None
        stream = path.open('rb')
        try:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                return None
            if hold:
                _IN_USE.append(stream)
                stream = None
        finally:
            if stream is not None:
                stream.close()
        return path
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        return None


_SELECTED = {}


def _state_stamp(folder):
    try:
        stat = (folder / 'state.json').stat()
        return stat.st_mtime_ns, stat.st_size
    except OSError:
        return None


def chosen_mark(folder, key):
    """The count of the viewer's Updates and Downloads of ``key`` ('yt-dlp', 'deno') in `folder`'s state (mark_chosen),
    or None (none yet, or a state that cannot be read now: a selection kept stays)."""
    try:
        marks = read_recorded(folder).get('chosen')
    except OSError:
        return None
    return marks.get(key) if isinstance(marks, dict) else None


def mark_chosen(key):
    """A copy of ``key`` the viewer's Update or Download chose (activate): marked in the shared state, so every
    player's next open selects it too (selected_extractor, deno_runtime.selected_deno); a weekly update, which
    marks nothing, waits for the next start. The new mark, or None where the state could not be written (the
    other players then take it at their next start)."""
    try:
        folder = cache_root()
        with locked(folder, wait=2):
            state = read_recorded(folder)       # not readable: nothing written over it
            marks = state.get('chosen') if isinstance(state.get('chosen'), dict) else {}
            mark = marks.get(key) + 1 if isinstance(marks.get(key), int) else 1
            state['chosen'] = {**marks, key: mark}
            save_state(folder, state)
            return mark
    except (OSError, KeyError, TypeError, ValueError):
        return None


def selected_extractor():
    """The copy the player downloaded at the user's request (a staged update of it promoted
    first), or None: in an installed build only. Whatever the updates switch says, since that
    switch is about checks, not about the copy the user asked for."""
    # A copy found stays this process's: a weekly update never changes an active session. The viewer's Update or
    # Download (activate, in any player or Browser setup) is marked in the state (mark_chosen): its copy is selected
    # again at the next call, the one before staying held (an address playing keeps it). None is not kept: another
    # process (Browser setup, the other player) may download one, so the state file is read again when it changed.
    if not getattr(sys, 'frozen', False):
        return None
    try:
        folder = cache_root()
    except (OSError, KeyError, TypeError, ValueError):
        return None
    if _SELECTED.get('path'):
        # the mark read each time (the file's time and size can be a later write's too)
        if chosen_mark(folder, 'yt-dlp') in (None, _SELECTED.get('chosen')):
            return _SELECTED['path']
    elif 'path' in _SELECTED and _SELECTED.get('stamp') == (folder, _state_stamp(folder)):
        return None
    try:
        return _take(folder)
    except OSError as error:
        # The folder busy (another player holds its lock), its state not readable now or a file error: not kept, so
        # the next call reads it again; selected_why says why there is no copy meanwhile (a copy in use stays).
        _SELECTED['why'] = reason(error, 'yt-dlp')
        return _SELECTED.get('path')


def _take(folder):
    """This process's copy, the one in `folder`'s state (_select), kept for its session. Raises OSError as _select
    does: nothing changes then."""
    path = _select(folder)
    _SELECTED.update(path=path, stamp=(folder, _state_stamp(folder)), chosen=chosen_mark(folder, 'yt-dlp'), why='')
    return path


selected_extractor.cache_clear = _SELECTED.clear


def selected_why():
    """Why the last selected_extractor found no copy when it could not read the update folder
    (reason: another player updating, or the folder's file error), else ''."""
    return _SELECTED.get('why', '')


def _select(folder):
    """The copy in `folder`'s state (a staged one promoted first), or None; raises OSError (Busy
    too) when the folder or its state cannot be read: nothing promoted, pruned or written."""
    try:
        if not (folder / 'state.json').is_file():
            return None
        # Another instance may briefly hold the lock to commit a check; wait for
        # it instead of missing its copy all session.
        with locked(folder, wait=2):
            state = read_recorded(folder)
            pending = validated_path(folder, state.get('pending', {}))
            if pending:
                state['active'] = state.pop('pending')
                state['status'] = f"yt-dlp {state['active']['version']} is in use"
                save_state(folder, state)
            active = validated_path(folder, state.get('active', {}), hold=True)
            if not active and not pending:
                prune(folder, state)    # a removed copy another player ran goes once that player has closed
            return str(active) if active else None
    except (KeyError, TypeError, ValueError):
        return None


IN_USE_ELSEWHERE = ('another player, or a page that is opening, runs it; close that player or wait for the page, '
                    'then try again')


def remove(folder):
    """Remove the copy the player downloaded (its active version, then its staged update, with their records),
    at the user's request; this process's own hold on it is let go first. Returns what it did: (the versions
    deleted, the version that stopped it or '', why). A version that cannot be deleted stops the removal there:
    it and what is left keep their records (a copy in use changes nothing), this process holds again what it
    held and keeps its copy (a staged update is not promoted), and why is IN_USE_ELSEWHERE when Windows refuses
    (another player or a page opening runs it), the file error's otherwise. With nothing left the check's
    record goes too (the next Download starts afresh). A state that cannot be saved afterwards gives why too,
    the deletions standing. Deno's copy is not touched. Raises OSError (Busy too) when the folder cannot be
    used or its state read, before anything is deleted."""
    if not (folder / 'state.json').is_file():
        return [], '', ''
    why, held, touched, removed, left = '', [], False, [], ''
    try:
        with locked(folder, wait=2):
            state = read_recorded(folder)
            touched = True              # Busy or no reading before this: nothing changed, this process keeps its copy
            for stream in list(_IN_USE):
                if Path(stream.name).resolve().is_relative_to(folder.resolve()):
                    held.append(Path(stream.name))
                    stream.close()
                    _IN_USE.remove(stream)
            for key in ('active', 'pending'):
                record = state.get(key)
                try:
                    version(record['version'])
                    (folder / record['version'] / 'yt-dlp.exe').unlink(missing_ok=True)
                except (KeyError, TypeError, ValueError):
                    pass                # not a record of a copy: nothing to delete
                except OSError as error:    # running: Windows refuses (PermissionError); else a file error
                    why = IN_USE_ELSEWHERE if isinstance(error, PermissionError) else file_error(error)
                    left = record['version']
                    break
                else:
                    removed.append(record['version'])
                state.pop(key, None)
            if 'active' not in state and 'pending' not in state:
                for key in ('status', 'last_check', 'next_check', 'checking_since'):
                    state.pop(key, None)
            for path in held if why else ():    # what this process ran stays its own, held again
                with suppress(OSError):
                    _IN_USE.append(path.open('rb'))
            try:
                save_state(folder, state)
                prune(folder, state)
            except OSError as error:    # what was deleted stays deleted: the report says why
                why = why or reason(error, 'yt-dlp')
    finally:
        if touched and (not why or not all(path.is_file() for path in held)):
            selected_extractor.cache_clear()    # also when saving failed after a delete
    return removed, left, why


def downloaded_record():
    """The record ({'version', 'sha256', 'staged', 'requested'}) of the copy selected_extractor
    returns, or {} without one."""
    selected = selected_extractor()
    if not selected:
        return {}
    record = read_state(cache_root()).get('active')
    tag = Path(selected).parent.name
    # Another instance may have promoted a newer copy since this process selected its own.
    return record if isinstance(record, dict) and record.get('version') == tag else {'version': tag}


def activate():
    """Use a staged copy now (the viewer's Update and Download, on the yt-dlp page of either player or Browser
    setup): this process's next address runs it, and every other player's next one too (mark_chosen); an address
    playing keeps the copy it started with. The path selected, or None. Raises OSError (Busy too) when the update
    folder or its state cannot be read or used: nothing is written, and this process keeps the copy it has."""
    path = _take(cache_root())
    mark = mark_chosen('yt-dlp') if path else None
    if mark is not None:
        _SELECTED['chosen'] = mark          # this process has it already
    return path

def trusted_url(url):
    parts = urlsplit(url)
    host = (parts.hostname or '').lower()
    return parts.scheme == 'https' and (host in TRUSTED_HOSTS or host.endswith(TRUSTED_SUFFIX))


@functools.cache
def _trusted_redirects():
    """TrustedRedirects, defined at the first fetch: urllib.request (with http.client, email and ssl) is not
    imported at the players' start (tests/test_startup_imports.py)."""
    import urllib.request

    class TrustedRedirects(urllib.request.HTTPRedirectHandler):
        """Follow only HTTPS redirects to trusted addresses: GitHub's, or `trusted`'s (the mpv updater's)."""

        def __init__(self, trusted=None):
            super().__init__()
            self.trusted = trusted or trusted_url

        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not self.trusted(newurl):
                fp.close()
                raise ValueError('Update server redirected to an untrusted address')
            return super().redirect_request(req, fp, code, msg, headers, newurl)
    return TrustedRedirects


def __getattr__(name):
    """component_updates.TrustedRedirects, defined on first use (_trusted_redirects)."""
    if name == 'TrustedRedirects':
        return _trusted_redirects()
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


def _redirects():
    """TrustedRedirects: one set on the module (component_updates.TrustedRedirects = ..., a test's patch)
    is the one fetch uses."""
    return globals().get('TrustedRedirects') or _trusted_redirects()


def fetch(url, limit, deadline=DEADLINE, trusted=None, headers=None):
    """The body at `url`, at most `limit` bytes within `deadline` seconds, from trusted addresses
    only (`trusted`: a predicate on a URL; default GitHub's, trusted_url). `headers` replace the
    default ones (the new-versions check's own user agent, luxacris.release_check)."""
    trusted = trusted or trusted_url
    if not trusted(url):
        raise ValueError('Refusing an untrusted update address')
    import urllib.request
    request = urllib.request.Request(url, headers=headers or {
        'User-Agent': 'LuxAcris-component-updater',
        'Accept': 'application/vnd.github+json' if url == API else 'application/octet-stream'})
    expires = time.monotonic() + deadline
    chunks, size = [], 0
    with urllib.request.build_opener(_redirects()(trusted)).open(request, timeout=20) as response:
        if not trusted(response.geturl()):
            raise ValueError('Update server redirected to an untrusted address')
        if int(response.headers.get('Content-Length') or 0) > limit:
            raise ValueError('Update is larger than expected')
        # read1: what one receive brought (each within the 20 s socket timeout), so the deadline is
        # checked after every receive: a trickling server never keeps the update thread and its
        # partial download alive past it.
        while chunk := response.read1(256 * 1024):
            size += len(chunk)
            if size > limit:
                raise ValueError('Update is larger than expected')
            if time.monotonic() > expires:
                raise TimeoutError('The update download took too long')
            chunks.append(chunk)
    return b''.join(chunks)


def release_asset(release):
    if release.get('draft') or release.get('prerelease'):
        raise ValueError('Only stable releases are accepted')
    tag = release['tag_name']
    version(tag)
    asset = next((item for item in release['assets'] if item['name'] == 'yt-dlp.exe'), None)
    if asset is None:
        raise ValueError('The official release has no Windows extractor')
    url = f'{RELEASES}/{tag}/yt-dlp.exe'
    size = asset['size']
    if asset['browser_download_url'] != url or type(size) is not int or not 0 < size <= LIMIT:
        raise ValueError('Unexpected update asset')
    digest = asset.get('digest', '')
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', str(digest)):
        raise ValueError('Official release is missing its SHA-256 digest')
    names = {item.get('name') for item in release['assets']}
    if not {SUMS, SUMS_SIGNATURE} <= names:
        raise ValueError('The official release has no signed checksums')
    return tag, url, digest[7:], size


def read_release(body):
    """release_asset of GitHub's answer `body`. An answer that is not a release's JSON says so in
    words (ValueError), never a parser's text or a missing key's name; release_asset's own reasons
    stay."""
    try:
        release = json.loads(body)
    except ValueError:
        raise ValueError("GitHub's answer could not be read") from None
    try:
        return release_asset(release)
    except (KeyError, TypeError, AttributeError):
        raise ValueError("GitHub's answer could not be read") from None


def pinned_keys():
    """yt-dlp's release key (PUBLIC_KEY), refused unless it has the pinned fingerprint."""
    from . import openpgp
    keys = [key for key in openpgp.keys(PUBLIC_KEY) if key.fingerprint == KEY_FINGERPRINT]
    if not keys:
        raise ValueError("yt-dlp's release key does not match the expected fingerprint")
    return keys


def pinned_key_self_check():
    """The pinned key's fingerprint, once its own self-signature (the certification yt-dlp's key
    made over itself and its user id) verifies: the installed copy's smoke check proves with it
    that the RSA check works in the frozen build (luxacris.package_check). ValueError otherwise."""
    from . import openpgp
    found = openpgp.packets(openpgp.dearmor(PUBLIC_KEY))
    body = next(data for tag, data in found if tag == 6)
    uid = next(data for tag, data in found if tag == 13)
    (signature,) = [openpgp.Signature(data) for tag, data in found if tag == 2]
    payload = (b'\x99' + len(body).to_bytes(2, 'big') + body + b'\xb4' + len(uid).to_bytes(4, 'big') + uid)
    return openpgp.check(signature, payload, pinned_keys()).fingerprint


def verified_checksums(sums, signature, now=None, keys=None):
    """{file name: SHA-256} of a release's SHA2-256SUMS, once its detached ``signature`` verified
    with yt-dlp's pinned key (``keys``: tests' own); ValueError saying why otherwise."""
    from . import openpgp
    try:
        openpgp.verify(sums, signature, pinned_keys() if keys is None else keys, now)
    except openpgp.SignatureError as error:
        raise ValueError(f"The checksums are not signed by yt-dlp's release key: {after_colon(error)}") from None
    found = {}
    for line in bytes(sums).decode('utf-8', 'replace').splitlines():
        match = re.fullmatch(r'([0-9a-fA-F]{64}) [ *]?(\S.*)', line.strip())
        if match:
            found[match[2].strip()] = match[1].lower()
    return found


def signed_digest(tag, name='yt-dlp.exe', now=None, get=None):
    """``name``'s SHA-256 in release ``tag``'s signed SHA2-256SUMS (verified_checksums); ``get``: how each file is
    fetched (fetch; the weekly check's _while_on)."""
    get = fetch if get is None else get
    sums = get(f'{RELEASES}/{tag}/{SUMS}', SUMS_LIMIT)
    signature = get(f'{RELEASES}/{tag}/{SUMS_SIGNATURE}', SIGNATURE_LIMIT)
    digest = verified_checksums(sums, signature, now).get(name)
    if digest is None:
        raise ValueError(f"yt-dlp's signed checksums do not list {name}")
    return digest


class Withdrawn(Exception):
    """A weekly check stopped because Use updates was turned off while it ran (_while_on)."""


def _while_on(url, limit):
    """fetch for the weekly check, each request only while Use updates is on (enabled), read as it is made: turned
    off meanwhile, the check stops there and asks nothing more (Withdrawn). The viewer's own Check for updates,
    Update and Download are theirs whatever the switch says."""
    if not enabled():
        raise Withdrawn('updates were turned off')
    return fetch(url, limit)


def latest_release():
    """The latest stable release's tag (Check for updates: nothing is downloaded)."""
    return read_release(fetch(API, 2 * 1024 * 1024))[0]

def describe(error):
    """Short, user-facing reason for a deferred update."""
    if isinstance(error, urllib.error.HTTPError):
        if error.code in (403, 429):
            return 'GitHub is limiting update checks right now'
        return f'GitHub answered with HTTP {error.code}'
    if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)):
        return 'the update server or extractor check timed out'
    if isinstance(error, (urllib.error.URLError, ConnectionError)):
        return 'GitHub could not be reached (offline?)'
    if isinstance(error, OSError):
        return after_colon(error.strerror or 'a file could not be read or written')[:220]
    return after_colon(str(error) or 'an unexpected error')[:220]


# Words a reason may start with that keep their capital after a colon (names, not sentence starts)
_NAMES = ('GitHub', 'Windows', 'Deno', 'Ed25519', 'HTTP', 'SHA-256', 'mpv', 'yt-dlp')


def after_colon(text):
    """A reason as it follows a colon ('Update deferred: …'): a sentence's capital lowered, a name's
    kept, and Python's exception names never shown."""
    text = str(text).strip()
    if text[:1].isupper() and not text.startswith(_NAMES) and not text.split(' ', 1)[0].isupper():
        text = text[:1].lower() + text[1:]
    return text


BUSY_UPDATING = 'another update is running; try again in a moment'    # Busy, said where the user asked
FOLDER_ERROR = 'the update folder could not be used ({})'               # a file error, said where the user asked


def file_error(error):
    """An error of the update folder's files (not the network's, not Busy): its reason alone, never
    its path or number ('Access is denied'), or None for any other error."""
    if isinstance(error, Busy) or not isinstance(error, OSError) or isinstance(
            error, (urllib.error.URLError, ConnectionError, TimeoutError)):
        return None
    return error.strerror or type(error).__name__


def reason(error, what, describe=describe):
    """Why an update `what` ('yt-dlp', 'Deno') the user asked for did not happen, in plain words:
    another update running (Busy: another player's, or this player's own), the update folder's own error
    without its path, else `describe`."""
    if isinstance(error, Busy):
        return BUSY_UPDATING
    found = file_error(error)
    return FOLDER_ERROR.format(found) if found else describe(error)


def unfinished(what, error, describe=describe):
    """The player's log line for a background check that ended on an error: '<what>: the check did
    not finish (<why>)'. One line, no traceback, no file path and no error number: a file error says
    only its reason ('Access is denied'), a lock another update held while this check waited to save
    its result 'another update was running'; anything else as `describe` says it."""
    if isinstance(error, Busy):
        why = 'another update was running'
    else:
        why = file_error(error) or describe(error)
    return f'{what}: the check did not finish ({why})'


def quiet(error):
    """A background check that found another player checking (Busy without waiting): nothing was lost
    and nothing is said."""
    return isinstance(error, Busy) and not error.waited


def say(log, line):
    """`line` in a player's log (`log`: its journal's info, or None). Never raises."""
    if log is not None:
        with suppress(Exception):
            log(line)


def due(state, now):
    try:
        next_check = float(state['next_check']) if 'next_check' in state else float(state.get('last_check', 0)) + WEEK
    except (TypeError, ValueError):
        return True
    # A clock that was once far ahead must not stop updates until that date.
    return not now < next_check <= now + WEEK


def installed_version(folder, state):
    """The newest verified version the user asked for (active or staged), or None for none."""
    found = [version(state[key]['version'])
             for key in ('active', 'pending') if validated_path(folder, state.get(key, {}))]
    return max(found) if found else None


def _downloading(partial):
    """Whether `partial` (yt-dlp.<pid>.pending.exe) is another running player's download in progress: its
    process id runs, and runs this program (Windows reuses process ids)."""
    pid = partial.name.split('.')[1]
    return pid.isdigit() and int(pid) != os.getpid() and running(int(pid)) and same_program(int(pid))


def prune(folder, state):
    """Remove superseded versions and abandoned partial downloads. A download another running
    player is making (its process id in the partial file's name) stays, with its version's folder.

    A version another running instance still uses stays open there, so Windows
    refuses its deletion; it is removed after that instance exits.
    """
    keep = {record.get('version') for record in (state.get('active'), state.get('pending'))
            if isinstance(record, dict)}

    for child in folder.iterdir():
        if not child.is_dir() or not re.fullmatch(VERSION, child.name):
            continue
        partials = list(child.glob('yt-dlp.*pending.exe'))
        downloading = [partial for partial in partials if _downloading(partial)]
        if child.name not in keep and not downloading:
            shutil.rmtree(child, ignore_errors=True)
            continue
        for partial in partials:
            if partial not in downloading:
                with suppress(OSError):
                    partial.unlink()


def check_for_update(folder, now=None, force=False):
    """Check for a newer stable yt-dlp than the copy the user asked for and stage it, verified.
    ``force``: the user's own request (Download yt-dlp, Update), now, and also when there is no copy
    yet; without it only the weekly check of an existing copy runs, when due. The result saved in
    the state (``status``, and ``pending`` when a version was staged), or None when no check ran.
    One check at a time in a player (`turn`): the weekly check waits for the user's to end; the user's,
    while another runs, raises Busy."""
    with turn(_TURN, wait=not force):
        return _check_for_update(folder, now, force)


def _check_for_update(folder, now, force):
    now = time.time() if now is None else now
    if not force and not (folder / 'state.json').is_file():
        return None     # never asked for: nothing to update, nothing is created
    with locked(folder):
        state = read_recorded(folder)
        if not force and (not due(state, now) or installed_version(folder, state) is None):
            return None
        # Claim the check before network work, so other instances skip it and an
        # offline or interrupted check retries after a day. The lock is not held
        # during downloads: launching another instance must not wait for them.
        state.update(next_check=now + RETRY, checking_since=now, status=CHECKING)
        save_state(folder, state)
        current = installed_version(folder, state) or (0, 0, 0)
    candidate = None
    get = fetch if force else _while_on
    try:
        try:
            tag, url, digest, size = read_release(get(API, 2 * 1024 * 1024))
            if version(tag) <= current:
                result = dict(status=UP_TO_DATE)
            else:
                # The release's digest must be the one yt-dlp signed, before anything is downloaded.
                signed = signed_digest(tag, now=now, get=get)
                if signed != digest:
                    raise ValueError("The release's checksum differs from yt-dlp's signed checksums")
                data = get(url, LIMIT)
                if len(data) != size or hashlib.sha256(data).hexdigest() != signed:
                    raise ValueError("Download checksum does not match yt-dlp's signed checksums")
                target = folder / tag
                target.mkdir(exist_ok=True)
                candidate = target / f'yt-dlp.{os.getpid()}.pending.exe'
                candidate.write_bytes(data)
                check = subprocess.run([str(candidate), '--version'], capture_output=True, text=True,
                                       encoding='utf-8', errors='replace', stdin=subprocess.DEVNULL, timeout=60,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
                if check.returncode or version(check.stdout.strip()) != version(tag):
                    raise ValueError('Updated extractor did not pass its startup check')
                result = dict(pending={'version': tag, 'sha256': digest, 'staged': now, 'requested': True},
                              status=f'yt-dlp {tag} is ready for the next start of the player')
            result['next_check'] = now + WEEK
        except Exception as error:
            # Playback always keeps its existing extractor if offline or any check fails.
            result = dict(status=f'Update deferred: {describe(error)}')
        with locked(folder, wait=10):
            state = read_recorded(folder)       # not readable: nothing staged, written or pruned over it
            if not force and installed_version(folder, state) is None:
                # The user removed the copy while this weekly check ran: nothing is staged or saved.
                state.pop('checking_since', None)
                save_state(folder, state)
                prune(folder, state)
                return None
            try:
                if 'pending' in result:
                    # Re-read: another launch may have promoted or staged meanwhile.
                    if (installed_version(folder, state) or (0, 0, 0)) >= version(tag):
                        result.pop('pending')
                        result['status'] = UP_TO_DATE
                    else:
                        candidate.replace(target / 'yt-dlp.exe')
            except Exception as error:
                result = dict(status=f'Update deferred: {describe(error)}')
            state.pop('checking_since', None)
            state.update(result, last_check=now)
            save_state(folder, state)
            prune(folder, state)
        return result
    finally:
        if candidate is not None:
            with suppress(OSError):
                candidate.unlink()


def start_optional_update(log=None, delay=START_DELAY):
    """A player's weekly check of the copy the user asked for, and the update of the Deno
    it downloaded to the one this player pins (luxacris.deno_runtime), `delay` seconds after its start;
    nothing without them. `log`: the player's log (its journal's info), which says why a check or the
    Deno update did not finish."""
    if not getattr(sys, 'frozen', False) or not enabled():
        return
    from . import deno_runtime
    # Select/promote before starting the background download; never replace it in-session.
    extractor, deno_due = selected_extractor(), deno_runtime.update_due()
    if not extractor and not deno_due:
        return

    def work():
        time.sleep(delay)
        # Read again before each network step: the viewer may have turned the switch off meanwhile, in either
        # player or Browser setup.
        if extractor and enabled():
            try:
                check_for_update(cache_root())
            except Exception as error:      # a check must never stop the player: the log says why it ended
                if not quiet(error):        # another player holding the lock is the one checking
                    say(log, unfinished('yt-dlp update', error))
        if deno_due and enabled():
            error = deno_runtime.download(update=True).get('error')    # none: installed, up to date or removed
            if error is not None and not quiet(error):
                say(log, unfinished('Deno update', error))
    threading.Thread(target=work, name='luxacris-extractor-update', daemon=True).start()
