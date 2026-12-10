# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Deno, the JavaScript runtime yt-dlp needs for some sites, downloaded when the user asks for it.

The player ships no Deno. Download Deno (the local player's yt-dlp page,
Browser setup; after a confirmation) fetches the Deno release this version of the player pins,
``DENO_VERSION``, from Deno's official GitHub release, into the user's
%LOCALAPPDATA%\\LuxAcris\\Updates\\deno\\<version>, next to the downloaded yt-dlp. Its record in the
updates state (``deno``) carries ``requested``.

What is verified: Deno publishes no signature for its release files, so the player pins the
SHA-256 of the release archive (``DENO_ZIP_SHA256``, the digest GitHub lists for the asset) and of
the ``deno.exe`` inside it (``DENO_EXE_SHA256``), the digests of the pinned release, checked against
GitHub's listing. The downloaded archive must have the first, the extracted ``deno.exe`` the
second, and ``deno --version`` must name the pinned version before the copy is used; every later
use checks the file's SHA-256 against its record again. Updates come with the player: a newer
player pins a newer Deno, and the downloaded copy (only it) is replaced by it, by the user's
Update Deno or, while the updates switch is on, a player's start (never a copy removed
before or while that update runs). Remove downloaded Deno (the local player's yt-dlp page, after a
confirmation) deletes the copy and its record.

mpv gets the downloaded copy's folder first on its PATH at its start (``ytdlp.deno_folder``); a copy
downloaded since, or updated with Update Deno, is named for each page to the yt-dlp the player downloaded
(``ytdlp.runtime_options``, ``ytdlp.names_runtime``), so the next page uses it; otherwise mpv's next start
does, as for a player's start-up update. Nothing stands in for a Deno that is not there.
"""
from contextlib import suppress
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import zipfile

from . import component_updates as updates

DENO_VERSION = '2.9.7'
DENO_ASSET = 'deno-x86_64-pc-windows-msvc.zip'
DENO_URL = f'https://github.com/denoland/deno/releases/download/v{DENO_VERSION}/{DENO_ASSET}'
DENO_ZIP_SHA256 = 'a0c3101b4158d1dfb7d6a78a7bf0f3de80c96bb423c152beec8beb22786f2238'
DENO_EXE_SHA256 = 'e020f3e232bd16e33768dee528e5983349c962952051ced0a5d58ad42f5d9b33'
ZIP_LIMIT = 160 * 1024 * 1024
EXE_LIMIT = 400 * 1024 * 1024
VERSION = r'\d+\.\d+\.\d+'
PENDING_STALE_S = 600          # a copy still being checked is newer (its check gives up after 60 s)
UP_TO_DATE = 'Deno is up to date'
NOTHING_TO_UPDATE = 'No downloaded Deno to update'
# Open handles of the Deno this process selected (as component_updates' _IN_USE).
_IN_USE = []
_SELECTED = {}


def version(value):
    if not re.fullmatch(VERSION, str(value)):
        raise ValueError(f'Not a Deno version: {value!r}')
    return tuple(int(part) for part in str(value).split('.'))


def folder_of(root):
    return root / 'deno'


def validated_path(root, record, hold=False):
    """The verified deno.exe of ``record`` (the user asked for it), or None."""
    try:
        if not isinstance(record, dict) or record.get('requested') is not True:
            return None
        tag = record['version']
        version(tag)
        expected = record['sha256']
        if not re.fullmatch('[0-9a-f]{64}', expected):
            return None
        path = folder_of(root) / tag / 'deno.exe'
        if not path.resolve().is_relative_to(root.resolve()):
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


def selected_deno():
    """The Deno the player downloaded at the user's request, or None: in an installed build only.
    A copy found stays this process's (held open), until the viewer's Download or Update Deno in any player or
    Browser setup (activate: component_updates.mark_chosen) makes the next look select again; none found is looked
    for again when the state file changed (another process may download it). A look with no Deno recorded also
    removes the copies left behind that nothing runs any more (_tidy)."""
    if not getattr(sys, 'frozen', False):
        return None
    try:
        root = updates.cache_root()
    except (OSError, ValueError):
        return None
    if _SELECTED.get('path'):
        # the mark read each time (the file's time and size can be a later write's too)
        if updates.chosen_mark(root, 'deno') in (None, _SELECTED.get('chosen')):
            return _SELECTED['path']
    stamp = (root, updates._state_stamp(root))
    if 'path' in _SELECTED and not _SELECTED.get('path') and _SELECTED.get('stamp') == stamp:
        return None
    try:
        return _take(root, stamp)
    except OSError:
        return _SELECTED.get('path')    # the state not readable now: no reading, the copy held stays; read again next


def _take(root, stamp):
    """This process's Deno, the one recorded in `root`'s state, kept for its session; with none recorded, the copies
    left behind go (_tidy). Raises OSError when the state cannot be read now: nothing changes then."""
    path = None
    if (root / 'state.json').is_file():
        record = updates.read_recorded(root).get('deno')
        found = validated_path(root, record, hold=True)
        path = str(found) if found else None
        if record is None:
            _tidy(root)
    _SELECTED.update(path=path, stamp=stamp, chosen=updates.chosen_mark(root, 'deno'))
    return path


selected_deno.cache_clear = _SELECTED.clear


def downloaded_version():
    """The version of the selected downloaded Deno, or ''."""
    path = selected_deno()
    return Path(path).parent.name if path else ''


def update_due():
    """True when the downloaded Deno is older than the one this player pins."""
    found = downloaded_version()
    try:
        return bool(found) and version(found) < version(DENO_VERSION)
    except ValueError:
        return False


def download(root=None, now=None, update=False):
    """Download the pinned Deno, verify it and record it as the user's (Download Deno, Update Deno).
    The result: {'status', and 'deno' (its record) when one was installed, or 'error' (the exception)
    when it was not; up to date: neither}. Never raises for a failed download: the status says why
    in plain words (component_updates.reason), and the copy in use (if any) stays. update: only a
    copy the player downloaded is replaced (a player's start): with none recorded, or
    one removed while the download ran, nothing is fetched or kept ({'status': NOTHING_TO_UPDATE}).
    One download at a time in a player (component_updates.turn): the start-up update waits for the user's
    to end; the user's, while another runs, says another update is running."""
    try:
        with updates.turn(_TURN, wait=update):
            return _download(root, now, update)
    except Exception as error:
        return {'status': f"Deno not downloaded: {updates.reason(error, 'Deno')}", 'error': error}


_TURN = threading.Lock()        # Deno's download in this process


def _download(root, now, update):
    import time
    root = updates.cache_root() if root is None else root
    now = time.time() if now is None else now
    folder = folder_of(root)
    candidate = None
    try:
        root.mkdir(parents=True, exist_ok=True)
        with updates.locked(root):
            current = validated_path(root, updates.read_recorded(root).get('deno'))
        if current is not None and version(current.parent.name) >= version(DENO_VERSION):
            return {'status': UP_TO_DATE}
        if current is None and update:
            return {'status': NOTHING_TO_UPDATE}
        data = updates.fetch(DENO_URL, ZIP_LIMIT)
        if hashlib.sha256(data).hexdigest() != DENO_ZIP_SHA256:
            raise ValueError("Deno's download does not match the checksum this player pins")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.getinfo('deno.exe')
            if info.file_size > EXE_LIMIT:
                raise ValueError('deno.exe is larger than expected')
            exe = archive.read(info)
        if hashlib.sha256(exe).hexdigest() != DENO_EXE_SHA256:
            raise ValueError("deno.exe does not match the checksum this player pins")
        target = folder / DENO_VERSION
        target.mkdir(parents=True, exist_ok=True)
        candidate = target / f'deno.{os.getpid()}.pending.exe'
        candidate.write_bytes(exe)
        check = subprocess.run([str(candidate), '--version'], capture_output=True, text=True, encoding='utf-8',
                               errors='replace', stdin=subprocess.DEVNULL, timeout=60,
                               creationflags=subprocess.CREATE_NO_WINDOW)
        first = (check.stdout or '').strip().splitlines()[:1]
        if check.returncode or not first or not first[0].startswith(f'deno {DENO_VERSION}'):
            raise ValueError('The downloaded Deno did not pass its startup check')
        record = {'version': DENO_VERSION, 'sha256': DENO_EXE_SHA256, 'staged': now, 'requested': True}
        with updates.locked(root, wait=10):
            state = updates.read_recorded(root)     # not readable: nothing written over it
            if update and not isinstance(state.get('deno'), dict):     # removed while it downloaded
                return {'status': NOTHING_TO_UPDATE}
            candidate.replace(target / 'deno.exe')
            state['deno'] = record
            updates.save_state(root, state)
            prune(root, keep=DENO_VERSION)
        return {'status': f'Deno {DENO_VERSION} is installed', 'deno': record}
    finally:
        if candidate is not None:
            with suppress(OSError):
                candidate.unlink()


def prune(root, keep):
    """Remove the downloaded Deno versions other than `keep` (one another running player uses stays until it
    exits; a version another player is downloading keeps its download, and so does the empty folder it has just
    made for it)."""
    import time
    folder = folder_of(root)
    if not folder.is_dir():
        return
    for child in folder.iterdir():
        if not child.is_dir():
            continue
        making, just_made = False, _just_made(child, time.time())     # before a deletion here dates the folder
        for partial in child.glob('deno.*pending.exe'):
            # Another player's download in progress is left alone: only one older than a download's timeout goes.
            with suppress(OSError):
                if time.time() - partial.stat().st_mtime > PENDING_STALE_S:
                    partial.unlink()
                else:
                    making = True
        if re.fullmatch(VERSION, child.name) and child.name != keep:
            if making:
                with suppress(OSError):
                    (child / 'deno.exe').unlink()
            elif just_made:
                continue                        # another player's download writes into it next
            else:
                shutil.rmtree(child, ignore_errors=True)


def _just_made(folder, now):
    """An empty folder younger than a download's timeout."""
    try:
        return not any(folder.iterdir()) and now - folder.stat().st_mtime <= PENDING_STALE_S
    except OSError:
        return False


def _tidy(root):
    """With no Deno recorded, the copies left behind (a removed one another player ran) go once nothing runs them.
    Skipped while another player holds the update lock: tried again when the state file changes."""
    if not any(child.is_dir() for child in folder_of(root).glob('*')):
        return
    with suppress(OSError):
        with updates.locked(root):
            if 'deno' not in updates.read_recorded(root):     # not readable: nothing pruned
                prune(root, keep='')


def _release(folder):
    """Let go of this process's open copies under `folder`; their paths."""
    held = []
    for stream in list(_IN_USE):
        if Path(stream.name).resolve().is_relative_to(folder.resolve()):
            held.append(Path(stream.name))
            stream.close()
            _IN_USE.remove(stream)
    return held


def remove(root):
    """Remove the Deno the player downloaded, with its record (Remove downloaded Deno, at the user's
    request); this process's own hold on it is let go first. A copy that cannot be deleted changes
    nothing: its record stays, this process holds it again, and the reason is returned
    (component_updates.IN_USE_ELSEWHERE when Windows refuses: another player, or a page that is
    opening, runs it; the file error's otherwise); '' when it is gone. The other versions go with it
    (one another running player uses stays until it exits); a download another player is making
    stays. yt-dlp's copy is not touched. Raises OSError (Busy too) when the folder cannot be used,
    also after the copy was deleted (its record then stays, and gives no Deno)."""
    why, held, touched = '', [], False
    folder = folder_of(root)
    if not (root / 'state.json').is_file() and not any(
            Path(stream.name).resolve().is_relative_to(folder.resolve()) for stream in _IN_USE):
        return ''                       # nothing recorded and nothing held: nothing to remove
    try:
        with updates.locked(root, wait=2):
            state = updates.read_recorded(root)
            touched = True              # Busy or no reading before this: nothing changed, this process keeps its copy
            held = _release(folder)
            record = state.get('deno')
            tag = record.get('version') if isinstance(record, dict) else None
            tag = tag if isinstance(tag, str) and re.fullmatch(VERSION, tag) else ''
            if tag:
                try:
                    (folder / tag / 'deno.exe').unlink(missing_ok=True)
                except PermissionError:
                    why = updates.IN_USE_ELSEWHERE      # running: Windows refuses
                except OSError as error:
                    why = updates.file_error(error)
            if why:
                for path in held:       # what this process ran stays its own, held again
                    with suppress(OSError):
                        _IN_USE.append(path.open('rb'))
            else:
                state.pop('deno', None)
                updates.save_state(root, state)
                prune(root, keep=tag)                   # no valid record (''): every version nothing runs
                if tag:
                    with suppress(OSError):
                        (folder / tag).rmdir()          # empty only: another player's download stays
    finally:
        if touched and (not why or not all(path.is_file() for path in held)):
            selected_deno.cache_clear()
    return why


def activate():
    """Choose the downloaded Deno again (after Download or Update Deno); the next page uses it where
    ytdlp.names_runtime allows (ytdlp.runtime_options), else mpv's next start, in every player
    (component_updates.mark_chosen). Raises OSError when the state cannot be read now: nothing is written, and this
    process keeps the Deno it has."""
    root = updates.cache_root()
    path = _take(root, (root, updates._state_stamp(root)))
    mark = updates.mark_chosen('deno') if path else None
    if mark is not None:
        _SELECTED['chosen'] = mark          # this process has it already
    return path
