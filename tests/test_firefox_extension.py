# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Lux Acris for the browser in Firefox: the package scripts/build_firefox_extension.py makes from edge-extension/,
the native host's check of who started it, and the registration.

With LUXACRIS_INTEGRATION=1 a real headless Firefox (its own profile, never a window) installs the package, opens
its popup and talks to the native host through a registration the test makes and takes back. With
LUXACRIS_HIDDEN_DESKTOP_TESTS=1 a windowed Firefox, which has WebGPU, runs on a hidden desktop (its window never
reaches the user's): picture processing stays off there with its reason, because Firefox says nothing of a video's
colours (docs/dev/browser-processing.md).
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.parse
import uuid
import zipfile

import pytest

from conftest import ON_HIDDEN_DESKTOP
# tests/golden_frames.py, imported while pytest has tests/ first on sys.path: build_firefox_extension puts
# scripts/ first, and a bare import after it loads scripts/golden_frames.py under that name
import golden_frames as gf
import headless_browser as hb
from luxacris import app_ids, native_host
from scripts import build_firefox_extension as bfe

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'edge-extension'
ADDON = app_ids.FIREFOX_ADDON_ID
ORIGIN = 'chrome-extension://hngamgidfblpfhbdfbmfajahnjcmamhf/'
HIDDEN_DESKTOP = os.environ.get('LUXACRIS_HIDDEN_DESKTOP_TESTS') == '1'
FIREFOX = hb.firefox_copy.installed()       # the tests' copy is made from it when a test starts a Firefox
COLOURS_UNKNOWN = 'Off · the browser does not say whether this video is HDR'


# -- the package -------------------------------------------------------------------------------------------------

def test_the_firefox_manifest_differs_only_where_firefox_needs_it():
    edge = json.loads((SOURCE / 'manifest.json').read_text(encoding='utf-8'))
    firefox = bfe.firefox_manifest(edge)
    assert 'key' not in firefox
    # Firefox runs the service worker's scripts as background scripts, in the order background.js imports them.
    imported = re.search(r'importScripts\(([^)]*)\)', (SOURCE / 'background.js').read_text(encoding='utf-8')).group(1)
    assert firefox['background'] == {'scripts': [*re.findall(r'"([^"]+)"', imported), 'background.js']}
    assert all((SOURCE / s).is_file() for s in firefox['background']['scripts'])
    assert firefox['browser_specific_settings'] == {'gecko': {
        'id': ADDON, 'strict_min_version': '140.0',
        'update_url': 'https://github.com/luxacris/luxacris/releases/latest/download/firefox-updates.json',
        'data_collection_permissions': {'required': ['browsingActivity', 'websiteActivity'],
                                        'optional': ['authenticationInfo', 'websiteContent']}}}
    assert all('use_dynamic_url' not in e for e in firefox['web_accessible_resources'])
    # Processing stays off in Firefox, so its description names only what runs there.
    assert edge['description'].startswith('Play YouTube videos in the desktop player.')
    assert firefox['description'] == 'Play YouTube videos in the desktop player. For Firefox.'
    assert 'optional_host_permissions' not in firefox
    # Nor its offscreen document and sandboxed page (the read of another site's subtitle style sheet).
    assert 'sandbox' not in firefox
    changed = {'key', 'background', 'browser_specific_settings', 'web_accessible_resources', 'description',
               'optional_host_permissions', 'permissions', 'sandbox'}
    assert set(edge['permissions']) - set(firefox['permissions']) == {'scripting', 'offscreen'}
    assert {k: v for k, v in firefox.items() if k not in changed} == {k: v for k, v in edge.items() if k not in changed}
    assert [{k: v for k, v in e.items() if k != 'use_dynamic_url'} for e in edge['web_accessible_resources']] \
        == firefox['web_accessible_resources']


def test_the_package_holds_the_extension_s_files_and_is_the_same_each_build(tmp_path):
    folder, package = bfe.build(tmp_path / 'a' / 'firefox-extension')
    _, again = bfe.build(tmp_path / 'b' / 'firefox-extension')
    assert package.read_bytes() == again.read_bytes()
    source = sorted(p.relative_to(SOURCE).as_posix() for p in SOURCE.rglob('*') if p.is_file())
    texts = bfe.extension_licences.TEXTS             # the licence texts the extension carries in its folder
    assert not set(texts) & set(source)
    with zipfile.ZipFile(package) as z:
        assert sorted(z.namelist()) == sorted([*(n for n in source if not n.startswith('processing/')), *texts])
        for name in z.namelist():
            expected = (folder / name).read_bytes()
            assert z.read(name) == expected, name
            if name in texts:
                assert expected == (ROOT / texts[name]).read_bytes(), name
            elif name != 'manifest.json':
                assert expected == (SOURCE / name).read_bytes(), name
        manifest = json.loads(z.read('manifest.json'))
    assert manifest == bfe.firefox_manifest(json.loads((SOURCE / 'manifest.json').read_text(encoding='utf-8')))
    assert not list(package.parent.glob('*.tmp'))


def test_the_build_stops_on_a_background_it_cannot_read(tmp_path):
    (tmp_path / 'background.js').write_text('importScripts("a.js");\nimportScripts("b.js");\n', encoding='utf-8')
    with pytest.raises(ValueError, match='one importScripts'):
        bfe.background_scripts(tmp_path)
    (tmp_path / 'background.js').write_text('importScripts("a.js");\n', encoding='utf-8')
    with pytest.raises(ValueError, match='service worker'):
        bfe.firefox_manifest({'background': {'scripts': ['x.js']}, 'description': 'x'}, tmp_path)


def release_repo(tmp_path):
    import shutil
    from scripts import build_installer as bi
    # Also runs in an exported source tree, where there is no repository to read.
    repo = tmp_path / 'repo'
    repo.mkdir()
    for folder in ('edge-extension', 'LICENSES'):
        shutil.copytree(ROOT / folder, repo / folder)
    for name in ('NOTICE', 'scripts/build_firefox_extension.py', 'scripts/extension_licences.py', 'scripts/extension_package.py',
                 'luxacris/__init__.py', 'luxacris/app_ids.py', 'luxacris/atomic_file.py'):
        (repo / name).parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / name, repo / name)
    css = repo / 'edge-extension/processing/site-defaults.css'
    css.write_text('body { color: white; }', encoding='utf-8')
    popup = repo / 'edge-extension/popup.html'
    popup.write_text(popup.read_text(encoding='utf-8').replace('<style>', '<link rel="stylesheet" href="processing/site-defaults.css"><style>'), encoding='utf-8')
    version = json.loads((repo / 'edge-extension/manifest.json').read_bytes())['version']
    (repo / 'CHANGELOG.md').write_text(f'## {version} (2026-12-05)\n\nTest release.\n')
    (repo / 'pyproject.toml').write_text(f'[project]\nversion = "{version}"\n')
    for args in (['init', '-q'], ['add', '.'],
                 ['-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'extension']):
        bi._git(repo, *args)
    return repo, version


def test_submission_sources_rebuild_the_same_xpi_without_inactive_picture_code(tmp_path):
    repo, version = release_repo(tmp_path)
    (repo / 'edge-extension/secret.key').write_text('untracked')
    package, sources = bfe.submission(repo, 'HEAD', version, tmp_path / 'upload')
    with zipfile.ZipFile(package) as xpi, zipfile.ZipFile(sources) as inputs:
        assert 'processing/site-defaults.css' in xpi.namelist() and 'edge-extension/processing/site-defaults.css' in inputs.namelist()
        assert {n for n in xpi.namelist() if n.startswith('processing/')} == {'processing/site-defaults.css'}
        assert b'\r' not in xpi.read('manifest.json')
        assert xpi.read('background.js') == inputs.read('edge-extension/background.js')
        assert not any(n.endswith(('secret.key', '/deband.js')) for n in [*xpi.namelist(), *inputs.namelist()])
        inputs.extractall(tmp_path / 'rebuild')
    subprocess.run([sys.executable, '-I', '-S', 'scripts/build_firefox_extension.py'], cwd=tmp_path / 'rebuild',
                   check=True, capture_output=True, timeout=30)
    assert package.read_bytes() == (tmp_path / 'rebuild/build/firefox-extension.xpi').read_bytes()


@pytest.mark.parametrize(('field', 'value', 'error'), [
    ('name', '', 'name'), ('manifest_version', 2, 'Manifest V3'), ('version', '1.02', 'version'),
    ('content_scripts', [{'js': ['missing.js']}], 'missing file'),
])
def test_submission_rejects_an_invalid_manifest(tmp_path, field, value, error):
    import shutil
    source = tmp_path / 'source'
    shutil.copytree(SOURCE, source)
    manifest = source / 'manifest.json'
    manifest.write_text(json.dumps({**json.loads(manifest.read_bytes()), field: value}), encoding='utf-8')
    with pytest.raises(ValueError, match=error):
        bfe.build(tmp_path / 'out', source)


def test_a_file_of_the_extension_s_own_where_a_licence_text_goes_stops_the_build(tmp_path):
    """A text would replace it (in any case: Windows ignores it): nothing is built."""
    import shutil
    source = tmp_path / 'source'
    shutil.copytree(SOURCE, source)
    (source / 'Notice').write_text('its own', encoding='utf-8')
    out = tmp_path / 'firefox-extension'
    with pytest.raises(ValueError, match=r"files of its own at \['Notice'\]"):
        bfe.build(out, source)
    assert not out.exists() and not list(tmp_path.glob('*.xpi'))


def test_the_build_replaces_only_a_folder_it_made(tmp_path):
    """An existing --out is replaced only when it is an earlier Firefox build (its manifest names our add-on) or
    empty; the source, a folder holding it and a .xpi name are refused before anything is touched."""
    folder, _ = bfe.build(tmp_path / 'firefox-extension')
    (folder / 'old.txt').write_text('from an earlier build', encoding='utf-8')
    bfe.build(folder)
    assert not (folder / 'old.txt').exists()
    (tmp_path / 'empty').mkdir()
    bfe.build(tmp_path / 'empty')
    mine = tmp_path / 'mine'
    (mine / 'sub').mkdir(parents=True)
    (mine / 'notes.txt').write_text('keep', encoding='utf-8')
    source = tmp_path / 'source'
    import shutil
    shutil.copytree(SOURCE, source)
    for out, why in ((mine, 'not a Firefox build'), (source, 'source'), (tmp_path, 'source'),
                     (source / 'inner', 'source'), (tmp_path / 'x.xpi', r'\.xpi')):
        with pytest.raises(ValueError, match=why):
            bfe.build(out, source)
    assert (mine / 'notes.txt').read_text(encoding='utf-8') == 'keep' and (mine / 'sub').is_dir()
    assert sorted(p.relative_to(source) for p in source.rglob('*')) == \
        sorted(p.relative_to(SOURCE) for p in SOURCE.rglob('*'))
    assert not list(tmp_path.glob('x.xpi*'))


def test_an_interrupted_build_does_not_block_the_next_and_a_foreign_package_is_kept(tmp_path):
    out = tmp_path / 'firefox-extension'
    folder, package = bfe.build(out)
    # Stopped while the staging folder was made: its manifest is written first, so the next build takes it back.
    staging = tmp_path / 'firefox-extension.building'
    staging.mkdir()
    (staging / 'manifest.json').write_bytes((folder / 'manifest.json').read_bytes())
    (staging / 'half.js').write_text('', encoding='utf-8')
    bfe.build(out)
    assert not staging.exists() and not (folder / 'half.js').exists() and (folder / 'manifest.json').is_file()
    # Stopped while the old folder was removed (a file held open): its manifest goes last, so it is still ours.
    real = bfe.remove_build
    def stopped(target):
        (target / 'shared.js').unlink()
        raise PermissionError('held open')
    bfe.remove_build = stopped
    try:
        with pytest.raises(PermissionError):
            bfe.build(out)
    finally:
        bfe.remove_build = real
    assert (folder / 'manifest.json').is_file() and not (folder / 'shared.js').exists()
    bfe.build(out)
    assert (folder / 'shared.js').is_file() and not staging.exists()
    with open(folder / 'shared.js', 'rb'):
        # A file held open: the removal stops before the manifest, and the next build takes the folder back.
        try:
            bfe.remove_build(folder)
        except PermissionError:
            assert (folder / 'manifest.json').is_file()
    bfe.build(out)
    assert (folder / 'shared.js').is_file() and (folder / 'manifest.json').is_file()
    # A package of ours is replaced; another file of that name is not, and nothing is written then.
    package.write_bytes(b'not ours')
    before = sorted(p.name for p in tmp_path.iterdir())
    with pytest.raises(ValueError, match='not a package of this extension'):
        bfe.build(out)
    assert package.read_bytes() == b'not ours' and sorted(p.name for p in tmp_path.iterdir()) == before
    staging.mkdir()
    (staging / 'notes.txt').write_text('keep', encoding='utf-8')
    package.unlink()
    with pytest.raises(ValueError, match='not a Firefox build'):
        bfe.build(out)
    assert (staging / 'notes.txt').read_text(encoding='utf-8') == 'keep'


# -- the native host and its registration ---------------------------------------------------------------------------

def test_the_native_host_knows_who_started_it():
    """Edge and Chrome pass our extension's origin, Firefox the manifest's path and then our add-on's ID (the
    launcher passes the second on); anything else is refused."""
    assert native_host.caller(['host', ORIGIN]) == 'chromium'
    assert native_host.caller(['host', ADDON]) == 'firefox'
    for argv in (['host'], ['host', 'other@example.com'], ['host', ADDON + '\n'], ['host', ORIGIN.upper()]):
        assert native_host.caller(argv) is None, argv


def test_the_host_passes_in_the_page_on_from_firefox_as_from_edge_and_chrome(monkeypatch):
    """In the page plays in Firefox as in Edge and Chrome: an attached open and a change to In the page reach the
    player from either browser."""
    from luxacris import browser_bridge
    sent = []
    monkeypatch.setattr(browser_bridge, 'request', lambda message, **_: sent.append(message) or {'ok': True})
    monkeypatch.setattr(native_host, 'browser_process', lambda kind='chromium': None)
    url = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
    for browser in ('firefox', 'chromium'):
        for message in ({'action': 'open', 'url': url, 'mode': 'attached'},
                        {'action': 'mode', 'video': 'aqz-KE-bpKQ', 'value': 'attached'}):
            assert native_host.dispatch(message, browser) == {'ok': True}
    assert [m.get('mode', m.get('value')) for m in sent] == ['attached'] * 4
    assert native_host.BROWSER_EXES['firefox'] == ('firefox.exe',)


def test_the_host_says_in_its_status_whether_the_player_follows_this_browser_s_window(monkeypatch):
    """The status the host relays, or answers itself where no player runs, says whether In the page can run in this
    browser: where the browser that started the host is one whose window the player follows (Edge, Chrome, Firefox),
    not a fork's. Other replies say nothing of it."""
    from luxacris import browser_bridge
    sent = []
    for player in ({'ok': True, 'protocol': 7}, None):
        def request(message, **_):
            sent.append(message)
            if player is None:
                raise ConnectionError('no player')
            return dict(player)
        monkeypatch.setattr(browser_bridge, 'request', request)
        assert native_host.dispatch({'action': 'status'}, 'firefox', 4321)['inPage'] is True
        assert native_host.dispatch({'action': 'status'}, 'chromium', None)['inPage'] is False
        assert 'inPage' not in native_host.dispatch({'action': 'mode', 'video': 'aqz-KE-bpKQ', 'value': 'detached'},
                                                    'firefox', 4321)
    # the browser process goes with an open, for the player to follow its exit
    monkeypatch.setattr(native_host, 'start_player', lambda *_: pytest.fail('a player was started'))
    sent.clear()
    native_host.dispatch({'action': 'open', 'url': 'https://www.youtube.com/watch?v=aqz-KE-bpKQ', 'follow': 'a' * 32},
                         'firefox', 4321)
    assert sent[0]['browser'] == 4321


# The host, in a child, with the player answering everything and the browser process counted.
ONCE = '''import sys
sys.path.insert(0, sys.argv[1])
from luxacris import browser_bridge, native_host
calls = []
native_host.browser_process = lambda kind='chromium': calls.append(kind) or 4321
browser_bridge.request = lambda message, **_: {'ok': True}
sys.argv = ['host', native_host.app_ids.FIREFOX_ADDON_ID]
native_host.main()
print(calls, file=sys.stderr)
'''


def test_the_host_finds_the_browser_that_started_it_once_for_all_its_requests():
    """The browser that started the host does not change while it runs: the host looks for it once, not at every
    status the page asks for each second."""
    import struct
    framed = b''.join(struct.pack('<I', len(body)) + body for body in
                      (json.dumps({'action': 'status', 'requestId': n}).encode() for n in (1, 2, 3)))
    done = subprocess.run([sys.executable, '-c', ONCE, str(ROOT)], input=framed, capture_output=True, timeout=60,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    replies, out = [], done.stdout
    while out:
        size = struct.unpack('<I', out[:4])[0]
        replies.append(json.loads(out[4:4 + size]))
        out = out[4 + size:]
    assert [(r['requestId'], r['inPage']) for r in replies] == [(1, True), (2, True), (3, True)], done.stderr
    assert done.stderr.decode().strip().splitlines()[-1] == "['firefox']"


def test_the_firefox_registration_allows_the_add_on_by_its_id():
    plans = {}
    for browser in ('edge', 'firefox'):
        plans[browser] = json.loads(subprocess.check_output(
            [sys.executable, str(ROOT / 'scripts/register_browser.py'), '--browser', browser, '--dry-run'], text=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)))
    firefox = plans['firefox']
    assert firefox['registry'] == 'HKCU\\Software\\Mozilla\\NativeMessagingHosts\\com.luxacris.player'
    assert Path(firefox['manifest_path']).name == 'firefox-native-host.json'
    assert firefox['manifest']['allowed_extensions'] == [ADDON]
    assert 'allowed_origins' not in firefox['manifest']
    assert {k: v for k, v in firefox['manifest'].items() if k != 'allowed_extensions'} == \
        {k: v for k, v in plans['edge']['manifest'].items() if k != 'allowed_origins'}


# Firefox's job for a native host (MDN, Native messaging): ended with the connection, and a child may leave it.
KILL_ON_JOB_CLOSE, BREAKAWAY_OK = 0x2000, 0x800
# The host puts itself in the job (as Firefox's host is from its start: a venv's python.exe is a launcher whose
# child, the interpreter, would already run outside a job given to the launcher), starts a stand-in player with the
# checkout player's interpreter (pythonw.exe: a console program started detached would open a console window),
# prints its process ID, and on the next line ends the job as Firefox does when the connection closes.
HOST = '''import ctypes as C, sys
from ctypes import wintypes as W
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from luxacris import native_host

class Basic(C.Structure):
    _fields_ = [('PerProcessUserTimeLimit', C.c_int64), ('PerJobUserTimeLimit', C.c_int64), ('LimitFlags', W.DWORD),
                ('MinimumWorkingSetSize', C.c_size_t), ('MaximumWorkingSetSize', C.c_size_t),
                ('ActiveProcessLimit', W.DWORD), ('Affinity', C.c_size_t), ('PriorityClass', W.DWORD),
                ('SchedulingClass', W.DWORD)]

class Extended(C.Structure):
    _fields_ = [('BasicLimitInformation', Basic), ('IoInfo', C.c_uint64 * 6), ('ProcessMemoryLimit', C.c_size_t),
                ('JobMemoryLimit', C.c_size_t), ('PeakProcessMemoryUsed', C.c_size_t), ('PeakJobMemoryUsed', C.c_size_t)]

k = C.WinDLL('kernel32', use_last_error=True)
k.CreateJobObjectW.restype = W.HANDLE
k.CreateJobObjectW.argtypes = [C.c_void_p, W.LPCWSTR]
k.SetInformationJobObject.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD]
k.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
k.GetCurrentProcess.restype = W.HANDLE
k.CloseHandle.argtypes = [W.HANDLE]
job = k.CreateJobObjectW(None, None)
info = Extended()
info.BasicLimitInformation.LimitFlags = int(sys.argv[3])
if not (job and k.SetInformationJobObject(job, 9, C.byref(info), C.sizeof(info))
        and k.AssignProcessToJobObject(job, k.GetCurrentProcess())):
    sys.exit(f'no job: {C.get_last_error()}')
player = native_host.start_player([str(Path(sys.executable).with_name('pythonw.exe')), '-c',
                                   'import time; time.sleep(60)'], sys.argv[1])
print(player.pid, flush=True)
sys.stdin.readline()
k.CloseHandle(job)
'''


def alive(pid, wait):
    """Whether process `pid` still runs after up to `wait` seconds."""
    import ctypes as C
    from ctypes import wintypes as W
    k = C.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.restype = W.HANDLE
    k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    k.CloseHandle.argtypes = [W.HANDLE]
    handle = k.OpenProcess(0x00100000 | 0x1000, False, pid)   # SYNCHRONIZE, PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        return k.WaitForSingleObject(handle, int(wait * 1000)) == 0x102   # WAIT_TIMEOUT
    finally:
        k.CloseHandle(handle)


@pytest.mark.skipif(os.name != 'nt', reason='Windows job objects')
@pytest.mark.parametrize('browser, limits, survives', [
    ('firefox', KILL_ON_JOB_CLOSE | BREAKAWAY_OK, True),
    ('firefox', KILL_ON_JOB_CLOSE, False),
    ('chromium', KILL_ON_JOB_CLOSE | BREAKAWAY_OK, False),
])
def test_the_player_a_firefox_host_starts_outlives_firefox_s_job(browser, limits, survives):
    """A host in a job like Firefox's starts the player out of it, so the player outlives the connection; where the
    job may not be left it still starts, inside it, and the host says so on stderr. Edge's and Chrome's start is
    as before (they end no job)."""
    host = subprocess.Popen([sys.executable, '-c', HOST, browser, str(ROOT), str(limits)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    player = None
    try:
        line = host.stdout.readline()
        assert line.strip().isdigit(), host.stderr.read()
        player = int(line)
        assert alive(player, 0)
        host.stdin.write('\n')   # the host ends its job, itself with it
        host.stdin.flush()
        host.wait(10)
        assert alive(player, 2) is survives
        assert ("could not leave Firefox's job" in host.stderr.read()) is (browser == 'firefox' and not survives)
    finally:
        if host.poll() is None:
            host.kill()
        if player and alive(player, 0):
            subprocess.run(['taskkill', '/PID', str(player), '/T', '/F'], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)


# -- a real Firefox -------------------------------------------------------------------------------------------------

def popup_state(popup):
    return popup.evaluate('''({
      location: document.querySelector('#location').value,
      off: [...document.querySelectorAll('#location option')].filter(o => o.disabled).map(o => o.value),
      processing: LuxAcris.processing,
      manifest: chrome.runtime.getManifest(),
    })''')


@pytest.mark.integration
@pytest.mark.skipif(not FIREFOX, reason='Firefox is not installed')
@pytest.mark.parametrize('form', ['folder', 'package', 'submission'])
def test_firefox_installs_the_extension_and_its_pages_run(tmp_path, form):
    """The folder (a temporary add-on, as a developer loads it) and the unsigned package install; the popup
    offers In the page as the default, the background scripts answer, and Firefox reports no error of ours."""
    folder, package = bfe.build(tmp_path / 'firefox-extension')
    if form == 'submission':
        from scripts import build_release
        repo, version = release_repo(tmp_path)
        package, _ = bfe.submission(repo, 'HEAD', version, tmp_path / 'submission')
        version = json.loads((folder / 'manifest.json').read_bytes())['version']
        with pytest.raises(ValueError, match='production signature'):
            build_release.verify_firefox_signature(package, version, hb.own_firefox())
    with hb.Firefox(extension_id=ADDON, system=True) as firefox:
        data = {'type': 'path', 'path': str(folder)} if form == 'folder' else \
            {'type': 'archivePath', 'path': str(package)}
        assert firefox.call('webExtension.install', extensionData=data)['extension'] == ADDON
        with firefox.extension_page('popup.html') as popup:
            state = popup_state(popup)
            assert state['location'] == 'attached' and state['off'] == []
            assert state['processing'] is False
            assert state['manifest']['description'] == bfe.FIREFOX_DESCRIPTION
            assert state['manifest']['browser_specific_settings']['gecko']['id'] == ADDON
            # A refused request: capture the popup's actual API argument without showing a prompt or reading cookies.
            request = popup.evaluate('''(async () => {
              let requested;
              chrome.permissions.request = async p => { requested = p; return false; };
              document.querySelector('#signin').click();
              await Promise.resolve();
              return requested;
            })()''')
            assert request == {'permissions': ['cookies'], 'data_collection': ['authenticationInfo', 'websiteContent']}
            # The background scripts (shared.js among them) run and answer: only a YouTube tab controls the player.
            answer = popup.evaluate('chrome.runtime.sendMessage({type: "session"})')
            assert answer == {'ok': False, 'error': 'Only a YouTube tab can control the desktop player.'}
        time.sleep(0.5)
    ours = [line for line in firefox.output + firefox.console if 'Reading manifest' in line
            or 'moz-extension://' in line and re.search(r'JavaScript error|\b\w*Error\b', line)]
    assert ours == []


@pytest.fixture
def registered(tmp_path):
    """A Firefox registration of a test copy of the launcher under a host name of its own (`com.luxacris.test_<uuid>`,
    so the real registration and other runs are never touched), made for the test and deleted after it; yields the
    name. The launcher is a uuid name in .tools, which a browser holding the real one cannot lock."""
    import winreg
    from scripts import register_browser
    from scripts.build_native_host import build
    test = uuid.uuid4().hex
    name = f'com.luxacris.test_{test}'
    launcher = ROOT / '.tools' / f'native-host-test-{test}.exe'
    build(launcher)
    manifest = tmp_path / 'firefox-native-host.json'
    manifest.write_text(json.dumps({**register_browser.host_manifest(ROOT, 'firefox'), 'name': name,
                                    'path': str(launcher)}), encoding='utf-8')
    key_name = rf'Software\Mozilla\NativeMessagingHosts\{name}'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_name) as key:
        winreg.SetValueEx(key, '', 0, winreg.REG_SZ, str(manifest))
    try:
        yield name
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_name)
        deadline = time.monotonic() + 10
        while True:     # the host may still be closing
            try:
                launcher.unlink(missing_ok=True)
                break
            except PermissionError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)


NATIVE = '''new Promise(resolve => {
  const port = chrome.runtime.connectNative('@NAME@'), answers = [];
  port.onMessage.addListener(m => { answers.push(m); if (answers.length === @COUNT@) { port.disconnect(); resolve(answers); } });
  port.onDisconnect.addListener(p => resolve({disconnected: p.error ? p.error.message : true, answers}));
  for (const m of @MESSAGES@) port.postMessage(m);
})'''


@pytest.mark.integration
@pytest.mark.skipif(not FIREFOX or os.name != 'nt', reason='Firefox on Windows')
@pytest.mark.parametrize('program, in_page', [('firefox.exe', True), ('librewolf.exe', False)])
def test_firefox_reaches_the_native_host_through_its_registration(tmp_path, registered, program, in_page):
    """Firefox finds the host by the Mozilla registry key, starts the launcher with the add-on's ID, and the host
    answers its status: In the page can run where the browser is Firefox itself, not a fork (its stand-in: the tests'
    Firefox under another program name). Only a status goes, which changes nothing in a player that may run."""
    own = hb.own_firefox()
    stand_in = own.with_name(program)
    if not stand_in.exists():
        os.link(own, stand_in)
    folder, _ = bfe.build(tmp_path / 'firefox-extension')
    with hb.Firefox(extension_id=ADDON, system=True, program=stand_in) as firefox:
        firefox.install(folder)
        with firefox.extension_page('popup.html') as popup:
            answers = popup.evaluate(NATIVE.replace('@NAME@', registered).replace('@COUNT@', '1')
                                     .replace('@MESSAGES@', json.dumps([{'action': 'status', 'requestId': 1}])), 60)
    assert isinstance(answers, list), answers
    assert answers[0]['requestId'] == 1 and answers[0]['inPage'] is in_page, answers


@pytest.mark.integration
@pytest.mark.skipif(not FIREFOX, reason='Firefox is not installed')
def test_firefox_gives_the_reason_a_connection_closed_on_its_port(tmp_path):
    """Firefox gives the reason a native connection closed on the port (port.error), not in runtime.lastError,
    which the extension reads in Edge and Chrome (background.js)."""
    folder, _ = bfe.build(tmp_path / 'firefox-extension')
    with hb.Firefox(extension_id=ADDON, system=True) as firefox:
        firefox.install(folder)
        with firefox.extension_page('popup.html') as popup:
            closed = popup.evaluate('''new Promise(resolve => {
              const port = chrome.runtime.connectNative('com.luxacris.test_missing_@ID@');
              port.onDisconnect.addListener(p => resolve({error: p.error ? p.error.message : null,
                                                          lastError: chrome.runtime.lastError ? chrome.runtime.lastError.message : null}));
            })'''.replace('@ID@', uuid.uuid4().hex), 60)
    assert closed['lastError'] is None
    assert isinstance(closed['error'], str) and closed['error'], closed


# -- picture processing in a Firefox with WebGPU, on a hidden desktop ---------------------------------------------

HLG = 'colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc:range=tv'

@pytest.mark.integration
@pytest.mark.skipif(not ON_HIDDEN_DESKTOP,
                    reason='Runs only on the hidden desktop (test_firefox_processing_on_hidden_desktop)')
def test_processing_stays_off_in_firefox_with_its_reason(tmp_path):
    """Firefox has WebGPU here, and the canvas takes its 8-bit format (no rgba16float canvas in Firefox), but its
    frames carry no colour space (all four fields null): an SDR and an HDR (PQ, HLG) video alike stay off with the
    reason, and nothing is drawn over them. When a Firefox reports a colour space, this test fails: processing could
    then be offered there, with a change to the extension's browser check (shared.js)."""
    y4m = tmp_path / 'banded.y4m'
    gf.write_y4m(y4m, gf.banded(640, 360, 255, 3), frames=30)
    hb.encode(y4m, tmp_path / 'banded.mp4', '-crf', '18', '-preset', 'veryfast', '-r', '30')
    hb.encode(y4m, tmp_path / 'pq.mp4', '-crf', '18', '-preset', 'veryfast', '-r', '30', colours=hb.PQ)
    hb.encode(y4m, tmp_path / 'hlg.mp4', '-crf', '18', '-preset', 'veryfast', '-r', '30', colours=HLG)
    routes = {'/': ROOT / 'tests' / 'data' / 'browser', '/ext/': SOURCE, '/media/': tmp_path}
    # Firefox's GPU process runs sandboxed, and the sandbox cannot start on a hidden desktop: off for this profile.
    with hb.Server(routes) as site, \
            hb.Firefox(prefs={'security.sandbox.gpu.level': 0}, headless=False) as firefox:
        for clip in ('banded.mp4', 'pq.mp4', 'hlg.mp4'):
            query = {'site': json.dumps({'on': True, 'deband': 'quality'}), 'src': f'/media/{clip}'}
            with firefox.page(site.url('/processing.html?' + urllib.parse.urlencode(query))) as page:
                deadline = time.monotonic() + 30
                while True:
                    r = page.evaluate('LuxAcrisProcessing.report()')
                    if r['video'] and r['video']['status'] or time.monotonic() > deadline:
                        break
                    time.sleep(0.1)
                page.evaluate('new Promise(r => setTimeout(r, 300))')
                r = page.evaluate('LuxAcrisProcessing.report()')
                assert r['canvas'] == 'bgra8unorm', r
                assert r['video']['status'] == COLOURS_UNKNOWN, r
                assert r['video']['stages'] == {'deband': COLOURS_UNKNOWN}
                assert r['video']['frames'] == 0
                assert page.evaluate('(() => { const c = document.querySelector("canvas.luxacris-processing");'
                                     ' return !c || c.style.visibility === "hidden"; })()')
                space = page.evaluate('(() => { const f = new VideoFrame(document.getElementById("v"));'
                                      ' const s = f.colorSpace.toJSON(); f.close(); return s; })()')
                reported = {k: v for k, v in space.items() if v is not None}
                assert not reported, f'Firefox now reports colours ({reported}) for {clip}'


@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
@pytest.mark.skipif(not FIREFOX, reason='Firefox is not installed')
@pytest.mark.skipif(not hb.ffmpeg(), reason='needs FFmpeg for the test clips')
def test_firefox_processing_on_hidden_desktop():
    """Runs test_processing_stays_off_in_firefox_with_its_reason with a windowed Firefox on a separate, never-shown
    desktop: the user's foreground never changes."""
    sys.path.insert(0, str(Path(__file__).parent))
    from hidden_desktop import run
    env = dict(os.environ, LUXACRIS_ON_HIDDEN_DESKTOP='1', LUXACRIS_INTEGRATION='1', PYTHONIOENCODING='utf-8')
    status, output = run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rs',
                          f'{Path(__file__).resolve()}::test_processing_stays_off_in_firefox_with_its_reason'],
                         env=env, cwd=ROOT, timeout=300)
    assert status == 0, output[-6000:]
    assert ' passed' in output and 'skipped' not in output, output[-3000:]


# -- In the page in a Firefox window, on a hidden desktop -----------------------------------------------------------

IN_PAGE = """<!doctype html><title>In the page check</title><body style="margin:0;height:3000px;background:#000">
<div id="movie_player" style="position:absolute;left:100px;top:80px;width:640px;height:360px;background:#f0f"></div>
<script src="/ext/overlay.js"></script>"""


def firefox_window(title):
    """The one visible top-level Firefox window whose title starts with `title` (Firefox adds its own name)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32')
    user32.GetClassNameW.argtypes = user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        kind, text = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(512)
        user32.GetClassNameW(hwnd, kind, 256)
        user32.GetWindowTextW(hwnd, text, 512)
        if kind.value == 'MozillaWindowClass' and text.value.startswith(title) and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True
    user32.EnumWindows(visit, 0)
    assert len(found) == 1, found
    return found[0]


def page_box(hwnd):
    """Where the page's player box (#f0f) is on the screen, (left, top, width, height), or None where Firefox has not
    drawn it: read from Firefox's own picture of its client area (PrintWindow; never the screen), along the row and
    the column through the first such pixel of a coarse search."""
    import ctypes
    from ctypes import wintypes
    user32, gdi32 = ctypes.WinDLL('user32'), ctypes.WinDLL('gdi32')
    handle = wintypes.HANDLE
    user32.GetDC.restype = handle
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.ReleaseDC.argtypes = [wintypes.HWND, handle]
    user32.PrintWindow.argtypes = [wintypes.HWND, handle, wintypes.UINT]
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    gdi32.CreateCompatibleDC.restype = handle
    gdi32.CreateCompatibleDC.argtypes = [handle]
    gdi32.CreateDIBSection.restype = handle
    gdi32.CreateDIBSection.argtypes = [handle, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                       handle, wintypes.DWORD]
    gdi32.SelectObject.restype = handle
    gdi32.SelectObject.argtypes = [handle, handle]
    gdi32.DeleteObject.argtypes = [handle]
    gdi32.DeleteDC.argtypes = [handle]
    rect, origin = wintypes.RECT(), wintypes.POINT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    user32.ClientToScreen(hwnd, ctypes.byref(origin))
    w, h = rect.right, rect.bottom
    header = (ctypes.c_uint32 * 10)(40, w, (-h) & 0xFFFFFFFF, 1 | 32 << 16, 0, 0, 0, 0, 0, 0)  # BITMAPINFOHEADER
    hdc = user32.GetDC(hwnd)
    memory = gdi32.CreateCompatibleDC(hdc)
    bits = ctypes.c_void_p()
    dib = gdi32.CreateDIBSection(memory, header, 0, ctypes.byref(bits), None, 0)
    old = gdi32.SelectObject(memory, dib)
    try:
        assert user32.PrintWindow(hwnd, memory, 3)    # PW_CLIENTONLY | PW_RENDERFULLCONTENT
        data = ctypes.string_at(bits.value, w * h * 4)
    finally:
        gdi32.SelectObject(memory, old)
        gdi32.DeleteObject(dib)
        gdi32.DeleteDC(memory)
        user32.ReleaseDC(hwnd, hdc)

    def box(x, y):
        b, g, r = data[(y * w + x) * 4:(y * w + x) * 4 + 3]
        return r > 200 and g < 60 and b > 200
    hit = next(((x, y) for y in range(0, h, 8) for x in range(0, w, 8) if box(x, y)), None)
    if hit is None:
        return None             # not drawn yet (a tab just shown)
    x, y = hit
    left, right, top, bottom = x, x, y, y
    while left > 0 and box(left - 1, y):
        left -= 1
    while right < w - 1 and box(right + 1, y):
        right += 1
    while top > 0 and box(x, top - 1):
        top -= 1
    while bottom < h - 1 and box(x, bottom + 1):
        bottom += 1
    return origin.x + left, origin.y + top, right - left + 1, bottom - top + 1


@pytest.mark.integration
@pytest.mark.skipif(not ON_HIDDEN_DESKTOP,
                    reason='Runs only on the hidden desktop (test_firefox_in_page_on_hidden_desktop)')
def test_in_the_page_sits_on_a_firefox_page_and_follows_it(tmp_path):
    """In the page in a windowed Firefox: the frame the page gives (overlay.js) places a real player's window over
    the page's player box, as Firefox's own picture shows the box (PrintWindow); the picture follows Firefox's window
    while it is dragged (the page says nothing then), also past a report read before a move (the page reads its place
    again), hides while the window is resized until the page reports its new place, follows the page when it scrolls
    and zooms, and the box's full screen and back; a tab put behind another hides it, and it comes back with the tab.
    The foreground window is given: a hidden desktop has none (GetForegroundWindow is NULL there), so binding the
    window by focus is not tried here."""
    import ctypes
    from ctypes import wintypes
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.attached_overlay import AttachedOverlay, WindowsSurface
    from luxacris.browser_protocol import validate
    from test_player import make_clip, wait_until
    app = QApplication.instance() or QApplication([])
    (tmp_path / 'page.html').write_text(IN_PAGE, encoding='utf-8')
    clip = tmp_path / 'clip.y4m'
    make_clip(clip)
    prefs = {'security.sandbox.gpu.level': 0, 'layout.css.devPixelsPerPx': '-1.0'}   # the display's own scale
    with hb.Server({'/': tmp_path, '/ext/': SOURCE}) as site, \
            hb.Firefox(prefs=prefs, headless=False, system=True) as firefox:
        page = firefox.page(site.url('/page.html'), ready='typeof LuxAcrisOverlay === "function"')
        hwnd = firefox_window('In the page check')
        player = PlayerWindow(str(clip), QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
        surface = WindowsSurface()
        surface.u.GetForegroundWindow = lambda: hwnd
        overlay = AttachedOverlay(player, surface)
        player.attached_overlay = overlay
        player.show()

        def shown():
            r = wintypes.RECT()
            surface.u.GetWindowRect(overlay.hwnd, ctypes.byref(r))
            return r.left, r.top, r.right - r.left, r.bottom - r.top

        def hand(value):
            overlay.update(validate({'action': 'overlay', 'video': 'aqz-KE-bpKQ', 'value': value})['value'])
            for _ in range(5):
                app.processEvents()

        def frame(wait=''):
            """The page's report handed to the player, and read again while the player does not take it, as the page
            does on its reply (readAgain)."""
            if wait:
                page.wait(wait, 10)
            for _ in range(5):
                value = page.evaluate('LuxAcrisOverlay().frame(true)')
                hand(value)
                if not overlay.read_again:
                    return value
            raise AssertionError('the player took none of the reports')

        def window_rect():
            r = wintypes.RECT()
            surface.u.GetWindowRect(hwnd, ctypes.byref(r))
            return r.left, r.top, r.right - r.left, r.bottom - r.top

        def seen():
            """The picture's window as far as Firefox's client area shows it (its region stops at the page's edge)."""
            r, origin = wintypes.RECT(), wintypes.POINT()
            surface.u.GetClientRect(hwnd, ctypes.byref(r))
            surface.u.ClientToScreen(hwnd, ctypes.byref(origin))
            x, y, w, h = shown()
            left, top = max(x, origin.x), max(y, origin.y)
            return left, top, min(x + w, origin.x + r.right) - left, min(y + h, origin.y + r.bottom) - top

        def over_the_box():
            # Firefox shows a scroll or a zoom a frame or two after the page has it: its picture is read until it does
            deadline = time.monotonic() + 1.5
            while True:
                box = page_box(hwnd)
                if overlay.visible and box and all(abs(a - b) <= 1 for a, b in zip(seen(), box)):
                    return box
                assert time.monotonic() < deadline, (overlay.traced, seen(), box)
                app.processEvents()
                time.sleep(0.05)
        try:
            wait_until(app, lambda: player.loaded)
            overlay.attach()
            value = frame()
            assert set(value['screen']) == {'x', 'y'}
            box = over_the_box()
            # Firefox's window dragged: the page says nothing, Windows does
            left, top, width, height = window_rect()
            for step in range(1, 4):
                surface.u.SetWindowPos(hwnd, None, left + 40 * step, top + 30 * step, 0, 0, 0x15)  # no size, z-order
                wait_until(app, lambda: shown()[:2] == (box[0] + 40 * step, box[1] + 30 * step), 5)
            box = over_the_box()
            # a report read before a move and handed after it is not taken: the picture stays with the window
            early = page.evaluate('LuxAcrisOverlay().frame(true)')
            left, top, width, height = window_rect()
            surface.u.SetWindowPos(hwnd, None, left - 60, top - 45, 0, 0, 0x15)
            hand(early)
            assert overlay.read_again
            wait_until(app, lambda: shown()[:2] == (box[0] - 60, box[1] - 45), 5)
            over_the_box()
            frame()
            over_the_box()
            # resized: hidden until the page reports its place at the new size
            inner = page.evaluate('innerWidth')
            surface.u.SetWindowPos(hwnd, None, 0, 0, width - 300, height - 200, 0x16)   # no move, z-order, activation
            wait_until(app, lambda: not overlay.visible, 5)
            frame(f'innerWidth !== {inner}')
            over_the_box()
            page.evaluate('scrollBy(0, 50)')
            frame('scrollY === 50')
            over_the_box()
            scale = page.evaluate('devicePixelRatio')
            firefox.call('script.evaluate', target={'context': firefox.call(
                'browsingContext.getTree', **{'moz:scope': 'chrome'})['contexts'][0]['context']}, awaitPromise=False,
                expression='ZoomManager.setZoomForBrowser(gBrowser.selectedBrowser, 1.5); true')
            frame(f'devicePixelRatio !== {scale}')
            over_the_box()
            firefox.call('script.evaluate', target={'context': page.context}, awaitPromise=True, userActivation=True,
                         expression='document.getElementById("movie_player").requestFullscreen()')
            frame('!!document.fullscreenElement && innerWidth === screen.width && innerHeight === screen.height')
            client, origin = wintypes.RECT(), wintypes.POINT()
            surface.u.GetClientRect(hwnd, ctypes.byref(client))
            surface.u.ClientToScreen(hwnd, ctypes.byref(origin))
            assert over_the_box() == (origin.x, origin.y, client.right, client.bottom)    # the whole screen
            page.evaluate('document.exitFullscreen()')
            frame('!document.fullscreenElement')
            over_the_box()
            other = firefox.page(site.url('/page.html?other'))
            frame('document.visibilityState === "hidden"')
            assert not overlay.visible
            other.close()
            frame('document.visibilityState === "visible"')
            over_the_box()
        finally:
            overlay.close()
            player.close()
            page.close()


@pytest.mark.integration
@pytest.mark.skipif(not ON_HIDDEN_DESKTOP,
                    reason='Runs only on the hidden desktop (test_firefox_in_page_on_hidden_desktop)')
@pytest.mark.parametrize('protection', [False, True])
def test_a_firefox_page_says_whether_firefox_hides_its_place(tmp_path, protection):
    """Firefox's fingerprinting protection (resistFingerprinting) hides a page's place on the screen: the page reads
    0, 0 and the window's outer size as its own. The page says so windowed, and keeps saying so in full screen
    (YouTube's or the browser's), where a page reads the same without the protection; there a page first read in full
    screen cannot tell. Without the protection the page gives its place."""
    (tmp_path / 'page.html').write_text(IN_PAGE, encoding='utf-8')
    prefs = {'security.sandbox.gpu.level': 0, 'layout.css.devPixelsPerPx': '-1.0',
             'privacy.resistFingerprinting': protection}
    with hb.Server({'/': tmp_path, '/ext/': SOURCE}) as site, \
            hb.Firefox(prefs=prefs, headless=False, system=True) as firefox:
        with firefox.page(site.url('/page.html'), ready='typeof LuxAcrisOverlay === "function"') as page:
            page.evaluate('window.tracker = LuxAcrisOverlay(); true')       # made windowed, as the content script is
            assert page.evaluate('tracker.hidesPlace()') is protection
            firefox.call('script.evaluate', target={'context': page.context}, awaitPromise=True, userActivation=True,
                         expression='document.getElementById("movie_player").requestFullscreen()')
            page.wait('!!document.fullscreenElement && matchMedia("(display-mode: fullscreen)").matches', 10)
            assert page.evaluate('[tracker.hidesPlace(), LuxAcrisOverlay().hidesPlace()]') == [protection, False]
            page.evaluate('document.exitFullscreen()')
            page.wait('!document.fullscreenElement && !matchMedia("(display-mode: fullscreen)").matches', 10)
            window = firefox.call('browsingContext.getTree', **{'moz:scope': 'chrome'})['contexts'][0]['context']
            firefox.call('script.evaluate', target={'context': window}, awaitPromise=False,
                         expression='window.fullScreen = true; true')
            page.wait('matchMedia("(display-mode: fullscreen)").matches', 10)
            assert page.evaluate('tracker.hidesPlace()') is protection


@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
@pytest.mark.skipif(not FIREFOX, reason='Firefox is not installed')
def test_firefox_in_page_on_hidden_desktop():
    """Runs test_in_the_page_sits_on_a_firefox_page_and_follows_it and test_a_firefox_page_says_whether_firefox_hides_
    its_place with a windowed Firefox (the tests' own) and a real player on a separate, never-shown desktop: the
    user's foreground never changes."""
    sys.path.insert(0, str(Path(__file__).parent))
    from hidden_desktop import run
    env = dict(os.environ, LUXACRIS_ON_HIDDEN_DESKTOP='1', LUXACRIS_FOREGROUND_TESTS='1', LUXACRIS_INTEGRATION='1',
               PYTHONIOENCODING='utf-8')
    here = Path(__file__).resolve()
    status, output = run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rs',
                          f'{here}::test_in_the_page_sits_on_a_firefox_page_and_follows_it',
                          f'{here}::test_a_firefox_page_says_whether_firefox_hides_its_place'],
                         env=env, cwd=ROOT, timeout=400)
    assert status == 0, output[-6000:]
    assert ' passed' in output and 'skipped' not in output, output[-3000:]

@pytest.mark.parametrize(('field','value','reason'), [
    ('id','other@example.org','ID'), ('update_url','https://example.org','update address'),
    ('data_collection_permissions', {'required':['none']}, 'data declaration'),
])
def test_submission_checks_its_identity_and_data_declaration(tmp_path, field, value, reason):
    folder, xpi = bfe.build(tmp_path / 'out')
    manifest = json.loads((folder / 'manifest.json').read_bytes())
    manifest['browser_specific_settings']['gecko'][field] = value
    invalid = tmp_path / 'invalid.xpi'
    with zipfile.ZipFile(xpi) as original, zipfile.ZipFile(invalid, 'w') as changed:
        for name in original.namelist():
            changed.writestr(name, json.dumps(manifest) if name == 'manifest.json' else original.read(name))
    with pytest.raises(ValueError, match=reason):
        bfe.validate_submission(manifest, invalid)


def test_submission_refuses_unreferenced_or_missing_resources(tmp_path):
    repo, _ = release_repo(tmp_path)
    source = repo / 'edge-extension'
    (source / 'unreferenced.js').write_text('void 0')
    with pytest.raises(ValueError, match='unreferenced.js'):
        bfe.build(tmp_path / 'out',source)
    (source / 'unreferenced.js').unlink()
    (source / 'icons/alert.png').unlink()
    with pytest.raises(ValueError, match='missing file: icons/alert.png'):
        bfe.build(tmp_path / 'out',source)

def test_upload_command_checks_the_release_before_creating_either_file(tmp_path, monkeypatch):
    from scripts import build_installer as bi
    repo, version = release_repo(tmp_path)
    dest = tmp_path / 'upload'
    monkeypatch.setattr(bfe, 'ROOT', repo)
    monkeypatch.setattr(sys, 'argv', ['build_firefox_extension.py','--submission','--out',str(dest)])
    bi._git(repo, 'tag', f'v{version}')
    bi._git(repo, '-c','user.name=Test','-c','user.email=test@example.invalid',
            'commit','--allow-empty','-qm','Between releases')
    with pytest.raises(SystemExit, match='another commit'):
        bfe.main()
    assert not dest.exists()
