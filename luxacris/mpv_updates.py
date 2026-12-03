# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""mpv security updates without a full release: builds Lux Acris tested and signed.

What ships, the manifest format and the release steps: docs/dev/mpv-updates.md and INSTALLER.md
("Sign and publish an mpv update").

1. A weekly check (its own setting, on by default like yt-dlp's) reads one signed manifest from
   MANIFEST_URL. Lux Acris chooses the build; nothing here follows "latest upstream". The manifest
   is trusted only when an Ed25519 key in PUBLIC_KEYS signed it, its signed `expires` date (UTC) has
   not passed, its signed `issued` date is not later than this PC's clock (CLOCK_SKEW aside), and
   neither its issued date nor its sequence is older than the newest one this PC accepted
   (state.json keeps both), so an old or frozen manifest is refused with its reason. Until the host
   and the key are decided (MANIFEST_URL is the placeholder, PUBLIC_KEYS is empty) the check is off
   and says so, and nothing is contacted.
2. The archive comes from trusted hosts only (HTTPS, redirects included), bounded in size and
   time, and must match the manifest's size and SHA-256. Only the listed files are extracted
   (a .zip by Python, a .7z by Windows' own tar.exe), each checked against its digest.
   Only the player's own mpv build is taken (mpv_build.own_build): the whole runtime as
   installer/mpv-patches/build-mpv.sh lays it out, so its mpv.exe runs with its own DLLs, with every
   patch mark of mpv_build.MARKS. Anything else, such as a stock build, is refused with the reason
   before it is staged, and the mpv the player has keeps running.
3. Staging, in `%LOCALAPPDATA%\\LuxAcris\\Updates\\mpv\\<build>\\`, is complete only after a smoke test
   in a window that is never shown, at below-normal priority: `mpv --version` names the
   manifest's version, and one second of a synthetic clip plays through gpu-next with Sharpen,
   Deband and Dither loaded, exits with 0, writes no error line and runs every one of those
   shaders' passes. The signed manifest is kept beside the build.
4. A staged build becomes active at the next start of a player, never mid-session. The selection
   checks the signed manifest again, every file's digest and that the build was staged for this
   version of the player (its min_app/max_app included), and holds the files open for the session
   (as component_updates.selected_extractor does), so they cannot be pruned or swapped.
5. A start counts as good once the update has shown its first frame. When it does not get there
   (no IPC within the start timeout, it cannot be started, it exits or loses its GPU device before
   the first frame) the session falls back to the installer's mpv at once. The failure strikes the
   build only when the installer's mpv then gets as far in the same session (so a driver reset or
   a slow PC does not count against it); FAILED_STARTS strikes in a row set it aside for good. The
   status always says which mpv runs and why (off means off).
6. Pruning keeps the active and the previous build. An installer whose bundled build is the same
   or newer wins over the cache.
7. The shader warm-up keys its record by the mpv executable it runs (shader_warmup._identity), so a
   new build is warmed again after activation, as after an install.
"""
from collections import namedtuple
from contextlib import suppress
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
from urllib.parse import urlsplit
import zipfile

from . import app_ids
from . import component_updates as updates
from . import mpv_build

# The one place the manifest's address is set. The update host is not chosen yet
# (docs/dev/mpv-updates.md): with this placeholder the check is off and says why.
MANIFEST_PLACEHOLDER = 'https://manifest-host.invalid/luxacris/mpv-update.json'
MANIFEST_URL = MANIFEST_PLACEHOLDER
# Ed25519 public keys (64 hex characters each) whose signature makes a manifest trusted; several
# keys allow a rotation. Empty until the key pair is made (`scripts/mpv_update.py keygen`): the
# private key stays offline, outside the repository.
PUBLIC_KEYS = ()
# Hosts an archive may come from besides the manifest's: GitHub releases (they redirect to GitHub's
# asset CDN). Only the signature and the digests are trusted; the hosts limit where
# the player connects to.
ARCHIVE_HOSTS = ('github.com',)
ARCHIVE_SUFFIX = '.githubusercontent.com'
COMPONENT = 'mpv'
FORMAT = 1
BUILD = r'\d{8}'                      # a build's release tag (its luxacris-install.json): the date, YYYYMMDD
VERSION = r'v[0-9A-Za-z.+_-]{1,60}'    # mpv --version's version ('v0.41.0-1087-ge470f8986')
FILE = re.compile(r'[A-Za-z0-9_.+-]{1,80}(?:/[A-Za-z0-9_.+-]{1,80}){0,3}')
SIGNED_NAME = 'signed-manifest.json'  # the published file, kept beside the staged build
MAX_FILES = 1024                      # the whole build: 240 files in 20261024
MAX_SEQUENCE = 2 ** 53
STAMP = '%Y-%m-%dT%H:%M:%SZ'          # `issued` and `expires`: UTC, to the second ('2026-10-21T12:00:00Z')
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)   # (not fromtimestamp: Windows' gmtime stops at year 3000)
# Chosen, not measured: the longest a manifest may be valid (expires minus issued), so a signing slip cannot
# make one that freezes players for years; and how far a manifest's issued date may lie ahead of this PC's
# clock (a clock a little behind), beyond which it is refused.
VALIDITY_LIMIT = 90 * 24 * 3600
CLOCK_SKEW = 3600
MANIFEST_LIMIT = 256 * 1024           # 20261024's 240 files: about 30 KiB
LIMIT = 256 * 1024 * 1024             # the archive (20261024's files are 164 MB unpacked)
NOTICE_LIMIT = 400
FAILED_STARTS = 2                     # strikes in a row that set a build aside
START_DELAY = 60                      # seconds after launch before the check (the player starts first)
SMOKE_TIMEOUT = 120                   # Direct3D 11 compiles the shaders through FXC: tens of seconds
SMOKE_SIZE = (640, 360)
SMOKE_SOURCE = f'av://lavfi:testsrc2=size={SMOKE_SIZE[0]}x{SMOKE_SIZE[1]}:rate=24:duration=2'
SMOKE_PLUGINS = ('deband', 'sharpen', 'dither')    # the shipped shaders the smoke test loads
BELOW_NORMAL = 0x00004000             # BELOW_NORMAL_PRIORITY_CLASS: the smoke test yields to playback
# An error line in mpv's log file ('[   0.123][e][vo/gpu-next/libplacebo] ...').
ERROR_LINE = re.compile(r'^\[\s*[\d.]+\]\[e\]')
CHECKING = 'Checking for mpv security updates'
UP_TO_DATE = 'mpv is up to date'
BUSY = 'the update folder was busy'
# The selection's refusal of an active build that is not the player's own (mpv_build.names_problem).
Refused = namedtuple('Refused', 'build problem')
SEVEN_ZIP = b"7z\xbc\xaf'\x1c"
ZIP = b'PK\x03\x04'
# The files of the build this process selected, held open (see component_updates._IN_USE).
_IN_USE = []
# This process's selection: {'path': str or None}; set once a player has chosen (selected_mpv).
_SELECTION = {}
_SELECT_ERROR = []                     # why the selection read nothing (no paths in it)
# This session's fallback to the installer's mpv: {'build', 'reason', 'set_aside'} once the update
# did not get to its first frame.
_FALLBACK = {}
# A strike waiting for the installer's mpv to get as far: {'build', 'reason', 'stage'}.
_PENDING = {}
_STARTED = []                          # the update showed its first frame this session


def cache_root():
    return updates.cache_root() / COMPONENT


def enabled():
    from PySide6.QtCore import QSettings
    return QSettings(*app_ids.MAINTENANCE_SCOPE).value('updateMpv', True, type=bool)


def set_enabled(value, check=None):
    """True when the change was saved; `check`, a player's, says one that was not (settings_check.wrote)."""
    from PySide6.QtCore import QSettings
    from . import settings_check
    settings = QSettings(*app_ids.MAINTENANCE_SCOPE)
    settings.setValue('updateMpv', bool(value))
    settings.sync()
    return settings_check.wrote(settings, check)


def off_reason(url=None, keys=None):
    """Why this build cannot check for mpv updates at all, or '' when it can."""
    url = MANIFEST_URL if url is None else url
    keys = PUBLIC_KEYS if keys is None else keys
    if not url or url == MANIFEST_PLACEHOLDER:
        return 'this version of the player has no update address yet'
    if not keys:
        return 'this version of the player has no update signing key yet'
    return ''


def build(value):
    """A build name as a comparable date tuple; ValueError for anything else."""
    if not re.fullmatch(BUILD, str(value)):
        raise ValueError('Not an mpv build date')
    parts = (int(value[:4]), int(value[4:6]), int(value[6:]))
    date(*parts)
    return parts


def app_version(value):
    if not re.fullmatch(r'\d{1,5}(?:\.\d{1,5}){0,3}', str(value)):
        raise ValueError('Not a player version')
    parts = tuple(map(int, value.split('.')))
    return parts + (0,) * (4 - len(parts))


def build_info(root):
    return json.loads((root / 'build-info.json').read_text(encoding='utf-8'))


def bundled_build(root):
    """The installer's mpv build (build-info.json, from .tools/mpv/luxacris-install.json)."""
    value = build_info(root)['mpv']['release']
    build(value)
    return value


def moment(value):
    """A manifest date ('2026-10-21T12:00:00Z', UTC) as Unix seconds; ValueError for anything else."""
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z', value):
        raise ValueError('Not a UTC date')
    return int(datetime.strptime(value, STAMP).replace(tzinfo=timezone.utc).timestamp())


def stamp(seconds):
    """Unix seconds as a manifest date (UTC)."""
    return (EPOCH + timedelta(seconds=int(seconds))).strftime(STAMP)


def shown(seconds):
    """A manifest date for the user ('20 Nov 2026 14:00 UTC'), its month in English (updates.shown_date)."""
    moment = EPOCH + timedelta(seconds=int(seconds))
    return f'{updates.shown_date(moment)} {moment:%H:%M} UTC'


def newest_issued(state):
    """The newest issued date this PC accepted (state.json's `issued`, Unix seconds), or None."""
    try:
        return moment(state.get('issued'))
    except ValueError:
        return None


def short(error):
    """An error for the user without file names (they carry the user's name) or Python's exception
    names."""
    if isinstance(error, OSError):
        return updates.after_colon(error.strerror or 'a file could not be read or written')[:160]
    return updates.after_colon(str(error) or 'an unexpected error')[:160]


# ------------------------------------------------------------------ the signed manifest

def public_key(hex_key):
    """An Ed25519 public key from its 32 raw bytes in hex (as the key script prints it)."""
    from Cryptodome.Signature import eddsa
    raw = bytes.fromhex(hex_key)
    if len(raw) != 32:
        raise ValueError('An Ed25519 public key has 32 bytes')
    return eddsa.import_public_key(raw)


def signed(manifest, private_key):
    """The published file: the manifest's exact text and its Ed25519 signature (RFC 8032).
    The signature covers the text's UTF-8 bytes, so nothing is re-serialised before checking."""
    from Cryptodome.Signature import eddsa
    text = manifest if isinstance(manifest, str) else json.dumps(manifest, indent=2, sort_keys=True)
    signature = eddsa.new(private_key, 'rfc8032').sign(text.encode('utf-8'))
    return (json.dumps({'format': FORMAT, 'manifest': text, 'signature': signature.hex()}, indent=2) + '\n').encode()


def verified_manifest(data, keys=None, manifest_url=None):
    """The manifest of a published file whose signature one of `keys` made; ValueError otherwise."""
    from Cryptodome.Signature import eddsa
    keys = PUBLIC_KEYS if keys is None else keys
    try:
        envelope = json.loads(data)
        text, signature = envelope['manifest'], bytes.fromhex(envelope['signature'])
        if envelope.get('format') != FORMAT or not isinstance(text, str) or len(signature) != 64:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError('The update manifest is malformed') from None
    for key in keys:
        verifier = eddsa.new(public_key(key), 'rfc8032')
        try:
            verifier.verify(text.encode('utf-8'), signature)
        except ValueError:
            continue
        try:
            value = json.loads(text)
        except ValueError:
            raise ValueError('The update manifest is malformed') from None
        return manifest_fields(value, manifest_url)
    raise ValueError('The update manifest is not signed with the player\'s key')


def trusted_archive(url, manifest_url=None):
    parts = urlsplit(url)
    host = (parts.hostname or '').lower()
    own = (urlsplit(MANIFEST_URL if manifest_url is None else manifest_url).hostname or '').lower()
    try:
        port = parts.port
    except ValueError:
        return False
    return (parts.scheme == 'https' and bool(host) and parts.username is None and port in (None, 443)
            and (host == own or host in ARCHIVE_HOSTS or host.endswith(ARCHIVE_SUFFIX)))


def manifest_fields(value, manifest_url=None):
    """The manifest's fields, checked; ValueError for anything unexpected."""
    try:
        if not isinstance(value, dict) or value.get('component') != COMPONENT:
            raise ValueError('The update manifest is not for mpv')
        build(value['build'])
        sequence = value['sequence']
        if type(sequence) is not int or not 0 < sequence <= MAX_SEQUENCE:
            raise ValueError('The update manifest has no sequence number')
        dates = {}
        for key, what in (('issued', 'issue date'), ('expires', 'expiry date')):
            try:
                dates[key] = moment(value.get(key))
            except ValueError:
                raise ValueError(f'The update manifest has no {what}') from None
        if dates['expires'] <= dates['issued']:
            raise ValueError('The update manifest expires before it is issued')
        if dates['expires'] - dates['issued'] > VALIDITY_LIMIT:
            raise ValueError(f'The update manifest is valid for longer than {VALIDITY_LIMIT // 86400} days')
        if not re.fullmatch(VERSION, str(value['mpv_version'])):
            raise ValueError('The update manifest has no mpv version')
        urls = value['urls']
        if (not isinstance(urls, list) or not 1 <= len(urls) <= 4
                or not all(isinstance(u, str) and trusted_archive(u, manifest_url) for u in urls)):
            raise ValueError('The update manifest names an untrusted download address')
        size = value['size']
        if type(size) is not int or not 0 < size <= LIMIT:
            raise ValueError('The update archive has an unexpected size')
        if not re.fullmatch('[0-9a-f]{64}', str(value['sha256'])):
            raise ValueError('The update manifest has no SHA-256 digest')
        files = value['files']
        if (not isinstance(files, dict) or 'mpv.exe' not in files or len(files) > MAX_FILES
                or not all(safe_name(n) for n in files)
                or not all(re.fullmatch('[0-9a-f]{64}', str(d)) for d in files.values())):
            raise ValueError('The update manifest lists unexpected files')
        for key in ('min_app', 'max_app'):
            if value.get(key) is not None:
                app_version(value[key])
        notice = value.get('notice', '')
        if not isinstance(notice, str) or len(notice) > NOTICE_LIMIT:
            raise ValueError('The update notice is too long')
    except (KeyError, TypeError) as error:
        raise ValueError('The update manifest is incomplete') from error
    return value


def fresh(manifest, now, newest=None):
    """Refuse (ValueError, with the reason) a verified manifest that has expired, whose issue date lies
    more than CLOCK_SKEW ahead of `now`, or that was issued before `newest` (the newest issue date this
    PC accepted). The players' check calls it, and the signing script's sign and verify; the selection
    of a staged build does not: that build was accepted while its manifest was fresh, and runs after
    the manifest expires."""
    issued, expires = moment(manifest['issued']), moment(manifest['expires'])
    if now >= expires:
        raise ValueError(f'The update manifest expired on {shown(expires)}')
    if issued > now + CLOCK_SKEW:
        raise ValueError(f"The update manifest is dated {shown(issued)}, later than this PC's clock")
    if newest is not None and issued < newest:
        raise ValueError(f'The update manifest was issued before one already seen ({shown(newest)})')
    return manifest


# Names Windows keeps for devices, with or without an extension ('nul', 'CON.txt').
DEVICE = re.compile(r'(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', re.IGNORECASE)


def safe_name(name):
    """A file name the signed manifest may list: FILE's characters, no part that starts with '.' or
    '-' (never '..', never read as an option), ends with '.' or ' ' (Windows drops them) or is a device
    name, and not the signed manifest itself."""
    return (isinstance(name, str) and bool(FILE.fullmatch(name))
            and not any(part.startswith(('.', '-')) or part.endswith(('.', ' ')) or DEVICE.fullmatch(part)
                        for part in name.split('/'))
            and name.lower() != SIGNED_NAME)


def fits_app(manifest, version):
    """Whether the player `version` may run the build (min_app ≤ version ≤ max_app)."""
    try:
        mine = app_version(version)
        low, high = manifest.get('min_app'), manifest.get('max_app')
        return (low is None or app_version(low) <= mine) and (high is None or mine <= app_version(high))
    except (ValueError, TypeError, AttributeError):
        return False


# ------------------------------------------------------------------ the cache

def record_of(manifest, version):
    """What state.json keeps of a staged build: the manifest's fields the players check, and the
    player version that staged it (its smoke test ran that version's shaders)."""
    return {'build': manifest['build'], 'mpv_version': manifest['mpv_version'],
            'files': dict(manifest['files']), 'notice': manifest.get('notice', ''),
            'min_app': manifest.get('min_app'), 'max_app': manifest.get('max_app'),
            'sequence': manifest['sequence'], 'app': version}


def stamps(root, files):
    """{name: [size, mtime_ns]} of a staged build's files: a quick check for Browser setup."""
    return {name: [(root / name).stat().st_size, (root / name).stat().st_mtime_ns] for name in files}


def validated_path(folder, record, bundled, hold=False, quick=False, keys=None, manifest_url=None):
    """mpv.exe of a staged build newer than the installer's whose signed manifest still verifies
    and names the same files, and whose files all match their digests; None for anything else.
    `quick`: compare the files' sizes and times recorded at staging instead (no hashing; for
    Browser setup, which runs nothing). With hold, the verified files stay open for this process,
    so they cannot be pruned or swapped for the rest of the session."""
    streams = []
    try:
        tag = record['build']
        if build(tag) <= build(bundled):
            return None
        root = (folder / tag).resolve()
        if not root.is_relative_to(folder.resolve()):
            return None
        files = record['files']
        if (not isinstance(files, dict) or 'mpv.exe' not in files or not all(safe_name(n) for n in files)
                or mpv_build.names_problem(files)):
            return None
        if quick:
            return root / 'mpv.exe' if record.get('stamps') == stamps(root, files) else None
        manifest = verified_manifest((root / SIGNED_NAME).read_bytes(), keys, manifest_url)
        if (manifest['build'], manifest['files'], manifest['mpv_version']) != (tag, files, record.get('mpv_version')):
            return None
        for name, digest in files.items():
            path = (root / name).resolve()
            if not path.is_relative_to(root):
                return None
            stream = path.open('rb')
            streams.append(stream)
            if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                return None
        if hold:
            _IN_USE.extend(streams)
            streams = []
        return root / 'mpv.exe'
    except (KeyError, TypeError, ValueError, OSError):
        return None
    finally:
        for stream in streams:
            stream.close()


def _dict(state, key):
    value = state.get(key)
    return value if isinstance(value, dict) else {}


def usable(state, record, version):
    """A record staged by this player version, which its min_app/max_app allow, neither set
    aside nor at its strike limit."""
    if not isinstance(record, dict) or record.get('app') != version or not fits_app(record, version):
        return False
    tag = record.get('build')
    try:
        return tag not in _dict(state, 'rejected') and int(_dict(state, 'failures').get(tag, 0)) < FAILED_STARTS
    except (TypeError, ValueError):
        return False


def _select():
    """(path or None, why nothing was selected or '')."""
    if not getattr(sys, 'frozen', False) or off_reason() or not enabled():
        return None, ''
    from .config import ROOT
    stage = 'setup'
    try:
        bundled = bundled_build(ROOT)
        version = build_info(ROOT)['version']
        folder = cache_root()
        if not (folder / 'state.json').exists():
            return None, ''
        stage = 'lock'
        with updates.locked(folder, wait=2):
            stage = 'selecting'
            state = updates.read_state(folder)
            pending = state.get('pending')
            if usable(state, pending, version):
                path = validated_path(folder, pending, bundled, hold=True)    # verified once, then held
                if path is not None:
                    if isinstance(state.get('active'), dict):
                        state['previous'] = state['active']
                    state['active'] = state.pop('pending')
                    updates.save_state(folder, state)
                    return str(path), ''
            active = state.get('active')
            if not usable(state, active, version):
                return None, ''
            files = active.get('files')
            problem = mpv_build.names_problem(files) if isinstance(files, dict) else ''
            if problem:
                return None, Refused(active.get('build'), problem)
            path = validated_path(folder, active, bundled, hold=True)
            if path is None:
                return None, f"the files of build {active.get('build')} do not match its signed manifest"
            return str(path), ''
    except updates.Busy:                # another player holds the lock (committing a check)
        return None, BUSY
    except OSError as error:            # the folder's or the lock file's own error: its reason, no path
        if stage == 'lock':
            return None, updates.FOLDER_ERROR.format(updates.file_error(error) or type(error).__name__)
        return None, short(error)
    except (KeyError, TypeError, ValueError) as error:
        return None, short(error)


def selected_mpv(final=True):
    """The staged security update this process runs, or None for the installer's mpv. Chosen
    once per process: an update never changes a running session. A selection that found the
    update folder busy (another player committing a check) is not kept unless `final` (the first
    mpv start), so the launch's early call does not decide it."""
    if 'path' in _SELECTION:
        return _SELECTION['path']
    path, why = _select()
    if why == BUSY and not final:
        return None
    _SELECTION['path'] = path
    _SELECT_ERROR[:] = [why] if why else []
    return path


def _reset_selection():
    _SELECTION.clear()
    _SELECT_ERROR.clear()


selected_mpv.cache_clear = _reset_selection


def updated_mpv():
    """config.executable('mpv')'s choice: the security update, unless it failed this session."""
    return None if _FALLBACK else selected_mpv()


def is_update(path):
    """Whether `path` is the security update this session still runs."""
    selected = selected_mpv()
    return bool(selected and not _FALLBACK and path and os.path.normcase(str(path)) == os.path.normcase(selected))


def failed(path, reason, stage='connect', strike=True):
    """The security update did not get to its first frame: `stage` 'connect' (no IPC answer, it
    could not be started, it exited first) or 'frame' (it exited after answering). The session
    runs the installer's mpv from now on (config.executable). With `strike`, the failure counts
    against the build once the installer's mpv gets as far (started). True when `path` was the
    update, so the caller starts again."""
    if not is_update(path):
        return False
    tag = Path(selected_mpv()).parent.name
    _FALLBACK.update(build=tag, reason=str(reason)[:160], set_aside=False)
    if strike:
        _PENDING.update(build=tag, reason=str(reason)[:160], stage=stage)
    return True


def started(path, stage):
    """A player's mpv answered on its IPC pipe ('connect') or showed its first frame ('frame').
    The update's first frame clears its strikes; the installer's mpv getting as far as the update
    did not turns a pending strike into a real one."""
    if is_update(path):
        if stage == 'frame' and not _STARTED:
            _STARTED.append(Path(path).parent.name)
            _write_strikes(Path(path).parent.name, clear=True)
        return
    if _PENDING and path and (stage == 'frame' or _PENDING['stage'] == 'connect'):
        pending = dict(_PENDING)
        _PENDING.clear()
        if _write_strikes(pending['build'], reason=pending['reason']):
            _FALLBACK['set_aside'] = True


def _write_strikes(tag, clear=False, reason=''):
    """Clear the build's strikes, or add one; True when that set it aside. The state is read first,
    so a good start with nothing to clear never takes the lock."""
    with suppress(OSError, ValueError, TypeError, KeyError):
        folder = cache_root()
        if clear and tag not in _dict(updates.read_state(folder), 'failures'):
            return False
        with updates.locked(folder, wait=2):
            state = updates.read_state(folder)
            failures = _dict(state, 'failures')
            if clear:
                failures.pop(tag, None)
                state['failures'] = failures
                updates.save_state(folder, state)
                return False
            count = int(failures.get(tag, 0)) + 1
            failures[tag] = count
            state['failures'] = failures
            aside = count >= FAILED_STARTS
            if aside:
                rejected = _dict(state, 'rejected')
                rejected[tag] = f'it did not start {count} times: {reason}'[:220]
                state['rejected'] = rejected
                state['status'] = set_aside_status(tag)
            updates.save_state(folder, state)
            return aside
    return False


def set_aside_status(tag):
    return f'mpv build {tag} was set aside (it did not start); the installed mpv runs'


def refused_status(tag, why):
    """A build that is not the player's own (mpv_build.NotOwnBuild): never staged."""
    return f'mpv build {tag} was refused: {why}; the installed mpv runs'


# ------------------------------------------------------------------ what the user sees

@lru_cache(maxsize=8)
def _installed_build(folder):
    with suppress(OSError, ValueError, KeyError, TypeError):
        value = json.loads((Path(folder) / 'luxacris-install.json').read_text(encoding='utf-8'))['release']
        build(value)
        return value
    return None


@lru_cache(maxsize=1)
def _set_aside(installed):
    """(build, reason) of the newest build set aside that is newer than `installed`, or None:
    read once per process."""
    with suppress(OSError, ValueError, TypeError):
        rejected = _dict(updates.read_state(cache_root()), 'rejected')
        newer = sorted((tag for tag in rejected if re.fullmatch(BUILD, str(tag)) and build(tag) > build(installed)),
                       reverse=True)
        if newer:
            return newer[0], str(rejected[newer[0]])[:160]
    return None


def _why_installed(installed):
    """Why the installer's mpv runs although an update exists, '' when none does."""
    if _FALLBACK:
        later = 'set aside' if _FALLBACK.get('set_aside') else 'tried again at the next start'
        return f" · the security update {_FALLBACK['build']} did not start ({_FALLBACK['reason']}); {later}"
    if getattr(sys, 'frozen', False) and not off_reason() and enabled():
        aside = _set_aside(installed)
        if aside:
            return f' · the security update {aside[0]} was set aside: {aside[1]}'
        if _SELECT_ERROR and isinstance(_SELECT_ERROR[0], Refused):
            return f' · the security update {_SELECT_ERROR[0].build} was refused: {_SELECT_ERROR[0].problem}'
        if _SELECT_ERROR:
            return f' · the security update could not be read: {_SELECT_ERROR[0]}'
    return ''


def running_text(path):
    """'mpv build 20261015 (security update)' or 'mpv build 20260928 (installed)' for the mpv at
    `path`, with why the installed one runs when an update failed or was set aside; None for an
    mpv without a recorded build (LUXACRIS_MPV elsewhere, PATH). A source checkout's: checkout_text."""
    if not path:
        return None
    path = Path(path)
    if not getattr(sys, 'frozen', False):
        return checkout_text(path)
    if is_update(path):
        return f'mpv build {path.parent.name} (security update)'
    installed = _installed_build(str(path.parent))
    if installed is None:
        return None
    return f'mpv build {installed} (installed)' + _why_installed(installed)


def checkout_text(path):
    """A source checkout's mpv at `path` (config.executable: LUXACRIS_MPV, else checkout_mpv's own build): "mpv
    build 20261114 (this checkout's own build)" or "mpv build 20261114 (LUXACRIS_MPV)"; "mpv" alone for an mpv
    without a recorded build. Said once, at mpv's start (MpvBackend.mpv_text)."""
    from .config import CHECKOUT_MPV, ROOT
    path = Path(path)
    release = _installed_build.__wrapped__(str(path.parent))     # read again: a checkout's build is rebuilt
    named = f'mpv build {release}' if release else 'mpv'
    if os.environ.get('LUXACRIS_MPV'):
        return f'{named} (LUXACRIS_MPV)'
    own = ROOT / '.tools' / CHECKOUT_MPV / 'mpv.exe'
    if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(own)):
        return f"{named} (this checkout's own build)"
    return f'{named} ({path})'


def planned_text(root=None, folder=None):
    """Browser setup's line: the mpv the players start. An installed player's is read without selecting,
    hashing or holding any security update (this process is not a player): 'The players run mpv build
    20260928 (installed).', the security update that runs, or the one that runs from the next launch. A
    source checkout has no updates: its line names the mpv its players would start (checkout_text), its own
    build's files hashed once when the page opens, as a player checks them at start."""
    from .config import ROOT
    if root is None and not getattr(sys, 'frozen', False):
        from .config import MissingBuild, MissingOverride, mpv_path
        try:
            path = mpv_path()
        except MissingBuild as error:
            return str(error)       # no build, or a broken one: what the players will say, and how to get it
        except MissingOverride:
            return None             # LUXACRIS_MPV names no file: the players say so when they start
        return f'The players run {checkout_text(path)}.' if path else None
    root = ROOT if root is None else root
    installed = _installed_build(str(root / '.tools' / 'mpv'))
    if installed is None:
        return None
    text = f'The players run mpv build {installed} (installed).'
    if not getattr(sys, 'frozen', False) or off_reason() or not enabled():
        return text
    folder = cache_root() if folder is None else folder
    state = updates.read_state(folder)
    try:
        version = build_info(root)['version']
    except (OSError, ValueError, KeyError, TypeError):
        return text
    for key, when in (('pending', ' from the next launch'), ('active', '')):
        record = state.get(key)
        if usable(state, record, version) and validated_path(folder, record, installed, quick=True):
            return f"The players run mpv build {record['build']} (security update){when}."
    aside = _set_aside(installed)
    if aside:
        return text[:-1] + f'; the security update {aside[0]} was set aside: {aside[1]}.'
    return text


def overlay_line(path, said=None):
    """The I overlay's line ('mpv: build 20260928 (installed)'), or None. `said`: a source checkout's text as its
    backend said it at mpv's start (MpvBackend.mpv_text), read as it is rather than looked up again."""
    text = said or running_text(path)
    return 'mpv: ' + text.removeprefix('mpv ') if text else None


def status_text(state=None, now=None):
    """Browser setup ▸ More options: the last check, or why there is none."""
    reason = off_reason()
    if reason:
        return f'mpv security updates are off: {reason}.'
    if state is None:
        state = updates.read_state(cache_root())
    return updates.status_text(state, now, checking=CHECKING)


# ------------------------------------------------------------------ the check

def download(url, limit, manifest_url=None):
    """component_updates.fetch from the manifest's host and the archive hosts only."""
    return updates.fetch(url, limit, trusted=lambda address: trusted_archive(address, manifest_url))


def describe(error):
    """Short, user-facing reason for a deferred update (no file names)."""
    if isinstance(error, urllib.error.HTTPError):
        return f'the update server answered with HTTP {error.code}'
    if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)):
        return 'the update server or the mpv check timed out'
    if isinstance(error, (urllib.error.URLError, ConnectionError)):
        return 'the update server could not be reached (offline?)'
    if isinstance(error, ValueError):
        return updates.after_colon(error)[:220]
    return short(error)


def tar_exe():
    """Windows' own tar (libarchive), which reads 7z: never one found on PATH."""
    return Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'tar.exe'


def extract(archive, files, target):
    """Extract exactly `files` (archive path -> SHA-256) from the .zip or .7z `archive` into
    `target` and check each digest; ValueError when one is missing or differs."""
    unpack(archive, files, target)
    for name, digest in files.items():
        with (target / name).open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                raise ValueError(f'{name} does not match the signed manifest')


def unpack(archive, names, target):
    """Extract exactly `names` from the .zip or .7z `archive` into `target`; ValueError when one
    is missing. Their digests are extract's (and the signing script's) to check."""
    with open(archive, 'rb') as stream:
        magic = stream.read(6)
    target.mkdir(parents=True, exist_ok=True)
    if magic.startswith(ZIP):
        with zipfile.ZipFile(archive) as source:
            for name in names:
                try:
                    info = source.getinfo(name)
                except KeyError:
                    raise ValueError(f'The update archive has no {name}') from None
                if info.file_size > LIMIT:
                    raise ValueError('The update archive holds an unexpectedly large file')
                path = target / name
                if not path.resolve().is_relative_to(target.resolve()):
                    raise ValueError(f'The update archive has no {name}')   # nothing written outside
                path.parent.mkdir(parents=True, exist_ok=True)
                with source.open(info) as data, path.open('wb') as out:
                    shutil.copyfileobj(data, out)
    elif magic == SEVEN_ZIP:
        tar = tar_exe()
        if not tar.is_file():
            raise ValueError('Windows has no tar.exe to unpack the update')
        result = subprocess.run([str(tar), '-xf', str(archive), '-C', str(target), '--', *names],
                                capture_output=True, stdin=subprocess.DEVNULL, timeout=300,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            raise ValueError('The update archive could not be unpacked')
    else:
        raise ValueError('The update archive is neither a .zip nor a .7z')
    for name in names:
        path = target / name
        if not path.is_file() or not path.resolve().is_relative_to(target.resolve()):
            raise ValueError(f'The update archive has no {name}')


def smoke_arguments(folder):
    """mpv's options for the smoke test: gpu-next on the player's GPU API, software decoding and
    the shipped shaders (SMOKE_PLUGINS, the player's default presets) made into `folder`."""
    from . import gpu_api, plugin_shaders
    api = [arg for arg in gpu_api.arguments() if arg.startswith(('--gpu-api=', '--gpu-context='))]
    source = plugin_shaders.Source(*SMOKE_SIZE, 8)
    shaders = [str(plugin_shaders.shader_file(name, source, folder)) for name in SMOKE_PLUGINS]
    return ['--vo=gpu-next', *api, '--hwdec=no', '--ytdl=no', '--glsl-shaders=' + os.pathsep.join(shaders)]


def smoke_test(mpv, mpv_version, timeout=SMOKE_TIMEOUT):
    """Check a staged mpv without showing anything, at below-normal priority; ValueError with the
    reason when it fails."""
    from . import vulkan_loader
    path, last = os.environ.get('PATH'), list(vulkan_loader._LAST)
    try:
        return _smoke_test(mpv, mpv_version, timeout)
    finally:            # prepare() put the staged folder's loader on this process's PATH: the player's mpv
        if path is None:            # keeps its own (the staged folder is renamed or removed next)
            os.environ.pop('PATH', None)
        else:
            os.environ['PATH'] = path
        vulkan_loader._LAST[:] = last
        vulkan_loader._CHOSEN.pop(os.path.normcase(str(mpv)), None)


def _smoke_test(mpv, mpv_version, timeout):
    from . import mpv_probe, plugin_shaders
    from .vulkan_loader import prepare, problem
    prepare(mpv)            # its own Vulkan loader where Windows has none, as for the installed mpv
    if problem(mpv):        # Windows' loader is too old or damaged: no mpv starts, this one is not to blame
        raise ValueError(problem(mpv))
    check = subprocess.run([str(mpv), '--no-config', '--version'], capture_output=True, text=True,
                           encoding='utf-8', errors='replace', stdin=subprocess.DEVNULL, timeout=60,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    first = (check.stdout.splitlines() or [''])[0].split()
    if check.returncode or first[:2] != ['mpv', mpv_version]:
        raise ValueError('The mpv update does not report the signed version')
    with tempfile.TemporaryDirectory(prefix='luxacris-mpv-check-') as folder:
        folder = Path(folder)
        log = folder / 'mpv.log'
        result = mpv_probe.run(mpv, SMOKE_SOURCE, smoke_arguments(folder), size=SMOKE_SIZE, paused=False,
                               play=1.0, timeout=timeout, log_file=log, priority=BELOW_NORMAL)
        try:
            errors = [line for line in log.read_text(encoding='utf-8', errors='replace').splitlines()
                      if ERROR_LINE.match(line)]
        except OSError:
            errors = ['no log']
    if result.get('reason') == 'failed':
        raise ValueError('The mpv update could not start')
    if result.get('exit') != 0 or result.get('reason') not in ('played', 'end'):
        raise ValueError('The mpv update did not play its test clip')
    if errors:
        raise ValueError('The mpv update reported an error: ' + errors[0].split(']', 2)[-1].strip()[:160])
    passes = [str(p.get('desc') or '') for stage in ('fresh', 'redraw')
              for p in (result.get('vo-passes') or {}).get(stage) or []]
    missing = [plugin_shaders.LABELS[name] for name in SMOKE_PLUGINS
               if not any(plugin_shaders.is_pass(name, desc) for desc in passes)]
    if missing:
        raise ValueError(f"The mpv update did not run {', '.join(missing)}")
    return result


def installed_build(folder, state, bundled, version, keys=None, manifest_url=None):
    """The newest build this PC runs for this player version: the installer's, the active or the
    staged one."""
    return max([build(bundled)] + [build(state[key]['build']) for key in ('active', 'pending')
               if usable(state, state.get(key), version)
               and validated_path(folder, state[key], bundled, keys=keys, manifest_url=manifest_url)])


def prune(folder, state, bundled):
    """Remove all but the active, previous and staged builds newer than the installer's, and
    abandoned partial downloads. A build another running player still uses stays open there, so
    Windows refuses its deletion; it goes after that player exits."""
    keep = set()
    for key in ('active', 'previous', 'pending'):
        record = state.get(key)
        with suppress(KeyError, TypeError, ValueError):
            if build(record['build']) > build(bundled):
                keep.add(record['build'])
    mine = f'.{os.getpid()}.partial'
    for child in folder.iterdir():
        if not child.is_dir():
            continue
        if re.fullmatch(BUILD, child.name) and child.name in keep:
            continue
        if re.fullmatch(BUILD + r'(?:\.\d+\.partial)?', child.name) and not child.name.endswith(mine):
            shutil.rmtree(child, ignore_errors=True)


def check_for_update(folder, bundled, version, now=None, manifest_url=None, keys=None):
    """One check: claim it, fetch and verify the manifest, download, unpack, verify, smoke-test,
    then stage for the next start. Every failure leaves the working mpv in place."""
    now = time.time() if now is None else now
    manifest_url = MANIFEST_URL if manifest_url is None else manifest_url
    keys = PUBLIC_KEYS if keys is None else keys
    if off_reason(manifest_url, keys):
        return
    with updates.locked(folder):
        state = updates.read_state(folder)
        if not updates.due(state, now):
            return
        # Claim the check before any network work, so other instances skip it and an offline or
        # interrupted check retries after a day. The lock is not held while downloading.
        state.update(next_check=now + updates.RETRY, checking_since=now, status=CHECKING)
        updates.save_state(folder, state)
        current = installed_build(folder, state, bundled, version, keys, manifest_url)
        rejected = _dict(state, 'rejected')
        seen = state.get('sequence') if type(state.get('sequence')) is int else 0
        newest = newest_issued(state)
    partial = None
    accepted = None     # the manifest's sequence and issue date, kept once it passed every check
    try:
        tag = None
        try:
            envelope = download(manifest_url, MANIFEST_LIMIT, manifest_url)
            manifest = fresh(verified_manifest(envelope, keys, manifest_url), now, newest)
            tag = manifest['build']
            if manifest['sequence'] < seen:
                raise ValueError('The update manifest is older than one already seen')
            accepted = manifest['sequence'], manifest['issued']
            if tag in rejected:
                result = dict(status=set_aside_status(tag))
            elif build(tag) <= current:
                result = dict(status=UP_TO_DATE)
            elif not fits_app(manifest, version):
                result = dict(status=f'mpv build {tag} needs another version of the player; '
                                     'it comes with the installer')
            elif mpv_build.names_problem(manifest['files']):     # a stock build: nothing is downloaded
                raise mpv_build.NotOwnBuild(mpv_build.names_problem(manifest['files']))
            else:
                data, failure = None, ValueError('The update archive could not be downloaded')
                for url in manifest['urls']:        # in order: a mirror only when the first fails
                    try:
                        data = download(url, manifest['size'], manifest_url)
                        break
                    except (OSError, ValueError) as error:
                        failure = error
                if data is None:
                    raise failure
                if len(data) != manifest['size'] or hashlib.sha256(data).hexdigest() != manifest['sha256']:
                    raise ValueError('The download does not match the signed manifest')
                partial = folder / f'{tag}.{os.getpid()}.partial'
                shutil.rmtree(partial, ignore_errors=True)
                partial.mkdir(parents=True)
                archive = partial / 'download'
                archive.write_bytes(data)
                del data
                files = partial / 'files'
                extract(archive, manifest['files'], files)
                archive.unlink()
                mpv_build.own_build(files, manifest['files'], tag)     # before anything of it runs
                (files / SIGNED_NAME).write_bytes(envelope)
                smoke_test(files / 'mpv.exe', manifest['mpv_version'])
                result = dict(pending=record_of(manifest, version),
                              status=f'mpv build {tag} (security update) is ready for the next start of the player')
            result['next_check'] = now + updates.WEEK
        except mpv_build.NotOwnBuild as error:
            # Signed, but not the player's own build: refused, and checked again a week later.
            result = dict(status=refused_status(tag, error), next_check=now + updates.WEEK)
        except Exception as error:
            # Playback always keeps the mpv it has when offline or when anything fails.
            result = dict(status=f'Update deferred: {describe(error)}')
        with updates.locked(folder, wait=10):
            state = updates.read_state(folder)
            try:
                if 'pending' in result:
                    # Re-read: another start may have promoted or staged meanwhile.
                    if installed_build(folder, state, bundled, version, keys, manifest_url) >= build(tag):
                        result.pop('pending')
                        result['status'] = UP_TO_DATE
                    else:
                        target = folder / tag
                        shutil.rmtree(target, ignore_errors=True)
                        (partial / 'files').replace(target)
                        result['pending']['stamps'] = stamps(target, result['pending']['files'])
                        if validated_path(folder, result['pending'], bundled, keys=keys, manifest_url=manifest_url) is None:
                            raise ValueError('The staged mpv update changed on disk')
            except Exception as error:
                result = dict(status=f'Update deferred: {describe(error)}')
            state.pop('checking_since', None)
            if accepted is not None:
                # Kept even when the download or staging failed: the manifest itself passed. Another
                # player may have accepted a newer one meanwhile; the newest stays.
                sequence, issued = accepted
                if type(state.get('sequence')) is not int or state['sequence'] < sequence:
                    state['sequence'] = sequence
                if newest_issued(state) is None or newest_issued(state) < moment(issued):
                    state['issued'] = issued
            state.update(result, last_check=now)
            updates.save_state(folder, state)
            prune(folder, state, bundled)
    finally:
        if partial is not None:
            shutil.rmtree(partial, ignore_errors=True)


def start_optional_update(delay=START_DELAY, log=None):
    """At a player's launch (installed builds only): select this session's mpv, then check in the
    background after `delay` seconds. `log`: the player's log (its journal's info), which says why a
    check did not finish."""
    if not getattr(sys, 'frozen', False) or off_reason() or not enabled():
        return
    selected_mpv(final=False)   # promote a staged build now; never replace it mid-session

    def work():
        time.sleep(delay)
        try:
            from .config import ROOT
            info = build_info(ROOT)
            check_for_update(cache_root(), bundled_build(ROOT), info['version'])
        except Exception as error:      # a check must never stop the player: the log says why it ended
            if not updates.quiet(error):    # another player holding the lock is the one checking
                updates.say(log, updates.unfinished('mpv security update', error))
    threading.Thread(target=work, name='luxacris-mpv-update', daemon=True).start()
