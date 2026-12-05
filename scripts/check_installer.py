# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Install/uninstall a QA copy without altering the user's browser connections or file types.

Run with the development Python after building. Does not load any extensions.

--with-openwith registers the local player's "Open with" entries in HKCU and
removes them again. Windows itself may record the new handler under
HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\ApplicationAssociationToasts
("LuxAcris.LocalPlayer.Video_.mkv" = 0, ...) and show a one-time "new app" prompt;
those Windows-owned values are left in place, as for any uninstalled app.
"""
import argparse
import ctypes
from ctypes import wintypes
import filecmp
import hashlib
import io
import json
import os
from pathlib import Path, PureWindowsPath
import queue
import re
import shutil
import stat
import struct
import subprocess
import sys
import threading
import time
import winreg

ROOT = Path(__file__).resolve().parent.parent
QA = ROOT / '.cache/installer-qa'
TARGET = QA / 'Installed Lux Acris – test'
ORIGIN = 'chrome-extension://hngamgidfblpfhbdfbmfajahnjcmamhf/'
KEYS = [rf'Software\{vendor}\NativeMessagingHosts\com.luxacris.player'
        for vendor in (r'Microsoft\Edge', r'Google\Chrome', 'Mozilla')]
PROGID = 'LuxAcris.LocalPlayer.Video'
APPLICATION = r'Software\Classes\Applications\LuxAcris.exe'
CAPABILITIES = r'Software\LuxAcris\LocalPlayerCapabilities'
REGISTERED = 'Lux Acris'                # the .iss RegisteredName
# The installer's AppId: its uninstall key (Inno's {AppId}_is1).
APP_ID = re.search(r'^AppId=\{(\{[0-9A-F-]{36}\})$', (ROOT / 'installer/luxacris.iss').read_text(encoding='utf-8'),
                   re.M)[1]
# The installed list of files the next upgrade removes, and only these (installer/payload.iss, written by
# scripts/build_installer.py write_manifest): its name and its first line.
_PAYLOAD = (ROOT / 'installer/payload.iss').read_text(encoding='utf-8')
MANIFEST = re.search(r"^\s*PayloadManifest = '([^']+)';", _PAYLOAD, re.M)[1]
MANIFEST_HEADER = re.search(r"^\s*PayloadManifestHeader = '([^']+)';", _PAYLOAD, re.M)[1]
# Inno's own uninstaller files in the install folder, which no list names.
UNINSTALLER_FILE = re.compile(r'unins\d{3}\.(exe|dat|msg)', re.I)
# Files an earlier build installed and a newer one dropped: the check lists them in the installed manifest
# as that build would have, and the upgrade removes them, and DROPPED_FOLDER, which only they are in.
DROPPED_FOLDER = 'stale-qa'
DROPPED = ('_internal/stale-qa.dll', 'edge-extension/stale-qa.js', f'{DROPPED_FOLDER}/stale-qa.txt')
# A user's own file in a folder Setup installs into: listed nowhere, so the upgrade keeps it.
USERS_OWN = '_internal/my notes (qa).txt'
USERS_TEXT = 'my own notes'
# Inno's uninstaller hands over to a copy of itself in TEMP (_unins.tmp), which removes the rest of the
# folder and unins000.exe; the check waits this long for it, and anything else running from TEMP, to end.
UNINSTALL_WAIT = 120


def drop_backup(backup):
    """Delete a restored backup: renamed first, so a deletion that stops halfway never leaves a partial copy
    where a later run takes it for one left over."""
    trash = backup.with_name(backup.name + '.old')
    shutil.rmtree(trash, ignore_errors=True)
    backup.rename(trash)
    shutil.rmtree(trash, ignore_errors=True)


def _link(path):
    """A symbolic link or a junction (a mount point; Python 3.11 has no Path.is_junction): removed as itself, never
    walked into or written through."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == stat.IO_REPARSE_TAG_MOUNT_POINT


def restore_tree(backup, live):
    """Put the folder `live` back as `backup` holds it, file by file: what the check added goes, what it removed
    or changed comes back (times kept). A Lux Acris running meanwhile holds the yt-dlp and Deno it uses open,
    and nothing can delete or replace them: a held file that matches the backup stays as it is (its time too).
    A link inside `live` (symbolic or a junction) is removed as itself: nothing outside `live` is touched; `live`
    itself a link is refused, nothing changed. Raises OSError naming each path that could not be put back or read;
    everything else is restored."""
    if _link(live):
        raise OSError(f'{live} is a link, not the folder it was: remove the link, then run the check again')
    stuck = []

    def unreadable(root):               # a folder the walk cannot list is named, never skipped
        return lambda error: stuck.append(live / Path(error.filename).relative_to(root))
    if live.is_dir():
        walked = []
        for folder, folders, files in os.walk(live, onerror=unreadable(live)):
            here = Path(folder)
            links = [name for name in folders if _link(here / name)]
            folders[:] = [name for name in folders if name not in links]       # links are not walked into
            walked.append((here, files, folders, links))
        for here, files, folders, links in reversed(walked):                   # deepest first
            for path, remove in [(here / name, Path.unlink) for name in files if _link(here / name) or
                                 not (backup / (here / name).relative_to(live)).is_file()] + \
                                [(here / name, Path.rmdir) for name in links] + \
                                [(here / name, Path.rmdir) for name in folders
                                 if not (backup / (here / name).relative_to(live)).is_dir()]:
                try:
                    remove(path)
                except OSError:
                    stuck.append(path)
    for folder, folders, files in os.walk(backup, onerror=unreadable(backup)):
        here = Path(folder)
        into = live / here.relative_to(backup)
        try:
            if _link(into):             # a link that could not be removed: never written through
                raise OSError
            into.mkdir(parents=True, exist_ok=True)
        except OSError:
            stuck.append(into)
            folders[:] = []             # nothing is put under a folder that is not there
            continue
        for name in files:
            target = into / name
            try:
                if _link(target) or target.is_dir():        # never through a link, never into a folder
                    raise OSError
                if not (target.is_file() and filecmp.cmp(here / name, target, shallow=False)):
                    shutil.copy2(here / name, target)
            except OSError:
                stuck.append(target)
    if stuck:
        raise OSError(f'{live} is not as it was (a file in use?): '
                      + ', '.join(path.relative_to(live).as_posix() for path in dict.fromkeys(stuck)))  # each once


def put_back(backup, live):
    """`live` restored from `backup` (restore_tree), then the backup deleted. A restore that leaves a path out
    keeps the backup: the next check starts by putting it back."""
    restore_tree(backup, live)
    drop_backup(backup)


def registration_snapshot():
    result = []
    for name in KEYS:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, name) as key:
                result.append(winreg.QueryValueEx(key, ''))
        except FileNotFoundError:
            result.append(None)
    return result


def local_extensions():
    """The installer's single list of "Open with" extensions (installer/luxacris.iss)."""
    iss = (ROOT / 'installer/luxacris.iss').read_text(encoding='utf-8')
    return re.search(r'^#define LocalExts "([^"]+)"', iss, re.M)[1].split()


def value(path, name=''):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except FileNotFoundError:
        return None


def key_exists(path):
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, path).Close()
        return True
    except FileNotFoundError:
        return False


def association_snapshot():
    """Everything "Open with" may touch, plus what it must never change."""
    result = {'progid': key_exists(rf'Software\Classes\{PROGID}'), 'application': key_exists(APPLICATION),
              'capabilities': key_exists(CAPABILITIES),
              'registered': value(r'Software\RegisteredApplications', REGISTERED)}
    for ext in local_extensions():
        # Values only: uninstalling may delete an OpenWithProgids or .ext key
        # that was already empty (RegDeleteKeyIfEmpty), which changes nothing.
        result[ext] = (value(rf'Software\Classes\{ext}'), value(rf'Software\Classes\{ext}\OpenWithProgids', PROGID),
                       value(rf'Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\{ext}\UserChoice', 'ProgId'))
    return result


def assert_open_with(target, original):
    """Registered for this copy only as an extra choice: no default or UserChoice changed."""
    command = f'"{target / "LuxAcris.exe"}" "%1"'
    assert value(rf'Software\Classes\{PROGID}\shell\open\command') == command
    assert value(rf'{APPLICATION}\shell\open\command') == command
    assert value(APPLICATION, 'FriendlyAppName') == REGISTERED
    assert value(r'Software\RegisteredApplications', REGISTERED) == CAPABILITIES
    for ext in local_extensions():
        default, _, choice = original[ext]
        assert value(rf'Software\Classes\{ext}\OpenWithProgids', PROGID) == '', ext
        assert value(rf'{APPLICATION}\SupportedTypes', ext) == '', ext
        assert value(rf'{CAPABILITIES}\FileAssociations', ext) == PROGID, ext
        assert value(rf'Software\Classes\{ext}') == default, ext
        assert value(rf'Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\{ext}\UserChoice', 'ProgId') == choice, ext


def read_frame(stream):
    header = stream.read(4)
    if not header:
        return None
    size, = struct.unpack('<I', header)
    assert 0 < size < 65536
    return json.loads(stream.read(size))


def native_probe(target, online=False):
    process = subprocess.Popen([str(target / 'native-host.exe'), ORIGIN], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
    responses = queue.Queue()
    def reader():
        try:
            while (value := read_frame(process.stdout)) is not None:
                responses.put(value)
        except Exception as error:
            responses.put(error)
    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    number = 0
    def send(message):
        nonlocal number
        number += 1
        message['requestId'] = number
        body = json.dumps(message).encode()
        process.stdin.write(struct.pack('<I', len(body)) + body)
        process.stdin.flush()
        response = responses.get(timeout=20)
        assert isinstance(response, dict), response
        assert response['requestId'] == number, response
        return response
    try:
        for _ in range(3):
            assert not send({'action': 'invalid'})['ok']
            assert process.poll() is None
        assert not send({'action': 'status'})['ok']  # installed copy has its own IPC identity
        if online:
            assert send({'action': 'open', 'url': 'https://youtu.be/aqz-KE-bpKQ',
                         'paused': True, 'position': 30, 'speed': 1.5, 'mode': 'attached'})['ok']
            deadline = time.monotonic() + 65
            while time.monotonic() < deadline:
                state = send({'action': 'status'})
                if state.get('loaded') and not state.get('loading') and abs(state.get('position', 0) - 30) < .5:
                    break
                time.sleep(.3)
            assert state.get('loaded') and state['paused'] and state['speed'] == 1.5, state
            result = send({'action': 'release', 'video': 'aqz-KE-bpKQ'})
            assert result['ok'] and result['paused'], result
            return state
        return {'persistent_framing': True, 'isolated_ipc': True}
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        thread.join(timeout=2)


def _kernel32():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.K32EnumProcesses.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    return kernel


def _image(kernel, pid):
    """The process's executable (PROCESS_QUERY_LIMITED_INFORMATION), or None when it can't be read."""
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        path, length = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
        return Path(path.value) if kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(length)) else None
    finally:
        kernel.CloseHandle(handle)


def process_images():
    """The executables of the running processes this user may query."""
    kernel = _kernel32()
    size = 4096
    while True:
        pids, used = (wintypes.DWORD * size)(), wintypes.DWORD()
        if not kernel.K32EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(used)):
            raise ctypes.WinError(ctypes.get_last_error())
        if used.value < ctypes.sizeof(pids):
            break
        size *= 2
    images = (_image(kernel, pid) for pid in pids[:used.value // ctypes.sizeof(wintypes.DWORD)])
    return [image for image in images if image is not None]


def processes_in(folder, images=process_images):
    """The running processes whose executable is inside `folder`."""
    folders = {Path(folder).absolute(), Path(folder).resolve()}
    return [image for image in images() if any(image.is_relative_to(each) for each in folders)]


def wait_for_uninstaller(temp, timeout=UNINSTALL_WAIT, running=processes_in, clock=time.monotonic, sleep=time.sleep):
    """Wait until no process runs from `temp` (the uninstaller's second phase, _unins.tmp, which removes the
    rest of the install folder and unins000.exe after the first phase has returned; or a Setup a timed-out
    install left), at most `timeout` seconds. The processes still running then: none when it ended."""
    deadline = clock() + timeout
    while (left := running(temp)) and clock() < deadline:
        sleep(.2)
    return left


def entries(folder):
    """Every file and folder inside `folder`, relative, with forward slashes ([] when it is gone)."""
    folder = Path(folder)
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob('*')) if folder.exists() else []


def installed_manifest(target):
    """The files the install in `target` listed for the next upgrade's clean-up, as written (Windows separators)."""
    lines = (Path(target) / MANIFEST).read_text(encoding='utf-8-sig').splitlines()
    assert lines and lines[0] == MANIFEST_HEADER, f'{MANIFEST} in {target} does not start with its header'
    return [line for line in lines[1:] if line]


def list_as_installed(target, files):
    """Add `files` (relative to `target`) to its installed manifest, as an earlier build that installed them
    would have listed them: the same header, encoding (UTF-8 with a BOM), separators and line ends."""
    names = [*installed_manifest(target), *(str(PureWindowsPath(name)) for name in files)]
    (Path(target) / MANIFEST).write_text('\n'.join([MANIFEST_HEADER, *names]) + '\n', encoding='utf-8-sig',
                                         newline='\r\n')


def manifest_mismatch(target):
    """(installed files the manifest doesn't list, listed files that are missing), compared as Windows does
    (any case). The manifest itself and Inno's uninstaller files are not listed."""
    target = Path(target)
    present = {str(PureWindowsPath(path.relative_to(target))).lower(): path.relative_to(target).as_posix()
               for path in target.rglob('*') if path.is_file()}
    present.pop(MANIFEST.lower(), None)
    listed = {name.lower(): name for name in installed_manifest(target)}
    unlisted = sorted(name for key, name in present.items()
                      if key not in listed and not UNINSTALLER_FILE.fullmatch(key))
    return unlisted, sorted(name for key, name in listed.items() if key not in present)


def plant(target, files, text='stale'):
    for name in files:
        (Path(target) / name).parent.mkdir(parents=True, exist_ok=True)
        (Path(target) / name).write_text(text, encoding='utf-8')


def remove_planted(target):
    """Remove what the check put in `target` itself (DROPPED, if the upgrade kept them, and USERS_OWN), so the
    uninstall can remove the folder. The names it removed."""
    removed = []
    for name in (*DROPPED, USERS_OWN):
        if (Path(target) / name).is_file():
            (Path(target) / name).unlink()
            removed.append(name)
    try:
        (Path(target) / DROPPED_FOLDER).rmdir()
    except OSError:
        pass                    # gone, as it should be, or holding something not planted (reported)
    return removed


def clear_install_folder(target):
    """The first install is into a folder Setup creates: Inno removes the install folder at the uninstall only
    when Setup created it, and the end requires it gone. An empty one (the check's own, in the QA folder) is
    removed; one that holds anything an earlier check left stops the check, naming it."""
    if left := entries(target):
        raise RuntimeError(f'{target} still holds {len(left)} files and folders from an earlier check '
                           f'({", ".join(left[:5])}): uninstall that copy or remove what is left, then run it again.')
    if Path(target).is_dir():
        Path(target).rmdir()


def uninstall_qa(target, temp, log, report, run=subprocess.run, wait=wait_for_uninstaller):
    """Uninstall the QA copy in `target` and record how it went in `report`; never raises. The check's own
    files go first, so that the uninstall can remove the folder. Then it waits for every process running from
    `temp` (the QA folder's TEMP: the uninstaller's second phase, which removes the rest after the first phase
    has returned, or a Setup a timed-out install left), also when there was nothing to uninstall.
    `uninstalled`: the uninstaller ended with 0 (or there was none), nothing runs from `temp`, the folder is
    gone, and no step failed (`uninstall_errors`)."""
    errors = report.setdefault('uninstall_errors', [])

    def step(name, action):
        try:
            return action()
        except Exception as error:
            errors.append(f'{name}: {error!r}')
            return None

    def uninstaller():
        try:
            return run([str(target / 'unins000.exe'), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART',
                        f'/LOG={log}'], timeout=120).returncode
        except subprocess.TimeoutExpired:
            return 'timeout'
    report['planted_removed_before_uninstall'] = step('removing the planted files', lambda: remove_planted(target))
    if step('finding the uninstaller', (target / 'unins000.exe').is_file):
        report['uninstall_exit'] = step('the uninstaller', uninstaller)
    running = step('waiting for the processes from TEMP', lambda: wait(temp))
    report['still_running_from_temp'] = None if running is None else [str(path) for path in running]
    report['left_after_uninstall'] = step('listing the install folder', lambda: entries(target))
    gone = step('checking the install folder', lambda: not target.exists())
    report['uninstalled'] = (report.get('uninstall_exit', 0) == 0 and running == [] and gone is True
                             and not errors)
    return report['uninstalled']


def finish(report, uninstall, snapshots, restores, write):
    """The check's end, whatever happened before it: `uninstall(report)`, `snapshots()` into the report, every
    restore (`(name, action)`), then `write(report)`. Each runs even when one before it failed; the failures
    are in `end_errors`."""
    errors = report.setdefault('end_errors', [])

    def guarded(name, action):
        try:
            action()
        except Exception as error:
            errors.append(f'{name}: {error!r}')
    guarded('uninstall', lambda: uninstall(report))
    guarded('snapshots', lambda: report.update(snapshots()))
    for name, action in restores:
        guarded(name, action)
    try:
        write(report)
    except Exception as error:
        # Never in place of the check's own failure: recorded, and the report printed instead.
        errors.append(f'report: {error!r}')
        print(json.dumps(report, indent=2, default=str), file=sys.stderr)


# Windows' own error boxes (a missing DLL, a crash's "stopped working") off for this script and every
# process it starts, which inherit the mode: a failure is an exit status, never a box on the desktop
# (SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX, as luxacris.offscreen).
SYSTEM_ERROR_BOXES_OFF = 0x0001 | 0x0002 | 0x8000
# The package check ends itself by its watchdog (luxacris.package_check.WATCHDOG_S, 150 s) and writes why.
PACKAGE_CHECK_TIMEOUT = 180


def quiet_system_errors():
    kernel32 = ctypes.WinDLL('kernel32')
    return kernel32.SetErrorMode(kernel32.GetErrorMode() | SYSTEM_ERROR_BOXES_OFF)


def unattended(command, report=None, **kw):
    """Run an installed launcher or core in its check mode (no window, no box: app_launcher.cs Unattended),
    its stderr and its report (`report`, when written) in the error when it fails."""
    done = subprocess.run(command, capture_output=True, text=True, errors='replace',
                          creationflags=subprocess.CREATE_NO_WINDOW, **kw)
    if done.returncode != 0:
        written = Path(report).read_text(encoding='utf-8', errors='replace')[-8000:] \
            if report and Path(report).is_file() else None
        raise AssertionError((command[0], done.returncode, done.stderr[-4000:], written))
    return done


def qa_environment(qa, environ=None):
    """`environ` (default: this process's) with the players' per-user state in the QA folder: the display
    and HDR markers (a check never undoes or redoes a real display or HDR change from the user's markers),
    the logs (the launchers' startup errors, the Playback log, the overlay log), Fit to this GPU's cache, and
    TEMP (%TEMP%\\LuxAcris: the shader texts, mpv's compiled programs, Your shaders' files). LOCALAPPDATA
    stays: the uninstaller removes the real %LOCALAPPDATA%\\LuxAcris\\Updates, which main() keeps a copy
    of and puts back (put_back). Made: the temporary folder."""
    temp = qa / 'temp'
    temp.mkdir(parents=True, exist_ok=True)
    return {**(os.environ if environ is None else environ),
            'LUXACRIS_DISPLAY_MARKER': str(qa / 'display-restore.json'),
            'LUXACRIS_HDR_MARKER': str(qa / 'hdr-restore.json'), 'LUXACRIS_LOG_DIR': str(qa / 'logs'),
            'LUXACRIS_OVERLAY_LOG': str(qa / 'logs' / 'overlay.log'),
            'LUXACRIS_GPU_FIT_CACHE': str(qa / 'gpu-fit.json'), 'TEMP': str(temp), 'TMP': str(temp)}


def main():
    if sys.flags.optimize:
        raise SystemExit('check_installer.py checks with assert, which python -O leaves out: run it without -O')
    quiet_system_errors()
    parser = argparse.ArgumentParser()
    parser.add_argument('installer', type=Path)
    parser.add_argument('--online', action='store_true')
    parser.add_argument('--with-openwith', action='store_true',
                        help='Also install with the local player\'s "Open with" task (per-user registry), '
                             'then check that deselecting it and uninstalling remove it again')
    args = parser.parse_args()
    # Never overwrite a user's real installed copy / uninstall registration.
    uninstall_key = rf'Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1'
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, uninstall_key) as key:
            existing = winreg.QueryValueEx(key, 'InstallLocation')[0]
        if Path(existing).resolve() != TARGET.resolve():
            raise RuntimeError(f'Lux Acris is already installed at {existing}; use a clean test account.')
    except FileNotFoundError:
        pass
    assert TARGET.resolve().is_relative_to(QA.resolve())
    clear_install_folder(TARGET)
    QA.mkdir(parents=True, exist_ok=True)
    # Every player, launcher and native host it starts inherits these.
    os.environ.update(qa_environment(QA))
    original = registration_snapshot()
    associations = association_snapshot()
    assert not associations['progid'], 'Lux Acris "Open with" is already registered; use a clean test account.'
    installer = args.installer.resolve()
    report = {'installer': str(installer), 'sha256': hashlib.sha256(installer.read_bytes()).hexdigest(), 'ok': False}
    # Settings saved on a real normal exit are restored after the online probe.
    from PySide6.QtCore import QSettings
    settings = QSettings('LuxAcris', 'BrowserPlayer')
    saved = {key: settings.value(key) for key in settings.allKeys()}
    # Uninstalling removes the shared extractor update cache; keep the developer's.
    updates = Path(os.environ['LOCALAPPDATA']) / 'LuxAcris' / 'Updates'
    updates_backup = QA / 'updates-backup'
    if updates_backup.is_dir():         # an earlier run stopped before it restored the developer's cache
        put_back(updates_backup, updates)
    if updates.is_dir():
        # Made beside it and renamed when whole: a copy that stops halfway is never taken for a backup.
        making = updates_backup.with_name(updates_backup.name + '.new')
        shutil.rmtree(making, ignore_errors=True)
        shutil.copytree(updates, making)
        making.rename(updates_backup)
    def install(log, tasks=''):
        subprocess.run([str(installer), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/NOICONS',
                        f'/TASKS={tasks}', f'/DIR={TARGET}', f'/LOG={QA / log}'], check=True, timeout=120)
    try:
        install('install.log')
        assert registration_snapshot() == original
        assert association_snapshot() == associations, 'Installed "Open with" without its task'
        assert (TARGET / 'LuxAcris.exe').is_file(), 'Missing the local player launcher'
        # The install lists exactly the files it put there, for the next upgrade's clean-up.
        unlisted, missing = manifest_mismatch(TARGET)
        assert not unlisted and not missing, (f'{MANIFEST} does not match the installed files', unlisted, missing)
        clean = {**os.environ, 'PATH': os.pathsep.join([os.path.join(os.environ['SystemRoot'], 'System32'), os.environ['SystemRoot']])}
        unattended([str(TARGET / 'luxacris-core.exe'), '--package-check', str(QA / 'installed-report.json')],
                   report=QA / 'installed-report.json', env=clean, timeout=PACKAGE_CHECK_TIMEOUT)
        report['package'] = json.loads((QA / 'installed-report.json').read_text(encoding='utf-8'))
        assert report['package']['ok'] and 'local player' in report['package']['checks'], report['package']
        for browser in ('edge', 'chrome'):
            manifest = json.loads((TARGET / f'{browser}-native-host.json').read_text(encoding='utf-8'))
            assert manifest['allowed_origins'] == [ORIGIN]
            assert (TARGET / manifest['path']).is_file()
        report['native_bridge'] = native_probe(TARGET, online=args.online)
        # The upgrade removes the files the earlier install listed (here also files a newer build dropped)
        # and keeps a user's own files: both planted, only the dropped ones listed.
        plant(TARGET, DROPPED)
        list_as_installed(TARGET, DROPPED)
        plant(TARGET, [USERS_OWN], USERS_TEXT)
        # Reinstall while the player is hidden after returning to YouTube. The
        # installer must close it itself before replacing its executable/DLLs.
        install('upgrade.log')
        report['upgraded'] = True
        kept = [name for name in (*DROPPED, DROPPED_FOLDER) if (TARGET / name).exists()]
        assert not kept, ('The upgrade kept files the earlier install listed', kept)
        assert (TARGET / USERS_OWN).is_file() and (TARGET / USERS_OWN).read_text(encoding='utf-8') == USERS_TEXT, \
            "The upgrade removed or changed a user's own file"
        assert registration_snapshot() == original
        assert association_snapshot() == associations
        report['after_upgrade'] = native_probe(TARGET, online=args.online)
        # Test the GUI launcher path as well as the direct frozen core.
        unattended([str(TARGET / 'LuxAcris-Browser.exe'), '--package-check', str(QA / 'launcher-report.json')],
                   report=QA / 'launcher-report.json', env=clean, timeout=PACKAGE_CHECK_TIMEOUT)
        launched = json.loads((QA / 'launcher-report.json').read_text(encoding='utf-8'))
        assert 'local player' in launched.get('checks', []), launched
        report['gui_launcher'] = launched['ok']
        # The local player's launcher reaches this core's local mode
        # (LuxAcris.exe -> luxacris-core.exe --local), started from another folder.
        caller = QA / 'caller & folder'
        caller.mkdir(exist_ok=True)
        unattended([str(TARGET / 'LuxAcris.exe'), '--self-check', str(QA / 'local-report.json')],
                   report=QA / 'local-report.json', cwd=caller, env=clean, timeout=90)
        local = json.loads((QA / 'local-report.json').read_text(encoding='utf-8'))
        assert local['ok'] and local['mode'] == 'local' and local['frozen'], local
        assert Path(local['launch_cwd']).resolve() == caller.resolve(), local
        report['local_launcher'] = local
        # GUI subsystem, no UI for --shutdown.
        subprocess.run([str(TARGET / 'LuxAcris.exe'), '--shutdown'], check=True, timeout=60)
        if args.with_openwith:
            install('openwith.log', 'openwith')
            assert_open_with(TARGET, associations)
            # Deselected on upgrade: removed again (ssPostInstall).
            install('openwith-off.log')
            assert association_snapshot() == associations, 'Deselecting "Open with" kept its registration'
            # Uninstalling removes it as well (usUninstall, checked below).
            install('openwith-again.log', 'openwith')
            assert_open_with(TARGET, associations)
            report['open_with'] = True
        report['ok'] = True
    finally:
        def snapshots():
            return {'browser_connections_preserved': registration_snapshot() == original,
                    'file_associations_restored': association_snapshot() == associations}

        def restore_settings():
            settings.clear()
            for key, value in saved.items():
                settings.setValue(key, value)
            settings.sync()

        def restore_updates():
            if updates_backup.is_dir():
                put_back(updates_backup, updates)   # restored: a later run must not take this copy for one left over
        finish(report, lambda report: uninstall_qa(TARGET, QA / 'temp', QA / 'uninstall.log', report), snapshots,
               [('settings', restore_settings), ('updates', restore_updates)],
               lambda report: (QA / 'installer-report.json').write_text(json.dumps(report, indent=2), encoding='utf-8'))
    assert report.get('uninstalled') and report.get('browser_connections_preserved'), report
    assert report.get('file_associations_restored') and not report['end_errors'], report
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
